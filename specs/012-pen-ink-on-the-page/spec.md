# Feature Specification: The person's pen ink on the writing areas

**Feature Branch**: `pen-defaults`
**Status**: Draft
**Input**: The user: the panel's preview draws a stroke in the pen the person chose in Settings (pen,
brush, charcoal, calligraphy), but when the app draws the finished stroke it turns into a line of one
width. The app's ink must carry the choice. Nothing the recognizer gets may change.

## Context

Settings > Pen (GlassineOS/shell spec 023) lets a person choose the ink of the pen. Where an app sets
no brush of its own, the panel daemon draws the first picture of a stroke in that ink; when the pen
pauses the app draws the stroke it received. The writing areas of this app drew it as a line of one
width, so the look vanished the moment the preview did.

## User scenarios

### Scenario 1 – The writing stays in the chosen ink (Priority: P1)

**Given** a person who chose a brush, charcoal or calligraphy in Settings,
**When** they write in any writing area of the app (Write, Neaten my writing, See it in my hand, the
write-along field, My letters' spaces),
**Then** the finished strokes are drawn in that ink: a brush stroke tapers at both ends, charcoal is
grainy, a nib is thick across and thin along, at the width they chose.

### Scenario 2 – Nothing the app learns from changes (Priority: P1)

**Given** any choice of pen,
**When** the person writes,
**Then** the points the app receives from the pen, the strokes it keeps, the ink it sends to the
recognizer, the strokes it neatens and the samples it stores are exactly those of the same writing
without any choice. The choice is for the eye only.

### Scenario 3 – No choice, no change (Priority: P1)

**Given** a device where the person has chosen nothing, or a system without the painter,
**When** they write,
**Then** the app draws what it always drew.

## Requirements

- **FR-001**: Every writing area draws the strokes it holds with the painter of GlassineOS/ui
  (`glassine_ui.penstyle`) when the person's choice is in `eink.conf`, at the area's pixels per
  millimetre; the stroke under the pen has no end taper, a lifted one has the full taper.
- **FR-002**: Display only: the painter reads the strokes, it never changes, orders, resamples, smooths,
  filters or stores them. A neatened stroke, which has no pressure of its own, is painted with the
  pressure of the stroke it replaces, borrowed for the picture and never written back.
- **FR-003**: What the page stores, sends to the recognizer and neatens is identical under every choice
  (a test writes through the area under each kind and compares the stored strokes, the payload and the
  recognizer's requests).
- **FR-004**: Without a choice, or without the painter, nothing is drawn differently.

- **FR-005**: After the pen lifts, the page changes in as few steps as it can: the stroke is drawn once more with
  its end tapered, the compositor's copy of a stroke the page already shows does not repaint the page, and a
  neatened stroke sent again unchanged does not either. The ink has no grey of its own (every pixel is ink or
  paper, as the panel's preview), so the panel has nothing of it to settle.

## Success criteria

- **SC-001**: `tests/test_inkstyle.py` shows FR-002 to FR-004 for every kind, through the real writing
  area where a display is available.
