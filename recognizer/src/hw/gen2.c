// SPDX-License-Identifier: GPL-2.0-or-later
// The generator's architecture 2 (docs/generator.md, "Architecture 2"): the line decoder with reference tokens and a
// letter plan, in plain C (float32, GCC vector extensions; the plan in double). Its torch reference is
// train/src/glassine_train/genline.py. The decoder is conditioned on the writer's style as in Kotani, Tellex and
// Tompkin, "Generating Handwriting via Decoupled Style Descriptors", ECCV 2020 (own implementation).
//
//   style: the person's reference lines in the model's frame (gen.c's preparation, whole lines) -> a token per character
//          (a bidirectional GRU over its points and 14 measures of it, an MLP, the character's embedding), their keys
//          and values for the two reference attentions, and the planner's pools
//   draft: a text -> lines of whole words -> per line the plan -> the decoder, B lines in lockstep; per step layer 1
//          (an LSTM), attention over all tokens, over the tokens of the letter being drawn and over the text around
//          the pointer, layer 2 (an LSTM over all of them), a mixture of 20 bivariate normals over the next move; the
//          pointer and the pen follow the plan
// A line's result does not depend on the batch it ran in or on the number of threads: every sum has one fixed order.
#include <errno.h>
#include <math.h>
#include <pthread.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "gen.h"
#include "gen_int.h"
#include "genmat.h"
#include "model.h"

#define NDI 12                  /* step inputs */
#define NPL 12                  /* plan inputs */
#define NDY (NDI + NPL)         /* the inputs of a step that change: step and plan inputs */
#define NSTMAX (3 * 256 + 12)   /* the inputs of a step that are the letter's: three embeddings, 8 + 4 measures */
#define NIF 14                  /* a token's measures */
#define NPF 5                   /* a token's point features */
#define MAXS2 128               /* characters of a line */
#define KINMAX 4
#define HMAX 16
#define MAXNMIX2 64
#define BIGP 1e6f
#define NREC 16

struct gen2 {
	int d, ce, gh, h1, h2, H, dh, nmix, nclass, kin, win, nst;
	float bias, samebias, sig_min, sig_max, sc, step, gap;
	int cap, maxch, line_chars, minpool;
	float rec[NREC];
	float *mem;                     /* the file's floats */
	/* the token encoder */
	const float *gih[2], *gbih[2], *gbhh[2];
	struct mat ghh[2];
	const float *tcemb, *tok0b, *tok2b, *null, *gnull, *wbias;
	struct mat tok0, tok2, rk, rv, gk, gv;
	const float *rkb, *rvb, *gkb, *gvb;
	/* the decoder: gate rows unit-major (unit j, gate i f g o at 4 j + gate) */
	const float *cemb, *xinb;
	struct mat xst;                 /* d x nst: the letter's part of the input layer */
	struct mat l1x, l2x;            /* 4 h x d: the input layer's output into each LSTM */
	struct mat l1, l2;              /* [W_hh1 | W_ih1 (step and plan inputs)], [W_ih2 (h1, r, u) | W_hh2 | W_ih2 (step and plan inputs)] */
	float *b1, *b2;                 /* biases (b2 with the context attention's constant output) */
	struct mat q;                   /* 3 d x h1: the queries' layer-1 part (reference, letter, text) */
	float *qst;                     /* nclass x 2 d: the reference and letter queries' character part with their biases */
	const float *qtb;
	float *ktx, *vtx;               /* (2 nclass + 1) x d: the text tokens' keys and values by (class, word start); last: null */
	struct mat orr, ot;             /* the attentions' output layers: [o_ref | o_gate], o_txt */
	float *orb;
	const float *otb;
	struct mat mdn;
	const float *mdnb;
};

struct pinst { int c, n, lf, mid, first, pos, st0, nst; };

struct row2 { int m, n; float *x, *y; unsigned char *end; int *cid, *sp, *cs, *ce; };

struct gen2_style {
	int d;
	int nrows;
	struct row2 *rows;
	int N;                          /* tokens */
	float *tok;                     /* N x d */
	int *tcid;                      /* N */
	struct mat kr[HMAX], vrT[HMAX]; /* per head: (N + 1) x dh keys (row 0: the null token), dh x (N + 1) values */
	float *kg, *vg;                 /* (N + 1) x d (row 0: the letter attention's null token) */
	int *coff, *ctok;               /* tokens by class: ctok[coff[c] .. coff[c + 1]) (1-based rows of kg) */
	float glob[8], adv;
	/* the planner */
	struct pinst *pi;
	int npi, *poff;                 /* instances by class: pi[poff[c] .. poff[c + 1]) */
	int *stl;
	double rate, allmed;
};

static int style_threads = 1;
void hw_gen_set_style_threads(int n) { style_threads = n < 1 ? 1 : n > 16 ? 16 : n; }

static float sigm2(float x) { return 1.f / (1.f + expf(-x)); }
static float gelu2(float x) { return 0.5f * x * (1.f + erff(x * 0.70710678f)); }

/* ------------------------------------------------------------------ the file */

void hw_gen2_free(struct gen2 *m)
{
	if (!m) return;
	struct mat *ms[] = { &m->ghh[0], &m->ghh[1], &m->tok0, &m->tok2, &m->rk, &m->rv, &m->gk, &m->gv, &m->xst, &m->l1x, &m->l2x, &m->l1,
			     &m->l2, &m->q, &m->orr, &m->ot, &m->mdn };
	for (size_t i = 0; i < sizeof ms / sizeof *ms; i++) free(ms[i]->f);
	free(m->b1); free(m->b2); free(m->qst); free(m->ktx); free(m->vtx); free(m->orb); free(m->mem);
	free(m);
}

static int utf8_next2(const unsigned char **s, const unsigned char *end, uint32_t *cp)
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

/* torch's gate blocks (ngate x H rows) of cols columns from c0, to unit-major rows into dst (row stride dld, at column dc) */
static void interleave2(const float *src, int ngate, int H, int cols, int c0, int cn, float *dst, int dld, int dc)
{
	for (int g = 0; g < ngate; g++)
		for (int j = 0; j < H; j++)
			memcpy(dst + ((size_t)j * ngate + g) * dld + dc, src + ((size_t)g * H + j) * cols + c0, (size_t)cn * sizeof(float));
}

#define FAIL2(...) do { snprintf(err, errlen, __VA_ARGS__); goto bad; } while (0)

int hw_gen2_parse(const unsigned char *buf, size_t len, struct gen2 **out, uint32_t **chars, size_t *nch, char *err, size_t errlen)
{
	*out = NULL; *chars = NULL; *nch = 0;
	uint32_t w[16];
	memcpy(w, buf, sizeof w);
	struct gen2 *m = calloc(1, sizeof *m);
	uint32_t *cs = NULL;
	float *tmp = NULL;
	double *dt = NULL;
	if (!m) { snprintf(err, errlen, "out of memory"); return -1; }
	uint32_t hdr = w[2], csb = w[12];
	m->d = (int)w[4]; m->ce = (int)w[5]; m->gh = (int)w[6]; m->h1 = (int)w[7]; m->h2 = (int)w[8]; m->H = (int)w[9];
	m->nmix = (int)w[10]; m->nclass = (int)w[11]; m->kin = (int)w[13]; m->win = (int)w[15];
	if (hdr != 64 || m->d < 4 || m->d > 1024 || m->ce < 1 || m->ce > 256 || m->gh < 1 || m->gh > 512 || m->h1 < 1 || m->h1 > 2048 ||
	    m->h2 < 1 || m->h2 > 2048 || m->H < 1 || m->H > HMAX || m->d % m->H || (m->d / m->H) % 4 || m->nmix < 1 || m->nmix > MAXNMIX2 ||
	    m->nclass < 2 || m->nclass > 1024 || m->kin < 1 || m->kin > KINMAX || m->win < 0 || m->win > 32 || csb > len - 64)
		FAIL2("bad header");
	m->dh = m->d / m->H;
	*nch = (size_t)m->nclass - 1;
	cs = calloc(*nch, sizeof *cs);
	if (!cs) FAIL2("out of memory");
	{
		const unsigned char *p = buf + 64, *e = p + csb;
		for (size_t k = 0; k < *nch; k++) {
			if (utf8_next2(&p, e, &cs[k]) || cs[k] < 0x20 || cs[k] == 0x7f || cs[k] == ' ') FAIL2("bad charset");
			for (size_t i = 0; i < k; i++) if (cs[i] == cs[k]) FAIL2("charset has a character twice");
		}
		if (p != e) FAIL2("charset is not nclass - 1 characters");
	}
	size_t off0 = ((size_t)64 + csb + 3) / 4 * 4;
	const size_t d = (size_t)m->d, ce = (size_t)m->ce, gh = (size_t)m->gh, h1 = (size_t)m->h1, h2 = (size_t)m->h2, nc = (size_t)m->nclass;
	const size_t H = (size_t)m->H, NX = NDI + 3 * ce + 8 + 4;
	m->nst = (int)(3 * ce + 12);
	const size_t NST = (size_t)m->nst;
	/* the tensors, in the file's order (genline.tensor_shapes) */
	size_t sizes[] = {
		NREC, 3 * d, H * (2 * (size_t)m->win + 1), d,
		3 * gh * NPF, 3 * gh * gh, 3 * gh, 3 * gh, 3 * gh * NPF, 3 * gh * gh, 3 * gh, 3 * gh,
		nc * d, d * (4 * gh + NIF), d, d * d, d, nc * ce, d * NX, d, d * NPL,
		4 * h1 * d, 4 * h1 * h1, 4 * h1, 4 * h1, nc * d, 2 * d,
		d * (h1 + ce), d, d * d, d, d * d, d, d * d, d,            /* a_ref */
		d * (h1 + ce), d, d * d, d, d * d, d, d * d, d,            /* a_gate */
		d * (h1 + ce), d, d * d, d, d * d, d, d * d, d,            /* a_ctx */
		d * h1, d, d * d, d, d * d, d, d * d, d,                   /* a_txt */
		4 * h2 * (d + h1 + 3 * d), 4 * h2 * h2, 4 * h2, 4 * h2, 6 * (size_t)m->nmix * h2, 6 * (size_t)m->nmix,
	};
	const size_t nt = sizeof sizes / sizeof *sizes;
	size_t need = 0;
	for (size_t i = 0; i < nt; i++) need += sizes[i];
	if (off0 > len || (len - off0) % 4 || (len - off0) / 4 != need) FAIL2("size doesn't match the header");
	m->mem = malloc(need * sizeof(float));
	if (!m->mem) FAIL2("out of memory");
	memcpy(m->mem, buf + off0, need * sizeof(float));
	for (size_t i = 0; i < need; i++) if (!isfinite(m->mem[i])) FAIL2("not finite");
	const float *T[sizeof sizes / sizeof *sizes];
	{
		const float *q = m->mem;
		for (size_t i = 0; i < nt; i++) { T[i] = q; q += sizes[i]; }
	}
	memcpy(m->rec, T[0], sizeof m->rec);
	m->bias = m->rec[0]; m->samebias = m->rec[1]; m->sig_min = m->rec[2]; m->sig_max = m->rec[3]; m->cap = (int)m->rec[4];
	m->sc = m->rec[5]; m->maxch = (int)m->rec[6]; m->step = m->rec[7]; m->line_chars = (int)m->rec[8]; m->minpool = (int)m->rec[9];
	m->gap = m->rec[10];
	if (!(m->bias >= 0 && m->bias < 8) || !(m->samebias >= -20 && m->samebias <= 20) || !(m->sig_min < m->sig_max) ||
	    !(m->rec[4] >= 2 && m->rec[4] <= 1000) || !(m->sc > 0 && m->sc < 100) || !(m->rec[6] >= 2 && m->rec[6] <= 10000) ||
	    !(m->step > 0.01f && m->step < 2) || !(m->rec[8] >= 1 && m->rec[8] <= MAXS2) || !(m->rec[9] >= 1 && m->rec[9] <= 1000) ||
	    !(m->gap >= 0 && m->gap < 10))
		FAIL2("bad recipe");
	m->null = T[1]; m->wbias = T[2]; m->gnull = T[3];
	for (int dir = 0; dir < 2; dir++) {
		m->gih[dir] = T[4 + 4 * dir]; m->gbih[dir] = T[6 + 4 * dir]; m->gbhh[dir] = T[7 + 4 * dir];
		if (mat_make(&m->ghh[dir], T[5 + 4 * dir], (int)(3 * gh), (int)gh, (int)gh)) FAIL2("out of memory");
	}
	m->tcemb = T[12];
	if (mat_make(&m->tok0, T[13], (int)d, (int)(4 * gh + NIF), (int)(4 * gh + NIF)) || mat_make(&m->tok2, T[15], (int)d, (int)d, (int)d))
		FAIL2("out of memory");
	m->tok0b = T[14]; m->tok2b = T[16];
	m->cemb = T[17];
	const float *xinw = T[18], *xpl = T[20];
	m->xinb = T[19];
	const float *wih1 = T[21], *whh1 = T[22], *bih1 = T[23], *bhh1 = T[24], *temb = T[25], *tsp = T[26];
	const float *aref_[8], *agate_[8], *actx_[8], *atxt_[8];   /* q.w q.b k.w k.b v.w v.b o.w o.b */
	for (int i = 0; i < 8; i++) { aref_[i] = T[27 + i]; agate_[i] = T[35 + i]; actx_[i] = T[43 + i]; atxt_[i] = T[51 + i]; }
	const float *wih2 = T[59], *whh2 = T[60], *bih2 = T[61], *bhh2 = T[62];
	const size_t W2 = d + h1 + 3 * d;
	if (mat_make(&m->rk, aref_[2], (int)d, (int)d, (int)d) || mat_make(&m->rv, aref_[4], (int)d, (int)d, (int)d) ||
	    mat_make(&m->gk, agate_[2], (int)d, (int)d, (int)d) || mat_make(&m->gv, agate_[4], (int)d, (int)d, (int)d) ||
	    mat_make(&m->mdn, T[63], 6 * m->nmix, (int)h2, (int)h2))
		FAIL2("out of memory");
	m->rkb = aref_[3]; m->rvb = aref_[5]; m->gkb = agate_[3]; m->gvb = agate_[5]; m->mdnb = T[64];
	/* the letter's part of the input layer */
	tmp = malloc(sizeof(float) * (4 * (h1 > h2 ? h1 : h2)) * (W2 + NDY + 16) + sizeof(float) * d * NX);
	dt = malloc(sizeof(double) * 4 * (h1 > h2 ? h1 : h2) * NDY);
	if (!tmp || !dt) FAIL2("out of memory");
	for (size_t r = 0; r < d; r++) memcpy(tmp + r * NST, xinw + r * NX + NDI, NST * sizeof(float));
	if (mat_make(&m->xst, tmp, (int)d, (int)NST, (int)NST)) FAIL2("out of memory");
	/* the input layer's step and plan columns composed with each LSTM's input weights (double) */
	for (int layer = 0; layer < 2; layer++) {
		const size_t Hh = layer ? h2 : h1, ld = layer ? W2 : d;
		const float *wih = layer ? wih2 : wih1;
		for (size_t r = 0; r < 4 * Hh; r++)
			for (size_t c = 0; c < NDY; c++) {
				double a = 0;
				for (size_t k = 0; k < d; k++) a += (double)wih[r * ld + k] * (c < NDI ? xinw[k * NX + c] : xpl[k * NPL + c - NDI]);
				dt[r * NDY + c] = a;
			}
		/* [recurrent | step and plan] (layer 1), [h1 | r | u | recurrent | step and plan] (layer 2), unit-major */
		const size_t K = layer ? h1 + 2 * d + h2 + NDY : h1 + NDY;
		float *src = malloc(4 * Hh * K * sizeof(float));
		float *ftmp = malloc(4 * Hh * NDY * sizeof(float));
		if (!src || !ftmp) { free(src); free(ftmp); FAIL2("out of memory"); }
		for (size_t i = 0; i < 4 * Hh * NDY; i++) ftmp[i] = (float)dt[i];
		if (!layer) {
			interleave2(whh1, 4, (int)h1, (int)h1, 0, (int)h1, src, (int)K, 0);
			interleave2(ftmp, 4, (int)h1, NDY, 0, NDY, src, (int)K, (int)h1);
		} else {
			interleave2(wih2, 4, (int)h2, (int)W2, (int)d, (int)h1, src, (int)K, 0);                 /* h1 */
			interleave2(wih2, 4, (int)h2, (int)W2, (int)(d + h1), (int)d, src, (int)K, (int)h1);     /* r */
			interleave2(wih2, 4, (int)h2, (int)W2, (int)(d + h1 + 2 * d), (int)d, src, (int)K, (int)(h1 + d));   /* u */
			interleave2(whh2, 4, (int)h2, (int)h2, 0, (int)h2, src, (int)K, (int)(h1 + 2 * d));
			interleave2(ftmp, 4, (int)h2, NDY, 0, NDY, src, (int)K, (int)(h1 + 2 * d + h2));
		}
		int bad = mat_make(layer ? &m->l2 : &m->l1, src, (int)(4 * Hh), (int)K, (int)K);
		/* the input layer's output into the LSTM (the letter's part goes through it once per letter) */
		interleave2(wih, 4, (int)Hh, (int)ld, 0, (int)d, src, (int)d, 0);
		bad |= mat_make(layer ? &m->l2x : &m->l1x, src, (int)(4 * Hh), (int)d, (int)d);
		free(src); free(ftmp);
		if (bad) FAIL2("out of memory");
	}
	/* biases; the context attention sees its null token only, so its output is a constant: into layer 2's bias */
	m->b1 = zalloc(4 * h1); m->b2 = zalloc(4 * h2);
	if (!m->b1 || !m->b2) FAIL2("out of memory");
	{
		double *v = calloc(d, sizeof *v), *cv = calloc(d, sizeof *cv);
		if (!v || !cv) { free(v); free(cv); FAIL2("out of memory"); }
		const float *n1 = m->null + d;
		for (size_t i = 0; i < d; i++) { double a = actx_[5][i]; for (size_t k = 0; k < d; k++) a += (double)actx_[4][i * d + k] * n1[k]; v[i] = a; }
		for (size_t i = 0; i < d; i++) { double a = actx_[7][i]; for (size_t k = 0; k < d; k++) a += (double)actx_[6][i * d + k] * v[k]; cv[i] = a; }
		for (size_t g = 0; g < 4; g++)
			for (size_t j = 0; j < h1; j++) m->b1[j * 4 + g] = bih1[g * h1 + j] + bhh1[g * h1 + j];
		for (size_t g = 0; g < 4; g++)
			for (size_t j = 0; j < h2; j++) {
				size_t r = g * h2 + j;
				double a = (double)bih2[r] + bhh2[r];
				for (size_t k = 0; k < d; k++) a += (double)wih2[r * W2 + d + h1 + d + k] * cv[k];
				m->b2[j * 4 + g] = (float)a;
			}
		free(v); free(cv);
	}
	/* queries: the layer-1 part as one matrix; the character part (with the bias) per class */
	{
		float *qm = malloc(3 * d * h1 * sizeof(float));
		if (!qm) FAIL2("out of memory");
		for (size_t r = 0; r < d; r++) {
			memcpy(qm + r * h1, aref_[0] + r * (h1 + ce), h1 * sizeof(float));
			memcpy(qm + (d + r) * h1, agate_[0] + r * (h1 + ce), h1 * sizeof(float));
			memcpy(qm + (2 * d + r) * h1, atxt_[0] + r * h1, h1 * sizeof(float));
		}
		int bad = mat_make(&m->q, qm, (int)(3 * d), (int)h1, (int)h1);
		free(qm);
		if (bad) FAIL2("out of memory");
		m->qst = zalloc(nc * 2 * d);
		if (!m->qst) FAIL2("out of memory");
		for (size_t c = 0; c < nc; c++)
			for (int a = 0; a < 2; a++) {
				const float *W = a ? agate_[0] : aref_[0], *bq = a ? agate_[1] : aref_[1];
				for (size_t r = 0; r < d; r++) {
					float s = 0;
					for (size_t k = 0; k < ce; k++) s += W[r * (h1 + ce) + h1 + k] * m->cemb[c * ce + k];
					m->qst[c * 2 * d + a * d + r] = s + bq[r];
				}
			}
		m->qtb = atxt_[1];
	}
	/* the text tokens: embedding of the class + of the word start, their keys and values; the null token last */
	m->ktx = zalloc((2 * nc + 1) * d); m->vtx = zalloc((2 * nc + 1) * d);
	if (!m->ktx || !m->vtx) FAIL2("out of memory");
	for (size_t t = 0; t <= 2 * nc; t++) {
		float *tk = tmp;
		for (size_t k = 0; k < d; k++) tk[k] = t < 2 * nc ? temb[(t / 2) * d + k] + tsp[(t % 2) * d + k] : m->null[2 * d + k];
		for (size_t r = 0; r < d; r++) {
			float a = 0, b = 0;
			for (size_t k = 0; k < d; k++) { a += atxt_[2][r * d + k] * tk[k]; b += atxt_[4][r * d + k] * tk[k]; }
			m->ktx[t * d + r] = a + atxt_[3][r]; m->vtx[t * d + r] = b + atxt_[5][r];
		}
	}
	/* the attentions' output layers */
	{
		float *o = malloc(d * 2 * d * sizeof(float));
		if (!o) FAIL2("out of memory");
		for (size_t r = 0; r < d; r++) { memcpy(o + r * 2 * d, aref_[6] + r * d, d * 4); memcpy(o + r * 2 * d + d, agate_[6] + r * d, d * 4); }
		int bad = mat_make(&m->orr, o, (int)d, (int)(2 * d), (int)(2 * d)) | mat_make(&m->ot, atxt_[6], (int)d, (int)d, (int)d);
		free(o);
		m->orb = zalloc(d);
		if (bad || !m->orb) FAIL2("out of memory");
		for (size_t r = 0; r < d; r++) m->orb[r] = aref_[7][r] + agate_[7][r];
		m->otb = atxt_[7];
	}
	free(tmp); free(dt);
	*out = m;
	*chars = cs;
	return 0;
bad:
	free(tmp); free(dt); free(cs);
	*nch = 0;
	hw_gen2_free(m);
	return -1;
}

double hw_gen2_recipe(const struct hw_gen *g, const char *name)
{
	const struct gen2 *m = hw_gen2_of(g);
	static const char *names[] = { "bias", "samebias", "sig_min", "sig_max", "cap", "sc", "maxch", "step", "line_chars", "minpool", "gap" };
	if (!m) return NAN;
	for (size_t i = 0; i < sizeof names / sizeof *names; i++) if (!strcmp(names[i], name)) return m->rec[i];
	return NAN;
}

/* ------------------------------------------------------------------ the style: rows */

static void rows_free(struct row2 *r, int n)
{
	if (!r) return;
	for (int i = 0; i < n; i++) { free(r[i].x); free(r[i].y); free(r[i].end); free(r[i].cid); free(r[i].sp); free(r[i].cs); free(r[i].ce); }
	free(r);
}

void hw_gen2_style_free(struct gen2_style *st)
{
	if (!st) return;
	rows_free(st->rows, st->nrows);
	free(st->tok); free(st->tcid); free(st->kg); free(st->vg); free(st->coff); free(st->ctok);
	for (int h = 0; h < HMAX; h++) { free(st->kr[h].f); free(st->vrT[h].f); }
	free(st->pi); free(st->poff); free(st->stl);
	free(st);
}

/* a line's resampled points into the row the model reads (genline.prep_row): 1 made, 0 left out (a character the
 * model doesn't write, or without points, or of more than maxch points), -1 memory */
static int make_row(const struct hw_gen *g, const struct gen2 *m, const struct sline *L, const struct rpts *rs, struct row2 *r)
{
	memset(r, 0, sizeof *r);
	int *pos = malloc((L->nc + 1) * sizeof *pos), *cnt = calloc(L->nc + 1, sizeof *cnt);
	if (!pos || !cnt) { free(pos); free(cnt); return -1; }
	int m_ = 0;
	for (size_t i = 0; i < L->nc; i++) {
		pos[i] = -1;
		if (L->cps[i] == ' ') continue;
		if (!hw_gen_class(g, L->cps[i])) { free(pos); free(cnt); return 0; }
		pos[i] = m_++;
	}
	int ok = m_ > 0 && rs->n > 0;
	for (size_t i = 0; i < rs->n && ok; i++) {
		int l = rs->lab[i];
		if (l < 0 || (size_t)l >= L->nc || pos[l] < 0) ok = 0;
		else { cnt[l]++; if (i && rs->lab[i] < rs->lab[i - 1]) ok = 0; }
	}
	for (size_t i = 0; i < L->nc && ok; i++) if (pos[i] >= 0 && (cnt[i] == 0 || cnt[i] > m->maxch)) ok = 0;
	if (!ok) { free(pos); free(cnt); return 0; }
	r->m = m_; r->n = (int)rs->n;
	r->x = malloc(rs->n * sizeof *r->x); r->y = malloc(rs->n * sizeof *r->y); r->end = malloc(rs->n);
	r->cid = malloc(m_ * sizeof(int)); r->sp = malloc(m_ * sizeof(int)); r->cs = malloc(m_ * sizeof(int)); r->ce = malloc(m_ * sizeof(int));
	if (!r->x || !r->y || !r->end || !r->cid || !r->sp || !r->cs || !r->ce) { free(pos); free(cnt); return -1; }
	for (size_t i = 0; i < L->nc; i++) {
		if (pos[i] < 0) continue;
		r->cid[pos[i]] = hw_gen_class(g, L->cps[i]) - 2;
		r->sp[pos[i]] = i > 0 && L->cps[i - 1] == ' ';
	}
	for (size_t i = 0; i < rs->n; i++) {
		r->x[i] = (float)rs->x[i]; r->y[i] = (float)rs->y[i]; r->end[i] = rs->end[i];
		int t = pos[rs->lab[i]];
		if (!i || pos[rs->lab[i - 1]] != t) r->cs[t] = (int)i;
		r->ce[t] = (int)i + 1;
	}
	free(pos); free(cnt);
	return 1;
}

/* ------------------------------------------------------------------ the style: tokens */

struct inst { const struct row2 *r; int t, n, cid, tok; };

/* a token's point features (n x 5) and measures (14), as genline.instances */
static void inst_feats(const struct gen2 *m, const struct inst *in, float *f, float *gf)
{
	const struct row2 *r = in->r;
	int t = in->t, s = r->cs[t], e = r->ce[t];
	float sc = m->sc;
	float x0 = r->x[s];
	float xmn = INFINITY, xmx = -INFINITY, ymn = INFINITY, ymx = -INFINITY;
	for (int i = s; i < e; i++) {
		int k = i - s;
		f[k * 5] = k ? (r->x[i] - r->x[i - 1]) * sc : 0.f;
		f[k * 5 + 1] = k ? (r->y[i] - r->y[i - 1]) * sc : 0.f;
		f[k * 5 + 2] = k ? (float)r->end[i - 1] : (s == 0 ? 1.f : (float)r->end[s - 1]);
		f[k * 5 + 3] = r->y[i];
		f[k * 5 + 4] = r->x[i] - x0;
		if (r->x[i] < xmn) xmn = r->x[i];
		if (r->x[i] > xmx) xmx = r->x[i];
		if (r->y[i] < ymn) ymn = r->y[i];
		if (r->y[i] > ymx) ymx = r->y[i];
	}
	float gap = 0;
	if (t > 0) {
		float pm = -INFINITY;
		for (int i = r->cs[t - 1]; i < r->ce[t - 1]; i++) if (r->x[i] > pm) pm = r->x[i];
		gap = xmn - pm;
	}
	int st = t == 0 || r->sp[t] == 1, en = t == r->m - 1 || r->sp[t + 1] == 1, i = t;
	while (i > 0 && r->sp[i] == 0) i--;
	gf[0] = xmx - xmn; gf[1] = ymx - ymn; gf[2] = ymn; gf[3] = ymx; gf[4] = (float)((double)(e - s) / 20.0); gf[5] = gap;
	gf[6] = (float)(st && en); gf[7] = (float)(st && !en); gf[8] = (float)(!st && !en); gf[9] = (float)(en && !st);
	gf[10] = (float)((double)(t - i < 7 ? t - i : 7) / 7.0); gf[11] = (float)r->sp[t]; gf[12] = r->y[s]; gf[13] = r->y[e - 1];
}

struct tokjob { const struct gen2 *m; struct inst *in; int nin; float *z; int next; pthread_mutex_t mu; };

/* the GRU over a group of at most 16 tokens in lockstep (each token's result is that of its own lane) and the MLP: z (526) per token */
static void tok_group(const struct gen2 *m, const struct inst *in, int B, float *Z)
{
	const int gh = m->gh, ghp = pad16(gh), G3 = 3 * gh, ZL = 4 * gh + NIF;
	int maxn = 0;
	for (int b = 0; b < B; b++) if (in[b].n > maxn) maxn = in[b].n;
	float *f = malloc((size_t)B * maxn * 5 * sizeof *f), gf[16][NIF];
	float *h = zalloc((size_t)B * ghp), *y = zalloc((size_t)B * G3), *sum = zalloc((size_t)B * gh);
	for (int b = 0; b < B; b++) inst_feats(m, &in[b], f + (size_t)b * maxn * 5, gf[b]);
	for (int dir = 0; dir < 2; dir++) {
		memset(h, 0, (size_t)B * ghp * sizeof *h);
		memset(sum, 0, (size_t)B * gh * sizeof *sum);
		const float *wi = m->gih[dir], *bi = m->gbih[dir], *bh = m->gbhh[dir];
		for (int s = 0; s < maxn; s++) {
			gemv(&m->ghh[dir], 0, G3, h, ghp, y, G3, 0, B);
			for (int b = 0; b < B; b++) {
				if (s >= in[b].n) continue;
				int t = dir ? in[b].n - 1 - s : s;
				const float *x = f + ((size_t)b * maxn + t) * 5;
				float *hb = h + (size_t)b * ghp;
				const float *yb = y + (size_t)b * G3;
				for (int j = 0; j < gh; j++) {
					float a[3];
					for (int g3 = 0; g3 < 3; g3++) {
						const float *w = wi + (size_t)(g3 * gh + j) * 5;
						a[g3] = (w[0] * x[0] + w[1] * x[1] + w[2] * x[2] + w[3] * x[3] + w[4] * x[4]) + bi[g3 * gh + j];
					}
					float r = sigm2(a[0] + (yb[j] + bh[j]));
					float z = sigm2(a[1] + (yb[gh + j] + bh[gh + j]));
					float n = tanhf(a[2] + r * (yb[2 * gh + j] + bh[2 * gh + j]));
					/* written to y's spare lane later: keep the new state apart until every unit read the old one */
					y[(size_t)b * G3 + j] = n + z * (hb[j] - n);
				}
				for (int j = 0; j < gh; j++) { hb[j] = y[(size_t)b * G3 + j]; sum[(size_t)b * gh + j] += hb[j]; }
			}
		}
		for (int b = 0; b < B; b++) {
			float *z = Z + (size_t)b * pad16(ZL);
			for (int j = 0; j < gh; j++) { z[dir * gh + j] = sum[(size_t)b * gh + j] / (float)in[b].n; z[2 * gh + dir * gh + j] = h[(size_t)b * ghp + j]; }
			if (!dir) memcpy(z + 4 * gh, gf[b], NIF * sizeof(float));
		}
	}
	free(f); free(h); free(y); free(sum);
}

static void *tok_worker(void *a_)
{
	struct tokjob *a = a_;
	const int ZL = pad16(4 * a->m->gh + NIF);
	for (;;) {
		pthread_mutex_lock(&a->mu);
		int g = a->next;
		a->next += 16;
		pthread_mutex_unlock(&a->mu);
		if (g >= a->nin) break;
		int B = a->nin - g < 16 ? a->nin - g : 16;
		tok_group(a->m, a->in + g, B, a->z + (size_t)g * ZL);
	}
	return NULL;
}

static int cmp_inst(const void *a, const void *b)
{
	const struct inst *x = a, *y = b;
	if (x->n != y->n) return y->n - x->n;
	return x->tok - y->tok;
}

static void gemm_rows(const struct mat *M, const float *X, int ldx, long T, float *Y, int ldy)
{
	for (long t = 0; t < T; t += 16) gemv(M, 0, M->rows, X + t * ldx, ldx, Y + t * ldy, ldy, 0, T - t >= 16 ? 16 : (int)(T - t));
}

static int encode_tokens(const struct gen2 *m, struct gen2_style *st)
{
	const int d = m->d, ZL = pad16(4 * m->gh + NIF), dp = pad16(d), N = st->N, H = m->H, dh = m->dh;
	struct inst *in = malloc((N ? N : 1) * sizeof *in);
	float *Z = zalloc((size_t)(N ? N : 1) * ZL), *A = zalloc((size_t)(N + 1) * dp), *R = zalloc((size_t)(N + 1) * dp),
	      *K = zalloc((size_t)(N + 1) * d);
	int rc = -1;
	if (!in || !Z || !A || !R || !K) goto out;
	int k = 0;
	for (int i = 0; i < st->nrows; i++)
		for (int t = 0; t < st->rows[i].m; t++, k++)
			in[k] = (struct inst){ &st->rows[i], t, st->rows[i].ce[t] - st->rows[i].cs[t], st->rows[i].cid[t], k };
	/* longest first in groups of 16 (lockstep costs the group's longest); each token's numbers are its own lane's */
	qsort(in, (size_t)N, sizeof *in, cmp_inst);
	{
		struct tokjob tj = { m, in, N, Z, 0, PTHREAD_MUTEX_INITIALIZER };
		int nt = style_threads, started = 0;
		pthread_t th[16];
		for (int i = 1; i < nt; i++) if (!pthread_create(&th[i], NULL, tok_worker, &tj)) started++;
		tok_worker(&tj);
		for (int i = 1; i <= started; i++) pthread_join(th[i], NULL);
	}
	/* the MLP: rows of Z are in the sorted order; tokens back to their own index */
	float *Zs = zalloc((size_t)(N ? N : 1) * ZL);
	if (!Zs) goto out;
	for (int i = 0; i < N; i++) memcpy(Zs + (size_t)in[i].tok * ZL, Z + (size_t)i * ZL, (size_t)ZL * sizeof(float));
	gemm_rows(&m->tok0, Zs, ZL, N, A, dp);
	free(Zs);
	for (int i = 0; i < N; i++)
		for (int j = 0; j < d; j++) A[(size_t)i * dp + j] = gelu2(A[(size_t)i * dp + j] + m->tok0b[j]);
	gemm_rows(&m->tok2, A, dp, N, R + dp, dp);              /* R row 0 the null token (set below) */
	st->tok = zalloc((size_t)(N ? N : 1) * d);
	if (!st->tok) goto out;
	for (int i = 0; i < N; i++)
		for (int j = 0; j < d; j++) {
			float v = R[(size_t)(i + 1) * dp + j] + m->tok2b[j] + m->tcemb[(size_t)st->tcid[i] * d + j];
			R[(size_t)(i + 1) * dp + j] = v;
			st->tok[(size_t)i * d + j] = v;
		}
	/* keys and values: the reference attention ([null, tokens]) per head; the letter attention ([its null, tokens]) */
	memcpy(R, m->null, (size_t)d * sizeof(float));
	float *V = zalloc((size_t)(N + 1) * d);
	st->kg = zalloc((size_t)(N + 1) * d); st->vg = zalloc((size_t)(N + 1) * d);
	if (!V || !st->kg || !st->vg) { free(V); goto out; }
	gemm_rows(&m->rk, R, dp, N + 1, K, d);
	gemm_rows(&m->rv, R, dp, N + 1, V, d);
	for (int i = 0; i <= N; i++)
		for (int j = 0; j < d; j++) { K[(size_t)i * d + j] += m->rkb[j]; V[(size_t)i * d + j] += m->rvb[j]; }
	for (int h = 0; h < H; h++) {
		float *kh = malloc((size_t)(N + 1) * dh * sizeof(float)), *vh = zalloc((size_t)dh * (N + 1));
		if (!kh || !vh) { free(kh); free(vh); free(V); goto out; }
		for (int i = 0; i <= N; i++) {
			memcpy(kh + (size_t)i * dh, K + (size_t)i * d + h * dh, (size_t)dh * sizeof(float));
			for (int j = 0; j < dh; j++) vh[(size_t)j * (N + 1) + i] = V[(size_t)i * d + h * dh + j];
		}
		int bad = mat_make(&st->kr[h], kh, N + 1, dh, dh) | mat_make(&st->vrT[h], vh, dh, N + 1, N + 1);
		free(kh); free(vh);
		if (bad) { free(V); goto out; }
	}
	memcpy(R, m->gnull, (size_t)d * sizeof(float));
	gemm_rows(&m->gk, R, dp, N + 1, st->kg, d);
	gemm_rows(&m->gv, R, dp, N + 1, st->vg, d);
	for (int i = 0; i <= N; i++)
		for (int j = 0; j < d; j++) { st->kg[(size_t)i * d + j] += m->gkb[j]; st->vg[(size_t)i * d + j] += m->gvb[j]; }
	free(V);
	rc = 0;
out:
	free(in); free(Z); free(A); free(R); free(K);
	return rc;
}

/* ------------------------------------------------------------------ the style: the planner's pools and the measures */

static int cmp_pi(const void *a, const void *b)
{
	const struct pinst *x = a, *y = b;
	return x->c != y->c ? x->c - y->c : x->st0 - y->st0;
}

static int build_planner(const struct gen2 *m, struct gen2_style *st)
{
	int n = 0, ns = 0;
	for (int i = 0; i < st->nrows; i++) { n += st->rows[i].m; ns += st->rows[i].n; }
	st->pi = calloc(n ? n : 1, sizeof *st->pi); st->stl = calloc(ns ? ns : 1, sizeof *st->stl);
	st->poff = calloc((size_t)m->nclass + 1, sizeof *st->poff);
	if (!st->pi || !st->stl || !st->poff) return -1;
	int k = 0, s0 = 0, nmid = 0, nmidl = 0;
	struct dv all = { 0 };
	for (int i = 0; i < st->nrows; i++) {
		const struct row2 *r = &st->rows[i];
		for (int t = 0; t < r->m; t++) {
			struct pinst *p = &st->pi[k++];
			int a = r->cs[t], b = r->ce[t];
			p->c = r->cid[t]; p->n = b - a; p->lf = r->end[b - 1] != 0;
			p->mid = t + 1 < r->m && r->sp[t + 1] == 0;
			p->first = t == 0 || r->sp[t] == 1;
			p->pos = t == 0 ? 0 : r->sp[t] == 1 ? 1 : 2;
			p->st0 = s0; p->nst = 0;
			int run = 0;
			for (int q = a; q < b; q++) {
				run++;
				if ((q < b - 1 && r->end[q]) || q == b - 1) { st->stl[s0 + p->nst++] = run; run = 0; }
			}
			s0 += p->nst;
			if (p->mid) { nmid++; nmidl += p->lf; }
			if (dpush(&all, p->n)) { free(all.v); return -1; }
		}
	}
	st->npi = k;
	qsort(st->pi, (size_t)k, sizeof *st->pi, cmp_pi);
	for (int i = 0, c = 0; c <= m->nclass; c++) { while (i < k && st->pi[i].c < c) i++; st->poff[c] = i; }
	st->rate = nmid ? (double)nmidl / nmid : 1.0;
	st->allmed = all.n ? hw_gen_median(all.v, all.n) : 8.0;
	free(all.v);
	return 0;
}

/* numpy's sum of a float64 array (pairwise: 8 accumulators from 8 elements on) */
static double np_sum(const double *a, int n)
{
	if (n < 8) { double r = 0; for (int i = 0; i < n; i++) r += a[i]; return r; }
	double r[8];
	int i;
	for (i = 0; i < 8; i++) r[i] = a[i];
	for (i = 8; i < n - n % 8; i += 8)
		for (int j = 0; j < 8; j++) r[j] += a[i + j];
	double s = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
	for (; i < n; i++) s += a[i];
	return s;
}

int hw_gen2_plan(const struct hw_gen *g, const struct hw_gen_style *sty, const int *cls, const int *sp, int nc, float *L, float *lift, float *pin)
{
	const struct gen2 *m = hw_gen2_of(g);
	const struct gen2_style *st = sty->line;
	if (!m || !st || nc < 1) return -1;
	struct dv v = { 0 };
	double *sh = NULL, *tmp = NULL;
	int rc = -1;
	for (int i = 0; i < nc * m->kin; i++) pin[i] = 0;
	/* the lift after each letter and the length (genline.Planner.plan, first loop) */
	for (int k = 0; k < nc; k++) {
		int c = cls[k] - 2, forced = k == nc - 1 || sp[k + 1] == 1;
		const struct pinst *a = st->pi + st->poff[c], *b = st->pi + st->poff[c + 1];
		int nm = 0, nml = 0;
		for (const struct pinst *p = a; p < b; p++) if (p->mid) { nm++; nml += p->lf; }
		int lf = forced ? 1 : nm >= 2 ? (double)nml / nm >= 0.5 : st->rate >= 0.5;
		v.n = 0;
		for (const struct pinst *p = a; p < b; p++) if (p->lf == lf && dpush(&v, p->n)) goto out;
		if (v.n < 2) { v.n = 0; for (const struct pinst *p = a; p < b; p++) if (dpush(&v, p->n)) goto out; }
		double x = v.n ? hw_gen_median(v.v, v.n) : st->allmed;
		L[k] = (float)fmax(2.0, rint(x));
		lift[k] = (float)lf;
	}
	/* the length by the letter's place in its word (second loop) */
	for (int k = 0; k < nc; k++) {
		int c = cls[k] - 2, wf = k == 0 || sp[k] == 1, lf = lift[k] > 0.5f;
		const struct pinst *a = st->pi + st->poff[c], *b = st->pi + st->poff[c + 1];
		int nin = 0, ns = 0;
		v.n = 0;
		for (const struct pinst *p = a; p < b; p++) if (wf ? p->pos <= 1 : p->pos == 2) { nin++; if (p->lf == lf) { ns++; if (dpush(&v, p->n)) goto out; } }
		if (ns < 2) {
			if (nin < 2) continue;
			v.n = 0;
			for (const struct pinst *p = a; p < b; p++) if ((wf ? p->pos <= 1 : p->pos == 2) && dpush(&v, p->n)) goto out;
		}
		L[k] = (float)fmax(2.0, rint(hw_gen_median(v.v, v.n)));
	}
	/* the strokes (genline.Planner.plan, third loop) */
	for (int k = 0; k < nc; k++) {
		int c = cls[k] - 2, first = k == 0 || sp[k] == 1, lf = lift[k] > 0.5f;
		const struct pinst *a = st->pi + st->poff[c], *b = st->pi + st->poff[c + 1];
		int mode = -1;
		for (int key = 0; key < 3 && mode < 0; key++) {
			int cnt = 0;
			for (const struct pinst *p = a; p < b; p++) cnt += key == 2 || (p->first == first && (key == 1 || p->lf == lf));
			if (cnt >= (key == 2 ? 1 : m->minpool)) mode = key;
		}
		if (mode < 0) continue;
#define INPOOL(p) (mode == 2 || ((p)->first == first && (mode == 1 || (p)->lf == lf)))
		/* the most frequent stroke count (the smallest on a tie) */
		int best = 0, bestn = 0;
		for (const struct pinst *p = a; p < b; p++) {
			if (!INPOOL(p)) continue;
			int cnt = 0;
			for (const struct pinst *q = a; q < b; q++) cnt += INPOOL(q) && q->nst == p->nst;
			if (cnt > bestn || (cnt == bestn && p->nst < best)) { best = p->nst; bestn = cnt; }
		}
		free(sh); free(tmp);
		sh = calloc((size_t)best, sizeof *sh); tmp = calloc((size_t)bestn + 1, sizeof *tmp);
		if (!sh || !tmp) goto out;
		for (int j = 0; j < best; j++) {
			int q2 = 0;
			for (const struct pinst *p = a; p < b; p++) {
				if (!INPOOL(p) || p->nst != best) continue;
				int tot = 0;
				for (int i = 0; i < p->nst; i++) tot += st->stl[p->st0 + i];
				tmp[q2++] = (double)st->stl[p->st0 + j] / (double)tot;
			}
			sh[j] = hw_gen_median(tmp, (size_t)q2);
		}
		double ssum = np_sum(sh, best);
		for (int j = 0; j < best; j++) sh[j] = sh[j] / ssum;
		v.n = 0;
		for (const struct pinst *p = a; p < b; p++) {
			if (!INPOOL(p) || p->nst != best) continue;
			int tot = 0;
			for (int i = 0; i < p->nst; i++) tot += st->stl[p->st0 + i];
			if (dpush(&v, tot)) goto out;
		}
		double msub = hw_gen_median(v.v, v.n);
		v.n = 0;
		for (const struct pinst *p = a; p < b; p++) {
			if (!INPOOL(p)) continue;
			int tot = 0;
			for (int i = 0; i < p->nst; i++) tot += st->stl[p->st0 + i];
			if (dpush(&v, tot)) goto out;
		}
		double q = msub / hw_gen_median(v.v, v.n);
#undef INPOOL
		double tot = fmax(2.0, rint((double)L[k] * q));
		L[k] = (float)tot;
		/* inner lifts: after the cumulative shares, distinct, 1 <= v < tot, ascending, at most kin */
		double cum = 0;
		int nin = 0;
		long vals[64];
		for (int j = 0; j + 1 < best && nin < 64; j++) {
			cum += sh[j];
			long x = (long)rint(cum * tot);
			if (x >= 1 && x < (long)tot) vals[nin++] = x;
		}
		for (int i = 1; i < nin; i++) { long x = vals[i]; int j = i; while (j && vals[j - 1] > x) { vals[j] = vals[j - 1]; j--; } vals[j] = x; }
		int o = 0;
		for (int i = 0; i < nin && o < m->kin; i++) if (!i || vals[i] != vals[i - 1]) pin[k * m->kin + o++] = (float)vals[i];
	}
	rc = 0;
out:
	free(v.v); free(sh); free(tmp);
	return rc;
}

int hw_gen2_style(const struct hw_gen *g, const struct hw_sample *s, size_t ns, struct hw_gen_style *out, char *err, size_t errlen)
{
	const struct gen2 *m = hw_gen2_of(g);
	memset(out, 0, sizeof *out);
	struct sline *L = calloc(ns ? ns : 1, sizeof *L);
	struct gen2_style *st = calloc(1, sizeof *st);
	struct dv xs = { 0 };
	int rc = -1;
	if (!L || !st) { snprintf(err, errlen, "out of memory"); goto done; }
	for (size_t i = 0; i < ns; i++) {
		if (hw_gen_sample_points(&s[i], &L[i])) { snprintf(err, errlen, "out of memory"); goto done; }
		if (L[i].use && L[i].xh > 0 && isfinite(L[i].xh) && dpush(&xs, L[i].xh)) { snprintf(err, errlen, "out of memory"); goto done; }
	}
	double wxh = hw_gen_median(xs.v, xs.n);
	if (!(wxh > 0) || !isfinite(wxh)) { snprintf(err, errlen, "no reference ink the generator can use (lines with small letters and their strokes per character)"); goto done; }
	st->rows = calloc(ns ? ns : 1, sizeof *st->rows);
	if (!st->rows) { snprintf(err, errlen, "out of memory"); goto done; }
	for (size_t i = 0; i < ns; i++) {
		if (!L[i].use || !isfinite(L[i].base)) continue;
		L[i].xh = wxh;
		struct rpts rs = { 0 };
		int r = hw_gen_row_points(&L[i], m->step, &rs);
		if (!r) r = make_row(g, m, &L[i], &rs, &st->rows[st->nrows]);
		free(rs.x); free(rs.y); free(rs.lab); free(rs.end);
		if (r < 0) { st->nrows++; snprintf(err, errlen, "out of memory"); goto done; }
		if (r > 0) st->nrows++;
	}
	if (!st->nrows) { snprintf(err, errlen, "no reference ink the generator can use (lines of characters it writes, with their strokes)"); goto done; }
	for (int i = 0; i < st->nrows; i++) st->N += st->rows[i].m;
	st->d = m->d;
	st->tcid = malloc((size_t)(st->N ? st->N : 1) * sizeof *st->tcid);
	if (!st->tcid) { snprintf(err, errlen, "out of memory"); goto done; }
	{
		int k = 0;
		for (int i = 0; i < st->nrows; i++) for (int t = 0; t < st->rows[i].m; t++) st->tcid[k++] = st->rows[i].cid[t];
	}
	if (encode_tokens(m, st) || build_planner(m, st)) { snprintf(err, errlen, "out of memory"); goto done; }
	/* the tokens by class (the letter attention's keys) */
	st->coff = calloc((size_t)m->nclass + 1, sizeof *st->coff); st->ctok = malloc(((size_t)st->N + 1) * sizeof *st->ctok);
	if (!st->coff || !st->ctok) { snprintf(err, errlen, "out of memory"); goto done; }
	for (int i = 0; i < st->N; i++) st->coff[st->tcid[i] + 1]++;
	for (int c = 0; c < m->nclass; c++) st->coff[c + 1] += st->coff[c];
	{
		int *fill = calloc((size_t)m->nclass, sizeof *fill);
		if (!fill) { snprintf(err, errlen, "out of memory"); goto done; }
		for (int i = 0; i < st->N; i++) st->ctok[st->coff[st->tcid[i]] + fill[st->tcid[i]]++] = i + 1;
		free(fill);
	}
	/* what is measured on the tokens (genline.LineModel.style): mean ln height of the small letters, mean width and gap, count */
	{
		double nl = 0, lx = 0, w = 0, gp = 0;
		float f[1024 * 5], gf[NIF];
		int k = 0;
		for (int i = 0; i < st->nrows; i++)
			for (int t = 0; t < st->rows[i].m; t++, k++) {
				struct inst in = { &st->rows[i], t, st->rows[i].ce[t] - st->rows[i].cs[t], st->rows[i].cid[t], k };
				if (in.n > 1024) continue;
				inst_feats(m, &in, f, gf);
				uint32_t cp = hw_gen_char(g, (size_t)in.cid);
				int low = cp < 128 && cp && strchr("acemnorsuvwxz", (int)cp);
				if (low && gf[1] > 0.05f) { nl += 1; lx += log(gf[1] > 0.05f ? gf[1] : 0.05f); }
				w += gf[0]; gp += fmin(fmax(gf[5], -0.5), 3.0);
			}
		double n = st->N;
		float rl = nl >= 2 ? (float)(lx / (nl > 1 ? nl : 1)) : 0.f, rw = (float)(w / (n > 1 ? n : 1)), rg = (float)(gp / (n > 1 ? n : 1));
		st->glob[0] = rl; st->glob[1] = rw; st->glob[2] = rg; st->glob[3] = (float)((n < 400 ? n : 400) / 400.0);
		st->adv = n > 0 ? rw + rg : 1.f;
	}
	/* the writer's word gap (genline.word_gap) */
	{
		struct dv gv = { 0 };
		for (int i = 0; i < st->nrows; i++) {
			const struct row2 *r = &st->rows[i];
			for (int t = 1; t < r->m; t++) {
				if (!r->sp[t]) continue;
				float a = -INFINITY, b = INFINITY;
				for (int p = r->cs[t - 1]; p < r->ce[t - 1]; p++) if (r->x[p] > a) a = r->x[p];
				for (int p = r->cs[t]; p < r->ce[t]; p++) if (r->x[p] < b) b = r->x[p];
				dpush(&gv, (double)b - (double)a);
			}
		}
		out->gap = gv.n ? fmin(fmax(hw_gen_median(gv.v, gv.n), 0.3), 2.5) : m->gap;
		free(gv.v);
	}
	out->xh = wxh;
	out->nchunks = (unsigned)st->nrows;
	out->nchars = (unsigned)st->N;
	for (int i = 0; i < st->nrows; i++) out->npoints += (unsigned)st->rows[i].n;
	out->line = st;
	st = NULL;
	rc = 0;
done:
	if (L) for (size_t i = 0; i < ns; i++) hw_gen_sline_free(&L[i]);
	free(L); free(xs.v);
	hw_gen2_style_free(st);
	return rc;
}

float *hw_gen2_tokens(const struct hw_gen_style *sty, size_t *n, size_t *d)
{
	const struct gen2_style *st = sty->line;
	if (!st) return NULL;
	*n = (size_t)st->N; *d = (size_t)st->d;
	float *t = malloc((size_t)(st->N ? st->N : 1) * st->d * sizeof *t);
	if (t) memcpy(t, st->tok, (size_t)st->N * st->d * sizeof *t);
	return t;
}

/* ------------------------------------------------------------------ the decoder */

#define MAXB2 HW_GEN_MAXB

/* one line: its characters, the plan, and what came out */
struct job2 {
	int S;
	int cls[MAXS2], sp[MAXS2], spa[MAXS2];         /* model classes (0 ..), word starts, word starts after */
	float pl[MAXS2], plift[MAXS2], pin[MAXS2 * KINMAX];
	uint64_t stream;
	/* teacher forcing: the inputs of every step instead of sampling */
	const float *tdin;
	const int *ttok;
	long tT;
	float *tmdn;
	/* the result */
	size_t n, cap;
	float *x, *y, *u, *z, *o;
	unsigned char *end;
	int *tok;
	int done;
};

static void job2_free(struct job2 *j) { free(j->x); free(j->y); free(j->u); free(j->z); free(j->o); free(j->end); free(j->tok); }

struct dec2 {
	const struct gen2 *m;
	const struct gen2_style *st;
	int B, nthr, trace;
	struct job2 *job[MAXB2];
	float samebias, bias;
	int ld1, ld2, ldq, lda, ldp, ldh2, NP;
	float *X1, *X2, *Y1, *Y2, *c1, *c2, *Q, *A, *H2, *O, *P, *QH;
	float *XS, *S1, *S2;                            /* per job: the letter's input-layer output, into layer 1 and 2 */
	int chg[MAXB2];                                 /* the letter changed: S1, S2 to be made */
	/* the sampler's state */
	float pos[MAXB2][2], dprev[MAXB2][2], upin[MAXB2], xs[MAXB2];
	int nin[MAXB2], first[MAXB2], t[MAXB2];
	uint64_t rng[MAXB2];
	long steps, limit;
	int stop, cancel;
	int (*step_cb)(void *arg, int b, const struct job2 *j);
	void *step_arg;
	struct barrier bar;
};

static uint64_t splitmix2(uint64_t *s)
{
	uint64_t z = (*s += 0x9e3779b97f4a7c15ULL);
	z = (z ^ (z >> 30)) * 0xbf58476d1ce4e5b9ULL;
	z = (z ^ (z >> 27)) * 0x94d049bb133111ebULL;
	return z ^ (z >> 31);
}

static float rng_u2(uint64_t *r)
{
	uint64_t x = *r;
	x ^= x << 13; x ^= x >> 7; x ^= x << 17;
	*r = x;
	return (float)((x >> 40) * (1.0 / 16777216.0));
}

/* the 24 inputs of a step that change: the step inputs and the plan's (genline.LineModel.plan_feats) */
static void dyn_inputs(const struct gen2 *m, const struct job2 *j, const float *din, int tc, float *x)
{
	const int S = j->S, kin = m->kin;
	memcpy(x, din, NDI * sizeof(float));
	float L = j->pl[tc], n = rintf(din[5] * 20.f), lift = j->plift[tc];
	float liftb = tc > 0 ? j->plift[tc - 1] : din[2];
	int hasn = tc + 1 < S;
	float Ln = hasn ? j->pl[tc + 1] : 0.f, liftn = hasn ? j->plift[tc + 1] : 0.f;
	float *f = x + NDI;
	f[0] = L / 20.f; f[1] = fminf(n / L, 2.f); f[2] = fmaxf((L - n) / 20.f, -1.f); f[3] = n >= L - 1.f ? 1.f : 0.f;
	f[4] = lift; f[5] = liftb; f[6] = Ln / 20.f; f[7] = liftn;
	float allc[KINMAX + 1], e = BIGP;
	for (int i = 0; i < kin; i++) allc[i] = j->pin[tc * kin + i] > 0 ? j->pin[tc * kin + i] : BIGP;
	allc[kin] = L;
	for (int i = 0; i <= kin; i++) if (allc[i] >= n + 1.f && allc[i] < e) e = allc[i];
	if (e >= BIGP) e = n + 1.f;
	float r = e - (n + 1.f), left = 0;
	for (int i = 0; i <= kin; i++) left += allc[i] > e && allc[i] < BIGP;
	f[8] = fminf(r / 20.f, 2.f); f[9] = r <= 0 ? 1.f : 0.f; f[10] = e < L ? 1.f : 0.f; f[11] = left / 3.f;
}

/* the letter's part of the input layer: its embeddings, the writer's measures, how much of the line is left */
static void letter_input(const struct gen2 *m, const struct gen2_style *st, const struct job2 *j, int tc, float *xsv)
{
	const int ce = m->ce, NONE = m->nclass - 1, S = j->S;
	float v[NSTMAX + 16];
	memset(v, 0, sizeof v);
	int cur = j->cls[tc], prv = tc > 0 ? j->cls[tc - 1] : NONE, nxt = tc + 1 < S ? j->cls[tc + 1] : NONE;
	memcpy(v, m->cemb + (size_t)cur * ce, ce * sizeof(float));
	memcpy(v + ce, m->cemb + (size_t)prv * ce, ce * sizeof(float));
	memcpy(v + 2 * ce, m->cemb + (size_t)nxt * ce, ce * sizeof(float));
	memcpy(v + 3 * ce, st->glob, 8 * sizeof(float));
	float cl = (float)(S - tc) < 1 ? 1.f : (float)(S - tc);
	v[3 * ce + 8] = cl / 10.f; v[3 * ce + 9] = (float)j->spa[tc] / 3.f;
	gemv(&m->xst, 0, m->d, v, 0, xsv, 0, 0, 1);
	for (int i = 0; i < m->d; i++) xsv[i] += m->xinb[i];
}

static void lstm2(const float *Y, float *c, float *h, int u0, int u1)
{
	for (int j = u0; j < u1; j++) {
		float i = sigm(Y[4 * j]), f = sigm(Y[4 * j + 1]), gg = tanhf(Y[4 * j + 2]), o = sigm(Y[4 * j + 3]);
		float cn = f * c[j] + i * gg;
		c[j] = cn;
		h[j] = o * tanhf(cn);
	}
}

static float dotf(const float *a, const float *b, int n)
{
	v4f s0 = { 0, 0, 0, 0 }, s1 = s0;
	int k = 0;
	for (; k + 8 <= n; k += 8) { s0 += LD(a + k) * LD(b + k); s1 += LD(a + k + 4) * LD(b + k + 4); }
	v4f s = s0 + s1;
	float r = (s[0] + s[1]) + (s[2] + s[3]);
	for (; k < n; k++) r += a[k] * b[k];
	return r;
}

/* softmax of n logits in place (fixed order), -INFINITY: none */
static void softmax2(float *l, int n)
{
	float mx = -INFINITY, sum = 0;
	for (int i = 0; i < n; i++) if (l[i] > mx) mx = l[i];
	for (int i = 0; i < n; i++) { l[i] = l[i] == -INFINITY ? 0.f : expf(l[i] - mx); sum += l[i]; }
	for (int i = 0; i < n; i++) l[i] /= sum;
}

/* attention over a few keys given as rows (the letter's tokens, the text around the pointer): per head */
static void small_att(const struct gen2 *m, const float *q, const float *K, const float *V, const int *rows, const float *add, int n,
		      int ld, float *out)
{
	const int H = m->H, dh = m->dh;
	float lg[2 * 32 + 2 + 1024];
	for (int h = 0; h < H; h++) {
		for (int i = 0; i < n; i++) lg[i] = dotf(q + h * dh, K + (size_t)rows[i] * ld + h * dh, dh) + (add ? add[h * n + i] : 0.f);
		softmax2(lg, n);
		for (int e = 0; e < dh; e++) {
			float a = 0;
			for (int i = 0; i < n; i++) a += lg[i] * V[(size_t)rows[i] * ld + h * dh + e];
			out[h * dh + e] = a;
		}
	}
}

/* one step of all jobs; tid's share of every stage */
static void dec2_core(struct dec2 *d, int tid, int *ls)
{
	const struct gen2 *m = d->m;
	const struct gen2_style *st = d->st;
	const int B = d->B, T = d->nthr, h1 = m->h1, h2 = m->h2, D = m->d, H = m->H, dh = m->dh, N = st->N;
	const int a0 = (h1 * tid) / T, a1 = (h1 * (tid + 1)) / T, b0 = (h2 * tid) / T, b1 = (h2 * (tid + 1)) / T;
	/* layer 1 (the letter's part first where it changed) */
	for (int b = 0; b < B; b++) {
		if (d->chg[b] && !d->job[b]->done) gemv(&m->l1x, 4 * a0, 4 * a1, d->XS + (size_t)b * pad16(D), 0, d->S1 + (size_t)b * 4 * h1, 0, 0, 1);
		float *y = d->Y1 + (size_t)b * 4 * h1;
		for (int r = 4 * a0; r < 4 * a1; r++) y[r] = m->b1[r];
	}
	gemv(&m->l1, 4 * a0, 4 * a1, d->X1, d->ld1, d->Y1, 4 * h1, 1, B);
	for (int b = 0; b < B; b++) {
		float *y = d->Y1 + (size_t)b * 4 * h1;
		const float *s1 = d->S1 + (size_t)b * 4 * h1;
		for (int r = 4 * a0; r < 4 * a1; r++) y[r] += s1[r];
		lstm2(y, d->c1 + (size_t)b * h1, d->X2 + (size_t)b * d->ld2, a0, a1);
	}
	barrier_wait(&d->bar, ls);
	/* the queries */
	{
		const int q0 = (3 * D * tid) / T, q1 = (3 * D * (tid + 1)) / T;
		gemv(&m->q, q0, q1, d->X2, d->ld2, d->Q, d->ldq, 0, B);
		const float sc = 1.f / sqrtf((float)dh);
		for (int b = 0; b < B; b++) {
			const struct job2 *j = d->job[b];
			const int tc = d->t[b] < j->S - 1 ? d->t[b] : j->S - 1;
			const float *qs = m->qst + (size_t)j->cls[tc] * 2 * D;
			float *q = d->Q + (size_t)b * d->ldq;
			for (int r = q0; r < q1; r++) q[r] = (q[r] + (r < 2 * D ? qs[r] : m->qtb[r - 2 * D])) * sc;
		}
	}
	barrier_wait(&d->bar, ls);
	/* attention: over all tokens (per job and head), over the letter's tokens and over the text (per job) */
	for (int it = tid; it < B * H + B; it += T) {
		if (it < B * H) {
			int b = it / H, h = it % H;
			const struct job2 *j = d->job[b];
			if (j->done) continue;
			const int tc = d->t[b] < j->S - 1 ? d->t[b] : j->S - 1, cur = j->cls[tc];
			float *qh = d->QH + (size_t)it * pad16(dh), *p = d->P + (size_t)it * d->ldp;
			memcpy(qh, d->Q + (size_t)b * d->ldq + h * dh, dh * sizeof(float));
			gemv(&st->kr[h], 0, N + 1, qh, 0, p, 0, 0, 1);
			if (d->samebias != 0)
				for (int i = st->coff[cur]; i < st->coff[cur + 1]; i++) p[st->ctok[i]] += d->samebias;
			softmax2(p, N + 1);
			gemv(&st->vrT[h], 0, dh, p, 0, d->A + (size_t)b * d->lda + h * dh, 0, 0, 1);
		} else {
			int b = it - B * H;
			const struct job2 *j = d->job[b];
			if (j->done) continue;
			const int tc = d->t[b] < j->S - 1 ? d->t[b] : j->S - 1, cur = j->cls[tc];
			const float *q = d->Q + (size_t)b * d->ldq;
			int rows[1024 + 1], n = 0;
			rows[n++] = 0;
			for (int i = st->coff[cur]; i < st->coff[cur + 1] && n < 1025; i++) rows[n++] = st->ctok[i];
			/* a letter with more tokens than that sees its first 1024 */
			small_att(m, q + D, st->kg, st->vg, rows, NULL, n, D, d->A + (size_t)b * d->lda + D);
			const int W = m->win;
			float add[HMAX * (2 * 32 + 2)];
			n = 0;
			rows[n++] = 2 * m->nclass;
			int lo = tc - W < 0 ? 0 : tc - W, hi = tc + W > j->S - 1 ? j->S - 1 : tc + W;
			for (int i = lo; i <= hi; i++) rows[n++] = 2 * j->cls[i] + (j->sp[i] ? 1 : 0);
			for (int h = 0; h < H; h++) {
				add[h * n] = 0;
				for (int i = lo; i <= hi; i++) add[h * n + 1 + i - lo] = m->wbias[h * (2 * W + 1) + (i - tc + W)];
			}
			small_att(m, q + 2 * D, m->ktx, m->vtx, rows, add, n, D, d->A + (size_t)b * d->lda + 2 * D);
		}
	}
	barrier_wait(&d->bar, ls);
	/* the attentions' outputs into layer 2's input: r (reference + letter), u (text) */
	{
		const int o0 = (D * tid) / T, o1 = (D * (tid + 1)) / T;
		gemv(&m->orr, o0, o1, d->A, d->lda, d->X2 + h1, d->ld2, 0, B);
		for (int b = 0; b < B; b++) {
			float *x = d->X2 + (size_t)b * d->ld2 + h1;
			for (int r = o0; r < o1; r++) x[r] += m->orb[r];
		}
		/* the text's output reads A from 2 D on: a matrix row is D wide, padded; A's row holds 3 D then zeros */
		gemv(&m->ot, o0, o1, d->A + 2 * D, d->lda, d->X2 + h1 + D, d->ld2, 0, B);
		for (int b = 0; b < B; b++) {
			float *x = d->X2 + (size_t)b * d->ld2 + h1 + D;
			for (int r = o0; r < o1; r++) x[r] += m->otb[r];
		}
	}
	barrier_wait(&d->bar, ls);
	/* layer 2 */
	for (int b = 0; b < B; b++) {
		if (d->chg[b] && !d->job[b]->done) gemv(&m->l2x, 4 * b0, 4 * b1, d->XS + (size_t)b * pad16(D), 0, d->S2 + (size_t)b * 4 * h2, 0, 0, 1);
		float *y = d->Y2 + (size_t)b * 4 * h2;
		for (int r = 4 * b0; r < 4 * b1; r++) y[r] = m->b2[r];
	}
	gemv(&m->l2, 4 * b0, 4 * b1, d->X2, d->ld2, d->Y2, 4 * h2, 1, B);
	for (int b = 0; b < B; b++) {
		float *y = d->Y2 + (size_t)b * 4 * h2;
		const float *s2 = d->S2 + (size_t)b * 4 * h2;
		for (int r = 4 * b0; r < 4 * b1; r++) y[r] += s2[r];
		lstm2(y, d->c2 + (size_t)b * h2, d->H2 + (size_t)b * d->ldh2, b0, b1);
	}
	barrier_wait(&d->bar, ls);
	{
		const int NO = 6 * m->nmix, o0 = (NO * tid) / T, o1 = (NO * (tid + 1)) / T;
		gemv(&m->mdn, o0, o1, d->H2, d->ldh2, d->O, NO, 0, B);
		for (int b = 0; b < B; b++) for (int r = o0; r < o1; r++) d->O[(size_t)b * NO + r] += m->mdnb[r];
	}
	barrier_wait(&d->bar, ls);
}

static int job2_grow(struct job2 *j, int nmix, int trace)
{
	if (j->n < j->cap) return 0;
	size_t c = j->cap ? j->cap * 2 : 256;
	float *x = realloc(j->x, c * 4), *y = x ? realloc(j->y, c * 4) : NULL;
	if (x) j->x = x;
	if (y) j->y = y;
	unsigned char *e = y ? realloc(j->end, c) : NULL;
	if (e) j->end = e;
	int *t = e ? realloc(j->tok, c * sizeof(int)) : NULL;
	if (t) j->tok = t;
	if (!t) return -1;
	if (trace) {
		float *u = realloc(j->u, c * 4);
		if (u) j->u = u;
		float *z = u ? realloc(j->z, c * 8) : NULL;
		if (z) j->z = z;
		float *o = z ? realloc(j->o, c * 6 * (size_t)nmix * 4) : NULL;
		if (!o) return -1;
		j->o = o;
	}
	j->cap = c;
	return 0;
}

/* the step inputs of job b now (genline.sample) */
static void step_din(const struct dec2 *d, int b, float *din)
{
	const struct job2 *j = d->job[b];
	const int S = j->S, tc = d->t[b] < S - 1 ? d->t[b] : S - 1;
	din[0] = d->dprev[b][0]; din[1] = d->dprev[b][1]; din[2] = d->upin[b]; din[3] = d->pos[b][1];
	din[4] = d->first[b] ? 0.f : d->pos[b][0] - d->xs[b];
	din[5] = (float)((double)d->nin[b] / 20.0);
	din[6] = (float)j->sp[tc]; din[7] = tc + 1 < S ? (float)j->sp[tc + 1] : 1.f;
	din[8] = din[9] = din[10] = 0; din[11] = tc == S - 1;
}

/* this step's inputs into X1 and X2, the letter's part where it changed */
static void dec2_inputs(struct dec2 *d)
{
	const struct gen2 *m = d->m;
	for (int b = 0; b < d->B; b++) {
		struct job2 *j = d->job[b];
		if (j->done) continue;
		float din[NDI];
		int tc;
		if (j->tdin) { memcpy(din, j->tdin + d->steps * NDI, sizeof din); tc = j->ttok[d->steps]; d->t[b] = tc; }
		else { step_din(d, b, din); tc = d->t[b] < j->S - 1 ? d->t[b] : j->S - 1; }
		float *x1 = d->X1 + (size_t)b * d->ld1 + m->h1, *x2 = d->X2 + (size_t)b * d->ld2 + m->h1 + 2 * m->d + m->h2;
		dyn_inputs(m, j, din, tc, x1);
		memcpy(x2, x1, NDY * sizeof(float));
	}
}

/* the serial part of a step: the move drawn, the pen and the pointer by the plan; 1 when every job is done */
static int dec2_sample(struct dec2 *d)
{
	const struct gen2 *m = d->m;
	const int nm = m->nmix, NO = 6 * nm;
	int alldone = 1;
	for (int b = 0; b < d->B; b++) {
		struct job2 *j = d->job[b];
		if (j->done) continue;
		const float *o = d->O + (size_t)b * NO;
		const int S = j->S, tc = d->t[b] < S - 1 ? d->t[b] : S - 1;
		/* the outputs before the move: h1, h2 kept for the next step */
		memcpy(d->X1 + (size_t)b * d->ld1, d->X2 + (size_t)b * d->ld2, m->h1 * sizeof(float));
		memcpy(d->X2 + (size_t)b * d->ld2 + m->h1 + 2 * m->d, d->H2 + (size_t)b * d->ldh2, m->h2 * sizeof(float));
		d->chg[b] = 0;
		if (j->tdin) {
			memcpy(j->tmdn + d->steps * NO, o, NO * sizeof(float));
			if (d->steps + 1 >= j->tT) j->done = 1;
			else if (j->ttok[d->steps + 1] != j->ttok[d->steps]) {
				letter_input(m, d->st, j, j->ttok[d->steps + 1], d->XS + (size_t)b * pad16(m->d));
				d->chg[b] = 1;
			}
			if (!j->done) alldone = 0;
			continue;
		}
		if (job2_grow(j, nm, d->trace)) { d->cancel = 1; return 1; }
		float u = rng_u2(&d->rng[b]), ub = rng_u2(&d->rng[b]), uc = rng_u2(&d->rng[b]);
		float rr = sqrtf(-2 * logf(ub + 1e-7f)), z0 = rr * cosf(6.2831853f * uc), z1 = rr * sinf(6.2831853f * uc);
		float lg[MAXNMIX2], mx = -INFINITY, sum = 0, bias = d->bias;
		for (int i = 0; i < nm; i++) { lg[i] = o[i] * (1 + bias); if (lg[i] > mx) mx = lg[i]; }
		for (int i = 0; i < nm; i++) { lg[i] = expf(lg[i] - mx); sum += lg[i]; }
		float cdf[MAXNMIX2], acc = 0;
		for (int i = 0; i < nm; i++) { acc += lg[i] / sum; cdf[i] = acc; }
		int c = 0;
		for (int i = 0; i < nm; i++) c += cdf[i] < u * cdf[nm - 1];
		if (c > nm - 1) c = nm - 1;
		float l0 = fminf(fmaxf(o[3 * nm + 2 * c], m->sig_min), m->sig_max), l1 = fminf(fmaxf(o[3 * nm + 2 * c + 1], m->sig_min), m->sig_max);
		float s0 = expf(l0 - bias), s1 = expf(l1 - bias), rho = tanhf(o[5 * nm + c]) * 0.95f;
		float d0 = o[nm + 2 * c] + s0 * z0, d1 = o[nm + 2 * c + 1] + s1 * (rho * z0 + sqrtf(1 - rho * rho) * z1);
		float nx = d->pos[b][0] + d0 / m->sc, ny = d->pos[b][1] + d1 / m->sc;
		if (d->first[b]) d->xs[b] = nx;
		const int nin1 = d->nin[b] + 1;
		int eoc = (float)nin1 >= j->pl[tc], eos = 0;
		if (eoc) eos = j->plift[tc] > 0.5f;
		else for (int i = 0; i < m->kin; i++) eos |= j->pin[tc * m->kin + i] > 0 && j->pin[tc * m->kin + i] == (float)nin1;
		if (!eoc && nin1 >= m->cap) eoc = 1;
		int last = eoc && d->t[b] >= S - 1;
		eos = eos || (eoc && (tc + 1 < S ? j->sp[tc + 1] : 1)) || last;
		size_t n = j->n++;
		j->x[n] = nx; j->y[n] = ny; j->end[n] = (unsigned char)eos; j->tok[n] = d->t[b];
		if (d->trace) { j->u[n] = u; j->z[2 * n] = z0; j->z[2 * n + 1] = z1; memcpy(j->o + n * NO, o, NO * sizeof(float)); }
		d->pos[b][0] = nx; d->pos[b][1] = ny; d->dprev[b][0] = d0; d->dprev[b][1] = d1; d->upin[b] = (float)eos;
		d->nin[b] = eoc ? 0 : nin1; d->first[b] = eoc; d->t[b] += eoc;
		if (last) j->done = 1;
		if (d->step_cb && d->step_cb(d->step_arg, b, j)) { d->cancel = 1; return 1; }
		if (j->done) continue;
		alldone = 0;
		if (eoc) {
			letter_input(m, d->st, j, d->t[b] < S - 1 ? d->t[b] : S - 1, d->XS + (size_t)b * pad16(m->d));
			d->chg[b] = 1;
		}
	}
	return alldone;
}

struct targ2 { struct dec2 *d; int tid; atomic_int *go; };

static void *worker2(void *a_)
{
	struct targ2 *a = a_;
	struct dec2 *d = a->d;
	int ls = 0, go;
	while (!(go = atomic_load(a->go))) sched_yield();
	if (go < 0) return NULL;
	for (;;) {
		if (a->tid == 0) dec2_inputs(d);
		barrier_wait(&d->bar, &ls);
		dec2_core(d, a->tid, &ls);
		if (a->tid == 0) {
			int all = dec2_sample(d);
			d->steps++;
			d->stop = all || d->cancel || d->steps >= d->limit;
		}
		barrier_wait(&d->bar, &ls);
		if (d->stop) break;
	}
	return NULL;
}

/* B jobs in lockstep on nthr threads; each job's result is that of the job alone */
static int decode2(const struct gen2 *m, const struct gen2_style *st, struct job2 **jobs, int B, float bias, float samebias, int nthr,
		   int trace, int (*cb)(void *, int, const struct job2 *), void *cb_arg)
{
	struct dec2 *d = calloc(1, sizeof *d);
	if (!d) return -1;
	const int D = m->d, h1 = m->h1, h2 = m->h2;
	d->m = m; d->st = st; d->B = B; d->bias = bias; d->samebias = samebias; d->trace = trace; d->step_cb = cb; d->step_arg = cb_arg;
	d->ld1 = m->l1.ld; d->ld2 = m->l2.ld; d->ldq = pad16(3 * D); d->lda = pad16(3 * D) + pad16(D); d->ldp = pad16(st->N + 1);
	d->ldh2 = pad16(h2);
	d->X1 = zalloc((size_t)B * d->ld1); d->X2 = zalloc((size_t)B * d->ld2); d->Y1 = zalloc((size_t)B * 4 * h1); d->Y2 = zalloc((size_t)B * 4 * h2);
	d->c1 = zalloc((size_t)B * h1); d->c2 = zalloc((size_t)B * h2); d->Q = zalloc((size_t)B * d->ldq); d->A = zalloc((size_t)B * d->lda);
	d->H2 = zalloc((size_t)B * d->ldh2); d->O = zalloc((size_t)B * 6 * m->nmix); d->P = zalloc((size_t)B * m->H * d->ldp);
	d->QH = zalloc((size_t)B * m->H * pad16(m->dh)); d->XS = zalloc((size_t)B * pad16(D)); d->S1 = zalloc((size_t)B * 4 * h1);
	d->S2 = zalloc((size_t)B * 4 * h2);
	int ok = d->X1 && d->X2 && d->Y1 && d->Y2 && d->c1 && d->c2 && d->Q && d->A && d->H2 && d->O && d->P && d->QH && d->XS && d->S1 && d->S2;
	d->limit = 1;
	for (int b = 0; b < B && ok; b++) {
		struct job2 *j = jobs[b];
		d->job[b] = j;
		uint64_t s = j->stream;
		d->rng[b] = splitmix2(&s) | 1;
		d->upin[b] = 1; d->first[b] = 1;
		long lim = j->tdin ? j->tT : (long)j->S * m->cap + 2;
		if (lim > d->limit) d->limit = lim;
		letter_input(m, st, j, j->tdin ? j->ttok[0] : 0, d->XS + (size_t)b * pad16(D));
		d->chg[b] = 1;
	}
	if (ok) {
		struct targ2 args[16];
		pthread_t th[16];
		atomic_int go = 0;
		int started = 0;
		if (nthr > 16) nthr = 16;
		if (nthr < 1) nthr = 1;
		for (int i = 0; i < nthr; i++) args[i] = (struct targ2){ d, i, &go };
		for (int i = 1; i < nthr; i++) {
			if (pthread_create(&th[i], NULL, worker2, &args[i])) break;
			started++;
		}
		if (started < nthr - 1) {
			atomic_store(&go, -1);
			for (int i = 1; i <= started; i++) pthread_join(th[i], NULL);
			nthr = 1;
			atomic_store(&go, 0);
			args[0].tid = 0;
		}
		d->nthr = nthr;
		d->bar.n = nthr;
		atomic_store(&go, 1);
		worker2(&args[0]);
		for (int i = 1; i < nthr; i++) pthread_join(th[i], NULL);
	}
	int rc = ok ? (d->cancel ? 1 : 0) : -1;
	free(d->X1); free(d->X2); free(d->Y1); free(d->Y2); free(d->c1); free(d->c2); free(d->Q); free(d->A); free(d->H2); free(d->O);
	free(d->P); free(d->QH); free(d->XS); free(d->S1); free(d->S2);
	free(d);
	return rc;
}

/* ------------------------------------------------------------------ drafts */

struct line2 { int first, nwords; int wfirst[MAXS2], wlen[MAXS2]; int cp[MAXS2]; int word[MAXS2]; };

/* streaming: the lines of a group decode together; their words are handed out in text order, the first unfinished
 * line's as they come, a few points at a time, the later lines' held until their turn */
struct sctx2 {
	const struct hw_gen_opts *o;
	const struct line2 *ln;          /* the group's lines */
	struct job2 *const *jobs;
	int ngroup, nwords;
	int cur, wcur;                   /* the line being handed out, its word */
	size_t sent;
	int npend, wn;
	float x[8], y[8];
	unsigned char end[8];
	int ch[8];
	float xmin, xmax;
};

static int s2_flush(struct sctx2 *s)
{
	if (!s->npend) return 0;
	const struct line2 *L = &s->ln[s->cur];
	struct hw_gen_emit e = { HW_GEN_EMIT_POINTS, L->first + s->wcur, s->nwords, 1, (size_t)s->npend, s->x, s->y, s->end, s->ch, 0, 0, NAN };
	s->npend = 0;
	return s->o->stream(s->o->stream_arg, &e);
}

static int s2_close(struct sctx2 *s, float gap)
{
	const struct line2 *L = &s->ln[s->cur];
	if (s2_flush(s)) return 1;
	struct hw_gen_emit e = { HW_GEN_EMIT_CHUNK, L->first + s->wcur, s->nwords, s->wn >= 2, 0, NULL, NULL, NULL, NULL,
				 s->wn >= 2 ? s->xmin : 0, s->wn >= 2 ? s->xmax : 0, s->wn >= 2 ? gap : NAN };
	s->wn = 0; s->xmin = INFINITY; s->xmax = -INFINITY;
	return s->o->stream(s->o->stream_arg, &e);
}

static int s2_advance(struct sctx2 *s, int final)
{
	while (s->cur < s->ngroup) {
		const struct line2 *L = &s->ln[s->cur];
		const struct job2 *j = s->jobs[s->cur];
		while (s->sent < j->n) {
			size_t i = s->sent;
			int w = L->word[j->tok[i] < L->wfirst[L->nwords - 1] + L->wlen[L->nwords - 1] ? j->tok[i] : 0];
			if (w != s->wcur) {
				if (s2_close(s, j->x[i] - s->xmax)) return 1;
				for (s->wcur++; s->wcur < w; s->wcur++) if (s2_close(s, NAN)) return 1;
				continue;
			}
			s->sent++;
			s->x[s->npend] = j->x[i]; s->y[s->npend] = j->y[i]; s->end[s->npend] = j->end[i]; s->ch[s->npend] = L->cp[j->tok[i]];
			s->npend++; s->wn++;
			if (j->x[i] < s->xmin) s->xmin = j->x[i];
			if (j->x[i] > s->xmax) s->xmax = j->x[i];
			if (s->npend == 8 && s2_flush(s)) return 1;
		}
		if (!(final || j->done)) return 0;
		for (; s->wcur < L->nwords; s->wcur++) if (s2_close(s, NAN)) return 1;
		s->cur++; s->wcur = 0; s->sent = 0;
	}
	return 0;
}

static int s2_step(void *arg, int b, const struct job2 *j)
{
	(void)b; (void)j;
	return s2_advance(arg, 0);
}

int hw_gen2_draw(const struct hw_gen *g, const struct hw_gen_style *style, const char *text, const struct hw_gen_opts *opts,
		 struct hw_gen_draft **out, char *err, size_t errlen)
{
	const struct gen2 *m = hw_gen2_of(g);
	const struct gen2_style *st = style->line;
	*out = NULL;
	if (!st) { snprintf(err, errlen, "the style is not one of architecture 2"); return -1; }
	int nd = opts->drafts;
	if (nd < 1 || nd > 4096) { snprintf(err, errlen, "drafts: 1 to 4096"); return -1; }
	size_t tl = strlen(text);
	unsigned *cps = malloc((tl + 1) * sizeof *cps);
	struct line2 *ln = NULL;
	struct job2 *jobs = NULL;
	struct hw_gen_draft *dr = NULL;
	int ret = -1, nl = 0, nw = 0;
	if (!cps) { snprintf(err, errlen, "out of memory"); return -1; }
	size_t nch = hw_utf8_decode(text, cps, tl + 1);
	for (size_t i = 0; i < nch; i++)
		if (cps[i] != ' ' && !hw_gen_class(g, cps[i])) { snprintf(err, errlen, "the generator can't write U+%04X", cps[i]); goto done; }
	/* words, then lines of whole words of at most line_chars characters (spaces between them counted) */
	int lc = opts->line_chars > 0 ? opts->line_chars : opts->line_chars < 0 ? 1 : m->line_chars;
	ln = calloc(nch / 2 + 2, sizeof *ln);
	if (!ln) { snprintf(err, errlen, "out of memory"); goto done; }
	for (size_t i = 0; i < nch;) {
		if (cps[i] == ' ') { i++; continue; }
		size_t j = i;
		while (j < nch && cps[j] != ' ') j++;
		int wl = (int)(j - i);
		if (wl > MAXS2) { snprintf(err, errlen, "a word of %d characters doesn't fit", wl); goto done; }
		struct line2 *L = nl ? &ln[nl - 1] : NULL;
		int len = 0;
		if (L) { for (int w = 0; w < L->nwords; w++) len += L->wlen[w]; len += L->nwords - 1; }
		if (!L || len + 1 + wl > lc || L->wfirst[L->nwords - 1] + L->wlen[L->nwords - 1] + wl > MAXS2) {
			L = &ln[nl++];
			L->first = nw;
		}
		int k = L->nwords ? L->wfirst[L->nwords - 1] + L->wlen[L->nwords - 1] : 0;
		L->wfirst[L->nwords] = k; L->wlen[L->nwords] = wl;
		for (int q = 0; q < wl; q++) { L->cp[k + q] = (int)i + q; L->word[k + q] = L->nwords; }
		L->nwords++; nw++;
		i = j;
	}
	if (!nl) { snprintf(err, errlen, "nothing to write"); goto done; }
	size_t nj = (size_t)nd * nl;
	jobs = calloc(nj, sizeof *jobs);
	dr = calloc((size_t)nd, sizeof *dr);
	if (!jobs || !dr) { snprintf(err, errlen, "out of memory"); goto done; }
	for (int d = 0; d < nd; d++)
		for (int l = 0; l < nl; l++) {
			struct job2 *j = &jobs[(size_t)d * nl + l];
			const struct line2 *L = &ln[l];
			j->S = L->wfirst[L->nwords - 1] + L->wlen[L->nwords - 1];
			int cls[MAXS2];
			for (int k = 0; k < j->S; k++) {
				cls[k] = hw_gen_class(g, cps[L->cp[k]]);
				j->cls[k] = cls[k] - 2;
				j->sp[k] = k > 0 && L->word[k] != L->word[k - 1];
			}
			for (int k = j->S - 1, a = 0; k >= 0; k--) { j->spa[k] = a; a += j->sp[k]; }
			if (hw_gen2_plan(g, style, cls, j->sp, j->S, j->pl, j->plift, j->pin)) { snprintf(err, errlen, "out of memory"); goto done; }
			uint64_t dn = (uint64_t)(opts->first + d);
			j->stream = opts->seed * 0x9e3779b97f4a7c15ULL ^ (dn + 1) * 0xbf58476d1ce4e5b9ULL ^ ((uint64_t)l + 1) * 0x94d049bb133111ebULL;
		}
	const float bias = opts->bias >= 0 ? opts->bias : m->bias, sb = opts->samebias_set ? opts->samebias : m->samebias;
	const int grp = opts->group < 1 ? 8 : opts->group > MAXB2 ? MAXB2 : opts->group;
	const int trace = opts->trace != NULL;
	if (opts->stream && nd != 1) { snprintf(err, errlen, "a stream is one draft"); goto done; }
	for (size_t c0 = 0; c0 < nj; c0 += (size_t)grp) {
		int n = nj - c0 < (size_t)grp ? (int)(nj - c0) : grp;
		struct job2 *jp[MAXB2];
		for (int i = 0; i < n; i++) jp[i] = &jobs[c0 + i];
		int r;
		if (opts->stream) {
			struct sctx2 sc;
			memset(&sc, 0, sizeof sc);
			sc.o = opts; sc.ln = &ln[c0]; sc.jobs = jp; sc.ngroup = n; sc.nwords = nw; sc.xmin = INFINITY; sc.xmax = -INFINITY;
			r = decode2(m, st, jp, n, bias, sb, opts->threads, trace, s2_step, &sc);
			if (!r && s2_advance(&sc, 1)) r = 1;
		} else r = decode2(m, st, jp, n, bias, sb, opts->threads, trace, NULL, NULL);
		if (r) { snprintf(err, errlen, r > 0 ? "stopped" : "out of memory"); goto done; }
	}
	/* each word placed by its first point: the next one at the model's own space after it in the line, else the style's */
	for (int d = 0; d < nd; d++) {
		struct hw_gen_draft *o = &dr[d];
		size_t cap = 1;
		for (int l = 0; l < nl; l++) cap += jobs[(size_t)d * nl + l].n;
		o->nchars = nch;
		o->per = calloc(nch ? nch : 1, sizeof *o->per);
		o->x = malloc(cap * 4); o->y = malloc(cap * 4); o->end = malloc(cap); o->ch = malloc(cap * sizeof(int));
		o->nchunks = (size_t)nw;
		o->cpt = calloc((size_t)nw + 1, sizeof(int)); o->cfirst = calloc((size_t)nw + 1, sizeof(int)); o->clast = calloc((size_t)nw + 1, sizeof(int));
		if (!o->per || !o->x || !o->y || !o->end || !o->ch || !o->cpt || !o->cfirst || !o->clast) { snprintf(err, errlen, "out of memory"); goto done; }
		o->ok = 1;
		double cursor = 0;
		for (int l = 0; l < nl; l++) {
			const struct job2 *j = &jobs[(size_t)d * nl + l];
			const struct line2 *L = &ln[l];
			size_t i = 0;
			for (int w = 0; w < L->nwords; w++) {
				int c = L->first + w;
				size_t a = i;
				while (i < j->n && L->word[j->tok[i]] == w) i++;
				o->cpt[c] = (int)o->n; o->cfirst[c] = L->cp[L->wfirst[w]]; o->clast[c] = L->cp[L->wfirst[w] + L->wlen[w] - 1] + 1;
				if (i - a < 2) { o->ok = 0; o->cpt[c + 1] = (int)o->n; continue; }
				float xmax = -INFINITY;
				for (size_t q = a; q < i; q++) {
					o->x[o->n] = (float)((double)j->x[q] - j->x[a] + cursor);
					o->y[o->n] = j->y[q];
					o->end[o->n] = j->end[q];
					o->ch[o->n] = L->cp[j->tok[q]];
					o->per[o->ch[o->n]]++;
					if (j->x[q] > xmax) xmax = j->x[q];
					o->n++;
				}
				o->end[o->n - 1] = 1;
				double gap = w + 1 < L->nwords && i < j->n ? (double)j->x[i] - xmax : style->gap;
				cursor += (double)xmax - j->x[a] + gap;
				o->cpt[c + 1] = (int)o->n;
			}
		}
		if (!o->n) o->ok = 0;
		if (opts->trace) {
			for (int l = 0; l < nl; l++) {
				const struct job2 *j = &jobs[(size_t)d * nl + l];
				int ids[MAXS2], spb[MAXS2 + 1];
				for (int k = 0; k < j->S; k++) { ids[k] = j->cls[k] + 2; spb[k] = j->sp[k]; }
				spb[j->S] = 1;
				struct hw_gen_trace_job tj = { opts->first + d, l, j->S, (int)j->n, ids, spb, j->u, j->z, j->o, NULL,
							       j->pl, j->plift, j->pin, m->kin, m->nmix, j->x, j->y, j->end, j->tok };
				opts->trace(opts->trace_arg, &tj);
			}
		}
	}
	*out = dr;
	dr = NULL;
	ret = 0;
done:
	hw_gen_drafts_free(dr, (size_t)nd);
	if (jobs) for (size_t i = 0; i < (size_t)nd * nl; i++) job2_free(&jobs[i]);
	free(jobs); free(ln); free(cps);
	return ret;
}

int hw_gen2_teacher(const struct hw_gen *g, const struct hw_gen_style *sty, const int *cls, const int *sp, int nc, const float *pl,
		    const float *plift, const float *pin, const float *din, const int *tok, long T, float samebias, float *mdn)
{
	const struct gen2 *m = hw_gen2_of(g);
	if (!m || !sty->line || nc < 1 || nc > MAXS2 || T < 1) return -1;
	struct job2 *j = calloc(1, sizeof *j);
	if (!j) return -1;
	j->S = nc;
	for (int k = 0; k < nc; k++) {
		if (cls[k] < 2 || cls[k] >= m->nclass + 1) { free(j); return -1; }
		j->cls[k] = cls[k] - 2; j->sp[k] = sp[k]; j->pl[k] = pl[k]; j->plift[k] = plift[k];
		for (int i = 0; i < m->kin; i++) j->pin[k * m->kin + i] = pin[k * m->kin + i];
	}
	for (int k = nc - 1, a = 0; k >= 0; k--) { j->spa[k] = a; a += j->sp[k]; }
	for (long t = 0; t < T; t++) if (tok[t] < 0 || tok[t] >= nc) { free(j); return -1; }
	j->tdin = din; j->ttok = tok; j->tT = T; j->tmdn = mdn;
	struct job2 *jp = j;
	int r = decode2(m, sty->line, &jp, 1, m->bias, samebias, 1, 0, NULL, NULL);
	job2_free(j); free(j);
	return r;
}

void hw_gen2_trace_style(const struct hw_gen *g, const struct hw_gen_style *sty, FILE *f)
{
	const struct gen2_style *st = sty->line;
	(void)g;
	fprintf(f, "{\"style\":{\"xh\":%.17g,\"gap\":%.9g,\"nrows\":%d,\"ntokens\":%d,\"rows\":[", sty->xh, sty->gap, st->nrows, st->N);
	for (int i = 0; i < st->nrows; i++) {
		const struct row2 *r = &st->rows[i];
		fputs(i ? ",{\"x\":[" : "{\"x\":[", f);
		for (int p = 0; p < r->n; p++) fprintf(f, "%s%.9g", p ? "," : "", r->x[p]);
		fputs("],\"y\":[", f);
		for (int p = 0; p < r->n; p++) fprintf(f, "%s%.9g", p ? "," : "", r->y[p]);
		fputs("],\"end\":[", f);
		for (int p = 0; p < r->n; p++) fprintf(f, "%s%d", p ? "," : "", r->end[p]);
		fputs("],\"cid\":[", f);
		for (int t = 0; t < r->m; t++) fprintf(f, "%s%d", t ? "," : "", r->cid[t]);
		fputs("],\"sp\":[", f);
		for (int t = 0; t < r->m; t++) fprintf(f, "%s%d", t ? "," : "", r->sp[t]);
		fputs("],\"cs\":[", f);
		for (int t = 0; t < r->m; t++) fprintf(f, "%s%d", t ? "," : "", r->cs[t]);
		fputs("],\"ce\":[", f);
		for (int t = 0; t < r->m; t++) fprintf(f, "%s%d", t ? "," : "", r->ce[t]);
		fputs("]}", f);
	}
	fputs("]}}\n", f);
}
