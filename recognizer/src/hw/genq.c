// SPDX-License-Identifier: GPL-2.0-or-later
// The generator's quality steps (genq.h). Compiled without fused multiply-add and summing as numpy does
// (pairwise), so a number is the one the recipe's Python gives for the same ink, to the last digit or two.
#include <errno.h>
#include <limits.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "gen.h"
#include "gen_int.h"
#include "genq.h"
#include "genread.h"

#define NP HW_GENQ_NPT

static double now_ms(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return (double)t.tv_sec * 1e3 + (double)t.tv_nsec * 1e-6;
}

/* ------------------------------------------------------------------ sums as numpy's */

/* numpy's pairwise sum of n doubles (stride 1) */
static double npsum(const double *a, size_t n)
{
	if (n < 8) {
		double r = 0.0;
		for (size_t i = 0; i < n; i++) r += a[i];
		return r;
	}
	if (n <= 128) {
		double r[8];
		for (int j = 0; j < 8; j++) r[j] = a[j];
		size_t i;
		for (i = 8; i < n - (n % 8); i += 8)
			for (int j = 0; j < 8; j++) r[j] += a[i + (size_t)j];
		double res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
		for (; i < n; i++) res += a[i];
		return res;
	}
	size_t n2 = n / 2;
	n2 -= n2 % 8;
	return npsum(a, n2) + npsum(a + n2, n - n2);
}

static double npmean(const double *a, size_t n) { return npsum(a, n) / (double)n; }

/* np.std (population) */
static double npstd(const double *a, size_t n)
{
	double m = npmean(a, n);
	double *t = malloc(n * sizeof *t);
	if (!t) return NAN;
	for (size_t i = 0; i < n; i++) { double d = a[i] - m; t[i] = d * d; }
	double v = npsum(t, n) / (double)n;
	free(t);
	return sqrt(v);
}

/* np.interp(x, xp, fp) for one x (xp non-decreasing) */
static double npinterp(double x, const double *xp, const double *fp, size_t n)
{
	if (x < xp[0]) return fp[0];
	if (x > xp[n - 1]) return fp[n - 1];
	size_t lo = 0, hi = n;                   /* the last index with xp <= x */
	while (lo < hi) { size_t mid = (lo + hi) / 2; if (xp[mid] <= x) lo = mid + 1; else hi = mid; }
	size_t j = lo ? lo - 1 : 0;
	if (j >= n - 1) return fp[n - 1];
	if (xp[j] == x) return fp[j];
	double slope = (fp[j + 1] - fp[j]) / (xp[j + 1] - xp[j]);
	double r = slope * (x - xp[j]) + fp[j];
	if (isnan(r)) {
		r = slope * (x - xp[j + 1]) + fp[j + 1];
		if (isnan(r) && fp[j] == fp[j + 1]) r = fp[j];
	}
	return r;
}

/* ------------------------------------------------------------------ the pooled statistics */

struct pool_ent { uint32_t cp; double c_mean, c_std, d_mean, d_std, height; };
struct hw_genq_pool {
	double gc[2], gd[2];
	double dgap, doff, dsize, dbefore;
	size_t n;
	struct pool_ent *e;
};

static int rd_u32(FILE *f, uint32_t *v) { unsigned char b[4]; if (fread(b, 1, 4, f) != 4) return -1; *v = b[0] | b[1] << 8 | b[2] << 16 | (uint32_t)b[3] << 24; return 0; }
static int rd_f64(FILE *f, double *v)
{
	unsigned char b[8];
	if (fread(b, 1, 8, f) != 8) return -1;
	uint64_t u = 0;
	for (int i = 7; i >= 0; i--) u = u << 8 | b[i];
	memcpy(v, &u, 8);
	return isfinite(*v) ? 0 : -1;
}

int hw_genq_pool_load(struct hw_genq_pool **out, const char *path, char *err, size_t errlen)
{
	*out = NULL;
	FILE *f = fopen(path, "rbe");
	if (!f) { snprintf(err, errlen, "%s: %s", path, strerror(errno)); return -1; }
	struct hw_genq_pool *p = calloc(1, sizeof *p);
	char m[4];
	uint32_t ver, n, res;
	const char *why = NULL;
	if (!p) { fclose(f); snprintf(err, errlen, "out of memory"); return -1; }
	if (fread(m, 1, 4, f) != 4 || memcmp(m, "GHQS", 4)) why = "not a statistics file of the generator";
	else if (rd_u32(f, &ver) || rd_u32(f, &n) || rd_u32(f, &res)) why = "truncated";
	else if (ver != 1) why = "a version it doesn't know";
	else if (n > 100000) why = "too many characters";
	else if (rd_f64(f, &p->gc[0]) || rd_f64(f, &p->gc[1]) || rd_f64(f, &p->gd[0]) || rd_f64(f, &p->gd[1]) ||
		 rd_f64(f, &p->dgap) || rd_f64(f, &p->doff) || rd_f64(f, &p->dsize) || rd_f64(f, &p->dbefore)) why = "truncated or a number that isn't finite";
	else if (!(p->gc[1] > 0 && p->gd[1] > 0)) why = "a standard deviation that isn't positive";
	if (!why) {
		p->e = calloc(n ? n : 1, sizeof *p->e);
		if (!p->e) why = "out of memory";
		for (uint32_t i = 0; !why && i < n; i++) {
			struct pool_ent *e = &p->e[i];
			uint32_t z;
			if (rd_u32(f, &e->cp) || rd_u32(f, &z) || rd_f64(f, &e->c_mean) || rd_f64(f, &e->c_std) || rd_f64(f, &e->d_mean) ||
			    rd_f64(f, &e->d_std) || rd_f64(f, &e->height)) why = "truncated or a number that isn't finite";
			else if (!(e->c_std > 0 && e->d_std > 0)) why = "a standard deviation that isn't positive";
			else if (i && e->cp <= p->e[i - 1].cp) why = "characters not in order";
		}
		p->n = n;
	}
	if (!why && fgetc(f) != EOF) why = "bytes after the end";
	fclose(f);
	if (why) { snprintf(err, errlen, "%s: %s", path, why); hw_genq_pool_free(p); return -1; }
	*out = p;
	return 0;
}

void hw_genq_pool_free(struct hw_genq_pool *p)
{
	if (!p) return;
	free(p->e);
	free(p);
}

size_t hw_genq_pool_chars(const struct hw_genq_pool *p) { return p->n; }

static const struct pool_ent *pool_find(const struct hw_genq_pool *p, uint32_t cp)
{
	size_t lo = 0, hi = p->n;
	while (lo < hi) {
		size_t mid = (lo + hi) / 2;
		if (p->e[mid].cp < cp) lo = mid + 1; else hi = mid;
	}
	return lo < p->n && p->e[lo].cp == cp ? &p->e[lo] : NULL;
}

void hw_genq_pool_letter(const struct hw_genq_pool *p, uint32_t cp, double c[2], double d[2], double *height)
{
	const struct pool_ent *e = pool_find(p, cp);
	if (e) { c[0] = e->c_mean; c[1] = e->c_std; d[0] = e->d_mean; d[1] = e->d_std; *height = e->height; }
	else { c[0] = p->gc[0]; c[1] = p->gc[1]; d[0] = p->gd[0]; d[1] = p->gd[1]; *height = 0; }
}

/* ------------------------------------------------------------------ letters */

/* a letter: the points of one character's instance, resampled to NP points along its arc (the pen's
 * jumps count nothing), in x-heights, moved to the corner of its box */
static int letter_shape(const double *x, const double *y, const unsigned char *end, const size_t *idx, size_t m, double xh, double *R)
{
	/* idx: the point indices, ascending; the arc is cumulative over steps within a stroke, 0 across a lift or a gap in the indices */
	double *cum = malloc((m + 1) * sizeof *cum), *px = malloc(m * sizeof *px), *py = malloc(m * sizeof *py);
	if (!cum || !px || !py) { free(cum); free(px); free(py); return -1; }
	for (size_t i = 0; i < m; i++) { px[i] = x[idx[i]] / xh; py[i] = y[idx[i]] / xh; }
	cum[0] = 0;
	for (size_t i = 1; i < m; i++) {
		double dx = px[i] - px[i - 1], dy = py[i] - py[i - 1];
		double s = sqrt(dx * dx + dy * dy);
		int brk = end[idx[i - 1]] || idx[i] - idx[i - 1] > 1;
		cum[i] = cum[i - 1] + s * (brk ? 0.0 : 1.0);
	}
	if (cum[m - 1] < 1e-6) { free(cum); free(px); free(py); return 1; }
	double tot = cum[m - 1], step = tot / (NP - 1);
	for (int i = 0; i < NP; i++) {
		double t = i == NP - 1 ? tot : (double)i * step;
		R[2 * i] = npinterp(t, cum, px, m);
		R[2 * i + 1] = npinterp(t, cum, py, m);
	}
	double mx = R[0], my = R[1];
	for (int i = 1; i < NP; i++) { if (R[2 * i] < mx) mx = R[2 * i]; if (R[2 * i + 1] < my) my = R[2 * i + 1]; }
	for (int i = 0; i < NP; i++) { R[2 * i] -= mx; R[2 * i + 1] -= my; }
	free(cum); free(px); free(py);
	return 0;
}

/* the mean of the nearest-point distances both ways between two letters */
static double chamfer(const double *A, const double *B)
{
	double rowmin[NP], colmin[NP];
	for (int i = 0; i < NP; i++) rowmin[i] = colmin[i] = INFINITY;
	for (int i = 0; i < NP; i++)
		for (int j = 0; j < NP; j++) {
			double dx = A[2 * i] - B[2 * j], dy = A[2 * i + 1] - B[2 * j + 1];
			double d = sqrt(dx * dx + dy * dy);
			if (d < rowmin[i]) rowmin[i] = d;
			if (d < colmin[j]) colmin[j] = d;
		}
	return 0.5 * (npsum(rowmin, NP) / NP + npsum(colmin, NP) / NP);
}

/* dynamic time warping between two letters, per 2 NP steps */
static double dtw(const double *A, const double *B)
{
	double D[NP + 1][NP + 1];
	for (int i = 0; i <= NP; i++) for (int j = 0; j <= NP; j++) D[i][j] = INFINITY;
	D[0][0] = 0;
	for (int i = 1; i <= NP; i++)
		for (int j = 1; j <= NP; j++) {
			double dx = A[2 * (i - 1)] - B[2 * (j - 1)], dy = A[2 * (i - 1) + 1] - B[2 * (j - 1) + 1];
			double c = sqrt(dx * dx + dy * dy);
			double m = D[i - 1][j] < D[i][j - 1] ? D[i - 1][j] : D[i][j - 1];
			if (D[i - 1][j - 1] < m) m = D[i - 1][j - 1];
			D[i][j] = c + m;
		}
	return D[NP][NP] / (2.0 * NP);
}

struct letter {
	uint32_t cp;
	int n;
	double *shape;                  /* n x NP x 2 */
	double *loo_c, *loo_d;          /* n (when n >= 3) */
	double loo_c_mean, loo_c_std, loo_d_mean, loo_d_std;
};

struct hw_genq_ref {
	struct letter *let;
	size_t nlet;
	struct { uint32_t cp; double h; } *href;
	size_t nh;
	double *wgaps;
	size_t nwg;
	double dgap, doff, dsize, dbefore;
	int dots_pooled;
	/* the marks over umlauts (FR-006): measured on the person's own, else their dots with the generator's separation */
	double ugap, uoff, usize, usep, ubefore;
	int upair, um_pooled, um_have;
	size_t nums;
	size_t ndots, nlines, ninst;
};

void hw_genq_ref_free(struct hw_genq_ref *r)
{
	if (!r) return;
	for (size_t i = 0; i < r->nlet; i++) { free(r->let[i].shape); free(r->let[i].loo_c); free(r->let[i].loo_d); }
	free(r->let); free(r->href); free(r->wgaps);
	free(r);
}

void hw_genq_ref_info(const struct hw_genq_ref *r, struct hw_genq_ref_info *i)
{
	memset(i, 0, sizeof *i);
	i->lines = r->nlines; i->letters = r->ninst; i->kinds = r->nlet; i->heights = r->nh; i->gaps = r->nwg; i->dots = r->ndots;
	i->dots_pooled = r->dots_pooled;
	i->dot_gap = r->dgap; i->dot_off = r->doff; i->dot_size = r->dsize; i->dot_before = r->dbefore;
}

static const struct letter *ref_letter(const struct hw_genq_ref *r, uint32_t cp)
{
	size_t lo = 0, hi = r->nlet;
	while (lo < hi) { size_t mid = (lo + hi) / 2; if (r->let[mid].cp < cp) lo = mid + 1; else hi = mid; }
	return lo < r->nlet && r->let[lo].cp == cp ? &r->let[lo] : NULL;
}

static int ref_height(const struct hw_genq_ref *r, uint32_t cp, double *h)
{
	size_t lo = 0, hi = r->nh;
	while (lo < hi) { size_t mid = (lo + hi) / 2; if (r->href[mid].cp < cp) lo = mid + 1; else hi = mid; }
	if (lo < r->nh && r->href[lo].cp == cp) { *h = r->href[lo].h; return 1; }
	return 0;
}

/* ------------------------------------------------------------------ the pieces of ink the checks read */

/* the small letters' (bottom, top) of a chunk, as the recipe measures an x-height: a character of small letters with at
 * least 3 points */
static double xh_base_of(const double *y, const int *lab, size_t n, const uint32_t *cp, size_t nc, double *base)
{
	size_t *cnt = calloc(nc ? nc : 1, sizeof *cnt);
	double *mn = malloc((nc ? nc : 1) * sizeof *mn), *mx = malloc((nc ? nc : 1) * sizeof *mx);
	if (!cnt || !mn || !mx) { free(cnt); free(mn); free(mx); return NAN; }
	for (size_t c = 0; c < nc; c++) { mn[c] = INFINITY; mx[c] = -INFINITY; }
	for (size_t i = 0; i < n; i++) {
		int c = lab[i];
		if (c < 0 || (size_t)c >= nc) continue;
		cnt[c]++;
		if (y[i] < mn[c]) mn[c] = y[i];
		if (y[i] > mx[c]) mx[c] = y[i];
	}
	struct dv lo = { 0 }, hi = { 0 };
	for (size_t c = 0; c < nc; c++)
		if (cnt[c] >= 3 && hw_gen_is_xlet(cp[c])) { dpush(&lo, mn[c]); dpush(&hi, mx[c]); }
	double r = NAN;
	if (lo.n >= 2) {
		double b = hw_gen_median(lo.v, lo.n), xh = hw_gen_median(hi.v, hi.n) - b;
		if (xh > 0.05) { r = xh; if (base) *base = b; }
	}
	free(lo.v); free(hi.v); free(cnt); free(mn); free(mx);
	return r;
}

double hw_genq_own_xh(const struct hw_genq_ink *c)
{
	double *y = malloc((c->n ? c->n : 1) * sizeof *y);
	if (!y) return NAN;
	for (size_t i = 0; i < c->n; i++) y[i] = (double)c->y[i];
	double r = xh_base_of(y, c->k, c->n, c->cp, c->nc, NULL);
	free(y);
	return r;
}

/* all the instances (>= 3 points) of a line or chunk as letters (hw_genq letter shapes); lab = the character of each point
 * (>= 0), cps the characters. Appends to the instance list */
struct inst { uint32_t cp; size_t pos; double R[2 * NP]; };
struct ilist { struct inst *v; size_t n, cap; };

static int inst_push(struct ilist *l, uint32_t cp, const double *R)
{
	if (l->n == l->cap) {
		size_t nc = l->cap ? l->cap * 2 : 64;
		struct inst *p = realloc(l->v, nc * sizeof *p);
		if (!p) return -1;
		l->v = p; l->cap = nc;
	}
	l->v[l->n].cp = cp;
	l->v[l->n].pos = l->n;
	memcpy(l->v[l->n].R, R, sizeof l->v[l->n].R);
	l->n++;
	return 0;
}

/* inst_list of the recipe's style score: one instance per character with 3 points or more and an arc */
static int inst_list(const double *x, const double *y, const unsigned char *end, const int *lab, size_t n, const uint32_t *cps, size_t nc,
		     double xh, struct ilist *out)
{
	size_t *cnt = calloc(nc + 1, sizeof *cnt), *off = calloc(nc + 2, sizeof *off), *idx = malloc((n ? n : 1) * sizeof *idx), *fill = calloc(nc + 1, sizeof *fill);
	int rc = 0;
	if (!cnt || !off || !idx || !fill) { free(cnt); free(off); free(idx); free(fill); return -1; }
	for (size_t i = 0; i < n; i++) if (lab[i] >= 0 && (size_t)lab[i] < nc) cnt[lab[i]]++;
	for (size_t c = 0; c < nc; c++) off[c + 1] = off[c] + cnt[c];
	for (size_t i = 0; i < n; i++) if (lab[i] >= 0 && (size_t)lab[i] < nc) idx[off[lab[i]] + fill[lab[i]]++] = i;
	for (size_t c = 0; c < nc && !rc; c++) {
		if (cnt[c] < 3) continue;
		double R[2 * NP];
		int e = letter_shape(x, y, end, idx + off[c], cnt[c], xh, R);
		if (e < 0) rc = -1;
		else if (!e) rc = inst_push(out, cps[c], R);
	}
	free(cnt); free(off); free(idx); free(fill);
	return rc;
}

/* ------------------------------------------------------------------ the anti-broken measures */

/* resample a polyline 0.2 apart (the recipe's), into out (cap), returns the count; fewer than 2 points or no length: one point */
static size_t resample02(const double *x, const double *y, size_t n, double *ox, double *oy)
{
	if (n < 2) { ox[0] = x[0]; oy[0] = y[0]; return 1; }
	double *t = malloc(n * sizeof *t);
	if (!t) return 0;
	t[0] = 0;
	double sum = 0;
	for (size_t i = 1; i < n; i++) { double dx = x[i] - x[i - 1], dy = y[i] - y[i - 1]; double d = sqrt(dx * dx + dy * dy); sum += d; t[i] = t[i - 1] + d; }
	/* np.diff(...).sum() */
	double *dd = malloc(n * sizeof *dd);
	if (!dd) { free(t); return 0; }
	for (size_t i = 1; i < n; i++) { double dx = x[i] - x[i - 1], dy = y[i] - y[i - 1]; dd[i - 1] = sqrt(dx * dx + dy * dy); }
	sum = npsum(dd, n - 1);
	free(dd);
	if (sum < 1e-9) { free(t); ox[0] = x[0]; oy[0] = y[0]; return 1; }
	size_t m = (size_t)ceil(t[n - 1] / 0.2) + 1;
	if (m < 2) m = 2;
	double step = t[n - 1] / (double)(m - 1);
	for (size_t i = 0; i < m; i++) {
		double u = i == m - 1 ? t[n - 1] : (double)i * step;
		ox[i] = npinterp(u, t, x, n);
		oy[i] = npinterp(u, t, y, n);
	}
	free(t);
	return m;
}

/* the number of segment pairs of two polylines that properly cross (same: one polyline against itself, pairs 3 apart or more) */
static long seg_cross(const double *ax, const double *ay, size_t na, const double *bx, const double *by, size_t nb, int same)
{
	long hits = 0;
	if (na < 2 || nb < 2) return 0;
	for (size_t i = 0; i + 1 < na; i++) {
		double px = ax[i], py = ay[i], rx = ax[i + 1] - ax[i], ry = ay[i + 1] - ay[i];
		for (size_t j = same ? i + 3 : 0; j + 1 < nb; j++) {
			double qx = bx[j], qy = by[j], sx = bx[j + 1] - bx[j], sy = by[j + 1] - by[j];
			double qpx = qx - px, qpy = qy - py;
			double rxs = rx * sy - ry * sx;
			if (!(fabs(rxs) > 1e-12)) continue;
			double t = (qpx * sy - qpy * sx) / rxs, u = (qpx * ry - qpy * rx) / rxs;
			if (t > 0 && t < 1 && u > 0 && u < 1) hits++;
		}
	}
	return hits;
}

void hw_genq_geom(const struct hw_genq_ink *c, double xh, const struct hw_genq_ref *ref, struct hw_genq_geom *out)
{
	memset(out, 0, sizeof *out);
	size_t n = c->n;
	if (!n) return;
	double *qx = malloc(n * sizeof *qx), *qy = malloc(n * sizeof *qy);
	size_t nst = 0;
	for (size_t i = 0; i < n; i++) nst += c->end[i];
	if (!c->end[n - 1]) nst++;
	size_t *sa = malloc((nst + 1) * sizeof *sa);
	double **rx = calloc(nst + 1, sizeof *rx), **ry = calloc(nst + 1, sizeof *ry);
	size_t *rn = calloc(nst + 1, sizeof *rn);
	if (!qx || !qy || !sa || !rx || !ry || !rn) goto done;
	for (size_t i = 0; i < n; i++) { qx[i] = (double)c->x[i] / xh; qy[i] = (double)c->y[i] / xh; }
	{
		size_t a = 0, k = 0;
		for (size_t i = 0; i < n; i++)
			if (c->end[i] || i == n - 1) { sa[k++] = a; a = i + 1; }
		sa[k] = n;
		double longest = 0;
		long within = 0, between = 0;
		for (size_t s = 0; s < nst; s++) {
			size_t b0 = sa[s], b1 = s + 1 < nst ? sa[s + 1] : n, m = b1 - b0;
			double len = 0;
			if (m > 1) {
				double *dd = malloc((m - 1) * sizeof *dd);
				if (!dd) goto done;
				for (size_t i = 1; i < m; i++) { double dx = qx[b0 + i] - qx[b0 + i - 1], dy = qy[b0 + i] - qy[b0 + i - 1]; dd[i - 1] = sqrt(dx * dx + dy * dy); }
				len = npsum(dd, m - 1);
				free(dd);
			}
			if (len > longest) longest = len;
			/* a resampled stroke has at most len / 0.2 + 2 points */
			size_t cap = (size_t)(len / 0.2) + 4;
			rx[s] = malloc(cap * sizeof **rx); ry[s] = malloc(cap * sizeof **ry);
			if (!rx[s] || !ry[s]) goto done;
			rn[s] = resample02(qx + b0, qy + b0, m, rx[s], ry[s]);
			within += seg_cross(rx[s], ry[s], rn[s], rx[s], ry[s], rn[s], 1);
		}
		for (size_t i = 0; i < nst; i++)
			for (size_t j = i + 1; j < nst; j++) {
				if (rn[i] < 2 || rn[j] < 2) continue;
				double amin = INFINITY, amax = -INFINITY, bmin = INFINITY, bmax = -INFINITY;
				for (size_t p = 0; p < rn[i]; p++) { if (rx[i][p] < amin) amin = rx[i][p]; if (rx[i][p] > amax) amax = rx[i][p]; }
				for (size_t p = 0; p < rn[j]; p++) { if (rx[j][p] < bmin) bmin = rx[j][p]; if (rx[j][p] > bmax) bmax = rx[j][p]; }
				if (amax < bmin - 1e-9 || bmax < amin - 1e-9) continue;
				between += seg_cross(rx[i], ry[i], rn[i], rx[j], ry[j], rn[j], 0);
			}
		out->cross = (double)(within + between) / (double)(c->nc ? c->nc : 1);
		out->longest = longest;
		/* letter heights against the person's */
		double ho = 0;
		int have = 0;
		for (size_t ch = 0; ch < c->nc; ch++) {
			double lo = INFINITY, hi = -INFINITY;
			size_t m = 0;
			for (size_t i = 0; i < n; i++)
				if (c->k[i] == (int)ch) { m++; if (qy[i] < lo) lo = qy[i]; if (qy[i] > hi) hi = qy[i]; }
			double h;
			if (m < 3 || !ref || !ref_height(ref, c->cp[ch], &h)) continue;
			double ht = hi - lo;
			if (ht < 0.05) ht = 0.05;
			double v = fabs(log(ht / h));
			if (!have || v > ho) ho = v;
			have = 1;
			out->nletters++;
		}
		out->hout = have ? ho : 0.0;
	}
done:
	if (rx) for (size_t s = 0; s < nst; s++) free(rx[s]);
	if (ry) for (size_t s = 0; s < nst; s++) free(ry[s]);
	free(rx); free(ry); free(rn); free(sa); free(qx); free(qy);
}

int hw_genq_rejected(const struct hw_genq_geom *g)
{
	return g->cross > HW_GENQ_P99_CROSS || g->longest > HW_GENQ_P99_LONGEST || g->hout > HW_GENQ_P99_HOUT;
}

/* ------------------------------------------------------------------ the style score */

/* z of a letter instance against the person's letters of its kind; NAN when they have none */
static double zscore(const struct letter *L, const double *A, const double stat[2], int dtwmode)
{
	if (!L || !L->n) return NAN;
	double best = INFINITY;
	for (int i = 0; i < L->n; i++) {
		const double *B = L->shape + (size_t)i * 2 * NP;
		double d = dtwmode ? dtw(A, B) : chamfer(A, B);
		if (d < best) best = d;
	}
	double mu = stat[0], sd = stat[1];
	if (L->n >= 3) {
		mu = dtwmode ? L->loo_d_mean : L->loo_c_mean;
		double s = dtwmode ? L->loo_d_std : L->loo_c_std;
		sd = s > 0.5 * stat[1] ? s : 0.5 * stat[1];
	}
	return (best - mu) / sd;
}

double hw_genq_score(const struct hw_genq_ink *c, double xh, const struct hw_genq_ref *ref, const struct hw_genq_pool *pool, int *nscored)
{
	size_t n = c->n;
	double *x = malloc((n ? n : 1) * sizeof *x), *y = malloc((n ? n : 1) * sizeof *y);
	struct ilist il = { 0 };
	double *zc = NULL, *zd = NULL;
	double score = 0;
	if (nscored) *nscored = 0;
	if (!x || !y) goto done;
	for (size_t i = 0; i < n; i++) { x[i] = (double)c->x[i]; y[i] = (double)c->y[i]; }
	if (inst_list(x, y, c->end, c->k, n, c->cp, c->nc, xh, &il)) goto done;
	zc = malloc((il.n + 1) * sizeof *zc); zd = malloc((il.n + 1) * sizeof *zd);
	if (!zc || !zd) goto done;
	size_t nc_ = 0, nd_ = 0;
	int cnt = 0;
	for (size_t i = 0; i < il.n; i++) {
		double sc[2], sd[2], h;
		hw_genq_pool_letter(pool, il.v[i].cp, sc, sd, &h);
		const struct letter *L = ref_letter(ref, il.v[i].cp);
		double a = zscore(L, il.v[i].R, sc, 0), b = zscore(L, il.v[i].R, sd, 1);
		if (!isnan(a)) zc[nc_++] = a;
		if (!isnan(b)) zd[nd_++] = b;
		cnt += (a > HW_GENQ_CUT_CHAMFER) || (b > HW_GENQ_CUT_DTW);
	}
	score = (nc_ ? npmean(zc, nc_) : 0.0) + (nd_ ? npmean(zd, nd_) : 0.0) + 1.0 * (double)cnt;
	if (nscored) *nscored = (int)nc_;
done:
	free(x); free(y); free(il.v); free(zc); free(zd);
	return score;
}

/* ------------------------------------------------------------------ a line or chunk prepared for the dot finder */

struct stk { size_t a, b; double w, h, cx, cy; int mode, small; };

struct prep {
	size_t n;
	double *qx, *qy;                /* x-heights, y up from the baseline */
	int *lab;                       /* the character (without spaces) of each point, -1 none */
	struct stk *st;
	size_t nst;
	size_t nc;
	const uint32_t *chars;
	const int *word_of;             /* per character */
	int nwords;
};

static void prep_free(struct prep *P) { free(P->qx); free(P->qy); free(P->lab); free(P->st); memset(P, 0, sizeof *P); }

#define SMALL 0.5
#define MARGIN_X 0.4
#define DOT_ABOVE 0.05
#define IN_STROKE_Y 1.3

/* the points x, y (frame units), lab, end into q (x-heights, y up from base) with the stroke table */
static int prep_make(struct prep *P, const double *x, const double *y, const unsigned char *end, const int *lab, size_t n, double xh,
		     double base, const uint32_t *chars, size_t nc, const int *word_of, int nwords)
{
	memset(P, 0, sizeof *P);
	P->n = n; P->nc = nc; P->chars = chars; P->word_of = word_of; P->nwords = nwords;
	P->qx = malloc((n + 1) * sizeof *P->qx); P->qy = malloc((n + 1) * sizeof *P->qy); P->lab = malloc((n + 1) * sizeof *P->lab);
	size_t ns = 1;
	for (size_t i = 0; i < n; i++) ns += end[i];
	P->st = calloc(ns, sizeof *P->st);
	if (!P->qx || !P->qy || !P->lab || !P->st) { prep_free(P); return -1; }
	for (size_t i = 0; i < n; i++) { P->qx[i] = x[i] / xh; P->qy[i] = (y[i] - base) / xh; P->lab[i] = lab[i]; }
	size_t a = 0;
	for (size_t i = 0; i < n; i++)
		if (end[i]) { P->st[P->nst++] = (struct stk){ .a = a, .b = i + 1 }; a = i + 1; }
	if (a < n) P->st[P->nst++] = (struct stk){ .a = a, .b = n };
	for (size_t s = 0; s < P->nst; s++) {
		struct stk *t = &P->st[s];
		double x0 = INFINITY, x1 = -INFINITY, y0 = INFINITY, y1 = -INFINITY;
		for (size_t i = t->a; i < t->b; i++) {
			if (P->qx[i] < x0) x0 = P->qx[i];
			if (P->qx[i] > x1) x1 = P->qx[i];
			if (P->qy[i] < y0) y0 = P->qy[i];
			if (P->qy[i] > y1) y1 = P->qy[i];
		}
		t->w = x1 - x0; t->h = y1 - y0; t->cx = (x0 + x1) / 2; t->cy = (y0 + y1) / 2;
		t->small = t->w <= SMALL && t->h <= SMALL;
		/* the character most of its points belong to (the lowest of a tie) */
		int best = -1;
		size_t bc = 0;
		for (size_t i = t->a; i < t->b; i++) {
			int c = P->lab[i];
			if (c < 0) continue;
			size_t cnt = 0;
			for (size_t j = t->a; j < t->b; j++) cnt += P->lab[j] == c;
			if (cnt > bc || (cnt == bc && c < best)) { bc = cnt; best = c; }
		}
		t->mode = best;
	}
	return 0;
}

struct dres { int c, status; int before; size_t d, a, b; double x0, x1, yt, cx, cy, w, h; };   /* status: 1 dot found, 2 dot (other), 3 missing */

/* the i and j of the recipe's dot finder: every i or j with a character label gets a result; used[stroke] marks dot strokes */
static int find_dots(const struct prep *P, struct dres **outp, size_t *nout, unsigned char *used)
{
	struct dres *out = calloc(P->nc + 1, sizeof *out);
	size_t no = 0;
	if (!out) return -1;
	memset(used, 0, P->nst);
	size_t *sidx = malloc((P->n + 1) * sizeof *sidx);
	if (!sidx) { free(out); return -1; }
	for (size_t s = 0; s < P->nst; s++) for (size_t i = P->st[s].a; i < P->st[s].b; i++) sidx[i] = s;
	for (size_t c = 0; c < P->nc; c++) {
		if (P->chars[c] != 'i' && P->chars[c] != 'j') continue;
		int any = 0, body = 0;
		for (size_t i = 0; i < P->n; i++) if (P->lab[i] == (int)c) { any = 1; if (!P->st[sidx[i]].small) body = 1; }
		if (!any) continue;
		if (!body) {                                    /* only small strokes: the labelled one is the dot */
			size_t d = (size_t)-1;
			for (size_t i = 0; i < P->n; i++) if (P->lab[i] == (int)c) { used[sidx[i]] = 1; if (sidx[i] < d) d = sidx[i]; }
			out[no++] = (struct dres){ .c = (int)c, .status = 2, .d = d };
			continue;
		}
		double x0 = INFINITY, x1 = -INFINITY, yt = -INFINITY;
		size_t b = 0, a0 = (size_t)-1;
		for (size_t i = 0; i < P->n; i++)
			if (P->lab[i] == (int)c && !P->st[sidx[i]].small) {
				if (P->qx[i] < x0) x0 = P->qx[i];
				if (P->qx[i] > x1) x1 = P->qx[i];
				if (P->qy[i] > yt) yt = P->qy[i];
				if (sidx[i] > b) b = sidx[i];
				if (sidx[i] < a0) a0 = sidx[i];
			}
		int have = 0;
		int bm = 0;
		double bdx = 0;
		size_t bk = 0;
		for (size_t k = 0; k < P->nst; k++) {
			const struct stk *t = &P->st[k];
			if (!t->small || used[k]) continue;
			if (t->cy <= yt + DOT_ABOVE || t->cy > yt + 1.5) continue;
			if (!(x0 - MARGIN_X <= t->cx && t->cx <= x1 + MARGIN_X)) continue;
			double dx = 0;
			if (x0 - t->cx > dx) dx = x0 - t->cx;
			if (t->cx - x1 > dx) dx = t->cx - x1;
			int m = t->mode == (int)c ? 0 : 1;
			if (!have || m < bm || (m == bm && (dx < bdx || (dx == bdx && k < bk)))) { have = 1; bm = m; bdx = dx; bk = k; }
		}
		if (!have) {
			int instroke = 0;
			for (size_t i = 0; i < P->n; i++) if (P->lab[i] == (int)c && P->qy[i] > IN_STROKE_Y) instroke = 1;
			out[no++] = (struct dres){ .c = (int)c, .status = instroke ? 2 : 3, .a = a0, .b = b, .x0 = x0, .x1 = x1, .yt = yt };
			continue;
		}
		used[bk] = 1;
		const struct stk *t = &P->st[bk];
		out[no++] = (struct dres){ .c = (int)c, .status = 1, .before = bk < b, .d = bk, .a = a0, .b = b, .x0 = x0, .x1 = x1, .yt = yt,
					   .cx = t->cx, .cy = t->cy, .w = t->w, .h = t->h };
	}
	free(sidx);
	*outp = out;
	*nout = no;
	return 0;
}

/* the umlauts (FR-006): ä ö ü Ä Ö Ü are written as their base vowel with two marks (a mark, a dash or a flick), the
 * marks restored as the person makes them (docs/generator.md) */
static uint32_t um_base(uint32_t c)
{
	switch (c) {
	case 0xE4: return 'a';
	case 0xF6: return 'o';
	case 0xFC: return 'u';
	case 0xC4: return 'A';
	case 0xD6: return 'O';
	case 0xDC: return 'U';
	}
	return 0;
}
#define UM_SEP_FRAC 0.6                 /* the marks' distance as a share of the vowel's width, where the person has no umlaut of their own */
#define UM_SEP_MIN 0.3
#define UM_SEP_MAX 0.9
#define UM_P_LEFT_FIRST 0.7

struct mres { int nm; double cx[2], cy[2], w[2], h[2], x0, x1, yt; int before; };

/* the marks of character c (an umlaut) of a prepared line: up to two small strokes above its body as find_dots reads a
 * dot (unused ones, above the body's top by 0.05 to 1.5 x-heights, within 0.4 of its x range; those the character owns
 * first, then the nearest); they are marked used. 0 found, 1 the character has no body ink or no mark */
static int find_marks(const struct prep *P, size_t c, unsigned char *used, struct mres *r)
{
	memset(r, 0, sizeof *r);
	size_t *sidx = malloc((P->n + 1) * sizeof *sidx);
	if (!sidx) return 1;
	for (size_t s = 0; s < P->nst; s++) for (size_t i = P->st[s].a; i < P->st[s].b; i++) sidx[i] = s;
	double x0 = INFINITY, x1 = -INFINITY, yt = -INFINITY;
	size_t bmax = 0, bmin = (size_t)-1;
	for (size_t i = 0; i < P->n; i++)
		if (P->lab[i] == (int)c && !P->st[sidx[i]].small) {
			if (P->qx[i] < x0) x0 = P->qx[i];
			if (P->qx[i] > x1) x1 = P->qx[i];
			if (P->qy[i] > yt) yt = P->qy[i];
			if (sidx[i] > bmax) bmax = sidx[i];
			if (sidx[i] < bmin) bmin = sidx[i];
		}
	free(sidx);
	if (bmin == (size_t)-1) return 1;
	for (int pass = 0; pass < 2; pass++) {
		int have = 0, bm = 0;
		double bdx = 0;
		size_t bk = 0;
		for (size_t k = 0; k < P->nst; k++) {
			const struct stk *t = &P->st[k];
			if (!t->small || used[k]) continue;
			if (t->cy <= yt + DOT_ABOVE || t->cy > yt + 1.5) continue;
			if (!(x0 - MARGIN_X <= t->cx && t->cx <= x1 + MARGIN_X)) continue;
			double dx = 0;
			if (x0 - t->cx > dx) dx = x0 - t->cx;
			if (t->cx - x1 > dx) dx = t->cx - x1;
			int m = t->mode == (int)c ? 0 : 1;
			if (!have || m < bm || (m == bm && (dx < bdx || (dx == bdx && k < bk)))) { have = 1; bm = m; bdx = dx; bk = k; }
		}
		if (!have) break;
		used[bk] = 1;
		const struct stk *t = &P->st[bk];
		int j = r->nm++;
		r->cx[j] = t->cx; r->cy[j] = t->cy; r->w[j] = t->w; r->h[j] = t->h;
		if (!pass) r->before = bk < bmax;
	}
	if (!r->nm) return 1;
	if (r->nm == 2 && r->cx[1] < r->cx[0]) {
		double v;
		v = r->cx[0]; r->cx[0] = r->cx[1]; r->cx[1] = v;
		v = r->cy[0]; r->cy[0] = r->cy[1]; r->cy[1] = v;
		v = r->w[0]; r->w[0] = r->w[1]; r->w[1] = v;
		v = r->h[0]; r->h[0] = r->h[1]; r->h[1] = v;
	}
	r->x0 = x0; r->x1 = x1; r->yt = yt;
	return 0;
}

/* A word's body: its points in the x-height band (y between BODY_LO and BODY_HI x-heights above the baseline). The gaps
 * between words are measured and placed by the bodies, so a t-bar, a tail or an ascender reaching into the space does not
 * make it look narrow. */
#define WORD_GAP_MIN (-1.0)    /* x-heights: writers overlap words a little, a wrapped row is several x-heights back */
#define BODY_LO (-0.1)
#define BODY_HI 1.1

/* the gaps between consecutive words (left edge of the next one's body less the right edge of the one's body, a word with
 * no body point by its bounding box), dot strokes left out; -> count */
static size_t word_gaps(const struct prep *P, const unsigned char *used, double *ext)
{
	int nw = P->nwords;
	if (nw < 2) return 0;
	double *L = malloc((size_t)nw * sizeof *L), *R = malloc((size_t)nw * sizeof *R);
	double *BL = malloc((size_t)nw * sizeof *BL), *BR = malloc((size_t)nw * sizeof *BR);
	char *has = calloc((size_t)nw, 1), *hb = calloc((size_t)nw, 1);
	size_t ne = 0;
	if (!L || !R || !BL || !BR || !has || !hb) { free(L); free(R); free(BL); free(BR); free(has); free(hb); return 0; }
	for (size_t s = 0; s < P->nst; s++) {
		if (used[s]) continue;
		for (size_t i = P->st[s].a; i < P->st[s].b; i++) {
			if (P->lab[i] < 0) continue;
			int w = P->word_of[P->lab[i]];
			if (!has[w]) { has[w] = 1; L[w] = R[w] = P->qx[i]; }
			else { if (P->qx[i] < L[w]) L[w] = P->qx[i]; if (P->qx[i] > R[w]) R[w] = P->qx[i]; }
			if (P->qy[i] >= BODY_LO && P->qy[i] <= BODY_HI) {
				if (!hb[w]) { hb[w] = 1; BL[w] = BR[w] = P->qx[i]; }
				else { if (P->qx[i] < BL[w]) BL[w] = P->qx[i]; if (P->qx[i] > BR[w]) BR[w] = P->qx[i]; }
			}
		}
	}
	for (int w = 0; w + 1 < nw; w++) {
		if (!has[w] || !has[w + 1]) continue;
		double g = (hb[w + 1] ? BL[w + 1] : L[w + 1]) - (hb[w] ? BR[w] : R[w]);
		/* a next word that starts far left of the one before is on the next row of a wrapped sample, not a gap */
		if (g > WORD_GAP_MIN) ext[ne++] = g;
	}
	free(L); free(R); free(BL); free(BR); free(has); free(hb);
	return ne;
}

/* ------------------------------------------------------------------ the person's statistics */

static int cmp_inst(const void *a, const void *b)
{
	const struct inst *x = a, *y = b;
	if (x->cp != y->cp) return (x->cp > y->cp) - (x->cp < y->cp);
	return (x->pos > y->pos) - (x->pos < y->pos);
}

struct hpair { uint32_t cp; double h; };
static int cmp_hp(const void *a, const void *b)
{
	const struct hpair *x = a, *y = b;
	if (x->cp != y->cp) return (x->cp > y->cp) - (x->cp < y->cp);
	return (x->h > y->h) - (x->h < y->h);
}

static int cmp_dbl(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return (x > y) - (x < y); }

/* a chunk's whole-word groups of at most 10 characters (the generator's chunking), each with the x-height
 * the recipe resolves for it, into the letter-height list */
static int heights_of(const struct hw_gen_chunk *C, struct hpair **hp, size_t *nhp, size_t *caphp)
{
	size_t nw = 0, ng = 0;
	size_t *ga = malloc((C->nchars + 1) * sizeof *ga), *gb = malloc((C->nchars + 1) * sizeof *gb);
	if (!ga || !gb) { free(ga); free(gb); return -1; }
	(void)nw;
	size_t i = 0, cur = 0;                          /* the group being built: characters cur .. i */
	while (i < C->nchars) {
		size_t j = i + 1;
		while (j < C->nchars && !C->spb[j]) j++;
		size_t wl = j - i;
		if (i > cur && (i - cur) + wl > 10) { ga[ng] = cur; gb[ng] = i; ng++; cur = i; }
		i = j;
	}
	if (i > cur) { ga[ng] = cur; gb[ng] = i; ng++; }
	/* a group's points */
	double *own = malloc((ng + 1) * sizeof *own);
	int **gk = calloc(ng + 1, sizeof *gk);
	size_t *gn = calloc(ng + 1, sizeof *gn);
	size_t **gi = calloc(ng + 1, sizeof *gi);
	unsigned char **ge = calloc(ng + 1, sizeof *ge);
	int rc = 0;
	if (!own || !gk || !gn || !gi || !ge) { rc = -1; goto done; }
	for (size_t g = 0; g < ng; g++) {
		size_t m = 0;
		for (size_t p = 0; p < C->n; p++) if (C->k[p] >= (int)ga[g] && C->k[p] < (int)gb[g]) m++;
		gn[g] = m;
		gi[g] = malloc((m + 1) * sizeof **gi); gk[g] = malloc((m + 1) * sizeof **gk); ge[g] = malloc(m + 1);
		if (!gi[g] || !gk[g] || !ge[g]) { rc = -1; goto done; }
		size_t q = 0;
		for (size_t p = 0; p < C->n; p++)
			if (C->k[p] >= (int)ga[g] && C->k[p] < (int)gb[g]) { gi[g][q] = p; gk[g][q] = C->k[p] - (int)ga[g]; ge[g][q] = C->end[p]; q++; }
		for (size_t t = 0; t + 1 < m; t++) if (gi[g][t + 1] - gi[g][t] > 1) ge[g][t] = 1;
		if (m) ge[g][m - 1] = 1;
		own[g] = NAN;
		if (m >= 2) {
			float *x = malloc(m * sizeof *x), *y = malloc(m * sizeof *y);
			if (!x || !y) { free(x); free(y); rc = -1; goto done; }
			for (size_t t = 0; t < m; t++) { x[t] = C->x[gi[g][t]]; y[t] = C->y[gi[g][t]]; }
			struct hw_genq_ink ink = { m, x, y, ge[g], gk[g], gb[g] - ga[g], C->cp + ga[g] };
			own[g] = hw_genq_own_xh(&ink);
			free(x); free(y);
		}
	}
	for (size_t g = 0; g < ng && !rc; g++) {
		if (gn[g] < 2) continue;
		double xh = own[g];
		if (isnan(xh)) {
			struct dv o = { 0 };
			for (size_t g2 = 0; g2 < ng; g2++) if (!isnan(own[g2])) dpush(&o, own[g2]);
			xh = o.n ? hw_gen_median(o.v, o.n) : 1.0;
			free(o.v);
		}
		size_t nl = gb[g] - ga[g];
		for (size_t c = 0; c < nl; c++) {
			size_t m = 0;
			double lo = INFINITY, hi = -INFINITY;
			for (size_t t = 0; t < gn[g]; t++)
				if (gk[g][t] == (int)c) { double yy = (double)C->y[gi[g][t]] / xh; m++; if (yy < lo) lo = yy; if (yy > hi) hi = yy; }
			if (m < 3) continue;
			double h = hi - lo;
			if (h < 0.05) h = 0.05;
			if (*nhp == *caphp) {
				size_t nc = *caphp ? *caphp * 2 : 256;
				struct hpair *p = realloc(*hp, nc * sizeof *p);
				if (!p) { rc = -1; break; }
				*hp = p; *caphp = nc;
			}
			(*hp)[(*nhp)++] = (struct hpair){ C->cp[ga[g] + c], h };
		}
	}
done:
	for (size_t g = 0; g < ng; g++) { if (gi) free(gi[g]); if (gk) free(gk[g]); if (ge) free(ge[g]); }
	free(gi); free(gk); free(ge); free(gn); free(own); free(ga); free(gb);
	return rc;
}

static double np_median(double *v, size_t n) { return hw_gen_median(v, n); }

int hw_genq_ref_build(const struct hw_gen *g, const struct hw_genq_pool *pool, const struct hw_sample *s, size_t ns,
		      struct hw_genq_ref **out, char *err, size_t errlen)
{
	*out = NULL;
	if (hw_gen2_of(g)) { snprintf(err, errlen, "a generator of architecture 2 has no quality steps"); return -1; }
	struct hw_genq_ref *R = calloc(1, sizeof *R);
	struct ilist il = { 0 };
	struct dv gaps = { 0 }, dg = { 0 }, doff = { 0 }, dsz = { 0 };
	struct dv ug = { 0 }, uo = { 0 }, us = { 0 }, usp = { 0 };
	size_t nbefore = 0, nubefore = 0, nupair = 0;
	struct hpair *hp = NULL;
	size_t nhp = 0, caphp = 0;
	struct hw_gen_chunk *chunks = NULL;
	long nch = 0;
	int rc = -1;
	if (!R) { snprintf(err, errlen, "out of memory"); return -1; }
	for (size_t si = 0; si < ns; si++) {
		struct sline L;
		memset(&L, 0, sizeof L);
		if (hw_gen_sample_points(&s[si], &L)) { snprintf(err, errlen, "out of memory"); hw_gen_sline_free(&L); goto done; }
		if (!L.use || !L.r.n) { hw_gen_sline_free(&L); continue; }
		size_t n = L.r.n;
		double *x = malloc(n * sizeof *x), *y = malloc(n * sizeof *y);
		int *nsl = malloc((n + 1) * sizeof *nsl);
		int *nsidx = malloc((L.nc + 1) * sizeof *nsidx), *word_of = malloc((L.nc + 1) * sizeof *word_of);
		uint32_t *chars = malloc((L.nc + 1) * sizeof *chars);
		if (!x || !y || !nsl || !nsidx || !word_of || !chars) { snprintf(err, errlen, "out of memory"); goto lend_err; }
		for (size_t i = 0; i < n; i++) { x[i] = L.r.x[i]; y[i] = -L.r.y[i]; }       /* y up */
		size_t nn = 0;
		int w = 0;
		for (size_t c = 0; c < L.nc; c++) {
			if (L.cps[c] == ' ') { nsidx[c] = -1; w++; continue; }
			nsidx[c] = (int)nn; chars[nn] = L.cps[c]; word_of[nn] = w; nn++;
		}
		for (size_t i = 0; i < n; i++) nsl[i] = L.r.lab[i] >= 0 && (size_t)L.r.lab[i] < L.nc ? nsidx[L.r.lab[i]] : -1;
		double base = 0;
		double xh = xh_base_of(y, L.r.lab, n, L.cps, L.nc, &base);
		if (isnan(xh)) goto lend;
		R->nlines++;
		if (inst_list(x, y, L.r.end, L.r.lab, n, L.cps, L.nc, xh, &il)) { snprintf(err, errlen, "out of memory"); goto lend_err; }
		{
			struct prep P;
			if (prep_make(&P, x, y, L.r.end, nsl, n, xh, base, chars, nn, word_of, w + 1)) { snprintf(err, errlen, "out of memory"); goto lend_err; }
			/* nwords: the distinct words of the text */
			struct dres *dr; size_t ndr;
			unsigned char *used = calloc(P.nst + 1, 1);
			double *ext = malloc((size_t)(w + 2) * sizeof *ext);
			if (!used || !ext || find_dots(&P, &dr, &ndr, used)) { free(used); free(ext); prep_free(&P); snprintf(err, errlen, "out of memory"); goto lend_err; }
			for (size_t i = 0; i < ndr; i++)
				if (dr[i].status == 1) {
					dpush(&dg, dr[i].cy - dr[i].yt);
					dpush(&doff, dr[i].cx - (dr[i].x0 + dr[i].x1) / 2);
					dpush(&dsz, dr[i].w > dr[i].h ? dr[i].w : dr[i].h);
					nbefore += (size_t)dr[i].before;
				}
			for (size_t c = 0; c < nn; c++) {
				struct mres mr;
				if (!um_base(chars[c]) || find_marks(&P, c, used, &mr)) continue;
				double my = 0, mx = 0, sz = 0;
				for (int j = 0; j < mr.nm; j++) { my += mr.cy[j]; mx += mr.cx[j]; double q = mr.w[j] > mr.h[j] ? mr.w[j] : mr.h[j]; if (q > sz) sz = q; }
				dpush(&ug, my / mr.nm - mr.yt);
				dpush(&uo, mx / mr.nm - (mr.x0 + mr.x1) / 2);
				dpush(&us, sz);
				nubefore += (size_t)mr.before;
				if (mr.nm == 2) { nupair++; dpush(&usp, (mr.cx[1] - mr.cx[0]) / (mr.x1 - mr.x0 > 0.05 ? mr.x1 - mr.x0 : 0.05)); }
			}
			size_t ne = word_gaps(&P, used, ext);
			for (size_t i = 0; i < ne; i++) dpush(&gaps, ext[i]);
			free(dr); free(used); free(ext); prep_free(&P);
		}
lend:
		free(x); free(y); free(nsl); free(nsidx); free(word_of); free(chars);
		hw_gen_sline_free(&L);
		continue;
lend_err:
		free(x); free(y); free(nsl); free(nsidx); free(word_of); free(chars);
		hw_gen_sline_free(&L);
		goto done;
	}
	if (!R->nlines) { snprintf(err, errlen, "no reference line to measure the person's letters on (small letters with their strokes per character)"); goto done; }
	/* the letters: by kind, at most HW_GENQ_CAP of a kind (evenly spread), the distances to the others */
	qsort(il.v, il.n, sizeof *il.v, cmp_inst);      /* by character, then the order they were written in */
	R->ninst = il.n;
	rc = 0;
	for (size_t a = 0; a < il.n && !rc;) {
		size_t b = a;
		while (b < il.n && il.v[b].cp == il.v[a].cp) b++;
		size_t n = b - a, keep = n > HW_GENQ_CAP ? HW_GENQ_CAP : n;
		struct letter *p = realloc(R->let, (R->nlet + 1) * sizeof *p);
		if (!p) { rc = -1; break; }
		R->let = p;
		struct letter *Lt = &R->let[R->nlet++];
		memset(Lt, 0, sizeof *Lt);
		Lt->cp = il.v[a].cp; Lt->n = (int)keep;
		Lt->shape = malloc(keep * 2 * NP * sizeof *Lt->shape);
		if (!Lt->shape) { rc = -1; break; }
		for (size_t j = 0; j < keep; j++) memcpy(Lt->shape + j * 2 * NP, il.v[a + (n > HW_GENQ_CAP ? j * n / HW_GENQ_CAP : j)].R, 2 * NP * sizeof *Lt->shape);
		if (keep >= 3) {
			Lt->loo_c = malloc(keep * sizeof *Lt->loo_c); Lt->loo_d = malloc(keep * sizeof *Lt->loo_d);
			if (!Lt->loo_c || !Lt->loo_d) { rc = -1; break; }
			for (size_t i = 0; i < keep; i++) {
				double mc = INFINITY, md = INFINITY;
				for (size_t j = 0; j < keep; j++) {
					if (j == i) continue;
					double c = chamfer(Lt->shape + i * 2 * NP, Lt->shape + j * 2 * NP), d = dtw(Lt->shape + i * 2 * NP, Lt->shape + j * 2 * NP);
					if (c < mc) mc = c;
					if (d < md) md = d;
				}
				Lt->loo_c[i] = mc; Lt->loo_d[i] = md;
			}
			Lt->loo_c_mean = npmean(Lt->loo_c, keep); Lt->loo_c_std = npstd(Lt->loo_c, keep);
			Lt->loo_d_mean = npmean(Lt->loo_d, keep); Lt->loo_d_std = npstd(Lt->loo_d, keep);
		}
		a = b;
	}
	if (rc) { snprintf(err, errlen, "out of memory"); goto done; }
	rc = -1;
	/* letter heights of the 14-character reference chunks, cut into the words' groups of 10 */
	nch = hw_gen_chunks(g, s, ns, &chunks, NULL, err, errlen);
	if (nch < 0) goto done;
	for (long i = 0; i < nch; i++)
		if (heights_of(&chunks[i], &hp, &nhp, &caphp)) { snprintf(err, errlen, "out of memory"); goto done; }
	qsort(hp, nhp, sizeof *hp, cmp_hp);
	for (size_t a = 0; a < nhp;) {
		size_t b = a;
		while (b < nhp && hp[b].cp == hp[a].cp) b++;
		double med = 0;
		int ok = 0;
		if (b - a >= 4) {
			size_t n = b - a;
			med = n % 2 ? hp[a + n / 2].h : 0.5 * (hp[a + n / 2 - 1].h + hp[a + n / 2].h);
			ok = 1;
		}
		if (ok) {
			void *p = realloc(R->href, (R->nh + 1) * sizeof *R->href);
			if (!p) { snprintf(err, errlen, "out of memory"); goto done; }
			R->href = p;
			R->href[R->nh].cp = hp[a].cp; R->href[R->nh].h = med; R->nh++;
		}
		a = b;
	}
	/* the pooled heights fill the characters the person has too few of */
	for (size_t i = 0; i < pool->n; i++) {
		if (!(pool->e[i].height > 0)) continue;
		size_t lo = 0, hi = R->nh;
		while (lo < hi) { size_t mid = (lo + hi) / 2; if (R->href[mid].cp < pool->e[i].cp) lo = mid + 1; else hi = mid; }
		if (lo < R->nh && R->href[lo].cp == pool->e[i].cp) continue;
		void *p = realloc(R->href, (R->nh + 1) * sizeof *R->href);
		if (!p) { snprintf(err, errlen, "out of memory"); goto done; }
		R->href = p;
		memmove(&R->href[lo + 1], &R->href[lo], (R->nh - lo) * sizeof *R->href);
		R->href[lo].cp = pool->e[i].cp; R->href[lo].h = pool->e[i].height; R->nh++;
	}
	/* dots, word gaps */
	R->ndots = dg.n;
	if (dg.n >= HW_GENQ_MIN_DOTS) {
		R->dgap = np_median(dg.v, dg.n); R->doff = np_median(doff.v, doff.n); R->dsize = np_median(dsz.v, dsz.n);
		R->dbefore = (double)nbefore / (double)dg.n;
	} else {
		R->dgap = pool->dgap; R->doff = pool->doff; R->dsize = pool->dsize; R->dbefore = pool->dbefore; R->dots_pooled = 1;
	}
	R->nums = ug.n;
	if (ug.n >= HW_GENQ_MIN_DOTS) {
		R->ugap = np_median(ug.v, ug.n); R->uoff = np_median(uo.v, uo.n); R->usize = np_median(us.v, us.n);
		R->ubefore = (double)nubefore / (double)ug.n;
		R->upair = 2 * nupair > ug.n;
		R->usep = usp.n ? np_median(usp.v, usp.n) : UM_SEP_FRAC;
	} else {
		R->ugap = R->dgap; R->uoff = R->doff; R->usize = R->dsize; R->ubefore = R->dbefore;
		R->upair = 1; R->usep = UM_SEP_FRAC; R->um_pooled = 1;
	}
	/* marks as the person makes them need their own umlauts or their own dots; with neither they can't be restored (FR-006) */
	R->um_have = ug.n >= HW_GENQ_MIN_DOTS || !R->dots_pooled;
	R->nwg = gaps.n;
	if (gaps.n) { R->wgaps = malloc(gaps.n * sizeof *R->wgaps); if (!R->wgaps) { snprintf(err, errlen, "out of memory"); goto done; } memcpy(R->wgaps, gaps.v, gaps.n * sizeof *R->wgaps); }
	rc = 0;
done:
	hw_gen_chunks_free(chunks, nch > 0 ? (size_t)nch : 0);
	free(il.v); free(gaps.v); free(dg.v); free(doff.v); free(dsz.v); free(hp); free(ug.v); free(uo.v); free(us.v); free(usp.v);
	if (rc) hw_genq_ref_free(R); else *out = R;
	(void)cmp_dbl;
	return rc;
}

/* ------------------------------------------------------------------ the piece */

/* the spacing's and the dots' random numbers: our own generator, recorded in the trace (the checks of the port replay them) */
struct rng { uint64_t s; };
static uint64_t rng_next(struct rng *r)
{
	uint64_t z = (r->s += 0x9e3779b97f4a7c15ULL);
	z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
	z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
	return z ^ (z >> 31);
}
static double rng_u(struct rng *r) { return (double)(rng_next(r) >> 11) * (1.0 / 9007199254740992.0); }
static double rng_z(struct rng *r)
{
	double u1 = rng_u(r), u2 = rng_u(r);
	if (u1 < 1e-300) u1 = 1e-300;
	return sqrt(-2.0 * log(u1)) * cos(6.283185307179586 * u2);
}

struct cand {
	size_t n;
	const float *x, *y;
	const unsigned char *end;
	int *k;
	int runaway, usable;
	double own, xh;
	struct hw_genq_geom geo;
	int rej;
	struct hw_genread_result rd;
	int rdone, rrej;
	double score;
	int nscored, scored;
};

static struct hw_genq_policy POLICY = { 1, HW_GENQ_P99_SCORE, HW_GENQ_STEADY };
void hw_genq_policy_get(struct hw_genq_policy *p) { *p = POLICY; }
void hw_genq_policy_set(const struct hw_genq_policy *p)
{
	if (p) POLICY = *p;
	else { POLICY.keep_rejected = 1; POLICY.score_cut = HW_GENQ_P99_SCORE; POLICY.steady = HW_GENQ_STEADY; }
}

static void jfloats(FILE *f, const float *v, size_t n)
{
	fputc('[', f);
	for (size_t i = 0; i < n; i++) fprintf(f, "%s%.9g", i ? "," : "", (double)v[i]);
	fputc(']', f);
}

static void jdoubles(FILE *f, const double *v, size_t n)
{
	fputc('[', f);
	for (size_t i = 0; i < n; i++) fprintf(f, "%s%.17g", i ? "," : "", v[i]);
	fputc(']', f);
}

static void jnum(FILE *f, double v)
{
	if (isnan(v)) fputs("null", f);
	else fprintf(f, "%.17g", v);
}

static double median_of(struct dv *d) { double m = d->n ? hw_gen_median(d->v, d->n) : NAN; return m; }

/* A steady hand (docs/generator.md): the decoder starts every word afresh, so the hand drifts from word to word. Each word is
 * scaled (x and y alike, about the baseline) so that its own x-height (a word without one: the median scale of the others)  moves the share `pull` of the way (in ln) to the target
 * and sheared (x += d * y) so that its slant moves that share of the way; both corrections are clamped. A word whose slant is not
 * measured (sl NAN) gets the median shear of the words whose is. sf, sd: the scale and the shear per chunk (chosen candidates). */
static void steady_of(double pull, double txh, double tsl, const struct cand *cd, const int *chosen, size_t ntc, const double *sl, double *sf, double *sd)
{
	struct dv fs = { 0 }, ds = { 0 };
	for (size_t c = 0; c < ntc; c++) {
		const struct cand *a = &cd[(size_t)chosen[c] * ntc + c];
		if (a->runaway) continue;
		if (!isnan(a->own) && a->own > 0 && txh > 0) {
			double l = pull * log(txh / a->own);
			l = l < -HW_GENQ_STEADY_LNF ? -HW_GENQ_STEADY_LNF : l > HW_GENQ_STEADY_LNF ? HW_GENQ_STEADY_LNF : l;
			sf[c] = exp(l);
			dpush(&fs, sf[c]);
		}
		if (!isnan(sl[c]) && !isnan(tsl)) {
			double d = pull * (tsl - sl[c]);
			sd[c] = d < -HW_GENQ_STEADY_SHEAR ? -HW_GENQ_STEADY_SHEAR : d > HW_GENQ_STEADY_SHEAR ? HW_GENQ_STEADY_SHEAR : d;
			dpush(&ds, sd[c]);
		}
	}
	double mf = fs.n ? median_of(&fs) : 1, md = ds.n ? median_of(&ds) : 0;
	for (size_t c = 0; c < ntc; c++) {
		const struct cand *a = &cd[(size_t)chosen[c] * ntc + c];
		if (a->runaway) continue;
		if (isnan(a->own)) sf[c] = mf;
		if (isnan(sl[c]) || isnan(tsl)) sd[c] = md;
	}
	free(fs.v); free(ds.v);
}

int hw_genq_write(const struct hw_gen *g, const struct hw_gen_style *style, const struct hw_genq_ref *ref, const struct hw_genq_pool *pool,
		  const char *text, const struct hw_gen_opts *opts, struct hw_gen_draft *out, struct hw_genq_report *rep, FILE *trace, char *err,
		  size_t errlen)
{
	if (hw_gen2_of(g)) { snprintf(err, errlen, "a generator of architecture 2 has no quality steps"); return -1; }
	struct hw_genq_report rp0;
	if (!rep) rep = &rp0;
	memset(rep, 0, sizeof *rep);
	memset(out, 0, sizeof *out);
	struct hw_gen_opts o = *opts;
	if (o.drafts < 1) o.drafts = HW_GENQ_DRAFTS;
	int nd = o.drafts;
	rep->drafts = nd;
	struct hw_gen_draft *dr = NULL;
	int ret = -1;
	uint32_t *umo = NULL;                              /* per character without spaces: the umlaut written, 0 none */
	size_t tl = strlen(text);
	unsigned *cps = malloc((tl + 1) * sizeof *cps);
	if (!cps) { snprintf(err, errlen, "out of memory"); return -1; }
	size_t nch = hw_utf8_decode(text, cps, tl + 1);
	/* the umlauts are written as their base vowel (one character each, so every index stays) and get their marks last */
	char *tbase = malloc(tl + 2);
	if (!tbase) { free(cps); snprintf(err, errlen, "out of memory"); return -1; }
	{
		/* byte by byte (never longer than the text, whatever bytes it holds): the two bytes of ä ö ü Ä Ö Ü become one */
		size_t q = 0;
		for (size_t b = 0; b < tl; b++) {
			unsigned char c0 = (unsigned char)text[b], c1 = b + 1 < tl ? (unsigned char)text[b + 1] : 0;
			uint32_t u = c0 == 0xC3 ? c1 == 0xA4 ? 0xE4 : c1 == 0xB6 ? 0xF6 : c1 == 0xBC ? 0xFC : c1 == 0x84 ? 0xC4 : c1 == 0x96 ? 0xD6 : c1 == 0x9C ? 0xDC : 0 : 0;
			if (u) { tbase[q++] = (char)um_base(u); b++; }
			else tbase[q++] = (char)c0;
		}
		tbase[q] = 0;
	}
	int *loc = malloc((nch + 1) * sizeof *loc);       /* the text's code points: the index among the characters without spaces, -1 for a space */
	size_t *spidx = malloc((nch + 1) * sizeof *spidx);
	uint32_t *chars = malloc((nch + 1) * sizeof *chars);
	int *word_of = malloc((nch + 1) * sizeof *word_of);
	size_t nsp = 0;
	umo = calloc(nch + 1, sizeof *umo);
	struct cand *cd = NULL;
	int *chosen = NULL;
	size_t *cnc = NULL;
	double *tx = NULL, *ty = NULL, *sf = NULL, *sd = NULL;
	int *tl_ = NULL;
	unsigned char *te = NULL;
	int *tlab = NULL;
	uint32_t **ccp = NULL;
	if (!loc || !spidx || !chars || !word_of || !umo) { snprintf(err, errlen, "out of memory"); goto done; }
	{
		int w = 0;
		for (size_t i = 0; i < nch; i++) {
			if (cps[i] == ' ') { loc[i] = -1; w++; continue; }
			loc[i] = (int)nsp; spidx[nsp] = i; chars[nsp] = um_base(cps[i]) ? um_base(cps[i]) : cps[i]; umo[nsp] = um_base(cps[i]) ? cps[i] : 0; word_of[nsp] = w; nsp++;
		}
	}
	double t0 = now_ms();
	if (hw_gen_draw(g, style, tbase, &o, &dr, err, errlen)) goto done;
	rep->draw_ms = now_ms() - t0;
	t0 = now_ms();
	size_t ntc = dr[0].nchunks;
	rep->chunks = (int)ntc;
	cd = calloc((size_t)nd * ntc, sizeof *cd);
	chosen = calloc(ntc, sizeof *chosen);
	ccp = calloc(ntc, sizeof *ccp);
	if (!cd || !chosen || !ccp) { snprintf(err, errlen, "out of memory"); goto done; }
	cnc = calloc(ntc, sizeof *cnc);
	if (!cnc) { snprintf(err, errlen, "out of memory"); goto done; }
	for (size_t c = 0; c < ntc; c++) {
		size_t m = 0;
		for (int i = dr[0].cfirst[c]; i < dr[0].clast[c]; i++) m += cps[i] != ' ';
		ccp[c] = malloc((m + 1) * sizeof **ccp);
		if (!ccp[c]) { snprintf(err, errlen, "out of memory"); goto done; }
		size_t q = 0;
		for (int i = dr[0].cfirst[c]; i < dr[0].clast[c]; i++) if (cps[i] != ' ') ccp[c][q++] = chars[loc[i]];
		cnc[c] = m;
	}
	for (int d = 0; d < nd; d++)
		for (size_t c = 0; c < ntc; c++) {
			struct cand *a = &cd[(size_t)d * ntc + c];
			size_t b0 = (size_t)dr[d].cpt[c], b1 = (size_t)dr[d].cpt[c + 1];
			a->n = b1 - b0; a->x = dr[d].x + b0; a->y = dr[d].y + b0; a->end = dr[d].end + b0;
			a->k = malloc((a->n + 1) * sizeof *a->k);
			if (!a->k) { snprintf(err, errlen, "out of memory"); goto done; }
			int first = loc[dr[0].cfirst[c]];
			for (size_t i = 0; i < a->n; i++) a->k[i] = loc[dr[d].ch[b0 + i]] - first;
			a->runaway = a->n < 2;
			a->own = NAN;
			rep->candidates++;
			if (a->runaway) { rep->runaway++; continue; }
			struct hw_genq_ink ink = { a->n, a->x, a->y, a->end, a->k, cnc[c], ccp[c] };
			a->own = hw_genq_own_xh(&ink);
		}
	/* the x-height of each candidate: its own, else the other chunks' of the draft, else the other drafts' of the chunk, else 1 */
	for (int d = 0; d < nd; d++)
		for (size_t c = 0; c < ntc; c++) {
			struct cand *a = &cd[(size_t)d * ntc + c];
			if (a->runaway) continue;
			if (!isnan(a->own)) { a->xh = a->own; continue; }
			struct dv v = { 0 };
			for (size_t c2 = 0; c2 < ntc; c2++) if (c2 != c && !isnan(cd[(size_t)d * ntc + c2].own)) dpush(&v, cd[(size_t)d * ntc + c2].own);
			if (v.n) { a->xh = median_of(&v); free(v.v); continue; }
			v.n = 0;
			for (int d2 = 0; d2 < nd; d2++) if (d2 != d && !isnan(cd[(size_t)d2 * ntc + c].own)) dpush(&v, cd[(size_t)d2 * ntc + c].own);
			a->xh = v.n ? median_of(&v) : 1.0;
			free(v.v);
		}
	/* the choice per chunk */
	for (size_t c = 0; c < ntc; c++) {
		int nusable = 0, nkeep = 0;
		for (int d = 0; d < nd; d++) {
			struct cand *a = &cd[(size_t)d * ntc + c];
			if (a->runaway) continue;
			nusable++;
			struct hw_genq_ink ink = { a->n, a->x, a->y, a->end, a->k, cnc[c], ccp[c] };
			hw_genq_geom(&ink, a->xh, ref, &a->geo);
			a->rej = hw_genq_rejected(&a->geo);
			if (hw_genread_on()) {
				double tr0 = now_ms();
				if (hw_genread_chunk(&ink, a->xh, &a->rd) == 0) {
					a->rdone = 1;
					a->rrej = hw_genread_rejected(&a->rd);
					rep->read_chunks++;
					rep->rej_read += a->rrej;
					a->rej |= a->rrej;
				}
				rep->read_ms += now_ms() - tr0;
			}
			rep->rejected += a->rej;
			rep->rej_cross += a->geo.cross > HW_GENQ_P99_CROSS;
			rep->rej_longest += a->geo.longest > HW_GENQ_P99_LONGEST;
			rep->rej_hout += a->geo.hout > HW_GENQ_P99_HOUT;
			nkeep += !a->rej;
		}
		if (!nusable) { snprintf(err, errlen, "chunk %zu: no draft of it is usable", c); goto done; }
		if (!nkeep) rep->all_rejected++;
		int best = -1, anyscored = 0;
		if (!nkeep && !POLICY.keep_rejected) rep->not_kept = 1;
		double bs = 0;
		for (int d = 0; d < nd; d++) {
			struct cand *a = &cd[(size_t)d * ntc + c];
			if (a->runaway || (nkeep && a->rej)) continue;
			struct hw_genq_ink ink = { a->n, a->x, a->y, a->end, a->k, cnc[c], ccp[c] };
			a->score = hw_genq_score(&ink, a->xh, ref, pool, &a->nscored);
			a->scored = 1;
			anyscored |= a->nscored > 0;
			if (best < 0 || a->score < bs) { best = d; bs = a->score; }
		}
		chosen[c] = best;
		rep->off_first += best != 0;
		rep->unscored += !anyscored;
		if (anyscored && POLICY.score_cut > 0 && bs > POLICY.score_cut) { rep->inconsistent++; rep->not_kept = 1; }
	}
	if (rep->not_kept) {
		/* FR-004, FR-005: no draft of a chunk is good enough: the piece is not kept (and counted by the caller) */
		if (trace) fprintf(trace, "{\"not_kept\":1,\"all_rejected\":%d,\"inconsistent\":%d}\n", rep->all_rejected, rep->inconsistent);
		snprintf(err, errlen, rep->all_rejected ? "not kept: every draft of %d chunk(s) is rejected" : "not kept: no draft of %d chunk(s) is consistent with the person's letters",
			 rep->all_rejected ? rep->all_rejected : rep->inconsistent);
		ret = 1;
		goto done;
	}
	/* the line: the chosen chunks side by side (0.9 apart), then the dots found and the words spaced */
	size_t tot = 0;
	for (size_t c = 0; c < ntc; c++) tot += cd[(size_t)chosen[c] * ntc + c].n;
	/* a steady hand: each word's scale and shear toward the person's x-height and slant (see steady_of) */
	sf = malloc((ntc + 1) * sizeof *sf); sd = malloc((ntc + 1) * sizeof *sd);
	if (!sf || !sd) { snprintf(err, errlen, "out of memory"); goto done; }
	{
		struct dv chs = { 0 };
		double *sl = malloc((ntc + 1) * sizeof *sl);
		if (!sl) { snprintf(err, errlen, "out of memory"); goto done; }
		for (size_t c = 0; c < ntc; c++) {
			struct cand *a = &cd[(size_t)chosen[c] * ntc + c];
			size_t ns = 0;
			sf[c] = 1; sd[c] = 0; sl[c] = NAN;
			if (a->runaway) continue;
			sl[c] = hw_gen_slant(a->x, a->y, a->end, a->n, &ns);
			if (ns < HW_GENQ_STEADY_STEPS) sl[c] = NAN;
			if (!isnan(sl[c])) dpush(&chs, sl[c]);
		}
		if (POLICY.steady > 0) {
			/* the targets: the person's lower-case height and slant (the descriptor); a person without a slant measure: the median over the words */
			double txh = exp((double)style->dsc[0]);
			double tsl = style->dsc[12] > 0.5 ? (double)style->dsc[11] : chs.n ? median_of(&chs) : NAN;
			steady_of(POLICY.steady, txh, tsl, cd, chosen, ntc, sl, sf, sd);
			rep->steady_txh = txh; rep->steady_tsl = tsl;
		}
		free(sl); free(chs.v);
	}
	size_t *coff = calloc(ntc + 1, sizeof *coff);
	tx = malloc((tot + 1) * sizeof *tx); ty = malloc((tot + 1) * sizeof *ty); te = malloc(tot + 1); tlab = malloc((tot + 1) * sizeof *tlab);
	if (!coff || !tx || !ty || !te || !tlab) { free(coff); snprintf(err, errlen, "out of memory"); goto done; }
	{
		size_t o2 = 0;
		double xcur = 0;
		for (size_t c = 0; c < ntc; c++) {
			struct cand *a = &cd[(size_t)chosen[c] * ntc + c];
			coff[c] = o2;
			double mn = INFINITY, mx = -INFINITY;
			for (size_t i = 0; i < a->n; i++) {
				double yy = (double)a->y[i] * sf[c];                        /* scaled about the baseline, then sheared about it */
				ty[o2 + i] = yy;
				tx[o2 + i] = (double)a->x[i] * sf[c] + sd[c] * yy;
				if (tx[o2 + i] < mn) mn = tx[o2 + i];
			}
			for (size_t i = 0; i < a->n; i++) {
				tx[o2] = (tx[o2] - mn) + xcur; te[o2] = a->end[i];
				tlab[o2] = loc[dr[chosen[c]].ch[dr[chosen[c]].cpt[c] + (int)i]];
				if (tx[o2] > mx) mx = tx[o2];
				o2++;
			}
			xcur = mx + (double)hw_gen_recipe(g)->gap;
		}
		coff[ntc] = o2;
	}
	double base = 0, xh = xh_base_of(ty, tlab, tot, chars, nsp, &base);
	if (isnan(xh)) { xh = 1.0; base = 0.0; rep->plain_frame = 1; }
	struct rng rg = { opts->seed * 0x9e3779b97f4a7c15ULL + 0x6761707300000001ULL }, rd = { opts->seed * 0xbf58476d1ce4e5b9ULL + 0x646f747300000002ULL };
	struct dv gdraw = { 0 }, ddraw = { 0 };
	{
		struct prep P;
		struct dres *dres;
		size_t ndres;
		if (prep_make(&P, tx, ty, te, tlab, tot, xh, base, chars, nsp, word_of, word_of[nsp ? nsp - 1 : 0] + 1)) { snprintf(err, errlen, "out of memory"); free(coff); goto done; }
		unsigned char *used = calloc(P.nst + 1, 1);
		unsigned char *keep = malloc(tot + 1);
		if (!used || !keep || find_dots(&P, &dres, &ndres, used)) { free(used); free(keep); free(coff); prep_free(&P); snprintf(err, errlen, "out of memory"); goto done; }
		free(dres);
		for (size_t i = 0; i < tot; i++) keep[i] = 1;
		for (size_t s = 0; s < P.nst; s++) if (used[s]) for (size_t i = P.st[s].a; i < P.st[s].b; i++) keep[i] = 0;
		prep_free(&P);
		free(used);
		double prevR = 0, shift = 0;
		for (size_t c = 0; c < ntc; c++) {
			size_t a = coff[c], b = coff[c + 1];
			int anykeep = 0;
			for (size_t i = a; i < b; i++) anykeep |= keep[i];
			double left = INFINITY, right = -INFINITY, bl = INFINITY, br = -INFINITY;
			for (size_t i = a; i < b; i++) if (anykeep ? keep[i] : 1) {
				if (tx[i] < left) left = tx[i];
				if (tx[i] > right) right = tx[i];
				double qy = (ty[i] - base) / xh;   /* the body: the points in the x-height band (as word_gaps) */
				if (qy >= BODY_LO && qy <= BODY_HI) { if (tx[i] < bl) bl = tx[i]; if (tx[i] > br) br = tx[i]; }
			}
			if (br >= bl) { left = bl; right = br; }   /* a word with no body point keeps its bounding box */
			if (c > 0) {
				rep->joins++;
				if (ref->nwg) {
					size_t ix = (size_t)(rng_u(&rg) * (double)ref->nwg);
					if (ix >= ref->nwg) ix = ref->nwg - 1;
					dpush(&gdraw, (double)ix);
					double gp = ref->wgaps[ix];
					if (gp < 0.2) gp = 0.2;
					shift = (prevR + gp * xh) - left;
				} else rep->joins_kept++;           /* none measured: the generator's own join stays */
			}
			for (size_t i = a; i < b; i++) tx[i] += shift;
			prevR = right + shift;
		}
		free(keep);
	}
	free(coff);
	/* dots */
	struct { size_t idx; int c; double x[3], y[3]; } *ins = calloc(3 * nsp + 3, sizeof *ins);
	struct dv umdraw = { 0 };
	size_t nins = 0;
	{
		double base2 = 0, xh2 = xh_base_of(ty, tlab, tot, chars, nsp, &base2);
		if (isnan(xh2)) { xh2 = 1.0; base2 = 0.0; }
		struct prep P;
		struct dres *dres;
		size_t ndres;
		if (!ins || prep_make(&P, tx, ty, te, tlab, tot, xh2, base2, chars, nsp, word_of, word_of[nsp ? nsp - 1 : 0] + 1)) { snprintf(err, errlen, "out of memory"); goto done; }
		unsigned char *used = calloc(P.nst + 1, 1);
		if (!used || find_dots(&P, &dres, &ndres, used)) { free(used); prep_free(&P); snprintf(err, errlen, "out of memory"); goto done; }
		for (size_t i = 0; i < ndres; i++) {
			const struct dres *r = &dres[i];
			if (r->status != 3) continue;
			double z1 = rng_z(&rd), z2 = rng_z(&rd), ua = rng_u(&rd), ub = rng_u(&rd);
			dpush(&ddraw, z1); dpush(&ddraw, z2); dpush(&ddraw, ua); dpush(&ddraw, ub);
			double gap = ref->dgap * (1 + z1 * 0.12), sz = ref->dsize * (1 + z2 * 0.15), a = -0.6 + 1.2 * ua;
			int before = ub < ref->dbefore;
			gap = gap < 0.12 ? 0.12 : gap > 1.4 ? 1.4 : gap;
			sz = sz < 0.05 ? 0.05 : sz > 0.45 ? 0.45 : sz;
			double cx = (r->x0 + r->x1) / 2 + ref->doff;
			if (cx > r->x1 + 0.3) cx = r->x1 + 0.3;
			if (cx < r->x0 - 0.3) cx = r->x0 - 0.3;
			double cy = r->yt + gap, dx = cos(a) * sz / 2, dy = sin(a) * sz / 2;
			size_t at = before ? P.st[r->a].a : P.st[r->b].b;
			ins[nins].idx = at; ins[nins].c = r->c;
			ins[nins].x[0] = (cx - dx) * xh2; ins[nins].x[1] = cx * xh2; ins[nins].x[2] = (cx + dx) * xh2;
			ins[nins].y[0] = base2 + (cy - dy) * xh2; ins[nins].y[1] = base2 + cy * xh2; ins[nins].y[2] = base2 + (cy + dy) * xh2;
			nins++;
			rep->dots++;
		}
		rep->dots_pooled = ref->dots_pooled ? rep->dots : 0;
		free(dres); free(used); prep_free(&P);
		/* the marks over umlauts (FR-006): after the base vowel's last stroke or before its first, as the person writes them */
		for (size_t k = 0; k < nsp; k++) {
			if (!umo[k]) continue;
			size_t f = (size_t)-1, l = 0;
			double x0 = INFINITY, x1 = -INFINITY, yt = -INFINITY;
			for (size_t i = 0; i < tot; i++)
				if (tlab[i] == (int)k) {
					if (f == (size_t)-1) f = i;
					l = i;
					if (tx[i] < x0) x0 = tx[i];
					if (tx[i] > x1) x1 = tx[i];
					if (ty[i] > yt) yt = ty[i];
				}
			if (f == (size_t)-1 || !ref->um_have) { rep->um_failed++; continue; }
			double z1 = rng_z(&rd), z2 = rng_z(&rd), ua = rng_u(&rd), ub2 = rng_u(&rd), ubf = rng_u(&rd), uf = rng_u(&rd);
			dpush(&umdraw, z1); dpush(&umdraw, z2); dpush(&umdraw, ua); dpush(&umdraw, ub2); dpush(&umdraw, ubf); dpush(&umdraw, uf);
			double qx0 = x0 / xh2, qx1 = x1 / xh2, qyt = (yt - base2) / xh2;
			double gap = ref->ugap * (1 + z1 * 0.12), sz = ref->usize * (1 + z2 * 0.15);
			gap = gap < 0.12 ? 0.12 : gap > 1.4 ? 1.4 : gap;
			sz = sz < 0.05 ? 0.05 : sz > 0.45 ? 0.45 : sz;
			double cx = (qx0 + qx1) / 2 + ref->uoff;
			if (cx > qx1 + 0.3) cx = qx1 + 0.3;
			if (cx < qx0 - 0.3) cx = qx0 - 0.3;
			double cy = qyt + gap;
			double sep = ref->usep * (qx1 - qx0);
			sep = sep < UM_SEP_MIN ? UM_SEP_MIN : sep > UM_SEP_MAX ? UM_SEP_MAX : sep;
			int before = ubf < ref->ubefore, nm = ref->upair ? 2 : 1;
			size_t at;
			if (before) { at = f; while (at > 0 && !te[at - 1]) at--; }
			else { at = l; while (at + 1 < tot && !te[at]) at++; at++; }
			for (int j = 0; j < nm; j++) {
				/* the pair's left mark first with the share UM_P_LEFT_FIRST */
				int side = nm == 1 ? 0 : (uf < UM_P_LEFT_FIRST ? j : 1 - j);
				double a = -0.6 + 1.2 * (side ? ub2 : ua);
				double mx = nm == 1 ? cx : cx + (side ? 0.5 : -0.5) * sep;
				double dx = cos(a) * sz / 2, dy = sin(a) * sz / 2;
				ins[nins].idx = at; ins[nins].c = (int)k;
				ins[nins].x[0] = (mx - dx) * xh2; ins[nins].x[1] = mx * xh2; ins[nins].x[2] = (mx + dx) * xh2;
				ins[nins].y[0] = base2 + (cy - dy) * xh2; ins[nins].y[1] = base2 + cy * xh2; ins[nins].y[2] = base2 + (cy + dy) * xh2;
				nins++;
			}
			rep->um_marks++;
		}
		rep->um_pooled = ref->um_pooled ? rep->um_marks : 0;
	}
	if (rep->um_failed) {
		/* a piece whose marks can't be restored is rejected (FR-006, FR-005) */
		rep->not_kept = 1;
		if (trace) fprintf(trace, "{\"not_kept\":1,\"all_rejected\":%d,\"inconsistent\":%d,\"um_failed\":%d}\n", rep->all_rejected, rep->inconsistent, rep->um_failed);
		snprintf(err, errlen, "not kept: the marks of %d umlaut(s) can't be restored", rep->um_failed);
		free(ins); free(umdraw.v); free(gdraw.v); free(ddraw.v);
		ret = 1;
		goto done;
	}
	/* in order of position, then character; at one position the dot of the lower character first */
	for (size_t i = 1; i < nins; i++) {
		__typeof__(ins[0]) v = ins[i];
		size_t j = i;
		while (j && (ins[j - 1].idx > v.idx || (ins[j - 1].idx == v.idx && ins[j - 1].c > v.c))) { ins[j] = ins[j - 1]; j--; }
		ins[j] = v;
	}
	size_t fn = tot + 3 * nins;
	out->x = malloc((fn + 1) * 4); out->y = malloc((fn + 1) * 4); out->end = malloc(fn + 1); out->ch = malloc((fn + 1) * sizeof(int));
	out->per = calloc(nch ? nch : 1, sizeof *out->per);
	double *fx = malloc((fn + 1) * sizeof *fx), *fy = malloc((fn + 1) * sizeof *fy);
	if (!out->x || !out->y || !out->end || !out->ch || !out->per || !fx || !fy) { free(fx); free(fy); free(ins); snprintf(err, errlen, "out of memory"); goto done; }
	{
		size_t q = 0, k = 0;
		for (size_t i = 0; i <= tot; i++) {
			while (k < nins && ins[k].idx == i) {
				for (int t = 0; t < 3; t++) {
					fx[q] = ins[k].x[t]; fy[q] = ins[k].y[t];
					out->end[q] = t == 2; out->ch[q] = (int)spidx[ins[k].c]; q++;
				}
				k++;
			}
			if (i == tot) break;
			fx[q] = tx[i]; fy[q] = ty[i]; out->end[q] = te[i]; out->ch[q] = (int)spidx[tlab[i]]; q++;
		}
		out->n = q;
		for (size_t i = 0; i < q; i++) { out->x[i] = (float)fx[i]; out->y[i] = (float)fy[i]; out->per[out->ch[i]]++; }
		out->nchars = nch;
		out->ok = q > 0;
	}
	rep->select_ms = now_ms() - t0;
	if (trace) {
		FILE *f = trace;
		fprintf(f, "{\"policy\":{\"keep_rejected\":%d,\"score_cut\":%.17g,\"read\":%d,\"read_cut\":%.17g},", POLICY.keep_rejected, POLICY.score_cut, hw_genread_on(), hw_genread_cut());
		fprintf(f, "\"nd\":%d,\"nchunks\":%zu,\"xh\":%.17g,\"base\":%.17g,\"plain\":%d,\"chunks\":[", nd, ntc, xh, base, rep->plain_frame);
		for (size_t c = 0; c < ntc; c++) {
			fprintf(f, "%s{\"first\":%d,\"last\":%d,\"chars\":[", c ? "," : "", dr[0].cfirst[c], dr[0].clast[c]);
			size_t m = 0;
			for (int i = dr[0].cfirst[c]; i < dr[0].clast[c]; i++) if (cps[i] != ' ') fprintf(f, "%s%u", m++ ? "," : "", chars[loc[i]]);
			fputs("],\"drafts\":[", f);
			for (int d = 0; d < nd; d++) {
				struct cand *a = &cd[(size_t)d * ntc + c];
				fprintf(f, "%s{\"n\":%zu,\"x\":", d ? "," : "", a->n);
				jfloats(f, a->x, a->n);
				fputs(",\"y\":", f); jfloats(f, a->y, a->n);
				fputs(",\"end\":[", f);
				for (size_t i = 0; i < a->n; i++) fprintf(f, "%s%d", i ? "," : "", a->end[i]);
				fputs("],\"k\":[", f);
				for (size_t i = 0; i < a->n; i++) fprintf(f, "%s%d", i ? "," : "", a->k[i]);
				fputs("],\"own\":", f); jnum(f, a->own);
				fputs(",\"xh\":", f); jnum(f, a->runaway ? NAN : a->xh);
				if (!a->runaway) {
					fputs(",\"cross\":", f); jnum(f, a->geo.cross);
					fputs(",\"longest\":", f); jnum(f, a->geo.longest);
					fputs(",\"hout\":", f); jnum(f, a->geo.hout);
					fprintf(f, ",\"rej\":%d", a->rej);
					if (a->rdone) fprintf(f, ",\"read\":[%d,%d],\"rej_read\":%d", a->rd.dist, a->rd.len, a->rrej);
				}
				if (a->scored) { fputs(",\"score\":", f); jnum(f, a->score); fprintf(f, ",\"nscored\":%d", a->nscored); }
				fputc('}', f);
			}
			fprintf(f, "],\"chosen\":%d}", chosen[c]);
		}
		fprintf(f, "],\"steady\":{\"pull\":%.17g,\"dsc0\":%.17g,\"dsc11\":%.17g,\"dsc12\":%.17g,\"f\":", POLICY.steady, (double)style->dsc[0], (double)style->dsc[11], (double)style->dsc[12]);
		jdoubles(f, sf, ntc);
		fputs(",\"d\":", f); jdoubles(f, sd, ntc);
		fputs("},\"wgaps\":", f); jdoubles(f, ref->wgaps, ref->nwg);
		fprintf(f, ",\"dots\":{\"gap\":%.17g,\"off\":%.17g,\"size\":%.17g,\"before\":%.17g,\"pooled\":%d}", ref->dgap, ref->doff, ref->dsize, ref->dbefore, ref->dots_pooled);
		fputs(",\"gap_draws\":", f); jdoubles(f, gdraw.v, gdraw.n);
		fputs(",\"dot_draws\":", f); jdoubles(f, ddraw.v, ddraw.n);
		fprintf(f, ",\"um\":{\"have\":%d,\"gap\":%.17g,\"off\":%.17g,\"size\":%.17g,\"sep\":%.17g,\"before\":%.17g,\"pair\":%d,\"pooled\":%d,\"n\":%zu}", ref->um_have, ref->ugap, ref->uoff, ref->usize, ref->usep, ref->ubefore, ref->upair, ref->um_pooled, ref->nums);
		fputs(",\"um_draws\":", f); jdoubles(f, umdraw.v, umdraw.n);
		/* the person's statistics as the choice used them (for the checks of the port) */
		fputs(",\"ref\":{\"letters\":[", f);
		for (size_t i = 0; i < ref->nlet; i++) {
			const struct letter *Lt = &ref->let[i];
			double sc[2], sd[2], h;
			hw_genq_pool_letter(pool, Lt->cp, sc, sd, &h);
			fprintf(f, "%s{\"cp\":%u,\"n\":%d,\"shape\":", i ? "," : "", Lt->cp, Lt->n);
			jdoubles(f, Lt->shape, (size_t)Lt->n * 2 * NP);
			fputs(",\"loo_c\":", f); jdoubles(f, Lt->loo_c, Lt->loo_c ? (size_t)Lt->n : 0);
			fputs(",\"loo_d\":", f); jdoubles(f, Lt->loo_d, Lt->loo_d ? (size_t)Lt->n : 0);
			fprintf(f, ",\"pool_c\":[%.17g,%.17g],\"pool_d\":[%.17g,%.17g]}", sc[0], sc[1], sd[0], sd[1]);
		}
		fputs("],\"heights\":{", f);
		for (size_t i = 0; i < ref->nh; i++) fprintf(f, "%s\"%u\":%.17g", i ? "," : "", ref->href[i].cp, ref->href[i].h);
		fputs("}}", f);
		fputs(",\"final\":{\"x\":", f); jfloats(f, out->x, out->n);
		fputs(",\"y\":", f); jfloats(f, out->y, out->n);
		fputs(",\"end\":[", f);
		for (size_t i = 0; i < out->n; i++) fprintf(f, "%s%d", i ? "," : "", out->end[i]);
		fputs("],\"ch\":[", f);
		for (size_t i = 0; i < out->n; i++) fprintf(f, "%s%d", i ? "," : "", out->ch[i]);
		fputs("]}}\n", f);
	}
	free(fx); free(fy); free(ins); free(gdraw.v); free(ddraw.v); free(umdraw.v);
	ret = 0;
done:
	if (ret) { free(out->x); free(out->y); free(out->end); free(out->ch); free(out->per); memset(out, 0, sizeof *out); }
	if (cd) {
		for (size_t i = 0; i < (size_t)nd * (dr ? dr[0].nchunks : 0); i++) free(cd[i].k);
	}
	if (ccp) for (size_t c = 0; c < (dr ? dr[0].nchunks : 0); c++) free(ccp[c]);
	free(cd); free(chosen); free(ccp); free(cnc);
	free(tx); free(ty); free(te); free(tlab); free(tl_); free(sf); free(sd);
	hw_gen_drafts_free(dr, (size_t)nd);
	free(cps); free(loc); free(spidx); free(chars); free(word_of); free(umo); free(tbase);
	return ret;
}
