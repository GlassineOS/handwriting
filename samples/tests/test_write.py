#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host acceptance of the Write page (spec 011 FR-006 to FR-008a, FR-010, FR-020): the five strength steps with the redraw
switch beside them, the prompt on and off, the keyboard only with the redraw on, Save writing a file without changing what is learned, Discard learning
nothing, and the line under the strip saying what settling the page would keep. Synthetic strokes only.

    python3 tests/test_write.py        (the interface tests need GTK and glassine_ui, else they are skipped)"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from glassine_hwsamples import play as PL, warm as W  # noqa: E402

LINE, FIRST = 150.0, 93.0
AREA = (0, 0, 600, 400, LINE, 0, FIRST)


def why(text, unsure=()):
    """the neaten reply's per-character list for text, the words in unsure marked low-confidence"""
    toks = []
    for wd in text.split(" "):
        toks += ["low-confidence" if wd in unsure else "ok"] * len(wd) + ["ok"]
    return " ".join(toks[:-1])


def stroke(line):
    y = FIRST + line * LINE
    return [(40.0 + 3 * i, y + (i % 5), 1000 + 5 * i, 0.5, 0.0, 0.0) for i in range(30)]


class FakeRec:
    """records what it is told to learn from"""

    def __init__(self):
        self.confirmed = []

    def write(self, session, lang, units, area, strokes):
        pass

    def read(self, session, count=3):
        return [("call back about the train", -1.0)]

    def confirm(self, session, source, text):
        self.confirmed.append(text)
        return ("ok", "id%d" % len(self.confirmed))

    def confirm_prompted(self, session, text):
        self.confirmed.append(text)
        return ("ok", "id%d" % len(self.confirmed))

    def donate(self, session, text):
        pass

    def end(self, session):
        pass


def page(lines):
    """lines: [(text, [unsure words])] -> (a Neat stand-in with what it read, the payload of one stroke each)"""
    nt = SimpleNamespace(line=LINE, lang="en", why={i: (t, why(t, u)) for i, (t, u) in enumerate(lines)},
                         run=lambda *a, **k: None, done={}, close=lambda: None)
    return nt, ([stroke(i) for i in range(len(lines))], "device:5", AREA)


PAGES = {
    "all confident": [("call back about the train", []), ("at ten", [])],
    "one unsure": [("call back about the trairn", ["trairn"]), ("at ten", [])],
    "two unsure words in a line": [("meet me at neon zebr", ["neon", "zebr"]), ("at noon", [])],
    "all unsure": [("trairn plate", ["trairn", "plate"])],
}


class Plan(unittest.TestCase):
    """the line's counts are what settle() keeps (FR-020)"""

    def kept_words(self, rec):
        return sum(len(t.split()) for t in rec.confirmed)

    def test_the_plan_is_what_settle_keeps_confident_words_and_words_put_right(self):
        for name, lines in PAGES.items():
            nt, pay = page(lines)
            report = PL.line_report(nt)
            unsure_lines = [k for k, _, w in report if w]
            for choices in ({}, {unsure_lines[0]: "call back about the train"} if unsure_lines else {},
                            {unsure_lines[0]: None} if unsure_lines else {}):
                rec = FakeRec()
                out = PL.settle(rec, nt, "en", pay, choices, True)
                plan = PL.plan(report, choices, True)
                self.assertEqual(plan["learn"], self.kept_words(rec), (name, choices))
                self.assertEqual(plan["skip"], sum(len(w) for k, _, w in report if w and not choices.get(k)), (name, choices))
                self.assertEqual(out["kept"], len(rec.confirmed))

    def test_unsure_words_left_as_read_are_never_learned(self):
        nt, pay = page(PAGES["one unsure"])
        rec = FakeRec()
        PL.settle(rec, nt, "en", pay, {}, True)
        self.assertEqual(rec.confirmed, ["at ten"])
        self.assertEqual(PL.plan(PL.line_report(nt), {}, True), {"learn": 2, "skip": 1, "off": False})

    def test_a_copied_prompt_is_learned_as_its_text_and_learning_off_learns_nothing(self):
        nt, pay = page(PAGES["all unsure"])
        plan = PL.plan(PL.line_report(nt), {}, True, prompted="Slow and steady wins the race.")
        self.assertEqual((plan["learn"], plan["skip"]), (6, 0))
        rec = FakeRec()
        PL.settle_prompted(rec, "en", pay, "Slow and steady wins the race.", False, True)
        self.assertEqual(self.kept_words(rec), 6)
        rec = FakeRec()
        PL.settle(rec, nt, "en", pay, {}, False)
        self.assertEqual(rec.confirmed, [])
        self.assertTrue(PL.plan(PL.line_report(nt), {}, False)["off"])

    def test_the_line_says_it_in_plain_words(self):
        self.assertEqual(W.learn_line({"learn": 6, "skip": 2, "off": False}), "Learns 6 words. 2 unsure words are skipped.")
        self.assertEqual(W.learn_line({"learn": 1, "skip": 1, "off": False}), "Learns 1 word. 1 unsure word is skipped.")
        self.assertEqual(W.learn_line({"learn": 3, "skip": 0, "off": False}), "Learns 3 words.")
        self.assertEqual(W.learn_line({"learn": 0, "skip": 2, "off": False}), "Nothing to learn yet. 2 unsure words are skipped.")
        self.assertEqual(W.learn_line({"learn": 5, "skip": 0, "off": True}), "Nothing is learned (learning is off).")
        self.assertEqual(W.learn_line({"learn": 0, "skip": 0, "off": False}, has_ink=False), "Nothing written yet.")
        self.assertTrue(W.learn_line({"learn": 4, "skip": 0, "off": False}, guest=True).startswith("Keeps 4 words"))


def gui():
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        from glassine_hwsamples import home, ui
    except (ImportError, ValueError) as e:
        raise unittest.SkipTest("no GTK or glassine_ui: %s" % e)
    return ui, home


class Page(unittest.TestCase):
    def setUp(self):
        self.U, self.H = gui()
        self.tmp = tempfile.mkdtemp(prefix="hw-write-")

    def make(self, screen="see.hand", lines="one unsure"):
        """the Write page as a demo, made live enough to settle: a synchronous worker, a payload that is empty once the
        area was cleared, and the recognizer's reading in place"""
        u = self.U.demo(screen)
        u.demo = False
        self.nt, self.pay = page(PAGES[lines])
        u.neat = self.nt
        self.inked = [True]
        u.payload = lambda: self.pay if self.inked[0] else ([], "device:5", AREA)
        u.on_switch = lambda: self.inked.__setitem__(0, False)
        u.run = lambda go, fin=None: fin(go()) if fin else go()
        u.work = SimpleNamespace(do=lambda go, fin=None: None)
        u.neat_report = PL.line_report(self.nt)
        u.neat_unsure = PL.unsure_lines(FakeRec(), self.nt, "en", self.pay)
        u.neat_choices = {}
        u.rec = FakeRec()
        u.refresh = lambda: None
        return u

    def labels(self, u, canvas=None):
        """the labels of the buttons the page's bottom draws"""
        seen = []
        real = self.H.btn

        def rec(cr, k, hits, x, y, label, *a, **kw):
            seen.append(label)
            return real(cr, k, hits, x, y, label, *a, **kw)
        with mock.patch.object(self.H, "btn", rec), mock.patch.object(self.H.SL, "btn", rec):
            self.H.write_bottom(self.U._probe(), u, self.U.Hits(), 702, 300, canvas or SimpleNamespace(strokes=[1], payload=lambda: self.pay))
        return seen

    def test_each_step_of_the_strength_control_works_with_the_redraw_off_and_on_and_the_page_remembers_both(self):
        want = {"original": (True, None), "light": (False, 0.25), "medium": (False, 0.5), "strong": (False, 0.75),
                "neatest": (False, 1.0)}
        self.assertEqual(W.WRITE_STEPS, ("original", "light", "medium", "strong", "neatest"))
        for redraw in (False, True):
            u = self.U.demo("see.hand")
            u.warm.write_redraw = redraw
            for step in W.WRITE_STEPS:
                u.pick_step(step, ([], "device:5", AREA))
                self.assertEqual(u.write_step(), step)
                self.assertEqual(u.warm.write_step, step)
                orig, strength = want[step]
                self.assertEqual(u.neat_orig, orig, (step, redraw))
                if strength:
                    self.assertAlmostEqual(u.neat_strength, strength)
                    self.assertAlmostEqual(u.redraw_strength(), strength)
                else:
                    self.assertEqual(u.redraw_strength(), 0.0)
                self.assertEqual(u.hand_on(), redraw)      # a step never switches the redraw
            u.pick_step("strong", ([], "device:5", AREA))
            u.start_sheet("neat")                          # the page is opened again
            self.assertEqual(u.write_step(), "strong")
            self.assertEqual(u.hand_on(), redraw)
            self.assertAlmostEqual(u.neat_strength, 0.75)

    def test_the_switch_turns_the_redraw_on_and_off_and_keeps_the_step(self):
        u = self.U.demo("play.neat")
        u.pick_step("light", ([], "device:5", AREA))
        self.assertFalse(u.hand_on())
        u.pick_redraw(([], "device:5", AREA))
        self.assertTrue(u.hand_on())
        self.assertTrue(u.warm.write_redraw)
        self.assertEqual(u.write_step(), "light")
        u.pick_redraw(([], "device:5", AREA))
        self.assertFalse(u.hand_on())
        self.assertEqual(u.write_step(), "light")

    def test_the_old_sixth_step_is_read_as_the_switch(self):
        import json
        path = os.path.join(self.tmp, "warm.json")
        with open(path, "w") as f:
            json.dump({"write_step": "hand"}, f)
        wm = W.WarmState(path)
        self.assertTrue(wm.write_redraw)
        self.assertEqual(wm.write_step, "medium")

    def test_the_redraw_waits_for_the_font_and_a_guest_has_no_switch(self):
        u = self.U.demo("play.neat")
        u.total_all = 0                                    # nothing written yet: no font to draw with
        with mock.patch.object(type(u), "hand_ok", lambda self: False):
            u.pick_redraw(([], "device:5", AREA))
            self.assertTrue(u.hand_hint)
            self.assertFalse(u.warm.write_redraw)
            self.assertFalse(u.hand_on())
            texts = []
            real = self.H.SL.text
            with mock.patch.object(self.H.SL, "text", lambda cr, x, y, w, s, *a, **k: (texts.append(s), real(cr, x, y, w, s, *a, **k))[1]):
                self.H.write_bottom(self.U._probe(), u, self.U.Hits(), 702, 300, SimpleNamespace(strokes=[1], payload=lambda: self.pay))
            self.assertIn(self.H.HAND_LOCKED, texts)       # and what opens it, with the way to write the letters
        g = self.U.demo("guest.write")
        g.pick_redraw(([], "device:5", AREA))
        self.assertFalse(g.hand_on())
        self.assertNotIn(W.REDRAW_NAME, self.labels(g))

    def test_the_switch_is_a_control_of_the_page(self):
        u = self.make("see.hand")
        self.assertIn(W.REDRAW_NAME, self.labels(u))
        u.warm.write_redraw = False
        self.assertIn(W.REDRAW_NAME, self.labels(u))

    def test_the_prompt_is_there_only_when_asked_for_and_goes_again(self):
        u = self.make("play.neat")
        self.assertEqual(u.play["kind"], "neat")
        self.assertIn("Give me something to write", self.labels(u))
        u.open_something(("copy", "Slow and steady wins the race."))
        self.assertEqual(u.play["kind"], "something")
        labels = self.labels(u)
        self.assertIn("Another one", labels)
        self.assertIn("No prompt", labels)
        self.assertNotIn("Give me something to write", labels)
        u.open_sheet()
        self.assertEqual(u.play, {"kind": "neat", "prompt": None})

    def test_the_keyboard_control_is_only_with_the_redraw_on(self):
        u = self.make("see.hand")
        for redraw in (False, True):
            u.warm.write_redraw = redraw
            for step in W.WRITE_STEPS:
                u.pick_step(step, ([], "device:5", AREA))
                self.assertEqual("Keyboard" in self.labels(u), redraw, (step, redraw))
        g = self.U.demo("guest.write")
        self.assertNotIn("Keyboard", self.labels(g))

    def test_the_keyboard_never_opens_by_itself(self):
        u = self.make("see.hand")
        self.assertFalse(u.see_typing)
        u.pick_redraw(([], "device:5", AREA)) if not u.hand_on() else None
        u.start_sheet("neat")
        u.neat = self.nt
        self.assertFalse(u.see_typing)
        u.see_open_keyboard()                              # only its own control
        self.assertTrue(u.see_typing)
        self.assertEqual(u.page, "see")
        u.see_close_keyboard()
        self.assertEqual(u.page, "neat")

    def test_save_writes_a_file_and_learns_exactly_what_leaving_the_page_learns(self):
        calls = []

        def spy(rec, nt, lang, pay, choices=None, learning=True):
            calls.append((len(pay[0]), dict(choices or {}), learning))
            return {"kept": 0, "left": 0, "ids": []}
        for step, redraw in (("medium", False), ("medium", True)):
            step = (step, redraw)
            outs = []
            for how in ("save", "leave"):
                calls.clear()
                u = self.make("see.hand")
                u.warm.write_redraw = step[1]
                u.pick_step(step[0], ([], "device:5", AREA))
                u.see_text = u.see_base = "call back about the train"
                u.neat_choices = {0: "call back about the train"}
                before = u.learn_plan(True)
                with mock.patch.object(PL, "settle", spy), mock.patch.object(self.U, "documents_dir", lambda: self.tmp):
                    if how == "save":
                        u.keep_sheet()
                    else:
                        u.go("home")
                outs.append((list(calls), before))
                if how == "save":
                    files = list(Path(self.tmp, PL.SHEETS).glob("sheet-*.svg"))
                    self.assertTrue(files, step)
                    self.assertGreater(files[-1].stat().st_size, 100, step)
            self.assertEqual(outs[0], outs[1], step)       # Save does not change what is learned
            self.assertEqual(len(outs[0][0]), 1)

    def test_discard_clears_the_page_and_learns_nothing(self):
        calls = []
        u = self.make("play.neat")
        with mock.patch.object(PL, "settle", lambda *a, **k: calls.append(a)), \
                mock.patch.object(PL, "settle_prompted", lambda *a, **k: calls.append(a)):
            u.let_go()
            self.assertFalse(self.inked[0])
            self.assertEqual(u.neat_report, [])
            u.go("home")                                   # and leaving afterwards has nothing to learn from
        self.assertEqual(calls, [])

    def test_the_line_under_the_strip_follows_the_corrections(self):
        u = self.make("play.neat", "two unsure words in a line")
        self.assertEqual(u.learn_plan(True), {"learn": 2, "skip": 2, "off": False})
        u.put_right(0, "meet me at noon")
        self.assertEqual(u.learn_plan(True), {"learn": 6, "skip": 0, "off": False})
        u.put_right(0, None)                               # "Leave it"
        self.assertEqual(u.learn_plan(True)["skip"], 2)
        u.learning = False
        self.assertEqual(W.learn_line(u.learn_plan(True)), "Nothing is learned (learning is off).")
        u.learning = True
        u.play = {"kind": "something", "prompt": ("copy", "Slow and steady wins the race.")}
        self.assertEqual(u.learn_plan(True)["learn"], 6)   # the copied text is the reading
        texts = []
        real = self.H.SL.text
        with mock.patch.object(self.H.SL, "text", lambda cr, x, y, w, s, *a, **k: (texts.append(s), real(cr, x, y, w, s, *a, **k))[1]):
            self.H.write_bottom(self.U._probe(), u, self.U.Hits(), 702, 300, SimpleNamespace(strokes=[1], payload=lambda: self.pay))
        self.assertIn("Learns 6 words.", texts)

    def test_the_strip_offers_the_unsure_words_always_and_the_readings_with_the_redraw_on(self):
        u = self.make("see.strip")
        groups = []
        real = self.H.SL.Chips

        class Spy(real):
            def __init__(self, cr, ui, w, g, key):
                groups[:] = [(lab, [i[0] for i in items]) for lab, items in g]
                super().__init__(cr, ui, w, g, key)
        kept = (u.see_text, u.see_base, u.see_round)
        for redraw in (False, True):
            for step in W.WRITE_STEPS:
                u.warm.write_redraw = redraw
                u.pick_step(step, ([], "device:5", AREA))
                u.see_text, u.see_base, u.see_round = kept     # (the round the strip was made for)
                with mock.patch.object(self.H.SL, "Chips", Spy):
                    self.labels(u)
                flat = [x for _, items in groups for x in items]
                self.assertIn("Leave it", flat, step)          # a tap puts an unsure word right
                self.assertIn("call back about the train", flat, step)
                self.assertEqual("and" in flat, redraw, step)  # the next words: only with the redraw on

    def test_a_choice_changes_the_drawing_and_the_ink_stays(self):
        u = self.make("see.strip")
        cleared = []
        u.on_switch = lambda: cleared.append(1)
        u.see_hidden = 4
        before = u.neat_report
        ch = u.see_choices()
        self.assertTrue(ch)
        i = next(n for n, c in enumerate(ch) if c.kind == "predict")
        with mock.patch.object(PL, "settle", lambda *a, **k: self.fail("learned before the page is left")):
            u.see_choose(i)
        self.assertEqual(cleared, [])                      # the area is not cleared
        self.assertEqual(u.see_text, ch[i].text)           # the text, and so the drawing, changed
        self.assertEqual(u.see_absorbed, 4)                # the strokes are in the text and are not read again
        self.assertEqual(u.see_hidden, 4)
        self.assertEqual(u.see_lines, [])                  # a text that moved from the lines is drawn wrapped
        self.assertEqual(u.neat_report, before)            # what is learned is still from the original strokes

    def test_the_save_button_says_what_it_saves(self):
        u = self.make("see.hand")
        seen = []
        real = self.H.btns_right
        with mock.patch.object(self.H, "btns_right", lambda cr, k, hits, x, y, items: (seen.append([i[0] for i in items]), real(cr, k, hits, x, y, items))[1]):
            self.labels(u)
            u.warm.write_redraw = False
            self.labels(u)
        self.assertEqual([x[1] for x in seen], ["Save redrawn", "Save"])

    def test_a_stroke_after_a_choice_is_read_on_its_own(self):
        u = self.make("see.strip")
        u.see_hidden = 3
        u.see_choose(next(n for n, c in enumerate(u.see_choices()) if c.kind == "predict"))
        self.assertEqual(u.see_absorbed, 3)


if __name__ == "__main__":
    unittest.main()
