# SPDX-License-Identifier: GPL-2.0-or-later
"""The decorations of the pages (spec 011 FR-006c): the voice's own watermarks, dividers, fasteners and
accents from glassine_ui (the same drawings the shell and the settings app use), plus the app's door
icons. Every one is a flat light tone, drawn under the content and clipped to its own surface, never a
touch target; a voice that declines one gets none."""
import math

from glassine_ui import paint as PT

DIVIDER_H = PT.DIVIDER_H


def radius(k):
    """the voice's card corner (its first radius), design px"""
    try:
        return PT.px(str(k["cardR"]).split()[0])
    except (ValueError, KeyError):
        return 0.0


def watermark(cr, k, place, x, y, w, h, r=0, pick=0):
    """the voice's faint drawing over the surface x, y, w, h (corners of radius r), place: "corner" (lower
    right) or "centre". Draw it right after the surface's paper and before its content. -> drawn?"""
    if w < 90 or h < 60:
        return False
    return bool(PT.underlay(cr, k.v, place, x, y, w, h, r, pick))


def divider(cr, k, x, y, w, pick=0):
    """the voice's divider in a line w wide -> its height (the plain rule where the voice declines)"""
    if w < 160 or not PT.divider(cr, k.v, x, y, w, pick):
        PT.rule(cr, x, y + DIVIDER_H / 2, w, k["sep"])
    return DIVIDER_H


def accent_size(k, use="accent-large", pick=0):
    return PT.decoration_size(k.v, use, pick)


def accent(cr, k, use, x, y, pick=0):
    """an accent or a fastener with its top left at x, y -> its (w, h), (0, 0) when the voice declines"""
    if not PT.decoration(cr, k.v, use, x, y, pick):
        return 0, 0
    return PT.decoration_size(k.v, use, pick)


def door_mark(cr, k, did, x, y, w, h, r=0):
    """a door's own watermark in its tile's lower right, in the voice's one faint tone, clipped to the tile: a
    line tidying itself (neat), letterforms (letters), an eye (see), a quill's nib (write). False where the voice
    declines its underlays."""
    if PT._answer(k.v, "underlay-corner", 0) is None or w < 90 or h < 60:
        return False
    s = min(0.95 * h, 0.55 * w)
    cr.save()
    PT.rrect(cr, x + 3, y + 3, w - 6, h - 6, max(0, r - 3))
    cr.clip()
    cr.translate(x + w - s * 0.92, y + h - s * 0.95)
    cr.scale(s / 100.0, s / 100.0)
    cr.set_source_rgba(*PT.color(k.v["scheme"]["underlay"]))
    cr.set_line_width(7)
    cr.set_line_cap(1)
    cr.set_line_join(1)
    cr.set_dash([])
    if did == "neat":                                  # four lines, shaky on top and straight at the bottom
        for i, amp in enumerate((9, 5.5, 2.5, 0)):
            _wavy(cr, 6, 94, 22 + i * 19, amp, 6)
            cr.stroke()
    elif did == "letters":                             # a big "a" and the stem of a "b"
        cr.arc(34, 62, 24, 0, 2 * math.pi)
        cr.stroke()
        cr.move_to(58, 40)
        cr.curve_to(58, 66, 58, 84, 70, 86)
        cr.stroke()
        cr.move_to(84, 8)
        cr.line_to(84, 86)
        cr.stroke()
        cr.arc(84, 62, 0.1, 0, 6.3)
        cr.stroke()
    elif did == "see":                                 # an eye
        cr.move_to(4, 50)
        cr.curve_to(28, 12, 72, 12, 96, 50)
        cr.curve_to(72, 88, 28, 88, 4, 50)
        cr.close_path()
        cr.stroke()
        cr.arc(50, 50, 17, 0, 2 * math.pi)
        cr.stroke()
        cr.arc(50, 50, 5, 0, 2 * math.pi)
        cr.fill()
    else:                                              # a quill's nib with its slit
        cr.move_to(50, 94)
        cr.curve_to(18, 62, 22, 30, 50, 6)
        cr.curve_to(78, 30, 82, 62, 50, 94)
        cr.close_path()
        cr.stroke()
        cr.move_to(50, 94)
        cr.line_to(50, 38)
        cr.stroke()
        cr.arc(50, 34, 4, 0, 2 * math.pi)
        cr.fill()
    cr.restore()
    return True


# ---------------------------------------------------------------- the doors' icons

def _stroke(cr, col, wd):
    cr.set_source_rgba(*PT.color(col))
    cr.set_line_width(wd)
    cr.set_line_cap(1)
    cr.set_line_join(1)
    cr.set_dash([])


def _wavy(cr, x0, x1, y, amp, n):
    cr.move_to(x0, y)
    seg = (x1 - x0) / n
    for i in range(n):
        s = -1 if i % 2 else 1
        cr.curve_to(x0 + seg * (i + 0.3), y - s * amp * 1.6, x0 + seg * (i + 0.7), y - s * amp * 1.6, x0 + seg * (i + 1), y)


def _sparkle(cr, cx, cy, r):
    cr.move_to(cx, cy - r)
    cr.curve_to(cx, cy - r * 0.2, cx + r * 0.2, cy, cx + r, cy)
    cr.curve_to(cx + r * 0.2, cy, cx, cy + r * 0.2, cx, cy + r)
    cr.curve_to(cx, cy + r * 0.2, cx - r * 0.2, cy, cx - r, cy)
    cr.curve_to(cx - r * 0.2, cy, cx, cy - r * 0.2, cx, cy - r)
    cr.close_path()


def _page(cr, x, y, w, h, r):
    cr.new_path()
    cr.move_to(x + r, y)
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 1.5 * math.pi)
    cr.close_path()


def door_icon(cr, k, did, cx, cy, s):
    """one of the four doors' icons in a box s x s around cx, cy: flat black and grey lines, round ends"""
    u = s / 64.0
    cr.save()
    cr.translate(cx - s / 2, cy - s / 2)
    cr.scale(u, u)
    ink, grey = k.ink, k.dim if k.dim else k.soft
    lw = 3.4
    if did == "neat":                                  # a sheet: a shaky line, then straight ones, a sparkle
        _page(cr, 10, 6, 40, 52, 5)
        cr.set_source_rgba(*PT.color(k.paper))
        cr.fill_preserve()
        _stroke(cr, ink, lw)
        cr.stroke()
        _stroke(cr, grey, lw)
        _wavy(cr, 17, 43, 22, 1.8, 5)
        cr.stroke()
        _stroke(cr, ink, lw)
        cr.move_to(17, 33)
        cr.line_to(43, 33)
        cr.move_to(17, 44)
        cr.line_to(35, 44)
        cr.stroke()
        _sparkle(cr, 51, 13, 9)
        cr.set_source_rgba(*PT.color(k.paper))
        cr.fill_preserve()
        _stroke(cr, ink, 2.6)
        cr.stroke()
    elif did == "letters":                             # a hand's "a" and "b" on a baseline
        _stroke(cr, grey, 2.6)
        cr.set_dash([4, 4])
        cr.move_to(5, 46)
        cr.line_to(59, 46)
        cr.stroke()
        cr.set_dash([])
        _stroke(cr, ink, lw + 0.6)
        cr.new_path()
        cr.arc(20, 37, 9.5, 0, 2 * math.pi)
        cr.stroke()
        cr.move_to(29.5, 28)
        cr.curve_to(29.5, 38, 29.5, 44, 34, 46)
        cr.stroke()
        cr.move_to(44, 12)
        cr.curve_to(44, 28, 44, 40, 44, 46)
        cr.stroke()
        cr.new_path()
        cr.arc(51, 37, 8, 0, 2 * math.pi)
        cr.stroke()
        _stroke(cr, grey, 2.6)
        cr.move_to(8, 56)
        cr.line_to(30, 56)
        cr.stroke()
    elif did == "see":                                 # an open book: shaky lines left, neat lines right
        cr.move_to(32, 17)
        cr.curve_to(24, 10, 14, 10, 5, 13)
        cr.line_to(5, 51)
        cr.curve_to(14, 48, 24, 48, 32, 55)
        cr.curve_to(40, 48, 50, 48, 59, 51)
        cr.line_to(59, 13)
        cr.curve_to(50, 10, 40, 10, 32, 17)
        cr.close_path()
        cr.set_source_rgba(*PT.color(k.paper))
        cr.fill_preserve()
        _stroke(cr, ink, lw)
        cr.stroke()
        cr.move_to(32, 17)
        cr.line_to(32, 55)
        cr.stroke()
        _stroke(cr, grey, 2.6)
        for i, y in enumerate((23, 31, 39)):
            _wavy(cr, 11, 26, y + 1, 1.2, 3)
        cr.stroke()
        _stroke(cr, ink, 2.6)
        for y, x1 in ((23, 53), (31, 53), (39, 46)):
            cr.move_to(38, y)
            cr.line_to(x1, y)
        cr.stroke()
    else:                                              # a pencil above a written line
        cr.move_to(14, 44)
        cr.line_to(20, 30)
        cr.line_to(46, 4)
        cr.line_to(54, 12)
        cr.line_to(28, 38)
        cr.close_path()
        cr.set_source_rgba(*PT.color(k.paper))
        cr.fill_preserve()
        _stroke(cr, ink, lw)
        cr.stroke()
        cr.move_to(14, 44)
        cr.line_to(20, 30)
        cr.line_to(28, 38)
        cr.close_path()
        cr.set_source_rgba(*PT.color(ink))
        cr.fill()
        _stroke(cr, ink, 2.6)
        cr.move_to(41, 9)
        cr.line_to(49, 17)
        cr.stroke()
        _stroke(cr, ink, lw)
        _wavy(cr, 8, 56, 54, 2.2, 6)
        cr.stroke()
    cr.restore()
