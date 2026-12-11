#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The generator's quality steps (docs/generator.md, "Quality steps") through `glassine-handwriting generate`
on a random-weight model, made-up ink and made-up pooled statistics: one line per piece, drafts and the
choice per chunk, the broken ones rejected, words spaced as the person spaces them, dots restored. Every
decision the engine records (--qtrace) is recomputed from the drafts by the Python mirror in the trainer
(glassine_train/genqref.py), step by step.

    HW_BIN=path/to/glassine-handwriting python3 tests/test_genq.py
"""
import json
import math
import shutil
import os
import random
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIN = os.environ.get("HW_BIN") or str(HERE.parent / "build" / "glassine-handwriting")
sys.path.insert(0, str(HERE))
import mkgq  # noqa: E402
import mkrefs  # noqa: E402

TEXTS = ["hello little jolly world", "jig is an fine pin", "wow it is big and bright", "quick brown fox jumps"]
# recipe S's policy: every piece is kept (the default keeps a chunk's rejected drafts; the consistency cut is off here)
RECIPE = ("--score-cut", "0")


def run(*args, ok=True):
    p = subprocess.run([BIN, "generate", *args], capture_output=True, text=True)
    if ok:
        assert p.returncode == 0, (p.returncode, p.stderr)
    return p


class Quality(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.dir = d / "model"
        cls.dir.mkdir()
        cls.model = cls.dir / "generator.ghg"
        subprocess.run([sys.executable, str(HERE / "mkgen.py"), str(cls.model), "--seed", "7", "--scale", "2.0"], check=True)
        subprocess.run([sys.executable, str(HERE / "mkgq.py"), str(cls.dir / "generator.ghq")], check=True)
        cls.refs = d / "refs.jsonl"
        subprocess.run([sys.executable, str(HERE / "mkrefs.py"), str(cls.refs), "--lines", "6", "--seed", "3"], check=True)
        cls.scored = d / "scored.ghq"           # pooled statistics of the letters, so that chunks are scored (the others' are not)
        subprocess.run([sys.executable, str(HERE / "mkgq.py"), str(cls.scored), "--chars", "abcdefghijklmnopqrstuvwxyz"], check=True)
        cls.rec = d / "recognizer.ghm"
        subprocess.run([sys.executable, str(HERE / "mkmodel.py"), str(cls.rec), "--ref", "--seed", "5", "--scale", "1.5"], check=True)
        cls.umrefs = d / "umrefs.jsonl"
        subprocess.run([sys.executable, str(HERE / "mkrefs.py"), str(cls.umrefs), "--lines", "10", "--seed", "4", "--umlauts"], check=True)
        cls.d = d
        try:
            import numpy  # noqa: F401
            sys.path.insert(0, str(HERE.parent.parent / "train" / "src"))
            import importlib.util
            spec = importlib.util.spec_from_file_location("genqref", HERE.parent.parent / "train" / "src" / "glassine_train" / "genqref.py")
            cls.mirror = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.mirror)
        except ImportError:
            cls.mirror = None

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def gen(self, text="hello little world", seed=5, extra=(), ok=True, refs=None, model=None):
        return run("--model", str(model or self.dir), "--style", str(refs or self.refs), "--text", text, "--seed", str(seed), *extra, ok=ok)

    def test_one_line_in_the_sample_format(self):
        out = self.gen().stdout.splitlines()
        self.assertEqual(len(out), 1)               # drafts are not lines: one piece, one line
        s = json.loads(out[0])
        self.assertEqual(s["text"], "hello little world")
        self.assertEqual(s["source"], "synthetic")
        self.assertEqual(s["spans_source"], "exact")
        g = s["provenance"]["generator"]
        self.assertEqual(g["drafts"], 8)             # the default
        self.assertEqual(g["seed"], 5)
        self.assertEqual(set(g["quality"]), {"chunks", "rejected", "all_rejected", "off_first", "dots"})
        self.assertEqual(g["quality"]["chunks"], 3)
        self.assertEqual(len(s["spans"]), len(s["text"]))
        self.assertEqual(s["spans"][5], [])
        n = len(s["strokes"])
        self.assertEqual({k for sp in s["spans"] for k in sp}, set(range(n)))   # every stroke, the restored dots too, belongs to a character
        t = -1
        for st in s["strokes"]:
            for p in st:
                self.assertGreater(p[2], t)
                t = p[2]

    def test_drafts_option(self):
        self.assertEqual(json.loads(self.gen(extra=("--drafts", "3")).stdout)["provenance"]["generator"]["drafts"], 3)
        self.assertEqual(self.gen(extra=("--drafts", "0"), ok=False).returncode, 2)
        # more drafts, a different choice somewhere (the drafts of one number don't change)
        a = self.gen(extra=("--drafts", "1", *RECIPE)).stdout
        b = self.gen(extra=("--drafts", "12", *RECIPE)).stdout
        self.assertNotEqual(a, b)

    def test_raw_is_the_drafts(self):
        out = self.gen(extra=("--raw", "--drafts", "3")).stdout.splitlines()
        self.assertEqual(len(out), 3)
        self.assertNotIn("quality", json.loads(out[0])["provenance"]["generator"])
        self.assertEqual(len(self.gen(extra=("--raw",)).stdout.splitlines()), 1)

    def test_deterministic_for_seed_and_threads(self):
        a = self.gen().stdout
        self.assertEqual(a, self.gen().stdout)
        self.assertEqual(a, self.gen(extra=("--threads", "3")).stdout)
        self.assertNotEqual(a, self.gen(seed=6).stdout)

    def test_stats_are_found_beside_the_model_or_by_name(self):
        lone = self.d / "lone.ghg"
        lone.write_bytes(self.model.read_bytes())
        p = self.gen(model=lone, ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("statistics", p.stderr)
        self.assertIn("--raw", p.stderr)
        self.assertEqual(self.gen(model=lone, extra=("--raw",)).returncode, 0)
        self.assertEqual(self.gen(model=lone, extra=("--stats", str(self.dir / "generator.ghq"))).returncode, 0)
        near = self.d / "near.ghg"           # name.ghg: name.ghq beside it
        near.write_bytes(self.model.read_bytes())
        (self.d / "near.ghq").write_bytes((self.dir / "generator.ghq").read_bytes())
        self.assertEqual(self.gen(model=near).returncode, 0)

    def test_bad_stats_refused(self):
        good = (self.dir / "generator.ghq").read_bytes()
        for name, b, why in [("magic", b"XXXX" + good[4:], "not a statistics file"),
                             ("version", good[:4] + struct.pack("<I", 9) + good[8:], "version"),
                             ("short", good[:-5], "truncated"),
                             ("long", good + b"\0", "bytes after"),
                             ("nan", good[:16] + struct.pack("<d", float("nan")) + good[24:], "finite"),
                             ("order", good[:80] + good[128:176] + good[80:128] + good[176:], "order")]:
            p = self.d / ("bad-" + name + ".ghq")
            p.write_bytes(b)
            r = self.gen(extra=("--stats", str(p)), ok=False)
            self.assertEqual(r.returncode, 1, name)
            self.assertIn(why, r.stderr, name)
        self.assertEqual(self.gen(extra=("--stats", "/nonexistent.ghq"), ok=False).returncode, 1)

    def test_a_character_it_cannot_write_is_refused(self):
        p = self.gen(text="café", ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("U+00E9", p.stderr)

    def test_bench(self):
        o = self.gen(extra=("--bench", "--reps", "2")).stdout
        self.assertIn("bench\tstyle_ms", o)
        self.assertIn("\tdrafts\t8\t", o)
        self.assertIn("select_ms", o)

    def trace(self, text, seed, *extra, refs=None):
        tr = self.d / "q.json"
        self.gen(text=text, seed=seed, extra=("--qtrace", str(tr), *extra), refs=refs)
        return json.loads(tr.read_text())

    def test_every_step_against_the_mirror(self):
        if self.mirror is None:
            self.skipTest("needs numpy")
        seen = dict(rejected=0, off_first=0, dots=0, joins=0, all_rejected=0)
        for text in TEXTS:
            for seed in range(1, 7):
                for extra in (RECIPE, RECIPE + ("--drafts", "1"), RECIPE + ("--drafts", "3")):
                    T = self.trace(text, seed, *extra)
                    bad = self.mirror.check_trace(T, text)
                    self.assertEqual(bad, [], (text, seed, extra))
                    for c in T["chunks"]:
                        rej = [bool(D.get("rej")) for D in c["drafts"] if D["n"] >= 2]
                        seen["rejected"] += sum(rej)
                        seen["all_rejected"] += all(rej)
                        seen["off_first"] += c["chosen"] != 0
                        # the choice is among the unrejected, the lowest score, the lowest number on a tie (unless all were rejected)
                        pool = [i for i, D in enumerate(c["drafts"]) if D["n"] >= 2 and (not D["rej"] or all(rej))]
                        self.assertEqual(c["chosen"], min(pool, key=lambda i: (c["drafts"][i]["score"], i)))
                    seen["dots"] += len(T["dot_draws"]) // 4
                    seen["joins"] += len(T["gap_draws"])
        for k, v in seen.items():
            self.assertGreater(v, 0, "the checks never met: " + k)

    def predicted_kept(self, T, keep_rejected, score_cut):
        """would the piece of this recipe-S trace be kept under a policy: no chunk with every draft rejected, none whose best draft scores above the cut"""
        for c in T["chunks"]:
            ds = [D for D in c["drafts"] if D["n"] >= 2]
            if not keep_rejected and all(D["rej"] for D in ds):
                return False
            ch = c["drafts"][c["chosen"]]
            if score_cut > 0 and ch.get("nscored", 0) > 0 and ch["score"] > score_cut:
                return False
        return True

    def test_a_piece_without_a_consistent_draft_is_not_kept(self):
        # the spec's default: no draft of a chunk good enough, the piece is not kept: exit 3, no line, counted by the caller
        seen = dict(rejected=0, kept=0, cut=0, default=0)
        for text in TEXTS:
            for seed in range(1, 7):
              for nd in ("1", "3", "8"):
                T = self.trace(text, seed, *RECIPE, "--drafts", nd, "--stats", str(self.scored))
                for keep_rej, cut, extra in ((True, 8.9, ()), (True, 0.5, ("--score-cut", "0.5")), (False, 0, ("--drop-rejected", "--score-cut", "0"))):
                    p = self.gen(text=text, seed=seed, extra=(*extra, "--drafts", nd, "--stats", str(self.scored)), ok=False)
                    want = self.predicted_kept(T, keep_rej, cut)
                    self.assertEqual(p.returncode, 0 if want else 3, (text, seed, extra, p.stderr))
                    if want:
                        self.assertEqual(len(p.stdout.splitlines()), 1)
                        seen["kept"] += 1
                    else:
                        self.assertEqual(p.stdout, "")
                        self.assertIn("not kept", p.stderr)
                        seen["cut" if cut > 0 and keep_rej and cut < 1 else "rejected" if not keep_rej else "default"] += 1
        # (the random model's chunks have no letter to score, so the score cut itself is not met here: the prediction agrees with it)
        for k in ("rejected", "kept"):
            self.assertGreater(seen[k], 0, "never met: " + k)

    def test_the_default_policy_trace_says_so(self):
        # a piece that is kept under the default carries the policy it was kept under
        for seed in range(1, 12):
            tr = self.d / "p.json"
            p = self.gen(text="hello little world", seed=seed, extra=("--qtrace", str(tr)), ok=False)
            if p.returncode == 0:
                T = json.loads(tr.read_text())
                self.assertEqual(T["policy"]["keep_rejected"], 1)
                self.assertGreater(T["policy"]["score_cut"], 0)
                if self.mirror is not None:
                    self.assertEqual(self.mirror.check_trace(T, "hello little world"), [])
                return
            self.assertEqual(p.returncode, 3)
            self.assertEqual(json.loads(tr.read_text())["not_kept"], 1)
        self.fail("every piece was refused")

    def test_misread_drafts_are_rejected(self):
        # FR-005: the recognizer's reading of a chunk against its text; random weights read nothing sensible, so the cut decides
        if self.mirror is None:
            self.skipTest("needs numpy")
        seen = dict(rej=0, kept=0)
        for cut in ("0.6", "1.0"):
            for text in TEXTS[:2]:
                for seed in (1, 2, 3):
                    T = self.trace(text, seed, "--recognizer", str(self.rec), "--reject-misread", cut, *RECIPE)
                    self.assertEqual(T["policy"]["read"], 1)
                    self.assertAlmostEqual(T["policy"]["read_cut"], float(cut))
                    self.assertEqual(self.mirror.check_trace(T, text), [], (cut, text, seed))
                    for c in T["chunks"]:
                        for D in c["drafts"]:
                            if "read" in D:
                                self.assertLessEqual(D["read"][0], max(D["read"][1], len(c["chars"]) + 40))
                                seen["rej" if D["rej_read"] else "kept"] += 1
        for k, v in seen.items():
            self.assertGreater(v, 0, "never met: " + k)
        # off by default; the count is in the line when on
        self.assertNotIn("read", self.trace("hello little world", 1, *RECIPE)["chunks"][0]["drafts"][0])
        s = json.loads(self.gen(extra=("--recognizer", str(self.rec), "--reject-misread", "1.0", *RECIPE)).stdout)
        self.assertIn("rej_read", s["provenance"]["generator"]["quality"])

    def test_the_installed_recognizer_is_the_default_aligner(self):
        # no --recognizer: the language's installed base model aligns (the same labels as the file given), and a layered language too
        models = self.d / "models"
        (models / "en").mkdir(parents=True, exist_ok=True)
        shutil.copy(self.rec, models / "en" / "recognizer.ghm")
        env = dict(os.environ, GLASSINE_HANDWRITING_MODELS=str(models), GLASSINE_HANDWRITING_LOCAL="off")
        def out(*extra, e=env):
            p = subprocess.run([BIN, "generate", "--model", str(self.dir), "--style", str(self.refs), "--text", "hello little world", "--seed", "5", *RECIPE, *extra],
                               capture_output=True, text=True, env=e)
            self.assertEqual(p.returncode, 0, p.stderr)
            return p.stdout
        self.assertEqual(out(), out("--recognizer", str(self.rec)))
        self.assertEqual(out("--reject-misread"), out("--reject-misread", "--recognizer", str(self.rec)))
        # (without any installed model the arc-length cut is used and nothing fails)
        none = dict(env, GLASSINE_HANDWRITING_MODELS=str(self.d / "nomodels"))
        self.assertEqual(out(e=none), out("--align", "arc", e=none))

    def test_reading_needs_a_recognizer(self):
        p = self.gen(extra=("--reject-misread", "--recognizer", "/nonexistent.ghm"), ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("nonexistent", p.stderr)

    def test_umlauts_get_their_marks(self):
        # FR-006: an umlaut is its base vowel with marks restored as the person makes theirs, else as they make their dots
        for refs, pooled in ((self.umrefs, 0), (self.refs, 1)):
            text = "über bär söhne"
            T = self.trace(text, 3, *RECIPE, refs=refs)
            self.assertEqual(T["um"]["pooled"], pooled)
            if not pooled:
                self.assertGreaterEqual(T["um"]["n"], 3)
                self.assertEqual(T["um"]["pair"], 1)
                self.assertGreater(T["um"]["sep"], 0.2)
            self.assertEqual(len(T["um_draws"]), 6 * 3)       # six numbers per umlaut
            for c in T["chunks"]:
                self.assertTrue(all(u < 128 for u in c["chars"]))   # drafted and scored as the base vowel
            if self.mirror is not None:
                self.assertEqual(self.mirror.check_trace(T, text), [], refs)
            s = json.loads(self.gen(text=text, seed=3, extra=RECIPE, refs=refs).stdout)
            self.assertEqual(s["text"], text)
            self.assertEqual(len(s["spans"]), len(text))
            self.assertEqual(s["provenance"]["generator"]["quality"]["um_marks"], 3)
            for ci in (0, 6, 10):
                self.assertIn(text[ci], "üäö")
                # the two marks are strokes of three points of the character's own (their place is checked by the mirror, above)
                self.assertGreaterEqual(sum(1 for k in s["spans"][ci] if len(s["strokes"][k]) == 3), 2, text[ci])

    def check_body_gaps(self, T):
        """the gap between two chunks is the drawn one (0.2 x-heights at least), measured between the word bodies:
        the points in the x-height band, y from -0.1 to 1.1 x-heights above the baseline (no tails, bars or ascenders)"""
        fin = T["final"]
        lo, hi, blo, bhi = {}, {}, {}, {}
        for x, y, c in zip(fin["x"], fin["y"], fin["ch"]):
            q = (y - T["base"]) / T["xh"]
            for k, ch in enumerate(T["chunks"]):
                if ch["first"] <= c < ch["last"]:
                    lo[k] = min(lo.get(k, x), x)
                    hi[k] = max(hi.get(k, x), x)
                    if -0.1 <= q <= 1.1:
                        blo[k] = min(blo.get(k, x), x)
                        bhi[k] = max(bhi.get(k, x), x)
        lo.update(blo)    # a chunk without a body point keeps its bounding box
        hi.update(bhi)
        for k in range(1, T["nchunks"]):
            g = (lo[k] - hi[k - 1]) / T["xh"]
            self.assertAlmostEqual(g, max(0.2, T["wgaps"][int(T["gap_draws"][k - 1])]), places=3)

    def test_words_are_spaced_as_the_person_spaces_them(self):
        T = self.trace("quack brown fox hunts over", 3)
        self.assertGreaterEqual(len(T["wgaps"]), 1)
        self.assertEqual(len(T["gap_draws"]), T["nchunks"] - 1)
        for i in T["gap_draws"]:
            self.assertTrue(0 <= i < len(T["wgaps"]) and i == int(i))
        # no i or j, so no dot strokes: the gap between two chunks is the drawn one, 0.2 x-heights at least
        self.check_body_gaps(T)

    def test_every_word_is_its_own_chunk_and_its_gap_is_the_persons(self):
        # short words that used to share a chunk (at most 10 characters): the model drew their space, too narrow;
        # now each word is a chunk and the gap to the one before is drawn from the person's own gaps
        text = "hello an old fox hunts"
        words = text.split(" ")
        T = self.trace(text, 5)
        self.assertEqual(T["nchunks"], len(words))
        self.assertEqual(len(T["gap_draws"]), len(words) - 1)
        pos = 0
        for w, ch in zip(words, T["chunks"]):
            self.assertEqual((ch["first"], ch["last"]), (pos, pos + len(w)), w)
            pos += len(w) + 1
        self.check_body_gaps(T)

    def test_without_word_gaps_the_generators_join_stays(self):
        rng = random.Random(4)
        one = self.d / "one-word.jsonl"
        one.write_text("".join(json.dumps(mkrefs.line(rng, 1), separators=(",", ":")) + "\n" for _ in range(6)))
        T = self.trace("hello little world", 2, refs=one)
        self.assertEqual(T["wgaps"], [])
        self.assertEqual(T["gap_draws"], [])
        fin = T["final"]
        self.assertGreater(len(fin["x"]), 10)
        if self.mirror is not None:
            self.assertEqual(self.mirror.check_trace(T, "hello little world"), [])

    def test_missing_dots_are_restored(self):
        # the random model draws i and j without dots now and then: the person's habit (measured on their samples, pooled if
        # they have too few) gives them one, three points, drawn after the body's last stroke or before its first
        for seed in range(1, 12):
            T = self.trace("jig is an fine pin", seed)
            if T["dot_draws"]:
                break
        else:
            self.fail("no missing dot in 11 tries")
        self.assertEqual(len(T["dot_draws"]) % 4, 0)
        self.assertIn("gap", T["dots"])
        s = json.loads(self.gen(text="jig is an fine pin", seed=seed).stdout)
        self.assertEqual(s["provenance"]["generator"]["quality"]["dots"], len(T["dot_draws"]) // 4)
        # the restored dot is three points, a stroke of the i or j's own
        n3 = sum(1 for c, sp in enumerate(s["spans"]) if s["text"][c] in "ij" for k in sp if len(s["strokes"][k]) == 3)
        self.assertGreaterEqual(n3, len(T["dot_draws"]) // 4)

    def test_a_chunk_of_a_word_too_long_is_refused(self):
        p = self.gen(text="a" * 50, ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("doesn't fit", p.stderr)

    # ---- a steady hand (docs/generator.md): each word scaled and sheared toward the person's x-height and slant

    def test_the_steady_hand_against_the_mirror(self):
        if self.mirror is None:
            self.skipTest("needs numpy")
        met = 0
        for text in ("quick brown fox jumps over", "wow it is big and bright", "some more sauce now"):
            for seed in range(1, 6):
                for pull in (0.0, 0.4, 1.0):
                    T = self.trace(text, seed, *RECIPE, "--steady", str(pull))
                    self.assertEqual(T["steady"]["pull"], pull)
                    self.assertEqual(self.mirror.check_trace(T, text), [], (text, seed, pull))
                    f, d = T["steady"]["f"], T["steady"]["d"]
                    self.assertEqual(len(f), T["nchunks"])
                    for a, b in zip(f, d):
                        self.assertTrue(math.exp(-0.4) - 1e-9 <= a <= math.exp(0.4) + 1e-9 and abs(b) <= 0.35 + 1e-9)
                        if pull == 0:
                            self.assertEqual((a, b), (1.0, 0.0))
                    # the word's x-height in the line is its own times its scale (the scale is about the baseline)
                    fin = T["final"]
                    for k, (w, (xh, _)) in enumerate(zip(text.split(" "), self.mirror.word_measures(fin["x"], fin["y"], fin["end"], fin["ch"], text))):
                        own = T["chunks"][k]["drafts"][T["chunks"][k]["chosen"]]["own"]
                        if xh is not None and own is not None:
                            self.assertAlmostEqual(xh, own * f[k], places=4)
                            met += 1
        self.assertGreater(met, 0, "no word was ever measured on the line")

    def test_steady_default_and_off(self):
        T = self.trace("hello little world", 2, *RECIPE)
        self.assertEqual(T["steady"]["pull"], 0.75)
        off = self.trace("hello little world", 2, *RECIPE, "--steady", "0")
        self.assertEqual(off["steady"]["f"], [1.0] * 3)
        self.assertEqual(off["steady"]["d"], [0.0] * 3)
        # a piece written with 0 is the piece without the step: another seed's words are not touched by it either
        self.assertEqual(T["chunks"], off["chunks"])

    def test_words_drawn_at_other_sizes_come_out_alike(self):
        if self.mirror is None:
            self.skipTest("needs numpy")
        import numpy as np
        g = self.mirror

        def word(h, slant, text="nom"):
            """a word of small letters, each a steep downstroke h high leaning `slant` (dx per dy), points 0.1 apart"""
            xs, ys, end, lab = [], [], [], []
            for i, _ in enumerate(text):
                for j in range(11):
                    y = h * (1 - j / 10)
                    xs.append(i * 1.0 * h + slant * (y - h)); ys.append(y); end.append(j == 10); lab.append(i)
            return np.array(xs, np.float32), np.array(ys, np.float32), np.array(end), np.array(lab)

        sizes, slants = [0.8, 1.0, 1.25, 0.9], [0.0, 0.15, 0.05, 0.25]
        words = [word(h, s) for h, s in zip(sizes, slants)]
        own = [g.xh_base(w[1], w[3], list("nom"))[0] for w in words]
        sl = [g.slant_of(*w[:3])[0] for w in words]
        for a, b in zip(own, sizes):
            self.assertAlmostEqual(a, b, places=5)
        for a, b in zip(sl, slants):
            self.assertAlmostEqual(a, b, places=5)
        f, d = g.steady_of(own, sl, 0.75, 1.0, -0.2)
        after = []
        for w, a, b in zip(words, f, d):
            x, y = g.steady_apply(w[0], w[1], a, b)
            after.append((g.xh_base(y, w[3], list("nom"))[0], g.slant_of(x, y, w[2])[0]))
        # 75 % of the way in ln: 0.8 -> 0.8^0.25 ... the spread falls to a quarter, the slants to a quarter of their distance
        self.assertLess(np.std([a for a, b in after]) / np.mean([a for a, b in after]), 0.25 * np.std(sizes) / np.mean(sizes) + 0.005)
        for (xh, s_), h, s0 in zip(after, sizes, sl):
            self.assertAlmostEqual(xh, h ** 0.25, places=5)
            self.assertAlmostEqual(s_, s0 + 0.75 * (-0.2 - s0), places=5)
        # clamped: a word three times too large only shrinks by e^0.4, and a hand leaning far only turns by 0.35
        f, d = g.steady_of([3.0, None, 1.0], [-0.9, None, 0.0], 1.0, 1.0, 0.0)
        self.assertAlmostEqual(f[0], math.exp(-0.4))
        self.assertAlmostEqual(d[0], 0.35)
        self.assertAlmostEqual(f[1], float(np.median([f[0], f[2]])))     # no measure: the others' median
        self.assertAlmostEqual(d[1], float(np.median([d[0], d[2]])))
        self.assertEqual(g.steady_of([None, None], [None, None], 0.75, 1.0, 0.1), ([1.0, 1.0], [0.0, 0.0]))

    def test_the_steady_hand_keeps_the_word_gaps(self):
        for seed in (1, 2, 3):
            T = self.trace("quack brown fox hunts over", seed, "--steady", "1")
            self.check_body_gaps(T)


if __name__ == "__main__":
    unittest.main()
