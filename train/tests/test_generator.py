"""The generator exporter (glassine-train export-generator): a checkpoint of the architecture
becomes a ghg file whose reference model gives the checkpoint's outputs (gate order, summed
biases and the folded standardisation are right), the file reads back as written, and a
checkpoint of another architecture is refused with the reason. Random weights only."""

import numpy as np
import pytest
import torch

from glassine_train import cli
from glassine_train.generator import Generator, export_generator, load_checkpoint, model_from_ghg, read_ghg

CHARS = list("abcdefghijklmnopqrstuvwxyzABC.,")


def _checkpoint(path, **over):
    torch.manual_seed(3)
    m = Generator(len(CHARS) + 2, emb=8, wdim=8, hid=16, ehid=8, nmix=4)
    with torch.no_grad():
        m.e_bn.running_mean.normal_(0, 0.5)
        m.e_bn.running_var.uniform_(0.5, 2.0)
        m.e_bn.weight.normal_(1, 0.2)
        m.e_bn.bias.normal_(0, 0.2)
    cfg = dict(nchar=len(CHARS) + 2, variant="E", emb=8, wdim=8, hid=16, layers=2, ehid=8, flag_detach=True, ndsc=13, dscale=6.0)
    cfg.update(over.pop("cfg", {}))
    ck = dict(state=over.pop("state", m.state_dict()), cfg=cfg, chars=over.pop("chars", CHARS))
    torch.save(ck, path)
    return m.eval()


def test_export_matches_checkpoint(tmp_path):
    m = _checkpoint(tmp_path / "c.pt")
    g = export_generator(tmp_path / "c.pt", tmp_path / "g.ghg")
    assert g["charset"] == CHARS and g["primer"] == "so" and g["cfg"]["nmix"] == 4
    r = model_from_ghg(read_ghg(tmp_path / "g.ghg"))
    rng = np.random.default_rng(1)
    T = 12
    x = torch.from_numpy(rng.normal(0, 0.5, (1, T, 9)).astype(np.float32))
    ids = [torch.from_numpy(rng.integers(0, len(CHARS) + 2, (1, T))) for _ in range(3)]
    w = torch.from_numpy(rng.normal(0, 1, (1, 8)).astype(np.float32))
    d = torch.from_numpy(rng.normal(0, 0.3, (1, 13)).astype(np.float32))
    with torch.no_grad():
        a = m(x, *ids, w, None, dsc=d)[0]
        b = r(x, *ids, w, None, dsc=d)[0]
        assert (a - b).abs().max() < 1e-5
        ex = torch.from_numpy(rng.normal(0, 0.3, (30, 4)).astype(np.float32))
        ec = torch.from_numpy(rng.integers(2, len(CHARS) + 2, 30))
        ee = torch.zeros(30)
        ee[5::7] = 1
        pa, _ = m.encode_segment(ex, ec, ee)
        pb, _ = r.encode_segment(ex, ec, ee)
        assert (m.style_w(pa / 5) - r.style_w(pb / 5)).abs().max() < 1e-5


def test_cli_and_refusals(tmp_path, capsys):
    _checkpoint(tmp_path / "c.pt")
    cli.main(["export-generator", "--checkpoint", str(tmp_path / "c.pt"), "--out", str(tmp_path / "g.ghg")])
    assert "31 characters" in capsys.readouterr().out
    assert (tmp_path / "g.ghg").read_bytes()[:4] == b"GHGN"
    with pytest.raises(SystemExit, match="primer"):
        cli.main(["export-generator", "--checkpoint", str(tmp_path / "c.pt"), "--out", str(tmp_path / "x.ghg"), "--primer", "é"])


@pytest.mark.parametrize("over,why", [
    (dict(cfg=dict(variant="D")), "variant"),
    (dict(cfg=dict(layers=3)), "layers"),
    (dict(cfg=dict(extra=1)), "keys"),
    (dict(cfg=dict(nchar=5)), "nchar"),
    (dict(chars=CHARS[:-1] + ["a"]), "distinct"),
])
def test_refuses_unknown(tmp_path, over, why):
    _checkpoint(tmp_path / "c.pt", **over)
    with pytest.raises(ValueError):
        load_checkpoint(tmp_path / "c.pt")


def test_refuses_changed_parameters(tmp_path):
    m = Generator(len(CHARS) + 2, emb=8, wdim=8, hid=16, ehid=8, nmix=4)
    sd = dict(m.state_dict())
    sd["extra.weight"] = torch.zeros(1)
    _checkpoint(tmp_path / "a.pt", state=sd)
    with pytest.raises(ValueError, match="parameters differ"):
        load_checkpoint(tmp_path / "a.pt")
    sd = dict(m.state_dict())
    sd["out.weight"] = torch.zeros(5, 16)
    _checkpoint(tmp_path / "b.pt", state=sd)
    with pytest.raises(ValueError, match="shape"):
        load_checkpoint(tmp_path / "b.pt")


def test_refuses_foreign_files(tmp_path):
    torch.save({"state": {}}, tmp_path / "n.pt")
    with pytest.raises(ValueError, match="not a generator checkpoint"):
        load_checkpoint(tmp_path / "n.pt")
    (tmp_path / "x.ghg").write_bytes(b"GHWM" + bytes(100))
    with pytest.raises(ValueError, match="not a generator file"):
        read_ghg(tmp_path / "x.ghg")


# ---- architecture 2 (glassine_train.genline, recognizer/tools/ckpt2ghg.py): random weights only

import importlib.util  # noqa: E402
import os  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

from glassine_train import genline  # noqa: E402

REC = Path(__file__).resolve().parents[2] / "recognizer"
LCHARS = list("abcdefghijklmnopqrstuvwxyz.,")
LCFG = dict(d=16, ce=8, gh=8, h1=16, h2=24, heads=2, g27=True, g30=True, g34=True, g35=True)


def _line_checkpoint(path, cfg=None, extra=None, drop=None):
    c = dict(d=16, ce=8, gh=8, h1=16, h2=24, heads=2, nmix=20, nclass=len(LCHARS) + 1, kin=3, win=4)
    torch.manual_seed(5)
    m = genline.LineModel(c, LCHARS)
    st = {k: v.clone().normal_(0, 0.3) for k, v in m.state_dict().items()}
    st["flag.weight"] = torch.zeros(2, 24)          # a training-only head: left out
    st.update(extra or {})
    for k in drop or ():
        del st[k]
    torch.save(dict(state=st, cfg=dict(LCFG, **(cfg or {})), chars=LCHARS), path)
    return st


def _convert(ck, out, *args):
    return subprocess.run([sys.executable, str(REC / "tools" / "ckpt2ghg.py"), str(ck), str(out), *args], capture_output=True, text=True)


def test_line_checkpoint_round_trip(tmp_path):
    st = _line_checkpoint(tmp_path / "c.pt")
    p = _convert(tmp_path / "c.pt", tmp_path / "g.ghg", "--check", "--line-chars", "30")
    assert p.returncode == 0, p.stderr
    assert "round trip ok" in p.stdout
    assert os.stat(tmp_path / "g.ghg").st_mode & 0o777 == 0o600
    g = genline.read_ghg(tmp_path / "g.ghg")
    assert g["charset"] == LCHARS and g["recipe"]["line_chars"] == 30 and g["cfg"]["nclass"] == len(LCHARS) + 1
    for k, v in g["tensors"].items():
        assert np.array_equal(v, st[k].numpy()), k
    assert "flag.weight" not in g["tensors"]


@pytest.mark.parametrize("kind", ["extra", "missing", "cfg", "shape"])
def test_line_checkpoint_refused(tmp_path, kind):
    if kind == "extra":
        _line_checkpoint(tmp_path / "c.pt", extra={"other.weight": torch.zeros(3)})
    elif kind == "missing":
        _line_checkpoint(tmp_path / "c.pt", drop=["gnull"])
    elif kind == "cfg":
        _line_checkpoint(tmp_path / "c.pt", cfg={"g35": False})
    else:
        _line_checkpoint(tmp_path / "c.pt", extra={"gnull": torch.zeros(17)})
    p = _convert(tmp_path / "c.pt", tmp_path / "g.ghg")
    assert p.returncode != 0 and not (tmp_path / "g.ghg").exists()


def test_mkgen2_writes_the_file_genline_reads(tmp_path):
    spec = importlib.util.spec_from_file_location("mkgen2", REC / "tests" / "mkgen2.py")
    mk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mk)
    c = dict(d=16, ce=8, gh=8, h1=16, h2=24, heads=2, nmix=4, nclass=len(mk.CHARSET) + 1, kin=3, win=2)
    assert [(n, tuple(s)) for n, s in mk.shapes(c)] == [(n, tuple(s)) for n, s in genline.tensor_shapes(c)]
    assert mk.RECIPE == genline.RECIPE
    subprocess.run([sys.executable, str(REC / "tests" / "mkgen2.py"), str(tmp_path / "t.ghg"), "--seed", "3"], check=True)
    g = genline.read_ghg(tmp_path / "t.ghg")
    genline.model_from_ghg(g)
