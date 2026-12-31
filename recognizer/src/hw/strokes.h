// SPDX-License-Identifier: GPL-2.0-or-later
// The strokes of a sample line without a JSON tree (strokes.c); used by hw_sample_parse.
#ifndef HW_STROKES_H
#define HW_STROKES_H

#include <stddef.h>
#include <stdint.h>
#include "sample.h"

struct hw_fast_strokes {
	struct hw_ink *strokes;         /* n of them (never NULL when read) */
	size_t n;
	int width;                      /* numbers per point, -1 without points */
	size_t from, to;                /* where the list stands in the line: [from, to) */
};

/* Reads the "strokes" of a line of len bytes (line[len] is 0): 1 read, 0 left to json-c
 * (nothing is kept then). */
int hw_fast_strokes(const char *line, size_t len, struct hw_fast_strokes *f);
void hw_fast_strokes_free(struct hw_fast_strokes *f);

#endif
