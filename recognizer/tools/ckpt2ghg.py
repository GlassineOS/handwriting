#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""A line-decoder generator checkpoint (PyTorch) as the engine's model file: ghg version 2, architecture 2
(docs/generator.md, "Architecture 2"). Runs in the trainer's environment:

    cd train && uv run python ../recognizer/tools/ckpt2ghg.py CHECKPOINT OUT.ghg [--bias B] [--samebias S]
        [--line-chars N] [--gap X] [--check]

The checkpoint holds `chars`, `cfg` and `state`; it is converted only when its configuration, parameter names and
shapes are exactly those of the architecture (anything else is refused). Parameters inference never reads are left
out: the context token encoder (no context when a text is written), the pen and end-of-letter flag heads and the
auxiliary head (the plan sets every pen lift and every move to the next letter). OUT is written with mode 0600.
--check builds the engine's torch reference (glassine_train.genline) from the written file and compares every one of
its tensors with the checkpoint's.
"""
import argparse
import sys

import numpy as np
import torch

from glassine_train import genline

CFG_FLAGS = {"g27", "g30", "g34", "g35"}
CFG_DIMS = {"d", "ce", "gh", "h1", "h2", "heads"}
UNUSED = ("tokc.", "flag.", "fpl.", "aux.")
KIN, WIN, NMIX = 3, 4, 20


def load(path):
    d = torch.load(path, map_location="cpu", weights_only=True)
    if not isinstance(d, dict) or not {"chars", "cfg", "state"} <= set(d):
        raise SystemExit("not a generator checkpoint (chars, cfg, state)")
    cfg = dict(d["cfg"])
    if set(cfg) != CFG_DIMS | CFG_FLAGS or not all(cfg[k] is True for k in CFG_FLAGS):
        raise SystemExit(f"a checkpoint of another architecture: {sorted(cfg)}")
    chars = list(d["chars"])
    if len(set(chars)) != len(chars) or any(len(c) != 1 or c == " " or ord(c) < 0x20 for c in chars):
        raise SystemExit("the character set has a duplicate, a space or a control character")
    c = {k: int(cfg[k]) for k in CFG_DIMS}
    c.update(nmix=NMIX, nclass=len(chars) + 1, kin=KIN, win=WIN)
    shapes = dict(genline.tensor_shapes(c))
    st = {k: v.float().numpy() for k, v in d["state"].items()}
    extra = {k: v for k, v in st.items() if k not in shapes and not k.startswith(UNUSED)}
    missing = [k for k in shapes if k not in st]
    bad = [k for k in shapes if k in st and tuple(st[k].shape) != tuple(shapes[k])]
    if extra or missing or bad:
        raise SystemExit(f"parameters: unknown {sorted(extra)}, missing {missing}, other shape {bad}")
    return chars, c, {k: st[k] for k in shapes}, d["state"]


def check(out, state):
    """the reference built from the file: every tensor the same as the checkpoint's"""
    g = genline.read_ghg(out)
    m = genline.model_from_ghg(g)
    for k, v in m.state_dict().items():
        if k in state and not torch.equal(v, state[k].float()):
            raise SystemExit(f"{k} differs after the round trip")
    return g["sha256"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("checkpoint")
    ap.add_argument("out")
    for k in ("bias", "samebias", "line_chars", "gap"):
        ap.add_argument("--" + k.replace("_", "-"), type=float, default=genline.DEFAULT_RECIPE[k])
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    chars, cfg, tensors, state = load(a.checkpoint)
    recipe = dict(genline.DEFAULT_RECIPE, bias=a.bias, samebias=a.samebias, line_chars=a.line_chars, gap=a.gap)
    genline.write_ghg(a.out, tensors, chars, cfg, recipe, mode=0o600)
    if a.check:
        print("round trip ok", check(a.out, state))
    print(f"{a.out}: {len(chars)} characters, d {cfg['d']} h1 {cfg['h1']} h2 {cfg['h2']}, "
          f"{sum(int(np.prod(v.shape)) for v in tensors.values())} parameters", file=sys.stderr)


if __name__ == "__main__":
    main()
