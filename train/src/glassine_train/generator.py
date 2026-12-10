"""glassine-train export-generator: a trained handwriting generator checkpoint as the model file
the recognizer's engine runs (ghg, docs/generator.md).

The architecture (id 1, "pointer decoder"): a style encoder (a BiLSTM over reference ink, its
estimates at each character's last point averaged, then standardised) and a decoder that writes
one point at a time: the character it is on (and its neighbours' embeddings), the style, the
writer's measured proportions (the 13-number descriptor) and the pen's last moves in; a mixture
density over the next move, and flags for lifting the pen and advancing to the next character
out. The torch definition below is the engine's reference: inference only, written from the
architecture, and what the tests hold the C engine to.

    glassine-train export-generator --checkpoint FILE --out FILE [--primer so]

A checkpoint is read with torch.load(weights_only=True) and exported only when its configuration,
its parameter names and shapes are exactly those of this architecture; anything else is refused.
"""

import argparse
import hashlib
import math
import struct
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

MAGIC = b"GHGN"
VERSION = 1
KIND = 3
ARCH = 1
NDSC = 13
LAYERS = 2
SIG_MIN = math.log(0.012)
SIG_MAX = 2.0
RHO_SCALE = 0.95
STEP_SCALE = 20.0
RECIPE = ["dscale", "sig_min", "sig_max", "bias", "adv", "pen", "maxpc", "ref_chars", "ref_points", "gen_chars",
          "gap", "step", "enc_points"]
# how the model was trained and is sampled (docs/generator.md)
DEFAULT_RECIPE = dict(sig_min=SIG_MIN, sig_max=SIG_MAX, bias=0.35, adv=0.5, pen=0.5, maxpc=130, ref_chars=14,
                      ref_points=420, gen_chars=10, gap=0.9, step=0.2, enc_points=1000)
CFG_KEYS = {"nchar", "variant", "emb", "wdim", "hid", "layers", "ehid", "flag_detach", "ndsc", "dscale"}
FHID = 96


class Generator(nn.Module):
    """The pointer decoder and its style encoder (inference). Parameter names are the checkpoint's."""

    def __init__(self, nchar, emb=48, wdim=64, hid=448, ehid=128, fhid=FHID, nmix=20):
        super().__init__()
        self.nmix = nmix
        self.emb = nn.Embedding(nchar, emb)
        self.e_in = nn.Linear(4 + emb, ehid)
        self.e_rnn = nn.LSTM(ehid, ehid, batch_first=True, bidirectional=True)
        self.e_out = nn.Linear(2 * ehid, wdim)
        self.e_bn = nn.BatchNorm1d(wdim)
        self.ca = nn.Linear(emb, wdim)
        self.cb = nn.Linear(wdim, wdim, bias=False)
        self.rnn = nn.LSTM(9 + 3 * emb + 2 * wdim + NDSC, hid, num_layers=LAYERS, batch_first=True)
        self.out = nn.Linear(hid, nmix * 6)
        self.flag = nn.Sequential(nn.Linear(hid + 5, fhid), nn.Tanh(), nn.Linear(fhid, 2))
        self.flag_lin = nn.Linear(hid + 5, 2)
        self.dscale = 6.0

    def encode_segment(self, rx, rc, re_):
        """one segment (T x 4 floats, T classes, T flags) -> (sum of the estimates, how many)"""
        x = torch.cat([rx, self.emb(rc)], -1)[None]
        h = F.gelu(self.e_in(x))
        o, _ = self.e_rnn(h)
        u = self.e_out(o)[0]
        sel = re_ > 0
        return u[sel].sum(0), float(sel.sum())

    def encode_segment_classes(self, rx, rc, re_):
        """one segment -> (the estimates at the characters' last points (n x wdim), their classes (n)): what the per-letter
        style averages per class (docs/generator.md, "Per-letter style")"""
        x = torch.cat([rx, self.emb(rc)], -1)[None]
        o, _ = self.e_rnn(F.gelu(self.e_in(x)))
        u = self.e_out(o)[0]
        sel = re_ > 0
        return u[sel], rc[sel]

    def style_w(self, pooled):
        return self.e_bn(pooled[None])[0]

    def dec_in(self, x, cur, prv, nxt, w, dsc):
        T = x.shape[1]
        # w: one style vector per line (B x wdim), or one per step (B x T x wdim: the per-letter style)
        wt = w if w.dim() == 3 else w.unsqueeze(1).expand(-1, T, -1)
        cs = torch.tanh(self.ca(self.emb(cur))) * self.cb(wt)
        parts = [x, self.emb(cur), self.emb(prv), self.emb(nxt), wt, cs, (dsc * self.dscale).unsqueeze(1).expand(-1, T, -1)]
        return torch.cat(parts, -1)

    def forward(self, x, cur, prv, nxt, w, state=None, dsc=None):
        h, state = self.rnn(self.dec_in(x, cur, prv, nxt, w, dsc), state)
        return self.out(h), h, state

    def flags(self, h, off, pos):
        z = torch.cat([h, off, pos], -1)
        return self.flag(z) + self.flag_lin(z)


def split_out(o, nmix, sig_min=SIG_MIN, sig_max=SIG_MAX):
    logit = o[..., :nmix]
    mu = o[..., nmix:3 * nmix].reshape(*o.shape[:-1], nmix, 2)
    ls = o[..., 3 * nmix:5 * nmix].reshape(*o.shape[:-1], nmix, 2).clamp(min=sig_min, max=sig_max)
    rho = torch.tanh(o[..., 5 * nmix:6 * nmix]) * RHO_SCALE
    return logit, mu, ls, rho


# ------------------------------------------------------------------ the file


def tensor_shapes(emb, wdim, hid, ehid, nmix, fhid, nclass):
    """name -> shape in the order of the file"""
    s = 3 * emb + 2 * wdim + NDSC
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


def write_ghg(path, tensors, charset, primer, cfg, recipe):
    """tensors: name -> array in tensor_shapes order; cfg: emb, wdim, hid, ehid, nmix, fhid"""
    cs = "".join(charset).encode()
    pr = primer.encode()
    if len(pr) > 15:
        raise ValueError("primer too long")
    hdr = MAGIC + struct.pack("<15I", VERSION, 64, ARCH, cfg["emb"], cfg["wdim"], cfg["hid"], cfg["ehid"], cfg["nmix"],
                              NDSC, len(charset) + 2, len(cs), cfg["fhid"], LAYERS, KIND, len(pr))
    body = cs + pr
    body += b"\0" * (-(64 + len(body)) % 4)
    rec = np.zeros(16, np.float32)
    for i, k in enumerate(RECIPE):
        rec[i] = recipe[k]
    parts = [rec]
    for name, shape in tensor_shapes(cfg["emb"], cfg["wdim"], cfg["hid"], cfg["ehid"], cfg["nmix"], cfg["fhid"], len(charset) + 2):
        a = np.ascontiguousarray(tensors[name], dtype="<f4")
        if a.shape != shape:
            raise ValueError(f"{name}: shape {a.shape}, expected {shape}")
        parts.append(a.reshape(-1))
    data = np.concatenate(parts).astype("<f4")
    if not np.isfinite(data).all():
        raise ValueError("a weight is not finite")
    Path(path).write_bytes(hdr + body + data.tobytes())


def read_ghg(path):
    """-> dict(cfg, charset, primer, recipe, tensors (name -> float32 array)), refusing what isn't a ghg file of version 1"""
    b = Path(path).read_bytes()
    if len(b) < 64 or b[:4] != MAGIC:
        raise ValueError("not a generator file")
    w = struct.unpack("<15I", b[4:64])
    ver, hdr, arch, emb, wdim, hid, ehid, nmix, ndsc, nclass, csb, fhid, layers, kind, prb = w
    if ver != VERSION or hdr != 64 or arch != ARCH or kind != KIND or ndsc != NDSC or layers != LAYERS:
        raise ValueError("a generator of another version or architecture")
    cs = b[64:64 + csb].decode()
    pr = b[64 + csb:64 + csb + prb].decode()
    off = (64 + csb + prb + 3) // 4 * 4
    if len(cs) != nclass - 2:
        raise ValueError("charset does not fit the classes")
    cfg = dict(emb=emb, wdim=wdim, hid=hid, ehid=ehid, nmix=nmix, fhid=fhid)
    data = np.frombuffer(b, "<f4", offset=off)
    shapes = tensor_shapes(emb, wdim, hid, ehid, nmix, fhid, nclass)
    need = 16 + sum(int(np.prod(s)) for _, s in shapes)
    if len(data) != need or (len(b) - off) % 4:
        raise ValueError("size doesn't match the header")
    recipe = {k: float(data[i]) for i, k in enumerate(RECIPE)}
    i = 16
    tensors = {}
    for name, s in shapes:
        n = int(np.prod(s))
        tensors[name] = data[i:i + n].reshape(s).astype(np.float32)
        i += n
    return dict(cfg=cfg, charset=list(cs), primer=pr, recipe=recipe, tensors=tensors, sha256=hashlib.sha256(b).hexdigest())


def model_from_ghg(g):
    """the torch reference model of a ghg file (eval mode); its output equals the C engine's"""
    c, t = g["cfg"], g["tensors"]
    nclass = len(g["charset"]) + 2
    m = Generator(nclass, c["emb"], c["wdim"], c["hid"], c["ehid"], c["fhid"], c["nmix"])
    m.dscale = g["recipe"]["dscale"]
    T = lambda a: torch.from_numpy(np.ascontiguousarray(a))
    sd = {
        "emb.weight": T(t["emb"]),
        "e_in.weight": T(t["e_in_w"]), "e_in.bias": T(t["e_in_b"]),
        "e_rnn.weight_ih_l0": T(t["e_ih_f"]), "e_rnn.weight_hh_l0": T(t["e_hh_f"]), "e_rnn.bias_ih_l0": T(t["e_b_f"]),
        "e_rnn.bias_hh_l0": torch.zeros(4 * c["ehid"]),
        "e_rnn.weight_ih_l0_reverse": T(t["e_ih_b"]), "e_rnn.weight_hh_l0_reverse": T(t["e_hh_b"]),
        "e_rnn.bias_ih_l0_reverse": T(t["e_b_b"]), "e_rnn.bias_hh_l0_reverse": torch.zeros(4 * c["ehid"]),
        "e_out.weight": T(t["e_out_w"]), "e_out.bias": T(t["e_out_b"]),
        # the file holds the standardisation folded: w = pooled * scale + shift
        "e_bn.weight": T(t["bn_scale"]) * math.sqrt(1.0 + 1e-5), "e_bn.bias": T(t["bn_shift"]),
        "e_bn.running_mean": torch.zeros(c["wdim"]), "e_bn.running_var": torch.ones(c["wdim"]),
        "e_bn.num_batches_tracked": torch.tensor(0),
        "ca.weight": T(t["ca_w"]), "ca.bias": T(t["ca_b"]), "cb.weight": T(t["cb_w"]),
        "rnn.weight_ih_l0": T(t["l0_ih"]), "rnn.weight_hh_l0": T(t["l0_hh"]), "rnn.bias_ih_l0": T(t["l0_b"]),
        "rnn.bias_hh_l0": torch.zeros(4 * c["hid"]),
        "rnn.weight_ih_l1": T(t["l1_ih"]), "rnn.weight_hh_l1": T(t["l1_hh"]), "rnn.bias_ih_l1": T(t["l1_b"]),
        "rnn.bias_hh_l1": torch.zeros(4 * c["hid"]),
        "out.weight": T(t["out_w"]), "out.bias": T(t["out_b"]),
        "flag.0.weight": T(t["fl_w"]), "flag.0.bias": T(t["fl_b"]), "flag.2.weight": T(t["fl2_w"]), "flag.2.bias": T(t["fl2_b"]),
        "flag_lin.weight": T(t["fll_w"]), "flag_lin.bias": T(t["fll_b"]),
    }
    m.load_state_dict(sd)
    return m.eval()


# ------------------------------------------------------------------ the converter


def expected_state(cfg, nmix=20):
    """the checkpoint's parameter names and shapes for a configuration of the architecture"""
    emb, wdim, hid, ehid = cfg["emb"], cfg["wdim"], cfg["hid"], cfg["ehid"]
    s = 9 + 3 * emb + 2 * wdim + NDSC
    sh = {
        "emb.weight": (cfg["nchar"], emb),
        "e_in.weight": (ehid, 4 + emb), "e_in.bias": (ehid,),
        "e_out.weight": (wdim, 2 * ehid), "e_out.bias": (wdim,),
        "e_bn.weight": (wdim,), "e_bn.bias": (wdim,), "e_bn.running_mean": (wdim,), "e_bn.running_var": (wdim,),
        "e_bn.num_batches_tracked": (),
        "ca.weight": (wdim, emb), "ca.bias": (wdim,), "cb.weight": (wdim, wdim),
        "rnn.weight_ih_l0": (4 * hid, s), "rnn.weight_hh_l0": (4 * hid, hid), "rnn.bias_ih_l0": (4 * hid,), "rnn.bias_hh_l0": (4 * hid,),
        "rnn.weight_ih_l1": (4 * hid, hid), "rnn.weight_hh_l1": (4 * hid, hid), "rnn.bias_ih_l1": (4 * hid,), "rnn.bias_hh_l1": (4 * hid,),
        "out.weight": (6 * nmix, hid), "out.bias": (6 * nmix,),
        "flag.0.weight": (FHID, hid + 5), "flag.0.bias": (FHID,), "flag.2.weight": (2, FHID), "flag.2.bias": (2,),
        "flag_lin.weight": (2, hid + 5), "flag_lin.bias": (2,),
    }
    for sfx in ("", "_reverse"):
        sh[f"e_rnn.weight_ih_l0{sfx}"] = (4 * ehid, ehid)
        sh[f"e_rnn.weight_hh_l0{sfx}"] = (4 * ehid, ehid)
        sh[f"e_rnn.bias_ih_l0{sfx}"] = (4 * ehid,)
        sh[f"e_rnn.bias_hh_l0{sfx}"] = (4 * ehid,)
    return sh


def load_checkpoint(path):
    """-> (cfg, state dict of numpy float32, charset); refuses a checkpoint that isn't this architecture exactly"""
    ck = torch.load(path, weights_only=True, map_location="cpu")
    if not isinstance(ck, dict) or not {"state", "cfg", "chars"} <= set(ck):
        raise ValueError("not a generator checkpoint (state, cfg, chars)")
    cfg = ck["cfg"]
    if not isinstance(cfg, dict) or set(cfg) != CFG_KEYS:
        raise ValueError(f"unknown configuration keys: {sorted(set(cfg) ^ CFG_KEYS) if isinstance(cfg, dict) else cfg}")
    if cfg["variant"] != "E":
        raise ValueError(f"architecture variant {cfg['variant']!r} is not known")
    if cfg["layers"] != LAYERS or cfg["ndsc"] != NDSC:
        raise ValueError(f"layers {cfg['layers']}, descriptor {cfg['ndsc']}: not this architecture")
    chars = ck["chars"]
    if not isinstance(chars, list) or not all(isinstance(c, str) and len(c) == 1 for c in chars) or len(set(chars)) != len(chars):
        raise ValueError("the character set is not a list of distinct characters")
    if cfg["nchar"] != len(chars) + 2:
        raise ValueError("nchar does not match the character set")
    if " " in chars or any(ord(c) < 0x20 or ord(c) == 0x7F for c in chars):
        raise ValueError("the character set has a space or a control character")
    nmix = ck["state"]["out.bias"].shape[0] // 6 if "out.bias" in ck["state"] else 0
    want = expected_state(cfg, nmix)
    sd = ck["state"]
    if set(sd) != set(want):
        raise ValueError(f"parameters differ from the architecture: {sorted(set(sd) ^ set(want))}")
    for k, shp in want.items():
        if tuple(sd[k].shape) != shp:
            raise ValueError(f"{k}: shape {tuple(sd[k].shape)}, expected {shp}")
    if not (1 <= nmix <= 64) or 6 * nmix != sd["out.bias"].shape[0]:
        raise ValueError("mixture size out of range")
    return cfg, {k: v.numpy().astype(np.float32) for k, v in sd.items()}, chars, nmix


def export_generator(checkpoint, out, primer="so"):
    cfg, sd, chars, nmix = load_checkpoint(checkpoint)
    for c in primer:
        if c not in chars:
            raise ValueError(f"the primer's character {c!r} is not in the character set")
    bn_scale = sd["e_bn.weight"] / np.sqrt(sd["e_bn.running_var"].astype(np.float64) + 1e-5).astype(np.float32)
    t = {
        "emb": sd["emb.weight"],
        "l0_ih": sd["rnn.weight_ih_l0"], "l0_hh": sd["rnn.weight_hh_l0"], "l0_b": sd["rnn.bias_ih_l0"] + sd["rnn.bias_hh_l0"],
        "l1_ih": sd["rnn.weight_ih_l1"], "l1_hh": sd["rnn.weight_hh_l1"], "l1_b": sd["rnn.bias_ih_l1"] + sd["rnn.bias_hh_l1"],
        "out_w": sd["out.weight"], "out_b": sd["out.bias"],
        "fl_w": sd["flag.0.weight"], "fl_b": sd["flag.0.bias"], "fl2_w": sd["flag.2.weight"], "fl2_b": sd["flag.2.bias"],
        "fll_w": sd["flag_lin.weight"], "fll_b": sd["flag_lin.bias"],
        "ca_w": sd["ca.weight"], "ca_b": sd["ca.bias"], "cb_w": sd["cb.weight"],
        "e_in_w": sd["e_in.weight"], "e_in_b": sd["e_in.bias"],
        "e_ih_f": sd["e_rnn.weight_ih_l0"], "e_hh_f": sd["e_rnn.weight_hh_l0"],
        "e_b_f": sd["e_rnn.bias_ih_l0"] + sd["e_rnn.bias_hh_l0"],
        "e_ih_b": sd["e_rnn.weight_ih_l0_reverse"], "e_hh_b": sd["e_rnn.weight_hh_l0_reverse"],
        "e_b_b": sd["e_rnn.bias_ih_l0_reverse"] + sd["e_rnn.bias_hh_l0_reverse"],
        "e_out_w": sd["e_out.weight"], "e_out_b": sd["e_out.bias"],
        "bn_scale": bn_scale,
        "bn_shift": sd["e_bn.bias"] - sd["e_bn.running_mean"] * bn_scale,
    }
    recipe = dict(DEFAULT_RECIPE, dscale=float(cfg["dscale"]))
    mcfg = dict(emb=cfg["emb"], wdim=cfg["wdim"], hid=cfg["hid"], ehid=cfg["ehid"], nmix=nmix, fhid=FHID)
    write_ghg(out, t, chars, primer, mcfg, recipe)
    return read_ghg(out)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="glassine-train export-generator",
                                 description="a generator checkpoint as a model file for the recognizer's engine")
    ap.add_argument("--checkpoint", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--primer", default="so", help="written before each chunk and dropped (characters of the model)")
    a = ap.parse_args(argv)
    try:
        g = export_generator(a.checkpoint, a.out, a.primer)
    except (ValueError, KeyError, OSError, RuntimeError) as e:
        raise SystemExit(f"export-generator: {e}")
    print(f"{a.out}: {len(g['charset'])} characters, sha256 {g['sha256']}")
