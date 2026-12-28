# SPDX-License-Identifier: GPL-2.0-or-later
"""The pages, as the design draws them (GlassineOS/ui designs/handwriting): the first-start
introduction, Write, Autograph, Learn with Samples and Coverage, Contribute. Each paint
function draws one page into a cairo context and adds its tap targets; none reads or
writes anything itself, the UI object (ui.py) does."""
import math
import os
import re
import time

import cairo
from glassine_ui import paint as PT

from . import fontview as FV, gen as GN, models as M, neat as N, paging as PG, prompts as P, spot as SP
from .i18n import tr, N_, P_, C_, lower, date
from .look import (BTN_H, GUEST_TABS, LAND, PAD, TABS, bar, btn, btn_rows, btn_w, btns_right, card, checkbox, chevron_h, chevron_row, dialog, draw_ink,
                   footer, header, icon, icon_rows, ink_bounds, lbl, note, page_head, radio, sep, soft_box, tabs)

SUB = N_("Teach the tablet your handwriting")
SET_NAMES = {P.AUTO: N_("What needs practice"), "words": N_("Words"), "sentences": N_("Sentences"), "pangrams": N_("Pangrams"),
             "letters": N_("Single letters"), "digits": N_("Digits and punctuation"), "symbols": N_("Symbols"),
             P.OWN: N_("My own words")}
SET_NAMES.update({"best": N_("Write it as well as you can"), "pick": N_("Which one is nicer?"), "spot": N_("Which one did you write?")})
SETS = ((P.AUTO, N_("A mix, favouring the letters it has seen least from you"), "auto_awesome"),
        ("words", N_("Common words, one at a time"), "short_text"), ("sentences", N_("Short everyday sentences"), "notes"),
        ("pangrams", N_("Sentences that use every letter"), "abc"), ("letters", N_("Each letter, small and capital"),
                                                               "match_case"),
        ("digits", N_("0 to 9, and marks like , . ? ! :"), "pin"),
        ("symbols", N_("@ / & + # % _ = $, alone and in addresses"), "alternate_email"),
        (P.OWN, N_("A list you keep in your files. Never contributed."), "person_edit"))
# a guest's sets (spec 002 FR-018): the shipped ones, and the careful samples, which are on Your
# font in the owner's session; no word list of their own, and no picks (they teach a font)
GSETS = ((P.AUTO, N_("A mix, favouring the letters you have written least"), "auto_awesome"),
         *(x for x in SETS if x[0] not in (P.AUTO, P.OWN)),
         ("best", N_("A word written slowly and carefully, sometimes once quickly first"), "draw"))
LICENCES = (("CC0-1.0", N_("Free for anyone"), "CC0",
             N_("Anyone may use, change and share your samples for anything, with no conditions.")),
            ("CC-BY-4.0", N_("Free, with a mention"), "CC BY 4.0",
             N_("Anyone may use, change and share them, as long as they say the handwriting was contributed to "
             "GlassineOS. Your name is not in it.")))
LIC = {k: (n, c) for k, n, c, _ in LICENCES}


def licence_said(key):
    """(name, id as shown) of a licence; a licence this version doesn't know is its id"""
    name, code = LIC.get(key, (key, key))
    return tr(name), code
# what a contribution holds, as hw_donation_write writes it (docs/samples.md)
HOLDS = [N_("The pen strokes you write for the app’s prompts"), N_("The prompts themselves, and their language"),
         N_("The size of the writing area and how the tablet was held"),
         N_("What the tablet read when you wrote it"), N_("Quick or careful, and the versions you picked")]
GHOLDS = HOLDS[:-1] + [N_("Quick or careful")]      # a guest makes no picks
# the contributor number is in the list nowhere: it has a card of its own (donor_row)
NEVER = [N_("Your name, or anything else about you"), N_("Anything else about this tablet"), N_("Dates and times"),
         N_("Anything you write in other apps, or words from your own list (unless you add them one by one)"),
         N_("A font made from your handwriting")]
GNEVER = [N_("Your name"), N_("Your age or anything else about you"),
          N_("Anything about this tablet or its owner"), N_("Dates and times"), N_("Anything you write outside this session")]
WIZ = ("w-welcome", "w-try", "w-private", "w-learning", "w-share")
WIZ_NAMES = (N_("Welcome"), N_("Try one"), N_("Your samples"), N_("Learning"), N_("Contributing"))
WIZ_STEP = {"w-try-done": 1, "w-licence": 4, "w-ready": 4}
PAPER_R = "16px"


def when(t, now=None):
    """Today, 14:02 / Yesterday / 12 Nov"""
    now = time.time() if now is None else now
    lt, ln = time.localtime(t), time.localtime(now)
    day = lambda x: (x.tm_year, x.tm_yday)
    if day(lt) == day(ln):
        return date(tr("Today, %H:%M"), lt)
    if day(lt) == day(time.localtime(now - 86400)):
        return tr("Yesterday")
    return date(tr("%-d %b"), lt) if lt.tm_year == ln.tm_year else date(tr("%-d %b %Y"), lt)


def weekday(t, now=None):
    """'today at 14:20', 'on Tuesday', 'on 12 Nov'"""
    now = time.time() if now is None else now
    if now - t < 86400 and time.localtime(t).tm_yday == time.localtime(now).tm_yday:
        return date(tr("today at %H:%M"), time.localtime(t))
    if now - t < 6 * 86400:
        return date(tr("on %A"), time.localtime(t))
    return date(tr("on %-d %b"), time.localtime(t))


def per100(v):
    return int(round(100 * float(v)))


def fill(cr, k, w, h):
    PT.fill(cr, 0, 0, w, h, k.paper)


def head(cr, ui, hits, w, sub=None, **kw):
    """the app's head; in a guest's session on its right whose session it is and Finish, on every page (spec 002
    FR-015); the owner's has nothing there (the way to other writers is in the workshop) -> height"""
    k = ui.theme
    if ui.guest:
        sub = tr("A guest’s session") if k.sentence else tr("a guest’s session")
        kw = {}
    h = header(cr, k, w, sub or tr(SUB), **kw)
    if kw.get("steps") or ui.page == "others" or not ui.loaded and not ui.guest:
        return h
    bh = 44
    y = (h - bh) / 2
    if ui.guest:
        fw = btn_w(cr, k, tr("Finish"))
        btn(cr, k, hits, w - PAD - fw, y, tr("Finish"), ui.finish, pri=True, w=fw, h=bh)
        name_chip(cr, k, w - PAD - fw - 10, y, bh, ui.session.name, maxw=min(280, w - fw - 290))
    return h


def name_chip(cr, k, right, y, h, name, maxw=280):
    """the writer whose writing is collected: their name, ending at right"""
    tw = min(PT.measure(cr, name, k["row"], weight=600)[0], maxw - 56)
    cw = tw + 56
    PT.box(cr, right - cw, y, cw, h, k["btnR"], bg=k.paper, shadow="inset 0 0 0 2px " + k.ink)
    icon(cr, "person", 22, right - cw + 21, y + h / 2, k.ink)
    _, th = PT.measure(cr, name, k["row"], weight=600)
    PT.text(cr, name, k["row"], right - cw + 40, y + (h - th) / 2, k.ink, weight=600, maxw=tw + 1)
    return cw


def chrome(cr, ui, hits, w):
    """head and the way home of a page; -> the y below (no tab bar: spec 011 FR-005)"""
    from . import home
    y = head(cr, ui, hits, w)
    return home.home_bar(cr, ui, hits, w, y)


def ends(cr, ui, by):
    """the body of a page ends above its foot: the buttons at by and the message line above
    them (paging.foot)"""
    PG.foot(cr, by - (40 if ui.msg else 10))


def msg_line(cr, ui, y, w):
    if ui.msg:
        PT.text(cr, ui.msg, ui.theme["sub"], PAD, y, ui.theme.ink, maxw=w - 2 * PAD, wrap=True)


def script_word(cr, k, text, x, y, px, col=None):
    """a sample word where no ink is at hand (the welcome's), in a hand-like face"""
    return PT.text(cr, text, "400 %dpx/1.1 'Kalam',cursive" % px, x, y, col or k.pen)


# ---------------------------------------------------------------- the writing pages
# Write, Your best and the wizard's Try one: a self-drawn top and bottom with the
# writing area (its own widget) between them. top() and bottom() return their height.


def dropdown(cr, k, hits, right, y, label, fn):
    tw, th = PT.measure(cr, label, k["sub"])
    w = min(tw + 52, right)             # (no wider than the room left of it: the label ends in …)
    PT.box(cr, right - w, y, w, 40, k["btnR"], bg=k["btnBg"] if PT.color(k["btnBg"]) else k.paper, shadow=k["btnSh"])
    PT.text(cr, label, k["sub"], right - w + 14, y + (40 - th) / 2, k.ink, **({"maxw": w - 52} if tw + 52 > right else {}))
    icon(cr, "expand_more", 22, right - 22, y + 20, k.ink)
    hits.add(right - w, y, w, 40, fn)


def lang_chip(cr, k, hits, right, y, label, fn, aria=None):
    """the language of the prompts, beside the set: its name (turned, its two letters) -> its width"""
    tw, th = PT.measure(cr, label, k["sub"])
    w = tw + 50
    PT.box(cr, right - w, y, w, 40, k["btnR"], bg=k["btnBg"] if PT.color(k["btnBg"]) else k.paper, shadow=k["btnSh"])
    icon(cr, "translate", 20, right - w + 22, y + 20, k.ink)
    PT.text(cr, label, k["sub"], right - w + 38, y + (40 - th) / 2, k.ink)
    hits.add(right - w, y, w, 40, fn)
    return w


def lang_label(ui):
    """the chip's text: the language's name, its two letters when the tablet is turned"""
    return P.base_lang(ui.state.lang).upper() if LAND[0] else P.native(ui.state.lang)


def chip(cr, k, x, y, label, on=False, ic=None, done=False, outline=True):
    f = k["sub"]
    tw, th = PT.measure(cr, label, f)
    w = tw + 20 + (24 if ic or done else 0)
    if on:
        st = k["segOn"]
        PT.box(cr, x, y, w, 32, k["segR"], bg=st["bg"], shadow=st["sh"])
        col = st["fg"]
    else:
        PT.box(cr, x, y, w, 32, k["segR"], bg=k.paper, shadow=k.edge(k.ink if outline else k.rule))
        col = k.ink if outline or done else k.soft
    tx = x + 10
    if ic or done:
        icon(cr, ic or "check", 18, x + 20, y + 16, col)
        tx += 24
    PT.text(cr, label, f, tx, y + (32 - th) / 2, col, weight=600 if on else None)
    return w


NARROW = 480                                # a column this narrow stacks its parts


def shown_strip(cr, ui, hits, x, y, w):
    """the sample just written: small, with what was read; Redo, Discard -> height"""
    k = ui.theme
    wr = ui.writer
    sh = wr.shown if wr else None
    if not sh:
        return 0
    if sh.status == "check":
        return check_note(cr, ui, hits, x, y, w, sh)
    pair_quick = sh.prompt.written == "quick" and wr.best and wr.best.get("step") == "pair"
    narrow = w < NARROW
    h = 76 + (BTN_H + 10 if narrow else 0)
    card(cr, k, x, y, w, h)
    PT.box(cr, x + 10, y + 10, 130, 56, "8px", bg=k.sheet)
    draw_ink(cr, k, sh.strokes, x + 18, y + 14, 114, 48, 1.6)
    read = sh.reading[0][0] if sh.reading else ""
    if pair_quick:
        state, sub = tr("The quick one"), tr("Saved. Now write it carefully.")
    elif sh.status == "kept":
        state = tr("Kept") + (tr(" · in the contribution") if sh.donated_id else "")
        sub = tr("Read as “%s”") % read if read else tr("Nothing read")
        if sh.unread:                    # no recognizer reads the language: kept as written (FR-027)
            sub = tr("Saved as %s · no reading yet") % M.lang_name(sh.prompt.lang)
    else:
        state = tr("Not saved: learning is off") if sh.why == "learning" else tr("Not kept")
        sub = tr("Read as “%s”") % read if read else ""
    tw = w - 154 - (12 if narrow else 200)
    PT.text(cr, state, k["row"], x + 154, y + 16, k.ink, maxw=tw)
    PT.text(cr, sub, k["sub"], x + 154, y + 40, k.soft, maxw=tw)
    items = [(tr("Redo"), lambda: ui.act("redo_quick" if pair_quick else "redo"), False)]
    if not pair_quick:
        items.append((tr("Discard"), lambda: ui.act("discard"), False))
    btns_right(cr, k, hits, x + w - 12, y + 76 if narrow else y + (h - BTN_H) / 2, items)
    return h


def check_note(cr, ui, hits, x, y, w, sh, redo=False):
    """the ink didn't look like the prompt: Redo first, Keep it and Skip beside it. redo: Write
    it again's check, which keeps nothing then (spec 003 FR-033): only writing it again"""
    k = ui.theme
    read = sh.reading[0][0] if sh.reading else ""
    t1 = tr("This doesn’t look like “%s”.") % sh.prompt.text
    if redo:
        t2 = (tr("The tablet read “%s”. ") % read if read else tr("The tablet couldn’t read it. ")) + \
            tr("It isn’t saved. The old one is unchanged.")
    else:
        t2 = (tr("The tablet read “%s”. That may be its mistake: if you wrote “%s”, keep it.") % (read, sh.prompt.text)
              if read else tr("The tablet couldn’t read it. That may be its mistake: if you wrote “%s”, keep it.")
              % sh.prompt.text)
    narrow = w < NARROW
    tx, tw = (x + 14, w - 28) if narrow else (x + 160, w - 174)
    ty = y + 82 if narrow else y + 14
    _, h1 = PT.measure(cr, t1, k["row"], maxw=tw, wrap=True)
    _, h2 = PT.measure(cr, t2, k["sub"], maxw=tw, wrap=True)
    items = [(tr("Write it again"), ui.redo_again, True)] if redo else [
        (tr("Keep it"), lambda: ui.act("keep_anyway"), False), (tr("Skip"), lambda: ui.act("skip"), False),
        (tr("Redo"), lambda: ui.act("redo"), True)]
    rows = len(btn_rows(cr, k, items, x + w - 14))           # two rows when one runs off the window (a large text)
    h = (ty - y) + max(0 if narrow else 56, h1 + 4 + h2) + 16 + BTN_H + 14 + (rows - 1) * (BTN_H + 10)
    note(cr, k, x, y, w, h)
    PT.box(cr, x + 14, y + 14, 130, 56, "8px", bg=k.sheet)
    draw_ink(cr, k, sh.strokes, x + 22, y + 18, 114, 48, 1.6)
    PT.text(cr, t1, k["row"], tx, ty, k.ink, weight=600, maxw=tw, wrap=True)
    PT.text(cr, t2, k["sub"], tx, ty + h1 + 4, k.soft, maxw=tw, wrap=True)
    btns_right(cr, k, hits, x + w - 14, y + h - 14 - BTN_H, items, room=x + w - 14)
    return h


def write_head(cr, ui, hits, w, h=None):
    """landscape: the head of a writing page across the whole width (the column below
    holds the rest) -> its height"""
    k = ui.theme
    if h:
        fill(cr, k, w, h)
    if ui.page == "wizard" and not ui.guest:
        return header(cr, k, w, tr("Getting started") if k.sentence else tr("getting started"), steps=True, step_i=1)
    if ui.page == "wizard":
        return head(cr, ui, hits, w)
    if ui.page == "neat":                # the Write page's title sits in the bar, not in the column
        from . import home
        return home.home_bar(cr, ui, hits, w, head(cr, ui, hits, w), tr(home.WRITE_TITLE))
    return chrome(cr, ui, hits, w)


def write_top(cr, ui, hits, w, h=None, head=True):
    """Write and Your best: the head, the prompt, its set, the last sample"""
    k = ui.theme
    if h:
        fill(cr, k, w, h)
    y = PG.body(cr, chrome(cr, ui, hits, w) if head else 0)
    wr = ui.writer
    p = wr.prompt if wr else None
    best = bool(wr and wr.best is not None)
    y += 20
    if ui.done and not ui.guest and head:
        y += done_note(cr, ui, hits, PAD, y, w - 2 * PAD) + 20
    lbl(cr, k, (tr("Your best") if k.sentence else tr("your best")) if best else tr(k["writeThis"]), PAD, y + 12)
    if best and ui.guest:               # a set there (spec 002 FR-018)
        dropdown(cr, k, hits, w - PAD, y, tr("Write it as well as you can"), ui.open_sets)
    elif best:
        dropdown(cr, k, hits, w - PAD, y, {"letters": tr("My letters"), "see": tr("Write")}.get(ui.back_to, "Autograph"),
                 ui.open_best)
    else:
        label = tr(SET_NAMES.get(ui.state.set, ui.state.set))
        dw = PT.measure(cr, label, k["sub"])[0] + 52
        dropdown(cr, k, hits, w - PAD, y, label, ui.open_sets)
        if len(ui.lang_list) > 1:           # the language of the prompts (FR-027), beside the set
            cl = lang_label(ui)
            cw = PT.measure(cr, cl, k["sub"])[0] + 50
            ew = PT.measure(cr, tr(k["writeThis"]), k["sub"])[0]
            if PAD + ew + 12 + cw + 12 + dw <= w - PAD:
                lang_chip(cr, k, hits, w - PAD - dw - 12, y, cl, ui.open_lang)
            else:                            # no room beside it: a row of its own, under the set
                y += 46
                lang_chip(cr, k, hits, w - PAD, y, cl, ui.open_lang)
    y += 56
    if p is None:
        _, th = PT.text(cr, tr("Nothing to write in this set.") + (tr(" Add your own words.") if ui.state.set == P.OWN else ""),
                        k["row"], PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
        y += th + 16
    else:
        f = k["promptS"] if p.kind in ("sentence", "pangram") or len(p.text) > 16 or w < NARROW else k["prompt"]
        _, th = PT.text(cr, p.text, f, PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
        y += th + 14
    if not best and ui.unread() and ui.loaded:
        y += unread_note(cr, ui, PAD, y, w - 2 * PAD) + 14
    if best and p is not None:
        step = wr.best.get("step")
        x = PAD
        quick = step == "quick"
        cw = chip(cr, k, x, y, tr("Quick sample") if quick else tr("Careful sample"), ic="bolt" if quick else "draw") + 10
        if step in ("quick", "pair"):
            if w < NARROW:
                y += 40
            else:
                x += cw
            x += chip(cr, k, x, y, tr("1 Quick"), on=quick, done=step == "pair", outline=step == "pair") + 6
            chip(cr, k, x, y, tr("2 Careful"), on=step == "pair", outline=False)
        y += 44
        n = (tr("First write it quickly, as you would in a note.") if quick else
             tr("Now again, slowly. Write it the way you like it best.") if step == "pair" else
             tr("Write it the way you like it best."))
        _, th = PT.text(cr, n, k["sub"], PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
        y += th + 14
    sh = shown_strip(cr, ui, hits, PAD, y, w - 2 * PAD)
    y += sh + (14 if sh else 0)
    return y


def unread_note(cr, ui, x, y, w):
    """the language has no recognizer: said plainly, as long as it has none (FR-027) -> height"""
    k = ui.theme
    name = M.lang_name(ui.state.lang)
    t1 = tr("%s: no reading yet") % name
    t2 = (tr("This tablet has no %s reader. Your writing is saved as %s, but nothing is learned from it until one is installed.") % (name, name))
    tw = w - 62
    _, h1 = PT.measure(cr, t1, k["row"], maxw=tw)
    _, h2 = PT.measure(cr, t2, k["sub"], maxw=tw, wrap=True)
    h = h1 + h2 + 28
    soft_box(cr, k, x, y, w, h)
    icon(cr, "info", 22, x + 24, y + 24, k.ink)
    PT.text(cr, t1, k["row"], x + 48, y + 12, k.ink, weight=600, maxw=tw)
    PT.text(cr, t2, k["sub"], x + 48, y + 14 + h1, k.soft, maxw=tw, wrap=True)
    return h


def write_bottom(cr, ui, hits, w, h, canvas):
    """the counts and Clear, Skip, Next (a narrow column puts the counts above) -> height"""
    k = ui.theme
    fill(cr, k, w, h)
    PG.body(cr, 0)
    wr = ui.writer
    has_ink = bool(canvas and canvas.strokes)
    checking = bool(wr and wr.shown and wr.shown.status == "check")
    if wr and wr.best is not None:
        line = ""                                       # nothing counted against the person (spec 011 FR-024)
    elif ui.loaded and (ui.guest or ui.unread()):      # the writer's own counts; nothing about learning
        line = tr("Today %d · %d in all") % ui.counts
    elif ui.loaded:
        line = tr("Today %d · %d in all · %d new to learn from") % (ui.counts[0], ui.counts[1], ui.fresh)
    else:
        line = ""
    narrow = w < NARROW
    by = 46 if narrow else 16
    quick = bool(wr and wr.best and wr.best.get("step") == "quick")
    items = [(tr("Clear"), (lambda: canvas.clear()) if has_ink and not checking else None, False),
             (tr("Skip"), ui.skip if not has_ink and not checking else None, False),
             (tr("Next: careful") if quick and not narrow else tr("Next"), (lambda: canvas.submit()) if has_ink and not checking else None, True)]
    if narrow and sum(btn_w(cr, k, it[0]) for it in items) + 20 > w - PAD:          # (off the column)
        btns_right(cr, k, hits, w - PAD, by, items[:2])     # too narrow for the three: Next below
        by += BTN_H + 10
        items = items[2:]
    x = btns_right(cr, k, hits, w - PAD, by, items)
    if narrow:
        PT.text(cr, line, k["sub"], PAD, 14, k.soft, maxw=w - 2 * PAD)
    else:
        PT.text(cr, line, k["sub"], PAD, by + 15, k.soft, maxw=x - PAD - 12)
    if ui.msg:
        PT.text(cr, ui.msg, k["sub"], PAD, by + BTN_H + 8, k.ink, maxw=w - 2 * PAD)
    return by + BTN_H + 20


def try_top(cr, ui, hits, w, h=None, head=True):
    """the wizard's Try one: a real first prompt"""
    k = ui.theme
    if h:
        fill(cr, k, w, h)
    if head:
        y = wizard_head(cr, ui, hits, w, 1)
    else:
        lbl(cr, k, k.eyebrow(2, tr(WIZ_NAMES[1]), 3 if ui.guest else 5), PAD, 26)
        y = 52
    y = PG.body(cr, y)
    y = page_head(cr, k, PAD, y, w - 2 * PAD, None, tr("Try one now"), tr("Write the word on the line below, as you normally write."), small=True)
    p = ui.writer.prompt if ui.writer else None
    lw, lh = lbl(cr, k, tr(k["writeThis"]), PAD, y + 22)
    if p:
        PT.text(cr, p.text, k["prompt"] if w >= NARROW else k["promptS"], PAD + lw + 18, y, k.ink,
                maxw=w - 2 * PAD - lw - 18)
    return y + 74


def try_bottom(cr, ui, hits, w, h, canvas, foot=True):
    k = ui.theme
    fill(cr, k, w, h)
    PG.body(cr, 0)
    wr = ui.writer
    sh = wr.shown if wr else None
    y = 14
    has_ink = bool(canvas and canvas.strokes)
    if ui.tried and sh:
        read = sh.reading[0][0] if sh.reading else ""
        if sh.status == "check":
            y += check_note(cr, ui, hits, PAD, y, w - 2 * PAD, sh) + 12
        else:
            t1 = (tr("Read as “%s”. That’s your first sample.") % read) if read else tr("That’s your first sample.")
            if sh.status != "kept":
                t1 = tr("Written, but not saved: learning is off.") if sh.why == "learning" else tr("Written, but not saved.")
            t2 = tr("In a real round the next word would already be up. Here, Continue goes on.")
            tw = w - 2 * PAD - 70
            _, h1 = PT.measure(cr, t1, k["row"], maxw=tw, wrap=True)
            _, h2 = PT.measure(cr, t2, k["sub"], maxw=tw, wrap=True)
            ch = max(62, h1 + h2 + 24)
            card(cr, k, PAD, y, w - 2 * PAD, ch)
            icon(cr, "check_circle", 24, PAD + 26, y + 31, k.ink)
            PT.text(cr, t1, k["row"], PAD + 52, y + 10, k.ink, maxw=tw, wrap=True)
            PT.text(cr, t2, k["sub"], PAD + 52, y + 12 + h1, k.soft, maxw=tw, wrap=True)
            y += ch + 12
    elif ui.tried:
        PT.text(cr, tr("Reading it…"), k["sub"], PAD, y + 15, k.soft)
        y += 62
    else:
        hint = tr("When you’re done, pause or tap Next.")
        if w < NARROW:
            _, th = PT.text(cr, hint, k["sub"], PAD, y, k.soft, maxw=w - 2 * PAD, wrap=True)
            y += th + 10
        x = btns_right(cr, k, hits, w - PAD, y, [(tr("Clear"), (lambda: canvas.clear()) if has_ink else None, False),
                                                 (tr("Next"), (lambda: canvas.submit()) if has_ink else None, True)])
        if w >= NARROW:
            PT.text(cr, hint, k["sub"], PAD, y + 15, k.soft, maxw=x - PAD - 10)
        y += BTN_H + 14
    rows = [("undo", tr("Made a mistake? Clear starts again. After Next, the last one stays on screen with Redo."), ""),
            ("help", tr("If what you wrote doesn’t look like the word, you choose: Keep it, Redo or Skip."), "")]
    y = tips(cr, k, PAD, y, w - 2 * PAD, rows)
    if foot:
        wizard_foot(cr, ui, hits, w, h)
    return y


def tips(cr, k, x, y, w, rows):
    sep(cr, k, x, y, w)
    y += 10
    for ic, text, _ in rows:
        _, th = PT.text(cr, text, k["sub"], x + 34, y, k.ink, maxw=w - 34, wrap=True)
        icon(cr, ic, 20, x + 10, y + 10, k.ink)
        y += th + 10
    return y


WIZ_FOOT = 84
SHARE_H = 100                   # the share page's two answers and the line under them, in the body


GWIZ_NAMES = (N_("Hello"), N_("Try one"), N_("Contributing"))       # a guest's introduction (spec 002 FR-019)
GWIZ_STEP = {"g-hello": 0, "w-try": 1, "w-share": 2, "g-age": 2, "w-licence": 2}


def wizard_head(cr, ui, hits, w, i):
    k = ui.theme
    if ui.guest:                            # whose session it is and Finish, from the first step on
        hh = head(cr, ui, hits, w)
        i = GWIZ_STEP.get(ui.wstep, 0)
        lbl(cr, k, k.eyebrow(i + 1, tr(GWIZ_NAMES[i]), 3), PAD, hh + 26)
        return hh + 52
    hh = header(cr, k, w, tr("Getting started") if k.sentence else tr("getting started"), steps=True, step_i=i,
                done=ui.wstep == "w-ready")
    if ui.wstep == "w-ready":
        return hh + 40
    lbl(cr, k, k.eyebrow(i + 1, tr(WIZ_NAMES[i])), PAD, hh + 26)
    return hh + 52


def guest_foot(cr, ui, hits, w, h):
    """a guest's introduction: no Back on Hello, Skip to writing up to Try one, Not now beside
    Continue on 18 or older"""
    PG.foot(cr, h - WIZ_FOOT)
    k = ui.theme
    s = ui.wstep
    land = w > h
    status = {"w-share": tr("Either answer is fine. You can change it later in Contribute.") if land else "" if getattr(ui, "share_in_foot", False) else tr("Your choice"),
              "w-licence": "" if ui.licence_pick else tr("Pick one to go on")}.get(s, "")
    label = {"g-age": tr("Continue to the licence"), "w-licence": tr("Contribute with this licence")}.get(s, "Continue")
    nxt = ui.wizard_next
    if s == "g-age" and not ui.adult or s == "w-licence" and not ui.licence_pick:
        nxt = None
    if s == "w-try" and ui.tried and not (ui.writer and ui.writer.shown):
        nxt = None                       # its reading is still coming
    if s == "w-share":
        label = None
    choices = []
    if s == "w-share" and (land or getattr(ui, "share_in_foot", False)):
        choices = [(tr("Not now"), "schedule", ui.wizard_decline),
                   (tr("Yes, I’d like to contribute"), "volunteer_activism", lambda: ui.wizard_to("g-age"))]
    elif s == "g-age":
        choices = [(tr("Not now"), "schedule", ui.wizard_decline)]
    footer(cr, k, hits, w, h - WIZ_FOOT, WIZ_FOOT, choices=choices,
           back=ui.guest_back if s != "g-hello" else None, status=status,
           skip=ui.wizard_skip if s in ("g-hello", "w-try") else None, next_=nxt, next_label=label)


def wizard_foot(cr, ui, hits, w, h):
    PG.foot(cr, h - WIZ_FOOT)
    if ui.guest:
        return guest_foot(cr, ui, hits, w, h)
    k = ui.theme
    s = ui.wstep
    back = {"w-try": "w-welcome", "w-try-done": "w-welcome", "w-private": "w-try", "w-learning": "w-private",
            "w-share": "w-learning", "w-licence": "w-share", "w-ready": "w-share"}.get(s)
    land = w > h
    status = {"w-share": tr("You can change this later in Contribute.") if land else "" if getattr(ui, "share_in_foot", False) else tr("Your choice"), "w-licence": "" if ui.licence_pick else tr("Pick one to go on")}.get(s, "")
    label = {"w-welcome": tr("Begin"), "w-licence": tr("Contribute with this licence"), "w-ready": tr("Start writing")}.get(s, "Continue")
    nxt = ui.wizard_next if (s != "w-licence" or ui.licence_pick) else None
    if s == "w-try" and ui.tried and not (ui.writer and ui.writer.shown):
        nxt = None                       # its reading is still coming
    if s == "w-share":
        label = None
    choices = [(tr("Not now"), "schedule", ui.wizard_decline), (tr("Yes, I’d like to contribute"), "volunteer_activism",
                                                         lambda: ui.wizard_to("w-licence"))] if s == "w-share" and (land or getattr(ui, "share_in_foot", False)) else []
    footer(cr, k, hits, w, h - WIZ_FOOT, WIZ_FOOT, choices=choices, back=(lambda: ui.wizard_to(back)) if back else None,
           status=status, skip=ui.wizard_skip if s not in ("w-share", "w-licence", "w-ready") else None,
           next_=nxt, next_label=label, next_icon="edit" if s == "w-ready" else "arrow_forward")


# ---------------------------------------------------------------- the wizard's other steps


def wizard_page(cr, ui, hits, w, h):
    k = ui.theme
    fill(cr, k, w, h)
    s = ui.wstep
    i = WIZ_STEP.get(s, WIZ.index(s) if s in WIZ else 0)
    y = PG.body(cr, wizard_head(cr, ui, hits, w, i))
    cw = w - 2 * PAD
    if ui.guest and s in ("g-hello", "g-age", "w-share"):
        guest_step(cr, ui, hits, w, h, y)
        return wizard_foot(cr, ui, hits, w, h)
    if s == "w-welcome":
        y = page_head(cr, k, PAD, y, cw, None, tr("Teach this tablet your handwriting"),
                      tr("You write a few words it shows you. It learns how you write and reads you better wherever you use the pen."))
        land = w > h
        bw = (cw - 20) / 2 if land else cw          # landscape: the sample beside the three points
        soft_box(cr, k, PAD, y, bw, 214)
        lbl(cr, k, tr(k["writeThis"]), PAD + 18, y + 18)
        PT.text(cr, "quiet", k["promptS"], PAD + 18, y + 40, k.ink)
        PT.box(cr, PAD + 18, y + 80, bw - 36, 94, PAPER_R, bg=k.paper, shadow=k.edge(k.ink))
        cr.save()
        cr.set_source_rgba(*PT.color(k.rule))
        cr.set_dash([3, 3])
        cr.move_to(PAD + 42, y + 130)
        cr.line_to(PAD + bw - 42, y + 130)
        cr.stroke()
        cr.restore()
        script_word(cr, k, "quiet", PAD + 48, y + 84, 40)
        PT.text(cr, tr("One word at a time, on lines like the keyboard’s writing area."), k["sub"], PAD + 18, y + 186,
                k.soft, maxw=bw - 36)
        rx, ry = (PAD + bw + 20, y) if land else (PAD, y + 232)
        icon_rows(cr, k, rx, ry, bw, [
            ("edit", tr("Write what it shows"), tr("Letters, words and short sentences, one at a time. A few minutes now and then is enough.")),
            ("school", tr("It learns your handwriting"), tr("It reads your writing better over time, here and in the keyboard’s writing area.")),
            ("lock", tr("It stays on this tablet"), tr("Your writing is saved here and nowhere else, unless you export or contribute it."))])
    elif s in ("w-private", "w-learning"):
        if s == "w-private":
            y = page_head(cr, k, PAD, y, cw, None, tr("Your samples stay here"),
                          tr("Each word you write is saved as a sample. The samples are yours."), small=True)
            art = ("tablet", tr("Saved on this tablet only. The app doesn’t use the internet."))
            rows = [("grid_view", tr("Look at any sample"), tr("Samples, in Learn, lists everything you have written here.")),
                    ("delete", tr("Delete what you don’t want"), tr("One at a time, or all at once.")),
                    ("folder", tr("Take a copy with you"), tr("Export saves them all as one file in your Documents.")),
                    ("volunteer_activism", tr("Share only if you want to"), tr("Next you can decide about contributing. It is off unless you turn it on."))]
        else:
            y = page_head(cr, k, PAD, y, cw, None, tr("Learning is automatic"),
                          tr("You write. The tablet learns on its own later."), small=True)
            art = ("battery_charging_full", tr("It learns while the tablet is charging. There’s nothing to start and nothing to wait for."))
            need = ui.need()
            rows = [("edit_note", tr("Learning starts after about %d samples") % need, tr("About five minutes of writing, over as many days as you like.")),
                    ("fact_check", tr("It checks the result first"), tr("It holds back a few of your samples and only keeps the new version if it reads those better.")),
                    ("history", tr("You can always go back"), tr("Learn shows how it’s going and keeps the earlier version so you can return to it."))]
        _, th = PT.measure(cr, art[1], k["row"], maxw=cw - 100, wrap=True)
        ah = max(84, th + 40)
        soft_box(cr, k, PAD, y, cw, ah)
        icon(cr, art[0], 40, PAD + 42, y + ah / 2, k.ink)
        PT.text(cr, art[1], k["row"], PAD + 84, y + (ah - th) / 2, k.ink, maxw=cw - 100, wrap=True)
        icon_rows(cr, k, PAD, y + ah + 16, cw, rows)
    elif s == "w-share":
        y = page_head(cr, k, PAD, y, cw, None, tr("Would you like to contribute your samples?"),
                      tr("The handwriting reader in GlassineOS is open source. It learns from handwriting that people choose to contribute. Your samples could help it."), small=True)
        y = holds_lists(cr, k, PAD, y, cw) + 14
        y = how_note(cr, k, PAD, y, cw, "outgoing_mail", tr("Nothing is sent automatically. Contributing saves a copy on the tablet. When you like, the app saves it as one file in your Documents, and you send that file to the project yourself.")) + 18
        ui.share_in_foot = w > h or y + SHARE_H > h - WIZ_FOOT
        if ui.share_in_foot:
            return wizard_foot(cr, ui, hits, w, h)       # the two answers are in the foot: turned, or no room above it
        bw = (cw - 14) / 2
        btn(cr, k, hits, PAD, y, tr("Not now"), ui.wizard_decline, icon_name="schedule", w=bw, h=60)
        btn(cr, k, hits, PAD + bw + 14, y, tr("Yes, I’d like to contribute"), lambda: ui.wizard_to("w-licence"),
            icon_name="volunteer_activism", w=bw, h=60)
        PT.text(cr, tr("Either answer is fine. You can change it later in Contribute."), k["sub"], w / 2, y + 76, k.soft,
                align=1)
    elif s == "w-licence":
        y = page_head(cr, k, PAD, y, cw, None, tr("How may others use your samples?"),
                      tr("Pick a licence for your contribution. Both let anyone use it. You choose once."), small=True)
        licence_cards(cr, ui, hits, PAD, y, cw, ui.licence_pick, lambda key: ui.pick_licence(key))
    elif s == "w-ready":
        brand = icon(cr, "stylus_note", 48, PAD + 34, y + 24, k.ink) or icon(cr, "draw", 48, PAD + 34, y + 24, k.ink)
        y += 70
        lbl(cr, k, tr(k["readyEyebrow"]), PAD, y)
        y = page_head(cr, k, PAD, y + 24, cw, None, tr("Ready."),
                      tr("Write a few words whenever you like. A few today and a few tomorrow work as well as many at once."), small=True)
        lic = ui.donation[0]
        don = (tr("On · %s (%s)") % licence_said(lic) if ui.state.donating and lic in LIC else
               tr("Off · you can turn it on in Contribute"))
        sep(cr, k, PAD, y, cw)
        for ic, name, value in (("school", tr("Learning"), tr("Automatic, while the tablet charges")),
                                ("lock", tr("Your samples"), tr("Saved on this tablet")), ("volunteer_activism", tr("Contributing"), don)):
            icon(cr, ic, 22, PAD + 12, y + 30, k.ink)
            lbl(cr, k, name, PAD + 40, y + 22)
            PT.text(cr, value, k["row"], PAD + 170, y + 18, k.ink, maxw=cw - 170)
            y += 60
            sep(cr, k, PAD, y, cw)
        icon(cr, "draw", 18, PAD + 10, y + 26, k.soft)
        PT.text(cr, tr("Autograph, your handwriting as a font, gets better as you write."), k["sub"], PAD + 32, y + 16,
                k.soft, maxw=cw - 32)
    wizard_foot(cr, ui, hits, w, h)


def guest_step(cr, ui, hits, w, h, y):
    """a guest's Hello, the question asked of them, and 18 or older (spec 002 FR-019): it
    promises nothing a guest's session doesn't do, and says plainly what the owner can do"""
    k = ui.theme
    cw = w - 2 * PAD
    s = ui.wstep
    land = w > h
    name = ui.session.name or ""
    if s == "g-hello":
        y = page_head(cr, k, PAD, y, cw, None, tr("Hello, %s") % name, None if land else
                      tr("The tablet’s owner asked you to write a few words here. This is what happens to them."),
                      small=land)
        if not land:
            art = tr("This is %s’s session. What you write here is kept separate from the owner’s writing.") % name
            wt = 600 if k.sentence else 400
            _, th = PT.measure(cr, art, k["row"], weight=wt, maxw=cw - 110, wrap=True)
            ah = max(88, th + 40)
            soft_box(cr, k, PAD, y, cw, ah)
            icon(cr, "person", 44, PAD + 46, y + ah / 2, k.ink)
            PT.text(cr, art, k["row"], PAD + 92, y + (ah - th) / 2, k.ink, weight=wt, maxw=cw - 110, wrap=True)
            y += ah + 18
        icon_rows(cr, k, PAD, y, cw, [
            ("edit", tr("Write what it shows"), tr("A word or a short sentence at a time. Stop whenever you like: Finish, at the top, hands the tablet back to its owner.")),
            ("inventory_2", tr("Your samples stay separate"), tr("They are saved on this tablet, apart from the owner’s and everyone else’s.")),
            ("block", tr("The tablet doesn’t learn from them"), tr("Your writing isn’t used to teach the tablet to read anyone’s handwriting.")),
            ("visibility", tr("The owner can open them"), tr("There is no password. The tablet’s owner can open your session and samples without you, and delete them.")),
            ("volunteer_activism", tr("Contributing is your choice"), tr("Next you can choose whether to contribute your samples. It is off unless you turn it on."))])
    elif s == "g-age":
        y = page_head(cr, k, PAD, y, cw, None, tr("Are you 18 or older?"), tr("Please answer this yourself, before you choose a "
                      "licence."), small=land)
        sub = tr("Only an adult can agree to a licence for their handwriting.")
        _, th = PT.measure(cr, sub, k["sub"], maxw=cw - 100, wrap=True)
        bh = max(80, th + 52)
        card(cr, k, PAD, y, cw, bh, on=ui.adult)
        checkbox(cr, k, PAD + 18, y + (bh - 30) / 2, ui.adult, sz=30)
        PT.text(cr, tr("I am 18 or older"), k["row"], PAD + 64, y + 16, k.ink, weight=600, maxw=cw - 84)
        PT.text(cr, sub, k["sub"], PAD + 64, y + 42, k.soft, maxw=cw - 84, wrap=True)
        hits.add(PAD, y, cw, bh, ui.toggle_adult)
        y += bh + 18
        icon_rows(cr, k, PAD, y, cw, [
            ("visibility_off", tr("Your answer isn’t saved"), tr("It is asked once, here, and saved nowhere, not with your samples and not in a contribution.")),
            ("schedule", tr("Younger, or not sure?"), tr("Choose Not now. You can keep writing as before. Nothing of yours is contributed.")),
            ("volunteer_activism", tr("You can come back to it"), tr("Contribute asks this question again whenever you like."))])
    else:
        y = page_head(cr, k, PAD, y, cw, None, tr("Would you like to contribute your samples?"),
                      tr("The handwriting reader in GlassineOS is open source. It learns from handwriting that people choose to contribute. Only you can say yes for your samples."), small=True)
        y = holds_lists(cr, k, PAD, y, cw, never=GNEVER) + 14
        y = how_note(cr, k, PAD, y, cw, "outgoing_mail", tr("Nothing is sent automatically. Contributing saves a copy on the tablet. Finish, or Save as a file, puts it in one file in this tablet’s Documents, and the owner sends it to the project.")) + 18
        ui.share_in_foot = land or y + SHARE_H > h - WIZ_FOOT
        if ui.share_in_foot:
            return                       # the two answers are in the foot: turned, or no room above it
        bw = (cw - 14) / 2
        btn(cr, k, hits, PAD, y, tr("Not now"), ui.wizard_decline, icon_name="schedule", w=bw, h=60)
        btn(cr, k, hits, PAD + bw + 14, y, tr("Yes, I’d like to contribute"), lambda: ui.wizard_to("g-age"),
            icon_name="volunteer_activism", w=bw, h=60)
        PT.text(cr, tr("Either answer is fine. You can change it later in Contribute."), k["sub"], w / 2, y + 76, k.soft,
                align=1)


def holds_lists(cr, k, x, y, w, never=NEVER, holds=HOLDS):
    """what a contribution holds and what it never holds, side by side; -> the y below"""
    cw = (w - 14) / 2
    hs = []
    for head, items in ((tr("What a contribution holds"), holds), (tr("What it never holds"), never)):
        hh = 40
        for it in map(tr, items):
            hh += PT.measure(cr, it, k["sub"], maxw=cw - 52, wrap=True)[1] + 10
        hs.append(hh + 8)
    h = max(hs)
    for i, (head, items, ic) in enumerate(((tr("What a contribution holds"), holds, "check"),
                                          (tr("What it never holds"), never, "remove"))):
        bx = x + i * (cw + 14)
        card(cr, k, bx, y, cw, h)
        lbl(cr, k, head, bx + 12, y + 14)
        sep(cr, k, bx + 12, y + 34, cw - 24)
        yy = y + 44
        for it in map(tr, items):
            icon(cr, ic, 18, bx + 22, yy + 10, k.ink)
            _, th = PT.text(cr, it, k["sub"], bx + 40, yy, k.ink, maxw=cw - 52, wrap=True)
            yy += th + 10
    return y + h


def how_note(cr, k, x, y, w, ic, text):
    _, th = PT.measure(cr, text, k["sub"], maxw=w - 60, wrap=True)
    h = th + 28
    soft_box(cr, k, x, y, w, h)
    icon(cr, ic, 22, x + 24, y + 22, k.ink)
    PT.text(cr, text, k["sub"], x + 48, y + 14, k.ink, maxw=w - 60, wrap=True)
    return y + h


def licence_cards(cr, ui, hits, x, y, w, cur, pick):
    k = ui.theme
    for key, name, code, desc in LICENCES:
        on = cur == key
        name, desc = tr(name), tr(desc)
        _, th = PT.measure(cr, desc, k["sub"], maxw=w - 76, wrap=True)
        h = th + 54
        card(cr, k, x, y, w, h, on=on)
        radio(cr, k, x + 28, y + 28, on)
        nw, _ = PT.text(cr, name, k["row"], x + 52, y + 14, k.ink, weight=600)
        lbl(cr, k, code, x + 52 + nw + 10, y + 18, k.soft)
        PT.text(cr, desc, k["sub"], x + 52, y + 40, k.ink, maxw=w - 76, wrap=True)
        hits.add(x, y, w, h, lambda key=key: pick(key))
        y += h + 12
    PT.text(cr, tr("To pick the other licence later, erase your contribution in Contribute and start a new one."), k["sub"], x, y,
            k.soft, maxw=w, wrap=True)
    return y + 30


# ---------------------------------------------------------------- What to write


def sets_page(cr, ui, hits, w, h):
    k = ui.theme
    fill(cr, k, w, h)
    y = PG.body(cr, chrome(cr, ui, hits, w))
    g = ui.guest
    y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, tr("Write"), tr("What to write"),
                  tr("Choose what the prompts are made of. “What needs practice” mixes everything and favours the letters "
                  "you have written least") + ("." if g else tr(", or that it reads wrong most often.")), small=True,
                  keep_lead=True)
    cols = 2 if LAND[0] else 1
    cw = (w - 2 * PAD - 10 * (cols - 1)) / cols
    y0 = y
    sets = GSETS if g else SETS
    rh = 54 if g else 62
    for i, (name, desc, ic) in enumerate(sets):
        best = bool(ui.writer and ui.writer.best is not None)
        on = name == "best" if best else ui.state.set == name
        n = len(ui.writer.sets.get(name, [])) if ui.writer and name not in (P.AUTO,) else None
        x, y = PAD + (i % cols) * (cw + 10), y0 + (i // cols) * (rh + 4)
        if on:
            st = k["sel"]
            PT.box(cr, x, y, cw, rh, k["rowR"], bg=st["bg"], shadow=st["sh"])
            icon(cr, "check", 22, x + cw - 22, y + rh / 2, k.ink)
        icon(cr, ic, 22, x + 20, y + rh / 2, k.ink)
        label = tr(SET_NAMES[name]) + ("" if n is None or name != P.OWN else "  (%d)" % n)
        PT.text(cr, label, k["row"], x + 48, y + rh / 2 - 21, k.ink, maxw=cw - 100)
        PT.text(cr, tr(desc), k["sub"], x + 48, y + rh / 2 + 3, k.soft, maxw=cw - 100)
        hits.add(x, y, cw, rh, lambda name=name: ui.choose_set(name))
    y = y0 + ((len(sets) + cols - 1) // cols) * (rh + 4)
    if g:                                # what a guest's session doesn't have, said once
        how_note(cr, k, PAD, y + 6, w - 2 * PAD, "info", tr("Learning, the font, neatening and the word list belong to the owner, not to guests."))
        PG.foot(cr, h - 30 - BTN_H)
        btn(cr, k, hits, PAD, h - 20 - BTN_H, tr("Back"), ui.close_sets, icon_name="arrow_back")
        return
    path = P.own_words_path(ui.state.lang)
    home = os.path.expanduser("~")
    path = "~" + path[len(home):] if path.startswith(home + "/") else path
    PT.text(cr, tr("Your own words are in %s, one per line.") % path, k["sub"], PAD, y + 10, k.soft,
            maxw=w - 2 * PAD, wrap=True)
    PG.foot(cr, h - 30 - BTN_H)
    btn(cr, k, hits, PAD, h - 20 - BTN_H, tr("Back"), ui.close_sets, icon_name="arrow_back")


def lang_page(cr, ui, hits, w, h):
    """the language of the prompts (FR-027): one row per language the app has prompts for, the one in
    use marked, what the tablet does with it, and how many samples are in it"""
    k = ui.theme
    fill(cr, k, w, h)
    y = PG.body(cr, chrome(cr, ui, hits, w))
    y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, tr("Write"), tr("Language of the prompts"),
                  tr("The language you write in. Each sample is saved with the language of its prompt."), small=True,
                  keep_lead=True)
    rh = 76
    for lang in ui.lang_list:
        on = P.same_lang(lang, ui.state.lang)
        n = ui.lang_counts.get(lang, 0)
        read = ui.readers.get(lang, True)
        desc = (tr("Read by this tablet") if read else tr("No reading yet. Your writing is saved")) + \
            " · " + P_(n, "%d sample", "%d samples") % n
        if on:
            st = k["sel"]
            PT.box(cr, PAD, y, w - 2 * PAD, rh, k["rowR"], bg=st["bg"], shadow=st["sh"])
            icon(cr, "check", 22, w - PAD - 22, y + rh / 2, k.ink)
        icon(cr, "translate", 22, PAD + 20, y + rh / 2, k.ink)
        PT.text(cr, P.native(lang), k["row"], PAD + 48, y + rh / 2 - 21, k.ink, maxw=w - 2 * PAD - 100)
        PT.text(cr, desc, k["sub"], PAD + 48, y + rh / 2 + 3, k.soft, maxw=w - 2 * PAD - 100)
        hits.add(PAD, y, w - 2 * PAD, rh, lambda lang=lang: ui.choose_lang(lang))
        y += rh + 4
    how_note(cr, k, PAD, y + 10, w - 2 * PAD, "info", tr("Each language has its own prompts, rounds and coverage. Switching back picks up where you left off. What you write trains the reader for that language."))
    PG.foot(cr, h - 30 - BTN_H)
    btn(cr, k, hits, PAD, h - 20 - BTN_H, tr("Back"), ui.close_lang, icon_name="arrow_back")


# ---------------------------------------------------------------- Samples


def grid_cols(w):
    return 4 if w > 900 else 3


def tile_when(ui, sid, t, sel=None):
    """a tile's footer: when it was written, and its language when the samples are in more than one"""
    if sel is False:
        return tr("Left out")
    lang = ui.sample_lang.get(sid)
    many = len({v for v in ui.sample_lang.values()}) > 1
    return when(t) + (" · " + lang.upper() if lang and many else "")


def sample_tile(cr, ui, hits, x, y, tw, th, sid, t, text, fn, mark=None, sel=None):
    """one sample in a grid: its ink (once fetched), when, the donation's mark or a checkbox"""
    k = ui.theme
    on = sel is None or sel
    PT.box(cr, x, y, tw, th, k["cellR"] if not k.sentence else "10px", bg=k.sheet if on else k.paper,
           shadow=k["cardFlat"] if on else "inset 0 0 0 1px " + k.rule)
    foot = 26
    smp = ui.inks.get(sid)
    if smp and smp.get("strokes"):
        draw_ink(cr, k, smp["strokes"], x + 10, y + 8, tw - 20, th - foot - 16, 1.6)
    else:
        PT.text(cr, text, k["row"], x + 10, y + 12, k.soft, maxw=tw - 20)
    PT.fill(cr, x + 1.5, y + th - foot - 1.5, tw - 3, foot, k.paper)
    PT.rule(cr, x, y + th - foot - 2, tw, "1px solid " + k.ink)
    PT.text(cr, tile_when(ui, sid, t, sel), k["sub"], x + 10, y + th - foot + 3, k.ink if on else k.soft,
            maxw=tw - 44)
    if sel is not None:
        checkbox(cr, k, x + tw - 30, y + th - foot + 1, sel, sz=20)
    elif mark:
        icon(cr, "volunteer_activism", 18, x + tw - 18, y + th - foot / 2 - 2, k.ink)
    hits.add(x, y, tw, th, fn)


def pager(cr, ui, hits, x, y, page, pages, go):
    k = ui.theme
    btn(cr, k, hits, x, y, "", (lambda: go(-1)) if page > 0 else None, icon_name="chevron_left", w=BTN_H)
    lw, _ = PT.text(cr, tr("Page %d of %d") % (page + 1, pages), k["mono"], x + BTN_H + 12, y + 16, k.ink)
    btn(cr, k, hits, x + BTN_H + 24 + lw, y, "", (lambda: go(1)) if page < pages - 1 else None,
        icon_name="chevron_right", w=BTN_H)


def view(ui, w, h):
    """what a page split in several shows: a change of it starts at its first page"""
    sh = ui.sheet or {}
    return (ui.page, ui.tab, ui.wstep if ui.page == "wizard" else None, ui.sets_open, ui.best,
            ui.detail[0] if ui.detail else None, sh.get("char"), sh.get("seg"), bool(sh.get("open")), ui.lang_open,
            sh.get("vlist") is not None, ui.reviewing, ui.picking_licence, ui.gflow, round(w), round(h))


def paged(cr, ui, hits, w, h, name, draw):
    """draw(cr, hits) paints region name (w x h); its body (paging.body to paging.foot)
    split into pages when it doesn't fit, shown one at a time with the pager above the foot
    -> what draw returns"""
    p = PG.plan(draw, w, h)
    if p == PG.TIGHT:
        PG._tight[0] = True
        try:
            p = PG.plan(draw, w, h)
            if not isinstance(p, PG.Plan):
                return draw(cr, hits)
            return _paged(cr, ui, hits, w, h, name, draw, p)
        finally:
            PG._tight[0] = False
    if p is None:
        return draw(cr, hits)
    return _paged(cr, ui, hits, w, h, name, draw, p)


def _paged(cr, ui, hits, w, h, name, draw, p):
    n = len(p.slices)
    v = view(ui, w, h)
    at = ui.flow.get(name)
    k = min(at[1], n - 1) if at and at[0] == v else 0
    ui.flow[name] = (v, k, n)
    out = PG.draw_page(cr, hits, h, p, k, draw)

    def go(d):
        ui.flow[name] = (v, max(0, min(n - 1, k + d)), n)
        ui.redraw()
    pager(cr, ui, hits, PAD if p.px is None else p.px, p.ft - PG.ROW + PG.GAP, k, n, go)
    return out


def sub_head(cr, ui, hits, w, y, title, lead):
    """the head of a page beneath a tab (Samples, Coverage): no eyebrow, the title with the way
    back beside it (to Learn; a guest's Samples to Contribute), the lead (dropped when the
    tablet is turned) -> the y below"""
    k = ui.theme
    back = tr("Contribute") if ui.guest else tr("Learn")
    bw = btn_w(cr, k, back, "arrow_back")
    tw = w - 2 * PAD - bw - 14
    _, th = PT.measure(cr, title, k["displayS"], maxw=tw, wrap=True)
    y += 18
    PT.text(cr, title, k["displayS"], PAD, y + max(0, (BTN_H - th) / 2), k.ink, maxw=tw, wrap=True,
            ls=PT.ls_em(k["displayLs"]))
    btn(cr, k, hits, w - PAD - bw, y + max(0, (th - BTN_H) / 2), back, lambda: ui.go("donate" if ui.guest else "learn"),
        icon_name="arrow_back", w=bw)
    y += max(th, BTN_H) + 8
    if lead and not LAND[0]:
        _, lh = PT.text(cr, lead, k["lead"], PAD, y, k.soft, maxw=w - 2 * PAD, wrap=True)
        y += lh + 4
    return y + 14


def samples_page(cr, ui, hits, w, h):
    k = ui.theme
    fill(cr, k, w, h)
    y = chrome(cr, ui, hits, w)
    if ui.detail:
        return sample_detail(cr, ui, hits, w, h, y)
    rows = list(reversed(ui.samples))
    n = len(rows)
    y = sub_head(cr, ui, hits, w, y, P_(n, "%d sample", "%d samples") % n,
                 (tr("Everything you have written here, newest first. Tap one to look at it or delete it.") +
                  (tr(" Export takes a copy of them with you, as one file.") if ui.guest else "")) if n else
                 tr("Nothing written yet. Tap Write to see the first prompt."))
    y = PG.body(cr, y)
    cols = grid_cols(w)
    gap = 10
    tw = (w - 2 * PAD - gap * (cols - 1)) / cols
    th = 82
    per_col = max(1, int((h - y - 100 - (0 if ui.guest else 30)) // (th + gap)))
    per = cols * per_col
    pages = max(1, (n + per - 1) // per)
    ui.sp = min(ui.sp, pages - 1)
    shown = rows[ui.sp * per:(ui.sp + 1) * per]
    ui.want_inks([r[0] for r in shown])
    for i, (sid, t, text) in enumerate(shown):
        sample_tile(cr, ui, hits, PAD + (i % cols) * (tw + gap), y + (i // cols) * (th + gap), tw, th, sid, t, text,
                    lambda sid=sid: ui.open_sample(sid), mark=sid in ui.donated)
    by = h - 20 - BTN_H
    PG.foot(cr, by - (10 if ui.guest else 40) - (30 if ui.msg else 0))
    if pages > 1:
        pager(cr, ui, hits, PAD, by, ui.sp, pages, ui.samples_page)
    # a guest store takes no import; the owner's Erase all and Export are the owner's samples
    # alone (spec 002 FR-024)
    btns_right(cr, k, hits, w - PAD, by, ([] if ui.guest else [(tr("Import"), ui.import_latest, False)]) + [
        (tr("Export"), ui.export if n else None, False), (tr("Erase all"), ui.ask_erase_all if n else None, False)])
    if ui.guest:
        msg_line(cr, ui, by - 30, w)
        return
    icon(cr, "group", 20, PAD + 10, by - 22, k.soft)
    PT.text(cr, tr("Only your samples. Other writers’ samples are kept separate."), k["sub"], PAD + 30, by - 32,
            k.soft, maxw=w - 2 * PAD - 30)
    msg_line(cr, ui, by - 62, w)


def orientation(a):
    rot = (a or {}).get("orientation", 0)
    return {0: tr("upright"), 90: tr("turned to the right"), 180: tr("upside down"), 270: tr("turned to the left")}.get(rot, tr("upright"))


def sample_detail(cr, ui, hits, w, h, y):
    k = ui.theme
    sid, smp = ui.detail
    t = next((r[1] for r in ui.samples if r[0] == sid), None)
    y = PG.body(cr, y) + 16
    ph = 260 if h > 800 else 200
    PT.box(cr, PAD, y, w - 2 * PAD, ph, PAPER_R, bg=k.paper, shadow=k.edge(k.ink))
    draw_ink(cr, k, smp.get("strokes", []), PAD + 24, y + 20, w - 2 * PAD - 48, ph - 40, 2.6)
    y += ph + 14
    rd = smp.get("reading") or []
    read = tr("“%s”") % rd[0]["text"] if rd else tr("Nothing")
    don = sid in ui.donated
    lang = smp.get("lang") or ui.sample_lang.get(sid) or ""
    if not rd and lang and not ui.readers.get(P.base_lang(lang), True):
        read = tr("Nothing: no %s reader yet") % M.lang_name(lang)
    rows = [(tr("Written for"), tr("“%s”") % smp.get("text", ""), None),
            (tr("In"), M.lang_name(lang) if lang else "", None),
            (tr("The tablet read"), read, None),
            (tr("Written"), "%s, %s" % (when(t) if t else "", orientation(smp.get("area"))), None)]
    if smp.get("written"):
        rows.append((tr("Written as"), {"careful": tr("A careful sample"), "quick": tr("A quick sample")}[smp["written"]], None))
    add = None
    if not don and ui.donation[0] and ui.state.donating:
        add = (tr("Add"), lambda: ui.donate_one(sid))
    rows.append((tr("Contribution"), tr("In your contribution") if don else tr("Not in your contribution"), add))
    sep(cr, k, PAD, y, w - 2 * PAD, strong=True)
    for name, value, b in rows:
        lbl(cr, k, name, PAD, y + 20)
        PT.text(cr, value, k["row"], PAD + 160, y + 16, k.ink, maxw=w - 2 * PAD - 260)
        if b:
            btn(cr, k, hits, w - PAD - btn_w(cr, k, b[0]), y + 4, b[0], b[1], h=40)
        y += 54
        sep(cr, k, PAD, y, w - 2 * PAD)
    by = h - 20 - BTN_H
    ends(cr, ui, by)
    if ui.asking_delete:
        PG.over(cr)
        text = (tr("It is deleted from your samples and your contribution for good.") if don else
                tr("It is deleted from your samples for good."))
        if not ui.guest:
            text += tr(" What the tablet already learned from it stays until it learns again.")
        _, th = PT.measure(cr, text, k["sub"], maxw=w - 2 * PAD - 40, wrap=True)
        nh = 20 + 30 + th + 16 + BTN_H + 16
        ny = h - 14 - nh
        hits.add(0, 0, w, h, lambda: None)
        PT.box(cr, PAD, ny, w - 2 * PAD, nh, k["cardR"], bg=k.paper, shadow=k["dialogSh"])
        PT.text(cr, tr("Delete this sample?"), k["row"], PAD + 20, ny + 20, k.ink, weight=600)
        PT.text(cr, text, k["sub"], PAD + 20, ny + 50, k.ink, maxw=w - 2 * PAD - 40, wrap=True)
        btns_right(cr, k, hits, w - PAD - 16, ny + nh - 16 - BTN_H,
                   [(tr("Keep it"), ui.keep_sample, False), (tr("Delete"), lambda: ui.delete_sample(sid), True)])
        return
    btn(cr, k, hits, PAD, by, tr("All samples"), ui.close_sample, icon_name="arrow_back")
    bw = btn_w(cr, k, tr("Delete"), "delete")
    btn(cr, k, hits, w - PAD - bw, by, tr("Delete"), ui.ask_delete, icon_name="delete", w=bw)
    msg_line(cr, ui, by - 30, w)


# ---------------------------------------------------------------- Coverage


GROUPS = ((N_("Small letters"), "abcdefghijklmnopqrstuvwxyz"), (N_("Capitals"), "ABCDEFGHIJKLMNOPQRSTUVWXYZ"),
          (N_("Digits and marks"), "0123456789.,?!:;’-()\"&@/+#%_=$"))
# what a language adds to them (its own letters and marks); nothing for English
EXTRA = {"de": ((N_("Small letters"), "äöüß"), (N_("Capitals"), "ÄÖÜ"), (N_("Digits and marks"), "„“‚‘»«€"))}


def groups(lang):
    add = dict(EXTRA.get(P.base_lang(lang), ()))
    return tuple((name, chars + add.get(name, "")) for name, chars in GROUPS)
FEW = 5                                  # fewer than this: "a few" (shaded)
WRONG = 0.3                              # read wrong this often (with 3 or more samples): the dot


def coverage_page(cr, ui, hits, w, h):
    k = ui.theme
    fill(cr, k, w, h)
    y = chrome(cr, ui, hits, w)
    unread = ui.unread()
    # (the English lead and title as they were: the German one is no longer than it)
    y = sub_head(cr, ui, hits, w, y, tr("How much you have written of each character"),
                 tr("The number is how many of your %s samples have it. Shaded ones need more. Nothing is read yet, so there are no dots.")
                 % M.lang_name(ui.state.lang) if unread else
                 tr("The number is how many samples you have of it. Shaded ones need more. A dot marks letters it often reads wrong."))
    y = PG.body(cr, y)
    cov = ui.writer.cov if ui.writer else P.Coverage()
    cols = 26 if w > 900 else 13
    gap = 5
    cw = (w - 2 * PAD - gap * (cols - 1)) / cols
    ch = 52 if w > 900 else 58
    for name, chars in groups(ui.state.lang):
        lbl(cr, k, tr(name), PAD, y)
        y += 22
        for i, c in enumerate(chars):
            cell(cr, k, PAD + (i % cols) * (cw + gap), y + (i // cols) * (ch + gap), cw, ch, c,
                 cov.count(c if c != "’" else "'") + (cov.count(c) if c == "’" else 0),
                 cov.chars.get(c, (0, 0)))
        y += ((len(chars) + cols - 1) // cols) * (ch + gap) + 12
    by = h - 20 - BTN_H
    PG.foot(cr, by - 20)
    sep(cr, k, PAD, by - 14, w - 2 * PAD)
    x = PAD
    for kind, label in (("plenty", tr("Plenty")), ("few", tr("A few")), ("none", tr("None yet")), ("wrong", tr("Often read wrong")))[
            :3 if unread else 4]:
        cell(cr, k, x, by + 10, 26, 28, "a", {"plenty": 9, "few": 2, "none": 0, "wrong": 9}[kind],
             (9, 9) if kind == "wrong" else (0, 0), small=True)
        tw, _ = PT.text(cr, label, k["sub"], x + 34, by + 15, k.ink)
        x += 34 + tw + 18
    pw = btn_w(cr, k, tr("Practise these"))
    btn(cr, k, hits, w - PAD - pw, by, tr("Practise these"), ui.practise, pri=True, w=pw)


def cell(cr, k, x, y, w, h, c, n, stats, small=False):
    wrong = stats[0] >= 3 and stats[1] / max(stats[0], 1) >= WRONG
    if n == 0:
        PT.box(cr, x, y, w, h, k["cellR"], bg=k.paper, shadow=k.edge(k.soft))
    else:
        PT.box(cr, x, y, w, h, k["cellR"], bg=k.hi if n < FEW else k.paper, shadow="inset 0 0 0 1px " + k.rule)
    if small:
        PT.text(cr, c, k["sub"], x + w / 2, y + 4, k.ink, align=1)
    else:
        PT.text(cr, c, k["cellF"], x + w / 2, y + 7, k.ink, align=1)
        PT.text(cr, str(n), k["mono"], x + w / 2, y + h - 20, k.soft, align=1)
    if wrong:
        cr.save()
        cr.set_source_rgba(*PT.color(k.ink))
        cr.arc(x + w - 6, y + 6, 3, 0, 6.2832)
        cr.fill()
        cr.restore()


# ---------------------------------------------------------------- Learn


def learn_state(ui):
    """few, waiting, running, better, kept, nothing (what the Learn page says)"""
    if ui.unread():
        return "unread"
    if ui.adapting:
        return "running"
    if ui.result and ui.result[0] == "result":
        return "better" if ui.result[1][0] == "kept" else "kept"
    pl = ui.plan or {}
    if pl and (pl.get("train", 0) < pl.get("min_train", 0) or pl.get("held", 0) < pl.get("min_held", 0)) \
            and not ui.adapts.get("current"):
        return "few"
    if ui.fresh > 0:
        return "waiting"
    if ui.adapts.get("current"):
        return "better"
    return "few"


def learn_page(cr, ui, hits, w, h):
    k = ui.theme
    fill(cr, k, w, h)
    y = PG.body(cr, chrome(cr, ui, hits, w))
    y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, tr("Learn"), tr("How learning is going"), None, small=True, land_hide=True)
    st = learn_state(ui)
    today, total = ui.counts
    sep(cr, k, PAD, y - 6, w - 2 * PAD, strong=True)
    cw = (w - 2 * PAD) / 3
    cols3 = ((today, tr("today")), (total, tr("in all")), (ui.fresh, tr("new since the last time it learned")))
    if st == "unread":                   # nothing is learned from it: no count of what is new
        cols3, cw = cols3[:2], (w - 2 * PAD) / 2
    for i, (n, label) in enumerate(cols3):
        x = PAD + i * cw
        if i:
            PT.rule(cr, x, y - 6, 0, k["sep"]) if False else None
            cr.save()
            cr.set_source_rgba(*PT.color(k.rule))
            cr.set_line_width(1)
            cr.move_to(x + .5, y - 6)
            cr.line_to(x + .5, y + 58)
            cr.stroke()
            cr.restore()
        PT.text(cr, str(n), k["num"], x + 12, y + 6, k.ink)
        PT.text(cr, label, k["sub"], x + 12, y + 40, k.soft, maxw=cw - 20)
    y += 64
    sep(cr, k, PAD, y, w - 2 * PAD)
    y += 14
    pl = ui.plan or {"train": 0, "held": 0, "new": 0, "min_train": 40, "min_held": 10, "charging": False}
    cur, prev = ui.adapts.get("current"), ui.adapts.get("previous")
    need = ui.need()
    rows, foot, btns, barv = [], "", [], None
    if st == "unread":
        name = M.lang_name(ui.state.lang)
        ic, title = "info", tr("Waiting for a %s reader") % name
        text = (tr("This tablet has no %s reader yet. Your %s writing is saved, but nothing is learned from it until one is installed. Then your saved samples count.") % (name, name))
    elif st == "few":
        ic, title = "edit_note", tr("Keep writing")
        have = pl["train"] + pl["held"] if ui.plan else total       # what the reader learns from, of all its languages
        text = tr("Learning starts at about %d samples. You need %d more.") % (need, max(0, need - have))
        barv = (10, min(10, have * 10 // max(need, 1)), tr("%d of about %d") % (have, need))
        btns = [(tr("Write more"), lambda: ui.go("write"), True)]
    elif st == "waiting":
        ic = "battery_charging_full"
        title = P_(ui.fresh, "Ready to learn from %d new sample", "Ready to learn from %d new samples") % ui.fresh
        text = (tr("It starts by itself the next time the tablet charges. You don’t need to do anything.") if
                not ui.waiting_charge else tr("It starts as soon as you plug in the charger."))
        foot = tr("Learn now starts as soon as you plug in the charger.")
        btns = [(tr("Learn now"), ui.adapt if ui.learning and not ui.waiting_charge else None, True)]
    elif st == "running":
        ic, title = "school", tr("Learning from your handwriting")
        text = tr("From %d of your samples. %d others are held back to check the result. You can keep using the tablet.") % (ui.adapt_plan[0], ui.adapt_plan[1]) if ui.adapt_plan else \
            tr("You can keep using the tablet.")
        if ui.adapt_round:
            barv = (ui.adapt_round[1], ui.adapt_round[0], tr("Round %d of %d") % ui.adapt_round)
        foot = tr("If you unplug the charger, it stops and tries again later.")
    elif st == "better":
        ic, title = "check_circle", tr("It reads you better now")
        b, a = (ui.result[1][1], ui.result[1][2]) if ui.result else (cur["before"], cur["after"])
        text = tr("On the samples held back for checking, it used to misread %d letters in 100. Now it misreads %d. It uses the new version from now on.") % (per100(b), per100(a))
    else:
        ic, title = "info", tr("Nothing changed")
        b, a = ui.result[1][1], ui.result[1][2]
        text = tr("The new version didn’t read you better (%d letters in 100 misread before, %d with the new version), so the old one stays. More samples usually help.") % (per100(b), per100(a))
        btns = [(tr("Write more"), lambda: ui.go("write"), True)]
    if ui.result and ui.result[0] == "skip" and st in ("waiting", "few"):
        text += " " + {"unplugged": tr("The last try stopped because the charger was unplugged."), "charging":
                       tr("The tablet isn’t charging."), "learning": tr("Learning is off in Settings.")}.get(
            (ui.result[1] or [""])[0], "")
    if not ui.learning:
        text = tr("Learning is off in Settings. Nothing is learned or saved.")
    tw = w - 2 * PAD - 70
    _, t1 = PT.measure(cr, title, k["row"], maxw=tw, wrap=True)
    _, t2 = PT.measure(cr, text, k["row"], maxw=tw, wrap=True)
    bh = 18 + t1 + 4 + t2 + (40 if barv else 0) + 18
    note(cr, k, PAD, y, w - 2 * PAD, bh)
    icon(cr, ic, 26, PAD + 30, y + 30, k.ink)
    PT.text(cr, title, k["row"], PAD + 56, y + 18, k.ink, weight=600, maxw=tw, wrap=True)
    PT.text(cr, text, k["row"], PAD + 56, y + 22 + t1, k.ink, maxw=tw, wrap=True)
    if barv:
        bar(cr, k, PAD + 56, y + 30 + t1 + t2, tw, barv[0], barv[1])
        PT.text(cr, barv[2], k["mono"], PAD + 56, y + 46 + t1 + t2, k.ink)
    y += bh + 14
    if st == "unread":
        r1 = ("public", tr("What reads it"), tr("Nothing yet. You can install a %s model under Models.") % M.lang_name(ui.state.lang))
    elif cur:
        r1 = ("person", tr("What it uses now"), (tr("What it learned %s, until this finishes") if st == "running" else
                                             tr("What it learned from your handwriting, %s")) % weekday(cur["time"]))
    else:
        r1 = ("public", tr("What it uses now"), tr("What it knows from other people’s handwriting. Nothing learned from yours yet."))
    rows = [r1]
    if prev and st != "running":
        rows.append(("history", tr("The earlier version"), tr("Saved in case you want to go back")))
        btns = [(tr("Go back to the earlier version"), ui.ask_revert, False)] + btns
    y = icon_rows(cr, k, PAD, y, w - 2 * PAD, rows, pad=10) + 14
    # the pages beneath Learn, side by side
    n = len(ui.samples)
    links = (("grid_view", tr("Samples"), tr("%d, newest first. Look at one, delete or export them") % n if n else
              tr("Nothing written yet"), lambda: ui.go("samples")),
             ("abc", tr("Coverage"), tr("How much you have written of each character"), lambda: ui.go("coverage")))
    # and which model reads and neatens (spec 006): beside them when turned, else below them
    models = ("deployed_code", tr("Models"), tr("The built-in models, or one you installed"), lambda: ui.go("models"))
    if LAND[0]:
        links += (models,)
    lw = (w - 2 * PAD - 14 * (len(links) - 1)) / len(links)
    lh = max(chevron_h(cr, k, lw, sub) for _, _, sub, _ in links)
    for i, (ic, name, sub, fn) in enumerate(links):
        chevron_row(cr, k, hits, PAD + i * (lw + 14), y, lw, ic, name, sub, fn, min_h=lh)
    if not LAND[0]:
        chevron_row(cr, k, hits, PAD, y + lh + 14, w - 2 * PAD, *models)
    by = h - 20 - BTN_H
    ends(cr, ui, by)
    x = btns_right(cr, k, hits, w - PAD, by, btns) if btns else w - PAD
    if foot:
        PT.text(cr, foot, k["sub"], PAD, by + 15, k.soft, maxw=x - PAD - 10)
    msg_line(cr, ui, by - 30, w)


# ---------------------------------------------------------------- Autograph


def font_page(cr, ui, hits, w, h):
    """the Autograph tab: the font page, or Which one is nicer? opened from it"""
    fill(cr, ui.theme, w, h)
    if ui.best == "pick":
        return best_pick(cr, ui, hits, w, h)
    if ui.best == "spot":
        return best_spot(cr, ui, hits, w, h)
    if ui.best == "gen":
        return best_gen(cr, ui, hits, w, h)
    return best_font(cr, ui, hits, w, h)


def best_pick(cr, ui, hits, w, h):
    """two of the person's own versions of one character, ink only, large"""
    k = ui.theme
    y = PG.body(cr, chrome(cr, ui, hits, w))
    y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, tr("Autograph"), tr("Which one is nicer?"),
                  tr("Tap the one you like better.") if ui.pick else None, small=True)
    pk = ui.pick
    by = h - 20 - BTN_H
    if not pk:
        PT.text(cr, tr("Looking for two versions…") if ui.pick_loading else
                tr("Not enough to choose from yet. Write a few more words and two versions of the same letter will show up here."), k["row"], PAD, y, k.soft, maxw=w - 2 * PAD, wrap=True)
        PG.foot(cr, by - 10)
        btn(cr, k, hits, PAD, by, tr("Back"), ui.open_best, icon_name="arrow_back")
        return
    gap = 16
    land = w > h
    tw = (w - 2 * PAD - gap) / 2
    th = by - 20 - y
    for i, side in enumerate(("a", "b")):
        x = PAD + i * (tw + gap)
        on = pk.get("chosen") == i
        PT.box(cr, x, y, tw, th, k["cardR"], bg=k.paper, shadow=k["cardOnSh"] if on else k["cardFlat"])
        st = pk[side][1]
        guide = y + th * 0.6
        cr.save()
        cr.set_source_rgba(*PT.color(k.rule))
        cr.set_dash([3, 3])
        cr.move_to(x + 16, guide)
        cr.line_to(x + tw - 16, guide)
        cr.stroke()
        cr.restore()
        box = min(tw - 60, th * 0.5 if not land else th * 0.6)
        draw_ink(cr, k, st, x + (tw - box) / 2, y + th * 0.6 - box * 0.8, box, box, 4.0, align="center")
        if on:
            icon(cr, "check_circle", 30, x + tw - 28, y + 28, k.ink)
        hits.add(x, y, tw, th, lambda i=i: ui.choose_pick(i))
    PG.foot(cr, by - 10)
    btns_right(cr, k, hits, w - PAD, by, [(tr("Both fine"), ui.next_pick, False), (tr("Skip"), ui.next_pick, False)])


# ---------------------------------------------------------------- Which one did you write? (spec 009)

SPOT_INK = 4.0                  # the pen's width in both cards (3 for a sentence): one rule for both inks
SPOT_LEAD = N_("One is yours, one is the tablet’s imitation of your writing. Tap the one you wrote.")
SPOT_NONE = (N_("A pair set is a folder of pairs: each pair is one text written twice, once by you and once as the "
             "tablet’s imitation of your hand. It is made on a computer, from your own writing, and copied onto this "
             "tablet. Without one there is nothing to show here."))
SPOT_MEANING = (N_("About half means the imitation can’t be told from your own hand; nearly all means it can. Twelve "
                "pairs are only a hint; many rounds are a measure. Nothing here teaches the tablet anything."))


def spot_controls(ui):
    """the labels of the pair screen's controls in the order they are read: nothing in them says which
    ink is the person's (FR-019)"""
    sp = ui.spot or {}
    if sp.get("phase") != "round":
        return []
    return [tr("Left"), tr("Right"), tr("Can’t tell"), tr("Undo"), tr("Stop")]


def spot_card(cr, k, x, y, w, h, strokes, kind):
    """one ink on its card: the same box, the same guide, the same pen for either (FR-004)"""
    PT.box(cr, x, y, w, h, k["cardR"], bg=k.paper, shadow=k["cardFlat"])
    if kind != "sentence":
        baseline(cr, k, x + 16, x + w - 16, y + h * 0.6)
    pad = 24
    if kind == "sentence":
        top, bh = y + pad, h - 2 * pad
    else:                       # on the guide line, as Which one is nicer? places a character
        bh = h * 0.5
        top = y + h * 0.6 - bh * 0.8
    lay = SP.layout_ink(strokes, kind, w - 2 * pad, bh)
    cr.save()
    cr.set_source_rgba(*PT.color(k.pen))
    cr.set_line_width(3.0 if kind == "sentence" else SPOT_INK)
    cr.set_line_cap(1)
    cr.set_line_join(1)
    for st in lay:
        cr.move_to(x + pad + st[0][0], top + st[0][1])
        for px, py in st[1:]:
            cr.line_to(x + pad + px, top + py)
        if len(st) == 1:
            cr.rel_line_to(0.1, 0)
        cr.stroke()
    cr.restore()


def spot_made(t):
    """2026-11-29 -> 29 November"""
    try:
        d = time.strptime(t, "%Y-%m-%d")
    except ValueError:
        return t
    return date(C_("day and month", "%-d %B"), d)


def spot_home(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def spot_note(cr, k, x, y, w, ic, title, text):
    """a calm card with an icon, a title and a text -> its height"""
    tw = w - 40 - 52
    _, h1 = PT.measure(cr, title, k["row"], maxw=tw, wrap=True)
    _, h2 = PT.measure(cr, text, k["row"], maxw=tw, wrap=True)
    nh = 18 + h1 + 8 + h2 + 18
    note(cr, k, x, y, w, nh)
    icon(cr, ic, 30, x + 20 + 15, y + 18 + 15, k.ink)
    PT.text(cr, title, k["row"], x + 72, y + 18, k.ink, weight=600, maxw=tw, wrap=True)
    PT.text(cr, text, k["row"], x + 72, y + 18 + h1 + 8, k.ink, maxw=tw, wrap=True)
    return nh


def spot_info(cr, k, x, y, w, text):
    """a shaded line with the info icon -> its height"""
    tw = w - 32 - 36
    _, th = PT.measure(cr, text, k["sub"], maxw=tw, wrap=True)
    nh = 12 + th + 12
    soft_box(cr, k, x, y, w, nh)
    icon(cr, "info", 22, x + 16 + 11, y + 12 + 11, k.ink)
    PT.text(cr, text, k["sub"], x + 16 + 36, y + 12, k.ink, maxw=tw, wrap=True)
    return nh


def best_spot(cr, ui, hits, w, h):
    """Which one did you write?: the pair, the result of a round, or the page with no usable set"""
    k = ui.theme
    sp = ui.spot or {"phase": "load"}
    ph = sp["phase"]
    y = PG.body(cr, chrome(cr, ui, hits, w))
    y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, tr("Autograph"), tr("Your round") if ph == "result" else
                  tr("Which one did you write?"), tr(SPOT_LEAD) if ph == "round" else None, small=True)
    by = h - 20 - BTN_H
    cw = w - 2 * PAD
    if ph == "round":
        return spot_pair(cr, ui, hits, w, h, y, by, sp)
    if ph == "result":
        return spot_result(cr, ui, hits, w, h, y, by, sp)
    if ph == "load":
        PT.text(cr, tr("Looking for pair sets…"), k["row"], PAD, y, k.soft, maxw=cw, wrap=True)
        PG.foot(cr, by - 10)
        btn(cr, k, hits, PAD, by, tr("Back"), ui.open_best, icon_name="arrow_back")
        return
    y += spot_note(cr, k, PAD, y, cw, "folder", tr("No pair set on this tablet"), tr(SPOT_NONE)) + 16
    for u in sp.get("unused") or []:
        sep(cr, k, PAD, y, cw)
        icon(cr, "info", 22, PAD + 13, y + 28, k.ink)
        PT.text(cr, u["label"], k["row"], PAD + 40, y + 8, k.ink, maxw=cw - 40)
        _, th = PT.text(cr, tr("Not used: %s") % tr(u["reason"]), k["sub"], PAD + 40, y + 34, k.soft, maxw=cw - 40, wrap=True)
        y += max(56, 34 + th + 8)
    if sp.get("unused"):
        sep(cr, k, PAD, y, cw)
        y += 16
    spot_info(cr, k, PAD, y, cw, tr("Put the folder in %s, the pair set folder of this app. This page checks it every time you open it. Nothing in it leaves the tablet.") % spot_home(SP.sets_dir()))
    PG.foot(cr, by - 10)
    btn(cr, k, hits, w - PAD - btn_w(cr, k, tr("Back"), "arrow_back"), by, tr("Back"), ui.open_best, icon_name="arrow_back")


def spot_pair(cr, ui, hits, w, h, y, by, sp):
    """the two inks side by side on cards, Left and Right; below them how far the round is and Undo,
    Stop and Can’t tell. Only the inks are drawn, never which one is the person's (FR-010)"""
    k = ui.theme
    rd = sp["round"]
    it = rd.current()
    gap = 20
    tw = (w - 2 * PAD - gap) / 2
    th = by - 20 - y
    if it:
        for i, side in enumerate(("left", "right")):
            x = PAD + i * (tw + gap)
            spot_card(cr, k, x, y, tw, th, it[side], it["kind"])
            hits.add(x, y, tw, th, getattr(ui, "spot_answer_" + side))
    PG.foot(cr, by - 10)
    PT.text(cr, tr("%d of %d") % (min(rd.at, rd.n), rd.n), k["sub"], PAD, by + 15, k.soft)
    btns_right(cr, k, hits, w - PAD, by, [(tr("Undo"), ui.spot_undo if rd.made else None, False), (tr("Stop"), ui.spot_stop, False),
                                          (tr("Can’t tell"), ui.spot_cant, False)])
    msg_line(cr, ui, by - 60, w)


def spot_kind_line(c):
    d = c["own"] + c["imitation"]
    t = tr("%d of %d own") % (c["own"], d) if d else tr("none decided")
    return t + (tr(" · %d couldn’t tell") % c["cant"] if c["cant"] else "")


def spot_result(cr, ui, hits, w, h, y, by, sp):
    """counts of the round, per kind, all rounds with the set, what the numbers mean; never a pair (FR-010, FR-013)"""
    k = ui.theme
    cw = w - 2 * PAD
    s = sp["set"]
    rc, tc = sp["counts"], SP.total(sp["totals"])
    r = SP.total(rc)
    d = r["own"] + r["imitation"]
    stats = [(tr("%d of %d") % (r["own"], d), tr("you picked your own")), (tr("%d of %d") % (r["imitation"], d),
                                                                  tr("you picked the imitation")),
             (str(r["cant"]), tr("you couldn’t tell"))]
    sep(cr, k, PAD, y, cw, True)
    sw = cw / 3
    sh = 0
    for i, (n, label) in enumerate(stats):
        x = PAD + i * sw
        _, nh = PT.text(cr, n, k["num"], x + 14, y + 12, k.ink)
        _, lh = PT.text(cr, label, k["sub"], x + 14, y + 12 + nh + 4, k.soft, maxw=sw - 22, wrap=True)
        sh = max(sh, 12 + nh + 4 + lh + 12)
    for i in (1, 2):
        cr.save()
        cr.set_source_rgba(*PT.color(k.ink))
        cr.set_line_width(1.5)
        cr.move_to(PAD + i * sw, y)
        cr.line_to(PAD + i * sw, y + sh)
        cr.stroke()
        cr.restore()
    y += sh
    sep(cr, k, PAD, y, cw, True)
    y += 8
    kinds = [kd for kd in SP.KINDS if rc[kd]["shown"]]
    cols = 3 if LAND[0] and len(kinds) > 1 else 1
    rh = 52 if cols == 1 else 64
    colw = (cw - 24 * (cols - 1)) / cols
    sep(cr, k, PAD, y, cw)
    for i, kd in enumerate(kinds):
        x, ry = PAD + (i % cols) * (colw + 24), y + (i // cols) * rh
        if cols == 1:
            PT.text(cr, tr(SP.KIND_NAMES[kd]), k["row"], x, ry + (rh - 24) / 2, k.ink)
            PT.text(cr, spot_kind_line(rc[kd]), k["sub"], x + colw, ry + (rh - 20) / 2 + 2, k.soft, align=2)
        else:
            PT.text(cr, tr(SP.KIND_NAMES[kd]), k["row"], x, ry + 8, k.ink)
            PT.text(cr, spot_kind_line(rc[kd]), k["sub"], x, ry + 36, k.soft, maxw=colw)
        sep(cr, k, x, ry + rh - 1, colw)
    y += ((len(kinds) + cols - 1) // cols) * rh + 12
    td = tc["own"] + tc["imitation"]
    if td:
        all_ = tr("All rounds with this set: your own one in %d of %d (%d %%).") % (tc["own"], td, SP.rate(tc))
    else:
        all_ = tr("All rounds with this set: no answers yet.")
    all_ += tr(" Only first answers to a pair count") + (P_(tc["repeats"], "; %d repeat is kept apart.", "; %d repeats are kept apart.")
                                                        % tc["repeats"] if tc["repeats"] else ".")
    _, th = PT.text(cr, all_, k["row"], PAD, y, k.ink, maxw=cw, wrap=True)
    y += th + 6
    _, th = PT.text(cr, tr("Pair set “%s”, made %s, generator %s") % (s["name"], spot_made(s["made_text"]), s["generator"]),
                    k["sub"], PAD, y, k.soft, maxw=cw, wrap=True)
    y += th + 12
    spot_info(cr, k, PAD, y, cw, tr(SPOT_MEANING))
    PG.foot(cr, by - (40 if ui.msg else 10) - 30)
    PT.text(cr, tr("Nothing leaves the tablet unless you export the counts."), k["sub"], PAD, by - 30, k.soft, maxw=cw)
    msg_line(cr, ui, by - 60, w)
    btns_right(cr, k, hits, w - PAD, by, [(tr("Done"), ui.open_best, False), (tr("Erase these answers"), ui.ask_erase_spot, False),
                                         (tr("Export the counts"), ui.spot_export, False), (tr("New round"), ui.spot_again, True)],
               room=cw)

# ---------------------------------------------------------------- Generated lines (spec 010 FR-014)


def gen_title(cr, k, text, x, y, maxw):
    return PT.text(cr, text, k["packF"], x, y, k.ink, caps=(k["packVar"], "none"), ls=PT.ls_em(k["packLs"]),
                   maxw=maxw, wrap=True)


def gen_note(cr, k, x, y, w, d):
    """the state at the top: an icon, what it is, what it means (and, short of samples, the bar) -> its height"""
    tw = w - 18 - 30 - 16 - 18
    _, h1 = PT.measure(cr, d["title"], k["packF"], maxw=tw, wrap=True)
    _, h2 = PT.measure(cr, d["text"], k["row"], maxw=tw, wrap=True, weight=400)
    bar_h = (4 + 14 + 6 + PT.measure(cr, "x", k["mono"])[1]) if d["few"] else 0
    nh = 12 + h1 + 6 + h2 + (6 + bar_h if bar_h else 0) + 12
    note(cr, k, x, y, w, nh)
    icon(cr, d["icon"], 30, x + 18 + 15, y + 12 + 15, k.ink)
    tx = x + 18 + 30 + 16
    gen_title(cr, k, d["title"], tx, y + 12, tw)
    PT.text(cr, d["text"], k["row"], tx, y + 12 + h1 + 6, k.ink, maxw=tw, wrap=True, weight=400)
    if d["few"]:
        n, label = d["few"]
        by = y + 12 + h1 + 6 + h2 + 6 + 4
        gen_cells(cr, k, tx, by, tw, n, 14, 4)
        PT.text(cr, label, k["mono"], tx, by + 14 + 6, k.ink)
    return nh


def gen_cells(cr, k, x, y, w, n, h, gap):
    """ten cells, the first n full"""
    cw = (w - gap * 9) / 10
    for i in range(10):
        PT.box(cr, x + i * (cw + gap), y, cw, h, k["barR"], bg=k.ink if i < n else k.paper,
               shadow=k.edge(k.ink))


def gen_stats(cr, k, x, y, w, stats):
    """the counts in four cells between two strong rules -> the height"""
    cw = w / 4
    big = re.sub(r"\d+(\.\d+)?px", "28px", k["num"], count=1)
    sh = 0
    for i, (n, label) in enumerate(stats):
        cx = x + i * cw
        _, nh = PT.text(cr, n, big, cx + 10, y + 8, k.ink)
        _, lh = PT.text(cr, label, k["sub"], cx + 10, y + 8 + nh + 2, k.soft, maxw=cw - 20, wrap=True)
        sh = max(sh, 8 + nh + 2 + lh + 8)
    sep(cr, k, x, y, w, True)
    sep(cr, k, x, y + sh, w, True)
    for i in (1, 2, 3):
        cr.save()
        cr.set_source_rgba(*PT.color(k.ink))
        cr.set_line_width(1.5)
        cr.move_to(x + i * cw, y)
        cr.line_to(x + i * cw, y + sh)
        cr.stroke()
        cr.restore()
    return sh


def gen_stepper(cr, k, hits, right, cy, m, ui):
    """Limit, less, the value, more: the steppers of a meter"""
    vw = 74
    x = right - 44 - 6 - vw - 6 - 44
    for i, (ic, d) in enumerate((("remove", -1), ("add", 1))):
        bx = x if not i else right - 44
        PT.box(cr, bx, cy - 22 + 10, 44, 44, k["btnR"], bg=k["btnBg"] if PT.color(k["btnBg"]) else k.paper, shadow=k["btnSh"])
        icon(cr, ic, 22, bx + 22, cy + 10, k.ink)
        hits.add(bx, cy - 22 + 10, 44, 44, lambda kind=m["kind"], d=d: ui.gen_limit(kind, d))
    PT.text(cr, m["limit"], k["row"], x + 44 + 6 + vw / 2, cy + 10 - PT.measure(cr, "x", k["row"])[1] / 2, k.ink, weight=600,
            align=1)
    lw, lh = PT.measure(cr, tr("Limit"), k["sub"])
    PT.text(cr, tr("Limit"), k["sub"], x + 44 + 6 + vw / 2, cy - 22 - 4 + 10 - lh + 2, k.soft, align=1)
    return 44 + 6 + vw + 6 + 44


def gen_meter(cr, k, hits, x, y, w, m, ui):
    """today's time or the space against its limit, and the steppers -> the height"""
    sw = 44 + 6 + 74 + 6 + 44
    lw = w - 16 - 10 - 14 - sw
    _, th = PT.measure(cr, m["text"], k["sub"], maxw=lw, wrap=True)
    lh = PT.measure(cr, m["label"], k["row"])[1]
    mh = max(72, 6 + lh + 6 + 12 + 6 + th + 6)
    PT.box(cr, x, y, w, mh, k["cardR"], bg=k.paper, shadow=k["cardFlat"])
    ty = y + (mh - (lh + 6 + 12 + 6 + th)) / 2
    PT.text(cr, m["label"], k["row"], x + 16, ty, k.ink)
    gen_cells(cr, k, x + 16, ty + lh + 6, lw, m["cells"], 12, 3)
    PT.text(cr, m["text"], k["sub"], x + 16, ty + lh + 6 + 12 + 6, k.soft, maxw=lw, wrap=True)
    gen_stepper(cr, k, hits, x + w - 10, y + mh / 2, m, ui)
    return mh


def gen_switch(cr, k, hits, x, y, w, d, ui):
    """Make lines in the background, on or off -> the height"""
    sub = tr("Only while the tablet is charging. Turning it off keeps the lines already made.")
    tw = w - 16 - 14 - 40 - 14 - 64 - 10
    _, h1 = PT.measure(cr, tr("Make lines in the background"), k["row"], maxw=tw, wrap=True)
    _, h2 = PT.measure(cr, sub, k["sub"], maxw=tw, wrap=True)
    mh = max(64, 6 + h1 + 2 + h2 + 6)
    PT.box(cr, x, y, w, mh, k["cardR"], bg=k.paper, shadow=k["cardFlat"])
    PT.text(cr, tr("Make lines in the background"), k["row"], x + 16, y + (mh - h1 - 2 - h2) / 2, k.ink, maxw=tw, wrap=True)
    PT.text(cr, sub, k["sub"], x + 16, y + (mh - h1 - 2 - h2) / 2 + h1 + 2, k.soft, maxw=tw, wrap=True)
    sx, sy = x + w - 10 - 64, y + (mh - 36) / 2
    PT.text(cr, tr("On") if d["on"] else tr("Off"), k["mono"], sx - 14, sy + 18 - PT.measure(cr, tr("On"), k["mono"])[1] / 2, k.ink,
            align=2)
    PT.box(cr, sx, sy, 64, 36, "18px", bg=k.ink if d["on"] else None, shadow="inset 0 0 0 2px " + k.ink)
    kx = sx + 64 - 4 - 24 if d["on"] else sx + 4
    PT.box(cr, kx, sy + 6, 24, 24, "50%", bg=k.paper if d["on"] else k.ink)
    hits.add(sx, sy, 64, 36, ui.gen_toggle)
    return mh


def gen_terms(cr, k, x, y, w):
    tw = w - 32 - 24 - 14
    _, th = PT.measure(cr, tr(GN.TERMS), k["sub"], maxw=tw, wrap=True)
    hh = 12 + max(24, th) + 12
    soft_box(cr, k, x, y, w, hh)
    icon(cr, "lock", 24, x + 16 + 12, y + 12 + 12, k.ink)
    PT.text(cr, tr(GN.TERMS), k["sub"], x + 16 + 24 + 14, y + 12, k.ink, maxw=tw, wrap=True)
    return hh


def gen_rows(cr, k, x, y, w, rows):
    """what counts, what stays: icon rows between rules -> the y below"""
    sep(cr, k, x, y, w)
    for ic, label, sub in rows:
        tw = w - 26 - 14
        _, h1 = PT.measure(cr, label, k["row"], maxw=tw)
        _, h2 = PT.measure(cr, sub, k["sub"], maxw=tw, wrap=True)
        rh = max(56, 8 + h1 + 2 + h2 + 8)
        icon(cr, ic, 22, x + 11, y + rh / 2, k.ink)
        PT.text(cr, label, k["row"], x + 40, y + (rh - h1 - 2 - h2) / 2, k.ink, maxw=tw)
        PT.text(cr, sub, k["sub"], x + 40, y + (rh - h1 - 2 - h2) / 2 + h1 + 2, k.soft, maxw=tw, wrap=True)
        y += rh
        sep(cr, k, x, y - 1, w)
    return y


def gen_foot(cr, k, hits, right, left, y, d, ui):
    """the line beside the button, and the button (Write lines now, Stop, Write prompts, Back)"""
    label, act, on, pri = d["button"]
    fn = {"run": ui.gen_run, "stop": ui.gen_stop, "prompts": ui.gen_prompts, "back": ui.open_best}[act] if on else None
    bw = btn_w(cr, k, label)
    btn(cr, k, hits, right - bw, y, label, fn, pri=pri, w=bw)
    if d["foot"]:
        tw = right - bw - 10 - left
        _, th = PT.measure(cr, d["foot"], k["sub"], maxw=tw, wrap=True)
        PT.text(cr, d["foot"], k["sub"], left, y + (BTN_H - th) / 2, k.soft, maxw=tw, wrap=True)


def gen_head(cr, ui, hits, w, y, title, back=None):
    """Autograph, the title and (on the list) the way back to the page"""
    k = ui.theme
    _, h = lbl(cr, k, tr("Autograph"), PAD, y + 18)
    y += 18 + h + 8
    tw = w - 2 * PAD
    bw = btn_w(cr, k, back, "arrow_back") if back else 0
    _, th = PT.measure(cr, title, k["displayS"], maxw=tw - bw - 14, wrap=True)
    PT.text(cr, title, k["displayS"], PAD, y + max(0, (BTN_H - th) / 2) if back else y, k.ink, maxw=tw - bw - 14, wrap=True,
            ls=PT.ls_em(k["displayLs"]))
    if back:
        btn(cr, k, hits, w - PAD - bw, y + (th - BTN_H) / 2 if th > BTN_H else y, back, ui.gen_back, icon_name="arrow_back", w=bw)
        th = max(th, BTN_H)
    return y + th + 8 + 14


def best_gen(cr, ui, hits, w, h):
    """Generated lines: the page (a state, the counts, the limits, the switch, the way to the list, a run by hand)
    or the list of the lines"""
    k = ui.theme
    g = ui.gen or {"phase": "load"}
    y = PG.body(cr, chrome(cr, ui, hits, w))
    by = h - 20 - BTN_H
    cw = w - 2 * PAD
    if g["phase"] == "list":
        return gen_list(cr, ui, hits, w, h, y, by, g)
    y = gen_head(cr, ui, hits, w, y, tr("Generated lines"))
    if g["phase"] != "page":
        PT.text(cr, tr("Looking at the generated lines…") if g["phase"] == "load" else
                (g.get("error") or tr("The generated lines couldn’t be read.")), k["row"], PAD, y, k.soft, maxw=cw, wrap=True)
        PG.foot(cr, by - 10)
        btn(cr, k, hits, PAD, by, tr("Back"), ui.open_best, icon_name="arrow_back")
        return
    d = GN.describe(g["st"], g["lines"], g["charging"], bool(ui.gen_running), stoppable=ui.gen_can_stop())
    y0 = y
    y += gen_note(cr, k, PAD, y, cw, d) + 10
    # turned, two columns (the board's); a larger interface or text takes one, which the split cuts between its blocks
    land = LAND[0] and not PG.larger()
    if d["full"]:
        gap = 10
        colw = (cw - gap) / 2 if land else cw
        xb = PAD + colw + gap if land else PAD
        ya = y
        ya += gen_stats(cr, k, PAD, ya, colw, d["stats"]) + 12
        for m in d["meters"]:
            ya += gen_meter(cr, k, hits, PAD, ya, colw, m, ui) + 12
        yb = y if land else ya
        yb += gen_switch(cr, k, hits, xb, yb, colw, d, ui) + 12
        yb += chevron_row(cr, k, hits, xb, yb, colw, "format_list_bulleted", tr("Look at the lines"), d["list_sub"], ui.gen_open_list,
                          min_h=56) + 12
        yb += gen_terms(cr, k, xb, yb, colw) + 12
        if land:                        # the run by hand follows the column (the board's), a part of the body
            gen_foot(cr, k, hits, PAD + cw, xb, yb + 4, d, ui)
            y = max(ya, yb + 4 + BTN_H)
            PG.foot(cr, by - 10)
        else:
            y = yb
            PG.foot(cr, by - 10)
            gen_foot(cr, k, hits, PAD + cw, PAD, by, d, ui)
    else:
        y = gen_rows(cr, k, PAD, y, cw, d["rows"]) + 12
        y += gen_terms(cr, k, PAD, y, cw)
        PG.foot(cr, by - 10)
        gen_foot(cr, k, hits, PAD + cw, PAD, by, d, ui)
    msg_line(cr, ui, by - 40, w)


def gen_ink(cr, k, strokes, x, y, w, h):
    """a generated line's ink in its box: one size for all lines (em units), shrunk only to fit the width"""
    PT.box(cr, x, y, w, h, k["cellR"], bg=k.sheet)
    b = ink_bounds(strokes)
    if not b:
        return
    s = min(h * 0.62, (w - 24) / max(b[2] - b[0], 1e-6))
    cr.save()
    cr.rectangle(x, y, w, h)
    cr.clip()
    draw_ink(cr, k, strokes, x + 12, y, w - 24, h, 2.0, scale=s)
    cr.restore()


def gen_tag(cr, k, x, y):
    """the label of a generated line: always the word Generated -> its width"""
    tw = PT.measure(cr, GN.tag(None), k["mono"])[0]
    tgw = 7 + 16 + 5 + tw + 10
    PT.box(cr, x, y, tgw, 26, k["cellR"], bg=None, shadow=k.edge(k.ink))
    icon(cr, "auto_awesome", 16, x + 7 + 8, y + 13, k.ink)
    PT.text(cr, GN.tag(None), k["mono"], x + 7 + 16 + 5, y + 13 - PT.measure(cr, "G", k["mono"])[1] / 2, k.ink)
    return tgw


def gen_list(cr, ui, hits, w, h, y, by, g):
    """the lines, the newest first: ink and text, marked Generated, Remove for each, Remove all, paged"""
    k = ui.theme
    land = LAND[0]
    lines = g["lines"]
    n = len(lines)
    per = GN.PER_PAGE[1 if land else 0]
    pages = GN.pages_of(n, per)
    g["gp"] = max(0, min(g.get("gp", 0), pages - 1))
    y = gen_head(cr, ui, hits, w, y, P_(n, "%d generated line", "%d generated lines") % n, tr("Generated lines"))
    cw = w - 2 * PAD
    rowh, inkh, metaw = (78, 38, 150) if land else (92, 42, 130)
    shown = GN.rows_shown(lines, g["gp"], per)
    ui.gen_want([ln[0] for ln in shown])
    if not n:
        PT.text(cr, tr("No generated lines."), k["row"], PAD, y, k.soft, maxw=cw)
    sep(cr, k, PAD, y, cw, True)
    now = time.time()
    for ln in shown:
        rw = btn_w(cr, k, tr("Remove"), "delete")
        lw = cw - 14 - metaw - 14 - rw
        gen_ink(cr, k, g["inks"].get(ln[0]) or [], PAD, y + (rowh - inkh - 4 - 20) / 2, lw, inkh)
        PT.text(cr, ln[3], k["sub"], PAD, y + (rowh - inkh - 4 - 20) / 2 + inkh + 4, k.soft, maxw=lw)
        mx = PAD + lw + 14
        gen_tag(cr, k, mx, y + (rowh - 26 - 6 - 20) / 2)
        PT.text(cr, GN.row_meta(ln, now), k["sub"], mx, y + (rowh - 26 - 6 - 20) / 2 + 26 + 6, k.soft, maxw=metaw)
        btn(cr, k, hits, PAD + cw - rw, y + (rowh - BTN_H) / 2, tr("Remove"), lambda i=ln[0]: ui.gen_ask_one(i), icon_name="delete", w=rw)
        y += rowh
        sep(cr, k, PAD, y - 1, cw)
    PG.foot(cr, by - 10)
    pager(cr, ui, hits, PAD, by, g["gp"], pages, ui.gen_page)
    aw = btn_w(cr, k, tr("Remove all"))
    btn(cr, k, hits, PAD + cw - aw, by, tr("Remove all"), ui.gen_ask_all if n else None, w=aw)
    msg_line(cr, ui, by - 40, w)



def hand_lines(model, text, xh, maxw):
    """text wrapped at spaces for draw_hand -> (lines, line height)"""
    m = model["metrics"]
    line_h = xh * (m.get("ascender", 1.5) - m.get("descender", -0.5)) * 1.15
    words, cur = [], []
    for c in text:
        cur.append(c)
        if c == " ":
            words.append("".join(cur))
            cur = []
    if cur:
        words.append("".join(cur))
    lines, ln = [], ""
    for wd in words:
        tryw = FV.layout(model, (ln + wd).rstrip())
        width = (tryw[-1][2] + tryw[-1][3]) * xh if tryw else 0
        if ln and width > maxw:
            lines.append(ln)
            ln = wd
        else:
            ln += wd
    lines.append(ln)
    return lines, line_h


def hand_fit(model, text, xh, maxw, maxh):
    """the largest x-height up to xh at which text wraps into maxw by maxh (from the first
    line's top to the last line's descender)"""
    m = model["metrics"]
    while xh > 6:
        lines, line_h = hand_lines(model, text, xh, maxw)
        if xh * m.get("ascender", 1.5) + (len(lines) - 1) * line_h - xh * m.get("descender", -0.5) <= maxh:
            break
        xh *= 0.9
    return xh


def styled_stroke(cr, model, var, j, pts, style, nib, xh):
    """one stroke in Calligraphy or Brush as the font outlines it (ttf.c outline_styled):
    pts in device units; the pieces filled one by one, so overlaps are one ink"""
    if style == "calligraphy":
        lo, hi = FV.nib_widths(model)
        a = math.radians(nib)
        hx, hy = (hi - lo) / 2 * xh * math.cos(a), -(hi - lo) / 2 * xh * math.sin(a)
        cr.set_line_width(max(0.6, lo * xh))
        segs = list(zip(pts, pts[1:])) or [(pts[0], pts[0])]
        for (px, py), (nx, ny) in segs:
            # the nib swept from one point to the next, rounded by the thinnest line
            cr.move_to(px + hx, py + hy)
            cr.line_to(nx + hx, ny + hy)
            cr.line_to(nx - hx, ny - hy)
            cr.line_to(px - hx, py - hy)
            cr.close_path()
            cr.fill_preserve()
            cr.stroke()
        return
    r = [max(0.3, w * xh / 2) for w in FV.widths(model, var, j, style, nib)]
    for i, (px, py) in enumerate(pts):
        cr.arc(px, py, r[i], 0, 2 * math.pi)
        cr.fill()
        if i + 1 < len(pts):
            # the hull of this point's disc and the next one's (ttf.c disc_pair)
            nx, ny = pts[i + 1]
            d = math.hypot(nx - px, ny - py)
            if d <= abs(r[i] - r[i + 1]):
                continue
            f, be = math.atan2(ny - py, nx - px), math.acos((r[i] - r[i + 1]) / d)
            for (cx, cy, rr, an) in ((px, py, r[i], f + be), (nx, ny, r[i + 1], f + be), (nx, ny, r[i + 1], f - be),
                                     (px, py, r[i], f - be)):
                cr.line_to(cx + rr * math.cos(an), cy + rr * math.sin(an))
            cr.close_path()
            cr.fill()


def draw_hand(cr, k, model, text, x, y, xh, maxw, col=None, style="regular", nib=FV.NIB, pen=None):
    """text in the person's font as it will look (fontview.layout), wrapped at spaces, in one
    of the font's styles (FR-034); a character the font lacks in the system's font. y: the
    first baseline. pen: (painter, px per mm) of the person's pen choice: the plain strokes are then drawn
    by it, as the writing area draws the person's ink. -> the last baseline"""
    m = model["metrics"]
    lines, line_h = hand_lines(model, text, xh, maxw)
    ink = max(1.5, m.get("ink_width", 0.07) * xh)
    plain = []                                         # the strokes for the pen's painter (pen)
    cr.save()
    cr.set_line_width(ink)
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    for i, ln in enumerate(lines):
        by = y + i * line_h
        for c, strokes, cx, adv, var in FV.layout(model, ln.rstrip()):
            if strokes is None:
                PT.text(cr, c, "400 %dpx/1 sans-serif" % max(8, int(xh * 1.5)), x + cx * xh, by - xh * 1.25,
                        k.soft)
                continue
            cr.set_source_rgba(*PT.color(col or k.pen))
            if style != "regular" and var:
                for j, st in enumerate(strokes):
                    if st:
                        styled_stroke(cr, model, var, j, [(x + (cx + px) * xh, by - py * xh) for px, py in st], style,
                                      nib, xh)
                cr.set_line_width(ink)
                continue
            if pen:
                plain += [[(x + (cx + px) * xh, by - py * xh) for px, py in st] for st in strokes if st]
                continue
            for st in strokes:
                if not st:
                    continue
                cr.move_to(x + (cx + st[0][0]) * xh, by - st[0][1] * xh)
                for px, py in st[1:]:
                    cr.line_to(x + (cx + px) * xh, by - py * xh)
                if len(st) == 1:
                    cr.rel_line_to(0.1, 0)
                cr.stroke()
    cr.restore()
    if plain and not pen[0].paint(cr, plain, pen[1], PT.color(col or k.pen)):
        for st in plain:                               # (no pen choice after all: as ever)
            cr.save()
            cr.set_source_rgba(*PT.color(col or k.pen))
            cr.set_line_width(ink)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.set_line_join(cairo.LINE_JOIN_ROUND)
            cr.move_to(*st[0])
            for q in st[1:]:
                cr.line_to(*q)
            if len(st) == 1:
                cr.rel_line_to(0.1, 0)
            cr.stroke()
            cr.restore()
    return y + (len(lines) - 1) * line_h


def font_mode(ui):
    """where the font page stands: learning, relearn, outdated, relearned (installed, the
    preview has letters the installed font hasn't), installed, current (the letter model
    starts empty and up to date: there is no state without one, FR-008)"""
    st = (ui.font or {}).get("status") or {}
    if ui.letters_progress() is not None:
        return "learning"
    if ui.relearn:
        return "relearn"
    if st.get("state") == "outdated":
        return "outdated"
    if st.get("font"):
        return "installed" if st.get("font_same", True) else "relearned"
    return "current"


def segs(cr, k, hits, x, y, w, items, cur, h=BTN_H, flat=False):
    """a row of equal segments [(key, label, fn or None)]; flat: the others see-through on a
    shaded card, a thin rule round each"""
    gap = 6
    n = len(items)
    sw = (w - gap * (n - 1)) / n
    for i, (key, label, fn) in enumerate(items):
        sx = x + i * (sw + gap)
        on = key == cur
        if on:
            st = k["segOn"]
            PT.box(cr, sx, y, sw, h, k["segR"], bg=st["bg"], shadow=st["sh"])
            col = st["fg"]
        else:
            PT.box(cr, sx, y, sw, h, k["segR"], bg=None if flat else k.paper,
                   shadow="inset 0 0 0 %spx " % ("1" if flat else "1.5") + (k.rule if fn else k.dim))
            col = k.ink if fn else k.dim
        f = k["row"] if PT.measure(cr, label, k["row"], weight=600 if on else None)[0] <= sw - (4 if flat else 16) \
            else k["sub"]
        tw, th = PT.measure(cr, label, f)
        PT.text(cr, label, f, sx + sw / 2, y + (h - th) / 2, col, align=1, weight=600 if on else None,
                maxw=sw - (4 if flat else 8))
        if fn and not on:
            hits.add(sx, y, sw, h, fn)


def dashed_box(cr, k, x, y, w, h, col=None, r=10):
    cr.save()
    cr.set_source_rgba(*PT.color(col or k.ink))
    cr.set_line_width(1.2)
    cr.set_dash([3, 3])
    x0, y0, x1, y1 = x + 0.6, y + 0.6, x + w - 0.6, y + h - 0.6
    cr.new_path()
    cr.arc(x0 + r, y0 + r, r, math.pi, 1.5 * math.pi)
    cr.arc(x1 - r, y0 + r, r, 1.5 * math.pi, 0)
    cr.arc(x1 - r, y1 - r, r, 0, 0.5 * math.pi)
    cr.arc(x0 + r, y1 - r, r, 0.5 * math.pi, math.pi)
    cr.close_path()
    cr.stroke()
    cr.restore()


def baseline(cr, k, x0, x1, y):
    cr.save()
    cr.set_source_rgba(*PT.color(k.rule))
    cr.set_line_width(1)
    cr.set_dash([3, 3])
    cr.move_to(x0, y)
    cr.line_to(x1, y)
    cr.stroke()
    cr.restore()


def draw_var(cr, k, var, m, x, y, w, h, col=None):
    """one variant of the letter model, as large as fits the box, on its baseline"""
    asc, desc = m.get("ascender", 1.5), m.get("descender", -0.5)
    vw = max(var.get("width", 0.6), 0.3)
    xh = min(h / (asc - desc), w / (vw + 0.4))
    base = y + (h - (asc - desc) * xh) / 2 + asc * xh
    ox = x + (w - vw * xh) / 2
    cr.save()
    cr.set_source_rgba(*PT.color(col or k.pen))
    cr.set_line_width(max(2.0, m.get("ink_width", 0.07) * xh))
    cr.set_line_cap(cairo.LINE_CAP_ROUND)
    cr.set_line_join(cairo.LINE_JOIN_ROUND)
    for st in var.get("strokes") or []:
        if not st:
            continue
        cr.move_to(ox + st[0][0] * xh, base - st[0][1] * xh)
        for px, py in st[1:]:
            cr.line_to(ox + px * xh, base - py * xh)
        if len(st) == 1:
            cr.rel_line_to(0.1, 0)
        cr.stroke()
    cr.restore()
    return base


def char_name(c):
    if c.isdigit():
        return tr("Digit %s") % c
    if c.isalpha():
        return (tr("Capital %s") if c.isupper() else tr("Small %s")) % c
    return tr("The mark %s") % c


KEY_GAP = 4


def font_keys(cr, ui, hits, x, y, w, cols, kh, cov, open_c=None):
    """the keyboard of the alphabet's characters: plain when in the font, shaded with a sample or two,
    outlined with none; each opens its character (open_c: the one open, marked) -> the y below"""
    k = ui.theme
    kw = (w - KEY_GAP * (cols - 1)) / cols
    for i, (c, n, ok) in enumerate(cov):
        cx, cy = x + (i % cols) * (kw + KEY_GAP), y + (i // cols) * (kh + KEY_GAP)
        if c == open_c:
            st = k["segOn"]
            PT.box(cr, cx, cy, kw, kh, k["cellR"], bg=st["bg"], shadow=st["sh"])
            _, th = PT.measure(cr, c, k["row"])
            PT.text(cr, c, k["row"], cx + kw / 2, cy + (kh - th) / 2, st["fg"], align=1)
        elif ok:
            PT.box(cr, cx, cy, kw, kh, k["cellR"], bg=k.paper, shadow="inset 0 0 0 1px " + k.rule)
            _, th = PT.measure(cr, c, k["row"])
            PT.text(cr, c, k["row"], cx + kw / 2, cy + (kh - th) / 2, k.ink, align=1)
        else:
            PT.box(cr, cx, cy, kw, kh, k["cellR"], bg=k.hi if n else k.paper,
                   shadow=k.edge(k.ink))
            PT.text(cr, c, k["row"], cx + kw / 2, cy + 2, k.ink, align=1)
            PT.text(cr, "%d/%d" % (min(n, FV.MIN), FV.MIN), k["mono"], cx + kw / 2, cy + kh - 17, k.ink, align=1)
        hits.add(cx, cy, kw, kh, lambda c=c: ui.open_char(c))
    return y + ((len(cov) + cols - 1) // cols) * (kh + KEY_GAP) - KEY_GAP


def styles_shown(ui, mode):
    """the font's styles can be picked (FR-034): while the preview shows Autograph (the base's
    letters are drawn in all three styles too)"""
    return bool(preview_model(ui) and mode != "learning")


def preview_model(ui):
    """the model the preview draws: the letters over the base, as Autograph has them
    (font show); without one, the letter model"""
    f = ui.font or {}
    return f.get("preview") or f.get("model")


STYLE_W = 350                   # the style control's width: the design's, with room for "Calligraphy" in every voice


def style_segs(cr, ui, hits, x, y, w):
    """Regular / Calligraphy / Brush: the style the preview is drawn in"""
    segs(cr, ui.theme, hits, x, y, w, [(key, tr(label), lambda key=key: ui.set_font_style(key)) for key, label in FV.STYLES],
         ui.font_style, flat=True)


def preview_card(cr, ui, hits, x, y, w, mode, land=False):
    """the preview of the font with where the letter model stands -> its height. Upright, the
    styles take the head row's middle (an Update letters moves into it, its note under the
    preview); turned, they sit above the keys (best_font) and Update letters is alone in the
    head row"""
    k = ui.theme
    f = ui.font or {}
    model = preview_model(ui)
    st_card = styles_shown(ui, mode) and not land
    # Update letters takes the head row's right end: upright with the styles in the middle, turned
    # alone (the turned column's pages are short: a row of its own would push the name block off
    # its first page)
    act_head = mode == "outdated" and (st_card or land)
    rel = ui.relearn[0] if ui.relearn else ""
    if mode == "learning":
        note_ = tr("Learning your letters… %d%%") % round(100 * ui.letters_progress())
    elif mode == "relearn":
        note_ = tr("Learning %s again… %d%%") % (rel, round(100 * ui.relearn_progress()))
    elif mode == "outdated":
        note_ = tr("You have written more since")
    elif mode == "relearned":
        note_ = tr("Newer than your installed font")
    elif any(not ok for _, _, ok in FV.coverage(f.get("model"), "".join(dict.fromkeys(c for c in FV.along_shown(ui.along_text) if c.isalnum())))):
        note_ = tr("Plain letters are still the standard ones")
    else:
        note_ = ""
    iw = w - 36
    show = bool(model) and mode != "learning"
    pv_h = 112 if land else 56
    if land and ui.font_style == "calligraphy" and styles_shown(ui, mode):
        pv_h = 84                       # the nib angle's row is under the styles: the turned column's first page keeps its room
    if show:
        xh = hand_fit(model, FV.along_shown(ui.along_text), 22 if not land else 18, iw, pv_h)
        body = pv_h
    else:
        t = (tr("The preview appears when this is done. You can keep using the tablet.") if mode == "learning"
             else tr("Autograph isn’t there to preview."))
        _, body = PT.measure(cr, t, k["sub"], maxw=iw, wrap=True)
    extra = 0
    if mode == "outdated" and not act_head:
        extra = BTN_H + 12
    elif mode in ("learning", "relearn"):
        extra = 22
    tail = ""
    if mode == "relearn":
        tail = tr("The preview shows the new %s when this is done.") % rel
    elif act_head and not land:
        tail = tr("You have written more since. Tap Update letters, or the tablet updates them while charging.")
    th_ = PT.measure(cr, tail, k["sub"], maxw=iw, wrap=True)[1] + 8 if tail else 0
    hh = BTN_H if st_card or act_head else 22
    ph = 14 + hh + 10 + body + (12 + extra if extra else 0) + th_ + 16
    soft_box(cr, k, x, y, w, ph)
    lw, _ = lbl(cr, k, tr("Preview"), x + 18, y + 16 + (hh - 22) / 2)
    nx = x + 18 + lw + 12
    if st_card:
        style_segs(cr, ui, hits, nx, y + 14, STYLE_W)
        nx += STYLE_W + 12
    if act_head:
        bw = btn_w(cr, k, tr("Update letters"))
        btn(cr, k, hits, x + w - 18 - bw, y + 14, tr("Update letters"), ui.build_letters, w=bw)
    elif note_:
        PT.text(cr, note_, k["sub"], x + w - 18, y + 12 + (hh - 22) / 2, k.ink, maxw=x + w - 18 - nx, align=2)
    yy = y + 14 + hh + 10
    # a character learned again: its progress above the preview it changes
    bar_top = mode == "relearn" and show
    if bar_top:
        bar(cr, k, x + 18, yy, iw, 10, int(10 * (ui.relearn_progress() or 0)), h=10)
        yy += 22
    if show:
        cr.save()
        cr.rectangle(x, yy - 8, w, body + 16)
        cr.clip()
        draw_hand(cr, k, model, FV.along_shown(ui.along_text), x + 18, yy + xh * model["metrics"].get("ascender", 1.5), xh, iw,
                  style=ui.font_style if styles_shown(ui, mode) else "regular", nib=ui.nib_value())
        cr.restore()
    else:
        PT.text(cr, t, k["sub"], x + 18, yy, k.ink, maxw=iw, wrap=True)
    yy += body + 12
    if mode == "outdated" and not act_head:
        bw = btn(cr, k, hits, x + 18, yy, tr("Update letters"), ui.build_letters)
        PT.text(cr, tr("Or the tablet does it while charging."), k["sub"], x + 18 + bw + 12,
                yy + 14, k.soft, maxw=iw - bw - 12)
        yy += BTN_H + 12
    elif mode in ("learning", "relearn") and not bar_top:
        p_ = ui.letters_progress() if mode == "learning" else ui.relearn_progress()
        bar(cr, k, x + 18, yy, iw, 10, int(10 * (p_ or 0)), h=10)
        yy += 22
    if tail:
        PT.text(cr, tail, k["sub"], x + 18, yy, k.soft, maxw=iw, wrap=True)
    return ph


def font_status_parts(ui, mode):
    """what the font's state says as (the short head, what joins it to the rest, the rest): the head
    alone is what the turned page's first page has room for (font_name_block)"""
    st = (ui.font or {}).get("status") or {}
    inst = st.get("font")
    if ui.font_busy == "making":
        return tr("Updating Autograph…"), " ", tr("You can keep using the tablet.")
    if ui.font_busy == "waiting":
        return tr("Autograph is updated once the tablet has learned %s again.") % (ui.relearn[0] if ui.relearn else tr("the letter")), "", ""
    # the three styles go in together, under one name (FR-034); it updates itself while the
    # tablet charges (FR-011)
    if not inst:
        return tr("Not installed yet"), ": ", tr("it is installed in a moment. Only you have it, and it is never contributed.")
    head = tr("Version %d") % inst[1]
    if mode in ("outdated", "relearn", "relearned"):
        return head, ". ", tr("It gets your new letters while the tablet charges, or now with Update.")
    if ui.nib_changed():
        return head, ". ", tr("Update applies the new nib angle.")
    return head, ". ", (tr("Apps list it as Autograph, in all three styles. Only you have it. Export saves a copy under a name you choose."))


def font_status_line(ui, mode):
    head, join, rest = font_status_parts(ui, mode)
    return head + (join + rest if rest else "")


def font_stale(ui, mode):
    """does the installed font lack what the letters have (Update is on)?"""
    inst = ((ui.font or {}).get("status") or {}).get("font")
    return not ui.font_busy and (not inst or mode in ("outdated", "relearned", "relearn") or ui.nib_changed())


def font_name_block(cr, ui, hits, x, y, w, mode, stacked=False):
    """the name, the install state, Export and Update between two rules -> the y below.
    Autograph is always installed (FR-009): Update rebuilds it at once (FR-011), there is
    nothing to remove"""
    k = ui.theme
    sep(cr, k, x, y, w)
    y += 12
    inst = ((ui.font or {}).get("status") or {}).get("font")
    rename = ui.export_font if inst and not ui.font_busy else None
    update = ui.make_font if font_stale(ui, mode) else None
    tw, _ = lbl(cr, k, tr("Name"), x, y + 6)
    nx = x + tw + 14 if stacked else x + 70
    rw, uw = btn_w(cr, k, tr("Export")), btn_w(cr, k, tr("Update"))
    PT.text(cr, ui.font_shown_name(), k["row"], nx, y, k.ink, weight=600,
            maxw=w - (nx - x) - (0 if stacked else rw + uw + 22))
    line = font_status_line(ui, mode)
    if stacked and LAND[0]:
        # the turned column: its first page holds the name, the version, Export and Update; what
        # the version says further comes under them (the pages' cut falls between the two)
        head, join, rest = font_status_parts(ui, mode)
        _, lh = PT.text(cr, head, k["sub"], x, y + 30, k.ink, maxw=w, wrap=True)
        by = y + 30 + lh + 10
        btn(cr, k, hits, x, by, tr("Export"), rename, w=rw)
        btn(cr, k, hits, x + rw + 10, by, tr("Update"), update, pri=True, w=uw)
        y = by + BTN_H + 12
        if rest:
            _, th = PT.text(cr, rest[:1].upper() + rest[1:], k["sub"], x, y, k.soft, maxw=w, wrap=True)
            y += th + 12
    elif stacked:
        _, lh = PT.text(cr, line, k["sub"], x, y + 30, k.ink, maxw=w, wrap=True)
        btn(cr, k, hits, x, y + 30 + lh + 12, tr("Export"), rename, w=rw)
        btn(cr, k, hits, x + rw + 10, y + 30 + lh + 12, tr("Update"), update, pri=True, w=uw)
        y += 30 + lh + 12 + BTN_H + 12
    else:
        _, lh = PT.text(cr, line, k["sub"], nx, y + 26, k.ink, maxw=w - (nx - x) - rw - uw - 22, wrap=True)
        by = y + max(0, (26 + lh - BTN_H) / 2)
        btn(cr, k, hits, x + w - rw, by, tr("Export"), rename, w=rw)
        btn(cr, k, hits, x + w - rw - uw - 10, by, tr("Update"), update, pri=True, w=uw)
        y += max(26 + lh, BTN_H) + 12
    sep(cr, k, x, y, w)
    return y


def nib_stepper(cr, ui, hits, x0, x1, y):
    """Calligraphy's nib angle (FR-034), centred between x0 and x1: Nib angle, −, the angle, +
    (the label above them when the row is too narrow) -> the height"""
    k = ui.theme
    n = ui.nib_value()
    t = "%d°" % n
    lw_, lh = PT.measure(cr, tr("Nib angle"), k["sub"])
    tw, th = PT.measure(cr, t, k["row"])
    tw = max(tw, PT.measure(cr, "60°", k["row"])[0])
    total = lw_ + 12 + BTN_H + 14 + tw + 14 + BTN_H
    stack = total > x1 - x0
    if stack:
        total -= lw_ + 12
        PT.text(cr, tr("Nib angle"), k["sub"], x0, y, k.soft)
        y += lh + 6
    x = x0 + max(0, (x1 - x0 - total) / 2)
    if not stack:
        PT.text(cr, tr("Nib angle"), k["sub"], x, y + (BTN_H - lh) / 2, k.soft)
        x += lw_ + 12
    for d, ic in ((-1, "remove"), (1, "add")):
        on = FV.NIB_MIN <= n + d * FV.NIB_STEP <= FV.NIB_MAX and not ui.font_busy
        btn(cr, k, hits, x, y, "", (lambda d=d: ui.nib_step(d)) if on else None, w=BTN_H)
        icon(cr, ic, 22, x + BTN_H / 2, y + BTN_H / 2, k.ink if on else k.dim)
        if d < 0:
            x += BTN_H + 14
            PT.text(cr, t, k["row"], x + tw / 2, y + (BTN_H - th) / 2, k.ink, align=1, weight=600)
            x += tw + 14
    return BTN_H + (lh + 6 if stack else 0)


# the rest of Autograph, as rows below the font's letters (spec 003 FR-042, spec 009 FR-001)
FONT_PARTS = (("draw", N_("Write it as well as you can"), "start_best"), ("compare", N_("Which one is nicer?"), "start_pick"),
              ("help", N_("Which one did you write?"), "start_spot"), ("edit_note", N_("Write"), "open_neat"),
              ("auto_awesome", N_("Generated lines"), "start_gen"))
PART_H = 60


def font_parts(cr, ui, hits, x, y, w, stacked=False):
    """the parts of Autograph as rows: one under another (stacked: a narrow column), else two across -> the y below"""
    k = ui.theme
    gap = 10
    n = len(FONT_PARTS)
    cols = 1 if stacked else 2
    cw = (w - gap * (cols - 1)) / cols
    for i, (ic, label, fn) in enumerate(FONT_PARTS):
        label = tr(label)
        bx, by = x + (i % cols) * (cw + gap), y + (i // cols) * (PART_H + gap)
        PT.box(cr, bx, by, cw, PART_H, k["rowR"], bg=k.sheet)
        icon(cr, ic, 22, bx + 24, by + PART_H / 2, k.ink)
        tw = cw - 46 - 34
        _, th = PT.measure(cr, label, k["row"], maxw=tw, wrap=True)
        PT.text(cr, label, k["row"], bx + 46, by + (PART_H - th) / 2, k.ink, maxw=tw, wrap=True)
        icon(cr, "chevron_right", 22, bx + cw - 20, by + PART_H / 2, k.ink)
        hits.add(bx, by, cw, PART_H, getattr(ui, fn))
    rows = (n + cols - 1) // cols
    return y + rows * (PART_H + gap) - gap


def best_font(cr, ui, hits, w, h):
    """Autograph's font page as one widget: the export dialog, the alphabet, and (where the page
    is not a writing page, as when it is only drawn) the page's two parts one above the other"""
    if ui.exporting:
        y = chrome(cr, ui, hits, w)
        return export_dialog(cr, ui, hits, w, h, y)
    if ui.alpha:
        return alphabet_page(cr, ui, hits, w, h)
    th = along_top(cr, ui, hits, w)
    cr.save()
    cr.translate(0, th)
    along_bottom(cr, ui, Moved(hits, 0, th), w, h - th, None)
    cr.restore()


def font_summary(ui):
    """(characters in the person's hand, characters counted, groups) of the alphabet (spec 003
    FR-048): the count leaves out More letters"""
    f = ui.font or {}
    st = f.get("status") or {}
    groups = FV.alphabet(f.get("model"), st, f.get("preview"))
    mode = font_mode(ui)
    chars = [c for g in groups if g[0] != FV.EXTRA for c in g[3]]
    cov = FV.coverage(f.get("model"), chars, status=st)
    if mode == "learning" or not f.get("model"):
        cov = [(c, n, n >= FV.MIN) for c, n, _ in cov]
    return sum(1 for c in cov if c[2]), len(cov), groups


def along_top(cr, ui, hits, w, h=None, head=True):
    """the font page's top: the preview, with the write-along field's label below it; the
    writing area (the field) follows (spec 003 FR-047)"""
    k = ui.theme
    if h:
        fill(cr, k, w, h)
    y = PG.body(cr, chrome(cr, ui, hits, w) if head else 0)
    cw = w - 2 * PAD
    y = y + 18 if not head else page_head(
        cr, k, PAD, y + 18, cw, None, tr("Your handwriting as a font"),
        tr("Your letters where you have written them, the standard ones where you haven’t."), small=True)
    if not ui.font:
        _, th = PT.text(cr, tr("Counting your letters…"), k["row"], PAD, y, k.soft, maxw=cw, wrap=True)
        return y + th + 12
    mode = font_mode(ui)
    land = not head
    y += preview_card(cr, ui, hits, PAD, y, cw, mode, land=land) + 14
    if land and styles_shown(ui, mode):
        style_segs(cr, ui, hits, PAD, y, cw)
        y += BTN_H + 14
    if ui.font_style == "calligraphy" and styles_shown(ui, mode):
        y += nib_stepper(cr, ui, hits, PAD, PAD + cw, y) + 14
    lbl(cr, k, tr("Write along"), PAD, y)
    return y + 22


def along_bottom(cr, ui, hits, w, h, canvas):
    """under the write-along field: what it does and Clear, the way to the alphabet, the name
    and Export, the rest of Autograph, Update -> the height. In the turned column (a few
    hundred pixels a page) the name, the version, Export and Update come first, so that the
    column's first page holds them, and the rest follows on the next pages"""
    k = ui.theme
    fill(cr, k, w, h)
    PG.body(cr, 0)
    cw = w - 2 * PAD
    narrow = cw < NARROW
    has_ink = bool(canvas and canvas.strokes)
    first = bool(LAND[0] and narrow and ui.font)
    y = font_name_block(cr, ui, hits, PAD, 0, cw, font_mode(ui), stacked=True) + 12 if first else 12
    clear_w = btn_w(cr, k, tr("Clear"))
    note = (tr("The preview shows what you wrote in Autograph.") if ui.along_text
            else tr("Write anything and the preview shows it in Autograph."))
    if ui.along_busy and has_ink:
        note = tr("Reading…")
    _, th = PT.text(cr, note, k["sub"], PAD, y + 4, k.soft, maxw=cw - clear_w - 12, wrap=True)
    btn(cr, k, hits, PAD + cw - clear_w, y, tr("Clear"), (lambda: canvas.clear()) if has_ink else None, w=clear_w)
    y += max(th + 8, BTN_H) + 10
    if not ui.font:
        return y
    mode = font_mode(ui)
    have, total, groups = font_summary(ui)
    miss = total - have
    bw = min(btn_w(cr, k, tr("Write these now"), "edit"), cw)
    ax, aw = PAD, cw
    if miss and not narrow:
        aw = cw - bw - 10
        btn(cr, k, hits, PAD + aw + 10, y, tr("Write these now"), ui.write_missing, icon_name="edit", w=bw, h=ALPHA_H)
    sub = (tr("Letters, German letters, digits and marks · %d still standard") % miss) if miss else tr("Every letter is yours.")
    _, sh = PT.measure(cr, sub, k["sub"], maxw=aw - 90, wrap=True)
    PT.box(cr, ax, y, aw, ALPHA_H, k["cardR"], bg=k.sheet)
    icon(cr, "translate", 24, ax + 26, y + ALPHA_H / 2, k.ink)
    PT.text(cr, tr("Alphabet · %d of %d in your hand") % (have, total), k["row"], ax + 50, y + 10, k.ink, weight=600, maxw=aw - 90)
    PT.text(cr, sub, k["sub"], ax + 50, y + 36, k.soft, maxw=aw - 90, wrap=True)
    icon(cr, "chevron_right", 22, ax + aw - 22, y + ALPHA_H / 2, k.ink)
    hits.add(ax, y, aw, max(ALPHA_H, 36 + sh + 10), ui.open_alphabet)
    y += max(ALPHA_H, 36 + sh + 10) + 10
    if miss and narrow:
        btn(cr, k, hits, PAD, y, tr("Write these now"), ui.write_missing, icon_name="edit", w=bw, fit=True)
        y += BTN_H + 10
    if not first:
        y = font_name_block(cr, ui, hits, PAD, y, cw, mode, stacked=narrow) + 12
    y = font_parts(cr, ui, hits, PAD, y, cw, stacked=narrow) + 12
    if ui.msg:
        _, th = PT.text(cr, ui.msg, k["sub"], PAD, y, k.ink, maxw=cw, wrap=True)
        y += th + 8
    return y + 16


ALPHA_H = 68                    # the row that opens the alphabet
NARROW = 560                    # a column this narrow stacks what sits side by side


GROUP_ROWS = 4                  # rows of keys a page of More letters has


def alphabet_page(cr, ui, hits, w, h):
    """the alphabet (spec 003 FR-048, the design's alphabet.* boards): one group's keys at a
    time, a tapped key opening the character's page as a panel inside this screen (turned:
    beside the keys)"""
    k = ui.theme
    y = top = chrome(cr, ui, hits, w)
    land = w > h
    f = ui.font or {}
    sh = ui.sheet
    if sh and drilled(sh):              # a sample fills the screen until Back (spec 003 FR-048)
        return char_sheet(cr, ui, hits, w, h)
    if not ui.font:
        y = PG.body(cr, y + 18)
        PT.text(cr, tr("Counting your letters…"), k["row"], PAD, y, k.soft, maxw=w - 2 * PAD, wrap=True)
        PG.foot(cr, h - 20 - BTN_H - 10)
        btn(cr, k, hits, PAD, h - 20 - BTN_H, tr("Autograph"), ui.close_alphabet, icon_name="arrow_back")
        return
    have, total, groups = font_summary(ui)
    gid = ui.alpha_group_id(groups)
    g = next(g for g in groups if g[0] == gid)
    lw_ = min(300, int(w * 0.3)) if land else w - 2 * PAD
    x = PAD
    y += 18
    narrow = lw_ < NARROW
    st = f.get("status") or {}
    # the head: Back and the count; folded away while a character is open under the keys
    if not sh or land:
        bw = btn_w(cr, k, tr("Autograph"), "arrow_back")
        btn(cr, k, hits, x, y, tr("Autograph"), ui.close_alphabet, icon_name="arrow_back", w=bw)
        PT.text(cr, tr("Alphabet"), k["row"], x + bw + 14, y, k.ink, weight=600, maxw=lw_ - bw - 14)
        sub = tr("%d of %d in your hand") % (have, total)
        PT.text(cr, sub, k["sub"], x + bw + 14, y + 26, k.soft, maxw=lw_ - bw - 14)
        y += BTN_H + 12
    # the groups
    items = [(gid_, FV.short_name(gid_), (lambda gid_=gid_: ui.set_alpha_group(gid_))) for gid_, _, _, _ in groups]
    for row in ([items[:4], items[4:]] if narrow and len(items) > 4 else [items]):
        segs(cr, k, hits, x, y, lw_, row, gid)
        y += BTN_H + 6
    y += 6
    if ui.relearn:
        PT.text(cr, tr("Learning %s again… %d%%") % (ui.relearn[0], round(100 * ui.relearn_progress())), k["sub"], x, y,
                k.soft, maxw=lw_)
        y += 26
    cols = 7 if land else 13
    kh = max(32, min(46 if land else 43, int(lw_ / cols) - KEY_GAP))
    pages_n = 1
    keys = g[3]
    if gid == FV.EXTRA:
        per = cols * GROUP_ROWS
        pages_n = (len(keys) + per - 1) // per
        ui.alpha_page = min(ui.alpha_page, pages_n - 1)
        keys = keys[ui.alpha_page * per:(ui.alpha_page + 1) * per]
    cov = FV.coverage(f.get("model"), keys, status=st)
    if font_mode(ui) == "learning" or not f.get("model"):
        cov = [(c, n, n >= FV.MIN) for c, n, _ in cov]
    if not sh:
        y = PG.body(cr, y)
    if not sh or land:
        lbl(cr, k, tr(g[1]), x, y)
        y += 22
        ghave = sum(1 for c in FV.coverage(f.get("model"), g[3], status=st) if c[1] >= FV.MIN)
        PT.text(cr, tr("%d of %d in your hand%s") % (ghave, len(g[3]), tr(" · ä ö ü ß and their capitals") if gid == "german" else
                                                 tr(" · standard letters for other languages") if gid == FV.EXTRA else ""),
                k["sub"], x, y, k.soft, maxw=lw_, wrap=True)
        y += 30
    y = font_keys(cr, ui, hits, x, y, lw_, cols, kh, cov, open_c=sh["char"] if sh else None) + 10
    if pages_n > 1:
        PT.text(cr, tr("Page %d of %d") % (ui.alpha_page + 1, pages_n), k["sub"], x, y + 15, k.soft)
        btns_right(cr, k, hits, x + lw_, y, [(tr("Previous"), (lambda: ui.alpha_turn(-1)) if ui.alpha_page else None, False),
                                              (tr("Next"), (lambda: ui.alpha_turn(1)) if ui.alpha_page < pages_n - 1 else None, False)])
        y += BTN_H + 10
    if sh:
        if land:
            px = x + lw_ + 16
            PG.pager_at(px + 16)
            char_sheet(cr, ui, hits, w, h, box=(px, top + SHEET_M, w - px - PAD, h - top - 2 * SHEET_M))
        else:
            char_sheet(cr, ui, hits, w, h, box=(SHEET_M, y, w - 2 * SHEET_M, h - y - SHEET_M))
        return
    miss = total - have
    t = tr("Plain keys are in your hand; shaded ones have a sample or two, outlined ones none. Tap a key to see how you write it.")
    bw = min(btn_w(cr, k, tr("Write these now"), "edit"), lw_)
    if PG.tight():                      # no room for a foot: it follows the keys
        _, th = PT.text(cr, t, k["sub"], x, y + 4, k.soft, maxw=lw_, wrap=True)
        if miss:
            btn(cr, k, hits, x, y + th + 14, tr("Write these now"), ui.write_missing, icon_name="edit", w=bw)
        return
    by = h - 20 - BTN_H
    PG.foot(cr, by - 10)
    if miss and not narrow:
        PT.text(cr, t, k["sub"], x, by + 2, k.soft, maxw=lw_ - bw - 14, wrap=True)
        btn(cr, k, hits, x + lw_ - bw, by, tr("Write these now"), ui.write_missing, icon_name="edit", w=bw)
    else:
        _, th = PT.text(cr, t, k["sub"], x, by - 4 - (BTN_H if miss else 0), k.soft, maxw=lw_, wrap=True)
        if miss:
            btn(cr, k, hits, x, by, tr("Write these now"), ui.write_missing, icon_name="edit", w=bw)


def export_dialog(cr, ui, hits, w, h, y):
    """the name, typed in a small dialog in the upper half: the keyboard comes up below"""
    k = ui.theme
    hits.add(0, y, w, h - y, lambda: None)
    dw = w - 2 * PAD
    x = PAD
    y += 20
    text = (tr("Export saves Autograph’s three styles under this name in Documents › Handwriting, to keep or install "
            "elsewhere. The installed Autograph stays as it is."))
    _, th = PT.measure(cr, text, k["sub"], maxw=dw - 40, wrap=True)
    dh = 20 + 30 + 56 + 14 + th + 14 + BTN_H + 20
    PT.box(cr, x, y, dw, dh, k["cardR"], bg=k.paper, shadow=k["dialogSh"])
    PT.text(cr, tr("Export Autograph as"), k["row"], x + 20, y + 20, k.ink, weight=600, maxw=dw - 40)
    fy = y + 20 + 34
    PT.box(cr, x + 20, fy, dw - 40, 52, k["cellR"], bg=k.paper, shadow=k.edge(k.ink))
    ui.export_rect = (x + 34, fy + 6, dw - 68, 40)
    if ui.demo:
        tw, tth = PT.measure(cr, ui.exporting["text"], k["row"])
        PT.text(cr, ui.exporting["text"], k["row"], x + 36, fy + (52 - tth) / 2, k.ink)
        PT.fill(cr, x + 38 + tw, fy + 13, 1.5, 26, k.ink)
    PT.text(cr, text, k["sub"], x + 20, fy + 52 + 14, k.ink, maxw=dw - 40, wrap=True)
    btns_right(cr, k, hits, x + dw - 20, y + dh - 20 - BTN_H,
               [(tr("Cancel"), ui.cancel_export, False), (tr("Export"), ui.export_named, True)])


# ---------------------------------------------------------------- the character sheet


SHEET_M = 10                                # the sheet's margin inside the content area


def sheet_info(ui):
    c = ui.sheet["char"]
    n, d, inf = ui.char_info(c)
    nv = len([v for v in (d or {}).get("variants") or []])
    return c, n, d, inf, nv


def drilled(sh):
    """a sample or a version's samples open in the sheet: no segments then (spec 003 FR-033)"""
    return bool(sh and (sh.get("open") or sh.get("vlist") is not None))


def sheet_head(cr, ui, hits, x, y, w, tabs=True):
    """the sheet's head: the character, where it stands, Close; its segments (tabs) -> the y
    below"""
    k = ui.theme
    c, n, d, inf, nv = sheet_info(ui)
    m = ((ui.font or {}).get("model") or {}).get("metrics", {})
    soft_box(cr, k, x, y, 64, 64)
    vs = [v for v in (d or {}).get("variants") or [] if not v.get("left_out")]
    if vs:
        draw_var(cr, k, vs[0], m, x + 8, y + 6, 48, 52)
    else:
        _, th = PT.measure(cr, c, k.script % 40)
        PT.text(cr, c, k.script % 40, x + 32, y + (64 - th) / 2, k.ink, align=1)
    PT.text(cr, char_name(c), k["row"], x + 80, y + 10, k.ink, weight=600, maxw=w - 230)
    if inf:
        line = tr("In your hand · %d samples%s") % (n, tr(" · %d ways you write it") % nv if nv > 1 else "")
    else:
        line = tr("Standard letter · %d of %d samples") % (min(n, FV.MIN), FV.MIN) if n < FV.MIN else \
            tr("Standard letter · %d samples") % n
    PT.text(cr, line, k["sub"], x + 80, y + 36, k.ink, maxw=w - 230)
    cw = btn_w(cr, k, tr("Close"), "close")
    btn(cr, k, hits, x + w - cw, y + 8, tr("Close"), ui.close_char, icon_name="close", w=cw)
    y += 64 + 14
    if not tabs:
        return y
    learned = bool(d and d.get("variants"))
    segs(cr, k, hits, x, y, w, [("versions", tr("Versions"), (lambda: ui.sheet_seg("versions")) if learned else None),
                                 ("samples", tr("Samples"), lambda: ui.sheet_seg("samples")),
                                 ("write", C_("character tab", "Write more"), lambda: ui.sheet_seg("write")),
                                 ("pick", tr("Compare"), (lambda: ui.sheet_seg("pick")) if learned and nv > 1 else None)],
         ui.sheet["seg"])
    y += BTN_H + 6
    sep(cr, k, x, y, w)
    return y + 14


def sheet_foot_text(ui):
    c, n, d, inf, nv = sheet_info(ui)
    if n < FV.MIN:
        return (tr("What you write here counts at once. Once %s has 3 samples, the tablet learns it in the background and shows it in the preview.") % c)
    return (tr("When you close this, the tablet learns %s again in the background and the preview shows it. Autograph gets it while the tablet charges, or now with Update.") % c)


def sheet_foot(cr, ui, x, y, w):
    """the line at the sheet's foot -> its height"""
    k = ui.theme
    t = sheet_foot_text(ui)
    _, th = PT.measure(cr, t, k["sub"], maxw=w - 36, wrap=True)
    sep(cr, k, x, y, w)
    icon(cr, "sync", 22, x + 11, y + 14 + th / 2, k.ink)
    PT.text(cr, t, k["sub"], x + 34, y + 14, k.ink, maxw=w - 36, wrap=True)
    return th + 28


def sheet_frame(cr, k, w, y, h, top=True, bottom=True):
    """the sheet's card: its edges between y and h (open at a side the writing area continues)"""
    x0, x1 = SHEET_M, w - SHEET_M
    cr.save()
    cr.set_source_rgba(*PT.color(k.ink))
    cr.set_line_width(1.5)
    r = 12
    cr.new_path()
    if top:
        cr.move_to(x0 + 0.75, h)
        cr.line_to(x0 + 0.75, y + r)
        cr.arc(x0 + r, y + r, r - 0.75, math.pi, 1.5 * math.pi)
        cr.line_to(x1 - r, y + 0.75)
        cr.arc(x1 - r, y + r, r - 0.75, 1.5 * math.pi, 0)
        cr.line_to(x1 - 0.75, h)
    elif bottom:
        cr.move_to(x0 + 0.75, y)
        cr.line_to(x0 + 0.75, h - r)
        cr.arc_negative(x0 + r, h - r, r - 0.75, math.pi, 0.5 * math.pi)
        cr.line_to(x1 - r, h - 0.75)
        cr.arc_negative(x1 - r, h - r, r - 0.75, 0.5 * math.pi, 0)
        cr.line_to(x1 - 0.75, y)
    cr.stroke()
    cr.restore()


def char_sheet(cr, ui, hits, w, h, box=None):
    """a character's page (the design's char.* boards): its versions, its samples, Write more,
    Which one is nicer? In the alphabet's screen, in box (x, y, w, h) (spec 003 FR-048); else the
    sheet over the whole page"""
    k = ui.theme
    if box is None:
        y0 = chrome(cr, ui, hits, w)
        hits.add(0, y0, w, h - y0, lambda: None)
        y0 += SHEET_M
        box = (SHEET_M, y0, w - 2 * SHEET_M, h - y0 - SHEET_M)
    bx, y0, bw, bh = box
    bottom = y0 + bh
    PT.box(cr, bx, y0, bw, bh, k["cardR"], bg=k.paper, shadow=k.edge(k.ink))
    x, cw = bx + 20, bw - 40
    sh = ui.sheet
    y = sheet_head(cr, ui, hits, x, y0 + 16, cw, tabs=not drilled(sh))
    ft = PT.measure(cr, sheet_foot_text(ui), k["sub"], maxw=cw - 36, wrap=True)[1] + 28
    seg = sh["seg"]
    if PG.tight():                      # a short window: the note at the foot leads the body
        y = PG.body(cr, y)
        sheet_foot(cr, ui, x, y, cw)
        y += ft + 12
        fy = bottom - 12
    else:
        fy = bottom - 12 - ft
        sheet_foot(cr, ui, x, fy, cw)
        y = PG.body(cr, y)
    if sh["open"]:
        sheet_opened(cr, ui, hits, x, y, cw, fy - 12 - y)
    elif sh["vlist"] is not None:
        sheet_vlist(cr, ui, hits, x, y, cw, fy - 12 - y)
    elif seg == "versions":
        sheet_versions(cr, ui, hits, x, y, cw, fy - 12 - y)
    elif seg == "samples":
        sheet_samples(cr, ui, hits, x, y, cw, fy - 12 - y)
    elif seg == "pick":
        sheet_pick(cr, ui, hits, x, y, cw, fy - 12 - y)
    PG.foot(cr, fy - 12 - (30 if ui.msg and not sh["open"] else 0))
    if ui.msg and not sh["open"]:       # an opened sample has it above its buttons
        PT.text(cr, ui.msg, k["sub"], x, fy - 26, k.ink, maxw=cw)
    if sh["open"] and sh["asking"]:
        PG.over(cr)
        delete_question(cr, ui, hits, x, w, h)


LETTERS = "ABCDE"


def sheet_versions(cr, ui, hits, x, y, w, h):
    k = ui.theme
    c, n, d, inf, nv = sheet_info(ui)
    m = ((ui.font or {}).get("model") or {}).get("metrics", {})
    vs = (d or {}).get("variants") or []
    per = max(1, min(len(vs), 5 if w > 900 else 3))
    gap = 14
    cw = (w - gap * (per - 1)) / per
    row = w > 900                       # turned: Favourite and Leave out side by side, the art lower
    art = 88 if row else 150
    ch = 12 + art + 12 + 26 + 44 + 10 + BTN_H + 10 + BTN_H + 12 + (0 if row else BTN_H + 10)
    for i, v in enumerate(vs):
        cx, cy = x + (i % per) * (cw + gap), y + (i // per) * (ch + gap)
        out, fav = v.get("left_out"), v.get("favourite")
        if out:
            dashed_box(cr, k, cx, cy, cw, ch)
        else:
            PT.box(cr, cx, cy, cw, ch, k["cardR"], bg=k.paper,
                   shadow=k["cardOnSh"] if fav else k.edge(k.ink))
        PT.box(cr, cx + 12, cy + 12, cw - 24, art, k["cellR"], bg=k.sheet)
        base = draw_var(cr, k, v, m, cx + 24, cy + 22, cw - 48, art - 26)
        baseline(cr, k, cx + 24, cx + cw - 24, base)
        if fav:
            icon(cr, "star", 26, cx + cw - 32, cy + 32, k.ink)
        ty = cy + 12 + art + 12
        ids = len(v.get("ids") or [])
        if out:
            PT.text(cr, tr("Left out"), k["row"], cx + 12, ty, k.ink, weight=600, maxw=cw - 24)
            desc = P_(ids, "Not in your font. Its %d sample stay in Samples.",
                      "Not in your font. Its %d samples stay in Samples.") % ids
        else:
            PT.text(cr, tr("%d in 10") % FV.in_ten(FV.font_view((ui.font or {}).get("model"))["chars"][c],
                                              [j for j, u in enumerate(vs) if not u.get("left_out")].index(i)),
                    k["row"], cx + 12, ty, k.ink, weight=600, maxw=cw - 24)
            desc = "%s · %s" % (FV.strokes_desc(v), P_(ids, "%d sample", "%d samples") % ids)
        PT.text(cr, desc, k["sub"], cx + 12, ty + 26, k.ink, maxw=cw - 24, wrap=True)
        by = ty + 26 + 44 + 10
        bw = cw - 24
        hw = (bw - 10) / 2 if row else bw
        btn(cr, k, hits, cx + 12, by, tr("Favourite"), None if out else (lambda i=i: ui.mark_version(i, "favourite")),
            pri=bool(fav), icon_name="star" if fav else "star_border", w=hw)
        bx, by2 = (cx + 12 + hw + 10, by) if row else (cx + 12, by + BTN_H + 10)
        btn(cr, k, hits, bx, by2, tr("Put back") if out else tr("Leave out"),
            lambda i=i, out=out: ui.mark_version(i, "back" if out else "out"), icon_name="undo" if out else "block", w=hw)
        btn(cr, k, hits, cx + 12, by2 + BTN_H + 10, tr("Show its samples"), lambda i=i: ui.version_samples(i), w=bw)
    rows = (len(vs) + per - 1) // per
    bottom = y + h
    y += rows * (ch + gap) + 4
    t = (tr("Autograph uses each way you write %s about as often as you do. A favourite is used more. Leaving one out doesn’t delete it.") % c)
    _, th = PT.measure(cr, t, k["sub"], maxw=w - 70, wrap=True)
    if not row and y + th + 28 <= bottom:      # turned, the cards take the room
        PT.box(cr, x, y, w, th + 28, k["cardR"], bg=k.sheet)
        icon(cr, "info", 22, x + 26, y + 14 + th / 2, k.ink)
        PT.text(cr, t, k["sub"], x + 52, y + 14, k.ink, maxw=w - 70, wrap=True)


def occ_label(o, c):
    """a sample's line in the sheet: its version, or why it can't be used"""
    sid, pos, st, var, text = o
    if st == "usable":
        return tr("Version %s") % LETTERS[var] if 0 <= var < len(LETTERS) else tr("Counts")
    if st == "out":
        return tr("Left out")
    if st == "way-out":
        return tr("Version %s, left out") % LETTERS[var] if 0 <= var < len(LETTERS) else tr("Version left out")
    if st == "joined-after":
        nxt = text[pos + 1] if pos + 1 < len(text) else ""
        return tr("Joined to the next %s") % nxt if nxt.strip() else tr("Joined to the next letter")
    if st == "joined-before":
        prv = text[pos - 1] if pos > 0 else ""
        return tr("Joined to the %s before") % prv if prv.strip() else tr("Joined to the letter before")
    if st == "odd":
        return tr("Different in size from the rest")
    return tr("Word not read clearly")


def sample_word(cr, ui, x, y, w, h, o):
    """the sample's ink (or its text in the script font while the ink is fetched), the
    character underlined"""
    k = ui.theme
    sid, pos, st, var, text = o
    s = ui.inks.get(sid)
    if s and s.get("strokes"):
        strokes = s["strokes"]
        b = ink_bounds(strokes)
        if b:
            bw, bh = max(b[2] - b[0], 1e-6), max(b[3] - b[1], 1e-6)
            sc = min((w - 20) / bw, (h - 22) / bh, 0.6)
            draw_ink(cr, k, strokes, x + 10, y + 6, w - 20, h - 22, 2.2, scale=sc)
            spans = s.get("spans") or []
            mine = [strokes[i] for i in (spans[pos] if pos < len(spans) and spans[pos] else []) if i < len(strokes)]
            mb = ink_bounds(mine)
            if mb:
                oy = y + 6 + (h - 22 - bh * sc) / 2
                ux0, ux1 = x + 10 + (mb[0] - b[0]) * sc, x + 10 + (mb[2] - b[0]) * sc
                PT.fill(cr, ux0, oy + bh * sc + 4, max(ux1 - ux0, 6), 2, k.ink)
            return
    f = k.script % 26
    pre = text[:pos]
    pw = PT.measure(cr, pre, f)[0] if pre else 0
    cw_, th = PT.measure(cr, text[pos], f)
    PT.text(cr, text, f, x + 10, y + 8, k.ink, maxw=w - 20)
    PT.fill(cr, x + 10 + pw, y + 8 + th, max(cw_, 6), 2, k.ink)


def card_versions(ui, occ):
    """the samples' versions as the cards show them (the stored model's order, by its ids)"""
    _, d, _ = ui.char_info(ui.sheet["char"])
    vof = {i: n for n, v in enumerate((d or {}).get("variants") or []) for i in v.get("ids") or []}
    return [(o[0], o[1], o[2], vof.get(o[0], -1) if o[2] in ("usable", "way-out") else o[3], o[4]) for o in occ]


def occ_tile(cr, ui, hits, tx, ty, tw, th, o, c):
    """one of the character's samples: its word, the character underlined, how it counts; a
    tap opens it (FR-033)"""
    k = ui.theme
    st = o[2]
    top_h = th - 34
    if st in ("usable", "way-out"):
        PT.box(cr, tx, ty, tw, th, k["cellR"], bg=k.paper, shadow=k.edge(k.ink))
        PT.box(cr, tx + 1.5, ty + 1.5, tw - 3, top_h - 1.5, k["cellR"], bg=k.sheet)
    elif st == "out":
        PT.box(cr, tx, ty, tw, th, k["cellR"], bg=k.paper, shadow="inset 0 0 0 1px " + k.rule)
    else:
        dashed_box(cr, k, tx, ty, tw, th)
    sample_word(cr, ui, tx, ty, tw, top_h, o)
    baseline(cr, k, tx + 4, tx + tw - 4, ty + top_h)
    PT.text(cr, occ_label(o, c), k["sub"], tx + 10, ty + top_h + 9, k.ink, maxw=tw - 20)
    hits.add(tx, ty, tw, th, lambda: ui.sheet_sample(o[0], o[1]))


def sheet_samples(cr, ui, hits, x, y, w, h):
    k = ui.theme
    sh = ui.sheet
    c = sh["char"]
    occ = sh.get("occ")
    if occ is None:
        PT.text(cr, tr("Reading its samples…"), k["row"], x, y, k.soft, maxw=w)
        return
    if not occ:
        PT.text(cr, tr("No sample has %s yet. Tap Write more to add some.") % c, k["row"], x, y, k.soft, maxw=w, wrap=True)
        return
    occ = card_versions(ui, occ)
    use = sum(1 for o in occ if o[2] == "usable")
    out = sum(1 for o in occ if o[2] in ("out", "way-out"))
    bad = len(occ) - use - out
    parts = [tr("%d of %d samples count towards %s") % (use, len(occ), c)]
    if bad:
        parts.append(tr("%d can’t be used") % bad)
    if out:
        parts.append(tr("%d left out") % out)
    PT.text(cr, " · ".join(parts), k["sub"], x, y, k.ink, maxw=w)
    y += 28
    cols = 6 if w > 900 else 4
    gap = 10
    tw = (w - gap * (cols - 1)) / cols
    th = 96
    undo = sh.get("undo")
    hint = tr("Tap a sample to see it whole: write it again, delete it, or leave it out of your font.")
    nh = 76 if undo else PT.measure(cr, hint, k["sub"], maxw=w, wrap=True)[1] + 10
    rows = max(1, int((h - 28 - nh - BTN_H - 24) // (th + gap)))
    per = rows * cols
    pages = max(1, (len(occ) + per - 1) // per)
    page = min(sh.get("page", 0), pages - 1)
    for i, o in enumerate(occ[page * per:(page + 1) * per]):
        occ_tile(cr, ui, hits, x + (i % cols) * (tw + gap), y + (i // cols) * (th + gap), tw, th, o, c)
    gy = y + rows * (th + gap)
    if undo:
        word = next((o[4] for o in occ if o[0] == undo), "")
        t = (tr("“%s” is left out of your font. It isn’t deleted. It stays in Samples and still helps the tablet read you.") % word)
        uw = btn_w(cr, k, tr("Undo"), "undo")
        note(cr, k, x, gy, w, nh - 10)
        icon(cr, "info", 22, x + 26, gy + (nh - 10) / 2, k.ink)
        PT.text(cr, t, k["sub"], x + 52, gy + 12, k.ink, maxw=w - uw - 80, wrap=True)
        btn(cr, k, hits, x + w - uw - 12, gy + (nh - 10 - BTN_H) / 2, tr("Undo"), ui.undo_out, icon_name="undo", w=uw)
        gy += nh
    else:
        PT.text(cr, hint, k["sub"], x, gy, k.soft, maxw=w, wrap=True)
        gy += nh
    if pages > 1:
        pager(cr, ui, hits, x, gy + 4, page, pages, lambda d: ui.sheet_page(page + d))


def sheet_pick(cr, ui, hits, x, y, w, h):
    k = ui.theme
    sh = ui.sheet
    c = sh["char"]
    pk = sh.get("pick")
    PT.text(cr, tr("Which one is nicer?"), k["row"], x, y, k.ink, weight=600, maxw=w)
    PT.text(cr, tr("Two of the ways you write %s. Tap the one you like better.") % c, k["sub"], x, y + 26, k.ink, maxw=w)
    y += 60
    by = y + h - 60 - BTN_H
    if not pk:
        PT.text(cr, tr("Looking for two versions…") if pk is None else
                tr("Nothing to compare yet: %s needs samples written in two ways.") % c, k["row"], x, y, k.soft, maxw=w,
                wrap=True)
        return
    gap = 16
    tw = (w - gap) / 2
    th = by - 20 - y
    for i, side in enumerate(("a", "b")):
        cx = x + i * (tw + gap)
        on = pk.get("chosen") == i
        PT.box(cr, cx, y, tw, th, k["cardR"], bg=k.paper, shadow=k["cardOnSh"] if on else k.edge(k.ink))
        guide = y + th * 0.68
        baseline(cr, k, cx + 16, cx + tw - 16, guide)
        box = min(tw - 60, th * 0.55)
        draw_ink(cr, k, pk[side][1], cx + (tw - box) / 2, guide - box * 0.9, box, box * 0.9, 4.0, align="center")
        if on:
            icon(cr, "check_circle", 30, cx + tw - 28, y + 28, k.ink)
        hits.add(cx, y, tw, th, lambda i=i: ui.char_choose(i))
    n = ui.char_picks() + sh.get("picks", 0)
    PT.text(cr, P_(n, "%d pick for %s so far", "%d picks for %s so far") % (n, c), k["sub"], x, by + 15, k.ink)
    btns_right(cr, k, hits, x + w, by, [(tr("Both fine"), ui.char_pick, False), (tr("Skip"), ui.char_pick, False)])


# ---- one sample opened in the sheet (spec 003 FR-033)


def opened_state(ui, o, c):
    """how the opened sample counts for the character, in words (None while it is read)"""
    if not o:
        return None
    o = card_versions(ui, [o])[0]
    st, var = o[2], o[3]
    v = tr(" · version %s") % LETTERS[var] if 0 <= var < len(LETTERS) else ""
    if st == "usable":
        return tr("Counts for %s%s") % (c, v)
    if st in ("out", "way-out"):
        return occ_label(o, c)
    why = occ_label(o, c)
    return tr("Can’t be used: %s") % lower(why[:1]) + why[1:]


def written_said(v):
    """a sample's stored "written" as shown"""
    return {"careful": C_("how a sample was written", "careful"),
            "quick": C_("how a sample was written", "quick")}.get(v, v or "")


def opened_rows(ui):
    """the opened sample's rows, (label, value): the text it was written for, what the tablet
    read when it was written (only when the sample kept that reading), when and how it was
    written, how it counts for the character"""
    sid, pos, o, smp = ui.opened()
    smp = smp or {}
    rows = [(tr("Written for"), "“%s”" % (smp.get("text") or (o[4] if o else "")))]
    rd = smp.get("reading") or []
    if rd and rd[0].get("text") is not None:
        rows.append((tr("The tablet read"), "“%s”" % rd[0]["text"]))
    t = next((r[1] for r in ui.samples if r[0] == sid), None)
    how = ", ".join(v for v in (when(t) if t else "", written_said(smp.get("written"))) if v)
    if how:
        rows.append((tr("Written"), how))
    st = opened_state(ui, o, ui.sheet["char"])
    if st:
        rows.append((tr("In your font"), st))
    return rows


def _ink(cr, strokes, f, col, width):
    cr.save()
    cr.set_source_rgba(*PT.color(col))
    cr.set_line_width(width)
    cr.set_line_cap(1)
    cr.set_line_join(1)
    for st in strokes:
        if st:
            cr.move_to(*f(st[0]))
            for p in st[1:]:
                cr.line_to(*f(p))
            if len(st) == 1:
                cr.rel_line_to(0.1, 0)
            cr.stroke()
    cr.restore()


def whole_sample(cr, ui, x, y, w, h, smp, pos, text):
    """the whole sample, the character's strokes (its span) picked out on the highlight, the
    rest softer; its text in the script font while the ink is fetched"""
    k = ui.theme
    strokes = (smp or {}).get("strokes") or []
    b = ink_bounds(strokes)
    if not b:
        f = k.script % 60
        tw, th = PT.measure(cr, text, f)
        PT.text(cr, text, f, x + (w - tw) / 2, y + (h - th) / 2, k.soft, maxw=w)
        return
    bw, bh = max(b[2] - b[0], 1e-6), max(b[3] - b[1], 1e-6)
    s = min((w - 40) / bw, (h - 40) / bh)
    ox, oy = x + (w - bw * s) / 2, y + (h - bh * s) / 2
    f = lambda p: (ox + (p[0] - b[0]) * s, oy + (p[1] - b[1]) * s)
    spans = smp.get("spans") or []
    mine = set(spans[pos]) if pos < len(spans) and spans[pos] else set()
    mb = ink_bounds([strokes[i] for i in mine if i < len(strokes)])
    if mb:
        (x0, y0), (x1, y1) = f(mb[:2]), f(mb[2:])
        PT.box(cr, x0 - 8, y0 - 8, x1 - x0 + 16, y1 - y0 + 16, k["cellR"], bg=k.hi)
    wd = max(2.6, min(6.0, s * 3))
    _ink(cr, [st for i, st in enumerate(strokes) if i not in mine], f, k.soft, wd)
    _ink(cr, [strokes[i] for i in sorted(mine) if i < len(strokes)], f, k.pen, wd)


def back_button(cr, ui, hits, x, y, label):
    k = ui.theme
    btn(cr, k, hits, x, y, label, ui.sheet_back, icon_name="arrow_back", w=btn_w(cr, k, label, "arrow_back"))
    return y + BTN_H + 14


def opened_note(o):
    """the line under the rows: what leaving it out means, or how it can count"""
    st = o[2] if o else None
    if st == "out":
        return tr("Left out, not deleted. It still helps the tablet read you. Put back adds it to your font again.")
    if st == "way-out":
        return tr("This version is left out of your font. Tap Put back to use it again.")
    if st and st != "usable":
        return tr("Write it again to make it count.")
    return tr("Leaving it out of your font doesn’t delete it. It stays in Samples and still helps the tablet read you.")


def sheet_opened(cr, ui, hits, x, y, w, h):
    """one sample opened from Samples or from a version's list: the whole word, its rows,
    Leave out of the font (Put back), Delete and Write it again"""
    k = ui.theme
    sh = ui.sheet
    sid, pos, o, smp = ui.opened()
    if smp is None:
        ui.want_inks([sid])
    v = sh["vlist"]
    bottom = y + h
    y = back_button(cr, ui, hits, x, y, tr("Version %s") % LETTERS[v] if v is not None and v < len(LETTERS) else tr("Samples"))
    text = (smp or {}).get("text") or (o[4] if o else "")
    land = w > 900
    ih = 130 if land else 176
    rows = opened_rows(ui)
    rx, rw = x, w
    if land:                            # turned: the word beside its rows
        iw = int(w * 0.42)
        ih = max(ih, len(rows) * 46)
        rx, rw = x + iw + 20, w - iw - 20
    else:
        iw = w
    PT.box(cr, x, y, iw, ih, k["rowR"], bg=k.sheet)
    baseline(cr, k, x + 20, x + iw - 20, y + ih * 0.74)
    whole_sample(cr, ui, x, y, iw, ih, smp, pos, text)
    ry = y if land else y + ih + 14
    sep(cr, k, rx, ry, rw, strong=True)
    for name, value in rows:
        _, vh = PT.measure(cr, value, k["row"], maxw=rw - 164, wrap=True)
        rh = max(46, vh + 16)
        lbl(cr, k, name, rx, ry + (rh - 12) / 2)
        PT.text(cr, value, k["row"], rx + 164, ry + (rh - vh) / 2, k.ink, maxw=rw - 164, wrap=True)
        ry += rh
        sep(cr, k, rx, ry, rw)
    y = max(ry, y + ih) + 14
    if sh["redone"]:
        t = tr("Written again. The new “%s” replaces the old one.") % text
        _, th = PT.measure(cr, t, k["sub"], maxw=w - 70, wrap=True)
        note(cr, k, x, y, w, th + 22)
        icon(cr, "check_circle", 24, x + 28, y + 11 + th / 2, k.ink)
        PT.text(cr, t, k["sub"], x + 54, y + 11, k.ink, maxw=w - 70, wrap=True)
        y += th + 22 + 12
    if not sh["asking"]:
        PT.text(cr, opened_note(o), k["sub"], x, y, k.soft, maxw=w, wrap=True)
    by = bottom - BTN_H
    if ui.msg:
        PT.text(cr, ui.msg, k["sub"], x, by - 30, k.ink, maxw=w)
    st = o[2] if o else None
    if st in ("usable", "out"):         # an unusable sample (and one of a left-out version) has no Leave out
        lab, ic = (tr("Put back"), "undo") if st == "out" else (tr("Leave out of the font"), "block")
        btn(cr, k, hits, x, by, lab, lambda: ui.mark_sample(sid), icon_name=ic, w=btn_w(cr, k, lab, ic))
    rx = x + w
    for lab, ic, fn in ((tr("Write it again"), "draw", ui.redo_start if smp else None),
                        (tr("Delete"), "delete", lambda: ui.ask_sheet_delete(True))):
        bw = btn_w(cr, k, lab, ic)
        rx -= bw
        btn(cr, k, hits, rx, by, lab, fn, icon_name=ic, w=bw)
        rx -= 10


def delete_question(cr, ui, hits, x, w, h):
    """Delete's question over the sheet: the same deletion as in Samples (spec 002 FR-009)"""
    k = ui.theme
    _, _, o, smp = ui.opened()
    text = (smp or {}).get("text") or (o[4] if o else "")
    t = (tr("The whole word “%s” is deleted for good, with all its letters: from your font, from what the tablet learned about you, and from your contribution. It’s the same as deleting it in Samples.") if " " not in text else
         tr("The whole sample “%s” is deleted for good, with all its letters: from your font, from what the tablet learned about you, and from your contribution. It’s the same as deleting it in Samples.")) % text
    dw = w - 2 * x
    _, th = PT.measure(cr, t, k["sub"], maxw=dw - 44, wrap=True)
    nh = 20 + 30 + th + 16 + BTN_H + 20
    ny = h - SHEET_M - 14 - nh
    hits.add(0, 0, w, h, lambda: None)
    PT.box(cr, x, ny, dw, nh, k["cardR"], bg=k.paper, shadow=k["dialogSh"])
    PT.text(cr, tr("Delete this sample?"), k["row"], x + 22, ny + 20, k.ink, weight=600)
    PT.text(cr, t, k["sub"], x + 22, ny + 52, k.ink, maxw=dw - 44, wrap=True)
    btns_right(cr, k, hits, x + dw - 22, ny + nh - 20 - BTN_H,
               [(tr("Keep it"), lambda: ui.ask_sheet_delete(False), False), (tr("Delete"), ui.sheet_delete, True)])


def vlist_occ(ui):
    """a version's samples: one line of letters samples per id the version names that is
    still stored (its ids, spec 003 FR-033)"""
    sh = ui.sheet
    by = {}
    for o in card_versions(ui, sh["occ"] or []):
        if o[0] not in by or (by[o[0]][2] not in ("usable", "way-out", "out") and o[2] in ("usable", "way-out", "out")):
            by[o[0]] = o
    return [by[i] for i in ui.version_ids(sh["vlist"]) if i in by]


def sheet_vlist(cr, ui, hits, x, y, w, h):
    """a version's Show its samples: the version, then exactly its samples, each opening as
    from Samples"""
    k = ui.theme
    sh = ui.sheet
    c, n, d, inf, nv = sheet_info(ui)
    vs = (d or {}).get("variants") or []
    v = sh["vlist"]
    bottom = y + h
    y = back_button(cr, ui, hits, x, y, tr("Versions"))
    if not 0 <= v < len(vs):
        return
    var = vs[v]
    m = ((ui.font or {}).get("model") or {}).get("metrics", {})
    PT.box(cr, x, y, 72, 88, k["rowR"], bg=k.sheet)
    base = draw_var(cr, k, var, m, x + 8, y + 8, 56, 64)
    baseline(cr, k, x + 8, x + 64, base)
    ids = len(var.get("ids") or [])
    if var.get("left_out"):
        t1 = tr("Version %s · left out") % LETTERS[v]
    else:
        on = [j for j, u in enumerate(vs) if not u.get("left_out")]
        t1 = tr("Version %s · %d in 10") % (LETTERS[v], FV.in_ten(FV.font_view((ui.font or {}).get("model"))["chars"][c],
                                                            on.index(v)))
    PT.text(cr, t1, k["row"], x + 86, y + 22, k.ink, weight=600, maxw=w - 86)
    PT.text(cr, "%s · %s" % (FV.strokes_desc(var), P_(ids, "%d sample", "%d samples") % ids), k["sub"], x + 86, y + 50,
            k.ink, maxw=w - 86)
    y += 88 + 14
    if sh["occ"] is None:
        PT.text(cr, tr("Reading its samples…"), k["row"], x, y, k.soft, maxw=w)
        return
    occ = vlist_occ(ui)
    cols = 6 if w > 900 else 4
    gap = 10
    tw = (w - gap * (cols - 1)) / cols
    th = 96
    hint = (tr("The samples that make this way of writing it. Tap one to see it whole: write it again, delete it, or "
            "leave it out of your font."))
    hh = PT.measure(cr, hint, k["sub"], maxw=w, wrap=True)[1] + 14
    rows = max(1, int((bottom - y - hh - BTN_H - 10) // (th + gap)))
    per = rows * cols
    pages = max(1, (len(occ) + per - 1) // per)
    page = min(sh.get("vpage", 0), pages - 1)
    shown = occ[page * per:(page + 1) * per]
    ui.want_inks([o[0] for o in shown])
    for i, o in enumerate(shown):
        occ_tile(cr, ui, hits, x + (i % cols) * (tw + gap), y + (i // cols) * (th + gap), tw, th, o, c)
    y += ((len(shown) + cols - 1) // cols) * (th + gap) + 4
    PT.text(cr, hint, k["sub"], x, y, k.soft, maxw=w, wrap=True)
    if pages > 1:
        pager(cr, ui, hits, x, y + hh, page, pages, lambda dd: ui.sheet_vpage(page + dd))


# ---- writing a sample again (FR-033): the same text, checked as usual, kept in its place


def sheet_redo_top(cr, ui, hits, w, h=None, head=True):
    """Write it again in the sheet: its head, the text, what happens to the old one, a
    failed check"""
    k = ui.theme
    if h:
        fill(cr, k, w, h)
    y = PG.body(cr, chrome(cr, ui, hits, w) if head else 0)
    y += SHEET_M
    land = not head
    x, cw = (SHEET_M + 20, w - 2 * SHEET_M - 40) if not land else (PAD, w - 2 * PAD)
    top = y
    y = sheet_head(cr, ui, hits, x, y + 16, cw, tabs=False)
    chip(cr, k, x, y, tr("Write it again"), ic="draw")
    y += 32 + 16
    _, _, o, smp = ui.opened()
    text = (smp or {}).get("text") or (o[4] if o else "")
    t = (tr("Write the same letter again, slowly and carefully. The old one stays until you keep this one.")
         if len(text) == 1 else
         tr("Write the same word again, slowly and carefully. The old one stays until you keep this one.")
         if " " not in text else
         tr("Write the same text again, slowly and carefully. The old one stays until you keep this one."))
    f = k["promptS"] if len(text) > 16 or cw < NARROW else k["prompt"]
    pw, ph = PT.measure(cr, text, f, maxw=cw, wrap=True)
    PT.text(cr, text, f, x, y, k.ink, maxw=cw, wrap=True)
    _, th = PT.measure(cr, t, k["sub"], maxw=cw - pw - 16, wrap=True)
    if cw - pw - 16 >= 200 and th < ph:
        PT.text(cr, t, k["sub"], x + pw + 16, y + ph - th - 6, k.ink, maxw=cw - pw - 16, wrap=True)
        y += ph + 12
    else:
        _, th = PT.text(cr, t, k["sub"], x, y + ph + 6, k.ink, maxw=cw, wrap=True)
        y += ph + 6 + th + 12
    shown = (ui.sheet.get("redo") or {}).get("shown")
    if shown:
        y += check_note(cr, ui, hits, x, y, cw, shown, redo=True) + 12
    PG.over(cr)                         # (the frame is the sheet's edge, not a foot)
    if head:
        sheet_frame(cr, k, w, top, h or (PG.height() if PG.active() else y + 1), top=True, bottom=False)
    return y


def sheet_redo_bottom(cr, ui, hits, w, h, canvas):
    """Clear, Cancel, Done and the sheet's foot -> height"""
    k = ui.theme
    fill(cr, k, w, h)
    PG.body(cr, 0)
    land = pages_land()
    x, cw = (SHEET_M + 20, w - 2 * SHEET_M - 40) if not land else (PAD, w - 2 * PAD)
    r = ui.sheet.get("redo") or {}
    has_ink = bool(canvas and canvas.strokes)
    free = not r.get("busy") and not r.get("shown")
    narrow = cw < NARROW
    by = 46 if narrow else 14
    bx = btns_right(cr, k, hits, x + cw, by, [
        (tr("Clear"), (lambda: canvas.clear()) if has_ink and free else None, False),
        (tr("Cancel"), ui.redo_cancel if not r.get("busy") else None, False),
        (tr("Done"), (lambda: ui.redo_done(canvas)) if has_ink and free else None, True)])
    line = tr("Checking it…") if r.get("busy") else tr("It is checked before it is saved")
    if narrow:
        PT.text(cr, line, k["sub"], x, 14, k.soft, maxw=cw)
    else:
        PT.text(cr, line, k["sub"], x, by + 15, k.soft, maxw=bx - x - 12, wrap=True)
    y = by + BTN_H + 14
    if ui.msg:
        PT.text(cr, ui.msg, k["sub"], x, y, k.ink, maxw=cw)
        y += 24
    y += sheet_foot(cr, ui, x, y, cw)
    y += 12 + SHEET_M
    PG.over(cr)
    if not land:
        sheet_frame(cr, k, w, 0, (h if PG.active() else y) - SHEET_M, top=False, bottom=True)
    return y


def sheet_write_top(cr, ui, hits, w, h=None, head=True):
    """Write more in the sheet: its head, how far the character is, the prompts"""
    k = ui.theme
    if h:
        fill(cr, k, w, h)
    y = PG.body(cr, chrome(cr, ui, hits, w) if head else 0)
    y += SHEET_M
    land = not head
    x, cw = (SHEET_M + 20, w - 2 * SHEET_M - 40) if not land else (PAD, w - 2 * PAD)
    top = y
    y = sheet_head(cr, ui, hits, x, y + 16, cw)
    c, n, d, inf, nv = sheet_info(ui)
    if n < FV.MIN:
        ch = 88
        PT.box(cr, x, y, cw, ch, k["cardR"], bg=k.paper, shadow=k["cardOnSh"])
        sx = x + 14
        for i in range(FV.MIN):
            if i < n:
                soft_box(cr, k, sx, y + 12, 56, 64)
                _, tth = PT.measure(cr, c, k.script % 34)
                PT.text(cr, c, k.script % 34, sx + 28, y + 12 + (64 - tth) / 2, k.ink, align=1)
            else:
                dashed_box(cr, k, sx, y + 12, 56, 64)
                _, tth = PT.measure(cr, str(i + 1), k["mono"])
                PT.text(cr, str(i + 1), k["mono"], sx + 28, y + 12 + (64 - tth) / 2, k.ink, align=1)
            sx += 64
        more = FV.MIN - n
        PT.text(cr, tr("%d more, and %s is in your hand") % (more, c), k["row"], sx + 8, y + 14, k.ink, weight=600,
                maxw=x + cw - sx - 22)
        PT.text(cr, tr("Write it carefully, on its own or in a word. Until then, Autograph uses the standard %s.") % c,
                k["sub"], sx + 8, y + 40, k.ink, maxw=x + cw - sx - 22, wrap=True)
        y += ch + 14
    wr = ui.writer
    prompts = (wr.best or {}).get("list") if wr and wr.best else None
    prompts = prompts or ui.sheet.get("prompts") or []
    done = (wr.best or {}).get("n", 0) if wr and wr.best else 0
    cx = x
    for i, p in enumerate(prompts):
        label = "%d %s" % (i + 1, p.text)
        cx += chip(cr, k, cx, y, label, on=i == done, done=i < done, outline=i != done) + 8
    y += 32 + 16
    p = wr.prompt if wr else None
    sh = wr.shown if wr else None
    if sh and sh.status == "check":
        # the ink didn't read as the prompt: Redo, Keep it or Skip before going on
        y += check_note(cr, ui, hits, x, y, cw, sh) + 12
    elif p is None or done >= len(prompts):
        _, th = PT.text(cr, tr("All %d written. Each counts for %s now.") % (len(prompts), c), k["row"], x, y, k.ink,
                        maxw=cw, wrap=True)
        y += th + 14
    else:
        pw, ph = PT.measure(cr, p.text, k["prompt"])
        PT.text(cr, p.text, k["prompt"], x, y, k.ink)
        how = tr("On its own, slowly and with care.") if p.text == c else tr("In a word, slowly and with care.")
        _, sh_ = PT.measure(cr, how, k["sub"])
        PT.text(cr, how, k["sub"], x + pw + 16, y + ph - sh_ - 6, k.ink, maxw=cw - pw - 16)
        y += ph + 12
    PG.over(cr)                         # (the frame is the sheet's edge, not a foot)
    if head:
        sheet_frame(cr, k, w, top, h or (PG.height() if PG.active() else y + 1), top=True, bottom=False)
    return y


def sheet_write_bottom(cr, ui, hits, w, h, canvas):
    """the prompt count, Clear, Skip, Next and the sheet's foot -> height"""
    k = ui.theme
    fill(cr, k, w, h)
    PG.body(cr, 0)
    land = pages_land()
    x, cw = (SHEET_M + 20, w - 2 * SHEET_M - 40) if not land else (PAD, w - 2 * PAD)
    wr = ui.writer
    has_ink = bool(canvas and canvas.strokes)
    checking = bool(wr and wr.shown and wr.shown.status == "check")
    prompts = ((wr.best or {}).get("list") if wr and wr.best else None) or []
    done = (wr.best or {}).get("n", 0) if wr and wr.best else 0
    live = bool(wr and wr.prompt is not None and done < len(prompts))
    narrow = cw < NARROW
    by = 46 if narrow else 14
    bx = btns_right(cr, k, hits, x + cw, by, [
        (tr("Clear"), (lambda: canvas.clear()) if has_ink and not checking else None, False),
        (tr("Skip"), ui.skip if live and not has_ink and not checking else None, False),
        (tr("Next"), (lambda: canvas.submit()) if live and has_ink and not checking else None, True)])
    line = (tr("Prompt %d of %d · each is saved as a careful sample") % (min(done + 1, len(prompts)), len(prompts))
            if prompts else "")
    if checking:
        line = tr("First redo it, keep it, or skip it.")
    if narrow:
        PT.text(cr, line, k["sub"], x, 14, k.ink, maxw=cw)
    else:
        PT.text(cr, line, k["sub"], x, by + 15, k.ink, maxw=bx - x - 12, wrap=True)
    y = by + BTN_H + 14
    if ui.msg:
        PT.text(cr, ui.msg, k["sub"], x, y, k.ink, maxw=cw)
        y += 24
    y += sheet_foot(cr, ui, x, y, cw)
    y += 12 + SHEET_M
    PG.over(cr)
    if not land:
        sheet_frame(cr, k, w, 0, (h if PG.active() else y) - SHEET_M, top=False, bottom=True)
    return y


def pages_land():
    return LAND[0]


def sheet_area(cr, k, w, h):
    """the writing area inside the sheet: the sheet's sides and the area's box"""
    cr.save()
    PT.fill(cr, SHEET_M, 0, 1.5, h, k.ink)
    PT.fill(cr, w - SHEET_M - 1.5, 0, 1.5, h, k.ink)
    cr.restore()
    PT.box(cr, SHEET_M + 20, 4, w - 2 * SHEET_M - 40, h - 8, k["cardR"], bg=None, shadow=k.edge(k.ink))


# ---------------------------------------------------------------- Contribute


def donate_page(cr, ui, hits, w, h):
    k = ui.theme
    fill(cr, k, w, h)
    y = PG.body(cr, chrome(cr, ui, hits, w))
    lic, n, donor = ui.donation
    on = bool(ui.state.donating and lic)
    cw = w - 2 * PAD
    by = h - 20 - BTN_H
    if ui.picking_licence:
        y = page_head(cr, k, PAD, y + 18, cw, tr("Contribute"), tr("How may others use your samples?"),
                      tr("Pick a licence for your contribution. Both let anyone use it. You choose once."), small=True, keep_lead=True)
        licence_cards(cr, ui, hits, PAD, y, cw, ui.licence_pick, ui.pick_licence)
        ends(cr, ui, by)
        btns_right(cr, k, hits, w - PAD, by, [
            (tr("Cancel"), ui.cancel_licence, False),
            (tr("Turn on contributing"), (lambda: ui.donating(True, ui.licence_pick)) if ui.licence_pick else None, True)])
        return
    if on and ui.reviewing:
        return earlier_review(cr, ui, hits, w, h, y)
    g = ui.guest
    never = GNEVER if g else NEVER
    holds = GHOLDS if g else HOLDS
    if not on:
        y = page_head(cr, k, PAD, y + 18, cw, tr("Contribute"), tr("Help the reader work for everyone"),
                      tr("The handwriting reader is open source. It learns from handwriting people choose to contribute. "
                      "Contributing is off unless you turn it on") + (tr(", here.") if g else "."), small=True)
        card(cr, k, PAD, y, cw, 62)
        icon(cr, "toggle_off", 26, PAD + 28, y + 31, k.ink)
        PT.text(cr, tr("Contributing is off"), k["row"], PAD + 54, y + 10, k.ink, weight=600)
        PT.text(cr, tr("Nothing is copied for contributing. Your samples stay in your session.") if g else
                tr("Nothing is copied for contributing. Your samples stay yours."), k["sub"], PAD + 54, y + 34, k.soft, maxw=cw - 70)
        y = holds_lists(cr, k, PAD, y + 76, cw, never=never, holds=holds) + 14
        y = how_note(cr, k, PAD, y, cw, "folder", tr("Nothing is sent automatically. When you choose, your contribution is saved as one file in this tablet’s Documents, and the owner sends it to the project.") if g else
                     tr("Nothing is sent automatically. When you choose, the app saves your contribution as one file in your Documents, and you send it yourself.")) + 14
        y = donor_row(cr, ui, hits, PAD, y, cw, donor)
        if g:
            n_ = len(ui.samples)
            chevron_row(cr, k, hits, PAD, y, cw, "grid_view", tr("Your samples"), n_samples(n_) +
                        tr(". Look at one, delete or export them."), lambda: ui.go("samples"), shaded=False)
        PG.foot(cr, by - 34, strict=True)               # (the way to turn it on stays; the body above it is split if it runs into it)
        ends(cr, ui, by)
        msg_line(cr, ui, by - 30, w)
        bw = btn_w(cr, k, tr("Turn on…"))
        btn(cr, k, hits, w - PAD - bw, by, tr("Turn on…"), ui.turn_on, w=bw)
        return
    y = page_head(cr, k, PAD, y + 18, cw, tr("Contribute"), tr("Thank you for contributing"),
                  None if ui.saved or g else tr("Every sample you save for a prompt the app shows is added. You can add earlier samples below."), small=True, land_hide=True)
    if ui.saved:
        # right after saving, which file was saved for whom (spec 002 FR-021)
        folder = os.path.basename(os.path.dirname(ui.saved))
        t1 = (tr("Saved as %s, for %s") % (os.path.basename(ui.saved), ui.session.name) if g else
              tr("Saved as %s") % os.path.basename(ui.saved))
        t2 = (tr("In Documents › %s, next to the owner’s. Your next contribution starts empty, with the same licence and number.") % folder if g else tr("In Documents › %s. Send it to the project when you like.") % folder)
        _, h1 = PT.measure(cr, t1, k["row"], maxw=cw - 70)
        _, h2 = PT.measure(cr, t2, k["sub"], maxw=cw - 70, wrap=True)
        ch = h1 + h2 + 26
        card(cr, k, PAD, y, cw, ch)
        icon(cr, "check_circle", 24, PAD + 26, y + ch / 2, k.ink)
        PT.text(cr, t1, k["row"], PAD + 52, y + 10, k.ink, maxw=cw - 70)
        PT.text(cr, t2, k["sub"], PAD + 52, y + 14 + h1, k.soft, maxw=cw - 70, wrap=True)
        y += ch + 14
    on_t = tr("%s (%s). New samples are added as you write") % licence_said(lic) + (tr("; Finish saves them.") if g else ".")
    _, oh = PT.measure(cr, on_t, k["sub"], maxw=cw - 190, wrap=True)
    bh = max(76, oh + 58)
    soft_box(cr, k, PAD, y, cw, bh)
    icon(cr, "volunteer_activism", 26, PAD + 28, y + bh / 2, k.ink)
    PT.text(cr, tr("Contributing is on"), k["row"], PAD + 54, y + 16, k.ink, weight=600)
    PT.text(cr, on_t, k["sub"], PAD + 54, y + 42, k.soft, maxw=cw - 190, wrap=True)
    PT.text(cr, str(n), k["num"], PAD + cw - 18, y + bh / 2 - 26, k.ink, align=2)
    PT.text(cr, P_(n, "sample", "samples"), k["mono"], PAD + cw - 18, y + bh / 2 + 12, k.ink, align=2)
    y += bh + 14
    # what a contribution holds: shown when there is room for it (it was shown before turning on)
    y = donor_row(cr, ui, hits, PAD, y, cw, donor)
    items = [(tr("Erase contribution"), ui.ask_erase_donation if n else None, False), (tr("Turn off"), ui.ask_turn_off, False),
             (tr("Save as a file"), ui.write_donation if n else None, True)]
    top = by - (len(btn_rows(cr, k, items, w - PAD)) - 1) * (BTN_H + 10)    # the buttons' highest row (two when one runs off the window)
    # a guest's own samples (beneath this tab, spec 002 FR-018) and the earlier ones, side by side
    rows = []
    if g:
        n_ = len(ui.samples)
        rows.append(("grid_view", tr("Your samples"), (tr("%d. Look at, delete or export them.") % n_) if ui.earlier else
                     n_samples(n_) + tr(". Look at one, delete or export them."), lambda: ui.go("samples")))
    if ui.earlier:
        e = len(ui.earlier)
        rows.append(("add_to_photos", tr("Add earlier samples"),
                     P_(e, "%d sample written before contributing is not in it. Look through them, if you like.",
                        "%d samples written before contributing are not in it. Look through them, if you like.") % e, ui.review_earlier))
    rw_ = (cw - 12 * (len(rows) - 1)) / max(len(rows), 1)
    rh = max((chevron_h(cr, k, rw_, sub) for _, _, sub, _ in rows), default=0)
    rest = (rh + 12 if rows else 0) + 30
    probe = cairo.Context(cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None))
    if holds_lists(probe, k, PAD, y, cw, never=never, holds=holds) + 14 + rest <= top - 10:
        y = holds_lists(cr, k, PAD, y, cw, never=never, holds=holds) + 14
    for i, (ic, name, sub, fn) in enumerate(rows):
        chevron_row(cr, k, hits, PAD + i * (rw_ + 12), y, rw_, ic, name, sub, fn, shaded=False, min_h=rh)
    y += rh + 12 if rows else 0
    ends(cr, ui, top)
    msg_line(cr, ui, top - 30, w)
    btns_right(cr, k, hits, w - PAD, by, items, room=w - PAD)


def donor_label(donor):
    """the contributor number as shown: its first eight characters"""
    d = donor.replace("-", "").upper()
    return d[:4] + "-" + d[4:8]


def donor_row(cr, ui, hits, x, y, w, donor):
    """the contributor number, the owner's and each writer's shown alike (spec 002 FR-020),
    and a way to count as another writer from now on"""
    if not donor:
        return y
    k = ui.theme
    sub = tr("Your contributions carry this number instead of your name. It says nothing about you.")
    bw = btn_w(cr, k, tr("Get a new one"))
    tw = w - 56 - bw - 26
    _, th = PT.measure(cr, sub, k["sub"], maxw=tw, wrap=True)
    nw, nh = PT.measure(cr, tr("Your contributor number"), k["row"])
    ch = max(64, nh + th + 20)
    PT.box(cr, x, y, w, ch, k["cardR"], bg=k.paper, shadow=k["cardFlat"])
    tw_, th_ = PT.measure(cr, "#", k["row"], weight=600)
    PT.text(cr, "#", k["row"], x + 29 - tw_ / 2, y + (ch - th_) / 2, k.ink, weight=600)
    PT.text(cr, tr("Your contributor number"), k["row"], x + 56, y + 8, k.ink, maxw=tw)
    PT.text(cr, donor_label(donor), k["mono"], x + 66 + nw, y + 10, k.ink)
    PT.text(cr, sub, k["sub"], x + 56, y + 10 + nh, k.soft, maxw=tw, wrap=True)
    btn(cr, k, hits, x + w - 8 - bw, y + (ch - 44) / 2, tr("Get a new one"), ui.ask_new_donor, w=bw, h=44)
    return y + ch + 14


def earlier_review(cr, ui, hits, w, h, y):
    """the prompted samples kept before contributing was on: a tap leaves one out; Not now adds none"""
    k = ui.theme
    cw = w - 2 * PAD
    total = len(ui.earlier)
    y = page_head(cr, k, PAD, y + 18, cw, tr("Contribute"), tr("Add your earlier samples too?"),
                  P_(total, "You have already written %d sample for the app’s prompts. Tap any you want to leave out. If you choose Not now, none are added. You can come back here later.",
                     "You have already written %d samples for the app’s prompts. Tap any you want to leave out. If you choose Not now, none are added. You can come back here later.") % total,
                  small=True, keep_lead=True)
    cols = grid_cols(w)
    gap = 10
    tw = (w - 2 * PAD - gap * (cols - 1)) / cols
    th = 74
    by = h - 20 - BTN_H
    rows = max(1, int((by - y - 150) // (th + gap)))
    per = cols * rows
    pages = max(1, (total + per - 1) // per)
    ui.ep = min(ui.ep, pages - 1)
    shown = ui.earlier[ui.ep * per:(ui.ep + 1) * per]
    ui.want_inks([e[0] for e in shown])
    for i, (sid, t, text) in enumerate(shown):
        inside = sid not in ui.earlier_out
        sample_tile(cr, ui, hits, PAD + (i % cols) * (tw + gap), y + (i // cols) * (th + gap), tw, th, sid, t, text,
                    lambda sid=sid: ui.flip_earlier(sid), sel=inside)
    y += rows * (th + gap) + 4
    if pages > 1:
        pager(cr, ui, hits, PAD, y, ui.ep, pages, ui.earlier_page)
    keep = total - len(ui.earlier_out)
    PT.text(cr, tr("%d of %d to add") % (keep, total), k["sub"], w - PAD, y + 15, k.soft, align=2)
    y += BTN_H + 14
    how_note(cr, k, PAD, y, cw, "info", tr("Only samples written for the app’s prompts are listed here. Words from your own list and everyday writing can only be added one at a time in Samples."))
    PG.foot(cr, by - 10)
    btns_right(cr, k, hits, w - PAD, by, [
        (tr("Not now"), ui.close_review, False),
        (P_(keep, "Add %d sample", "Add %d samples") % keep if keep else tr("Add none"),
         ui.add_earlier if keep else ui.close_review, True)])


# ---------------------------------------------------------------- other writers (spec 002 FR-014 to FR-025)


OTHER_NOTES = (("lock", N_("Kept apart"), N_("Their samples never mix with yours or anyone else’s, and the tablet does not learn from them.")),
               ("volunteer_activism", N_("Contributing is their choice"), N_("Only the writer can turn it on, in their own "
                "session.")),
               ("label", N_("The name stays on this tablet"), N_("It only appears in this list, never in a sample, export or contribution.")),
               ("lock_open", N_("No password"), N_("Anyone holding the tablet can open any writer’s session. Finish, in their session, returns to yours.")))


def n_samples(n):
    return P_(n, "%d sample", "%d samples") % n


def writer_sub(ui, wid):
    n, _, on = ui.wcounts.get(wid, (0, 0, False))
    t = n_samples(n) if n else tr("No samples yet")
    return t + tr(" · contributing") if on else t


def others_page(cr, ui, hits, w, h):
    """Someone else writes: each writer with their samples, open, rename, remove; Add a
    writer; what a writer is, said plainly"""
    k = ui.theme
    fill(cr, k, w, h)
    y = PG.body(cr, head(cr, ui, hits, w))
    land = w > h
    cw = w - 2 * PAD
    y = page_head(cr, k, PAD, y + 18, cw, tr("Other writers") if k.sentence else tr("other writers"),
                  tr("Someone else writes"), tr("Let family or friends write here too. Each person has their own samples and contribution, separate from yours."), small=True, keep_lead=True)
    nw = 340 if land else cw
    lw = cw - nw - 24 if land else cw
    items = ui.writers.items
    lbl(cr, k, tr("Writers"), PAD, y)
    if items:
        PT.text(cr, tr("%d besides you") % len(items), k["sub"], PAD + lw, y - 2, k.soft, align=2)
    y0 = y = y + 26
    by = h - 20 - BTN_H
    if not items:
        t = tr("Add a writer whenever someone wants to write here.")
        _, th = PT.measure(cr, t, k["sub"], maxw=lw - 110, wrap=True)
        bh = max(88, th + 60)
        card(cr, k, PAD, y, lw, bh)
        icon(cr, "group", 52, PAD + 44, y + bh / 2, k.ink)
        PT.text(cr, tr("No other writers yet"), k["row"], PAD + 88, y + (bh - th) / 2 - 14, k.ink, maxw=lw - 110)
        PT.text(cr, t, k["sub"], PAD + 88, y + (bh - th) / 2 + 12, k.soft, maxw=lw - 110, wrap=True)
        y += bh + 14
    else:
        rh = 68
        # as many rows as fit above the notes (portrait) or the Back button (landscape)
        room = (by - 20 - y) if land else (by - 24 - y - 66 - notes_height(cr, k, nw))
        per = max(1, int(room // rh))
        sep(cr, k, PAD, y, lw)
        for it in items[:per]:
            wid = it["id"]
            PT.box(cr, PAD, y + 1, lw, rh - 2, "0", bg=k.paper)
            icon(cr, "person", 26, PAD + 18, y + rh / 2, k.ink)
            tw = lw - 200
            PT.text(cr, it["name"], k["row"], PAD + 46, y + 12, k.ink, weight=600, maxw=tw)
            PT.text(cr, writer_sub(ui, wid), k["sub"], PAD + 46, y + 38, k.soft, maxw=tw)
            icon(cr, "chevron_right", 24, PAD + lw - 126, y + rh / 2, k.ink)
            hits.add(PAD, y, lw - 116, rh, lambda wid=wid: ui.open_writer(wid))
            btn(cr, k, hits, PAD + lw - 102, y + 10, "", lambda wid=wid: ui.ask_name(wid), icon_name="edit", w=48)
            btn(cr, k, hits, PAD + lw - 48, y + 10, "", lambda wid=wid: ui.ask_remove(wid), icon_name="delete", w=48)
            y += rh
            sep(cr, k, PAD, y, lw)
        if len(items) > per:
            PT.text(cr, tr("and %d more") % (len(items) - per), k["sub"], PAD, y + 8, k.soft)
            y += 30
        y += 14
    btn(cr, k, hits, PAD, y, tr("Add a writer"), ui.ask_name, pri=not items, icon_name="person_add", h=52)
    nx, ny = (PAD + lw + 24, y0 - 26) if land else (PAD, y + 52 + 18)
    other_notes(cr, k, nx, ny, nw)
    ends(cr, ui, by)
    btn(cr, k, hits, PAD, by, tr("Back to your writing"), lambda: ui.go("write"), icon_name="arrow_back")
    msg_line(cr, ui, by - 30, w)
    PG.over(cr)
    if ui.naming:
        name_dialog(cr, ui, hits, w, h)
    elif ui.removing:
        remove_dialog(cr, ui, hits, w, h)


def notes_height(cr, k, w):
    return other_notes(_probe(), k, 0, 0, w)


def _probe():
    return cairo.Context(cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None))


def other_notes(cr, k, x, y, w):
    """the side card: what a writer is -> its height"""
    hs = []
    for ic, label, sub in OTHER_NOTES:
        label, sub = tr(label), tr(sub)
        _, h1 = PT.measure(cr, label, k["row"], maxw=w - 76)
        _, h2 = PT.measure(cr, sub, k["sub"], maxw=w - 76, wrap=True)
        hs.append(h1 + h2 + 20)
    total = sum(hs) + 8
    PT.box(cr, x, y, w, total, k["cardR"], bg=k.sheet)
    yy = y + 4
    for i, (ic, label, sub) in enumerate(OTHER_NOTES):
        label, sub = tr(label), tr(sub)
        if i:
            sep(cr, k, x + 18, yy, w - 36)
        icon(cr, ic, 22, x + 30, yy + 18, k.ink)
        _, h1 = PT.text(cr, label, k["row"], x + 56, yy + 8, k.ink, maxw=w - 76)
        PT.text(cr, sub, k["sub"], x + 56, yy + 10 + h1, k.soft, maxw=w - 76, wrap=True)
        yy += hs[i]
    return total


NAME_ERR = {"taken": N_("There’s already a writer called “%s”. Pick another name."),
            "long": N_("That’s more than 40 characters. Pick a shorter name.")}


def name_dialog(cr, ui, hits, w, h):
    """a writer's name, in the page's upper half (the keyboard takes the lower): a private
    field, 1 to 40 characters, unique (FR-014); the window puts its field over the box"""
    k = ui.theme
    n = ui.naming
    hits.add(0, 0, w, h, lambda: None)
    fill(cr, k, w, h)
    head(cr, ui, hits, w)
    hh = PT.px(k["headH"])
    dw = w - 2 * PAD
    x, y = PAD, hh + 20
    rename = n["kind"] == "rename"
    old = ui.writers.name(n["id"]) if rename else None
    prob = ui.name_problem()
    note = (tr("Only the name changes. Their samples, contribution and number stay the same.") if rename else
            tr("1 to 40 characters. It only appears in this list, never in a sample, export or contribution."))
    err = tr(NAME_ERR[prob]).replace("%s", n["text"].strip()) if prob in NAME_ERR else None
    _, nh = PT.measure(cr, note, k["sub"], maxw=dw - 44, wrap=True)
    eh = PT.measure(cr, err, k["row"], weight=600, maxw=dw - 80, wrap=True)[1] + 12 if err else 0
    dh = 20 + 34 + 26 + 56 + 14 + eh + nh + 16 + BTN_H + 20
    PT.box(cr, x, y, dw, dh, k["cardR"], bg=k.paper, shadow=k["dialogSh"])
    PT.text(cr, tr("Rename %s") % old if rename else tr("A new writer"), k["row"], x + 22, y + 20, k.ink, weight=600, maxw=dw - 44)
    yy = y + 62
    lbl(cr, k, tr("Name"), x + 22, yy)
    yy += 22
    fw = dw - 44
    PT.box(cr, x + 22, yy, fw, 56, k["btnR"], bg=k.paper, shadow="inset 0 0 0 2px " + k.ink)
    pw, ph = PT.measure(cr, tr("Private"), k["sub"])
    PT.text(cr, tr("Private"), k["sub"], x + 22 + fw - 12 - pw, yy + (56 - ph) / 2, k.soft)
    icon(cr, "lock", 18, x + 22 + fw - 24 - pw, yy + 28, k.soft)
    ui.name_rect = (x + 26, yy + 4, fw - pw - 52, 48)
    if ui.demo:                          # the drawn screens show the typed name (the window's field does)
        PT.text(cr, n["text"], k["row"], x + 38, yy + 15, k.ink, maxw=fw - pw - 70)
    yy += 56 + 14
    if err:
        icon(cr, "error", 22, x + 33, yy + 12, k.ink)
        PT.text(cr, err, k["row"], x + 54, yy, k.ink, weight=600, maxw=dw - 80, wrap=True)
        yy += eh
    PT.text(cr, note, k["sub"], x + 22, yy, k.soft, maxw=dw - 44, wrap=True)
    btns_right(cr, k, hits, x + dw - 22, y + dh - 20 - BTN_H, [
        (tr("Cancel"), ui.cancel_name, False),
        (tr("Use this name") if rename else tr("Add writer"), ui.use_writer_name if not prob else None, True)])
    kb = 230 if w > h else 330
    PT.box(cr, PAD, h - 20 - kb, dw, kb, k["cardR"], bg=k.sheet, shadow=k["cardFlat"])
    icon(cr, "keyboard", 28, w / 2, h - 20 - kb / 2 - 30, k.ink)
    PT.text(cr, tr("The keyboard opens here as it does for a password:"), k["sub"], w / 2, h - 20 - kb / 2 - 6, k.soft, align=1)
    PT.text(cr, tr("it gives no suggestions and learns nothing from what you type."), k["sub"], w / 2, h - 20 - kb / 2 + 20, k.soft,
            align=1)


def remove_dialog(cr, ui, hits, w, h):
    """what goes for good and what stays (FR-023); Save their contribution first while one is
    not saved, the question staying open after it"""
    k = ui.theme
    rm = ui.removing
    who = rm["name"]
    goes = [(P_(rm["samples"], "Their %d sample", "Their %d samples") % rm["samples"]) if rm["samples"] else
            tr("Their samples (none yet)")]
    if rm["unsaved"]:
        goes.append(tr("Their contribution is not saved as a file yet: %s") % n_samples(rm["unsaved"]))
    if rm["donor"]:
        goes.append(tr("Their contributor number"))
    goes.append(tr("How far they are through the prompts"))
    f = rm["files"]
    stays = [P_(f, "The %d contribution file already saved for them in Documents › %s",
                "The %d contribution files already saved for them in Documents › %s") % (f, CONTRIB) if f else
             tr("Contribution files saved earlier, in Documents › %s") % CONTRIB, tr("Your own samples, and every other writer’s")]
    saved = (tr("Saved %s for %s in Documents › %s.") % (os.path.basename(rm["saved"]), who, CONTRIB)) if rm["saved"] else None
    dw = w - 2 * PAD
    tw = dw - 44 - 30

    def rows_h(items):
        return sum(PT.measure(cr, t, k["sub"], maxw=tw, wrap=True)[1] + 8 for t in items)
    sh = PT.measure(cr, saved, k["sub"], maxw=dw - 44 - 50, wrap=True)[1] + 22 + 12 if saved else 0
    acts = [(tr("Cancel"), ui.cancel_remove, False)] + (
        [(tr("Save their contribution first"), ui.save_for_removal, False)] if rm["unsaved"] else []) + [
        (tr("Remove"), ui.remove_writer, True)]
    rows = len(btn_rows(cr, k, acts, PAD + dw - 22))     # two rows when one runs off the window (a large text)
    dh = 20 + 34 + sh + 24 + rows_h(goes) + 12 + 24 + rows_h(stays) + 16 + BTN_H + 20 + (rows - 1) * (BTN_H + 10)
    hits.add(0, 0, w, h, lambda: None)
    x, y = PAD, h - 20 - dh
    PT.box(cr, x, y, dw, dh, k["cardR"], bg=k.paper, shadow=k["dialogSh"])
    PT.text(cr, tr("Remove %s?") % who, k["row"], x + 22, y + 20, k.ink, weight=600, maxw=dw - 44)
    yy = y + 54
    if saved:
        bh = sh - 12
        PT.box(cr, x + 22, yy, dw - 44, bh, k["cardR"], bg=k.sheet)
        icon(cr, "check_circle", 22, x + 44, yy + bh / 2, k.ink)
        PT.text(cr, saved, k["sub"], x + 66, yy + 11, k.ink, maxw=dw - 44 - 50, wrap=True)
        yy += sh
    for head_, items, ic in ((tr("Goes for good"), goes, "remove"), (tr("Stays as it is"), stays, "check")):
        lbl(cr, k, head_, x + 22, yy)
        yy += 24
        for t in items:
            icon(cr, ic, 20, x + 32, yy + 10, k.ink)
            _, th = PT.text(cr, t, k["sub"], x + 52, yy, k.ink, maxw=tw, wrap=True)
            yy += th + 8
        yy += 12
    btns_right(cr, k, hits, x + dw - 22, y + dh - 20 - BTN_H, acts, room=x + dw - 22)


CONTRIB = "Handwriting contributions"


def done_note(cr, ui, hits, x, y, w):
    """after Finish, on the owner's Write page: what was saved for whom, that the writer is
    kept, Remove beside it (FR-022) -> its height"""
    k = ui.theme
    d = ui.done
    who = d["name"]
    if d.get("busy"):
        text = tr("Saving what %s wrote…") % who
    elif d.get("error"):
        text = tr("Their contribution couldn’t be saved: %s. %s stays for next time.") % (d["error"], who)
    elif d["saved"]:
        text = tr("Saved %s for %s in Documents › %s. %s stays for next time.") % (
            os.path.basename(d["saved"]), who, CONTRIB, who)
    else:
        n = d["samples"] or 0
        text = (tr("Nothing to save. ") if d.get("donating", True) else tr("Nothing to save: %s isn’t contributing. ") % who) + \
            P_(n, "Their %d sample is saved for next time.", "Their %d samples are saved for next time.") % n
    bw = btn_w(cr, k, tr("Remove")) + btn_w(cr, k, tr("OK")) + 10
    narrow = w < 560
    tw = w - 32 - 40 - (0 if narrow else bw + 16)
    _, t1 = PT.measure(cr, tr("%s has finished") % who, k["row"], weight=600, maxw=tw)
    _, t2 = PT.measure(cr, text, k["sub"], maxw=tw, wrap=True)
    nh = max(BTN_H, t1 + t2 + 4) + 24 + (BTN_H + 12 if narrow else 0)
    PT.box(cr, x, y, w, nh, k["cardR"], bg=k.paper, shadow=k["noteSh"])
    icon(cr, "check_circle" if d["saved"] else "person", 26, x + 30, y + 12 + (nh - (BTN_H + 12 if narrow else 0) - 24) / 2,
         k.ink)
    PT.text(cr, tr("%s has finished") % who, k["row"], x + 56, y + 12, k.ink, weight=600, maxw=tw)
    PT.text(cr, text, k["sub"], x + 56, y + 14 + t1, k.soft, maxw=tw, wrap=True)
    btns_right(cr, k, hits, x + w - 14, y + nh - 12 - BTN_H if narrow else y + (nh - BTN_H) / 2, [
        (tr("Remove"), (lambda: ui.ask_remove(d["id"])) if not d.get("busy") else None, False), (tr("OK"), ui.close_done, False)])
    return nh


# ---------------------------------------------------------------- the whole window


def loading_page(cr, ui, hits, w, h):
    k = ui.theme
    fill(cr, k, w, h)
    y = head(cr, ui, hits, w)
    PT.text(cr, ui.msg or tr("Loading…"), k["row"], PAD, y + 24, k.soft, maxw=w - 2 * PAD, wrap=True)


from . import home as HOME  # noqa: E402  (home draws with this module's parts)

PAGES = {"home": lambda *a: HOME.home_page(*a), "workshop": lambda *a: HOME.workshop_page(*a),
         "letters": lambda *a: HOME.letters_page(*a), "see": lambda *a: HOME.see_page(*a),
         "samples": samples_page, "coverage": coverage_page, "font": font_page, "learn": learn_page, "donate": donate_page,
         "others": others_page, "models": M.models_page}


def paint_full(cr, ui, hits, w, h):
    LAND[0] = w > h
    if not ui.loaded:
        page = loading_page
    elif ui.page == "wizard":
        page = wizard_page
    elif ui.lang_open:
        page = lang_page
    elif ui.sets_open:
        page = sets_page
    else:
        page = PAGES.get(ui.page, samples_page)
    paged(cr, ui, hits, w, h, "full", lambda c, hh: page(c, ui, hh, w, h))
    if ui.confirm:
        title, text, yes, fn, *keep = ui.confirm
        cr.set_source_rgba(1, 1, 1, 0.6)
        cr.paint()
        dialog(cr, ui.theme, hits, w, h, title, text,
               [(keep[0] if keep else tr("Cancel"), ui.cancel_confirm, False), (yes, fn, True)])
