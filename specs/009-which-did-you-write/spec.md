# Feature Specification: Which one did you write?

**Feature Branch**: `spec-009-which-did-you-write`
**Status**: Draft
**Input**: A screen in the samples app that shows two inks of the same text side by side, a
character, a word or a sentence: one is the person's own real writing, the other is the
handwriting generator's imitation of their style. The person taps the one they wrote. The
answers measure how well the generator imitates the person (the spot rate: about half means
the two can't be told apart). The pairs are prepared away from the device and copied onto it
as a local pair set; the person's own samples never leave the device in any other way.

## Context

Spec 007 makes a generator whose likeness is measured by a writer-identification model on held-back
samples (spec 007 FR-009, SC-002) and, once, by a blind check on the person (spec 007 SC-004).
Neither says whether the person themselves can tell the imitation from their own hand, and the
person is the one who knows. This spec gives the samples app a small, repeatable way to ask: the
**spot rate** is the share of pairs in which the person picked their own ink.

This is a **measure**, step one. Nothing here trains, tunes or ranks anything: an answer is not a
sample, a preference (spec 003 FR-003) or a label for any model. What is done with the numbers
is a later decision. Making the generator run on the device is out of scope; the pairs, with the
imitations already drawn, come from outside.

| Term | Meaning |
|---|---|
| pair | one text in two inks, the person's own and an imitation, with which is which kept in the set |
| pair set | a versioned collection of pairs, copied onto the device |
| kind | character, word or sentence: what the pair's text is |
| round | the pairs shown in one run of the screen |
| answer | what the person chose for one pair: left, right or can't tell |
| spot rate | pairs where the person picked their own ink, out of the pairs where they picked one |

## User scenarios

### Scenario 1 – A round (Priority: P1)

**Given** the Autograph tab with a usable pair set installed, **When** the person opens "Which
one did you write?", **Then** the first pair is shown: two inks of the same text side by side,
ink only, under the question "Which one did you write?" and a line saying that one is their own
and one is the tablet's imitation of their writing. A tap on a side records the answer and the
next pair replaces the pair at once. No sign says whether the answer was right, now or during
the rest of the round.

### Scenario 2 – I can't tell (Priority: P1)

**Given** a pair, **When** the person taps "Can't tell", **Then** that is recorded as its own
answer, neither right nor wrong, and the next pair comes. "Stop" ends the round with what has
been answered; "Undo" takes the last answer of the round back and shows that pair again.

### Scenario 3 – The result of a round (Priority: P1)

**Given** the last pair of a round is answered (or Stop is tapped after at least one answer),
**When** the result is shown, **Then** it gives the spot rate of the round as a count and a share
("Your own one in 7 of 11"), the pairs where they couldn't tell as a separate count, the same per
kind, and the totals of all rounds with this set. A plain sentence says that about half means
the two can't be told apart and that a round this short is only a hint. The result offers a new
round, "Export the counts" and leaving.

### Scenario 4 – No pair set (Priority: P1)

**Given** no pair set is installed (or none is usable), **When** the person opens the row,
**Then** the page says so, says what a pair set is and where it comes from (made on a computer,
copied onto the tablet), says why a set that is installed is not used when that is the case,
and offers nothing to tap but the way back. Nothing else in the app changes.

### Scenario 5 – The counts leave, the writing does not (Priority: P2)

**Given** answers, **When** the person exports the counts, **Then** the file holds numbers per
set and kind (pairs shown, own picked, imitation picked, can't tell) and nothing else: no text,
no ink, no pair identifier, no time of day.

## Requirements

### Entry

- **FR-001**: "Which one did you write?" is a row on the Autograph tab beside "Which one is nicer?"
  (spec 003 FR-042), in the owner's session only. A guest's session doesn't offer it, no more than
  it offers "Which one is nicer?" (spec 002 FR-018). The row says in a sentence what it asks and
  that it needs a pair set made elsewhere; with none usable the row still opens (Scenario 4).
- **FR-002**: The screen leads back to the Autograph tab's font page, like its sister rows.

### The pair set

- **FR-003**: A pair set is a folder copied by the person into the samples app's own place for
  pair sets (named in docs/samples.md); the app lists what is there and reads nothing else for
  this feature. A set holds: a random identifier of the set, its format version, a name the person
  gave it, when and with which generator version (spec 007) it was made, and its pairs.
  A pair holds: its kind, its text, the person's own ink, the imitation's ink, and which is which.
- **FR-004**: Own ink and imitation are in the same form (pen strokes, same coordinate system and
  unit) and nothing else in the pair tells them apart: no flag, order, timing, pressure or point
  density difference that the app could draw. The app draws both the same way, with the pen
  width and the colour of the samples app's ink, and normalises neither beyond what it does for
  both (fit to the same box, the same baseline).
- **FR-005**: The own ink of a pair is a sample the imitation's style was not worked out from
  (held back; spec 007 FR-009), and the set says so for each pair. A set that doesn't declare
  this for every pair is not used (Scenario 4: "made without held-back samples").
- **FR-006**: Usable means: a format version the app reads, intact, with at least 6 pairs. A
  newer or damaged set, or one with fewer, is listed with its reason and not used. When several
  usable sets are installed the newest by its making date is used; sets are never mixed in one
  round, and answers are kept per set.
- **FR-007**: A set is the person's data on the device: the app never changes it, copies it,
  shows it in Samples or Coverage, counts it in a sample count, or lets the recognizer, the
  letter model, the style, the generator or a contribution (spec 002 FR-011) read it. It is
  erased with "Erase all" (spec 002 Scenario 6) and by removing it from its place. It is never
  in an export of samples.

### The round

- **FR-008**: A round holds 12 pairs, or all the set has if fewer, as even across the kinds as
  the set allows. A pair comes at most once in a round. Pairs without an answer for this set
  come first; once every pair has one, pairs come again.
- **FR-009**: Which side holds the person's own ink is random for each pair, balanced: over a
  round it is on each side as often as possible (the counts differ by at most one). The order of the
  pairs is random. The side is recorded with the answer.
- **FR-010**: No feedback during a round or on the result about single pairs: no right or
  wrong mark, no running score, no revealing of which ink was which, now or later, and the
  result never lists pairs. This keeps the person from learning the imitation's tells, which would
  bias the measure. The screen shows how far the round is ("3 of 12") and nothing about
  results.
- **FR-011**: Each tap on a side or on "Can't tell" is one answer, recorded at once (a power cut
  loses at most the pair being looked at), with: the set, the pair, the side shown for the own ink,
  the choice (left, right, can't tell) and the day. Pairs that are not answered (Stop) are not
  recorded. "Undo" removes the last answer of the round; no earlier one.
- **FR-012**: The first answer to a pair in a set counts in the spot rate; later answers to the
  same pair (when pairs come again, FR-008) are kept and counted apart as repeats, since the
  person may remember the pair.

### The result and the counts

- **FR-013**: The spot rate is `own picked / (own picked + imitation picked)`; "can't tell" is not
  in it and is shown as its own count and as a share of the pairs shown. The result shows, for the
  round and for all rounds with the set (first answers only), the counts for each kind. With no
  pair decided in a kind the kind shows no share.
- **FR-014**: The result names the set (its name and when it was made) and says in a sentence what
  the rate means: about half means the imitation can't be told from the person's own hand;
  near all means it can; and a round of 12 is only a hint, many rounds are a measure.
- **FR-015**: "Export the counts" saves a small file, in the way spec 002 saves an export, of
  numbers only: per set (its identifier, name, generator version) and per kind, the pairs shown,
  own picked, imitation picked and can't tell, with the repeats apart. Nothing else goes into it
  (no text, no ink, no pair identifier, no per-pair or per-day record), and a count under
  5 is rounded to "under 5". The app never sends the file anywhere.
- **FR-016**: The answers are the person's data: kept with the samples' store, erased by "Erase all"
  and by a button on the result ("Erase these answers" for the set, asked once), never in an
  export of samples or a contribution, never read by the recognizer, the letter model, the
  style, the generator, spec 003's preferences or any other feature.

### Looks and use

- **FR-017**: The pair screen: the two inks as large as the screen allows, side by side with room
  around them, the same size, on cards like "Which one is nicer?"'s; turned (landscape) they stay
  side by side. The whole card is the tap target. "Can't tell", "Undo" and "Stop" sit below, 48
  pixels high at least, always visible.
- **FR-018**: E-ink: no animation, no transition and no progress bar; a pair is replaced with one
  full refresh of the page, and a tap shows nothing but the next pair (no checked state: it would
  need an extra refresh). Everything fits the window without scrolling at the default text size,
  portrait and turned, in each look; at larger sizes it follows spec 002 FR-026's split into pages.
- **FR-019**: Every control is reachable by keyboard and has a spoken label; a card is labelled
  "Left" or "Right", and no label, hint or order of reading says which is the person's.

## Edge cases

- **The set is removed while a round runs**: the round ends as with Stop; answers made stay; the
  result is shown from them, or the no-set page when there were none.
- **A pair with ink the app can't draw (empty strokes, a stroke out of range)**: the pair is
  skipped and counted in the set's reasons (FR-006); the round uses another.
- **Two inks identical (the imitation reproduced the person's strokes)**: the set doesn't hold
  such a pair; a pair whose two inks are equal is dropped when the set is read.
- **Answers for a set that was removed**: kept until erased; shown on the result of a later
  round only when that set is installed again; counted in the export.
- **Person writes with the pen on the cards**: the pen taps like a finger; a stroke is not an answer.
- **A round of one pair (a set of fewer than 12 is still usable at 6)**: a round holds what there
  is; the result says the round was short.

## Key entities

- **Pair set**: identifier, format version, name, making date, generator version, pairs
  (FR-003, FR-005, FR-006).
- **Pair**: kind, text, own ink, imitation ink, which is which, held back from the style (FR-003).
- **Answer**: set, pair, side of the own ink, choice, day, whether a repeat (FR-011, FR-012).
- **Round**: the pairs shown in one run, their sides (FR-008, FR-009).
- **Counts**: the aggregate that may leave the device (FR-015).

## Contracts

| Contract | Owned / consumed | Version | Spec location |
|---|---|---|---|
| Pair set format (files, identifier, version, held-back declaration) | owned | new, version 1 | this spec; documented in docs/samples.md |
| Counts export | owned | new, version 1 | this spec (FR-015); docs/samples.md |
| Sample store (answers beside the samples, erased with them) | owned | additive, minor bump | docs/samples.md |
| Pair preparation (making sets from a person's held-back samples and the generator) | outside this spec | — | the owner's computer; GlassineOS/handwriting `train`/`synth` tooling, not on the device |

## Device scope and risk

Device-neutral; a device with a pen and the samples app. No device risk: nothing touches boot,
recovery or flashing. User data: a pair set holds the person's own real ink, so it is the
person's data and never leaves (FR-007); the only thing that may leave is the numbers of FR-015.
No network code, no telemetry (repository rule). No generator on the device.

## Acceptance

Host level, with a hand-made pair set of stand-in strokes:

- without a set, with a damaged, newer or too small set, and with a set missing the held-back
  declaration, the screen is the no-set page with its reason and nothing else changes;
- a round holds 12 pairs (or the set's), each pair once, kinds as even as the set allows, the
  own ink on each side equally often (difference at most one), over 1,000 simulated rounds;
- nothing on the pair, the result or the accessible tree says which ink is which, and an answer
  produces no change on the screen except the next pair;
- the spot rate, the can't-tell count and the repeats are computed as FR-012 and FR-013 say, from
  recorded answers; Undo removes exactly the last one;
- the counts file holds only the fields of FR-015 (checked against the set's text and ink in a
  test that searches the file for every string and number of the set), with counts under 5
  rounded;
- the set, the answers and the counts reach no sample export, contribution, recognizer or
  adaptation request, and "Erase all" erases the answers (tests of the rules in the repository's
  CLAUDE.md);
- the screen, in portrait and turned, in each look, fits its window without scrolling, and a pair
  change is one repaint.

## Out of scope

- Running the generator on the device or making pairs there; the pair set is copied in.
- Using the answers to train, tune or choose anything; a later spec decides what the measure is for.
- Feedback or teaching: this is not a game and shows no score per pair.
- A way to copy the set in from within the app (the person puts files in a folder), and a
  guest's session.

## Assumptions

- A person can copy a folder onto the tablet; the owner prepares the set on their own computer
  from samples the app exported, and runs the generator there.
- Twelve pairs take about three minutes, which a person will do more than once; the rate over many
  rounds is the measure.
- Both inks drawn the same way is enough for the answer to rest on the writing and not on the
  rendering; the preparation keeps strokes comparable (FR-004).

## Success criteria

- **SC-001**: A person finishes a round of 12 pairs in under 3 minutes and reads the result without
  help: the result is understood as "about half is indistinguishable" in a check with 5 people.
- **SC-002**: With a set whose imitation is a random other writer's sample of the same text, a
  person's spot rate is above 90 % (the measure works); with the person's own samples on both
  sides it is 45 to 55 % over 200 pairs (the screen adds no tell).
- **SC-003**: No answer is lost on a power cut after a tap (tested by killing the app after each
  tap).
- **SC-004**: The counts file of any amount of answers contains no byte of any text or ink of the
  set (host test, FR-015).
- **SC-005**: A pair change is one full refresh and takes under 1.5 seconds on a tablet.

## Design boards

Needed in GlassineOS/ui `designs/handwriting` before implementation, each in portrait and
turned, in each look: the pair (character, word and sentence, with "Can't tell", "Undo" and
"Stop"); the result of a round (counts per kind, the sentence of FR-014, "Export the counts" and
"Erase these answers"); the page with no usable pair set.
