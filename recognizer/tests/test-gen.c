// SPDX-License-Identifier: GPL-2.0-or-later
// The generator's engine against the recorded torch reference (data/generator-tiny.json), the
// file format, and the engine's own invariants: a draft depends on its number and seed only,
// not on the batch or the threads it ran in.
//   tests/test-gen MODEL.ghg REFS.jsonl data/generator-tiny.json   (make check builds the first two)
#include <json-c/json.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "../src/hw/gen.h"

static int fails;
#define CHECK(c, ...) do { if (!(c)) { fails++; fprintf(stderr, "FAIL %s:%d: ", __FILE__, __LINE__); \
	fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } } while (0)

static json_object *at(json_object *o, const char *k)
{
	json_object *v;
	if (!json_object_object_get_ex(o, k, &v)) { fprintf(stderr, "no %s in the fixture\n", k); exit(2); }
	return v;
}

static float *floats(json_object *a, size_t *n)
{
	/* a nested array of numbers, flattened */
	size_t cap = 1024, m = 0;
	float *v = malloc(cap * sizeof *v);
	json_object *stack[4];
	size_t idx[4];
	int d = 0;
	stack[0] = a; idx[0] = 0;
	while (d >= 0) {
		if (idx[d] >= json_object_array_length(stack[d])) { d--; continue; }
		json_object *e = json_object_array_get_idx(stack[d], idx[d]++);
		if (json_object_is_type(e, json_type_array)) { stack[++d] = e; idx[d] = 0; continue; }
		if (m == cap) v = realloc(v, (cap *= 2) * sizeof *v);
		v[m++] = (float)json_object_get_double(e);
	}
	if (n) *n = m;
	return v;
}

static int *ints(json_object *a, size_t *n)
{
	size_t m;
	float *f = floats(a, &m);
	int *v = malloc((m + 1) * sizeof *v);
	for (size_t i = 0; i < m; i++) v[i] = (int)f[i];
	free(f);
	if (n) *n = m;
	return v;
}

static double maxdiff(const float *a, const float *b, size_t n)
{
	double m = 0;
	for (size_t i = 0; i < n; i++) m = fmax(m, fabs((double)a[i] - b[i]));
	return m;
}

static void write_file(const char *path, const unsigned char *p, size_t n)
{
	FILE *f = fopen(path, "wb");
	if (!f || fwrite(p, 1, n, f) != n) { perror(path); exit(2); }
	fclose(f);
}

static unsigned char *read_file(const char *path, size_t *n)
{
	FILE *f = fopen(path, "rb");
	if (!f) { perror(path); exit(2); }
	fseek(f, 0, SEEK_END);
	*n = (size_t)ftell(f);
	rewind(f);
	unsigned char *p = malloc(*n);
	if (fread(p, 1, *n, f) != *n) exit(2);
	fclose(f);
	return p;
}

static void test_refusals(const char *model)
{
	size_t n;
	unsigned char *b = read_file(model, &n);
	char path[256], err[160];
	snprintf(path, sizeof path, "/tmp/test-gen-%d.ghg", (int)getpid());
	struct { const char *what, *want; size_t off; unsigned char val; int cut; } bad[] = {
		{ "magic", "not a generator", 0, 'X', 0 },
		{ "version", "version 2", 4, 2, 0 },
		{ "architecture", "architecture 2", 12, 2, 0 },
		{ "kind", "kind 1", 60 - 4 + 0, 0, 0 },     /* patched below */
		{ "short", "size doesn't match", 0, 0, 40 },
		{ "layers", "bad header", 56, 3, 0 },
	};
	for (size_t i = 0; i < sizeof bad / sizeof *bad; i++) {
		unsigned char *c = malloc(n);
		memcpy(c, b, n);
		size_t len = n;
		if (!strcmp(bad[i].what, "kind")) c[4 + 4 * 13] = 1;   /* word 14 */
		else if (bad[i].cut) len = n - (size_t)bad[i].cut;
		else if (!strcmp(bad[i].what, "layers")) c[4 + 4 * 12] = 3;   /* word 13 */
		else c[bad[i].off] = bad[i].val;
		write_file(path, c, len);
		struct hw_gen *g = NULL;
		int r = hw_gen_load(&g, path, err, sizeof err);
		CHECK(r != 0 && !g && strstr(err, bad[i].want), "%s: loaded or said '%s'", bad[i].what, err);
		free(c);
	}
	/* a weight that isn't finite */
	{
		unsigned char *c = malloc(n);
		memcpy(c, b, n);
		memset(c + n - 4, 0xff, 4);
		write_file(path, c, n);
		struct hw_gen *g = NULL;
		int r = hw_gen_load(&g, path, err, sizeof err);
		CHECK(r != 0 && strstr(err, "not finite"), "nan: '%s'", err);
		free(c);
	}
	/* a character twice in the charset */
	{
		unsigned char *c = malloc(n);
		memcpy(c, b, n);
		c[64 + 1] = c[64];
		write_file(path, c, n);
		struct hw_gen *g = NULL;
		int r = hw_gen_load(&g, path, err, sizeof err);
		CHECK(r != 0 && strstr(err, "twice"), "twice: '%s'", err);
		free(c);
	}
	unlink(path);
	free(b);
	struct hw_gen *g = NULL;
	CHECK(hw_gen_load(&g, "/nonexistent.ghg", err, sizeof err) != 0, "a missing file loaded");
}

static void same_draft(const struct hw_gen_draft *a, const struct hw_gen_draft *b, const char *what)
{
	CHECK(a->n == b->n && a->ok == b->ok, "%s: %zu vs %zu points", what, a->n, b->n);
	if (a->n != b->n) return;
	CHECK(!memcmp(a->x, b->x, a->n * 4) && !memcmp(a->y, b->y, a->n * 4) && !memcmp(a->end, b->end, a->n) &&
	      !memcmp(a->ch, b->ch, a->n * sizeof(int)), "%s: the drafts differ", what);
}


/* a stream collects what it is handed; the draft returned is the same, and so is a stop */
struct coll {
	float *x, *y;
	unsigned char *end;
	int *ch;
	size_t n, cap, batches, chunks;
	float xmin[64], xmax[64];
	size_t stop_after;
};

static int collect(void *arg, const struct hw_gen_emit *e)
{
	struct coll *c = arg;
	if (e->kind == HW_GEN_EMIT_CHUNK) {
		if (e->chunk < 64) { c->xmin[e->chunk] = e->xmin; c->xmax[e->chunk] = e->xmax; }
		c->chunks++;
		return 0;
	}
	if (c->n + e->n > c->cap) {
		c->cap = (c->n + e->n) * 2;
		c->x = realloc(c->x, c->cap * 4); c->y = realloc(c->y, c->cap * 4);
		c->end = realloc(c->end, c->cap); c->ch = realloc(c->ch, c->cap * sizeof(int));
	}
	memcpy(c->x + c->n, e->x, e->n * 4); memcpy(c->y + c->n, e->y, e->n * 4);
	memcpy(c->end + c->n, e->end, e->n); memcpy(c->ch + c->n, e->ch, e->n * sizeof(int));
	c->n += e->n;
	c->batches++;
	return c->stop_after && c->batches >= c->stop_after;
}

static void test_stream(const struct hw_gen *g, const struct hw_gen_style *st)
{
	char err[256];
	const char *text = "hello world quick brown fox";
	struct hw_gen_opts plain = { 1, 9, 0, 1, -1, -1, -1, 0, NULL, NULL, NULL, NULL, NULL, 0, 0, 0, 0 };
	struct hw_gen_draft *d, *s;
	CHECK(!hw_gen_draw(g, st, text, &plain, &d, err, sizeof err), "draw: %s", err);
	static const int cfg[4][2] = { { 1, 1 }, { 3, 4 }, { 1, 16 }, { 2, 2 } };    /* threads, group */
	for (int ci = 0; ci < 4; ci++) {
		int thr = cfg[ci][0];
		struct coll c;
		memset(&c, 0, sizeof c);
		struct hw_gen_opts so = plain;
		so.threads = thr;
		so.group = cfg[ci][1];
		so.stream = collect;
		so.stream_arg = &c;
		CHECK(!hw_gen_draw(g, st, text, &so, &s, err, sizeof err), "stream draw: %s", err);
		/* the stream is the draft's ink in the same order, each chunk's x range where the draft placed it */
		CHECK(c.n == d[0].n && c.n == s[0].n, "stream: %zu points, draft %zu", c.n, d[0].n);
		CHECK(c.batches > 3 && c.chunks == d[0].nchunks, "stream: %zu batches, %zu chunks of %zu", c.batches, c.chunks, d[0].nchunks);
		CHECK(!memcmp(c.end, d[0].end, c.n) && !memcmp(c.ch, d[0].ch, c.n * sizeof(int)), "stream: pen lifts or characters differ");
		CHECK(!memcmp(s[0].x, d[0].x, d[0].n * 4) && !memcmp(s[0].y, d[0].y, d[0].n * 4), "stream: the returned draft is not the plain one");
		/* placed as the draft places each chunk: (x - xmin + cursor); within float rounding (fused multiply-add on
		 * aarch64 rounds the draft's sum differently from this one) */
		double cursor = 0;
		int bad = 0;
		for (size_t k = 0; k < d[0].nchunks; k++) {
			for (int i = d[0].cpt[k]; i < d[0].cpt[k + 1]; i++)
				if (fabs(c.x[i] - c.xmin[k] + cursor - d[0].x[i]) > 1e-5 * (1 + fabs(d[0].x[i])) || c.y[i] != d[0].y[i]) bad++;
			cursor = c.xmax[k] - c.xmin[k] + cursor + hw_gen_recipe(g)->gap;
		}
		CHECK(!bad, "stream: %d points differ from the draft's placement", bad);
		free(c.x); free(c.y); free(c.end); free(c.ch);
		hw_gen_drafts_free(s, 1);
	}
	/* a stop: no more points are handed out after it, and the draw fails as stopped */
	struct coll c;
	memset(&c, 0, sizeof c);
	c.stop_after = 2;
	struct hw_gen_opts so = plain;
	so.stream = collect;
	so.stream_arg = &c;
	CHECK(hw_gen_draw(g, st, text, &so, &s, err, sizeof err) && !strcmp(err, "stopped") && c.batches == 2, "stop: '%s', %zu batches", err, c.batches);
	free(c.x); free(c.y); free(c.end); free(c.ch);
	struct hw_gen_opts two = plain;
	two.drafts = 2;
	two.stream = collect;
	CHECK(hw_gen_draw(g, st, text, &two, &s, err, sizeof err), "a stream of two drafts was accepted");
	hw_gen_drafts_free(d, 1);
}

int main(int argc, char **argv)
{
	if (argc != 4) { fprintf(stderr, "usage: test-gen MODEL.ghg REFS.jsonl generator-tiny.json\n"); return 2; }
	char err[256];
	struct hw_gen *g;
	if (hw_gen_load(&g, argv[1], err, sizeof err)) { fprintf(stderr, "%s: %s\n", argv[1], err); return 2; }
	json_object *fx = json_object_from_file(argv[3]);
	if (!fx) { fprintf(stderr, "can't read %s\n", argv[3]); return 2; }
	const struct hw_gen_cfg *c = hw_gen_cfg(g);
	const struct hw_gen_recipe *rc = hw_gen_recipe(g);
	CHECK(c->emb == 8 && c->wdim == 8 && c->hid == 16 && c->ehid == 8 && c->nmix == 4 && c->fhid == 8 && c->nclass == hw_gen_nchars(g) + 2,
	      "dimensions");
	CHECK(hw_gen_class(g, 'a') == 2 && hw_gen_class(g, 'b') == 3 && hw_gen_class(g, ' ') == 0 && hw_gen_class(g, 0xe9) == 0, "classes");
	CHECK(!strcmp(rc->primer, "so") && rc->dscale == 6.f && rc->gen_chars == 10.f, "recipe");

	test_refusals(argv[1]);

	/* teacher forcing against torch */
	{
		json_object *t = at(fx, "teacher");
		long T = json_object_get_int(at(t, "T"));
		size_t n;
		float *w = floats(at(t, "w"), NULL), *dsc = floats(at(t, "dsc"), NULL), *x = floats(at(t, "x"), NULL),
		      *off = floats(at(t, "off"), NULL), *pos = floats(at(t, "pos"), NULL);
		int *cur = ints(at(t, "cur"), NULL), *prv = ints(at(t, "prv"), NULL), *nxt = ints(at(t, "nxt"), NULL);
		float *mdn = malloc((size_t)T * 6 * c->nmix * 4), *fl = malloc((size_t)T * 8), *rm = floats(at(t, "mdn"), &n), *rf = floats(at(t, "flag"), NULL);
		CHECK(!hw_gen_teacher(g, w, dsc, cur, prv, nxt, x, off, pos, T, mdn, fl), "teacher");
		double a = maxdiff(mdn, rm, n), b = maxdiff(fl, rf, (size_t)T * 2);
		CHECK(a < 1e-4 && b < 1e-4, "teacher forced: mixture %.3g, flags %.3g from torch", a, b);
	}
	/* the style encoder against torch */
	{
		json_object *t = at(fx, "encoder");
		long T = json_object_get_int(at(t, "T"));
		float *x = floats(at(t, "x"), NULL), *re = floats(at(t, "re"), NULL), *rp = floats(at(t, "pooled"), NULL), *rw = floats(at(t, "w"), NULL);
		int *cid = ints(at(t, "cid"), NULL);
		float pooled[HW_GEN_MAXW], w[HW_GEN_MAXW];
		CHECK(!hw_gen_encode(g, x, cid, re, T, pooled, w), "encode");
		double a = maxdiff(pooled, rp, c->wdim), b = maxdiff(w, rw, c->wdim);
		CHECK(a < 1e-4 && b < 1e-4, "encoder: pooled %.3g, w %.3g from torch", a, b);
	}
	/* the decoder free-running with the same noise */
	{
		json_object *t = at(fx, "decode"), *js = at(t, "jobs");
		size_t nj = json_object_array_length(js);
		struct hw_gen_job *jobs = calloc(nj, sizeof *jobs);
		for (size_t i = 0; i < nj; i++) {
			json_object *j = json_object_array_get_idx(js, i);
			jobs[i].nc = json_object_get_int(at(j, "nc"));
			size_t m;
			int *ids = ints(at(j, "ids"), &m), *spb = ints(at(j, "spb"), NULL);
			memcpy(jobs[i].ids, ids, m * sizeof(int));
			memcpy(jobs[i].spb, spb, (size_t)(jobs[i].nc + 1) * sizeof(int));
			float *w = floats(at(j, "w"), NULL), *d = floats(at(j, "dsc"), NULL);
			memcpy(jobs[i].w, w, c->wdim * 4);
			memcpy(jobs[i].dsc, d, 13 * 4);
			jobs[i].u = floats(at(j, "u"), (size_t *)&jobs[i].nnoise);
			jobs[i].z = floats(at(j, "z"), NULL);
		}
		json_object *pr = at(t, "prm");
		struct hw_gen_params p = { (float)json_object_get_double(at(pr, "bias")), (float)json_object_get_double(at(pr, "adv")),
					   (float)json_object_get_double(at(pr, "pen")), (int)json_object_get_double(at(pr, "maxpc")), 1 };
		struct hw_gen_run *runs;
		CHECK(!hw_gen_decode(g, jobs, nj, &p, 1, &runs), "decode");
		for (size_t i = 0; i < nj; i++) {
			json_object *j = json_object_array_get_idx(js, i);
			size_t n;
			float *rx = floats(at(j, "x"), &n), *ry = floats(at(j, "y"), NULL), *ro = floats(at(j, "o"), NULL), *rf = floats(at(j, "fl"), NULL);
			int *re = ints(at(j, "end"), NULL), *rk = ints(at(j, "k"), NULL);
			CHECK(runs[i].n == n, "job %zu: %zu points, torch %zu", i, runs[i].n, n);
			if (runs[i].n != n) continue;
			int dec = 0;
			for (size_t q = 0; q < n; q++) dec += runs[i].end[q] != re[q] || runs[i].k[q] != rk[q];
			double a = fmax(maxdiff(runs[i].x, rx, n), maxdiff(runs[i].y, ry, n));
			double b = fmax(maxdiff(runs[i].o, ro, n * 6 * c->nmix), maxdiff(runs[i].fl, rf, n * 2));
			CHECK(!dec && a < 1e-3 && b < 1e-3, "job %zu: %d pen/advance decisions differ, points %.3g, outputs %.3g", i, dec, a, b);
		}
		hw_gen_runs_free(runs, nj);
	}
	/* reference ink: chunks and style against torch + the recorded reference */
	struct hw_gen_style st;
	struct hw_sample *ss = NULL;
	size_t ns = 0;
	{
		FILE *f = fopen(argv[2], "re");
		char *line = NULL;
		size_t cap = 0;
		if (!f) { perror(argv[2]); return 2; }
		while (getline(&line, &cap, f) > 0) {
			ss = realloc(ss, (ns + 1) * sizeof *ss);
			if (hw_sample_parse(line, &ss[ns], err, sizeof err)) { fprintf(stderr, "refs: %s\n", err); return 2; }
			ns++;
		}
		fclose(f);
		json_object *t = at(fx, "style");
		struct hw_gen_chunk *ch;
		double xh = 0;
		long nch = hw_gen_chunks(g, ss, ns, &ch, &xh, err, sizeof err);
		CHECK(fabs(xh - json_object_get_double(at(t, "xh"))) < 1e-9, "the writer's x-height %.9g, torch %.9g", xh, json_object_get_double(at(t, "xh")));
		CHECK(nch == json_object_get_int(at(t, "nchunks")), "%ld chunks, torch %d", nch, json_object_get_int(at(t, "nchunks")));
		if (nch > 0 && nch == json_object_get_int(at(t, "nchunks"))) {
			size_t m;
			int *sizes = ints(at(t, "sizes"), NULL);
			float *rx = floats(at(t, "x"), &m), *ry = floats(at(t, "y"), NULL);
			int *re = ints(at(t, "end"), NULL), *rk = ints(at(t, "k"), NULL);
			size_t o = 0;
			int bad = 0;
			double dx = 0;
			for (long i = 0; i < nch; i++) {
				if ((int)ch[i].n != sizes[i]) { bad++; break; }
				for (size_t q = 0; q < ch[i].n; q++, o++) {
					dx = fmax(dx, fmax(fabs(ch[i].x[q] - rx[o]), fabs(ch[i].y[q] - ry[o])));
					bad += ch[i].end[q] != re[o] || ch[i].k[q] != rk[o];
				}
			}
			CHECK(!bad && dx < 2e-5, "chunks: %d differences, points %.3g", bad, dx);
			CHECK(!hw_gen_style_chunks(g, ch, (size_t)nch, &st, err, sizeof err), "style: %s", err);
			float *rw = floats(at(t, "w"), NULL), *rd = floats(at(t, "dsc"), NULL);
			double a = maxdiff(st.w, rw, c->wdim), b = maxdiff(st.dsc, rd, 13);
			CHECK(a < 1e-4 && b < 1e-4, "style: w %.3g, descriptor %.3g from torch", a, b);
		}
		hw_gen_chunks_free(ch, nch > 0 ? (size_t)nch : 0);
		free(line);
	}
	/* a draft depends on its number and the seed only */
	CHECK(!hw_gen_style(g, ss, ns, &st, err, sizeof err), "style from samples: %s", err);
	struct hw_gen_opts o = { 5, 5, 0, 1, -1, -1, -1, 0, NULL, NULL, NULL, NULL, NULL, 0, 0, 0, 0 };
	const char *text = "hello world quick brown fox";
	struct hw_gen_draft *a, *b, *s1;
	CHECK(!hw_gen_draw(g, &st, text, &o, &a, err, sizeof err), "draw: %s", err);
	CHECK(!hw_gen_draw(g, &st, text, &o, &b, err, sizeof err), "draw: %s", err);
	int moved = 0;
	for (int i = 0; i < 5; i++) {
		same_draft(&a[i], &b[i], "same seed");
		CHECK(a[i].ok && a[i].n > 4, "draft %d is empty", i);
		size_t per = 0;
		for (size_t q = 0; q < a[i].nchars; q++) per += (size_t)a[i].per[q];
		CHECK(per == a[i].n, "draft %d: characters' points %zu of %zu", i, per, a[i].n);
		for (size_t q = 0; q < a[i].n; q++)
			CHECK(isfinite(a[i].x[q]) && isfinite(a[i].y[q]) && a[i].ch[q] >= 0 && a[i].ch[q] < (int)a[i].nchars && text[a[i].ch[q]] != ' ',
			      "draft %d point %zu", i, q);
		if (i && (a[i].n != a[0].n || memcmp(a[i].x, a[0].x, a[0].n * 4))) moved++;
	}
	CHECK(moved >= 3, "the drafts of one run are alike (%d differ)", moved);
	/* batch of five against each alone */
	for (int i = 0; i < 5; i++) {
		struct hw_gen_opts one = o;
		one.drafts = 1; one.first = i;
		CHECK(!hw_gen_draw(g, &st, text, &one, &s1, err, sizeof err), "draw one");
		same_draft(&a[i], &s1[0], "batch of 5 against alone");
		hw_gen_drafts_free(s1, 1);
	}
	/* another seed, other drafts */
	{
		struct hw_gen_opts o2 = o;
		o2.seed = 6; o2.drafts = 1;
		CHECK(!hw_gen_draw(g, &st, text, &o2, &s1, err, sizeof err), "draw seed 6");
		CHECK(s1[0].n != a[0].n || memcmp(s1[0].x, a[0].x, a[0].n * 4), "another seed gave the same draft");
		hw_gen_drafts_free(s1, 1);
	}
	/* threads change nothing */
	{
		struct hw_gen_opts o3 = o;
		o3.threads = 3;
		CHECK(!hw_gen_draw(g, &st, text, &o3, &s1, err, sizeof err), "draw on 3 threads");
		for (int i = 0; i < 5; i++) same_draft(&a[i], &s1[i], "3 threads against 1");
		hw_gen_drafts_free(s1, 5);
	}
	/* more jobs than one batch holds (3 chunks x 21 drafts = 63 jobs), the last draft against alone */
	{
		struct hw_gen_opts o4 = o;
		o4.drafts = 21;
		struct hw_gen_draft *big;
		CHECK(!hw_gen_draw(g, &st, text, &o4, &big, err, sizeof err), "draw 21");
		struct hw_gen_opts one = o;
		one.drafts = 1; one.first = 20;
		CHECK(!hw_gen_draw(g, &st, text, &one, &s1, err, sizeof err), "draw 20th");
		same_draft(&big[20], &s1[0], "21 drafts against the 21st alone");
		for (int i = 0; i < 5; i++) same_draft(&big[i], &a[i], "21 drafts against 5");
		hw_gen_drafts_free(s1, 1);
		hw_gen_drafts_free(big, 21);
	}
	test_stream(g, &st);
	/* what it refuses */
	{
		struct hw_gen_draft *x;
		CHECK(hw_gen_draw(g, &st, "caf\xc3\xa9", &o, &x, err, sizeof err) && strstr(err, "U+00E9"), "a character it can't write: '%s'", err);
		CHECK(hw_gen_draw(g, &st, "tab\there", &o, &x, err, sizeof err) && strstr(err, "U+0009"), "a tab: '%s'", err);
		CHECK(hw_gen_draw(g, &st, "abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyz", &o, &x, err, sizeof err) && strstr(err, "doesn't fit"),
		      "a word too long: '%s'", err);
		CHECK(hw_gen_draw(g, &st, "   ", &o, &x, err, sizeof err) && strstr(err, "nothing"), "only spaces: '%s'", err);
		struct hw_gen_opts bad = o;
		bad.drafts = 0;
		CHECK(hw_gen_draw(g, &st, "ab", &bad, &x, err, sizeof err), "0 drafts");
		/* the first style needs ink */
		struct hw_gen_style s2;
		CHECK(hw_gen_style(g, ss, 0, &s2, err, sizeof err) && *err, "no ink: '%s'", err);
	}
	hw_gen_drafts_free(a, 5);
	hw_gen_drafts_free(b, 5);
	for (size_t i = 0; i < ns; i++) hw_sample_free(&ss[i]);
	free(ss);
	hw_gen_free(g);
	if (fails) { fprintf(stderr, "%d failed\n", fails); return 1; }
	puts("test-gen: ok");
	return 0;
}
