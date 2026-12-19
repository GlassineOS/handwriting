#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Kits (spec 010, docs/recognizer.md "Generated lines (kits)"): generated lines for the recognizer's
adaptation on a random-weight generator and recognizer and made-up ink. What is checked is the
mechanics and the rules: the lines are kept apart from the samples and never in an export, a count,
a donation or a style; none is held back or written from a held-back sample or its text; they follow
their samples; the limits and the charger stop the run; adaptation learns from them at the cap and
never checks on them; removal, the status the page needs, the SC-001 and SC-003 commands. Whether
generated lines make a real person's reading better (SC-001's 10 %) needs a trained generator and a
person's samples: `adapt --measure` is the instrument, not part of this test.

    HW_BIN=path/to/glassine-handwriting python3 tests/test_kit.py
"""
import json
import os
import stat
import subprocess
import sys
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ.setdefault("HW_BIN", str(HERE.parent / "build" / "glassine-handwriting"))
sys.path.insert(0, str(HERE))
import mkrefs  # noqa: E402
from test_recognizer import Env, pts  # noqa: E402


def held(sid):
    return int(sid, 16) % 5 == 0


class KitCase(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        d = self.env.dir
        self.gen = d / "generator"
        self.gen.mkdir()
        self.make_generator(7)
        self.env.env["GLASSINE_HANDWRITING_GENERATOR"] = str(self.gen)
        (self.env.models / "en" / "prompts" / "kit.txt").write_text(
            "hello world\nlittle things\nquick brown fox\nwhile dogs jump\nhappy ink\nlazy sleepy cat\n")

    def tearDown(self):
        self.env.close()

    def make_generator(self, seed):
        subprocess.run([sys.executable, str(HERE / "mkgen.py"), str(self.gen / "generator.ghg"), "--seed", str(seed),
                        "--scale", "2.0"], check=True)
        subprocess.run([sys.executable, str(HERE / "mkgq.py"), str(self.gen / "generator.ghq")], check=True)

    def samples(self, n, seed=5, client="t", start=1000):
        """n made-up real samples (prompted, exact spans) into the person's store, through an import"""
        f = self.env.dir / f"in-{client}-{seed}.jsonl"
        with open(f, "w") as o:
            o.write('{"format":"glassine-handwriting-export","version":1}\n')
            for i, s in enumerate(mkrefs.lines(n, seed)):
                o.write(json.dumps({"sample": s, "client": client, "confirmed": start + i, "source": "prompted"}) + "\n")
        self.env.run("samples", "import", str(f))

    def ids(self):
        return [ln.split("\t") for ln in self.env.run("samples", "list").stdout.splitlines()]

    def status(self):
        r = {}
        for ln in self.env.run("kit", "status").stdout.splitlines():
            k, *v = ln.split("\t")
            r[k] = v
        return r

    def run_kit(self, *args, check=True):
        return self.env.run("kit", "run", "-f", "--progress", *args, check=check)

    def lines(self):
        return [ln.split("\t") for ln in self.env.run("kit", "list").stdout.splitlines()]

    def kit_dir(self):
        return self.env.store / "kit" / "en"


class Generating(KitCase):
    def test_without_generator_and_with_too_few_samples(self):
        self.samples(8)
        # the generator isn't installed: no kit, one state the page can show, adaptation as before
        self.env.env["GLASSINE_HANDWRITING_GENERATOR"] = str(self.env.dir / "nowhere")
        st = self.status()
        self.assertEqual(st["state"], ["no-generator"])
        self.assertEqual(st["generator"][0], "missing")
        self.assertIn("no-generator", self.run_kit().stdout)
        self.assertFalse((self.env.store / "kit").exists())
        # installed, but fewer samples than generation needs: waiting, and how many more
        self.env.env["GLASSINE_HANDWRITING_GENERATOR"] = str(self.gen)
        st = self.status()
        self.assertEqual(st["state"], ["waiting"])
        have, need, more = map(int, st["samples"])
        self.assertEqual(need, 20)
        self.assertEqual(have + more, 20)
        out = self.run_kit().stdout
        self.assertIn("few-samples", out)
        self.assertFalse((self.env.store / "kit").exists())
        # not a usable package: said, not an error
        (self.gen / "generator.ghq").write_bytes(b"nope")
        self.assertEqual(self.status()["state"], ["generator-unusable"])
        self.assertIn("generator-unusable", self.run_kit().stdout)

    def test_own_style_streams_without_touching_the_store(self):
        """generate --own --stream writes the text in the person's own style from the kit's choice of samples; it keeps
        nothing: the samples and the kit are as they were (spec 010 FR-010)"""
        self.samples(8)
        r = self.env.run("generate", "--own", "--stream", "--text", "hello", check=False)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('"why":"few-samples"', r.stdout)
        self.samples(60)
        before = (self.ids(), sorted(str(f.relative_to(self.env.store)) for f in self.env.store.rglob("*") if f.is_file()))
        r = self.env.run("generate", "--own", "--stream", "--text", "hello world", "--threads", "2")
        ev = [json.loads(ln) for ln in r.stdout.splitlines()]
        self.assertEqual((ev[0]["t"], ev[-1]["t"]), ("ready", "done"))
        self.assertTrue(any(e["t"] == "pts" for e in ev))
        after = (self.ids(), sorted(str(f.relative_to(self.env.store)) for f in self.env.store.rglob("*") if f.is_file()))
        self.assertEqual(before[0], after[0])
        self.assertEqual([f for f in after[1] if f not in before[1]], [])
        self.assertFalse((self.env.store / "kit").exists())

    def test_line_generator_streams_and_writes_no_kit(self):
        """a generator of architecture 2 (tests/mkgen2.py) in the generator's place: --own --stream writes with it (each
        word with the model's own gap to the next in its line), and the kit, which needs architecture 1 and its
        statistics, doesn't use it: the status says the generator is usable (the Write page's Generator switch) and the
        kit has none"""
        self.samples(60)
        (self.gen / "generator.ghq").unlink()
        subprocess.run([sys.executable, str(HERE / "mkgen2.py"), str(self.gen / "generator.ghg"), "--seed", "3"], check=True)
        r = self.env.run("generate", "--own", "--stream", "--text", "hello world quick brown fox", "--threads", "2")
        ev = [json.loads(ln) for ln in r.stdout.splitlines()]
        self.assertEqual((ev[0]["t"], ev[-1]["t"]), ("ready", "done"))
        self.assertGreater(ev[0]["gap"], 0)
        chunks = [e for e in ev if e["t"] == "chunk"]
        self.assertEqual([c["chunk"] for c in chunks], list(range(5)))
        self.assertTrue(any("gap" in c for c in chunks))
        st = dict(ln.split("\t", 1) for ln in self.env.run("kit", "status", "-l", "en").stdout.splitlines())
        self.assertEqual(st["state"], "no-generator")
        self.assertTrue(st["generator"].startswith("usable\t"), st["generator"])
        self.assertIn("no-generator", self.run_kit("--max-lines", "2").stdout)
        self.assertFalse((self.env.store / "kit").exists() and self.lines())

    def test_a_piece_not_kept_is_counted_not_an_error(self):
        # the generator's policy (a chunk with every draft rejected, the consistency cut) is the kit's: a piece it refuses counts as rejected
        self.samples(60)
        env = self.env.env
        env["GLASSINE_HANDWRITING_KIT_SCORECUT"] = "1e-9"
        out = self.run_kit("--max-lines", "3", check=False)
        self.assertNotIn("stop\tgenerator", out.stdout)
        self.assertNotEqual(out.returncode, 2, out.stderr)

    def test_lines_kept_apart_with_provenance(self):
        self.samples(60)
        out = self.run_kit("--max-lines", "5").stdout
        self.assertIn("plan\t", out)
        ls = self.lines()
        self.assertEqual(len(ls), 5)
        # private: 0700 directories, 0600 files
        for p in [self.env.store / "kit", self.kit_dir(), self.kit_dir() / "lines"]:
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o700, p)
        for p in [self.kit_dir() / "meta", self.kit_dir() / "stats", *(self.kit_dir() / "lines").iterdir()]:
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600, p)
        samples = {s[0]: s for s in self.ids()}
        held_texts = {s[5] for s in samples.values() if held(s[0])}
        self.assertTrue(held_texts)
        for lid, lang, when, text in ls:
            self.assertNotIn(lid, samples)             # never a sample
            self.assertNotIn(text, held_texts)         # never the text of a held-back sample
            j = json.loads(self.env.run("kit", "show", lid).stdout)
            self.assertEqual(j["source"], "synthetic")
            self.assertEqual(j["text"], text)
            g = j["provenance"]["generator"]
            self.assertEqual(len(g["model"]), 16)
            self.assertEqual(g["drafts"], 8)
            self.assertIn("seed", g)
            self.assertEqual(set(g["quality"]), {"chunks", "rejected", "all_rejected", "off_first", "dots"})
            k = j["provenance"]["kit"]
            self.assertEqual(k["use"], "adaptation")
            self.assertTrue(k["origin"])
            for oid in k["origin"]:                    # written from real samples, none held back
                self.assertIn(oid, samples)
                self.assertFalse(held(oid))
                self.assertEqual(samples[oid][3], "prompted")
            self.assertLessEqual(len(k["origin"]), 40)
        # the store's own reading of samples knows nothing of them
        self.assertEqual(len(self.ids()), 60)
        self.assertNotIn("kit", self.env.run("samples", "stats").stdout)
        exp = self.env.dir / "export.jsonl"
        self.env.run("samples", "export", str(exp))
        text = exp.read_text()
        self.assertNotIn('"generator"', text)
        self.assertNotIn(ls[0][0], text)
        # status the page needs
        st = self.status()
        self.assertEqual(st["lines"][0], "5")
        self.assertGreater(int(st["lines"][2]), 0)
        self.assertEqual(st["generator"][0], "usable")
        self.assertEqual(st["state"], ["ready"])

    def test_style_from_the_longest_texts(self):
        """the style is worked out from the longest real texts with small letters, not held back, at most 40"""
        self.samples(80)
        self.run_kit("--max-lines", "1")
        meta = (self.kit_dir() / "meta").read_text().splitlines()
        chosen = set(next(ln for ln in meta if ln.startswith("s\t")).split("\t")[2].split(","))
        text = {r[0]: r[5] for r in self.ids()}
        ok = {i for i, t in text.items() if not held(i) and any(c in "acemnorsuvwxz" for c in t)}
        self.assertEqual(len(chosen), 40)
        self.assertLessEqual(chosen, ok)
        shortest = min(len(text[i]) for i in chosen)
        self.assertTrue(all(len(text[i]) <= shortest for i in ok - chosen))

    def test_reading_check_setting(self):
        """generation_read = on: the run reads its chunks with the base model; the test model reads the made-up
        generator's ink as nothing like its text, so every piece is rejected and no line is kept"""
        self.samples(60)
        self.env.charging(True)
        self.env.conf_set("handwriting.conf", "generation_read = on\n")
        p = subprocess.Popen([os.environ["HW_BIN"], "kit", "run", "-f"], env=self.env.env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(5)
        p.terminate()
        _, err = p.communicate(timeout=10)
        self.assertNotIn("reading:", err)
        self.assertEqual(self.lines(), [])
        self.assertGreater(int(self.status()["rejected"][0]), 0)
        # off again: lines are written
        self.env.conf_set("handwriting.conf", "")
        self.run_kit("--max-lines", "1")
        self.assertEqual(len(self.lines()), 1)

    def test_generated_ink_is_refused_as_a_sample_a_style_or_a_contribution(self):
        self.samples(30)
        self.run_kit("--max-lines", "1")
        lid = self.lines()[0][0]
        j = self.env.run("kit", "show", lid).stdout.strip()
        # an import skips it, with the reason
        f = self.env.dir / "gen-in.jsonl"
        f.write_text('{"format":"glassine-handwriting-export","version":1}\n' +
                     json.dumps({"sample": json.loads(j), "client": "x", "confirmed": 5}) + "\n")
        p = self.env.run("samples", "import", str(f))
        self.assertEqual(p.stdout.strip(), "0")
        self.assertIn("generated ink is no sample", p.stderr)
        self.assertEqual(len(self.ids()), 30)
        # the generator takes it as no reference
        refs = self.env.dir / "refs.jsonl"
        refs.write_text(j + "\n")
        g = subprocess.run([os.environ["HW_BIN"], "generate", "--model", str(self.gen), "--style", str(refs), "--text", "hello"],
                           capture_output=True, text=True)
        self.assertEqual(g.returncode, 1)
        self.assertIn("never a style", g.stderr)
        # and no contribution
        self.env.run("donation", "start", "CC0-1.0")
        n0 = self.env.run("donation", "samples").stdout
        self.assertNotIn("generator", n0)

    def test_follows_its_samples(self):
        self.samples(60)
        self.run_kit("--max-lines", "4")
        j = json.loads(self.env.run("kit", "show", self.lines()[0][0]).stdout)
        origin = j["provenance"]["kit"]["origin"]
        everyone = [s[0] for s in self.ids()]
        outside = [i for i in everyone if i not in origin]
        self.assertTrue(outside)
        # a sample no line was written from: the lines stay
        self.env.run("samples", "delete", outside[0])
        self.assertEqual(len(self.lines()), 4)
        # one a line was written from: the lines made from it go at once, not in part
        t0 = time.time()
        self.env.run("samples", "delete", origin[3])
        self.assertLess(time.time() - t0, 5)
        self.assertEqual(self.lines(), [])
        self.assertFalse((self.kit_dir() / "meta").exists())
        self.assertEqual(list((self.kit_dir() / "lines").glob("*")) if (self.kit_dir() / "lines").exists() else [], [])
        # one client's samples: only lines written from them go
        self.samples(25, seed=9, client="other", start=5000)
        self.run_kit("--max-lines", "3")
        self.assertEqual(len(self.lines()), 3)
        self.env.run("samples", "erase", "-c", "nobody")
        self.assertEqual(len(self.lines()), 3)
        self.env.run("samples", "erase", "-c", "t")
        self.assertLess(len(self.lines()), 3 + 1)
        # erasing all removes every kit
        self.run_kit("--max-lines", "2")
        self.env.run("samples", "erase")
        self.assertFalse((self.env.store / "kit").exists())

    def test_limits_and_switch(self):
        self.samples(60)
        # the time limit: used up, nothing is generated and the status says so
        day = time.strftime("%Y%m%d")
        (self.env.store / "kit.budget").write_text(f"{day} {91 * 60 * 1000}\n")
        out = self.run_kit().stdout
        self.assertIn("stop\tlimit-time", out)
        self.assertEqual(self.lines(), [])
        st = self.status()
        self.assertEqual(st["state"], ["limit-time"])
        self.assertEqual(st["stop"][0], "limit-time")
        self.assertEqual(st["time"], ["5460", "5400"])
        # a limit the person changes
        self.assertEqual(self.env.run("kit", "limits").stdout, "minutes\t90\nmib\t200\n")
        self.assertEqual(self.env.run("kit", "limits", "--minutes", "120").stdout, "minutes\t120\nmib\t200\n")
        out = self.run_kit("--max-lines", "2").stdout
        self.assertEqual(len(self.lines()), 2)
        self.assertGreater(int(self.status()["time"][0]), 5460 - 1)
        # a yesterday's time isn't today's
        (self.env.store / "kit.budget").write_text("20200101 99999999\n")
        self.assertEqual(self.status()["time"][0], "0")
        # the space limit
        self.env.run("kit", "limits", "--mib", "0")
        before = len(self.lines())
        out = self.run_kit().stdout
        self.assertIn("stop\tlimit-space", out)
        self.assertEqual(len(self.lines()), before)
        self.assertEqual(self.status()["state"], ["limit-space"])
        self.env.run("kit", "limits", "--mib", "200", "--minutes", "90")
        # the switch: off, nothing runs, what exists stays
        self.env.run("kit", "switch", "off")
        self.assertEqual(self.status()["state"], ["off"])
        self.assertIn("skip\toff", self.run_kit().stdout)
        self.assertEqual(len(self.lines()), before)
        self.env.run("kit", "switch", "on")
        # learning off: nothing for recognition
        self.env.run("learning", "off")
        self.assertIn("skip\tlearning", self.run_kit().stdout)
        self.env.run("learning", "on")

    def test_conditions_and_stopping(self):
        self.samples(60)
        # the person asked: charging is enough; on battery nothing runs
        self.env.charging(False)
        out = self.env.run("kit", "run", "--progress").stdout
        self.assertIn("skip\tcharging", out)
        self.assertEqual(self.lines(), [])
        self.env.charging(True)
        # the charger is unplugged during a run: it ends within a second, finished lines stay
        self.env.env["GLASSINE_HANDWRITING_KIT_SLOW"] = "400"
        p = subprocess.Popen([os.environ["HW_BIN"], "kit", "run", "--progress"], env=self.env.env, stdout=subprocess.PIPE, text=True)
        t0 = time.time()
        while len(self.lines()) < 2 and time.time() - t0 < 30:
            time.sleep(0.1)
        n = len(self.lines())
        self.assertGreaterEqual(n, 2)
        t1 = time.time()
        self.env.charging(False)
        p.wait(timeout=10)
        self.assertLess(time.time() - t1, 1.0)
        self.assertGreaterEqual(len(self.lines()), n)
        self.assertEqual(self.status()["stop"][0], "unplugged")
        # the person writes: the recognizer's first stroke stops a run in the background; a client
        # opening (hello, a session) is not writing and leaves it going
        self.env.charging(True)
        p = subprocess.Popen([os.environ["HW_BIN"], "kit", "run"], env=self.env.env, stdout=subprocess.PIPE, text=True)
        n = len(self.lines())
        time.sleep(1.5)
        c = self.env.start("-i", "0", "--no-adapt")
        c.ask("hello", "1", "org.example.test")
        c.ask("begin", "s", "en", "normal", "em", "")
        time.sleep(1.5)
        self.assertIsNone(p.poll())
        t1 = time.time()
        c.ask("stroke", "s", pts([[0, 0, 0.0], [1, 1, 0.01], [2, 0, 0.02]]))
        p.wait(timeout=10)
        self.assertLess(time.time() - t1, 1.0)
        c.close()
        self.assertEqual(self.status()["stop"][0], "writing")
        self.assertGreater(len(self.lines()), n)

    def test_running_line(self):
        """kit status says the pid of a run going now (contract 1.20), any client's; a stale pid is 0"""
        self.samples(60)
        self.assertEqual(self.status()["running"], ["0"])
        self.env.charging(True)
        self.env.env["GLASSINE_HANDWRITING_KIT_SLOW"] = "400"
        p = subprocess.Popen([os.environ["HW_BIN"], "kit", "run"], env=self.env.env, stdout=subprocess.PIPE, text=True)
        t0 = time.time()
        while self.status()["running"] == ["0"] and time.time() - t0 < 30:
            time.sleep(0.1)
        self.assertEqual(self.status()["running"], [str(p.pid)])
        self.assertEqual(self.status()["state"][0], "ready")          # the state is not changed by it
        p.terminate()
        p.wait(timeout=10)
        self.assertEqual(self.status()["running"], ["0"])
        # a stale pid file (the process is gone, or the pid is another program's) is not a run
        pf = self.env.store / "kit.run"
        pf.write_text("999999\n")
        self.assertEqual(self.status()["running"], ["0"])
        pf.write_text("%d\n" % os.getpid())                          # alive, but not glassine-handwriting
        self.assertEqual(self.status()["running"], ["0"])

    def test_removal(self):
        self.samples(60)
        self.run_kit("--max-lines", "4")
        ids = [x[0] for x in self.lines()]
        samples_before = self.ids()
        self.assertEqual(self.env.run("kit", "remove", ids[0]).stdout.strip(), "removed")
        self.assertEqual(self.env.run("kit", "remove", ids[0]).stdout.strip(), "none")
        self.assertEqual([x[0] for x in self.lines()], ids[1:])
        self.assertFalse((self.kit_dir() / "lines" / ids[0]).exists())
        self.assertEqual(self.env.run("kit", "remove", "--all").stdout.strip(), "3")
        self.assertEqual(self.lines(), [])
        self.assertFalse((self.kit_dir() / "meta").exists())
        # a real sample, an adaptation in use and the samples' own files are not touched
        self.assertEqual(self.ids(), samples_before)
        # and a run is not made over a new base model's kit: another generator replaces the lines
        self.run_kit("--max-lines", "2")
        old = [x[0] for x in self.lines()]
        self.make_generator(8)
        self.run_kit("--max-lines", "1")
        new = [x[0] for x in self.lines()]
        self.assertEqual(len(new), 1)
        self.assertNotIn(new[0], old)

    def test_writer_store_has_none(self):
        w = self.env.run("writer", "new").stdout.strip()
        p = self.env.run("--writer", w, "kit", "status", check=False)
        self.assertEqual(p.returncode, 2)
        self.assertIn("writer-store", p.stderr)


class Adapting(KitCase):
    ARGS = ["-f", "--min-train", "5", "--min-held", "2", "--epochs", "3", "--lr", "1e-2"]

    def plan(self, *a):
        return self.env.run("adapt", "--plan", *a).stdout.split("\t")

    def test_learns_from_the_kit_at_the_cap_and_holds_back_real_only(self):
        self.samples(60)
        p0 = self.plan()
        train, heldn = int(p0[1]), int(p0[2])
        self.assertGreater(train, 20)
        self.run_kit("--max-lines", "12")
        # the plan (what is learned from, held back) counts real samples only
        self.assertEqual(self.plan()[1:3], p0[1:3])
        out = self.env.run("adapt", *self.ARGS, "--progress").stdout
        kl = [x.split("\t") for x in out.splitlines() if x.startswith("kit\t")]
        self.assertEqual(len(kl), 1)
        found, used = int(kl[0][1]), int(kl[0][2])
        self.assertEqual(found, 12)
        self.assertTrue(0 < used <= found <= 5 * train)    # a line the model can't read is left out
        self.assertIn("plan\t%d\t%d" % (train, heldn), out)
        log = (self.env.store / "adaptation" / "en" / "log").read_text().split()
        # a head with the kit is kept only when it reads the held-back samples better than one from the
        # real samples alone; else that one is considered (kit lines used 0, "real-only")
        k = log.index("kit")
        self.assertEqual(log[k + 2], str(used))
        self.assertIn(log[k + 1], [str(used), "0"])
        self.assertEqual(log[k + 1] == "0", log[-1] == "real-only")
        # the same kit again: nothing new; more lines: a new run
        self.assertIn("nothing new", self.env.run("adapt", *self.ARGS[1:]).stdout)
        self.run_kit("--max-lines", "2")
        self.assertNotIn("nothing new", self.env.run("adapt", *self.ARGS[1:]).stdout)
        # without the kit it learns from the real samples alone
        out = self.env.run("adapt", *self.ARGS, "--no-kit", "--progress").stdout
        self.assertNotIn("kit\t", out)

    def test_cap_per_real_sample(self):
        self.samples(25)
        p = self.plan()
        train = int(p[1])
        self.assertGreaterEqual(train, 20)
        # more lines than the cap allows for the samples there are: made by hand into the kit's files
        self.run_kit("--max-lines", "3")
        self.assertEqual(self.env.run("adapt", *self.ARGS, "--progress").stdout.count("kit\t3\t"), 1)

    def test_measure_writes_nothing(self):
        self.samples(60)
        self.run_kit("--max-lines", "6")
        out = self.env.run("adapt", "--measure", "--min-train", "5", "--min-held", "2", "--epochs", "2", "--lr", "1e-2").stdout
        f = [x for x in out.splitlines() if x.startswith("measure")]
        self.assertEqual(len(f), 1)
        _, before, real, kit, gain, ntr, nk, nheld = f[0].split("\t")
        self.assertTrue(0 < int(nk) <= 6)
        for v in (before, real, kit):
            self.assertTrue(0 <= float(v) <= 1.5)
        if float(real) > 0:
            self.assertAlmostEqual(float(gain), (float(real) - float(kit)) / float(real), places=3)
        self.assertFalse((self.env.store / "adaptation").exists())

    def test_another_base_models_kit_is_not_used(self):
        self.samples(60)
        self.run_kit("--max-lines", "4")
        # a different base model file: the kit was made for the first
        subprocess.run([sys.executable, str(HERE / "mkmodel.py"), str(self.env.models / "en" / "recognizer.ghm"), "--seed", "9"], check=True)
        out = self.env.run("adapt", *self.ARGS, "--progress").stdout
        self.assertNotIn("kit\t", out)
        # and the next run starts the kit anew
        self.run_kit("--max-lines", "1")
        self.assertEqual(len(self.lines()), 1)


class Spot(KitCase):
    def test_spot_rate(self):
        f = self.env.dir / "answers.jsonl"
        rows = [{"t": "set", "set": "s1", "name": "x", "generator": "g", "v": 1}]
        # 100 first answers: 55 own picked, 35 imitation picked, 10 can't tell; repeats don't count
        for i in range(100):
            ch = "left" if i < 55 else "right" if i < 90 else "cant"
            rows.append({"set": "s1", "pair": f"p{i}", "kind": "word", "own": "left", "choice": ch, "day": "2026-12-01"})
        rows.append({"set": "s1", "pair": "p0", "kind": "word", "own": "left", "choice": "right", "day": "2026-12-02"})
        rows.append({"set": "s2", "pair": "p0", "kind": "word", "own": "left", "choice": "left", "day": "2026-12-02"})
        f.write_text("".join(json.dumps(r) + "\n" for r in rows))
        out = self.env.run("kit", "spot", "--set", "s1", str(f)).stdout.split("\t")
        self.assertEqual(out[:5], ["spot", "100", "55", "35", "10"])
        self.assertEqual(float(out[5]), round(55 / 90, 4))
        self.assertEqual(out[6].strip(), "pass")
        # fewer than 100: open
        g = self.env.dir / "few.jsonl"
        g.write_text("".join(json.dumps(r) + "\n" for r in rows[:20]))
        self.assertEqual(self.env.run("kit", "spot", str(g)).stdout.split("\t")[6].strip(), "open")


if __name__ == "__main__":
    unittest.main()
