// SPDX-License-Identifier: GPL-2.0-or-later
// glassine-handwriting generate --stream / --serve: the generator's ink as it is decoded (docs/generator.md, "Streaming").
// One draft, the model's own recipe, no choosing among drafts and nothing done to the shapes afterwards. The model is
// described in Kotani, Tellex and Tompkin, "Generating Handwriting via Decoupled Style Descriptors", ECCV 2020 (own
// implementation).
#include <math.h>
#include <pthread.h>
#include <stdint.h>
#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include "gen.h"
#include "ownink.h"

static double now_s(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return (double)t.tv_sec + (double)t.tv_nsec * 1e-9;
}

struct out {
	const char *id;
	atomic_int *cancel;
	size_t points;
};

static void put_f(const float *v, size_t n)
{
	putchar('[');
	for (size_t i = 0; i < n; i++) printf("%s%.9g", i ? "," : "", v[i]);
	putchar(']');
}

static int emit(void *arg, const struct hw_gen_emit *e)
{
	struct out *o = arg;
	if (e->kind == HW_GEN_EMIT_POINTS) {
		printf("{\"t\":\"pts\",\"id\":\"%s\",\"chunk\":%d,\"x\":", o->id, e->chunk);
		put_f(e->x, e->n);
		printf(",\"y\":");
		put_f(e->y, e->n);
		printf(",\"end\":[");
		for (size_t i = 0; i < e->n; i++) printf("%s%d", i ? "," : "", e->end[i]);
		printf("],\"ch\":[");
		for (size_t i = 0; i < e->n; i++) printf("%s%d", i ? "," : "", e->ch[i]);
		printf("]}\n");
		o->points += e->n;
	} else {
		printf("{\"t\":\"chunk\",\"id\":\"%s\",\"chunk\":%d,\"chunks\":%d,\"ok\":%d,\"xmin\":%.9g,\"xmax\":%.9g", o->id, e->chunk, e->nchunks, e->ok, e->xmin, e->xmax);
		/* architecture 2: the model's own space to the next word of the line */
		if (!isnan(e->gap)) printf(",\"gap\":%.9g", e->gap);
		printf("}\n");
	}
	fflush(stdout);
	return o->cancel && atomic_load(o->cancel);
}

static void put_error(const char *id, const char *why)
{
	printf("{\"t\":\"error\",\"id\":\"%s\",\"why\":\"", id);
	for (const char *p = why; *p; p++) putchar(*p == '"' || *p == '\\' || (unsigned char)*p < 32 ? ' ' : *p);
	printf("\"}\n");
	fflush(stdout);
}

/* one text; 0 done, 1 stopped, -1 failed */
static int write_one(const struct hw_gen *g, const struct hw_gen_style *st, const char *id, const char *text,
		     const struct hw_gen_opts *base, atomic_int *cancel)
{
	struct out out = { id, cancel, 0 };
	struct hw_gen_opts o = *base;
	o.drafts = 1;
	o.stream = emit;
	o.stream_arg = &out;
	struct hw_gen_draft *d = NULL;
	char err[256];
	double t0 = now_s();
	int r = hw_gen_draw(g, st, text, &o, &d, err, sizeof err);
	if (r) {
		if (!strcmp(err, "stopped")) printf("{\"t\":\"stopped\",\"id\":\"%s\"}\n", id);
		else put_error(id, err);
		fflush(stdout);
		return !strcmp(err, "stopped") ? 1 : -1;
	}
	printf("{\"t\":\"done\",\"id\":\"%s\",\"points\":%zu,\"ms\":%.1f}\n", id, out.points, (now_s() - t0) * 1e3);
	fflush(stdout);
	hw_gen_drafts_free(d, 1);
	return 0;
}

static void put_char(uint32_t cp)
{
	if (cp < 0x10000) printf("\\u%04x", (unsigned)cp);
	else printf("\\u%04x\\u%04x", (unsigned)(0xd800 + ((cp - 0x10000) >> 10)), (unsigned)(0xdc00 + ((cp - 0x10000) & 0x3ff)));
}

/* the characters are the model's and, with the person's own ink, those they have written */
static void header(const struct hw_gen *g, const struct hw_ownink *own, double xh, double gap)
{
	printf("{\"t\":\"ready\",\"model\":\"%016llx\",\"xh\":%.9g,\"gap\":%.9g,\"step_ms\":5,\"chars\":\"",
	       (unsigned long long)hw_gen_hash(g), xh, gap);
	for (size_t i = 0; i < hw_gen_nchars(g); i++) put_char(hw_gen_char(g, i));
	for (size_t i = 0; own && i < hw_ownink_nchars(own); i++)
		if (!hw_gen_class(g, hw_ownink_char(own, i))) put_char(hw_ownink_char(own, i));
	printf("\"}\n");
	fflush(stdout);
}

static void model_header(const struct hw_gen *g, const struct hw_gen_style *st, double xh)
{
	header(g, NULL, xh > 0 ? xh : st->xh, st->gap > 0 ? st->gap : hw_gen_recipe(g)->gap);
}

int hw_gen_stream_once(const struct hw_gen *g, const struct hw_gen_style *st, const char *text, const struct hw_gen_opts *o,
		       double xh)
{
	model_header(g, st, xh);
	return write_one(g, st, "0", text, o, NULL) == 0 ? 0 : 1;
}

/* ---- the person's own ink (ownink.h): each word from runs of their writing where that covers it, else from the
 * model in their style, which is worked out meanwhile on a thread of its own */

struct mail {
	pthread_mutex_t mu;
	pthread_cond_t cv;      /* a request, the end of the input, or the style worked out */
	char id[40];
	char *text;
	int eof;
	atomic_int cancel;
};

static struct mail mail = { PTHREAD_MUTEX_INITIALIZER, PTHREAD_COND_INITIALIZER, "", NULL, 0, 0 };

struct own {
	const struct hw_gen *g;
	struct hw_ownink *ink;
	const struct hw_gen_opts *o;
	/* the model's style: worked out by its thread; done and ok under mail.mu, st read once done */
	const struct hw_sample *ss;
	size_t ns;
	struct hw_gen_style st;
	int done, ok;
};

static void *style_thread(void *a)
{
	struct own *w = a;
	char err[256];
	int ok = w->ns && !hw_gen_style(w->g, w->ss, w->ns, &w->st, err, sizeof err);
	if (!ok) fprintf(stderr, "glassine-handwriting: style: %s\n", w->ns ? err : "no samples for it");
	pthread_mutex_lock(&mail.mu);
	w->done = 1;
	w->ok = ok;
	pthread_cond_broadcast(&mail.cv);
	pthread_mutex_unlock(&mail.mu);
	return NULL;
}

/* 1 the style is there, 0 there is none, -1 cancelled while waiting */
static int style_wait(struct own *w, atomic_int *cancel)
{
	pthread_mutex_lock(&mail.mu);
	while (!w->done && !(cancel && atomic_load(cancel))) pthread_cond_wait(&mail.cv, &mail.mu);
	int r = !w->done ? -1 : w->ok;
	pthread_mutex_unlock(&mail.mu);
	return r;
}

enum { BY_OWN, BY_MODEL, BY_NONE };

struct word {
	const uint32_t *cp;
	size_t len, off;                /* off: its first code point's index in the text */
	int by;
	int also_own;                   /* BY_MODEL: put together too, for when there is no style */
	float gap;                      /* the space to leave before its first letter */
	struct hw_ownink_word ink;
};

static int model_can(const struct own *w, const struct word *d)
{
	for (size_t i = 0; i < d->len; i++)
		if (!hw_gen_class(w->g, d->cp[i])) return 0;
	return 1;
}

static void compose(struct own *w, struct word *d)
{
	int r = hw_ownink_word(w->ink, d->cp, d->len, &d->ink);
	d->gap = hw_ownink_gap(w->ink);
	d->also_own = 0;
	if (r == HW_OWNINK_OK) d->by = BY_OWN;
	else if (model_can(w, d)) { d->by = BY_MODEL; d->also_own = r == HW_OWNINK_LONE; }
	else d->by = r == HW_OWNINK_LONE ? BY_OWN : BY_NONE;
	if (d->by == BY_OWN) hw_ownink_use(w->ink, &d->ink);
}

/* the space to print for the word before `next`: a consumer places a word by its first point, which need not be where
 * its first letter begins; NAN when that isn't known yet */
static float gap_to(const struct word *next)
{
	if (!next || next->by != BY_OWN || !next->ink.n) return NAN;
	return next->gap + next->ink.x[0] - next->ink.left;
}

static void chunk_line(const char *id, size_t chunk, size_t n, int ok, float xmin, float xmax, float gap)
{
	printf("{\"t\":\"chunk\",\"id\":\"%s\",\"chunk\":%zu,\"chunks\":%zu,\"ok\":%d,\"xmin\":%.9g,\"xmax\":%.9g", id, chunk, n, ok, xmin, xmax);
	if (!isnan(gap)) printf(",\"gap\":%.9g", gap);
	printf("}\n");
	fflush(stdout);
}

static void own_word(struct out *out, const struct word *d, size_t chunk, size_t n, float gap)
{
	const struct hw_ownink_word *w = &d->ink;
	int ch[8];
	for (size_t i = 0; i < w->n; i += 8) {
		size_t m = w->n - i < 8 ? w->n - i : 8;
		for (size_t k = 0; k < m; k++) ch[k] = (int)d->off + w->ch[i + k];
		struct hw_gen_emit e = { .kind = HW_GEN_EMIT_POINTS, .chunk = (int)chunk, .n = m, .x = w->x + i, .y = w->y + i,
					 .end = w->end + i, .ch = ch };
		emit(out, &e);
	}
	chunk_line(out->id, chunk, n, 1, 0, w->xmax, gap);
}

/* the model's word, handed out as the chunk it is in the text */
struct remap {
	struct out *out;
	size_t chunk, n, off;
	float gap;
	int told;                       /* its chunk line went out */
};

static int remap_emit(void *arg, const struct hw_gen_emit *e)
{
	struct remap *r = arg;
	if (e->kind == HW_GEN_EMIT_CHUNK) {
		chunk_line(r->out->id, r->chunk, r->n, e->ok, e->xmin, e->xmax, r->gap);
		r->told = 1;
		return r->out->cancel && atomic_load(r->out->cancel);
	}
	int *ch = malloc((e->n + 1) * sizeof *ch);
	if (!ch) return 1;
	for (size_t i = 0; i < e->n; i++) ch[i] = e->ch[i] + (int)r->off;
	struct hw_gen_emit c = *e;
	c.chunk = (int)r->chunk;
	c.ch = ch;
	int stop = emit(r->out, &c);
	free(ch);
	return stop;
}

/* 0 written (or left out), 1 stopped */
static int model_word(struct own *w, struct out *out, const struct word *d, size_t chunk, size_t n, float gap)
{
	int have = style_wait(w, out->cancel);
	if (have < 0) return 1;
	if (!have) {
		if (d->also_own) { hw_ownink_use(w->ink, &d->ink); own_word(out, d, chunk, n, gap); }
		else chunk_line(out->id, chunk, n, 0, 0, 0, NAN);
		return 0;
	}
	char *text = malloc(d->len * 4 + 1), *p = text;
	if (!text) { chunk_line(out->id, chunk, n, 0, 0, 0, NAN); return 0; }
	for (size_t i = 0; i < d->len; i++) p += hw_utf8_encode(d->cp[i], p);
	*p = 0;
	struct remap r = { out, chunk, n, d->off, gap, 0 };
	struct hw_gen_opts o = *w->o;
	o.drafts = 1;
	o.group = 1;
	o.seed += chunk;                /* a word that comes twice is two drawings */
	o.stream = remap_emit;
	o.stream_arg = &r;
	struct hw_gen_draft *dr = NULL;
	char err[256];
	int stopped = 0;
	if (hw_gen_draw(w->g, &w->st, text, &o, &dr, err, sizeof err)) stopped = !strcmp(err, "stopped");
	else hw_gen_drafts_free(dr, 1);
	if (!stopped && !r.told) chunk_line(out->id, chunk, n, 0, 0, 0, NAN);
	free(text);
	return stopped;
}

/* one text, one chunk per word in text order; 0 done, 1 stopped, -1 failed */
static int write_own(struct own *w, const char *id, const char *text, atomic_int *cancel)
{
	struct out out = { id, cancel, 0 };
	double t0 = now_s();
	size_t len = strlen(text), nc, n = 0;
	uint32_t *cp = malloc((len + 1) * sizeof *cp);
	struct word *d = NULL;
	int ret = -1;
	if (!cp) { put_error(id, "out of memory"); return -1; }
	nc = hw_utf8_decode(text, cp, len + 1);
	d = calloc(nc / 2 + 1, sizeof *d);
	if (!d) { put_error(id, "out of memory"); goto out; }
	for (size_t i = 0; i < nc; i++) {
		if (cp[i] == ' ' || cp[i] == '\t' || cp[i] == '\n' || cp[i] == '\r') continue;
		if (!hw_gen_class(w->g, cp[i]) && !hw_ownink_has(w->ink, cp[i])) {
			char why[64];
			snprintf(why, sizeof why, "the generator can't write U+%04X", (unsigned)cp[i]);
			put_error(id, why);
			goto out;
		}
		int starts = !i || cp[i - 1] == ' ' || cp[i - 1] == '\t' || cp[i - 1] == '\n' || cp[i - 1] == '\r';
		if (starts) { d[n].cp = cp + i; d[n].off = i; n++; }
		d[n - 1].len++;
	}
	hw_ownink_start(w->ink, w->o->seed);
	/* the next word is put together before this one's chunk line: its first point decides the space */
	if (n) compose(w, &d[0]);
	for (size_t i = 0; i < n; i++) {
		if (cancel && atomic_load(cancel)) goto stopped;
		if (i + 1 < n) compose(w, &d[i + 1]);
		float gap = gap_to(i + 1 < n ? &d[i + 1] : NULL);
		if (d[i].by == BY_OWN) own_word(&out, &d[i], i, n, gap);
		else if (d[i].by == BY_MODEL) { if (model_word(w, &out, &d[i], i, n, gap)) goto stopped; }
		else chunk_line(id, i, n, 0, 0, 0, NAN);
		hw_ownink_word_free(&d[i].ink);
	}
	if (cancel && atomic_load(cancel)) goto stopped;
	printf("{\"t\":\"done\",\"id\":\"%s\",\"points\":%zu,\"ms\":%.1f}\n", id, out.points, (now_s() - t0) * 1e3);
	ret = 0;
	goto out;
stopped:
	printf("{\"t\":\"stopped\",\"id\":\"%s\"}\n", id);
	ret = 1;
out:
	fflush(stdout);
	for (size_t i = 0; d && i < n; i++) hw_ownink_word_free(&d[i].ink);
	free(d);
	free(cp);
	return ret;
}

/* ---- serve: requests on standard input, one per line: `write ID TEXT` (tab separated, TEXT with \\ \t \n escaped)
 * and `cancel`; a new request stops the one running. */

static char *unesc(const char *s)
{
	char *o = malloc(strlen(s) + 1), *q = o;
	if (!o) return NULL;
	for (; *s; s++) {
		if (*s == '\\' && s[1]) {
			s++;
			*q++ = *s == 't' ? '\t' : *s == 'n' ? '\n' : *s == 'r' ? '\r' : *s;
		} else *q++ = *s;
	}
	*q = 0;
	return o;
}

static void *reader(void *a)
{
	struct mail *m = a;
	char *line = NULL;
	size_t cap = 0;
	ssize_t n;
	while ((n = getline(&line, &cap, stdin)) > 0) {
		if (line[n - 1] == '\n') line[n - 1] = 0;
		pthread_mutex_lock(&m->mu);
		if (!strncmp(line, "write\t", 6)) {
			char *tab = strchr(line + 6, '\t');
			if (tab) {
				*tab = 0;
				free(m->text);
				m->text = unesc(tab + 1);
				size_t j = 0;
				for (const char *p = line + 6; *p && j < sizeof m->id - 1; p++)
					if ((*p >= '0' && *p <= '9') || (*p >= 'a' && *p <= 'z') || (*p >= 'A' && *p <= 'Z') || *p == '-' || *p == '_') m->id[j++] = *p;
				m->id[j] = 0;
				atomic_store(&m->cancel, 1);
			}
		} else if (!strcmp(line, "cancel")) {
			free(m->text);
			m->text = NULL;
			atomic_store(&m->cancel, 1);
		}
		pthread_cond_broadcast(&m->cv);
		pthread_mutex_unlock(&m->mu);
	}
	free(line);
	pthread_mutex_lock(&m->mu);
	m->eof = 1;
	atomic_store(&m->cancel, 1);
	pthread_cond_broadcast(&m->cv);
	pthread_mutex_unlock(&m->mu);
	return NULL;
}

/* requests until the input ends; each written by the model (st) or from the person's own ink (own) */
static int serve(const struct hw_gen *g, const struct hw_gen_style *st, struct own *own, const struct hw_gen_opts *o)
{
	pthread_t th;
	if (pthread_create(&th, NULL, reader, &mail)) return 1;
	for (;;) {
		char id[40];
		char *text;
		pthread_mutex_lock(&mail.mu);
		while (!mail.text && !mail.eof) pthread_cond_wait(&mail.cv, &mail.mu);
		if (mail.eof) { pthread_mutex_unlock(&mail.mu); break; }
		text = mail.text;
		mail.text = NULL;
		memcpy(id, mail.id, sizeof id);
		atomic_store(&mail.cancel, 0);
		pthread_mutex_unlock(&mail.mu);
		if (!text) continue;
		if (own) write_own(own, id, text, &mail.cancel);
		else write_one(g, st, id, text, o, &mail.cancel);
		free(text);
	}
	pthread_join(th, NULL);
	return 0;
}

int hw_gen_stream_serve(const struct hw_gen *g, const struct hw_gen_style *st, const struct hw_gen_opts *o, double xh)
{
	model_header(g, st, xh);
	return serve(g, st, NULL, o);
}

int hw_gen_stream_own(const struct hw_gen *g, struct hw_ownink *ink, const struct hw_sample *ss, size_t ns, const char *text,
		      const struct hw_gen_opts *o, double xh)
{
	struct own w = { .g = g, .ink = ink, .o = o, .ss = ss, .ns = ns };
	header(g, ink, xh > 0 ? xh : hw_ownink_xh(ink), hw_ownink_space(ink));
	pthread_t th;
	int threaded = !pthread_create(&th, NULL, style_thread, &w), rc;
	if (!threaded) style_thread(&w);
	if (text) rc = write_own(&w, "0", text, NULL) ? 1 : 0;
	else rc = serve(g, NULL, &w, o);
	if (threaded) pthread_join(th, NULL);
	hw_gen_style_free(&w.st);
	return rc;
}
