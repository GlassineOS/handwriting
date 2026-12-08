// SPDX-License-Identifier: GPL-2.0-or-later
// The generator's check by reading (genread.h).
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "genread.h"
#include "model.h"
#include "recog.h"

static struct { int on; double cut; char lang[36]; int have; struct hw_lang ex; } R;

int hw_genread_use(const char *file, const char *lang, double cut, char *err, size_t errlen)
{
	if (R.have) { hw_model_free(&R.ex.model); R.have = 0; }
	memset(&R, 0, sizeof R);
	R.cut = cut > 0 ? cut : HW_GENREAD_CUT;
	snprintf(R.lang, sizeof R.lang, "%s", lang && *lang ? lang : "en");
	if (file) {
		if (hw_model_load(&R.ex.model, file, err, errlen)) return -1;
		if (R.ex.model.kind > HW_GHM_KIND_RECOGNIZER) { snprintf(err, errlen, "not a recognizer"); hw_model_free(&R.ex.model); return -1; }
		R.ex.loaded = 1;
		snprintf(R.ex.lang, sizeof R.ex.lang, "gen-read");
		R.have = 1;
	} else {
		char bl[40];
		if (hw_lang_base(R.lang, bl, sizeof bl) || !hw_lang_get(bl)) {
			snprintf(err, errlen, "no recognizer for %s", R.lang);
			return -1;
		}
		snprintf(R.lang, sizeof R.lang, "%s", bl);        /* the base model that reads it */
	}
	R.on = 1;
	return 0;
}

int hw_genread_on(void) { return R.on; }
double hw_genread_cut(void) { return R.on ? R.cut : HW_GENREAD_CUT; }

int hw_genread_chunk(const struct hw_genq_ink *c, double xh, struct hw_genread_result *r)
{
	memset(r, 0, sizeof *r);
	struct hw_lang *l = R.have ? &R.ex : R.on ? hw_lang_get(R.lang) : NULL;
	if (!l || !c->n || !c->nc) return 1;
	for (size_t i = 0; i < c->nc; i++) if (!hw_class_of(&l->model, c->cp[i])) return 1;
	size_t ns = 0;
	for (size_t i = 0; i < c->n; i++) ns += c->end[i];
	if (!c->end[c->n - 1]) ns++;
	struct hw_stroke *st = calloc(ns + 1, sizeof *st);
	double *x = malloc(c->n * sizeof *x), *y = malloc(c->n * sizeof *y), *t = malloc(c->n * sizeof *t);
	if (!st || !x || !y || !t) { free(st); free(x); free(y); free(t); return -1; }
	size_t q = 0, a = 0;
	for (size_t i = 0; i < c->n; i++) {
		x[i] = c->x[i]; y[i] = -(double)c->y[i]; t[i] = (double)i * 0.005;
		if (c->end[i] || i + 1 == c->n) { st[q++] = (struct hw_stroke){ i + 1 - a, x + a, y + a, t + a }; a = i + 1; }
	}
	size_t *np = malloc((ns + 1) * sizeof *np);
	if (!np) { free(st); free(x); free(y); free(t); return -1; }
	for (size_t i = 0; i < ns; i++) np[i] = st[i].n;
	struct hw_run run;
	int ret = 1;
	double h = l->model.version == HW_GHM_VERSION_REF ? (xh > 0 ? xh : 1.0) : 0;
	if (hw_run_at(l, st, ns, h, h > 0 ? 0.0 : NAN, &run) < 0) goto out;      /* no reading: not rejected */
	if (run.rows > 0 && run.T > 0) {
		struct hw_reading rd;
		run.npoints = np;
		hw_read(l, &run, 1, &rd);
		/* no reading at all is an empty one: every character of the text is missing */
		int rl = rd.n > 0 ? rd.c[0].len : 0;
		unsigned *rt = malloc((size_t)(rl + 1) * sizeof *rt);
		if (!rt) { hw_run_free(&run); ret = -1; goto out; }
		size_t m = 0;
		for (int k = 0; k < rl; k++) if (rd.c[0].cp[k] != ' ') rt[m++] = rd.c[0].cp[k];
		r->dist = (int)hw_edit(rt, m, c->cp, c->nc);
		r->len = (int)c->nc;
		r->rlen = (int)m;
		free(rt);
		ret = 0;
	}
	hw_run_free(&run);
out:
	free(st); free(x); free(y); free(t); free(np);
	return ret;
}

int hw_genread_rejected(const struct hw_genread_result *r)
{
	return r->len > 0 && (double)r->dist > hw_genread_cut() * (double)r->len;
}
