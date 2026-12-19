"""Architecture 2 of the handwriting generator (docs/generator.md, "Architecture 2"): the line decoder with reference
tokens and a letter plan. This is the engine's reference in torch (inference only) and the file format (ghg version 2).

The model writes a line of text point by point (a mixture density over the next pen move, two LSTM layers) under a
hard pointer that moves by a PLAN worked out before drawing from the writer's own reference lines: per letter the
number of points (its ink length, points are 0.2 x-heights apart), whether the pen lifts after it and where it lifts
inside it. The writer's style comes in as reference TOKENS: every character of their reference lines, encoded on its
own (a bidirectional GRU over its points and a few measures of it), attended to at every step (over all tokens, and
over the tokens of the character being drawn), beside an attention over the text around the pointer. The decoder is
conditioned on the writer's style as in Kotani, Tellex and Tompkin, "Generating Handwriting via Decoupled Style
Descriptors" (ECCV 2020); this is an own implementation, written from the architecture.

What the C engine (recognizer/src/hw/gen2.c) must equal: rows from reference ink (rows_from_samples), the tokens
(LineModel.tokens), the plan (Planner), the decoder given its inputs (LineModel.teacher) and run with given noise
(sample). Float32 as the engine stores, float64 where it uses double (the plan).
"""

import hashlib
import math
import struct
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

MAGIC = b"GHGN"
VERSION = 2
ARCH = 2
KIND = 3
NDI, NPL, NGL, NST, NIF, NPF = 12, 12, 8, 4, 14, 5     # step inputs, plan inputs, global / step extras, instance and point features
RECIPE = ["bias", "samebias", "sig_min", "sig_max", "cap", "sc", "maxch", "step", "line_chars", "minpool", "gap"]
DEFAULT_RECIPE = dict(bias=0.75, samebias=0.0, sig_min=math.log(0.02), sig_max=4.0, cap=90, sc=5.0, maxch=80, step=0.2,
                      line_chars=40, minpool=4, gap=0.8)
LOW = "acemnorsuvwxz"
BIG = 1e6


def tensor_shapes(c):
    """name -> shape in the order of the file; c: d, ce, gh, h1, h2, heads, nmix, nclass, win"""
    d, ce, gh, h1, h2, nc = c["d"], c["ce"], c["gh"], c["h1"], c["h2"], c["nclass"]
    att = lambda p, dq: [(p + ".q.weight", (d, dq)), (p + ".q.bias", (d,)), (p + ".k.weight", (d, d)), (p + ".k.bias", (d,)),
                         (p + ".v.weight", (d, d)), (p + ".v.bias", (d,)), (p + ".o.weight", (d, d)), (p + ".o.bias", (d,))]
    gru = []
    for sfx in ("", "_reverse"):
        gru += [("gru.weight_ih_l0" + sfx, (3 * gh, NPF)), ("gru.weight_hh_l0" + sfx, (3 * gh, gh)),
                ("gru.bias_ih_l0" + sfx, (3 * gh,)), ("gru.bias_hh_l0" + sfx, (3 * gh,))]
    return ([("null", (3, d)), ("wbias", (c["heads"], 2 * c["win"] + 1)), ("gnull", (d,))] + gru +
            [("tcemb.weight", (nc, d)), ("tokr.0.weight", (d, 4 * gh + NIF)), ("tokr.0.bias", (d,)), ("tokr.2.weight", (d, d)),
             ("tokr.2.bias", (d,)), ("cemb.weight", (nc, ce)), ("xin.weight", (d, NDI + 3 * ce + NGL + NST)), ("xin.bias", (d,)),
             ("xpl.weight", (d, NPL)),
             ("l1.weight_ih_l0", (4 * h1, d)), ("l1.weight_hh_l0", (4 * h1, h1)), ("l1.bias_ih_l0", (4 * h1,)), ("l1.bias_hh_l0", (4 * h1,)),
             ("temb.weight", (nc, d)), ("tsp.weight", (2, d))] +
            att("a_ref", h1 + ce) + att("a_gate", h1 + ce) + att("a_ctx", h1 + ce) + att("a_txt", h1) +
            [("l2.weight_ih_l0", (4 * h2, d + h1 + 3 * d)), ("l2.weight_hh_l0", (4 * h2, h2)), ("l2.bias_ih_l0", (4 * h2,)),
             ("l2.bias_hh_l0", (4 * h2,)), ("mdn.weight", (6 * c["nmix"], h2)), ("mdn.bias", (6 * c["nmix"],))])


def write_ghg(path, tensors, charset, cfg, recipe, mode=0o644):
    """tensors: name -> array (tensor_shapes); charset: the characters (class i is charset[i], class len is 'none')"""
    cs = "".join(charset).encode()
    c = dict(cfg, nclass=len(charset) + 1)
    hdr = MAGIC + struct.pack("<15I", VERSION, 64, ARCH, c["d"], c["ce"], c["gh"], c["h1"], c["h2"], c["heads"], c["nmix"],
                              c["nclass"], len(cs), c["kin"], KIND, c["win"])
    body = cs + b"\0" * (-(64 + len(cs)) % 4)
    rec = np.zeros(16, np.float32)
    for i, k in enumerate(RECIPE):
        rec[i] = recipe[k]
    parts = [rec]
    for name, shape in tensor_shapes(c):
        a = np.ascontiguousarray(tensors[name], dtype="<f4")
        if a.shape != tuple(shape):
            raise ValueError(f"{name}: shape {a.shape}, expected {shape}")
        parts.append(a.reshape(-1))
    data = np.concatenate(parts).astype("<f4")
    if not np.isfinite(data).all():
        raise ValueError("a weight is not finite")
    import os
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "wb") as f:
        f.write(hdr + body + data.tobytes())
    os.chmod(path, mode)


def read_ghg(path):
    """-> dict(cfg, charset, recipe, tensors, sha256), refusing what isn't a ghg file of version 2"""
    b = Path(path).read_bytes()
    if len(b) < 64 or b[:4] != MAGIC:
        raise ValueError("not a generator file")
    w = struct.unpack("<15I", b[4:64])
    ver, hdr, arch, d, ce, gh, h1, h2, heads, nmix, nclass, csb, kin, kind, win = w
    if ver != VERSION or hdr != 64 or arch != ARCH or kind != KIND:
        raise ValueError("a generator of another version or architecture")
    cs = b[64:64 + csb].decode()
    off = (64 + csb + 3) // 4 * 4
    if len(cs) != nclass - 1:
        raise ValueError("charset does not fit the classes")
    cfg = dict(d=d, ce=ce, gh=gh, h1=h1, h2=h2, heads=heads, nmix=nmix, nclass=nclass, kin=kin, win=win)
    data = np.frombuffer(b, "<f4", offset=off)
    shapes = tensor_shapes(cfg)
    if len(data) != 16 + sum(int(np.prod(s)) for _, s in shapes):
        raise ValueError("size doesn't match the header")
    recipe = {k: float(data[i]) for i, k in enumerate(RECIPE)}
    i, tensors = 16, {}
    for name, s in shapes:
        n = int(np.prod(s))
        tensors[name] = data[i:i + n].reshape(s).astype(np.float32)
        i += n
    return dict(cfg=cfg, charset=list(cs), recipe=recipe, tensors=tensors, sha256=hashlib.sha256(b).hexdigest())


# ------------------------------------------------------------------ reference ink -> rows -> tokens


def prep_row(text, rs, cidx, maxch=80):
    """a line's resampled points [(x, y, label (text index), end)] -> the row the model reads (characters in order,
    their points contiguous), or None: a character of the text that is not a space and the model doesn't write, one
    without points, or one of more than maxch points"""
    idx = [i for i, c in enumerate(text) if c != " "]
    if not idx or any(text[i] not in cidx for i in idx) or not rs:
        return None
    pos = {i: t for t, i in enumerate(idx)}
    lab = np.array([p[2] for p in rs], np.int64)
    if any(int(v) not in pos for v in np.unique(lab)) or len(np.unique(lab)) != len(idx) or (np.diff(lab) < 0).any():
        return None
    tok = np.array([pos[int(v)] for v in lab], np.int64)
    cs = np.r_[0, np.nonzero(np.diff(tok))[0] + 1]
    ce = np.r_[cs[1:], len(tok)]
    if (ce - cs).max() > maxch:
        return None
    return dict(pts=np.array([(p[0], p[1]) for p in rs], np.float32), end=np.array([bool(p[3]) for p in rs]), tok=tok, cs=cs, ce=ce,
                cid=np.array([cidx[text[i]] for i in idx], np.int64),
                sp=np.array([1 if i > 0 and text[i - 1] == " " else 0 for i in idx], np.int64), text=text)


def rows_from_samples(samples, charset, step=0.2, maxch=80):
    """reference samples -> (rows, the writer's x-height): the lines in the model's frame as the C engine makes them
    (genref.sample_lines: arc-length cuts), each line whole"""
    from . import genref
    lines, wxh = genref.sample_lines(samples)
    if not (wxh > 0 and math.isfinite(wxh)):
        return [], float("nan")
    cidx = {c: i for i, c in enumerate(charset)}
    rows = []
    for L in lines:
        if not math.isfinite(L["base"]):
            continue
        r = prep_row(L["text"], genref.line_points(L, wxh, step), cidx, maxch)
        if r is not None:
            rows.append(r)
    return rows, wxh


def word_pos(sp, t):
    n = len(sp)
    st = t == 0 or sp[t] == 1
    en = t == n - 1 or sp[t + 1] == 1
    i = t
    while i > 0 and sp[i] == 0:
        i -= 1
    return [float(st and en), float(st and not en), float(not st and not en), float(en and not st)], min(t - i, 7) / 7.0


def instances(row, sc=5.0):
    """every character of a row: (point features (n, 5), instance features (14), class)"""
    P, end, out = row["pts"], row["end"], []
    for t in range(len(row["cid"])):
        s, e = int(row["cs"][t]), int(row["ce"][t])
        q = P[s:e]
        up = np.r_[True if s == 0 else bool(end[s - 1]), end[s:e - 1]].astype(np.float32)
        d = np.vstack([np.zeros((1, 2), np.float32), np.diff(q, axis=0)]) * np.float32(sc)
        f = np.c_[d, up, q[:, 1], q[:, 0] - q[0, 0]].astype(np.float32)
        gap = float(q[:, 0].min() - P[int(row["cs"][t - 1]):int(row["ce"][t - 1]), 0].max()) if t > 0 else 0.0
        wp, wi = word_pos(row["sp"], t)
        g = [float(np.ptp(q[:, 0])), float(np.ptp(q[:, 1])), float(q[:, 1].min()), float(q[:, 1].max()), (e - s) / 20.0, gap, *wp, wi,
             float(row["sp"][t]), float(q[0, 1]), float(q[-1, 1])]
        out.append((f, np.array(g, np.float32), int(row["cid"][t])))
    return out


def word_gap(rows, fallback):
    """the writer's word gap: the median over the rows of the x distance from a word's last ink to the next word's first ink
    (as the model's training lines were joined), clipped to 0.3 .. 2.5 x-heights; fallback without one"""
    g = []
    for r in rows:
        for t in range(1, len(r["cid"])):
            if r["sp"][t]:
                a = r["pts"][int(r["cs"][t - 1]):int(r["ce"][t - 1]), 0].max()
                b = r["pts"][int(r["cs"][t]):int(r["ce"][t]), 0].min()
                g.append(float(b) - float(a))
    return float(np.clip(np.median(g), 0.3, 2.5)) if g else float(fallback)


# ------------------------------------------------------------------ the plan


class Planner:
    """The letter plan from the writer's own reference rows (no training, no table of other writers).
    Lift after letter k: forced before a space and at the end, else the writer's majority after that character inside
    a word (>= 2 instances), else their overall rate. Length: the median points of their instances of the character with
    that lift state (>= 2), else of all of them, else the median of all their letters; then, by position, the median of
    the word-first instances (line-first and later word-first) or of the other instances (same lift state if >= 2, else
    all if >= 2). Strokes: the writer's most frequent stroke count for the character (smallest on a tie) from the
    narrowest pool with >= minpool instances (same word position and lift state; same word position; the character
    anywhere, >= 1), the length scaled by (median points with that count / median points of all in the pool), the inner
    lifts after the median share of each stroke (at most kin). Medians as numpy's; rounding half to even."""

    def __init__(s, rows, kin=3, minpool=4):
        s.kin, s.minpool = kin, minpool
        s.n, s.n2, s.n3 = {}, {}, {}
        for r in rows:
            m = len(r["cid"])
            for t in range(m):
                c = int(r["cid"][t]); a, b = int(r["cs"][t]), int(r["ce"][t]); n = b - a
                e = np.asarray(r["end"][a:b], bool); lf = bool(e[-1])
                mid = t + 1 < m and r["sp"][t + 1] == 0
                s.n.setdefault(c, []).append((n, lf, mid))
                first = bool(t == 0 or r["sp"][t] == 1)
                st = [int(v) for v in np.diff([0] + list(np.nonzero(e[:-1])[0] + 1) + [n])]
                for key in ((c, first, lf), (c, first, None), (c, None, None)):
                    s.n2.setdefault(key, []).append(st)
                pos = 0 if t == 0 else (1 if r["sp"][t] == 1 else 2)
                s.n3.setdefault((c, pos), []).append((n, lf))
        mids = [lf for v in s.n.values() for _, lf, md in v if md]
        s.rate = float(np.mean(mids)) if mids else 1.0
        s.allmed = float(np.median([n for v in s.n.values() for n, _, _ in v])) if s.n else 8.0

    @staticmethod
    def pattern(pool):
        cnt = {}
        for q in pool:
            cnt[len(q)] = cnt.get(len(q), 0) + 1
        ks = sorted(cnt)
        m = max(ks, key=lambda v: cnt[v])
        sub = [q for q in pool if len(q) == m]
        sh = np.median(np.array([[v / sum(q) for v in q] for q in sub]), 0)
        return float(np.median([sum(q) for q in sub])) / float(np.median([sum(q) for q in pool])), sh / sh.sum()

    def plan(s, cids, sp):
        """-> (points per letter, lift after each letter, inner lifts per letter (points from the letter's start))"""
        m = len(cids)
        L = np.zeros(m, np.float32); lift = np.zeros(m, np.float32)
        for k, c in enumerate(cids):
            c = int(c); forced = k == m - 1 or sp[k + 1] == 1
            inst = s.n.get(c, [])
            mid = [lf for _, lf, md in inst if md]
            lf = True if forced else ((np.mean(mid) >= 0.5) if len(mid) >= 2 else (s.rate >= 0.5))
            same = [n for n, l2, _ in inst if l2 == lf]
            pool = same if len(same) >= 2 else [n for n, _, _ in inst]
            v = float(np.median(pool)) if pool else s.allmed
            L[k] = max(2.0, round(v)); lift[k] = float(lf)
        for k, c in enumerate(cids):
            c = int(c); wf = k == 0 or sp[k] == 1
            inst = s.n3.get((c, 0), []) + s.n3.get((c, 1), []) if wf else s.n3.get((c, 2), [])
            same = [n for n, l2 in inst if l2 == bool(lift[k])]
            pool = same if len(same) >= 2 else ([n for n, _ in inst] if len(inst) >= 2 else None)
            if pool is not None:
                L[k] = max(2.0, round(float(np.median(pool))))
        inner = []
        for k, c in enumerate(cids):
            c = int(c); first = bool(k == 0 or sp[k] == 1); pool = None
            for key, mn in (((c, first, bool(lift[k])), s.minpool), ((c, first, None), s.minpool), ((c, None, None), 1)):
                if len(s.n2.get(key, [])) >= mn:
                    pool = s.n2[key]
                    break
            if pool is None:
                inner.append([])
                continue
            q, sh = s.pattern(pool)
            tot = max(2.0, round(float(L[k]) * q)); L[k] = tot
            cum = np.round(np.cumsum(sh)[:-1] * tot).astype(int)
            inner.append(sorted({int(v) for v in cum if 1 <= v < tot})[:s.kin])
        return L, lift, inner


# ------------------------------------------------------------------ the model


class Attn(nn.Module):
    def __init__(s, dq, d, h):
        super().__init__()
        s.h, s.d = h, d
        s.q, s.k, s.v, s.o = nn.Linear(dq, d), nn.Linear(d, d), nn.Linear(d, d), nn.Linear(d, d)

    def kv(s, X):
        S = X.shape[0]
        return s.k(X).view(S, s.h, -1).transpose(0, 1), s.v(X).view(S, s.h, -1).transpose(0, 1)

    def __call__(s, Q, KV, add):
        """Q (T, dq); KV (h, S, dh) each; add (h or 1, T, S) additive (-inf: masked)"""
        k, v = KV
        T = Q.shape[0]
        q = s.q(Q).view(T, s.h, -1).transpose(0, 1)
        lg = q @ k.transpose(-1, -2) / math.sqrt(q.shape[-1]) + add
        return s.o((F.softmax(lg, -1) @ v).transpose(0, 1).reshape(T, s.d))


class LineModel(nn.Module):
    def __init__(s, cfg, charset):
        super().__init__()
        d, ce, gh, h1, h2, heads, nc = (cfg[k] for k in ("d", "ce", "gh", "h1", "h2", "heads", "nclass"))
        s.cfg, s.charset, s.NONE = cfg, list(charset), nc - 1
        s.null = nn.Parameter(torch.zeros(3, d)); s.wbias = nn.Parameter(torch.zeros(heads, 2 * cfg["win"] + 1))
        s.gnull = nn.Parameter(torch.zeros(d))
        s.gru = nn.GRU(NPF, gh, 1, batch_first=True, bidirectional=True)
        s.tcemb = nn.Embedding(nc, d)
        s.tokr = nn.Sequential(nn.Linear(4 * gh + NIF, d), nn.GELU(), nn.Linear(d, d))
        s.cemb = nn.Embedding(nc, ce)
        s.xin = nn.Linear(NDI + 3 * ce + NGL + NST, d); s.xpl = nn.Linear(NPL, d, bias=False)
        s.l1 = nn.LSTM(d, h1, 1, batch_first=True)
        s.temb = nn.Embedding(nc, d); s.tsp = nn.Embedding(2, d)
        s.a_ref, s.a_gate, s.a_ctx, s.a_txt = Attn(h1 + ce, d, heads), Attn(h1 + ce, d, heads), Attn(h1 + ce, d, heads), Attn(h1, d, heads)
        s.l2 = nn.LSTM(d + h1 + 3 * d, h2, 1, batch_first=True)
        s.mdn = nn.Linear(h2, 6 * cfg["nmix"])
        low = torch.zeros(nc, dtype=torch.bool)
        for i, c in enumerate(s.charset):
            low[i] = c in LOW
        s.low = low

    # ---- the style: tokens of the reference rows and what is measured on them
    @torch.no_grad()
    def style(s, rows, sc=5.0):
        inst = [x for r in rows for x in instances(r, sc)]
        toks, gfs, cids = [], [], []
        for f, g, c in inst:
            out, hN = s.gru(torch.from_numpy(f)[None])
            z = torch.cat([out[0].mean(0), hN[0, 0], hN[1, 0], torch.from_numpy(g)])
            toks.append(s.tokr(z) + s.tcemb.weight[c])
            gfs.append(g); cids.append(c)
        R = torch.stack(toks) if toks else torch.zeros(0, s.cfg["d"])
        gf = torch.from_numpy(np.stack(gfs)) if gfs else torch.zeros(0, NIF)
        rc = torch.as_tensor(cids, dtype=torch.long)
        lw = (s.low[rc] & (gf[:, 1] > 0.05)).float() if len(cids) else torch.zeros(0)
        nl, n = lw.sum(), float(len(cids))
        lxh = (torch.log(gf[:, 1].clamp(min=0.05)) * lw).sum() / nl.clamp(min=1)
        rw = gf[:, 0].sum() / max(n, 1.0); rg = gf[:, 5].clamp(-0.5, 3.0).sum() / max(n, 1.0)
        rl = lxh * float(nl >= 2)
        glob = torch.stack([rl, rw, rg, torch.tensor(min(n, 400.0) / 400), torch.tensor(0.0), torch.tensor(0.0), torch.tensor(0.0),
                            torch.tensor(0.0)])
        adv = (rw + rg) if n > 0 else torch.tensor(1.0)
        Rn = torch.cat([s.null[0][None], R])
        Gn = torch.cat([s.gnull[None], R])
        cvec = s.a_ctx.o(s.a_ctx.v(s.null[1]))       # the context set has its null token only: its attention is that token's value
        return dict(tokens=R, gf=gf, cid=rc, glob=glob, adv=adv, ref=s.a_ref.kv(Rn), gate=s.a_gate.kv(Gn),
                    gc=torch.cat([torch.tensor([-1]), rc]), cvec=cvec)

    # ---- one job's text
    def text(s, cids, sp):
        S = len(cids)
        c = torch.as_tensor(cids, dtype=torch.long); p = torch.as_tensor(sp, dtype=torch.long)
        Tn = torch.cat([s.null[2][None], s.temb(c) + s.tsp(p)])
        spa = torch.flip(torch.cumsum(torch.flip(p.float(), [0]), 0), [0]) - p.float()
        return dict(cid=c, sp=p, S=S, txt=s.a_txt.kv(Tn), spafter=spa)

    def win_add(s, tok, S):
        W = s.cfg["win"]
        rel = torch.arange(S)[None] - tok[:, None]
        ok = rel.abs() <= W
        b = s.wbias[:, (rel.clamp(-W, W) + W)].masked_fill(~ok[None], float("-inf"))
        return torch.cat([torch.zeros(b.shape[0], tok.shape[0], 1), b], -1)

    def plan_feats(s, plan, Din, tok, S):
        pL, pl, pin = plan
        L = pL[tok]; n = (Din[:, 5] * 20).round()
        lift = pl[tok]
        hasp = (tok > 0).float(); liftb = pl[(tok - 1).clamp(min=0)] * hasp + (1 - hasp) * Din[:, 2]
        hasn = (tok + 1 < S).float(); tn = (tok + 1).clamp(max=S - 1)
        Ln = pL[tn] * hasn; liftn = pl[tn] * hasn
        f8 = [L / 20, (n / L).clamp(max=2), ((L - n) / 20).clamp(min=-1), (n >= L - 1).float(), lift, liftb, Ln / 20, liftn]
        cuts = pin[tok]
        allc = torch.cat([torch.where(cuts > 0, cuts, torch.full_like(cuts, BIG)), L[:, None]], -1)
        e = torch.where(allc >= (n + 1)[:, None], allc, torch.full_like(allc, BIG)).min(-1).values
        e = torch.where(e >= BIG, n + 1, e)
        r = e - (n + 1); inner = (e < L).float(); left = ((allc > e[:, None]) & (allc < BIG)).float().sum(-1)
        return torch.stack(f8 + [(r / 20).clamp(max=2), (r <= 0).float(), inner, left / 3], -1)

    def step(s, st, tx, plan, Din, tok, state, samebias=0.0):
        """the decoder over T steps of one job: Din (T, 12), tok (T,) -> mixture outputs (T, 6 nmix), state"""
        S = tx["S"]; c = tx["cid"]
        cur = c[tok]
        prv = torch.where(tok > 0, c[(tok - 1).clamp(min=0)], torch.full_like(cur, s.NONE))
        nxt = torch.where(tok + 1 < S, c[(tok + 1).clamp(max=S - 1)], torch.full_like(cur, s.NONE))
        cl = (S - tok).float().clamp(min=1); spl = tx["spafter"][tok]
        est = cl * st["adv"] + 0.4 * spl + 0.3
        he = Din[:, 10]; room = (Din[:, 8] - 0.0) * he
        ex = torch.cat([st["glob"][None].expand(len(tok), -1), torch.stack([cl / 10, spl / 3, (room / est).clamp(-2, 4) * he, room / 10], -1)], -1)
        ce = s.cemb(cur)
        x = s.xin(torch.cat([Din, ce, s.cemb(prv), s.cemb(nxt), ex], -1)) + s.xpl(s.plan_feats(plan, Din, tok, S))
        st1, st2 = (None, None) if state is None else state
        h1, st1 = s.l1(x[None], st1); h1 = h1[0]
        q = torch.cat([h1, ce], -1)
        T = len(tok); nref = st["gc"].shape[0]
        add = torch.zeros(1, T, nref)
        if samebias:
            add = add + samebias * ((st["gc"][None] == cur[:, None]) & (st["gc"][None] >= 0)).float()[None]
        r = s.a_ref(q, st["ref"], add)
        allow = (st["gc"][None] == cur[:, None]); allow[:, 0] = True
        r = r + s.a_gate(q, st["gate"], torch.zeros(1, T, nref).masked_fill(~allow[None], float("-inf")))
        u = s.a_txt(h1, tx["txt"], s.win_add(tok, S))
        z = torch.cat([x, h1, r, st["cvec"][None].expand(T, -1), u], -1)
        h2, st2 = s.l2(z[None], st2)
        return s.mdn(h2[0]), (st1, st2)

    @torch.no_grad()
    def teacher(s, st, cids, sp, plan, Din, tok, samebias=0.0):
        tx = s.text(cids, sp)
        m, _ = s.step(st, tx, plan_tensors(plan, len(cids)), torch.as_tensor(Din, dtype=torch.float32), torch.as_tensor(tok, dtype=torch.long),
                      None, samebias)
        return m


def plan_tensors(plan, S, kin=3):
    L, lift, inner = plan
    pin = torch.zeros(S, kin)
    for k, v in enumerate(inner):
        for i, x in enumerate(v[:kin]):
            pin[k, i] = float(x)
    return torch.as_tensor(np.asarray(L, np.float32)), torch.as_tensor(np.asarray(lift, np.float32)), pin


def model_from_ghg(g):
    m = LineModel(g["cfg"], g["charset"])
    sd = {k: torch.from_numpy(np.ascontiguousarray(v)) for k, v in g["tensors"].items()}
    missing, unexpected = m.load_state_dict(sd, strict=False)
    assert not unexpected and not missing, (missing, unexpected)
    return m.eval()


def mixture(o, nmix, bias, sig_min, sig_max, u, z0, z1):
    """one move from the mixture outputs o (6 nmix, float32) with the given noise, as the engine draws it (float32): the
    component by inverting the cumulative weights at u, then the correlated normal from z0, z1"""
    f = np.float32
    o = np.asarray(o, np.float32)
    p = torch.softmax(torch.from_numpy(o[:nmix]) * f(1 + bias), 0).numpy()
    cdf = np.cumsum(p, dtype=np.float32)
    j = min(int((cdf < f(u) * cdf[-1]).sum()), nmix - 1)
    l0 = min(max(o[3 * nmix + 2 * j], f(sig_min)), f(sig_max)); l1 = min(max(o[3 * nmix + 2 * j + 1], f(sig_min)), f(sig_max))
    s0, s1 = np.exp(f(l0 - f(bias))), np.exp(f(l1 - f(bias)))
    rho = f(np.tanh(o[5 * nmix + j]) * f(0.95))
    d0 = o[nmix + 2 * j] + s0 * f(z0)
    d1 = o[nmix + 2 * j + 1] + s1 * (rho * f(z0) + np.sqrt(f(1) - rho * rho) * f(z1))
    return j, (f(d0), f(d1))


@torch.no_grad()
def sample(m, st, cids, sp, plan, recipe, noise, force=None):
    """one job written with given noise: noise(step) -> (u, z0, z1). force: the moves instead (teacher forcing on a
    given path). -> dict(x, y, end, tok, o (steps, 6 nmix), comp)"""
    nm = m.cfg["nmix"]; S = len(cids); cap = int(recipe["cap"]); SC = float(recipe["sc"])
    tx = m.text(cids, sp)
    pT = plan_tensors(plan, S)
    pL, pl, pin = pT
    spm = np.asarray(sp, np.float32); nspm = np.r_[spm[1:], 1.0].astype(np.float32)
    pos = [0.0, 0.0]; dprev = [0.0, 0.0]; upin = 1.0; nin = 0; first = True; xs = 0.0; t = 0
    state = None; out = dict(x=[], y=[], end=[], tok=[], o=[], comp=[])
    for step in range(S * cap + 2):
        tc = min(t, S - 1)
        xrel = 0.0 if first else float(np.float32(pos[0]) - np.float32(xs))
        Din = torch.tensor([[dprev[0], dprev[1], upin, pos[1], xrel, nin / 20, spm[tc], nspm[tc], 0, 0, 0, float(tc == S - 1)]], dtype=torch.float32)
        o, state = m.step(st, tx, pT, Din, torch.tensor([tc]), state, recipe["samebias"])
        o = o[0]
        if force is not None:
            if step >= len(force):
                break
            d, j = force[step], -1
        else:
            u, z0, z1 = noise(step)
            j, d = mixture(o, nm, recipe["bias"], recipe["sig_min"], recipe["sig_max"], u, z0, z1)
        d = (np.float32(d[0]), np.float32(d[1]))
        npos = (np.float32(pos[0]) + d[0] / np.float32(SC), np.float32(pos[1]) + d[1] / np.float32(SC))
        if first:
            xs = float(npos[0])
        eoc = nin + 1 >= float(pL[tc])
        eos = bool(pl[tc] > 0.5) if eoc else bool(((pin[tc] > 0) & (pin[tc] == nin + 1)).any())
        if not eoc and nin + 1 >= cap:
            eoc = True
        last = eoc and t >= S - 1
        eos = eos or (eoc and nspm[tc] > 0) or last
        out["x"].append(float(npos[0])); out["y"].append(float(npos[1])); out["end"].append(int(eos)); out["tok"].append(t)
        out["o"].append(o.numpy().copy()); out["comp"].append(j)
        pos = [float(npos[0]), float(npos[1])]; dprev = [float(d[0]), float(d[1])]; upin = float(eos)
        nin = 0 if eoc else nin + 1; first = eoc; t += int(eoc)
        if last:
            break
    out["o"] = np.array(out["o"], np.float32)
    return out
