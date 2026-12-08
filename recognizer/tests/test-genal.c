// SPDX-License-Identifier: GPL-2.0-or-later
// Letter labels from the recognizer's alignment (src/hw/genal.c) on made-up ink and random-weight recognizers: where
// they may differ from the equal-arc-length split and what they must keep.
//   tests/test-genal REFS.jsonl REC.ghm REC-WITHOUT-H.ghm   (make check builds it)
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../src/hw/gen_int.h"
#include "../src/hw/genal.h"

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; fprintf(stderr, "FAIL %s:%d: ", __FILE__, __LINE__); \
	fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } } while (0)

static struct hw_sample *load(const char *path, size_t *n)
{
	FILE *f = fopen(path, "re");
	struct hw_sample *s = NULL;
	size_t cap = 0;
	char *line = NULL, err[256];
	size_t lc = 0;
	*n = 0;
	if (!f) { perror(path); exit(2); }
	while (getline(&line, &lc, f) > 0) {
		if (*n == cap) { cap = cap ? cap * 2 : 16; s = realloc(s, cap * sizeof *s); }
		if (hw_sample_parse(line, &s[*n], err, sizeof err)) { fprintf(stderr, "%s\n", err); exit(2); }
		(*n)++;
	}
	free(line);
	fclose(f);
	return s;
}

/* labels of every line's points under the current mode: one array per line (-1 where a line is not used) */
static int **labels(const struct hw_sample *s, size_t n, size_t **np)
{
	int **L = calloc(n, sizeof *L);
	*np = calloc(n, sizeof **np);
	for (size_t i = 0; i < n; i++) {
		struct sline l;
		memset(&l, 0, sizeof l);
		if (hw_gen_sample_points(&s[i], &l) || !l.use) { hw_gen_sline_free(&l); continue; }
		(*np)[i] = l.r.n;
		L[i] = malloc(l.r.n * sizeof **L);
		memcpy(L[i], l.r.lab, l.r.n * sizeof **L);
		hw_gen_sline_free(&l);
	}
	return L;
}

int main(int argc, char **argv)
{
	if (argc < 4) { fprintf(stderr, "usage: test-genal REFS.jsonl REC.ghm REC-WITHOUT-H.ghm\n"); return 2; }
	char err[256];
	size_t n;
	struct hw_sample *s = load(argv[1], &n);
	size_t *na, *nb;
	struct hw_gen_align_count c;

	CHECK(!hw_gen_align_use(NULL, HW_GEN_ALIGN_ARC, err, sizeof err), "%s", err);
	int **arc = labels(s, n, &na);

	/* no recognizer at hand: the labels are the arc-length ones, whatever the mode */
	setenv("GLASSINE_HANDWRITING_MODELS", "/nonexistent", 1);
	setenv("GLASSINE_HANDWRITING_LOCAL", "off", 1);
	CHECK(!hw_gen_align_use(NULL, HW_GEN_ALIGN_LOCAL, err, sizeof err), "%s", err);
	int **none = labels(s, n, &nb);
	hw_gen_align_counts(&c);
	CHECK(c.aligned == 0, "nothing to align with: %ld", c.aligned);
	for (size_t i = 0; i < n; i++) if (arc[i]) CHECK(!memcmp(arc[i], none[i], na[i] * sizeof **arc), "line %zu differs without a recognizer", i);
	CHECK(hw_gen_align_use("/nonexistent.ghm", HW_GEN_ALIGN_LOCAL, err, sizeof err) == -1, "a missing recognizer file is refused");

	/* a recognizer: the shared strokes may be cut elsewhere, in order, every character keeps two points of its own */
	CHECK(!hw_gen_align_use(argv[2], HW_GEN_ALIGN_LOCAL, err, sizeof err), "%s", err);
	int **loc = labels(s, n, &nb);
	hw_gen_align_counts(&c);
	CHECK(c.strokes > 0 && c.aligned > 0, "shared strokes aligned: %ld of %ld", c.aligned, c.strokes);
	long moved = 0, pts = 0;
	for (size_t i = 0; i < n; i++) {
		if (!arc[i]) continue;
		CHECK(na[i] == nb[i], "line %zu: points", i);
		size_t o = 0;
		for (size_t j = 0; j < s[i].nstrokes; j++) {
			/* the characters the stroke is of, in order */
			int own[64], no = 0;
			for (size_t ch = 0; ch < s[i].nspans && no < 64; ch++) {
				if (!s[i].spans[ch] || s[i].text[ch] == ' ') continue;
				for (int *q = s[i].spans[ch]; *q >= 0; q++) if ((size_t)*q == j) own[no++] = (int)ch;
			}
			int prev = -1;
			for (size_t p = 0; p < s[i].strokes[j].n; p++, o++) {
				pts++;
				moved += arc[i][o] != loc[i][o];
				if (no <= 1) { CHECK(arc[i][o] == loc[i][o], "line %zu: a stroke of one character keeps its label", i); continue; }
				int ok = 0, idx = -1;
				for (int k = 0; k < no; k++) if (own[k] == loc[i][o]) { ok = 1; idx = k; }
				CHECK(ok, "line %zu stroke %zu: a label that is not one of its characters", i, j);
				CHECK(idx >= prev, "line %zu stroke %zu: labels go back", i, j);
				prev = idx;
			}
		}
	}
	/* (the labels differ from the arc-length ones somewhere or the random weights agree with it everywhere: both are right; only the invariants matter) */
	(void)moved; (void)pts;

	/* deterministic */
	int **again = labels(s, n, &nb);
	for (size_t i = 0; i < n; i++) if (arc[i]) CHECK(!memcmp(loc[i], again[i], na[i] * sizeof **loc), "line %zu: not deterministic", i);

	/* a recognizer without a character of a shared stroke: that stroke keeps the arc-length cut, the others are aligned */
	CHECK(!hw_gen_align_use(argv[3], HW_GEN_ALIGN_LOCAL, err, sizeof err), "%s", err);
	int **noh = labels(s, n, &nb);
	hw_gen_align_counts(&c);
	CHECK(c.fell_back > 0, "a stroke with an h fell back: %ld", c.fell_back);
	for (size_t i = 0; i < n; i++) {
		if (!arc[i]) continue;
		for (size_t j = 0, o = 0; j < s[i].nstrokes; o += s[i].strokes[j].n, j++) {
			int has_h = 0, shared = 0;
			for (size_t ch = 0; ch < s[i].nspans; ch++) {
				if (!s[i].spans[ch] || s[i].text[ch] == ' ') continue;
				for (int *q = s[i].spans[ch]; *q >= 0; q++) if ((size_t)*q == j) { shared++; has_h |= s[i].text[ch] == 'h'; }
			}
			if (shared > 1 && has_h) CHECK(!memcmp(arc[i] + o, noh[i] + o, s[i].strokes[j].n * sizeof **arc), "line %zu stroke %zu: the arc-length cut stays", i, j);
		}
	}
	hw_gen_align_use(NULL, HW_GEN_ALIGN_ARC, err, sizeof err);
	if (fails) { fprintf(stderr, "%d failures\n", fails); return 1; }
	puts("test-genal: ok");
	return 0;
}
