# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's pen ink on the writing areas (GlassineOS/shell spec 023, GlassineOS/ui spec 007).

The panel daemon previews a pen stroke in the ink the person chose in Settings (pen, brush, charcoal,
calligraphy). When the pen pauses, the page draws the stroke itself; without this it would be a line of one
width and the choice would be gone. This paints the strokes with glassine_ui.penstyle, the painter that
draws with the daemon's numbers, so the finished writing keeps the look of the preview.

DISPLAY ONLY. The strokes the page holds are read, never changed: not reordered, resampled, smoothed,
filtered or stored differently, and pressure for the painter is read from the points, never written to them.
What the recognizer gets, what is neatened and what becomes a sample are the page's own lists, exactly as
without a pen choice (tests/test_inkstyle.py). Without glassine_ui.penstyle, or without a choice in
eink.conf, paint() answers False and the caller draws as it always did."""

try:
    from glassine_ui import penstyle as PS
except ImportError:                     # an older glassine_ui: no style, the page draws as before
    PS = None

PRESSURE = 3                            # a point is (x, y, time, pressure, tilt_x, tilt_y)
DEFAULT_PER_MM = 1 / 0.224              # a screen whose size isn't known (letters.DEFAULT_PER_MM)


class InkStyle:
    """one per writing area: the style, the painter and the cache of finished strokes"""

    def __init__(self, loader=None):
        self.custom = loader is not None                 # (a loader given by the caller is asked even without penstyle: tests)
        self.load = loader or (PS.load if PS else (lambda: None))
        self.ink = None
        self.merged = {}                # (id(shown), id(raw)) -> [raw, shown, (x, y, t, pressure) points]: a neatened stroke's view

    def style(self):
        return self.load() if (PS or self.custom) else None

    def active(self):
        return self.style() is not None

    def _ink(self, style, ppm, color):
        i = self.ink
        if i is None or i.style != style or abs(i.ppm - ppm) > 1e-6 or tuple(i.color) != tuple(color):
            self.ink = i = PS.Ink(style, ppm, tuple(color), at=PRESSURE)
        return i

    def pressured(self, raw, shown):
        """a neatened stroke (x, y points only) with the pressure of the stroke it replaces, for painting only: the
        neatened one has no pressure of its own (full width otherwise). The lists given are not touched"""
        if shown is raw or not shown or len(shown) != len(raw) or len(shown[0]) > 2:
            return shown
        k = (id(shown), id(raw))
        e = self.merged.get(k)
        if e is None or e[0] is not raw or e[1] is not shown:
            e = self.merged[k] = [raw, shown, [(p[0], p[1], None, r[PRESSURE] if len(r) > PRESSURE else None)
                                               for p, r in zip(shown, raw)]]
        return e[2]

    def paint(self, cr, strokes, ppm, color, live=None, raw=None):
        """draw strokes (lists of points; live: the one under the pen, drawn without an end taper) in the context's
        units, ppm of them per millimetre, ink colour (r, g, b). raw: the strokes as written, when `strokes` is
        their neatened view (the same positions: the pressure is borrowed from them). False: there is no pen
        choice to draw (nothing was drawn)"""
        style = self.style()
        if style is None:
            return False
        if ppm < 1.5:
            ppm = DEFAULT_PER_MM
        if raw is not None:
            used = set()
            view = []
            for i, s in enumerate(strokes):
                r = raw[i] if i < len(raw) else None
                v = self.pressured(r, s) if r is not None and s else s
                if v is not s:
                    used.add((id(s), id(r)))
                view.append(v)
            for k in list(self.merged):
                if k not in used:
                    del self.merged[k]
            strokes = view
        self._ink(style, ppm, color[:3]).paint(cr, strokes, live=live)
        return True
