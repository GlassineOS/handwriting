#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The engine's architecture 2 against its torch reference (train/src/glassine_train/genline.py) on a generator file:
runs `generate --raw --trace` on reference ink, then replays every traced line in torch from the rows the engine made,
with the plan recomputed and the noise the engine drew, and compares the plan, the mixture outputs of every step and the
points. Runs in the trainer's environment:

    cd train && uv run python ../recognizer/tools/compare-gen2.py GENERATOR.ghg REFS.jsonl ../recognizer/glassine-handwriting \\
        [--text TEXT] [--seed S] [--threads N] [--group N] [--samebias S] [--line-chars N]

Exit 0 when the plan is the same, every pen bit and letter index is the same, the outputs differ by at most --tol-o
(default 2e-3) and the points by at most --tol-x (default 2e-3 x-heights); the largest differences are printed.
"""
import argparse
import json
import subprocess
import sys
import tempfile

import numpy as np
from glassine_train import genline


def rows_of(style):
    rows = []
    for r in style["rows"]:
        cs, ce = np.array(r["cs"], np.int64), np.array(r["ce"], np.int64)
        tok = np.zeros(len(r["x"]), np.int64)
        for t, (a, b) in enumerate(zip(cs, ce)):
            tok[a:b] = t
        rows.append(dict(pts=np.c_[r["x"], r["y"]].astype(np.float32), end=np.array(r["end"], bool), tok=tok, cs=cs, ce=ce,
                         cid=np.array(r["cid"], np.int64), sp=np.array(r["sp"], np.int64)))
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ghg"); ap.add_argument("refs"); ap.add_argument("engine")
    ap.add_argument("--text", default="hello world The quick brown fox jumps over the lazy dog 1984")
    ap.add_argument("--seed", default="1"); ap.add_argument("--threads", default="1"); ap.add_argument("--group", default="8")
    ap.add_argument("--samebias"); ap.add_argument("--line-chars")
    ap.add_argument("--tol-o", type=float, default=2e-3); ap.add_argument("--tol-x", type=float, default=2e-3)
    a = ap.parse_args()
    G = genline.read_ghg(a.ghg)
    M = genline.model_from_ghg(G)
    rec = dict(G["recipe"])
    cmd = [a.engine, "generate", "--model", a.ghg, "--style", a.refs, "--text", a.text, "--raw", "--seed", a.seed,
           "--threads", a.threads, "--group", a.group]
    if a.samebias is not None:
        cmd += ["--samebias", a.samebias]; rec["samebias"] = float(a.samebias)
    if a.line_chars is not None:
        cmd += ["--line-chars", a.line_chars]
    with tempfile.NamedTemporaryFile("r", suffix=".jsonl") as tf:
        subprocess.run(cmd + ["--trace", tf.name], check=True, stdout=subprocess.DEVNULL)
        tr = [json.loads(l) for l in open(tf.name)]
    rows = rows_of(tr[0]["style"])
    st = M.style(rows)
    plan = genline.Planner(rows, G["cfg"]["kin"], int(rec["minpool"]))
    kin, nm = G["cfg"]["kin"], G["cfg"]["nmix"]
    ok, wo, wx, steps = True, 0.0, 0.0, 0
    for j in tr[1:]:
        cids = [i - 2 for i in j["ids"]]
        sp = j["spb"][:-1]
        L, lift, inner = plan.plan(cids, sp)
        pin = np.zeros((len(cids), kin), np.float32)
        for k, v in enumerate(inner):
            pin[k, :len(v)] = v
        if not (np.array_equal(L, np.float32(j["pl"])) and np.array_equal(lift, np.float32(j["plift"])) and
                np.array_equal(pin.reshape(-1), np.float32(j["pin"]))):
            print(f"line {j['chunk']}: the plan differs"); ok = False
            continue
        u, z = j["u"], j["z"]
        ref = genline.sample(M, st, cids, sp, (L, lift, inner), rec, lambda s: (u[s], z[2 * s], z[2 * s + 1]))
        n = j["steps"]
        same = len(ref["x"]) == n and list(ref["end"]) == j["end"] and list(ref["tok"]) == j["tok"]
        m = min(n, len(ref["x"]))
        do = float(np.abs(np.float32(j["o"]).reshape(n, 6 * nm)[:m] - ref["o"][:m]).max())
        dx = float(max(np.abs(np.float32(j["x"])[:m] - np.float32(ref["x"])[:m]).max(),
                       np.abs(np.float32(j["y"])[:m] - np.float32(ref["y"])[:m]).max()))
        wo, wx, steps = max(wo, do), max(wx, dx), steps + n
        print(f"draft {j['draft']} line {j['chunk']}: {len(cids)} letters, steps {n} / {len(ref['x'])}, pen and letters same {same}, "
              f"max |output diff| {do:.3g}, max |point diff| {dx:.3g}")
        ok &= same and do <= a.tol_o and dx <= a.tol_x
    print(f"{'PASS' if ok else 'FAIL'}: {len(tr) - 1} lines, {steps} steps, max |output diff| {wo:.3g}, max |point diff| {wx:.3g}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
