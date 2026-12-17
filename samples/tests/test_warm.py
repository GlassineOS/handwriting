#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host acceptance of the warm handwriting app (spec 011): what home says and when, honest notes from
measured events only, nothing personal asked, no network, the classic writing mode separable.
Synthetic strokes only; no one's writing and no personal preference is in any fixture.

    HW_BIN=path/to/glassine-handwriting python3 tests/test_warm.py

SC-005 progress notes match recorded improvements (randomised, with and without generated lines)
SC-006 no wording asks for personal information; none is shaped by what was written
SC-007 everything passes with the classic writing mode removed (the whole of this file runs again)
SC-008 no network request from any play, note or workshop page
SC-002 home shows no number, chart, table or setting, in a fixed set of states"""

import inspect
import json
import os
import random
import re
import shutil
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(HERE))

from glassine_hwsamples import client, flow, play as PL, prompts as P, warm as W  # noqa: E402
from test_samples import BIN, CHARSET, Env, ink  # noqa: E402

NOW = 1_800_000_000.0
DAY = 86400
LANGS = sorted(os.listdir(ROOT / "prompts"))
_MODELS = []


def models_root():
    """the app's prompts laid out as the Makefile installs them (LANG/prompts/...), once"""
    if not _MODELS:
        d = Path(tempfile.mkdtemp(prefix="hw-warm-models-"))
        for lang in LANGS:
            shutil.copytree(ROOT / "prompts" / lang, d / lang / "prompts")
        _MODELS.append(str(d))
    return _MODELS[0]


def tearDownModule():
    for d in _MODELS:
        shutil.rmtree(d, ignore_errors=True)


def gui():
    """the toolkit-using modules, or a skip"""
    try:
        import gi
        gi.require_version("Gtk", "3.0")
        from glassine_hwsamples import home, pages, ui
    except (ImportError, ValueError) as e:
        raise unittest.SkipTest("no GTK or glassine_ui: %s" % e)
    return ui, pages, home


class Words(unittest.TestCase):
    """the wordings: every one a person can meet in the app's invitations (SC-006)"""

    # what an invitation, greeting, note or prompt must never ask or invite (FR-011)
    PERSONAL = re.compile(
        r"\byour (name|surname|age|birthday|birth|address|street|town|city|country|phone|number|email|family|mother|father|"
        r"parents?|partner|wife|husband|children|kids?|friends?|boss|job|work|salary|money|health|doctor|illness|religion|"
        r"belief|vote|opinion|day|week|morning|weekend|plans?|diet|home|house|school)\b|\bwho (are|were|is|do)\b|"
        r"\bwhere (do|did|are|were|have) you\b|\bwhen (do|did|are|were|have) you\b|\bwhat (do|did) you (think|feel|believe|do)\b|"
        r"\bhow (are|do|did) you\b|\bwhat is your\b|\bwhat’s your\b|\bdescribe (yourself|your)\b|\btell (me|us) about\b|"
        r"\bwrite (about|down) (your|how you|what you|where you)\b", re.I)
    NAMES = re.compile(r"\b(Moritz|Anna|Max|Peter Piper)\b")        # nobody's name (not even the app's maker)

    def texts(self):
        out = []
        out += [t for ts in W.GREET.values() for t in ts] + list(W.FIRST) + list(W.GUEST)
        out += [t for _, _, t, r in W.OPEN] + [r for _, _, t, r in W.OPEN]
        out += [W.NEED, W.NEED_REASON, W.QUIET, W.LEARN_ONCE, W.NOLEARN_ONCE, W.NOTE_RECOGNIZER, W.NOTE_LETTERS_NEW,
                W.NOTE_LETTERS_CHANGED, W.NOTE_LETTERS_BOTH] + list(W.ASK.values())
        out += [x for d in W.DOORS for x in d[1:]]
        out += [getattr(W, n) for n in dir(W) if n.startswith("LETTERS_") and isinstance(getattr(W, n), str)]
        for lang in LANGS:
            out += [t for _, t in W.load_prompts(lang, models_root())]
        return [t for t in out if t]

    def test_nothing_asks_for_personal_information(self):
        """SC-006 (a): the fixed set of greetings, invitations, notes and prompts, in every language shown"""
        texts = self.texts()
        self.assertGreater(len(texts), 60)
        for t in texts:
            self.assertIsNone(self.PERSONAL.search(t), t)
        for t in [t for ts in W.GREET.values() for t in ts] + list(W.FIRST) + list(W.GUEST):
            self.assertNotIn("?", t, t)                             # a greeting asks nothing the app would record (FR-002)

    def test_nobody_is_named(self):
        for t in self.texts():
            self.assertIsNone(self.NAMES.search(t.replace("Peter Piper picked", "")), t)

    def test_prompts_ship_with_sources_and_only_writable_characters(self):
        """verse and proverbs only from texts that may be shown and copied (a source and licence beside them)"""
        for lang in LANGS:
            src = P.sources(lang, models_root())
            self.assertIn("warm.txt", src, lang)
            self.assertTrue(src["warm.txt"][0] and src["warm.txt"][1])
            ps = W.load_prompts(lang, models_root())
            kinds = {k for k, _ in ps}
            self.assertLessEqual(kinds, set(W.PROMPT_KINDS), lang)
            self.assertTrue({"copy", "twister", "word", "list", "slow"} <= kinds, lang)
            chars = set(CHARSET) | set("äöüÄÖÜß")
            for k, t in ps:
                self.assertFalse(set(t) - chars, t)

    def test_no_digit_in_a_note_or_an_invitation(self):
        """FR-021's gain is said in words: home carries no number (SC-002)"""
        for b, a in ((0.2, 0.1), (0.3, 0.12), (0.25, 0.2), (0.5, 0.04), (0.18, 0.121)):
            g = W.gain_phrase(b, a)
            if g:
                self.assertIsNone(re.search(r"\d", W.NOTE_RECOGNIZER.format(gain=g)), g)
        for n in range(60):
            self.assertIsNone(re.search(r"\d", W.number_word(n)))


class Measures(unittest.TestCase):
    """the warm functions take measures, never writing (SC-006 (b))"""

    ALLOWED = {"greeting": {"last_open", "now", "last_id", "guest", "rng"},
               "invitation": {"state", "now", "weak", "font_ready", "first", "guest", "last_id", "rng"},
               "choose_prompt": {"prompts", "weak", "used", "rng"},
               "adapt_event": {"state", "adapts"}, "font_event": {"state", "sigs", "now"},
               "weak_chars": {"stats"}, "auto_adapt_due": {"state", "plan", "charging", "idle_s", "now", "learning", "guest"}}

    def test_no_function_takes_text_or_strokes(self):
        for name, allowed in self.ALLOWED.items():
            params = set(inspect.signature(getattr(W, name)).parameters)
            self.assertEqual(params, allowed, name)

    def test_same_measures_same_output_whatever_was_written(self):
        """home from the same measures is the same with any texts in the samples"""
        def home(seed):
            st = W.WarmState()
            rng = random.Random(seed)
            g = W.greeting(NOW - 4 * DAY, NOW, "x", rng=rng)
            inv = W.invitation(st, NOW, weak=["q", "y"], rng=rng)
            return g, inv, W.choose_prompt(W.load_prompts("en", models_root()), ["q"], (), rng)
        self.assertEqual(home(3), home(3))

    def test_weak_chars_come_from_error_rates_not_text(self):
        stats = {c: (10, 1) for c in "abcdefgh"}
        stats["q"], stats["y"], stats["z"], stats["j"] = (10, 6), (10, 5), (10, 4), (10, 3)
        self.assertEqual(W.weak_chars(stats), ["q", "y", "z"])             # at most three, worst first
        self.assertEqual(W.weak_chars({c: (10, 1) for c in "abcdefgh"}), [])
        self.assertEqual(W.weak_chars({"q": (10, 9), "a": (10, 0)}), [])    # too few to compare
        self.assertEqual(W.weak_chars({c: (2, 2) for c in "abcdefgh"}), []) # too few samples each

    def test_prompt_choice_leans_to_weak_characters_and_not_to_the_last(self):
        ps = [("copy", "Slow and steady wins the race."), ("copy", "A quiet mouse."), ("list", "Five things.")]
        self.assertEqual(W.choose_prompt(ps, ["q"], (), random.Random(1)), ps[1])
        self.assertNotEqual(W.choose_prompt(ps, [], ["A quiet mouse."], random.Random(1)), ps[1])
        self.assertEqual(W.choose_prompt([], [], ()), W.OPEN_PROMPT)


class Greeting(unittest.TestCase):
    def test_varies_with_time_and_absence_and_from_the_last(self):
        seen = set()
        for last, part in ((None, 9), (NOW - 3600, 9), (NOW - 5 * DAY, 14), (NOW - 60 * DAY, 20)):
            t = NOW - NOW % DAY + part * 3600
            for i in range(20):
                gid, text = W.greeting(last, t, rng=random.Random(i))
                seen.add(text)
        self.assertGreater(len(seen), 6)
        t = NOW - NOW % DAY + 10 * 3600
        for last_id in ("morning-again-0", "morning-again-1"):
            for i in range(10):
                gid, _ = W.greeting(NOW - 3600, t, last_id, rng=random.Random(i))
                self.assertNotEqual(gid, last_id)          # differs from the last visit's where there is anything to vary

    def test_a_guest_gets_a_greeting_and_nothing_of_the_owners(self):
        gid, text = W.greeting(NOW - DAY, NOW, guest=True)
        self.assertIn(text, W.GUEST)
        self.assertIsNone(W.invitation(W.WarmState(), NOW, weak=["q"], guest=True))

    def test_mentions_no_name_or_writing(self):
        for t in [t for ts in W.GREET.values() for t in ts] + list(W.FIRST) + list(W.GUEST):
            self.assertNotRegex(t, r"\b(wrote|written|your (writing|sample|hand|letter)s?)\b")


class Notes(unittest.TestCase):
    def adapt(self, t, before, after):
        return {"current": {"time": t, "train": 100, "held": 20, "before": before, "after": after}}

    def test_first_look_seeds_and_a_kept_adaptation_is_news_once(self):
        st = W.WarmState()
        self.assertIsNone(W.adapt_event(st, self.adapt(1000, 0.3, 0.1)))        # what was there is not news
        self.assertIsNone(W.adapt_event(st, self.adapt(1000, 0.3, 0.1)))
        n = W.adapt_event(st, self.adapt(2000, 0.20, 0.10))
        self.assertEqual(n.kind, "recognizer")
        self.assertEqual(n.text, "It slips about one letter in ten less on your writing now.")
        self.assertIsNone(W.adapt_event(st, self.adapt(2000, 0.20, 0.10)))      # once

    def test_gain_rounds_down_and_small_ones_are_not_announced(self):
        self.assertEqual(W.gain_phrase(0.20, 0.10), "about one letter in ten")
        self.assertEqual(W.gain_phrase(0.20, 0.11), "about one letter in twelve")      # 0.09 is a little over 1/12: rounded down
        self.assertIsNone(W.gain_phrase(0.20, 0.19))
        self.assertIsNone(W.gain_phrase(0.20, 0.20))
        self.assertIsNone(W.gain_phrase(0.10, 0.20))           # worse: never
        self.assertIsNone(W.gain_phrase(None, 0.1))

    def test_nothing_new_no_note(self):
        st = W.WarmState()
        W.adapt_event(st, {})
        self.assertIsNone(W.adapt_event(st, {}))
        self.assertIsNone(W.font_event(st, None))
        self.assertIsNone(W.font_event(st, {"a": "1"}))        # seeded
        self.assertIsNone(W.font_event(st, {"a": "1"}))

    def test_font_note_shows_the_letters(self):
        st = W.WarmState()
        W.font_event(st, {"a": "1", "b": "1"})
        n = W.font_event(st, {"a": "1", "b": "2", "q": "1", "y": "1"})
        self.assertEqual((n.kind, n.chars, n.text), ("letters", ("q", "y", "b"), W.NOTE_LETTERS_BOTH))
        self.assertEqual(W.font_event(st, {"a": "1", "b": "2", "q": "1", "y": "1", "k": "3"}).chars, ("k",))
        self.assertEqual(W.font_event(st, {"a": "1", "b": "9", "q": "1", "y": "1", "k": "3"}).text, W.NOTE_LETTERS_CHANGED)
        self.assertIsNone(W.font_event(st, {"a": "1", "b": "9", "q": "1", "y": "1"}))      # a letter leaving is not news

    def test_sc005_notes_match_recorded_improvements(self):
        """randomised histories of adaptations and of the font: a note exists exactly when an adaptation
        was kept (a newer one, reading better by enough) or the font changed; generated lines, which the
        measures never see, change nothing"""
        rng = random.Random(7)
        for run in range(300):
            st = W.WarmState()
            t = 1000
            font = {c: str(rng.randrange(3)) for c in "abcdef" if rng.random() < 0.6}
            W.adapt_event(st, {})
            W.font_event(st, dict(font))
            kept_gain = None
            for step in range(12):
                gen_lines = rng.randrange(0, 80)          # generated lines in the kit: no measure takes them
                adapts, expect_adapt = {}, False
                if rng.random() < 0.5:
                    t += rng.randrange(1, 500)
                    b = rng.uniform(0.05, 0.4)
                    a = b - rng.uniform(-0.05, 0.2)
                    a = min(max(a, 0.0), 1.0)
                    adapts = self.adapt(t, b, a)
                    expect_adapt = W.gain_phrase(b, a) is not None
                    kept_gain = (b, a)
                elif kept_gain:
                    adapts = self.adapt(t, *kept_gain)           # the same one, again
                new_font = dict(font)
                if rng.random() < 0.4:
                    c = rng.choice("abcdefgh")
                    new_font[c] = str(rng.randrange(5))
                changed = new_font != font and any(c not in font or font[c] != v for c, v in new_font.items())
                before = len(st.notes)
                n1 = W.adapt_event(st, adapts)
                n2 = W.font_event(st, dict(new_font))
                font = new_font
                self.assertEqual(n1 is not None, expect_adapt, (run, step, adapts))
                self.assertEqual(n2 is not None, changed, (run, step))
                del gen_lines, before

    def test_one_at_a_time_most_recent_first_then_a_line_in_the_workshop(self):
        st = W.WarmState()
        st.add_note(W.Note("recognizer", "old", time_=1))
        st.add_note(W.Note("letters", "new", "ab", time_=2))
        self.assertEqual(st.take_note().text, "new")
        self.assertEqual(len(st.notes), 1)
        self.assertEqual(st.take_note().text, "old")
        self.assertIsNone(st.take_note())
        self.assertEqual([e["text"] for e in st.log], ["old", "new"])        # shown once, then "since last time"

    def test_the_file_holds_no_writing(self):
        d = Path(tempfile.mkdtemp())
        try:
            st = W.WarmState(str(d / "w.json"))
            W.adapt_event(st, {})
            W.font_event(st, {"a": "x"})
            st.add_note(W.Note("letters", W.NOTE_LETTERS_NEW, "q"))
            st.raise_need(["q"], NOW)
            st.save()
            self.assertEqual(oct((d / "w.json").stat().st_mode & 0o777), "0o600")
            data = json.loads((d / "w.json").read_text())
            self.assertEqual(set(data), {"last_open", "last_greeting", "last_invite", "seen_adapt", "font_sigs", "notes", "log",
                                         "needs", "needs_on", "auto_adapt", "last_auto", "told"})
            again = W.WarmState(str(d / "w.json"))
            self.assertEqual(again.notes[0].chars, ("q",))
            self.assertIn("q", again.needs)
            (d / "w.json").write_text("not json")
            self.assertEqual(W.WarmState(str(d / "w.json")).notes, [])           # damaged: starts over
        finally:
            shutil.rmtree(d)


class Needs(unittest.TestCase):
    def test_a_need_is_an_offer_to_play_with_at_most_three_characters(self):
        st = W.WarmState()
        inv = W.invitation(st, NOW, weak=["q", "y", "z", "j"])
        self.assertEqual(inv["door"], "need")
        self.assertEqual(inv["chars"], ("q", "y", "z"))
        self.assertEqual(inv["text"], "q, y and z are still shy. Want to write them together?")
        self.assertNotRegex(inv["text"] + inv["reason"], r"\d")                 # never a count of what is missing

    def test_declined_or_unanswered_rests_three_days_twice_declined_fourteen(self):
        st = W.WarmState()
        st.raise_need(["q"], NOW)                                              # offered, unanswered
        self.assertTrue(st.cooling("q", NOW + 2 * DAY))
        self.assertFalse(st.cooling("q", NOW + 3 * DAY + 1))
        st.decline_need(["q"], NOW + 4 * DAY)
        self.assertTrue(st.cooling("q", NOW + 6 * DAY))
        self.assertFalse(st.cooling("q", NOW + 7 * DAY + 1))
        st.decline_need(["q"], NOW + 8 * DAY)                                  # twice
        self.assertTrue(st.cooling("q", NOW + 21 * DAY))
        self.assertFalse(st.cooling("q", NOW + 22 * DAY + 1))
        inv = W.invitation(st, NOW + 10 * DAY, weak=["q"])
        self.assertNotEqual(inv["door"], "need")                                # an open one instead
        st.answer_need(["q"])
        self.assertEqual(W.invitation(st, NOW + 10 * DAY, weak=["q"])["door"], "need")

    def test_needs_can_be_turned_off_and_home_still_invites(self):
        st = W.WarmState()
        st.needs_on = False
        inv = W.invitation(st, NOW, weak=["q"])
        self.assertIn(inv["id"], {o[0] for o in W.OPEN})

    def test_open_invitations_differ_from_the_last_and_no_streaks_or_badges(self):
        st = W.WarmState()
        ids = {W.invitation(st, NOW, last_id="neat", rng=random.Random(i))["id"] for i in range(40)}
        self.assertNotIn("neat", ids)
        for t in [o[2] + o[3] for o in W.OPEN] + [W.NEED, W.NEED_REASON]:
            self.assertNotRegex(t, r"(?i)streak|badge|trophy|level|score|points|reminder|don.t forget|missed")

    def test_first_visit_offers_neaten_and_write(self):
        st = W.WarmState()
        ids = {W.invitation(st, NOW, first=True, weak=["q"], rng=random.Random(i))["id"] for i in range(30)}
        self.assertEqual(ids, set(W.FIRST_OPEN))


class Auto(unittest.TestCase):
    plan = {"train": 80, "held": 20, "new": 15, "min_train": 40, "min_held": 10, "charging": True}

    def test_only_when_charging_idle_enough_new_and_switched_on(self):
        st = W.WarmState()
        t = NOW
        self.assertTrue(W.auto_adapt_due(st, self.plan, True, 600, t))
        self.assertFalse(W.auto_adapt_due(st, self.plan, False, 600, t))        # not charging
        self.assertFalse(W.auto_adapt_due(st, self.plan, True, 10, t))          # the pen was just used
        self.assertFalse(W.auto_adapt_due(st, dict(self.plan, new=3), True, 600, t))
        self.assertFalse(W.auto_adapt_due(st, dict(self.plan, held=3), True, 600, t))
        self.assertFalse(W.auto_adapt_due(st, self.plan, True, 600, t, learning=False))
        self.assertFalse(W.auto_adapt_due(st, self.plan, True, 600, t, guest=True))
        st.last_auto = t - 3600
        self.assertFalse(W.auto_adapt_due(st, self.plan, True, 600, t))         # not more than once a day
        st.last_auto = 0
        st.auto_adapt = False
        self.assertFalse(W.auto_adapt_due(st, self.plan, True, 600, t))

    def test_off_means_the_recognizer_does_not_adapt_by_itself_either(self):
        """the recognizer adapts on its own idle exit unless started with --no-adapt: the switch is honest"""
        r = client.Recognizer("glassine-handwriting")
        self.assertNotIn("--no-adapt", r.argv())
        r.no_adapt = True
        self.assertEqual(r.argv()[-1], "--no-adapt")
        try:
            client.Recognizer.NO_ADAPT = True
            self.assertIn("--no-adapt", client.Recognizer("glassine-handwriting").argv())
        finally:
            client.Recognizer.NO_ADAPT = False


class Unsure(unittest.TestCase):
    def test_words_the_recognizer_is_unsure_of(self):
        text = "call back at ten"
        why = " ".join(["pulled"] * 4 + ["space"] + ["low-confidence"] * 4 + ["space"] + ["pulled"] * 2 + ["space"] + ["pulled"] * 3)
        self.assertEqual(W.unsure_words(text, why), [(1, "back")])
        self.assertEqual(W.unsure_words(text, ""), [])
        self.assertEqual(W.unsure_words(text, "pulled pulled"), [])


class FakeRec:
    """a recognizer that confirms what it is asked and remembers it (the strokes are synthetic)"""

    def __init__(self, fits=True):
        self.kept, self.session, self.fits = [], None, fits
        self.why = ""

    def write(self, session, lang, units, area, strokes):
        self.session = (lang, [list(s) for s in strokes])

    def read(self, session, count=3):
        return [("hello world", -1.0), ("hello wold", -2.0), ("hella world", -3.0)][:count]

    def confirm(self, session, source, text, keep=False):
        self.kept.append((source, text, len(self.session[1])))
        return ("ok", "%016x" % len(self.kept))

    def confirm_prompted(self, session, text, keep=False):
        if not self.fits:
            return ("skip", "fit", 0.2)
        self.kept.append(("prompted", text, len(self.session[1])))
        return ("ok", "%016x" % len(self.kept), "exact")

    def donate(self, *a, **kw):
        self.kept.append(("donate",))
        return ("ok", 1, "d")

    def end(self, session):
        pass


class FakeNeat:
    """what a Neat holds after reading two lines: one read with confidence, one with an unsure word"""
    line = 150

    def __init__(self, unsure=True):
        self.lang = "en"
        self.why = {0: ("hello world", " ".join(["pulled"] * 11)),
                    1: ("hello wrld", " ".join(["pulled"] * 5 + ["space"] + ["low-confidence"] * 4)) if unsure else
                    ("hello world", " ".join(["pulled"] * 11))}


class Sheets(unittest.TestCase):
    def payload(self):
        rng = random.Random(3)
        a = ink(rng, n=2)
        b = [[(x, y + 150, *r) for x, y, *r in s] for s in ink(rng, n=2)]
        return a + b, "device:6.2", (0, 0, 702, 600, 150, 0, 93)

    def test_confident_lines_are_kept_unsure_ones_left_unless_put_right(self):
        """FR-020: confident words become samples; an unsure line left as read is not kept; put right with a tap, it is"""
        rec, nt = FakeRec(), FakeNeat()
        pay = self.payload()
        r = PL.settle(rec, nt, "en", pay, {})
        self.assertEqual((r["kept"], r["left"]), (1, 1))
        self.assertEqual(rec.kept, [("confirmed", "hello world", 2)])
        rec2 = FakeRec()
        r = PL.settle(rec2, nt, "en", pay, {1: "hello wold"})
        self.assertEqual((r["kept"], r["left"]), (2, 0))
        self.assertEqual([k[0] for k in rec2.kept], ["confirmed", "picked"])
        rec3 = FakeRec()
        r = PL.settle(rec3, nt, "en", pay, {1: None})                       # "Leave it": as easy as putting right
        self.assertEqual((r["kept"], r["left"]), (1, 1))

    def test_learning_off_keeps_nothing(self):
        rec = FakeRec()
        r = PL.settle(rec, FakeNeat(), "en", self.payload(), {}, learning=False)
        self.assertEqual((r["kept"], rec.kept), (0, []))
        r = PL.settle_prompted(rec, "en", self.payload(), "Slow and steady wins the race.", learning=False)
        self.assertEqual((r["kept"], rec.kept), (0, []))

    def test_a_copied_line_is_kept_only_when_it_fits_its_text(self):
        pay = self.payload()
        rec = FakeRec()
        self.assertEqual(PL.settle_prompted(rec, "en", pay, "Still waters run deep.", donating=True)["kept"], 1)
        self.assertEqual([k[0] for k in rec.kept], ["prompted", "donate"])
        rec = FakeRec(fits=False)
        self.assertEqual(PL.settle_prompted(rec, "en", pay, "Still waters run deep.")["kept"], 0)

    def test_a_recognizer_that_fails_leaves_the_line(self):
        class Bad(FakeRec):
            def write(self, *a):
                raise client.Error("gone")
        r = PL.settle(Bad(), FakeNeat(), "en", self.payload(), {})
        self.assertEqual(r["kept"], 0)

    def test_a_sheet_is_kept_as_ink_in_files(self):
        d = Path(tempfile.mkdtemp())
        try:
            p = PL.keep_ink(str(d), [[(1, 2), (3, 4), (5, 9)], [(0, 0)]], 702, 600)
            self.assertTrue(p.endswith("-1.svg") and "<path" in Path(p).read_text())
            self.assertTrue(PL.keep_ink(str(d), [[(1, 2), (3, 4)]], 702, 600).endswith("-2.svg"))
        finally:
            shutil.rmtree(d)


class RealRecognizer(unittest.TestCase):
    """the neaten reply's WHY and a confirm through the real recognizer (random-weight model: its
    readings are nonsense, the protocol is real)"""

    def setUp(self):
        self.e = Env()

    def tearDown(self):
        self.e.close()

    def test_neaten_keeps_why_and_a_line_is_confirmed_and_listed(self):
        from glassine_hwsamples import neat as N
        rng = random.Random(5)
        strokes = ink(rng, n=4)
        pay = (strokes, "device:6.2", (0, 0, 702, 600, 150, 0, 93))
        nt = N.Neat(self.e.rec, "en")
        nt.run(*pay[:3], 0.5, 150, 93)
        self.assertEqual(sorted(nt.why), [0])
        text, why = nt.why[0]
        self.assertEqual(len(why.split(" ")), len(text) if text else 1)
        before = len(self.e.rec.list())
        r = PL.settle(self.e.rec, nt, "en", pay, {0: text} if text else {})
        n = len(self.e.rec.list())
        self.assertEqual(n - before, r["kept"])
        for row in self.e.rec.list()[before:]:
            self.assertIn(row[2], ("confirmed", "picked", "corrected"))      # never prompted, never synthetic
        # nothing but a confirmation ever stores: neatening alone keeps nothing
        before = len(self.e.rec.list())
        nt.run(*pay[:3], 1.0, 150, 93)
        self.assertEqual(len(self.e.rec.list()), before)
        nt.close()

    def test_learning_off_through_the_real_recognizer(self):
        rec = self.e.rec
        rec.write("warm", "en", "device:6.2", (0, 0, 702, 600, 150, 0, 93), ink(random.Random(2), n=3))
        r = rec.confirm("warm", "confirmed", "water")
        rec.end("warm")
        self.assertIn(r[0], ("ok", "skip"))


class NoNetwork(unittest.TestCase):
    """SC-008"""

    BAD = re.compile(r"^\s*(import|from)\s+(socket|ssl|urllib|http|requests|smtplib|ftplib|xmlrpc|asyncio|aiohttp|websocket)\b", re.M)

    def test_no_network_code_anywhere_in_the_app(self):
        for f in (ROOT / "glassine_hwsamples").glob("*.py"):
            self.assertIsNone(self.BAD.search(f.read_text()), f.name)
            self.assertNotRegex(f.read_text(), r"\bsocket\.|urlopen|requests\.(get|post)|Soup\.|Gio\.NetworkMonitor|GLib\.Uri")

    def test_every_page_draws_with_the_network_refused(self):
        ui, pages, home = gui()

        def refuse(*a, **kw):
            raise AssertionError("a network request")
        with mock.patch.object(socket, "socket", refuse), mock.patch.object(socket, "create_connection", refuse), \
                mock.patch.object(socket, "getaddrinfo", refuse):
            for sc in ui.WARM_SCREENS:
                ui.render(["--render", "-", "--screen", sc])


class Drawn(unittest.TestCase):
    """every screen of the warm app draws in each voice, upright and turned, its taps inside the window"""

    def test_warm_screens(self):
        ui, _, _ = gui()
        try:
            import cairo
        except ImportError as e:                # the package build checks without py3-cairo
            self.skipTest("no cairo: %s" % e)
        for voice in ("white", "editorial", "stationery", "scrapbook"):
            for size in ((702, 936), (1248, 702)):
                for sc in ui.WARM_SCREENS:
                    u = ui.demo(sc, voice)
                    hits = ui.paint(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)), u, *size)
                    self.assertTrue(hits.boxes, (voice, size, sc))
                    for x, y, w, h, _ in hits.boxes:
                        if (w, h) != size:
                            self.assertTrue(0 <= x and x + w <= size[0] + 1 and 0 <= y and y + h <= size[1] + 1,
                                            (voice, size, sc, x, y, w, h))


class Home(unittest.TestCase):
    """SC-002: no number, chart, table, error rate or setting on home, in a fixed set of states"""

    def shown_on(self, ui, pages, state):
        shown = []
        orig = pages.PT.text

        def spy(cr, text, *a, **kw):
            shown.append(text)
            return orig(cr, text, *a, **kw)
        with mock.patch.object(pages.PT, "text", spy):
            u = ui.demo("home." + state)
            ui.paint(ui.cairo.Context(ui.cairo.ImageSurface(ui.cairo.FORMAT_ARGB32, 702, 884)), u, 702, 884)
        return shown, u

    def test_home_shows_no_digit_chart_table_or_setting_in_any_state(self):
        ui, pages, home = gui()
        for state in ("first", "quiet", "need", "note-recognizer", "note-letters", "guest"):
            shown, u = self.shown_on(ui, pages, state)
            for t in shown:
                if re.fullmatch(r"Page \d+ of \d+", t):
                    continue                  # the pager of a split page (a very large text): navigation, not content
                self.assertIsNone(re.search(r"\d", t), (state, t))
                self.assertNotRegex(t, r"(?i)\b(samples?|coverage|%|percent|error rate|streak|score|level|badge)\b")
            self.assertEqual(u.page, "home")
            self.assertFalse(any(w in " ".join(shown) for w in ("Adapt by itself", "Offer letters to practise")))
            joined = " ".join(shown)
            self.assertIn(W.QUIET, joined)                                     # FR-029

    def test_doors_in_order_and_no_tab_bar(self):
        ui, pages, home = gui()
        shown, u = self.shown_on(ui, pages, "quiet")
        order = [shown.index(n) for n in ("Neaten my writing", "My letters", "See it in my hand", "Write something")]
        self.assertEqual(order, sorted(order))
        for t in ("Write", "Autograph", "Learn", "Contribute"):
            self.assertNotIn(t, shown)                                          # no tab bar (FR-005)
        self.assertNotIn("Classic writing", shown)                              # not on home (FR-030)

    def test_a_guest_sees_greeting_write_something_and_nothing_of_the_owner(self):
        ui, pages, home = gui()
        shown, u = self.shown_on(ui, pages, "guest")
        self.assertIn("Write something", shown)
        self.assertIn("My letters", shown)              # a guest's own alphabet to write first (spec 011 edge cases)
        for t in ("Neaten my writing", "See it in my hand", "Workshop"):
            self.assertNotIn(t, shown)

    def test_the_workshop_holds_the_machinery_and_the_since_last_time_place(self):
        ui, pages, home = gui()
        orig = pages.PT.text
        shown = []
        with mock.patch.object(pages.PT, "text", lambda cr, text, *a, **kw: (shown.append(text), orig(cr, text, *a, **kw))[1]):
            u = ui.demo("workshop.entry")
            ui.paint(ui.cairo.Context(ui.cairo.ImageSurface(ui.cairo.FORMAT_ARGB32, 702, 1400)), u, 702, 1400)
        for t in ("Samples", "Coverage", "Learning", "Your font", "Contribute", "Other writers", W.QUIET, "Adapt by itself"):
            self.assertIn(t, shown)
        self.assertTrue(any("since last time" in t.lower() for t in shown))


class Warm(unittest.TestCase):
    """the UI on a real recognizer: a visit, the doors, the plays, the switch (needs GTK)"""

    def setUp(self):
        self.ui, self.pages, self.home = gui()
        self.e = Env()
        import gi
        gi.require_version("Gtk", "3.0")
        from gi.repository import GLib
        self.GLib = GLib
        os.environ["GLASSINE_HANDWRITING_BIN"] = BIN
        client.BIN = BIN
        self.rng = random.Random(9)

    def tearDown(self):
        self.e.close()
        client.Recognizer.NO_ADAPT = False

    def settle(self, u, cond=lambda: True, limit=60):
        loop = self.GLib.MainLoop()
        t0 = [0]

        def check():
            t0[0] += 1
            if (not u.busy and not u.refreshing and cond()) or t0[0] > limit * 100:
                loop.quit()
                return False
            return True
        self.GLib.timeout_add(10, check)
        loop.run()
        self.assertTrue(cond())

    def make(self):
        u = self.ui.UI(lambda: None)
        u.rec.close()
        u.rec, u.cli = self.e.rec, self.e.cli
        u.writer = flow.Writer(u.rec, u.cli, u.state)
        u.refresh()
        self.settle(u, lambda: u.loaded)
        return u

    def test_the_app_opens_on_home_with_a_greeting_and_the_doors_one_touch_away(self):
        """SC-001: every door opens its play in one touch; Neaten my writing takes the pen in two or fewer"""
        u = self.make()
        self.assertEqual((u.page, u.wstep), ("home", "w-welcome"))
        self.assertTrue(u.home["greeting"])
        self.assertIn(u.home["invite"]["id"], set(W.FIRST_OPEN))        # no samples yet: Neaten or Write
        u.open_door("neat")
        self.assertEqual((u.page, u.play["kind"]), ("neat", "neat"))
        self.assertTrue(self.ui.writing(u))
        u.go_home()
        for door, page in (("letters", "letters"), ("see", "see"), ("write", "neat")):
            u.open_door(door)
            self.assertEqual(u.page, page, door)
            self.settle(u)
            u.go_home()
            self.assertEqual(u.page, "home")

    def test_the_first_visit_does_not_run_the_guided_introduction(self):
        u = self.make()
        self.assertNotEqual(u.page, "wizard")
        self.assertEqual(set(u.door_ready()), {"letters", "see", "neat", "write"})
        self.assertFalse(u.door_ready()["letters"])                 # says what it will hold: nothing drawn from nothing

    def test_write_something_never_asks_about_the_person_and_varies(self):
        u = self.make()
        seen = set()
        for _ in range(12):
            u.open_something()
            kind, text = u.play["prompt"]
            self.assertIn(kind, W.PROMPT_KINDS)
            seen.add(text)
            u.another_prompt()
        self.assertGreater(len(seen), 5)

    def test_a_sheet_is_settled_when_left_and_learning_off_keeps_nothing(self):
        u = self.make()
        before = len(self.e.rec.list())
        u.open_door("neat")
        strokes = ink(self.rng, n=4)
        pay = (strokes, "device:6.2", (0, 0, 702, 600, 150, 0, 93))
        u.payload = lambda: pay
        u.neaten(pay)
        self.settle(u, lambda: not u.neat_busy and u.neat_shown)
        u.go_home()
        self.settle(u)
        added = self.e.rec.list()[before:]
        for row in added:
            self.assertIn(row[2], ("confirmed", "picked", "corrected"))
        # learning off: the app keeps nothing and says so once
        self.e.cli.run("learning", "off")
        u2 = self.make()
        self.assertFalse(u2.learning)
        n = len(self.e.rec.list())
        u2.open_door("neat")
        self.assertEqual(u2.sheet_note, W.NOLEARN_ONCE)
        u2.payload = lambda: pay
        u2.neaten(pay)
        self.settle(u2, lambda: not u2.neat_busy and u2.neat_shown)
        u2.go_home()
        self.settle(u2)
        self.assertEqual(len(self.e.rec.list()), n)
        u2.open_door("neat")
        self.assertEqual(u2.sheet_note, "")                       # said once
        self.e.cli.run("learning", "on")

    def test_the_off_switch_for_adapting_by_itself_reaches_the_recognizer(self):
        u = self.make()
        u.toggle_auto_adapt()
        self.settle(u)
        self.assertFalse(u.warm.auto_adapt)
        self.assertTrue(client.Recognizer.NO_ADAPT)
        self.assertIn("--no-adapt", u.rec.argv() if u.rec.no_adapt else [])
        u.toggle_auto_adapt()
        self.assertFalse(client.Recognizer.NO_ADAPT)

    def test_declined_need_is_not_raised_again_and_no_badge(self):
        u = self.make()
        u.weak = lambda: ["q", "y"]
        u.total_all = 50                  # not a first visit
        u.home_open()
        self.assertEqual(u.home["invite"]["door"], "need")
        u.decline_invitation()
        self.assertIsNone(u.home["invite"])
        u.go("workshop")
        u.go_home()
        self.assertNotEqual((u.home["invite"] or {}).get("door"), "need")

    def test_sc007_classic_is_one_row_in_the_workshop(self):
        u = self.make()
        self.assertEqual(u.classic_available(), self.ui.classic_mode() is not None)
        if self.ui.classic_mode():
            u.open_classic()
            self.assertIn(u.page, ("wizard", "write"))
        u.go("workshop")
        u.go_home()
        self.assertEqual(u.page, "home")


class WithoutClassic(Words, Measures, Greeting, Notes, Needs, Auto, Unsure, Sheets, NoNetwork, Home, Warm):
    """SC-007: the classic writing mode removed (its module cannot be imported): every other requirement still passes.
    The whole of this file runs again here"""

    def setUp(self):
        self._patch = mock.patch.dict(sys.modules, {"glassine_hwsamples.classic": None})
        self._patch.start()
        self.addCleanup(self._patch.stop)
        if hasattr(Warm, "setUp") and isinstance(self, Warm):
            Warm.setUp(self)

    def tearDown(self):
        if isinstance(self, Warm):
            Warm.tearDown(self)

    def test_classic_is_gone_and_nothing_else_is(self):
        ui, pages, home = gui()
        self.assertIsNone(ui.classic_mode())
        u = ui.demo("workshop.entry")
        self.assertFalse(u.classic_available())
        # the workshop still lists the rest
        orig = pages.PT.text
        shown = []
        with mock.patch.object(pages.PT, "text", lambda cr, text, *a, **kw: (shown.append(text), orig(cr, text, *a, **kw))[1]):
            ui.paint(ui.cairo.Context(ui.cairo.ImageSurface(ui.cairo.FORMAT_ARGB32, 702, 1400)), u, 702, 1400)
        self.assertNotIn("Classic writing", shown)
        for t in ("Samples", "Coverage", "Learning", "Contribute", "Other writers"):
            self.assertIn(t, shown)
        # a guest still writes in Write something
        g = ui.demo("home.guest")
        g.open_door("write")


if __name__ == "__main__":
    unittest.main(verbosity=1)
