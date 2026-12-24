// SPDX-License-Identifier: GPL-2.0-or-later
// glassine-handwriting: the handwriting recognizer (GlassineOS/handwriting spec 001).
// The contract, the files and the command line are in docs/recognizer.md; in short:
//
//   glassine-handwriting [-i IDLE_S] [--no-adapt]   serve: requests on stdin, replies on
//                                                   stdout, one line each (contract 1)
//   glassine-handwriting samples stats|list|erase|export FILE|import FILE
//   glassine-handwriting learning [on|off]
//   glassine-handwriting adapt [-f] [-l LANG] ...    one adaptation (idle and charging)
//   glassine-handwriting adaptation [show|revert] [-l LANG]
//   glassine-handwriting donation start LICENCE|add ID|list|samples|earlier|donor [new]|write FILE|erase|prompts
//   glassine-handwriting letters build [-f] [-r] [--progress] [-c CHAR]|status|show|marks|mark KIND CHAR ID...|samples CHAR
//                                                                  the letter model (spec 003)
//   glassine-handwriting font install [--nib DEG] [--random|--no-random]|auto|status|show|remove|export -n NAME DIR
//   glassine-handwriting font build [-n NAME] [--style S] [--nib DEG] [--random] FILE|widths   Autograph (spec 003)
//   glassine-handwriting read [-n N] [-l LANG] FILE  (host: read sample-format lines)
//   glassine-handwriting bench [-l LANG] FILE        (host: time per line, memory)
//
// Base models: /usr/share/glassine/handwriting/LANG/recognizer.ghm (or the directory in
// $GLASSINE_HANDWRITING_MODELS). The person's samples and adaptation:
// $XDG_DATA_HOME/glassine/handwriting (0700). No network, and nothing written is ever
// printed to stderr.
#include <errno.h>
#include <dirent.h>
#include <fcntl.h>
#include <math.h>
#include <poll.h>
#include <sched.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "hw/adapt.h"
#include "hw/calib.h"
#include "hw/gesture.h"
#include "hw/lines.h"
#include "hw/letters.h"
#include "hw/local.h"
#include "hw/aligner.h"
#include "hw/neaten.h"
#include "hw/recog.h"
#include "hw/size.h"
#include "hw/setword.h"
#include "hw/lookalike.h"
#include "hw/sample.h"
#include "hw/store.h"
#include "hw/chars.h"
#include "hw/words.h"
#include "hw/gen.h"
#include "hw/kit.h"

#define VERSION 1
#define MAX_LINE (4 << 20)      /* bytes of one request line */
#define MAX_BATCH 4096         /* lines answered together (a read drops older reads among them) */
#define MAX_SESSIONS 64
#define MAX_STROKES 4096
#define MAX_POINTS 100000
#define MAX_CANDS HW_READ_MAX
#define IDLE_DEFAULT 300
#define FIT_OK 0.6              /* a prompted alignment's score from which it passes the check */

/* ---------------------------------------------------------------- output */

struct buf { char *s; size_t len, cap; };

static void bput(struct buf *b, const char *s, size_t n)
{
	if (b->len + n + 1 > b->cap) {
		size_t c = (b->len + n + 1) * 2;
		char *x = realloc(b->s, c);
		if (!x) return;
		b->s = x; b->cap = c;
	}
	memcpy(b->s + b->len, s, n);
	b->len += n;
	b->s[b->len] = 0;
}

static void bstr(struct buf *b, const char *s) { bput(b, s, strlen(s)); }

static void bfmt(struct buf *b, const char *fmt, ...)
{
	char t[512];
	va_list ap;
	va_start(ap, fmt);
	int n = vsnprintf(t, sizeof t, fmt, ap);
	va_end(ap);
	if (n > 0) bput(b, t, (size_t)n < sizeof t ? (size_t)n : sizeof t - 1);
}

/* a text field: backslash, tab, newline, carriage return escaped */
static void besc(struct buf *b, const char *s)
{
	for (; *s; s++) {
		switch (*s) {
		case '\\': bput(b, "\\\\", 2); break;
		case '\t': bput(b, "\\t", 2); break;
		case '\n': bput(b, "\\n", 2); break;
		case '\r': bput(b, "\\r", 2); break;
		default: bput(b, s, 1);
		}
	}
}

static struct buf out;

static void flush_out(void)
{
	size_t done = 0;
	while (done < out.len) {
		ssize_t w = write(1, out.s + done, out.len - done);
		if (w < 0 && errno == EINTR) continue;
		if (w <= 0) exit(0);            /* the client is gone */
		done += (size_t)w;
	}
	out.len = 0;
}

static void reply(const char *fmt, ...)
{
	char t[1024];
	va_list ap;
	va_start(ap, fmt);
	int n = vsnprintf(t, sizeof t, fmt, ap);
	va_end(ap);
	bput(&out, t, (size_t)n < sizeof t ? (size_t)n : sizeof t - 1);
	bput(&out, "\n", 1);
}

/* ---------------------------------------------------------------- fields */

static int unescape(char *s)
{
	char *o = s;
	for (; *s; s++) {
		if (*s != '\\') { *o++ = *s; continue; }
		s++;
		if (*s == '\\') *o++ = '\\';
		else if (*s == 't') *o++ = '\t';
		else if (*s == 'n') *o++ = '\n';
		else if (*s == 'r') *o++ = '\r';
		else return -1;
	}
	*o = 0;
	return 0;
}

static int valid_name(const char *s, size_t max)
{
	size_t n = strlen(s);
	if (!n || n > max) return 0;
	for (; *s; s++)
		if (!((*s >= 'a' && *s <= 'z') || (*s >= 'A' && *s <= 'Z') || (*s >= '0' && *s <= '9') ||
		      *s == '.' || *s == '_' || *s == '-'))
			return 0;
	return 1;
}

static int valid_lang(const char *s)
{
	size_t n = strlen(s), i = 0;
	if (n < 2 || n > 35) return 0;
	while (s[i] >= 'a' && s[i] <= 'z') i++;
	if (i < 2 || i > 3) return 0;
	if (!s[i]) return 1;
	if (s[i] != '-' && s[i] != '_') return 0;
	for (i++; s[i]; i++)
		if (!((s[i] >= 'a' && s[i] <= 'z') || (s[i] >= 'A' && s[i] <= 'Z') || (s[i] >= '0' && s[i] <= '9') ||
		      s[i] == '-' || s[i] == '_'))
			return 0;
	return 1;
}

/* FIELD: the text-input-v3 purpose and hints. What the recognizer may do there. */
enum { FIELD_PRIVATE, FIELD_NOLEARN, FIELD_LEARN };

static int field_rule(const char *f, int *bad)
{
	*bad = 0;
	if (!*f || !strcmp(f, "-")) return FIELD_LEARN;          /* not a text field: an app's own ink */
	char t[256];
	if (strlen(f) >= sizeof t) { *bad = 1; return FIELD_PRIVATE; }
	strcpy(t, f);
	for (char *c = t; *c; c++) if (!((*c >= 'a' && *c <= 'z') || *c == '_' || *c == ',')) { *bad = 1; return FIELD_PRIVATE; }
	static const char *hints_ok[] = { "completion", "spellcheck", "auto_capitalization", "lowercase", "uppercase",
					  "titlecase", "latin", "multiline", NULL };
	int rule = FIELD_LEARN, first = 1;
	for (char *p = strtok(t, ","); p; p = strtok(NULL, ","), first = 0) {
		if (first) {
			if (!strcmp(p, "password") || !strcmp(p, "pin")) return FIELD_PRIVATE;
			if (!strcmp(p, "normal") || !strcmp(p, "alpha") || !strcmp(p, "name")) continue;
			if (!strcmp(p, "email") || !strcmp(p, "url")) {
				char v[64] = "";
				/* addresses are learned only when the keyboard's setting says so */
				const char *x = getenv("XDG_CONFIG_HOME"), *h = getenv("HOME");
				char path[4096];
				if (x && *x == '/') snprintf(path, sizeof path, "%s/glassine/predict.conf", x);
				else snprintf(path, sizeof path, "%s/.config/glassine/predict.conf", h ? h : "");
				FILE *c = fopen(path, "re");
				char line[256];
				while (c && fgets(line, sizeof line, c)) {
					char *s = line;
					while (*s == ' ') s++;
					if (strncmp(s, "addresses", 9)) continue;
					s += 9;
					while (*s == ' ') s++;
					if (*s++ != '=') continue;
					while (*s == ' ') s++;
					snprintf(v, sizeof v, "%.*s", (int)strcspn(s, " \t\r\n"), s);
				}
				if (c) fclose(c);
				if (strcmp(v, "learn")) rule = FIELD_NOLEARN;
				continue;
			}
			rule = FIELD_NOLEARN;    /* terminal, digits, number, phone, date, time, datetime, unknown */
			continue;
		}
		if (!strcmp(p, "sensitive_data") || !strcmp(p, "hidden_text")) return FIELD_PRIVATE;
		int known = 0;
		for (int i = 0; hints_ok[i]; i++) if (!strcmp(p, hints_ok[i])) known = 1;
		if (!known) rule = FIELD_NOLEARN;
	}
	return rule;
}

/* whether readings in FIELD may use the words: prose only (purpose normal, or not a text
 * field), no hint that isn't about prose, and the setting `words` not off */
static int words_field(const char *f)
{
	if (*f && strcmp(f, "-")) {
		char t[256];
		if (strlen(f) >= sizeof t) return 0;
		strcpy(t, f);
		static const char *hints_ok[] = { "completion", "spellcheck", "auto_capitalization", "lowercase",
						  "uppercase", "titlecase", "latin", "multiline", NULL };
		int first = 1;
		for (char *p = strtok(t, ","); p; p = strtok(NULL, ","), first = 0) {
			if (first) { if (strcmp(p, "normal")) return 0; continue; }
			int known = 0;
			for (int i = 0; hints_ok[i]; i++) if (!strcmp(p, hints_ok[i])) known = 1;
			if (!known) return 0;
		}
	}
	char v[32];
	return !hw_conf_get("words", v, sizeof v) || strcmp(v, "off");
}

/* whether readings in FIELD may use the character model: a prose field (as for the words),
 * or purpose alpha or name, no hint that isn't about prose, and the setting `chars` not off */
static int chars_field(const char *f)
{
	if (*f && strcmp(f, "-")) {
		char t[256];
		if (strlen(f) >= sizeof t) return 0;
		strcpy(t, f);
		static const char *hints_ok[] = { "completion", "spellcheck", "auto_capitalization", "lowercase",
						  "uppercase", "titlecase", "latin", "multiline", NULL };
		int first = 1;
		for (char *p = strtok(t, ","); p; p = strtok(NULL, ","), first = 0) {
			if (first) {
				if (strcmp(p, "normal") && strcmp(p, "alpha") && strcmp(p, "name")) return 0;
				continue;
			}
			int known = 0;
			for (int i = 0; hints_ok[i]; i++) if (!strcmp(p, hints_ok[i])) known = 1;
			if (!known) return 0;
		}
	}
	char v[32];
	return !hw_conf_get("chars", v, sizeof v) || strcmp(v, "off");
}

/* LANGS -> the first language with a model: the request's list, else the setting, else
 * the locale, else English */
static struct hw_lang *pick_own(const char *langs, int *bad)
{
	char t[256], conf[256];
	*bad = 0;
	if (!*langs || !strcmp(langs, "-")) {
		hw_default_langs(conf, sizeof conf);
		langs = conf;
	}
	if (strlen(langs) >= sizeof t) { *bad = 1; return NULL; }
	strcpy(t, langs);
	for (char *p = strtok(t, ", "); p; p = strtok(NULL, ", ")) {
		if (!valid_lang(p)) { *bad = 1; return NULL; }
		char l[36];
		snprintf(l, sizeof l, "%.*s", (int)strcspn(p, "-_"), p);   /* en-GB -> en */
		struct hw_lang *x = hw_lang_get(p);
		if (!x) x = hw_lang_get(l);
		if (x) return x;
	}
	return NULL;
}

/* a language with only a character model is *readable* with the base model INK when the ink
 * can write its letters: every letter of the character model is a character of the base
 * model (a German layer over an English-only model would score readings that can't have an
 * umlaut). A language the model can't write isn't a layer: it is left out as a language with no
 * model at all (docs/recognizer.md, Several languages) */
static int layer_readable(const char *lang, const struct hw_lang *ink)
{
	const struct hw_chars *ch = hw_chars_get(lang);
	return ch && ink && hw_chars_letters_covered(ch, ink->model.charset, ink->model.cfg.nclass - 1);
}

/* The languages a request reads with (docs/recognizer.md, Several languages): the base model
 * (pick_lang) and the layers, each a language whose character model (and words) can make the
 * reading: the base model's own language, and every listed language that has a character model
 * the base model can write (layer_readable) but no base model of its own. A language with a base
 * model that isn't the one in use is left out: one base model reads the ink. Where no listed
 * language has a base model, a language with only a character model reads with the base model of
 * the default languages, else English. A single layer is no choice. */
#define MAX_LAYERS 4
struct layers {
	int n;
	char name[MAX_LAYERS][36];
};

static struct hw_lang *pick_layers(const char *langs, struct layers *ly, int *bad)
{
	char t[256], conf[256], names[MAX_LAYERS + 4][36];
	int nn = 0;
	ly->n = 0;
	*bad = 0;
	struct hw_lang *ink = pick_own(langs, bad);
	if (*bad) return NULL;
	if (!*langs || !strcmp(langs, "-")) {
		hw_default_langs(conf, sizeof conf);
		langs = conf;
	}
	snprintf(t, sizeof t, "%s", langs);
	for (char *p = strtok(t, ", "); p && nn < MAX_LAYERS + 4; p = strtok(NULL, ", ")) {
		char l[36];
		if (!valid_lang(p)) continue;
		snprintf(l, sizeof l, "%.*s", (int)strcspn(p, "-_"), p);
		snprintf(names[nn++], 36, "%.35s", hw_chars_get(p) || hw_lang_get(p) ? p : l);
	}
	if (!ink) {
		/* only character models listed: the base model of the default languages, else English,
		 * and at least one of the listed languages is readable with it */
		hw_default_langs(conf, sizeof conf);
		snprintf(t, sizeof t, "%s", conf);
		for (char *p = strtok(t, ", "); p && !ink; p = strtok(NULL, ", ")) {
			char l[36];
			snprintf(l, sizeof l, "%.*s", (int)strcspn(p, "-_"), p);
			ink = hw_lang_get(p) ? hw_lang_get(p) : hw_lang_get(l);
		}
		if (!ink) ink = hw_lang_get("en");
		if (!ink) return NULL;
		int any = 0;
		for (int i = 0; i < nn; i++) any |= layer_readable(names[i], ink);
		if (!any) return NULL;
	}
	for (int i = 0; i < nn && ly->n < MAX_LAYERS; i++) {
		const char *nm = names[i];
		int own = hw_lang_get(nm) != NULL, same_ink = own && !strcmp(hw_lang_get(nm)->lang, ink->lang);
		if (own && !same_ink) continue;
		if (!own && !layer_readable(nm, ink)) continue;
		const char *use = own ? ink->lang : nm;
		int dup = 0;
		for (int k = 0; k < ly->n; k++) dup |= !strcmp(ly->name[k], use);
		if (!dup) snprintf(ly->name[ly->n++], 36, "%s", use);
	}
	if (!ly->n) snprintf(ly->name[ly->n++], 36, "%s", ink->lang);
	return ink;
}

/* The readable languages (docs/recognizer.md, Readable languages): each directory of the model
 * directory (a link to one counts) named as a language that a request listing only it reads: it has
 * a base model, or a character model the base model in use can write. Sorted. */
#define MAX_READABLE 64
static int cmp_lang(const void *a, const void *b) { return strcmp(a, b); }

static int readable_languages(char names[][36])
{
	DIR *d = opendir(hw_models_dir());
	int n = 0;
	if (!d) return 0;
	struct dirent *e;
	while (n < MAX_READABLE && (e = readdir(d))) {
		struct stat st;
		char p[4096];
		if (!valid_lang(e->d_name) || snprintf(p, sizeof p, "%s/%s", hw_models_dir(), e->d_name) >= (int)sizeof p ||
		    stat(p, &st) || !S_ISDIR(st.st_mode))
			continue;
		struct layers ly;
		int bad;
		if (pick_layers(e->d_name, &ly, &bad) && !bad) snprintf(names[n++], 36, "%s", e->d_name);
	}
	closedir(d);
	qsort(names, (size_t)n, 36, cmp_lang);
	return n;
}

static struct hw_lang *pick_lang(const char *langs, int *bad)
{
	struct layers ly;
	return pick_layers(langs, &ly, bad);
}

/* the language of a prompted sample no model reads (spec 002 FR-027): the first of LANGS
 * (the request's list, else the setting, else the locale) by its base name ("de-AT" -> "de"),
 * which is what the person wrote the prompt in. 0 when LANGS isn't a valid list */
static int unread_lang(const char *langs, char *out, size_t n)
{
	char t[256], conf[256];
	if (!*langs || !strcmp(langs, "-")) {
		hw_default_langs(conf, sizeof conf);
		langs = conf;
	}
	if (strlen(langs) >= sizeof t) return 0;
	strcpy(t, langs);
	char *p = strtok(t, ", ");
	if (!p || !valid_lang(p)) return 0;
	snprintf(out, n, "%.*s", (int)strcspn(p, "-_"), p);
	return 1;
}

/* ---------------------------------------------------------------- sessions */

struct session {
	char name[33];
	char langs[128];
	char field[256];
	int rule;
	struct hw_units units;
	char *before;
	struct hw_ink *ink;
	char **src;                     /* each stroke's POINTS as sent (neaten keeps what it doesn't move) */
	int *ids;
	size_t n, cap;
	int next_id;
	int width;                      /* numbers per point: 3, or 4 with pressure; 0 none yet */
	int pressure_all, tilt_all;
	struct hw_area area;            /* the writing area, when the client said (area) */
	int has_base;                   /* and its first guide line (area BASE) */
	double base;
	double prior;                   /* the typical small letter in its units (prior), 0 none */
	int words;                      /* readings use the words (a prose field, the setting on) */
	int chars;                      /* ... the character model (a prose, name or letters field, the setting on) */
	int lean;                       /* look-alike letters and digits: HW_LEAN_* of the field */
	char written[8], pair[17];      /* the marking its kept samples get (mark), "" none */
	/* the last reply's candidates, for a pick: text, where each came from */
	char *cand[MAX_CANDS];
	int cand_from[MAX_CANDS], ncand;
	char client[HW_CLIENT_MAX];     /* the client it was begun for (relay) */
	char layer[36];                 /* the language last read in (Several languages), "" none */
	int committed;                  /* ... and it leads by more than the margin: the choice stays with it */
};

static struct session sessions[MAX_SESSIONS];
static char client[HW_CLIENT_MAX] = "-";
/* hello … relay: one process serves several clients (the handwriting service); the client
 * request names the one the requests after it are for, and a session belongs to the
 * client it was begun for */
static int relay;

static struct session *find_session(const char *name)
{
	for (int i = 0; i < MAX_SESSIONS; i++) if (sessions[i].name[0] && !strcmp(sessions[i].name, name)) return &sessions[i];
	return NULL;
}

static void cands_clear(struct session *s)
{
	for (int i = 0; i < s->ncand; i++) free(s->cand[i]);
	s->ncand = 0;
}

static void session_clear(struct session *s)
{
	cands_clear(s);
	for (size_t i = 0; i < s->n; i++) { hw_ink_free(&s->ink[i]); free(s->src[i]); }
	s->n = 0;
	s->width = 0;
	s->pressure_all = 1;
	s->tilt_all = 1;
}

static void session_end(struct session *s)
{
	session_clear(s);
	free(s->ink); free(s->src); free(s->ids); free(s->before);
	memset(s, 0, sizeof *s);
}

/* UNITS: em, device, device:PER_MM or device:PER_MM:RATE */
static int parse_units(const char *u, struct hw_units *o)
{
	memset(o, 0, sizeof *o);
	if (!strcmp(u, "em")) { strcpy(o->xy, "em"); return 0; }
	if (strncmp(u, "device", 6)) return -1;
	strcpy(o->xy, "device");
	const char *p = u + 6;
	if (!*p) return 0;
	if (*p++ != ':') return -1;
	char *e;
	o->per_mm = strtod(p, &e);
	if (e == p || !isfinite(o->per_mm) || o->per_mm <= 0) return -1;
	if (!*e) return 0;
	if (*e++ != ':') return -1;
	p = e;
	o->rate = strtod(p, &e);
	if (e == p || *e || !isfinite(o->rate) || o->rate <= 0) return -1;
	return 0;
}

/* POINTS: x,y,t[,p[,tx,ty]] separated by spaces; t in milliseconds, tilt in degrees */
static int parse_points(char *s, struct hw_ink *k, int *width)
{
	memset(k, 0, sizeof *k);
	int w = 0;
	for (char *p = strtok(s, " "); p; p = strtok(NULL, " ")) {
		double v[6] = { 0, 0, 0, NAN, NAN, NAN };
		int n = 0;
		char *e = p;
		while (n < 6) {
			char *q = e;
			v[n] = strtod(q, &e);
			if (e == q || !isfinite(v[n])) { hw_ink_free(k); return -1; }
			n++;
			if (*e == ',') { e++; continue; }
			break;
		}
		if (*e || n < 3 || n == 5) { hw_ink_free(k); return -1; }
		if (!w) w = n;
		if (n != w) { hw_ink_free(k); return -1; }
		if (k->n >= MAX_POINTS || hw_ink_add_tilt(k, v[0], v[1], v[2] / 1000.0, v[3], v[4], v[5])) { hw_ink_free(k); return -1; }
	}
	if (!k->n) return -1;
	*width = w;
	return 0;
}

static int session_add(struct session *s, struct hw_ink *k, int width, char *src)
{
	if (s->n >= MAX_STROKES) return -1;
	if (s->n == s->cap) {
		size_t c = s->cap ? s->cap * 2 : 16;
		struct hw_ink *x = realloc(s->ink, c * sizeof *x);
		if (!x) return -1;
		s->ink = x;
		int *y = realloc(s->ids, c * sizeof *y);
		if (!y) return -1;
		s->ids = y;
		char **z = realloc(s->src, c * sizeof *z);
		if (!z) return -1;
		s->src = z;
		s->cap = c;
	}
	if (width < 4) s->pressure_all = 0;
	if (width != 6) s->tilt_all = 0;
	s->ink[s->n] = *k;
	s->src[s->n] = src;
	s->ids[s->n] = s->next_id++;
	s->n++;
	return s->ids[s->n - 1];
}

static void session_remove(struct session *s, size_t i)
{
	hw_ink_free(&s->ink[i]);
	free(s->src[i]);
	memmove(s->ink + i, s->ink + i + 1, (s->n - i - 1) * sizeof *s->ink);
	memmove(s->src + i, s->src + i + 1, (s->n - i - 1) * sizeof *s->src);
	memmove(s->ids + i, s->ids + i + 1, (s->n - i - 1) * sizeof *s->ids);
	s->n--;
	if (!s->n) s->layer[0] = s->committed = 0;       /* nothing left to read: no earlier choice */
}

static struct hw_stroke *strokes_of(const struct hw_ink *ink, size_t n, size_t **np)
{
	struct hw_stroke *st = calloc(n + 1, sizeof *st);
	*np = calloc(n + 1, sizeof **np);
	if (!st || !*np) { free(st); free(*np); return NULL; }
	for (size_t i = 0; i < n; i++) {
		st[i] = (struct hw_stroke){ ink[i].n, ink[i].x, ink[i].y, ink[i].t };
		(*np)[i] = ink[i].n;
	}
	return st;
}

/* ---------------------------------------------------------------- reading */

static double gesture_scale(const struct hw_stroke *st, size_t n, size_t g, const struct hw_units *u)
{
	size_t pts = 0;
	for (size_t i = 0; i < n; i++) if (i != g) pts += st[i].n;
	if (pts >= 10) {
		struct hw_stroke *o = malloc(n * sizeof *o);
		size_t m = 0;
		for (size_t i = 0; o && i < n; i++) if (i != g) o[m++] = st[i];
		double tilt, core = 0, mid, x0;
		int r = o ? hw_line_metrics(o, m, &tilt, &core, &mid, &x0) : -1;
		free(o);
		if (!r && core > 0) return core;
	}
	if (!strcmp(u->xy, "em")) return 0.45;
	if (u->per_mm > 0) return 3.0 * u->per_mm;
	return 0;
}

static void text_of(const unsigned *cp, int n, char *o, size_t max)
{
	size_t k = 0;
	for (int i = 0; i < n && k + 5 < max; i++) k += hw_utf8_encode(cp[i], o + k);
	o[k] = 0;
}

/* the session's size reference (FR-017) */
static void size_ref(const struct hw_lang *l, const struct session *s, struct hw_size_ref *ref)
{
	hw_size_ref_prior(l->lang, &s->units, &s->area, s->has_base ? s->base : NAN, s->prior, ref);
}

/* what a reading reads with: the field's words and character model (READ_FIELD), the
 * character model alone (READ_CHARS, read … chars) or nothing (READ_INK, read … raw); NULL
 * for the ink alone */
enum { READ_FIELD, READ_INK, READ_CHARS };
static struct hw_context *read_context(struct hw_lang *l, const struct session *s, int mode, struct hw_context *x)
{
	if (mode == READ_INK) return NULL;
	const char *lang = s->layer[0] ? s->layer : l->lang;
	const struct hw_words *w = s->words && mode == READ_FIELD ? hw_words_get(lang) : NULL;
	const struct hw_chars *ch = s->chars ? hw_chars_get(lang) : NULL;
	return hw_context_make(w, ch, s->before, x);
}

/* the language of the line (docs/recognizer.md, Several languages): each layer's character
 * model reads the ink; the best total (the ink's score with the character model's) wins, the
 * earlier listed on a tie. A language that leads every other by more than LANG_MARGIN is
 * committed to: it then stays unless another is better than it by more than the margin. Sets
 * s->layer and s->committed; returns 1 with the final reading in *out where that is the layer's. */
#define LANG_MARGIN 1.0
static double lang_margin(void)
{
	const char *e = getenv("GLASSINE_HANDWRITING_LANGMARGIN");     /* tuning and tests */
	char *end;
	double v = e ? strtod(e, &end) : LANG_MARGIN;
	return e && (end == e || isnan(v)) ? LANG_MARGIN : v;
}
static int choose_layer(struct hw_lang *l, struct session *s, const struct hw_run *r, int mode, int want,
			struct hw_reading *out)
{
	struct layers ly;
	int bad;
	if (!pick_layers(s->langs, &ly, &bad)) return 0;
	if (ly.n < 2) { snprintf(s->layer, sizeof s->layer, "%s", ly.name[0]); return 0; }
	static struct hw_reading rds[MAX_LAYERS];
	double sc[MAX_LAYERS];
	int best = -1, cur = -1;
	for (int i = 0; i < ly.n; i++) {
		sc[i] = -INFINITY;
		if (s->committed && !strcmp(ly.name[i], s->layer)) cur = i;
		const struct hw_chars *ch = hw_chars_get(ly.name[i]);
		if (!ch) continue;
		struct hw_context x;
		hw_context_make(NULL, ch, s->before, &x);
		if (hw_read_words(l, r, &x, want, &rds[i]) > 0) sc[i] = rds[i].best;
		if (best < 0 || sc[i] > sc[best]) best = i;
	}
	if (best < 0) return 0;
	const double margin = lang_margin();
	if (cur >= 0 && isfinite(sc[cur]) && sc[best] - sc[cur] <= margin) best = cur;
	else {
		double second = -INFINITY;
		for (int i = 0; i < ly.n; i++) if (i != best && sc[i] > second) second = sc[i];
		s->committed = sc[best] - second > margin;
	}
	snprintf(s->layer, sizeof s->layer, "%s", ly.name[best]);
	/* the layer's reading is the answer itself where it reads with no words (the search above is
	 * the one the final reading would make) */
	if (!isfinite(sc[best]) || !(mode == READ_CHARS || !s->words || !hw_words_get(ly.name[best]))) return 0;
	*out = rds[best];
	return 1;
}

/* candidates (and their alignment) for ink; appends "\tTEXT\tSCORE\tALIGN" per candidate */
static double fit_ok(void);
#define PICK_MIN 0.3            /* a pick the character model made: every character fits at least this */
/* words and guided are reserved: no reading has them any more (stored picks may) */
static const char *froms[] = { "ink", "beam", "words", "guided", "chars" };
#define NFROMS 5

/* Two digits without a line to sit on (FR-017): plain text of two glyphs in an area with no
 * guide line is read again with the line their lowest points give, and that run takes the
 * place of r where its text is a number. cp: the text when it is known (then no reading is
 * made), else NULL. A letter with a comma or an apostrophe keeps the run it has: their line
 * would be a wrong one. */
static int is_number(const unsigned *cp, size_t n)
{
	size_t d = 0;
	for (size_t i = 0; i < n; i++) {
		if (cp[i] >= '0' && cp[i] <= '9') d++;
		else if (cp[i] != ' ') return 0;
	}
	return d >= 2;
}
static void number_line(struct hw_lang *l, const struct session *s, const struct hw_stroke *st, size_t n, size_t *np,
			const struct hw_size_ref *ref, const unsigned *cp, size_t ncp, struct hw_run *r)
{
	if (s->lean != HW_LEAN_TEXT || ref->line > 0 || isfinite(ref->given_base) || (cp && !is_number(cp, ncp))) return;
	double y = hw_size_pair_line(st, n);
	if (!isfinite(y)) return;
	struct hw_size_ref on = *ref;
	on.given_base = y;
	struct hw_run q;
	if (hw_run_lines(l, st, n, &on, &q)) return;
	int take = q.rows > 0;
	if (take) {
		q.npoints = np;
		hw_lookalike_lean(l, &q, s->lean, hw_lean_keep());
		if (!cp) {
			struct hw_reading rd;
			struct hw_context x;
			take = hw_read_words(l, &q, read_context(l, s, READ_FIELD, &x), 1, &rd) >= 1 &&
			       is_number(rd.c[0].cp, (size_t)rd.c[0].len);
		}
	}
	if (!take) { hw_run_free(&q); return; }
	hw_run_free(r);
	*r = q;
}

static int candidates(struct hw_lang *l, struct session *s, int mode, int detail, int scores, int want, struct buf *b, int *ncand)
{
	const struct hw_ink *ink = s->ink;
	const int *ids = s->ids;
	size_t n = s->n;
	size_t *np;
	struct hw_stroke *st = strokes_of(ink, n, &np);
	if (!st) return -1;
	struct hw_run r;
	struct hw_size_ref ref;
	size_ref(l, s, &ref);
	int ret = hw_run_lines(l, st, n, &ref, &r);
	*ncand = 0;
	if (ret == 0 && r.rows > 0) {
		r.npoints = np;
		if (mode != READ_INK) {
			hw_lookalike_lean(l, &r, s->lean, hw_lean_keep());
			number_line(l, s, st, n, np, &ref, NULL, 0, &r);
		}
		struct hw_reading rd;
		struct hw_context x;
		if (!(mode != READ_INK && s->chars && choose_layer(l, s, &r, mode, want, &rd)))
			hw_read_words(l, &r, read_context(l, s, mode, &x), want, &rd);
		*ncand = rd.n;
		cands_clear(s);
		for (int c = 0; c < rd.n; c++) {
			char text[4 * HW_MAX_LABELS + 1];
			text_of(rd.c[c].cp, rd.c[c].len, text, sizeof text);
			if (c < MAX_CANDS && (s->cand[c] = strdup(text))) { s->cand_from[c] = rd.c[c].from; s->ncand = c + 1; }
			bput(b, "\t", 1);
			besc(b, text);
			bfmt(b, "\t%.3f\t", rd.c[c].score);
			struct hw_charspan *cs = NULL;
			long nc = hw_align(l, &r, rd.c[c].cp, (size_t)rd.c[c].len, &cs);
			for (long k = 0; k < nc; k++) {
				char *a = NULL;
				size_t al = 0, ac = 0;
				if (k) bstr(b, ";");
				hw_span_text(&r, &cs[k], ids, &a, &al, &ac);
				if (a) bstr(b, a);
				free(a);
			}
			if (detail) {
				/* where it came from, and whether a pick of it passes the check (confirm) */
				int f = rd.c[c].from, ok = 1;
				if (f == HW_FROM_CHARS) {
					double sum = 0, lo = 1;
					int m = 0;
					for (long k = 0; k < nc; k++)
						if (cs[k].fit >= 0 && rd.c[c].cp[k] != ' ') { sum += cs[k].fit; m++; if (cs[k].fit < lo) lo = cs[k].fit; }
					ok = m && sum / m >= fit_ok() && lo >= PICK_MIN;
				}
				bfmt(b, "\t%s\t%s", f >= 0 && f < NFROMS ? froms[f] : "ink", ok ? "ok" : "check");
			}
			if (scores) {
				/* the character model's score of the text, in the language layer the line was read in */
				struct hw_context cx;
				double cs_ = hw_context_chars_score(read_context(l, s, mode, &cx), rd.c[c].cp, rd.c[c].len);
				if (cs_ == -HUGE_VAL) bstr(b, "\t-");
				else bfmt(b, "\t%.3f", cs_);
			}
			free(cs);
		}
	}
	hw_run_free(&r);
	free(st); free(np);
	if (ret >= 0 && scores) {
		/* LANG: the language of the line */
		const char *lg = s->layer[0] ? s->layer : l->lang;
		bfmt(b, "\t%s", lg && lg[0] ? lg : "-");
	}
	return ret < 0 ? -1 : 0;
}

/* the characters of the best reading of the other strokes that the covered strokes make
 * ("A-B"), or for a caret the position before which it inserts ("@K") */
static void gesture_chars(struct hw_lang *l, const struct session *s, size_t g, const struct hw_gesture *ge, int mode,
			  struct buf *b)
{
	size_t n = 0, *np;
	struct hw_ink *ink = malloc(s->n * sizeof *ink);
	int *map = malloc(s->n * sizeof *map);
	if (!ink || !map) { free(ink); free(map); bstr(b, "-"); return; }
	for (size_t i = 0; i < s->n; i++) if (i != g) { ink[n] = s->ink[i]; map[n] = (int)i; n++; }
	struct hw_stroke *st = n ? strokes_of(ink, n, &np) : NULL;
	struct hw_run r;
	int done = 0;
	struct hw_size_ref ref;
	size_ref(l, s, &ref);
	if (st && !hw_run_lines_plain(l, st, n, &ref, &r) && r.rows > 0) {
		r.npoints = np;
		struct hw_reading rd;
		struct hw_charspan *cs = NULL;
		struct hw_context x;
		if (hw_read_words(l, &r, read_context(l, s, mode, &x), 1, &rd) == 1) {
			long nc = hw_align(l, &r, rd.c[0].cp, (size_t)rd.c[0].len, &cs);
			long lo = -1, hi = -1, before = 0;
			for (long k = 0; k < nc; k++) {
				int *ss = hw_span_strokes(&r, cs, (size_t)nc, (size_t)k);
				int hit = 0, all = ss && ss[0] >= 0;
				for (int *p = ss; p && *p >= 0; p++) {
					int cov = 0;
					for (int j = 0; j < ge->ncovers; j++) if (ge->covers[j] == map[*p]) cov = 1;
					hit |= cov;
					all &= cov;
				}
				free(ss);
				if (hit && rd.c[0].cp[k] != ' ') { if (lo < 0) lo = k; hi = k; }
				if (all) before = k + 1;
			}
			if (ge->kind == HW_GESTURE_CARET) { bfmt(b, "@%ld", before); done = 1; }
			else if (lo >= 0) { bfmt(b, "%ld-%ld", lo, hi); done = 1; }
		}
		free(cs);
		hw_run_free(&r);
	}
	if (st) { free(st); free(np); }
	free(ink); free(map);
	if (!done) bstr(b, ge->kind == HW_GESTURE_CARET ? "@0" : "-");
}

/* writing (contract 1.11): the newest stroke is read as writing, never as a gesture */
static void do_read(const char *id, struct session *s, int want, int mode, int detail, int writing, int scores)
{
	int bad;
	if (!s->n) { reply("read\t%s\tempty", id); return; }
	struct hw_lang *l = pick_lang(s->langs, &bad);
	if (!l) { reply("error\t%s\tno-model", id); return; }
	struct buf b = { 0 };
	/* a gesture first: the newest stroke */
	size_t *np;
	struct hw_stroke *st = strokes_of(s->ink, s->n, &np);
	if (!st) { reply("error\t%s\tmemory", id); return; }
	struct hw_gesture *ge = malloc(sizeof *ge);
	size_t g = s->n - 1;
	if (ge && !writing && hw_gesture(st, s->n, g, gesture_scale(st, s->n, g, &s->units), ge)) {
		bfmt(&b, "read\t%s\tgesture\t%s\t%d\t%.6g,%.6g,%.6g,%.6g\t", id, hw_gesture_name(ge->kind), s->ids[g],
		     ge->bbox[0], ge->bbox[1], ge->bbox[2], ge->bbox[3]);
		for (int j = 0; j < ge->ncovers; j++) bfmt(&b, "%s%d", j ? "," : "", s->ids[ge->covers[j]]);
		if (!ge->ncovers) bstr(&b, "-");
		bstr(&b, "\t");
		gesture_chars(l, s, g, ge, mode, &b);
		session_remove(s, g);       /* a gesture is not ink to read */
		bstr(&out, b.s);
		bput(&out, "\n", 1);
		free(b.s); free(ge); free(st); free(np);
		return;
	}
	free(ge); free(st); free(np);
	struct buf c = { 0 };
	int nc;
	if (candidates(l, s, mode, detail, scores, want, &c, &nc)) { reply("error\t%s\tmemory", id); free(c.s); return; }
	bfmt(&b, "read\t%s\ttext\t%d", id, nc);
	if (c.s) bstr(&b, c.s);
	bstr(&out, b.s);
	bput(&out, "\n", 1);
	free(b.s); free(c.s);
}

static void do_align(const char *id, struct session *s, const char *prompt)
{
	int bad;
	struct hw_lang *l = pick_lang(s->langs, &bad);
	if (!l) { reply("error\t%s\tno-model", id); return; }
	unsigned cp[HW_MAX_LABELS];
	size_t n = hw_utf8_decode(prompt, cp, HW_MAX_LABELS);
	if (!n || n > HW_MAX_LABELS) { reply("error\t%s\tbad-prompt", id); return; }
	if (!s->n) { reply("align\t%s\tshort", id); return; }
	size_t *np;
	struct hw_stroke *st = strokes_of(s->ink, s->n, &np);
	struct hw_run r;
	struct hw_size_ref ref;
	size_ref(l, s, &ref);
	if (!st || hw_run_lines(l, st, s->n, &ref, &r) || r.rows <= 0) { free(st); free(np); reply("align\t%s\tshort", id); return; }
	r.npoints = np;
	struct hw_charspan *cs;
	long nc = hw_align(l, &r, cp, n, &cs);
	if (nc < 0) { reply("align\t%s\tshort", id); hw_run_free(&r); free(st); free(np); return; }
	double sum = 0;
	int m = 0;
	for (long k = 0; k < nc; k++) if (cs[k].fit >= 0 && cp[k] != ' ') { sum += cs[k].fit; m++; }
	struct buf b = { 0 };
	bfmt(&b, "align\t%s\t%.2f\t%ld", id, m ? sum / m : 0.0, nc);
	for (long k = 0; k < nc; k++) {
		if (cs[k].fit < 0 || cp[k] == ' ') bstr(&b, "\t-\t");
		else bfmt(&b, "\t%.2f\t", cs[k].fit);
		char *a = NULL;
		size_t al = 0, ac = 0;
		hw_span_text(&r, &cs[k], s->ids, &a, &al, &ac);
		if (a) bstr(&b, a);
		free(a);
	}
	bstr(&out, b.s);
	bput(&out, "\n", 1);
	free(b.s); free(cs);
	hw_run_free(&r);
	free(st); free(np);
}

/* the sample as a line: its strokes' times start at 0 for each sample; to the microsecond, below
 * any pen's clock, so a far origin leaves no rounding noise. smp's spans are set */
static char *sample_line(struct hw_sample *smp, const struct session *s)
{
	double t0 = INFINITY;
	struct hw_ink *ink = calloc(s->n + 1, sizeof *ink);
	for (size_t i = 0; i < s->n; i++) for (size_t k = 0; k < s->ink[i].n; k++) if (s->ink[i].t[k] < t0) t0 = s->ink[i].t[k];
	for (size_t i = 0; ink && i < s->n; i++) {
		ink[i] = s->ink[i];
		ink[i].t = malloc((s->ink[i].n + 1) * sizeof *ink[i].t);
		for (size_t k = 0; ink[i].t && k < s->ink[i].n; k++) ink[i].t[k] = round((s->ink[i].t[k] - t0) * 1e6) / 1e6;
	}
	smp->strokes = ink;
	int ok = ink != NULL;
	for (size_t i = 0; ok && i < s->n; i++) ok = ink[i].t != NULL;
	char *line = smp->spans && ok ? hw_sample_format(smp) : NULL;
	for (size_t i = 0; ink && i < s->n; i++) free(ink[i].t);
	free(ink);
	return line;
}

/* the language a sample of this session carries: the language chosen for the line (the last
 * read's layer; a list of one language is that language, a hint). A language with no base model
 * of its own (only a character model) is a layer of another's base model: a sample of it is
 * the unchecked kind (make_sample_unread), never the base model's language. Returns 1 with
 * *own = 1 when the base model's own language (the checked kind), 0 when a layer */
static int chosen_lang(const struct session *s, const struct hw_lang *l, char *out, size_t n, int *own)
{
	struct layers ly;
	int bad;
	if (!pick_layers(s->langs, &ly, &bad)) return 0;
	const char *use = ly.name[0];
	if (ly.n > 1 && s->layer[0])
		for (int i = 0; i < ly.n; i++) if (!strcmp(ly.name[i], s->layer)) use = ly.name[i];
	snprintf(out, n, "%s", use);
	*own = !strcmp(use, l->lang);
	return 1;
}

/* a sample of a language with no base model of its own (no model reads it, or only a layer's
 * character model does): nothing checks what was written against the text, so it is kept as
 * written, tagged with its language, its spans `inferred` as a whole (no strokes assigned to any
 * character) and no reading; SOURCE is its source (prompted, confirmed or corrected) */
static char *make_sample_unread(const char *lang, const char *source, const struct session *s, const char *text,
				int *reason)
{
	unsigned cp[HW_MAX_LABELS];
	size_t n = hw_utf8_decode(text, cp, HW_MAX_LABELS);
	*reason = 0;
	if (!n || n > HW_MAX_LABELS) { *reason = 1; return NULL; }
	struct hw_sample smp = { 0 };
	smp.text = (char *)text;
	snprintf(smp.lang, sizeof smp.lang, "%s", lang);
	snprintf(smp.source, sizeof smp.source, "%s", source);
	strcpy(smp.spans_source, "inferred");
	smp.units = s->units;
	smp.nstrokes = s->n;
	smp.pressure = s->pressure_all;
	smp.tilt = s->tilt_all;
	smp.area = s->area;
	strcpy(smp.written, s->written);
	strcpy(smp.pair, s->pair);
	smp.spans = calloc(n + 1, sizeof *smp.spans);
	smp.nspans = n;
	char *line = sample_line(&smp, s);
	free(smp.spans);
	if (!line) *reason = 2;
	return line;
}

/* the session's ink and text as a sample (spans from the alignment). Prompted writing
 * (the text was shown before it was written): spans exact when the alignment fits, and
 * the reading at the time of writing beside it; *exact says which. */
/* the check's threshold; $GLASSINE_HANDWRITING_FIT_OK replaces it (tests, with a model whose
 * fits are noise) */
static double fit_ok(void)
{
	const char *e = getenv("GLASSINE_HANDWRITING_FIT_OK");
	char *end;
	double v = e ? strtod(e, &end) : FIT_OK;
	return e && (end == e || !isfinite(v)) ? FIT_OK : v;
}

/* keep: the person kept the sample although the alignment failed the check (its spans are
 * then inferred); without it such a sample isn't made (*reason 3, *fit its score) */
/* gate: a pick the ink alone didn't read (a word from the list, proposed one edit from a
 * reading, or found with the words guiding the search) is kept only when its alignment passes the check and no character fits below
 * PICK_MIN; failing, no sample (*reason 3). pick_rank > 0: the candidate picked (1 = the
 * first) and where it came from. */
static char *make_sample(struct hw_lang *l, const struct session *s, const char *text, const char *source, int prompted,
			 int keep, int gate, int pick_rank, const char *pick_from, int *exact, double *fit, int *reason)
{
	unsigned cp[HW_MAX_LABELS];
	size_t n = hw_utf8_decode(text, cp, HW_MAX_LABELS);
	*reason = 0;
	*exact = 0;
	if (!n || n > HW_MAX_LABELS) { *reason = 1; return NULL; }
	size_t *np;
	struct hw_stroke *st = strokes_of(s->ink, s->n, &np);
	struct hw_run r;
	struct hw_size_ref ref;
	size_ref(l, s, &ref);
	if (!st || hw_run_lines(l, st, s->n, &ref, &r) || r.rows <= 0) { free(st); free(np); *reason = 2; return NULL; }
	r.npoints = np;
	number_line(l, s, st, s->n, np, &ref, cp, n, &r);
	struct hw_charspan *cs;
	long nc = hw_align(l, &r, cp, n, &cs);
	char *line = NULL;
	if (nc < 0) { *reason = 2; goto out; }
	struct hw_sample smp = { 0 };
	smp.text = (char *)text;
	snprintf(smp.lang, sizeof smp.lang, "%s", l->lang);
	snprintf(smp.source, sizeof smp.source, "%s", source);
	if (prompted) {
		double sum = 0;
		int m = 0;
		for (long k = 0; k < nc; k++) if (cs[k].fit >= 0 && cp[k] != ' ') { sum += cs[k].fit; m++; }
		*fit = m ? sum / m : 0;
		*exact = m && *fit >= fit_ok();
		if (!*exact && !keep) { *reason = 3; free(cs); goto out; }
	} else if (gate) {
		double sum = 0, lo = 1;
		int m = 0;
		for (long k = 0; k < nc; k++)
			if (cs[k].fit >= 0 && cp[k] != ' ') { sum += cs[k].fit; m++; if (cs[k].fit < lo) lo = cs[k].fit; }
		*fit = m ? sum / m : 0;
		if (!m || *fit < fit_ok() || lo < PICK_MIN) { *reason = 3; free(cs); goto out; }
	}
	strcpy(smp.spans_source, *exact ? "exact" : "inferred");
	smp.units = s->units;
	smp.strokes = s->ink;
	smp.nstrokes = s->n;
	smp.pressure = s->pressure_all;
	smp.tilt = s->tilt_all;
	smp.area = s->area;
	strcpy(smp.written, s->written);
	strcpy(smp.pair, s->pair);
	smp.pick_rank = pick_rank;
	snprintf(smp.pick_from, sizeof smp.pick_from, "%s", pick_rank > 0 ? pick_from : "");
	struct hw_reading rd = { 0 };
	char texts[3][4 * HW_MAX_LABELS + 1];
	if (prompted) {
		hw_read(l, &r, 3, &rd);
		/* best first; an impossible candidate (no finite score) ends the list */
		for (int c = 0; c < rd.n && c < 3 && isfinite(rd.c[c].score); c++) {
			text_of(rd.c[c].cp, rd.c[c].len, texts[c], sizeof texts[c]);
			smp.reading.text[c] = texts[c];
			smp.reading.score[c] = round(rd.c[c].score * 1000) / 1000;
			smp.reading.n = c + 1;
		}
	}
	smp.spans = calloc((size_t)nc + 1, sizeof *smp.spans);
	smp.nspans = (size_t)nc;
	for (long k = 0; smp.spans && k < nc; k++) smp.spans[k] = cp[k] == ' ' ? NULL : hw_span_strokes(&r, cs, (size_t)nc, (size_t)k);
	/* the alignment follows the order of writing, so a dot or a bar made after later letters
	 * lands on the letter written last before it; put it where its ink lies (the letter
	 * model's rules, hw_letters_place), so the stored spans don't depend on the order */
	int whole = smp.spans != NULL;
	for (long k = 0; whole && k < nc; k++) if (cp[k] != ' ' && !smp.spans[k]) whole = 0;
	if (whole) hw_letters_place(s->ink, s->n, s->area.set ? s->area.line : 0, cp, (size_t)nc, smp.spans);
	line = sample_line(&smp, s);
	for (long k = 0; smp.spans && k < nc; k++) free(smp.spans[k]);
	free(smp.spans);
	free(cs);
out:
	hw_run_free(&r);
	free(st); free(np);
	return line;
}

/* the look-alikes of a pick or a correction (docs/recognizer.md, Look-alikes): where the text
 * confirmed has the length of the session's first reading and differs from it in one or two
 * characters, each a letter for a digit or a digit for a letter, those (read, chosen) pairs */
static int pick_lookalikes(const struct session *s, const char *text, unsigned (*out)[2])
{
	if (!s->ncand || !s->cand[0] || !strcmp(s->cand[0], text)) return 0;
	unsigned a[HW_MAX_LABELS], b[HW_MAX_LABELS];
	size_t na = hw_utf8_decode(s->cand[0], a, HW_MAX_LABELS), nb = hw_utf8_decode(text, b, HW_MAX_LABELS);
	if (!na || na != nb || na > HW_MAX_LABELS) return 0;
	int n = 0;
	for (size_t i = 0; i < na; i++) {
		if (a[i] == b[i]) continue;
		int da = a[i] >= '0' && a[i] <= '9', db = b[i] >= '0' && b[i] <= '9';
		if (n == 2 || da == db || !hw_is_letter(da ? b[i] : a[i])) return 0;
		out[n][0] = a[i]; out[n][1] = b[i]; n++;
	}
	return n;
}

static void do_confirm(const char *id, struct session *s, const char *source, const char *text, int keep)
{
	const char *src = !strcmp(source, "picked") || !strcmp(source, "confirmed") ? "confirmed" :
			  !strcmp(source, "corrected") ? "corrected" : !strcmp(source, "prompted") ? "prompted" : NULL;
	if (!src) { reply("error\t%s\tbad-source", id); return; }
	if (s->rule != FIELD_LEARN) { reply("confirm\t%s\tskip\tfield", id); return; }
	if (!hw_learning_on()) { reply("confirm\t%s\tskip\tlearning", id); return; }
	if (!s->n || !*text) { reply("confirm\t%s\tskip\tempty", id); return; }
	int bad, why;
	struct hw_lang *l = pick_lang(s->langs, &bad);
	char ulang[36] = "";
	int own = 1, prompted_src = !strcmp(src, "prompted");
	if (l) { if (!chosen_lang(s, l, ulang, sizeof ulang, &own)) own = 1; }
	else if (!bad && !unread_lang(s->langs, ulang, sizeof ulang)) ulang[0] = 0;
	if (!l || !own) {
		/* no model reads the language, or the line's language is a layer (a character model, no
		 * base model of its own, that the base model can write): the sample is kept as written
		 * under that language, never as the base model's. Where no model reads the language at
		 * all only a prompted sample is kept: what was picked or corrected can't be checked */
		if (bad || !*ulang || (!l && strcmp(src, "prompted"))) { reply("confirm\t%s\tskip\tno-model", id); return; }
		char *line = make_sample_unread(ulang, src, s, text, &why);
		if (!line) { reply("confirm\t%s\tskip\t%s", id, why == 1 ? "empty" : "short"); return; }
		struct hw_meta m = { 0 };
		snprintf(m.client, sizeof m.client, "%s", client);
		m.time = (long long)time(NULL);
		snprintf(m.source, sizeof m.source, "%s", src);
		snprintf(m.lang, sizeof m.lang, "%s", ulang);
		char sid[17];
		hw_sample_id(line, sid);
		int r = hw_samples_add(line, &m);
		free(line);
		if (r < 0) reply("error\t%s\tstore", id);
		else if (prompted_src) reply("confirm\t%s\tok\t%s\tinferred", id, sid);
		else reply("confirm\t%s\tok\t%s", id, sid);
		return;
	}
	int prompted = !strcmp(src, "prompted"), exact;
	/* a pick: which candidate of the last reading it was */
	int rank = 0, from = -1;
	if (!strcmp(src, "confirmed"))
		for (int i = 0; i < s->ncand && !rank; i++) if (!strcmp(s->cand[i], text)) { rank = i + 1; from = s->cand_from[i]; }
	int gate = from == HW_FROM_CHARS;
	double fit = 0;
	char *line = make_sample(l, s, text, src, prompted, keep && !gate, gate, rank,
				 from >= 0 && from < NFROMS ? froms[from] : "", &exact, &fit, &why);
	unsigned looks[2][2];
	int nlooks = prompted ? 0 : pick_lookalikes(s, text, looks);
	/* the person's choice counts for their look-alikes also when the pick makes no sample */
	if (!line && why == 3) {
		if (nlooks) hw_lookalikes_add(NULL, client, (const unsigned (*)[2])looks, nlooks);
		reply("confirm\t%s\tskip\tfit\t%.2f", id, fit);
		return;
	}
	if (!line) { reply("confirm\t%s\tskip\t%s", id, why == 1 ? "empty" : "short"); return; }
	struct hw_meta m = { 0 };
	snprintf(m.client, sizeof m.client, "%s", client);
	m.time = (long long)time(NULL);
	snprintf(m.source, sizeof m.source, "%s", src);
	snprintf(m.lang, sizeof m.lang, "%s", l->lang);
	char sid[17];
	hw_sample_id(line, sid);
	int r = hw_samples_add(line, &m);
	free(line);
	if (r >= 0 && nlooks) hw_lookalikes_add(sid, client, (const unsigned (*)[2])looks, nlooks);
	if (r < 0) reply("error\t%s\tstore", id);
	else if (prompted) reply("confirm\t%s\tok\t%s\t%s", id, sid, exact ? "exact" : "inferred");
	else reply("confirm\t%s\tok\t%s", id, sid);
}

static int reader_granted(void)
{
	char v[1024];
	if (!hw_conf_get("readers", v, sizeof v)) return 0;
	for (char *p = strtok(v, ", "); p; p = strtok(NULL, ", ")) if (!strcmp(p, client)) return 1;
	return 0;
}

/* samples ID [all]: ids; list ID [all]: per sample its id, time, source, language, text
 * and first reading, from the index (no strokes read) */
static void do_samples(const char *id, const char *which, int full)
{
	const char *verb = full ? "list" : "samples";
	if (!strcmp(client, "-")) { reply("error\t%s\tno-client", id); return; }
	int all = !strcmp(which, "all");
	if (*which && !all) { reply("error\t%s\tbad-line", id); return; }
	if (all && !reader_granted()) { reply("error\t%s\tdenied", id); return; }
	const struct hw_index_entry *es;
	size_t n;
	if (hw_samples_index(&es, &n)) { reply("error\t%s\tstore", id); return; }
	size_t k = 0;
	for (size_t i = 0; i < n; i++) if (all || !strcmp(es[i].meta.client, client)) k++;
	bfmt(&out, "%s\t%s\t%zu", verb, id, k);
	for (size_t i = 0; i < n; i++) {
		if (!all && strcmp(es[i].meta.client, client)) continue;
		bfmt(&out, "\t%s", es[i].meta.id);
		if (!full) continue;
		bfmt(&out, "\t%lld\t%s\t%s\t", es[i].meta.time, es[i].meta.source, es[i].meta.lang);
		besc(&out, es[i].text);
		bput(&out, "\t", 1);
		besc(&out, es[i].read);
	}
	bput(&out, "\n", 1);
}

/* the client's (or with all, everyone's) samples with a marking or a pair link */
static void do_marked(const char *id, const char *which)
{
	if (!strcmp(client, "-")) { reply("error\t%s\tno-client", id); return; }
	int all = !strcmp(which, "all");
	if (*which && !all) { reply("error\t%s\tbad-line", id); return; }
	if (all && !reader_granted()) { reply("error\t%s\tdenied", id); return; }
	const struct hw_index_entry *es;
	size_t n;
	if (hw_samples_index(&es, &n)) { reply("error\t%s\tstore", id); return; }
	size_t k = 0;
#define MARKED(e) (((e).written[0] || (e).pair[0]) && (all || !strcmp((e).meta.client, client)))
	for (size_t i = 0; i < n; i++) k += MARKED(es[i]);
	bfmt(&out, "marked\t%s\t%zu", id, k);
	for (size_t i = 0; i < n; i++)
		if (MARKED(es[i])) bfmt(&out, "\t%s\t%s\t%s", es[i].meta.id, es[i].written[0] ? es[i].written : "-",
				       es[i].pair[0] ? es[i].pair : "-");
#undef MARKED
	bput(&out, "\n", 1);
}

static int span_arg(const char *a, int *v)
{
	if (!strcmp(a, "-")) { *v = -1; return 0; }
	char *e;
	long x = strtol(a, &e, 10);
	if (e == a || *e || x < 0 || x > 100000) return -1;
	*v = (int)x;
	return 0;
}

/* prefer ID CHOSEN OTHER [CHOSEN_CHAR OTHER_CHAR] */
static void do_prefer(const char *id, char **f, int n)
{
	if (!strcmp(client, "-")) { reply("error\t%s\tno-client", id); return; }
	struct hw_pref p = { .cspan = -1, .ospan = -1 };
	if (!valid_name(f[2], 16) || !valid_name(f[3], 16) || strlen(f[2]) != 16 || strlen(f[3]) != 16) {
		reply("error\t%s\tunknown-sample", id); return;
	}
	strcpy(p.chosen, f[2]);
	strcpy(p.other, f[3]);
	if (n == 6 && (span_arg(f[4], &p.cspan) || span_arg(f[5], &p.ospan))) { reply("error\t%s\tbad-char", id); return; }
	int r = hw_prefer(&p, reader_granted() ? NULL : client);
	if (r == -2) reply("error\t%s\tdenied", id);
	else if (r == -3) reply("error\t%s\tunknown-sample", id);
	else if (r == -4) reply("error\t%s\tbad-char", id);
	else if (r) reply("error\t%s\tstore", id);
	else reply("prefer\t%s\tok", id);
}

static void do_preferences(const char *id, const char *which)
{
	if (!strcmp(client, "-")) { reply("error\t%s\tno-client", id); return; }
	int all = !strcmp(which, "all");
	if (*which && !all) { reply("error\t%s\tbad-line", id); return; }
	if (all && !reader_granted()) { reply("error\t%s\tdenied", id); return; }
	struct hw_pref *ps;
	size_t n;
	if (hw_prefs(&ps, &n, all ? NULL : client)) { reply("error\t%s\tstore", id); return; }
	bfmt(&out, "preferences\t%s\t%zu", id, n);
	for (size_t i = 0; i < n; i++) {
		bfmt(&out, "\t%s\t%s\t", ps[i].chosen, ps[i].other);
		if (ps[i].cspan >= 0) bfmt(&out, "%d", ps[i].cspan); else bput(&out, "-", 1);
		bput(&out, "\t", 1);
		if (ps[i].ospan >= 0) bfmt(&out, "%d", ps[i].ospan); else bput(&out, "-", 1);
	}
	bput(&out, "\n", 1);
	free(ps);
}

static void do_languages(const char *id)
{
	char names[MAX_READABLE][36];
	int n = readable_languages(names);
	bfmt(&out, "languages\t%s\t%d", id, n);
	for (int i = 0; i < n; i++) bfmt(&out, "\t%s", names[i]);
	bput(&out, "\n", 1);
}

static void do_sample(const char *id, const char *sid)
{
	if (!strcmp(client, "-")) { reply("error\t%s\tno-client", id); return; }
	struct hw_meta m;
	int err;
	char *line = valid_name(sid, 16) ? hw_samples_line(sid, &m, &err) : (err = 0, NULL);
	if (!line) { reply("error\t%s\t%s", id, err ? "store" : "unknown-sample"); return; }
	if (strcmp(m.client, client) && !reader_granted()) reply("error\t%s\tdenied", id);
	else {
		bfmt(&out, "sample\t%s\t", id);
		besc(&out, line);
		bput(&out, "\n", 1);
	}
	free(line);
}

/* whether text is one of the prompts shipped for the language: a line of LANG/prompts.txt
 * (the base model's) or of a .txt file in LANG/prompts/ (the samples app's sets). The lines
 * are read once per language and again when the files change. */
struct prompt_set {
	char lang[36];
	struct stat a, b;               /* prompts.txt and prompts/ as read */
	char **line;
	size_t n, cap;
};

static int cmp_str(const void *a, const void *b)
{
	return strcmp(*(char *const *)a, *(char *const *)b);
}

static void prompts_read(struct prompt_set *ps, const char *path)
{
	FILE *f = fopen(path, "re");
	char line[2048];
	while (f && fgets(line, sizeof line, f)) {
		line[strcspn(line, "\r\n")] = 0;
		if (!*line) continue;
		if (ps->n == ps->cap) {
			size_t c = ps->cap ? ps->cap * 2 : 256;
			char **x = realloc(ps->line, c * sizeof *x);
			if (!x) break;
			ps->line = x; ps->cap = c;
		}
		if (!(ps->line[ps->n] = strdup(line))) break;
		ps->n++;
	}
	if (f) fclose(f);
}

static int shipped_prompt_of(const char *lang, const char *text)
{
	static struct prompt_set sets[4];
	static int next;
	char d[4200], pa[4400], pb[4400];
	snprintf(d, sizeof d, "%s/%s", hw_models_dir(), lang);
	snprintf(pa, sizeof pa, "%s/prompts.txt", d);
	snprintf(pb, sizeof pb, "%s/prompts", d);
	struct stat a, b;
	if (stat(pa, &a)) memset(&a, 0, sizeof a);
	if (stat(pb, &b)) memset(&b, 0, sizeof b);
	struct prompt_set *ps = NULL;
	for (int i = 0; i < 4 && !ps; i++) if (!strcmp(sets[i].lang, lang)) ps = &sets[i];
	int fresh = ps && a.st_mtim.tv_sec == ps->a.st_mtim.tv_sec && a.st_mtim.tv_nsec == ps->a.st_mtim.tv_nsec &&
		    a.st_ino == ps->a.st_ino && b.st_mtim.tv_sec == ps->b.st_mtim.tv_sec &&
		    b.st_mtim.tv_nsec == ps->b.st_mtim.tv_nsec && b.st_ino == ps->b.st_ino;
	if (!fresh) {
		if (!ps) { ps = &sets[next]; next = (next + 1) % 4; }
		for (size_t i = 0; i < ps->n; i++) free(ps->line[i]);
		free(ps->line);
		memset(ps, 0, sizeof *ps);
		snprintf(ps->lang, sizeof ps->lang, "%s", lang);
		ps->a = a; ps->b = b;
		prompts_read(ps, pa);
		DIR *dir = opendir(pb);
		if (dir) {
			struct dirent *e;
			while ((e = readdir(dir))) {
				size_t n = strlen(e->d_name);
				if (n < 5 || strcmp(e->d_name + n - 4, ".txt")) continue;
				char q[4700];
				snprintf(q, sizeof q, "%s/%s", pb, e->d_name);
				prompts_read(ps, q);
			}
			closedir(dir);
		}
		if (ps->n) qsort(ps->line, ps->n, sizeof *ps->line, cmp_str);
	}
	return *text && ps->n && bsearch(&text, ps->line, ps->n, sizeof *ps->line, cmp_str) != NULL;
}

static int shipped_prompt(const struct hw_lang *l, const char *text)
{
	return shipped_prompt_of(l->lang, text);
}

static void do_donate(const char *id, struct session *s, const char *text, int keep)
{
	char lic[32];
	if (!hw_donation_licence(lic, sizeof lic)) { reply("donate\t%s\tskip\toff", id); return; }
	if (!s->n || !*text) { reply("donate\t%s\tskip\tempty", id); return; }
	int bad, why, exact;
	struct hw_lang *l = pick_lang(s->langs, &bad);
	char ulang[36] = "";
	int own = 1;
	if (l) { if (!chosen_lang(s, l, ulang, sizeof ulang, &own)) own = 1; }
	else if (!bad && !unread_lang(s->langs, ulang, sizeof ulang)) ulang[0] = 0;
	if (!l || !own) {
		/* no model reads the language, or the line's language is a layer: checked against that
		 * language's prompts, the sample is kept as written (spans inferred) */
		if (bad || !*ulang) { reply("donate\t%s\tskip\tno-model", id); return; }
		if (!shipped_prompt_of(ulang, text)) { reply("donate\t%s\tskip\tprompt", id); return; }
		char *line = make_sample_unread(ulang, "prompted", s, text, &why);
		if (!line) { reply("donate\t%s\tskip\t%s", id, why == 1 ? "empty" : "short"); return; }
		char sid[17];
		hw_sample_id(line, sid);
		int r = hw_donation_add(line);
		free(line);
		if (r) reply("error\t%s\tstore", id);
		else reply("donate\t%s\tok\t%ld\t%s", id, hw_donation_count(), sid);
		return;
	}
	if (!shipped_prompt(l, text)) { reply("donate\t%s\tskip\tprompt", id); return; }
	double fit = 0;
	char *line = make_sample(l, s, text, "prompted", 1, keep, 0, 0, "", &exact, &fit, &why);
	if (!line && why == 3) { reply("donate\t%s\tskip\tfit\t%.2f", id, fit); return; }
	if (!line) { reply("donate\t%s\tskip\t%s", id, why == 1 ? "empty" : "short"); return; }
	char sid[17];
	hw_sample_id(line, sid);
	int r = hw_donation_add(line);
	free(line);
	if (r) reply("error\t%s\tstore", id);
	else reply("donate\t%s\tok\t%ld\t%s", id, hw_donation_count(), sid);
}

/* removes one of the client's samples, and the same sample from the donation */
static void do_forget(const char *id, const char *sid)
{
	if (!strcmp(client, "-")) { reply("error\t%s\tno-client", id); return; }
	if (!valid_name(sid, 16)) { reply("error\t%s\tunknown-sample", id); return; }
	int r = hw_samples_delete(sid, reader_granted() ? NULL : client);
	if (r == -2) { reply("error\t%s\tdenied", id); return; }
	if (r < 0) { reply("error\t%s\tstore", id); return; }
	int d = hw_donation_remove(sid);
	if (d < 0) { reply("error\t%s\tstore", id); return; }
	if (!r && !d) { reply("error\t%s\tunknown-sample", id); return; }
	reply("forget\t%s\tok\t%s%s%s", id, r ? "samples" : "", r && d ? "," : "", d ? "donation" : "");
}

/* the writing area: X0,Y0,X1,Y1,LINE,ORIENTATION[,BASE] in the session's units */
static int parse_area(const char *a, struct hw_area *o, int *has_base, double *base)
{
	double v[7];
	const char *p = a;
	int n = 0;
	for (int i = 0; i < 7; i++) {
		char *e;
		v[i] = strtod(p, &e);
		if (e == p || !isfinite(v[i])) return -1;
		n = i + 1;
		if (i >= 5 && !*e) break;
		if (*e != ',' || i == 6) return -1;
		p = e + 1;
	}
	if (n < 6) return -1;
	int rot = (int)v[5];
	if (v[5] != rot || rot < 0 || rot >= 360 || rot % 90 || v[2] <= v[0] || v[3] <= v[1] || v[4] < 0) return -1;
	*o = (struct hw_area){ 1, { v[0], v[1], v[2], v[3] }, v[4], rot };
	*has_base = n == 7;
	*base = n == 7 ? v[6] : 0;
	return 0;
}

/* ---------------------------------------------------------------- requests */

/* ---------------------------------------------------------------- neatening (spec 003) */

/* the letter model, read again when its file changed */
static struct {
	int have;
	struct stat st;
	struct hw_letters L;
} letters_cache;

static const struct hw_letters *letters_now(void)
{
	char p[4096];
	struct stat st;
	if (hw_store_path(p, sizeof p, "letters/model") || stat(p, &st)) {
		if (letters_cache.have) { hw_letters_free(&letters_cache.L); letters_cache.have = 0; }
		return NULL;
	}
	if (letters_cache.have && st.st_mtim.tv_sec == letters_cache.st.st_mtim.tv_sec &&
	    st.st_mtim.tv_nsec == letters_cache.st.st_mtim.tv_nsec && st.st_size == letters_cache.st.st_size &&
	    st.st_ino == letters_cache.st.st_ino)
		return &letters_cache.L;
	if (letters_cache.have) { hw_letters_free(&letters_cache.L); letters_cache.have = 0; }
	struct hw_letters L;
	if (hw_letters_load(&L) != 1) return NULL;
	letters_cache.L = L;
	letters_cache.st = st;
	letters_cache.have = 1;
	return &letters_cache.L;
}

/* a coordinate as neaten writes it: to a thousandth, no trailing zeros, no "-0" */
static void bcoord(struct buf *b, double v)
{
	char t[64];
	double r = round(v * 1000) / 1000;
	if (r == 0) r = 0;
	snprintf(t, sizeof t, "%.3f", r);
	size_t n = strlen(t);
	while (n && t[n - 1] == '0') n--;
	if (n && t[n - 1] == '.') n--;
	t[n] = 0;
	bstr(b, t);
}

/* ALIGN as read gives it, against the session's strokes: own[stroke][point] = character;
 * whole[stroke * nc + character]: the character lists the whole stroke */
static int parse_align(const struct session *s, const char *align, size_t nc, int **own, unsigned char *whole)
{
	const char *p = align;
	for (size_t k = 0; k < nc; k++) {
		size_t len = strcspn(p, ";");
		char part[4096];
		if (len >= sizeof part) return -1;
		memcpy(part, p, len);
		part[len] = 0;
		char *save = NULL;
		for (char *e = strtok_r(part, ",", &save); e; e = strtok_r(NULL, ",", &save)) {
			char *q;
			long sn = strtol(e, &q, 10), a = -1, b2 = -1;
			if (q == e) return -1;
			if (*q == ':') {
				char *r = q + 1;
				a = strtol(r, &q, 10);
				if (q == r || *q != '-') return -1;
				r = q + 1;
				b2 = strtol(r, &q, 10);
				if (q == r) return -1;
			}
			if (*q) return -1;
			for (size_t i = 0; i < s->n; i++) {
				if (s->ids[i] != sn) continue;
				long lo = a < 0 ? 0 : a, hi = a < 0 ? (long)s->ink[i].n - 1 : b2;
				for (long t = lo; t <= hi && t < (long)s->ink[i].n; t++) if (t >= 0) own[i][t] = (int)k;
				if (a < 0) whole[i * nc + k] = 1;
			}
		}
		p += len;
		if (*p == ';') p++;
		else if (k + 1 < nc && *p == 0) break;
	}
	return 0;
}

/* ALIGN that lists a whole stroke for several characters (a joined word: the stroke passes
 * from one letter to the next) says which letters it holds, not where one ends: the
 * alignment of the text with the ink splits it, each point to the letter it aligns with
 * when that is one of the stroke's, a point of another to none (it goes with its
 * neighbours). 1 when a stroke was split, 0 when none needed it, -1 out of memory. */
static int split_joined(struct hw_lang *l, const struct session *s, const unsigned char *keep,
			const struct hw_size_ref *ref, const unsigned *cp, size_t nc, int **own, const unsigned char *whole)
{
	int any = 0;
	for (size_t i = 0; i < s->n && !any; i++) {
		int nk = 0;
		for (size_t k = 0; k < nc; k++) nk += whole[i * nc + k];
		any = nk > 1;
	}
	if (!any) return 0;
	size_t m = 0, *np = NULL;
	struct hw_ink *ink = malloc((s->n + 1) * sizeof *ink);
	int *map = malloc((s->n + 1) * sizeof *map);
	if (!ink || !map) { free(ink); free(map); return -1; }
	for (size_t i = 0; i < s->n; i++) if (!keep[i]) { ink[m] = s->ink[i]; map[m] = (int)i; m++; }
	struct hw_stroke *sw = m ? strokes_of(ink, m, &np) : NULL;
	struct hw_run r;
	int done = 0;
	if (sw && !hw_run_lines(l, sw, m, ref, &r)) {
		struct hw_charspan *cs = NULL;
		long k = r.rows > 0 ? (r.npoints = np, hw_align(l, &r, cp, nc, &cs)) : -1;
		if (k == (long)nc) {
			for (size_t i = 0; i < s->n; i++) {
				int nk = 0;
				for (size_t c = 0; c < nc; c++) nk += whole[i * nc + c];
				if (nk > 1) for (size_t t = 0; t < s->ink[i].n; t++) own[i][t] = -1;
			}
			for (long c = 0; c < k; c++) {
				if (cs[c].r0 < 0) continue;
				for (long row = cs[c].r0; row <= cs[c].r1; row++) {
					int si = map[r.org[row].stroke], pt = r.org[row].point;
					if (pt < 0 || (size_t)pt >= s->ink[si].n || !whole[(size_t)si * nc + (size_t)c]) continue;
					int nk = 0;
					for (size_t d = 0; d < nc; d++) nk += whole[(size_t)si * nc + d];
					if (nk > 1) own[si][pt] = (int)c;
				}
			}
			/* a character ALIGN lists for a split stroke that no point aligned with: the
			 * point where the stroke passes from the letter before it to the one after (or
			 * the stroke's end next to its neighbour), so no character is left out */
			for (size_t c = 0; c < nc; c++) {
				/* (one ALIGN lists for a stroke kept as written is drawn with it) */
				int has = 0;
				for (size_t i = 0; i < s->n && !has; i++) {
					has = keep[i] && whole[i * nc + c];
					for (size_t t = 0; t < s->ink[i].n && !has; t++) has = own[i][t] == (int)c;
				}
				for (size_t i = 0; i < s->n && !has; i++) {
					int nk = 0;
					for (size_t d = 0; d < nc; d++) nk += whole[i * nc + d];
					if (nk < 2 || !whole[i * nc + c] || keep[i] || !s->ink[i].n) continue;
					size_t t = 0;
					while (t < s->ink[i].n && (own[i][t] < 0 || own[i][t] < (int)c)) t++;
					if (t == s->ink[i].n) t--;
					/* (never a letter's only point) */
					size_t on = 0;
					for (size_t a = 0; own[i][t] >= 0 && a < s->n; a++)
						for (size_t z = 0; z < s->ink[a].n; z++) on += own[a][z] == own[i][t];
					if (own[i][t] >= 0 && on < 2) continue;
					own[i][t] = (int)c;
					has = 1;
				}
			}
			/* a split stroke none of whose points aligned: as ALIGN gave it */
			for (size_t i = 0; i < s->n; i++) {
				int nk = 0, last = -1, got = 0;
				for (size_t c = 0; c < nc; c++) if (whole[i * nc + c]) { nk++; last = (int)c; }
				if (nk < 2) continue;
				for (size_t t = 0; t < s->ink[i].n; t++) got |= own[i][t] >= 0;
				if (!got) for (size_t t = 0; t < s->ink[i].n; t++) own[i][t] = last;
			}
			done = 1;
		}
		free(cs);
		hw_run_free(&r);
	}
	if (sw) { free(sw); free(np); }
	free(ink); free(map);
	return done;
}

static const char *neat_how(int h) { return h == HW_NEAT_PULLED ? "pulled" : h == HW_NEAT_LINE ? "line" : "kept"; }

/* a character's reason (FR-041), as the reply names it */
static const char *neat_why(int w)
{
	static const char *const name[] = { "pulled", "level", "not-covered", "no-structure", "shape-guard",
					    "low-confidence", "drawing", "gesture", "no-ink", "set" };
	return w >= 0 && w < (int)(sizeof name / sizeof *name) ? name[w] : "level";
}

static void do_neaten(const char *id, struct session *s, const char *strength, const char *text, const char *align)
{
	char *e;
	double st = strtod(strength, &e);
	if (e == strength || *e || !isfinite(st) || st < 0 || st > 1) { reply("error\t%s\tbad-strength", id); return; }
	unsigned *cp = NULL;
	size_t nc = 0;
	if (text) {
		cp = malloc((strlen(text) + 1) * sizeof *cp);
		if (!cp) { reply("error\t%s\tmemory", id); return; }
		nc = hw_utf8_decode(text, cp, strlen(text) + 1);
		if (!nc || nc > HW_MAX_LABELS) { free(cp); reply("error\t%s\tbad-text", id); return; }
	}
	struct buf b = { 0 };
	struct hw_neat q = { 0 };
	struct hw_aligned aligned = { 0 };
	unsigned char *keep = calloc(s->n + 1, 1);
	int **own = calloc(s->n + 1, sizeof *own);
	double *fit = NULL;
	unsigned char *whole = NULL;
	char used[4 * HW_MAX_LABELS + 1] = "";
	int fail = !keep || !own;
	for (size_t i = 0; !fail && i < s->n; i++) {
		own[i] = malloc((s->ink[i].n + 1) * sizeof **own);
		if (!own[i]) fail = 1;
		else for (size_t t = 0; t < s->ink[i].n; t++) own[i][t] = -1;
	}
	if (fail) goto oom;
	if (st > 0 && s->n) {
		int bad;
		struct hw_lang *l = pick_lang(s->langs, &bad);
		if (!l && !align) { reply("error\t%s\tno-model", id); goto out; }
		struct hw_size_ref ref = { 0 };
		if (l) size_ref(l, s, &ref);
		double xh = ref.kind != HW_SIZE_NONE ? ref.x : 0;
		/* a gesture (the newest stroke, as read sees it) and drawing stay as they are */
		size_t *np;
		struct hw_stroke *all = strokes_of(s->ink, s->n, &np);
		if (!all) goto oom;
		struct hw_gesture *ge = malloc(sizeof *ge);
		size_t g = s->n - 1;
		if (ge && hw_gesture(all, s->n, g, gesture_scale(all, s->n, g, &s->units), ge)) keep[g] = 1;
		free(ge); free(all); free(np);
		hw_neat_drawing(s->ink, s->n, xh, keep);
		if (align && cp) {
			whole = calloc(s->n * nc + 1, 1);
			if (!whole) goto oom;
			if (parse_align(s, align, nc, own, whole)) { reply("error\t%s\tbad-align", id); goto out; }
			snprintf(used, sizeof used, "%s", text);
			int r = l ? split_joined(l, s, keep, &ref, cp, nc, own, whole) : 0;
			if (r < 0) goto oom;
			/* split: the points of a joined stroke go to its letters as the alignment has
			 * them, and neatening puts the joints' edges right as without ALIGN */
			if (r > 0) {
				fit = malloc(nc * sizeof *fit);
				if (!fit) goto oom;
				for (size_t c = 0; c < nc; c++) fit[c] = 1;
			}
		} else {
			/* the reading of the writing: the strokes not kept */
			size_t m = 0;
			struct hw_ink *ink = malloc((s->n + 1) * sizeof *ink);
			int *map = malloc((s->n + 1) * sizeof *map);
			if (!ink || !map) { free(ink); free(map); goto oom; }
			for (size_t i = 0; i < s->n; i++) if (!keep[i]) { ink[m] = s->ink[i]; map[m] = (int)i; m++; }
			struct hw_stroke *sw = m ? strokes_of(ink, m, &np) : NULL;
			struct hw_run r;
			if (sw && !hw_run_lines(l, sw, m, &ref, &r)) {
				if (r.rows > 0) {
					r.npoints = np;
					hw_lookalike_lean(l, &r, s->lean, hw_lean_keep());
					number_line(l, s, sw, m, np, &ref, cp, nc, &r);
					if (!cp) {
						struct hw_reading rd;
						struct hw_context x;
						if (hw_read_words(l, &r, read_context(l, s, READ_FIELD, &x), 1, &rd) >= 1 && rd.c[0].len > 0) {
							cp = malloc((size_t)rd.c[0].len * sizeof *cp);
							if (cp) { memcpy(cp, rd.c[0].cp, (size_t)rd.c[0].len * sizeof *cp); nc = (size_t)rd.c[0].len; }
						}
					}
					struct hw_charspan *cs = NULL;
					long k = cp ? hw_align(l, &r, cp, nc, &cs) : -1;
					if (k > 0) {
						fit = malloc((size_t)k * sizeof *fit);
						for (long c = 0; fit && c < k; c++) {
							/* with the confirmed text the characters are known: only one the
							 * alignment gives no ink of its own is in doubt (FR-017) */
							fit[c] = !text ? cs[c].fit : cs[c].r0 < 0 ? -1 : 1;
							if (cs[c].r0 < 0) continue;
							for (long row = cs[c].r0; row <= cs[c].r1; row++) {
								int si = map[r.org[row].stroke], pt = r.org[row].point;
								if (pt >= 0 && (size_t)pt < s->ink[si].n) own[si][pt] = (int)c;
							}
						}
						text_of(cp, (int)nc, used, sizeof used);
					} else if (cp && k < 0) {
						nc = 0;      /* the strokes can't hold the text: nothing read */
					}
					free(cs);
				}
				hw_run_free(&r);
			}
			if (sw) { free(sw); free(np); }
			free(ink); free(map);
		}
		/* the point aligner, when there is one: it cuts the strokes letters share, and
		 * without ALIGN it gives every stroke its letters (written after the word or not) */
		const struct hw_model *am = l && cp && nc && used[0] ? hw_aligner_get(l->lang) : NULL;
		if (am) {
			int ar = hw_aligner_run(am, s->ink, s->n, keep, &aligned);
			if (ar < 0) goto oom;
			if (!ar && !align && fit && hw_aligner_label(&aligned, cp, nc, HW_ALIGNER_DELAY, own) < 0) goto oom;
			/* a delayed stroke goes to the nearest of equal letters (hw_aligner_nearest);
			 * $GLASSINE_HANDWRITING_NEATEN nearest=0 leaves it on the first, for measurements */
			const char *nk = getenv("GLASSINE_HANDWRITING_NEATEN");
			if (!ar && !align && fit && !(nk && strstr(nk, "nearest=0")) && hw_aligner_nearest(s->ink, s->n, cp, nc, own) < 0)
				goto oom;
			if (!ar) q.aligned = &aligned;
		}
		q.ink = s->ink;
		q.n = s->n;
		q.keep = keep;
		q.cp = cp;
		q.nc = used[0] ? nc : 0;
		q.fit = fit;
		q.own = own;
		q.share = fit ? whole : NULL;
		q.strength = st;
		q.L = letters_now();
		q.xh = xh;
		q.confirmed = text != NULL;
		/* nothing is read again after neatening (FR-037): each pulled character's shape is
		 * checked in hw_neaten. (tests) guard=CHARS: those characters fail the check. */
		const char *knob = getenv("GLASSINE_HANDWRITING_NEATEN");
		const char *gk = knob ? strstr(knob, "guard=") : NULL;
		size_t ng = gk ? strcspn(gk += 6, ",") : 0;
		unsigned char *guard = ng ? calloc(q.nc + 1, 1) : NULL;
		for (size_t k = 0; guard && k < q.nc; k++)
			for (size_t z = 0; z < ng; z++) guard[k] |= cp[k] == (unsigned char)gk[z];
		q.guard = guard;
		int r = hw_neaten(&q);
		q.guard = NULL;
		free(guard);
		if (r) goto oom;
		/* drawing and a gesture among a character's strokes (with ALIGN: also a stroke
		 * ALIGN lists for it that another character's points hold, kept as written) */
		for (size_t k = 0; q.why && k < q.nc; k++) {
			if (q.why[k] != HW_NEAT_WHY_NO_INK) continue;
			for (size_t i = 0; i < s->n; i++)
				for (size_t t = 0; keep[i] && t < s->ink[i].n; t++)
					if (own[i][t] == (int)k || (whole && whole[i * nc + k])) {
						q.why[k] = i == g ? HW_NEAT_WHY_GESTURE : HW_NEAT_WHY_DRAWING;
						break;
					}
		}
	}
	bfmt(&b, "neaten\t%s\tok\t", id);
	besc(&b, used);
	bfmt(&b, "\t%zu", s->n);
	for (size_t i = 0; i < s->n; i++) {
		int how = q.how ? q.how[i] : HW_NEAT_KEPT;
		bfmt(&b, "\t%d\t%s\t", s->ids[i], neat_how(how));
		if (how == HW_NEAT_KEPT && s->src[i]) { bstr(&b, s->src[i]); continue; }
		/* moved x and y, the rest of each point as it was sent */
		const char *p = s->src[i];
		for (size_t t = 0; t < s->ink[i].n; t++) {
			while (p && *p == ' ') p++;
			const char *c1 = p ? strchr(p, ',') : NULL, *c2 = c1 ? strchr(c1 + 1, ',') : NULL;
			const char *end = p ? p + strcspn(p, " ") : NULL;
			if (t) bstr(&b, " ");
			bcoord(&b, q.x ? q.x[i][t] : s->ink[i].x[t]);
			bstr(&b, ",");
			bcoord(&b, q.y ? q.y[i][t] : s->ink[i].y[t]);
			if (c2 && c2 < end) bput(&b, c2, (size_t)(end - c2));
			else bfmt(&b, ",%.6g", s->ink[i].t[t] * 1000);
			p = end;
		}
	}
	/* per character of the reading followed: pulled, or why not (FR-041; contract 1.5) */
	bstr(&b, "\t");
	for (size_t k = 0; k < q.nc; k++) {
		if (k) bstr(&b, " ");
		bstr(&b, cp[k] == ' ' ? "space" : neat_why(q.why ? q.why[k] : HW_NEAT_WHY_LEVEL));
	}
	bstr(&out, b.s);
	bput(&out, "\n", 1);
	goto out;
oom:
	reply("error\t%s\tmemory", id);
out:
	free(b.s);
	hw_neat_free(&q);
	if (own) for (size_t i = 0; i < s->n; i++) free(own[i]);
	free(own); free(keep); free(fit); free(whole); free(cp);
	hw_aligned_free(&aligned);
}

/* set ID TEXT (contract 1.7): TEXT set in the person's font as pen strokes (setword.h) */
static void do_set(const char *id, const char *text)
{
	size_t len = strlen(text);
	unsigned *cp = malloc((len + 1) * sizeof *cp);
	if (!cp) { reply("error\t%s\tmemory", id); return; }
	size_t nc = hw_utf8_decode(text, cp, len + 1);
	if (!nc || nc > HW_MAX_LABELS) { free(cp); reply("error\t%s\tbad-text", id); return; }
	struct hw_set st;
	if (hw_set_text(letters_now(), cp, nc, &st)) { free(cp); reply("error\t%s\tmemory", id); return; }
	struct buf b = { 0 };
	bfmt(&b, "set\t%s\tok\t", id);
	bcoord(&b, st.width);
	bstr(&b, "\t");
	bcoord(&b, st.xh_mm);
	bstr(&b, "\t");
	bcoord(&b, st.ink);
	bfmt(&b, "\t%zu", st.n);
	for (size_t i = 0; i < st.n; i++) {
		bstr(&b, "\t");
		for (size_t j = 0; j < st.s[i].n; j++) {
			if (j) bstr(&b, " ");
			bcoord(&b, st.s[i].x[j]);
			bstr(&b, ",");
			bcoord(&b, st.s[i].y[j]);
		}
	}
	if (b.s) {
		bstr(&out, b.s);
		bput(&out, "\n", 1);
	} else reply("error\t%s\tmemory", id);
	free(b.s);
	hw_set_free(&st);
	free(cp);
}

static int nfields(char **f, int max, char *line)
{
	int n = 0;
	for (char *s = line;; ) {
		if (n == max) return max + 1;
		f[n++] = s;
		char *t = strchr(s, '\t');
		if (!t) break;
		*t = 0;
		s = t + 1;
	}
	return n;
}

static int version_set;

static void request(char *line, int skip_read)
{
	char *f[12];
	int n = nfields(f, 10, line);
	const char *v = f[0];
	const char *id = n >= 2 && valid_name(f[1], 32) ? f[1] : "-";
	if (n < 2 || !*v) { reply("error\t-\tbad-line"); return; }
	if (!valid_name(f[1], 32)) { reply("error\t-\tbad-id"); return; }
	/* a writer's store removed while the process runs: nothing more for it */
	if (hw_store_writer() && !hw_writer_exists(hw_store_writer())) { reply("error\t%s\tunknown-writer", id); return; }
#define NEED(k) do { if (n != (k)) { reply("error\t%s\tbad-line", id); return; } } while (0)
#define UNESC(i) do { if (unescape(f[i])) { reply("error\t%s\tbad-escape", id); return; } } while (0)
	if (!strcmp(v, "hello")) {
		if (n < 3 || n > 5 || (n == 5 && strcmp(f[4], "relay"))) { reply("error\t%s\tbad-line", id); return; }
		char *e;
		long ver = strtol(f[2], &e, 10);
		if (e == f[2] || *e || ver < 1) { reply("error\t%s\tbad-line", id); return; }
		if (n >= 4) {
			if (!valid_name(f[3], HW_CLIENT_MAX - 1)) { reply("error\t%s\tbad-client", id); return; }
			snprintf(client, sizeof client, "%s", f[3]);
		}
		relay = n == 5;
		version_set = 1;
		reply("hello\t%s\t%d", id, VERSION);
		return;
	}
	if (!strcmp(v, "client")) {
		/* client ID NAME: the client the following requests are for (relay only) */
		NEED(3);
		if (!relay) { reply("error\t%s\tnot-relay", id); return; }
		if (!valid_name(f[2], HW_CLIENT_MAX - 1)) { reply("error\t%s\tbad-client", id); return; }
		snprintf(client, sizeof client, "%s", f[2]);
		reply("client\t%s\tok", id);
		return;
	}
	if (!strcmp(v, "begin")) {
		NEED(7);
		/* begin ID S LANGS FIELD UNITS BEFORE */
		if (!valid_name(f[2], 32)) { reply("error\t%s\tbad-session", id); return; }
		int bad;
		int rule = field_rule(f[4], &bad);
		if (bad) { reply("error\t%s\tbad-field", id); return; }
		struct hw_units u;
		if (parse_units(f[5], &u)) { reply("error\t%s\tbad-units", id); return; }
		UNESC(6);
		if (strlen(f[3]) >= sizeof sessions[0].langs) { reply("error\t%s\tbad-lang", id); return; }
		struct session *s = find_session(f[2]);
		if (s && relay && strcmp(s->client, client)) { reply("error\t%s\tbusy", id); return; }
		if (s) session_end(s);
		if (rule == FIELD_PRIVATE) { reply("begin\t%s\tprivate", id); return; }   /* nothing kept */
		if (*f[3] && strcmp(f[3], "-")) {
			char t[128];
			strcpy(t, f[3]);
			for (char *p = strtok(t, ","); p; p = strtok(NULL, ",")) if (!valid_lang(p)) { reply("error\t%s\tbad-lang", id); return; }
		}
		for (int i = 0; i < MAX_SESSIONS && !s; i++) if (!sessions[i].name[0]) s = &sessions[i];
		if (!s) { reply("error\t%s\tbusy", id); return; }
		memset(s, 0, sizeof *s);
		snprintf(s->name, sizeof s->name, "%s", f[2]);
		snprintf(s->langs, sizeof s->langs, "%s", f[3]);
		snprintf(s->field, sizeof s->field, "%s", f[4]);
		snprintf(s->client, sizeof s->client, "%s", client);
		s->rule = rule;
		s->units = u;
		s->before = strdup(f[6]);
		s->words = words_field(f[4]);
		s->chars = chars_field(f[4]);
		s->lean = hw_lean_of_field(f[4]);
		s->pressure_all = 1;
		s->tilt_all = 1;
		reply("begin\t%s\tok", id);
		return;
	}
	if (!strcmp(v, "recognize")) {
		/* recognize ID LANGS FIELD UNITS N BEFORE STROKES (strokes separated by ';') */
		NEED(8);
		int bad;
		int rule = field_rule(f[3], &bad);
		if (bad) { reply("error\t%s\tbad-field", id); return; }
		if (rule == FIELD_PRIVATE) { reply("recognize\t%s\tprivate", id); return; }
		struct session tmp = { 0 };
		if (parse_units(f[4], &tmp.units)) { reply("error\t%s\tbad-units", id); return; }
		char *e;
		long want = strtol(f[5], &e, 10);
		if (e == f[5] || *e || want < 1 || want > MAX_CANDS) { reply("error\t%s\tbad-count", id); return; }
		UNESC(6);
		snprintf(tmp.langs, sizeof tmp.langs, "%s", f[2]);
		tmp.before = strdup(f[6]);
		tmp.words = words_field(f[3]);
		tmp.chars = chars_field(f[3]);
		tmp.lean = hw_lean_of_field(f[3]);
		tmp.pressure_all = 1;
		tmp.tilt_all = 1;
		char *save = NULL;
		for (char *p = strtok_r(f[7], ";", &save); p; p = strtok_r(NULL, ";", &save)) {
			struct hw_ink k;
			int w;
			if (parse_points(p, &k, &w) || session_add(&tmp, &k, w, NULL) < 0) {
				reply("error\t%s\tbad-points", id); session_end(&tmp); return;
			}
		}
		struct buf b0 = out;      /* the reply line, renamed from read to recognize */
		size_t at = b0.len;
		do_read(id, &tmp, (int)want, READ_FIELD, 0, 0, 0);
		if (out.len > at && !strncmp(out.s + at, "read\t", 5)) {
			struct buf t = { 0 };
			bstr(&t, "recognize");
			bstr(&t, out.s + at + 4);
			out.len = at;
			bstr(&out, t.s);
			free(t.s);
		}
		session_end(&tmp);
		return;
	}
	struct session *s = n >= 3 ? find_session(f[2]) : NULL;
	if (!strcmp(v, "stroke") || !strcmp(v, "read") || !strcmp(v, "align") || !strcmp(v, "remove") ||
	    !strcmp(v, "clear") || !strcmp(v, "end") || !strcmp(v, "confirm") || !strcmp(v, "donate") ||
	    !strcmp(v, "area") || !strcmp(v, "mark") || !strcmp(v, "neaten") || !strcmp(v, "prior")) {
		if (n < 3) { reply("error\t%s\tbad-line", id); return; }
		if (!s) { reply("error\t%s\tunknown-session", id); return; }
		if (relay && strcmp(s->client, client)) { reply("error\t%s\tunknown-session", id); return; }
	}
	if (!strcmp(v, "stroke")) {
		NEED(4);
		/* the person writes: a kit run in the background stops at once (spec 010 FR-001), asked at most
		 * once a second. Only ink counts: a client opening (hello, status, a session) is not writing. */
		{
			static time_t paused;
			time_t tn = time(NULL);
			if (tn != paused && !hw_store_writer()) { paused = tn; hw_kit_pause(); }
		}
		struct hw_ink k;
		int w, sid;
		char *src = strdup(f[3]);
		if (!src) { reply("error\t%s\tmemory", id); return; }
		if (parse_points(f[3], &k, &w)) { free(src); reply("error\t%s\tbad-points", id); return; }
		if ((sid = session_add(s, &k, w, src)) < 0) { free(src); hw_ink_free(&k); reply("error\t%s\ttoo-many", id); return; }
		reply("stroke\t%s\tok\t%d", id, sid);
	} else if (!strcmp(v, "read")) {
		/* read ID S [COUNT [raw|chars] [detail] [writing] [scores]] */
		int mode = READ_FIELD, detail = 0, writing = 0, scores = 0;
		if (n < 3 || n > 8) { reply("error\t%s\tbad-line", id); return; }
		for (int k = 4; k < n; k++) {
			if (!strcmp(f[k], "raw") && mode == READ_FIELD && !detail && !writing && !scores) mode = READ_INK;
			else if (!strcmp(f[k], "chars") && mode == READ_FIELD && !detail && !writing && !scores) mode = READ_CHARS;
			else if (!strcmp(f[k], "detail") && !detail && !writing && !scores) detail = 1;
			else if (!strcmp(f[k], "writing") && !writing && !scores) writing = 1;
			else if (!strcmp(f[k], "scores") && !scores) scores = 1;
			else { reply("error\t%s\tbad-line", id); return; }
		}
		long want = 3;
		if (n >= 4) {
			char *e;
			want = strtol(f[3], &e, 10);
			if (e == f[3] || *e || want < 1 || want > MAX_CANDS) { reply("error\t%s\tbad-count", id); return; }
		}
		if (skip_read) { reply("drop\t%s", id); return; }
		do_read(id, s, (int)want, mode, detail, writing, scores);
	} else if (!strcmp(v, "align")) {
		NEED(4);
		UNESC(3);
		do_align(id, s, f[3]);
	} else if (!strcmp(v, "remove")) {
		NEED(4);
		int removed = 0;
		for (char *p = strtok(f[3], ","); p; p = strtok(NULL, ",")) {
			char *e;
			long k = strtol(p, &e, 10);
			if (e == p || *e) { reply("error\t%s\tbad-line", id); return; }
			for (size_t i = 0; i < s->n; i++) if (s->ids[i] == k) { session_remove(s, i); removed++; break; }
		}
		reply("remove\t%s\tok\t%d", id, removed);
	} else if (!strcmp(v, "clear")) {
		NEED(3);
		session_clear(s);
		reply("clear\t%s\tok", id);
	} else if (!strcmp(v, "end")) {
		NEED(3);
		session_end(s);
		reply("end\t%s\tok", id);
	} else if (!strcmp(v, "confirm")) {
		if (n != 5 && n != 6) { reply("error\t%s\tbad-line", id); return; }
		if (n == 6 && strcmp(f[5], "keep")) { reply("error\t%s\tbad-line", id); return; }
		UNESC(4);
		do_confirm(id, s, f[3], f[4], n == 6);
	} else if (!strcmp(v, "donate")) {
		if (n != 4 && n != 5) { reply("error\t%s\tbad-line", id); return; }
		if (n == 5 && strcmp(f[4], "keep")) { reply("error\t%s\tbad-line", id); return; }
		UNESC(3);
		do_donate(id, s, f[3], n == 5);
	} else if (!strcmp(v, "area")) {
		NEED(4);
		if (parse_area(f[3], &s->area, &s->has_base, &s->base)) { reply("error\t%s\tbad-area", id); return; }
		reply("area\t%s\tok", id);
	} else if (!strcmp(v, "prior")) {
		/* prior ID S XH: the typical small letter, in the session's units */
		NEED(4);
		char *e;
		double x = strtod(f[3], &e);
		if (e == f[3] || *e || !isfinite(x) || x < 0) { reply("error\t%s\tbad-prior", id); return; }
		s->prior = x;
		reply("prior\t%s\tok", id);
	} else if (!strcmp(v, "neaten")) {
		/* neaten ID S STRENGTH [TEXT [ALIGN]] */
		if (n < 4 || n > 6) { reply("error\t%s\tbad-line", id); return; }
		if (n >= 5) UNESC(4);
		if (hw_store_writer()) { reply("error\t%s\twriter-store", id); return; }
		do_neaten(id, s, f[3], n >= 5 ? f[4] : NULL, n == 6 ? f[5] : NULL);
	} else if (!strcmp(v, "set")) {
		NEED(3);
		UNESC(2);
		if (hw_store_writer()) { reply("error\t%s\twriter-store", id); return; }
		do_set(id, f[2]);
	} else if (!strcmp(v, "forget")) {
		NEED(3);
		do_forget(id, f[2]);
	} else if (!strcmp(v, "samples") || !strcmp(v, "list")) {
		if (n != 2 && n != 3) { reply("error\t%s\tbad-line", id); return; }
		do_samples(id, n == 3 ? f[2] : "", !strcmp(v, "list"));
	} else if (!strcmp(v, "sample")) {
		NEED(3);
		do_sample(id, f[2]);
	} else if (!strcmp(v, "mark")) {
		/* mark ID S WRITTEN PAIR: what the session's kept samples carry (spec 003) */
		NEED(5);
		const char *w = strcmp(f[3], "-") ? f[3] : "", *pr = strcmp(f[4], "-") ? f[4] : "";
		if (strlen(w) >= sizeof s->written || !hw_written_ok(w) || strlen(pr) >= sizeof s->pair || !hw_pair_ok(pr)) {
			reply("error\t%s\tbad-mark", id); return;
		}
		strcpy(s->written, w);
		strcpy(s->pair, pr);
		reply("mark\t%s\tok", id);
	} else if (!strcmp(v, "marked") || !strcmp(v, "preferences")) {
		if (n != 2 && n != 3) { reply("error\t%s\tbad-line", id); return; }
		if (!strcmp(v, "marked")) do_marked(id, n == 3 ? f[2] : "");
		else do_preferences(id, n == 3 ? f[2] : "");
	} else if (!strcmp(v, "languages")) {
		NEED(2);
		do_languages(id);
	} else if (!strcmp(v, "prefer")) {
		if (n != 4 && n != 6) { reply("error\t%s\tbad-line", id); return; }
		do_prefer(id, f, n);
	} else {
		reply("error\t%s\tunknown-verb", id);
	}
#undef NEED
#undef UNESC
}

/* ---------------------------------------------------------------- serving */

static volatile sig_atomic_t stop;
static void on_signal(int sig) { (void)sig; stop = 1; }

static void background_adapt(void)
{
	/* the person's languages with samples */
	const struct hw_index_entry *es;
	size_t n;
	if (hw_samples_index(&es, &n) || !n) return;
	if (!hw_learning_on() || !hw_charging() || !hw_idle()) return;
	char langs[8][36];
	int nd = 0;
	for (size_t i = 0; i < n && nd < 8; i++) {
		int seen = 0;
		for (int k = 0; k < nd; k++) if (!strcmp(langs[k], es[i].meta.lang)) seen = 1;
		if (!seen && valid_lang(es[i].meta.lang)) snprintf(langs[nd++], 36, "%s", es[i].meta.lang);
	}
	pid_t p = fork();
	if (p != 0) return;
	/* the child: detached, nothing open that the client waits on, lowest priority */
	setsid();
	int null = open("/dev/null", O_RDWR);
	if (null >= 0) { dup2(null, 0); dup2(null, 1); dup2(null, 2); if (null > 2) close(null); }
	if (fork() != 0) _exit(0);
	if (nice(19) == -1) {}
#ifdef SCHED_IDLE
	struct sched_param sp = { 0 };
	sched_setscheduler(0, SCHED_IDLE, &sp);
#endif
	for (int k = 0; k < nd; k++) {
		struct hw_adapt_opts o = { langs[k], 0, 40, 10, 5, 32, 8, 1e-3f, 0, 0, 0, 0, 0 };
		hw_adapt_run(&o);
	}
	/* the letter model, when its samples, markings or preferences changed */
	struct hw_letters_opts lo = { 0, 0, 0, 0 };
	hw_letters_run(&lo);
	/* the kits' generated lines, as adaptation runs (spec 010 FR-001): the next adaptation learns from them */
	for (int k = 0; k < nd; k++) {
		char b[36];
		int dup = 0;
		if (hw_adapt_lang(langs[k], b, sizeof b)) continue;
		for (int j = 0; j < k && !dup; j++) {
			char b2[36];
			dup = !hw_adapt_lang(langs[j], b2, sizeof b2) && !strcmp(b, b2);
		}
		if (dup) continue;
		struct hw_kit_opts ko = { langs[k], 0, 0, 0, 0 };
		hw_kit_run(&ko);
	}
	_exit(0);
}

static int serve(int idle_s, int adapt)
{
	hw_run_cache(1);
	struct sigaction sa = { 0 };
	sa.sa_handler = on_signal;
	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGINT, &sa, NULL);
	sigaction(SIGHUP, &sa, NULL);
	signal(SIGPIPE, SIG_IGN);
	signal(SIGCHLD, SIG_IGN);
	size_t cap = 1 << 16, len = 0;
	char *in = malloc(cap);
	int skipping = 0;
	if (!in) return 1;
	while (!stop) {
		struct pollfd p = { 0, POLLIN, 0 };
		int r = poll(&p, 1, idle_s > 0 ? idle_s * 1000 : -1);
		if (r < 0) { if (errno == EINTR) continue; break; }
		if (r == 0) {        /* idle: stop; learn first if the device is idle and charging */
			if (adapt && !hw_store_writer()) background_adapt();      /* never a writer's store */
			break;
		}
		if (len + 65536 + 1 > cap) {
			size_t c = cap * 2 > MAX_LINE + 65536 + 1 ? MAX_LINE + 65536 + 1 : cap * 2;
			if (c > cap) { char *x = realloc(in, c); if (!x) break; in = x; cap = c; }
		}
		ssize_t got = read(0, in + len, cap - len - 1);
		if (got < 0) { if (errno == EINTR || errno == EAGAIN) continue; break; }
		if (got == 0) break;
		len += (size_t)got;
		in[len] = 0;
		/* whole lines: collect, then answer; of several reads of one session only the
		 * newest. Batches of MAX_BATCH until no whole line is left. */
		char *s = in;
		for (;;) {
			char *lines[MAX_BATCH];
			int nl = 0;
			for (char *e; nl < MAX_BATCH && (e = memchr(s, '\n', len - (size_t)(s - in))); s = e + 1) {
				*e = 0;
				if (e > s && e[-1] == '\r') e[-1] = 0;
				if (skipping) { skipping = 0; continue; }
				lines[nl++] = s;
			}
			if (!nl) break;
			for (int i = 0; i < nl; i++) {
				int newer = 0;
				if (!strncmp(lines[i], "read\t", 5)) {
					const char *a = strchr(lines[i] + 5, '\t');
					if (a) {
						a++;
						size_t sl = strcspn(a, "\t");
						for (int j = i + 1; j < nl && !newer; j++) {
							if (strncmp(lines[j], "read\t", 5)) continue;
							const char *b2 = strchr(lines[j] + 5, '\t');
							if (b2 && !strncmp(b2 + 1, a, sl) && (b2[1 + sl] == '\t' || !b2[1 + sl])) newer = 1;
						}
					}
				}
				request(lines[i], newer);
				flush_out();
			}
		}
		size_t rest = len - (size_t)(s - in);
		memmove(in, s, rest);
		len = rest;
		if (len > MAX_LINE) {   /* a line too long: answered once, skipped to its end */
			reply("error\t-\ttoo-long");
			flush_out();
			len = 0;
			skipping = 1;
		}
	}
	free(in);
	return 0;
}

/* ---------------------------------------------------------------- commands */

static void usage(void)
{
	fputs("usage: glassine-handwriting [--writer WRITER] [-i IDLE_SECONDS] [--no-adapt]\n"
	      "       glassine-handwriting [--writer WRITER] COMMAND ...\n"
	      "       glassine-handwriting writer new | list | remove WRITER\n"
	      "       glassine-handwriting samples stats|list [-c CLIENT]|erase [-c CLIENT]|delete ID|export [-c CLIENT] FILE|import FILE\n"
	      "       glassine-handwriting learning [on|off]\n"
	      "       glassine-handwriting adapt [-f] [-r] [--plan] [--progress] [--no-kit] [--measure] [-l LANG] [--min-train N] [--min-held N] [--epochs N] [--rank N] [--lr X]\n"
	      "       glassine-handwriting adaptation [show|revert] [-l LANG]\n"
	      "       glassine-handwriting charging\n"
	      "       glassine-handwriting languages\n"
	      "       glassine-handwriting donation start CC0-1.0|CC-BY-4.0 | add SAMPLE | remove SAMPLE | list | samples | earlier [-c CLIENT] | donor [new] | write FILE | erase | prompts [LANG]\n"
	      "       glassine-handwriting letters build [-f] [-r] [--progress] [-c CHAR] | status | show | marks\n"
	      "       glassine-handwriting letters mark clear|out|way-out|favourite CHAR ID... | samples CHAR\n"
	      "       glassine-handwriting font install [--nib DEG] [--random|--no-random] | auto | status | show | remove | export -n NAME DIR\n"
	      "       glassine-handwriting font build [-n NAME] [--style S] [--nib DEG] [--random] FILE | widths [--style S] [--nib DEG]\n"
	      "       glassine-handwriting read [-n N] [-l LANG] [-g] FILE\n"
	      "       glassine-handwriting bench [-l LANG] FILE\n"
	      "       glassine-handwriting calibrate [-l LANG] FILE\n"
	      "       glassine-handwriting model [status] [-l LANG] | check [-l LANG] [-k KIND] FILE | install [-l LANG] [-k KIND] FILE\n"
	      "       glassine-handwriting model use recognizer|aligner shipped|local | remove recognizer|aligner [-l LANG]\n"
	      "       glassine-handwriting kit status|list [-l LANG] | show ID | remove ID | remove --all [-l LANG] | switch [on|off]\n"
	      "       glassine-handwriting kit limits [--minutes N] [--mib N] | run [-f] [-r] [--progress] [--max-lines N] [-l LANG] | spot [--set ID] [--limit N] [FILE]\n"
	      "       glassine-handwriting generate --model DIR|FILE --style REFS.jsonl --text TEXT [--drafts N] [--seed S] [--raw] [--bench] ...\n", stderr);
}

static int cmd_samples(int argc, char **argv)
{
	const char *sub = argc > 0 ? argv[0] : "stats", *who = NULL;
	if (argc >= 3 && !strcmp(argv[1], "-c")) who = argv[2];
	if (!strcmp(sub, "stats") || !strcmp(sub, "list")) {
		const struct hw_index_entry *es;
		size_t n;
		if (hw_samples_index(&es, &n)) return 1;
		if (!strcmp(sub, "list")) {
			for (size_t i = 0; i < n; i++) {
				if (who && strcmp(es[i].meta.client, who)) continue;
				struct buf b = { 0 };
				bfmt(&b, "%s\t%s\t%lld\t%s\t%s\t", es[i].meta.id, es[i].meta.client, es[i].meta.time,
				     es[i].meta.source, es[i].meta.lang);
				besc(&b, es[i].text);
				puts(b.s);
				free(b.s);
			}
		} else {
			printf("learning\t%s\nsamples\t%zu\n", hw_learning_on() ? "on" : "off", n);
			char seen[64][HW_CLIENT_MAX];
			size_t count[64];
			int ns = 0;
			for (size_t i = 0; i < n; i++) {
				int k;
				for (k = 0; k < ns; k++) if (!strcmp(seen[k], es[i].meta.client)) break;
				if (k == ns) {
					if (ns == 64) continue;
					snprintf(seen[ns], HW_CLIENT_MAX, "%s", es[i].meta.client);
					count[ns++] = 0;
				}
				count[k]++;
			}
			for (int k = 0; k < ns; k++) printf("client\t%s\t%zu\n", seen[k], count[k]);
			printf("donation\t%ld\n", hw_donation_count());
			/* the person's counts say how many writer stores are kept beside them */
			if (!hw_store_writer()) {
				char (*ws)[17];
				size_t nw;
				if (!hw_writers_list(&ws, &nw)) { printf("writers\t%zu\n", nw); free(ws); }
			}
		}
		return 0;
	}
	if (!strcmp(sub, "erase")) {
		long r = hw_samples_erase(who);
		if (r < 0) { fprintf(stderr, "glassine-handwriting: can't erase\n"); return 1; }
		printf("%ld\n", r);
		return 0;
	}
	if (!strcmp(sub, "export") && (argc == 2 || (argc == 4 && who))) {
		const char *file = argv[argc - 1];
		if (hw_export(file, who)) { fprintf(stderr, "glassine-handwriting: %s: %s\n", file, strerror(errno)); return 1; }
		return 0;
	}
	if (!strcmp(sub, "delete") && argc == 2) {
		int r = hw_samples_delete(argv[1], NULL);
		if (r < 0) { fprintf(stderr, "glassine-handwriting: can't delete\n"); return 1; }
		if (!r) { fprintf(stderr, "glassine-handwriting: no sample %s\n", argv[1]); return 1; }
		return 0;
	}
	if (!strcmp(sub, "import") && argc == 2) {
		if (hw_store_writer()) { fputs("writer-store\n", stderr); return 2; }
		long r = hw_import(argv[1]);
		if (r < 0) return 1;
		printf("%ld\n", r);
		return 0;
	}
	usage();
	return 2;
}

static int cmd_adaptation(int argc, char **argv)
{
	const char *lang = "en", *sub = "show";
	for (int i = 0; i < argc; i++) {
		if (!strcmp(argv[i], "-l") && i + 1 < argc) lang = argv[++i];
		else sub = argv[i];
	}
	if (!valid_lang(lang)) { usage(); return 2; }
	char cur[4096], prev[4096], base[36];
	hw_adapt_lang(lang, base, sizeof base);          /* a layer's is its base model's (none: as named) */
	lang = base;
	hw_store_adaptation_path(cur, sizeof cur, lang, "current");
	hw_store_adaptation_path(prev, sizeof prev, lang, "previous");
	if (!strcmp(sub, "show")) {
		const char *slot[2] = { "current", "previous" }, *path[2] = { cur, prev };
		for (int k = 0; k < 2; k++) {
			struct hw_adapt_info in;
			if (hw_adapt_info(path[k], &in)) { printf("%s\tnone\n", slot[k]); continue; }
			printf("%s\t%lld\t%u\t%u\t%.4f\t%.4f\n", slot[k], (long long)in.time, in.ntrain, in.nheld, in.cer_before, in.cer);
		}
		return 0;
	}
	if (!strcmp(sub, "revert")) {
		int fd = hw_store_lock();
		if (fd < 0) return 1;
		struct stat st;
		int r = 1;
		if (stat(prev, &st)) fprintf(stderr, "glassine-handwriting: no previous adaptation\n");
		else {
			char tmp[4200];
			snprintf(tmp, sizeof tmp, "%s.swap", cur);
			int havecur = !stat(cur, &st);
			r = (havecur && rename(cur, tmp)) || rename(prev, cur) || (havecur && rename(tmp, prev)) ? 1 : 0;
		}
		hw_store_unlock(fd);
		return r;
	}
	usage();
	return 2;
}

static int cmd_donation(int argc, char **argv)
{
	if (argc < 1) { usage(); return 2; }
	if (!strcmp(argv[0], "start") && argc == 2) {
		if (hw_donation_start(argv[1])) { fprintf(stderr, "glassine-handwriting: licence is CC0-1.0 or CC-BY-4.0\n"); return 1; }
		return 0;
	}
	if (!strcmp(argv[0], "list")) {
		char lic[32];
		char donor[40];
		printf("licence\t%s\nsamples\t%ld\ndonor\t%s\n", hw_donation_licence(lic, sizeof lic) ? lic : "-",
		       hw_donation_count(), hw_donor_id(donor, sizeof donor) ? donor : "-");
		return 0;
	}
	if (!strcmp(argv[0], "donor") && (argc == 1 || (argc == 2 && !strcmp(argv[1], "new")))) {
		char donor[40];
		if (argc == 2) {
			if (hw_donor_new(donor, sizeof donor)) { fprintf(stderr, "glassine-handwriting: can't write the donor ID\n"); return 1; }
		} else if (!hw_donor_id(donor, sizeof donor)) snprintf(donor, sizeof donor, "-");
		printf("%s\n", donor);
		return 0;
	}
	if (!strcmp(argv[0], "write") && argc == 2) return hw_donation_write(argv[1]) ? 1 : 0;
	if (!strcmp(argv[0], "erase")) return hw_donation_erase() ? 1 : 0;
	if (!strcmp(argv[0], "remove") && argc == 2) {
		int r = hw_donation_remove(argv[1]);
		if (r == 0) fprintf(stderr, "glassine-handwriting: no donated sample %s\n", argv[1]);
		return r == 1 ? 0 : 1;
	}
	if (!strcmp(argv[0], "add") && argc == 2) {
		/* one of the person's own samples, picked by them */
		char lic[32];
		if (!hw_donation_licence(lic, sizeof lic)) { fprintf(stderr, "glassine-handwriting: no donation started\n"); return 1; }
		int err;
		char *line = hw_samples_line(argv[1], NULL, &err);
		/* once: a sample already there stays one */
		int r = !line ? 1 : hw_donation_has(argv[1]) == 1 ? 0 : hw_donation_add(line) ? 1 : 0;
		if (!line) fprintf(stderr, err ? "glassine-handwriting: can't read the samples\n" : "glassine-handwriting: no sample %s\n", argv[1]);
		free(line);
		return r;
	}
	if (!strcmp(argv[0], "samples") && argc == 1) {
		char (*ids)[17];
		size_t n;
		if (hw_donation_ids(&ids, &n)) return 1;
		for (size_t i = 0; i < n; i++) puts(ids[i]);
		free(ids);
		return 0;
	}
	if (!strcmp(argv[0], "earlier") && (argc == 1 || (argc == 3 && !strcmp(argv[1], "-c")))) {
		/* the prompted samples written to shipped prompts that the donation hasn't got:
		 * the ones kept before donating was on, to offer (spec 002 FR-011) */
		const struct hw_index_entry *es;
		size_t n;
		if (hw_samples_index(&es, &n)) return 1;
		for (size_t i = 0; i < n; i++) {
			if (argc == 3 && strcmp(es[i].meta.client, argv[2])) continue;
			if (strcmp(es[i].meta.source, "prompted") || hw_donation_has(es[i].meta.id) != 0) continue;
			char base[36];
			snprintf(base, sizeof base, "%.*s", (int)strcspn(es[i].meta.lang, "-_"), es[i].meta.lang);
			if (shipped_prompt_of(es[i].meta.lang, es[i].text) || (strcmp(base, es[i].meta.lang) && shipped_prompt_of(base, es[i].text))) {
				struct buf b = { 0 };
				bfmt(&b, "%s\t%lld\t%s\t", es[i].meta.id, es[i].meta.time, es[i].meta.lang);
				besc(&b, es[i].text);
				puts(b.s);
				free(b.s);
			}
		}
		return 0;
	}
	if (!strcmp(argv[0], "prompts")) {
		char p[4200];
		snprintf(p, sizeof p, "%s/%s/prompts.txt", hw_models_dir(), argc > 1 ? argv[1] : "en");
		FILE *f = fopen(p, "re");
		if (!f) { fprintf(stderr, "glassine-handwriting: %s: %s\n", p, strerror(errno)); return 1; }
		char line[1024];
		while (fgets(line, sizeof line, f)) fputs(line, stdout);
		fclose(f);
		return 0;
	}
	usage();
	return 2;
}

static double now_s(void)
{
	struct timespec t;
	clock_gettime(CLOCK_THREAD_CPUTIME_ID, &t);   /* CPU time: a busy host skews wall time */
	return (double)t.tv_sec + (double)t.tv_nsec / 1e9;
}

static int cmp_double(const void *a, const void *b)
{
	double x = *(const double *)a, y = *(const double *)b;
	return (x > y) - (x < y);
}

/* one character given as its UTF-8 */
static int one_char(const char *s, unsigned *cp)
{
	unsigned c[2];
	if (hw_utf8_decode(s, c, 2) != 1 || c[0] == ' ' || c[0] < 0x21) return 0;
	*cp = c[0];
	return 1;
}

static void print_occ(const struct hw_occ *o, void *arg)
{
	static const char *st[] = { "usable", "out", "way-out", "unread", "joined-before", "joined-after", "odd" };
	(void)arg;
	struct buf b = { 0 };
	bfmt(&b, "sample\t%s\t%d\t%s\t%d\t", o->id, o->pos, st[o->state], o->variant);
	besc(&b, o->text);
	puts(b.s);
	free(b.s);
}

/* read / bench: sample-format lines from FILE */
static int cmd_letters(int argc, char **argv)
{
	const char *sub = argc > 0 ? argv[0] : "status";
	if (!strcmp(sub, "build")) {
		struct hw_letters_opts o = { 0, 0, 1, 0 };
		unsigned one = 0;
		for (int i = 1; i < argc; i++) {
			if (!strcmp(argv[i], "-f")) o.force = 1;
			else if (!strcmp(argv[i], "-r")) o.requested = 1;
			else if (!strcmp(argv[i], "--progress")) o.progress = 1;
			else if (!strcmp(argv[i], "-c") && i + 1 < argc && one_char(argv[i + 1], &one)) i++;
			else { usage(); return 2; }
		}
		/* asked for or not, it runs at the lowest priority: the device stays usable */
		if (nice(19) == -1) {}
		if (one) {
			int r = hw_letters_relearn(one, o.progress ? 2 : 1);
			if (r != 0) return r < 0 ? 1 : 0;
			/* the empty model (none built yet): the character learned with the rest */
			o.requested = 1;
		}
		return hw_letters_run(&o) < 0 ? 1 : 0;
	}
	if (!strcmp(sub, "mark")) {
		/* letters mark KIND CHAR ID... (FR-031) */
		static const char *kinds[] = { "clear", "out", "way-out", "favourite" };
		unsigned cp;
		int kind = -1;
		if (argc < 4 || !one_char(argv[2], &cp)) { usage(); return 2; }
		for (int k = 0; k < 4; k++) if (!strcmp(argv[1], kinds[k])) kind = k;
		if (kind < 0) { usage(); return 2; }
		size_t n = (size_t)argc - 3;
		char (*ids)[17] = calloc(n + 1, sizeof *ids);
		if (!ids) return 1;
		for (size_t i = 0; i < n; i++) {
			if (strlen(argv[3 + i]) != 16) { free(ids); usage(); return 2; }
			memcpy(ids[i], argv[3 + i], 17);
		}
		int r = hw_mark_set((const char (*)[17])ids, n, cp, kind);
		free(ids);
		if (r == -3) { puts("error\tno-such-sample"); return 1; }
		if (r) return 1;
		puts("marked");
		return 0;
	}
	if (!strcmp(sub, "marks")) {
		struct hw_mark *m;
		size_t n;
		if (argc != 1 || hw_marks(&m, &n)) return argc != 1 ? (usage(), 2) : 1;
		static const char *kinds[] = { "", "out", "way-out", "favourite" };
		for (size_t i = 0; i < n; i++) {
			char u[8];
			u[hw_utf8_encode(m[i].cp, u)] = 0;
			struct buf b = { 0 };
			bfmt(&b, "mark\t%s\t", m[i].id);
			besc(&b, u);
			bfmt(&b, "\t%s", kinds[m[i].kind]);
			puts(b.s);
			free(b.s);
		}
		free(m);
		return 0;
	}
	if (!strcmp(sub, "samples")) {
		/* letters samples CHAR: where it is written and how each counts (the character sheet) */
		unsigned cp;
		if (argc != 2 || !one_char(argv[1], &cp)) { usage(); return 2; }
		if (nice(10) == -1) {}
		return hw_letters_occurrences(cp, print_occ, NULL) ? 1 : 0;
	}
	if (argc != 1) { usage(); return 2; }
	if (!strcmp(sub, "show")) {
		struct hw_letters L;
		int r = hw_letters_load(&L);
		if (r < 0) return 1;
		if (!r) return 0;
		size_t len;
		char *t = hw_letters_format(&L, &len);
		hw_letters_free(&L);
		if (!t) return 1;
		fwrite(t, 1, len, stdout);
		free(t);
		return 0;
	}
	if (!strcmp(sub, "status")) {
		struct hw_letters L;
		int r = hw_letters_load(&L);
		if (r < 0) return 1;
		char now[17];
		if (hw_letters_inputs(now)) { if (r == 1) hw_letters_free(&L); return 1; }
		/* the counts from the samples as they are now, built model or not (FR-030); the
		 * versions from the model as built */
		struct hw_lcount *c;
		size_t nc;
		long usable;
		if (hw_letters_usable(&c, &nc, &usable, NULL)) { if (r == 1) hw_letters_free(&L); return 1; }
		/* before the first build the model is empty (FR-008): up to date while no sample would
		 * teach it anything */
		printf("state\t%s\n", r == 0 ? (usable ? "outdated" : "current")
					      : strcmp(L.inputs, now) || hw_letters_marks_changed(&L) ? "outdated" : "current");
		int covered = 0;
		for (size_t i = 0; i < nc; i++) covered += c[i].samples >= HW_LETTERS_MIN;
		printf("samples\t%ld\ncovered\t%d\n", usable, covered);
		for (size_t i = 0; i < nc; i++) {
			int nvar = 0;
			for (size_t k = 0; r == 1 && k < L.n; k++) if (L.l[k].cp == c[i].cp && L.l[k].covered) nvar = L.l[k].nvar;
			char u[8];
			u[hw_utf8_encode(c[i].cp, u)] = 0;
			struct buf b = { 0 };
			bstr(&b, "char\t");
			besc(&b, u);
			bfmt(&b, "\t%d\t%d", c[i].samples, nvar);
			puts(b.s);
			free(b.s);
		}
		free(c);
		if (r == 0) memset(&L, 0, sizeof L);    /* the empty model, as the font is made from it */
		int fcur = hw_font_current(&L);
		if (r == 1) hw_letters_free(&L);
		char name[256], path[4096];
		unsigned v;
		int f = hw_font_record(name, sizeof name, &v, path, sizeof path);
		if (f < 0) return 1;
		if (f) {
			struct buf b = { 0 };
			bstr(&b, "font\t");
			besc(&b, name);
			bfmt(&b, "\t%u\t", v);
			besc(&b, path);
			puts(b.s);
			free(b.s);
			/* whether it was made from the letters as they are in the model now */
			printf("font-letters\t%s\n", fcur ? "same" : "changed");
			/* the nib angle its Calligraphy style was made with (FR-034) */
			char sp[HW_STYLES][4096];
			int nib;
			if (hw_font_styles(sp, &nib) == 1 && nib >= 0) printf("font-nib\t%d\n", nib);
		} else {
			puts("font\t-");
		}
		return 0;
	}
	usage();
	return 2;
}

/* a style by its name, in any case; -1 none */
static int style_of(const char *s)
{
	for (int k = 0; k < HW_STYLES; k++) if (!strcasecmp(s, hw_font_style_names[k])) return k;
	return -1;
}

static int cmd_font(int argc, char **argv)
{
	const char *sub = argc > 0 ? argv[0] : "status", *name = NULL, *file = NULL;
	int style = -1, nib = -1, random = -1;
	for (int i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "-n") && i + 1 < argc) name = argv[++i];
		else if (!strcmp(argv[i], "--random")) random = 1;
		else if (!strcmp(argv[i], "--no-random")) random = 0;
		else if (!strcmp(argv[i], "--style") && i + 1 < argc) { if ((style = style_of(argv[++i])) < 0) { usage(); return 2; } }
		else if (!strcmp(argv[i], "--nib") && i + 1 < argc) {
			char *e;
			long d = strtol(argv[++i], &e, 10);
			if (*e || e == argv[i] || d < HW_FONT_NIB_MIN || d > HW_FONT_NIB_MAX) { usage(); return 2; }
			nib = (int)d;
		}
		else if (!file && (!strcmp(sub, "build") || !strcmp(sub, "export"))) file = argv[i];
		else { usage(); return 2; }
	}
	if (style >= 0 && strcmp(sub, "build") && strcmp(sub, "widths")) { usage(); return 2; }
	if (nib >= 0 && strcmp(sub, "build") && strcmp(sub, "widths") && strcmp(sub, "install")) { usage(); return 2; }
	/* random alternates (FR-040): asked for at a build or an install only */
	if (random >= 0 && strcmp(sub, "install") && (strcmp(sub, "build") || !random)) { usage(); return 2; }
	if (!strcmp(sub, "install")) {
		/* always Autograph (FR-011): a name is for an export */
		if (name) { usage(); return 2; }
		return hw_font_install(nib, random, 1) < 0 ? 1 : 0;
	}
	if (!strcmp(sub, "export")) {
		/* export -n NAME DIR: the three styles under the person's name (FR-012) */
		if (!name || !file) { usage(); return 2; }
		int r = hw_font_export(name, file, 1);
		if (r == -2) { fputs("glassine-handwriting: a font name is 1 to 63 bytes of UTF-8 without control characters\n", stderr); return 2; }
		return r < 0 ? 1 : 0;
	}
	if (name && strcmp(sub, "build")) { usage(); return 2; }
	if (!strcmp(sub, "auto")) {
		if (argc != 1) { usage(); return 2; }
		/* the background's work: the lowest priority, the device stays usable */
		if (nice(19) == -1) {}
#ifdef SCHED_IDLE
		struct sched_param spr = { 0 };
		sched_setscheduler(0, SCHED_IDLE, &spr);
#endif
		return hw_font_auto(1) < 0 ? 1 : 0;
	}
	if (!strcmp(sub, "show")) {
		/* the model as Autograph draws it: the letters over the base (the preview) */
		if (argc != 1) { usage(); return 2; }
		struct hw_letters L;
		int r = hw_letters_load(&L);
		if (r < 0) return 1;
		if (!r) memset(&L, 0, sizeof L);
		size_t len;
		char *t = hw_font_model_format(&L, &len);
		hw_letters_free(&L);
		if (!t) return 1;
		fwrite(t, 1, len, stdout);
		free(t);
		return 0;
	}
	if (!strcmp(sub, "remove")) return hw_font_remove() < 0 ? 1 : 0;
	if (!strcmp(sub, "status")) {
		char nm[256], path[4096], sp[HW_STYLES][4096];
		unsigned v;
		int f = hw_font_record(nm, sizeof nm, &v, path, sizeof path), fnib;
		if (f < 0 || hw_font_styles(sp, &fnib) < 0) return 1;
		if (!f) { puts("none"); return 0; }
		struct buf b = { 0 };
		besc(&b, nm);
		bfmt(&b, "\t%u\t", v);
		besc(&b, path);
		/* then each style's file and the nib angle (FR-034) */
		for (int k = 0; k < HW_STYLES; k++) {
			if (!sp[k][0]) continue;
			bfmt(&b, "\nstyle\t%s\t", hw_font_style_names[k]);
			besc(&b, sp[k]);
		}
		if (fnib >= 0) bfmt(&b, "\nnib\t%d", fnib);
		if (hw_font_random() == 1) bstr(&b, "\nrandom\ton");
		puts(b.s);
		free(b.s);
		return 0;
	}
	if ((!strcmp(sub, "build") && file) || !strcmp(sub, "widths")) {
		struct hw_letters L;
		int r = hw_letters_load(&L);
		if (r < 0) return 1;
		if (!r) memset(&L, 0, sizeof L);         /* the empty model: the base alone */
		if (style < 0) style = HW_STYLE_REGULAR;
		if (nib < 0) {
			char sp[HW_STYLES][4096];
			if (hw_font_styles(sp, &nib) != 1 || nib < 0) nib = HW_FONT_NIB_DEFAULT;
		}
		if (!strcmp(sub, "widths")) {
			/* testing: the ink's width at each point of every variant's strokes, as the font
			 * outlines them (docs/recognizer.md) */
			double lo, hi;
			hw_font_nib_widths(&L, &lo, &hi);
			printf("{\"style\":\"%s\",\"nib\":%d,\"ink_width\":%.6g,\"nib_min\":%.6g,\"nib_max\":%.6g}\n",
			       hw_font_style_names[style], nib, L.m.ink, lo, hi);
			for (size_t i = 0; i < L.n; i++)
				for (int k = 0; k < L.l[i].nvar; k++) {
					const struct hw_variant *x = &L.l[i].var[k];
					for (size_t j = 0; j < x->nstrokes; j++) {
						double *w = malloc((x->s[j].n + 1) * sizeof *w);
						if (!w) continue;
						hw_font_widths(&L, x, j, style, nib, w);
						char u[8];
						u[hw_utf8_encode(L.l[i].cp, u)] = 0;
						struct buf b = { 0 };
						bstr(&b, "{\"char\":\"");
						for (const char *c = u; *c; c++) bfmt(&b, *c == '"' || *c == '\\' ? "\\%c" : "%c", *c);
						bfmt(&b, "\",\"variant\":%d,\"stroke\":%zu,\"widths\":[", k, j);
						for (size_t q = 0; q < x->s[j].n; q++) bfmt(&b, "%s%.6g", q ? "," : "", w[q]);
						bstr(&b, "]}");
						puts(b.s);
						free(b.s);
						free(w);
					}
				}
			hw_letters_free(&L);
			return 0;
		}
		unsigned v = 0;
		if (hw_font_record(NULL, 0, &v, NULL, 0) != 1) v = 0;
		size_t len;
		unsigned char *t = hw_font_build_style(&L, name ? name : HW_FONT_NAME, v + 1, style, nib, random == 1, &len);
		hw_letters_free(&L);
		if (!t) return 1;
		FILE *f = fopen(file, "we");
		if (!f) { free(t); fprintf(stderr, "glassine-handwriting: %s: %s\n", file, strerror(errno)); return 1; }
		int bad = fwrite(t, 1, len, f) != len;
		free(t);
		if (fclose(f) || bad) return 1;
		return 0;
	}
	usage();
	return 2;
}

static int cmd_read(int argc, char **argv, int bench)
{
	const char *lang = "en", *file = NULL;
	int want = 1, greedy = 0;
	for (int i = 0; i < argc; i++) {
		if (!strcmp(argv[i], "-l") && i + 1 < argc) lang = argv[++i];
		else if (!strcmp(argv[i], "-n") && i + 1 < argc) want = atoi(argv[++i]);
		else if (!strcmp(argv[i], "-g")) greedy = 1;     /* the best path, as the trainer reads: check_model.py */
		else file = argv[i];
	}
	if (!file || want < 1 || want > MAX_CANDS) { usage(); return 2; }
	struct hw_lang *l = hw_lang_get(lang);
	if (!l) { fprintf(stderr, "glassine-handwriting: no model for %s in %s\n", lang, hw_models_dir()); return 1; }
	FILE *f = strcmp(file, "-") ? fopen(file, "re") : stdin;
	if (!f) { fprintf(stderr, "glassine-handwriting: %s: %s\n", file, strerror(errno)); return 1; }
	char *line = NULL;
	size_t cap = 0, errs = 0, tot = 0, exact = 0, nl = 0, ntimes = 0, tcap = 0;
	double *times = NULL;
	long pts = 0;
	while (getline(&line, &cap, f) > 0) {
		struct hw_sample s;
		char err[128];
		if (hw_sample_parse(line, &s, err, sizeof err)) { fprintf(stderr, "skipped: %s\n", err); continue; }
		struct hw_stroke *st = calloc(s.nstrokes + 1, sizeof *st);
		size_t *np = calloc(s.nstrokes + 1, sizeof *np);
		hw_sample_strokes(&s, st);
		for (size_t i = 0; i < s.nstrokes; i++) { np[i] = s.strokes[i].n; pts += (long)s.strokes[i].n; }
		double t0 = now_s();
		struct hw_run r;
		struct hw_reading rd = { 0 };
		struct hw_size_ref sz;
		hw_size_ref_for(l->lang, &s.units, &s.area, NAN, &sz);
		if (!hw_run_lines(l, st, s.nstrokes, &sz, &r) && r.rows > 0) {
			r.npoints = np;
			if (greedy) {
				int lab[HW_MAX_LABELS];
				int n = hw_ctc_greedy(hw_run_dec(&r), r.T, r.C, lab, HW_MAX_LABELS);
				rd.n = 1;
				rd.c[0].len = n;
				for (int k = 0; k < n; k++) rd.c[0].cp[k] = l->model.charset[lab[k] - 1];
			} else {
				hw_read(l, &r, want, &rd);
			}
		}
		double t1 = now_s();
		hw_run_free(&r);
		if (ntimes == tcap) { tcap = tcap ? tcap * 2 : 256; times = realloc(times, tcap * sizeof *times); }
		times[ntimes++] = t1 - t0;
		unsigned ref[HW_MAX_LABELS];
		size_t nr = hw_utf8_decode(s.text, ref, HW_MAX_LABELS);
		if (rd.n) {
			errs += hw_edit(ref, nr, rd.c[0].cp, (size_t)rd.c[0].len);
			exact += hw_edit(ref, nr, rd.c[0].cp, (size_t)rd.c[0].len) == 0;
		} else {
			errs += nr;
		}
		tot += nr;
		nl++;
		if (!bench) {
			struct buf b = { 0 };
			besc(&b, s.text);
			for (int c = 0; c < rd.n; c++) {
				char t[4 * HW_MAX_LABELS + 1];
				text_of(rd.c[c].cp, rd.c[c].len, t, sizeof t);
				bstr(&b, "\t");
				besc(&b, t);
			}
			puts(b.s ? b.s : "");
			free(b.s);
		}
		free(st); free(np);
		hw_sample_free(&s);
	}
	free(line);
	if (f != stdin) fclose(f);
	if (nl) {
		qsort(times, ntimes, sizeof *times, cmp_double);
		struct rusage ru;
		getrusage(RUSAGE_SELF, &ru);
		fprintf(bench ? stdout : stderr,
			"lines %zu  CER %.2f%%  exact %.1f%%  CPU ms/line median %.2f p95 %.2f  points/line %.0f  max RSS %ld KiB\n",
			nl, 100.0 * (double)errs / (double)(tot ? tot : 1), 100.0 * (double)exact / (double)nl,
			1000 * times[ntimes / 2], 1000 * times[(size_t)(0.95 * (double)(ntimes - 1))], (double)pts / (double)nl,
			ru.ru_maxrss);
	}
	free(times);
	return 0;
}

/* calibrate FILE: the temperature of the head in use (the base model's, or the person's
 * adaptation) fitted on sample-format lines held back from its training (docs/recognizer.md,
 * Calibration) */
static int cmd_calibrate(int argc, char **argv)
{
	const char *lang = "en", *file = NULL;
	for (int i = 0; i < argc; i++) {
		if (!strcmp(argv[i], "-l") && i + 1 < argc) lang = argv[++i];
		else if (file) { usage(); return 2; }
		else file = argv[i];
	}
	if (!file || !valid_lang(lang)) { usage(); return 2; }
	struct hw_lang *l = hw_lang_get(lang);
	if (!l) { fprintf(stderr, "glassine-handwriting: no model for %s in %s\n", lang, hw_models_dir()); return 1; }
	FILE *f = strcmp(file, "-") ? fopen(file, "re") : stdin;
	if (!f) { fprintf(stderr, "glassine-handwriting: %s: %s\n", file, strerror(errno)); return 1; }
	struct hw_calib_item *it = NULL;
	size_t n = 0, cap = 0;
	char *line = NULL;
	size_t lcap = 0;
	while (getline(&line, &lcap, f) > 0) {
		struct hw_sample s;
		char err[128];
		if (hw_sample_parse(line, &s, err, sizeof err)) continue;
		unsigned cp[HW_MAX_LABELS];
		size_t nc = hw_utf8_decode(s.text, cp, HW_MAX_LABELS);
		int *lab = nc && nc <= HW_MAX_LABELS ? malloc(nc * sizeof *lab) : NULL;
		int ok = lab != NULL;
		for (size_t k = 0; ok && k < nc; k++) ok = (lab[k] = hw_class_of(&l->model, cp[k])) != 0;
		struct hw_stroke *st = ok ? calloc(s.nstrokes + 1, sizeof *st) : NULL;
		struct hw_run r = { 0 };
		if (st) {
			hw_sample_strokes(&s, st);
			struct hw_size_ref sz;
			hw_size_ref_for(l->lang, &s.units, &s.area, NAN, &sz);
			if (!hw_run_lines(l, st, s.nstrokes, &sz, &r) && r.T > 0) {
				if (n == cap) { cap = cap ? cap * 2 : 256; it = realloc(it, cap * sizeof *it); }
				/* the ink's own frames (the size as reading weighs it), not calibrated */
				it[n++] = (struct hw_calib_item){ r.logp, r.T, r.C, lab, (int)nc };
				r.logp = NULL;
				lab = NULL;
			}
		}
		hw_run_free(&r);
		free(st); free(lab);
		hw_sample_free(&s);
	}
	free(line);
	if (f != stdin) fclose(f);
	double before = 0, after = 0, t = hw_calib_fit(it, n, &before, &after);
	if (t > 0) {
		printf("temperature\t%.4f\t%zu\t%.4f\t%.4f\n", t, n, before, after);
		printf("line\ttemperature %016llx %.4f\n", (unsigned long long)l->model.hash, t);
	} else
		printf("temperature\tnone\t%zu\n", n);
	for (size_t i = 0; i < n; i++) { free((void *)it[i].logp); free((void *)it[i].lab); }
	free(it);
	return t > 0 ? 0 : 1;
}

static int cmd_writer(int argc, char **argv)
{
	if (argc == 1 && !strcmp(argv[0], "new")) {
		char id[17];
		if (hw_writer_new(id)) { fputs("glassine-handwriting: can't create a writer's store\n", stderr); return 1; }
		puts(id);
		return 0;
	}
	if (argc == 1 && !strcmp(argv[0], "list")) {
		char (*ws)[17];
		size_t n;
		if (hw_writers_list(&ws, &n)) return 1;
		for (size_t i = 0; i < n; i++) {
			if (hw_store_set_writer(ws[i])) continue;
			const struct hw_index_entry *es;
			size_t ns = 0;
			if (hw_samples_index(&es, &ns)) ns = 0;
			printf("%s\t%zu\t%ld\n", ws[i], ns, hw_donation_count());
		}
		hw_store_set_person();
		free(ws);
		return 0;
	}
	if (argc == 2 && !strcmp(argv[0], "remove")) {
		int r = hw_writer_remove(argv[1]);
		if (r == 0) { fputs("unknown-writer\n", stderr); return 1; }
		if (r < 0) { fputs("glassine-handwriting: can't remove the writer's store\n", stderr); return 1; }
		puts("removed");
		return 0;
	}
	usage();
	return 2;
}

/* ---------------------------------------------------------------- the person's own models (spec 006) */

static void put_field(const char *s)
{
	if (!*s) { fputs("-", stdout); return; }
	for (; *s; s++) {
		if (*s == '\\') fputs("\\\\", stdout);
		else if (*s == '\t') fputs("\\t", stdout);
		else if (*s == '\n') fputs("\\n", stdout);
		else putchar(*s);
	}
}

static void put_refused(const char *reason, const char *detail)
{
	printf("refused\t%s\t", reason);
	put_field(detail);
	putchar('\n');
}

/* the training data's end recorded in a model file's header, 0 when none */
static long long model_until(const char *path)
{
	uint32_t w[16];
	FILE *f = fopen(path, "rbe");
	if (!f) return 0;
	size_t got = fread(w, 4, 16, f);
	fclose(f);
	return got == 16 ? (long long)((uint64_t)w[12] | (uint64_t)w[13] << 32) : 0;
}

/* src copied to dst through dst.tmp, 0600 */
static int copy_file(const char *src, const char *dst)
{
	char tmp[4400];
	snprintf(tmp, sizeof tmp, "%s.tmp", dst);
	int in = open(src, O_RDONLY | O_CLOEXEC), out = in < 0 ? -1 : open(tmp, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
	int ok = in >= 0 && out >= 0;
	char b[65536];
	ssize_t r;
	while (ok && (r = read(in, b, sizeof b)) != 0) {
		if (r < 0) { ok = errno == EINTR; continue; }
		for (ssize_t o = 0; ok && o < r;) {
			ssize_t w = write(out, b + o, (size_t)(r - o));
			if (w < 0) ok = errno == EINTR; else o += w;
		}
	}
	if (out >= 0 && (fsync(out) || close(out))) ok = 0;
	if (in >= 0) close(in);
	if (ok && rename(tmp, dst)) ok = 0;
	if (!ok) unlink(tmp);
	return ok ? 0 : -1;
}

static int cmd_model(int argc, char **argv)
{
	int first = argc > 0 && argv[0][0] != '-';
	const char *lang = "en", *sub = first ? argv[0] : "status", *args[3] = { 0 };
	int want = 0, na = 0;
	for (int i = first; i < argc; i++) {
		if (!strcmp(argv[i], "-l") && i + 1 < argc) lang = argv[++i];
		else if (!strcmp(argv[i], "-k") && i + 1 < argc) { if (!(want = hw_kind_of(argv[++i]))) { usage(); return 2; } }
		else if (na < 3) args[na++] = argv[i];
		else { usage(); return 2; }
	}
	if (!valid_lang(lang)) { usage(); return 2; }
	char reason[32], detail[200];
	int kind = 0;
	if (!strcmp(sub, "status") && !na) {
		for (int k = HW_KIND_RECOGNIZER; k <= HW_KIND_ALIGNER; k++)
			printf("use\t%s\t%s\n", hw_kind_name(k), hw_local_chosen(k) ? "local" : "shipped");
		for (int k = HW_KIND_RECOGNIZER; k <= HW_KIND_ALIGNER; k++) {
			struct hw_resolved r;
			hw_model_resolve(lang, k, &r);
			printf("inuse\t%s\t%s\n", hw_kind_name(k), r.local ? "local" : r.st.st_ino ? "shipped" : "none");
		}
		for (int k = HW_KIND_RECOGNIZER; k <= HW_KIND_ALIGNER; k++) {
			char p[4300];
			struct stat st;
			if (hw_local_path(p, sizeof p, lang, k) || stat(p, &st)) { printf("local\t%s\tnone\n", hw_kind_name(k)); continue; }
			printf("local\t%s\t", hw_kind_name(k));
			if (hw_model_check(p, lang, k, NULL, reason, sizeof reason, detail, sizeof detail)) put_refused(reason, detail);
			else printf("ready\t%lld\t%lld\t%lld\n", (long long)st.st_size, (long long)st.st_mtim.tv_sec, model_until(p));
		}
		return 0;
	}
	if (!strcmp(sub, "check") && na == 1) {
		if (hw_model_check(args[0], lang, want, &kind, reason, sizeof reason, detail, sizeof detail)) {
			put_refused(reason, detail);
			return 1;
		}
		printf("ok\t%s\n", hw_kind_name(kind));
		return 0;
	}
	if (!strcmp(sub, "install") && na == 1) {
		if (hw_model_check(args[0], lang, want, &kind, reason, sizeof reason, detail, sizeof detail)) {
			put_refused(reason, detail);
			return 1;
		}
		char d[4100], p[4300];
		if (hw_local_dir(d, sizeof d, NULL) || hw_local_path(p, sizeof p, lang, kind)) return 1;
		/* the directories on the way (the data home, glassine/) made when missing, as the store makes them */
		for (char *q = d + 1; *q; q++)
			if (*q == '/') { *q = 0; if (mkdir(d, 0700) && errno != EEXIST) { perror("glassine-handwriting"); return 1; } *q = '/'; }
		if ((mkdir(d, 0700) && errno != EEXIST) || chmod(d, 0700)) { perror("glassine-handwriting"); return 1; }
		hw_local_dir(d, sizeof d, lang);
		if ((mkdir(d, 0700) && errno != EEXIST) || chmod(d, 0700)) { perror("glassine-handwriting"); return 1; }
		if (copy_file(args[0], p)) { fprintf(stderr, "glassine-handwriting: can't copy to %s\n", p); return 1; }
		if (hw_conf_set(hw_kind_name(kind), "local")) return 1;
		printf("installed\t%s\t%s\n", hw_kind_name(kind), lang);
		return 0;
	}
	if (!strcmp(sub, "use") && na == 2 && (kind = hw_kind_of(args[0])) &&
	    (!strcmp(args[1], "shipped") || !strcmp(args[1], "local")))
		return hw_conf_set(hw_kind_name(kind), args[1]) ? 1 : 0;
	if (!strcmp(sub, "remove") && na == 1 && (kind = hw_kind_of(args[0]))) {
		char p[4300];
		if (hw_local_path(p, sizeof p, lang, kind)) return 1;
		/* the shipped model chosen first: a file placed afterwards waits for the person's choice */
		if (hw_conf_set(hw_kind_name(kind), "shipped")) return 1;
		if (unlink(p)) {
			if (errno != ENOENT) { perror("glassine-handwriting"); return 1; }
			puts("none");
			return 0;
		}
		puts("removed");
		return 0;
	}
	usage();
	return 2;
}

static int cmd_kit(int argc, char **argv)
{
	const char *lang = "en", *sub = argc > 0 ? argv[0] : "status";
	if (hw_store_writer()) { fputs("writer-store\n", stderr); return 2; }
	struct hw_kit_opts ko = { "en", 0, 0, 0, 0 };
	int all = 0, na = 0;
	const char *pos[4];
	const char *setid = NULL;
	long minutes = -1, mib = -1, limit = 100;
	for (int i = argc > 0 ? 1 : 0; i < argc; i++) {
		const char *a = argv[i], *v = i + 1 < argc ? argv[i + 1] : NULL;
		if (!strcmp(a, "-l") && v) lang = argv[++i];
		else if (!strcmp(a, "-f")) ko.force = 1;
		else if (!strcmp(a, "-r")) ko.requested = 1;
		else if (!strcmp(a, "--progress")) ko.progress = 1;
		else if (!strcmp(a, "--all")) all = 1;
		else if (!strcmp(a, "--max-lines") && v) ko.max_lines = atol(argv[++i]);
		else if (!strcmp(a, "--minutes") && v) minutes = atol(argv[++i]);
		else if (!strcmp(a, "--mib") && v) mib = atol(argv[++i]);
		else if (!strcmp(a, "--set") && v) setid = argv[++i];
		else if (!strcmp(a, "--limit") && v) limit = atol(argv[++i]);
		else if (a[0] != '-' && na < 4) pos[na++] = a;
		else { usage(); return 2; }
	}
	if (!valid_lang(lang)) { usage(); return 2; }
	ko.lang = lang;
	if (!strcmp(sub, "status") && !na) {
		struct hw_kit_status s;
		if (hw_kit_status(lang, &s)) return 1;
		/* architecture 2 (2): usable by generate --own (the Write page's Generator), no kit lines */
		const char *state = !s.generator || s.generator == 2 ? "no-generator" : s.generator < 0 ? "generator-unusable" : !s.learning ? "learning-off"
		    : !s.enabled ? "off" : !s.base ? "no-model" : s.real < s.need ? "waiting"
		    : s.secs_today >= s.secs_limit ? "limit-time" : s.bytes_all >= s.bytes_limit ? "limit-space"
		    : s.lines >= s.target ? "done" : "ready";
		printf("state\t%s\n", state);
		printf("generator\t%s\t%s\n", s.generator > 0 ? "usable" : s.generator < 0 ? "unusable" : "missing", s.generator_id);
		printf("switch\t%s\n", s.enabled ? "on" : "off");
		printf("samples\t%ld\t%ld\t%ld\n", s.real, s.need, s.real < s.need ? s.need - s.real : 0L);
		printf("lines\t%ld\t%ld\t%lld\n", s.lines, s.target, s.bytes);
		printf("last\t%lld\n", s.last);
		printf("rejected\t%ld\n", s.rejected);
		printf("time\t%ld\t%ld\n", s.secs_today, s.secs_limit);
		printf("space\t%lld\t%lld\n", s.bytes_all, s.bytes_limit);
		printf("stop\t%s\t%lld\n", s.stop[0] ? s.stop : "-", s.stop_time);
		printf("running\t%ld\n", hw_kit_running());
		return 0;
	}
	if (!strcmp(sub, "list") && !na) {
		struct hw_kit_list l;
		if (hw_kit_list(lang, &l)) return 1;
		for (size_t i = 0; i < l.n; i++) printf("%s\t%s\t%lld\t%s\n", l.l[i].id, l.l[i].lang, l.l[i].time, l.l[i].text);
		hw_kit_list_free(&l);
		return 0;
	}
	if (!strcmp(sub, "show") && na == 1) {
		char *j = hw_kit_line(pos[0]);
		if (!j) return 1;
		puts(j);
		free(j);
		return 0;
	}
	if (!strcmp(sub, "remove") && (na == 1 || all)) {
		if (all) {
			long n = hw_kit_remove_all(argc > 2 && !strcmp(argv[argc - 2], "-l") ? lang : NULL);
			if (n < 0) return 1;
			printf("%ld\n", n);
			return 0;
		}
		int r = hw_kit_remove(pos[0]);
		if (r < 0) return 1;
		puts(r ? "removed" : "none");
		return 0;
	}
	if (!strcmp(sub, "switch") && na <= 1) {
		if (!na) { puts(hw_kit_enabled() ? "on" : "off"); return 0; }
		if (strcmp(pos[0], "on") && strcmp(pos[0], "off")) { usage(); return 2; }
		return hw_conf_set("generation", pos[0]) ? 1 : 0;
	}
	if (!strcmp(sub, "limits") && !na) {
		char v[24];
		if (minutes >= 0) { snprintf(v, sizeof v, "%ld", minutes); if (hw_conf_set("generation_minutes", v)) return 1; }
		if (mib >= 0) { snprintf(v, sizeof v, "%ld", mib); if (hw_conf_set("generation_mib", v)) return 1; }
		printf("minutes\t%ld\nmib\t%ld\n", hw_kit_minutes(), hw_kit_mib());
		return 0;
	}
	if (!strcmp(sub, "run") && !na) {
		if (ko.requested && nice(19) == -1) {}
		return hw_kit_run(&ko) < 0 ? 1 : 0;
	}
	if (!strcmp(sub, "spot") && na <= 1) {
		char p[4096];
		if (na) snprintf(p, sizeof p, "%s", pos[0]);
		else {
			const char *x = getenv("XDG_DATA_HOME"), *h = getenv("HOME");
			if (x && *x) snprintf(p, sizeof p, "%s/glassine/handwriting-spot/answers.jsonl", x);
			else snprintf(p, sizeof p, "%s/.local/share/glassine/handwriting-spot/answers.jsonl", h ? h : "");
		}
		struct hw_kit_spot sp;
		if (limit < 1 || hw_kit_spot(p, setid, limit, &sp)) { fprintf(stderr, "glassine-handwriting: %s: %s\n", p, strerror(errno)); return 1; }
		/* SC-003: 65 % or lower over 100 first answers */
		printf("spot\t%ld\t%ld\t%ld\t%ld\t%s\t%s\n", sp.first, sp.own, sp.imitation, sp.cant,
		       sp.rate < 0 ? "-" : (snprintf(p, sizeof p, "%.4f", sp.rate), p),
		       sp.first >= 100 && sp.rate >= 0 ? (sp.rate <= 0.65 ? "pass" : "fail") : "open");
		return 0;
	}
	usage();
	return 2;
}

int main(int argc, char **argv)
{
	/* --writer WRITER: everything is for that writer's store */
	if (argc > 2 && !strcmp(argv[1], "--writer")) {
		if (hw_store_set_writer(argv[2])) { fputs("unknown-writer\n", stderr); return 1; }
		argv[2] = argv[0];
		argv += 2;
		argc -= 2;
		if (argc > 1 && argv[1][0] != '-') {
			const char *c = argv[1];
			if (!strcmp(c, "adapt") || !strcmp(c, "adaptation") || !strcmp(c, "letters") || !strcmp(c, "font") ||
			    !strcmp(c, "learning") || !strcmp(c, "model") || !strcmp(c, "kit")) { fputs("writer-store\n", stderr); return 2; }
			if (!strcmp(c, "writer")) { usage(); return 2; }
		}
	} else if (argc > 1 && !strcmp(argv[1], "--writer")) { usage(); return 2; }
	if (argc > 1 && argv[1][0] != '-') {
		const char *c = argv[1];
		if (!strcmp(c, "writer")) return cmd_writer(argc - 2, argv + 2);
		if (!strcmp(c, "samples")) return cmd_samples(argc - 2, argv + 2);
		if (!strcmp(c, "learning")) {
			if (argc == 2) { puts(hw_learning_on() ? "on" : "off"); return 0; }
			if (argc == 3 && (!strcmp(argv[2], "on") || !strcmp(argv[2], "off")))
				return hw_conf_set("learning", argv[2]) ? 1 : 0;
			usage();
			return 2;
		}
		if (!strcmp(c, "adapt")) {
			struct hw_adapt_opts o = { "en", 0, 40, 10, 5, 32, 8, 1e-3f, getenv("GLASSINE_HANDWRITING_DEBUG") ? 2 : 1, 0, 0, 0, 0 };
			int plan = 0;
			for (int i = 2; i < argc; i++) {
				const char *a = argv[i], *v = i + 1 < argc ? argv[i + 1] : NULL;
				if (!strcmp(a, "-f")) o.force = 1;
				else if (!strcmp(a, "-r")) o.requested = 1;
				else if (!strcmp(a, "--progress")) o.progress = 1;
				else if (!strcmp(a, "--plan")) plan = 1;
				else if (!strcmp(a, "--no-kit")) o.nokit = 1;
				else if (!strcmp(a, "--measure")) { o.measure = 1; o.force = 1; }
				else if (!strcmp(a, "-l") && v) { o.lang = v; i++; }
				else if (!strcmp(a, "--min-train") && v) { o.min_train = atoi(v); i++; }
				else if (!strcmp(a, "--min-held") && v) { o.min_held = atoi(v); i++; }
				else if (!strcmp(a, "--epochs") && v) { o.epochs = atoi(v); i++; }
				else if (!strcmp(a, "--rank") && v) { o.rank = atoi(v); i++; }
				else if (!strcmp(a, "--lr") && v) { o.lr = strtof(v, NULL); i++; }
				else { usage(); return 2; }
			}
			if (!valid_lang(o.lang) || o.epochs < 1 || o.rank < 0 || o.rank > 256 || o.min_held < 1) { usage(); return 2; }
			if (plan) {
				long tr, he, fr;
				if (hw_adapt_plan(o.lang, &tr, &he, &fr)) return 1;   /* it says why */
				printf("plan\t%ld\t%ld\t%ld\t%d\t%d\t%s\n", tr, he, fr, o.min_train, o.min_held,
				       hw_charging() ? "charging" : "battery");
				return 0;
			}
			if (o.progress) o.verbose = 0;
			/* asked for by the person: the device stays usable while it runs */
			if (o.requested && nice(19) == -1) {}
			/* a failure says why on stderr (hw_adapt_run) and exits 1, with --progress too */
			return hw_adapt_run(&o) < 0 ? 1 : 0;
		}
		if (!strcmp(c, "adaptation")) return cmd_adaptation(argc - 2, argv + 2);
		if (!strcmp(c, "languages") && argc == 2) {
			char names[MAX_READABLE][36];
			int n = readable_languages(names);
			for (int i = 0; i < n; i++) puts(names[i]);
			return 0;
		}
		if (!strcmp(c, "charging") && argc == 2) { puts(hw_charging() ? "charging" : "battery"); return 0; }
		if (!strcmp(c, "donation")) return cmd_donation(argc - 2, argv + 2);
		if (!strcmp(c, "letters")) return cmd_letters(argc - 2, argv + 2);
		if (!strcmp(c, "font")) return cmd_font(argc - 2, argv + 2);
		if (!strcmp(c, "read")) return cmd_read(argc - 2, argv + 2, 0);
		if (!strcmp(c, "bench")) return cmd_read(argc - 2, argv + 2, 1);
		if (!strcmp(c, "calibrate")) return cmd_calibrate(argc - 2, argv + 2);
		if (!strcmp(c, "model")) return cmd_model(argc - 2, argv + 2);
		if (!strcmp(c, "generate")) return hw_gen_cli(argc - 2, argv + 2);
		if (!strcmp(c, "kit")) return cmd_kit(argc - 2, argv + 2);
		usage();
		return 2;
	}
	int idle = IDLE_DEFAULT, adapt = 1;
	for (int i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "-i") && i + 1 < argc) idle = atoi(argv[++i]);
		else if (!strcmp(argv[i], "--no-adapt")) adapt = 0;
		else { usage(); return 2; }
	}
	return serve(idle, adapt);
}
