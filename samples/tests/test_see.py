#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host acceptance of "See it in my hand" and the two sheets (spec 011 FR-006a, FR-008, FR-008a, spec 008):
the pen's writing area is the page, no on-screen keyboard opens by itself, the writing read comes back as
choices (the other readings, ordered by the assistant, and next words) that a tap applies, a stale round is
never applied, a missing or slow assistant costs only its choices, and the two sheets are two pages that
leave the writing area its height. The assistant is a stand-in program speaking the predictor's line
contract (GlassineOS/shell docs/predictor.md); the recognizer is a stand-in with fixed readings. Synthetic
strokes only; no one's writing and no personal word is in any fixture.

    python3 tests/test_see.py        (the interface tests need GTK and glassine_ui, else they are skipped)"""

import os
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from glassine_hwsamples import assist as AS, warm as W  # noqa: E402

FAKE = textwrap.dedent('''\
    import os, sys
    mode = os.environ.get("FAKE_MODE", "")
    ver = 1
    for line in sys.stdin:
        f = line.rstrip("\\n").split("\\t")
        verb, rid = f[0], f[1]
        if verb == "hello":
            ver = min(int(f[2]), 3)
            print("hello\\t%s\\t%d" % (rid, ver), flush=True)
        elif mode == "silent":
            continue
        elif mode == "drop":
            print("drop\\t" + rid, flush=True)
        elif verb == "rerank":
            k = int(f[6])
            order = list(reversed(range(k)))
            print("rerank\\t%s\\t%s\\t1.500" % (rid, ",".join(map(str, order))), flush=True)
        elif verb == "predict":
            print("predict\\t%s\\tmuch\\ten\\tmore\\ten" % rid, flush=True)
        else:
            print("error\\t%s\\tunknown-verb" % rid, flush=True)
''')


def fake_assistant(mode="", deadline=2.0):
    d = tempfile.mkdtemp(prefix="hw-see-")
    p = Path(d) / "predict.py"
    p.write_text(FAKE)
    os.environ["FAKE_MODE"] = mode
    return AS.Assistant([sys.executable, str(p)], deadline=deadline)


READINGS = [("meet at neon", -1.0), ("meet at noon", -1.5), ("meet at moon", -2.5)]


class Contract(unittest.TestCase):
    """the assistant, spoken to by the predictor's lines"""

    def tearDown(self):
        os.environ.pop("FAKE_MODE", None)

    def test_rerank_gives_the_order_and_predict_the_next_words(self):
        a = fake_assistant()
        self.addCleanup(a.close)
        self.assertEqual(a.rerank("en", "", READINGS), [2, 1, 0])
        self.assertEqual(a.predict("en", "meet at noon "), ["much", "more"])
        self.assertEqual(a.version, 3)

    def test_an_assistant_that_is_missing_off_or_slow_gives_nothing_and_never_raises(self):
        self.assertFalse(AS.Assistant(["/nonexistent/glassine-predict"]).start())
        gone = AS.Assistant(["/nonexistent/glassine-predict"])
        self.assertIsNone(gone.rerank("en", "", READINGS))
        self.assertEqual(gone.predict("en", "a "), [])
        off = fake_assistant("drop")
        self.addCleanup(off.close)
        self.assertIsNone(off.rerank("en", "", READINGS))
        self.assertEqual(off.predict("en", "a "), [])
        slow = fake_assistant("silent", deadline=0.3)
        self.addCleanup(slow.close)
        t0 = time.monotonic()
        self.assertEqual(slow.predict("en", "a "), [])
        self.assertLess(time.monotonic() - t0, 1.5)            # waited its deadline, not for ever (spec 008 FR-007)

    def test_no_program_on_the_path_is_not_available(self):
        with mock.patch.dict(os.environ, {"GLASSINE_PREDICT_BIN": "/nonexistent/x", "PATH": "/nonexistent"}):
            self.assertIsNone(AS.program())
            self.assertFalse(AS.Assistant().available())

    def test_text_fields_are_escaped_as_the_contract_says(self):
        self.assertEqual(AS.esc("a\tb\\c\nd"), "a\\tb\\\\c\\nd")
        self.assertEqual(AS.unesc(AS.esc("a\tb\\c\nd")), "a\tb\\c\nd")


class Round(unittest.TestCase):
    """readings and the assistant's answer become choices; a choice carries the whole text taking it gives"""

    def tearDown(self):
        os.environ.pop("FAKE_MODE", None)

    def test_a_misread_word_is_offered_as_the_word_that_differs(self):
        a = fake_assistant()
        self.addCleanup(a.close)
        r = AS.suggest(a, "en", "", ["meet at neon"], READINGS)
        self.assertEqual(r["text"], "meet at neon")
        cs = r["choices"]
        self.assertEqual([(c.kind, c.label, c.text) for c in cs],
                         [("correct", "moon", "meet at moon"),          # the assistant's order, not the recognizer's
                          ("correct", "noon", "meet at noon"),
                          ("predict", "much", "meet at neon much"),
                          ("predict", "more", "meet at neon more")])

    def test_without_an_assistant_the_recognizers_other_readings_stand_in_its_order(self):
        r = AS.suggest(None, "en", "", ["meet at neon"], READINGS)
        self.assertEqual([(c.kind, c.label) for c in r["choices"]], [("correct", "noon"), ("correct", "moon")])
        slow = fake_assistant("silent", deadline=0.2)
        self.addCleanup(slow.close)
        r = AS.suggest(slow, "en", "", ["meet at neon"], READINGS)
        self.assertEqual([c.kind for c in r["choices"]], ["correct", "correct"])

    def test_settled_text_and_earlier_lines_are_kept_in_what_a_choice_gives(self):
        r = AS.suggest(None, "en", "Hello there", ["first line", "meet at neon"], READINGS)
        self.assertEqual(r["text"], "Hello there first line meet at neon")
        self.assertEqual(r["choices"][0].text, "Hello there first line meet at noon")

    def test_a_reading_with_another_number_of_words_is_shown_whole_and_the_same_text_is_not_offered(self):
        r = AS.make_round("a b", "", ["a b"], 0, [("a b", -1.0), ("ab", -1.2), ("a b", -2.0)], None, [])
        self.assertEqual([(c.label, c.text) for c in r["choices"]], [("ab", "ab")])

    def test_at_most_a_few_other_readings_and_long_labels_are_cut(self):
        many = [("w%d" % i, -float(i)) for i in range(10)]
        r = AS.make_round("w0", "", ["w0"], 0, many, None, [])
        self.assertEqual(len(r["choices"]), AS.CORRECTIONS)
        long = AS.make_round("x", "", ["x"], 0, [("x", -1), ("y" * 80, -2)], None, [])
        self.assertLessEqual(len(long["choices"][0].label), AS.SHOWN_MAX)

    def test_a_bad_order_from_the_assistant_is_ignored(self):
        r = AS.make_round("meet at neon", "", ["meet at neon"], 0, READINGS, [5, 6], [])
        self.assertEqual([c.label for c in r["choices"]], ["noon", "moon"])

    def test_no_text_no_round(self):
        self.assertEqual(AS.suggest(fake_assistant(), "en", "", [], [])["choices"], [])


def gui():
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        from glassine_hwsamples import home, pages, ui
    except (ImportError, ValueError) as e:
        raise unittest.SkipTest("no GTK or glassine_ui: %s" % e)
    return ui, pages, home


class FakeRec:
    """a recognizer with fixed readings: every line of ink reads as "meet at neon", the ink's own other readings
    are READINGS; the neatening changes nothing"""

    def __init__(self):
        self.why = ""
        self.sessions = set()

    def write(self, session, lang, units, area, strokes):
        self.sessions.add(session)

    def neaten(self, session, strength, text=None):
        return "meet at neon", []

    def read(self, session, count=3):
        return READINGS[:count]

    def end(self, session):
        self.sessions.discard(session)

    def close(self):
        pass


def stroke(y=60.0):
    return [(40.0 + 3 * i, y + (i % 5), 1000 + 5 * i, 0.5, 0.0, 0.0) for i in range(30)]


PAYLOAD = ([stroke()], "device:5", (0, 0, 600, 400, 150.0, 0, 93.0))


class See(unittest.TestCase):
    """the page and its strip on the interface (needs GTK)"""

    def setUp(self):
        self.ui, self.pages, self.home = gui()
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import GLib
        self.GLib = GLib
        os.environ.pop("FAKE_MODE", None)

    def make(self, assistant="fake"):
        u = self.ui.demo("see")
        u.demo = False
        u.work, u.assist_work = self.ui.Worker(), self.ui.Worker()
        u.rec = FakeRec()
        u.state.lang = "en"
        u.readers = {"en": True}
        u.font = {"model": {"metrics": {}}}
        u.see_text = u.see_base = ""
        u.see_typing = False
        u.assistant = fake_assistant() if assistant == "fake" else assistant
        self.addCleanup(lambda: u.assistant and u.assistant.close())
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

    def test_the_page_is_the_pen_and_no_keyboard_opens_on_entering_it(self):
        """FR-008: a writing area, no text field, no on-screen keyboard (nothing takes the text input's focus)"""
        u = self.make()
        self.assertTrue(self.ui.see_writing(u))
        self.assertTrue(self.ui.writing(u))
        self.assertFalse(u.see_typing)
        self.assertEqual(self.ui.parts(u), (self.home.write_top, self.home.write_bottom))
        # the window's field: shown and focused only for the keyboard's control
        shown = []

        class Entry:
            vis = False

            def get_visible(self):
                return self.vis

            def hide(self):
                self.vis = False
                shown.append("hide")

            def show(self):
                self.vis = True
                shown.append("show")

            def grab_focus(self):
                shown.append("focus")

            def __getattr__(self, name):
                return lambda *a, **k: None

        class Alloc:
            width, height = 702, 884

        class Stack:
            def get_allocation(self):
                return Alloc()

        win = mock.Mock(ui=u, see_entry=Entry(), stack=Stack(), z=1.0)
        self.ui.Window.place_see(win)
        self.assertEqual(shown, [])                             # not shown, not focused
        u.see_open_keyboard()
        self.assertFalse(self.ui.see_writing(u))                # the field's page
        self.ui.Window.place_see(win)
        self.assertEqual(shown, ["show", "focus"])
        u.see_close_keyboard()
        self.ui.Window.place_see(win)
        self.assertEqual(shown[-1], "hide")                     # the keyboard goes with the field
        win.set_focus.assert_called_with(None)
        self.assertTrue(self.ui.see_writing(u))

    def test_the_pens_page_paints_its_strip_and_keyboard_control_without_a_field(self):
        u = self.make()
        u.see_text = u.see_base = "meet at noon"
        u.see_rect = None
        hits = self.ui.Hits()
        h = self.ui.bottom_height(u, 702)
        self.assertGreater(h, 0)
        self.home.write_bottom(self.ui._probe(), u, hits, 702, 300, None)
        self.assertIsNone(u.see_rect)                            # no field drawn: the strip and the control only

    def test_writing_is_read_and_the_choices_come_and_a_tap_applies_one(self):
        """recognized -> suggestions -> apply (spec 011 Scenario 3)"""
        u = self.make()
        u.see_read(PAYLOAD)
        self.wait(lambda: u.see_round is not None)
        self.assertEqual(u.see_text, "meet at neon")
        labels = [(c.kind, c.label) for c in u.see_choices()]
        self.assertEqual(labels, [("correct", "moon"), ("correct", "noon"), ("predict", "much"), ("predict", "more")])
        self.assertEqual(u.see_text, "meet at neon")             # nothing changed until the tap (spec 008 FR-014)
        u.see_choose(1)
        self.assertEqual(u.see_text, "meet at noon")
        self.assertEqual(u.see_base, "meet at noon")
        self.assertEqual(u.see_ink, "")
        self.assertEqual(u.see_choices(), [])                    # the round is over

    def test_a_next_word_is_added_and_the_writing_goes_on_after_it(self):
        u = self.make()
        u.see_read(PAYLOAD)
        self.wait(lambda: u.see_round is not None)
        u.see_choose(2)
        self.assertEqual(u.see_text, "meet at neon much")
        self.assertEqual(u.see_absorbed, 1)                      # the ink stays; its words are in the text
        more = (PAYLOAD[0] + [stroke()], PAYLOAD[1], PAYLOAD[2])
        u.see_read(more)                                         # the next writing is added after the text
        self.wait(lambda: u.see_text == "meet at neon much meet at neon")
        self.assertEqual(u.see_hidden, 2)

    def test_a_new_stroke_ends_the_round_and_a_late_answer_is_never_applied(self):
        u = self.make()
        u.see_read(PAYLOAD)
        self.wait(lambda: u.see_round is not None)
        u.see_stroke()
        self.assertEqual(u.see_choices(), [])
        # an answer made before the stroke arrives after it: ignored
        old = {"text": u.see_text, "choices": [AS.Choice("predict", "x", u.see_text + " x")]}
        seq = u.see_seq - 1
        u.see_round = None
        u.assist_work.do(lambda: old, lambda r, e: None)
        u.see_ask(u.see_gen, seq, "", ["meet at neon"], READINGS)
        time.sleep(0.5)
        self.wait(lambda: True)
        self.assertEqual(u.see_choices(), [])

    def test_text_that_changed_since_the_round_makes_it_stale(self):
        u = self.make()
        u.see_read(PAYLOAD)
        self.wait(lambda: u.see_round is not None)
        u.see_text = "something typed"
        self.assertEqual(u.see_choices(), [])
        u.see_choose(1)
        self.assertEqual(u.see_text, "something typed")

    def test_without_the_assistant_the_other_readings_are_the_choices(self):
        u = self.make(assistant=AS.Assistant(["/nonexistent/glassine-predict"]))
        u.see_read(PAYLOAD)
        self.wait(lambda: u.see_round is not None)
        self.assertEqual([(c.kind, c.label) for c in u.see_choices()], [("correct", "noon"), ("correct", "moon")])

    def test_the_text_typed_is_the_persons_and_clearing_the_pen_keeps_the_settled_text(self):
        u = self.make()
        u.see_changed("typed text")
        self.assertEqual((u.see_text, u.see_base), ("typed text", "typed text"))
        u.see_read(PAYLOAD)
        self.wait(lambda: u.see_ink == "meet at neon")
        self.assertEqual(u.see_text, "typed text meet at neon")
        u.see_cleared()
        self.assertEqual(u.see_text, "typed text")
        u.see_start_again()
        self.assertEqual(u.see_text, "")

    def test_leaving_the_page_keeps_the_text_and_ends_the_round(self):
        u = self.make()
        u.see_read(PAYLOAD)
        self.wait(lambda: u.see_round is not None)
        u.close_see()
        self.assertEqual((u.see_text, u.see_base, u.see_ink), ("meet at neon", "meet at neon", ""))
        self.assertIsNone(u.see_round)

    def test_the_font_not_ready_keeps_the_result_area_and_says_why(self):
        """the area follows the switch alone: a font that cannot draw is said inside the area, it does not hide it"""
        u = self.make()
        u.font = {}
        self.assertTrue(self.ui.see_writing(u))
        self.assertEqual(u.result_wait(), self.home.HAND_LOCKED)


class Sheets(unittest.TestCase):
    """Neaten my writing and Write something: two pages, each with the height the screen can give the area"""

    def setUp(self):
        self.ui, self.pages, self.home = gui()

    def kinds(self):
        prompts = W.load_prompts("en", self.models())
        longest = max(prompts, key=lambda p: len(p[1]))
        return [("neat", None), ("something", longest), ("something", ("open", ""))] + \
               [("something", p) for p in prompts]

    def models(self):
        d = Path(tempfile.mkdtemp(prefix="hw-see-models-"))
        (d / "en").mkdir()
        os.symlink(ROOT / "prompts" / "en", d / "en" / "prompts")
        return str(d)

    def sheet(self, kind, prompt, unsure=False):
        u = self.ui.demo("play.neat")
        u.play = {"kind": kind, "prompt": prompt}
        if unsure:
            u.neat_unsure = [{"line": 0, "text": "x", "words": ["trairn"], "alts": ["train", "trains"]}]
        return u

    def test_the_writing_area_keeps_a_third_of_a_portrait_window_and_the_larger_part_of_a_turned_one(self):
        """FR-006a, at the app's default window (702 x 884 design px) and turned (936 x 702)"""
        for kind, prompt in self.kinds():
            for unsure in (False, True):
                u = self.sheet(kind, prompt, unsure)
                lay = self.ui.layout(u, 702, 884)
                self.assertGreaterEqual(lay["area"][3], 884 / 3, (kind, prompt, unsure, lay))
                lay = self.ui.layout(u, 936, 702)
                self.assertGreater(lay["area"][2], 936 / 2, (kind, prompt))
                self.assertGreater(lay["area"][3], 702 / 2, (kind, prompt))

    def test_the_write_page_has_one_strength_control_and_the_prompt_only_when_asked_for(self):
        """FR-006, FR-006a, FR-010: the five steps are always there; the prompt shows above the area only after the button"""
        PT, PGS = self.home.PT, self.home.PGS
        seen = {}

        def run(kind, prompt):
            texts, segs = [], []
            u = self.sheet(kind, prompt)
            real_text, real_segs = PT.text, PGS.segs
            with mock.patch.object(PT, "text", lambda cr, s, *a, **k: (texts.append(s), real_text(cr, s, *a, **k))[1]), \
                    mock.patch.object(PGS, "segs", lambda cr, k, hits, x, y, w, items, *a, **kw:
                                      (segs.append([i[1] for i in items]), real_segs(cr, k, hits, x, y, w, items, *a, **kw))[1]):
                self.home.write_top(self.ui._probe(), u, self.ui.Hits(), 702, head=False)
                self.home.write_bottom(self.ui._probe(), u, self.ui.Hits(), 702, 400, None)
            return texts, segs
        nt, ns = run("neat", None)
        st, ss = run("something", ("copy", "Slow and steady wins the race."))
        steps = ["Original", "Light", "Medium", "Strong", "Neatest"]
        self.assertIn("Slow and steady wins the race.", st)
        self.assertNotIn("Slow and steady wins the race.", nt)
        self.assertIn(steps, ns)
        self.assertIn(steps, ss)                                             # the strength is the page's, prompt or not
        self.assertIn("Give me something to write", nt)
        self.assertIn("Another one", st)
        self.assertNotIn("Give me something to write", st)

    def test_each_door_opens_its_own_page(self):
        u = self.ui.demo("home")
        u.open_neat = mock.Mock()
        u.open_something = mock.Mock()
        u.open_hand = mock.Mock()
        u.open_door("write")
        u.open_neat.assert_called_once()
        u.open_something.assert_not_called()
        u.open_door("prompt")
        u.open_something.assert_called_once()
        u.open_door("hand")
        u.open_hand.assert_called_once()


if __name__ == "__main__":
    unittest.main()
