#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""A random-weight generator of architecture 2 (ghg version 2, docs/generator.md) for tests: no training, no blob in git.

    mkgen2.py OUT.ghg [--seed N] [--scale S] [--d D] [--ce E] [--gh G] [--h1 H] [--h2 H] [--heads N] [--nmix M]
                      [--win W] [--charset CHARS] [--cap N] [--line-chars N]

The dimensions are small (the real model's are d 256, ce 64, gh 128, h1 512, h2 512, 4 heads, 20 mixtures, window 4);
the file is otherwise what tools/ckpt2ghg.py writes. Standard library only; also usable as a module (build, shapes).
"""
import argparse
import math
import random
import struct

CHARSET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.,-'"
RECIPE = ["bias", "samebias", "sig_min", "sig_max", "cap", "sc", "maxch", "step", "line_chars", "minpool", "gap"]
NDI, NPL, NIF, NPF = 12, 12, 14, 5


def shapes(c):
    """name -> shape in the order of the file (glassine_train.genline.tensor_shapes)"""
    d, ce, gh, h1, h2, nc = c["d"], c["ce"], c["gh"], c["h1"], c["h2"], c["nclass"]

    def att(p, dq):
        return [(p + ".q.weight", (d, dq)), (p + ".q.bias", (d,)), (p + ".k.weight", (d, d)), (p + ".k.bias", (d,)),
                (p + ".v.weight", (d, d)), (p + ".v.bias", (d,)), (p + ".o.weight", (d, d)), (p + ".o.bias", (d,))]
    gru = []
    for sfx in ("", "_reverse"):
        gru += [("gru.weight_ih_l0" + sfx, (3 * gh, NPF)), ("gru.weight_hh_l0" + sfx, (3 * gh, gh)),
                ("gru.bias_ih_l0" + sfx, (3 * gh,)), ("gru.bias_hh_l0" + sfx, (3 * gh,))]
    return ([("null", (3, d)), ("wbias", (c["heads"], 2 * c["win"] + 1)), ("gnull", (d,))] + gru +
            [("tcemb.weight", (nc, d)), ("tokr.0.weight", (d, 4 * gh + NIF)), ("tokr.0.bias", (d,)), ("tokr.2.weight", (d, d)),
             ("tokr.2.bias", (d,)), ("cemb.weight", (nc, ce)), ("xin.weight", (d, NDI + 3 * ce + 12)), ("xin.bias", (d,)),
             ("xpl.weight", (d, NPL)),
             ("l1.weight_ih_l0", (4 * h1, d)), ("l1.weight_hh_l0", (4 * h1, h1)), ("l1.bias_ih_l0", (4 * h1,)), ("l1.bias_hh_l0", (4 * h1,)),
             ("temb.weight", (nc, d)), ("tsp.weight", (2, d))] +
            att("a_ref", h1 + ce) + att("a_gate", h1 + ce) + att("a_ctx", h1 + ce) + att("a_txt", h1) +
            [("l2.weight_ih_l0", (4 * h2, d + h1 + 3 * d)), ("l2.weight_hh_l0", (4 * h2, h2)), ("l2.bias_ih_l0", (4 * h2,)),
             ("l2.bias_hh_l0", (4 * h2,)), ("mdn.weight", (6 * c["nmix"], h2)), ("mdn.bias", (6 * c["nmix"],))])


def numel(shape):
    n = 1
    for v in shape:
        n *= v
    return n


def build(path, tensors, charset, cfg, recipe):
    """tensors: name -> flat list of floats, in shapes() order"""
    cs = charset.encode()
    c = dict(cfg, nclass=len(charset) + 1)
    hdr = b"GHGN" + struct.pack("<15I", 2, 64, 2, c["d"], c["ce"], c["gh"], c["h1"], c["h2"], c["heads"], c["nmix"], c["nclass"],
                                len(cs), c["kin"], 3, c["win"])
    body = cs + b"\0" * (-(64 + len(cs)) % 4)
    data = [float(recipe[k]) for k in RECIPE] + [0.0] * (16 - len(RECIPE))
    for name, shape in shapes(c):
        t = tensors[name]
        assert len(t) == numel(shape), name
        data += t
    with open(path, "wb") as f:
        f.write(hdr + body + struct.pack(f"<{len(data)}f", *data))


def random_tensors(cfg, seed, scale):
    rng = random.Random(seed)
    out = {}
    for name, shape in shapes(cfg):
        n = numel(shape)
        if len(shape) == 1 or name in ("null", "wbias") or name.endswith("emb.weight") or name == "tsp.weight":
            b = 0.5 if not name.endswith("bias") else 0.1 * scale
        else:
            b = scale * (3.0 / shape[-1]) ** 0.5
        out[name] = [rng.uniform(-b, b) for _ in range(n)]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--d", type=int, default=16)
    ap.add_argument("--ce", type=int, default=8)
    ap.add_argument("--gh", type=int, default=8)
    ap.add_argument("--h1", type=int, default=16)
    ap.add_argument("--h2", type=int, default=24)
    ap.add_argument("--heads", type=int, default=2)
    ap.add_argument("--nmix", type=int, default=4)
    ap.add_argument("--win", type=int, default=2)
    ap.add_argument("--kin", type=int, default=3)
    ap.add_argument("--charset", default=CHARSET)
    ap.add_argument("--cap", type=float, default=30)
    ap.add_argument("--line-chars", type=float, default=12)
    a = ap.parse_args()
    cfg = dict(d=a.d, ce=a.ce, gh=a.gh, h1=a.h1, h2=a.h2, heads=a.heads, nmix=a.nmix, win=a.win, kin=a.kin, nclass=len(a.charset) + 1)
    recipe = dict(bias=0.75, samebias=0.0, sig_min=math.log(0.02), sig_max=1.0, cap=a.cap, sc=5.0, maxch=80, step=0.2,
                  line_chars=a.line_chars, minpool=4, gap=0.8)
    build(a.out, random_tensors(cfg, a.seed, a.scale), a.charset, cfg, recipe)


if __name__ == "__main__":
    main()
