# Feature Specification: A warm handwriting app

**Feature Branch**: `spec-warm-handwriting-app`
**Status**: Draft
**Input**: The handwriting app has grown into a place of tabs, counts and settings that serve
the recognizer's training. This spec changes how the app approaches the person, not how it
looks (the look stays the GlassineOS look): it opens like a welcome, not like a dashboard;
the pleasant things (neatening a line of writing, seeing text in their own hand, choosing their
nicest letters) are the front door; writing is rewarding in itself; and the learning that
follows from it is reported honestly as progress, never handed over as a task. One thing comes
first: the person writes their alphabet, every character on its own, and writing in their hand
opens when it is full.

## Context

The apps built on specs 002, 003 and 007 hold everything a person's handwriting can do, and
every screen shows a good part of it: sample counts, coverage tables, adaptation runs, font
rebuilds. Someone who opens the app for a nice moment with their handwriting meets the
machinery first, and writing sits a few levels down. Nobody opens an app to
help train a recognition model; people write when writing is pleasant and gives something back.

The recognizer and the person's hand do learn from real handwriting, and that does not change.
Measured on the device, a few dozen real samples already give a noticeable gain and the next
hundred keep adding to it; lines the generator writes (spec 010) do not take the place of real
samples. So the app must still gather real handwriting at that scale, but as a by-product of
things people want to do, and it must say when the learning got somewhere because it did.

This spec is about approach and manner: what the app says and offers first, how it invites, how
it reports. Visual design is the GlassineOS UI's; what is decided here is the content, order
and tone of what a person meets. The sample, adaptation, font, neatening and generator machinery
stays as specs 001, 002, 003, 006, 007 and 010 define it; this spec says what is in front and
what is a step behind.

| Term | Meaning |
|---|---|
| home | the page the app opens on |
| invitation | one thing the app suggests doing right now, with a plain reason, never a task list |
| play | a short, self-contained thing to do with the pen or with ink: neaten, choose nicer letters, write a prompt, see text in your hand |
| note | a short, warm message the app gives after something real happened or when something would do better with a little care |
| progress note | a note that something got measurably better |
| attention note | a note that something would do better with a little of the person's time |
| workshop | the pages that show the machinery in detail (samples, coverage, adaptation, contribution, other writers) |
| alphabet | the characters of FR-031, each written on its own by the person; full when every one is |
| classic writing mode | spec 002's prompted writing session, kept as one optional part (FR-030) |

## User scenarios

### Scenario 1 – Opening the app (Priority: P1)

**Given** the app is opened on any day, **When** home appears, **Then** the person is greeted in a
sentence or two, as if by someone glad to see them, and offered one invitation and a short row of
the things the app is for: "Write" and "My letters". There are no counts, charts, tables, error rates or settings on home. Everything else
is a step away and reachable from the same place every time.

**Given** the person has opened the app before, **When** home appears, **Then** the greeting and
the invitation differ from the last visit's where there is anything to vary, and never refer to
what they wrote.

### Scenario 2 – Write (Priority: P1)

**Given** home, **When** the person taps "Write", **Then** a large blank area is ready for the pen at
once, with no on-screen keyboard. They write whatever they like, and when they pause the writing is
shown back as the strength under the area says (spec 003 Scenario 4): the original, or neatened at
three strengths and at the neatest. Beside the strength sits one switch, "Redraw in my hand" (specs 003
and 007): turned on, the writing area shrinks in one repaint to make room for a second area, the mirror,
under it, where the writing is read and drawn fresh in the person's own hand, in the style they picked;
the writing area keeps showing their ink, neatened at the chosen strength as before, and the same strength
applies to the mirror's drawing, so the two combine. Next to it sits a second switch, "Generator": the same
mirror, but the text is written by the handwriting generator in the person's hand, and the ink appears while
it is written, like someone writing. Only one of the two is on at a time. The page remembers both choices. They
are soft controls, not a settings page.

**Given** the writing was read, **When** the recognizer was unsure of some words, **Then** a strip
under the area offers the other readings with one tap each, and the person puts a word right or leaves
it as read. With the redraw on the strip also offers other readings of the text and the next word likely to
follow (spec 008); a tap changes the text, and the drawing in the mirror changes with it: the ink in the
writing area is not cleared. Nothing changes until the person taps: a choice is a suggestion, never an edit.

**Given** the redraw is on, **When** the person writes more, **Then** the new ink is neatened after the pause
as ever, and the mirror draws the text again with the new words.

**Given** the person wants to type or edit with the redraw on, **When** they tap the keyboard control,
**Then** the on-screen keyboard opens on the text and edits it; the control to go back to the pen is as
near. The keyboard control is shown only with the redraw on, and the keyboard never opens by itself.

**Given** the person's alphabet isn't full yet, **When** they look at the redraw switch, **Then** it is
off and cannot be turned on, one sentence says that it opens when their alphabet is full, and leads
straight to the next empty place in "My letters" (Scenario 4).

### Scenario 3 – Something to write, and what is kept (Priority: P1)

**Given** the person wants something to write, **When** they tap "Give me something to write",
**Then** one prompt shows above the area (FR-010), with "Another one" next to it, and the area stays as
large; without a prompt the page is an open sheet.

**Given** writing on the page, **When** the person taps Save, **Then** the picture, as shown, is kept as
ink in their own files; **When** they tap Discard, **Then** the page is cleared and nothing of it is
learned. A small line under the strip always says in plain words what will be learned from the page
(FR-020), and with learning off, that nothing is.

### Scenario 4 – My letters (Priority: P1)

**Given** the person has written no letters yet, **When** they open "My letters", **Then** the first
writing page is there and takes the pen at once: a dozen characters, each with generous space to write
it a few times side by side, as large as they always write. They turn the page when they are ready;
nothing moves on by itself. They can stop anywhere and go on later where they stopped.

**Given** some letters are written, **When** the person opens the overview, **Then** they see their whole
alphabet at one look, in their own ink, all scaled down alike and on shared lines, so a letter that is
too large, leans or is simply off stands out; characters not written yet are faint.

**Given** the overview, **When** they tap a letter that feels off, **Then** the writing page it is on
opens with that letter marked; they clear it, write it again in the same generous space, and are one tap
from seeing it among the others.

**Given** the last empty place is filled, **When** the sheet is full, **Then** the app shows the
whole alphabet in their hand and says what opened: "Redraw in my hand" on the Write page, and the prompts that need the whole alphabet.

**Given** a full alphabet, **When** the person opens "My letters", **Then** it opens on the overview:
their alphabet, hand-written, changing as they choose, not a table. Two plays are one tap
away: "Which one is nicer?" (two of their own versions side by side, one tap, "both fine", "skip")
and "Write your best" (one letter or short word at a time, unhurried). A letter chosen or newly
written appears in the sheet, and in the sentence shown on the page, the moment it counts, so the
person sees their hand change under the pen.

### Scenario 5 – Writing is its own reward (Priority: P1)

**Given** a full alphabet, **When** the person taps "Give me something to write" and the app offers a prompt, **Then** the prompt
is something pleasant to write for its own sake: a line of verse or a proverb to copy out, a tongue
twister, a made-up word to give a meaning, a list to invent ("five names for a cat that doesn't
exist"), a few lines to write as slowly as they like, or simply an open sheet. Each finished piece
is given back at once as something to enjoy (neatened, or set in their hand as a keepsake), before
anything is asked of them.

**Given** joined writing that was divided into its letters in the wrong place, **When** the person
looks at the piece letter by letter, **Then** they can put the division right with a tap (spec 003
FR-049).

**Given** any prompt, **When** it is read, **Then** it asks for nothing about the person: no names,
places, dates, relations, health, work, money or opinions, and it never builds on what they wrote
before (FR-011).

### Scenario 6 – It got better (Priority: P1)

**Given** the recognizer's adaptation was kept because it read the person's held-back real samples
better than before (spec 002 Scenario 3), **When** they next open the app, **Then** a progress note
says so in one warm sentence with the real size of the gain ("it slips about 1 word in 10 less on
your writing now") and one way to see more if they want it.

**Given** their font took in letters (new characters now in their own hand, or a chosen version
that changed how a letter looks), **When** they next open the app, **Then** a progress note shows
those letters, drawn from their font, not a number.

**Given** nothing measurably improved since the last visit, **When** they open the app, **Then**
there is no progress note.

### Scenario 7 – It could use a little help (Priority: P2)

**Given** the recognizer reads some characters clearly worse than the rest, or the person's recent
writing of a letter no longer resembles the version their font uses, **When** the app next invites,
**Then** it may turn that into an invitation to a play ("q and y are still shy, want to write them
together?") that goes straight into the play, never a count of what is missing and never in the
manner of a reminder.

**Given** the person says "Not now" or ignores it, **When** they return, **Then** the same need is
not raised again for days, and there is no badge, no nagging, no streak and no loss for staying away.

### Scenario 8 – Samples, learning and contributions is a step behind (Priority: P2)

**Given** the person wants the detail, **When** they open the workshop from home, **Then** they find
what specs 002 and 003 give them: the samples, coverage, adapting on request with its before and
after, contribution, other writers, the font page and its alphabet. These pages work as those specs
say and lead back to home. The workshop is a place to go to, never the place the app opens in.

### Scenario 9 – Classic prompted writing, if wanted (Priority: P3)

**Given** the person wants to write prompted samples deliberately, **When** they open the workshop,
**Then** spec 002's writing session is there as before. It is not offered as an invitation and is
not on home (FR-030).

### Scenario 10 – Everything stays here (Priority: P1)

**Given** any use of the app, **When** the person looks for what the app knows or sends, **Then**
one plain line on home's quiet side, and the same in the workshop, says that everything they write
stays on this device and nothing leaves it unless they choose to contribute (spec 002).

## Edge cases

- First visit, no samples: home greets and offers "Write" and "My letters"; "Redraw in my hand" on the Write page says that it opens
  when the alphabet is full (FR-032). No empty tables.
- The person never fills the alphabet: "Write" stays theirs to use for as long as they
  like, and the recognizer learns from what they confirm there. What is closed doesn't remind them.
- A character the person never uses: it has its place like the rest; the alphabet holds only everyday
  characters (FR-031).
- The person takes up another language: its further characters join the sheet as empty places and
  are offered as a play; what has opened stays open.
- A written letter is deleted later: its place is empty again and what has opened stays open. Erasing
  all samples empties the alphabet and closes the doors of FR-032 again.
- The recognizer is unsure of most of a sheet: the sheet is still neatened where it can be; the
  unsure words are offered for correction a few at a time, and "Leave it" is as easy as correcting.
- The person only ever uses one play: the others stay one tap away and are not pushed in a rotating
  carousel; the invitation changes, the doors don't.
- Generated lines or generated ink exist: they never count towards samples, letters, progress or an
  attention note (FR-018, FR-024), and nothing is described as the person's writing when it was
  generated.
- Learning is off (spec 001 FR-010): neatening works as it can; letters can't be kept, so the
  alphabet doesn't fill and "My letters" says why; with a full alphabet from before, "See it in my
  hand" works and the Write page gives its piece back as usual and keeps nothing; no progress or attention note appears,
  and the app says once, in its own words, that it is not keeping what they write (FR-019).
- The generator or the font isn't installed or ready: the doors that need it say what they will do
  when it is, and offer what still works, with no error wording.
- A prompt's text can't be set in the person's hand (characters the font has no letters for): the
  prompt is replaced; the person is not told it failed.
- Very small windows, large text, turned screen: home keeps its greeting, its invitation and its
  doors and moves the rest to following pages as the app's pages do (spec 002 FR-026).
- A guest writer (spec 002) uses the app: they get the greeting, their own alphabet to write first if
  they like, the Write page with its prompts (the strengths from Original to Neatest, no redraw and no keyboard, which are the owner's), which is open to them from the start, and the way to finish; nothing of the owner's progress, letters or notes is shown to them.
- Two notes are waiting: they are shown one at a time, the most recent first; they never pile up as a
  list on home.

## Requirements

### Home

- **FR-001**: The app opens on home, which has: a greeting, at most one invitation, the doors (FR-004)
  and, apart and quiet, the way to the workshop and the line of FR-029. It has no count, chart,
  table, error rate, coverage figure or setting. A waiting note (FR-021 to FR-026) appears on home,
  one at a time. Home may carry the voice's decorations (FR-006c).
- **FR-002**: The greeting is a sentence or two in a warm, plain voice: welcoming, caring,
  unhurried, with no sales manner. It varies with the time of day and with how long the person has
  been away, from a shipped set of wordings in each language the app is shown in. It never mentions
  what the person has written or any person's name (not even their own), and never asks a question
  whose answer the app would record: it may invite ("Want to write a few lines?"), and the person's
  answer is the pen.
- **FR-003**: The invitation is the one thing the app thinks would be most enjoyable and useful now.
  It gives its reason in a plain sentence, goes straight into the play when tapped, and can be turned
  down with "Not now" (FR-023). When nothing is pressing, it is a pleasant open one ("Want to write a few lines?").
- **FR-004**: The doors are, in this order, **Write** (phrase: "Neat, or in your own hand") and
  **My letters**. They are laid out as a grid of two columns of large tiles (one column on a window too
  narrow for two), each tile a large icon of its own, a faint watermark of its own, the door's name and
  one short human phrase saying what is behind it. A door opens its play within one touch and leads
  back to home with one touch; a door that isn't open yet (FR-032) says so in its phrase. No door is
  hidden behind a menu or "More". The whole tile is the touch target.
- **FR-005**: The app has no tab bar. Home is the one place from which everything starts; the
  workshop (FR-027) is entered from it and leads back to it.

### Plays

- **FR-006**: "Write" is spec 003's neatening on an open sheet (spec 003 FR-042), ready for the pen the
  moment the door is tapped. It goes through the neat ink layer as any app's ink does. Under the writing
  area one soft control of five steps sets what the page shows back: **Original**, **Light**,
  **Medium**, **Strong** and **Neatest** (spec 003's strengths), and beside it a switch, **Redraw in my
  hand**, reads the writing and draws it fresh in the person's own hand (FR-008). The two are
  independent and combine: the switch decides whether the mirror is there, the strength how tidy the ink
  and the mirror are. The page remembers both. Nothing else opens.
- **FR-006a**: "Write" is one page, with only what it needs, and it gives the writing area the most
  height the screen can: a one-line head instead of a large title with a sentence, and the controls
  under the area in as few rows as they fit in. Top to bottom: the head, the prompt when one is shown
  (FR-010), the area, with the redraw on the mirror under it, the suggestion
  strip (FR-008a), the line of what will be learned (FR-020), the strength control with the redraw
  switch, the keyboard control (only with the redraw on), "Give me something to write" with "Another one", and Discard and Save. On a
  portrait screen the writing area is at least a third of the window's height with the longest prompt
  shown, and on a turned one it is the larger part of the width; with the redraw on, the mirror takes
  the rest of that region (the area keeps its least and about 58% of the region, the mirror at least an eighth
  of the window's height), the controls are split in pages before either gives way, and the change is
  one repaint, with no animation.
- **FR-007**: **Save** keeps the picture as shown (with the redraw off the ink as shown, original or
  neatened; with it on the mirror's picture, the text in the person's hand, and the button says
  "Save redrawn") as ink in the person's own files and clears the page. **Discard** clears the page and
  nothing of it is learned. Neither is required to continue: leaving the page leaves it as FR-020 says.
  Save does not change what is learned: learning (FR-020) is the same with or without it.
- **FR-008**: "Redraw in my hand" is spec 003's write-along and spec 007's Autograph in your hand on the
  Write page: the person writes with the pen in the writing area (spec 005); what is read is drawn in their
  font, in the style they picked, in the mirror below it, which shows only that. Its lines stand at the
  height of the writing area's lines (scaled to the mirror's height), and each line begins where it was
  written. The strength applies to the drawing: Original draws each line where and how level it was written,
  and with more strength it moves toward the guide line and the left margin, to the evenly set line at
  Neatest. Letters that are not yet really the person's own are drawn softly marked (spec 003 FR-030). The
  switch needs a full alphabet (FR-032), is not shown to a guest, and opens no on-screen keyboard: that is
  only its own control, shown only while the switch is on, for typing or editing the text the mirror shows,
  and closing it brings the pen back. The style row belongs to the workshop's font page.
- **FR-008b**: "Generator" sits beside "Redraw in my hand", looks the same, and has a short plain name. Only
  one of the two is on at a time; turning one on turns the other off, and both use the same mirror, which takes
  the same room from the writing area. With "Generator" on, after the pause the text that was read is written
  by the handwriting generator (spec 007) in the person's own style (their samples, as spec 010 chooses them)
  into the mirror. The ink shows while it is made: a new stroke appears as soon as it exists, never only
  after the whole line is done, at the speed of a pen when the generator is faster than that and at its own
  speed when it is slower. Words are set one after the other along the lines, each where it begins and never
  moved afterwards. The model's own result is shown as it comes: one try, nothing chosen among tries and nothing
  corrected afterwards. A new reading, a choice taken on the strip, or the pen touching the area stops what
  is being written at once, and nothing of the stopped text shows after a new one begins. While it writes, the
  pen never lags or flickers because of it: only the mirror is repainted, a few times a second, and the
  generator runs with less priority than the pen and the display. What the generator writes is only a picture
  on the screen: it is not a sample, is not stored, is not sent to recognition and is never learned from
  (spec 010 FR-010); what the area stores and what is sent to read it are the same with the switch on or off.
  The switch needs the generator installed and enough written prompts for a style (spec 010 FR-003), is not
  shown to a guest, and says what is missing when it is not yet open. "Save redrawn" saves the picture the
  mirror shows.
- **FR-008a**: The page's **suggestion strip** is always where the unsure words (FR-020) are put right;
  a tap on one of their other readings corrects the reading. With the redraw on it also uses spec 008 as an
  app that shows the person's writing as text: the recognizer's readings of the writing (spec 001, the
  ink's own reading with scores) go to the assistant (the keyboard's predictor, shell spec 006) as a
  round, and what it answers is shown as choices: the other readings ordered by the assistant, each as
  the word or words that differ from the text, and the next words it predicts. A choice is taken by a
  tap: a next word tapped is added to the text, and a correction replaces the word in it; the writing
  stays in the area and the drawing in the mirror changes (what is learned stays from the person's own strokes, FR-020). New writing after a choice follows the text. The strip is stale when the writing or the text changed since the round
  (spec 008 FR-008) and then goes. It never holds up the pen or the reading (spec 008 FR-007): an
  assistant that is slow, missing or off costs the choices it would have added and nothing else (spec
  008 FR-006). It is not shown for text the person types. Its slot has the same height whatever it holds
  (FR-006b).
- **FR-009**: "My letters" is the person's alphabet (FR-031), in two views: **writing pages**, the only
  place its characters are written (FR-034), and the **overview**, the sheet that only shows them
  (FR-035). It opens on the writing pages while nothing is written yet, on the overview after that, and
  each view is one tap from the other. The sheet changes as plays finish (FR-013, FR-014). The detail pages of spec 003 (a letter's ways, its samples) are a step behind a
  letter, in the workshop, and not part of the sheet.
- **FR-010**: "Give me something to write" is a small button on the Write page. It shows one prompt at a
  time above the area, from a shipped, varied set (FR-011), with "Another one" next to it; the prompt
  can be put away again, and without one the page is an open sheet. Every finished piece is given back
  as something to enjoy (neatened, or in the person's hand) before anything is asked of the person
  (Scenario 5). No piece is rated, scored or compared.
- **FR-011**: No prompt, greeting, invitation or note asks the person for personal information or can
  reasonably be answered with it: no names, places, dates, relationships, health, work, money,
  beliefs, opinions or daily facts. Prompts are made of verse and prose that may be shown and copied,
  invented words and lists, tongue twisters, shapes and patterns, and open sheets. The text of what
  the person wrote is used for nothing but recognition, neatening and the samples below: it is never
  interpreted for meaning, topic, mood or behaviour, and no prompt, greeting or note is shaped by it.
  Prompt choice may use which characters are weak (FR-014), never what the person wrote about.
- **FR-012**: Every play can be left at any moment with nothing lost or owed, and has a visible way
  to skip its current step. Nothing in the app is timed, ranked or counted against the person, and only
  the alphabet (FR-032) has to come before something else.

### How every page is laid out

- **FR-006b**: Every page is built from the same three kinds of region, top to bottom: a **head** of
  fixed height (the app's head and, on a page that is not home, the row with the way back), **fixed
  controls** (rows of buttons whose number does not depend on the person's data), and exactly one
  **flexible region**, which is the writing area on a writing page or the page's body on any other.
  The flexible region takes whatever height the window has left after the fixed regions, and the
  window never takes it from the content: what appears or disappears later (the suggestion strip, the
  unsure words, a message, a note, a long prompt) is drawn in a slot of a fixed size or inside its
  own region's budget, never above or below the window. A slot shows what fits in its size and the
  rest behind a "more" control that turns its pages. A body longer than its region is shown in pages
  (the page's place and the way to the others stay on screen), as at a larger text size. On a
  window of the least supported size (a portrait window of 640 × 800 and a turned one of 936 × 650
  design pixels), on every page and in every state, nothing is drawn outside the window, no touch
  target lies partly or wholly outside it, no two touch targets overlap, and the writing area keeps
  its least height (a third of the window's height upright; on a turned window the larger part of
  the width) with the longest prompt, the most unsure words and the most choices shown. The writing
  area does not change size or place when choices, messages or notes appear and go.

- **FR-006c**: The pages carry the decorations of the voice in use (GlassineOS UI): a large faint
  watermark in a surface's corner or centre, the voice's divider in place of a plain rule between
  parts, the voice's fastener on the invitation, and an accent in an empty place on home. A decoration is
  one flat light tone (no texture, no gradient, nothing that dithers on e-ink), sparse (at most one
  watermark per surface and one accent per page), and drawn under the page's content and clipped to
  its own surface, so that no text or touch target is covered by it and none lies outside it. Each door tile on home has its own watermark that
  shows what the door is for (a quill for writing, letterforms for letters), not the same mark on every tile. A voice
  that declines a decoration gets none. Decorations are never touch targets and never carry text or
  information.
- **FR-036**: The app speaks the device's language where a translation exists, else English. The language of
  the writing stays the person's separate choice (spec 002 FR-027), and stored and contributed data do not
  change with the interface's language.

### Choosing and writing letters

- **FR-031**: The **alphabet** is the letters of the languages the person writes prompts in (spec 002
  FR-027), small and capital, with the digits and the everyday punctuation and symbols: a shipped list
  per language, of no more than about 90 characters. Characters a hand writes alike are asked for once: the
  hyphen stands for the longer dashes (spec 003 FR-009). Each character is asked for and written on its
  own, several times side by side in one go, as many as make it covered (spec 003 FR-007). Only
  characters written on their own fill a place: which character the ink is, and where it starts and
  ends, is then known and not worked out. Letters written on their own before, in any mode, count. The
  alphabet is full when every place is filled. The places are filled in any order, and a place can be
  written again at any time.
- **FR-032**: **What the alphabet opens.** Until it is full, these are closed: "Redraw in my hand" and
  everything else that writes in the person's style (spec 007 FR-008), tuning (spec 007 FR-038), and
  prompts of words and sentences ("Give me something to write", and words and pairs in "Write your best"),
  because joined writing can only be divided into its letters well by comparing it with the person's
  own. The Write page (other than the redraw switch and the prompts above), "My letters" and the workshop are never closed. Where a closed thing is
  met, one sentence says that it opens when the alphabet is full and leads to the next empty place;
  no number of characters missing is given. Once opened, it stays open until all samples are erased.
  Guest writers have nothing closed.
- **FR-033**: Once the alphabet is full, the first prompts of "Give me something to write" are short words that
  between them hold the letter pairs the person's languages use most, so that their joined writing is
  learned early. They are worded as any other prompt, and can be skipped.
- **FR-034**: **Writing pages.** A page holds up to 12 characters (3 across and 4 down, or 4 across and 3
  down when turned). Each has a space of its own of at least about 45 by 35 mm, measured on the panel,
  with one baseline, the printed character small in its corner and no smaller boxes inside. A window with
  less room shows fewer characters on a page, never smaller spaces. Ink stays exactly where and as large
  as it was written. The person turns the pages; none turns by itself. A stroke belongs to the space most
  of it lies in, wherever the pen came down, so a space can be cleared on its own, all of its ink, without
  touching the others. The
  characters written side by side in a space are told apart by the gaps between them; where that isn't
  clear, the space stays marked as not finished, with a short word on why.
- **FR-035**: **Overview.** It shows one written version of every character, the one the font prefers (spec
  003), as the person's own ink, all scaled down by the same amount and set on shared baselines, in the
  order of the writing pages, on one page where the window has room. Characters not written yet are
  faint. Nothing is written in it. Tapping a character opens its writing page: an unwritten one ready to
  write, a written one marked so it is found at once. Every space of the page can be written in and cleared, as always.
  What was there before is replaced only by what they write after clearing it.
- **FR-013**: "Which one is nicer?" is spec 003 Scenario 2 as a play on its own: two of the person's
  versions, ink only, one tap, "both fine" and "skip"; nothing is scored or ranked on screen. It runs
  in short rounds that end on their own, and the letters it changed are shown in the sheet when a
  round finishes.
- **FR-014**: "Write your best" asks for one letter, pair or short word at a time, unhurried, taken
  from characters added to the alphabet since it was full, the characters the recognizer
  reads worst (spec 002 FR-004) and letters whose recent writing has drifted from the version in use
  (FR-025). The pieces are marked careful (spec 003 FR-001), and each letter newly made the person's
  shows in the sheet when the play ends.
- **FR-015**: The person's own choices (preferred versions, left-out samples) stay available as spec
  003 gives them. A choice never needs a sample count or a coverage figure to be made.

### Samples as a by-product

- **FR-016**: Real samples come from what the person does in the plays: the letters of their alphabet
  (FR-031), confirmed writing on the Write page (FR-020), careful writing in "Write your best".
  The rules of specs 001 and 002 apply unchanged: only confirmed writing becomes a sample, never ink
  from a private field, exact spans where the text was shown. Words written before the alphabet is full
  teach the recognizer at once; their joined letters teach the font and the style once it is. The plays tell the person once, plainly,
  that what they write may teach their device's recognizer and font and can be removed in the
  workshop.
- **FR-017**: Plays are chosen and written so that their natural output is the real handwriting the
  recognizer and the font need: varied characters (capitals, digits, punctuation, umlauts and the
  other characters of the person's languages), whole words and sentences as well as single letters,
  written quickly and carefully. The app never tells the person how many samples it wants.
- **FR-018**: Generated lines (spec 010) are not a source of samples for this app's purposes: they
  take no place in any play's output, count, note or target (FR-024), and whatever adaptation uses of
  them remains as spec 010 says. Where adaptation with generated lines does not read the person's real
  held-back writing better than without, it is not used.
- **FR-019**: With learning off (spec 001 FR-010) FR-016's by-product stops: plays still give their
  piece back, keep nothing, and the app says once that it keeps nothing.
- **FR-020**: What the page learns. Learning is independent of Save: it happens quietly when the page is
  saved, when it is cleared by finishing or by "Another one", and when the page is left; Discard is the
  one way out that learns nothing. It uses only the original strokes, never the neatened or drawn
  ones: words read with confidence, and words the person put right with a tap. An unsure word the person
  left as read is not learned. With a prompt that is a copied text (a verse or a tongue twister) the
  known text is the reading, checked as spec 002 FR-009 says. A small line of fixed height under the
  strip says what will be learned in plain words ("Learns 6 words. 2 unsure words are skipped."),
  updated as words are put right; with learning off (FR-019) it says that nothing is learned. No page
  is ever blocked on corrections.
### Notes: progress and attention

- **FR-021**: A progress note is created only from an event the device measured: (a) an adaptation
  kept because it read the held-back real samples better than the one before (spec 002 Scenario 3,
  spec 001 FR-009), or (b) characters that entered the person's font in their own hand, or whose
  chosen version changed (spec 003). A note says what happened in plain words and, for (a), the size
  of the gain in terms the person understands ("about 1 word in 10 fewer slips"), rounded down; a
  gain too small to mean anything is not announced. A note is never created for a generated line, an
  effort, a streak, an amount written or a guess.
- **FR-022**: A progress note about letters shows them, drawn from the person's font; a note about the
  recognizer shows no table and no percentage beyond its plain sentence, and leads to the workshop's
  before and after (spec 002 Scenario 3).
- **FR-023**: An attention note, or an invitation drawn from a need (Scenario 7), is created only
  from what was measured: characters the recognizer reads clearly worse than the rest of the
  person's writing, or letters where their recent careful writing differs clearly from what the font
  uses (FR-025). It is worded as an offer to play, names at most three characters and goes straight
  into the play (FR-014). A need that was declined or went unanswered is not raised again for at
  least 3 days and, once declined twice, for at least 14. The person can turn needs-based
  invitations off; home still greets and still makes the open invitation.
- **FR-024**: No note, invitation or door counts generated ink, and none shows how many samples the
  person has written or how many more are wanted (the sheet of FR-009 shows its empty places, without
  a count; the writing pages show which page of how many is open), nor scores, levels, streaks, badges, trophies or
  comparisons with anyone. Time away is never penalised and is mentioned only in the greeting's
  wording (FR-002).
- **FR-025**: A letter is stale when the person's recent careful writing of it clearly differs from
  the versions the font holds for it. The thresholds, here and for "reads clearly worse", are set on
  the host from recorded writing and are not shown to the person.
- **FR-026**: At most one note is shown at a time on home. A note is shown once and then becomes a
  short line in a "since last time" place in the workshop, where the person can see what changed; it
  is not repeated on home.

### The workshop

- **FR-027**: The workshop holds what specs 002 and 003 give as pages: Samples, Coverage, Adapt and
  its before and after, the versions before, Contribute, other writers, the font page with its
  alphabet and export, and the generated lines page of spec 010. These pages keep their content and
  rules; "Someone else writes" (spec 002 Scenario 7) is entered only from here, and no other page carries a button for it; here they are entered from home and lead back to it, and spec 002 FR-026's tab layout does
  not apply to them.
  The workshop's entries are a grid of two columns of narrow tiles (a small icon, the name and at most one
  short line each, the two switches and "Someone else writes" among them), so that the whole workshop is one screen on the usual
  windows, upright and turned, without pages.
- **FR-028**: Adapting is offered as spec 002 Scenario 3 says. In addition, when enough new real
  samples exist and the device is charging and idle, the app may ask the recognizer for an adaptation
  by itself and says nothing until the result is measured (FR-021). The person can turn this off in
  the workshop.
- **FR-029**: Home carries one quiet line, repeated on the workshop's first page, that says in plain
  words that what the person writes stays on this device and that nothing leaves it unless they
  choose to contribute (spec 002). The app sends nothing off the device and has no analytics about
  how it is used.

### Classic writing mode (separable part)

- **FR-030**: The classic prompted writing session of spec 002 (its Write page with prompt sets, Redo,
  Skip and Discard, and its guided introduction) is one optional part of the app. It sits in the
  workshop and is not offered as an invitation or on home. Nothing else in this spec depends on it:
  every other requirement stands when this one is dropped. Without it, the rest of the workshop
  (samples, coverage, adaptation, contribution) stays, and guest writers write on the Write page.

## Key entities

- **Greeting**: a warm sentence or two, varying with time and absence; carries no personal data.
- **Invitation**: one suggested play with its reason; open, or drawn from a need.
- **Play**: Write (with its prompts), My letters (the alphabet, Which one is nicer?, Write your best).
- **Alphabet**: the everyday characters of the person's languages, each written on its own; empty,
  partly filled or full (FR-031), and what it opens (FR-032).
- **Note**: a progress or attention message derived from a measured event, shown once.
- **Prompt**: a shipped piece of text or instruction for "Give me something to write"; asks nothing personal.
- **Measured event**: a kept adaptation; a letter that entered or changed in the font; a character
  read clearly worse than the rest; a letter drifted from the version in use.

## Success criteria

Measured on the host from recorded sessions and stroke files, and on the device in a use study with
people not involved in building the app.

- **SC-001**: From the app starting, "Write" takes the pen in 2 touches or fewer, and
  every open door opens its play in 1.
- **SC-002**: Home shows no number, chart, table or setting, in any state of the person's data (a
  fixed set of states, from none to full).
- **SC-003**: In a use study, at least 8 of 10 people, asked in their own words what the app is for,
  name something to do with their own writing (neatening, their font, writing), and none names
  training.
- **SC-004**: People who use the plays for a few minutes on five days a week reach 40 real, usable samples
  within two weeks and 100 within two months, without opening the classic writing mode.
- **SC-005**: Every progress note matches a recorded improvement and none is created where an
  adaptation was not kept or the font did not change (test over randomised data, with and without
  generated lines).
- **SC-006**: Across a fixed set of prompts, greetings, invitations and notes in every language shown,
  none asks for or invites personal information (reviewed by a person against FR-011), and none is
  shaped by the text the person wrote (host test over the code paths).
- **SC-007**: With the classic writing mode removed (FR-030), every other requirement of this spec
  still passes.
- **SC-008**: No network request is made from the app in any play, note or workshop page (host test
  and a run on the device with the network off).
- **SC-009**: In a use study, at least 8 of 10 people who start the alphabet fill it, in 15 minutes of
  writing or less, in one sitting or several.
- **SC-010**: On recorded writing of people who join their letters, fewer shared strokes are divided in
  the wrong place with the person's own alphabet to compare with than without it, and at most 1 in 10
  (hand-checked divisions).
- **SC-011**: On a window of the least supported size and of the usual sizes, upright and turned, in
  every voice, every page in every state a host test can build (choices of the suggestion strip, unsure
  words, messages, notes, the longest prompt and text) draws nothing outside the window, has no touch
  target outside it or overlapping another, and keeps the writing area its least height (FR-006b).

## Assumptions

- The UI stays that of GlassineOS (spec 002's rules for pages and interface sizes); this spec decides
  what is shown, in what order and in what tone, not the visual layout.
- The recognizer, letter model, font, neatening and generator exist as specs 001, 003, 006, 007 and
  010 describe; the app asks them for the measured events of FR-021 and FR-023 and for the letters of
  FR-014, and where one cannot give a measure the corresponding note is simply not shown.
- Roughly 40 real samples give a noticeable gain and a hundred more still add to it; these are
  measurements on the device to be re-checked as models change, and they set the study's targets
  (SC-004), not wording shown to the person.
- Wordings for greetings, invitations, notes and prompts are shipped, reviewed and short, written
  for each language, and do not assume anything about the person.
- Verse and proverbs in prompts come only from texts that may be shown and copied.

## Out of scope

- Visual design, themes, colours, type and layout (GlassineOS UI).
- Streaks, points, levels, badges, leaderboards, and reminders or notifications outside the app.
- Reading what a person wrote for its meaning, mood or topic, in any play.
- New recognition, font, neatening or generator capabilities: this spec orders and words what exists.

## Design boards

Boards come first in GlassineOS/ui `designs/handwriting`, each in portrait and turned, in all three
looks, before any app UI: home on a first visit, on a quiet day, with an invitation from a need, with
a progress note about the recognizer and with one about letters; each door's play (neatening with
unsure words shown, a writing page empty and partly
filled, the overview partly filled and full, writing one letter again from the overview, a door that isn't open yet, putting a letter's division right, "Which one is nicer?", "Write your best", a prompt
and its piece given back, see it in my hand); an attention note offered and declined; and the
workshop's entry with its "since last time" place.
