# Sample format, version 1

One format for every handwriting sample: the generator's synthetic lines, samples a person
confirms on the device, samples they donate, and what the trainer reads. A file holds one
sample per line (JSON lines, UTF-8). "Donation" and `donor` are the internal names of what
the person sees as a contribution and their contributor number.

## Fields

| Field | Type | Required | Meaning |
|---|---|---|---|
| `version` | integer | yes | `1` |
| `text` | string | yes | The text the strokes spell, as confirmed |
| `lang` | string | yes | BCP 47 language tag (`en`, `de`) |
| `strokes` | list of strokes | yes | One stroke = the points between pen down and pen up, in writing order |
| `spans` | list of lists | yes | One entry per character of `text` (code points): the indices of the strokes that write it, whenever they were written (a dot made after later letters is its i's); empty for spaces and characters not written |
| `spans_source` | string | yes | `exact` (known at creation: generator, prompted writing) or `inferred` (from an alignment, or none: a prompted sample of a language no model reads is kept with every span empty) |
| `source` | string | yes | `synthetic`, `confirmed` (picked alternative), `corrected` (the person edited the text), `prompted` (written to a shown text) |
| `units` | object | yes | How to read a point; see below |
| `provenance` | object | synthetic only | Fonts used: name, licence, source, upstream commit. Ink of the generator has `generator` (`model`, `draft`, `seed`, `drafts`, `quality`; docs/generator.md) and, in a kit, `kit` (`use` `adaptation`, `base`, `style`, `origin`: the sample ids it was written from). Ink with `generator` is no sample: refused by a confirm, an import, a donation and as a style (spec 007 FR-028, spec 010) |
| `fonts` | list of strings | synthetic only | Font id per character of `text` |
| `licence` | string | donated only | Licence the person chose for the sample (`CC0-1.0` or `CC-BY-4.0`) |
| `donor` | string | donated only | The donor ID: a random UUID, the same in every sample and every donation of one person (until they ask for a new one), so samples can be counted per writer; nothing about the person or the device |
| `written` | string | no | How it was written (spec 003): `careful` (written as nicely as the person can) or `quick` (the quick half of a pair) |
| `pair` | string | no | The link a quick and a careful sample of the same prompt share: 16 hex digits made at random; one whose other sample is gone links nothing |
| `cut_at_joins` | boolean | no | `true`: the strokes were cut where the pen joined one letter to the next (ink written joined, cut at its letters by its source, such as a dataset's labels of each point), so a letter's stroke that ends where the next one's begins is that join, not the letters touching (the letter model counts such letters as written apart, docs/recognizer.md); absent or `false` otherwise |
| `area` | object | no | The writing area it was written in (prompted writing): `box` `[x0, y0, x1, y1]` and `line` (the line spacing), in the units of `x` and `y`; `orientation`, the screen's rotation in degrees (0, 90, 180, 270) |
| `reading` | list | no | What the recognizer read when it was written, before learning from it: candidates best first, each `{"text": …, "score": …}` (`score` the log-probability, ≤ 0 and finite; a candidate the recognizer found impossible is not listed, and one written as `-inf` by an older version is left out when read) |
| `pick` | object | no | A picked candidate (`confirmed`): `rank`, its place among the candidates (1 = first), and `from`, where it came from: `ink` (the ink's best reading), `beam` (another reading of the ink), `chars` (a reading of the search the character model weighed), or `words` or `guided` (origins of earlier versions, a word of a list one edit from a reading and a reading of a search a word list guided: still read, no longer made) |

A point is a list `[x, y, t]` or `[x, y, t, pressure]` or `[x, y, t, pressure, tilt_x,
tilt_y]`. All strokes of one sample use the same length.

- `x`, `y`: position, y pointing down.
- `t`: seconds since the first point of the sample.
- `pressure`: 0 to 1.
- `tilt_x`, `tilt_y`: degrees from the vertical.

`units` says what `x` and `y` are:

- `{"xy": "em"}`: em of the writing; the x-height is 0.45 em (the generator).
- `{"xy": "device", "per_mm": 10.0, "rate": 200}`: the pen's own units, points per
  millimetre, and the pen's report rate in hertz. Raw values are kept; the trainer
  normalises them.

## Rules

- Points are the pen's values as reported: no smoothing, resampling or cleaning. Hover
  positions (the pen above the screen) are not part of a stroke.
- Nothing identifies the writer or the device: no device name, serial, user name, client
  name or wall-clock time in a sample. A donated sample's `donor` is random: it tells one
  writer's samples apart from another's, nothing more. Times start at 0 for each sample.
- On the device, a stored sample also has its client and the time it was confirmed (spec
  001 FR-009). They live beside the sample in the person's data directory, not in it,
  and are dropped on export for donation.
- A reader must reject a `version` it does not know and ignore fields it does not know.

## Preference records

A file of samples (an export, a donation) can also hold preferences (spec 003 FR-003): which of
two samples, or of one character in each, the person found nicer. A preference is a line of its
own, after the samples it names, with no `strokes`; a reader that wants only samples passes over
lines without `strokes`. (An export, docs/recognizer.md, wraps its samples in records of its own;
its preference lines are the same.)

```json
{"preference": {"chosen": "4a7d46113566c847", "other": "a31fcebd612e77a7", "chosen_char": 0, "other_char": 2}}
```

- `chosen`, `other`: the two samples by their ids in this file: the first 16 hex digits of the
  64-bit FNV-1a hash of the sample's line as written in the file (UTF-8, without the newline).
- `chosen_char`, `other_char` (optional, together): the character of each, by its place in the
  sample's `text` (0-based code points); without them the whole samples.
- A preference is in a donation only when both its samples are.

## Example

```json
{"version": 1, "text": "hi", "lang": "en", "source": "synthetic", "spans_source": "exact",
 "units": {"xy": "em"},
 "strokes": [[[0.0, -0.7, 0.0], [0.0, 0.0, 0.12]], [[0.0, -0.3, 0.2], [0.2, 0.0, 0.31]],
             [[0.4, -0.3, 0.4], [0.4, 0.0, 0.47]], [[0.4, -0.5, 0.6], [0.4, -0.48, 0.62]]],
 "spans": [[0, 1], [2, 3]], "fonts": ["kalam", "kalam"],
 "provenance": {"kalam": {"name": "Kalam", "license": "OFL-1.1", "source": "...", "upstream": "...", "commit": "..."}}}
```

## Pair sets, answers and counts (spec 009)

"Which one did you write?" in the samples app shows two inks of one text and asks which is the
person's own. None of what follows is a sample: it is never listed in Samples or Coverage, counted
in a sample count, exported, contributed, or read by the recognizer, the letter model, the style, the
generator or a preference.

**Pair set, format version 1.** A folder, one per set, in `$XDG_DATA_HOME/glassine/handwriting-pairs/`
(`~/.local/share/glassine/handwriting-pairs/`; beside the samples store, never inside it; directories
0700 when the app makes them). The person copies it there; the app never changes it. It holds a file
`set.json` (UTF-8 JSON):

| Field | Meaning |
|---|---|
| `format` | integer, `1`; a larger one is "made for a newer version" and not used |
| `id` | the set's random identifier, 8 to 64 characters of `A-Za-z0-9_.-` |
| `name` | the name the person gave it |
| `made` | when it was made, ISO 8601 (`2026-11-29` or with a time); the newest usable set by this is used |
| `generator` | the generator version (spec 007), a string |
| `pairs` | list of pairs |

A pair: `{"id": "p1", "kind": "char" | "word" | "sentence", "text": "...", "held_back": true,
"own": "a" | "b", "a": {"strokes": [...]}, "b": {"strokes": [...]}}`. `strokes` is a list of strokes, each a
list of points `[x, y, ...]` as in a sample (same coordinate system and unit for both inks; only `x` and
`y` are read, for both alike). `own` says which ink is the person's; `held_back: true` says that ink was
held back from the style (spec 007 FR-009): a set where any pair lacks it is not used.
A set is usable when it is intact, its format is readable, and at least 6 pairs remain after a pair
with an empty or out-of-range ink is skipped and a pair whose two inks are equal is dropped. Sets that
are not usable are listed on the page with the reason.

**Answers** (an additive minor bump of the store: a place of its own beside it,
`$XDG_DATA_HOME/glassine/handwriting-spot/answers.jsonl`, files 0600, directory 0700). JSON lines, each
appended and fsynced when the person taps. An answer: `set`, `pair`, `kind`, `own` (the side, `left` or
`right`, of the person's ink), `choice` (`left`, `right`, `cant`), `day` (`YYYY-MM-DD`). A line
`{"t": "set", "set": ..., "name": ..., "generator": ..., "v": 1}` is written before a set's first answer so
the counts can name a set that was removed. The first answer to a pair counts; later ones are repeats.
Undo removes the last answer of the round; Erase all and "Erase these answers" remove them.

**Counts export, version 1.** `handwriting-spot-counts-N.json` in Documents › Handwriting:
`{"format": "glassine-handwriting-spot-counts", "version": 1, "sets": [{"id", "name", "generator",
"kinds": {"char" | "word" | "sentence": {"shown", "own", "imitation", "cant", "repeats"}}}]}`. Numbers
only: no text, ink, pair identifier or day; a count under 5 is the string `"under 5"`.

## Generated lines page (spec 010)

The page on the Autograph tab (a row beside "Neaten my writing", owner only; a guest's session has none) shows
what `glassine-handwriting kit status`, `kit list` and `charging` say, in the states of the design's boards
(`gen.*`). It keeps nothing of its own: the limits, the switch and the lines are the recognizer's, and a
generated line is never a sample, in Samples, Coverage, an export, a contribution or a count. Every line is
listed with its ink and its text and the label "Generated".

| `kit status` state | Board |
|---|---|
| `ready`, charging | ready (run by hand available) |
| `ready`, not charging (`charging`) | wait |
| `kit status` `running PID` is not 0 (a run of any client, this app's or not; contract 1.20) | run; Stop ends the app's own run, or sends SIGTERM to another client's pid when it is the same user's, else Stop is off |
| `off` | off |
| `waiting` (`samples REAL NEED MORE`) | few |
| `limit-time` / `limit-space` | limit / limit-space |
| `no-generator` | none |
| `done`, `learning-off`, `generator-unusable`, `no-model` | no board: ready with the run unavailable, off, none, none, each with its own sentence |

Counts per language come from the `LANG` column of `kit list`; MiB used is `space` (all kits); "pieces not
kept" is `rejected`. The limits step by 15 minutes (15 to 240) and 50 MiB (50 to 1000). Removing one line
(`kit remove ID`) or all (`kit remove --all`) is asked once.

## My letters' pages (spec 011)

The app's "My letters" asks for every character of an alphabet list, one space each, before anything else. The list is
`samples/prompts/LANG/alphabet.txt` (installed with the prompts): one line per group (small letters, capitals, digits,
punctuation and symbols), at most about 90 characters; with several prompt languages in use the app takes the union
without duplicates, in group order.

- A writing page has up to 12 spaces (3 x 4, turned 4 x 3), each at least 45 x 35 mm on the panel, fewer in a smaller
  window, never smaller ones. Only the pen writes; a stroke belongs to the space most of it lies in.
- A space's ink is divided into up to three versions by the gaps between strokes (2 mm; 5 mm for two-mark characters
  such as the quotes); strokes that overlap or nearly touch stay together. When the division is unclear the space is not
  finished and says why.
- Each version is stored as an ordinary prompted sample of that one character (written `careful`), its points as
  written and never scaled. The area carries the app's ordinary line (the recognizer takes the person's size from it)
  and a box exactly one line high from x 0 whose guide, two thirds of the line from its top, falls on the space's dashed
  baseline; ink may leave the box. A sample with such an area counts as written in a space; other lone samples of a
  character (written elsewhere) count as written and are set side by side on the baseline.
- A space keeps, per stored sample, the strokes exactly as set into it. A version made of exactly those strokes keeps
  the sample (its time, reading, marks and how it was written) and is not stored again; only new or changed versions
  are stored, and a sample that is no longer a version of its own goes after the new ones are kept. Ink written
  while a store runs is stored behind it, also when the page, the app or the session is left; the samples go to the
  writer the page was opened in.
- A character is covered with three samples (the recognizer's minimum for a letter's ways); the alphabet is full when
  every character is (`letters.is_full`).
- Clearing a space and writing it again deletes its old samples only once the new ones are stored; if storing fails the
  old ones stay. A failed lone-character check keeps the sample without asking (spec 003 FR-007).
- Nothing is stored while learning is off; the page says so once.
- A guest gets the same pages on their own store; the owner's letters are never shown to them.

## The person's pen ink (spec 012)

The writing areas draw the strokes they hold in the pen the person chose in Settings > Pen
(`/etc/glassine/eink.conf`, `@pen=...`): `samples/glassine_hwsamples/inkstyle.py` paints with
`glassine_ui.penstyle`, so the finished stroke keeps the look of the panel daemon's preview (a brush's taper,
charcoal's grain, a nib). It is display only: the strokes the page holds, the payload sent to the recognizer and
the samples stored are the same with every choice (`samples/tests/test_inkstyle.py`). Without a choice, or
with a `glassine_ui` that lacks the painter, the page draws a line of one width as before.
