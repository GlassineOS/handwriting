# The handwriting generator (specs 007 and 010)

The generator writes a text as pen strokes in a person's hand. It is the inference engine of a
sequence model (an LSTM decoder with a mixture density output, in the manner of Kotani, Tellex
and Tompkin, ECCV 2020; own implementation) and runs inside the recognizer's C engine, in
plain float32, with no dependency beyond libm and pthreads. Training and the model file's
writer are in `train/`; the engine only reads the file. There are two architectures, each its own
file version: architecture 1 (most of this page) and architecture 2, a line decoder with reference
tokens and a letter plan ("Architecture 2", below), which writes raw drafts only.

    glassine-handwriting generate --model DIR|FILE --style REFS.jsonl --text TEXT
        [--drafts N] [--seed S] [--first N] [--threads N] [--lang LANG]
        [--xh EM] [--baseline EM] [--bias B] [--adv P] [--pen P]
        [--stats FILE] [--steady PULL] [--align arc|local] [--recognizer FILE] [--reject-misread [CUT]]
        [--drop-rejected] [--score-cut X] [--raw] [--trace FILE] [--qtrace FILE] [--bench [--reps N]]

By default it writes the piece with the quality steps below: `--drafts` drafts (default 8), one line out.
`--raw` writes the drafts as they come (`N` lines, default 1; the rest of this section), for tests and
for work on the model itself.

`--style` is reference ink: a file of sample lines ([`samples.md`](samples.md)) the person wrote
(`-` reads standard input). Each line needs its text and, for every character, the strokes it
is written with (`spans`). `--model` is a generator file or a directory holding
`generator.ghg`. The output is `N` sample lines (default 1), one per draft, on standard
output: `source` `synthetic`, `spans_source` `exact`, units `em`, the x-height `--xh` em (default: the writer's own, measured on the
reference ink, see Style) and the baseline `--baseline` em down from the top (1.0), points 5 ms apart with 0.11 s between
strokes, a span per code point of the text (a space has none), and
`provenance.generator` = the model's hash, the draft's number and the seed. Exit 0 when at least
one draft came out; 1 when the model or reference ink can't be read, the text has a character
the model can't write (`the generator can't write U+00E9`), a word is too long for a chunk, or no
draft is usable; 2 for a wrong command line; 3 when the piece is not kept (below, "What a piece keeps"): no line, and not a failure.

## Drafts

A draft depends on the model, the style, the text, the seed and its own number only. The
batch it was decoded in and the number of threads (`--threads`, default 1) change nothing,
bit for bit: `--first K --drafts 1` is draft K of a longer run. Another seed gives other drafts;
the drafts of one run differ from each other. Sampling is single pass: each chunk is sampled once.

`--bias`, `--adv` and `--pen` override the model's recipe (sampling bias; thresholds on the
advance and pen-lift probabilities). `--trace FILE` writes the style and, per decoder job, the
characters and the random numbers drawn, so another
implementation can replay a run; `--bench` prints timings instead of drafts (`best_ms` is the
best of `--reps`, default 3).

## What the engine does

**Style.** Reference lines are put in the model's frame as the model's training data was
prepared: the unit is the writer's x-height (the median over the lines of the median height of
their small letters whose strokes are theirs alone), y is up from the line's baseline (the median
bottom of its small letters, `acemnorsuvwxz`), x from the chunk's left edge. Strokes are ordered by
their first character; a stroke shared by several characters is cut among them by the recognizer's alignment
("Letter labels", below), by equal parts of its arc length where that gives nothing; each stroke is resampled
to at most 0.2 x-heights between points. Whole words are grouped into chunks of at most 14
characters and 420 points. Lines without a small letter with ink of its own are not used for the
writer's x-height, lines without small letters at all not at all. A style encoder (a bidirectional LSTM over each segment of at most 1000 points,
standardised) gives a vector per character; their weighted mean is the style vector `w`. A
13-number descriptor of the writer's proportions (lower-case, capital, ascender, digit and
descender heights, letter width, slant, with a presence flag for each) is measured from the same
chunks.

**Text.** The text is split at spaces into chunks of one word each (the model draws the space
between words too narrow and words merge, so the gap is left to the spacing step). A word longer than
10 characters is a chunk of its own, as before; only a word of more than 46 characters less the
primer is refused. Each chunk is written after the primer `so`, which is dropped again. The decoder reads the
current, previous and next character, the style vector and the descriptor, and per step emits
a mixture over the next point (20 mixtures), a pen-lift and an advance probability. The pointer
moves to the next character when the advance probability passes its threshold or after 130
points. Chunks (words) are placed left to right 0.9 x-heights apart (the quality steps then scale and shear each word to one steady hand, 4a below). `hw_gen_draw` returns each draft
with the character every point belongs to.

**Kernels.** The summation order does not depend on the batch size, so up to 16 drafts are decoded
in lockstep (and spread over threads) with the result of decoding each alone. Per-job random numbers
come from the seed, the draft's number and the chunk.

## The model file (ghg, version 1)

Little-endian. A 64-byte header: `GHGN`, then fifteen 32-bit unsigned integers: version (1),
header bytes (64), architecture (1: hard character pointer with an advance flag), `emb`, `wdim`,
`hid`, `ehid`, `nmix`, descriptor size (13), classes `N` (the characters + 2; the characters are classes 2 and up, 0 is
"no character"), charset bytes, `fhid`, decoder layers (2), kind (3: generator; the
recognizer family's `ghm` uses 1 and 2) and the primer's bytes. Then the charset (UTF-8, `N - 2`
distinct characters, no space), the primer (at most 15 bytes, characters of the charset), padding
to 4 bytes, 16 recipe floats (`dscale`, `sig_min`, `sig_max`, `bias`, `adv`, `pen`, `maxpc`,
`ref_chars`, `ref_points`, `gen_chars`, `gap`, `step`, `enc_points`, three reserved) and the
weights as float32 in the order of `tensor_shapes` in `train/src/glassine_train/generator.py`.
The decoder input is `9 + 3 emb + 2 wdim + 13` wide; the LSTM gate order is the file's own
(input, forget, cell, output, biases summed); the style vector's standardisation is folded into a
scale and a shift.

`hw_gen_load` refuses, with the reason: a file that is not a generator, a version or
architecture or kind it doesn't know, dimensions out of range, a charset with a control
character or a character twice, a size that doesn't match the header, and a weight that isn't
finite. `glassine-handwriting model check` refuses a generator file as not a model of the
recognizer family.

## Converting a checkpoint

    glassine-train export-generator --checkpoint FILE --out FILE [--primer so]

reads a training checkpoint (`state`, `cfg`, `chars`) and writes the file. It refuses a
checkpoint that is not exactly this architecture: other variants, layer counts or
descriptor sizes, unknown configuration keys, parameters missing, extra or of another shape,
a character set with duplicates. `glassine_train.generator.model_from_ghg` builds the torch
reference of a file; the C engine is checked against it.

## Tests

`make -C recognizer check` runs `tests/test-genal.c` (the labels from the alignment, with random-weight recognizers: where
they may differ from arc length and what they keep), `tests/test-genq.c` (the quality steps on made-up ink),
`tests/test_genq.py` (every decision against the Python mirror) and `tests/test-gen.c` (file refusals; teacher-forced decoder,
style encoder, free-running decoder with given noise, reference-ink chunks and style, each
against `tests/data/generator-tiny.json`, recorded from the torch reference on a random-weight
model; batch of 5 = 5 alone = 21 drafts; threads; refusals) and `tests/test_generate.py`
(the command line). Both use `tests/mkgen.py` (random-weight model) and `tests/mkrefs.py`
(made-up ink). `tests/gen-gen-fixtures.py` regenerates the fixture in the trainer's environment;
`train/tests/test_generator.py` tests the exporter. No trained generator is part of the
repository or its tests.

## Streaming (`--stream`, `--serve`, `--own`)

The Write page's Generator option shows ink while it is decoded (spec 011 FR-008b). It is the model's own draft, one
draft with the recipe and nothing chosen or corrected afterwards, handed out in pieces instead of at the end:

    glassine-handwriting generate [--model DIR|FILE] (--style REFS.jsonl | --own [--lang LANG] [--ink own|model])
        (--stream --text TEXT | --serve) [--group N] [--threads N] [--seed S] [--xh EM]

`--stream` writes one text and exits; `--serve` keeps the process (model and style worked out once) and reads requests
on standard input, one per line, tab separated: `write ID TEXT` (TEXT with `\\`, `\t`, `\n` escaped) and `cancel`. A new
`write` or a `cancel` stops the one running at once (the decoder checks after each point); an unfinished text is
reported as `stopped` and nothing of it follows. `--own` takes the style from the person's own samples, chosen as the kit
chooses them (`kit.c`, at least 20), and the generator from where the kit looks for it; nothing is written to the store
or to a file. With enough of their samples `--own` writes mostly from their own ink (below). Both imply `--raw` (one draft); `--bench` and `--drafts` are refused (exit 2).

Output is JSON lines on standard output, flushed per line:

    {"t":"ready","model":"HASH","xh":0.40,"gap":0.9,"step_ms":5,"chars":"abc…"}
    {"t":"pts","id":"ID","chunk":0,"x":[…],"y":[…],"end":[0,0,1…],"ch":[…]}
    {"t":"chunk","id":"ID","chunk":0,"chunks":4,"ok":1,"xmin":4.57,"xmax":8.51}
    {"t":"done","id":"ID","points":333,"ms":412.0}        or {"t":"stopped"…} / {"t":"error","id":…,"why":"…"}

`ready` comes once the style is worked out: `xh` is the writer's x-height in em (the unit of the points is the x-height,
as in the model: multiply by `xh` for em), `gap` the space the draft puts between words (x-heights), `step_ms` the time
between points, `chars` the characters the model writes. A `pts` line holds a few points (8) of one chunk (one word):
`x`, `y` as the decoder gives them (x-heights from the chunk's start, y up from the baseline, the primer dropped, exact
`%.9g`), `end` 1 on the last point of a stroke, `ch` the index of the code point of the text the point belongs to. A
`chunk` line says the word is complete: `ok` 0 when it gave nothing usable, else the x range of all its points. A finished
draft places a word at `x - xmin + cursor` and moves the cursor by `xmax - xmin + gap`; a consumer that lays the words
out itself (the app, which wraps them into its lines) places each word by its first point as soon as it starts and
never moves it. Chunks are always handed out in text order. A `pts` line of a chunk never comes before the `chunk` line of the one
before. Errors: `the generator can't write U+XXXX` (the app leaves the character out and asks again), `few-samples`
(`--own` with fewer than 20 usable samples, and no own ink), `style: …` (the reference ink gives no style; before `ready`, id `0`), a
word that does not fit a chunk.

`--group N` (default 8, at most 16) is how many consecutive words are decoded together. A batch decodes each word as it
would alone (bit for bit, as for drafts) and costs little more than one word, because the weights are read once for
all of them; the words of a group after the first are held back until their turn. `--group 1` is word by word,
the slowest. `--threads N` spreads the matrix products of one step over N threads (the output does not depend on it).
Test: `tests/test-gen.c` (the points of the stream are the draft's, bit for bit, for any threads and group; a stop stops
at the batch it was asked in), `tests/test_generate.py` and `tests/test_kit.py` (the command line, `--serve`, `--own`).

### Their own ink (`--own`, `--ink own`)

Text in the person's hand is put together from runs of their own writing where that covers it (spec 007 FR-039;
`ownink.c`). Neighbouring runs overlap by one letter, so every move from a letter to the next is one their hand made;
the model writes only the words this can't. `--ink own` is the default; `--ink model` is the model alone, to compare.

**Samples.** All the person's samples the style may use, not the kit's 40: prompted, spans exact, of the language (and
those of the next paragraph), not held back, none left out with its variant, never generated ink (`hw_kit_own_ink`). From 100 usable ones (a small
letter with strokes of its own, spans per character); with fewer the model writes everything, as above.

**Samples of a language nothing reads** (German without a German model) are stored without letters: no strokes assigned to
any character. The hand is the same, so they are used too, whatever language is asked for: the base model aligns each
with its own text (`hw_match_spans`, `match.c`), late dots and bars go to their letter as when a sample is stored, and a
sample counts from the fit a prompted sample needs (0.6). A text of one character is all that character. A character the
model lacks is matched as the one drawn much like it (ä as a, “ as "). The result is kept in the store's `letters/matched`:
per sample its id, fit and stroke numbers, nothing of the text or the ink; derived, tied to the model's hash, made once
(several samples at a time, `--threads`), and without the samples that are gone from the next start on. Nobody checked
these cuts, so they are held to more: an umlaut without marks above a body, a tall character that isn't tall and a sample
whose x-height is far from the others' are not used. They don't change the size of the text or its word gaps while there
are 100 samples with exact spans. `--lang` with a language nothing reads is the English model's.

**Spans.** A stroke credited to a neighbouring letter is given back and a dot goes to its i, j or umlaut
(`hw_gen_fixed_spans`; the model's style is read with the same repair); an umlaut's marks may be one wide dash. This is done on a copy in memory: a sample's ID
is a hash of its stored line, and no sample is ever written back.

**Bars.** The pen often goes from the bar of a t or f straight into the next letter, and the spans give that stroke to
the next letter alone. A stroke that runs sideways across a crossed letter's stem is its bar: the two letters are then
one piece of writing, never used apart. A bar that is a stroke of its own goes back to its letter. A crossed letter with
no bar found costs extra, as an i without its dot does.

**Book.** Made once per process. Per sample the line written on (a robust straight line through the feet of the small
letters) and the x-height; per letter its box in x-heights and whether it is written in one stroke with the letter
before; the pairs of neighbours; per character the usual size, baseline and stroke count; the middle half of the
person's word gaps. A letter that is unusual for them costs more: an odd size, a missing bar or dot, and a shape closer
to another character's than to their other copies of it (worked out when first needed, then kept).

**A word.** The cheapest chain of runs: a run goes on as the sample does; a new run is joined at a letter both have,
judged by that letter's height, baseline and width, and placed so the two copies' middles meet. A pair they never wrote
side by side is set from a single letter. A word with a character they never wrote, or with more than one such letter
per four letters, is the model's (if the model can't write it either, the latter is still put together). A letter used
once in a text costs 1.5 more, so a word that comes twice is two drawings. The same samples, text and seed give the
same ink. Points are the recorded ones, no more of them than the shape needs and none farther apart than 0.2 x-heights.

**Stream.** The same events, one chunk per word in text order; `cancel` is honoured between words. `ready` comes as
soon as the book is made: `xh` and `gap` are the book's, `chars` are the model's and the person's together. The model's
style is worked out meanwhile on a thread of its own, and a word of the model's waits for it; such words are decoded
one at a time. Without a style, or when the model fails on a word, that chunk has `ok` 0 and the text goes on. An own-ink
word starts at `x` 0 and its points come 8 to a line. A consumer places a word by its first point, which need not be its
leftmost, so the `gap` before an own-ink word allows for that; before a model's word an own-ink word has no `gap`.

The ink is display only, as above (spec 010 FR-010): never a sample, never adaptation material; the kit does not use
this writer. Tests: `tests/test-ownink.c` and `tests/test_ownink.py`.

## Architecture 2: the line decoder with reference tokens and a letter plan (ghg version 2)

A second model architecture, its own file version, run by `recognizer/src/hw/gen2.c`; architecture 1 above is unchanged.
It writes whole lines, raw: one draft, the recipe as it is, nothing rejected, chosen, scaled or corrected afterwards.
The decoder is conditioned on the writer's style as in Kotani, Tellex and Tompkin, "Generating Handwriting via Decoupled
Style Descriptors" (ECCV 2020): per-character style taken from the writer's own reference characters. The rest (the
reference-token attention and the plan) is our own; the implementation is our own. The torch reference of the engine is
`train/src/glassine_train/genline.py`; `recognizer/tools/ckpt2ghg.py` converts a research checkpoint of this
architecture into the file.

**Style.** The reference lines are put in the model's frame as for architecture 1 (x-heights, y up from the baseline,
strokes ordered by their first character, resampled 0.2 x-heights apart; the same code, `hw_gen_row_points`), but each
line stays whole (a row). A row is left out when it has a character the model does not write, a character without
points, or one of more than 80 points. Every character of every row is a reference **token**: a bidirectional GRU over its
points (moves × 5, pen-up, y, x from its first point) gives the mean of its outputs and its two last states, which with
14 measures of the character (width, height, lowest and highest y, points, gap to the one before, place in the word, ...)
go through a two-layer MLP, plus the character's own embedding. The tokens' keys and values for the two reference
attentions are worked out once per style. Also measured on the rows: the writer's mean small-letter height, width and
gap (four inputs of every step), and their **word gap** (median over the rows of the space from a word's last ink to the
next word's first ink, clipped to 0.3–2.5 x-heights; without one the file's 0.8).

**Plan.** Before a line is drawn, a plan is made from the writer's own rows (no training, no other writer's data): per
letter the number of points it gets and whether the pen lifts after it, and where the pen lifts inside it. Lift after
a letter: always before a space and at the end of the line, else the writer's majority after that character inside a word
(at least 2 instances), else their overall rate. Points: the median over their instances of the character with that
lift state, by its place in the word (the first letter of a word from the word-first instances, the others from the
others; at least 2, else any lift state, else the position-free median, else the median of all their letters). Strokes:
their most frequent number of strokes for the character (the smallest on a tie) from the narrowest pool of at least 4
instances (same place in the word and lift state; same place; the character anywhere, at least 1), the points scaled by
the median points of instances with that count over the median of the pool, the inner lifts after the median share of
each stroke (at most 3); a character the writer never wrote has no inner lifts (the research setup can instead take
the usual stroke shares of the training writers; the engine uses no data but the writer's). Medians as numpy's,
rounding half to even.

**Decoder.** Per step: 12 step inputs (the last move, pen, y, x from the letter's first point, points so far in the
letter, word start before and after, last letter) and 12 plan inputs (the letter's points and how many are left, the
lift after it and before it, the next letter's points and lift, how far to the next planned lift); the current,
previous and next character's embeddings; the writer's measures and how many letters and words are left. Layer 1 (an LSTM
of 512) is followed by three attentions with 4 heads: over all the writer's tokens (and a learnt null token), over only
the tokens of the letter being drawn (and its null token), and over the text's own characters within 4 of the pointer
(with a learnt bias per distance). Layer 2 (an LSTM of 512) reads the step's input, layer 1, the attentions; its output
is a mixture of 20 bivariate normals over the next move (bias 0.75 sharpens the weights and narrows the spreads, the log
spreads clamped to [ln 0.02, 4]). The pointer and the pen follow the plan, not a flag of the model: after its planned
points the pointer moves to the next letter and the pen lifts if the plan says so; inside a letter it lifts at the
planned inner lifts; a letter never gets more than 90 points.

**Text.** Words are put into lines of whole words of at most 40 characters (spaces counted; recipe `line_chars`,
`--line-chars N`, `-1` one word a line); a longer word is a line of its own (at most 128 characters). Each line is
drawn as one decoder job; words within a line keep the model's own spacing. A draft places each word by its first point:
the next word of the same line at the model's own distance from the word's right edge, the first word of the next line
at the writer's word gap. `--group N` (default 8, at most 16) lines are decoded in lockstep, each as it would be alone;
per-line random numbers come from the seed, the draft's number and the line.

**Streaming** is the same JSON as above with one field more: a `chunk` (a word) that has a next word in its line carries
`gap`, the model's own space from its `xmax` to the next word's first point; a consumer places the next word there
(`samples/glassine_hwsamples/genink.py` already does: `cursor = x0 + (xmax - first) + gap`, the `ready` gap otherwise),
which is where the draft puts it. `ready.gap` is the writer's word gap. Words of a line come one after the other as the
line is drawn; the lines of a group after the first are held until their turn.

**Kernels.** Per step the gate rows of both LSTMs and the queries are one matrix product each over all lines of the
group, rows split over the threads; the parts of the inputs that are the letter's (embeddings, measures, input bias)
go through the input layer and both LSTMs' input weights once per letter, and the input layer's step and plan columns
are composed into the LSTMs' weights at load (in double); the context attention of the research model only ever sees its
null token, so its output is a constant folded into layer 2's bias. The attention over all tokens is per line and head
(a matrix-vector product over the keys, a softmax in fixed order, one over the values). Every sum has a fixed order
(`genmat.h`), so a line is the same in any group and with any threads. About 5.3 M multiply-adds and 21 MB of weights
read per step and group: decoding one line is bound by memory bandwidth, and further lines of a group cost little.
The tokens are encoded 16 at a time, spread over the threads.

**The file (version 2).** A 64-byte header: `GHGN`, then fifteen 32-bit unsigned integers: version (2), header bytes
(64), architecture (2), `d` (256), `ce` (64), `gh` (128), `h1` (512), `h2` (512), heads (4), mixtures (20), classes `N`
(the characters + 1; class `N - 1` is "no character"), charset bytes, inner lifts per letter (3), kind (3), text window
(4). Then the charset (UTF-8, `N - 1` distinct characters, no space), padding to 4 bytes, 16 recipe floats (`bias`,
`samebias`, `sig_min`, `sig_max`, `cap`, `sc`, `maxch`, `step`, `line_chars`, `minpool`, `gap`, five reserved) and the
weights as float32 in the order of `tensor_shapes` in `genline.py` (torch's own layouts: GRU gates r z n, LSTM gates
i f g o, biases apart). Version 2 must be architecture 2 and architecture 2 version 2; the loader refuses as for version 1,
plus a recipe out of range. `samebias` (default 0, `--samebias S`) adds S to the attention logits of the drawn
letter's own tokens. A file of the research model with the real weights is about 30 MB (7.6 M weights; the training-only
heads are not converted).

**Converting.** `recognizer/tools/ckpt2ghg.py CHECKPOINT OUT.ghg [--bias B] [--samebias S] [--line-chars N] [--gap G]
[--check]` reads the research checkpoint (`torch.load(weights_only=True)`), refuses one that is not exactly this
architecture (configuration keys, charset, parameters missing, extra or of another shape) and writes the file with mode
0600 (`--check`: reads it back and compares every tensor). A trained model is never part of the repository; its weights
stay where it was trained.

**What it is not.** The quality steps (drafts, rejection, best-of, steady hand, dots, spacing) are architecture 1's:
with a file of architecture 2 `generate` always writes raw drafts and refuses their options (exit 2), the kit does
not use it (`kit status` says `generator usable` — the Write page's switch asks that — with `state no-generator`: kit
lines need architecture 1 and its `generator.ghq`), and
`hw_gen_chunks` / `hw_gen_style_chunks` refuse it. It is for the Write page's Generator option (`generate --own
--stream|--serve`): the app only needs the file where the generator is looked for.

**Tests.** `tests/test-gen2.c` against `tests/data/generator2-tiny.json` (recorded from `genline.py` on the random-weight
model of `tests/mkgen2.py` and the made-up ink of `tests/mkrefs.py` by `tests/gen-gen2-fixtures.py`): the rows, the
tokens (|Δ| < 1e-4), the plan (exact), the decoder teacher-forced with and without `samebias` (|Δ| < 1e-4), a draft's
lines with the engine's own noise (pen and letters exact, points |Δ| < 1e-4); file refusals; group, threads and
draft numbers; the stream against the draft as the app lays it out, with a gap for every word but a line's last;
stop; `tests/test_generate.py` and `tests/test_kit.py` the command line and `--own`. With a real model,
`recognizer/tools/compare-gen2.py GENERATOR.ghg REFS.jsonl glassine-handwriting` replays every traced line in torch
(the rows the engine made, the plan worked out again, the noise the engine drew): the plan the same, pen and letters the
same, the mixture outputs within 2e-3 and the points within 2e-3 x-heights.

**Parity with the research model** (local, synthetic reference ink of 24 lines from `tests/mkrefs.py`, 409 tokens):
`genline.py` against the research code it was ported from, same noise: tokens within 1.6e-6, plan identical, every pen
bit and letter index identical, mixture outputs within 4e-4, points within 1.1e-5 x-heights (five texts, 1200 steps).
The engine against `genline.py` (`compare-gen2.py`, seeds 1, 2, 4, 9; 1 to 4 threads; groups 1 and 8; `samebias` 0 and 2;
lines and one word a line): plan identical, pen and letters identical, mixture outputs within 1.8e-3 (outputs up to
about 10 in size), points within 3.5e-5 x-heights. The tolerance is float32 summation order over 1500-wide products,
carried through 700 recurrent steps.

**Speed, host** (AMD Ryzen 9 3900X: 12 cores in four groups of 3, each group with 16 MB L3; other jobs kept it at a
load average of 7–11; every run pinned with `taskset`, best of 3–10 repetitions, the better two of three rounds — the
first round was up to 1.5× slower). Reference ink: 24 synthetic lines, 10 077 points, 409 tokens. Text: three lines
(109 characters, 1 937 points).

| threads (CPUs) | style | `--group 1` | `--group 8` (3 lines in lockstep) |
|---|---|---|---|
| 1 (0) | 170 ms | 690 points/s (1.45 ms a step) | 1 290 points/s |
| 3 (0–2, one L3) | 70–85 ms | 1 460 points/s | 3 130 points/s |
| 4 (0–3, two L3) | 60–70 ms | 4 180 points/s | 6 000 points/s |
| 4 (0, 3, 6, 9: four L3) | 60–70 ms | | 7 100 points/s |

One line alone (36 characters, 644 points): 700 points/s on one thread, 1 650 on three. The plan of a line takes well
under 1 ms. The step out of 4 threads is faster than 4× one thread's because the 21 MB of weights fit in two L3s and not
in one: on the host as on the tablet the decoder is bound by how fast the weights are read, not by arithmetic.
Architecture 1 at its real dimensions (random weights) takes 0.36 ms a step on one thread: architecture 2 costs about
4× per point.

**Speed, tablet (estimate, not measured).** A step reads 21 MB of weights and the tablet has no L3 (1 MB L2 for the four
fast cores), so every step streams them from memory. With 5–7 GB/s for the fast cluster (LPDDR4X, two 16-bit channels
at 1866 MHz, 14.9 GB/s peak) a step takes 3–4 ms on 3 threads: 250–330 points per second for each line, about 200 on
one thread; the 5.3 M multiply-adds of a step take about 0.25 ms on three A73-class cores at 1.8 GHz and are not the
limit. Lines in one group share the weights read, so more lines cost little. The conservative rule used for the
research model (host one-thread time × 7.6 / (cores × 0.6)) gives 1.45 ms × 7.6 / 1.8 ≈ 6 ms a step on 3 threads,
165 points per second for each line. The app shows ink at 200 points per second: on the bandwidth estimate the decoder
keeps ahead; on the conservative rule ink arrives at about 80 % of that pace. The style: about 0.3–0.7 s once per
session. A run on the tablet (`generate --bench --threads 3`) settles it.

## Quality steps (recipe S; spec 010 FR-004 to FR-007, spec 007 FR-036)

What is here is recipe S, the one the owner judged best in a blind test: it covers FR-004's choice
of the most consistent draft, FR-005's broken-ink checks (crossings, long strokes, letter size), FR-006's
dots of i and j and FR-007's word spacing; on top of it FR-004's consistency cut, FR-005's rejection by the
recognizer's reading (optional) and FR-006's marks over umlauts (below). Not yet here: FR-007's real
punctuation, and the counting of pieces that were not kept on a page (the line's caller counts the exit 3).

The default of `generate` follows the recipe the owner judged best in a blind test (recipe S),
step for step. Per chunk (one word; the thresholds below were measured on chunks of up to 10 characters, which one-word chunks are a subset of), with `--drafts` drafts (8; the
original drew 12):

1. **Drafts.** The decoder writes the piece `N` times (draft numbers 0 .. N-1); each chunk of each
   draft depends on the model, style, text, seed, its number and its chunk only. A chunk with fewer than
   2 points is dropped as a runaway.
2. **Anti-broken rejection.** A chunk is rejected above the p99 of real handwriting (BRUSH writers' own
   chunks of at most 10 characters, held-out halves): 2.0 crossings of its strokes with themselves per
   character (strokes resampled 0.2 x-heights apart, segment pairs less than 3 apart in one stroke
   skipped), a longest stroke of 42.64 x-heights, a letter whose height is off the person's by more
   than a factor of e^1.433 (the largest |ln ratio| over the chunk's letters of 3 points or more; the
   person's own median height per character from their samples cut into the same chunks, at least 4
   letters, else the pooled one). The x-height of a chunk is its own (median top of its small letters
   less the median bottom, at least 2 of them), else that of its draft's other chunks, else that of
   the same chunk in the other drafts, else 1.
3. **Style score.** Per kept chunk: the mean Chamfer z of its letters + the mean DTW z + 1.0 times the
   number of outlier letters (z above 2.1186 Chamfer or 2.1126 DTW, the p95 of real letters). A
   letter (24 points along its arc, in x-heights, moved to its box's corner) is compared with the
   person's own letters of the same character (at most 150 kept): z = (distance to the nearest of
   them - mean) / std of the person's leave-one-out distances (the std at least half of the pooled one;
   with fewer than 3 of their letters the pooled mean and std). The lowest score wins, the lowest draft
   number on a tie; a chunk with no scorable letter scores 0.
4. **Fallback.** A chunk every draft of which is rejected keeps them all for step 3 (recipe S; counted:
   `provenance.generator.quality.all_rejected`); with `--drop-rejected` the piece is not kept (below).
4a. **A steady hand** (before the spacing; `--steady PULL`, default 0.75, 0 turns it off). The decoder starts every
   word from a zero state, so the hand drifts from word to word: the same writer's words come out at other sizes
   and slants (on twelve mixed-case lines, three seeds, the x-heights of a line's words spread by 18 % of their mean,
   the worst word 40 % off the median, the slants by 0.10 dx/dy). Each chosen chunk is therefore scaled (x and y alike,
   about the baseline) so that its own x-height (as step 2 measures it; a word without one takes the median scale of
   the others) moves `PULL` of the way, in ln, to the person's lower-case height (`exp(dsc[0])` of the descriptor, the
   unit of the frame, so a writer's own x-height is 1) and sheared (`x += d y` about the baseline) so that its slant
   (`hw_gen_slant`: the median dx/dy of its steep downward steps, as the descriptor measures the writer's; at least 4
   steps, else the median shear of the other words) moves that share of the way to the person's slant (the descriptor's;
   with no slant measured on them, the median over the line's words). Both corrections are clamped (|ln scale| at most
   0.4, |shear| at most 0.35), so 25 % of a word's own variation stays. It comes after the choice (the score of step 3
   does not look at size) and before the spacing, so the word gaps are measured on the corrected words. The raw drafts
   (`--raw`) are not touched. Measured on the same lines: the x-height spread falls to 5.6 %, the worst word to 13 %, the
   slant spread to 0.05; the recognizer's greedy reading of the lines (model 8) is further from the text without it
   (character error 33 % against 23 %: the generator draws larger than the person, the descriptor's target
   brings the lines to their size); the gaps are the drawn ones as before. `qtrace` records the targets and each word's
   scale and shear (`steady`); `tests/steady.py` measures the spread of a run's traces.
5. **Spacing.** The chosen chunks (one per word, so every space of the text) are put side by side, then each chunk after the first is moved so its
   gap to the one before is a word gap drawn from the person's own (left edge of a word's body less right
   edge of the body of the one before, dot strokes left out; the body is the points in the x-height band, y from -0.1 to 1.1
   x-heights above the baseline, so t-bars, tails and ascenders do not count; a word without a body point uses its bounding box; a gap of -1 x-height or less is the next row of a wrapped sample and is not counted; at least 0.2 x-heights). With no gap measured on the
   samples (single-word lines) the generator's own 0.9 join stays.
6. **Dots.** Every i and j without a dot stroke near its body (a small stroke, 0.5 x-heights at most,
   0.05 to 1.5 above the body, within 0.4 of its x range) gets one: three points, the person's median
   gap, offset and size (spread 12 % / 15 %, angle +-0.6 rad), written before the body's first stroke
   or after its last as often as they wrote them.

Random numbers of steps 5 and 6 come from the seed (own generator, written to `--qtrace`).

**The person's numbers.** All of them are measured on the reference samples as they are: the letters and
word gaps on whole lines, in the lines' own x-height; the heights on the chunks of step 2. Where the
person has too few (letters of a kind, 4 heights, 3 dots) the pooled numbers of the
statistics file are used. That file, `generator.ghq` beside the model (or `--stats`), holds aggregates
of many writers' letters, no ink: per character the pooled mean and std of the Chamfer and DTW distances
and the median height, the global ones, and the pooled dot habit; `glassine-train` writes it
(`glassine_train.genstats`; layout in `recognizer/src/hw/genq.h`). A model without it can write drafts
(`--raw`) but not a quality piece.

**Differences from the original (all measured in the work that added this; see the pull request).**
Where the recognizer can't align a shared stroke (no recognizer model at hand, a letter it doesn't know, a
stroke too short) the reference ink is split by arc length; the original had per-point labels. A letter the person never wrote has no score
(the original compared it with pooled letters' shapes, which are ink and can't be shipped). The drafts
are one sampling pass each (the original retried a chunk up to 8 times with other biases and
dropped runaway ones by a ratio of points to the characters' caps; here the decoder's own point limit
ends a chunk). A reference line without a measurable baseline (fewer than 2 small letters) is left out of the reference chunks; the original fell back to the data set's ruled guide line there, which a device does not have. The original drops a piece without 2 small letters measured; here its frame is unit 1,
baseline 0 (`plain_frame`).

## Letter labels from the recognizer (spec 010 FR-004)

The generator's style and the person's letters are cut from reference ink with the character each point
belongs to. Strokes the samples give one character are that character's. A stroke several characters
share (a joined word written in one go) is cut among them: the recognizer reads the whole line once
(`hw_run_at`, the line's x-height and baseline), and the stroke's own frames are aligned (CTC, forced) to the
stroke's characters in order (`hw_ctc_align`). The recognizer's spike for a letter comes about a frame after
the letter's ink starts, so a letter is over `HW_GEN_ALIGN_LEAD` (1) frame before the first frame of the
next one's own, rather than at the middle between the two (`genal.h`; the offset was measured, see the pull
request). A stroke where the recognizer lacks a character, the stroke is too short for its characters (fewer
than two points each), the frames don't fit the characters or the cut gives a character fewer than two points
keeps the equal-arc-length cut. The recognizer is the installed model of the sample's language
(`--recognizer FILE` reads another), or none: then every cut is by arc length. `--align arc` and
`GLASSINE_HANDWRITING_GENALIGN=arc|off` choose the old cut. Reading the lines costs about 9 ms a line once per style
(on a 24-core computer, 40 lines: 0.35 s), the labels are kept for the second pass over the same lines.

## Rejection by reading (FR-005, optional)

`--reject-misread [CUT]` reads each draft's chunk, as it is written, with the recognizer (`--recognizer FILE` or
the installed one) and rejects the draft when its best reading, spaces left out, is further from the chunk's text
than CUT of the text's characters (edit distance; default `HW_GENREAD_CUT` 0.45, the 99th percentile of the
same distance on real chunks of other writers: the person's own ink of that text is read as its text but for that
share). The rejection is one more reason in the step of the anti-broken checks (`rejected`, `rej_read` in the
trace, the line's `quality` counts them). A chunk with a character the recognizer lacks is not read (not
rejected). It is off by default: it costs about 10 ms a draft and changes the choice rarely (see the pull request).

## What a piece keeps (FR-004, FR-005, FR-006)

A piece is not kept (exit 3, no line, the reason on standard error, `{"not_kept": 1, ...}` in the trace) when the
best draft of a chunk is not consistent enough (FR-004: its style score above `HW_GENQ_P99_SCORE`, the 99th
percentile of the same score of real chunks of the person's other lines against their reference lines; `--score-cut X`
changes the cut, 0 turns it off) or when the marks of an umlaut can't be restored (FR-006: the person has no umlauts
and no dots of their own). `--drop-rejected` (FR-005 as the spec words it) also refuses a piece with a chunk every
draft of which is rejected; by default, as in recipe S, such a chunk keeps its drafts for the choice. The default
policy is the same for a caller of the library (`hw_genq_policy_set`). A caller must handle exit 3 (or return 1).

## Umlauts (FR-006)

The generator writes ä ö ü Ä Ö Ü as their base vowel (the model's characters are the same for every index of the
text), the letter is drafted and scored as that vowel, and the marks are put last as the person makes theirs:
measured on the umlauts of their own reference lines (small strokes above the vowel's body, found as the
dots of i and j are), the median gap above the body, the offset, the size (a dot, a dash: its length), the
share written before the body, one mark or two and, for two, their distance as a share of the vowel's width.
With fewer than 3 umlauts of their own the person's i and j dots are used with two marks 0.6 of the vowel's
width apart (0.3 to 0.9 x-heights; `provenance.generator.quality.um_marks` counts them, and the pooled
dot habit is used when they have none of those either). Each mark is three points; the left mark is written first
7 times in 10 (the original's); random numbers (six per umlaut) are the line's, recorded in `--qtrace`.

`--qtrace FILE` writes one JSON object: every draft's chunks, each candidate's x-height, measures,
rejection and score, the choice, the person's statistics, the random numbers and the line. The
trainer's `glassine_train.genqref.check_trace` recomputes all of it from the drafts
(`recognizer/tests/test_genq.py`).

## Kits and the package (spec 010)

The recognizer uses the generator to write lines for adaptation (docs/recognizer.md, "Generated lines"). With generated lines an adaptation trains twice (one head with them, one from the real samples alone) and keeps the first only if it reads the held-back real samples better than the second.
That job builds the style and the person's letters once, then calls the quality steps above once per
piece (recipe S, 8 drafts, `hw_genq_write`), so it needs `generator.ghq` as `generate` does. A piece is
kept only if no chunk had every draft rejected (`quality.all_rejected` is 0); the engine itself still
keeps the best draft of such a chunk, so this is the kit's rule, not a change of the steps.

Install paths (a package of its own, with its non-commercial terms; nothing here ships the weights):

    /usr/share/glassine/handwriting-generator/generator.ghg    the model
    /usr/share/glassine/handwriting-generator/generator.ghq    pooled statistics
    /usr/share/glassine/handwriting-generator/LICENSE, README  the terms and where the data come from

The lookup (`hw_kit_generator_dir`): `$GLASSINE_HANDWRITING_GENERATOR`, else
`$XDG_DATA_HOME/glassine/handwriting-generator` when it holds `generator.ghg` (a person's own copy),
else the system directory. The package installs and removes like any other; the recognizer never
fetches it. Lines made with another model are replaced in the background.
