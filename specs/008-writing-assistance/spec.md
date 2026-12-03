# Feature Specification: Writing assistance

**Feature Branch**: `spec-008-writing-assistance`
**Status**: Draft
**Input**: An assistant role in the system, held by one program the person trusts, that gets
the recognizer's readings of a writing region (with comparable scores and which strokes make
each word) together with the text before the field, its type and its languages, and offers
suggestions that carry text only: put another reading first, correct a word, predict the
next word, redraw a word's ink in another style. A second role, the style maker, turns the text
of an accepted suggestion into pen strokes. The dictionary and the learned words belong to
the input layer, not to the recognizer.

## Context

The recognizer (spec 001) reads ink with the language's words and the person's learned
words (FR-015). That puts a second job inside the engine that reads strokes: knowing which
words are likely. It does the job with a word list it can only read, in the one way it was
built for, and the keyboard's word predictor (GlassineOS/shell spec 006) does the same job
for typed text with the same list. Only the recognizer can't use what the person's apps or
a smarter predictor know, and a smarter predictor can't reach the writing.

This spec makes writing assistance a **role** of the system, beside the recognizer and
independent of it:

- The recognizer reads the **ink** and says how well each reading fits it. It returns
  several readings with scores that can be compared, and for every word of a reading the
  strokes that make it.
- The **assistant** knows about **words**: a dictionary, the person's learned words, the
  text before the field, the field's type and languages. It is one trusted program the
  person has chosen, behind the interface of this spec, so another program can hold the role.
- The **compositor** (the display server) stands between them and the app. It hands the
  assistant what an app's writing region has (never for a private field), takes its suggestions
  and decides what happens to the person's writing. The app needs no change: the region's
  value updates as it does for any edit (spec 005).
- The **style maker** turns text into pieces of ink (strokes or filled shapes) in a style when an
  accepted suggestion needs ink. Today it
  can draw the words from the person's font (Autograph, spec 003); later a generator
  (spec 007) can write them in the person's style.

Relation to earlier specs: every requirement of specs 001 to 007 stays, except as follows.
**Spec 001 FR-015 (words) no longer holds: reading ink uses the character model and no word
list, and the dictionary, the learned words and the text before the field belong to the
assistance role.** What the recognizer's readings, candidates and scores are (spec 001), who
may call it (spec 004 FR-001, FR-014), private fields (spec 004 FR-010), regions and their
values (spec 005) and made ink (spec 007 FR-028) apply as they say. Live neatening, which
moves the points of strokes (spec 003 FR-013, spec 004), is not a suggestion and is unchanged.

Terms used below:

| Term | Meaning |
|---|---|
| assistant | the one program that holds the assistant role: it gets readings, makes suggestions |
| style maker | the program that holds the style maker role: it turns text and a style into pieces of ink |
| style | an opaque id with a name and the parameters the style maker declares; the system gives it no meaning |
| piece | a stroke or a filled shape the style maker made, saying which of the person's writing it stands for |
| reading | one of the recognizer's readings of the ink of a region, with its score and its words |
| round | the readings of one piece of writing at a pause, handed to the assistant together |
| suggestion | what the assistant offers for a round: a kind, the words it concerns, and text only |
| rerank | a suggestion to put another of the round's readings first |
| correct | a suggestion to replace given words of a reading by given text |
| predict | a suggestion to add a next word after the reading |
| restyle | a suggestion to draw given words' ink anew, their text unchanged |
| popup | what the assistant draws next to a word to show a suggestion; placed by the compositor |
| made ink | pieces the style maker made (spec 007's made ink is one source of it) |
| outcome | what became of a suggestion: accepted, rejected or ignored |

## User scenarios

### Scenario 1 – A misread word comes out right (Priority: P1)

**Given** assistance is on and the person wrote "meet at noon" so that the ink reads
"meet at neon" first and "meet at noon" second, **When** the assistant knows "noon" is the
likelier word after "meet at", **Then** the region's value is "meet at noon", and the person
sees no popup and did nothing.

**Given** the assistant's answer is late or it isn't running, **When** the person pauses,
**Then** the value is the recognizer's own order and the person never waited for it.

### Scenario 2 – A correction offered at the word (Priority: P2)

**Given** the person wrote "recieve" and the ink reads exactly that, **When** the assistant
suggests "receive", **Then** a small popup next to the word shows "receive". The value stays
"recieve" and the person's ink stays as it is. **When** the person taps the popup, **Then** the
word's text becomes "receive" and the word is shown set in the person's font, or as made
ink when the app takes it. **When** the person writes on instead, **Then** the popup goes and
nothing changes.

### Scenario 3 – A next word offered (Priority: P2)

**Given** the person wrote "Thank you very", **When** the assistant predicts "much", **Then** a
popup next to the end of the text offers "much". Until the person taps it the value does not
hold it. **When** they tap it, the value is "Thank you very much" with "much" set in the
person's font or as made ink.

### Scenario 4 – A word's ink drawn anew (Priority: P3)

**Given** the person wants one word, or one letter, drawn in another style (a neat hand, a
decorated initial), **When** the assistant offers it and the person accepts, **Then** the word
is shown as the style maker's pieces in its place, which may be larger than the word's box (an
initial over several lines); the text, the value and the person's strokes are unchanged, and
the styled ink is never read again. **When** the person erases or writes over a styled piece,
**Then** it acts on the person's original strokes it stands for. **When** the person asks the
system's interface to restore the original, **Then** their own ink is shown again, exactly as
written.

### Edge cases

- **The person writes while a round is open**: the round is over at the next stroke in the
  region; its popups close, suggestions not yet taken are ignored (stale). A suggestion that
  reaches the compositor after the value moved on is ignored the same way.
- **Two assistants ask for the role**: the first the person named holds it; the other is told
  the role is taken. When the holder stops, a later holder takes over; nothing is kept for
  the one that left.
- **A suggestion of a kind nobody knows**, or one the assistant didn't say it offers: ignored,
  no error, reported ignored.
- **The assistant suggests something the ink doesn't support** (a correction whose text the ink
  fits poorly): it isn't offered (FR-013); the person sees nothing.
- **No style maker, or one that cannot make a character or style**: an accepted correction or prediction
  is shown set in the person's font as in spec 005; restyle isn't offered; the value is
  the same.
- **An app that doesn't draw made ink** (the start): accepted words are set in the font,
  as for an edit; the app needs no change.
- **A region in text mode**: no strokes, no round; the keyboard's own prediction serves it.
- **The person edits an accepted word by keyboard**: it is the person's text now, as any
  edit in spec 005; the made ink for it, if any, is dropped.
- **A region with several lines**: a round holds the region's value, and words are numbered
  per reading in reading order; a correction concerns words of one line.
- **A language the assistant doesn't know**: it suggests nothing for it; the recognizer's
  readings stand.
- **The assistant crashes while a popup is up**: the popup goes, the value is as it was.

## Requirements

### Readings handed over

- **FR-001**: The recognizer returns, for a piece of writing, several readings (at most 16), each
  with a **score**: the log probability of the reading given the ink, calibrated (spec 001) so
  that scores of different readings, and of words in different readings, can be compared with
  each other, and the ink's own part of it apart from anything a word list or the character
  model added. For each word of each reading it returns the strokes that make the word
  (with points where a stroke is shared, as spec 001's character alignment) and the word's own
  part of the score.
- **FR-002**: At a pause, for a region that has a value, the compositor hands the readings to the
  assistant as a **round** with: the text before the cursor as the field reports it (spec 004
  FR-006), the field's type and its hints, and its languages (the person's when the app named
  none), and the round's deadline (FR-007). Nothing else about the app, the surface or the
  person is handed over: no application id, no region name, no samples, no strokes' points. A
  word's size is handed over so a popup can be sized; its place is the compositor's.
- **FR-003**: **Private fields** (purpose password or PIN, or the hints hidden text or sensitive
  data) never take part: no round, no text, no outcome, and the compositor sends nothing to
  anyone; a region that becomes private ends its round at once. A region that refuses
  assistance (FR-009) is treated the same for the kinds it refuses; one that refuses all of
  them is sent nothing. Fields for digits, numbers, phone numbers, dates and times get no round (they have no words); addresses and terminals follow the person's setting for them (shell spec 006 FR-007, FR-007a).
- **FR-004**: The assistant is one program at a time. The person names it in Settings (the
  start: none, and assistance off); the compositor identifies the program itself, a sandboxed
  one by its sandbox's application id and another by the program it runs, never by a name it
  gives (spec 004 FR-001). A program that is not the one named, a second one, or any program
  while assistance is off, is told so and gets nothing; the same holds for the style maker role,
  which the person names separately. A person can name a different program or turn assistance
  off at any time, which ends the holder's role at once.
- **FR-005**: A holder says which kinds of suggestion it offers; the compositor announces to all
  programs which kinds the system can take now (the capabilities of FR-021) and ignores the
  others. A kind nobody knows is ignored, never an error.
- **FR-006**: The recognizer's order is the value unless a suggestion changes it (FR-007). Neither
  role is needed for anything to work: without a holder, with assistance off, or with the
  holder gone, every requirement of specs 003 to 005 holds as it says without assistance.

### The deadline, and writing never waits

- **FR-007**: A round gives the assistant a **deadline** for a rerank (default 100 ms, never
  more than 250) counted from the round's start. The value of the pause is held until the
  deadline at most; after it the recognizer's order stands and a later rerank is ignored. No
  stroke, no raw or neatened ink, no preview and no live reading waits for a role holder, ever;
  a holder that is slow, hung or gone costs the person its suggestions and nothing else. Popups
  are not held to the deadline: they may come while the round is current.
- **FR-008**: Staleness: a round names the region's value it was made from, and the
  compositor applies a suggestion only while that is still the region's value (and, for
  correct, predict and restyle, no stroke has been written in the region since the round). A
  suggestion that isn't current is ignored, never applied late.

### What an app and a region decide

- **FR-009**: An app, per region, can refuse each of: reranking, any popup, predictions,
  corrections and restyle. Refusing applies from the next round. Without an app's say,
  everything the person has on is allowed. A refused kind is never sent a round for, and a
  suggestion of it is ignored.
- **FR-010**: An app needs no change to be assisted: a region's value changes as it does for any
  edit (spec 005 FR-017, FR-018). An app that takes made ink says so; one that doesn't
  gets words set in the person's font as for an edit, and no restyle. An app that doesn't know
  this spec sees nothing of it but its region's value.

### Suggestions

- **FR-011**: **Rerank** names an order of the round's readings. The compositor applies it as the
  region's value and candidates without the person's act, as the recognizer's own order would
  have been: it changes no ink and no word, and takes nothing away from the candidates. A rerank
  that puts first a reading whose ink score is more than a margin below the best reading's
  (documented with the recognizer) is not applied. Whether the person left the value as chosen
  is reported as an outcome (FR-016).
- **FR-012**: **Correct** names the words of a reading and text to replace them. **Predict** names
  text to add after the reading's last word. **Restyle** names words, a style and the
  values of its parameters and changes only how their ink is drawn. All three carry **text and
  names only**: no strokes, no geometry. They
  change the region only when the person accepts them (FR-014), never by their arrival.
- **FR-013**: A correction is offered only when the ink supports it: the recognizer's fit of the
  strokes of the words to the new text passes the check of a pick (spec 001, a pick of a candidate
  it stores as it is), so a correction never turns ink into text it can't be. A restyle has no
  check by the recognizer: the text is the region's value and stays authoritative, and styled ink
  is never read again, at any time (only the person's new strokes are). Whether made ink is
  legible is the style maker's own matter. A correction that fails its check is ignored and the
  person sees nothing.
- **FR-014**: **Nothing is replaced without acceptance.** The person accepts a suggestion by
  tapping its popup, or by whatever the holder's own interface offers for it (it tells the
  compositor). A prediction and a preview never become part of the value before. The popup the
  holder draws is only a picture of the suggestion; refusing it, ignoring it or writing on
  leaves the region as it was. A mode that applies suggestions by itself is a later setting
  of the person's own, off by default, for a named kind and a margin; this spec defines none.
- **FR-015**: **Popups.** The holder draws the popup; the compositor places it next to the word's
  box (or after the last word for a prediction), outside the writing, on the side with room, at a
  position the panel shows without a reflow, never over the person's strokes, taking no
  keyboard focus and showing nothing animated, and it closes it at the next stroke, when the
  round is over or the region refuses popups. A popup takes pen and touch input for itself and
  reports to the holder. No popup comes while the pen is down, and a popup that doesn't fit is
  not shown.
- **FR-016**: Each suggestion is handled once: it ends with an **outcome**, always one of
  accepted (the person took it; for a rerank, left it as the value), rejected (the person
  turned it down, took another candidate or corrected the value) or ignored (it never reached
  the person or wasn't applied, with a reason: stale, late, refused, not offered, assistance
  off, nothing to accept, did not pass its check). The holder receives it; it is the
  signal the holder learns from. Outcomes carry no text of the person's beyond what the holder
  itself sent.

### The style maker

- **FR-017**: The **style maker** takes text, a **style** and the values of its parameters, a scope
  (pieces of words, a word, a line, a paragraph or a region), the size and box the text is meant
  for and the person's writing size, and returns **pieces**: strokes or filled shapes (as set words'
  outlines, spec 005), each saying which part of the text it stands for (a word, several, or part
  of one: an i-dot replaced by a drawing), with its bounds, which may exceed the word's box (an
  initial over several lines), and optionally a colour (a panel without colour shows a grey; this
  spec reserves colour and defines no animation). The region decides about clipping and layout.
  A style is opaque: an id, a name and the parameters the style maker itself declares (a type, a
  range, a default and a label each), which the system's own interface shows; the system gives no
  meaning to an id or a parameter, and there is no common strength. Today the style maker may draw
  the words from the person's font; a generator (spec 007) can write them in the person's style.
  Suggestions never carry ink: pieces are made only for a suggestion the person accepted, and
  by the style maker alone. Restyle is offered only for a style some style maker declares;
  correct and predict are shown set in the font without one. What styles there are, and whether a
  holder is there, is announced (FR-021); it answers with a failure for what it cannot make.
- **FR-018**: **Made ink is marked** wherever it is kept or passed on, and is never a sample,
  never part of adaptation, the letter model, the style, base training or a contribution, and
  never taught to a generator or the recognizer (spec 007 FR-028, FR-029). Reports of accepted
  suggestions follow spec 005 FR-013 and FR-014: an accepted correction counts as the person's
  correction of the reading, and stores the person's own strokes with the text only if they fit it,
  never the ink the style maker made. A predicted word has no ink of the person's and stores nothing.
- **FR-019**: **The person's ink is kept, and restoring it is the handwriting side's.** An accepted
  correction, prediction or restyle never removes the strokes of the region: its words are shown
  set in the font or as made ink in their place (as spec 005 FR-030's display does); the strokes
  and the value stay. Erasing or writing over a styled piece acts on the person's original strokes
  it stands for. The region's saved state (spec 005 FR-025, the opaque state the app already
  keeps) carries the person's original ink beside its styled form: for each styled piece the
  original and the current style only, no history, within the saved state's size limits. The app
  keeps no undo state of its own. **Restore** is one request on the region, offered to the person
  by the system's interface (the assistant's holder), never by the app; it shows the person's own
  ink again, exactly as written. An app that does not keep the saved state loses restore, and
  nothing else. The app is told which pieces are made ink, so it can draw them and show which
  they are on request (spec 007 FR-024).

### Where words come from

- **FR-020**: The dictionary, the learned words and the text before the field are the assistance
  role's. The recognizer reads the ink with its character model and without a word list; a
  reading that is a word and one that isn't compete by their ink alone. The recognizer exposes
  the ink readings assistance needs (FR-001) and takes no part in which words are likely.
  What a holder learns (from outcomes, the person's typing, the keyboard's learned words)
  stays with it, in the person's data, never leaves the device (shell spec 006 FR-008),
  and is removable and listed in Settings as the person's words are. Private fields teach
  nothing.

### Availability

- **FR-021**: The capabilities the system announces to every program (spec 004 FR-003) say whether
  an assistant holds its role with assistance on, which kinds can be taken (rerank, popups,
  predict, correct, restyle) and whether a style maker is there, and they change as these do.
  An app that finds assistance not available decides for itself; a system without the
  interface behaves as spec 005 says.

### Cost

- **FR-022**: No round, no text and no scoring is computed beyond what reading already costs when
  assistance is off, a region refuses it or the field is private. A round costs the
  recognizer only the extra readings it already makes for candidates (spec 001's
  candidates, up to 16), and none while the pen is writing. No holder is started by the
  compositor, and none keeps the panel awake.

## Key entities

- **Round**: one piece of writing's readings at a pause, with the field's text before it, type
  and languages, a deadline and the value it was made from (FR-002, FR-007, FR-008).
- **Reading**: text, a score and an ink-only score, origin, and per word its strokes, score and
  size (FR-001).
- **Suggestion**: kind (rerank, correct, predict, restyle), the words it concerns, text only,
  and a number the holder gave it (FR-011 to FR-013).
- **Outcome**: accepted, rejected or ignored, with a reason when ignored (FR-016).
- **Role**: assistant or style maker; held by at most one program, named by the person
  (FR-004).
- **Refusals**: a region's say per kind (FR-009).
- **Piece / made ink**: a stroke or filled shape of the style maker, marked, naming what it
  stands for, shown in its place, never the region's own strokes (FR-017 to FR-019).

## Contracts

| Contract | Owned / consumed | Version | Spec location |
|---|---|---|---|
| Assistance interface (rounds, suggestions, outcomes, popups, the style maker, a region's refusals) | owned (this repository specifies it; its protocol definition is owned by GlassineOS/protocols) | new, draft, then version 1; every feature optional, unknown kinds ignored | this spec |
| Recognizer contract: readings with comparable scores and per-word strokes; reading without a word list | owned by spec 001, a minor bump | next minor | docs/recognizer.md |
| Handwriting service's channel between compositor and service (readings out, made ink reports) | owned | additive | docs/service.md |
| Pen interface with writing regions (a region's value, words set in the font, made ink shown) | owned by specs 004, 005 and 007, consumed | additive | spec 005; spec 007 |
| Dictionary, learned words and the text before the field | owned by the input layer (the shell's keyboard and predictor); consumed by the assistant | — | shell spec 006 |
| Person's font and generator | owned by specs 003, 007, consumed by the style maker | — | specs 003, 007 |
| Settings page naming the programs for the two roles and turning assistance on | consumed by the shell's settings app | — | shell specs |
| Identity of programs and of apps | consumed (the compositor) | — | spec 004 FR-001 |

## Device scope and risk

Device-neutral. No device risk: nothing flashes or touches boot, recovery or updates. User
data: what is handed to the assistant is the text of the person's writing, so it is off
until the person names a program, never sent for private fields, and never leaves the
device; the assistant's own store (learned words) lives with the person's data and follows
the shell's rules on learned words. A popup is panel content: it must not cost a full refresh.

## Acceptance

Host level, with a stand-in assistant and a stand-in style maker:

- with no holder, with assistance off, and with a holder that never answers, every host
  acceptance test of specs 003, 004 and 005 passes unchanged and the value comes within the
  deadline of the recognizer's reading;
- a stand-in assistant that answers a rerank within the deadline changes the value to the
  chosen reading; one that answers after it changes nothing, and is told ignored (late);
  a rerank that would put first a reading beyond the margin is not applied;
- a private field (each purpose and hint), a region that refuses all kinds, and a region in
  text mode send nothing to any holder, not even a round without text, and no outcome comes;
  a region that becomes private ends its round;
- a program that is not the named one, a second holder and any program while assistance is off
  get the role refused, and the same for the style maker; naming another program ends the
  holder's role at once;
- no application id, region name, points or neighbouring regions' text appear in anything sent
  to a holder;
- a correct, predict or restyle suggestion changes nothing until accepted; with accept, the value,
  the words' display and the saved state are as for an edit (spec 005), the strokes stay, and
  a restore gives the person's ink back exactly as written, from the saved state alone (no
  history, no app undo state), and an app that lost the saved state gets none; after the next stroke, suggestions
  of the old round are ignored (stale);
- a correction the ink doesn't support is never offered; styled ink is never read by the
  recognizer, and erasing or writing over a styled piece acts on the original strokes it stands for;
  pieces larger than the word's box, shape pieces and a colour are passed on, and the region
  decides about clipping;
- accepting a correction reports as the person's correction under spec 005 FR-013, a
  prediction and every made piece are never stored as a sample, and no made piece
  reaches adaptation, the letter model or a contribution;
- an app that refuses a kind gets none of it; one that doesn't take made ink gets set
  words and no restyle; an app on a version of the pen interface from before this spec
  sees only changed values;
- each suggestion ends with exactly one outcome; unknown kinds, reasons and capabilities are
  ignored without an error;
- the capabilities announce the roles' presence, the kinds, and the style maker, and change when
  a holder comes or goes.

Product level: in the images acceptance suite, with the reference assistant installed and named
by the test user, a demo app with a field writes a misread word that comes out right, a
correction popup that is accepted and restored, and a refused field that gets none.

## Out of scope

- Live neatening and its point shifts (spec 003, 004): not a suggestion.
- The assistant's own models, dictionaries and ranking; the interface does not care how it knows.
- Applying suggestions without the person (an automatic mode): a later setting of the person's.
- Network access for either role; both run on the device and open no connection.
- Assistance for typed text: the keyboard's prediction (shell spec 006) stays as it is.
- Assistance on a surface without regions.
- Generating ink as training data or as the person's samples.

## Open questions

1. **Where the learned words live.** *Pending the user's confirmation.* Today the recognizer reads
   the keyboard's learned words (shell spec 006 FR-008) read only. With the word list gone from
   the recognizer, the learned words are only the input layer's. **Recommendation:** they stay
   in the shell's learned-words store as they are (one list for typing and for writing,
   removable in one place), the assistant reads and writes it through the predictor's own
   contract, and the recognizer stops reading it.
2. **Rerank without a tap.** FR-011 applies a rerank by itself because it only chooses
   among the recognizer's own readings. **Recommendation:** keep that, measure how often
   people undo it (the rejected outcomes), and move it behind a tap only if rejected passes
   one in five.
3. **The deadline.** **Recommendation:** start at 100 ms with a hard cap of 250 ms (FR-007),
   measure the holder's time on the device, and lower it if the pause feels held; the
   value of the pause is the only thing it delays.
4. **Who holds the roles in the images.** **Recommendation:** the assistant role is held by
   the shell's predictor program grown into one program with a role (one dictionary for
   typing and writing); the style maker role by the handwriting service, which already has the
   person's font and, later, the generator, joined through the same interface so the
   compositor sees one contract.
5. **Restyle when the person's own ink is the better.** **Recommendation:** offer restyle only
   for a style the person chose and parameters they set, never by itself; revisit once the generator (spec 007) exists and its likeness can be measured.

## Assumptions

- A round can reuse the readings the recognizer already makes for candidates; asking the
  recognizer for up to 16 costs a few milliseconds more than the 5 of spec 004.
- The compositor keeps the readings of the current round for as long as it is current.
- Panel popups can be drawn in one refresh near a word without a full-panel refresh.

## Success criteria

- **SC-001**: With the reference assistant on, word accuracy on the project's fixed test set is no
  lower than the figure published with the previous release, for each language the test set has.
- **SC-002**: A value is delivered no later than the recognizer's reading plus the deadline,
  whatever the holder does (hung, slow, gone), and with no holder no later than without this
  spec.
- **SC-003**: A popup is on the panel within 600 ms of the round's start, never while the pen is down.
- **SC-004**: Accepting, rejecting or restoring redraws only the words concerned: no
  full-panel refresh and no reading of the region's writing again.
- **SC-005**: In host tests no private field's text, no application id and no stroke points
  reach a holder, over every purpose and hint and every kind.
- **SC-006**: After any accepted and any restored suggestion the region's strokes are the strokes
  written, byte for byte.
- **SC-007**: No made piece becomes a sample or a contribution (host tests, as spec 007
  SC-009).
- **SC-008**: A developer can make an existing region app take refusals and made ink from the
  documentation alone in under a day.

## Design boards

Needed in GlassineOS/ui `designs/handwriting` before implementation, each in portrait and
landscape: a correction popup next to a word, and a prediction popup after the text, placed on
the side with room; a popup that cannot fit; an accepted word shown set in the font and as
made ink, with the way to restore the original and "Show made" (spec 007 FR-024); the
handwriting settings with the assistant and style maker rows (named program, off) and the
person's words; the assistant's own settings for learned words as the shell shows them.
