// SPDX-License-Identifier: GPL-2.0-or-later
// The generator's architecture 2 against the recorded torch reference (data/generator2-tiny.json), its file format,
// and the engine's own invariants: a line depends on its draft number and seed only, not on the group or the threads
// it ran in; a stream hands out the draft's ink in order with the model's own word gaps.
//   tests/test-gen2 MODEL.ghg REFS.jsonl data/generator2-tiny.json   (make check builds the first two)
#include <json-c/json.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "../src/hw/gen.h"
#include "../src/hw/gen_int.h"
#include "../src/hw/sample.h"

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

static void refuse(const unsigned char *b, size_t n, const char *want, const char *what)
{
	char path[256], err[160];
	snprintf(path, sizeof path, "/tmp/test-gen2-%d.ghg", (int)getpid());
	FILE *f = fopen(path, "wb");
	if (!f || fwrite(b, 1, n, f) != n) { perror(path); exit(2); }
	fclose(f);
	struct hw_gen *g = NULL;
	int r = hw_gen_load(&g, path, err, sizeof err);
	CHECK(r != 0 && !g && strstr(err, want), "%s: loaded or said '%s'", what, err);
	unlink(path);
}

static void test_refusals(const char *model)
{
	size_t n;
	unsigned char *b = read_file(model, &n), *c = malloc(n);
	memcpy(c, b, n); c[12] = 1; refuse(c, n, "architecture 2", "version 2 of architecture 1");
	memcpy(c, b, n); c[4] = 1; refuse(c, n, "version 2 file", "version 1 of architecture 2");
	memcpy(c, b, n); c[4] = 3; refuse(c, n, "version 3", "version 3");
	memcpy(c, b, n); refuse(c, n - 8, "size doesn't match", "short");
	memcpy(c, b, n); memset(c + n - 4, 0xff, 4); refuse(c, n, "not finite", "nan");
	memcpy(c, b, n); c[4 * 9] = 3; refuse(c, n, "bad header", "heads not dividing d");
	{
		/* the recipe's cap (float 4 after the charset) 0 */
		uint32_t csb;
		memcpy(&csb, b + 4 + 4 * 11, 4);
		size_t off = (64 + csb + 3) / 4 * 4 + 4 * 4;
		memcpy(c, b, n); memset(c + off, 0, 4); refuse(c, n, "bad recipe", "recipe");
	}
	free(b); free(c);
}

/* the lines of a draft as traced */
struct lines { int n; float *x[16], *y[16]; unsigned char *end[16]; int *tok[16]; int steps[16]; };

static void trace_lines(void *arg, const struct hw_gen_trace_job *j)
{
	struct lines *L = arg;
	if (L->n >= 16) return;
	int k = L->n++;
	L->steps[k] = j->steps;
	L->x[k] = malloc((size_t)j->steps * 4 + 4); L->y[k] = malloc((size_t)j->steps * 4 + 4);
	L->end[k] = malloc((size_t)j->steps + 1); L->tok[k] = malloc((size_t)j->steps * sizeof(int) + 4);
	memcpy(L->x[k], j->x, (size_t)j->steps * 4); memcpy(L->y[k], j->y, (size_t)j->steps * 4);
	memcpy(L->end[k], j->end, (size_t)j->steps); memcpy(L->tok[k], j->tok, (size_t)j->steps * sizeof(int));
}

static void lines_free(struct lines *L)
{
	for (int k = 0; k < L->n; k++) { free(L->x[k]); free(L->y[k]); free(L->end[k]); free(L->tok[k]); }
}

static void same_draft(const struct hw_gen_draft *a, const struct hw_gen_draft *b, const char *what)
{
	CHECK(a->n == b->n && a->ok == b->ok && a->nchunks == b->nchunks, "%s: %zu vs %zu points", what, a->n, b->n);
	if (a->n != b->n) return;
	CHECK(!memcmp(a->x, b->x, a->n * 4) && !memcmp(a->y, b->y, a->n * 4) && !memcmp(a->end, b->end, a->n) &&
	      !memcmp(a->ch, b->ch, a->n * sizeof(int)), "%s: the drafts differ", what);
}

/* a stream laid out as the app does: each word placed by its first point, the next at xmax + gap (the chunk's, else
 * the style's) */
struct coll {
	float *x, *y;
	unsigned char *end;
	int *ch;
	size_t n, cap, batches, chunks, gaps, wstart, stop_after;
	int curchunk, bad_order;
	double cursor, first, sgap;
	float *px;
};

static int collect(void *arg, const struct hw_gen_emit *e)
{
	struct coll *c = arg;
	if (e->kind == HW_GEN_EMIT_CHUNK) {
		if (e->chunk != c->curchunk) c->bad_order++;
		c->chunks++;
		if (!isnan(e->gap)) c->gaps++;
		if (e->ok) c->cursor = c->cursor + (e->xmax - c->first) + (isnan(e->gap) ? c->sgap : e->gap);
		c->curchunk++;
		c->wstart = c->n;
		return 0;
	}
	if (e->chunk != c->curchunk) c->bad_order++;
	if (c->n + e->n > c->cap) {
		c->cap = (c->n + e->n) * 2;
		c->x = realloc(c->x, c->cap * 4); c->y = realloc(c->y, c->cap * 4); c->px = realloc(c->px, c->cap * 4);
		c->end = realloc(c->end, c->cap); c->ch = realloc(c->ch, c->cap * sizeof(int));
	}
	if (c->n == c->wstart) c->first = e->x[0];
	for (size_t i = 0; i < e->n; i++) c->px[c->n + i] = (float)((double)e->x[i] - c->first + c->cursor);
	memcpy(c->x + c->n, e->x, e->n * 4); memcpy(c->y + c->n, e->y, e->n * 4);
	memcpy(c->end + c->n, e->end, e->n); memcpy(c->ch + c->n, e->ch, e->n * sizeof(int));
	c->n += e->n;
	c->batches++;
	return c->stop_after && c->batches >= c->stop_after;
}

static void test_stream(const struct hw_gen *g, const struct hw_gen_style *st)
{
	char err[256];
	const char *text = "hello world quick brown fox jumps over";
	struct hw_gen_opts plain = { 1, 9, 0, 1, -1, -1, -1, 0, NULL, NULL, NULL, NULL, NULL, 0, 0, 0, 0 };
	struct hw_gen_draft *d, *s;
	CHECK(!hw_gen_draw(g, st, text, &plain, &d, err, sizeof err), "draw: %s", err);
	CHECK(d[0].ok && d[0].nchunks == 7, "draw: ok %d, %zu chunks", d[0].ok, d[0].nchunks);
	static const int cfg[4][2] = { { 1, 1 }, { 3, 4 }, { 1, 16 }, { 2, 2 } };    /* threads, group */
	for (int ci = 0; ci < 4; ci++) {
		struct coll c;
		memset(&c, 0, sizeof c);
		c.sgap = st->gap;
		struct hw_gen_opts so = plain;
		so.threads = cfg[ci][0];
		so.group = cfg[ci][1];
		so.stream = collect;
		so.stream_arg = &c;
		CHECK(!hw_gen_draw(g, st, text, &so, &s, err, sizeof err), "stream draw: %s", err);
		CHECK(c.n == d[0].n && c.n == s[0].n, "stream: %zu points, draft %zu", c.n, d[0].n);
		CHECK(c.batches > 3 && c.chunks == d[0].nchunks && !c.bad_order, "stream: %zu batches, %zu chunks of %zu, order %d", c.batches,
		      c.chunks, d[0].nchunks, c.bad_order);
		/* a gap for every word but the last of each line (lines of 12 characters here: 4 lines, 3 gaps) */
		CHECK(c.gaps == 3, "stream: %zu gaps", c.gaps);
		CHECK(!memcmp(c.ch, d[0].ch, c.n * sizeof(int)), "stream: characters differ");
		same_draft(&s[0], &d[0], "stream vs plain");
		int bad = 0;
		for (size_t i = 0; i < c.n && c.n == d[0].n; i++) if (fabsf(c.px[i] - d[0].x[i]) > 1e-4f || c.y[i] != d[0].y[i]) bad++;
		CHECK(!bad, "stream: %d points differ from the draft's placement", bad);
		free(c.x); free(c.y); free(c.end); free(c.ch); free(c.px);
		hw_gen_drafts_free(s, 1);
	}
	struct coll c;
	memset(&c, 0, sizeof c);
	c.stop_after = 2;
	struct hw_gen_opts so = plain;
	so.stream = collect;
	so.stream_arg = &c;
	CHECK(hw_gen_draw(g, st, text, &so, &s, err, sizeof err) && !strcmp(err, "stopped") && c.batches == 2, "stop: '%s', %zu batches", err, c.batches);
	free(c.x); free(c.y); free(c.end); free(c.ch); free(c.px);
	struct hw_gen_opts two = plain;
	two.drafts = 2;
	two.stream = collect;
	CHECK(hw_gen_draw(g, st, text, &two, &s, err, sizeof err), "a stream of two drafts was accepted");
	/* independent of the group and the threads, and draft k of a batch is draft k alone */
	struct hw_gen_opts many = plain;
	many.drafts = 3; many.threads = 3; many.group = 5;
	struct hw_gen_draft *m3, *m1;
	CHECK(!hw_gen_draw(g, st, text, &many, &m3, err, sizeof err), "3 drafts: %s", err);
	struct hw_gen_opts one = plain;
	one.first = 2;
	CHECK(!hw_gen_draw(g, st, text, &one, &m1, err, sizeof err), "draft 2: %s", err);
	same_draft(&m3[0], &d[0], "draft 0 in a batch of 3");
	same_draft(&m3[2], &m1[0], "draft 2 in a batch vs alone");
	hw_gen_drafts_free(m3, 3); hw_gen_drafts_free(m1, 1);
	/* a word a line */
	struct hw_gen_opts wl = plain;
	wl.line_chars = -1;
	struct lines L;
	memset(&L, 0, sizeof L);
	wl.trace = trace_lines; wl.trace_arg = &L;
	CHECK(!hw_gen_draw(g, st, text, &wl, &s, err, sizeof err) && L.n == 7, "a word a line: %d lines (%s)", L.n, err);
	lines_free(&L);
	hw_gen_drafts_free(s, 1);
	CHECK(hw_gen_draw(g, st, "caf\xc3\xa9", &plain, &s, err, sizeof err) && strstr(err, "U+00E9"), "an unknown character: '%s'", err);
	hw_gen_drafts_free(d, 1);
}

int main(int argc, char **argv)
{
	if (argc != 4) { fprintf(stderr, "usage: test-gen2 MODEL.ghg REFS.jsonl generator2-tiny.json\n"); return 2; }
	char err[256];
	struct hw_gen *g;
	if (hw_gen_load(&g, argv[1], err, sizeof err)) { fprintf(stderr, "%s: %s\n", argv[1], err); return 2; }
	json_object *fx = json_object_from_file(argv[3]);
	if (!fx) { fprintf(stderr, "can't read %s\n", argv[3]); return 2; }
	CHECK(hw_gen2_of(g) != NULL, "not architecture 2");
	CHECK(hw_gen_class(g, 'a') == 2 && hw_gen_class(g, ' ') == 0 && hw_gen_class(g, 0xe9) == 0, "classes");
	CHECK(hw_gen2_recipe(g, "line_chars") == 12 && hw_gen2_recipe(g, "bias") == 0.75f, "recipe");
	test_refusals(argv[1]);

	/* the style from the reference ink */
	struct hw_sample *ss = NULL;
	size_t ns = 0;
	{
		FILE *f = fopen(argv[2], "r");
		char *line = NULL;
		size_t cap = 0;
		if (!f) { perror(argv[2]); return 2; }
		while (getline(&line, &cap, f) > 0) {
			ss = realloc(ss, (ns + 1) * sizeof *ss);
			if (hw_sample_parse(line, &ss[ns], err, sizeof err)) { fprintf(stderr, "refs: %s\n", err); return 2; }
			ns++;
		}
		free(line);
		fclose(f);
	}
	struct hw_gen_style st;
	memset(&st, 0, sizeof st);
	CHECK(!hw_gen_style(g, ss, ns, &st, err, sizeof err), "style: %s", err);
	{
		json_object *s = at(fx, "style");
		size_t n, nt, d;
		float *rt = floats(at(s, "tokens"), &n), *t = hw_gen2_tokens(&st, &nt, &d);
		CHECK((int)st.nchunks == json_object_get_int(at(s, "nrows")) && (int)st.npoints == json_object_get_int(at(s, "npoints")),
		      "rows %u, points %u", st.nchunks, st.npoints);
		CHECK(fabs(st.xh - json_object_get_double(at(s, "xh"))) < 1e-9 && fabs(st.gap - json_object_get_double(at(s, "gap"))) < 1e-5,
		      "xh %g gap %g", st.xh, st.gap);
		CHECK(t && nt * d == n, "tokens: %zu x %zu, torch %zu", nt, d, n);
		if (t && nt * d == n) {
			double a = maxdiff(t, rt, n);
			CHECK(a < 1e-4, "tokens: %.3g from torch", a);
		}
		free(t); free(rt);
	}
	/* the plan */
	{
		json_object *ps = at(fx, "plan");
		for (size_t i = 0; i < json_object_array_length(ps); i++) {
			json_object *p = json_object_array_get_idx(ps, i);
			size_t nc;
			int *cls = ints(at(p, "cls"), &nc), *sp = ints(at(p, "sp"), NULL);
			float *rl = floats(at(p, "pl"), NULL), *rf = floats(at(p, "plift"), NULL), *ri = floats(at(p, "pin"), NULL);
			float pl[128], pf[128], pin[128 * 4];
			CHECK(!hw_gen2_plan(g, &st, cls, sp, (int)nc, pl, pf, pin), "plan");
			CHECK(!memcmp(pl, rl, nc * 4) && !memcmp(pf, rf, nc * 4) && !memcmp(pin, ri, nc * 3 * 4), "plan of '%s' differs",
			      json_object_get_string(at(p, "text")));
			free(cls); free(sp); free(rl); free(rf); free(ri);
		}
	}
	/* teacher forcing */
	{
		json_object *ts = at(fx, "teacher");
		for (size_t i = 0; i < json_object_array_length(ts); i++) {
			json_object *t = json_object_array_get_idx(ts, i);
			size_t nc, n;
			long T = json_object_get_int(at(t, "T"));
			int *cls = ints(at(t, "cls"), &nc), *sp = ints(at(t, "sp"), NULL), *tok = ints(at(t, "tok"), NULL);
			float *pl = floats(at(t, "pl"), NULL), *pf = floats(at(t, "plift"), NULL), *pin = floats(at(t, "pin"), NULL);
			float *din = floats(at(t, "din"), NULL), *rm = floats(at(t, "mdn"), &n), *mdn = malloc(n * 4);
			float sb = (float)json_object_get_double(at(t, "samebias"));
			CHECK(!hw_gen2_teacher(g, &st, cls, sp, (int)nc, pl, pf, pin, din, tok, T, sb, mdn), "teacher");
			double a = maxdiff(mdn, rm, n);
			CHECK(a < 1e-4, "teacher forced (samebias %g): %.3g from torch", sb, a);
			free(cls); free(sp); free(tok); free(pl); free(pf); free(pin); free(din); free(rm); free(mdn);
		}
	}
	/* a draft against torch run with the engine's noise */
	{
		json_object *dw = at(fx, "draw"), *ls = at(dw, "lines");
		struct lines L;
		memset(&L, 0, sizeof L);
		struct hw_gen_opts o = { 1, (uint64_t)json_object_get_int64(at(dw, "seed")), 0, 2, -1, -1, -1, 0, NULL, trace_lines, &L, NULL, NULL, 3,
					 0, 0, 0 };
		struct hw_gen_draft *d;
		CHECK(!hw_gen_draw(g, &st, json_object_get_string(at(dw, "text")), &o, &d, err, sizeof err), "draw: %s", err);
		CHECK(L.n == (int)json_object_array_length(ls), "%d lines, torch %zu", L.n, json_object_array_length(ls));
		for (int k = 0; k < L.n && k < (int)json_object_array_length(ls); k++) {
			json_object *l = json_object_array_get_idx(ls, (size_t)k);
			size_t n;
			float *rx = floats(at(l, "x"), &n), *ry = floats(at(l, "y"), NULL);
			int *re = ints(at(l, "end"), NULL), *rk = ints(at(l, "tok"), NULL);
			CHECK((size_t)L.steps[k] == n, "line %d: %d points, torch %zu", k, L.steps[k], n);
			if ((size_t)L.steps[k] == n) {
				int same = 1;
				for (size_t i = 0; i < n; i++) same &= L.end[k][i] == re[i] && L.tok[k][i] == rk[i];
				double a = fmax(maxdiff(L.x[k], rx, n), maxdiff(L.y[k], ry, n));
				CHECK(same && a < 1e-4, "line %d: pen and letters same %d, points %.3g from torch", k, same, a);
			}
			free(rx); free(ry); free(re); free(rk);
		}
		lines_free(&L);
		hw_gen_drafts_free(d, 1);
	}
	test_stream(g, &st);
	/* the parts of architecture 1 it has not */
	{
		struct hw_gen_chunk *ch;
		CHECK(hw_gen_chunks(g, ss, ns, &ch, NULL, err, sizeof err) < 0, "chunks of architecture 2");
	}
	hw_gen_style_free(&st);
	for (size_t i = 0; i < ns; i++) hw_sample_free(&ss[i]);
	free(ss);
	hw_gen_free(g);
	json_object_put(fx);
	if (fails) { fprintf(stderr, "%d failures\n", fails); return 1; }
	puts("test-gen2: ok");
	return 0;
}
