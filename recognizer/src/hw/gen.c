// SPDX-License-Identifier: GPL-2.0-or-later
// The handwriting generator's engine (gen.h, docs/generator.md): plain C, float32, GCC vector
// extensions (NEON on aarch64, SSE on x86). A job's result does not depend on the batch it
// ran in or on the number of threads: every dot product sums in one fixed order.
#include <errno.h>
#include <limits.h>
#include <math.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include "gen.h"
#include "gen_int.h"
#include "genal.h"
#include "model.h"

#define HDR_WORDS 16
#define MAXNMIX 64

#include "genmat.h"

/* ------------------------------------------------------------------ the model */

struct hw_gen {
	struct hw_gen_cfg c;
	struct hw_gen_recipe r;
	uint64_t hash;
	uint32_t *chars;                /* class k + 2 is chars[k] */
	size_t nch;
	int G4, Hp, S, NOUT, HR;
	float *emb;
	float *l0x, *l0b, *l1b;         /* 4H x 9; 4H; 4H (gate rows interleaved: unit j, gate i f g o at 4 j + g) */
	struct mat l0s, l0h, l1i, l1h, head;
	float *fl_x, *fll_x, *fl_b, *fl2_w, *fl2_b, *out_b;
	float *ca_w, *ca_b, *cb_w;
	struct mat e_in, e_ihf, e_hhf, e_ihb, e_hhb, e_out;
	float *e_in_b, *e_bf, *e_bb, *e_out_b, *bn_s, *bn_t;
	float *mem;
	struct gen2 *l2;                /* architecture 2 (gen2.c); everything above but c, hash, chars, nch unused */
};

const struct gen2 *hw_gen2_of(const struct hw_gen *g) { return g->l2; }

const struct hw_gen_cfg *hw_gen_cfg(const struct hw_gen *g) { return &g->c; }
const struct hw_gen_recipe *hw_gen_recipe(const struct hw_gen *g) { return &g->r; }
uint64_t hw_gen_hash(const struct hw_gen *g) { return g->hash; }
size_t hw_gen_nchars(const struct hw_gen *g) { return g->nch; }
uint32_t hw_gen_char(const struct hw_gen *g, size_t i) { return g->chars[i]; }

int hw_gen_class(const struct hw_gen *g, uint32_t cp)
{
	for (size_t i = 0; i < g->nch; i++) if (g->chars[i] == cp) return (int)i + 2;
	return 0;
}

void hw_gen_free(struct hw_gen *g)
{
	if (!g) return;
	free(g->chars); free(g->mem);
	hw_gen2_free(g->l2);
	free(g->l0s.f); free(g->l0h.f); free(g->l1i.f); free(g->l1h.f); free(g->head.f);
	free(g->e_in.f); free(g->e_ihf.f); free(g->e_hhf.f); free(g->e_ihb.f); free(g->e_hhb.f); free(g->e_out.f);
	free(g->l0x); free(g->fl_x); free(g->fll_x);
	free(g);
}

#define FAILM(...) do { snprintf(err, errlen, __VA_ARGS__); goto bad; } while (0)

static int utf8_next(const unsigned char **s, const unsigned char *end, uint32_t *cp)
{
	const unsigned char *p = *s;
	if (p >= end) return -1;
	uint32_t c = *p++;
	int extra = c < 0x80 ? 0 : (c >> 5) == 6 ? 1 : (c >> 4) == 14 ? 2 : (c >> 3) == 30 ? 3 : -1;
	if (extra < 0) return -1;
	if (extra) c &= 0x3f >> extra;
	for (int i = 0; i < extra; i++) {
		if (p >= end || (*p & 0xc0) != 0x80) return -1;
		c = c << 6 | (*p++ & 0x3f);
	}
	*s = p;
	*cp = c;
	return 0;
}

/* torch's gate blocks (i f g o, H rows each) to unit-major rows (4 j + gate) */
static void interleave(const float *src, float *dst, int H, int cols, int c0, int cn)
{
	for (int g = 0; g < 4; g++)
		for (int j = 0; j < H; j++)
			memcpy(dst + ((size_t)j * 4 + g) * cn, src + ((size_t)g * H + j) * cols + c0, (size_t)cn * sizeof(float));
}

int hw_gen_load(struct hw_gen **out, const char *path, char *err, size_t errlen)
{
	*out = NULL;
	FILE *f = fopen(path, "rbe");
	struct hw_gen *g = NULL;
	unsigned char *buf = NULL;
	if (!f) { snprintf(err, errlen, "%s", strerror(errno)); return -1; }
	struct stat st;
	if (fstat(fileno(f), &st) || st.st_size < HDR_WORDS * 4 || st.st_size > (1 << 30)) { fclose(f); snprintf(err, errlen, "too short"); return -1; }
	size_t len = (size_t)st.st_size;
	buf = malloc(len);
	if (!buf || fread(buf, 1, len, f) != len) { fclose(f); free(buf); snprintf(err, errlen, "can't read"); return -1; }
	fclose(f);
	uint32_t w[HDR_WORDS];
	memcpy(w, buf, sizeof w);
	if (memcmp(buf, HW_GEN_MAGIC, 4)) FAILM("not a generator");
	if (w[1] != HW_GEN_VERSION && w[1] != HW_GEN_VERSION_LINE) FAILM("generator version %u", w[1]);
	if (w[14] != HW_GEN_KIND) FAILM("kind %u", w[14]);
	/* each architecture is its own file version */
	if (w[1] == HW_GEN_VERSION_LINE && w[3] != HW_GEN_ARCH_LINE) FAILM("version 2 is architecture 2, not %u", w[3]);
	if (w[1] == HW_GEN_VERSION && w[3] == HW_GEN_ARCH_LINE) FAILM("architecture 2 is a version 2 file");
	g = calloc(1, sizeof *g);
	if (!g) FAILM("out of memory");
	if (w[1] == HW_GEN_VERSION_LINE) {
		if (hw_gen2_parse(buf, len, &g->l2, &g->chars, &g->nch, err, errlen)) goto bad;
		g->c.arch = HW_GEN_ARCH_LINE;
		g->hash = hw_hash(buf, len, 0);
		free(buf);
		*out = g;
		return 0;
	}
	struct hw_gen_cfg *c = &g->c;
	*c = (struct hw_gen_cfg){ w[3], w[4], w[5], w[6], w[7], w[8], w[9], w[10], w[12], w[13] };
	uint32_t hdr = w[2], csb = w[11], prb = w[15];
	if (w[14] != HW_GEN_KIND) FAILM("kind %u", w[14]);
	if (c->arch != HW_GEN_ARCH_POINTER) FAILM("architecture %u", c->arch);
	if (hdr != HDR_WORDS * 4 || c->emb == 0 || c->emb > 128 || c->wdim == 0 || c->wdim > HW_GEN_MAXW || c->hid == 0 ||
	    c->hid > 1024 || c->ehid == 0 || c->ehid > 512 || c->nmix == 0 || c->nmix > MAXNMIX || c->fhid == 0 ||
	    c->fhid > 512 || c->ndsc != HW_GEN_NDSC || c->layers != HW_GEN_LAYERS || c->nclass < 3 ||
	    c->nclass > HW_GEN_MAXCLASS || csb > len || prb > 15)
		FAILM("bad header");
	size_t off0 = (size_t)hdr + csb + prb;
	off0 = (off0 + 3) / 4 * 4;
	if (off0 > len) FAILM("bad header");
	const unsigned char *p = buf + hdr, *end = p + csb;
	g->nch = c->nclass - 2;
	g->chars = calloc(g->nch, sizeof *g->chars);
	if (!g->chars) FAILM("out of memory");
	for (size_t k = 0; k < g->nch; k++) {
		if (utf8_next(&p, end, &g->chars[k]) || g->chars[k] < 0x20 || g->chars[k] == 0x7f) FAILM("bad charset");
		for (size_t i = 0; i < k; i++) if (g->chars[i] == g->chars[k]) FAILM("charset has a character twice");
	}
	if (p != end) FAILM("charset is not nclass - 2 characters");
	memcpy(g->r.primer, end, prb);
	g->r.primer[prb] = 0;
	/* the primer: characters of the charset */
	{
		const unsigned char *q = (const unsigned char *)g->r.primer, *qe = q + prb;
		uint32_t cp;
		while (q < qe) if (utf8_next(&q, qe, &cp) || !hw_gen_class(g, cp)) FAILM("bad primer");
	}
	const uint32_t emb = c->emb, wd = c->wdim, H = c->hid, E = c->ehid, nm = c->nmix, fh = c->fhid;
	const size_t S = 3 * (size_t)emb + 2 * wd + HW_GEN_NDSC, NOUT = 6 * (size_t)nm;
	size_t sizes[] = {
		/* recipe */ 16,
		(size_t)c->nclass * emb,
		4 * (size_t)H * (9 + S), 4 * (size_t)H * H, 4 * (size_t)H,
		4 * (size_t)H * H, 4 * (size_t)H * H, 4 * (size_t)H,
		NOUT * H, NOUT,
		(size_t)fh * (H + 5), fh, 2 * (size_t)fh, 2, 2 * (size_t)(H + 5), 2,
		(size_t)wd * emb, wd, (size_t)wd * wd,
		(size_t)E * (4 + emb), E,
		4 * (size_t)E * E, 4 * (size_t)E * E, 4 * (size_t)E,
		4 * (size_t)E * E, 4 * (size_t)E * E, 4 * (size_t)E,
		(size_t)wd * 2 * E, wd, wd, wd,
	};
	size_t need = 0;
	for (size_t i = 0; i < sizeof sizes / sizeof *sizes; i++) need += sizes[i];
	if ((len - off0) % 4 || (len - off0) / 4 != need) FAILM("size doesn't match the header");
	float *data = (float *)(buf + off0);   /* little-endian targets: aligned by the 4-byte padding */
	float *fd = malloc(need * sizeof(float));
	if (!fd) FAILM("out of memory");
	memcpy(fd, data, need * sizeof(float));
	g->hash = hw_hash(buf, len, 0);
	free(buf);
	buf = NULL;
	g->mem = fd;
	for (size_t i = 0; i < need; i++) if (!isfinite(fd[i])) FAILM("not finite");
	const float *q = fd;
	float *rc = (float *)q;
	struct hw_gen_recipe *r = &g->r;
	r->dscale = rc[0]; r->sig_min = rc[1]; r->sig_max = rc[2]; r->bias = rc[3]; r->adv = rc[4]; r->pen = rc[5];
	r->maxpc = rc[6]; r->ref_chars = rc[7]; r->ref_points = rc[8]; r->gen_chars = rc[9]; r->gap = rc[10];
	r->step = rc[11]; r->enc_points = rc[12];
	if (!(r->sig_min < r->sig_max) || !(r->adv > 0 && r->adv < 1 && r->pen > 0 && r->pen < 1) || !(r->bias >= 0 && r->bias < 8) ||
	    !(r->maxpc >= 4 && r->maxpc <= 1000) || !(r->ref_chars >= 1 && r->ref_chars <= 64) ||
	    !(r->ref_points >= 8 && r->ref_points <= 4000) || !(r->gen_chars >= 1 && r->gen_chars <= HW_GEN_MAXNC - 8) ||
	    !(r->gap >= 0 && r->gap < 10) || !(r->step > 0.01f && r->step < 2) || !(r->enc_points >= 16 && r->enc_points <= 4000))
		FAILM("bad recipe");
	q += sizes[0];
	g->G4 = 4 * (int)H; g->Hp = pad16((int)H); g->S = (int)S; g->NOUT = (int)NOUT; g->HR = (int)NOUT + (int)fh + 2;
	g->emb = (float *)q; q += sizes[1];
	const float *l0w = q; q += sizes[2];
	const float *l0hh = q; q += sizes[3];
	const float *l0b = q; q += sizes[4];
	const float *l1ih = q; q += sizes[5];
	const float *l1hh = q; q += sizes[6];
	const float *l1b = q; q += sizes[7];
	const float *outw = q; q += sizes[8];
	g->out_b = (float *)q; q += sizes[9];
	const float *flw = q; q += sizes[10];
	g->fl_b = (float *)q; q += sizes[11];
	g->fl2_w = (float *)q; q += sizes[12];
	const float *fl2b = q; q += sizes[13];
	const float *fllw = q; q += sizes[14];
	const float *fllb = q; q += sizes[15];
	g->ca_w = (float *)q; q += sizes[16];
	g->ca_b = (float *)q; q += sizes[17];
	g->cb_w = (float *)q; q += sizes[18];
	const float *einw = q; q += sizes[19];
	g->e_in_b = (float *)q; q += sizes[20];
	const float *eihf = q; q += sizes[21];
	const float *ehhf = q; q += sizes[22];
	g->e_bf = (float *)q; q += sizes[23];
	const float *eihb = q; q += sizes[24];
	const float *ehhb = q; q += sizes[25];
	g->e_bb = (float *)q; q += sizes[26];
	const float *eoutw = q; q += sizes[27];
	g->e_out_b = (float *)q; q += sizes[28];
	g->bn_s = (float *)q; q += sizes[29];
	g->bn_t = (float *)q; q += sizes[30];
	/* decoder: unit-major gate rows */
	float *tmp = malloc(4 * (size_t)H * (H > S + 9 ? H : S + 9) * sizeof(float));
	g->l0x = zalloc(4 * (size_t)H * 9);
	g->fl_x = zalloc((size_t)fh * 8);
	g->fll_x = zalloc(16);
	float *b0 = zalloc(8 * (size_t)H);
	if (!tmp || !g->l0x || !g->fl_x || !g->fll_x || !b0) { free(tmp); free(b0); FAILM("out of memory"); }
	g->l0b = b0; g->l1b = b0 + 4 * H;
	interleave(l0w, tmp, H, 9 + S, 0, 9); memcpy(g->l0x, tmp, 4 * (size_t)H * 9 * sizeof(float));
	interleave(l0w, tmp, H, 9 + S, 9, S);
	int bad = mat_make(&g->l0s, tmp, 4 * H, S, S);
	interleave(l0hh, tmp, H, H, 0, H); bad |= mat_make(&g->l0h, tmp, 4 * H, H, H);
	interleave(l1ih, tmp, H, H, 0, H); bad |= mat_make(&g->l1i, tmp, 4 * H, H, H);
	interleave(l1hh, tmp, H, H, 0, H); bad |= mat_make(&g->l1h, tmp, 4 * H, H, H);
	for (int gt = 0; gt < 4; gt++)
		for (uint32_t j = 0; j < H; j++) { g->l0b[j * 4 + gt] = l0b[gt * H + j]; g->l1b[j * 4 + gt] = l1b[gt * H + j]; }
	free(tmp);
	/* the head: output layer, then the flag layer's and the linear flag's rows on the hidden state */
	float *hd = zalloc((size_t)g->HR * H);
	if (!hd) FAILM("out of memory");
	memcpy(hd, outw, NOUT * H * sizeof(float));
	for (uint32_t r2 = 0; r2 < fh; r2++) {
		memcpy(hd + (NOUT + r2) * H, flw + (size_t)r2 * (H + 5), H * sizeof(float));
		for (int j = 0; j < 5; j++) g->fl_x[r2 * 8 + j] = flw[(size_t)r2 * (H + 5) + H + j];
	}
	for (int r2 = 0; r2 < 2; r2++) {
		memcpy(hd + (NOUT + fh + r2) * H, fllw + (size_t)r2 * (H + 5), H * sizeof(float));
		for (int j = 0; j < 5; j++) g->fll_x[r2 * 8 + j] = fllw[(size_t)r2 * (H + 5) + H + j];
	}
	bad |= mat_make(&g->head, hd, g->HR, H, H);
	free(hd);
	/* both biases of the last flag layer in one */
	g->fl2_b = zalloc(2);
	if (!g->fl2_b) FAILM("out of memory");
	for (int r2 = 0; r2 < 2; r2++) g->fl2_b[r2] = fl2b[r2] + fllb[r2];
	bad |= mat_make(&g->e_in, einw, E, 4 + emb, 4 + emb);
	bad |= mat_make(&g->e_ihf, eihf, 4 * E, E, E); bad |= mat_make(&g->e_hhf, ehhf, 4 * E, E, E);
	bad |= mat_make(&g->e_ihb, eihb, 4 * E, E, E); bad |= mat_make(&g->e_hhb, ehhb, 4 * E, E, E);
	bad |= mat_make(&g->e_out, eoutw, wd, 2 * E, 2 * E);
	if (bad) FAILM("out of memory");
	*out = g;
	return 0;
bad:
	free(buf);
	if (g) { free(g->fl2_b); hw_gen_free(g); }
	return -1;
}

/* ------------------------------------------------------------------ the decoder */

struct dec;

struct dec {
	const struct hw_gen *g;
	int B, nthr;
	const struct hw_gen_job *job[HW_GEN_MAXB];
	struct hw_gen_run *run[HW_GEN_MAXB];
	size_t cap[HW_GEN_MAXB];
	float *G[HW_GEN_MAXB];          /* per job: static gate rows for each character position */
	const float *gp[HW_GEN_MAXB];   /* the rows used this step */
	float *Y, *yh, *h0[2], *h1[2], *c0, *c1;
	int k[HW_GEN_MAXB], done[HW_GEN_MAXB];
	float steps[HW_GEN_MAXB], cx[HW_GEN_MAXB], p[HW_GEN_MAXB][2], dprev[HW_GEN_MAXB][2], penprev[HW_GEN_MAXB];
	float x[HW_GEN_MAXB][16];
	uint64_t rng[HW_GEN_MAXB];
	long live[HW_GEN_MAXB];
	struct hw_gen_params prm;
	int t, stop, limit, tf, cancel;
	/* teacher forcing: this step's inputs and outputs */
	const float *tdd, *tpos;
	float *tmdn, *tflag;
	struct barrier bar;
};

static uint64_t splitmix(uint64_t *s)
{
	uint64_t z = (*s += 0x9e3779b97f4a7c15ULL);
	z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
	z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
	return z ^ (z >> 31);
}

static float rng_u(uint64_t *r)
{
	uint64_t x = *r;
	x ^= x << 13; x ^= x >> 7; x ^= x << 17;
	*r = x;
	return (float)((x >> 40) * (1.0 / 16777216.0));
}

/* the layer-0 gate rows that do not depend on the step: the characters, the style, the
 * descriptor (an exact regrouping of the input's constant part) */
static void static_gates(const struct hw_gen *g, const float *w, const float *dsc, int cur, int prv, int nxt, float *out)
{
	const int emb = (int)g->c.emb, wd = (int)g->c.wdim, S = g->S;
	float *s = zalloc((size_t)pad16(S));
	float *ta = malloc((size_t)wd * sizeof *ta);
	memcpy(s, g->emb + (size_t)cur * emb, (size_t)emb * 4);
	memcpy(s + emb, g->emb + (size_t)prv * emb, (size_t)emb * 4);
	memcpy(s + 2 * emb, g->emb + (size_t)nxt * emb, (size_t)emb * 4);
	memcpy(s + 3 * emb, w, (size_t)wd * 4);
	const float *ec = g->emb + (size_t)cur * emb;
	for (int i = 0; i < wd; i++) {
		float a = g->ca_b[i];
		for (int j = 0; j < emb; j++) a += g->ca_w[(size_t)i * emb + j] * ec[j];
		ta[i] = tanhf(a);
	}
	for (int i = 0; i < wd; i++) {
		float a = 0;
		for (int j = 0; j < wd; j++) a += g->cb_w[(size_t)i * wd + j] * w[j];
		s[3 * emb + wd + i] = ta[i] * a;
	}
	for (int i = 0; i < HW_GEN_NDSC; i++) s[3 * emb + 2 * wd + i] = dsc[i] * g->r.dscale;
	gemv(&g->l0s, 0, g->G4, s, pad16(S), out, g->G4, 0, 1);
	for (int r = 0; r < g->G4; r++) out[r] += g->l0b[r];
	free(s); free(ta);
}

static void lstm_update(const float *Y, int ldy, float *c, int ldc, float *hout, int u0, int u1, int B)
{
	for (int b = 0; b < B; b++) {
		const float *y = Y + (size_t)b * ldy;
		float *cc = c + (size_t)b * ldc, *hh = hout + (size_t)b * ldc;
		for (int j = u0; j < u1; j++) {
			float i = sigm(y[4 * j]), f = sigm(y[4 * j + 1]), gg = tanhf(y[4 * j + 2]), o = sigm(y[4 * j + 3]);
			float cn = f * cc[j] + i * gg;
			cc[j] = cn;
			hh[j] = o * tanhf(cn);
		}
	}
}

/* the three matrix stages of one step, split over the threads by rows */
static void dec_core(struct dec *d, int tid, int *ls)
{
	const struct hw_gen *g = d->g;
	const int B = d->B, T = d->nthr, par = d->t & 1, H = (int)g->c.hid, Hp = g->Hp, G4 = g->G4;
	const int u0 = (H * tid) / T, u1 = (H * (tid + 1)) / T;
	const float *h0p = d->h0[par], *h1p = d->h1[par];
	float *h0n = d->h0[par ^ 1], *h1n = d->h1[par ^ 1];
	for (int b = 0; b < B; b++) {
		const float *gr = d->gp[b], *x = d->x[b];
		for (int r = 4 * u0; r < 4 * u1; r++) {
			float a = gr[r];
			const float *wx = g->l0x + (size_t)r * 9;
			for (int j = 0; j < 9; j++) a += wx[j] * x[j];
			d->Y[(size_t)b * G4 + r] = a;
		}
	}
	gemv(&g->l0h, 4 * u0, 4 * u1, h0p, Hp, d->Y, G4, 1, B);
	lstm_update(d->Y, G4, d->c0, Hp, h0n, u0, u1, B);
	barrier_wait(&d->bar, ls);
	for (int b = 0; b < B; b++) for (int r = 4 * u0; r < 4 * u1; r++) d->Y[(size_t)b * G4 + r] = g->l1b[r];
	gemv(&g->l1i, 4 * u0, 4 * u1, h0n, Hp, d->Y, G4, 1, B);
	gemv(&g->l1h, 4 * u0, 4 * u1, h1p, Hp, d->Y, G4, 1, B);
	lstm_update(d->Y, G4, d->c1, Hp, h1n, u0, u1, B);
	barrier_wait(&d->bar, ls);
	gemv(&g->head, (g->HR * tid) / T, (g->HR * (tid + 1)) / T, h1n, Hp, d->yh, g->HR, 0, B);
	barrier_wait(&d->bar, ls);
}

/* the flags' logits of a job from the head's rows; dd the move, pos the 3 position inputs */
static void flags_of(const struct hw_gen *g, const float *y, const float *dd, const float *pos, float *lf)
{
	const int NOUT = g->NOUT, fh = (int)g->c.fhid;
	float zz[5] = { dd[0], dd[1], pos[0], pos[1], pos[2] };
	float hid[512];
	for (int r = 0; r < fh; r++) {
		float a = y[NOUT + r] + g->fl_b[r];
		for (int j = 0; j < 5; j++) a += g->fl_x[r * 8 + j] * zz[j];
		hid[r] = tanhf(a);
	}
	for (int r = 0; r < 2; r++) {
		float a = g->fl2_b[r] + y[NOUT + fh + r];
		for (int j = 0; j < fh; j++) a += g->fl2_w[(size_t)r * fh + j] * hid[j];
		for (int j = 0; j < 5; j++) a += g->fll_x[r * 8 + j] * zz[j];
		lf[r] = a;
	}
}

static void run_grow(struct dec *d, int b)
{
	struct hw_gen_run *r = d->run[b];
	if (r->n < d->cap[b]) return;
	size_t nc = d->cap[b] ? d->cap[b] * 2 : 256;
	r->x = realloc(r->x, nc * sizeof *r->x);
	r->y = realloc(r->y, nc * sizeof *r->y);
	r->end = realloc(r->end, nc);
	r->k = realloc(r->k, nc * sizeof *r->k);
	if (d->prm.trace) {
		r->u = realloc(r->u, nc * sizeof *r->u);
		r->z = realloc(r->z, nc * 2 * sizeof *r->z);
		r->o = realloc(r->o, nc * d->g->NOUT * sizeof *r->o);
		r->fl = realloc(r->fl, nc * 2 * sizeof *r->fl);
	}
	d->cap[b] = nc;
}

/* one decode step; thread 0 samples */
static void dec_step(struct dec *d, int tid, int *ls)
{
	const struct hw_gen *g = d->g;
	const int B = d->B, NOUT = g->NOUT, nm = (int)g->c.nmix;
	dec_core(d, tid, ls);
	if (tid == 0) {
		const float bias = d->prm.bias;
		int alldone = 1;
		for (int b = 0; b < B; b++) {
			if (d->done[b]) continue;
			const struct hw_gen_job *jb = d->job[b];
			struct hw_gen_run *run = d->run[b];
			const float *y = d->yh + (size_t)b * g->HR;
			float o[6 * MAXNMIX], lf[2], dd[2], pos[3], u, z0, z1;
			for (int i = 0; i < NOUT; i++) o[i] = y[i] + g->out_b[i];
			long st = d->live[b]++;
			if (jb->u && st < jb->nnoise) { u = jb->u[st]; z0 = jb->z[2 * st]; z1 = jb->z[2 * st + 1]; }
			else {
				float ua = rng_u(&d->rng[b]), ub = rng_u(&d->rng[b]), uc = rng_u(&d->rng[b]);
				float rr = sqrtf(-2 * logf(ub + 1e-7f));
				u = ua; z0 = rr * cosf(6.2831853f * uc); z1 = rr * sinf(6.2831853f * uc);
			}
			float lg[MAXNMIX], mx = -1e30f;
			for (int m = 0; m < nm; m++) { lg[m] = o[m] * (1 + bias); if (lg[m] > mx) mx = lg[m]; }
			float sum = 0;
			for (int m = 0; m < nm; m++) { lg[m] = expf(lg[m] - mx); sum += lg[m]; }
			float cdf[MAXNMIX], acc = 0;
			for (int m = 0; m < nm; m++) { acc += lg[m] / sum; cdf[m] = acc; }
			int j = 0;
			for (int m = 0; m < nm; m++) j += cdf[m] < u * cdf[nm - 1];
			if (j > nm - 1) j = nm - 1;
			float l0 = fminf(fmaxf(o[3 * nm + 2 * j], g->r.sig_min), g->r.sig_max);
			float l1 = fminf(fmaxf(o[3 * nm + 2 * j + 1], g->r.sig_min), g->r.sig_max);
			float s0 = expf(l0 - bias), s1 = expf(l1 - bias), rho = tanhf(o[5 * nm + j]) * 0.95f;
			dd[0] = o[nm + 2 * j] + s0 * z0;
			dd[1] = o[nm + 2 * j + 1] + s1 * (rho * z0 + sqrtf(1 - rho * rho) * z1);
			float pnx = d->p[b][0] + dd[0], pny = d->p[b][1] + dd[1];
			pos[0] = pny; pos[1] = pnx - d->cx[b]; pos[2] = d->steps[b] / 20.f + 0.05f;
			flags_of(g, y, dd, pos, lf);
			int pen = d->prm.pen < sigm(lf[0]), adv = d->prm.adv < sigm(lf[1]);
			d->steps[b] += 1;
			adv |= d->steps[b] >= (float)d->prm.maxpc;
			int last = d->k[b] == jb->nc - 1;
			int nsp = jb->spb[d->k[b] + 1 < jb->nc ? d->k[b] + 1 : jb->nc];
			if (adv && ((!last && nsp > 0) || last)) pen = 1;
			run_grow(d, b);
			size_t n = run->n++;
			run->x[n] = pnx; run->y[n] = pny; run->end[n] = (unsigned char)pen; run->k[n] = d->k[b];
			if (d->prm.trace) {
				run->u[n] = u; run->z[2 * n] = z0; run->z[2 * n + 1] = z1;
				memcpy(run->o + n * NOUT, o, NOUT * sizeof(float));
				run->fl[2 * n] = lf[0]; run->fl[2 * n + 1] = lf[1];
			}
			if (d->prm.step && d->prm.step(d->prm.step_arg, run)) d->cancel = 1;
			d->p[b][0] = pnx; d->p[b][1] = pny;
			d->dprev[b][0] = dd[0]; d->dprev[b][1] = dd[1]; d->penprev[b] = (float)pen;
			if (adv && last) { d->done[b] = 1; run->done = 1; }
			else if (adv) { d->k[b]++; d->steps[b] = 0; d->cx[b] = d->p[b][0]; }
			int k = d->k[b];
			float *x = d->x[b];
			x[0] = d->dprev[b][0]; x[1] = d->dprev[b][1]; x[2] = d->penprev[b]; x[3] = d->p[b][1];
			x[4] = d->p[b][0] - d->cx[b]; x[5] = d->steps[b] / 20.f;
			x[6] = (float)jb->spb[k < jb->nc ? k : jb->nc]; x[7] = (float)jb->spb[k + 1 <= jb->nc ? k + 1 : jb->nc];
			x[8] = k == jb->nc - 1;
			if (d->done[b]) continue;
			d->gp[b] = d->G[b] + (size_t)k * g->G4;
		}
		d->t++;
		for (int b = 0; b < B; b++) if (!d->done[b]) alldone = 0;
		d->stop = alldone || d->t >= d->limit || d->cancel;
	}
	barrier_wait(&d->bar, ls);
}

struct targ { struct dec *d; int tid; atomic_int *go; };

static void *worker(void *a_)
{
	struct targ *a = a_;
	int ls = 0, go;
	while (!(go = atomic_load(a->go))) sched_yield();
	if (go < 0) return NULL;
	for (;;) {
		dec_step(a->d, a->tid, &ls);
		if (a->d->stop) break;
	}
	return NULL;
}

static int decode_batch(const struct hw_gen *g, const struct hw_gen_job **jobs, struct hw_gen_run **runs, int B,
			const struct hw_gen_params *prm, int nthr)
{
	struct dec *d = calloc(1, sizeof *d);
	const int Hp = g->Hp, G4 = g->G4;
	if (!d) return -1;
	d->g = g; d->B = B; d->nthr = nthr; d->prm = *prm;
	d->Y = zalloc((size_t)B * G4); d->yh = zalloc((size_t)B * g->HR);
	for (int i = 0; i < 2; i++) { d->h0[i] = zalloc((size_t)B * Hp); d->h1[i] = zalloc((size_t)B * Hp); }
	d->c0 = zalloc((size_t)B * Hp); d->c1 = zalloc((size_t)B * Hp);
	int ok = d->Y && d->yh && d->c0 && d->c1;
	d->limit = 10;
	for (int b = 0; b < B && ok; b++) {
		const struct hw_gen_job *j = jobs[b];
		d->job[b] = j; d->run[b] = runs[b];
		d->G[b] = zalloc((size_t)j->nc * G4);
		if (!d->G[b]) { ok = 0; break; }
		for (int k = 0; k < j->nc; k++) {
			int cur = j->ids[k], prv = k > 0 ? j->ids[k - 1] : 0, nxt = k < j->nc - 1 ? j->ids[k + 1] : 0;
			static_gates(g, j->w, j->dsc, cur, prv, nxt, d->G[b] + (size_t)k * G4);
		}
		d->gp[b] = d->G[b];
		uint64_t s = j->stream;
		d->rng[b] = splitmix(&s) | 1;
		d->penprev[b] = 1;
		d->x[b][2] = 1; d->x[b][6] = (float)j->spb[0]; d->x[b][7] = (float)j->spb[j->nc > 1 ? 1 : j->nc]; d->x[b][8] = j->nc == 1;
		int lim = j->nc * d->prm.maxpc + 10;
		if (lim > d->limit) d->limit = lim;
	}
	if (ok) {
		struct targ args[64];
		pthread_t th[64];
		atomic_int go = 0;
		int started = 0;
		if (nthr > 64) nthr = 64;
		d->nthr = nthr;
		for (int i = 0; i < nthr; i++) args[i] = (struct targ){ d, i, &go };
		for (int i = 1; i < nthr; i++) {
			if (pthread_create(&th[i], NULL, worker, &args[i])) break;
			started++;
		}
		if (started < nthr - 1) {
			/* too few threads: the result is the same on one */
			atomic_store(&go, -1);
			for (int i = 1; i <= started; i++) pthread_join(th[i], NULL);
			nthr = d->nthr = 1;
			atomic_store(&go, 0);
		}
		d->bar.n = nthr;
		atomic_store(&go, 1);
		worker(&args[0]);
		for (int i = 1; i < nthr; i++) pthread_join(th[i], NULL);
	}
	for (int b = 0; b < B; b++) { runs[b]->steps = (int)d->live[b]; free(d->G[b]); }
	free(d->Y); free(d->yh); free(d->c0); free(d->c1);
	for (int i = 0; i < 2; i++) { free(d->h0[i]); free(d->h1[i]); }
	free(d);
	return ok ? 0 : -1;
}

void hw_gen_runs_free(struct hw_gen_run *r, size_t n)
{
	if (!r) return;
	for (size_t i = 0; i < n; i++) { free(r[i].x); free(r[i].y); free(r[i].end); free(r[i].k); free(r[i].u); free(r[i].z); free(r[i].o); free(r[i].fl); }
	free(r);
}

static int cmp_len(const void *a, const void *b, void *arg)
{
	const struct hw_gen_job *j = arg;
	size_t x = *(const size_t *)a, y = *(const size_t *)b;
	if (j[x].nc != j[y].nc) return j[x].nc - j[y].nc;
	return x < y ? -1 : x > y;
}

int hw_gen_decode(const struct hw_gen *g, const struct hw_gen_job *jobs, size_t nj, const struct hw_gen_params *p,
		  int threads, struct hw_gen_run **out)
{
	*out = NULL;
	if (g->l2) return -1;
	struct hw_gen_run *runs = calloc(nj ? nj : 1, sizeof *runs);
	size_t *ord = malloc((nj ? nj : 1) * sizeof *ord);
	if (!runs || !ord) { free(runs); free(ord); return -1; }
	for (size_t i = 0; i < nj; i++) {
		ord[i] = i;
		if (jobs[i].nc < 1 || jobs[i].nc > HW_GEN_MAXNC) { free(runs); free(ord); return -1; }
	}
	for (size_t i = 0; i < nj; i++) runs[i].job = (int)i;
	qsort_r(ord, nj, sizeof *ord, cmp_len, (void *)jobs);
	if (threads < 1) threads = 1;
	for (size_t a = 0; a < nj; a += HW_GEN_MAXB) {
		int B = (int)(nj - a < HW_GEN_MAXB ? nj - a : HW_GEN_MAXB);
		const struct hw_gen_job *jb[HW_GEN_MAXB];
		struct hw_gen_run *rb[HW_GEN_MAXB];
		for (int b = 0; b < B; b++) { jb[b] = &jobs[ord[a + b]]; rb[b] = &runs[ord[a + b]]; }
		if (decode_batch(g, jb, rb, B, p, threads)) { hw_gen_runs_free(runs, nj); free(ord); return -1; }
	}
	free(ord);
	*out = runs;
	return 0;
}

int hw_gen_teacher(const struct hw_gen *g, const float *w, const float *dsc, const int *cur, const int *prv,
		   const int *nxt, const float *x, const float *off, const float *pos, long T, float *mdn, float *flag)
{
	if (g->l2) return -1;
	struct dec *d = calloc(1, sizeof *d);
	const int Hp = g->Hp, G4 = g->G4;
	if (!d) return -1;
	d->g = g; d->B = 1; d->nthr = 1; d->bar.n = 1;
	d->Y = zalloc(G4); d->yh = zalloc(g->HR);
	for (int i = 0; i < 2; i++) { d->h0[i] = zalloc(Hp); d->h1[i] = zalloc(Hp); }
	d->c0 = zalloc(Hp); d->c1 = zalloc(Hp);
	float *G = zalloc(G4);
	int ls = 0;
	for (long t = 0; t < T; t++) {
		static_gates(g, w, dsc, cur[t], prv[t], nxt[t], G);
		d->gp[0] = G;
		memcpy(d->x[0], x + t * 9, 36);
		dec_core(d, 0, &ls);
		d->t++;
		for (int i = 0; i < g->NOUT; i++) mdn[t * g->NOUT + i] = d->yh[i] + g->out_b[i];
		flags_of(g, d->yh, off + t * 2, pos + t * 3, flag + t * 2);
	}
	free(G); free(d->Y); free(d->yh); free(d->c0); free(d->c1);
	for (int i = 0; i < 2; i++) { free(d->h0[i]); free(d->h1[i]); }
	free(d);
	return 0;
}

/* ------------------------------------------------------------------ the style encoder */

static float gelu(float x) { return 0.5f * x * (1.f + erff(x * 0.70710678f)); }

static void enc_cell(const float *gt, float *c, float *h, int E)
{
	for (int j = 0; j < E; j++) {
		float i = sigm(gt[j]), f = sigm(gt[E + j]), gg = tanhf(gt[2 * E + j]), o = sigm(gt[3 * E + j]);
		c[j] = f * c[j] + i * gg;
		h[j] = o * tanhf(c[j]);
	}
}

static void gemm_t(const struct mat *M, const float *X, int ldx, long T, float *Y, int ldy)
{
	long t = 0;
	while (t < T) {
		int n = T - t >= 16 ? 16 : (int)(T - t);
		gemv(M, 0, M->rows, X + t * ldx, ldx, Y + t * ldy, ldy, 0, n);
		t += n;
	}
}

/* the sum of the per-character estimates over one segment and how many; 0, or -1 (memory) */
static int enc_sum(const struct hw_gen *g, const float *x, const int *cid, const float *re, long T, float *sum, double *n)
{
	const int E = (int)g->c.ehid, emb = (int)g->c.emb, wd = (int)g->c.wdim;
	const int ldin = pad16(4 + emb), Ep = pad16(E), E2 = pad16(2 * E);
	float *xin = zalloc((size_t)T * ldin), *hh = zalloc((size_t)T * Ep), *gf = zalloc((size_t)T * 4 * E),
	      *gb = zalloc((size_t)T * 4 * E), *hf = zalloc((size_t)T * Ep), *hb = zalloc((size_t)T * Ep);
	float *gt = zalloc(4 * (size_t)E), *c = zalloc(Ep), *h = zalloc(Ep), *cat = zalloc(E2), *u = zalloc(wd);
	if (!xin || !hh || !gf || !gb || !hf || !hb || !gt || !c || !h || !cat || !u) {
		free(xin); free(hh); free(gf); free(gb); free(hf); free(hb); free(gt); free(c); free(h); free(cat); free(u);
		return -1;
	}
	for (long t = 0; t < T; t++) {
		memcpy(xin + t * ldin, x + t * 4, 16);
		memcpy(xin + t * ldin + 4, g->emb + (size_t)cid[t] * emb, (size_t)emb * 4);
	}
	gemm_t(&g->e_in, xin, ldin, T, hh, Ep);
	for (long t = 0; t < T; t++) for (int j = 0; j < E; j++) hh[t * Ep + j] = gelu(hh[t * Ep + j] + g->e_in_b[j]);
	gemm_t(&g->e_ihf, hh, Ep, T, gf, 4 * E);
	gemm_t(&g->e_ihb, hh, Ep, T, gb, 4 * E);
	for (long t = 0; t < T; t++) {
		for (int r = 0; r < 4 * E; r++) gt[r] = gf[t * 4 * E + r] + g->e_bf[r];
		gemv(&g->e_hhf, 0, 4 * E, h, Ep, gt, 4 * E, 1, 1);
		enc_cell(gt, c, h, E);
		memcpy(hf + t * Ep, h, (size_t)E * 4);
	}
	memset(c, 0, (size_t)Ep * 4); memset(h, 0, (size_t)Ep * 4);
	for (long t = T - 1; t >= 0; t--) {
		for (int r = 0; r < 4 * E; r++) gt[r] = gb[t * 4 * E + r] + g->e_bb[r];
		gemv(&g->e_hhb, 0, 4 * E, h, Ep, gt, 4 * E, 1, 1);
		enc_cell(gt, c, h, E);
		memcpy(hb + t * Ep, h, (size_t)E * 4);
	}
	for (int j = 0; j < wd; j++) sum[j] = 0;
	*n = 0;
	for (long t = 0; t < T; t++) if (re[t] > 0) {
		memcpy(cat, hf + t * Ep, (size_t)E * 4);
		memcpy(cat + E, hb + t * Ep, (size_t)E * 4);
		gemv(&g->e_out, 0, wd, cat, E2, u, wd, 0, 1);
		for (int j = 0; j < wd; j++) sum[j] += u[j] + g->e_out_b[j];
		*n += 1;
	}
	free(xin); free(hh); free(gf); free(gb); free(hf); free(hb); free(gt); free(c); free(h); free(cat); free(u);
	return 0;
}

int hw_gen_encode(const struct hw_gen *g, const float *x, const int *cid, const float *re, long T, float *pooled, float *w)
{
	double n;
	if (g->l2 || T < 1 || enc_sum(g, x, cid, re, T, pooled, &n)) return -1;
	for (uint32_t j = 0; j < g->c.wdim; j++) {
		pooled[j] /= (float)(n > 1 ? n : 1);
		w[j] = pooled[j] * g->bn_s[j] + g->bn_t[j];
	}
	return 0;
}

/* ------------------------------------------------------------------ reference ink */

void hw_gen_chunks_free(struct hw_gen_chunk *c, size_t n)
{
	if (!c) return;
	for (size_t i = 0; i < n; i++) { free(c[i].x); free(c[i].y); free(c[i].end); free(c[i].k); free(c[i].cp); free(c[i].spb); }
	free(c);
}

static int cmpd(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return (x > y) - (x < y); }

/* the median as numpy's: the mean of the two in the middle; NAN of none (sorts v) */
double hw_gen_median(double *v, size_t n)
{
	if (!n) return NAN;
	qsort(v, n, sizeof *v, cmpd);
	return n % 2 ? v[n / 2] : 0.5 * (v[n / 2 - 1] + v[n / 2]);
}

int dpush(struct dv *d, double x)
{
	if (d->n == d->cap) {
		size_t nc = d->cap ? d->cap * 2 : 32;
		double *p = realloc(d->v, nc * sizeof *p);
		if (!p) return -1;
		d->v = p; d->cap = nc;
	}
	d->v[d->n++] = x;
	return 0;
}

int rpush(struct rpts *r, double x, double y, int lab, int end)
{
	if (r->n == r->cap) {
		size_t nc = r->cap ? r->cap * 2 : 256;
		double *a = realloc(r->x, nc * sizeof *a), *b;
		if (!a) return -1;
		r->x = a;
		b = realloc(r->y, nc * sizeof *b);
		if (!b) return -1;
		r->y = b;
		int *l = realloc(r->lab, nc * sizeof *l);
		if (!l) return -1;
		r->lab = l;
		unsigned char *e = realloc(r->end, nc);
		if (!e) return -1;
		r->end = e;
		r->cap = nc;
	}
	r->x[r->n] = x; r->y[r->n] = y; r->lab[r->n] = lab; r->end[r->n] = (unsigned char)end;
	r->n++;
	return 0;
}

/* A stroke (points, labels kk, n >= 1) resampled as the data preparation did (prep.resample): at
 * least 2 points, no more than `step` apart, evenly along the arc; a new point takes the label of
 * the nearest original point by arc length; labels never go back below `*run` (the last label of the
 * strokes before), which is updated. The last point ends the stroke. */
static int resample_stroke(struct rpts *out, const double *x, const double *y, const int *kk, size_t n, double step, int *run)
{
	if (n == 1) {
		int l = kk[0] > *run ? kk[0] : *run;
		*run = l;
		return rpush(out, x[0], y[0], l, 1);
	}
	double *d = malloc(n * sizeof *d);
	if (!d) return -1;
	d[0] = 0;
	for (size_t i = 1; i < n; i++) d[i] = d[i - 1] + hypot(x[i] - x[i - 1], y[i] - y[i - 1]);
	double L = d[n - 1];
	int rc = 0;
	if (L < 1e-6) {
		int l = kk[0] > *run ? kk[0] : *run;
		*run = l;
		rc = rpush(out, x[0], y[0], l, 1);
	} else {
		long m = (long)ceil(L / step) + 1;
		if (m < 2) m = 2;
		double dl = L / (double)(m - 1);
		int cur = *run;
		for (long i = 0; i < m && !rc; i++) {
			double s = i == m - 1 ? L : (double)i * dl;
			/* np.interp: the last original point with d <= s, the segment after it */
			size_t lo = 0, hi = n;
			while (lo < hi) { size_t mid = (lo + hi) / 2; if (d[mid] <= s) lo = mid + 1; else hi = mid; }
			size_t j = lo ? lo - 1 : 0;
			double px, py;
			if (j >= n - 1) { px = x[n - 1]; py = y[n - 1]; }
			else {
				double den = d[j + 1] - d[j];
				px = (x[j + 1] - x[j]) / den * (s - d[j]) + x[j];
				py = (y[j + 1] - y[j]) / den * (s - d[j]) + y[j];
			}
			/* the nearest original point (first index with d >= s, or the one before it) */
			size_t a = 0, b = n;
			while (a < b) { size_t mid = (a + b) / 2; if (d[mid] < s) a = mid + 1; else b = mid; }
			size_t i1 = a > n - 1 ? n - 1 : a, i0 = i1 ? i1 - 1 : 0;
			size_t nr = fabs(d[i0] - s) <= fabs(d[i1] - s) ? i0 : i1;
			if (kk[nr] > cur) cur = kk[nr];
			rc = rpush(out, px, py, cur, i == m - 1);
		}
		*run = cur;
	}
	free(d);
	return rc;
}

/* the data preparation's small letters (the writer's x-height and baseline are measured on them) */
int hw_gen_is_xlet(unsigned c) { return c && c < 128 && strchr("acemnorsuvwxz", (int)c); }

/* A crossbar written on into the next letter ("th", "fo": the stem, then one stroke that is the bar and the next letter).
 * The samples give that stroke to the next letter alone, so the letter with the bar would be a bare stem and the next one
 * would start with a bar. The bar's points get the letter they cross: the stroke starts left of the stem or on it (at most
 * BAR_START x-heights behind it), runs on to the right at about one height, and the bar ends where the stroke turns
 * away, at most BAR_PAST x-heights behind the stem.
 * off0[i]: the first point of stroke i in lab. */
#define BAR_LETTERS "tfTFAGHEJ"
#define BAR_START 0.25
#define BAR_PAST 0.6
#define BAR_MIN 0.15
#define BAR_LOOK 0.15
static void bars_to_their_letters(const struct hw_sample *s, const struct sline *L, const size_t *off0, double xh, int *lab)
{
	if (!(xh > 0)) return;
	for (size_t i = 1; i < s->nstrokes; i++) {
		const struct hw_ink *k = &s->strokes[i];
		int *l = lab + off0[i], n = k->n >= 4 ? l[0] : -1;
		if (n < 1 || L->cps[n] == ' ' || L->cps[n - 1] >= 128 || !L->cps[n - 1] || !strchr(BAR_LETTERS, (int)L->cps[n - 1])) continue;
		/* the letter before: its ink in earlier strokes, where it is nearest to the height the stroke starts at */
		double sx = 0, bd = INFINITY, top = INFINITY, bot = -INFINITY;
		for (size_t j = 0; j < i; j++)
			for (size_t p = 0; p < s->strokes[j].n; p++) {
				if (lab[off0[j] + p] != n - 1) continue;
				double y = s->strokes[j].y[p], d = fabs(y - k->y[0]);
				if (d < bd) { bd = d; sx = s->strokes[j].x[p]; }
				if (y < top) top = y;
				if (y > bot) bot = y;
			}
		if (!(bot - top > 0.8 * xh) || bd > 0.3 * xh || k->x[0] >= sx + BAR_START * xh) continue;
		double from = fmax(sx, k->x[0] + BAR_MIN * xh);         /* no bar when it turns away before this */
		size_t cut = 0;
		for (size_t p = 0, q = 0; p < k->n && l[p] == n; p++) {
			if (fabs(k->y[p] - k->y[0]) > 0.5 * xh) { cut = k->x[p] > from ? p : 0; break; }
			if (k->x[p] <= from) continue;
			if (k->x[p] > sx + BAR_PAST * xh) { cut = p; break; }
			/* where it goes from here: away from the bar's direction, or the stroke ends */
			if (q < p) q = p;
			while (q + 1 < k->n && hypot(k->x[q] - k->x[p], k->y[q] - k->y[p]) < BAR_LOOK * xh) q++;
			double dx = k->x[q] - k->x[p], dy = k->y[q] - k->y[p];
			if (fabs(dy) > dx) { cut = p; break; }
		}
		if (cut < 2 || cut + 2 > k->n) continue;
		for (size_t p = 0; p < cut; p++) l[p] = n - 1;
	}
}

/* One sample's points as they are (y down, em), with the character each belongs to (-1: none; the
 * label of a character the model doesn't know stays), and what is measured on them as the data
 * preparation measured it (gen17: prep.build, stats.measure): the baseline = the median bottom of
 * the small letters, and the sample's x-height = the median height of the small letters whose strokes
 * are theirs alone (xh NAN if none). A stroke several characters share is cut into parts of
 * equal arc length in their order (the preparation's fallback when no aligner is at hand). */
static int sample_points(const struct hw_sample *s, struct sline *L);

int hw_gen_sample_points(const struct hw_sample *s, struct sline *L)
{
	int **fixed = hw_gen_fixed_spans(s);
	if (!fixed) return sample_points(s, L);
	struct hw_sample c = *s;
	c.spans = fixed;
	int r = sample_points(&c, L);
	free(fixed);
	return r;
}

static int sample_points(const struct hw_sample *s, struct sline *L)
{
	L->nc = strlen(s->text) + 1;
	L->cps = malloc(L->nc * sizeof *L->cps);
	if (!L->cps) return -1;
	L->nc = hw_utf8_decode(s->text, L->cps, L->nc);
	L->xh = NAN; L->base = NAN;
	if (s->nspans != L->nc || !s->nstrokes) return 0;
	size_t ns = s->nstrokes;
	int *no = calloc(ns, sizeof *no), *all = calloc(ns, sizeof *all);   /* no: the characters a stroke is of; all: the same with spaces */
	size_t *off = malloc((ns + 1) * sizeof *off);
	int *own = NULL, *fill = NULL, *lab = NULL;
	if (!no || !all || !off) { free(no); free(all); free(off); return -1; }
	for (size_t c = 0; c < L->nc; c++) {
		if (!s->spans[c]) continue;
		for (int *q = s->spans[c]; *q >= 0; q++) {
			if ((size_t)*q >= ns) continue;
			all[*q]++;
			if (L->cps[c] != ' ') no[*q]++;
		}
	}
	off[0] = 0;
	for (size_t i = 0; i < ns; i++) off[i + 1] = off[i] + (size_t)no[i];
	own = malloc((off[ns] + 1) * sizeof *own);
	fill = calloc(ns, sizeof *fill);
	if (!own || !fill) { free(own); free(fill); free(no); free(all); free(off); return -1; }
	for (size_t c = 0; c < L->nc; c++) {
		if (!s->spans[c] || L->cps[c] == ' ') continue;
		for (int *q = s->spans[c]; *q >= 0; q++)
			if ((size_t)*q < ns) own[off[*q] + (size_t)fill[*q]++] = (int)c;
	}
	free(fill);
	size_t tot = 0;
	for (size_t i = 0; i < ns; i++) tot += s->strokes[i].n;
	lab = malloc((tot ? tot : 1) * sizeof *lab);
	if (!lab) { free(own); free(no); free(all); free(off); return -1; }
	size_t o = 0;
	for (size_t i = 0; i < ns; i++) {
		const struct hw_ink *k = &s->strokes[i];
		double total = 0;
		for (size_t p = 1; p < k->n; p++) total += hypot(k->x[p] - k->x[p - 1], k->y[p] - k->y[p - 1]);
		double cum = 0;
		for (size_t p = 0; p < k->n; p++) {
			if (p) cum += hypot(k->x[p] - k->x[p - 1], k->y[p] - k->y[p - 1]);
			int c = -1;
			if (no[i] == 1) c = own[off[i]];
			else if (no[i] > 1) {
				int part = total > 0 ? (int)floor(cum / total * no[i]) : 0;
				if (part >= no[i]) part = no[i] - 1;
				c = own[off[i] + (size_t)part];
			}
			lab[o++] = c;
		}
	}
	/* baseline: the median over the small letters of the bottom of their points (y down: the larger y);
	 * x-height: the median over the small letters with strokes of their own of the height of those strokes */
	struct dv bs = { 0 }, hs = { 0 };
	for (int pass = 0; pass < 2; pass++) {
		bs.n = 0;
		double *y1 = malloc(L->nc * sizeof *y1);
		if (!y1) { free(own); free(no); free(all); free(off); free(lab); free(hs.v); free(bs.v); return -1; }
		for (size_t c = 0; c < L->nc; c++) y1[c] = -INFINITY;
		o = 0;
		for (size_t i = 0; i < ns; i++)
			for (size_t p = 0; p < s->strokes[i].n; p++, o++)
				if (lab[o] >= 0 && s->strokes[i].y[p] > y1[lab[o]]) y1[lab[o]] = s->strokes[i].y[p];
		for (size_t c = 0; c < L->nc; c++)
			if (y1[c] > -INFINITY && hw_gen_is_xlet(L->cps[c])) dpush(&bs, y1[c]);
		free(y1);
		if (!pass) {
			for (size_t c = 0; c < L->nc; c++) {
				if (!hw_gen_is_xlet(L->cps[c]) || !s->spans[c]) continue;
				int alone = 1, any = 0;
				double lo = INFINITY, hi = -INFINITY;
				for (int *q = s->spans[c]; *q >= 0; q++) {
					if ((size_t)*q >= ns || all[*q] != 1) { alone = 0; break; }
					for (size_t p = 0; p < s->strokes[*q].n; p++) {
						double yy = s->strokes[*q].y[p];
						if (yy < lo) lo = yy;
						if (yy > hi) hi = yy;
						any = 1;
					}
				}
				if (alone && any) dpush(&hs, hi - lo);
			}
			/* the recognizer's alignment labels the strokes several characters share (genal.h); it reads
			 * the ink at the line's x-height and baseline as the arc-length labels give them */
			double xh0 = hw_gen_median(hs.v, hs.n), b0 = hw_gen_median(bs.v, bs.n);
			int **al = calloc(ns, sizeof *al);
			if (!al) { free(own); free(no); free(all); free(off); free(lab); free(hs.v); free(bs.v); return -1; }
			int na = hw_gen_align_labels(s, L->cps, L->nc, own, off, xh0, b0, al);
			size_t o2 = 0;
			for (size_t i = 0; i < ns; i++) {
				if (al[i] && na > 0)
					for (size_t p = 0; p < s->strokes[i].n; p++) lab[o2 + p] = own[off[i] + (size_t)al[i][p]];
				o2 += s->strokes[i].n;
				free(al[i]);
			}
			free(al);
			if (na < 0) { free(own); free(no); free(all); free(off); free(lab); free(hs.v); free(bs.v); return -1; }
			if (na == 0) break;
		}
	}
	L->base = hw_gen_median(bs.v, bs.n);
	double xh = hw_gen_median(hs.v, hs.n);
	L->xh = xh > 0 ? xh : NAN;
	free(bs.v); free(hs.v);
	off[0] = 0;
	for (size_t i = 0; i < ns; i++) off[i + 1] = off[i] + s->strokes[i].n;
	bars_to_their_letters(s, L, off, L->xh, lab);
	free(own); free(no); free(all); free(off);
	L->r = (struct rpts){ 0 };
	L->use = 1;
	o = 0;
	for (size_t i = 0; i < ns; i++)
		for (size_t p = 0; p < s->strokes[i].n; p++, o++)
			if (rpush(&L->r, s->strokes[i].x[p], s->strokes[i].y[p], lab[o], p + 1 == s->strokes[i].n)) { free(lab); return -1; }
	free(lab);
	return 0;
}

void hw_gen_sline_free(struct sline *L)
{
	free(L->cps); free(L->r.x); free(L->r.y); free(L->r.lab); free(L->r.end);
}

struct cacc { struct hw_gen_chunk *c; size_t n, cap; };

static int cacc_add(struct cacc *a, const struct hw_gen_chunk *c)
{
	if (a->n == a->cap) {
		size_t nc = a->cap ? a->cap * 2 : 16;
		struct hw_gen_chunk *p = realloc(a->c, nc * sizeof *p);
		if (!p) return -1;
		a->c = p; a->cap = nc;
	}
	a->c[a->n++] = *c;
	return 0;
}

static void chunk_free1(struct hw_gen_chunk *c) { free(c->x); free(c->y); free(c->end); free(c->k); free(c->cp); free(c->spb); }

int hw_gen_row_points(const struct sline *L, double step, struct rpts *out)
{
	struct rpts rs = *out;
	int rc = 0;
	/* the strokes with a character, in the order of their first character (as the preparation orders them), into the
	 * frame (x-heights, y up from the baseline, x from the leftmost point) and resampled */
	{
		size_t nst = 0;
		for (size_t i = 0; i < L->r.n; i++) nst += L->r.end[i];
		if (L->r.n && !L->r.end[L->r.n - 1]) nst++;
		size_t *beg = malloc((nst + 1) * sizeof *beg), *ord = malloc((nst + 1) * sizeof *ord);
		int *mn = malloc((nst + 1) * sizeof *mn);
		if (!beg || !ord || !mn) { free(beg); free(ord); free(mn); return -1; }
		size_t k = 0, a = 0, nk = 0;
		double x0 = INFINITY;
		for (size_t i = 0; i < L->r.n; i++) {
			if (!L->r.end[i] && i + 1 < L->r.n) continue;
			int m = INT_MAX;
			for (size_t p = a; p <= i; p++) if (L->r.lab[p] >= 0 && L->r.lab[p] < m) m = L->r.lab[p];
			beg[k] = a; mn[k] = m; k++;
			if (m != INT_MAX) for (size_t p = a; p <= i; p++) if (L->r.x[p] < x0) x0 = L->r.x[p];
			a = i + 1;
		}
		beg[k] = L->r.n;
		for (size_t i = 0; i < k; i++) if (mn[i] != INT_MAX) ord[nk++] = i;
		/* stable insertion sort by first character */
		for (size_t i = 1; i < nk; i++) {
			size_t v = ord[i], j = i;
			while (j && mn[ord[j - 1]] > mn[v]) { ord[j] = ord[j - 1]; j--; }
			ord[j] = v;
		}
		int run = -1;
		for (size_t u = 0; u < nk && !rc; u++) {
			size_t b0 = beg[ord[u]], b1 = beg[ord[u] + 1], n = b1 - b0;
			double *px = malloc(n * sizeof *px), *py = malloc(n * sizeof *py);
			int *pl = malloc(n * sizeof *pl);
			if (!px || !py || !pl) { free(px); free(py); free(pl); rc = -1; break; }
			for (size_t p = 0; p < n; p++) {
				size_t q = b0 + p;
				int l = L->r.lab[q];
				if (l < 0) {                     /* a point without: the nearest one with (the first of the nearest) */
					size_t best = 0, bd = (size_t)-1;
					for (size_t t = 0; t < n; t++) {
						if (L->r.lab[b0 + t] < 0) continue;
						size_t dd = t > p ? t - p : p - t;
						if (dd < bd) { bd = dd; best = t; }
					}
					l = L->r.lab[b0 + best];
				}
				px[p] = (L->r.x[q] - x0) / L->xh; py[p] = (L->base - L->r.y[q]) / L->xh; pl[p] = l;
			}
			rc = resample_stroke(&rs, px, py, pl, n, step, &run);
			free(px); free(py); free(pl);
		}
		free(beg); free(ord); free(mn);
	}
	*out = rs;
	return rc;
}

/* the sample's points normalized and resampled, then grouped into chunks (hw_gen_chunks) */
static int sample_chunks(const struct hw_gen *g, struct sline *L, struct cacc *acc)
{
	struct rpts rs = { 0 };
	int rc = 0;
	if (hw_gen_row_points(L, g->r.step, &rs)) { free(rs.x); free(rs.y); free(rs.lab); free(rs.end); return -1; }
	const int maxc = (int)g->r.ref_chars, maxp = (int)g->r.ref_points;
	int *cnt = calloc(L->nc, sizeof *cnt), *pos = malloc(L->nc * sizeof *pos);
	if (!cnt || !pos) { free(cnt); free(pos); rc = -1; goto out; }
	for (size_t i = 0; i < rs.n; i++) cnt[rs.lab[i]]++;
	size_t c = 0;
	int *gidx = malloc((L->nc + 1) * sizeof *gidx);
	unsigned char *gws = malloc(L->nc + 1);      /* 1: the character starts a word (a run) of the group, not its first */
	size_t ng = 0;
	int gpts = 0;
	if (!gidx || !gws) { free(gidx); free(gws); free(cnt); free(pos); rc = -1; goto out; }
	for (;;) {
		/* the next run (a, b): characters the generator writes, not a space */
		int have = 0;
		size_t a = c, b = c;
		while (c < L->nc) {
			int ok = L->cps[c] != ' ' && hw_gen_class(g, L->cps[c]);
			if (ok) { if (!have) { have = 1; a = c; } b = c + 1; c++; }
			else { c++; if (have) break; }
		}
		int closing = !have;
		int rp = 0, rl = 0;
		if (have) {
			for (size_t q = a; q < b; q++) rp += cnt[q];
			rl = (int)(b - a);
			if (rl > maxc || rp > maxp) continue;
			if (ng && ((int)ng + rl > maxc || gpts + rp > maxp)) closing = 2;
		}
		if ((closing == 1 || closing == 2) && ng) {
			/* the group in gidx[0 .. ng) becomes a chunk */
			for (size_t q = 0; q < L->nc; q++) pos[q] = -1;
			for (size_t q = 0; q < ng; q++) pos[gidx[q]] = (int)q;
			size_t n = 0;
			for (size_t i = 0; i < rs.n; i++) if (pos[rs.lab[i]] >= 0) n++;
			if (n >= 2) {
				struct hw_gen_chunk ch = { 0 };
				ch.n = n; ch.nchars = ng;
				ch.x = malloc(n * 4); ch.y = malloc(n * 4); ch.end = malloc(n); ch.k = malloc(n * sizeof(int));
				ch.cp = malloc(ng * 4);
				ch.spb = malloc(ng);
				if (!ch.x || !ch.y || !ch.end || !ch.k || !ch.cp || !ch.spb) { chunk_free1(&ch); rc = -1; break; }
				size_t j = 0, prev = 0;
				int run = 0, last = -1, distinct = 0;
				double xmin = INFINITY;
				for (size_t i = 0; i < rs.n; i++) if (pos[rs.lab[i]] >= 0 && rs.x[i] < xmin) xmin = rs.x[i];
				for (size_t i = 0; i < rs.n; i++) {
					int p = pos[rs.lab[i]];
					if (p < 0) continue;
					if (p > run) run = p;
					if (run != last) { distinct++; last = run; }
					ch.k[j] = run;
					ch.x[j] = (float)(rs.x[i] - xmin); ch.y[j] = (float)rs.y[i];
					ch.end[j] = rs.end[i];
					if (j && i - prev > 1) ch.end[j - 1] = 1;
					prev = i; j++;
				}
				ch.end[n - 1] = 1;
				for (size_t q = 0; q < ng; q++) { ch.cp[q] = L->cps[gidx[q]]; ch.spb[q] = gws[q]; }
				if (ch.k[0] != 0 || distinct != (int)ng) chunk_free1(&ch);
				else if (cacc_add(acc, &ch)) { chunk_free1(&ch); rc = -1; break; }
			}
			ng = 0; gpts = 0;
		}
		if (!have) break;
		for (size_t q = a; q < b; q++) { gws[ng] = (q == a && ng > 0); gidx[ng++] = (int)q; }
		gpts += rp;
	}
	free(gidx); free(gws); free(cnt); free(pos);
out:
	free(rs.x); free(rs.y); free(rs.lab); free(rs.end);
	return rc;
}

long hw_gen_chunks(const struct hw_gen *g, const struct hw_sample *s, size_t ns, struct hw_gen_chunk **out, double *xh,
		   char *err, size_t errlen)
{
	*out = NULL;
	if (xh) *xh = NAN;
	if (g->l2) { snprintf(err, errlen, "a generator of architecture 2 has no reference chunks"); return -1; }
	struct sline *L = calloc(ns ? ns : 1, sizeof *L);
	struct cacc acc = { 0 };
	struct dv xs = { 0 };
	long ret = -1;
	if (!L) { snprintf(err, errlen, "out of memory"); return -1; }
	for (size_t i = 0; i < ns; i++) {
		if (hw_gen_sample_points(&s[i], &L[i])) { snprintf(err, errlen, "out of memory"); goto done; }
		if (L[i].use && L[i].xh > 0 && isfinite(L[i].xh) && dpush(&xs, L[i].xh)) { snprintf(err, errlen, "out of memory"); goto done; }
	}
	/* the writer's x-height: the median over the samples of theirs; the unit of the model's frame */
	double wxh = hw_gen_median(xs.v, xs.n);
	if (!(wxh > 0) || !isfinite(wxh)) { snprintf(err, errlen, "no reference ink the generator can use (lines with small letters and their strokes per character)"); goto done; }
	for (size_t i = 0; i < ns; i++) {
		if (!L[i].use || !isfinite(L[i].base)) continue;
		L[i].xh = wxh;
		if (sample_chunks(g, &L[i], &acc)) { snprintf(err, errlen, "out of memory"); goto done; }
	}
	if (!acc.n) { snprintf(err, errlen, "no reference ink the generator can use (lines with small letters and their strokes per character)"); goto done; }
	*out = acc.c;
	if (xh) *xh = wxh;
	ret = (long)acc.n;
	acc.c = NULL;
done:
	hw_gen_chunks_free(acc.c, acc.n);
	for (size_t i = 0; i < ns; i++) hw_gen_sline_free(&L[i]);
	free(L); free(xs.v);
	return ret;
}

/* ------------------------------------------------------------------ the style */

static int cls_of(unsigned c)
{
	if (c >= 'A' && c <= 'Z') return 1;
	if (c < 128 && c && strchr("bdfhklt", (int)c)) return 2;
	if (c >= '0' && c <= '9') return 3;
	if (c < 128 && c && strchr("gjpqy", (int)c)) return 4;
	if (c < 128 && c && strchr("acemnorsuvwxz", (int)c)) return 5;
	return 0;
}

/* the slant of a piece of ink: the median of dx/dy over its steep downward steps (dy < 0, |dy| > 2 |dx|, within a stroke);
 * the writer's slant of the descriptor is the median of this over the reference chunks. 0 steps (NAN) below 9 points. */
double hw_gen_slant(const float *x, const float *y, const unsigned char *end, size_t n, size_t *nsteps)
{
	struct dv v = { 0 };
	size_t s0 = 0;
	if (nsteps) *nsteps = 0;
	if (n <= 8) return NAN;
	for (size_t i = 0; i < n; i++) {
		if (!end[i] && i + 1 < n) continue;
		for (size_t j = s0 + 1; j <= i; j++) {
			double dx = (double)x[j] - x[j - 1], dy = (double)y[j] - y[j - 1];
			if (dy < 0 && fabs(dy) > 2 * fabs(dx) && dpush(&v, dx / dy)) { free(v.v); return NAN; }
		}
		s0 = i + 1;
	}
	double r = v.n ? hw_gen_median(v.v, v.n) : NAN;
	if (nsteps) *nsteps = v.n;
	free(v.v);
	return r;
}

/* the writer's measured proportions (the descriptor, 13 numbers) from the reference chunks */
static int descriptor(const struct hw_gen_chunk *C, size_t nc, float *out)
{
	struct dv h[6] = { { 0 } }, lw = { 0 }, dd = { 0 }, sl = { 0 };
	int rc = 0;
	for (size_t ci = 0; ci < nc && !rc; ci++) {
		const struct hw_gen_chunk *c = &C[ci];
		size_t a = 0;
		while (a < c->n) {
			size_t b = a + 1;
			while (b < c->n && c->k[b] == c->k[a]) b++;
			int cl = cls_of(c->cp[c->k[a]]);
			if (cl) {
				double ymax = -INFINITY, ymin = INFINITY, xmax = -INFINITY, xmin = INFINITY;
				for (size_t i = a; i < b; i++) {
					if (c->y[i] > ymax) ymax = c->y[i];
					if (c->y[i] < ymin) ymin = c->y[i];
					if (c->x[i] > xmax) xmax = c->x[i];
					if (c->x[i] < xmin) xmin = c->x[i];
				}
				rc |= dpush(&h[cl], ymax);
				if (cl == 5) rc |= dpush(&lw, xmax - xmin);
				if (cl == 4) rc |= dpush(&dd, ymin < 0 ? -ymin : 0);
			}
			a = b;
		}
		size_t nst = 0;
		double sc = hw_gen_slant(c->x, c->y, c->end, c->n, &nst);
		if (nst) rc |= dpush(&sl, sc);
	}
	if (rc) { for (int i = 0; i < 6; i++) free(h[i].v); free(lw.v); free(dd.v); free(sl.v); return -1; }
	size_t n_low = h[5].n, n_cap = h[1].n, n_asc = h[2].n, n_dig = h[3].n, n_desc = h[4].n, n_sl = sl.n;
	double low_h = hw_gen_median(h[5].v, h[5].n), low_w = hw_gen_median(lw.v, lw.n), cap_h = hw_gen_median(h[1].v, h[1].n),
	       asc_h = hw_gen_median(h[2].v, h[2].n), dig_h = hw_gen_median(h[3].v, h[3].n), desc_d = hw_gen_median(dd.v, dd.n),
	       slant = hw_gen_median(sl.v, sl.n);
	for (int i = 0; i < 6; i++) free(h[i].v);
	free(lw.v); free(dd.v); free(sl.v);
	const unsigned MINN = 5;
	double low = (n_low >= MINN && isfinite(low_h) && low_h > 0.2) ? low_h : 1.0;
	for (int i = 0; i < HW_GEN_NDSC; i++) out[i] = 0;
	out[0] = (float)log(low);
	if (n_cap >= MINN && cap_h > 0) { out[1] = (float)log(cap_h / low); out[6] = 1; }
	if (n_asc >= MINN && asc_h > 0) {
		double a2 = asc_h > 1 ? 1 + (asc_h - 1) : asc_h;
		out[2] = (float)log((a2 > 0.2 ? a2 : 0.2) / low); out[7] = 1;
	}
	if (n_dig >= MINN && dig_h > 0) { out[3] = (float)log(dig_h / low); out[8] = 1; }
	if (n_desc >= MINN && desc_d > 0.02) { out[4] = (float)log(desc_d / low); out[9] = 1; }
	if (n_low >= MINN && low_w > 0.05) { out[5] = (float)log(low_w); out[10] = 1; }
	if (n_sl >= MINN && isfinite(slant)) { out[11] = (float)slant; out[12] = 1; }
	return 0;
}

int hw_gen_style_chunks(const struct hw_gen *g, const struct hw_gen_chunk *C, size_t nc, struct hw_gen_style *out,
			char *err, size_t errlen)
{
	const int wd = (int)g->c.wdim;
	memset(out, 0, sizeof *out);
	if (g->l2) { snprintf(err, errlen, "a generator of architecture 2 has no style vector"); return -1; }
	if (!nc) { snprintf(err, errlen, "no reference ink"); return -1; }
	float tot[HW_GEN_MAXW] = { 0 }, sum[HW_GEN_MAXW];
	double cnt = 0;
	size_t a = 0;
	while (a < nc) {
		size_t b = a, np = 0;
		while (b < nc && (b == a || np + C[b].n <= (size_t)g->r.enc_points)) { np += C[b].n; b++; }
		float *x = malloc(np * 4 * sizeof *x), *re = malloc(np * sizeof *re);
		int *cid = malloc(np * sizeof *cid);
		if (!x || !re || !cid) { free(x); free(re); free(cid); snprintf(err, errlen, "out of memory"); return -1; }
		size_t o = 0;
		for (size_t ci = a; ci < b; ci++) {
			const struct hw_gen_chunk *c = &C[ci];
			float px = 0, py = 0;
			for (size_t i = 0; i < c->n; i++, o++) {
				x[o * 4] = c->x[i] - px; x[o * 4 + 1] = c->y[i] - py;
				x[o * 4 + 2] = i ? (float)c->end[i - 1] : 1.f;
				x[o * 4 + 3] = c->y[i];
				px = c->x[i]; py = c->y[i];
				cid[o] = hw_gen_class(g, c->cp[c->k[i]]);
				re[o] = (i + 1 == c->n || c->k[i + 1] != c->k[i]) ? 1.f : 0.f;
			}
		}
		double n = 0;
		int rc = enc_sum(g, x, cid, re, (long)np, sum, &n);
		free(x); free(re); free(cid);
		if (rc) { snprintf(err, errlen, "out of memory"); return -1; }
		/* the segment's pooled estimate (mean over its characters) weighted by their number */
		for (int j = 0; j < wd; j++) tot[j] += (sum[j] / (float)(n > 1 ? n : 1)) * (float)n;
		cnt += n;
		a = b;
	}
	for (int j = 0; j < wd; j++) out->w[j] = (tot[j] / (float)cnt) * g->bn_s[j] + g->bn_t[j];
	if (descriptor(C, nc, out->dsc)) { snprintf(err, errlen, "out of memory"); return -1; }
	out->nchunks = (unsigned)nc;
	for (size_t i = 0; i < nc; i++) { out->nchars += (unsigned)C[i].nchars; out->npoints += (unsigned)C[i].n; }
	return 0;
}

void hw_gen_style_free(struct hw_gen_style *st)
{
	if (!st) return;
	hw_gen2_style_free(st->line);
	st->line = NULL;
}

int hw_gen_style(const struct hw_gen *g, const struct hw_sample *s, size_t ns, struct hw_gen_style *out, char *err,
		 size_t errlen)
{
	if (g->l2) return hw_gen2_style(g, s, ns, out, err, errlen);
	struct hw_gen_chunk *c;
	double xh;
	long n = hw_gen_chunks(g, s, ns, &c, &xh, err, errlen);
	if (n < 0) return -1;
	int rc = hw_gen_style_chunks(g, c, (size_t)n, out, err, errlen);
	if (!rc) { out->xh = xh; out->gap = g->r.gap; }
	hw_gen_chunks_free(c, (size_t)n);
	return rc;
}

/* ------------------------------------------------------------------ drafts */

void hw_gen_drafts_free(struct hw_gen_draft *d, size_t n)
{
	if (!d) return;
	for (size_t i = 0; i < n; i++) { free(d[i].x); free(d[i].y); free(d[i].end); free(d[i].ch); free(d[i].per); free(d[i].cpt); free(d[i].cfirst); free(d[i].clast); }
	free(d);
}

struct tchunk { int first, n; int c[HW_GEN_MAXNC]; int spb[HW_GEN_MAXNC]; };   /* text indices, classes in c */
#define STREAM_BATCH 8

/* ---- streaming: the chunks decode in groups of consecutive words (a batch decodes the same as each word alone, and
 * costs little more than one, as the weights are read once for all of them); the points are handed out in text
 * order, a few at a time: the first unfinished chunk's as they come, the later ones' held until their turn */

struct sctx {
	const struct hw_gen_opts *o;
	const struct tchunk *tc;
	int np, nchunks, ngroup;
	int base;                       /* the group's first chunk */
	int cur;                        /* the chunk being handed out, in the group */
	size_t sent;                    /* points of its run handed out or dropped (the primer's) */
	const struct hw_gen_run *r[HW_GEN_MAXB];
	int stopped;
	float x[STREAM_BATCH], y[STREAM_BATCH];
	unsigned char end[STREAM_BATCH];
	int ch[STREAM_BATCH];
};

/* hands out what can go: stops (1) when the consumer says so; `final`: the decoding is over, every run is complete */
static int stream_advance(struct sctx *s, int ngroup, int final)
{
	while (s->cur < ngroup && s->r[s->cur]) {
		const struct hw_gen_run *u = s->r[s->cur];
		int c = s->base + s->cur, fin = final || u->done;
		while (s->sent < u->n && (fin || u->n - s->sent >= STREAM_BATCH)) {
			size_t m = 0;
			while (m < STREAM_BATCH && s->sent < u->n) {
				size_t i = s->sent++;
				if (u->k[i] < s->np) continue;
				s->x[m] = u->x[i]; s->y[m] = u->y[i]; s->end[m] = u->end[i];
				s->ch[m] = s->tc[c].c[u->k[i] - s->np];
				m++;
			}
			if (m) {
				struct hw_gen_emit e = { HW_GEN_EMIT_POINTS, c, s->nchunks, 1, m, s->x, s->y, s->end, s->ch, 0, 0, NAN };
				if (s->o->stream(s->o->stream_arg, &e)) { s->stopped = 1; return 1; }
			}
		}
		if (!fin) return 0;
		struct hw_gen_emit e = { HW_GEN_EMIT_CHUNK, c, s->nchunks, 0, 0, NULL, NULL, NULL, NULL, 0, 0, NAN };
		size_t a = 0;
		while (a < u->n && u->k[a] < s->np) a++;
		if (u->n - a >= 2) {
			float xmin = INFINITY, xmax = -INFINITY;
			for (size_t i = a; i < u->n; i++) { if (u->x[i] < xmin) xmin = u->x[i]; if (u->x[i] > xmax) xmax = u->x[i]; }
			e.ok = 1; e.xmin = xmin; e.xmax = xmax;
		}
		if (s->o->stream(s->o->stream_arg, &e)) { s->stopped = 1; return 1; }
		s->cur++;
		s->sent = 0;
	}
	return 0;
}

static int stream_step(void *arg, const struct hw_gen_run *u)
{
	struct sctx *s = arg;
	s->r[u->job] = u;
	return stream_advance(s, s->ngroup, 0);
}

int hw_gen_draw(const struct hw_gen *g, const struct hw_gen_style *style, const char *text,
		const struct hw_gen_opts *opts, struct hw_gen_draft **out, char *err, size_t errlen)
{
	*out = NULL;
	if (g->l2) return hw_gen2_draw(g, style, text, opts, out, err, errlen);
	const struct hw_gen_recipe *r = &g->r;
	int nd = opts->drafts;
	if (nd < 1 || nd > 4096) { snprintf(err, errlen, "drafts: 1 to 4096"); return -1; }
	size_t tl = strlen(text);
	unsigned *cps = malloc((tl + 1) * sizeof *cps);
	if (!cps) { snprintf(err, errlen, "out of memory"); return -1; }
	size_t nch = hw_utf8_decode(text, cps, tl + 1);
	int primer[16], np = 0;
	{
		const char *pr = opts->primer ? opts->primer : r->primer;
		unsigned pc[16];
		size_t m = hw_utf8_decode(pr, pc, 16);
		for (size_t i = 0; i < m; i++) {
			if (!(primer[np] = hw_gen_class(g, pc[i]))) { free(cps); snprintf(err, errlen, "the primer has a character the generator can't write"); return -1; }
			np++;
		}
	}
	/* words (indices into the text), one chunk each */
	struct tchunk *tc = NULL;
	size_t ntc = 0, tcap = 0;
	int ret = -1;
	struct hw_gen_job *jobs = NULL;
	struct hw_gen_run *runs = NULL;
	struct hw_gen_draft *dr = NULL;
	for (size_t i = 0; i < nch; i++) {
		if (cps[i] != ' ' && !hw_gen_class(g, cps[i])) {
			snprintf(err, errlen, "the generator can't write U+%04X", cps[i]);
			goto done;
		}
	}
	for (size_t i = 0; i < nch;) {
		if (cps[i] == ' ') { i++; continue; }
		size_t j = i;
		while (j < nch && cps[j] != ' ') j++;
		int wl = (int)(j - i);
		if (wl + np > HW_GEN_MAXNC - 2) { snprintf(err, errlen, "a word of %d characters doesn't fit", wl); goto done; }
		/* One word, one chunk: the model draws a space between words too narrow, so the gap is left to the spacing
		 * step (the person's own word gaps in genq, gen.gap in hw_gen_draw). A word longer than gen_chars is a chunk
		 * of its own as it always was (an error only above HW_GEN_MAXNC - 2 less the primer). */
		if (ntc == tcap) {
			tcap = tcap ? tcap * 2 : 8;
			struct tchunk *p = realloc(tc, tcap * sizeof *p);
			if (!p) { snprintf(err, errlen, "out of memory"); goto done; }
			tc = p;
		}
		struct tchunk *cur = &tc[ntc++];
		cur->n = 0;
		for (size_t q = i; q < j; q++) {
			cur->c[cur->n] = (int)q;
			cur->spb[cur->n] = 0;
			cur->n++;
		}
		i = j;
	}
	if (!ntc) { snprintf(err, errlen, "nothing to write"); goto done; }
	size_t nj = (size_t)nd * ntc;
	jobs = calloc(nj, sizeof *jobs);
	dr = calloc((size_t)nd, sizeof *dr);
	if (!jobs || !dr) { snprintf(err, errlen, "out of memory"); goto done; }
	for (int d = 0; d < nd; d++)
		for (size_t c = 0; c < ntc; c++) {
			struct hw_gen_job *j = &jobs[(size_t)d * ntc + c];
			const struct tchunk *t = &tc[c];
			j->nc = np + t->n;
			for (int q = 0; q < np; q++) { j->ids[q] = primer[q]; j->spb[q] = 0; }
			for (int q = 0; q < t->n; q++) { j->ids[np + q] = hw_gen_class(g, cps[t->c[q]]); j->spb[np + q] = t->spb[q]; }
			if (np) j->spb[np] = 1;
			j->spb[j->nc] = 1;
			memcpy(j->w, style->w, sizeof j->w);
			memcpy(j->dsc, style->dsc, sizeof j->dsc);
			uint64_t dn = (uint64_t)(opts->first + d);
			j->stream = opts->seed * 0x9e3779b97f4a7c15ULL ^ (dn + 1) * 0xbf58476d1ce4e5b9ULL ^ (c + 1) * 0x94d049bb133111ebULL;
		}
	struct hw_gen_params p = { opts->bias >= 0 ? opts->bias : r->bias, opts->adv >= 0 ? opts->adv : r->adv,
				   opts->pen >= 0 ? opts->pen : r->pen, opts->maxpc > 0 ? opts->maxpc : (int)r->maxpc,
				   opts->trace != NULL, NULL, NULL };
	if (opts->stream) {
		/* streamed: groups of consecutive chunks, handed out in text order while they decode; what is returned is
		 * what was handed out */
		if (nd != 1) { snprintf(err, errlen, "a stream is one draft"); goto done; }
		runs = calloc(nj, sizeof *runs);
		if (!runs) { snprintf(err, errlen, "out of memory"); goto done; }
		int grp = opts->group < 1 ? 8 : opts->group > HW_GEN_MAXB ? HW_GEN_MAXB : opts->group;
		struct sctx sc;
		memset(&sc, 0, sizeof sc);
		sc.o = opts; sc.tc = tc; sc.np = np; sc.nchunks = (int)ntc;
		p.step = stream_step; p.step_arg = &sc;
		for (size_t c0 = 0; c0 < ntc; c0 += (size_t)grp) {
			size_t n = ntc - c0 < (size_t)grp ? ntc - c0 : (size_t)grp;
			struct hw_gen_run *grun = NULL;
			sc.base = (int)c0; sc.cur = 0; sc.sent = 0; sc.ngroup = (int)n;
			memset(sc.r, 0, sizeof sc.r);
			if (hw_gen_decode(g, &jobs[c0], n, &p, opts->threads, &grun)) { snprintf(err, errlen, "out of memory"); goto done; }
			memcpy(&runs[c0], grun, n * sizeof *grun);
			free(grun);
			for (size_t i = 0; i < n; i++) sc.r[i] = &runs[c0 + i];
			if (sc.stopped || stream_advance(&sc, (int)n, 1)) { snprintf(err, errlen, "stopped"); goto done; }
		}
	} else if (hw_gen_decode(g, jobs, nj, &p, opts->threads, &runs)) { snprintf(err, errlen, "out of memory"); goto done; }
	for (int d = 0; d < nd; d++) {
		struct hw_gen_draft *o = &dr[d];
		o->nchars = nch;
		o->per = calloc(nch ? nch : 1, sizeof *o->per);
		size_t cap = 0;
		for (size_t c = 0; c < ntc; c++) cap += runs[(size_t)d * ntc + c].n;
		o->x = malloc((cap + 1) * 4); o->y = malloc((cap + 1) * 4); o->end = malloc(cap + 1); o->ch = malloc((cap + 1) * sizeof(int));
		if (!o->per || !o->x || !o->y || !o->end || !o->ch) { snprintf(err, errlen, "out of memory"); goto done; }
		o->ok = 1;
		o->nchunks = ntc;
		o->cpt = calloc(ntc + 1, sizeof *o->cpt); o->cfirst = calloc(ntc + 1, sizeof *o->cfirst); o->clast = calloc(ntc + 1, sizeof *o->clast);
		if (!o->cpt || !o->cfirst || !o->clast) { snprintf(err, errlen, "out of memory"); goto done; }
		double cursor = 0;
		for (size_t c = 0; c < ntc; c++) {
			const struct hw_gen_run *u = &runs[(size_t)d * ntc + c];
			size_t a = 0;
			o->cpt[c] = (int)o->n; o->cfirst[c] = tc[c].c[0]; o->clast[c] = tc[c].c[tc[c].n - 1] + 1;
			while (a < u->n && u->k[a] < np) a++;
			if (u->n - a < 2) { o->ok = 0; o->cpt[c + 1] = (int)o->n; continue; }
			double xmin = INFINITY, xmax = -INFINITY;
			for (size_t i = a; i < u->n; i++) { if (u->x[i] < xmin) xmin = u->x[i]; if (u->x[i] > xmax) xmax = u->x[i]; }
			for (size_t i = a; i < u->n; i++) {
				o->x[o->n] = (float)(u->x[i] - xmin + cursor);
				o->y[o->n] = u->y[i];
				o->end[o->n] = u->end[i];
				int ci = tc[c].c[u->k[i] - np];
				o->ch[o->n] = ci;
				o->per[ci]++;
				o->n++;
			}
			cursor = xmax - xmin + cursor + r->gap;
			o->cpt[c + 1] = (int)o->n;
		}
		if (!o->n) o->ok = 0;
		if (opts->trace) {
			for (size_t c = 0; c < ntc; c++) {
				const struct hw_gen_job *j = &jobs[(size_t)d * ntc + c];
				const struct hw_gen_run *u = &runs[(size_t)d * ntc + c];
				struct hw_gen_trace_job tj = { opts->first + d, (int)c, j->nc, u->steps, j->ids, j->spb, u->u, u->z, u->o, u->fl, NULL, NULL, NULL, 0, 0, NULL, NULL, NULL, NULL };
				opts->trace(opts->trace_arg, &tj);
			}
		}
	}
	*out = dr;
	dr = NULL;
	ret = 0;
done:
	hw_gen_drafts_free(dr, (size_t)nd);
	hw_gen_runs_free(runs, ntc * (size_t)nd);
	free(jobs); free(tc); free(cps);
	return ret;
}
