// SPDX-License-Identifier: GPL-2.0-or-later
// Letter labels of the generator's reference ink from the recognizer's alignment (genal.h).
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "ctc.h"
#include "genal.h"
#include "model.h"
#include "recog.h"

static struct {
	int set, mode;
	int have;                       /* an explicit file's model is loaded in ex */
	struct hw_lang ex;
	struct hw_gen_align_count n;
} A;

void hw_gen_align_counts(struct hw_gen_align_count *c) { *c = A.n; }

/* A line's labels are asked for twice (the style's chunks, the person's statistics): the last few are kept, by the
 * recognizer, the ink and the frame it is read at */
#define CACHE_N 128
static struct { uint64_t key; size_t ns; int **lab; size_t *np; } cache[CACHE_N];
static size_t cache_at;

static void cache_drop(size_t i)
{
	if (cache[i].lab) for (size_t j = 0; j < cache[i].ns; j++) free(cache[i].lab[j]);
	free(cache[i].lab); free(cache[i].np);
	memset(&cache[i], 0, sizeof cache[i]);
}

static uint64_t key_of(const struct hw_sample *s, const struct hw_lang *l, int mode, const unsigned *cps, size_t nc, const int *own, const size_t *off,
		       double xh, double base)
{
	uint64_t h = hw_hash(&l->model.hash, sizeof l->model.hash, 0x67656e616c);
	h = hw_hash(&mode, sizeof mode, h);
	double fb[2] = { xh, base };
	h = hw_hash(fb, sizeof fb, h);
	h = hw_hash(&s->nstrokes, sizeof s->nstrokes, h);
	for (size_t i = 0; i < s->nstrokes; i++) {
		h = hw_hash(&s->strokes[i].n, sizeof s->strokes[i].n, h);
		h = hw_hash(s->strokes[i].x, s->strokes[i].n * sizeof *s->strokes[i].x, h);
		h = hw_hash(s->strokes[i].y, s->strokes[i].n * sizeof *s->strokes[i].y, h);
	}
	h = hw_hash(off, (s->nstrokes + 1) * sizeof *off, h);
	h = hw_hash(own, off[s->nstrokes] * sizeof *own, h);
	h = hw_hash(cps, nc * sizeof *cps, h);
	return h ? h : 1;
}

int hw_gen_align_use(const char *file, int mode, char *err, size_t errlen)
{
	for (size_t i = 0; i < CACHE_N; i++) cache_drop(i);
	if (A.have) { hw_model_free(&A.ex.model); A.have = 0; }
	memset(&A.ex, 0, sizeof A.ex);
	A.set = 1;
	A.mode = mode;
	if (!file) return 0;
	if (hw_model_load(&A.ex.model, file, err, errlen)) return -1;
	if (A.ex.model.kind > HW_GHM_KIND_RECOGNIZER) {
		snprintf(err, errlen, "not a recognizer");
		hw_model_free(&A.ex.model);
		return -1;
	}
	A.ex.loaded = 1;
	snprintf(A.ex.lang, sizeof A.ex.lang, "gen-align");
	A.have = 1;
	return 0;
}

static int mode_of(void)
{
	if (A.set) return A.mode;
	const char *e = getenv("GLASSINE_HANDWRITING_GENALIGN");
	if (e && !strcmp(e, "off")) return HW_GEN_ALIGN_ARC;
	if (e && !strcmp(e, "arc")) return HW_GEN_ALIGN_ARC;
	return HW_GEN_ALIGN_LOCAL;
}

/* the point's row: the last row of its stroke whose origin is at or before it (rows a..b), as a
 * fraction along to the next row */
static double point_row(const struct hw_run *r, long a, long b, size_t p)
{
	long lo = a, hi = b;           /* the last row in [a, b] with org.point <= p */
	if (r->org[a].point > (int)p) return (double)a;
	while (lo < hi) {
		long mid = (lo + hi + 1) / 2;
		if (r->org[mid].point <= (int)p) lo = mid; else hi = mid - 1;
	}
	if (lo < b && r->org[lo + 1].point > r->org[lo].point) {
		double f = (double)((int)p - r->org[lo].point) / (double)(r->org[lo + 1].point - r->org[lo].point);
		return (double)lo + f;
	}
	return (double)lo;
}

int hw_gen_align_labels(const struct hw_sample *s, const unsigned *cps, size_t nc, const int *own, const size_t *off,
			double xh, double base, int **lab)
{
	size_t ns = s->nstrokes;
	int mode = mode_of();
	for (size_t i = 0; i < ns; i++) lab[i] = NULL;
	if (mode == HW_GEN_ALIGN_ARC) return 0;
	size_t shared = 0;
	for (size_t i = 0; i < ns; i++) if (off[i + 1] - off[i] > 1) shared++;
	if (!shared) return 0;
	/* the base model that reads the sample's language (a layered language is read by another's), with its own head: the
	 * person's adaptation is not used, the labels are the base model's whatever was learned since */
	struct hw_lang base_only;
	struct hw_lang *l = A.have ? &A.ex : NULL;
	if (!l) {
		const char *lg = s->lang[0] ? s->lang : "en";
		char bl[40];
		struct hw_lang *g0 = hw_lang_base(lg, bl, sizeof bl) ? NULL : hw_lang_get(bl);
		if (!g0) return 0;
		base_only = *g0;
		base_only.has_adapted = 0;
		l = &base_only;
	}
	uint64_t key = key_of(s, l, mode, cps, nc, own, off, xh, base);
	for (size_t c = 0; c < CACHE_N; c++)
		if (cache[c].key == key && cache[c].ns == ns) {
			int ret = 0;
			for (size_t i = 0; i < ns; i++)
				if (cache[c].lab[i]) {
					lab[i] = malloc(cache[c].np[i] * sizeof **lab);
					if (!lab[i]) { for (size_t j = 0; j < i; j++) { free(lab[j]); lab[j] = NULL; } return -1; }
					memcpy(lab[i], cache[c].lab[i], cache[c].np[i] * sizeof **lab);
					ret++;
				}
			return ret;
		}
	struct hw_stroke *st = malloc(ns * sizeof *st);
	if (!st) return -1;
	hw_sample_strokes(s, st);
	size_t *np = malloc(ns * sizeof *np);
	if (!np) { free(st); return -1; }
	for (size_t i = 0; i < ns; i++) np[i] = st[i].n;
	struct hw_run r;
	int ret = 0;
	memset(&r, 0, sizeof r);
	double h = l->model.version == HW_GHM_VERSION_REF && xh > 0 && isfinite(xh) ? xh : 0;
	double b = h > 0 && isfinite(base) ? base : NAN;
	/* a run that fails is no labels (arc length), not a failure of the style */
	if (hw_run_at(l, st, ns, h, b, &r) < 0 || r.rows <= 0 || r.T <= 0) goto out;
	r.npoints = np;
	int down = r.down, hh = down / 2;
	/* rows of each stroke */
	long *ra = malloc(ns * 2 * sizeof *ra);
	if (!ra) { ret = -1; goto out; }
	long *rb = ra + ns;
	for (size_t i = 0; i < ns; i++) ra[i] = rb[i] = -1;
	for (long k = 0; k < r.rows; k++) {
		int q = r.org[k].stroke;
		if (q < 0 || (size_t)q >= ns) continue;
		if (ra[q] < 0) ra[q] = k;
		rb[q] = k;
	}
	for (size_t i = 0; i < ns; i++) {
		size_t R = off[i + 1] - off[i];
		if (R < 2) continue;
		A.n.strokes++;
		const int *o = own + off[i];
		size_t n = st[i].n;
		int *L = NULL;
		if (ra[i] < 0 || n < 2 * R) goto fail;
		L = malloc(n * sizeof *L);
		if (!L) { free(ra); ret = -1; goto out; }
		int cls[HW_MAX_LABELS];
		if (R > HW_MAX_LABELS) goto fail;
		for (size_t j = 0; j < R; j++) if (!(cls[j] = hw_class_of(&l->model, cps[o[j]]))) goto fail;
		/* the stroke's own frames (frame f is centred on row f * down) */
		long fa = (ra[i] + hh) / down, fb = (rb[i] + hh) / down;
		if (fa >= r.T) fa = r.T - 1;
		if (fb >= r.T) fb = r.T - 1;
		long first[HW_MAX_LABELS], last[HW_MAX_LABELS], from[HW_MAX_LABELS], to[HW_MAX_LABELS];
		double lp = hw_ctc_align(r.logp + (size_t)fa * r.C, fb - fa + 1, r.C, cls, (int)R, first, last, from, to);
		if (!isfinite(lp) || lp < -1e29) goto fail;
		/* a letter is over HW_GEN_ALIGN_LEAD frames before the next one's first frame of its own */
		double bd[HW_MAX_LABELS];
		for (size_t j = 0; j + 1 < R; j++) bd[j] = (double)first[j + 1] - HW_GEN_ALIGN_LEAD;
		for (size_t p = 0; p < n; p++) {
			double u = point_row(&r, ra[i], rb[i], p) / down - (double)fa;
			size_t j = 0;
			while (j + 1 < R && u >= bd[j]) j++;
			L[p] = (int)j;
		}
		/* every owner needs two points of its own, in order */
		{
			size_t cnt[HW_MAX_LABELS] = { 0 };
			int bad = 0;
			for (size_t p = 0; p < n; p++) {
				if (p && L[p] < L[p - 1]) bad = 1;
				cnt[L[p]]++;
			}
			for (size_t j = 0; j < R; j++) if (cnt[j] < 2) bad = 1;
			if (bad) goto fail;
		}
		lab[i] = L;
		A.n.aligned++;
		continue;
fail:
		free(L);
		A.n.fell_back++;
	}
	for (size_t i = 0; i < ns; i++) if (lab[i]) ret++;
	free(ra);
	/* keep them (the oldest goes) */
	{
		size_t at = cache_at++ % CACHE_N;
		cache_drop(at);
		cache[at].lab = calloc(ns, sizeof *cache[at].lab);
		cache[at].np = calloc(ns, sizeof *cache[at].np);
		if (cache[at].lab && cache[at].np) {
			cache[at].key = key; cache[at].ns = ns;
			for (size_t i = 0; i < ns; i++)
				if (lab[i]) {
					cache[at].np[i] = st[i].n;
					cache[at].lab[i] = malloc(st[i].n * sizeof **lab);
					if (cache[at].lab[i]) memcpy(cache[at].lab[i], lab[i], st[i].n * sizeof **lab);
					else { cache_drop(at); break; }
				}
		} else cache_drop(at);
	}
out:
	hw_run_free(&r);
	free(st);
	free(np);
	return ret;
}
