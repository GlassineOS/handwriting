// SPDX-License-Identifier: GPL-2.0-or-later
// Letter labels of the generator's reference ink from the recognizer's forced alignment (docs/generator.md,
// "Letter labels"; spec 010): which character each point of a stroke several characters share belongs to.
// Where this gives nothing the labels are the preparation's fallback, equal parts of the stroke's arc length.
#ifndef HW_GENAL_H
#define HW_GENAL_H

#include <stddef.h>
#include "sample.h"

/* where a letter ends, in frames before the first frame of the next letter's own: the recognizer's
 * spike for a letter comes about a frame after its ink starts (measured on three writers' lines with
 * their true labels, docs/generator.md); the middle between two spikes puts the cut a letter too late */
#define HW_GEN_ALIGN_LEAD 1.0

/* the ways to label a shared stroke */
enum {
	HW_GEN_ALIGN_ARC = 0,           /* equal arc length */
	HW_GEN_ALIGN_LOCAL = 1,         /* the recognizer's frames over the stroke, aligned to the stroke's own characters */
};

/* The recognizer's frames and mode for labels from now on. file: a recognizer file (ghm) to read
 * with; NULL: the installed model of each sample's language (hw_lang_get). mode as above. 0, or -1
 * with the reason in err (the file can't be read). The first call chooses; without one the mode is
 * HW_GEN_ALIGN_LOCAL with the installed model, GLASSINE_HANDWRITING_GENALIGN=off|arc|local|global
 * overriding (tests and measurements). */
int hw_gen_align_use(const char *file, int mode, char *err, size_t errlen);

/* Labels for the strokes of s that several characters share. own[off[i] .. off[i + 1]) are the
 * characters (indices into cps, in order) of stroke i; xh and base the line's x-height and baseline
 * (y down; NAN: none). lab[i] is set (malloc'd, one per point of the stroke: index into the stroke's
 * owner list) for each stroke the recognizer labelled, else NULL (arc length). Returns how many
 * strokes it labelled (0 when there is no recognizer or no ink to read), -1 out of memory. */
int hw_gen_align_labels(const struct hw_sample *s, const unsigned *cps, size_t nc, const int *own, const size_t *off,
			double xh, double base, int **lab);

/* counts of the last calls, for measurements and tests */
struct hw_gen_align_count { long strokes, aligned, fell_back; };
void hw_gen_align_counts(struct hw_gen_align_count *c);

#endif
