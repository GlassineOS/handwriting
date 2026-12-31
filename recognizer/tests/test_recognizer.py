#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host acceptance for glassine-handwriting (spec 001): the line contract against recorded
stroke files (recognize, streaming, prompted alignment, gestures), the sample rules (no
sample without confirmation, none from a private field, erase and export/import round
trip), the adaptation (a better one is kept, a worse one is rejected, an erase drops a
running one), the donation file, the idle exit.

    HW_BIN=path/to/glassine-handwriting python3 tests/test_recognizer.py [TEST...]

Python 3 standard library only. A random-weight model is built per run (tests/mkmodel.py):
its readings are nonsense, so text is checked only with HW_MODEL_DIR set (a directory with
en/recognizer.ghm, the trained model).
"""

import json
import math
import os
import random
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIN = Path(os.environ.get("HW_BIN") or HERE.parent / "glassine-handwriting").resolve()
INK = [json.loads(line) for line in (HERE / "data" / "ink.jsonl").read_text().splitlines()]
REAL = os.environ.get("HW_MODEL_DIR")


def edits(a, b):
    """character edit distance"""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def ast_chars():
    """the trainer's character set (text.py CHARS)"""
    import ast
    src = (HERE.parent.parent / "train" / "src" / "glassine_train" / "text.py").read_text()
    for node in ast.parse(src).body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "CHARS" for t in node.targets):
            return ast.literal_eval(node.value)
    raise SystemExit("text.py: no CHARS")


def pts(stroke, t0=0.0):
    """sample-format points (t in s) -> the contract's POINTS (t in ms)"""
    return " ".join(f"{p[0]:.4f},{p[1]:.4f},{(p[2] - t0) * 1000:.1f}" for p in stroke)


def fnv(b):
    """a sample's id: the first 16 hex digits of the 64-bit FNV-1a of its line"""
    h = 1469598103934665603
    for x in b:
        h = ((h ^ x) * 1099511628211) & (2 ** 64 - 1)
    return "%016x" % h


def esc(s):
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def unesc(s):
    return s.replace("\\t", "\t").replace("\\n", "\n").replace("\\r", "\r").replace("\\\\", "\\")


class Env:
    """A model directory and a person's home of their own (ref: a random model reading the
    reference-height features, ghm version 2)."""

    def __init__(self, model_dir=None, ref=False, scale=None):
        self.dir = Path(tempfile.mkdtemp(prefix="hw-test-"))
        self.models = self.dir / "models"
        (self.models / "en").mkdir(parents=True)
        if model_dir:
            shutil.copy(Path(model_dir) / "en" / "recognizer.ghm", self.models / "en" / "recognizer.ghm")
        else:
            subprocess.run([sys.executable, str(HERE / "mkmodel.py"), str(self.models / "en" / "recognizer.ghm")]
                           + (["--ref"] if ref else []) + (["--scale", str(scale)] if scale else []), check=True)
        (self.models / "en" / "prompts.txt").write_text("The quick brown fox jumps over the lazy dog.\n")
        (self.models / "en" / "prompts").mkdir()
        (self.models / "en" / "prompts" / "words.txt").write_text("hello\nwater\n")
        self.data = self.dir / "data"
        self.conf = self.dir / "conf"
        self.sysfs = self.dir / "power"
        self.charging(True)
        self.env = dict(os.environ, GLASSINE_HANDWRITING_MODELS=str(self.models), XDG_DATA_HOME=str(self.data),
                        XDG_CONFIG_HOME=str(self.conf), HOME=str(self.dir / "home"),
                        GLASSINE_HANDWRITING_SYSFS=str(self.sysfs), GLASSINE_HANDWRITING_LOADAVG=str(self.dir / "load"))
        (self.dir / "load").write_text("0.10 0.20 0.30 1/100 1\n")
        self.env.pop("LC_ALL", None)
        self.env["LANG"] = "en_US.UTF-8"
        # a random model's readings, compared exactly: no look-alike lean (test-engine tests it)
        self.env["GLASSINE_HANDWRITING_LOOKALIKE"] = "off"
        self.env["GLASSINE_HANDWRITING_BASE"] = "off"          # no Autograph base unless a test gives one

    def words(self, words, lang="en"):
        """the person's learned words: the word predictor's store (shell docs/predictor.md)"""
        d = self.data / "glassine" / "predict"
        d.mkdir(parents=True, exist_ok=True)
        ws = sorted({w.lower() for w in words})
        (d / "words").write_text(f"glassine-words 1 {len(ws)}\n" + "".join(f"w {lang} {w} 1 0\n" for w in ws))

    def forget_words(self):
        (self.data / "glassine" / "predict" / "words").unlink()

    def chars(self, lines, order=4, lang="en", charset=None):
        """a character model (gclm, the trainer's charlm.py) counted from these lines"""
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "charlm", HERE.parent.parent / "train" / "src" / "glassine_train" / "charlm.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        cs = charset or ast_chars()
        data = m.encode(m.prune(m.count(lines, order), 1), cs, order)
        (self.models / lang / "chars.gclm").write_bytes(data)

    @property
    def store(self):
        return self.data / "glassine" / "handwriting"

    def charging(self, on):
        bat = self.sysfs / "battery"
        bat.mkdir(parents=True, exist_ok=True)
        (bat / "type").write_text("Battery\n")
        (bat / "status").write_text("Charging\n" if on else "Discharging\n")

    def conf_set(self, name, text):
        (self.conf / "glassine").mkdir(parents=True, exist_ok=True)
        (self.conf / "glassine" / name).write_text(text)

    def run(self, *args, check=True, inp=None):
        p = subprocess.run([str(BIN), *args], env=self.env, capture_output=True, text=True, input=inp, timeout=300)
        if check and p.returncode:
            raise AssertionError(f"{args}: {p.returncode} {p.stderr}")
        return p

    def start(self, *args):
        return Client(self, *args)

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class Client:
    def __init__(self, env, *args):
        self.p = subprocess.Popen([str(BIN), *args], env=env.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, bufsize=1)
        self.n = 0

    def send(self, *lines):
        self.p.stdin.write("".join(line + "\n" for line in lines))
        self.p.stdin.flush()

    def get(self):
        line = self.p.stdout.readline()
        assert line.endswith("\n"), f"no reply ({self.p.poll()}): {self.p.stderr.read() if self.p.poll() is not None else ''}"
        return line[:-1].split("\t")

    def ask(self, verb, *fields):
        self.n += 1
        rid = f"r{self.n}"
        self.send("\t".join([verb, rid, *fields]))
        r = self.get()
        assert r[1] == rid, (r, rid)
        return r

    def close(self):
        self.p.stdin.close()
        rc = self.p.wait(timeout=30)
        err = self.p.stderr.read()
        self.p.stdout.close()
        self.p.stderr.close()
        return rc, err

    def write_sample(self, s, session="s", field="normal", units="em", before=""):
        assert self.ask("begin", session, s["lang"], field, units, esc(before))[2] == "ok"
        ids = []
        for q in s["strokes"]:
            r = self.ask("stroke", session, pts(q))
            assert r[2] == "ok", r
            ids.append(int(r[3]))
        return ids


def parse_text(r):
    """read/recognize reply -> [(text, score, [segments per char])]"""
    assert r[2] == "text", r
    n = int(r[3])
    out = []
    for i in range(n):
        text, score, align = r[4 + 3 * i: 7 + 3 * i]
        out.append((text, float(score), align.split(";") if text else []))
    assert len(r) == 4 + 3 * n, r
    return out


def seg_strokes(seg):
    return {int(x.split(":")[0]) for x in seg.split(",") if x}


class Contract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.env = Env(REAL)

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def setUp(self):
        self.c = self.env.start("-i", "0")

    def tearDown(self):
        rc, err = self.c.close()
        self.assertEqual(rc, 0, err)

    def test_hello_and_errors(self):
        self.assertEqual(self.c.ask("hello", "1", "org.example.notes"), ["hello", "r1", "1"])
        self.assertEqual(self.c.ask("hello", "9"), ["hello", "r2", "1"])
        self.c.send("nonsense\tx1")
        self.assertEqual(self.c.get(), ["error", "x1", "unknown-verb"])
        self.c.send("read\tbad id!\ts")
        self.assertEqual(self.c.get(), ["error", "-", "bad-id"])
        self.assertEqual(self.c.ask("read", "nosuch")[2:], ["unknown-session"])
        self.assertEqual(self.c.ask("begin", "s", "en", "normal", "em", "a\\qb")[2:], ["bad-escape"])
        self.assertEqual(self.c.ask("begin", "s", "en", "normal", "furlongs", "")[2:], ["bad-units"])
        self.assertEqual(self.c.ask("begin", "s", "EN!", "normal", "em", "")[2:], ["bad-lang"])
        self.assertEqual(self.c.ask("begin", "s", "en", "Normal", "em", "")[2:], ["bad-field"])
        self.assertEqual(self.c.ask("begin", "s", "en", "normal", "device:10:200", "")[2:], ["ok"])
        self.assertEqual(self.c.ask("stroke", "s", "1,2")[2:], ["bad-points"])
        self.assertEqual(self.c.ask("stroke", "s", "1,2,3 4,5,6,0.5")[2:], ["bad-points"])
        self.assertEqual(self.c.ask("read", "s")[2:], ["empty"])
        self.assertEqual(self.c.ask("begin", "t", "xx", "normal", "em", "")[2:], ["ok"])
        self.assertEqual(self.c.ask("stroke", "t", "0,0,0 1,1,10")[2:], ["ok", "0"])
        self.assertEqual(self.c.ask("read", "t")[2:], ["no-model"])
        self.c.send("x" * (5 << 20))
        self.assertEqual(self.c.get(), ["error", "-", "too-long"])
        self.assertEqual(self.c.ask("end", "s")[2:], ["ok"])
        # more lines at once than one batch: every one is answered, in order
        # (written from a thread: the replies fill the pipe before the lines are all in)
        w = threading.Thread(target=self.c.send, args=[f"clear\t{i}\tz" for i in range(6000)])
        w.start()
        got = [self.c.get() for _ in range(6000)]
        w.join()
        self.assertEqual(got[0], ["error", "0", "unknown-session"])
        self.assertEqual([g[1] for g in got], [str(i) for i in range(6000)])

    def test_read_and_streaming(self):
        """the reading after the last stroke equals a one-shot recognize of the same strokes"""
        for s in (INK[13], INK[-2]):   # training fonts: the trained model reads them right
            ids = self.c.write_sample(s)
            self.assertEqual(ids, list(range(len(s["strokes"]))))
            r = parse_text(self.c.ask("read", "s", "3"))
            self.assertTrue(1 <= len(r) <= 3)
            self.assertEqual([x[1] for x in r], sorted([x[1] for x in r], reverse=True))
            for text, _, align in r:
                self.assertEqual(len(align), len(text))
                for ch, seg in zip(text, align):
                    self.assertTrue(ch == " " or seg_strokes(seg) <= set(ids), (text, seg))
                    if ch == " ":
                        self.assertEqual(seg, "")
            one = self.c.ask("recognize", "en", "normal", "em", "3", "", ";".join(pts(q) for q in s["strokes"]))
            self.assertEqual(one[0], "recognize")
            self.assertEqual(parse_text(one), r)
            if REAL:   # any trained model, not one model's exact output: at most 1 error in 10
                self.assertLessEqual(edits(r[0][0], s["text"]), max(1, len(s["text"]) // 10), r[0][0])
            self.c.ask("end", "s")

    def test_stream_reads_while_writing(self):
        s = INK[-2]
        self.c.ask("begin", "s", "en", "normal", "em", "")
        for q in s["strokes"]:
            self.c.ask("stroke", "s", pts(q))
            r = self.c.ask("read", "s", "1")
            self.assertIn(r[2], ("text", "gesture"))
        self.assertEqual(r[2], "text")
        # several reads read together: only the newest is answered
        self.c.send("read\ta1\ts", "read\ta2\ts", "stroke\ta3\ts\t0,0,0 0.01,0.3,40", "read\ta4\ts", "read\ta5\ts")
        got = [self.c.get() for _ in range(5)]
        self.assertEqual([g[:2] for g in got[:2]], [["drop", "a1"], ["drop", "a2"]])
        self.assertEqual(got[2][:3], ["stroke", "a3", "ok"])
        self.assertEqual(got[3][:2], ["drop", "a4"])
        self.assertEqual(got[4][:3], ["read", "a5", "text"])

    def test_remove_and_clear(self):
        ids = self.c.write_sample(INK[0])
        self.assertEqual(self.c.ask("remove", "s", f"{ids[0]},999")[2:], ["ok", "1"])
        r = parse_text(self.c.ask("read", "s"))
        for _, _, align in r:
            for seg in align:
                self.assertNotIn(ids[0], seg_strokes(seg))
        self.assertEqual(self.c.ask("stroke", "s", "0,0,0 0,0.4,50")[3], str(len(ids)))   # numbers never reused
        self.assertEqual(self.c.ask("clear", "s")[2:], ["ok"])
        self.assertEqual(self.c.ask("read", "s")[2:], ["empty"])

    def test_prompted_alignment(self):
        """one group of strokes per prompted character, for a pangram written in one go"""
        s = next(x for x in INK if x["text"].startswith("The quick"))
        ids = self.c.write_sample(s)
        r = self.c.ask("align", "s", esc(s["text"]))
        self.assertEqual(r[0], "align")
        n = int(r[3])
        self.assertEqual(n, len(s["text"]))
        self.assertEqual(len(r), 4 + 2 * n)
        groups = []
        for k, ch in enumerate(s["text"]):
            fit, seg = r[4 + 2 * k], r[5 + 2 * k]
            if ch == " ":
                self.assertEqual((fit, seg), ("-", ""))
                continue
            self.assertTrue(0 <= float(fit) <= 1)
            self.assertTrue(seg, f"no strokes for {ch!r}")
            self.assertTrue(seg_strokes(seg) <= set(ids))
            groups.append(seg_strokes(seg))
        self.assertTrue(set().union(*groups) == set(ids), "every stroke belongs to a character")
        if REAL:
            exact = [set(sp) for sp, ch in zip(s["spans"], s["text"]) if ch != " "]
            agree = sum(bool(a & b) for a, b in zip(groups, exact)) / len(exact)
            self.assertGreater(agree, 0.9)
        self.assertEqual(self.c.ask("align", "s", "x" * 400)[2:], ["short"])
        self.assertEqual(self.c.ask("align", "s", "")[2:], ["bad-prompt"])

    def strike(self, s, ids, y=None):
        xs = [p[0] for q in s["strokes"] for p in q]
        ys = [p[1] for q in s["strokes"] for p in q]
        y = y if y is not None else (min(ys) + max(ys)) / 2
        t = max(p[2] for q in s["strokes"] for p in q) + 0.5
        n = 30
        line = [[min(xs) - 0.1 + (max(xs) - min(xs) + 0.2) * i / n, y + 0.01 * math.sin(i), t + 0.01 * i] for i in range(n + 1)]
        return line

    def test_gestures(self):
        s = INK[1]   # hello
        ids = self.c.write_sample(s)
        ys = [p[1] for q in s["strokes"] for p in q]
        r = self.c.ask("stroke", "s", pts(self.strike(s, ids, y=-0.2)))
        g = self.c.ask("read", "s")
        self.assertEqual(g[2:4], ["gesture", "strike"], g)
        self.assertEqual(g[4], r[3])
        covered = {int(x) for x in g[6].split(",")}
        self.assertGreaterEqual(len(covered & set(ids)), len(ids) - 1)
        self.assertRegex(g[7], r"^\d+-\d+$")
        # the gesture stroke is gone from the session: the next reading is text
        self.assertEqual(self.c.ask("read", "s")[2], "text")
        # scratch-out over the first half
        xs = [p[0] for q in s["strokes"] for p in q]
        x0, x1 = min(xs), (min(xs) + max(xs)) / 2
        zig = [[x0 + (x1 - x0) * (i % 2), min(ys) + (max(ys) - min(ys)) * i / 12, 9 + 0.02 * i] for i in range(13)]
        self.c.ask("stroke", "s", pts(zig))
        g = self.c.ask("read", "s")
        self.assertEqual(g[2:4], ["gesture", "scratch"], g)
        self.assertTrue(g[6] != "-")
        # caret between letters, below the line
        mid = (min(xs) + max(xs)) / 2
        caret = [[mid - 0.15 + 0.15 * i / 10, 0.25 - 0.3 * i / 10, 12 + 0.01 * i] for i in range(11)] + \
                [[mid + 0.15 * i / 10, -0.05 + 0.3 * i / 10, 12.1 + 0.01 * i] for i in range(1, 11)]
        self.c.ask("stroke", "s", pts(caret))
        g = self.c.ask("read", "s")
        self.assertEqual(g[2:4], ["gesture", "caret"], g)
        self.assertRegex(g[7], r"^@\d+$")
        # a lone strike with nothing else: the pen's units decide it is long enough
        self.c.ask("begin", "u", "en", "normal", "device:10", "")
        self.c.ask("stroke", "u", " ".join(f"{100 + 4 * i},{200 + (i % 2)},{5 * i}" for i in range(40)))
        self.assertEqual(self.c.ask("read", "u")[2:4], ["gesture", "strike"])
        self.c.ask("stroke", "u", " ".join(f"{100 + 0.5 * i},{200},{5 * i}" for i in range(20)))   # 1 mm: a dash
        self.assertEqual(self.c.ask("read", "u")[2], "text")
        # writing (contract 1.11): the same strike read as writing, kept in the session
        self.c.ask("begin", "w", "en", "normal", "device:10", "")
        self.c.ask("stroke", "w", " ".join(f"{100 + 4 * i},{200 + (i % 2)},{5 * i}" for i in range(40)))
        r = self.c.ask("read", "w", "3", "detail", "writing")
        self.assertEqual(r[2], "text", r)
        self.assertEqual(self.c.ask("read", "w", "1", "writing")[2], "text")
        self.assertEqual(self.c.ask("read", "w")[2:4], ["gesture", "strike"])   # it stayed
        self.assertEqual(self.c.ask("read", "w", "1", "writing", "detail")[2:], ["bad-line"])

    def test_no_gesture_in_writing(self):
        """no stroke of the recorded writing reads as a gesture while it is written"""
        for n, s in enumerate(INK):
            self.c.ask("begin", f"w{n}", "en", "normal", "em", "")
            for q in s["strokes"]:
                self.c.ask("stroke", f"w{n}", pts(q))
                r = self.c.ask("read", f"w{n}", "1")
                self.assertNotEqual(r[2], "gesture", (s["text"], r))
            self.c.ask("end", f"w{n}")


PURPOSES = {
    "password": "private", "pin": "private",
    "normal,sensitive_data": "private", "alpha,hidden_text": "private", "name,completion,sensitive_data": "private",
    "terminal": "nolearn", "digits": "nolearn", "number": "nolearn", "phone": "nolearn", "date": "nolearn",
    "time": "nolearn", "datetime": "nolearn", "email": "nolearn", "url": "nolearn", "somethingnew": "nolearn",
    "normal,someunknownhint": "nolearn",
    "normal": "learn", "alpha": "learn", "name": "learn", "normal,auto_capitalization,spellcheck": "learn", "-": "learn",
}


class Lines(unittest.TestCase):
    """Ink over several lines is read line by line (spec 001 FR-002a): two lines stacked read as the
    two lines read alone, joined by a space, and each stroke of a character is one of its line's."""

    @classmethod
    def setUpClass(cls):
        cls.envs = {"v1": Env(REAL), "ref": Env(None, ref=True)}

    @classmethod
    def tearDownClass(cls):
        for e in cls.envs.values():
            e.close()

    @staticmethod
    def box(strokes):
        xs = [p[0] for q in strokes for p in q]
        ys = [p[1] for q in strokes for p in q]
        return min(xs), min(ys), max(xs), max(ys)

    @staticmethod
    def moved(strokes, dx, dy, dt):
        return [[[p[0] + dx, p[1] + dy, p[2] + dt] + list(p[3:]) for p in q] for q in strokes]

    def stacked(self, texts):
        """the made-up samples with these texts, one under the other, each back at the left margin"""
        lines, top, t0, left = [], 0.0, 0.0, None
        for text in texts:
            smp = next(i for i in INK if i["text"] == text)
            x0, y0, x1, y1 = self.box(smp["strokes"])
            left = x0 if left is None else left
            ts = [p[2] for q in smp["strokes"] for p in q]
            lines.append(self.moved(smp["strokes"], left - x0, top - y0, t0 - min(ts)))
            top += (y1 - y0) * 2.2
            t0 += max(ts) - min(ts) + 1.0
        return lines

    def read(self, env, strokes, mode="read"):
        c = env.start("-i", "0")
        try:
            c.write_sample({"lang": "en", "strokes": strokes})
            return parse_text(c.ask("read", "s", "1"))
        finally:
            rc, err = c.close()
            self.assertEqual(rc, 0, err)

    def parts_in_order(self, reading, first, second):
        """every character with a stroke of `second` comes after every one with a stroke of `first`"""
        text, _, align = reading
        last_first = max([i for i, seg in enumerate(align) if seg_strokes(seg) & first] or [-1])
        first_second = min([i for i, seg in enumerate(align) if seg_strokes(seg) & second] or [len(text)])
        return last_first < first_second

    def test_two_lines_read_as_each_alone_joined_by_a_space(self):
        """the models here are random: their nonsense reading of the two lines together may differ from
        the two alone by a character or two where the break meets the model's own spaces (the exact
        join is checked in test-engine: each line's frames are the line alone's)"""
        for name, env in self.envs.items():
            for texts in (["quick", "jumps"], ["hello", "quick", "jumps"]):
                lines = self.stacked(texts)
                alone = [self.read(env, ln)[0][0] for ln in lines]
                both = self.read(env, [q for ln in lines for q in ln])[0]
                joined = " ".join(alone)
                self.assertLessEqual(edits(both[0], joined), max(3, len(joined) // 4), (name, texts, both[0], joined))
                self.assertGreaterEqual(both[0].count(" "), len(lines) - 1)
                # the parts of the reading are the lines, in the order they are written
                ids = [set(range(sum(len(l) for l in lines[:i]), sum(len(l) for l in lines[:i + 1]))) for i in range(len(lines))]
                for i in range(len(lines) - 1):
                    self.assertTrue(self.parts_in_order(both, set().union(*ids[:i + 1]), ids[i + 1]), (name, texts, both))

    def test_one_line_is_read_as_before(self):
        """one line: the same reading as a one-shot recognize of it"""
        env = self.envs["ref"]
        line = self.stacked(["quick"])[0]
        c = env.start("-i", "0")
        try:
            c.write_sample({"lang": "en", "strokes": line})
            r = parse_text(c.ask("read", "s", "3"))
            one = c.ask("recognize", "en", "normal", "em", "3", "", ";".join(pts(q) for q in line))
            self.assertEqual(parse_text(one), r)
        finally:
            c.close()

    def test_a_late_dot_joins_its_line(self):
        """a dot written after the second line, up on the first, is read with the first"""
        env = self.envs["ref"]
        l1, l2 = self.stacked(["quick", "jumps"])
        x0, y0, x1, y1 = self.box(l1)
        t_end = max(p[2] for q in l2 for p in q) + 1.0
        dot = [[[x0 + 0.3 * (x1 - x0) + 0.001 * i, y0 - 0.02, t_end + 0.01 * i] for i in range(4)]]
        n1, n2 = len(l1), len(l1) + len(l2)
        late = self.read(env, l1 + l2 + dot)[0]
        self.assertTrue(self.parts_in_order(late, set(range(n1)) | {n2}, set(range(n1, n2))), late)


class Samples(unittest.TestCase):
    def setUp(self):
        self.env = Env()

    def tearDown(self):
        self.env.close()

    def confirm(self, c, s, field="normal", source="picked", text=None, session="s"):
        c.write_sample(s, session=session, field=field)
        return c.ask("confirm", session, source, esc(text if text is not None else s["text"]))

    def test_fields(self):
        """per purpose and hint: private fields hold nothing, others learn as the table says"""
        for field, rule in PURPOSES.items():
            c = self.env.start("-i", "0")
            c.ask("hello", "1", "org.example.app")
            if rule == "private":
                self.assertEqual(c.ask("begin", "s", "en", field, "em", "secret")[2:], ["private"], field)
                self.assertEqual(c.ask("stroke", "s", "0,0,0 1,1,10")[2:], ["unknown-session"])
                self.assertEqual(c.ask("read", "s")[2:], ["unknown-session"])
                self.assertEqual(c.ask("confirm", "s", "picked", "x")[2:], ["unknown-session"])
                r = c.ask("recognize", "en", field, "em", "3", "", pts(INK[0]["strokes"][0]))
                self.assertEqual(r[2:], ["private"], field)
            else:
                r = self.confirm(c, INK[0], field=field)
                self.assertEqual(r[2], "ok" if rule == "learn" else "skip", (field, r))
                if rule != "learn":
                    self.assertEqual(r[3], "field")
            c.close()
            if rule != "learn":
                self.assertFalse(self.env.store.exists(), f"{field}: store created")
            else:
                shutil.rmtree(self.env.store)
        # email and web fields learn only when the keyboard's setting says so
        self.env.conf_set("predict.conf", "addresses = learn\n")
        c = self.env.start("-i", "0")
        self.assertEqual(self.confirm(c, INK[0], field="email")[2], "ok")
        c.close()

    def test_words(self):
        """learned words rank the readings in prose fields only (FR-015): with the ink's other
        readings made learned words, a prose field reads differently from `read … raw`; every
        other field, and the setting off, reads as raw; with none learned, a plain read is
        `read … chars`"""
        c = self.env.start("-i", "0")
        raws = []
        for s in INK[:6]:
            c.write_sample(s)
            raws.append([t for t, _, _ in parse_text(c.ask("read", "s", "8", "raw"))])
            c.ask("end", "s")
        c.close()
        # no word is learned: a plain read is the read without words (and without a character model: raw)
        c = self.env.start("-i", "0")
        for s, r in zip(INK[:6], raws):
            c.write_sample(s, before="I saw the")
            self.assertEqual([t for t, _, _ in parse_text(c.ask("read", "s", "8"))], r)
            c.ask("end", "s")
        c.close()
        # every all-letter reading but the ink's best is a learned word
        self.env.words([t for r in raws for t in r[1:] if t.isalpha()] + ["the"])
        nonprose = ["digits", "number", "phone", "url", "email", "terminal", "date", "alpha", "name",
                    "normal,someunknownhint"]

        def reads(field):
            c = self.env.start("-i", "0")
            out = []
            for s in INK[:6]:
                c.write_sample(s, field=field, before="I saw the")
                out.append([t for t, _, _ in parse_text(c.ask("read", "s", "8"))])
                self.assertEqual(c.ask("read", "s", "8", "bogus")[2], "bad-line")
                c.ask("end", "s")
            c.close()
            return out

        prose = reads("normal")
        self.assertNotEqual(prose, raws, "words change a prose reading")
        for a, b in zip(prose, raws):
            self.assertIn(b[0], a[:2], "the ink's best reading stays among the first two")
        self.assertEqual(reads("-"), prose, "outside a text field: prose")
        for field in nonprose:
            self.assertEqual(reads(field), raws, field)
        self.env.conf_set("handwriting.conf", "words = off\n")
        self.assertEqual(reads("normal"), raws, "words = off")

    def test_chars(self):
        """the character model weighs the readings in prose, name and letter fields only
        (FR-019): with a model that likes the ink's other readings, those fields read
        differently from `read … raw`; `read … chars` reads with it and without words;
        every other field, a missing model and the setting off read as raw"""
        c = self.env.start("-i", "0")
        raws = []
        for s in INK[:6]:
            c.write_sample(s)
            raws.append([t for t, _, _ in parse_text(c.ask("read", "s", "8", "raw"))])
            c.ask("end", "s")
        c.close()
        self.env.env["GLASSINE_HANDWRITING_CHARS"] = "weight=3,floor=-40,margin=0"

        def reads(field, *how):
            c = self.env.start("-i", "0")
            out = []
            for s in INK[:6]:
                c.write_sample(s, field=field)
                out.append([t for t, _, _ in parse_text(c.ask("read", "s", "8", *how))])
                self.assertEqual(c.ask("read", "s", "8", "raw", "chars")[2], "bad-line")
                self.assertEqual(c.ask("read", "s", "8", "chars", "raw")[2], "bad-line")
                self.assertEqual(c.ask("read", "s", "8", "detail", "chars")[2], "bad-line")
                c.ask("end", "s")
            c.close()
            return out

        self.assertEqual(reads("normal"), raws, "no character model: as raw")
        self.assertEqual(reads("normal", "chars"), raws, "no character model: chars as raw")
        # the ink's other readings, many times: the model likes them
        self.env.chars([t for r in raws for t in r[1:] if t] * 20)
        prose = reads("normal")
        self.assertNotEqual(prose, raws, "the character model changes a prose reading")
        self.assertEqual(reads("normal", "raw"), raws, "read … raw: the ink alone")
        self.assertEqual(reads("normal", "chars"), prose, "no words: chars reads as the field does")
        for field in ("-", "alpha", "name", "normal,lowercase"):
            self.assertEqual(reads(field), prose, field)
        for field in ("digits", "number", "phone", "url", "email", "terminal", "date", "time",
                      "normal,someunknownhint", "someunknownpurpose"):
            self.assertEqual(reads(field), raws, field)
            self.assertEqual(reads(field, "chars"), raws, field + " chars")
        self.env.conf_set("handwriting.conf", "chars = off\n")
        self.assertEqual(reads("normal"), raws, "chars = off")
        self.env.conf_set("handwriting.conf", "")
        (self.env.models / "en" / "chars.gclm").write_bytes(b"GHCM not a model")
        self.assertEqual(reads("normal"), raws, "a broken model: as raw")

    def test_chars_best_always_offered(self):
        """the character model's search's best reading is among the candidates also when the
        ink reads it far less well than its best (beyond the near gate), never first, within
        COUNT"""
        c = self.env.start("-i", "0")
        raws = []
        for s in INK[:6]:
            c.write_sample(s)
            raws.append([t for t, _, _ in parse_text(c.ask("read", "s", "8", "raw"))])
            c.ask("end", "s")
        c.close()
        self.env.chars([t for r in raws for t in r[1:] if t] * 20)
        self.env.env["GLASSINE_HANDWRITING_CHARS"] = "weight=3,floor=-40,margin=0"
        self.env.env["GLASSINE_HANDWRITING_WORDS"] = "near=-1e9"     # every reading but the ink's own is cut
        c = self.env.start("-i", "0")
        seen = 0
        for s, raw in zip(INK[:6], raws):
            c.write_sample(s)
            r = c.ask("read", "s", "3", "detail")
            n = int(r[3])
            cands = [(r[4 + 5 * i], r[7 + 5 * i]) for i in range(n)]
            self.assertLessEqual(n, 3)
            self.assertIn(cands[0][1], ("ink", "beam"), "a reading of the ink first")
            chars = [i for i, (t, f) in enumerate(cands) if f == "chars"]
            self.assertLessEqual(len(chars), 1)
            if chars:
                self.assertGreater(chars[0], 0)
                seen += 1
            one = c.ask("read", "s", "1", "detail")
            self.assertEqual((one[3], one[4]), ("1", cands[0][0]), "COUNT 1: the first alone")
            c.ask("end", "s")
        c.close()
        self.assertGreater(seen, 0, "the character model's best offered beyond the gate")

    def test_pick_from_chars_must_fit(self):
        """a pick the character model put first (FROM chars) makes a sample only when its
        strokes fit it; `detail` says where it came from"""
        c = self.env.start("-i", "0")
        raws = []
        for s in INK[:6]:
            c.write_sample(s)
            raws.append([t for t, _, _ in parse_text(c.ask("read", "s", "8", "raw"))])
            c.ask("end", "s")
        c.close()
        self.env.chars([t for r in raws for t in r[1:] if t] * 20)
        self.env.env["GLASSINE_HANDWRITING_CHARS"] = "weight=3,floor=-40,margin=0"
        self.env.env["GLASSINE_HANDWRITING_FIT_OK"] = "2"   # no fit passes
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.app")
        seen = 0
        for s, raw in zip(INK[:6], raws):
            c.write_sample(s)
            r = c.ask("read", "s", "8", "detail")
            n = int(r[3])
            cands = [(r[4 + 5 * i], r[7 + 5 * i], r[8 + 5 * i]) for i in range(n)]
            for text, frm, ok in cands:
                if frm == "chars":
                    self.assertNotEqual(text, raw[0], "the ink's best is not the character model's")
                    self.assertEqual(ok, "check")
                    self.assertEqual(c.ask("confirm", "s", "picked", esc(text))[2:4], ["skip", "fit"])
                    seen += 1
                    break
            c.ask("end", "s")
        self.assertGreater(seen, 0, "the character model put a reading among the candidates")
        self.assertFalse(self.env.store.exists())
        c.close()

    def test_pick_recorded(self):
        """a picked candidate of the last reading records its place and origin (sample `pick`)"""
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.app")
        c.write_sample(INK[1])
        cands = [t for t, _, _ in parse_text(c.ask("read", "s", "3"))]
        r = c.ask("confirm", "s", "picked", esc(cands[-1]))
        self.assertEqual(r[2], "ok", r)
        smp = json.loads(unesc(c.ask("sample", r[3])[2]))
        self.assertEqual(smp["pick"], {"rank": len(cands), "from": "beam" if len(cands) > 1 else "ink"})
        # a text that wasn't a candidate: no pick
        c.write_sample(INK[1])
        r = c.ask("confirm", "s", "corrected", esc("not a candidate"))
        smp = json.loads(unesc(c.ask("sample", r[3])[2]))
        self.assertNotIn("pick", smp)
        c.close()

    def test_sixteen_readings(self):
        """COUNT goes to 16 (read, recognize); the first readings and their scores don't depend
        on it; a list never holds a reading twice; 17 is bad-count"""
        c = self.env.start("-i", "0")
        longer = 0
        for s in INK[:8]:
            c.write_sample(s)
            got = {}
            for n in (1, 3, 8, 10, 16):
                got[n] = [(t, sc) for t, sc, _ in parse_text(c.ask("read", "s", str(n)))]
                self.assertLessEqual(len(got[n]), n)
            self.assertEqual(got[1], got[16][:1], "the first reading doesn't depend on COUNT")
            for n in (3, 8, 10):
                long = dict(got[16])
                # a shorter list is the longer one's start, but for the character model's search's best
                # reading taking the last place; a text has the same SCORE in every list
                self.assertGreaterEqual(len({t for t, _ in got[n]} & set(long)), len(got[n]) - 1)
                for t, sc in got[n]:
                    if t in long:
                        self.assertEqual(sc, long[t], f"the score of {t!r} at {n} and 16")
            texts = [t for t, _ in got[16]]
            self.assertEqual(len(texts), len(set(texts)), "no reading twice")
            longer += len(got[16]) > 8
            self.assertEqual(c.ask("read", "s", "17")[2], "bad-count")
            self.assertEqual(c.ask("read", "s", "0")[2], "bad-count")
            c.ask("end", "s")
        self.assertGreater(longer, 0, "some ink has more than eight readings")
        c.close()

    def test_old_pick_origins_load(self):
        """a stored pick whose origin was a word list's (`words`, `guided`) still loads, imports
        and is read back as it was written; no reading has those origins"""
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        self.assertEqual(self.confirm(c, INK[0])[2], "ok")
        c.write_sample(INK[0])
        r = c.ask("read", "s", "8", "detail")
        self.assertTrue(all(r[7 + 5 * i] in ("ink", "beam", "chars") for i in range(int(r[3]))), r)
        c.ask("end", "s")
        c.close()
        exp = self.env.dir / "export.jsonl"
        self.env.run("samples", "export", str(exp))
        head, line = exp.read_text().splitlines()[:2]
        for origin in ("words", "guided"):
            o = json.loads(line)
            o["sample"]["source"] = "confirmed"
            o["sample"]["pick"] = {"rank": 2, "from": origin}
            f = self.env.dir / f"{origin}-pick.jsonl"
            f.write_text(head + "\n" + json.dumps(o, separators=(",", ":")) + "\n")
            other = Env()
            try:
                self.assertEqual(other.run("samples", "import", str(f)).stdout, "1\n")
                sid = other.run("samples", "list").stdout.split("\t")[0]
                c = other.start("-i", "0")
                c.ask("hello", "1", "org.example.keyboard")
                smp = json.loads(unesc(c.ask("sample", sid)[2]))
                c.close()
                self.assertEqual(smp["pick"], {"rank": 2, "from": origin})
            finally:
                other.close()

    def test_no_sample_without_confirmation(self):
        c = self.env.start("-i", "0")
        c.write_sample(INK[2])
        c.ask("read", "s")
        c.ask("align", "s", INK[2]["text"])
        c.ask("recognize", "en", "normal", "em", "3", "", pts(INK[2]["strokes"][0]))
        c.ask("end", "s")
        c.close()
        self.assertFalse(self.env.store.exists())

    def test_learning_off(self):
        for name in ("handwriting.conf", "predict.conf"):
            self.env.conf_set(name, "learning = off\n")
            c = self.env.start("-i", "0")
            self.assertEqual(self.confirm(c, INK[0])[2:], ["skip", "learning"])
            c.close()
            self.assertFalse(self.env.store.exists())
            (self.env.conf / "glassine" / name).unlink()
        self.assertEqual(self.env.run("learning").stdout, "on\n")
        self.env.run("learning", "off")
        self.assertEqual(self.env.run("learning").stdout, "off\n")
        self.env.run("learning", "on")
        self.assertEqual(self.env.run("learning").stdout, "on\n")

    def test_store_and_reading_back(self):
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        r = self.confirm(c, INK[0])
        self.assertEqual(r[2], "ok")
        sid = r[3]
        r2 = self.confirm(c, INK[3], source="corrected", text="quack", session="t")
        self.assertEqual(self.confirm(c, INK[4], source="nonsense", session="u")[2:], ["bad-source"])
        st = self.env.store
        self.assertEqual(stat.S_IMODE(st.stat().st_mode), 0o700)
        for f in ("samples.jsonl", "samples.meta"):
            self.assertEqual(stat.S_IMODE((st / f).stat().st_mode), 0o600)
        lines = [json.loads(x) for x in (st / "samples.jsonl").read_text().splitlines()]
        self.assertEqual([x["text"] for x in lines], ["cat", "quack"])
        for x, src in zip(lines, ("confirmed", "corrected")):
            self.assertEqual((x["version"], x["lang"], x["source"], x["spans_source"]), (1, "en", src, "inferred"))
            self.assertEqual(len(x["spans"]), len(x["text"]))
            self.assertEqual(min(p[2] for q in x["strokes"] for p in q), 0)
            for key in ("client", "time", "confirmed", "device"):
                self.assertNotIn(key, x)
        # its own samples; others' only when granted
        r = c.ask("samples")
        self.assertEqual(r[2:], ["2", sid, r2[3]])
        self.assertEqual(json.loads(c.ask("sample", sid)[2].replace("\\t", "\t"))["text"], "cat")
        c.close()
        o = self.env.start("-i", "0")
        self.assertEqual(o.ask("samples")[2:], ["no-client"])
        o.ask("hello", "1", "org.example.fonts")
        self.assertEqual(o.ask("samples")[2:], ["0"])
        self.assertEqual(o.ask("sample", sid)[2:], ["denied"])
        self.assertEqual(o.ask("samples", "all")[2:], ["denied"])
        self.env.conf_set("handwriting.conf", "readers = org.example.fonts\n")
        self.assertEqual(o.ask("samples", "all")[2], "2")
        self.assertEqual(o.ask("sample", sid)[0], "sample")
        o.close()
        out = self.env.run("samples", "stats").stdout
        self.assertIn("samples\t2\n", out)
        self.assertIn("client\torg.example.keyboard\t2\n", out)

    def test_numbers_are_read_exactly(self):
        """the points of an imported sample are the doubles their text means (correctly rounded, as float())"""
        rnd = random.Random(31)
        toks = ["0", "7", "-12", "1e3", "1.5E-3", "2.5e+2", "0.30000000000000004", "9007199254740993",
                "9007199254740993.0", "4503599627370496.5", "123456789012345678901234567890.5",
                "2.2250738585072011e-308", "4.9406564584124654e-324", "1e-41", "1e41", "3.14159265358979323846"]
        toks += [repr(rnd.uniform(-5000, 5000)) for _ in range(600)]
        toks += ["%.*g" % (rnd.randint(1, 19), rnd.random() * 10.0 ** rnd.randint(-30, 30)) for _ in range(600)]
        toks += ["0"] * (-len(toks) % 3)
        points = ",".join("[%s]" % ",".join(toks[i:i + 3]) for i in range(0, len(toks), 3))
        line = ('{"version":1,"text":"a","lang":"en","source":"prompted","spans_source":"exact",'
                '"units":{"xy":"em"},"strokes":[[%s]],"spans":[[0]]}' % points)
        f = self.env.dir / "numbers.jsonl"
        f.write_text('{"format":"glassine-handwriting-export","version":1}\n{"sample":%s}\n' % line)
        self.assertEqual(self.env.run("samples", "import", str(f)).stdout, "1\n")
        stored = json.loads((self.env.store / "samples.jsonl").read_text())
        got = [float(v) for pt in stored["strokes"][0] for v in pt]
        self.assertEqual(got, [float(t) for t in toks])

    def test_erase_export_import(self):
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        for i in range(3):
            self.assertEqual(self.confirm(c, INK[i], session=f"s{i}")[2], "ok")
        c.ask("hello", "2", "org.example.notes")
        self.assertEqual(self.confirm(c, INK[5], session="n")[2], "ok")
        c.close()
        ad = self.env.store / "adaptation" / "en"
        ad.mkdir(parents=True)
        (ad / "current").write_bytes(b"GHWA-test-current")
        before = self.env.run("samples", "list").stdout
        exp = self.env.dir / "export.jsonl"
        self.env.run("samples", "export", str(exp))
        self.assertEqual(stat.S_IMODE(exp.stat().st_mode), 0o600)
        # erase one client: the others stay, adaptations go
        self.assertEqual(self.env.run("samples", "erase", "-c", "org.example.notes").stdout, "1\n")
        self.assertEqual(len(self.env.run("samples", "list").stdout.splitlines()), 3)
        self.assertFalse(ad.exists())
        # erase everything
        self.assertEqual(self.env.run("samples", "erase").stdout, "3\n")
        self.assertEqual(self.env.run("samples", "list").stdout, "")
        self.assertFalse((self.env.store / "samples.jsonl").exists())
        # import: the same samples, clients and times, and the adaptation
        self.assertEqual(self.env.run("samples", "import", str(exp)).stdout, "4\n")
        self.assertEqual(self.env.run("samples", "list").stdout, before)
        self.assertEqual((ad / "current").read_bytes(), b"GHWA-test-current")
        self.assertEqual(self.env.run("samples", "import", str(exp)).stdout, "0\n")   # idempotent
        # onto another device (a fresh home)
        other = Env()
        try:
            other.run("samples", "import", str(exp))
            self.assertEqual(other.run("samples", "list").stdout, before)
        finally:
            other.close()
        bad = self.env.dir / "bad.jsonl"
        bad.write_text('{"format":"something-else","version":1}\n')
        self.assertNotEqual(self.env.run("samples", "import", str(bad), check=False).returncode, 0)

    def test_pick_from_chars_reads_back(self):
        """a sample picked from the character model's search (`pick` from `chars`) is a sample
        like any other: it imports and is read back (adaptation, size, letters use it)"""
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        self.assertEqual(self.confirm(c, INK[0])[2], "ok")
        c.close()
        exp = self.env.dir / "export.jsonl"
        self.env.run("samples", "export", str(exp))
        head, line = exp.read_text().splitlines()[:2]
        o = json.loads(line)
        o["sample"]["source"] = "confirmed"
        o["sample"]["pick"] = {"rank": 2, "from": "chars"}
        f = self.env.dir / "chars-pick.jsonl"
        f.write_text(head + "\n" + json.dumps(o, separators=(",", ":")) + "\n")
        other = Env()
        try:
            self.assertEqual(other.run("samples", "import", str(f)).stdout, "1\n")
            sid = other.run("samples", "list").stdout.split("\t")[0]
            c = other.start("-i", "0")
            c.ask("hello", "1", "org.example.keyboard")
            smp = json.loads(unesc(c.ask("sample", sid)[2]))
            c.close()
            self.assertEqual(smp["pick"], {"rank": 2, "from": "chars"})
        finally:
            other.close()

    def test_impossible_reading_candidate(self):
        """a candidate the reading scored minus infinity (written as -inf, not JSON, by older
        versions) is left out; the sample still imports"""
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        self.assertEqual(self.confirm(c, INK[0])[2], "ok")
        c.close()
        exp = self.env.dir / "export.jsonl"
        self.env.run("samples", "export", str(exp))
        head, line = exp.read_text().splitlines()[:2]
        o = json.loads(line)
        o["sample"]["reading"] = [{"text": "cat", "score": -1.5}, {"text": "__", "score": -7.0}]
        line = json.dumps(o, separators=(",", ":")).replace('"score":-7.0', '"score":-inf')
        self.assertIn("-inf", line)
        bad = self.env.dir / "inf.jsonl"
        bad.write_text(head + "\n" + line + "\n")
        other = Env()
        try:
            self.assertEqual(other.run("samples", "import", str(bad)).stdout, "1\n")
            again = other.dir / "again.jsonl"
            other.run("samples", "export", str(again))
            r = json.loads(again.read_text().splitlines()[1])["sample"]["reading"]
            self.assertEqual(r, [{"text": "cat", "score": -1.5}])
        finally:
            other.close()

    def test_marks_and_preferences(self):
        """spec 003: a session's marking goes into the samples it keeps; a preference goes with
        its samples: listed, removed with either, exported and imported with both, donated
        only with both, naming the samples by their ids in that file"""
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        pair = "0123456789abcdef"
        c.write_sample(INK[0], session="q")
        self.assertEqual(c.ask("mark", "q", "sloppy", "-")[2:], ["bad-mark"])
        self.assertEqual(c.ask("mark", "q", "quick", "x" * 16)[2:], ["bad-mark"])
        self.assertEqual(c.ask("mark", "q", "quick", pair)[2:], ["ok"])
        q = c.ask("confirm", "q", "picked", esc(INK[0]["text"]))[3]
        c.write_sample(INK[1], session="k")
        c.ask("mark", "k", "careful", pair)
        k = c.ask("confirm", "k", "picked", esc(INK[1]["text"]))[3]
        plain = self.confirm(c, INK[2], session="p")[3]
        line = lambda sid: json.loads(unesc(c.ask("sample", sid)[2]))
        self.assertEqual((line(q)["written"], line(q)["pair"]), ("quick", pair))
        self.assertEqual((line(k)["written"], line(k)["pair"]), ("careful", pair))
        self.assertFalse({"written", "pair"} & set(line(plain)))
        self.assertEqual(c.ask("marked")[2:], ["2", q, "quick", pair, k, "careful", pair])
        # preferences: of the client's own samples, a character by its place in the text
        self.assertEqual(c.ask("prefer", k, q)[2:], ["ok"])
        self.assertEqual(c.ask("prefer", k, plain, "0", "1")[2:], ["ok"])
        self.assertEqual(c.ask("prefer", k, plain, "99", "0")[2:], ["bad-char"])
        self.assertEqual(c.ask("prefer", k, k)[2:], ["bad-char"])
        self.assertEqual(c.ask("prefer", k, "f" * 16)[2:], ["unknown-sample"])
        self.assertEqual(c.ask("preferences")[2:], ["2", k, q, "-", "-", k, plain, "0", "1"])
        o = self.env.start("-i", "0")
        o.ask("hello", "1", "org.example.other")
        self.assertEqual(o.ask("prefer", q, k)[2:], ["denied"])
        self.assertEqual(o.ask("preferences")[2:], ["0"])
        self.assertEqual(o.ask("marked")[2:], ["0"])
        o.close()
        c.close()
        # the index made again from the file keeps the marking
        (self.env.store / "samples.index").unlink()
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        self.assertEqual(c.ask("marked")[2:], ["2", q, "quick", pair, k, "careful", pair])
        c.close()
        # a donation holds a preference only with both of its samples
        self.env.run("donation", "start", "CC0-1.0")
        self.env.run("donation", "add", k)
        self.env.run("donation", "add", q)
        out = self.env.dir / "donation.jsonl"
        self.env.run("donation", "write", str(out))
        lines = out.read_text().splitlines()
        rows = [json.loads(x) for x in lines]
        smp = [x for x in rows if "preference" not in x]
        prefs = [x["preference"] for x in rows if "preference" in x]
        self.assertEqual({(x["written"], x["pair"]) for x in smp}, {("quick", pair), ("careful", pair)})
        ids = {fnv(x.encode()): json.loads(x) for x in lines if '"preference"' not in x}
        self.assertEqual(len(prefs), 1)
        self.assertEqual((ids[prefs[0]["chosen"]]["written"], ids[prefs[0]["other"]]["written"]), ("careful", "quick"))
        self.assertNotIn("chosen_char", prefs[0])
        # export and import carry them with their samples
        exp = self.env.dir / "export.jsonl"
        self.env.run("samples", "export", str(exp))
        other = Env()
        try:
            other.run("samples", "import", str(exp))
            oc = other.start("-i", "0")
            oc.ask("hello", "1", "org.example.samples")
            self.assertEqual(oc.ask("preferences")[2:], ["2", k, q, "-", "-", k, plain, "0", "1"])
            self.assertEqual(oc.ask("marked")[2:], ["2", q, "quick", pair, k, "careful", pair])
            oc.close()
        finally:
            other.close()
        # deleting a sample takes its preferences; its pair partner stays
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        self.assertEqual(c.ask("forget", q)[2:], ["ok", "samples,donation"])
        self.assertEqual(c.ask("preferences")[2:], ["1", k, plain, "0", "1"])
        self.assertEqual(c.ask("marked")[2:], ["1", k, "careful", pair])
        c.close()
        self.env.run("samples", "erase", "-c", "org.example.samples")
        self.assertFalse((self.env.store / "preferences").read_text().strip() if (self.env.store / "preferences").exists() else "")

    def test_store_survives_a_lost_append(self):
        """a crash can leave zero bytes where an append never reached the disk, or a line cut
        short: every other sample stays readable, and the next one starts on its own line"""
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        ids = [self.confirm(c, INK[0], session="a")[3]]
        st = self.env.store
        with open(st / "samples.jsonl", "ab") as f:
            f.write(b"\0" * 3688)                 # an append lost in a crash
        ids.append(self.confirm(c, INK[1], session="b")[3])
        with open(st / "samples.jsonl", "ab") as f:
            f.write(b'{"version":1,"text":"cut sh')  # a line cut short
        ids.append(self.confirm(c, INK[2], session="c")[3])
        self.assertEqual(c.ask("samples")[2:], ["3", *ids])
        c.close()
        self.assertIn("samples\t3\n", self.env.run("samples", "stats").stdout)
        self.assertEqual([x.split("\t")[0] for x in self.env.run("samples", "list").stdout.splitlines()], ids)
        # a delete leaves the damage as it is (no sample in it); a running recognizer sees it
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        self.assertEqual(c.ask("samples")[2:], ["3", *ids])
        self.env.run("samples", "delete", ids[0])
        self.assertEqual(c.ask("samples")[2:], ["2", *ids[1:]])
        self.assertEqual(c.ask("sample", ids[0])[2:], ["unknown-sample"])
        c.close()
        self.assertEqual([x.split("\t")[0] for x in self.env.run("samples", "list").stdout.splitlines()], ids[1:])

    def kept(self, n, client="org.example.samples", base=0):
        """n samples kept by one client; their ids"""
        c = self.env.start("-i", "0")
        c.ask("hello", "1", client)
        ids = []
        for i in range(n):
            s = dict(INK[i % len(INK)], strokes=[[(p[0] + base + i, *p[1:]) for p in q] for q in INK[i % len(INK)]["strokes"]])
            r = self.confirm(c, s, session="k")
            self.assertEqual(r[2], "ok")
            ids.append(r[3])
            c.ask("end", "k")
        c.close()
        return ids

    def test_list_from_the_index(self):
        """list: per sample its id, time, source, language, text and first reading, the same as
        the command line's list, without reading strokes; an index lost or damaged is made again"""
        ids = self.kept(4)
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        r = c.ask("list")
        self.assertEqual(r[2], "4")
        rows = [r[3 + 6 * i:9 + 6 * i] for i in range(4)]
        self.assertEqual([x[0] for x in rows], ids)
        cli = [x.split("\t") for x in self.env.run("samples", "list").stdout.splitlines()]
        self.assertEqual([(x[0], x[2], x[3], x[4], x[5]) for x in cli], [(x[0], x[1], x[2], x[3], x[4]) for x in rows])
        self.assertEqual(c.ask("list", "all")[2:], ["denied"])
        c.close()
        ix = self.env.store / "samples.index"
        self.assertEqual(stat.S_IMODE(ix.stat().st_mode), 0o600)
        before = self.env.run("samples", "list").stdout
        for damage in (None, b"garbage\n", ix.read_bytes()[:-30]):
            if damage is None:
                ix.unlink()
            else:
                ix.write_bytes(damage)
            self.assertEqual(self.env.run("samples", "list").stdout, before)
        self.assertTrue(ix.read_text().startswith("glassine-handwriting-index 2 "))

    def test_store_of_an_earlier_version(self):
        """a store without an index, and lines an earlier version appended behind the index's
        back, keep working: listed with their client and time"""
        ids = self.kept(2)
        st = self.env.store
        (st / "samples.index").unlink()
        self.assertEqual([x.split("\t")[0] for x in self.env.run("samples", "list").stdout.splitlines()], ids)
        # an earlier version appends a line and its meta, not the index
        line = json.dumps(dict(json.loads((st / "samples.jsonl").read_text().splitlines()[0]), text="older"),
                          separators=(",", ":"))
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        self.assertEqual(c.ask("samples")[2], "2")
        with open(st / "samples.jsonl", "a") as f:
            f.write(line + "\n")
        sid = self.env.run("samples", "list").stdout.splitlines()[-1].split("\t")[0]
        with open(st / "samples.meta", "a") as f:
            f.write(f"{sid}\torg.example.samples\t1700000000\tprompted\ten\n")
        (st / "samples.index").write_text((st / "samples.index").read_text()[:-1])    # and the index cut short
        self.assertEqual(c.ask("samples")[2:], ["3", *ids, sid])
        r = c.ask("list")
        self.assertEqual(r[-6:-2], [sid, "1700000000", "prompted", "en"])
        self.assertEqual(r[-2], "older")
        c.close()

    def test_delete_overwrites_in_place(self):
        """a deleted sample's line is gone from the file when the request returns: cut off at
        the end, else overwritten where it is; the file is written anew once the overwritten
        bytes are a quarter of it; a deletion a crash cut short is finished at the next look"""
        ids = self.kept(6)
        st = self.env.store
        data = lambda: (st / "samples.jsonl").read_bytes()
        size = len(data())
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        lines = data().decode().splitlines()
        self.assertEqual(c.ask("forget", ids[1])[2:], ["ok", "samples"])
        self.assertNotIn(lines[1].encode(), data())
        self.assertEqual(len(data()), size)                       # overwritten where it was
        self.assertEqual(c.ask("forget", ids[5])[2:], ["ok", "samples"])
        self.assertLess(len(data()), size - len(lines[5]))        # cut off the end
        self.assertEqual(c.ask("samples")[2:], ["4", ids[0], *ids[2:5]])
        self.assertEqual(json.loads(unesc(c.ask("sample", ids[3])[2]))["text"], json.loads(lines[3])["text"])
        c.close()
        self.assertEqual([x.split("\t")[0] for x in self.env.run("samples", "list").stdout.splitlines()],
                         [ids[0], *ids[2:5]])
        # a crash after the index (for the next erase count) but before the file: the sample
        # stays, with its client
        ix = st / "samples.index"
        meta = (st / "samples.meta").read_text()
        rows = ix.read_text().splitlines()
        head = rows[0].split(" ")
        head[-1] = str(int(head[-1]) + 1)
        k = next(i for i, x in enumerate(rows) if x.startswith(ids[2] + "\t"))
        f = rows[k].split("\t")
        rows[k] = "-\t%s\t%d" % (f[1], int(f[2]) + 1)
        ix.write_text("\n".join([" ".join(head), *rows[1:]]) + "\n")
        listed = [x.split("\t") for x in self.env.run("samples", "list").stdout.splitlines()]
        self.assertEqual([x[0] for x in listed], [ids[0], *ids[2:5]])
        self.assertEqual({x[1] for x in listed}, {"org.example.samples"})
        # a crash after the file, before the meta: the sample is gone
        line = lines[2].encode()
        b = data()
        at = b.index(line)
        (st / "samples.jsonl").write_bytes(b[:at] + b" " * len(line) + b[at + len(line):])
        self.assertEqual((st / "samples.meta").read_text(), meta)
        self.assertEqual([x.split("\t")[0] for x in self.env.run("samples", "list").stdout.splitlines()],
                         [ids[0], *ids[3:5]])
        # enough blanks: the file is written without them
        big = self.kept(30, base=100)
        for i in big[:-1:2]:
            self.env.run("samples", "delete", i)
        left = [ids[0], *ids[3:5], *big[1::2]]
        self.assertEqual([x.split("\t")[0] for x in self.env.run("samples", "list").stdout.splitlines()], left)
        blank = sum(len(x) + 1 for x in data().splitlines() if not x.strip())
        self.assertLessEqual(blank * 4, len(data()))
        self.assertLess(len(data().splitlines()), len(left) + 15)

    def test_erase_with_nothing_stored(self):
        self.assertEqual(self.env.run("samples", "erase").stdout, "0\n")
        self.assertFalse(self.env.store.exists())

    def test_donation(self):
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.donate")
        c.write_sample(INK[1])
        self.assertEqual(c.ask("donate", "s", "hello")[2:], ["skip", "off"])
        self.assertEqual(self.env.run("donation", "start", "MIT", check=False).returncode, 1)
        self.env.run("donation", "start", "CC-BY-4.0")
        # only texts shipped as prompts (the model's prompts.txt, the app's sets)
        self.assertEqual(c.ask("donate", "s", "my own words")[2:], ["skip", "prompt"])
        # the random model's alignment never fits: kept only when the person says so
        self.assertEqual(c.ask("donate", "s", "hello")[2:4], ["skip", "fit"])
        r = c.ask("donate", "s", "hello", "keep")
        self.assertEqual(r[2:4], ["ok", "1"])
        self.assertRegex(r[4], "^[0-9a-f]{16}$")
        r = self.confirm(c, INK[2], session="mine")
        c.close()
        self.assertEqual(self.env.run("samples", "list").stdout.count("\n"), 1)   # donations aren't samples
        self.env.run("donation", "add", r[3])            # one of the person's own, picked
        self.env.run("donation", "add", r[3])            # once
        self.assertEqual(len(self.env.run("donation", "samples").stdout.split()), 2)
        self.assertEqual(self.env.run("donation", "samples").stdout.split()[1], r[3])
        out = self.env.dir / "donation.jsonl"
        self.env.run("donation", "write", str(out))
        rows = [json.loads(x) for x in out.read_text().splitlines()]
        self.assertEqual([x["text"] for x in rows], ["hello", INK[2]["text"]])
        for x in rows:
            self.assertEqual(x["licence"], "CC-BY-4.0")
            self.assertEqual(x["version"], 1)
            self.assertEqual(min(p[2] for q in x["strokes"] for p in q), 0)
            for key in ("client", "time", "confirmed", "device", "id", "fonts", "provenance"):
                self.assertNotIn(key, x)
        self.assertIn("The quick brown fox", self.env.run("donation", "prompts").stdout)
        # one donor ID: random (version 4), the same in every sample and every later donation
        donor = self.env.run("donation", "donor").stdout.strip()
        self.assertRegex(donor, "^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
        self.assertEqual({x["donor"] for x in rows}, {donor})
        self.assertIn("donor\t" + donor + "\n", self.env.run("donation", "list").stdout)
        f = self.env.store / "donation" / "donor-id"
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.env.run("donation", "erase")
        self.assertEqual(self.env.run("donation", "donor").stdout.strip(), donor)     # erasing keeps it
        self.env.run("donation", "start", "CC0-1.0")
        self.env.run("donation", "add", r[3])
        self.env.run("donation", "write", str(out))
        self.assertEqual(json.loads(out.read_text())["donor"], donor)
        new = self.env.run("donation", "donor", "new").stdout.strip()
        self.assertNotEqual(new, donor)
        self.assertEqual(self.env.run("donation", "donor").stdout.strip(), new)
        self.env.run("donation", "write", str(out))
        self.assertEqual(json.loads(out.read_text())["donor"], new)
        self.env.run("donation", "erase")
        self.assertEqual(self.env.run("samples", "list").stdout.count("\n"), 1)   # erasing a donation keeps samples
        self.assertIn("samples\t0", self.env.run("donation", "list").stdout)

    def test_forget(self):
        """a discarded sample goes from the samples and from the donation; only the client's own"""
        self.env.run("donation", "start", "CC0-1.0")
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        c.write_sample(INK[1])
        r = c.ask("confirm", "s", "prompted", "hello", "keep")
        self.assertEqual(r[2], "ok")
        sid = r[3]
        d = c.ask("donate", "s", "hello", "keep")
        self.assertEqual(d[4], sid)          # the same sample, the same id
        self.assertEqual(c.ask("forget", sid)[2:], ["ok", "samples,donation"])
        self.assertEqual(c.ask("forget", sid)[2:], ["unknown-sample"])
        self.assertEqual(self.env.run("samples", "list").stdout, "")
        self.assertIn("samples\t0", self.env.run("donation", "list").stdout)
        gen = (self.env.store / "samples.meta").read_text().split("\n")[0]
        self.assertEqual(c.ask("forget", "0123456789abcdef")[2:], ["unknown-sample"])
        self.assertEqual((self.env.store / "samples.meta").read_text().split("\n")[0], gen)   # nothing changed
        c.close()
        o = self.env.start("-i", "0")
        o.ask("hello", "1", "org.example.other")
        o.write_sample(INK[2])
        mine = o.ask("confirm", "s", "picked", esc(INK[2]["text"]))[3]
        o.close()
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        self.assertEqual(c.ask("forget", mine)[2:], ["denied"])
        c.close()
        self.env.run("samples", "delete", mine)
        self.assertEqual(self.env.run("samples", "list").stdout, "")
        self.assertEqual(self.env.run("samples", "delete", mine, check=False).returncode, 1)

    def test_export_one_client(self):
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        for s in INK[:3]:
            c.write_sample(s)
            self.assertEqual(c.ask("confirm", "s", "prompted", esc(s["text"]), "keep")[2], "ok")
        c.close()
        o = self.env.start("-i", "0")
        o.ask("hello", "1", "org.example.other")
        o.write_sample(INK[4])
        o.ask("confirm", "s", "picked", esc(INK[4]["text"]))
        o.close()
        out = self.env.dir / "mine.export"
        self.env.run("samples", "export", "-c", "org.example.samples", str(out))
        rows = [json.loads(x) for x in out.read_text().splitlines()]
        self.assertEqual(rows[0]["format"], "glassine-handwriting-export")
        self.assertEqual({r["client"] for r in rows[1:]}, {"org.example.samples"})
        self.assertEqual(len(rows), 4)
        self.assertFalse(any("adaptation" in r for r in rows))
        before = {json.dumps(r["sample"], sort_keys=True) for r in rows[1:]}
        self.env.run("samples", "erase", "-c", "org.example.samples")
        self.assertEqual(self.env.run("samples", "import", str(out)).stdout, "3\n")
        self.env.run("samples", "export", "-c", "org.example.samples", str(out))
        after = {json.dumps(r["sample"], sort_keys=True) for r in map(json.loads, out.read_text().splitlines()[1:])}
        self.assertEqual(before, after)


class Languages(unittest.TestCase):
    """Several languages (docs/recognizer.md): one base model, each listed language a character
    model; the line's language by the best total, a hint forces it, the choice stays while
    writing; one language is read exactly as before."""

    TUNE = "weight=0.5,floor=-40,margin=0"

    @classmethod
    def setUpClass(cls):
        cls.env = Env(REAL)
        c = cls.env.start("-i", "0")
        cls.raws = []
        for s in INK[:8]:
            c.write_sample(s)
            cls.raws.append([t for t, _, _ in parse_text(c.ask("read", "s", "8", "raw"))])
            c.ask("end", "s")
        c.close()
        # English likes z after a 2, German d (a character model only: no base model of its own),
        # so the ink's own lean decides, line by line
        cls.env.env["GLASSINE_HANDWRITING_CHARS"] = cls.TUNE
        cls.env.chars(["2z2z2z2z2z2z2z2M2z2z2z", "2z2z2M2z2z2z2z2z2z"] * 50)
        (cls.env.models / "de").mkdir()
        cls.env.chars(["2d2d2d2d2d2d2d2d2d2d", "2d2d2z2d2d2d2d0d2d2d"] * 50, lang="de")

    @classmethod
    def tearDownClass(cls):
        cls.env.close()

    def read(self, langs, field="normal", how=(), margin=None, strokes=None):
        """top candidates of the first INK samples read with these LANGS"""
        if margin is not None:
            self.env.env["GLASSINE_HANDWRITING_LANGMARGIN"] = str(margin)
        else:
            self.env.env.pop("GLASSINE_HANDWRITING_LANGMARGIN", None)
        c = self.env.start("-i", "0")
        out = []
        for s in INK[:8]:
            assert c.ask("begin", "s", langs, field, "em", "")[2] == "ok", langs
            for q in s["strokes"]:
                assert c.ask("stroke", "s", pts(q))[2] == "ok"
            out.append([t for t, _, _ in parse_text(c.ask("read", "s", "8", *how))])
            c.ask("end", "s")
        c.close()
        return out

    def test_scores(self):
        """read … scores (contract 1.16): CHAR per candidate (the character model's score of the
        text, as the reading adds it) and LANG; nothing else changes"""
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "charlm", HERE.parent.parent / "train" / "src" / "glassine_train" / "charlm.py")
        cl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cl)
        models = {lg: cl.Model((self.env.models / lg / "chars.gclm").read_bytes()) for lg in ("en", "de")}

        def chars_score(lg, text):
            m, ctx, tot = models[lg], " ", 0.0
            for ch in text:
                tot += 0.5 * max(m.logp(ctx, ch), -40) + 1
                ctx += ch
            return tot

        c = self.env.start("-i", "0")
        seen = set()
        for s in INK[:8]:
            for langs in ("en,de", "en", "de"):
                assert c.ask("begin", "s", langs, "normal", "em", "")[2] == "ok"
                for q in s["strokes"]:
                    assert c.ask("stroke", "s", pts(q))[2] == "ok"
                plain = c.ask("read", "s", "8")
                r = c.ask("read", "s", "8", "scores")
                n = int(r[3])
                self.assertEqual(len(r), 4 + 4 * n + 1, r)
                self.assertEqual(r[2:4], plain[2:4])
                lang = r[-1]
                self.assertIn(lang, ("en", "de") if langs == "en,de" else (langs,))
                seen.add(lang)
                for i in range(n):
                    self.assertEqual(r[4 + 4 * i: 7 + 4 * i], plain[4 + 3 * i: 7 + 3 * i], "same candidates")
                    self.assertAlmostEqual(float(r[7 + 4 * i]), chars_score(lang, unesc(r[4 + 4 * i])), places=2)
                # with detail: FROM CHECK before CHAR
                d = c.ask("read", "s", "8", "detail", "scores")
                self.assertEqual(len(d), 4 + 6 * n + 1, d)
                for i in range(n):
                    self.assertAlmostEqual(float(d[9 + 6 * i]), float(r[7 + 4 * i]), places=3)
                self.assertEqual(c.ask("read", "s", "8", "chars", "scores")[3], r[3])
                # without the character model: -
                raw = c.ask("read", "s", "8", "raw", "scores")
                m = int(raw[3])
                self.assertEqual(len(raw), 4 + 4 * m + 1)
                self.assertEqual([raw[7 + 4 * i] for i in range(m)], ["-"] * m)
                self.assertIn(raw[-1], ("en", "de") if langs == "en,de" else (langs,))
                self.assertEqual([raw[4 + 4 * i] for i in range(m)],
                                 [x for x, _, _ in parse_text(c.ask("read", "s", "8", "raw"))])
                for bad in (("scores", "scores"), ("scores", "detail"), ("scores", "raw"), ("scores", "writing"),
                            ("scores", "chars")):
                    self.assertEqual(c.ask("read", "s", "8", *bad)[2], "bad-line", bad)
                self.assertEqual(c.ask("read", "s", "8", "detail", "writing", "scores")[2], "text")
                self.assertEqual(c.ask("read", "s", "x", "scores")[2], "bad-count")
                c.ask("end", "s")
        self.assertEqual(seen, {"en", "de"})
        # a field without the character model, and none at all
        assert c.ask("begin", "s", "en", "digits", "em", "")[2] == "ok"
        for q in INK[0]["strokes"]:
            c.ask("stroke", "s", pts(q))
        r = c.ask("read", "s", "3", "scores")
        n = int(r[3])
        self.assertEqual([r[7 + 4 * i] for i in range(n)], ["-"] * n)
        c.close()

    def test_hint_and_choice(self):
        en, de = self.read("en"), self.read("de")
        self.assertNotEqual(en, de, "the two character models read differently")
        self.assertNotEqual(de, self.raws, "a character model alone is a language")
        both, both_rev = self.read("en,de"), self.read("de,en")
        for i in range(8):
            self.assertIn(both[i], (en[i], de[i]), "each line is read in one of the languages")
            self.assertIn(both_rev[i], (en[i], de[i]))
            if en[i] == de[i]:
                self.assertEqual(both[i], en[i])
        self.assertTrue(any(both[i] == en[i] != de[i] for i in range(8)), "English chosen for some line")
        self.assertTrue(any(both[i] == de[i] != en[i] for i in range(8)), "German chosen for some line")
        # the list's order only breaks ties: with a margin of nothing the same lines choose the same
        self.assertEqual(both, both_rev)
        # the setting is the same list as the request's
        self.env.conf_set("handwriting.conf", "languages = en,de\n")
        self.assertEqual(self.read("-"), both)
        self.assertEqual(self.read("de"), de, "a hint beats the setting")
        self.assertEqual(self.read("en"), en)
        self.env.conf_set("handwriting.conf", "")
        # plain read and read … chars choose alike; the ink alone has no language
        self.assertEqual(self.read("en,de", how=("chars",)), both)
        self.assertEqual(self.read("en,de", how=("raw",)), self.raws)
        # fields without the character model read as without it
        for field in ("digits", "url"):
            self.assertEqual(self.read("en,de", field=field), self.raws, field)
        # chars = off: no layer
        self.env.conf_set("handwriting.conf", "chars = off\n")
        self.assertEqual(self.read("en,de"), self.raws)
        self.env.conf_set("handwriting.conf", "")

    def test_one_language_as_before(self):
        """a model directory with a second language's character model changes nothing for a
        request that lists one language with a base model, or none with a character model"""
        en = self.read("en")
        hidden = self.env.models / "de" / "chars.gclm"
        data = hidden.read_bytes()
        hidden.unlink()
        try:
            self.assertEqual(self.read("en"), en)
            self.assertEqual(self.read("en,de"), en, "no character model for de: English")
        finally:
            hidden.write_bytes(data)
        self.assertEqual(self.read("en"), en)

    def test_no_base_model_no_language(self):
        """a language without a base model and without a character model reads nothing"""
        c = self.env.start("-i", "0")
        self.assertEqual(c.ask("begin", "s", "xx", "normal", "em", "")[2], "ok")
        for q in INK[0]["strokes"]:
            c.ask("stroke", "s", pts(q))
        self.assertEqual(c.ask("read", "s", "3"), ["error", c.n and f"r{c.n}", "no-model"])
        c.close()

    def test_samples_carry_the_language_of_the_line(self):
        """a line chosen as German (a character model, no base model of its own) is stored and
        donated as German, never as English: not counted, not checked against English prompts (it
        adapts with the base model that reads it, whose adaptation is shared: Adaptation); a line
        chosen as English is as before"""
        de = self.env.models / "de" / "prompts"
        de.mkdir(exist_ok=True)
        (de / "words.txt").write_text("Straße\n")
        self.env.run("donation", "start", "CC-BY-4.0")
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        try:
            plan = lambda l: self.env.run("adapt", "--plan", "-l", l).stdout.split("\t")
            # a hint: German
            c.write_sample(dict(INK[0], lang="de"))
            r = c.ask("confirm", "s", "prompted", "Straße")
            self.assertEqual(r[2:3] + r[4:], ["ok", "inferred"], r)
            smp = json.loads(unesc(c.ask("sample", r[3])[2]))
            self.assertEqual((smp["lang"], smp["spans_source"], smp["text"]), ("de", "inferred", "Straße"))
            self.assertNotIn("reading", smp)
            # a pick or correction in a readable layer is kept as written too, under German
            for how in ("picked", "corrected"):
                r = c.ask("confirm", "s", how, "Straße")
                self.assertEqual(r[2], "ok", r)
                smp = json.loads(unesc(c.ask("sample", r[3])[2]))
                self.assertEqual((smp["lang"], smp["source"], smp["spans_source"]), ("de", "confirmed" if how == "picked" else how, "inferred"))
            rows = [x.split("\t") for x in self.env.run("samples", "list").stdout.splitlines()]
            self.assertEqual(plan("de")[1:4], plan("en")[1:4], "one adaptation, the base model's")
            self.assertEqual(plan("de")[3], str(sum(x[4] == "de" for x in rows)), "the German samples are new to it")
            # donated against German's prompts only; English's prompt is no prompt of German
            self.assertEqual(c.ask("donate", "s", "hello")[2:], ["skip", "prompt"])
            self.assertEqual(c.ask("donate", "s", "Straße")[2:4], ["ok", "1"])
            c.ask("end", "s")
            # a list: each line's sample carries the language chosen for it, as read
            seen = set()
            for i in range(8):
                c.write_sample(dict(INK[i], lang="en,de"))
                top = parse_text(c.ask("read", "s", "1"))[0][0]
                en, de = self.read("en")[i][0], self.read("de")[i][0]
                if en != de:
                    r = c.ask("confirm", "s", "prompted", "hello", "keep")
                    self.assertEqual(r[2], "ok", r)
                    smp = json.loads(unesc(c.ask("sample", r[3])[2]))
                    want = "en" if top == en else "de"
                    self.assertEqual(smp["lang"], want, i)
                    self.assertEqual(r[4], "exact" if want == "en" and smp["spans_source"] == "exact" else "inferred")
                    seen.add(want)
                c.ask("end", "s")
            self.assertEqual(seen, {"en", "de"}, "the test ink leans both ways")
            # one adaptation, the base model's: both names plan the samples of both languages
            rows = [x.split("\t") for x in self.env.run("samples", "list").stdout.splitlines()]
            self.assertEqual(plan("de")[1:4], plan("en")[1:4])
            self.assertEqual(plan("de")[3], str(len(rows)))
        finally:
            c.close()

    def test_words_do_not_choose(self):
        """a language with learned words is not favoured: the same lines choose the same language
        with English words as without, and a line chosen as English is read with them"""
        en, de, both = self.read("en"), self.read("de"), self.read("en,de")
        was = [("en" if both[i] == en[i] else "de") for i in range(8) if en[i] != de[i]]
        self.env.words(["2z2z", "2d2d", "2m2z2"])
        try:
            en_w, both_w = self.read("en"), self.read("en,de")
            self.assertNotEqual(en_w, en, "the words change an English reading")
            now = [("en" if both_w[i] == en_w[i] else "de") for i in range(8) if en[i] != de[i]]
            self.assertEqual(now, was)
            for i in range(8):
                self.assertEqual(both_w[i], en_w[i] if both[i] == en[i] else de[i])
        finally:
            self.env.forget_words()

    def test_choice_stays_while_writing(self):
        """a language that leads by more than the margin is held: reading after every stroke,
        the language switches less often with the margin than without it (0), a margin no
        lead reaches is no margin, and removing every stroke ends the hold"""
        def labels(margin):
            self.env.env["GLASSINE_HANDWRITING_LANGMARGIN"] = str(margin)
            out = {}
            for lang in ("en", "de", "en,de"):
                c = self.env.start("-i", "0")
                seqs = []
                for s in INK[:8]:
                    seq = []
                    assert c.ask("begin", "s", lang, "normal", "em", "")[2] == "ok"
                    for q in s["strokes"]:
                        c.ask("stroke", "s", pts(q))
                        seq.append(parse_text(c.ask("read", "s", "3"))[0][0])
                    seqs.append(seq)
                    c.ask("end", "s")
                c.close()
                out[lang] = seqs
            return out

        def flips(r):
            n = 0
            for i in range(8):
                lab = []
                for x, y, z in zip(r["en,de"][i], r["de"][i], r["en"][i]):
                    if y != z:
                        lab.append("de" if x == y else "en" if x == z else "?")
                self.assertNotIn("?", lab)
                n += sum(a != b for a, b in zip(lab, lab[1:]))
            return n

        free, held, huge = labels(0), labels(1.0), labels(1e9)
        self.assertEqual(huge["en,de"], free["en,de"], "a margin no lead reaches holds nothing")
        self.assertGreater(flips(free), 0, "without a margin the language follows the ink")
        self.assertLessEqual(flips(held), flips(free))
        # every language read alone is untouched by the margin
        self.assertEqual(held["en"], free["en"])
        self.assertEqual(held["de"], free["de"])


class ReadableLanguages(unittest.TestCase):
    """A language read through a character model beside another's base model is readable only
    when the base model can write its letters (docs/recognizer.md, Several languages; spec 001
    FR-007): German's wide character model beside a narrow ink model (ASCII, as model 5) is not a
    layer, beside a wide ink model (as model 7) it is; English beside either is."""

    NARROW = ast_chars()
    WIDE = NARROW + "äöüß"

    def env_with(self, ink_chars, de_chars, de_extra=""):
        """models: en = a random ink model of INK_CHARS with an English character model,
        de = a character model only, of DE_CHARS (its symbols DE_EXTRA beside the wide ones)"""
        env = Env(None)
        self.addCleanup(env.close)
        subprocess.run([sys.executable, str(HERE / "mkmodel.py"), str(env.models / "en" / "recognizer.ghm"),
                        "--charset", ink_chars], check=True)
        env.env["GLASSINE_HANDWRITING_CHARS"] = Languages.TUNE
        env.chars(["2z2z2z2z2z2z2z2M2z2z2z", "2z2z2M2z2z2z2z2z2z"] * 50, charset=ink_chars if ink_chars == self.NARROW else self.NARROW)
        (env.models / "de").mkdir()
        env.chars(["2d2d2d2d2d2d2d2d2d2d", "2d2d2z2d2d2d2d0d2d2d", "ä2ö2ü2ß2d2d"] * 50, lang="de", charset=de_chars + de_extra)
        return env

    def ask_read(self, env, langs, how=()):
        """per ink sample: the reply of read, or its error"""
        c = env.start("-i", "0")
        out = []
        for s in INK[:6]:
            assert c.ask("begin", "s", langs, "normal", "em", "")[2] == "ok", langs
            for q in s["strokes"]:
                assert c.ask("stroke", "s", pts(q))[2] == "ok"
            out.append(c.ask("read", "s", "4", *how))
            c.ask("end", "s")
        c.close()
        return out

    def langs_of(self, env, langs):
        return [r[-1] for r in self.ask_read(env, langs, ("scores",))]

    def test_narrow_ink_cannot_read_german(self):
        env = self.env_with(self.NARROW, self.WIDE)
        # German alone: no model reads it (as a language with no character model)
        for r in self.ask_read(env, "de"):
            self.assertEqual(r[0], "error", r)
            self.assertEqual(r[-1], "no-model", r)
        # German beside English: not a layer, the line is English's, exactly as with English alone
        self.assertEqual(self.ask_read(env, "en,de"), self.ask_read(env, "en"))
        self.assertEqual(set(self.langs_of(env, "en,de")), {"en"})
        self.assertEqual(self.ask_read(env, "de,en"), self.ask_read(env, "en"))
        # and the setting's list is the same list
        env.conf_set("handwriting.conf", "languages = en,de\n")
        self.assertEqual(self.ask_read(env, "-"), self.ask_read(env, "en"))

    def test_wide_ink_reads_german(self):
        env = self.env_with(self.WIDE, self.WIDE)
        for r in self.ask_read(env, "de"):
            self.assertEqual(r[2], "text", r)
        self.assertEqual(set(self.langs_of(env, "de")), {"de"})
        self.assertEqual(set(self.langs_of(env, "en")), {"en"})
        # both languages are layers: the line's language is one of them, the text not English's alone
        self.assertTrue(set(self.langs_of(env, "en,de")) <= {"en", "de"})
        self.assertNotEqual(self.ask_read(env, "en,de"), self.ask_read(env, "en", ("raw",)))

    def test_english_is_readable_with_either(self):
        for ink in (self.NARROW, self.WIDE):
            env = self.env_with(ink, self.WIDE)
            for r in self.ask_read(env, "en"):
                self.assertEqual(r[2], "text", r)
            self.assertEqual(set(self.langs_of(env, "en")), {"en"})

    def test_only_letters_count(self):
        """symbols the ink can't write (a euro sign, a closing guillemet) don't make German
        unreadable; a missing letter does"""
        env = self.env_with(self.WIDE, self.WIDE, "€›")
        for r in self.ask_read(env, "de"):
            self.assertEqual(r[2], "text", r)
        env = self.env_with(self.NARROW + "äöü", self.WIDE)   # no sharp s
        for r in self.ask_read(env, "de"):
            self.assertEqual(r[:3][0], "error", r)

    def test_a_quotation_mark_the_model_has_is_not_folded(self):
        """a model with German quotation marks of its own: the character before a reading is
        looked up as itself, not turned into an apostrophe first"""
        env = self.env_with(self.WIDE + "\u201c", self.WIDE, "\u201c")
        env.chars(["\u201c2d2d2d2d2d2d2d", "'2z2z2z2z2z2z2z", "2d2d2d2d", "2z2z2z2z"] * 60, lang="de",
                  charset=self.WIDE + "\u201c")
        c = env.start("-i", "0")
        scores = {}
        for before in ("\u201c", "'"):
            for i, smp in enumerate(INK[:8]):
                assert c.ask("begin", "s", "de", "normal", "em", before)[2] == "ok"
                for q in smp["strokes"]:
                    c.ask("stroke", "s", pts(q))
                r = c.ask("read", "s", "1", "scores")
                scores[before, i] = (r[4], r[7])
                c.ask("end", "s")
        c.close()
        self.assertTrue(any(scores["\u201c", i] != scores["'", i] for i in range(8)), scores)

    def langs_listed(self, env):
        """the readable languages by the request and by the command line (the same list)"""
        c = env.start("-i", "0")
        r = c.ask("languages")
        c.close()
        self.assertEqual(r[0], "languages")
        self.assertEqual(int(r[2]), len(r) - 3, r)
        cli = env.run("languages").stdout.split()
        self.assertEqual(r[3:], cli)
        return cli

    def test_languages_listed_by_model(self):
        """narrow ink (model 5): German, a layer the ink can't write, isn't listed; wide ink
        (model 7), German as a link to a directory with only a character model: listed; a
        directory with nothing, and a file, aren't"""
        env = self.env_with(self.NARROW, self.WIDE)
        (env.models / "fr").mkdir()
        (env.models / "README").write_text("x")
        self.assertEqual(self.langs_listed(env), ["en"])
        env = self.env_with(self.WIDE, self.WIDE)
        layer = env.dir / "layer-de"
        (env.models / "de").rename(layer)
        (env.models / "de").symlink_to(layer)
        (env.models / "fr").mkdir()
        self.assertEqual(self.langs_listed(env), ["de", "en"])
        # the list follows the installed models
        (env.models / "de").unlink()
        self.assertEqual(self.langs_listed(env), ["en"])

    def test_german_picks_follow_readability(self):
        """a picked or corrected confirmation in German is skipped while no model reads German
        and stored once one does"""
        for ink, stored in ((self.NARROW, False), (self.WIDE, True)):
            env = self.env_with(ink, self.WIDE)
            c = env.start("-i", "0")
            c.ask("hello", "1", "org.example.samples")
            for how in ("picked", "corrected"):
                c.ask("begin", "s", "de", "normal", "em", "")
                for q in INK[1]["strokes"]:
                    c.ask("stroke", "s", pts(q))
                r = c.ask("read", "s", "3")
                if stored:
                    cands = [t for t, _, _ in parse_text(r)]
                    r = c.ask("confirm", "s", how, esc(cands[0] if how == "picked" else "Straße"))
                    self.assertEqual(r[2], "ok", r)
                    smp = json.loads(unesc(c.ask("sample", r[3])[2]))
                    self.assertEqual(smp["lang"], "de")
                else:
                    self.assertEqual(r[2], "no-model", r)
                    r = c.ask("confirm", "s", how, "Straße")
                    self.assertEqual(r[2:], ["skip", "no-model"], r)
            c.close()

    def test_an_unreadable_language_is_stored_as_written(self):
        """prompted writing in a language no model can read: kept as written, unchecked
        (the language of a line no model reads, spec 001 FR-007)"""
        env = self.env_with(self.NARROW, self.WIDE)
        (env.models / "de" / "prompts").mkdir()
        (env.models / "de" / "prompts" / "words.txt").write_text("Straße\n")
        c = env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        c.write_sample(dict(INK[0], lang="de"))
        r = c.ask("confirm", "s", "prompted", "Straße")
        self.assertEqual(r[2:3] + r[4:], ["ok", "inferred"], r)
        self.assertEqual(c.ask("confirm", "s", "picked", "Straße")[2:], ["skip", "no-model"])
        c.close()


class Prompted(unittest.TestCase):
    """prompted writing (spec 002): raw points kept as sent, the check of the alignment,
    the writing area and the reading at the time of writing"""

    def setUp(self):
        self.env = Env(REAL)

    def tearDown(self):
        self.env.close()

    def client(self, fit_ok=None):
        if fit_ok is not None:
            self.env.env["GLASSINE_HANDWRITING_FIT_OK"] = str(fit_ok)
        else:
            self.env.env.pop("GLASSINE_HANDWRITING_FIT_OK", None)
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        return c

    def test_points_unaltered(self):
        """every value as the client sent it: surface fractions, pressure, tilt, a far time origin"""
        rng = random.Random(7)
        c = self.client(fit_ok=0)
        self.assertEqual(c.ask("begin", "s", "en", "normal", "device:7.5:240", "")[2], "ok")
        self.assertEqual(c.ask("area", "s", "0,0,1404,300,96,90")[2:], ["ok"])
        t = 1731658123456
        sent = []
        for k in range(4):
            q = []
            for i in range(40):
                q.append((rng.randrange(0, 1404 * 256) / 256, rng.randrange(0, 300 * 256) / 256, t,
                          rng.randrange(0, 65536) / 65535, rng.randrange(-9000, 9000) / 100, rng.randrange(-9000, 9000) / 100))
                t += rng.choice((4, 5))
            t += 200
            sent.append(q)
            self.assertEqual(c.ask("stroke", "s", " ".join(",".join(repr(v) for v in p) for p in q))[2], "ok")
        r = c.ask("confirm", "s", "prompted", "hello")
        self.assertEqual((r[2], r[4]), ("ok", "exact"))
        smp = json.loads(c.ask("sample", r[3])[2].replace("\\\\", "\\"))
        c.close()
        t0 = sent[0][0][2]
        self.assertEqual(smp["units"], {"xy": "device", "per_mm": 7.5, "rate": 240})
        self.assertEqual((smp["source"], smp["spans_source"], smp["text"]), ("prompted", "exact", "hello"))
        self.assertEqual(len(smp["spans"]), 5)
        self.assertEqual(smp["area"], {"box": [0, 0, 1404, 300], "line": 96, "orientation": 90})
        self.assertLessEqual(len(smp["reading"]), 3)
        for x in smp["reading"]:
            self.assertIsInstance(x["text"], str)
            self.assertLessEqual(x["score"], 0)
        self.assertEqual(len(smp["strokes"]), len(sent))
        for q, got in zip(sent, smp["strokes"]):
            self.assertEqual(len(q), len(got))
            for p, g in zip(q, got):
                self.assertEqual(g[0:2], list(p[0:2]))
                self.assertEqual(g[2], round((p[2] - t0) / 1000, 6))
                self.assertEqual(g[3:6], list(p[3:6]))

    def test_late_dot_goes_to_its_letter(self):
        """the alignment follows the order of writing, so a dot made after later letters would land on the letter written
        last before it; the stored spans put it on the letter it lies over (hw_letters_place), whatever the order"""
        rng = random.Random(3)
        held = 0
        for trial in range(12):
            c = self.client(fit_ok=0)
            self.assertEqual(c.ask("begin", "s", "en", "normal", "device:7.5:240", "")[2], "ok")
            self.assertEqual(c.ask("area", "s", "0,0,1404,300,96,0")[2:], ["ok"])
            t, x0 = 1000, 100 + rng.randrange(0, 400)
            line = lambda pts: [(x, y, t + 5 * i, 0.5, 0, 0) for i, (x, y) in enumerate(pts)]
            ink = [line([(x0, 30 + 2 * k) for k in range(18)]),                                # i
                   line([(x0 + 30 + 2 * k, 64 - 2.5 * k) for k in range(12)]),                 # n, up
                   line([(x0 + 54 + 2 * k, 34 + 2.5 * k) for k in range(12)]),                 # n, down
                   line([(x0, 18), (x0 + 1, 18), (x0 + 2, 19)])]                               # the i's dot, last
            for q in ink:
                self.assertEqual(c.ask("stroke", "s", " ".join(",".join(repr(v) for v in p) for p in q))[2], "ok")
            r = c.ask("confirm", "s", "prompted", "in")
            self.assertEqual(r[2], "ok")
            smp = json.loads(c.ask("sample", r[3])[2].replace("\\\\", "\\"))
            c.close()
            sp = smp["spans"]
            # the dot is in one span only; when the i holds its stem, that span is the i's
            self.assertLessEqual(sum(3 in s for s in sp), 1)
            if 0 in sp[0]:
                self.assertIn(3, sp[0])
                self.assertNotIn(3, sp[1])
                held += 1
        self.assertGreater(held, 0)

    def test_check_and_keep(self):
        """a sample that fails the alignment check is kept only when the person keeps it"""
        c = self.client()
        c.write_sample(INK[0], units="em")
        if not REAL:            # the random model's alignment fits nothing
            self.assertEqual(c.ask("confirm", "s", "prompted", esc(INK[0]["text"]))[2:4], ["skip", "fit"])
        self.assertEqual(c.ask("confirm", "s", "prompted", "dog")[2:4], ["skip", "fit"])
        r = c.ask("confirm", "s", "prompted", "dog", "keep")
        self.assertEqual((r[2], r[4]), ("ok", "inferred"))
        if REAL:                 # the trained model: the written text passes
            self.assertEqual(c.ask("confirm", "s", "prompted", esc(INK[0]["text"]))[4], "exact")
        self.assertEqual(c.ask("confirm", "s", "prompted", "x", "please")[2:], ["bad-line"])
        self.assertEqual(c.ask("area", "s", "0,0,10,10,1,45")[2:], ["bad-area"])
        self.assertEqual(c.ask("area", "s", "10,0,0,10,1,0")[2:], ["bad-area"])
        self.assertEqual(c.ask("area", "nosuch", "0,0,10,10,1,0")[2:], ["unknown-session"])
        # other sources keep their old reply and carry no reading
        r = c.ask("confirm", "s", "corrected", esc(INK[0]["text"]))
        self.assertEqual(len(r), 4)
        smp = json.loads(c.ask("sample", r[3])[2].replace("\\\\", "\\"))
        self.assertNotIn("reading", smp)
        self.assertEqual(smp["spans_source"], "inferred")
        c.close()


def shapes(ch, rng):
    """a few clearly different shapes (pen units, 10 per mm): a random model's frames
    separate them, so a head can learn them in seconds"""
    s = 1 + rng.uniform(-.2, .2)
    ox, oy = rng.uniform(-50, 50), rng.uniform(-50, 50)
    t = [0.0]

    def stroke(xy):
        out = []
        for x, y in xy:
            out.append(f"{ox + x * s * 100 + rng.gauss(0, 1):.1f},{oy + y * s * 100 + rng.gauss(0, 1):.1f},{t[0]:.0f}")
            t[0] += 5
        t[0] += 150
        return " ".join(out)

    n = 30
    if ch == "o":
        return [stroke([(0.5 + 0.5 * math.cos(2 * math.pi * i / n), 0.5 + 0.5 * math.sin(2 * math.pi * i / n)) for i in range(n + 1)])]
    if ch == "l":
        return [stroke([(0.5, i / n) for i in range(n + 1)])]
    if ch == "x":
        return [stroke([(i / n, i / n) for i in range(n + 1)]), stroke([(1 - i / n, i / n) for i in range(n + 1)])]
    return [stroke([(i / 10, 0) for i in range(11)] + [(1 - i / 10, i / 10) for i in range(11)] + [(i / 10, 1) for i in range(11)])]



class UnreadLanguage(unittest.TestCase):
    """a prompted sample of a language no model reads (spec 002 FR-027): kept as written under its
    own language, nothing checked, nothing read, nothing adapted"""

    def setUp(self):
        self.env = Env()
        de = self.env.models / "de" / "prompts"          # the app's German sets: no recognizer.ghm
        de.mkdir(parents=True)
        (de / "words.txt").write_text("Straße\nGrüße\n")
        self.c = self.env.start("-i", "0")
        self.c.ask("hello", "1", "org.example.samples")

    def tearDown(self):
        self.c.close()
        self.env.close()

    def write(self, lang="de", ink=0, session="s"):
        self.c.write_sample(dict(INK[ink], lang=lang), session=session)

    def sample(self, sid):
        return json.loads(unesc(self.c.ask("sample", sid)[2]))

    def test_written_confirmed_and_stored_as_german(self):
        self.write()
        r = self.c.ask("read", "s")                       # a clear refusal, not a reading
        self.assertEqual(r[0:1] + r[2:], ["error", "no-model"])
        r = self.c.ask("confirm", "s", "prompted", "Straße")
        self.assertEqual((r[2], r[4]), ("ok", "inferred"))
        smp = self.sample(r[3])
        self.assertEqual((smp["lang"], smp["source"], smp["spans_source"], smp["text"]),
                         ("de", "prompted", "inferred", "Straße"))
        self.assertEqual(smp["spans"], [[]] * 6)          # no strokes assigned: nothing was aligned
        self.assertNotIn("reading", smp)
        self.assertEqual(len(smp["strokes"]), len(INK[0]["strokes"]))
        # never stored as English, in the list or the store's meta
        rows = [x.split("\t") for x in self.env.run("samples", "list").stdout.splitlines()]
        self.assertEqual([(x[3], x[4], x[5]) for x in rows], [("prompted", "de", "Straße")])
        listed = self.c.ask("list")
        self.assertEqual(listed[2], "1")
        self.assertEqual(listed[5:8], ["prompted", "de", "Straße"])
        # the same writing with the same text is the same sample: nothing about it depends on a model
        self.write()
        self.assertEqual(self.c.ask("confirm", "s", "prompted", "Straße")[3], r[3])

    def test_region_tags_and_default_list(self):
        """the language is what the session was begun with, base name only; no list, the setting"""
        self.write("de-AT")
        smp = self.sample(self.c.ask("confirm", "s", "prompted", "Grüße")[3])
        self.assertEqual(smp["lang"], "de")
        self.env.conf_set("handwriting.conf", "languages = de\n")
        self.assertEqual(self.c.ask("begin", "d", "-", "normal", "em", "")[2], "ok")
        for q in INK[0]["strokes"]:
            self.c.ask("stroke", "d", pts(q))
        self.assertEqual(self.sample(self.c.ask("confirm", "d", "prompted", "Grüße")[3])["lang"], "de")

    def test_only_prompted_writing_and_no_other_language(self):
        self.write()
        self.assertEqual(self.c.ask("confirm", "s", "picked", "Straße")[2:], ["skip", "no-model"])
        self.assertEqual(self.c.ask("confirm", "s", "corrected", "Straße")[2:], ["skip", "no-model"])
        self.assertEqual(self.c.ask("align", "s", "Straße")[2:], ["no-model"])
        self.assertEqual(self.c.ask("confirm", "s", "prompted", "")[2:], ["skip", "empty"])
        self.assertEqual(self.c.ask("confirm", "s", "prompted", "x" * 600)[2:], ["skip", "empty"])
        self.assertEqual(self.env.run("samples", "list").stdout, "")
        self.assertEqual(self.c.ask("begin", "z", "DE!", "normal", "em", "")[2:], ["bad-lang"])

    def test_english_never_sees_it(self):
        """English reading, coverage input and adaptation use English samples only"""
        self.write()
        self.c.ask("confirm", "s", "prompted", "Straße")
        en = self.c.ask("begin", "e", "en", "normal", "em", "")
        self.assertEqual(en[2], "ok")
        for q in INK[1]["strokes"]:
            self.c.ask("stroke", "e", pts(q))
        self.assertEqual(self.c.ask("read", "e")[2], "text")              # English reads as before
        plan = lambda l: self.env.run("adapt", "--plan", "-l", l).stdout.split("\t")
        self.assertEqual(plan("en")[1:4], ["0", "0", "0"])                # nothing fresh for English
        self.assertEqual(plan("de")[1], "1")
        self.assertIn("no base model", self.env.run("adapt", "-l", "de", check=False).stdout + self.env.run("adapt", "-l", "de", check=False).stderr)
        self.assertEqual(self.env.run("adapt", "-l", "en", *Adaptation.ARGS, check=False).returncode in (0, 1), True)
        # an English reading of English ink is stored as English with the check, a reading, exact or inferred
        r = self.c.ask("confirm", "e", "prompted", "hello", "keep")
        smp = self.sample(r[3])
        self.assertEqual((smp["lang"], smp["spans_source"]), ("en", "inferred"))
        self.assertIn("reading", smp)
        langs = sorted(x.split("\t")[4] for x in self.env.run("samples", "list").stdout.splitlines())
        self.assertEqual(langs, ["de", "en"])
        # a list that names a language with a model reads with it (the app sends exactly one language)
        self.assertEqual(self.c.ask("begin", "m", "de,en", "normal", "em", "")[2], "ok")

    def test_letter_shapes_take_german_single_characters(self):
        """Autograph learns from German samples too (spec 003): a character written alone counts, ö
        included; a word with no assigned strokes waits for a reader"""
        for i in range(3):
            self.write(ink=i)
            self.assertEqual(self.c.ask("confirm", "s", "prompted", "ö")[2], "ok")
        self.write(ink=3)
        self.assertEqual(self.c.ask("confirm", "s", "prompted", "Straße")[2], "ok")
        st = self.env.run("letters", "status").stdout.splitlines()
        self.assertIn("samples\t3", st)
        self.assertIn("char\tö\t3\t0", st)

    def test_a_reader_arriving_later(self):
        """the samples kept before count as the language's, the normal check applies from then on, and
        samples with no assigned strokes don't upset the adaptation or the letter model"""
        for i in range(3):
            self.write(ink=i)
            self.assertEqual(self.c.ask("confirm", "s", "prompted", "Straße")[4], "inferred")
        subprocess.run([sys.executable, str(HERE / "mkmodel.py"), str(self.env.models / "de" / "recognizer.ghm")], check=True)
        self.write(ink=3)
        self.assertEqual(self.c.ask("read", "s")[2], "text")              # read now
        self.env.env["GLASSINE_HANDWRITING_FIT_OK"] = "0.99"
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        c.write_sample(dict(INK[3], lang="de"))
        self.assertEqual(c.ask("confirm", "s", "prompted", "Straße")[2:4], ["skip", "fit"])   # the check applies
        self.assertEqual(c.ask("confirm", "s", "prompted", "Straße", "keep")[4], "inferred")
        c.close()
        plan = self.env.run("adapt", "--plan", "-l", "de").stdout.split("\t")
        self.assertEqual(plan[3], "4")                                    # all four are German's
        self.assertEqual(self.env.run("adapt", "--plan", "-l", "en").stdout.split("\t")[3], "0")
        self.env.run("adapt", "-l", "de", "-f", "--min-train", "2", "--min-held", "1", "--epochs", "1", check=True)
        self.env.run("letters", "build", "-r")                            # words without strokes: left out
        self.assertIn("samples\t0", self.env.run("letters", "status").stdout.splitlines())

    def test_donation_of_shipped_german_prompts(self):
        self.env.run("donation", "start", "CC0-1.0")
        self.write()
        self.assertEqual(self.c.ask("donate", "s", "my own words")[2:], ["skip", "prompt"])
        self.assertEqual(self.c.ask("donate", "s", "hello")[2:], ["skip", "prompt"])   # an English prompt isn't German's
        r = self.c.ask("donate", "s", "Straße")
        self.assertEqual(r[2:4], ["ok", "1"])
        out = self.env.dir / "donation.jsonl"
        self.env.run("donation", "write", str(out))
        lines = [json.loads(x) for x in out.read_text().splitlines() if x.strip()]
        smps = [x for x in lines if x.get("text") == "Straße"]
        self.assertEqual(len(smps), 1)
        self.assertEqual((smps[0]["lang"], smps[0]["spans_source"]), ("de", "inferred"))
        self.assertNotIn("reading", smps[0])
        # an English prompt from an English session still checks against English's prompts
        self.c.write_sample(INK[1])
        self.assertEqual(self.c.ask("donate", "s", "Straße")[2:], ["skip", "prompt"])

    def test_prompts_do_not_make_a_language_supported(self):
        """German prompts without a German recognizer change no model rule (spec 006)"""
        mine = self.env.dir / "mine.ghm"
        subprocess.run([sys.executable, str(HERE / "mkmodel.py"), str(mine), "--seed", "3", "--kind", "recognizer"], check=True)
        p = self.env.run("model", "check", "-l", "de", str(mine), check=False)
        self.assertEqual(p.stdout, "refused\tlanguage\tde\n")
        st = self.env.run("model", "status", "-l", "de").stdout
        self.assertIn("inuse\trecognizer\tnone", st)
        self.assertIn("local\trecognizer\tnone", st)


class Size(unittest.TestCase):
    """the ink's size (FR-017): lone marks and case by the person's letters or the line; words
    as without it; the measurements kept beside the samples go with an erase"""

    def setUp(self):
        self.env = Env(REAL)

    def tearDown(self):
        self.env.close()

    def client(self, size=None):
        if size:
            self.env.env["GLASSINE_HANDWRITING_SIZE"] = size
        else:
            self.env.env.pop("GLASSINE_HANDWRITING_SIZE", None)
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        return c

    @staticmethod
    def circle(x, y, r, n=24):
        return [(x + r * math.cos(2 * math.pi * i / (n - 1)), y + r * math.sin(2 * math.pi * i / (n - 1)), i * 0.01)
                for i in range(n)]

    @staticmethod
    def line(x0, y0, x1, y1, n=24):
        return [(x0 + (x1 - x0) * i / (n - 1), y0 + (y1 - y0) * i / (n - 1), i * 0.01) for i in range(n)]

    def read(self, c, strokes, area=None):
        c.ask("begin", "s", "en", "normal", "em", "")
        if area:
            self.assertEqual(c.ask("area", "s", area)[2:], ["ok"])
        for q in strokes:
            c.ask("stroke", "s", pts(q))
        r = parse_text(c.ask("read", "s", "3"))
        c.ask("end", "s")
        return [t for t, _, _ in r]

    def test_area_base(self):
        c = self.client()
        c.ask("begin", "s", "en", "normal", "em", "")
        self.assertEqual(c.ask("area", "s", "0,0,10,4,1,0,0.62")[2:], ["ok"])
        self.assertEqual(c.ask("area", "s", "0,0,10,4,1,0,0.62,1")[2:], ["bad-area"])
        self.assertEqual(c.ask("area", "s", "0,0,10,4,1,0,")[2:], ["bad-area"])
        c.close()

    def test_marks(self):
        """a dot and a hyphen at their size next to the person's letters (x-height 0.1 em):
        read as marks whatever the model makes of them blown up"""
        marks = set(".,'-")
        c = self.client("0.1,0.25,0.14,0.35")
        self.assertIn(self.read(c, [self.circle(0.5, 0.5, 0.01)])[0], marks)
        self.assertEqual(self.read(c, [self.line(0.4, 0.5, 0.5, 0.505)])[:1], ["-"])
        # the line alone (em: 1) is enough for a dot
        c.close()
        c = self.client()
        self.assertIn(self.read(c, [self.circle(0.5, 0.5, 0.01)])[0], marks)
        c.close()

    def test_fit_never_lower(self):
        """prompted writing of a lone character: the size only ever helps its fit"""
        fits = []
        for size in ("off", "0.1,0.25,0.14,0.35"):
            c = self.client(size)
            c.ask("begin", "s", "en", "normal", "em", "")
            c.ask("stroke", "s", pts(self.circle(0.5, 0.5, 0.01)))
            fits.append(float(c.ask("align", "s", ".")[2]))
            c.close()
        self.assertGreaterEqual(fits[1], fits[0])

    def test_words_unchanged(self):
        """words read the same with and without the size (ink the model reads as three
        characters or more: the random model reads some words as two)"""
        out = []
        for size in ("off", "0.35,0.6,0.45,0.8"):
            c = self.client(size)
            got = []
            for s in INK:
                got.append(c.ask("recognize", "en", "normal", "em", "3", "",
                                 ";".join(pts(q) for q in s["strokes"]))[2:])
            c.close()
            out.append(got)
        words = [i for i, r in enumerate(out[0]) if r[0] == "text" and int(r[1]) and len(unesc(r[2])) >= 3]
        self.assertGreater(len(words), 5)
        self.assertEqual([out[0][i] for i in words], [out[1][i] for i in words])

    def test_measured_letters_go_with_an_erase(self):
        c = self.client()
        for i, s in enumerate(INK * 2):
            c.write_sample(s, session="k")
            self.assertEqual(c.ask("confirm", "k", "corrected", esc(s["text"]))[2], "ok")
            c.ask("end", "k")
        self.read(c, [self.circle(0.5, 0.5, 0.01)])
        c.close()
        f = self.env.store / "size"
        self.assertTrue(f.exists())
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertTrue(f.read_text().startswith("glassine-handwriting-size 1\n"))
        # a sample taken back takes its measurement with it, at once
        ids = [ln.split(" ")[0] for ln in f.read_text().splitlines()[1:]]
        self.assertTrue(ids)
        c = self.client()
        self.assertEqual(c.ask("forget", ids[-1])[2], "ok")
        c.close()
        self.assertNotIn(ids[-1], f.read_text())
        self.env.run("samples", "delete", ids[0])
        self.assertNotIn(ids[0], f.read_text())
        self.env.run("samples", "erase")
        self.assertFalse(f.exists())


class TwoDigits(unittest.TestCase):
    """two glyphs without a guide line (FR-017): read again on the line of their own lowest
    points, and that reading is taken where it is a number, in plain text only"""

    def model(self, charset):
        env = Env(ref=True)
        self.addCleanup(env.close)
        subprocess.run([sys.executable, str(HERE / "mkmodel.py"), str(env.models / "en" / "recognizer.ghm"), "--ref",
                        "--seed", "4", "--scale", "3", "--charset", charset], check=True)
        c = env.start("-i", "0")
        self.addCleanup(c.close)
        c.ask("hello", "1", "org.example.keyboard")
        return c

    @staticmethod
    def ink(n):
        """n ovals side by side, 8 mm high, standing on y = 20"""
        return [" ".join("%.2f,%.2f,%d" % (10 * g + 3 * math.sin(k / 4), 16 - 4 * math.cos(k / 4), 400 * g + 10 * k)
                         for k in range(26)) for g in range(n)]

    def read(self, c, n, field="normal", base="", how=()):
        self.assertEqual(c.ask("begin", "s", "en", field, "device:1", "")[2], "ok")
        c.ask("prior", "s", "2.5")
        strokes = self.ink(n)
        for q in strokes:
            c.ask("stroke", "s", q)
        c.ask("area", "s", "-5,5,60,25,0,0" + (",%s" % base if base else ""))
        r = c.ask("read", "s", "3", *how, "writing")[2:]
        c.ask("end", "s")
        return r

    def line(self, n):
        low = sorted(max(float(p.split(",")[1]) for p in q.split()) for q in self.ink(n))
        return "%.2f" % ((low[(n - 1) // 2] + low[n // 2]) / 2)

    def test_digits_take_the_line(self):
        c = self.model("0123456789")
        plain, lined = self.read(c, 2, how=("raw",)), self.read(c, 2, base=self.line(2), how=("raw",))
        self.assertNotEqual(plain, lined, "the line changes this ink's reading")
        text = self.read(c, 2)
        self.assertEqual(text, self.read(c, 2, base=self.line(2)))
        self.assertTrue(len(text[2]) >= 2 and text[2].isdigit(), text)
        # not for a number field or three glyphs
        self.assertNotEqual(self.read(c, 2, "number"), self.read(c, 2, "number", self.line(2)))
        self.assertNotEqual(self.read(c, 3), self.read(c, 3, base=self.line(3)))

    def test_letters_keep_their_reading(self):
        c = self.model("abcdefghij")
        self.assertNotEqual(self.read(c, 2), self.read(c, 2, base=self.line(2)))


class Lookalikes(unittest.TestCase):
    """the person's look-alikes (FR-019): a letter picked for a digit (or the reverse) often
    enough leans like O and 0, by the field; kept in the store, removed with the samples,
    never exported, never a writer's store's"""

    SHARED = set("OoIlG016")

    def setUp(self):
        self.env = Env()

    def tearDown(self):
        self.env.close()

    def first(self, c, s, field, *how):
        c.write_sample(s, field=field)
        r = parse_text(c.ask("read", "s", "3", *how))
        c.ask("end", "s")
        return r[0][0] if r else ""

    def ink_with_letter(self, c):
        """an ink whose first reading has a letter outside the shared look-alikes: the ink, its
        reading, that letter's place"""
        for s in INK:
            t = self.first(c, s, "-")
            for i, ch in enumerate(t):
                if ch.isalpha() and ch.isascii() and ch not in self.SHARED:
                    return s, t, i
        self.skipTest("no reading with a plain letter")

    def pick(self, c, s, text, field="normal"):
        c.write_sample(s, field=field)
        c.ask("read", "s", "3")
        r = c.ask("confirm", "s", "corrected", esc(text))
        c.ask("end", "s")
        return r

    def lines(self):
        f = self.env.store / "lookalikes"
        return [ln.split("\t") for ln in f.read_text().splitlines()] if f.exists() else []

    def test_recorded_and_removed(self):
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        s, t, i = self.ink_with_letter(c)
        r = self.pick(c, s, t[:i] + "7" + t[i + 1:])
        self.assertEqual(r[2], "ok", r)
        sid = r[3]
        self.assertEqual(self.lines(), [[sid, "org.example.keyboard", "%x" % ord(t[i]), "37"]])
        self.assertEqual(stat.S_IMODE((self.env.store / "lookalikes").stat().st_mode), 0o600)
        # a letter for another letter, a longer text, a prompted sample: no look-alike
        other = "b" if t[i] != "b" else "c"
        self.assertEqual(self.pick(c, s, t[:i] + other + t[i + 1:])[2], "ok")
        self.assertEqual(self.pick(c, s, t + "7")[2], "ok")
        c.write_sample(s)
        c.ask("confirm", "s", "prompted", esc(t[:i] + "7" + t[i + 1:]), "keep")
        c.ask("end", "s")
        self.assertEqual(len(self.lines()), 1)
        # another client's pick, then the samples go: their look-alikes with them
        c.ask("hello", "2", "org.example.notes")
        r2 = self.pick(c, s, t[:i] + "4" + t[i + 1:])
        self.assertEqual(r2[2], "ok", r2)
        c.close()
        self.assertEqual(len(self.lines()), 2)
        exp = self.env.dir / "export.jsonl"
        self.env.run("samples", "export", str(exp))
        for ln in exp.read_text().splitlines()[1:]:
            self.assertEqual(set(json.loads(ln)) - {"sample", "client", "confirmed", "source", "adaptation",
                                                    "preference"}, set())
        self.assertNotIn("lookalike", exp.read_text())
        self.env.run("samples", "delete", sid)
        self.assertEqual([ln[1] for ln in self.lines()], ["org.example.notes"])
        self.env.run("samples", "erase", "-c", "org.example.notes")
        self.assertEqual(self.lines(), [])
        self.assertFalse((self.env.store / "lookalikes").exists())

    def test_private_and_learning_off(self):
        """nothing is kept from a field that doesn't learn, nor with learning off"""
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        s, t, i = self.ink_with_letter(c)
        text = t[:i] + "7" + t[i + 1:]
        for field in ("number", "terminal", "email"):
            self.pick(c, s, text, field)
        c.close()
        self.assertEqual(self.lines(), [])
        self.env.run("learning", "off")
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        self.assertEqual(self.pick(c, s, text)[2:4], ["skip", "learning"])
        c.close()
        self.assertFalse(self.env.store.exists())

    def test_lean_by_field(self):
        """picked often enough, the pair leans like O and 0: in a field for numbers the letter
        gives way; in one for text, raw readings and a writer's store, nothing changes"""
        self.env.env["GLASSINE_HANDWRITING_LOOKALIKE"] = "0.000001"     # a lean the random model can't miss
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        s, t, i = self.ink_with_letter(c)
        letter = t[i]
        w = self.env.run("writer", "new").stdout.strip()
        before = {f: self.first(c, s, f) for f in ("number", "normal")}
        self.assertIn(letter, before["number"])
        for k in range(3):
            self.assertEqual(self.pick(c, s, t[:i] + "7" + t[i + 1:])[2], "ok")
            if k < 2:   # not yet the person's
                self.assertEqual(self.first(c, s, "number"), before["number"])
        after = self.first(c, s, "number")
        self.assertNotIn(letter, after)
        self.assertEqual(self.first(c, s, "normal"), before["normal"])
        self.assertIn(letter, self.first(c, s, "number", "raw"))
        c.close()
        g = self.env.start("--writer", w, "-i", "0")
        self.assertEqual(self.first(g, s, "number"), before["number"])
        g.close()


class ModelsSetting(unittest.TestCase):
    """the setting `models`: another set of base models installed beside the default one,
    taken at the next request; the environment's directory comes first"""

    def test_switch(self):
        env = Env(REAL)
        try:
            other = env.dir / "other"
            (other / "en").mkdir(parents=True)          # a set without English
            del env.env["GLASSINE_HANDWRITING_MODELS"]
            stroke = pts(INK[13]["strokes"][0])

            def recognize(c):
                return c.ask("recognize", "en", "normal", "em", "1", "", stroke)

            env.conf_set("handwriting.conf", f"models = {env.models}\n")
            c = env.start("-i", "0")
            c.ask("hello", "1", "org.example.test")
            self.assertEqual(recognize(c)[0], "recognize")
            env.conf_set("handwriting.conf", f"models = {other}\n")
            self.assertEqual(recognize(c)[2:], ["no-model"])
            env.conf_set("handwriting.conf", f"models = {env.models}\nmodels = relative/not/taken\n")
            self.assertEqual(recognize(c)[2:], ["no-model"])  # not a full path: the default directory
            env.conf_set("handwriting.conf", f"models = {env.models}\n")
            self.assertEqual(recognize(c)[0], "recognize")
            c.close()
            env.env["GLASSINE_HANDWRITING_MODELS"] = str(other)
            c = env.start("-i", "0")
            c.ask("hello", "1", "org.example.test")
            self.assertEqual(recognize(c)[2:], ["no-model"])  # the environment wins
            c.close()
        finally:
            env.close()

    def test_system_default(self):
        """/etc/glassine/handwriting.conf names the set when the person names none, or one that
        isn't there"""
        env = Env(REAL)
        try:
            def place(name):
                d = env.dir / name
                d.mkdir()
                return d
            mine, builtin, conf = place("mine"), place("builtin"), env.dir / "system.conf"
            (mine / "en").mkdir()                       # sets without a model
            del env.env["GLASSINE_HANDWRITING_MODELS"]
            env.env["GLASSINE_HANDWRITING_BUILTIN"] = str(builtin)
            env.env["GLASSINE_HANDWRITING_SYSTEM_CONF"] = str(conf)
            stroke = pts(INK[13]["strokes"][0])
            c = env.start("-i", "0")
            c.ask("hello", "1", "org.example.test")

            def reads():
                return c.ask("recognize", "en", "normal", "em", "1", "", stroke)[0] == "recognize"

            self.assertFalse(reads())                   # no system file: the built-in set, empty here
            conf.write_text(f"models = {env.models}\nlearning = off\n")
            self.assertTrue(reads())
            env.conf_set("handwriting.conf", f"models = {mine}\n")
            self.assertFalse(reads())                   # the person's own comes first
            env.conf_set("handwriting.conf", f"models = {env.dir}/removed\n")
            self.assertTrue(reads())                    # not there: the system's
            conf.write_text(f"models = {env.dir}/removed\n")
            self.assertFalse(reads())                   # neither there: the built-in set
            c.close()
        finally:
            env.close()

class Adaptation(unittest.TestCase):
    ARGS = ["-f", "--min-train", "20", "--min-held", "5", "--epochs", "20", "--lr", "1e-2"]

    def setUp(self):
        self.env = Env()
        self.rng = random.Random(3)

    def tearDown(self):
        self.env.close()

    def teach(self, n):
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        for i in range(n):
            ch = "olxz"[i % 4]
            c.ask("begin", "s", "en", "normal", "device:10", "")
            for q in shapes(ch, self.rng):
                c.ask("stroke", "s", q)
            self.assertEqual(c.ask("confirm", "s", "picked", ch)[2], "ok")
        c.close()

    def test_a_sample_over_two_lines_teaches_line_by_line(self):
        """spec 001 FR-002a: a sample written over two lines is two items, each with the part of the
        text its strokes were written for; a sample on one line is one"""
        lines = Lines.stacked(Lines, ["quick", "jumps"])
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.samples")
        c.write_sample({"lang": "en", "strokes": [q for ln in lines for q in ln]})
        self.assertEqual(c.ask("confirm", "s", "prompted", "quick jumps", "keep")[2], "ok")
        c.write_sample(INK[3], session="t")
        self.assertEqual(c.ask("confirm", "t", "prompted", "quick", "keep")[2], "ok")
        c.close()
        # a random model's alignment puts a character over both lines: the characters' strokes by hand
        exp = self.env.dir / "two-lines.jsonl"
        self.env.run("samples", "export", str(exp))
        rows = [json.loads(x) for x in exp.read_text().splitlines()]
        for r in rows[1:]:
            smp = r["sample"]
            if smp["text"] == "quick jumps":
                n1 = len(lines[0])
                smp["spans"] = [[0], [1], [2, 3], [4, 5], list(range(6, n1)), [], [n1], [n1 + 1], [n1 + 2, n1 + 3],
                                [n1 + 4], list(range(n1 + 5, len(smp["strokes"])))]
        exp.write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.env.run("samples", "erase")
        self.env.run("samples", "import", str(exp))
        out = self.env.run("adapt", "-f", "--progress", "--min-train", "1", "--min-held", "1", "--epochs", "1", check=False)
        out = out.stdout + out.stderr
        plan = [x.split("\t") for x in out.splitlines() if x.startswith("plan\t")]
        self.assertEqual(len(plan), 1, out)
        self.assertEqual(int(plan[0][1]) + int(plan[0][2]), 3, plan)     # two lines and one line

    def test_kept_then_rejected(self):
        cur = self.env.store / "adaptation" / "en" / "current"
        prev = self.env.store / "adaptation" / "en" / "previous"
        self.teach(150)
        out = self.env.run("adapt", *self.ARGS).stdout
        self.assertIn("kept", out)
        self.assertNotIn("not kept", out)
        good = cur.read_bytes()
        show = self.env.run("adaptation", "show").stdout.splitlines()
        self.assertTrue(show[0].startswith("current\t") and show[1] == "previous\tnone", show)
        cer_before, cer_after = map(float, show[0].split("\t")[4:6])
        self.assertLess(cer_after, cer_before)
        self.assertLess(cer_after, 0.5)
        # nothing new: not run again unless forced
        self.assertIn("nothing new", self.env.run("adapt", *self.ARGS[1:]).stdout)
        # an adaptation that reads the held-back samples worse (here: a learning rate that
        # wrecks it) is not used, and the one in use stays as it was
        self.teach(40)
        out = self.env.run("adapt", "-f", "--min-train", "20", "--min-held", "5", "--epochs", "5", "--lr", "50").stdout
        self.assertIn("not kept", out)
        self.assertEqual(cur.read_bytes(), good)
        self.assertFalse(prev.exists())
        log = (self.env.store / "adaptation" / "en" / "log").read_text().split("\n")
        self.assertEqual([x.split(" ")[1] for x in log if x], ["kept", "rejected"])
        self.assertEqual(stat.S_IMODE(cur.stat().st_mode), 0o600)
        self.env.run("samples", "erase")
        self.assertFalse(cur.exists())

    def gate_fields(self):
        """the keep rule's tail of the newest log line: (words of what decided, text in use, text new,
        single characters in use, single characters new)"""
        last = [x for x in (self.env.store / "adaptation" / "en" / "log").read_text().split("\n") if x][-1].split(" ")
        g = last.index("gate")
        lone = last.index("lone")
        return last[g + 1:last.index("text")], *map(float, last[last.index("text") + 1:last.index("text") + 3]), *map(float, last[lone + 1:lone + 3])

    def test_starts_from_the_head_in_use_and_keeps_best(self):
        """a new head starts from the head in use (a tiny step leaves it as it was; from the
        base it would be the base's error again); the first kept head is also `best`; with too few
        held-back characters of a kind the plain rule decides"""
        cur = self.env.store / "adaptation" / "en" / "current"
        best = self.env.store / "adaptation" / "en" / "best"
        self.teach(150)
        self.assertIn("kept", self.env.run("adapt", *self.ARGS).stdout)
        self.assertEqual(best.read_bytes(), cur.read_bytes())
        why, tuse, tnew, luse, lnew = self.gate_fields()
        self.assertEqual(why, ["plain", "ok"])
        self.assertLess(lnew, 0.5)
        self.teach(40)
        self.env.run("adapt", "-f", "--min-train", "20", "--min-held", "5", "--epochs", "2", "--lr", "1e-9")
        why, tuse, tnew, luse, lnew = self.gate_fields()
        self.assertEqual(why, ["plain", "no-gain"])
        self.assertAlmostEqual(luse, lnew, places=3)        # from the head in use, not from the base
        self.assertLess(luse, 0.5)

    def test_keep_rule_parts(self):
        """with enough held-back text and single characters the rule judges them apart (spec 001
        FR-009); here the counts that make a part judged are lowered"""
        self.env.env["GLASSINE_HANDWRITING_KEEP_MIN"] = "5,5,5"
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        for i in range(160):
            two = i % 2
            c.ask("begin", "s", "en", "normal", "device:10", "")
            word = "ol" if two else "xz"[i // 2 % 2]
            for ch in word:
                for q in shapes(ch, self.rng):
                    c.ask("stroke", "s", q)
            self.assertEqual(c.ask("confirm", "s", "prompted", word, "keep")[2], "ok")
        c.close()
        out = self.env.run("adapt", *self.ARGS, check=False)
        self.assertEqual(out.returncode, 0, out.stderr)
        why, tuse, tnew, luse, lnew = self.gate_fields()
        self.assertEqual(why[0], "rule", why)
        self.assertLessEqual(tnew, 1.0)

    def test_calibrated(self):
        """a new head carries its temperature (gha byte 52, FR-022); one made before
        calibration gets one at the next run with nothing new, nothing else in it changed;
        readings change with it, fits don't"""
        import struct
        cur = self.env.store / "adaptation" / "en" / "current"
        self.teach(150)
        self.assertIn("kept", self.env.run("adapt", *self.ARGS).stdout)
        good = cur.read_bytes()
        t = struct.unpack_from("<f", good, 52)[0]
        self.assertTrue(0.5 <= t <= 4, t)
        # as an older version wrote it: no temperature
        old = good[:52] + b"\0\0\0\0" + good[56:]
        cur.write_bytes(old)
        self.env.run("adaptation", "show")
        out = self.env.run("adapt", *self.ARGS[1:]).stdout
        self.assertIn("nothing new", out)
        now = cur.read_bytes()
        self.assertEqual(now[:52] + now[56:], good[:52] + good[56:], "only the temperature written")
        self.assertAlmostEqual(struct.unpack_from("<f", now, 52)[0], t, places=5)
        self.assertNotIn("calibrated", self.env.run("adapt", *self.ARGS[1:]).stdout)   # once
        # readings at another temperature; the prompted fit stays the ink's own
        reads = {}
        for temp in ("off", "3"):
            self.env.env["GLASSINE_HANDWRITING_CALIB"] = temp
            c = self.env.start("-i", "0")
            c.ask("begin", "s", "en", "normal", "device:10", "")
            for q in shapes("x", random.Random(5)):
                c.ask("stroke", "s", q)
            reads[temp] = (parse_text(c.ask("read", "s", "3")), c.ask("align", "s", "x")[2:])
            c.close()
        self.env.env.pop("GLASSINE_HANDWRITING_CALIB")
        self.assertNotEqual([x[1] for x in reads["off"][0]], [x[1] for x in reads["3"][0]], "scores calibrated")
        self.assertEqual(reads["off"][1], reads["3"][1], "the fit is the ink's own")

    def test_previous_and_revert(self):
        cur = self.env.store / "adaptation" / "en" / "current"
        prev = self.env.store / "adaptation" / "en" / "previous"
        self.teach(120)
        out = self.env.run("adapt", "-f", "--min-train", "20", "--min-held", "5", "--epochs", "16", "--lr", "1e-2").stdout
        self.assertNotIn("not kept", out)
        first = cur.read_bytes()
        self.teach(20)
        out = self.env.run("adapt", "-f", "--min-train", "20", "--min-held", "5", "--epochs", "40", "--lr", "1e-2").stdout
        self.assertNotIn("not kept", out)
        self.assertEqual(prev.read_bytes(), first)
        second = cur.read_bytes()
        self.env.run("adaptation", "revert")
        self.assertEqual((cur.read_bytes(), prev.read_bytes()), (first, second))

    def test_models_setting_keeps_its_own(self):
        """with the setting `models` on another set, an adaptation goes to adaptation/en@NAME:
        the default set's head stays and is used again when the setting goes back"""
        ad = self.env.store / "adaptation"
        self.teach(120)
        self.assertNotIn("not kept", self.env.run("adapt", *self.ARGS).stdout)
        first = (ad / "en" / "current").read_bytes()
        trial = self.env.dir / "handwriting-trial"
        shutil.copytree(self.env.models, trial)
        del self.env.env["GLASSINE_HANDWRITING_MODELS"]
        self.env.conf_set("handwriting.conf", f"models = {trial}/\n")
        self.assertEqual(self.env.run("adaptation", "show").stdout.splitlines()[0], "current\tnone")
        self.teach(20)
        self.assertNotIn("not kept", self.env.run("adapt", *self.ARGS).stdout)
        self.assertTrue((ad / "en@handwriting-trial" / "current").exists())
        self.assertEqual((ad / "en" / "current").read_bytes(), first)
        self.assertFalse((ad / "en" / "previous").exists())
        self.env.conf_set("handwriting.conf", "")
        self.env.env["GLASSINE_HANDWRITING_MODELS"] = str(self.env.models)
        self.assertTrue(self.env.run("adaptation", "show").stdout.startswith("current\t1"))

    def test_conditions(self):
        self.teach(20)
        self.env.charging(False)
        self.assertIn("waiting", self.env.run("adapt", "--min-train", "20", "--min-held", "5").stdout)
        self.env.charging(True)
        (self.env.dir / "load").write_text("3.5 2.0 1.0 1/100 1\n")
        self.assertIn("waiting", self.env.run("adapt", "--min-train", "20", "--min-held", "5").stdout)
        (self.env.dir / "load").write_text("0.1 0.1 0.1 1/100 1\n")
        self.assertIn("too few", self.env.run("adapt", "-f").stdout)
        self.env.conf_set("predict.conf", "learning = off\n")
        self.assertIn("learning is off", self.env.run("adapt", "-f").stdout)
        self.assertFalse((self.env.store / "adaptation" / "en" / "current").exists())

    def test_trained_until(self):
        """samples confirmed before the base model's training data ended are left out of an
        adaptation: not learned from, not held back, not in the plan"""
        ghm = self.env.models / "en" / "recognizer.ghm"
        raw = bytearray(ghm.read_bytes())

        def until(t):
            raw[48:56] = int(t).to_bytes(8, "little")
            ghm.write_bytes(raw)
        self.teach(60)
        until(time.time() + 3600)
        out = self.env.run("adapt", *self.ARGS).stdout
        self.assertIn("too few samples (0 to learn from, 0 held back", out)
        plan = self.env.run("adapt", "--plan", "--min-train", "20", "--min-held", "5").stdout.split("\t")
        self.assertEqual(plan[1:3], ["0", "0"])
        until(1)  # long before them: all count again
        out = self.env.run("adapt", *self.ARGS).stdout
        self.assertNotIn("too few", out)

    def test_requested_with_progress(self):
        """asked for in a client (spec 002): charging is enough, the plan and progress come as
        lines, the result has the held-back errors before and after"""
        self.teach(100)
        plan = self.env.run("adapt", "--plan", "--min-train", "20", "--min-held", "5").stdout.split("\t")
        self.assertEqual(plan[0], "plan")
        train, held, fresh = map(int, plan[1:4])
        self.assertEqual((train + held, fresh), (100, 100))
        self.assertEqual(plan[4:], ["20", "5", "charging\n"])
        (self.env.dir / "load").write_text("3.5 2.0 1.0 1/100 1\n")      # busy: requested runs anyway
        self.env.charging(False)
        self.assertEqual(self.env.run("adapt", "-r", "--progress").stdout, "skip\tcharging\n")
        self.assertEqual(self.env.run("charging").stdout, "battery\n")
        self.env.charging(True)
        self.assertEqual(self.env.run("charging").stdout, "charging\n")
        out = self.env.run("adapt", "-r", "--progress", "--min-train", "20", "--min-held", "5", "--epochs", "20",
                           "--lr", "1e-2").stdout.splitlines()
        self.assertEqual(out[0].split("\t")[0], "plan")
        self.assertEqual([x for x in out if x.startswith("epoch")][-1], "epoch\t20\t20")
        res = out[-1].split("\t")
        self.assertEqual(res[0:2], ["result", "kept"])
        self.assertLess(float(res[3]), float(res[2]))
        self.assertEqual(int(res[4]) + int(res[5]), 100)
        plan = self.env.run("adapt", "--plan").stdout.split("\t")
        self.assertEqual(plan[3], "0")                       # nothing since
        # a deletion is not "new", but it is a change
        sid = self.env.run("samples", "list").stdout.split("\t")[0]
        self.env.run("samples", "delete", sid)
        self.assertEqual(self.env.run("adapt", "--plan").stdout.split("\t")[3], "0")
        self.teach(3)
        self.assertEqual(self.env.run("adapt", "--plan").stdout.split("\t")[3], "3")

    def test_erase_during_adaptation(self):
        """an adaptation that started before an erase never writes what it learned"""
        self.teach(150)
        p = subprocess.Popen([str(BIN), "adapt", "-f", "--min-train", "20", "--min-held", "5", "--epochs", "400"],
                             env=self.env.env, stdout=subprocess.PIPE, text=True)
        time.sleep(1.0)
        self.env.run("samples", "erase")
        out, _ = p.communicate(timeout=300)
        self.assertIn("erased meanwhile", out)
        self.assertFalse((self.env.store / "adaptation").exists())


class AdaptationLayer(unittest.TestCase):
    """The adaptation belongs to the base model (docs/recognizer.md, Adaptation): a model-7-like set
    (the base model in en/, de/ a link to a directory with a character model only) adapts through
    either language, from the samples of both, into adaptation/en/."""

    ARGS = ["-f", "--min-train", "20", "--min-held", "5", "--epochs", "20", "--lr", "1e-2"]

    def setUp(self):
        self.env = Env(None)
        self.addCleanup(self.env.close)
        wide = ast_chars() + "äöüß"
        subprocess.run([sys.executable, str(HERE / "mkmodel.py"), str(self.env.models / "en" / "recognizer.ghm"),
                        "--charset", wide], check=True)
        self.env.chars(["hello world"] * 20, charset=ast_chars())
        shared = self.env.dir / "layers" / "de"
        shared.mkdir(parents=True)
        (self.env.models / "de").symlink_to(shared)
        self.env.chars(["hallo welt"] * 20, lang="de", charset=wide)
        self.rng = random.Random(4)

    def teach(self, lang, n):
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        for i in range(n):
            ch = "olxz"[i % 4]
            self.assertEqual(c.ask("begin", "s", lang, "normal", "device:10", "")[2], "ok")
            for q in shapes(ch, self.rng):
                c.ask("stroke", "s", q)
            self.assertEqual(c.ask("confirm", "s", "picked", ch)[2], "ok")
        c.close()

    def plan(self, lang):
        return self.env.run("adapt", "--plan", "-l", lang).stdout.split("\t")

    def test_layer_adapts_the_base_model(self):
        ad = self.env.store / "adaptation"
        self.teach("de", 120)
        self.assertEqual(self.plan("de")[1:3], self.plan("en")[1:3])
        self.assertGreater(int(self.plan("de")[1]), 0)
        out = self.env.run("adapt", "-l", "de", *self.ARGS).stdout
        self.assertIn("kept", out)
        self.assertTrue((ad / "en" / "current").exists())
        self.assertFalse((ad / "de").exists())
        show = self.env.run("adaptation", "show", "-l", "de").stdout
        self.assertEqual(show, self.env.run("adaptation", "show").stdout)
        self.assertTrue(show.startswith("current\t") and "none" not in show.splitlines()[0], show)
        # progress runs say the same; nothing new on the second run, through either language
        r = self.env.run("adapt", "-l", "de", "--progress", "--min-train", "20", "--min-held", "5")
        self.assertIn("skip\tnothing-new", r.stdout)
        self.assertIn("skip\tnothing-new", self.env.run("adapt", "-l", "en", "--progress", "--min-train", "20",
                                                       "--min-held", "5").stdout)

    def test_both_languages_learn_into_one_head(self):
        self.teach("en", 60)
        en_only = int(self.plan("en")[1])
        self.teach("de", 60)
        self.assertGreater(int(self.plan("en")[1]), en_only)
        self.assertEqual(self.plan("en")[1:4], self.plan("de")[1:4])
        self.assertIn("kept", self.env.run("adapt", "-l", "en", *self.ARGS).stdout)
        cur = self.env.run("adaptation", "show").stdout.splitlines()[0].split("\t")
        self.assertEqual(int(cur[2]) + int(cur[3]), int(self.plan("en")[1]) + int(self.plan("en")[2]))

    def test_failures_say_why(self):
        self.teach("de", 10)
        # no base model reads a language without a character model: a reason, exit 1, also with --progress
        for args in (("adapt", "-f", "-l", "fr"), ("adapt", "-f", "--progress", "-l", "fr")):
            p = self.env.run(*args, check=False)
            self.assertEqual(p.returncode, 1, args)
            self.assertIn("no base model", p.stderr, args)
        # a base model that can't write the layer's letters: German is no layer of it
        narrow = self.env.dir / "narrow"
        shutil.copytree(self.env.models, narrow, symlinks=True)
        subprocess.run([sys.executable, str(HERE / "mkmodel.py"), str(narrow / "en" / "recognizer.ghm")], check=True)
        self.env.env["GLASSINE_HANDWRITING_MODELS"] = str(narrow)
        p = self.env.run("adapt", "-f", "--progress", "-l", "de", check=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("no base model", p.stderr)


class ReferenceHeight(unittest.TestCase):
    """a model that reads the ink scaled by a reference height (ghm version 2, FR-018): it
    reads, its readings follow the ink's size (a version 1 model's don't), and it adapts"""

    def scores(self, ref, scale, area=None, size=None, units="em", prior=None, ink=None, model_scale=None):
        env = Env(ref=ref, scale=model_scale)
        try:
            if size:
                env.env["GLASSINE_HANDWRITING_SIZE"] = size
            c = env.start("-i", "0")
            c.ask("hello", "1", "org.example.keyboard")
            out = []
            for s in ink or INK[:6]:
                c.ask("begin", "s", "en", "normal", units, "")
                if prior is not None:
                    self.assertEqual(c.ask("prior", "s", prior)[2:], ["ok"])
                if area:
                    self.assertEqual(c.ask("area", "s", area)[2:], ["ok"])
                for q in s["strokes"]:
                    c.ask("stroke", "s", pts([(p[0] * scale, p[1] * scale, p[2]) for p in q]))
                r = parse_text(c.ask("read", "s", "1", "raw"))
                c.ask("end", "s")
                out.append(r[0][1] if r else None)
            c.close()
            return out
        finally:
            env.close()

    def test_size_is_read(self):
        # version 1: the ink's own height, so the same ink twice as big reads the same
        self.assertEqual(self.scores(False, 1), self.scores(False, 2))
        one, two = self.scores(True, 1), self.scores(True, 2)
        self.assertTrue(all(x is not None for x in one))
        self.assertNotEqual(one, two)
        # the same reference and ink: the same reading
        self.assertEqual(one, self.scores(True, 1))
        # the person's letters replace the line's guess, and with them the reading
        self.assertNotEqual(one, self.scores(True, 1, size="0.05,0.12"))
        # the reference for the model alone, no weighing: still read at that size
        self.assertEqual(self.scores(True, 1, size="noweigh"), self.scores(True, 1, size="noweigh"))
        self.assertEqual(self.scores(True, 1, size="0.05,0.12"), self.scores(True, 1, size="0.05,0.12,noweigh"))
        # weighing a version 2 model is asked for only
        self.assertTrue(all(x is not None for x in self.scores(True, 1, size="0.05,0.12,weigh")))
        # the guide line the ink sits on moves its height
        self.assertNotEqual(self.scores(True, 1, area="-5,-5,10,10,1,0,0.62"),
                            self.scores(True, 1, area="-5,-5,10,10,1,0,0.2"))

    def test_prior(self):
        """the size prior (contract 1.6): the reference when neither the person's letters in
        the session's units nor an area line give one"""
        dev = dict(units="device")
        none = self.scores(True, 1, **dev)
        small, big = self.scores(True, 1, prior="0.08", **dev), self.scores(True, 1, prior="0.3", **dev)
        self.assertTrue(all(x is not None for x in small))
        # a prior far below the writing (more than four times as high) says nothing of it: it
        # is read as without one; a prior it fits is its reference
        self.assertEqual(small, none)
        self.assertNotEqual(big, none)
        # a line whose small letters can be measured (ten humps of 0.4, a little jitter) is
        # read at their height, whatever the prior
        rng = random.Random(5)
        hump = [[i * 0.05, 0.4 * abs(math.sin(i * math.pi / 20)) + rng.uniform(-0.004, 0.004), i * 5]
                for i in range(200)]
        line = [dict(INK[0], strokes=[hump])]
        a, b, n = (self.scores(True, 1, prior=p, units="device", ink=line) for p in ("0.05", "0.3", None))
        self.assertEqual(a, b)
        self.assertNotEqual(a, n)
        # a lone character can't be measured: a prior it fits is its reference, one far below
        # it (the character more than twice as high) is none
        lone = [dict(r, strokes=r["strokes"][:1]) for r in INK[:6]]
        fits, below, free = (self.scores(True, 1, prior=p, units="device", ink=lone) for p in ("0.5", "0.05", None))
        self.assertEqual(below, free)
        self.assertNotEqual(fits, free)
        # an area without a line keeps the prior; a ruled line replaces it
        self.assertEqual(self.scores(True, 1, prior="0.3", area="-5,-5,10,10,0,0", **dev), big)
        self.assertEqual(self.scores(True, 1, prior="0.3", area="-5,-5,10,10,1,0", **dev),
                         self.scores(True, 1, area="-5,-5,10,10,1,0", **dev))
        # the person's letters in the session's units replace it
        self.assertEqual(self.scores(True, 1, prior="0.3", size="0.05,0.12", **dev),
                         self.scores(True, 1, prior="0.08", size="0.05,0.12", **dev))
        env = Env()
        try:
            c = env.start("-i", "0")
            c.ask("hello", "1", "org.example.keyboard")
            c.ask("begin", "s", "en", "normal", "device", "")
            for bad in ("-1", "x", "nan", ""):
                self.assertEqual(c.ask("prior", "s", bad)[2:], ["bad-prior"])
            self.assertEqual(c.ask("prior", "nope", "1")[2:], ["unknown-session"])
            c.close()
        finally:
            env.close()

    def test_adapts(self):
        env = Env(ref=True)
        try:
            rng = random.Random(3)
            c = env.start("-i", "0")
            c.ask("hello", "1", "org.example.keyboard")
            for i in range(150):
                ch = "olxz"[i % 4]
                c.ask("begin", "s", "en", "normal", "device:10", "")
                for q in shapes(ch, rng):
                    c.ask("stroke", "s", q)
                self.assertEqual(c.ask("confirm", "s", "picked", ch)[2], "ok")
            c.close()
            out = env.run("adapt", *Adaptation.ARGS).stdout
            self.assertIn("kept", out)
            self.assertTrue((env.store / "adaptation" / "en" / "current").exists())
        finally:
            env.close()


class LoneBaseline(unittest.TestCase):
    """a lone character with no guide line (a version 2 model): its baseline is its ink's bottom
    (the models are trained so), not the median of its ink; ink tall enough for a descender
    letter is also read with the baseline 0.8 heights above its bottom and the likelier reading
    stays; a ruled or guided area and writing of several glyphs are unchanged"""

    H = 0.2     # em units without an area: the reference height

    def ink(self, tall, n=1, gap=0.5):
        """n circles (0.2 high; the first with a stem down to 0.4 when tall), y down, the
        ink's bottom at 0.4 when tall else 0.2"""
        out = []
        for g in range(n):
            x0 = g * gap
            circle = [(x0 + 0.1 + 0.1 * math.cos(a * math.pi / 12), 0.1 + 0.1 * math.sin(a * math.pi / 12), a * 0.01) for a in range(25)]
            out.append(dict(INK[0], strokes=[circle] + ([[(x0 + 0.2, 0.1 + 0.1 * i, 0.5 + 0.01 * i) for i in range(4)]] if tall and g == 0 else [])))
        return out

    def sc(self, ink, area=None):
        return ReferenceHeight.scores(self, True, 1, area=area, ink=ink, model_scale=4)

    def test_short_lone_sits_on_its_bottom(self):
        ink = self.ink(False)
        bottom, median = 0.2, 0.1
        none = self.sc(ink)
        # the bottom as a guide line gives the same run; the median (the old rule) does not
        self.assertEqual(none, self.sc(ink, "-5,-5,10,10,0,0,%g" % bottom))
        self.assertNotEqual(none, self.sc(ink, "-5,-5,10,10,0,0,%g" % median))

    def test_tall_lone_takes_the_likelier_of_two(self):
        ink = self.ink(True)
        bottom, median = 0.4, 0.2
        got = self.sc(ink)[0]
        on_bottom = self.sc(ink, "-5,-5,10,10,0,0,%g" % bottom)[0]
        dropped = self.sc(ink, "-5,-5,10,10,0,0,%g" % (bottom - 0.8 * self.H))[0]
        self.assertNotEqual(on_bottom, dropped)
        self.assertIn(got, (on_bottom, dropped))
        self.assertEqual(got, max(on_bottom, dropped))
        self.assertNotEqual(got, self.sc(ink, "-5,-5,10,10,0,0,%g" % median)[0])

    def test_guided_and_several_glyphs_unchanged(self):
        # a ruled line still decides (the lone rule is for no guide)
        ink = self.ink(True)
        self.assertNotEqual(self.sc(ink), self.sc(ink, "-5,-5,10,10,1,0,0.4"))
        # two glyphs: the median of the ink, as before
        two = self.ink(True, n=2)
        ys = sorted(p[1] for i in two for q in i["strokes"] for p in q)
        # (the two circles are one sample's strokes)
        two = [dict(INK[0], strokes=[q for i in two for q in i["strokes"]])]
        ys = sorted(p[1] for q in two[0]["strokes"] for p in q)
        n = len(ys)
        med = ys[n // 2] if n % 2 else (ys[n // 2 - 1] + ys[n // 2]) / 2
        self.assertEqual(self.sc(two), self.sc(two, "-5,-5,10,10,0,0,%g" % med))


class Serving(unittest.TestCase):
    def setUp(self):
        self.env = Env()

    def tearDown(self):
        self.env.close()

    def test_idle_exit_and_background_adaptation(self):
        """stops after the idle time; the client sees the end at once while the adaptation
        runs on, detached"""
        rng = random.Random(5)
        c = self.env.start("-i", "0")
        c.ask("hello", "1", "org.example.keyboard")
        for i in range(60):
            c.ask("begin", "s", "en", "normal", "device:10", "")
            for q in shapes("olxz"[i % 4], rng):
                c.ask("stroke", "s", q)
            c.ask("confirm", "s", "picked", "olxz"[i % 4])
        c.close()
        t = time.time()
        p = subprocess.Popen([str(BIN), "-i", "1"], env=self.env.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True)
        p.stdin.write("hello\th\t1\n")
        p.stdin.flush()
        self.assertEqual(p.stdout.readline(), "hello\th\t1\n")
        self.assertEqual(p.stdout.read(), "")     # EOF: it stopped, and nothing holds the pipe
        self.assertLess(time.time() - t, 10)
        self.assertEqual(p.wait(timeout=10), 0)
        p.stdin.close()
        p.stdout.close()
        state = self.env.store / "adaptation" / "en" / "state"
        for _ in range(200):
            if state.exists():
                break
            time.sleep(0.1)
        self.assertTrue(state.exists(), "the background adaptation ran")

    def test_signals(self):
        c = self.env.start("-i", "0")
        c.ask("hello", "1")
        c.p.send_signal(signal.SIGTERM)
        self.assertEqual(c.p.wait(timeout=10), 0)


class WriterStores(unittest.TestCase):
    """guest writers' stores (spec 001 FR-021, spec 002 FR-016, FR-023, FR-024; contract 1.3):
    beside the person's store, named only by --writer, refused for what a writer's store
    doesn't do, removed whole"""

    def setUp(self):
        self.env = Env()
        self.env.env["GLASSINE_HANDWRITING_FIT_OK"] = "0"

    def tearDown(self):
        self.env.close()

    @property
    def writers(self):
        return self.env.data / "glassine" / "handwriting-writers"

    def new(self):
        w = self.env.run("writer", "new").stdout.strip()
        self.assertRegex(w, r"^[0-9a-f]{16}$")
        return w

    def keep(self, c, text="hello"):
        rng = random.Random(len(text))
        self.assertEqual(c.ask("begin", "s", "en", "normal", "device:4.0:200", "")[2], "ok")
        t = 1000
        for k in range(3):
            q = []
            for i in range(20):
                q.append(f"{rng.uniform(0, 300):.2f},{rng.uniform(0, 80):.2f},{t}")
                t += 5
            self.assertEqual(c.ask("stroke", "s", " ".join(q))[2], "ok")
        r = c.ask("confirm", "s", "prompted", text)
        self.assertEqual(r[2], "ok", r)
        return r[3]

    def stats(self, *pre):
        return dict(ln.split("\t", 1) for ln in self.env.run(*pre, "samples", "stats").stdout.splitlines()
                    if not ln.startswith("client"))

    def test_beside_the_persons_store(self):
        w = self.new()
        d = self.writers / w
        self.assertTrue(d.is_dir())
        self.assertEqual(d.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.writers.stat().st_mode & 0o777, 0o700)
        self.assertFalse(self.env.store.exists())               # making one makes nothing of the person's
        # the person's learning off: a writer's prompted samples are kept all the same
        self.env.conf_set("handwriting.conf", "learning = off\n")
        c = self.env.start("--writer", w, "-i", "0")
        c.ask("hello", "1", "org.example.samples")
        sid = self.keep(c)
        c.close()
        self.assertEqual(self.stats("--writer", w)["samples"], "1")
        self.assertEqual(self.stats()["samples"], "0")
        self.assertEqual(self.stats()["writers"], "1")
        self.assertNotIn("writers", self.stats("--writer", w))
        self.assertIn(sid, self.env.run("--writer", w, "samples", "list").stdout)
        self.assertNotIn(sid, self.env.run("samples", "list").stdout)
        for f in d.rglob("*"):
            self.assertEqual(f.stat().st_mode & 0o777, 0o700 if f.is_dir() else 0o600, f)
        lst = [ln.split("\t") for ln in self.env.run("writer", "list").stdout.splitlines()]
        self.assertEqual(lst, [[w, "1", "0"]])

    def test_erase_and_export_are_one_stores(self):
        a, b = self.new(), self.new()
        self.assertNotEqual(a, b)
        for w in (a, b, None):
            pre = ["--writer", w] if w else []
            c = self.env.start(*pre, "-i", "0")
            c.ask("hello", "1", "org.example.samples")
            self.keep(c, "water")
            c.close()
        self.env.run("samples", "erase")
        self.assertEqual(self.stats()["samples"], "0")
        self.assertEqual(self.stats("--writer", a)["samples"], "1")
        self.env.run("--writer", a, "samples", "erase")
        self.assertEqual(self.stats("--writer", a)["samples"], "0")
        self.assertEqual(self.stats("--writer", b)["samples"], "1")
        out = self.env.dir / "b.jsonl"
        self.env.run("--writer", b, "samples", "export", str(out))
        self.assertEqual(sum(1 for ln in out.read_text().splitlines() if '"sample"' in ln), 1)

    def test_own_contributor_number(self):
        a, b = self.new(), self.new()
        ids = []
        for pre in (["--writer", a], ["--writer", b], []):
            self.env.run(*pre, "donation", "start", "CC0-1.0")
            ids.append(self.env.run(*pre, "donation", "donor").stdout.strip())
        self.assertEqual(len(set(ids)), 3)
        self.assertNotIn(a, ids[0])
        self.env.run("--writer", a, "donation", "erase")
        self.assertEqual(self.env.run("--writer", a, "donation", "donor").stdout.strip(), ids[0])

    def test_refusals(self):
        w = self.new()
        for args in (["adapt"], ["adaptation"], ["letters", "build", "-r"], ["letters", "status"], ["font", "status"],
                     ["learning"], ["learning", "off"], ["samples", "import", str(self.env.dir / "x.jsonl")]):
            p = self.env.run("--writer", w, *args, check=False)
            self.assertEqual((p.returncode, p.stderr.strip()), (2, "writer-store"), args)
        c = self.env.start("--writer", w, "-i", "0")
        c.ask("hello", "1", "org.example.samples")
        self.assertEqual(c.ask("begin", "s", "en", "normal", "device:4.0:200", "")[2], "ok")
        self.assertEqual(c.ask("stroke", "s", "1,1,0 5,5,10")[2], "ok")
        self.assertEqual(c.ask("neaten", "s", "1")[2:], ["writer-store"])
        c.close()
        self.assertFalse((self.writers / w / "adaptation").exists())
        self.assertFalse((self.writers / w / "letters").exists())

    def test_unknown_and_removed(self):
        bad = "0123456789abcdef"
        p = self.env.run("--writer", bad, "samples", "stats", check=False)
        self.assertEqual((p.returncode, p.stderr.strip()), (1, "unknown-writer"))
        p = self.env.run("--writer", bad, "-i", "0", check=False, inp="hello\tr1\t1\n")
        self.assertEqual((p.returncode, p.stderr.strip(), p.stdout), (1, "unknown-writer", ""))
        self.assertFalse(self.writers.exists() and any(self.writers.iterdir()))
        self.assertEqual(self.env.run("writer", "remove", bad, check=False).returncode, 1)
        w = self.new()
        c = self.env.start("--writer", w, "-i", "0")
        c.ask("hello", "1", "org.example.samples")
        self.keep(c)
        self.assertEqual(self.env.run("writer", "remove", w).stdout.strip(), "removed")
        self.assertFalse((self.writers / w).exists())
        # its running process keeps nothing more and makes nothing again
        self.assertEqual(c.ask("begin", "s", "en", "normal", "device:4.0:200", "")[2:], ["unknown-writer"])
        self.assertEqual(c.ask("samples", "")[2:], ["unknown-writer"])
        c.close()
        self.assertEqual(list(self.writers.iterdir()), [])
        self.assertEqual(self.env.run("writer", "list").stdout, "")
        self.assertEqual(self.stats()["writers"], "0")

    def test_crashed_remove_is_finished(self):
        w = self.new()
        left = self.writers / (".removing-" + w)
        (self.writers / w).rename(left)
        (left / "samples.jsonl").write_text("{}\n")
        self.assertEqual(self.env.run("writer", "list").stdout, "")
        self.assertFalse(left.exists())

    def test_moved_in_by_hand(self):
        """a store kept elsewhere becomes a writer's store as docs/recognizer.md says, its
        samples and contributor number with it"""
        other = Env()
        try:
            other.env["GLASSINE_HANDWRITING_FIT_OK"] = "0"
            c = other.start("-i", "0")
            c.ask("hello", "1", "org.example.samples")
            sid = WriterStores.keep(self, c, "water")
            c.close()
            other.run("donation", "start", "CC-BY-4.0")
            donor = other.run("donation", "donor").stdout.strip()
            w = self.new()
            dst = self.writers / w
            for f in other.store.iterdir():
                if f.name in ("lock", "adaptation", "letters"):
                    continue
                if f.is_dir():
                    shutil.copytree(f, dst / f.name)
                else:
                    shutil.copy2(f, dst / f.name)
            for f in dst.rglob("*"):
                f.chmod(0o700 if f.is_dir() else 0o600)
        finally:
            other.close()
        self.assertEqual(self.env.run("writer", "list").stdout.split(), [w, "1", "0"])
        self.assertIn(sid, self.env.run("--writer", w, "samples", "list").stdout)
        self.assertEqual(self.env.run("--writer", w, "donation", "donor").stdout.strip(), donor)
        self.assertIn("licence\tCC-BY-4.0", self.env.run("--writer", w, "donation", "list").stdout)

    def test_idle_exit_never_adapts(self):
        w = self.new()
        c = self.env.start("--writer", w, "-i", "1")
        c.ask("hello", "1", "org.example.samples")
        for k in range(3):
            self.keep(c, f"word{k}")
        self.assertEqual(c.p.wait(timeout=20), 0)
        c.close()
        time.sleep(1)
        self.assertFalse((self.writers / w / "adaptation").exists())
        self.assertFalse((self.writers / w / "letters").exists())
        self.assertFalse(self.env.store.exists())


if __name__ == "__main__":
    unittest.main(verbosity=1)
