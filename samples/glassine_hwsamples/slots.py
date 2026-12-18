# SPDX-License-Identifier: GPL-2.0-or-later
"""Slots: the fixed-size places of a page where what comes and goes is drawn (spec 011 FR-006b). A slot has
a height that does not depend on what is in it; what does not fit is shortened or turned to in pages, so
that what appears later (a message, choices, unsure words) never makes a page taller."""
from glassine_ui import paint as PT

from .look import BTN_H, PAD, btn, btn_w

GAP = 8
SLOT_H = 26 + BTN_H + 8                            # the slot of a page's choices: a line of words over one row of chips


def fit_text(cr, text, font, w, lines, weight=None):
    """text cut to `lines` lines at width w, ending in … where it was cut -> (the text, its height)"""
    text = " ".join((text or "").split())
    _, h1 = PT.measure(cr, "Ag", font, weight=weight, maxw=w)
    room = h1 * lines + 2
    _, h = PT.measure(cr, text, font, weight=weight, maxw=w, wrap=True)
    if h <= room:
        return text, h
    lo, hi = 0, len(text)
    while lo < hi:                                     # the longest prefix that still fits
        mid = (lo + hi + 1) // 2
        if PT.measure(cr, text[:mid].rstrip() + "…", font, weight=weight, maxw=w, wrap=True)[1] <= room:
            lo = mid
        else:
            hi = mid - 1
    cut = text[:lo].rstrip() + "…"
    return cut, PT.measure(cr, cut, font, weight=weight, maxw=w, wrap=True)[1]


def line_h(cr, font, weight=None):
    return PT.measure(cr, "Ag", font, weight=weight)[1]


def text(cr, x, y, w, s, font, col, lines=1, weight=None):
    """s in at most `lines` lines at x, y, w wide -> the height of `lines` lines (the slot's, not the text's)"""
    t, _ = fit_text(cr, s, font, w, lines, weight)
    PT.text(cr, t, font, x, y, col, weight=weight, maxw=w, wrap=True)
    return line_h(cr, font, weight) * lines


class Chips:
    """choices in one row of BTN_H, in pages when they don't all fit: groups = [(label, [(text, fn, primary, icon)])];
    a page holds the choices of one group (the label says which) and the control that turns the pages shows
    "page/pages". The page shown is kept in ui.chip_pages under key; a new set of choices starts at page 1."""

    def __init__(self, cr, ui, w, groups, key):
        k = ui.theme
        self.ui, self.k, self.w = ui, k, w
        sig = repr([(g[0], [i[0] for i in g[1]]) for g in groups])
        self.key = key
        self.state = ui.__dict__.setdefault("chip_pages", {})
        if self.state.get(key, (None, 0))[0] != sig:
            self.state[key] = (sig, 0)
        self.sig = sig
        self.more_w = btn_w(cr, k, "9/9", "chevron_right")
        for avail in (w, w - self.more_w - GAP):
            self.pages = self._pack(cr, groups, avail)
            if len(self.pages) <= 1:
                break
        self.n = len(self.pages)

    def _pack(self, cr, groups, avail):
        k = self.k
        pages = []
        for label, items in groups:
            row, x = [], 0
            for it in items:
                bw = min(btn_w(cr, k, it[0], it[3] if len(it) > 3 else None), avail)
                if row and x + bw > avail:
                    pages.append((label, row))
                    row, x = [], 0
                row.append((it, bw))
                x += bw + GAP
            if row or not items:
                pages.append((label, row))
        return pages

    @property
    def at(self):
        return min(self.state[self.key][1], max(0, self.n - 1))

    @property
    def label(self):
        return self.pages[self.at][0] if self.pages else ""

    def turn(self):
        self.state[self.key] = (self.sig, (self.at + 1) % max(1, self.n))
        self.ui.redraw()

    def turner(self):
        """what a tap on the control does, the same across repaints (a function of the page's state, not of this object)"""
        return lambda state=self.state, key=self.key, sig=self.sig, at=self.at, n=self.n, ui=self.ui: (
            state.__setitem__(key, (sig, (at + 1) % max(1, n))), ui.redraw())

    def draw(self, cr, hits, x, y):
        k = self.k
        x0 = x
        if not self.pages:
            return
        for it, bw in self.pages[self.at][1]:
            ic = it[3] if len(it) > 3 else None
            x += btn(cr, k, hits, x, y, it[0], it[1], pri=bool(it[2]), icon_name=ic, w=bw, fit=True) + GAP
        if self.n > 1:
            label = "%d/%d" % (self.at + 1, self.n)
            btn(cr, k, hits, x0 + self.w - self.more_w, y, label, self.turner(), icon_name="chevron_right", icon_after=True,
                w=self.more_w)
