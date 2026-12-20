// SPDX-License-Identifier: GPL-2.0-or-later
// hw_letters_place (src/hw/letters.c) on made-up ink: a stroke goes to the character whose region it lies in, whatever
// the alignment's cut, and strokes that are right or joined stay.   tests/test-place   (make check builds it)
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../src/hw/letters.h"
#include "../src/hw/sample.h"

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; fprintf(stderr, "FAIL %s:%d: ", __FILE__, __LINE__); \
	fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } } while (0)

/* a stroke along the polyline of (x, y) pairs (y down), 8 points per segment */
static void stroke(struct hw_ink *k, int np, const double *pt)
{
	int n = (np - 1) * 8 + 1;
	memset(k, 0, sizeof *k);
	k->n = k->cap = (size_t)n;
	k->x = calloc((size_t)n, sizeof(double));
	k->y = calloc((size_t)n, sizeof(double));
	for (int i = 0; i < n; i++) {
		int s = i / 8, r = i % 8;
		double f = r / 8.0;
		if (s >= np - 1) { s = np - 2; f = 1; }
		k->x[i] = pt[2 * s] + f * (pt[2 * s + 2] - pt[2 * s]);
		k->y[i] = pt[2 * s + 1] + f * (pt[2 * s + 3] - pt[2 * s + 1]);
	}
}

static int **mkspans(int nc, const int *flat)
{	/* flat: per character its strokes, ended by -1, a character without a list (a space) by -2 */
	int **sp = calloc((size_t)nc + 1, sizeof *sp);
	for (int k = 0; k < nc; k++) {
		int n = 0;
		const int *p = flat;
		while (*p >= 0) { n++; p++; }
		if (*flat == -2) { sp[k] = NULL; flat++; continue; }
		sp[k] = malloc((size_t)(n + 1) * sizeof(int));
		memcpy(sp[k], flat, (size_t)n * sizeof(int));
		sp[k][n] = -1;
		flat += n + 1;
	}
	return sp;
}

static int has(int **sp, int k, int j)
{
	for (int *p = sp[k]; p && *p >= 0; p++) if (*p == j) return 1;
	return 0;
}
static int count(int **sp, int k)
{
	int n = 0;
	for (int *p = sp[k]; p && *p >= 0; p++) n++;
	return n;
}

struct ink { struct hw_ink s[12]; int n; };
static void add(struct ink *I, int np, const double *pt) { stroke(&I->s[I->n++], np, pt); }

/* a "#" written as two stems, then two bars, then a "4" (stem and bar, then the diagonal) */
static void hash_four(struct ink *I, double x0)
{
	add(I, 2, (double[]){ x0 + 8, 10, x0 + 6, 50 });
	add(I, 2, (double[]){ x0 + 24, 10, x0 + 22, 50 });
	add(I, 2, (double[]){ x0, 24, x0 + 30, 22 });
	add(I, 2, (double[]){ x0, 38, x0 + 30, 36 });
	add(I, 3, (double[]){ x0 + 52, 10, x0 + 44, 36, x0 + 66, 36 });
	add(I, 2, (double[]){ x0 + 58, 10, x0 + 58, 50 });
}

int main(void)
{
	const unsigned hf[2] = { '#', '4' };
	/* the cut too early: the "#" has two strokes, the "4" four */
	struct ink I = { .n = 0 };
	hash_four(&I, 0);
	int **sp = mkspans(2, (int[]){ 0, 1, -1, 2, 3, 4, 5, -1 });
	CHECK(hw_letters_place(I.s, 6, 40, hf, 2, sp) == 0, "place");
	CHECK(count(sp, 0) == 4 && has(sp, 0, 2) && has(sp, 0, 3), "# keeps its bars: %d strokes", count(sp, 0));
	CHECK(count(sp, 1) == 2 && has(sp, 1, 4) && has(sp, 1, 5), "4 has its two");
	/* strokes already right stay */
	int **ok = mkspans(2, (int[]){ 0, 1, 2, 3, -1, 4, 5, -1 });
	CHECK(hw_letters_place(I.s, 6, 40, hf, 2, ok) == 0, "place");
	CHECK(count(ok, 0) == 4 && count(ok, 1) == 2, "a right assignment stays");
	/* the cut one stroke early (one bar with the next character) */
	int **one = mkspans(2, (int[]){ 0, 1, 2, -1, 3, 4, 5, -1 });
	hw_letters_place(I.s, 6, 40, hf, 2, one);
	CHECK(count(one, 0) == 4 && has(one, 0, 3), "one bar back");
	/* "a#4": the strokes of the "a" (one) are not touched, and the "#" and "4" are put right */
	struct ink J = { .n = 0 };
	add(&J, 4, (double[]){ 6, 30, 0, 36, 6, 48, 12, 40 });
	{
		struct ink K = { .n = 0 };
		hash_four(&K, 30);
		for (int i = 0; i < 6; i++) J.s[J.n++] = K.s[i];
	}
	const unsigned ahf[3] = { 'a', '#', '4' };
	int **sp3 = mkspans(3, (int[]){ 0, -1, 1, 2, -1, 3, 4, 5, 6, -1 });
	hw_letters_place(J.s, 7, 40, ahf, 3, sp3);
	CHECK(count(sp3, 0) == 1 && has(sp3, 0, 0), "the a stays");
	CHECK(count(sp3, 1) == 4 && count(sp3, 2) == 2, "# 4 strokes, 4 two: %d %d", count(sp3, 1), count(sp3, 2));
	/* a late dot: "in", the dot written last and put with the n by the alignment */
	struct ink D = { .n = 0 };
	add(&D, 2, (double[]){ 10, 24, 10, 50 });
	add(&D, 3, (double[]){ 30, 50, 30, 26, 44, 26 });
	add(&D, 2, (double[]){ 44, 26, 44, 50 });
	add(&D, 2, (double[]){ 10, 10, 11, 12 });
	const unsigned in[2] = { 'i', 'n' };
	int **sd = mkspans(2, (int[]){ 0, -1, 1, 2, 3, -1 });
	hw_letters_place(D.s, 4, 40, in, 2, sd);
	CHECK(has(sd, 0, 3) && !has(sd, 1, 3) && count(sd, 1) == 2, "the dot lies over the i");
	/* joined writing: one stroke across both letters stays shared, and no stroke moves around it */
	struct ink C = { .n = 0 };
	add(&C, 5, (double[]){ 0, 40, 10, 24, 20, 40, 30, 24, 40, 40 });
	add(&C, 2, (double[]){ 2, 22, 2, 24 });
	const unsigned ab[2] = { 'a', 'b' };
	int **sc = mkspans(2, (int[]){ 0, -1, 0, 1, -1 });
	hw_letters_place(C.s, 2, 40, ab, 2, sc);
	CHECK(count(sc, 0) == 1 && count(sc, 1) == 2 && has(sc, 1, 0) && has(sc, 1, 1) && has(sc, 0, 0), "joined stays");
	/* letters written into each other: fewer blobs than characters, nothing moves */
	struct ink W = { .n = 0 };
	add(&W, 2, (double[]){ 0, 10, 20, 50 });
	add(&W, 2, (double[]){ 6, 10, 26, 50 });
	add(&W, 2, (double[]){ 10, 10, 30, 50 });
	int **sw = mkspans(2, (int[]){ 0, -1, 1, 2, -1 });
	hw_letters_place(W.s, 3, 40, ab, 2, sw);
	CHECK(count(sw, 0) == 1 && count(sw, 1) == 2, "merged ink stays");
	/* two words: each is put right on its own */
	struct ink S = { .n = 0 }, T = { .n = 0 };
	hash_four(&S, 0);
	hash_four(&T, 200);
	for (int i = 0; i < 6; i++) S.s[S.n++] = T.s[i];
	const unsigned two[5] = { '#', '4', ' ', '#', '4' };
	int **s2 = mkspans(5, (int[]){ 0, 1, -1, 2, 3, 4, 5, -1, -2, 6, 7, 8, 9, -1, 10, 11, -1 });
	hw_letters_place(S.s, 12, 40, two, 5, s2);
	CHECK(count(s2, 0) == 4 && count(s2, 1) == 2 && count(s2, 3) == 4 && count(s2, 4) == 2 && !s2[2], "two words: %d %d %d %d", count(s2, 0), count(s2, 1), count(s2, 3), count(s2, 4));
	printf(fails ? "FAILED %d\n" : "ok\n", fails);
	return fails != 0;
}
