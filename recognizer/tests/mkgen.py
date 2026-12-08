#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""A random-weight generator model (.ghg, docs/generator.md) for tests: no training, no blob in git.

    mkgen.py OUT.ghg [--seed N] [--scale S] [--hid H] [--emb E] [--wdim W] [--ehid E] [--nmix M]
                     [--fhid F] [--charset CHARS] [--primer P] [--maxpc N]

The dimensions are small (the real model's are 48, 64, 448, 128, 20, 96); the file is otherwise
what `glassine-train export-generator` writes. --scale: the weights S times larger.
Standard library only; also usable as a module (build, TENSORS).
"""
import argparse
import math
import random
import struct

CHARSET = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ.,-'"
RECIPE = ["dscale", "sig_min", "sig_max", "bias", "adv", "pen", "maxpc", "ref_chars", "ref_points", "gen_chars",
          "gap", "step", "enc_points"]


def shapes(emb, wdim, hid, ehid, nmix, fhid, nclass):
    """name -> shape, in the order of the file (docs/generator.md)"""
    s = 3 * emb + 2 * wdim + 13
    return [
        ("emb", (nclass, emb)),
        ("l0_ih", (4 * hid, 9 + s)), ("l0_hh", (4 * hid, hid)), ("l0_b", (4 * hid,)),
        ("l1_ih", (4 * hid, hid)), ("l1_hh", (4 * hid, hid)), ("l1_b", (4 * hid,)),
        ("out_w", (6 * nmix, hid)), ("out_b", (6 * nmix,)),
        ("fl_w", (fhid, hid + 5)), ("fl_b", (fhid,)), ("fl2_w", (2, fhid)), ("fl2_b", (2,)),
        ("fll_w", (2, hid + 5)), ("fll_b", (2,)),
        ("ca_w", (wdim, emb)), ("ca_b", (wdim,)), ("cb_w", (wdim, wdim)),
        ("e_in_w", (ehid, 4 + emb)), ("e_in_b", (ehid,)),
        ("e_ih_f", (4 * ehid, ehid)), ("e_hh_f", (4 * ehid, ehid)), ("e_b_f", (4 * ehid,)),
        ("e_ih_b", (4 * ehid, ehid)), ("e_hh_b", (4 * ehid, ehid)), ("e_b_b", (4 * ehid,)),
        ("e_out_w", (wdim, 2 * ehid)), ("e_out_b", (wdim,)),
        ("bn_scale", (wdim,)), ("bn_shift", (wdim,)),
    ]


def numel(shape):
    n = 1
    for d in shape:
        n *= d
    return n


def build(path, tensors, charset, cfg, recipe, primer="so"):
    """tensors: name -> flat list of floats, in shapes() order"""
    cs = charset.encode()
    pr = primer.encode()
    hdr = b"GHGN" + struct.pack(
        "<15I", 1, 64, 1, cfg["emb"], cfg["wdim"], cfg["hid"], cfg["ehid"], cfg["nmix"], 13, len(charset) + 2, len(cs),
        cfg["fhid"], 2, 3, len(pr))
    body = cs + pr
    body += b"\0" * (-(64 + len(body)) % 4)
    rec = [recipe[k] for k in RECIPE] + [0.0] * (16 - len(RECIPE))
    data = list(rec)
    for name, shape in shapes(cfg["emb"], cfg["wdim"], cfg["hid"], cfg["ehid"], cfg["nmix"], cfg["fhid"], len(charset) + 2):
        t = tensors[name]
        assert len(t) == numel(shape), name
        data += t
    with open(path, "wb") as f:
        f.write(hdr + body + struct.pack(f"<{len(data)}f", *data))


def random_tensors(cfg, nclass, seed, scale):
    rng = random.Random(seed)
    out = {}
    for name, shape in shapes(cfg["emb"], cfg["wdim"], cfg["hid"], cfg["ehid"], cfg["nmix"], cfg["fhid"], nclass):
        n = numel(shape)
        fan = shape[-1] if len(shape) > 1 else max(8, cfg["hid"])
        b = scale * (3.0 / fan) ** 0.5
        if name == "bn_scale":
            out[name] = [rng.uniform(0.5, 1.5) for _ in range(n)]
        elif name == "bn_shift":
            out[name] = [rng.uniform(-0.3, 0.3) for _ in range(n)]
        elif name == "emb":
            out[name] = [rng.uniform(-1, 1) for _ in range(n)]
        else:
            out[name] = [rng.uniform(-b, b) for _ in range(n)]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--scale", type=float, default=1.0)
    ap.add_argument("--hid", type=int, default=16)
    ap.add_argument("--emb", type=int, default=8)
    ap.add_argument("--wdim", type=int, default=8)
    ap.add_argument("--ehid", type=int, default=8)
    ap.add_argument("--nmix", type=int, default=4)
    ap.add_argument("--fhid", type=int, default=8)
    ap.add_argument("--charset", default=CHARSET)
    ap.add_argument("--primer", default="so")
    ap.add_argument("--maxpc", type=float, default=30)
    a = ap.parse_args()
    cfg = dict(emb=a.emb, wdim=a.wdim, hid=a.hid, ehid=a.ehid, nmix=a.nmix, fhid=a.fhid)
    recipe = dict(dscale=6.0, sig_min=math.log(0.012), sig_max=2.0, bias=0.35, adv=0.5, pen=0.5, maxpc=a.maxpc,
                  ref_chars=14, ref_points=420, gen_chars=10, gap=0.9, step=0.2, enc_points=1000)
    build(a.out, random_tensors(cfg, len(a.charset) + 2, a.seed, a.scale), a.charset, cfg, recipe, a.primer)


if __name__ == "__main__":
    main()
