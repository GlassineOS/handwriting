#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host acceptance of the handwriting samples app (spec 002): prompt choice by coverage and
error, a kept sample with exact spans and unaltered points, Redo, Skip, Discard and delete,
the donation rules, the export and import round trip. Runs the app's toolkit-free modules
against the real recognizer:

    HW_BIN=path/to/glassine-handwriting python3 tests/test_samples.py

Python 3 standard library only. The recognizer gets a random-weight model
(../recognizer/tests/mkmodel.py): its readings are nonsense and its alignment fits nothing,
so the check's threshold is set per test (GLASSINE_HANDWRITING_FIT_OK)."""

import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import re
import time
import unicodedata
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from glassine_hwsamples import APP_ID, client, flow, gen as GN, prompts as P, spot as SP  # noqa: E402


BIN = str(Path(os.environ.get("HW_BIN") or ROOT.parent / "recognizer" / "glassine-handwriting").resolve())
MKMODEL = ROOT.parent / "recognizer" / "tests" / "mkmodel.py"
CHARSET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.,;:!?'-() @/&+#%_=$"
MARKS = "@/&+#%_=$"  # the next base model's added marks: prompted alone and in context


def ink(rng, n=3, t=1731658123456):
    """pen points as a toolkit gives them: surface fractions, pressure, tilt, ms times"""
    out = []
    for _ in range(n):
        s = []
        x, y = rng.uniform(20, 600), rng.uniform(40, 120)
        for _ in range(30):
            x += rng.randrange(-512, 512) / 256
            y += rng.randrange(-512, 512) / 256
            s.append((x, y, t, rng.randrange(0, 65536) / 65535, rng.randrange(-6000, 6000) / 100,
                      rng.randrange(-6000, 6000) / 100))
            t += 5
        t += 180
        out.append(s)
    return out


def german_chars(models, ink_chars):
    """German's character model (de/chars.gclm) beside an ink model of INK_CHARS: a layer when the
    ink model can write ä ö ü ß (model 7), not when it can't (model 5)"""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "charlm", ROOT.parent / "train" / "src" / "glassine_train" / "charlm.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    wide = ink_chars + "äöüß"
    lines = ["2d2d2d2d2d2d2d2d2d2d", "2d2d2z2d2d2d2d0d2d2d", "ä2ö2ü2ß2d2d"] * 50
    (models / "de" / "chars.gclm").write_bytes(m.encode(m.prune(m.count(lines, 4), 1), wide, 4))


class Env:
    def __init__(self, german=False, model=None):
        """german: the app's German prompts beside English. model: 5 (German's character model beside
        an ink model that can't write its letters) or 7 (beside one that can: German is a layer)"""
        self.dir = Path(tempfile.mkdtemp(prefix="hw-samples-test-"))
        models = self.dir / "models"
        (models / "en").mkdir(parents=True)
        if german:      # the app's German prompts, installed as the Makefile does: no German recognizer
            shutil.copytree(ROOT / "prompts" / "de", models / "de" / "prompts")
        ink_chars = CHARSET + (("äöüß" if model == 7 else "") if model else "")
        subprocess.run([sys.executable, str(MKMODEL), str(models / "en" / "recognizer.ghm")] +
                       (["--charset", ink_chars] if model else []), check=True)
        if model:
            german_chars(models, CHARSET)
        (models / "en" / "prompts.txt").write_text("The quick brown fox jumps over the lazy dog.\n")
        shutil.copytree(ROOT / "prompts" / "en", models / "en" / "prompts")
        self.env = dict(os.environ, GLASSINE_HANDWRITING_MODELS=str(models), XDG_DATA_HOME=str(self.dir / "data"),
                        XDG_CONFIG_HOME=str(self.dir / "conf"), XDG_STATE_HOME=str(self.dir / "state"),
                        HOME=str(self.dir / "home"), GLASSINE_HANDWRITING_SYSFS=str(self.dir / "power"),
                        GLASSINE_HANDWRITING_LOADAVG=str(self.dir / "load"), GLASSINE_HANDWRITING_FIT_OK="0",
                        GLASSINE_HANDWRITING_BASE="off")
        bat = self.dir / "power" / "battery"
        bat.mkdir(parents=True)
        (bat / "type").write_text("Battery\n")
        (bat / "status").write_text("Charging\n")
        (self.dir / "load").write_text("0.1 0.1 0.1 1/100 1\n")
        self.saved = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)       # the modules read the XDG paths from the environment
        self.rec = client.Recognizer(BIN, env=self.env)
        self.cli = client.Cli(BIN, env=self.env)

    def writer(self, state=None, **kw):
        return flow.Writer(self.rec, self.cli, state or flow.State(), **kw)

    def close(self):
        self.rec.close()
        for k, v in self.saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(self.dir, ignore_errors=True)


class Case(unittest.TestCase):
    def setUp(self):
        self.e = Env()
        self.rng = random.Random(11)

    def tearDown(self):
        self.e.close()

    def write(self, w, fit_ok=None):
        if fit_ok is not None:
            self.e.rec.close()
            self.e.env["GLASSINE_HANDWRITING_FIT_OK"] = str(fit_ok)
        strokes = ink(self.rng, n=max(3, len(w.prompt.text)))      # enough ink for the prompt
        return w.submit(strokes, "device:6.2", (0, 0, 702, 300, 96, 0)), strokes

    def write_to(self, w, p, fit_ok):
        self.e.rec.close()
        self.e.env["GLASSINE_HANDWRITING_FIT_OK"] = str(fit_ok)
        return w.submit(ink(self.rng, n=max(3, len(p.text))), "device:6.2", (0, 0, 702, 300, 96, 0), p)


class Prompts(Case):
    def test_shipped_sets(self):
        sets = P.load("en")
        self.assertEqual(set(sets), set(P.SETS) | {P.OWN})
        for name in P.SETS:
            for p in sets[name]:
                self.assertTrue(p.licence and p.source, p)
                self.assertFalse(set(p.text) - set(CHARSET), p.text)
                self.assertTrue(p.shipped)
        letters = "".join(p.text for p in sets["letters"])
        self.assertEqual(sorted(letters), sorted("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"))
        for p in sets["pangrams"]:
            self.assertFalse(set("abcdefghijklmnopqrstuvwxyz") - set(p.text.lower()), p.text)
        self.assertEqual(sets[P.OWN], [])

    def test_every_set_choosable_and_its_characters_shown(self):
        """each shipped set is on the sets page (owner and guest), and every character the
        single-character prompts teach has a cell on the coverage page"""
        try:
            from glassine_hwsamples import pages
        except ImportError as e:                # the pages draw with cairo and glassine_ui
            self.skipTest("no cairo or glassine_ui: %s" % e)
        for rows in (pages.SETS, pages.GSETS):
            self.assertLessEqual(set(P.SETS), {r[0] for r in rows})
        for r in pages.SETS + pages.GSETS:
            self.assertIn(r[0], pages.SET_NAMES)
        shown = "".join(c for _, cs in pages.GROUPS for c in cs).replace("’", "'")
        sets = P.load("en")
        for name in ("letters", "digits", "symbols"):
            for p in sets[name]:
                if len(p.text) == 1:
                    self.assertIn(p.text, shown, name)

    def test_marks_prompted_alone_and_in_context(self):
        sets = P.load("en")
        sym = sets["symbols"]
        for c in MARKS:
            alone = [p for p in sym if p.text == c]
            self.assertTrue(alone and alone[0].kind == "character", c)
            self.assertGreaterEqual(sum(c in p.text and p.text != c for p in sym), 2, c)
        cov = P.Coverage()
        for p in sym:
            cov.add(p.text, p.text)
        self.assertTrue(all(cov.count(c) >= 3 for c in MARKS))
        self.assertEqual({c for c, n, _ in cov.table(CHARSET) if n} & set(MARKS), set(MARKS))

    def test_choice_by_coverage(self):
        """the next prompt teaches what has few samples"""
        sets = {"words": [P.Prompt(t, "words", "en") for t in ("tent", "test", "quiz", "nest")]}
        cov = P.Coverage()
        for _ in range(30):
            cov.add("tents nest stent", "tents nest stent")
        self.assertEqual(P.choose(sets, "words", cov, {}).text, "quiz")

    def test_choice_by_error(self):
        """with the same coverage, a character read wrongly most often wins"""
        sets = {"words": [P.Prompt(t, "words", "en") for t in ("mama", "kaka")]}
        cov = P.Coverage()
        for _ in range(20):
            cov.add("mama kaka", "mama haha")    # k always read as h
        self.assertEqual(P.choose(sets, "words", cov, {}).text, "kaka")
        self.assertEqual(P.char_errors("kaka", "haha"), [1, 0, 1, 0])
        self.assertEqual(P.char_errors("cat", "ct"), [0, 1, 0])
        row = {c: (n, err) for c, n, err in cov.table("akm")}
        self.assertEqual(row["k"], (20 * 2, 1.0))
        self.assertEqual(row["m"][1], 0.0)

    def test_no_repeat_until_worked_through(self):
        sets = {"words": [P.Prompt(t, "words", "en") for t in ("one", "two", "six")]}
        cov, used, seen = P.Coverage(), {}, []
        for _ in range(3):
            p = P.choose(sets, "words", cov, used)
            P.mark_used(used, p)
            seen.append(p.text)
        self.assertEqual(sorted(seen), ["one", "six", "two"])
        self.assertIn(P.choose(sets, "words", cov, used).text, seen)      # a new round
        self.assertEqual(used["words"], [])

    def test_own_words(self):
        P.save_own(["Grünewald", "  my   words ", ""])
        own = P.load("en")[P.OWN]
        self.assertEqual([p.text for p in own], ["Grünewald", "my words"])
        self.assertFalse(own[0].shipped)
        self.assertEqual(os.stat(P.own_words_path()).st_mode & 0o777, 0o600)


# the letter pairs that make at least 0.05% of the pairs inside words of seven public-domain
# German books (Project Gutenberg 5323 2407 22367 35312 34811 65661 78125); only the
# counts were kept
DE_PAIRS = (
    "ab ac ad af ag ah al am an ar as at au aß ba be bi bl br bs bt bu ch ck da de di do dr du eb ec "
    "ed ee ef eg eh ei ek el em en er es et eu ew eß fa fe ff fi fl fo fr ft fü ga ge gi gl go gr gs "
    "gt gu ha he hi hl hm hn ho hr hs ht hu hw hä hö ib ic id ie if ig ih il im in ir is it iß ja je "
    "ju ka ke ki kl ko kr kt ku kö la lb ld le li ll lo ls lt lu lä ma me mi mm mo mp mu mü na nb nd "
    "ne nf ng nh ni nk nl nn no ns nt nu nz ob oc od of og oh ol om on op or os ot oß pa pe pf pi pr "
    "ra rb rc rd re rf rg rh ri rk rl rm rn ro rp rr rs rt ru rw rz rä rü sa sc se si so sp ss st su "
    "ta te th ti tl to tr ts tt tu tw tz tä tü ub uc ud ue uf ug uh ul um un ur us ut uß ve vi vo wa "
    "we wi wo wu wä wü ze zi zt zu zw ße ßt äc äh än är ät äu ön ör üb üc üh ün ür"
).split()
DE_CHARS = (set("abcdefghijklmnopqrstuvwxyzäöüßABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÜ0123456789.,;:!?'-()") |
            set("„“‚‘»«€@/&+#%_=$§ "))


class PromptsGerman(unittest.TestCase):
    """the German prompt sets (spec 002 FR-027): every set there, the characters and letter
    pairs of German covered, no duplicates, no stray characters, sources for every file"""

    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp(prefix="hw-prompts-de-"))
        shutil.copytree(ROOT / "prompts" / "de", cls.dir / "de" / "prompts")
        cls.sets = P.load("de", root=str(cls.dir), own_path=str(cls.dir / "none.txt"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    def lines(self, name):
        return [p.text for p in self.sets[name]]

    def test_sets_sources_and_form(self):
        self.assertEqual(set(self.sets), set(P.SETS) | {P.OWN})
        files = {f.name for f in (ROOT / "prompts" / "de").glob("*.txt")}
        self.assertEqual(files, {s + ".txt" for s in P.SETS} | {"warm.txt", "alphabet.txt"})     # (and Write something's, spec 011, and My letters')
        self.assertEqual(set(P.sources("de", root=str(self.dir))), files)
        for name in P.SETS:
            raw = (ROOT / "prompts" / "de" / (name + ".txt")).read_text(encoding="utf-8").split("\n")
            self.assertEqual(raw[-1], "", name)                      # ends with a newline
            raw = raw[:-1]
            self.assertEqual(len(raw), len(set(raw)), name + ": a line twice")
            for t in raw:
                self.assertTrue(t and t == t.strip() and "  " not in t, repr(t))
                self.assertEqual(t, unicodedata.normalize("NFC", t), t)
                self.assertTrue(len(t) <= 120, t)
                self.assertFalse(set(t) - DE_CHARS, t)
            for p in self.sets[name]:
                self.assertTrue(p.licence and p.source and p.lang == "de" and p.shipped, p)
        self.assertEqual(self.sets[P.OWN], [])

    def test_characters(self):
        letters = self.lines("letters")
        self.assertEqual(sorted(letters), sorted("abcdefghijklmnopqrstuvwxyzäöüßABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÜ"))
        digits = "".join(self.lines("digits"))
        for c in "0123456789.,;:!?'-()„“‚‘»«€":
            self.assertIn(c, digits)
        for c in "@/&+#%_=$§":
            self.assertIn(c, self.lines("symbols"))
        prose = "".join(self.lines("words") + self.lines("sentences"))
        for c in "äöüßÄÖÜ„“€":
            self.assertGreaterEqual(prose.count(c), 3, c)
        for c in DE_CHARS - {" "}:
            self.assertIn(c, "".join("".join(self.lines(n)) for n in P.SETS), c)

    def test_pangrams(self):
        pans = self.lines("pangrams")
        for t in pans:
            self.assertFalse(set("abcdefghijklmnopqrstuvwxyz") - set(t.lower()), t)
        for c in "äöüß":
            self.assertTrue(any(c in t for t in pans), c)
        self.assertTrue(any(t == t.upper() for t in pans))

    def test_sizes_and_pairs(self):
        self.assertGreaterEqual(len(self.lines("sentences")), 120)
        self.assertTrue(780 <= len(self.lines("words")) <= 820)
        uses = {}
        for w in self.lines("words"):
            for run in re.findall(r"[^\W\d_]+", w.lower()):
                for i in range(len(run) - 1):
                    uses[run[i:i + 2]] = uses.get(run[i:i + 2], 0) + 1
        self.assertEqual([p for p in DE_PAIRS if uses.get(p, 0) < 3], [])

    def test_wanted_characters_asked_for_first(self):
        """FR-028: with the list, the first German prompt contains ß; at 30 samples the raise is gone"""
        want = P.wanted("de", root=str(self.dir))
        self.assertEqual(want, frozenset("ß„“‚‘»«"))
        cov = P.Coverage(want)
        self.assertIn("ß", P.choose(self.sets, P.AUTO, cov, {}).text)
        self.assertGreater(cov.need("ß"), cov.need("a") + 0.9)
        for _ in range(29):
            cov.add("ß", "ß")
        self.assertGreater(cov.bonus("ß"), 0)
        cov.add("ß", "ß")
        self.assertEqual(cov.bonus("ß"), 0.0)
        self.assertEqual(cov.need("ß"), 1 / 31 + cov.error("ß"))
        cov.add("ß", "ß")
        self.assertEqual(cov.bonus("ß"), 0.0)

    def test_no_list_chooses_as_before(self):
        """a language without WANTED (and an unlisted character) is chosen for by coverage alone"""
        self.assertEqual(P.wanted("en"), frozenset())
        self.assertEqual(P.wanted("xx", root=str(self.dir)), frozenset())
        a, b = P.Coverage(), P.Coverage(P.wanted("en"))
        for c in (a, b):
            c.add("Straße", "Strasse")
            c.add("Weiß", "Weiss")
        for set_ in (P.AUTO, "words", "letters", "sentences"):
            self.assertEqual(P.choose(self.sets, set_, a, {}), P.choose(self.sets, set_, b, {}))
        for ch in "aßz":
            self.assertEqual(a.need(ch), b.need(ch))
        self.assertEqual(P.Coverage().need("ß"), 1 / 1 + 0.25)

    def test_choice_by_coverage_uses_german_prompts(self):
        cov = P.Coverage()
        cov.add("Straße", "Strasse")
        got = P.choose(self.sets, P.AUTO, cov, {})
        self.assertEqual(got.lang, "de")
        self.assertTrue(got.shipped and got.set in P.SETS)
        self.assertEqual(P.choose(self.sets, "letters", cov, {}).kind, "character")


class German(Case):
    """a language with prompts and no recognizer (spec 002 FR-027): written, kept as written under its
    own language, nothing read, nothing learned from it, nothing of English changed"""

    def setUp(self):
        self.e = Env(german=True)
        self.rng = random.Random(11)

    def german(self, **kw):
        st = flow.State()
        st.lang = "de"
        st.set = kw.pop("set", "words")
        return self.e.writer(st, **kw)

    def test_prompts_make_no_reader(self):
        self.assertEqual(P.languages(), ["en", "de"])
        self.assertTrue(self.e.cli.has_reader("en"))
        self.assertFalse(self.e.cli.has_reader("de"))              # prompts alone change no model rule
        self.assertEqual(self.e.cli.models("de")["inuse"]["recognizer"], "none")
        self.assertIsNone(self.e.rec.write("g", "de", "device:6.2", None, ink(self.rng)) or self.e.rec.read("g"))
        self.e.rec.end("g")
        self.e.rec.write("g", "en", "device:6.2", None, ink(self.rng))
        self.assertIsInstance(self.e.rec.read("g"), list)          # English reads as before
        self.e.rec.end("g")

    def test_written_and_kept_as_german(self):
        w = self.german()
        self.assertEqual({p.lang for ps in w.sets.values() for p in ps}, {"de"})
        first = w.prompt
        sh, strokes = self.write(w)
        self.assertEqual((sh.status, sh.exact, sh.unread, sh.reading), ("kept", False, True, []))
        self.assertNotEqual(w.prompt, first)
        smp = self.e.rec.sample(sh.sample_id)
        self.assertEqual((smp["lang"], smp["source"], smp["spans_source"], smp["text"]),
                         ("de", "prompted", "inferred", first.text))
        self.assertNotIn("reading", smp)
        self.assertEqual(smp["spans"], [[]] * len(first.text))
        self.assertEqual(len(smp["strokes"]), len(strokes))          # the raw points, as written
        row = self.e.rec.list()[0]
        self.assertEqual((row[3], row[5]), ("de", None))             # never stored as English
        self.assertEqual(w.counts(), (1, 1))

    def test_check_never_asked(self):
        """no check of what was written against the prompt, however it fits: no confirmation step"""
        w = self.german()
        sh, _ = self.write(w, fit_ok=0.99)
        self.assertEqual((sh.status, sh.unread), ("kept", True))
        self.assertEqual(w.checks, [])

    def test_never_counts_for_english(self):
        en = self.e.writer(flow.State())
        en.state.set = "words"
        self.write(en)
        de = self.german()
        for _ in range(2):
            self.write(de)
        rows = self.e.rec.list()
        self.assertEqual(sorted(r[3] for r in rows), ["de", "de", "en"])
        en.load_coverage()
        self.assertEqual(sum(v[0] for v in en.cov.chars.values()), len(rows[0][4].replace(" ", "")) if rows[0][3] == "en" else
                         sum(len(r[4].replace(" ", "")) for r in rows if r[3] == "en"))
        de.load_coverage()
        self.assertEqual(sum(v[0] for v in de.cov.chars.values()), sum(len(r[4].replace(" ", "")) for r in rows if r[3] == "de"))
        # adaptation: English has one new sample, German none to learn into
        self.assertEqual(self.e.cli.plan("en")["new"], 1)

    def test_coverage_has_the_german_characters(self):
        w = self.german(set="letters")
        seen = []
        for _ in range(8):
            seen.append(w.prompt.text)
            self.write(w)
        w.load_coverage()
        for c in set("".join(seen)):
            self.assertEqual(w.cov.count(c), "".join(seen).count(c), c)
        self.assertTrue(set("äöüß") <= set(c for g in pages_groups("de") for c in g[1]))
        self.assertFalse(set("äöüß") & set(c for g in pages_groups("en") for c in g[1]))
        self.assertTrue(all(v[1] == 0 for v in w.cov.chars.values()))     # no reading: nothing read wrong

    def test_switching_language_keeps_each(self):
        st = flow.State(os.path.join(str(self.e.dir), "state.json"))
        st.set = "words"
        w = self.e.writer(st)
        self.write(w)
        en_used, en_prompt = dict(st.used), w.prompt
        self.assertTrue(en_used["words"])
        self.assertEqual(w.set_lang("de").lang, "de")
        self.assertEqual((st.used, st.lang), ({}, "de"))             # German's round starts empty
        self.write(w)
        de_used, de_prompt = dict(st.used), w.prompt
        self.assertEqual(w.cov.chars and True, True)
        w.set_lang("en")
        self.assertEqual((st.used, w.prompt), (en_used, en_prompt))   # English as it was
        w.set_lang("de")
        self.assertEqual((st.used, w.prompt), (de_used, de_prompt))
        # remembered: a new start finds the language and each round
        again = flow.State(st.path)
        self.assertEqual((again.lang, again.used, again.langs["en"]["used"]), ("de", de_used, en_used))

    def test_a_state_from_before_the_languages_is_english(self):
        path = os.path.join(str(self.e.dir), "old.json")
        with open(path, "w") as f:
            json.dump({"set": "words", "used": {"words": ["quiet"]}, "current": ["words", "garden"], "best_used": {"words": ["jump"]}}, f)
        st = flow.State(path)
        self.assertEqual((st.lang, st.used, st.current, st.best_used), ("en", {"words": ["quiet"]}, ("words", "garden"), {"words": ["jump"]}))
        st.lang = "de"
        self.assertEqual((st.used, st.current), ({}, None))

    def test_each_writer_chooses_for_themselves(self):
        owner = flow.State(os.path.join(str(self.e.dir), "o.json"))
        guest = flow.State(os.path.join(str(self.e.dir), "g.json"))
        owner.lang = "de"
        owner.save()
        guest.save()
        self.assertEqual((flow.State(owner.path).lang, flow.State(guest.path).lang), ("de", "en"))

    def test_own_words_per_language(self):
        P.save_own(["Grünewald"], lang="de")
        P.save_own(["Greenwood"])
        self.assertEqual(P.load("de")[P.OWN][0].text, "Grünewald")
        self.assertEqual(P.load("en")[P.OWN][0].text, "Greenwood")
        self.assertEqual(os.path.basename(P.own_words_path("en")), "words.txt")
        self.assertNotEqual(P.own_words_path("de"), P.own_words_path("en"))

    def test_contribution_of_shipped_german_prompts(self):
        self.e.cli.donation_start("CC0-1.0")
        w = self.german()
        w.state.donating = True
        sh, _ = self.write(w)
        self.assertTrue(sh.donated_id)
        out = self.e.dir / "donation.jsonl"
        self.e.cli.donation_write(str(out))
        rows = [json.loads(x) for x in out.read_text().splitlines()]
        self.assertEqual([(r["lang"], r["text"], r["spans_source"]) for r in rows], [("de", sh.prompt.text, "inferred")])
        self.assertNotIn("reading", rows[0])
        P.save_own(["Grünewald"], lang="de")
        w.reload_sets()
        w.choose_set(P.OWN)
        own, _ = self.write(w)                                       # an own word: kept, never contributed
        self.assertEqual((own.status, own.donated_id), ("kept", None))
        self.assertEqual(self.e.cli.donation()[1], 1)

    def test_letters_learn_from_german_characters(self):
        """Autograph takes the person's German samples too: a character written alone counts"""
        w = self.german(set="letters")
        n = 0
        while n < 3:
            if w.prompt.text == "ä":
                self.write(w)
                n += 1
            else:
                w.shown = None              # (Skip would take the sample shown back)
                w.skip()
        self.assertEqual(self.e.cli.letters()["chars"].get("ä", (0, 0))[0], 3)

    def test_deleting_and_redo(self):
        w = self.german()
        sh, _ = self.write(w)
        w.delete(sh.sample_id)
        self.assertEqual(self.e.rec.list(), [])
        sh, _ = self.write(w)
        w.redo()
        self.assertEqual(self.e.rec.list(), [])
        self.assertEqual(w.prompt, sh.prompt)


def pages_groups(lang):
    try:
        from glassine_hwsamples import pages
    except ImportError:
        return (("Small letters", "abcdefghijklmnopqrstuvwxyz" + ("äöüß" if lang == "de" else "")),)
    return pages.groups(lang)


class Writing(Case):
    def test_kept_sample_exact_and_unaltered(self):
        st = flow.State()
        st.set = "words"
        w = self.e.writer(st)
        first = w.prompt
        sh, strokes = self.write(w)
        self.assertEqual((sh.status, sh.exact), ("kept", True))
        self.assertNotEqual(w.prompt, first)                    # the next prompt is up
        smp = self.e.rec.sample(sh.sample_id)
        self.assertEqual((smp["source"], smp["spans_source"], smp["text"]), ("prompted", "exact", first.text))
        self.assertEqual(len(smp["spans"]), len(first.text))
        self.assertEqual(smp["units"], {"xy": "device", "per_mm": 6.2})
        self.assertEqual(smp["area"], {"box": [0, 0, 702, 300], "line": 96, "orientation": 0})
        self.assertEqual([r["text"] for r in smp["reading"]], [r[0] for r in sh.reading])
        t0 = strokes[0][0][2]
        for q, got in zip(strokes, smp["strokes"]):
            self.assertEqual(len(q), len(got))
            for p, g in zip(q, got):
                self.assertEqual(g[0:2], list(p[0:2]))
                self.assertEqual(g[2], round((p[2] - t0) / 1000, 6))
                self.assertEqual(g[3:], list(p[3:]))
        self.assertEqual(w.counts(), (1, 1))

    def test_check_failed_kept_only_when_confirmed(self):
        w = self.e.writer()
        first = w.prompt
        sh, _ = self.write(w, fit_ok=0.99)
        self.assertEqual(sh.status, "check")
        self.assertEqual(w.prompt, first)                        # not moved on
        self.assertEqual(self.e.cli.samples(), [])
        w.keep_anyway()
        self.assertEqual(sh.status, "kept")
        self.assertFalse(sh.exact)
        self.assertEqual(self.e.rec.sample(sh.sample_id)["spans_source"], "inferred")
        self.assertNotEqual(w.prompt, first)

    def test_written_again_replaces_only_once_kept(self):
        """spec 003 FR-033 in the session: the new ink to the old sample's text, marked as the old
        one was written; a failed check keeps nothing and the old one stays; once kept the old one
        is deleted. The prompt on screen stays"""
        w = self.e.writer()
        w.best = {"step": "quick", "pair": "00112233aabbccdd", "n": 0, "chars": []}
        w.prompt = P.Prompt("garden", "words", "en", written="quick", pair="00112233aabbccdd")
        sh, _ = self.write(w, fit_ok=0)
        old_id = sh.sample_id
        old = self.e.rec.sample(old_id)
        w.best, w.prompt = None, w.next_prompt()
        shown, before = w.prompt, w.shown
        area = (0, 0, 702, 300, 96, 0)
        self.e.rec.close()
        self.e.env["GLASSINE_HANDWRITING_FIT_OK"] = "0.99"
        new = w.rewrite(old_id, old, ink(self.rng, n=6), "device:6.2", area)
        self.assertEqual(new.status, "check")
        self.assertIsNone(new.sample_id)
        self.assertEqual([r[0] for r in self.e.cli.samples()], [old_id])
        self.assertEqual(self.e.rec.sample(old_id), old)            # as it was
        self.e.rec.close()
        self.e.env["GLASSINE_HANDWRITING_FIT_OK"] = "0"
        new = w.rewrite(old_id, old, ink(self.rng, n=6), "device:6.2", area)
        self.assertEqual(new.status, "kept")
        self.assertEqual([r[0] for r in self.e.cli.samples()], [new.sample_id])
        got = self.e.rec.sample(new.sample_id)
        for f in ("text", "lang", "source", "written", "pair"):
            self.assertEqual(got[f], old[f], f)
        self.assertNotEqual(got["strokes"], old["strokes"])
        self.assertEqual(self.e.rec.marked(), {new.sample_id: ("quick", "00112233aabbccdd")})
        self.assertIs(w.prompt, shown)
        self.assertIs(w.shown, before)

    def test_written_again_keeps_the_ways_marks(self):
        """FR-033: the old sample's marks on a character's ways (way-out, favourite) go to the
        new sample; its own out mark goes with it"""
        w = self.e.writer()
        w.prompt = P.Prompt("garden", "words", "en")
        sh, _ = self.write(w, fit_ok=0)
        old_id = sh.sample_id
        old = self.e.rec.sample(old_id)
        self.e.cli.letters_mark("way-out", "g", [old_id])
        self.e.cli.letters_mark("favourite", "d", [old_id])
        self.e.cli.letters_mark("out", "n", [old_id])
        self.e.rec.close()
        new = w.rewrite(old_id, old, ink(self.rng, n=6), "device:6.2", (0, 0, 702, 300, 96, 0))
        self.assertEqual(new.status, "kept")
        self.assertEqual(sorted(self.e.cli.letters_marks()), [(new.sample_id, "d", "favourite"),
                                                             (new.sample_id, "g", "way-out")])

    def test_redo_skip_discard_delete(self):
        w = self.e.writer()
        p1 = w.prompt
        self.write(w)
        self.assertEqual(len(self.e.cli.samples()), 1)
        self.assertEqual(w.redo(), p1)                             # back to the same prompt
        self.assertEqual(self.e.cli.samples(), [])
        self.write(w)
        p2 = w.prompt
        w.discard()
        self.assertEqual(self.e.cli.samples(), [])
        self.assertEqual(w.prompt, p2)
        self.assertNotIn(p1.text, w.state.used.get(p1.set, []))   # may come again
        w.skip()                                                   # nothing written: next prompt
        self.assertEqual(self.e.cli.samples(), [])
        self.assertIn(p2.text, w.state.used[p2.set])
        sh, _ = self.write(w, fit_ok=0.99)                        # failed check, then Skip
        self.assertEqual(sh.status, "check")
        w.skip()
        self.assertEqual(self.e.cli.samples(), [])
        sh, _ = self.write(w, fit_ok=0)
        sid = sh.sample_id
        self.write(w)
        self.assertEqual(len(self.e.cli.samples()), 2)
        self.e.cli.delete(sid)                                     # later, in the sample view
        self.assertEqual([r[0] for r in self.e.cli.samples()], [w.shown.sample_id])
        self.assertEqual(self.e.cli.erase(), 1)
        self.assertEqual(self.e.cli.samples(), [])

    def test_next_shows_the_next_prompt_before_the_reading(self):
        """Next takes the prompt (the next one is up at once); the reading follows with it"""
        w = self.e.writer()
        p1 = w.prompt
        self.assertEqual(w.take(), p1)
        p2 = w.prompt
        self.assertNotEqual(p2, p1)
        self.assertIn(p1.text, w.state.used[p1.set])
        strokes = ink(self.rng, n=max(3, len(p1.text)))
        sh = w.submit(strokes, "device:6.2", (0, 0, 702, 300, 96, 0), p1)
        self.assertEqual((sh.status, sh.prompt), ("kept", p1))
        self.assertEqual(self.e.rec.sample(sh.sample_id)["text"], p1.text)
        self.assertEqual(w.prompt, p2)                             # not moved on a second time
        self.assertEqual(w.redo(), p1)                             # Redo brings the taken one back
        self.assertEqual(self.e.cli.samples(), [])
        # a failed check: the next prompt stays up, Keep it and Skip don't move on again
        p = w.take()
        nxt = w.prompt
        sh = self.write_to(w, p, fit_ok=0.99)
        self.assertEqual(sh.status, "check")
        self.assertEqual(w.prompt, nxt)
        w.keep_anyway()
        self.assertEqual((sh.status, w.prompt), ("kept", nxt))
        p = w.take()
        nxt = w.prompt
        self.assertEqual(self.write_to(w, p, fit_ok=0.99).status, "check")
        w.skip()
        self.assertEqual(w.prompt, nxt)
        p = w.take()
        nxt = w.prompt
        self.assertEqual(self.write_to(w, p, fit_ok=0.99).status, "check")
        w.discard()
        self.assertEqual(w.prompt, nxt)
        self.assertNotIn(p.text, w.state.used.get(p.set, []))     # may come again

    def test_failed_checks_wait_their_turn(self):
        """a failed check stays shown while later samples are read, until the person acts;
        two of them show one after the other"""
        w = self.e.writer()
        p1 = w.take()
        sh1 = self.write_to(w, p1, fit_ok=0.99)
        p2 = w.take()
        sh2 = self.write_to(w, p2, fit_ok=0)                       # kept, read after it
        self.assertEqual((sh1.status, sh2.status), ("check", "kept"))
        self.assertIs(w.shown, sh1)
        p3 = w.take()
        sh3 = self.write_to(w, p3, fit_ok=0.99)
        self.assertIs(w.shown, sh1)
        w.skip()
        self.assertIs(w.shown, sh3)                                # the next one waiting
        w.keep_anyway()
        self.assertEqual(sh3.status, "kept")
        self.assertIs(w.shown, sh3)
        self.assertEqual(w.checks, [])
        self.assertEqual(len(self.e.cli.samples()), 2)

    def test_resumes_its_place(self):
        st = flow.State()
        st.set = "sentences"
        w = self.e.writer(st)
        self.write(w)
        here = w.prompt
        w2 = self.e.writer(flow.State())
        self.assertEqual(w2.prompt, here)
        self.assertEqual(w2.state.set, "sentences")
        self.assertEqual(w2.state.used, w.state.used)

    def test_coverage_from_samples(self):
        st = flow.State()
        st.set = "letters"
        w = self.e.writer(st)
        texts = []
        for _ in range(3):
            texts.append(w.prompt.text)
            self.write(w)
        w2 = self.e.writer(flow.State())         # a new start: from the listing alone
        cov = w2.load_coverage()
        self.assertEqual(sum(cov.count(c) for c in texts), 3)
        self.assertEqual(len(w2.counted), 3)
        rows = self.e.rec.list()
        self.assertEqual([r[0] for r in rows], [r[0] for r in self.e.cli.samples()])
        self.assertEqual([r[4] for r in rows], texts)
        self.assertTrue(all(r[2] == "prompted" and r[3] == "en" and r[5] is not None for r in rows))

    def test_coverage_follows_the_listing(self):
        """the coverage counts each sample once: those kept here, those in a listing, and
        drops those taken back or deleted elsewhere"""
        st = flow.State()
        st.set = "letters"
        w = self.e.writer(st)
        texts = []
        for _ in range(4):
            texts.append(w.prompt.text)
            self.write(w)
        total = lambda cov: sum(n for n, _ in cov.chars.values())
        self.assertEqual(total(w.cov), 4)
        w.load_coverage()                                          # nothing counted twice
        self.assertEqual(total(w.cov), 4)
        ids = self.e.rec.sample_ids()
        self.e.cli.delete(ids[0])                                  # deleted elsewhere
        w.load_coverage()
        self.assertEqual(total(w.cov), 3)
        p = w.prompt
        self.write(w)
        w.redo()                                                   # taken back
        self.assertEqual(w.prompt, p)
        self.assertEqual(total(w.cov), 3)
        w.load_coverage()
        self.assertEqual(total(w.cov), 3)
        w.forgotten()
        self.assertEqual(total(w.cov), 0)
        self.assertEqual(w.cov.pairs, {})


class Donation(Case):
    def test_rules(self):
        P.save_own(["Grünewald"])
        st = flow.State()
        st.set = "words"
        w = self.e.writer(st)
        self.write(w)                                              # donating off: nothing donated
        self.assertEqual(self.e.cli.donation()[:2], (None, 0))
        self.e.cli.donation_start("CC-BY-4.0")
        w.state.donating = True
        sh, _ = self.write(w)                                      # a shipped prompt: donated
        self.assertTrue(sh.donated_id)
        self.assertEqual(sh.donated_id, sh.sample_id)
        self.assertEqual(self.e.cli.donation()[:2], ("CC-BY-4.0", 1))
        donor = self.e.cli.donation()[2]
        self.assertRegex(donor, "^[0-9a-f-]{36}$")                 # a donor ID, made at the start
        self.assertNotEqual(self.e.cli.donor_new(), donor)
        self.assertNotEqual(self.e.cli.donation()[2], donor)
        w.reload_sets()
        w.choose_set(P.OWN)
        self.assertEqual(w.prompt.text, "Grünewald")
        own, _ = self.write(w)                                     # the own list: not donated
        self.assertEqual((own.status, own.donated_id), ("kept", None))
        self.assertEqual(self.e.cli.donation()[1], 1)
        w.choose_set("words")
        gone, _ = self.write(w)
        self.assertEqual(self.e.cli.donation()[1], 2)
        w.discard()                                                # Discard takes back both
        self.assertEqual(self.e.cli.donation()[1], 1)
        self.assertNotIn(gone.sample_id, [r[0] for r in self.e.cli.samples()])
        self.e.cli.donation_add(own.sample_id)                     # one by one, by the person
        self.assertEqual(self.e.cli.donation()[1], 2)
        out = self.e.dir / "donation.jsonl"
        self.e.cli.donation_write(str(out))
        rows = [json.loads(x) for x in out.read_text().splitlines()]
        self.assertEqual([r["text"] for r in rows], [sh.prompt.text, "Grünewald"])
        for r in rows:
            self.assertEqual(r["licence"], "CC-BY-4.0")
            for k in ("client", "time", "confirmed", "device", "app", "id", "user", "host"):
                self.assertNotIn(k, r)
            self.assertNotIn(APP_ID, json.dumps(r))
            self.assertEqual(min(p[2] for q in r["strokes"] for p in q), 0)
        n = len(self.e.cli.samples())
        self.e.cli.donation_erase()                                # never touches the samples
        self.assertEqual(len(self.e.cli.samples()), n)
        w.state.donating = False
        self.write(w)
        self.assertEqual(self.e.cli.donation()[:2], (None, 0))

    def test_earlier_offer(self):
        """prompted samples kept before donating was on: offered for the donation, reviewed,
        any left out; own-list and everyday samples never in the offer"""
        P.save_own(["Grünewald"])
        st = flow.State()
        st.set = "words"
        w = self.e.writer(st)
        before = [self.write(w)[0] for _ in range(3)]               # shipped prompts, donating off
        w.reload_sets()
        w.choose_set(P.OWN)
        own, _ = self.write(w)                                     # the own list
        r = self.e.rec
        r.write(flow.SESSION, "en", "em", None, ink(self.rng, n=4))
        every = r.ask("confirm", flow.SESSION, "corrected", "tabby")   # an everyday sample
        r.end(flow.SESSION)
        self.assertEqual(every[0], "ok", every)
        self.assertEqual(self.e.cli.donation()[:2], (None, 0))
        self.e.cli.donation_start("CC0-1.0")
        offer = self.e.cli.donation_earlier()
        self.assertEqual([o[0] for o in offer], [sh.sample_id for sh in before])
        self.assertEqual([o[2] for o in offer], [sh.prompt.text for sh in before])
        self.assertNotIn(own.sample_id, [o[0] for o in offer])
        self.assertEqual(self.e.cli.donation()[1], 0)              # nothing added by itself
        keep = [o[0] for o in offer if o[0] != before[1].sample_id]   # one left out
        self.assertEqual(self.e.cli.donation_add_all(keep), 2)
        self.assertEqual(self.e.cli.donation()[1], 2)
        self.assertEqual([o[0] for o in self.e.cli.donation_earlier()], [before[1].sample_id])  # the offer stays
        self.e.cli.donation_add(keep[0])                           # once only
        self.assertEqual(self.e.cli.donation()[1], 2)
        w.state.donating = True
        w.choose_set("words")
        now, _ = self.write(w)                                     # donated while on: not offered
        self.assertTrue(now.donated_id)
        self.assertEqual([o[0] for o in self.e.cli.donation_earlier()], [before[1].sample_id])
        self.e.cli.donation_erase()                                # a new donation offers them again
        self.e.cli.donation_start("CC0-1.0")
        self.assertEqual(len(self.e.cli.donation_earlier()), 4)

    def test_learning_off_still_donates(self):
        self.e.cli.run("learning", "off")
        self.e.cli.donation_start("CC0-1.0")
        st = flow.State()
        st.donating = True
        st.set = "pangrams"
        w = self.e.writer(st)
        sh, _ = self.write(w)
        self.assertEqual((sh.status, sh.sample_id, sh.why), ("kept", None, "learning"))
        self.assertEqual(self.e.cli.donation()[1], 1)
        self.assertEqual(self.e.cli.samples(), [])
        w.discard()
        self.assertEqual(self.e.cli.donation()[1], 0)


class Files(Case):
    def test_export_import_round_trip(self):
        w = self.e.writer()
        for _ in range(4):
            self.write(w)
        before = {i: self.e.rec.sample(i) for i, _, _ in self.e.cli.samples()}
        out = str(self.e.dir / "export.jsonl")
        self.e.cli.export(out)
        self.assertEqual(self.e.cli.erase(), 4)
        self.assertEqual(self.e.cli.import_(out), 4)
        after = {i: self.e.rec.sample(i) for i, _, _ in self.e.cli.samples()}
        self.assertEqual(before, after)

    def test_adaptation_plan_and_request(self):
        plan = self.e.cli.plan()
        self.assertEqual((plan["train"], plan["held"], plan["new"], plan["charging"]), (0, 0, 0, True))
        w = self.e.writer()
        for _ in range(3):
            self.write(w)
        self.assertEqual(self.e.cli.plan()["new"], 3)
        lines = []
        last = self.e.cli.adapt(on_line=lambda k, f: lines.append(k))
        self.assertEqual(last[0], "skip")
        self.assertEqual(last[1][0], "too-few")
        self.assertEqual(lines[0], "plan")
        self.assertEqual(self.e.cli.adaptations(), {"current": None, "previous": None})


class YourHandwriting(Case):
    """spec 003 FR-001 to FR-005: careful and quick samples, pairs, Which one is nicer?"""

    def best_write(self, w):
        p = w.take()
        sh = self.write_to(w, p, fit_ok=0)
        self.assertEqual(sh.status, "kept")
        return p, sh

    def test_careful_quick_and_pairs(self):
        w = self.e.writer()
        w.start_best()
        written = [self.best_write(w) for _ in range(4)]      # careful, careful, quick, its careful half
        steps = [p.written for p, _ in written]
        self.assertEqual(steps, ["careful", "careful", "quick", "careful"])
        quick, half = written[2], written[3]
        self.assertEqual(quick[0].text, half[0].text)          # the same word again, slowly
        self.assertTrue(quick[0].pair and quick[0].pair == half[0].pair)
        self.assertFalse(written[0][0].pair)
        marked = self.e.rec.marked()
        self.assertEqual({sh.sample_id: (p.written, p.pair) for p, sh in written}, marked)
        smp = self.e.rec.sample(quick[1].sample_id)
        self.assertEqual((smp["written"], smp["pair"]), ("quick", quick[0].pair))
        self.assertEqual(len(self.e.cli.samples()), 4)          # also ordinary samples (FR-005)
        w.stop_best()
        p, sh = self.best_write(w)
        self.assertFalse(p.written or p.pair)
        self.assertNotIn(sh.sample_id, self.e.rec.marked())

    def test_redo_of_the_quick_one(self):
        w = self.e.writer()
        w.start_best()
        for _ in range(2):
            self.best_write(w)
        quick_p, quick = self.best_write(w)
        self.assertEqual(w.best["step"], "pair")
        again = w.redo_quick()
        self.assertEqual((again.text, again.written), (quick_p.text, "quick"))
        self.assertNotEqual(again.pair, quick_p.pair)          # a new pair
        self.assertNotIn(quick.sample_id, [r[0] for r in self.e.cli.samples()])

    def test_which_one_is_nicer(self):
        st = flow.State()
        st.set = "words"
        w = self.e.writer(st)
        for _ in range(6):
            self.write(w, fit_ok=0)
        rows = [(r[0], r[1], r[4]) for r in self.e.rec.list()]
        cands = flow.pick_candidates(rows, [], random.Random(1))
        self.assertTrue(cands)
        for ch, places in cands:
            self.assertGreaterEqual(len({sid for sid, _ in places}), 2)
            for sid, k in places:
                self.assertEqual(next(r[2] for r in rows if r[0] == sid)[k], ch)
        pk = flow.load_pick(self.e.rec, rows, [], random.Random(1))
        self.assertIsNotNone(pk)
        (a, sa, ka), (b, sb, kb) = pk["a"], pk["b"]
        self.assertNotEqual(a, b)
        smp = self.e.rec.sample(a)
        self.assertEqual(sa, [smp["strokes"][i] for i in smp["spans"][ka]])
        self.e.rec.prefer(a, b, ka, kb)
        prefs = self.e.rec.preferences()
        self.assertEqual(prefs, [(a, b, ka, kb)])
        # a character already picked comes after the ones not picked yet
        again = flow.pick_candidates(rows, prefs * 3, random.Random(1))
        self.assertEqual(again[-1][0], pk["char"])
        # deleting either sample takes the preference with it
        self.e.rec.forget(b)
        self.assertEqual(self.e.rec.preferences(), [])
        self.assertIsNone(flow.load_pick(self.e.rec, rows[:1], []))

    def test_introduction_once(self):
        st = flow.State()
        self.assertTrue(flow.needs_intro(st, 0))
        st.introduced = True
        self.assertFalse(flow.needs_intro(st, 0))
        old = flow.State()                                     # a store with samples from before
        old.introduced = False
        self.assertFalse(flow.needs_intro(old, 12))
        self.assertTrue(flow.State().introduced)               # saved: never asked again


class DamagedModel(Case):
    """a letter model with damaged entries (bytes that aren't UTF-8, a line that isn't JSON, a
    character that isn't one) still reads: the app gets its text, the preview leaves those
    entries out with a warning and keeps the rest"""

    def test_left_out_rest_kept(self):
        from glassine_hwsamples import fontview
        import contextlib
        import io
        good = {"format": "glassine-handwriting-letters", "version": 1}
        lines = [json.dumps(good).encode(),
                 b'{"spacing":{"letter":0.3,"word":1.2,"pairs":[["\xfc\x83\x80\xb0","a",0.3,3,null],'
                 b'["a","b",0.3,3,0.9]],"reach":[["\xed\xa0\x80",0.5,0.5,3,3],["a",0.5,0.5,3,3]]}}',
                 b'{"char": not json',
                 b'{"char":"\xff","variants":[]}',
                 b'{"char":"a","samples":3,"covered":true,"variants":[],"rules":[{"prev":"\xfe","variant":0}]}',
                 b'{"joined":"a\xc0","variant":{}}']
        f = self.e.dir / "model.bin"
        f.write_bytes(b"\n".join(lines) + b"\n")
        cli = client.Cli(binary="cat", env=dict(os.environ))
        cli.argv = lambda *a: ["cat", str(f)]
        text = cli.run("letters", "show")                     # no decoding error
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            m = fontview.parse(text)
        self.assertEqual(list(m["chars"]), ["a"])
        self.assertEqual(m["chars"]["a"]["rules"], [])
        self.assertEqual([p[:2] for p in m["spacing"]["pairs"]], [["a", "b"]])
        self.assertEqual([r[0] for r in m["spacing"]["reach"]], ["a"])
        self.assertNotIn("joined", m)
        self.assertGreaterEqual(err.getvalue().count("isn't valid, left out"), 5)
        self.assertNotIn("\ufffd", err.getvalue())


class FontPreview(Case):
    """spec 003 FR-010: the preview shows what shaping shows, with neighbour rules (FR-038) and
    joined pairs (FR-039): the same glyphs (each letter's variant, each pair as one) at the
    same pen positions as hb-shape on the font built from the same model"""

    def test_preview_matches_shaping(self):
        if not shutil.which("hb-shape"):
            self.skipTest("no hb-shape")
        from glassine_hwsamples import fontview
        sys.path.insert(0, str(ROOT.parent / "recognizer" / "tests"))
        import test_letters as TL
        rnd = random.Random(71)
        ss = TL.alphabet_samples(seed=71, per=3)
        ss += [TL.sample("lo", rnd, styles={"o": 1}) for _ in range(8)]
        ss += [TL.sample("zxo", rnd) for _ in range(8)]
        ss += [TL.joined(TL.sample("th", rnd), [0]) for _ in range(5)]
        ss += [TL.spaced_sample(w, rnd) for w in ("hot", "oh to", "tot") * 3]
        model = self.preview(ss, ("lo lot the lot", "hello world lo", "othello lolo th", "the 'lot' Q", "Theo hath lots"))
        self.assertIn("th", fontview.joined_pairs(model))
        self.assertTrue(any(r.get("prev") == "l" for r in model["chars"]["o"].get("rules", [])))

    def test_preview_matches_shaping_in_context(self):
        """with the context rules (FR-046, on by default): an o between a b and a d its own way,
        the same in the preview as in shaping"""
        if not shutil.which("hb-shape"):
            self.skipTest("no hb-shape")
        sys.path.insert(0, str(ROOT.parent / "recognizer" / "tests"))
        import test_letters as TL
        rnd = random.Random(73)
        ss = TL.alphabet_samples(seed=73, per=3)
        ss += [TL.sample("bod", rnd, styles={"o": 1}) for _ in range(6)]
        ss += [TL.sample("bo", rnd) for _ in range(8)] + [TL.sample("od", rnd) for _ in range(8)]
        model = self.preview(ss, ("bod", "a bod bo od", "bodbod", "lo bod"))
        self.assertTrue(any("prev" in r and "next" in r for r in model["chars"]["o"].get("rules", [])))

    def preview(self, ss, texts):
        from glassine_hwsamples import fontview
        sys.path.insert(0, str(ROOT.parent / "recognizer" / "tests"))
        import test_letters as TL
        f = self.e.dir / "in.jsonl"
        f.write_text("\n".join([json.dumps({"format": "glassine-handwriting-export", "version": 1})] +
                               [json.dumps({"sample": s, "client": APP_ID, "confirmed": 1700000000 + i,
                                            "source": "prompted"}) for i, s in enumerate(ss)]) + "\n")
        self.e.cli.run("samples", "import", str(f))
        self.e.cli.run("letters", "build", "-r")
        text = self.e.cli.letters_model()
        model = fontview.parse(text)
        ttf = self.e.dir / "preview.ttf"
        self.e.cli.run("font", "build", "-n", "Preview", str(ttf))
        gl, view = TL.font_glyphs(text), fontview.font_view(model)
        for t in texts:
            sh = json.loads(subprocess.run(["hb-shape", "--no-glyph-names", "--output-format=json", str(ttf), t],
                                           capture_output=True, text=True, check=True).stdout)
            got = []
            for g in sh:
                k = gl.get(g["g"], ("missing",))
                if k[0] == "step":
                    got.append(("letter", k[1], fontview.slots(view["chars"][k[1]])[k[2]]))
                elif k[0] == "variant":
                    got.append(("letter", k[1], k[2]))
                elif k[0] == "joined":
                    got.append(("joined", k[1], None))
                else:
                    got.append((k[0],))
            want = [g if g[0] in ("letter", "joined") else (g[0],) for g in fontview.glyphs(model, t)]
            self.assertEqual(got, want, t)
            if ("missing",) in want:
                continue                # another font sets those: no positions to compare
            xs, x = [], 0
            for g in sh:
                xs.append(x + g["dx"])
                x += g["ax"]
            lay = fontview.layout(model, t)
            self.assertEqual(len(lay), len(xs))
            for (c, _, lx, _, _), hx in zip(lay, xs):
                self.assertAlmostEqual(lx * fontview.XH, hx, delta=1.01, msg=(t, c))
        return model


class Alphabet(Case):
    """spec 003 FR-047, FR-048: the alphabet holds every character Autograph can draw, grouped; the
    write-along text replaces the preview's sentence"""

    def test_groups(self):
        from glassine_hwsamples import fontview as FV
        gs = {g[0]: g[3] for g in FV.alphabet()}
        self.assertEqual([g[0] for g in FV.alphabet()], ["lower", "upper", "german", "digits", "punct", "symbols"])
        self.assertEqual(gs["german"], list("äöüÄÖÜß"))
        self.assertEqual(len(gs["lower"]), 26)
        self.assertEqual(len(gs["digits"]), 10)
        for c in "€§°„“”–—…¿¡@#%&":
            self.assertTrue(any(c in g for g in gs.values()), c)
        # a character only the base or the letter model has (é, ł) is in More letters, once
        more = {g[0]: g[3] for g in FV.alphabet({"chars": {"é": {}}, "base": {"ł": {}, "a": {}}})}["accents"]
        self.assertEqual(more, ["é", "ł"])
        # no space, no control character, none twice
        allc = [c for g in FV.alphabet() for c in g[3]]
        self.assertEqual(len(allc), len(set(allc)))
        self.assertFalse(any(c.isspace() for c in allc))
        self.assertEqual(FV.main_chars(), [c for g in FV.alphabet() if g[0] != FV.EXTRA for c in g[3]])

    def test_along_text(self):
        from glassine_hwsamples import fontview as FV
        self.assertEqual(FV.along_shown(""), FV.PREVIEW)
        self.assertEqual(FV.along_shown(None), FV.PREVIEW)
        self.assertEqual(FV.along_shown("  Grüße   aus Köln "), "Grüße aus Köln")
        long = FV.along_shown("w" * 200)
        self.assertEqual(len(long), FV.ALONG_MAX + 1)
        self.assertTrue(long.endswith("…"))

    def test_screens(self):
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from glassine_hwsamples import fontview as FV, pages, ui
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK or glassine_ui: %s" % e)
        import cairo
        u = ui.demo("font.current")
        self.assertFalse(u.alpha)
        self.assertTrue(ui.along_page(u))
        self.assertIs(ui.parts(u)[0], pages.along_top)
        # Alphabet · n of m, no keys on the page itself, one tap to the alphabet
        size = (702, 936)
        hits = ui.paint(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)), u, *size)
        self.assertIn(u.open_alphabet, [h[4] for h in hits.boxes] + [getattr(h[4], "__func__", None) for h in hits.boxes])
        u.open_alphabet()
        self.assertTrue(u.alpha)
        self.assertFalse(ui.along_page(u))
        self.assertEqual(u.alpha_group_id(), "lower")
        u.set_alpha_group("accents")
        self.assertEqual(u.alpha_group_id(), "accents")
        # a character opens inside the alphabet, in its own group
        u.open_alphabet("ü")
        self.assertEqual((u.alpha_group, u.sheet["char"]), ("german", "ü"))
        u.close_alphabet()
        self.assertFalse(u.alpha)
        self.assertIsNone(u.sheet)
        # leaving the page forgets the written text
        u.along_text = "hello"
        u.go("learn")
        self.assertEqual(u.along_text, "")
        # the preview shows the text where the sample sentence was
        u = ui.demo("font.along")
        self.assertEqual(FV.along_shown(u.along_text), "Grüße aus Köln")

    def test_demo_alphabet(self):
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from glassine_hwsamples import ui
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK or glassine_ui: %s" % e)
        for s, gid in (("alphabet.lower", "lower"), ("alphabet.german", "german"), ("alphabet.punct", "punct"),
                       ("alphabet.more", "accents")):
            u = ui.demo(s)
            self.assertTrue(u.alpha, s)
            self.assertEqual(u.alpha_group_id(), gid)


class PagesBase(Case):
    """the UI object on a real recognizer (no window; needs GTK and glassine_ui)"""

    def setUp(self):
        Case.setUp(self)
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from gi.repository import GLib
            from glassine_hwsamples import ui
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK or glassine_ui: %s" % e)
        self.GLib, self.U = GLib, ui
        os.environ["GLASSINE_HANDWRITING_BIN"] = BIN
        client.BIN = BIN

    def settle(self, u, cond=lambda: True, limit=60):
        """runs the main loop until the worker is idle and cond() holds"""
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
        u = self.U.UI(lambda: None)
        u.rec.close()
        u.rec, u.cli = self.e.rec, self.e.cli
        u.writer = flow.Writer(u.rec, u.cli, u.state)
        u.refresh()
        self.settle(u, lambda: u.loaded)
        return u

    def submit(self, u):
        p = u.writer.take()
        u.submit(ink(self.rng, n=max(3, len(p.text))), "device:6.2", (0, 0, 702, 300, 96, 0), p)
        self.settle(u)
        return u.writer.shown


class Pages(PagesBase):
    """the UI object on a real recognizer (no window): the first start, Your best, Which one
    is nicer?, deleting from the samples and the donation (needs GTK and glassine_ui)"""

    def test_first_start_and_decline(self):
        u = self.make()
        self.assertEqual(u.page, "home")                       # the app opens on home (spec 011); the introduction is classic's
        u.open_classic()
        self.assertEqual((u.page, u.wstep), ("wizard", "w-welcome"))
        u.wizard_next()
        self.assertEqual(u.wstep, "w-try")
        sh = self.submit(u)                                   # Try one: an ordinary prompted sample
        self.assertTrue(u.tried and sh.status == "kept")
        self.assertEqual(self.e.rec.sample(sh.sample_id)["source"], "prompted")
        for step in ("w-private", "w-learning", "w-share"):
            u.wizard_next()
            self.assertEqual(u.wstep, step)
        u.wizard_decline()                                    # Not now: no licence, no donor ID
        self.settle(u)
        self.assertEqual(u.wstep, "w-ready")
        self.assertEqual(self.e.cli.donation()[0], None)
        self.assertEqual(self.e.cli.run("donation", "donor").strip(), "-")
        u.wizard_next()
        self.assertEqual(u.page, "write")
        self.assertTrue(flow.State().introduced)
        self.assertFalse(flow.needs_intro(flow.State(), 1))

    def test_accept_then_delete_takes_both(self):
        u = self.make()
        u.wizard_to("w-licence")
        u.pick_licence("CC0-1.0")
        u.wizard_next()
        self.settle(u, lambda: u.donation[0] == "CC0-1.0")
        self.assertEqual(u.wstep, "w-ready")
        u.wizard_done()
        sh = self.submit(u)
        self.assertTrue(sh.sample_id and sh.donated_id)
        u.refresh()
        self.settle(u, lambda: sh.sample_id in u.donated)    # the grid marks it as donated
        u.delete_sample(sh.sample_id)
        self.settle(u, lambda: not u.samples)
        self.assertEqual(u.donation[1], 0)                    # gone from the donation too
        self.assertEqual(self.e.cli.donation_ids(), set())

    def test_best_and_pick(self):
        u = self.make()
        u.wizard_done()
        u.start_best()
        self.settle(u)
        self.assertEqual((u.page, u.tab), ("write", "font"))     # a part of Autograph
        kinds = []
        for _ in range(4):
            sh = self.submit(u)
            kinds.append(sh.prompt.written)
        self.assertEqual(kinds, ["careful", "careful", "quick", "careful"])
        self.assertEqual(u.careful_today(), 3)
        u.open_best()                   # back to the font page
        self.settle(u)
        self.assertEqual((u.page, u.tab, u.best), ("font", "font", "font"))
        self.assertIsNone(u.writer.best)
        u.refresh()
        self.settle(u)
        u.start_pick()
        self.settle(u, lambda: u.pick is not None)
        u.choose_pick(0)
        self.settle(u, lambda: u.prefs)
        self.assertEqual(len(self.e.rec.preferences()), 1)
        self.assertEqual(u.picks_today(), 1)

    def test_your_font(self):
        """spec 003 Scenario 3: the letters it has, the preview's variants as the font's, the
        missing ones written now, Update, an export under the person's name; Autograph over a
        base: the preview draws what the installed font draws, the base's characters too"""
        from glassine_hwsamples import fontview
        sys.path.insert(0, str(ROOT.parent / "recognizer" / "tests"))
        import test_letters as TL
        rnd = random.Random(2)
        ss = [TL.sample(t, rnd) for t in ["abcde", "fghij", "klmno"] * 3]
        ss += [TL.sample("l", rnd, styles={"l": k % 3}) for k in range(9)]
        f = self.e.dir / "in.jsonl"
        f.write_text("\n".join([json.dumps({"format": "glassine-handwriting-export", "version": 1})] +
                               [json.dumps({"sample": s, "client": APP_ID, "confirmed": 1700000000 + i,
                                            "source": "prompted"}) for i, s in enumerate(ss)]) + "\n")
        self.e.cli.run("samples", "import", str(f))
        # before any letter model: the counts are there all the same (FR-030); the empty model
        # hasn't learned them
        st = self.e.cli.letters()
        self.assertEqual(st["state"], "outdated")
        self.assertTrue(all(st["chars"][c] == (3, 0) for c in "abcdefghijk"))
        self.assertEqual(st["chars"]["l"], (12, 0))
        u = self.make()
        u.wizard_done()
        # opening the page shows the counts and offers to learn the letters; asked, they are
        # learned in the background and the font stays as it is
        u.open_font()
        self.settle(u, lambda: u.font is not None and not u.letters_loading)
        self.assertEqual(u.font["status"]["state"], "outdated")
        self.assertIsNone(u.font["model"])
        self.assertIsNone(u.letters_job)
        u.build_letters()
        self.settle(u, lambda: u.font is not None and not u.letters_job and not u.letters_loading
                    and u.font["status"]["state"] == "current")
        self.assertIsNone(u.font["status"]["font"])
        self.assertIsNotNone(u.font["model"])
        self.assertEqual(self.e.cli.letters()["chars"]["a"][0], 3)
        u.make_font()
        self.settle(u, lambda: not u.font_busy and u.font and u.font["status"]["font"])
        st, model = u.font["status"], u.font["model"]
        self.assertEqual(st["font"], ("Autograph", 1))
        self.assertEqual(st["state"], "current")
        self.assertEqual({c for c, _, ok in fontview.coverage(model) if ok}, set("abcdefghijklmno"))
        # the preview picks the variants the font's alternates pick
        cov = {c: d for c, d in model["chars"].items() if d["covered"]}
        self.assertGreaterEqual(len(cov["l"]["variants"]), 2)
        text = "llll ab lxl"
        want, prev = [], None
        for c in text:
            if c == " ":
                want.append(0)
                prev = TL.step(prev)
            elif c in cov:
                prev = TL.step(prev)
                want.append(cov[c]["slots"][prev])
            else:
                want.append(None)
                prev = None
        self.assertEqual(fontview.variants(model, text), want)
        self.assertGreater(len(set(want[:4])), 1)                 # 'llll' isn't stamped
        lay = fontview.layout(model, text)
        self.assertIsNone(lay[text.index("x")][1])            # x: the system's font
        self.assertTrue(all(lay[i][2] < lay[i + 1][2] for i in range(len(lay) - 1)))
        # the preview spaces letters as the font does: each pen position where shaping puts it
        ttf = self.e.dir / "preview-check.ttf"
        self.e.cli.run("font", "build", "-n", "Check", str(ttf))
        for text in ("lllll abcde lol", "hello kid"):
            sh = json.loads(subprocess.run(["hb-shape", "--no-glyph-names", "--output-format=json", str(ttf), text], capture_output=True,
                                           text=True, check=True).stdout)
            xs, x = [], 0
            for g in sh:
                xs.append(x + g["dx"])
                x += g["ax"]
            lay = fontview.layout(model, text)
            self.assertEqual(len(lay), len(xs))
            for (c, _, lx, _, _), hx in zip(lay, xs):
                self.assertAlmostEqual(lx * fontview.XH, hx, delta=1.01, msg=(text, c))
        # Write these now: the first missing one's sheet, on Write more, written with care
        u.write_missing()
        self.settle(u)
        self.assertEqual((u.sheet["char"], u.sheet["seg"]), ("p", "write"))
        self.assertTrue(self.U.writing(u))
        self.assertEqual((u.writer.prompt.text, u.writer.prompt.written), ("p", "careful"))
        u.close_char()
        self.settle(u, lambda: not u.relearn and not u.letters_loading)
        # Update: made again, the same name, the version counts on
        u.open_font()
        self.settle(u, lambda: u.font is not None and not u.letters_job and not u.letters_loading)
        u.make_font()
        self.settle(u, lambda: not u.font_busy and u.font["status"]["font"] == ("Autograph", 2))
        # Export: the three styles under the person's name; the installed one stays
        u.export_font()
        self.assertEqual(u.exporting, {"text": ""})
        out = Path(self.U.documents_dir()) / "Handwriting"     # (GLib keeps the first test's)
        for old in out.glob("Noteshand-*.ttf"):
            old.unlink()
        u.entry_text = lambda: "Notes hand"
        u.export_named()
        self.settle(u, lambda: not u.busy and (out / "Noteshand-Brush.ttf").exists())
        self.assertEqual(sorted(p.name for p in out.glob("*.ttf")),
                         ["Noteshand-Brush.ttf", "Noteshand-Calligraphy.ttf", "Noteshand-Regular.ttf"])
        from fontTools.ttLib import TTFont
        self.assertEqual(TTFont(str(out / "Noteshand-Regular.ttf"))["name"].getDebugName(1), "Notes hand")
        self.assertEqual(self.e.cli.letters()["font"], ("Autograph", 2))
        # over a base (FR-009): the characters the letters don't cover drawn from it, the
        # preview's pen positions where shaping puts them, the base's characters too
        self.e.env["GLASSINE_HANDWRITING_BASE"] = str(TL.write_base(self.e.dir / "base.jsonl"))
        u.make_font()
        self.settle(u, lambda: not u.font_busy and u.font["status"]["font"] == ("Autograph", 3) and not u.letters_loading)
        pv = u.font["preview"]
        self.assertEqual(set(pv["base"]), set(TL.BASE_CHARS) - set("abcdefghijklmno"))
        files = {f[1]: f[2] for f in (ln.split("\t") for ln in self.e.cli.run("font", "status").splitlines())
                 if f[0] == "style"}
        files["Regular"] = self.e.cli.run("font", "status").splitlines()[0].split("\t")[2]
        for style, ttf in files.items():
            for text in ("Hello, kid! 42", "lxl pq.", "zz Ab9"):
                sh = json.loads(subprocess.run(["hb-shape", "--no-glyph-names", "--output-format=json", ttf, text],
                                               capture_output=True, text=True, check=True).stdout)
                xs, x = [], 0
                for g in sh:
                    xs.append(x + g["dx"])
                    x += g["ax"]
                lay = fontview.layout(pv, text)
                self.assertEqual(len(lay), len(xs), (style, text))
                self.assertTrue(all(st is not None for _, st, _, _, _ in lay), text)    # nothing left to the system
                for (c, _, lx, _, _), hx in zip(lay, xs):
                    self.assertAlmostEqual(lx * fontview.XH, hx, delta=1.01, msg=(style, text, c))

    def test_font_styles(self):
        """FR-034: the preview draws each style with the font's widths (the same numbers as
        `font widths`); a changed nib angle turns Update on and goes into the font"""
        from glassine_hwsamples import fontview
        sys.path.insert(0, str(ROOT.parent / "recognizer" / "tests"))
        import test_letters as TL
        rnd = random.Random(5)
        # written with a pressure and speed that change along each stroke (Brush follows them)
        ss = [TL.written_sample(t, rnd) for t in ["abcde", "fghij"] * 3]
        f = self.e.dir / "in.jsonl"
        f.write_text("\n".join([json.dumps({"format": "glassine-handwriting-export", "version": 1})] +
                               [json.dumps({"sample": s, "client": APP_ID, "confirmed": 1700000000 + i,
                                            "source": "prompted"}) for i, s in enumerate(ss)]) + "\n")
        self.e.cli.run("samples", "import", str(f))
        self.e.cli.run("letters", "build")
        u = self.make()
        u.wizard_done()
        u.open_font()
        self.settle(u, lambda: u.font is not None and not u.letters_loading and u.font["model"])
        model = u.font["model"]
        # the widths the preview draws are the font's, point for point
        for style, nib in (("regular", 35), ("calligraphy", 35), ("calligraphy", 50), ("brush", 35)):
            out = self.e.cli.run("font", "widths", "--style", style, "--nib", str(nib)).splitlines()
            head = json.loads(out[0])
            self.assertEqual((head["style"].lower(), head["nib"]), (style, nib))
            if style == "calligraphy":
                lo, hi = fontview.nib_widths(model)
                self.assertAlmostEqual(lo, head["nib_min"], delta=1e-4)
                self.assertAlmostEqual(hi, head["nib_max"], delta=1e-4)
            n = 0
            for ln in out[1:]:
                r = json.loads(ln)
                var = model["chars"][r["char"]]["variants"][r["variant"]]
                got = fontview.widths(model, var, r["stroke"], style, nib)
                self.assertEqual(len(got), len(r["widths"]), (style, r))
                for a, b in zip(got, r["widths"]):
                    self.assertAlmostEqual(a, b, delta=1e-4, msg=(style, nib, r["char"]))
                n += 1
            self.assertGreater(n, 10, style)
        var = next(v for d in model["chars"].values() if d["covered"] for v in d["variants"])
        self.assertTrue(var.get("pressure") and var.get("speed"))
        self.assertGreater(len({round(w, 4) for w in fontview.widths(model, var, 0, "brush")}), 3)
        # Install puts the chosen nib angle in; the status says which
        self.assertEqual((u.font_style, u.nib_value()), ("regular", fontview.NIB))
        u.set_font_style("calligraphy")
        u.nib_step(1)
        self.assertEqual(u.nib_value(), 40)
        self.assertFalse(u.nib_changed())                    # nothing installed yet
        u.make_font()
        self.settle(u, lambda: not u.font_busy and u.font and u.font["status"]["font"])
        self.assertEqual(u.font["status"]["font_nib"], 40)
        self.assertIsNone(u.font_nib)
        self.assertEqual(u.nib_value(), 40)
        self.assertEqual(u.font_style, "calligraphy")        # the preview stays in it
        # an installed, current font: Update waits for a change of the angle
        self.assertFalse(u.nib_changed())
        u.nib_step(-1)
        u.nib_step(-1)
        self.assertEqual(u.nib_value(), 30)
        self.assertTrue(u.nib_changed())
        u.nib_step(1)
        u.nib_step(1)
        self.assertFalse(u.nib_changed())                    # back where it is
        for _ in range(20):
            u.nib_step(1)
        self.assertEqual(u.nib_value(), fontview.NIB_MAX)
        for _ in range(20):
            u.nib_step(-1)
        self.assertEqual(u.nib_value(), fontview.NIB_MIN)
        u.make_font()
        self.settle(u, lambda: not u.font_busy and u.font["status"]["font"][1] == 2)
        self.assertEqual(u.font["status"]["font_nib"], fontview.NIB_MIN)
        self.assertFalse(u.nib_changed())

    def test_character_sheet(self):
        """spec 003 FR-031/FR-032 in the app: a key opens its sheet; a favourite, a version left
        out and a sample left out (with Undo) are marks; closing learns the character again,
        the preview follows, the installed font changes only with Update"""
        from glassine_hwsamples import fontview
        sys.path.insert(0, str(ROOT.parent / "recognizer" / "tests"))
        import test_letters as TL
        rnd = random.Random(5)
        ss = [TL.sample(t, rnd) for t in ["abcde", "fghij", "klmno"] * 3]
        ss += [TL.sample("l", rnd, styles={"l": k % 3}) for k in range(9)]
        f = self.e.dir / "in.jsonl"
        f.write_text("\n".join([json.dumps({"format": "glassine-handwriting-export", "version": 1})] +
                               [json.dumps({"sample": s, "client": APP_ID, "confirmed": 1700000000 + i,
                                            "source": "prompted"}) for i, s in enumerate(ss)]) + "\n")
        self.e.cli.run("samples", "import", str(f))
        u = self.make()
        u.wizard_done()
        u.open_font()
        self.settle(u, lambda: u.font is not None and not u.letters_loading)
        u.make_font()                               # Install learns the letters first
        self.settle(u, lambda: not u.font_busy and u.font and u.font["status"]["font"] and not u.letters_loading)
        self.assertEqual(u.font["status"]["state"], "current")
        self.assertTrue(u.font["status"]["font_same"])
        u.open_char("l")
        self.assertEqual(u.sheet["seg"], "versions")
        vs = u.font["model"]["chars"]["l"]["variants"]
        self.assertGreaterEqual(len(vs), 2)
        fav_ids, out_ids = set(vs[-1]["ids"]), set(vs[0]["ids"])
        u.mark_version(len(vs) - 1, "favourite")
        u.mark_version(0, "out")
        self.settle(u)
        kinds = {ln.split("\t")[3] for ln in self.e.cli.run("letters", "marks").splitlines()}
        self.assertEqual(kinds, {"favourite", "way-out"})
        # its samples, one left out and put back with Undo
        u.sheet_seg("samples")
        self.settle(u, lambda: u.sheet["occ"] is not None)
        use = [o for o in u.sheet["occ"] if o[2] == "usable"]
        self.assertTrue(use)
        u.mark_sample(use[0][0])
        self.settle(u)
        self.assertIn("out", self.e.cli.run("letters", "marks"))
        u.undo_out()
        self.settle(u)
        self.assertNotIn("\tout\n", self.e.cli.run("letters", "marks") + "\n")
        # Write more: careful prompts for l alone and in words
        u.sheet_seg("write")
        self.assertTrue(self.U.writing(u))
        self.assertEqual([p.text for p in u.sheet["prompts"]][0], "l")
        self.assertTrue(all(p.written == "careful" for p in u.sheet["prompts"]))
        # what is written there is kept as a careful sample at once
        before = len(self.e.cli.samples())
        p = u.writer.take()
        self.assertEqual(p.text, "l")
        u.submit(ink(self.rng, n=1), "device:6.2", (0, 0, 702, 300, 96, 0), p)
        self.settle(u, lambda: not u.letters_loading)
        sh = u.writer.shown
        if sh.status == "kept":
            self.assertEqual(len(self.e.cli.samples()), before + 1)
            self.assertEqual(u.marked[sh.sample_id][0], "careful")
            self.assertEqual(u.writer.prompt.text, u.sheet["prompts"][1].text)
        # a failed check shows in the sheet, which makes room for it, with its buttons
        import cairo
        probe = lambda: cairo.Context(cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None))
        u.writer.shown = None
        plain_hits = self.U.Hits()
        self.U.pages.sheet_write_top(probe(), u, plain_hits, 702)
        u.writer.shown = flow.Shown(p, ink(self.rng, n=1), "device:6.2", (0, 0, 702, 300, 96, 0), [("x", -1.0)],
                                    "check", fit=0.2)
        hits = self.U.Hits()
        self.U.pages.sheet_write_top(probe(), u, hits, 702)
        top = self.U.top_height(u, 702)
        self.assertGreater(len(hits.boxes), len(plain_hits.boxes))  # Keep it, Skip, Redo
        self.assertTrue(all(y + h <= top + 1 for _, y, _, h, _ in hits.boxes))
        u.writer.shown = None
        # closing: l learned again in the background; the preview has it, the font doesn't
        u.close_char()
        self.assertIsNotNone(u.relearn)
        self.settle(u, lambda: not u.relearn and not u.letters_loading)
        st, model = u.font["status"], u.font["model"]
        wrote = sh.status == "kept"         # a new sample: the whole model is out of date (FR-032)
        self.assertEqual(st["state"], "outdated" if wrote else "current")
        self.assertFalse(st["font_same"])
        l = model["chars"]["l"]
        # the marks follow their samples (the versions may come out in another order)
        by = lambda ids: next(v for v in l["variants"] if ids <= set(v["ids"]))   # (the new l may join one)
        self.assertTrue(by(out_ids).get("left_out"))
        self.assertTrue(by(fav_ids).get("favourite"))
        self.assertNotIn(l["variants"].index(by(out_ids)), fontview.slots(l))
        self.assertEqual(self.U.pages.font_mode(u), "outdated" if wrote else "relearned")
        # Update puts the new letters in the font
        u.make_font()
        self.settle(u, lambda: not u.font_busy and u.font["status"]["font"][1] == 2 and not u.letters_loading)
        self.assertTrue(u.font["status"]["font_same"])
        self.assertEqual(self.U.pages.font_mode(u), "installed")

    def test_character_samples_opened(self):
        """spec 003 FR-033 in the app: a sample opened from the sheet shows the tablet's reading
        only when it has one; Write it again replaces it only once the new one is kept (its
        text, source, how it was written and its pair carried; its preferences and its marks
        gone, the other samples' version marks kept), a failed check or Cancel keeps it; Delete
        there is the Samples view's deletion; a version lists exactly its ids"""
        from glassine_hwsamples import pages
        sys.path.insert(0, str(ROOT.parent / "recognizer" / "tests"))
        import test_letters as TL
        rnd = random.Random(5)
        ss = [TL.sample(t, rnd) for t in ["abcde", "fghij", "klmno"] * 3]
        ss += [TL.sample("l", rnd, styles={"l": k % 3}, written="careful") for k in range(12)]
        ss[-1]["written"], ss[-1]["pair"] = "quick", "00112233aabbccdd"
        ss[-4]["pair"] = "00112233aabbccdd"          # its careful half
        del ss[-2]["reading"]
        f = self.e.dir / "in.jsonl"
        f.write_text("\n".join([json.dumps({"format": "glassine-handwriting-export", "version": 1})] +
                               [json.dumps({"sample": s, "client": APP_ID, "confirmed": 1700000000 + i,
                                            "source": "prompted"}) for i, s in enumerate(ss)]) + "\n")
        self.e.cli.run("samples", "import", str(f))
        ids = self.e.cli.samples()
        got = {r[0]: self.e.rec.sample(r[0]) for r in ids}
        old = next(i for i, g in got.items() if g.get("written") == "quick")
        noread = next(i for i, g in got.items() if "reading" not in g)
        u = self.make()
        u.wizard_done()
        u.open_font()
        self.settle(u, lambda: u.font is not None and not u.letters_loading)
        u.build_letters()
        self.settle(u, lambda: not u.letters_job and not u.letters_loading and u.font["model"])
        u.open_char("l")
        vs = u.font["model"]["chars"]["l"]["variants"]
        self.assertGreaterEqual(len(vs), 2)
        vi = next(i for i, v in enumerate(vs) if old in v["ids"])
        others = [i for i in range(len(vs)) if i != vi]
        u.mark_version(vi, "favourite")             # a version mark on the old sample and its company
        u.mark_version(others[0], "out")
        partner = next(i for i in vs[vi]["ids"] if i != old) if len(vs[vi]["ids"]) > 1 else None
        self.settle(u)
        u.rec.prefer(old, vs[others[0]]["ids"][0], 0, 0)
        marks = lambda: {tuple(ln.split("\t")[1:4]) for ln in self.e.cli.run("letters", "marks").splitlines()}
        kept_marks = {m for m in marks() if m[0] != old}
        self.assertIn((old, "l", "favourite"), marks())
        # a version's samples: exactly its ids
        u.version_samples(others[0])
        self.settle(u, lambda: u.sheet["occ"] is not None)
        self.assertEqual([o[0] for o in pages.vlist_occ(u)], vs[others[0]]["ids"])
        self.assertLess(len(pages.vlist_occ(u)), len({o[0] for o in u.sheet["occ"]}))
        u.sheet_back()
        self.assertIsNone(u.sheet["vlist"])
        # the reading only when the sample has one
        u.sheet_seg("samples")
        u.sheet_sample(noread, 0)
        self.settle(u, lambda: u.inks.get(noread))
        self.assertNotIn("The tablet read", [r[0] for r in pages.opened_rows(u)])
        u.sheet_back()
        u.sheet_sample(old, 0)
        self.settle(u, lambda: u.inks.get(old))
        self.assertIn(("The tablet read", "“l”"), pages.opened_rows(u))
        before = self.e.rec.sample(old)

        rng = self.rng

        class Area:
            def __init__(self):
                self.strokes = ink(rng, n=2)

            def payload(self):
                return self.strokes, "device:6.2", (0, 0, 702, 300, 96, 0)

            def clear(self):
                self.strokes = []
        # a failed check, then Cancel: the old one as it was
        self.e.rec.close()
        self.e.env["GLASSINE_HANDWRITING_FIT_OK"] = "0.99"
        u.redo_start()
        self.assertTrue(self.U.redoing(u) and self.U.writing(u))
        u.redo_done(Area())
        self.settle(u)
        self.assertEqual(u.sheet["redo"]["shown"].status, "check")
        u.redo_cancel()
        self.assertFalse(self.U.redoing(u))
        self.assertEqual(self.e.rec.sample(old), before)
        self.assertEqual(len(self.e.cli.samples()), len(ids))
        # kept: in its place
        self.e.rec.close()
        self.e.env["GLASSINE_HANDWRITING_FIT_OK"] = "0"
        u.redo_start()
        u.redo_done(Area())
        self.settle(u, lambda: not u.sheet["redo"] and u.sheet["occ"] is not None and not u.letters_loading)
        new = u.sheet["open"][0]
        self.assertNotEqual(new, old)
        self.assertTrue(u.sheet["redone"] and u.sheet["changed"])
        now = {r[0] for r in self.e.cli.samples()}
        self.assertEqual(now, {r[0] for r in ids} - {old} | {new})
        got = self.e.rec.sample(new)
        for k in ("text", "lang", "source", "written", "pair"):
            self.assertEqual(got[k], before[k], k)
        self.assertNotIn(old, json.dumps(self.e.rec.preferences()))
        self.assertEqual({m for m in marks() if m[0] != new}, kept_marks)    # the version marks stay
        self.assertFalse([m for m in marks() if m[0] == old])
        self.assertFalse([m for m in marks() if m[0] == new and m[2] == "out"])
        self.assertIn((new, "l", "favourite"), marks())                  # the old one's way, carried
        if partner:
            self.assertIn((partner, "l", "favourite"), marks())
        # Delete in the sheet = Delete in Samples: the sample, its marks, its preferences
        a, b = [o[0] for o in u.sheet["occ"] if o[0] not in (new, noread) and o[2] == "usable"][:2]
        for x in (a, b):
            u.rec.prefer(x, new, 0, 0)
        self.e.cli.letters_mark("out", "l", [a, b])
        u.sheet_back()
        u.sheet_sample(a, 0)
        u.ask_sheet_delete()
        self.assertTrue(u.sheet["asking"])
        u.sheet_delete()
        self.settle(u, lambda: not u.letters_loading)
        self.assertIsNone(u.sheet["open"])
        u.delete_sample(b)
        self.settle(u)
        now = {r[0] for r in self.e.cli.samples()}
        for x in (a, b):
            self.assertNotIn(x, now)
            self.assertFalse([m for m in marks() if m[0] == x])
            self.assertNotIn(x, json.dumps(self.e.rec.preferences()))
        self.assertNotIn(a, [o[0] for o in u.sheet["occ"]])        # the sheet's list read again
        # the sheet closed while the new one is checked: it still takes the old one's place, and
        # the character is learned again
        relearned = []
        learn = u.relearn_char
        u.relearn_char = lambda c: (relearned.append(c), learn(c))
        u.sheet_sample(new, 0)
        self.settle(u, lambda: u.inks.get(new))
        u.redo_start()
        u.redo_done(Area())
        u.sheet["changed"] = False                  # nothing else to learn on close
        u.close_char()
        self.settle(u, lambda: not u.relearn and not u.letters_loading and relearned)
        now = {r[0] for r in self.e.cli.samples()}
        self.assertNotIn(new, now)
        self.assertEqual(len(now), len(ids) - 2)
        self.assertEqual(relearned, ["l"])

    def test_neaten_page(self):
        """spec 003 Scenario 4 in the app: what is written comes back with the same strokes,
        the original stays, a strength change neatens again, nothing becomes a sample"""
        u = self.make()
        u.wizard_done()
        before = len(self.e.cli.samples())
        u.open_font()
        u.open_neat()
        self.assertEqual((u.page, u.tab), ("neat", "font"))
        self.assertTrue(self.U.writing(u))
        line, first = 150, 93
        strokes = ink(self.rng, n=4) + [[(x, y + line, *r) for x, y, *r in s] for s in ink(self.rng, n=3)]
        area = (0, 0, 702, 600, line, 0, first)
        u.neaten((strokes, "device:6.2", area))
        self.settle(u, lambda: not u.neat_busy and u.neat_shown)
        self.assertEqual(sorted(u.neat_shown), list(range(len(strokes))))
        for i, s in enumerate(strokes):
            self.assertEqual(len(u.neat_shown[i]), len(s))
        self.assertEqual(self.U.neat_view(u, strokes), [u.neat_shown[i] for i in range(len(strokes))])
        u.show_original(True)
        self.assertEqual(self.U.neat_view(u, strokes), strokes)
        # strength 0 gives the ink back as written
        u.set_strength(0.0, (strokes, "device:6.2", area))
        self.settle(u, lambda: not u.neat_busy)
        for i, s in enumerate(strokes):
            for a, b in zip(u.neat_shown[i], s):
                self.assertAlmostEqual(a[0], b[0], places=3)
                self.assertAlmostEqual(a[1], b[1], places=3)
        # Neatest: each line's own top reading goes as the text (the playground sets it in the
        # font at once, misreads too: FR-043); the text shown is that reading
        asks, rec = [], u.neat.rec

        class Rec:
            def __getattr__(s, name):
                return getattr(rec, name)

            def neaten(s, *a):
                asks.append(a)
                return rec.neaten(*a)
        u.neat.rec = Rec()
        u.set_strength(1.0, (strokes, "device:6.2", area))
        self.settle(u, lambda: not u.neat_busy)
        u.neat.rec = rec
        firsts = [a for a in asks if len(a) == 2]
        self.assertTrue(firsts)
        withtext = [a[2] for a in asks if len(a) == 3]
        self.assertTrue(withtext and all(withtext), asks)
        self.assertEqual(u.neat_text, " · ".join(withtext))
        u.set_strength(0.0, (strokes, "device:6.2", area))
        self.settle(u, lambda: not u.neat_busy)
        # the same ink again: no new call for lines that didn't change
        n = self.e.rec.n
        u.neaten((strokes, "device:6.2", area))
        self.settle(u, lambda: not u.neat_busy)
        self.assertEqual(self.e.rec.n, n)
        # cleared while a call runs: its result is dropped
        u.neaten((strokes[:2], "device:6.2", area))
        u.neat_cleared()
        self.settle(u, lambda: not u.neat_busy)
        self.assertEqual(u.neat_shown, {})
        u.go("write")
        self.assertIsNone(u.neat)
        self.settle(u)
        self.assertEqual(len(self.e.cli.samples()), before)

    def test_pen_ink(self):
        """Neaten my writing through the pen interface: the compositor's strokes take the
        place of the pen's own drawing, neat strokes are shown by the page's index, in the
        writing area's coordinates; a stroke without one joins as written"""
        from glassine_hwsamples import neat

        class Pen:
            capabilities = {"strokes", "neaten", "text"}

            def __init__(s):
                s.calls = []

            def __getattr__(s, name):
                return lambda *a: s.calls.append((name, a))
        page, changes = [], []
        pi = neat.PenInk(Pen(), page, lambda repaint=True: changes.append(repaint))
        pi.place(10, 20, 300, 200, 150, 93)
        self.assertEqual(pi.pen.calls, [("set_area", (10, 20, 300, 200)), ("set_guides", (150, 113))])
        own = [(1, 2, 0, 0.5, 0, 0)]
        pi.down(own)
        self.assertEqual(pi.pending, [own])
        pi.stroke(0, [(11, 22, 5, 0.5, 1, 2), (12, 23, 6, 0.5, 1, 2)])
        self.assertEqual((pi.pending, page), ([], [[(1, 2, 5, 0.5, 1, 2), (2, 3, 6, 0.5, 1, 2)]]))
        self.assertEqual(changes, [False], "the stroke the pen was drawing arrived: the canvas is not painted again")
        pi.neat(0, "pulled", [(15, 25, 5, 0.5, 1, 2), (16, 26, 6, 0.5, 1, 2)])
        pi.neat(0, "pulled", [(15, 25, 5, 0.5, 1, 2), (16, 26, 6, 0.5, 1, 2)])
        self.assertEqual(changes, [False, True], "the same neatened stroke sent again changes nothing on the page")
        self.assertEqual(pi.shown, {0: [(5, 5), (6, 6)]})
        u = self.make()
        u.page, u.pen_ink = "neat", pi
        self.assertEqual(self.U.neat_view(u, page), [[(5, 5), (6, 6)]])
        mouse = [(3, 3, 0, None, None, None)]
        pi.down(mouse)
        pi.lost(mouse)
        self.assertEqual(page[1], mouse)
        pi.reading("hi", [0])
        self.assertEqual(pi.text, "hi")
        u.set_strength(1.0, ([], "device", ()))
        self.assertEqual(pi.pen.calls[-1], ("set_neaten", (True, 1.0)))
        # Neatest: the page's own neatening is shown (the service sets no word, FR-043)
        u.neat_shown = {0: [(7, 7), (8, 8)]}
        self.assertEqual(self.U.neat_view(u, page), [[(7, 7), (8, 8)], mouse])
        u.neat_shown = {}
        pi.clear()
        self.assertEqual((pi.shown, pi.index, pi.text), ({}, {}, ""))
        # the service leaves: no more neatening through it, the pen's waiting strokes join the page
        self.assertTrue(pi.neatens)
        late = [(4, 4, 0, 0.5, 0, 0)]
        pi.down(late)
        pi.capabilities({"strokes"})
        self.assertFalse(pi.neatens)
        pi.settle()
        self.assertEqual((pi.pending, pi.page[-1]), ([], late))
        # a compositor without the service: the page doesn't take the pen interface
        Pen.capabilities = {"strokes"}
        self.assertFalse(neat.PenInk(Pen(), [], lambda: None).neatens)

    def test_neat_lines(self):
        from glassine_hwsamples import neat
        s = lambda y: [(0, y - 10, 0), (5, y, 5), (9, y + 10, 9)]
        self.assertEqual(neat.lines([s(80), s(93), s(100), s(200), s(240), s(400)], 150, 93),
                         {0: [0, 1, 2], 1: [3, 4], 2: [5]})


class LanguageUI(Case):
    """the UI object (no window) with German prompts beside English; MODEL is Env's model layout"""
    MODEL = None

    def setUp(self):
        self.e = Env(german=True, model=self.MODEL)
        self.rng = random.Random(11)
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from gi.repository import GLib
            from glassine_hwsamples import pages, ui
        except (ImportError, ValueError) as e:
            self.e.close()
            self.skipTest("no GTK or glassine_ui: %s" % e)
        self.GLib, self.U, self.pages = GLib, ui, pages
        os.environ["GLASSINE_HANDWRITING_BIN"] = BIN
        client.BIN = BIN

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
        u = self.U.UI(lambda: None, kw={"binary": BIN, "env": self.e.env})
        u.rec.close()
        u.rec, u.cli = self.e.rec, self.e.cli
        u.state.introduced = True
        u.writer = flow.Writer(u.rec, u.cli, u.state)
        u.refresh()
        self.settle(u, lambda: u.loaded)
        return u

    def draw(self, u, size=(702, 936)):
        import cairo
        return self.U.paint(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)), u, *size)

class PagesLanguage(LanguageUI):
    """the language of the prompts in the UI object (no window): the chip and page, per writer,
    remembered; Write, Coverage and Learn say there is no reading (needs GTK and glassine_ui)"""

    def test_model5_layout_german_is_not_readable(self):
        """German's character model beside an ink model that can't write its letters (model 5): no
        reader, so the messages stay, as with prompts alone"""
        self.e.close()
        self.e = Env(german=True, model=5)
        self.assertEqual(self.e.cli.readable(), {"en"})
        u = self.make()
        self.assertEqual(u.readers, {"en": True, "de": False})
        u.choose_lang("de")
        self.settle(u, lambda: u.state.lang == "de")
        self.settle(u)
        self.assertTrue(u.unread())
        self.assertIsNone(u.plan)
        self.assertEqual(self.pages.learn_state(u), "unread")
        self.assertTrue(self.draw(u).boxes)

    def test_chip_page_and_remembered_choice(self):
        u = self.make()
        self.assertEqual((u.state.lang, u.lang_list, u.readers), ("en", ["en", "de"], {"en": True, "de": False}))
        self.assertFalse(u.unread())
        u.open_lang()
        self.assertTrue(u.lang_open)
        self.assertGreater(len(self.draw(u).boxes), 3)
        u.choose_lang("de")
        self.settle(u, lambda: u.state.lang == "de")
        self.assertEqual((u.lang_open, u.writer.prompt.lang, u.unread()), (False, "de", True))
        got = []
        u.probe(ink(self.rng), "device:6.2", (0, 0, 702, 300, 96, 0), got.append)     # no pause completes it: Next does
        self.assertEqual(got, [None])
        # written: kept as German, counted for German alone, no reading
        p = u.writer.take()
        u.submit(ink(self.rng, n=max(3, len(p.text))), "device:6.2", (0, 0, 702, 300, 96, 0), p)
        self.settle(u, lambda: u.writer.shown is not None)
        self.settle(u)
        sh = u.writer.shown
        self.assertEqual((sh.status, sh.unread, u.counts, u.lang_counts, u.sample_lang[sh.sample_id]),
                         ("kept", True, (1, 1), {"de": 1}, "de"))
        self.assertEqual(self.e.rec.list()[0][3], "de")
        self.assertEqual(u.fresh, 0)                             # nothing to learn from
        self.assertIsNone(u.plan)
        for page in ("write", "learn", "coverage", "samples"):
            u.go(page)
            self.settle(u)
            self.assertTrue(self.draw(u).boxes, page)
            self.assertTrue(self.draw(u, (1248, 702)).boxes, page)
        self.assertEqual(self.pages.learn_state(u), "unread")
        # back to English: its own counts, its prompts, its round
        u.go("write")
        u.choose_lang("en")
        self.settle(u, lambda: u.state.lang == "en")
        self.settle(u)
        self.assertEqual((u.counts, u.writer.prompt.lang, u.unread(), u.writer.cov.chars), ((0, 0), "en", False, {}))
        self.assertEqual(self.pages.learn_state(u), "few")
        # remembered across a start
        self.assertEqual(flow.State().lang, "en")
        u.choose_lang("de")
        self.settle(u, lambda: u.state.lang == "de")
        self.assertEqual(flow.State().lang, "de")
        self.assertEqual(self.make().state.lang, "de")

    def test_a_waiting_check_holds_the_language(self):
        u = self.make()
        u.writer.checks.append(flow.Shown(P.Prompt("quiet", "words", "en"), [], "em", None, [], "check"))
        u.open_lang()
        self.assertFalse(u.lang_open)
        self.assertIn("first", u.msg)

    def test_guests_choose_for_themselves(self):
        u = self.make()
        u.choose_lang("de")
        self.settle(u, lambda: u.state.lang == "de")
        u.open_others()
        u.ask_name()
        u.name_text = lambda: "Guest"
        u.use_writer_name()
        self.settle(u, lambda: u.writers.items)
        wid = u.writers.items[0]["id"]
        u.open_writer(wid)
        self.settle(u, lambda: u.loaded)
        self.assertEqual((u.guest, u.state.lang, u.unread()), (True, "en", False))
        u.choose_lang("de")
        self.settle(u, lambda: u.state.lang == "de")
        self.assertTrue(u.unread())
        self.assertTrue(self.draw(u).boxes)
        u.finish()
        self.settle(u, lambda: not u.guest)
        self.assertEqual(u.state.lang, "de")


class PagesLayer(LanguageUI):
    """model 7's layout: German is a layer (a character model only, read by English's base model):
    readable, so no message says it has no reader, and its samples are learned from with English's
    (needs GTK and glassine_ui)"""
    MODEL = 7

    def test_german_is_readable_and_learned_from(self):
        self.assertEqual(self.e.cli.readable(), {"en", "de"})
        self.assertEqual(self.e.cli.models("de")["inuse"]["recognizer"], "none")    # no ink model of its own
        self.assertTrue(self.e.cli.has_reader("de"))
        u = self.make()
        self.assertEqual(u.readers, {"en": True, "de": True})
        u.choose_lang("de")
        self.settle(u, lambda: u.state.lang == "de")
        self.settle(u)
        self.assertFalse(u.unread())
        self.assertIsNotNone(u.plan)                       # the adaptation is the base model's
        p = u.writer.take()
        u.submit(ink(self.rng, n=max(3, len(p.text))), "device:6.2", (0, 0, 702, 300, 96, 0), p)
        self.settle(u, lambda: u.writer.shown is not None)
        self.settle(u)
        sh = u.writer.shown
        self.assertEqual((sh.status, sh.unread, u.lang_counts, u.sample_lang[sh.sample_id]),
                         ("kept", False, {"de": 1}, "de"))
        self.assertEqual(u.fresh, 1)                       # learned from
        u.refresh()
        self.settle(u, lambda: u.plan and u.plan["new"] == 1)
        self.assertEqual((u.plan["train"] + u.plan["held"], u.plan["new"], u.fresh), (1, 1, 1))
        self.assertEqual(u.plan, self.e.cli.plan("en"))    # one adaptation for both languages
        self.assertEqual(self.e.cli.plan("de"), self.e.cli.plan("en"))
        self.assertNotEqual(self.pages.learn_state(u), "unread")
        for page in ("write", "learn", "coverage", "samples", "language"):
            u.go(page)
            self.settle(u)
            self.assertTrue(self.draw(u).boxes, page)


class Models(Case):
    """Learn › Models (spec 006) end to end on the real recognizer: a model written by the
    export's writer put in Documents › Handwriting, installed from the page, in use, chosen back
    to shipped, removed; a refused file named in words and nothing installed; not in a guest's
    session"""

    settle, make = Pages.settle, Pages.make

    def setUp(self):
        Pages.setUp(self)
        self.docs = self.e.dir / "docs"
        (self.docs / "Handwriting").mkdir(parents=True)
        self.U.documents_dir = lambda: str(self.docs)

    def export(self, name, **kw):
        sys.path.insert(0, str(ROOT.parent / "recognizer" / "tests"))
        sys.path.insert(0, str(ROOT.parent / "recognizer" / "tools"))
        try:
            import numpy  # noqa: F401
        except ImportError:
            self.skipTest("no numpy")
        import test_local
        return test_local.export_model(self.docs / "Handwriting" / name, **kw)

    def open(self):
        u = self.make()
        u.go("models")
        self.settle(u, lambda: u.models is not None)
        return u

    def test_install_use_remove(self):
        u = self.open()
        self.assertEqual(u.tab, "learn")
        self.assertEqual(u.models["local"], {"recognizer": None, "aligner": None})
        self.assertEqual(u.models["inuse"]["recognizer"], "shipped")
        f = self.export("replacement.ghm", seed=31)
        M = sys.modules["glassine_hwsamples.models"]
        M.install(u)
        self.settle(u, lambda: u.models["local"]["recognizer"] is not None)
        self.assertEqual(u.models["local"]["recognizer"][0], "ready")
        self.assertEqual((u.models["use"]["recognizer"], u.models["inuse"]["recognizer"]), ("local", "local"))
        self.assertIn("replacement.ghm", u.msg)
        self.assertTrue(f.exists())
        installed = self.e.dir / "data" / "glassine" / "handwriting-models" / "en" / "recognizer.ghm"
        self.assertEqual(installed.read_bytes(), f.read_bytes())
        M.use(u, "recognizer", "shipped")
        self.settle(u, lambda: u.models["use"]["recognizer"] == "shipped")
        self.assertEqual(u.models["inuse"]["recognizer"], "shipped")
        M.use(u, "recognizer", "local")
        self.settle(u, lambda: u.models["use"]["recognizer"] == "local")
        M.ask_remove(u, "recognizer")
        self.assertEqual(u.confirm[2], "Remove")
        u.confirm[3]()
        self.settle(u, lambda: u.models["local"]["recognizer"] is None)
        self.assertEqual(u.models["inuse"]["recognizer"], "shipped")
        self.assertFalse(installed.exists())
        self.assertTrue(f.exists())

    def test_refused_in_words(self):
        u = self.open()
        f = self.docs / "Handwriting" / "newer.ghm"
        b = bytearray((self.e.dir / "models" / "en" / "recognizer.ghm").read_bytes())
        b[4] = 9                                                # a ghm version this engine doesn't read
        f.write_bytes(bytes(b))
        M = sys.modules["glassine_hwsamples.models"]
        u.msg = ""
        M.install(u)
        self.settle(u, lambda: "isn’t installed" in u.msg)
        self.assertIn("another version", u.msg)
        self.assertFalse((self.e.dir / "data" / "glassine" / "handwriting-models").exists())
        self.assertEqual(u.models["use"]["recognizer"], "shipped")
        f.unlink()
        u.msg = ""
        M.install(u)
        self.assertIn("No model file", u.msg)

    def test_words_for_every_reason(self):
        M = sys.modules["glassine_hwsamples.models"]
        for r in ("missing", "unreadable", "too-big", "not-a-model", "format-version", "features", "damaged",
                  "kind-unknown", "not-finite"):
            self.assertNotIn("(", M.why(r, "", "en"), r)
        self.assertIn("neatening", M.why("kind", "aligner", "en"))
        self.assertIn("the space", M.why("alphabet", "q z space", "en"))
        self.assertIn("broken", M.why("alphabet", "twice a", "en"))
        self.assertIn("German", M.why("language", "de", "en"))


class Writers(Case):
    """the owner's list of other writers (spec 002 FR-014, FR-025): private, unique, 1 to 40
    characters, and the name in no store, no file name and no argument"""

    def test_list(self):
        from glassine_hwsamples import writers as WR
        wl = WR.Writers()
        self.assertEqual(wl.items, [])
        self.assertEqual(wl.problem(""), "empty")
        self.assertEqual(wl.problem("   "), "empty")
        self.assertEqual(wl.problem("x" * 41), "long")
        self.assertIsNone(wl.problem("x" * 40))
        wid = self.e.cli.writer_new()
        wl.add(wid, "  Garden   Neighbour ")
        self.assertEqual(wl.name(wid), "Garden Neighbour")
        self.assertEqual(wl.problem("garden neighbour"), "taken")
        self.assertIsNone(wl.problem("garden neighbour", wid))     # renaming to itself
        with self.assertRaises(ValueError):
            wl.add("0123456789abcdef", "GARDEN NEIGHBOUR")
        with self.assertRaises(ValueError):
            wl.add("Neighbour", "Someone")                            # only a store's id goes in the list
        wl.rename(wid, "Neighbour")
        self.assertEqual(WR.Writers().items, [{"id": wid, "name": "Neighbour"}])
        st = os.stat(wl.path)
        self.assertEqual(st.st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(wl.path)).st_mode & 0o777, 0o700)
        store = self.e.dir / "data" / "glassine" / "handwriting-writers"
        self.assertTrue((store / wid).is_dir())
        self.assertFalse(Path(wl.path).resolve().is_relative_to(store.resolve()))
        self.assertFalse(Path(wl.path).resolve().is_relative_to((self.e.dir / "data" / "glassine" / "handwriting")
                                                                 .resolve()))
        self.assertEqual(set(self.e.cli.writers()), {wid})
        wl.remove(wid)
        self.assertEqual(WR.Writers().items, [])

    def test_guest_requests_name_their_store(self):
        """every process and command of a guest's session carries --writer ID first"""
        from glassine_hwsamples import writers as WR
        wid = self.e.cli.writer_new()
        seen = []
        popen, run = subprocess.Popen, subprocess.run

        def rec_popen(argv, *a, **kw):
            seen.append(list(argv))
            return popen(argv, *a, **kw)

        def rec_run(argv, *a, **kw):
            seen.append(list(argv))
            return run(argv, *a, **kw)
        subprocess.Popen, subprocess.run = rec_popen, rec_run
        self.addCleanup(setattr, subprocess, "Popen", popen)
        self.addCleanup(setattr, subprocess, "run", run)
        s = WR.Session(wid, "Neighbour", binary=BIN, env=self.e.env)
        self.addCleanup(s.close)
        w = s.writer
        p = w.take()
        sh = w.submit(ink(self.rng, n=max(3, len(p.text))), "device:6.2", (0, 0, 702, 300, 96, 0), p)
        self.assertEqual(sh.status, "kept")
        s.cli.samples()
        s.cli.donation()
        s.cli.donation_start("CC0-1.0")
        s.cli.export(str(self.e.dir / "out.jsonl"))
        with self.assertRaises(client.Error):
            s.cli.writers()                                    # the list is the owner's alone
        self.assertTrue(seen)
        for argv in seen:
            self.assertEqual(argv[:3], [BIN, "--writer", wid], argv)
            self.assertNotIn("Neighbour", " ".join(argv))
        self.assertEqual(len(self.e.rec.list()), 0)            # nothing reached the owner's store
        self.assertEqual(len(s.rec.list()), 1)


class Guests(Case):
    """a guest's session in the UI object: the owner adds a writer, opens their session, the
    introduction, writing, contributing, Finish, Remove"""

    setUp, settle, submit = Pages.setUp, Pages.settle, Pages.submit

    def make(self):
        u = self.U.UI(lambda: None, kw={"binary": BIN, "env": self.e.env})
        u.rec.close()
        u.rec, u.cli = self.e.rec, self.e.cli
        u.writer = flow.Writer(u.rec, u.cli, u.state)
        u.refresh()
        self.settle(u, lambda: u.loaded)
        u.wizard_done()
        return u

    def add(self, u, name):
        u.open_others()
        u.ask_name()
        u.name_text = lambda: name
        u.use_writer_name()
        self.settle(u, lambda: u.writers.items and name in [w["name"] for w in u.writers.items])
        return next(w["id"] for w in u.writers.items if w["name"] == name)

    def record(self):
        """every argument list the app starts a program with, and what it logs"""
        import contextlib
        import io
        seen = []
        popen, run = subprocess.Popen, subprocess.run

        def rec_popen(argv, *a, **kw):
            seen.append(list(argv))
            return popen(argv, *a, **kw)

        def rec_run(argv, *a, **kw):
            seen.append(list(argv))
            return run(argv, *a, **kw)
        subprocess.Popen, subprocess.run = rec_popen, rec_run
        self.addCleanup(setattr, subprocess, "Popen", popen)
        self.addCleanup(setattr, subprocess, "run", run)
        err = io.StringIO()
        cm = contextlib.redirect_stderr(err)
        cm.__enter__()
        self.addCleanup(cm.__exit__, None, None, None)
        return seen, err

    def test_guest_session(self):
        from glassine_hwsamples import look, pages
        u = self.make()
        seen, err = self.record()
        name = "Grandmother Rose"
        wid = self.add(u, name)
        self.settle(u, lambda: wid in u.wcounts)
        self.assertEqual(u.wcounts[wid][:2], (0, 0))
        u.open_writer(wid)
        self.assertTrue(u.guest)
        self.settle(u, lambda: u.loaded)
        self.assertEqual((u.page, u.wstep, u.gflow), ("wizard", "g-hello", "intro"))
        self.assertEqual([t for t, *_ in look.GUEST_TABS], ["write", "donate"])
        # the header's Finish on every page, the intro's too; two tabs, nothing of the owner's;
        # their own samples beneath Contribute
        import cairo
        for page in ("wizard", "write", "samples", "coverage", "donate", "font", "learn", "others"):
            if page != "wizard":
                u.go(page)
            self.assertNotIn(u.page, ("font", "learn", "coverage", "others"))
            if page == "samples":
                self.assertEqual((u.page, u.tab), ("samples", "donate"))
            hits = self.U.Hits()
            pages.paint_full(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 702, 936)), u, hits, 702, 936)
            self.assertTrue(any(getattr(fn, "__func__", None) is self.U.UI.finish for *_, fn in hits.boxes), page)
        for a in ("adapt", "open_font", "open_neat", "start_pick", "import_latest"):
            getattr(u, a)()
            self.assertNotIn(u.page, ("font", "learn", "neat"))
        # Which one is nicer? isn't offered to a guest, not even as a set
        self.assertNotIn("pick", [n for n, *_ in pages.GSETS])
        u.choose_set("pick")
        self.assertIsNone(u.best)
        # the introduction: hello, try, share, 18 or older, licence; the age is kept nowhere
        u.page, u.gflow = "wizard", "intro"
        u.wizard_to("g-hello")
        u.wizard_next()
        self.assertEqual(u.wstep, "w-try")
        sh = self.submit(u)
        self.assertEqual(sh.status, "kept")
        u.wizard_next()
        self.assertEqual(u.wstep, "w-share")
        u.wizard_next()
        self.assertEqual(u.wstep, "g-age")
        u.wizard_next()                                       # not ticked: stays
        self.assertEqual(u.wstep, "g-age")
        files = lambda: {p: p.read_bytes() for p in self.e.dir.rglob("*") if p.is_file() and "models" not in p.parts}
        before = files()
        u.toggle_adult()
        self.assertTrue(u.adult)
        self.assertEqual(files(), before)                     # ticking writes nothing anywhere
        u.wizard_next()
        self.assertEqual(u.wstep, "w-licence")
        self.assertFalse(u.adult)
        u.pick_licence("CC0-1.0")
        u.wizard_next()
        self.settle(u, lambda: u.donation[0] == "CC0-1.0")
        self.assertEqual(u.page, "write")
        for p, b in files().items():
            self.assertNotIn(b"adult", b, p)
            if p.name != "writers.json":                       # the list, the name's one place
                self.assertNotIn(name.encode(), b, p)
            self.assertNotIn(name, str(p))
        sh = self.submit(u)
        self.assertTrue(sh.sample_id and sh.donated_id)
        self.assertEqual(self.e.cli.samples(), [])            # the owner's store untouched
        # Finish: the contribution saved, back in the owner's session, the done note
        u.finish()
        self.assertFalse(u.guest)
        self.settle(u, lambda: u.done and not u.done.get("busy"))
        saved = u.done["saved"]
        self.assertTrue(saved and os.path.isfile(saved), u.done)
        self.assertEqual(os.path.basename(os.path.dirname(saved)), self.U.CONTRIB_DIR)
        self.assertRegex(os.path.basename(saved), r"^handwriting-contribution-\d+\.jsonl$")
        self.assertNotIn(name, Path(saved).read_text(encoding="utf-8"))
        self.assertEqual(u.done["samples"], 2)
        gc = client.Cli(BIN, env=self.e.env, writer=wid)
        self.assertEqual(gc.donation()[:2], ("CC0-1.0", 0))  # the next one starts empty, same licence
        # opened again: no introduction, the place kept
        u.close_done()
        u.open_writer(wid)
        self.settle(u, lambda: u.loaded)
        self.assertEqual(u.page, "home")
        self.assertEqual(u.counts[1], 2)
        u.finish()
        self.settle(u, lambda: u.done and not u.done.get("busy"))
        self.assertIsNone(u.done["saved"])                    # nothing new to save
        u.ask_name(wid)
        u.name_text = lambda: name + " B"
        u.use_writer_name()
        u.ask_remove(wid)
        self.settle(u, lambda: u.removing)
        u.remove_writer()
        self.settle(u, lambda: not u.writers.items)
        # the name in no argument and no log line, through add, the session, Finish, rename, Remove
        self.assertTrue(seen)
        for argv in seen:
            self.assertNotIn("Rose", " ".join(map(str, argv)), argv)
            if "--writer" in argv:
                self.assertEqual(argv[1:3], ["--writer", wid])
        self.assertTrue(any("--writer" in a for a in seen))
        self.assertNotIn("Rose", err.getvalue())

    def test_owner_learning_across_a_guest(self):
        """the owner's learning run, started before a guest's session opens, ends as the
        owner's: Learn is not left running after Finish"""
        u = self.make()
        for _ in range(3):
            self.submit(u)
        wid = self.add(u, "Pat")
        u.start_adapt()
        self.assertTrue(u.adapting)
        u.open_writer(wid)
        self.settle(u, lambda: u.loaded and not u.adapting)
        self.assertTrue(u.guest)
        u.finish()
        self.settle(u, lambda: u.done and not u.done.get("busy"))
        self.assertIsNone(u.adapting)
        self.assertIsNotNone(u.result)
        self.assertEqual(client.Cli(BIN, env=self.e.env, writer=wid).samples(), [])

    def test_finish_during_intro_and_decline(self):
        u = self.make()
        wid = self.add(u, "Sam")
        u.open_writer(wid)
        self.settle(u, lambda: u.loaded)
        self.assertEqual(u.wstep, "g-hello")
        u.finish()                                            # Finish works during the introduction
        self.assertFalse(u.guest)
        self.settle(u, lambda: u.done and not u.done.get("busy"))
        u.open_writer(wid)
        self.settle(u, lambda: u.loaded)
        self.assertEqual(u.page, "home")                      # shown once
        u.go("donate")
        u.turn_on()
        self.assertEqual((u.wstep, u.gflow), ("g-age", "tab"))
        u.wizard_decline()                                    # Not now is one tap, as Continue is
        self.settle(u)
        self.assertEqual(u.page, "donate")
        self.assertFalse(u.state.donating)
        self.assertEqual(client.Cli(BIN, env=self.e.env, writer=wid).run("donation", "donor").strip(), "-")

    def test_remove(self):
        u = self.make()
        wid = self.add(u, "Kim")
        u.open_writer(wid)
        self.settle(u, lambda: u.loaded)
        u.guest_done()
        u.state.donating = True
        u.cli.donation_start("CC0-1.0")
        self.submit(u)
        self.submit(u)
        st_path = flow.state_path(wid)
        self.assertTrue(os.path.exists(st_path))
        u.enter(u.owner)                                     # left without Finish: unsaved stays
        u.ask_remove(wid)
        self.settle(u, lambda: u.removing)
        rm = u.removing
        self.assertEqual((rm["name"], rm["samples"], rm["unsaved"]), ("Kim", 2, 2))
        u.save_for_removal()
        self.settle(u, lambda: rm["saved"])
        self.assertTrue(os.path.isfile(rm["saved"]))
        self.assertEqual((rm["unsaved"], rm["files"]), (0, 1))
        self.assertIs(u.removing, rm)                         # the question stays open
        u.remove_writer()
        self.settle(u, lambda: not u.writers.items)
        self.assertEqual(self.e.cli.writers(), {})
        self.assertFalse(os.path.exists(st_path))
        self.assertTrue(os.path.isfile(rm["saved"]))          # the saved file stays
        self.assertFalse(self.e.cli.writer_remove(wid))       # gone: unknown-writer

    def test_owner_erase_all_keeps_writers(self):
        u = self.make()
        self.submit(u)
        wid = self.add(u, "Lee")
        u.open_writer(wid)
        self.settle(u, lambda: u.loaded)
        u.guest_done()
        self.submit(u)
        u.finish()
        self.settle(u, lambda: u.done and not u.done.get("busy"))
        u.refresh()
        self.settle(u, lambda: u.samples)
        u.ask_erase_all()
        self.assertIn("Other writers’ samples are not touched.", u.confirm[1])
        u.confirm[3]()
        self.settle(u, lambda: not u.samples)
        self.assertEqual(self.e.cli.samples(), [])
        self.assertEqual(len(client.Cli(BIN, env=self.e.env, writer=wid).samples()), 1)
        self.assertEqual(self.e.cli.writers()[wid][0], 1)


@unittest.skipUnless(os.environ.get("GLASSINE_HWSAMPLES_WINDOW_TEST") == "1", "opens a window (CI runs it on Xvfb)")
class Window(Case):
    """the real window: the introduction opens on an empty store, Try one places the
    writing area, and the window turns without the parts holding its size; a second start
    shows this window (one instance, on the session bus); a guest writer added in the private
    field, their session entered, written in, and finished"""

    def test_window(self):
        import gi
        gi.require_version("Gtk", "4.0")
        from gi.repository import GLib, Gtk
        import functools
        from glassine_hwsamples import ui
        rec, cli = client.Recognizer, client.Cli
        client.Recognizer = functools.partial(rec, BIN, env=self.e.env)
        client.Cli = functools.partial(cli, BIN, env=self.e.env)
        self.addCleanup(setattr, client, "Recognizer", rec)
        self.addCleanup(setattr, client, "Cli", cli)
        app = ui.App()
        seen = []
        acts = []
        app.connect("activate", lambda a: acts.append(a.win))
        second = []
        guest = {}

        def step():
            w = app.win
            if not w or not app.ui.loaded:
                return True
            u = app.ui
            if u.page == "home" and not seen:            # the app opens on home; the introduction is classic's
                u.open_classic()
                return True
            if u.page == "wizard" and u.wstep == "w-welcome":
                seen.append(w.stack.get_visible_child_name())
                u.wizard_next()
                return True
            a = w.canvas.get_allocation()
            if u.wstep == "w-try" and not seen[1:] and a.height > 100:
                seen.append(("try", w.stack.get_visible_child_name(), a.width > 600, w.areas.rects() != []))
                w.set_default_size(936, 702)
                return True
            if seen[1:] and not seen[2:] and w.geom and w.geom[0]:
                seen.append(("turned", a.width < 936 and a.height < 702))
                w.set_default_size(702, 936)
                u.wizard_done()
                u.open_font()
                return True
            sa = ui.Alloc(w.stack.get_width(), w.stack.get_height())
            if seen[2:] and not seen[3:] and u.font is not None and not u.sheet and sa.width < sa.height:
                # a character's sheet on Write more: the writing area inside the sheet
                u.open_char("Q")
                return True
            if seen[2:] and not seen[3:] and u.sheet and w.stack.get_visible_child_name() == "write" and \
                    a.height > 100:
                seen.append(("sheet", u.writer.prompt.text, a.width > 600))
                u.close_char()
                u.export_font()
                return True
            if seen[3:] and not seen[4:] and w.entry.get_visible():
                seen.append(("rename", w.stack.get_visible_child_name(), w.entry.get_margin_top() < sa.height / 2, w.entry.get_text()))
                w.entry.set_text("Garden letters")
                u.export_named()
                seen.append(("named", u.export_name, w.entry.get_visible()))
                # opened again while it runs: the same window, as it is
                second.append(subprocess.Popen([sys.executable, "-c", "import sys; from glassine_hwsamples import ui; "
                                                "sys.exit(ui.App().run(['glassine-handwriting-samples']))"],
                                               env=dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path))))
                return True
            if second and not seen[6:]:
                if second[0].poll() is None or len(acts) < 2:
                    return True
                seen.append(("again", second[0].returncode, acts[-1] is w, u.page))
                u.open_others()
                u.ask_name()
                return True
            if seen[6:] and not seen[7:] and w.name_entry.get_visible():
                ne = w.name_entry
                seen.append(("private", ne.get_input_purpose() == Gtk.InputPurpose.PASSWORD, ne.get_visibility(),
                             bool(ne.get_input_hints() & Gtk.InputHints.NO_SPELLCHECK)))
                ne.set_text("Rose")
                ne.emit("activate")
                return True
            if seen[7:] and not seen[8:] and u.writers.items and not u.busy:
                guest["id"] = u.writers.items[0]["id"]
                seen.append(("added", u.writers.name(guest["id"]), w.name_entry.get_visible(),
                             w.name_entry.get_text()))
                u.open_writer(guest["id"])
                return True
            if seen[8:] and not seen[9:] and u.loaded and u.guest:
                seen.append(("guest", u.page, u.wstep))
                u.guest_done()
                p = u.writer.take()
                u.submit(ink(self.rng, n=max(3, len(p.text))), "device:6.2", (0, 0, 702, 300, 96, 0), p)
                return True
            if seen[9:] and not seen[10:] and not u.busy and u.writer.shown:
                seen.append(("wrote", u.writer.shown.status))
                u.finish()
                return True
            if seen[10:] and u.done and not u.done.get("busy"):
                seen.append(("finished", u.guest, u.done["name"], u.done["samples"], app.win is w))
                app.quit()
                return False
            return True
        GLib.timeout_add(200, step)
        GLib.timeout_add(60000, app.quit)
        app.run(["glassine-handwriting-samples"])
        self.assertEqual(seen, ["full", ("try", "write", True, True), ("turned", True), ("sheet", "Q", True),
                                ("rename", "full", True, ""), ("named", "Garden letters", False),
                                ("again", 0, True, "font"), ("private", True, True, True), ("added", "Rose", False, ""),
                                ("guest", "wizard", "g-hello"), ("wrote", "kept"), ("finished", False, "Rose", 1, True)])
        self.assertEqual(self.e.cli.samples(), [])          # the guest's sample is in their store alone


# ---------------------------------------------------------------- Which one did you write? (spec 009)


def spot_doc(per_kind=8, sid="a1b2c3d4e5f60718", made="2026-11-29", name="Garden pairs", gen="gen-2.1",
             base=100000.0, sizes=None):
    """a hand-made pair set of stand-in strokes. Every coordinate and time is a distinct number
    far above any count, every text and pair id a distinct string, so a search for them can't hit
    a count by chance"""
    sizes = sizes or {k: per_kind for k in SP.KINDS}
    pairs, n = [], 0
    for kind, count in sizes.items():
        for i in range(count):
            n += 1

            def ink(off):
                return {"strokes": [[[base + n * 10 + off + j * 0.125, base + n * 7 + off, base + 5000 + n * 10 + j]
                                     for j in range(4)]]}
            pairs.append({"id": "pairid-%04d" % n, "kind": kind, "text": "stand-in text %d zq" % n, "held_back": True,
                          "own": "ab"[n % 2], "a": ink(0.5), "b": ink(3.5)})
    return {"id": sid, "format": 1, "name": name, "made": made, "generator": gen, "pairs": pairs}


def put_set(folder, doc, raw=None):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "set.json").write_text(raw if raw is not None else json.dumps(doc))
    return folder


def secrets_of(doc):
    """every string and number of the set's text and ink"""
    out = set()
    for p in doc["pairs"]:
        out |= {p["id"], p["text"]}
        for side in ("a", "b"):
            for st in p[side]["strokes"]:
                for pt in st:
                    out |= {repr(v) for v in pt}
    return out


def water(sizes, n):
    """the kinds' shares of n pairs as even as the set allows, worked out the plain way"""
    got = [0] * len(sizes)
    for _ in range(min(n, sum(sizes))):
        i = min((j for j in range(len(sizes)) if got[j] < sizes[j]), key=lambda j: got[j])
        got[i] += 1
    return sorted(got)


class Spot(unittest.TestCase):
    """spec 009: pair sets, rounds, answers and the counts that may leave (toolkit-free)"""

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(prefix="hw-spot-test-"))
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.root = self.dir / "pairs"
        self.ans = str(self.dir / "spot" / "answers.jsonl")

    def scan(self):
        return SP.scan(str(self.root))

    def test_no_set(self):
        self.assertEqual(self.scan(), (None, []))               # no place at all
        self.root.mkdir()
        self.assertEqual(self.scan(), (None, []))
        (self.root / "a-file").write_text("{}")                 # only folders are read
        self.assertEqual(self.scan(), (None, []))

    def test_unusable_sets_have_a_reason(self):
        good = spot_doc(2)                                      # 6 pairs: usable
        put_set(self.root / "good", good)
        put_set(self.root / "damaged-garbage", None, "{not json")
        put_set(self.root / "damaged-empty", None, "")
        put_set(self.root / "damaged-list", None, "[1, 2]")
        (self.root / "damaged-nofile").mkdir()
        bad = spot_doc(3)
        del bad["pairs"][0]["kind"]
        put_set(self.root / "damaged-pair", bad)
        dup = spot_doc(3)
        dup["pairs"][1]["id"] = dup["pairs"][0]["id"]
        put_set(self.root / "damaged-dup", dup)
        for k, v in (("id", 5), ("name", ""), ("made", "yesterday"), ("generator", None), ("pairs", {}), ("format", "1")):
            d = spot_doc(2)
            d[k] = v
            put_set(self.root / ("damaged-" + k), d)
        newer = spot_doc(3)
        newer["format"] = 2
        put_set(self.root / "newer", newer)
        small = spot_doc(1, sizes={"char": 5})
        put_set(self.root / "small", small)
        nohb = spot_doc(3)
        nohb["pairs"][4]["held_back"] = False
        put_set(self.root / "nohb", nohb)
        missing = spot_doc(3)
        del missing["pairs"][2]["held_back"]
        put_set(self.root / "nohb-missing", missing)
        use, found = self.scan()
        self.assertEqual(use["id"], good["id"])
        by = {r["folder"]: r for r in found}
        self.assertTrue(by["good"]["ok"])
        for n, r in by.items():
            if n.startswith("damaged"):
                self.assertEqual((n, r["ok"], r["key"], r["reason"]), (n, False, "damaged", SP.DAMAGED))
        self.assertEqual((by["newer"]["key"], by["newer"]["reason"]), ("newer", SP.NEWER))
        self.assertEqual((by["small"]["key"], by["small"]["reason"]), ("small", SP.small(5)))
        for n in ("nohb", "nohb-missing"):
            self.assertEqual((by[n]["key"], by[n]["reason"]), ("held-back", SP.HELD_BACK))
        # with nothing else installed none is used, and each is listed with its reason
        shutil.rmtree(self.root / "good")
        use, found = self.scan()
        self.assertIsNone(use)
        self.assertTrue(found and all(not r["ok"] and r["reason"] for r in found))
        # a set named in the reason's list is called by the name it gives itself when it can be read
        self.assertEqual({r["folder"]: r["label"] for r in found}["newer"], "Garden pairs")
        self.assertEqual({r["folder"]: r["label"] for r in found}["damaged-garbage"], "damaged-garbage")

    def test_pairs_dropped_or_skipped(self):
        d = spot_doc(3)                                         # 9 pairs
        d["pairs"][0]["b"] = d["pairs"][0]["a"]                 # the imitation reproduced the strokes
        d["pairs"][1]["a"] = {"strokes": []}                    # empty
        d["pairs"][2]["b"] = {"strokes": [[]]}                  # an empty stroke
        d["pairs"][3]["a"]["strokes"][0][1] = [1e9, 2.0, 3.0]   # out of range
        d["pairs"][4]["b"]["strokes"][0][0] = ["x", 2.0]        # not a number
        put_set(self.root / "s", d)
        use, found = self.scan()
        self.assertIsNone(use)                                  # 4 left: too small, and it says what was skipped
        self.assertEqual(found[0]["key"], "small")
        self.assertIn("5 skipped", found[0]["reason"])
        d = spot_doc(4)                                         # 12 pairs: 2 skipped leave 10
        d["pairs"][0]["b"] = d["pairs"][0]["a"]
        d["pairs"][1]["a"] = {"strokes": []}
        put_set(self.root / "s", d)
        use, _ = self.scan()
        self.assertEqual(len(use["pairs"]), 10)
        self.assertEqual(use["skipped"], {"undrawable": 1, "identical": 1})
        self.assertNotIn(d["pairs"][0]["id"], [p["id"] for p in use["pairs"]])
        # exactly six usable pairs are enough
        put_set(self.root / "s", spot_doc(2))
        self.assertEqual(len(self.scan()[0]["pairs"]), 6)

    def test_newest_set_is_used(self):
        put_set(self.root / "old", spot_doc(3, sid="old-set-0001", made="2026-01-05"))
        put_set(self.root / "new", spot_doc(3, sid="new-set-0002", made="2026-11-29T08:00:00Z"))
        put_set(self.root / "mid", spot_doc(3, sid="mid-set-0003", made="2026-06-01"))
        newer = spot_doc(3, sid="fut-set-0004", made="2027-01-01")
        newer["format"] = 9                                     # newer by date, but unreadable: not used
        put_set(self.root / "fut", newer)
        use, found = self.scan()
        self.assertEqual(use["id"], "new-set-0002")
        self.assertEqual(sorted(r["folder"] for r in found if r["ok"]), ["mid", "new", "old"])

    def test_rounds(self):
        rng = random.Random(2009)
        cases = [spot_doc(8), spot_doc(0, sizes={"char": 3, "word": 2, "sentence": 2}),
                 spot_doc(0, sizes={"char": 10, "word": 3, "sentence": 2}), spot_doc(0, sizes={"word": 14}),
                 spot_doc(0, sizes={"char": 6, "sentence": 6}), spot_doc(0, sizes={"char": 4, "word": 4, "sentence": 5})]
        for i, c in enumerate(cases):
            put_set(self.root / ("s%d" % i), c)
        use, found = self.scan()
        sets = [r["set"] for r in found]
        self.assertEqual(len(sets), len(cases))
        for _ in range(1000):
            s = rng.choice(sets)
            ids = [p["id"] for p in s["pairs"]]
            answered = set(rng.sample(ids, rng.randrange(len(ids) + 1)))
            r = SP.make_round(s, answered, random.Random(rng.random()))
            n = min(12, len(ids))
            self.assertEqual(len(r), n)
            self.assertEqual(len({x["pair"] for x in r}), n)                       # each pair once
            kinds = {}
            for p in s["pairs"]:
                kinds.setdefault(p["kind"], []).append(p["id"])
            got = {k: sum(1 for x in r if x["kind"] == k) for k in kinds}
            self.assertEqual(sorted(got.values()), water([len(v) for v in kinds.values()], n))
            for k, v in kinds.items():                                             # unanswered first, within a kind
                fresh = [i for i in v if i not in answered]
                self.assertEqual(sum(1 for x in r if x["kind"] == k and x["pair"] in answered),
                                 max(0, got[k] - len(fresh)))
            left = sum(1 for x in r if x["own_left"])
            self.assertLessEqual(abs(left - (n - left)), 1)
            for x in r:                                                            # the ink is the pair's, on the side said
                p = next(q for q in s["pairs"] if q["id"] == x["pair"])
                self.assertEqual((x["left"], x["right"]), (p["own"], p["imitation"]) if x["own_left"]
                                 else (p["imitation"], p["own"]))
        # the order and the sides are random: rounds from different seeds differ
        orders = {tuple(x["pair"] for x in SP.make_round(sets[0], set(), random.Random(i))) for i in range(20)}
        self.assertGreater(len(orders), 10)
        sides = {tuple(x["own_left"] for x in SP.make_round(sets[2], set(), random.Random(i))) for i in range(20)}
        self.assertGreater(len(sides), 10)
        # once every pair has an answer, pairs come again (a round is still full)
        s = sets[0]
        self.assertEqual(len(SP.make_round(s, {p["id"] for p in s["pairs"]}, random.Random(1))), 12)

    def play(self, s, rng, choose, day="2026-12-01"):
        """a whole round, choose(item) -> left|right|cant -> the round"""
        answered = SP.answered_ids(SP.read_answers(self.ans)[1], s["id"])
        rd = SP.Round(s, SP.make_round(s, answered, rng), self.ans)
        while rd.current():
            rd.answer(choose(rd.current()), day)
        return rd

    def test_answers_rate_cant_tell_repeats(self):
        put_set(self.root / "s", spot_doc(8))
        s = self.scan()[0]
        rng = random.Random(5)
        own = lambda it: "left" if it["own_left"] else "right"
        imi = lambda it: "right" if it["own_left"] else "left"
        pat = []

        def choose(it):
            c = [own, own, imi, lambda it: "cant"][len(pat) % 4](it)
            pat.append(c)
            return c
        r1 = self.play(s, rng, choose)
        self.assertTrue(r1.done)
        # 12 first answers: pattern own, own, imitation, can't tell x3 -> 6 own, 3 imitation, 3 can't tell
        c = SP.total(r1.counts())
        self.assertEqual((c["shown"], c["own"], c["imitation"], c["cant"], c["repeats"]), (12, 6, 3, 3, 0))
        self.assertEqual(SP.rate(c), 67)
        # the second round holds the 12 pairs not answered yet (unanswered first), and fills the rest
        r2 = self.play(s, rng, lambda it: own(it))
        self.assertEqual({x["pair"] for x in r1.items} & {x["pair"] for x in r2.items}, set())
        tot = SP.total(SP.totals(SP.read_answers(self.ans)[1], s["id"]))
        self.assertEqual((tot["shown"], tot["own"], tot["imitation"], tot["cant"], tot["repeats"]), (24, 18, 3, 3, 0))
        # a third round answers pairs again: repeats, kept apart, never in the rate
        r3 = self.play(s, rng, lambda it: imi(it))
        c3 = SP.total(r3.counts())
        self.assertEqual((c3["shown"], c3["own"], c3["imitation"], c3["repeats"]), (0, 0, 0, 12))
        tot = SP.total(SP.totals(SP.read_answers(self.ans)[1], s["id"]))
        self.assertEqual((tot["shown"], tot["own"], tot["imitation"], tot["cant"], tot["repeats"]), (24, 18, 3, 3, 12))
        self.assertEqual(SP.rate(tot), round(100 * 18 / 21))
        # per kind: each of the three has its share of the first answers
        by = SP.totals(SP.read_answers(self.ans)[1], s["id"])
        self.assertEqual([by[k]["shown"] for k in SP.KINDS], [8, 8, 8])
        # an answer holds the set, pair, side of the own ink, choice and day; nothing else of the pair
        rec = SP.read_answers(self.ans)[1][0]
        self.assertEqual(sorted(rec), ["choice", "day", "kind", "own", "pair", "set"])
        self.assertEqual(rec["day"], "2026-12-01")

    def test_cant_tell_is_neither_right_nor_wrong(self):
        put_set(self.root / "s", spot_doc(2))
        s = self.scan()[0]
        rd = self.play(s, random.Random(1), lambda it: "cant")
        c = SP.total(rd.counts())
        self.assertEqual((c["shown"], c["cant"], c["own"], c["imitation"]), (6, 6, 0, 0))
        self.assertIsNone(SP.rate(c))                           # no pair decided: no share

    def test_durable_private_and_undo(self):
        put_set(self.root / "s", spot_doc(8))
        s = self.scan()[0]
        rd = SP.Round(s, SP.make_round(s, set(), random.Random(3)), self.ans)
        self.assertFalse(rd.undo())                             # nothing to take back
        seen = []
        for i in range(4):
            rd.answer("left" if i % 2 else "right", "2026-12-02")
            seen.append(Path(self.ans).read_bytes())            # on disk before anything else happens
            self.assertEqual(len(SP.read_answers(self.ans)[1]), i + 1)
        self.assertEqual(rd.at, 5)
        self.assertEqual(oct(os.stat(self.ans).st_mode & 0o777), "0o600")
        self.assertEqual(oct(os.stat(os.path.dirname(self.ans)).st_mode & 0o777), "0o700")
        # Undo: exactly the last one, and the pair is shown again
        shown = rd.items[3]["pair"]
        self.assertTrue(rd.undo())
        self.assertEqual(Path(self.ans).read_bytes(), seen[2])
        self.assertEqual((rd.at, rd.current()["pair"]), (4, shown))
        self.assertTrue(rd.undo())
        self.assertEqual(Path(self.ans).read_bytes(), seen[1])
        # an answer of an earlier round is not touched by Undo
        rd2 = SP.Round(s, SP.make_round(s, set(), random.Random(4)), self.ans)
        before = Path(self.ans).read_bytes()
        self.assertFalse(rd2.undo())
        self.assertEqual(Path(self.ans).read_bytes(), before)
        # Stop: pairs not answered are not recorded
        rd2.answer("left")
        rd2.stopped = True
        self.assertTrue(rd2.done)
        self.assertEqual(len(SP.read_answers(self.ans)[1]), 3)

    def test_erase(self):
        put_set(self.root / "s1", spot_doc(2, sid="set-one-0001"))
        put_set(self.root / "s2", spot_doc(2, sid="set-two-0002", made="2026-12-01"))
        for sid in ("set-one-0001", "set-two-0002"):
            s = next(r["set"] for r in self.scan()[1] if r["set"]["id"] == sid)
            self.play(s, random.Random(1), lambda it: "left")
        self.assertEqual(len(SP.read_answers(self.ans)[1]), 12)
        self.assertEqual(SP.erase_set_answers(self.ans, "set-one-0001"), 7)       # 6 answers and its name line
        meta, answers = SP.read_answers(self.ans)
        self.assertEqual({a["set"] for a in answers}, {"set-two-0002"})
        self.assertEqual(list(meta), ["set-two-0002"])
        self.assertEqual(SP.erase_answers(self.ans), 6)
        self.assertFalse(os.path.exists(self.ans))
        self.assertEqual(SP.erase_answers(self.ans), 0)
        self.assertEqual(len(self.scan()[1]), 2)                # the sets themselves are untouched

    def test_counts_file_holds_numbers_only(self):
        doc = spot_doc(8)
        put_set(self.root / "s", doc)
        s = self.scan()[0]
        rng = random.Random(8)
        for i in range(3):                                      # 24 first answers, then 12 repeats
            self.play(s, rng, lambda it: ("left", "right", "cant", "left")[rng.randrange(4)])
        meta, answers = SP.read_answers(self.ans)
        out = self.dir / "counts.json"
        SP.write_counts(str(out), SP.count_file(answers, meta, [s]))
        text = out.read_text()
        d = json.loads(text)
        self.assertEqual((d["format"], d["version"]), ("glassine-handwriting-spot-counts", 1))
        self.assertEqual(sorted(d), ["format", "sets", "version"])
        (one,) = d["sets"]
        self.assertEqual(sorted(one), ["generator", "id", "kinds", "name"])
        self.assertEqual((one["id"], one["name"], one["generator"]), (doc["id"], "Garden pairs", "gen-2.1"))
        self.assertEqual(sorted(one["kinds"]), sorted(SP.KINDS))
        for c in one["kinds"].values():
            self.assertEqual(sorted(c), ["cant", "imitation", "own", "repeats", "shown"])
            for v in c.values():
                self.assertTrue(v == "under 5" or (isinstance(v, int) and v >= 5), v)
        self.assertEqual(sum(c["shown"] for c in one["kinds"].values()), 24)
        # no string and no number of the set's text or ink is anywhere in the file; the day is not either
        for needle in secrets_of(doc) | {"2026-12-01", "pairid", "stand-in", SP.today()}:
            self.assertNotIn(needle, text, needle)
        # the numbers that are there are counts (small); the ink's are all far beyond
        nums = [v for c in one["kinds"].values() for v in c.values() if isinstance(v, int)]
        self.assertTrue(nums and max(nums) < 100000)

    def test_counts_under_five_and_removed_sets(self):
        put_set(self.root / "s", spot_doc(2))
        s = self.scan()[0]
        self.play(s, random.Random(1), lambda it: "left")
        meta, answers = SP.read_answers(self.ans)
        shutil.rmtree(self.root / "s")                          # the set is gone: its answers are kept and counted
        d = SP.count_file(answers, meta, [])
        self.assertEqual((d["sets"][0]["name"], d["sets"][0]["generator"]), ("Garden pairs", "gen-2.1"))
        for c in d["sets"][0]["kinds"].values():
            self.assertEqual(set(c.values()), {"under 5"})      # 2 of each kind: under 5, zero too
        self.assertEqual(SP.under(5), 5)
        self.assertEqual(SP.under(4), "under 5")
        self.assertEqual(SP.under(0), "under 5")
        # the answers come back on the result when the set is installed again
        put_set(self.root / "s", spot_doc(2))
        s = self.scan()[0]
        self.assertEqual(SP.total(SP.totals(SP.read_answers(self.ans)[1], s["id"]))["shown"], 6)

    def test_layout_fits_and_treats_inks_alike(self):
        words = [[(0.0, 0.0), (400.0, 30.0)], [(500.0, 5.0), (900.0, 60.0)], [(1000.0, 0.0), (1500.0, 40.0)],
                 [(1600.0, 10.0), (2000.0, 50.0)]]
        for kind in SP.KINDS:
            for w, h in ((300, 500), (500, 300), (100, 100)):
                lay = SP.layout_ink(words, kind, w, h)
                pts = [p for st in lay for p in st]
                self.assertTrue(all(-1e-6 <= x <= w + 1e-6 and -1e-6 <= y <= h + 1e-6 for x, y in pts), (kind, w, h))
        self.assertEqual(len(SP.layout_ink(words, "word", 300, 500)), 4)
        # a sentence wraps (more than one line: the strokes' y positions fall in separate bands)
        ys = sorted({round(st[0][1]) for st in SP.layout_ink(words, "sentence", 300, 500)})
        self.assertGreater(len(ys), 1)

    def test_no_network_no_samples_store(self):
        src = (ROOT / "glassine_hwsamples" / "spot.py").read_text()
        for bad in ("socket", "urllib", "http", "subprocess", "import client", "from . import client", "flow"):
            self.assertNotIn(bad, src.replace("handwriting-spot", ""), bad)


class SpotIsolation(Case):
    """the set, the answers and the counts reach no sample export, contribution or erase (spec 009
    FR-007, FR-016; the repository rule that a change touching samples has a test of them)"""

    def test_not_in_exports_or_contribution(self):
        doc = spot_doc(8)
        root = Path(os.environ["XDG_DATA_HOME"]) / "glassine" / "handwriting-pairs"
        put_set(root / "s", doc)
        use, _ = SP.scan()
        st = flow.State()
        st.set = "words"
        w = self.e.writer(st)
        self.e.cli.donation_start("CC-BY-4.0")
        w.state.donating = True
        sh, _ = self.write(w)
        self.assertTrue(sh.sample_id and sh.donated_id)
        rd = SP.Round(use, SP.make_round(use, set(), random.Random(1)))
        while rd.current():
            rd.answer("left")
        meta, answers = SP.read_answers()
        counts = self.e.dir / "counts.json"
        SP.write_counts(str(counts), SP.count_file(answers, meta, [use]))
        export, contribution = self.e.dir / "export.jsonl", self.e.dir / "donation.jsonl"
        self.e.cli.export(str(export))
        self.e.cli.donation_write(str(contribution))
        needles = secrets_of(doc) | {doc["id"], "Garden pairs", "gen-2.1", "handwriting-pairs", "handwriting-spot"}
        for f in (export, contribution):
            text = f.read_text()
            self.assertIn(sh.prompt.text, text)
            for n in needles:
                self.assertNotIn(n, text, (f.name, n))
        # the samples listing and the counts of the store know nothing of them
        self.assertEqual([r[0] for r in self.e.cli.samples()], [sh.sample_id])
        # erasing the samples (the store's own erase) leaves the sets alone; the answers go with the UI's Erase all
        self.e.cli.erase()
        self.assertTrue((root / "s" / "set.json").exists())
        self.assertTrue(os.path.exists(SP.answers_path()))
        # the answers and the sets live beside the store, not in it
        data = Path(os.environ["XDG_DATA_HOME"]) / "glassine"
        self.assertEqual(Path(SP.sets_dir()).parent, data)
        self.assertEqual(Path(SP.answers_path()).parent.parent, data)
        self.assertFalse(counts.read_text() == "")


class SpotPages(PagesBase):
    """the screens and what the person does on them (needs GTK and glassine_ui)"""

    def sets_in(self, *docs):
        root = Path(SP.sets_dir())
        for i, d in enumerate(docs):
            put_set(root / ("set%d" % i), d)

    def open_spot(self, u):
        u.wizard_done()
        u.start_spot()
        self.settle(u, lambda: u.spot and u.spot["phase"] != "load")

    def paint(self, u, size=(702, 936)):
        import cairo
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)
        hits = self.U.paint(cairo.Context(surf), u, *size)
        surf.flush()
        return bytes(surf.get_data()), hits

    def test_no_set_page(self):
        from glassine_hwsamples import pages
        u = self.make()
        self.open_spot(u)
        self.assertEqual(u.spot["phase"], "none")
        self.assertEqual((u.page, u.best), ("font", "spot"))
        for size in ((702, 936), (1248, 702)):
            _, hits = self.paint(u, size)
            below = [b for b in hits.boxes if b[1] > 140]
            self.assertEqual(len(below), 1, size)                # nothing to tap but the way back
            below[0][4]()
            self.assertEqual(u.best, "font")                     # ... to the font page
            u.start_spot()
            self.settle(u, lambda: u.spot and u.spot["phase"] != "load")
        # damaged, newer, too small, no held-back declaration: the same page, each with its reason
        bad = spot_doc(3)
        bad["format"] = 3
        small = spot_doc(1, sizes={"word": 4}, sid="small-set-01")
        nohb = spot_doc(3, sid="nohb-set-001")
        nohb["pairs"][0]["held_back"] = False
        self.sets_in(bad, small, nohb)
        put_set(Path(SP.sets_dir()) / "broken", None, "{")
        u.start_spot()
        self.settle(u, lambda: u.spot and u.spot["phase"] != "load")
        self.assertEqual(u.spot["phase"], "none")
        self.assertEqual(sorted(x["reason"] for x in u.spot["unused"]),
                         sorted([SP.NEWER, SP.small(4), SP.HELD_BACK, SP.DAMAGED]))
        self.assertEqual(len([b for b in self.paint(u)[1].boxes if b[1] > 140]), 1)

    def test_round_screen_gives_no_feedback(self):
        from glassine_hwsamples import pages
        self.sets_in(spot_doc(8))
        u = self.make()
        self.open_spot(u)
        rd = u.spot["round"]
        self.assertEqual((u.spot["phase"], rd.n), ("round", 12))
        self.assertEqual(pages.spot_controls(u), ["Left", "Right", "Can’t tell", "Undo", "Stop"])
        for size in ((702, 936), (1248, 702)):
            _, hits = self.paint(u, size)
            below = [b for b in hits.boxes if b[1] > 140]
            self.assertEqual(len(below), 4 if not rd.made else 5, size)   # two cards, Can't tell, Stop (and Undo)
            self.assertTrue(all(b[3] >= 48 for b in below), size)
        # a tap shows nothing but the next pair: left or right or can't tell, one repaint, same picture
        calls = []
        u.redraw = lambda: calls.append(1)
        pics = []
        for choice in ("left", "right", "cant"):
            u2 = self.make()
            u2.wizard_done()
            u2.redraw = lambda: None
            u2.best, u2.page, u2.tab = "spot", "font", "font"
            r2 = SP.Round(rd.set, [dict(x) for x in rd.items], rd.path)
            r2.answer("left")
            u2.spot = {"phase": "round", "set": rd.set, "round": r2}
            u2.redraw = lambda: calls.append(1)
            before = self.paint(u2)[0]
            n = len(calls)
            u2.spot_answer(choice)
            self.assertEqual(len(calls) - n, 1)                  # one repaint
            pics.append(self.paint(u2)[0])
            self.assertNotEqual(pics[-1], before)                # the next pair
            self.assertEqual(u2.msg, "")
            SP.erase_answers()
        self.assertEqual(pics[0], pics[1])                       # whatever was answered, the screen is the same
        self.assertEqual(pics[1], pics[2])

    def test_which_ink_is_which_is_not_drawn(self):
        """a round whose own inks are on the other sides draws the same screen"""
        self.sets_in(spot_doc(8))
        u = self.make()
        self.open_spot(u)
        rd = u.spot["round"]
        a = self.paint(u)
        flipped = [dict(x, own_left=not x["own_left"]) for x in rd.items]
        u.spot["round"] = SP.Round(rd.set, flipped, rd.path)
        b = self.paint(u)
        self.assertEqual(a[0], b[0])
        self.assertEqual([x[:4] for x in a[1].boxes], [x[:4] for x in b[1].boxes])
        self.assertNotEqual(a[0], self.paint(self.make())[0])    # (the pictures do show something)

    def run_round(self, u, answers):
        for c in answers:
            u.spot_answer(c)

    def test_round_result_export_erase(self):
        doc = spot_doc(8)
        self.sets_in(doc)
        u = self.make()
        self.open_spot(u)
        rd = u.spot["round"]
        items = list(rd.items)
        # answer 11 pairs, undo the last answer, answer it again differently, then Stop after the 11th
        for i, it in enumerate(items[:11]):
            u.spot_answer("left" if it["own_left"] else "right" if i % 3 else "cant")
        u.spot_undo()
        self.assertEqual(rd.at, 11)
        self.assertEqual(len(SP.read_answers()[1]), 10)
        it = items[10]
        u.spot_answer("left" if it["own_left"] else "right")
        u.spot_stop()
        self.assertEqual(u.spot["phase"], "result")
        self.assertEqual(len(SP.read_answers()[1]), 11)
        c = SP.total(u.spot["counts"])
        self.assertEqual(c["shown"], 11)
        for size in ((702, 936), (1248, 702)):
            _, hits = self.paint(u, size)
            self.assertTrue(all(0 <= x and x + w <= size[0] + 1 and 0 <= y and y + h <= size[1] + 1
                                for x, y, w, h, _ in hits.boxes), size)
        # Export the counts: a file of numbers in Documents › Handwriting, away from the samples' export names
        docs = Path(os.environ["HOME"]) / "Documents"
        with mock.patch.object(self.U, "documents_dir", return_value=str(docs)):
            u.spot_export()
        f = docs / "Handwriting" / "handwriting-spot-counts-1.json"
        self.assertTrue(f.exists())
        text = f.read_text()
        for n in secrets_of(doc):
            self.assertNotIn(n, text)
        self.assertFalse(f.name.startswith("handwriting-samples-"))
        # Erase these answers: asked once, then only this set's answers go
        other = SP.Round(dict(rd.set, id="other-set-0009"), [], rd.path)
        SP.append_answer(rd.path, {"set": "other-set-0009", "pair": "p", "kind": "word", "own": "left", "choice": "left",
                                   "day": "2026-12-01"}, {"id": "other-set-0009", "name": "Other", "generator": "1"})
        u.ask_erase_spot()
        self.assertEqual(u.confirm[0], "Erase these answers?")
        u.confirm[3]()
        self.assertEqual({a["set"] for a in SP.read_answers()[1]}, {"other-set-0009"})
        self.assertIsNone(u.confirm)

    def test_erase_all_erases_answers(self):
        self.sets_in(spot_doc(8))
        u = self.make()
        self.open_spot(u)
        u.spot_answer("left")
        self.assertEqual(len(SP.read_answers()[1]), 1)
        u.refresh()
        self.settle(u)
        u.erase_all()
        self.settle(u)
        self.assertEqual(SP.read_answers()[1], [])
        self.assertTrue((Path(SP.sets_dir()) / "set0" / "set.json").exists())     # the sets stay

    def test_removed_set_ends_the_round(self):
        self.sets_in(spot_doc(8))
        u = self.make()
        self.open_spot(u)
        u.spot_answer("left")
        shutil.rmtree(Path(SP.sets_dir()) / "set0")
        u.spot_answer("left")                                   # the set is gone: as Stop, with what was answered
        self.assertEqual(u.spot["phase"], "result")
        self.assertEqual(len(SP.read_answers()[1]), 1)
        # none answered and the set removed: the no-set page
        SP.erase_answers()
        self.sets_in(spot_doc(8))
        u.start_spot()
        self.settle(u, lambda: u.spot and u.spot["phase"] == "round")
        shutil.rmtree(Path(SP.sets_dir()) / "set0")
        u.spot_stop()
        self.settle(u, lambda: u.spot and u.spot["phase"] != "load")
        self.assertEqual(u.spot["phase"], "none")

    def test_guest_has_no_row(self):
        from glassine_hwsamples import look
        u = self.U.demo("guest.write")
        self.assertTrue(u.guest)
        u.start_spot()
        self.assertIsNone(u.spot)
        self.assertNotEqual(u.best, "spot")
        self.assertNotIn("font", [t[0] for t in look.GUEST_TABS])        # no Autograph tab, so no row on it
        # the owner's font page has the row, on whichever of its pages it falls (a page split in several)
        o = self.U.demo("font.current")
        _, hits = self.paint(o)
        found = [getattr(f, "__func__", None) for *_, f in hits.boxes]
        for name, (v, _, n) in list(o.flow.items()):
            for k in range(1, n):
                o.flow[name] = (v, k, n)
                _, hits = self.paint(o)
                found += [getattr(f, "__func__", None) for *_, f in hits.boxes]
        self.assertIn(o.start_spot.__func__, found)

    def test_screens_in_each_voice_fit(self):
        import cairo
        for voice in ("white", "editorial", "stationery", "scrapbook"):
            for size in ((702, 936), (1248, 702)):
                for s in [x for x in self.U.SCREENS if x.startswith("best.spot")]:
                    u = self.U.demo(s, voice)
                    hits = self.U.paint(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)), u, *size)
                    below = [b for b in hits.boxes if b[1] > 100]
                    self.assertTrue(below, (voice, size, s))
                    for x, y, w, h, _ in below:
                        self.assertTrue(0 <= x and x + w <= size[0] + 1 and 0 <= y and y + h <= size[1] + 1,
                                        (voice, size, s, x, y, w, h))



class GenKit(PagesBase):
    """spec 010 FR-014, the generated lines page on the real recognizer: a random-weight generator and made-up
    ink as recognizer/tests/test_kit.py has them (the page's states, the limits, the switch, a run by hand, the list,
    each removal asked once, nothing of a line in a sample's way). Needs GTK and glassine_ui"""

    def setUp(self):
        PagesBase.setUp(self)
        rt = ROOT.parent / "recognizer" / "tests"
        sys.path.insert(0, str(rt))
        self.addCleanup(sys.path.remove, str(rt))
        import mkrefs
        self.mkrefs = mkrefs
        self.gen = self.e.dir / "generator"
        self.gen.mkdir()
        subprocess.run([sys.executable, str(rt / "mkgen.py"), str(self.gen / "generator.ghg"), "--seed", "7", "--scale", "2.0"],
                       check=True)
        subprocess.run([sys.executable, str(rt / "mkgq.py"), str(self.gen / "generator.ghq")], check=True)
        self.set_env("GLASSINE_HANDWRITING_GENERATOR", str(self.gen))
        (self.e.dir / "models" / "en" / "prompts" / "kit.txt").write_text(
            "hello world\nlittle things\nquick brown fox\nwhile dogs jump\nhappy ink\nlazy sleepy cat\n")
        self.store = self.e.dir / "data" / "glassine" / "handwriting"

    def set_env(self, k, v):
        os.environ[k] = v
        self.e.env[k] = v

    def charging(self, on):
        (self.e.dir / "power" / "battery" / "status").write_text("Charging\n" if on else "Discharging\n")

    def import_samples(self, n, seed=5):
        f = self.e.dir / ("in-%d.jsonl" % seed)
        with open(f, "w") as o:
            o.write('{"format":"glassine-handwriting-export","version":1}\n')
            for i, smp in enumerate(self.mkrefs.lines(n, seed)):
                o.write(json.dumps({"sample": smp, "client": "t", "confirmed": 1000 + i, "source": "prompted"}) + "\n")
        self.e.cli.import_(str(f))

    def kit(self, *a):
        return subprocess.run([BIN, "kit", *a], capture_output=True, text=True, env=self.e.env, check=True).stdout

    def make_lines(self, n):
        self.kit("run", "-f", "--max-lines", str(n))

    def page(self, u):
        """the page as the person sees it now (the UI's state through gen.describe)"""
        g = u.gen
        return GN.describe(g["st"], g["lines"], g["charging"], bool(u.gen_running), stoppable=u.gen_can_stop())

    def open_gen(self, u):
        u.wizard_done()
        u.start_gen()
        self.settle(u, lambda: u.gen and u.gen["phase"] != "load")
        return u

    def paint(self, u, size=(702, 936)):
        import cairo
        hits = self.U.paint(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)), u, *size)
        return hits

    def texts(self, u, size=(702, 936)):
        """every string the page draws"""
        from glassine_hwsamples import pages
        seen = []
        real = pages.PT.text

        def spy(cr, text, *a, **kw):
            seen.append(text)
            return real(cr, text, *a, **kw)
        with mock.patch.object(pages.PT, "text", spy):
            self.paint(u, size)
        return seen

    def spy_rows(self, u, size):
        """how many tags and inks the list draws (the paint probes first: a whole number of pages of rows)"""
        from glassine_hwsamples import pages
        n = {"tag": 0, "ink": 0}
        tag, ink = pages.gen_tag, pages.gen_ink

        def t(*a, **kw):
            n["tag"] += 1
            return tag(*a, **kw)

        def i(*a, **kw):
            n["ink"] += 1
            return ink(*a, **kw)
        with mock.patch.object(pages, "gen_tag", t), mock.patch.object(pages, "gen_ink", i):
            self.paint(u, size)
        return n["tag"], n["ink"]

    def test_row_on_the_font_page_and_not_for_a_guest(self):
        o = self.U.demo("font.current")
        hits = self.paint(o, (702, 1500))               # (a window tall enough to hold the page whole: a shorter one shows it in pages)
        self.assertIn(o.start_gen.__func__, [getattr(f, "__func__", None) for *_, f in hits.boxes])
        g = self.U.demo("guest.write")
        self.assertTrue(g.guest)
        g.start_gen()
        self.assertIsNone(g.gen)
        self.assertNotEqual(g.best, "gen")

    def test_states(self):
        """every state of `kit status` has a page; the boards' states, and the ones no board has, close to one"""
        self.import_samples(8)
        u = self.make()
        # no generator installed
        self.set_env("GLASSINE_HANDWRITING_GENERATOR", str(self.e.dir / "nowhere"))
        self.open_gen(u)
        d = self.page(u)
        self.assertEqual((u.gen["st"]["state"], d["key"]), ("no-generator", "none"))
        self.assertEqual(d["title"], "The handwriting generator isn’t installed")
        self.assertFalse(d["full"])
        self.assertEqual(d["button"][:2], ("Back", "back"))
        # not usable: no board says so; the page of the missing generator with its own sentence
        self.set_env("GLASSINE_HANDWRITING_GENERATOR", str(self.gen))
        (self.gen / "generator.ghq").write_bytes(b"nope")
        u.start_gen()
        self.settle(u, lambda: u.gen and u.gen["phase"] != "load")
        d = self.page(u)
        self.assertEqual((u.gen["st"]["state"], d["key"]), ("generator-unusable", "none"))
        self.assertNotEqual(d["title"], "The handwriting generator isn’t installed")
        subprocess.run([sys.executable, str(ROOT.parent / "recognizer" / "tests" / "mkgq.py"), str(self.gen / "generator.ghq")],
                       check=True)
        # too few samples: how many more, waiting not an error
        u.start_gen()
        self.settle(u, lambda: u.gen and u.gen["phase"] != "load")
        d = self.page(u)
        have = u.gen["st"]["samples"][0]
        self.assertEqual((u.gen["st"]["state"], d["key"]), ("waiting", "few"))
        self.assertEqual(d["text"], "Write %d more prompts so lines can be written in your hand." % (20 - have))
        self.assertEqual(d["few"][1], "%d of 20 samples" % have)
        self.assertEqual(d["button"][:2], ("Write prompts", "prompts"))
        self.assertIn("Writing lines waits. Nothing is wrong.", self.texts(u))
        u.gen_prompts()
        self.assertEqual(u.page, "write")
        # enough: ready while charging, waiting for the charger when not
        self.import_samples(60, seed=6)
        self.charging(True)
        u = self.make()
        self.open_gen(u)
        d = self.page(u)
        self.assertEqual((u.gen["st"]["state"], d["key"]), ("ready", "ready"))
        self.assertEqual(d["button"], ("Write lines now", "run", True, True))
        self.assertEqual([m["kind"] for m in d["meters"]], ["minutes", "mib"])
        self.charging(False)
        u.start_gen()
        self.settle(u, lambda: u.gen and u.gen["phase"] != "load")
        d = self.page(u)
        self.assertEqual((u.gen["st"]["state"], d["key"]), ("ready", "wait"))
        self.assertEqual(d["title"], "Waiting for the charger")
        self.assertFalse(d["button"][2])                         # a run by hand is unavailable and says why
        self.assertEqual(d["foot"], "A run by hand needs the charger.")
        u.gen_run()
        self.assertFalse(u.gen_running)
        self.charging(True)
        # the switch off keeps what exists; learning off is a state no board has and reads as off
        self.make_lines(3)
        u.start_gen()
        self.settle(u, lambda: u.gen and u.gen["phase"] != "load")
        u.gen_toggle()
        self.settle(u, lambda: u.gen["st"]["switch"] == "off")
        d = self.page(u)
        self.assertEqual((d["key"], d["title"]), ("off", "Writing lines is off"))
        self.assertIn("The 3 lines that exist are kept", d["text"])
        self.assertFalse(d["button"][2])
        u.gen_toggle()
        self.settle(u, lambda: u.gen["st"]["switch"] == "on")
        self.e.cli.run("learning", "off")
        u.start_gen()
        self.settle(u, lambda: u.gen and u.gen["phase"] != "load")
        self.assertEqual((u.gen["st"]["state"], self.page(u)["key"]), ("learning-off", "off"))
        self.e.cli.run("learning", "on")
        # the limits: the time and the space, stepped as the boards step them, the states they reach
        u.start_gen()
        self.settle(u, lambda: u.gen and u.gen["phase"] != "load")
        u.gen_limit("minutes", -1)
        self.settle(u, lambda: u.gen["st"]["time"][1] == 75 * 60)
        u.gen_limit("mib", 1)
        self.settle(u, lambda: u.gen["st"]["space"][1] == 250 * 1048576)
        self.assertEqual(self.kit("limits"), "minutes\t75\nmib\t250\n")
        day = time.strftime("%Y%m%d")
        (self.store / "kit.budget").write_text("%s %d\n" % (day, 90 * 60 * 1000))
        u.start_gen()
        self.settle(u, lambda: u.gen and u.gen["phase"] != "load")
        d = self.page(u)
        self.assertEqual((u.gen["st"]["state"], d["key"]), ("limit-time", "limit"))
        self.assertEqual(d["title"], "Stopped for today: time limit reached")
        self.assertIn("90 of 75 minutes", d["text"])
        self.assertIn("90 of 75 minutes: used up", d["meters"][0]["text"])
        (self.store / "kit.budget").write_text("20200101 1\n")
        self.e.cli.kit_limits(mib=0)
        u.start_gen()
        self.settle(u, lambda: u.gen and u.gen["phase"] != "load")
        d = self.page(u)
        self.assertEqual((u.gen["st"]["state"], d["key"]), ("limit-space", "limit-space"))
        self.assertEqual(d["title"], "Stopped: the space limit is reached")
        self.assertIn("Nothing is removed by itself", d["text"])
        self.assertTrue(d["meters"][1]["text"].endswith(": full"))
        self.assertFalse(d["button"][2])
        self.e.cli.kit_limits(minutes=90, mib=200)
        self.assertEqual(GN.step("minutes", 15, -1), 15)         # the steppers stop at the boards' ends
        self.assertEqual(GN.step("minutes", 240, 1), 240)
        self.assertEqual(GN.step("mib", 1000, 1), 1000)
        self.assertEqual(GN.step("mib", 50, -1), 50)

    def test_done_has_nothing_to_add(self):
        """lines enough (`done`) is the ready page with the run by hand unavailable"""
        st = {"state": "done", "generator": ("usable", "x"), "switch": "on", "samples": (60, 20, 0), "lines": (255, 255, 9),
              "last": 0, "rejected": 0, "time": (0, 5400), "space": (9, 209715200), "stop": ("done", 0)}
        d = GN.describe(st, [], True, False)
        self.assertEqual((d["key"], d["button"][2]), ("ready", False))

    def test_run_by_hand(self):
        self.import_samples(60)
        self.charging(True)
        self.set_env("GLASSINE_HANDWRITING_KIT_SLOW", "300")
        u = self.make()
        self.open_gen(u)
        u.gen_run()
        self.assertTrue(u.gen_running)
        d = self.page(u)
        self.assertEqual((d["key"], d["title"], d["button"][:2]), ("run", "Writing lines now", ("Stop", "stop")))
        self.assertIn("Stop", self.texts(u))
        t0 = time.time()
        while len(self.e.cli.kit_list()) < 2 and time.time() - t0 < 30:
            time.sleep(0.1)
        n = len(self.e.cli.kit_list())
        self.assertGreaterEqual(n, 2)
        u.gen_stop()
        self.settle(u, lambda: not u.gen_running and u.gen["st"]["stop"][0] != "-", limit=30)
        self.assertGreaterEqual(len(u.gen["lines"]), n)           # what it had finished stays
        self.assertEqual(self.page(u)["key"], "ready")
        # the charger comes out during a run: it ends by itself, the page says waiting
        u.gen_run()
        self.assertTrue(u.gen_running)
        time.sleep(1)
        self.charging(False)
        self.settle(u, lambda: not u.gen_running, limit=30)
        self.assertEqual(self.page(u)["key"], "wait")

    def test_run_started_outside_the_app(self):
        """a run of another client shows gen.run too; Stop sends it SIGTERM (same user), and is off for another user's"""
        import subprocess
        self.import_samples(60)
        self.charging(True)
        self.set_env("GLASSINE_HANDWRITING_KIT_SLOW", "300")
        u = self.make()
        self.open_gen(u)
        self.assertEqual(self.page(u)["key"], "ready")
        p = subprocess.Popen([os.environ["HW_BIN"], "kit", "run"], env=self.e.env, stdout=subprocess.PIPE, text=True)
        try:
            t0 = time.time()
            while self.e.cli.kit_status(u.gen_lang())["running"] != p.pid and time.time() - t0 < 30:
                time.sleep(0.1)
            u.gen_refresh()
            self.settle(u, lambda: u.gen["st"]["running"] == p.pid)
            self.assertFalse(u.gen_running)                          # not this app's own run
            d = self.page(u)
            self.assertEqual((d["key"], d["button"][:3]), ("run", ("Stop", "stop", True)))
            u.gen_run()                                              # no second run beside it
            self.assertFalse(u.gen_running)
            # another user's process: Stop is disabled and sends nothing
            real = os.getuid
            os.getuid = lambda: real() + 1
            try:
                self.assertFalse(self.page(u)["button"][2])
                u.gen_stop()
            finally:
                os.getuid = real
            time.sleep(0.5)
            self.assertIsNone(p.poll())
            u.gen_stop()                                             # the same user's: SIGTERM
            p.wait(timeout=10)
            self.settle(u, lambda: u.gen["st"]["running"] == 0, limit=30)
            self.assertNotEqual(self.page(u)["key"], "run")
        finally:
            if p.poll() is None:
                p.kill()

    def test_list_marks_every_line_generated(self):
        self.import_samples(60)
        self.make_lines(7)
        u = self.make()
        self.open_gen(u)
        u.gen_open_list()
        self.assertEqual(u.gen["phase"], "list")
        self.paint(u)                                            # drawing the rows asks for their ink
        self.settle(u, lambda: len(u.gen["inks"]) >= 5)
        for size, per in (((702, 936), 5), ((1248, 702), 4)):
            u.gen["gp"] = 0
            seen = self.texts(u, size)
            tags, inks = self.spy_rows(u, size)
            self.assertGreater(tags, 0)
            self.assertEqual(tags, inks, size)                      # no ink is drawn without its tag
            self.assertEqual(tags % per, 0, size)                   # a whole page of rows (the paint probes, then draws)
            self.assertIn("Generated", self.texts(u, size))
            ids = {ln[0] for ln in GN.rows_shown(u.gen["lines"], 0, per)}
            self.assertTrue(all(u.gen["inks"].get(i) for i in ids if i in u.gen["inks"]))
        u.gen["gp"] = 1
        tags, inks = self.spy_rows(u, (702, 936))
        self.assertEqual((tags % 2, inks), (0, tags))             # the other two rows, each with its tag
        # the way back, and none of it in a sample's way
        u.gen_back()
        self.assertEqual(u.gen["phase"], "page")
        ids = {ln[0] for ln in u.gen["lines"]}
        self.assertTrue(ids)
        self.assertFalse(ids & {s[0] for s in self.e.cli.samples()})
        self.assertFalse(ids & set(u.inks.keys()))

    def test_remove_one_is_asked_once(self):
        self.import_samples(60)
        self.make_lines(4)
        u = self.make()
        self.open_gen(u)
        u.gen_open_list()
        self.settle(u)
        before = [s for s in self.e.cli.samples()]
        newest = u.gen["lines"][-1][0]
        u.gen_ask_one(newest)
        self.assertEqual(u.confirm[0], "Remove this line?")
        self.assertEqual(u.confirm[2], "Remove")
        self.assertEqual(u.confirm[4], "Keep it")
        # Keep it: nothing is removed
        hits = self.paint(u)
        keep = [f for *_, f in hits.boxes if f == u.cancel_confirm]
        self.assertTrue(keep)
        keep[0]()
        self.assertEqual(len(self.e.cli.kit_list()), 4)
        # Remove: that line, once, no second question
        u.gen_ask_one(newest)
        u.confirm[3]()
        self.assertIsNone(u.confirm)
        self.settle(u, lambda: len(u.gen["lines"]) == 3)
        self.assertNotIn(newest, [ln[0] for ln in u.gen["lines"]])
        self.assertEqual(len(self.e.cli.kit_list()), 3)
        self.assertEqual(before, self.e.cli.samples())             # never a sample

    def test_remove_all_is_asked_once(self):
        self.import_samples(60)
        self.make_lines(4)
        u = self.make()
        self.open_gen(u)
        u.gen_open_list()
        self.settle(u)
        u.gen_ask_all()
        self.assertEqual(u.confirm[0], "Remove all 4 generated lines?")
        self.assertEqual((u.confirm[2], u.confirm[4]), ("Remove all", "Keep them"))
        u.cancel_confirm()
        self.assertEqual(len(self.e.cli.kit_list()), 4)
        samples = self.e.cli.samples()
        letters = self.e.cli.run("letters", "status", check=False)
        u.gen_ask_all()
        u.confirm[3]()
        self.settle(u, lambda: not u.gen["lines"])
        self.assertEqual(self.e.cli.kit_list(), [])
        self.assertEqual(samples, self.e.cli.samples())
        self.assertEqual(letters, self.e.cli.run("letters", "status", check=False))
        self.assertIn("No generated lines.", self.texts(u))
        d = self.page(u)
        self.assertEqual(d["total"], 0)

    def test_nothing_of_a_line_leaves_with_the_samples(self):
        """an export, a contribution and the earlier samples never hold a generated line (the recognizer refuses
        them; the page adds no way round)"""
        self.import_samples(60)
        self.make_lines(3)
        ids = [ln[0] for ln in self.e.cli.kit_list()]
        out = self.e.dir / "export.jsonl"
        self.e.cli.export(str(out))
        body = out.read_text()
        self.assertTrue(all(i not in body for i in ids))
        self.assertNotIn("synthetic", body)
        self.assertTrue(all(i not in str(self.e.cli.donation_earlier()) for i in ids))
        self.assertTrue(all(i not in [s[0] for s in self.e.cli.samples()] for i in ids))
        # the page's client has only the kit's own verbs for lines: no donation or confirm goes through them
        for name in dir(client.Cli):
            if name.startswith("kit_"):
                self.assertNotIn("donat", name)
        r = subprocess.run([BIN, "donation", "add", ids[0]], capture_output=True, text=True, env=self.e.env)
        self.assertNotEqual(r.returncode, 0)

    def test_screens_in_each_voice_fit(self):
        import cairo
        for voice in ("white", "editorial", "stationery", "scrapbook"):
            for size in ((702, 936), (1248, 702)):
                for s in [x for x in self.U.SCREENS if x.startswith("gen.")]:
                    u = self.U.demo(s, voice)
                    hits = self.U.paint(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)), u, *size)
                    below = [b for b in hits.boxes if b[1] > 100]
                    self.assertTrue(below, (voice, size, s))
                    for x, y, w, h, _ in below:
                        self.assertTrue(0 <= x and x + w <= size[0] + 1 and 0 <= y and y + h <= size[1] + 1,
                                        (voice, size, s, x, y, w, h))

    def test_the_boards_numbers_and_words(self):
        """the demo screens carry the boards' figures and sentences"""
        u = self.U.demo("gen.ready")
        d = self.page(u)
        self.assertEqual([x[0] for x in d["stats"]], ["412", "188", "38.4", "17"])
        self.assertEqual([m["text"] for m in d["meters"]], ["34 of 90 minutes", "38.4 of 200 MiB"])
        self.assertIn("Last made today, 03:12.", d["text"])
        self.assertEqual(d["list_sub"], "600 in all, marked Generated, never counted as yours")
        for s, key in (("run", "run"), ("wait", "wait"), ("off", "off"), ("limit", "limit"), ("limit-space", "limit-space"),
                       ("few", "few"), ("none", "none")):
            self.assertEqual(self.page(self.U.demo("gen." + s))["key"], key, s)
        self.assertEqual(self.U.demo("gen.remove").confirm[0], "Remove this line?")
        self.assertEqual(self.U.demo("gen.remove-all").confirm[0], "Remove all 600 generated lines?")
        self.assertEqual(self.U.demo("gen.list").gen["phase"], "list")


class Drawn(unittest.TestCase):
    """every screen of the design draws, in each voice and turned (needs GTK and glassine_ui)"""

    def test_screens(self):
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from glassine_hwsamples import ui
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK or glassine_ui: %s" % e)
        import cairo
        for voice in ("white", "editorial", "stationery", "scrapbook"):
            for size in ((702, 936), (1248, 702)):
                for s in ui.SCREENS:
                    u = ui.demo(s, voice)
                    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)
                    hits = ui.paint(cairo.Context(surf), u, *size)
                    self.assertTrue(hits.boxes, (voice, size, s))
                    for x, y, w, h, _ in hits.boxes:
                        if (w, h) != size:                    # a dialog's backdrop
                            self.assertTrue(0 <= x and x + w <= size[0] + 1 and 0 <= y and y + h <= size[1] + 1,
                                            (voice, size, s, x, y, w, h))

    def test_opened_sample_states(self):
        """a sample opened in the sheet, drawn in each state, upright and turned: a failed check
        while it is written again (the writing area keeps its room, Cancel waits while it is
        checked), written again, one that can't be used (no Leave out, its reason), one left
        out (Put back)"""
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from glassine_hwsamples import pages, ui
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK or glassine_ui: %s" % e)
        import cairo

        def drawn(u, size):
            hits = ui.paint(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)), u, *size)
            for x, y, w, h, _ in hits.boxes:
                if (w, h) != size:
                    self.assertTrue(0 <= x and x + w <= size[0] + 1 and 0 <= y and y + h <= size[1] + 1, (size, x, y))
            return len(hits.boxes)
        for size in ((702, 936), (1248, 702)):
            u = ui.demo("char.redo")
            p = P.Prompt("water", "own", "en")
            u.sheet["redo"]["shown"] = flow.Shown(p, ui.demo_ink("water", 2)[0], "em", (0, 0, 1, 1, 96, 0),
                                                  [("wader", -1.0)], "check", fit=0.2)
            drawn(u, size)
            lay = ui.layout(u, *size)
            self.assertGreater(lay["area"][3], 200, size)
            n = drawn(u, size)
            u.sheet["redo"]["busy"] = True
            u.sheet["redo"]["shown"] = None
            self.assertEqual(drawn(u, size), n - 1 - 1)  # no Write it again, Cancel waits
            u = ui.demo("char.sample")
            usable = drawn(u, size)
            u.sheet["redone"] = True
            self.assertEqual(drawn(u, size), usable)
            occ = u.sheet["occ"]
            u.sheet["open"] = (occ[3][0], occ[3][1])            # "little": joined to the next t
            self.assertEqual(drawn(u, size), usable - 1)        # no Leave out
            self.assertIn(("In your font", "Can’t be used: joined to the next t"), pages.opened_rows(u))
            u.sheet["occ"] = [o if i != 2 else (o[0], o[1], "out", -1, o[4]) for i, o in enumerate(occ)]
            u.sheet["open"] = (occ[2][0], occ[2][1])
            self.assertEqual(drawn(u, size), usable)            # Put back
            self.assertIn(("In your font", "Left out"), pages.opened_rows(u))
            self.assertTrue(pages.opened_note(u.opened()[2]).startswith("Left out"))

    def test_font_style_controls(self):
        """FR-034: the style control where the design puts it (upright in the preview's head
        row, turned above the keys), the nib stepper only for Calligraphy, Update on once the
        angle of an installed font changes"""
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from glassine_hwsamples import pages, ui
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK or glassine_ui: %s" % e)
        import cairo

        def taps(u, size):
            return ui.paint(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, *size)), u, *size)
        # (upright: a window tall enough to hold the font page whole; a shorter one shows its parts in pages, FR-006b)
        for size in ((702, 1500), (1248, 702)):
            u = ui.demo("font.installed")
            self.assertEqual(u.font_style, "regular")
            self.assertIn("in all three styles", pages.font_status_line(u, pages.font_mode(u)))
            hits = taps(u, size)
            n = len(hits.boxes)
            # the two styles not chosen are targets of one width, one segment apart, upper half
            row = {}
            for b in hits.boxes:
                if b[3] == pages.BTN_H and b[1] < size[1] / 2 and b[2] < pages.STYLE_W / 2:
                    row.setdefault(round(b[1]), []).append(b)
            two = next(r for r in row.values() if len(r) == 2 and abs(r[0][2] - r[1][2]) < 1)
            max(two, key=lambda b: b[0])[4]()
            self.assertEqual(u.font_style, "brush")
            # Brush: no stepper; Calligraphy: − and + (two more targets)
            u.set_font_style("brush")
            self.assertEqual(len(taps(u, size).boxes), n)
            u.set_font_style("calligraphy")
            if size[0] > size[1]:       # turned, the side column is split in pages: the stepper may be on the next
                self.assertGreaterEqual(len(taps(u, size).boxes), n + 1, size)
            else:
                self.assertEqual(len(taps(u, size).boxes), n + 2, size)
            self.assertFalse(u.nib_changed())
            upd = len(taps(u, size).boxes)
            u.nib_step(1)
            self.assertTrue(u.nib_changed())
            if size[0] > size[1]:       # (turned, Update sits on the side column's second page)
                self.assertGreaterEqual(len(taps(u, size).boxes), upd, size)
            else:
                self.assertEqual(len(taps(u, size).boxes), upd + 1)      # Update is on
            self.assertEqual(pages.font_status_line(u, pages.font_mode(u)),
                             "Version 3. Update applies the new nib angle.")
        # the demo screens of the styles
        for s, st in (("font.style-calligraphy", "calligraphy"), ("font.style-brush", "brush")):
            self.assertEqual(ui.demo(s).font_style, st)

    def test_font_preview_fits_its_box(self):
        """the font page's preview, in a hand with wide letters, stays inside its box"""
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from glassine_hwsamples import pages, ui
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK or glassine_ui: %s" % e)
        from glassine_hwsamples import fontview
        f = ui.demo_font(False)
        for d in f["model"]["chars"].values():
            for v in d["variants"]:
                v["width"] = 1.4
        for maxw in (626, 1172):
            xh = pages.hand_fit(f["model"], fontview.PREVIEW, 14, maxw, 56)
            lines, line_h = pages.hand_lines(f["model"], fontview.PREVIEW, xh, maxw)
            m = f["model"]["metrics"]
            self.assertLessEqual(xh * m["ascender"] + (len(lines) - 1) * line_h - xh * m["descender"], 56)
            self.assertGreaterEqual(xh, 6)


class Sized(unittest.TestCase):
    """the window at the display's factor and text size (shell spec 012): drawn in design px
    at F / N, the minimums and the text growth of glassine_ui.size (needs GTK and glassine_ui)"""
    PANEL = 8.943                         # px per mm of a panel at factor 2 (2.0032, snapped)

    def setUp(self):
        # screens painted twice compare byte for byte: the demos' sample times ("Today, 14:02") come from the clock,
        # so it stands still in these tests (a slow runner crossed a minute between two paints of guest.samples)
        from unittest import mock
        import time as _time
        clock = mock.patch("time.time", return_value=_time.time())
        clock.start()
        self.addCleanup(clock.stop)
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            from glassine_hwsamples import ui
            from glassine_ui import size as S, voices
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK or glassine_ui: %s" % e)
        self.U, self.S, self.V = ui, S, voices
        self.addCleanup(S.set_metrics)
        # one clock for every drawing: the demo's samples say "Today, 14:02", so two drawings
        # on either side of a minute would differ in that line alone
        clock = mock.patch("time.time", return_value=time.time())
        clock.start()
        self.addCleanup(clock.stop)

    def draw(self, screen, voice, px, fac, dens=0.0, text=100, metrics=True):
        """screen drawn into px device pixels at fac device px per design px -> (bytes, hits, W, H)"""
        U, S = self.U, self.S
        W, H = px[0] / fac, px[1] / fac
        u = U.demo(screen, voice)
        if metrics:
            S.set_voice_metrics(self.V.voice(u.theme.name), S.mm_per_px(fac, dens), text / 100.0)
        else:
            S.set_metrics()
        surf, cr = U.surface(W, H, fac)
        hits = U.paint(cr, u, W, H)
        surf.flush()
        return bytes(surf.get_data()), hits, W, H

    def test_default_is_the_plain_render(self):
        """Default on the panel: every screen byte for byte the drawing without the size
        metrics (no text grows, nothing reaches a minimum)"""
        fac = self.S.factor(self.PANEL, 100)
        self.assertEqual(fac, 2)
        for voice in ("white", "editorial", "stationery", "scrapbook"):
            for px in ((1404, 1768), (2496, 1404)):
                for s in self.U.SCREENS:
                    a = self.draw(s, voice, px, fac, self.PANEL)
                    b = self.draw(s, voice, px, fac, metrics=False)
                    self.assertEqual(a[0], b[0], (voice, px, s))

    def test_steps_and_minimums(self):
        """every step and text size on displays of 3 to 25 px per mm (a window of the panel's
        size in mm): no tap target under 7 mm; at the steps up to Default with the text at
        100 % every target inside the window (the pages don't scroll: larger steps and text
        may run off the end of a long page)"""
        S = self.S
        shots = self.U.SCREENS[::4]
        mm = (1404 / self.PANEL, 1768 / self.PANEL)
        for dens in (3.0, 8.943, 25.0):
            for pct in S.STEPS:
                for text in (100, 150):
                    fac = S.factor(dens, pct)
                    for px in ((round(mm[0] * dens), round(mm[1] * dens)), (round(mm[1] * dens), round(mm[0] * dens))):
                        for s in shots:
                            _, hits, W, H = self.draw(s, "white", px, fac, dens, text)
                            m = S.min_tap()
                            for x, y, w, h, _ in hits.boxes:
                                self.assertGreaterEqual(min(w, h) + 1e-6, m, (dens, pct, text, s))
                                if (w, h) != (W, H) and pct <= 100 and text == 100:
                                    self.assertTrue(-m / 2 <= x and x + w <= W + m / 2 and -m / 2 <= y and y + h <= H + m / 2,
                                                    (dens, pct, text, px, s, x, y, w, h))

    def test_part_rects_meet(self):
        """a writing page's parts in GTK px at a fractional factor: no gap, no overlap"""
        U = self.U
        for z in (0.8013, 0.9016, 1.2019):
            u = U.demo("write.prompt")
            W, H = 1404 / 2 / z, 1768 / 2 / z
            lay = {k: U.gtk_rect(v, z) for k, v in U.layout(u, W, H).items()}
            top, area, bot = lay["top"], lay["area"], lay["bottom"]
            self.assertEqual(top[1] + top[3], area[1], z)
            self.assertEqual(area[1] + area[3], bot[1], z)
            self.assertLessEqual(abs(bot[1] + bot[3] - 1768 / 2), 1, z)

    def test_dpi_scale_taken_out(self):
        """GDK_DPI_SCALE (the session's text scale for whole-scale-only GTK apps) is not for
        this app: taken out before GTK starts"""
        env = dict(os.environ, GDK_DPI_SCALE="1.5", PYTHONPATH=os.pathsep.join(sys.path))
        r = subprocess.run([sys.executable, "-c", "from glassine_hwsamples import ui; import os; "
                            "print(os.environ.get('GDK_DPI_SCALE'))"], env=env, capture_output=True, text=True,
                           cwd=str(Path(__file__).resolve().parents[1]), timeout=60)
        self.assertEqual(r.stdout.strip().splitlines()[-1:], ["None"], r.stderr[-400:])

class Split(unittest.TestCase):
    """a page longer than the window is split in several (no scrolling): at Large with the
    text at 150 %, upright and turned, every screen in every voice keeps all its ink and tap
    targets inside the window (each part of a writing page inside its part, the writing
    area at its least height), each of its pages in turn, and together the pages offer every
    control the page has; a page that fits is drawn as without the splitting (needs GTK and
    glassine_ui)"""
    PANEL = 8.943
    SIZES = ((1404, 1768), (1872, 1300))      # the window on the panel, upright and turned (below the bar)
    FIXED_FOOT = ("guest.contribute-off", "donate.off")

    def setUp(self):
        # screens painted twice compare byte for byte: the demos' sample times ("Today, 14:02") come from the clock,
        # so it stands still in these tests (a slow runner crossed a minute between two paints of guest.samples)
        from unittest import mock
        import time as _time
        clock = mock.patch("time.time", return_value=_time.time())
        clock.start()
        self.addCleanup(clock.stop)
        try:
            import gi
            gi.require_version("Gtk", "4.0")
            import cairo
            from glassine_hwsamples import pages, paging, ui
            from glassine_ui import size as S, voices
        except (ImportError, ValueError) as e:
            self.skipTest("no GTK or glassine_ui: %s" % e)
        from glassine_hwsamples.look import Hits
        self.cairo, self.U, self.P, self.PG, self.S, self.V, self.Hits = cairo, ui, pages, paging, S, voices, Hits
        self.addCleanup(S.set_metrics)

    def unsplit(self):
        """the splitting off, for the drawing without it"""
        plan = self.PG.plan
        self.PG.plan = lambda draw, w, h: None
        self.addCleanup(setattr, self.PG, "plan", plan)
        return lambda: setattr(self.PG, "plan", plan)

    def key(self, fn):
        """what a tap does, the same across repaints (a bound method, or a function with its
        defaults and what it closes over)"""
        if hasattr(fn, "__func__"):
            return (fn.__func__, id(fn.__self__))
        if not hasattr(fn, "__code__"):
            return id(fn)
        cells = tuple(self.key(v) if callable(v) else repr(v) if isinstance(v, (str, int, float, tuple, type(None)))
                      else id(v) for v in (c.cell_contents for c in fn.__closure__ or ()))
        return (fn.__code__, repr(fn.__defaults__), cells)

    def pager_fn(self, fn):
        """a button of the split's own pager (pages.paged)"""
        if getattr(fn, "__code__", None) not in {c for c in self.P.pager.__code__.co_consts if hasattr(c, "co_code")}:
            return False
        return any("_paged" in getattr(c.cell_contents, "__qualname__", "") for c in fn.__closure__ or ())

    def ink(self, draw):
        """draw(cr, hits) into a recording -> (the ink's lowest edge, its tap targets)"""
        rec = self.cairo.RecordingSurface(self.cairo.CONTENT_COLOR_ALPHA, None)
        hits = self.Hits()
        draw(self.cairo.Context(rec), hits)
        x, y, w, h = rec.ink_extents()
        return (y + h if h > 0 else 0), hits

    def regions(self, u, W, H, canvas):
        """the parts drawn on their own: [(name, flow key, w, h, draw(cr, hits))]"""
        U, P = self.U, self.P
        if not U.writing(u):
            return [("full", "full", W, H, lambda c, hh: P.paint_full(c, u, hh, W, H))]
        out = []
        for name, (x, y, w, h) in U.layout(u, W, H, canvas).items():
            if name == "area":
                self.assertGreaterEqual(h, U.AREA_MIN - 1, (name, w, h))
            elif name == "side":
                top, bottom = U.parts(u)
                th, bh = U.side_heights(u, w - 2, h, canvas)
                kw = {"foot": False} if u.page == "wizard" else {}
                P.LAND[0] = True
                out.append(("side top", "top", w - 2, th, lambda c, hh, w=w, th=th: P.paged(
                    c, u, hh, w - 2, th, "top", lambda c2, h2: top(c2, u, h2, w - 2, head=False))))
                out.append(("side bottom", "bottom", w - 2, bh, lambda c, hh, w=w, bh=bh, kw=kw: P.paged(
                    c, u, hh, w - 2, bh, "bottom", lambda c2, h2: bottom(c2, u, h2, w - 2, bh, canvas, **kw))))
            else:
                out.append((name, name, w, h, lambda c, hh, n=name, w=w, h=h: U.paint_part(n, c, u, hh, w, h, canvas)))
        return out

    def check_screen(self, s, voice, px, step, text):
        U, S = self.U, self.S
        fac = S.factor(self.PANEL, step)
        W, H = px[0] / fac, px[1] / fac
        u = U.demo(s, voice)
        S.set_voice_metrics(self.V.voice(u.theme.name), S.mm_per_px(fac, self.PANEL), text / 100.0)
        canvas = U.Drawn(None)
        split = 0
        for name, key, w, h, draw in self.regions(u, W, H, canvas):
            what = (voice, px, s, name)
            restore = self.unsplit()
            self.ink(draw)                      # a page that looks its state up on its first paint
            _, whole = self.ink(draw)
            restore()
            want = {self.key(fn) for *_, fn in whole.boxes}
            u.flow.pop(key, None)
            self.ink(draw)
            n = u.flow[key][2] if key in u.flow else 1
            split += n > 1
            got, k = set(), 0
            while True:
                end, hits = self.ink(draw)
                self.assertLessEqual(end, h + self.PG.SLACK + 0.5, what + (k, n))   # (a card's shadow, as at Default)
                for x, y, bw, bh, fn in hits.boxes:
                    if (bw, bh) == (w, h) or bw >= w and bh >= h:       # a dialog's backdrop
                        continue
                    self.assertTrue(-0.5 <= x and x + bw <= w + 0.5 and -0.5 <= y and y + bh <= h + 0.5,
                                    what + (k, x, y, bw, bh))
                got |= {self.key(fn) for *_, fn in hits.boxes if not self.pager_fn(fn)}
                if k == n - 1:
                    break
                # the pager's next page: its right-hand button
                pg = sorted((x, fn) for x, _, _, _, fn in hits.boxes if self.pager_fn(fn))
                self.assertEqual(len(pg), 1 if k == 0 else 2, what + (k, n))
                pg[-1][1]()
                k += 1
                self.assertEqual(u.flow[key][1], k, what)
            self.assertEqual(got, want, what + (n,))
        return split

    def test_large_text_150(self):
        """Large, the text at 150 %: nothing runs off, and many pages are split to fit"""
        split = 0
        for voice in ("white", "editorial", "stationery", "scrapbook"):
            for px in self.SIZES:
                for s in self.U.SCREENS:
                    with self.subTest(voice=voice, size=px, screen=s):
                        split += self.check_screen(s, voice, px, 120, 150)
        self.assertGreater(split, 30)

    def test_large_text_125(self):
        for px in self.SIZES:
            for s in self.U.SCREENS:
                with self.subTest(size=px, screen=s):
                    self.check_screen(s, "white", px, 120, 125)

    def test_default_as_without(self):
        """Default, the text at 100 %, upright and turned on the panel: a screen that fits its
        window is drawn byte for byte as without the splitting (a body under its foot too, as
        designed); one split there runs off its window without it"""
        U, S = self.U, self.S
        fac = S.factor(self.PANEL, 100)
        for voice in ("white", "editorial", "stationery", "scrapbook"):
            for px in ((1404, 1768), (2496, 1404)):
                W, H = px[0] / fac, px[1] / fac
                for s in U.SCREENS:
                    ink = U.demo_ink("quiet", 5)[0] if s in ("write.ink", "wizard.try", "guest.try") else None
                    out = []
                    for off in (False, True):
                        u = U.demo(s, voice)
                        S.set_voice_metrics(self.V.voice(u.theme.name), S.mm_per_px(fac, self.PANEL), 1.0)
                        restore = self.unsplit() if off else None
                        surf, cr = U.surface(W, H, fac)
                        U.paint(cr, u, W, H, ink)
                        surf.flush()
                        out.append((bytes(surf.get_data()), dict(u.flow)))
                        if restore:
                            restore()
                    if not out[0][1]:
                        self.assertEqual(out[0][0], out[1][0], (voice, px, s))
                        continue
                    # split: without it, the page runs off its window there
                    u = U.demo(s, voice)
                    S.set_voice_metrics(self.V.voice(u.theme.name), S.mm_per_px(fac, self.PANEL), 1.0)
                    restore = self.unsplit()
                    for name, key, w, h, draw in self.regions(u, W, H, U.Drawn(ink)):
                        if key in out[0][1]:
                            self.ink(draw)
                            end, _ = self.ink(draw)
                            if s in self.FIXED_FOOT:      # (their foot is fixed to the window's bottom: the body is split where it
                                continue                  # runs into it, however much of the window it fills, FR-006b)
                            self.assertGreater(end, h + self.PG.SLACK, (voice, px, s, name))
                    restore()

    def test_font_page_turned_update_on_first_page(self):
        """the font page turned, at Default: the name, the version, Export and Update are in the column's
        first page (a tap target there, not behind the pager), and Update letters is in the preview's, in
        each look and in every state of the font page"""
        U, S = self.U, self.S
        fac = S.factor(self.PANEL, 100)
        for voice in ("white", "editorial", "stationery", "scrapbook"):
            for px in ((1872, 1300), (2496, 1404)):
                W, H = px[0] / fac, px[1] / fac
                for s in ("font.current", "font.installed", "font.outdated", "font.relearn", "font.style-calligraphy",
                          "font.style-brush", "font.along"):
                    with self.subTest(voice=voice, size=px, screen=s):
                        u = U.demo(s, voice)
                        S.set_voice_metrics(self.V.voice(u.theme.name), S.mm_per_px(fac, self.PANEL), 1.0)
                        first = {}
                        for name, key, w, h, draw in self.regions(u, W, H, U.Drawn(None)):
                            if not name.startswith("side"):
                                continue
                            u.flow.pop(key, None)
                            self.ink(draw)
                            _, hits = self.ink(draw)         # the first page
                            first[name] = {fn for *_, fn in hits.boxes}
                            for x, y, bw, bh, fn in hits.boxes:
                                self.assertTrue(-0.5 <= x and x + bw <= w + 0.5 and -0.5 <= y and y + bh <= h + 0.5,
                                                (name, x, y, bw, bh, w, h))
                        both = first["side top"] | first["side bottom"]
                        self.assertIn(u.export_font, first["side bottom"])
                        if s in ("font.outdated", "font.relearn"):          # Update is on only where the font is behind
                            self.assertIn(u.make_font, first["side bottom"])
                        if s == "font.outdated":
                            self.assertIn(u.build_letters, first["side top"])
                        self.assertNotIn(u.open_alphabet, first["side top"])
                        self.assertTrue(both)

    def test_page_shown_starts_again(self):
        """the page shown of a split is kept while the screen stays, and starts at the first
        when another page or view is opened"""
        U, S = self.U, self.S
        fac = S.factor(self.PANEL, 120)
        W, H = 1404 / fac, 1768 / fac
        u = U.demo("donate.off", "white")
        S.set_voice_metrics(self.V.voice(u.theme.name), S.mm_per_px(fac, self.PANEL), 1.5)
        draw = lambda c, hh: self.P.paint_full(c, u, hh, W, H)
        self.ink(draw)
        self.assertGreater(u.flow["full"][2], 1)
        _, hits = self.ink(draw)
        [fn for *_, fn in hits.boxes if self.pager_fn(fn)][0]()
        self.ink(draw)
        self.assertEqual(u.flow["full"][1], 1)
        u.go("learn")
        self.assertEqual(u.flow, {})
        u.go("donate")
        self.ink(draw)
        self.assertEqual(u.flow["full"][1], 0)


if __name__ == "__main__":
    # a hang must end in Python stacks and show which test it is in: the CI sets
    # HW_TEST_DUMP_AFTER (seconds) below its own limit, and the test names print as they run
    if os.environ.get("HW_TEST_DUMP_AFTER"):
        import faulthandler
        faulthandler.dump_traceback_later(int(os.environ["HW_TEST_DUMP_AFTER"]), repeat=True)
    unittest.main(verbosity=2 if os.environ.get("HW_TEST_DUMP_AFTER") else 1)
