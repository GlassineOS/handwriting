// SPDX-License-Identifier: GPL-2.0-or-later
// Adaptation (spec FR-009): the encoder of the base model stays frozen; a head (a
// residual bottleneck adapter in front of the output layer, starting as the identity, as
// in train/src/glassine_train/adapt.py) is trained with CTC on the person's samples.
// One in five samples (by its id) is held back and never trained on; the new head is kept
// only when it reads those better than the head in use, which then becomes the previous.
#include <dirent.h>
#include <errno.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "adapt.h"
#include "lines.h"
#include "calib.h"
#include "ctc.h"
#include "kit.h"
#include "recog.h"
#include "sample.h"
#include "size.h"
#include "store.h"

#define HDR_BYTES 56

char *hw_adapt_serialize(const struct hw_head *h, const struct hw_adapt_info *in, size_t *len)
{
	size_t n = HDR_BYTES + h->nparam * sizeof(float);
	unsigned char *b = calloc(1, n);
	if (!b) return NULL;
	uint32_t v = HW_GHA_VERSION;
	memcpy(b, HW_GHA_MAGIC, 4);
	memcpy(b + 4, &v, 4);
	memcpy(b + 8, &in->base, 8);
	uint32_t w[5] = { h->rank, h->dim, h->nclass, in->ntrain, in->nheld };
	memcpy(b + 16, w, sizeof w);
	memcpy(b + 36, &in->cer, 4);
	memcpy(b + 40, &in->cer_before, 4);
	memcpy(b + 44, &in->time, 8);
	memcpy(b + 52, &in->temp, 4);
	memcpy(b + HDR_BYTES, h->mem, h->nparam * sizeof(float));
	*len = n;
	return (char *)b;
}

static unsigned char *read_all(const char *path, size_t *len)
{
	FILE *f = fopen(path, "re");
	if (!f) return NULL;
	fseek(f, 0, SEEK_END);
	long n = ftell(f);
	fseek(f, 0, SEEK_SET);
	unsigned char *b = n > 0 ? malloc((size_t)n) : NULL;
	if (b && fread(b, 1, (size_t)n, f) != (size_t)n) { free(b); b = NULL; }
	fclose(f);
	*len = (size_t)n;
	return b;
}

static int parse_info(const unsigned char *b, size_t len, struct hw_adapt_info *in, uint32_t *dim, uint32_t *nclass)
{
	uint32_t v, w[5];
	if (len < HDR_BYTES || memcmp(b, HW_GHA_MAGIC, 4)) return -1;
	memcpy(&v, b + 4, 4);
	if (v != HW_GHA_VERSION) return -1;
	memcpy(&in->base, b + 8, 8);
	memcpy(w, b + 16, sizeof w);
	in->rank = w[0]; *dim = w[1]; *nclass = w[2]; in->ntrain = w[3]; in->nheld = w[4];
	memcpy(&in->cer, b + 36, 4);
	memcpy(&in->cer_before, b + 40, 4);
	memcpy(&in->time, b + 44, 8);
	memcpy(&in->temp, b + 52, 4);       /* 0 in a head made before calibration */
	if (!(in->temp >= HW_CALIB_MIN && in->temp <= HW_CALIB_MAX)) in->temp = 0;
	return 0;
}

int hw_adapt_info(const char *path, struct hw_adapt_info *info)
{
	size_t len;
	unsigned char *b = read_all(path, &len);
	uint32_t d, c;
	int r = b ? parse_info(b, len, info, &d, &c) : -1;
	free(b);
	return r;
}

int hw_adapt_load(const char *path, const struct hw_model *m, struct hw_head *h, struct hw_adapt_info *info)
{
	size_t len;
	unsigned char *b = read_all(path, &len);
	uint32_t dim, nclass;
	if (!b || parse_info(b, len, info, &dim, &nclass) || info->base != m->hash || dim != m->base.dim ||
	    nclass != m->base.nclass || info->rank > 4096) {
		free(b);
		return -1;
	}
	if (hw_head_init(h, &m->base, info->rank)) { free(b); return -1; }
	if (len != HDR_BYTES + h->nparam * sizeof(float)) { hw_head_free(h); free(b); return -1; }
	memcpy(h->mem, b + HDR_BYTES, h->nparam * sizeof(float));
	if (!h->rank) h->bup = NULL;
	h->temp = info->temp;
	free(b);
	return 0;
}

/* ---------------------------------------------------------------- conditions */

static int read_word(const char *path, char *out, size_t n)
{
	FILE *f = fopen(path, "re");
	if (!f) return -1;
	int ok = fgets(out, (int)n, f) != NULL;
	fclose(f);
	if (!ok) return -1;
	out[strcspn(out, "\r\n")] = 0;
	return 0;
}

int hw_charging(void)
{
	const char *root = getenv("GLASSINE_HANDWRITING_SYSFS");
	if (!root || !*root) root = "/sys/class/power_supply";
	DIR *d = opendir(root);
	if (!d) return 1;               /* no power supply class: a machine on mains */
	struct dirent *e;
	int batteries = 0, charging = 0;
	while ((e = readdir(d))) {
		if (e->d_name[0] == '.') continue;
		char p[4096], type[64], v[64];
		snprintf(p, sizeof p, "%s/%s/type", root, e->d_name);
		if (read_word(p, type, sizeof type)) continue;
		if (!strcmp(type, "Battery")) {
			batteries++;
			snprintf(p, sizeof p, "%s/%s/status", root, e->d_name);
			if (!read_word(p, v, sizeof v) && (!strcmp(v, "Charging") || !strcmp(v, "Full"))) charging = 1;
		} else if (!strcmp(type, "Mains") || !strncmp(type, "USB", 3)) {
			snprintf(p, sizeof p, "%s/%s/online", root, e->d_name);
			if (!read_word(p, v, sizeof v) && !strcmp(v, "1")) charging = 1;
		}
	}
	closedir(d);
	return charging || !batteries;
}

int hw_idle(void)
{
	const char *p = getenv("GLASSINE_HANDWRITING_LOADAVG");
	char v[128];
	if (read_word(p && *p ? p : "/proc/loadavg", v, sizeof v)) return 1;
	return strtod(v, NULL) < 1.0;
}

/* ---------------------------------------------------------------- training */

struct item {
	float *frames;
	char *text;                     /* the sample's text (held-back items and kit lines: compared) */
	long T;
	int lab[HW_MAX_LABELS];
	int L;
	unsigned cp[HW_MAX_LABELS];
	char lang[36];                  /* the sample's language (held-back items: the keep rule's parts) */
};

static void items_free(struct item *it, size_t n)
{
	for (size_t i = 0; i < n; i++) { free(it[i].frames); free(it[i].text); }
	free(it);
}

/* character error rate of a head on items */
static double cer(const struct hw_head *h, const struct hw_model *m, const struct item *it, size_t n)
{
	size_t err = 0, tot = 0;
	for (size_t i = 0; i < n; i++) {
		float *lp = malloc((size_t)it[i].T * h->nclass * sizeof *lp);
		if (!lp) return 1e9;
		hw_head_forward(h, it[i].frames, it[i].T, lp, NULL, NULL);
		int lab[HW_MAX_LABELS];
		int L = hw_ctc_greedy(lp, it[i].T, (int)h->nclass, lab, HW_MAX_LABELS);
		unsigned cp[HW_MAX_LABELS];
		for (int k = 0; k < L; k++) cp[k] = m->charset[lab[k] - 1];
		err += hw_edit(it[i].cp, (size_t)it[i].L, cp, (size_t)L);
		tot += (size_t)it[i].L;
		free(lp);
	}
	return tot ? (double)err / (double)tot : 1.0;
}

static double rate(size_t e, size_t n) { return n ? (double)e / (double)n : 0; }

/* a head's result on the held-back items, in the keep rule's parts */
static void parts_of(const struct hw_head *h, const struct hw_model *m, const struct item *it, size_t n,
		     struct hw_adapt_parts *p)
{
	memset(p, 0, sizeof *p);
	for (size_t i = 0; i < n; i++) {
		float *lp = malloc((size_t)it[i].T * h->nclass * sizeof *lp);
		if (!lp) continue;
		hw_head_forward(h, it[i].frames, it[i].T, lp, NULL, NULL);
		int lab[HW_MAX_LABELS];
		int L = hw_ctc_greedy(lp, it[i].T, (int)h->nclass, lab, HW_MAX_LABELS);
		unsigned cp[HW_MAX_LABELS];
		for (int k = 0; k < L; k++) cp[k] = m->charset[lab[k] - 1];
		size_t e = hw_edit(it[i].cp, (size_t)it[i].L, cp, (size_t)L);
		free(lp);
		if (it[i].L == 1) { p->lchars++; p->lerr += e; continue; }
		p->tchars += (size_t)it[i].L; p->terr += e;
		int k;
		for (k = 0; k < p->nlang && strcmp(p->lang[k], it[i].lang); k++) {}
		if (k == p->nlang && k < HW_PARTS_LANGS) { snprintf(p->lang[k], sizeof p->lang[k], "%s", it[i].lang); p->nlang++; }
		if (k < p->nlang) { p->lc[k] += (size_t)it[i].L; p->le[k] += e; }
	}
}

static int keep_min(int which, int dflt)
{
	/* $GLASSINE_HANDWRITING_KEEP_MIN=LONE,TEXT,LANG replaces the counts (tests) */
	const char *e = getenv("GLASSINE_HANDWRITING_KEEP_MIN");
	int v[3] = { HW_KEEP_MIN_LONE, HW_KEEP_MIN_TEXT, HW_KEEP_MIN_LANG };
	if (e && sscanf(e, "%d,%d,%d", &v[0], &v[1], &v[2]) == 3) return v[which];
	return dflt;
}

int hw_adapt_keep(const struct hw_adapt_parts *c, const struct hw_adapt_parts *u, const struct hw_adapt_parts *b,
		  const char **why)
{
	static char lw[48];
	const char *w;
	int keep;
	if (!why) why = &w;
	if ((int)c->lchars < keep_min(0, HW_KEEP_MIN_LONE) || (int)c->tchars < keep_min(1, HW_KEEP_MIN_TEXT)) {
		keep = rate(c->terr + c->lerr, c->tchars + c->lchars) < rate(u->terr + u->lerr, u->tchars + u->lchars);
		*why = keep ? "plain ok" : "plain no-gain";
		return keep;
	}
	double tref = rate(u->terr, u->tchars), lref = rate(u->lerr, u->lchars);
	if (b) {
		double x = rate(b->terr, b->tchars), y = rate(b->lerr, b->lchars);
		if (x < tref) tref = x;
		if (y < lref) lref = y;
	}
	if (rate(c->terr, c->tchars) > tref + HW_KEEP_TEXT) { *why = "rule text"; return 0; }
	for (int k = 0; k < c->nlang; k++) {
		if ((int)c->lc[k] < keep_min(2, HW_KEEP_MIN_LANG)) continue;
		double ref = -1;
		for (int j = 0; j < u->nlang; j++) if (!strcmp(u->lang[j], c->lang[k])) ref = rate(u->le[j], u->lc[j]);
		if (b) for (int j = 0; j < b->nlang; j++)
			if (!strcmp(b->lang[j], c->lang[k]) && (ref < 0 || rate(b->le[j], b->lc[j]) < ref)) ref = rate(b->le[j], b->lc[j]);
		/* the margin: a language with few held-back characters can't be told apart below one standard
		 * error of its rate (German, ~1000 characters, 7 %: 0.8 points; retrainings differ by that much) */
		double lm = HW_KEEP_LANG, se = ref >= 0 && c->lc[k] ? sqrt(ref * (1 - ref) / (double)c->lc[k]) : 0;
		if (se > lm) lm = se;
		if (ref >= 0 && rate(c->le[k], c->lc[k]) > ref + lm) {
			snprintf(lw, sizeof lw, "rule lang:%s", c->lang[k]);
			*why = lw;
			return 0;
		}
	}
	if (rate(c->lerr, c->lchars) > lref + HW_KEEP_LONE) { *why = "rule lone"; return 0; }
	if (!(rate(c->terr, c->tchars) < rate(u->terr, u->tchars) || rate(c->lerr, c->lchars) < rate(u->lerr, u->lchars))) {
		*why = "rule no-gain";
		return 0;
	}
	*why = "rule ok";
	return 1;
}

/* the head's temperature fitted on items (calib.h); 0 when nothing could be fitted */
static double fit_temp(const struct hw_head *h, const struct item *it, size_t n)
{
	struct hw_calib_item *ci = calloc(n + 1, sizeof *ci);
	float **lp = calloc(n + 1, sizeof *lp);
	double t = 0;
	size_t k = 0;
	if (!ci || !lp) goto out;
	for (size_t i = 0; i < n; i++) {
		if (!(lp[i] = malloc((size_t)it[i].T * h->nclass * sizeof **lp))) goto out;
		hw_head_forward(h, it[i].frames, it[i].T, lp[i], NULL, NULL);
		ci[k++] = (struct hw_calib_item){ lp[i], it[i].T, (int)h->nclass, it[i].lab, it[i].L };
	}
	t = hw_calib_fit(ci, k, NULL, NULL);
out:
	for (size_t i = 0; lp && i < n; i++) free(lp[i]);
	free(lp); free(ci);
	return t;
}

/* a new head starts from the head in use for this base model when there is one of the same shape,
 * else it is the identity adapter on the base model (a new person, or another base model: its heads
 * didn't load) */
static void start_from_use(struct hw_head *h, const struct hw_lang *l)
{
	if (l->has_adapted > 0 && l->adapted.nparam == h->nparam && l->adapted.rank == h->rank && l->adapted.dim == h->dim)
		memcpy(h->mem, l->adapted.mem, h->nparam * sizeof(float));
}

/* the head kept is part way from the head in use to the retrained one (HW_ADAPT_BLEND): a retraining
 * is one draw, and one draw on its own moved German by up to a point either way while English moved
 * the other way; with the head in use in it the draw's noise is halved. Nothing to blend with: unchanged. */
static void blend_with_use(struct hw_head *h, const struct hw_lang *l)
{
	if (l->has_adapted > 0 && l->adapted.nparam == h->nparam && l->adapted.rank == h->rank && l->adapted.dim == h->dim)
		for (size_t p = 0; p < h->nparam; p++)
			h->mem[p] = (1.0f - HW_ADAPT_BLEND) * l->adapted.mem[p] + HW_ADAPT_BLEND * h->mem[p];
}

/* the adaptation in use, without a temperature (made before calibration), gets the one its
 * held-back samples give; the file is written again with it, nothing else changed */
static int calibrate_current(const struct hw_lang *l, const char *rel, const char *cur, const struct item *he, size_t nhe)
{
	struct hw_adapt_info in;
	if (l->has_adapted <= 0 || l->adapted.temp > 0 || hw_adapt_info(cur, &in) || in.base != l->model.hash) return 0;
	in.temp = (float)fit_temp(&l->adapted, he, nhe);
	if (!(in.temp > 0)) return 0;
	size_t len;
	char *bin = hw_adapt_serialize(&l->adapted, &in, &len), crel[192];
	snprintf(crel, sizeof crel, "%s/current", rel);
	int r = bin && !hw_store_replace(crel, bin, len) ? 1 : -1;
	free(bin);
	return r;
}

#define HW_AVG_EPOCHS 2

struct adam { float *m, *v; long step; };

/* a failure is never silent: its reason on stderr, whatever the options */
static void fail(const char *lang, const char *fmt, ...)
{
	va_list ap;
	fprintf(stderr, "glassine-handwriting: adapt %s: ", lang);
	va_start(ap, fmt);
	vfprintf(stderr, fmt, ap);
	va_end(ap);
	fputc('\n', stderr);
}

int hw_adapt_lang(const char *lang, char *out, size_t n) { return hw_lang_base(lang, out, n); }

/* which head to keep, by the character error on the held-back real samples (spec 010 FR-008) */
int hw_adapt_choose(double inuse, double real, double kit, int have_kit)
{
	if (have_kit && kit < real && kit < inuse) return HW_ADAPT_KIT;
	if (have_kit ? real < inuse : kit < inuse) return HW_ADAPT_REAL;
	return HW_ADAPT_NONE;
}

/* The adaptation belongs to the base model, so to its language `base`: it learns from the samples
 * of every language that reads with that base model, its own and the layers over it (a layer
 * reads with the base model of the default languages, hw_lang_base). mine[i] for sample i. */
static void mark_mine(const char *base, const char *const *slang, size_t n, char *mine)
{
	char seen[8][36], res[8];
	int ns = 0;
	for (size_t i = 0; i < n; i++) {
		int k, r;
		for (k = 0; k < ns; k++) if (!strcmp(seen[k], slang[i])) break;
		if (k < ns) r = res[k];
		else {
			char b[36];
			r = !strcmp(slang[i], base) || (!hw_lang_base(slang[i], b, sizeof b) && !strcmp(b, base));
			if (ns < 8) { snprintf(seen[ns], 36, "%s", slang[i]); res[ns++] = (char)r; }
		}
		mine[i] = (char)r;
	}
}

static void train(struct hw_head *h, struct item *it, size_t n, const struct hw_adapt_opts *o, int *aborted)
{
	size_t D = h->dim, r = h->rank, P = h->nparam;
	float *grad = calloc(P, sizeof *grad);
	struct adam a = { calloc(P, sizeof(float)), calloc(P, sizeof(float)), 0 };
	size_t *order = malloc(n * sizeof *order);
	/* the new head is the mean of the weights over the last HW_AVG_EPOCHS epochs: the same cost, and
	 * a head that varies much less with the order the samples came in */
	float *avg = calloc(P, sizeof *avg);
	long navg = 0;
	if (!grad || !a.m || !a.v || !order || !avg) goto out;
	for (size_t i = 0; i < n; i++) order[i] = i;
	unsigned long long seed = 0x2545F4914F6CDD1DULL;
	for (int ep = 0; ep < o->epochs; ep++) {
		double eploss = 0;
		if (!o->force && !hw_charging()) { *aborted = 1; break; }
		if (o->progress) { printf("epoch\t%d\t%d\n", ep + 1, o->epochs); fflush(stdout); }
		for (size_t i = n; i > 1; i--) {      /* shuffle (xorshift) */
			seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17;
			size_t j = (size_t)(seed % i), t = order[i - 1];
			order[i - 1] = order[j]; order[j] = t;
		}
		for (size_t b0 = 0; b0 < n; b0 += (size_t)o->batch) {
			size_t b1 = b0 + (size_t)o->batch < n ? b0 + (size_t)o->batch : n;
			memset(grad, 0, P * sizeof *grad);
			for (size_t bi = b0; bi < b1; bi++) {
				struct item *x = &it[order[bi]];
				double loss = hw_head_grad(h, x->frames, x->T, x->lab, x->L, grad,
							   1.0f / ((float)x->L * (float)(b1 - b0)));
				if (isfinite(loss)) eploss += loss / x->L;
			}
			/* Adam (beta 0.9, 0.999, eps 1e-8) */
			a.step++;
			float b1c = 1 - powf(0.9f, (float)a.step), b2c = 1 - powf(0.999f, (float)a.step);
			for (size_t p = 0; p < P; p++) {
				if (!r && p < 2 * r * D + r + D) continue;
				a.m[p] = 0.9f * a.m[p] + 0.1f * grad[p];
				a.v[p] = 0.999f * a.v[p] + 0.001f * grad[p] * grad[p];
				h->mem[p] -= o->lr * (a.m[p] / b1c) / (sqrtf(a.v[p] / b2c) + 1e-8f);
			}
			if (ep >= o->epochs - HW_AVG_EPOCHS) {
				navg++;
				for (size_t p = 0; p < P; p++) avg[p] += (h->mem[p] - avg[p]) / (float)navg;
			}
		}
		if (o->verbose > 1) fprintf(stderr, "epoch %d loss %.4f\n", ep, eploss / (double)n);
	}
out:
	if (avg && navg && !*aborted) memcpy(h->mem, avg, P * sizeof *avg);
	free(avg);
	free(grad); free(a.m); free(a.v); free(order);
}

static uint64_t id_value(const char *id) { return strtoull(id, NULL, 16); }

/* one sample in five, by its id, is held back (never learned from): the same rule for the
 * adaptation and for the kit, which keeps its lines and its style away from them (spec 010 FR-008) */
int hw_held_back(const char *id) { return id_value(id) % 5 == 0; }

static void progress(const struct hw_adapt_opts *o, const char *fmt, ...)
{
	if (!o->progress) return;
	va_list ap;
	va_start(ap, fmt);
	vprintf(fmt, ap);
	va_end(ap);
	putchar('\n');
	fflush(stdout);
}

/* state: USABLE GEN TIME ID of the last run: TIME and ID of the newest sample it saw (since
 * this version) */
struct state { unsigned long usable, gen; long long time; char id[17]; long kit; };

static void read_state(const char *lang, struct state *st)
{
	char statep[4096], buf[128];
	memset(st, 0, sizeof *st);
	st->time = -1;
	hw_store_adaptation_path(statep, sizeof statep, lang, "state");
	FILE *sf = fopen(statep, "re");
	if (sf) { if (fgets(buf, sizeof buf, sf)) sscanf(buf, "%lu %lu %lld %16s %ld", &st->usable, &st->gen, &st->time, st->id, &st->kit); fclose(sf); }
}

/* samples stored after the newest one the last run saw (all, when there was none) */
static long fresh_since(const struct hw_entry *es, size_t ne, const char *mine, const struct state *st)
{
	long k = 0;
	size_t from = 0;
	int found = 0;
	for (size_t i = 0; st->id[0] && i < ne; i++) if (!strcmp(es[i].meta.id, st->id)) { from = i + 1; found = 1; }
	for (size_t i = from; i < ne; i++)
		k += mine[i] && (found || es[i].meta.time > st->time);
	return k;
}

/* a sample confirmed before the base model's training data ended: the model learned from it
 * already, so an adaptation neither learns from it nor checks against it */
static int in_base(const struct hw_model *m, const struct hw_entry *e)
{
	return m->trained_until > 0 && e->meta.time <= m->trained_until;
}

/* A sample line as an item to train or check on: its features through the base model's
 * encoder, its labels. 1 made (*out), 0 not usable (a character the model can't read, too
 * short for its text, not a sample). The same for a real sample and a kit line. */
static int build_one(const struct hw_model *m, const char *lang, int at, struct hw_sample s, struct item *out)
{
	struct item x = { 0 };
	int ok = 1;
	size_t nc = hw_utf8_decode(s.text, x.cp, HW_MAX_LABELS);
	if (!nc || nc > HW_MAX_LABELS) ok = 0;
	for (size_t k = 0; ok && k < nc; k++) {
		x.lab[k] = hw_class_of(m, x.cp[k]);
		if (!x.lab[k]) ok = 0;
	}
	x.L = (int)nc;
	if (ok) {
		struct hw_stroke *st = calloc(s.nstrokes + 1, sizeof *st);
		float *feats = NULL;
		long rows = -1;
		if (st && at) {
			/* the sample's reference: the person's letters in its units, else its
			 * area's line; its guides at two thirds of each line (the samples app's) */
			hw_sample_strokes(&s, st);
			struct hw_size_ref ref;
			double base = s.area.set && s.area.line > 0 ? s.area.box[1] + s.area.line * 2 / 3 : NAN, b;
			hw_size_ref_for(lang, &s.units, &s.area, base, &ref);
			double h = hw_size_ref_height(&ref, st, s.nstrokes, &b), tilt, mid, x0;
			if (h > 0 || !hw_line_metrics(st, s.nstrokes, &tilt, &h, &mid, &x0)) {
				/* a lone character with no guide: its bottom is the baseline, as when it is read (recog.c) */
				double bot, ht;
				if (!isfinite(b) && hw_lone_ink(st, s.nstrokes, h, &bot, &ht)) b = bot;
				rows = hw_features_ref(st, s.nstrokes, h, b, &feats, NULL);
			}
		} else if (st)
			rows = (hw_sample_strokes(&s, st), hw_features(st, s.nstrokes, &feats, NULL));
		free(st);
		x.T = rows > 0 ? hw_encode(m, feats, rows, &x.frames) : -1;
		free(feats);
		int need = x.L;
		for (int k = 1; k < x.L; k++) need += x.lab[k] == x.lab[k - 1];
		if (x.T < need) ok = 0;
	}


	if (ok) x.text = strdup(s.text);
	if (!ok || !x.text) { free(x.frames); free(x.text); return 0; }
	*out = x;
	return 1;
}

/* The lines of a sample's ink, each character's line by its first stroke. Returns the number of
 * lines (1: one line or not splittable here), line_of per stroke, cline per character of the text
 * (-1 for a space, which belongs to no line unless it lies inside one). */
#define ITEM_LINES 8
static int sample_lines(const struct hw_model *m, const char *lang, int at, const struct hw_sample *s, int *line_of)
{
	struct hw_stroke *st = calloc(s->nstrokes + 1, sizeof *st);
	if (!st) return 1;
	hw_sample_strokes(s, st);
	double h = 0;
	if (at && m->version == HW_GHM_VERSION_REF) {
		struct hw_size_ref ref;
		double base = s->area.set && s->area.line > 0 ? s->area.box[1] + s->area.line * 2 / 3 : NAN, b;
		hw_size_ref_for(lang, &s->units, &s->area, base, &ref);
		h = hw_size_ref_height(&ref, st, s->nstrokes, &b);
	}
	int nl = hw_lines(st, s->nstrokes, h, line_of);
	free(st);
	return nl;
}

/* A sample line as items: one, or for ink over several lines one per line, with the part of the
 * text its strokes were written for (spec 001 FR-002a). A multi-line sample whose text can't be
 * split by its spans (none, a character with no strokes, one over two lines) gives none: it is
 * left out of the training and the held-back set. split 0: never split (a kit line is one line
 * by its making). Returns the items made (at most ITEM_LINES). */
static int build_items(const struct hw_model *m, const char *lang, int at, const char *json, int split, struct item *out)
{
	struct hw_sample s;
	char err[128];
	if (hw_sample_parse(json, &s, err, sizeof err)) return 0;
	int *line_of = calloc(s.nstrokes + 1, sizeof *line_of);
	int nl = line_of && split ? sample_lines(m, lang, at, &s, line_of) : 1;
	int made = 0;
	if (nl <= 1) {
		made = build_one(m, lang, at, s, out);
			goto done;
	}
	if (nl > ITEM_LINES) goto done;
	unsigned cp[HW_MAX_LABELS];
	size_t nc = hw_utf8_decode(s.text, cp, HW_MAX_LABELS);
	if (!nc || nc > HW_MAX_LABELS || s.nspans != nc) goto done;
	int cl[HW_MAX_LABELS];
	for (size_t k = 0; k < nc; k++) {
		cl[k] = -1;
		if (cp[k] == ' ') continue;
		if (!s.spans[k] || s.spans[k][0] < 0 || (size_t)s.spans[k][0] >= s.nstrokes) goto done;
		cl[k] = line_of[s.spans[k][0]];
		for (int *p = s.spans[k]; *p >= 0; p++)
			if ((size_t)*p >= s.nstrokes || line_of[*p] != cl[k]) goto done;
	}
	for (int c = 0; c < nl; c++) {
		/* the characters of line c, and the spaces between two of them */
		char *text = malloc(4 * nc + 1);
		struct hw_ink *ink = malloc((s.nstrokes + 1) * sizeof *ink);
		if (!text || !ink) { free(text); free(ink); goto done; }
		size_t tl = 0, ns = 0;
		long prev = -1;
		for (size_t k = 0; k < nc; k++) {
			if (cp[k] == ' ') continue;
			if (cl[k] != c) { prev = -1; continue; }
			if (prev >= 0 && prev + 1 < (long)k) tl += hw_utf8_encode(' ', text + tl);
			tl += hw_utf8_encode(cp[k], text + tl);
			prev = (long)k;
		}
		text[tl] = 0;
		for (size_t i = 0; i < s.nstrokes; i++) if (line_of[i] == c) ink[ns++] = s.strokes[i];
		if (tl && ns) {
			struct hw_sample sub = s;
			sub.text = text; sub.strokes = ink; sub.nstrokes = ns; sub.spans = NULL; sub.nspans = 0;
			made += build_one(m, lang, at, sub, &out[made]);
		}
		free(text); free(ink);
	}
done:
	free(line_of);
	hw_sample_free(&s);
	return made;
}

int hw_adapt_plan(const char *lang, long *train, long *held, long *fresh)
{
	/* from the index: the texts, without reading any strokes */
	const struct hw_index_entry *ix;
	size_t ne;
	*train = *held = *fresh = 0;
	char base[36];
	if (hw_lang_base(lang, base, sizeof base)) snprintf(base, sizeof base, "%s", lang);   /* no model reads it: its own samples, a run says why not */
	lang = base;
	if (hw_samples_index(&ix, &ne)) { fail(lang, "the samples can't be read: %s", strerror(errno)); return -1; }
	struct hw_entry *es = calloc(ne + 1, sizeof *es);
	char *mine = calloc(ne + 1, 1);
	const char **sl = calloc(ne + 1, sizeof *sl);
	if (!es || !mine || !sl) { free(es); free(mine); free(sl); fail(lang, "out of memory"); return -1; }
	for (size_t i = 0; i < ne; i++) { es[i].meta = ix[i].meta; sl[i] = es[i].meta.lang; }
	mark_mine(lang, sl, ne, mine);
	free(sl);
	struct hw_lang *l = hw_lang_get(lang);
	for (size_t i = 0; i < ne; i++) {
		if (!mine[i] || (l && in_base(&l->model, &es[i]))) continue;
		unsigned cp[HW_MAX_LABELS];
		size_t nc = hw_utf8_decode(ix[i].text, cp, HW_MAX_LABELS);
		int ok = nc && nc <= HW_MAX_LABELS;
		for (size_t k = 0; ok && l && k < nc; k++) ok = hw_class_of(&l->model, cp[k]) != 0;
		if (!ok) continue;
		if (hw_held_back(es[i].meta.id)) (*held)++; else (*train)++;
	}
	struct state st;
	read_state(lang, &st);
	*fresh = fresh_since(es, ne, mine, &st);
	free(es); free(mine);
	return 0;
}

int hw_adapt_run(const struct hw_adapt_opts *o)
{
	if (!hw_learning_on()) {
		if (o->verbose) printf("adapt %s: learning is off\n", o->lang);
		progress(o, "skip\tlearning");
		return 2;
	}
	if (!o->force && (!hw_charging() || (!o->requested && !hw_idle()))) {
		if (o->verbose) printf("adapt %s: waiting (not %s)\n", o->lang, o->requested ? "charging" : "idle and charging");
		progress(o, "skip\tcharging");
		return 2;
	}
	/* the adaptation is the base model's: a language reading with another's base model (a layer)
	 * adapts that one, from the samples of every language reading with it */
	char lang[36];
	if (hw_lang_base(o->lang, lang, sizeof lang)) {
		fail(o->lang, "no base model reads this language");
		progress(o, "error\tno-model");
		return -1;
	}
	struct hw_lang *l = hw_lang_get(lang);
	if (!l) { fail(o->lang, "the base model of %s can't be loaded", lang); progress(o, "error\tno-model"); return -1; }
	const struct hw_model *m = &l->model;
	struct hw_entry *es;
	size_t ne;
	unsigned long gen;
	int at = m->version == HW_GHM_VERSION_REF;
	if (at) {
		/* the person's letters, measured once before the samples are loaded (the reference
		 * a sample is read at, as when it was written) */
		struct hw_units u = { "em", 0, 0 };
		struct hw_size_ref r0;
		double b0;
		hw_size_ref_for(lang, &u, NULL, NAN, &r0);
		hw_size_ref_height(&r0, NULL, 0, &b0);
	}
	if (hw_samples_load(&es, &ne, &gen)) { fail(o->lang, "the samples can't be read: %s", strerror(errno)); progress(o, "error\tsamples"); return -1; }
	struct item *tr = calloc((HW_KIT_CAP + ITEM_LINES) * ne + 2, sizeof *tr), *he = calloc(ITEM_LINES * ne + 1, sizeof *he);
	char *mine = calloc(ne + 1, 1);
	const char **sl = calloc(ne + 1, sizeof *sl);
	size_t ntr = 0, nhe = 0, usable = 0, nk = 0, nkfound = 0, ntot = 0;
	int ret = -1;
	if (!tr || !he || !mine || !sl) { fail(o->lang, "out of memory"); goto out; }
	for (size_t i = 0; i < ne; i++) sl[i] = es[i].meta.lang;
	mark_mine(lang, sl, ne, mine);
	/* the languages looked up may have moved the models cached: the base model again */
	if (!(l = hw_lang_get(lang))) { fail(o->lang, "the base model of %s can't be loaded", lang); goto out; }
	m = &l->model;
	for (size_t i = 0; i < ne; i++) {
		if (!mine[i] || in_base(m, &es[i])) continue;
		struct item xs[ITEM_LINES];
		int nx = build_items(m, lang, at, es[i].json, 1, xs);
		if (nx <= 0) continue;
		usable++;
		/* a sample over several lines: one item per line, all held back or all training */
		for (int j = 0; j < nx; j++) {
			snprintf(xs[j].lang, sizeof xs[j].lang, "%s", es[i].meta.lang);
			if (hw_held_back(es[i].meta.id)) he[nhe++] = xs[j]; else tr[ntr++] = xs[j];
		}
	}
	/* the kit's generated lines (spec 010): they teach, in addition to the real samples, at most
	 * HW_KIT_CAP per real sample, and are never held back or checked on: only into tr, after the
	 * real samples; a line with the text of a held-back sample isn't used */
	if (!o->nokit && ntr) {
		char **kj = NULL;
		size_t nkl = 0;
		if (hw_kit_read(lang, m->hash, HW_KIT_CAP * ntr, &kj, &nkl) == 0) {
			nkfound = nkl;
			for (size_t k = 0; k < nkl; k++) {
				struct item x;
				if (build_items(m, lang, at, kj[k], 0, &x) == 1) {
					int held = 0;
					for (size_t h = 0; h < nhe && !held; h++) held = !strcmp(he[h].text, x.text);
					if (!held && ntr + nk < (HW_KIT_CAP + ITEM_LINES) * ne + 1) { tr[ntr + nk++] = x; continue; }
					free(x.frames); free(x.text);
				}
			}
		}
		for (size_t k = 0; k < nkl; k++) free(kj[k]);
		free(kj);
	}
	ntot = ntr + nk;
	/* nothing new since the last run: don't spend the battery's charge again */
	char cur[4096], prev[4096], rel[160], buf[96];
	hw_store_adaptation_path(cur, sizeof cur, lang, "current");
	hw_store_adaptation_path(prev, sizeof prev, lang, "previous");
	struct state sta;
	read_state(lang, &sta);
	long fresh = fresh_since(es, ne, mine, &sta);
	progress(o, "plan\t%zu\t%zu\t%ld", ntr, nhe, fresh);
	if (nkfound) progress(o, "kit\t%zu\t%zu", nkfound, nk);
	if (!o->force && sta.usable == usable && sta.gen == gen && !fresh && sta.kit == (long)nk) {
		/* a head from before calibration is calibrated on its held-back samples once */
		int fd = nhe >= (size_t)o->min_held ? hw_store_lock() : -1;
		if (fd >= 0) {
			hw_store_adaptation_dir(rel, sizeof rel, lang);
			if (hw_store_generation() == gen && calibrate_current(l, rel, cur, he, nhe) > 0 && o->verbose)
				printf("adapt %s: calibrated the adaptation in use\n", lang);
			hw_store_unlock(fd);
		}
		if (o->verbose) printf("adapt %s: nothing new (%zu samples)\n", lang, usable);
		progress(o, "skip\tnothing-new");
		ret = 2; goto out;
	}
	if ((int)ntr < o->min_train || (int)nhe < o->min_held) {
		if (o->verbose) printf("adapt %s: too few samples (%zu to learn from, %zu held back; need %d and %d)\n",
				       lang, ntr, nhe, o->min_train, o->min_held);
		progress(o, "skip\ttoo-few\t%d\t%d", o->min_train, o->min_held);
		ret = 2; goto out;
	}
	const struct hw_head *inuse = hw_lang_head(l);
	double before = cer(inuse, m, he, nhe);
	struct hw_head cand;
	if (hw_head_init(&cand, &m->base, (uint32_t)o->rank)) { fail(o->lang, "out of memory"); goto out; }
	start_from_use(&cand, l);
	int aborted = 0;
	if (o->measure) {
		/* spec 010 SC-001: the held-back error of a head from the real samples alone and of one
		 * from the real samples and the kit, from the same start; nothing is written */
		struct hw_head real;
		if (hw_head_init(&real, &m->base, (uint32_t)o->rank)) { fail(o->lang, "out of memory"); hw_head_free(&cand); goto out; }
		start_from_use(&real, l);
		train(&real, tr, ntr, o, &aborted);
		if (!aborted) train(&cand, tr, ntot, o, &aborted);
		if (!aborted) {
			double er = cer(&real, m, he, nhe), ek = cer(&cand, m, he, nhe);
			printf("measure\t%.4f\t%.4f\t%.4f\t%s\t%zu\t%zu\t%zu\n", before, er, ek,
			       er > 0 ? (snprintf(buf, sizeof buf, "%.4f", (er - ek) / er), buf) : "-", ntr, nk, nhe);
			fflush(stdout);
		}
		hw_head_free(&real);
		hw_head_free(&cand);
		ret = 2; goto out;
	}
	/* with generated lines, a head from the real samples alone is trained too, from the same start
	 * (spec 010 FR-008): the one with the lines is kept only when it reads the held-back real samples
	 * better than that one; the one kept must also beat the head in use */
	struct hw_head real;
	int have_real = 0;
	if (nk) {
		if (hw_head_init(&real, &m->base, (uint32_t)o->rank)) { fail(o->lang, "out of memory"); hw_head_free(&cand); goto out; }
		have_real = 1;
		start_from_use(&real, l);
		train(&real, tr, ntr, o, &aborted);
		if (!aborted) blend_with_use(&real, l);
	}
	if (!aborted) train(&cand, tr, ntot, o, &aborted);
	if (!aborted) blend_with_use(&cand, l);
	if (aborted) {
		if (o->verbose) printf("adapt %s: stopped (unplugged)\n", lang);
		progress(o, "skip\tunplugged");
		if (have_real) hw_head_free(&real);
		hw_head_free(&cand);
		ret = 2; goto out;
	}
	double after = cer(&cand, m, he, nhe);
	size_t used_kit = nk;
	int fell_back = 0;
	if (have_real) {
		double a2 = cer(&real, m, he, nhe);
		if (hw_adapt_choose(before, a2, after, 1) != HW_ADAPT_KIT) {
			hw_head_free(&cand); cand = real; after = a2; used_kit = 0; fell_back = 1;
		} else hw_head_free(&real);
	}
	struct hw_adapt_info info = { m->hash, (uint32_t)o->rank, (uint32_t)ntr, (uint32_t)nhe, (float)after,
				      (float)before, (int64_t)time(NULL), 0 };
	/* the keep rule (spec 001 FR-009): the new head against the head in use and the best one kept
	 * before it, measured again on the samples held back now */
	struct hw_adapt_parts pc, pu, pb;
	const char *why = "";
	char bestp[4096];
	struct hw_head bh;
	struct hw_adapt_info bi;
	parts_of(&cand, m, he, nhe, &pc);
	parts_of(inuse, m, he, nhe, &pu);
	hw_store_adaptation_path(bestp, sizeof bestp, lang, "best");
	int have_best = !hw_adapt_load(bestp, m, &bh, &bi);
	if (have_best) { parts_of(&bh, m, he, nhe, &pb); hw_head_free(&bh); }
	int keep = hw_adapt_keep(&pc, &pu, have_best ? &pb : NULL, &why);
	/* its calibration, on the same held-back samples it was checked on */
	info.temp = (float)fit_temp(&cand, he, nhe);
	cand.temp = info.temp;
	int fd = hw_store_lock();
	if (fd < 0) { fail(o->lang, "the sample store can't be locked: %s", strerror(errno)); hw_head_free(&cand); goto out; }
	hw_store_adaptation_dir(rel, sizeof rel, lang);
	if (hw_store_generation() != gen) {
		/* erased while this ran: what it learned came from samples that are gone */
		if (o->verbose) printf("adapt %s: samples erased meanwhile, dropped\n", lang);
		progress(o, "skip\terased");
		ret = 0;
	} else if (hw_store_mkdir(rel)) {
		fail(o->lang, "can't make the adaptation directory: %s", strerror(errno));
		ret = -1;
	} else {
		long long newest = -1;
		const char *nid = "-";
		for (size_t i = 0; i < ne; i++)
			if (mine[i]) { if (es[i].meta.time > newest) newest = es[i].meta.time; nid = es[i].meta.id; }
		int n = snprintf(buf, sizeof buf, "%zu %lu %lld %s %zu\n", usable, gen, newest, nid, nk);
		char srel[192];
		snprintf(srel, sizeof srel, "%s/state", rel);
		if (hw_store_replace(srel, buf, (size_t)n)) fail(o->lang, "can't write the run's state: %s", strerror(errno));
		char line[320];
		/* the fields up to `kit K N` are as they always were, and `real-only` is still last when present;
		 * between them the keep rule: what decided, and the held-back text and single-character error of
		 * the head in use and of the new one */
		n = snprintf(line, sizeof line, "%lld %s %zu %zu %.4f %.4f kit %zu %zu gate %s text %.4f %.4f lone %.4f %.4f%s\n",
			     (long long)info.time, keep ? "kept" : "rejected", ntr, nhe, before, after, used_kit, nk,
			     why, rate(pu.terr, pu.tchars), rate(pc.terr, pc.tchars),
			     rate(pu.lerr, pu.lchars), rate(pc.lerr, pc.lchars), fell_back ? " real-only" : "");
		char lrel[192], lp[4096];
		snprintf(lrel, sizeof lrel, "%s/log", rel);
		if (!hw_store_path(lp, sizeof lp, lrel)) {
			FILE *lf = fopen(lp, "ae");
			if (lf) { fputs(line, lf); fclose(lf); chmod(lp, 0600); }
		}
		if (keep) {
			size_t len;
			char *bin = hw_adapt_serialize(&cand, &info, &len);
			char crel[192], prel[192], brel[192];
			snprintf(crel, sizeof crel, "%s/current", rel);
			snprintf(prel, sizeof prel, "%s/previous", rel);
			snprintf(brel, sizeof brel, "%s/best", rel);
			struct stat st;
			if (!stat(cur, &st)) rename(cur, prev);
			ret = bin && !hw_store_replace(crel, bin, len) ? 1 : -1;
			if (ret < 0) fail(o->lang, "can't write the adaptation: %s", bin ? strerror(errno) : "out of memory");
			else {
				/* `best`: the kept head with the lowest text error (not shown; the reference of the
				 * next runs). When the one replaced was the better one and there is none yet, that one. */
				double tc = rate(pc.terr, pc.tchars), tu = rate(pu.terr, pu.tchars), tb = have_best ? rate(pb.terr, pb.tchars) : 2;
				if (tc < (tu < tb ? tu : tb) || (!have_best && l->has_adapted <= 0)) hw_store_replace(brel, bin, len);
				else if (!have_best) {
					size_t pl;
					unsigned char *pbn = read_all(prev, &pl);
					if (pbn) { hw_store_replace(brel, (const char *)pbn, pl); free(pbn); }
				}
			}
			free(bin);
		} else {
			ret = 0;
			calibrate_current(l, rel, cur, he, nhe);
		}
		progress(o, "result\t%s\t%.4f\t%.4f\t%zu\t%zu", ret == 1 ? "kept" : ret == 0 ? "rejected" : "error",
			 before, after, ntr, nhe);
		if (o->verbose)
			printf("adapt %s: %s (held-back error %.1f%% -> %.1f%%, %zu learned from, %zu held back, temperature %.2f)\n",
			       lang, ret == 1 ? "kept" : "not kept", 100 * before, 100 * after, ntr, nhe, info.temp);
	}
	hw_store_unlock(fd);
	hw_head_free(&cand);
out:
	free(mine); free(sl);
	items_free(tr, ntr + nk); items_free(he, nhe);
	hw_entries_free(es, ne);
	return ret;
}
