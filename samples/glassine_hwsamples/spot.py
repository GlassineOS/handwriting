# SPDX-License-Identifier: GPL-2.0-or-later
"""Which one did you write? (spec 009): pair sets, rounds, answers and the counts that may leave.

A pair set is a folder the person copied onto the tablet (docs/samples.md, "Pair sets"): the
same text in two inks, the person's own held-back writing and the generator's imitation of
their style. The screen shows both inks side by side and the person taps the one they wrote;
the spot rate is the share of pairs where they picked their own.

Nothing here touches the samples store, the recognizer or an export of samples: the sets and
the answers are the person's data in places of their own beside the store, and the only thing
that may leave is the counts file of count_file(). Python 3 standard library only (no
toolkit), so the rules are tested on the host."""

import datetime
import json
import math
import os
import random
import re
from .i18n import tr, N_, P_

FORMAT = 1                      # the pair set format this app reads
COUNTS_VERSION = 1              # the counts export
ANSWERS_VERSION = 1             # the answers file (an additive minor bump of the sample store, docs/samples.md)
KINDS = ("char", "word", "sentence")
KIND_NAMES = {"char": N_("Characters"), "word": N_("Words"), "sentence": N_("Sentences")}
MIN_PAIRS = 6                   # a set with fewer usable pairs is not used
ROUND = 12                      # pairs in a round
UNDER = 5                       # a count below this leaves the device as "under 5"
LIMIT = 1e6                     # a coordinate beyond this can't be drawn
MAX_FILE = 64 << 20             # a set.json larger than this is not read
COUNTS_FORMAT = "glassine-handwriting-spot-counts"

# why a set is not used (the page says it after "Not used: ")
NEWER = N_("made for a newer version of this app")
DAMAGED = N_("it can't be read, or is not complete")
HELD_BACK = N_("it doesn't say which of your samples were held back")


def small(n, skipped=0):
    s = P_(n, "only %d usable pair, at least %d are needed", "only %d usable pairs, at least %d are needed") % (n, MIN_PAIRS)
    return s + (tr(" (%d skipped: not drawable, or the same ink twice)") % skipped if skipped else "")


# ---------------------------------------------------------------- places


def data_dir():
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "glassine")


def sets_dir():
    """where the person puts pair sets: a folder each, beside the samples store, never inside it"""
    return os.path.join(data_dir(), "handwriting-pairs")


def answers_path():
    """the answers, a place of their own beside the store (erased with the samples, never exported with them)"""
    return os.path.join(data_dir(), "handwriting-spot", "answers.jsonl")


def private_dir(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)


def sync_dir(path):
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


# ---------------------------------------------------------------- reading a set


class Unusable(Exception):
    def __init__(self, key, reason):
        super().__init__(reason)
        self.key, self.reason = key, reason


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and abs(v) <= LIMIT


def clean_ink(ink):
    """the strokes as [[(x, y)]] when the app can draw them, else None: at least one stroke, no
    empty stroke, every point two or more finite numbers in range. Own ink and imitation take
    the same path, so nothing but the points is kept of either (FR-004)"""
    st = ink.get("strokes") if isinstance(ink, dict) else None
    if not isinstance(st, list) or not st:
        return None
    out = []
    for s in st:
        if not isinstance(s, list) or not s:
            return None
        pts = []
        for p in s:
            if not isinstance(p, (list, tuple)) or len(p) < 2 or not _num(p[0]) or not _num(p[1]):
                return None
            pts.append((float(p[0]), float(p[1])))
        out.append(pts)
    return out


def _text(v, limit, key="damaged"):
    if not isinstance(v, str) or not v.strip():
        raise Unusable(key, DAMAGED)
    return "".join(c for c in v.strip() if c.isprintable())[:limit]


ID = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")


def _when(v):
    if not isinstance(v, str):
        raise Unusable("damaged", DAMAGED)
    try:
        d = datetime.datetime.fromisoformat(v.strip().replace("Z", "+00:00"))
    except ValueError:
        raise Unusable("damaged", DAMAGED)
    if d.tzinfo:
        d = d.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    return d


def parse_set(doc):
    """a set.json's content -> the set: {"id", "name", "made" (datetime), "made_text", "generator",
    "pairs": [{"id", "kind", "text", "own", "imitation"}], "skipped": {...}}; raises Unusable.
    A newer format is refused before anything else is read; every pair must declare that its own ink
    was held back from the style (FR-005); a pair whose ink can't be drawn is skipped, one whose two
    inks are equal is dropped (both counted); fewer than MIN_PAIRS left is refused"""
    if not isinstance(doc, dict):
        raise Unusable("damaged", DAMAGED)
    fmt = doc.get("format")
    if isinstance(fmt, bool) or not isinstance(fmt, int):
        raise Unusable("damaged", DAMAGED)
    if fmt > FORMAT:
        raise Unusable("newer", NEWER)
    if fmt < FORMAT:
        raise Unusable("damaged", DAMAGED)
    sid = doc.get("id")
    if not isinstance(sid, str) or not ID.match(sid) or len(sid) < 8:
        raise Unusable("damaged", DAMAGED)
    name = _text(doc.get("name"), 80)
    generator = _text(doc.get("generator"), 40)
    made = _when(doc.get("made"))
    raw = doc.get("pairs")
    if not isinstance(raw, list):
        raise Unusable("damaged", DAMAGED)
    ids, pairs, skipped = set(), [], {"undrawable": 0, "identical": 0}
    held = True
    for p in raw:
        if not isinstance(p, dict) or not isinstance(p.get("id"), str) or not ID.match(p["id"]) or p["id"] in ids:
            raise Unusable("damaged", DAMAGED)
        ids.add(p["id"])
        if p.get("held_back") is not True:
            held = False
        if p.get("kind") not in KINDS or not isinstance(p.get("text"), str) or p.get("own") not in ("a", "b") or \
                not isinstance(p.get("a"), dict) or not isinstance(p.get("b"), dict):
            raise Unusable("damaged", DAMAGED)
    if not held:
        raise Unusable("held-back", HELD_BACK)
    for p in raw:
        a, b = clean_ink(p["a"]), clean_ink(p["b"])
        if a is None or b is None:
            skipped["undrawable"] += 1
        elif a == b:
            skipped["identical"] += 1
        else:
            own, imitation = (a, b) if p["own"] == "a" else (b, a)
            pairs.append({"id": p["id"], "kind": p["kind"], "text": p["text"], "own": own, "imitation": imitation})
    if len(pairs) < MIN_PAIRS:
        raise Unusable("small", small(len(pairs), sum(skipped.values())))
    return {"id": sid, "name": name, "made": made, "made_text": made.date().isoformat(), "generator": generator,
            "pairs": pairs, "skipped": skipped}


def read_set(folder):
    """one folder of the sets' place -> {"folder", "ok", "reason", "key", "set"}"""
    name = os.path.basename(folder)
    try:
        path = os.path.join(folder, "set.json")
        if os.path.getsize(path) > MAX_FILE:
            raise Unusable("damaged", DAMAGED)
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
        s = parse_set(doc)
    except Unusable as e:
        return {"folder": name, "ok": False, "key": e.key, "reason": e.reason, "set": None, "label": _label(folder)}
    except (OSError, ValueError, RecursionError, MemoryError):
        return {"folder": name, "ok": False, "key": "damaged", "reason": DAMAGED, "set": None, "label": name}
    s["path"] = os.path.join(folder, "set.json")
    return {"folder": name, "ok": True, "key": None, "reason": None, "set": s, "label": s["name"]}


def _label(folder):
    """what an unused set is called on the page: the name it gives itself when that can be read, else its folder"""
    try:
        with open(os.path.join(folder, "set.json"), encoding="utf-8") as f:
            return _text(json.load(f).get("name"), 80)
    except (OSError, ValueError, Unusable, AttributeError, RecursionError):
        return os.path.basename(folder)


def scan(root=None):
    """the sets' place -> (the set used or None, [every folder read]): of the usable sets the
    newest by its making date (never mixed, FR-006); the rest, usable or not, are listed. Unused
    sets come first in the list's order of folder names"""
    root = root or sets_dir()
    found = []
    try:
        names = sorted(os.listdir(root))
    except OSError:
        names = []
    for n in names:
        p = os.path.join(root, n)
        if os.path.isdir(p) and not os.path.islink(p):
            found.append(read_set(p))
    usable = [r for r in found if r["ok"]]
    use = max(usable, key=lambda r: (r["set"]["made"], r["folder"]))["set"] if usable else None
    return use, found


def set_exists(s):
    """is the set still where it was read from?"""
    return bool(s) and os.path.isfile(s["path"])


# ---------------------------------------------------------------- the round


def make_round(s, answered, rng=None, size=ROUND):
    """the pairs of one round: [{"pair", "kind", "own_left", "left", "right"}] in the order shown.
    ROUND pairs or all the set has; kinds as even as the set allows; each pair once; within a
    kind the pairs without an answer first (answered: ids of the pairs answered in this set);
    the order random; the own ink on the left in as many pairs as on the right (differing by at
    most one). Nothing else of the pair is drawn: left and right are plain strokes"""
    rng = rng or random.Random()
    by = {}
    for p in s["pairs"]:
        by.setdefault(p["kind"], []).append(p)
    queue = {}
    for kind, ps in by.items():
        fresh = [p for p in ps if p["id"] not in answered]
        old = [p for p in ps if p["id"] in answered]
        rng.shuffle(fresh)
        rng.shuffle(old)
        queue[kind] = fresh + old
    n = min(size, len(s["pairs"]))
    taken = {k: [] for k in queue}
    for _ in range(n):
        open_ = [k for k in queue if queue[k]]
        least = min(len(taken[k]) for k in open_)
        kind = rng.choice([k for k in open_ if len(taken[k]) == least])
        taken[kind].append(queue[kind].pop(0))
    chosen = [p for k in taken for p in taken[k]]
    rng.shuffle(chosen)
    left = [True] * (n // 2) + [False] * (n // 2) + ([rng.random() < 0.5] if n % 2 else [])
    rng.shuffle(left)
    out = []
    for p, own_left in zip(chosen, left):
        a, b = (p["own"], p["imitation"]) if own_left else (p["imitation"], p["own"])
        out.append({"pair": p["id"], "kind": p["kind"], "own_left": own_left, "left": a, "right": b})
    return out


class Round:
    """a round on screen: its items, the answers made in it (each with whether it was the first
    to its pair, FR-012). The ink's side is in the items, never drawn"""

    def __init__(self, s, items, path=None):
        self.set, self.items, self.path = s, items, path or answers_path()
        self.made = []                          # [(record, first)]
        self.stopped = False

    @property
    def n(self):
        return len(self.items)

    @property
    def at(self):
        """the pair on screen, 1-based (n + 1 when all are answered)"""
        return len(self.made) + 1

    def current(self):
        return self.items[len(self.made)] if len(self.made) < len(self.items) else None

    @property
    def done(self):
        return self.stopped or self.current() is None

    def answer(self, choice, day=None):
        """left, right or cant for the pair on screen: appended to the file at once"""
        it = self.current()
        if it is None or choice not in ("left", "right", "cant"):
            return None
        first = it["pair"] not in answered_ids(read_answers(self.path)[1], self.set["id"])
        rec = {"set": self.set["id"], "pair": it["pair"], "kind": it["kind"],
               "own": "left" if it["own_left"] else "right", "choice": choice, "day": day or today()}
        append_answer(self.path, rec, self.set)
        self.made.append((rec, first))
        return rec

    def undo(self):
        """takes the last answer of this round back (no earlier one); the pair is shown again"""
        if not self.made:
            return False
        rec, _ = self.made[-1]
        remove_answer(self.path, rec)
        self.made.pop()
        self.stopped = False
        return True

    def counts(self):
        """the round's first answers: {kind: counts} and the sum"""
        return tally([(r, first) for r, first in self.made])


def today():
    return datetime.date.today().isoformat()


# ---------------------------------------------------------------- fitting an ink into a card


def split_lines(strokes, n):
    """strokes (in writing order) cut into n lines at the widest gaps nearest an even share of the width"""
    if n <= 1 or len(strokes) < 2:
        return [strokes]
    lo = [min(p[0] for p in st) for st in strokes]
    hi = [max(p[0] for p in st) for st in strokes]
    x0, width = min(lo), max(hi) - min(lo)
    reach, gaps, run = [], [], hi[0]
    for i in range(len(strokes) - 1):
        run = max(run, hi[i])
        reach.append(run - x0)
        gaps.append(lo[i + 1] - run)
    ok = [i for i, g in enumerate(gaps) if g > 0]
    if len(ok) < n - 1:
        return [strokes]
    med = sorted(gaps[i] for i in ok)[len(ok) // 2]
    cand = [i for i in ok if gaps[i] >= med]
    cuts = []
    for j in range(1, n):
        free = [i for i in cand if i not in cuts]
        if not free:
            return [strokes]
        cuts.append(min(free, key=lambda i: abs(reach[i] - j * width / n)))
    cuts.sort()
    out, prev = [], 0
    for c in cuts + [len(strokes) - 1]:
        out.append(strokes[prev:c + 1])
        prev = c + 1
    return [ln for ln in out if ln]


def layout_ink(strokes, kind, w, h):
    """an ink fitted into a w by h card as the screen draws it: [[(x, y)]] strokes in card
    coordinates, centred, aspect kept. A sentence wraps in up to three lines, the one that makes it
    largest (same line height, same gap). Both inks of a pair take this same path (FR-004)"""
    ys = [p[1] for st in strokes for p in st]
    lh = max(max(ys) - min(ys), 1e-6)
    gap = 0.35 * lh
    best = None
    for n in ((1, 2, 3) if kind == "sentence" else (1,)):
        lines = split_lines(strokes, n)
        ext = [(min(p[0] for st in ln for p in st), max(p[0] for st in ln for p in st)) for ln in lines]
        k = len(lines)
        sc = min(w / max(max(b - a for a, b in ext), 1e-6), h / (k * lh + (k - 1) * gap))
        if best is None or sc > best[0] * 1.0001:
            best = (sc, lines, ext)
    sc, lines, ext = best
    k = len(lines)
    top = (h - (k * lh + (k - 1) * gap) * sc) / 2
    ymin = min(ys)
    out = []
    for i, (ln, (a, b)) in enumerate(zip(lines, ext)):
        dx = (w - (b - a) * sc) / 2 - a * sc
        dy = top + i * (lh + gap) * sc - ymin * sc
        out += [[(x * sc + dx, y * sc + dy) for x, y in st] for st in ln]
    return out


# ---------------------------------------------------------------- answers


def _line(rec):
    return json.dumps(rec, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def read_answers(path=None):
    """-> ({set id: {"name", "generator"}}, [answers in the order made]); a line that isn't one is passed over"""
    meta, out = {}, []
    try:
        with open(path or answers_path(), encoding="utf-8") as f:
            for ln in f:
                try:
                    r = json.loads(ln)
                except ValueError:
                    continue
                if not isinstance(r, dict) or not isinstance(r.get("set"), str):
                    continue
                if r.get("t") == "set":
                    meta[r["set"]] = {"name": str(r.get("name", ""))[:80], "generator": str(r.get("generator", ""))[:40]}
                elif (isinstance(r.get("pair"), str) and r.get("kind") in KINDS and r.get("own") in ("left", "right")
                      and r.get("choice") in ("left", "right", "cant") and isinstance(r.get("day"), str)):
                    out.append(r)
    except OSError:
        pass
    return meta, out


def append_answer(path, rec, s):
    """one answer on disk before this returns (written, flushed, fsynced: a power cut loses
    at most the pair on screen); the set's name and generator go in once, for a set removed later"""
    private_dir(os.path.dirname(path))
    meta, _ = read_answers(path)
    data = ""
    if rec["set"] not in meta:
        data += _line({"t": "set", "set": s["id"], "name": s["name"], "generator": s["generator"],
                       "v": ANSWERS_VERSION}) + "\n"
    data += _line(rec) + "\n"
    new = not os.path.exists(path)
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.fchmod(fd, 0o600)
        os.write(fd, data.encode("utf-8"))
        os.fsync(fd)
    finally:
        os.close(fd)
    if new:
        sync_dir(os.path.dirname(path))


def _rewrite(path, keep):
    """the file again with the lines keep(line index, parsed or None) says, atomically"""
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return 0
    out, gone = [], 0
    for i, ln in enumerate(lines):
        try:
            r = json.loads(ln)
        except ValueError:
            r = None
        if keep(i, r):
            out.append(ln)
        else:
            gone += 1
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("".join(ln + "\n" for ln in out))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    sync_dir(os.path.dirname(path))
    return gone


def remove_answer(path, rec):
    """the last line equal to rec out of the file (Undo: the answer just made)"""
    want = _line(rec)
    try:
        with open(path, encoding="utf-8") as f:
            idx = [i for i, ln in enumerate(f.read().splitlines()) if ln == want]
    except OSError:
        return False
    if not idx:
        return False
    last = idx[-1]
    return bool(_rewrite(path, lambda i, r: i != last))


def erase_set_answers(path, set_id):
    """the answers of one set (and its name line) -> how many lines went"""
    if not os.path.exists(path):
        return 0
    return _rewrite(path, lambda i, r: not (r and r.get("set") == set_id))


def erase_answers(path=None):
    """every answer (Erase all, spec 002 Scenario 6) -> how many answers went"""
    path = path or answers_path()
    n = len(read_answers(path)[1])
    try:
        os.unlink(path)
    except OSError:
        pass
    return n


def answered_ids(answers, set_id):
    return {r["pair"] for r in answers if r["set"] == set_id}


# ---------------------------------------------------------------- counts


def blank():
    return {"shown": 0, "own": 0, "imitation": 0, "cant": 0, "repeats": 0}


def classify(answers):
    """[(answer, first)]: the first answer to a pair in a set counts, later ones are repeats (FR-012)"""
    seen, out = set(), []
    for r in answers:
        key = (r["set"], r["pair"])
        out.append((r, key not in seen))
        seen.add(key)
    return out


def tally(entries):
    """[(answer, first)] -> {kind: counts}: own picked, imitation picked, can't tell and shown (their sum)
    from the first answers, the later ones counted apart as repeats"""
    out = {k: blank() for k in KINDS}
    for r, first in entries:
        c = out[r["kind"]]
        if not first:
            c["repeats"] += 1
            continue
        c["shown"] += 1
        if r["choice"] == "cant":
            c["cant"] += 1
        elif r["choice"] == r["own"]:
            c["own"] += 1
        else:
            c["imitation"] += 1
    return out


def total(counts):
    t = blank()
    for c in counts.values():
        for k in t:
            t[k] += c[k]
    return t


def totals(answers, set_id):
    """all rounds with a set: {kind: counts}"""
    return tally([(r, f) for r, f in classify(answers) if r["set"] == set_id])


def rate(c):
    """own / (own + imitation) as a whole percent, None when none was decided"""
    d = c["own"] + c["imitation"]
    return None if not d else round(100 * c["own"] / d)


# ---------------------------------------------------------------- the counts file


def under(n):
    return n if n >= UNDER else tr("under %d") % UNDER


def count_file(answers, meta, sets=()):
    """the document of "Export the counts": per set (its identifier, name, generator version) and
    per kind, the pairs shown, own picked, imitation picked, can't tell, and the repeats apart; a
    count under 5 is "under 5". Numbers only: no text, no ink, no pair identifier, no day. sets:
    the sets installed (their name wins over the one kept with the answers)"""
    names = {k: dict(v) for k, v in meta.items()}
    for s in sets:
        names[s["id"]] = {"name": s["name"], "generator": s["generator"]}
    ids = []
    for r in answers:
        if r["set"] not in ids:
            ids.append(r["set"])
    doc = {"format": COUNTS_FORMAT, "version": COUNTS_VERSION, "sets": []}
    for sid in ids:
        c = totals(answers, sid)
        nm = names.get(sid, {"name": "", "generator": ""})
        doc["sets"].append({"id": sid, "name": nm["name"], "generator": nm["generator"],
                            "kinds": {k: {f: under(v) for f, v in c[k].items()} for k in KINDS}})
    return doc


def write_counts(path, doc):
    """the counts saved as a file (the way an export is, in Documents); never sent anywhere"""
    private_dir(os.path.dirname(path))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=1, ensure_ascii=False)
        f.write("\n")
