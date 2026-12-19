#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's pen ink on the writing areas (GlassineOS/shell spec 023) is DISPLAY ONLY: the points the pen
reports, what the page stores, what the recognizer is sent and what is neatened are the same whatever pen
the person chose (none, pen, brush, charcoal, calligraphy). Synthetic strokes only.

  1. toolkit-free: painting every kind (the writing page's strokes, their neatened view, a stroke under the pen)
     leaves every list as it was, byte for byte and type for type, and the recognizer is sent the same request
     (neat.Neat.run, letters.one_width: what the page submits) with every choice;
  2. with GTK and a display: the real writing area is written in through its pen events and drawn under every
     choice; its stored strokes and its payload are equal under all of them.

    python3 tests/test_inkstyle.py     (glassine_ui with penstyle and pycairo are needed; the area test needs GTK + a display)"""

import copy
import math
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

try:
    import cairo
    from glassine_ui import penstyle as PS
except ImportError as e:                                       # pragma: no cover
    print("skipped: %s" % e)
    sys.exit(0)

from glassine_hwsamples import inkstyle as IS, letters as LT, neat as N  # noqa: E402

LINE, FIRST = 150.0, 93.0
AREA = (0, 0, 600, 400, LINE, 0, FIRST)
CONFS = {"none": "* mode=auto\n", "default": "@pen=default\n", "pen": "@pen=pen\n@pen_width=1\n",
         "brush": "@pen=brush\n@pen_width=1.4\n", "charcoal": "@pen=charcoal\n@pen_width=1.4\n@pen_density=60\n@pen_soft=80\n",
         "calligraphy": "@pen=calligraphy\n@pen_width=1.2\n@pen_nib=20\n@pen_angle=40\n"}


def pen_stroke(line, n=30, dx=3.0):
    """as the pen reports it: (x, y, time ms, pressure, tilt_x, tilt_y)"""
    y = FIRST + line * LINE
    return [(40.0 + dx * i, y + 6 * math.sin(i / 3.0), 1000 + 5 * i, 0.25 + 0.7 * math.sin(math.pi * i / (n - 1)), 4.0, -2.0)
            for i in range(n)]


def mouse_stroke(line):
    """a mouse: no pressure, no tilt"""
    y = FIRST + line * LINE
    return [(40.0 + 3 * i, y + (i % 5), 1000 + 5 * i, None, None, None) for i in range(20)]


class FakeRec:
    """what the page's worker would send the recognizer: every request, in order"""

    def __init__(self):
        self.calls = []

    def write(self, session, lang, units, area, strokes):
        self.calls.append(("write", session, lang, units, tuple(area), copy.deepcopy(strokes)))

    def neaten(self, session, strength, text=None):
        self.calls.append(("neaten", session, strength, text))
        n = len([c for c in self.calls if c[0] == "write"][-1][5])
        return "word", [(i, "kept", "%f,%f 1,1" % (40 + i, 50)) for i in range(n)]

    def end(self, session):
        self.calls.append(("end", session))


def surface():
    return cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 700, 500))


def with_conf(name):
    f = tempfile.NamedTemporaryFile("w", suffix=".conf", delete=False)
    f.write(CONFS[name])
    f.close()
    os.environ[PS.CONF_ENV] = f.name
    PS._cache.update(path=None, mtime=None, at=0.0, style=None)
    return f.name


class Data(unittest.TestCase):
    def test_painting_every_kind_leaves_the_pens_points_alone_and_the_recognizer_sees_the_same(self):
        raw = [pen_stroke(0), pen_stroke(0, 12, 9.0), mouse_stroke(1), [(50.0, 200.0, 2000, 0.5, 0.0, 0.0)], pen_stroke(2, 80, 1.5)]
        live = pen_stroke(3, 25)
        shown = [[(p[0] + 1.5, p[1] - 0.5) for p in s] for s in raw[:2]] + [raw[2], raw[3], [(p[0], p[1] + 2) for p in raw[4]]]
        requests = {}
        for name in CONFS:
            path = with_conf(name)
            try:
                strokes = copy.deepcopy(raw)
                lv = copy.deepcopy(live)
                nv = copy.deepcopy(shown)
                before = (copy.deepcopy(strokes), copy.deepcopy(lv), copy.deepcopy(nv))
                ink = IS.InkStyle()
                for _ in range(2):                                              # twice: the second is from the cache
                    drawn = ink.paint(surface(), strokes + [lv], 9.0, (0, 0, 0), live=lv)
                    drawn_neat = ink.paint(surface(), nv + [lv], 9.0, (0, 0, 0), live=lv, raw=strokes + [lv])
                self.assertEqual(drawn, name in ("pen", "brush", "charcoal", "calligraphy"), name)
                self.assertEqual(drawn_neat, drawn, name)
                self.assertEqual((strokes, lv, nv), before, "%s: painting changed a list" % name)
                self.assertEqual(repr((strokes, lv, nv)), repr(before), "%s: ... or a number's type" % name)
                self.assertTrue(all(type(a) is type(b) for s, t in zip(strokes, before[0]) for p, q in zip(s, t) for a, b in zip(p, q)))
                # what the page sends: the width-one-per-point payload and the neatening request
                rec = FakeRec()
                nt = N.Neat(rec)
                res = nt.run(strokes, "device:9", AREA, 0.5, LINE, FIRST)
                requests[name] = (LT.one_width(strokes), repr(rec.calls), repr(res))
            finally:
                os.unlink(path)
                os.environ.pop(PS.CONF_ENV, None)
        base = requests["none"]
        for name, got in requests.items():
            self.assertEqual(got, base, "the recognizer's input differs with the pen choice %s" % name)

    def test_the_painter_borrows_pressure_without_writing_it_back(self):
        raw = pen_stroke(0, 10)
        shown = [(p[0] + 1, p[1]) for p in raw]
        ink = IS.InkStyle(loader=lambda: PS.Style(kind="brush"))
        view = ink.pressured(raw, shown)
        self.assertEqual([(p[0], p[1], p[3]) for p in view], [(s[0], s[1], r[3]) for s, r in zip(shown, raw)])
        self.assertTrue(all(len(p) == 2 for p in shown) and shown[0] == (raw[0][0] + 1, raw[0][1]), "the neatened stroke is still x, y only")
        self.assertIs(ink.pressured(raw, shown), view, "made once, reused")
        self.assertIs(ink.pressured(raw, raw), raw, "an unchanged stroke is itself")

    def test_without_a_choice_the_page_draws_as_before(self):
        path = with_conf("none")
        try:
            self.assertFalse(IS.InkStyle().paint(surface(), [pen_stroke(0)], 9.0, (0, 0, 0)))
        finally:
            os.unlink(path)
            os.environ.pop(PS.CONF_ENV, None)

    def test_a_brush_stroke_tapers_at_both_ends_once_lifted_and_not_under_the_pen(self):
        path = with_conf("brush")
        try:
            s = pen_stroke(0, 60, 3.0)
            s = [(p[0], 100.0, p[2], 1.0, 0.0, 0.0) for p in s]
            for lifted in (True, False):
                surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 700, 200)
                cr = cairo.Context(surf)
                IS.InkStyle().paint(cr, [s], 9.0, (0, 0, 0), live=None if lifted else s)
                surf.flush()
                data = surf.get_data()
                st = surf.get_stride()
                end = sum(1 for y in range(200) if data[y * st + int(s[-1][0] - 1) * 4 + 3] >= 128)
                mid = sum(1 for y in range(200) if data[y * st + int(s[30][0]) * 4 + 3] >= 128)
                self.assertGreater(mid, 8)
                self.assertEqual(end <= 5, lifted, "end width %d (lifted %s)" % (end, lifted))
        finally:
            os.unlink(path)
            os.environ.pop(PS.CONF_ENV, None)


def gtk_area():
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gtk
        if not Gtk.init_check() or Gdk.Display.get_default() is None:
            raise unittest.SkipTest("no display")
        from glassine_hwsamples import ui as U
    except (ImportError, ValueError) as e:
        raise unittest.SkipTest("no GTK or glassine_ui: %s" % e)
    return U, Gdk


class Area(unittest.TestCase):
    def test_the_writing_area_stores_and_sends_the_same_points_under_every_pen(self):
        U, Gdk = gtk_area()
        got = {}
        for name in CONFS:
            path = with_conf(name)
            try:
                u = U.demo("play.neat")
                u.page = "write"
                u.demo = False
                canvas = U.Canvas(u, lambda: None)
                canvas.set_size_request(600, 400)
                presses = []
                for si, s in enumerate([pen_stroke(0), pen_stroke(1, 40, 2.0)]):
                    def ev(p, button=1):
                        axes = {Gdk.AxisUse.PRESSURE: p[3], Gdk.AxisUse.XTILT: p[4] / 90.0, Gdk.AxisUse.YTILT: p[5] / 90.0}
                        return SimpleNamespace(button=button, x=p[0], y=p[1], time=p[2], type=Gdk.EventType.BUTTON_PRESS,
                                               get_axis=lambda a: (a in axes, axes.get(a, 0.0)), get_source_device=lambda: None)
                    canvas.on_press(canvas, ev(s[0]))
                    for p in s[1:-1]:
                        canvas.on_motion(canvas, ev(p))
                        surf = surface()
                        canvas.on_draw(canvas, surf)                 # drawn while the pen is down
                    canvas.on_release(canvas, ev(s[-1]))
                    canvas.on_draw(canvas, surface())                # and once lifted
                    canvas.stop_timer()
                got[name] = (copy.deepcopy(canvas.strokes), copy.deepcopy(canvas.payload()))
            finally:
                os.unlink(path)
                os.environ.pop(PS.CONF_ENV, None)
        base = got["none"]
        self.assertEqual(len(base[0]), 2)
        self.assertEqual(len(base[0][0]), 30)
        for name, g in got.items():
            self.assertEqual(repr(g), repr(base), "stored strokes or payload differ under %s" % name)

    def test_the_points_merged_between_frames_come_from_the_history_in_order(self):
        """GTK 4 has no event compression switch: a motion event's history gives the merged points, with the
        fields of a live point (position in the widget, time, pressure, tilt in degrees), none twice"""
        U, Gdk = gtk_area()
        u = U.demo("play.neat")
        u.page = "write"
        u.demo = False
        canvas = U.Canvas(u, lambda: None)
        axes = lambda x, y, p: [0.0, x, y, 0.0, 0.0, p, 0.5, -0.25, 0, 0, 0, 0]       # indexed by Gdk.AxisUse
        tc = lambda t, x, y, p: SimpleNamespace(time=t, flags=0b11100110, axes=axes(x, y, p))
        live = SimpleNamespace(get_axis=lambda a: (True, {Gdk.AxisUse.PRESSURE: 0.9, Gdk.AxisUse.XTILT: 0.5,
                                                          Gdk.AxisUse.YTILT: -0.25}.get(a, 0.0)),
                               get_history=lambda: [tc(1004, 114.0, 25.0, 0.4), tc(1008, 118.0, 26.0, 0.5)],
                               get_position=lambda: (130.0, 40.0), get_device=lambda: None, get_time=lambda: 1012)
        canvas.cur = [(100.0, 20.0, 1000, 0.3, 0.0, 0.0)]
        pts = [canvas.point(h) for h in canvas.history(live, 120.0, 30.0)]        # (the widget lies 10, 10 in the surface)
        self.assertEqual([(p[0], p[1], p[2], p[3]) for p in pts], [(104.0, 15.0, 1004, 0.4), (108.0, 16.0, 1008, 0.5)])
        self.assertEqual(pts[0][4:], (45.0, -22.5))
        canvas.cur = [(100.0, 20.0, 1004, 0.3, 0.0, 0.0)]
        self.assertEqual([h.time for h in canvas.history(live, 120.0, 30.0)], [1008])      # the stored one is not again
        canvas.cur = None
        self.assertEqual(canvas.history(live, 120.0, 30.0), [])                            # a hovering pen stores nothing

    def test_my_letters_spaces_draw_in_the_pen_and_leave_the_stored_ink_alone(self):
        import random
        import time
        U, Gdk = gtk_area()
        from glassine_hwsamples import home
        path = with_conf("charcoal")
        try:
            u = U.demo("letters.write-some")
            u.letters_area(900, 760, 5.0, 1.0)
            w = u.lb["w"]
            rnd = random.Random(1)
            for c in w.page_chars():
                sp = w.book.space(c)
                sp.strokes = [[(rnd.uniform(10, 200), rnd.uniform(10, 150), i, 0.2 + 0.6 * rnd.random(), 0.0, 0.0) for i in range(60)]
                              for _ in range(4)]
            before = {c: copy.deepcopy(w.book.space(c).strokes) for c in w.page_chars()}
            ink = IS.InkStyle()
            surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 900, 760)
            plain = cairo.ImageSurface(cairo.FORMAT_ARGB32, 900, 760)
            home.letters_grid(cairo.Context(plain), u, 900, 760, 1.0)
            home.letters_grid(cairo.Context(surf), u, 900, 760, 1.0, ink, 5.0)
            surf.flush()
            plain.flush()
            self.assertNotEqual(bytes(surf.get_data()), bytes(plain.get_data()), "the pen's look is drawn")
            self.assertEqual({c: w.book.space(c).strokes for c in w.page_chars()}, before)
            t = time.monotonic()
            for _ in range(20):
                cr = cairo.Context(surf)
                cr.rectangle(300, 300, 14, 14)
                cr.clip()
                home.letters_grid(cr, u, 900, 760, 1.0, ink, 5.0)
            self.assertLess((time.monotonic() - t) / 20, 0.05, "a stroke's piece of the page stays quick")
        finally:
            os.unlink(path)
            os.environ.pop(PS.CONF_ENV, None)


if __name__ == "__main__":
    unittest.main(verbosity=1)
