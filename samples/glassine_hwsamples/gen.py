# SPDX-License-Identifier: GPL-2.0-or-later
"""Generated lines (spec 010 FR-014): the page on the Autograph tab, from what `glassine-handwriting kit
status`, `kit list` and the charger say. Toolkit-free: the states, their words (the design's boards,
gen.*) and the numbers; pages.py draws them, ui.py does what the buttons do.

A generated line is never a sample: this module reads the kit's own verbs and nothing of the samples. What
the page shows of a line is its text and its ink, always with the word "Generated" beside it."""

import math
import time
from .i18n import tr, N_, P_, num, date

MIN_STEP, MIN_LO, MIN_HI = 15, 15, 240          # the time limit's steps, in minutes (the design's)
MIB_STEP, MIB_LO, MIB_HI = 50, 50, 1000         # the space limit's steps, in MiB
LANGS = (("en", N_("English")), ("de", N_("German")))   # the languages the page counts lines of
PER_PAGE = (5, 4)                               # rows of the list: portrait, landscape

TERMS = (N_("Lines are written on this tablet and never leave it. The generator is made from handwriting shared for "
         "non-commercial use only, and offered under those terms."))

# the board of each state of `kit status` (docs/recognizer.md, "The page's needs"). A state the boards don't
# draw takes the closest board and says its own cause (marked "not on a board"):
#   done              -> ready        (the lines the adaptation takes are made; a run by hand has nothing to add)
#   learning-off      -> off          (not on a board)
#   generator-unusable-> none         (not on a board)
#   no-model          -> none         (not on a board)
BOARD = {"no-generator": "none", "generator-unusable": "none", "no-model": "none", "learning-off": "off",
         "off": "off", "waiting": "few", "limit-time": "limit", "limit-space": "limit-space", "done": "ready",
         "ready": "ready"}


def num1(v):
    """38.4, 200 (one decimal, none when whole)"""
    return str(round(v * 10) / 10).removesuffix(".0")


def segments(v, top):
    """the ten cells of a meter: how many are full"""
    if top <= 0:
        return 10
    return max(0, min(10, math.ceil(v / top * 10 - 1e-9)))


def step(kind, now, d):
    """the limit one step more (d = 1) or less (d = -1), in minutes or MiB"""
    lo, hi, st = (MIN_LO, MIN_HI, MIN_STEP) if kind == "minutes" else (MIB_LO, MIB_HI, MIB_STEP)
    return max(lo, min(hi, now + d * st))


def made(t, now=None):
    """'today, 03:12' / 'yesterday, 03:12' / '29 November, 03:12'"""
    now = time.time() if now is None else now
    lt, ln = time.localtime(t), time.localtime(now)
    day = lambda x: (x.tm_year, x.tm_yday)
    if day(lt) == day(ln):
        return date(tr("today, %H:%M"), lt)
    if day(lt) == day(time.localtime(now - 86400)):
        return date(tr("yesterday, %H:%M"), lt)
    return date(tr("%-d %B, %H:%M"), lt)


def day(t, now=None):
    """Today / Yesterday / 29 Nov: the day a line was made, in a row of the list"""
    now = time.time() if now is None else now
    lt, ln = time.localtime(t), time.localtime(now)
    d = lambda x: (x.tm_year, x.tm_yday)
    if d(lt) == d(ln):
        return tr("Today")
    if d(lt) == d(time.localtime(now - 86400)):
        return tr("Yesterday")
    return date(tr("%-d %b"), lt) if lt.tm_year == ln.tm_year else date(tr("%-d %b %Y"), lt)


def lang_name(code):
    return tr(dict(LANGS).get(code, code))


def counts(lines):
    """{lang: n} of the lines the recognizer lists (all kits)"""
    out = {}
    for _, lang, _, _ in lines:
        out[lang] = out.get(lang, 0) + 1
    return out


def describe(st, lines, charging, running, now=None, stoppable=True):
    """the page for a `kit status` (client.Cli.kit_status), the lines `kit list` gave, whether the tablet is
    charging and whether a run by hand started here is going -> a dict:

    key      the board: ready run wait off limit limit-space few none (docs: gen.<key>.dc.html)
    icon, title, text      the note at the top
    full     the counts, the two limits, the switch and the way to the list are shown
    few      None, or (cells full, "12 of 20 samples") for the bar of the few board
    stats    [(number, label)]: lines per language, MiB used, pieces not kept
    meters   [dict(kind, label, cells, text, limit)]: today's time, the space
    on       the switch
    rows     [(icon, label, sub)] under the note when `full` is false
    foot     the line beside the button
    button   (label, action, enabled, primary) action: prompts back run stop (Stop is disabled for a run
             of another user's: stoppable false)
    total    the number of lines
    """
    now = time.time() if now is None else now
    running = bool(running or st.get("running"))     # a run of this app or of another client (`kit status` running)
    per = counts(lines)
    total = len(lines)
    state = st["state"]
    key = BOARD.get(state, "ready")
    on = st["switch"] == "on"
    used_s, lim_s = st["time"]
    used_b, lim_b = st["space"]
    mins, lim_m = used_s // 60, lim_s // 60
    mib, lim_mib = used_b / 1048576, lim_b // 1048576
    if key in ("ready", "run", "wait") and running:
        key = "run"
    elif key == "ready" and not charging:
        key = "wait"
    d = {"key": key, "state": state, "total": total, "on": on, "few": None, "rows": [], "stats": [], "meters": [],
         "full": key not in ("few", "none"), "lang": per}
    if key == "few":
        real, need, more = st["samples"]
        d.update(icon="hourglass_top", title=tr("Waiting for more samples"),
                 text=P_(more, "Write %d more prompt so lines can be written in your hand.",
                         "Write %d more prompts so lines can be written in your hand.") % more,
                 few=(min(10, real * 10 // need if need else 0), tr("%d of %d samples") % (real, need)),
                 rows=[("draw", tr("Which samples count"), tr("Words and sentences you wrote with the pen and kept. Lines the "
                        "tablet wrote are never counted.")),
                       ("schedule", tr("Meanwhile"), tr("The reader learns from your own samples alone, as it does now."))],
                 foot=tr("Writing lines waits. Nothing is wrong."), button=(tr("Write prompts"), "prompts", True, True))
    elif key == "none":
        title, text = {
            "generator-unusable": (tr("The handwriting generator can’t be used"),
                                   tr("Its files are damaged or are not ones this version can read. Without it the reader "
                                   "learns from your own samples alone.")),
            "no-model": (tr("No reader for this language"),
                         tr("Lines are written for a language the reader can read, and none can read this one yet.")),
        }.get(state, (tr("The handwriting generator isn’t installed"),
                      tr("Without it the reader learns from your own samples alone; with it, the tablet would also write "
                         "extra lines in your hand while it charges, so a few samples teach it more.")))
        d.update(icon="block", title=title, text=text,
                 rows=[("school", tr("What it would add"), tr("Extra lines in your style, kept apart from your samples and "
                        "marked Generated, for the reader to learn from.")),
                       ("person", tr("What stays as it is"), tr("Your samples, and what the reader learned from them, are used "
                        "as before."))],
                 foot="", button=(tr("Back"), "back", True, False))
    else:
        if key == "off":
            title = tr("Learning is off") if state == "learning-off" else tr("Writing lines is off")
            text = (tr("No new lines are made while learning is off. The %d lines that exist are kept.") % total
                    if state == "learning-off" else
                    tr("No new lines are made. The %d lines that exist are kept, and the reader still learns from them.") % total)
            d.update(icon="pause_circle", title=title, text=text,
                     foot=tr("A run by hand waits until learning is on.") if state == "learning-off" else
                     tr("Turn writing lines on to start a run."))
        elif key == "limit":
            d.update(icon="info", title=tr("Stopped for today: time limit reached"),
                     text=tr("%d of %d minutes. It goes on tomorrow, or raise the limit.") % (mins, lim_m),
                     foot=tr("A run by hand waits until the limit is raised."))
        elif key == "limit-space":
            d.update(icon="info", title=tr("Stopped: the space limit is reached"),
                     text=tr("%s of %d MiB. Nothing is removed by itself. Remove lines you don’t need, or raise the limit.")
                     % (num(num1(mib)), lim_mib), foot=tr("A run by hand waits until the limit is raised."))
        elif key == "run":
            d.update(icon="draw", title=tr("Writing lines now"),
                     text=tr("You started this run. It stops when the charger comes out or you write with the pen, and "
                          "keeps the lines it has finished."), foot="")
        elif key == "wait":
            d.update(icon="battery_charging_full", title=tr("Waiting for the charger"),
                     text=tr("Lines are written while the tablet charges and rests, and only then. Nothing to do."),
                     foot=tr("A run by hand needs the charger."))
        else:
            text = tr("Written by themselves while the tablet charges and rests.")
            if st["last"]:
                text += tr(" Last made %s.") % made(st["last"], now)
            d.update(icon="edit_note", title=tr("Ready to write lines"), text=text,
                     foot=tr("A run by hand has nothing to add yet.") if state == "done" else
                     tr("A run by hand stops when the charger comes out."))
        can = key == "ready" and state != "done"
        d["button"] = (tr("Stop"), "stop", bool(stoppable), False) if key == "run" else (tr("Write lines now"), "run", can, True)
        d["stats"] = [(str(per.get(c, 0)), tr("%s lines") % tr(n)) for c, n in LANGS] + [
            (num(num1(mib)), tr("MiB used")), (str(st["rejected"]), tr("pieces not kept"))]
        d["rejected"] = (P_(st["rejected"], "%d piece not kept", "%d pieces not kept") % st["rejected"],
                         tr("Every try at them looked broken or couldn’t be read back as its text, so nothing was kept."))
        d["meters"] = [
            {"kind": "minutes", "label": tr("Device time today"), "cells": segments(used_s, lim_s),
             "text": tr("%d of %d minutes%s") % (mins, lim_m, tr(": used up") if used_s >= lim_s else ""),
             "limit": tr("%d min") % lim_m, "aria": tr("Daily time limit"), "value": lim_m},
            {"kind": "mib", "label": tr("Space"), "cells": segments(used_b, lim_b),
             "text": tr("%s of %d MiB%s") % (num(num1(mib)), lim_mib, tr(": full") if used_b >= lim_b else ""),
             "limit": tr("%d MiB") % lim_mib, "aria": tr("Space limit"), "value": lim_mib}]
        d["list_sub"] = tr("%d in all, marked Generated, never counted as yours") % total
    return d


# ---------------------------------------------------------------- the list


def pages_of(total, per):
    return max(1, (total + per - 1) // per)


def rows_shown(lines, page, per):
    """the lines of one page of the list, the newest first"""
    rows = list(reversed(lines))
    page = max(0, min(page, pages_of(len(rows), per) - 1))
    return rows[page * per:(page + 1) * per]


def row_meta(line, now=None):
    """'English · Today' under the tag of a row"""
    return "%s · %s" % (lang_name(line[1]), day(line[2], now))


def tag(line):
    """the word beside every generated line, wherever it is listed (spec 010 FR-011)"""
    return tr("Generated")


def ask(kind, total):
    """what is asked before a removal -> (title, text, keep label, remove label); once per removal"""
    if kind == "all":
        return (tr("Remove all %d generated lines?") % total,
                tr("Only lines the tablet wrote are removed. Your samples, what the reader learned from them and "
                "Autograph’s letters stay as they are. New lines are written again later if writing lines is on."),
                tr("Keep them"), tr("Remove all"))
    return (tr("Remove this line?"),
            tr("Only this line the tablet wrote is removed. Your samples, what the reader learned from them and "
            "Autograph’s letters stay as they are."), tr("Keep it"), tr("Remove"))


def ink(strokes):
    """the strokes of `kit show` ([[[x, y, t], ...], ...] in em) as [[(x, y)]] for drawing"""
    return [[(p[0], p[1]) for p in st] for st in strokes if st]
