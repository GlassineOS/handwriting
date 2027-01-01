# SPDX-License-Identifier: GPL-2.0-or-later
"""The Generator option of the Write page (spec 007): the recognized text written by the handwriting generator
into the result area while it is decoded. The generator is `glassine-handwriting generate --own --serve`, one
process that keeps the person's style for the whole visit; its ink comes back as JSON lines (docs/generator.md,
"Streaming"), read here on a thread of their own and painted a few points at a time, at the pace of a pen when the
generator is faster than that.

What is drawn here is display only: it is never a sample, never sent to recognition, never kept as ink (spec 010
FR-010); the model is the one the generator package ships, its output is not touched afterwards. Model after
Kotani, Tellex and Tompkin, "Generating Handwriting via Decoupled Style Descriptors", ECCV 2020 (own
implementation in the recognizer's engine).
"""

import collections
import json
import os
import subprocess
import threading
import time

import cairo

STEP_S = 0.005                  # the points are 5 ms apart (docs/generator.md)
LIFT_S = 0.11                   # and a lifted pen takes this long to come down again
WORD_EST = 0.9                  # a word's width before it is written: x-heights per character
TICK_MS = 40                    # the result area is painted at most this often
SEED = 7                        # one seed: the same text is written the same way


def fast_cores(root="/sys/devices/system/cpu"):
    """the numbers of the CPUs with the highest capacity (the fast cluster); [] when all are alike or unknown"""
    caps = {}
    try:
        for name in os.listdir(root):
            if name.startswith("cpu") and name[3:].isdigit():
                try:
                    with open("%s/%s/cpu_capacity" % (root, name)) as f:
                        caps[int(name[3:])] = int(f.read())
                except (OSError, ValueError):
                    pass
    except OSError:
        return []
    if not caps or len(set(caps.values())) < 2:
        return []
    top = max(caps.values())
    return sorted(c for c, v in caps.items() if v == top)


def threads(cores=None):
    """decoder threads: the fast cores less one (the pen and the display keep it), 1 to 3; GLASSINE_HWSAMPLES_GEN_THREADS wins"""
    e = os.environ.get("GLASSINE_HWSAMPLES_GEN_THREADS")
    if e and e.isdigit() and 1 <= int(e) <= 16:
        return int(e)
    cores = fast_cores() if cores is None else cores
    return max(1, min(3, len(cores) - 1)) if cores else max(1, min(3, (os.cpu_count() or 2) - 1))


def esc(s):
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


class Process:
    """the generator child: requests on its input, events (dicts) from a thread that reads its output. Only the events
    of the request asked last are kept: a new request, or cancel(), makes what came before stale at once"""

    def __init__(self, argv, env=None, cores=None):
        self.argv, self.env, self.cores = argv, env, cores
        self.p = None
        self.lock = threading.Lock()
        self.events = collections.deque()
        self.cur = None                 # the id of the request whose events count
        self.n = 0
        self.info = None                # the "ready" event: xh, gap, chars
        self.dead = False

    def _pre(self):
        # the generator never takes the pen's or the display's time: lowest priority, on the fast cores
        try:
            os.nice(10)
            if self.cores:
                os.sched_setaffinity(0, set(self.cores))
        except (OSError, AttributeError):
            pass

    def start(self):
        if self.p and self.p.poll() is None:
            return True
        try:
            self.p = subprocess.Popen(self.argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                      text=True, bufsize=1, env=self.env, preexec_fn=self._pre)
        except OSError:
            self.p, self.dead = None, True
            return False
        self.dead = False
        self.info = None
        threading.Thread(target=self._read, args=(self.p,), daemon=True).start()
        return True

    def _read(self, p):
        for line in p.stdout:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            with self.lock:
                if e.get("t") == "ready":
                    self.info = e
                elif e.get("id") == self.cur:
                    self.events.append(e)
        with self.lock:
            if self.p is p:
                self.dead = True
                if self.cur is not None:
                    self.events.append({"t": "error", "id": self.cur, "why": "gone"})

    def write(self, text):
        """starts writing text; whatever was running stops, and nothing of it is handed out any more -> the request's id"""
        if not self.start():
            return None
        with self.lock:
            self.n += 1
            self.cur = "g%d" % self.n
            self.events.clear()
            rid = self.cur
        try:
            self.p.stdin.write("write\t%s\t%s\n" % (rid, esc(text)))
            self.p.stdin.flush()
        except (OSError, ValueError):
            with self.lock:
                self.cur = None
            return None
        return rid

    def cancel(self):
        with self.lock:
            had = self.cur
            self.cur = None
            self.events.clear()
        if had and self.p and self.p.poll() is None:
            try:
                self.p.stdin.write("cancel\n")
                self.p.stdin.flush()
            except (OSError, ValueError):
                pass

    def drain(self):
        with self.lock:
            out = list(self.events)
            self.events.clear()
        return out

    def close(self):
        p, self.p = self.p, None
        with self.lock:
            self.cur = None
            self.events.clear()
        if p:
            for f in (p.stdin,):
                try:
                    f.close()
                except OSError:
                    pass
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            try:
                p.stdout.close()
            except OSError:
                pass


class Word:
    def __init__(self, text, line, x0):
        self.text, self.line, self.x0 = text, line, x0
        self.pts = []               # [x raw, y raw, end, due]
        self.first = None           # raw x of its first point: the word's left edge
        self.xmin = self.xmax = None
        self.done = False


class Ink:
    """the text being written: words placed one after the other as their ink arrives (a word is placed when its first
    points come and never moved), each point shown at the pace of a pen. Coordinates in the generator's unit, the
    writer's x-height, y up from the baseline; the layout in pixels is made at paint time"""

    def __init__(self, text, clock=time.monotonic):
        self.text = text
        self.words_text = text.split()
        self.clock = clock
        self.words = []
        self.xh_em = 0.0
        self.gap = 0.9
        self.complete = False       # every word arrived
        self.cancelled = False      # stopped by the pen touching the area
        self.settled = False        # the last paint knew it was over
        self.error = None
        self.last_due = 0.0
        self.line = 0
        self.cursor = 0.0           # in x-heights from the line's start, where the next word begins
        self.pending_lift = False
        self.geom = None            # (w, h, ln, first) the layout was made for, with xh_px, left, right
        self.xh_px = self.left = self.right = 0.0
        self.line0 = 0              # the guide the first line stands on, counted from the first
        self.backlog = []           # events that came before the area's size was known

    def estimate(self, w):
        return max(1, len(w)) * WORD_EST

    def lines_for(self, avail):
        """how many lines the text takes with the estimated widths, avail in x-heights"""
        n, x = 1, 0.0
        for w in self.words_text:
            e = self.estimate(w)
            if x and x + e > avail:
                n, x = n + 1, 0.0
            x += e + self.gap
        return n

    def setup(self, w, h, ln, first, pad, xh_scale, left0=None, line0=0, gap=None):
        """the layout for an area w x h with lines ln apart (the first baseline at `first`): the x-height of the writing
        (xh_scale lines, smaller when the text would not fit), the margins; events that waited are taken now.
        left0, line0: where the person's own writing began (its left edge, its first guide): the text starts there when
        it fits below, else higher up, down to the first guide, and at the margin when the indent, which every line has,
        would cost a line. gap: the writer's space between words (the "ready" event), in x-heights. -> False when the
        area is not the one the ink was begun in"""
        geom = (round(w), round(h), round(ln, 2), round(first, 2))
        if self.geom:
            return self.geom == geom
        self.left, self.right = pad, w - pad
        if gap:
            self.gap = gap
        xh = xh_scale * ln
        if left0 is not None:
            left = max(pad, min(left0, pad + 0.4 * (w - 2 * pad)))
            if self.lines_for((self.right - left) / xh) <= self.lines_for((self.right - pad) / xh):
                self.left = left
        while True:
            n = self.lines_for((self.right - self.left) / xh)
            if xh <= 0.15 * ln or first + (n - 1) * ln < h - 0.3 * ln:
                break
            xh *= 0.9
        room = int((h - 0.3 * ln - first) // ln) + 1            # guides the area has below the first one, itself included
        self.line0 = max(0, min(int(line0), room - n))
        self.xh_px, self.geom = xh, geom
        back, self.backlog = self.backlog, []
        for e in back:
            self.feed(e)
        return True

    def feed(self, e):
        """one event of the generator; True when something changed"""
        if not self.geom:
            self.backlog.append(e)
            return False
        avail = (self.right - self.left) / self.xh_px
        t = e.get("t")
        if t == "pts":
            c = e["chunk"]
            while len(self.words) <= c:
                i = len(self.words)
                text = self.words_text[i] if i < len(self.words_text) else ""
                est = self.estimate(text)
                if self.cursor and self.cursor + est > avail:
                    self.line += 1
                    self.cursor = 0.0
                self.words.append(Word(text, self.line, self.cursor))
            wd = self.words[c]
            now = self.clock()
            for x, y, en in zip(e["x"], e["y"], e["end"]):
                if wd.first is None:
                    wd.first = x
                due = max(now, self.last_due + (LIFT_S if self.pending_lift else STEP_S))
                self.last_due = due
                self.pending_lift = bool(en)
                wd.pts.append((x, y, en, due))
            return True
        if t == "chunk":
            c = e["chunk"]
            while len(self.words) <= c:
                i = len(self.words)
                self.words.append(Word(self.words_text[i] if i < len(self.words_text) else "", self.line, self.cursor))
            wd = self.words[c]
            wd.done = True
            if e.get("ok") and wd.first is not None:
                wd.xmin, wd.xmax = e["xmin"], e["xmax"]
                self.cursor = wd.x0 + (wd.xmax - wd.first) + e.get("gap", self.gap)
            return True
        if t == "done":
            self.complete = True
            return True
        if t in ("error", "stopped"):
            self.error = e.get("why") or t
            return True
        return False

    def shown(self, now=None):
        """the points due by now, per word"""
        now = self.clock() if now is None else now
        return [[p for p in w.pts if p[3] <= now] for w in self.words]

    def pending(self, now=None):
        """True while points wait for their time or the generator is still writing"""
        now = self.clock() if now is None else now
        if not self.complete and not self.error:
            return True
        return any(w.pts and w.pts[-1][3] > now for w in self.words)

    def strokes_px(self, first, ln, h, now=None, everything=False):
        """the strokes due by now, in the area's pixels, and the scale they were fitted by. The words are wrapped as they
        come; what is placed is then fitted to the area as a whole: when its extent (the lines, the widest word, the
        letters' ascenders and descenders) is larger than the area allows, all of it is shown smaller by one factor
        (view fitting only, the generator's ink is not changed)"""
        left, right, xh_px = self.left, self.right, self.xh_px
        now = (float("inf") if everything else (self.clock() if now is None else now))
        first = first + self.line0 * ln
        raw = []
        x1 = y0 = y1 = 0.0
        for w in self.words:
            base = w.line * ln
            ox = w.x0 * xh_px
            stroke = []
            for x, y, en, due in w.pts:
                if due > now:
                    break
                px, py = ox + (x - w.first) * xh_px, base - y * xh_px
                x1, y0, y1 = max(x1, px), min(y0, py), max(y1, py)
                stroke.append((px, py))
                if en:
                    raw.append(stroke)
                    stroke = []
            if stroke:
                raw.append(stroke)
        s = 1.0
        if x1 > right - left:
            s = min(s, (right - left) / x1)
        if y1 > h - 8 - first:
            s = min(s, max(1.0, h - 8 - first) / y1)
        if y0 < 0 and -y0 > first - 8:
            s = min(s, max(1.0, first - 8) / -y0)
        s = max(s, 1e-6)
        return [[(left + px * s, first + py * s) for px, py in st] for st in raw], s

    def paint(self, cr, first, ln, h, color, width=None, now=None, everything=False, pen=None):
        """the ink as far as it is due (everything: all of it), the lines ln apart from the baseline `first`; pen: (the
        painter of the person's pen choice, pixels per millimetre) draws it as the writing area draws the person's ink"""
        strokes, s = self.strokes_px(first, ln, h, now, everything)
        cr.save()
        # the area's whole width: a stroke may reach into the margin (the bar of a T left of where its word begins)
        w = self.geom[0] if self.geom else self.right + self.left
        cr.rectangle(0, 6, w, h - 12)
        cr.clip()
        done = bool(pen and strokes and pen[0].paint(cr, strokes, pen[1], color))
        if not done:
            cr.set_source_rgba(*color)
            cr.set_line_width(width or max(1.8, 0.075 * self.xh_px * s))
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            for st in strokes:
                self._stroke(cr, st)
        cr.restore()

    @staticmethod
    def _stroke(cr, pts):
        if not pts:
            return
        cr.move_to(*pts[0])
        for p in pts[1:]:
            cr.line_to(*p)
        if len(pts) == 1:
            cr.line_to(pts[0][0] + 0.1, pts[0][1])
        cr.stroke()


def clean(text, chars):
    """the text the model can write: spaces tidied, characters it has no letter for left out; "" when nothing is left"""
    t = " ".join((text or "").split())
    if chars:
        t = " ".join("".join(c for c in w if c in chars) for w in t.split())
        t = " ".join(t.split())
    return t


def demo_ink(text):
    """a finished Ink of made-up loops (the demo screens and the tests): every word written, all of it due"""
    import math
    ink = Ink(text, clock=lambda: float("inf"))
    events = []
    for c, w in enumerate(text.split()):
        n = 14 * len(w)
        xs = [i * 0.07 + 0.3 * math.sin(i * 0.9) for i in range(n)]
        ys = [0.5 + 0.45 * math.sin(i * 0.9 + 1.0) for i in range(n)]
        ends = [1 if (i + 1) % 14 == 0 else 0 for i in range(n)]
        events.append({"t": "pts", "chunk": c, "x": xs, "y": ys, "end": ends, "ch": [0] * n})
        events.append({"t": "chunk", "chunk": c, "ok": 1, "xmin": min(xs), "xmax": max(xs)})
    events.append({"t": "done", "points": 0})
    ink.backlog = events
    return ink
