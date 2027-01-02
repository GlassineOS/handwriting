// SPDX-License-Identifier: GPL-2.0-or-later
// The person's own ink put together into new text (ownink.h), and the repair of a sample's spans it and the
// generator's style need. Everything here works on copies in memory; the store is never written.
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "gen_int.h"
#include "ownink.h"

#define NP 24                   /* points a letter's shape is compared at */
#define NREF 40                 /* copies of a character the shape is compared with */
#define NOTHER 14               /* of another character */
#define MINREF 8
#define TOPN 60                 /* states a new run is joined to */
#define MAXCAND 250             /* new runs tried per letter */
#define HW_GAPMIN 0.9f          /* between words at least, x-heights: less reads as one word */
#define TALL 1.9                /* a tall character's height, x-heights */
#define TOL 0.02f               /* a recorded point is left out only when the line stays this close to it (x-heights) */

typedef float v4 __attribute__((vector_size(16)));

static int in(const char *set, uint32_t c) { return c && c < 128 && strchr(set, (int)c); }
static int is_dotted(uint32_t c) { return c == 'i' || c == 'j' || c == 0xe4 || c == 0xf6 || c == 0xfc || c == 0xc4 || c == 0xd6 || c == 0xdc; }
static int is_umlaut(uint32_t c) { return c == 0xe4 || c == 0xf6 || c == 0xfc || c == 0xc4 || c == 0xd6 || c == 0xdc; }
/* capitals, digits, letters with an ascender, ß, € and signs as tall as they are */
static int is_tall(uint32_t c)
{
	return (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || in("bdfhkl&%()/?!", c) || c == 0xdf || c == 0x20ac ||
	       c == 0xc4 || c == 0xd6 || c == 0xdc;
}
/* letters that may reach over the next one: a bar or a second stroke of their own */
static int is_multi(uint32_t c) { return in("tfkxTFEHKAXYIJijzqGBDPRMNWMy", c); }
static int is_punct(uint32_t c) { return in(".,:;'\"!?-", c); }
/* letters with a bar across, often written on into the next letter */
static int is_crossed(uint32_t c) { return in("tfTFHAE", c); }
/* letters that aren't themselves without their bar or dot */
static int is_marked(uint32_t c) { return is_crossed(c) || is_dotted(c); }

/* ---------------------------------------------------------------- the spans */

struct box { double x0, x1, y0, y1; };

struct sp { int *v; int n; };

static void grow_box(struct box *b, double x, double y)
{
	if (x < b->x0) b->x0 = x;
	if (x > b->x1) b->x1 = x;
	if (y < b->y0) b->y0 = y;
	if (y > b->y1) b->y1 = y;
}

/* the box of the strokes v[0..n) but `skip` (-1: none); 0 when there is no point */
static int box_of(const struct hw_sample *s, const int *v, int n, int skip, struct box *b)
{
	*b = (struct box){ INFINITY, -INFINITY, INFINITY, -INFINITY };
	for (int i = 0; i < n; i++) {
		if (v[i] == skip) continue;
		const struct hw_ink *k = &s->strokes[v[i]];
		for (size_t p = 0; p < k->n; p++) grow_box(b, k->x[p], k->y[p]);
	}
	return b->x1 >= b->x0;
}

static int sp_has(const struct sp *a, int q)
{
	for (int i = 0; i < a->n; i++) if (a->v[i] == q) return 1;
	return 0;
}

static void sp_del(struct sp *a, int q)
{
	for (int i = 0; i < a->n; i++)
		if (a->v[i] == q) {
			memmove(a->v + i, a->v + i + 1, (size_t)(a->n - i - 1) * sizeof *a->v);
			a->n--;
			return;
		}
}

/* the sample's x-height: the median height of its small letters with strokes of their own, else of all of them */
static double x_height(const struct hw_sample *s, const uint32_t *t, const struct sp *sp, size_t nc, const int *owners)
{
	double *h = malloc((nc ? nc : 1) * sizeof *h);
	if (!h) return 0;
	size_t n = 0;
	for (int pass = 0; pass < 2 && !n; pass++)
		for (size_t c = 0; c < nc; c++) {
			struct box b;
			if (!hw_gen_is_xlet(t[c]) || !box_of(s, sp[c].v, sp[c].n, -1, &b)) continue;
			int alone = 1;
			for (int i = 0; i < sp[c].n; i++) alone &= owners[sp[c].v[i]] == 1;
			if (alone || pass) h[n++] = b.y1 - b.y0;
		}
	double r = 0;
	if (n) {
		hw_gen_median(h, n);            /* (sorts) */
		r = h[n / 2];
	}
	free(h);
	return r;
}

/* The spans as lists (strokes out of range left out) and the count of characters, spaces not counted, each stroke
 * is of. 0, or -1. */
static int spans_read(const struct hw_sample *s, const uint32_t *t, size_t nc, struct sp **out, int **owners)
{
	struct sp *sp = calloc(nc ? nc : 1, sizeof *sp);
	int *own = calloc(s->nstrokes ? s->nstrokes : 1, sizeof *own), *pool = NULL;
	size_t tot = 0;
	for (size_t c = 0; c < nc; c++)
		if (s->spans[c]) for (int *q = s->spans[c]; *q >= 0; q++) tot++;
	/* room for every stroke once more in every list (a dot moves to its letter) */
	pool = malloc((nc ? nc : 1) * (s->nstrokes + tot + 1) * sizeof *pool);
	if (!sp || !own || !pool) { free(sp); free(own); free(pool); return -1; }
	for (size_t c = 0; c < nc; c++) {
		sp[c].v = pool + c * (s->nstrokes + tot + 1);
		if (!s->spans[c]) continue;
		for (int *q = s->spans[c]; *q >= 0; q++) {
			if ((size_t)*q >= s->nstrokes) continue;
			sp[c].v[sp[c].n++] = *q;
			if (t[c] != ' ') own[*q]++;
		}
	}
	*out = sp; *owners = own;
	return 0;
}

static void spans_drop(struct sp *sp, int *owners)
{
	if (sp) free(sp[0].v);
	free(sp);
	free(owners);
}

/* A copy of the sample's spans with strokes credited to a neighbouring letter given back and dots given to their
 * i, j or umlaut; nspans arrays, each ended with -1, in one block (free() the returned pointer). NULL when there
 * is nothing to work on (no x-height, spans not per character) or out of memory. */
int **hw_gen_fixed_spans(const struct hw_sample *s)
{
	size_t nc = strlen(s->text) + 1;
	uint32_t *t = malloc(nc * sizeof *t);
	struct sp *sp = NULL;
	int *owners = NULL, **res = NULL;
	size_t *I = NULL;
	double *bs = NULL;
	if (!t) return NULL;
	nc = hw_utf8_decode(s->text, t, nc);
	if (!nc || s->nspans != nc || !s->nstrokes || spans_read(s, t, nc, &sp, &owners)) goto out;
	double xh = x_height(s, t, sp, nc, owners);
	I = malloc(nc * sizeof *I);
	bs = malloc(nc * sizeof *bs);
	if (!(xh > 0) || !I || !bs) goto out;
	size_t ni = 0;
	for (size_t c = 0; c < nc; c++) if (t[c] != ' ' && sp[c].n) I[ni++] = c;
	for (size_t i = 0; i + 1 < ni; i++) {
		size_t a = I[i], b = I[i + 1];
		for (int u = 0; u < sp[a].n; u++) {
			int q = sp[a].v[u];
			if (!sp_has(&sp[b], q)) continue;
			struct box Q, ea, eb;
			if (!box_of(s, &q, 1, -1, &Q)) continue;
			int ha = box_of(s, sp[a].v, sp[a].n, q, &ea), hb = box_of(s, sp[b].v, sp[b].n, q, &eb);
			/* a letter left with a whole body of its own can give the shared stroke up */
			int wa = ha && (is_punct(t[a]) || ea.y1 - ea.y0 >= 0.6 * xh), wb = hb && (is_punct(t[b]) || eb.y1 - eb.y0 >= 0.6 * xh);
			if (wb && Q.x0 < eb.x0 + 0.1 * xh && !(is_multi(t[b]) && Q.x1 > eb.x0 + 0.35 * xh)) sp_del(&sp[b], q);
			else if (wa && !is_punct(t[b]) && Q.x0 > ea.x0 && !(is_multi(t[a]) && Q.x0 < ea.x1 + 0.15 * xh)) { sp_del(&sp[a], q); u--; }
		}
	}
	size_t nb = 0, ndot = 0;
	for (size_t i = 0; i < ni; i++) {
		struct box b;
		if (is_dotted(t[I[i]])) ndot++;
		if (hw_gen_is_xlet(t[I[i]]) && box_of(s, sp[I[i]].v, sp[I[i]].n, -1, &b)) bs[nb++] = b.y1;
	}
	if (ndot && nb) {
		hw_gen_median(bs, nb);
		double bl = bs[nb / 2];
		for (int q = 0; q < (int)s->nstrokes; q++) {
			struct box B;
			if (!box_of(s, &q, 1, -1, &B)) continue;
			/* an umlaut's two dots are often one dash, wider than a dot */
			int wide = B.x1 - B.x0 > 0.6 * xh;
			if (B.x1 - B.x0 > 1.5 * xh || B.y1 - B.y0 > 0.5 * xh || B.y1 > bl - 0.95 * xh) continue;
			size_t best = nc;
			double bd = INFINITY;
			for (size_t i = 0; i < ni; i++) {
				size_t k = I[i];
				struct box o;
				if (!(wide ? is_umlaut(t[k]) : is_dotted(t[k]))) continue;
				double d = box_of(s, sp[k].v, sp[k].n, q, &o) ? fabs((B.x0 + B.x1) / 2 - (o.x0 + o.x1) / 2) : 1e9;
				if (d < bd) { bd = d; best = k; }
			}
			if (best == nc || !(bd < 1.5 * xh)) continue;
			int nwho = 0, there = 0, quote = 0;
			for (size_t i = 0; i < ni; i++)
				if (sp_has(&sp[I[i]], q)) { nwho++; there |= I[i] == best; quote |= t[I[i]] == '\'' || t[I[i]] == '"'; }
			if ((nwho == 1 && there) || quote) continue;
			for (size_t i = 0; i < ni; i++)
				if (I[i] != best && sp[I[i]].n > 1) sp_del(&sp[I[i]], q);
			if (!sp_has(&sp[best], q)) {
				int j = sp[best].n++;
				while (j && sp[best].v[j - 1] > q) { sp[best].v[j] = sp[best].v[j - 1]; j--; }
				sp[best].v[j] = q;
			}
		}
	}
	size_t tot = 0;
	for (size_t c = 0; c < nc; c++) tot += (size_t)sp[c].n + 1;
	res = malloc(nc * sizeof *res + tot * sizeof **res);
	if (!res) goto out;
	int *p = (int *)(res + nc);
	for (size_t c = 0; c < nc; c++) {
		res[c] = p;
		memcpy(p, sp[c].v, (size_t)sp[c].n * sizeof *p);
		p += sp[c].n;
		*p++ = -1;
	}
out:
	spans_drop(sp, owners);
	free(t); free(I); free(bs);
	return res;
}

/* ---------------------------------------------------------------- the book */

struct stroke { size_t off; int n; };

struct letter {
	uint32_t cp;
	int smp;                        /* the sample; the letter before and after it are this one's neighbours */
	int sp, nsp;                    /* its strokes in spans[] */
	float x0, x1, y0, y1;           /* x-heights, y down from the baseline */
	float odd;                      /* < 0: not worked out */
	int used;                       /* times the current text used it */
	unsigned char has, tie, first, last;    /* has ink; written in one stroke with the one before */
	unsigned char bar;              /* a crossed letter: it has its bar, in a stroke of its own or a neighbour's; an umlaut: its marks */
};

struct pair { uint64_t key; int a, b; };        /* a letter and the next; -1 for a space or an end */

struct chr {
	uint32_t cp;
	int first, n;                   /* its letters in bychar[] */
	float med[3], dev[3];           /* width, height, bottom */
	int nst;                        /* the usual count of strokes */
	int nref;
	float *ref;                     /* nref shapes: 24 x, then 24 y */
	int *refid;
};

struct hw_ownink {
	float *px, *py;
	size_t np, cp_;
	struct stroke *st;
	size_t nst, cst;
	int *spans;
	size_t nsp, csp;
	struct letter *let;
	size_t nlet, clet;
	struct pair *pair;
	size_t npair, cpair;
	int *bychar;
	struct chr *chr;
	size_t nchr;
	float *gaps;
	size_t ngap, cgap;
	double *xhs;
	size_t nsmp, cxh;
	size_t nexact, gexact;          /* of these, from samples with exact spans (they are added first) */
	double xh;
	float space;
	uint64_t rng;
};

static int more(void *pp, size_t *cap, size_t need, size_t size)
{
	void **p = pp;
	if (need <= *cap) return 0;
	size_t c = *cap ? *cap : 64;
	while (c < need) c *= 2;
	void *q = realloc(*p, c * size);
	if (!q) return -1;
	*p = q; *cap = c;
	return 0;
}

struct hw_ownink *hw_ownink_new(void) { return calloc(1, sizeof(struct hw_ownink)); }

void hw_ownink_free(struct hw_ownink *b)
{
	if (!b) return;
	for (size_t i = 0; i < b->nchr; i++) { free(b->chr[i].ref); free(b->chr[i].refid); }
	free(b->px); free(b->py); free(b->st); free(b->spans); free(b->let); free(b->pair); free(b->bychar); free(b->chr);
	free(b->gaps); free(b->xhs); free(b);
}

size_t hw_ownink_samples(const struct hw_ownink *b) { return b->nsmp; }
double hw_ownink_xh(const struct hw_ownink *b) { return b->xh; }
float hw_ownink_space(const struct hw_ownink *b) { return b->space; }

static int cmpf(const void *a, const void *b) { float x = *(const float *)a, y = *(const float *)b; return (x > y) - (x < y); }

static uint64_t pkey(uint32_t a, uint32_t b) { return (uint64_t)a << 32 | b; }

static int add_pair(struct hw_ownink *b, uint32_t c0, uint32_t c1, int l0, int l1)
{
	if (more(&b->pair, &b->cpair, b->npair + 1, sizeof *b->pair)) return -1;
	b->pair[b->npair++] = (struct pair){ pkey(c0, c1), l0, l1 };
	return 0;
}

/* ---- the bar of a crossed letter. The pen often goes from the bar of a t straight into the next letter, and the
 * spans give that stroke to the next letter alone: the t looks like a bare stem, and the next letter carries a bar.
 * Two such letters are one piece of writing. */

/* the next stretch of the stroke at or after point *i that runs sideways, a quarter of an x-height long at least, in
 * the height a bar has over the line (top: the letter's height); its last point, -1 none */
static int sideways(const float *x, const float *y, int n, int *i, float top)
{
	float hi = fmaxf(1.9f, 0.85f * top);
	for (; *i < n - 1; ++*i) {
		int j = *i + 1;
		while (j < n && fabsf(y[j] - y[*i]) <= 0.4f * fabsf(x[j] - x[*i]) + 0.03f && y[j] < -0.3f && y[j] > -hi) j++;
		j--;
		if (j > *i && y[*i] < -0.3f && y[*i] > -hi && fabsf(x[j] - x[*i]) >= 0.25f) return j;
	}
	return -1;
}

static float point_seg(float px, float py, float ax, float ay, float bx, float by)
{
	float dx = bx - ax, dy = by - ay, l = dx * dx + dy * dy;
	float t = l > 0 ? fminf(1, fmaxf(0, ((px - ax) * dx + (py - ay) * dy) / l)) : 0;
	return hypotf(px - ax - t * dx, py - ay - t * dy);
}

static float cross3(float ax, float ay, float bx, float by, float cx, float cy) { return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax); }

/* the two line pieces cross or come within a tenth of an x-height of each other */
static int touch(float ax, float ay, float bx, float by, float px, float py, float qx, float qy)
{
	if (cross3(ax, ay, bx, by, px, py) * cross3(ax, ay, bx, by, qx, qy) < 0 &&
	    cross3(px, py, qx, qy, ax, ay) * cross3(px, py, qx, qy, bx, by) < 0) return 1;
	const float d = 0.12f;
	return point_seg(ax, ay, px, py, qx, qy) < d || point_seg(bx, by, px, py, qx, qy) < d ||
	       point_seg(px, py, ax, ay, bx, by) < d || point_seg(qx, qy, ax, ay, bx, by) < d;
}

static int own_bar(const struct hw_ownink *b, const struct stroke *st, const struct sp *L, float top)
{
	for (int i = 0; i < L->n; i++) {
		const struct stroke *S = &st[L->v[i]];
		int a = 0;
		if (sideways(b->px + S->off, b->py + S->off, S->n, &a, top) >= 0) return 1;
	}
	return 0;
}

/* the stroke q runs sideways across or from a stroke of the letter */
static int bars(const struct hw_ownink *b, const struct stroke *st, const struct sp *L, int q, float top)
{
	const float *x = b->px + st[q].off, *y = b->py + st[q].off;
	for (int i = 0, e; (e = sideways(x, y, st[q].n, &i, top)) >= 0; i = e)
		for (int k = 0; k < L->n; k++) {
			const struct stroke *S = &st[L->v[k]];
			const float *u = b->px + S->off, *v = b->py + S->off;
			for (int a = i; a < e; a++)
				for (int p = 0; p + 1 < S->n; p++)
					if (touch(x[a], y[a], x[a + 1], y[a + 1], u[p], v[p], u[p + 1], v[p + 1])) return 1;
		}
	return 0;
}

static void sp_add(struct sp *a, int q)
{
	if (sp_has(a, q)) return;
	int j = a->n++;
	while (j && a->v[j - 1] > q) { a->v[j] = a->v[j - 1]; j--; }
	a->v[j] = q;
}

/* the stroke is a bar and nothing more: wide and flat */
static int only_bar(const struct hw_ownink *b, const struct stroke *S)
{
	struct box r = { INFINITY, -INFINITY, INFINITY, -INFINITY };
	for (int p = 0; p < S->n; p++) grow_box(&r, b->px[S->off + (size_t)p], b->py[S->off + (size_t)p]);
	return r.y1 - r.y0 < 0.45;
}

/* the umlaut has its marks: a stroke of its own well above another one */
static int has_marks(const struct hw_ownink *b, const struct stroke *st, const struct sp *L)
{
	float top = INFINITY, lo[2] = { INFINITY, -INFINITY };
	for (int i = 0; i < L->n; i++) {
		const struct stroke *S = &st[L->v[i]];
		float a = INFINITY, z = -INFINITY;
		for (int p = 0; p < S->n; p++) { a = fminf(a, b->py[S->off + (size_t)p]); z = fmaxf(z, b->py[S->off + (size_t)p]); }
		if (!S->n) continue;
		if (z < lo[0]) lo[0] = z;
		if (z > lo[1]) { lo[1] = z; top = a; }
	}
	/* (the lowest stroke is the letter: it stands on the line, and the mark ends above its upper third) */
	return lo[1] > -0.4f && lo[1] - top > 0.5f && lo[0] < lo[1] && lo[0] < top + 0.33f * (lo[1] - top) && lo[0] < -0.75f;
}

/* has[k]: the crossed letter k has its bar. One in a stroke that goes on into a neighbour is made its stroke too (and of
 * the letter between them), which ties them; one that is a stroke of its own credited to a neighbour is given back, and
 * a neighbour left with nothing is no letter to write with. st: the sample's strokes in b */
static void find_bars(const struct hw_ownink *b, const struct stroke *st, const uint32_t *t, struct sp *sp, size_t nc, int *owners, unsigned char *has)
{
	static const int at[] = { 1, -1, 2 };
	for (size_t k = 0; k < nc; k++) {
		if (!is_crossed(t[k]) || !sp[k].n) continue;
		float top = 0;
		for (int i = 0; i < sp[k].n; i++)
			for (int p = 0; p < st[sp[k].v[i]].n; p++) top = fmaxf(top, -b->py[st[sp[k].v[i]].off + (size_t)p]);
		has[k] = (unsigned char)own_bar(b, st, &sp[k], top);
		for (int d = 0; d < 3 && !has[k]; d++) {
			long j = (long)k + at[d];
			if (j < 0 || j >= (long)nc || t[j] == ' ' || (at[d] == 2 && t[k + 1] == ' ')) continue;
			for (int i = 0; i < sp[j].n && !has[k]; i++) {
				int q = sp[j].v[i];
				if (sp_has(&sp[k], q) || !bars(b, st, &sp[k], q, top)) continue;
				has[k] = 1;
				sp_add(&sp[k], q);
				if (only_bar(b, &st[q])) {
					for (size_t c = 0; c < nc; c++) if (c != k) sp_del(&sp[c], q);
					owners[q] = 1;
					break;
				}
				owners[q]++;
				if (at[d] == 2 && !sp_has(&sp[k + 1], q)) { sp_add(&sp[k + 1], q); owners[q]++; }
			}
		}
	}
}

int hw_ownink_add(struct hw_ownink *b, const struct hw_sample *s)
{
	size_t nc = strlen(s->text) + 1;
	uint32_t *t = malloc(nc * sizeof *t);
	struct sp *sp = NULL;
	int *owners = NULL, ret = -1;
	double *fx = NULL, *fy = NULL, *tmp = NULL;
	unsigned char *bar = NULL;
	struct hw_sample c = *s;
	if (!t) return -1;
	nc = hw_utf8_decode(s->text, t, nc);
	ret = 0;
	if (!nc || s->nspans != nc || !s->nstrokes) goto out;
	int **fixed = hw_gen_fixed_spans(s);
	if (!fixed && nc > 1) goto out;
	if (fixed) c.spans = fixed;
	ret = -1;
	if (spans_read(&c, t, nc, &sp, &owners)) goto out;
	double xh = x_height(&c, t, sp, nc, owners);
	fx = malloc(nc * sizeof *fx);
	fy = malloc(nc * sizeof *fy);
	tmp = malloc((nc * nc / 2 + nc + 1) * sizeof *tmp);
	if (!fx || !fy || !tmp) goto out;
	/* the line written on: a robust straight line through the feet of the small letters */
	size_t nf = 0;
	for (size_t k = 0; k < nc; k++) {
		struct box bx;
		if (!hw_gen_is_xlet(t[k]) || !box_of(&c, sp[k].v, sp[k].n, -1, &bx)) continue;
		int alone = 1;
		for (int i = 0; i < sp[k].n; i++) alone &= owners[sp[k].v[i]] == 1;
		if (alone) { fx[nf] = (bx.x0 + bx.x1) / 2; fy[nf] = bx.y1; nf++; }
	}
	ret = 0;
	double slope = 0, m;
	/* a tall character written by itself, in a sample nothing read: it stands on the line, and its height gives the
	 * size. (Of a sign as rare as € there may be no other copy) */
	struct box only;
	if (nc == 1 && strcmp(s->spans_source, "exact") && is_tall(t[0]) && box_of(&c, sp[0].v, sp[0].n, -1, &only) && only.y1 > only.y0) {
		xh = (only.y1 - only.y0) / TALL;
		fx[0] = 0; fy[0] = only.y1; nf = 1;
	}
	if (!(xh > 0) || !nf) goto out;
	if (nf >= 5) {
		size_t nz = 0;
		for (size_t i = 0; i < nf; i++)
			for (size_t j = i + 1; j < nf; j++)
				if (fabs(fx[j] - fx[i]) > 2 * xh) tmp[nz++] = (fy[j] - fy[i]) / (fx[j] - fx[i]);
		if (nz) { hw_gen_median(tmp, nz); slope = tmp[nz / 2]; }
	}
	for (size_t i = 0; i < nf; i++) tmp[i] = fy[i] - slope * fx[i];
	m = hw_gen_median(tmp, nf);

	ret = -1;
	size_t st0 = b->nst;
	if (more(&b->st, &b->cst, b->nst + s->nstrokes, sizeof *b->st)) goto out;
	for (size_t q = 0; q < s->nstrokes; q++) {
		const struct hw_ink *k = &s->strokes[q];
		size_t cap = b->cp_;
		if (more(&b->px, &cap, b->np + k->n, sizeof *b->px) || more(&b->py, &b->cp_, b->np + k->n, sizeof *b->py)) goto out;
		b->st[b->nst++] = (struct stroke){ b->np, (int)k->n };
		for (size_t p = 0; p < k->n; p++, b->np++) {
			b->px[b->np] = (float)(k->x[p] / xh);
			b->py[b->np] = (float)((k->y[p] - m - slope * k->x[p]) / xh);
		}
	}
	bar = calloc(nc, 1);
	if (!bar) goto out;
	find_bars(b, b->st + st0, t, sp, nc, owners, bar);
	for (size_t k = 0; k < nc; k++) if (is_umlaut(t[k])) bar[k] = (unsigned char)has_marks(b, b->st + st0, &sp[k]);
	size_t l0 = b->nlet;
	int checked = !strcmp(s->spans_source, "exact");
	if (more(&b->let, &b->clet, b->nlet + nc, sizeof *b->let)) goto out;
	for (size_t k = 0; k < nc; k++) {
		struct letter *L = &b->let[b->nlet++];
		memset(L, 0, sizeof *L);
		L->cp = t[k];
		L->smp = (int)b->nsmp;
		L->first = !k;
		L->last = k + 1 == nc;
		L->odd = -1;
		L->bar = bar[k];
		L->sp = (int)b->nsp;
		if (more(&b->spans, &b->csp, b->nsp + (size_t)sp[k].n, sizeof *b->spans)) goto out;
		for (int i = 0; i < sp[k].n; i++) {
			b->spans[b->nsp++] = (int)st0 + sp[k].v[i];
			if (k && sp_has(&sp[k - 1], sp[k].v[i])) L->tie = 1;
		}
		L->nsp = sp[k].n;
		if (t[k] == ' ' || !sp[k].n) continue;
		/* the box: of the strokes that are this letter's alone, else of all */
		struct box bx = { INFINITY, -INFINITY, INFINITY, -INFINITY };
		for (int own = 1; own >= 0 && !(bx.x1 >= bx.x0); own--)
			for (int i = 0; i < sp[k].n; i++) {
				if (own && owners[sp[k].v[i]] != 1) continue;
				const struct stroke *S = &b->st[st0 + (size_t)sp[k].v[i]];
				for (int p = 0; p < S->n; p++) grow_box(&bx, b->px[S->off + (size_t)p], b->py[S->off + (size_t)p]);
			}
		/* an umlaut without its marks is another letter, one without a body none */
		if (is_umlaut(t[k]) && !bar[k]) continue;
		/* a cut nobody checked: a tall character that isn't tall is a piece of one */
		if (!checked && is_tall(t[k]) && !(bx.y1 - bx.y0 >= 0.9 && bx.y1 > -0.5)) continue;
		if (bx.x1 >= bx.x0) { L->has = 1; L->x0 = (float)bx.x0; L->x1 = (float)bx.x1; L->y0 = (float)bx.y0; L->y1 = (float)bx.y1; }
	}
	for (size_t k = 0; k <= nc; k++) {
		uint32_t c0 = k ? t[k - 1] : ' ', c1 = k < nc ? t[k] : ' ';
		if (c0 == ' ' && c1 == ' ') continue;
		if (add_pair(b, c0, c1, c0 != ' ' ? (int)(l0 + k - 1) : -1, c1 != ' ' ? (int)(l0 + k) : -1)) goto out;
	}
	for (size_t k = 1; k + 1 < nc; k++) {
		const struct letter *x = &b->let[l0 + k - 1], *y = &b->let[l0 + k + 1];
		if (t[k] != ' ' || !x->has || !y->has) continue;
		float gap = y->x0 - x->x1;
		if (!(gap > 0.3f && gap < 4)) continue;
		if (more(&b->gaps, &b->cgap, b->ngap + 1, sizeof *b->gaps)) goto out;
		b->gaps[b->ngap++] = gap;
	}
	if (more(&b->xhs, &b->cxh, b->nsmp + 1, sizeof *b->xhs)) goto out;
	b->xhs[b->nsmp++] = xh;
	if (!strcmp(s->spans_source, "exact") && b->nexact + 1 == b->nsmp) { b->nexact = b->nsmp; b->gexact = b->ngap; }
	ret = 1;
out:
	spans_drop(sp, owners);
	if (c.spans != s->spans) free(c.spans);
	free(t); free(fx); free(fy); free(tmp); free(bar);
	return ret;
}

/* ---- the shape of a letter: how much it looks like the person's other copies of it and not like another letter */

/* NP points evenly along the letter's strokes, x about their mean: d[0..NP) x, d[NP..2 NP) y. 0: no point */
static int shape_of(const struct hw_ownink *b, const struct letter *L, float *d)
{
	size_t n = 0;
	for (int i = 0; i < L->nsp; i++) n += (size_t)b->st[b->spans[L->sp + i]].n;
	if (!n) return 0;
	float *x = malloc(n * 3 * sizeof *x), *y = x + n, *len = x + 2 * n;
	if (!x) return 0;
	size_t m = 0;
	for (int i = 0; i < L->nsp; i++) {
		const struct stroke *S = &b->st[b->spans[L->sp + i]];
		for (int p = 0; p < S->n; p++, m++) {
			x[m] = b->px[S->off + (size_t)p];
			y[m] = b->py[S->off + (size_t)p];
			len[m] = m ? len[m - 1] + hypotf(x[m] - x[m - 1], y[m] - y[m - 1]) : 0;
		}
	}
	float T = len[n - 1], mean = 0;
	size_t i = 0;
	for (int k = 0; k < NP; k++) {
		float t = T * (float)k / (NP - 1);
		while (i + 2 < n && len[i + 1] < t) i++;
		size_t j = i + 1 < n ? i + 1 : i;
		float seg = len[j] - len[i], f = seg > 0 ? (t - len[i]) / seg : 0;
		d[k] = x[i] + f * (x[j] - x[i]);
		d[NP + k] = y[i] + f * (y[j] - y[i]);
		mean += d[k];
	}
	for (int k = 0; k < NP; k++) d[k] -= mean / NP;
	free(x);
	return 1;
}

/* the mean distance of the two shapes' points */
static float shape_dist(const float *restrict a, const float *restrict c)
{
	float d[NP];
	for (int i = 0; i < NP; i += 4) {
		v4 ax, ay, cx, cy;
		memcpy(&ax, a + i, 16); memcpy(&ay, a + NP + i, 16);
		memcpy(&cx, c + i, 16); memcpy(&cy, c + NP + i, 16);
		v4 dx = ax - cx, dy = ay - cy, q = dx * dx + dy * dy;
		for (int l = 0; l < 4; l++) d[i + l] = __builtin_sqrtf(q[l]);
	}
	float s = 0;
	for (int i = 0; i < NP; i++) s += d[i];
	return s / NP;
}

static struct chr *chr_of(const struct hw_ownink *b, uint32_t cp)
{
	size_t lo = 0, hi = b->nchr;
	while (lo < hi) {
		size_t m = (lo + hi) / 2;
		if (b->chr[m].cp < cp) lo = m + 1;
		else hi = m;
	}
	return lo < b->nchr && b->chr[lo].cp == cp ? &b->chr[lo] : NULL;
}

int hw_ownink_has(const struct hw_ownink *b, uint32_t cp) { return chr_of(b, cp) != NULL; }
size_t hw_ownink_nchars(const struct hw_ownink *b) { return b->nchr; }
uint32_t hw_ownink_char(const struct hw_ownink *b, size_t i) { return b->chr[i].cp; }

/* characters that are one shape in two sizes or ways */
static int alike(uint32_t a, uint32_t c)
{
	static const char *const same[] = { "cC", "oO0", "sS", "vV", "wW", "xX", "zZ", "lI1|", "pP", "kK", "uU", "yY", ".,'", "jJ", "iI" };
	for (size_t i = 0; i < sizeof same / sizeof *same; i++)
		if (in(same[i], a) && in(same[i], c)) return 1;
	return 0;
}

/* 0 (it looks like itself) to 4 (it looks like another character) */
static float unlike(const struct hw_ownink *b, int id)
{
	const struct letter *L = &b->let[id];
	const struct chr *C = chr_of(b, L->cp);
	float d[2 * NP];
	if (!C || C->nref < MINREF || !shape_of(b, L, d)) return 0;
	float own[3] = { 1e9f, 1e9f, 1e9f };
	for (int i = 0; i < C->nref; i++) {
		if (C->refid[i] == id) continue;
		float v = shape_dist(d, C->ref + i * 2 * NP);
		if (v < own[0]) { own[2] = own[1]; own[1] = own[0]; own[0] = v; }
		else if (v < own[1]) { own[2] = own[1]; own[1] = v; }
		else if (v < own[2]) own[2] = v;
	}
	float other = 9;
	for (size_t o = 0; o < b->nchr; o++) {
		const struct chr *O = &b->chr[o];
		if (O->cp == L->cp || O->nref < MINREF || alike(O->cp, L->cp)) continue;
		float m0 = 1e9f, m1 = 1e9f;
		for (int i = 0; i < O->nref && i < NOTHER; i++) {
			float v = shape_dist(d, O->ref + i * 2 * NP);
			if (v < m0) { m1 = m0; m0 = v; }
			else if (v < m1) m1 = v;
		}
		if (m1 < other) other = m1;
	}
	float r = 4 * fmaxf(0, own[2] / fmaxf(other, 1e-6f) - 1.1f);
	return fminf(4, r);
}

/* splitmix64 */
static uint64_t rnd(uint64_t *s)
{
	uint64_t z = (*s += 0x9e3779b97f4a7c15ull);
	z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ull;
	z = (z ^ (z >> 27)) * 0x94d049bb133111ebull;
	return z ^ (z >> 31);
}
static float rndf(uint64_t *s) { return (float)(rnd(s) >> 40) * (1.f / 16777216.f); }

static int cmp_pair(const void *a, const void *c)
{
	const struct pair *x = a, *y = c;
	if (x->key != y->key) return x->key < y->key ? -1 : 1;
	if (x->a != y->a) return x->a < y->a ? -1 : 1;
	return (x->b > y->b) - (x->b < y->b);
}

/* the order of bychar: by character, then as added */
static int cmp_char(const void *a, const void *c, void *arg)
{
	const struct letter *sort_let = arg;
	int i = *(const int *)a, j = *(const int *)c;
	if (sort_let[i].cp != sort_let[j].cp) return sort_let[i].cp < sort_let[j].cp ? -1 : 1;
	return (i > j) - (i < j);
}

int hw_ownink_finish(struct hw_ownink *b)
{
	if (b->npair) qsort(b->pair, b->npair, sizeof *b->pair, cmp_pair);
	/* the size and the spaces are those of the samples with exact spans, when there are enough: others may have been
	 * written in another setting, and more of them must not change how large the text is */
	if (b->nexact >= HW_OWNINK_MIN) b->ngap = b->gexact;
	if (b->nsmp) {
		size_t n = b->nexact >= HW_OWNINK_MIN ? b->nexact : b->nsmp;
		double *v = malloc(n * sizeof *v);
		if (!v) return -1;
		memcpy(v, b->xhs, n * sizeof *v);
		b->xh = hw_gen_median(v, n);
		free(v);
	}
	/* the gaps: the middle half */
	if (b->ngap) {
		qsort(b->gaps, b->ngap, sizeof *b->gaps, cmpf);
		size_t a = b->ngap / 4, z = 3 * b->ngap / 4;
		if (z > a) { memmove(b->gaps, b->gaps + a, (z - a) * sizeof *b->gaps); b->ngap = z - a; }
		b->space = fminf(fmaxf(b->gaps[b->ngap / 2], HW_GAPMIN), 2.2f);
	} else b->space = 1.2f;
	/* a sample without exact spans whose x-height is far from the others' had it measured on the wrong strokes */
	if (b->nsmp > b->nexact) {
		size_t n = b->nsmp - b->nexact;
		double *v = malloc(n * sizeof *v);
		if (!v) return -1;
		memcpy(v, b->xhs + b->nexact, n * sizeof *v);
		double m = hw_gen_median(v, n);
		free(v);
		for (size_t i = 0; i < b->nlet; i++) {
			double h = b->xhs[b->let[i].smp];
			if ((size_t)b->let[i].smp >= b->nexact && (h < 0.6 * m || h > 1.6 * m)) b->let[i].has = 0;
		}
	}
	/* per character: the letters with ink, their medians and deviations */
	b->bychar = malloc((b->nlet + 1) * sizeof *b->bychar);
	b->chr = calloc(b->nlet + 1, sizeof *b->chr);
	double *v = malloc((b->nlet + 1) * sizeof *v);
	if (!b->bychar || !b->chr || !v) { free(v); return -1; }
	size_t n = 0;
	for (size_t i = 0; i < b->nlet; i++) if (b->let[i].has) b->bychar[n++] = (int)i;
	qsort_r(b->bychar, n, sizeof *b->bychar, cmp_char, b->let);
	for (size_t i = 0, j; i < n; i = j) {
		uint32_t cp = b->let[b->bychar[i]].cp;
		for (j = i; j < n && b->let[b->bychar[j]].cp == cp; j++) ;
		struct chr *C = &b->chr[b->nchr++];
		C->cp = cp; C->first = (int)i; C->n = (int)(j - i);
		for (int q = 0; q < 3; q++) {
			for (size_t k = i; k < j; k++) {
				const struct letter *L = &b->let[b->bychar[k]];
				v[k - i] = q == 0 ? L->x1 - L->x0 : q == 1 ? L->y1 - L->y0 : L->y1;
			}
			C->med[q] = (float)hw_gen_median(v, j - i);
			for (size_t k = 0; k < j - i; k++) v[k] = fabs(v[k] - C->med[q]);
			C->dev[q] = fmaxf(0.12f, (float)hw_gen_median(v, j - i));
		}
		for (size_t k = i; k < j; k++) v[k - i] = b->let[b->bychar[k]].nsp;
		hw_gen_median(v, j - i);
		for (size_t k = 0, e, best = 0; k < j - i; k = e) {
			for (e = k; e < j - i && v[e] == v[k]; e++) ;
			if (!k || e - k > best) { best = e - k; C->nst = (int)v[k]; }
		}
		C->ref = malloc((size_t)NREF * 2 * NP * sizeof *C->ref);
		C->refid = malloc(NREF * sizeof *C->refid);
		if (!C->ref || !C->refid) { free(v); return -1; }
	}
	free(v);
	/* the copies the shapes are compared with: up to NREF of each character, drawn at random, always the same */
	int *ord = malloc((n + 1) * sizeof *ord);
	if (!ord) return -1;
	memcpy(ord, b->bychar, n * sizeof *ord);
	uint64_t r = 1;
	for (size_t i = n; i > 1; i--) {
		size_t j = rnd(&r) % i;
		int t = ord[i - 1]; ord[i - 1] = ord[j]; ord[j] = t;
	}
	for (size_t i = 0; i < n; i++) {
		struct chr *C = chr_of(b, b->let[ord[i]].cp);
		if (C->nref < NREF && shape_of(b, &b->let[ord[i]], C->ref + C->nref * 2 * NP)) C->refid[C->nref++] = ord[i];
	}
	free(ord);
	return 0;
}

/* ---------------------------------------------------------------- writing */

void hw_ownink_start(struct hw_ownink *b, uint64_t seed)
{
	b->rng = seed;
	for (size_t i = 0; i < b->nlet; i++) b->let[i].used = 0;
}

float hw_ownink_gap(struct hw_ownink *b)
{
	if (!b->ngap) return b->space;
	return fminf(fmaxf(b->gaps[rnd(&b->rng) % b->ngap], HW_GAPMIN), 2.2f);
}

void hw_ownink_use(struct hw_ownink *b, const struct hw_ownink_word *w)
{
	for (int i = 0; i < w->nlet; i++) b->let[w->let[i]].used++;
}

void hw_ownink_word_free(struct hw_ownink_word *w)
{
	free(w->x); free(w->y); free(w->end); free(w->ch);
	memset(w, 0, sizeof *w);
}

/* the letter after this one in its sample, -1 none; is it written in one stroke with this one */
static int after(const struct hw_ownink *b, int id) { return b->let[id].last ? -1 : id + 1; }
static int tied_on(const struct hw_ownink *b, int id) { int n = after(b, id); return n >= 0 && b->let[n].tie; }

/* how unusual a letter is for the person: a wrong cut or a slip */
static float odd(struct hw_ownink *b, int id)
{
	struct letter *L = &b->let[id];
	if (L->odd >= 0) return L->odd;
	const struct chr *C = chr_of(b, L->cp);
	float v[3] = { L->x1 - L->x0, L->y1 - L->y0, L->y1 }, o = 0;
	for (int q = 0; q < 3; q++) o += fmaxf(0, fabsf(v[q] - C->med[q]) / C->dev[q] - 2.5f);
	float r = 0.5f * o;
	int miss = is_umlaut(L->cp) ? 0 : is_crossed(L->cp) ? !L->bar : L->nsp < C->nst;
	if (L->tie || tied_on(b, id)) r += 0.8f * miss;
	else {
		r += (is_marked(L->cp) ? 2.5f : 0.8f) * miss + 0.8f * (L->nsp > C->nst + is_marked(L->cp));
		r += unlike(b, id);
	}
	return L->odd = r;
}

/* the cost of drawing a letter */
static float draw_cost(struct hw_ownink *b, int id) { return odd(b, id) + HW_OWNINK_AGAIN * (float)b->let[id].used; }

static void pairs_of(const struct hw_ownink *b, uint32_t c0, uint32_t c1, size_t *first, size_t *n)
{
	uint64_t key = pkey(c0, c1);
	size_t lo = 0, hi = b->npair;
	while (lo < hi) {
		size_t m = (lo + hi) / 2;
		if (b->pair[m].key < key) lo = m + 1;
		else hi = m;
	}
	*first = lo;
	for (hi = lo; hi < b->npair && b->pair[hi].key == key; hi++) ;
	*n = hi - lo;
}

/* a state: the chain so far ends in the letter `id`, drawn as the word's next character */
enum { RUN_ON, RUN_NEW, RUN_LONE };
struct state { float cost; int id, back, how, seq; };
struct states { struct state *v; size_t n, cap; };

static int push(struct states *s, float cost, int id, int back, int how)
{
	if (more(&s->v, &s->cap, s->n + 1, sizeof *s->v)) return -1;
	s->v[s->n] = (struct state){ cost, id, back, how, (int)s->n };
	s->n++;
	return 0;
}

/* a state for the letter `id` of this column, or a cheaper way to it; map: id -> index + 1 */
static int put(struct states *s, size_t col, int *map, float cost, int id, int back, int how)
{
	if (map[id] > (int)col) {
		struct state *e = &s->v[map[id] - 1];
		if (cost < e->cost) { e->cost = cost; e->back = back; e->how = how; }
		return 0;
	}
	if (push(s, cost, id, back, how)) return -1;
	map[id] = (int)s->n;
	return 0;
}

static int cmp_state(const void *a, const void *c)
{
	const struct state *x = a, *y = c;
	if (x->cost != y->cost) return x->cost < y->cost ? -1 : 1;
	return x->seq - y->seq;
}

/* the states a new run may be joined to (the best TOPN whose last letter isn't written on into the next): what
 * the seam is judged by, in arrays the compiler can take four at a time */
struct seam { int n, at[TOPN]; float cost[TOPN], h[TOPN], y[TOPN], w[TOPN]; };

static v4 vabs(v4 a)
{
	typedef int i4 __attribute__((vector_size(16)));
	return (v4)((i4)a & (i4){ 0x7fffffff, 0x7fffffff, 0x7fffffff, 0x7fffffff });
}

/* the cheapest of them to go on with the letter l (the run's own copy of the shared letter) */
static int seam_best(const struct seam *s, const struct letter *l, float *cost)
{
	float h = l->y1 - l->y0, y = l->y1, w = l->x1 - l->x0, c[TOPN];
	v4 vh = { h, h, h, h }, vy = { y, y, y, y }, vw = { w, w, w, w };
	for (int i = 0; i < s->n; i += 4) {
		v4 a, bh, by, bw;
		memcpy(&a, s->cost + i, 16); memcpy(&bh, s->h + i, 16);
		memcpy(&by, s->y + i, 16); memcpy(&bw, s->w + i, 16);
		v4 r = a + 2.2f * vabs(bh - vh) + 2.2f * vabs(by - vy) + 1.2f * vabs(bw - vw);
		memcpy(c + i, &r, 16);
	}
	int best = -1;
	float m = INFINITY;
	for (int i = 0; i < s->n; i++)
		if (c[i] < m) { m = c[i]; best = i; }
	*cost = m;
	return best < 0 ? -1 : s->at[best];
}

static int word_point(struct hw_ownink_word *w, float x, float y, int end, int ch)
{
	if (w->n == w->cap) {
		size_t c = w->cap ? w->cap * 2 : 256;
		float *a = realloc(w->x, c * sizeof *a);
		if (!a) return -1;
		w->x = a;
		a = realloc(w->y, c * sizeof *a);
		if (!a) return -1;
		w->y = a;
		unsigned char *e = realloc(w->end, c);
		if (!e) return -1;
		w->end = e;
		int *k = realloc(w->ch, c * sizeof *k);
		if (!k) return -1;
		w->ch = k;
		w->cap = c;
	}
	w->x[w->n] = x; w->y[w->n] = y; w->end[w->n] = (unsigned char)end; w->ch[w->n] = ch;
	w->n++;
	return 0;
}

/* a stroke at dx, its points as recorded but no more of them than its shape needs, and no two farther apart than
 * the generator's spacing (a consumer draws at a point every 5 ms); y turned up */
static int word_stroke(struct hw_ownink_word *w, const float *x, const float *y, int n, float dx, int ch, float step)
{
	if (!n) return 0;
	int a = 0;
	if (word_point(w, x[0] + dx, -y[0], n == 1, ch)) return -1;
	while (a < n - 1) {
		/* the farthest point the straight line from a may go to */
		int e = a + 1;
		for (int i = a + 2; i < n; i++) {
			float cx = x[i] - x[a], cy = y[i] - y[a], len = hypotf(cx, cy);
			if (len > step) break;
			int near = 1;
			for (int p = a + 1; p < i && near; p++) {
				float ux = x[p] - x[a], uy = y[p] - y[a];
				float t = len > 0 ? fminf(1, fmaxf(0, (ux * cx + uy * cy) / (len * len))) : 0;
				near = hypotf(ux - t * cx, uy - t * cy) <= TOL;
			}
			if (!near) break;
			e = i;
		}
		float len = hypotf(x[e] - x[a], y[e] - y[a]);
		int m = len > step ? (int)ceilf(len / step) : 1;
		for (int j = 1; j <= m; j++) {
			float f = (float)j / (float)m;
			if (word_point(w, j == m ? x[e] + dx : x[a] + f * (x[e] - x[a]) + dx,
				       j == m ? -y[e] : -(y[a] + f * (y[e] - y[a])), e == n - 1 && j == m, ch)) return -1;
		}
		a = e;
	}
	return 0;
}

int hw_ownink_word(struct hw_ownink *b, const uint32_t *cp, size_t len, struct hw_ownink_word *w)
{
	w->n = 0; w->nlet = 0; w->runs = 1; w->lone = 0; w->xmax = 0;
	if (!len || len > HW_OWNINK_WORD) return HW_OWNINK_CANT;
	for (size_t i = 0; i < len; i++)
		if (cp[i] == ' ' || !chr_of(b, cp[i])) return HW_OWNINK_CANT;
	const float step = 0.2f;
	struct states S = { 0 };
	int ret = HW_OWNINK_MEM, *map = calloc(b->nlet + 1, sizeof *map), *cand = NULL, *done = NULL;
	size_t ccand = 0;
	if (!map) goto out;
	size_t first, np, col = 0;

	/* the first letter: where a sample has it at a word's start */
	pairs_of(b, ' ', cp[0], &first, &np);
	for (size_t i = first; i < first + np; i++) {
		int l = b->pair[i].b;
		if (b->let[l].has && put(&S, col, map, draw_cost(b, l) + 0.6f * rndf(&b->rng), l, -1, RUN_ON)) goto out;
	}
	if (!S.n) {
		const struct chr *C = chr_of(b, cp[0]);
		for (int i = C->first; i < C->first + C->n; i++) {
			int l = b->bychar[i], n = after(b, l);
			if (b->let[l].tie || (tied_on(b, l) && (len < 2 || b->let[n].cp != cp[1]))) continue;
			if (put(&S, col, map, 3 + draw_cost(b, l) + 0.6f * rndf(&b->rng), l, -1, RUN_ON)) goto out;
		}
	}
	ret = HW_OWNINK_CANT;
	if (!S.n) goto out;

	int end = -1;
	float endcost = INFINITY;
	for (size_t j = 0; j < len; j++) {
		int last = j + 1 == len;
		size_t a = col, z = S.n;
		/* the best states of this letter, for new runs */
		struct state *top = malloc((z - a) * sizeof *top);
		if (!top) { ret = HW_OWNINK_MEM; goto out; }
		memcpy(top, S.v + a, (z - a) * sizeof *top);
		for (size_t i = 0; i < z - a; i++) top[i].seq = (int)i;
		qsort(top, z - a, sizeof *top, cmp_state);
		struct seam m;
		m.n = 0;
		for (size_t i = 0; i < z - a && i < TOPN; i++) {
			const struct letter *L = &b->let[top[i].id];
			if (tied_on(b, top[i].id)) continue;
			m.at[m.n] = (int)a + top[i].seq;
			m.cost[m.n] = top[i].cost;
			m.h[m.n] = L->y1 - L->y0; m.y[m.n] = L->y1; m.w[m.n] = L->x1 - L->x0;
			m.n++;
		}
		for (int i = m.n; i < TOPN && i % 4; i++) { m.cost[i] = INFINITY; m.h[i] = m.y[i] = m.w[i] = 0; }
		/* (where a word ends or goes on by a single letter: the best state whose letter isn't written on into another) */
		int from0 = m.n ? m.at[0] : (int)a + top[0].seq;
		free(top);
		col = z;
		uint32_t next = last ? ' ' : cp[j + 1];
		/* the same run goes on */
		for (size_t i = a; i < z; i++) {
			int n = after(b, S.v[i].id);
			if (last) {
				if ((n < 0 || b->let[n].cp == ' ') && S.v[i].cost < endcost) { endcost = S.v[i].cost; end = (int)i; }
			} else if (n >= 0 && b->let[n].cp == next && b->let[n].has) {
				if (put(&S, col, map, S.v[i].cost + draw_cost(b, n), n, (int)i, RUN_ON)) { ret = HW_OWNINK_MEM; goto out; }
			}
		}
		/* a new run that has this letter too, which is left out of it */
		pairs_of(b, cp[j], next, &first, &np);
		if (more(&cand, &ccand, np + 1, sizeof *cand)) { ret = HW_OWNINK_MEM; goto out; }
		size_t nc = 0;
		for (size_t i = first; i < first + np; i++) {
			int l = b->pair[i].a, n = b->pair[i].b;
			if (l < 0 || !b->let[l].has || (!last && (n < 0 || !b->let[n].has || b->let[n].tie))) continue;
			cand[nc++] = (int)i;
		}
		if (nc > MAXCAND) {
			for (size_t i = 0; i < MAXCAND; i++) {
				size_t k = i + rnd(&b->rng) % (nc - i);
				int t = cand[i]; cand[i] = cand[k]; cand[k] = t;
			}
			nc = MAXCAND;
		}
		for (size_t i = 0; i < nc && m.n; i++) {
			int l = b->pair[cand[i]].a, n = b->pair[cand[i]].b;
			float o = 0.5f * odd(b, l) + (last ? 0 : draw_cost(b, n)) + 0.3f * rndf(&b->rng), c;
			int from = seam_best(&m, &b->let[l], &c);
			if (from < 0) continue;
			c += 1.2f + o;
			if (last) {
				if (c < endcost) { endcost = c; end = from; }
			} else if (put(&S, col, map, c, n, from, RUN_NEW)) { ret = HW_OWNINK_MEM; goto out; }
		}
		if (last) {
			if (end < 0) { end = from0; endcost = S.v[from0].cost + 1; }
		} else if (S.n == col) {
			/* a pair never written side by side: a single letter, set beside */
			const struct chr *C = chr_of(b, next);
			for (int i = C->first; i < C->first + C->n; i++) {
				int l = b->bychar[i], n = after(b, l);
				if (b->let[l].tie || (tied_on(b, l) && (j + 2 >= len || b->let[n].cp != cp[j + 2]))) continue;
				if (put(&S, col, map, S.v[from0].cost + 8 + draw_cost(b, l), l, from0, RUN_LONE)) { ret = HW_OWNINK_MEM; goto out; }
			}
			if (S.n == col) goto out;
		}
	}

	/* the chain, and its ink */
	{
		int chain[HW_OWNINK_WORD], nch = 0, ndone = 0;
		for (int e = end; e >= 0 && nch < HW_OWNINK_WORD; e = S.v[e].back) chain[nch++] = e;
		ret = HW_OWNINK_MEM;
		size_t nsp = 0;
		for (int i = 0; i < nch; i++) nsp += (size_t)b->let[S.v[chain[i]].id].nsp;
		done = malloc((nsp + 1) * sizeof *done);
		if (!done) goto out;
		float dx = 0, hi = -INFINITY;
		for (int u = 0; u < nch; u++) {
			const struct state *e = &S.v[chain[nch - 1 - u]];
			const struct letter *L = &b->let[e->id];
			if (!u) dx = -L->x0;
			else if (e->how == RUN_NEW) {
				/* the run's own copy of the shared letter goes where the letter before is */
				const struct letter *A = &b->let[S.v[e->back].id], *Q = &b->let[e->id - 1];
				dx += (A->x0 + A->x1) / 2 - (Q->x0 + Q->x1) / 2;
				w->runs++; ndone = 0;
			} else if (e->how == RUN_LONE) {
				dx = hi + 0.12f - L->x0;
				w->runs++; w->lone++; ndone = 0;
			}
			for (int i = 0; i < L->nsp; i++) {
				int q = b->spans[L->sp + i], seen = 0;
				for (int k = 0; k < ndone; k++) seen |= done[k] == q;
				if (seen) continue;
				done[ndone++] = q;
				const struct stroke *T = &b->st[q];
				if (word_stroke(w, b->px + T->off, b->py + T->off, T->n, dx, u, step)) goto out;
				for (int p = 0; p < T->n; p++) hi = fmaxf(hi, b->px[T->off + (size_t)p] + dx);
			}
			w->let[w->nlet++] = e->id;
			w->cx[u] = (L->x0 + L->x1) / 2 + dx;
		}
		float lo = INFINITY;
		for (size_t i = 0; i < w->n; i++) lo = fminf(lo, w->x[i]);
		for (size_t i = 0; i < w->n; i++) { w->x[i] -= lo; w->xmax = fmaxf(w->xmax, w->x[i]); }
		for (int u = 0; u < w->nlet; u++) w->cx[u] -= lo;
		w->left = -lo;                  /* (the first letter was put at 0) */
		ret = 4 * (size_t)w->lone > len ? HW_OWNINK_LONE : HW_OWNINK_OK;
	}
out:
	free(S.v); free(map); free(cand); free(done);
	return ret;
}
