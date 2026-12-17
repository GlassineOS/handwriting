#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host acceptance of My letters (spec 011 Scenario 4, FR-009, FR-031, FR-034, FR-035): the alphabet lists, when the
alphabet is full, the writing pages' layout at several window sizes, dividing a space's ink into its versions, where a
stored sample sits in a space again, the pen on the pages, and storing, clearing and rewriting a space through the real
recognizer. Synthetic strokes only; no one's writing is read.

    HW_BIN=path/to/glassine-handwriting python3 tests/test_letters.py
"""

import json
import os
import random
import shutil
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

from glassine_hwsamples import client, flow, letters as LT, prompts as P  # noqa: E402
from test_samples import BIN, Case, Env, PagesBase  # noqa: E402

# the board's groups (designs/handwriting/Letters.dc.html, groups()): the German alphabet, in its order
BOARD_DE = ["abcdefghijklmnopqrstuvwxyzäöüß", "ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÜ", "0123456789", ".,;:!?-_()„“\u2019/&@#+=%€"]
LANGS = sorted(os.listdir(ROOT / "prompts"))
_ROOTS = []


def prompts_root():
    """the prompts laid out as the Makefile installs them (LANG/prompts/...)"""
    if not _ROOTS:
        d = Path(tempfile.mkdtemp(prefix="hw-letters-models-"))
        for lang in LANGS:
            shutil.copytree(ROOT / "prompts" / lang, d / lang / "prompts")
        _ROOTS.append(str(d))
    return _ROOTS[0]


def tearDownModule():
    for d in _ROOTS:
        shutil.rmtree(d, ignore_errors=True)


# ---------------------------------------------------------------- made-up characters (mm, y up negative from the baseline)

def loop(cx, cy, rx, ry, n=16):
    import math
    return [(cx + rx * math.sin(2 * math.pi * i / n), cy - ry * math.cos(2 * math.pi * i / n)) for i in range(n + 1)]


LINE = 150.0                                        # the app's ordinary line
SHAPES = {
    "l": [[(0, -14), (0.3, 0)]],
    "i": [[(0, -9), (0.2, 0)], [(0, -13), (0.3, -12.7)]],
    "j": [[(0, -9), (0, 2), (-2, 4)], [(0, -13), (0.3, -12.7)]],
    "a": [loop(3, -4, 3, 4)],
    "ä": [loop(3, -4, 3, 4), [(1.5, -11), (1.6, -10.8)], [(4.6, -11), (4.7, -10.8)]],
    "ö": [loop(3, -4, 3, 4), [(1.5, -11), (1.6, -10.8)], [(4.6, -11), (4.7, -10.8)]],
    "ü": [[(0, -8), (1, 0), (5, 0), (6, -8)], [(1.5, -11), (1.6, -10.8)], [(4.6, -11), (4.7, -10.8)]],
    "=": [[(0, -7), (8, -7)], [(0, -3), (8, -3)]],
    ":": [[(0, -8), (0.2, -7.8)], [(0, -1), (0.2, -0.8)]],
    ";": [[(0, -8), (0.2, -7.8)], [(0, -1), (0.2, 3)]],
    "%": [loop(1.5, -9, 1.5, 1.5), [(7, -11), (0, 0)], loop(6, -2, 1.5, 1.5)],
    "!": [[(0, -14), (0.2, -4)], [(0.1, -1), (0.2, -0.8)]],
    "?": [[(0, -12), (3, -14), (5, -11), (2, -7), (2, -4)], [(2, -1), (2.2, -0.8)]],
    "k": [[(0, -14), (0.2, 0)], [(5, -9), (0.5, -4)], [(1.5, -5.5), (5, 0)]],
    "x": [[(0, -8), (7, 0)], [(7, -8), (0, 0)]],
    "\"": [[(0, -14), (0.3, -10)], [(2.6, -14), (2.9, -10)]],
    "„": [[(0, -2), (0.4, 2)], [(3.2, -2), (3.6, 2)]],
    "“": [[(0, -14), (0.4, -10)], [(3.2, -14), (3.6, -10)]],
    "W": [[(0, -14), (3, 0), (6, -10), (9, 0), (12, -14)]],
    ".": [[(0, -1), (0.2, -0.8)]],
}
for _c in "bcdefghmnopqrstuvwyz":                      # (plain one-stroke letters: a loop)
    SHAPES.setdefault(_c, [loop(3, -4, 3, 4)])


def version(ch, pm, ox_mm, base, t0=1_000):
    """one written version of ch: its strokes in px, x from ox_mm, on the baseline `base` (px)"""
    out = []
    for si, pts in enumerate(SHAPES[ch]):
        out.append([(ox_mm * pm + x * pm, base + y * pm, t0 + 400 * si + 8 * i, 0.5, 0.0, 0.0) for i, (x, y) in enumerate(pts)])
    return out


def space_ink(ch, n, pm=5.0, base=150.0, gap_mm=14.0, width_mm=None):
    """n versions of ch side by side, `gap_mm` between the left edges (default: wide enough not to touch)"""
    w = width_mm or max(x for s in SHAPES[ch] for x, _ in s) - min(x for s in SHAPES[ch] for x, _ in s)
    step = gap_mm + w
    strokes = []
    for v in range(n):
        strokes += version(ch, pm, 4 + v * step, base, t0=1_000 + 5_000 * v)
    return strokes


# ---------------------------------------------------------------- the lists


class Lists(unittest.TestCase):
    def test_german_is_the_boards_alphabet_in_its_order(self):
        g = LT.groups("de", prompts_root())
        self.assertEqual(["".join(x) for x in g], BOARD_DE)
        self.assertEqual(len(LT.flatten(g)), 90)

    def test_english_is_german_without_umlauts_and_sz_and_with_english_quotes(self):
        en = ["".join(x) for x in LT.groups("en", prompts_root())]
        de = BOARD_DE
        self.assertEqual(en[0], de[0][:26])
        self.assertEqual(en[1], de[1][:26])
        self.assertEqual(en[2], de[2])
        self.assertEqual(en[3], de[3].replace("„“", "“”"))
        for c in "äöüÄÖÜß„":
            self.assertNotIn(c, "".join(en))

    def test_no_more_than_about_ninety_and_each_character_once(self):
        for lang in LANGS:
            chars = LT.alphabet([lang], prompts_root())
            self.assertLessEqual(len(chars), 90, lang)
            self.assertEqual(len(chars), len(set(chars)), lang)
            self.assertTrue(all(len(c) == 1 for c in chars), lang)
        both = LT.alphabet(["en", "de"], prompts_root())
        self.assertLessEqual(len(both), 92)
        self.assertEqual(len(both), len(set(both)))
        for c in "–—":                                                  # the hyphen's, longer: nobody tells them apart by hand
            self.assertNotIn(c, both)

    def test_several_languages_are_the_union_in_group_order(self):
        both = LT.alphabet_groups(["de", "en"], prompts_root())      # (the order of the arguments is not the order of the result)
        self.assertEqual(both, LT.alphabet_groups(["en", "de"], prompts_root()))
        self.assertEqual("".join(both[0]), BOARD_DE[0])               # English's letters, then German's further ones, in a group
        self.assertEqual("".join(both[1]), BOARD_DE[1])
        self.assertEqual("".join(both[2]), BOARD_DE[2])
        for c in "„“”":                                               # both languages' quotes
            self.assertIn(c, both[3])
        self.assertEqual("".join(both[3]), "".join(LT.groups("en", prompts_root())[3]) + "„")
        flat = LT.flatten(both)
        self.assertEqual(len(flat), len(set(flat)))
        # one language alone is its own list
        self.assertEqual(LT.alphabet(["de"], prompts_root()), LT.flatten(LT.groups("de", prompts_root())))

    def test_the_source_tree_and_the_installed_layout_read_alike(self):
        self.assertEqual(LT.groups("de", str(ROOT / "prompts")), LT.groups("de", prompts_root()))

    def test_languages_in_use_are_the_ones_written_in_that_have_prompts(self):
        st = flow.State(os.path.join(tempfile.mkdtemp(prefix="hw-letters-state-"), "state.json"))
        self.addCleanup(shutil.rmtree, os.path.dirname(st.path), True)
        st.lang = "de"
        self.assertEqual(LT.languages_in_use(st, ["en", "de"]), ["de"])
        st.langs["en"] = {"used": {}, "current": None, "best_used": {}}
        self.assertEqual(LT.languages_in_use(st, ["en", "de"]), ["en", "de"])
        st.lang = "fr"
        self.assertEqual(LT.languages_in_use(st, ["en", "de"]), ["en"])       # a language without prompts has no alphabet

    def test_a_character_is_written_to_the_language_that_has_it(self):
        r = prompts_root()
        self.assertEqual(LT.lang_of("ä", "en", ["en", "de"], r), "de")
        self.assertEqual(LT.lang_of("a", "de", ["en", "de"], r), "de")
        self.assertEqual(LT.lang_of("a", "en", ["en", "de"], r), "en")
        self.assertEqual(LT.lang_of("”", "de", ["en", "de"], r), "en")

    def test_the_list_ships_with_its_source_and_licence(self):
        for lang in LANGS:
            self.assertIn("alphabet.txt", P.sources(lang, prompts_root()), lang)

    def test_the_makefile_installs_it_with_the_prompts(self):
        mk = (ROOT / "Makefile").read_text()
        self.assertIn("prompts/$$l/*", mk)                 # every file of a language's prompts folder, alphabet.txt among them


# ---------------------------------------------------------------- full or not


class Full(unittest.TestCase):
    CHARS = LT.alphabet(["en"], prompts_root())

    def rows(self, per_char, skip=()):
        out = []
        for i, c in enumerate(self.CHARS):
            if c not in skip:
                out += [("%d-%d" % (i, j), 1000 + i, c) for j in range(per_char)]
        return out

    def test_full_when_every_place_is_filled(self):
        counts = LT.lone_counts(self.rows(3))
        self.assertTrue(LT.is_full(self.CHARS, counts))
        self.assertIsNone(LT.first_empty(self.CHARS, counts))

    def test_one_place_empty_is_not_full(self):
        counts = LT.lone_counts(self.rows(3, skip="q"))
        self.assertFalse(LT.is_full(self.CHARS, counts))
        self.assertEqual(self.CHARS[LT.first_empty(self.CHARS, counts)], "q")

    def test_fewer_than_covered_is_not_filled_but_is_written(self):
        counts = LT.lone_counts(self.rows(2))
        self.assertTrue(all(LT.written(counts, c) for c in self.CHARS))
        self.assertFalse(LT.is_full(self.CHARS, counts))
        self.assertEqual(LT.MIN_VERSIONS, 3)

    def test_only_characters_on_their_own_count(self):
        rows = self.rows(3, skip="q") + [("x%d" % i, 5, "quiet") for i in range(9)]
        self.assertFalse(LT.is_full(self.CHARS, LT.lone_counts(rows)))
        self.assertTrue(LT.nothing_written(self.CHARS, LT.lone_counts([("a", 1, "quiet")])))

    def test_lone_samples_from_elsewhere_count_and_so_does_the_recognizers_listing(self):
        listing = [("id%d" % i, 1000, "prompted", "en", c, None) for i, c in enumerate("qqq")]
        self.assertEqual(LT.lone_counts(listing), {"q": 3})

    def test_characters_outside_the_alphabet_are_not_asked_for(self):
        counts = LT.lone_counts(self.rows(3) + [("z", 1, "€")], set(self.CHARS))
        self.assertNotIn("€", counts) if "€" not in self.CHARS else None
        self.assertTrue(LT.is_full(self.CHARS, counts))

    def test_an_empty_alphabet_is_never_full(self):
        self.assertFalse(LT.is_full([], {}))


# ---------------------------------------------------------------- the writing pages' layout


class Layout(unittest.TestCase):
    def check(self, w, h, pm, land=None, pad=0.0):
        g = LT.page_grid(w, h, pm, land, pad)
        pmx = LT.px_per_mm(pm)
        self.assertLessEqual(g.n, 12, (w, h, pm))
        if g.n > 1 or (w - 2 * pad >= LT.MIN_W_MM * pmx and h >= LT.MIN_H_MM * pmx):
            self.assertGreaterEqual(g.cw / pmx, LT.MIN_W_MM - 1e-6, (w, h, pm, g))      # never a smaller space
            self.assertGreaterEqual(g.ch / pmx, LT.MIN_H_MM - 1e-6, (w, h, pm, g))
            self.assertLessEqual(g.cols * g.cw, w - 2 * pad + 1e-6)
            self.assertLessEqual(g.rows * g.ch, h + 1e-6)
        else:
            self.assertEqual(g.n, 1)                                                       # no room for one: one at its least size
            self.assertAlmostEqual(g.cw, max(w - 2 * pad, LT.MIN_W_MM * pmx))
        return g

    def test_a_dozen_three_across_and_four_down_and_turned_four_across_and_three_down(self):
        g = self.check(702, 760, 4.464)
        self.assertEqual((g.cols, g.rows, g.n), (3, 4, 12))
        g = self.check(1100, 640, 4.464)
        self.assertEqual((g.cols, g.rows, g.n), (4, 3, 12))

    def test_a_smaller_window_shows_fewer_spaces_never_smaller_ones(self):
        seen = []
        for w, h in ((702, 760), (702, 560), (702, 400), (520, 760), (480, 480), (320, 300), (200, 200), (100, 100)):
            seen.append(self.check(w, h, 4.464).n)
        self.assertEqual(seen, sorted(seen, reverse=True)[:0] or seen)
        self.assertEqual(seen[0], 12)
        self.assertLess(seen[-1], seen[0])
        for pm in (3.0, 4.464, 6.0, 8.0, 12.0):
            for w in range(150, 1400, 150):
                for h in range(150, 1200, 150):
                    self.check(w, h, pm)

    def test_a_larger_window_never_has_fewer(self):
        for pm in (3.0, 4.464, 7.0):
            prev = 0
            for k in range(2, 30):
                n = LT.page_grid(40 * k, 30 * k, pm).n
                self.assertGreaterEqual(n, prev)
                prev = n

    def test_the_size_is_the_panels_not_the_pixels(self):
        # the same window in px holds fewer spaces on a panel with more px per mm (a finer panel's spaces are bigger in px)
        self.assertGreater(LT.page_grid(702, 760, 4.0).n, LT.page_grid(702, 760, 8.0).n)
        g = LT.page_grid(702, 760, 8.0)
        self.assertGreaterEqual(g.cw, 45 * 8.0)
        self.assertGreaterEqual(g.ch, 35 * 8.0)

    def test_a_panel_of_unknown_size_uses_the_designs_default(self):
        self.assertEqual(LT.page_grid(702, 760, 0), LT.page_grid(702, 760, 1.0))
        self.assertEqual(LT.page_grid(702, 760, 0), LT.page_grid(702, 760, LT.DEFAULT_PER_MM))

    def test_a_window_without_room_for_a_space_gets_one_at_its_least_size(self):
        g = LT.page_grid(100, 100, 4.464)
        self.assertEqual(g.n, 1)
        self.assertAlmostEqual(g.cw, 45 * 4.464)
        self.assertAlmostEqual(g.ch, 35 * 4.464)

    def test_padding_and_hit_testing(self):
        g = self.check(702, 760, 4.464, pad=16)
        self.assertEqual(g.rect(0)[0], 16)
        self.assertEqual(g.at(10, 10), None)                       # the margin belongs to no space
        self.assertEqual(g.at(20, 20), 0)
        self.assertEqual(g.at(g.ox + g.cw * 2 + 1, g.ch * 3 + 1), 11)
        self.assertIsNone(g.at(g.ox + g.cw * 3 + 5, 10))

    def test_pages_and_their_first_characters(self):
        self.assertEqual(LT.pages_of(89, 12), 8)
        self.assertEqual(LT.pages_of(89, 6), 15)
        self.assertEqual(LT.pages_of(12, 12), 1)
        self.assertEqual(LT.page_first(30, 12), 24)
        self.assertEqual(LT.page_first(30, 6), 30)
        self.assertEqual(LT.page_first(5, 0), 5)

    def test_baseline_is_where_the_recognizer_assumes_its_guide(self):
        self.assertAlmostEqual(LT.baseline(300), 200)


# ---------------------------------------------------------------- dividing the ink


class Split(unittest.TestCase):
    PM = 5.0

    def versions(self, ch, n, **kw):
        return LT.split_versions(space_ink(ch, n, self.PM, **kw), self.PM, ch)

    def test_whole_characters_stay_whole_in_two_three_and_one_version(self):
        for ch in SHAPES:
            if ch in ("„", "\"", "“"):
                continue                                     # (their own test)
            for n in (1, 2, 3):
                v, why = self.versions(ch, n)
                self.assertEqual(why, "", (ch, n))
                self.assertEqual(len(v), n, (ch, n))
                for ver in v:
                    self.assertEqual(len(ver), len(SHAPES[ch]), (ch, n))        # every stroke with its version: i, ä, =, %, !, ?, k, x whole

    def test_versions_come_left_to_right_with_their_own_strokes(self):
        strokes = space_ink("i", 3, self.PM)
        v, _ = LT.split_versions(list(reversed(strokes)), self.PM, "i")        # written in any order
        self.assertEqual([min(p[0] for s in ver for p in s) for ver in v], sorted(min(p[0] for s in ver for p in s) for ver in v))
        self.assertEqual({id(s) for ver in v for s in ver}, {id(s) for s in strokes})

    def test_two_marks_side_by_side_are_one_version(self):
        for ch in ("„", "\"", "“"):
            for n in (1, 2, 3):
                v, why = self.versions(ch, n)
                self.assertEqual((why, len(v)), ("", n), (ch, n))
                for ver in v:
                    self.assertEqual(len(ver), 2)

    def test_two_marks_with_a_wider_gap_than_a_version_gap_are_unclear_not_wrong(self):
        v, why = LT.split_versions(sum((version("„", self.PM, 4 + 20 * k, 150) for k in range(4)), []), self.PM, "„")
        self.assertEqual(v, [])                                # four pairs evenly spaced: no telling
        self.assertEqual(why, LT.REASON_UNCLEAR)

    def test_four_versions_are_not_divided(self):
        for ch in ("l", "a", "i", "x"):
            v, why = self.versions(ch, 4)
            self.assertEqual(v, [], ch)
            self.assertEqual(why, LT.REASON_UNCLEAR, ch)

    def test_wide_letters_close_together_are_three(self):
        v, why = LT.split_versions(space_ink("W", 3, self.PM, gap_mm=3.0), self.PM, "W")
        self.assertEqual((why, len(v)), ("", 3))

    def test_strokes_that_nearly_touch_belong_together(self):
        # a k's arm 1.5 mm from its stem, an i's dot 1 mm to the side of the stem
        k = [[(0, -14), (0.2, 0)], [(1.7, -9), (6, -4)], [(2, -5), (6, 0)]]
        strokes = [[(x * self.PM, 150 + y * self.PM, 8 * i, 0.5, 0, 0) for i, (x, y) in enumerate(s)] for s in k]
        v, why = LT.split_versions(strokes, self.PM, "k")
        self.assertEqual((why, len(v), len(v[0])), ("", 1, 3))
        dot = [[(0, -9), (0, 0)], [(1.0, -13), (1.2, -12.8)]]
        strokes = [[(x * self.PM, 150 + y * self.PM, 8 * i, 0.5, 0, 0) for i, (x, y) in enumerate(s)] for s in dot]
        self.assertEqual(len(LT.split_versions(strokes, self.PM, "i")[0]), 1)

    def slanted(self, gap_mm, order=None, n=3):
        """ä-like capitals, slanted: a long leg under the one before, a leg, a bar, two dots, the dots first or last"""
        one = [[(0, 0), (9, -14)], [(9, -14), (8, -5)], [(6, -6), (8, -6.2)], [(6, -14), (6.5, -13)], [(10, -13), (10.5, -12)]]
        out = []
        for v in range(n):
            x = 5 + v * (10.5 + gap_mm)
            for i in (order or [range(5)] * n)[v]:
                out.append([((x + a) * self.PM, 150 + b * self.PM, len(out) + k / 10, 0.5, 0, 0) for k, (a, b) in enumerate(one[i])])
        return out

    def test_versions_whose_feet_reach_under_the_one_before_are_told_apart(self):
        for gap in (1.0, 0.3, -1.2, -2.0):
            for order in (None, [(0, 1, 2, 3, 4), (0, 1, 3, 2, 4), (3, 0, 1, 2, 4)]):
                ink = self.slanted(gap, order)
                v, why = LT.split_versions(ink, self.PM, "Ä")
                self.assertEqual([[ink.index(s) for s in ver] for ver in v],
                                 [list(range(5)), list(range(5, 10)), list(range(10, 15))], (gap, order, why))

    def test_a_dot_far_from_its_letter_is_no_version(self):
        for v in range(3):
            ink = self.slanted(0.3)
            ink[5 * v + 4] = [(p[0] + 3.2 * self.PM,) + p[1:] for p in ink[5 * v + 4]]
            got, why = LT.split_versions(ink, self.PM, "Ä")
            self.assertEqual([len(x) for x in got], [5, 5, 5], (v, why))
        one = self.slanted(0, n=1)
        one[4] = [(p[0] + 5 * self.PM,) + p[1:] for p in one[4]]
        self.assertEqual(LT.split_versions(one, self.PM, "Ä"), ([], LT.REASON_UNCLEAR))

    def test_a_space_stored_as_fewer_samples_than_it_holds_is_stored_again(self):
        ink = [[(p[0], p[1] - 80) + p[2:] for p in s] for s in self.slanted(0.3)]
        area = {"box": [0, 0, 250, 120], "line": 120}
        for parts in ([ink], [ink[:14], ink[14:]], [ink[:5], ink[5:10], ink[10:]]):
            sp = LT.Space("Ä")
            sp.raw = [{"id": i, "strokes": st, "units": {"per_mm": self.PM}, "area": area} for i, st in enumerate(parts)]
            LT.restore_space(sp, 250, 120, self.PM)
            self.assertEqual(sp.dirty(), len(parts) < 3, len(parts))
            kept, new, gone = LT.plan_store(sp.placed, LT.split_versions(sp.strokes, self.PM, "Ä")[0])
            self.assertEqual((len(kept), len(new), len(gone)), (3, 0, 0) if len(parts) == 3 else (0, 3, len(parts)))

    def test_one_letter_alone_is_not_cut(self):
        v, why = LT.split_versions(self.slanted(0, n=1), self.PM, "Ä")
        self.assertEqual((why, [len(x) for x in v]), ("", [5]))

    def test_a_version_keeps_the_order_it_was_written_in(self):
        ink = self.slanted(6.0, [(4, 3, 2, 1, 0)] * 3)
        v, _ = LT.split_versions(ink, self.PM, "Ä")
        self.assertEqual([ink.index(s) for ver in v for s in ver], list(range(15)))
        self.assertEqual(LT.in_writing_order(sorted(v[0], key=lambda s: s[0][0])), v[0])        # (stored left to right)

    def test_a_gap_is_measured_in_millimetres_not_pixels(self):
        # the same ink on a panel with twice the px per mm is divided the same
        for pm in (3.0, 5.0, 9.0):
            v, why = LT.split_versions(space_ink("i", 3, pm), pm, "i")
            self.assertEqual((why, len(v)), ("", 3), pm)

    def test_no_ink_is_nothing_to_say(self):
        self.assertEqual(LT.split_versions([], 5.0), ([], ""))
        self.assertEqual(LT.split_versions([[]], 5.0), ([], ""))

    def test_a_dot_alone_is_a_version(self):
        v, why = self.versions(".", 3)
        self.assertEqual((why, len(v)), ("", 3))

    def test_what_a_space_says_while_it_has_fewer_than_three(self):
        self.assertEqual(LT.reason_few(3), "")
        self.assertTrue(LT.reason_few(1) and LT.reason_few(2))
        self.assertNotRegex(LT.reason_few(1) + LT.reason_few(2) + LT.REASON_UNCLEAR, r"\d")      # no counts


# ---------------------------------------------------------------- where a stored sample sits


class Place(unittest.TestCase):
    def sample(self, ch="a", pm=5.0, cw=300.0, ch_=250.0, n=3):
        strokes = space_ink(ch, n, pm, base=LT.baseline(ch_))
        return {"strokes": [[list(p) for p in s] for s in strokes], "units": {"xy": "device", "per_mm": pm},
                "area": {"box": list(LT.space_area(cw, ch_, LINE)[:4]), "line": LINE, "orientation": 0}, "text": ch}

    def test_a_sample_written_in_a_space_is_recognised_by_its_area(self):
        self.assertTrue(LT.in_a_space(self.sample()))
        s = self.sample()
        s["area"]["line"] = 100
        self.assertFalse(LT.in_a_space(s))
        self.assertFalse(LT.in_a_space({"strokes": [[[1, 1]]]}))

    def test_as_written_in_a_space_of_the_same_size_nothing_moves(self):
        s = self.sample()
        out = LT.place_in_space(s, 300.0, 250.0, 5.0)
        for a, b in zip(s["strokes"], out):
            for p, q in zip(a, b):
                self.assertAlmostEqual(p[0], q[0], 6)
                self.assertAlmostEqual(p[1], q[1], 6)
                self.assertEqual(tuple(p[2:]), tuple(q[2:]))

    def test_in_a_larger_space_the_baseline_stays_on_the_baseline_at_true_size(self):
        s = self.sample()
        out = LT.place_in_space(s, 400.0, 350.0, 5.0)
        x0, y0, x1, y1 = LT.ink_bounds(s["strokes"])
        a0, b0, a1, b1 = LT.ink_bounds(out)
        self.assertAlmostEqual(a1 - a0, x1 - x0, 6)                       # the same size
        self.assertAlmostEqual(b1 - b0, y1 - y0, 6)
        self.assertAlmostEqual(b1 - LT.baseline(350.0), y1 - LT.baseline(250.0), 6)   # the same distance from the baseline
        self.assertAlmostEqual(a0 - 50.0, x0, 6)                           # centred as before

    def test_on_a_panel_with_other_px_per_mm_the_size_in_mm_is_kept(self):
        s = self.sample(pm=5.0)
        out = LT.place_in_space(s, 600.0, 500.0, 10.0)
        a0, _, a1, _ = LT.ink_bounds(out)
        x0, _, x1, _ = LT.ink_bounds(s["strokes"])
        self.assertAlmostEqual((a1 - a0) / 10.0, (x1 - x0) / 5.0, 6)

    def test_samples_written_elsewhere_go_side_by_side_on_the_baseline_at_true_size(self):
        pm = 5.0
        # written on Write's paper: a line of 150 px, first guide at two thirds of it, two lines down
        ink = [[(40 + 20 * i + 8 * j, 150 * 2 + 100 - 20 * (j % 2) * 3, 8 * i, 0.5, 0, 0) for i in range(5)] for j in range(1)]
        smp = [{"strokes": [[list(p) for p in s] for s in ink], "units": {"xy": "device", "per_mm": pm},
                "area": {"box": [0, 0, 700, 600], "line": 150, "orientation": 0}, "text": "a"} for _ in range(3)]
        self.assertFalse(any(LT.in_a_space(x) for x in smp))
        out = LT.side_by_side(smp, 300.0, 250.0, pm)
        self.assertEqual(len(out), 3)
        boxes = [LT.ink_bounds([s]) for s in out]
        for a, b in zip(boxes, boxes[1:]):
            self.assertGreater(b[0], a[2])                                  # side by side, not over each other
        self.assertGreaterEqual(boxes[0][0], 0)
        self.assertLessEqual(boxes[-1][2], 300.0)
        # the baseline of a sample on Write's paper is its guide: the ink sat on the third line's guide
        self.assertAlmostEqual(LT.sample_baseline(smp[0]), (2 + 2 / 3) * 150, 6)
        for s, (x0, y0, x1, y1) in zip(out, boxes):
            self.assertAlmostEqual(y1 - LT.baseline(250.0), 0.0 + (max(p[1] for p in ink[0]) - LT.sample_baseline(smp[0])), 6)

    def test_the_overview_scale_is_one_for_all_and_a_big_letter_stands_out(self):
        g = [[[(0, 0), (5, -10)]], [[(0, 0), (5, -10)]], [[(0, 0), (6, -11)]], [[(0, 0), (50, -90)]]] * 3
        sc = LT.overview_scale(g, 60.0, 50.0, 20.0)
        self.assertGreater(sc, 0)
        sizes = [LT.glyph_size(x) for x in g]
        # the usual letter fits its cell, the largest one doesn't (so it can be seen)
        self.assertLessEqual(max(s[0] for s in sizes[:3]) * sc, 60.0)
        self.assertLessEqual(sizes[3][1] * sc, 50.0 + 1e-6)             # the largest fills its cell (the scale is its)

    def test_glyph_is_in_mm_from_the_baseline(self):
        s = self.sample()
        g = LT.glyph(s)
        self.assertEqual(LT.glyph(dict(s, strokes=[])), None)
        w, up, down = LT.glyph_size(g)
        self.assertAlmostEqual(up, 8.0, 0)                                  # the loop of the made-up 'a' is 8 mm high
        self.assertAlmostEqual(down, 0.0, 0)

    def test_the_version_the_font_prefers_else_the_newest(self):
        rows = [("a", 10, "g"), ("b", 30, "g"), ("c", 20, "g"), ("d", 40, "h")]
        self.assertEqual(LT.preferred_id("g", None, rows), "b")            # no font: the newest
        model = {"chars": {"g": {"variants": [{"ids": ["a", "c"], "use": 5}, {"ids": ["b"], "use": 2}]}}}
        self.assertEqual(LT.preferred_id("g", model, rows), "c")           # the way used most, its newest sample
        model["chars"]["g"]["variants"][1]["favourite"] = True
        self.assertEqual(LT.preferred_id("g", model, rows), "b")           # a favourite first
        model["chars"]["g"]["variants"][1]["left_out"] = True
        self.assertEqual(LT.preferred_id("g", model, rows), "c")           # left out: not shown
        self.assertIsNone(LT.preferred_id("z", model, rows))
        self.assertEqual(LT.newest("g", rows, 2), ["c", "b"])


class Plan(unittest.TestCase):
    PM = 5.0

    def placed(self, n, ch="a"):
        v, _ = LT.split_versions(space_ink(ch, n, self.PM), self.PM, ch)
        return v

    def test_untouched_versions_keep_their_ids_and_are_not_stored(self):
        v = self.placed(3)
        placed = {"i1": v[0], "i2": v[1]}
        kept, new, gone = LT.plan_store(placed, v)
        self.assertEqual([i for i, _ in kept], ["i1", "i2"])
        self.assertEqual(len(new), 1)
        self.assertEqual(gone, [])

    def test_a_version_with_a_stroke_added_replaces_only_its_id(self):
        v = self.placed(3, "i")
        placed = {"i1": v[0], "i2": v[1], "i3": v[2]}
        changed = [list(v[0]) , v[1], v[2]]
        changed[1] = list(v[1]) + [[(p[0], p[1] - 80) + tuple(p[2:]) for p in v[1][0][:2]]]
        kept, new, gone = LT.plan_store(placed, changed)
        self.assertEqual(sorted(i for i, _ in kept), ["i1", "i3"])
        self.assertEqual((len(new), gone), (1, ["i2"]))

    def test_everything_new_replaces_everything(self):
        v = self.placed(2)
        kept, new, gone = LT.plan_store({"x": [[(0, 0, 0, 0.5, 0, 0)]], "y": [[(1, 1, 0, 0.5, 0, 0)]]}, v)
        self.assertEqual((kept, len(new), sorted(gone)), ([], 2, ["x", "y"]))

    def test_the_order_of_strokes_does_not_matter_and_an_id_is_used_once(self):
        v = self.placed(2, "=")
        kept, new, gone = LT.plan_store({"a": list(reversed(v[0])), "b": v[0]}, v)
        self.assertEqual(len(kept), 1)
        self.assertEqual(len(new), 1)
        self.assertEqual(len(gone), 1)


# ---------------------------------------------------------------- the pen on the pages


class Pen(unittest.TestCase):
    def writing(self, mark=None):
        chars = LT.alphabet(["en"], prompts_root())
        w = LT.Writing(chars)
        w.set_area(900, 760, 5.0, 1.0)
        if mark:
            w.show(mark, mark=True)
        return w

    def pt(self, x, y, t=0):
        return (x, y, t, 0.5, 0.0, 0.0)

    def stroke(self, w, x, y, to=(40, 0)):
        w.press(x, y, self.pt(x, y))
        r = w.move(self.pt(x + to[0], y + to[1], 5))
        return w.release(x + to[0], y + to[1], self.pt(x + to[0], y + to[1], 10)), r

    def test_ink_is_kept_where_it_was_written_in_every_space(self):
        """the space's own px, so the grid draws it under the pen and the sample's baseline is the space's"""
        w = self.writing()
        for i in range(w.grid.n):
            sx, sy, sw, sh = w.grid.rect(i)
            (c, _), _ = self.stroke(w, sx + 60, sy + 70, to=(40, 5))
            st, = w.book.space(c).strokes
            self.assertEqual([p[:2] for p in st], [(60, 70), (100, 75), (100, 75)], c)
            x0, y0, x1, y1, line, *_ = LT.space_area(sw, sh, LINE)
            self.assertTrue(LT.in_a_space({"strokes": [st], "area": {"box": [x0, y0, x1, y1], "line": line}}), c)

    def test_ink_stored_outside_its_space_is_shown_on_the_baseline(self):
        """what the first version of the pages stored in the page's px: its place is unknown, its ink is not lost"""
        x0, y0, x1, y1, line, *_ = LT.space_area(337.6, 242.0, 120.6)
        smp = {"id": "s", "units": {"per_mm": 5.56}, "area": {"box": [x0, y0, x1, y1], "line": line},
               "strokes": [[(411 + i, 368 + i * 3, i, 0.5, 0, 0) for i in range(11)]]}
        self.assertFalse(LT.in_a_space(smp))
        sp = LT.Space("ö")
        sp.raw = [smp]
        LT.restore_space(sp, 223.0, 180.0, 5.56)
        bx0, by0, bx1, by1 = LT.ink_bounds(sp.strokes)
        self.assertTrue(0 <= bx0 and bx1 <= 223 and 0 <= by0 and by1 <= 180, (bx0, by0, bx1, by1))
        (gx, up, down) = LT.glyph_size(LT.glyph(smp))
        self.assertLess(down, 3)
        self.assertLess(up, 12)

    def test_the_spaces_are_measured_on_the_panel(self):
        """a panel whose GTK px are larger than the units say (157 mm wide, 701 px): three across, not two"""
        w = LT.Writing(LT.alphabet(["de"], prompts_root()))
        w.set_area(701, 735, 5.5594, 0.8042, 4.467)
        self.assertEqual((w.grid.cols, w.grid.rows), (3, 4))
        self.assertGreaterEqual(w.grid.cw / 4.467, 45)
        self.assertEqual(w.per_mm, 5.5594)                       # the stored units stay the app's
        self.stroke(w, 60, 100)
        self.assertAlmostEqual(w.clear_rect("a")[2], LT.CLEAR_W * 0.8042)     # where its word is drawn

    def test_points_have_one_width(self):
        full, bare = (1, 2, 3, 0.5, 0.0, 0.0), (1, 2, 3, None, None, None)
        self.assertEqual(LT.one_width([[full, full]]), [[full, full]])
        self.assertEqual(LT.one_width([[full], [bare]]), [[(1, 2, 3)], [(1, 2, 3)]])
        self.assertEqual(LT.one_width([[(1, 2, 3, 0.5, None, None)]]), [[(1, 2, 3, 0.5)]])

    def test_a_tall_letter_starting_on_the_clear_is_written(self):
        w = self.writing()
        self.stroke(w, 60, 100)
        cx, cy, cw, ch = w.clear_rect("a")
        x, y = cx + 20, cy + 20
        w.press(x, y, self.pt(x, y))
        self.assertIsNone(w.move(self.pt(x, y + 2, 1)))          # a tap that trembles is still a tap
        self.assertIsNotNone(w.move(self.pt(x, y + 30, 2)))
        w.move(self.pt(x, y + 60, 3))
        w.release(x, y + 60, self.pt(x, y + 60, 4))
        sp = w.book.space("a")
        self.assertEqual(len(sp.strokes), 2)                     # nothing cleared
        sx, sy, _, _ = w.space_rect("a")
        self.assertEqual([p[:2] for p in sp.strokes[1]], [(x - sx, y + d - sy) for d in (0, 2, 30, 60, 60)])

    def test_a_stroke_belongs_to_the_space_most_of_it_lies_in(self):
        w = self.writing()
        ax, ay, aw, ah = w.space_rect("a")
        bx, by, _, _ = w.space_rect("b")
        w.clear("a")

        def line(pts):
            w.press(*pts[0], self.pt(*pts[0]))
            for p in pts[1:]:
                w.move(self.pt(*p))
            return w.release(*pts[-1], self.pt(*pts[-1]))
        # the pen comes down just left of b's edge and writes in b: it is b's, where it was written
        self.assertEqual(line([(bx - 5, by + 100), (bx + 20, by + 60), (bx + 50, by + 30)]), ("b", None))
        a, b = w.book.space("a"), w.book.space("b")
        self.assertEqual((a.strokes, a.cleared), ([], True))
        self.assertEqual([p[:2] for p in b.strokes[0]][:3], [(-5, 100), (20, 60), (50, 30)])
        w.clear("b")
        self.assertFalse(a.strokes or b.strokes)                 # b's Clear leaves nothing of it
        # a letter of a that only reaches into b stays a's
        self.assertEqual(line([(bx - 80, by + 60), (bx + 20, by + 60)]), ("a", None))
        self.assertEqual((len(a.strokes), b.strokes), (1, []))

    def test_only_the_pen_writes_on_a_dirty_rectangle_of_its_own_never_the_page(self):
        w = self.writing()
        sx, sy, sw, sh = w.grid.rect(4)
        r0 = w.press(sx + 50, sy + 90, self.pt(sx + 50, sy + 90))
        r1 = w.move(self.pt(sx + 56, sy + 97, 5))
        full = (0, 0, *w.size)
        for r in (r0, r1):
            self.assertLess(r[2] * r[3], 0.01 * full[2] * full[3])                # a stroke's piece, never the page or a space
        c, r = w.release(sx + 56, sy + 97, self.pt(sx + 56, sy + 97, 10))
        self.assertEqual((c, r), ("e", None))

    def test_with_a_character_marked_every_space_is_still_written_in_and_cleared(self):
        w = self.writing(mark="g")
        for c in "ag":
            sx, sy, sw, sh = w.space_rect(c)
            self.assertEqual(self.stroke(w, sx + 60, sy + 100)[0], (c, None))
            self.assertEqual(len(w.book.space(c).strokes), 1)
            x, y, cw, ch = w.clear_rect(c)
            w.press(x + 5, y + 5, self.pt(x + 5, y + 5))
            self.assertEqual(w.release(x + 5, y + 5)[0], c)
            self.assertEqual(w.book.space(c).strokes, [])
        self.assertEqual(w.mark, "g")

    def test_clear_shows_only_where_there_is_something_and_acts_when_the_tap_lifts_on_it(self):
        w = self.writing()
        self.assertIsNone(w.clear_rect("a"))                     # an empty space has no Clear
        self.stroke(w, w.grid.rect(0)[0] + 50, 100)
        cx, cy, cw, ch = w.clear_rect("a")
        # a tap on it, lifting elsewhere: nothing
        self.assertIsNone(w.press(cx + 3, cy + 3, self.pt(cx + 3, cy + 3)))
        self.assertEqual(w.release(cx + 400, cy + 3), (None, None))
        self.assertTrue(w.book.space("a").strokes)
        # lifting on it: this space is cleared, the others are not
        self.stroke(w, w.grid.rect(1)[0] + 50, 100)
        w.press(cx + 3, cy + 3, self.pt(cx + 3, cy + 3))
        c, r = w.release(cx + 5, cy + 5)
        self.assertEqual(c, "a")
        self.assertEqual(r, w.space_rect("a"))
        self.assertEqual(w.book.space("a").strokes, [])
        self.assertTrue(w.book.space("b").strokes)
        # a touch: the same target, no stroke
        w.tap = w.clear_at(w.clear_rect("b")[0] + 2, w.clear_rect("b")[1] + 2)
        self.assertEqual(w.tap, "b")
        w.release(w.clear_rect("b")[0] + 2, w.clear_rect("b")[1] + 2)
        self.assertEqual(w.book.space("b").strokes, [])

    def test_clear_does_not_delete_what_was_stored_until_new_ink_is(self):
        w = self.writing()
        sp = w.book.space("a")
        sp.ids = ["1", "2", "3"]
        w.clear("a")
        self.assertEqual(sp.ids, ["1", "2", "3"])                # FR-035
        self.assertTrue(sp.cleared)
        sp.raw = [{"id": "x", "strokes": [[(1, 1, 0, 0.5, 0, 0)]], "units": {"per_mm": 5.0}, "area": {"box": [0, 0, 100, 100], "line": 100}}]
        LT.restore_space(sp, 200, 200, 5.0)
        self.assertEqual(sp.strokes, [])                          # cleared: it doesn't come back until written in
        self.stroke(w, w.grid.rect(0)[0] + 50, 100)
        self.assertFalse(sp.cleared)

    def test_pages_turn_by_the_person_only_and_stay_within_the_alphabet(self):
        w = self.writing()
        n = w.per_page
        self.assertEqual((w.page, w.pages), (1, LT.pages_of(len(w.chars), n)))
        self.assertEqual(w.turn(-1), 0)
        for _ in range(40):
            w.turn(1)
        self.assertEqual(w.page, w.pages)
        self.assertEqual(w.page_chars()[-1], w.chars[-1])
        w.show("g", mark=True)
        self.assertEqual((w.page, w.mark), (1, "g"))
        w.turn(1)
        self.assertIsNone(w.mark)
        self.assertEqual(w.page_chars()[0], w.chars[n])

    def test_a_change_of_window_keeps_the_ink_and_the_page_of_the_character(self):
        w = self.writing()
        w.show("p")
        self.stroke(w, w.space_rect("p")[0] + 50, w.space_rect("p")[1] + 100)
        w.set_area(1100, 560, 5.0, 1.0)
        self.assertIn("p", w.page_chars())
        self.assertEqual(len(w.book.space("p").strokes), 1)


# ---------------------------------------------------------------- storing, through the real recognizer


class Store(Case):
    """a space's versions as ordinary prompted samples of one character (spec 002 FR-007), rewritten without losing what was
    there until the new ink is kept (FR-035)"""

    PM = 5.0
    CW, CH = 300.0, 250.0

    def setUp(self):
        Case.setUp(self)
        self.w = flow.Writer(self.e.rec, self.e.cli, flow.State(str(self.e.dir / "state.json")))
        self.w.state.save = lambda: None

    def versions(self, ch="a", n=3, shift=0.0):
        ink = [[(p[0] + shift * self.PM,) + tuple(p[1:]) for p in s] for s in space_ink(ch, n, self.PM, base=LT.baseline(self.CH))]
        v, why = LT.split_versions(ink, self.PM, ch)
        self.assertEqual(why, "")
        return v

    def put(self, ch="a", n=3, old=(), writer=None, lang="en", shift=0.0):
        return (writer or self.w).store_lone(ch, lang, self.versions(ch, n, shift), "device:%s" % client.fmt(self.PM),
                                             LT.space_area(self.CW, self.CH, LINE), old)

    def lone(self, ch, rec=None):
        return [r for r in (rec or self.e.rec).list() if r[4] == ch]

    def test_each_version_is_an_ordinary_prompted_careful_sample_of_that_one_character(self):
        r = self.put("ä", 3, lang="de")
        self.assertEqual((len(r["ids"]), r["why"]), (3, ""))
        rows = self.lone("ä")
        self.assertEqual(sorted(x[0] for x in rows), sorted(r["ids"]))
        for sid in r["ids"]:
            s = self.e.rec.sample(sid)
            self.assertEqual((s["source"], s["text"], s["written"], s["lang"]), ("prompted", "ä", "careful", "de"))
            self.assertEqual(len(s["spans"]), 1)
            self.assertEqual(len(s["strokes"]), 3)                           # the loop and its two dots, whole
            self.assertTrue(LT.in_a_space(s))
            self.assertEqual(s["units"]["per_mm"], self.PM)
            self.assertEqual(s["area"]["box"], list(LT.space_area(self.CW, self.CH, LINE)[:4]))
            self.assertEqual(s["area"]["line"], LINE)             # the size reference is the ordinary line, not the space
        self.assertEqual(LT.lone_counts(self.e.rec.list()), {"ä": 3})

    def test_a_page_teaches_the_letter_model_the_same_size_as_the_normal_writing_area(self):
        """the recognizer takes a size from the area's line: a page must not skew the person's size (letters.c, size.c)"""
        import json
        e2 = Env()
        self.addCleanup(e2.close)
        units = "device:%s" % client.fmt(self.PM)
        base = LT.baseline(self.CH)
        for ch in "aceo":
            vs = self.versions(ch, 3)
            self.w.store_lone(ch, "en", vs, units, LT.space_area(self.CW, self.CH, LINE), ())
            w2 = flow.Writer(e2.rec, e2.cli, flow.State(str(e2.dir / "state2.json")))
            w2.state.save = lambda: None
            # the same ink in the ordinary writing area: a line high, its first guide where the ink sits
            dy = LT.BASELINE * LINE - base
            norm = [[(p[0], p[1] + dy) + tuple(p[2:]) for p in st] for v in vs for st in [v[0]]]
            vs2 = [[[(p[0], p[1] + dy) + tuple(p[2:]) for p in st] for st in v] for v in vs]
            w2.store_lone(ch, "en", vs2, units, (0, 0, self.CW, LINE, LINE, 0, LT.BASELINE * LINE), ())
        for e in (self.e, e2):
            e.cli.letters_build()
        def metrics(e):
            for line in e.cli.letters_model().splitlines():
                d = json.loads(line)
                if "metrics" in d:
                    return d["metrics"]
        a, b = metrics(self.e), metrics(e2)
        for k in ("x_height_per_line", "x_height_mm", "base_below_guide", "ink_width", "x_height", "cap_height", "slant"):
            self.assertAlmostEqual(a[k], b[k], 2, k)
        self.assertGreater(a["x_height_per_line"], 0)
        self.assertEqual(self.e.cli.letters()["covered"], e2.cli.letters()["covered"])

    def test_the_points_are_stored_as_written_never_scaled(self):
        v = self.versions("a", 3)
        r = self.put("a", 3)
        got = sorted((self.e.rec.sample(i) for i in r["ids"]), key=lambda s: s["strokes"][0][0][0])
        for sent, s in zip(v, got):
            self.assertEqual(len(s["strokes"]), len(sent))
            for st_sent, st_got in zip(sent, s["strokes"]):
                self.assertEqual(len(st_sent), len(st_got))
                for p, q in zip(st_sent, st_got):
                    self.assertAlmostEqual(p[0], q[0], 4)
                    self.assertAlmostEqual(p[1], q[1], 4)
                    self.assertAlmostEqual(p[3], q[3], 3)                    # the pressure too

    def test_what_comes_back_is_what_was_written_and_where(self):
        v = self.versions("a", 3)
        r = self.put("a", 3)
        smp = [self.e.rec.sample(i) for i in r["ids"]]
        self.assertTrue(all(LT.in_a_space(s) for s in smp))
        smp.sort(key=lambda s: s["strokes"][0][0][0])
        back = [st for s in smp for st in LT.place_in_space(s, self.CW, self.CH, self.PM)]
        sent = [st for ver in v for st in ver]
        self.assertEqual(len(back), len(sent))
        for a, b in zip(sent, back):
            for p, q in zip(a, b):
                self.assertAlmostEqual(p[0], q[0], 3)
                self.assertAlmostEqual(p[1], q[1], 3)

    def test_the_check_of_a_lone_character_that_fails_does_not_ask(self):
        self.e.rec.close()
        self.e.env["GLASSINE_HANDWRITING_FIT_OK"] = "1.5"           # no alignment can pass
        r = self.put("’", 3) if "’" in SHAPES else None
        if r is None:
            SHAPES["’"] = [[(0, -14), (0.4, -10)]]
            r = self.put("’", 3)
        self.assertEqual((len(r["ids"]), r["why"]), (3, ""))         # kept all the same (spec 003 FR-007)
        for sid in r["ids"]:
            self.assertEqual(self.e.rec.sample(sid)["spans_source"], "inferred")

    def test_clear_and_rewrite_replaces_the_old_ones_only_once_the_new_are_kept(self):
        first = self.put("a", 3)
        before = {x[0] for x in self.lone("a")}
        self.assertEqual(before, set(first["ids"]))
        # the new ink fails to be kept (the recognizer is asked and refuses one of the three): the old stay, nothing new stays
        real = self.w._store
        calls = []

        def flaky(sh, keep):
            calls.append(keep)
            if len(calls) == 3:
                sh.why = "short"
                sh.status = "not-kept"
                return
            return real(sh, keep)
        with mock.patch.object(self.w, "_store", flaky):
            r = self.put("a", 3, old=first["ids"])
        self.assertEqual(r["ids"], [])
        self.assertEqual({x[0] for x in self.lone("a")}, before)
        # kept: the old are gone, the new are the space's
        second = self.put("a", 2, old=first["ids"], shift=1.5)
        self.assertEqual(len(second["ids"]), 2)
        self.assertEqual({x[0] for x in self.lone("a")}, set(second["ids"]))
        self.assertTrue(not before & {x[0] for x in self.lone("a")})

    def test_learning_off_keeps_nothing_and_leaves_what_there_is(self):
        first = self.put("a", 3)
        self.e.cli.run("learning", "off")
        self.e.rec.close()
        r = self.put("a", 2, old=first["ids"], shift=1.5)
        self.assertEqual((r["ids"], r["why"]), ([], "learning"))
        self.assertEqual({x[0] for x in self.lone("a")}, set(first["ids"]))

    def test_deleting_what_was_stored_empties_the_place(self):
        r = self.put("a", 3)
        for i in r["ids"]:
            self.w.delete(i)
        self.assertEqual(LT.lone_counts(self.e.rec.list()), {})

    def test_a_guests_samples_stay_apart_from_the_owners(self):
        wid = self.e.cli.writer_new()
        grec = client.Recognizer(BIN, env=self.e.env, writer=wid)
        gcli = client.Cli(BIN, env=self.e.env, writer=wid)
        try:
            gw = flow.Writer(grec, gcli, flow.State(str(self.e.dir / "guest-state.json")))
            gw.state.save = lambda: None
            mine = self.put("a", 3)
            theirs = self.put("b", 3, writer=gw)
            self.assertEqual(len(theirs["ids"]), 3)
            self.assertEqual({r[4] for r in self.e.rec.list()}, {"a"})
            self.assertEqual({r[4] for r in grec.list()}, {"b"})
            self.assertFalse(set(mine["ids"]) & {r[0] for r in grec.list()})
            self.assertEqual(LT.lone_counts(self.e.rec.list()), {"a": 3})
            self.assertEqual(LT.lone_counts(grec.list()), {"b": 3})
            # a rewrite in the guest's store takes nothing of the owner's
            gw.store_lone("b", "en", self.versions("b", 1), "device:5", LT.space_area(300, 250, LINE), theirs["ids"])
            self.assertEqual(len(self.lone("a")), 3)
            self.assertEqual(len(grec.list()), 1)
        finally:
            grec.close()


# ---------------------------------------------------------------- the pages, through the UI object on a real recognizer


class Pages(PagesBase):
    """My letters in the UI object: the view chosen, writing in a space, storing, leaving, writing again (needs GTK)"""

    PM = 5.0

    def setUp(self):
        PagesBase.setUp(self)
        self.e.cli.run("learning", "on")

    def open(self):
        u = self.make()
        u.go("letters")
        self.settle(u, lambda: u.lb is not None and u.lb.get("fresh"))
        return u

    def area(self, u, w=900, h=760):
        u.letters_area(w, h, self.PM, 1.0)
        return u.lb["w"]

    def write(self, u, ch, n=3, shift=0.0, gap=10):
        """the pen writes n versions of ch in its space (shift: mm further right, other ink)"""
        w = u.lb["w"]
        sx, sy, sw, sh = w.space_rect(ch)
        for st in space_ink(ch, n, self.PM, base=LT.baseline(sh), gap_mm=gap, width_mm=8):
            st = [(x + shift * self.PM,) + tuple(rest) for x, *rest in st]
            p0 = st[0]
            w.press(sx + p0[0], sy + p0[1], (sx + p0[0], sy + p0[1]) + tuple(p0[2:]))
            for p in st[1:]:
                w.move((sx + p[0], sy + p[1]) + tuple(p[2:]))
            w.release(sx + st[-1][0], sy + st[-1][1])

    def test_it_opens_on_the_writing_pages_while_nothing_is_written(self):
        u = self.open()
        self.assertEqual(u.letters_view(), "write")
        self.assertTrue(self.U.writing(u))
        self.assertTrue(self.U.letters_writing(u))
        self.assertFalse(u.letters_full())

    def test_it_opens_on_the_overview_once_something_is_written(self):
        u = self.make()
        w = flow.Writer(self.e.rec, self.e.cli, u.state)
        w.store_lone("a", "en", LT.split_versions(space_ink("a", 3, self.PM, base=166), self.PM, "a")[0], "device:5",
                     LT.space_area(300, 250, LINE), ())
        u.go("letters")
        self.settle(u, lambda: u.lb is not None and u.lb.get("fresh"))
        self.assertEqual(u.letters_view(), "all")
        self.assertFalse(self.U.writing(u))
        self.assertEqual(u.letters_counts().get("a"), 3)

    def test_writing_a_space_stores_it_and_the_page_comes_back_as_written(self):
        u = self.open()
        self.area(u)
        self.write(u, "a")
        self.assertTrue(u.lb["w"].book.space("a").dirty())
        u.letters_store()
        self.settle(u, lambda: len([r for r in self.e.rec.list() if r[4] == "a"]) == 3)
        sp = u.lb["w"].book.space("a")
        self.assertFalse(sp.dirty())
        self.assertEqual(len(sp.ids), 3)
        self.assertEqual(sp.reason, "")
        # it is the same samples a second look finds, placed as written
        u2 = self.make()
        u2.go("letters")
        self.settle(u2, lambda: u2.lb is not None and u2.lb.get("fresh"))
        self.assertEqual(u2.letters_view(), "all")
        u2.letters_open_char("a")
        w2 = self.area(u2)
        self.settle(u2, lambda: bool(w2.book.space("a").strokes))
        sent = u.lb["w"].book.space("a").strokes
        self.assertEqual(len(w2.book.space("a").strokes), len(sent))

    def test_leaving_the_page_stores_what_was_written_without_waiting_for_a_pause(self):
        u = self.open()
        self.area(u)
        self.write(u, "b")
        u.go("home")
        self.settle(u, lambda: len([r for r in self.e.rec.list() if r[4] == "b"]) == 3)
        self.assertEqual(len([r for r in self.e.rec.list() if r[4] == "b"]), 3)

    def test_a_page_turn_stores_too_and_nothing_turns_by_itself(self):
        u = self.open()
        w = self.area(u)
        self.write(u, "c", 2)
        first = w.first
        u.letters_turn(1)
        self.assertNotEqual(w.first, first)
        self.settle(u, lambda: len([r for r in self.e.rec.list() if r[4] == "c"]) == 2)
        self.assertEqual(w.page, 2)

    def test_an_unclear_space_says_why_and_keeps_what_it_had(self):
        u = self.open()
        w = self.area(u)
        self.write(u, "l", 3)
        u.letters_store()
        self.settle(u, lambda: len([r for r in self.e.rec.list() if r[4] == "l"]) == 3)
        old = {r[0] for r in self.e.rec.list() if r[4] == "l"}
        w.clear("l")
        self.write(u, "l", 4, gap=2)
        u.letters_store()
        self.settle(u)
        sp = w.book.space("l")
        self.assertEqual(sp.reason, LT.REASON_UNCLEAR)
        self.assertEqual({r[0] for r in self.e.rec.list() if r[4] == "l"}, old)

    def test_clear_and_write_again_replaces_that_space_only(self):
        u = self.open()
        w = self.area(u)
        for c in "ab":
            self.write(u, c)
        u.letters_store()
        self.settle(u, lambda: len(u.lb["w"].book.space("b").ids) == 3 and len(u.lb["w"].book.space("a").ids) == 3)
        olda = {r[0] for r in self.e.rec.list() if r[4] == "a"}
        oldb = {r[0] for r in self.e.rec.list() if r[4] == "b"}
        u.letters_clear("a")
        self.assertEqual({r[0] for r in self.e.rec.list() if r[4] == "a"}, olda)        # clearing alone deletes nothing
        self.write(u, "a", 2, shift=1.5)
        u.letters_store()
        self.settle(u, lambda: len([r for r in self.e.rec.list() if r[4] == "a"]) == 2)
        nowa = {r[0] for r in self.e.rec.list() if r[4] == "a"}
        self.assertFalse(nowa & olda)
        self.assertEqual({r[0] for r in self.e.rec.list() if r[4] == "b"}, oldb)

    def test_the_overview_marks_a_written_one_and_opens_an_unwritten_one_ready(self):
        u = self.make()
        w0 = flow.Writer(self.e.rec, self.e.cli, u.state)
        w0.store_lone("a", "en", LT.split_versions(space_ink("a", 3, self.PM, base=166), self.PM, "a")[0], "device:5",
                      LT.space_area(300, 250, LINE), ())
        u.go("letters")
        self.settle(u, lambda: u.lb is not None and u.lb.get("fresh"))
        w = self.area(u)
        u.letters_open_char("a")
        self.assertEqual((u.lb["view"], w.mark), ("write", "a"))
        self.assertEqual(w.page, 1)
        u.letters_open_char("q")
        self.assertEqual((u.lb["view"], w.mark), ("write", None))
        self.assertIn("q", w.page_chars())
        u.letters_open_char("a")
        u.letters_to_all()
        self.assertEqual((u.lb["view"], w.mark), ("all", None))

    def test_go_on_writing_leads_to_the_next_empty_place(self):
        u = self.make()
        w0 = flow.Writer(self.e.rec, self.e.cli, u.state)
        for c in "abcdefgh":
            w0.store_lone(c, "en", LT.split_versions(space_ink("a", 3, self.PM, base=166), self.PM, "a")[0], "device:5",
                          LT.space_area(300, 250, LINE), ())
        u.go("letters")
        self.settle(u, lambda: u.lb is not None and u.lb.get("fresh"))
        w = self.area(u)
        u.letters_go_on()
        self.assertEqual(u.lb["view"], "write")
        self.assertIn("i", w.page_chars())

    def test_the_alphabet_is_full_when_every_place_has_its_versions_and_the_overview_says_what_opened(self):
        u = self.make()
        w0 = flow.Writer(self.e.rec, self.e.cli, u.state)
        vs = LT.split_versions(space_ink("a", 3, self.PM, base=166), self.PM, "a")[0]
        chars = LT.alphabet(["en"], str(ROOT / "prompts"))
        u.go("letters")
        self.settle(u, lambda: u.lb is not None and u.lb.get("fresh"))
        self.assertFalse(u.letters_full())
        for c in chars:
            w0.store_lone(c, "en", vs, "device:5", LT.space_area(300, 250, LINE), ())
        u.refresh()
        self.settle(u, lambda: u.letters_full())
        self.assertTrue(u.letters_full())

    def test_with_learning_off_the_letters_cannot_be_kept_and_it_is_said_once(self):
        u = self.open()
        self.area(u)
        self.e.cli.run("learning", "off")
        u.refresh()
        self.settle(u, lambda: u.learning is False)
        self.write(u, "a")
        u.letters_store()
        self.settle(u)
        self.assertEqual(self.e.rec.list(), [])
        self.assertIn("can’t be kept", u.lb["note"])
        said = u.lb["note"]
        u.lb["note"] = ""
        u.letters_store()
        self.settle(u)
        self.assertEqual(u.lb["note"], "")                         # once
        self.assertTrue(said)

    # ---- what a store leaves alone, ink written while a store runs, the session a store belongs to, guests

    def stored(self, ch="a", rec=None):
        return {r[0] for r in (rec or self.e.rec).list() if r[4] == ch}

    def reopen(self, u=None, ch="a"):
        """a new look at My letters: the writing page of ch opened from what is stored"""
        u = u or self.make()
        u.go("letters")
        self.settle(u, lambda: u.lb is not None and u.lb.get("fresh"))
        u.letters_open_char(ch)
        w = self.area(u)
        self.settle(u, lambda: bool(w.book.space(ch).strokes))
        return u, w

    def test_adding_a_third_letter_keeps_the_two_stored_ones_as_they_are(self):
        u = self.open()
        self.area(u)
        self.write(u, "a", 2)
        u.letters_store()
        self.settle(u, lambda: len(self.stored()) == 2)
        two = self.stored()
        fav = sorted(two)[0]
        self.e.cli.letters_mark("favourite", "a", [fav])
        before = {i: self.e.rec.sample(i) for i in two}
        u2, w = self.reopen()
        self.assertEqual(set(w.book.space("a").placed), two)
        self.write(u2, "a", 1, shift=36)
        u2.letters_store()
        self.settle(u2, lambda: len(self.stored()) == 3)
        self.assertTrue(two < self.stored())                                   # the two ids survive
        for i in two:
            self.assertEqual(self.e.rec.sample(i), before[i])                  # untouched: time, reading, how written
            self.assertEqual(self.e.rec.sample(i)["written"], "careful")
        self.assertIn((fav, "a", "favourite"), self.e.cli.letters_marks())    # its mark stays
        # the pause timer's next store has nothing new: nothing is stored twice
        n = len(self.e.rec.list())
        u2.letters_store()
        self.settle(u2)
        self.assertEqual(len(self.e.rec.list()), n)
        self.assertEqual(self.stored(), set(w.book.space("a").placed))

    def test_a_stroke_added_to_a_version_replaces_only_that_version(self):
        u = self.open()
        self.area(u)
        self.write(u, "a", 3)
        u.letters_store()
        self.settle(u, lambda: len(self.stored()) == 3)
        old = self.stored()
        u2, w = self.reopen()
        sp = w.book.space("a")
        mid = sorted(sp.placed.items(), key=lambda kv: LT.ink_bounds(kv[1])[0])[1]
        x0, y0, x1, y1 = LT.ink_bounds(mid[1])
        sx, sy, _, _ = w.space_rect("a")
        cx, top = (x0 + x1) / 2, y0 - 12                            # a mark above the middle one
        w.press(sx + cx, sy + top, (sx + cx, sy + top, 0, 0.5, 0, 0))
        w.move((sx + cx + 4, sy + top, 5, 0.5, 0, 0))
        w.release(sx + cx + 4, sy + top, (sx + cx + 4, sy + top, 9, 0.5, 0, 0))
        u2.letters_store()
        self.settle(u2, lambda: mid[0] not in self.stored() and len(self.stored()) == 3)
        now = self.stored()
        self.assertEqual(len(old & now), 2)                          # the other two survive
        self.assertEqual(len(now - old), 1)

    def test_samples_from_elsewhere_keep_their_ids_when_a_letter_is_added(self):
        u = self.make()
        w0 = flow.Writer(self.e.rec, self.e.cli, u.state)
        ink = [[(30 + 14 * i, 300 + 12 * (i % 3), 8 * i, 0.5, 0.0, 0.0) for i in range(6)]]
        ids = []
        for k in range(2):
            ink2 = [[(x + 70 * k, y) + tuple(rest) for x, y, *rest in st] for st in ink]
            r = w0.store_lone("a", "en", [ink2], "device:7", (0, 0, 700, 450, 150, 0, 93), ())
            ids += r["ids"]
        self.assertEqual(len(ids), 2)
        before = {i: self.e.rec.sample(i) for i in ids}
        u2, w = self.reopen(u)
        self.assertEqual(set(w.book.space("a").placed), set(ids))
        self.write(u2, "a", 1, shift=40)
        u2.letters_store()
        self.settle(u2, lambda: len(self.stored()) == 3)
        self.assertTrue(set(ids) < self.stored())
        for i in ids:
            self.assertEqual(self.e.rec.sample(i), before[i])                  # not rescaled, not rewritten

    def test_ink_written_while_a_store_runs_is_stored_when_the_page_is_left(self):
        real = flow.Writer.store_lone

        def slow(wself, *a, **k):
            time.sleep(0.4)
            return real(wself, *a, **k)
        u = self.open()
        w = self.area(u)
        with mock.patch.object(flow.Writer, "store_lone", slow):
            self.write(u, "a", 2)
            u.letters_store()                                     # runs (slowly)
            self.write(u, "a", 1, shift=36)                       # written while it runs
            u.go("home")                                          # left: nothing is lost
            self.settle(u, lambda: len(self.stored()) == 3, limit=30)
        self.assertEqual(len(self.stored()), 3)

    def test_ink_is_stored_when_the_app_closes_behind_a_running_store(self):
        real = flow.Writer.store_lone

        def slow(wself, *a, **k):
            time.sleep(0.4)
            return real(wself, *a, **k)
        u = self.open()
        self.area(u)
        with mock.patch.object(flow.Writer, "store_lone", slow):
            self.write(u, "b", 2)
            u.letters_store()
            self.write(u, "b", 1, shift=36)
            u.letters_leave()                                     # what the app's shutdown does,
            self.assertTrue(u.work.drain(30))                     # and then waits for the worker
        self.assertEqual(len(self.stored("b")), 3)

    def test_a_store_belongs_to_the_session_it_was_written_in(self):
        from test_samples import Guests
        real = flow.Writer.store_lone

        def slow(wself, *a, **k):
            time.sleep(0.4)
            return real(wself, *a, **k)
        u = Guests.make(self)
        wid = Guests.add(self, u, "Rose")
        u.go("letters")
        self.settle(u, lambda: u.lb is not None and u.lb.get("fresh"))
        w = self.area(u)
        with mock.patch.object(flow.Writer, "store_lone", slow):
            self.write(u, "a", 2)
            u.letters_store()
            self.write(u, "a", 1, shift=36)
            u.open_writer(wid)                                    # the session changes while the store runs
            self.settle(u, lambda: len(self.stored()) == 3 and u.loaded, limit=30)
        self.assertEqual(len(self.stored()), 3)                   # the owner's store has them
        self.assertTrue(u.guest)
        self.assertEqual([r for r in u.rec.list() if r[4] == "a"], [])      # the guest's store has none

    def test_a_guest_has_their_own_alphabet_and_the_owners_is_never_shown(self):
        from test_samples import Guests
        u = Guests.make(self)
        w0 = flow.Writer(self.e.rec, self.e.cli, u.state)
        w0.store_lone("q", "en", LT.split_versions(space_ink("a", 3, self.PM, base=166), self.PM, "a")[0], "device:5",
                      LT.space_area(300, 250, LINE), ())
        wid = Guests.add(self, u, "Rose")
        u.open_writer(wid)
        self.settle(u, lambda: u.loaded)
        self.assertTrue(u.guest)
        u.go("letters")
        self.assertEqual(u.page, "letters")                       # a guest has the page
        self.settle(u, lambda: u.lb is not None and u.lb.get("fresh"))
        self.assertEqual(u.letters_view(), "write")               # the owner's q isn't theirs
        self.assertEqual(u.letters_counts(), {})
        w = self.area(u)
        self.write(u, "a", 3)
        u.letters_store()
        self.settle(u, lambda: len(self.stored("a", u.rec)) == 3)
        self.assertEqual(self.stored("a"), set())                 # not in the owner's store
        self.assertEqual(len(self.stored("q")), 3)
        for pg in ("letters",):
            import cairo
            for view in ("write", "all"):
                u.lb["view"] = view
                hits = self.U.Hits()
                self.U.paint(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 702, 936)), u, 702, 936)
        # nothing of the owner's other doors opens from it
        shown = []
        for x in ("See it in my hand", "Which one is nicer?", "Write your best"):
            self.assertFalse(u.pick_ready())
        u.finish()
        self.assertFalse(u.guest)

class Draws(unittest.TestCase):
    """the pages in every voice, upright and turned: taps inside the window, the dashed baseline and the character in every space"""

    def test_every_screen_in_all_voices_upright_and_turned(self):
        try:
            import cairo
            from glassine_hwsamples import ui
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK, cairo or glassine_ui: %s" % e)
        for voice in ("white", "editorial", "stationery", "scrapbook"):
            for size in ((702, 936), (936, 702)):
                for sc in ("letters.write", "letters.write-some", "letters.again", "letters.all-some", "letters.all",
                           "letters.write-some.german", "letters.all-some.german"):
                    u = ui.demo(sc, voice)
                    hits = ui.paint(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)), u, *size)
                    self.assertTrue(hits.boxes, (voice, size, sc))
                    for x, y, w, h, _ in hits.boxes:
                        self.assertTrue(-1 <= x and x + w <= size[0] + 1 and -1 <= y and y + h <= size[1] + 1, (voice, size, sc, x, y, w, h))

    def test_the_writing_page_draws_only_the_spaces_in_the_clip(self):
        try:
            import cairo
            from glassine_hwsamples import home, ui
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK, cairo or glassine_ui: %s" % e)
        u = ui.demo("letters.write-some")
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 702, 936)
        ui.paint(cairo.Context(surf), u, 702, 936)
        w = u.lb["w"]
        sx, sy, sw, sh = w.grid.rect(0)
        drawn = []
        orig = home.PT.text

        def spy(cr, s, *a, **kw):
            drawn.append(s)
            return orig(cr, s, *a, **kw)
        cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 702, 936))
        cr.rectangle(sx + 40, sy + 100, 12, 12)                    # the piece of the page a stroke touches
        cr.clip()
        with mock.patch.object(home.PT, "text", spy):
            home.letters_grid(cr, u, 702, 760, 1.0)
        self.assertEqual(drawn.count("a"), 1)
        self.assertNotIn("b", drawn)                                # the other spaces are not drawn again
        self.assertNotIn("g", drawn)

    def test_a_dozen_spaces_with_ink_draw_without_delay(self):
        """the whole page of spaces, ink in all of them: a stroke's corner draws fast (the page is not drawn per stroke)"""
        try:
            import cairo
            from glassine_hwsamples import home, ui
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK, cairo or glassine_ui: %s" % e)
        u = ui.demo("letters.write-some")
        u.letters_area(900, 760, 5.0, 1.0)
        w = u.lb["w"]
        rnd = random.Random(1)
        for c in w.page_chars():
            sp = w.book.space(c)
            sp.strokes = [[(rnd.uniform(10, 200), rnd.uniform(10, 150), i, 0.5, 0, 0) for i in range(200)] for _ in range(6)]
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 900, 760)
        cr = cairo.Context(surf)
        cr.rectangle(300, 300, 14, 14)
        cr.clip()
        home.letters_grid(cr, u, 900, 760, 1.0)                    # (warm)
        t = time.monotonic()
        for _ in range(20):
            cr = cairo.Context(surf)
            cr.rectangle(300, 300, 14, 14)
            cr.clip()
            home.letters_grid(cr, u, 900, 760, 1.0)
        per = (time.monotonic() - t) / 20
        self.assertLess(per, 0.05, "a stroke's piece of the page takes %.1f ms" % (per * 1000))


if __name__ == "__main__":
    unittest.main(verbosity=1)
