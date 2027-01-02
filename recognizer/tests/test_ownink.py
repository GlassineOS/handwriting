#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""generate --own with the person's own ink put together (docs/generator.md, "Their own ink"; spec 007 FR-039), on
made-up ink and a random-weight generator of architecture 2: the stream (a word the ink can't give is the model's),
the 100 samples it needs, cancel, and that the store is left byte for byte as it was. The writer itself is
tests/test-ownink.c's.

    HW_BIN=path/to/glassine-handwriting python3 tests/test_ownink.py
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.environ.setdefault("HW_BIN", str(HERE.parent / "build" / "glassine-handwriting"))
sys.path.insert(0, str(HERE))
from test_kit import KitCase, held  # noqa: E402

TEXT = "the quick brown ZZ fox jumps over lazy dogs"


def parse(out):
    return [json.loads(ln) for ln in out.splitlines()]


def word(ev, i):
    """a chunk's first x and its chunk line"""
    xs = [x for e in ev if e["t"] == "pts" and e["chunk"] == i for x in e["x"]]
    return xs, next(e for e in ev if e["t"] == "chunk" and e["chunk"] == i)


class OwnInk(KitCase):
    def make_generator(self, seed):
        subprocess.run([sys.executable, str(HERE / "mkgen2.py"), str(self.gen / "generator.ghg"), "--seed", "3"], check=True)

    def stream(self, *args, text=TEXT):
        return parse(self.env.run("generate", "--own", "--stream", "--text", text, "--seed", "5", *args).stdout)

    def usable(self):
        return sum(not held(line[0]) for line in self.ids())

    def store(self):
        return {str(f.relative_to(self.env.store)): f.read_bytes() for f in self.env.store.rglob("*") if f.is_file()}

    def test_stream(self):
        self.samples(100, seed=5)
        self.assertLess(self.usable(), 100)
        # fewer than 100 usable samples: the model writes everything, as before
        few, model = self.stream(), self.stream("--ink", "model")
        self.assertEqual(few[:-1], model[:-1])
        self.samples(100, seed=6, start=5000)
        self.assertGreaterEqual(self.usable(), 100)
        self.stream()       # (the store's index is made by whoever reads it first)
        before = self.store()
        ev = self.stream()
        self.assertEqual(before, self.store())
        self.assertEqual((ev[0]["t"], ev[-1]["t"]), ("ready", "done"))
        self.assertEqual(ev[-1]["points"], sum(len(e["x"]) for e in ev if e["t"] == "pts"))
        self.assertTrue(set("Zthe") <= set(ev[0]["chars"]))
        self.assertGreater(ev[0]["gap"], 0)
        self.assertNotEqual(ev[1:-1], self.stream("--ink", "model")[1:-1])
        self.assertEqual(ev[:-1], self.stream()[:-1])       # the same ink again
        words = TEXT.split()
        order = [(e["chunk"], e["t"]) for e in ev[1:-1]]
        self.assertEqual(order, sorted(order, key=lambda o: (o[0], o[1] == "chunk")))
        self.assertEqual([c for c, t in order if t == "chunk"], list(range(len(words))))
        offs = [TEXT.index(w) for w in words]
        for e in ev:
            if e["t"] == "pts":
                i = e["chunk"]
                self.assertTrue(all(offs[i] <= c < offs[i] + len(words[i]) for c in e["ch"]))
        # ZZ is the model's (no Z in the samples), the others their own ink, from x = 0
        zz = words.index("ZZ")
        for i in range(len(words)):
            xs, c = word(ev, i)
            if i == zz:
                continue
            self.assertEqual(c["ok"], 1)
            self.assertEqual((c["xmin"], min(xs)), (0, 0))
        # the space is box to box: the gap printed allows for where the next word's first point is
        leads = []
        for i in range(len(words) - 1):
            c = word(ev, i)[1]
            if i + 1 == zz:
                self.assertNotIn("gap", c)
                continue
            if i + 1 == len(words):
                continue
            xs, nxt = word(ev, i + 1)
            lead = xs[0] - nxt["xmin"]
            leads.append(lead)
            self.assertTrue(0.9 - 1e-5 <= c["gap"] - lead <= 2.2 + 1e-5, (i, c["gap"], lead))
        self.assertGreater(max(leads), 0.1)
        # a word twice is two drawings
        two = self.stream(text="lazy lazy")
        self.assertNotEqual(word(two, 0)[0], word(two, 1)[0])
        # a character neither has: as the model alone says it
        bad = parse(self.env.run("generate", "--own", "--stream", "--text", "the \u20ac", check=False).stdout)
        self.assertEqual((bad[-1]["t"], "U+20AC" in bad[-1]["why"]), ("error", True))
        for args in (["--own", "--ink", "no"], ["--style", "x", "--ink", "own"]):
            r = self.env.run("generate", *args, "--stream", "--text", "a", check=False)
            self.assertEqual(r.returncode, 2)

        # --serve: a cancel between words, then the next text
        p = subprocess.Popen([os.environ["HW_BIN"], "generate", "--own", "--serve"], env=self.env.env, text=True,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        try:
            self.assertEqual(json.loads(p.stdout.readline())["t"], "ready")

            def send(line):
                p.stdin.write(line + "\n")
                p.stdin.flush()

            def until_end():
                out = []
                while not out or out[-1]["t"] not in ("done", "stopped", "error"):
                    out.append(json.loads(p.stdout.readline()))
                return out

            send("write\ta\t" + "the ZZ " * 400)
            self.assertEqual(json.loads(p.stdout.readline())["id"], "a")
            send("cancel")
            out = until_end()
            self.assertEqual(out[-1]["t"], "stopped")
            send("write\tb\tover the dogs")
            out = until_end()
            self.assertEqual((out[-1]["t"], sum(e["t"] == "chunk" for e in out)), ("done", 3))
            p.stdin.close()
            self.assertEqual(p.wait(timeout=30), 0)
        finally:
            p.kill()
            p.stdout.close()

    def test_language_nothing_reads(self):
        """samples stored without letters (their language had no recognizer) give their ink too: what the recognizer finds
        in them is kept beside the store's samples, by id, without text or ink, and goes with the sample"""
        self.samples(200)
        self.assertGreaterEqual(self.usable(), 100)
        f = self.env.dir / "de.jsonl"
        with open(f, "w") as o:
            o.write('{"format":"glassine-handwriting-export","version":1}\n')
            for i in range(12):
                st = [[[1, 1 + i / 50, 0], [1.3, 1.5, 0.01], [1.5, 2, 0.02]], [[1, 1.5, 0.1], [1.4, 1.5, 0.11]]]
                s = {"version": 1, "text": "\u20ac", "lang": "de", "source": "prompted", "spans_source": "inferred",
                     "units": {"xy": "em"}, "strokes": st, "spans": [[]]}
                o.write(json.dumps({"sample": s, "client": "t", "confirmed": 9000 + i, "source": "prompted"}) + "\n")
        self.assertNotIn("\u20ac", self.stream()[0]["chars"])
        self.env.run("samples", "import", str(f))
        de = [r[0] for r in self.ids() if "de" in r and not held(r[0])]
        self.assertGreater(len(de), 2)
        self.env.run("samples", "list")
        before = self.store()
        ev = self.stream(text="the \u20ac")
        self.assertIn("\u20ac", ev[0]["chars"])
        self.assertEqual(ev[-1]["t"], "done")
        after = self.store()
        new = after.pop("letters/matched").decode()
        for d in (before, after):
            d.pop("size", None)         # (the measured letters, derived: whoever runs the recognizer writes it)
        self.assertEqual(before, after)
        self.assertEqual(sorted(ln.split()[0] for ln in new.splitlines()[1:]), sorted(de))
        self.assertTrue(all(ln.split()[1:] == ["1.000", "0,1"] for ln in new.splitlines()[1:]), new)
        # known now: the same ink, nothing written again; whatever the language asked for
        at = (self.env.store / "letters" / "matched").stat().st_mtime_ns
        self.assertEqual(ev[:-1], self.stream(text="the \u20ac")[:-1])
        self.assertEqual(ev[:-1], self.stream("--lang", "de", text="the \u20ac")[:-1])
        self.assertEqual(at, (self.env.store / "letters" / "matched").stat().st_mtime_ns)
        # a file of another model, or a broken one, is made again
        for bad in (new.replace(new.split()[2], "0" * 16, 1), new[:40], new.replace("0,1", "0,7")):
            (self.env.store / "letters" / "matched").write_text(bad)
            self.stream()
        (self.env.store / "letters" / "matched").unlink()
        self.assertEqual(ev[:-1], self.stream(text="the \u20ac")[:-1])
        # a removed sample's line goes
        self.env.run("samples", "delete", de[0])
        self.stream()
        self.assertNotIn(de[0], (self.env.store / "letters" / "matched").read_text())


def load_tests(loader, tests, pattern):
    return loader.loadTestsFromTestCase(OwnInk)


if __name__ == "__main__":
    unittest.main()
