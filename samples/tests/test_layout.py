#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host acceptance of the layout rule (spec 011 FR-006b, FR-006c, SC-011): on every page, in every state a test
can build, in each voice, upright and turned, on the least supported window and the usual ones,

  * nothing is drawn outside the window,
  * no touch target lies outside the window, and no two touch targets overlap,
  * a writing page keeps its writing area its least height (a third of the window upright, the larger part of
    the width turned) with the longest prompt, the most unsure words and the most choices shown,
  * the writing area does not change size or place when choices, messages or notes appear and go,
  * the decorations stay inside their surface and under the content (they are never touch targets).

Synthetic data only. The pages are laid out in English and once more in German (spec 011 FR-036).

    python3 tests/test_layout.py        (needs GTK, cairo and glassine_ui, else it is skipped)"""

import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

try:
    import cairo
    import gi
    gi.require_version("Gtk", "4.0")
    from glassine_hwsamples import assist as AS, ui as U, warm as W, prompts as P, deco as DC, i18n
except (ImportError, ValueError) as e:
    raise unittest.SkipTest("no GTK, cairo or glassine_ui: %s" % e)

MIN_UP, MIN_TURNED = (640, 800), (936, 650)               # the least supported window (spec 011 FR-006b)
SIZES = (MIN_UP, MIN_TURNED, (702, 884), (702, 936), (936, 702), (1248, 702))
VOICES = ("white", "editorial", "stationery", "scrapbook")
TOL = 3                                                  # design px: a shadow's blur, a rounded edge
LONG = "Meet me at the garden gate at ten, and bring the quiet zebra and the very long umbrella. " * 3


def longest_prompts():
    """the longest shipped prompt of each language, as a Write something sheet shows it"""
    import shutil
    import tempfile
    d = Path(tempfile.mkdtemp(prefix="hw-layout-models-"))
    out = []
    try:
        for lang in ("en", "de"):
            shutil.copytree(ROOT / "prompts" / lang, d / lang / "prompts")
            got = W.load_prompts(lang, str(d))
            if got:
                out.append(max(got, key=lambda p: len(p[1])))
    finally:
        shutil.rmtree(d, ignore_errors=True)
    return out


def unsure(n, alts=4):
    return [{"line": i, "text": "x", "words": ["trairnaaaaa", "bbbbbbbbb", "cc"],
             "alts": ["train", "trains", "trainer", "terrain", "trainee", "trained"][:alts]} for i in range(n)]


def choices(n):
    return [AS.Choice("correct" if i < n // 2 else "predict", "choice%d" % i if i % 3 else "a-rather-long-choice-label",
                      "t%d" % i) for i in range(n)]


def state(screen, voice, how=None):
    """the UI in a screen of the design, with a stress put on it"""
    u = U.demo(screen, voice)
    if how == "unsure":
        u.neat_unsure = unsure(3)
    elif how == "unsure-more":
        u.neat_unsure = unsure(2, 6)
        u.msg = "Something went wrong while neatening your writing; try again in a moment please. " * 2
    elif how == "msg":
        u.msg = "Something went wrong. " * 12
    elif how == "note":
        u.sheet_note = "A long note about what is kept. " * 12
    elif how == "busy":
        u.neat_busy = True
    elif how == "orig":
        u.neat_orig = True
    elif how == "choices":
        u.see_round = {"text": u.see_text, "choices": choices(14)}
        u.msg = "A long message. " * 10
    elif how == "long":
        u.see_text = u.see_base = LONG
        u.see_round = {"text": u.see_text, "choices": choices(8)}
    elif how == "prompt":
        kind, text = longest_prompts()[0]
        u.play = {"kind": "something", "prompt": (kind, text)}
    elif how == "prompt-de":
        kind, text = longest_prompts()[-1]
        u.play = {"kind": "something", "prompt": (kind, text)}
    return u


WRITING = {"play.neat": ("", "unsure", "unsure-more", "msg", "note", "busy", "orig"),
           "play.unsure": ("", "unsure-more", "msg"),
           "play.something": ("", "msg", "note", "prompt", "prompt-de", "orig"),
           "play.verse": ("", "unsure", "prompt"),
           "neat.write": ("", "unsure", "msg"), "neat.original": ("", "unsure"),
           "see.hand": ("", "choices", "long", "msg", "prompt"), "see.strip": ("", "choices", "long", "msg", "unsure", "prompt-de")}


def probe(u, size):
    """(ink extents or None when the page paints all of its window, hits) of one paint"""
    rec = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
    hits = U.paint(cairo.Context(rec), u, *size)
    # a dialog or a card that holds the window's touches first adds a box of the whole window: the page's own
    # targets before it are covered, and only those after it are the ones a touch can reach
    hits.modal = max([i + 1 for i, b in enumerate(hits.boxes) if (b[2], b[3]) == size] or [0])
    x, y, w, h = rec.ink_extents()
    ext = (x, y, x + w, y + h) if abs(x) < 1e6 and abs(w) < 1e6 else None
    return ext, hits


def overlap(a, b):
    """how far two boxes (x, y, w, h, fn) lie into each other (x, y), or None when they are apart or one holds the
    other (a card with a button on it: the later box is the one a touch finds)"""
    ax, ay, aw, ah = a[:4]
    bx, by, bw, bh = b[:4]
    ox = min(ax + aw, bx + bw) - max(ax, bx)
    oy = min(ay + ah, by + bh) - max(ay, by)
    if ox <= TOL or oy <= TOL:
        return None
    inside = lambda i, o: o[0] - TOL <= i[0] and o[1] - TOL <= i[1] and i[0] + i[2] <= o[0] + o[2] + TOL and i[1] + i[3] <= o[1] + o[3] + TOL
    if inside(a, b) or inside(b, a):
        return None
    return ox, oy


def problems(u, size, tag):
    """what is wrong with one paint of u in a window of size: [str]"""
    ext, hits = probe(u, size)
    W_, H_ = size
    out = []
    if ext and not (ext[0] >= -TOL and ext[1] >= -TOL and ext[2] <= W_ + TOL and ext[3] <= H_ + TOL):
        out.append("%s: ink %s outside %s" % (tag, tuple(round(v) for v in ext), size))
    boxes = [b for b in hits.boxes if (b[2], b[3]) != size]
    mine = [b for b in hits.boxes[hits.modal:] if (b[2], b[3]) != size]      # (what a touch can reach)
    for b in boxes:
        if not (b[0] >= -TOL and b[1] >= -TOL and b[0] + b[2] <= W_ + TOL and b[1] + b[3] <= H_ + TOL):
            out.append("%s: tap target %s outside %s" % (tag, tuple(round(v) for v in b[:4]), size))
    for i, a in enumerate(mine):
        for b in mine[i + 1:]:
            o = overlap(a, b)
            if o:
                out.append("%s: tap targets %s and %s overlap by %s" % (
                    tag, tuple(round(v) for v in a[:4]), tuple(round(v) for v in b[:4]), o))
    return out


class Collect:
    """problems from many paints, reported together"""

    def __init__(self):
        self.out = []

    def __call__(self, u, size, tag):
        self.out += problems(u, size, tag)

    def done(self, test):
        test.assertEqual(self.out, [], "\n" + "\n".join(self.out[:40]) + ("\n… %d in all" % len(self.out)))


def screens():
    return list(dict.fromkeys(list(U.SCREENS) + list(U.WARM_SCREENS) + ["see.typing", "see.strip", "neat.write"]))


class EveryPage(unittest.TestCase):
    """FR-006b: every page of the design, in each voice's own sizes"""

    def test_every_screen_fits_every_window(self):
        check = Collect()
        for sc in screens():
            for size in SIZES:
                u = U.demo(sc, "white")
                check(u, size, "%s %s" % (sc, size))
        check.done(self)

    def test_the_warm_pages_in_every_voice(self):
        check = Collect()
        for voice in VOICES[1:]:
            for sc in U.WARM_SCREENS:
                for size in (MIN_UP, MIN_TURNED, (702, 884), (1248, 702)):
                    check(U.demo(sc, voice), size, "%s %s %s" % (voice, sc, size))
        check.done(self)

    def test_the_writing_pages_in_every_state(self):
        check = Collect()
        for voice in ("white", "scrapbook"):
            for sc, hows in WRITING.items():
                for how in hows:
                    for size in SIZES:
                        check(state(sc, voice, how or None), size, "%s %s %s %s" % (voice, sc, how, size))
        check.done(self)

    def test_the_write_page_on_every_step_with_and_without_the_redraw_and_a_prompt(self):
        """FR-006, FR-006b: each of the five steps, the redraw off and on, the prompt on and off, unsure words and
        choices, a guest too"""
        check = Collect()
        for voice in ("white", "editorial"):
            for redraw in (False, True):
                for step in W.WRITE_STEPS:
                    for how in ("", "unsure", "prompt", "prompt-de", "long", "choices"):
                        for size in SIZES:
                            u = state("see.strip", voice, how or None)
                            u.warm.write_redraw = redraw
                            u.pick_step(step, ([], "device:5", (0, 0, 600, 400, 150.0, 0, 93.0)))
                            check(u, size, "%s %s redraw=%s %s %s" % (voice, step, redraw, how, size))
        for how in ("", "msg", "prompt"):
            for size in SIZES:
                g = U.demo("guest.write", "white")
                if how == "prompt":
                    g.play = {"kind": "something", "prompt": longest_prompts()[0]}
                check(g, size, "guest %s %s" % (how, size))
        check.done(self)

    def test_home_in_its_states(self):
        check = Collect()
        for sc in ("home.first", "home.quiet", "home.need", "home.note-recognizer", "home.note-letters", "home.guest"):
            for voice in VOICES:
                for size in SIZES:
                    check(U.demo(sc, voice), size, "%s %s %s" % (voice, sc, size))
        check.done(self)

    def test_a_larger_text_still_fits(self):
        check = Collect()
        from glassine_ui import size as S, voices
        try:
            for sc in ("home.quiet", "home.need", "play.neat", "see.strip", "play.something", "workshop.entry"):
                u = state(sc, "white", "unsure" if sc.startswith("play") else None)
                S.set_voice_metrics(voices.voice("white"), S.mm_per_px(1.0, 0.0), 1.3)
                check(u, (702, 936), "%s text 130%%" % sc)
            check.done(self)
        finally:
            S.set_voice_metrics(voices.voice("white"), S.mm_per_px(1.0, 0.0), 1.0)


class RedrawInArea(unittest.TestCase):
    """FR-008, FR-006b: the redrawn writing is drawn in the writing area and nowhere else: on every step, in lines and
    wrapped, with a long text, in the smallest window"""

    def extents(self, u, w, h):
        rec = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
        U.redraw_paint(u, cairo.Context(rec), w, h, U.LINE, U.LINE * 0.62)
        x, y, ww, hh = rec.ink_extents()
        return (x, y, x + ww, y + hh) if ww and hh else None

    def test_nothing_of_it_leaves_the_area(self):
        sizes = []
        for size in SIZES:
            lay = U.layout(state("see.strip", "white", None), *size, U.Drawn(None))
            sizes.append(lay["area"][2:])
        sizes += [(300, 200), (640, 420)]
        for w, h in sizes:
            for step in W.WRITE_STEPS:
                for mode in ("lines", "long", "wrapped", "typed"):
                    u = U.demo("see.strip", "white")
                    u.warm.write_step, u.warm.write_redraw = step, True
                    if mode == "long":
                        u.see_text = u.see_base = LONG
                        u.see_lines = []
                    elif mode == "wrapped":
                        u.see_lines = []
                    elif mode == "typed":
                        u.see_hidden, u.see_lines = 0, []
                        u.see_text = u.see_base = "typed words"
                    else:                                       # lines written at the far right and far down
                        u.see_lines = [(0, w - 30, 60, "Meet me at the garden"), (1, 5, -60, "gate at neon"),
                                       (9, w / 2, 0, "far below the last guide line")]
                        u.see_text = " ".join(t for *_, t in u.see_lines)
                    ext = self.extents(u, w, h)
                    pad = U.pages.PAD
                    if ext:
                        self.assertGreaterEqual(ext[0], pad - 1, (w, h, step, mode, ext))
                        self.assertGreaterEqual(ext[1], 5, (w, h, step, mode, ext))
                        self.assertLessEqual(ext[2], w - pad + 1, (w, h, step, mode, ext))
                        self.assertLessEqual(ext[3], h - 5, (w, h, step, mode, ext))

    def test_the_strength_moves_a_line_toward_the_guide_and_the_margin(self):
        pos = []
        for step in W.WRITE_STEPS:
            u = U.demo("see.strip", "white")
            u.warm.write_step, u.warm.write_redraw = step, True
            u.see_lines = [(0, 300, 40, "Meet me")]
            u.see_text = "Meet me"
            pos.append(self.extents(u, 900, 500))
        xs = [e[0] for e in pos]
        ys = [e[3] for e in pos]
        self.assertEqual(xs, sorted(xs, reverse=True))
        self.assertEqual(ys, sorted(ys, reverse=True))
        self.assertLess(xs[-1], xs[0])
        self.assertLess(ys[-1], ys[0])

    def test_the_mirror_is_there_only_with_the_redraw_and_shares_the_region(self):
        for size in SIZES + ((300, 420),):
            for sc in ("see.strip", "see.hand"):
                for how in (None, "choices", "long", "unsure", "msg", "prompt"):
                    on = state(sc, "white", how)
                    off = state(sc, "white", how)
                    off.warm.write_redraw = False
                    lo, lf = U.layout(on, *size, U.Drawn(None)), U.layout(off, *size, U.Drawn(None))
                    self.assertNotIn("mirror", lf, (sc, how, size))
                    self.assertIn("mirror", lo, (sc, how, size))
                    ax, ay, aw, ah = lo["area"]
                    mx, my, mw, mh = lo["mirror"]
                    if lo.get("top") == lf.get("top") and lo.get("bottom") == lf.get("bottom"):
                        # the two together are the region the area had alone (one repaint, nothing else moves)
                        self.assertEqual((ax, ay, aw, ah + mh), lf["area"], (sc, how, size))
                    self.assertEqual((mx, my, mw), (ax, ay + ah, aw))
                    # the two are equal halves (ResultArea), each at least a mirror's least
                    self.assertGreaterEqual(ah, U.mirror_min(size[1]) if size[1] > 500 else 1, (sc, how, size))
                    self.assertGreaterEqual(mh, U.mirror_min(size[1]) if size[1] > 500 else 1, (sc, how, size))

    def test_the_page_with_the_mirror_fits_and_has_no_other_view(self):
        from unittest import mock
        check = Collect()
        with mock.patch.object(U.HM, "see_preview", lambda *a, **k: self.fail("a separate view above the area")):
            for voice in ("white", "stationery"):
                for step in W.WRITE_STEPS:
                    for how in (None, "choices", "long", "unsure"):
                        for size in SIZES:
                            u = state("see.strip", voice, how)
                            u.warm.write_step = step
                            check(u, size, "%s %s %s %s" % (voice, step, how, size))
        check.done(self)

    def test_the_mirror_draws_inside_its_frame(self):
        for size in SIZES:
            u = state("see.strip", "white", "long")
            lay = U.layout(u, *size, U.Drawn(None))
            mx, my, mw, mh = lay["mirror"]
            rec = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
            U.mirror_paint(cairo.Context(rec), u, mw, mh)
            x, y, w, h = rec.ink_extents()
            self.assertGreaterEqual(x, -TOL)
            self.assertGreaterEqual(y, -TOL)
            self.assertLessEqual(x + w, mw + TOL, size)
            self.assertLessEqual(y + h, mh + TOL, size)


class Workshop(unittest.TestCase):
    """the workshop's entries are a 2-column grid of narrow rows, the whole page on one screen"""

    def test_one_page_at_the_usual_windows(self):
        for voice in VOICES:
            for sc in ("workshop.entry", "home.quiet"):
                for size in ((702, 884), (936, 650), (702, 936), (1248, 702)):
                    u = U.demo("workshop.entry", voice)
                    u.flow.clear()
                    probe(u, size)
                    self.assertFalse(u.flow, (voice, size, u.flow))        # no region was split in pages
                    ext, hits = probe(u, size)
                    cols = {round(b[0]) for b in hits.boxes if 150 < b[2] < size[0] / 2 + 10 and 50 < b[3] < 70}
                    self.assertEqual(len(cols), 2, (voice, size, cols))


class WritingArea(unittest.TestCase):
    """FR-006a, FR-006b: the writing area keeps its least size, and keeps it as choices come and go"""

    def area(self, u, size):
        return U.layout(u, *size, U.Drawn(None))["area"]

    def test_the_area_keeps_its_least_size(self):
        for sc, hows in WRITING.items():
            for how in hows:
                for size in SIZES:
                    u = state(sc, "white", how or None)
                    x, y, w, h = self.area(u, size)
                    if size[0] > size[1] * 1.1:
                        self.assertGreaterEqual(w, size[0] * 0.5, (sc, how, size))
                        mirror = U.see_writing(u)                  # (the mirror takes its share of the height)
                        self.assertGreaterEqual(h, size[1] * (0.3 if mirror else 0.5), (sc, how, size))
                    elif U.see_writing(u):                     # (equal halves with the result area: each at least a mirror's least)
                        self.assertGreaterEqual(h, U.mirror_min(size[1]) if size[1] > 500 else 1, (sc, how, size, h))
                    else:
                        self.assertGreaterEqual(h, size[1] / 3.0, (sc, how, size, h))

    def test_the_area_does_not_move_when_choices_come_and_go(self):
        for sc, hows in WRITING.items():
            for size in SIZES:
                base = self.area(state(sc, "white", None), size)
                for how in hows:
                    if how.startswith("prompt"):
                        continue                          # another prompt is another page's top, not a late arrival
                    self.assertEqual(self.area(state(sc, "white", how or None), size), base, (sc, how, size))

    def test_the_longest_prompt_leaves_the_area_its_size(self):
        for how in ("prompt", "prompt-de"):
            for size in (MIN_UP, (702, 884)):
                u = state("play.something", "white", how)
                self.assertGreaterEqual(self.area(u, size)[3], size[1] / 3.0)

    def test_no_part_is_split_on_the_usual_window_with_the_most_choices(self):
        """what the slots hold never turns a part of the page into pages: the parts fit as they are"""
        for sc, hows in WRITING.items():
            for how in hows:
                if sc.startswith("see") and how.startswith("prompt"):
                    continue                                  # a prompt over the text in the person's hand: the top is paged
                u = state(sc, "white", how or None)
                lay = U.layout(u, 702, 884, U.Drawn(None))
                if "top" in lay:
                    self.assertEqual(lay["top"][3], U.top_height(u, 702), (sc, how))
                    self.assertEqual(lay["bottom"][3], U.bottom_height(u, 702, U.Drawn(None)), (sc, how))


class ResultArea(unittest.TestCase):
    """the result area of the Generator and of Redraw in my hand: as large as the writing area, the text placed like the
    person's writing and always inside, drawn in the person's pen"""

    ONE = "Meet me at the garden gate"
    MANY = "\n".join("line number %d of the very long text" % i for i in range(30)).replace("\n", " ")

    def gen(self, text, size=(702, 884), how=None):
        from glassine_hwsamples import genink as GI
        u = state("see.gen", "white", how)
        u.see_text = u.see_base = text
        u.gen_ink = GI.demo_ink(text)
        return u, U.layout(u, *size, U.Drawn(None))

    def test_the_result_area_and_the_writing_area_are_two_equal_halves(self):
        for sc in ("see.gen", "see.hand", "see.strip"):
            for size in SIZES:
                for how in (None, "choices", "long", "msg"):
                    u = state(sc, "white", how)
                    lay = U.layout(u, *size, U.Drawn(None))
                    ax, ay, aw, ah = lay["area"]
                    mx, my, mw, mh = lay["mirror"]
                    self.assertEqual((mx, my, mw), (ax, ay + ah, aw), (sc, size, how))
                    self.assertLessEqual(abs(mh - ah), 1, (sc, size, how, ah, mh))
                    self.assertEqual(u.mirror_k, 1.0)

    def inside(self, ink, w, h, ln, first):
        strokes, s = ink.strokes_px(first, ln, h, everything=True)
        pts = [p for st in strokes for p in st]
        self.assertTrue(pts)
        self.assertGreaterEqual(min(p[0] for p in pts), ink.left - 1e-6)
        self.assertLessEqual(max(p[0] for p in pts), ink.right + 1e-6)
        self.assertGreaterEqual(min(p[1] for p in pts), 8 - 1e-6)
        self.assertLessEqual(max(p[1] for p in pts), h - 8 + 1e-6)
        return s

    def test_the_generated_text_stays_inside_the_area_on_long_text_and_many_lines(self):
        from glassine_hwsamples import genink as GI
        for text in (self.ONE, LONG, self.MANY, "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bb"):
            for w, h in ((702, 300), (702, 196), (936, 120), (400, 200)):
                ink = GI.demo_ink(text)
                ln = 150.0
                self.assertTrue(ink.setup(w, h, ln, ln * 0.62, 52, 0.30, left0=200, line0=3))
                ink.feed({"t": "noop"})
                self.inside(ink, w, h, ln, ln * 0.62)

    def test_the_text_begins_where_the_persons_writing_began_when_it_fits(self):
        from glassine_hwsamples import genink as GI
        ink = GI.demo_ink("one two")
        ink.setup(702, 600, 100.0, 62.0, 52, 0.30, left0=120, line0=2)
        self.assertEqual((ink.left, ink.line0), (120, 2))
        strokes, s = ink.strokes_px(62.0, 100.0, 600, everything=True)
        self.assertEqual(s, 1.0)
        self.assertAlmostEqual(min(p[0] for st in strokes for p in st), 120, delta=40)
        low = GI.demo_ink(LONG)                      # more lines than are left below: it starts higher up
        low.setup(702, 600, 100.0, 62.0, 52, 0.30, left0=120, line0=5)
        self.assertLess(low.line0, 5)

    def test_the_page_paints_the_result_inside_its_area(self):
        for text in (self.ONE, LONG, self.MANY):
            for size in SIZES:
                u, lay = self.gen(text, size)
                mx, my, mw, mh = lay["mirror"]
                rec = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
                U.mirror_paint(cairo.Context(rec), u, mw, mh)
                x, y, w, h = rec.ink_extents()
                self.assertGreaterEqual(x, -TOL)
                self.assertGreaterEqual(y, -TOL)
                self.assertLessEqual(x + w, mw + TOL, (size, text[:20]))
                self.assertLessEqual(y + h, mh + TOL, (size, text[:20]))

    def test_both_results_are_drawn_by_the_pen_painter_of_the_writing_area(self):
        from glassine_hwsamples import inkstyle as IS
        calls = []

        class Rec(IS.InkStyle):
            def __init__(self):
                super().__init__(loader=lambda: object())

            def paint(self, cr, strokes, ppm, color, live=None, raw=None):
                calls.append(([list(s) for s in strokes], ppm))
                return True

        for mode in ("gen", "redraw"):
            u = state("see.gen" if mode == "gen" else "see.hand", "white")
            u.result_inkstyle = Rec()
            u.design_ppm = 5.0
            u.see_text = u.see_base = self.ONE
            u.see_lines = []
            if mode == "gen":
                from glassine_hwsamples import genink as GI
                u.gen_ink = GI.demo_ink(self.ONE)
            lay = U.layout(u, 702, 884, U.Drawn(None))
            del calls[:]
            U.mirror_paint(cairo.Context(cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)), u, lay["mirror"][2], lay["mirror"][3])
            self.assertTrue(calls, mode)
            self.assertTrue(sum(len(c[0]) for c in calls) > 3, mode)
            self.assertEqual({c[1] for c in calls}, {5.0}, mode)
            if mode == "gen":
                self.assertEqual(len(calls), 1)                  # one painter call for the whole result, as the area does

    def test_without_a_pen_choice_the_result_is_drawn_as_before(self):
        from glassine_hwsamples import inkstyle as IS
        u, lay = self.gen(self.ONE)
        u.result_inkstyle = IS.InkStyle(loader=lambda: None)
        rec = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
        U.mirror_paint(cairo.Context(rec), u, lay["mirror"][2], lay["mirror"][3])
        self.assertGreater(rec.ink_extents()[2], 50)


class Slots(unittest.TestCase):
    """the slots keep their height whatever they hold"""

    def test_the_bottom_of_the_write_page_has_one_height(self):
        """whatever the strip holds, whichever step and with or without a prompt: the same height"""
        hs = set()
        for sc, hows in WRITING.items():
            if sc.startswith("neat."):
                continue
            for how in hows:
                if how.startswith("prompt"):
                    continue
                hs.add(U.bottom_height(state(sc, "white", how or None), 702))
        self.assertEqual(len(hs), 1, hs)
        for sc in ("play.neat", "play.something", "see.hand"):
            self.assertEqual(U.bottom_height(state(sc, "white", None), 702), U.bottom_height(state(sc, "white", "prompt"), 702), sc)


class Doors(unittest.TestCase):
    """FR-004: the doors are a grid of two columns of large tiles"""

    def test_two_columns_of_tiles_each_a_touch_target(self):
        from glassine_hwsamples import home
        for size in ((702, 884), (640, 800), (936, 702)):
            u = U.demo("home.quiet", "white")
            ext, hits = probe(u, size)
            tiles = [b for b in hits.boxes if b[3] >= home.TILE_MIN - 1 and 200 < b[2] < size[0] / 2]
            self.assertEqual(len(tiles), 2, (size, tiles))
            xs = sorted({round(b[0]) for b in tiles})
            self.assertEqual(len(xs), 2, (size, xs))
            for b in tiles:
                self.assertGreaterEqual(b[3], home.TILE_MIN - 1)

    def test_a_guest_has_the_doors_a_guest_may_open(self):
        from glassine_hwsamples import home
        u = U.demo("home.guest", "white")
        self.assertEqual([d[0] for d in home.door_list(u)], ["write", "letters"])

    def test_a_door_not_open_yet_says_so(self):
        from glassine_hwsamples import home
        u = U.demo("home.first", "white")
        have = u.door_ready()
        shown = {d[0]: d[2] for d in home.door_list(u)}
        for did, name, phrase, empty in W.DOORS:
            if not have.get(did, True):
                self.assertEqual(shown[did], i18n.tr(empty))


class Decorations(unittest.TestCase):
    """FR-006c: flat, light, under the content, inside their surface"""

    def test_a_watermark_stays_inside_its_surface_and_is_light(self):
        for voice in VOICES:
            k = U.Look(voice)
            for place in ("corner", "centre"):
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 300, 200)
                cr = cairo.Context(surf)
                cr.rectangle(40, 30, 220, 140)
                cr.clip()
                DC.watermark(cr, k, place, 40, 30, 220, 140, 12)
                surf.flush()
                data, st = surf.get_data(), surf.get_stride()
                for y in range(200):
                    for x in range(300):
                        px = data[y * st + x * 4: y * st + x * 4 + 4]
                        if not (40 <= x < 260 and 30 <= y < 170):
                            self.assertEqual(px, b"\x00\x00\x00\x00", (voice, place, x, y))
                        elif px[3]:
                            lum = (px[0] + px[1] + px[2]) / 3.0 + (255 - px[3])      # (premultiplied: seen on white)
                            self.assertGreater(lum, 200, (voice, place, x, y))   # a light tone

    def test_each_door_has_its_own_watermark_inside_its_tile_and_light(self):
        """FR-006c: a mark that shows what the door is for, not the same mark on every tile"""
        import hashlib
        for voice in VOICES:
            k = U.Look(voice)
            digests = {}
            for did in ("neat", "letters", "see", "write"):
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 300, 200)
                cr = cairo.Context(surf)
                drew = DC.door_mark(cr, k, did, 40, 30, 220, 140, 12)
                surf.flush()
                data, st = surf.get_data(), surf.get_stride()
                if not drew:
                    self.assertEqual(set(bytes(data)), {0}, (voice, did))
                    continue
                digests[did] = hashlib.sha1(bytes(data)).hexdigest()
                for y in range(200):
                    for x in range(300):
                        px = data[y * st + x * 4: y * st + x * 4 + 4]
                        if not (40 <= x < 260 and 30 <= y < 170):
                            self.assertEqual(px, b"\x00\x00\x00\x00", (voice, did, x, y))
                        elif px[3]:
                            self.assertGreater((px[0] + px[1] + px[2]) / 3.0 + (255 - px[3]), 200, (voice, did, x, y))
            self.assertEqual(len(set(digests.values())), len(digests), voice)       # four different marks (or none)
            self.assertIn(len(digests), (0, 4), voice)

    def test_decorations_are_never_touch_targets(self):
        for voice in VOICES:
            u = U.demo("home.need", voice)
            ext, hits = probe(u, (702, 884))
            for b in hits.boxes:
                self.assertFalse(getattr(b[4], "__name__", "") in ("accent", "watermark", "divider"))

    def test_home_carries_decorations_in_the_voices_that_have_them(self):
        k = U.Look("editorial")
        self.assertTrue(DC.watermark(cairo.Context(cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)), k, "corner", 0, 0, 300, 200))


class German:
    """the same checks with the interface in German: its longer words fit too"""

    @classmethod
    def setUpClass(cls):
        loader = importlib.machinery.SourceFileLoader("i18n_tool", str(ROOT / "tools" / "i18n"))
        tool = importlib.util.module_from_spec(importlib.util.spec_from_loader("i18n_tool", loader))
        loader.exec_module(tool)
        head, words, _, plurals = tool.read(str(ROOT / "po" / "de.po"))
        with tempfile.TemporaryDirectory() as d:
            tool.compile_(os.path.join(d, "de", "LC_MESSAGES", tool.DOMAIN + ".mo"), head, words, plurals)
            cls.was, i18n._cat = i18n._cat, i18n.load({"LANG": "de_DE.UTF-8", "GLASSINE_LOCALEDIR": d})

    @classmethod
    def tearDownClass(cls):
        i18n._cat = cls.was


class EveryPageGerman(German, EveryPage):
    pass


class WorkshopGerman(German, Workshop):
    pass


class WritingAreaGerman(German, WritingArea):
    pass


class DoorsGerman(German, Doors):
    pass


if __name__ == "__main__":
    unittest.main()
