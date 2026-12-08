"""The generator's reference computations in Python: what recognizer/src/hw/gen.c must equal.

Reference ink (samples with their strokes per character) into the model's frame and chunks, the
writer's descriptor, the style encoder over segments, and the decoder run free with given noise
or with its inputs given at each step (teacher forcing). Written to follow the C engine step by
step (float64 where it uses double, float32 where it stores float), checked against it by
recognizer/tests/test_generate.py and gen-gen-fixtures.py.
"""

import bisect
import math

import numpy as np
import torch

from .generator import KIND, RHO_SCALE, split_out  # noqa: F401

LOW = "acemnorsuvwxz"


def _median(v):
    if not len(v):
        return float("nan")
    s = sorted(v)
    n = len(s)
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def _on_base(c):
    asc_desc = c in "gjpqy"
    cap = "A" <= c <= "Z" and c not in "QJ"
    return ("a" <= c <= "z" and not asc_desc and c != "f") or cap or "0" <= c <= "9"


def _resample_piece(x, y, kk, step):
    """-> list of (x, y, label, end)"""
    n = len(x)
    if n == 1:
        return [(x[0], y[0], kk[0], 1)]
    d = [0.0]
    for i in range(1, n):
        d.append(d[-1] + math.hypot(x[i] - x[i - 1], y[i] - y[i - 1]))
    L = d[-1]
    if L < 1e-6:
        return [(x[0], y[0], kk[0], 1)]
    m = max(1, round(L / step))
    out, prev = [], 0
    for i in range(m + 1):
        s = L if i == m else L * i / m
        j = min(max(bisect.bisect_left(d, s), 1), n - 1)
        nr = j - 1 if (s - d[j - 1] <= d[j] - s) else j
        nr = max(nr, prev)
        prev = nr
        den = d[j] - d[j - 1]
        t = (s - d[j - 1]) / den if den > 0 else 0.0
        t = min(max(t, 0.0), 1.0)
        out.append((x[j - 1] + t * (x[j] - x[j - 1]), y[j - 1] + t * (y[j] - y[j - 1]), kk[nr], int(i == m)))
    return out


def sample_chunks(samples, charset, recipe):
    """samples: dicts of the sample format (text, strokes [[x, y, t..]], spans); -> chunks (dicts of float32 / int arrays)"""
    cls = set(charset)
    lines = []
    for s in samples:
        text = s["text"]
        if len(s["spans"]) != len(text) or not s["strokes"]:
            continue
        ns = len(s["strokes"])
        own = [[] for _ in range(ns)]
        for c, sp in enumerate(s["spans"]):
            for i in sp:
                if 0 <= i < ns and len(own[i]) < 8:
                    own[i].append(c)
        pts = []   # (x, y, label, end)
        for i, st in enumerate(s["strokes"]):
            q = [(p[0], p[1]) for p in st]
            total = sum(math.hypot(q[j][0] - q[j - 1][0], q[j][1] - q[j - 1][1]) for j in range(1, len(q)))
            cum = 0.0
            for j, (px, py) in enumerate(q):
                if j:
                    cum += math.hypot(px - q[j - 1][0], py - q[j - 1][1])
                c = -1
                if len(own[i]) == 1:
                    c = own[i][0]
                elif len(own[i]) > 1:
                    part = int(math.floor(cum / total * len(own[i]))) if total > 0 else 0
                    c = own[i][min(part, len(own[i]) - 1)]
                if c >= 0 and (text[c] == " " or text[c] not in cls):
                    c = -1
                pts.append((px, py, c, int(j + 1 == len(q))))
        y0, y1 = {}, {}
        for px, py, c, _ in pts:
            if c >= 0:
                y0[c] = min(y0.get(c, math.inf), py)
                y1[c] = max(y1.get(c, -math.inf), py)
        bs = [y1[c] for c in sorted(y1) if _on_base(text[c])]
        hs = [y1[c] - y0[c] for c in sorted(y1) if text[c] in LOW]
        lines.append(dict(text=text, pts=pts, base=_median(bs), xh=_median(hs)))
    xall = _median([L["xh"] for L in lines if L["xh"] > 0 and math.isfinite(L["xh"])])
    out = []
    for L in lines:
        xh = L["xh"] if (L["xh"] > 0 and math.isfinite(L["xh"])) else xall
        if not (xh > 0 and math.isfinite(xh)) or not math.isfinite(L["base"]):
            continue
        out += _line_chunks(L, xh, cls, recipe)
    return out


def _line_chunks(L, xh, cls, recipe):
    text, step = L["text"], recipe["step"]
    maxc, maxp = int(recipe["ref_chars"]), int(recipe["ref_points"])
    rs, piece = [], []
    for px, py, c, e in L["pts"]:
        if c >= 0:
            piece.append((px / xh, (L["base"] - py) / xh, c))
        if (e or c < 0) and piece:
            rs += _resample_piece([p[0] for p in piece], [p[1] for p in piece], [p[2] for p in piece], step)
            piece = []
    nc = len(text)
    cnt = [0] * nc
    for _, _, c, _ in rs:
        cnt[c] += 1
    chunks, group, gpts, c = [], [], 0, 0
    while True:
        have, a, b = False, c, c
        while c < nc:
            if text[c] != " " and text[c] in cls:
                if not have:
                    have, a = True, c
                b = c + 1
                c += 1
            else:
                c += 1
                if have:
                    break
        closing = not have
        if have:
            rp = sum(cnt[a:b])
            rl = b - a
            if rl > maxc or rp > maxp:
                continue
            if group and (len(group) + rl > maxc or gpts + rp > maxp):
                closing = True
        if closing and group:
            ch = _make_chunk(rs, group, text)
            if ch is not None:
                chunks.append(ch)
            group, gpts = [], 0
        if not have:
            break
        group += list(range(a, b))
        gpts += rp
    return chunks


def _make_chunk(rs, group, text):
    pos = {c: i for i, c in enumerate(group)}
    sel = [i for i, p in enumerate(rs) if p[2] in pos]
    if len(sel) < 2:
        return None
    xmin = min(rs[i][0] for i in sel)
    k, end, x, y = [], [], [], []
    run, last, distinct, prev = 0, -1, 0, 0
    for j, i in enumerate(sel):
        run = max(run, pos[rs[i][2]])
        if run != last:
            distinct += 1
            last = run
        k.append(run)
        x.append(rs[i][0] - xmin)
        y.append(rs[i][1])
        end.append(rs[i][3])
        if j and i - prev > 1:
            end[j - 1] = 1
        prev = i
    end[-1] = 1
    if k[0] != 0 or distinct != len(group):
        return None
    return dict(x=np.array(x, np.float32), y=np.array(y, np.float32), end=np.array(end, np.uint8), k=np.array(k, np.int32),
                cp=[text[c] for c in group])


def _cls_of(c):
    if "A" <= c <= "Z":
        return 1
    if c in "bdfhklt":
        return 2
    if "0" <= c <= "9":
        return 3
    if c in "gjpqy":
        return 4
    if c in LOW:
        return 5
    return 0


def descriptor(chunks):
    h = {i: [] for i in range(1, 6)}
    lw, dd, sl = [], [], []
    for ch in chunks:
        x, y, k, end = ch["x"].astype(np.float64), ch["y"].astype(np.float64), ch["k"], ch["end"]
        a = 0
        while a < len(k):
            b = a + 1
            while b < len(k) and k[b] == k[a]:
                b += 1
            cl = _cls_of(ch["cp"][k[a]])
            if cl:
                ymax, ymin = y[a:b].max(), y[a:b].min()
                h[cl].append(ymax)
                if cl == 5:
                    lw.append(x[a:b].max() - x[a:b].min())
                if cl == 4:
                    dd.append(-ymin if ymin < 0 else 0.0)
            a = b
        if len(k) > 8:
            v, s0 = [], 0
            for i in range(len(k)):
                if not end[i] and i + 1 < len(k):
                    continue
                for j in range(s0 + 1, i + 1):
                    ddx, ddy = x[j] - x[j - 1], y[j] - y[j - 1]
                    if ddy < 0 and abs(ddy) > 2 * abs(ddx):
                        v.append(ddx / ddy)
                s0 = i + 1
            if v:
                sl.append(_median(v))
    n = dict(low=len(h[5]), cap=len(h[1]), asc=len(h[2]), dig=len(h[3]), desc=len(h[4]))
    low_h, low_w, cap_h, asc_h = _median(h[5]), _median(lw), _median(h[1]), _median(h[2])
    dig_h, desc_d, slant = _median(h[3]), _median(dd), _median(sl)
    out = np.zeros(13, np.float64)
    low = low_h if (n["low"] >= 5 and math.isfinite(low_h) and low_h > 0.2) else 1.0
    out[0] = math.log(low)
    if n["cap"] >= 5 and cap_h > 0:
        out[1], out[6] = math.log(cap_h / low), 1
    if n["asc"] >= 5 and asc_h > 0:
        a2 = asc_h if asc_h <= 1 else 1 + (asc_h - 1)
        out[2], out[7] = math.log(max(a2, 0.2) / low), 1
    if n["dig"] >= 5 and dig_h > 0:
        out[3], out[8] = math.log(dig_h / low), 1
    if n["desc"] >= 5 and desc_d > 0.02:
        out[4], out[9] = math.log(desc_d / low), 1
    if n["low"] >= 5 and low_w > 0.05:
        out[5], out[10] = math.log(low_w), 1
    if len(sl) >= 5 and math.isfinite(slant):
        out[11], out[12] = slant, 1
    return out.astype(np.float32)


@torch.no_grad()
def style(model, charset, chunks, recipe):
    """-> (w, dsc) as numpy float32"""
    cid = {c: i + 2 for i, c in enumerate(charset)}
    tot, cnt = 0, 0.0
    a = 0
    while a < len(chunks):
        b, npts = a, 0
        while b < len(chunks) and (b == a or npts + len(chunks[b]["x"]) <= recipe["enc_points"]):
            npts += len(chunks[b]["x"])
            b += 1
        xs, cs, re = [], [], []
        for ch in chunks[a:b]:
            x, y, end, k = ch["x"], ch["y"], ch["end"], ch["k"]
            px = np.r_[np.float32(0), x[:-1]]
            py = np.r_[np.float32(0), y[:-1]]
            pen = np.r_[np.float32(1), end[:-1].astype(np.float32)]
            xs.append(np.c_[x - px, y - py, pen, y].astype(np.float32))
            cs.append([cid[ch["cp"][i]] for i in k])
            re.append(np.r_[k[1:] != k[:-1], True].astype(np.float32))
        s, n = model.encode_segment(torch.from_numpy(np.concatenate(xs)), torch.tensor(np.concatenate(cs)),
                                    torch.from_numpy(np.concatenate(re)))
        pooled = s / max(n, 1.0)
        tot = tot + pooled * n
        cnt += n
        a = b
    w = model.style_w(tot / cnt)
    return w.numpy().astype(np.float32), descriptor(chunks)


@torch.no_grad()
def decode(model, jobs, prm):
    """The decoder free-running with given noise (jobs: dicts ids, spb, w, dsc, u, z), as the engine's
    hw_gen_decode; -> per job dict(x, y, end, k, o, fl)"""
    nm = model.nmix
    N = len(jobs)
    nc = np.array([j["nc"] for j in jobs])
    L = nc.max()
    ids = np.zeros((N, L + 1), int)
    spb = np.ones((N, L + 2), int)
    for i, j in enumerate(jobs):
        ids[i, :j["nc"]] = j["ids"][:j["nc"]]
        spb[i, :j["nc"] + 1] = j["spb"][:j["nc"] + 1]
    W = torch.tensor(np.stack([j["w"] for j in jobs]), dtype=torch.float32)
    D = torch.tensor(np.stack([j["dsc"] for j in jobs]), dtype=torch.float32)
    ar = np.arange(N)
    k = np.zeros(N, int); steps = np.zeros(N); cx = np.zeros(N); p = np.zeros((N, 2)); dprev = np.zeros((N, 2))
    pen_prev = np.ones(N); done = np.zeros(N, bool); t = np.zeros(N, int)
    out = [dict(x=[], y=[], end=[], k=[], o=[], fl=[]) for _ in jobs]
    state = None
    tt = lambda a, d=torch.float32: torch.as_tensor(a, dtype=d)
    limit = int(max(j["nc"] for j in jobs) * prm["maxpc"] + 10)
    for _ in range(limit):
        if done.all():
            break
        x = np.c_[dprev, pen_prev, p[:, 1], p[:, 0] - cx, steps / 20.0, spb[ar, k], spb[ar, k + 1], (k == nc - 1)].astype(np.float32)
        cur = ids[ar, k]
        prv = np.where(k > 0, ids[ar, np.maximum(k - 1, 0)], 0)
        nxt = np.where(k < nc - 1, ids[ar, np.minimum(k + 1, L)], 0)
        o, h, state = model(tt(x)[:, None], tt(cur, torch.long)[:, None], tt(prv, torch.long)[:, None],
                            tt(nxt, torch.long)[:, None], W, state, dsc=D)
        o = o[:, 0]
        logit, mu, ls, rho = split_out(o, nm, prm["sig_min"], prm["sig_max"])
        u = np.array([jobs[i]["u"][min(t[i], len(jobs[i]["u"]) - 1)] for i in range(N)], np.float32)
        z = np.array([jobs[i]["z"][min(t[i], len(jobs[i]["u"]) - 1)] for i in range(N)], np.float32)
        pi = torch.softmax(logit * (1 + prm["bias"]), -1)
        cdf = torch.cumsum(pi, -1)
        j = (cdf < torch.as_tensor(u)[:, None] * cdf[:, -1:]).sum(-1).clamp(max=nm - 1)
        s = (ls[ar, j] - prm["bias"]).exp(); mm = mu[ar, j]; r = rho[ar, j]; zz = torch.as_tensor(z)
        d = torch.stack([mm[:, 0] + s[:, 0] * zz[:, 0],
                         mm[:, 1] + s[:, 1] * (r * zz[:, 0] + torch.sqrt(1 - r * r) * zz[:, 1])], -1).numpy()
        pn = p + d
        posv = np.c_[pn[:, 1], pn[:, 0] - cx, steps / 20.0 + 0.05].astype(np.float32)
        fll = model.flags(h[:, 0], tt(d.astype(np.float32)), tt(posv))
        fl = torch.sigmoid(fll).numpy()
        pen = (prm["pen"] < fl[:, 0]).astype(float)
        adv = prm["adv"] < fl[:, 1]
        steps = steps + 1
        adv |= steps >= prm["maxpc"]
        last = k == nc - 1
        nsp = spb[ar, np.minimum(k + 1, L + 1)]
        pen = np.where(adv & ((~last & (nsp > 0)) | last), 1.0, pen)
        for i in np.nonzero(~done)[0]:
            out[i]["x"].append(pn[i, 0]); out[i]["y"].append(pn[i, 1]); out[i]["end"].append(int(pen[i] > 0.5))
            out[i]["k"].append(int(k[i])); out[i]["o"].append(o[i].numpy().copy()); out[i]["fl"].append(fll[i].numpy().copy())
        t = t + np.where(done, 0, 1)
        p = np.where(done[:, None], p, pn); dprev = d; pen_prev = pen
        fin = adv & last & ~done
        mv = adv & ~last & ~done
        k = np.where(mv, k + 1, k)
        steps = np.where(mv, 0, steps)
        cx = np.where(mv, p[:, 0], cx)
        done |= fin
    return out
