// SPDX-License-Identifier: GPL-2.0-or-later
// The person's own ink put together (src/hw/ownink.c) on made-up ink: the repair of spans, that every move from a
// letter to the next is one a sample has, the same ink for the same seed, a word twice drawn two ways, the words it
// refuses. The stream and the store are tests/test_ownink.py's.
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../src/hw/gen_int.h"
#include "../src/hw/ownink.h"
#include "../src/hw/sample.h"

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; fprintf(stderr, "FAIL %s:%d: ", __FILE__, __LINE__); \
	fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } } while (0)

/* ---- made-up ink: em units, the x-height 1, the baseline at y = 10 */

static unsigned rs = 12345;
static double uni(double a, double b)
{
	rs = rs * 1103515245u + 12345u;
	return a + (b - a) * ((rs >> 8) & 0xffffff) / 16777216.0;
}

struct ink {
	char text[64], strokes[60000], spans[64][64];
	int nst;
	size_t len;
};

static void stroke(struct ink *k, const double (*p)[2], int n)
{
	k->len += (size_t)sprintf(k->strokes + k->len, "%s[", k->nst ? "," : "");
	for (int i = 0; i < n; i++)
		k->len += (size_t)sprintf(k->strokes + k->len, "%s[%.6f,%.6f,%.3f]", i ? "," : "", p[i][0], p[i][1], 0.01 * i + k->nst);
	k->len += (size_t)sprintf(k->strokes + k->len, "]");
	k->nst++;
}

static void credit(struct ink *k, int c, int st)
{
	char *s = k->spans[c];
	sprintf(s + strlen(s), "%s%d", *s ? "," : "", st);
}

static void parse(struct ink *k, struct hw_sample *s)
{
	char *line = malloc(k->len + 8192), err[128];
	size_t n = (size_t)sprintf(line, "{\"version\":1,\"text\":\"%s\",\"lang\":\"en\",\"source\":\"prompted\",\"spans_source\":\"exact\","
				   "\"units\":{\"xy\":\"em\"},\"strokes\":[%s],\"spans\":[", k->text, k->strokes);
	for (size_t c = 0; c < strlen(k->text); c++) n += (size_t)sprintf(line + n, "%s[%s]", c ? "," : "", k->spans[c]);
	strcpy(line + n, "]}");
	if (hw_sample_parse(line, s, err, sizeof err)) { fprintf(stderr, "parse: %s\n", err); exit(2); }
	free(line);
}

/* a letter's zigzag (its teeth tell the letters apart), 1 high on the baseline; returns its width */
static double letter(struct ink *k, int c, double x)
{
	double w = uni(0.5, 0.8), p[32][2];
	int teeth = k->text[c] - 'a' < 13 ? 2 + (k->text[c] - 'a') % 5 : 7 + (k->text[c] - 'n') % 5;
	for (int i = 0; i <= teeth; i++) {
		p[i][0] = x + w * i / teeth;
		p[i][1] = i % 2 ? 9 : 10;
	}
	credit(k, c, k->nst);
	stroke(k, (const double (*)[2])p, teeth + 1);
	return w;
}

static void word_sample(const char *text, struct hw_sample *s)
{
	static struct ink k;
	memset(&k, 0, sizeof k);
	strcpy(k.text, text);
	double x = 1;
	for (int c = 0; text[c]; c++)
		if (text[c] == ' ') x += uni(1, 2);
		else x += letter(&k, c, x) + uni(0.05, 0.35);
	parse(&k, s);
}

/* ---- the spans */

static int span_is(const int *sp, const char *want)
{
	char got[64] = "";
	for (; *sp >= 0; sp++) sprintf(got + strlen(got), "%d ", *sp);
	return !strcmp(got, want);
}

static void line2(struct ink *k, double x0, double y0, double x1, double y1)
{
	double p[2][2] = { { x0, y0 }, { x1, y1 } };
	stroke(k, (const double (*)[2])p, 2);
}

static void check_fix(const char *text, struct ink *k, const char *a, const char *b, const char *what)
{
	struct hw_sample s;
	strcpy(k->text, text);
	parse(k, &s);
	char *before = hw_sample_format(&s);
	int **f = hw_gen_fixed_spans(&s);
	CHECK(f && span_is(f[0], a) && span_is(f[1], b), "%s: the spans", what);
	char *after = hw_sample_format(&s);
	CHECK(!strcmp(before, after), "%s: the sample was changed", what);
	free(before); free(after); free(f);
	hw_sample_free(&s);
}

static void test_fix(void)
{
	static struct ink k;
	/* "the": the stem, the crossbar credited to the t and the h, the h; an e for the x-height */
	memset(&k, 0, sizeof k);
	line2(&k, 1.2, 8, 1.2, 10);                     /* 0 stem */
	line2(&k, 1.0, 9, 1.5, 9);                      /* 1 bar */
	line2(&k, 1.7, 8, 2.2, 10);                     /* 2 h */
	line2(&k, 2.4, 9, 3.0, 10);                     /* 3 e */
	credit(&k, 0, 0); credit(&k, 0, 1); credit(&k, 1, 1); credit(&k, 1, 2); credit(&k, 2, 3);
	check_fix("the", &k, "0 1 ", "2 ", "a bar");
	/* "an": a stroke of the n credited to the a too */
	memset(&k, 0, sizeof k);
	line2(&k, 1.0, 9, 1.6, 10);                     /* 0 a */
	line2(&k, 2.4, 9, 2.6, 10);                     /* 1 n, its second stroke */
	line2(&k, 1.9, 9, 2.4, 10);                     /* 2 n */
	credit(&k, 0, 0); credit(&k, 0, 1); credit(&k, 1, 1); credit(&k, 1, 2);
	check_fix("an", &k, "0 ", "1 2 ", "the next letter's stroke");
	/* "ni": the dot credited to the n */
	memset(&k, 0, sizeof k);
	line2(&k, 1.0, 9, 1.7, 10);                     /* 0 n */
	line2(&k, 2.0, 9, 2.1, 10);                     /* 1 i */
	line2(&k, 1.9, 8.4, 1.95, 8.45);                /* 2 dot */
	credit(&k, 0, 0); credit(&k, 0, 2); credit(&k, 1, 1);
	check_fix("ni", &k, "0 ", "1 2 ", "a dot");
}

/* ---- the writer */

static const char *const VOCAB[] = { "mama", "nose", "rose", "mean", "some", "moan", "near", "sane", "omen", "arms", "ears", "noses", "a" };
#define NV (sizeof VOCAB / sizeof *VOCAB)
#define NS 150

static struct hw_sample smp[NS];

static struct hw_ownink *book(size_t n)
{
	struct hw_ownink *b = hw_ownink_new();
	for (size_t i = 0; i < n; i++) CHECK(hw_ownink_add(b, &smp[i]) == 1, "sample %zu not taken", i);
	CHECK(!hw_ownink_finish(b), "finish");
	return b;
}

static int write_word(struct hw_ownink *b, const char *s, struct hw_ownink_word *w)
{
	uint32_t cp[80];
	size_t n = strlen(s);
	for (size_t i = 0; i < n; i++) cp[i] = (unsigned char)s[i];
	return hw_ownink_word(b, cp, n, w);
}

/* the middle of character c of a sample: of its one stroke */
static double middle(const struct hw_sample *s, int c)
{
	const struct hw_ink *k = &s->strokes[s->spans[c][0]];
	double a = k->x[0], z = k->x[0];
	for (size_t p = 1; p < k->n; p++) { a = fmin(a, k->x[p]); z = fmax(z, k->x[p]); }
	return (a + z) / 2;
}

/* is there a sample where `b` follows `a` with their middles d apart */
static int real_move(char a, char b, double d)
{
	for (size_t i = 0; i < NS; i++)
		for (int c = 0; smp[i].text[c] && smp[i].text[c + 1]; c++)
			if (smp[i].text[c] == a && smp[i].text[c + 1] == b && fabs(middle(&smp[i], c + 1) - middle(&smp[i], c) - d) < 2e-4)
				return 1;
	return 0;
}

static int same_ink(const struct hw_ownink_word *a, const struct hw_ownink_word *b)
{
	return a->n == b->n && !memcmp(a->x, b->x, a->n * 4) && !memcmp(a->y, b->y, a->n * 4) && !memcmp(a->end, b->end, a->n);
}

/* ---- the bar of a t, written on into the next letter or credited to it */

enum { BAR_ON, BAR_LENT };

/* "te na": a stem, then (BAR_ON) the bar and the e in one stroke, or (BAR_LENT) the bar and the e, both the e's */
static void bar_sample(int how, struct hw_sample *s)
{
	static struct ink k;
	memset(&k, 0, sizeof k);
	strcpy(k.text, "te na");
	double x = 1 + uni(0, 0.2), w = uni(0.5, 0.8);
	line2(&k, x, 8, x, 10);
	credit(&k, 0, 0);
	double p[6][2] = { { x - 0.3, 9 }, { x + 0.4, 9 }, { x + 0.5, 10 }, { x + 0.5 + w / 2, 9 }, { x + 0.5 + w, 10 } };
	if (how == BAR_ON) stroke(&k, (const double (*)[2])p, 5);
	else {
		stroke(&k, (const double (*)[2])p, 2);
		stroke(&k, (const double (*)[2])(p + 2), 3);
		credit(&k, 1, 2);
	}
	credit(&k, 1, 1);
	x += 2.5;
	x += letter(&k, 3, x) + 0.2;
	letter(&k, 4, x);
	parse(&k, s);
}

static void test_bars(void)
{
	for (int how = BAR_ON; how <= BAR_LENT; how++) {
		struct hw_ownink *b = hw_ownink_new();
		for (int i = 0; i < 20; i++) {
			struct hw_sample s;
			bar_sample(how, &s);
			CHECK(hw_ownink_add(b, &s) == 1, "a t's sample not taken");
			hw_sample_free(&s);
		}
		CHECK(!hw_ownink_finish(b), "finish");
		struct hw_ownink_word w = { 0 };
		for (int seed = 0; seed < 8; seed++) {
			hw_ownink_start(b, (uint64_t)seed);
			int r = write_word(b, "te", &w);
			CHECK(r == HW_OWNINK_OK, "te: %d", r);
			if (r != HW_OWNINK_OK) continue;
			/* level, as high as the bar: how wide, in points of the t */
			float lo = INFINITY, hi = -INFINITY;
			for (size_t p = 0; p < w.n; p++)
				if (w.ch[p] == 0 && fabsf(w.y[p] - 1) < 1e-3f) { lo = fminf(lo, w.x[p]); hi = fmaxf(hi, w.x[p]); }
			CHECK(hi - lo > 0.6f, "the t has no bar (%d, seed %d)", how, seed);
			if (how == BAR_ON) CHECK(w.let[1] == w.let[0] + 1, "a t and the letter it is written on into came apart");
		}
		/* an e with a t's bar in it goes with nothing else */
		if (how == BAR_ON) CHECK(write_word(b, "ena", &w) == HW_OWNINK_CANT, "a letter that carries a t's bar was used without the t");
		hw_ownink_word_free(&w);
		hw_ownink_free(b);
	}
}

/* ---- samples without exact spans: umlauts, a tall sign by itself, the size */

/* "än na" (xh 1), not exact; mark: 0 none, 1 one dash wider than a dot credited to the n, 2 two dots, 3 dots and no a */
static void umlaut_sample(int mark, struct hw_sample *s)
{
	static struct ink k;
	memset(&k, 0, sizeof k);
	strcpy(k.text, "an na");
	double x = 1;
	if (mark == 3) x += 0.7;
	else x += letter(&k, 0, x);
	x += 0.2;
	x += letter(&k, 1, x) + 1.5;
	if (mark == 1) { credit(&k, 1, k.nst); line2(&k, 0.9, 8.5, 1.7, 8.45); }
	if (mark >= 2) for (int i = 0; i < 2; i++) { credit(&k, 0, k.nst); line2(&k, 1.1 + 0.3 * i, 8.5, 1.13 + 0.3 * i, 8.45); }
	x += letter(&k, 3, x) + 0.2;
	letter(&k, 4, x);
	parse(&k, s);
	free(s->text);
	s->text = strdup("\xc3\xa4n na");
	strcpy(s->spans_source, "inferred");
}

static void test_unchecked(void)
{
	static const uint32_t an[] = { 0xe4, 'n' }, euro[] = { 0x20ac };
	struct hw_ownink_word w = { 0 };
	for (int mark = 0; mark < 4; mark++) {
		struct hw_ownink *b = hw_ownink_new();
		for (int i = 0; i < 12; i++) {
			struct hw_sample s;
			umlaut_sample(mark, &s);
			CHECK(hw_ownink_add(b, &s) == 1, "an umlaut's sample not taken");
			hw_sample_free(&s);
		}
		CHECK(!hw_ownink_finish(b), "finish");
		hw_ownink_start(b, 1);
		int r = hw_ownink_word(b, an, 2, &w), good = mark == 1 || mark == 2;
		CHECK((r == HW_OWNINK_OK) == good && hw_ownink_has(b, 0xe4) == good, "an umlaut with marks %d: %d", mark, r);
		float top = 0;
		for (size_t p = 0; good && p < w.n; p++) if (w.ch[p] == 0) top = fmaxf(top, w.y[p]);
		CHECK(!good || top > 1.4f, "the umlaut lost its marks (%d): %g", mark, top);
		hw_ownink_free(b);
	}
	/* a sign by itself, and smaller writing that must not change the size of the text */
	struct hw_ownink *b = hw_ownink_new();
	for (size_t i = 0; i < NS; i++) hw_ownink_add(b, &smp[i]);
	for (int i = 0; i < 300; i++) {
		struct hw_sample s;
		if (i) umlaut_sample(2, &s);
		else {
			static struct ink k;
			memset(&k, 0, sizeof k);
			strcpy(k.text, "E");
			line2(&k, 1, 8, 2, 10);
			credit(&k, 0, 0);
			parse(&k, &s);
			free(s.text);
			s.text = strdup("\xe2\x82\xac");
			strcpy(s.spans_source, "inferred");
		}
		for (size_t q = 0; q < s.nstrokes; q++)
			for (size_t p = 0; p < s.strokes[q].n; p++) { s.strokes[q].x[p] *= 0.7; s.strokes[q].y[p] *= 0.7; }
		CHECK(hw_ownink_add(b, &s) == 1, "sample %d not taken", i);
		hw_sample_free(&s);
	}
	CHECK(!hw_ownink_finish(b), "finish");
	CHECK(fabs(hw_ownink_xh(b) - 1) < 1e-6, "other samples changed the size: %g", hw_ownink_xh(b));
	hw_ownink_start(b, 1);
	CHECK(hw_ownink_word(b, euro, 1, &w) != HW_OWNINK_CANT, "a sign written by itself");
	float top = 0;
	for (size_t p = 0; p < w.n; p++) top = fmaxf(top, w.y[p]);
	CHECK(top > 1.8f && top < 2, "its height: %g", top);
	hw_ownink_word_free(&w);
	hw_ownink_free(b);
}

int main(void)
{
	test_fix();
	test_bars();
	for (size_t i = 0; i < NS - 1; i++) {
		char text[64];
		snprintf(text, sizeof text, "%s %s %s", VOCAB[i % NV], VOCAB[(i * 5 + 1) % NV], VOCAB[(i * 7 + 3) % NV]);
		word_sample(text, &smp[i]);
	}
	word_sample("z", &smp[NS - 1]);         /* a letter never written beside another */

	struct hw_ownink *b = book(NS), *b2 = book(NS);
	CHECK(hw_ownink_samples(b) == NS && NS >= HW_OWNINK_MIN, "%zu samples", hw_ownink_samples(b));
	CHECK(fabs(hw_ownink_xh(b) - 1) < 1e-6, "x-height %g", hw_ownink_xh(b));
	CHECK(hw_ownink_has(b, 'm') && hw_ownink_has(b, 'z') && !hw_ownink_has(b, 'q'), "characters");
	CHECK(hw_ownink_space(b) >= 0.9f && hw_ownink_space(b) <= 2.2f, "space %g", hw_ownink_space(b));

	struct hw_ownink_word w = { 0 }, w2 = { 0 };
	static const char *const words[] = { "mama", "name", "roses", "ensnare", "a", "moon", "sooner" };
	for (size_t i = 0; i < sizeof words / sizeof *words; i++) {
		hw_ownink_start(b, 7);
		int r = write_word(b, words[i], &w);
		CHECK(r == HW_OWNINK_OK || r == HW_OWNINK_LONE, "%s: %d", words[i], r);
		if (r != HW_OWNINK_OK && r != HW_OWNINK_LONE) continue;
		CHECK(w.n && w.nlet == (int)strlen(words[i]), "%s: %zu points, %d letters", words[i], w.n, w.nlet);
		for (int c = 0; !w.lone && c + 1 < w.nlet; c++)
			CHECK(real_move(words[i][c], words[i][c + 1], w.cx[c + 1] - w.cx[c]), "%s: %c to %c is no move of theirs, %g", words[i],
			      words[i][c], words[i][c + 1], w.cx[c + 1] - w.cx[c]);
		/* upright, from the left edge, points no farther apart than the model's */
		float lo = INFINITY, top = 0, bot = 0;
		int far = 0;
		for (size_t p = 0; p < w.n; p++) {
			lo = fminf(lo, w.x[p]); top = fmaxf(top, w.y[p]); bot = fminf(bot, w.y[p]);
			if (p && !w.end[p - 1]) far += hypotf(w.x[p] - w.x[p - 1], w.y[p] - w.y[p - 1]) > 0.2001f;
		}
		CHECK(lo == 0 && fabsf(top - 1) < 1e-4f && fabsf(bot) < 1e-4f && !far && w.end[w.n - 1], "%s: lo %g top %g bottom %g far %d",
		      words[i], lo, top, bot, far);
		hw_ownink_start(b2, 7);
		CHECK(write_word(b2, words[i], &w2) == r && same_ink(&w, &w2), "%s: the same seed, other ink", words[i]);
	}

	test_unchecked();

	/* a word twice */
	hw_ownink_start(b, 3);
	CHECK(write_word(b, "mean", &w) == HW_OWNINK_OK, "mean");
	hw_ownink_use(b, &w);
	CHECK(write_word(b, "mean", &w2) == HW_OWNINK_OK && !same_ink(&w, &w2), "a repeated word is the same drawing");
	int shared = 0;
	for (int i = 0; i < w.nlet; i++) for (int k = 0; k < w2.nlet; k++) shared += w.let[i] == w2.let[k];
	CHECK(!shared, "%d letters used again", shared);

	/* refusals */
	hw_ownink_start(b, 1);
	CHECK(write_word(b, "mqma", &w) == HW_OWNINK_CANT, "a character never written");
	int r = write_word(b, "maz", &w);
	CHECK(r == HW_OWNINK_LONE && w.lone == 1, "one lone letter in three: %d, %d", r, w.lone);
	r = write_word(b, "mamamaz", &w);
	CHECK(r == HW_OWNINK_OK && w.lone == 1 && w.runs > 1, "one lone letter in seven: %d, %d", r, w.lone);
	r = write_word(b, "zazaza", &w);
	CHECK(r == HW_OWNINK_LONE && w.lone > 1, "many lone letters: %d, %d", r, w.lone);

	hw_ownink_word_free(&w); hw_ownink_word_free(&w2);
	hw_ownink_free(b); hw_ownink_free(b2);
	for (size_t i = 0; i < NS; i++) hw_sample_free(&smp[i]);
	if (fails) { fprintf(stderr, "%d failures\n", fails); return 1; }
	puts("test-ownink: ok");
	return 0;
}
