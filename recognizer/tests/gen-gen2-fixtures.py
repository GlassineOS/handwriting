#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Regenerates tests/data/generator2-tiny.json, the recorded reference of the generator's architecture 2
(needs the trainer's environment: torch, numpy).

    cd train && uv run python ../recognizer/tests/gen-gen2-fixtures.py

The model is tests/mkgen2.py's (random weights, a fixed seed; the file holds its hash), the reference ink
tests/mkrefs.py's (synthetic); the reference is the torch definition in glassine_train/genline.py: the rows
and the tokens of the style, the plan, the decoder given its inputs at every step (teacher forcing), and the
lines of a draft with the noise the engine draws for that seed (its generator, written here in numpy).
Random weights only, never a trained model, go into git.
"""
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mkrefs  # noqa: E402
from glassine_train import genline  # noqa: E402

SEED, SCALE = 3, 1.0
REFS = dict(lines=4, seed=2)
M64 = (1 << 64) - 1


def r(a, d=7):
    return np.round(np.asarray(a, np.float64), d).tolist()


class Noise:
    """the engine's noise for one line (gen2.c: splitmix seeding, xorshift, Box-Muller in float32)"""

    def __init__(s, seed, draft, line):
        st = (seed * 0x9e3779b97f4a7c15 ^ (draft + 1) * 0xbf58476d1ce4e5b9 ^ (line + 1) * 0x94d049bb133111eb) & M64
        z = (st + 0x9e3779b97f4a7c15) & M64
        z = ((z ^ (z >> 30)) * 0xbf58476d1ce4e5b9) & M64
        z = ((z ^ (z >> 27)) * 0x94d049bb133111eb) & M64
        s.x = (z ^ (z >> 31)) | 1
        s.cache = []

    def u(s):
        x = s.x
        x ^= (x << 13) & M64; x ^= x >> 7; x ^= (x << 17) & M64
        s.x = x
        return np.float32((x >> 40) * (1.0 / 16777216.0))

    def __call__(s, step):
        while len(s.cache) <= step:
            f = np.float32
            ua, ub, uc = s.u(), s.u(), s.u()
            rr = np.sqrt(f(-2) * np.log(ub + f(1e-7)))
            a = f(6.2831853) * uc
            s.cache.append((float(ua), float(rr * np.cos(a)), float(rr * np.sin(a))))
        return s.cache[step]


def lines_of(text, line_chars):
    words, out = text.split(), []
    for w in words:
        if out and len(" ".join(out[-1] + [w])) <= line_chars:
            out[-1].append(w)
        else:
            out.append([w])
    return [" ".join(l) for l in out]


def job(text, cidx):
    idx = [k for k, c in enumerate(text) if c != " "]
    return [cidx[text[k]] for k in idx], [1 if k > 0 and text[k - 1] == " " else 0 for k in idx]


def main():
    tmp = Path(tempfile.mkdtemp())
    ghg = tmp / "tiny2.ghg"
    subprocess.run([sys.executable, str(HERE / "mkgen2.py"), str(ghg), "--seed", str(SEED), "--scale", str(SCALE)], check=True)
    g = genline.read_ghg(ghg)
    m = genline.model_from_ghg(g)
    cfg, rec, cs = g["cfg"], g["recipe"], g["charset"]
    cidx = {c: i for i, c in enumerate(cs)}
    out = {"model": {"seed": SEED, "scale": SCALE, "sha256": g["sha256"]}, "refs": REFS}
    samples = mkrefs.lines(REFS["lines"], REFS["seed"])
    rows, wxh = genline.rows_from_samples(samples, cs, rec["step"], int(rec["maxch"]))
    st = m.style(rows, rec["sc"])
    out["style"] = dict(xh=wxh, gap=genline.word_gap(rows, rec["gap"]), nrows=len(rows), npoints=sum(len(q["pts"]) for q in rows),
                        tokens=r(st["tokens"].numpy()))
    pl = genline.Planner(rows, cfg["kin"], int(rec["minpool"]))
    out["plan"] = []
    for tx in ["hello world", "The quick fox", "a", "jumps over 1984"]:
        c, sp = job(tx, cidx)
        L, lift, inner = pl.plan(c, sp)
        pin = np.zeros((len(c), cfg["kin"]), np.float32)
        for k, v in enumerate(inner):
            pin[k, :len(v)] = v
        out["plan"].append(dict(text=tx, cls=[v + 2 for v in c], sp=sp, pl=r(L), plift=r(lift), pin=r(pin.reshape(-1))))
    # teacher forcing: a line's decoder given made-up step inputs along a pointer that moves on
    rng = np.random.default_rng(11)
    out["teacher"] = []
    for tx, sb in (("quick brown", 0.0), ("fox jumps", 1.5)):
        c, sp = job(tx, cidx)
        plan = pl.plan(c, sp)
        T = 50
        tok = np.minimum(np.sort(rng.integers(0, len(c), T)), len(c) - 1)
        nin = np.zeros(T, np.int64)
        for t in range(1, T):
            nin[t] = 0 if tok[t] != tok[t - 1] else nin[t - 1] + 1
        din = np.c_[rng.normal(0, 0.5, (T, 2)), rng.random(T) < 0.2, rng.normal(0.5, 0.3, T), rng.normal(0, 0.3, T), nin / 20.0,
                    [sp[k] for k in tok], [sp[k + 1] if k + 1 < len(c) else 1 for k in tok], np.zeros((T, 3)),
                    tok == len(c) - 1].astype(np.float32)
        mdn = m.teacher(st, c, sp, plan, din, tok, sb)
        pin = np.zeros((len(c), cfg["kin"]), np.float32)
        for k, v in enumerate(plan[2]):
            pin[k, :len(v)] = v
        out["teacher"].append(dict(text=tx, cls=[v + 2 for v in c], sp=sp, pl=r(plan[0]), plift=r(plan[1]), pin=r(pin.reshape(-1)),
                                   samebias=sb, T=T, din=r(din), tok=tok.tolist(), mdn=r(mdn.numpy())))
    # a draft: its lines written with the engine's noise
    text, seed = "hello world the quick brown fox", 5
    out["draw"] = dict(text=text, seed=seed, lines=[])
    for li, lt in enumerate(lines_of(text, int(rec["line_chars"]))):
        c, sp = job(lt, cidx)
        q = genline.sample(m, st, c, sp, pl.plan(c, sp), rec, Noise(seed, 0, li))
        out["draw"]["lines"].append(dict(text=lt, x=r(q["x"]), y=r(q["y"]), end=q["end"], tok=q["tok"]))
    dst = HERE / "data" / "generator2-tiny.json"
    dst.write_text(json.dumps(out, separators=(",", ":")) + "\n")
    print(dst, dst.stat().st_size, "bytes;", len(rows), "rows;", [len(q["x"]) for q in out["draw"]["lines"]], "points")


if __name__ == "__main__":
    main()
