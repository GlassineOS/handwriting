// SPDX-License-Identifier: GPL-2.0-or-later
// The generator's quality steps (src/hw/genq.c) on made-up ink: the x-height rule, the anti-broken
// measures with their thresholds, the pooled statistics file and the person's statistics built from
// samples. The steps as a whole are checked against their Python mirror in tests/test_genq.py.
//   tests/test-genq MODEL.ghg REFS.jsonl STATS.ghq   (make check builds them)
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "../src/hw/genq.h"
#include "../src/hw/sample.h"

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; fprintf(stderr, "FAIL %s:%d: ", __FILE__, __LINE__); \
	fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } } while (0)

/* a closed loop of letters: n points on an ellipse of width w and height h, from the baseline up */
static size_t ellipse(float *x, float *y, int *k, int c, size_t at, size_t n, float w, float h, float x0)
{
	for (size_t i = 0; i < n; i++) {
		double a = 6.283185307179586 * (double)i / (double)(n - 1);
		x[at + i] = x0 + w / 2 + w / 2 * (float)cos(a);
		y[at + i] = h / 2 + h / 2 * (float)sin(a);
		k[at + i] = c;
	}
	return at + n;
}

int main(int argc, char **argv)
{
	if (argc < 4) { fprintf(stderr, "usage: test-genq MODEL.ghg REFS.jsonl STATS.ghq\n"); return 2; }
	char err[256];
	/* the x-height: small letters only, at least two of them with 3 points */
	{
		float x[100], y[100];
		int k[100];
		unsigned char end[100] = { 0 };
		uint32_t cp[3] = { 'o', 'b', 'e' };
		size_t n = ellipse(x, y, k, 0, 0, 20, 0.8f, 1.0f, 0);
		n = ellipse(x, y, k, 1, n, 20, 0.8f, 2.0f, 1.0f);
		n = ellipse(x, y, k, 2, n, 20, 0.8f, 1.0f, 2.0f);
		end[19] = end[39] = end[59] = 1;
		struct hw_genq_ink ink = { n, x, y, end, k, 3, cp };
		double xh = hw_genq_own_xh(&ink);
		CHECK(fabs(xh - 1.0) < 1e-2, "x-height %g", xh);
		struct hw_genq_ink one = { 20, x, y, end, k, 1, cp };
		CHECK(isnan(hw_genq_own_xh(&one)), "one small letter is not enough");
		struct hw_genq_ink asc = { 40, x + 20, y + 20, end + 20, k + 20, 1, cp + 1 };
		int k2[40];
		for (int i = 0; i < 40; i++) k2[i] = 0;
		asc.k = k2;
		CHECK(isnan(hw_genq_own_xh(&asc)), "an ascender is not a small letter");
	}
	/* the anti-broken measures */
	{
		float x[400], y[400];
		int k[400];
		unsigned char end[400] = { 0 };
		uint32_t cp[2] = { 'o', 'o' };
		/* a stroke that goes across itself once: (0,0) (2,2) (2,0) (0,2), one character */
		float px[4] = { 0, 2, 2, 0 }, py[4] = { 0, 2, 0, 2 };
		memcpy(x, px, sizeof px); memcpy(y, py, sizeof py);
		for (int i = 0; i < 4; i++) k[i] = 0;
		end[3] = 1;
		struct hw_genq_ink ink = { 4, x, y, end, k, 1, cp };
		struct hw_genq_geom g;
		hw_genq_geom(&ink, 1.0, NULL, &g);
		CHECK(fabs(g.cross - 1.0) < 1e-9, "one crossing per character: %g", g.cross);
		CHECK(fabs(g.longest - (2 * sqrt(8.0) + 2)) < 1e-4, "longest stroke 2 diagonals + 2: %g", g.longest);
		CHECK(g.hout == 0 && g.nletters == 0, "no reference, no height outlier");
		CHECK(!hw_genq_rejected(&g), "one crossing per character is within the p99");
		/* the same ink as two characters: half a crossing each; as 3 crossings a character: rejected */
		struct hw_genq_ink two = { 4, x, y, end, k, 2, cp };
		hw_genq_geom(&two, 1.0, NULL, &g);
		CHECK(fabs(g.cross - 0.5) < 1e-9, "per character: %g", g.cross);
		/* a scribble: a zigzag of many strokes pieces crossing each other */
		size_t n = 0;
		for (int s = 0; s < 6; s++) {
			x[n] = 0; y[n] = (float)s * 0.3f; k[n] = 0; end[n] = 0; n++;
			x[n] = 3; y[n] = 3 - (float)s * 0.3f; k[n] = 0; end[n] = 1; n++;
		}
		struct hw_genq_ink sc = { n, x, y, end, k, 1, cp };
		hw_genq_geom(&sc, 1.0, NULL, &g);
		CHECK(g.cross > HW_GENQ_P99_CROSS && hw_genq_rejected(&g), "a scribble crosses a lot: %g", g.cross);
		/* the xh scales the measures: the same ink at x-height 10 is 10 times shorter */
		for (int i = 0; i < 4; i++) { x[i] = px[i]; y[i] = py[i]; k[i] = 0; end[i] = i == 3; }
		hw_genq_geom(&ink, 10.0, NULL, &g);
		CHECK(fabs(g.longest - (2 * sqrt(8.0) + 2) / 10) < 1e-5, "longest at xh 10: %g", g.longest);
		/* a very long stroke is rejected */
		for (int i = 0; i < 4; i++) { x[i] = 60.f * (float)i; y[i] = 0; end[i] = i == 3; }
		hw_genq_geom(&ink, 1.0, NULL, &g);
		CHECK(g.longest > HW_GENQ_P99_LONGEST && hw_genq_rejected(&g), "a stroke of %g x-heights", g.longest);
	}
	/* the pooled statistics' file */
	{
		struct hw_genq_pool *p = NULL;
		CHECK(!hw_genq_pool_load(&p, argv[3], err, sizeof err), "%s", err);
		if (p) {
			double c[2], d[2], h;
			hw_genq_pool_letter(p, 'e', c, d, &h);
			CHECK(c[1] > 0 && d[1] > 0, "e has statistics");
			double c2[2], d2[2], h2;
			hw_genq_pool_letter(p, 0x4e2d, c2, d2, &h2);
			CHECK(h2 == 0 && c2[0] != c[0], "a character the pool doesn't know gets the global statistics");
			hw_genq_pool_free(p);
		}
		struct hw_genq_pool *q = NULL;
		CHECK(hw_genq_pool_load(&q, argv[1], err, sizeof err) < 0, "a generator is not a statistics file");
		CHECK(hw_genq_pool_load(&q, "/nonexistent.ghq", err, sizeof err) < 0, "missing file");
	}
	/* the person's statistics from samples: letters, heights, gaps */
	{
		struct hw_genq_pool *p = NULL;
		struct hw_gen *g = NULL;
		CHECK(!hw_genq_pool_load(&p, argv[3], err, sizeof err), "%s", err);
		CHECK(!hw_gen_load(&g, argv[1], err, sizeof err), "%s", err);
		FILE *f = fopen(argv[2], "re");
		struct hw_sample *ss = NULL;
		size_t ns = 0;
		char *line = NULL;
		size_t lc = 0;
		while (f && getline(&line, &lc, f) > 0) {
			ss = realloc(ss, (ns + 1) * sizeof *ss);
			CHECK(!hw_sample_parse(line, &ss[ns], err, sizeof err), "%s", err);
			ns++;
		}
		if (f) fclose(f);
		struct hw_genq_ref *r = NULL;
		if (p && g && ns) {
			CHECK(!hw_genq_ref_build(g, p, ss, ns, &r, err, sizeof err), "%s", err);
			if (r) {
				struct hw_genq_ref_info in;
				hw_genq_ref_info(r, &in);
				CHECK(in.lines == ns && in.letters > 20 && in.kinds > 5 && in.heights > 5, "reference: %zu lines %zu letters %zu kinds %zu heights",
				      in.lines, in.letters, in.kinds, in.heights);
				CHECK(in.gaps >= 1, "word gaps measured: %zu", in.gaps);
				/* a letter written like the person's own scores better than one nobody wrote */
				float x[40], y[40];
				int k[40];
				unsigned char end[40] = { 0 };
				uint32_t cp[1] = { 'o' };
				ellipse(x, y, k, 0, 0, 20, 0.7f, 1.0f, 0);
				end[19] = 1;
				struct hw_genq_ink ok = { 20, x, y, end, k, 1, cp };
				double s1 = hw_genq_score(&ok, 1.0, r, p, NULL);
				ellipse(x, y, k, 0, 0, 20, 0.05f, 4.0f, 0);
				double s2 = hw_genq_score(&ok, 1.0, r, p, NULL);
				CHECK(s2 > s1, "a sliver (%g) scores worse than a loop (%g)", s2, s1);
				/* a letter the person never wrote has no z: score 0 */
				uint32_t cpz[1] = { 'Z' };
				struct hw_genq_ink no = { 20, x, y, end, k, 1, cpz };
				int ns_ = -1;
				double s3 = hw_genq_score(&no, 1.0, r, p, &ns_);
				CHECK(s3 == 0 && ns_ == 0, "an unwritten letter is not scored (%g, %d)", s3, ns_);
				hw_genq_ref_free(r);
			}
		}
		for (size_t i = 0; i < ns; i++) hw_sample_free(&ss[i]);
		free(ss); free(line);
		hw_genq_pool_free(p);
		hw_gen_free(g);
	}
	if (fails) { fprintf(stderr, "%d failed\n", fails); return 1; }
	puts("ok");
	return 0;
}
