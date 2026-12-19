# Feature Specification: The handwriting app on the toolkit with fractional scales

**Feature Branch**: `gtk4-samples`
**Created**: 2026-12-19
**Status**: Draft
**Input**: The owner: the app must draw pixel-exact at the display scales the session uses
(Interface size 80 % gives 1.608333). Drawn at the next whole scale and shrunk by the
compositor, the writing and the text are fuzzy. The owner approved moving the app to the toolkit
that reports the fractional scale.

## Context

The app draws itself in design pixels (shell spec 012) and the writing area takes the pen's
every point. The compositor learns where the pen draws from the app: the writing area is the
window's ink area, and the app says what a repaint is (a page, or motion).

## User scenarios

### Scenario 1 – Crisp at a fractional scale (Priority: P1)

**Given** a display at scale 1.608333, **When** a page is shown, **Then** its text, rules and
ink are drawn on the display's own pixels, with no shrinking by the compositor.

### Scenario 2 – The pen writes as before (Priority: P1)

**Given** the writing area, **When** the person writes with the pen, **Then** the app stores and
sends the same data as before for every point (position, time, pressure, tilt), every point the
pen reports (none merged away between frames), in order; a finger never writes; between
strokes nothing is stored.

### Scenario 3 – The pen draws on the writing area only (Priority: P1)

**Given** any page, **When** the window is shown, resized or turned, or the page changes,
**Then** the compositor's ink area of the window is the visible writing area (none on a page
without one, once the area has been shown), announced by the app itself.

### Scenario 4 – A tap's answer is a page (Priority: P1)

**Given** a tap on a drawn control, **When** the app answers with a new picture, **Then** the
panel is told the repaint is a page; a drag's repaints are motion.

### Scenario 5 – Everything else is unchanged (Priority: P1)

Layouts, drawing, pages, entries over drawn fields (the keyboard purposes and hints), the
single-instance behaviour, the pen interface to the compositor and the tests' results are
those of the previous toolkit.

## Requirements

- **FR-001**: The window, its parts and the writing area follow the display's fractional scale;
  the design-pixel factor is the session's factor over that scale.
- **FR-002**: The pen's points reach the writing area in full: points the toolkit merges
  between frames are recovered from the event history, with the same fields as live ones.
- **FR-003**: The writing area is registered as an ink area through GlassineOS/ui's
  `glassine_ui.ink`; no module of the toolkit is needed or named in the environment.
- **FR-004**: Repaint names come from `glassine_ui.content.Hints`.
- **FR-005**: The pen interface binding (`glassine_handwriting`) offers the window's surface
  of this toolkit as well as the previous one's.
- **FR-006**: Packages need the toolkit's libraries (gtk4, libwayland-client) beside PyGObject.
