#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""How steady the hand is across the words of a generated line (docs/generator.md, "A steady hand").

Reads the traces `glassine-handwriting generate --qtrace` wrote (one per line of text) and measures, per line, the
spread across its words of the x-height (the letter body's height) and of the slant, both the way the engine measures
ink (genqref.xh_base, genqref.slant_of; words with too little ink to measure are left out):

    python3 tests/steady.py TEXTS.txt DIR [DIR ...]

TEXTS.txt holds one text per line; DIR holds `t<line>-s<seed>.json` (line numbers from 1). Prints per DIR the mean over
lines of the relative spread of the x-height (std / mean), the mean spread of the slant (std of dx/dy), the mean
largest word-to-median deviation of the x-height (percent), and how many lines were measured. It holds no ink and
no text of its own."""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "train" / "src"))
from glassine_train import genqref  # noqa: E402


def line_spread(T, text):
    """-> dict of the line's xh_cv, slant_sd, xh_max (largest |word / median - 1|), n_xh, n_slant"""
    fin = T["final"]
    m = genqref.word_measures(fin["x"], fin["y"], fin["end"], fin["ch"], text)
    xs = np.array([a for a, b in m if a is not None])
    sl = np.array([b for a, b in m if b is not None])
    r = {"n_xh": len(xs), "n_slant": len(sl), "xh_cv": None, "xh_max": None, "slant_sd": None}
    if len(xs) >= 3:
        r["xh_cv"] = float(xs.std() / xs.mean())
        r["xh_max"] = float(np.abs(xs / np.median(xs) - 1).max())
    if len(sl) >= 3:
        r["slant_sd"] = float(sl.std())
    return r


def report(texts, d):
    rows = []
    for i, t in enumerate(texts, 1):
        for f in sorted(Path(d).glob("t%d-s*.json" % i)):
            rows.append(line_spread(json.load(open(f)), t))
    def mean(k):
        v = [r[k] for r in rows if r[k] is not None]
        return float(np.mean(v)) if v else float("nan")
    return {"lines": len(rows), "xh_cv": mean("xh_cv"), "xh_max": mean("xh_max"), "slant_sd": mean("slant_sd")}


if __name__ == "__main__":
    texts = [l.rstrip("\n") for l in open(sys.argv[1]) if l.strip()]
    for d in sys.argv[2:]:
        r = report(texts, d)
        print("%-24s lines %3d  x-height spread %.1f %%  worst word %.1f %%  slant spread %.3f" % (d, r["lines"], 100 * r["xh_cv"], 100 * r["xh_max"], r["slant_sd"]))
