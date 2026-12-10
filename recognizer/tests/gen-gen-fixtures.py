#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Regenerates tests/data/generator-tiny.json, the recorded reference of the generator's engine
(needs the trainer's environment: torch, numpy).

    cd train && uv run python ../recognizer/tests/gen-gen-fixtures.py

The model is tests/mkgen.py's (random weights, a fixed seed; the file holds its hash); the
reference is the torch definition in glassine_train/generator.py and glassine_train/genref.py:
the decoder given its inputs at every step (teacher forcing), the style encoder, the decoder
free-running with given noise, and the reference ink into chunks and a style.
Random weights only, never a trained model, go into git.
"""
import hashlib
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import torch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import mkrefs  # noqa: E402
from glassine_train import genref  # noqa: E402
from glassine_train.generator import model_from_ghg, read_ghg  # noqa: E402

SEED, SCALE = 7, 2.0
REFS = dict(lines=4, seed=2)


def r(a, d=7):
    return np.round(np.asarray(a, np.float64), d).tolist()


def main():
    tmp = Path(tempfile.mkdtemp())
    ghg = tmp / "tiny.ghg"
    subprocess.run([sys.executable, str(HERE / "mkgen.py"), str(ghg), "--seed", str(SEED), "--scale", str(SCALE)], check=True)
    g = read_ghg(ghg)
    m = model_from_ghg(g)
    cfg, rec, cs = g["cfg"], g["recipe"], g["charset"]
    nm, nclass = cfg["nmix"], len(cs) + 2
    rng = np.random.default_rng(11)
    out = {"model": {"seed": SEED, "scale": SCALE, "sha256": g["sha256"]}, "refs": REFS}
    prm = dict(sig_min=rec["sig_min"], sig_max=rec["sig_max"], bias=rec["bias"], adv=rec["adv"], pen=rec["pen"], maxpc=rec["maxpc"])

    with torch.no_grad():
        # teacher forcing
        T = 30
        w = rng.normal(0, 1, cfg["wdim"]).astype(np.float32)
        dsc = rng.normal(0, 0.3, 13).astype(np.float32)
        cur, prv, nxt = (rng.integers(0, nclass, T) for _ in range(3))
        x = rng.normal(0, 0.5, (T, 9)).astype(np.float32)
        off = rng.normal(0, 0.3, (T, 2)).astype(np.float32)
        pos = rng.normal(0, 0.5, (T, 3)).astype(np.float32)
        o, h, _ = m(torch.from_numpy(x)[None], torch.from_numpy(cur)[None], torch.from_numpy(prv)[None],
                    torch.from_numpy(nxt)[None], torch.from_numpy(w)[None], None, dsc=torch.from_numpy(dsc)[None])
        fl = m.flags(h, torch.from_numpy(off)[None], torch.from_numpy(pos)[None])
        out["teacher"] = dict(T=T, w=r(w), dsc=r(dsc), cur=cur.tolist(), prv=prv.tolist(), nxt=nxt.tolist(), x=r(x), off=r(off),
                              pos=r(pos), mdn=r(o[0].numpy()), flag=r(fl[0].numpy()))
        # encoder
        Te = 60
        ex = np.c_[rng.normal(0, 0.15, (Te, 2)), rng.random(Te) < 0.1, rng.normal(0, 0.5, Te)].astype(np.float32)
        ec = rng.integers(2, nclass, Te)
        ee = np.zeros(Te, np.float32); ee[7::9] = 1; ee[-1] = 1
        s, n = m.encode_segment(torch.from_numpy(ex), torch.from_numpy(ec), torch.from_numpy(ee))
        pooled = s / n
        out["encoder"] = dict(T=Te, x=r(ex), cid=ec.tolist(), re=ee.tolist(), pooled=r(pooled.numpy()), w=r(m.style_w(pooled).numpy()))

    # the decoder free-running with given noise
    jobs, texts = [], ["ab", "hello", "Ok.x"]
    cid = {c: i + 2 for i, c in enumerate(cs)}
    for tx in texts:
        ids = [cid[c] for c in "so"] + [cid[c] for c in tx]
        spb = [0, 0, 1] + [0] * (len(tx) - 1) + [1]
        Tn = 240
        jobs.append(dict(nc=len(ids), ids=ids, spb=spb, w=rng.normal(0, 1, cfg["wdim"]).astype(np.float32),
                         dsc=rng.normal(0, 0.3, 13).astype(np.float32), u=rng.random(Tn).astype(np.float32),
                         z=rng.normal(0, 1, (Tn, 2)).astype(np.float32)))
    res = genref.decode(m, jobs, prm)
    out["decode"] = dict(prm=prm, jobs=[dict(nc=j["nc"], ids=j["ids"], spb=j["spb"], w=r(j["w"]), dsc=r(j["dsc"]), u=r(j["u"]), z=r(j["z"]),
                                              x=r(q["x"]), y=r(q["y"]), end=q["end"], k=q["k"], o=r(np.array(q["o"])), fl=r(np.array(q["fl"])))
                                         for j, q in zip(jobs, res)])
    # reference ink: chunks and style
    samples = mkrefs.lines(REFS["lines"], REFS["seed"])
    chunks, xh = genref.sample_chunks(samples, cs, rec)
    w, d = genref.style(m, cs, chunks, rec)
    out["style"] = dict(xh=xh, nchunks=len(chunks), sizes=[len(c["x"]) for c in chunks], nchars=[len(c["cp"]) for c in chunks],
                        x=r(np.concatenate([c["x"] for c in chunks]), 5), y=r(np.concatenate([c["y"] for c in chunks]), 5),
                        end=np.concatenate([c["end"] for c in chunks]).tolist(), k=np.concatenate([c["k"] for c in chunks]).tolist(),
                        w=r(w), dsc=r(d))
    # per-letter style: the class vectors of the same reference ink, and the decoder with a style vector per character
    wc, wcn = genref.style_classes(m, cs, chunks, rec)
    out["style"]["wcn"] = wcn.tolist()
    out["style"]["wc"] = r(wc[wcn > 0])
    pjobs = []
    for tx, a in (("hello", 1.0), ("Ok.ab", 0.5)):
        ids = [cid[c] for c in "so"] + [cid[c] for c in tx]
        spb = [0, 0, 1] + [0] * (len(tx) - 1) + [1]
        Tn = 240
        pjobs.append(dict(nc=len(ids), ids=ids, spb=spb, a=a, w=w, wk=genref.per_letter(w, wc, wcn, ids, a), dsc=d,
                          u=rng.random(Tn).astype(np.float32), z=rng.normal(0, 1, (Tn, 2)).astype(np.float32)))
    pres = genref.decode(m, pjobs, prm)
    out["decode_pl"] = dict(jobs=[dict(nc=j["nc"], ids=j["ids"], spb=j["spb"], a=j["a"], wk=r(j["wk"]), u=r(j["u"]), z=r(j["z"]),
                                       x=r(q["x"]), y=r(q["y"]), end=q["end"], k=q["k"]) for j, q in zip(pjobs, pres)])
    out["refs_sha256"] = hashlib.sha256("".join(json.dumps(s, separators=(",", ":")) + "\n" for s in samples).encode()).hexdigest()
    dst = HERE / "data" / "generator-tiny.json"
    dst.write_text(json.dumps(out, separators=(",", ":")) + "\n")
    print(dst, dst.stat().st_size, "bytes;", len(chunks), "chunks;", [len(q["x"]) for q in res], "steps;",
          "per-letter:", int((wcn > 0).sum()), "classes,", [len(q["x"]) for q in pres], "steps")


if __name__ == "__main__":
    main()
