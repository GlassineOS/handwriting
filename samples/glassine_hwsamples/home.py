# SPDX-License-Identifier: GPL-2.0-or-later
"""The warm app's pages (spec 011): home with its one invitation and four doors, the workshop's
entry, My letters, See it in my hand, and the sheets of Neaten my writing and Write something.
The look is the GlassineOS look (pages.py's components); what is shown, in which order and in
which tone is warm.py's. None of these pages shows a count, a chart, a table, an error rate or a
setting on home (FR-001): the workshop holds those."""
from glassine_ui import paint as PT

from . import fontview as FV, paging as PG, warm as W
from .look import BTN_H, PAD, btn, btn_w, btns_right, card, chevron_row, icon, lbl, page_head, sep, soft_box
from . import pages as PGS

DOOR_ICONS = {"neat": "edit_note", "letters": "draw", "see": "auto_stories", "write": "stylus_note"}
HOME_SUB = "Your handwriting"
LETTERS = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"
SHEET_SENTENCE = "The quick brown fox jumps over the lazy dog."


def fill(cr, ui, w, h):
    PT.fill(cr, 0, 0, w, h, ui.theme.paper)


def page_end(cr, ui, y):
    """the page's last row: one paper-coloured pixel below its last tap target, so that a page that
    runs only a little off its window (paging.SLACK) is split instead of hanging a button over the edge;
    -> y"""
    PT.fill(cr, 0, y + 12, 1, 1, ui.theme.paper)
    return y


# ---------------------------------------------------------------- the way home (no tab bar, FR-005)

HOME_H = 56


def home_bar(cr, ui, hits, w, y):
    """the row under the head on every page but home: the way back to home, and from a page
    of the app the way into the workshop; -> the y below"""
    k = ui.theme
    PT.fill(cr, 0, y, w, HOME_H, k.paper)
    bh = 44
    by = y + (HOME_H - bh) / 2
    bw = btn_w(cr, k, "Home", "arrow_back")
    btn(cr, k, hits, PAD, by, "Home", ui.go_home, icon_name="arrow_back", w=bw, h=bh)
    if not ui.guest and ui.page != "workshop":
        ww = btn_w(cr, k, "Workshop", "build")
        btn(cr, k, hits, w - PAD - ww, by, "Workshop", ui.open_workshop, icon_name="build", w=ww, h=bh)
    sep(cr, k, 0, y + HOME_H - 1, w)
    return y + HOME_H


def quiet_line(cr, ui, x, y, w):
    """FR-029: one quiet line; -> its height"""
    k = ui.theme
    icon(cr, "lock", 20, x + 10, y + 12, k.soft)
    _, th = PT.text(cr, W.QUIET, k["sub"], x + 30, y, k.soft, maxw=w - 30, wrap=True)
    return th


# ---------------------------------------------------------------- home

def note_card(cr, ui, hits, x, y, w, n):
    """a waiting note, once (FR-026): its words, the letters it is about drawn from the font, and a way
    to see more where it leads to the workshop (FR-022) -> height"""
    k = ui.theme
    tw = w - 64
    _, th = PT.measure(cr, n.text, k["row"], maxw=tw, wrap=True)
    lh = 0
    model = PGS.preview_model(ui) if n.chars else None
    xh = 26
    if n.chars:
        lh = xh * 2.4
    more = n.kind == "recognizer"
    h = 18 + th + (14 + lh if lh else 0) + (BTN_H + 14 if more else 0) + 18
    soft_box(cr, k, x, y, w, h)
    icon(cr, "check_circle" if n.kind != "need" else "info", 24, x + 30, y + 18 + 12, k.ink)
    PT.text(cr, n.text, k["row"], x + 56, y + 18, k.ink, maxw=tw, wrap=True)
    yy = y + 18 + th + 14
    if lh:
        text = " ".join(n.chars)
        if model:
            PGS.draw_hand(cr, k, model, text, x + 56, yy + xh * 1.6, xh, tw)
        else:
            PT.text(cr, text, k["prompt"], x + 56, yy, k.ink, maxw=tw)
        yy += lh
    if more:
        btn(cr, k, hits, x + 56, yy, "See how it changed", ui.open_learn)
    return h


def invitation_card(cr, ui, hits, x, y, w, inv):
    """the one invitation (FR-003): a plain reason, a tap that goes straight into the play, and Not now"""
    k = ui.theme
    tw = w - 48
    _, h1 = PT.measure(cr, inv["text"], k["promptS"], maxw=tw, wrap=True)
    _, h2 = PT.measure(cr, inv["reason"], k["sub"], maxw=tw, wrap=True)
    bw = btn_w(cr, k, "Let’s go", "play_arrow")
    nw = btn_w(cr, k, "Not now")
    h = 22 + h1 + 8 + h2 + 16 + BTN_H + 20
    card(cr, k, x, y, w, h, on=True)
    PT.text(cr, inv["text"], k["promptS"], x + 24, y + 22, k.ink, maxw=tw, wrap=True)
    PT.text(cr, inv["reason"], k["sub"], x + 24, y + 22 + h1 + 8, k.soft, maxw=tw, wrap=True)
    by = y + 22 + h1 + 8 + h2 + 16
    btn(cr, k, hits, x + 24, by, "Let’s go", ui.accept_invitation, pri=True, icon_name="play_arrow", w=bw)
    btn(cr, k, hits, x + 24 + bw + 10, by, "Not now", ui.decline_invitation, w=nw)
    return h


def doors(cr, ui, hits, x, y, w):
    """the four doors in their order, each with a short phrase (FR-004); one touch opens its play -> the y below"""
    k = ui.theme
    have = ui.door_ready()
    for did, name, phrase, empty in W.DOORS:
        if ui.guest and did != "write":
            continue
        sub = phrase if have.get(did, True) else empty
        h = chevron_row(cr, k, hits, x, y, w, DOOR_ICONS[did], name, sub, lambda d=did: ui.open_door(d))
        y += h + 10
    return y


def home_page(cr, ui, hits, w, h):
    k = ui.theme
    fill(cr, ui, w, h)
    y = PGS.head(cr, ui, hits, w, HOME_SUB)
    y = PG.body(cr, y)
    hm = ui.home or {}
    y += 22
    if ui.done and not ui.guest:                         # after Finish: what was saved for whom (spec 002 FR-022)
        y += PGS.done_note(cr, ui, hits, PAD, y, w - 2 * PAD) + 20
    _, th = PT.text(cr, hm.get("greeting", ""), k["promptS"], PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
    y += th + 20
    inv = hm.get("invite")
    if inv:
        y += invitation_card(cr, ui, hits, PAD, y, w - 2 * PAD, inv) + 18
    note = hm.get("note")
    if note and not ui.guest:
        y += note_card(cr, ui, hits, PAD, y, w - 2 * PAD, note) + 18
    y = doors(cr, ui, hits, PAD, y, w - 2 * PAD) + 14
    sep(cr, k, PAD, y, w - 2 * PAD)
    y += 18
    y += quiet_line(cr, ui, PAD, y, w - 2 * PAD) + 16
    if not ui.guest:
        bw = btn_w(cr, k, "Workshop", "build")
        btn(cr, k, hits, PAD, y, "Workshop", ui.open_workshop, icon_name="build", w=bw)
        y += BTN_H + 8
    else:                                                # a guest keeps the way to contribute (spec 002 FR-018)
        bw = btn_w(cr, k, "Contribute", "public")
        btn(cr, k, hits, PAD, y, "Contribute", lambda: ui.go("donate"), icon_name="public", w=bw)
        y += BTN_H + 8
    return page_end(cr, ui, y + 16)


# ---------------------------------------------------------------- the workshop

def switch_row(cr, ui, hits, x, y, w, label, sub, on, fn):
    k = ui.theme
    _, h2 = PT.measure(cr, sub, k["sub"], maxw=w - 110, wrap=True)
    h = max(62, 26 + 22 + h2)
    card(cr, k, x, y, w, h)
    PT.text(cr, label, k["row"], x + 18, y + 13, k.ink, maxw=w - 110)
    PT.text(cr, sub, k["sub"], x + 18, y + 36, k.soft, maxw=w - 110, wrap=True)
    btn(cr, k, hits, x + w - 96, y + (h - 44) / 2, "On" if on else "Off", fn, pri=on, w=80, h=44)
    return h


def workshop_page(cr, ui, hits, w, h):
    """FR-027: the machinery, a step behind home; its first page carries the quiet line (FR-029) and
    "since last time" (FR-026)"""
    k = ui.theme
    fill(cr, ui, w, h)
    y = PGS.head(cr, ui, hits, w, "Workshop")
    y = home_bar(cr, ui, hits, w, y)
    y = PG.body(cr, y)
    y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, "Workshop", "The machinery",
                  "Everything the app keeps and learns from, in detail.", small=True)
    y += quiet_line(cr, ui, PAD, y, w - 2 * PAD) + 18
    log = (ui.warm.log if ui.warm else [])[:6]
    if log:
        lbl(cr, k, "Since last time" if k.sentence else "since last time", PAD, y)
        y += 28
        for e in log:
            ch = " ".join(e.get("chars") or [])
            _, th = PT.text(cr, e["text"] + ((" " + ch) if ch else ""), k["sub"], PAD + 4, y, k.ink, maxw=w - 2 * PAD - 8,
                            wrap=True)
            y += th + 8
        y += 10
    rows = [("table_chart", "Samples", "What the tablet has kept of your writing", lambda: ui.go("samples")),
            ("category", "Coverage", "Which characters are written how well", lambda: ui.go("coverage")),
            ("school", "Learning", "How well it reads you, adapting on request, before and after", ui.open_learn),
            ("settings", "Models", "The recognizer’s models and languages", lambda: ui.go("models")),
            ("star", "Your font", "Autograph, its alphabet and its export", lambda: ui.go("font")),
            ("public", "Contribute", "Share your writing, only if you choose to", lambda: ui.go("donate")),
            ("group", "Other writers", "Someone else writes, kept apart", ui.open_others)]
    if ui.classic_available():
        rows.append(("edit_document", "Classic writing", "Write the prompts it shows, one after another", ui.open_classic))
    for ic, label, sub, fn in rows:
        if ui.guest and label not in ("Contribute",):
            continue
        y += chevron_row(cr, k, hits, PAD, y, w - 2 * PAD, ic, label, sub, fn) + 10
    if not ui.guest and ui.warm:
        y += 8
        y += switch_row(cr, ui, hits, PAD, y, w - 2 * PAD, "Adapt by itself",
                        "While the tablet is charging and idle, and enough new writing is in.", ui.warm.auto_adapt,
                        ui.toggle_auto_adapt) + 10
        y += switch_row(cr, ui, hits, PAD, y, w - 2 * PAD, "Offer letters to practise",
                        "Home may suggest a few letters it reads less well. Off: home only offers open things.",
                        ui.warm.needs_on, ui.toggle_needs) + 10
    return page_end(cr, ui, y + 16)


# ---------------------------------------------------------------- My letters

def own_letters(ui):
    """the characters in the person's hand as the font was built (spec 011 FR-009)"""
    f = ui.font or {}
    m = f.get("model")
    return {c for c in LETTERS if FV._in_font(m, c)} if m else set()


def letters_sheet(cr, ui, x, y, w):
    """the alphabet as a hand-written sheet that fills in: the letters that are theirs in their hand, the
    rest in a faint base; -> its height"""
    k = ui.theme
    model = PGS.preview_model(ui)
    own = own_letters(ui)
    cols = 13 if w > 560 else 9 if w > 380 else 7
    cw = w / cols
    xh = min(26, cw * 0.55)
    rows = (len(LETTERS) + cols - 1) // cols
    rh = xh * 3.0
    soft_box(cr, k, x, y, w, rows * rh + 24)
    for i, c in enumerate(LETTERS):
        r, col = divmod(i, cols)
        cx = x + col * cw + cw / 2 - xh * 0.35
        by = y + 12 + r * rh + rh * 0.62
        if model:
            PGS.draw_hand(cr, k, model, c, cx, by, xh, cw, col=k.pen if c in own else k.dim)
        else:
            PT.text(cr, c, k["row"], cx, by - xh, k.ink if c in own else k.dim)
    return rows * rh + 24


def letters_page(cr, ui, hits, w, h):
    """FR-009: the alphabet as a sheet that grows, two plays one tap away, and a sentence in their hand"""
    k = ui.theme
    fill(cr, ui, w, h)
    y = PGS.head(cr, ui, hits, w, HOME_SUB)
    y = home_bar(cr, ui, hits, w, y)
    y = PG.body(cr, y)
    y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, "My letters", "Your alphabet",
                  "It fills in as you choose and write." if own_letters(ui) else "My letters grows as you write.", small=True)
    y += letters_sheet(cr, ui, PAD, y, w - 2 * PAD) + 16
    model = PGS.preview_model(ui)
    if model and own_letters(ui):
        xh = PGS.hand_fit(model, SHEET_SENTENCE, 22, w - 2 * PAD - 36, 70)
        soft_box(cr, k, PAD, y, w - 2 * PAD, 70 + 28)
        PGS.draw_hand(cr, k, model, SHEET_SENTENCE, PAD + 18, y + 14 + xh * model["metrics"].get("ascender", 1.5), xh,
                      w - 2 * PAD - 36)
        y += 70 + 28 + 16
    bw = (w - 2 * PAD - 10) / 2
    nicer = ui.pick_ready()
    btn(cr, k, hits, PAD, y, "Which one is nicer?", ui.start_pick if nicer else None, icon_name="compare", w=bw, fit=True)
    btn(cr, k, hits, PAD + bw + 10, y, "Write your best", ui.start_letters_best, pri=True, icon_name="draw", w=bw, fit=True)
    y += BTN_H + 10
    if not nicer:
        PT.text(cr, "Which one is nicer? opens when you have written a few of the same letter twice.", k["sub"], PAD, y + 2,
                k.soft, maxw=w - 2 * PAD, wrap=True)
        y += 44
    return page_end(cr, ui, y + 16)


# ---------------------------------------------------------------- See it in my hand

def see_page(cr, ui, hits, w, h):
    """FR-008: any typed or pasted text in the person's hand, the style picked, the letters that are theirs
    apart from those still on loan, and a way to write the missing ones"""
    k = ui.theme
    fill(cr, ui, w, h)
    y = PGS.head(cr, ui, hits, w, HOME_SUB)
    y = home_bar(cr, ui, hits, w, y)
    y = PG.body(cr, y)
    y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, "See it in my hand", "Your words, your hand",
                  "Type or paste anything.", small=True)
    ui.see_rect = (PAD, y, w - 2 * PAD, 52)           # the window's text field sits here
    PT.box(cr, PAD, y, w - 2 * PAD, 52, k["btnR"], bg=k.paper, shadow=k.edge(k.ink))
    y += 52 + 16
    f = ui.font or {}
    model = PGS.preview_model(ui)
    text = " ".join((ui.see_text or "").split()) or FV.PREVIEW
    if model:
        PGS.style_segs(cr, ui, hits, PAD, y, min(PGS.STYLE_W, w - 2 * PAD))
        y += BTN_H + 14
        iw = w - 2 * PAD - 36
        ph = 190 if w > h else 260
        xh = PGS.hand_fit(model, text, 30, iw, ph - 36)
        soft_box(cr, k, PAD, y, w - 2 * PAD, ph)
        cr.save()
        cr.rectangle(PAD, y, w - 2 * PAD, ph)
        cr.clip()
        own = {c for c in set(text) if c.strip() and FV._in_font(f.get("model"), c)}
        PGS.draw_hand(cr, k, model, text, PAD + 18, y + 18 + xh * model["metrics"].get("ascender", 1.5), xh, iw,
                      style=ui.font_style, nib=ui.nib_value())
        cr.restore()
        y += ph + 14
        loan = sorted({c for c in text if c.isalnum() and not FV._in_font(f.get("model"), c)}, key=ord)
        if loan:
            _, th = PT.text(cr, "Still on loan from the base: " + " ".join(loan[:20]), k["sub"], PAD, y, k.soft,
                            maxw=w - 2 * PAD, wrap=True)
            y += th + 22
            btn(cr, k, hits, PAD, y, "Write the missing ones", ui.write_missing_of_text, pri=True, icon_name="draw")
            y += BTN_H + 12
        elif own:
            PT.text(cr, "Every letter here is yours.", k["sub"], PAD, y, k.soft, maxw=w - 2 * PAD)
            y += 30
    else:
        PT.text(cr, "Your font is not ready yet. It appears here once you have written some letters (My letters).",
                k["row"], PAD, y, k.soft, maxw=w - 2 * PAD, wrap=True)
        y += 70
        btn(cr, k, hits, PAD, y, "Write your best", ui.start_letters_best, pri=True, icon_name="draw")
        y += BTN_H + 12
    return page_end(cr, ui, y + 16)


# ---------------------------------------------------------------- the sheets (Neaten my writing, Write something)

def sheet_top(cr, ui, hits, w, h=None, head=True):
    """the head and what the sheet is for; the prompt of Write something"""
    k = ui.theme
    if h:
        fill(cr, ui, w, h)
    y = PG.body(cr, 0)
    if head:
        y = PGS.head(cr, ui, hits, w, HOME_SUB)
        y = home_bar(cr, ui, hits, w, y)
        y = PG.body(cr, y)
    pl = ui.play or {}
    if pl.get("kind") == "something":
        kind, text = pl.get("prompt") or W.OPEN_PROMPT
        y += 18
        lbl(cr, k, "Write something" if k.sentence else "write something", PAD, y)
        y += 28
        ask = W.ASK.get(kind, "")
        if kind in ("copy", "twister"):
            PT.text(cr, ask, k["sub"], PAD, y, k.soft, maxw=w - 2 * PAD, wrap=True)
            y += 28
            f = k["promptS"] if len(text) > 16 or w < PGS.NARROW else k["prompt"]
            _, th = PT.text(cr, text, f, PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
            y += th + 10
        elif kind == "open":
            _, th = PT.text(cr, ask, k["row"], PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
            y += th + 10
        else:
            _, th = PT.text(cr, text, k["promptS"], PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
            y += th + 6
            PT.text(cr, ask, k["sub"], PAD, y, k.soft, maxw=w - 2 * PAD, wrap=True)
            y += 30
        return y + 4
    y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, "Neaten my writing", "A sheet, ready for the pen",
                  "Write anything. When you pause, it comes back neat, in your own hand.", small=True, keep_lead=True)
    return y + 4


def sheet_bottom(cr, ui, hits, w, h, canvas):
    """FR-006/007/020: the strength as one soft control, the original, the unsure words quietly with a tap
    to put them right, keep or let go, the way on -> height"""
    k = ui.theme
    fill(cr, ui, w, h)
    PG.body(cr, 0)
    pl = ui.play or {}
    has_ink = bool(canvas and canvas.strokes)
    y = 14
    if ui.msg:
        _, th = PT.text(cr, ui.msg, k["sub"], PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
        y += th + 8
    elif ui.neat_busy:
        PT.text(cr, "Neatening…", k["row"], PAD, y, k.soft, maxw=w - 2 * PAD)
        y += 30
    elif ui.neat_orig and has_ink:
        PT.text(cr, "This is what you wrote.", k["sub"], PAD, y, k.soft, maxw=w - 2 * PAD)
        y += 28
    # the strength: one soft control (Light … Neatest as a slider of four stops)
    lbl(cr, k, "How neat" if k.sentence else "how neat", PAD, y)
    y += 22
    PGS.segs(cr, k, hits, PAD, y, w - 2 * PAD,
             [(s, name, None if ui.neat_orig else (lambda s=s: ui.set_strength(s, canvas.payload())))
              for s, name in PGS.N.STRENGTHS], None if ui.neat_orig else
             next((s for s, _ in PGS.N.STRENGTHS if abs(ui.neat_strength - s) < 1e-6), None))
    y += BTN_H + 12
    PGS.segs(cr, k, hits, PAD, y, 200, [(False, "Neatened", lambda: ui.show_original(False)),
                                        (True, "Original", lambda: ui.show_original(True))], ui.neat_orig)
    y += BTN_H + 14
    # the unsure words, quietly beside the neatened writing (FR-020)
    for u in ui.neat_unsure[:2]:
        words = ", ".join("“%s”" % x for x in u["words"][:3])
        PT.text(cr, "Not sure about %s. Is it:" % words if u["alts"] else "Not sure about %s." % words, k["sub"], PAD, y,
                k.soft, maxw=w - 2 * PAD, wrap=True)
        y += 30
        ln = u["line"]
        items = [(a, a, (lambda a=a: ui.put_right(ln, a)), ui.neat_choices.get(ln) == a) for a in u["alts"]]
        items.append((None, "Leave it", lambda: ui.put_right(ln, None), ln in ui.neat_choices and ui.neat_choices[ln] is None))
        x = PAD
        for _, label, fn, on in items:
            x += btn(cr, k, hits, x, y, label[:24], fn, pri=on, w=min(btn_w(cr, k, label[:24]), w - 2 * PAD)) + 8
            if x > w - PAD - 90:
                break
        y += BTN_H + 12
    # keep, let go, and the way on
    keep = [("Let it go", ui.let_go if has_ink else None, False), ("Keep it", ui.keep_sheet if has_ink else None, True)]
    btns_right(cr, k, hits, w - PAD, y, keep)
    if pl.get("kind") == "something":
        y += BTN_H + 10
        btns_right(cr, k, hits, w - PAD, y, [("Another one", ui.another_prompt, False), ("Open sheet", ui.open_sheet, False)])
    y += BTN_H + 12
    if ui.sheet_note:
        _, th = PT.text(cr, ui.sheet_note, k["sub"], PAD, y, k.soft, maxw=w - 2 * PAD, wrap=True)
        y += th + 8
    return y + 12
