#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The interface's languages (spec 011 FR-036): English without a translation, the catalogue's
words with one (plurals, dates, a damaged file), placeholders kept, and nothing shown in the test
language that didn't go through the catalogue (that part needs GTK, cairo and glassine_ui).

    python3 tests/test_i18n.py"""

import importlib.machinery
import importlib.util
import os
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from glassine_hwsamples import i18n, warm as W  # noqa: E402


def tool():
    path = str(ROOT / "tools" / "i18n")
    loader = importlib.machinery.SourceFileLoader("i18n_tool", path)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("i18n_tool", loader))
    loader.exec_module(mod)
    return mod


T = tool()
MO = "de/LC_MESSAGES/%s.mo" % T.DOMAIN


class Catalogue(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        head, words, _, plurals = T.read(str(ROOT / "po" / "de.po"))
        T.compile_(os.path.join(self.tmp.name, MO), head, words, plurals)
        self.was = i18n._cat

    def tearDown(self):
        i18n._cat = self.was
        self.tmp.cleanup()

    def use(self, **env):
        i18n._cat = i18n.load(dict(env, GLASSINE_LOCALEDIR=self.tmp.name))

    def test_english_without_a_translation(self):
        for env in ({}, {"LANG": "C"}, {"LANG": "C.UTF-8"}, {"LANG": "en_US.UTF-8"}, {"LANG": "fr_FR.UTF-8"}):
            self.use(**env)
            self.assertEqual(i18n.tr("Not now"), "Not now", env)
            self.assertEqual(i18n.P_(2, "%d sample", "%d samples"), "%d samples", env)
            self.assertEqual(i18n.lower("Name"), "name")
            self.assertEqual(i18n.num("1.5"), "1.5")

    def test_the_environment_in_its_order(self):
        self.use(LANG="de_DE.UTF-8")
        self.assertEqual(i18n.tr("Not now"), "Nicht jetzt")
        self.use(LANG="de_DE.UTF-8", LC_MESSAGES="C")
        self.assertEqual(i18n.tr("Not now"), "Not now")
        self.use(LANG="C", LC_ALL="de_AT.UTF-8")
        self.assertEqual(i18n.tr("Not now"), "Nicht jetzt")

    def test_plurals_context_and_dates(self):
        self.use(LANG="de_DE.UTF-8")
        self.assertEqual([i18n.P_(n, "%d sample", "%d samples") % n for n in (0, 1, 2)],
                         ["0 Proben", "1 Probe", "2 Proben"])
        self.assertEqual(i18n.C_("letters tab", "Capitals"), "Groß")
        self.assertEqual(i18n.num("1.5"), "1,5")
        self.assertEqual(i18n.lower("Name"), "Name")
        day = time.strptime("2026-11-12 14:02", "%Y-%m-%d %H:%M")            # a Thursday
        self.assertEqual(i18n.date(i18n.tr("Today, %H:%M"), day), "Heute, 14:02")
        self.assertEqual(i18n.date(i18n.tr("on %A"), day), "am Donnerstag")
        self.assertEqual(i18n.date(i18n.tr("on %-d %b"), day), "am 12. Nov.")
        self.assertEqual(i18n.date(i18n.C_("day and month", "%-d %B"), day), "12. November")

    def test_a_damaged_catalogue_is_english(self):
        path = os.path.join(self.tmp.name, MO)
        with open(path, "rb") as f:
            whole = f.read()
        for bad in (b"", b"junk" * 20, whole[:40], whole[:len(whole) // 2]):
            with open(path, "wb") as f:
                f.write(bad)
            self.use(LANG="de_DE.UTF-8")
            self.assertEqual(i18n.tr("Not now"), "Not now", bad[:8])

    def test_stored_notes_stay_english_and_are_shown_translated(self):
        self.use(LANG="de_DE.UTF-8")
        for before, after in ((0.3, 0.2), (0.182, 0.121), (0.9, 0.05), (0.2, 0.156)):
            stored = W.NOTE_RECOGNIZER.format(gain=W.gain_phrase(before, after))
            self.assertIn("It now misreads ", stored)
            self.assertTrue(W.shown(stored).startswith("Jetzt liest es "), W.shown(stored))
            self.assertIsNone(re.search(r"\b(one|letter|nearly|ten|twenty)\b", W.shown(stored)), W.shown(stored))
        self.assertEqual(W.shown("a line of a later version"), "a line of a later version")
        self.use()
        self.assertEqual(W.shown(stored), stored)


class Source(unittest.TestCase):
    def test_the_catalogues_are_whole(self):
        found = T.source()
        for po in (ROOT / "po").glob("*.po"):
            _, words, _, plurals = T.read(str(po))
            self.assertEqual(T.problems(found, words, plurals), [], po.name)

    def test_a_changed_placeholder_is_found(self):
        found = {"%s of %d": (None, []), "{a} and {b}": (None, []), "%d one": ("%d many", [])}
        good = {"%s of %d": "%s von %d", "{a} and {b}": "{b} und {a}", "%d one": ["%d ein", "%d viele"]}
        self.assertEqual(T.problems(found, good, {"%d one": "%d many"}), [])
        bad = {"%s of %d": "%d von %s", "{a} and {b}": "{a}", "%d one": ["%s", "viele"]}
        self.assertEqual(len(T.problems(found, bad, {"%d one": "%d many"})), 4)

    def test_a_text_put_together_is_refused(self):
        for src in ('tr(f"a {b}")', 'tr("a %s" % b)', 'tr("a" + b)', 'tr("a {}".format(b))', 'tr("a" if b else "c")',
                    'N_(name)', 'P_(n, one, "many")'):
            with self.assertRaises(ValueError, msg=src):
                T.texts(src, "x.py")
        self.assertEqual(T.texts('tr(name); tr(row[1]); tr("a")', "x.py"), [("a", None, 1)])


class TestLanguage(unittest.TestCase):
    """every text drawn in the marked test language went through the catalogue"""

    # what a screen shows that is not the interface's: names and labels, what people write and wrote
    # (the drawn screens' made-up data and the prompts), licence ids, sizes of type
    NOT_OURS = {"Ag", "Autograph", "CC0", "CC BY 4.0", "DE", "EN", "Deutsch", "English", "ii", "iii", "iv",
                "A little each day.", "Book club guest", "Garden letters", "Guest writer", "Second guest",
                "Second writer", "Straße", "train at ten", "trains at ten"}

    def test_nothing_is_left_untranslated(self):
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from glassine_hwsamples import ui as U
            from glassine_ui import paint as PT
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK, cairo or glassine_ui: %s" % e)
        drawn, real, was = [], PT.text, i18n._cat

        def text(cr, s, *a, **k):
            drawn.append(str(s))
            return real(cr, s, *a, **k)

        with tempfile.TemporaryDirectory() as d:
            sys.argv, argv = ["i18n", "mark", d], sys.argv
            try:
                T.main()
            finally:
                sys.argv = argv
            i18n._cat = i18n.load({"LANG": "zz_ZZ.UTF-8", "GLASSINE_LOCALEDIR": d})
            PT.text = text
            try:
                left = set()
                for screen in dict.fromkeys(U.SCREENS + U.WARM_SCREENS):
                    del drawn[:]
                    ui = U.demo(screen)
                    U.render(["x", "--render", "-", "--screen", screen, "--size", "702x884"])
                    data = repr([ui.__dict__.get(n) for n in ("gen", "spot", "writers", "removing", "done", "sheet",
                                                              "samples", "play", "see_text", "msg")])
                    left |= {s for s in drawn if re.search("[A-Za-z]{2}", s) and "⟦" not in s and s.strip("x")
                             and s not in self.NOT_OURS and s.strip("“”0123456789 ") not in data}
                self.assertEqual(sorted(left), [])
            finally:
                PT.text, i18n._cat = real, was


if __name__ == "__main__":
    unittest.main()
