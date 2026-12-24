# Feature Specification: Handwriting recognizer

**Feature Branch**: `001-recognizer`
**Status**: Draft
**Input**: Turn pen strokes into text on the device with a recognizer the project trains
itself, as one self-contained program: the on-screen keyboard's writing paper
(`GlassineOS/shell` spec 006) is its first client, but any app can use it, including apps that reverse the idea, such
as one that turns the person's own handwriting into a font.

## Context

Online recognition reads the pen's movement (points with time, pen down and up) rather
than a picture of finished writing: stroke order, direction and pauses carry most of
what tells letters apart, so a small model is enough and it can work while the person is
still writing. The pen already reports this data.

The shell's spec 006 needs the recognizer for the writing paper and fixes the flow there (pending
text, alternatives, corrections). This spec is the recognizer itself: what it accepts and
returns, the samples it learns from, how it learns, and how other apps use it.

## User scenarios

### Scenario 1 – Writing into a text field (Priority: P1)

**Given** the keyboard's writing paper (shell spec 006), **When** the person writes a short
phrase and pauses, **Then** the recognizer returns the phrase and up to two alternatives
within a second, ranked with the text before the cursor in mind.

### Scenario 2 – It reads the person's hand better every week (Priority: P1)

**Given** the person has confirmed or corrected handwriting for a while, **When** the
device has been idle and charging, **Then** the recognizer has adapted to their writing,
and a recognition that failed before on their samples now succeeds more often; if an
adaptation would make it worse on their own samples, it is not used.

### Scenario 3 – Another app asks for recognition (Priority: P2)

**Given** a note-taking app with its own ink, **When** it hands a selection of strokes to
the recognizer, **Then** it gets text and alternatives back, through the same interface the
keyboard uses, with no handwriting stored unless the person confirms text in that app and
the app passes the confirmation on.

### Scenario 4 – Write your own font (Priority: P2)

**Given** an app that shows prompted text (a pangram, then single letters and digits),
**When** the person writes each prompt, **Then** the recognizer aligns the strokes to the
prompt's characters and returns one stroke group per character, which the app turns into
glyphs; the same samples, labelled by the prompt, also teach the recognizer.

### Scenario 5 – Gestures (Priority: P2)

**Given** strokes that are a strike-through, a caret or a scratch-out, **When** they reach
the recognizer, **Then** it reports the gesture and what it covers instead of reading it as
letters.

### Scenario 6 – The person stays in charge of their samples (Priority: P1)

**Given** stored samples, **When** the person opens the settings, **Then** they see how many
samples there are, from which apps, and can turn learning off, erase everything, or export
and import their samples and adaptation as one file (for a new device); nothing leaves the
device otherwise.

### Scenario 7 – Contributing samples to the base model (Priority: P3)

**Given** a person who wants to help the base models, **When** they start contributing in the
handwriting samples app (spec 002), **Then** they are shown public-domain sentences to write, see each written
sentence again before it is kept, choose a licence once, and get one file they send
themselves; nothing is contributed without that review, and their own samples are never
included unless they pick them one by one.

## Requirements

- **FR-001**: The recognizer is a separate program with a stable, versioned interface
  on the person's session; the keyboard and any app are its clients. It starts on demand
  and stops after a while without requests. It runs without a network.
- **FR-002**: Input: one or more strokes, each a list of points (x, y in a stated unit,
  time in milliseconds, pen pressure where the pen has it) between pen down and pen up;
  optional context: the text before the cursor, the language or languages to expect, the
  field's purpose, and a prompt when the text is known in advance (FR-007).
- **FR-002a**: Ink written over several lines (a sentence that runs on below, a list) is read line by
  line: each line on its own, with its own slant, size and baseline, in the order the lines are
  written, and the readings joined with a space. Strokes added to an earlier line later (a dot, a
  cross, a correction) belong to the line they are written on. Ink on one line is read exactly as
  before. Samples written over several lines teach the recognizer line by line, each line with the
  part of the text its strokes were written for.
- **FR-003**: Output: up to a requested number of candidates (default three, at most
  sixteen; fewer when the ink has no more readings worth listing), best first,
  each with a score and its characters aligned to the strokes (which strokes, or which
  part of a stroke, made each character); or a gesture (FR-008) with the characters or
  position it covers.
- **FR-004**: Writing in progress: a client can send strokes as they are drawn and ask for
  the current reading at any time; the final reading after a pause is ready within 1 s for
  a short word on the reference device, and the recognizer uses no processor time while no
  client writes.
- **FR-005**: Engines: recognition runs in an engine behind the interface. The default
  engine is the project's own online model, trained by the project, shipped per language
  as a base model, with a personal adaptation on top (FR-009). Another engine can stand in
  through the same interface; clients don't change.
- **FR-006**: Languages: the first release ships English (letters, digits, common
  punctuation); every other language comes later as a base model of its own, with no
  change to the interface or to clients. The
  language comes from the client's context, else from the session's keyboard layout and
  locale.
  - Several languages: a person who writes in more than one language lists them in order of
    preference. A language may be only a character model (FR-019) beside the shared base
    model's: the ink is read by one base model whatever the languages, and each listed
    language adds its own character model (and the person's learned words for it). Each line of
    writing is read with the character model of each listed language, and the language
    whose reading scores better, by the ink's score together with that character model's
    (the words don't take part in the choice, so a language the person has learned words
    in isn't favoured over one they haven't), is the language of the line: its learned
    words and its character model make the reading the client gets. A language the client names alone (a hint) is
    always the language of the line, with no choice. While a line is still being written
    the choice doesn't flap: a language that leads every other by a stated margin is held
    for the piece of writing until another scores better than it by that margin; before
    that every reading takes the best one, the earlier listed on a tie, and a piece of
    writing with nothing left to read holds none. The rule is stated in the contract. With
    one language listed, readings are exactly those without the choice; each further
    language listed adds one reading with its character model to each reading, and its
    character model to memory, no further base model. A sample the person confirms for a
    line carries the language chosen for it, never the base model's when that is another.
  - Offering languages: the recognizer tells a client every readable language (FR-007) of
    the installed models, a language that is only a character model included once a base
    model that covers its letters is installed, and the system offers exactly those to the
    person and to every app (spec 004 FR-003).
- **FR-007**: Prompted writing: when the client passes the expected text, the recognizer
  aligns the strokes to it (each character's strokes) and reports how well they fit, so
  the client can ask for a retry of a character that doesn't match.
  A language is **readable** when an installed ink model covers its letters and a layer
  exists for it (its own base model, or a character model beside another's, FR-006); a
  language that isn't readable is not offered for reading and is not chosen for a line.
  A language has an ink model when it has a base model of its own; a language with only a
  character model (FR-006) reads through another's base model but has no ink model. A
  prompted sample of a language with no ink model (read through a character model only, or
  read by nothing) is kept as written under the language chosen for its line, its spans
  `inferred` as a whole and no reading stored, with no check; it never counts for another
  language (not for coverage or statistics, and it is donated only against that language's
  prompts); for the adaptation it counts with the base model that reads it, which is shared
  by the language that has the base model and its layers (FR-009). Samples of a language with an ink model carry that
  language, checked as always.
- **FR-008**: Gestures: strike-through (deletes what it crosses), caret (insert here),
  scratch-out (discard), reported with their extent, before any text is read from the
  same strokes.
- **FR-009**: Samples and learning: a sample is the strokes, the confirmed text, the
  alignment, the language, the client that sent it and the time. Samples come only from a
  person's confirmation in a client (a picked alternative, a correction, a prompt written
  in prompted mode), never from the recognizer's own unconfirmed output, never from a
  private field. A picked candidate that the character model put there rather than the ink alone
  (FR-019) is stored only when its strokes fit it as well as prompted writing must
  (FR-007's check), with no character fitting badly; otherwise no sample is made, and the
  client is not interrupted. A picked sample records which candidate it was (its place
  and whether it came from the ink or the character model). They are stored in the person's data directory, readable only by them.
  Adaptation runs while the device is idle and charging, or when the person asks for it
  in a client (spec 002) while the device charges; either way it is checked against a
  held-back part of the person's own samples and reported to the client that asked. A new
  adaptation starts from the adaptation in use for that base model when there is one, and from
  the base model alone when there is none (a new person, or a new base model); when there is one,
  what the run keeps is the mean, weight by weight, of the retrained adaptation and the one in use, so
  that a retraining moves the adaptation in use half way. It is kept by the
  **keep rule**, which judges the held-back samples in parts: ordinary text as a whole, the text of
  each language that has enough held-back characters, and single characters (a sample whose text is
  one character). The new adaptation is compared with the best result so far: for each part, the
  better of the adaptation in use and the best one kept before it, both measured again on the
  samples held back now. It is kept when its total text error is not worse than that by more than 0.2
  points of character error, the text error of no judged language is worse by more than its margin (0.4 points, or one
  standard error of that language's error rate over its held-back characters when that is larger: a
  language with about 1000 held-back characters and a 7 % error has 0.8 points),
  its single-character error is not worse by more than 1.5 points, and it is better than the
  adaptation in use in total text or in single characters. The margins are set from the run-to-run
  spread of a retraining on the same samples, so that a retraining's luck neither rejects a head
  that is as good nor, over many retrainings, lets the error creep up (every comparison is with
  the best so far, not only the last one). A part with too few held-back characters (single
  characters: fewer than 40; total text: fewer than 500; a language: fewer than 200) is not
  judged on its own; when single characters or total text are too few, the rule is plain: kept
  only when its character error on all held-back samples is lower than that of the one in use. Samples a base model was trained on
  (FR-012) are not used by an adaptation for that model, neither to learn from nor to
  check against: the model records when its training data ends, and only samples
  confirmed after that count, with the same minimum numbers; the adaptation a kept one replaced
  (the previous one) stays available, and the person can go back to it in the settings app (FR-010). The adaptation belongs to the base model: a language that reads with another's
  base model (FR-006) adapts that one, from the samples of every language reading with it, and
  a language no base model reads has none; a failed adaptation always says why.
- **FR-010**: Control: learning on or off (on by default); erase everything (samples and
  adaptation) in one action; counts per client; export and import of samples and
  adaptation as one file, by the person only, and going back to the previous adaptation (FR-009). These are offered by the settings app; the
  recognizer exposes them through its interface.
- **FR-011**: Clients and samples: any client may ask for recognition; storing samples
  from a client follows the learning setting, and the per-client counts let the person
  see and erase what each app taught. A client that reads samples (Scenario 4) gets only
  those it sent itself unless the person grants it all of them.
- **FR-012**: Base models are trained only on data the project may use: data under a
  suitable licence, text rendered as synthetic handwriting, data whose authors permitted the
  project to train and publish a model on it (such data is never redistributed), and samples
  a person gave for it (contributed under FR-014, or given to the project by their writer for
  training). The training recipe, the data sources and their licences ship with the models;
  a model trained on real handwriting says so and from how many writers, and a model carries
  the terms of its data (such as non-commercial use). The samples themselves
  are never published with a model or in the project's repositories, only aggregate
  measurements of them. No other sample of any person is part of a base model.
- **FR-013**: No device names in the program; what differs per device (the pen's units,
  pressure, rate) comes from the client's stroke data.
- **FR-014**: Contribution: off unless the person starts it. Contributed samples are prompted
  writing of public-domain or openly licensed sentences shipped with the program, or
  samples the person picks one by one from their own; each is shown before it is kept.
  The person chooses the licence (CC0 or CC BY 4.0) once per contribution. The contribution file
  uses the sample format with no client, wall-clock time, device or person named in it
  (`docs/samples.md`), and carries one contributor number: a random identifier made when the person
  first starts a contribution, kept with their data on the device and the same in every later
  contribution from it, so the project can tell writers apart and count each writer's
  samples across contributions. It is not derived from the device, the account or anything
  else about the person. The person sees it where they contribute and can replace it with a
  new one, after which their contributions count as a new writer's. The recognizer only writes the file; sending it is a step the
  person takes outside this program. Contributions are separate from the samples used for
  the person's own adaptation, and stopping or erasing a contribution never touches those.

- **FR-015**: Words: in prose fields (the purpose is plain text, or there is no text field)
  the recognizer reads with the person's learned words, the keyboard's word predictor's
  (`GlassineOS/shell` docs/predictor.md). It carries no list of a language's words: a
  person who has learned none gets the readings of the ink and the character model (FR-019)
  alone, reading for reading as when a client asks for those.
  - Candidates are ranked by the ink, by whether the words of a reading are ones the person
    has learned, and by the character model. A word that isn't learned (names, numbers,
    codes) costs the same per character as any other text, never forced into a word.
  - The ink's best reading stays first unless another reading of the same ink is clearly
    more likely with its learned words, and it is then still among the first two.
  - No words at all in a private field, or in a field for digits, numbers, phone numbers,
    dates, times, addresses (email, web), passwords, PINs or a terminal, or with any hint
    other than prose hints; nor when the person turns words off. The person's learned
    words are only read, never written.
  - Words never make reading miss FR-004's time budget, and a client can ask for the
    ink's reading alone.

- **FR-016**: The samples stay quick to work with however many there are: keeping a
  sample, listing them (with their text and the reading at the time of writing), counting
  them, looking one up, and taking one back take the same time with ten thousand samples
  as with ten, and none of them reads the strokes of other samples. A sample taken back
  (FR-010, FR-014) is gone from the stored files when the request returns, not at a later
  cleanup. A store written by an earlier version keeps working as it is, and a crash or
  power loss at any point leaves every confirmed sample readable and no taken-back one
  readable again.

- **FR-017**: Size: the reading respects the ink's size relative to the person's own
  letters, so a lone mark and a lone letter, and the two cases of a letter whose forms
  differ mainly in size, are told apart:
  - The reference is the person's typical letter heights (small letters, capitals, and
    each when written alone), measured from their confirmed samples; the measurements are
    kept beside the samples, and a sample taken back or erased takes its measurement with
    it (FR-010, FR-016). Without enough samples, the writing area's line height when the
    client gives one; else the ink's own reading alone, as before.
  - A mark far below the small-letter height reads as a mark (`.`, `,`, `'`, `-`), and a
    letter or digit is not offered first for it; the marks the model can write are among
    the candidates even when the ink's own search finds none of them.
  - A lone letter at the person's capital height favours capitals and tall letters, one
    at their small-letter height favours small forms (o and O, c and C, s and S, x and
    X, v and V, w and W, z and Z). Pairs that size alone can't separate (k and K, p and
    P without a line) are left to the letter's shape.
  - Where the client tells where its lines are, the mark's place on the line decides too:
    a comma sits on or below the line, an apostrophe high.
  - Two digits read as well as a longer number does: in plain text, where the client tells of
    no line, writing of two glyphs is also read on the line the two stand on, and that
    reading is taken when it is a number. A letter with a comma or an apostrophe, and a word
    of two letters, keep the reading they have.
  - The same size-aware reading is used for candidates, for prompted writing's fit
    (FR-007), and for the check of a pick (FR-009); size only ever helps a fit, never
    lowers it below what the ink alone gives. Words and sentences read as they do without
    it; only a mark set apart at their end, or ink the model reads as one or two
    characters, may read differently. Readings stay the same for the same strokes and
    reference.
- **FR-018**: Base models keep the ink's absolute size: the model reads ink scaled by a
  reference height (the person's letter height when known, else the line height) rather
  than by the ink's own height, takes the size as an input of its own, and is trained with
  single characters and punctuation at their true size relative to the line. A model that
  reads size this way says so in its file's format version, and the recognizer reads both
  kinds. The line height only guesses at a letter's size: without the person's letters, a
  line of writing whose letters are far smaller than the line suggests is read at the
  size its own letters show, while a lone character or mark keeps its size against the
  line.
- **FR-019**: Characters: the model reads each moment of the ink on its own, so it has no
  sense of which character is likely after the ones before it ("lig4t" for "light"). Every
  reading therefore also weighs how likely each character is after the characters before
  it, by a character model of the language shipped with the base model:
  - In prose fields (as FR-015) the readings use the character model and the person's learned words; in a
    field for names or plain letters, the character model alone; in every other field
    (addresses, numbers, phone numbers, dates, times, a terminal, a purpose the recognizer
    doesn't know) neither, and nothing at all in a private field.
  - The text before the cursor is the character model's context; without it, a reading
    starts as a new word does. A reading still being written pays nothing for not being
    finished.
  - Its weight is bounded per character, so a code, a name, a number or a mix such as
    "4th" or "R2D2" written clearly still reads as written; the ink, not the character
    model, decides between readings the ink tells apart.
  - Letters and digits that look alike (O and o against 0, I and l against 1, G against 6)
    are decided by the field where the ink leaves them open: in a field for names or letters a
    reading leans to the letter, in a field for numbers (digits, numbers, phone numbers, dates,
    times) to the digit; in plain text (which holds numbers too), with no text field and in
    every other field the ink and the character model decide alone. The lean is bounded per
    character as the character model is, so a digit or a letter written clearly reads as
    written ("4th" in a field for names, a letter in a number field).
  - Beside these, each writer has look-alikes of their own: when the person picks or
    corrects a reading so that, with nothing else changed, one or two of its digits become
    letters or its letters digits (a letter where the first reading had a digit, or the
    reverse), each such letter and digit count once as a pair; a pair counted three times
    (either way round) is that writer's look-alike and is decided by the field as the
    shared ones are. A pick counts also when it makes no sample (it fails the check
    below): the choice is the evidence, not the ink. Only picks in fields that learn, with
    learning on, count; a pair is never a letter for a letter. The pairs are kept in that
    writer's store (the person's or a guest writer's, FR-021, never the other's), removed
    with the sample they came from or the client's samples, erased with all samples, and
    never exported or contributed.
  - The best reading of the search the character model weighs is always among the candidates
    when it differs from the
    ink's best, however much less well the ink alone reads it, so a client that ranks again
    with more context (the keyboard, with the text around the cursor) can choose it. Within
    the count asked for, the candidates are: the first, then the ink's best when it isn't
    first, then that one, then the rest by score; a
    reading that the ink alone reads far less well than its best never comes first.
  - A client can ask for the ink's reading alone (prompted writing's checks: how readable
    the ink itself is) or for the reading without words but with the character model
    (free writing that should not be bent towards the person's own words); the person can turn
    the character model off as they can the words.
  - A candidate the character model put before the ink's own best reading counts, for a
    pick (FR-009), as one the words put there: it is stored only when its strokes fit it as
    prompted writing must. Prompted writing's fit and the reading stored with a prompted
    sample stay the ink's alone.
  - The character model is built only from the public-domain texts the base model's
    training text comes from (never from the test texts), by a reproducible step whose
    sources, checksums and licences ship with it; the same sources give the same file.
    Without it, readings are as without it, and it costs little: reading with it takes at
    most a tenth longer than without.
- **FR-020**: The next base model (requirements on its training, beside FR-018):
  - Training text with the language's real character statistics: no uniformly random
    letter strings, except as a small remainder; instead pseudo-words sampled from a
    character model of the language (not words of the word list, so no word can be
    learned by heart, but with real letter sequences); names from public name lists; and
    codes and numbers as line kinds of their own, as they are really written (ordinals and
    units such as 4th, 10:30 or 5 km, dates, phone numbers, postcodes, number plates and
    part numbers such as B-XY 123 or R2D2, email and web addresses), so a digit stands
    next to letters only where it really does.
  - Optionally, a decoder whose output depends on its earlier output (attention, or CTC
    with attention) measured against the CTC model with the character model (FR-019); not
    required.
  - Nice to have: synthetic ink with delayed strokes as people write them (dots of i and
    j, bars of t and f and others added after the word, often right to left, sometimes
    mid-word, after a longer pause than between letters), in every set that renders
    real-looking ink.
  - The generator's timing and dynamics drawn from real ink broadly, with a timing model
    fitted to the real ink of many writers, while the shapes stay broad (no one writer's
    geometry).
  - A test set of other real writers' ink, from contributions with their contributor numbers, as soon as
    there is one; the held-out synthetic fonts only stand in for other hands. The base
    model's real-ink error is then reported per writer.
  - Letters placed as people space them: the generator spaces letters by their ink
    profiles and pair gaps (spec 003 FR-007), drawn from the spread real writers show,
    not the mean, with touching and overlapping letters and varying word gaps; one
    writer's spacing is at most one style among many.
  - Part of the text drawn from the character model flattened (sampled at a higher
    temperature) beside the plain samples, so the ink model does not learn the language's
    letter statistics as a second character model; codes, names and unusual words read
    no worse than with model 2 and the character model.
  - Contributors' letter models (versions in proportion, spacing, timing) as further
    synthetic writers, when their contribution's licence covers derived models; a
    contributor in the real test set is never one of the generator's writers.
- **FR-021**: Writer stores: besides the person's store, the recognizer keeps one store per
  guest writer of the samples app (spec 002 FR-014–FR-025), laid out as the person's,
  readable only by them, beside it and never inside it:
  - A writer's store is named explicitly, by a random identifier the recognizer makes when
    it creates the store, for every recognizer process and every command that is to use
    it; nothing in the environment chooses a store, and without a name a request is for the
    person's store. Creating a store gives its identifier; removing one deletes the whole
    store for good when the request returns, a crash on the way leaving it whole or gone;
    a request for a removed or unknown store is refused and keeps nothing. The identifier
    says nothing about the writer, and no name of a writer reaches the recognizer.
  - For a writer's store the recognizer keeps samples, preferences, marks and a
    contribution with its own contributor number (FR-014), counts, lists, deletes, erases
    and exports them, and measures that writer's size reference (FR-017) from them; it
    reads with the base model, the language's words and the character model, never with
    the person's adaptation, learned words or letters.
  - It refuses, for a writer's store, an adaptation (also in the background), the letter
    model, a font, neatening, a learning switch of its own and an import; the person's
    learning setting does not apply to it.
  - The person's erase, counts and export cover the person's store only and count the
    writer stores kept beside it; only the samples app reaches a writer's store, never
    another client or the handwriting service's other apps (spec 004).
- **FR-022**: Calibration: the ink's sureness is calibrated, so the ink's score of a reading
  says how likely it is rather than how sure the model sounds (a model surer than it is
  right outweighs the character model and the words where they should decide):
  - Each base model and each personal adaptation has its own calibration, fitted on writing
    held back from its training: a base model's on held-out ink of its training sets,
    shipped with it and valid only for that model; an adaptation's on the person's samples
    held back when it was made (FR-009), stored with it, so going back to the previous
    adaptation goes back to its calibration too.
  - Readings are searched and ranked on the calibrated sureness, and the score a client gets
    for a candidate is the calibrated log-probability of its text given the ink. Fits (the
    prompted check, FR-007, and the check of a pick, FR-009) stay on the ink's own sureness,
    so calibration never lets a pick through that would not have passed.
  - Without a calibration (none shipped, or an adaptation made before there was one) the ink
    reads as it is. An adaptation without one gets one at the next adaptation run, from its
    own held-back samples, without being trained again.
  - Calibration only moves sureness: the ink's best single path, and so the adaptation's
    check against held-back samples (FR-009), stays the same.

## Key entities

- **Stroke**: points between pen down and pen up (x, y, time, pressure).
- **Reading**: candidates with scores and character-to-stroke alignment, or a gesture.
- **Sample**: strokes, confirmed text, alignment, language, client, time.
- **Base model**: per language, shipped with the program, the same for everyone.
- **Adaptation**: per person, built on the device from their samples.
- **Contribution**: samples the person reviewed and licensed for the base models.
- **Writer's store**: a guest writer's samples and contribution (spec 002), beside the
  person's store, named by a random identifier.

## Contracts

| Contract | Owned / consumed | Version | Spec location |
|---|---|---|---|
| Recognizer session interface (recognize, stream, prompted alignment, gestures, samples, learning control, export/import, writer stores, calibration) | owned (this program) | 1.4 | FR-001–FR-011, FR-021, FR-022; `docs/recognizer.md` |
| Sample format (export/import, contribution, training data) | owned (this program) | 1 | FR-010, FR-014; `docs/samples.md` |
| Base model package (model, language, recipe, data sources and licences) | owned (this program) | 1 | FR-005, FR-012 |
| Writing paper and corrections | consumer (`GlassineOS/shell` spec 006) | — | shell spec 006 FR-011–FR-013a |
| Settings: learning, erase, counts, export/import | consumer (the shell's settings app) | — | shell spec 006 FR-008 |
| Learned words (the keyboard's word predictor's store) | consumer (`GlassineOS/shell` docs/predictor.md) | 1 | FR-015 |
| Character model (per language, beside the base model) | owned (this program) | 1 | FR-019 |

## Success criteria

- A short word reads within 1 s of the pause on the reference device; no processor use
  while idle.
- On a fixed test set of the project's own recorded handwriting, the base model's
  character error rate is published per release, and does not get worse from one release
  to the next.
- After a few hundred confirmed samples from one person, the error rate on their held-back
  samples is lower than the base model's alone.
- With the person's learned words (FR-015), a word they have learned is read right more
  often than without, and a word they haven't learned is read as the ink and the character
  model give it, within the same time budget; without learned words a prose field reads
  exactly as the character model alone does.
- With calibration (FR-022), the personal look-alikes and the candidates of the weighed
  searches (FR-019), on a person's held-back samples read with words and the character
  model: the character and word error rates no higher than before, the right reading among
  the first, three and five candidates at least as often, letters read as digits inside
  words no more often; and on the synthetic sets of codes, numbers and names, and on another
  writer's samples read without an adaptation, no worse.
- With the character model (FR-019), the character and word error rates on a person's
  held-back samples are lower than without it, in the ink-only and the words reading;
  letters read as digits inside words (and the reverse) are fewer; numbers and codes read
  no worse; and a reading takes at most a tenth longer on the reference device.
- Scenario 4's prompted mode returns one stroke group per prompted character for a
  pangram written in one go.
- With 10,000 samples stored, on the reference device: a prompted sample is kept within
  100 ms of its confirmation beyond the reading itself, the listing of a client's samples
  answers within 100 ms, and taking a sample back within 100 ms (FR-016).

## Device scope and risk

Device-neutral; it needs a pen that reports positions over time.

- **Failure modes:** a bad adaptation (caught by FR-009's keep rule, with the previous one
  kept); samples leaking from a private field (clients never send them; a host test per
  purpose); a slow engine (FR-004 budget; clients never wait on it, shell spec 006 FR-011).
- **What it never touches:** the network, partitions, the boot chain, system files.
- **Escape route:** learning off, erase, or going back to the previous adaptation; the
  keyboard works without handwriting.

## Acceptance

Host level: the interface against recorded stroke files (recognize, streaming, prompted
alignment, gestures); the sample rules (no sample without confirmation, none from a
private field, erase and export/import round trip); an adaptation that does worse is
rejected; a contribution file holds only reviewed samples and no client, time or device;
learned words (FR-015) off in every non-prose field, a prose field without learned words
reading exactly as with the character model alone, up to 16 readings (FR-003) with the first
one independent of the count; the character model (FR-019) on and off per field and
per request, a pick it put first that doesn't fit makes no sample, and the error rates
with and without it on held-back samples; the personal look-alikes (FR-019) counted only from
picks in fields that learn, removed with their samples, absent from exports and from a writer's
store's readings, leaning by the field once counted three times; the weighed searches' best
readings among the candidates; calibration (FR-022) fitted with an adaptation, kept with it,
an older adaptation calibrated without retraining, fits unchanged by it; error rates with and without words on held-back
samples; size (FR-017): a dot, comma, apostrophe and hyphen and the case
pairs at their true size next to a known reference read as written, and words and
sentences of a person's samples read no worse than without it; writer stores (FR-021):
samples kept for a writer's store are in it alone and the person's store is unchanged byte
for byte, a removed store is gone and refuses requests, the refusals, and readings for a
writer's store equal the base model's whatever the person's adaptation and learned words.

Hardware: supervised: writing on the keyboard's paper in English; an adaptation
after a day of use, compared on held-back samples.

## Out of scope

- Turning stroke groups into a font file (the font app's work; this program delivers the
  aligned strokes).
- Recognition of whole pages, layout or drawings (shapes, maths).
- Any recognition off the device.
