// SPDX-License-Identifier: GPL-2.0-or-later
// Line segmentation and the run over several lines (lines.h).
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "lines.h"

/* the log-probability of every class but the space in a gap frame (the space has 0) */
#define GAP_LOW (-20.0f)

struct box { double x0, x1, y0, y1, mid; int has; };

static int cmpd(const void *a, const void *b)
{
	double x = *(const double *)a, y = *(const double *)b;
	return (x > y) - (x < y);
}

static double med(double *v, size_t n)
{
	if (!n) return 0;
	qsort(v, n, sizeof *v, cmpd);
	return n % 2 ? v[n / 2] : (v[n / 2 - 1] + v[n / 2]) / 2;
}

int hw_lines(const struct hw_stroke *s, size_t n, double h, int *line_of)
{
	struct box *b = calloc(n + 1, sizeof *b);
	double *tmp = malloc((n + 1) * sizeof *tmp);
	int *l1 = malloc((n + 1) * sizeof *l1);
	if (!b || !tmp || !l1) { free(b); free(tmp); free(l1); for (size_t i = 0; i < n; i++) line_of[i] = 0; return n ? 1 : 0; }
	size_t k = 0;
	for (size_t i = 0; i < n; i++) {
		line_of[i] = 0;
		if (!s[i].n) continue;
		struct box *q = &b[i];
		q->x0 = q->y0 = INFINITY; q->x1 = q->y1 = -INFINITY;
		for (size_t j = 0; j < s[i].n; j++) {
			if (s[i].x[j] < q->x0) q->x0 = s[i].x[j];
			if (s[i].x[j] > q->x1) q->x1 = s[i].x[j];
			if (s[i].y[j] < q->y0) q->y0 = s[i].y[j];
			if (s[i].y[j] > q->y1) q->y1 = s[i].y[j];
		}
		q->mid = (q->y0 + q->y1) / 2;
		q->has = 1;
		tmp[k++] = q->y1 - q->y0;
	}
	if (!k) { free(b); free(tmp); free(l1); return 0; }
	if (!(h > 0)) {
		h = med(tmp, k);
		if (!(h > 0)) h = 1e-9;          /* flat ink: any drop is a line (no real ink is flat) */
	}
	/* pass 1: in time order, a stroke below the line and back at the margin starts a line */
	int nl = 0;
	double bottom = 0, right = 0;
	for (size_t i = 0; i < n; i++) {
		if (!b[i].has) { l1[i] = nl ? nl - 1 : 0; continue; }
		if (!nl || (b[i].mid > bottom + HW_LINE_DROP * h && right - b[i].x0 > HW_LINE_RETURN * h)) {
			nl++;
			bottom = b[i].y1; right = b[i].x1;
		} else {
			if (b[i].y1 > bottom) bottom = b[i].y1;
			if (b[i].x1 > right) right = b[i].x1;
		}
		l1[i] = nl - 1;
	}
	if (nl <= 1) { free(b); free(tmp); free(l1); for (size_t i = 0; i < n; i++) line_of[i] = 0; return 1; }
	/* pass 2: every stroke to the line whose centre (the median of its strokes' middles) is
	 * nearest: a late dot, cross or correction joins the line it was written on */
	double *centre = malloc((size_t)nl * sizeof *centre);
	if (!centre) { free(b); free(tmp); free(l1); for (size_t i = 0; i < n; i++) line_of[i] = 0; return 1; }
	for (int c = 0; c < nl; c++) {
		size_t m = 0;
		for (size_t i = 0; i < n; i++) if (b[i].has && l1[i] == c) tmp[m++] = b[i].mid;
		centre[c] = med(tmp, m);
	}
	int *num = malloc((size_t)nl * sizeof *num);
	for (int c = 0; num && c < nl; c++) num[c] = -1;
	int out = 0;
	for (size_t i = 0; i < n; i++) {
		if (!b[i].has) { line_of[i] = i ? line_of[i - 1] : 0; continue; }
		int best = 0;
		for (int c = 1; c < nl; c++) if (fabs(b[i].mid - centre[c]) < fabs(b[i].mid - centre[best])) best = c;
		/* numbered in the order of their first stroke (after the move: an empty line is gone) */
		if (num) {
			if (num[best] < 0) num[best] = out++;
			line_of[i] = num[best];
		} else
			line_of[i] = best;
	}
	free(b); free(tmp); free(l1); free(centre); free(num);
	return num ? out : nl;
}

/* ---------------------------------------------------------------- the run */

static void *grab(size_t n, size_t sz) { return n ? calloc(n, sz) : calloc(1, 1); }

/* the lines' runs joined (see lines.h). Every line's block has T_i * down rows (its rows, then
 * copies of its last): frame f of the whole is centred on row f * down as everywhere. */
static int join(struct hw_lang *l, struct hw_run *rs, int *used, int nu, const int **maps, size_t ns, struct hw_run *r)
{
	const struct hw_run *r0 = &rs[used[0]];
	int C = r0->C, down = r0->down, nf = r0->nfeat;
	size_t dim = 2 * (size_t)l->model.cfg.hidden;
	int sp = hw_class_of(&l->model, ' ');
	int gap = sp > 0 ? HW_LINE_GAP_FRAMES : 0;
	long T = 0;
	int anyp0 = 0, anydec = 0;
	for (int u = 0; u < nu; u++) {
		const struct hw_run *q = &rs[used[u]];
		T += q->T + (u ? gap : 0);
		anyp0 |= q->logp0 != NULL;
		anydec |= q->dec != NULL;
	}
	long rows = T * down;
	memset(r, 0, sizeof *r);
	r->rows = rows; r->T = T; r->C = C; r->down = down; r->nfeat = nf; r->nstrokes = ns;
	r->feats = grab((size_t)rows * nf, sizeof *r->feats);
	r->org = grab((size_t)rows, sizeof *r->org);
	r->frames = grab((size_t)T * dim, sizeof *r->frames);
	r->logp = grab((size_t)T * C, sizeof *r->logp);
	if (anyp0) r->logp0 = grab((size_t)T * C, sizeof *r->logp0);
	if (anydec) r->dec = grab((size_t)T * C, sizeof *r->dec);
	if (!r->feats || !r->org || !r->frames || !r->logp || (anyp0 && !r->logp0) || (anydec && !r->dec)) {
		hw_run_free(r);
		return -1;
	}
	long f = 0;
	for (int u = 0; u < nu; u++) {
		const struct hw_run *q = &rs[used[u]];
		const int *map = maps[u];
		struct hw_origin last = { 0, 0 };
		if (u && gap) {
			float *tg[3] = { r->logp, r->logp0, r->dec };
			for (int a = 0; a < 3; a++) {
				if (!tg[a]) continue;
				for (int g = 0; g < gap; g++) {
					float *p = tg[a] + (size_t)(f + g) * C;
					for (int c = 0; c < C; c++) p[c] = c == sp ? 0.0f : GAP_LOW;
				}
			}
			/* the gap's rows: those up to the middle of the space's rows (hw_align gives the half to
			 * each neighbour, recog.c) belong to the stroke before, the rest to the next line's
			 * first stroke, so a character beside the space never lists a stroke of the other line */
			struct hw_origin nx = q->org[0];
			nx.stroke = map[nx.stroke];
			long sa = f * down - down / 2, sb = (f + gap) * down - down / 2 - 1, mid = (sa + sb) / 2;
			for (long k = f * down; k < (f + gap) * down; k++) {
				r->org[k] = k > mid ? nx : r->org[f * down - 1];
				memcpy(r->feats + (size_t)k * nf, r->feats + (size_t)(f * down - 1) * nf, (size_t)nf * sizeof *r->feats);
			}
			f += gap;
		}
		long base = f * down;
		for (long k = 0; k < q->rows; k++) {
			last = q->org[k];
			last.stroke = map[last.stroke];
			r->org[base + k] = last;
			memcpy(r->feats + (size_t)(base + k) * nf, q->feats + (size_t)k * nf, (size_t)nf * sizeof *r->feats);
		}
		for (long k = q->rows; k < q->T * down; k++) {
			r->org[base + k] = last;
			memcpy(r->feats + (size_t)(base + k) * nf, q->feats + (size_t)(q->rows - 1) * nf, (size_t)nf * sizeof *r->feats);
		}
		memcpy(r->frames + (size_t)f * dim, q->frames, (size_t)q->T * dim * sizeof *r->frames);
		memcpy(r->logp + (size_t)f * C, q->logp, (size_t)q->T * C * sizeof *r->logp);
		if (r->logp0) memcpy(r->logp0 + (size_t)f * C, q->logp0 ? q->logp0 : q->logp, (size_t)q->T * C * sizeof *r->logp0);
		if (r->dec) memcpy(r->dec + (size_t)f * C, q->dec ? q->dec : q->logp, (size_t)q->T * C * sizeof *r->dec);
		f += q->T;
	}
	/* r->size (a lone mark's weights, glyph counts) describes one line's ink: not kept */
	return 0;
}

/* hw_run_sized without the size weighing: the reference height and baseline, then hw_run_at */
static int plain(struct hw_lang *l, const struct hw_stroke *s, size_t ns, const struct hw_size_ref *ref, struct hw_run *r)
{
	double base = NAN, h = l->model.version == HW_GHM_VERSION_REF ? hw_size_ref_height(ref, s, ns, &base) : 0;
	return hw_run_at(l, s, ns, h, base, r);
}

static int run_one(struct hw_lang *l, const struct hw_stroke *s, size_t ns, const struct hw_size_ref *ref,
		   struct hw_run *r, int sized)
{
	return sized ? hw_run_sized(l, s, ns, ref, r) : plain(l, s, ns, ref, r);
}

static int run_lines(struct hw_lang *l, const struct hw_stroke *s, size_t ns, const struct hw_size_ref *ref,
		     struct hw_run *r, int sized)
{
	int *line_of = malloc((ns + 1) * sizeof *line_of);
	if (!line_of) return run_one(l, s, ns, ref, r, sized);
	double base, h = 0;
	if (l->model.version == HW_GHM_VERSION_REF) h = hw_size_ref_height(ref, s, ns, &base);
	int nl = hw_lines(s, ns, h, line_of);
	if (nl <= 1) {
		free(line_of);
		return run_one(l, s, ns, ref, r, sized);
	}
	hw_run_cache_reserve(nl);
	struct hw_run *rs = calloc((size_t)nl, sizeof *rs);
	int *used = malloc((size_t)nl * sizeof *used);
	const int **maps = calloc((size_t)nl, sizeof *maps);
	struct hw_stroke *sub = malloc((ns + 1) * sizeof *sub);
	int ret = 0, nu = 0;
	if (!rs || !used || !maps || !sub) { ret = -1; goto out; }
	for (int c = 0; c < nl; c++) {
		int *map = malloc((ns + 1) * sizeof *map);
		size_t m = 0;
		if (!map) { ret = -1; goto out; }
		for (size_t i = 0; i < ns; i++) if (line_of[i] == c) { sub[m] = s[i]; map[m] = (int)i; m++; }
		int e = run_one(l, sub, m, ref, &rs[c], sized);
		if (e < 0) { free(map); ret = -1; goto out; }
		if (e || rs[c].rows <= 0) { hw_run_free(&rs[c]); free(map); continue; }
		used[nu] = c; maps[nu] = map; nu++;
	}
	if (!nu) { memset(r, 0, sizeof *r); r->nstrokes = ns; goto out; }
	if (nu == 1) {
		/* one line gave ink: its run, with the strokes as given */
		*r = rs[used[0]];
		memset(&rs[used[0]], 0, sizeof rs[0]);
		for (long k = 0; k < r->rows; k++) r->org[k].stroke = maps[0][r->org[k].stroke];
		r->nstrokes = ns;
		goto out;
	}
	ret = join(l, rs, used, nu, maps, ns, r);
out:
	for (int c = 0; rs && c < nl; c++) hw_run_free(&rs[c]);
	for (int u = 0; maps && u < nu; u++) free((void *)maps[u]);
	free(rs); free(used); free(maps); free(sub); free(line_of);
	return ret;
}

int hw_run_lines(struct hw_lang *l, const struct hw_stroke *s, size_t ns, const struct hw_size_ref *ref,
		 struct hw_run *r)
{
	return run_lines(l, s, ns, ref, r, 1);
}

int hw_run_lines_plain(struct hw_lang *l, const struct hw_stroke *s, size_t ns, const struct hw_size_ref *ref,
		       struct hw_run *r)
{
	return run_lines(l, s, ns, ref, r, 0);
}
