#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""A trained model against what the recognizer relies on (tests/data/model-en.json, made
by gen-fixtures.py from the model the recognizer was built against): a smoke test of the
conversion and the engine, not a measure of the model's quality (that is the character error
on held-out fonts in the release notes). The three fixture lines must read nearly right (the
exact reads of the model the fixture was recorded from are not demanded: a model that reads
the ink scaled by a reference height, ghm version 2, reads these single synthetic renders
differently, a character or two, and a broken conversion reads garbage), and the recorded ink
is read with a character error rate that must stay under a ceiling and is printed for the
release notes.

    HW_BIN=./glassine-handwriting python3 tests/check_model.py MODEL_DIR

then runs `test_recognizer.py Contract` with the model (HW_MODEL_DIR).
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIN = os.environ.get("HW_BIN") or str(HERE.parent / "glassine-handwriting")


SMALL = set("acemnorsuvwxz")

# the fixture lines (model-en.json) were drawn from these fonts (gen-fixtures.py: `tables`); the
# size a version 2 model reads them at is the letters of the ink in tests/data/ink.jsonl drawn
# from the same fonts, not of the whole file
READ_FONTS = {"caveat", "patrickhand"}
LINE_CER_MAX = 0.5      # a fixture line off by more than this is garbage
LINES_CER_MAX = 0.10    # the three lines together
INK_CER_MAX = 0.10      # the recorded ink (28 lines)


def tall(c):
    return c.isupper() or c.isdigit() or c in "bdhkl"   # as size.c, less t, f, J and Q


def edits(a, b):
    """character edit distance"""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def letters(path, fonts=None):
    """the fixture writer's letters as the recognizer measures a person's (size.c measure):
    per word of three or more characters the median height of its small letters and of its
    tall ones drawn with strokes of their own, then the median over the words"""
    xs, cs = [], []
    for line in path.read_text().splitlines():
        r = json.loads(line)
        if fonts is not None and not set(r["fonts"]) <= fonts:
            continue
        t, st, sp = r["text"], r["strokes"], r["spans"]
        if len(t) < 3 or len(sp) != len(t):
            continue
        uses = [0] * len(st)
        for s in sp:
            for i in s:
                uses[i] += 1
        x, c = [], []
        for ch, s in zip(t, sp):
            if not s or any(uses[i] != 1 for i in s) or not (ch in SMALL or tall(ch)):
                continue
            ys = [p[1] for i in s for p in st[i]]
            (x if ch in SMALL else c).append(max(ys) - min(ys))
        if x:
            xs.append(sorted(x)[len(x) // 2] if len(x) % 2 else sum(sorted(x)[len(x) // 2 - 1:len(x) // 2 + 1]) / 2)
        if c:
            cs.append(sorted(c)[len(c) // 2] if len(c) % 2 else sum(sorted(c)[len(c) // 2 - 1:len(c) // 2 + 1]) / 2)
    med = lambda v: sorted(v)[len(v) // 2] if len(v) % 2 else sum(sorted(v)[len(v) // 2 - 1:len(v) // 2 + 1]) / 2
    return med(xs), med(cs)


def main():
    import re
    models = Path(sys.argv[1]).resolve()
    env_ink = dict(os.environ, GLASSINE_HANDWRITING_MODELS=str(models))
    env_reads = dict(env_ink)
    with open(models / "en" / "recognizer.ghm", "rb") as fh:
        version = int.from_bytes(fh.read(8)[4:8], "little")
    if version >= 2 and "GLASSINE_HANDWRITING_SIZE" not in env_ink:
        # a model reading the reference height: the fixtures are em ink without a writing area,
        # so it gets the fixture writer's letters, measured as a person's would be: those of the
        # whole recorded ink for the recorded ink, those of the fonts the three lines were drawn
        # from for the three lines
        x, c = letters(HERE / "data" / "ink.jsonl")
        env_ink["GLASSINE_HANDWRITING_SIZE"] = f"{x:.4f},{c:.4f}"
        print(f"version {version} model: the recorded ink's letters {x:.3f} and {c:.3f} em")
        x, c = letters(HERE / "data" / "ink.jsonl", READ_FONTS)
        env_reads["GLASSINE_HANDWRITING_SIZE"] = f"{x:.4f},{c:.4f}"
        print(f"  the three lines' fonts ({', '.join(sorted(READ_FONTS))}): {x:.3f} and {c:.3f} em")
    vec = json.loads((HERE / "data" / "model-en.json").read_text())
    fails = 0
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as fh:
        for r in vec["reads"]:
            fh.write(json.dumps({"version": 1, "text": r["text"], "lang": "en", "source": "synthetic",
                                 "spans_source": "exact", "units": {"xy": "em"}, "strokes": r["strokes"],
                                 "spans": [[] for _ in r["text"]]}) + "\n")
        fh.flush()
        out = subprocess.run([BIN, "read", "-l", "en", fh.name], env=env_reads, capture_output=True, text=True, check=True)
    wrong = total = 0
    for r, line in zip(vec["reads"], out.stdout.splitlines()):
        got = line.split("\t")[1] if "\t" in line else ""
        e = edits(r["text"], got)
        wrong += e
        total += len(r["text"])
        bad = e > LINE_CER_MAX * len(r["text"])
        fails += bad
        print(f"{'FAIL' if bad else 'ok' if not e else 'near'}: {r['text']!r} read as {got!r}")
    print(f"the three lines: character error {100 * wrong / max(total, 1):.1f}% (at most {100 * LINES_CER_MAX:.0f}%)")
    if len(out.stdout.splitlines()) != len(vec["reads"]) or wrong > LINES_CER_MAX * total:
        fails += 1
    res = subprocess.run([BIN, "read", "-l", "en", str(HERE / "data" / "ink.jsonl")], env=env_ink, capture_output=True,
                         text=True, check=True)
    print("recorded ink:", res.stderr.strip())
    m = re.search(r"CER ([0-9.]+)%", res.stderr)
    if not m or float(m.group(1)) > 100 * INK_CER_MAX:
        print(f"FAIL: recorded ink character error {m.group(1) + '%' if m else 'not reported'}, at most {100 * INK_CER_MAX:.0f}%")
        fails += 1
    # the contract tests with this model (Contract reads training-font ink; a version 2 model
    # needs the size given, as above)
    env_ink["HW_BIN"] = BIN
    env_ink["HW_MODEL_DIR"] = str(models)
    fails += subprocess.run([sys.executable, str(HERE / "test_recognizer.py"), "Contract"], env=env_ink).returncode != 0
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
