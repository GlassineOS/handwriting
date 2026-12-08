// SPDX-License-Identifier: GPL-2.0-or-later
// The generator's check by reading (docs/generator.md "Rejection by reading"; spec 010 FR-005): a draft the
// recognizer reads as other than its text, where it reads the person's own ink of that text as its text, is
// rejected. The chunk is read as it is written, in the model's frame (the person's x-height 1, y up from the
// baseline), by the recognizer's best reading of the ink alone (no word list, no character model).
#ifndef HW_GENREAD_H
#define HW_GENREAD_H

#include <stddef.h>
#include "genq.h"

/* A chunk is rejected when its reading is further from its text than this share of the text's characters
 * (edit distance, spaces left out). Chosen on real chunks of writers other than those it is reported on:
 * docs/generator.md. */
#define HW_GENREAD_CUT 0.45

struct hw_genread_result { int dist, len, rlen; };

/* Reads with the recognizer in `file` (NULL: the installed model of lang) and rejects above `cut` (a share of
 * the text's characters; <= 0: HW_GENREAD_CUT). 0; -1 with the reason in err (the file can't be read). */
int hw_genread_use(const char *file, const char *lang, double cut, char *err, size_t errlen);
/* 1 when reading is on and a recognizer is at hand (reading is off without `hw_genread_use`) */
int hw_genread_on(void);
double hw_genread_cut(void);
/* Reads the chunk at x-height xh; *r is set. 0; 1 no reading (nothing to read, the model lacks a character of the
 * text: not rejected); -1 out of memory. */
int hw_genread_chunk(const struct hw_genq_ink *c, double xh, struct hw_genread_result *r);
/* 1 when the reading is further from the text than the cut */
int hw_genread_rejected(const struct hw_genread_result *r);

#endif
