# Feature Specification: Generated lines for your recognizer (own-style generation)

**Feature Branch**: `spec-own-style-generator`
**Status**: Draft
**Input**: The generator of spec 007 writes lines of text in the person's own style on the device.
This spec uses it for three things 007 doesn't cover: extra lines for the recognizer's on-device
adaptation, so a few real samples teach more; the imitations of "Which one did you write?" (spec 009)
written on the device; and the quality steps every piece the generator writes goes through, wherever
it writes (Autograph's text in your hand, spec 007 FR-035, included). A person's ink never leaves the
device, and generated ink never teaches the generator.

## Context

The recognizer adapts to a person on the device (spec 001 FR-009), but adaptation needs samples, and
a person who has written two sessions has few. The generator (spec 007: its package, its terms, the
style worked out on the device from the person's samples, with a private tuned copy where it
helps) can write many more lines in that style. This spec says how those lines are made, kept apart
from real samples, and used by adaptation.

Spec 007 FR-028 and spec 003 FR-024 say generated ink is never data about the person's hand. This
spec is the one exception, worded there too: ink of the generator, marked as generated, may be used
by the recognizer's adaptation under the rules below, and by nothing else that learns from the person
(the letter model, the style, the generator, base training, contributions, preferences).

| Term | Meaning |
|---|---|
| generated line | a line of ink the generator wrote in the person's style, with its text known (spec 007's generated ink) |
| piece | one text to write: a line, a phrase or a word |
| draft | one try of the generator at one piece, before the checks of FR-004 to FR-007 |
| kit | the generated lines kept for one base model's adaptation |
| real samples | what the person wrote with the pen and confirmed (spec 001 FR-007, spec 002) |
| held-back samples | the part of the real samples adaptation keeps aside to check itself against (spec 001 FR-009) |

## User scenarios

### Scenario 1 – A few samples teach more (Priority: P1)

**Given** the generator is installed, the person's style is ready (spec 007) and they have enough real
samples (FR-003), **When** the device is charging and idle, **Then** extra lines in their style are
written in the background, and the recognizer's next adaptation learns from their real samples
together with these lines. Their own writing is read better than adaptation from real samples alone
would make it, and an adaptation made with these lines is kept only when it is (spec 001 FR-009's
check on held-back real samples); otherwise the one from real samples alone is kept, if it passes.

### Scenario 2 – Not enough samples yet (Priority: P1)

**Given** fewer real samples than generation needs, **When** the person opens the generated lines page,
**Then** it says what is missing (the alphabet, spec 011 FR-032, or how many more prompts: "Write 8
more prompts so lines can be written in your hand") and where to write it; generation is shown as
waiting, not as an error.

### Scenario 3 – See and remove what was generated (Priority: P2)

**Given** generated lines exist, **When** the person opens the generated lines page, **Then** they see
how many there are per language, the space they take and when they were last made, each line's text
with its ink labelled "Generated", and can remove one line, all lines, or turn generation off.
Removing them never touches a real sample.

### Scenario 4 – Everything stays on my device (Priority: P1)

**Given** generated lines in use, **When** the person exports samples and adaptation or contributes,
**Then** no generated line is in either, and their real ink was given to nothing but the generator
running on the device.

### Scenario 5 – Which one did you write? (Priority: P1)

**Given** the generator and the style are ready, **When** the person asks for a pair set on the device,
**Then** the imitation in each pair is written by the same generator that serves recognition and
Autograph, from a style that did not see the pair's own ink.

### Scenario 6 – Erasing samples (Priority: P1)

**Given** generated lines, **When** the person deletes a sample or erases all, **Then** the lines made
from it go with it and the next adaptation doesn't learn from them.

### Scenario 7 – Without the generator (Priority: P1)

**Given** the generator isn't installed (spec 007 FR-005), **When** the recognizer adapts, **Then** it
adapts to the real samples alone as spec 001 says, and the page says in one sentence that the
generator isn't installed and what it would add.

### Edge cases

- **A character the generator can't write**: no generated line holds it and the kit doesn't count it
  as covered; the recognizer learns it from real samples alone.
- **Charger unplugged or the person writes while generating**: generation stops at once, the piece in
  work is dropped, finished lines are kept.
- **A limit reached** (FR-002): generation stops and the page says so.
- **A new generator or style version**: lines made by an earlier one are replaced in the background.
- **A language no base model reads**: no kit (adaptation belongs to a base model, spec 001 FR-009).
- **A guest's session, a private field**: no generated lines (spec 007 FR-006, spec 002 FR-017).
- **The base model changes** (spec 006): its kit starts anew; kits of other models stay with them.

## Requirements

### When and how much

- **FR-001**: Generated lines for a kit are written in the background only while the device is
  charging and idle, at the lowest priority, as adaptation runs (spec 001 FR-009). Writing stops at
  once when the charger is unplugged or the person writes, and never delays the pen or a reading.
  A run can be started from the generated lines page while the device charges, at the lowest priority
  and stopping when the charger is unplugged.
- **FR-002**: Generation has two limits the person can see and change on the generated lines page: the
  most device time it uses in a day and the most space generated lines and kits take (defaults:
  90 minutes a day and 200 MiB). At a limit it stops and says so; nothing is dropped to make room except by the
  person (FR-014) or by FR-012.
- **FR-003**: Generation needs at least 20 of the person's real samples and a ready style
  (spec 007 FR-008). With fewer, nothing is generated and the page tells
  the person how many more are needed, which samples count and where to write them (Scenario 2).

### The generator's quality steps

These hold for every piece the generator writes: for kits, for pairs (FR-015) and for Autograph's text
in your hand (spec 007 FR-035).

- **FR-004**: For each piece the generator makes several drafts and keeps the one most consistent with
  the person's own letters: the draft closest, by likeness (spec 007 FR-009), to their real writing of
  the same letters and joins. A piece with no draft consistent enough is not kept.
- **FR-005**: Drafts that look broken are rejected before that choice: strokes that cross themselves
  where the person's letters don't, strokes far longer than the person's for the same characters,
  letters or words far larger or smaller than they write them, and ink the recognizer cannot read as
  its text where it reads the person's own ink of that text. A piece with every draft rejected is not
  kept and is counted; the page shows the count.
- **FR-006**: The dots of i and j and the marks over umlauts are restored in the person's own way of
  making them (shape, size, distance, dot or dash or flick), as read from their real samples; a piece
  whose marks can't be restored that way is rejected (FR-005).
- **FR-007**: Words are spaced as the person spaces them, in proportion to their letters, not by a
  fixed width. Punctuation comes from real handwriting: a mark is the person's own where they wrote
  it, otherwise the generator's mark in their style, never a typeset one.

### Generated lines for recognition

- **FR-008**: Generated lines teach only the recognizer's adaptation, in addition to the real samples
  it learns from. The adaptation's held-back samples are real samples only: no generated line is held
  back or used to check, and the style a kit's lines are written in is worked out without the
  held-back samples of the adaptation they are for (nor is any of them a text of a line); a tuned
  copy (spec 007 FR-038) is part of the style, so one tuned on any of them isn't used for the kit. The
  adaptation is kept only when its character error on the held-back real samples is lower than that of
  the head in use, as before. When there are generated lines, one from the real samples alone is made
  as well, and the one with generated lines is kept only when its error on those samples is lower
  than that of the one from real samples alone; otherwise the one from real samples alone is kept,
  if it passes the check.
- **FR-008a**: A kit's style is worked out from the person's everyday writing, of any quality, as the
  recognizer meets it: the longest of their usable real samples, whatever they marked as nicest or
  chose. It is not the style of writing shown as theirs (spec 007 FR-006a), which prefers their nicest
  writing; ink that teaches the recognizer only their best hand would teach it less of the hand it reads.
- **FR-009**: Kits belong to the base model of the adaptation they serve, as adaptations do (spec 001
  FR-009), and serve every language that reads with it. A kit holds lines in the languages the base
  model reads, with texts from the person's own prompts and words and from text of those languages,
  weighted to the characters the recognizer reads worst for them, within the characters the generator
  can write. It never holds more than 5 generated lines per real sample, so they cannot swamp what the
  person really wrote.
- **FR-010**: Generated ink never trains the generator, the style (spec 007 FR-006), the letter model,
  Autograph's own letters, a base model, a contribution or a preference; a generated line is never
  used to work out a style. The adaptation of FR-008 is the one thing that learns from it.
- **FR-011**: Generated lines are marked as generated wherever kept, listed, exported or passed on:
  in the store with the person's data (sample format `source` `synthetic`, with the generator's
  version and the lines' use, docs/samples.md), and as "Generated" wherever they are listed. They are
  not counted in a sample count, not in Coverage or Samples, never donated or contributed (spec 002
  FR-011), and never exported as the person's own: an export of samples and adaptation (spec 001
  FR-010) holds the real samples and the adaptation, not the kit; an import works the kit out again.
- **FR-012**: A kit follows its samples: deleting a real sample removes the generated lines it was
  written from as soon as it is deleted; erasing all samples, or one client's, removes the lines made
  from them, and erasing all removes every kit. A line whose samples are no longer all there is
  removed, not kept in part. The next adaptation learns from none of them.
- **FR-013**: A character the generator can't write is left to real samples: no generated line holds
  it, the kit doesn't count it as covered, and the recognizer learns it from real samples alone.
  Autograph's handling of it is spec 007 FR-037's.

### Seeing and removing

- **FR-014**: The **generated lines page**, on the Autograph tab, shows: whether the generator is
  usable and the style ready (spec 007 FR-004), the lines per language, their space, when they were
  last made, the pieces rejected, today's device time against its limit, the limits, and a switch for
  generation. It lists the lines with their text and ink labelled "Generated" and offers removing one
  line or all, each asked once. Turning generation off stops it and keeps what exists. Removing never
  touches a real sample, an adaptation in use or Autograph's own letters. The generator's terms are
  shown where spec 007 Scenario 6 shows them.

### Which one did you write?

- **FR-015**: The imitation in a pair of spec 009 can be written by the generator on the device when
  the person asks (not in the background), in a style (and tuned copy, if any) worked out without the
  pair's own ink, which is
  held back as spec 009 FR-005 says. The pair set is of spec 009's format with the generator's
  version, is the person's data as spec 009 FR-007 says, and a pair made on the device cannot be told
  from one made elsewhere. The quality steps of FR-004 to FR-007 apply to the imitation.

### Where it stays

- **FR-016**: No generated line, kit, draft or style leaves the device: nothing is sent, shared or
  synced, and a contribution holds only what spec 002 says. A writer's store and a private field have
  none.
- **FR-017**: With learning off (spec 001 FR-010) nothing is generated for recognition; with samples
  erased there is nothing to generate from.

## Key entities

- **Generated line**: generated ink with its text, language, use, generator version and the samples it
  was written from (FR-009, FR-011, FR-012).
- **Kit**: the generated lines kept for one base model's adaptation (FR-008, FR-009).
- **Piece and draft**: a text to write and its tries, with the reasons drafts were rejected (FR-004 to
  FR-007).
- **Limits**: device time per day and space (FR-001, FR-002).

## Contracts

| Contract | Owned / consumed | Version | Spec location |
|---|---|---|---|
| Generator package (quality steps) | consumed from spec 007 | additive to its package format | spec 007 FR-001 to FR-003; this spec |
| Recognizer interface (kit status and removal, generated lines for adaptation, budget and limits) | owned | minor bump | docs/recognizer.md |
| Sample format (`synthetic` generated lines with generator version, use and origin) | owned | additive, minor bump of v1 | docs/samples.md |
| Pair set format | consumed (spec 009) | unchanged | spec 009 |
| Handwriting capabilities | owned | additive | spec 004 FR-003 |

## Device scope and risk

Device-neutral; any device with a pen that runs the recognizer. No device risk: nothing flashes or
touches boot, recovery or updates. User data: the person's real ink is read by the generator on the
device and goes nowhere else; generated lines and kits are derived from it, kept with the person's
data, erased with it, and never leave the device. The cost is battery and storage, bounded by the
limits and by charging-only background work.

## Acceptance

Host level, with a stand-in generator:

- without the generator, adaptation is from real samples alone and one sentence says why;
- with fewer samples than the minimum nothing is generated and the page says how many more; with
  enough, generation runs only while charging and idle and stops within 1 second of the charger being
  unplugged or a pen stroke;
- no generated line is in a sample export, contribution, Coverage, sample count or held-back set, or
  is a reference or training input of the generator, the style, the letter model or a base model
  (tests of the rules in the repository's CLAUDE.md);
- deleting a sample, a client's samples or all removes exactly the lines made from them, and the
  next adaptation's training set holds none;
- no held-back sample is the text of, or in the style of, any line of that adaptation's kit;
- an adaptation with generated lines that does not beat the one from real samples alone, or the head
  in use, on held-back real samples is not kept; the one from real samples alone is kept if it beats
  the head in use;
- with no generated lines there is one adaptation to make, as without this feature;
- one base model's kit is not used by another's adaptation;
- characters the generator can't write produce no line;
- the limits stop generation at the set time and space and the page shows today's figures;
- pieces with a self-crossing, an over-long stroke, an oversized letter or missing marks are
  rejected, and the kept draft is the most consistent of those left.

## Out of scope

- The generator itself, its package, its terms and the style (spec 007), and Autograph's text in your
  hand (spec 007 FR-035 to FR-037); this spec adds the quality steps they use.
- Tuning the generator to the person (spec 007 FR-038).
- Training the shipped generator on the device, or from anyone's tuned copy.
- Sharing, syncing or contributing generated lines or kits.
- The look of the generated lines page (UI boards first).

## Assumptions

- The device charges long enough, often enough, for a night's generation to fit the budget.
- Lines that pass the quality steps are close enough to the person's hand to help adaptation rather
  than mislead it; held-back real samples decide, every time (FR-008).

## Success criteria

Targets are measured on the host from recorded stroke files.

- **SC-001**: On a held-back set of a person's own writing that no generated line was made from, the
  recognizer's character error with real samples plus generated lines is lower than with real samples
  alone, by at least 10 % of the error, for people with a first session of samples, and not higher
  for any person tested.
- **SC-002**: With the real samples cut to half, the adaptation with generated lines is at least as good
  as the one with all the real samples alone for at least half of the people tested.
- **SC-003**: In a round of "Which one did you write?" with imitations written on the device, the
  person's spot rate over 100 first answers is 65 % or lower (about half is indistinguishable).
- **SC-004**: The recognizer reads generated lines as their text at least as often as it reads the same
  person's own ink of those texts.
- **SC-005**: No generated line or draft leaves the device and none is in any sample export,
  contribution or sample count (host tests).
- **SC-006**: Deleting a real sample removes the lines made from it in under 5 seconds; erasing all
  leaves none.
- **SC-007**: Within the daily limit the kit reaches its target size within 3 nights of charging, and
  the device is no slower for the person while charging and idle than without generation.
- **SC-008**: Rejected drafts are under 5 % of the lines kept (self-crossings, over-long strokes,
  oversized letters), on a fixed set of lines.
- **SC-009**: A person with too few samples sees, at one look at the page, how many more they need.

## Design boards

New screens: UI boards must be made first in GlassineOS/ui `designs/handwriting`, each in portrait and
turned, in each look, before any app UI. They must show only what this spec adds:

- the generated lines page: counts per language, space, today's time against its limit, the limits, the
  switch, rejected pieces, starting a run by hand, and a run stopped at a limit;
- the list of generated lines labelled "Generated", with removing one and all, each asked once;
- "Write N more prompts" for too few samples, and the waiting state;
- the page when the generator isn't installed (the sentence of Scenario 7).
