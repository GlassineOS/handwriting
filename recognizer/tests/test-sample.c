// SPDX-License-Identifier: GPL-2.0-or-later
// The sample parser: hw_sample_parse (the strokes read by strokes.c) gives what the whole
// line through json-c gives (hw_sample_parse_jsonc): the same lines taken and refused, the
// same error, every field, every double bit for bit. Over number edge cases, made-up and
// mutated lines and every truncation (a fixed seed), and the files given.
// test-sample [FILE...]: prints counts only, never a line's content (a file may be private).
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/mman.h>
#include <unistd.h>
#include "../src/hw/sample.h"
#include "../src/hw/strokes.h"

static long fails, compared, quick;

#define CHECK(c, ...) do { if (!(c)) { fails++; if (fails < 20) { fprintf(stderr, "FAIL %s:%d: ", __FILE__, __LINE__); \
	fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } } } while (0)

static uint64_t seed = 0x9e3779b97f4a7c15ULL;
static uint64_t rnd(void)
{
	seed ^= seed << 13; seed ^= seed >> 7; seed ^= seed << 17;
	return seed;
}
static int upto(int n) { return (int)(rnd() % (uint64_t)n); }

/* ---------------------------------------------------------------- comparing */

static int same_column(const double *a, const double *b, size_t n)
{
	return !a == !b && (!n || !memcmp(a, b, n * sizeof *a));
}

static int same_sample(const struct hw_sample *a, const struct hw_sample *b)
{
#define F(x) if (memcmp(&a->x, &b->x, sizeof a->x)) return 0
	F(lang); F(source); F(spans_source); F(licence); F(donor); F(written); F(pair); F(cut_at_joins);
	F(units.xy); F(units.per_mm); F(units.rate); F(nstrokes); F(nspans); F(pressure); F(tilt);
	F(area.set); F(area.box); F(area.line); F(area.orientation); F(reading.n); F(reading.score);
	F(pick_rank); F(pick_from);
#undef F
	if (!a->text != !b->text || (a->text && strcmp(a->text, b->text))) return 0;
	for (int i = 0; i < a->reading.n; i++) if (strcmp(a->reading.text[i], b->reading.text[i])) return 0;
	if (!a->strokes != !b->strokes) return 0;
	for (size_t i = 0; i < a->nstrokes; i++) {
		const struct hw_ink *x = &a->strokes[i], *y = &b->strokes[i];
		if (x->n != y->n || !same_column(x->x, y->x, x->n) || !same_column(x->y, y->y, x->n) ||
		    !same_column(x->t, y->t, x->n) || !same_column(x->p, y->p, x->n) || !same_column(x->tx, y->tx, x->n) ||
		    !same_column(x->ty, y->ty, x->n))
			return 0;
	}
	for (size_t i = 0; i < a->nspans; i++) {
		size_t k = 0;
		for (; a->spans[i][k] >= 0; k++) if (a->spans[i][k] != b->spans[i][k]) return 0;
		if (b->spans[i][k] >= 0) return 0;
	}
	return 1;
}

/* A copy of the text between two pages that may not be read, its 0 the last byte before the
 * second (at_start: its first byte the first after the first): a read past it (before it)
 * faults, on the targets without a sanitizer too. */
static char *fenced(const char *t, size_t len, int at_start)
{
	static char *room;
	static size_t size;
	size_t page = (size_t)sysconf(_SC_PAGESIZE);
	if (len + 1 > size) {
		if (room) munmap(room - page, size + 2 * page);
		size = (2 * len / page + 4) * page;
		char *m = mmap(NULL, size + 2 * page, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
		if (m == MAP_FAILED || mprotect(m + page, size, PROT_READ | PROT_WRITE)) exit(2);
		room = m + page;
	}
	char *r = at_start ? room : room + size - len - 1;
	memcpy(r, t, len + 1);
	return r;
}

/* both parsers on one line; what: what to name it in a failure */
static void compare(const char *line, const char *what, long at)
{
	size_t len = strlen(line);
	char *l = fenced(line, len, 0);
	struct hw_sample a, b;
	char ea[128] = "", eb[128] = "";
	int ra = hw_sample_parse(l, &a, ea, sizeof ea), rb = hw_sample_parse_jsonc(l, &b, eb, sizeof eb);
	compared++;
	CHECK(ra == rb && !strcmp(ea, eb), "%s %ld: %d \"%s\", json-c %d \"%s\"", what, at, ra, ea, rb, eb);
	CHECK(same_sample(&a, &b), "%s %ld: the samples differ", what, at);
	struct hw_fast_strokes f;
	if (hw_fast_strokes(l, len, &f)) { quick++; hw_fast_strokes_free(&f); }
	hw_sample_free(&a);
	hw_sample_free(&b);
}

/* ---------------------------------------------------------------- made-up lines */

struct str { char *s; size_t n, cap; };
static void add(struct str *s, const char *t)
{
	size_t k = strlen(t);
	if (s->n + k + 1 > s->cap) {
		s->cap = (s->n + k + 1) * 2;
		if (!(s->s = realloc(s->s, s->cap))) exit(2);
	}
	memcpy(s->s + s->n, t, k + 1);
	s->n += k;
}

static const char *EDGE[] = {
	"0", "-0", "0.0", "-0.0", "0e0", "-0e5", "0.000", "1", "-1", "12", "007", "00", "1.", ".5", "+1", "-", "1e", "1e+",
	"1E5", "1e+5", "1e-5", "1.5e3", "100", "1234.5", "-0.1", "0.1", "0.2", "0.30000000000000004",
	"9007199254740992", "9007199254740993", "9007199254740995", "-9007199254740993", "9007199254740993.0",
	"9223372036854775807", "9223372036854775808", "-9223372036854775808", "-9223372036854775809",
	"18446744073709551615", "18446744073709551616", "123456789012345678901234567890",
	"0.12345678901234567890123456789", "1.00000000000000000000000000000001", "3.14159265358979323846",
	"0.000000000000000000000000000000000000000000000000123", "000.5", "-007.5",
	"1e22", "1e23", "1e-22", "1e-23", "1e40", "1e41", "1e-40", "1e-41", "1e308", "1e309", "-1e309", "1e-307",
	"2.2250738585072014e-308", "2.2250738585072011e-308", "4.9406564584124654e-324", "2.4703282292062328e-324",
	"1e-400", "1.7976931348623157e308", "1.7976931348623159e308", "1e99999", "1e00000000005", "0e999999",
	"2.5", "4503599627370495.5", "4503599627370496.5", "4503599627370497.5", "9007199254740991.5",
	"5708990770823839524233143877797980545530986496", "123.456e-3", "0.1e1", "12345678", "123456789",
	"1234567890123456", "12345678901234567", "0.1234567812345678", "1234567812345678.12345", "1x", "1.2.3",
	"--1", "1-", "NaN", "nan", "inf", "-inf", "Infinity", "-Infinity", "null", "true", "\"1\"", "[]", "{}", "",
	"0x10", "1f", " 1 ", "\t1\n", "1/**/", "1 2",
};

/* a number in one of many shapes */
static void number(struct str *s)
{
	char b[64];
	switch (upto(8)) {
	case 0: snprintf(b, sizeof b, "%d", upto(2001) - 1000); break;
	case 1: snprintf(b, sizeof b, "%.*g", 1 + upto(19), (double)(int64_t)rnd() * pow(10, upto(91) - 63)); break;
	case 2: {       /* any double, the subnormals too */
		uint64_t u = rnd();
		double d;
		if (!upto(10)) u &= 0x800fffffffffffffULL;
		memcpy(&d, &u, 8);
		if (!isfinite(d)) d = 0.5;
		snprintf(b, sizeof b, "%.*g", 15 + upto(5), d);
		break;
	}
	case 3: {       /* digits, a point anywhere, an exponent */
		int n = 1 + upto(21), dot = upto(n + 1), o = 0;
		if (upto(2)) b[o++] = '-';
		if (!dot) { b[o++] = '0'; b[o++] = '.'; }
		for (int i = 0; i < n; i++) {
			if (i == dot && i) b[o++] = '.';
			b[o++] = (char)('0' + (!i && dot ? 1 + upto(9) : upto(10)));
		}
		if (!upto(3)) o += snprintf(b + o, sizeof b - (size_t)o, "e%d", upto(91) - 45);
		b[o] = 0;
		break;
	}
	case 4: case 5: {   /* halfway between two doubles, and next to it */
		uint64_t m = (1ULL << 52) | (rnd() & ((1ULL << 52) - 1));
		uint64_t h = 2 * m + 1;                 /* h * 2^(e-1) */
		int e = upto(13) - 3, nudge = upto(3) - 1;
		if (e >= 1) snprintf(b, sizeof b, "%llu%s", (unsigned long long)((h << (e - 1)) + (uint64_t)nudge), upto(2) ? ".0" : "");
		else {
			int k = 1 - e;                  /* h / 2^k = h * 5^k / 10^k */
			uint64_t v = h;
			int fit = 1;
			for (int i = 0; i < k; i++) if (__builtin_mul_overflow(v, 5ULL, &v)) fit = 0;
			if (!fit) { snprintf(b, sizeof b, "0.5"); break; }
			snprintf(b, sizeof b, "%llue-%d", (unsigned long long)(v + (uint64_t)nudge), k);
		}
		break;
	}
	default: snprintf(b, sizeof b, "%.*f", upto(16), (double)(rnd() % 40000000) / 1000.0 - 100); break;
	}
	add(s, b);
}

/* a number as a pen writes them */
static void plain(struct str *s)
{
	char b[64];
	if (upto(3)) snprintf(b, sizeof b, "%.*g", 3 + upto(15), (double)(rnd() % 4000000000ULL) / 997.0 - 1000);
	else snprintf(b, sizeof b, "%d", upto(2001) - 1000);
	add(s, b);
}

/* every number strokes.c takes is what strtod gives (an integer as json-c reads it) */
static void numbers(long rounds)
{
	long taken = 0, all = 0;
	for (long r = 0; r < rounds + (long)(sizeof EDGE / sizeof *EDGE); r++) {
		struct str s = { 0 };
		if (r < (long)(sizeof EDGE / sizeof *EDGE)) add(&s, EDGE[r]);
		else number(&s);
		struct str l = { 0 };
		add(&l, "{\"strokes\":[[[");
		add(&l, s.s);
		add(&l, ",0,0]]]}");
		struct hw_fast_strokes f, g;
		all++;
		/* at the start of what may be read, then at the end */
		int first = hw_fast_strokes(fenced(l.s, l.n, 1), l.n, &g);
		int last = hw_fast_strokes(fenced(l.s, l.n, 0), l.n, &f);
		CHECK(first == last, "number %s: depends on where it stands", s.s);
		if (first) hw_fast_strokes_free(&g);
		if (last) {
			const char *t = s.s + strspn(s.s, " \t\r\n");
			size_t n = strcspn(t, " \t\r\n");
			double want = memchr(t, '.', n) || memchr(t, 'e', n) || memchr(t, 'E', n) ? strtod(t, NULL) : (double)strtoll(t, NULL, 10);
			CHECK(f.n == 1 && f.strokes[0].n == 1 && !memcmp(f.strokes[0].x, &want, 8),
			      "number %s: %.17g, strtod %.17g", s.s, f.strokes[0].x[0], want);
			taken++;
			hw_fast_strokes_free(&f);
		}
		free(l.s);
		free(s.s);
	}
	printf("test-sample: %ld numbers, %ld read without json-c, as strtod reads them\n", all, taken);
	CHECK(taken > all / 2, "too few numbers read directly");
}

static void space(struct str *s)
{
	static const char *W[] = { " ", "", "", "", "", "\n", "\t", "\r", "  " };
	add(s, W[upto(9)]);
}

/* a sample line; odd: with what json-c must decide, now and then */
static void sample(struct str *s, int odd)
{
	static const char *EXTRA[] = {
		"\"note\":\"a [ { \\\" string\"", "\"provenance\":{\"a\":[1,{\"b\":\"]\"}]}", "\"fonts\":[\"x\"]",
		"\"x\":-1.5e3", "\"y\":null", "\"cut_at_joins\":true", "\"pair\":\"0123456789abcdef\"", "\"written\":\"quick\"",
		"\"area\":{\"box\":[0,0,10,10],\"line\":5.5,\"orientation\":90}", "\"reading\":[{\"text\":\"a\",\"score\":-inf}]",
		"\"reading\":[{\"text\":\"a\",\"score\":-0.25},{\"text\":\"b\",\"score\":nan}]", "\"pick\":{\"rank\":1,\"from\":\"ink\"}",
		/* only when odd */
		"\"strokes\":[]", "\"st\\u0072okes\":[]", "\"c\":/*]*/1", "\"d\":']'", "\"e\":{\"strokes\":[[[1]]]}",
	};
	int width = upto(3) == 0 ? 6 : upto(2) ? 4 : 3, ns = upto(5), first = upto(4);
	add(s, "{");
	for (int part = 0; part < 4; part++) {
		space(s);
		if (part) add(s, ",");
		space(s);
		switch ((part + first) % 4) {
		case 0:
			add(s, "\"version\":1,\"text\":\"ab\",\"lang\":\"en\",\"source\":\"prompted\",\"spans_source\":\"exact\"");
			break;
		case 1:
			add(s, "\"units\":{\"xy\":\"em\"},\"spans\":[[");
			if (ns) add(s, "0");
			add(s, odd && !upto(8) ? "],[9]]" : "],[]]");
			break;
		case 2: {
			int n = upto(3);
			for (int i = 0; i <= n; i++) {
				if (i) add(s, ",");
				add(s, EXTRA[upto(odd && !upto(3) ? 17 : 12)]);
			}
			break;
		}
		default:
			add(s, "\"strokes\""); space(s); add(s, ":"); space(s); add(s, "[");
			for (int i = 0; i < ns; i++) {
				if (i) add(s, ",");
				space(s); add(s, "["); space(s);
				int np = upto(6);
				for (int k = 0; k < np; k++) {
					if (k) add(s, ",");
					space(s); add(s, "["); space(s);
					int w = odd && !upto(40) ? upto(9) : width;
					for (int j = 0; j < w; j++) {
						if (j) add(s, ",");
						space(s);
						if (odd && !upto(30)) add(s, EDGE[upto((int)(sizeof EDGE / sizeof *EDGE))]);
						else if (odd) number(s);
						else plain(s);
						space(s);
					}
					add(s, "]"); space(s);
				}
				add(s, "]"); space(s);
			}
			add(s, "]");
			break;
		}
	}
	space(s);
	add(s, "}");
	if (odd && !upto(20)) add(s, upto(2) ? " x" : "}]\"");
}

static void mutate(char **line)
{
	static const char A[] = "{}[]\",:.-+eE0123456789 \\/'*nNiIaftu\t\n";
	size_t n = strlen(*line);
	for (int k = 1 + upto(3); k && n; k--) {
		size_t at = (size_t)upto((int)n);
		char c = upto(8) ? A[upto(sizeof A - 1)] : (char)(1 + upto(255));
		switch (upto(4)) {
		case 0: (*line)[at] = c; break;
		case 1: memmove(*line + at, *line + at + 1, n - at); n--; break;
		case 2:
			if (!(*line = realloc(*line, n + 2))) exit(2);
			memmove(*line + at + 1, *line + at, n - at + 1); (*line)[at] = c; n++; break;
		default: {      /* a stretch again, further on */
			size_t m = 1 + (size_t)upto(12);
			if (m > n - at) m = n - at;
			if (!(*line = realloc(*line, n + m + 1))) exit(2);
			memmove(*line + at + m, *line + at, n - at + 1); n += m;
		}
		}
	}
}

/* ---------------------------------------------------------------- hw_json_finite */

/* byte by byte: what hw_json_finite must give */
static char *finite_plain(const char *t)
{
	size_t n = strlen(t), o = 0;
	char *out = malloc(2 * n + 5);
	if (!out) exit(2);
	int instr = 0, any = 0;
	for (size_t i = 0; i < n; i++) {
		char c = t[i];
		if (instr) {
			if (c == '\\' && i + 1 < n) { out[o++] = c; out[o++] = t[++i]; continue; }
			if (c == '"') instr = 0;
			out[o++] = c;
			continue;
		}
		if (c == '"') { instr = 1; out[o++] = c; continue; }
		size_t k = i + (c == '-' || c == '+'), m = 0;
		if (!strncasecmp(t + k, "infinity", 8)) m = 8;
		else if (!strncasecmp(t + k, "inf", 3) || !strncasecmp(t + k, "nan", 3)) m = 3;
		if (m && (i == 0 || strchr(":,[ ", t[i - 1]))) {
			memcpy(out + o, "null", 4);
			o += 4;
			i = k + m - 1;
			any = 1;
			continue;
		}
		out[o++] = c;
	}
	out[o] = 0;
	if (!any) { free(out); return NULL; }
	return out;
}

static void finiteness(long rounds)
{
	static const char *P[] = { "\"", "\\", "nan", "inf", "-inf", "+NaN", "Infinity", "-INFINITY", "in", "n", "i", "I",
		"N", "-", "+", ":", ",", "[", " ", "{", "}", "1", "a", "text", "\x80", "\xc9", "\x02", "abcdefghijklmnop", "                " };
	for (long r = 0; r < rounds; r++) {
		struct str s = { 0 };
		add(&s, "");
		for (int i = upto(40); i; i--) add(&s, P[upto((int)(sizeof P / sizeof *P))]);
		char *l = fenced(s.s, s.n, 0);
		char *a = hw_json_finite(l), *b = finite_plain(s.s);
		CHECK(!a == !b && (!a || !strcmp(a, b)), "finite %ld differs", r);
		free(a); free(b); free(s.s);
	}
}

/* ---------------------------------------------------------------- all of it */

static void file(const char *path)
{
	FILE *f = fopen(path, "re");
	if (!f) { fprintf(stderr, "test-sample: %s: can't read\n", path); exit(2); }
	char *line = NULL;
	size_t cap = 0;
	ssize_t n;
	long lines = 0, before = quick;
	while ((n = getline(&line, &cap, f)) > 0) {
		if (line[n - 1] == '\n') line[n - 1] = 0;
		compare(line, path, ++lines);
		if (lines <= 8) {       /* and mutated */
			long q = quick;
			for (int m = 0; m < 200; m++) {
				char *l = strdup(line);
				if (!l) exit(2);
				mutate(&l);
				compare(l, "file mutated", lines * 1000L + m);
				compared--;
				free(l);
			}
			quick = q;
		}
	}
	printf("test-sample: %s: %ld lines, %ld with their strokes read directly\n", path, lines, quick - before);
	free(line);
	fclose(f);
}

int main(int argc, char **argv)
{
	numbers(300000);
	finiteness(100000);
	long before = quick, n = compared;
	for (int r = 0; r < 4000; r++) {
		struct str s = { 0 };
		sample(&s, r % 2);
		compare(s.s, "made", r);
		if (r % 2 == 0) {       /* a plain one is taken, and read directly */
			struct hw_sample x;
			struct hw_fast_strokes f;
			char err[128] = "";
			int ok = !hw_sample_parse(s.s, &x, err, sizeof err);
			CHECK(ok, "plain %d refused: %s", r, err);
			if (ok) hw_sample_free(&x);
			ok = hw_fast_strokes(s.s, s.n, &f);
			CHECK(ok, "plain %d not read directly", r);
			if (ok) hw_fast_strokes_free(&f);
		}
		for (int m = 0; m < 25; m++) {
			char *l = strdup(s.s);
			if (!l) exit(2);
			mutate(&l);
			compare(l, "mutated", r * 100L + m);
			free(l);
		}
		if (r < 200)
			for (size_t cut = 0; cut < s.n; cut++) {
				char c = s.s[cut];
				s.s[cut] = 0;
				compare(s.s, "cut", r * 10000L + (long)cut);
				s.s[cut] = c;
			}
		free(s.s);
	}
	printf("test-sample: %ld made-up, mutated and cut lines, %ld with their strokes read directly\n", compared - n, quick - before);
	CHECK(quick - before > (compared - n) / 20, "too few lines read directly");
	for (int i = 1; i < argc; i++) file(argv[i]);
	printf("test-sample: %ld lines compared, %ld failures\n", compared, fails);
	return fails != 0;
}
