// SPDX-License-Identifier: GPL-2.0-or-later
// Which strokes are which letter in a prompted sample that was stored without that (a language nothing read when it
// was written: docs/samples.md, `inferred` as a whole). Worked out from the sample's own text by the base model, on a
// copy; the sample is never changed (docs/generator.md, "Their own ink"; spec 007 FR-039).
#ifndef HW_MATCH_H
#define HW_MATCH_H

#include <stddef.h>
#include "recog.h"
#include "sample.h"

#define HW_MATCH_FIT 0.6        /* the fit from which it counts: a prompted sample's own check (FIT_OK) */

/* 1 when none of the sample's characters has a stroke */
int hw_match_wanted(const struct hw_sample *s);
/* Gives s its spans. *fit: how well the ink fits the text, 0..1. 0 done, 1 not to be matched (too short, a character
 * the model lacks), -1 out of memory. Safe from several threads between hw_size_hold(l->lang) and hw_size_hold(NULL). */
int hw_match_spans(struct hw_lang *l, struct hw_sample *s, double *fit);

/* Matches what of the n samples (their ids) the store's file has no match for yet, over `threads` threads, and keeps
 * the result there: letters/matched, derived, one line per sample with its id, fit and stroke numbers; nothing of
 * the text or the ink. Lines of samples not among ids are dropped. stop (may be NULL): set to stop early; what was
 * done is kept. Returns how many were matched now, -1 on an error. */
struct hw_match_file;
long hw_match_update(struct hw_lang *l, char (*ids)[17], size_t n, int threads, const int *stop);
struct hw_match_file *hw_match_load(const struct hw_lang *l);
void hw_match_free(struct hw_match_file *f);
/* s's spans from the file: 1 given (the fit is enough), 0 not good enough, -1 not in the file */
int hw_match_get(const struct hw_match_file *f, const char *id, struct hw_sample *s);

#endif
