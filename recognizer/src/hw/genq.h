// SPDX-License-Identifier: GPL-2.0-or-later
// The generator's quality steps (docs/generator.md, "Quality steps"; specs 010 FR-004 to FR-007, 007 FR-036):
// several drafts of a piece, the broken ones rejected, the one most like the person's own letters kept
// chunk by chunk, the dots of i and j restored and the words spaced as the person spaces them. Written
// to follow the recipe the owner judged best in a blind test (recipe S) step for step; the numbers in
// it are measurements of real handwriting, not choices.
//
// The model these steps work around is that of Kotani, Tellex and Tompkin, "Generating Handwriting via
// Decoupled Style Descriptors" (ECCV 2020), in our own implementation; the steps are this project's.
#ifndef HW_GENQ_H
#define HW_GENQ_H

#include <stdint.h>
#include <stdio.h>
#include "gen.h"

/* ---- what real handwriting measured (p99 values of the BRUSH writers' own chunks of at most 10
 * characters, held-out halves): a draft above any of them is rejected */
#define HW_GENQ_P99_CROSS 2.0                    /* crossings of the strokes with themselves, per character */
#define HW_GENQ_P99_LONGEST 42.6371445268277     /* the longest stroke, x-heights */
#define HW_GENQ_P99_HOUT 1.4331733975605425      /* a letter's height against the writer's, |ln ratio| */
/* a letter is an outlier above the 95th percentile of real letters' z (Chamfer, DTW) */
#define HW_GENQ_CUT_CHAMFER 2.118620165665437
#define HW_GENQ_CUT_DTW 2.1126111807747345
#define HW_GENQ_NPT 24                           /* points a letter is resampled to */
#define HW_GENQ_CAP 150                          /* letters of one kind kept of the person's, at most */
#define HW_GENQ_MIN_DOTS 3                       /* the person's own dots needed, else the pooled ones */
#define HW_GENQ_DRAFTS 8                         /* drafts of a piece, by default */
/* a chunk whose best draft scores above this is not consistent with the person's own letters (FR-004): the p99 of
 * real chunks' scores (the same score of the person's other lines' chunks of at most 10 characters against their
 * 40 reference lines, 21 writers; docs/generator.md) */
#define HW_GENQ_P99_SCORE 8.9
#define HW_GENQ_STEADY 0.75                      /* a steady hand: the share of the way a word is pulled to the person's x-height and slant */
#define HW_GENQ_STEADY_LNF 0.4                   /* ... at most this |ln| of a word's scale ... */
#define HW_GENQ_STEADY_SHEAR 0.35                /* ... and this shear (dx per dy) */
#define HW_GENQ_STEADY_STEPS 4                   /* steep steps a word needs for its slant to be measured */

/* ---- the pooled statistics (generator.ghq): aggregates of many writers' letters */

struct hw_genq_pool;
/* Loads a ghq file; 0, or -1 with the reason in err. */
int hw_genq_pool_load(struct hw_genq_pool **out, const char *path, char *err, size_t errlen);
void hw_genq_pool_free(struct hw_genq_pool *p);
size_t hw_genq_pool_chars(const struct hw_genq_pool *p);
/* The statistics of a letter's z (mean, standard deviation; Chamfer then DTW; the global ones when the
 * pool has none for it) and the pooled median height of the letter in x-heights (0: none). */
void hw_genq_pool_letter(const struct hw_genq_pool *p, uint32_t cp, double c[2], double d[2], double *height);

/* ---- one person's reference statistics, from their samples */

struct hw_genq_ref;
/* The person's letters (24 points each, in x-heights, of at most HW_GENQ_CAP of a kind) with each
 * letter's distance to the others, their letter heights by character, their dots (the gap to the
 * letter, the offset, the size, how often written before the body) and the gaps between their words,
 * all measured on the samples as they are. 0, or -1 with the reason in err. */
int hw_genq_ref_build(const struct hw_gen *g, const struct hw_genq_pool *pool, const struct hw_sample *s, size_t ns,
		      struct hw_genq_ref **out, char *err, size_t errlen);
void hw_genq_ref_free(struct hw_genq_ref *r);
struct hw_genq_ref_info {
	size_t lines, letters, kinds;   /* sample lines used, letter instances kept, characters they are of */
	size_t heights, gaps, dots;     /* characters with a height, word gaps measured, dots found */
	int dots_pooled;                /* too few of their own dots: the pooled ones are used */
	double dot_gap, dot_off, dot_size, dot_before;
};
void hw_genq_ref_info(const struct hw_genq_ref *r, struct hw_genq_ref_info *i);

/* ---- the steps, on one chunk of ink */

/* A chunk as the checks read it: points in x-heights (y up from the baseline), strokes end at end[i],
 * k[i] the chunk's character the point belongs to (0 .. nc-1, the characters without spaces), cp the characters. */
struct hw_genq_ink {
	size_t n;
	const float *x, *y;
	const unsigned char *end;
	const int *k;
	size_t nc;
	const uint32_t *cp;
};

/* The chunk's own x-height: the median top of its small letters less the median bottom (at least 2 of
 * them, 3 points each, more than 0.05); NAN when it has none. */
double hw_genq_own_xh(const struct hw_genq_ink *c);

struct hw_genq_geom { double cross, longest, hout; int nletters; };
/* The anti-broken measures at x-height xh: strokes crossing themselves per character (strokes resampled 0.2
 * apart), the longest stroke, the largest |ln| of a letter's height against the person's (ref; 0 when none
 * of the letters has a height). */
void hw_genq_geom(const struct hw_genq_ink *c, double xh, const struct hw_genq_ref *ref, struct hw_genq_geom *out);
/* 1 when any of the three is above its p99 */
int hw_genq_rejected(const struct hw_genq_geom *g);

/* The style score of a chunk: the mean Chamfer z of its letters + the mean DTW z + the number of outlier
 * letters (z above the cut in either), the z of a letter against the person's own letters of its kind (their
 * leave-one-out distances, the pooled ones where the person wrote few). Lower is more like them.
 * A letter the person never wrote has no z; a chunk without a scored letter scores 0. *nscored: letters with a z. */
double hw_genq_score(const struct hw_genq_ink *c, double xh, const struct hw_genq_ref *ref, const struct hw_genq_pool *pool,
		     int *nscored);

/* ---- the whole piece */

/* What the piece keeps (FR-004, FR-005, FR-006). A piece whose best draft of a chunk is not consistent enough
 * (score_cut), or whose umlauts can't be marked, is not kept (hw_genq_write returns 1, the report counts why).
 * keep_rejected 1 (the default; recipe S): a chunk every draft of which is rejected keeps all its drafts for the
 * choice; 0 is the spec's FR-005: such a piece is not kept either. */
struct hw_genq_policy {
	int keep_rejected;
	double score_cut;               /* the cut on the chosen draft's score; <= 0: none */
	double steady;                  /* 0 off; else the share of the way each word is scaled and sheared to the person's x-height and slant */
};
void hw_genq_policy_get(struct hw_genq_policy *p);
void hw_genq_policy_set(const struct hw_genq_policy *p);       /* NULL: the default */

struct hw_genq_report {
	int chunks, drafts, candidates;
	int runaway;                    /* candidates with fewer than 2 points, dropped */
	int rejected;                   /* candidates rejected (any measure) */
	int rej_cross, rej_longest, rej_hout;
	int rej_read, read_chunks;      /* rejected by the reading (genread.h), chunks read */
	double read_ms;                 /* time spent reading */
	int inconsistent;               /* chunks whose best draft scores above the policy's cut */
	int not_kept;                   /* the piece was not kept (policy): 1 returned by hw_genq_write */
	int all_rejected;               /* chunks whose every candidate was rejected: all were kept for the choice */
	int off_first;                  /* chunks where the choice is not draft 0 */
	int unscored;                   /* chunks no letter of which could be scored (score 0) */
	int joins, joins_kept;          /* word spaces between chunks set from the person's, and those left at the generator's */
	int dots, dots_pooled;          /* dots restored; made from the pooled dot statistics */
	int um_marks, um_pooled, um_failed; /* umlauts given their marks (FR-006); of them from the person's dots, not their own umlauts; umlauts that could not be marked */
	int plain_frame;                /* the piece has too few small letters to measure an x-height: unit 1, baseline 0 */
	double steady_txh, steady_tsl;  /* the targets of the steady hand (x-height, slant); the slant NAN when none */
	double draw_ms, select_ms;
};

struct hw_genq_trace;
/* Writes the piece: opts->drafts drafts (default HW_GENQ_DRAFTS) of the text, the chunks rejected and chosen, the
 * ink assembled with the person's word spaces, the dots restored. The result is one line in the frame of the style,
 * as a draft of hw_gen_draw (nchunks 0). With `trace` set (tests, the checks of the port) it writes one JSON object
 * with what was drawn and decided, and the random numbers used. 0 when a line came out; -1 with the reason in err
 * (a character or word the generator can't write, a chunk no draft of which is usable); 1 when the policy does not
 * keep the piece (rep->not_kept; nothing written but, with `trace`, a short object). */
int hw_genq_write(const struct hw_gen *g, const struct hw_gen_style *style, const struct hw_genq_ref *ref,
		  const struct hw_genq_pool *pool, const char *text, const struct hw_gen_opts *opts, struct hw_gen_draft *out,
		  struct hw_genq_report *rep, FILE *trace, char *err, size_t errlen);

/* The pooled statistics' file (ghq, version 1), little-endian: "GHQS", version (1), the number of
 * characters (uint32), a reserved uint32; then as float64: the global z statistics (Chamfer mean,
 * standard deviation, DTW mean, standard deviation), the pooled dots (gap, offset, size, share before);
 * then per character, by code point: uint32 code point, uint32 0, float64 Chamfer mean, std, DTW mean, std,
 * median height (0: none). */

#endif
