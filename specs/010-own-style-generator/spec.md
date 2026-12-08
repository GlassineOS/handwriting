# Feature Specification: Your own hand, written on the device (own-style generator)

**Feature Branch**: `spec-own-style-generator`
**Status**: Draft
**Input**: A handwriting generator that runs on the device and writes lines of text in the
person's own style, the style read from a few of their real samples without any training on the
device. It serves two things: the recognizer's adaptation, which learns from the person's real
samples together with many extra generated lines, so a few samples teach more; and Autograph,
which writes text in the person's own hand with natural variation instead of one fixed shape per
letter. It is a separately installed part with terms of its own. A person's ink never leaves the
device, and generated ink never teaches the generator.

## Context

Two things in the handwriting system are limited by how few samples a person has written:

- **Recognition.** The recognizer adapts to a person on the device (spec 001 FR-009), but
  adaptation needs samples, and a person who has written two sessions has few. More real samples
  make it better; the person can only write so many.
- **Autograph.** Autograph is a font made from the person's samples (spec 003 FR-009): every
  "a" is the same "a", so text set in it looks typeset in a handwriting-shaped face, not written.

A generator that writes whole lines in a given hand can supply both: lines for the recognizer to
learn from, and lines for Autograph to show with the variation a person's real writing has. The
generator reads the person's hand from a handful of their real samples handed to it as references
at the time it writes, so nothing is trained on the device and nothing of the person is stored in
the generator.

Spec 007 describes a generator that writes in a style worked out from the person's samples and
shows its ink in letters, rewritten words, typed words and another hand. This spec adds a second
use of generated ink, **generated lines** for the recognizer's adaptation, and a second way of
writing for Autograph, **lines in your own hand**. Where a rule of specs 003 and 007 says
generated ink is never part of adaptation (spec 003 FR-024, spec 007 FR-028), this spec is the one
exception: ink of this generator, marked as generated, may be used by the recognizer's adaptation
under the rules below, and by nothing else that learns from the person (the letter model, the
style, the generator itself, base training, contributions).

The generator is a base model of its own, trained centrally on data that may carry non-commercial
terms. For the person that means one thing: it is a separately installed part with its own terms,
and everything in the system works without it.

| Term | Meaning |
|---|---|
| generator | the installed model that writes a text as pen strokes in the hand shown by reference samples |
| reference samples | a few of the person's real samples given to the generator with the text to write; they show the hand and are read, never changed |
| generated line | a line of ink the generator wrote in the person's hand, with its text known |
| draft | one try of the generator at one piece of text, before the checks of FR-009 to FR-011 |
| piece | one text to write: a line, a phrase or a word |
| kit | the generated lines kept for a base model's adaptation |
| real samples | what the person wrote with the pen and confirmed (spec 001 FR-007, spec 002); never generated ink |
| held-back samples | the part of the person's real samples that adaptation keeps aside to check itself against (spec 001 FR-009) |

## User scenarios

### Scenario 1 – A few samples teach more (Priority: P1)

**Given** the generator is installed and the person has written their first session, **When** the
device is charging and idle, **Then** the generator writes many extra lines in their hand in the
background, and the recognizer's next adaptation learns from their real samples together with
these lines. The recognizer's reading of their own writing is better than adaptation from the real
samples alone would make it, and is kept only when it is (spec 001 FR-009's check on held-back real
samples).

### Scenario 2 – Autograph writes in my hand (Priority: P1)

**Given** the generator is installed and the person's hand is ready, **When** they write a text in
the Autograph tab's write-along field or an app asks Autograph for text, **Then** the text is shown
as ink in their own hand with natural variation: the same letter is not the same shape each time,
letters join and the word spacing is as they space words. **Given** the generator isn't installed,
**Then** Autograph is the font it is today.

### Scenario 3 – Which one did you write? (Priority: P1)

**Given** the generator is installed and the hand is ready, **When** the person opens "Which one did
you write?" (spec 009), **Then** the imitation in each pair was written by this generator on the
device from reference samples that do not include the pair's own ink, so the person judges the same
generator that serves recognition and Autograph.

### Scenario 4 – Everything stays on my device (Priority: P1)

**Given** the generator is in use, **When** the person looks at what leaves the device (a sample
export, a contribution, the settings' export of samples and adaptation), **Then** no generated line
is in any of them as the person's writing, and the person's real ink was handed to nothing but the
generator running on the device.

### Scenario 5 – See and remove what was generated (Priority: P2)

**Given** generated lines exist, **When** the person opens the generated lines page, **Then** they
see how many there are per language, how much space they take, when they were last made, each line's
text with its ink labelled "Generated", and can remove one line, all lines, or turn generation off.
Removing them never touches a real sample.

### Scenario 6 – Not enough samples yet (Priority: P1)

**Given** the person has written fewer real samples than generation needs, **When** they open the
page, **Then** it says how many more they need ("Write 8 more prompts so your hand can be
written"), where to write them, and the generator's features are shown as waiting, not as errors.

### Scenario 7 – Without the generator (Priority: P1)

**Given** the generator isn't installed, **When** the person uses recognition and Autograph, **Then**
the recognizer adapts to the real samples alone as spec 001 says and Autograph is the font of spec
003. The page says in one sentence that the generator isn't installed and what it would add, with the
way to install it where the system offers one, and the terms it comes under.

### Scenario 8 – Erasing samples (Priority: P1)

**Given** generated lines made from the person's samples, **When** the person deletes a sample, or
erases all, **Then** the generated lines that sample was a reference for are removed with it, and the
next adaptation doesn't learn from them.

### Edge cases

- **A character the generator can't write** (a script or symbol it wasn't trained on): it is not
  generated and no line holding it is made; the character stays with the person's real samples, and
  in Autograph it is drawn as without the generator (FR-018).
- **Charger unplugged or the person starts writing while generating**: generation stops at once and
  what is finished of the piece in work is dropped; finished lines are kept.
- **A device with no time or space left within its limits** (FR-004, FR-005): generation stops and
  says so on the page; nothing else changes.
- **A new version of the generator**: the lines made by an earlier one are marked with its version and
  are replaced in the background; until then adaptation uses whatever the current version made.
- **Samples of a language no base model reads**: no kit (adaptation belongs to a base model, spec 001
  FR-009); Autograph's lines in your own hand still work for characters the generator writes.
- **A guest's session** (spec 002): no generated lines, no lines in your own hand; a writer's store
  has no adaptation (spec 001 FR-021).
- **A private field**: nothing in it is a reference or a text to write (spec 003 FR-023).
- **The person changes the base model** (spec 006): its kit starts anew; kits of others are kept
  with their own models, as adaptations are.

## Requirements

### The generator

- **FR-001**: The generator writes a given text as pen strokes (positions over time, pen down and up,
  pressure) in the hand shown by reference samples handed to it with the text. The person's hand is
  read from the references each time; the generator is not changed by them, and no training of any kind
  happens on the device for it. It runs only on the device and opens no network connection.
- **FR-002**: The generator ships in a package of its own, apart from the recognizer, the base models
  and the generator of spec 007's package where that is another package, with its recipe, data sources
  and licences. Its terms are shown to the person where they see the generator (FR-024) in plain
  words, and the terms are the package's: nothing else in the system takes them on. It is installed
  and removed as any system package; the handwriting programs never fetch it.
- **FR-003**: The generator is checked before it is used, as an installed model is (spec 006): a
  package that is damaged, of a version the system doesn't read, or that gives a number that isn't
  finite on a fixed text isn't used.
- **FR-004**: Generation runs in the background only while the device is charging and idle, at the
  lowest priority, as adaptation does (spec 001 FR-009); it stops at once when the charger is
  unplugged or the person writes, and the pen and the device never wait for it. A person can start a
  run from the generated lines page while the device charges; it then runs at the lowest priority
  whatever else is going on, and stops when the charger is unplugged.
- **FR-005**: Generation has limits the person can see and change on the generated lines page: the
  most device time it uses in a day (default: see Open questions) and the most space generated lines
  and the kit take (default: see Open questions). At a limit it stops and says so; nothing is dropped
  to make room except by the person or by FR-017.
- **FR-006**: The same texts, the same reference samples and the same generator give the same
  generated lines when asked to; variation between lines comes from the generator's own natural
  variation, set from a stated number, not from the time or the device.

### Reading the hand

- **FR-007**: Reference samples are chosen from the person's real samples in the owner's session
  only: never from a guest's store, never from generated or neatened ink, never from a private field,
  never from a held-back sample of the adaptation the lines are for (FR-013). A piece is written from
  references that show the same hand as the person writes it: samples of the person's own, spread
  across their sessions, not one writing day alone.
- **FR-008**: Generation needs a minimum of real samples: at least 20 (a first session, as spec 007
  FR-008) with their text known and strokes intact. With fewer, nothing is generated and the page
  tells the person how many more are needed (Scenario 6): the number, the kind of sample that counts,
  and where to write them. The minimum is one number kept in the generator's package and is shown, not
  assumed.

### Quality of what is written

- **FR-009**: For each piece the generator makes several drafts and keeps the one most consistent with
  the person's own letters: the draft closest to the person's real writing of the same letters and
  joins, measured by likeness (spec 007 FR-009) against reference samples that were not used to write
  it. A piece with no draft that is consistent enough is not kept.
- **FR-010**: Drafts that look broken are rejected before the choice of FR-009: strokes that cross
  themselves where the person's letters don't, strokes far longer than the person's strokes for the
  same characters, letters or words far larger or smaller than the person writes them, and ink the
  recognizer can't read as its text when it reads the person's own ink of that text. A piece for
  which every draft is rejected is not kept and is counted, and the page shows the count.
- **FR-011**: The dots of i and j and the marks over umlauts (ä, ö, ü and others the person writes) are
  restored in the person's own way of making them: their shape, size, distance above the letter and
  whether it comes as a dot, a dash or a flick, as read from their real samples; a piece whose marks
  can't be restored that way is rejected (FR-010).
- **FR-012**: Words are spaced as the person spaces them: the gaps between words in a line follow the
  person's own gaps, in proportion to their letters, not a fixed width. Punctuation (full stops,
  commas, quotation marks, hyphens, question and exclamation marks and the rest the person writes) is
  taken from real handwriting: a mark is the person's own where they wrote it, and otherwise the
  generator's mark in their hand, never a typeset one.

### Generated lines for recognition

- **FR-013**: Generated lines teach only the recognizer's adaptation, as an addition to the real
  samples it learns from. The adaptation's held-back samples (spec 001 FR-009) are real samples
  only: no generated line is ever held back or used to check, and no line is made from a held-back
  sample as a reference or as text. The adaptation is kept only when its character error on the
  held-back real samples is lower than that of the head in use, as before; when an adaptation with
  generated lines does not pass that check, one from the real samples alone is tried before the run
  fails. Kits are kept per base model, as adaptations are (spec 001 FR-009): the same kit serves the
  base model's languages as adaptation does.
- **FR-014**: Generated lines for a kit follow the person's own writing: the texts are the person's
  own prompts and words, text of the languages the base model reads, and corrections of the
  characters the recognizer reads worst for them, within the characters the generator can write. The
  kit holds at most the most lines FR-005 allows, and never more generated lines than real samples
  times a factor kept with the generator's package (so generated lines cannot swamp what the person
  really wrote).
- **FR-015**: Generated ink never trains the generator, the style of spec 007, the letter model,
  Autograph's own letters, a base model, a contribution or a preference. The generator reads real
  samples as references only; a generated line is never offered as a reference; and the adaptation
  of FR-013 is the one thing that learns from generated lines.
- **FR-016**: Generated lines are marked as generated wherever they are kept, listed, exported or
  passed on: in the store with the person's data, by a mark every reader can read (the sample
  format's `source` is `synthetic`, with the generator's version and the lines' kind, docs/samples.md),
  and as "Generated" in every place that lists them. They are not counted in a person's sample count,
  not in Coverage, not in Samples, never donated or contributed (spec 002 FR-011), and never in an
  export of samples as the person's own: an export of samples and adaptation (spec 001 FR-010) holds
  the real samples and the adaptation, not the kit, and an import works the kit out again.
- **FR-017**: The kit follows its samples: deleting a real sample removes the generated lines it was a
  reference for, as soon as it is deleted; erasing all samples, or one client's, removes the lines made
  from them; erasing all removes the whole kit. The next adaptation doesn't learn from what was
  removed. A generated line whose references are no longer all there is removed, not kept in part.
- **FR-018**: A character the generator can't write is left to real samples: no generated line holds
  it, a kit does not count it as covered, and the recognizer's learning of it comes from real samples
  alone. In Autograph the character is drawn as without the generator (spec 003 FR-009).

### Autograph in your own hand

- **FR-019**: With the generator installed and the hand ready, Autograph can write a text as ink in the
  person's own hand with natural variation: each occurrence of a letter is its own drawing, drawn from
  the person's real writing of it, with joins, spacing and marks as FR-009 to FR-012 say. Where the
  person has asked for the font, or an app can't take ink, Autograph is the font it is today.
- **FR-020**: Autograph's lines in your own hand are generated ink: marked as generated (FR-016), made
  once and kept for the text, size and generator (spec 007 FR-030), never data about the person's hand,
  and dropped when the generator is removed or the samples they were made from are. They are never
  part of an export of Autograph, which holds the person's own letters (spec 007 FR-017).
- **FR-021**: Without the generator, or with the hand not ready, or for a character the generator
  can't write, Autograph is as spec 003 says and nothing waits for the generator. One plain sentence
  on the font page says why and how to change it.

### Which one did you write?

- **FR-022**: The imitation in a pair of spec 009 can be written by the generator on the device. Its
  references are real samples that don't include the pair's own ink, and the own ink of every pair is
  held back from them (spec 009 FR-005); the pair set is of spec 009's format, with the generator's
  version, and is the person's data as spec 009 FR-007 says. Whether it is made on the device or
  elsewhere cannot be seen in the pair. Pair sets made on the device are made when the person asks,
  not in the background.

### Seeing and removing what was generated

- **FR-023**: The **generated lines page**, on the Autograph tab, shows: whether the generator is
  installed, usable and the hand ready; the number of generated lines per language and per use
  (recognition, Autograph); the space they take; when they were last made; the number of pieces
  rejected; today's device time against its limit; the limits (FR-005); and a switch for generation.
  It lists the lines, each with its text and its ink labelled "Generated", and offers removing one
  line, all lines of a use, or all generated lines, each asked once. Turning generation off stops it
  and keeps what exists until the person removes it. Removing generated lines never touches a real
  sample, an adaptation in use or Autograph's own letters.
- **FR-024**: Where the person sees the generator (the page of FR-023 and the generator's row on the
  Autograph tab) a sentence says what it does, that it runs only on the device, that their ink never
  leaves it, and under which terms it is offered, in the words of the package (spec 007 Scenario 6).

### Where it stays

- **FR-025**: Nothing the generator makes or reads leaves the device: no generated line, reference,
  draft or kit is sent, shared, synced or put in a file the person didn't ask for, and a contribution
  holds only what spec 002 says. A writer's store (spec 002) and a private field have none of it.
- **FR-026**: With learning off (spec 001 FR-010) nothing is generated for recognition; with samples
  erased nothing is left to generate from. Autograph's lines in your own hand follow the person's
  setting for them (FR-019) and the samples they were made from.

## Key entities

- **Generator**: the installed model, its version, its terms (FR-001 to FR-003, FR-024).
- **Reference samples**: the person's real samples that show their hand for a piece (FR-007, FR-013).
- **Piece**: a text to write, with its drafts, the one kept and the reasons for rejected ones
  (FR-009 to FR-012).
- **Generated line**: generated ink with its text, language, use, generator version and the samples it
  was made from (FR-014, FR-016, FR-017).
- **Kit**: the generated lines kept for one base model's adaptation (FR-013, FR-014).
- **Limits and budget**: device time per day and space (FR-004, FR-005).

## Contracts

| Contract | Owned / consumed | Version | Spec location |
|---|---|---|---|
| Generator package (files, version, terms, minimum samples, factor of FR-014, recipe and sources) | owned | new, version 1; with or beside spec 007's generator package | this spec (FR-002, FR-008, FR-014); documented beside the base-model package format |
| Recognizer interface (kit status and removal, generated lines for adaptation, lines in your own hand, generator and hand status, budget and limits) | owned | minor bump | docs/recognizer.md |
| Sample format (`synthetic` generated lines with generator version, kind and their references) | owned | additive, minor bump of v1 | docs/samples.md |
| Pair set format | consumed (spec 009) | unchanged | spec 009 |
| Handwriting capabilities (generator usable, hand ready) | owned | additive | spec 004 FR-003 |
| System packages (installing and removing the generator) | consumed | none | GlassineOS/shell settings |

## Device scope and risk

Device-neutral; a device with a pen that runs the recognizer. No device risk: nothing flashes or
touches boot, recovery or updates. User data: the person's real ink is read as references by the
generator on the device and goes nowhere else; generated lines and kits are derived from it, kept with
the person's data, erased with it, and never leave the device (FR-016, FR-017, FR-025). The cost is
battery and storage: both bounded by the limits of FR-005 and by charging-only background work
(FR-004). The package may carry non-commercial terms; nothing requires it (FR-021, Scenario 7).

## Acceptance

Host level, with a stand-in generator where the real one isn't needed:

- with the generator absent, damaged or failing its check, recognition adapts to real samples alone
  and Autograph is the font, with one sentence saying why;
- with fewer real samples than the minimum nothing is generated and the page says how many more are
  needed; with the minimum, generation starts only while charging and idle and stops within 1 second
  of the charger being unplugged or a pen stroke;
- no generated line ever appears in a sample export, a contribution, Coverage, a sample count, a
  held-back set, or as a reference for the generator, the style, the letter model or a base model
  (tests of the rules in the repository's CLAUDE.md);
- deleting a sample, one client's samples, or all samples removes exactly the generated lines made
  from them, and the next adaptation's training set holds none of them;
- a held-back sample is never a reference or text of any line of that adaptation's kit;
- an adaptation with generated lines that does not beat the head in use on held-back real samples is
  not kept, and one from real samples alone is tried;
- the kit of one base model is not used by another's adaptation;
- characters the generator can't write produce no line, count as uncovered, and are drawn by
  Autograph as without the generator;
- the limits stop generation at the device time and space set, and the page shows today's figures;
- every generated line listed anywhere is labelled "Generated".

## Out of scope

- Training or fine-tuning the generator on the device, or training it centrally from the person's data.
- Teaching the generator from generated ink, or from anything but the training it was shipped with.
- Generating from a guest's samples, in private fields, or on any device but the person's own.
- Sharing, syncing or contributing generated lines or kits.
- Text from elsewhere in another hand, typed words in your hand and Neatest's rewriting (spec 007).
- The look of the generated lines page (UI boards first).

## Assumptions

- The device charges long enough, often enough, for a night's generation to finish within the budget.
- A first session of real samples shows enough of a hand for the generator to read it as references.
- Generated lines that pass the quality steps are close enough to the person's hand to help
  adaptation rather than mislead it; the held-back real samples decide, every time (FR-013).
- The generator's package carries its own terms and a person may choose not to install it.

## Success criteria

Targets are proposals for the owner to set (Open questions) and are measured on the host from
recorded stroke files, with no ink leaving the device that produced it.

- **SC-001**: On a held-back set of a person's own writing that no generated line was made from,
  the recognizer's character error with an adaptation from real samples plus generated lines is lower
  than with real samples alone, by at least 10 % of the error, for people with a first session of
  samples, and not higher for any person tested.
- **SC-002**: The gain of SC-001 holds with the real samples cut to half: the adaptation with generated
  lines and half the real samples is at least as good as the one with all the real samples alone for
  at least half of the people tested.
- **SC-003**: In a round of "Which one did you write?" (spec 009) with imitations by this generator,
  the person's spot rate over 100 first answers is 65 % or lower (about half is indistinguishable).
- **SC-004**: Legibility: the recognizer reads generated lines as their text at least as often as it
  reads the same person's own ink of those texts.
- **SC-005**: No generated line or reference leaves the device and none is in any sample export,
  contribution or sample count (host tests).
- **SC-006**: Deleting a real sample removes the generated lines made from it in under 5 seconds;
  erasing all leaves no generated line.
- **SC-007**: Within the daily device-time limit, the kit reaches its target size for a person with a
  first session within 3 nights of charging, and the device is not slower for the person while
  charging and idle than without generation.
- **SC-008**: Rejected drafts of FR-010 are under 5 % of the lines kept (self-crossings, over-long
  strokes, oversized letters), checked on a fixed set of lines.
- **SC-009**: A person with too few samples sees, within one look at the page, how many more they need.
- **SC-010**: Autograph in your own hand shows, in a blind check with the person, each letter
  occurring more than once as not the same drawing, and a person picks their own line over Autograph's
  font as the more their own in at least 8 of 10 lines.

## Open questions

1. **Device-time budget per night**: how long may generation run each night, and the space limit?
   (Proposed: 90 minutes of device time per night and 200 MiB.)
2. **Same package as spec 007's generator, or its own?** The terms and the wording of FR-002 follow
   from this; it also decides how lines in your own hand and spec 007's letters in your style relate.
3. **The spot rate X** in SC-003 and the 10 % gain of SC-001: are these the right bars?
4. **Minimum real samples**: 20, as spec 007's first session, or more for generating lines for
   adaptation than for Autograph?
5. **Generated-to-real factor** (FR-014): how many generated lines for each real sample at most?
6. **Autograph default**: are lines in your own hand on by default once the hand is ready, or a
   setting the person turns on?

## Design boards

This spec implies new screens and controls; UI boards must be made first in GlassineOS/ui
`designs/handwriting`, each in portrait and turned, in each look, before any app UI. They must show:

- the generated lines page: installed or not, hand ready or not, the counts per language and use,
  the space and today's time against their limits, the limits, the switch, the number of rejected
  pieces;
- the list of generated lines, each with its text and ink labelled "Generated", and the removal of
  one line, of all lines of a use and of all lines, each with its asking;
- "Write N more prompts" for too few samples, and the waiting state while the hand is being read;
- the page without the generator (the sentence, the terms, the way to install), and the generator's
  row on the Autograph tab with its terms;
- the font page and write-along field with Autograph in your own hand beside the font, and the setting
  that chooses between them;
- the progress and the stopped-at-a-limit state of a generation run, and starting a run by hand.
