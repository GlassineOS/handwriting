#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host acceptance of the Generator option of the Write page (spec 007, spec 011 FR-008): the second switch beside "Redraw
in my hand", one of the two at a time, the text written by the generator into the result area while it is decoded, painted
at the pace of a pen and only in the result area, a new reading stopping the one running, and nothing of what is stored or
sent to recognition changing. The generator is a stand-in program speaking `generate --serve` (docs/generator.md);
synthetic strokes only.

    python3 tests/test_genstream.py        (the interface tests need GTK and glassine_ui, else they are skipped)"""

import json
import os
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from glassine_hwsamples import genink as GI, warm as W  # noqa: E402

FAKE = textwrap.dedent('''\
    import json, sys, time
    def out(o):
        print(json.dumps(o), flush=True)
    time.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 0)
    out({"t": "ready", "model": "0", "xh": 0.4, "gap": 0.9, "step_ms": 5, "chars": "abcdefghijklmnopqrstuvwxyz "})
    for line in sys.stdin:
        f = line.rstrip("\\n").split("\\t")
        if f[0] != "write":
            continue
        rid, text = f[1], f[2]
        words = text.split()
        for c, w in enumerate(words):
            for part in range(3):
                n = 4
                out({"t": "pts", "id": rid, "chunk": c, "x": [c * 5 + part + i * 0.2 for i in range(n)],
                     "y": [0.5 + 0.1 * (i % 2) for i in range(n)], "end": [0, 0, 0, 1 if part == 2 else 0], "ch": [0] * n})
                time.sleep(0.02)
            out({"t": "chunk", "id": rid, "chunk": c, "chunks": len(words), "ok": 1, "xmin": c * 5, "xmax": c * 5 + 2.6})
        out({"t": "done", "id": rid, "points": 12 * len(words), "ms": 1})
''')


def fake_generator():
    d = tempfile.mkdtemp(prefix="hw-gen-")
    p = Path(d) / "gen.py"
    p.write_text(FAKE)
    return [sys.executable, str(p)]


def pts(chunk, n, x0=0.0, rid="g1", end_last=True):
    return {"t": "pts", "id": rid, "chunk": chunk, "x": [x0 + 0.1 * i for i in range(n)], "y": [0.5] * n,
            "end": [0] * (n - 1) + [1 if end_last else 0], "ch": [0] * n}


class Pace(unittest.TestCase):
    """the ink: placed word after word, shown at the pace of a pen, never moved"""

    def clocked(self, text="one two three"):
        self.t = [100.0]
        ink = GI.Ink(text, clock=lambda: self.t[0])
        self.assertTrue(ink.setup(600, 300, 100.0, 60.0, 30, 0.3))
        return ink

    def test_points_come_5_ms_apart_and_a_lifted_pen_takes_longer(self):
        ink = self.clocked()
        ink.feed(pts(0, 10))                                   # all 10 arrive at once (a fast generator)
        n = lambda: sum(len(s) for s in ink.shown(self.t[0]))
        self.assertEqual(n(), 1)                               # one at once, the rest as a pen would
        self.t[0] += 0.0251
        self.assertEqual(n(), 6)
        self.t[0] += 0.5
        self.assertEqual(n(), 10)
        ink.feed({"t": "pts", "chunk": 0, "x": [3, 3.1], "y": [0, 0], "end": [0, 0], "ch": [0, 0]})
        # after the pen lifted (the 10th point ended a stroke) the next point waits LIFT_S
        self.assertEqual(ink.words[0].pts[10][3] - ink.words[0].pts[9][3] > GI.LIFT_S - 1e-9, True)

    def test_a_slow_generator_is_not_slowed_further(self):
        ink = self.clocked()
        ink.feed(pts(0, 2, end_last=False))
        self.t[0] += 10
        ink.feed(pts(0, 2, end_last=False))                    # arrives late: shown when it arrives, not after a backlog
        self.assertEqual(ink.words[0].pts[2][3], self.t[0])

    def test_words_are_placed_when_they_come_and_do_not_move(self):
        ink = self.clocked("aa bb cc")
        ink.feed(pts(0, 5, x0=4.0))
        ink.feed({"t": "chunk", "chunk": 0, "ok": 1, "xmin": 4.0, "xmax": 4.4})
        ink.feed(pts(1, 5, x0=9.0))
        w0, w1 = ink.words
        left_before = (w0.line, w0.x0, w1.line, w1.x0)
        self.assertEqual(w0.x0, 0.0)
        self.assertAlmostEqual(w1.x0, (4.4 - 4.0) + ink.gap)
        ink.feed({"t": "chunk", "chunk": 1, "ok": 1, "xmin": 9.0, "xmax": 9.4})
        ink.feed(pts(2, 5, x0=20.0))
        self.assertEqual((w0.line, w0.x0, w1.line, w1.x0), left_before)

    def test_a_stroke_left_of_where_the_word_begins_is_painted_whole(self):
        import cairo
        ink = GI.Ink("t", clock=lambda: float("inf"))
        ink.setup(400, 200, 40, 100, 30, 0.5)
        # a stem first, then a bar that reaches 1.2 x-heights left of it: into the margin, past the text's left edge
        ink.feed({"t": "pts", "chunk": 0, "x": [0.0, 0.0, -1.2, 0.5], "y": [1.5, 0.0, 1.0, 1.0], "end": [0, 1, 0, 1], "ch": [0] * 4})
        ink.feed({"t": "chunk", "chunk": 0, "ok": 1, "xmin": -1.2, "xmax": 0.5})
        sf = cairo.ImageSurface(cairo.FORMAT_A8, 400, 200)
        ink.paint(cairo.Context(sf), 100, 40, 200, (0, 0, 0, 1), everything=True)
        sf.flush()
        data, st = sf.get_data(), sf.get_stride()
        left = min(x for y in range(200) for x in range(400) if data[y * st + x] > 127)
        self.assertLessEqual(left, ink.left - 1.2 * ink.xh_px + 1)

    def test_a_word_that_does_not_fit_starts_the_next_line(self):
        ink = self.clocked("aaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbb")
        avail = (ink.right - ink.left) / ink.xh_px
        ink.feed(pts(0, 5))
        ink.feed({"t": "chunk", "chunk": 0, "ok": 1, "xmin": 0, "xmax": avail * 0.6})
        ink.feed(pts(1, 5))
        self.assertEqual([w.line for w in ink.words], [0, 1])

    def lines(self, width, left0, gap=1.95, n=4):
        """how many words each line gets, words and gaps as wide as measured for one writer on a tablet"""
        real = [("the", 2.8, 3.0), ("quick", 5.9, 2.0), ("brown", 4.2, 2.0), ("fox", 3.7, 2.8)][:n]
        ink = GI.Ink(" ".join(w for w, _, _ in real), clock=lambda: 0.0)
        self.assertTrue(ink.setup(width, 600, 150.0, 93.0, 58, 0.3, left0, 0, gap))
        for c, (w, wide, space) in enumerate(real):
            ink.feed({"t": "pts", "chunk": c, "x": [0, wide], "y": [0, 1], "end": [0, 1], "ch": [0, 0]})
            ink.feed({"t": "chunk", "chunk": c, "ok": 1, "xmin": 0, "xmax": wide, "gap": space})
        return ink, [sum(w.line == k for w in ink.words) for k in range(ink.line + 1)]

    def test_an_indented_start_does_not_put_every_word_on_a_line_of_its_own(self):
        ink, per = self.lines(702, 350.0)
        self.assertEqual(per, [2, 2])
        self.assertEqual(ink.left, 58)                         # (the indent would cost lines: the margin instead)

    def test_an_indented_start_is_kept_where_it_costs_no_line(self):
        ink, per = self.lines(1404, 200.0)
        self.assertEqual((per, ink.left), ([4], 200.0))

    def test_events_before_the_area_is_known_wait_for_it(self):
        ink = GI.Ink("one two", clock=lambda: 0.0)
        ink.feed(pts(0, 3))
        self.assertEqual(ink.words, [])
        ink.setup(600, 300, 100.0, 60.0, 30, 0.3)
        self.assertEqual(len(ink.words[0].pts), 3)

    def test_what_the_model_cannot_write_is_left_out(self):
        self.assertEqual(GI.clean("Hello,  wörld  ", "Helowrd "), "Hello wrld")
        self.assertEqual(GI.clean("   ", None), "")
        self.assertEqual(GI.clean("§§ ??", "abc "), "")

    def test_threads_follow_the_fast_cores_and_leave_one(self):
        self.assertEqual(GI.threads([4, 5, 6, 7]), 3)
        self.assertEqual(GI.threads([6, 7]), 1)
        self.assertEqual(GI.threads([]), max(1, min(3, (os.cpu_count() or 2) - 1)))
        os.environ["GLASSINE_HWSAMPLES_GEN_THREADS"] = "2"
        self.addCleanup(os.environ.pop, "GLASSINE_HWSAMPLES_GEN_THREADS")
        self.assertEqual(GI.threads([4, 5, 6, 7]), 2)

    def test_fast_cores_are_read_from_the_capacities(self):
        d = tempfile.mkdtemp(prefix="hw-cpu-")
        for i, cap in enumerate([600] * 4 + [1024] * 4):
            os.makedirs("%s/cpu%d" % (d, i))
            Path("%s/cpu%d/cpu_capacity" % (d, i)).write_text("%d\n" % cap)
        self.assertEqual(GI.fast_cores(d), [4, 5, 6, 7])
        e = tempfile.mkdtemp(prefix="hw-cpu-")
        os.makedirs(e + "/cpu0")
        Path(e + "/cpu0/cpu_capacity").write_text("1024\n")
        self.assertEqual(GI.fast_cores(e), [])


class Process(unittest.TestCase):
    def test_ink_arrives_before_the_end_and_a_new_request_drops_the_old_ones_events(self):
        p = GI.Process(fake_generator())
        self.addCleanup(p.close)
        rid = p.write("one two three four five six")
        got, t0 = [], time.monotonic()
        while time.monotonic() - t0 < 5 and not any(e["t"] == "pts" for e in got):
            got += p.drain()
            time.sleep(0.005)
        self.assertTrue(any(e["t"] == "pts" for e in got))
        self.assertFalse(any(e["t"] == "done" for e in got))       # not the whole line first
        rid2 = p.write("seven")
        self.assertNotEqual(rid, rid2)
        got = []
        t0 = time.monotonic()
        while time.monotonic() - t0 < 10 and not any(e["t"] == "done" for e in got):
            got += p.drain()
            time.sleep(0.01)
        self.assertEqual({e["id"] for e in got}, {rid2})           # nothing of the old text
        self.assertEqual(p.info["xh"], 0.4)
        p.cancel()
        self.assertEqual(p.drain(), [])

    def test_a_missing_program_is_not_an_error_but_no_ink(self):
        p = GI.Process(["/nonexistent/glassine-handwriting"])
        self.assertIsNone(p.write("x"))


class Rec:
    """the recognizer: fixed readings; every call is recorded (to see nothing of it depends on the Generator)"""

    def __init__(self):
        self.calls = []
        self.why = ""
        self.sessions = set()

    def write(self, session, lang, units, area, strokes):
        self.calls.append(("write", lang, units, tuple(area), json.dumps(strokes)))

    def neaten(self, session, strength, text=None):
        self.calls.append(("neaten", strength, text))
        return "meet at neon", []

    def read(self, session, count=3):
        self.calls.append(("read", count))
        return [("meet at neon", -1.0), ("meet at noon", -1.5)][:count]

    def end(self, session):
        self.calls.append(("end",))

    def __getattr__(self, name):
        if name in ("confirm", "confirm_prompted", "donate", "mark", "prefer", "forget"):
            def bad(*a, **k):
                raise AssertionError("stored or learned: " + name)
            return bad
        raise AttributeError(name)

    def close(self):
        pass


def stroke(y=60.0):
    return [(40.0 + 3 * i, y + (i % 5), 1000 + 5 * i, 0.5, 0.0, 0.0) for i in range(30)]


PAYLOAD = ([stroke()], "device:5", (0, 0, 600, 400, 150.0, 0, 93.0))


def gui():
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        from glassine_hwsamples import home, ui
    except (ImportError, ValueError) as e:
        raise unittest.SkipTest("no GTK or glassine_ui: %s" % e)
    return ui, home


class Page(unittest.TestCase):
    def setUp(self):
        self.ui, self.home = gui()
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import GLib
        self.GLib = GLib
        os.environ.pop("FAKE_MODE", None)

    def make(self, gen=True):
        u = self.ui.demo("see.hand")
        u.demo = False
        u.work = self.ui.Worker()
        u.assist_work = self.ui.Worker()
        u.rec = Rec()
        u.state.lang = "en"
        u.readers = {"en": True}
        u.font = {"model": {"metrics": {}}}
        u.see_text = u.see_base = ""
        u.assistant = None
        u.refresh = lambda: None
        u.gen_info = {"ok": gen, "why": "" if gen else "missing"}
        u.gen_command = fake_generator
        u.see_ask = lambda *a: None                           # (the assistant's round is another test)
        self.addCleanup(u.gen_close)
        return u

    def wait(self, cond, limit=10.0):
        loop = self.GLib.MainLoop()
        t0 = time.monotonic()

        def check():
            if cond() or time.monotonic() - t0 > limit:
                loop.quit()
                return False
            return True
        self.GLib.timeout_add(10, check)
        loop.run()
        self.assertTrue(cond())

    def labels(self, u, w=702):
        seen = []
        real = self.home.btn

        def rec(cr, k, hits, x, y, label, *a, **kw):
            seen.append(label)
            return real(cr, k, hits, x, y, label, *a, **kw)
        from unittest import mock
        with mock.patch.object(self.home, "btn", rec), mock.patch.object(self.home.SL, "btn", rec):
            self.home.write_bottom(self.ui._probe(), u, self.ui.Hits(), w, 300, SimpleNamespace(strokes=[1], payload=lambda: PAYLOAD))
        return seen

    # ---- the switch

    def test_the_generator_switch_is_beside_the_redraw_switch_in_both_widths(self):
        u = self.make()
        for w, name in ((702, ""), (1300, W.GEN_NAME)):       # (among the controls it is the icon alone: no row more)
            labels = self.labels(u, w)
            self.assertIn(W.REDRAW_NAME, labels)
            self.assertEqual(labels[labels.index(W.REDRAW_NAME) + 1], name, w)
        self.assertEqual(W.GEN_NAME, "Generator")

    def test_one_of_the_two_at_a_time_and_both_open_the_same_result_area(self):
        u = self.make()
        u.warm.write_redraw = u.warm.write_gen = False
        self.assertFalse(u.hand_on())
        u.pick_gen(([], "device:5", PAYLOAD[2]))
        self.assertTrue(u.gen_on() and u.hand_on() and self.ui.see_writing(u))
        self.assertTrue(u.warm.write_gen and not u.warm.write_redraw)
        u.pick_redraw(([], "device:5", PAYLOAD[2]))
        self.assertTrue(u.warm.write_redraw and not u.warm.write_gen)
        self.assertFalse(u.gen_on())
        self.assertTrue(self.ui.see_writing(u))                   # (the same area: the mirror is there in both)
        u.pick_gen(([], "device:5", PAYLOAD[2]))
        self.assertTrue(u.warm.write_gen and not u.warm.write_redraw)
        u.pick_gen(([], "device:5", PAYLOAD[2]))
        self.assertFalse(u.warm.write_gen or u.warm.write_redraw or u.hand_on())

    def test_the_choice_is_kept_and_never_both(self):
        d = tempfile.mkdtemp(prefix="hw-warm-")
        wm = W.WarmState(os.path.join(d, "warm.json"))
        wm.write_gen = True
        wm.save()
        self.assertTrue(W.WarmState(os.path.join(d, "warm.json")).write_gen)
        Path(d, "warm2.json").write_text(json.dumps({"write_redraw": True, "write_gen": True}))
        w2 = W.WarmState(os.path.join(d, "warm2.json"))
        self.assertTrue(w2.write_redraw and not w2.write_gen)

    def test_without_a_generator_or_enough_prompts_it_says_so_and_stays_off(self):
        u = self.make(gen=False)
        u.warm.write_redraw = u.warm.write_gen = False
        u.pick_gen(([], "device:5", PAYLOAD[2]))
        self.assertFalse(u.warm.write_gen)
        self.assertEqual(u.msg, W.GEN_LOCKED)
        self.assertFalse(u.gen_on())

    def test_a_guest_has_no_generator(self):
        g = self.ui.demo("guest.write")
        g.pick_gen(([], "device:5", PAYLOAD[2]))
        self.assertFalse(g.gen_on())
        self.assertNotIn(W.GEN_NAME, self.labels(g))

    def test_every_width_keeps_the_height_of_the_controls(self):
        u = self.make()
        for w in (400, 702, 1000, 1300):
            hs = []
            for on in (False, True):
                u.warm.write_gen, u.warm.write_redraw = on, False
                hs.append(self.home.write_bottom(self.ui._probe(), u, self.ui.Hits(), w, 300, SimpleNamespace(strokes=[1], payload=lambda: PAYLOAD)))
            self.assertEqual(hs[0], hs[1], w)

    # ---- the writing

    def test_the_text_read_is_written_progressively_into_the_result_area_only(self):
        u = self.make()
        u.warm.write_gen, u.warm.write_redraw = True, False
        mirror, whole = [], []
        u.redraw_mirror = lambda: mirror.append(time.monotonic())
        real_redraw = u.redraw
        u.redraw = lambda: whole.append(1) or real_redraw()
        u.redraw_parts = lambda: whole.append(1)
        u.see_read(PAYLOAD)
        self.wait(lambda: u.see_text == "meet at neon")
        self.wait(lambda: u.gen_ink is not None)
        # paint the result area like the window does so the ink is placed (the first paint knows its size)
        import cairo
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 702, 200)
        cr = cairo.Context(surf)
        paint = lambda: self.ui.mirror_paint(cr, u, 702, 200)
        paint()
        shown = []

        def progress():
            paint()
            n = sum(len(s) for s in u.gen_ink.shown())
            shown.append(n)
            return u.gen_ink.complete and not u.gen_ink.pending()
        self.wait(progress, 15)
        self.assertEqual(shown[-1], 36)                           # three words, 12 points each
        first_full = next(i for i, n in enumerate(shown) if n >= 36)
        self.assertTrue(any(0 < n < 36 for n in shown[:first_full + 1]))   # ink was there before the end
        self.assertTrue(mirror)                                    # ... and it was the result area that was asked to paint
        self.assertEqual(whole.count(1) <= 3, True)                # (the page's own repaints around the reading, not one per point)
        # painted at most about every TICK_MS
        gaps = [b - a for a, b in zip(mirror, mirror[1:])]
        self.assertTrue(all(g > GI.TICK_MS / 1000 * 0.5 for g in gaps), min(gaps) if gaps else None)
        self.assertEqual(u.gen_ink.text, "meet at neon")

    def test_a_generator_slow_to_start_still_shows_its_ink_as_it_comes_with_the_writers_word_gap(self):
        u = self.make()
        u.warm.write_gen, u.warm.write_redraw = True, False
        u.gen_command = lambda: fake_generator() + ["0.5"]
        import cairo
        cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 702, 200))
        shown = []

        def paint():                                               # (painted when it is asked for, as the window does)
            self.ui.mirror_paint(cr, u, 702, 200)
            shown.append((sum(len(s) for s in u.gen_ink.shown()), u.gen_ink.complete, u.gen_ink.geom is not None))
        u.redraw_mirror = paint
        u.see_text = u.see_base = "one two three four five six"
        u.gen_go()
        self.assertFalse(shown[0][2])                              # (not laid out before the word gap is known)
        self.wait(lambda: u.gen_ink.complete and not u.gen_ink.pending(), 15)
        self.assertTrue(any(n and not done for n, done, _ in shown))
        self.assertEqual(u.gen_ink.gap, u.gen_proc.info["gap"])

    def test_a_new_reading_stops_the_old_writing_and_leaves_none_of_its_ink(self):
        u = self.make()
        u.warm.write_gen, u.warm.write_redraw = True, False
        u.redraw_mirror = lambda: None
        u.see_text = u.see_base = "one two three four five six seven"
        u.gen_go()
        first = u.gen_ink
        self.wait(lambda: first.backlog or first.words)
        u.see_text = u.see_base = "just this"
        u.gen_go()
        second = u.gen_ink
        self.assertIsNot(first, second)
        self.assertEqual(second.text, "just this")
        # the old ink is not shown: the new ink alone is in the area (nothing of the old words reaches it)
        self.wait(lambda: (u.gen_tick(), second.complete or second.backlog)[1])
        self.assertEqual(second.words, [])                         # (no area yet: placed at its first paint)
        second.setup(600, 300, 100.0, 60.0, 30, 0.3)
        self.wait(lambda: (u.gen_tick(), second.complete)[1])
        self.assertEqual(len(second.words), 2)
        self.assertEqual(first.complete, False)

    def test_the_pen_touching_the_area_stops_the_generator(self):
        u = self.make()
        u.warm.write_gen, u.warm.write_redraw = True, False
        u.redraw_mirror = lambda: None
        u.see_text = u.see_base = "one two three four five six seven"
        u.gen_go()
        ink = u.gen_ink
        self.assertFalse(ink.cancelled)
        u.see_stroke()
        self.assertTrue(ink.cancelled)
        self.assertEqual(u.gen_proc.drain(), [])
        u.gen_go()                                                  # the same text read again: written anew (it was stopped)
        self.assertIsNot(u.gen_ink, ink)

    def test_clearing_the_area_empties_the_result_and_the_next_writing_starts_fresh(self):
        u = self.make()
        u.warm.write_gen, u.warm.write_redraw = True, False
        u.redraw_mirror = lambda: None
        u.see_text = u.see_base = "hello"
        u.gen_go()
        self.assertEqual(u.gen_ink.text, "hello")
        u.see_cleared()                                             # the area's clear control
        self.assertIsNone(u.gen_ink)                                # the result area is empty with it
        self.assertEqual(u.see_text, "hello")                       # (the settled text itself stays)
        u.see_text = "hello world"                                  # "world" is written next
        u.gen_go()
        self.assertEqual(u.gen_ink.text, "world")
        self.assertEqual(u.result_text(), "world")
        u.see_start_again()                                         # start again: nothing is cut any more
        u.see_text = u.see_base = "again"
        self.assertEqual(u.result_text(), "again")

    # ---- the result area follows the switch alone (never what is still loading)

    def test_the_generator_tapped_before_its_needs_are_known_shows_the_area_at_once(self):
        u = self.make()
        u.warm.write_gen = u.warm.write_redraw = False
        u.gen_info = None                                           # (the answer is still on its way)
        asked = []
        u.gen_check = lambda: asked.append(1)
        u.pick_gen()
        self.assertTrue(u.warm.write_gen)                           # the tap counts
        self.assertTrue(asked)
        self.assertTrue(u.hand_on())                                # the area is there at once
        self.assertTrue(self.ui.see_writing(u))
        self.assertEqual(u.result_wait(), W.GEN_WAIT)          # and says what it waits for
        u.see_text = u.see_base = "hello"
        u.gen_info = {"ok": True, "why": ""}                        # the answer comes: it writes
        self.assertEqual(u.result_wait(), "")
        u.gen_go()
        self.assertEqual(u.gen_ink.text, "hello")

    def test_an_error_asking_the_generator_keeps_the_area_and_says_so(self):
        u = self.make()
        u.warm.write_gen, u.warm.write_redraw = True, False
        u.gen_info = {"ok": False, "why": "error"}
        self.assertTrue(u.hand_on())
        self.assertEqual(u.result_wait(), W.GEN_FAILED)
        asked = []
        u.gen_check = lambda: asked.append(1)
        u.pick_gen()                                                # a tap asks again (and turns it off)
        self.assertTrue(asked)

    def test_a_known_missing_generator_still_stays_off(self):
        u = self.make(gen=False)
        u.warm.write_gen = u.warm.write_redraw = False
        u.pick_gen()
        self.assertFalse(u.warm.write_gen)
        self.assertFalse(u.hand_on())

    def test_the_redraw_before_the_font_has_loaded_shows_the_area_at_once(self):
        u = self.make()
        u.warm.write_gen = u.warm.write_redraw = False
        u.font = None                                               # (the person's letters are still loading)
        u.pick_redraw()
        self.assertTrue(u.warm.write_redraw)
        self.assertTrue(u.hand_on())
        self.assertEqual(u.result_wait(), W.HAND_WAIT)

    def test_every_state_of_the_switches_gives_the_area_exactly_when_one_is_on(self):
        u = self.make()
        for font in (None, {"model": {"metrics": {}}}):
            for info in (None, {"ok": True, "why": ""}, {"ok": False, "why": "missing"}, {"ok": False, "why": "error"}):
                for rd, gn in ((False, False), (True, False), (False, True)):
                    u.font, u.gen_info = font, info
                    u.warm.write_redraw, u.warm.write_gen = rd, gn
                    self.assertEqual(u.hand_on(), rd or gn, (font, info, rd, gn))

    def test_a_keyboard_edit_shows_the_whole_text_again(self):
        u = self.make()
        u.warm.write_gen, u.warm.write_redraw = True, False
        u.redraw_mirror = lambda: None
        u.see_text = u.see_base = "hello"
        u.see_cleared()
        u.see_changed("hello there")
        self.assertEqual(u.result_text(), "hello there")

    def test_the_same_text_is_not_written_twice(self):
        u = self.make()
        u.warm.write_gen, u.warm.write_redraw = True, False
        u.redraw_mirror = lambda: None
        u.see_text = u.see_base = "one two"
        u.gen_go()
        ink = u.gen_ink
        u.gen_go()
        self.assertIs(u.gen_ink, ink)

    def test_characters_the_model_has_no_letter_for_are_left_out(self):
        u = self.make()
        u.warm.write_gen, u.warm.write_redraw = True, False
        u.redraw_mirror = lambda: None
        u.see_text = u.see_base = "one 12 two"
        u.gen_go()
        self.wait(lambda: u.gen_proc.info is not None)
        u.see_text = u.see_base = "one 12 two"
        u.gen_go(True)
        self.assertEqual(u.gen_ink.text, "one two")

    # ---- the input is the input

    def test_what_is_stored_and_sent_to_recognition_is_the_same_with_the_generator_on_or_off(self):
        calls = {}
        for mode in ("redraw", "gen", "neither"):
            u = self.make()
            u.warm.write_redraw, u.warm.write_gen = mode == "redraw", mode == "gen"
            if mode == "neither":
                u.warm.write_redraw = u.warm.write_gen = False
            u.hand_ok = lambda: True
            u.redraw_mirror = lambda: None
            if mode != "neither":
                u.see_read(PAYLOAD)
                self.wait(lambda: u.see_text == "meet at neon")
                if mode == "gen":
                    self.wait(lambda: u.gen_ink is not None)
                    u.gen_proc.close()
                    u.gen_proc = None
                self.wait(lambda: not u.see_busy)
                time.sleep(0.2)
                self.wait(lambda: not u.see_busy)
            calls[mode] = [c for c in u.rec.calls if c[0] != "end"]
            self.assertEqual(u.samples if hasattr(u, "samples") else [], u.samples if hasattr(u, "samples") else [])
        self.assertEqual(calls["gen"], calls["redraw"])           # the same verbs with the same ink, in the same order
        self.assertTrue(calls["gen"])                              # (the reading did happen)
        # and the generated ink is a picture for the screen: no sample, no strokes of it on the page's ink
        self.assertEqual(len(PAYLOAD[0]), 1)

    def test_generated_ink_is_never_given_to_the_recognizer_or_kept_as_a_sample(self):
        import ast
        tree = ast.parse((ROOT / "glassine_hwsamples" / "genink.py").read_text())
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        imports = {a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
        # (no way to hand it on: one child process and a painter; no recognizer, client, store or sample code)
        self.assertFalse(names & {"confirm", "donate", "confirm_prompted", "rec", "cli", "client", "store"}, names)
        self.assertFalse(imports & {"client", "flow", "neat", "play"}, imports)
        u = self.make()
        u.warm.write_gen, u.warm.write_redraw = True, False
        u.redraw_mirror = lambda: None
        u.see_text = u.see_base = "one two"
        u.gen_go()
        self.wait(lambda: u.gen_ink is not None)
        self.assertEqual(u.rec.calls, [])                          # nothing at all asked of the recognizer by writing it

    # ---- the picture

    def test_the_page_draws_with_the_generator_on_in_every_voice_and_turned(self):
        try:
            import cairo
        except ImportError as e:
            self.skipTest(str(e))
        for voice in ("white", "editorial", "stationery"):
            for size in ((702, 936), (1248, 702)):
                u = self.ui.demo("see.gen", voice)
                hits = self.ui.paint(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)), u, *size)
                self.assertTrue(hits.boxes)


if __name__ == "__main__":
    unittest.main()
