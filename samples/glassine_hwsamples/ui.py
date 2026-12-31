# SPDX-License-Identifier: GPL-2.0-or-later
"""The window: one GTK 4 window that draws itself (cairo + Pango in the shell's voices, as the
settings app does): pages instead of scrolling, taps act on release, no animations. The
writing area is its own widget, so the session's ink protocol gets exactly its box (the app
announces it itself: glassine_ui.ink.Areas) and ink appears under the pen.

  glassine-handwriting-samples                 open (or raise) the app
  glassine-handwriting-samples --render OUT.png [--screen S] [--theme T] [--size WxH | --px WxH]
                                               [--factor F] [--density D] [--text PERCENT]
                                               draw one of the design's screens (SCREENS)
                                               into a PNG, from made-up data (no display, no
                                               recognizer, no store); --factor: device px per
                                               design px (none: 1, the plain render), --density:
                                               px per mm (the minimums), --text: the text size

The window is drawn in design pixels (shell spec 012): GTK 4 reports the display's fractional
scale N, so on a display of factor F (the session's $XDG_RUNTIME_DIR/glassine/output-scale,
N = F within the compositor's steps) every part is drawn scaled by F / N (1 where they agree);
the pages lay out for the window's size in design pixels. The text size (~/.config/glassine/text-size) and the
minimums are glassine_ui.size's. The ink stays in GTK pixels (the samples' units).
GDK_DPI_SCALE, the text scale the session gives whole-scale-only GTK apps, is not for this
app (its text has absolute sizes): it is taken out before GTK starts.
"""
import collections
import hashlib
import importlib
import itertools
import json
import math
import os
import queue
import random
import signal
import statistics
import sys
import threading
import time

os.environ.pop("GDK_DPI_SCALE", None)

import cairo  # noqa: E402
import gi  # noqa: E402
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, Gio, GLib, GObject, Gtk  # noqa: E402

from glassine_ui import content as CT  # noqa: E402
from glassine_ui import ink as INK  # noqa: E402
from glassine_ui import paint as PT  # noqa: E402
from glassine_ui import size as S  # noqa: E402
from glassine_ui import voices  # noqa: E402

from . import APP_ID, assist as AS, client, flow, fontview, gen as GN, genink as GI, home as HM, letters as LT, models as M, neat as N, pages, paging as PG, play as PL, prompts as P, spot as SP, warm as W, writers as WR  # noqa: E402
from .look import Hits, Look, draw_ink, guides  # noqa: E402
from .inkstyle import InkStyle  # noqa: E402
from .i18n import tr

SCALE_TOL = 0.02                    # the compositor's scale steps (1/120) and the session's rounding
W0, H0 = 702, 884                   # the window's default size: below the shell's bar at Default, design px
RUN = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
THEME_FILE = RUN + "/glassine-shell.theme"
ROTATION_FILE = "/run/glassine-rotation"
LINE = float(os.environ.get("GLASSINE_HANDWRITING_LINE", "150"))   # the writing paper's line height
NEAT_PAUSE_MS = 900                 # Neaten my writing: a pause this long neatens the page
SEE_PAUSE_MS = 1100                 # See it in my hand: a pause this long reads the writing (and asks the assistant)
ALONG_PAUSE_MS = 1100               # the write-along field: a pause this long reads it into the preview
PAUSE_MS = {"word": 1500, "character": 1200, "sentence": 2500, "pangram": 2500}
LOG = os.environ.get("GLASSINE_HWSAMPLES_LOG") == "1"      # input and flow events on stderr


def log(*a):
    if LOG:
        print("hwsamples:", *a, file=sys.stderr, flush=True)


def note(sh):
    """what became of a written sample, always on stderr (the session log): the sample's id,
    or why nothing was kept; no handwriting and no text"""
    if not sh:
        return
    p = sh.prompt
    what = ("kept %s" % sh.sample_id if sh.sample_id else
            "check failed, fit %.2f (waiting: Keep it, Redo or Skip)" % (sh.fit or 0) if sh.status == "check" else
            "donated %s" % sh.donated_id if sh.donated_id else "not kept: %s" % (sh.why or sh.status))
    if sh.donated_id and sh.sample_id:
        what += ", donated %s" % sh.donated_id
    print("glassine-handwriting-samples: %s sample: %s" % (p.set if p else "-", what), file=sys.stderr, flush=True)
def read_file(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def documents_dir():
    d = GLib.get_user_special_dir(GLib.UserDirectory.DIRECTORY_DOCUMENTS)
    return d or os.path.join(os.path.expanduser("~"), "Documents")


# where a written contribution goes, in the person's Documents
CONTRIB_DIR = "Handwriting contributions"


def free_name(folder, stem, ext):
    os.makedirs(folder, exist_ok=True)
    k = 1
    while os.path.exists(os.path.join(folder, f"{stem}-{k}{ext}")):
        k += 1
    return os.path.join(folder, f"{stem}-{k}{ext}")


def writer_counts(cli):
    """{id: (samples, contribution not saved, contributing)} of the guest stores, for the list"""
    return {wid: (n, d, flow.State(flow.state_path(wid)).donating) for wid, (n, d) in cli.writers().items()}


def save_contribution(cli, state, lic):
    """one file per contribution, in the same folder and named the same for every writer
    (spec 002 FR-021); the next contribution starts empty, with the same licence and number"""
    path = free_name(os.path.join(documents_dir(), CONTRIB_DIR), "handwriting-contribution", ".jsonl")
    cli.donation_write(path)
    cli.donation_erase()
    cli.donation_start(lic)
    state.files += 1
    state.save()
    return path


# ---------------------------------------------------------------- the work behind the pages


class Worker:
    """one thread for the recognizer's calls; results come back on GTK's main loop. Low
    calls (reading the coverage, in small steps) go only when nothing else waits"""

    def __init__(self):
        self.q = queue.PriorityQueue()
        self.seq = itertools.count()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            _, _, fn, done = self.q.get()
            try:
                r, err = fn(), None
            except Exception as e:      # shown on the page, the app keeps running
                r, err = None, e
            if done:                    # bound now: the next call rebinds these before the main loop runs
                GLib.idle_add(lambda done=done, r=r, err=err: (done(r, err), False)[1])

    def do(self, fn, done=None, low=False):
        self.q.put((int(low), next(self.seq), fn, done))

    def drain(self, timeout):
        """waits until the calls queued now (not the low ones) are done: at exit, a sample
        written last is still read and kept"""
        ev = threading.Event()
        self.q.put((0, next(self.seq), ev.set, None))
        return ev.wait(timeout)


def classic_mode():
    """the classic prompted writing mode (spec 011 FR-030), or None when it is not part of this install:
    nothing else of the app depends on it"""
    if os.environ.get("GLASSINE_HWSAMPLES_NO_CLASSIC") == "1":
        return None
    try:
        return importlib.import_module(__package__ + ".classic")
    except ImportError:
        return None


def new_sheet(c):
    """a character's sheet: "seg" (versions, samples, write, pick), "occ" (letters samples, None
    until read), "page", "undo" (the sample just left out), "changed" (relearn it on close),
    "pick", "picks"; one sample opened (FR-033): "open" ((id, place) or None), "vlist" (the
    version whose samples are listed, or None), "vpage", "asking" (Delete's question), "redo"
    (Write it again: None, or {"busy", "shown": the failed check, "old": the sample's line}),
    "redone" (the sample shown took an old one's place)"""
    return {"char": c, "seg": None, "occ": None, "page": 0, "undo": None, "changed": False, "pick": None, "picks": 0,
            "open": None, "vlist": None, "vpage": 0, "asking": False, "redo": None, "redone": False}


class UI:
    """the pages' state and actions; redraw() repaints. The pages (pages.py) read this
    state and call these actions; none of them talks to the recognizer itself."""

    INKS = 64                           # samples' strokes kept for the grids

    # the session shown (spec 002 FR-015): its recognizer, command line, place and prompts
    rec = property(lambda self: self.session.rec, lambda self, v: setattr(self.session, "rec", v))
    cli = property(lambda self: self.session.cli, lambda self, v: setattr(self.session, "cli", v))
    state = property(lambda self: self.session.state, lambda self, v: setattr(self.session, "state", v))
    writer = property(lambda self: self.session.writer, lambda self, v: setattr(self.session, "writer", v))
    guest = property(lambda self: self.session.guest)

    def __init__(self, redraw, demo=False, kw=None):
        self.redraw = redraw
        self.redraw_parts = None        # the window's: the writing page's parts without the writing area
        self.kw = kw or {}              # the recognizer's binary and environment for new sessions
        # the home's memory first: whether the recognizer may adapt by itself is read when its process starts
        self.warm = W.WarmState(None if demo else W.state_path())
        client.Recognizer.NO_ADAPT = not self.warm.auto_adapt
        # the app opens in the owner's session, also after it was closed in a guest's (FR-015)
        self.session = self.owner = WR.Session(writer=False, **self.kw)
        self.writers = WR.Writers(os.devnull if demo else None)
        self.page = "home"              # the app opens on home (spec 011 FR-001); no tab bar (FR-005)
        self.tab = "home"
        self.theme = Look(read_file(THEME_FILE) or "white")
        self.msg = ""
        self.busy = 0                   # calls queued or running in the worker
        self.on_switch = None           # the window's: the writing area emptied for the next session
        self.wcounts = {}               # {writer id: (samples, contribution not saved)} for the list
        self.naming = None              # {"kind": add|rename, "id", "text"}: a writer's name being typed
        self.name_text = None           # the window's private name field, read when the name is used
        self.name_rect = None           # where the dialog's field is (pages.name_dialog)
        self.removing = None            # the Remove question: {"id", "name", "samples", "unsaved", "donor", "saved"}
        self.done = None                # after Finish: {"id", "name", "saved", "samples"}
        self.adult = False              # the guest's 18-or-older box: ticked on screen only, kept nowhere
        self.gflow = None               # a guest's age and licence steps: "intro" or "tab" (from Contribute)
        self.loaded = demo              # counts, plan, donation, learning, adaptations are in
        self.cov_loaded = demo          # the coverage is read
        self.refreshing = False         # a refresh is queued or running
        self.again = False              # and another one is wanted after it
        self.counts = (0, 0)
        self.fresh = 0
        self.samples = []               # [(id, time, text)]
        self.sp = 0                     # samples page
        self.detail = None              # (id, sample dict)
        self.asking_delete = False
        self.inks = collections.OrderedDict()   # {id: sample dict}: what the grids show
        self.ink_wanted = set()         # being fetched
        self.donated = set()            # ids in the donation
        self.marked = {}                # {id: (written, pair)}
        self.prefs = []                 # [(chosen, other, cchar, ochar)]
        self.plan = None
        self.adapts = {}
        self.models = None              # Learn › Models: the installed models' state (spec 006)
        self.adapting = None            # True while a run goes
        self.adapt_plan = None          # (learns from, kept aside) of the run
        self.adapt_round = None         # (round, rounds)
        self.waiting_charge = False
        self.result = None
        self.donation = (None, 0, None)
        self.learning = True
        self.picking_licence = False
        self.licence_pick = None        # the licence card picked, not yet confirmed
        self.saved = None               # the donation file just written
        self.earlier = []               # [(id, time, text)] kept before donating was on, to offer
        self.earlier_out = set()        # ids the person leaves out
        self.reviewing = False          # the list of the earlier samples is open
        self.ep = 0                     # its page
        self.confirm = None             # (title, text, yes-label, fn) for a destructive action
        self.flow = {}                  # {part: (what it shows, page, pages)}: a split part's page shown (pages.paged)
        self.sets_open = False
        self.lang_open = False          # the language page (FR-027)
        self.lang_list = P.languages()  # the languages the app has prompts for
        self.readers = {}               # {language: a recognizer reads it}, from a refresh
        self.sample_lang = {}           # {sample id: its language}
        self.lang_counts = {}           # {language: samples}
        self.total_all = 0              # samples of every language (the introduction's need)
        self.best = None                # on the Autograph tab: "font" (its page) or "pick"; else None
        self.font = None                # the font page: {"status": cli.letters(), "model": fontview.parse()}
        self.font_busy = None           # "making" while the letter model and the font are built
        self.export_name = None         # the name Autograph was last exported under (FR-012)
        self.font_style = "regular"     # the style the preview is drawn in (spec 003 FR-034)
        self.font_nib = None            # a nib angle chosen before Install or Update (None: the font's)
        self.letters_job = None         # (done, total) while the letter model is built
        self.letters_loading = 0        # letters status reads running (off the worker)
        self.letters_then = []          # what waits for the build running now
        self.pick = None                # {"a": (id, strokes, k), "b": ..., "chosen": i}
        self.spot = None                # Which one did you write? (spec 009): {"phase": load|none|round|result, ...}
        self.gen = None                 # Generated lines (spec 010): {"phase": load|page|list|error, "st", "lines", "charging", ...}
        self.gen_running = False        # a run by hand that this app started is going
        self.kit_proc = None            # ... and its process (client.Run)
        # the character sheet over the font page (spec 003 FR-031, FR-033): new_sheet()
        self.sheet = None
        self.relearn = None             # (char, done, total) while one character is learned again
        self.relearn_then = []          # what waits for it
        self.exporting = None           # {"text"}: the name to export Autograph under, being typed
        self.entry_text = None          # the window's text field, read when the name is used
        self.export_rect = None         # where the dialog's field is (pages.export_dialog)
        self.pick_loading = False
        self.alpha = False              # the alphabet's screen is open (beneath the font page, spec 003 FR-048)
        self.alpha_group = None         # the group of characters it shows (fontview.GROUPS id; None: the first)
        self.alpha_page = 0             # More letters' page
        self.along = None               # the write-along field: a neat.Neat reading it while the font page is open
        self.along_text = ""            # what it holds, read (spec 003 FR-047)
        self.along_gen = 0              # counts its clears: a reading of ink cleared since is dropped
        self.along_busy = False
        self.along_again = None         # the payload to read once the running call is done
        self.neat = None                # Neaten my writing: a neat.Neat while the page is open
        self.neat_strength = N.DEFAULT
        self.neat_orig = False          # the original shown instead
        self.mirror_k = 1.0             # the mirror's height over the writing area's (layout): the redrawn lines are scaled to it
        self.see_hidden = 0             # the first n strokes of the area are shown as the text drawn in their hand
        self.see_absorbed = 0           # ... and the first n are in the text already (a choice taken): not read again
        self.see_lines = []             # [(line, x of its first ink, drift of its baseline, text)] of the redrawn lines
        self.neat_shown = {}            # {stroke index: [(x, y)]}: the neatened strokes
        self.neat_text = ""             # what was read, line after line
        self.neat_gen = 0               # counts the clears: a result for ink cleared since is dropped
        self.neat_busy = False
        self.neat_again = None          # the payload to neaten once the running call is done
        self.pen_ink = None             # a neat.PenInk while the page goes through the pen interface
        self.lb = None                  # My letters while its page is open (letters_open)
        self.prompts_root = None        # where the alphabets are read from (the installed prompts), a test's or the render's own
        # the warm app (spec 011)
        self.home = None                # {"greeting", "invite", "note"}: what home shows this visit
        self.play = None                # the sheet's play: {"kind": neat|something, "prompt": (kind, text)}
        self.neat_unsure = []           # [{"line", "text", "words", "alts"}] the words the recognizer is unsure of
        self.neat_choices = {}          # {line: the reading tapped (None: left as read)}
        self.sheet_note = ""            # one calm line under a sheet (what was kept)
        self.see_text = ""              # See it in my hand: the text shown in the person's hand = see_base + see_ink
        self.see_base = ""              # the part of it that is settled: typed, or taken from the strip
        self.see_ink = ""               # the part the pen's writing in the area reads as
        self.see_round = None           # {"text", "choices": [assist.Choice]}: the strip's choices, for see_text
        self.see_cut = ""               # the text settled before the area was last cleared: not in the result area
        self.see_nt = None              # the neat.Neat reading the writing area while the page is open
        self.see_gen = 0                # counts the clears of the area: a reading of ink cleared since is dropped
        self.see_seq = 0                # counts the strokes begun: a round made before the last one is stale (spec 008 FR-008)
        self.see_busy = False
        self.see_again = None           # the payload to read once the running call is done
        self.see_sig = None             # what the last reading was of (see_read): the same ink is not read twice
        self.neat_report = []           # play.line_report() of the page as last read: what settle would keep from
        self.hand_hint = False          # the redraw switch was tapped before the alphabet was full: the strip says what opens it
        self.gen_info = None            # the Generator switch's needs: None not asked yet, else {"ok", "why"}
        self.gen_proc = None            # genink.Process, started with the first text it writes
        self.gen_ink = None             # genink.Ink: the text being written by the generator (display only, never a sample)
        self.gen_timer = None
        self.gen_shown = 0
        self.gen_bad = set()            # characters the generator has no letter for
        self.redraw_mirror = None       # the window's: repaints the result area alone
        self.see_typing = False         # the on-screen keyboard's field is open (only its own control opens it)
        self.assistant = None           # assist.Assistant, started when the strip first asks
        self.assist_work = Worker() if not demo else None
        self.see_rect = None            # where the window's text field sits (home.see_page)
        self.text_of = None             # the window's text field, read for See it in my hand
        self.back_to = "home"           # where a play leads back to
        self.last_input = time.monotonic()
        self.payload = None             # the window's: the writing area's ink (kept sheets)
        self.pick_n = 0
        self.shown_prompts = []         # the texts Write something offered lately
        self.wstep = "w-welcome"        # the introduction's step
        self.tried = False              # its one prompt was written
        self.demo = demo
        self.work = Worker() if not demo else None
        if not demo:
            self.writer = flow.Writer(self.rec, self.cli, self.state)
            self.refresh()

    def view_reset(self):
        """a session's pages as they start: nothing of the session before stays on screen"""
        self.counts, self.fresh, self.samples, self.sp, self.detail = (0, 0), 0, [], 0, None
        self.asking_delete = False
        self.inks.clear()
        self.ink_wanted = set()
        # the learning run's state and result stay: they are the owner's, shown on Learn alone
        self.donated, self.marked, self.prefs, self.plan, self.adapts = set(), {}, [], None, {}
        self.donation, self.learning = (None, 0, None), True
        self.picking_licence, self.licence_pick, self.saved = False, None, None
        self.earlier, self.earlier_out, self.reviewing, self.ep = [], set(), False, 0
        self.confirm, self.sets_open, self.best, self.pick, self.pick_loading = None, False, None, None, False
        self.spot = self.gen = None
        self.lang_open = False
        self.sample_lang, self.lang_counts, self.total_all = {}, {}, 0
        self.msg, self.loaded, self.cov_loaded = "", False, False
        self.waiting_charge = False     # a learning run waiting for the charger is called off
        self.wstep, self.tried, self.adult, self.gflow = "w-welcome", False, False, None
        self.naming = self.removing = None
        self.flow = {}
        self.page = self.tab = "home"
        self.home, self.play, self.neat_unsure, self.neat_choices, self.sheet_note = None, None, [], {}, ""
        self.back_to = "home"

    # ---------------------------------------------------------- background

    def run(self, fn, done=None):
        """fn in the worker; done(r) on the main loop, only while the session that asked is
        still the one shown (fn binds the session's objects itself, when it is queued)"""
        if self.demo:
            return
        self.busy += 1
        s = self.session

        def fin(r, err):
            self.busy -= 1
            if err:
                print("glassine-handwriting-samples: error: %s" % err, file=sys.stderr, flush=True)
                if s is self.session:
                    self.msg = tr("Something went wrong: %s") % err
            elif done and s is self.session:
                done(r)
            self.redraw()
        self.work.do(fn, fin)

    def shown_state(self):
        """what the pages show from a refresh: a refresh that changes none of it repaints
        nothing (each repaint is a refresh of the e-ink panel)"""
        return (self.counts, self.plan, self.donation, self.learning, self.adapts, self.samples, self.earlier,
                self.fresh, self.loaded, self.cov_loaded, self.reviewing, self.donated, self.marked, self.prefs,
                self.page, self.wstep, len(self.writer.counted) if self.writer else 0, self.wcounts,
                self.readers, self.sample_lang, self.lang_counts, self.state.lang)

    def refresh(self):
        """counts, samples, coverage, the donation, the adaptation: in the background, after
        anything the person's writing waits for (low), one at a time, and repainted only when
        something shown changed"""
        if self.demo:
            return
        if self.refreshing:
            self.again = True
            return
        self.refreshing = True
        self.again = False
        ss = self.session

        def get():
            t = time.monotonic()
            rec, cli, st = ss.rec, ss.cli, ss.state
            rows = rec.list()
            ss.writer.set_coverage(rows)
            don = cli.donation()
            earlier = cli.donation_earlier() if st.donating and don[0] else []
            donated = cli.donation_ids() if don[0] else set()
            short = [(x[0], x[1], x[4]) for x in rows]
            # the writer's language alone is counted; the other languages' samples stay listed
            # (FR-027). Learning is the base model's: a language it reads as a layer learns with it
            # (the plan and the adaptation are the same for both). Whether a recognizer reads a
            # language is the device's (the owner's command line also says it for a guest: guests
            # use the shipped models)
            mine = [(x[0], x[1], x[4]) for x in rows if P.same_lang(x[3], st.lang)]
            langs = {x[0]: P.base_lang(x[3]) for x in rows}
            by_lang = collections.Counter(langs.values())
            readable = self.owner.cli.readable()
            readers = {l: self.owner.cli.has_reader(l, readable) for l in self.lang_list}
            unread = not readers.get(st.lang, True)
            # a guest store has no adaptation and no learning switch (spec 002 FR-018); the
            # owner's session lists the other writers' stores with their counts (FR-014)
            g = ss.guest
            r = (ss.writer.counts(rows=mine), None if g or unread else cli.plan(st.lang), don,
                 True if g else cli.learning(), {} if g or unread else cli.adaptations(st.lang), short, earlier,
                 donated, rec.marked(), rec.preferences(), {} if g else writer_counts(cli),
                 (readers, langs, dict(by_lang), len(rows)))
            log("refresh %.0f ms, %d samples" % ((time.monotonic() - t) * 1000, len(rows)))
            return r

        def got(r, err):
            self.refreshing = False
            if ss is not self.session:          # a session left meanwhile: its readings aren't shown
                if self.again:
                    self.refresh()
                return
            before = self.shown_state()
            if err:
                print("glassine-handwriting-samples: error: %s" % err, file=sys.stderr, flush=True)
                self.msg = tr("Something went wrong: %s") % err
            else:
                (self.counts, self.plan, self.donation, self.learning, self.adapts, self.samples, self.earlier,
                 self.donated, self.marked, self.prefs, self.wcounts, langinfo) = r
                self.readers, self.sample_lang, self.lang_counts, self.total_all = langinfo
                self.earlier_out &= {e[0] for e in self.earlier}
                if not self.earlier:
                    self.reviewing = False
                self.fresh = self.plan["new"] if self.plan else 0
                first = not self.loaded
                self.loaded = self.cov_loaded = True
                if first:
                    self.first_start()
                else:
                    self.measure()          # a kept adaptation, letters that joined the font (spec 011 FR-021)
                self.letters_samples_read()
            if err or self.shown_state() != before:
                self.redraw()
            if self.again:
                self.refresh()
        self.work.do(get, got, low=True)

    def first_start(self):
        """the app opens on home (spec 011 FR-001). The guided introductions of spec 002 are part of
        the classic writing mode (FR-030): they come from the workshop, never first (a guest's, which says whose
        writing this is, stays first)"""
        self.home_open(first=True)
        if not self.guest:
            self.load_font()
        elif not self.state.introduced:
            # a guest's introduction, the first time their session opens (spec 002 FR-019): who is
            # writing and where it goes, shown once, also when they finish before its end
            self.state.introduced = True
            self.state.save()
            self.page, self.wstep, self.gflow = "wizard", "g-hello", "intro"

    # ---------------------------------------------------------- the warm app (spec 011)

    def touched(self):
        """the person used the screen or the pen: the device is not idle (FR-028)"""
        self.last_input = time.monotonic()

    def go_home(self):
        self.back_to = "home"
        self.go("home")

    def home_open(self, first=False, rng=None):
        """a visit begins (FR-001, FR-002, FR-003): the greeting, the one invitation and the note home
        shows. A guest has the greeting and Write something alone, and nothing of the owner's"""
        now = time.time()
        wm = self.warm
        if self.guest:
            _, text = W.greeting(None, now, guest=True, rng=rng)
            self.home = {"greeting": text, "invite": None, "note": None}
            return
        self.measure()
        gid, text = W.greeting(wm.last_open, now, wm.last_greeting, rng=rng)
        inv = self.choose_invite(now, rng=rng)
        wm.last_open, wm.last_greeting = now, gid
        self.home = {"greeting": text, "invite": inv, "note": wm.take_note()}
        wm.save()

    def choose_invite(self, now, last=None, rng=None):
        wm = self.warm
        inv = W.invitation(wm, now, weak=self.weak(), font_ready=self.font_ready(), first=self.total_all == 0,
                           last_id=last or wm.last_invite, rng=rng)
        if inv:
            wm.last_invite = inv["id"]
            if inv["door"] == "need":
                wm.raise_need(inv["chars"], now)
        return inv

    def home_again(self):
        """home shown again in the same visit: the same greeting; a note waiting comes (one at a time), an
        invitation that was taken or turned down gives way to another"""
        if self.demo or self.guest or not self.home:
            return
        h = self.home
        h["note"] = self.warm.take_note()
        if not h.get("invite"):
            h["invite"] = self.choose_invite(time.time(), last=self.warm.last_invite)
        self.warm.save()

    def weak(self):
        """the characters the recognizer reads clearly worse (FR-023): from the coverage, never the text"""
        wr = self.writer
        if self.guest or not wr or self.unread():
            return []
        return W.weak_chars({c: (v[0], v[1]) for c, v in wr.cov.chars.items()})

    def own_chars(self):
        f = self.font or {}
        return HM.own_letters(self)

    def font_ready(self):
        """there is writing to make letters from (the font itself loads after home is chosen)"""
        return self.total_all > 0

    def door_ready(self):
        """what each door can show now: a door whose backend is not there says what it will hold (edge cases)"""
        return {"letters": self.guest or bool(self.own_chars()), "write": True}

    def font_sigs(self):
        """{char: signature} of what the font draws in the person's own hand: the signature changes
        when the versions the font uses for it change (FR-021 b)"""
        f = self.font
        if not f:
            return None                 # not read yet: no look
        m = f.get("model")
        if not m:
            return {}                   # read, and no letters of theirs yet: what comes next is news
        out = {}
        for c, d in m["chars"].items():
            if fontview._in_font(m, c):
                blob = json.dumps([d.get("variants"), d.get("slots")], sort_keys=True, default=str)
                out[c] = hashlib.sha1(blob.encode()).hexdigest()[:12]
        return out

    def measure(self):
        """the events the device measured since the last look (FR-021): a kept adaptation, letters that
        entered the font or changed. The first look only seeds what is there"""
        if self.demo or self.guest or not self.loaded:
            return
        wm = self.warm
        if not self.unread():
            n = W.adapt_event(wm, self.adapts)
            if n:
                wm.add_note(n)
        n = W.font_event(wm, self.font_sigs())
        if n:
            wm.add_note(n)
        wm.save()

    def open_workshop(self):
        if self.guest:
            return
        self.go("workshop")

    def open_learn(self):
        self.go("learn")

    def open_classic(self):
        """the classic prompted writing mode (FR-030): one separable part"""
        mod = classic_mode()
        if mod and not self.guest:
            mod.open(self)

    def classic_available(self):
        return classic_mode() is not None and not self.guest

    def open_door(self, door):
        """a door opens its play in one touch (FR-004)"""
        self.back_to = "home"
        {"write": self.open_something if self.guest else self.open_neat, "neat": self.open_neat,
         "prompt": self.open_something, "hand": self.open_hand, "see": self.open_hand,
         "letters": lambda: self.go("letters")}[door]()

    def accept_invitation(self):
        """the invitation: straight into the play (FR-003)"""
        h = self.home or {}
        inv, h["invite"] = h.get("invite"), None
        if not inv:
            return
        if inv["door"] == "need":
            self.warm.answer_need(inv["chars"])
            self.warm.save()
            self.back_to = "letters"
            return self.start_letters_best(list(inv["chars"]))
        self.back_to = "home"
        if inv["door"] == "nicer":
            self.go("letters")
            return self.start_pick()
        self.open_door(inv["door"])

    def decline_invitation(self):
        """Not now: a need is not raised again for days (FR-023)"""
        h = self.home or {}
        inv, h["invite"] = h.get("invite"), None
        if inv and inv["door"] == "need":
            self.warm.decline_need(inv["chars"], time.time())
        self.warm.save()
        self.redraw()

    def toggle_auto_adapt(self):
        """the workshop's switch for adapting by itself (FR-028): the recognizer's own idle adaptation
        goes with it, so off is off"""
        on = not self.warm.auto_adapt
        self.warm.auto_adapt = on
        self.warm.save()
        client.Recognizer.NO_ADAPT = not on
        for sess in {id(x): x for x in (self.owner, self.session)}.values():
            sess.rec.no_adapt = not on
            if self.work:
                self.work.do(sess.rec.close)    # started again, with or without --no-adapt, at the next request
        self.redraw()

    def toggle_needs(self):
        self.warm.needs_on = not self.warm.needs_on
        self.warm.save()
        if not self.warm.needs_on and self.home and (self.home.get("invite") or {}).get("door") == "need":
            self.home["invite"] = self.choose_invite(time.time())
        self.redraw()

    def tick(self):
        """every half minute: adapting by itself when the device is charging and idle and enough new real
        samples are in (FR-028); silent until the result is measured"""
        if self.demo or self.guest or self.adapting or self.busy or not self.loaded or self.unread():
            return True
        idle = time.monotonic() - self.last_input
        now = time.time()
        if not W.auto_adapt_due(self.warm, self.plan, True, idle, now, self.learning):
            return True

        def got(charging):
            if charging and not self.adapting and W.auto_adapt_due(self.warm, self.plan, True,
                                                                  time.monotonic() - self.last_input, time.time(),
                                                                  self.learning):
                self.warm.last_auto = time.time()
                self.warm.save()
                self.start_adapt()
        self.run(self.cli.charging, got)
        return True

    # ---- My letters, the plays

    def pick_ready(self):
        return len(self.samples) >= 2 and not self.guest

    def start_letters_best(self, chars=None):
        """Write your best from My letters (FR-014): the characters the font lacks and those read worst, one at a
        time"""
        if self.guest:
            return
        if self.page in ("letters", "home"):
            self.back_to = "letters"
        if chars is None:
            f = self.font or {}
            miss = fontview.missing(f.get("model"), fontview.main_chars(f.get("model"), f.get("status"), f.get("preview")),
                                    status=f.get("status"))
            chars = (self.weak() + [c for c in miss if c not in self.weak()])[:12] or None
        self.start_best(chars)

    def write_missing_of_text(self):
        """See it in my hand: write the letters of the text that are still on loan"""
        f = self.font or {}
        text = self.see_text or fontview.PREVIEW
        loan = [c for c in dict.fromkeys(text) if c.isalnum() and not fontview._in_font(f.get("model"), c)]
        self.back_to = "see"
        self.start_best(loan[:12] or None)

    # ---- My letters: the writing pages and the overview (spec 011 FR-009, FR-031, FR-034, FR-035)

    def letters_groups(self):
        """the alphabet of the languages this writer writes prompts in: its groups, in the order of the writing pages"""
        langs = LT.languages_in_use(self.state, self.lang_list)
        return LT.alphabet_groups(langs, self.prompts_root)

    def letters_open(self):
        """My letters opens (go): its state is made again from the stored samples; the view (the writing pages while
        nothing is written, else the overview) is chosen once the samples are read"""
        self.letters_leave()
        groups = self.letters_groups()
        w = LT.Writing(LT.flatten(groups))
        self.lb = {"w": w, "writer": self.writer, "groups": groups, "view": None, "glyphs": {}, "fetching": set(), "note": "", "opened": False,
                   "was_full": None, "counts_for": None, "counts": {}}
        return self.lb

    def letters_counts(self):
        """{character: lone samples} of the alphabet, from the samples listed (those written on a writing page and any
        written on their own elsewhere)"""
        lb = self.lb
        if not lb:
            return {}
        key = (id(self.samples), len(self.samples))
        if lb["counts_for"] != key:
            lb["counts_for"] = key
            lb["counts"] = LT.lone_counts(self.samples, set(lb["w"].chars))
        return lb["counts"]

    def letters_full(self):
        """whether the alphabet is full (FR-031)"""
        lb = self.lb
        return bool(lb) and LT.is_full(lb["w"].chars, self.letters_counts())

    def letters_view(self):
        """"write", "all", or None while the samples are being read"""
        lb = self.lb
        if not lb:
            return None
        if lb["view"] is None and (self.demo or lb.get("fresh")):
            lb["view"] = "write" if LT.nothing_written(lb["w"].chars, self.letters_counts()) else "all"
            self.letters_enter_view()
        return lb["view"]

    def letters_samples_read(self):
        """a refresh finished while My letters is open: the view can be chosen"""
        lb = self.lb
        if lb and self.page == "letters":
            lb["fresh"] = True
            before = lb["view"]
            self.letters_view()
            full = self.letters_full()
            if lb["was_full"] is False and full and lb["view"] == "all":
                lb["opened"] = True
            if lb["was_full"] is False and full and before == "write":
                lb["opened"] = True             # said on the overview, which the person opens (nothing turns by itself)
            lb["was_full"] = full
            if lb["view"] != before:
                self.redraw()

    def letters_enter_view(self):
        lb = self.lb
        if lb["view"] == "write":
            if not self.learning and not self.guest and not self.demo:
                lb["note"] = self.letters_told()
            self.letters_load()
        else:
            self.letters_glyph_sync()

    def letters_told(self):
        """with learning off, said once: letters can't be kept"""
        wm = self.warm
        if "letters-nolearn" in wm.told:
            return ""
        wm.told.append("letters-nolearn")
        wm.save()
        return tr(W.LETTERS_NOLEARN)

    def letters_area(self, w, h, per_mm, z=1.0, mm=0.0):
        """the writing area's size: the spaces are laid out for it; a different layout is drawn again"""
        lb = self.lb
        if not lb:
            return False
        ch = lb["w"].set_area(w, h, per_mm, z, mm)
        if ch:
            self.letters_load()
        return ch

    def letters_load(self):
        """the stored samples of the spaces on this page are opened into them as written (FR-034): fetched in the
        worker, set in when they come"""
        lb = self.lb
        w = lb["w"]
        if self.demo or not w.grid:
            return
        todo = []
        for c in w.page_chars():
            sp = w.book.space(c)
            if sp.loaded or sp.busy:
                continue
            sp.loaded = True
            ids = LT.newest(c, self.samples)
            if ids:
                todo.append((c, ids))
        if not todo:
            return
        rec = self.rec

        def get():
            out = {}
            for c, ids in todo:
                got = []
                for i in ids:
                    try:
                        got.append(dict(rec.sample(i), id=i))
                    except client.Error:
                        pass
                out[c] = (ids, got)
            return out

        def got(r):
            if self.lb is not lb:
                return
            for c, (ids, smp) in r.items():
                sp = w.book.space(c)
                if sp.strokes or sp.cleared or sp.busy:
                    continue                    # written in, or cleared, while it was being read
                sp.ids, sp.raw = [s["id"] for s in smp], smp
                if w.grid:
                    LT.restore_space(sp, w.grid.cw, w.grid.ch, w.per_mm)
            self.redraw()
        self.run(get, got)

    def letters_turn(self, d):
        """Previous page, Next page: the spaces written are kept first; nothing turns by itself"""
        lb = self.lb
        if not lb:
            return
        self.letters_store()
        lb["w"].turn(d)
        lb["note"] = ""
        self.letters_load()
        self.redraw()

    def letters_to_all(self):
        """All letters (and the last page's Next): to the overview"""
        lb = self.lb
        if not lb:
            return
        self.letters_store()
        lb["w"].mark = None
        lb["view"] = "all"
        lb["note"] = ""
        self.letters_glyph_sync()
        self.redraw()

    def letters_open_char(self, c):
        """a character of the overview: its writing page, an unwritten one ready to write, a written one marked (FR-035)"""
        lb = self.lb
        if not lb:
            return
        w = lb["w"]
        w.show(c, mark=LT.written(self.letters_counts(), c))
        lb["view"] = "write"
        lb["note"] = ""
        w.book.space(c).cleared = False
        self.letters_load()
        self.redraw()

    def letters_go_on(self):
        """Go on writing: the next page that has a place still to fill"""
        lb = self.lb
        if not lb:
            return
        i = LT.first_empty(lb["w"].chars, self.letters_counts())
        w = lb["w"]
        w.mark = None
        if i is not None:
            w.show(w.chars[i])
        lb["view"] = "write"
        lb["note"] = ""
        self.letters_load()
        self.redraw()

    def letters_clear(self, c):
        lb = self.lb
        if lb:
            lb["w"].clear(c)
            lb["note"] = ""
            self.redraw()

    def letters_leave(self):
        """My letters is left (a page, the app, a session): what is written in its spaces is kept now"""
        if self.lb:
            self.letters_store()

    def letters_store(self, chars=None):
        """the spaces written and not yet stored are divided into their versions and stored, in the worker, as ordinary
        prompted samples of the one character, careful, as written (spec 002 FR-007, FR-034). A version made of exactly
        the strokes of a stored sample keeps that sample and isn't stored again; what a space's samples were before
        goes only once the new ones are kept (FR-035). A space whose versions can't be told apart says so and keeps
        what it had. Ink written while a store runs is handed to the worker behind it (one thread, in order), so
        nothing written is lost when the page, the app or the session is left. The samples go to the writer the page
        was opened in."""
        lb = self.lb
        if not lb or self.demo:
            return
        w = lb["w"]
        wr = lb["writer"]
        todo = []
        for c in chars or w.book.dirty():
            sp = w.book.space(c)
            key = LT.ink_key(sp.strokes)
            if not sp.strokes or key in (sp.key, sp.queued):
                continue
            versions, why = LT.split_versions(sp.strokes, w.mm, c)
            if not versions:
                sp.reason = why
                continue
            if not self.learning:
                lb["note"] = lb["note"] or self.letters_told()
                continue
            ch = w.grid.ch if w.grid else 0
            cw = w.grid.cw if w.grid else 0
            rot = read_file(ROTATION_FILE)
            rot = int(rot) if rot in ("0", "90", "180", "270") else 0
            area = LT.space_area(cw, ch, LINE * w.z, rot)
            units = "device:%s" % client.fmt(round(w.per_mm, 4))
            lang = LT.lang_of(c, self.state.lang, [x for x in self.lang_list], self.prompts_root)
            note = LT.reason_few(len(versions)) if len(versions) < LT.MIN_VERSIONS else ""
            sp.busy += 1
            sp.queued = key
            todo.append((c, [[tuple(p) for p in s] for s in versions], units, area, key, note, lang))
        if not todo:
            self.redraw()
            return

        def job():
            out = {}
            for c, versions, units, area, key, note, lang in todo:
                sp = w.book.space(c)
                kept, new, gone = LT.plan_store(sp.placed, versions)
                res = wr.store_lone(c, lang, [LT.one_width(v) for v in new], units, area, gone)
                if not res["why"]:
                    ids = iter(res["ids"])
                    sp.placed = {**{i: v for i, v in kept}, **{next(ids): v for v in new}}
                    res["all"] = [i for i, _ in kept] + res["ids"]
                out[c] = res
            return out

        def fin(r):
            for c, versions, units, area, key, note, lang in todo:
                sp = w.book.space(c)
                sp.busy -= 1
                res = (r or {}).get(c)
                if res and not res["why"]:
                    sp.ids, sp.key, sp.raw, sp.reason = res["all"], key, None, note
                    lb["glyphs"].pop(c, None)
                else:
                    if sp.queued == key:
                        sp.queued = None        # the ink is tried again at the next pause or leave
                    if res and res["why"] == "learning":
                        lb["note"] = lb["note"] or self.letters_told()
                    else:
                        sp.reason = tr("This one couldn’t be saved. Try again.")
            if self.lb is lb:
                self.refresh()
                self.redraw()

        self.busy += 1

        def done(r, err):
            self.busy -= 1
            if err:
                print("glassine-handwriting-samples: error: %s" % err, file=sys.stderr, flush=True)
            fin(None if err else r)
        self.work.do(job, done)

    def letters_glyph_sync(self):
        """the overview's ink: the version the font prefers (else the newest) of each written character, fetched when
        it isn't here yet or the preferred one changed"""
        lb = self.lb
        if not lb or self.demo:
            return
        counts = self.letters_counts()
        model = (self.font or {}).get("model")
        need = {}
        for c in lb["w"].chars:
            if LT.written(counts, c):
                pid = LT.preferred_id(c, model, self.samples)
                if pid and (lb["glyphs"].get(c) or (None,))[0] != pid and c not in lb["fetching"]:
                    need[c] = pid
        if not need:
            return
        lb["fetching"].update(need)
        rec = self.rec

        def get():
            out = {}
            for c, pid in need.items():
                try:
                    out[c] = (pid, LT.glyph(rec.sample(pid)))
                except client.Error:
                    out[c] = (pid, None)
            return out

        def got(r):
            lb["fetching"] -= set(need)
            if self.lb is lb:
                lb["glyphs"].update(r)
        self.run(get, got)

    # ---- See it in my hand: the pen's writing area, its readings and the suggestion strip (spec 011 FR-008, FR-008a)

    def see_changed(self, text):
        """typed or edited with the keyboard: the text is the person's now, nothing of the pen's round is left"""
        self.see_text = self.see_base = text
        self.see_ink, self.see_round = "", None
        self.see_cut = ""
        self.gen_go()
        self.redraw()

    def see_open_keyboard(self):
        """the keyboard control: the field comes up on the text (the only way the keyboard opens here); what
        the pen wrote is settled into the text first"""
        self.settle_sheet()                 # what the pen wrote is learned from before the area is emptied (FR-020)
        self.see_base = self.see_text
        if self.on_switch:
            self.on_switch()                # (the area is emptied: its round is over)
        self.see_typing = True
        self.page = "see"                   # the keyboard's page; the Write page's state is kept
        self.redraw()

    def see_close_keyboard(self):
        """back to the pen"""
        self.see_typing = False
        self.page = "neat"
        self.redraw()

    def see_composed(self):
        return AS.join(self.see_base, self.see_ink)

    def see_stroke(self):
        """a stroke begins in the area: the round is over, its choices go (spec 008 FR-008)"""
        self.see_seq += 1
        self.gen_cancel()
        if self.see_round is not None:
            self.see_round = None
            self.redraw()

    def see_read(self, payload):
        """the area's writing read as text after a pause, shown in the person's hand; then, the recognizer's
        other readings and the assistant's answer as the strip's choices. Only the newest writing goes, a call
        while one runs waits for it, and nothing here waits for the assistant (spec 008 FR-007)"""
        if self.demo or self.guest or not self.see_writing_on():
            return
        if self.see_nt is None:
            self.see_nt = N.Neat(self.rec, "en" if self.unread() else self.state.lang, N.SEE_SESSION)
        st = payload[0]
        sig = (self.see_gen, self.see_seq, self.see_base, self.see_absorbed, payload[2], len(st), tuple(len(x) for x in st[-3:]))
        if sig == self.see_sig:
            return                  # the same ink as the last reading: the pen service reports more than new strokes
        if self.see_busy:
            self.see_again = payload
            return
        self.see_sig = sig
        self.see_busy = True
        nt, gen, seq, base = self.see_nt, self.see_gen, self.see_seq, self.see_base
        strokes, units, area = payload
        rec, lang = self.rec, nt.lang
        nt2, st2, play = self.neat, self.neat_strength, self.play
        first = self.see_absorbed            # the strokes before it are in the text already (a choice taken)
        full, strokes = strokes, strokes[first:]
        if not strokes:
            self.see_busy = False
            return

        def go():
            r = nt.run(strokes, units, area, N.ALONG_STRENGTH, LINE, area[6])
            # the page's own reading too: what it would learn and the words it is unsure of (FR-020)
            extra = None
            if nt2 is not None:
                nt2.run(full, units, area, st2, LINE, area[6])
                extra = (PL.line_report(nt2), PL.unsure_lines(rec, nt2, nt2.lang, payload) if play else [])
            texts = {k: v for k, v in r[2].items() if v}
            if not texts:
                return [], [], extra, []
            last = max(texts)
            by_line = N.lines(strokes, LINE, area[6])
            idx = by_line.get(last) or []
            return ([texts[k] for k in sorted(texts)], AS.readings_of(rec, lang, [strokes[i] for i in idx], units, area),
                    extra, redraw_lines(strokes, by_line, texts, area[6], LINE))

        def fin(r, err):
            self.see_busy = False
            if err:
                print("glassine-handwriting-samples: see: %s" % err, file=sys.stderr, flush=True)
                self.msg = tr("Couldn’t read it: %s") % err
            elif gen == self.see_gen and nt is self.see_nt:
                lines, readings, extra, placed = r
                self.see_hidden = len(full)
                self.see_lines = placed if not base and not first else []
                if extra is not None and nt2 is self.neat:
                    self.neat_report, self.neat_unsure = extra
                    self.neat_choices = {k: v for k, v in self.neat_choices.items()
                                         if any(u["line"] == k for u in self.neat_unsure)}
                self.see_ink = " ".join(lines)
                self.see_text = self.see_composed()
                self.see_round = None
                self.msg = ""
                if lines and seq == self.see_seq:
                    self.see_ask(gen, seq, base, lines, readings)
            again, self.see_again = self.see_again, None
            if again and gen == self.see_gen and nt is self.see_nt:
                self.see_read(again)
            elif not err and gen == self.see_gen and nt is self.see_nt:
                self.gen_go()
            self.redraw_results()
        self.work.do(go, fin)

    def redraw_results(self, area=False):
        """a reading's result shown: the parts around the writing area (mirror, strip, notes); the area itself only
        when its ink changed, so the pen's ink is not repainted under it while it writes"""
        if area or self.redraw_parts is None:
            return self.redraw()
        self.redraw_parts()

    def see_ask(self, gen, seq, base, lines, readings):
        """the round: asked of the assistant in a thread of its own, shown when it is still current"""
        if self.assistant is None:
            self.assistant = AS.Assistant()
        a, langs = self.assistant, self.state.lang if not self.unread() else "en"

        def go():
            return AS.suggest(a, langs, base, lines, readings)

        def fin(r, err):
            if err or r is None or gen != self.see_gen or seq != self.see_seq or r["text"] != self.see_text:
                return                  # stale: ignored, never applied late
            self.see_round = r if r["choices"] else None
            self.redraw_results()
        self.assist_work.do(go, fin)

    def see_choices(self):
        """the strip's choices while the round is current"""
        rd = self.see_round
        if not rd or rd["text"] != self.see_text or self.see_typing:
            return []
        return rd["choices"]

    def see_choose(self, i):
        """a tap on a choice: its text is the text, drawn in the area where the ink stands; what comes after
        it follows it"""
        ch = self.see_choices()
        if not 0 <= i < len(ch):
            return
        # the ink stays where it is (FR-008a): what it read is in the text now, the strokes are not read again,
        # and what is learned is still from the original strokes (FR-020), once, when the page is left
        self.see_base = ch[i].text
        self.see_round = None
        self.see_gen += 1
        self.see_absorbed = self.see_hidden
        self.see_lines = []
        self.see_ink, self.see_text = "", self.see_base
        self.gen_go()
        self.redraw()

    def see_cleared(self):
        """the writing area is emptied: what it read goes from the text; the settled text stays"""
        self.see_gen += 1
        self.see_ink, self.see_round, self.see_again = "", None, None
        self.see_hidden = self.see_absorbed = 0
        self.see_lines = []
        self.see_text = self.see_base
        self.see_cut = self.see_base        # the result area is emptied with the writing area
        self.gen_reset(True)
        if self.see_nt and self.work:
            self.work.do(self.see_nt.done.clear)
        self.redraw()

    def see_start_again(self):
        """Start again: the area and the text are both empty"""
        self.see_base = ""
        if self.on_switch:
            self.on_switch()
        self.see_cleared()

    def close_see(self):
        """the page is left: the pen's round is over, the text stays as it is"""
        self.see_gen += 1
        self.see_base, self.see_ink, self.see_round, self.see_again = self.see_text, "", None, None
        self.see_cut = ""
        self.see_typing = False
        self.gen_close()
        n, self.see_nt = self.see_nt, None
        if n and self.work:
            self.work.do(n.close)

    def see_writing_on(self):
        return see_writing(self)

    # ---- the Write page's strength steps (spec 011 FR-006)

    def hand_ok(self):
        """the redraw can show what is read: the person's own font is there (not a guest's, FR-032)"""
        return bool(not self.guest and self.font_ready() and pages.preview_model(self))

    def write_step(self):
        """the strength step in use: the last one chosen (kept)"""
        st = self.warm.write_step if self.warm else "medium"
        return st if st in W.WRITE_STEPS else "medium"

    def redraw_wanted(self):
        """the switch as the person left it (kept); it only counts where the redraw can show (hand_on)"""
        return bool(self.warm and self.warm.write_redraw)

    def hand_known(self):
        """whether hand_ok() is an answer yet: the person's font has been read once (it loads in the background)"""
        return self.font is not None

    def result_chosen(self):
        """the person chose a result area (the redraw or the generator): only the switches decide it, never what is
        still loading, so the area is there from the tap on, and says what it waits for"""
        return bool(not self.guest and (self.redraw_wanted() or self.gen_wanted()))

    def hand_on(self):
        """the Write page has the result area under the writing area (FR-008): the person's choice alone"""
        return self.page == "neat" and self.result_chosen()

    def result_wait(self):
        """what the result area says instead of ink: "" when it can draw (the redraw's font, or the generator's
        needs, are there)"""
        if self.gen_chosen():
            gi = self.gen_info
            if gi is None:
                return tr(W.GEN_WAIT)
            if not gi.get("ok"):
                return tr(W.GEN_FAILED if gi.get("why") == "error" else W.GEN_LOCKED)
            return ""
        if not self.hand_known():
            return tr(W.HAND_WAIT)
        return "" if self.hand_ok() else tr(HM.HAND_LOCKED)

    # ---- the Generator switch: the text written by the handwriting generator (genink.py), beside the redraw

    def result_text(self):
        """what the result area shows (the redraw or the generator): the text, without what was settled before the
        writing area was last cleared (the two areas are emptied together)"""
        text = " ".join((self.see_text or "").split())
        cut = " ".join((self.see_cut or "").split())
        if cut and text.startswith(cut):
            text = text[len(cut):].strip()
        return text

    def gen_wanted(self):
        """the switch as the person left it (kept); it only counts where the generator can write (gen_on)"""
        return bool(self.warm and self.warm.write_gen)

    def gen_ready(self):
        return bool(not self.guest and self.gen_info and self.gen_info.get("ok"))

    def gen_chosen(self):
        """the Generator switch is on (the person's choice; gen_on: and it can write)"""
        return bool(not self.guest and self.gen_wanted())

    def gen_on(self):
        """the Write page has the generator write what it reads into the result area"""
        return self.page == "neat" and self.gen_chosen() and self.gen_ready()

    def gen_check(self):
        """asks what the generator needs (installed, and enough prompts written), once per visit of the page"""
        if self.guest or self.work is None:
            return
        lang = "en" if self.unread() else self.state.lang
        cli = self.cli

        def go():
            return cli.kit_status(lang)

        def fin(st, err):
            if err:
                self.gen_info = {"ok": False, "why": "error"}
            else:
                gone = st["generator"][0] != "usable"
                few = st["samples"][0] < st["samples"][1]
                self.gen_info = {"ok": not gone and not few,
                                 "why": "missing" if gone else "few" if few else ""}
            if self.gen_on():
                self.gen_go()
            self.redraw()
        self.work.do(go, fin)

    def gen_command(self):
        lang = "en" if self.unread() else self.state.lang
        return self.cli.argv("generate", "--own", "--serve", "--lang", lang, "--threads", str(GI.threads()),
                             "--seed", str(GI.SEED), "--group", "8")

    def gen_chars(self):
        info = self.gen_proc.info if self.gen_proc else None
        chars = info.get("chars") if info else None
        return None if not chars else "".join(c for c in chars if c not in self.gen_bad) + " "

    def gen_go(self, force=False):
        """the text read is written by the generator into the result area: the ink arrives while it is decoded and is
        shown at the pace of a pen. Nothing here touches the writing, the samples or what recognition is sent"""
        if not self.gen_on():
            return
        text = GI.clean(self.result_text(), self.gen_chars())
        if self.gen_bad:
            text = " ".join("".join(c for c in w if c not in self.gen_bad) for w in text.split()).strip()
        ink = self.gen_ink
        if not text:
            return self.gen_reset(True)
        if (not force and ink and ink.text == text and not ink.error and not ink.cancelled
                and not (self.gen_proc and self.gen_proc.dead)):
            return
        if self.gen_proc is None:
            self.gen_proc = GI.Process(self.gen_command(), self.cli.env, GI.fast_cores())
        self.gen_ink = ink = GI.Ink(text)
        if self.gen_proc.write(text) is None:
            ink.error = "gone"
            self.msg = tr("The generator couldn’t be started.")
        self.gen_shown = 0
        if self.gen_timer is None:
            self.gen_timer = GLib.timeout_add(GI.TICK_MS, self.gen_tick)
        self.paint_mirror()

    def gen_cancel(self):
        """the pen touches the area: the generator stops writing at once (the pen has all the time there is); what it
        wrote stays until the next reading replaces it"""
        if self.gen_proc and self.gen_ink and not self.gen_ink.complete and not self.gen_ink.error:
            self.gen_ink.cancelled = True
            self.gen_proc.cancel()

    def gen_reset(self, repaint=False):
        """nothing is written any more (the page is left or cleared, or there is no text): the result area is empty"""
        if self.gen_proc:
            self.gen_proc.cancel()
        had = self.gen_ink is not None
        self.gen_ink = None
        if repaint and had:
            self.paint_mirror()

    def gen_close(self):
        if self.gen_timer is not None:
            GLib.source_remove(self.gen_timer)
            self.gen_timer = None
        p, self.gen_proc = self.gen_proc, None
        self.gen_ink = None
        if p:
            p.close()

    def gen_tick(self):
        """every TICK_MS while the generator writes or ink waits for its time: what came is taken, the result area is
        painted when something more is due. Never the writing area"""
        ink = self.gen_ink
        if ink is None or self.gen_proc is None:
            self.gen_timer = None
            return False
        again = False
        for e in self.gen_proc.drain():
            if e.get("t") == "error" and "U+" in (e.get("why") or ""):
                try:
                    self.gen_bad.add(chr(int(e["why"].split("U+")[1][:6].strip(), 16)))
                    again = True
                except ValueError:
                    pass
                continue
            ink.feed(e)
        if again and len(self.gen_bad) < 12:
            self.gen_timer = None
            self.gen_go(True)
            return False
        now = ink.clock()
        n = sum(1 for w in ink.words for p in w.pts if p[3] <= now)
        lay = ink.geom is None and self.gen_proc.info is not None      # (it is ready now: the next paint lays the text out)
        if lay or n != self.gen_shown or ink.complete or ink.error:
            changed = lay or n != self.gen_shown or not ink.settled
            self.gen_shown = n
            ink.settled = ink.complete or bool(ink.error)
            if changed:
                self.paint_mirror()
        if not ink.pending(now):
            self.gen_timer = None
            return False
        return True

    def paint_mirror(self):
        """the result area repainted alone (the pen's area and the other parts are not)"""
        if self.redraw_mirror:
            self.redraw_mirror()
        else:
            self.redraw_results()

    def pick_gen(self, payload=None):
        """a tap on the Generator switch: on (the redraw goes off) or off"""
        if self.guest:
            return
        gi = self.gen_info
        if gi is None or gi.get("why") == "error":
            self.gen_check()                    # (asked again after an error; the area waits for the answer)
        elif not gi.get("ok") and not self.gen_wanted():
            self.hand_hint = False              # a known no: it stays off and says why
            self.msg = tr(W.GEN_LOCKED)
            return self.redraw()
        self.hand_hint = False
        self.msg = ""
        on = not self.gen_wanted()
        if self.warm:
            self.warm.write_gen = on
            if on:
                self.warm.write_redraw = False
            self.warm.save()
        if on:
            self.apply_step()
            if self.result_text():                 # (the redraw was on: its text is written by the generator now)
                self.gen_go()
            elif payload and payload[0]:
                self.see_read(payload)
        else:
            self.gen_reset()
            self.close_see()
            self.see_base = self.see_text = ""
            self.see_hidden = self.see_absorbed = 0
            self.apply_step()
            if payload and payload[0] and not self.neat_report:
                self.neaten(payload)
        self.redraw()

    def redraw_strength(self):
        """how tidy the redrawn lines are: the step's strength, 0 for Original"""
        return W.WRITE_STRENGTH.get(self.write_step(), 0.0)

    def apply_step(self):
        st = self.write_step()
        if st in W.WRITE_STRENGTH:
            self.neat_strength, self.neat_orig = W.WRITE_STRENGTH[st], False
        else:
            self.neat_orig = True               # the original: the ink as written

    def pick_step(self, step, payload=None):
        """a tap on the strength control: the same steps with the redraw on or off"""
        if step not in W.WRITE_STEPS:
            return
        if self.warm:
            self.warm.write_step = step
            self.warm.save()
        if step in W.WRITE_STRENGTH:
            return self.set_strength(W.WRITE_STRENGTH[step], payload or ([], "", None))
        self.neat_orig = True
        if payload and payload[0] and not self.neat_report:
            self.neaten(payload)
        self.redraw()

    def pick_redraw(self, payload=None):
        """a tap on the switch: the redraw on or off, whatever the strength"""
        if self.guest:
            return
        if self.hand_known() and not self.hand_ok() and not self.redraw_wanted():
            self.hand_hint = True               # a known no: the strip says what opens it
            return self.redraw()
        self.hand_hint = False
        on = not self.redraw_wanted()
        if self.warm:
            self.warm.write_redraw = on
            if on:
                self.warm.write_gen = False
            self.warm.save()
        if on:
            self.gen_reset()
            self.apply_step()
            if payload and payload[0]:
                self.see_read(payload)
        else:
            self.close_see()
            self.see_base = self.see_text = ""
            self.see_hidden = self.see_absorbed = 0
            self.apply_step()
            if payload and payload[0] and not self.neat_report:
                self.neaten(payload)
        self.redraw()

    def open_hand(self):
        """the Write page with the redraw on (a guest has none)"""
        if self.guest:
            return self.open_something()
        if self.page not in ("neat", "see"):
            self.back_to = "home"
            self.start_sheet("neat")
        if self.hand_ok() or not self.hand_known():
            if self.warm:
                self.warm.write_redraw, self.warm.write_gen = True, False
                self.warm.save()
            self.hand_hint = False
            self.apply_step()
        else:
            self.hand_hint = True
        self.redraw()

    def learn_plan(self, has_ink=True):
        """what the page would learn now (FR-020): play.plan() of the last reading, the tapped corrections and the
        prompt's text"""
        pl = self.play or {}
        kind, text = pl.get("prompt") or W.OPEN_PROMPT
        prompted = text if pl.get("kind") == "something" and kind in ("copy", "twister") else None
        return PL.plan(self.neat_report, self.neat_choices, self.learning, prompted, has_ink)

    # ---- sheets: Neaten my writing and Write something (FR-006, FR-010)

    def start_sheet(self, kind, prompt=None):
        if self.page == "letters":
            self.letters_leave()
        # the neatening reads the writing to place its letters: in a language no recognizer reads, in English
        self.neat = N.Neat(self.rec, "en" if self.unread() else self.state.lang)
        self.gen_close()
        self.gen_check()
        self.neat_shown, self.neat_text, self.neat_orig = {}, "", False
        self.neat_unsure, self.neat_choices, self.neat_report = [], {}, []
        self.see_gen += 1
        self.see_base = self.see_text = self.see_ink = ""
        self.see_round, self.see_again, self.hand_hint = None, None, False
        self.see_hidden = self.see_absorbed = 0
        self.see_lines = []
        self.play = {"kind": kind, "prompt": prompt}
        self.page, self.tab, self.best = "neat", "font", None
        self.apply_step()
        self.msg = ""
        self.sheet_note = self.told_note()
        self.load_font()
        self.redraw()

    def told_note(self):
        """what the plays say once, plainly: what they write may teach the device, or that nothing is kept
        (FR-016, FR-019); "" when it was said"""
        wm = self.warm
        told = "learn" if self.learning else "nolearn"
        if told in wm.told or self.guest or self.demo:
            return ""
        wm.told.append(told)
        wm.save()
        return tr(W.LEARN_ONCE if self.learning else W.NOLEARN_ONCE)

    def open_something(self, prompt=None):
        """Write something: one prompt at a time (FR-010), never about the person (FR-011)"""
        if prompt is None:
            prompts = W.load_prompts(self.state.lang)
            prompt = W.choose_prompt(prompts, self.weak(), self.shown_prompts[-8:])
        self.shown_prompts = (self.shown_prompts + [prompt[1]])[-24:]
        if self.page == "neat":
            self.neat_cleared()
            self.play = {"kind": "something", "prompt": prompt}
            return self.redraw()
        self.start_sheet("something", prompt)

    def another_prompt(self):
        self.settle_sheet()
        self.sheet_clear()
        self.open_something()

    def open_sheet(self):
        self.settle_sheet()
        self.sheet_clear()
        self.play = {"kind": "neat", "prompt": None}
        self.redraw()

    def sheet_clear(self):
        if self.on_switch:
            self.on_switch()
        self.neat_cleared()

    def put_right(self, line, alt):
        """an unsure line put right with a tap, or left as read (FR-020)"""
        self.neat_choices[line] = alt
        self.redraw()

    def settle_sheet(self):
        """the sheet is kept or left: its confident words, and what the person put right, become samples
        (FR-016, FR-020); a copied line is checked against its text as a prompted sample"""
        nt, pl = self.neat, self.play
        pay = self.payload() if self.payload else None
        if self.demo or nt is None or not pay or not pay[0] or not pl:
            return
        rec, lang, learning = self.rec, nt.lang, self.learning
        donating, choices, st = self.state.donating, dict(self.neat_choices), self.neat_strength
        kind, text = pl.get("prompt") or W.OPEN_PROMPT
        strokes, units, area = pay

        def go():
            nt.run(strokes, units, area, st, LINE, area[6])         # (the lines' readings, as shown)
            if pl["kind"] == "something" and kind in ("copy", "twister"):
                return PL.settle_prompted(rec, lang, pay, text, donating, learning)
            return PL.settle(rec, nt, lang, pay, choices, learning)

        def fin(r):
            log("sheet", r["kept"], r["left"])
            self.refresh()
        self.run(go, fin)

    def keep_sheet(self):
        """Save: the page as shown in the person's own files, and the page settled as above (FR-007, FR-020)"""
        pay = self.payload() if self.payload else None
        if not pay or not pay[0]:
            return
        view = neat_view(self, pay[0])
        w, h = pay[2][2], pay[2][3]
        folder = os.path.join(documents_dir(), PL.SHEETS)
        try:
            text = self.result_text()
            if self.gen_on() and self.gen_ink and self.gen_ink.geom:      # the generator's: the whole of what it wrote
                ink = self.gen_ink
                gw, gh, gln, gfirst = ink.geom

                def draw(cr):
                    cr.set_source_rgb(1, 1, 1)
                    cr.paint()
                    ink.paint(cr, gfirst, gln, gh, (0, 0, 0, 1), everything=True)
                PL.keep_picture(folder, draw, int(gw), int(gh))
            elif self.hand_on() and text:                # the redraw is on: what the mirror shows is the picture
                mh = max(1, int(h * self.mirror_k))
                k = mirror_scale(self, w, h, mh)

                def draw(cr):
                    cr.set_source_rgb(1, 1, 1)
                    cr.paint()
                    redraw_paint(self, cr, w, mh, LINE * k, LINE * 0.62 * k)
                PL.keep_picture(folder, draw, int(w), mh)
            else:
                PL.keep_ink(folder, [[(p[0], p[1]) for p in s] for s in view], int(w), int(h))
            self.sheet_note = tr("Saved in Documents › %s.") % PL.SHEETS
        except (OSError, cairo.Error) as e:
            self.sheet_note = tr("It couldn’t be saved: %s") % e
        self.settle_sheet()
        self.sheet_clear()

    def let_go(self):
        """Let it go: the sheet goes, nothing of it is kept"""
        self.sheet_note = ""
        self.sheet_clear()                  # nothing of the page is learned: the ink is gone before anything settles it

    # ---------------------------------------------------------- other writers (spec 002 FR-014 to FR-025)

    def enter(self, session):
        """a session shown in the window: its pages start afresh, the writing area empty"""
        self.close_neat()
        if self.sheet:
            self.sheet = None
        self.exporting = None
        self.letters_leave()            # My letters' spaces are kept in the session they were written in
        self.lb = None
        self.session = session
        self.view_reset()
        if self.on_switch:
            self.on_switch()
        self.refresh()
        self.redraw()

    def open_others(self):
        """Someone else writes: the list of writers, from the owner's session only"""
        if self.guest:
            return
        self.go("others")

    def open_writer(self, wid):
        """a writer's session: their store named in every request, their place in the prompts"""
        name = self.writers.name(wid)
        if self.guest or name is None or self.demo:
            return
        self.done = None
        self.enter(WR.Session(wid, name, **self.kw))

    def finish(self):
        """Finish (FR-022): back to the owner's session in one step. The guest's calls queued
        before it go first; then an unsaved contribution is saved as a file (the next one starts
        empty, with the same licence and number), and their recognizer stops"""
        s = self.session
        if not s.guest:
            return
        self.done = {"id": s.wid, "name": s.name, "saved": None, "samples": None, "busy": True,
                     "donating": s.state.donating}
        done = self.done

        def go():
            try:
                lic, n, _ = s.cli.donation()
                saved = None
                if s.state.donating and lic and n:
                    saved = save_contribution(s.cli, s.state, lic)
                return saved, len(s.cli.samples())
            finally:
                s.close()

        def fin(r, err):
            self.busy -= 1
            done["busy"] = False
            if err:
                print("glassine-handwriting-samples: error: %s" % err, file=sys.stderr, flush=True)
                done["error"] = str(err)
            else:
                done["saved"], done["samples"] = r
            self.refresh()
            self.redraw()
        self.busy += 1
        self.work.do(go, fin)
        self.enter(self.owner)

    def close_done(self):
        self.done = None
        self.redraw()

    def ask_name(self, wid=None):
        """Add a writer (wid None) or Rename: the name in a private field (FR-014)"""
        self.naming = {"kind": "rename" if wid else "add", "id": wid, "text": self.writers.name(wid) or ""}
        self.redraw()

    def name_changed(self, text):
        """a repaint only when what the dialog says changes (each one refreshes the panel)"""
        if not self.naming:
            return
        before = self.writers.problem(self.naming["text"], self.naming["id"])
        self.naming["text"] = text
        if self.writers.problem(text, self.naming["id"]) != before:
            self.redraw()

    def name_problem(self):
        n = self.naming
        return self.writers.problem(n["text"], n["id"]) if n else None

    def cancel_name(self):
        self.naming = None
        self.redraw()

    def use_writer_name(self):
        """Add writer: a new store, then the name beside its id in the list; Use this name:
        only the label changes"""
        n = self.naming
        if not n:
            return
        if self.name_text:
            n["text"] = self.name_text()
        if self.writers.problem(n["text"], n["id"]):
            self.redraw()
            return
        self.naming = None
        name = WR.clean(n["text"])
        if n["kind"] == "rename":
            self.writers.rename(n["id"], name)
            self.redraw()
            return
        cli = self.owner.cli
        self.run(cli.writer_new, lambda wid: (self.writers.add(wid, name), self.refresh()))
        self.redraw()

    def ask_remove(self, wid):
        """the Remove question names what goes (FR-023): read from the writer's store first"""
        name = self.writers.name(wid)
        if name is None or self.guest:
            return
        if self.page != "others":
            self.go("others")
        self.done = None

        def get():
            gc = client.Cli(writer=wid, **self.kw)
            lic, n, donor = gc.donation()
            st = flow.State(flow.state_path(wid))
            return {"id": wid, "name": name, "samples": len(gc.samples()), "unsaved": n if lic else 0,
                    "donor": donor, "files": st.files, "saved": None}
        self.run(get, lambda r: setattr(self, "removing", r))

    def save_for_removal(self):
        """Save their contribution first: the question stays open, without that line"""
        rm = self.removing
        if not rm or not rm["unsaved"]:
            return
        wid = rm["id"]

        def go():
            gc = client.Cli(writer=wid, **self.kw)
            return save_contribution(gc, flow.State(flow.state_path(wid)), gc.donation()[0])

        def got(p):
            if self.removing is rm:
                rm["saved"], rm["unsaved"], rm["files"] = p, 0, rm["files"] + 1
        self.run(go, got)

    def cancel_remove(self):
        self.removing = None
        self.redraw()

    def remove_writer(self):
        """the store gone for good when the request returns, then the name leaves the list and
        their place in the prompts goes"""
        rm, self.removing = self.removing, None
        if not rm or self.guest:
            return
        cli = self.owner.cli

        def go():
            cli.writer_remove(rm["id"])
            WR.forget_place(rm["id"])

        def got(_):
            self.writers.remove(rm["id"])
            self.msg = tr("%s was removed.") % rm["name"]
            self.refresh()
        self.run(go, got)
        self.redraw()

    # ---------------------------------------------------------- navigation

    def go(self, page):
        """a tab, or a page beneath one: Samples and Coverage beneath Learn, a guest's Samples
        beneath Contribute, Neaten my writing beneath Autograph (spec 002 FR-026)"""
        if page == "see":
            return self.open_hand()     # the redraw is a switch of the Write page
        if self.guest and page in ("font", "learn", "coverage", "neat", "others", "models", "workshop"):
            page = "home"               # not in a guest's session (spec 002 FR-018)
        if self.page == "letters" and (page != "letters" or self.lb is None):
            self.letters_leave()        # what is written in My letters' spaces is kept (FR-034)
        if self.page == "neat" and self.neat is not None:
            self.settle_sheet()         # leaving a sheet: what it holds is kept as the plays say (FR-020)
        if (not self.guest and self.page == "write" and self.tab == "font" and self.writer
                and self.writer.best is not None and not self.demo):
            self.run(self.writer.stop_best)     # Write it as well as you can is left
        self.close_neat()
        self.close_along()
        if self.page in ("see", "neat"):
            self.close_see()
        self.see_typing = False
        self.alpha = False
        self.play = None
        self.page = page
        self.tab = {"samples": "donate" if self.guest else "learn", "coverage": "learn", "models": "learn",
                    "neat": "font"}.get(page, page)
        self.detail = None
        self.asking_delete = False
        self.confirm = None
        self.msg = ""
        self.sets_open = False
        self.lang_open = False
        self.flow = {}
        self.saved = None
        self.picking_licence = False
        self.reviewing = False
        if self.sheet:
            self.close_char()
        self.exporting = None
        self.best = "font" if page == "font" else None
        self.pick = None
        self.spot = self.gen = None
        if page != "write" and not self.demo:
            self.refresh()
        if page == "letters":
            self.letters_open()
        if page in ("font", "letters", "see"):
            self.load_font(build=page == "letters")
        if page == "home":
            self.home_again()
            self.load_font()
        if page == "models" and not self.demo:
            M.load(self)
        self.redraw()

    def open_sets(self):
        self.sets_open = True
        self.redraw()

    def close_sets(self):
        self.sets_open = False
        self.redraw()

    def unread(self):
        """the language of the prompts has no recognizer: written and kept, not read (FR-027)"""
        return not self.readers.get(self.state.lang, True)

    def open_lang(self):
        """the language chip: the languages the app has prompts for. A sample waiting for its
        check is dealt with first: it belongs to the language it was written in"""
        if self.writer and self.writer.checks:
            self.msg = tr("Keep, skip or redo the sample above first.")
            return self.redraw()
        self.lang_open = True
        self.redraw()

    def close_lang(self):
        self.lang_open = False
        self.redraw()

    def choose_lang(self, lang):
        """this writer's language of the prompts, remembered; the prompts, rounds and coverage are its"""
        self.lang_open = False
        wr = self.writer
        if not wr or lang == self.state.lang or self.demo:
            return self.redraw()

        def go():
            if wr.best is not None:
                wr.stop_best()
            return wr.set_lang(lang)
        self.run(go, lambda _: self.refresh())
        self.redraw()

    def cancel_confirm(self):
        self.confirm = None
        self.redraw()

    def need(self):
        """about how many samples learning starts with"""
        pl = self.plan or {}
        return pl.get("min_train", 40) + pl.get("min_held", 10)

    # ---------------------------------------------------------- the introduction

    def wizard_to(self, step):
        self.wstep = step
        self.msg = ""
        self.adult = False              # asked anew each time the step shows (FR-019)
        if step == "w-try" and self.writer and self.writer.shown and self.tried:
            self.wstep = "w-try"
        self.redraw()

    def wizard_next(self):
        if self.guest:
            return self.guest_next()
        nxt = {"w-welcome": "w-try", "w-try": "w-private", "w-private": "w-learning", "w-learning": "w-share"}
        s = self.wstep
        if s in nxt:
            return self.wizard_to(nxt[s])
        if s == "w-licence" and self.licence_pick:
            self.donating(True, self.licence_pick)
            return self.wizard_to("w-ready")
        if s == "w-ready":
            return self.wizard_done()

    def wizard_decline(self):
        """Not now: donating stays off; no licence, no donor ID"""
        if self.guest:
            return self.guest_decline()
        self.licence_pick = None
        if self.state.donating:
            self.donating(False)
        self.wizard_to("w-ready")

    def wizard_skip(self):
        if self.guest:
            return self.guest_done()
        self.wizard_done()

    # a guest's introduction (FR-019): Hello by name, Try one, then the question asked of the
    # writer themselves, 18 or older, the licence. From Contribute only the last two

    GUEST_NEXT = {"g-hello": "w-try", "w-try": "w-share", "w-share": "g-age"}
    GUEST_BACK = {"w-try": "g-hello", "w-share": "w-try", "g-age": "w-share", "w-licence": "g-age"}

    def guest_next(self):
        s = self.wstep
        if s in self.GUEST_NEXT:
            return self.wizard_to(self.GUEST_NEXT[s])
        if s == "g-age" and self.adult:
            if self.donation[0]:            # a licence chosen before: on again with it
                self.donating(True)
                return self.guest_done()
            self.licence_pick = None
            return self.wizard_to("w-licence")
        if s == "w-licence" and self.licence_pick:
            self.donating(True, self.licence_pick)
            return self.guest_done()

    def guest_back(self):
        if self.gflow == "tab" and self.wstep == "g-age":
            return self.go("donate")
        self.wizard_to(self.GUEST_BACK.get(self.wstep, "g-hello"))

    def guest_decline(self):
        """Not now, at the question or at 18 or older: contributing stays off, the writer goes
        on writing (or back to Contribute, which asks again)"""
        self.licence_pick = None
        self.adult = False
        if self.state.donating:
            self.donating(False)
        self.guest_done()

    def guest_done(self):
        self.adult = False
        self.go("donate" if self.gflow == "tab" else "write")
        self.gflow = None

    def toggle_adult(self):
        self.adult = not self.adult
        self.redraw()

    def wizard_done(self):
        self.state.introduced = True
        if not self.demo:
            self.state.save()
        self.go("write")

    def pick_licence(self, key):
        self.licence_pick = key
        self.redraw()

    # ---------------------------------------------------------- writing

    def submit(self, strokes, units, area, prompt):
        """the ink written to prompt (taken by Next, the next prompt is already up) is read
        and kept in the background"""
        if self.page == "wizard":
            self.tried = True
        wr = self.writer                # the session it was written in keeps it (FR-016)

        def go():
            return wr.submit(strokes, units, area, prompt)

        def fin(sh):
            log("kept" if sh else "nothing", sh and (sh.status, sh.sample_id, sh.why, sh.fit,
                                                     sh.reading[:1] if sh.reading else None))
            note(sh)
            self.msg = ""
            if sh and sh.status == "kept" and sh.sample_id and self.sheet:
                self.sheet_changed()
                self.sheet["occ"] = None
                self.load_font()
            if sh and sh.status == "kept":
                self.counts = (self.counts[0] + bool(sh.sample_id), self.counts[1] + bool(sh.sample_id))
                self.fresh += bool(sh.sample_id) and not sh.unread     # nothing is learned from it (FR-027)
                if sh.sample_id:
                    lang = P.base_lang(sh.prompt.lang)
                    self.sample_lang = dict(self.sample_lang, **{sh.sample_id: lang})
                    self.lang_counts = dict(self.lang_counts, **{lang: self.lang_counts.get(lang, 0) + 1})
                    self.total_all += 1
                if sh.sample_id and (sh.prompt.written or sh.prompt.pair):
                    self.marked = dict(self.marked)
                    self.marked[sh.sample_id] = (sh.prompt.written, sh.prompt.pair)
                    self.samples = self.samples + [(sh.sample_id, int(time.time()), sh.prompt.text)]
                if sh.donated_id:
                    self.donation = (self.donation[0], self.donation[1] + 1, self.donation[2])
        self.run(go, fin)

    def probe(self, strokes, units, area, done):
        """at a pause: does the ink already fit the whole prompt? (then it is submitted)"""
        if self.unread():                # nothing reads it: no pause says it is complete, Next does
            return done(None)
        p, rec = self.writer.prompt, self.rec

        def go():
            rec.write("p", p.lang, units, area, strokes)
            try:
                return rec.align("p", p.text)
            finally:
                rec.end("p")
        self.work.do(go, lambda r, err: done(r if not err else None))

    def act(self, name):
        fn = getattr(self.writer, name)
        was = self.writer.shown
        if self.page == "wizard" and name == "redo":
            self.tried = False

        def fin(_):
            if was and name == "keep_anyway":
                note(was)
            elif was:
                print("glassine-handwriting-samples: %s sample: %s (%s)" % (
                    was.prompt.set, name, was.sample_id or "nothing kept"), file=sys.stderr, flush=True)
            self.refresh()
        self.run(fn, fin)

    def skip(self):
        self.act("skip")

    def choose_set(self, name):
        """a prompt set; in a guest's session also Write it as well as you can, a set there (spec 002
        FR-018: no Autograph tab; Which one is nicer? isn't offered to a guest)"""
        self.sets_open = False
        if name == "best":
            return self.start_best()
        if name == "pick":
            return self.redraw()
        wr = self.writer

        def go():
            if wr.best is not None:
                wr.stop_best()
            return wr.choose_set(name)
        self.run(go)
        self.redraw()

    def practise(self):
        """Coverage's Practise these: the prompts that favour the weak characters"""
        self.choose_set(P.AUTO)
        self.go("write")

    def careful_today(self):
        day0 = flow.day_start()
        return sum(1 for sid, t, _ in self.samples if t >= day0 and self.marked.get(sid, ("",))[0] == "careful")

    # ---------------------------------------------------------- samples

    def samples_page(self, d):
        self.sp += d
        self.redraw()

    def want_inks(self, ids):
        """the grids' samples: fetched in the background (only the ones on the page, never all
        of them), repainted once they are in"""
        if self.demo:
            return
        miss = [i for i in ids if i not in self.inks and i not in self.ink_wanted]
        if not miss:
            for i in ids:
                if i in self.inks:
                    self.inks.move_to_end(i)
            return
        self.ink_wanted |= set(miss)
        rec = self.rec

        def get():
            out = {}
            for i in miss:
                try:
                    out[i] = rec.sample(i)
                except client.Error:
                    out[i] = {}
            return out

        def got(r, err):
            self.ink_wanted -= set(miss)
            if r and rec is self.rec:
                self.inks.update(r)
                while len(self.inks) > self.INKS:
                    self.inks.popitem(last=False)
                self.redraw()
        self.work.do(get, got, low=True)

    def open_sample(self, sid):
        self.asking_delete = False
        rec = self.rec
        self.run(lambda: rec.sample(sid), lambda s: setattr(self, "detail", (sid, s)))

    def close_sample(self):
        self.detail = None
        self.asking_delete = False
        self.redraw()

    def ask_delete(self):
        self.asking_delete = True
        self.redraw()

    def keep_sample(self):
        self.asking_delete = False
        self.redraw()

    def delete_sample(self, sid, then=None):
        """from the samples and from the donation (Writer.delete; the character sheet's Delete
        is this one, spec 002 FR-009)"""
        wr = self.writer
        self.detail = None
        self.asking_delete = False
        self.inks.pop(sid, None)
        self.run(lambda: wr.delete(sid), lambda _: (then and then(), self.refresh()))

    def ask_erase_all(self):
        """the session's own samples only (spec 002 FR-024): the owner's leaves every other
        writer's store as it is, a guest's leaves the owner's and everyone else's"""
        n = len(self.samples)
        text = (tr("They are deleted from this tablet for good. Your contribution keeps its copies until you erase it in Contribute."))
        if not self.guest:
            text += tr(" What the tablet already learned from them stays until it learns again. Other writers’ samples are not touched.")
            if SP.read_answers()[1]:
                text += tr(" Your answers in Which one did you write? go too; pair sets are kept.")
        self.confirm = (tr("Erase all %d samples?") % n, text, tr("Erase all"), self.erase_all)
        self.redraw()

    def erase_all(self):
        self.confirm = None
        cli, wr = self.cli, self.writer

        owner = not self.guest
        self.spot = self.gen = None

        def go():
            n = cli.erase()
            wr.forgotten()
            if owner:                   # the answers of Which one did you write? go with the samples (spec 009 FR-016)
                SP.erase_answers()
            return n
        self.inks.clear()
        self.run(go, lambda n: (setattr(self, "msg", tr("%d samples erased.") % n), self.refresh()))

    def export(self):
        path = free_name(os.path.join(documents_dir(), "Handwriting"), "handwriting-samples", ".jsonl")
        cli = self.cli
        self.run(lambda: cli.export(path), lambda _: setattr(self, "msg", tr("Saved in Documents › Handwriting as ") +
                                                                  os.path.basename(path)))

    def import_latest(self):
        if self.guest:                  # a guest store takes no import (docs/recognizer.md)
            return
        folder = os.path.join(documents_dir(), "Handwriting")
        try:
            files = sorted((os.path.join(folder, f) for f in os.listdir(folder)
                            if f.startswith("handwriting-samples-") and f.endswith(".jsonl")), key=os.path.getmtime)
        except OSError:
            files = []
        if not files:
            self.msg = tr("No saved samples in Documents › Handwriting.")
            self.redraw()
            return
        cli = self.cli
        self.run(lambda: cli.import_(files[-1]),
                 lambda n: (setattr(self, "msg", tr("%d samples added from %s") % (n, os.path.basename(files[-1]))),
                            self.refresh()))

    def donate_one(self, sid):
        cli = self.cli
        self.run(lambda: cli.donation_add(sid),
                 lambda _: (setattr(self, "msg", tr("Added to your contribution.")), self.refresh()))

    # ---------------------------------------------------------- learning

    def adapt(self):
        if self.guest:
            return

        def got(charging):
            if charging:
                self.waiting_charge = False
                self.start_adapt()
            else:
                self.waiting_charge = True
                GLib.timeout_add_seconds(10, self.poll_charge)
        self.run(self.cli.charging, got)

    def poll_charge(self):
        if not self.waiting_charge:
            return False
        self.work.do(self.cli.charging, lambda r, err: (r and self.waiting_charge and self.adapt()))
        return False

    def start_adapt(self):
        """a run in its own thread (it takes minutes; the writing's requests must not wait for
        it); the page shows its plan and rounds as the run reports them"""
        self.result = None
        self.adapting = True
        self.adapt_plan = self.adapt_round = None
        cli, lang = self.cli, self.state.lang   # the owner's, also when a guest's session opens meanwhile

        def line(kind, f):
            if kind == "plan":
                self.adapt_plan = (int(f[0]), int(f[1]))
            elif kind == "epoch":
                self.adapt_round = (int(f[0]), int(f[1]))
            GLib.idle_add(lambda: (self.redraw(), False)[1])

        def go():
            try:
                last = cli.adapt(lang, on_line=line)
            except Exception as e:      # shown on the page, the app keeps running
                print("glassine-handwriting-samples: error: %s" % e, file=sys.stderr, flush=True)
                last = ("skip", ["error"])
            GLib.idle_add(lambda: (fin(last), False)[1])

        def fin(last):
            self.adapting = None
            self.result = last
            self.redraw()
            self.refresh()
        self.redraw()
        threading.Thread(target=go, daemon=True).start()

    def ask_revert(self):
        self.confirm = (tr("Go back to the earlier version?"), tr("The tablet goes back to what it knew before it last learned. What it learned last is dropped."), tr("Use it"), self.revert)
        self.redraw()

    def revert(self):
        self.confirm = None
        self.result = None
        cli, lang = self.cli, self.state.lang
        self.run(lambda: cli.revert(lang), lambda _: self.refresh())

    # ---------------------------------------------------------- Autograph

    def open_best(self):
        """back to the font page, the Autograph tab, from its parts; the careful writing
        stops. In a guest's session (no Autograph tab): back to the sets"""
        if self.guest:
            self.go("write")
            return self.open_sets()
        self.go(self.back_to if self.back_to in ("font", "letters", "see") else "font")

    def start_best(self, chars=None):
        """Write it as well as you can: Write's page, as a part of Autograph (in a guest's session, a
        set in Write); chars: each of these on its own, carefully, in turn (spec 011 FR-014)"""
        if self.page == "font":
            self.back_to = "font"
        self.go("write")
        wr = self.writer
        self.run(lambda: wr.start_best(chars))
        if not self.guest:
            self.tab = "font"
            self.msg = self.told_note()
        self.redraw()

    def open_font(self):
        """Autograph: the letters it has, a preview, what is missing"""
        if not self.guest:
            self.go("font")

    def letters_bg(self, fn, done):
        """the letter model's calls on a thread of their own: a count or a build of the
        letters can take a while, and the recognizer's worker stays free for writing"""
        def go():
            try:
                r, err = fn(), None
            except Exception as e:      # shown on the page, the app keeps running
                r, err = None, e
            GLib.idle_add(lambda: (done(r, err), False)[1])
        threading.Thread(target=go, daemon=True).start()

    def load_font(self, build=False):
        """the counts and the model as they are now (spec 003 FR-030); build: a missing or
        out-of-date model is built in the background (FR-008)"""
        if self.demo or self.guest:     # the letter model is the owner's (docs/recognizer.md)
            return
        cli = self.cli

        def get():
            st = cli.letters()
            text = cli.letters_model()
            # the preview's model: the letter model over the base, as Autograph draws it
            pv = cli.font_show()
            return {"status": st, "model": fontview.parse(text) if text else None,
                    "preview": fontview.parse(pv) if pv else None}

        def got(r, err):
            self.letters_loading -= 1
            if err:
                print("glassine-handwriting-samples: error: %s" % err, file=sys.stderr, flush=True)
                self.msg = tr("Your letters couldn’t be read: %s") % err
            else:
                self.font = r
                st = r["status"]
                self.measure()
                if build and st["state"] != "current" and st["samples"] and not self.letters_job:
                    self.build_letters()
            self.redraw()
        self.letters_loading += 1
        self.letters_bg(get, got)

    def build_letters(self, then=None):
        """the letter model built now, at the lowest priority, with its progress on the page;
        never the font (FR-011). then(ok) runs once it is done (also when a build was running)"""
        if then:
            self.letters_then.append(then)
        if self.letters_job or self.demo:
            return
        if self.relearn:                # one character first, then the whole model
            self.relearn_then.append(lambda: self.build_letters())
            return
        self.letters_job = (0, 0)

        def progress(done, total):
            def show():
                if self.letters_job:
                    step = (lambda j: int(10 * j[0] / j[1]) if j[1] else 0)
                    old, self.letters_job = self.letters_job, (done, total)
                    if step(old) != step(self.letters_job):     # a repaint per tenth, no more
                        self.redraw()
                return False
            GLib.idle_add(show)

        def fin(r, err):
            self.letters_job = None
            then, self.letters_then = self.letters_then, []
            if err:
                print("glassine-handwriting-samples: error: %s" % err, file=sys.stderr, flush=True)
                self.msg = tr("Your letters couldn’t be learned: %s") % err
            if self.best == "font" or self.page == "neat":
                self.load_font()
            for f in then:
                f(not err)
            self.redraw()
        cli = self.cli                  # the owner's: a guest's session may open while it builds
        self.letters_bg(lambda: cli.letters_build(progress), fin)
        self.redraw()

    def letters_progress(self):
        """0 to 1 while the letter model is built, None when it isn't"""
        if not self.letters_job:
            return None
        done, total = self.letters_job
        return done / total if total else 0.0

    def make_font(self):
        """the letter model brought up to date, then Autograph built and installed (FR-011: at
        once, as it does on its own while the tablet charges)"""
        if self.font_busy or self.demo:
            return
        if self.relearn:                # the character being learned again goes in too
            self.relearn_then.append(self.make_font)
            self.font_busy = "waiting"
            self.redraw()
            return
        self.font_busy = "making"
        self.msg = ""
        nib, cli = self.font_nib, self.cli

        def fin(r, err):
            self.busy -= 1
            self.font_busy = None
            if err:
                print("glassine-handwriting-samples: error: %s" % err, file=sys.stderr, flush=True)
                self.msg = tr("The font couldn’t be made: %s") % err
            else:
                self.font_nib = None
                self.msg = tr("%s is updated, version %d. Apps that use it show the new letters.") % r
                self.load_font()
            self.redraw()

        def built(ok):
            if not ok:
                self.font_busy = None
                return
            self.busy += 1
            self.work.do(lambda: cli.font_install(nib), fin)
        self.build_letters(then=built)
        self.redraw()

    def set_font_style(self, style):
        """the style the preview is drawn in (FR-034): only the preview changes"""
        self.font_style = style
        self.redraw()

    def nib_installed(self):
        """the nib angle the installed font was made with (the default without one)"""
        st = (self.font or {}).get("status") or {}
        return st.get("font_nib", fontview.NIB)

    def nib_value(self):
        """the nib angle the preview shows and Install or Update puts in"""
        return self.font_nib if self.font_nib is not None else self.nib_installed()

    def nib_step(self, d):
        """the nib angle a step (5 degrees) smaller or larger, from 10 to 60"""
        n = self.nib_value() + d * fontview.NIB_STEP
        if fontview.NIB_MIN <= n <= fontview.NIB_MAX:
            self.font_nib = n
            self.redraw()

    def nib_changed(self):
        """an installed font whose nib angle the person changed: Update puts the new one in"""
        st = (self.font or {}).get("status") or {}
        return bool(st.get("font")) and self.font_nib is not None and self.font_nib != self.nib_installed()

    def font_shown_name(self):
        return fontview.NAME

    def export_font(self):
        """Export: the name to export under, typed in a dialog in the page's upper half (the
        keyboard takes the lower)"""
        self.exporting = {"text": self.export_name or ""}
        self.redraw()

    def cancel_export(self):
        self.exporting = None
        self.redraw()

    def export_named(self):
        """Export: Autograph's three styles under the typed name, in Documents › Handwriting
        (spec 003 FR-012); the installed Autograph stays as it is"""
        if not self.exporting:
            return
        name = (self.entry_text() if self.entry_text else self.exporting["text"]).strip()[:40]
        self.exporting = None
        if not name or self.demo:
            self.redraw()
            return
        self.export_name = name
        folder, cli = os.path.join(documents_dir(), "Handwriting"), self.cli

        def done(paths):
            self.msg = (tr("Saved in Documents › Handwriting as %s, in all three styles.") % name if paths
                        else tr("Autograph couldn’t be exported."))
        self.run(lambda: cli.font_export(name, folder), done)
        self.redraw()

    def write_missing(self):
        """Write these now: the sheet of the first character the font lacks, on Write more"""
        f = self.font or {}
        miss = fontview.missing(f.get("model"), fontview.main_chars(f.get("model"), f.get("status"), f.get("preview")),
                                status=f.get("status"))
        if not miss:
            return
        self.open_alphabet(miss[0])

    # ---------------------------------------------------------- the character sheet

    def char_info(self, c):
        """(usable samples, its line in the model or None, in the font)"""
        f = self.font or {}
        st, model = f.get("status") or {}, f.get("model")
        d = model["chars"].get(c) if model else None
        n = st.get("chars", {}).get(c, (0, 0))[0] if st.get("chars") is not None else int((d or {}).get("samples", 0))
        fd = fontview.font_view(model)["chars"].get(c) if model else None
        return n, d, bool(fd and fd.get("covered") and fd.get("variants"))

    def open_char(self, c):
        """a key of the alphabet: the page of that character, in its screen, on its versions, or on Write
        more while it has fewer than 3 samples"""
        n, d, _ = self.char_info(c)
        self.alpha = True
        seg = "versions" if d and d.get("variants") else "write" if n < fontview.MIN else "samples"
        self.sheet = new_sheet(c)
        self.sheet_seg(seg)

    def sheet_seg(self, seg):
        sh = self.sheet
        if not sh or sh["seg"] == seg:
            return
        if sh["seg"] == "write" and self.writer and self.writer.best is not None and not self.demo:
            self.run(self.writer.stop_best)
        sh["seg"] = seg
        if seg == "write" and not self.demo:
            n, _, _ = self.char_info(sh["char"])
            prompts = flow.char_prompts(sh["char"], self.writer.sets, self.state.lang, 3 if n < fontview.MIN else 4)
            sh["prompts"] = prompts
            self.writer.start_list(prompts)
        elif seg == "samples" and sh["occ"] is None:
            self.load_occ()
        elif seg == "pick":
            self.char_pick()
        self.redraw()

    def load_occ(self):
        """the character's samples, how each counts (letters samples), and their ink"""
        sh = self.sheet
        if not sh or self.demo:
            return
        c = sh["char"]

        def got(r, err):
            if self.sheet is not sh:
                return
            if err:
                self.msg = tr("Its samples couldn’t be read: %s") % err
            else:
                sh["occ"] = r
                self.want_inks(sorted({o[0] for o in r}))
            self.redraw()
        cli = self.cli
        self.letters_bg(lambda: cli.letters_samples(c), got)

    def sheet_changed(self):
        if self.sheet:
            self.sheet["changed"] = True

    def close_char(self):
        """the sheet closes: a changed character is learned again in the background, the
        preview shows it once that is done; the installed font stays (FR-032)"""
        sh, self.sheet = self.sheet, None
        if not sh:
            return
        if sh["seg"] == "write" and self.writer and self.writer.best is not None and not self.demo:
            self.run(self.writer.stop_best)
        if sh["changed"] and (self.font or {}).get("model"):     # (before the first build: built whole)
            self.relearn_char(sh["char"])
        self.load_font()
        self.redraw()

    def relearn_char(self, c):
        if self.demo:
            return
        if self.letters_job:            # after the whole build that runs now
            self.letters_then.append(lambda ok: self.relearn_char(c))
            return
        if self.relearn:
            self.relearn_then.append(lambda: self.relearn_char(c))
            return
        self.relearn = (c, 0, 0)

        def progress(done, total):
            def show():
                if self.relearn:
                    old, self.relearn = self.relearn, (c, done, total)
                    if old[2] == 0 or int(10 * old[1] / old[2]) != int(10 * done / max(total, 1)):
                        self.redraw()
                return False
            GLib.idle_add(show)

        def fin(r, err):
            self.relearn = None
            if err:
                print("glassine-handwriting-samples: error: %s" % err, file=sys.stderr, flush=True)
                self.msg = tr("%s couldn’t be learned again: %s") % (c, err)
            then, self.relearn_then = self.relearn_then, []
            if self.font_busy == "waiting":
                self.font_busy = None
            self.load_font()
            for f in then:
                f()
            self.redraw()
        cli = self.cli
        self.letters_bg(lambda: cli.letters_build(progress, char=c), fin)
        self.redraw()

    def relearn_progress(self):
        if not self.relearn:
            return None
        _, done, total = self.relearn
        return done / total if total else 0.0

    def _mark(self, kind, ids, then=None):
        c = self.sheet["char"]
        self.sheet_changed()
        if self.demo:
            if then:
                then()
            self.redraw()
            return
        cli = self.cli
        self.run(lambda: cli.letters_mark(kind, c, ids), lambda _: then and then())

    def mark_version(self, v, what):
        """a version's Favourite (again: no favourite), Leave out, Put back"""
        sh = self.sheet
        _, d, _ = self.char_info(sh["char"])
        if not d or v >= len(d.get("variants") or []):
            return
        var = d["variants"][v]
        ids = var.get("ids") or []
        if what == "favourite":
            kind = "clear" if var.get("favourite") else "favourite"
            for x in d["variants"]:
                x.pop("favourite", None)
            if kind == "favourite":
                var["favourite"] = True
        elif what == "out":
            kind = "way-out"
            var["left_out"] = True
            var.pop("favourite", None)
        else:
            kind = "clear"
            var.pop("left_out", None)
        self._drop_view()
        self._mark(kind, ids)
        self.redraw()

    def _drop_view(self):
        m = (self.font or {}).get("model")
        if m:
            m.pop("_view", None)

    def mark_sample(self, sid):
        """a sample's box: left out of the character (with Undo), or put back"""
        sh = self.sheet
        occ = sh.get("occ") or []
        st = next((o[2] for o in occ if o[0] == sid), None)
        if st not in ("usable", "out"):
            return
        new = "out" if st == "usable" else "usable"
        sh["occ"] = [(o[0], o[1], new if o[0] == sid else o[2], *o[3:]) for o in occ]
        sh["undo"] = sid if new == "out" else None
        self._mark("out" if new == "out" else "clear", [sid])
        self.redraw()

    def undo_out(self):
        sh = self.sheet
        if sh and sh.get("undo"):
            self.mark_sample(sh["undo"])
            sh["undo"] = None
            self.redraw()

    def sheet_page(self, p):
        self.sheet["page"] = p
        self.redraw()

    # ---- one of the character's samples (spec 003 FR-033)

    def sheet_sample(self, sid, pos):
        """a tile tapped: that sample opened in the sheet (its whole ink, fetched when the grid
        hasn't got it)"""
        self.sheet.update(open=(sid, pos), asking=False, redo=None, redone=False)
        self.want_inks([sid])
        self.redraw()

    def version_samples(self, v):
        """a version's Show its samples: exactly the samples that form it (its ids)"""
        sh = self.sheet
        sh.update(vlist=v, vpage=0, open=None)
        if sh["occ"] is None:
            self.load_occ()
        self.redraw()

    def version_ids(self, v):
        _, d, _ = self.char_info(self.sheet["char"])
        vs = (d or {}).get("variants") or []
        return list(vs[v].get("ids") or []) if 0 <= v < len(vs) else []

    def sheet_vpage(self, p):
        self.sheet["vpage"] = p
        self.redraw()

    def sheet_back(self):
        """Back: from a sample to the list it was opened from (Samples or the version's), from
        a version's list to the versions"""
        sh = self.sheet
        if sh["open"]:
            sh.update(open=None, asking=False, redone=False)
        else:
            sh["vlist"] = None
        self.redraw()

    def opened(self):
        """the opened sample: (id, place, its line in letters samples or None, its sample dict or
        None while it is fetched)"""
        sh = self.sheet
        if not sh or not sh["open"]:
            return None
        sid, pos = sh["open"]
        o = next((o for o in sh["occ"] or [] if o[0] == sid and o[1] == pos), None)
        return sid, pos, o, self.inks.get(sid)

    def ask_sheet_delete(self, on=True):
        self.sheet["asking"] = on
        self.redraw()

    def sheet_delete(self):
        """Delete in the sheet: the same deletion as in Samples (delete_sample), then the list
        it was opened from, read again"""
        sh = self.sheet
        sid = sh["open"][0]
        sh.update(open=None, asking=False, undo=None if sh["undo"] == sid else sh["undo"])
        sh["occ"] = [o for o in sh["occ"] or [] if o[0] != sid]
        self.sheet_changed()

        def then():
            if self.sheet is sh:
                self.load_occ()
            self.load_font()
        self.delete_sample(sid, then)
        self.redraw()

    def redo_start(self):
        """Write it again: the same text in a writing area inside the sheet (the old sample's
        line held for it)"""
        got = self.opened()
        if not got or not got[3]:
            return
        self.sheet.update(redo={"busy": False, "shown": None, "old": got[3]}, asking=False, redone=False)
        self.msg = ""
        if self.on_switch:              # the area starts empty (Write's own ink stays as it is)
            self.on_switch()
        self.redraw()

    def redo_cancel(self):
        """Cancel: the old sample as it was"""
        if self.on_switch:
            self.on_switch()
        self.sheet["redo"] = None
        self.redraw()

    def redo_again(self):
        """after a failed check: the new ink goes, the old sample still stays"""
        r = self.sheet["redo"]
        if r:
            r["shown"] = None
        self.redraw()

    def redo_done(self, canvas):
        """Done: the new ink read and checked; once it is kept it takes the old one's place
        (Writer.rewrite) and the sheet shows the new sample, which is learned on close
        (FR-032)"""
        sh = self.sheet
        r = sh and sh["redo"]
        got = self.opened()
        if not r or r["busy"] or not got or not canvas.strokes:
            return
        sid, pos, old = got[0], got[1], r["old"]
        strokes, units, area = canvas.payload()
        canvas.clear()
        r.update(busy=True, shown=None)
        wr, donated, c = self.writer, sid in self.donated, sh["char"]

        def go():
            try:
                return wr.rewrite(sid, old, strokes, units, area, donated=donated)
            except client.Error as e:
                return str(e)

        def fin(new):
            r["busy"] = False
            here = self.sheet is sh and sh["redo"] is r
            if isinstance(new, flow.Shown) and new.status == "kept" and new.sample_id:
                log("written again", sid, "->", new.sample_id)
                self.inks.pop(sid, None)
                self.donated = (self.donated - {sid}) | ({new.donated_id} if new.donated_id else set())
                if here:
                    sh.update(redo=None, open=(new.sample_id, pos), redone=True,
                              undo=None if sh["undo"] == sid else sh["undo"])
                    self.sheet_changed()
                    self.load_occ()
                elif (self.font or {}).get("model"):
                    self.relearn_char(c)        # the sheet closed meanwhile: learned again as on close
                self.load_font()
                self.refresh()
            elif not here:
                return
            elif isinstance(new, flow.Shown) and new.status == "check":
                r["shown"] = new
            else:
                sh["redo"] = None
                self.msg = (tr("Something went wrong: %s. The old one is unchanged.") % new if isinstance(new, str) else
                            tr("Not saved: learning is off. The old one is unchanged.") if new and new.why == "learning"
                            else tr("Not saved. The old one is unchanged."))
                self.load_occ()
        self.run(go, fin)
        self.redraw()

    def char_pick(self):
        """Which one is nicer? for this character: two of its usable samples written
        different ways, none of a version left out"""
        sh = self.sheet
        sh["pick"] = None
        if self.demo:
            return
        c = sh["char"]
        _, d, _ = self.char_info(c)
        out = {i for v in (d or {}).get("variants", []) if v.get("left_out") for i in v.get("ids") or []}

        cli = self.cli

        def get():
            occ = sh["occ"] if sh["occ"] is not None else cli.letters_samples(c)
            use = [o for o in occ if o[2] == "usable" and o[0] not in out]
            random.shuffle(use)
            use.sort(key=lambda o: o[3])
            got, seen = [], set()
            for o in use:                      # one of each version first
                if o[3] in seen and len({u[3] for u in use}) > 1:
                    continue
                st = flow.crop(self.rec.sample(o[0]), o[1])
                if st:
                    got.append((o[0], st, o[1]))
                    seen.add(o[3])
                if len(got) == 2:
                    return occ, {"a": got[0], "b": got[1], "char": c, "chosen": None}
            return occ, None

        def got(r):
            if self.sheet is sh:
                sh["occ"] = r[0]
                sh["pick"] = r[1] or False
        self.run(get, got)

    def char_choose(self, i):
        sh = self.sheet
        pk = sh and sh.get("pick")
        if not pk or pk.get("chosen") is not None:
            return
        pk["chosen"] = i
        a, b = (pk["a"], pk["b"]) if i == 0 else (pk["b"], pk["a"])
        sh["picks"] += 1
        self.sheet_changed()
        self.redraw()
        rec = self.rec
        self.run(lambda: rec.prefer(a[0], b[0], a[2], b[2]), lambda _: (self.refresh(), self.char_pick()))

    def char_picks(self):
        """the picks for the sheet's character so far"""
        sh = self.sheet
        if not sh:
            return 0
        text = {r[0]: r[2] for r in self.samples}
        c = sh["char"]
        return sum(1 for ch, _, cc, _ in self.prefs if cc is not None and ch in text and cc < len(text[ch])
                   and text[ch][cc] == c)

    # ---------------------------------------------------------- the alphabet and the write-along field (spec 003 FR-047, FR-048)

    def open_alphabet(self, char=None):
        """the alphabet's screen, beneath the font page; char: its character open in it"""
        if self.guest:
            return
        self.alpha = True
        self.alpha_page = 0
        self.alpha_group = fontview.group_of(char) if char else self.alpha_group
        self.msg = ""
        self.load_font()
        if char:
            self.open_char(char)
        self.redraw()

    def close_alphabet(self):
        """Back to the font page: an open character closes first (it is learned again if it changed)"""
        if self.sheet:
            self.close_char()
        self.alpha = False
        self.redraw()

    def alpha_groups(self):
        f = self.font or {}
        return fontview.alphabet(f.get("model"), f.get("status"), f.get("preview"))

    def alpha_group_id(self, groups=None):
        """the group shown: the one picked, else the first with characters"""
        groups = groups or self.alpha_groups()
        ids = [g[0] for g in groups]
        return self.alpha_group if self.alpha_group in ids else ids[0]

    def set_alpha_group(self, gid):
        self.alpha_group = gid
        self.alpha_page = 0
        self.redraw()

    def alpha_turn(self, d):
        self.alpha_page = max(0, self.alpha_page + d)
        self.redraw()

    def along_read(self, payload):
        """the write-along field's ink read as text, after a pause (spec 003 FR-047): the preview
        shows it; only the newest ink goes, a call while one runs waits for it"""
        if self.demo or self.guest:
            return
        if self.along is None:
            self.along = N.Neat(self.rec, "en" if self.unread() else self.state.lang, N.ALONG_SESSION)
        if self.along_busy:
            self.along_again = payload
            return
        self.along_busy = True
        nt, gen = self.along, self.along_gen
        strokes, units, area = payload

        def go():
            return nt.run(strokes, units, area, N.ALONG_STRENGTH, LINE, area[6])

        def fin(r, err):
            self.along_busy = False
            if err:
                print("glassine-handwriting-samples: write along: %s" % err, file=sys.stderr, flush=True)
                self.msg = tr("Couldn’t read it: %s") % err
            elif gen == self.along_gen and nt is self.along:
                self.along_text = " ".join(v for _, v in sorted(r[2].items()) if v)
                self.msg = ""
            again, self.along_again = self.along_again, None
            if again and gen == self.along_gen and nt is self.along:
                self.along_read(again)
            self.redraw()
        self.work.do(go, fin)

    def along_cleared(self):
        """the field is emptied: the sample sentence is back"""
        self.along_gen += 1
        self.along_text, self.along_again = "", None
        if self.along:
            self.work.do(self.along.done.clear)
        self.redraw()

    def close_along(self):
        """the font page is left: the field is forgotten, nothing of it is kept (spec 003 FR-047)"""
        self.along_gen += 1
        self.along_text, self.along_again = "", None
        n, self.along = self.along, None
        if n and self.work:
            self.work.do(n.close)

    # ---------------------------------------------------------- Neaten my writing

    def open_neat(self):
        """Neaten my writing: free writing, shown neatened; nothing becomes a sample. It
        neatens towards the letter model: a missing or out-of-date one is built meanwhile"""
        if self.guest:
            return
        self.start_sheet("neat")

    def close_neat(self):
        if self.neat is None:
            return
        n, self.neat = self.neat, None
        self.neat_gen += 1
        self.neat_shown, self.neat_text, self.neat_again = {}, "", None
        if self.page == "neat":
            self.page, self.best = ("home", None) if self.back_to == "home" else ("font", "font")
        if self.work:
            self.work.do(n.close)

    def neaten(self, payload):
        """the page's ink (the writing area's payload) neatened at the strength chosen; a
        call while one runs waits for it, only the newest ink goes"""
        pen_only = bool(self.pen_ink and self.neat_strength < 1)
        if self.neat is None or self.demo or (pen_only and not self.play):
            return                        # through the pen interface the service neatens (not at Neatest: PenInk)
        if self.neat_busy:
            self.neat_again = payload
            return
        self.neat_busy = True
        nt, gen, st = self.neat, self.neat_gen, self.neat_strength
        strokes, units, area = payload

        rec, play = self.rec, self.play

        def go():
            r = nt.run(strokes, units, area, st, LINE, area[6])
            # the words it is unsure of, shown quietly beside the writing (spec 011 FR-020)
            return r, (PL.unsure_lines(rec, nt, nt.lang, payload) if play else []), PL.line_report(nt)

        def fin(r, err):
            self.neat_busy = False
            if err:
                print("glassine-handwriting-samples: neaten: %s" % err, file=sys.stderr, flush=True)
                self.msg = tr("Couldn’t neaten it: %s") % err
            elif gen == self.neat_gen and nt is self.neat:
                r, unsure, report = r
                self.neat_report = report
                if not pen_only:
                    self.neat_shown = r[0]
                self.neat_text = " · ".join(v for _, v in sorted(r[2].items()) if v)
                self.neat_unsure = unsure
                self.neat_choices = {k: v for k, v in self.neat_choices.items() if any(u["line"] == k for u in unsure)}
                self.msg = ""
            again, self.neat_again = self.neat_again, None
            if again and gen == self.neat_gen and nt is self.neat:
                self.neaten(again)
            self.redraw_results(area=not pen_only)
        self.work.do(go, fin)

    def neat_cleared(self):
        self.neat_gen += 1
        self.neat_shown, self.neat_text, self.neat_again = {}, "", None
        self.neat_unsure, self.neat_choices, self.neat_report = [], {}, []
        self.redraw()

    def set_strength(self, s, payload):
        self.neat_strength = s
        self.neat_orig = False
        if self.pen_ink:                  # the service neatens what it holds again
            self.pen_ink.pen.set_neaten(True, s)
        if (not self.pen_ink or s >= 1) and payload[0]:
            self.neaten(payload)
        self.redraw()

    def show_original(self, on):
        self.neat_orig = on
        self.redraw()

    def start_pick(self):
        """Which one is nicer?, on the Autograph tab; not offered to a guest (spec 002 FR-018)"""
        if self.guest:
            return
        if self.page == "font":
            self.back_to = "font"
        elif self.page == "letters":
            self.back_to = "letters"
        self.go("font")
        self.best = "pick"
        self.pick_n = 0
        self.next_pick()

    PICK_ROUND = 6                      # a round of this many pairs ends on its own (spec 011 FR-013)

    def next_pick(self):
        """two versions of one character from the person's own samples: chosen from the
        listing (no strokes), then only those two are fetched"""
        self.pick_n = getattr(self, "pick_n", 0) + 1
        if self.pick_n > self.PICK_ROUND and self.back_to == "letters":
            self.pick_n = 0
            return self.open_best()         # the round is over: the sheet shows what it changed
        self.pick = None
        self.pick_loading = True
        self.redraw()
        if self.demo:
            return
        rows, prefs, rec = list(self.samples), list(self.prefs), self.rec

        def get():
            return flow.load_pick(rec, rows, prefs)

        def got(r):
            self.pick_loading = False
            self.pick = r
        self.run(get, got)

    def choose_pick(self, i):
        pk = self.pick
        if not pk or pk.get("chosen") is not None:
            return
        pk["chosen"] = i
        a, b = (pk["a"], pk["b"]) if i == 0 else (pk["b"], pk["a"])
        self.state.picks[flow.today()] = self.picks_today() + 1
        self.state.save()
        self.redraw()
        rec = self.rec

        def go():
            rec.prefer(a[0], b[0], a[2], b[2])
        self.run(go, lambda _: (self.refresh(), self.next_pick()))

    def picks_today(self):
        return self.state.picks.get(flow.today(), 0)

    # ---------------------------------------------------------- Which one did you write? (spec 009)

    def start_spot(self):
        """the row on the Autograph tab, the owner's session only (FR-001); the pair sets are
        looked for again each time the page opens"""
        if self.guest:
            return
        self.go("font")
        self.best = "spot"
        self.spot = {"phase": "load"}
        self.redraw()
        if self.demo:
            return

        def get():
            use, found = SP.scan()
            return use, found, SP.read_answers()
        self.run(get, self.spot_found)

    def spot_found(self, r):
        use, found, (_, answers) = r
        if self.best != "spot":
            return
        if use is None:
            self.spot = {"phase": "none", "unused": [f for f in found if not f["ok"]], "found": bool(found)}
            return
        items = SP.make_round(use, SP.answered_ids(answers, use["id"]))
        self.spot = {"phase": "round", "set": use, "round": SP.Round(use, items)}

    def spot_answer(self, choice):
        """a tap on a side or on Can't tell: one answer, on disk before the next pair is drawn; nothing
        on the screen says whether it was right (FR-010)"""
        sp = self.spot
        if not sp or sp.get("phase") != "round":
            return
        rd = sp["round"]
        if not SP.set_exists(rd.set):       # the set was removed while the round ran (edge case): as Stop
            return self.spot_stop()
        try:
            rd.answer(choice)
        except OSError as e:
            self.msg = tr("Couldn’t keep that answer: %s") % e
            return self.redraw()
        if rd.done:
            self.spot_result()
        else:
            self.redraw()

    def spot_answer_left(self):
        self.spot_answer("left")

    def spot_answer_right(self):
        self.spot_answer("right")

    def spot_cant(self):
        self.spot_answer("cant")

    def spot_undo(self):
        sp = self.spot
        if sp and sp.get("phase") == "round" and sp["round"].undo():
            self.redraw()

    def spot_stop(self):
        """ends the round with what has been answered; with nothing answered, back to Autograph (or the
        no-set page when the set is gone)"""
        sp = self.spot
        if not sp or sp.get("phase") != "round":
            return
        rd = sp["round"]
        rd.stopped = True
        if rd.made:
            return self.spot_result()
        if SP.set_exists(rd.set):
            return self.open_best()
        self.start_spot()

    def spot_result(self):
        sp = self.spot
        rd = sp["round"]
        sp.update(phase="result", counts=rd.counts(), totals=SP.totals(SP.read_answers(rd.path)[1], rd.set["id"]))
        self.msg = ""
        self.redraw()

    def spot_again(self):
        self.start_spot()

    def spot_export(self):
        """Export the counts: numbers only (FR-015), saved the way an export of samples is, in Documents"""
        meta, answers = SP.read_answers()
        sets = [self.spot["set"]] if self.spot and self.spot.get("set") else []
        path = free_name(os.path.join(documents_dir(), "Handwriting"), "handwriting-spot-counts", ".json")
        try:
            SP.write_counts(path, SP.count_file(answers, meta, sets))
        except OSError as e:
            self.msg = tr("Couldn’t save the counts: %s") % e
        else:
            self.msg = tr("Saved in Documents › Handwriting as ") + os.path.basename(path)
        self.redraw()

    def ask_erase_spot(self):
        self.confirm = (tr("Erase these answers?"), tr("The answers to this pair set are deleted from this tablet. The pair set itself stays."), tr("Erase answers"), self.erase_spot)
        self.redraw()

    def erase_spot(self):
        self.confirm = None
        sp = self.spot
        if sp and sp.get("set"):
            SP.erase_set_answers(SP.answers_path(), sp["set"]["id"])
            if sp.get("round"):
                sp["round"].made = []
            sp.update(counts=SP.tally([]), totals=SP.tally([]))
            self.msg = tr("The answers to this pair set are erased.")
        self.redraw()

    # ---------------------------------------------------------- Generated lines (spec 010)

    def gen_lang(self):
        """the language `kit status` is asked for: the first one a recognizer reads (a layer's is its base model's)"""
        return next((l for l, _ in GN.LANGS if self.readers.get(l)), "en")

    def start_gen(self):
        """the row on the Autograph tab, the owner's session only (a guest's session has no generated lines)"""
        if self.guest:
            return
        self.go("font")
        self.best = "gen"
        self.gen = {"phase": "load", "inks": {}, "want": set(), "gp": 0}
        self.redraw()
        if not self.demo:
            self.gen_refresh()

    def gen_refresh(self):
        """the status, the lines and the charger, read again (in the worker)"""
        cli, lang = self.cli, self.gen_lang()
        self.busy += 1
        ss = self.session

        def get():
            return cli.kit_status(lang), cli.kit_list(), cli.charging()

        def fin(r, err):
            self.busy -= 1
            if ss is self.session:
                self.gen_got(r, err)
            self.redraw()
        self.work.do(get, fin)

    def gen_got(self, r, err):
        g = self.gen
        if self.best != "gen" or g is None:
            return
        if err:
            print("glassine-handwriting-samples: error: %s" % err, file=sys.stderr, flush=True)
            g.update(phase="error", error=tr("The generated lines couldn’t be read: %s") % err)
            return
        st, lines, charging = r
        g.update(st=st, lines=lines, charging=charging, phase="list" if g["phase"] == "list" else "page")
        g["inks"] = {i: v for i, v in g["inks"].items() if i in {ln[0] for ln in lines}}

    def gen_toggle(self):
        g = self.gen
        if not g or g.get("phase") != "page":
            return
        on = g["st"]["switch"] == "on"
        if on and self.gen_running:
            self.gen_stop()
        cli = self.cli
        self.run(lambda: cli.kit_switch(not on), lambda _: self.gen_refresh())

    def gen_limit(self, kind, d):
        """a step of one of the two limits, kept by the recognizer"""
        g = self.gen
        if not g or g.get("phase") != "page":
            return
        st, cli = g["st"], self.cli
        if kind == "minutes":
            v = GN.step("minutes", st["time"][1] // 60, d)
            fn = lambda: cli.kit_limits(minutes=v)
        else:
            v = GN.step("mib", st["space"][1] // 1048576, d)
            fn = lambda: cli.kit_limits(mib=v)
        self.run(fn, lambda _: self.gen_refresh())

    def gen_run(self):
        """Write lines now: a run by hand, while the tablet charges; it ends by itself or at Stop"""
        g = self.gen
        if not g or g.get("phase") != "page" or self.gen_running or self.demo:
            return
        d = GN.describe(g["st"], g["lines"], g["charging"], False)
        if not d["button"][2] or d["key"] == "run":
            return
        try:
            proc = self.cli.kit_run(self.gen_lang())
        except OSError as e:
            self.msg = tr("The run couldn’t start: %s") % e
            return self.redraw()
        self.gen_running, self.kit_proc = True, proc

        def go():
            try:
                last = proc.wait()
            except Exception as e:      # shown on the page, the app keeps running
                print("glassine-handwriting-samples: error: %s" % e, file=sys.stderr, flush=True)
                last = ("skip", ["error"])
            GLib.idle_add(lambda: (fin(last), False)[1])

        def fin(last):
            self.gen_running, self.kit_proc = False, None
            if last == ("skip", ["error"]):
                self.msg = tr("The run ended with an error.")
            self.redraw()
            if self.best == "gen":
                self.gen_refresh()
        self.redraw()
        threading.Thread(target=go, daemon=True).start()

    def gen_foreign(self):
        """the pid of a run another client started that is going (`kit status` running), else 0"""
        g = self.gen
        pid = (g or {}).get("st", {}).get("running", 0) if g and g.get("phase") == "page" else 0
        return 0 if self.kit_proc else pid

    def gen_can_stop(self):
        """Stop works for this app's run, and for another's only when it is the same user's process"""
        pid = self.gen_foreign()
        if not pid:
            return True
        try:
            return os.stat("/proc/%d" % pid).st_uid == os.getuid()
        except OSError:
            return False

    def gen_stop(self):
        """Stop: the run ends within a second, the lines it has finished stay. A run another client started
        is sent SIGTERM only when it is this user's"""
        if self.kit_proc:
            return self.kit_proc.stop()
        pid = self.gen_foreign()
        if not pid or not self.gen_can_stop():
            return
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass
        if not self.demo:
            GLib.timeout_add(1500, lambda: (self.gen_refresh() if self.best == "gen" else None, False)[1])

    def gen_prompts(self):
        """Write prompts (too few samples for a style)"""
        self.go("write")

    def gen_open_list(self):
        g = self.gen
        if g and g.get("phase") == "page":
            g.update(phase="list", gp=0)
            self.redraw()

    def gen_back(self):
        g = self.gen
        if g and g.get("phase") == "list":
            g["phase"] = "page"
            self.msg = ""
            self.redraw()

    def gen_page(self, d):
        g = self.gen
        if g:
            g["gp"] = max(0, g.get("gp", 0) + d)
            self.redraw()

    def gen_want(self, ids):
        """the ink of the rows shown, fetched in the background (the page's own cache, never the samples')"""
        g = self.gen
        if self.demo or not g:
            return
        miss = [i for i in ids if i not in g["inks"] and i not in g["want"]]
        if not miss:
            return
        g["want"] |= set(miss)
        cli = self.cli

        def get():
            out = {}
            for i in miss:
                try:
                    out[i] = GN.ink(cli.kit_show(i).get("strokes", []))
                except (client.Error, ValueError):
                    out[i] = []
            return out

        def got(r):
            if self.gen is g:
                g["inks"].update(r)
                g["want"] -= set(r)
        self.run(get, got)

    def gen_ask_one(self, line_id):
        """Remove on a row: asked once"""
        g = self.gen
        title, text, keep, yes = GN.ask("one", len(g["lines"]) if g else 0)
        self.confirm = (title, text, yes, lambda: self.gen_remove(line_id), keep)
        self.redraw()

    def gen_ask_all(self):
        g = self.gen
        title, text, keep, yes = GN.ask("all", len(g["lines"]) if g else 0)
        self.confirm = (title, text, yes, self.gen_remove_all, keep)
        self.redraw()

    def gen_remove(self, line_id):
        self.confirm = None
        cli = self.cli
        self.run(lambda: cli.kit_remove(line_id), lambda _: self.gen_refresh())
        self.redraw()

    def gen_remove_all(self):
        self.confirm = None
        cli = self.cli
        self.run(cli.kit_remove_all, lambda _: self.gen_refresh())
        self.redraw()

    # ---------------------------------------------------------- donation

    def turn_on(self):
        """the licence is chosen once per donation: asked when none is started. A guest
        confirms being 18 or older first, every time (FR-019: the answer is kept nowhere)"""
        if self.guest:
            self.page, self.wstep, self.gflow, self.adult = "wizard", "g-age", "tab", False
            self.msg = ""
            return self.redraw()
        if self.donation[0]:
            self.donating(True)
        else:
            self.picking_licence = True
            self.licence_pick = None
            self.redraw()

    def cancel_licence(self):
        self.picking_licence = False
        self.licence_pick = None
        self.redraw()

    def donating(self, on, licence=None):
        cli, st = self.cli, self.state

        def go():
            if on and licence and not cli.donation()[0]:
                cli.donation_start(licence)
            st.donating = on
            st.save()
        self.picking_licence = False
        self.run(go, lambda _: self.refresh())

    def ask_turn_off(self):
        """Turn off is undone by Turn on: no question"""
        self.donating(False)

    def review_earlier(self):
        self.reviewing = True
        self.ep = 0
        self.redraw()

    def close_review(self):
        self.reviewing = False
        self.redraw()

    def flip_earlier(self, sid):
        self.earlier_out ^= {sid}
        self.redraw()

    def earlier_page(self, d):
        self.ep += d
        self.redraw()

    def add_earlier(self):
        """the earlier samples the person didn't leave out go into the donation"""
        ids = [e[0] for e in self.earlier if e[0] not in self.earlier_out]
        self.reviewing = False
        cli = self.cli
        self.run(lambda: cli.donation_add_all(ids),
                 lambda n: (setattr(self, "msg", tr("%d earlier samples added to your contribution.") % n), self.refresh()))

    def write_donation(self):
        lic, s = self.donation[0], self.session
        self.run(lambda: save_contribution(s.cli, s.state, lic), lambda path: (setattr(self, "saved", path),
                                                                               self.refresh()))

    def ask_new_donor(self):
        self.confirm = (tr("Get a new contributor number?"), tr("Your next contributions will count as another writer’s. The ones you already sent keep the old number."), tr("Get a new one"), self.new_donor)
        self.redraw()

    def new_donor(self):
        self.confirm = None
        self.run(self.cli.donor_new, lambda _: self.refresh())

    def ask_erase_donation(self):
        self.confirm = (tr("Erase your contribution?"), tr("Your contribution copy is deleted. Your own samples stay."), tr("Erase"),
                        self.erase_donation)
        self.redraw()

    def erase_donation(self):
        self.confirm = None
        lic, cli, st = self.donation[0], self.cli, self.state

        def go():
            cli.donation_erase()
            if lic and st.donating:
                cli.donation_start(lic)
        self.run(go, lambda _: self.refresh())


def ui_go(ui, page):
    ui.go(page)


# ---------------------------------------------------------------- widgets


def output_factor(gwin, n):
    """(F, density) of the display the GDK surface is on: the factor the session applied
    (output-scale: the line of the monitor's make and model, or the only line), else (n, 0)"""
    lines = S.read_output_scale()
    disp = Gdk.Display.get_default()
    mon = disp and gwin and disp.get_monitor_at_surface(gwin)
    if not lines or not mon:
        return float(n), 0.0
    head = "%s %s " % (mon.get_manufacturer() or "Unknown", mon.get_model() or "Unknown")
    hit = [v for k, v in lines.items() if k.startswith(head)]
    if len(hit) != 1:
        hit = list(lines.values()) if len(lines) == 1 and disp.get_monitors().get_n_items() == 1 else []
    if not hit:
        return float(n), 0.0
    return hit[0][0], hit[0][1]


class Alloc:
    """a widget's size as GTK 3 gave it: .width, .height"""

    def __init__(self, w, h):
        self.width, self.height = w, h


class Sized:
    """what the drawing code asks of its widgets: their size (GTK 4 has no allocation to ask for)"""

    def get_allocation(self):
        return Alloc(self.get_width(), self.get_height())


class Ev:
    """a pointer event as the handlers take it (x, y in the widget, time in ms, button, the pen's axes, the
    device): what GTK 3 handed over, made from a GTK 4 event"""

    def __init__(self, event, x, y, button=1, kind=None):
        self.event, self.x, self.y, self.button, self.type = event, x, y, button, kind
        try:
            self.time = event.get_time()
        except Exception:
            self.time = 0

    def get_axis(self, a):
        return self.event.get_axis(a)

    def get_source_device(self):
        return self.event.get_device()


class HistoryEv(Ev):
    """a point of a motion event's history: the same fields as a live event's. `tc` is a plain copy
    (time, flags, axes), never a Gdk.TimeCoord: PyGObject frees the history array before Python reads
    the TimeCoords it hands out, so reading one later is a use after free (it crashed the app)."""

    def __init__(self, event, tc, x, y):
        super().__init__(event, x, y)
        self.tc = tc
        self.time = tc[0]

    def get_axis(self, a):
        i = int(a)
        has = bool(self.tc[1] & (1 << i)) and i < len(self.tc[2])
        return (has, self.tc[2][i] if has else 0.0)


_HIST = None


def _hist_api():
    """libgtk-4's gdk_event_get_history through ctypes, or False where it can't be had"""
    global _HIST
    if _HIST is None:
        try:
            import ctypes
            n = int(Gdk.AxisUse.LAST)

            class TC(ctypes.Structure):
                _fields_ = [("time", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("axes", ctypes.c_double * n)]
            gtk = ctypes.CDLL("libgtk-4.so.1")
            glib = ctypes.CDLL("libglib-2.0.so.0")
            gtk.gdk_event_get_history.restype = ctypes.POINTER(TC)
            gtk.gdk_event_get_history.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint)]
            gtk.gdk_event_get_time.restype = ctypes.c_uint32
            gtk.gdk_event_get_time.argtypes = [ctypes.c_void_p]
            gtk.gdk_event_get_event_type.restype = ctypes.c_int
            gtk.gdk_event_get_event_type.argtypes = [ctypes.c_void_p]
            glib.g_free.argtypes = [ctypes.c_void_p]
            off = _instance_offset(ctypes, gtk)
            _HIST = (ctypes, gtk, glib, off) if off is not None else False
        except Exception:
            _HIST = False
    return _HIST


def _instance_offset(ctypes, gtk):
    """where PyGObject keeps a fundamental wrapper's C instance pointer: found once on a render node
    (the same wrapper type as a GdkEvent) and checked through GTK itself; None if no offset checks out"""
    try:
        gi.require_version("Gsk", "4.0")
        gi.require_version("Graphene", "1.0")
        from gi.repository import Graphene, Gsk
        f = gtk.gsk_render_node_get_node_type
        f.restype, f.argtypes = ctypes.c_int, [ctypes.c_void_p]
        nodes = [Gsk.ColorNode.new(Gdk.RGBA(), Graphene.Rect().init(0, 0, 1, 1)), Gsk.ContainerNode.new([])]
        for off in (24, 16):
            ptrs = [ctypes.c_void_p.from_address(id(n) + off).value for n in nodes]
            if all(q and q % 8 == 0 for q in ptrs) and \
                    all(f(q) == int(n.get_node_type()) for q, n in zip(ptrs, nodes)):
                return off
    except Exception:
        pass
    return None


def _event_pointer(api, e):
    """the GdkEvent* behind its PyGObject wrapper, checked against the event's own type and time, else None"""
    ctypes, gtk, _, off = api
    try:
        q = ctypes.c_void_p.from_address(id(e) + off).value
        if q and q % 8 == 0 and gtk.gdk_event_get_event_type(q) == int(e.get_event_type()) and \
                gtk.gdk_event_get_time(q) == e.get_time():
            return q
    except Exception:
        pass
    return None


def event_history(e):
    """[(time, flags, axes)] of a motion event's history, copied out before the array is freed; [] where
    the history can't be read safely"""
    api = _hist_api()
    if not api:
        return []
    ctypes, gtk, glib, _ = api
    ptr = _event_pointer(api, e)
    if ptr is None:
        return []
    n = ctypes.c_uint(0)
    arr = gtk.gdk_event_get_history(ptr, ctypes.byref(n))
    if not arr:
        return []
    try:
        return [(arr[i].time, arr[i].flags, tuple(arr[i].axes)) for i in range(n.value)]
    finally:
        glib.g_free(ctypes.cast(arr, ctypes.c_void_p))


def is_touch(event):
    d = event.get_device() if event is not None else None
    return d is not None and d.get_source() == Gdk.InputSource.TOUCHSCREEN


class Panel(Sized, Gtk.DrawingArea):
    """a self-drawn part of the window; taps act on release. pre(): the design px per GTK
    px to draw at (it sets the size metrics)"""

    def __init__(self, paint, pre=lambda: 1.0):
        super().__init__()
        self.paint, self.pre, self.z = paint, pre, 1.0
        self.hits = Hits()
        self.down = None
        self.set_draw_func(lambda w, cr, W, H: self.on_draw(w, cr))
        g = Gtk.GestureClick()
        g.set_button(0)
        g.connect("pressed", lambda g, n, x, y: self.press(x, y))
        g.connect("released", lambda g, n, x, y: self.release(x, y))
        self.add_controller(g)

    def on_draw(self, w, cr):
        a = self.get_allocation()
        self.hits = Hits()
        self.z = z = self.pre()
        W, H = a.width, a.height
        if z != 1:
            cr.scale(z, z)
            W, H = W / z, H / z
        self.paint(cr, self.hits, W, H)
        return True

    touched = staticmethod(lambda: None)       # the window's: the screen was touched (spec 011 FR-028)

    def press(self, x, y):
        self.touched()
        x, y = x / self.z, y / self.z           # the targets are in design px
        self.down = self.hits.find(x, y)[0]
        log("tap down", round(x), round(y), self.down)
        return True

    def release(self, x, y):
        x, y = x / self.z, y / self.z
        box, fn = self.hits.find(x, y)
        log("tap up", round(x), round(y), box, "acts" if fn and box == self.down else "nothing")
        # a repaint between press and release makes new functions for the same boxes:
        # the box decides
        if fn and box is not None and box == self.down:
            fn()
        self.down = None
        return True


class Canvas(Sized, Gtk.DrawingArea):
    """the writing area: the keyboard's writing paper; every point the pen reports between
    pen down and pen up, nothing while it hovers"""

    def __init__(self, ui, on_change):
        super().__init__()
        self.ui, self.on_change = ui, on_change
        self.inks = {"write": [], "neat": [], "along": [], "see": [], "letters": []}   # Write's ink, Neaten my writing's and the write-along field's, each kept apart
        self.along_gen = 0                      # the ui's along_gen the field's ink was cleared at
        self.see_gen = 0                        # the same for See it in my hand's area
        self.cur = None
        self.timer = None
        # GTK 4 has no switch for event compression: the points merged between two frames come with the
        # motion event as its history (see points_of), and are stored first
        self.set_draw_func(lambda w, cr, W, H: self.on_draw(w, cr))
        g = Gtk.GestureClick()
        g.set_button(0)
        g.connect("pressed", self.gesture_pressed)
        g.connect("released", self.gesture_released)
        self.add_controller(g)
        m = Gtk.EventControllerMotion()
        m.connect("motion", self.controller_motion)
        self.add_controller(m)
        self.connect("resize", lambda w, W, H: (self.pen_place(), self.letters_sync()))
        self.mm = 0.0                   # millimetres of a design px on this display (Window.place), 0: unknown
        self.letters_timer = None
        self.pen_tried = False
        self.inkstyle = InkStyle()          # the person's pen ink for the finished strokes (display only: inkstyle.py)
        self.z = 1.0                        # design px per GTK px (Window.place): the paper's lines are LINE * z

    # ---- the events: GTK 4's gestures made into the events the handlers below take

    def gesture_pressed(self, g, n, x, y):
        e = g.get_current_event()
        if is_touch(e):                 # fingers don't write (palms rest on it)
            self.on_touch(self, Ev(e, x, y, kind=Gdk.EventType.TOUCH_BEGIN))
        else:
            self.on_press(self, Ev(e, x, y, g.get_current_button()))

    def gesture_released(self, g, n, x, y):
        e = g.get_current_event()
        if is_touch(e):
            self.on_touch(self, Ev(e, x, y, kind=Gdk.EventType.TOUCH_END))
        else:
            self.on_release(self, Ev(e, x, y, g.get_current_button()))

    def controller_motion(self, c, x, y):
        e = c.get_current_event()
        if e is None or is_touch(e):
            return
        for h in self.history(e, x, y):     # the points merged between frames, before this one
            self.on_motion(self, h)
        self.on_motion(self, Ev(e, x, y))

    def history(self, e, x, y):
        """the points the toolkit merged into this motion event (its history), as events of their own, in
        order, and only while a stroke is being written: GTK 3's compression switched off gave every one"""
        if self.cur is None and not letters_writing(self.ui):
            return []
        try:
            hist = event_history(e)     # never e.get_history(): its TimeCoords point into freed memory
            sx, sy = e.get_position()[-2:]
        except Exception:
            return []
        out = []
        last = self.cur[-1][2] if self.cur else -1
        ax, ay = int(Gdk.AxisUse.X), int(Gdk.AxisUse.Y)
        for h in hist:
            if h[0] <= last:
                continue                # already stored
            hx, hy = h[2][ax] - (sx - x), h[2][ay] - (sy - y)
            out.append(HistoryEv(e, h, hx, hy))
        return out

    # ---- Neaten my writing through the pen interface (neat.PenInk), when there is one

    def pen_sync(self):
        """the pen interface on while Neaten my writing is open (and the window is a Wayland
        surface whose compositor has it), off on every other page"""
        want = self.ui.page == "neat" and not self.ui.demo and self.get_root() is not None and self.get_root().get_surface() is not None
        pi = self.ui.pen_ink
        if want and pi is None and not self.pen_tried:
            self.pen_tried = True
            mod = N.pen_module()
            root = self.get_root()
            gs = root.get_surface() if root else None
            pen = mod.Pen.for_gdk_surface(gs) if mod and gs and hasattr(mod.Pen, "for_gdk_surface") else None
            if pen is None:
                return
            pi = N.PenInk(pen, self.inks["neat"], self.pen_changed)
            if not pi.neatens:            # the compositor has it, the service isn't there
                pen.close()
                log("pen interface without neatening: the direct path")
                return
            pen.listener = pi
            self.ui.pen_ink = pi
            self.pen_place()
            pen.set_neaten(True, self.ui.neat_strength)
            pen.set_text(True)              # "Read as"
            log("pen interface on")
        elif not want and pi is not None:
            pi.pen.close()
            self.ui.pen_ink = None
        if not want:
            self.pen_tried = False

    def pen_place(self):
        pi = self.ui.pen_ink
        root = self.get_root()
        if not pi or not root:
            return
        ok, r = self.compute_bounds(root)   # the surface: the toplevel's widgets, shadow and all
        if not ok:
            return
        ox, oy = root.get_surface_transform()
        x, y = int(r.get_x() + ox), int(r.get_y() + oy)
        a = self.get_allocation()
        pi.place(x, y, a.width, a.height, LINE * self.z, LINE * 0.62 * self.z)

    def pen_changed(self, repaint=True):
        """the compositor's strokes or the service's answers changed the page; repaint=False: not what the canvas shows
        (the stroke it was already drawing arrived), only what the panels beside it count"""
        pi = self.ui.pen_ink
        if pi and not pi.neatens:         # the service left: the direct path from here on
            pi.settle()
            pi.pen.close()
            self.ui.pen_ink = None
            log("pen interface lost neatening: the direct path")
            if self.strokes:
                self.ui.neaten(self.payload())
        elif pi and self.strokes and self.ui.page == "neat":
            # the reading and the mirror wait for a pause, as on the direct path: the service reports every
            # stroke and every neatening, and reading on each would compete with the pen while it writes
            self.stop_timer()
            self.timer = GLib.timeout_add(SEE_PAUSE_MS if see_writing(self.ui) else NEAT_PAUSE_MS, self.paused)
        if self.ui.pen_ink and self.ui.neat_strength < 1:
            self.ui.neat_text = self.ui.pen_ink.text
        if repaint:
            self.queue_draw()
        self.on_change()

    def slot(self):
        """whose ink: Neaten my writing's, the write-along field's, Write it again's, or Write's"""
        return ("letters" if letters_writing(self.ui) else "neat" if self.ui.page == "neat" else "along" if along_page(self.ui)
                else "see" if see_writing(self.ui) else "redo" if redoing(self.ui) else "write")

    @property
    def strokes(self):
        if self.along_gen != self.ui.along_gen:      # the font page was left, or the field cleared
            self.along_gen = self.ui.along_gen
            self.inks["along"] = []
        if self.see_gen != self.ui.see_gen:          # the page was left, or the area cleared
            self.see_gen = self.ui.see_gen
            self.inks["see"] = []
        return self.inks.setdefault(self.slot(), [])

    @strokes.setter
    def strokes(self, v):
        self.inks[self.slot()] = v

    @staticmethod
    def point(e):
        def axis(a):
            # PyGObject returns (found, value) on some versions, the value alone
            # (None when the device has no such axis) on others
            r = e.get_axis(a)
            if isinstance(r, tuple):
                return r[1] if r[0] else None
            return r
        p, tx, ty = axis(Gdk.AxisUse.PRESSURE), axis(Gdk.AxisUse.XTILT), axis(Gdk.AxisUse.YTILT)
        # GTK hands tilt over normalized to -1..1 (from the pen's -90..90 degrees); the
        # recognizer and the sample format take degrees
        tx, ty = (None if v is None else v * 90 for v in (tx, ty))
        return (e.x, e.y, e.time, p, tx, ty)

    def pen(self, e):
        d = e.get_source_device()
        return d is None or d.get_source() != Gdk.InputSource.TOUCHSCREEN

    # ---- My letters' writing pages: one area for all the spaces; the pen writes in the space a stroke starts in

    def letters_sync(self):
        """the area's size (or the display's) changed: the spaces are laid out again, the page drawn again"""
        if letters_writing(self.ui):
            a = self.get_allocation()
            if a.width > 1 and self.ui.letters_area(a.width, a.height, self.per_mm(), self.z, self.z / self.mm if self.mm else 0.0):
                self.queue_draw()
                self.on_change()

    def letters_dirty(self, r):
        if r:
            self.queue_draw()

    def letters_arm(self):
        """the spaces written are kept after a pause (and when the page is left): the timer restarts with every stroke"""
        if self.letters_timer:
            GLib.source_remove(self.letters_timer)
        self.letters_timer = GLib.timeout_add(LT.PAUSE_MS, self.letters_pause)

    def letters_pause(self):
        self.letters_timer = None
        lb = self.ui.lb
        if lb and lb["w"].cur is not None:
            self.letters_arm()              # the pen is down: not now
        elif lb and letters_writing(self.ui):
            self.ui.letters_store()
        return False

    def on_touch(self, w, e):
        """a finger doesn't write; it can tap a space's Clear"""
        if letters_writing(self.ui):
            self.ui.touched()
            wr = self.ui.lb["w"]
            if e.type == Gdk.EventType.TOUCH_BEGIN:
                c = wr.clear_at(e.x, e.y)
                wr.tap = c
            elif e.type == Gdk.EventType.TOUCH_END:
                c, r = wr.release(e.x, e.y)
                if c:
                    self.letters_dirty(r)
                    self.ui.lb["note"] = ""
                    self.on_change()
        return True

    def on_press(self, w, e):
        self.ui.touched()
        log("press", e.button, e.get_source_device().get_source() if e.get_source_device() else None,
            round(e.x), round(e.y))
        if e.button != 1 or not self.pen(e):
            return True
        if letters_writing(self.ui):
            wr = self.ui.lb["w"]
            if self.letters_timer:
                GLib.source_remove(self.letters_timer)
                self.letters_timer = None
            self.letters_dirty(wr.press(e.x, e.y, self.point(e)))
            return True
        self.stop_timer()
        self.cur = [self.point(e)]
        if see_writing(self.ui):
            self.ui.see_stroke()
        if self.ui.pen_ink and self.ui.page == "neat":
            self.ui.pen_ink.down(self.cur)  # shown until the compositor's stroke for it comes
        else:
            self.strokes.append(self.cur)
        self.queue_draw()
        return True

    def on_motion(self, w, e):
        if letters_writing(self.ui):
            self.letters_dirty(self.ui.lb["w"].move(self.point(e)))
            return True
        if self.cur is None:
            return True                   # hover (the pen above the screen): not stored
        p = self.point(e)
        last = self.cur[-1]
        self.cur.append(p)
        self.queue_draw()
        return True

    def on_release(self, w, e):
        if letters_writing(self.ui):
            wr = self.ui.lb["w"]
            was_tap = wr.tap
            c, r = wr.release(e.x, e.y, self.point(e) if self.pen(e) else None)
            if was_tap:
                if c:
                    self.letters_dirty(r)
                    self.on_change()
            elif c:
                self.letters_arm()
            return True
        if self.cur is None:
            return True
        self.cur.append(self.point(e))
        log("release", len(self.cur), "points,", len(self.strokes), "strokes")
        cur, self.cur = self.cur, None
        self.queue_draw()                   # lifted: the stroke is drawn once more, its end tapered (the one frame after the preview)
        self.on_change()
        if self.ui.pen_ink and self.ui.page == "neat":
            pi = self.ui.pen_ink
            GLib.timeout_add(1000, lambda: pi.lost(cur) and False)
            return True
        if self.ui.page == "neat":
            self.timer = GLib.timeout_add(SEE_PAUSE_MS if see_writing(self.ui) else NEAT_PAUSE_MS, self.paused)
            return True
        if along_page(self.ui):
            self.timer = GLib.timeout_add(ALONG_PAUSE_MS, self.paused)
            return True
        if see_writing(self.ui):
            self.timer = GLib.timeout_add(SEE_PAUSE_MS, self.paused)
            return True
        if redoing(self.ui):              # Write it again waits for Done (never the Write page's prompt)
            return True
        p = self.ui.writer.prompt if self.ui.writer else None
        self.timer = GLib.timeout_add(PAUSE_MS.get(p.kind if p else "word", 1500), self.paused)
        return True

    def stop_timer(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None

    def paused(self):
        """a pause: submitted when the ink already fits the whole prompt, else it waits for
        more ink or Next"""
        self.timer = None
        if not self.strokes or self.cur is not None or redoing(self.ui):
            return False
        if self.ui.page == "neat":        # a pause on Write: the ink comes back as the strength says; with the
            if see_writing(self.ui):      # redraw on the mirror shows the text in the person's hand, the strip offers choices
                self.ui.see_read(self.payload())
            self.ui.neaten(self.payload())
            return False
        if along_page(self.ui):           # a pause in the write-along field: the preview shows what it read
            self.ui.along_read(self.payload())
            return False
        if see_writing(self.ui):          # a pause in See it in my hand: the text shows in the person's hand, the strip offers choices
            self.ui.see_read(self.payload())
            return False
        if self.ui.busy:                  # look again once the recognizer is free
            self.timer = GLib.timeout_add(500, self.paused)
            return False
        strokes, units, area = self.payload()
        n = len(self.strokes)
        p = self.ui.writer.prompt

        def fits(score):
            log("pause: fit", score)
            # still the same ink (Next clears it) to the same prompt (Redo brings one back)
            if score is not None and score >= 0.6 and len(self.strokes) == n and self.cur is None \
                    and self.ui.writer.prompt is p:
                self.submit()
        self.ui.probe(strokes, units, area, fits)
        return False

    def clear(self):
        self.stop_timer()
        self.strokes, self.cur = [], None
        if self.ui.page == "neat" and self.ui.pen_ink:
            self.ui.pen_ink.page = self.strokes
            self.ui.pen_ink.clear()
        if self.ui.page == "neat":
            self.ui.neat_cleared()
        if along_page(self.ui):
            self.ui.along_cleared()
            self.along_gen = self.ui.along_gen
        if see_writing(self.ui):
            self.ui.see_cleared()
            self.see_gen = self.ui.see_gen
        self.queue_draw()
        self.on_change()

    def payload(self):
        """the strokes with one width for every point (pressure, tilt only when every point
        has them), the units with the scale and the report rate, and the area"""
        strokes = LT.one_width(self.strokes)
        dts = [b[2] - a[2] for s in self.strokes for a, b in zip(s, s[1:]) if b[2] > a[2]]
        rate = round(1000 / statistics.median(dts)) if len(dts) >= 8 else 0
        units = "device:%s" % client.fmt(round(self.per_mm(), 4)) + (":%d" % rate if rate else "")
        a = self.get_allocation()
        rot = read_file(ROTATION_FILE)
        rot = int(rot) if rot in ("0", "90", "180", "270") else 0
        # the first guide line (guides(): 0.62 of a line from the top): where letters sit
        return strokes, units, (0, 0, a.width, a.height, LINE * self.z, rot, LINE * 0.62 * self.z)

    def per_mm(self):
        """logical px per mm of the screen the window is on (whatever its rotation)"""
        root = self.get_root()
        gs = root.get_surface() if root else None
        disp = Gdk.Display.get_default()
        mon = disp.get_monitor_at_surface(gs) if gs else None
        if not mon:
            mons = disp.get_monitors()
            mon = mons.get_item(0) if mons.get_n_items() else None
        if not mon:
            return 1.0
        g = mon.get_geometry()
        wmm, hmm = mon.get_width_mm(), mon.get_height_mm()
        if wmm <= 0 or hmm <= 0:
            return 1.0
        return math.sqrt(g.width * g.height / (wmm * hmm))

    def submit(self):
        """Next: the next prompt and an empty page at once; the ink goes to the recognizer,
        whose result shows at the top with the ink (the worker reads one call after the other)"""
        wr = self.ui.writer
        if not self.strokes or self.cur is not None or not wr or not wr.prompt:
            return
        self.stop_timer()
        strokes, units, area = self.payload()
        p = wr.take()
        log("submit", len(strokes), "strokes", units)
        self.clear()
        self.ui.submit(strokes, units, area, p)

    def on_draw(self, w, cr):
        t = self.ui.theme
        a = self.get_allocation()
        z = self.z
        if letters_writing(self.ui):
            if not self.ui.lb["w"].grid:    # opened with the area's size unchanged: no size-allocate lays it out
                self.letters_sync()
            HM.letters_grid(cr, self.ui, a.width, a.height, z, self.inkstyle, self.per_mm())
            return True
        PT.fill(cr, 0, 0, a.width, a.height, t.paper)
        if z != 1:                          # the paper in design px, the ink in GTK px as written
            cr.save()
            cr.scale(z, z)
            area_frame(cr, self.ui, a.width / z, a.height / z)
            cr.restore()
        else:
            area_frame(cr, self.ui, a.width, a.height)
        cr.set_source_rgba(*PT.color(t.pen))
        cr.set_line_width(max(2.0, LINE * z / 110 * 1.5))
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        pending = self.ui.pen_ink.pending if self.ui.pen_ink and self.ui.page == "neat" else []
        view = neat_view(self.ui, self.strokes) + pending
        if self.inkstyle.paint(cr, view, self.per_mm(), PT.color(t.pen), live=self.cur, raw=self.strokes):
            return True                     # the person's pen choice (Settings > Pen), display only
        for s in view:
            cr.move_to(s[0][0], s[0][1])
            for p in s[1:]:
                cr.line_to(p[0], p[1])
            if len(s) == 1:
                cr.line_to(s[0][0] + 0.1, s[0][1])
            cr.stroke()
        return True


def area_frame(cr, ui, w, h):
    """the writing area's paper: in the character sheet framed by the sheet, on Neaten my
    writing a box, elsewhere the guides only"""
    k = ui.theme
    if sheet_writing(ui) and not pages.LAND[0]:
        pages.sheet_area(cr, k, w, h)
        cr.save()
        cr.rectangle(pages.SHEET_M + 20, 4, w - 2 * pages.SHEET_M - 40, h - 8)
        cr.clip()
        guides(cr, k, pages.SHEET_M + 24, 0, w - 2 * pages.SHEET_M - 48, h, LINE)
        cr.restore()
    elif ui.page == "neat" or sheet_writing(ui) or see_writing(ui):
        PAD_ = pages.PAD
        PT.box(cr, PAD_, 4, w - 2 * PAD_, h - 8, k["cardR"], bg=None, shadow="inset 0 0 0 1.5px " + k.ink)
        guides(cr, k, PAD_, 0, w - 2 * PAD_, h, LINE)
    else:
        guides(cr, k, 0, 0, w, h, LINE)


def redraw_lines(strokes, by_line, texts, first, ln):
    """[(line, x of its first ink, drift, text)]: where each read line was written: its left edge, and how far
    its baseline stood from the guide (the median of its strokes' bottoms), for redraw_paint"""
    out = []
    for k in sorted(texts):
        idx = by_line.get(k) or []
        if not idx:
            continue
        x0 = min(p[0] for i in idx for p in strokes[i])
        bots = sorted(max(p[1] for p in strokes[i]) for i in idx)
        dy = bots[len(bots) // 2] - (first + k * ln)
        d = LINE / ln                                  # (kept in design px: the mirror is drawn in them)
        out.append((k, x0 * d, max(-0.4 * ln, min(0.4 * ln, dy)) * d, texts[k]))
    return out


REDRAW_XH = 0.30                    # the x-height of the redrawn writing, in lines


def mirror_paint(cr, ui, w, h):
    """the mirror under the writing area: its paper in a frame, the reading redrawn in the person's hand with the
    lines of the area scaled to it, and its name softly in the corner (FR-008)"""
    k = ui.theme
    PAD_ = pages.PAD
    PT.fill(cr, 0, 0, w, h, k.paper)
    PT.box(cr, PAD_, 4, w - 2 * PAD_, h - 8, k["cardR"], bg=None, shadow="inset 0 0 0 1.5px " + k.ink)
    f = min(1.0, ui.mirror_k)
    guides(cr, k, PAD_, 0, w - 2 * PAD_, h, LINE * f)
    name = tr(W.GEN_NAME if ui.gen_chosen() else W.REDRAW_NAME)
    wait = ui.result_wait()
    if wait:
        PT.text(cr, wait, k["sub"], PAD_ + 16, 12, k.soft)
    elif ui.gen_chosen():
        gen_paint(ui, cr, w, h, LINE * f, LINE * 0.62 * f)
    else:
        redraw_paint(ui, cr, w, h, LINE * f, LINE * 0.62 * f)
    tw = PT.measure(cr, name, k["sub"])[0]
    PT.text(cr, name, k["sub"], w - PAD_ - tw - 16, 12, k.soft)


def result_pen(ui):
    """(the painter of the person's pen choice, design px per millimetre) for the result area: its strokes are drawn as
    the writing area draws the person's own (inkstyle.py; display only), or None without a pen choice"""
    ip = getattr(ui, "result_inkstyle", None)
    if ip is None:
        ip = ui.result_inkstyle = InkStyle()
    return (ip, getattr(ui, "design_ppm", 0.0)) if ip.active() else None


def gen_paint(ui, cr, w, h, ln, first):
    """the generator's ink in the result area, as far as it is due (genink.Ink): placed word after word, never moved"""
    ink = ui.gen_ink
    if ink is None:
        return
    proc = ui.gen_proc
    if proc is not None and proc.info is None and not proc.dead:
        return                                                  # (still starting: the layout needs the writer's word gap)
    placed = ui.see_lines                                       # where the person's own writing stood: the text begins there
    left0, line0 = (placed[0][1], placed[0][0]) if placed else (None, 0)
    if not ink.setup(w, h, ln, first, pages.PAD + 22, REDRAW_XH, left0, line0,
                     proc.info.get("gap") if proc is not None and proc.info else None):
        GLib.idle_add(lambda: (ui.gen_go(True), False)[1])      # the area is another size now: written again for it
        return
    ink.paint(cr, first, ln, h, PT.color(ui.theme.pen), pen=result_pen(ui))


def redraw_paint(ui, cr, w, h, ln, first):
    """the text in the person's hand into the writing area (w x h, lines ln apart, the first guide at first):
    each line where it was written, and with the strength moving it toward the guide and the left margin
    (FR-008); a text without lines (typed, or after a choice) wraps from the first guide. Nothing leaves the
    area (clipped to the paper)"""
    model = pages.preview_model(ui)
    text = ui.result_text()
    if not model or not text:
        return
    k, s = ui.theme, ui.redraw_strength()
    pad = pages.PAD + 22
    left, right = pad, w - pad
    cr.save()
    cr.rectangle(pages.PAD + 3, 6, w - 2 * pages.PAD - 6, h - 12)
    cr.clip()
    style, nib, pen = ui.font_style, ui.nib_value(), result_pen(ui)

    def width(t, xh):
        lay = fontview.layout(model, t.rstrip())
        return (lay[-1][2] + lay[-1][3]) * xh if lay else 0

    placed = ui.see_lines
    if placed and " ".join(t for _, _, _, t in placed) == text:
        for kk, x0, dy, t in placed:
            xh = REDRAW_XH * ln
            x = left + max(0, min(x0 - left, right - left - 40)) * (1 - s)
            while xh > 6 and width(t, xh) > right - x:
                xh *= 0.92
            pages.draw_hand(cr, k, model, t, x, first + kk * ln + dy * (ln / LINE) * (1 - s), xh, 10 ** 6, style=style, nib=nib, pen=pen)
    else:
        xh = REDRAW_XH * ln
        while True:
            lines, _ = pages.hand_lines(model, text, xh, right - left)
            if xh <= 0.15 * ln or first + (len(lines) - 1) * ln < h - 0.3 * ln:
                break
            xh *= 0.9
        for i, t in enumerate(lines):
            pages.draw_hand(cr, k, model, t.rstrip(), left, first + i * ln, xh, 10 ** 6, style=style, nib=nib, pen=pen)
    cr.restore()


def neat_view(ui, strokes):
    """the strokes as the page shows them: on Neaten my writing each neatened one in its
    neatened form (unless the original is shown), the ones written since as written"""
    shown = ui.pen_ink.shown if ui.pen_ink and ui.neat_strength < 1 else ui.neat_shown
    if ui.page != "neat" or ui.neat_orig or not shown:
        return strokes
    return [shown.get(i, s) for i, s in enumerate(strokes)]


class Moved:
    """tap targets of a part drawn elsewhere in the window"""

    def __init__(self, hits, dx, dy):
        self.hits, self.dx, self.dy = hits, dx, dy

    def add(self, x, y, w, h, fn):
        self.hits.add(x + self.dx, y + self.dy, w, h, fn)


class Shifted:
    """tap targets of a part drawn lower down in the same widget"""

    def __init__(self, hits, dy):
        self.hits, self.dy = hits, dy

    def add(self, x, y, w, h, fn):
        self.hits.add(x, y + self.dy, w, h, fn)


def writing(ui):
    """the pages with the writing area: Write (also Your best) and the introduction's Try one"""
    if ui.confirm or not ui.loaded:
        return False
    return (letters_writing(ui) or (ui.page == "write" and not ui.sets_open and not ui.lang_open) or (ui.page == "wizard" and ui.wstep == "w-try") or
            ui.page == "neat" or sheet_writing(ui) or along_page(ui) or see_writing(ui))


def letters_writing(ui):
    """My letters' writing pages (spec 011 FR-034): the grid of spaces is the writing area"""
    return bool(ui.page == "letters" and ui.lb and not ui.confirm and ui.loaded and ui.letters_view() == "write")


def see_writing(ui):
    """See it in my hand with the pen: a writing area (spec 011 FR-008), while the on-screen keyboard's
    field is not open and the person's font can show what is read"""
    return bool(ui.page == "neat" and ui.loaded and not ui.confirm and ui.hand_on())


def along_page(ui):
    """the font page, whose write-along field is a writing area between the preview and the rest
    (spec 003 FR-047)"""
    return bool(ui.page == "font" and ui.best == "font" and not ui.alpha and not ui.sheet and not ui.exporting and not ui.guest
                and ui.loaded and not ui.confirm)


def sheet_writing(ui):
    """the character sheet on Write more, or writing a sample again: a writing page inside
    the sheet"""
    return bool(ui.page == "font" and ui.best == "font" and ui.sheet and not ui.exporting and
                (redoing(ui) or (ui.sheet["seg"] == "write" and not pages.drilled(ui.sheet))))


def redoing(ui):
    """Write it again of a sample opened in the sheet (spec 003 FR-033)"""
    return bool(ui.sheet and ui.sheet.get("redo") and ui.sheet.get("open"))


def parts(ui):
    """the top and bottom painters of a writing page"""
    if letters_writing(ui):
        return HM.letters_top, HM.letters_bottom
    if ui.page == "wizard":
        return pages.try_top, pages.try_bottom
    if ui.page == "neat":
        return HM.write_top, HM.write_bottom
    if along_page(ui):
        return pages.along_top, pages.along_bottom
    if redoing(ui):
        return pages.sheet_redo_top, pages.sheet_redo_bottom
    if sheet_writing(ui):
        return pages.sheet_write_top, pages.sheet_write_bottom
    return pages.write_top, pages.write_bottom


RESERVE = 160          # room under the prompt for the last sample or the failed check
AREA_MIN = 200         # the writing area's least height: the parts around it are split in pages instead


def area_min(H):
    """the writing area's least height in a window H high: a third of it (spec 011 FR-006a, FR-006b), and AREA_MIN"""
    return max(AREA_MIN, int(math.ceil(H / 3.0)))


def _probe():
    return cairo.Context(cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None))


def top_height(ui, w, head=True):
    """the writing page's top: measured without the last sample, plus room for it, so the
    writing area keeps its place while readings come in"""
    top, _ = parts(ui)
    if sheet_writing(ui):           # the sheet makes room for a failed check while it shows
        return int(top(_probe(), ui, Hits(), w, head=head))
    wr = ui.writer
    sh = wr.shown if wr else None
    if wr:
        wr.shown = None
    try:
        h = int(top(_probe(), ui, Hits(), w, head=head))
    finally:
        if wr:
            wr.shown = sh
    return h + (RESERVE if ui.page == "write" else 0)


def bottom_height(ui, w, canvas=None, foot=True):
    if ui.page == "wizard":
        y = pages.try_bottom(_probe(), ui, Hits(), w, 2000, canvas, foot=False)
        return int(y) + 12 + (pages.WIZ_FOOT if foot else 0)
    return int(parts(ui)[1](_probe(), ui, Hits(), w, 200, canvas))


def side_width(w):
    return max(300, int(w * 0.34))


def part_heights(ui, W, th, bh, room, canvas, side=False):
    """the top's and the bottom's heights when they don't fit in room together (in the
    landscape column, side): one of them whole when the other can be split in what is left,
    else each split, its least and a share of the rest (paging.least)"""
    top, bottom = parts(ui)
    kw = {"foot": False} if side and ui.page == "wizard" else {}
    mt = int(math.ceil(PG.least(lambda c, hh: top(c, ui, hh, W, head=not side), th)))
    mb = int(math.ceil(PG.least(lambda c, hh: bottom(c, ui, hh, W, bh, canvas, **kw), bh)))
    if room - bh >= mt:
        return int(room - bh), bh
    if room - th >= mb:
        return th, int(room - th)
    extra = room - mt - mb
    if extra <= 0:
        return min(th, mt), min(bh, mb)
    t = mt + int(extra * (th - mt) / max(1, (th - mt) + (bh - mb)))
    return t, int(room - t)


def side_heights(ui, w, h, canvas):
    """the landscape column's top and bottom (w x h): the bottom at its height, the top above
    it; split when the two don't fit (part_heights)"""
    top, _ = parts(ui)
    bh = bottom_height(ui, w, canvas, foot=False)
    th = top(_probe(), ui, Hits(), w, head=False)
    rec = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
    top(cairo.Context(rec), ui, Hits(), w, head=False)
    _, iy, _, ih = rec.ink_extents()
    if th <= h - bh or iy + ih <= h - bh + PG.SLACK:      # (its ink fits: the room below it is the bottom's)
        return h - bh, bh
    return part_heights(ui, w, int(math.ceil(th)), bh, h, canvas, side=True)


MIRROR_SHARE = 0.58     # the writing area's share of the region it shares with the mirror


def mirror_min(H):
    """the mirror's least height in a window H high (spec 011 FR-006b, FR-008)"""
    return max(100, int(math.ceil(H / 8.0)))


def mirror_scale(ui, w, ah, mh):
    """how much smaller than the writing area's its lines are drawn in the mirror"""
    return min(1.0, mh / float(ah)) if ah else 1.0


def with_mirror(ui, lay, H):
    """the region the writing area has, shared with the result area (the redraw or the generator is on): two equal
    halves, the writing area above and the result below, each the size of the other, in one repaint (FR-008)"""
    if not see_writing(ui):
        ui.mirror_k = 1.0
        return lay
    x, y, w, h = lay["area"]
    ah = max(1, h // 2)
    lay = dict(lay)
    lay["area"] = (x, y, w, ah)
    lay["mirror"] = (x, y + ah, w, h - ah)
    ui.mirror_k = 1.0                   # (the lines of the result are the writing area's own)
    return lay


def layout(ui, W, H, canvas=None):
    """the parts of a writing page and the mirror (with_mirror)"""
    return with_mirror(ui, _layout(ui, W, H, canvas), H)


def _layout(ui, W, H, canvas=None):
    """where the parts of a writing page go: {name: (x, y, w, h)}. Portrait: the top, the
    writing area, the bottom. Landscape: the head across, a column beside the area, and
    the introduction's foot across"""
    if W > H * 1.1 and not letters_writing(ui):     # (the spaces of My letters take the width: its head stays on top)
        pages.LAND[0] = True
        hh = int(pages.write_head(_probe(), ui, Hits(), W))
        fh = pages.WIZ_FOOT if ui.page == "wizard" else 0
        sw = side_width(W) if not sheet_writing(ui) else max(420, int(W * 0.46))
        out = {"head": (0, 0, W, hh), "side": (0, hh, sw, H - hh - fh), "area": (sw, hh, W - sw, H - hh - fh)}
        if fh:
            out["foot"] = (0, H - fh, W, fh)
        return out
    pages.LAND[0] = False
    th, bh = top_height(ui, W), bottom_height(ui, W, canvas)
    room = H - (2 * mirror_min(H) if see_writing(ui) else area_min(H))      # (with the result area: two halves, each at least a mirror's least)
    if th + bh > room:                  # the writing area keeps its least at any size: the parts are split (pages.paged)
        th, bh = part_heights(ui, W, th, bh, room, canvas)
    return {"top": (0, 0, W, th), "area": (0, th, W, H - th - bh), "bottom": (0, H - bh, W, bh)}


def paint_part(name, cr, ui, hits, w, h, canvas):
    """one part of a writing page, at its own origin"""
    top, bottom = parts(ui)
    k = ui.theme
    PT.fill(cr, 0, 0, w, h, k.paper)
    if name == "head":
        pages.write_head(cr, ui, hits, w)
    elif name == "top":
        pages.LAND[0] = False
        pages.paged(cr, ui, hits, w, h, "top", lambda c, hh: top(c, ui, hh, w))
    elif name == "bottom":
        pages.paged(cr, ui, hits, w, h, "bottom", lambda c, hh: bottom(c, ui, hh, w, h, canvas))
    elif name == "mirror":
        mirror_paint(cr, ui, w, h)
    elif name == "foot":
        cr.save()
        cr.translate(0, -(2000 - h))
        pages.wizard_foot(cr, ui, Shifted(hits, -(2000 - h)), w, 2000)
        cr.restore()
    elif name == "side":
        pages.LAND[0] = True
        PT.fill(cr, w - 1.5, 0, 1.5, h, k.ink)
        th, bh = side_heights(ui, w - 2, h, canvas)
        pages.paged(cr, ui, hits, w - 2, th, "top", lambda c, hh: top(c, ui, hh, w - 2, head=False))
        cr.save()
        cr.translate(0, h - bh)
        if ui.page == "wizard":
            pages.paged(cr, ui, Shifted(hits, h - bh), w - 2, bh, "bottom",
                        lambda c, hh: bottom(c, ui, hh, w - 2, bh, canvas, foot=False))
        else:
            pages.paged(cr, ui, Shifted(hits, h - bh), w - 2, bh, "bottom", lambda c, hh: bottom(c, ui, hh, w - 2, bh, canvas))
        cr.restore()


def gtk_rect(r, z):
    """a part's design px rect (x, y, w, h) in GTK px: its edges rounded, so parts still meet"""
    x0, y0 = int(math.floor(r[0] * z + 0.5)), int(math.floor(r[1] * z + 0.5))
    x1, y1 = int(math.floor((r[0] + r[2]) * z + 0.5)), int(math.floor((r[1] + r[3]) * z + 0.5))
    return (x0, y0, x1 - x0, y1 - y0)


def first_size():
    """The window's size before sway has configured it: the output's logical size (the compositor's
    configure wins as soon as it arrives), the design size W0 x H0 only with no monitor known.
    A fixed design size here made the first frame the wrong size on any output not at scale 2."""
    try:
        mons = Gdk.Display.get_default().get_monitors()
        g = mons.get_item(0).get_geometry()
        if g.width > 0 and g.height > 0:
            return g.width, g.height
    except Exception:
        pass
    return W0, H0


class Place(Gtk.Widget):
    """the writing page's parts, each at a rectangle given to it (GTK 3's Gtk.Layout): unlike Gtk.Fixed it asks no
    size of its own, so the window can turn to a smaller one; on_resize(w, h) is told when its size changes"""

    def __init__(self):
        super().__init__()
        self.kids, self.rects, self.on_resize, self.size = [], {}, lambda w, h: None, (0, 0)

    def put(self, child, x=0, y=0):
        child.set_parent(self)
        self.kids.append(child)
        self.rects[child] = [x, y, -1, -1]

    def move(self, child, x, y):
        self.rects[child][:2] = [x, y]
        self.queue_allocate()

    def set_rect(self, child, x, y, w, h):
        self.rects[child] = [x, y, w, h]
        child.set_size_request(w, h)
        self.queue_allocate()

    def do_measure(self, orientation, for_size):
        return 0, 0, -1, -1

    def do_size_allocate(self, width, height, baseline):
        for c in self.kids:
            x, y, w, h = self.rects[c]
            if not c.get_visible():
                continue
            if w < 0:
                w, h = c.get_size_request()
                w, h = max(w, 0), max(h, 0)
            c.allocate(max(w, 1), max(h, 1), -1, Gsk_translate(x, y))
        if (width, height) != self.size:
            self.size = (width, height)
            self.on_resize(width, height)

    def do_dispose(self):
        for c in self.kids:
            c.unparent()
        self.kids = []
        Gtk.Widget.do_dispose(self)


def Gsk_translate(x, y):
    from gi.repository import Graphene, Gsk
    return Gsk.Transform().translate(Graphene.Point().init(x, y))


class Window(Gtk.ApplicationWindow):
    """a writing page is its parts (layout()) around the writing area, each its own widget;
    every other page is one self-drawn widget"""

    PARTS = ("head", "top", "side", "bottom", "foot", "mirror")

    def __init__(self, app, ui):
        super().__init__(application=app, title=tr("Handwriting"))
        self.ui = ui
        ui.redraw_parts = self.redraw_parts
        ui.redraw_mirror = self.redraw_mirror
        self.set_default_size(*first_size())
        self.stack = Gtk.Stack()
        overlay = Gtk.Overlay()
        overlay.set_child(self.stack)
        self.set_child(overlay)
        # the font's name is typed here, over the field the rename dialog draws (the
        # on-screen keyboard comes up for it)
        self.entry = Gtk.Entry(has_frame=False, max_length=40, halign=Gtk.Align.START, valign=Gtk.Align.START,
                               visible=False)
        self.entry.connect("activate", lambda e: ui.export_named())
        overlay.add_overlay(self.entry)
        ui.entry_text = self.entry.get_text
        # a writer's name: a private field (spec 002 FR-014, shell spec 006 FR-007). GTK 3 has no
        # private hint either; the password purpose is one (the keyboard suggests and learns nothing,
        # and offers no handwriting), with the text shown
        self.name_entry = Gtk.Entry(has_frame=False, max_length=WR.MAX_NAME + 20, halign=Gtk.Align.START,
                                    valign=Gtk.Align.START, visible=False, visibility=True,
                                    input_purpose=Gtk.InputPurpose.PASSWORD,
                                    input_hints=Gtk.InputHints.NO_SPELLCHECK | Gtk.InputHints.NO_EMOJI)
        self.name_entry.connect("activate", lambda e: ui.use_writer_name())
        self.name_entry.connect("changed", lambda e: ui.name_changed(e.get_text()))
        overlay.add_overlay(self.name_entry)
        ui.name_text = self.name_entry.get_text
        self.canvas = Canvas(ui, lambda: [self.panels[n].queue_draw() for n in ("bottom", "side")])
        self.fixed = Place()                  # asks no size of its own: the window can turn
        self.panels = {}
        self.z, self.mm, self.at = 1.0, 0.0, None   # design px per GTK px, mm per design px, the display drawn on
        self.text = S.read_text_size()
        for n in self.PARTS:
            p = Panel(lambda cr, hits, w, h, n=n: paint_part(n, cr, ui, hits, w, h, self.canvas), self.pre)
            p.touched = ui.touched
            self.panels[n] = p
            self.fixed.put(p, 0, 0)
        self.fixed.put(self.canvas, 0, 0)
        self.full = Panel(lambda cr, hits, w, h: pages.paint_full(cr, ui, hits, w, h), self.pre)
        self.full.touched = ui.touched
        self.stack.add_named(self.fixed, "write")
        self.stack.add_named(self.full, "full")
        self.geom = None
        self.fixed.on_resize = lambda w, h: GLib.idle_add(self.fit)
        self.stack.connect("notify::visible-child", lambda *a: GLib.idle_add(self.fit))
        self.full.connect("resize", lambda w, W, H: GLib.idle_add(self.fit))
        ui.on_switch = self.canvas.clear
        ui.payload = self.canvas.payload
        # See it in my hand: the text is typed or pasted into this field, over the box the page draws
        self.see_entry = Gtk.Entry(has_frame=False, max_length=400, halign=Gtk.Align.START, valign=Gtk.Align.START,
                                   visible=False)
        self.see_entry.connect("changed", lambda e: ui.see_changed(e.get_text()))
        overlay.add_overlay(self.see_entry)
        ui.text_of = self.see_entry.get_text

    def place(self):
        """(z, mm) for the display the window is on: z = F / N (F: the session's factor for
        it, N: GTK's whole scale; 1 while the two do not belong together), mm: the
        millimetres of a design px (0: unknown); a change lays the page out again"""
        n = self.scale()
        gw = self.get_surface()
        f, dens = output_factor(gw, n)
        if abs(f - n) > SCALE_TOL:          # the session's factor and GTK's scale do not belong together
            f, dens = float(n), 0.0
        z, mm = f / n, S.mm_per_px(f, dens)
        if (z, mm) != (self.z, self.mm):
            self.z, self.mm, self.geom = z, mm, None
            ui = self.ui
            ui.design_ppm = (1.0 / mm) if mm else 0.0      # (the result area is drawn in design px)
            self.canvas.z, self.canvas.mm = z, mm
            self.canvas.letters_sync()
            return True
        return False

    def scale(self):
        """GTK's scale of the window's surface (fractional), 1 before it has one"""
        gs = self.get_surface()
        if gs is None:
            return 1.0
        return gs.get_scale() if hasattr(gs, "get_scale") else float(gs.get_scale_factor())

    def pre(self):
        """before a part draws: the size metrics, and a look whether the window moved to
        another display -> z"""
        S.set_voice_metrics(voices.voice(self.ui.theme.name), self.mm, self.text / 100.0)
        gw = self.get_surface()
        disp = Gdk.Display.get_default()
        mon = disp and gw and disp.get_monitor_at_surface(gw)
        if mon != self.at:
            self.at = mon
            GLib.idle_add(self.replace)
        return self.z

    def replace(self):
        """the factor, the text size and the person's font again: drawn again when they changed"""
        t = S.read_text_size()
        if self.place() or t != self.text or S.read_font() != S.font_choice():
            self.text = t
            self.geom = None
            self.redraw()
        return False

    def watch(self):
        """the session's output-scale and the text size: a change is read again"""
        self.mons = []
        for path in (S.output_scale_path(), S.text_size_path(), S.font_path()):
            if path:
                m = Gio.File.new_for_path(path).monitor_file(Gio.FileMonitorFlags.NONE, None)
                m.connect("changed", lambda *a: self.replace())
                self.mons.append(m)

    def fit(self):
        """the writing page's parts placed for the window; only while the area is empty (or
        the window turned), so ink never moves under the pen. The page lays out in design
        px; the parts are placed in GTK px"""
        a = Alloc(self.stack.get_width(), self.stack.get_height())
        if a.width <= 1 or not writing(self.ui):
            return False
        land = a.width > a.height * 1.1
        mirror = see_writing(self.ui)
        # with ink on the area only a turn or the mirror coming or going re-places the parts: the mirror
        # takes its room from the area's bottom, the area keeps its place, so the ink does not move (FR-008)
        if self.canvas.strokes and self.geom and self.geom[0] == (land, mirror):
            return False
        z = self.z
        S.set_voice_metrics(voices.voice(self.ui.theme.name), self.mm, self.text / 100.0)
        lay = layout(self.ui, a.width / z, a.height / z, self.canvas) if z != 1 else layout(self.ui, a.width, a.height, self.canvas)
        if z != 1:
            lay = {k: gtk_rect(v, z) for k, v in lay.items()}
        geom = ((land, mirror), a.width, a.height, tuple(sorted(lay.items())))
        if geom == self.geom:
            return False
        self.geom = geom
        for n, p in self.panels.items():
            if n in lay:
                x, y, w, h = lay[n]
                self.fixed.set_rect(p, x, y, w, h)
                p.set_visible(True)
            else:
                p.set_visible(False)
        x, y, w, h = lay["area"]
        self.fixed.set_rect(self.canvas, x, y, w, h)
        return False

    def redraw(self):
        w = writing(self.ui)
        self.stack.set_visible_child_name("write" if w else "full")
        if w:
            self.fit()
        for p in list(self.panels.values()) + [self.full, self.canvas]:
            p.queue_draw()
        self.canvas.pen_sync()
        self.place_entry()

    def redraw_parts(self):
        """the writing page's parts without the area (UI.redraw_results); any other page whole"""
        if not writing(self.ui) or self.stack.get_visible_child_name() != "write":
            return self.redraw()
        self.fit()
        for p in self.panels.values():
            p.queue_draw()
        self.place_entry()

    def redraw_mirror(self):
        """the result area alone (the generator's ink arriving): not the pen's area, not the other parts"""
        p = self.panels.get("mirror")
        if p is None or not writing(self.ui) or self.stack.get_visible_child_name() != "write":
            return self.redraw()
        p.queue_draw()

    def place_see(self):
        ui = self.ui
        if ui.page != "see" or not ui.loaded or not ui.see_typing or see_writing(ui):
            if self.see_entry.get_visible():     # the keyboard goes with the field
                self.see_entry.set_visible(False)
                self.set_focus(None)
            return
        a = Alloc(self.stack.get_width(), self.stack.get_height())
        if a.width <= 1:
            return
        ui.see_rect = None
        z = self.z
        pages.paint_full(_probe(), ui, Hits(), a.width / z, a.height / z)
        if not ui.see_rect:
            return
        x, y, w, h = (int(v * z) for v in ui.see_rect)
        self.see_entry.set_margin_start(x + 14)
        self.see_entry.set_margin_top(y + 4)
        self.see_entry.set_size_request(w - 28, h - 8)
        if not self.see_entry.get_visible():
            self.see_entry.set_text(ui.see_text)
            self.see_entry.set_visible(True)
            self.see_entry.grab_focus()

    def place_entry(self):
        self.place_name()
        self.place_see()
        ui = self.ui
        if not ui.exporting:
            self.entry.set_visible(False)
            return
        a = Alloc(self.stack.get_width(), self.stack.get_height())
        if a.width <= 1:
            return
        ui.export_rect = None
        z = self.z
        pages.paint_full(_probe(), ui, Hits(), a.width / z, a.height / z)
        if not ui.export_rect:
            return
        x, y, w, h = (int(v * z) for v in ui.export_rect)
        self.entry.set_margin_start(x)
        self.entry.set_margin_top(y)
        self.entry.set_size_request(w, h)
        if not self.entry.get_visible():
            self.entry.set_text(ui.exporting["text"])
            self.entry.set_visible(True)
            self.entry.grab_focus()


    def place_name(self):
        """the private field over the name dialog's box; emptied once the dialog closes"""
        ui = self.ui
        if not ui.naming:
            if self.name_entry.get_visible():
                self.name_entry.set_visible(False)
                self.name_entry.set_text("")
            return
        a = Alloc(self.stack.get_width(), self.stack.get_height())
        if a.width <= 1:
            return
        ui.name_rect = None
        z = self.z
        pages.paint_full(_probe(), ui, Hits(), a.width / z, a.height / z)
        if not ui.name_rect:
            return
        x, y, w, h = (int(v * z) for v in ui.name_rect)
        self.name_entry.set_margin_start(x)
        self.name_entry.set_margin_top(y)
        self.name_entry.set_size_request(w, h)
        if not self.name_entry.get_visible():
            self.name_entry.set_text(ui.naming["text"])
            self.name_entry.set_visible(True)
            self.name_entry.grab_focus()


class App(Gtk.Application):
    """one window (spec 002 FR-015): the application id makes the app single instance, so
    opening it again while it runs shows the window as it is; a session switch happens inside
    it, and each start begins in the owner's session"""

    def __init__(self):
        super().__init__(application_id=APP_ID)
        self.win = None

    def do_activate(self):
        if not self.win:
            self.ui = UI(lambda: self.win and self.win.redraw())
            self.win = Window(self, self.ui)
            self.win.present()
            self.win.place()
            self.win.redraw()
            self.win.areas = INK.Areas(self.win)       # the pen draws on the writing area (spec 013 FR-003)
            self.win.areas.add(self.win.canvas)
            self.win.hints = CT.Hints(self.win)        # what a repaint is (FR-004)
            self.watch_theme()
            self.win.watch()
            GLib.timeout_add_seconds(30, self.ui.tick)      # adapting by itself while charging and idle (FR-028)
        self.win.present()

    def do_shutdown(self):
        if self.win:
            self.ui.letters_leave()         # the spaces of My letters are kept before the app ends
            if self.ui.work and not self.ui.work.drain(60):
                print("glassine-handwriting-samples: exit before the last samples were kept", file=sys.stderr, flush=True)
            self.ui.gen_close()
            self.ui.rec.close()
            self.ui.owner.rec.close()
        Gtk.Application.do_shutdown(self)

    def watch_theme(self):
        self.mon = Gio.File.new_for_path(THEME_FILE).monitor_file(Gio.FileMonitorFlags.NONE, None)

        def changed(*a):
            name = read_file(THEME_FILE)
            if name and name != self.ui.theme.name:
                self.ui.theme = Look(name)
                self.win.sizes = None
                self.win.redraw()
                self.win.canvas.queue_draw()
        self.mon.connect("changed", changed)


# ---------------------------------------------------------------- the design's screens, drawn


SCREENS = ("wizard.welcome", "wizard.try", "wizard.try-done", "wizard.samples", "wizard.learning", "wizard.donate",
           "wizard.licence", "wizard.ready", "write.prompt", "write.ink", "write.kept", "write.check", "write.sentence",
           "write.sets", "samples.list", "samples.detail", "samples.delete", "coverage", "learn.few", "learn.waiting",
           "learn.running", "learn.better", "learn.kept", "best.write", "best.quick", "best.careful",
           "best.pick", "best.spot", "best.spot-char", "best.spot-sentence", "best.spot-result", "best.spot-none",
           "best.spot-unused", "gen.ready", "gen.run", "gen.wait", "gen.off", "gen.limit", "gen.limit-space", "gen.few",
           "gen.none", "gen.list", "gen.remove", "gen.remove-all", "font.none", "font.learning", "font.current", "font.installed", "font.outdated",
           "font.rename", "font.relearn", "font.style-calligraphy", "font.style-brush", "font.along",
           "alphabet.lower", "alphabet.german", "alphabet.punct", "alphabet.more", "char.versions", "char.samples", "char.write", "char.pick", "char.missing",
           "char.sample", "char.redo", "char.delete", "char.version-samples",
           "neat.write", "neat.original", "neat.unlearned", "donate.off", "donate.licence", "donate.earlier", "donate.on", "donate.saved",
           "others.list", "others.empty", "others.add", "others.rename", "others.taken", "others.long", "others.remove",
           "others.remove-plain", "others.done", "others.done-kept", "guest.hello", "guest.try", "guest.share", "guest.age",
           "guest.age-ticked", "guest.licence", "guest.write", "guest.best", "guest.sets", "guest.samples",
           "guest.contribute-off", "guest.contribute", "guest.saved")
# the language of the prompts (FR-027): the page, German written where no recognizer reads it, what Learn and
# Coverage say then (not on a board: Learn and Coverage follow the closest, the other pages)
SCREENS += ("write.language", "write.german", "guest.german", "learn.german", "coverage.german")
# Learn › Models (spec 006): nothing installed, one in use, one refused
SCREENS += ("models.none", "models.installed", "models.refused")
# the warm app (spec 011): home in its states, the workshop, the plays' pages
# (three of them join the size and split sweeps over SCREENS, which already take most of CI's time;
# every one of them is drawn in all four voices and turned by tests/test_warm.py)
SCREENS += ("home.need", "workshop.entry", "play.unsure")
WARM_SCREENS = ("home.first", "home.quiet", "home.need", "home.note-recognizer", "home.note-letters", "home.guest",
                "workshop.entry", "letters.write", "letters.write-some", "letters.again", "letters.all-some",
                "letters.all", "letters.all-some.german", "letters.write-some.german", "see.hand", "see.gen", "play.neat", "play.unsure",
                "play.something", "play.verse")
# a guest's screens are the owner's pages in that writer's session (made-up names, no one's)
GUEST_SCREENS = {"hello": "wizard.hello", "try": "wizard.try", "share": "wizard.donate", "age": "wizard.age",
                 "age-ticked": "wizard.age", "licence": "wizard.licence", "write": "write.prompt", "best": "best.write",
                 "sets": "write.sets", "german": "write.german", "samples": "samples.list", "contribute-off": "donate.off",
                 "contribute": "donate.on", "saved": "donate.saved", "neat": "play.unsure"}
DEMO_WRITERS = (("00000000000000a1", "Guest writer", 48, 12, True), ("00000000000000a2", "Second writer", 9, 0, False),
                ("00000000000000a3", "Book club guest", 0, 0, False))
DEMO_WORDS = ["quiet", "Jackdaws love my big sphinx of quartz.", "jump", "Q", "7:30", "o’clock", "garden", "bright",
              "yellow", "Thursday", "minimum", "fifty"]


def demo_ink(text, seed=1, x0=0.0):
    """made-up handwriting for the drawn screens: a loop per letter (no one's real writing)"""
    rnd = random.Random(seed)
    strokes, spans, x = [], [], x0
    for ch in text:
        if ch == " ":
            spans.append([])
            x += 18
            continue
        tall = ch.isupper() or ch in "bdfhklt0123456789"
        h = 34 if tall else 20
        pts = []
        for i in range(19):
            a = i / 18 * 2 * math.pi
            pts.append((x + 9 + 8 * math.sin(a) + rnd.uniform(-.6, .6), 40 - h / 2 - h / 2 * math.cos(a) +
                        rnd.uniform(-.6, .6), 10 * i))
        spans.append([len(strokes)])
        strokes.append(pts)
        x += 20 + rnd.uniform(-2, 2)
    return strokes, spans


def demo_letter(c, rnd, pm, size=1.0, skew=0.0):
    """a made-up letter (a loop, not anyone's writing) as strokes of (x, y) in mm, y from the baseline, up negative"""
    tall = c.isupper() or c in "bdfhklt0123456789" or not c.isalnum() and c in "()/&@%€!?"
    mark = c in ".,;:-–“”„’"
    h = (3.0 if c in ".,’“”„" else 8.0 if mark else 20.0 if tall else 12.0) * size
    w = max(2.0, h * (0.5 if c.isalnum() else 0.35))
    low = 0.35 * h if c in "gjpqy,;" else 0.0
    out = []
    pts = []
    for i in range(19):
        a = i / 18 * 2 * math.pi
        x = w / 2 + w / 2 * math.sin(a) + rnd.uniform(-.25, .25)
        y = -h / 2 - h / 2 * math.cos(a) + low + rnd.uniform(-.25, .25)
        pts.append((x - y * math.tan(math.radians(skew)) * -1, y))
    out.append(pts)
    if c in "ij!?:;=äöüÄÖÜ%\"":
        out.append([(w / 2 - 1, -h - 3), (w / 2 + 1, -h - 3.2)])
    return out


def demo_letters(ui, sub, now):
    """My letters' screens from made-up letters: the writing pages with nothing written or some, a letter marked to write again,
    the overview filling up and full (spec 011 Scenario 4)"""
    ui.page = ui.tab = "letters"
    ui.prompts_root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts")
    ui.lang_list = ["en", "de"]
    ui.letters_open()
    lb = ui.lb
    w = lb["w"]
    n = {"write": 0, "write-some": 7, "again": 12, "all-some": 42, "all": len(w.chars)}[sub]
    ui.samples = []
    for i, c in enumerate(w.chars[:n]):
        for j in range(3):
            ui.samples.append(("%016x" % (i * 8 + j), now - 3600 + i, c))
    lb["fresh"] = True
    lb["view"] = "write" if sub in ("write", "write-some", "again") else "all"
    lb["was_full"] = False
    odd = {"g": (1.4, 0.0), "k": (1.0, -24.0)}
    rnd = random.Random(5)
    for c in w.chars[:n]:
        size, skew = odd.get(c, (1.0, 0.0))
        lb["glyphs"][c] = ("demo", demo_letter(c, rnd, 1, size, skew))
    if sub == "again":
        w.show("g", mark=True)
    elif sub == "all-some":
        lb["opened"] = False
    lb["demo_n"] = n
    lb["demo_odd"] = odd


def demo_fill_spaces(ui, pm):
    """the written spaces of a made-up page: three versions of the letter side by side on the baseline"""
    lb = ui.lb
    w = lb["w"]
    g = w.grid
    if not g or "demo_n" not in lb:
        return
    rnd = random.Random(9)
    pm = LT.px_per_mm(pm)
    for c in w.page_chars():
        sp = w.book.space(c)
        if c not in w.chars[:lb["demo_n"]] or sp.strokes:
            continue
        size, skew = lb["demo_odd"].get(c, (1.0, 0.0))
        sp.ids = ["demo"] * 3
        by = LT.baseline(g.ch)
        for v in range(3):
            ox = g.cw * (v * 2 + 1) / 6
            for st in demo_letter(c, rnd, pm, size, skew):
                sp.strokes.append([(ox - 4 * pm + x * pm, by + y * pm) for x, y in st])
        sp.key = LT.ink_key(sp.strokes)
        sp.loaded = True


def demo_font(installed, state="current"):
    """a made-up letter model (loops, as demo_ink draws them; no one's real writing) with the
    letters a person who wrote a few words with care has, and its status; t written three
    ways (the favourite, another, one left out), Q with one sample"""
    rnd = random.Random(4)
    chars = {}
    few = {"q": 2, "x": 1, "z": 0, "F": 2, "G": 1, "J": 0, "K": 1, "Q": 1, "U": 2, "V": 0, "X": 0, "Y": 1, "Z": 0,
           "7": 2, "8": 1, "ü": 1, "Ä": 0, "Ö": 0, "Ü": 0}
    for c in fontview.TARGET + fontview.GERMAN:
        n = few.get(c, 24 if c == "t" else 5)
        tall = c.isupper() or c in "bdfhklt0123456789"
        vs = []
        for v in range(3 if n >= 3 else 0):
            pts = [[0.3 + 0.28 * math.sin(i / 18 * 2 * math.pi) + rnd.uniform(-.01, .01),
                    (1.5 if tall else 1.0) * (0.5 - 0.5 * math.cos(i / 18 * 2 * math.pi)) + rnd.uniform(-.01, .01)]
                   for i in range(19)]
            k = (13, 6, 3)[v] if c == "t" else 2
            # made-up pressure and speed along the stroke (Brush, FR-006): pressed harder on its
            # way down, quicker on its way up
            q = [i / 15 for i in range(16)]
            vs.append({"width": 0.6, "weight": 1, "members": 2, "use": k, "strokes": [pts],
                       "ids": ["%016x" % (100 * (v + 1) + j) for j in range(k)],
                       "pressure": [[round(0.75 + 0.55 * math.sin(math.pi * u) + rnd.uniform(-.05, .05), 3) for u in q]],
                       "speed": [[round(1.0 + 0.5 * math.cos(math.pi * u), 3) for u in q]]})
        d = {"char": c, "samples": n, "covered": n >= 3, "variants": vs}
        if c == "t":
            vs[0]["favourite"] = True
            vs[1]["strokes"] = [vs[1]["strokes"][0][:10], vs[1]["strokes"][0][9:]]
            vs[1]["pressure"] = vs[1]["speed"] = [[1.0] * 16, [1.0] * 16]
            vs[2]["left_out"] = True
            d["slots"] = [0, 1, 0, 0, 1, 0, 0, 1, 0, 0]
        chars[c] = d
    model = {"head": {}, "metrics": {"cap_height": 1.5, "ascender": 1.6, "descender": -0.5, "slant": 0.1,
                                     "letter_spacing": 0.2, "word_spacing": 0.9, "ink_width": 0.08}, "chars": chars}
    counts = {c: (d["samples"], len(d["variants"])) for c, d in chars.items()}
    fresh = state == "fresh"            # no sample yet: Autograph is the base alone
    status = {"state": "current" if fresh else state, "covered": 0 if fresh else sum(1 for d in chars.values() if d["covered"]),
              "samples": 0 if fresh else 160, "chars": {} if fresh else counts,
              "font": (fontview.NAME, 1 if fresh else 3) if installed else None, "font_same": True}
    if installed:
        status["font_nib"] = fontview.NIB
    if fresh:
        model = None
    # the preview's model: the letters over a made-up base (plain loops, no one's writing)
    view = fontview.font_view(model) if model else None
    base = {}
    for c in fontview.FALLBACK + "àâçéèêëîïñôùû":
        d = (view or {}).get("chars", {}).get(c) or {}
        if d.get("covered") and d.get("variants"):
            continue
        tall = c.isupper() or c in "bdfhklt0123456789"
        pts = [[0.25 + 0.22 * math.sin(i / 18 * 2 * math.pi), (1.4 if tall else 0.9) * (0.5 - 0.5 * math.cos(i / 18 * 2 * math.pi))]
               for i in range(19)] if c.isalnum() else [[0.05, 0.0], [0.04, -0.15]]
        base[c] = {"width": 0.5 if c.isalnum() else 0.1, "strokes": [pts]}
    preview = dict(view or {"head": {}, "metrics": model["metrics"] if model else
                            {"cap_height": 1.4, "ascender": 1.5, "descender": -0.5, "letter_spacing": 0.2,
                             "word_spacing": 0.9, "ink_width": 0.08}, "chars": {}}, base=base)
    preview.pop("_view", None)
    return {"status": status, "model": model, "preview": preview}


# t's samples as the design's boards have them: version A 13, B 6, C 3, two that can't be used
DEMO_OCC = (("t", 0, "usable", 0), ("that", 0, "usable", 0), ("water", 2, "usable", 1),
            ("little", 2, "joined-after", -1), ("start", 1, "usable", 0), ("tea", 0, "usable", 1),
            ("not", 2, "usable", 0), ("it", 1, "usable", 2), ("after", 2, "usable", 0), ("t", 0, "usable", 1),
            ("street", 1, "unread", -1), ("out", 2, "usable", 0), ("time", 0, "usable", 0), ("but", 2, "usable", 1),
            ("best", 3, "usable", 0), ("hot", 2, "usable", 2), ("into", 2, "usable", 0), ("ten", 0, "usable", 1),
            ("tree", 0, "usable", 0), ("sit", 2, "usable", 0), ("its", 1, "usable", 1), ("left", 3, "usable", 0),
            ("cat", 2, "usable", 2), ("top", 0, "usable", 0))
DEMO_READ = {"little": "litle", "street": "stveet"}


def demo_spot(ui, sub):
    """Which one did you write?: made-up inks of a made-up set (no one's real writing)"""
    import datetime
    text = {"spot-char": ("g", "char"), "spot-sentence": ("pack my box with five dozen jugs", "sentence")}.get(
        sub, ("quiet", "word"))
    clean = lambda ink: [[(p[0], p[1]) for p in st] for st in ink]
    s = {"id": "0" * 32, "name": "Garden pairs", "generator": "2", "made": datetime.datetime(2026, 11, 29),
         "made_text": "2026-11-29", "pairs": [], "skipped": {}, "path": os.devnull}
    items = [{"pair": "p%d" % i, "kind": text[1], "own_left": bool(i % 2), "left": clean(demo_ink(text[0], 3 + i)[0]),
              "right": clean(demo_ink(text[0], 11 + i)[0])} for i in range(12)]
    rd = SP.Round(s, items, os.devnull)
    if sub == "spot-none" or sub == "spot-unused":
        ui.spot = {"phase": "none", "found": sub == "spot-unused", "unused": [] if sub == "spot-none" else [
            {"label": "Autumn pairs", "reason": SP.NEWER}, {"label": "Test pairs", "reason": SP.HELD_BACK},
            {"label": "Short pairs", "reason": SP.small(4)}]}
        return
    if sub == "spot-result":
        def rec(kind, own, choice, first=True):
            return ({"set": s["id"], "pair": "x", "kind": kind, "own": own, "choice": choice, "day": "2026-12-01"}, first)
        made = ([rec("char", "left", "left")] * 3 + [rec("char", "left", "right")] + [rec("word", "left", "left")] * 2 +
                [rec("word", "left", "right")] * 2 + [rec("sentence", "left", "left")] * 2 +
                [rec("sentence", "left", "right")] + [rec("char", "left", "cant")])
        rd.made = made
        tot = SP.tally([rec("char", "left", "left")] * 14 + [rec("char", "left", "right")] * 6 +
                       [rec("word", "left", "left")] * 9 + [rec("word", "left", "right")] * 9 +
                       [rec("sentence", "left", "left")] * 8 + [rec("sentence", "left", "right")] * 8 +
                       [rec("word", "left", "cant", False)] * 2 + [rec("word", "left", "cant")] * 3)
        ui.spot = {"phase": "result", "set": s, "round": rd, "counts": rd.counts(), "totals": tot}
        return
    rd.made = [None] * 2        # "3 of 12"
    ui.spot = {"phase": "round", "set": s, "round": rd}


def demo_gen(ui, sub):
    """Generated lines: the boards' made-up numbers and lines (no one's ink, nothing from a recognizer)"""
    spec = {"limit": (90, 71.4, 584, 291), "limit-space": (52, 200, 1311, 829)}.get(sub, (34, 38.4, 412, 188))
    minutes, mib, en, de = spec
    state = {"off": "off", "limit": "limit-time", "limit-space": "limit-space", "few": "waiting",
             "none": "no-generator"}.get(sub, "ready")
    now = time.localtime()
    last = time.mktime(now[:3] + (3, 12, 0, 0, 0, -1))
    st = {"state": state, "generator": ("missing" if sub == "none" else "usable", "0" * 16),
          "switch": "off" if sub == "off" else "on", "samples": (12, 20, 8) if sub == "few" else (60, 20, 0),
          "lines": (en + de, 3000, int(mib * 1048576)), "last": int(last), "rejected": 17,
          "time": (minutes * 60, 5400), "space": (int(mib * 1048576), 200 * 1048576), "stop": ("-", 0)}
    texts = [("The train left at seven and came back late", "en"), ("Please put the green book on the shelf", "en"),
             ("Wir treffen uns morgen am Bahnhof", "de"), ("A quiet garden in the early morning", "en"),
             ("Der Apfel fällt nicht weit vom Stamm", "de"), ("Pack my box with five dozen jugs", "en")]
    total = 0 if sub in ("few", "none") else en + de
    lines = []
    left = {"en": en - 3, "de": de - 2}     # the boards' six rows hold three English and two German of the first five
    pool = ["en"] * left["en"] + ["de"] * left["de"]
    pool = [pool[(i * 7) % len(pool)] for i in range(len(pool))] if pool and len(pool) % 7 else pool
    for i in range(total):                  # oldest first; the newest are the boards' rows, Today and Yesterday by turns
        k = total - 1 - i
        text, lang = texts[k % 6] if k < 5 else ("Line %d" % k, pool[k - 5] if k - 5 < len(pool) else "en")
        lines.append(("%016x" % i, lang, int(time.time()) - 3600 * (k % 2) * 30 - 60 * k, text))
    inks = {}
    for ln in lines[-6:]:
        ink, _ = demo_ink(ln[3], 3)
        inks[ln[0]] = [[(p[0] / 44.0, p[1] / 44.0) for p in st_] for st_ in ink]
    ui.page = ui.tab = "font"
    ui.best = "gen"
    ui.gen = {"phase": "list" if sub in ("list", "remove", "remove-all") else "page", "st": st, "lines": lines,
              "charging": sub != "wait", "inks": inks, "want": set(), "gp": 0}
    ui.gen_running = sub == "run"
    if sub in ("remove", "remove-all"):
        (ui.gen_ask_one(lines[-1][0]) if sub == "remove" else ui.gen_ask_all())


def demo_warm(ui, sec, sub, now):
    """the warm app's screens, from made-up data (spec 011): home in each state, the workshop, My letters, See it
    in my hand, the plays' sheets"""
    wm = ui.warm
    ui.font = demo_font(True, "fresh" if sub == "new" else "current")
    if sec == "home":
        ui.page = ui.tab = "home"
        if sub == "guest":
            ui.session = WR.Session(DEMO_WRITERS[0][0], DEMO_WRITERS[0][1], writer=False, state=flow.State(os.devnull))
            ui.home_open(rng=random.Random(3))
            return
        if sub == "first":
            ui.total_all, ui.samples = 0, []
            ui.home = {"greeting": tr(W.FIRST[0]), "invite": W.invitation(wm, now, first=True, rng=random.Random(2)),
                       "note": None}
            ui.font = demo_font(True, "fresh")
            return
        ui.home = {"greeting": tr(W.GREET[("morning", "again")][0]),
                   "invite": W.invitation(wm, now, rng=random.Random(1)), "note": None}
        if sub == "need":
            ui.home["invite"] = W.invitation(wm, now, weak=["q", "y"])
        elif sub == "note-recognizer":
            ui.home["note"] = W.Note("recognizer", W.NOTE_RECOGNIZER.format(gain=W.gain_phrase(0.182, 0.121)), time_=now)
        elif sub == "note-letters":
            ui.home["note"] = W.Note("letters", W.NOTE_LETTERS_NEW, "qyzJ", time_=now)
    elif sec == "workshop":
        ui.page = ui.tab = "workshop"
        wm.log = [W.Note("letters", W.NOTE_LETTERS_NEW, "qy", now - 86400).as_json(),
                  W.Note("recognizer", W.NOTE_RECOGNIZER.format(gain="about one letter in ten"), time_=now - 5 * 86400).as_json()]
    elif sec == "letters":
        demo_letters(ui, sub.replace(".german", ""), now)
    elif sec == "see":                           # the Write page with the redraw on
        ui.page, ui.tab = "neat", "font"
        ui.play = {"kind": "neat", "prompt": None}
        wm.write_step, wm.write_redraw = ("light" if sub == "light" else "medium"), True
        ui.see_hidden = 3
        ui.see_text = ui.see_base = "Meet me at the garden gate at ten, and bring the quiet zebra."
        if sub == "gen":
            wm.write_redraw, wm.write_gen = False, True
            ui.gen_info = {"ok": True, "why": ""}
            ui.gen_ink = GI.demo_ink(ui.see_text)
        elif sub == "typing":
            ui.page, ui.see_typing = "see", True
        elif sub == "strip":
            ui.see_base = ""
            ui.see_ink = "Meet me at the garden gate at neon"
            ui.see_text = "Meet me at the garden gate at neon"
            ui.see_lines = [(0, 170, -7, "Meet me at the garden"), (1, 250, 9, "gate at neon")]
            ui.see_round = {"text": ui.see_text, "choices": [AS.Choice("correct", "noon", "Meet me at the garden gate at noon"),
                                                               AS.Choice("correct", "at noon", "Meet me at the garden gate at noon"),
                                                               AS.Choice("predict", "and", ui.see_text + " and"),
                                                               AS.Choice("predict", "with", ui.see_text + " with")]}
            ui.neat_report = [(0, "Meet me at the garden", []), (1, "gate at neon", [(2, "neon")])]
            ui.neat_unsure = [{"line": 1, "text": "gate at neon", "words": ["neon"], "alts": ["gate at noon"]}]
    elif sec == "play":
        ui.page, ui.tab = "neat", "font"
        wm.write_step = "medium"
        ui.play = {"kind": "neat" if sub in ("neat", "unsure") else "something",
                   "prompt": ("copy", "Slow and steady wins the race.") if sub == "verse" else ("list", "Five names for a cat that does not exist.")}
        if sub in ("neat", "unsure"):
            ui.play["prompt"] = None
        ui.sheet_note = tr(W.LEARN_ONCE)
        ui.neat_text = "Call back about the train at ten"
        ui.neat_report = [(0, "Call back about the train at ten", [])]
        if sub == "unsure":
            ui.neat_report = [(0, "Call back about the", []), (1, "trairn at ten", [(0, "trairn")])]
            ui.neat_unsure = [{"line": 1, "text": "trairn at ten", "words": ["trairn"], "alts": ["train at ten", "trains at ten"]}]


def demo(screen, voice="white"):
    """the UI object in the state a screen of the design shows (no recognizer, no store)"""
    ui = UI(lambda: None, demo=True)
    ui.theme = Look(voice)
    sec, _, sub = screen.partition(".")
    guest = sec == "guest"
    if guest:
        ui.session = WR.Session(DEMO_WRITERS[0][0], DEMO_WRITERS[0][1], writer=False, state=flow.State(os.devnull))
        screen = GUEST_SCREENS[sub]
    st = ui.state
    st.save = lambda: None
    st.set, st.used, st.current = P.AUTO, {}, None
    st.donating, st.picks = False, {flow.today(): 4}
    sets = {"words": [P.Prompt(w, "words", "en") for w in ("quiet", "garden", "bright", "yellow", "Thursday")],
            "sentences": [P.Prompt("A little each day.", "sentences", "en")],
            "pangrams": [P.Prompt("Jackdaws love my big sphinx of quartz.", "pangrams", "en")],
            "letters": [P.Prompt("g", "letters", "en")], "digits": [P.Prompt("7:30", "digits", "en")], P.OWN: []}
    # German on a tablet with no German reader (FR-027): its own prompts, nothing read
    german = screen.endswith(".german")
    if german:
        st.lang = "de"
        sets = {"words": [P.Prompt(w, "words", "de") for w in ("Straße", "Bäume", "schön", "Übung", "Mädchen")],
                "sentences": [P.Prompt("Die Straße ist nass.", "sentences", "de")],
                "letters": [P.Prompt("ä", "letters", "de")], P.OWN: []}
    w = ui.writer = flow.Writer(None, None, st, sets=sets)
    w.prompt = sets["words"][0]
    now = time.time()
    ui.counts, ui.fresh = (12, 148), 23
    ui.lang_list = ["en", "de"]
    ui.readers, ui.lang_counts, ui.total_all = {"en": True, "de": False}, {"en": 312, "de": 3}, 315
    ui.plan = {"train": 120, "held": 28, "new": 23, "min_train": 40, "min_held": 10, "charging": False}
    ui.adapts = {"current": {"time": now - 3 * 86400, "train": 110, "held": 26, "before": 0.182, "after": 0.121},
                 "previous": {"time": now - 9 * 86400}}
    ui.samples = [("%016x" % i, now - 3000 * (40 - i), DEMO_WORDS[i % len(DEMO_WORDS)]) for i in range(40)]
    for i, (sid, t, text) in enumerate(ui.samples):
        s, sp = demo_ink(text, i)
        ui.inks[sid] = {"strokes": s, "spans": sp, "text": text}
    ui.donated = {r[0] for r in ui.samples[::3]}
    ui.marked = {r[0]: ("careful", "") for r in ui.samples[-5:]}
    ui.prefs = [("0", "1", 0, 0)] * 4
    for c in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789.,?!:;’-()\"&@":
        n = 0 if c in "QXZ&@\"" else 2 if c in "jkvwxyzJKV(),;" else 12
        for _ in range(n):
            w.cov.add(c, c if c not in "eS" else "?")
    ink = lambda text: demo_ink(text, 7)[0]
    shown = lambda text, status="kept", read=None, **kw: flow.Shown(
        P.Prompt(text, "words", "en"), ink(text), "em", (0, 0, 702, 474, 150, 0), [(read or text, -1.0)], status,
        sample_id="00000000000000aa" if status == "kept" else None, **kw)
    gsub = sub
    sec, _, sub = screen.partition(".")
    if german:
        ui.counts, ui.fresh, ui.plan, ui.adapts = (3, 3), 0, None, {}
    ui.writers.items = [{"id": i, "name": n} for i, n, *_ in DEMO_WRITERS]
    ui.wcounts = {i: (n, d, on) for i, _, n, d, on in DEMO_WRITERS}
    if guest:
        ui.counts = (3, 3) if german else (6, 48)
        st.donating = gsub in ("contribute", "saved")
        if gsub == "age-ticked":
            ui.adult = True
    if sec == "others":
        others_demo(ui, sub)
    elif sec == "wizard" and guest:
        ui.page = "wizard"
        ui.wstep = {"hello": "g-hello", "try": "w-try", "donate": "w-share", "age": "g-age", "licence": "w-licence"}[sub]
        ui.gflow = "intro"
        ui.counts, ui.fresh = (0, 0), 0
        if sub == "licence":
            ui.licence_pick = "CC0-1.0"
    elif sec == "wizard":
        ui.page = "wizard"
        ui.wstep = {"welcome": "w-welcome", "try": "w-try", "try-done": "w-try", "samples": "w-private",
                    "learning": "w-learning", "donate": "w-share", "licence": "w-licence", "ready": "w-ready"}[sub]
        if sub == "try-done":
            ui.tried = True
            w.shown = shown("quiet")
            w.prompt = sets["words"][1]
        if sub == "licence":
            ui.licence_pick = "CC0-1.0"
        ui.counts, ui.fresh = (0, 0), 0
    elif sec == "write":
        ui.page = ui.tab = "write"
        if sub == "kept":
            w.shown = shown("garden")
            w.prompt = sets["words"][2]
        elif sub == "check":
            w.shown = shown("yellow", "check", read="yellar", fit=0.3)
            w.prompt = sets["words"][1]
        elif sub == "sentence":
            st.set = "sentences"
            w.prompt = sets["sentences"][0]
        elif sub == "sets":
            ui.sets_open = True
        elif sub == "language":
            ui.lang_open = True
        elif sub == "german":
            w.shown = shown("Bäume", unread=True)
            w.shown.prompt = P.Prompt("Bäume", "words", "de")
            w.shown.reading = []
            w.prompt = sets["words"][0]
    elif sec == "samples":
        ui.page, ui.tab = "samples", "donate" if guest else "learn"
        if sub in ("detail", "delete"):
            sid = ui.samples[-3][0]
            ui.detail = (sid, dict(ui.inks[sid], reading=[{"text": ui.inks[sid]["text"]}],
                                   area={"orientation": 0}))
            ui.donated.add(sid)
            ui.asking_delete = sub == "delete"
    elif sec == "coverage":
        ui.page, ui.tab = "coverage", "learn"
        if german:
            for t in ("Straße", "Bäume", "schön"):
                w.cov.add(t, None)
    elif sec == "models":
        ui.page, ui.tab = "models", "learn"
        ui.models = {"use": {"recognizer": "shipped", "aligner": "shipped"},
                     "inuse": {"recognizer": "shipped", "aligner": "shipped"}, "local": {"recognizer": None, "aligner": None}}
        if sub == "installed":
            ui.models["use"]["recognizer"] = ui.models["inuse"]["recognizer"] = "local"
            ui.models["local"]["recognizer"] = ("ready", 6400000, 1700000000, 0)
            ui.msg = "Installed replacement.ghm for reading, in use from your next writing."
        elif sub == "refused":
            ui.models["use"]["aligner"] = "local"
            ui.models["local"]["aligner"] = ("refused", "format-version", "3")
    elif sec == "learn":
        ui.page = ui.tab = "learn"
        if sub == "few":
            ui.counts, ui.fresh, ui.adapts = (6, 18), 18, {}
            ui.plan = dict(ui.plan, train=14, held=4, new=18)
        elif sub == "running":
            ui.adapting, ui.adapt_plan, ui.adapt_round = True, (120, 28), (3, 8)
        elif sub == "better":
            ui.fresh, ui.result = 0, ("result", ["kept", "0.182", "0.121", "120", "28"])
        elif sub == "kept":
            ui.fresh, ui.result = 0, ("result", ["rejected", "0.121", "0.127", "120", "28"])
    elif sec == "gen":
        demo_gen(ui, sub)
    elif sec == "best" and sub.startswith("spot"):
        ui.page = ui.tab = "font"
        ui.best = "spot"
        demo_spot(ui, sub)
    elif sec == "best":
        if sub == "pick":
            ui.page = ui.tab = "font"
            ui.best = "pick"
            a, sa = demo_ink("g", 3)
            b, sb = demo_ink("g", 11)
            ui.pick = {"a": ("a", a, 0), "b": ("b", b, 0), "char": "g", "chosen": None}
        else:
            ui.page, ui.tab = "write", "write" if guest else "font"
            w.best = {"step": {"write": "careful", "quick": "quick", "careful": "pair"}[sub], "pair": "0" * 16, "n": 2}
            w.prompt = P.Prompt("Thursday", "words", "en", written="quick" if sub == "quick" else "careful")
            if sub == "careful":
                w.shown = shown("Thursday")
                w.shown.prompt = P.Prompt("Thursday", "words", "en", written="quick", pair="0" * 16)
    elif sec == "font":
        ui.page = ui.tab = "font"
        ui.best = "font"
        # font.none: a person with no samples yet, Autograph the base alone (FR-009)
        ui.font = demo_font(True, {"none": "fresh", "learning": "outdated", "outdated": "outdated"}.get(sub, "current"))
        if sub.startswith("style-"):
            ui.font_style = sub[6:]
        if sub == "along":
            ui.along_text = "Grüße aus Köln"
        if sub == "learning":
            ui.letters_job = (36, 60)
        elif sub == "relearn":
            ui.relearn = ("t", 24, 60)
        elif sub == "rename":
            ui.exporting = {"text": "Garden letters"}
    elif sec == "alphabet":
        ui.page = ui.tab = "font"
        ui.best = "font"
        ui.alpha = True
        ui.font = demo_font(True)
        ui.alpha_group = {"lower": "lower", "german": "german", "punct": "punct", "more": "accents"}[sub.split(".")[0]]
        if sub.startswith("german"):
            ui.open_char("ä")
    elif sec == "char":
        ui.page = ui.tab = "font"
        ui.best = "font"
        ui.alpha = True
        ui.font = demo_font(True)
        c = "Q" if sub == "missing" else "t"
        ui.sheet = new_sheet(c)
        ui.sheet["seg"] = {"versions": "versions", "version-samples": "versions", "pick": "pick"}.get(
            sub, "samples" if sub in ("samples", "sample", "redo", "delete") else "write")
        if sub in ("samples", "sample", "redo", "delete", "version-samples"):
            occ = []
            vs = ui.font["model"]["chars"]["t"]["variants"]
            for v in vs:
                v["ids"] = []
            for i, (word, pos, state, var) in enumerate(DEMO_OCC):
                sid = "%016x" % (900 + i)
                s_, sp = demo_ink(word, 30 + i)
                ui.inks[sid] = {"strokes": s_, "spans": sp, "text": word, "written": ("quick", "careful")[i % 3 > 0],
                                "reading": [{"text": DEMO_READ.get(word, word), "score": -1.0}]}
                ui.samples.append((sid, now - 60 * (17 - i) if i < 6 else now - 86400 * (1 if i < 12 else 7), word))
                if sub == "samples" and i == 4:
                    state, var = "out", -1          # left out just now, with Undo
                occ.append((sid, pos, state, var, word))
                if var >= 0:                    # the versions name these samples
                    vs[var]["ids"].append(sid)
            ui.sheet["occ"] = occ
            if sub == "samples":
                ui.sheet["undo"] = occ[4][0]
            elif sub == "version-samples":
                ui.sheet["vlist"] = 1
            else:
                ui.sheet.update(open=(occ[2][0], occ[2][1]), asking=sub == "delete",
                                redo={"busy": False, "shown": None, "old": ui.inks[occ[2][0]]} if sub == "redo" else None)
        if sub == "pick":
            a, _ = demo_ink("t", 3)
            b, _ = demo_ink("t", 11)
            ui.sheet["pick"] = {"a": ("a", a, 0), "b": ("b", b, 0), "char": "t", "chosen": None}
            ui.sheet["picks"] = 2
        if ui.sheet["seg"] == "write":
            n = 1 if c == "Q" else 4
            ps = flow.char_prompts(c, {"words": [P.Prompt(t, "words", "en") for t in ("that", "after", "Quiet")]},
                                   "en", 3 if c == "Q" else 4)
            ui.sheet["prompts"] = ps
            w.best = {"step": "careful", "pair": "", "n": 0 if c == "Q" else 1, "chars": [], "list": ps}
            w.prompt = ps[w.best["n"]]
            del n
    elif sec == "neat":
        ui.page, ui.tab = "neat", "font"
        ui.play = {"kind": "neat", "prompt": None}
        ui.font = demo_font(True, "fresh" if sub == "unlearned" else "current")
        ui.neat_text = "Call back about the train at ten"
        ui.neat_report = [(0, "Call back about the train at ten", [])]
        ui.neat_orig = sub == "original"
    elif sec in ("home", "workshop", "letters", "see", "play"):
        demo_warm(ui, sec, sub, now)
    elif sec == "donate":
        ui.page = ui.tab = "donate"
        if sub == "off":
            ui.donation = (None, 0, None)
        elif sub == "licence":
            ui.donation, ui.picking_licence, ui.licence_pick = (None, 0, None), True, "CC-BY-4.0"
        else:
            st.donating = True
            ui.donation = ("CC0-1.0", 57, "3f2a9c1e-5b7d-4e2a-9f10-6c8d2b4a7e31")
            ui.earlier = [r for r in ui.samples if r[0] not in ui.donated][:14]
            if sub == "earlier":
                ui.reviewing = True
                ui.earlier_out = {ui.earlier[1][0], ui.earlier[4][0]}
            if sub == "saved":
                ui.saved = os.path.join(documents_dir(), CONTRIB_DIR, "handwriting-contribution-3.jsonl")
    if guest and sec == "best":
        w.best["step"] = "careful"
    return ui


def others_demo(ui, sub):
    """Someone else writes and its questions, and the owner's Write after a guest's Finish"""
    (a, an, *_), (b, bn, *_), (c, cn, *_) = DEMO_WRITERS
    ui.page = ui.tab = "others"
    if sub == "empty":
        ui.writers.items = []
    elif sub in ("add", "taken", "long"):
        ui.writers.items = ui.writers.items[:2]
        ui.naming = {"kind": "add", "id": None, "text": {"add": cn, "taken": an, "long": "x" * 41}[sub]}
    elif sub == "rename":
        ui.naming = {"kind": "rename", "id": b, "text": "Second guest"}
    elif sub == "remove":
        ui.removing = {"id": a, "name": an, "samples": 48, "unsaved": 12, "donor": "4c1d", "files": 2, "saved": None}
    elif sub == "remove-plain":
        ui.removing = {"id": b, "name": bn, "samples": 9, "unsaved": 0, "donor": None, "files": 0, "saved": None}
    elif sub in ("done", "done-kept"):
        ui.page = ui.tab = "write"
        saved = os.path.join(documents_dir(), CONTRIB_DIR, "handwriting-contribution-6.jsonl") if sub == "done" else None
        ui.done = {"id": a if saved else b, "name": an if saved else bn, "saved": saved, "samples": 48 if saved else 9,
                   "donating": bool(saved)}


class Drawn:
    """the writing area of a drawn screen: its ink, nothing more"""

    def __init__(self, ink):
        self.strokes = ink or []

    def clear(self):
        self.strokes = []

    def submit(self):
        self.strokes = []

    def payload(self):
        return self.strokes, "device", (0, 0, 1, 1, LINE, 0, LINE * 0.62)


def paint(cr, ui, W, H, ink=None):
    """one whole window as the app draws it -> the tap targets"""
    hits = Hits()
    canvas = Drawn(ink)
    if not writing(ui):
        pages.paint_full(cr, ui, hits, W, H)
        return hits
    lay = layout(ui, W, H, canvas)
    for name, (x, y, w, h) in lay.items():
        cr.save()
        cr.translate(x, y)
        if name == "area" and letters_writing(ui):
            mm = S.metrics()[0]
            ui.letters_area(w, h, 1 / mm if mm else 0, 1.0)
            demo_fill_spaces(ui, 1 / mm if mm else 0)
            HM.letters_grid(cr, ui, w, h, 1.0)
        elif name == "area":
            PT.fill(cr, 0, 0, w, h, ui.theme.paper)
            area_frame(cr, ui, w, h)
            if ink:
                draw_ink(cr, ui.theme, ink, 40, LINE * 0.62 - 80, w * 0.6, 90, 3.0, align="left")
        else:
            paint_part(name, cr, ui, Moved(hits, x, y), w, h, canvas)
        cr.restore()
    return hits


def render(argv):
    """--render OUT.png [--screen S] [--theme T] [--size WxH | --px WxH] [--factor F] [--density D]
    [--text PERCENT]: one of the design's screens (see the module's help) -> the image"""
    def opt(name, default=None):
        return argv[argv.index(name) + 1] if name in argv else default
    fac = float(opt("--factor", "1"))
    if "--px" in argv:
        W, H = (int(v) / fac for v in opt("--px").split("x"))
    else:
        W, H = (int(v) for v in opt("--size", "%dx%d" % (W0, H0)).split("x"))
    screen = opt("--screen", opt("--page", "write.prompt"))
    ui = demo(screen, opt("--theme", "white"))
    if "--factor" in argv or "--density" in argv or "--text" in argv:
        S.set_voice_metrics(voices.voice(ui.theme.name), S.mm_per_px(fac, float(opt("--density", "0"))),
                            int(opt("--text", "100")) / 100.0)
    surf, cr = surface(W, H, fac)
    paint(cr, ui, W, H, demo_ink("quiet", 5)[0] if screen in ("write.ink", "wizard.try", "guest.try") else
          demo_ink("Call back about", 5)[0] if screen.startswith(("neat.", "play.", "see.strip", "see.hand", "see.gen")) else
          demo_ink("water", 5)[0] if screen == "char.redo" else None)
    if opt("--render") != "-":
        surf.write_to_png(opt("--render"))
    return surf


def surface(W, H, fac=1.0):
    """an image for a W x H design px window at fac device px per design px, as GTK gets it:
    device scale N = max(1, round(fac)), the context scaled by fac / N -> (surface, context);
    fac 1: W x H px"""
    if fac == 1:
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(W), int(H))
        return surf, cairo.Context(surf)
    n = max(1, math.floor(fac + 0.5))
    surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, int(math.floor(W * fac + 0.5)), int(math.floor(H * fac + 0.5)))
    surf.set_device_scale(n, n)
    cr = cairo.Context(surf)
    if fac != n:
        cr.scale(fac / n, fac / n)
    return surf, cr


def main(argv=None):
    argv = sys.argv if argv is None else argv
    if "--render" in argv:
        render(argv)
        return 0
    return App().run([argv[0]])
