"""A human stroke order for ink whose order was lost (reorder.py), on made-up ink only."""

import json

import numpy as np

from glassine_train import brush, realink, reorder
from glassine_train.inkstore import InkStore

from test_writerseval import _drawing, _write

XH = 10.0  # the made-up writer's x-height in pixels


def _line():
    """"in it" in BRUSH's sorted order: i stem, i dot, n, i stem, i dot, t stem, t bar (pixels, y down)."""
    strokes = [
        ([(0, 10), (0, 5), (0, 0)], 0),             # i
        ([(0, -5), (0.5, -5)], 0),                  # its dot
        ([(3, 10), (3, 0), (6, 0), (6, 10)], 1),    # n
        ([(12, 10), (12, 5), (12, 0)], 3),          # i
        ([(12, -5), (12.5, -5)], 3),                # its dot
        ([(16, -3), (16, 4), (16, 10)], 4),         # t
        ([(14, 0), (16, 0), (18, 0)], 4),           # its bar
    ]
    xy = np.array([p for q, _ in strokes for p in q], float)
    ends = np.array([k == len(q) - 1 for q, _ in strokes for k in range(len(q))])
    owner = np.array([c for q, c in strokes for _ in q])
    return brush.Line("7", "1", "in it", xy, ends, owner)


def _order(old, new):
    """the stored stroke index of each stroke of `new`, by its first point"""
    firsts = [tuple(old.xy[i[0]]) for i in brush.strokes_of(old)]
    return [firsts.index(tuple(new.xy[i[0]])) for i in brush.strokes_of(new)]


def _same_ink(a, b):
    return sorted(map(tuple, np.c_[a.xy, a.owner])) == sorted(map(tuple, np.c_[b.xy, b.owner])) and len(a.xy) == len(b.xy)


def test_dots_go_to_their_words_end_and_nothing_else_moves():
    ln = _line()
    hb = reorder.Habit(dot=1.0, bar=1.0, other=1.0, end=1.0, ltr=1.0)
    st = {}
    new = reorder.humanize(ln, XH, hb, np.random.default_rng(0), st)
    # the first i's dot after the n (its word's end), the second after the t and its bar; the t's bar is in the
    # word's last run, so it stays; never past the word
    assert _order(ln, new) == [0, 2, 1, 3, 5, 6, 4]
    assert _same_ink(ln, new) and new.text == ln.text
    assert st["dot:eligible"] == 2 and st["dot:deferred"] == 2 and st.get("bar:eligible", 0) == 0
    # every stroke ends where it ended: the pen lifts as many times
    assert new.ends.sum() == ln.ends.sum() == 7


def test_a_writer_who_never_defers_keeps_the_stored_order():
    ln = _line()
    new = reorder.humanize(ln, XH, reorder.Habit(0.0, 0.0, 0.0, 1.0, 1.0), np.random.default_rng(0))
    assert new is ln


def test_marks_at_one_place_go_right_to_left_when_the_writer_does():
    # two i's before a final n: both dots at the word's end, the right one first
    strokes = [([(0, 10), (0, 0)], 0), ([(0, -5), (0.5, -5)], 0), ([(4, 10), (4, 0)], 1), ([(4, -5), (4.5, -5)], 1),
               ([(7, 10), (7, 0), (10, 0), (10, 10)], 2)]
    xy = np.array([p for q, _ in strokes for p in q], float)
    ends = np.array([k == len(q) - 1 for q, _ in strokes for k in range(len(q))])
    ln = brush.Line("7", "2", "iin", xy, ends, np.array([c for q, c in strokes for _ in q]))
    rtl = reorder.humanize(ln, XH, reorder.Habit(1.0, 0.0, 0.0, 1.0, 0.0), np.random.default_rng(0))
    ltr = reorder.humanize(ln, XH, reorder.Habit(1.0, 0.0, 0.0, 1.0, 1.0), np.random.default_rng(0))
    assert _order(ln, rtl) == [0, 2, 4, 3, 1] and _order(ln, ltr) == [0, 2, 4, 1, 3]


def test_habits_are_fixed_per_writer_and_seed_and_differ_between_writers():
    a = [reorder.habit(f"brush:{w}", 0) for w in range(300)]
    assert a == [reorder.habit(f"brush:{w}", 0) for w in range(300)]
    assert a != [reorder.habit(f"brush:{w}", 1) for w in range(300)]
    dots = np.array([h.dot for h in a])
    assert 0.0 <= dots.min() and dots.max() <= 1.0
    assert 0.02 < np.mean(dots == 0) < 0.12          # a few writers never defer
    assert 0.3 < np.median(dots) < 0.8 and np.std(dots) > 0.25   # most do, and they differ
    assert all(0.5 <= h.end <= 1.0 and 0.0 <= h.ltr <= 1.0 for h in a)


def test_the_same_seed_gives_the_same_order():
    ln = _line()
    hb = reorder.Habit(0.5, 0.5, 0.0, 0.9, 0.5)
    o = [_order(ln, reorder.humanize(ln, XH, hb, np.random.default_rng([3, k]))) for k in range(20)]
    assert o == [_order(ln, reorder.humanize(ln, XH, hb, np.random.default_rng([3, k]))) for k in range(20)]
    assert len({tuple(x) for x in o}) > 1


def test_brushset_humanized_keeps_every_lines_ink(tmp_path):
    texts = ["hi there", "it is time", "quiet morning", "lazy dog"]
    files = {(str(w), str(i)): _drawing(t) for w in range(1, 21) for i, t in enumerate(texts)}
    _write(tmp_path, files)
    a = realink.write_brush(tmp_path / "BRUSH", tmp_path / "s", seed=1, copies=2, held_texts=0.3)
    b = realink.write_brush(tmp_path / "BRUSH", tmp_path / "h", seed=1, copies=2, held_texts=0.3, order="humanized")
    assert a["train"]["lines"] == b["train"]["lines"] and "order_stats" in b
    sa, sb = InkStore(tmp_path / "s" / "train"), InkStore(tmp_path / "h" / "train")
    assert json.loads((tmp_path / "h" / "train" / "meta.json").read_text())["order"] == "humanized"
    for i in range(len(sa)):
        pa = sorted(map(tuple, np.round(np.concatenate([q[:, :2] for q in sa.strokes(i)]), 4)))
        pb = sorted(map(tuple, np.round(np.concatenate([q[:, :2] for q in sb.strokes(i)]), 4)))
        assert pa == pb and sa.rows[i]["text"] == sb.rows[i]["text"]
