# The handwriting recognizer (contract version 1.20)

<!-- SPDX-License-Identifier: GPL-2.0-or-later -->

`glassine-handwriting` reads handwriting as it is written (spec 001): strokes in, ranked
candidates out, each with which strokes made which character; gestures; prompted writing; the
person's samples and the adaptation learned from them. It is a separate program behind a line
contract, so another engine can stand in for it. This page is enough to talk to it and to read its
files without its code. The sample format is in [`samples.md`](samples.md).

## Running it

A client (the keyboard's writing paper, a notes app) starts `glassine-handwriting` with no
arguments as a child process, writes requests to its stdin and reads replies from its stdout, one
line each. It runs until stdin closes (or SIGTERM, SIGINT, SIGHUP) and exits 0. It never opens a
network socket, and nothing written appears on stderr.

```
glassine-handwriting [-i IDLE_SECONDS] [--no-adapt]
```

After `IDLE_SECONDS` (default 300; 0 = never) without a request it exits 0 by itself, so an
unused recognizer gives its memory back; a client starts it again when it needs it (an idle exit
is not a crash). On that exit, when the machine is charging and idle (load average below 1) and
there are samples, it first starts one adaptation (below) in a detached process at the lowest
priority; `--no-adapt` leaves that out.

A client should never wait on it: send strokes as they are drawn, keep handling the pen, and show
a reply only when its id is the newest it asked for. A missing or exited recognizer means no
candidates, nothing else.

## Lines

Requests and replies are UTF-8 lines ending in `\n`, fields separated by one tab. In text fields
(`BEFORE`, `TEXT`, `PROMPT`, a sample) a backslash, tab, newline and carriage return are written
`\\`, `\t`, `\n`, `\r`; any other backslash sequence is `bad-escape`. A request line is at most
4 MiB; a longer one is answered with one `error - too-long` and skipped up to its newline.

`ID` is the client's name for the request: 1 to 32 characters of `A-Z a-z 0-9 . _ -`. Every
request gets exactly one reply line carrying its id, in the order of the requests. `S` is a
session (one piece of writing, one field) with the same characters. `LANGS` is the list of
languages, comma-separated, in order of preference (`en`, `en-GB,de`), or `-`/empty for the
setting, then the locale, then `en`; the first one with a model is the base model's language
(`en-GB` falls back to `en`); a list of several languages reads each line in the better of them
(Several languages). `FIELD` is the field's text-input-v3 content type: the purpose, then its hints,
comma-separated (`normal`, `email,sensitive_data`), or `-` for ink that isn't a text field (an
app's own writing).

`UNITS` says how to read a point: `em` (the client scaled its writing so a line of text is about
1 high) or `device` (the pen's own units), optionally `device:PER_MM` (units per millimetre) or
`device:PER_MM:RATE` (points per second). The recognizer normalizes the ink itself; the units
help with gestures and with the ink's size (below, Size) and go into samples.

`POINTS` is one stroke (pen down to pen up): points separated by spaces, each `x,y,t`,
`x,y,t,p` or `x,y,t,p,tx,ty`: position (y pointing down), time in milliseconds (any origin,
increasing), pressure 0 to 1, tilt in degrees from the vertical. All points of a stroke have the
same number of values. A stored sample keeps every value as sent (written in the shortest form
that reads back as the same number), times counted from the sample's first point, to the
microsecond.

## Requests

| Request | Reply |
|---|---|
| `hello ID VERSION [CLIENT [relay]]` | `hello ID 1` |
| `client ID NAME` | `client ID ok` (after `hello … relay` only, else `not-relay`) |
| `begin ID S LANGS FIELD UNITS BEFORE` | `begin ID ok`, or `begin ID private` (nothing is kept) |
| `stroke ID S POINTS` | `stroke ID ok N`: the stroke's number in this session |
| `read ID S [COUNT [raw\|chars] [detail] [writing] [scores]]` | `read ID text K {TEXT SCORE ALIGN}×K` (with `detail` `{TEXT SCORE ALIGN FROM CHECK}×K`; with `scores` each also ends with `CHAR` and `LANG` follows the K: `{TEXT SCORE ALIGN [FROM CHECK] CHAR}×K LANG`), `read ID gesture …` (below), `read ID empty`, or `drop ID` |
| `align ID S PROMPT` | `align ID SCORE K {FIT SEGMENTS}×K`, or `align ID short` |
| `remove ID S N[,N…]` | `remove ID ok REMOVED` |
| `clear ID S` | `clear ID ok`: all strokes gone, the session stays |
| `end ID S` | `end ID ok` |
| `area ID S X0,Y0,X1,Y1,LINE,ROT[,BASE]` | `area ID ok` |
| `prior ID S XH` | `prior ID ok` |
| `set ID TEXT` | `set ID ok WIDTH XH_MM INK K {POINTS}×K` |
| `confirm ID S SOURCE TEXT [keep]` | `confirm ID ok SAMPLE` (`prompted`: `confirm ID ok SAMPLE exact\|inferred`), or `confirm ID skip REASON` |
| `recognize ID LANGS FIELD UNITS COUNT BEFORE STROKES` | as `read`, with the verb `recognize`; or `recognize ID private` |
| `samples ID [all]` | `samples ID K SAMPLE…` |
| `list ID [all]` | `list ID K {SAMPLE TIME SOURCE LANG TEXT READ}×K` |
| `mark ID S WRITTEN PAIR` | `mark ID ok` |
| `marked ID [all]` | `marked ID K {SAMPLE WRITTEN PAIR}×K` |
| `prefer ID CHOSEN OTHER [CHOSEN_CHAR OTHER_CHAR]` | `prefer ID ok` |
| `languages ID` | `languages ID K LANG×K` |
| `preferences ID [all]` | `preferences ID K {CHOSEN OTHER CHOSEN_CHAR OTHER_CHAR}×K` |
| `sample ID SAMPLE` | `sample ID JSON` (the sample's line, escaped) |
| `neaten ID S STRENGTH [TEXT [ALIGN]]` | `neaten ID ok TEXT K {N HOW POINTS}×K WHY` |
| `donate ID S TEXT [keep]` | `donate ID ok COUNT SAMPLE`, or `donate ID skip REASON` |
| `forget ID SAMPLE` | `forget ID ok WHERE` |
| anything wrong | `error ID REASON` (`ID` is `-` when the line has no usable id) |

**hello** names the contract version (1: versions 1.1 to 1.20 only add to 1.0, so a client of any
says and gets 1) and, optionally, the client: an application id
(`org.glassine.keyboard`, same characters as an id, up to 63). The name is stored with each sample
the client confirms; `samples` needs it. It is what the client says it is (the recognizer runs as
the person's own process and can't check it).

With `relay` the process serves several clients: the handwriting service (docs/service.md)
starts one for all apps, so the model is loaded once. `client` then names the client the
requests after it are for, as `hello`'s `CLIENT` does for a whole process. A session belongs to
the client it was begun for: other clients get `unknown-session` for it (and `busy` for a
`begin` of its name), and its samples are stored under that client. Without `relay`, `client`
is `not-relay` and nothing else changes.

**begin** opens session `S` (an existing one of that name is ended first). At most 64 sessions at
once (`busy`). `BEFORE` is the text before the cursor; in a field that reads with the character
model, the characters before it are the context of the readings (below, Characters).
In a private field (below) no session is kept: strokes sent to it get `unknown-session`.

**stroke** adds a stroke. Stroke numbers count up from 0 and are never reused in a session, also
after `remove`. At most 4096 strokes of 100000 points each.

**read** reads the strokes so far, up to `COUNT` candidates (1 to 16, default 3; fewer when the
ink has no more readings worth listing, see Candidates), best first, with
what the field reads with (Words, Characters, below); with `raw`, the ink's reading alone, with
neither (how readable the ink itself is: prompted writing's checks); with `chars`, with the
character model but without learned words (free writing that should not be bent towards
the person's own vocabulary; in a field without the character model the same as `raw`). A
client may read after every stroke (writing in progress, FR-004); a reading of the same strokes is
the same whether they came one by one or at once. When several `read` requests of one session are
read together (the client was faster than the recognizer), only the newest is answered; the older
ones get `drop ID`. Requests between them are carried out in order.

- `text K`: `K` candidates (0 when nothing could be read), each
  `TEXT SCORE ALIGN`, with `detail` also `FROM CHECK`: where it came from (`ink` the ink's best
  reading, `beam` another reading of the ink, `chars` the search the character model weighed;
  Characters, below; `words` and `guided` are reserved origins no reading has) and `ok` when a pick of it is stored as it
  is or `check` when a pick is checked first and would not pass (confirm, below). `SCORE` is the log-probability of the text given the ink, calibrated (≤ 0, higher is better; Calibration, below). `ALIGN` has one
  entry per character (code point) of `TEXT`, separated by `;`: the strokes that make it,
  comma-separated, each `N` (the whole stroke) or `N:A-B` (points `A` to `B` of stroke `N`); empty
  for a space. Every written stroke belongs to some character.
- `gesture KIND N X0,Y0,X1,Y1 COVERED CHARS`: the newest stroke is a gesture. `KIND` is `strike`
  (a line through writing: delete what it crosses), `scratch` (scribbled over: delete), or
  `caret` (a `^`: insert here). `N` is the gesture's stroke number,
  `X0,Y0,X1,Y1` its bounding box in the client's units, `COVERED` the numbers of the strokes it
  covers (comma-separated, `-` for none). `CHARS` is in the best reading of the other strokes:
  `A-B` the characters it covers (0-based, inclusive), `@K` for a caret the character index it
  inserts before, `-` when nothing. The gesture stroke is removed from the session (it isn't
  writing); the client deletes or inserts. With `writing` (contract 1.11) the newest stroke is
  read as writing, never as a gesture, and stays in the session: for a client that found a
  gesture acts on nothing (a strike-through over no word) and gives its stroke back as ink.
- `empty`: no strokes.

**align** (prompted writing, FR-007): `PROMPT` is the text the person was asked to write. The
reply has one `FIT SEGMENTS` pair per character of `PROMPT`: `FIT` how well the strokes match that
character (0 to 1; `-` for a space or a character not written) and `SEGMENTS` as in `ALIGN`.
`SCORE` is the mean fit of the written characters; a low one means the person wrote something
else. `short`: too little ink for the prompt.

**area** names the writing area of session `S` for the samples it makes and for the size: its
box `X0,Y0` to `X1,Y1` and its line spacing `LINE`, in the session's units, the screen's
orientation `ROT` (0, 90, 180 or 270 degrees), and optionally `BASE`, the y of its first guide
line (the line letters sit on; the next ones every `LINE` from it). It stays until the session
ends. A box that is empty or an orientation that isn't one of these is `bad-area`. `BASE` is not
stored in samples. `LINE` 0 (contract 1.6) is an area without ruled lines: its box, and its
`BASE` as one guide line (Size, below); it is no size reference.

**prior** (contract 1.6) gives session `S` a typical small letter's height `XH` in its units (0
none; a negative or non-number `XH` is `bad-prior`), the size reference when neither the
person's letters in its units nor an area line give one (Size, below). It stays until the
session ends and is not stored in samples. The handwriting service gives every session it
begins for a `device` client a typical handwriting size in millimetres at the units' points
per millimetre (docs/service.md, The writing's size).

**set** (contract 1.7, spec 005 FR-018 to FR-024) gives `TEXT` (escaped) set in the writer's
font as pen strokes, for a client that draws a word without the font itself: the glyphs of the
font (The letter model and the font, below) at their places, the joins between letters
included, in x-heights with y up and the baseline at 0, the ink's left at 0. `WIDTH` is the
ink's width (the advance of the text without a letter model), `XH_MM` the writer's small
letters in millimetres (0 when not known), `INK` the strokes' width as the font draws them, `K`
the strokes, each `x,y x,y …`. Without a letter model, or for characters it doesn't cover, a
character is an advance with no strokes. The same text gives the same strokes for the same
letter model. No session; nothing is stored.

**remove** removes strokes by number (unknown numbers are ignored; `REMOVED` counts the ones
removed). An undo, or the strokes a gesture covered once the client acted on it.

**confirm** stores the session's strokes as a sample with `TEXT` (FR-009, FR-011). `SOURCE` is
`picked` (the person picked a candidate), `confirmed` (they accepted the reading), `corrected`
(they edited it) or `prompted` (written to a shown text); `picked` is stored as `confirmed`. A
client confirms only what the person confirmed; the recognizer never stores its own guesses.
`SAMPLE` is the sample's id (16 hex digits). Reasons for `skip`: `field` (the field doesn't
learn), `learning` (learning is off), `empty` (no strokes or no text), `no-model`, `short` (the
strokes can't hold the text), `fit SCORE` (below). The strokes stay in the session.

A language has an *ink model* when it has a base model of its own (`recognizer.ghm`). A language
with only a character model is a layer of another's base model (Several languages): it reads, but no
ink model of it aligns or checks anything. A `prompted` confirm (contract 1.13, 1.14) in a language
with no ink model (the language of the line: the layer the last read chose, or the one language a
request lists; in a language no model at all reads, the session's first listed language by its base
name, `de-AT` is `de`) is stored as written, with no check: `confirm ID ok SAMPLE inferred`. The
sample has that language as `lang`, never the base model's, the text as sent, its spans `inferred`
with no strokes assigned to any character, and no `reading`; it counts only for that language
(coverage, the letter model's single characters, the size reference); for the adaptation it counts
with the base model that reads it (Adaptation). A `picked` or
`corrected` confirm (contract 1.18) in a layer (a language the base model reads, **languages**
below) is stored the same way: `confirm ID ok SAMPLE`, as written under that language, with its
source `confirmed` or `corrected`, spans `inferred`, no `reading` and no `pick`. In a language no
model reads at all it is `skip no-model` (nothing can read it, let alone check it).
A list that names a language with an ink model reads with it as before, and a line chosen as that
language is stored as it was; a client that wants exactly one language sends exactly that one. In a language no model reads, other
sources than `prompted` are `skip no-model`; `read` and `align` are `error no-model`.

A `prompted` sample is checked first: the strokes are aligned to `TEXT` as in `align`, and when
the mean fit is below 0.6 the reply is `confirm ID skip fit SCORE` (the person likely wrote
something else). The client shows that, and when the person keeps the sample all the same, sends
the confirm again with `keep`. A sample that passed has its spans `exact`; one kept with `keep`
has them `inferred`; the reply says which. A prompted sample also stores the writing area
(`area`) and the reading of its strokes at that moment (up to three candidates, before any
adaptation from it), sample format `area` and `reading`.

A `picked` or `confirmed` text that was one of the candidates of the session's last reading is
stored with its place among them and where it came from (sample format `pick`). When the
character model put it there (its search, below) rather than the ink, it is checked like a prompted sample,
and also every written character must fit at least 0.3; failing, the reply is
`confirm ID skip fit SCORE` and `keep` doesn't override it (the client shows nothing).

## Words (FR-015)

The recognizer has no list of a language's words. In a prose field (purpose `normal` or `-`,
hints only those that change nothing, see Fields) the readings use the person's learned words
for the language (the keyboard's word predictor's store, `$XDG_DATA_HOME/glassine/predict/words`,
removed words left out), read only, picked up again when they change. Without any, readings
are without words: a plain `read` is then the same as `read … chars`, reading for reading.
The setting `words = off` turns them off. Every other field, and `read … raw` and `read …
chars`, reads without them. The character model (below) weighs these readings too.

- The ink's own ten best readings are scored again: the ink's log-probability, plus 0.3 ×
  (for each learned word, its weight, the natural log of 2^-16, but not less than −4.5 per
  letter; for every other character but a space, −4.5), plus the character model's score
  (below).
- The ink's best reading stays first, unless another reading of the ink scores 2.5 more
  and the best isn't all learned words; the ink's best then comes second. The rest follow by
  score.
- `SCORE` stays the ink's (calibrated) log-probability of the text.

## Characters (FR-019)

The model reads each frame of the ink on its own, so it has no notion of which character is
likely after the ones before ("lig4t" for "light"). The character model of the language,
`chars.gclm` in its base model's directory (below; none: readings are without it), gives the
probability of each character after the ones before it. It is used in prose fields (with the
learned words) and in fields of purpose `alpha` or `name` (without them), with hints only those that
change nothing (Fields); every other field, `read … raw`, and the setting `chars = off` read
without it.

- Each character of a reading adds 0.35 × max(ln P(character | the characters
  before it), −8) + 1 (the English model looks at the 4 before it). The characters before a reading are the end of `BEFORE`; without
  `BEFORE`, a space (a reading starts as a word does). Nothing is added for the end of a
  reading: one still being written is not unfinished text.
- The floor bounds what one character can cost, so a code, a name or a number such as `4th`
  or `R2D2` that the ink reads clearly still comes through.
- A search of the ink weighed by the character model runs beside the ink's own (width
  8); its ten best readings join the others when the ink scores them within 9 of its
  best.
- All readings are ranked by the ink's log-probability plus the character model's score (and
  the learned words' in a prose field). Without learned words the reading that scores best
  comes first; with them, as under Words, but the margin another reading needs over the ink's
  best is 1 instead of 2.5. Either way the ink's best reading is then second.
- `SCORE` stays the ink's (calibrated) log-probability of the text.

**Candidates** (contract 1.4, 1.15). The best reading of the search the character model weighs (by
the ink, the character model and, in a prose field, the learned words) is always among the
candidates when it isn't the ink's best, also when the ink scores it more than 9 below its best
(then it never comes first). Up to `COUNT`, the candidates are the first, the ink's best when it
isn't first, then the character model's search's best, then the others by score (each once;
one that would come later takes the place of the last of the others). With `COUNT` 1 only the
first; with 2 the first and the ink's best (or the next one). A lone dot, dash or tick still
lists its marks first (Size). `detail` names where each came from (`chars`).

**Scores** (contract 1.16). `read … scores` (last token, after `writing`; `recognize` has no
options and doesn't take it) adds what a reranker needs. Each candidate gets a field `CHAR` after
its other fields: the character model's score of its text, exactly the sum a reading adds above
(per character 0.35 × max(ln P(character | the characters before it), −8) + 1, the context the end of
`BEFORE`), with the language layer the line was read in, printed `%.3f`; `-` when the read uses no
character model (`raw`, no model for the language, a field without it, `chars = off`). After the K
candidates one field `LANG` names the language of the line: the session's chosen layer (Several
languages), else the base language read with; `-` when unknown. `empty`, `gesture` and `drop`
replies are unchanged. The candidates, their order and `SCORE` are the same with and without the option;
without it the reply is as before. `scores` is the last token: any token after it is `bad-line`.

**Up to 16 readings** (contract 1.15). `COUNT` goes to 16. The first reading doesn't depend on
it, and a text has the same `SCORE` at every count. Past what the search of the ink and the
character model's search found (the ink's ten best, with the character model's), the list is
filled up with the ink's own further readings in the order the ink gives them, so the
list is 16 long where the ink has that many readings and shorter where it hasn't. A shorter list is
the longer one's start, except that the character model's search's best reading, kept in every list
(above), takes the last place of a short one and stands in its own order in a long one.

**Scores.** In a field that reads with the character model or the learned words, and under
`read … chars`, every `SCORE` is the log-probability of its text given the ink, summed over
all the ways the ink can spell it (CTC forward) and calibrated (Calibration), so the scores of
the readings of one request compare with each other. The list is ordered by the ink's score
plus the character model's and the words', so scores need not descend. Under `read … raw` the
readings are the ink's alone, in the order of the ink's own search (prefix beam, width 16), and `SCORE` is
that search's sum over the paths it kept: never above the forward value, and the further down the
list the further below it can lie (on written lines: a median of 0.004 at the first reading and
0.04 at the tenth, in the worst lines over 1), so raw scores compare with each other as an order
and roughly, not with the other modes' scores.

**Look-alikes.** Letters and digits of one shape (`O` and `o` against `0`, `I` and `l` against
`1`, `G` against `6`) are decided by the field where the ink leaves them open. In a field of
purpose `alpha` or `name` each frame's chance of `0`, `1` and `6` is halved, in one of purpose
`digits`, `number`, `phone`, `date`, `time` or `datetime` that of their letters; the frame's
other classes share what was taken, in proportion. So the field's side wins where the ink gave
the other side less than twice its chance, and a character written clearly reads as written. In
plain text (`normal`), where numbers are written too, these pairs don't lean: the ink and the
character model decide. (Leaning them to the letter cost 3 to 4 points of the digits in written
numbers and gained at most about 1 on the lone letters.) Not a text field (`-`) and every other
field don't lean, nor does `read … raw` or a fit (a fit takes the better of the leaned and the
ink's own chance, as with the size).

Each writer also has look-alikes of their own (contract 1.4). A `confirm` of source `picked`,
`confirmed` or `corrected` whose text has as many characters as the session's last first
reading and differs from it in one or two places, each a letter where the reading had a digit
or a digit where it had a letter (`5` read, `S` confirmed), counts each such pair once: in a
field that learns, with learning on (Fields, Settings), also when the pick is refused (`skip
fit`), never for a prompted sample. A pair counted 3 times, either way round, leans as `O` and
`0` do: its digit in a field for text, its letter in a field for numbers. The pairs are the
store's `lookalikes` (below): a writer's store has its own, the person's never reach it.

## Calibration (contract 1.4, FR-022)

The ink's frames are made surer or less sure by a temperature `T` before any reading is
searched or ranked: each frame's log-probabilities are divided by `T` and normalized again
(log-softmax of the log-probabilities over `T`). `T` above 1 makes a frame less sure, below 1
surer; it never changes which class a frame reads most surely. The temperature in use is the
adaptation's (`gha`, byte 52), else, for the base model's own head, the base model's
(`calibration` beside it, Base models); none (0, or none that fits the model) reads with 1.

- Fitted, as an adaptation is made (Adaptation) and by `calibrate` for a base model (Command
  line), as the temperature in [0.5, 4] whose summed CTC loss of the held-back texts is
  lowest (a golden-section search on log `T`); 1 when none is lower than at 1.
- The size's weights (Size) and the look-alikes' lean apply to the calibrated frames as to the
  ink's own; readings (`read`, `recognize`, all modes), their `SCORE`, the gesture's covered
  characters and the reading stored with a prompted sample are made on the calibrated frames.
- Fits stay the ink's own (the prompted check, the check of a pick, `align`, the letter model
  and neatening's checks): calibration doesn't move what passes.
- `GLASSINE_HANDWRITING_CALIB` (Environment) replaces the temperature, for measurements.

## Size (FR-017)

A version 1 model reads every piece of ink scaled to its own height, so on its own it can't tell a lone
`.` from an `O` or a lone `o` from an `O`. The recognizer compares the ink's real size with a
reference and weighs the model's reading by it. A version 2 model reads the ink at this
reference itself (Base models) and is not weighed: on synthetic lone characters at their size,
weighing it as well lost more than it gained (lone `o` read right 49 % of the time against 92 %
unweighed). The reference below serves both; the weighing only a version 1 model.

- **Reference.** The person's letters: from their newest samples of the language (up to 48 of
  three characters or more and 48 of one letter or digit), the height of each small letter
  (`a c e m n o r s u v w x z`) and each capital (not `J`, `Q`), digit or tall letter (`b d h k l`)
  written with strokes of its own, and the height of the lone ones; their medians, each needing 5 words (or 3
  lone samples; otherwise lone ones count as 1.4 times the word heights, capitals 2.5 times the
  small letters). They are kept in millimetres (samples with `device:PER_MM`), in line heights
  (samples with an `area` line) and in em (`em` samples without an area), and used in the same
  kind of units only: a session with `device:PER_MM` in millimetres, else one with an `area` by
  its LINE, else an `em` one in em. Without enough samples in those units, the line alone (the
  area's LINE, or 1 for `em`; small letters 0.2 lines high, capitals 0.5), which only tells
  dots and dashes apart; without a line, the session's `prior` as the line alone is (small
  letters `XH` high, capitals 2.5 times that), but the prior is a typical size, never the
  writing's own. Writing whose small letters can be measured is read at 1.5 times their height,
  whatever `XH`: each stroke's turns, a turn counting only once the pen went back a twentieth of
  the ink's height (so a pen's jitter makes no turns), the median foot less the median top over
  0.85, with at least 5 of each and the ink at least 4 of its letters wide. Ink that can't be
  measured takes `XH` as its reference only while it is at most twice as high (one or two
  glyphs: a lone character) or four times as high (more) as `XH`; taller, the prior says
  nothing of it and it is read without a reference, by its own height. These figures come from
  the person's writing (a train half): a reference helps a lone character up to 1.5 times its
  height, is level with none up to 2 and costs more beyond; for words it helps up to 3 and is
  level up to 4; a measured line reads best at 1.5 times its letters (of 1, 1.25, 1.5, 2 and 3)
  at every size. Without any of these, nothing below applies.
  An area with `LINE` 0 and a `BASE` has that one guide line, the next ones a line of
  1 / 0.2 reference small letters apart.
  The line's 0.2 is a guess, and people write smaller than it: a version 2 model reads ink at
  too few points per letter when its letters are much smaller than the reference. So with the
  line alone, a line of writing is read at twice its own small letters' height when they come
  out under 0.35 of the line's (but never below a fifth of it, and not for letters under 0.08
  of it). Its small letters: every stroke resampled evenly by arc length (a 400th of the ink's
  larger side), the median height of its lowest turns less the median of its highest, over
  0.84; a line of writing has at least 5 of each and is at least 4 of its letters wide, so a
  lone character, mark or short pair keeps the line's reference and its size against it. The
  person's letters, when known, are used as they are.
- **Glyphs.** Strokes that overlap horizontally (within 0.2 small-letter heights, also through
  other strokes) make one glyph. A glyph no bigger than half a small letter is a dot; one at most
  half a small letter high and at least 2.5 times as wide as high a dash; with the person's
  letters, one at most 0.6 small letters wide and at most 0.6 capitals and 1.8 small letters high
  a tick. Anything else is a letter-sized glyph.
- **Which ink.** The ink of one dot, dash or tick, or of one or two glyphs the model's best
  reading makes one or two characters: each glyph of it. In longer ink only a dot, dash or tick
  written last and standing apart at the end (0.3 small letters from the glyph before).
- **Weights.** In each frame of the model that lies on such a glyph the blank keeps its
  chance; the chance of a character is shared among the characters by weights: on a dot `.`
  first, then `,` and `·`; on a dash `-` (`—` when long, `_` on the line); on a tick `,` and `'`
  (`’`) alike, other quotes after them; letters and digits all but ruled out (−30). On a lone
  letter-sized glyph, with the person's letters, a mark counts −8, and within each case pair whose forms differ mostly in
  size (`c o s u v w x z`, with `0` beside `O`) the pair's chance moves to the form its height
  says: 6 × ln(height / √(lone small × lone capital)), nothing within 1 of the middle, at most
  6 either way (only with the person's letters, and only when each glyph reads as one
  character). `k`/`K`, `p`/`P` and other pairs are left to the shape.
- **The line.** With the area's `BASE`, the guide line nearest a glyph's middle is its line: a
  dot hanging below it reads as `,`, one high above as `·`; a tick down to the line as `,`, one
  high above it as `'`; a dash on the line as `_`; a lone `p`/`P` or `y`/`Y` hanging below the
  line as the small form, one sitting on it as the capital.
- **Two digits.** The ink alone doesn't say where two glyphs stand, and a digit off its line reads
  as a small letter (`0` as `o`). So in plain text (`normal`), in an area with neither `LINE` nor
  `BASE`, writing of exactly two glyphs (strokes overlapping horizontally, also through others,
  are one) is read a second time with the median of its strokes' lowest points as its guide line.
  When that reading is digits alone, two or more, it takes the place of the first, with its
  candidates and scores; else nothing changes (a comma hangs below its line and would pull it
  down). `read … raw` never does this; neatening does, and a sample confirmed as such a number
  is checked on that line. On written numbers of two characters the digits read wrong fell
  from 36-40 % to 16 % (two models).
- **Readings.** All readings (`read`, `recognize`, with or without learned words, `raw` and `chars`), the
  prompted fit (`align`, `confirm … prompted`, `donate`) and the check of a pick are made on the
  weighed frames; for a lone dot, dash or tick, the marks its shape allows come first (also when
  the search found none of them), then the other readings. A fit is the better of the weighed
  frames' and the ink's own, so the size never lowers one. `SCORE` is the (calibrated)
  log-probability with the size taken into account.
- The measurements are kept in the store's `size` (below); reading never waits on anything but
  the samples it hasn't measured yet.

## Lines of ink (FR-002a)

Ink written over several lines is read line by line: one tilt, core height and baseline fitted over
two lines read neither (the second line came out as gibberish or nothing). `src/hw/lines.c` finds the lines and joins the runs.

- **Finding the lines** (`hw_lines`). `h` is the reference letter height (`hw_size_ref_height`) when
  there is one, else the median stroke height. Pass 1, in the order the strokes were written: a
  stroke starts a new line when its vertical middle lies more than `HW_LINE_DROP` = 0.5 h below the
  bottom of the line so far **and** its left edge lies more than `HW_LINE_RETURN` = 3 h left of
  that line's right edge (the return to the margin; a descender, a capital or a rising baseline on
  one line never does both). Pass 2: every stroke goes to the line whose centre (the median of its
  strokes' middles) is nearest, so a dot, a cross or a correction written later joins the line it
  is on. Lines are numbered by their first stroke.
- **Joining** (`hw_run_lines`, used wherever `hw_run_sized` read a session's or sample's whole ink).
  One line: exactly `hw_run_sized`. More: each line's strokes run on their own (their own tilt,
  size and baseline) and the runs are joined into one `hw_run`: frames, log-probabilities (and the
  size's own and the calibrated ones) side by side, with `HW_LINE_GAP_FRAMES` = 2 frames between
  that read as a space (space class 0, every other class -20), so reading, alignment, look-alikes
  and the words work unchanged and the break is a word break. Every line's block has
  `T * down` feature rows (the rows, then copies of its last), so frame `f` is still centred on row
  `f * down`; `org` counts the strokes as given, the gap's rows belong to the strokes beside them.
  `r->size` (the lone mark's weights) describes one line's ink and is not kept for several lines.
- **Run cache.** A server keeps the runs of the last pieces of ink (`hw_run_cache`), so a pause's
  check, read, confirm and donate on the same strokes run the engine once. The cache is keyed per
  run, one entry per line, and `hw_run_lines` reserves one entry per line (at least 4, at most 64;
  least recently used goes first), so ink over several lines is served whole from the cache on
  every repeat; a one-entry cache missed on every line but the last. `hw_run_count` counts engine
  runs (tests).
- **Adaptation.** A sample over several lines teaches line by line: one item per line, the text its
  characters' strokes (the sample's spans) were written for. A sample whose text can't be split so
  (no spans, a character over two lines, more than 8 lines) is left out of the training and the
  held-back set. Kit lines are never split.

## Neatening (spec 003 FR-013 to FR-017)

**neaten** gives the session's strokes back neatened: towards the person's own letters as their
font draws them (the letter model, below) with a straight baseline, a steady slant and even sizes and
spacing. `STRENGTH` is 0 to 1 (`bad-strength` otherwise): 0 gives every stroke back exactly as
it was sent, 1 the neatest version. Four levels have names (FR-014), and a strength between two
of them goes between what they do:

| Strength | Level | What moves |
|---|---|---|
| 0.25 | Light | the line only: baseline, slant, size and spacing (each letter keeps its shape) |
| 0.5 | Medium | Light, and every letter whose glyph has its structure pulled half way to the glyph the font draws there, also one written badly |
| 0.75 | Strong | the same, pulled 0.85 of the way |
| 1 | Neatest | every word whose text is known set anew in the font, on its own points (below); any other word as at Strong |

Below 0.25 the line-level corrections apply in part (0.1: 0.4 of them). The reply has one `N HOW POINTS` triple per stroke of the
session, in the session's order: `N` the stroke's number, `POINTS` the stroke with the same
points in the same order, each point's `x,y` moved (written to a thousandth) and the rest of it
(time, pressure, tilt) exactly as sent. `HOW` says what was done: `pulled` (a character of it
moved towards its glyph, or its word set in the font at Neatest, and the
line-level corrections), `line` (the
line-level corrections only) or `kept` (the stroke as sent). `TEXT` (escaped) is the reading the
neatening followed, empty when none. `WHY` (contract 1.5, FR-041) is the last field: per
character of `TEXT`, space-separated, whether it was pulled or why not: `pulled`; `level` (the
strength pulls no letter, or this one not yet at it); `not-covered` (the font has no glyph
for it there); `no-structure` (its pieces aren't its glyph's strokes, in count or place, or
its glyph can't be traced on its points); `set` (its word set in the font at Neatest:
below);
`shape-guard` (pulled it would come nearer another character's versions, below);
`low-confidence` (its word is read with low confidence, below); `drawing` or `gesture` (its
strokes are drawing, or the newest stroke a gesture); `no-ink` (no ink of its own); `space`
for a space. Empty when `TEXT` is. A client of 1.4 or before reads the fields by place and never gets to
it; the samples app reads `low-confidence` to show the words the recognizer is unsure of (spec 011 FR-020). The same strokes, letter model and strength always give
the same reply. `neaten` changes nothing in the session (its strokes, the last reading's
candidates) and never stores anything: neatened ink is not a sample (FR-016, FR-024).

- **The reading.** Without `TEXT`, the session's best reading (as `read` gives it, with what
  the field reads with) says which strokes make which character; with `TEXT` (the text the
  person confirmed or picked), the strokes are aligned to it as in `align`; with `ALIGN` too (as
  `read` gives it for that text: per character the strokes or `N:A-B` parts), that alignment
  is used as it is, trusted (`bad-align` when it doesn't parse; `bad-text` for an empty or too
  long `TEXT`).
- **Writing only (FR-020).** The newest stroke when it is a gesture, strokes taller than 6
  x-heights (the person's letters for the size, else the strokes' own median height) and
  strokes no character of the reading has are drawing and stay `kept`.
- **Per word (FR-017).** Without `TEXT`, a word whose characters' mean fit (as in `align`:
  how well the ink fits the reading, not whether the dictionary has the word) is below 0.15
  is read with low confidence: its characters stay at the line level (`low-confidence`), the
  other words are neatened. A word the dictionary lacks, a name, is not low confidence by that
  alone. With `TEXT` the text is the person's: no word is held back for its reading, only a
  character whose strokes can't be split into its pieces (`no-structure`).
- **Line-level corrections (FR-014, FR-017).** For every character of the writing: the line's
  baseline is fitted through the bottoms of the letters that sit on it (fit at least 0.5,
  outliers more than 0.3 x-heights off left out) and straightened to its height at the line's
  middle; such a letter moves onto it when its bottom is within 0.35 x-heights (one further off
  is more likely a descender read wrong); the slant of each character moves to the letter
  model's (without one, the line's own), at most 0.4; letters read with a fit of 0.5 or more are
  scaled to the line's x-height (by their class: small letters, tall letters, capitals and
  digits; 0.85 to 1.18); each pair of neighbouring letters moves towards where the letter model's spacing places it
  (below: its middles' distance, guarded by its gap; profiles and middles taken from the ink as
  the line-level map and the pull leave it; without a letter model, towards the line's median
  profile gap), and the
  gaps between words (box to box) towards the letter model's word spacing (without one, the
  line's median), at most 0.3 x-heights each. Characters joined in one stroke move together.
- **The target (FR-035).** Each character's target is exactly the glyph the font draws for
  it at that place in the text (`TEXT`, else the reading followed): the variant of the font's
  cycle at that step (FR-010: one step per character or space along a run, a character the
  font lacks starting the run again), unless a neighbour rule picks another (FR-038: the first
  of its rules whose neighbour is beside it), and for two letters the font joins (FR-039) the
  pair's one glyph, both letters together. It is the variant itself (a version left out isn't
  in the font), not its best version (below), which neatening doesn't use. The font, its
  preview and neatening choose the glyphs the same way (`hw_letters_glyphs`).
- **Ownership (the point aligner).** With `aligner.ghm` in the language's directory (a small
  model in the base model's format: one frame every 0.2 x-heights along the ink, no
  downsampling, per frame a log-probability for each letter, class 0 a blank only ever between
  two equal letters in a row), or the person's installed aligner (Installed models), whose ink is whose comes from it rather than from the
  reading's alignment. With the text alone, each point's character is the best path through
  the chain of the text's letters over the frames that hold points, where a whole stroke after
  the first may instead be a delayed one: a letter already passed, of its word or the word
  before (an i's dot, a t's or f's bar, a 5's roof written after the word), at a log-penalty of
  1 (`HW_ALIGNER_DELAY`, chosen on synthetic dev lines). The path gives a delayed stroke to the
  first of equal letters ("it is" puts both dots on the first i); when its letter comes again in
  its word or a word beside it, it then goes to the occurrence whose other ink is horizontally
  nearest the stroke's centre. A stroke `ALIGN` lists for several letters is cut by it too: the best
  split of the stroke's frames over those letters in order (below, the joined cut). Without the
  file, or with `GLASSINE_HANDWRITING_ALIGNER=off`, everything is as before.
- **The pull (FR-014, FR-035, FR-036).** From above Light, a character with a fit of 0.5 or
  more (or from `ALIGN`) goes towards its target. Its
  pieces are its runs of points: a stroke of its own, or its part of a stroke joined with a
  neighbour. A stroke the alignment gives several letters of a word (a joined word written in
  one go) is cut among them where its parts best match their glyphs, when each has one (no pair
  the font joins): in order, each letter's part its glyph's stroke as its pieces come in writing
  order, each part and its glyph stroke at 24 points along them, centred, at the line's
  x-height (their RMS distance and a quarter of the log of their lengths' ratio), the cut
  placed at no more than 96 of the stroke's points (12 per letter for more than 8 letters:
  every so many and the last; the cost grows with the cube of the points); with a point
  aligner (Ownership, above) it is the aligner's split of the stroke over those letters
  instead, the shape cut only where that gives a letter fewer than two points. The
  alignment's frames put an edge a letter off often enough that joined letters lose their own
  ink; without `ALIGN` the letters are those it gives the stroke points and those between,
  and a neighbour it gives fewer pieces than its glyph has strokes, its others after the
  stroke (or before, for one before), and not when one of them alone matches the whole stroke
  as well as the parts do on the mean (one letter's stroke the alignment spread); from
  Medium on, as the cut only matters to the pull.
  Then the alignment's edges are put right: points of no character
  go with their neighbours, a run of one character shorter than 0.35 x-heights along the stroke
  goes to the run next to it (the longer one), unless (with `ALIGN`) it is all of that
  character's ink (no character is left out), and a character with a count of pieces no
  version of it has (more than some) gives a run it shares with a neighbour to that neighbour.
  Such a move is a guess at where the alignment is off (it can be off by a whole letter, the
  joints shifted along the word): the characters that gave or took a run are pulled only when
  their own ink as written (a joint's connecting parts left out, which no version has) is
  nearer their own versions than any other character's, so no character's glyph is
  drawn over its neighbour's ink.
  Then the strokes are put right by where the ink lies as for the letter model, so a dot or
  bar written after the word belongs to the letter it lies across, not to the word's last one
  (five x-heights standing in for the area's line); a stroke joined from two characters' parts
  keeps its parts. `ALIGN` is used as given, except a stroke it lists whole for several
  characters (a joined word: it says which letters the stroke holds, not where one ends): that
  stroke is cut among the letters it lists, in order, where its parts best match their glyphs
  (as above; without a glyph for each, the alignment of `TEXT` with the ink splits it, a point
  it aligns with another character going with its neighbours; a letter it lists that no point
  aligns with gets the point where the stroke passes from the letter before it to the one
  after, never another letter's only point), and the edges are put right as without `ALIGN`. A
  letter whose ink is all in a stroke kept as written (drawing), or in a stroke `ALIGN` lists
  for it that is so kept, is `drawing`, not `no-ink`. Its structure is tested coarsely, the shapes
  don't matter: as many pieces as the glyph has strokes, each about where its stroke lies in
  the glyph (its middle within 0.45 x-heights, both about their middles), and its ink's
  middle within 0.75 x-heights of the glyph's above the baseline (so ink the alignment gave
  the wrong character, a letter for the mark above it, isn't pulled into that one's glyph),
  and of about one letter's size: ink more than twice as wide as the glyph (at least half an
  x-height) holds more than this letter, ink whose larger side is less than half the glyph's
  is a sliver of a joined stroke; neither is pulled. A letter in a word with no ink of its own,
  or less than half its glyph's size, while it shares strokes with its neighbours, has its ink
  in theirs: neither it nor they are pulled (`no-structure`). So every letter keeps its ink at
  about its own size and in its own place.
  A letter written
  in another stroke order or cut otherwise at a joint doesn't have it, and stays at the line
  level (`no-structure`). Nor does one whose glyph its points can't trace: when the glyph,
  traced on the ink's own points (all the way, and as far as the level pulls), gives a turn
  over 90 degrees where the ink turns by less than 55 within five points, or a step back where
  the ink has none (a loop or a turn the ink doesn't have, drawn with too few points), the
  piece is traced again by the length along it (its points spread over the glyph's stroke as
  over the ink's); still so, the letter stays at the line level. A piece whose matched places
  don't reach its glyph stroke's ends (within a tenth of its length; at a joint 0.3 up to
  Medium, 0.02 above it, where the joining stroke is drawn anew from the glyph's very end) is
  traced by the length along it too (a joint's connecting part left as it is): the glyph is drawn whole, not a part of it on all of the
  piece's points. Above Medium the turns and steps back are looked for in the letter's own
  points only, not in a joint's connecting part: that is drawn anew, or, where it isn't,
  the flow check below holds the letters back.
- **Along the stroke (FR-036).** Each point goes to a place on its stroke of the glyph, as a
  share of that stroke's length: both are resampled every 0.04 x-heights (8 to 128 points) and
  matched in order (dynamic time warping) by where the points are, the direction of the stroke
  and how it turns, so a point is matched to the part of the glyph written the same way, not
  just the nearest one. The places never go back along the stroke, are smoothed over a few
  points and spread at most 2.5 times as fast as evenly (a part the stroke lacks is traced, not
  cut across). A hook, loop or overshoot at a start or end the glyph doesn't have (up to a
  quarter of the stroke's length, at most 0.6 x-heights) goes to the glyph's end, so it is
  folded in, not dragged across the letter. The size and place tests above take the letter's
  own ink, without a joint's connecting part (below). The matching is done twice: the second time against the glyph
  mapped onto the ink as the first gives it (moved, stretched and sheared, not mirrored; this
  map only finds the places). The glyph itself is only moved and scaled: placed on the straight
  baseline at the character's middle (moved by the matched points' mean offset, at most 0.5
  x-heights), at the line's x-height, with the lean the font draws it with. A point moves by
  the line-level corrections (fully from Light) and then by the pull × (its place on the glyph
  − where the corrections put it): 0.5 at Medium, 0.85 at Strong, going between them
  linearly (from 0.25 to Medium, Medium to Strong); above Strong a word that isn't set
  keeps Strong's pull.
  A pulled letter's separate mark (a stroke of its own beside its tallest one, the stem: an
  i's or j's dot, a t's bar written apart) goes where the full pull puts it, moved by as much
  as the stem's own points ended up from where the full pull puts them, so it sits on its
  stem as the glyph has it however far the stem was pulled, not just its own way towards its
  place.
- **Setting the word (Neatest, FR-043).** A word (between spaces) whose text is known is set
  anew: the glyph the font draws for each character there (the cycle, the context and
  neighbour rules, the joined pairs, chosen over the whole text as the font chooses them) at
  the font's advances and kerning (and the joins' spacing, FR-044), exactly as `hb-shape`
  places them in the font `font build` makes; its leftmost glyph point where Strong leaves
  its leftmost ink, on the line's baseline, at the line's x-height, with the lean the glyphs
  have. (For measurements, `GLASSINE_HANDWRITING_NEATEN` `cond=1` then conditions it on the
  word as written: mapped (sheared along the line, the baseline followed by each letter's
  foot) onto the word's own baseline through its letters' lowest points (a word with fewer
  than two letters on the baseline, or narrower than an x-height, along the line's; the
  others drawn towards the line's as if they had 2 letters more on it), its own lean (its
  downstrokes', drawn towards the line's as if it had half an x-height more of them leaning
  so) and x-height (its letters' median, drawn towards the line's with fewer than 3
  letters), the font's advances scaled (0.8 to 1.25) and moved so its letters' middles fit
  where they were written (least squares), so the word stays where it was written; `cond=2`
  maps every word onto the line's baseline, lean and x-height as written.) Each character's ink (a joined pair's
  two letters' together), its pieces in the order written, runs along its glyph's strokes
  one after another, each point at its share of the ink's length. A letter is set onto a
  version with as many strokes as its ink has pieces, one each: the font's there when it has
  that many, else the letter's version with that many made from the most samples (the
  spacing and the joins as the font sets that one) (with `cond=1` or `2`, then, of the
  versions with that many strokes made from at least 3 samples, the one nearest to its ink
  as written, the word's slope and lean taken off, takes its place, joined to its
  neighbours as the font joins those versions); with none its ink stays as Strong
  leaves it, moved along the line to the middle of the font's glyph there (set where the
  font sets it, with its spacing), and the letter is
  `no-structure` (a piece run over two strokes would draw the pen's lift from one to the
  other, and a stroke no piece runs along would not be drawn). A letter whose version there
  was made from fewer than 3 samples, when that version's top or bottom is more than 0.75
  x-heights from its ink's, is set with the version scaled (the same along and across the
  line, about its middle) so its top and bottom are the ink's: so few samples don't say
  where on the line the letter sits, the ink does; no join is drawn to it. A letter whose
  ink is under half its version's height (a neighbour's bar or tail the reading gave it)
  beside a letter kept as written with more pieces than any version of that one has (it
  holds this letter's body) keeps its ink as written too: set, it would be drawn twice.
  Each two letters side by side in a set word, one of them kept as written or set on its
  ink's height as above (the font's sides and advance don't fit it), are placed as the
  line-level spacing places letters (`hw_spacing_place`: from their ink profiles and
  middles as set, at the gap and the middles' distance the person writes the pair at, never
  closer than that gap, or half the typical one, between the baseline and the x-height),
  never wider than the word gap; the letters after
  move along the line with the second (not where kept ink runs on into its neighbour as
  written, nor beside a letter kept for the rule just above). Letters kept so that run on
  into a set letter in one stroke move along the line, never up or down, until the stroke
  goes on from the one into the other as written (the run on into the letter after first),
  so no line is drawn between them. Before any of this, the ink is given back where the
  reading cut it wrongly:
  - a letter's part of a stroke run on from the letter before that lies wholly left of the
    letter's own strokes (its ink in strokes of no other letter) and is shorter and lower
    than they are is the one before's exit tail, and the one before's part so right of its
    own strokes the letter's lead-in (a dot is no letter's body, nor a bowl or bar lower
    than the stem beside it): the pen was lifted between them, so they aren't joined there;
  - a letter's bar written on into a neighbour (one of the next two letters of its word):
    the start of the neighbour's piece, in a stroke of none of the letter's ink, that
    crosses the letter's ink or starts within 0.1 of its height of it as written (the
    line-level corrections can move two letters together), lies along the line (at least
    0.3 x-heights long, twice as long as high) and goes on over the letter until the stroke
    turns back, is the letter's, when the letter has a version of one stroke more than its
    pieces, or none of as many (an f whose bar it is). Set over the neighbour's glyph the
    bar would be lost. The neighbour keeps the rest of its piece, at least a quarter of it,
    so it is still drawn; with less, the bar stays the neighbour's.
  Every letter of the reading keeps ink of its own, so none is left out (one left without
  any would be `no-ink`). Between two words
  the gap stays at least as wide as written, or as the font's word gap where that is less:
  the word on the right moves along the line (set or not). (With `cond=1` or `2` each word
  stays where it was written: a word not set, Strong's ink with its middle on the straight
  line, is mapped onto its own baseline, lean and size the same way, so the line keeps its
  direction, and no gap between words is widened.) A joined pair's
  ink keeps the rule it had: as many pieces as the glyph has strokes, one each; otherwise a pen lift moves
  to the end of a glyph's stroke within 0.2 of the glyph's length (each end once, in order).
  Only where the person didn't lift the pen between two letters the ink runs along a join
  between them (FR-044): from the end of the stroke the first letter's piece that runs on is
  set along to the start of the one the second's is; the font's two halves where the font
  joins the pair from and to those strokes, else the pair's learned join shape (or its
  kind's) fitted between those ends where the font sets them and split where the halves
  would meet; each half is added to its letter's stroke (after the one's end, before the
  other's start), so the letter's ink runs along
  the glyph and its half by length as along any glyph. Only without a learned join the two points
  either side are joined by a straight line. A character the letter model doesn't cover keeps its ink as Strong leaves it, moved
  along the line to the middle of the font's box for it (the glyph the font draws there from
  its base, at that glyph's advance and kerning; `.notdef`, one x-height wide, for a character
  the base lacks too), and
  stays `not-covered`. Only with `TEXT`: without it no word is set (on real ink even the
  words read with the highest alignment fit were read wrongly more often than not, and a
  word read wrongly would be set as another). A word is set only when every
  character has ink of its own, its strokes hold no other word's ink, none is drawing or a
  gesture or low confidence, the ink (as Strong leaves it) is at most 1.6 times as wide as
  the set word and the set word at most 1.6 times the ink, and each character's ink's middle
  is within 0.6 x-heights of its glyph's (both from the word's left, the ink scaled to the
  set word's width): a stroke of the next word the alignment gave it, or a reading that
  isn't what was written, isn't set over the ink. Its strokes are `pulled`, its characters
  `set`; the shape guard and the flow check below are for the pull and don't apply to it.
  Between Strong and Neatest its points go that far from Strong's ink to the set word.
- **Joined letters (FR-036).** Where a stroke passes from one character to the next, the
  joint's ends are matched with the glyph's ends left open: the points beyond where the first
  letter's glyph stroke ends and before where the second's starts are the joint's connecting
  part (they follow the matched point next to them). Up to Medium each point near the joint
  takes the moves of both characters, weighted by how near it is to each one's points (over
  0.15 x-heights to either side, wider where the two characters' moves differ more: the move
  changes by at most half the length along the stroke, up to 0.8 x-heights), so the stroke
  doesn't jump, kink or step back where they meet. Above Medium (Strong, Neatest), where both
  letters are pulled, the joining stroke is drawn anew instead: a cubic from the end of the
  first glyph's stroke to the start of the second's, along the directions both have there
  (over 0.08 x-heights of their points), the person's points of the connecting part spread
  along it by their length along the ink (each keeps its time and pressure); each letter's
  own points stay on its glyph, and the joint's cut goes to the middle of the connecting
  part (where the glyphs' ends leave no connecting part, the points within 0.15 x-heights of
  the cut). A joint with a letter that isn't pulled is blended as at Medium. A join that
  still turns back by more than a right angle where the ink doesn't (two glyph ends that
  face each other, so that the cubic has nowhere to go) isn't drawn anew: the moves go from
  the one end's to the other's along the connecting part, and the flow check holds such a
  join's letters back.
- **The flow (FR-036).** The neatened strokes are checked as they come out: a turn over 90
  degrees where the ink turns by less than 55 within five points, or a step back (against the
  way the stroke goes over three points to either side) where the ink has none, measured at
  0.75 of the line's x-height, is new; up to Medium each pulled character with points within
  a joint's blend (0.8 x-heights along the stroke) of one goes back to the line level
  (`no-structure`) and the line is neatened again, as for the shape guard (below). Above
  Medium a join is no reason to keep a letter back: one in a joining stroke drawn anew (or
  two points from it) holds none back, one in a letter's own points that letter, and one at
  a join that turns back (above) the letters on either side. An alignment that cuts a
  joined stroke elsewhere than the letters meet so gives none of the letters a kink.
- **Spacing with the pull.** A pulled character's profile and middle for the spacing above go
  towards its glyph's as far as it is pulled (a joined pair's two letters towards the pair's).
- **Without a letter model** only the line-level corrections apply (FR-022).
- **The shape guard (SC-004, FR-037).** Each pulled character's neatened ink must be nearer one
  of its own versions (the glyph it is pulled to among them) than any version of another
  character, whatever their strokes (its ink without a joining stroke drawn anew): each as
  one sequence of 48 points along its strokes in writing order (each stroke as many as its
  share of their length, a pen lift no part of it), centred, at the line's x-height, compared
  point by point (RMS). Ink written nearer another character already (a hasty letter can be)
  may stay so, but the neatening may not take it further that way than it was written. One
  that fails goes back to the line level alone (`shape-guard`), the others keep their pull,
  and the line is neatened again (with the flow check, at most three times). A joined pair, the font's own glyph for
  both, isn't checked. Nothing is read again, and no check holds back the whole line.

**recognize** is `begin`, a stroke per `;`-separated part of `STROKES`, `read`, `end` in one line,
for a client that has the whole ink at once. It stores nothing.

**samples** lists the ids of the samples this client confirmed, in the order they were stored;
`all` lists everyone's and needs the client in the `readers` setting. **list** is the same
listing with, per sample, its confirmation time (seconds since 1970), source, language, text and
the first reading kept when it was written (`READ`, empty when none), both text fields escaped:
what a client shows of its samples without fetching each one.

**mark** (spec 003 FR-001, FR-002) says how session `S`'s writing is meant: `WRITTEN` `careful`
(written to "Write it your best"), `quick` (the quick half of a pair) or `-`, and `PAIR` the link a
quick and a careful sample share (16 hex digits the client makes at random) or `-`. Samples the
session keeps from then on (`confirm`, `donate`) carry them as `written` and `pair` (sample
format); it lasts until the session ends or the next `mark`. Anything else is `bad-mark`.
**marked** lists the client's samples that carry a marking or a link (with `all`, everyone's, as
for `samples`), `-` for the part they don't have. A pair whose other sample was deleted links
nothing.

**prefer** (FR-003) records that of two of the client's samples the person chose `CHOSEN` over
`OTHER`; with `CHOSEN_CHAR OTHER_CHAR`, one character of each, by its place in the sample's text
(0-based code points). Errors: `unknown-sample`, `denied` (another client's sample, unless a
reader), `bad-char` (no such character, or the same sample and character twice). "Both fine" and
"Skip" record nothing: the client sends nothing. **preferences** lists the client's preferences
whose two samples are both stored (`-` for a whole sample). Deleting either sample takes the
preference with it; so does erasing them. **sample** returns one
sample's line (sample format v1, escaped as a text field): the client's own, or any with
`readers`. Both need a client name from `hello` (`no-client`) and are what an app that builds a
font from the person's writing uses.

"Donation" is the internal name of what the person sees as a contribution (spec 001 FR-014).

**donate** (FR-014): with a donation started (`glassine-handwriting donation start`), adds the
session's strokes with `TEXT` (the prompt) to the donation, separate from the person's samples,
checked and stored like a prompted `confirm` (`skip fit SCORE`, `keep`). `TEXT` must be one of
the prompts shipped for the language: a line of the model's `prompts.txt` or of a `.txt` file in
its `prompts/` directory (below); else `skip prompt`. `COUNT` is the number of donated samples,
`SAMPLE` the donated sample's id: the same as a `confirm` of the same strokes and prompt gives, so
a client can take both back with one `forget`. `skip off`: no donation started.
In a language with no ink model (the line's language, as in `confirm`), `TEXT` is checked against that language's prompts, never English's, and the sample is the unchecked one `confirm` stores (spans `inferred`, no reading).

**forget** takes back one of this client's samples (a Discard right after it was kept): it is
deleted from the samples, and from the donation when it is there too. `WHERE` is `samples`,
`donation` or `samples,donation`. A sample of another client is `denied` (unless the client is in
`readers`); an id in neither is `unknown-sample`. Needs a client name (`no-client`).

Error reasons: `bad-line` (wrong number of fields, a bad number), `bad-id`, `bad-session`,
`bad-client`, `unknown-verb`, `bad-escape`, `bad-units`, `bad-lang`, `bad-field`, `bad-points`,
`bad-count`, `bad-area`, `bad-prompt` (empty or more than 512 characters), `bad-source`, `bad-strength`,
`bad-text`, `bad-align`, `unknown-session`,
`too-many` (strokes in a session), `busy` (sessions), `no-model` (no model for any of the
languages), `no-client`, `denied`, `unknown-sample`, `too-long`, `store` (the store can't be read
or written; nothing changed), `memory`.

## Several languages (FR-006)

`LANGS` (or the setting `languages`) with more than one language reads each line in the
better of them. One base model reads the ink whatever the languages; each language adds its
character model (`LANG/chars.gclm`) where it has one, and the person's learned words for it. A language
that has a character model but no `recognizer.ghm` of its own is a *layer* of the base
model in use: the first listed language with a base model of its own; where none is listed
(`LANGS` is `de` and only English has a base model), the first language of the default
`languages` with one, else `en`. A listed language with a base model of its own that isn't
the one in use is left out (one base model reads the ink); a listed language with neither a
base model nor a character model is left out; at most 4 layers count. A layer must also be
*readable* (contract 1.17): the base model in use has every letter of its character model (the
characters of its alphabet, `recognizer.ghm`; digits, punctuation and symbols the base model lacks
don't count, as it never produces them). A language whose character model has a letter the base
model can't write (German's umlauts beside an English-only model of 82 characters) is left out as
a language with no model: beside other languages it takes no part in the choice, and listed alone
it reads nothing (`error no-model`, a `prompted` confirm is stored as written, a `picked` or
`corrected` one is skipped, `confirm`). A client that offers a language to write in offers the readable ones: the
others have nothing to read with until a base model that covers their letters is installed
(model 7 covers German; the 82-character models don't; see **languages**, below). Samples a person
confirms are stored with the language chosen for the line (contract 1.14; a layer with no ink model
of its own gives the unchecked sample of `confirm`, never the base model's language).

**languages** (contract 1.18) names the languages a client can offer to write in: `languages ID K
LANG×K`, in alphabetical order. A language is listed when a request listing only it reads it: a
directory of the model directory (a link to a directory counts) named as a language that has a base
model of its own, or a character model that the base model in use can write (above). So a model
that covers German lists `en` and `de` though German has only a character model, and a model that
doesn't lists `en` only; a directory with neither, or with a character model the base model can't
write, isn't listed. The list is read from the model directory at each request, so it follows an
installed or removed model. `glassine-handwriting languages` prints the same, one language per
line, without starting a session. A `picked` or `corrected` confirm in a listed language is stored; in
one that isn't listed it is skipped (`confirm`, `no-model`).

- **Choice.** In a field that reads with the character model (a prose, name or letters
  field; not `read … raw`, not the setting `chars = off`), each read gives every layer's
  character model the ink and takes the best *total* each makes: the ink's log-probability
  of a reading plus that character model's score of it (Characters), best over the readings
  the search scored. The layer with the highest total is the language of the line. The words
  don't take part (a language with learned words would otherwise win over one without; the
  words pay or cost per word, the character model alone is the same measure in every
  language); ties go to the earlier listed. The reading the client gets is then read with
  that language's learned words (prose field) and character model, as a single language is.
  A `read … chars` and a plain `read` of the same strokes choose the same.
- **Hint.** A request that lists one language (`LANGS` `de`) has no choice: that language's
  layer reads every line. A client that knows the language says it that way; the setting's
  list is the person's default only.
- **No flapping.** A language that leads every other layer's total by more than 1.0
  (natural-log units) is *committed to*: it stays the language of the session's later
  reads, which come after every stroke and every removal, until another layer's total is
  better than its own by more than 1.0. Until a language is committed to, every read takes
  the best layer (the earlier listed on a tie): the first strokes of a line say little
  and are not held to a guess. The commitment ends with the session's last stroke removed
  (and with the session). A client starts a new session for the next line.
- **Cost.** One base model is loaded. Each layer beyond the first adds one search with its
  character model to each read, and its character model (a mmap'd file) to memory. With
  one layer (one language listed, or no other layer) a read is exactly what it was without
  this rule.

## Fields (FR-011)

The recognizer applies the rule itself, whatever the client sends:

| Field | Reads | Reads with | Learns |
|---|---|---|---|
| purpose `password` or `pin`, or the hint `sensitive_data` or `hidden_text` | no (`private`, nothing kept) | – | no |
| purpose `normal` or `-` | yes | learned words and the character model | yes |
| purpose `alpha` or `name` | yes | the character model | yes |
| purpose `email` or `url` | yes | the ink alone | only when the keyboard's `addresses` setting is `learn` |
| `terminal`, `digits`, `number`, `phone`, `date`, `time`, `datetime` | yes | the ink alone | no |
| a purpose or hint this version doesn't know | yes | the ink alone | no |

The hints `completion`, `spellcheck`, `auto_capitalization`, `lowercase`, `uppercase`,
`titlecase`, `latin` and `multiline` change nothing. A FIELD with characters other than lowercase
letters, `_` and `,` is `bad-field`.

## Settings

`$XDG_CONFIG_HOME/glassine/handwriting.conf` (or `~/.config/glassine/handwriting.conf`),
`KEY = VALUE` lines, the last one of a key wins. Read at each request that needs them.

| Key | Values | Default |
|---|---|---|
| `learning` | `off` (also `false`, `0`) stores no samples and adapts nothing | on |
| `languages` | languages in order (`en,de`), used when a request's `LANGS` is `-` or empty; several read each line in the better one (Several languages) | unset: the locale, then `en` |
| `readers` | client names, comma-separated, that may read every client's samples | none |
| `words` | `off`: readings without learned words (Words) | on |
| `chars` | `off`: readings without the character model (Characters) | on |
| `models` | a full path: the base models' directory instead of `/usr/share/glassine/handwriting` (another set installed beside the default one, Base models); taken at the next request; a directory that isn't there is passed over | unset: the system's `models` in `/etc/glassine/handwriting.conf` (the only key read there), then the built-in directory |
| `recognizer` | `local`: the person's installed recognizer where one is usable (Installed models) | `shipped` |
| `aligner` | `local`: the person's installed aligner where one is usable (Installed models) | `shipped` |

The keyboard's `predict.conf` (`learning`, `addresses`) counts too: learning is off when either
file says so, so the keyboard's one learning switch covers handwriting (shell spec 006 FR-008).
Turning learning off keeps what was stored; erasing is separate.

## The store

`$XDG_DATA_HOME/glassine/handwriting` (or `~/.local/share/glassine/handwriting`): directory
0700, files 0600, created by the first write, never by a read or a private field. `lock` is the
lock (`flock`, exclusive) every writer holds; files are replaced through `NAME.tmp` and a rename.
Nothing in it leaves the device except by export or a donation the person writes out.

- `samples.jsonl`: one sample per line, sample format v1. The recognizer stores `spans` from its
  own alignment (`spans_source` `inferred`) and times starting at 0. The alignment follows the
  order of writing, so a dot or a bar made after later letters would sit with the letter written
  last before it; before a sample is stored its spans are put right by where the ink lies, by
  the letter model's rules (The letter model and the font: a late short stroke to the character
  it lies across or over, a neighbour's stroke out of a mark's span, and, of two neighbouring
  characters whose strokes are each one character's alone, the strokes that lie over each other
  along the line to the same character, so a "#" cut after its stems keeps its bars; strokes
  across two characters, joined writing, stay as they are; a stroke changes character only to
  one that has fewer strokes than its character usually has, from one that has more, and the
  bar of a t, f, F, E, A, T, H, z, J, =, +, 5 or # that touches that letter's own ink, and the
  second stroke of a k, x or y, never leave it), so they don't depend on
  the order the person wrote in. Samples are appended; a
  deleted one is cut off the end of the file or, when other samples follow it, overwritten with
  spaces where it is (a line of spaces is no sample), and the file is written anew without those
  once they are a quarter of it. A line that is not a whole JSON object (zero bytes or a line cut
  short by a crash) is no sample either.
- `samples.meta`: first line `glassine-handwriting-meta 1 GEN` (format, version, erase count),
  then one line per sample, tab-separated: `ID CLIENT TIME SOURCE LANG` (`TIME` seconds since
  1970; `CLIENT` `-` when none was named). `ID` is the sample's id: the first 16 hex digits of a
  hash of its line, so the same sample is stored once.
- `samples.index`: derived from the two files above, so listing, counting, looking up and
  deleting never read the whole of `samples.jsonl`. First line `glassine-handwriting-index 2 INODE
  GEN` (the inode of `samples.jsonl` and the erase count it belongs to), then one line per stretch
  of `samples.jsonl` in file order: `ID OFFSET LENGTH CLIENT TIME SOURCE LANG TEXT READ MARK` for a
  sample (its line without the newline; `TEXT` and the first reading `READ` escaped as text
  fields; `MARK` its `written` or `-`, then `:PAIR` when it has a pair link), `- OFFSET LENGTH` for
  bytes that are no sample. An index of another version is made again. It is checked against the files at every
  open (inode, erase count, the last sample's id and place); lines after the last one it covers
  (written by an earlier version, or an index line lost in a crash) are added from the file, and
  an index that doesn't fit is made again from the file (also when a sample it lists no longer
  begins its line). A deletion writes the index (for the next erase count) first, then the file,
  then `samples.meta`, so a crash on the way leaves the sample with its client and time or takes
  it out. A store without an index gets one at its first open.
- `size`: the person's letters as measured for the size (above): first line
  `glassine-handwriting-size 1`, then `ID KIND V0 V1 PER_MM LINE EM` per sample in use (`KIND` 0
  nothing to measure, 1 a word: its small-letter and capital heights, 2 a lone small letter, 3 a
  lone capital, digit or tall letter: its height in `V0`; the sample's units per millimetre and
  area line, 0 when unknown, and `EM` 1 for `em`). Derived like the index: made again from the
  samples when it is missing (written by a reading that needs it, skipped while another process
  holds the lock); a deletion takes the sample's line out with it, an erase removes the file.
- `preferences`: one line per preference, `CHOSEN OTHER CHOSEN_CHAR OTHER_CHAR` (sample ids;
  `-1` for a whole sample). A deletion takes a sample's preferences out before the sample.
- `marks`: the person's marks on the letter model (spec 003 FR-031), one line per sample and
  character, `ID CODEPOINT MARK` (tab-separated, the code point in hex, MARK `out`, `way-out` or
  `favourite`). A deletion takes a sample's marks out with it, an erase with the samples (all, or
  the client's). Never exported or donated.
- `lookalikes`: the person's look-alike picks (Characters, Look-alikes), one line per pair,
  `SAMPLE CLIENT READ CHOSEN` (tab-separated; `SAMPLE` the sample the pick made, `-` for one
  refused; `CLIENT` `-` when none was named; `READ` and `CHOSEN` code points in hex), the
  newest 4096 kept. A deletion takes the sample's lines out with it, an erase of a client's
  samples that client's lines, an erase of all samples the file. Never exported or donated.
- `adaptation/LANG/current`, `previous`: the adaptation in use and the one before (below);
  `state` (`SAMPLES GEN TIME ID`: what the last run saw, the confirm time and id of the newest
  sample in it, so it doesn't run again for nothing and can count what came since); `log` (one
  line per run: `TIME kept|rejected TRAIN HELD ERROR_BEFORE ERROR_AFTER`).
- `kit/LANG/meta`, `stats`, `lines/ID` and `kit.budget`, `kit.run`: the generated lines kept for the
  adaptation of the base model `LANG` (Generated lines, below). Never samples: not in `samples.jsonl`,
  the index, an export or a donation.
- `letters/model`: the letter model (below); `letters/usable` (its usable samples, below); `letters/matched` (the letters found in samples stored without, docs/generator.md, "Their own ink"); `letters/font` (`NAME VERSION PATH`, tab-separated:
  the installed font, PATH its Regular style's file; then `style STYLE PATH` for Calligraphy and Brush and `nib DEG`,
  the nib angle it was made with, and `random on` when made with random alternates; a font installed before the styles has the first line alone) and `letters/font-version` (the last version made, so a removed and
  remade font doesn't reuse one) and `letters/font-model` (a hash of the letters the installed
  font was made from, of the base and of the way the font is made). An erase of all samples or of a client's takes out the letter
  model and its files (the erased samples' preferences go with them) and makes Autograph again
  from the base, its version counting on (without a base the font and its files go).
- `donation/licence` (`CC0-1.0` or `CC-BY-4.0`), `donation/samples.jsonl` (kept like
  `samples.jsonl`) with its index `donation/index` (first line `glassine-handwriting-donation-index
  1 INODE 0`, then `ID OFFSET LENGTH` or `- OFFSET LENGTH`), and `donation/donor-id`: the donor ID,
  a random UUID (version 4, from the system's random source, nothing about the device or the
  person in it), made when a donation is first started and kept when a donation is erased.

A running recognizer picks up a new adaptation at its next reading.

## Writer stores (contract 1.3, FR-021)

Contract 1.3 adds stores for guest writers of the samples app (spec 002 FR-014 to FR-025). A
program of contract 1.2 has none of this: it takes `--writer` and `writer` as a usage error
(exit 2), so a client can tell. `hello` still answers 1.

**Where.** `$XDG_DATA_HOME/glassine/handwriting-writers/WRITER/` (or
`~/.local/share/glassine/handwriting-writers/WRITER/`), beside the person's store, never inside
it: directory 0700, files 0600, laid out and locked like the person's store (above), with its
own `lock`. `WRITER` is 16 lowercase hex digits from the system's random source, made by the
recognizer when it creates the store; it says nothing about the writer, and is not the
writer's donor ID. A writer's name never reaches the recognizer; the samples app keeps it.
`handwriting-writers/` itself (0700) holds only the stores and, while one is being removed,
`.removing-WRITER`.

**Naming the store.** A writer's store is used only when named, with `--writer WRITER` before
anything else: for the line contract `glassine-handwriting --writer WRITER [-i IDLE_SECONDS]`,
so every request of that process is for that store, and for every command,
`glassine-handwriting --writer WRITER samples …`. No variable chooses a store; without
`--writer`, everything is the person's store, as before. A `WRITER` that isn't a store (never
made, or removed) is refused: a process exits 1 at start with `unknown-writer` on stderr, a
command exits 1 the same way, and a request of a running process whose store was removed
meanwhile gets `error ID unknown-writer` and keeps nothing.

```
glassine-handwriting writer new               create a store; prints WRITER
glassine-handwriting writer list              WRITER SAMPLES DONATION per store
glassine-handwriting writer remove WRITER     delete that store for good; prints removed
```

`writer remove` takes the store's lock, renames it to `.removing-WRITER` and deletes that, so
the store is gone from its name when the command returns; a `.removing-*` left by a crash is
deleted at the next `writer` command or open of any writer store. A process of the removed
store finds it gone at its next request.

**What a writer's store does.** Everything the person's store does for samples, preferences,
marks, the size measurements and the donation, with the same requests and commands: `confirm`,
`donate`, `forget`, `samples`, `list`, `mark`, `prefer`, `sample`, `samples stats|list|erase|
delete|export`, `donation …` (its own `donation/donor-id`, made at its first `donation start`,
kept when its donation is erased, replaced by `donor new`), `read`. The person's `learning`
setting doesn't apply: a writer's prompted samples are kept whatever it says. Readings are the
base model's alone, with the writer's own size measurements (Size) and the character model;
never the person's adaptation, learned words (the predictor's `words` file is not read) or
letter model. `words`, `chars` and `languages` from
`handwriting.conf` apply as for the person.

**What it refuses.** For a writer's store: `neaten` gets `error ID writer-store`; `adapt`,
`adaptation`, `letters …`, `font …`, `learning` and `samples import` exit 2 with `writer-store`
on stderr. An idle exit of a writer's process starts no adaptation.

**The person's store.** `samples stats` without `--writer` also prints `writers N`, the number
of writer stores, so the settings app can say they are kept. `samples erase`, `samples export`
and `import` without `--writer` cover the person's store only; no erase of the person's store
touches `handwriting-writers/`.

**The service.** The handwriting service (docs/service.md) serves the person's store only; the
samples app reaches a writer's store through a process or command of its own with `--writer`.

**Moving a store into a writer's store.** A store kept elsewhere (another `XDG_DATA_HOME`'s
`glassine/handwriting/`) becomes a writer's store by hand, with no recognizer running for
either: `writer new` gives `WRITER`; then everything in the old store except `lock`,
`adaptation/` and `letters/` (what a writer's store has none of) is copied into
`handwriting-writers/WRITER/`, keeping the names, directories 0700 and files 0600. The writer's
samples, preferences, marks, size measurements and donation, with its `donation/donor-id`,
are then that store's; `writer list` counts them.

## Adaptation (FR-009)

`glassine-handwriting adapt` trains a small head (a residual adapter on the encoder's output and
the output layer; the encoder stays as shipped) on the person's samples. Samples
the base model was trained on (confirmed at or before the time its file records, below) are left
out: neither learned from nor held back, so a head learns only what the base model hasn't seen and
its check isn't made on samples the base model already knows. Of the rest, one sample in five (by
its id) is held back. A run starts from the head in use for this base model when there is
one (its weights are the start; the same recipe, 5 epochs, and the mean of the weights over the
last 2 epochs is trained, and the new head is the mean of that and the head in use, weight by weight, so a retraining moves the head in use only half way), and from the base model alone (the identity adapter) when
there is none: a new person, or a new base model, whose heads don't apply. The run keeps the new head by the
**keep rule** (spec 001 FR-009), on the held-back samples in parts: *text* (samples of more than
one character), the text of each *language* (the sample's language, as stored, with at least 200 held-back characters), and
*single characters* (samples of one character). References are the best of the head in use and the
`best` head (the kept head with the lowest text error when it was kept, stored beside `current`,
measured again on the samples held back now), per part. The new head is kept when text is at most
0.2 points above its reference, every judged language at most its margin above (0.4 points, or one standard error of its error rate, `sqrt(p (1 - p) / n)` over its `n` held-back characters, when that is larger: about 0.8 points for German with 1000 held-back characters; a retraining of the same samples moves such a small part by that much by chance), single characters at
most 1.5 points above, and it is lower than the head in use in text or in single characters (all errors
are character errors in percent points). The margins are set from the run-to-run spread of this recipe
retrained on the same samples. With fewer than 40 held-back single characters or fewer than 500
held-back text characters the old rule applies: kept only when the error over all held-back samples is lower than the
head in use's. Then the current one becomes `previous`, and the new head becomes `best` when its text
error is lower than the old best's (`adaptation revert` swaps `current` and `previous` only; `best`
is not shown). A new head is calibrated on the same
held-back samples (Calibration) and keeps its temperature; when the run has nothing new to
learn from, or the new head isn't kept, a head in use without a temperature (made before
calibration) gets one from the held-back samples, nothing else in it changed. It needs 40 samples to learn from and 10
held back, runs only when something changed, and, unless `-f`, only while charging and idle, and
stops when the charger is unplugged. With `-r` the person asked for it in a client (spec 002):
charging is enough, and it runs at the lowest priority so the device stays usable. An adaptation belongs to one base model file (its hash is in
the file); after a model update it is ignored until the next run.

Each run (not a skipped one) appends a line to `adaptation/LANG/log`: `TIME kept|rejected TRAIN HELD
ERROR_BEFORE ERROR_AFTER kit K N gate WHY text IN NEW lone IN NEW [real-only]`, the first fields as
before (character error over all held-back samples, 0 to 1); `WHY` is `plain ok|no-gain` (the plain rule) or
`rule ok|no-gain|text|lone|lang:XX`, and the last four numbers are the held-back error of text and of
single characters for the head in use and the new head. A reader of the log takes the first
nine fields and ignores what follows (`real-only`, when present, is still the last word).

An adaptation is the base model's, so it is kept under the language that has the base model
(`adaptation/en/`), and it learns from the samples of every language that reads with it: that
language's own and its layers' (Several languages: a language with only a character model that the
base model can write; model 7's German). `adapt -l LANG` and `adaptation [show|revert] -l LANG`
for a layer mean the base model's adaptation: `-l de` and `-l en` are one adaptation, made from
both languages' samples, and `adapt --plan` counts the same for either. A language that no base
model reads has none: `adapt` says so on stderr and exits 1. Every failure of `adapt` (also with
`--progress`) prints its reason on stderr and exits 1, never silently. An erase while it runs drops its
result.

## Generated lines (kits; contract 1.20, spec 010)

When the generator (spec 007, its own package) is installed and the person has written enough, the
recognizer writes extra lines of ink in their style and the next adaptation learns from them as well
as from the real samples. They are kept apart from the samples, per base model, and nothing else
learns from them.

**The rules, and where each is kept.**

- A generated line is never a sample. It lives in `kit/`, not in `samples.jsonl`, the index, `size`,
  an export (`samples export` holds samples and adaptations, not the kit; an import works the kit
  out again), a donation, a count or Coverage. A confirm, `samples import`, the donation and
  `generate --style` refuse a line with `provenance.generator`.
- The style a kit is written in is worked out from real samples only: written to a shown text
  (`source` `prompted`) with strokes assigned to characters, in a language that reads with the
  kit's base model, not held back (the id rule of the adaptation: `ID % 5 == 0`), with a small letter
  (`acemnorsuvwxz`), at most 40 of them: the longest texts first, then by id. A kit line's text is never a held-back sample's text; texts come from the language's
  `prompts.txt` and `prompts/*.txt` and the person's own samples' texts, the characters they wrote
  least first, within the characters the generator and the base model have, a word at most 10
  characters.
- Adaptation learns from at most 5 generated lines per real sample it learns from (`HW_KIT_CAP`),
  after the real samples. Held-back samples and the check on them are real only. Minimum sample
  counts are of real samples. When there are generated lines, a head from the real samples alone
  is trained too, from the same start, and the head with the lines is kept only when its error on
  the held-back samples is lower than that one's and lower than the head in use's; otherwise the
  real-only head is kept if the keep rule keeps it, else the run is rejected (`log`
  says `real-only` when the real-only head was the one considered). With no generated lines
  nothing changes: one head is trained. A run with generated lines takes about twice as long
  (two heads are trained). Lines the base model can't read, or whose text is a held-back sample's,
  are left out.
- A kit belongs to the base model (its hash) and the generator (its hash) it was made with: a run with
  another of either removes the lines and starts anew; adaptation uses only a kit whose base hash is its
  own.
- A kit follows its samples (FR-012). Each line points at a style record (`meta`, `s` lines): the sample
  ids it was written from. `samples delete ID` removes, in the same lock, every line whose style holds
  the id; `samples erase -c CLIENT` those written from that client's samples; `samples erase` every kit.
  So deleting one of the (at most 40) samples a style was made from removes the whole kit, not part of it.
- A generated line is marked wherever it is kept: `source` `synthetic`, `provenance.generator`
  (`model`: the generator file's hash, `draft`, `seed`, `drafts`, `quality` counts, docs/generator.md)
  and `provenance.kit` (`use` `adaptation`, `base`, `style`, `origin`). Lines are in `em` units, the
  x-height 0.45. A piece with a chunk every draft of which was rejected (`quality.all_rejected`) is
  not kept and is counted (`rejected`). With the setting `generation_read = on` (off by default) every
  chunk is also read with the language's base model, and a draft read too far from its text is rejected
  (`--reject-misread`, docs/generator.md); a run then takes about twice as long.

**When.** `kit run` writes lines for a base model until its target (5 per real sample the adaptation
learns from, `adapt --plan`'s first count), a limit or a stop. The recognizer in the background
(`serve`, after `adapt` and the letter model, same conditions) runs it at the lowest priority; a client
can start it (`kit run -r`: charging is enough). It needs learning on, the switch on, the generator
usable, 20 real samples a style can be made from (`samples` below) and charging (and idle, unless `-r`
or `-f`). It ends when the charger is unplugged, the person writes (the recognizer's first `stroke`
signals the run, at most once a second; a client only opening is not writing) or on SIGTERM, within a second: the piece in work is dropped,
finished lines stay. Time used counts per day (`kit.budget`, local date); space is the bytes of all kits.

**The page's needs.**

```
kit status [-l LANG]     tab-separated lines (a layer's language means its base model's):
   state       ready | waiting | done | off | learning-off | no-generator | generator-unusable | no-model | limit-time | limit-space
   generator   usable|unusable|missing  ID   (a generator of architecture 2 is usable with state no-generator: it
                                            writes for `generate --own`, not kit lines; docs/generator.md)
   switch      on|off
   samples     REAL  NEED  MORE        real samples a style can be made from, 20, how many more ("Write MORE more prompts")
   lines       N  TARGET  BYTES        this kit
   last        TIME                    when a line was last made (0: never)
   rejected    N                       pieces not kept
   time        USED  LIMIT             seconds today
   space       USED  LIMIT             bytes, all kits
   stop        REASON  TIME            why the last run ended: done, max-lines, limit-time, limit-space, unplugged,
                                       writing, stopped, no-texts, style, changed, error; - none
   running     PID                     the pid of a run going now (any client's; `kit.run` names a live glassine-handwriting
                                       process), 0 none; a stale pid (process gone) is 0. Added in 1.20 (the last line)
kit list [-l LANG]       ID LANG TIME TEXT per line, in the order made
kit show ID              the line's JSON (the ink to show labelled "Generated")
kit remove ID            removed | none
kit remove --all [-l LANG]   the number removed (every kit without -l)
kit switch [on|off]      the setting `generation` (on by default); off stops runs and keeps the lines
kit limits [--minutes N] [--mib N]   `minutes` and `mib`: settings `generation_minutes` (90) and `generation_mib` (200)
kit run ... --progress   plan TARGET HAVE; line ID HAVE TARGET; rejected N; skip WHY; stop REASON
```

`remove` never touches a real sample, an adaptation or Autograph's letters. A writer's store has no kit
(`writer-store`, exit 2).

**Measuring (spec 010).** `adapt --measure` (implies `-f`, writes nothing) trains a head from the real
samples alone and one from the real samples and the kit, from the same start, and prints
`measure BEFORE REAL KIT GAIN TRAIN KIT_LINES HELD`: the held-back error of the head in use, of each new
head, and `GAIN = (REAL - KIT) / REAL` (SC-001: at least 0.10 for people with a first session, not
negative for anyone; the held-back samples are real and no line was written from them or has their
text). `adapt --no-kit` learns from the real samples alone. `kit spot [--set ID] [--limit N] [FILE]`
(SC-003) reads the answers of "Which one did you write?" (`handwriting-spot/answers.jsonl`,
samples.md): the first answer to each pair in file order, the first 100: `spot FIRST OWN IMITATION
CANT RATE VERDICT`, `RATE = OWN / (OWN + IMITATION)`, `VERDICT` `pass` at 0.65 or lower over 100,
`fail` above, `open` before 100.

**The generator's package** (spec 007 FR-002). Weights and statistics ship as their own package, apart
from the recognizer and the base models, with their terms (non-commercial). Looked up in the first of:
`$GLASSINE_HANDWRITING_GENERATOR`, `$XDG_DATA_HOME/glassine/handwriting-generator` (when it holds
`generator.ghg`), `/usr/share/glassine/handwriting-generator`: `generator.ghg` (the model, docs/generator.md),
`generator.ghq` (pooled statistics, no ink) and the package's terms next to them (`LICENSE`/`TERMS`,
`README`). It is usable when both load (a `ghg` the loader accepts, with finite weights, and a `ghq`).

## The letter model and the font (spec 003)

`glassine-handwriting letters build` makes the letter model from the person's prompted samples:
for each character, a version for each way they write it often enough (up to 5). A character's sample is usable
when its spans are exact (`spans_source` `exact`, as the samples app stores them), or the sample
is one character alone kept with `keep` after a failed check (its strokes can only be that
character's: lone full stops and commas fail the check most often), and its strokes
are its own (not shared with a neighbour; letters written joined count as below, but never
towards coverage); a character is
covered with 3 usable samples (unless none of its versions can be measured: no baseline or
x-height to put it on). The spans follow the order of writing, split halfway between where the
recognizer saw two characters, so before a character's strokes count as its own they are put
right by where the ink lies:
a stroke the alignment put with several characters goes to one of them alone when it lies
beside the other strokes of another (across at most a quarter of the narrower of the two, and
not under ink above it, so an i's dot keeps its stem), such as a letter's stroke in a full
stop's span; and a short stroke (at most 0.4 area lines, or half the sample's median stroke
without an area) written after the strokes it belongs with goes to the character it lies
across (its middle over that character's ink, or over half of the narrower of the two, or
touching its side), from the top of that character down to its baseline (rising at most that
character's height above it, or above the rest only where the character has ink above: i, j,
`:` `;` `!` `?` `=` `%` `"` and accented letters); a dot or accent above an i, a j or an
accented letter goes to the nearest one up to two of its heights (or a fifth of the area's
line) to either side. Of several, the one whose ink its middle is over, then one it lies
across, then one it touches; among those the one it is centred over. That covers an i's or
j's dot, the bar of a t or an f, the arms of an E, the bar of an H and the second stroke of an
x or a k, in words as well as alone. A stroke that is all a character has stays with it, and so
does one longer than 0.8 of the rest of its character's ink (an H's second stem is no late
stroke). Then a character's strokes are its own only when no stroke of a neighbour in its word
(the next two characters either side) crosses its ink or starts or ends within 0.1 of its
height of it: an f's or a t's bar written on into the next letter, a p's, b's or d's bowl begun
on its stem and run on into it, a lead-in through the letter before. Such a letter has a part
in the other's ink and the other a part of it, so neither is usable there (no way of writing a
letter lacks its bar or its bowl, and none of the next letter starts with one). In a sample whose strokes were cut
at its joins (`cut_at_joins`, docs/samples.md) a stroke ending where its neighbour's begins is
the cut, and this rule is not applied.
**Letters written joined (FR-007).** The versions are made in two passes. The first takes the
samples written apart alone. Then each stroke that the spans give two or more letters of one word
(and no other) is cut where its parts best match those letters' versions from the first pass:
in order, each part against the stroke of a version with the letter's stroke count that it takes
the place of (the best of them: centred RMS at the sample's x-height plus a quarter of the log of
the lengths' ratio), the least total, the cut placed at no more than 96 of the stroke's points
(12 per letter for more than 8 letters), as neatening's shape cut is (the cut is a function of its own: with a point aligner, Neatening, it is the aligner's split, the shape cut where that gives a letter fewer than two points; the aligner is then one of the model's inputs). Within its
part a letter's own ink is where that part matches the version's stroke best when up to half
the part at a joint end is let go: what is let go is the joining stroke, the letter's entry
before it and its exit after it. A letter whose strokes are all its own or cut so, not left out
by the person, becomes a version of the character, weighted as one written apart is (how it was
written, how well it was read); it joins the way of its stroke count whose versions it is
written like (within 0.6 x-heights of the way's first sample), the nearest, else none, and only
a way that gives a version. The second pass makes the versions again with these: the ways,
which ways give versions, the character's samples and coverage, the versions' use and samples
(`use`, `ids`), the marks and the neighbour rules stay those of the samples written apart; the
letters written joined join the versions' averages and best versions. Each version keeps the
entry and the exit of the joined letters written like it: the mean of theirs (8 points along
each by its length, from the version stroke's first or last point), at the stroke most of them
have one at. Without joined ink the second pass isn't made (with `GLASSINE_HANDWRITING_LETTERS_STATS`
it is, and makes what the first does). One character's build cuts by the model's versions of
its neighbours.
Its samples are grouped by stroke count, each resampled by arc length (strokes in the order
written) and centred; within a stroke count, the ways of writing it are the samples within 0.6
x-heights (RMS) of each other, taken greedily from the one with the most such company, so a
different stroke order or shape is another way. A way gives a version when it holds at least 3
samples and at least a tenth of the character's (a slip, a lead-in or a neighbour's part stays
out; with no such way, the largest one). Each sample is weighted by how it was written (careful
above quick), the person's picks (the chosen character or sample up, the other down), how well it
was read (its stored first reading against the prompt) and how close it is to its way's typical
shape. Each way's seed is its most supported sample, the most used way first; while a character
has fewer than three versions, further strong samples of its ways that differ from those chosen
and have company seed more (so repeated letters don't look stamped). A version is the weighted
average of the samples near its seed (within 0.3 x-heights RMS by arc length, weighted by a
Gaussian of 0.15 around it), registered before they are averaged: resampled by arc length, the
same point of the letter (a loop's top, a cusp) falls at a different place along each sample, and
averaged point by point the loops would shrink, the cusps round off and the letter come out
shorter. So each sample is matched to the version point by point along each of its strokes by
dynamic time warping over position, direction and turning (ends with ends, each step of the
match at most two points on one side for one on the other, within a quarter of the stroke's
points of the diagonal), the match smoothed into a steady warp (a match point by point jumps
back and forth along the sample, which bends a smooth curve) and the sample moved as a whole to
fit; the version is the weighted average of the matched samples, starting from its seed, its
points spaced evenly along each stroke again, matched again to that average and averaged again,
three times (DTW barycentre averaging). Where it still wobbles more than the samples averaged
point by point would, both after the one smoothing pass below (its roughness: the turning at
each point less its neighbours', points that turn by more than 0.8 radians, its cusps, left
out), it is smoothed further until it doesn't, at most seven passes, the first four of them
ones that keep its size, its cusps left where they are. Then it is smoothed once more, so a single sample's jitter is gone; its `use`
is how many samples of its ways are nearest to it of the versions with their strokes, and the
versions are stored most used first. Sizes are in x-heights from the baseline of each sample's area (or of its
own letters); the line metrics (cap height, ascender, descender, slant, ink width as the app's
pen draws) come from all usable samples.

**How it was written** (FR-006, for the font's Brush style): each version keeps, per stroke, its
samples' pressure and speed at 16 points along the stroke's arc length (from its start to its
end, each sample's stroke stretched to the same length), averaged with the weights that make its
shape and smoothed once by [1 2 1] / 4, each relative to the person's median over all their usable
samples (1 = their median; stored in the metrics as `pressure_median`, the pen's own units, and
`speed_median`, x-heights per second). The speed at a point is the distance over the time of the
pen's points 2 to either side of it. A sample whose pen gave no pressure (points of 3 values) or
one pressure throughout counts for speed only; a version none of whose samples gave pressure has
no pressure profile (and one without times, none of speed). One character's build takes the
medians from the model.

**Spacing** (spec 003 FR-007; `spacing.c`), one for the font and neatening. A version's ink
profile is, per height band (8 bands from −0.6 to 1.6 x-heights, the outer two open-ended), the
leftmost and rightmost x of its strokes' centre lines, every band a segment crosses. The gap
between two letters is the narrowest distance between the first's right profile and the
second's left one over the bands both have ink in (their boxes when they share none). From
neighbouring letters of the word samples (each with strokes of its own, placed by where they
lie; gaps beyond −0.6 or 1.6 x-heights are the alignment's errors and left out) come the
values below. They follow how the person writes running text: a pair written at least 3 times
in samples of several words (sentences) takes those alone; every other pair's single-word
observations come closer by the person's running-text ratio (`run`: over the pairs written at
least 3 times in both, at least 10 of them, the median of the running-text distance over the
single-word one, within 0.85 and 1; 1 with fewer pairs), each one's distance times it and its
gap less what that takes off. Samples whose spans the alignment inferred (the fit check failed)
aren't used, as for the letters. So: the
typical gap (the median); a pair's own gap (the median, written at least 3 times); the side
shapes, the versions' left and right sides grouped by their shape (per band, how far in from
the side's outermost ink, at most 1; within 0.3 x-heights RMS, at most 16 per side, greedily
by use), and a pair of side shapes' gap (the median, seen at least 5 times); how much closer
letters stand where their profiles leave more open space (`open`, the least-squares slope of
the gap on the mean open space beyond the narrowest, at most 1). A pair's gap is its own, else
its side shapes', else the typical gap less `open` times its open space beyond the median one
(`open0`), within 0.3 x-heights of the typical gap. Word spacing is the median box gap between
words. Where a pair goes is by its letters' middles: a version's middle is the mean x of its
ink between the baseline and the x-height, each piece weighted by how far it runs up or down
(stems and bowls count, bars, hooks and connecting strokes hardly do). From the same
neighbouring letters come a pair's distance (the median from the first's middle to the
second's, written at least 3 times) and each character's reaches (the distance as the first's
right reach plus the second's left reach, by alternating medians, for a character on that side
of at least 3 pairs). A pair is set at its distance, else at its characters' reaches, applied to
the middles of the versions used; then, where between the baseline and the x-height (the
bands from −0.05 to 1.05) their profiles come closer than its gap, or than half the typical gap
when that is smaller, moved apart to it. A version without ink running up or down in the
x-height band (a mark written above it, a stem that stops short of it over a dot on the line)
takes the mean x of all its ink, each piece weighted by its length, as its middle. A pair
without a distance is set at its gap, then moved apart where ink of one lies within a band
(0.275 x-heights) of the other's height closer than that gap or half the typical gap: the
bands both have ink in alone would let a mark or a crown stand over its neighbour. A version sits on the line where the
samples it is made from sit on average (with the weights that make its shape), and is as tall
as they are on average: what averaging versions that differ a little in shape and smoothing
still take off is given back, its heights stretched from its centre (the width as it comes; not
when under 0.1 x-heights tall or needing more than 1.5 times). Its width then follows running text: every version (a joined
pair's too) is narrowed about its middle by `narrow`, the median, over the characters written at
least 3 times both in samples of several words and in single words (at least 10 of them; 1 with
fewer), of their median width in running text over that in single words, within 0.85 and 1;
its profiles and middle are measured again, so pairs stay at their distances and only the ink
narrows. A one-character build takes the model's `narrow`. The same samples and picks make
the same model, byte for byte except the build time, in any order they were stored. The model
is UTF-8 text and names only real characters (Unicode scalar values): the writer refuses a
model that would name another, and every reader (the recognizer, the samples app's font
page) leaves an entry out that isn't valid (a line that isn't JSON, a character that isn't
one), with a warning naming its line, and reads the rest.

It is made again when its inputs (the prompted samples and the picks, and the way it is built: a
revision of the build, `HW_LETTERS_BUILD` in `letters.h`, counted on when the model changes, as
for the profiles) changed: after a background adaptation (the same conditions: charging and idle), or when asked
(`-r`, any power; at the lowest priority, so the device stays usable; a client asks while it
shows a page about the letters, spec 003 FR-008). `-f` makes it even when nothing changed.

**Marks (FR-031).** The person has a say per character, kept in `marks`:
- `out`: the sample is left out of that character. It isn't a usable sample of it (not counted,
  shapes no version); it stays a sample for everything else (the reader's adaptation, base
  training, the donation).
- `way-out`: the sample belongs to a version the person left out. A version at least a third of
  whose samples (by `use`, below) are marked so is kept in the model marked `left_out` (samples
  written that way later join it without bringing it back): it is not in the font's
  cycle, not in the font and no target for neatening. A character with no other version isn't in
  the font (it stays covered in the counts).
- `favourite`: the sample belongs to the person's favourite version. The version (not left out)
  with the most samples marked so is the favourite (one per character) and counts 2 times its
  use in the cycle.

**The best version (FR-035).** Each version (not left out) has a best version: the same strokes
with the same points, made from the version's samples as the version is but with the person's
judgement counted in: a sample marked `favourite` counts 4 times, one written to "Write it your
best" (`careful`) 2 times and a `quick` one half, and per preference a sample chosen counts 2
times, one not chosen 0.3 times (for one character, the preferences that name it or the whole
sample). Neatening doesn't use it (its target is the glyph the font draws, above). When the samples all count alike, or it differs
from the version by less than 0.005 x-heights (RMS), it is the version itself and isn't stored.

Marks name samples rather than versions, so they keep their meaning when the versions are made
again: the client marks a version's `ids` (below); a model whose versions have no `ids` (built
before the marks) is outdated. A change of marks makes the model outdated;
it changes the font only at the next `font install`.

**One character (FR-032).** `letters build -c CHAR` learns one character again from its samples
and marks as they are now (any power, lowest priority; only the samples with it are read, so it
takes a second or two), puts its line in the model in place of the old one and keeps the rest
(the spacing, the other characters and the model's inputs). It prints `relearned COVERED
VERSIONS`; before the first build (the empty model) it builds the whole model instead and
prints what `letters build` prints; `--progress` first prints `progress DONE TOTAL`
lines as `letters build` does. Its versions get their side shapes from the
model's spacing.

The usable samples per character are known without a model (FR-030): `letters/usable` holds,
per prompted sample, the characters it has with strokes of their own, by the same rules as the
build. It is derived like `size`: a count or a build writes it (skipped while another process
holds the lock), a sample it lacks is read once, and it is made again when the way the usable
samples are counted changes. `letters status` counts from it, so its figures are the model's as a build would
make them now, at once.

**Model file** (`letters/model`, `letters show`): JSON lines. The first
`{"format":"glassine-handwriting-letters","version":2,"inputs":"HASH","samples":N,"built":TIME}`
(contract 1.12: version 2, whose rules may be context rules, below; a reader reads version 1
too, which has none, and refuses any other: a reader of version 1 refuses version 2, whose
context rules it would take for neighbour rules of one side),
then `{"metrics":{"x_height":1,"cap_height":…,"ascender":…,"descender":…,"slant":…,
"letter_spacing":…,"word_spacing":…,"ink_width":…,"x_height_per_line":…,"base_below_guide":…,
"x_height_mm":…,"pressure_median":…,"speed_median":…}}` (the spacing's typical and word gaps;
`x_height_per_line`, `base_below_guide` and `x_height_mm` what a sample without letters to measure
its x-height or baseline from takes, which a one-character build reuses, as it does the two
medians, 0 when none), then
`{"spacing":{"letter":…,"word":…,"open":…,"open0":…,"run":…,"narrow":…,"pairs":[["a","b",GAP,N,DISTANCE],…],
"sides":[[RIGHT,LEFT,GAP,N],…],"reach":[["a",RIGHT,LEFT,NR,NL],…],"left_shapes":[[…8],…],
"right_shapes":[[…8],…]}}` (`DISTANCE`, `RIGHT` and `LEFT` null when not learned), then per
character seen `{"char":"a","samples":N,"covered":true,"variants":[{"width":…,"weight":…,
"members":N,"use":N,"lc":L,"rc":R,"left_out":true,"favourite":true,"ids":["ID",…],"left":[…8],
"right":[…8],"middle":…,"strokes":[[[x,y],…],…],"best":[[[x,y],…],…],"pressure":[[…16],…],
"speed":[[…16],…],"entry":{"stroke":S,"n":N,"points":[[x,y],…8]},"exit":{…}}],
"slots":[V,…],"rules":[{"prev":"o","variant":V,"n":N,"same":N,"hits":…,"cycle":…},…]}` (x from the version's left
edge, y up from the baseline, in x-heights; `left` and `right` its profile, null for a band
without ink, `middle` its middle (null without one), `pressure` and `speed` how it was written,
16 values per stroke (above; each left out when the version has none),
`lc` and `rc` its side shapes; `best` its best version, as `strokes` (only when it differs; the
font draws `strokes`, so it doesn't change the font); `entry` and `exit` how it is joined when
written joined (above: `stroke` the version's stroke it leads into or out of, `n` the joined
letters it is the mean of, `points` from that stroke's first point (an entry ends there) or its
last (an exit starts there), x-heights, y up; only when it has one; not drawn in the font,
whose joins, below, start and end at the strokes' ends); `left_out` and `favourite` only when so;
`ids` the samples written
this way, those its `use` counts, sorted; no versions when not covered). A character with marks
has `"marks":"HASH"` before `variants`, the hash of its marks when it was built. `slots` is the
font's cycle (10 steps): the version the character shows at each step, each about as often as it
is used (a favourite twice as often, a left-out one never), spread out (smooth weighted round
robin); a model without it shows its versions in turn. `rules` (only when there are any) are its
neighbour rules, below, the strongest first: `prev` or `next` the neighbour, `variant` the
version, `n` the times written beside it, `same` those written as that version, `hits` and
`cycle` the held-back check. A context rule (FR-046; none in a model built with
`GLASSINE_HANDWRITING_LETTERS_CONTEXT=0`) has both `prev` and `next`: the letter between those
two neighbours; context rules come before its neighbour rules and the first that applies wins.
Then per joined pair, after the characters, `{"joined":"th",
"samples":N,"written":N,"of":N,"variant":{…}}` (`variant` as a character's, without `best`).
Last, only when some join has a shape, the joins (FR-044): `{"joins":{"pairs":[["a","b",S,J],…],
"kinds":[[E,N,S,J],…],"shapes":[{"pair":"ab"|"kind":[E,N],"n":N,"middle":M,"points":[[x,y],…13]},…]}}`:
per letter pair written at least 3 times with known strokes (by code point) `S` the times and
`J` those joined (a stroke in both); per kind (exit class `E`, entry class `N`, below) the same
counts, only those written; the shapes, the pairs' (code point order) then the kinds', `n` the
joints each is made from, `middle` the height (x-heights over the baseline) the joints pass at
their middle point, `points` from the joint's start (x-heights, y up).

**Joins (FR-044).** A joint is the stroke of letters written joined (above) from where the
first letter's own ink ends to where the second's begins (more than 3 x-heights apart: none),
13 points along its length. A version's exit is the end of its exit stroke (the stroke its
`exit` leaves from, else its last of the main body), its entry the start of its entry stroke
(its `entry`'s, else its first of the main body); the main body is its strokes at least half as
long as its longest, so a join never leaves or enters a dot, a bar or an arm; the exit class is the band of the exit's height (below −0.25, below 0.5,
below 1.25, above: 0–3), the entry class twice the entry's band plus 1 when it is right of
the version's middle (0–7). A pair with at least 5 joints gets a shape, a kind with at least 4
joints one (its joints' letters' classes from the versions they're written like). A shape is
the mean of its joints in each one's chord frame (along the chord over its length, across it
over its length; a joint shorter than 0.02 counts only for the mean end) set onto the mean
end: it keeps that curve only when, each joint left out in turn, the others' mean set between
its ends is nearer to it than the straight line, summed over the joints (nearness: the mean
distance of each one's points, 4 times as dense, to the other, both ways); else its points lie
on the line to the mean end; and only when that curve is smooth: its roughness (the turning at
each of its points, resampled evenly by length, less its local mean, squared and summed, as for
the versions) at most 0.01 (a straight line has none, a joint's wobble many times that). A shape is set between two ends turned and scaled so its ends
land on them, its bow across the line scaled by no more than 1.5 times its own length.

**Neighbour rules (FR-038).** For each character and each character written right before it
(`prev`) or right after it (`next`, a space is no neighbour), in the usable samples, the build
counts which version each occurrence is written like. A rule needs all of: written beside that
neighbour at least 6 times; the same version in at least three quarters of them, and in at least
a quarter more of them than that version's share of the cycle (a version written that way
everywhere is no way of writing it there); and a check on samples the rule is not made from:
leaving out one sample at a time, the version the other samples write most beside that neighbour
matches the left-out sample's occurrences (`hits`, summed) more often than the cycle does
(`cycle`: each occurrence matched with the share of the cycle's steps that show its version).
Versions left out count for none, and a rule for a version left out is gone. A character has at
most 16 rules; where two apply, the first wins. The character's page shows the cycle's share
("6 in 10") as before: a rule changes only the places it names.

**Joined pairs (FR-039).** For each pair of neighbouring letters (no digits, marks or
symbols) in the samples with known strokes (both with ink, neither left out of that sample),
the pair is written joined only where the ink plainly runs on from one letter into the next:
- exactly one stroke is in both spans;
- its first points, with the first letter's other strokes, are written like one of that
  letter's versions, and its last points, with the second letter's other strokes, like one of
  the second's. Written like means as close (centred RMS at the x-height, as neatening
  measures it) as 95 % of the letter's own samples are to their nearest version, times 1.25
  (those samples shaped the versions they are measured against), and that version's stroke
  there as long as the run within 2 times (not a fragment). The late strokes (an i's dot, a t's
  bar) count with their letter, in writing order;
- each run fits at one stretch of the stroke only (where it could end or start in two places,
  the cut is unclear: no joint), and between the two runs at most 1.5 x-heights of the stroke
  (the pen's way across) is left.

An alignment that gives one stroke to two letters written apart (a stem given to the letter
before as well) is no joint: the letter given the extra piece doesn't match its versions. The
pair is usable when its strokes are also none of a third character's. A pair written joined in
at least 4 usable samples and in at least three quarters of the samples with that pair
(`samples`, `written`, `of`) gets a glyph, made as a version is: of its usable samples' strokes
(every stroke of both letters, their late strokes too, in writing order), those with the most
common stroke count; at least 4 of them must be of one way (close to each other, as a
variant's versions are), each weighed by how close it is to the typical one, averaged around
it, the jitter smoothed, on the line where they sit, with its profiles and its pressure and
speed. Otherwise, and for a pair written joined less often, it is two letters; it leaves the
font at the next build. A model holds at most 256 joined pairs. They are made by a whole build
(`-c` keeps them).

**The font, Autograph (contract 1.9, FR-009, FR-011):** `font install` makes a TrueType font of the covered
characters over the base (below: every character of the base the letters don't cover is drawn
from it, so nothing falls back to a system font) in three styles (FR-034) and installs them
together as
`$XDG_DATA_HOME/fonts/glassine-handwriting/handwriting-VERSION.ttf` (Regular),
`handwriting-VERSION-calligraphy.ttf` and `handwriting-VERSION-brush.ttf`, replacing the ones before
(all three, or none when one can't be made), then runs `fc-cache` on that directory. Its family
name is always `Autograph` (a font installed under another name before is made again as
Autograph by the next install), the version counts on with every install, so apps see a new
font. The letter model starts empty (no covered characters, no spacing of its own; a model
built from no usable sample counts as the empty one), so before the first sample Autograph is
the base alone, at the base's metrics, ink width and spacing. Along the
text the font steps through a cycle of 10, the same way every time: a run starts at step 0, and
after a character or space at step s the next one is at step s + 1 (after 9, 0; after a character
the font lacks, 0 again); a character shows the version its `slots` give for that step. Each
character and the space has a glyph per step (the step-0 one is its mapped glyph; the others are
references to one of its versions), and the `calt` feature has a rule per step that turns the
next glyph into its glyph at the step after. Letters are spaced by the spacing: each version has
half the typical gap as side bearing on each side, and the `kern` feature (GPOS pair kerning
with a class per version, every step glyph in its version's class) moves every pair of versions
to where the spacing places it; the space is the word spacing less the typical gap.

After the cycle's lookups, in this order (each sees the steps already set, so the steps count on
through a rule or a joined pair and the letters around them show what they show without them):
- **Joined pairs** (FR-039, `liga`, applied by default): a pair whose two letters are in the font
  is one unencoded glyph of its own, a ligature of the first letter's step glyphs and the
  second's; text shaping keeps both characters in its cluster, so it reads, copies and searches
  as the two. It has its own profiles and side bearings and is kerned as a version is, at the
  gap its first letter sets with the letter before and its last letter with the letter after
  (its parts have no middles of their own).
- **Neighbour rules** (FR-038, a second `calt` lookup, Extension-wrapped chain contexts): a
  letter's step glyph after (or before) any glyph of the rule's neighbour (its steps, its
  versions, a joined pair it ends or starts) turns into the rule's version's glyph; a context
  rule's (before the neighbour rules) after any glyph of its `prev` and before any of its
  `next`.
- **Random alternates** (FR-040, `rand`), only in a font built with them: each letter's step
  glyphs to its versions, the cycle's 10 steps' versions as the alternates, so a random pick
  shows each as often as the cycle does. Without them the font has no `rand` feature.
- **Joins** (FR-044, two more `calt` lookups, Extension-wrapped, only when some join is in the
  font). The join of a letter pair: when the pair decides (written at least 3 times) and is
  joined (at least twice and in at least half), its own shape when both versions take part in
  it, else its kind's; written apart, none; a pair that decides nothing takes its kind's when
  that kind is written at least 10 times, joined in at least half. Per join and version the
  font has a meeting place: `A` (units right of the first version's origin, its advance) and
  `B` (the second's origin right of it), fitted by least squares (alternating means) to the
  distance the advance and kerning set each pair of versions it joins at, but never nearer
  than the second's entry `max(chord's x, 0.1)` x-heights right of the first's exit, then moved
  so that on average the first half runs the shape's share of the way across (its middle
  point's along its chord, 0.2–0.8); a version whose half would run less than 0.02 x-heights
  forwards or more than 1.5 long takes no part in that join. A half runs from the version's
  exit to the meeting place (`A`, the shape's `middle` high) along the shape's points 0–6, the
  other from there to the entry along 6–12, each set between its ends as above. Each version
  has an alternate per entry join, per exit join and per pair of both: a composite of the
  version (moved right by its entry's `B`) and its halves, its advance its exit's `A` (else
  `B` plus its own advance); it has no kerning class on a joined side, so nothing kerns inside
  a join. The first lookup (chain contexts, in the model's pair order: per pair that decides,
  apart: nothing when some kind joins the rarer pairs; joined: its shape's join, then each
  kind's, then nothing; then the kinds that join the rarer pairs) turns a letter's step or
  version glyph followed by one of the next letter that can take the join into its exit
  alternate; the second turns a glyph after an exit alternate of a join into its alternate
  entered by that join (exiting as it already does). A joined pair's ligature takes part in
  none. Regular and Calligraphy draw the halves as any stroke, Brush at its thinnest width
  that isn't a taper (at least 0.012). The font holds at most 65000 glyphs: when the joins
  would make more the last joins are left out. A model without joins has no join glyphs,
  lookups or kerning changes: its font is the one the rest of the model makes.

A preview that lays text out from the model (the samples app) applies the cycle, the joined
pairs and the rules the same way and spaces it the same way; it sets joined letters (FR-044)
apart, as without joins. The font is made only on the device
and is never donated or exported.

**The styles** (FR-034) differ only in their outlines: the glyphs and their order, `cmap`, `GSUB`,
`GPOS`, the advances and the line metrics (`hhea`, the OS/2 typographic ones: the Regular style's)
are the same in all three, so text shapes to the same places in each; each style's bounding boxes,
side bearings (its glyphs' left edges) and OS/2 clipping box (`usWinAscent`, `usWinDescent`) are its
own. Each stroke is outlined as convex pieces that all turn the same way, so the non-zero fill
makes one ink of them where strokes overlap. Names: Regular has the family as name ID 1 and
`Regular` as ID 2; Calligraphy and Brush have `NAME STYLE` as ID 1 and 4, `Regular` as ID 2, and
the family and the style as the typographic family and subfamily (IDs 16, 17); PostScript names
`NAME-Regular`, `NAME-Calligraphy`, `NAME-Brush` (NAME's letters and digits). Calligraphy's and
Brush's `head` revision is a step below the version (Regular's is the version), so where nothing
asks for a style the family's face is Regular. Widths (x-heights; `ink` the model's ink width):
- **Regular**: `ink` throughout (a quadrilateral per segment, a disc at the ends, a wedge or a
  disc where it turns), at least 0.024.
- **Calligraphy**: a broad nib at the nib angle (degrees from the horizontal, rising to the
  right; 35 unless set) swept along the stroke, rounded by its thinnest line: across a stroke
  running in direction θ it is `w_min + (w_max - w_min) · |sin(θ - nib)|`, with `w_min` = 0.4 ·
  `ink` within 0.015 to 0.05 and `w_max` = 2.2 · `ink` within 0.12 to 0.26; a piece per segment,
  the hull of the nib at both its ends.
- **Brush**: per point `ink · max(0.12, clamp(1.3 · fp · fv · fa, 0.35, 2.4) · ts · te)`: `fp =
  P^0.8` (P the pressure profile there, within 0.25 to 3), `fv = V^-0.3` (V the speed profile,
  within 0.25 to 4; `V^-0.55` without a pressure profile), `fa = 1 - 0.12 · tanh(dV/ds / 3)` (the
  acceleration, s in x-heights), each 1 without its profile; the start tapers, `ts = 0.25 + 0.75 ·
  sqrt(min(1, s / t0))` with `t0 = min(0.22, 0.3 · L)` (L the stroke's length, s from its start),
  and the end more, `te = 0.12 + 0.88 · min(1, (L - s) / t1)^0.7` with `t1 = min(0.3, 0.4 · L)`
  times the mean speed of its last 4 profile points (within 1 to 2: a quick flick thins out
  longer); a stroke shorter than 0.15 has no taper. A piece per segment, the hull of the discs at
  both ends.

The nib angle is a setting of the installed font: `font install --nib DEG` (0 to 90) makes the font
with it and keeps it in `letters/font`; an install without `--nib` keeps the font's angle (35 the
first time).

Random alternates (FR-040) are a setting of the installed font too, off unless asked for in this
interface (the samples app doesn't offer them): `font install --random` makes the font with them
and keeps `random on` in `letters/font`, `--no-random` makes it without, and an install with
neither keeps what the font has. Which apps honour them: text shaping by HarfBuzz applies `rand`
by default, picking at random among a glyph's alternates but the same way each time for the same
text (its random numbers start alike for every run of text; asking for `rand=1` picks the first
alternate instead), so apps that shape with HarfBuzz directly or through Pango, among them GTK
apps, show the random versions; tested with `hb-shape`, `pango-view` and GTK through Pango
(HarfBuzz 13.2.1, Pango 1.57.1). Apps that don't apply `rand` keep the cycle; Firefox, Chromium
and LibreOffice are not tested. The neighbour rules and joined pairs apply either way.

**The base font (FR-045):** one per language, in `/usr/share/glassine/handwriting/autograph/`:
`base.jsonl`, the default (English's), from Edu SA Beginner (an Edu Beginner school print
model), and `de/base.jsonl`, German's, from Playwrite DE Grund (the German Grundschrift, at the
weight 320 of its variable axis), both under the SIL Open Font License 1.1, each with its
licence (`OFL.txt`) and a `README` in its directory, made when the recognizer is packaged by
`tools/base-font.py`. The base Autograph draws from is that of the language the recognizer reads
by default (the first of the setting `languages`, else of the locale's language, else English,
that has a model; `en-GB` falls back to `en`): `LANG/base.jsonl` when that language has one,
else `base.jsonl`. So a language gets its own base only together with its model. The choice is
made once per process; the base's hash is part of the font's fingerprint, so Autograph is
rebuilt on the other base when the language read by default has changed. `GLASSINE_HANDWRITING_BASE` names a file instead, or a directory laid out
the same way. The default covers ASCII (Edu SA Beginner has no more); German's every
character of `tools/base-de.chars` (ASCII but `*` and `@`, the Latin-1 and Latin Extended-A
letters, German and other quotation marks, dashes, `…`, `€`, `§`, `°`), and the build fails
when the font lacks one. JSON lines: first
`{"format":"glassine-handwriting-base","version":1,"family","copyright","licence","licence_url","source","sha256","slant","measured_slant","cap_height","ascender","descender","ink_width","letter_spacing","word_spacing"}`
and, for a variable font made at an instance, `"axes"` (`{"wght":320}`; `sha256` stays the
font file's) (the metrics in x-heights, as the letter model's), then `{"char":C,"strokes":[[[x,y],…],…]}` per
character: its centre lines, x-heights, y up from the baseline, x from the glyph's left edge,
upright (the font's slant measured and taken out; `--keep-slant` keeps it). The tool fills
each glyph at a fine raster, thins it to a one-pixel skeleton, follows the skeleton's branches
(junctions, spurs and small loops of the thinning pruned, the branches through a junction
paired by the straightest continuation), smooths and simplifies them, orders the strokes as a
hand writes them (top to bottom, left to right; each from its upper or left end), and checks
every glyph by drawing its centre lines at the measured ink width back over the outline
(intersection over union at least 0.8, the dots apart): a glyph below it fails the build. A
part of a glyph that thins to nothing is a dot at its middle, each on its own (a colon's two,
a diaeresis' two). German's base leaves out `*` and `@`: Playwrite DE Grund draws them with a
swelling line that no even pen width matches to 0.8 at any weight.

The dashes longer than the hyphen (`–`, `—`) are the person's own hyphen once it is covered: its most used version at
its height, as much longer as the base's dash is than the base's hyphen (1.25 to 4 times). Samples written for a long
dash stay in the letter model and are not drawn then; without a covered hyphen, or where the base lacks the dash, the
long dashes are as any other character.

The base is never the person's: only the font, its preview (`font show`) and the fingerprint
read it, never the letter model, so neatening never pulls towards a base character (FR-014,
FR-022, FR-035, FR-043: a character only the base draws is one the letters don't cover). A base
character gets the person's metrics: small letters keep their x-height and go to the person's
ascender and descender above and below it, capitals, digits and the Latin-1 and Latin
Extended-A capitals scale uniformly to the person's cap height; it is sheared to the person's slant and drawn in the
person's ink width, in all three styles (Brush at an even pressure and speed: it has no
profiles). It has one glyph of its own (no step glyphs: after it the cycle starts again, as
after a character the font lacks), takes part in no neighbour rule, joined pair or join, and
is kerned by its profiles like a version, a pair with it placed as an unseen pair. With a base
the font's name table carries the base's copyright (name 0) and the licence (13, 14): the font
is a Modified Version of the base under the OFL, also when exported. `GLASSINE_HANDWRITING_BASE=off`
(tests) or a missing file: no base, and the font is the covered characters alone (`skip
nothing-covered` without any).

## Command line

Part of contract 1, for the settings app and anything else that shows or changes the samples.
They work on the same store under the same lock. Exit status 0, 1 when the store can't be read
or written (a message on stderr), 2 for a usage error.

```
glassine-handwriting samples stats              learning, samples, per client, donation
glassine-handwriting samples list [-c CLIENT]   ID CLIENT TIME SOURCE LANG TEXT per sample
glassine-handwriting samples erase [-c CLIENT]  erase all samples (or one client's) and the adaptations
glassine-handwriting samples delete ID          delete one sample (the adaptations stay)
glassine-handwriting samples export [-c CLIENT] FILE  samples and adaptations into one file
glassine-handwriting samples import FILE        add them on another device; prints the number added
glassine-handwriting learning [on|off]          show or set handwriting.conf's learning
glassine-handwriting adapt [-f] [-r] [--plan] [--progress] [--no-kit] [--measure] [-l LANG] [--min-train N] [--min-held N] [--epochs N] [--rank N] [--lr X]
glassine-handwriting adaptation [show|revert] [-l LANG]
glassine-handwriting kit status|list [-l LANG] | show ID | remove ID | remove --all [-l LANG] | switch [on|off]
glassine-handwriting kit limits [--minutes N] [--mib N] | run [-f] [-r] [--progress] [--max-lines N] [-l LANG] | spot [--set ID] [--limit N] [FILE]
glassine-handwriting charging                   charging or battery
glassine-handwriting letters build [-f] [-r] [--progress] [-c CHAR] | status | show
glassine-handwriting letters mark clear|out|way-out|favourite CHAR ID... | marks | samples CHAR
glassine-handwriting font install [--nib DEG] [--random|--no-random] | auto | status | show | remove | export -n NAME DIR
glassine-handwriting font build [-n NAME] [--style S] [--nib DEG] [--random] FILE | widths [--style S] [--nib DEG]
glassine-handwriting donation start CC0-1.0|CC-BY-4.0 | add SAMPLE | remove SAMPLE | list | samples | earlier [-c CLIENT] | donor [new] | write FILE | erase | prompts [LANG]
glassine-handwriting read [-n N] [-l LANG] FILE   read sample-format lines (testing)
glassine-handwriting bench [-l LANG] FILE         error, time per line, memory
glassine-handwriting calibrate [-l LANG] FILE     fit the temperature of the head in use on held-back samples
glassine-handwriting model [status] [-l LANG]     the installed models and the choice (Installed models)
glassine-handwriting model check [-l LANG] [-k KIND] FILE | install [-l LANG] [-k KIND] FILE
glassine-handwriting model use recognizer|aligner shipped|local | remove recognizer|aligner [-l LANG]
```

`export -c CLIENT` writes only that client's samples and no adaptation. An export holds the
preferences between the samples it holds, as `{"preference": …}` lines (docs/samples.md, the
samples named by their ids); `import` adds those whose two samples are stored once the file is
read. `delete` deletes one
sample by id; it counts as a change for the next adaptation (a running one drops its result), but
the adaptation in use stays.

`calibrate FILE` reads sample-format lines (their `spans` are not used; a line that isn't a
sample, or whose text the model can't write, is skipped) as `read` does, the size as for reading
and no look-alike lean, and fits the temperature of the head in use (the adaptation's when there
is one, else the base model's) on them (Calibration). It prints `temperature T N LOSS_BEFORE
LOSS_AFTER` (samples used, mean CTC loss per character at 1 and at `T`) and `line temperature
HASH T`, the line for a base model's `calibration` file; or `temperature none N` (exit 1).
The samples must be held back from the head's training.

`adapt --plan` runs nothing and prints one line, `plan TRAIN HELD NEW MIN_TRAIN MIN_HELD
charging|battery`: the samples of the language (with its layers, Adaptation) a run would learn from and hold back, those stored
since the last run, the minimums, and the power. `--progress` prints tab-separated lines while it
runs instead of the sentence: `plan TRAIN HELD NEW`, then `epoch K N` per epoch, then one of
`result kept|rejected ERROR_BEFORE ERROR_AFTER TRAIN HELD` (the held-back character error of the
head in use and of the new one, 0 to 1) or `skip REASON` (`learning`, `charging`, `nothing-new`,
`too-few MIN_TRAIN MIN_HELD`, `unplugged`, `erased`).

`stats` prints tab-separated lines `learning on|off`, `samples N`, `client NAME N` per client,
`donation N`. `erase` prints the number erased; every erase (also of nothing) bumps the erase
count, so a running adaptation drops its result. `adaptation show` prints `current` and
`previous`: `none`, or `TIME TRAIN HELD ERROR_BEFORE ERROR_AFTER`; `revert` swaps them. `donation
add` copies one of the person's samples into the donation (once: a sample already in it stays
one); `earlier` lists the person's prompted samples written to a shipped prompt (`prompts.txt` or
`prompts/`, the sample's language or its base) that the donation hasn't got, `ID TIME LANG TEXT`
per sample in the order stored (`-c`: one client's), for the offer to add the samples kept before
donating was on (spec 002 FR-011); `remove` takes one out by id; `write` writes the donation as sample
format v1 lines, each with `licence` and `donor`, times from 0 and no client or time of day, then
a preference record for each preference whose two samples are both in the donation, naming them
by their ids in that file.
`list` prints `licence LICENCE|-`, `samples N` and `donor ID|-`. `samples` prints the id of each sample in the donation, once, in the order added. `donor` prints the donor ID (`-`
before the first donation), `donor new` replaces it with a new one and prints that: later
donations then count as another writer's. `erase` keeps the donor ID.

`letters build` prints `built SAMPLES COVERED` or `skip REASON` (`charging`, `nothing-new`,
`erased`); with `--progress` first `progress DONE TOTAL` lines (samples read of those stored) while
it reads the samples. `letters status` prints `state current|outdated` (outdated: samples,
picks, marks or the way it is built changed since it was made; before the first build, the
empty model, outdated once there is a usable sample), then from the samples as they are now,
model or not: `samples N` (usable), `covered K` (characters with 3 usable samples), one `char C
SAMPLES VERSIONS` per character seen (C escaped like a text field; VERSIONS the versions it has
in the model as built, 0 when none), and `font NAME VERSION PATH` or `font -`; with a font,
`font-letters same|changed`: whether it was made from the letters as the model has them now
(changed after a build or a one-character build since, or a font installed before the styles;
Update makes it again), then `font-nib DEG`, the nib angle it was made with (none for a font from
before the styles).

`letters mark KIND CHAR ID...` sets the samples' mark for that character (`clear` takes it
away; a `favourite` first clears the character's other favourites) and prints `marked`, or
`error no-such-sample` (exit 1) with nothing changed. `letters marks` prints `mark ID CHAR KIND`
per mark of a stored sample. `letters samples CHAR` lists where CHAR is written in the prompted
samples, one `sample ID PLACE STATE VERSION TEXT` per occurrence (PLACE its index in the text;
VERSION the version it is written like as a build would make it now, -1 none; TEXT escaped),
sorted by id and place, STATE one of `usable`, `out` (left out), `way-out` (in a left-out
version), `unread` (the writing wasn't read clearly: no exact strokes per character),
`joined-before` or `joined-after` (a stroke shared with the neighbour), `odd` (too far from its
other versions in size to count).

`font install` (contract 1.9: Autograph, `-n` gone, `export`, `auto` and `show` new) makes Autograph in its three styles from the letter model as it is (the empty
one before the first build) over the base and prints `installed Autograph VERSION PATH` (PATH
the Regular style's file), or `skip nothing-covered` (no base and no covered character); a
nib angle that isn't a whole number from 0 to 90 is a usage error, and so is a name (`-n` is for
`export`). `font auto` is the background's (FR-011; the service runs it at start and every
half hour, at the lowest priority: nice 19 and `SCHED_IDLE`): with no font installed it
installs Autograph at once (FR-009); else, while charging and idle, it builds the letter model
when it changed (as `letters build`) and installs the font again when it isn't made from the
letters and the base as they are now; it prints what `font install` prints, or `skip charging`
or `skip current`. `font export -n NAME DIR` writes the three styles as the installed font is
made (its nib angle and random alternates) under the family name NAME into DIR as
`NAME-Regular.ttf`, `NAME-Calligraphy.ttf` and `NAME-Brush.ttf` (the file names NAME's ASCII
letters and digits), printing `exported STYLE PATH` per style; with a base (contract 1.10) it
also writes the base's licence beside them, `OFL.txt` (the fonts are a Modified Version of the
base under the OFL), copied from the base's directory, and prints `licence PATH` (no fonts
are left when it can't: an error); the installed Autograph stays (FR-012); a name that isn't 1 to 63 bytes of UTF-8 without control characters is a usage error.
`font show` prints the model as Autograph draws it: the letter model as the font has it
(versions left out taken out) with the base's metrics and spacing where it has none of its own,
then one `{"base":C,"variant":{…}}` per character drawn from the base, the variant as a
model's (strokes in the person's metrics, profiles, middle; no ids), for the preview. `font status` prints
`NAME VERSION PATH` or `none`, then for a font `style STYLE PATH` per style it has (Regular,
Calligraphy, Brush; a font from before the styles: Regular alone), `nib DEG` (as `letters
status`) and `random on` for a font with random alternates; `font remove` (testing: Autograph is always installed, and the next `font auto` puts it back) takes out all of its
files; `font build FILE` writes one style (`--style regular|calligraphy|brush`, Regular unless
given; the installed font's nib angle unless `--nib`; random alternates only with `--random`) to
FILE without installing it, and `font widths` prints the width rules' output as JSON lines: first
`{"style":…,"nib":…,"ink_width":…,"nib_min":…,"nib_max":…}`, then per stroke of every version
`{"char":…,"variant":V,"stroke":J,"widths":[…]}`, the width at each of its points (for
Calligraphy from the stroke's direction there; testing, and the samples app's preview checks
against it).

**Export file:** JSON lines. The first `{"format":"glassine-handwriting-export","version":1}`;
then one `{"sample":{…},"client":"…","confirmed":TIME,"source":"…"}` per sample and one
`{"adaptation":{"lang":"en","slot":"current","data":"BASE64"}}` per adaptation file. Import adds
samples not yet there (same id), keeps their client and time, and adds adaptations only where
none exists.

## Base models

One directory per language: `/usr/share/glassine/handwriting/LANG/` (or
`$GLASSINE_HANDWRITING_MODELS/LANG/`, else the setting `models`'s `LANG/`, the person's before the system's) with `recognizer.ghm` (the model), `chars.gclm` (the
character model, optional; Characters) with `chars.json` (its recipe) and `CHARS-LICENSE`,
`calibration` (the base model's temperature, optional; Calibration), `aligner.ghm` (the point aligner, optional; Neatening, Ownership), `README` (the recipe and data sources), `LICENSES` and `prompts.txt` (texts for prompted writing and donation, one per
line), and `prompts/` with the handwriting samples app's prompt sets (`*.txt`, one per line, and
`SOURCES` with their sources and licences), shipped with the app in the built-in directory and read from there when the set in use has none. A directory with only `chars.gclm` (with its `chars.json` and `CHARS-LICENSE`) is a language of the base model in use (Several languages). `recognizer/tools/onnx2ghm.py` converts the trainer's ONNX export (`--kind recognizer`, the
default, or `--kind aligner`, recorded in the file);
`glassine-train release` makes the whole directory as a release tarball
([`models/README.md`](../models/README.md)).

A model under trial is installed beside the default one in a directory of its own (for
example `/usr/share/glassine/handwriting-model-4/LANG/`); the setting `models` switches to it
and back. A system image makes such a set its default with one line, `models = PATH`, in
`/etc/glassine/handwriting.conf`; a person's own setting comes first. An adaptation belongs to one model file (Adaptation), so the adaptations made
while the setting names another set are kept apart, in `adaptation/LANG@NAME/` (`NAME` the
set's directory name); the default set's stay in `adaptation/LANG/`, untouched, and are used
again when the setting goes back. Until the person's samples have trained the other set's
own, it reads without one. An export carries those apart too; an import leaves them out.

The handwriting generator, a sibling model family (`ghg`) with its own engine and `generate` command, is in [`generator.md`](generator.md).

**ghm, version 1** (little-endian). A 64-byte header: `GHWM`, then fifteen 32-bit unsigned
integers: version (1), header bytes (64), features per row `F`, first convolution's channels
`C1`, the other convolutions' channels `C`, strided convolutions `S`, kernel width `K`, LSTM
hidden size `H`, LSTM layers `L`, classes `N`, charset bytes, the training data's end (64-bit,
two words, low first: the confirmation time, seconds since 1970, of the newest person's sample the
model was trained on; 0 when it was trained on none), the kind (contract 1.8: 1 a recognizer, 2 a
point aligner; 0 not recorded) and a zero. A file with the kind 0 (written before it was recorded)
is told by its shape: a recognizer has the space in its charset; an aligner is version 1, one
strided convolution, no space; anything else is of no known kind. An engine from before 1.8 reads
the kind as one of the zeros it ignores, so a file that records it reads there as before. A file
recording another kind than recognizer is not read as a language's `recognizer.ghm`, and only a
file recording an aligner (or one of kind 0 with an aligner's shape) as its `aligner.ghm`. Then the charset
(UTF-8; class `k+1` is its `k`-th character, class 0 the CTC blank), padded with zeros to a
multiple of 4. Then 32-bit floats, each tensor row-major in this order:

| Tensor | Floats | Use |
|---|---|---|
| scale | `F` | each feature is multiplied by it |
| first convolution weights, bias | `C1·F·K` [out][in][tap], `C1` | stride 1, padding `K/2`, then exact GELU |
| per strided convolution: weights, bias | `C·Cin·K` [out][in][tap], `C` (`Cin` = `C1` for the first, else `C`) | stride 2, padding `K/2`, GELU |
| per LSTM layer, forward then backward: input weights, recurrent weights, bias | `4H·I` (`I` = `C`, or `C1` without strided convolutions, then `2H`), `4H·H`, `4H` | gates i, o, f, c (ONNX order); the bias is ONNX's two biases added |
| output weights, bias | `N·2H` [class][input], `N` | then log-softmax |

A file whose size doesn't match the header is refused. The architecture and the features are the
trainer's (`train/`, `features.py`); the recognizer computes the same features to within float
rounding, checked by `make check`. `R` feature rows give `ceil(R / 2^S)` frames; frame `f` is
centred on row `f·2^S`.

**ghm, version 2** (FR-018): the same layout as version 1, `F` = 6, for a model that reads the
ink scaled by a reference height instead of its own (the trainer's `features_ref`): every length
in reference heights, y above the baseline of the guide the ink sits on, and a sixth input, the
ink's size, log(max(height, width / 4) / reference), clipped to ±4, the same in every row. The
reference is the person's small letters in the session's units (Size, below), else 0.2 of the
area's line (or of 1 em), or from a line of writing far smaller than that its own letters (Size,
Reference); the baseline the area's guide line whose line holds the median of the
ink's y, each guide's line running from two thirds of a line above it to a third below, so a
comma or a descender just under its guide stays on it (`BASE`; a stored sample's guides are at
two thirds of each of its area's lines), else, for ink of several glyphs, the median of its y. A lone
character (one glyph: strokes overlapping horizontally within 0.2 reference heights, no wider
than twice its height) with no guide line is read with its ink's bottom as the baseline, as the
models are trained; ink at least 1.5 reference heights high (room for a descender, g p q y j) is
also read with the baseline 0.8 reference heights above its bottom, and the reading whose own
text the model finds likelier is kept (a tie: the bottom). The size weights (Size) are not
told of this baseline: without a guide they know no place against a line, so a lone p and P
differ by size alone. Without any reference the ink's own core height stands in. A version 1 model
reads as before; the recognizer reads both.

**gclm, version 1** (the character model, little-endian), made by the trainer's
`glassine-train charlm` (`train/src/glassine_train/charlm.py`, from the training books' text,
never the test texts). A 48-byte header: `GHCM`, then eleven 32-bit unsigned integers: version
(1), header bytes (48), order `N` (1 to 8: `N − 1` characters of context), symbols `V`,
charset bytes, nodes, edges, successors, smoothing (1, Witten-Bell) and two zeros. Then the
charset (UTF-8, symbol `k` its `k`-th character), padded with zeros to a multiple of 4; then
32-bit arrays: `edge_start[nodes + 1]`, `succ_start[nodes + 1]`, the edges (`symbol << 24 |
node`) and the successors (`symbol << 24 | count`). Each node is a context; node 0 the empty
one. A node's edges lead to the contexts one character older (that character the edge's
symbol), sorted by symbol, to nodes after it; its successors are the characters seen after the
context with their counts, sorted by symbol. P(c | h) = (C(h c) + T(h) · P(c | h′)) / (C(h) +
T(h)) from the longest context in the file down to the empty one, below it 1/V; C(h) is the sum
of h's counts, T(h) the number of its successors, h′ h without its oldest character. Text
before is read as the trainer cleans it (white space a space, curly quotes `'`, dashes `-`); a
character not in the charset ends the context, and as the next character it counts 1/V. A file
whose size doesn't match the header, or whose arrays are out of order, is refused.

**gha, version 1** (an adaptation, little-endian): `GHWA`, version, the base model's hash (64-bit),
rank, dimension, classes, samples learned from, held back (32-bit), error after and before
(float), time (64-bit), the temperature (float, byte 52; 0 in a head made before calibration,
or one outside [0.5, 4]: none), then from byte 56 the head's floats: adapter down weights and
bias, up weights and bias, output weights and bias.

**calibration, version 1** (text): first line `glassine-handwriting-calibration 1`, then
`temperature HASH T` lines: `HASH` the model file's hash (16 hex digits, as `calibrate` prints
it), `T` its temperature. A line for another model file, or a `T` outside [0.5, 4], is not
used; without a line that fits, the base model reads with 1.

## Installed models (contract 1.8, spec 006)

A person can install a model file they obtained elsewhere as a private replacement for a
shipped `recognizer.ghm` or `aligner.ghm`: for example a model trained on handwriting data
whose terms don't allow it to be shipped. The recognizer never downloads one and never passes
one on; it installs only a file the person already has. Obtain such a model, and the data it
was trained on, only from their official source and under their terms.

**Where.** `$XDG_DATA_HOME/glassine/handwriting-models/LANG/recognizer.ghm` and `aligner.ghm`
(or `~/.local/share/glassine/handwriting-models/…`): beside the store, never inside it, so a
sample export, an erase, a donation or a writer's store never touch it. Directories 0700, files
0600 when installed by `model install`; a file placed there by hand counts the same.

**The choice.** The settings `recognizer` and `aligner` (`shipped` or `local`, Settings) choose
per kind, for every language: the installed file where one is usable for the language, the
shipped one (of the directory the setting `models` names, Base models) otherwise. A writer's
store, and the environment `GLASSINE_HANDWRITING_LOCAL=off`, use the shipped files alone. Only
one recognizer per language is loaded, whichever is chosen. Character models, prompts and word
lists stay the shipped ones.

**The checks.** An installed file is used only when it passes them all, checked once per change
of the file (its inode, size and modification time) and again at each change:

| Reason | The file |
|---|---|
| `missing`, `unreadable` | isn't there, or can't be read |
| `too-big` | is larger than 64 MiB (checked before it is read) |
| `not-a-model` | doesn't start with `GHWM` |
| `format-version` | is of a ghm version this engine doesn't read (detail: the version) |
| `features` | has features per row that its version doesn't stand for, or is an aligner of a shape the engine doesn't run |
| `damaged` | doesn't hold exactly what its header says (cut short, a bad charset) |
| `kind` | is of the other kind (detail: its kind) |
| `kind-unknown` | records a kind this engine doesn't know, or records none and its shape doesn't tell |
| `alphabet` | has a control character (detail `U+XXXX`) or a character twice (detail `twice C`) in its charset, or lacks characters of the language's `prompts.txt`, an aligner all but the space (detail: up to 8 of them separated by spaces, the space written `space`, then `+N` for more) |
| `language` | is for a language without a shipped `LANG/prompts.txt` (detail: the language) |
| `not-finite` | holds a number that isn't finite, or gives one on a fixed synthetic line |

**Falling back.** A chosen file that is missing or refused is not used: the shipped file is,
from the next request that needs the model, with no restart and nothing said to any client.
A running recognizer looks at the chosen file at each request and reads it again when it
changed (also a file overwritten in place); a reading is never answered from a model file read
before the change (the engine's last run is keyed by the model's hash). When the file is usable
again it is used again.

**Learning on top.** An adaptation made while the person's recognizer is in use is kept in
`adaptation/LANG@local/`, apart from the shipped model's (Base models); it belongs to that file
by its hash, as every adaptation does.

**Commands.** `model` (or `model status`) prints, tab-separated, for `-l LANG` (default `en`):
`use KIND shipped|local` per kind (the setting), `inuse KIND local|shipped|none` (the file a
request would read now; `none`: no shipped file either), and `local KIND none`, `local KIND
ready BYTES TIME UNTIL` (its size, modification time, and the training data's end it records,
0 none) or `local KIND refused REASON DETAIL` (DETAIL escaped as a text field, `-` none).
`model check FILE` prints `ok KIND` or `refused REASON DETAIL` (exit 1); `-k KIND` asks for that
kind. `model install FILE` checks it, copies it to its place for its kind through a `.tmp` file
and a rename (the original stays), sets the kind's setting to `local` and prints `installed KIND
LANG`, or `refused REASON DETAIL` (exit 1) with nothing changed. `model use KIND shipped|local`
sets the setting; `model remove KIND` sets the kind's setting to `shipped` (for every
language), then deletes the installed file and prints `removed` or `none`. A file placed by hand
afterwards is used only after `model use KIND local`. In a writer's store `model` is `writer-store` (exit 2).

## Environment

| Variable | Meaning |
|---|---|
| `GLASSINE_HANDWRITING_GENERATOR` | the generator package's directory (Generated lines) instead of the user's and the system's |
| `GLASSINE_HANDWRITING_KIT_SLOW` | for tests: milliseconds a kit run waits before each piece |
| `GLASSINE_HANDWRITING_MODELS` | the base models' directory instead of `/usr/share/glassine/handwriting` |
| `GLASSINE_HANDWRITING_SYSTEM_CONF` | for tests: a file instead of `/etc/glassine/handwriting.conf` |
| `GLASSINE_HANDWRITING_BUILTIN` | for tests: a directory instead of the built-in `/usr/share/glassine/handwriting` |
| `XDG_DATA_HOME`, `XDG_CONFIG_HOME` | the store, the writer stores' directory and the settings, as above; never which writer's store |
| `GLASSINE_HANDWRITING_SYSFS` | for tests: a directory laid out like `/sys/class/power_supply` |
| `GLASSINE_HANDWRITING_LOADAVG` | for tests: a file laid out like `/proc/loadavg` |
| `GLASSINE_HANDWRITING_BASE` | Autograph's base font file instead of the one chosen in `/usr/share/glassine/handwriting/autograph/`, or a directory laid out like it; `off` none (The letter model and the font) |
| `GLASSINE_HANDWRITING_DEBUG` | `adapt` prints the loss of each epoch |
| `GLASSINE_HANDWRITING_FIT_OK` | for tests: the prompted check's threshold instead of 0.6 |
| `GLASSINE_HANDWRITING_SIZE` | for tests and measurements: `X,C[,XS,CS]` the person's letters in the session's units instead of the measured ones; `off` no size; `noweigh` or `weigh` (alone or after the letters) the weighing off or on whatever the model (by default a version 1 model is weighed, a version 2 model not) |
| `GLASSINE_HANDWRITING_CALIB` | for measurements: `off` reads with no calibration, a number in [0.5, 4] with that temperature (Calibration) |
| `GLASSINE_HANDWRITING_LOOKALIKE` | for measurements: the share of a look-alike's chance it keeps in a field that leans the other way (Characters, Look-alikes) instead of 0.5; `off` no lean |
| `GLASSINE_HANDWRITING_NEATEN` | for measurements and tests: `base=0`, `slant=0`, `size=0`, `space=0`, `pull=0` leave a correction out, `guard=CHARS` has those characters fail the shape guard once pulled (up to the next comma), `trace=0` leaves out the check of the glyph traced on the ink's points, `set=0` leaves out the words set at Neatest (above Strong each covered letter is pulled further, onto its glyph at 1), `margin=M` sets the shape guard's margin (own versions within M times another character's; 1 by default), `nearest=0` leaves a delayed stroke on the first of equal letters (Ownership, above), `tail=0`, `bar=0` and `frag=0` leave out Neatest's giving back of an exit tail, of a bar written on into a neighbour, and the keeping as written of a letter whose ink is a fragment beside one kept with more pieces than its versions have, by default the set words are on the straight line at the line's x-height and the font's lean, with no version chosen by the ink and the word gaps kept at least as written; `cond=1` sets the same words conditioned on the ink as written (Setting the word, above: each along its own baseline, at its own lean and x-height, the font's advances scaled and moved to where its letters were written, each letter onto its version nearest to its ink, a word not set mapped the same way, no word gap widened); `cond=2` the same as `cond=1` along the line's baseline as written, at the line's lean and x-height for every word (`tools/eval-setting.py` measures them against the other ways; Neatening) |
| `GLASSINE_HANDWRITING_ALIGNER` | for measurements: `off` uses no point aligner (Neatening, Ownership) |
| `GLASSINE_HANDWRITING_GENALIGN` | for measurements and tests of the generator: `arc` or `off` cuts the strokes several characters share of its reference ink by equal arc length instead of by the recognizer's alignment (generator.md, Letter labels) |
| `GLASSINE_HANDWRITING_KIT_SCORECUT` | for tests and measurements: the style-score cut above which a piece of the adaptation kit is not kept (default `HW_GENQ_P99_SCORE`; 0 turns it off) |
| `GLASSINE_HANDWRITING_LOCAL` | for measurements: `off` uses the shipped models whatever the settings `recognizer` and `aligner` say (Installed models) |
| `GLASSINE_HANDWRITING_LETTERS_CONTEXT` | for measurements: `0` leaves out the letter model's context rules (FR-046), made by default: a letter written between the same two neighbours at least 4 times, the same version in three quarters of them, a version the neighbour rules and the cycle don't show there at least a quarter above its share there, and, checked on samples the rule was not made from, picking the version written more often than they do (at most 8 per letter, before its neighbour rules); the font, its preview and Neatest follow them as they follow neighbour rules (The letter model and the font); it is part of the model's inputs, so a model built without them is made again with them |
| `GLASSINE_HANDWRITING_LETTERS_AVG` | for measurements: `mean` builds the letter model's versions point by point without registering the samples first (The letter model and the font); it is part of the model's inputs, so a model built so is made again without it |
| `GLASSINE_HANDWRITING_LETTERS_STATS` | for measurements: a file a letter model build appends one line to per version and joined pair it makes, numbers only (no ink): `variant CP N STROKES ARC REG EFF HM HV AM AV RM RV`, CP the character's code point (0 a joined pair), N the samples written like it, ARC and REG how far they are from it on average (x-heights RMS, by arc length and registered), EFF how many samples it is made of in effect (the weights' squared sum over the sum of their squares), HM and AM those samples' mean height and enclosed area (each stroke closed from its end to its start; with the weights), RM those samples' mean roughness (per stroke, evenly spaced along it, the squared turning at each point less its neighbours' turning, summed: how much it wobbles rather than bends), HV, AV and RV the version's own, averaged and smoothed, before its height is stretched back; `tools/eval-letters.py` sums them up |
| `GLASSINE_HANDWRITING_WORDS` | for tuning: `lm=…,chr=…,margin=…,near=…,beam=…,nbest=…` replace the Words weights |
| `GLASSINE_HANDWRITING_LANGMARGIN` | for tuning and tests: the margin by which another language must beat the one last chosen (Several languages; 1 by default) |
| `GLASSINE_HANDWRITING_CHARS` | for tuning: `weight=…,floor=…,bonus=…,margin=…,beam=…` replace the Characters weights |
