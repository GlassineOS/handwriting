// SPDX-License-Identifier: GPL-2.0-or-later
// Parts of the generator's engine the quality steps (genq.c) share with it. Not an interface.
#ifndef HW_GEN_INT_H
#define HW_GEN_INT_H

#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include "gen.h"
#include "genq.h"
#include "sample.h"

struct dv { double *v; size_t n, cap; };
int dpush(struct dv *d, double x);
/* the median as numpy's: the mean of the two in the middle; NAN of none (sorts v) */
double hw_gen_median(double *v, size_t n);

/* one sample's points as they are (y down), before grouping */
struct rpts { size_t n, cap; double *x, *y; int *lab; unsigned char *end; };
int rpush(struct rpts *r, double x, double y, int lab, int end);

/* a sample line: its points with the character (index into the text's code points, -1 none) each
 * belongs to, the code points, and the preparation's own measures (xh, base) */
struct sline { struct rpts r; unsigned *cps; size_t nc; int use; double xh, base; };
/* (a sample's spans are repaired first, on a copy: hw_gen_fixed_spans) */
int hw_gen_sample_points(const struct hw_sample *s, struct sline *L);
/* ownink.c: a copy of the sample's spans with strokes credited to a neighbouring letter given back and dots given
 * to their i, j or umlaut; nspans arrays, each ended with -1, in one block (free() it). NULL when there is nothing
 * to work on or out of memory. The sample is not changed, and no sample is ever written back. */
int **hw_gen_fixed_spans(const struct hw_sample *s);
void hw_gen_sline_free(struct sline *L);
int hw_gen_is_xlet(unsigned c);        /* the small letters acemnorsuvwxz */

/* a sample line's points with a character into the model's frame (x-heights `L->xh`, y up from `L->base`, x from the
 * leftmost such point), strokes in the order of their first character, each resampled at most `step` apart, labels
 * never going back (the data preparation's convention); rs is appended to */
int hw_gen_row_points(const struct sline *L, double step, struct rpts *rs);

/* ---- architecture 2 (gen2.c) */
struct gen2;
/* the model from a whole ghg file of version 2: *chars (malloc'd, *nch) the characters it writes in class order */
int hw_gen2_parse(const unsigned char *buf, size_t len, struct gen2 **out, uint32_t **chars, size_t *nch, char *err, size_t errlen);
void hw_gen2_free(struct gen2 *l);
const struct gen2 *hw_gen2_of(const struct hw_gen *g);            /* NULL: architecture 1 */
int hw_gen2_style(const struct hw_gen *g, const struct hw_sample *s, size_t ns, struct hw_gen_style *out, char *err, size_t errlen);
void hw_gen2_style_free(struct gen2_style *st);
int hw_gen2_draw(const struct hw_gen *g, const struct hw_gen_style *style, const char *text, const struct hw_gen_opts *opts,
		 struct hw_gen_draft **out, char *err, size_t errlen);
/* the style as JSON (--trace): the rows (the lines the tokens and the plan were made from), the x-height, the gap */
void hw_gen2_trace_style(const struct hw_gen *g, const struct hw_gen_style *st, FILE *f);
/* the recipe value of architecture 2 the engine was asked for by name ("bias", "samebias", "line_chars", ...), NAN if none */
double hw_gen2_recipe(const struct hw_gen *g, const char *name);
/* one line's decoder given its inputs at every step (teacher forcing): the characters (classes as hw_gen_class, 2 and up),
 * word starts, the plan (points, lift after, nc x kin inner lifts), T steps of the 12 step inputs and the letter index;
 * mdn T x 6 nmix */
int hw_gen2_teacher(const struct hw_gen *g, const struct hw_gen_style *st, const int *cls, const int *sp, int nc, const float *pl,
		    const float *plift, const float *pin, const float *din, const int *tok, long T, float samebias, float *mdn);
/* the plan of one line (as hw_gen2_teacher takes it) from the style's rows */
int hw_gen2_plan(const struct hw_gen *g, const struct hw_gen_style *st, const int *cls, const int *sp, int nc, float *pl, float *plift,
		 float *pin);
/* threads the style's token encoder uses (1 to 16; the tokens are the same for any number) */
void hw_gen_set_style_threads(int n);
/* the tokens of the style: n x d, malloc'd (tests) */
float *hw_gen2_tokens(const struct hw_gen_style *st, size_t *n, size_t *d);

/* a draft as a sample line (gencli.c): em units, the model's unit the x-height xh em, the baseline `base` em
 * down, provenance.generator = model hash, draft number, seed (and the quality counts of q, drafts). malloc'd. */
char *hw_gen_draft_line(const struct hw_gen_draft *d, const char *text, const char *lang, double xh, double base,
			const struct hw_gen *g, int number, unsigned long long seed, const struct hw_genq_report *q, int drafts);

#endif
