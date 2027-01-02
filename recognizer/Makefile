# glassine-handwriting: the handwriting recognizer (docs/recognizer.md)
# Build: a C11 compiler, pkg-config, json-c (json-c-dev). make check also needs python3
# and numpy (py3-numpy), and for the font fontTools (py3-fonttools), hb-shape
# (harfbuzz-utils) and fontconfig; it reads the trainer in ../train.
OUT ?= .
CC ?= cc
CFLAGS ?= -O2 -g
PREFIX ?= /usr
# -ffp-contract=fast: fused multiply-add in the engine (-std=c11 would turn it off)
XCFLAGS = -std=c11 -ffp-contract=fast -Wall -Wextra -Wno-unused-parameter -D_GNU_SOURCE $(shell pkg-config --cflags json-c)
LIBS = $(shell pkg-config --libs json-c) -lm -pthread
HW = model gen gen2 genal genread genq gencli genstream kit ctc sample recog store adapt gesture words chars letters spacing ttf base size neaten lookalike lines calib cut aligner setword local strokes ownink match
OBJ = $(OUT)/featurize.o $(HW:%=$(OUT)/%.o)
HDR = $(wildcard src/hw/*.h)
PY ?= python3

all: $(OUT)/glassine-handwriting

# the features must round exactly like features.py: no fused multiply-add there
$(OUT)/featurize.o: src/hw/featurize.c $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -ffp-contract=off -c -o $@ $<

# the quality steps must give the recipe's numbers: no fused multiply-add
$(OUT)/genq.o: src/hw/genq.c $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -ffp-contract=off -c -o $@ $<

# the own-ink writer's loops (the seam, the shapes) are to be vector code; the same text must be the same ink
$(OUT)/ownink.o: src/hw/ownink.c $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -O3 -fno-math-errno -ffp-contract=off -c -o $@ $<

$(OUT)/%.o: src/hw/%.c $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -c -o $@ $<

$(OUT)/glassine-handwriting: src/glassine-handwriting.c $(OBJ) $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -o $@ src/glassine-handwriting.c $(OBJ) $(LIBS)

$(OUT)/test-engine: tests/test-engine.c $(OBJ) $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -o $@ tests/test-engine.c $(OBJ) $(LIBS)

$(OUT)/test-place: tests/test-place.c $(OBJ) $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -o $@ tests/test-place.c $(OBJ) $(LIBS)

$(OUT)/test-genal: tests/test-genal.c $(OBJ) $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -o $@ tests/test-genal.c $(OBJ) $(LIBS)

$(OUT)/test-genq: tests/test-genq.c $(OBJ) $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -o $@ tests/test-genq.c $(OBJ) $(LIBS)

$(OUT)/test-sample: tests/test-sample.c $(OBJ) $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -o $@ tests/test-sample.c $(OBJ) $(LIBS)

$(OUT)/test-gen: tests/test-gen.c $(OBJ) $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -o $@ tests/test-gen.c $(OBJ) $(LIBS)

$(OUT)/test-gen2: tests/test-gen2.c $(OBJ) $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -o $@ tests/test-gen2.c $(OBJ) $(LIBS)

$(OUT)/test-ownink: tests/test-ownink.c $(OBJ) $(HDR)
	$(CC) $(CFLAGS) $(XCFLAGS) -o $@ tests/test-ownink.c $(OBJ) $(LIBS)

# unit tests, the trainer's features and characters as they are now, the contract
check: $(OUT)/test-sample $(OUT)/test-place $(OUT)/test-engine $(OUT)/test-gen $(OUT)/test-gen2 $(OUT)/test-genq $(OUT)/test-genal $(OUT)/test-ownink $(OUT)/glassine-handwriting
	$(OUT)/test-place
	$(OUT)/test-ownink
	$(OUT)/test-engine tests/data
	$(PY) tests/mkgen.py $(OUT)/gen-tiny.ghg --seed 7 --scale 2.0
	$(PY) tests/mkrefs.py $(OUT)/gen-refs.jsonl --lines 4 --seed 2
	$(OUT)/test-sample $(OUT)/gen-refs.jsonl tests/data/ink.jsonl
	$(OUT)/test-gen $(OUT)/gen-tiny.ghg $(OUT)/gen-refs.jsonl tests/data/generator-tiny.json
	$(PY) tests/mkgen2.py $(OUT)/gen2-tiny.ghg --seed 3 --scale 1.0
	$(OUT)/test-gen2 $(OUT)/gen2-tiny.ghg $(OUT)/gen-refs.jsonl tests/data/generator2-tiny.json
	$(PY) tests/mkgq.py $(OUT)/gen-tiny.ghq --chars abcdefghijklmnopqrstuvwxyz
	$(OUT)/test-genq $(OUT)/gen-tiny.ghg $(OUT)/gen-refs.jsonl $(OUT)/gen-tiny.ghq
	$(PY) tests/mkmodel.py $(OUT)/gen-rec.ghm --ref --seed 5 --scale 1.5
	$(PY) tests/mkmodel.py $(OUT)/gen-rec-noh.ghm --ref --seed 6 --scale 1.5 --charset "abcdefgijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789. "
	$(OUT)/test-genal $(OUT)/gen-refs.jsonl $(OUT)/gen-rec.ghm $(OUT)/gen-rec-noh.ghm
	HW_BIN=$(OUT)/glassine-handwriting $(PY) tests/test_generate.py
	HW_BIN=$(OUT)/glassine-handwriting $(PY) tests/test_genq.py
	HW_BIN=$(OUT)/glassine-handwriting $(PY) tests/test_kit.py
	HW_BIN=$(OUT)/glassine-handwriting $(PY) tests/test_ownink.py
	$(PY) tests/test_train_sync.py $(OUT)/test-engine
	HW_BIN=$(OUT)/glassine-handwriting $(PY) tests/test_recognizer.py
	HW_BIN=$(OUT)/glassine-handwriting $(PY) tests/test_letters.py
	HW_BIN=$(OUT)/glassine-handwriting $(PY) tests/test_neaten.py
	HW_BIN=$(OUT)/glassine-handwriting $(PY) tests/test_relay.py
	HW_BIN=$(OUT)/glassine-handwriting $(PY) tests/test_setword.py
	HW_BIN=$(OUT)/glassine-handwriting $(PY) tests/test_check_model.py
	HW_BIN=$(OUT)/glassine-handwriting $(PY) tests/test_local.py

# with a trained model: MODEL_DIR holds en/recognizer.ghm (tools/onnx2ghm.py); check_model.py
# also runs the contract tests with it (test_recognizer.py Contract, the size given to a version 2 model).
# REFERENCE: the reads of the model before conversion (glassine-train refreads; release writes it
# beside the tarball): the converted model must read the fixture ink the same
check-model: $(OUT)/glassine-handwriting
	@test -n "$(MODEL_DIR)" || { echo "make check-model MODEL_DIR=dir [REFERENCE=READS.jsonl] (with en/recognizer.ghm)"; exit 2; }
	HW_BIN=$(OUT)/glassine-handwriting $(PY) tests/check_model.py $(MODEL_DIR) $(if $(REFERENCE),--reference $(REFERENCE))

install: $(OUT)/glassine-handwriting
	install -Dm755 $(OUT)/glassine-handwriting $(DESTDIR)$(PREFIX)/bin/glassine-handwriting

# Autograph's base fonts (docs/recognizer.md, The base font): the centre lines of a school
# print model, made and checked by tools/base-font.py (fontTools, numpy); then installed with
# its licence and a note of where it comes from. The default, base.jsonl: Edu SA Beginner
# (BASE_TTF, its licence BASE_OFL). German's own, de/base.jsonl: Playwrite DE Grund (BASE_DE_TTF,
# BASE_DE_OFL) at the weight BASE_DE_AXES, the characters of tools/base-de.chars.
BASE_DIR = $(PREFIX)/share/glassine/handwriting/autograph
BASE_DE_AXES = wght=320
BASE_README = import json, sys; h = json.loads(open(sys.argv[1]).readline()); print("Autograph draws the characters a person has not written from the centre lines of %s (%s%s, %s; sha256 %s), a Modified Version under the SIL Open Font License 1.1 (OFL.txt). %s" % (h["family"], h["source"], "".join(" %s=%g" % kv for kv in h.get("axes", {}).items()), h["licence"], h["sha256"], h["copyright"]))
$(OUT)/base.jsonl: tools/base-font.py
	@test -n "$(BASE_TTF)" || { echo "make base BASE_TTF=EduSABeginner.ttf"; exit 2; }
	$(PY) tools/base-font.py $(BASE_TTF) $@

$(OUT)/base-de.jsonl: tools/base-font.py tools/base-de.chars
	@test -n "$(BASE_DE_TTF)" || { echo "make base-de BASE_DE_TTF=PlaywriteDEGrund.ttf"; exit 2; }
	$(PY) tools/base-font.py --axes $(BASE_DE_AXES) --chars-file tools/base-de.chars $(BASE_DE_TTF) $@

base: $(OUT)/base.jsonl

base-de: $(OUT)/base-de.jsonl

install-base: $(OUT)/base.jsonl
	@test -n "$(BASE_OFL)" || { echo "make install-base BASE_OFL=OFL.txt"; exit 2; }
	install -Dm644 $(OUT)/base.jsonl $(DESTDIR)$(BASE_DIR)/base.jsonl
	install -Dm644 $(BASE_OFL) $(DESTDIR)$(BASE_DIR)/OFL.txt
	$(PY) -c '$(BASE_README)' $(OUT)/base.jsonl > $(DESTDIR)$(BASE_DIR)/README

install-base-de: $(OUT)/base-de.jsonl
	@test -n "$(BASE_DE_OFL)" || { echo "make install-base-de BASE_DE_OFL=OFL.txt"; exit 2; }
	install -Dm644 $(OUT)/base-de.jsonl $(DESTDIR)$(BASE_DIR)/de/base.jsonl
	install -Dm644 $(BASE_DE_OFL) $(DESTDIR)$(BASE_DIR)/de/OFL.txt
	$(PY) -c '$(BASE_README)' $(OUT)/base-de.jsonl > $(DESTDIR)$(BASE_DIR)/de/README

clean:
	rm -f $(OUT)/glassine-handwriting $(OUT)/test-engine $(OUT)/test-gen $(OUT)/test-gen2 $(OUT)/test-sample $(OUT)/test-ownink $(OUT)/gen-tiny.ghg $(OUT)/gen2-tiny.ghg $(OUT)/gen-refs.jsonl $(OBJ)

.PHONY: all check check-model install base base-de install-base install-base-de clean
