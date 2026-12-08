"""glassine-train refreads: the reads a trained model makes of the recognizer's fixture ink
before it is converted, the reference of `check_model.py MODEL_DIR --reference` (recognizer/
tests/check_model.py).

The check reads the same ink through the converted model (the ghm file, the recognizer's
engine); a conversion or export that went wrong reads it differently from the model it came
from. The reads here are made by the checkpoint's ONNX export (what onnx2ghm converts) with the
trainer's own features, greedy decoding and no word list, at the size check_model.py gives
the recognizer: the letters of the fixture writer measured as a person's would be. A model
reading the reference height (ghm version 2) only.

One JSON object per line, {"id": ..., "read": ...}: `line-N` the N-th line of tests/data/
model-en.json, `ink-N` the N-th line of tests/data/ink.jsonl.
"""

import argparse
import importlib.util
import json
import os
import tempfile
from pathlib import Path

import numpy as np

from .data import decode
from .features import NFEAT_REF, features_ref
from .model import greedy

REPO = Path(__file__).resolve().parents[3]
TESTS = REPO / "recognizer" / "tests"


def _check_model():
    """recognizer/tests/check_model.py, which holds the fixture writer's letters (one place)"""
    spec = importlib.util.spec_from_file_location("check_model", TESTS / "check_model.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


LONE_TALL = 1.5   # as recognizer/src/hw/recog.c (run_engine)
LONE_DROP = 0.8


def lone_ink(strokes, h):
    """(bottom, height) of ink that is one glyph (strokes grouped by their horizontal overlap,
    gaps of 0.2 h) and not wider than two heights, else None: hw_lone_ink, featurize.c"""
    st = [np.asarray(s, float) for s in strokes if len(s)]
    if not st:
        return None
    iv = sorted((s[:, 0].min(), s[:, 0].max()) for s in st)
    glyphs, right = 0, -np.inf
    for a, b in iv:
        if not glyphs or a > right + 0.2 * h:
            glyphs, right = glyphs + 1, b
        elif b > right:
            right = b
    ys = np.concatenate([s[:, 1] for s in st])
    ht = float(ys.max() - ys.min())
    width = max(b for _, b in iv) - iv[0][0]
    if glyphs != 1 or width > 2 * max(ht, h):
        return None
    return float(ys.max()), ht


def _logp(session, x):
    return session.run(None, {"ink": x[None]})[0]


def _greedy(logp, alphabet):
    import torch
    lp = torch.from_numpy(logp)
    lab = greedy(lp, torch.tensor([lp.shape[1]]))[0]
    return lab, decode(lab, alphabet)


def _own_score(logp, lab):
    """the log-likelihood of the best path's own text (recog.c own_score)"""
    import torch
    import torch.nn.functional as F
    lp = torch.from_numpy(logp)[0][:, None]          # (T, 1, C)
    nll = F.ctc_loss(lp, torch.tensor([lab], dtype=torch.long) if lab else torch.zeros(1, 0, dtype=torch.long),
                     torch.tensor([lp.shape[0]]), torch.tensor([len(lab)]), blank=0, reduction="sum",
                     zero_infinity=False)
    return -float(nll) if np.isfinite(float(nll)) else -np.inf


def read_onnx(session, alphabet: str, strokes, h: float) -> str:
    """what the recognizer reads of ink (its best path): features at the reference height h; ink
    that is one glyph, with no guide line, is read as the engine reads it, with its bottom on the
    baseline and, if tall enough for a descender, also a little above it, the likelier text
    winning (recog.c run_engine)"""
    strokes = [np.asarray(s, float) for s in strokes]
    x = features_ref(strokes, h)
    if not len(x):
        return ""
    lone = lone_ink(strokes, h)
    if lone is None:
        return _greedy(_logp(session, x), alphabet)[1]
    bot, ht = lone
    best = _logp(session, features_ref(strokes, h, bot))
    if ht >= LONE_TALL * h:
        alt = _logp(session, features_ref(strokes, h, bot - LONE_DROP * h))
        if _own_score(alt, _greedy(alt, alphabet)[0]) > _own_score(best, _greedy(best, alphabet)[0]):
            best = alt
    return _greedy(best, alphabet)[1]


def refreads(onnx: Path, alphabet: str, tests: Path = TESTS) -> list[dict]:
    """the reads of the three fixture lines and of the recorded ink, [{id, read}]"""
    import onnxruntime as ort
    cm = _check_model()
    so = ort.SessionOptions()
    so.intra_op_num_threads = so.inter_op_num_threads = 1
    sess = ort.InferenceSession(str(onnx), so, providers=["CPUExecutionProvider"])
    if sess.get_inputs()[0].shape[-1] != NFEAT_REF:
        raise SystemExit("glassine-train refreads: a model reading the reference height (ghm version 2) only")
    ink = tests / "data" / "ink.jsonl"
    # the heights check_model.py gives the recognizer, to the four decimals it prints them in
    xi, _ = cm.letters(ink)
    xl, _ = cm.letters(ink, cm.READ_FONTS)
    out = []
    for i, r in enumerate(json.loads((tests / "data" / "model-en.json").read_text())["reads"]):
        out.append({"id": f"line-{i}", "read": read_onnx(sess, alphabet, r["strokes"], round(xl, 4))})
    for i, line in enumerate(ink.read_text().splitlines()):
        out.append({"id": f"ink-{i}", "read": read_onnx(sess, alphabet, json.loads(line)["strokes"], round(xi, 4))})
    return out


def write(path: Path, rows: list[dict]):
    """the file, 0600 from the start (a reference is for the release procedure, not to publish)"""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")


def export_onnx(ckpt: Path, out: Path):
    """the ONNX file `glassine-train export` and release make of a checkpoint"""
    import torch
    from .model import Single
    from .train import load
    m = load(ckpt)
    torch.onnx.export(Single(m).eval(), (torch.zeros(1, 200, m.c1.in_channels),), out, input_names=["ink"],
                      output_names=["logp"], dynamic_axes={"ink": {1: "points"}, "logp": {1: "frames"}},
                      opset_version=17, dynamo=False)
    return m.alphabet


def cmd_refreads(a):
    if a.ckpt_path:
        ckpt = Path(a.ckpt_path)
    else:
        if not a.run:
            raise SystemExit("glassine-train refreads: --run RUN or --checkpoint FILE")
        ckpt = Path(a.build) / "runs" / a.run / a.ckpt
    with tempfile.TemporaryDirectory(prefix="refreads-") as t:
        onnx = Path(t) / "recognizer.onnx"
        alphabet = export_onnx(ckpt, onnx)
        rows = refreads(onnx, alphabet)
    out = Path(a.out) if a.out else Path(a.build) / "runs" / (a.run or "refreads") / "refreads.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    write(out, rows)
    print(f"{out}: {len(rows)} reads")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="glassine-train refreads", description=__doc__.split("\n")[0])
    ap.add_argument("--run")
    ap.add_argument("--ckpt", default="best.pt")
    ap.add_argument("--checkpoint", dest="ckpt_path", help="a checkpoint file instead of --run's")
    ap.add_argument("--build", default="build")
    ap.add_argument("--out", help="default: build/runs/RUN/refreads.jsonl")
    cmd_refreads(ap.parse_args(argv))
