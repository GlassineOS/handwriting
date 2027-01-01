// SPDX-License-Identifier: GPL-2.0-or-later
// Text put together from runs of the person's own ink (docs/generator.md, "Their own ink"; spec 007 FR-039):
// neighbouring runs overlap by one letter, so every move from a letter to the next is one their hand made.
// The book is made once from their samples and is not safe to use from two threads at once. Nothing it writes
// is ever a sample (spec 010 FR-010), and no sample is changed.
#ifndef HW_OWNINK_H
#define HW_OWNINK_H

#include <stddef.h>
#include <stdint.h>
#include "sample.h"

#define HW_OWNINK_MIN 100       /* usable samples before the person's own ink is used (FR-039) */
#define HW_OWNINK_WORD 64       /* a word's characters at most; a longer one is the generator's */

struct hw_ownink;

struct hw_ownink *hw_ownink_new(void);
/* one of the person's samples: 1 taken, 0 nothing in it can be used, -1 out of memory */
int hw_ownink_add(struct hw_ownink *b, const struct hw_sample *s);
/* after the last sample: 0, or -1 when out of memory */
int hw_ownink_finish(struct hw_ownink *b);
void hw_ownink_free(struct hw_ownink *b);
size_t hw_ownink_samples(const struct hw_ownink *b);
/* the x-height (the median over the samples, in their units) and the usual word gap (x-heights) */
double hw_ownink_xh(const struct hw_ownink *b);
float hw_ownink_space(const struct hw_ownink *b);
/* 1 when the person has written this character */
int hw_ownink_has(const struct hw_ownink *b, uint32_t cp);
size_t hw_ownink_nchars(const struct hw_ownink *b);
uint32_t hw_ownink_char(const struct hw_ownink *b, size_t i);
/* how much extra a letter costs each time the text already used it */
#define HW_OWNINK_AGAIN 1.5f

/* a new text: no letter used yet; the same samples, texts and seed give the same ink */
void hw_ownink_start(struct hw_ownink *b, uint64_t seed);
/* the space to the next word, x-heights: one of the middle half of the person's own */
float hw_ownink_gap(struct hw_ownink *b);

/* one word: x in x-heights from its leftmost point, y up from the baseline */
struct hw_ownink_word {
	size_t n, cap;
	float *x, *y;
	unsigned char *end;
	int *ch;                        /* the character of the word each point belongs to */
	float xmax;
	float left;                     /* where its first letter begins: a tail may reach back further */
	int runs, lone;                 /* runs it was put together from; letters set beside their neighbour */
	int nlet;
	int let[HW_OWNINK_WORD];        /* the book's letters used */
	float cx[HW_OWNINK_WORD];       /* each character's middle, where it was put (x as the points') */
};
enum {
	HW_OWNINK_OK = 0,
	HW_OWNINK_LONE = 1,     /* written, but with more than one lone letter per four: the generator's, if it can */
	HW_OWNINK_CANT = 2,     /* not written: a character they never wrote, or no way to put it together */
	HW_OWNINK_MEM = -1
};
/* the word cp[0..n) (no spaces) in w (zeroed, or used before; hw_ownink_word_free) */
int hw_ownink_word(struct hw_ownink *b, const uint32_t *cp, size_t n, struct hw_ownink_word *w);
/* the word was shown: its letters cost more for the rest of the text */
void hw_ownink_use(struct hw_ownink *b, const struct hw_ownink_word *w);
void hw_ownink_word_free(struct hw_ownink_word *w);

#endif
