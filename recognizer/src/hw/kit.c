// SPDX-License-Identifier: GPL-2.0-or-later
// Kits (spec 010): generated lines for the recognizer's adaptation, kept apart from the person's
// samples. Everything is in the store (docs/recognizer.md, "Generated lines (kits)"):
//
//   kit/LANG/meta          header `glassine-handwriting-kit 1 BASE GENERATOR`, then style records
//                          (`s STYLE ID,ID,...`: the samples a style was worked out from) and line
//                          records (`l ID LANG BYTES TIME STYLE TEXT`), tab-separated, appended
//   kit/LANG/stats         `cursor N`, `rejected N`, `last T`, `stop REASON`, `stoptime T`: counts only
//   kit/LANG/lines/ID      one line, sample format v1 (synthetic) with provenance.generator and .kit
//   kit.budget             `DAY MILLISECONDS`: the device time used today
//   kit.run                the pid of the running run
//
// A line is never a sample: it is not in samples.jsonl, the index, an export, a donation, a count,
// and no function of the store that reads samples reads it. Generation never holds the store's lock
// except to append a finished line, and a line appended after an erase or a deletion is dropped.
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <json-c/json.h>
#include <math.h>
#include <signal.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#include "adapt.h"
#include "gen.h"
#include "gen_int.h"
#include "genq.h"
#include "genread.h"
#include "kit.h"
#include "match.h"
#include "model.h"
#include "recog.h"
#include "sample.h"
#include "store.h"

#define META_HEAD "glassine-handwriting-kit"
#define EX_DONE 0
#define EX_TIME 10
#define EX_SPACE 11
#define EX_NOTEXT 12
#define EX_CHANGED 13
#define EX_FAIL 14
#define EX_MAX 15
#define MAX_WORD 10
#define MAX_TEXT 100

/* ---------------------------------------------------------------- small things */

static char *slurp(const char *p, size_t *len)
{
	FILE *f = fopen(p, "re");
	if (!f) return NULL;
	fseek(f, 0, SEEK_END);
	long n = ftell(f);
	fseek(f, 0, SEEK_SET);
	char *b = malloc((size_t)(n > 0 ? n : 0) + 1);
	if (b && fread(b, 1, (size_t)n, f) != (size_t)n) { free(b); b = NULL; }
	fclose(f);
	if (b) { b[n] = 0; *len = (size_t)n; }
	return b;
}

static double now_s(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return (double)t.tv_sec + (double)t.tv_nsec * 1e-9;
}

static void rmtree(const char *p)
{
	struct stat st;
	if (lstat(p, &st)) return;
	if (S_ISDIR(st.st_mode)) {
		DIR *d = opendir(p);
		struct dirent *e;
		while (d && (e = readdir(d))) {
			if (!strcmp(e->d_name, ".") || !strcmp(e->d_name, "..")) continue;
			char q[4400];
			snprintf(q, sizeof q, "%s/%s", p, e->d_name);
			rmtree(q);
		}
		if (d) closedir(d);
		rmdir(p);
	} else unlink(p);
}

static void sanitize(char *s)
{
	for (; *s; s++) if ((unsigned char)*s < 0x20) *s = ' ';
}

static void hex16(char out[17], uint64_t v) { snprintf(out, 17, "%016llx", (unsigned long long)v); }

/* the kit's directory under the store: kit/LANG[@SET], the adaptation's name */
static void kit_rel(char *rel, size_t n, const char *lang)
{
	char a[160];
	hw_store_adaptation_dir(a, sizeof a, lang);
	snprintf(rel, n, "kit/%s", a + strlen("adaptation/"));
}

static int base_of(const char *lang, char *out, size_t n)
{
	if (hw_lang_base(lang, out, n)) { snprintf(out, n, "%s", lang); return -1; }
	return 0;
}

/* ---------------------------------------------------------------- settings and the package */

int hw_kit_enabled(void)
{
	char v[16];
	return !(hw_conf_get("generation", v, sizeof v) && !strcmp(v, "off"));
}

static long conf_num(const char *key, long def)
{
	char v[32];
	if (!hw_conf_get(key, v, sizeof v)) return def;
	char *e;
	long x = strtol(v, &e, 10);
	return *e || x < 0 || x > 1000000 ? def : x;
}

long hw_kit_minutes(void) { return conf_num("generation_minutes", HW_KIT_MINUTES); }
long hw_kit_mib(void) { return conf_num("generation_mib", HW_KIT_MIB); }
int hw_kit_reading(void)
{
	char v[16];
	return hw_conf_get("generation_read", v, sizeof v) && !strcmp(v, "on");
}

void hw_kit_generator_dir(char *out, size_t n)
{
	const char *e = getenv("GLASSINE_HANDWRITING_GENERATOR");
	if (e && *e) { snprintf(out, n, "%s", e); return; }
	const char *x = getenv("XDG_DATA_HOME"), *h = getenv("HOME");
	char p[4200];
	if (x && *x) snprintf(p, sizeof p, "%s/glassine/handwriting-generator/generator.ghg", x);
	else if (h && *h) snprintf(p, sizeof p, "%s/.local/share/glassine/handwriting-generator/generator.ghg", h);
	else p[0] = 0;
	struct stat st;
	if (p[0] && !stat(p, &st)) { p[strlen(p) - strlen("/generator.ghg")] = 0; snprintf(out, n, "%s", p); return; }
	snprintf(out, n, "/usr/share/glassine/handwriting-generator");
}

/* the generator and its statistics, loaded: 1 usable, 2 architecture 2 (generate --own only: no kit lines; *g
 * loaded, no statistics), 0 not installed, -1 unusable */
static int generator_open(struct hw_gen **g, struct hw_genq_pool **pool)
{
	char d[4200], p[4400], err[256];
	struct stat st;
	hw_kit_generator_dir(d, sizeof d);
	snprintf(p, sizeof p, "%s/generator.ghg", d);
	if (stat(p, &st)) return 0;
	if (hw_gen_load(g, p, err, sizeof err)) return -1;
	/* architecture 2 is the app's Generator option only (generate --own): it writes no kit lines */
	if (hw_gen2_of(*g)) return 2;
	snprintf(p, sizeof p, "%s/generator.ghq", d);
	if (hw_genq_pool_load(pool, p, err, sizeof err)) { hw_gen_free(*g); *g = NULL; return -1; }
	return 1;
}

/* ---------------------------------------------------------------- the kit's files */

struct style { char id[17]; char *ids; };
struct kit {
	char rel[192];
	char base[17], gen[17];         /* header: "" when the kit has no line yet */
	struct hw_kit_line *l;
	size_t n;
	struct style *st;
	size_t nst;
	long cursor, rejected;
	long long last, stoptime;
	char stop[24];
};

static void kit_free(struct kit *k)
{
	for (size_t i = 0; i < k->n; i++) { free(k->l[i].text); free(k->l[i].style); }
	for (size_t i = 0; i < k->nst; i++) free(k->st[i].ids);
	free(k->l); free(k->st);
	memset(k, 0, sizeof *k);
}

static int kit_path(char *p, size_t n, const struct kit *k, const char *name)
{
	char rel[300];
	snprintf(rel, sizeof rel, "%s/%s", k->rel, name);
	return hw_store_path(p, n, rel);
}

static void stats_load(struct kit *k)
{
	char p[4400];
	size_t len;
	if (kit_path(p, sizeof p, k, "stats")) return;
	char *b = slurp(p, &len);
	if (!b) return;
	for (char *l = strtok(b, "\n"); l; l = strtok(NULL, "\n")) {
		long long v;
		char w[32];
		if (sscanf(l, "cursor %lld", &v) == 1) k->cursor = (long)v;
		else if (sscanf(l, "rejected %lld", &v) == 1) k->rejected = (long)v;
		else if (sscanf(l, "last %lld", &v) == 1) k->last = v;
		else if (sscanf(l, "stoptime %lld", &v) == 1) k->stoptime = v;
		else if (sscanf(l, "stop %23s", w) == 1) snprintf(k->stop, sizeof k->stop, "%.23s", w);
	}
	free(b);
}

static int stats_save(const struct kit *k)
{
	char rel[300], buf[256];
	if (hw_store_mkdir(k->rel)) return -1;
	int n = snprintf(buf, sizeof buf, "cursor %ld\nrejected %ld\nlast %lld\nstop %s\nstoptime %lld\n", k->cursor, k->rejected,
			 k->last, k->stop[0] ? k->stop : "-", k->stoptime);
	snprintf(rel, sizeof rel, "%s/stats", k->rel);
	return hw_store_replace(rel, buf, (size_t)n);
}

/* reads the kit's index; a line cut short by a crash is no line */
static int kit_load(const char *rel, struct kit *k)
{
	memset(k, 0, sizeof *k);
	snprintf(k->rel, sizeof k->rel, "%s", rel);
	stats_load(k);
	if (!strcmp(k->stop, "-")) k->stop[0] = 0;
	char p[4400];
	size_t len;
	if (kit_path(p, sizeof p, k, "meta")) return -1;
	char *b = slurp(p, &len);
	if (!b) return errno == ENOENT ? 0 : -1;
	size_t lcap = 0, scap = 0;
	for (char *l = b, *e; l < b + len; l = e + 1) {
		e = memchr(l, '\n', (size_t)(b + len - l));
		if (!e) break;
		*e = 0;
		if (l == b) {
			char h[40], bs[40], gn[40];
			if (sscanf(l, "%39s 1 %39s %39s", h, bs, gn) != 3 || strcmp(h, META_HEAD) || strlen(bs) != 16 || strlen(gn) != 16) break;
			strcpy(k->base, bs); strcpy(k->gen, gn);
			continue;
		}
		char *f[8];
		int nf = 0;
		for (char *q = l; nf < 8; ) {
			f[nf++] = q;
			char *t = strchr(q, '\t');
			if (!t) break;
			*t = 0;
			q = t + 1;
		}
		if (f[0][0] == 's' && !f[0][1] && nf == 3 && strlen(f[1]) == 16) {
			if (k->nst == scap) { scap = scap ? scap * 2 : 4; k->st = realloc(k->st, scap * sizeof *k->st); }
			strcpy(k->st[k->nst].id, f[1]);
			k->st[k->nst++].ids = strdup(f[2]);
		} else if (f[0][0] == 'l' && !f[0][1] && nf == 7 && strlen(f[1]) == 16) {
			if (k->n == lcap) { lcap = lcap ? lcap * 2 : 64; k->l = realloc(k->l, lcap * sizeof *k->l); }
			struct hw_kit_line *x = &k->l[k->n++];
			memset(x, 0, sizeof *x);
			strcpy(x->id, f[1]);
			snprintf(x->lang, sizeof x->lang, "%s", f[2]);
			x->bytes = atol(f[3]);
			x->time = atoll(f[4]);
			x->style = strdup(f[5]);
			x->text = strdup(f[6]);
		}
	}
	free(b);
	return 0;
}

static const char *style_ids(const struct kit *k, const char *style)
{
	for (size_t i = 0; i < k->nst; i++) if (!strcmp(k->st[i].id, style)) return k->st[i].ids;
	return "";
}

/* writes the whole index again (the lock held); no line: the files go */
static int kit_rewrite(struct kit *k)
{
	char rel[300], p[4400];
	if (!k->n) {
		snprintf(rel, sizeof rel, "%s/meta", k->rel);
		int r = hw_store_replace(rel, NULL, 0);
		if (!kit_path(p, sizeof p, k, "lines")) rmtree(p);
		k->base[0] = k->gen[0] = 0;
		return r;
	}
	size_t cap = 4096 + k->n * 160, len = 0;
	for (size_t i = 0; i < k->nst; i++) cap += strlen(k->st[i].ids) + 32;
	char *o = malloc(cap);
	if (!o) return -1;
	len = (size_t)snprintf(o, cap, "%s 1 %s %s\n", META_HEAD, k->base, k->gen);
	for (size_t s = 0; s < k->nst; s++) {
		int used = 0;
		for (size_t i = 0; i < k->n && !used; i++) used = !strcmp(k->l[i].style, k->st[s].id);
		if (used) len += (size_t)snprintf(o + len, cap - len, "s\t%s\t%s\n", k->st[s].id, k->st[s].ids);
	}
	for (size_t i = 0; i < k->n; i++) {
		const struct hw_kit_line *x = &k->l[i];
		len += (size_t)snprintf(o + len, cap - len, "l\t%s\t%s\t%ld\t%lld\t%s\t%s\n", x->id, x->lang, x->bytes, x->time, x->style, x->text);
	}
	snprintf(rel, sizeof rel, "%s/meta", k->rel);
	int r = hw_store_replace(rel, o, len);
	free(o);
	return r;
}

static void line_unlink(const struct kit *k, const char *id)
{
	char p[4500], rel[300];
	snprintf(rel, sizeof rel, "%s/lines/%s", k->rel, id);
	if (!hw_store_path(p, sizeof p, rel)) unlink(p);
}

/* removes the lines for which gone() is true (the lock held); the number removed, -1 on an error */
static long kit_drop(struct kit *k, int (*gone)(const struct kit *, const struct hw_kit_line *, void *), void *arg)
{
	long removed = 0;
	size_t j = 0;
	for (size_t i = 0; i < k->n; i++) {
		if (gone(k, &k->l[i], arg)) {
			line_unlink(k, k->l[i].id);
			free(k->l[i].text); free(k->l[i].style);
			removed++;
		} else k->l[j++] = k->l[i];
	}
	k->n = j;
	if (!removed) return 0;
	return kit_rewrite(k) ? -1 : removed;
}

/* the kit directories (names under kit/) */
static int kit_dirs(char (**names)[160], size_t *n)
{
	char p[4096];
	*names = NULL; *n = 0;
	if (hw_store_path(p, sizeof p, "kit")) return -1;
	DIR *d = opendir(p);
	if (!d) return errno == ENOENT ? 0 : -1;
	struct dirent *e;
	while ((e = readdir(d))) {
		if (e->d_name[0] == '.' || strlen(e->d_name) >= 160) continue;
		char (*x)[160] = realloc(*names, (*n + 1) * sizeof **names);
		if (!x) break;
		*names = x;
		snprintf((*names)[(*n)++], 160, "%s", e->d_name);
	}
	closedir(d);
	if (*n) qsort(*names, *n, sizeof **names, (int (*)(const void *, const void *))strcmp);
	return 0;
}

static long long all_bytes(void)
{
	char (*nm)[160];
	size_t nn;
	long long t = 0;
	if (kit_dirs(&nm, &nn)) return 0;
	for (size_t i = 0; i < nn; i++) {
		struct kit k;
		char rel[200];
		snprintf(rel, sizeof rel, "kit/%s", nm[i]);
		if (!kit_load(rel, &k)) for (size_t j = 0; j < k.n; j++) t += k.l[j].bytes;
		kit_free(&k);
	}
	free(nm);
	return t;
}

/* ---------------------------------------------------------------- lines: list, show, remove */

int hw_kit_list(const char *lang, struct hw_kit_list *out)
{
	char (*nm)[160] = NULL;
	size_t nn = 0;
	out->l = NULL; out->n = 0;
	if (lang) {
		char b[36], rel[200];
		base_of(lang, b, sizeof b);
		struct kit k;
		kit_rel(rel, sizeof rel, b);
		int r = kit_load(rel, &k);
		if (!r) {
			out->l = k.l; out->n = k.n;
			for (size_t i = 0; i < k.nst; i++) free(k.st[i].ids);
			free(k.st);
			/* the lines keep their own copies of the style id, handed over with them */
		} else kit_free(&k);
		return r;
	}
	if (kit_dirs(&nm, &nn)) return -1;
	for (size_t i = 0; i < nn; i++) {
		struct kit k;
		char rel[200];
		snprintf(rel, sizeof rel, "kit/%s", nm[i]);
		if (kit_load(rel, &k)) { kit_free(&k); continue; }
		struct hw_kit_line *x = realloc(out->l, (out->n + k.n + 1) * sizeof *x);
		if (!x) { kit_free(&k); break; }
		out->l = x;
		memcpy(out->l + out->n, k.l, k.n * sizeof *x);
		out->n += k.n;
		for (size_t j = 0; j < k.nst; j++) free(k.st[j].ids);
		free(k.st); free(k.l);
	}
	free(nm);
	return 0;
}

void hw_kit_list_free(struct hw_kit_list *l)
{
	for (size_t i = 0; i < l->n; i++) { free(l->l[i].text); free(l->l[i].style); }
	free(l->l);
	l->l = NULL; l->n = 0;
}

char *hw_kit_line(const char *id)
{
	char (*nm)[160];
	size_t nn;
	char *r = NULL;
	if (strlen(id) != 16 || strspn(id, "0123456789abcdef") != 16 || kit_dirs(&nm, &nn)) return NULL;
	for (size_t i = 0; i < nn && !r; i++) {
		char p[4600], rel[300];
		size_t len;
		snprintf(rel, sizeof rel, "kit/%s/lines/%s", nm[i], id);
		if (hw_store_path(p, sizeof p, rel)) continue;
		r = slurp(p, &len);
		while (r && len && (r[len - 1] == '\n')) r[--len] = 0;
	}
	free(nm);
	return r;
}

static int gone_id(const struct kit *k, const struct hw_kit_line *l, void *arg) { (void)k; return !strcmp(l->id, (const char *)arg); }
static int gone_all(const struct kit *k, const struct hw_kit_line *l, void *arg) { (void)k; (void)l; (void)arg; return 1; }

int hw_kit_remove(const char *id)
{
	char (*nm)[160];
	size_t nn;
	int r = 0;
	if (strlen(id) != 16) return 0;
	int fd = hw_store_lock();
	if (fd < 0) return -1;
	if (kit_dirs(&nm, &nn)) { hw_store_unlock(fd); return -1; }
	for (size_t i = 0; i < nn && !r; i++) {
		struct kit k;
		char rel[200];
		snprintf(rel, sizeof rel, "kit/%s", nm[i]);
		if (!kit_load(rel, &k)) {
			long x = kit_drop(&k, gone_id, (void *)id);
			r = x < 0 ? -1 : x > 0;
		}
		kit_free(&k);
	}
	free(nm);
	hw_store_unlock(fd);
	return r;
}

long hw_kit_remove_all(const char *lang)
{
	char (*nm)[160];
	size_t nn;
	long total = 0;
	char only[200] = "";
	if (lang) { char b[36]; base_of(lang, b, sizeof b); kit_rel(only, sizeof only, b); }
	int fd = hw_store_lock();
	if (fd < 0) return -1;
	if (kit_dirs(&nm, &nn)) { hw_store_unlock(fd); return -1; }
	for (size_t i = 0; i < nn; i++) {
		struct kit k;
		char rel[200];
		snprintf(rel, sizeof rel, "kit/%s", nm[i]);
		if (only[0] && strcmp(rel, only)) continue;
		if (!kit_load(rel, &k)) {
			long x = kit_drop(&k, gone_all, NULL);
			if (x < 0) total = -1; else if (total >= 0) total += x;
			/* orphans: files no record names */
			char p[4400];
			if (!kit_path(p, sizeof p, &k, "lines")) rmtree(p);
		}
		kit_free(&k);
	}
	free(nm);
	hw_store_unlock(fd);
	return total;
}

int hw_kit_read(const char *lang, uint64_t base, size_t max, char ***json, size_t *n)
{
	struct kit k;
	char rel[200], bh[17];
	*json = NULL; *n = 0;
	kit_rel(rel, sizeof rel, lang);
	if (kit_load(rel, &k)) { kit_free(&k); return -1; }
	hex16(bh, base);
	if (strcmp(k.base, bh)) { kit_free(&k); return 0; }
	char **o = calloc(max + 1, sizeof *o);
	if (!o) { kit_free(&k); return -1; }
	for (size_t i = 0; i < k.n && *n < max; i++) {
		char p[4600], r2[300];
		size_t len;
		snprintf(r2, sizeof r2, "%s/lines/%s", k.rel, k.l[i].id);
		if (hw_store_path(p, sizeof p, r2)) continue;
		char *b = slurp(p, &len);
		if (b) o[(*n)++] = b;
	}
	*json = o;
	kit_free(&k);
	return 0;
}

/* ---------------------------------------------------------------- following the samples */

void hw_kit_erase_locked(void)
{
	char p[4096];
	if (!hw_store_path(p, sizeof p, "kit")) rmtree(p);
}

struct dropargs { const char (*ids)[17]; size_t n; };

static int gone_origin(const struct kit *k, const struct hw_kit_line *l, void *arg)
{
	const struct dropargs *a = arg;
	const char *ids = style_ids(k, l->style);
	/* a line whose samples are not all there is removed, not kept in part */
	for (size_t i = 0; i < a->n; i++) if (strstr(ids, a->ids[i])) return 1;
	return 0;
}

void hw_kit_drop_locked(const char (*ids)[17], size_t n)
{
	char (*nm)[160];
	size_t nn;
	struct dropargs a = { ids, n };
	if (!n || kit_dirs(&nm, &nn)) return;
	for (size_t i = 0; i < nn; i++) {
		struct kit k;
		char rel[200];
		snprintf(rel, sizeof rel, "kit/%s", nm[i]);
		if (!kit_load(rel, &k)) kit_drop(&k, gone_origin, &a);
		kit_free(&k);
	}
	free(nm);
}

/* ---------------------------------------------------------------- the day's time */

static long day_key(void)
{
	time_t t = time(NULL);
	struct tm tm;
	localtime_r(&t, &tm);
	return (tm.tm_year + 1900) * 10000L + (tm.tm_mon + 1) * 100L + tm.tm_mday;
}

/* milliseconds used today */
static long budget_used_ms(void)
{
	char p[4096], b[64];
	if (hw_store_path(p, sizeof p, "kit.budget")) return 0;
	FILE *f = fopen(p, "re");
	long day = 0, s = 0;
	if (f) { if (fgets(b, sizeof b, f)) sscanf(b, "%ld %ld", &day, &s); fclose(f); }
	return day == day_key() ? s : 0;
}

static long budget_used(void) { return budget_used_ms() / 1000; }

static void budget_add(long ms)
{
	if (ms <= 0) return;
	int fd = hw_store_lock();
	if (fd < 0) return;
	char b[64];
	int n = snprintf(b, sizeof b, "%ld %ld\n", day_key(), budget_used_ms() + ms);
	hw_store_replace("kit.budget", b, (size_t)n);
	hw_store_unlock(fd);
}

/* ---------------------------------------------------------------- what a style may be made of */

static int lang_mine(const char *base, const char *sl)
{
	char b[36];
	return !strcmp(sl, base) || (!hw_lang_base(sl, b, sizeof b) && !strcmp(b, base));
}

struct plan {
	const struct hw_index_entry *ix;
	size_t n;
	char *mine;             /* of this base model */
	char *ref;              /* may be reference ink for the style: real, prompted, not held back */
	long nref;
};

static int plan_make(const char *base, struct plan *p)
{
	memset(p, 0, sizeof *p);
	if (hw_samples_index(&p->ix, &p->n)) return -1;
	p->mine = calloc(p->n + 1, 1);
	p->ref = calloc(p->n + 1, 1);
	if (!p->mine || !p->ref) return -1;
	char seen[8][36], res[8];
	int ns = 0;
	for (size_t i = 0; i < p->n; i++) {
		const char *sl = p->ix[i].meta.lang;
		int k, r;
		for (k = 0; k < ns; k++) if (!strcmp(seen[k], sl)) break;
		if (k < ns) r = res[k];
		else {
			r = lang_mine(base, sl);
			if (ns < 8) { snprintf(seen[ns], 36, "%s", sl); res[ns++] = (char)r; }
		}
		p->mine[i] = (char)r;
		/* generated and neatened ink is no sample, and nothing that isn't written to a shown text is a reference (spec 007 FR-006) */
		p->ref[i] = r && !strcmp(p->ix[i].meta.source, "prompted") && p->ix[i].text[0] && !hw_held_back(p->ix[i].meta.id);
		p->nref += p->ref[i];
	}
	return 0;
}

static void plan_free(struct plan *p) { free(p->mine); free(p->ref); }

/* ---------------------------------------------------------------- status */

int hw_kit_status(const char *lang, struct hw_kit_status *s)
{
	memset(s, 0, sizeof *s);
	char base[36], rel[200];
	s->base = base_of(lang, base, sizeof base) == 0;
	s->enabled = hw_kit_enabled();
	s->learning = hw_learning_on();
	s->need = HW_KIT_MIN_SAMPLES;
	s->secs_limit = hw_kit_minutes() * 60;
	s->bytes_limit = (long long)hw_kit_mib() << 20;
	s->secs_today = budget_used();
	s->bytes_all = all_bytes();
	struct hw_gen *g = NULL;
	struct hw_genq_pool *pool = NULL;
	s->generator = generator_open(&g, &pool);
	if (g) { hex16(s->generator_id, hw_gen_hash(g)); hw_gen_free(g); }
	if (pool) hw_genq_pool_free(pool);
	struct plan p;
	if (plan_make(base, &p)) { plan_free(&p); return -1; }
	s->real = p.nref;
	plan_free(&p);
	if (s->base) {
		long held, fresh;
		if (hw_adapt_plan(base, &s->train, &held, &fresh)) return -1;
		s->target = HW_KIT_CAP * s->train;
	}
	struct kit k;
	kit_rel(rel, sizeof rel, base);
	if (kit_load(rel, &k)) { kit_free(&k); return -1; }
	s->lines = (long)k.n;
	for (size_t i = 0; i < k.n; i++) {
		s->bytes += k.l[i].bytes;
		if (k.l[i].time > s->last) s->last = k.l[i].time;
	}
	s->rejected = k.rejected;
	snprintf(s->stop, sizeof s->stop, "%s", k.stop);
	s->stop_time = k.stoptime;
	kit_free(&k);
	return 0;
}

/* ---------------------------------------------------------------- the run */

static volatile sig_atomic_t g_stop, g_pause;
static void on_term(int s) { (void)s; g_stop = 1; }
static void on_pause(int s) { (void)s; g_pause = 1; }

static int pidfile_path(char *p, size_t n) { return hw_store_path(p, n, "kit.run"); }

long hw_kit_running(void)
{
	char p[4096], b[32];
	if (pidfile_path(p, sizeof p)) return 0;
	FILE *f = fopen(p, "re");
	if (!f) return 0;
	long pid = 0;
	if (fgets(b, sizeof b, f)) pid = atol(b);
	fclose(f);
	if (pid <= 1) return 0;
	char c[64], buf[256] = "";
	snprintf(c, sizeof c, "/proc/%ld/cmdline", pid);
	FILE *cf = fopen(c, "re");
	if (!cf) return 0;				/* a stale pid: the process is gone */
	size_t got = fread(buf, 1, sizeof buf - 1, cf);
	fclose(cf);
	buf[got] = 0;
	return strstr(buf, "glassine-handwriting") ? pid : 0;
}

int hw_kit_pause(void)
{
	long pid = hw_kit_running();
	return pid > 1 && kill((pid_t)pid, SIGUSR1) == 0;
}

struct cand { char *text, *lang; double score; };

static int cand_cmp(const void *a, const void *b)
{
	const struct cand *x = a, *y = b;
	if (x->score != y->score) return x->score < y->score ? 1 : -1;
	return strcmp(x->text, y->text);
}

struct cands { struct cand *c; size_t n, cap; };

static void cand_add(struct cands *cs, const char *text, const char *lang)
{
	for (size_t i = 0; i < cs->n; i++) if (!strcmp(cs->c[i].text, text)) return;
	if (cs->n == cs->cap) {
		size_t c = cs->cap ? cs->cap * 2 : 256;
		struct cand *x = realloc(cs->c, c * sizeof *x);
		if (!x) return;
		cs->c = x; cs->cap = c;
	}
	cs->c[cs->n].text = strdup(text);
	cs->c[cs->n].lang = strdup(lang);
	cs->c[cs->n].score = 0;
	if (cs->c[cs->n].text && cs->c[cs->n].lang) cs->n++;
}

static void prompts_read(struct cands *cs, const char *path, const char *lang)
{
	FILE *f = fopen(path, "re");
	char line[2048];
	while (f && fgets(line, sizeof line, f)) {
		line[strcspn(line, "\r\n")] = 0;
		if (*line) cand_add(cs, line, lang);
	}
	if (f) fclose(f);
}

static void prompts_of(struct cands *cs, const char *lang)
{
	char p[4700];
	snprintf(p, sizeof p, "%.2000s/%.60s/prompts.txt", hw_models_dir(), lang);
	prompts_read(cs, p, lang);
	hw_prompts_dir(p, sizeof p, lang);
	DIR *d = opendir(p);
	struct dirent *e;
	char names[256][256];
	int nn = 0;
	while (d && (e = readdir(d)) && nn < 256) {
		size_t n = strlen(e->d_name);
		if (n >= 5 && n < 256 && !strcmp(e->d_name + n - 4, ".txt")) snprintf(names[nn++], 256, "%s", e->d_name);
	}
	if (d) closedir(d);
	qsort(names, (size_t)nn, 256, (int (*)(const void *, const void *))strcmp);
	for (int i = 0; i < nn; i++) {
		char q[5000];
		snprintf(q, sizeof q, "%s/%.255s", p, names[i]);
		prompts_read(cs, q, lang);
	}
}

static void cands_free(struct cands *cs)
{
	for (size_t i = 0; i < cs->n; i++) { free(cs->c[i].text); free(cs->c[i].lang); }
	free(cs->c);
}

/* whether text can be written: every character the generator and the base model have (a space
 * needs neither), words short enough for a chunk, not long */
static int text_ok(const struct hw_gen *g, const struct hw_model *m, const char *text)
{
	unsigned cp[HW_MAX_LABELS];
	size_t n = hw_utf8_decode(text, cp, MAX_TEXT + 1), word = 0;
	if (!n || n > MAX_TEXT) return 0;
	for (size_t i = 0; i < n; i++) {
		if (cp[i] == ' ') { word = 0; continue; }
		if (++word > MAX_WORD || !hw_gen_class(g, cp[i]) || !hw_class_of(m, cp[i])) return 0;
	}
	return word > 0 || n > 0;
}

struct work {
	struct hw_gen *g;
	struct hw_genq_pool *pool;
	struct hw_genq_ref *ref;
	struct hw_gen_style st;
	struct cands cs;
	char style_id[17], *style_ids;
	char base_hex[17], gen_hex[17];
	char (*origin)[17];
	size_t norigin;
	uint64_t base_hash;
};

/* a text's weight: the characters the person has the fewest real samples of count most */
static void cands_weigh(struct cands *cs, const struct plan *p)
{
	static long cnt[0x30000];
	memset(cnt, 0, sizeof cnt);
	for (size_t i = 0; i < p->n; i++) {
		if (!p->mine[i] || hw_held_back(p->ix[i].meta.id)) continue;
		unsigned cp[HW_MAX_LABELS];
		size_t n = hw_utf8_decode(p->ix[i].text, cp, HW_MAX_LABELS);
		for (size_t k = 0; k < n; k++) if (cp[k] < 0x30000) cnt[cp[k]]++;
	}
	for (size_t i = 0; i < cs->n; i++) {
		unsigned cp[HW_MAX_LABELS];
		size_t n = hw_utf8_decode(cs->c[i].text, cp, HW_MAX_LABELS), k;
		double s = 0;
		int m = 0;
		for (k = 0; k < n; k++) {
			if (cp[k] == ' ') continue;
			s += 1.0 / (1.0 + (double)(cp[k] < 0x30000 ? cnt[cp[k]] : 0));
			m++;
		}
		cs->c[i].score = m ? s / m : 0;
	}
	qsort(cs->c, cs->n, sizeof *cs->c, cand_cmp);
}

static void say(const struct hw_kit_opts *o, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
static void say(const struct hw_kit_opts *o, const char *fmt, ...)
{
	if (!o->progress) return;
	va_list ap;
	va_start(ap, fmt);
	vprintf(fmt, ap);
	va_end(ap);
	putchar('\n');
	fflush(stdout);
}

/* the finished line with the kit's own provenance, malloc'd */
static char *line_with_kit(const char *json, const struct work *w)
{
	json_object *o = json_tokener_parse(json), *pv, *ko = json_object_new_object(), *org = json_object_new_array();
	if (!o) { json_object_put(ko); json_object_put(org); return NULL; }
	if (!json_object_object_get_ex(o, "provenance", &pv)) { pv = json_object_new_object(); json_object_object_add(o, "provenance", pv); }
	json_object_object_add(ko, "use", json_object_new_string("adaptation"));
	json_object_object_add(ko, "base", json_object_new_string(w->base_hex));
	json_object_object_add(ko, "style", json_object_new_string(w->style_id));
	for (size_t i = 0; i < w->norigin; i++) json_object_array_add(org, json_object_new_string(w->origin[i]));
	json_object_object_add(ko, "origin", org);
	json_object_object_add(pv, "kit", ko);
	char *r = strdup(json_object_to_json_string_ext(o, JSON_C_TO_STRING_PLAIN | JSON_C_TO_STRING_NOSLASHESCAPE));
	json_object_put(o);
	return r;
}

/* appends a finished line (the lock taken here, not held while generating): 0 done, 1 the samples
 * changed meanwhile (the line is dropped), -1 an error */
static int commit(struct kit *k, const struct work *w, const char *text, const char *lang, const char *json, unsigned long gen0)
{
	sigset_t blk, old;
	sigemptyset(&blk);
	sigaddset(&blk, SIGTERM);
	sigprocmask(SIG_BLOCK, &blk, &old);
	int r = -1;
	int fd = hw_store_lock();
	if (fd < 0) goto out;
	if (hw_store_generation() != gen0) { r = 1; goto unlock; }
	char id[17], rel[320], mrel[300], mp[4500];
	hw_sample_id(json, id);
	if (hw_store_mkdir(k->rel)) goto unlock;
	snprintf(rel, sizeof rel, "%s/lines", k->rel);
	if (hw_store_mkdir(rel)) goto unlock;
	snprintf(rel, sizeof rel, "%s/lines/%s", k->rel, id);
	size_t jl = strlen(json);
	char *buf = malloc(jl + 2);
	if (!buf) goto unlock;
	memcpy(buf, json, jl); buf[jl] = '\n';
	int wr = hw_store_replace(rel, buf, jl + 1);
	free(buf);
	if (wr) goto unlock;
	/* the index: the header and the style record once, then the line's record */
	snprintf(mrel, sizeof mrel, "%s/meta", k->rel);
	if (hw_store_path(mp, sizeof mp, mrel)) goto unlock;
	struct stat st;
	int fresh = stat(mp, &st) || st.st_size == 0;
	int known = 0;
	for (size_t i = 0; i < k->nst; i++) known |= !strcmp(k->st[i].id, w->style_id);
	char tx[HW_MAX_LABELS * 4 + 8];
	snprintf(tx, sizeof tx, "%s", text);
	sanitize(tx);
	size_t cap = strlen(w->style_ids) + strlen(tx) + 400;
	char *rec = malloc(cap);
	if (!rec) goto unlock;
	size_t len = 0;
	if (fresh) len += (size_t)snprintf(rec + len, cap - len, "%s 1 %s %s\n", META_HEAD, w->base_hex, w->gen_hex);
	if (fresh || !known) len += (size_t)snprintf(rec + len, cap - len, "s\t%s\t%s\n", w->style_id, w->style_ids);
	long long now = (long long)time(NULL);
	len += (size_t)snprintf(rec + len, cap - len, "l\t%s\t%s\t%zu\t%lld\t%s\t%s\n", id, lang, jl + 1, now, w->style_id, tx);
	int fdm = open(mp, O_WRONLY | O_APPEND | O_CREAT | O_CLOEXEC, 0600);
	int ok = fdm >= 0 && write(fdm, rec, len) == (ssize_t)len && !fsync(fdm);
	if (fdm >= 0) { fchmod(fdm, 0600); close(fdm); }
	free(rec);
	if (!ok) goto unlock;
	/* the in-memory kit follows */
	if (fresh) { strcpy(k->base, w->base_hex); strcpy(k->gen, w->gen_hex); }
	if (fresh || !known) {
		k->st = realloc(k->st, (k->nst + 1) * sizeof *k->st);
		strcpy(k->st[k->nst].id, w->style_id);
		k->st[k->nst++].ids = strdup(w->style_ids);
	}
	k->l = realloc(k->l, (k->n + 1) * sizeof *k->l);
	struct hw_kit_line *x = &k->l[k->n++];
	memset(x, 0, sizeof *x);
	strcpy(x->id, id);
	snprintf(x->lang, sizeof x->lang, "%s", lang);
	x->bytes = (long)jl + 1;
	x->time = now;
	x->style = strdup(w->style_id);
	x->text = strdup(tx);
	k->last = now;
	stats_save(k);
	r = 0;
unlock:
	hw_store_unlock(fd);
out:
	sigprocmask(SIG_SETMASK, &old, NULL);
	return r;
}

/* the worker: pieces until the target, a limit or a kill; returns an EX_ code */
static int worker(const struct hw_kit_opts *o, struct kit *k, struct work *w, const char *lang_base, long target,
		  long secs_left, long long bytes_total, long long bytes_limit, unsigned long gen0)
{
	double t0 = now_s();
	long made = 0, fails = 0;
	const char *slow = getenv("GLASSINE_HANDWRITING_KIT_SLOW");     /* tests: ms per piece */
	(void)lang_base;
	for (;;) {
		if ((long)k->n >= target) return EX_DONE;
		if (o->max_lines && made >= o->max_lines) return EX_MAX;
		if (now_s() - t0 >= (double)secs_left) return EX_TIME;
		if (bytes_total >= bytes_limit) return EX_SPACE;
		if (!w->cs.n) return EX_NOTEXT;
		const struct cand *c = &w->cs.c[(size_t)k->cursor % w->cs.n];
		uint64_t cur = (uint64_t)k->cursor++;
		uint64_t seed = hw_hash(&cur, sizeof cur, w->base_hash ^ 0x9e3779b97f4a7c15ULL);
		if (slow) { struct timespec ts = { 0, atol(slow) * 1000000L }; nanosleep(&ts, NULL); }
		struct hw_gen_opts go = { HW_GENQ_DRAFTS, seed, 0, 1, -1, -1, -1, 0, NULL, NULL, NULL, NULL, NULL, 0, 0, 0, 0 };
		struct hw_gen_draft fin;
		struct hw_genq_report rep;
		char err[256];
		memset(&fin, 0, sizeof fin);
		int rc = hw_genq_write(w->g, &w->st, w->ref, w->pool, c->text, &go, &fin, &rep, NULL, err, sizeof err);
		char *json = NULL;
		int keep = 0;
		/* 1: the piece is not kept (a chunk with every draft rejected, no consistent draft, an umlaut that can't be marked:
		 * the generator's own policy, set for the run), counted (FR-004, FR-005); other failures are errors */
		if (rc == 1) k->rejected++;
		else if (!rc) {
			{
				char *l0 = hw_gen_draft_line(&fin, c->text, c->lang, 0.45, 1.0, w->g, 0, (unsigned long long)seed, &rep, HW_GENQ_DRAFTS);
				json = l0 ? line_with_kit(l0, w) : NULL;
				free(l0);
				keep = json != NULL;
			}
		}
		free(fin.x); free(fin.y); free(fin.end); free(fin.ch); free(fin.per);
		if (rc < 0) { if (++fails > 50) { free(json); return EX_FAIL; } stats_save(k); continue; }
		fails = 0;
		if (keep) {
			int r = commit(k, w, c->text, c->lang, json, gen0);
			if (r > 0) { free(json); return EX_CHANGED; }
			if (r < 0) { free(json); return EX_FAIL; }
			bytes_total += (long long)strlen(json) + 1;
			made++;
			char id[17];
			hw_sample_id(json, id);
			if (o->progress) { printf("line\t%s\t%zu\t%ld\n", id, k->n, target); fflush(stdout); }
		} else {
			int fd = hw_store_lock();
			if (fd >= 0) { stats_save(k); hw_store_unlock(fd); }
			if (o->progress) { printf("rejected\t%ld\n", k->rejected); fflush(stdout); }
		}
		free(json);
	}
}

static const char *reason_of(int code)
{
	switch (code) {
	case EX_DONE: return "done";
	case EX_TIME: return "limit-time";
	case EX_SPACE: return "limit-space";
	case EX_NOTEXT: return "no-texts";
	case EX_CHANGED: return "changed";
	case EX_MAX: return "max-lines";
	default: return "error";
	}
}

/* The samples a style is worked out from: real prompted samples that aren't held back, at most HW_KIT_MAX_STYLE,
 * the longest texts first (running writing; single letters, digits and symbols say little about a hand and a
 * text without small letters gives the generator no baseline), then by id: the same samples, the same style.
 * 0, or -1 when out of memory; *ss holds *nss samples (free them with hw_sample_free) and origin their ids. */
static int style_pick(const struct plan *p, struct hw_sample **ssp, size_t *nssp, char (**originp)[17], size_t *noriginp)
{
	struct hw_sample *ss = calloc(HW_KIT_MAX_STYLE + 1, sizeof *ss);
	char (*origin)[17] = calloc(HW_KIT_MAX_STYLE + 1, sizeof *origin);
	size_t *ord = malloc((p->n + 1) * sizeof *ord), no = 0, nss = 0, norigin = 0;
	size_t *tlen = malloc((p->n + 1) * sizeof *tlen);
	if (!ss || !origin || !ord || !tlen) { free(ss); free(origin); free(ord); free(tlen); return -1; }
	for (size_t i = 0; i < p->n; i++) {
		if (!p->ref[i] || !strpbrk(p->ix[i].text, "acemnorsuvwxz")) continue;
		unsigned cp[HW_MAX_LABELS];
		tlen[i] = hw_utf8_decode(p->ix[i].text, cp, HW_MAX_LABELS);
		ord[no++] = i;
	}
	for (size_t a = 1; a < no; a++) {
		size_t v = ord[a], b = a;
		while (b && (tlen[ord[b - 1]] < tlen[v] ||
		             (tlen[ord[b - 1]] == tlen[v] && strcmp(p->ix[ord[b - 1]].meta.id, p->ix[v].meta.id) > 0))) {
			ord[b] = ord[b - 1]; b--;
		}
		ord[b] = v;
	}
	free(tlen);
	for (size_t a = 0; a < no && nss < HW_KIT_MAX_STYLE; a++) {
		int err = 0;
		char *js = hw_samples_line(p->ix[ord[a]].meta.id, NULL, &err);
		if (!js) continue;
		char e2[128];
		int okp = !hw_sample_parse(js, &ss[nss], e2, sizeof e2);
		free(js);
		if (!okp) continue;
		if (strcmp(ss[nss].source, "prompted") || !ss[nss].nspans) { hw_sample_free(&ss[nss]); continue; }
		strcpy(origin[norigin++], p->ix[ord[a]].meta.id);
		nss++;
	}
	free(ord);
	*ssp = ss; *nssp = nss; *originp = origin; *noriginp = norigin;
	return 0;
}

/* The person's own style ink for `lang` (the kit's choice of samples), for `generate --own`: 0 with *ss, *nss
 * (free each with hw_sample_free, then the array), or 1 with the reason in why (few-samples, no-model, error). */
int hw_kit_style_ink(const char *lang, struct hw_sample **ss, size_t *nss, char *why, size_t n)
{
	char base[36];
	base_of(lang, base, sizeof base);
	struct plan p;
	*ss = NULL; *nss = 0;
	if (plan_make(base, &p)) { plan_free(&p); snprintf(why, n, "error"); return 1; }
	char (*origin)[17] = NULL;
	size_t norigin = 0;
	int r = style_pick(&p, ss, nss, &origin, &norigin);
	plan_free(&p);
	free(origin);
	if (r) { snprintf(why, n, "error"); return 1; }
	if (*nss < HW_KIT_MIN_SAMPLES) {
		for (size_t i = 0; i < *nss; i++) hw_sample_free(&(*ss)[i]);
		free(*ss); *ss = NULL; *nss = 0;
		snprintf(why, n, "few-samples");
		return 1;
	}
	return 0;
}

/* the samples of other languages too: 1 when nothing of sample i can keep it from being the person's own ink */
static int ours(const struct plan *p, size_t i)
{
	return p->ix[i].text[0] && !strcmp(p->ix[i].meta.source, "prompted") && !hw_held_back(p->ix[i].meta.id);
}

/* All the samples the person's own ink may be put together from (ownink.c, spec 007 FR-039), the style's filters
 * (plan_make): prompted, not held back, none left out with its variant (FR-006a), never generated ink; all of them,
 * one at a time, in the order stored. First those of the language with exact spans; then, in whatever language, those
 * stored without any spans because nothing read their language, with the letters the language's base model finds in
 * them (match.h; `threads` of them at once, when that isn't known yet): the hand is the same.
 * 0, or -1 when take said so or on an error. */
int hw_kit_own_ink(const char *lang, int threads, int (*take)(void *arg, const struct hw_sample *s), void *arg)
{
	char base[36];
	base_of(lang, base, sizeof base);
	struct plan p;
	if (plan_make(base, &p)) { plan_free(&p); return -1; }
	/* the ids first: the index is borrowed until the next call into the store */
	char (*ids)[17] = malloc((p.n + 1) * sizeof *ids), (*more)[17] = malloc((p.n + 1) * sizeof *more);
	char *own = malloc(p.n + 1);
	size_t n = 0, nm = 0;
	struct hw_lang *l = hw_lang_get(base);
	for (size_t i = 0; ids && more && own && i < p.n; i++)
		if (ours(&p, i)) { own[n] = p.ref[i]; memcpy(ids[n++], p.ix[i].meta.id, 17); }
	plan_free(&p);
	if (!ids || !more || !own) { free(ids); free(more); free(own); return -1; }
	struct hw_mark *marks = NULL;
	size_t nmarks = 0;
	int r = hw_marks(&marks, &nmarks) ? -1 : 0;
	for (int pass = 0; pass < 2 && !r; pass++) {
		struct hw_match_file *f = NULL;
		if (pass) {
			if (!l) break;
			hw_match_update(l, more, nm, threads, NULL);
			f = hw_match_load(l);
		}
		for (size_t i = 0; i < (pass ? nm : n) && !r; i++) {
			const char *id = pass ? more[i] : ids[i];
			int out = 0, err = 0;
			for (size_t k = 0; k < nmarks; k++) out |= marks[k].kind == HW_MARK_WAY_OUT && !strcmp(marks[k].id, id);
			if (out) continue;
			char *js = hw_samples_line(id, NULL, &err);
			if (!js) continue;
			struct hw_sample s;
			char e2[128];
			if (!hw_json_generated(js) && !hw_sample_parse(js, &s, e2, sizeof e2)) {
				if (!strcmp(s.source, "prompted") && s.nspans) {
					if (pass) { if (hw_match_get(f, id, &s) == 1) r = take(arg, &s) ? -1 : 0; }
					else if (!strcmp(s.spans_source, "exact")) { if (own[i]) r = take(arg, &s) ? -1 : 0; }
					else if (hw_match_wanted(&s)) memcpy(more[nm++], id, 17);
				}
				hw_sample_free(&s);
			}
			free(js);
		}
		hw_match_free(f);
	}
	free(marks);
	free(ids); free(more); free(own);
	return r;
}

int hw_kit_run(const struct hw_kit_opts *o)
{
	char base[36], rel[200];
	int ret = -1;
	if (hw_store_writer()) { fprintf(stderr, "glassine-handwriting: kit: a writer's store has none\n"); return -1; }
	base_of(o->lang, base, sizeof base);
	kit_rel(rel, sizeof rel, base);
	if (!hw_learning_on()) { say(o, "skip\tlearning"); return 2; }
	if (!hw_kit_enabled()) { say(o, "skip\toff"); return 2; }
	if (!o->force && (!hw_charging() || (!o->requested && !hw_idle()))) { say(o, "skip\tcharging"); return 2; }
	struct hw_lang *l = hw_lang_get(base);
	if (!l) { say(o, "skip\tno-model"); fprintf(stderr, "glassine-handwriting: kit %s: no base model reads this language\n", o->lang); return 2; }
	struct hw_gen *g = NULL;
	struct hw_genq_pool *pool = NULL;
	int gs = generator_open(&g, &pool);
	struct kit k;
	memset(&k, 0, sizeof k);
	struct plan p = { 0 };
	struct work w;
	memset(&w, 0, sizeof w);
	struct hw_sample *ss = NULL;
	size_t nss = 0;
	if (gs != 1) {
		if (g) { hw_gen_free(g); g = NULL; }
		say(o, "skip\t%s", gs < 0 ? "generator-unusable" : "no-generator");
		return 2;
	}
	if (plan_make(base, &p)) { fprintf(stderr, "glassine-handwriting: kit %s: the samples can't be read: %s\n", o->lang, strerror(errno)); goto out; }
	if (p.nref < HW_KIT_MIN_SAMPLES) {
		say(o, "skip\tfew-samples\t%ld\t%d", p.nref, HW_KIT_MIN_SAMPLES);
		ret = 2; goto out;
	}
	long held, fresh, train;
	if (hw_adapt_plan(base, &train, &held, &fresh)) goto out;
	long target = HW_KIT_CAP * train;
	hex16(w.base_hex, l->model.hash);
	hex16(w.gen_hex, hw_gen_hash(g));
	w.base_hash = l->model.hash;
	w.g = g; w.pool = pool;

	/* the style's samples (style_pick) */
	if (style_pick(&p, &ss, &nss, &w.origin, &w.norigin)) goto out;
	if (nss < HW_KIT_MIN_SAMPLES) {
		say(o, "skip\tfew-samples\t%zu\t%d", nss, HW_KIT_MIN_SAMPLES);
		ret = 2; goto out;
	}
	size_t idl = w.norigin * 17 + 1;
	w.style_ids = malloc(idl);
	if (!w.style_ids) goto out;
	w.style_ids[0] = 0;
	for (size_t i = 0; i < w.norigin; i++) { if (i) strcat(w.style_ids, ","); strcat(w.style_ids, w.origin[i]); }
	hex16(w.style_id, hw_hash(w.style_ids, strlen(w.style_ids), 0xcbf29ce484222325ULL));

	/* the texts: the languages' prompts and the person's own, never a held-back sample's */
	struct cands held_t = { 0 };
	for (size_t i = 0; i < p.n; i++) if (p.mine[i] && hw_held_back(p.ix[i].meta.id)) cand_add(&held_t, p.ix[i].text, "");
	struct cands all = { 0 };
	{
		char seen[8][36];
		int ns = 0;
		snprintf(seen[ns++], 36, "%s", base);
		for (size_t i = 0; i < p.n && ns < 8; i++) {
			int dup = 0;
			for (int q = 0; q < ns; q++) dup |= !strcmp(seen[q], p.ix[i].meta.lang);
			if (!dup && p.mine[i]) snprintf(seen[ns++], 36, "%s", p.ix[i].meta.lang);
		}
		for (int q = 0; q < ns; q++) prompts_of(&all, seen[q]);
		for (size_t i = 0; i < p.n; i++)
			if (p.mine[i] && !hw_held_back(p.ix[i].meta.id) && p.ix[i].text[0]) cand_add(&all, p.ix[i].text, p.ix[i].meta.lang);
	}
	for (size_t i = 0; i < all.n; i++) {
		int held_text = 0;
		for (size_t h = 0; h < held_t.n && !held_text; h++) held_text = !strcmp(all.c[i].text, held_t.c[h].text);
		if (held_text || !text_ok(g, &l->model, all.c[i].text)) { free(all.c[i].text); free(all.c[i].lang); continue; }
		w.cs.c = realloc(w.cs.c, (w.cs.n + 1) * sizeof *w.cs.c);
		w.cs.c[w.cs.n++] = all.c[i];
	}
	free(all.c);
	cands_free(&held_t);
	cands_weigh(&w.cs, &p);

	/* one run at a time */
	char pp[4096], pb[32];
	int runlock = hw_store_lock();
	if (runlock < 0) goto out;
	if (!pidfile_path(pp, sizeof pp)) {
		FILE *f = fopen(pp, "re");
		long other = 0;
		if (f) { if (fgets(pb, sizeof pb, f)) other = atol(pb); fclose(f); }
		if (other > 1 && other != getpid() && !kill((pid_t)other, 0)) {
			hw_store_unlock(runlock);
			say(o, "skip\tbusy");
			ret = 2; goto out;
		}
		int n = snprintf(pb, sizeof pb, "%ld\n", (long)getpid());
		hw_store_replace("kit.run", pb, (size_t)n);
	}
	/* a kit of another base model or generator is replaced (a new generator or base model starts it anew) */
	unsigned long gen0 = hw_store_generation();
	if (kit_load(rel, &k)) { hw_store_unlock(runlock); goto out; }
	if (k.n && (strcmp(k.base, w.base_hex) || strcmp(k.gen, w.gen_hex))) {
		kit_drop(&k, gone_all, NULL);
		char lp[4400];
		if (!kit_path(lp, sizeof lp, &k, "lines")) rmtree(lp);
	}
	hw_store_unlock(runlock);

	/* the style and the person's letters, once for the run */
	char err[256];
	if (hw_gen_style(g, ss, nss, &w.st, err, sizeof err)) {
		fprintf(stderr, "glassine-handwriting: kit %s: the style can't be worked out: %s\n", o->lang, err);
		snprintf(k.stop, sizeof k.stop, "style"); k.stoptime = (long long)time(NULL);
		stats_save(&k);
		say(o, "stop\tstyle");
		ret = 2; goto unrun;
	}
	{
		/* the kit keeps no piece with a chunk every draft of which is rejected (the spec's FR-005) */
		struct hw_genq_policy pol;
		hw_genq_policy_get(&pol);
		pol.keep_rejected = 0;
		const char *sc = getenv("GLASSINE_HANDWRITING_KIT_SCORECUT");     /* for tests and measurements: the consistency cut */
		if (sc && *sc) pol.score_cut = atof(sc);
		hw_genq_policy_set(&pol);
	}
	/* the reading check (FR-005, setting `generation_read`): a chunk the base model reads too far from its text is not kept */
	if (hw_kit_reading() && hw_genread_use(NULL, base, 0, err, sizeof err))
		fprintf(stderr, "glassine-handwriting: kit %s: reading: %s (lines are written without it)\n", o->lang, err);
	if (hw_genq_ref_build(g, pool, ss, nss, &w.ref, err, sizeof err)) {
		fprintf(stderr, "glassine-handwriting: kit %s: the letters: %s\n", o->lang, err);
		snprintf(k.stop, sizeof k.stop, "style"); k.stoptime = (long long)time(NULL);
		stats_save(&k);
		say(o, "stop\tstyle");
		ret = 2; goto unrun;
	}
	long used = budget_used(), secs_left = hw_kit_minutes() * 60 - used;
	long long bytes_all = all_bytes(), bytes_limit = (long long)hw_kit_mib() << 20;
	say(o, "plan\t%ld\t%zu", target, k.n);
	const char *why = NULL;
	if ((long)k.n >= target) why = "done";
	else if (secs_left <= 0) why = "limit-time";
	else if (bytes_all >= bytes_limit) why = "limit-space";
	else if (!w.cs.n) why = "no-texts";
	if (why) {
		snprintf(k.stop, sizeof k.stop, "%s", why); k.stoptime = (long long)time(NULL);
		stats_save(&k);
		say(o, "stop\t%s", why);
		ret = 0; goto unrun;
	}

	struct sigaction sa = { 0 };
	sa.sa_handler = on_term;
	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGINT, &sa, NULL);
	sa.sa_handler = on_pause;
	sigaction(SIGUSR1, &sa, NULL);
	fflush(stdout);
	double t0 = now_s(), tb = t0;
	pid_t wp = fork();
	if (wp < 0) goto unrun;
	if (wp == 0) {
		signal(SIGTERM, SIG_DFL); signal(SIGINT, SIG_DFL); signal(SIGUSR1, SIG_IGN);
		_exit(worker(o, &k, &w, base, target, secs_left, bytes_all, bytes_limit, gen0));
	}
	int status = 0, code = -1;
	const char *reason = NULL;
	for (;;) {
		struct timespec ts = { 0, 100 * 1000000L };
		nanosleep(&ts, NULL);
		pid_t r = waitpid(wp, &status, WNOHANG);
		if (r == wp) { code = WIFEXITED(status) ? WEXITSTATUS(status) : EX_FAIL; reason = reason_of(code); break; }
		if (g_pause) reason = "writing";
		else if (g_stop) reason = "stopped";
		else if (!o->force && !hw_charging()) reason = "unplugged";
		if (reason) {
			/* within a second: the piece in work is dropped, finished lines stay */
			kill(wp, SIGTERM);
			for (int i = 0; i < 7; i++) {
				struct timespec t7 = { 0, 100 * 1000000L };
				if (waitpid(wp, &status, WNOHANG) == wp) break;
				nanosleep(&t7, NULL);
				if (i == 6) { kill(wp, SIGKILL); waitpid(wp, &status, 0); }
			}
			break;
		}
		if (now_s() - tb >= 5) { budget_add((long)((now_s() - tb) * 1000)); tb = now_s(); }
	}
	budget_add((long)((now_s() - tb) * 1000));
	/* the worker's counts are its own: read them again */
	kit_free(&k);
	kit_load(rel, &k);
	snprintf(k.stop, sizeof k.stop, "%s", reason ? reason : "error");
	k.stoptime = (long long)time(NULL);
	int fd2 = hw_store_lock();
	if (fd2 >= 0) { stats_save(&k); hw_store_unlock(fd2); }
	say(o, "stop\t%s", k.stop);
	(void)t0;
	ret = 0;
unrun:
	if (!pidfile_path(pp, sizeof pp)) unlink(pp);
out:
	kit_free(&k);
	plan_free(&p);
	for (size_t i = 0; i < nss; i++) hw_sample_free(&ss[i]);
	free(ss); free(w.origin); free(w.style_ids);
	for (size_t i = 0; i < w.cs.n; i++) { free(w.cs.c[i].text); free(w.cs.c[i].lang); }
	free(w.cs.c);
	if (w.ref) hw_genq_ref_free(w.ref);
	if (pool) hw_genq_pool_free(pool);
	if (g) hw_gen_free(g);
	return ret;
}

/* ---------------------------------------------------------------- SC-003 */

int hw_kit_spot(const char *path, const char *set, long limit, struct hw_kit_spot *out)
{
	memset(out, 0, sizeof *out);
	out->rate = -1;
	FILE *f = fopen(path, "re");
	if (!f) return -1;
	char *line = NULL, **seen = NULL;
	size_t cap = 0, ns = 0;
	while (getline(&line, &cap, f) > 0 && out->first < limit) {
		json_object *o = json_tokener_parse(line), *v;
		if (!o) continue;
		const char *s = NULL, *pr = NULL, *own = NULL, *ch = NULL;
		if (json_object_object_get_ex(o, "t", &v)) { json_object_put(o); continue; }       /* a set's header line */
		if (json_object_object_get_ex(o, "set", &v)) s = json_object_get_string(v);
		if (json_object_object_get_ex(o, "pair", &v)) pr = json_object_get_string(v);
		if (json_object_object_get_ex(o, "own", &v)) own = json_object_get_string(v);
		if (json_object_object_get_ex(o, "choice", &v)) ch = json_object_get_string(v);
		if (s && pr && own && ch && (!set || !strcmp(set, s))) {
			char key[512];
			snprintf(key, sizeof key, "%s\t%s", s, pr);
			int dup = 0;
			for (size_t i = 0; i < ns && !dup; i++) dup = !strcmp(seen[i], key);
			if (!dup) {
				seen = realloc(seen, (ns + 1) * sizeof *seen);
				seen[ns++] = strdup(key);
				out->first++;
				if (!strcmp(ch, "cant")) out->cant++;
				else if (!strcmp(ch, own)) out->own++;
				else out->imitation++;
			}
		}
		json_object_put(o);
	}
	for (size_t i = 0; i < ns; i++) free(seen[i]);
	free(seen); free(line);
	fclose(f);
	if (out->own + out->imitation) out->rate = (double)out->own / (double)(out->own + out->imitation);
	return 0;
}
