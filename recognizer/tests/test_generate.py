#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""`glassine-handwriting generate` (spec 010, docs/generator.md) on a random-weight model and
synthetic reference ink: the output is stroke lines in the sample format, the same for the same
seed and for any thread count, draft N of a run is draft N alone (--first), a seed changes it,
--bench and --trace work, and what can't be done is refused with a reason and exit 1.
Also: the model file is not mistaken for a recognizer (`model check`), and the writer in
train/ (export-generator) reads and writes the file as mkgen.py does.

    HW_BIN=path/to/glassine-handwriting python3 tests/test_generate.py
"""
import json
import math
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIN = os.environ.get("HW_BIN") or str(HERE.parent / "build" / "glassine-handwriting")
sys.path.insert(0, str(HERE))
import mkrefs  # noqa: E402


def run(*args, ok=True):
    # the drafts themselves (--raw); the quality steps that choose among them are in test_genq.py
    p = subprocess.run([BIN, "generate", "--raw", *args], capture_output=True, text=True)
    if ok:
        assert p.returncode == 0, (p.returncode, p.stderr)
    return p


class Generate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.model = d / "generator.ghg"
        subprocess.run([sys.executable, str(HERE / "mkgen.py"), str(cls.model), "--seed", "7", "--scale", "2.0"], check=True)
        cls.refs = d / "refs.jsonl"
        subprocess.run([sys.executable, str(HERE / "mkrefs.py"), str(cls.refs), "--lines", "6", "--seed", "3"], check=True)
        cls.d = d

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def gen(self, text="hello world", drafts=3, seed=5, extra=(), ok=True):
        return run("--model", str(self.model), "--style", str(self.refs), "--text", text, "--drafts", str(drafts),
                   "--seed", str(seed), *extra, ok=ok)

    def test_sample_format(self):
        out = self.gen().stdout.splitlines()
        self.assertEqual(len(out), 3)
        for i, l in enumerate(out):
            s = json.loads(l)
            self.assertEqual(s["version"], 1)
            self.assertEqual(s["text"], "hello world")
            self.assertEqual(s["units"], {"xy": "em"})
            self.assertEqual(s["source"], "synthetic")
            self.assertEqual(len(s["spans"]), len("hello world"))
            self.assertEqual(s["spans"][5], [])           # the space owns no stroke
            self.assertEqual(s["provenance"]["generator"]["draft"], i)
            self.assertEqual(s["provenance"]["generator"]["seed"], 5)
            n = len(s["strokes"])
            for sp in s["spans"]:
                for k in sp:
                    self.assertTrue(0 <= k < n)
            t = -1
            for st in s["strokes"]:
                for p in st:
                    self.assertTrue(all(math.isfinite(v) for v in p[:3]))
                    self.assertGreater(p[2], t)
                    t = p[2]
            owners = {k for sp in s["spans"] for k in sp}
            self.assertEqual(owners, set(range(n)))       # every stroke belongs to a character

    def test_deterministic_and_seeded(self):
        a = self.gen().stdout
        self.assertEqual(a, self.gen().stdout)
        self.assertEqual(a, self.gen(extra=("--threads", "3")).stdout)
        self.assertNotEqual(a, self.gen(seed=6).stdout)
        lines = a.splitlines()
        self.assertNotEqual(lines[0], lines[1])

    def test_draft_alone(self):
        full = self.gen(drafts=4).stdout.splitlines()
        one = self.gen(drafts=1, extra=("--first", "2")).stdout.splitlines()[0]
        self.assertEqual(json.loads(one)["strokes"], json.loads(full[2])["strokes"])
        self.assertEqual(json.loads(one)["provenance"]["generator"]["draft"], 2)

    def test_geometry_options(self):
        # the model's unit is the writer's x-height, measured on the reference ink (the trace has it)
        tr = self.d / "geo.jsonl"
        a = json.loads(self.gen(drafts=1, extra=("--trace", str(tr))).stdout)
        xh = json.loads(tr.read_text().splitlines()[0])["style"]["xh"]
        self.assertGreater(xh, 0)
        c = json.loads(self.gen(drafts=1, extra=("--xh", repr(xh))).stdout)
        self.assertEqual(len(a["strokes"]), len(c["strokes"]))
        for p, q in zip(a["strokes"][0][:20], c["strokes"][0][:20]):
            self.assertAlmostEqual(p[0], q[0], places=6)
            self.assertAlmostEqual(p[1], q[1], places=6)
        b = json.loads(self.gen(drafts=1, extra=("--xh", repr(2 * xh), "--baseline", "2")).stdout)
        self.assertEqual(len(a["strokes"]), len(b["strokes"]))
        pa, pb = a["strokes"][0][0], b["strokes"][0][0]
        self.assertAlmostEqual(pb[0], 2 * pa[0], places=5)
        self.assertAlmostEqual(pb[1] - 2, 2 * (pa[1] - 1), places=5)

    def test_bench_and_trace(self):
        o = self.gen(drafts=4, extra=("--bench", "--reps", "2")).stdout
        self.assertIn("bench\tstyle_ms", o)
        self.assertIn("bench\tdrafts\t4\t", o)
        tr = self.d / "trace.jsonl"
        self.gen(drafts=2, extra=("--trace", str(tr)))
        lines = [json.loads(l) for l in tr.read_text().splitlines()]
        self.assertIn("style", lines[0])
        self.assertEqual(len(lines[0]["style"]["dsc"]), 13)
        for j in lines[1:]:
            self.assertEqual(len(j["u"]), j["steps"])
            self.assertEqual(len(j["z"]), 2 * j["steps"])
            self.assertEqual(len(j["ids"]), j["nc"])
        self.assertEqual({j["draft"] for j in lines[1:]}, {0, 1})

    def test_model_directory(self):
        d = self.d / "dir"
        d.mkdir(exist_ok=True)
        (d / "generator.ghg").write_bytes(self.model.read_bytes())
        o = run("--model", str(d), "--style", str(self.refs), "--text", "ab", "--drafts", "1", "--seed", "1").stdout
        self.assertEqual(len(o.splitlines()), 1)

    def test_refusals(self):
        p = self.gen(text="café", ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("U+00E9", p.stderr)
        self.assertEqual(self.gen(text="   ", ok=False).returncode, 1)
        p = run("--model", "/nonexistent.ghg", "--style", str(self.refs), "--text", "a", ok=False)
        self.assertEqual(p.returncode, 1)
        p = run("--model", str(self.model), "--style", "/nonexistent.jsonl", "--text", "a", ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(run("--model", str(self.model), "--text", "a", ok=False).returncode, 2)
        self.assertEqual(run("--model", str(self.model), "--style", str(self.refs), "--text", "a", "--drafts", "0", ok=False).returncode, 2)
        bad = self.d / "bad.jsonl"
        bad.write_text("not json\n")
        p = run("--model", str(self.model), "--style", str(bad), "--text", "a", ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("bad.jsonl:1", p.stderr)
        empty = self.d / "empty.jsonl"
        empty.write_text("")
        self.assertEqual(run("--model", str(self.model), "--style", str(empty), "--text", "a", ok=False).returncode, 1)


    def stream(self, *extra, text="hello world", ok=True):
        p = subprocess.run([BIN, "generate", "--model", str(self.model), "--style", str(self.refs), "--text", text, "--stream",
                            "--seed", "5", *extra], capture_output=True, text=True)
        if ok:
            self.assertEqual(p.returncode, 0, p.stderr)
        return p, [json.loads(l) for l in p.stdout.splitlines()]

    def test_stream_is_the_raw_draft_as_it_decodes(self):
        """--stream: JSON lines (ready, pts, chunk, done); the points are the --raw --drafts 1 line's, chunk by chunk"""
        p, ev = self.stream()
        self.assertEqual([e["t"] for e in ev][:1] + [ev[-1]["t"]], ["ready", "done"])
        ready = ev[0]
        self.assertGreater(ready["xh"], 0)
        self.assertEqual(ready["step_ms"], 5)
        chunks = [e for e in ev if e["t"] == "chunk"]
        self.assertEqual([c["chunk"] for c in chunks], [0, 1])
        self.assertTrue(len([e for e in ev if e["t"] == "pts"]) >= 2)
        # ink arrives before the end: a points line comes before the last chunk's end record
        self.assertEqual(ev.index(chunks[0]) > 1, True)
        line = json.loads(self.gen(drafts=1, seed=5).stdout.splitlines()[0])
        n = sum(len(e["x"]) for e in ev if e["t"] == "pts")
        self.assertEqual(ev[-1]["points"], n)
        npts = sum(len(s) for s in line["strokes"])
        self.assertEqual(n, npts)
        # the same points, the same pen lifts: em x = (x - xmin + cursor) * xh, y = 1 - y * xh
        xh, gap = ready["xh"], ready["gap"]
        flat = [p for s in line["strokes"] for p in s]
        i, cursor = 0, 0.0
        ends = []
        for c in chunks:
            pts = [e for e in ev if e["t"] == "pts" and e["chunk"] == c["chunk"]]
            for e in pts:
                for x, y, en in zip(e["x"], e["y"], e["end"]):
                    self.assertAlmostEqual(flat[i][0], (x - c["xmin"] + cursor) * xh, places=4)
                    self.assertAlmostEqual(flat[i][1], 1.0 - y * xh, places=4)
                    ends.append(en)
                    i += 1
            cursor += c["xmax"] - c["xmin"] + gap
        self.assertEqual(sum(ends), len(line["strokes"]))
        # any thread count gives the same ink
        _, ev4 = self.stream("--threads", "4")
        key = lambda evs: [(e["x"], e["y"], e["end"]) for e in evs if e["t"] == "pts"]
        flat1 = [v for e in key(ev) for v in zip(*e)]
        flat4 = [v for e in key(ev4) for v in zip(*e)]
        self.assertEqual(flat1, flat4)

    def test_stream_refusals(self):
        p, ev = self.stream(text="caf\u00e9", ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertEqual(ev[-1]["t"], "error")
        self.assertIn("U+00E9", ev[-1]["why"])
        for extra in (["--bench"], ["--drafts", "2"]):
            self.assertEqual(self.stream(*extra, ok=False)[0].returncode, 2)

    def test_serve_a_new_request_stops_the_running_one(self):
        """--serve: one process, the style worked out once; `write` starts, a later `write` or `cancel` stops it"""
        p = subprocess.Popen([BIN, "generate", "--model", str(self.model), "--style", str(self.refs), "--serve", "--seed", "5"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1)
        self.addCleanup(lambda: (p.kill(), p.wait(), p.stdout.close()))
        self.assertEqual(json.loads(p.stdout.readline())["t"], "ready")
        long = "hello world " * 150
        p.stdin.write("write\ta1\t%s\n" % long.strip())
        p.stdin.flush()
        first = json.loads(p.stdout.readline())
        self.assertEqual((first["t"], first["id"]), ("pts", "a1"))
        p.stdin.write("write\ta2\tgood day\n")
        p.stdin.flush()
        seen = []
        for line in p.stdout:
            e = json.loads(line)
            seen.append((e["t"], e["id"]))
            if e["t"] == "done" and e["id"] == "a2":
                break
        self.assertIn(("stopped", "a1"), seen)
        a1_after = seen[seen.index(("stopped", "a1")) + 1:]
        self.assertTrue(all(i == "a2" for _, i in a1_after))     # nothing of the old text after it stopped
        p.stdin.write("write\ta3\t%s\n" % long.strip())
        p.stdin.write("cancel\n")
        p.stdin.flush()
        p.stdin.close()
        rest = [json.loads(l) for l in p.stdout]
        self.assertTrue(all(e["id"] == "a3" for e in rest))
        self.assertEqual(p.wait(timeout=20), 0)

    def test_line_generator(self):
        """architecture 2 (tests/mkgen2.py): raw drafts in the sample format, the same for any threads and group; the stream
        gives each word with the model's own gap to the next in its line; the quality steps are refused"""
        m2 = self.d / "generator2.ghg"
        subprocess.run([sys.executable, str(HERE / "mkgen2.py"), str(m2), "--seed", "3"], check=True)
        text = "hello world quick brown fox"
        base = [BIN, "generate", "--model", str(m2), "--style", str(self.refs), "--text", text, "--seed", "5"]
        a = subprocess.run(base, capture_output=True, text=True)
        self.assertEqual(a.returncode, 0, a.stderr)
        s = json.loads(a.stdout)
        self.assertEqual(s["text"], text)
        self.assertTrue(s["strokes"])
        b = subprocess.run(base + ["--threads", "3", "--group", "1"], capture_output=True, text=True)
        self.assertEqual(a.stdout, b.stdout)
        p = subprocess.run(base + ["--stream"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        ev = [json.loads(l) for l in p.stdout.splitlines()]
        self.assertEqual((ev[0]["t"], ev[-1]["t"]), ("ready", "done"))
        chunks = [e for e in ev if e["t"] == "chunk"]
        self.assertEqual([c["chunk"] for c in chunks], [0, 1, 2, 3, 4])
        # lines of 12 characters: "hello world" "quick brown" "fox": a gap after the first word of the first two
        self.assertEqual([("gap" in c) for c in chunks], [True, False, True, False, False])
        self.assertEqual(sum(len(e["x"]) for e in ev if e["t"] == "pts"), sum(len(st) for st in s["strokes"]))
        q = subprocess.run(base + ["--score-cut", "0.5"], capture_output=True, text=True)
        self.assertEqual(q.returncode, 2)
        self.assertIn("architecture 2", q.stderr)

    def test_not_a_recognizer(self):
        p = subprocess.run([BIN, "model", "check", str(self.model)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 1)
        self.assertIn("refused", p.stdout)

    def test_writer_in_train(self):
        try:
            import numpy  # noqa: F401
            sys.path.insert(0, str(HERE.parent.parent / "train" / "src"))
            from glassine_train.generator import read_ghg, write_ghg
        except ImportError:
            self.skipTest("needs the trainer's environment")
        g = read_ghg(self.model)
        out = self.d / "rewritten.ghg"
        write_ghg(out, g["tensors"], "".join(g["charset"]), g["primer"], g["cfg"], g["recipe"])
        self.assertEqual(out.read_bytes(), self.model.read_bytes())


if __name__ == "__main__":
    unittest.main()
