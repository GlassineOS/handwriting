#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""A trained model against what the recognizer relies on, a smoke test of the conversion and the
engine, not a measure of the model's quality (that is the character error on real handwriting
in the release notes: font-rendered ink never gates a model, a model trained on generated
handwriting reads it worse and real handwriting better).

 - The three fixture lines (tests/data/model-en.json, made by gen-fixtures.py from the model
   the recognizer was built against) and the recorded ink (tests/data/ink.jsonl, 28 lines) are
   read. A fixture line off by more than half (LINE_CER_MAX) is garbage and fails the check;
   the character error of the three lines together and of the recorded ink is printed for the
   release notes, as the model's ceiling on font-rendered ink, and gates nothing.
 - With --reference READS.jsonl, the reads of the same ink made by the trained model before
   it was converted (the best path of its checkpoint's ONNX export: `glassine-train refreads`,
   which `glassine-train release` runs and writes beside the tarball; one {"id": ..., "read":
   ...} per line, `line-N` for the fixture lines, `ink-N` for the recorded ink), the converted
   model's best path (`glassine-handwriting read -g`) must read the same: at most 2 % of the
   reference's characters differ (REF_CER_MAX) and no line by more than 2 characters
   (REF_LINE_MAX). A broken export or conversion reads differently; a model that merely reads
   this ink badly does not.
 - Then `test_recognizer.py Contract` runs with the model (HW_MODEL_DIR).

    HW_BIN=./glassine-handwriting python3 tests/check_model.py MODEL_DIR [--reference READS.jsonl]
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
REF_CER_MAX = 0.02      # --reference: characters differing from the reference reads, of its characters
REF_LINE_MAX = 2        # --reference: characters differing in any one line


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


def load_reference(path):
    """{id: read} from READS.jsonl"""
    ref = {}
    for n, line in enumerate(Path(path).read_text().splitlines(), 1):
        if not line.strip():
            continue
        r = json.loads(line)
        if not isinstance(r, dict) or not isinstance(r.get("id"), str) or not isinstance(r.get("read"), str):
            raise SystemExit(f"{path}:{n}: not an object with an id and a read")
        if r["id"] in ref:
            raise SystemExit(f"{path}:{n}: id {r['id']} twice")
        ref[r["id"]] = r["read"]
    return ref


def compare_reads(ref, got):
    """the converted model's reads against the reference reads (dicts by id): (failures, lines
    that differ, edits, reference characters). The two must hold the same ids."""
    fails = []
    if set(ref) != set(got):
        miss, extra = sorted(set(got) - set(ref)), sorted(set(ref) - set(got))
        fails.append(f"the reference reads are not those of this ink (missing {miss[:3]}, not in the ink {extra[:3]})")
        return fails, [], 0, 0
    diff, edits_all, chars = [], 0, 0
    for k in got:
        e = edits(ref[k], got[k])
        edits_all += e
        chars += len(ref[k])
        if e:
            diff.append((k, ref[k], got[k], e))
    if not chars:
        fails.append("the reference reads are empty")
        return fails, diff, edits_all, chars
    if edits_all > REF_CER_MAX * chars:
        fails.append(f"{edits_all} of {chars} reference characters differ ({100 * edits_all / chars:.1f}%, "
                     f"at most {100 * REF_CER_MAX:.0f}%)")
    for k, a, b, e in diff:
        if e > REF_LINE_MAX:
            fails.append(f"{k}: {e} characters differ (at most {REF_LINE_MAX}): {a!r} read as {b!r}")
    return fails, diff, edits_all, chars


def read_file(models, env, path, expect, greedy=False):
    """what the recognizer reads of each line of a sample file (the first candidate); greedy: the
    best path, as the trainer reads, not the beam search"""
    out = subprocess.run([BIN, "read", "-l", "en"] + (["-g"] if greedy else []) + [str(path)], env=dict(env, GLASSINE_HANDWRITING_MODELS=str(models)),
                         capture_output=True, text=True, check=True)
    reads = [line.split("\t")[1] if "\t" in line else "" for line in out.stdout.splitlines()]
    if len(reads) != expect:
        raise SystemExit(f"{path}: {len(reads)} reads for {expect} lines")
    return reads, out.stderr


def main(argv=None):
    import argparse
    import re
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("model_dir", help="a directory with en/recognizer.ghm")
    ap.add_argument("--reference", metavar="READS.jsonl",
                    help="the reads of the trained model before conversion (glassine-train refreads)")
    args = ap.parse_args(argv)
    sys.stdout.reconfigure(line_buffering=True)   # before the contract tests' output
    models = Path(args.model_dir).resolve()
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
    ink_path = HERE / "data" / "ink.jsonl"
    fails = 0
    with tempfile.NamedTemporaryFile("w", suffix=".jsonl") as fh:
        for r in vec["reads"]:
            fh.write(json.dumps({"version": 1, "text": r["text"], "lang": "en", "source": "synthetic",
                                 "spans_source": "exact", "units": {"xy": "em"}, "strokes": r["strokes"],
                                 "spans": [[] for _ in r["text"]]}) + "\n")
        fh.flush()
        line_reads, _ = read_file(models, env_reads, fh.name, len(vec["reads"]))
        if args.reference:
            line_greedy, _ = read_file(models, env_reads, fh.name, len(vec["reads"]), greedy=True)
    wrong = total = 0
    for r, got in zip(vec["reads"], line_reads):
        e = edits(r["text"], got)
        wrong += e
        total += len(r["text"])
        bad = e > LINE_CER_MAX * len(r["text"])
        fails += bad
        print(f"{'FAIL' if bad else 'ok' if not e else 'near'}: {r['text']!r} read as {got!r}")
    print(f"font-rendered ink, the three lines: character error {100 * wrong / max(total, 1):.1f}% (not a gate)")
    ink_lines = ink_path.read_text().splitlines()
    ink_reads, err = read_file(models, env_ink, ink_path, len(ink_lines))
    print("font-rendered ink, the recorded ink (not a gate):", err.strip())
    if args.reference:
        # the reference is the trained model's best path (glassine-train refreads): the converted
        # model's best path is compared with it, not the beam search's reading, which differs from
        # the best path wherever a model is unsure and says nothing of the conversion
        ink_greedy, _ = read_file(models, env_ink, ink_path, len(ink_lines), greedy=True)
        got = {f"line-{i}": t for i, t in enumerate(line_greedy)} | {f"ink-{i}": t for i, t in enumerate(ink_greedy)}
        bad, diff, e, n = compare_reads(load_reference(args.reference), got)
        print(f"against the reads before conversion: {e} of {n} characters differ in {len(diff)} of {len(got)} lines "
              f"(at most {100 * REF_CER_MAX:.0f}% and {REF_LINE_MAX} in a line)")
        for k, a, b, d in diff:
            print(f"  {k}: {a!r} before, {b!r} after ({d})")
        for m in bad:
            print(f"FAIL: {m}")
        fails += bool(bad)
    # the contract tests with this model (Contract reads training-font ink; a version 2 model
    # needs the size given, as above)
    env_ink["HW_BIN"] = BIN
    env_ink["HW_MODEL_DIR"] = str(models)
    fails += subprocess.run([sys.executable, str(HERE / "test_recognizer.py"), "Contract"], env=env_ink).returncode != 0
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
