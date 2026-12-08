#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""check_model.py's comparison with the reads of the model before conversion (--reference):
a model whose reads match passes, a corrupted one (a weight block zeroed) fails, reads that
are not those of this ink fail. Random-weight models (mkmodel.py): their reads are nonsense, but
the same ones every time, which is what a reference holds.

    HW_BIN=./glassine-handwriting python3 tests/test_check_model.py
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
os.environ.setdefault("HW_BIN", str(HERE.parent / "glassine-handwriting"))
import check_model as cm  # noqa: E402

INK = HERE / "data" / "ink.jsonl"
N = len(INK.read_text().splitlines())


class Compare(unittest.TestCase):
    ref = {f"ink-{i}": "hello world" for i in range(30)}

    def test_same_reads_pass(self):
        fails, diff, e, n = cm.compare_reads(self.ref, dict(self.ref))
        self.assertEqual((fails, diff, e, n), ([], [], 0, 330))

    def test_a_character_here_and_there_passes(self):
        got = dict(self.ref, **{"ink-3": "hello worl", "ink-9": "hellx world"})
        fails, diff, e, n = cm.compare_reads(self.ref, got)
        self.assertEqual((fails, e, len(diff)), ([], 2, 2))

    def test_one_line_off_by_three_fails(self):
        got = dict(self.ref, **{"ink-3": "hello wo"})
        fails, _, e, _ = cm.compare_reads(self.ref, got)
        self.assertEqual(e, 3)
        self.assertEqual(len(fails), 1)
        self.assertIn("ink-3", fails[0])

    def test_many_small_differences_fail_in_aggregate(self):
        got = dict(self.ref)
        for i in range(8):                      # 8 of 330 characters, none by more than 1
            got[f"ink-{i}"] = "hello worlx"
        fails, _, e, n = cm.compare_reads(self.ref, got)
        self.assertEqual((e, n), (8, 330))
        self.assertEqual(len(fails), 1)
        self.assertIn("2%", fails[0])

    def test_other_ink_fails(self):
        fails, *_ = cm.compare_reads(self.ref, {"ink-0": "x"})
        self.assertEqual(len(fails), 1)
        self.assertIn("not those of this ink", fails[0])

    def test_empty_reference_fails(self):
        fails, *_ = cm.compare_reads({"ink-0": ""}, {"ink-0": ""})
        self.assertEqual(fails, ["the reference reads are empty"])

    def test_reference_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "r.jsonl"
            p.write_text('{"id": "ink-0", "read": "a"}\n\n{"id": "line-0", "read": ""}\n')
            self.assertEqual(cm.load_reference(p), {"ink-0": "a", "line-0": ""})
            p.write_text('{"id": "ink-0", "read": "a"}\n{"id": "ink-0", "read": "b"}\n')
            with self.assertRaises(SystemExit):
                cm.load_reference(p)
            p.write_text('{"id": "ink-0"}\n')
            with self.assertRaises(SystemExit):
                cm.load_reference(p)


class Converted(unittest.TestCase):
    """the engine's reads of a model against the same model's own reads (the reference), and
    against the model with a weight block zeroed"""

    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp(prefix="hw-checkmodel-"))
        cls.ghm = cls.dir / "en" / "recognizer.ghm"
        cls.ghm.parent.mkdir()
        subprocess.run([sys.executable, str(HERE / "mkmodel.py"), str(cls.ghm), "--ref", "--scale", "2"], check=True)
        cls.env = dict(os.environ, GLASSINE_HANDWRITING_SIZE="0.3,0.6")
        cls.ref = cls.reads(cls.dir)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, ignore_errors=True)

    @classmethod
    def reads(cls, models):
        reads, _ = cm.read_file(models, cls.env, INK, N, greedy=True)
        return {f"ink-{i}": t for i, t in enumerate(reads)}

    def corrupted(self):
        """the model with its last convolution-to-LSTM input block zeroed"""
        raw = bytearray(self.ghm.read_bytes())
        h = struct.unpack("<15I", raw[4:64])
        nfeat, c1, conv, strided, k, hid, layers, ncls, ncs = h[2], h[3], h[4], h[5], h[6], h[7], h[8], h[9], h[10]
        off = 64 + (ncs + 3) // 4 * 4
        skip = nfeat + c1 * nfeat * k + c1 + (conv * c1 * k + conv) + (strided - 1) * (conv * conv * k + conv)
        n = 4 * hid * conv                      # the first LSTM layer's input weights, one direction
        bad = self.dir / "bad"
        (bad / "en").mkdir(parents=True, exist_ok=True)
        raw[off + 4 * skip:off + 4 * (skip + n)] = bytes(4 * n)
        (bad / "en" / "recognizer.ghm").write_bytes(raw)
        return bad

    def test_the_model_matches_its_own_reads(self):
        self.assertTrue(any(self.ref.values()))
        fails, diff, e, n = cm.compare_reads(self.ref, self.reads(self.dir))
        self.assertEqual((fails, diff, e), ([], [], 0))
        self.assertGreater(n, 0)

    def test_a_zeroed_weight_block_fails(self):
        fails, diff, e, n = cm.compare_reads(self.ref, self.reads(self.corrupted()))
        self.assertTrue(fails, "a model with a block zeroed passed")
        self.assertGreater(e, 0.02 * n)


if __name__ == "__main__":
    unittest.main()
