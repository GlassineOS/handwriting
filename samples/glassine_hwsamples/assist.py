# SPDX-License-Identifier: GPL-2.0-or-later
"""The suggestion strip of See it in my hand (spec 011 FR-008a, spec 008): the recognizer's readings of the
writing go to the assistant as a round; what comes back is shown as choices. Toolkit-free.

The assistant is the keyboard's word predictor, `glassine-predict`, which the app starts as a child process and
talks to by its line contract (GlassineOS/shell docs/predictor.md, version 3): `rerank` orders the readings,
`predict` gives the next words. The app has no dictionary and no word list of its own: without the program
(or when it is slow, off, or answers `drop`) the choices are the recognizer's other readings in the
recognizer's order, and no next words (spec 008 FR-006). Nothing here waits for it longer than DEADLINE, and
nothing is learned from a choice that is taken (the app sends no `learn`).

A choice carries the whole text that taking it gives, so taking it is one assignment; a round names the text
it was made from, and it is stale when the text is not that any more (spec 008 FR-008)."""

import os
import select
import shutil
import subprocess
import sys
import time

DEADLINE = 0.6              # seconds the app waits for one answer of the assistant, at most (spec 008 FR-007)
READINGS = 6                # the recognizer's readings asked for (the contract takes 1 to 16)
CORRECTIONS = 3             # at most so many other readings shown
PREDICTIONS = 3             # the predictor gives at most three next words
SHOWN_MAX = 28              # characters of a choice's label before it is cut
FIELD = "normal"            # the text field's content type: free prose
SESSION = "strip"           # the recognizer's session of the strip's readings


def esc(s):
    return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")


def unesc(s):
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "\\" and i + 1 < len(s):
            out.append({"t": "\t", "n": "\n", "r": "\r", "\\": "\\"}.get(s[i + 1], s[i + 1]))
            i += 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def program():
    """the assistant's program: $GLASSINE_PREDICT_BIN, else glassine-predict on the PATH, else None"""
    b = os.environ.get("GLASSINE_PREDICT_BIN")
    if b:
        return b if os.access(b, os.X_OK) else None
    return shutil.which("glassine-predict")


class Assistant:
    """glassine-predict as a child process, spoken to by one line a request. Every call is bounded by `deadline`:
    no answer in time is None, and a process that exited is started again by the next call"""

    def __init__(self, cmd=None, deadline=DEADLINE):
        self.cmd, self.deadline = cmd, deadline
        self.p = None
        self.n = 0
        self.version = 0
        self.failed = False
        self._buf = b""

    def available(self):
        return not self.failed and (self.cmd or program()) is not None

    def start(self):
        if self.p is not None and self.p.poll() is None:
            return True
        self.p, self.version = None, 0
        cmd = self.cmd or program()
        if not cmd:
            return False
        try:
            self.p = subprocess.Popen([cmd] if isinstance(cmd, str) else list(cmd), stdin=subprocess.PIPE,
                                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
        except OSError:
            self.failed = True
            return False
        r = self.ask("hello", "3")
        if not r or r[0] != "hello":
            self.close()
            return False
        try:
            self.version = int(r[1])
        except (IndexError, ValueError):
            self.version = 1
        return True

    def ask(self, verb, *fields):
        """the reply's fields after its id, or None (no answer in time, or the process is gone)"""
        if self.p is None and verb != "hello":
            return None
        self.n += 1
        rid = "s%d" % self.n
        line = "\t".join([verb, rid] + list(fields)) + "\n"
        try:
            self.p.stdin.write(line.encode("utf-8"))
        except (OSError, ValueError, AttributeError):
            self.close()
            return None
        end = time.monotonic() + self.deadline
        buf = self._buf
        while True:
            while b"\n" in buf:
                one, buf = buf.split(b"\n", 1)
                self._buf = buf
                f = one.decode("utf-8", "replace").split("\t")
                if len(f) >= 2 and f[1] == rid:
                    return [f[0]] + f[2:] if f[0] != "error" else None
            left = end - time.monotonic()
            if left <= 0:
                return None
            try:
                ready = select.select([self.p.stdout], [], [], left)[0]
            except (OSError, ValueError):
                return None
            if not ready:
                return None
            chunk = os.read(self.p.stdout.fileno(), 65536)
            if not chunk:
                self.close()
                return None
            buf += chunk
            self._buf = buf

    def close(self):
        p, self.p, self._buf = self.p, None, b""
        if p is None:
            return
        try:
            p.stdin.close()
            p.wait(timeout=1)
        except Exception:
            p.kill()
        finally:
            if p.stdout:
                p.stdout.close()

    # ---- the two requests the strip makes

    def rerank(self, langs, before, readings):
        """readings [(text, ink score)] -> the readings' indexes, best first; None when the assistant gave none"""
        if not readings or not self.start() or self.version < 3:
            return None
        r = self.ask("rerank", langs, FIELD, "-", esc(before), str(len(readings)),
                     *[x for t, s in readings for x in (esc(t[:500]), "%.4f" % s, "-")])
        if not r or r[0] != "rerank" or len(r) < 2:
            return None
        try:
            order = [int(v) for v in r[1].split(",")]
        except ValueError:
            return None
        return order if sorted(order) == list(range(len(readings))) else None

    def predict(self, langs, before):
        """the next words after `before` (up to three), best first; [] when none"""
        if not self.start():
            return []
        r = self.ask("predict", langs, FIELD, esc(before), "")
        if not r or r[0] != "predict":
            return []
        out = []
        step = 2 if self.version >= 2 else 1           # version 2: each word is followed by its language
        for i in range(1, len(r), step):
            w = unesc(r[i])
            if w and w not in out:
                out.append(w)
        return out[:PREDICTIONS]


# ---------------------------------------------------------------- the round

class Choice:
    """one choice of the strip: kind `correct` (another reading of the writing) or `predict` (the next word);
    label what the strip shows, text the whole text taking it gives"""

    def __init__(self, kind, label, text):
        self.kind, self.label, self.text = kind, label, text

    def __repr__(self):
        return "Choice(%s, %r -> %r)" % (self.kind, self.label, self.text)


def short(s, n=SHOWN_MAX):
    return s if len(s) <= n else s[:n - 1].rstrip() + "…"


def join(*parts):
    return " ".join(p.strip() for p in parts if p and p.strip())


def differing(current, other):
    """what to show for another reading of one line: the words that differ when the two have as many words,
    else the whole reading; None when it is the same text"""
    if current == other:
        return None
    a, b = current.split(), other.split()
    if len(a) == len(b):
        d = [y for x, y in zip(a, b) if x != y]
        if d:
            return " ".join(d)
    return other


def make_round(text, base, lines, last, readings, order, nexts):
    """the choices for the text `text` (= base + the lines' texts, in order): lines [str] the reading of each
    line of the writing, last the index of the line the readings are of, readings [(text, score)] the
    recognizer's other readings of that line, order the assistant's order of them (None: the recognizer's own),
    nexts the next words it predicts. -> {"text": text, "choices": [Choice]}"""
    out = []
    if lines and 0 <= last < len(lines):
        idx = order if order is not None and sorted(order) == list(range(len(readings))) else list(range(len(readings)))
        seen = {lines[last]}
        for i in idx:
            t = readings[i][0].strip()
            if not t or t in seen:
                continue
            seen.add(t)
            label = differing(lines[last], t)
            if label is None:
                continue
            new = join(base, *(lines[:last] + [t] + lines[last + 1:]))
            out.append(Choice("correct", short(label), new))
            if len(out) >= CORRECTIONS:
                break
    for w in nexts:
        out.append(Choice("predict", short(w), join(text, w)))
    return {"text": text, "choices": out}


def readings_of(rec, lang, strokes, units, area, session=SESSION):
    """the recognizer's readings [(text, score)] of the strokes of one line, best first: the ink's own reading
    (no words); [] when there is none. Never raises"""
    if not strokes:
        return []
    try:
        rec.write(session, lang, units, area, strokes)
        try:
            return [(t, s) for t, s in (rec.read(session, READINGS) or []) if t and t.strip()]
        finally:
            rec.end(session)
    except Exception as e:
        print("glassine-handwriting-samples: strip: %s" % e, file=sys.stderr, flush=True)
        return []


def suggest(assistant, langs, base, lines, readings):
    """one round for the writing that was read: base the text before it, lines the reading of each line of the
    writing, readings the recognizer's readings of the last line. Asks the assistant for the order of the
    readings and the next words, each within its deadline; without it, or without an answer, the readings come
    in the recognizer's order and there are no next words. Never raises"""
    text = join(base, *lines)
    order, nexts = None, []
    if assistant is not None and assistant.available() and text:
        before = join(base, *lines[:-1])
        try:
            order = assistant.rerank(langs, before, readings) if readings else None
        except Exception:
            order = None
        try:
            nexts = assistant.predict(langs, text + " ")
        except Exception:
            nexts = []
    return make_round(text, base, lines, len(lines) - 1, readings, order, nexts)
