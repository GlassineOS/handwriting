"""The generator's quality steps in Python: what recognizer/src/hw/genq.c must equal.

Several drafts of a piece, the broken ones rejected, the draft most like the person's own letters kept per
chunk, the words spaced as the person spaces them and the dots of i and j restored: the steps of
docs/generator.md ("Quality steps"), written with numpy to follow the C engine step by step. `check_trace`
takes the trace `glassine-handwriting generate --qtrace` writes (the drafts, the statistics it used, the
random numbers it drew, its decisions and its line) and recomputes every decision from the drafts alone.
The cuts and thresholds are measurements of real handwriting (p99 of chunks of at most 10 characters;
p95 of the letters' z), see genq.h.

The model they work around is that of Kotani, Tellex and Tompkin, "Generating Handwriting via Decoupled Style
Descriptors" (ECCV 2020); the steps are this project's own.
"""

import math

import numpy as np

LOW = "acemnorsuvwxz"
P99 = {"cross": 2.0, "longest": 42.6371445268277, "hout": 1.4331733975605425}
CUT_C, CUT_D = 2.118620165665437, 2.1126111807747345
NPT = 24
SMALL, MARGIN_X, DOT_ABOVE, IN_STROKE_Y = 0.5, 0.4, 0.05, 1.3
STEADY_LNF, STEADY_SHEAR, STEADY_STEPS = 0.4, 0.35, 4     # a steady hand: the largest |ln scale|, the largest shear, the steps a slant needs


def own_xh(y, k, chars):
    """the chunk's own x-height: median top - median bottom of its small letters (>= 2, 3 points each), > 0.05, else None"""
    y = np.asarray(y, np.float64)
    k = np.asarray(k, int)
    inst = []
    for c in np.unique(k):
        if chars[int(c)] in LOW and (k == c).sum() >= 3:
            m = k == c
            inst.append((float(y[m].min()), float(y[m].max())))
    if len(inst) < 2:
        return None
    base = float(np.median([a for a, b in inst]))
    xh = float(np.median([b for a, b in inst])) - base
    return xh if xh > 0.05 else None


def resolve_xh(own, c, d):
    """own[d][c] per draft d, chunk c (None when absent): own, else the other chunks' of the draft, else the other drafts' of the chunk, else 1"""
    if own[d][c] is not None:
        return own[d][c]
    s = [own[d][c2] for c2 in range(len(own[d])) if c2 != c and own[d][c2] is not None]
    if s:
        return float(np.median(s))
    s = [own[d2][c] for d2 in range(len(own)) if d2 != d and own[d2][c] is not None]
    return float(np.median(s)) if s else 1.0


def _strokes(end):
    out, a = [], 0
    for i in np.nonzero(end)[0]:
        out.append((a, i + 1))
        a = i + 1
    if a < len(end):
        out.append((a, len(end)))
    return out


def _resample(s, step=0.2):
    d = np.linalg.norm(np.diff(s, axis=0), axis=1)
    if len(s) < 2 or d.sum() < 1e-9:
        return s[:1]
    t = np.r_[0, np.cumsum(d)]
    n = max(2, int(np.ceil(t[-1] / step)) + 1)
    u = np.linspace(0, t[-1], n)
    return np.c_[np.interp(u, t, s[:, 0]), np.interp(u, t, s[:, 1])]


def _cross(A, B, same):
    if len(A) < 2 or len(B) < 2:
        return 0
    p, r = A[:-1], A[1:] - A[:-1]
    q, s = B[:-1], B[1:] - B[:-1]
    qp = q[None, :, :] - p[:, None, :]
    rxs = r[:, None, 0] * s[None, :, 1] - r[:, None, 1] * s[None, :, 0]
    with np.errstate(divide="ignore", invalid="ignore"):
        t = (qp[..., 0] * s[None, :, 1] - qp[..., 1] * s[None, :, 0]) / rxs
        u = (qp[..., 0] * r[:, None, 1] - qp[..., 1] * r[:, None, 0]) / rxs
    hit = (np.abs(rxs) > 1e-12) & (t > 0) & (t < 1) & (u > 0) & (u < 1)
    if same:
        i = np.arange(len(p))[:, None]
        j = np.arange(len(q))[None, :]
        hit &= (j - i) >= 3
    return int(hit.sum())


def chunk_geom(x, y, end, k, chars, xh, href):
    """crossings per character, longest stroke, largest |ln(letter height / the person's)|, in x-heights"""
    q = np.c_[np.asarray(x, np.float64), np.asarray(y, np.float64)] / xh
    k = np.asarray(k, int)
    rs, lens = [], []
    for a, b in _strokes(np.asarray(end, bool)):
        s = q[a:b]
        lens.append(float(np.linalg.norm(np.diff(s, axis=0), axis=1).sum()) if len(s) > 1 else 0.0)
        rs.append(_resample(s))
    within = sum(_cross(r, r, True) for r in rs)
    between = 0
    for i in range(len(rs)):
        for j in range(i + 1, len(rs)):
            if len(rs[i]) < 2 or len(rs[j]) < 2:
                continue
            a_, b_ = rs[i], rs[j]
            if a_[:, 0].max() < b_[:, 0].min() - 1e-9 or b_[:, 0].max() < a_[:, 0].min() - 1e-9:
                continue
            between += _cross(a_, b_, False)
    ho = []
    for c, ch in enumerate(chars):
        m = k == c
        if m.sum() < 3 or ch not in href:
            continue
        ho.append(abs(math.log(max(float(np.ptp(q[m, 1])), 0.05) / href[ch])))
    return dict(cross=(within + between) / max(len(chars), 1), longest=max(lens) if lens else 0.0, hout=max(ho) if ho else 0.0)


def rejected(g):
    return g["cross"] > P99["cross"] or g["longest"] > P99["longest"] or g["hout"] > P99["hout"]


def inst_list(x, y, end, lab, chars, xh):
    """one resampled (24 points, x-heights, at the box's corner) instance per character of 3 points or more"""
    pts = np.c_[np.asarray(x, np.float64), np.asarray(y, np.float64)]
    end = np.asarray(end, bool)
    lab = np.asarray(lab, int)
    out = []
    order = np.argsort(lab, kind="stable")
    cuts = np.nonzero(np.diff(lab[order]))[0] + 1
    for grp in np.split(order, cuts):
        if len(grp) < 3 or lab[grp[0]] < 0:
            continue
        grp = np.sort(grp)
        P = pts[grp] / xh
        brk = end[grp[:-1]] | (np.diff(grp) > 1)
        seg = np.linalg.norm(np.diff(P, axis=0), axis=1) * np.where(brk, 0.0, 1.0)
        cum = np.r_[0.0, np.cumsum(seg)]
        if cum[-1] < 1e-6:
            continue
        t = np.linspace(0, cum[-1], NPT)
        R = np.c_[np.interp(t, cum, P[:, 0]), np.interp(t, cum, P[:, 1])]
        out.append((chars[int(lab[grp[0]])], R - R.min(0)))
    return out


def cham(A, B):
    D = np.linalg.norm(A[None, :, None, :] - B[:, None, :, :], axis=-1)
    return 0.5 * (D.min(2).mean(1) + D.min(1).mean(1))


def dtw(A, B):
    n, m = A.shape[0], B.shape[0]
    C = np.linalg.norm(A[None, :, None, :] - B[:, None, :, :], axis=-1)
    Dm = np.full((m, n + 1, n + 1), np.inf)
    Dm[:, 0, 0] = 0
    for i in range(1, n + 1):
        for j in range(1, n + 1):
            Dm[:, i, j] = C[:, i - 1, j - 1] + np.minimum(np.minimum(Dm[:, i - 1, j], Dm[:, i, j - 1]), Dm[:, i - 1, j - 1])
    return Dm[:, n, n] / (2 * n)


def score(x, y, end, lab, chars, xh, ref):
    """the style score: mean Chamfer z + mean DTW z + the number of outlier letters; ref: char -> dict(shape (n,24,2), loo_c, loo_d, pool_c, pool_d)"""
    zcs, zds, cnt = [], [], 0
    for c, A in inst_list(x, y, end, lab, chars, xh):
        L = ref.get(c)
        zc = zd = float("nan")
        if L is not None and len(L["shape"]):
            for which in "cd":
                d = (cham if which == "c" else dtw)(A, L["shape"]).min()
                mu_p, sd_p = L["pool_" + which]
                loo = L["loo_" + which]
                if len(L["shape"]) >= 3 and len(loo):
                    mu, sd = np.mean(loo), max(np.std(loo), 0.5 * sd_p)
                else:
                    mu, sd = mu_p, sd_p
                z = (d - mu) / sd
                if which == "c":
                    zc = z
                else:
                    zd = z
        if not np.isnan(zc):
            zcs.append(zc)
        if not np.isnan(zd):
            zds.append(zd)
        cnt += int(zc > CUT_C or zd > CUT_D)
    return (float(np.mean(zcs)) if zcs else 0.0) + (float(np.mean(zds)) if zds else 0.0) + 1.0 * cnt, len(zcs)


# ------------------------------------------------------------------ the dots and the spacing

class Prep:
    def __init__(self, x, y, end, lab, xh, base, chars, word_of):
        self.q = np.c_[np.asarray(x, np.float64) / xh, (np.asarray(y, np.float64) - base) / xh]
        self.lab = np.asarray(lab, int)
        self.chars = chars
        self.word_of = np.asarray(word_of, int)
        self.nwords = len(set(word_of.tolist() if hasattr(word_of, "tolist") else word_of))
        self.info = []
        for a, b in _strokes(np.asarray(end, bool)):
            s, lb = self.q[a:b], self.lab[a:b]
            lb = lb[lb >= 0]
            self.info.append(dict(a=a, b=b, w=float(np.ptp(s[:, 0])), h=float(np.ptp(s[:, 1])), cx=float((s[:, 0].min() + s[:, 0].max()) / 2),
                                  cy=float((s[:, 1].min() + s[:, 1].max()) / 2), mode=int(np.bincount(lb).argmax()) if len(lb) else -1))
        for t in self.info:
            t["small"] = t["w"] <= SMALL and t["h"] <= SMALL


def find_dots(P):
    """-> list of results for every i / j with ink (status found / other / missing) and the set of dot strokes"""
    info, q, lab = P.info, P.q, P.lab
    sidx = np.zeros(len(lab), int)
    for k, t in enumerate(info):
        sidx[t["a"]:t["b"]] = k
    used, out = set(), []
    for c, ch in enumerate(P.chars):
        if ch not in "ij":
            continue
        m = lab == c
        if not m.any():
            continue
        body = m & np.array([not info[k]["small"] for k in sidx])
        if not body.any():
            ks = sorted(set(sidx[m].tolist()))
            used.update(ks)
            out.append(dict(c=c, status="other"))
            continue
        bp = q[body]
        x0, x1, yt = bp[:, 0].min(), bp[:, 0].max(), bp[:, 1].max()
        bs = sidx[body].tolist()
        b, a0 = max(bs), min(bs)
        cands = []
        for k, t in enumerate(info):
            if not t["small"] or k in used:
                continue
            if t["cy"] <= yt + DOT_ABOVE or t["cy"] > yt + 1.5:
                continue
            if not (x0 - MARGIN_X <= t["cx"] <= x1 + MARGIN_X):
                continue
            cands.append((0 if t["mode"] == c else 1, max(0.0, x0 - t["cx"], t["cx"] - x1), k))
        if not cands:
            if (q[m][:, 1] > IN_STROKE_Y).any():
                out.append(dict(c=c, status="other"))
            else:
                out.append(dict(c=c, status="missing", a=a0, b=b, x0=float(x0), x1=float(x1), yt=float(yt)))
            continue
        d = sorted(cands)[0][2]
        used.add(d)
        t = info[d]
        out.append(dict(c=c, status="found", before=d < b, gap=float(t["cy"] - yt), off=float(t["cx"] - (x0 + x1) / 2), size=float(max(t["w"], t["h"]))))
    return out, used


BODY_LO, BODY_HI, WORD_GAP_MIN = -0.1, 1.1, -1.0


def word_gaps(P, used):
    keep = np.ones(len(P.lab), bool)
    for k in used:
        keep[P.info[k]["a"]:P.info[k]["b"]] = False
    wl = np.where(P.lab >= 0, P.word_of[np.clip(P.lab, 0, None)], -1)
    L_, R_ = [], []
    for w in range(P.nwords):
        ii = np.nonzero((wl == w) & keep)[0]
        # the word's body: its points in the x-height band (a word without one keeps its bounding box)
        bi = ii[(P.q[ii, 1] >= BODY_LO) & (P.q[ii, 1] <= BODY_HI)]
        jj = bi if len(bi) else ii
        L_.append(P.q[jj, 0].min() if len(jj) else None)
        R_.append(P.q[jj, 0].max() if len(jj) else None)
    # a gap of WORD_GAP_MIN or less is the next row of a wrapped sample, not a gap
    return [L_[w + 1] - R_[w] for w in range(P.nwords - 1)
            if L_[w] is not None and L_[w + 1] is not None and L_[w + 1] - R_[w] > WORD_GAP_MIN]


def xh_base(y, lab, chars):
    inst = []
    y = np.asarray(y, np.float64)
    lab = np.asarray(lab, int)
    for c in np.unique(lab):
        if c >= 0 and chars[int(c)] in LOW and (lab == c).sum() >= 3:
            inst.append((float(y[lab == c].min()), float(y[lab == c].max())))
    if len(inst) < 2:
        return None
    base = float(np.median([a for a, b in inst]))
    xh = float(np.median([b for a, b in inst])) - base
    return (xh, base) if xh > 0.05 else None


def slant_of(x, y, end):
    """the slant of a piece of ink as the descriptor measures the writer's (gen.c `hw_gen_slant`): the median of dx/dy over its steep
    downward steps (dy < 0, |dy| > 2 |dx|, within a stroke); -> (slant, number of steps), (None, 0) below 9 points or without one"""
    x = np.asarray(x, np.float64)
    y = np.asarray(y, np.float64)
    n = len(x)
    if n <= 8:
        return None, 0
    v, s0 = [], 0
    for i in range(n):
        if not end[i] and i + 1 < n:
            continue
        for j in range(s0 + 1, i + 1):
            dx, dy = x[j] - x[j - 1], y[j] - y[j - 1]
            if dy < 0 and abs(dy) > 2 * abs(dx):
                v.append(dx / dy)
        s0 = i + 1
    return (float(np.median(v)), len(v)) if v else (None, 0)


def word_measures(x, y, end, ch, text):
    """per word of a finished line (a trace's `final`, ch = the character of each point): (x-height, slant); None where the word has too
    little ink to measure it (an x-height needs two small letters of 3 points, as `own_xh`)"""
    x, y, end, ch = np.asarray(x, np.float64), np.asarray(y, np.float64), np.asarray(end, bool), np.asarray(ch, int)
    out, a = [], 0
    for w in text.split(" "):
        m = (ch >= a) & (ch < a + len(w))
        if not m.any():
            out.append((None, None))
            a += len(w) + 1
            continue
        nb = xh_base(y[m], ch[m] - a, list(w))
        a += len(w) + 1
        out.append((nb[0] if nb else None, slant_of(x[m], y[m], end[m])[0]))
    return out


def steady_of(xhs, slants, pull, txh, tsl):
    """a steady hand (gen.c `steady_of`): per chosen chunk the scale and the shear that move its own x-height (xhs: None where it has none) and
    its slant (slants: None where not measured) the share `pull` of the way (ln for the x-height) to the targets txh and tsl (None: no slant
    target), both clamped; a chunk without a measure gets the median of those with one. -> scales, shears"""
    f = [None] * len(xhs)
    d = [None] * len(xhs)
    for c, (xh, sl) in enumerate(zip(xhs, slants)):
        if xh is not None and xh > 0 and txh > 0:
            f[c] = math.exp(min(STEADY_LNF, max(-STEADY_LNF, pull * math.log(txh / xh))))
        if sl is not None and tsl is not None:
            d[c] = min(STEADY_SHEAR, max(-STEADY_SHEAR, pull * (tsl - sl)))
    gf = [v for v in f if v is not None]
    gd = [v for v in d if v is not None]
    mf, md = (float(np.median(gf)) if gf else 1.0), (float(np.median(gd)) if gd else 0.0)
    return [mf if v is None else v for v in f], [md if v is None else v for v in d]


def steady_apply(x, y, f, d):
    """the chunk's points scaled about the baseline (y = 0) by f and sheared about it by d (x += d y)"""
    y = np.asarray(y, np.float64) * f
    return np.asarray(x, np.float64) * f + d * y, y


def assemble(chunks, gap):
    """chunks: (x, y, end, lab) per chosen chunk; side by side, `gap` apart; -> x, y, end, lab and each chunk's first index"""
    xs, ys, es, ls, offs = [], [], [], [], []
    cur, n = 0.0, 0
    for x, y, e, lab in chunks:
        x = np.asarray(x, np.float64)
        px = (x - x.min()) + cur
        cur = px.max() + gap
        offs.append(n)
        n += len(x)
        xs.append(px); ys.append(np.asarray(y, np.float64)); es.append(np.asarray(e, bool)); ls.append(np.asarray(lab, int))
    return np.concatenate(xs), np.concatenate(ys), np.concatenate(es), np.concatenate(ls), offs + [n]


def space_words(x, y, end, lab, offs, chars, word_of, wgaps, gap_idx):
    """each chunk after the first is moved so the gap to the one before is one the person leaves between words (drawn: gap_idx indexes wgaps)"""
    nb = xh_base(y, lab, chars)
    xh, base = nb if nb else (1.0, 0.0)
    P = Prep(x, y, end, lab, xh, base, chars, word_of)
    _, used = find_dots(P)
    keep = np.ones(len(x), bool)
    for k in used:
        keep[P.info[k]["a"]:P.info[k]["b"]] = False
    x = x.copy()
    shift, prevR, it = 0.0, 0.0, iter(gap_idx)
    for c in range(len(offs) - 1):
        sl = slice(offs[c], offs[c + 1])
        m = keep[sl] if keep[sl].any() else np.ones(offs[c + 1] - offs[c], bool)
        left, right = x[sl][m].min(), x[sl][m].max()
        qy = (y[sl][m] - base) / xh
        body = (qy >= BODY_LO) & (qy <= BODY_HI)
        if body.any():
            left, right = x[sl][m][body].min(), x[sl][m][body].max()
        if c > 0 and len(wgaps):
            shift = (prevR + max(0.2, float(wgaps[int(next(it))])) * xh) - left
        x[sl] += shift
        prevR = right + shift
    return x


UM_P_LEFT_FIRST, UM_SEP_MIN, UM_SEP_MAX = 0.7, 0.3, 0.9
UMBASE = {"\u00e4": "a", "\u00f6": "o", "\u00fc": "u", "\u00c4": "A", "\u00d6": "O", "\u00dc": "U"}


def repair_dots(x, y, end, lab, chars, word_of, stats, draws, um=None):
    """insert a dot stroke for every missing i / j; draws: per dot four numbers (two standard normals, two uniforms in [0, 1)).
    um = (stats, draws, umo): the marks over the umlauts of the line (umo[k] true for the characters written as an umlaut), six numbers per
    umlaut; returns the line and the number of dots inserted"""
    nb = xh_base(y, lab, chars)
    xh, base = nb if nb else (1.0, 0.0)
    P = Prep(x, y, end, lab, xh, base, chars, word_of)
    res, _ = find_dots(P)
    it = iter(draws)
    ins = []
    for r in res:
        if r["status"] != "missing":
            continue
        z1, z2, ua, ub = next(it), next(it), next(it), next(it)
        gap = stats["gap"] * (1 + z1 * 0.12)
        sz = stats["size"] * (1 + z2 * 0.15)
        a = -0.6 + 1.2 * ua
        before = ub < stats["before"]
        gap = min(1.4, max(0.12, gap))
        sz = min(0.45, max(0.05, sz))
        cx = (r["x0"] + r["x1"]) / 2 + stats["off"]
        cx = min(r["x1"] + 0.3, max(r["x0"] - 0.3, cx))
        cy = r["yt"] + gap
        d = np.array([math.cos(a), math.sin(a)]) * sz / 2
        qd = np.array([[cx, cy] - d, [cx, cy], [cx, cy] + d])
        idx = P.info[r["a"]]["a"] if before else P.info[r["b"]]["b"]
        ins.append((idx, r["c"], np.c_[qd[:, 0] * xh, base + qd[:, 1] * xh]))
    ndots = len(ins)
    failed = 0
    if um is not None:
        ust, udraws, umo = um
        uit = iter(udraws)
        xa, ya, ea, la = np.asarray(x, np.float64), np.asarray(y, np.float64), np.asarray(end, bool), np.asarray(lab, int)
        for k in range(len(chars)):
            if not umo[k]:
                continue
            ii = np.nonzero(la == k)[0]
            if not len(ii):
                failed += 1
                continue
            z1, z2, ua, ub2, ubf, uf = (next(uit) for _ in range(6))
            qx0, qx1, qyt = xa[ii].min() / xh, xa[ii].max() / xh, (ya[ii].max() - base) / xh
            gap = min(1.4, max(0.12, ust["gap"] * (1 + z1 * 0.12)))
            sz = min(0.45, max(0.05, ust["size"] * (1 + z2 * 0.15)))
            cx = min(qx1 + 0.3, max(qx0 - 0.3, (qx0 + qx1) / 2 + ust["off"]))
            cy = qyt + gap
            sep = min(UM_SEP_MAX, max(UM_SEP_MIN, ust["sep"] * (qx1 - qx0)))
            before = ubf < ust["before"]
            f, l = int(ii[0]), int(ii[-1])
            if before:
                at = f
                while at > 0 and not ea[at - 1]:
                    at -= 1
            else:
                at = l
                while at + 1 < len(ea) and not ea[at]:
                    at += 1
                at += 1
            nm = 2 if ust["pair"] else 1
            for j in range(nm):
                side = 0 if nm == 1 else (j if uf < UM_P_LEFT_FIRST else 1 - j)
                a = -0.6 + 1.2 * (ub2 if side else ua)
                mx = cx if nm == 1 else cx + (0.5 if side else -0.5) * sep
                d = np.array([math.cos(a), math.sin(a)]) * sz / 2
                qd = np.array([[mx, cy] - d, [mx, cy], [mx, cy] + d])
                ins.append((at, k, np.c_[qd[:, 0] * xh, base + qd[:, 1] * xh]))
    ins.sort(key=lambda t: (t[0], t[1]))
    ox, oy, oe, ol = [], [], [], []
    k = 0
    for i in range(len(x) + 1):
        while k < len(ins) and ins[k][0] == i:
            for t in range(3):
                ox.append(ins[k][2][t, 0]); oy.append(ins[k][2][t, 1]); oe.append(t == 2); ol.append(ins[k][1])
            k += 1
        if i < len(x):
            ox.append(x[i]); oy.append(y[i]); oe.append(bool(end[i])); ol.append(int(lab[i]))
    return np.array(ox), np.array(oy), np.array(oe, bool), np.array(ol, int), ndots, failed


# ------------------------------------------------------------------ the whole check

def check_trace(T, text, tol=1e-6):
    """Recompute every decision of one run from its trace; -> list of differences (empty: the C engine did what this does)"""
    bad = []
    nd, nc = T["nd"], T["nchunks"]
    ref = {}
    for L in T["ref"]["letters"]:
        ref[chr(L["cp"])] = dict(shape=np.array(L["shape"]).reshape(L["n"], NPT, 2), loo_c=np.array(L["loo_c"]), loo_d=np.array(L["loo_d"]),
                                 pool_c=L["pool_c"], pool_d=L["pool_d"])
    href = {chr(int(k)): v for k, v in T["ref"]["heights"].items()}
    chars = [[chr(u) for u in ch["chars"]] for ch in T["chunks"]]       # the base vowels of umlauts: they are scored as such
    own = [[None if D["n"] < 2 else own_xh(D["y"], D["k"], chars[c]) for c, ch in enumerate(T["chunks"]) for D in [ch["drafts"][d]]] for d in range(nd)]
    chosen = []
    for c in range(nc):
        scores, rej = {}, {}
        for d in range(nd):
            D = T["chunks"][c]["drafts"][d]
            if D["n"] < 2:
                continue
            xh = resolve_xh(own, c, d)
            if abs(xh - D["xh"]) > tol:
                bad.append("xh %d/%d" % (d, c))
            g = chunk_geom(D["x"], D["y"], D["end"], D["k"], chars[c], xh, href)
            for key in ("cross", "longest", "hout"):
                if abs(g[key] - D[key]) > tol:
                    bad.append("%s %d/%d: %g vs %g" % (key, d, c, g[key], D[key]))
            rej[d] = rejected(g)
            if "read" in D:                    # reading (genread): further from the text than the cut
                dist, ln = D["read"]
                rr = ln > 0 and dist > T["policy"]["read_cut"] * ln
                if rr != bool(D["rej_read"]):
                    bad.append("misread %d/%d" % (d, c))
                rej[d] = rej[d] or rr
            if rej[d] != bool(D["rej"]):
                bad.append("rejection %d/%d" % (d, c))
        usable = list(rej)
        keep = [d for d in usable if not rej[d]] or usable
        for d in keep:
            D = T["chunks"][c]["drafts"][d]
            s, n = score(D["x"], D["y"], D["end"], D["k"], chars[c], resolve_xh(own, c, d), ref)
            scores[d] = s
            if "score" not in D or abs(s - D["score"]) > 1e-6 or n != D["nscored"]:
                bad.append("score %d/%d" % (d, c))
        for d in usable:
            if d not in scores and "score" in T["chunks"][c]["drafts"][d]:
                bad.append("a rejected draft was scored %d/%d" % (d, c))
        best = min(keep, key=lambda d: (scores[d], d))
        chosen.append(best)
        pol = T["policy"]
        if not pol["keep_rejected"] and all(rej.values()):
            bad.append("a piece with every draft of a chunk rejected was kept %d" % c)
        if pol["score_cut"] > 0 and any(T["chunks"][c]["drafts"][d]["nscored"] > 0 for d in keep) and scores[best] > pol["score_cut"]:
            bad.append("a chunk with no consistent draft was kept %d" % c)
        if best != T["chunks"][c]["chosen"]:
            bad.append("chosen %d: %d vs %d" % (c, best, T["chunks"][c]["chosen"]))
    # the line
    nonsp = [i for i, ch in enumerate(text) if ch != " "]
    allchars = [UMBASE.get(text[i], text[i]) for i in nonsp]
    umo = [text[i] in UMBASE for i in nonsp]
    word_of, w = [], 0
    for ch in text:
        if ch == " ":
            w += 1
        else:
            word_of.append(w)
    word_of = np.array(word_of)
    st = T["steady"]
    xhs, slants = [], []
    for c in range(nc):
        D = T["chunks"][c]["drafts"][chosen[c]]
        xhs.append(D["own"])
        sl, ns = slant_of(np.array(D["x"], np.float32), np.array(D["y"], np.float32), D["end"])
        slants.append(sl if ns >= STEADY_STEPS else None)
    f, dsh = [1.0] * nc, [0.0] * nc
    if st["pull"] > 0:
        got = [s_ for s_ in slants if s_ is not None]
        tsl = st["dsc11"] if st["dsc12"] > 0.5 else (float(np.median(got)) if got else None)
        f, dsh = steady_of(xhs, slants, st["pull"], math.exp(st["dsc0"]), tsl)
    if max(abs(a - b) for a, b in zip(f + dsh, st["f"] + st["d"])) > tol:
        bad.append("steady hand: scales and shears")
    parts, first = [], 0
    for c in range(nc):
        D = T["chunks"][c]["drafts"][chosen[c]]
        px, py = steady_apply(np.array(D["x"], np.float32), np.array(D["y"], np.float32), st["f"][c], st["d"][c])
        parts.append((px, py, D["end"], np.array(D["k"], int) + first))
        first += len(chars[c])
    x, y, e, lab, offs = assemble(parts, 0.9)
    wg = T["wgaps"]
    x = space_words(x, y, e, lab, offs, allchars, word_of, wg, [int(i) for i in T["gap_draws"]])
    x, y, e, lab, nd_, failed = repair_dots(x, y, e, lab, allchars, word_of, T["dots"], T["dot_draws"], (T["um"], T["um_draws"], umo) if any(umo) else None)
    if failed:
        bad.append("an umlaut without ink was not refused")
    fin = T["final"]
    if len(x) != len(fin["x"]) or list(map(bool, e)) != list(map(bool, fin["end"])) or [nonsp[i] for i in lab] != fin["ch"]:
        bad.append("the line's structure")
    else:
        d = max(np.abs(x - np.array(fin["x"])).max(), np.abs(y - np.array(fin["y"])).max())
        if d > 1e-4:
            bad.append("the line's points differ by %g" % d)
    return bad
