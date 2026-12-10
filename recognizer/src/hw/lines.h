// SPDX-License-Identifier: GPL-2.0-or-later
// Ink over several lines is read line by line (spec 001 FR-002a, docs/recognizer.md, Lines of
// ink): one tilt, core height and baseline fitted over two lines would read neither.
#ifndef HW_LINES_H
#define HW_LINES_H

#include <stddef.h>
#include "featurize.h"
#include "recog.h"
#include "size.h"

/* A stroke starts a new line when its vertical middle lies more than HW_LINE_DROP reference
 * heights below the bottom of the line so far AND its left edge is more than HW_LINE_RETURN
 * reference heights left of that line's right edge (the return to the margin) */
#define HW_LINE_DROP 0.5
#define HW_LINE_RETURN 3.0
/* the frames between two lines that read as a space */
#define HW_LINE_GAP_FRAMES 2

/* The line of every stroke: returns the number of lines (0 for no ink) and gives line_of[i]
 * (0-based, numbered in the order of the lines' first strokes) for each of the n strokes.
 * h: the reference letter height in the ink's units, 0 or less: the median stroke height.
 * Empty strokes get the line of the stroke before them. */
int hw_lines(const struct hw_stroke *s, size_t n, double h, int *line_of);

/* hw_run_sized over the ink read line by line. One line: exactly hw_run_sized. More: each
 * line's strokes (in their order) run on their own and the runs joined into one, with a few
 * frames that read as a space between two lines, so that reading, aligning and the rest work
 * on it unchanged; org[].stroke counts the strokes as given. */
int hw_run_lines(struct hw_lang *l, const struct hw_stroke *s, size_t ns, const struct hw_size_ref *ref,
		 struct hw_run *r);
/* the same with hw_run_at's plain run per line (no size weighing; the gestures' reading) */
int hw_run_lines_plain(struct hw_lang *l, const struct hw_stroke *s, size_t ns, const struct hw_size_ref *ref,
		       struct hw_run *r);

#endif
