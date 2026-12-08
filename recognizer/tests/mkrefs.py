#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Synthetic reference ink for the generator's tests (sample format version 1, docs/samples.md):
lines of loops and bars, one stroke per letter, some neighbours joined in one stroke, i's dots
written last. Standard library only; the ink is nobody's.

    mkrefs.py OUT.jsonl [--lines N] [--seed S] [--umlauts]

--umlauts: the words are ones with umlauts (the body of the base vowel, two small marks written last).
"""
import argparse
import json
import math
import random

WORDS = "the quick brown fox jumps over lazy dogs while hello world pretty Little things happen 1984 handwriting tablet ink".split()
UMWORDS = ["über", "bär", "söhne", "Öl", "Ärger", "hübsch", "älter", "nüsse"]
UMBASE = {"ä": "a", "ö": "o", "ü": "u", "Ä": "A", "Ö": "O", "Ü": "U"}
XH = 0.45
BASE = 1.0


def letter(c, x0, rng):
    """points (em, y down) of one letter and the next x; heights in x-heights"""
    c = UMBASE.get(c, c)
    low = c in "acemnorsuvwxz"
    asc = c in "bdfhklt" or c.isupper() or c.isdigit()
    desc = c in "gjpqy"
    y0, y1 = 0.0, 1.0
    if asc:
        y1 = 2.0
    if desc:
        y0, y1 = -1.0, 1.0
    w = rng.uniform(0.55, 0.75) * XH
    pts = []
    n = 22
    for i in range(n + 1):
        a = 2 * math.pi * i / n
        yy = (y0 + y1) / 2 + (y1 - y0) / 2 * 0.5 * math.sin(a) if not low else 0.5 + 0.5 * math.sin(a) * 0.9
        pts.append((x0 + w / 2 + w / 2 * math.cos(a), BASE - yy * XH))
    if asc or desc:   # a stem
        pts += [(x0 + w, BASE - y1 * XH), (x0 + w, BASE - y0 * XH)]
    return pts, x0 + w + 0.12 * XH


def line(rng, nwords, umlauts=False):
    words = [rng.choice(UMWORDS if umlauts else WORDS) for _ in range(nwords)]
    text = " ".join(words)
    x, strokes, spans, dots, marks = 0.1, [], [[] for _ in text], [], []
    t = 0.0
    i = 0
    while i < len(text):
        c = text[i]
        if c == " ":
            x += 0.5 * XH
            i += 1
            continue
        pts, nx = letter(c, x, rng)
        owners = [i]
        # every third pair is written joined: one stroke for two letters
        if i + 1 < len(text) and text[i + 1] != " " and i % 3 == 0 and text[i] not in UMBASE and text[i + 1] not in UMBASE:
            p2, nx = letter(text[i + 1], nx - 0.05 * XH, rng)
            pts = pts + p2
            owners.append(i + 1)
        idx = len(strokes)
        strokes.append(pts)
        for o in owners:
            spans[o].append(idx)
            if text[o] == "i":
                dots.append((o, (pts[0][0] + 0.15 * XH, BASE - 1.6 * XH)))
            if text[o] in UMBASE:
                xs = [p[0] for p in pts]
                top = 2.0 if text[o].isupper() else 1.0
                marks.append((o, (min(xs) + max(xs)) / 2, BASE - (top + 0.5) * XH))
        x = nx
        i += len(owners)
    for o, (dx, dy) in dots:
        spans[o].append(len(strokes))
        strokes.append([(dx, dy), (dx + 0.01, dy + 0.01)])
    for o, mx, my in marks:
        for sgn in (-1, 1):
            spans[o].append(len(strokes))
            strokes.append([(mx + sgn * 0.2 * XH - 0.04 * XH, my), (mx + sgn * 0.2 * XH + 0.04 * XH, my + 0.02 * XH)])
    out = []
    for st in strokes:
        pts = []
        for px, py in st:
            pts.append([round(px + rng.gauss(0, 0.002), 5), round(py + rng.gauss(0, 0.002), 5), round(t, 4)])
            t += 0.005
        t += 0.1
        out.append(pts)
    return dict(version=1, text=text, lang="en", source="prompted", spans_source="exact", units={"xy": "em"},
                strokes=out, spans=spans)


def lines(n, seed=1, umlauts=False):
    rng = random.Random(seed)
    return [line(rng, rng.randint(2, 4), umlauts) for _ in range(n)]


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out")
    ap.add_argument("--lines", type=int, default=8)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--umlauts", action="store_true")
    a = ap.parse_args()
    with open(a.out, "w") as f:
        for s in lines(a.lines, a.seed, a.umlauts):
            f.write(json.dumps(s, separators=(",", ":")) + "\n")
