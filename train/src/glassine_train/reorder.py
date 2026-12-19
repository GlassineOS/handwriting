"""A human stroke order for ink whose drawing order was lost.

The BRUSH dataset (brush.py; Kotani, Tellex and Tompkin, "Generating Handwriting via
Decoupled Style Descriptors", ECCV 2020) does not keep the order in which its writers drew
their strokes: its appendix B says the authors disregarded the temporal order and put a
stroke before another whenever it lies wholly to the left of it. What that sort cannot
leave is the commonest late stroke of real writing: the dot of an i or a j, the bar of a t
or an f, made after later letters of the word. In BRUSH under 1 % of the detached marks
come after a later letter; in sets that keep the real order (UNIPEN's words, the samples of
a person) about half of the dots and a third of the bars do. A model that learns from BRUSH
as it is learns that a mark always follows its letter.

`humanize` gives a line such an order back. Only the order of whole strokes changes: no
point moves, nothing is drawn, and the pen's travel between strokes follows the new order
(readers take it from one stroke's end to the next stroke's start). Strokes that write
several letters (a joined run) and strokes of one letter overlapping each other keep their
stored order, which the sort left as drawn (how often a letter starts with its bar or dot
in BRUSH lies between UJIpenchars2's and UNIPEN's isolated letters, both in real order). A
detached mark (a stroke writing one letter that is not that letter's longest stroke) whose
letter is not in the word's last run may be DEFERRED: taken from its place and put after a
later run of its word, most often at the word's end. Never past its word.

How often is the writer's habit (`Habit`), drawn once per writer and seed (`habit`), so a
writer defers consistently and writers differ: per mark kind (a dot, a flat bar, any other
mark) the chance it is deferred, the chance a deferred mark goes to the word's end (else
after the next run), and the chance the marks at one place go left to right. The
distributions (`PROFILE`) are aggregate numbers measured on ink in its real order (UNIPEN's
isolated words, by donor group, train and dev parts only; Guyon et al., ICPR 1994) by the
same label-free measure the sets are compared with; no ink of those sets is used. The same
seed gives the same order.
"""

import zlib
from dataclasses import dataclass

import numpy as np

from . import brush

DOT_ARC = 0.35  # a mark shorter than this many x-heights along its path is a dot
BAR_FLAT = 2.5  # a mark at least this many times as wide as high, 0.25 to 2.5 x-heights wide, is a bar

# Distributions of a writer's habit (fitted in the private data directory, rehum/; aggregates only).
# per kind: share of writers who never defer, else a Beta(a, b) chance per eligible mark (times scale, at most 1);
# the kinds' chances are tied by a Gaussian copula of correlation `rho` (a writer who defers dots
# defers bars more often too). end: chance a deferred mark goes to the word's end; ltr: chance a
# place's marks go left to right.
PROFILE = {
    "dot": {"never": 0.05, "a": 0.4, "b": 0.33, "scale": 1.15},
    "bar": {"never": 0.04, "a": 0.8, "b": 1.5, "scale": 0.75},
    "other": {"never": 0.11, "a": 0.16, "b": 3.03, "scale": 0.3},
    "rho": 0.65,
    "end": (0.97, 0.03),   # mean, sd across writers
    "ltr": (0.15, 0.15),
}


@dataclass
class Habit:
    dot: float
    bar: float
    other: float
    end: float
    ltr: float


def habit(writer: str, seed: int = 0, profile: dict | None = None) -> Habit:
    """The writer's habit, the same for the same writer and seed."""
    from statistics import NormalDist
    p = profile or PROFILE
    r = np.random.default_rng(zlib.crc32(f"humanize:{seed}:{writer}".encode()))
    z = r.multivariate_normal(np.zeros(3), np.full((3, 3), p["rho"]) + (1 - p["rho"]) * np.eye(3))
    u = [NormalDist().cdf(float(x)) for x in z]
    out = []
    for k, ui in zip(("dot", "bar", "other"), u):
        q = p[k]
        if ui < q["never"]:
            out.append(0.0)
            continue
        out.append(min(1.0, q.get("scale", 1.0) * _beta_ppf((ui - q["never"]) / (1 - q["never"]), q["a"], q["b"])))
    end = float(np.clip(r.normal(*p["end"]), 0.5, 1.0))
    ltr = float(np.clip(r.normal(*p["ltr"]), 0.0, 1.0))
    return Habit(out[0], out[1], out[2], end, ltr)


def _beta_ppf(u: float, a: float, b: float) -> float:
    """quantile of Beta(a, b) by bisection on a fine numerical cdf (no scipy needed)"""
    x = np.linspace(0, 1, 4001)[1:-1]
    pdf = np.exp((a - 1) * np.log(x) + (b - 1) * np.log1p(-x))
    cdf = np.cumsum(pdf)
    cdf /= cdf[-1]
    return float(np.interp(u, cdf, x))


def _arc(q: np.ndarray) -> float:
    return float(np.linalg.norm(np.diff(q, axis=0), axis=1).sum()) if len(q) > 1 else 0.0


def mark_kind(q: np.ndarray, xh: float) -> str:
    """dot, bar or other, for a stroke's points (any unit) and the writer's x-height in it"""
    if _arc(q) < DOT_ARC * xh:
        return "dot"
    w, h = float(np.ptp(q[:, 0])), float(np.ptp(q[:, 1]))
    if 0.25 * xh <= w <= 2.5 * xh and w >= BAR_FLAT * max(h, 1e-6 * xh):
        return "bar"
    return "other"


def plan(text: str, strokes: list[np.ndarray], owner: list[np.ndarray], xh: float, hb: Habit,
         rng: np.random.Generator, stats: dict | None = None) -> list[int]:
    """The new order of a line's strokes (indices into `strokes`). strokes: points per stroke in
    stored order; owner: each point's character (index into text); xh: the writer's x-height in
    the strokes' unit."""
    n = len(strokes)
    st = stats if stats is not None else {}
    word, w = {}, 0
    for i, c in enumerate(text):
        if c == " ":
            w += 1
        else:
            word[i] = w
    chars = [sorted({int(c) for c in o if 0 <= c < len(text) and text[int(c)] != " "}) for o in owner]
    # each letter's body: of the strokes writing it, the one with most of its points
    best = {}
    for j, cs in enumerate(chars):
        for c in cs:
            k = int(np.sum(owner[j] == c))
            if c not in best or k > best[c][0]:
                best[c] = (k, j)
    body = {c: j for c, (_, j) in best.items()}
    isbody = set(body.values())
    runs = sorted(isbody, key=lambda j: (min(chars[j]), j))   # body strokes in text order
    deferred = {}                                             # stroke -> run stroke it goes after, or ("end", word)
    for j, cs in enumerate(chars):
        if len(cs) != 1 or j in isbody or not text[cs[0]].isalpha():
            continue
        c = cs[0]
        wc = word.get(c)
        own = body[c]
        later = [r for r in runs if min(chars[r]) > max(chars[own]) and word.get(min(chars[r])) == wc]
        kd = mark_kind(strokes[j], xh)
        st[kd + ":marks"] = st.get(kd + ":marks", 0) + 1
        if not later:
            continue
        st[kd + ":eligible"] = st.get(kd + ":eligible", 0) + 1
        if rng.random() >= getattr(hb, kd):
            continue
        st[kd + ":deferred"] = st.get(kd + ":deferred", 0) + 1
        deferred[j] = ("end", wc) if rng.random() < hb.end else ("after", later[0])
    keep = [j for j in range(n) if j not in deferred]
    # where each place ends in `keep`: after a run = after the run and the strokes of its letters that follow it
    def after_run(r):
        i = keep.index(r)
        top = max(chars[r])
        while i + 1 < len(keep) and chars[keep[i + 1]] and max(chars[keep[i + 1]]) <= top and min(chars[keep[i + 1]]) >= min(chars[r]):
            i += 1
        return i

    def word_end(wc):
        idx = [i for i, j in enumerate(keep) if chars[j] and word.get(min(chars[j])) == wc]
        return max(idx) if idx else len(keep) - 1
    slots = {}
    for j, (how, x) in deferred.items():
        pos = word_end(x) if how == "end" else after_run(x)
        slots.setdefault(pos, []).append(j)
    out = []
    for i, j in enumerate(keep):
        out.append(j)
        if i in slots:
            ms = sorted(slots[i], key=lambda m: float(strokes[m][:, 0].mean()))
            out += ms if rng.random() < hb.ltr else ms[::-1]
    assert sorted(out) == list(range(n))
    return out


def humanize(ln: brush.Line, xh_px: float, hb: Habit, rng: np.random.Generator, stats: dict | None = None) -> brush.Line:
    """The line with its strokes in a human order (module docstring); points and labels untouched."""
    idx = brush.strokes_of(ln)
    order = plan(ln.text, [ln.xy[i] for i in idx], [ln.owner[i] for i in idx], xh_px, hb, rng, stats)
    if order == list(range(len(idx))):
        return ln
    sel = np.concatenate([idx[k] for k in order])
    ends = np.zeros(len(sel), bool)
    ends[np.cumsum([len(idx[k]) for k in order]) - 1] = True
    return brush.Line(ln.writer, ln.drawing, ln.text, ln.xy[sel], ends, ln.owner[sel])
