# SPDX-License-Identifier: GPL-2.0-or-later
"""The classic prompted writing mode (spec 011 FR-030): spec 002's Write page with its prompt sets,
Redo, Skip and Discard, and its guided introduction. One optional part of the app: the workshop's
"Classic writing" row is its only way in, it is never offered as an invitation or on home, and
nothing else of the app depends on it. Removing this module (or setting
GLASSINE_HWSAMPLES_NO_CLASSIC=1) takes that row away and leaves everything else as it was."""

from . import flow


def open(ui):
    """the introduction once, for a store that has never had one (spec 002 FR-012); then the Write page"""
    if not ui.state.introduced and flow.needs_intro(ui.state, ui.total_all):
        ui.page, ui.tab, ui.wstep = "wizard", "write", "w-welcome"
        ui.redraw()
        return
    ui.back_to = "workshop"
    ui.go("write")
