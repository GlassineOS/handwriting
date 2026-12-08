// SPDX-License-Identifier: GPL-2.0-or-later
// Parts of the generator's engine the quality steps (genq.c) share with it. Not an interface.
#ifndef HW_GEN_INT_H
#define HW_GEN_INT_H

#include <stddef.h>
#include "gen.h"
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
int hw_gen_sample_points(const struct hw_sample *s, struct sline *L);
void hw_gen_sline_free(struct sline *L);
int hw_gen_is_xlet(unsigned c);        /* the small letters acemnorsuvwxz */

#endif
