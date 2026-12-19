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
		else {
			printf("{\"t\":\"error\",\"id\":\"%s\",\"why\":\"", id);
			for (const char *p = err; *p; p++) putchar(*p == '"' || *p == '\\' || (unsigned char)*p < 32 ? ' ' : *p);
			printf("\"}\n");
		}
		fflush(stdout);
		return !strcmp(err, "stopped") ? 1 : -1;
	}
	printf("{\"t\":\"done\",\"id\":\"%s\",\"points\":%zu,\"ms\":%.1f}\n", id, out.points, (now_s() - t0) * 1e3);
	fflush(stdout);
	hw_gen_drafts_free(d, 1);
	return 0;
}

static void header(const struct hw_gen *g, const struct hw_gen_style *st, double xh)
{
	printf("{\"t\":\"ready\",\"model\":\"%016llx\",\"xh\":%.9g,\"gap\":%.9g,\"step_ms\":5,\"chars\":\"",
	       (unsigned long long)hw_gen_hash(g), xh > 0 ? xh : st->xh, st->gap > 0 ? st->gap : hw_gen_recipe(g)->gap);
	for (size_t i = 0; i < hw_gen_nchars(g); i++) {
		uint32_t cp = hw_gen_char(g, i);
		if (cp < 0x10000) printf("\\u%04x", (unsigned)cp);
		else printf("\\u%04x\\u%04x", (unsigned)(0xd800 + ((cp - 0x10000) >> 10)), (unsigned)(0xdc00 + ((cp - 0x10000) & 0x3ff)));
	}
	printf("\"}\n");
	fflush(stdout);
}

int hw_gen_stream_once(const struct hw_gen *g, const struct hw_gen_style *st, const char *text, const struct hw_gen_opts *o,
		       double xh)
{
	header(g, st, xh);
	return write_one(g, st, "0", text, o, NULL) == 0 ? 0 : 1;
}

/* ---- serve: requests on standard input, one per line: `write ID TEXT` (tab separated, TEXT with \\ \t \n escaped)
 * and `cancel`; a new request stops the one running. */

struct mail {
	pthread_mutex_t mu;
	pthread_cond_t cv;
	char id[40];
	char *text;
	int eof;
	atomic_int cancel;
};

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

int hw_gen_stream_serve(const struct hw_gen *g, const struct hw_gen_style *st, const struct hw_gen_opts *o, double xh)
{
	static struct mail m = { PTHREAD_MUTEX_INITIALIZER, PTHREAD_COND_INITIALIZER, "", NULL, 0, 0 };
	pthread_t th;
	header(g, st, xh);
	if (pthread_create(&th, NULL, reader, &m)) return 1;
	for (;;) {
		char id[40];
		char *text;
		pthread_mutex_lock(&m.mu);
		while (!m.text && !m.eof) pthread_cond_wait(&m.cv, &m.mu);
		if (m.eof) { pthread_mutex_unlock(&m.mu); break; }
		text = m.text;
		m.text = NULL;
		memcpy(id, m.id, sizeof id);
		atomic_store(&m.cancel, 0);
		pthread_mutex_unlock(&m.mu);
		if (text) { write_one(g, st, id, text, o, &m.cancel); free(text); }
	}
	pthread_join(th, NULL);
	return 0;
}
