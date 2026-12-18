# SPDX-License-Identifier: GPL-2.0-or-later
"""The warm app's pages (spec 011): home with its one invitation and four doors, the workshop's
entry, My letters, See it in my hand, and the sheets of Neaten my writing and Write something.
The look is the GlassineOS look (pages.py's components); what is shown, in which order and in
which tone is warm.py's. None of these pages shows a count, a chart, a table, an error rate or a
setting on home (FR-001): the workshop holds those."""
from glassine_ui import paint as PT

from . import fontview as FV, letters as LT, paging as PG, warm as W
from .look import BTN_H, PAD, Hits, btn, btn_rows, btn_w, btns_right, card, chevron_row, icon, lbl, page_head, sep, soft_box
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
        if ui.guest and did not in ("write", "letters"):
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


INK_W = 2.05                    # the pen's line in a space, at one design px to the px (the writing area's, ui.Canvas.on_draw)
TOP_H = 68                      # the row under the head: the way back, the title, All letters


def letters_row(cr, ui, hits, w, y, back, title, sub, right=None):
    """the row under the head of My letters' pages: the way back, the title with its line, and on its right a button;
    -> the y below"""
    k = ui.theme
    by = y + (TOP_H - BTN_H) / 2
    bw = btn_w(cr, k, back[0], "arrow_back")
    btn(cr, k, hits, PAD, by, back[0], back[1], icon_name="arrow_back", w=bw)
    rw = btn_w(cr, k, right[0]) if right else 0
    tx = PAD + bw + 14
    tw = w - tx - PAD - (rw + 10 if right else 0)
    _, th = PT.measure(cr, title, k["row"], weight=600, maxw=tw)
    _, sh = PT.measure(cr, sub, k["sub"], maxw=tw, wrap=True)
    ty = y + max(2, (TOP_H - th - 2 - min(sh, 40)) / 2)
    PT.text(cr, title, k["row"], tx, ty, k.ink, weight=600, maxw=tw)
    PT.text(cr, sub, k["sub"], tx, ty + th + 2, k.soft, maxw=tw, wrap=True)
    if right:
        btn(cr, k, hits, w - PAD - rw, by, right[0], right[1], w=rw)
    return y + TOP_H


def letters_top(cr, ui, hits, w, h=None, head=True):
    """the writing pages' top: the head and the row with the way back, the title and All letters (FR-034) -> the y below"""
    k = ui.theme
    if h:
        fill(cr, ui, w, h)
    y = PGS.head(cr, ui, hits, w, HOME_SUB) if head else 0
    y = PG.body(cr, y)
    return letters_row(cr, ui, hits, w, y, ("Home", ui.go_home), "My letters", W.LETTERS_SUB, ("All letters", ui.letters_to_all))


def letters_bottom(cr, ui, hits, w, h, canvas=None, foot=True):
    """the writing pages' bottom: a word where there is one, and Previous, Page n of m, Next page (the last page's
    All letters) -> its height"""
    k = ui.theme
    fill(cr, ui, w, h)
    wr = ui.lb["w"]
    items_w = (btn_w(cr, k, "Previous") + 12 + PT.measure(cr, "Page %d of %d" % (wr.page, wr.pages), k["mono"])[0] + 12 +
               btn_w(cr, k, "All letters" if wr.page >= wr.pages else "Next page"))
    hint = ui.lb["note"]
    room = w - 2 * PAD - items_w - 14
    th = PT.measure(cr, hint, k["sub"], maxw=max(80, room), wrap=True)[1] if hint else 0
    rh = max(76, th + 28)
    y = (rh - BTN_H) / 2
    if hint:
        PT.text(cr, hint, k["sub"], PAD, (rh - th) / 2, k.soft, maxw=max(80, room), wrap=True)
    right = w - PAD
    nl = "All letters" if wr.page >= wr.pages else "Next page"
    nw = btn_w(cr, k, nl)
    btn(cr, k, hits, right - nw, y, nl, ui.letters_to_all if wr.page >= wr.pages else (lambda: ui.letters_turn(1)), pri=True, w=nw)
    right -= nw + 12
    lw = PT.measure(cr, "Page %d of %d" % (wr.page, wr.pages), k["mono"])[0]
    _, lh = PT.measure(cr, "Page", k["mono"])
    PT.text(cr, "Page %d of %d" % (wr.page, wr.pages), k["mono"], right - lw, y + (BTN_H - lh) / 2, k.ink)
    right -= lw + 12
    pw = btn_w(cr, k, "Previous")
    btn(cr, k, hits, right - pw, y, "Previous", (lambda: ui.letters_turn(-1)) if wr.page > 1 else None, w=pw)
    return rh


def letters_grid(cr, ui, w, h, z):
    """the writing pages' area, drawn in the writing area's own px (z design px to the px): each space with its
    character small in its corner, the one dashed baseline, Clear where there is something to clear, and its ink as
    written. Only the spaces inside the clip are drawn, so a stroke draws its own corner of the page, not all of it."""
    k = ui.theme
    wr = ui.lb["w"]
    g = wr.grid
    PT.fill(cr, 0, 0, w, h, k.paper)
    if not g:
        return
    x0, y0, x1, y1 = cr.clip_extents()
    for i, c in enumerate(wr.page_chars()):
        sx, sy, sw, sh = g.rect(i)
        if sx > x1 or sy > y1 or sx + sw < x0 or sy + sh < y0:
            continue
        sp = wr.book.space(c)
        marked = wr.mark == c
        cr.save()
        cr.translate(sx, sy)
        # the space's edge: one line, shared with its neighbours (the first of a row and of a column draws its left and top)
        cr.set_source_rgba(*PT.color(k.soft))
        cr.set_line_width(1)
        first_col, first_row = i % g.cols == 0, i < g.cols
        if first_col:
            cr.move_to(0.5, 0)
            cr.line_to(0.5, sh)
        if first_row:
            cr.move_to(0, 0.5)
            cr.line_to(sw, 0.5)
        cr.move_to(sw - 0.5, 0)
        cr.line_to(sw - 0.5, sh)
        cr.move_to(0, sh - 0.5)
        cr.line_to(sw, sh - 0.5)
        cr.stroke()
        if marked:
            cr.set_source_rgba(*PT.color(k.ink))
            cr.set_line_width(3.5)
            cr.rectangle(1.75, 1.75, sw - 3.5, sh - 3.5)
            cr.stroke()
        by = LT.baseline(sh)
        cr.set_source_rgba(*PT.color(k.rule))
        cr.set_line_width(1.5)
        cr.set_dash([5, 4])
        cr.move_to(12 * z, by)
        cr.line_to(sw - 12 * z, by)
        cr.stroke()
        cr.set_dash([])
        cr.save()                                    # text in design px
        cr.scale(z, z)
        PT.text(cr, c, k["cellF"], 12, 8, k.soft)
        why = sp.reason or (LT.reason_few(len(sp.ids)) if sp.ids and sp.strokes and not sp.dirty() else "")
        if why:
            _, th = PT.measure(cr, why, k["sub"], maxw=sw / z - 24, wrap=True)
            PT.text(cr, why, k["sub"], 12, sh / z - th - 8, k.soft, maxw=sw / z - 24, wrap=True)
        if wr.clear_rect(c):
            tw, th = PT.measure(cr, "Clear", k["sub"])
            cx = sw / z - 12 - tw
            PT.text(cr, "Clear", k["sub"], cx, (LT_CLEAR_H - th) / 2, k.ink)
            cr.set_source_rgba(*PT.color(k.ink))
            cr.set_line_width(1)
            cr.move_to(cx, (LT_CLEAR_H + th) / 2 + 1.5)
            cr.line_to(cx + tw, (LT_CLEAR_H + th) / 2 + 1.5)
            cr.stroke()
        cr.restore()
        cr.restore()
        # the ink as written (in the area's px, unclipped to the space: a stroke belongs to the space most of it lies in)
        cr.save()
        cr.set_source_rgba(*PT.color(k.pen))
        cr.set_line_width(max(2.0, INK_W * z))
        cr.set_line_cap(1)
        cr.set_line_join(1)
        for st in sp.strokes:
            if not st:
                continue
            ex = [p[0] + sx for p in st]
            ey = [p[1] + sy for p in st]
            if max(ex) + 4 < x0 or min(ex) - 4 > x1 or max(ey) + 4 < y0 or min(ey) - 4 > y1:
                continue
            cr.move_to(st[0][0] + sx, st[0][1] + sy)
            for p in st[1:]:
                cr.line_to(p[0] + sx, p[1] + sy)
            if len(st) == 1:
                cr.rel_line_to(0.1, 0)
            cr.stroke()
        cr.restore()


LT_CLEAR_H = LT.CLEAR_H


def overview_rows(groups, cols):
    """[(group index, first column index, [characters])] of the overview's lines: each group on lines of cols"""
    out = []
    for gi, g in enumerate(groups):
        for r in range(0, len(g), cols):
            out.append((gi, g[r:r + cols]))
    return out


def letters_overview(cr, ui, hits, x, y, w, h):
    """FR-035: every character of the alphabet in one view, one written version each (the one the font prefers) as the
    person's own ink, all scaled alike and on shared baselines, in the order of the writing pages; the ones not written
    yet faint. Nothing is written here: a tap opens the character's writing page. -> nothing"""
    k = ui.theme
    lb = ui.lb
    cols = max(6, min(16, int(w // 62)))
    groups = lb["groups"]
    lines = overview_rows(groups, cols)
    gap = 12
    ah = max(44.0, min(110.0, (h - gap * (len(groups) - 1)) / max(1, len(lines))))
    cw = w / cols
    counts = ui.letters_counts()
    gl = {c: v[1] for c, v in lb["glyphs"].items() if v and v[1]}
    sc = LT.overview_scale(list(gl.values()), cw * 0.9, ah * 0.58, ah * 0.28)
    base = ah * 0.68
    yy, prev = y, None
    for gi, row in lines:
        if prev is not None and gi != prev:
            yy += gap
        prev = gi
        cr.save()
        cr.set_source_rgba(*PT.color(k.rule))
        cr.set_line_width(1)
        cr.move_to(x, yy + base + 0.5)
        cr.line_to(x + w, yy + base + 0.5)
        cr.stroke()
        cr.restore()
        for j, c in enumerate(row):
            cx = x + j * cw
            have = LT.written(counts, c)
            g = gl.get(c) if have else None
            if g:
                gw = LT.glyph_size(g)[0]
                ox = cx + cw / 2 - gw * sc / 2
                cr.save()
                cr.set_source_rgba(*PT.color(k.pen))
                cr.set_line_width(2.6)
                cr.set_line_cap(1)
                cr.set_line_join(1)
                for st in g:
                    cr.move_to(ox + st[0][0] * sc, yy + base + st[0][1] * sc)
                    for p in st[1:]:
                        cr.line_to(ox + p[0] * sc, yy + base + p[1] * sc)
                    if len(st) == 1:
                        cr.rel_line_to(0.1, 0)
                    cr.stroke()
                cr.restore()
            else:
                tw, th = PT.measure(cr, c, k["cellF"])
                PT.text(cr, c, k["cellF"], cx + cw / 2 - tw / 2, yy + base - th * 0.86, k.soft if have else k.dim)
            hits.add(cx, yy, cw, ah, lambda c=c: ui.letters_open_char(c))
        yy += ah


def letters_footer(cr, ui, hits, w, y, hint):
    """the overview's foot: a word, and Go on writing while a place is empty; Which one is nicer? when it is open;
    when the alphabet is full See it in my hand and Write your best -> the y below"""
    k = ui.theme
    full = ui.letters_full()
    items = []
    if ui.guest:                                     # a guest's alphabet is theirs to write; nothing else opens from it
        if full:
            th = PT.text(cr, hint, k["sub"], PAD, y + 12, k.soft, maxw=w - 2 * PAD, wrap=True)[1] if hint else 0
            return y + th + 24
        items.append(("Go on writing", ui.letters_go_on, True, "edit"))
    elif not full:
        items.append(("Go on writing", ui.letters_go_on, True, "edit"))
    else:
        items.append(("See it in my hand", lambda: ui.go("see"), True))
        items.append(("Write your best", ui.start_letters_best, False))
    if not ui.guest and ui.pick_ready():
        items.insert(0, ("Which one is nicer?", ui.start_pick, False))
    right = w - PAD
    rows = btn_rows(cr, k, items, w - 2 * PAD)
    bw = sum(btn_w(cr, k, it[0], it[3] if len(it) > 3 else None) for it in rows[-1]) + 10 * (len(rows[-1]) - 1)
    room = w - 2 * PAD - bw - 14
    th = PT.measure(cr, hint, k["sub"], maxw=max(80, room), wrap=True)[1] if hint else 0
    stacked = len(rows) > 1 or room < 160 or th > 60
    if stacked:
        if hint:
            _, th = PT.text(cr, hint, k["sub"], PAD, y + 12, k.soft, maxw=w - 2 * PAD, wrap=True)
            y += th + 20
        by = y + 6 + (len(rows) - 1) * (BTN_H + 10)
        btns_right(cr, k, hits, right, by, items, room=w - 2 * PAD)
        return by + BTN_H + 14
    rh = max(76, th + 28)
    if hint:
        PT.text(cr, hint, k["sub"], PAD, y + (rh - th) / 2, k.soft, maxw=max(80, room), wrap=True)
    btns_right(cr, k, hits, right, y + (rh - BTN_H) / 2, items, room=w - 2 * PAD)
    return y + rh


def letters_page(cr, ui, hits, w, h):
    """FR-009, FR-035: the overview of My letters (the writing pages are the window's writing area, letters_top, letters_grid
    and letters_bottom): the alphabet in the person's own ink, a way to the places still to fill, and the plays"""
    k = ui.theme
    fill(cr, ui, w, h)
    y = PGS.head(cr, ui, hits, w, HOME_SUB)
    y = PG.body(cr, y)
    lb = ui.lb
    if not lb or ui.letters_view() is None:
        PT.text(cr, W.LETTERS_LOADING, k["row"], PAD, y + 24, k.soft, maxw=w - 2 * PAD, wrap=True)
        return page_end(cr, ui, y + 80)
    full = ui.letters_full()
    ui.letters_glyph_sync()
    y = letters_row(cr, ui, hits, w, y, ("Home", ui.go_home), "My letters", W.LETTERS_ALL_SUB_FULL if full else W.LETTERS_ALL_SUB)
    hint = W.LETTERS_OPENED if full and lb["opened"] and not ui.guest else W.LETTERS_ALL_HINT_FULL if full else W.LETTERS_ALL_HINT
    # the foot first (its height), then the overview in what is left
    probe = cairo_probe()
    fh = letters_footer(probe, ui, Hits(), w, 0, hint)
    y += 8
    fy = max(y + 120, h - fh)
    letters_overview(cr, ui, hits, PAD, y, w - 2 * PAD, fy - y - 4)
    PG.foot(cr, fy)                                  # the foot stays; a large text splits the overview's body in pages
    return letters_footer(cr, ui, hits, w, fy, hint)


def cairo_probe():
    import cairo
    return cairo.Context(cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None))


# ---------------------------------------------------------------- See it in my hand

def see_preview(cr, ui, hits, w, y, ph, styles=True):
    """the style picked and the text in the person's hand, in a box ph high; the letters still on loan, or that
    every one is theirs -> the y below (the person's font is there: see_ready)"""
    k = ui.theme
    f = ui.font or {}
    model = PGS.preview_model(ui)
    text = " ".join((ui.see_text or "").split())
    if styles:
        PGS.style_segs(cr, ui, hits, PAD, y, min(PGS.STYLE_W, w - 2 * PAD))
        y += BTN_H + 12
    soft_box(cr, k, PAD, y, w - 2 * PAD, ph)
    if text:
        iw = w - 2 * PAD - 36
        xh = PGS.hand_fit(model, text, 30, iw, ph - 36)
        cr.save()
        cr.rectangle(PAD, y, w - 2 * PAD, ph)
        cr.clip()
        PGS.draw_hand(cr, k, model, text, PAD + 18, y + 18 + xh * model["metrics"].get("ascender", 1.5), xh, iw,
                      style=ui.font_style, nib=ui.nib_value())
        cr.restore()
    else:
        PT.text(cr, "What you write shows here, in your hand.", k["sub"], PAD + 18, y + ph / 2 - 12, k.soft, maxw=w - 2 * PAD - 36)
    y += ph + 10
    loan = sorted({c for c in text if c.isalnum() and not FV._in_font(f.get("model"), c)}, key=ord)
    if loan:
        _, th = PT.text(cr, "Still on loan from the base: " + " ".join(loan[:20]), k["sub"], PAD, y, k.soft,
                        maxw=w - 2 * PAD, wrap=True)
        y += th + 14
        btn(cr, k, hits, PAD, y, "Write the missing ones", ui.write_missing_of_text, pri=True, icon_name="draw")
        y += BTN_H + 8
    elif text and styles:
        _, th = PT.text(cr, "Every letter here is yours.", k["sub"], PAD, y, k.soft, maxw=w - 2 * PAD)
        y += th + 8
    return y


def see_top(cr, ui, hits, w, h=None, head=True):
    """FR-008: the page's top over its writing area: a one-line head, the style and the text in the person's hand"""
    k = ui.theme
    if h:
        fill(cr, ui, w, h)
    y = PG.body(cr, 0)
    if head:
        y = PGS.head(cr, ui, hits, w, HOME_SUB)
        y = home_bar(cr, ui, hits, w, y)
        y = PG.body(cr, y)
    y += 10
    sw = PGS.STYLE_W
    if w - 2 * PAD >= sw + 260:                       # the style beside the title: one row
        PT.text(cr, "See it in my hand", k["row"], PAD, y + (BTN_H - 28) / 2, k.ink, weight=600, maxw=w - 2 * PAD - sw - 14)
        PGS.style_segs(cr, ui, hits, w - PAD - sw, y, sw)
        y += BTN_H + 10
        return see_preview(cr, ui, hits, w, y, 130, styles=False) + 2
    _, th = PT.text(cr, "See it in my hand", k["row"], PAD, y, k.ink, weight=600, maxw=w - 2 * PAD)
    y += th + 10
    return see_preview(cr, ui, hits, w, y, 150) + 2


def see_bottom(cr, ui, hits, w, h, canvas):
    """FR-008, FR-008a: under the area, the suggestion strip (the other readings, the next words), and the
    keyboard control with Clear -> height"""
    k = ui.theme
    fill(cr, ui, w, h)
    PG.body(cr, 0)
    has_ink = bool(canvas and canvas.strokes)
    y = 12
    if ui.msg:
        _, th = PT.text(cr, ui.msg, k["sub"], PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
        y += th + 8
    ch = ui.see_choices()
    if ui.see_busy and has_ink and not ch:
        PT.text(cr, "Reading…", k["row"], PAD, y, k.soft, maxw=w - 2 * PAD)
        y += 34
    x = PAD
    for i, c in enumerate(ch):                         # the other readings, then the next words (with a plus)
        ic = "add" if c.kind == "predict" else None
        bw = min(btn_w(cr, k, c.label, ic), w - 2 * PAD)
        if x > PAD and x + bw > w - PAD:
            x, y = PAD, y + BTN_H + 8
        x += btn(cr, k, hits, x, y, c.label, lambda i=i: ui.see_choose(i), icon_name=ic, w=bw) + 8
    if ch:
        y += BTN_H + 12
    if not ch and not has_ink and not ui.see_text:
        _, th = PT.text(cr, "Write with the pen. Choices for what you wrote show up here.", k["sub"], PAD, y, k.soft,
                        maxw=w - 2 * PAD, wrap=True)
        y += th + 10
    items = [("Keyboard", ui.see_open_keyboard, False, "keyboard")]
    if has_ink:
        items.append(("Clear", lambda: canvas.clear(), False))
    if ui.see_base and not has_ink:
        items.append(("Start again", ui.see_start_again, False))
    rows = btn_rows(cr, k, items, w - 2 * PAD)
    y += (len(rows) - 1) * (BTN_H + 10)               # (the rows above the last are drawn upwards from it)
    btns_right(cr, k, hits, w - PAD, y, items, room=w - 2 * PAD)
    return y + BTN_H + 12


def see_page(cr, ui, hits, w, h):
    """FR-008: the page where the keyboard's field is open (the person typing or editing the text) and where
    the font is not ready yet. The pen's page is see_top and see_bottom around the writing area"""
    k = ui.theme
    fill(cr, ui, w, h)
    y = PGS.head(cr, ui, hits, w, HOME_SUB)
    y = home_bar(cr, ui, hits, w, y)
    y = PG.body(cr, y)
    model = PGS.preview_model(ui)
    if model and ui.see_typing:
        y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, "See it in my hand", "Type or edit", "The keyboard is open on your text.",
                      small=True)
        btn(cr, k, hits, PAD, y, "Use the pen", ui.see_close_keyboard, pri=True, icon_name="edit")
        y += BTN_H + 14
        ui.see_rect = (PAD, y, w - 2 * PAD, 52)       # the window's text field sits here
        PT.box(cr, PAD, y, w - 2 * PAD, 52, k["btnR"], bg=k.paper, shadow=k.edge(k.ink))
        y += 52 + 16
        y = see_preview(cr, ui, hits, w, y, 190 if w > h else 260)
    else:
        y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, "See it in my hand", "Your words, your hand", small=True)
        PT.text(cr, "Your font is not ready yet. It appears here once you have written some letters (My letters).",
                k["row"], PAD, y, k.soft, maxw=w - 2 * PAD, wrap=True)
        y += 70
        btn(cr, k, hits, PAD, y, "Write your best", ui.start_letters_best, pri=True, icon_name="draw")
        y += BTN_H + 12
    return page_end(cr, ui, y + 16)


# ---------------------------------------------------------------- the sheets (Neaten my writing, Write something)

def sheet_top(cr, ui, hits, w, h=None, head=True):
    """FR-006a: the head and what the sheet is for, in as little height as it can: Neaten my writing's one-line
    title with a sentence, or Write something's prompt"""
    k = ui.theme
    if h:
        fill(cr, ui, w, h)
    y = PG.body(cr, 0)
    if head:
        y = PGS.head(cr, ui, hits, w, HOME_SUB)
        y = home_bar(cr, ui, hits, w, y)
        y = PG.body(cr, y)
    pl = ui.play or {}
    y += 10
    if pl.get("kind") == "something":
        kind, text = pl.get("prompt") or W.OPEN_PROMPT
        ask = W.ASK.get(kind, "")
        if kind in ("copy", "twister"):
            _, th = PT.text(cr, ask, k["sub"], PAD, y, k.soft, maxw=w - 2 * PAD, wrap=True)
            y += th + 4
            f = k["promptS"] if len(text) > 16 or w < PGS.NARROW else k["prompt"]
            _, th = PT.text(cr, text, f, PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
            y += th + 6
        elif kind == "open":
            _, th = PT.text(cr, ask, k["row"], PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
            y += th + 6
        else:
            _, th = PT.text(cr, text, k["promptS"], PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
            y += th + 4
            _, th = PT.text(cr, ask, k["sub"], PAD, y, k.soft, maxw=w - 2 * PAD, wrap=True)
            y += th + 6
        return y
    _, th = PT.text(cr, "Neaten my writing", k["row"], PAD, y, k.ink, weight=600, maxw=w - 2 * PAD)
    y += th + 6
    if not PGS.LAND[0]:
        _, th = PT.text(cr, "Write anything. When you pause, it comes back neat, in your own hand.", k["sub"], PAD, y,
                        k.soft, maxw=w - 2 * PAD, wrap=True)
        y += th + 6
    return y


def sheet_bottom(cr, ui, hits, w, h, canvas):
    """FR-006a, FR-007, FR-020: the controls under the area in as few rows as they fit in. Neaten my writing: the
    strength as one soft control, then the original, keep and let go; Write something: the way to another
    prompt and the open sheet, then the original, keep and let go. The unsure words, quietly, with a tap to
    put them right -> height"""
    k = ui.theme
    fill(cr, ui, w, h)
    PG.body(cr, 0)
    pl = ui.play or {}
    has_ink = bool(canvas and canvas.strokes)
    something = pl.get("kind") == "something"
    y = 10
    if ui.msg:
        _, th = PT.text(cr, ui.msg, k["sub"], PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
        y += th + 6
    elif ui.neat_busy:
        PT.text(cr, "Neatening…", k["row"], PAD, y, k.soft, maxw=w - 2 * PAD)
        y += 30
    elif ui.neat_orig and has_ink:
        PT.text(cr, "This is what you wrote.", k["sub"], PAD, y, k.soft, maxw=w - 2 * PAD)
        y += 28
    if not something:
        # the strength: one soft control (Light … Neatest as a slider of four stops), its name beside it
        name = "How neat" if k.sentence else "how neat"
        nw = lbl(cr, k, name, PAD, y + 12)[0] + 14 if w - 2 * PAD > 520 else 0
        if not nw:
            lbl(cr, k, name, PAD, y)
            y += 22
        PGS.segs(cr, k, hits, PAD + nw, y, w - 2 * PAD - nw,
                 [(s, nm, None if ui.neat_orig else (lambda s=s: ui.set_strength(s, canvas.payload())))
                  for s, nm in PGS.N.STRENGTHS], None if ui.neat_orig else
                 next((s for s, _ in PGS.N.STRENGTHS if abs(ui.neat_strength - s) < 1e-6), None))
        y += BTN_H + 10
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
        y += BTN_H + 10
    # the way on (Write something), the original, keep and let go: side by side when they fit
    keep = [("Let it go", ui.let_go if has_ink else None, False), ("Keep it", ui.keep_sheet if has_ink else None, True)]
    left_w = 200                                       # the original's switch
    kw = sum(btn_w(cr, k, it[0]) for it in keep) + 10
    if something:
        more = [("Another one", ui.another_prompt, False), ("Open sheet", ui.open_sheet, False)]
        mw = sum(btn_w(cr, k, it[0]) for it in more) + 10
        x = PAD
        for label, fn, _ in more:
            x += btn(cr, k, hits, x, y, label, fn) + 10
        if x - 10 + 14 + kw <= w - PAD:
            btns_right(cr, k, hits, w - PAD, y, keep)
            y += BTN_H + 10
        else:
            y += BTN_H + 10
            btns_right(cr, k, hits, w - PAD, y, keep)
            y += BTN_H + 10
        PGS.segs(cr, k, hits, PAD, y, left_w, [(False, "Neatened", lambda: ui.show_original(False)),
                                               (True, "Original", lambda: ui.show_original(True))], ui.neat_orig)
        y += BTN_H + 10
    else:
        PGS.segs(cr, k, hits, PAD, y, left_w, [(False, "Neatened", lambda: ui.show_original(False)),
                                               (True, "Original", lambda: ui.show_original(True))], ui.neat_orig)
        if PAD + left_w + 14 + kw <= w - PAD:
            btns_right(cr, k, hits, w - PAD, y, keep)
            y += BTN_H + 10
        else:
            y += BTN_H + 10
            btns_right(cr, k, hits, w - PAD, y, keep)
            y += BTN_H + 10
    if ui.sheet_note:
        _, th = PT.text(cr, ui.sheet_note, k["sub"], PAD, y + 2, k.soft, maxw=w - 2 * PAD, wrap=True)
        y += th + 8
    return y + 6
