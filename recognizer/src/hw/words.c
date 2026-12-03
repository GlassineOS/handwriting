// SPDX-License-Identifier: GPL-2.0-or-later
// The person's learned words for reading prose (words.h), from the keyboard's word
// predictor's store (GlassineOS/shell docs/predictor.md); folding and the letter classes are
// the predictor's too, so a word matches the same way on both sides.
#include <errno.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include "store.h"
#include "words.h"

struct hw_words {
	char lang[36];
	/* the person's words: learned (folded, sorted) and removed */
	char **learned, **removed;
	size_t nlearned, nremoved;
	struct stat lst;
	int have_lst;
};

static struct hw_words cache[4];
static size_t ncache;

static int store_path(char *p, size_t n)
{
	/* a writer's store reads no learned words: they are the person's */
	if (hw_store_writer()) return -1;
	const char *x = getenv("XDG_DATA_HOME"), *home = getenv("HOME");
	if (x && x[0] == '/') return snprintf(p, n, "%s/glassine/predict/words", x) >= (int)n ? -1 : 0;
	if (!home || home[0] != '/') return -1;
	return snprintf(p, n, "%s/.local/share/glassine/predict/words", home) >= (int)n ? -1 : 0;
}

static void free_list(char **l, size_t n)
{
	for (size_t i = 0; i < n; i++) free(l[i]);
	free(l);
}

static int cmp_str(const void *a, const void *b) { return strcmp(*(char *const *)a, *(char *const *)b); }

static void push(char ***l, size_t *n, size_t *cap, const char *s)
{
	if (*n == *cap) {
		size_t c = *cap ? *cap * 2 : 64;
		char **x = realloc(*l, c * sizeof *x);
		if (!x) return;
		*l = x; *cap = c;
	}
	char *d = strdup(s);
	if (d) (*l)[(*n)++] = d;
}

/* the predictor's store, version 1: "w LANG WORD COUNT DAY" and "x LANG WORD" lines (tabs
 * or spaces); a line it doesn't understand counts for nothing */
static void store_load(struct hw_words *w)
{
	char p[4096];
	struct stat st;
	if (store_path(p, sizeof p) || stat(p, &st)) memset(&st, 0, sizeof st);
	if (w->have_lst && st.st_ino == w->lst.st_ino && st.st_size == w->lst.st_size &&
	    st.st_mtim.tv_sec == w->lst.st_mtim.tv_sec && st.st_mtim.tv_nsec == w->lst.st_mtim.tv_nsec)
		return;
	free_list(w->learned, w->nlearned);
	free_list(w->removed, w->nremoved);
	w->learned = w->removed = NULL;
	w->nlearned = w->nremoved = 0;
	w->lst = st;
	w->have_lst = 1;
	if (!st.st_size) return;
	FILE *f = fopen(p, "re");
	if (!f) return;
	char line[512];
	size_t cl = 0, cr = 0;
	size_t base = strcspn(w->lang, "-_");
	if (!fgets(line, sizeof line, f) || strncmp(line, "glassine-words 1", 16)) { fclose(f); return; }
	while (fgets(line, sizeof line, f)) {
		char *k = strtok(line, " \t\r\n"), *lang = strtok(NULL, " \t\r\n"), *word = strtok(NULL, " \t\r\n");
		if (!k || !lang || !word || strlen(word) > HW_WORD_MAX) continue;
		char fw[2 * HW_WORD_MAX + 1];
		hw_fold(word, strlen(word), fw);
		if (!strcmp(k, "x")) push(&w->removed, &w->nremoved, &cr, fw);
		else if (!strcmp(k, "w") && (!strcmp(lang, w->lang) || (strlen(lang) == base && !strncmp(lang, w->lang, base))))
			push(&w->learned, &w->nlearned, &cl, fw);
	}
	fclose(f);
	qsort(w->learned, w->nlearned, sizeof *w->learned, cmp_str);
	qsort(w->removed, w->nremoved, sizeof *w->removed, cmp_str);
}

static int listed(char *const *l, size_t n, const char *s)
{
	return l && bsearch(&s, l, n, sizeof *l, cmp_str) != NULL;
}

const struct hw_words *hw_words_get(const char *lang)
{
	struct hw_words *w = NULL;
	for (size_t i = 0; i < ncache; i++) if (!strcmp(cache[i].lang, lang)) w = &cache[i];
	if (!w) {
		if (ncache == sizeof cache / sizeof *cache) {
			free_list(cache[0].learned, cache[0].nlearned);
			free_list(cache[0].removed, cache[0].nremoved);
			memmove(cache, cache + 1, sizeof cache - sizeof *cache);
			ncache--;
		}
		w = &cache[ncache++];
		memset(w, 0, sizeof *w);
		snprintf(w->lang, sizeof w->lang, "%s", lang);
	}
	store_load(w);
	return w->nlearned ? w : NULL;
}

void hw_words_forget_all(void)
{
	for (size_t i = 0; i < ncache; i++) {
		free_list(cache[i].learned, cache[i].nlearned);
		free_list(cache[i].removed, cache[i].nremoved);
	}
	ncache = 0;
}

/* ---------------------------------------------------------------- text */

static int u8dec(const unsigned char *s, size_t n, uint32_t *cp)
{
	unsigned c = s[0];
	int len; uint32_t v;
	if (c < 0x80) { *cp = c; return 1; }
	if (c >= 0xC2 && c <= 0xDF) { len = 2; v = c & 0x1F; }
	else if (c >= 0xE0 && c <= 0xEF) { len = 3; v = c & 0x0F; }
	else if (c >= 0xF0 && c <= 0xF4) { len = 4; v = c & 0x07; }
	else { *cp = 0xFFFD; return 1; }
	if ((size_t)len > n) { *cp = 0xFFFD; return 1; }
	for (int i = 1; i < len; i++) {
		if ((s[i] & 0xC0) != 0x80) { *cp = 0xFFFD; return 1; }
		v = (v << 6) | (s[i] & 0x3F);
	}
	*cp = v;
	return len;
}

static int u8enc(uint32_t c, char *o)
{
	if (c < 0x80) { o[0] = (char)c; return 1; }
	if (c < 0x800) { o[0] = (char)(0xC0 | c >> 6); o[1] = (char)(0x80 | (c & 0x3F)); return 2; }
	if (c < 0x10000) {
		o[0] = (char)(0xE0 | c >> 12); o[1] = (char)(0x80 | ((c >> 6) & 0x3F));
		o[2] = (char)(0x80 | (c & 0x3F)); return 3;
	}
	o[0] = (char)(0xF0 | c >> 18); o[1] = (char)(0x80 | ((c >> 12) & 0x3F));
	o[2] = (char)(0x80 | ((c >> 6) & 0x3F)); o[3] = (char)(0x80 | (c & 0x3F)); return 4;
}

uint32_t hw_fold_cp(uint32_t c)
{
	if (c < 0x80) return (c >= 'A' && c <= 'Z') ? c + 32 : c;
	if (c >= 0xC0 && c <= 0xDE && c != 0xD7) return c + 32;
	if (c >= 0x100 && c <= 0x17F) {
		if (c == 0x130) return 'i';
		if (c == 0x131 || c == 0x138 || c == 0x149 || c == 0x17F) return c;
		if (c == 0x178) return 0xFF;
		if ((c >= 0x139 && c <= 0x148) || (c >= 0x179 && c <= 0x17E)) return (c & 1) ? c + 1 : c;
		return (c & 1) ? c : c + 1;
	}
	if (c >= 0x391 && c <= 0x3AB && c != 0x3A2) return c + 32;
	if (c >= 0x410 && c <= 0x42F) return c + 32;
	if (c >= 0x400 && c <= 0x40F) return c + 80;
	if (c == 0x1E9E) return 0xDF;
	if (c == 0x2019 || c == 0x2BC) return '\'';
	return c;
}

size_t hw_fold(const char *s, size_t n, char *out)
{
	size_t i = 0, o = 0;
	while (i < n) {
		uint32_t c;
		i += (size_t)u8dec((const unsigned char *)s + i, n - i, &c);
		o += (size_t)u8enc(hw_fold_cp(c), out + o);
	}
	out[o] = 0;
	return o;
}

int hw_is_letter(uint32_t c)
{
	if (c < 0x80) return (c | 32) >= 'a' && (c | 32) <= 'z';
	if (c < 0xC0 || c == 0xD7 || c == 0xF7 || c == 0xFFFD) return 0;
	if (c < 0x2000) return 1;
	if (c >= 0x3040 && c < 0xD800) return 1;
	return 0;
}

int hw_is_apostrophe(uint32_t c) { return c == '\'' || c == 0x2019 || c == 0x2BC; }

/* ---------------------------------------------------------------- lookups */

int hw_words_known(const struct hw_words *w, const char *folded)
{
	return w && !listed(w->removed, w->nremoved, folded) && listed(w->learned, w->nlearned, folded);
}

/* a learned word weighs 2^-16, as the predictor weighs one in its context */
double hw_words_logp(void) { return log(exp2(-16)); }
