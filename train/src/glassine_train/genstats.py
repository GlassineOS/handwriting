"""The pooled statistics of real handwriting the generator's quality steps read (generator.ghq).

The quality steps compare a draft's letters with the person's own; where the person wrote few of a letter
the comparison borrows the spread other writers' letters of that kind have (their distance to the nearest
other letter of the person's), and a letter's usual height and how a writer makes a dot come from many
writers too. This module pools those numbers from per-writer measurements and writes the file the C engine
reads (layout: recognizer/src/hw/genq.h). Nothing in the file is ink: per character four numbers and a
height, and the pooled dot habit.
"""

import struct

import numpy as np

MAGIC = b"GHQS"
MIN_LETTERS = 30        # a character's own statistics need this many distances, else the global ones
MIN_HEIGHTS = 4         # and its pooled height this many letters
MIN_DOTS = 3            # a writer's dot habit needs this many dots to count


def pool_distances(writers):
    """writers: per writer dict(loo_c, loo_d: {character: array of the letters' distance to the nearest other letter of the writer's own}).
    -> (per character {c: (mean, std)} for Chamfer and DTW, global (mean, std) for each); as the recipe pooled them"""
    out = []
    for key in ("loo_c", "loo_d"):
        by = {}
        for w in writers:
            for c, v in w.get(key, {}).items():
                by.setdefault(c, []).append(np.asarray(v, np.float64))
        allv = np.concatenate([np.concatenate(v) for v in by.values()])
        glob = (float(allv.mean()), float(allv.std() + 1e-9))
        per = {}
        for c, v in by.items():
            v = np.concatenate(v)
            per[c] = (float(v.mean()), float(v.std() + 1e-9)) if len(v) >= MIN_LETTERS else glob
        out.append((per, glob))
    return out


def pool_heights(writers):
    """writers: per writer dict(heights: {character: list of letter heights in x-heights}) -> {character: median} for those with enough letters"""
    by = {}
    for w in writers:
        for c, v in w.get("heights", {}).items():
            by.setdefault(c, []).extend(v)
    return {c: float(np.median(v)) for c, v in by.items() if len(v) >= MIN_HEIGHTS}


def pool_dots(writers):
    """writers: per writer dict(dots: list of (gap, offset, size, written before the body)) -> the median over the writers with enough dots of
    their medians (gap, offset, size) and of the share written before"""
    per = []
    for w in writers:
        d = w.get("dots", [])
        if len(d) >= MIN_DOTS:
            a = np.array([[x[0], x[1], x[2]] for x in d], np.float64)
            per.append((*np.median(a, axis=0), float(np.mean([bool(x[3]) for x in d]))))
    if not per:
        raise ValueError("no writer has %d dots" % MIN_DOTS)
    return tuple(float(np.median([p[i] for p in per])) for i in range(4))


def pool(writers):
    """-> (entries {code point: (c_mean, c_std, d_mean, d_std, height)}, (global Chamfer mean, std, DTW mean, std), (dot gap, offset, size, share before))"""
    (pc, gc), (pd, gd) = pool_distances(writers)
    hs = pool_heights(writers)
    ents = {}
    for c in set(pc) | set(pd) | set(hs):
        if len(c) != 1:
            continue
        a, b = pc.get(c, gc), pd.get(c, gd)
        ents[ord(c)] = (a[0], a[1], b[0], b[1], hs.get(c, 0.0))
    return ents, (*gc, *gd), pool_dots(writers)


def write_ghq(path, entries, glob, dots):
    """entries: code point -> (Chamfer mean, std, DTW mean, std, height; 0 none)"""
    b = MAGIC + struct.pack("<III", 1, len(entries), 0) + struct.pack("<8d", *glob, *dots)
    for cp in sorted(entries):
        b += struct.pack("<II5d", cp, 0, *entries[cp])
    with open(path, "wb") as f:
        f.write(b)


def read_ghq(path):
    b = open(path, "rb").read()
    if b[:4] != MAGIC:
        raise ValueError("not a statistics file of the generator")
    ver, n, _ = struct.unpack_from("<III", b, 4)
    if ver != 1 or len(b) != 16 + 64 + n * 48:
        raise ValueError("a version or size it doesn't know")
    vals = struct.unpack_from("<8d", b, 16)
    ents = {}
    for i in range(n):
        cp, _z, *v = struct.unpack_from("<II5d", b, 80 + 48 * i)
        ents[cp] = tuple(v)
    return ents, vals[:4], vals[4:]
