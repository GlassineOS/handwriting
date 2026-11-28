"""Characters a hand lacks, written in the hand's style (styled.py) and by hands.py with a
styler: on made-up shapes, made-up samples and made-up letter models only (no file of any
real dataset, no person's letters)."""

import json

import numpy as np
import pytest

from glassine_synth.glyph import Glyph
from glassine_synth.ink import XH, Params

from glassine_train import gen, hands as H, styled as SY, timing as T


def _box(w, h, y0=0.0, n=12):
    """A closed rectangle stroke from (0, y0), counter-clockwise (y up)."""
    p = np.array([[0, y0], [w, y0], [w, y0 + h], [0, y0 + h], [0, y0]], float)
    t = np.linspace(0, 1, n)
    seg = np.r_[0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
    u = t * seg[-1]
    return np.c_[np.interp(u, seg, p[:, 0]), np.interp(u, seg, p[:, 1])]


def _stem(x, y0, y1, lean=0.0, n=10):
    """A downstroke from y1 to y0 leaning `lean` (dx per dy, right when positive)."""
    y = np.linspace(y1, y0, n)
    return np.c_[x + lean * (y - y0), y]


def _shapes(scale=1.0, cap=2.5, asc=2.6, desc=-1.2, lean=0.0, wide=1.0):
    """{char: [strokes]} of a made-up style (y up), x-height `scale`."""
    s = scale
    out = {}
    for c in SY.SMALL:
        out[c] = [[_stem(0.0, 0, s, lean), _stem(0.5 * s * wide, 0, s, lean)]]
    for c in SY.ASCENDERS:
        out[c] = [[_stem(0.0, 0, asc * s, lean), _box(0.5 * s * wide, s)]]
    for c in SY.DESCENDERS:
        out[c] = [[_stem(0.0, desc * s, s, lean), _box(0.5 * s * wide, s)]]
    for c in SY.UPPER:
        out[c] = [[_stem(0.0, 0, cap * s, lean), _stem(0.7 * s * wide, 0, cap * s, lean)]]
    out["o"] = [[_box(0.5 * s * wide, s)]]
    out["7"] = [[np.array([[0, cap * s], [0.6 * s * wide, cap * s], [0.2 * s, 0]], float)]]
    out["0"] = [[_box(0.6 * s * wide, cap * s)]]
    out["-"] = [[np.array([[0, 0.5 * s], [0.4 * s, 0.5 * s]], float)]]
    return out


def _measures_of(src_shapes, **kw):
    return SY.Source("t", "font", src_shapes).measures


def test_source_finds_its_x_height_and_measures():
    src = SY.Source("f", "font", _shapes(scale=3.0, cap=2.4, asc=2.8, desc=-1.1))
    m = src.measures
    assert m.cap == pytest.approx(2.4, abs=1e-6) and m.ascender == pytest.approx(2.8, abs=1e-6)
    assert m.descender == pytest.approx(-1.1, abs=1e-6) and abs(m.lean) < 0.01
    assert src.covers("7") and not src.covers("@") and src.count("o") == 1
    with pytest.raises(ValueError):
        SY.Source("f", "font", {"7": [[np.zeros((3, 2))]]})


def test_lean_formula_sees_a_sheared_stem():
    st = [_stem(0.0, 0, 1, 0.2)]
    assert SY.lean(st) == pytest.approx(0.2, abs=1e-9)
    assert SY.lean(SY.shear(st, -0.2)) == pytest.approx(0.0, abs=1e-9)


def test_transfer_into_its_own_style_is_the_identity():
    src = SY.Source("f", "font", _shapes(lean=0.1))
    t = SY.prepare(src, src.measures)
    for ch in "7-0aO":
        a = src.chars[ch][0]
        b = t.apply(a, ch)
        lo = min(q[:, 0].min() for q in a)
        for p, q in zip(a, b):
            assert np.allclose(p - [lo, 0], q, atol=0.02)


def test_transfer_takes_the_hands_heights_width_and_lean():
    src = SY.Source("f", "font", _shapes(cap=2.5, asc=2.6, desc=-1.2))
    dst = _measures_of(_shapes(cap=3.0, asc=3.2, desc=-1.6, wide=1.5))
    t = SY.prepare(src, dst)
    seven = t.apply(src.chars["7"][0], "7")
    assert np.concatenate(seven)[:, 1].max() == pytest.approx(3.0, abs=1e-6)  # digits scale with the cap height
    dash = t.apply(src.chars["-"][0], "-")
    assert np.concatenate(dash)[:, 1].max() == pytest.approx(0.5, abs=1e-6)   # a mark keeps its x-height place
    assert t.fl == pytest.approx(1.5, rel=1e-3) and t.fu == pytest.approx(1.5 * 2.5 / 3.0, rel=1e-3)
    leaning = _measures_of(_shapes(lean=0.25))
    t = SY.prepare(src, leaning)
    sized = [q for ch in SY.LETTERS if ch in src.chars for q in t.apply(src.chars[ch][0], ch)]
    assert leaning.lean > 0.2 and SY.lean(sized) == pytest.approx(leaning.lean, abs=0.005)


def test_loop_direction_follows_the_hand():
    src = SY.Source("f", "font", _shapes())
    rev = _shapes()
    rev["o"] = [[q[::-1] for q in rev["o"][0]]]
    dst = SY.Source("h", "font", rev).measures
    assert src.measures.loop == 1 and dst.loop == -1
    t = SY.prepare(src, dst)
    assert t.flip and SY.loop_dir(t.apply(src.chars["0"][0], "0")) == -1
    assert SY.loop_dir(t.apply(src.chars["7"][0], "7")) == SY.loop_dir(src.chars["7"][0])  # only 0 o O


def _sample(text, pieces, line=100.0):
    """A made-up prompted sample: pieces = per character the strokes (y up, x-heights) or
    "with" (shares the previous character's stroke); device units, y down, 20 per x-height."""
    strokes, spans = [], []
    for ch, p in zip(text, pieces):
        if p == "with":
            spans.append([len(strokes) - 1])
            continue
        if p is None:
            spans.append([])
            continue
        spans.append(list(range(len(strokes), len(strokes) + len(p))))
        strokes += [[[float(x) * 20 + 500, 300 - float(y) * 20, 0.0] for x, y in q] for q in p]
    return {"text": text, "strokes": strokes, "spans": spans, "area": {"box": [0, 0, 900, 400], "line": line}}


def _model_rows(chars):
    rows = [{"metrics": {"x_height": 1, "cap_height": 2.5}}]
    for c, (st, use) in chars.items():
        rows.append({"char": c, "covered": True, "variants": [{"strokes": [q.tolist() for q in st], "use": use}]})
    return rows


def test_person_source_keeps_own_strokes_sized_and_placed_by_the_model():
    sh = _shapes()
    seven_big = [q * 3 for q in sh["7"][0]]   # written alone, three times the size
    samples = [_sample("7", [seven_big]), _sample("7", [[q * 3.3 for q in sh["7"][0]]]),
               _sample("o7", [sh["o"][0], sh["7"][0]]),
               _sample("ab", [sh["a"][0], "with"]),        # b shares a's stroke: neither is an instance
               _sample("x", [sh["x"][0]]), {"text": "", "strokes": [], "spans": []}]
    rows = _model_rows({"7": ([q + [0, 0.25] for q in sh["7"][0]], 3), "o": (sh["o"][0], 1),
                        "a": (sh["a"][0], 1), "x": (sh["x"][0], 1)})
    src, cnt = SY.person_source(samples, rows)
    assert cnt["samples"] == 5 and cnt["left_out"] == 1 and cnt["shared_stroke_characters"] == 2
    assert src.count("7") == 3 and not src.covers("a") and not src.covers("b")
    size = SY._extent(sh["7"][0])
    for st in src.chars["7"]:
        p = np.concatenate(st)
        assert p[:, 1].min() == pytest.approx(0.25, abs=1e-6)             # the model's bottom, not the guide
        assert SY._extent(st) == pytest.approx(size, rel=0.08)            # alone or not, at the model's size
    # a character the model has no versions of is left out
    src2, cnt2 = SY.person_source(samples, rows[:2])
    assert not src2.covers("o") and cnt2["without_model_versions"] > 0


def _rows(shapes, chars, letter=0.4):
    rows = [{"spacing": {"letter": letter, "word": 1.2}}, {"metrics": {"x_height": 1, "cap_height": 2.5}}]
    for c in chars:
        rows.append({"char": c, "covered": True,
                     "variants": [{"strokes": [q.tolist() for q in shapes[c]], "use": 1}]})
    return rows


def _styled_hands(n=3, chars="aceostuxbdhklgpqyACOST"):
    sh = {c: v[0] for c, v in _shapes(lean=0.1).items()}
    return [H.Hand(gen.LetterWriter(_rows(sh, chars, 0.3 + 0.1 * i), f"hand-{i}"), i, 0.3, 7) for i in range(n)]


def _styler(share=1.0, fonts=True):
    person = SY.Source("person-0", "person", _shapes(cap=2.2))
    fs = [SY.Source(f"font-{i}", "font", _shapes(cap=2.4 + 0.1 * i)) for i in range(4)] if fonts else []
    return SY.Styler([person], fs, share, fonts_per_hand=2, seed=1)


def _gen():
    return gen.Generator(None, T.Fit(), [(0.4, 1.2)], residual=1.0, params=Params(noise=0.0))


def test_styled_line_takes_lacking_characters_from_a_source_never_a_donor():
    hs, sty = _styled_hands(), _styler()
    rng = np.random.default_rng(2)
    lw = H.plan_line("cat 70", hs, 0, False, None, rng, sty)
    assert lw.name == "hand-0" and lw.donated == 0 and lw.origin == "... pp"
    s = _gen().line("cat 70", rng, style=hs[0].style(rng), letters=lw)
    assert s["writer"] == "hand-0" and s["spans"][4] and s["spans"][5]
    # fonts only: every lacking character is a font's skeleton, from the hand's own fonts
    sty0 = _styler(0.0)
    lw = H.plan_line("cat 70", hs, 1, False, None, rng, sty0)
    assert lw.origin == "... ff" and lw.sources[1][1] in sty0.hand_fonts(1)
    # a character no source has: no line
    assert H.plan_line("cat @", hs, 0, False, None, rng, sty) is None


def test_person_share_is_per_line():
    hs, sty = _styled_hands(), _styler(0.5)
    rng = np.random.default_rng(4)
    kinds = [H.plan_line("70", hs, 0, False, None, rng, sty).origin for _ in range(400)]
    assert all(k in ("pp", "ff") for k in kinds)
    assert 0.4 < kinds.count("pp") / 400 < 0.6


def test_mixed_styled_line_marks_each_words_hand():
    hs, sty = _styled_hands(3), _styler()
    rng = np.random.default_rng(3)
    lw = H.plan_line("cat 70 sat 7", hs, 0, True, None, rng, sty)
    assert lw.name.startswith("hands-0,") and lw.origin == "... pp ... p"
    assert set(lw.sources) == {lw.of[4], lw.of[11]}


def test_join_only_keeps_digits_apart():
    """a hand joining every close pair still writes digits pen-up between them"""
    hs = _styled_hands(1)
    sty = _styler()
    hs[0].join = 1.0
    g = _gen()
    rng = np.random.default_rng(1)
    for only, apart in (("", False), (SY.LETTERS, True)):
        hs[0].join_only = only
        lw = H.LineWriter("7070", hs, [0], None, None, warp=0.0, styler=sty, sources={0: ("person", 0)})
        s = g.line("7070", np.random.default_rng(5), style=hs[0].style(rng), letters=lw)
        assert all(len(set(s["spans"][k]) & set(s["spans"][k + 1])) == 0 for k in range(3)) == apart


def test_styled_render_records_origin(tmp_path):
    hs, sty = _styled_hands(2), _styler()
    sty.prepare_all(hs)
    jobs = [("cat 70", "number", 1, 0, False), ("toast", "prose", 2, 1, False), ("cat 7 sat", "prose", 3, 0, True)]
    m = H.render(tmp_path / "set", jobs, _gen(), hs, None, 2, {"x": 1}, sty)
    assert m["lines"] == 3 and m["donor_lines"] == 0 and m["origin_characters"] == {".": 14, "p": 3}
    rows = [json.loads(x) for x in (tmp_path / "set" / "rows.jsonl").read_text().splitlines()]
    assert [r["origin"] for r in rows] == ["... pp", ".....", "... p ..."]
    assert rows[0]["writer"] == "hand-0" and rows[1]["writer"] == "hand-1"


def test_unstyled_rows_have_no_origin(tmp_path):
    hs = _styled_hands(1)
    m = H.render(tmp_path / "set", [("cat", "prose", 1, 0, False)], _gen(), hs, None, 1, {})
    assert "origin_characters" not in m
    assert "origin" not in json.loads((tmp_path / "set" / "rows.jsonl").read_text().splitlines()[0])


class _Lines:
    """A made-up text generator: every 9th line outside the alphabet."""
    train_s = ["the cat sat on the mat", "a dog ran"]

    def lines(self, n, seed, shares):
        rng = np.random.default_rng(seed)
        counts = {k: int(round(n * v)) for k, v in shares.items()}
        counts[max(counts, key=counts.get)] += n - sum(counts.values())
        out = [(("badé" if i % 9 == 0 else self.one(k, rng)), k) for k, c in counts.items() for i in range(c)]
        rng.shuffle(out)
        return out[: int(n * 0.97)]   # and a few short, as lines() drops some

    def one(self, kind, rng):
        return f"{kind} {int(rng.integers(100))}"


def test_kind_texts_gives_exact_counts():
    shares = {"prose": 0.5, "phone": 0.017, "lone": 0.06, "words": 0.423}
    out = H.kind_texts(_Lines(), 1000, 3, shares, alphabet="abcdefghijklmnopqrstuvwxyz0123456789 ")
    got = {k: sum(1 for _, x in out if x == k) for k in shares}
    assert got == {"prose": 500, "phone": 17, "lone": 60, "words": 423}
    assert all("é" not in t for t, _ in out)
    # a text the caller does not take is drawn again
    out = H.kind_texts(_Lines(), 200, 3, {"lone": 1.0}, ok=lambda t: not t.endswith("7"),
                       alphabet="abcdefghijklmnopqrstuvwxyz0123456789 ")
    assert len(out) == 200 and not any(t.endswith("7") for t, _ in out)


def test_kind_texts_floor_gives_every_character_its_count():
    class Few(_Lines):
        def one(self, kind, rng):
            return "a" if kind == "lone" else "ab ab"
    al = "abcxyz "
    out = H.kind_texts(Few(), 300, 1, {"lone": 0.2, "words": 0.8}, alphabet=al, floor=5)
    c = "".join(t for t, _ in out)
    assert all(c.count(x) >= 5 for x in "abcxyz")
    assert sum(1 for _, k in out if k == "lone") == 60          # kinds keep their counts
    # a character the caller does not take is not forced in
    out = H.kind_texts(Few(), 300, 1, {"lone": 0.2, "words": 0.8}, ok=lambda t: "z" not in t, alphabet=al, floor=5)
    assert "z" not in "".join(t for t, _ in out)


def test_person_source_leaves_out_instances_unlike_the_models_stroke_count():
    sh = _shapes()
    bar = np.array([[0.3, -0.3], [0.3, 2.8]], float)
    dollar = [sh["7"][0][0], bar]                          # two strokes, as the model's version
    samples = [_sample("$", [dollar]), _sample("$", [[q * 1.1 for q in dollar]]),
               _sample("$5", [[dollar[0]], [bar]])]         # the bar given to the next character
    rows = _model_rows({"$": (dollar, 2), "x": (sh["x"][0], 1), "a": (sh["a"][0], 1), "o": (sh["o"][0], 1)})
    samples.append(_sample("xao", [sh["x"][0], sh["a"][0], sh["o"][0]]))
    src, cnt = SY.person_source(samples, rows)
    assert src.count("$") == 2 and all(len(st) == 2 for st in src.chars["$"])
    assert cnt["stroke_count_unlike_model"] == 1
    # written among others, only the most used version's count: a 4 in one stroke there is
    # more likely a cut missing its stem than the person's other way
    four = [np.array([[0.6, 0.0], [0.6, 2.0], [0.0, 0.6], [0.9, 0.6]], float)]
    four2 = [np.array([[0.5, 2.0], [0.0, 0.6], [0.9, 0.6]], float), np.array([[0.6, 1.2], [0.6, 0.0]], float)]
    rows = _model_rows({"x": (sh["x"][0], 1), "a": (sh["a"][0], 1), "o": (sh["o"][0], 1)})
    rows.append({"char": "4", "covered": True, "variants": [{"strokes": [q.tolist() for q in four2], "use": 5},
                                                            {"strokes": [q.tolist() for q in four], "use": 1}]})
    src, cnt = SY.person_source([_sample("4", [four]), _sample("x4", [sh["x"][0], four]),
                                 _sample("x4", [sh["x"][0], four2]), _sample("xao", [sh["x"][0], sh["a"][0], sh["o"][0]])], rows)
    assert sorted(len(st) for st in src.chars["4"]) == [1, 2] and cnt["stroke_count_unlike_model"] == 1
