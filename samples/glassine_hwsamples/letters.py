# SPDX-License-Identifier: GPL-2.0-or-later
"""My letters (spec 011 FR-009, FR-031, FR-034, FR-035): the person's alphabet, written on roomy
writing pages and shown on an overview. Toolkit-free: the lists, whether the alphabet is full,
the pages' layout, the division of a space's ink into its versions, where a stored sample sits in
a space again, and the overview's scale. letters pages (home.py) and the window (ui.py) draw and
act on what this decides.

A space is written with up to three versions of one character side by side. Each version is stored as
an ordinary prompted sample of that one character (spec 002 FR-007), `careful`, its strokes as
written (never scaled) in the space's own coordinates: the area of the sample is the space, its
line the space's height, so the guide the recognizer assumes (two thirds of a line from the top,
docs/recognizer.md, Size) is the dashed baseline the page draws."""

import itertools
import math
import os

from . import prompts as P
from .i18n import tr, N_

ALPHABET_FILE = "alphabet.txt"
MIN_VERSIONS = 3                  # lone samples that fill a place: as many as make a character covered (spec 003 FR-007)
MAX_VERSIONS = 3                  # a space yields up to three
PER_PAGE = 12                     # a writing page: 3 x 4, turned 4 x 3
MIN_W_MM, MIN_H_MM = 45.0, 35.0   # a space measured on the panel, at least (FR-034)
BASELINE = 2.0 / 3.0              # the baseline's place in a space: where the recognizer assumes the guide
DEFAULT_PER_MM = 1 / 0.224        # a screen whose size isn't known: glassine_ui.size's fallback, a design px at Default is 0.224 mm
PAUSE_MS = 2500                   # after this long without a stroke the spaces written are stored
GAP_MM = 2.0                      # strokes this near sideways belong to one version
WIDE_GAP_MM = 5.0                 # ... for the characters made of two marks side by side
TWO_MARKS = "\"'„“”‚‘’"
TAP_MM = 1.5                      # a pen that moves further than this from a Clear's press is writing
RATIO = 1.5                       # a cut between versions must be this many times wider than any gap left inside one
WIDE_RATIO = 2.2                # ink this many times as wide as it is tall is more than one character ...
WIDE_MIN_MM = 3.0               # ... where it is at least this tall (not a dash, a tilde)
PART_RATIO = 1.6                # versions near each other: the widest and the tallest against the least
ALIKE = 0.18                     # unlike() of two versions of one character, at most
UNEVEN = 0.1                    # ... and what each stroke one has more than the other adds, when cuts are compared
MARK_RATIO = 4.0                # a version this many times smaller than another is a mark of it
DOUBLES = TWO_MARKS + "W=:%…«»"     # characters made of two alike marks: one of them is no two versions
PART_OVER = 0.3                 # ... and how far one may reach into the next, of its width


# ---------------------------------------------------------------- the lists


def groups(lang, root=None):
    """the characters of a language's alphabet, one list per group (small letters, capitals, digits, the marks)"""
    base = os.path.join(root or P.models_dir(), lang)
    lines = P.read_lines(os.path.join(base, "prompts", ALPHABET_FILE)) or P.read_lines(os.path.join(base, ALPHABET_FILE))
    out = []
    for line in lines:
        if line.startswith("#"):
            continue
        out.append([c for c in line if not c.isspace()])
    return out


def alphabet_groups(langs, root=None):
    """the alphabet of the languages in use: each group the union of the languages' groups (English first, then
    the others by name), every character once, in the order of its first appearance"""
    order = sorted({P.base_lang(l) for l in langs}, key=lambda x: (x != "en", x))
    per = [groups(l, root) for l in order]
    out = []
    for i in range(max((len(g) for g in per), default=0)):
        seen, grp = set(), []
        for g in per:
            for c in g[i] if i < len(g) else []:
                if c not in seen:
                    seen.add(c)
                    grp.append(c)
        out.append(grp)
    return out


def flatten(groups_):
    """the groups as one list, in the order of the writing pages, no character twice"""
    seen, out = set(), []
    for g in groups_:
        for c in g:
            if c not in seen:
                seen.add(c)
                out.append(c)
    return out


def alphabet(langs, root=None):
    """the alphabet as one list, in the order of the writing pages, no character twice"""
    return flatten(alphabet_groups(langs, root))


def languages_in_use(state, available):
    """the prompt languages of this writer: the one chosen and those it was written in, among the languages the
    app has prompts for"""
    have = {P.base_lang(l) for l in available}
    used = {P.base_lang(l) for l in getattr(state, "langs", {})} | {P.base_lang(state.lang)}
    return sorted(used & have, key=lambda x: (x != "en", x)) or sorted(have, key=lambda x: (x != "en", x))[:1]


def lang_of(char, state_lang, langs, root=None):
    """the language a character's sample is written to: the writer's own when its alphabet has the character,
    else the first language that has it"""
    mine = P.base_lang(state_lang)
    for l in [mine] + [x for x in sorted(langs, key=lambda x: (x != "en", x)) if x != mine]:
        if any(char in g for g in groups(l, root)):
            return l
    return mine or "en"


# ---------------------------------------------------------------- what is written, and whether it is full


def lone_counts(rows, chars=None):
    """{character: lone samples}: the samples of one character on its own, written anywhere in the app (FR-031).
    rows: [(id, time, text)] or the recognizer's listing"""
    out = {}
    for r in rows:
        text = r[-1] if len(r) == 3 else r[4]
        if len(text) == 1 and (chars is None or text in chars):
            out[text] = out.get(text, 0) + 1
    return out


def written(counts, c):
    """a character shows in the person's hand: one lone sample is enough to see it"""
    return counts.get(c, 0) >= 1


def filled(counts, c):
    """a place is filled: as many lone samples as make the character covered (spec 003 FR-007)"""
    return counts.get(c, 0) >= MIN_VERSIONS


def is_full(chars, counts):
    """the alphabet is full when every character's place is filled (FR-031). counts: {character: lone samples},
    from lone_counts()"""
    return bool(chars) and all(filled(counts, c) for c in chars)


def nothing_written(chars, counts):
    return not any(written(counts, c) for c in chars)


def first_empty(chars, counts):
    """the index of the first character whose place isn't filled; None when the alphabet is full"""
    for i, c in enumerate(chars):
        if not filled(counts, c):
            return i
    return None


# ---------------------------------------------------------------- the writing pages


def px_per_mm(per_mm):
    """a panel's px per millimetre; 0 and the 1.0 a toolkit answers for a screen it knows nothing about: the default"""
    return DEFAULT_PER_MM if not per_mm or per_mm <= 1.0 else float(per_mm)


class Grid:
    """the spaces of a writing page laid out in a w x h area: cols x rows spaces of cw x ch"""

    def __init__(self, cols, rows, cw, ch, ox=0.0):
        self.cols, self.rows, self.cw, self.ch, self.ox = cols, rows, cw, ch, ox

    @property
    def n(self):
        return self.cols * self.rows

    def rect(self, i):
        r, c = divmod(i, self.cols)
        return (self.ox + c * self.cw, r * self.ch, self.cw, self.ch)

    def at(self, x, y):
        """the space index at x, y of the area, or None"""
        x -= self.ox
        if x < 0 or y < 0:
            return None
        c, r = int(x // self.cw), int(y // self.ch)
        return r * self.cols + c if c < self.cols and r < self.rows else None

    def __eq__(self, o):
        return isinstance(o, Grid) and (self.cols, self.rows, self.cw, self.ch, self.ox) == (o.cols, o.rows, o.cw, o.ch, o.ox)

    def __repr__(self):
        return "Grid(%d x %d of %.1f x %.1f)" % (self.cols, self.rows, self.cw, self.ch)


def page_grid(w, h, per_mm, land=None, pad=0.0):
    """the spaces of a page in a w x h area (px) on a panel of per_mm px per millimetre: up to 12, 3 across and 4
    down (turned, 4 across and 3 down), each at least 45 x 35 mm. A window with less room has fewer spaces, never
    smaller ones; one that has no room for a single space gets one at its least size (the area then shows part of
    it). pad: room left at each side of the spaces. -> Grid"""
    pm = px_per_mm(per_mm)
    w_all, w = w, w - 2 * pad
    mw, mh = MIN_W_MM * pm, MIN_H_MM * pm
    if land is None:
        land = w > h * 1.1
    best = None
    for cols in range(1, 5):
        for rows in range(1, 5):
            n = cols * rows
            if n > PER_PAGE or w / cols < mw - 1e-6 or h / rows < mh - 1e-6:
                continue
            # the most spaces, then the shape the screen has (3 x 4 upright, 4 x 3 turned), then the larger spaces
            shape = (cols >= rows) == land
            key = (n, shape, (w / cols) * (h / rows))
            if best is None or key > best[0]:
                best = (key, cols, rows)
    if best is None:
        return Grid(1, 1, max(w, mw), max(h, mh), pad)
    return Grid(best[1], best[2], w / best[1], h / best[2], pad)


def pages_of(n_chars, per_page):
    return max(1, -(-n_chars // max(1, per_page)))


def page_first(first, per_page):
    """the index of the first character of the page that holds `first`"""
    return (max(0, first) // max(1, per_page)) * max(1, per_page)


def baseline(h):
    """the baseline's y in a space of height h"""
    return h * BASELINE


# ---------------------------------------------------------------- dividing a space's ink into versions


def one_width(strokes):
    """the strokes with one width for every point: pressure, and tilt, only when every point has them (a mouse has
    neither)"""
    pts = [p for s in strokes for p in s]
    has_p = all(len(p) > 3 and p[3] is not None for p in pts)
    has_t = has_p and all(len(p) > 5 and p[4] is not None and p[5] is not None for p in pts)
    k = 6 if has_t else 4 if has_p else 3
    return [[tuple(p[:k]) for p in s] for s in strokes]


def extent(stroke):
    xs = [p[0] for p in stroke]
    return min(xs), max(xs)


def unlike(a, b):
    """how far two parts are from one shape, set left edge on left edge at their own heights: the mean distance of the
    points of each to the nearest of the other, over their height (0: the same)"""
    def pts(strokes):
        x0 = ink_bounds(strokes)[0]
        out = []
        for s in strokes:
            for p, q in zip(s, s[1:] or s):
                n = max(1, int(math.hypot(q[0] - p[0], q[1] - p[1]) / step))
                out += [(p[0] + (q[0] - p[0]) * k / n - x0, p[1] + (q[1] - p[1]) * k / n) for k in range(n)]
        return out[::max(1, len(out) // 60)]
    ba, bb = ink_bounds(a), ink_bounds(b)
    h = max(ba[3] - ba[1], bb[3] - bb[1], ba[2] - ba[0], bb[2] - bb[0], 1e-6)
    step = h / 24
    pa, pb = pts(a), pts(b)

    def far(u, v):
        return sum(min(math.hypot(p[0] - q[0], p[1] - q[1]) for q in v) for p in u) / len(u)
    return max(far(pa, pb), far(pb, pa)) / h


def by_order(strokes, most, pm, char=None, least=2, alike=False):
    """strokes that stand together, in the order they were written -> (parts, wide, unlike). parts: where they are two or three
    (most) versions written one after the other, left to right, the strokes of each: about as wide and as tall as
    each other, and the same shape (unlike) or, in ink too wide for its height to be one character (wide), without
    that; [] when it is one, or can't be told. least: not
    fewer parts than this; alike: the same shape in wide ink too"""
    x0, y0, x1, y1 = ink_bounds(strokes)
    w, h = x1 - x0, y1 - y0
    wide = h >= WIDE_MIN_MM * pm and w >= WIDE_RATIO * h
    best = None
    for v in range(min(most, len(strokes)), least - 1, -1):
        if len(strokes) > 24 or (char and char in DOUBLES):
            break
        for cuts in itertools.combinations(range(1, len(strokes)), v - 1):
            at = (0,) + cuts + (len(strokes),)
            parts = [strokes[a:b] for a, b in zip(at, at[1:])]
            bs = [ink_bounds(p) for p in parts]
            ws, hs = [max(b[2] - b[0], pm) for b in bs], [max(b[3] - b[1], pm) for b in bs]
            if max(ws) > PART_RATIO * min(ws) or max(hs) > PART_RATIO * min(hs):
                continue
            if max(a[2] - b[0] for a, b in zip(bs, bs[1:])) > PART_OVER * min(ws):      # (how far one reaches into the next)
                continue
            un = max(unlike(a, b) for a, b in zip(parts, parts[1:]))
            if un > ALIKE and (alike or not wide):
                continue
            un += UNEVEN * (max(map(len, parts)) - min(map(len, parts)))    # (a dot gone to the neighbour hardly shows in un)
            if best is None or un < best[0]:
                best = (un, parts)
        if best:
            break
    return (best[1] if best else []), wide, best[0] if best else 0.0


def in_writing_order(strokes):
    """one sample's strokes in the order they were written, by their first points' times (older samples were stored
    left to right)"""
    return sorted(strokes, key=lambda s: s[0][2]) if all(s and len(s[0]) > 2 for s in strokes) else list(strokes)


def split_versions(strokes, per_mm, char=None):
    """divide(), the strokes of each version in the order they came in strokes: the order they were written"""
    at = {id(s): i for i, s in enumerate(strokes)}
    out, why = divide(strokes, per_mm, char)
    return [sorted(v, key=lambda s: at[id(s)]) for v in out], why


def even(versions, pm, ratio):
    """none is this many times larger than another"""
    size = [max(b[2] - b[0], b[3] - b[1], pm) for b in map(ink_bounds, versions)]
    return max(size) <= ratio * min(size)


def whole(versions, pm):
    """the versions, unless one is only a mark of another (a dot that stands apart): then they can't be told"""
    return (versions, "") if even(versions, pm, MARK_RATIO) else ([], REASON_UNCLEAR)


def divide(strokes, per_mm, char=None):
    """a space's strokes -> (versions, reason): the strokes of each version (up to three, left to right), or
    ([], reason) when they can't be told apart. Strokes that overlap sideways or nearly touch belong to one
    version (an i's dot and stem, the two bars of =, the marks of ä, ", ;, %, !, ?, the two strokes of k or x); the
    gaps between versions are wider than those inside one. Ink too wide for one character, and
    shapes that repeat (versions near each other, or one's foot under the next), are divided by the order they were written in (by_order). With more than three groups left (a character of two
    marks side by side written three times), the versions are told apart only when the widest gaps are clearly
    wider than the rest. reason: "" for no ink, else a short sentence"""
    strokes = [s for s in strokes if s]
    if not strokes:
        return [], ""
    pm = px_per_mm(per_mm)
    thr = (WIDE_GAP_MM if char and char in TWO_MARKS else GAP_MM) * pm
    items = sorted(((extent(s), s) for s in strokes), key=lambda it: it[0][0])
    groups_ = []                                        # [left, right, [strokes]]
    for (a, b), s in items:
        if groups_ and a - groups_[-1][1] < thr:
            g = groups_[-1]
            g[1] = max(g[1], b)
            g[2].append(s)
        else:
            groups_.append([a, b, [s]])
    if len(groups_) == MAX_VERSIONS and even([g[2] for g in groups_], pm, PART_RATIO):
        return [g[2] for g in groups_], ""
    parts, _, un = by_order(strokes, MAX_VERSIONS, pm, char, least=MAX_VERSIONS, alike=True)
    if parts:                                           # three of one shape, one after the other: whatever the gaps
        more, _, un4 = by_order(strokes, MAX_VERSIONS + 1, pm, char, least=MAX_VERSIONS + 1, alike=True)
        return ([], REASON_UNCLEAR) if more and un4 < un else (parts, "")
    if len(groups_) < MAX_VERSIONS:                     # too few: some stand too near each other sideways
        parts, _, _ = by_order(strokes, 2, pm, char, alike=True)
        if parts:
            return parts, ""
        order = {id(s): i for i, s in enumerate(strokes)}
        out = []
        for i, g in enumerate(groups_):
            own = sorted(g[2], key=lambda s: order[id(s)])
            room = MAX_VERSIONS - len(out) - (len(groups_) - 1 - i)
            parts, wide, _ = by_order(own, room, pm, char)
            if wide and not parts:
                return [], REASON_UNCLEAR
            out += parts or [g[2]]
        return whole(out, pm)
    if len(groups_) == MAX_VERSIONS:
        return whole([g[2] for g in groups_], pm)
    gaps = sorted(((groups_[i + 1][0] - groups_[i][1], i) for i in range(len(groups_) - 1)), reverse=True)
    for v in range(MAX_VERSIONS, 1, -1):
        cuts = gaps[:v - 1]
        rest = gaps[v - 1][0]
        if cuts[-1][0] >= RATIO * max(rest, 1e-6) and cuts[-1][0] > thr:
            at = sorted(i for _, i in cuts)
            out, lo = [], 0
            for i in at + [len(groups_) - 1]:
                out.append([s for g in groups_[lo:i + 1] for s in g[2]])
                lo = i + 1
            return out, ""
    return [], REASON_UNCLEAR


REASON_UNCLEAR = N_("Hard to tell them apart. Leave a little more room between them.")


def reason_few(n):
    """what a space with n versions (1 or 2) says: the rest is for a place to be filled"""
    return {1: tr("Once more, and once more after that."), 2: tr("One more, a little apart.")}.get(n, "")


# ---------------------------------------------------------------- where a stored sample sits in a space


def sample_scale(sample, per_mm):
    """how much a stored sample's px are of this panel's: its px per millimetre against ours (true size), 1 when it
    has none"""
    pm = (sample.get("units") or {}).get("per_mm")
    return px_per_mm(per_mm) / pm if pm else 1.0


def ink_bounds(strokes):
    xs = [p[0] for s in strokes for p in s]
    ys = [p[1] for s in strokes for p in s]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else (0, 0, 0, 0)


def sample_baseline(sample):
    """the baseline's y of a stored sample, in its own px: the guide its ink sits on (two thirds of each line of its
    area from the top), else the ink's own bottom"""
    st = [s for s in sample.get("strokes") or [] if s]
    if not st:
        return 0.0
    ar = sample.get("area") or {}
    line = ar.get("line") or 0
    box = ar.get("box") or [0, 0, 0, 0]
    if in_a_space(sample):
        return box[1] + BASELINE * line         # the guide of the one line the box is
    x0, y0, x1, y1 = ink_bounds(st)
    if line > 0:
        k = max(0, int((((y0 + y1) / 2) - box[1]) // line))
        return box[1] + (k + BASELINE) * line
    return y1


def space_area(cw, ch, line, rot=0):
    """the area a space's samples are stored with: the app's ordinary line (the recognizer takes a size from it), and a
    box exactly one line high, from x 0, whose guide (two thirds of the line from its top) falls on the space's dashed
    baseline; the ink may leave the box. -> (x0, y0, x1, y1, line, rotation, baseline)"""
    base = baseline(ch)
    return (0, base - BASELINE * line, cw, base + (1 - BASELINE) * line, line, rot, base)


def in_a_space(sample):
    """a sample written on a writing page: its box starts at x 0 and is exactly one line high (space_area)"""
    ar = sample.get("area") or {}
    box = ar.get("box") or []
    line = ar.get("line") or 0
    if not (len(box) == 4 and box[0] == 0 and line > 0 and box[2] > 0 and abs((box[3] - box[1]) - line) < 1e-6):
        return False
    st = [s for s in sample.get("strokes") or [] if s]
    if not st:
        return True
    # ink whose middle isn't in the space (the first version of these pages kept it in the page's px): its place is unknown
    x0, y0, x1, y1 = ink_bounds(st)
    high = (box[1] + BASELINE * line) / BASELINE
    return 0 <= (x0 + x1) / 2 <= box[2] and 0 <= (y0 + y1) / 2 <= high


def place_in_space(sample, cw, ch, per_mm):
    """the strokes of a sample written in a space, set into a space of cw x ch as they were written: true size,
    the baseline on the baseline, centred as the space was; -> strokes (copies)"""
    st = [[tuple(p) for p in s] for s in sample.get("strokes") or [] if s]
    k = sample_scale(sample, per_mm)
    box = (sample.get("area") or {}).get("box") or [0, 0, cw, ch]
    dx = (cw - (box[2] - box[0]) * k) / 2
    dy = baseline(ch) - sample_baseline(sample) * k
    return [[(p[0] * k + dx, p[1] * k + dy) + tuple(p[2:]) for p in s] for s in st]


def side_by_side(samples, cw, ch, per_mm, gap_mm=6.0):
    """side_by_side_each() with the strokes of all the samples in one list"""
    return [st for _, sts in side_by_side_each(samples, cw, ch, per_mm, gap_mm) for st in sts]


def side_by_side_each(samples, cw, ch, per_mm, gap_mm=6.0):
    """samples written elsewhere (their place on a page unknown), set side by side on the baseline at true size,
    centred in a space of cw x ch; -> [(sample, its strokes)]. A row too wide for the space is moved left to fit"""
    pm = px_per_mm(per_mm)
    boxes, total = [], 0.0
    for smp in samples:
        st = [s for s in smp.get("strokes") or [] if s]
        if not st:
            continue
        k = sample_scale(smp, per_mm)
        x0, _, x1, _ = ink_bounds(st)
        boxes.append((smp, st, k, x0, (x1 - x0) * k))
        total += (x1 - x0) * k
    total += gap_mm * pm * max(0, len(boxes) - 1)
    x = max(0.0, (cw - total) / 2)
    out = []
    for smp, st, k, x0, w in boxes:
        by = sample_baseline(smp)
        dy = baseline(ch) - by * k
        out.append((smp, [[(x + (p[0] - x0) * k, p[1] * k + dy) + tuple(p[2:]) for p in s] for s in st]))
        x += w + gap_mm * pm
    return out


# ---------------------------------------------------------------- the overview


def glyph(sample):
    """a stored sample as one drawing for the overview: [[(x, y)]] in millimetres, x from the ink's left, y from its
    baseline (up is negative); None when it has no ink or no size"""
    st = [s for s in sample.get("strokes") or [] if s]
    pm = (sample.get("units") or {}).get("per_mm")
    if not st or not pm:
        return None
    x0, _, _, _ = ink_bounds(st)
    by = sample_baseline(sample)
    return [[((p[0] - x0) / pm, (p[1] - by) / pm) for p in s] for s in st]


def glyph_size(g):
    """(width, height above the baseline, depth below it) of a glyph in mm"""
    xs = [p[0] for s in g for p in s]
    ys = [p[1] for s in g for p in s]
    return max(xs), max(0.0, -min(ys)), max(0.0, max(ys))


def overview_scale(glyphs, cell_w, room_above, room_below):
    """one scale for every letter of the overview (px per mm): the one at which the usual letter (all but the
    largest tenth) fits its cell, so a letter that is too large stands out instead of being fitted"""
    sizes = [glyph_size(g) for g in glyphs if g]
    if not sizes:
        return 3.0

    def high(v):
        v = sorted(v)
        return v[min(len(v) - 1, int(len(v) * 0.9))] or 1.0
    w, up, down = high([s[0] for s in sizes]), high([s[1] for s in sizes]), high([s[2] for s in sizes])
    return max(0.5, min(cell_w / max(w, 1.0), room_above / max(up, 1.0), room_below / max(down, 1.0)))


def preferred_id(char, model, rows):
    """which written version the overview shows for char: the one the font prefers (the favourite way of the letter
    model, else the way most used; one of its samples that is a lone sample of the character), else the newest lone
    sample. rows: [(id, time, text)]; -> id or None"""
    lone = {r[0]: r[1] for r in rows if r[-1] == char}
    if not lone:
        return None
    d = ((model or {}).get("chars") or {}).get(char) or {}
    vs = [v for v in d.get("variants") or [] if not v.get("left_out") and any(i in lone for i in v.get("ids") or [])]
    if vs:
        v = max(vs, key=lambda v: (bool(v.get("favourite")), v.get("use", 0)))
        ids = [i for i in v.get("ids") or [] if i in lone]
        return max(ids, key=lambda i: lone[i])
    return max(lone, key=lambda i: lone[i])


def newest(char, rows, n=MAX_VERSIONS):
    """the ids of the last n lone samples of char, oldest first (the versions of a space opened again)"""
    lone = sorted(((r[1], r[0]) for r in rows if r[-1] == char))
    return [i for _, i in lone[-n:]]


# ---------------------------------------------------------------- the spaces' ink


def ink_key(strokes):
    """what identifies a space's ink: changes with any stroke added, taken or moved"""
    return (len(strokes), sum(len(s) for s in strokes),
            round(sum(p[0] + 3 * p[1] for s in strokes for p in s), 3))


def strokes_key(strokes):
    """exactly one set of strokes, whatever their order: what a stored sample stands for in a space"""
    return tuple(sorted(tuple((round(p[0], 4), round(p[1], 4), round(p[2], 3)) for p in s) for s in strokes if s))


def plan_store(placed, versions):
    """what storing a space's versions does, given the samples it stands for (placed: {id: the strokes as placed}):
    a version of exactly the strokes of one stored sample keeps that id and isn't stored again; only the others are
    new; only a stored sample that isn't a version of its own any more goes (after the new ones are kept).
    -> (kept [(id, version)], new [versions], gone [ids])"""
    by_key = {}
    for i, st in placed.items():
        by_key.setdefault(strokes_key(st), i)
    kept, new, used = [], [], set()
    for v in versions:
        i = by_key.get(strokes_key(v))
        if i is not None and i not in used:
            used.add(i)
            kept.append((i, v))
        else:
            new.append(v)
    return kept, new, [i for i in placed if i not in used]


class Space:
    """one character's space: its ink (strokes in the space's own px), the samples it stands for (`ids`: stored from
    this ink or opened with it), the key of the ink as it was stored, and what it says"""

    def __init__(self, char):
        self.char = char
        self.strokes = []
        self.ids = []                   # the samples this space shows: replaced once new ones are kept (FR-035)
        self.key = None                 # ink_key() of the ink the ids were made from; None: nothing to compare
        self.loaded = False             # what is stored was opened into the space (or there is nothing to open)
        self.reason = ""                # why it isn't finished (a short sentence)
        self.busy = 0                   # stores queued or running for it
        self.placed = {}                # {sample id: its strokes exactly as set in the space}: what a store leaves alone
        self.queued = None              # ink_key() of the ink last handed to a store (not stored twice)
        self.raw = None                 # the stored samples' JSON, to set into the space as written (restore_space)
        self.cleared = False            # the person cleared it: what is stored isn't put back until they write again

    def dirty(self):
        return bool(self.strokes) and ink_key(self.strokes) != self.key

    def clear(self):
        self.strokes = []
        self.reason = ""


class Book:
    """the spaces of the alphabet by character; what a page shows is looked up here"""

    def __init__(self, chars):
        self.chars = list(chars)
        self.spaces = {c: Space(c) for c in self.chars}

    def space(self, c):
        return self.spaces[c]

    def dirty(self):
        return [c for c in self.chars if self.spaces[c].dirty()]

    def snapshot(self, c, per_mm):
        """what storing c's ink would do now: ("none", [], "") nothing to store, ("unclear", [], reason), or
        ("ok", versions, reason): the versions and a note when fewer than three"""
        sp = self.spaces[c]
        if not sp.dirty():
            return "none", [], ""
        versions, why = split_versions(sp.strokes, per_mm, c)
        if not versions:
            return "unclear", [], why
        return "ok", versions, reason_few(len(versions)) if len(versions) < MIN_VERSIONS else ""


# ---------------------------------------------------------------- the pages, and the pen on them

GRID_PAD = 16                     # room at each side of the spaces, in design px
CLEAR_W, CLEAR_H = 80, 44         # a space's Clear, in design px (a target of its own, at the space's top right)


def restore_space(sp, cw, ch, per_mm):
    """the stored samples of a space (sp.raw: their JSON) set into it as written, unless the person has cleared it or
    written in it since: true size, on the baseline; where a sample's place on a page is unknown (written elsewhere),
    side by side on the baseline"""
    if not getattr(sp, "raw", None) or sp.dirty() or sp.cleared or sp.busy:
        return
    raw = sp.raw
    if all(in_a_space(s) for s in raw):
        each = [(s, place_in_space(s, cw, ch, per_mm)) for s in raw]
    else:
        each = side_by_side_each(raw, cw, ch, per_mm)
    each = [(s, in_writing_order(sts)) for s, sts in each]
    strokes = [st for _, sts in each for st in sts]
    sp.placed = {s["id"]: sts for s, sts in each if s.get("id") is not None and sts}
    sp.strokes = strokes
    sp.key = ink_key(strokes)
    if all(in_a_space(s) for s in raw) and len(split_versions(strokes, per_mm, sp.char)[0]) > len(sp.placed):
        sp.key = None                   # stored as fewer versions than it holds: divided and stored again when left



class Writing:
    """what is open in My letters' writing pages: the spaces' ink, the page, the marked character, the layout; and the
    pen on them. A stroke belongs to the space most of it lies in (FR-034).
    Toolkit-free: the window hands over what the pen reports and draws what this holds; every call
    that changes what is shown answers with the rectangle (x, y, w, h) to draw again, never the whole page when a
    stroke or a Clear changes a space."""

    def __init__(self, chars):
        self.chars = list(chars)
        self.book = Book(self.chars)
        self.first = 0                  # the index of the first character of the page shown
        self.mark = None                # the written character the page was opened for: framed, nothing more (FR-035)
        self.grid = None                # the page's spaces (page_grid)
        self.per_mm = 0.0               # the px per millimetre samples are stored with (the app's units)
        self.mm = 0.0                   # the area's true px per millimetre on the panel: what the spaces are measured with
        self.z = 1.0                    # px of the area per design px (the Clear targets are in design px)
        self.size = (0, 0)
        self.cur = None                 # the stroke being written (in its space's px)
        self.last = None                # its last point, in the area's px
        self.cur_space = None
        self.cur_was = None             # (cleared, reason) of its space before it
        self.tap = None                 # a pen or finger pressed on a Clear: its character, acts when it lifts there
        self.tap_ink = None             # the pen's points since it went down on a Clear: a stroke once it moves on

    # ---- the page

    @property
    def per_page(self):
        return self.grid.n if self.grid else PER_PAGE

    @property
    def pages(self):
        return pages_of(len(self.chars), self.per_page)

    @property
    def page(self):
        return self.first // self.per_page + 1

    def page_chars(self):
        return self.chars[self.first:self.first + self.per_page]

    def set_area(self, w, h, per_mm, z=1.0, mm=0.0):
        """the area the spaces are laid out in; mm: its true px per millimetre where that isn't per_mm;
        -> True when the layout changed (the page is drawn again)"""
        per_mm = px_per_mm(per_mm)
        self.mm = mm if mm > 0 else per_mm
        g = page_grid(w, h, self.mm, pad=GRID_PAD * z)
        same = g == self.grid and (w, h) == self.size and z == self.z
        self.grid, self.per_mm, self.z, self.size = g, per_mm, z, (w, h)
        self.first = page_first(self.first, g.n)
        if not same:
            for c in self.page_chars():
                restore_space(self.book.space(c), g.cw, g.ch, per_mm)
        return not same

    def turn(self, d):
        """a page on (d=1) or back (-1); never past the first or the last; the page's first index"""
        self.first = max(0, min(self.first + d * self.per_page, page_first(len(self.chars) - 1, self.per_page)))
        self.mark = None
        return self.first

    def show(self, char, mark=False):
        """the page that holds char, char marked when asked"""
        i = self.chars.index(char)
        self.first = page_first(i, self.per_page)
        self.mark = char if mark else None

    # ---- where things are

    def space_rect(self, c):
        i = self.chars.index(c) - self.first
        if not self.grid or not 0 <= i < self.grid.n:
            return None
        return self.grid.rect(i)

    def char_at(self, x, y):
        if not self.grid:
            return None
        i = self.grid.at(x, y)
        j = None if i is None else self.first + i
        return self.chars[j] if j is not None and j < len(self.chars) else None

    def has(self, c):
        sp = self.book.space(c)
        return bool(sp.strokes or sp.ids)

    def clear_rect(self, c):
        """the target of c's Clear: at the top right of the space; None when there is nothing to clear"""
        r = self.space_rect(c)
        if not r or not self.has(c):
            return None
        w, h = CLEAR_W * self.z, CLEAR_H * self.z
        return (r[0] + r[2] - w, r[1], w, h)

    def clear_at(self, x, y):
        c = self.char_at(x, y)
        r = self.clear_rect(c) if c else None
        return c if r and r[0] <= x < r[0] + r[2] and r[1] <= y < r[1] + r[3] else None

    def clear(self, c):
        """Clear: this space's ink goes; the samples it stands for stay until what is written next is stored
        (FR-035); -> the rectangle to draw again"""
        sp = self.book.space(c)
        sp.clear()
        sp.cleared = True
        return self.space_rect(c)

    # ---- the pen

    def _local(self, point):
        """a point of the area in the px of the space being written in"""
        r = self.space_rect(self.cur_space.char) or (0, 0)
        return (point[0] - r[0], point[1] - r[1]) + tuple(point[2:])

    def _start(self, c, point):
        sp = self.book.space(c)
        self.cur_space = sp
        self.cur_was = (sp.cleared, sp.reason)
        self.cur = [self._local(point)]
        self.last = point
        sp.strokes.append(self.cur)
        sp.cleared = False
        sp.reason = ""

    def press(self, x, y, point):
        """the pen goes down at x, y with point (a stroke's first point): on a Clear it is a tap, in a space that takes
        the pen it starts a stroke there; -> the rectangle to draw again, or None when nothing changed"""
        c = self.clear_at(x, y)
        if c:
            self.tap, self.tap_ink = c, [point]
            return None
        c = self.char_at(x, y)
        if not c:
            return None
        self._start(c, point)
        return (point[0] - 3, point[1] - 3, 6, 6)

    def move(self, point):
        """-> the rectangle the new piece of the stroke touches. A pen that went down on a Clear and moves on is
        writing (a tall letter reaches there): the stroke starts where it went down"""
        if self.tap and self.tap_ink:
            self.tap_ink.append(point)
            a = self.tap_ink[0]
            if math.hypot(point[0] - a[0], point[1] - a[1]) < TAP_MM * self.mm:
                return None
            pts, c = self.tap_ink, self.tap
            self.tap = self.tap_ink = None
            self._start(c, pts[0])
            self.cur.extend(self._local(p) for p in pts[1:])
            self.last = point
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            return (min(xs) - 4, min(ys) - 4, max(xs) - min(xs) + 8, max(ys) - min(ys) + 8)
        if self.cur is None:
            return None
        last, self.last = self.last, point
        self.cur.append(self._local(point))
        return (min(last[0], point[0]) - 4, min(last[1], point[1]) - 4, abs(point[0] - last[0]) + 8, abs(point[1] - last[1]) + 8)

    def release(self, x, y, point=None):
        """the pen lifts: a stroke ends (-> (character, None)), or a tap on a Clear acts when it lifts on it (-> (character,
        the rectangle drawn again)); (None, None) when nothing was going on"""
        if self.tap:
            c, self.tap, self.tap_ink = self.tap, None, None
            if self.clear_at(x, y) == c:
                return c, self.clear(c)
            return None, None
        if self.cur is None:
            return None, None
        if point is not None:
            self.cur.append(self._local(point))
        sp = self._settle()
        self.cur = self.cur_space = None
        return sp.char, None

    def _settle(self):
        """the stroke just written goes to the space most of it lies in: a pen that comes down
        just beside a space's edge would leave a stroke there that only the neighbour's Clear removes; -> its space"""
        sp, st = self.cur_space, self.cur
        r = self.space_rect(sp.char)
        if not r:
            return sp
        inside = {}
        for a, b in zip(st, st[1:]):
            c = self.char_at((a[0] + b[0]) / 2 + r[0], (a[1] + b[1]) / 2 + r[1])
            if c:
                inside[c] = inside.get(c, 0.0) + math.hypot(b[0] - a[0], b[1] - a[1])
        c = max(inside, key=inside.get, default=sp.char)
        if c == sp.char or inside[c] <= inside.get(sp.char, 0.0):
            return sp
        to = self.space_rect(c)
        sp.strokes = [s for s in sp.strokes if s is not st]
        sp.cleared, sp.reason = self.cur_was
        new = self.book.space(c)
        new.strokes.append([(p[0] + r[0] - to[0], p[1] + r[1] - to[1]) + tuple(p[2:]) for p in st])
        new.cleared, new.reason = False, ""
        return new

    def finished(self, c):
        """the space holds as many versions as fill a place, stored or not"""
        return len(self.book.space(c).ids) >= MIN_VERSIONS
