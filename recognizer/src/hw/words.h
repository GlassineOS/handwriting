// SPDX-License-Identifier: GPL-2.0-or-later
// Words for reading prose: the person's learned words from the keyboard's word predictor's
// store. Without any, readings are the ink's (and the character model's) alone.
#ifndef HW_WORDS_H
#define HW_WORDS_H

#include <stddef.h>
#include <stdint.h>

#define HW_WORD_MAX 48                  /* bytes; longer runs of letters are not words */

struct hw_words;

/* The person's learned words of a language (loaded on first use, again when the store
 * changed); NULL when there are none. */
const struct hw_words *hw_words_get(const char *lang);
void hw_words_forget_all(void);

/* folded (lower case, apostrophes ASCII), UTF-8; out has room for 2 * n + 1 bytes */
size_t hw_fold(const char *s, size_t n, char *out);
uint32_t hw_fold_cp(uint32_t c);
int hw_is_letter(uint32_t c);
int hw_is_apostrophe(uint32_t c);

/* whether a folded word is learned (and not removed) */
int hw_words_known(const struct hw_words *w, const char *folded);
/* natural log of the weight of a learned word */
double hw_words_logp(void);

#endif
