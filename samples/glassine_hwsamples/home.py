# SPDX-License-Identifier: GPL-2.0-or-later
"""The warm app's pages (spec 011): home with its one invitation and four doors, the workshop's
entry, My letters, See it in my hand, and the sheets of Neaten my writing and Write something.
The look is the GlassineOS look (pages.py's components); what is shown, in which order and in
which tone is warm.py's. None of these pages shows a count, a chart, a table, an error rate or a
setting on home (FR-001): the workshop holds those."""
from glassine_ui import paint as PT

from . import deco as DC, fontview as FV, letters as LT, paging as PG, slots as SL, warm as W
from .look import BTN_H, PAD, Hits, btn, btn_rows, btn_w, btns_right, card, chevron_row, icon, lbl, page_head, sep, soft_box
from . import pages as PGS
from .i18n import tr, N_

HOME_SUB = N_("Your handwriting")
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


def home_bar(cr, ui, hits, w, y, title=None):
    """the row under the head on every page but home: the way back to home, and from a page
    of the app the way into the workshop; a page's one-line title between them; -> the y below"""
    k = ui.theme
    PT.fill(cr, 0, y, w, HOME_H, k.paper)
    bh = 44
    by = y + (HOME_H - bh) / 2
    bw = btn_w(cr, k, tr("Home"), "arrow_back")
    btn(cr, k, hits, PAD, by, tr("Home"), ui.go_home, icon_name="arrow_back", w=bw, h=bh)
    right = w - PAD
    if not ui.guest and ui.page != "workshop":
        ww = btn_w(cr, k, tr("Workshop"), "build")
        btn(cr, k, hits, right - ww, by, tr("Workshop"), ui.open_workshop, icon_name="build", w=ww, h=bh)
        right -= ww + 14
    if title:
        tx = PAD + bw + 18
        if right - tx >= 110:
            _, th = PT.measure(cr, title, k["row"], weight=600)
            PT.text(cr, title, k["row"], tx, y + (HOME_H - th) / 2, k.ink, weight=600, maxw=right - tx)
    sep(cr, k, 0, y + HOME_H - 1, w)
    return y + HOME_H


def quiet_line(cr, ui, x, y, w):
    """FR-029: one quiet line; -> its height"""
    k = ui.theme
    icon(cr, "lock", 20, x + 10, y + 12, k.soft)
    _, th = PT.text(cr, tr(W.QUIET), k["sub"], x + 30, y, k.soft, maxw=w - 30, wrap=True)
    return th


# ---------------------------------------------------------------- home

def note_card(cr, ui, hits, x, y, w, n):
    """a waiting note, once (FR-026): its words, the letters it is about drawn from the font, and a way
    to see more where it leads to the workshop (FR-022) -> height"""
    k = ui.theme
    tw = w - 64
    said = W.shown(n.text)
    _, th = PT.measure(cr, said, k["row"], maxw=tw, wrap=True)
    lh = 0
    model = PGS.preview_model(ui) if n.chars else None
    xh = 26
    if n.chars:
        lh = xh * 2.4
    more = n.kind == "recognizer"
    h = 18 + th + (14 + lh if lh else 0) + (BTN_H + 14 if more else 0) + 18
    soft_box(cr, k, x, y, w, h)
    icon(cr, "check_circle" if n.kind != "need" else "info", 24, x + 30, y + 18 + 12, k.ink)
    PT.text(cr, said, k["row"], x + 56, y + 18, k.ink, maxw=tw, wrap=True)
    yy = y + 18 + th + 14
    if lh:
        text = " ".join(n.chars)
        if model:
            PGS.draw_hand(cr, k, model, text, x + 56, yy + xh * 1.6, xh, tw)
        else:
            PT.text(cr, text, k["prompt"], x + 56, yy, k.ink, maxw=tw)
        yy += lh
    if more:
        btn(cr, k, hits, x + 56, yy, tr("See how it changed"), ui.open_learn)
    return h


def invitation_card(cr, ui, hits, x, y, w, inv):
    """the one invitation (FR-003): a plain reason, a tap that goes straight into the play, and Not now; on a wide
    window the buttons stand beside the words"""
    k = ui.theme
    bw = btn_w(cr, k, tr("Let’s go"), "play_arrow")
    nw = btn_w(cr, k, tr("Not now"))
    wide = w + 2 * PAD >= WIDE
    tw = w - 48 - (bw + nw + 10 + 24 if wide else 0)
    _, h1 = PT.measure(cr, inv["text"], k["promptS"], maxw=tw, wrap=True)
    _, h2 = PT.measure(cr, inv["reason"], k["sub"], maxw=tw, wrap=True)
    h = 22 + h1 + 8 + h2 + (0 if wide else 16 + BTN_H) + 20
    h = max(h, 22 + BTN_H + 22) if wide else h
    card(cr, k, x, y, w, h, on=True)
    PT.text(cr, inv["text"], k["promptS"], x + 24, y + 22, k.ink, maxw=tw, wrap=True)
    PT.text(cr, inv["reason"], k["sub"], x + 24, y + 22 + h1 + 8, k.soft, maxw=tw, wrap=True)
    if wide:
        bx, by = x + w - 24 - bw - nw - 10, y + (h - BTN_H) / 2
    else:
        bx, by = x + 24, y + 22 + h1 + 8 + h2 + 16
    btn(cr, k, hits, bx, by, tr("Let’s go"), ui.accept_invitation, pri=True, icon_name="play_arrow", w=bw)
    btn(cr, k, hits, bx + bw + 10, by, tr("Not now"), ui.decline_invitation, w=nw)
    return h


TILE_MIN, TILE_MAX, TILE_GAP = 96, 196, 14      # a door's tile: its least and most height, the gap between tiles
TILE_UP = 168                                     # a tile this high stands its icon over its words, else beside them


def door_list(ui):
    """the doors shown, in their order: [(id, name, phrase)] (a guest has only Write something and My letters)"""
    have = ui.door_ready()
    return [(did, tr(name), tr(phrase if have.get(did, True) else empty)) for did, name, phrase, empty in W.DOORS
            if not (ui.guest and did not in ("write", "letters"))]


def door_tile(cr, ui, hits, x, y, w, h, did, name, sub):
    """one door (FR-004): a card with the door's large icon, its name and its phrase, the voice's watermark in its
    corner under them; the whole tile opens the door"""
    k = ui.theme
    card(cr, k, x, y, w, h)
    DC.door_mark(cr, k, did, x, y, w, h, DC.radius(k))
    if h >= TILE_UP:
        isz = 76
        ix, iy, tx, ty, tw = x + 18, y + 16, x + 20, y + 16 + isz + 10, w - 40
        DC.door_icon(cr, k, did, ix + isz / 2, iy + isz / 2, isz)
    else:
        isz = 64
        ix = x + 16
        tx, tw = ix + isz + 16, w - isz - 48
        DC.door_icon(cr, k, did, ix + isz / 2, y + h / 2, isz)
        ty = None
    _, nh = PT.measure(cr, name, k["row"], weight=600, maxw=tw, wrap=True)
    _, sh = PT.measure(cr, sub, k["sub"], maxw=tw, wrap=True)
    if ty is None:
        ty = y + max(8, (h - nh - 4 - sh) / 2)
    PT.text(cr, name, k["row"], tx, ty, k.ink, weight=600, maxw=tw, wrap=True)
    PT.text(cr, sub, k["sub"], tx, ty + nh + 4, k.soft, maxw=tw, wrap=True)
    hits.add(x, y, w, h, lambda d=did: ui.open_door(d))


def tiles_height(ui, w, room):
    """-> (columns, rows, a tile's height) of the doors' grid in room: two columns where the window has the width for
    them, the tiles as high as the room lets them be between TILE_MIN and TILE_MAX"""
    n = len(door_list(ui))
    cols = 2 if w >= 440 and n > 1 else 1
    rows = -(-n // cols)
    th = (room - TILE_GAP * (rows - 1)) / max(1, rows)
    return cols, rows, int(max(TILE_MIN, min(TILE_MAX, th)))


def doors(cr, ui, hits, x, y, w, room):
    """the four doors in their order as a grid of large tiles (FR-004); one touch opens its play. The grid is the
    page's flexible region: its tiles take the height there is -> the y below"""
    cols, rows, th = tiles_height(ui, w, room)
    tw = (w - TILE_GAP * (cols - 1)) / cols
    for i, (did, name, sub) in enumerate(door_list(ui)):
        r, c = divmod(i, cols)
        door_tile(cr, ui, hits, x + c * (tw + TILE_GAP), y + r * (th + TILE_GAP), tw, th, did, name, sub)
    return y + rows * th + (rows - 1) * TILE_GAP


WIDE = 800                                        # a window this wide puts what is stacked in a column side by side


def footer_height(cr, ui, w):
    """the foot of home: a divider, the quiet line and the way to the workshop (or Contribute), the line beside the
    button on a wide window -> its height"""
    k = ui.theme
    bw = btn_w(cr, k, tr("Contribute") if ui.guest else tr("Workshop"), "public" if ui.guest else "build")
    qh = quiet_line(cairo_probe(), ui, PAD, 0, w - 2 * PAD - (bw + 20 if w >= WIDE else 0))
    return DC.DIVIDER_H + 12 + (max(qh, BTN_H) if w >= WIDE else qh + 14 + BTN_H) + 16


def home_footer(cr, ui, hits, w, y):
    k = ui.theme
    y += DC.divider(cr, k, PAD, y, w - 2 * PAD) + 12
    name, fn, ic = (tr("Contribute"), lambda: ui.go("donate"), "public") if ui.guest else (tr("Workshop"), ui.open_workshop, "build")
    bw = btn_w(cr, k, name, ic)
    if w >= WIDE:
        qh = quiet_line(cr, ui, PAD, y, w - 2 * PAD - bw - 20)
        btn(cr, k, hits, w - PAD - bw, y, name, fn, icon_name=ic, w=bw)
        return y + max(qh, BTN_H) + 16
    y += quiet_line(cr, ui, PAD, y, w - 2 * PAD) + 14      # (a guest keeps the way to contribute, spec 002 FR-018)
    btn(cr, k, hits, PAD, y, name, fn, icon_name=ic, w=bw)
    return y + BTN_H + 16


def home_page(cr, ui, hits, w, h):
    """the head, what is said (greeting, invitation, note), the doors' grid in the height that is left, and the foot
    at the window's bottom (FR-006b)"""
    k = ui.theme
    fill(cr, ui, w, h)
    y = PGS.head(cr, ui, hits, w, tr(HOME_SUB))
    y = PG.body(cr, y)
    hm = ui.home or {}
    y += 22
    if ui.done and not ui.guest:                         # after Finish: what was saved for whom (spec 002 FR-022)
        y += PGS.done_note(cr, ui, hits, PAD, y, w - 2 * PAD) + 20
    _, th = PT.text(cr, hm.get("greeting", ""), k["promptS"], PAD, y, k.ink, maxw=w - 2 * PAD, wrap=True)
    y += th + 10
    inv = hm.get("invite")
    if inv:
        y += 22                                          # (the fastener holds the card's top edge)
        cy = y
        y += invitation_card(cr, ui, hits, PAD, y, w - 2 * PAD, inv) + 18
        DC.accent(cr, k, "fastener", w - PAD - 150, cy - 22)
    note = hm.get("note")
    if note and not ui.guest:
        y += note_card(cr, ui, hits, PAD, y, w - 2 * PAD, note) + 18
    fh = footer_height(cr, ui, w)
    fy = h - fh                                           # the foot stays at the window's bottom; a window too short
    room = fy - 12 - y                                    # for the body splits it in pages (paging.py)
    end = doors(cr, ui, hits, PAD, y, w - 2 * PAD, room)
    spare = fy - 12 - end
    ax, ah = DC.accent_size(k)
    if ah and spare >= ah + 24 and ax:                    # an accent in the empty place, when there is one
        DC.accent(cr, k, "accent-large", w - PAD - ax - 8, end + (spare - ah) / 2)
    PG.foot(cr, fy, strict=True)
    return home_footer(cr, ui, hits, w, fy)


# ---------------------------------------------------------------- the workshop

def switch_row(cr, ui, hits, x, y, w, label, sub, on, fn):
    k = ui.theme
    _, h2 = PT.measure(cr, sub, k["sub"], maxw=w - 110, wrap=True)
    h = max(62, 26 + 22 + h2)
    card(cr, k, x, y, w, h)
    PT.text(cr, label, k["row"], x + 18, y + 13, k.ink, maxw=w - 110)
    PT.text(cr, sub, k["sub"], x + 18, y + 36, k.soft, maxw=w - 110, wrap=True)
    btn(cr, k, hits, x + w - 96, y + (h - 44) / 2, tr("On") if on else tr("Off"), fn, pri=on, w=80, h=44)
    return h


def workshop_page(cr, ui, hits, w, h):
    """FR-027: the machinery, a step behind home; its first page carries the quiet line (FR-029) and
    "since last time" (FR-026)"""
    k = ui.theme
    fill(cr, ui, w, h)
    y = PGS.head(cr, ui, hits, w, tr("Workshop"))
    y = home_bar(cr, ui, hits, w, y)
    y = PG.body(cr, y)
    y = page_head(cr, k, PAD, y + 14, w - 2 * PAD, tr("Workshop"), tr("Samples, learning and contributions"), None, small=True) if not w > h else y + 10
    y += quiet_line(cr, ui, PAD, y, w - 2 * PAD) + 8
    y += (10 if w > h else DC.divider(cr, k, PAD, y, w - 2 * PAD) + 10)
    log = (ui.warm.log if ui.warm else [])[:2 if w > h else 6]
    if log:
        lbl(cr, k, tr("Since last time") if k.sentence else tr("since last time"), PAD, y)
        y += 28
        for e in log:
            ch = " ".join(e.get("chars") or [])
            _, th = PT.text(cr, W.shown(e["text"]) + ((" " + ch) if ch else ""), k["sub"], PAD + 4, y, k.ink, maxw=w - 2 * PAD - 8,
                            wrap=True)
            y += th + 8
        y += 10
    rows = [("table_chart", tr("Samples"), tr("Everything you have written"), lambda: ui.go("samples")),
            ("category", tr("Coverage"), tr("How well each character is read"), lambda: ui.go("coverage")),
            ("school", tr("Learning"), tr("How well the tablet reads you"), ui.open_learn),
            ("settings", tr("Models"), tr("Reading models and languages"), lambda: ui.go("models")),
            ("star", tr("Your font"), tr("Autograph, your letters, export"), lambda: ui.go("font")),
            ("public", tr("Contribute"), tr("Share your writing"), lambda: ui.go("donate")),
            ("group", tr("Someone else writes"), tr("Let another person write here"), ui.open_others)]
    if ui.classic_available():
        rows.append(("edit_document", tr("Classic writing"), tr("The prompts, one by one"), ui.open_classic))
    rows = [r for r in rows if not (ui.guest and r[1] != "Contribute")]
    cols = 2 if w >= 440 else 1
    gap = 10
    tw = (w - 2 * PAD - gap * (cols - 1)) / cols
    cells = [lambda x, y, ic=ic, label=label, sub=sub, fn=fn: mini_tile(cr, ui, hits, x, y, tw, ic, label, sub, fn)
             for ic, label, sub, fn in rows]
    if not ui.guest and ui.warm:
        cells += [lambda x, y: switch_tile(cr, ui, hits, x, y, tw, tr("Adapt by itself"), tr("While charging"),
                                           ui.warm.auto_adapt, ui.toggle_auto_adapt),
                  lambda x, y: switch_tile(cr, ui, hits, x, y, tw, tr("Suggest letters to practise"), tr("Home suggests letters"),
                                           ui.warm.needs_on, ui.toggle_needs)]
    for i, cell in enumerate(cells):
        r, c = divmod(i, cols)
        cell(PAD + c * (tw + gap), y + r * (MINI_H + gap))
    y += -(-len(cells) // cols) * (MINI_H + gap)
    return page_end(cr, ui, y + 6)


MINI_H = 60                      # a narrow row of the workshop's grid


def mini_tile(cr, ui, hits, x, y, w, ic, label, sub, fn):
    """one entry of the workshop's grid: a small icon, the name and one short line"""
    k = ui.theme
    PT.box(cr, x, y, w, MINI_H, k["rowR"], bg=k.sheet)
    icon(cr, ic, 24, x + 26, y + MINI_H / 2, k.ink)
    SL.text(cr, x + 50, y + 8, w - 86, label, k["row"], k.ink, weight=600)
    SL.text(cr, x + 50, y + 8 + SL.line_h(cr, k["row"]) + 2, w - 86, sub, k["sub"], k.soft)
    icon(cr, "chevron_right", 22, x + w - 20, y + MINI_H / 2, k.ink)
    hits.add(x, y, w, MINI_H, fn)


def switch_tile(cr, ui, hits, x, y, w, label, sub, on, fn):
    k = ui.theme
    card(cr, k, x, y, w, MINI_H)
    SL.text(cr, x + 14, y + 8, w - 110, label, k["row"], k.ink, weight=600)
    SL.text(cr, x + 14, y + 8 + SL.line_h(cr, k["row"]) + 2, w - 110, sub, k["sub"], k.soft)
    btn(cr, k, hits, x + w - 84, y + (MINI_H - 44) / 2, tr("On") if on else tr("Off"), fn, pri=on, w=72, h=44)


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
    y = PGS.head(cr, ui, hits, w, tr(HOME_SUB)) if head else 0
    y = PG.body(cr, y)
    return letters_row(cr, ui, hits, w, y, (tr("Home"), ui.go_home), tr("My letters"), tr(W.LETTERS_SUB), (tr("All letters"), ui.letters_to_all))


def letters_bottom(cr, ui, hits, w, h, canvas=None, foot=True):
    """the writing pages' bottom: a word where there is one, and Previous, Page n of m, Next page (the last page's
    All letters) -> its height"""
    k = ui.theme
    fill(cr, ui, w, h)
    wr = ui.lb["w"]
    items_w = (btn_w(cr, k, tr("Previous")) + 12 + PT.measure(cr, tr("Page %d of %d") % (wr.page, wr.pages), k["mono"])[0] + 12 +
               btn_w(cr, k, tr("All letters") if wr.page >= wr.pages else tr("Next page")))
    hint = ui.lb["note"]
    room = w - 2 * PAD - items_w - 14
    th = PT.measure(cr, hint, k["sub"], maxw=max(80, room), wrap=True)[1] if hint else 0
    rh = max(76, th + 28)
    y = (rh - BTN_H) / 2
    if hint:
        PT.text(cr, hint, k["sub"], PAD, (rh - th) / 2, k.soft, maxw=max(80, room), wrap=True)
    right = w - PAD
    nl = tr("All letters") if wr.page >= wr.pages else tr("Next page")
    nw = btn_w(cr, k, nl)
    btn(cr, k, hits, right - nw, y, nl, ui.letters_to_all if wr.page >= wr.pages else (lambda: ui.letters_turn(1)), pri=True, w=nw)
    right -= nw + 12
    lw = PT.measure(cr, tr("Page %d of %d") % (wr.page, wr.pages), k["mono"])[0]
    _, lh = PT.measure(cr, tr("Page"), k["mono"])
    PT.text(cr, tr("Page %d of %d") % (wr.page, wr.pages), k["mono"], right - lw, y + (BTN_H - lh) / 2, k.ink)
    right -= lw + 12
    pw = btn_w(cr, k, tr("Previous"))
    btn(cr, k, hits, right - pw, y, tr("Previous"), (lambda: ui.letters_turn(-1)) if wr.page > 1 else None, w=pw)
    return rh


def letters_grid(cr, ui, w, h, z, inkstyle=None, ppm=0.0):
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
            _, th = PT.measure(cr, tr(why), k["sub"], maxw=sw / z - 24, wrap=True)
            PT.text(cr, tr(why), k["sub"], 12, sh / z - th - 8, k.soft, maxw=sw / z - 24, wrap=True)
        if wr.clear_rect(c):
            tw, th = PT.measure(cr, tr("Clear"), k["sub"])
            cx = sw / z - 12 - tw
            PT.text(cr, tr("Clear"), k["sub"], cx, (LT_CLEAR_H - th) / 2, k.ink)
            cr.set_source_rgba(*PT.color(k.ink))
            cr.set_line_width(1)
            cr.move_to(cx, (LT_CLEAR_H + th) / 2 + 1.5)
            cr.line_to(cx + tw, (LT_CLEAR_H + th) / 2 + 1.5)
            cr.stroke()
        cr.restore()
        cr.restore()
        # the ink as written (in the area's px, unclipped to the space: a stroke belongs to the space most of it lies in)
        cr.save()
        if inkstyle is not None:            # the person's pen choice (Settings > Pen), display only: the same points
            cr.translate(sx, sy)
            if inkstyle.paint(cr, sp.strokes, ppm, PT.color(k.pen), live=wr.cur):
                cr.restore()
                continue
            cr.translate(-sx, -sy)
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
        items.append((tr("Go on writing"), ui.letters_go_on, True, "edit"))
    elif not full:
        items.append((tr("Go on writing"), ui.letters_go_on, True, "edit"))
    else:
        items.append((tr(W.REDRAW_NAME), ui.open_hand, True))
        items.append((tr("Write your best"), ui.start_letters_best, False))
    if not ui.guest and ui.pick_ready():
        items.insert(0, (tr("Which one is nicer?"), ui.start_pick, False))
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
    y = PGS.head(cr, ui, hits, w, tr(HOME_SUB))
    y = PG.body(cr, y)
    lb = ui.lb
    if not lb or ui.letters_view() is None:
        PT.text(cr, tr(W.LETTERS_LOADING), k["row"], PAD, y + 24, k.soft, maxw=w - 2 * PAD, wrap=True)
        return page_end(cr, ui, y + 80)
    full = ui.letters_full()
    ui.letters_glyph_sync()
    y = letters_row(cr, ui, hits, w, y, (tr("Home"), ui.go_home), tr("My letters"), tr(W.LETTERS_ALL_SUB_FULL if full else W.LETTERS_ALL_SUB))
    hint = tr(W.LETTERS_OPENED if full and lb["opened"] and not ui.guest else W.LETTERS_ALL_HINT_FULL if full else W.LETTERS_ALL_HINT)
    # the foot first (its height), then the overview in what is left
    probe = cairo_probe()
    fh = letters_footer(probe, ui, Hits(), w, 0, hint)
    y += 8
    fy = max(y + 120, h - fh)
    letters_overview(cr, ui, hits, PAD, y, w - 2 * PAD, fy - y - 4)
    PG.foot(cr, fy, strict=True)                     # the foot stays; a large text splits the overview's body in pages
    return letters_footer(cr, ui, hits, w, fy, hint)


def cairo_probe():
    import cairo
    return cairo.Context(cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None))


# ---------------------------------------------------------------- See it in my hand

SEE_TITLE = N_("Write")
LOAN_H = 44                       # the line under the preview: the letters still on loan and the way to write them


def see_preview(cr, ui, hits, w, y, ph, styles=True):
    """the style picked and the text in the person's hand, in a box ph high, and a line of the letters still on
    loan (with the way to write them) or that every one is theirs, in a slot of LOAN_H -> the y below (the person's
    font is there: see_ready)"""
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
        PT.text(cr, tr("What you write shows here, in your hand."), k["sub"], PAD + 18, y + ph / 2 - 12, k.soft, maxw=w - 2 * PAD - 36)
    y += ph + 6
    loan = sorted({c for c in text if c.isalnum() and not FV._in_font(f.get("model"), c)}, key=ord)
    if loan:
        bw = btn_w(cr, k, tr("Write the missing ones"), "draw")
        btn(cr, k, hits, w - PAD - bw, y + (LOAN_H - BTN_H) / 2 - 2, tr("Write the missing ones"), ui.write_missing_of_text,
            pri=True, icon_name="draw", w=bw)
        SL.text(cr, PAD, y + 4, w - 2 * PAD - bw - 14, tr("Not yet yours: ") + " ".join(loan[:20]), k["sub"], k.soft,
                lines=2)
    elif text and styles:
        SL.text(cr, PAD, y + 4, w - 2 * PAD, tr("Every letter here is your own."), k["sub"], k.soft)
    return y + (LOAN_H if w >= NARROW_COL else LOAN_H - 8)


SEE_PREVIEW_H = 100


def see_page(cr, ui, hits, w, h):
    """FR-008: the page where the keyboard's field is open (the person typing or editing the text) and where
    the font is not ready yet. The pen's page is see_top and see_bottom around the writing area"""
    k = ui.theme
    fill(cr, ui, w, h)
    y = PGS.head(cr, ui, hits, w, tr(HOME_SUB))
    y = home_bar(cr, ui, hits, w, y)
    y = PG.body(cr, y)
    model = PGS.preview_model(ui)
    if model and ui.see_typing:
        y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, tr("In my hand"), tr("Type or edit"), tr("Your text is open for typing."),
                      small=True)
        btn(cr, k, hits, PAD, y, tr("Use the pen"), ui.see_close_keyboard, pri=True, icon_name="edit")
        y += BTN_H + 14
        ui.see_rect = (PAD, y, w - 2 * PAD, 52)       # the window's text field sits here
        PT.box(cr, PAD, y, w - 2 * PAD, 52, k["btnR"], bg=k.paper, shadow=k.edge(k.ink))
        y += 52 + 16
        y = see_preview(cr, ui, hits, w, y, 190 if w > h else 260)
    else:
        y = page_head(cr, k, PAD, y + 18, w - 2 * PAD, tr("In my hand"), tr("Your words in your hand"), small=True)
        PT.text(cr, tr("You have no font yet. Write some letters in My letters first."),
                k["row"], PAD, y, k.soft, maxw=w - 2 * PAD, wrap=True)
        y += 70
        btn(cr, k, hits, PAD, y, tr("Write your best"), ui.start_letters_best, pri=True, icon_name="draw")
        y += BTN_H + 12
    return page_end(cr, ui, y + 16)


# ---------------------------------------------------------------- Write (spec 011 FR-006, FR-006a)

WRITE_TITLE = N_("Write")
WRITE_HINT = N_("Write anything, as fast as you like. When you pause, it shows as set below.")
HAND_HINT = N_("Write with the pen. Choices for what you wrote show up here.")
HAND_LOCKED = N_("Redraw in my hand opens when your alphabet is full.")
REDRAW_W = 270                    # the switch beside the steps
GEN_W = 190                       # and the Generator switch next to it (the same row)
BESIDE_W = 760 + GEN_W + 10       # a bottom this wide has the switches beside the steps, else among the controls
PROMPT_LINES = 3                  # the prompt's lines in its slot: a longer one is cut (the longest shipped one fits in two)
LEARN_H = 30                      # the line of what will be learned: one line, always there
ROW_GAP = 10
ICON_KEY_W = 700                  # a bottom narrower than this gets the keyboard control as an icon only
NARROW_COL = 400                  # a column narrower than this (a turned window's) gets the keyboard as an icon only


def prompt_slot_h(cr, ui, w):
    """the height of the prompt's slot: its ask line and PROMPT_LINES lines of the prompt, whatever the prompt is"""
    k = ui.theme
    return 8 + SL.line_h(cr, k["sub"]) + 4 + SL.line_h(cr, k["promptS"]) * PROMPT_LINES + 6


def prompt_block(cr, ui, w, y):
    """the prompt over the area, in its slot of fixed height -> the y below"""
    k = ui.theme
    kind, text = (ui.play or {}).get("prompt") or W.OPEN_PROMPT
    ask = tr(W.ASK.get(kind, ""))
    y0 = y
    y += 8
    if kind in ("copy", "twister"):
        SL.text(cr, PAD, y, w - 2 * PAD, ask, k["sub"], k.soft)
        y += SL.line_h(cr, k["sub"]) + 4
        f = k["promptS"] if len(text) > 16 or w < PGS.NARROW else k["prompt"]
        SL.text(cr, PAD, y, w - 2 * PAD, text, f, k.ink, lines=PROMPT_LINES)
    elif kind == "open":
        SL.text(cr, PAD, y, w - 2 * PAD, ask, k["row"], k.ink, lines=PROMPT_LINES)
    else:
        SL.text(cr, PAD, y, w - 2 * PAD, text, k["promptS"], k.ink, lines=2)
        y += SL.line_h(cr, k["promptS"]) * 2 + 4
        SL.text(cr, PAD, y, w - 2 * PAD, ask, k["sub"], k.soft)
    return y0 + prompt_slot_h(cr, ui, w)


def write_top(cr, ui, hits, w, h=None, head=True):
    """FR-006a, FR-006b: the head with its one-line title; the prompt, when one is shown, in a slot of fixed height
    -> the y below (the redraw is drawn in the area, FR-008)"""
    k = ui.theme
    if h:
        fill(cr, ui, w, h)
    y = PG.body(cr, 0)
    if head:
        y = PGS.head(cr, ui, hits, w, tr(HOME_SUB))
        y = home_bar(cr, ui, hits, w, y, tr(WRITE_TITLE))
        y = PG.body(cr, y)
    else:
        y += 6                                         # (the column of a turned window: the title is in the head)
    if (ui.play or {}).get("kind") == "something":
        y = prompt_block(cr, ui, w, y)
    elif not head:
        y += 4
    return y


def _left(ui, w, prompting, canvas=None):
    """the controls at the left under the writing: the redraw switch when it is not beside the steps, the prompt's,
    and the keyboard's (only with the redraw on)"""
    items = []
    if not ui.guest and w - 2 * PAD < BESIDE_W:
        items.append(redraw_item(ui, canvas) + (SWITCH,))
        items.append(gen_item(ui, canvas, False) + (SWITCH,))
    if prompting:
        items += [(tr("Another one"), ui.another_prompt, False), (tr("No prompt"), ui.open_sheet, False)]
    else:
        items.append((tr("Give me something to write"), ui.another_prompt, False, "edit"))
    if ui.hand_on():
        items.append((tr("Keyboard") if w >= ICON_KEY_W else "", ui.see_open_keyboard, False, "keyboard"))
    return items


def redraw_item(ui, canvas):
    """the redraw switch as a control: filled while on, plain while off, dim and without a tap before the
    alphabet is full (the strip says what opens it)"""
    fn = (lambda: ui.pick_redraw(canvas.payload() if canvas else None))
    return (tr(W.REDRAW_NAME), fn, ui.hand_on() and not ui.gen_chosen(), "draw")


def gen_item(ui, canvas, named=True):
    """the Generator switch: the text written by the handwriting generator, in the same result area; one of the two.
    Among the controls (named=False) it is the icon alone, as the keyboard's is when the room is short: the second
    switch must not cost a row there"""
    fn = (lambda: ui.pick_gen(canvas.payload() if canvas else None))
    return (tr(W.GEN_NAME) if named else "", fn, ui.gen_chosen(), "auto_awesome")


SWITCH = "switch"                 # marks the two switches among the controls: always one row of their own, whatever the width


def _switch_row(cr, k, items, avail):
    """the two switches as one row: the name of the first is cut (fit) before the row would need a second one, so
    the pair never costs more than one row at any width"""
    ws = [btn_w(cr, k, it[0], it[3]) for it in items]
    over = sum(ws) + ROW_GAP * (len(ws) - 1) - avail
    if over > 0:
        ws[0] = max(btn_w(cr, k, "", items[0][3]), ws[0] - over)
    return [(it, bw) for it, bw in zip(items, ws)]


def _pack(cr, k, items, avail):
    """the controls in rows from the left; the two switches (SWITCH) are one unit that is never split over two rows"""
    rows, x = [[]], 0
    i = 0
    while i < len(items):
        if SWITCH in items[i][4:]:
            j = i
            while j < len(items) and SWITCH in items[j][4:]:
                j += 1
            unit = _switch_row(cr, k, items[i:j], avail)
            i = j
        else:
            unit = [(items[i], min(btn_w(cr, k, items[i][0], items[i][3] if len(items[i]) > 3 else None), avail))]
            i += 1
        uw = sum(bw for _, bw in unit) + ROW_GAP * (len(unit) - 1)
        if rows[-1] and x + uw > avail:
            rows.append([])
            x = 0
        rows[-1].extend(unit)
        x += uw + ROW_GAP
    return rows


def _control_rows(cr, ui, w, left, keep):
    """-> (rows of the left controls, whether Discard and Save share the last of them): the left ones from the left,
    the two at the right"""
    k = ui.theme
    avail = w - 2 * PAD
    rows = _pack(cr, k, left, avail)
    lastw = sum(bw for _, bw in rows[-1]) + ROW_GAP * max(0, len(rows[-1]) - 1)
    kw = sum(btn_w(cr, k, it[0], it[3] if len(it) > 3 else None) for it in keep) + ROW_GAP
    return rows, lastw + 14 + kw <= avail


def control_rows_n(cr, ui, w):
    """the number of rows of controls, for the worst case of what is shown (so that the height never changes)"""
    keep = [(tr("Discard"), None, False), (tr("Save") if ui.guest else tr("Save redrawn"), None, True)]
    worst = 1
    for prompting in (False, True):
        left = [(tr("Another one"), None, False), (tr("No prompt"), None, False)] if prompting else [(tr("Give me something to write"), None, False, "edit")]
        if not ui.guest:
            if w - 2 * PAD < BESIDE_W:
                left.insert(0, ("", None, False, "auto_awesome", SWITCH))
                left.insert(0, (tr(W.REDRAW_NAME), None, False, "draw", SWITCH))
            left.append((tr("Keyboard") if w >= ICON_KEY_W else "", None, False, "keyboard"))
        rows, share = _control_rows(cr, ui, w, left, keep)
        worst = max(worst, len(rows) + (0 if share else 1))
    return worst


def step_rows(ui, w):
    """the strength control: one row of the steps, two when the width is short (a function of the width only)"""
    return 1 if w - 2 * PAD >= 540 else 2


def write_bottom(cr, ui, hits, w, h, canvas):
    """FR-006a, FR-006b, FR-008a, FR-020: under the area, the strip (what is going on in a line, or the unsure words and the
    other readings with the ways to put them right, in pages), the line of what will be learned, the strength control,
    the prompt's and the keyboard's controls, and Discard and Save; the height is the same whatever is shown -> height"""
    k = ui.theme
    fill(cr, ui, w, h)
    PG.body(cr, 0)
    pl = ui.play or {}
    has_ink = bool(canvas and canvas.strokes)
    prompting = pl.get("kind") == "something"
    hand = ui.hand_on()
    y = 8
    groups = []                                        # the unsure words, quietly beside the writing (FR-020)
    for u in ui.neat_unsure:
        words = ", ".join(tr("“%s”") % x for x in u["words"][:3])
        ln = u["line"]
        items = [(a, (lambda a=a, ln=ln: ui.put_right(ln, a)), ui.neat_choices.get(ln) == a) for a in u["alts"]]
        items.append((tr("Leave it"), lambda ln=ln: ui.put_right(ln, None), ln in ui.neat_choices and ui.neat_choices[ln] is None))
        groups.append((tr("Not sure about %s. Is it:") % words if u["alts"] else tr("Not sure about %s.") % words, items))
    ch = ui.see_choices() if hand else []
    if ch:                                             # with the redraw on: the other readings, then the next words
        groups.append((tr("Tap a choice to use it."),
                       [(c.label, (lambda i=i: ui.see_choose(i)), False, "add" if c.kind == "predict" else None)
                        for i, c in enumerate(ch)]))
    if ui.hand_hint:
        groups = [(tr(HAND_LOCKED), [(tr("Write my letters"), lambda: ui.go("letters"), True, "edit")])]
    if groups:
        chips = SL.Chips(cr, ui, w - 2 * PAD, groups, "strip")
        SL.text(cr, PAD, y, w - 2 * PAD, chips.label, k["sub"], k.soft)
        chips.draw(cr, hits, PAD, y + 26)
    else:
        if ui.msg:
            status, col = ui.msg, k.ink
        elif ui.neat_busy or (hand and ui.see_busy and has_ink):
            status, col = (tr("Reading…") if hand else tr("Neatening…")), k.soft
        elif ui.sheet_note:
            status, col = ui.sheet_note, k.soft
        elif not ui.guest and ui.hand_known() and not ui.hand_ok() and not has_ink:
            status, col = tr(HAND_LOCKED), k.soft
        elif hand and not has_ink and not ui.see_text:
            status, col = tr(HAND_HINT), k.soft
        elif hand:
            status, col = "", k.soft
        else:
            status, col = (tr(WRITE_HINT) if not prompting and not has_ink else ""), k.soft
        SL.text(cr, PAD, y, w - 2 * PAD, status, k["sub"], col, lines=3)
    y += SL.SLOT_H
    SL.text(cr, PAD, y, w - 2 * PAD, W.learn_line(ui.learn_plan(has_ink), has_ink, ui.guest), k["sub"], k.ink)
    y += LEARN_H
    steps = [(s, tr(W.WRITE_STEP_NAMES[s]), (lambda s=s: ui.pick_step(s, canvas.payload() if canvas else None)))
             for s in W.WRITE_STEPS]
    per = len(steps) if step_rows(ui, w) == 1 else (len(steps) + 1) // 2
    sh = BTN_H if w >= NARROW_COL else BTN_H - 6        # (a column's two rows are a little lower)
    beside = not ui.guest and w - 2 * PAD >= BESIDE_W   # the two switches at the end of the one row of steps
    for i in range(0, len(steps), per):
        sw_w = w - 2 * PAD - (REDRAW_W + GEN_W + 2 * ROW_GAP if beside else 0)
        PGS.segs(cr, k, hits, PAD, y, sw_w, steps[i:i + per], ui.write_step(), h=sh)
        if beside:
            it = redraw_item(ui, canvas)
            btn(cr, k, hits, w - PAD - GEN_W - ROW_GAP - REDRAW_W, y + (sh - BTN_H) / 2, it[0], it[1], pri=it[2], icon_name=it[3], w=REDRAW_W, fit=True)
            it = gen_item(ui, canvas)
            btn(cr, k, hits, w - PAD - GEN_W, y + (sh - BTN_H) / 2, it[0], it[1], pri=it[2], icon_name=it[3], w=GEN_W, fit=True)
        y += sh + (8 if w >= NARROW_COL else 4)
    y += 4
    keep = [(tr("Discard"), ui.let_go if has_ink else None, False),
            (tr("Save redrawn") if hand else tr("Save"), ui.keep_sheet if has_ink else None, True)]
    rows, share = _control_rows(cr, ui, w, _left(ui, w, prompting, canvas), keep)
    total = control_rows_n(cr, ui, w)
    for r, row in enumerate(rows):
        x = PAD
        for it, bw in row:
            ic = it[3] if len(it) > 3 else None
            x += btn(cr, k, hits, x, y + r * (BTN_H + ROW_GAP), it[0], it[1], pri=bool(it[2]), icon_name=ic, w=bw, fit=True) + ROW_GAP
    kr = len(rows) - 1 if share else len(rows)
    btns_right(cr, k, hits, w - PAD, y + kr * (BTN_H + ROW_GAP), keep)
    return y + total * (BTN_H + ROW_GAP) + 4
