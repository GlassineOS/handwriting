# SPDX-License-Identifier: GPL-2.0-or-later
"""The plays' sheets (spec 011 FR-006, FR-007, FR-016, FR-020): what becomes of a sheet written in
"Neaten my writing" or "Write something". Toolkit-free.

A sheet is lines of writing. The recognizer neatens each line and says which of its words it is
unsure of (the neaten reply's WHY, `low-confidence`). A line whose words are all read with
confidence is confirmed as read; a line with unsure words is kept only when the person put it
right (one of the recognizer's other readings, tapped); an unsure line left as read is not kept
(FR-020). A sample is a line of ink with its text, so the unit kept is the line. Only confirmed
writing becomes a sample (specs 001 and 002 unchanged): never from a private field, never a
generated line, nothing without the person's keeping or leaving the sheet."""

import os
import time

from . import neat as N, warm as W

SESSION = "warm"


def line_report(nt):
    """[(line, text, unsure words [(index, word)])] of the lines a Neat has read, in order"""
    out = []
    for k in sorted(nt.why):
        text, why = nt.why[k]
        if text:
            out.append((k, text, W.unsure_words(text, why)))
    return out


def plan(report, choices=None, learning=True, prompted=None, has_ink=True):
    """what settle() would keep, in words, without keeping it (FR-020): {"learn": words learned, "skip": unsure words
    left, "off": learning is off}. report: line_report(); choices: {line: the reading tapped}; prompted: the text of a
    copied prompt, which is then the reading of the whole page"""
    choices = choices or {}
    out = {"learn": 0, "skip": 0, "off": not learning}
    if not learning or not has_ink:
        return out
    if prompted:
        out["learn"] = len(prompted.split())
        return out
    for k, text, words in report:
        pick = choices.get(k)
        if words and not pick:
            out["skip"] += len(words)                # unsure, left as read: not learned
            continue
        out["learn"] += len((pick or text).split())
    return out


def candidates(rec, lang, units, area, strokes, count=3):
    """the recognizer's readings of one line, best first (texts only), for putting an unsure word
    right with a tap; [] when it has none"""
    rec.write(SESSION, lang, units, area, strokes)
    try:
        r = rec.read(SESSION, count) or []
    finally:
        rec.end(SESSION)
    out = []
    for t, _ in r:
        if t and t not in out:
            out.append(t)
    return out


def unsure_lines(rec, nt, lang, payload):
    """what a neatened sheet shows quietly beside it: [{"line", "text", "words", "alts"}] of the lines
    with unsure words, alts the other readings of the line to tap (a few at a time, FR-020)"""
    strokes, units, area = payload
    by_line = N.lines(strokes, nt.line, area[6]) if nt.line else {}
    out = []
    for k, text, words in line_report(nt):
        if not words:
            continue
        alts = []
        try:
            idx = by_line.get(k) or []
            alts = [t for t in candidates(rec, lang, units, area, [strokes[i] for i in idx]) if t != text]
        except Exception:
            alts = []
        out.append({"line": k, "text": text, "words": [w for _, w in words], "alts": alts[:3]})
    return out


def settle(rec, nt, lang, payload, choices=None, learning=True):
    """the person keeps or leaves the sheet: its confident lines, and the lines they put right, become
    samples. choices: {line: the reading they tapped}. -> {"kept": n, "left": n, "ids": [sample ids]}.
    Never raises: a line that can't be kept is left"""
    strokes, units, area = payload
    choices = choices or {}
    out = {"kept": 0, "left": 0, "ids": []}
    if not learning or not strokes:
        out["left"] = len(line_report(nt))
        return out
    by_line = N.lines(strokes, nt.line, area[6])
    for k, text, words in line_report(nt):
        idx = by_line.get(k) or []
        pick = choices.get(k)
        if words and not pick:
            out["left"] += 1                    # unsure, left as read: not a sample
            continue
        use = pick or text
        try:
            rec.write(SESSION, lang, units, area, [strokes[i] for i in idx])
            try:
                reading = [t for t, _ in (rec.read(SESSION, 3) or [])]
                source = "confirmed" if use == text and not pick else "picked" if use in reading else "corrected"
                r = rec.confirm(SESSION, source, use)
            finally:
                rec.end(SESSION)
        except Exception:
            out["left"] += 1
            continue
        if r[0] == "ok":
            out["kept"] += 1
            out["ids"].append(r[1])
        else:
            out["left"] += 1
    return out


# ---------------------------------------------------------------- keeping a sheet as ink in the person's files

SHEETS = "Handwriting sheets"


def sheet_svg(strokes, w, h, ink="#000"):
    """the neatened strokes [[(x, y), ...]] as an SVG in the person's own files (FR-007)"""
    paths = []
    for s in strokes:
        if len(s) < 2:
            continue
        paths.append("M" + " L".join("%.1f %.1f" % (p[0], p[1]) for p in s))
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">\n'
            '<path d="%s" fill="none" stroke="%s" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>\n'
            '</svg>\n' % (w, h, w, h, " ".join(paths), ink))


def keep_picture(folder, draw, w, h):
    """a sheet drawn by draw(cr), as shown (the text in the person's hand), as one SVG file -> its path"""
    import cairo
    os.makedirs(folder, exist_ok=True)
    stem = time.strftime("sheet-%Y-%m-%d")
    k = 1
    while os.path.exists(os.path.join(folder, "%s-%d.svg" % (stem, k))):
        k += 1
    path = os.path.join(folder, "%s-%d.svg" % (stem, k))
    surf = cairo.SVGSurface(path, int(w), int(h))
    cr = cairo.Context(surf)
    draw(cr)
    surf.finish()
    return path


def keep_ink(folder, strokes, w, h):
    """one file per kept sheet, in the person's Documents -> its path"""
    os.makedirs(folder, exist_ok=True)
    stem = time.strftime("sheet-%Y-%m-%d")
    k = 1
    while os.path.exists(os.path.join(folder, "%s-%d.svg" % (stem, k))):
        k += 1
    path = os.path.join(folder, "%s-%d.svg" % (stem, k))
    with open(path, "w", encoding="utf-8") as f:
        f.write(sheet_svg(strokes, w, h))
    return path


def settle_prompted(rec, lang, payload, text, donating=False, learning=True):
    """a copied line (verse, a tongue twister): the sheet's strokes against the text the person was
    asked to copy, kept as a prompted sample when they fit it (the check of spec 002 FR-009), else
    left. -> {"kept": n, "left": n, "ids": []}"""
    strokes, units, area = payload
    out = {"kept": 0, "left": 1, "ids": []}
    if not learning or not strokes or not text:
        return out
    try:
        rec.write(SESSION, lang, units, area, strokes)
        try:
            r = rec.confirm_prompted(SESSION, text)
            if r[0] == "ok":
                out.update(kept=1, left=0, ids=[r[1]])
                if donating:
                    rec.donate(SESSION, text)
        finally:
            rec.end(SESSION)
    except Exception:
        pass
    return out
