import json
import stat

import numpy as np
import pytest
import torch

from glassine_train import refreads as R
from glassine_train.data import decode
from glassine_train.features import features_ref
from glassine_train.model import Recognizer, greedy


def _ckpt(tmp_path, nfeat):
    torch.manual_seed(3)
    m = Recognizer(conv=16, hidden=16, down=3, nfeat=nfeat).eval()
    path = tmp_path / "best.pt"
    torch.save({"cfg": m.cfg, "state": m.state_dict()}, path)
    return m, path


def test_refreads_file(tmp_path):
    m, ck = _ckpt(tmp_path, 6)
    out = tmp_path / "refreads.jsonl"
    R.main(["--checkpoint", str(ck), "--out", str(out)])
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    rows = [json.loads(line) for line in out.read_text().splitlines()]
    cm = R._check_model()
    n_ink = len((R.TESTS / "data" / "ink.jsonl").read_text().splitlines())
    n_lines = len(json.loads((R.TESTS / "data" / "model-en.json").read_text())["reads"])
    # the ids check_model.py pairs them by, and nothing else in a row
    assert [r["id"] for r in rows] == [f"line-{i}" for i in range(n_lines)] + [f"ink-{i}" for i in range(n_ink)]
    assert all(set(r) == {"id", "read"} and isinstance(r["read"], str) for r in rows)
    assert cm.load_reference(out) == {r["id"]: r["read"] for r in rows}
    # the first recorded line: what the checkpoint itself reads at the recorded ink's letters
    ink = [json.loads(line) for line in (R.TESTS / "data" / "ink.jsonl").read_text().splitlines()]
    x, _ = cm.letters(R.TESTS / "data" / "ink.jsonl")
    f = features_ref([np.asarray(s, float) for s in ink[0]["strokes"]], round(x, 4))
    with torch.no_grad():
        logp, ln = m(torch.from_numpy(f)[None], torch.tensor([len(f)]))
    assert rows[n_lines]["read"] == decode(greedy(logp, ln)[0], m.alphabet)


def test_a_model_without_the_reference_height_has_no_reference(tmp_path):
    _, ck = _ckpt(tmp_path, 5)
    with pytest.raises(SystemExit):
        R.main(["--checkpoint", str(ck), "--out", str(tmp_path / "r.jsonl")])
