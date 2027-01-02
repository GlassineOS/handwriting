// SPDX-License-Identifier: GPL-2.0-or-later
// The letters of samples stored without them (match.h).
#include <fcntl.h>
#include <math.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <unistd.h>
#include "letters.h"
#include "lines.h"
#include "match.h"
#include "size.h"
#include "store.h"

#define HEAD "glassine-handwriting-matched 1"
#define FILE_REL "letters/matched"

int hw_match_wanted(const struct hw_sample *s)
{
	for (size_t k = 0; k < s->nspans; k++) if (s->spans[k] && s->spans[k][0] >= 0) return 0;
	return s->nspans > 0;
}

static int has_class(const struct hw_model *m, unsigned c)
{
	for (uint32_t i = 0; i + 1 < m->cfg.nclass; i++) if (m->charset[i] == c) return 1;
	return 0;
}

/* the character the ink is matched as: itself, else one the model has that is drawn much the same */
static unsigned seen_as(const struct hw_model *m, unsigned c)
{
	static const unsigned as[][2] = {
		{ 0x201c, '"' }, { 0x201d, '"' }, { 0x201e, '"' }, { 0xab, '"' }, { 0xbb, '"' }, { 0x2018, '\'' }, { 0x2019, '\'' },
		{ 0x201a, ',' }, { 0x2013, '-' }, { 0x2014, '-' }, { 0xe4, 'a' }, { 0xf6, 'o' }, { 0xfc, 'u' }, { 0xc4, 'A' },
		{ 0xd6, 'O' }, { 0xdc, 'U' }, { 0xdf, 'B' },
	};
	if (c == ' ' || has_class(m, c)) return c;
	for (size_t i = 0; i < sizeof as / sizeof *as; i++) if (as[i][0] == c && has_class(m, as[i][1])) return as[i][1];
	return 0;
}

static void drop(int **sp, size_t n)
{
	for (size_t k = 0; sp && k < n; k++) free(sp[k]);
	free(sp);
}

int hw_match_spans(struct hw_lang *l, struct hw_sample *s, double *fit)
{
	unsigned cp[HW_MAX_LABELS], as[HW_MAX_LABELS];
	size_t n = hw_utf8_decode(s->text, cp, HW_MAX_LABELS);
	*fit = 0;
	if (!n || n > HW_MAX_LABELS || n != s->nspans || !s->nstrokes) return 1;
	if (n == 1 && cp[0] == ' ') return 1;
	for (size_t k = 0; k < n && n > 1; k++) if (!(as[k] = seen_as(&l->model, cp[k]))) return 1;
	int **sp = calloc(n, sizeof *sp), ret = -1;
	struct hw_stroke *st = calloc(s->nstrokes, sizeof *st);
	size_t *np = calloc(s->nstrokes, sizeof *np);
	struct hw_charspan *cs = NULL;
	struct hw_run r;
	int ran = 0;
	if (!sp || !st || !np) goto out;
	if (n == 1) {
		/* all of it is the one character, whether the model knows it or not */
		if (!(sp[0] = malloc((s->nstrokes + 1) * sizeof **sp))) goto out;
		for (size_t q = 0; q < s->nstrokes; q++) sp[0][q] = (int)q;
		sp[0][s->nstrokes] = -1;
		*fit = 1;
	} else {
		for (size_t q = 0; q < s->nstrokes; q++) {
			st[q] = (struct hw_stroke){ s->strokes[q].n, s->strokes[q].x, s->strokes[q].y, s->strokes[q].t };
			np[q] = s->strokes[q].n;
		}
		struct hw_size_ref ref;
		hw_size_ref_prior(l->lang, &s->units, &s->area, NAN, 0, &ref);
		ret = 1;
		if (hw_run_lines(l, st, s->nstrokes, &ref, &r)) goto out;
		ran = 1;
		if (r.rows <= 0) goto out;
		r.npoints = np;
		if (hw_align(l, &r, as, n, &cs) != (long)n) goto out;
		double sum = 0;
		int m = 0, whole = 1;
		for (size_t k = 0; k < n; k++) if (cs[k].fit >= 0 && cp[k] != ' ') { sum += cs[k].fit; m++; }
		ret = -1;
		for (size_t k = 0; k < n; k++) {
			sp[k] = cp[k] == ' ' ? calloc(1, sizeof **sp) : hw_span_strokes(&r, cs, n, k);
			if (!sp[k]) goto out;
			if (cp[k] == ' ') sp[k][0] = -1;
			else whole &= sp[k][0] >= 0;
		}
		*fit = m ? sum / m : 0;
		/* as a sample is stored: late dots and bars to the letter they lie on */
		if (whole) hw_letters_place(s->strokes, s->nstrokes, s->area.set ? s->area.line : 0, cp, n, sp);
	}
	drop(s->spans, s->nspans);
	s->spans = sp;
	sp = NULL;
	ret = 0;
out:
	if (ran) hw_run_free(&r);
	drop(sp, n);
	free(st); free(np); free(cs);
	return ret;
}

/* ---------------------------------------------------------------- the store's file: ID FIT SPANS, a character's
 * strokes with commas, characters with ';' ("-" as SPANS: not to be matched) */

struct rec { char id[17]; double fit; char *sp; };
struct hw_match_file { struct rec *r; size_t n, cap; };

static int cmp_rec(const void *a, const void *b) { return strcmp(((const struct rec *)a)->id, ((const struct rec *)b)->id); }

static void head_of(const struct hw_lang *l, char *out, size_t n)
{
	snprintf(out, n, "%s %016llx\n", HEAD, (unsigned long long)l->model.hash);
}

static int rec_add(struct hw_match_file *f, const char *id, double fit, char *sp)
{
	if (!sp) return -1;
	if (f->n == f->cap) {
		size_t c = f->cap ? f->cap * 2 : 256;
		struct rec *t = realloc(f->r, c * sizeof *t);
		if (!t) { free(sp); return -1; }
		f->r = t; f->cap = c;
	}
	struct rec *r = &f->r[f->n++];
	snprintf(r->id, sizeof r->id, "%s", id);
	r->fit = fit; r->sp = sp;
	return 0;
}

void hw_match_free(struct hw_match_file *f)
{
	if (!f) return;
	for (size_t i = 0; i < f->n; i++) free(f->r[i].sp);
	free(f->r);
	free(f);
}

struct hw_match_file *hw_match_load(const struct hw_lang *l)
{
	struct hw_match_file *f = calloc(1, sizeof *f);
	char p[4096], head[96], *line = NULL;
	size_t cap = 0;
	ssize_t k;
	if (!f || hw_store_path(p, sizeof p, FILE_REL)) return f;
	FILE *in = fopen(p, "re");
	if (!in) return f;
	head_of(l, head, sizeof head);
	if (getline(&line, &cap, in) > 0 && !strcmp(line, head))
		while ((k = getline(&line, &cap, in)) > 0) {
			if (line[k - 1] != '\n') break;
			line[--k] = 0;
			char id[17], *sp = strrchr(line, ' ');
			double fit;
			if (k < 20 || line[16] != ' ' || !sp || sp <= line + 16 || sscanf(line + 17, "%lf", &fit) != 1) continue;
			memcpy(id, line, 16); id[16] = 0;
			if (rec_add(f, id, fit, strdup(sp + 1))) break;
		}
	free(line);
	fclose(in);
	if (f->n) qsort(f->r, f->n, sizeof *f->r, cmp_rec);
	return f;
}

static const struct rec *rec_of(const struct hw_match_file *f, const char *id)
{
	struct rec k;
	if (!f || !f->n) return NULL;
	snprintf(k.id, sizeof k.id, "%s", id);
	return bsearch(&k, f->r, f->n, sizeof *f->r, cmp_rec);
}

int hw_match_get(const struct hw_match_file *f, const char *id, struct hw_sample *s)
{
	const struct rec *r = rec_of(f, id);
	if (!r) return -1;
	if (!(r->fit >= HW_MATCH_FIT) || r->sp[0] == '-') return 0;
	int **sp = calloc(s->nspans + 1, sizeof *sp);
	if (!sp) return 0;
	const char *p = r->sp;
	for (size_t k = 0; k < s->nspans; k++) {
		size_t m = 0;
		if (!(sp[k] = malloc((s->nstrokes + 1) * sizeof **sp))) goto bad;
		while (*p && *p != ';') {
			char *e;
			long q = strtol(p, &e, 10);
			if (e == p || q < 0 || (size_t)q >= s->nstrokes || m == s->nstrokes) goto bad;
			sp[k][m++] = (int)q;
			p = *e == ',' ? e + 1 : e;
		}
		sp[k][m] = -1;
		if (*p == ';') p++;
		else if (k + 1 < s->nspans) goto bad;
	}
	if (*p) goto bad;
	drop(s->spans, s->nspans);
	s->spans = sp;
	return 1;
bad:
	drop(sp, s->nspans);
	return 0;
}

static char *spans_text(const struct hw_sample *s)
{
	size_t n = 2;
	for (size_t k = 0; k < s->nspans; k++) { n++; for (const int *q = s->spans[k]; q && *q >= 0; q++) n += 12; }
	char *o = malloc(n), *p = o;
	if (!o) return NULL;
	*p = 0;
	for (size_t k = 0; k < s->nspans; k++) {
		if (k) *p++ = ';';
		for (const int *q = s->spans[k]; q && *q >= 0; q++) p += sprintf(p, "%s%d", q == s->spans[k] ? "" : ",", *q);
		*p = 0;
	}
	return o;
}

struct job {
	struct hw_lang *l;
	char (*ids)[17];
	size_t n, next;
	const int *stop;
	struct hw_match_file *out;
	pthread_mutex_t mu;             /* next, out, and the store's reads */
	int bad;
};

static void *work(void *a)
{
	struct job *j = a;
	for (;;) {
		struct hw_sample s;
		char e[128], *js = NULL;
		int err = 0;
		pthread_mutex_lock(&j->mu);
		if (j->next >= j->n || j->bad || (j->stop && __atomic_load_n(j->stop, __ATOMIC_RELAXED))) { pthread_mutex_unlock(&j->mu); return NULL; }
		const char *id = j->ids[j->next++];
		js = hw_samples_line(id, NULL, &err);
		pthread_mutex_unlock(&j->mu);
		if (!js) continue;
		int ok = !hw_sample_parse(js, &s, e, sizeof e), r = 1;
		free(js);
		if (!ok) continue;
		double fit = 0;
		if (hw_match_wanted(&s)) r = hw_match_spans(j->l, &s, &fit);
		char *t = r < 0 ? NULL : r ? strdup("-") : spans_text(&s);
		hw_sample_free(&s);
		pthread_mutex_lock(&j->mu);
		if (rec_add(j->out, id, r ? 0 : fit, t)) j->bad = 1;
		pthread_mutex_unlock(&j->mu);
	}
}

/* in place of the file, unless another process works on the store right now (then the next run does it again) */
static void save(const struct hw_lang *l, struct hw_match_file *f)
{
	char p[4096], head[96], *b = NULL;
	size_t len = 0;
	if (hw_store_path(p, sizeof p, "lock")) return;
	int fd = open(p, O_RDWR | O_CLOEXEC);
	if (fd < 0) return;
	FILE *o = flock(fd, LOCK_EX | LOCK_NB) ? NULL : open_memstream(&b, &len);
	if (o) {
		head_of(l, head, sizeof head);
		fputs(head, o);
		for (size_t i = 0; i < f->n; i++) fprintf(o, "%s %.3f %s\n", f->r[i].id, f->r[i].fit, f->r[i].sp);
		if (!fclose(o) && !hw_store_mkdir("letters")) hw_store_replace(FILE_REL, b, len);
	}
	free(b);
	close(fd);
}

long hw_match_update(struct hw_lang *l, char (*ids)[17], size_t n, int threads, const int *stop)
{
	struct hw_match_file *old = hw_match_load(l), *now = calloc(1, sizeof *now);
	struct job j = { .l = l, .ids = malloc((n + 1) * sizeof *ids), .stop = stop, .out = now, .mu = PTHREAD_MUTEX_INITIALIZER };
	long did = -1;
	if (!old || !now || !j.ids) goto out;
	for (size_t i = 0; i < n; i++) {
		const struct rec *r = rec_of(old, ids[i]);
		if (!r) memcpy(j.ids[j.n++], ids[i], 17);
		else if (rec_add(now, r->id, r->fit, strdup(r->sp))) goto out;
	}
	size_t kept = now->n;
	pthread_t th[16];
	int nt = 0;
	if (threads > 16) threads = 16;
	if (j.n) hw_size_hold(l->lang);
	for (; nt < threads - 1 && (size_t)nt + 1 < j.n; nt++) if (pthread_create(&th[nt], NULL, work, &j)) break;
	work(&j);
	for (int i = 0; i < nt; i++) pthread_join(th[i], NULL);
	hw_size_hold(NULL);
	if (j.bad) goto out;
	did = (long)(now->n - kept);
	if (now->n) qsort(now->r, now->n, sizeof *now->r, cmp_rec);
	if (did || kept != old->n) save(l, now);
out:
	free(j.ids);
	hw_match_free(old);
	hw_match_free(now);
	return did;
}
