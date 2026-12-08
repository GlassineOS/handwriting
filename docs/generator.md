# The handwriting generator (specs 007 and 010)

The generator writes a text as pen strokes in a person's hand. It is the inference engine of a
sequence model (an LSTM decoder with a mixture density output, in the manner of Kotani, Tellex
and Tompkin, ECCV 2020; own implementation) and runs inside the recognizer's C engine, in
plain float32, with no dependency beyond libm and pthreads. Training and the model file's
writer are in `train/`; the engine only reads the file.

    glassine-handwriting generate --model DIR|FILE --style REFS.jsonl --text TEXT
        [--drafts N] [--seed S] [--first N] [--threads N] [--lang LANG]
        [--xh EM] [--baseline EM] [--bias B] [--adv P] [--pen P]
        [--trace FILE] [--bench [--reps N]]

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
draft is usable; 2 for a wrong command line.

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
their first character; a stroke shared by several characters is cut into parts of equal arc length
in their order (the preparation's fallback where no aligner is at hand); each stroke is resampled
to at most 0.2 x-heights between points. Whole words are grouped into chunks of at most 14
characters and 420 points. Lines without a small letter with ink of its own are not used for the
writer's x-height, lines without small letters at all not at all. A style encoder (a bidirectional LSTM over each segment of at most 1000 points,
standardised) gives a vector per character; their weighted mean is the style vector `w`. A
13-number descriptor of the writer's proportions (lower-case, capital, ascender, digit and
descender heights, letter width, slant, with a presence flag for each) is measured from the same
chunks.

**Text.** The text is split at spaces into chunks of whole words of at most 10 characters.
Each chunk is written after the primer `so`, which is dropped again. The decoder reads the
current, previous and next character, the style vector and the descriptor, and per step emits
a mixture over the next point (20 mixtures), a pen-lift and an advance probability. The pointer
moves to the next character when the advance probability passes its threshold or after 130
points. Chunks are placed left to right 0.9 x-heights apart. `hw_gen_draw` returns each draft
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

`make -C recognizer check` runs `tests/test-gen.c` (file refusals; teacher-forced decoder,
style encoder, free-running decoder with given noise, reference-ink chunks and style, each
against `tests/data/generator-tiny.json`, recorded from the torch reference on a random-weight
model; batch of 5 = 5 alone = 21 drafts; threads; refusals) and `tests/test_generate.py`
(the command line). Both use `tests/mkgen.py` (random-weight model) and `tests/mkrefs.py`
(made-up ink). `tests/gen-gen-fixtures.py` regenerates the fixture in the trainer's environment;
`train/tests/test_generator.py` tests the exporter. No trained generator is part of the
repository or its tests.
