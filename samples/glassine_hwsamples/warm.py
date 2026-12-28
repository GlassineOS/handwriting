# SPDX-License-Identifier: GPL-2.0-or-later
"""A warm handwriting app (spec 011): what home says and offers, and when. Toolkit-free.

Everything here works from measures, never from what the person wrote: the greeting from the
clock and the days away, the invitation from a fixed set and from which characters are read
worst (a list of single characters, FR-011), a progress note from a kept adaptation or from the
font (FR-021), an attention note only from a measured need (FR-023). The functions take no
sample text, no reading and no strokes at all, so nothing they say can be shaped by them
(SC-006); the tests call them with different texts to show it.

The app keeps one small file of its own (WarmState): when it was last opened, the wordings
last shown, the notes waiting and the line of what changed, the needs the person turned down.
No sample, no text, no count of samples."""

import json
import math
import os
import random
import time

from . import flow
from .i18n import tr, N_, P_, C_

# ---------------------------------------------------------------- thresholds (spec 011 FR-025)
# Set on the host from recorded writing and never shown to the person. Provisional values until
# the study of SC-004 gives better ones.
GAIN_MIN_IN = 25            # a kept adaptation is announced when it slips at least 1 in this many less
WEAK_MIN_N = 4              # samples of a character before it can be called shy
WEAK_MIN_RATE = 0.3         # and it is read wrong at least this often ...
WEAK_FACTOR = 2.0           # ... and at least this many times the middle character's rate
WEAK_CHARS = 3              # a need names at most this many characters (FR-023)
REASK_DAYS = 3              # a need turned down or unanswered is not raised again for this long
REASK_DAYS_TWICE = 14       # turned down twice
AUTO_NEW_MIN = 10           # new real samples before the app asks for an adaptation by itself (FR-028)
AUTO_IDLE_S = 300           # the pen untouched this long
AUTO_EVERY_DAYS = 1         # and not more often than this
LOG_KEEP = 24               # lines of "since last time"

DAY = 86400


def state_path(writer=None):
    """next to flow's state: the owner's file (a guest has none, FR: nothing of the owner's
    progress is shown to a guest)"""
    return os.path.join(os.path.dirname(flow.state_path()), "warm.json")


# ---------------------------------------------------------------- words (English; the app's voice)

ONES = ("zero", "one", N_("two"), N_("three"), N_("four"), N_("five"), N_("six"), N_("seven"), N_("eight"),
        N_("nine"), N_("ten"), N_("eleven"), N_("twelve"), N_("thirteen"), N_("fourteen"), N_("fifteen"),
        N_("sixteen"), N_("seventeen"), N_("eighteen"), N_("nineteen"))
TENS = ("", "", N_("twenty"), "thirty", "forty", "fifty")
# the other words a gain can have (GAIN_MIN_IN): number_word() joins them, a translation has each whole
GAIN_WORDS = (N_("twenty-one"), N_("twenty-two"), N_("twenty-three"), N_("twenty-four"), N_("twenty-five"))


def shown(text):
    """a note's or a log line's stored words (English, as written to warm.json) in the interface's language;
    a text this version doesn't know is shown as it is"""
    head, tail = NOTE_RECOGNIZER.split("{gain}")
    if text.startswith(head) and text.endswith(tail):
        gain = text[len(head):len(text) - len(tail)]
        one = "about one letter in %s"
        word = gain[len(one) - 2:]
        if gain == "nearly everything":
            gain = tr(gain)
        elif gain.startswith(one[:-2]):
            gain = tr(one) % (tr(word) if word in ONES + TENS + GAIN_WORDS else word)
        else:
            return text
        return tr(NOTE_RECOGNIZER).format(gain=gain)
    return tr(text)


def number_word(n):
    """0 to 59 in words: home shows no digit (SC-002)"""
    if n < 20:
        return ONES[n]
    t, o = divmod(n, 10)
    return TENS[t] + ("-" + ONES[o] if o else "")


# a greeting: (part of the day, how long away) -> wordings. Plain, unhurried, no name, no question
# that the app would record (FR-002)
PARTS = ("morning", "day", "evening", "night")
AWAY = ("again", "back", "longer")          # today before, a few days, a long while
GREET = {
    ("morning", "again"): (N_("Good morning. Write whenever you like."),
                           N_("Good morning. There is no hurry.")),
    ("day", "again"): (N_("Hello again. Write whenever you like."),
                       N_("Welcome back. Write now or later.")),
    ("evening", "again"): (N_("Good evening. Write something if you like."),
                           N_("Good evening. Write something.")),
    ("night", "again"): (N_("Hello. Write whatever you like."),
                         N_("Hello. Write at your own pace.")),
    ("morning", "back"): (N_("Good morning, and welcome back."),
                          N_("Good morning. Everything is where you left it.")),
    ("day", "back"): (N_("Welcome back."),
                      N_("Hello, and welcome back.")),
    ("evening", "back"): (N_("Good evening, and welcome back."),
                          N_("Welcome back. Nothing is due.")),
    ("night", "back"): (N_("Welcome back. Write something tonight."),
                        N_("Hello again. Write something.")),
    ("morning", "longer"): (N_("Good morning, and welcome back. It has been a while."),
                            N_("Good morning. Everything is still here.")),
    ("day", "longer"): (N_("Welcome back. It has been a while."),
                        N_("Hello. Everything is where you left it.")),
    ("evening", "longer"): (N_("Good evening, and welcome back. It has been a while."),
                            N_("Welcome back. Nothing is waiting on you.")),
    ("night", "longer"): (N_("Welcome back. It has been a while."),
                          N_("Hello again.")),
}
FIRST = (N_("Welcome. Write a little, whenever you like."),
         N_("Welcome. Pick up the pen when you like."))
GUEST = (N_("Welcome. Write whatever you like."),
         N_("Hello. Write whenever you are ready."))

# the open invitations: id, door, text, reason. The doors do not rotate; the invitation does
OPEN = (
    ("neat", "write", N_("Neaten a few lines?"), N_("Write anything and see it neatened, still in your hand.")),
    ("write", "prompt", N_("Want to write a few lines?"), N_("A line of verse, a tongue twister or a blank page.")),
    ("see", "hand", N_("See some words in your hand?"), N_("Write anything and see it in your hand. You can fix what it got wrong.")),
    ("nicer", "nicer", N_("Which of your letters looks better?"), N_("Two of yours side by side. Tap the one you like.")),
)
FIRST_OPEN = ("neat", "write")              # before there is anything of theirs (edge case: first visit)
NEED = N_("You haven’t written {chars} much. Want to write {them} now?")
NEED_REASON = N_("A few slow ones are enough. The tablet reads you better after.")
NEED_ID = "need"

# the Write page's strength steps (FR-006): id, name, the neatening strength (None: not neatened / drawn in the hand)
WRITE_STEPS = ("original", "light", "medium", "strong", "neatest")
WRITE_STEP_NAMES = {"original": N_("Original"), "light": N_("Light"), "medium": N_("Medium"), "strong": N_("Strong"),
                    "neatest": N_("Neatest")}
REDRAW_NAME = N_("Redraw in my hand")               # the switch beside the steps
GEN_NAME = N_("Generator")                          # the second switch: the text written by the handwriting generator
GEN_LOCKED = N_("The generator opens when it is installed and you have written enough prompts.")
GEN_WAIT = N_("Starting the generator…")                   # the result area while the generator's needs are asked
GEN_FAILED = N_("The generator couldn’t be checked. Tap Generator to try again.")
HAND_WAIT = N_("Loading your letters…")                     # the result area while the person's font loads
WRITE_STRENGTH = {"light": 0.25, "medium": 0.5, "strong": 0.75, "neatest": 1.0}

# the doors, in order (FR-004): id, name, the short human phrase behind it, what it will hold
DOORS = (
    ("write", N_("Write"), N_("Neat, or in your own hand"), N_("Write anything and see it neatened.")),
    ("letters", N_("My letters"), N_("Your alphabet, letter by letter"), N_("Your letters, once you have written them.")),
)
DOOR_NEEDS = {"letters": "letters"}      # what a door needs from the device, else it says what it will do

QUIET = N_("What you write stays on this tablet. Nothing leaves it unless you contribute.")
LEARN_ONCE = (N_("What you write helps this tablet read you and write like you. You can delete it in the workshop."))
NOLEARN_ONCE = N_("Nothing you write is saved right now. You can still write and neaten.")

# My letters (spec 011 FR-009, FR-031, FR-034, FR-035): the writing pages and the overview
LETTERS_NOLEARN = N_("Nothing you write is saved right now, so your letters are not kept. They stay on this page only while you write.")
LETTERS_SUB = N_("Three times each, as you always write")
LETTERS_ALL_SUB = N_("Faint letters still need writing")
LETTERS_ALL_SUB_FULL = N_("Your whole alphabet")
LETTERS_ALL_HINT = N_("Tap a letter to write it, or to write it again.")
LETTERS_ALL_HINT_FULL = N_("Tap a letter to write it again.")
LETTERS_OPENED = N_("You have written the whole alphabet. “Redraw in my hand” and the prompts are now open.")
LETTERS_LOADING = N_("Loading your letters…")

# notes
NOTE_RECOGNIZER = N_("It now misreads {gain} less often.")
NOTE_LETTERS_NEW = N_("Your font now has your new letters.")
NOTE_LETTERS_CHANGED = N_("Your font now uses the versions you picked.")
NOTE_LETTERS_BOTH = N_("Your font now has your new letters and the versions you picked.")


LEARN_OFF = N_("Nothing is learned (learning is off).")


def learn_line(plan, has_ink=True, guest=False):
    """the line under the strip (FR-020): what will be learned from the page, in plain words. plan: play.plan()"""
    if plan.get("off"):
        return tr(LEARN_OFF)
    n, s = plan.get("learn", 0), plan.get("skip", 0)
    if not has_ink:
        return tr("Nothing written yet.")
    if n:
        out = [(P_(n, "Keeps %d word.", "Keeps %d words.") if guest else P_(n, "Learns %d word.", "Learns %d words.")) % n]
    else:
        out = [tr("Nothing to keep yet.") if guest else tr("Nothing to learn yet.")]
    if s:
        out.append(P_(s, "%d unsure word is skipped.", "%d unsure words are skipped.") % s)
    return " ".join(out)


def gain_phrase(before, after):
    """the gain of a kept adaptation in words ("one letter in ten"), rounded down; None when it is
    too small to mean anything (FR-021). before, after: the share of letters misread, on the
    held-back real samples (0 to 1)"""
    try:
        d = float(before) - float(after)
    except (TypeError, ValueError):
        return None
    if not (d > 0) or not (0 <= float(after) <= float(before) <= 1):
        return None
    k = int(math.ceil(1.0 / d - 1e-9))          # one in k is no more than the gain (rounded down)
    if k > GAIN_MIN_IN:
        return None
    if k <= 1:
        return N_("nearly everything")
    return N_("about one letter in %s") % number_word(k)


# ---------------------------------------------------------------- the file

class Note:
    """a note: kind (recognizer, letters, need), its words, the characters it shows (drawn from
    the font for letters), its time"""

    def __init__(self, kind, text, chars=(), time_=None, extra=None):
        self.kind, self.text, self.chars = kind, text, tuple(chars)
        self.time = time.time() if time_ is None else time_
        self.extra = extra or {}

    def as_json(self):
        return {"kind": self.kind, "text": self.text, "chars": list(self.chars), "time": self.time, "extra": self.extra}

    @classmethod
    def of(cls, d):
        return cls(d["kind"], d["text"], d.get("chars", ()), d.get("time", 0), d.get("extra") or {})


class WarmState:
    """the home's own memory: nothing of the person's writing"""

    def __init__(self, path=None):
        self.path = path
        self.last_open = None           # when home was last shown
        self.last_greeting = None
        self.last_invite = None
        self.seen_adapt = None          # the time of the last kept adaptation looked at (None: not yet seeded)
        self.font_sigs = None           # {char: signature} of the font as last looked at (None: not yet seeded)
        self.notes = []                 # waiting, oldest first
        self.log = []                   # [Note as json] shown once, newest first: "since last time"
        self.needs = {}                 # {char: {"until", "declines", "raised"}}
        self.needs_on = True            # needs-based invitations (FR-023)
        self.auto_adapt = True          # FR-028
        self.last_auto = 0.0
        self.told = []                  # "learn", "nolearn": said once
        self.write_step = "medium"      # the Write page's last strength step (FR-006)
        self.write_redraw = False       # and whether the writing is drawn in the person's hand (FR-008)
        self.write_gen = False          # or written by the generator (never both)
        if path:
            self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(d, dict):
            return
        try:
            self.last_open = d.get("last_open")
            self.last_greeting = d.get("last_greeting")
            self.last_invite = d.get("last_invite")
            self.seen_adapt = d.get("seen_adapt")
            fs = d.get("font_sigs")
            self.font_sigs = {str(k): str(v) for k, v in fs.items()} if isinstance(fs, dict) else None
            self.notes = [Note.of(x) for x in d.get("notes", [])]
            self.log = [x for x in d.get("log", []) if isinstance(x, dict)][:LOG_KEEP]
            self.needs = {str(k): dict(v) for k, v in d.get("needs", {}).items()}
            self.needs_on = bool(d.get("needs_on", True))
            self.auto_adapt = bool(d.get("auto_adapt", True))
            self.last_auto = float(d.get("last_auto", 0))
            self.told = [str(x) for x in d.get("told", [])]
            ws = d.get("write_step")
            self.write_step = ws if ws in WRITE_STEPS else "medium"
            self.write_redraw = bool(d.get("write_redraw", ws == "hand"))     # (the old sixth step is the switch)
            self.write_gen = bool(d.get("write_gen", False)) and not self.write_redraw
        except (TypeError, ValueError, KeyError, AttributeError):
            path, self.path = self.path, None
            self.__init__(None)
            self.path = path

    def save(self):
        if not self.path:
            return
        d = {"last_open": self.last_open, "last_greeting": self.last_greeting, "last_invite": self.last_invite,
             "seen_adapt": self.seen_adapt, "font_sigs": self.font_sigs, "notes": [n.as_json() for n in self.notes],
             "log": self.log[:LOG_KEEP], "needs": self.needs, "needs_on": self.needs_on,
             "auto_adapt": self.auto_adapt, "last_auto": self.last_auto, "told": self.told,
             "write_step": self.write_step, "write_redraw": self.write_redraw, "write_gen": self.write_gen}
        os.makedirs(os.path.dirname(self.path), mode=0o700, exist_ok=True)
        tmp = self.path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, self.path)

    # ------------------------------------------------------------ notes (FR-021, FR-026)

    def add_note(self, note):
        self.notes.append(note)

    def take_note(self):
        """the note home shows now: the most recent; shown once, then a line of the log (FR-026).
        The others wait, one at a time"""
        if not self.notes:
            return None
        n = max(self.notes, key=lambda x: x.time)
        self.notes.remove(n)
        self.log.insert(0, n.as_json())
        del self.log[LOG_KEEP:]
        return n

    def waiting(self):
        return max(self.notes, key=lambda x: x.time) if self.notes else None

    # ------------------------------------------------------------ needs (FR-023)

    def cooling(self, c, now):
        e = self.needs.get(c)
        return bool(e and e.get("until", 0) > now)

    def raise_need(self, chars, now):
        """the need was offered: unanswered, it rests REASK_DAYS (a declined one more, below)"""
        for c in chars:
            e = self.needs.setdefault(c, {"until": 0, "declines": 0})
            e["raised"] = now
            e["until"] = max(e.get("until", 0), now + REASK_DAYS * DAY)

    def decline_need(self, chars, now):
        for c in chars:
            e = self.needs.setdefault(c, {"until": 0, "declines": 0})
            e["declines"] = e.get("declines", 0) + 1
            e["until"] = now + (REASK_DAYS_TWICE if e["declines"] >= 2 else REASK_DAYS) * DAY

    def answer_need(self, chars):
        """the person went into the play: the need starts over"""
        for c in chars:
            self.needs.pop(c, None)


# ---------------------------------------------------------------- measured events (FR-021)

def adapt_event(state, adapts):
    """a progress note's measure (a): the adaptation in use, kept because it read the held-back real
    samples better. adapts: client.Cli.adaptations() ({'current': {time, before, after, ...}}).
    The first look only notes what is there (seeds), so an old adaptation is never news. -> a Note
    or None; moves state.seen_adapt"""
    cur = (adapts or {}).get("current")
    t = cur.get("time") if cur else None
    if state.seen_adapt is None:
        state.seen_adapt = t if t is not None else 0
        return None
    if t is None or t <= state.seen_adapt:
        if t is not None:
            state.seen_adapt = max(state.seen_adapt, t)
        return None
    state.seen_adapt = t
    gain = gain_phrase(cur.get("before"), cur.get("after"))
    if gain is None:
        return None
    return Note("recognizer", NOTE_RECOGNIZER.format(gain=gain), time_=float(t))


def font_event(state, sigs, now=None):
    """a progress note's measure (b): characters that entered the font in the person's own hand, or whose
    chosen version changed. sigs: {char: signature} of the characters the font draws from their own
    letters. The first look only seeds. -> a Note or None; moves state.font_sigs"""
    if sigs is None:
        return None
    if state.font_sigs is None:
        state.font_sigs = dict(sigs)
        return None
    before = state.font_sigs
    entered = sorted((c for c in sigs if c not in before), key=ord)
    changed = sorted((c for c in sigs if c in before and sigs[c] != before[c]), key=ord)
    state.font_sigs = dict(sigs)
    if not entered and not changed:
        return None
    text = NOTE_LETTERS_BOTH if entered and changed else NOTE_LETTERS_NEW if entered else NOTE_LETTERS_CHANGED
    shown = (entered + [c for c in changed if c not in entered])[:8]
    return Note("letters", text, shown, time_=time.time() if now is None else now)


def weak_chars(stats):
    """the characters the recognizer reads clearly worse than the rest of the person's writing:
    stats {char: (samples, wrong)} -> at most WEAK_CHARS, worst first. Too few characters to compare, none"""
    rows = {c: (n, w) for c, (n, w) in stats.items() if n >= WEAK_MIN_N and c.strip()}
    if len(rows) < 6:
        return []
    rates = sorted(w / n for n, w in rows.values())
    mid = rates[len(rates) // 2]
    out = [(w / n, c) for c, (n, w) in rows.items() if w / n >= WEAK_MIN_RATE and w / n >= WEAK_FACTOR * mid]
    out.sort(key=lambda x: (-x[0], x[1]))
    return [c for _, c in out[:WEAK_CHARS]]


# ---------------------------------------------------------------- greeting and invitation

def part_of(now):
    h = time.localtime(now).tm_hour
    return "morning" if 5 <= h < 12 else "day" if 12 <= h < 18 else "evening" if 18 <= h < 23 else "night"


def away_of(last, now):
    if last is None:
        return None
    d = now - last
    return "again" if d < 3 * DAY else "back" if d < 21 * DAY else "longer"


def greeting(last_open, now, last_id=None, guest=False, rng=None):
    """-> (id, text): varies with the time of day and the time away, differs from the last one shown
    where there is anything to vary (FR-002)"""
    rng = rng or random
    if guest:
        pool = [("guest%d" % i, t) for i, t in enumerate(GUEST)]
    elif last_open is None:
        pool = [("first%d" % i, t) for i, t in enumerate(FIRST)]
    else:
        key = (part_of(now), away_of(last_open, now))
        pool = [("%s-%s-%d" % (key + (i,)), t) for i, t in enumerate(GREET[key])]
    fresh = [p for p in pool if p[0] != last_id]
    key, text = rng.choice(fresh or pool)
    return key, tr(text)


def chars_phrase(chars):
    """q, y and z -> "q, y and z" """
    cs = list(chars)
    if len(cs) == 1:
        return cs[0]
    return tr("%s and %s") % (", ".join(cs[:-1]), cs[-1])


def invitation(state, now, weak=(), font_ready=True, first=False, guest=False, last_id=None, rng=None):
    """the one invitation of home (FR-003) -> dict(id, door, text, reason, chars) or None (a guest has
    the greeting and Write something only). From a need when there is one (FR-023, and the person
    has not turned them off), else an open one that differs from the last."""
    rng = rng or random
    if guest:
        return None
    if state.needs_on and not first:
        chars = [c for c in weak if not state.cooling(c, now)][:WEAK_CHARS]
        if chars:
            one = len(chars) == 1
            said = tr(NEED).format(chars=chars_phrase(chars), them=C_("one letter", "it") if one else C_("letters", "them"))
            return {"id": NEED_ID, "door": "need", "chars": tuple(chars), "reason": tr(NEED_REASON), "text": said}
    pool = [o for o in OPEN if (not first or o[0] in FIRST_OPEN) and (font_ready or o[0] not in ("see", "nicer"))]
    fresh = [o for o in pool if o[0] != last_id] or pool
    i, door, text, reason = rng.choice(fresh)
    return {"id": i, "door": door, "text": tr(text), "reason": tr(reason), "chars": ()}


def door_hint(door_id, have):
    """a door's phrase: what is behind it, or what it will hold when it opens"""
    for i, name, phrase, empty in DOORS:
        if i == door_id:
            return tr(phrase if have.get(door_id, True) else empty)
    return ""


# ---------------------------------------------------------------- the prompts of Write something (FR-010, FR-011)

PROMPT_KINDS = ("copy", "twister", "word", "list", "slow", "open")
# what each kind asks, in words (the text of a copy or twister is the line itself)
ASK = {"copy": N_("Copy this out."),
       "twister": N_("Write out this tongue twister."),
       "word": N_("Write what you think it means."),
       "list": N_("Write a short list."),
       "slow": N_("Write these slowly."),
       "open": N_("A blank sheet. Write or draw anything.")}
OPEN_PROMPT = ("open", "")


def load_prompts(lang, root=None):
    """[(kind, text)] of LANG/prompts/warm.txt (KIND<TAB>TEXT); the line itself for copy and
    twister, the invitation for the others"""
    from . import prompts as P
    out = []
    for line in P.read_lines(os.path.join(root or P.models_dir(), lang, "prompts", "warm.txt")):
        if line.startswith("#") or "\t" not in line:
            continue
        kind, text = line.split("\t", 1)
        if kind in PROMPT_KINDS:
            out.append((kind, text.strip()))
    return out


def choose_prompt(prompts, weak=(), used=(), rng=None):
    """one prompt: not one of the last shown, leaning to texts with the characters read worst (which
    characters are weak, never what was written, FR-011)"""
    rng = rng or random
    pool = [p for p in prompts if p[1] not in set(used)] or list(prompts)
    if not pool:
        return OPEN_PROMPT
    weak = set(weak)
    if weak:
        scored = [(sum(1 for c in p[1] if c in weak), p) for p in pool]
        top = max(s for s, _ in scored)
        if top:
            pool = [p for s, p in scored if s == top]
    return rng.choice(pool)


# ---------------------------------------------------------------- adapting by itself (FR-028)

def auto_adapt_due(state, plan, charging, idle_s, now, learning=True, guest=False):
    """ask for an adaptation by itself: switched on, enough new real samples, the device charging and
    idle, and not lately. plan: client.Cli.plan()"""
    if guest or not learning or not state.auto_adapt or not plan or not charging:
        return False
    if idle_s < AUTO_IDLE_S or now - state.last_auto < AUTO_EVERY_DAYS * DAY:
        return False
    return (plan.get("train", 0) >= plan.get("min_train", 0) and plan.get("held", 0) >= plan.get("min_held", 0)
            and plan.get("new", 0) >= AUTO_NEW_MIN)


# ---------------------------------------------------------------- unsure words (FR-020)

def unsure_words(text, why):
    """the words of a neatened line the recognizer is unsure of: text the reading, why the per-character
    list of the neaten reply (space-separated tokens, one per character); -> [(word index, word)]"""
    toks = why.split(" ") if why else []
    out, i, n = [], 0, 0
    for wd in text.split(" "):
        if wd:
            seg = toks[i:i + len(wd)] if len(toks) >= i + len(wd) else []
            if "low-confidence" in seg:
                out.append((n, wd))
            n += 1
        i += len(wd) + 1
    return out
