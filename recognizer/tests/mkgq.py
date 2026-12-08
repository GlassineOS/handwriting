#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Made-up pooled statistics for the generator's tests (generator.ghq, docs/generator.md, Quality steps):
no handwriting is behind the numbers. Standard library only; also usable as a module (write).

    mkgq.py OUT.ghq [--chars CHARS] [--seed N]
"""
import argparse
import random
import struct


def write(path, entries, glob=(0.5, 0.2, 0.9, 0.3), dots=(0.45, 0.0, 0.18, 0.2)):
    """entries: code point -> (c_mean, c_std, d_mean, d_std, height); the file's layout is in recognizer/src/hw/genq.h"""
    b = b"GHQS" + struct.pack("<III", 1, len(entries), 0)
    b += struct.pack("<8d", *glob, *dots)
    for cp in sorted(entries):
        b += struct.pack("<II5d", cp, 0, *entries[cp])
    with open(path, "wb") as f:
        f.write(b)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--chars", default="abcdefghijklmnopqrstuvwxyz")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    r = random.Random(a.seed)
    ent = {ord(c): (r.uniform(0.3, 0.6), r.uniform(0.1, 0.3), r.uniform(0.6, 1.0), r.uniform(0.15, 0.4), r.uniform(0.8, 2.2) if r.random() < 0.8 else 0.0)
           for c in a.chars}
    write(a.out, ent)


if __name__ == "__main__":
    main()
