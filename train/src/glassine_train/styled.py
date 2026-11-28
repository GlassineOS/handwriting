"""Characters a hand never wrote, written in that hand's style (spec 001 FR-020): a shape of
the character from a *source* moved into the hand's global style, instead of a donor font.

A letter model (a hand, hands.py) has versions only of the characters its writer wrote; a
BRUSH writer wrote no digits and few symbols. A whole writer's data set needs every
character in the writer's style, so the shape comes from somewhere else and the style from
the hand:

**Sources** (`Source`): shapes of characters in one style, in x-heights from the baseline,
y up, each character with one or more *instances* (as written, not averaged):
- a person's letter samples (`person_source`): every character the samples write with
  strokes of its own (a stroke two characters share is neither's), in as many strokes as a
  version of it in the person's letter model, is an instance, as written,
  not averaged; the person's letter model (built from the same samples) gives each
  character's size and place on the baseline, and the heights (its line metrics);
- a font's skeleton glyphs (`font_source`), one instance per character, put to x-heights by
  the font's small letters (the recognizer's, inkmeasure.SMALL): the median height of their
  instances is one x-height.

**The transfer** (`Transfer`, `prepare`): the recognizer's base-glyph rule
(recognizer/src/hw/base.c, the one it uses for characters a person lacks) plus width,
slant and loop direction, each measured the same way on both sides (`measure`):
Heights are the letter models' line metrics where there are any (`with_metrics`), else
measured on the shapes (`measure`).
1. the source's lean taken out: a shear that makes its letters' downstroke lean 0 (the
   recognizer's slant formula, letters.c: sum dx*dy / sum dy^2 over steep downward steps;
   solved by bisection, as the steep-step filter makes the lean not move one for one with a
   shear);
2. heights: capitals and digits scale uniformly by the hand's cap height over the source's;
   everything else keeps its x-height, the part above it stretched to the hand's ascender
   and the part below the baseline to its descender;
3. widths: lowercase by the paired median, over the letters both have, of the hand's width
   over the source's (slant taken out); capitals and digits the same over capitals, as width
   per cap height;
4. the hand's lean put in: the shear that gives the sized source letters the hand's lean;
5. 0, o and O drawn the other way round when the hand draws its o the other way (point
   order only).
The generator then gives each written letter its own smooth displacement (hands.WARP) as it
does the hand's own versions.

**What a transfer cannot give**: how this writer would build a character they never wrote
(an open or closed 4, a crossed 7, the strokes of an @) is not in their ink; every hand gets
the source's construction, resized, sheared and displaced. With many fonts' skeletons as a
second kind of source, the hands' digits need not all descend from one person's
construction (`Styler.person_share`: the share of lines whose characters come from a
person's source).

Nothing here names a person: a source is "a person's samples" or "a font". What a person's
source writes is theirs and stays where their samples are (private).
"""

from dataclasses import dataclass

import numpy as np

LOWER = "abcdefghijklmnopqrstuvwxyz"
UPPER = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
DIGITS = "0123456789"
LETTERS = LOWER + UPPER
SMALL = "acemnorsuvwxz"  # inkmeasure.SMALL: the recognizer's small letters
ASCENDERS = "bdfhklt"
DESCENDERS = "gjpqy"
LOOPED = "0oO"  # drawn the hand's way round (step 5)
MIN_STROKES_POINTS = 2
SIZE_KEEP = 0.3  # how much of an instance's size against its character's median a person's
                 # source keeps: (size / median) ** SIZE_KEEP (samples written alone in
                 # different sessions vary twofold, p90/p10, far more than letters in a line)


def uniform(ch: str) -> bool:
    """Scaled uniformly by the cap height (base.c): capitals and digits."""
    return ch in UPPER or ch in DIGITS


def shear(strokes: list[np.ndarray], s: float) -> list[np.ndarray]:
    return [np.c_[q[:, 0] + s * q[:, 1], q[:, 1]] for q in strokes]


def _steps(strokes: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    d = [np.diff(q, axis=0) for q in strokes if len(q) > 1]
    if not d:
        return np.zeros(0), np.zeros(0)
    d = np.concatenate(d)
    return d[:, 0], d[:, 1]


def _lean(dx: np.ndarray, dy: np.ndarray, w: np.ndarray | None = None) -> float:
    """letters.c's slant over steps (y up): sum dx*dy / sum dy^2 over steep downward steps."""
    k = (dy < 0) & (-dy > 2 * np.abs(dx))
    ww = 1.0 if w is None else w[k]
    num = float(np.sum(ww * dx[k] * dy[k]))
    den = float(np.sum(ww * dy[k] ** 2))
    return num / den if den > 0 else 0.0


def lean(strokes: list[np.ndarray]) -> float:
    """The downstroke lean of strokes (x-heights, y up): positive leans right."""
    dx, dy = _steps(strokes)
    return _lean(dx, dy)


def _solve(dx: np.ndarray, dy: np.ndarray, w: np.ndarray, target: float) -> float:
    """The shear t (x += t*y) for which the steps' lean is target, by bisection."""
    f = lambda t: _lean(dx + t * dy, dy, w) - target
    lo, hi = -0.8, 0.8
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if f(mid) < 0 else (lo, mid)
    return (lo + hi) / 2


def loop_dir(strokes: list[np.ndarray]) -> int:
    """+1 counter-clockwise (y up), -1 clockwise, 0 none: the sign of the first stroke's area."""
    q = strokes[0]
    a = 0.5 * float(np.sum(q[:-1, 0] * q[1:, 1] - q[1:, 0] * q[:-1, 1]))
    return int(np.sign(a))


def _wmedian(v, w) -> float:
    v, w = np.asarray(v, float), np.asarray(w, float)
    o = np.argsort(v)
    c = np.cumsum(w[o])
    return float(v[o][np.searchsorted(c, c[-1] / 2)])


@dataclass
class Measures:
    """A style's global measures, x-heights from the baseline (y up)."""
    cap: float
    ascender: float
    descender: float
    lean: float
    widths: dict          # char: deslanted width (letters)
    loop: int             # how its o is drawn (loop_dir), 0 when unknown


def measure(chars: dict[str, list[tuple[list[np.ndarray], float]]], fallback: dict | None = None) -> Measures:
    """Measures of shapes {char: [(strokes, weight)]} (x-heights, y up): cap height = the
    weighted median top of the capitals, ascender = of b d f h k l t, descender = the weighted
    median bottom of g j p q y; the lean over all letters' steps (weights by instance); widths
    with that lean taken out. `fallback` (a letter model's metrics: cap_height, ascender,
    descender) for a style with too few of a kind (under 3 characters)."""
    fb = fallback or {}

    def tops(which, f, key, default):
        v, w = [], []
        for ch in which:
            for st, wt in chars.get(ch, []):
                p = np.concatenate(st)
                v.append(f(p[:, 1]))
                w.append(wt)
        if len({ch for ch in which if ch in chars}) < 3 and fb.get(key) is not None:
            return float(fb[key])
        return _wmedian(v, w) if v else default

    cap = tops(UPPER, np.max, "cap_height", 2.6)
    asc = tops(ASCENDERS, np.max, "ascender", 2.7)
    desc = tops(DESCENDERS, np.min, "descender", -1.5)
    dxs, dys, ws = [], [], []
    for ch in LETTERS:
        for st, wt in chars.get(ch, []):
            dx, dy = _steps(st)
            dxs.append(dx)
            dys.append(dy)
            ws.append(np.full(len(dx), wt))
    sl = 0.0
    if dxs:
        sl = _lean(np.concatenate(dxs), np.concatenate(dys), np.concatenate(ws))
    widths = {}
    for ch in LETTERS:
        if ch in chars:
            v = [float(np.ptp(np.concatenate(shear(st, -sl))[:, 0])) for st, _ in chars[ch]]
            widths[ch] = float(np.average(v, weights=[w for _, w in chars[ch]]))
    lp = 0
    if "o" in chars:
        lp = int(np.sign(sum(w * loop_dir(st) for st, w in chars["o"])))
    return Measures(cap=cap, ascender=asc, descender=desc, lean=sl, widths=widths, loop=lp)


def with_metrics(m: Measures, metrics: dict | None) -> Measures:
    """m with the heights of a letter model's metrics (the recognizer's measure on written
    lines: cap_height, ascender, descender) where it has them: a letter model's versions mix
    characters written alone, often larger, with those in lines."""
    if metrics:
        for k, f in (("cap_height", "cap"), ("ascender", "ascender"), ("descender", "descender")):
            if metrics.get(k) is not None:
                setattr(m, f, float(metrics[k]))
    return m


class Source:
    """Shapes of characters in one style: {char: [instance strokes]} (baseline 0, y up), in
    x-heights, or in any unit when `xh` is not given: then put to x-heights by its small
    letters (module docstring). `kind`: "person" or "font"; `name`: how lines record it."""

    def __init__(self, name: str, kind: str, chars: dict[str, list[list[np.ndarray]]], xh: float | None = None,
                 metrics: dict | None = None):
        if xh is None:
            hs = [float(np.ptp(np.concatenate(st)[:, 1])) for ch in SMALL for st in chars.get(ch, [])]
            hs = [h for h in hs if h > 0]
            if len(hs) < 3:
                raise ValueError(f"{name}: too few small letters to find its x-height")
            xh = float(np.median(hs))
        self.name, self.kind = name, kind
        self.chars = {ch: [[np.asarray(q, float)[:, :2] / xh for q in st] for st in v]
                      for ch, v in chars.items() if v}
        self.measures = with_metrics(measure({ch: [(st, 1.0) for st in v] for ch, v in self.chars.items()}), metrics)

    def covers(self, ch: str) -> bool:
        return ch in self.chars

    def count(self, ch: str) -> int:
        return len(self.chars.get(ch, []))

    def instance(self, ch: str, rng) -> tuple[int, list[np.ndarray]]:
        v = self.chars[ch]
        i = int(rng.integers(len(v)))
        return i, [q.copy() for q in v[i]]


def _extent(st: list[np.ndarray]) -> float:
    p = np.concatenate(st)
    return float(max(np.ptp(p[:, 0]), np.ptp(p[:, 1])))


def model_strokes(rows: list[dict]) -> dict[str, tuple[set[int], int]]:
    """{char: (the stroke counts of its versions, that of its most used version)} of a
    letter model's file rows."""
    out = {}
    for r in rows:
        if "char" in r and r.get("covered") and r.get("variants"):
            n = [(sum(1 for q in v["strokes"] if len(q)), float(v.get("use", 1))) for v in r["variants"]]
            out[r["char"]] = ({k for k, _ in n}, max(n, key=lambda x: x[1])[0])
    return out


def model_anchors(rows: list[dict]) -> dict[str, tuple[float, float]]:
    """{char: (size, bottom)} of a letter model's file rows (docs/recognizer.md, "Model
    file"; x-heights, baseline 0, y up): the use-weighted median extent (the larger of width
    and height) and bottom of its versions."""
    out = {}
    for r in rows:
        if "char" in r and r.get("covered") and r.get("variants"):
            sz, bt, w = [], [], []
            for v in r["variants"]:
                st = [np.asarray(q, float)[:, :2] for q in v["strokes"] if len(q)]
                if st:
                    sz.append(_extent(st))
                    bt.append(float(np.concatenate(st)[:, 1].min()))
                    w.append(max(1.0, float(v.get("use", 1))))
            if sz:
                out[r["char"]] = (_wmedian(sz, w), _wmedian(bt, w))
    return out


def person_source(samples: list[dict], letters: list[dict], name: str = "person") -> tuple[Source, dict]:
    """A person's samples (the recognizer's sample format: text, strokes, spans) as a source,
    with the person's letter model (its file's rows, built from the same samples) as the
    measure of size and place: every character written with strokes of its own (a stroke two
    characters share is neither's) and in as many strokes as one of the model's versions of
    it (a sample's spans can miss a stroke, a $ without its bar, or hold another's; written
    among other characters, as many as its most used version) is one instance, as written; each character's instances
    are scaled so their median extent is the model's for that character, each keeping its
    size against the others damped (SIZE_KEEP), those written alone (a one-character sample) apart from
    those written among others, as a character alone is written at a size of its own; each
    sits with its bottom where the model's versions of it do (a sample's guide is no baseline
    to trust: people write above or across it). Characters the model has no versions of
    are left out. The capitals' sizes are scaled together so their median top is the model's
    cap height on lines (its versions mix capitals written alone, often far larger), and the
    source's heights are the model's line metrics (with_metrics). Returns (source, counts)."""
    anchor = model_anchors(letters)
    nstrokes = model_strokes(letters)
    metrics = next((r["metrics"] for r in letters if "metrics" in r), {})
    # capitals: sized together so their tops' median is the model's cap height on lines
    caps = [(c, a) for c, a in anchor.items() if c in UPPER]
    if caps and metrics.get("cap_height"):
        tops = [a[0] + a[1] for _, a in caps]   # extent + bottom: about the top of a capital
        f = float(metrics["cap_height"]) / float(np.median(tops))
        anchor.update({c: (a[0] * f, a[1] * f) for c, a in caps})
    raw: dict[str, list[list[np.ndarray]]] = {}
    used = skipped = shared = unlike = 0
    for s in samples:
        text, spans = s.get("text") or "", s.get("spans") or []
        strokes = [np.asarray(q, float)[:, :2] for q in s.get("strokes") or []]
        if not text or len(spans) != len(text) or not strokes:
            skipped += 1
            continue
        uses = np.zeros(len(strokes), int)
        for sp in spans:
            for j in sp:
                if 0 <= j < len(strokes):
                    uses[j] += 1
        used += 1
        for ch, sp in zip(text, spans):
            if ch == " " or not sp:
                continue
            if any(not (0 <= j < len(strokes)) or uses[j] != 1 for j in sp):
                shared += 1
                continue
            st = [np.c_[strokes[j][:, 0], -strokes[j][:, 1]] for j in sp if len(strokes[j]) >= MIN_STROKES_POINTS]
            alone = len(text.strip()) == 1
            if ch in nstrokes and (len(st) not in nstrokes[ch][0] or (not alone and len(st) != nstrokes[ch][1])):
                unlike += 1   # a span missing a stroke (a $ without its bar) or holding another's
                continue
            if st and _extent(st) > 0:
                raw.setdefault((ch, len(text.strip()) == 1), []).append(st)
    chars, unanchored = {}, 0
    for (ch, alone), v in sorted(raw.items()):
        if ch not in anchor:
            unanchored += len(v)
            continue
        size, bottom = anchor[ch]
        med = float(np.median([_extent(st) for st in v]))
        for st in v:
            e = _extent(st)
            f = size / med * (e / med) ** (SIZE_KEEP - 1)   # = size * (e/med)^SIZE_KEEP / e
            p = np.concatenate(st)
            x0, y0 = float(p[:, 0].min()), float(p[:, 1].min())
            chars.setdefault(ch, []).append([np.c_[(q[:, 0] - x0) * f, (q[:, 1] - y0) * f + bottom] for q in st])
    src = Source(name, "person", chars, xh=1.0, metrics=metrics)
    return src, {"samples": used, "left_out": skipped, "shared_stroke_characters": shared,
                 "instances": sum(len(v) for v in chars.values()), "characters": len(chars),
                 "without_model_versions": unanchored, "stroke_count_unlike_model": unlike}


def font_source(name: str, table: dict) -> Source:
    """A font's glyph table (glassine_synth glyphs: em, y down, baseline 0) as a source of one
    instance per character."""
    chars = {}
    for ch, g in table.items():
        if ch != " " and g is not None and g.strokes:
            st = [np.c_[q[:, 0], -q[:, 1]] for q in g.strokes if len(q) >= MIN_STROKES_POINTS]
            if st:
                chars[ch] = [st]
    return Source(name, "font", chars)


def hand_measures(lw) -> Measures:
    """A letter model's (gen.LetterWriter's) measures on its versions, weighted by use."""
    from glassine_synth.ink import XH
    chars = {ch: [([np.c_[q[:, 0] / XH, -q[:, 1] / XH] for q in g.strokes], float(p))
                  for g, p in zip(gs, ps) if g.strokes]
             for ch, (gs, ps) in lw.chars.items()}
    return with_metrics(measure({c: v for c, v in chars.items() if v}, lw.metrics), lw.metrics)


@dataclass
class Transfer:
    """How a source's shapes are moved into one hand's style (module docstring, steps 1-5)."""
    s0: float
    s1: float
    k: float
    up: float
    down: float
    fl: float
    fu: float
    flip: bool

    def apply(self, strokes: list[np.ndarray], ch: str) -> list[np.ndarray]:
        st = shear(strokes, self.s0)
        out = []
        for q in st:
            x, y = q[:, 0].copy(), q[:, 1].copy()
            if uniform(ch):
                x, y = x * self.k * self.fu, y * self.k
            else:
                y = np.where(y > 1, 1 + (y - 1) * self.up, np.where(y < 0, y * self.down, y))
                x = x * self.fl
            out.append(np.c_[x, y])
        out = shear(out, self.s1)
        if ch in LOOPED and self.flip:
            out = [q[::-1].copy() for q in out]
        lo = min(float(q[:, 0].min()) for q in out)
        return [np.c_[q[:, 0] - lo, q[:, 1]] for q in out]


def _factor(a: dict, b: dict, which: str, na: float = 1.0, nb: float = 1.0) -> float:
    f = [(b[c] / nb) / (a[c] / na) for c in which if c in a and c in b and a[c] > 0.05]
    return float(np.median(f)) if f else 1.0


SIZED_PER_CHAR = 4  # instances of each letter the lean is solved on (step 4)


def prepare(src: Source, dst: Measures) -> Transfer:
    """The transfer of src's shapes into the style dst (module docstring)."""
    m = src.measures
    letters = [st for ch in LETTERS for st in src.chars.get(ch, [])[:SIZED_PER_CHAR]]
    dx, dy = _steps([q for st in letters for q in st])
    s0 = _solve(dx, dy, None, 0.0)
    t = Transfer(s0=s0, s1=0.0, k=dst.cap / m.cap if m.cap > 0 else 1.0,
                 up=(dst.ascender - 1) / (m.ascender - 1) if m.ascender > 1 else 1.0,
                 down=dst.descender / m.descender if m.descender < 0 else 1.0,
                 fl=_factor(m.widths, dst.widths, LOWER), fu=_factor(m.widths, dst.widths, UPPER, m.cap, dst.cap),
                 flip=bool(m.loop and dst.loop and m.loop != dst.loop))
    sized = [q for ch in LETTERS for st in src.chars.get(ch, [])[:SIZED_PER_CHAR] for q in t.apply(st, ch)]
    dx, dy = _steps(sized)
    t.s1 = _solve(dx, dy, None, dst.lean)
    return t


class Styler:
    """Sources for the characters hands lack: `persons` (a person's sources) and `fonts`
    (font sources); per line a person's source with chance `person_share`, else a font. Each
    hand writes from `fonts_per_hand` fonts of its own (drawn once from the seed), so a hand
    keeps its constructions as a writer does; a character none of them has comes from any
    font that has it."""

    def __init__(self, persons: list[Source], fonts: list[Source], person_share: float = 0.5,
                 fonts_per_hand: int = 6, seed: int = 0):
        if not persons and not fonts:
            raise ValueError("a styler needs a source")
        self.persons, self.fonts = persons, fonts
        self.person_share = person_share if persons and fonts else (1.0 if persons else 0.0)
        self.fonts_per_hand, self.seed = fonts_per_hand, seed
        self._t, self._hand_fonts, self._m = {}, {}, {}

    def hand_fonts(self, n: int) -> list[int]:
        if n not in self._hand_fonts:
            rng = np.random.default_rng([self.seed, n, 2])
            k = min(self.fonts_per_hand, len(self.fonts))
            self._hand_fonts[n] = sorted(int(i) for i in rng.choice(len(self.fonts), size=k, replace=False)) if k else []
        return self._hand_fonts[n]

    def transfer(self, kind: str, si: int, hand) -> Transfer:
        key = (kind, si, hand.n)
        if key not in self._t:
            if hand.n not in self._m:
                self._m[hand.n] = hand_measures(hand.lw)
            src = (self.persons if kind == "person" else self.fonts)[si]
            self._t[key] = prepare(src, self._m[hand.n])
        return self._t[key]

    def prepare_all(self, hands):
        """Every transfer the hands may need, made once (before workers fork)."""
        for h in hands:
            for si in range(len(self.persons)):
                self.transfer("person", si, h)
            for si in self.hand_fonts(h.n):
                self.transfer("font", si, h)

    def pick(self, need: dict, rng) -> dict | None:
        """The sources of one line: need {hand index in the line's hands: (hand, chars it
        lacks)}; {hand index: (kind, source index)} or None when no source has them."""
        if not need:
            return {}
        kinds = ["person", "font"] if rng.random() < self.person_share else ["font", "person"]
        for kind in kinds:
            out = {}
            for hi, (hand, chars) in need.items():
                if kind == "person":
                    ok = [i for i, s in enumerate(self.persons) if all(s.covers(c) for c in chars)]
                else:
                    ok = [i for i in self.hand_fonts(hand.n) if all(self.fonts[i].covers(c) for c in chars)]
                    if not ok:
                        ok = [i for i, s in enumerate(self.fonts) if all(s.covers(c) for c in chars)]
                if not ok:
                    break
                out[hi] = (kind, ok[int(rng.integers(len(ok)))])
            else:
                return out
        return None

    def strokes(self, kind: str, si: int, hand, ch: str, rng) -> list[np.ndarray]:
        """ch from source (kind, si) in the hand's style: x-heights, baseline 0, y up."""
        src = (self.persons if kind == "person" else self.fonts)[si]
        _, st = src.instance(ch, rng)
        return self.transfer(kind, si, hand).apply(st, ch)
