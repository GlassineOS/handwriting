// SPDX-License-Identifier: GPL-2.0-or-later
// The handwriting generator (docs/generator.md; specs 007 and 010): writes a text as pen
// strokes in a person's style. Two architectures, each its own model file version; the engine
// runs either in plain C (float32; vector extensions, one thread by default).
//
// Architecture 1 (ghg version 1, `glassine-train export-generator`):
//   style:  reference ink (samples with their text and the strokes of each character) -> the
//           style encoder (a bidirectional LSTM) and the writer's measured proportions
//   draft:  a text -> chunks of whole words -> a decoder (two LSTM layers, a mixture density
//           output, a pen and an advance flag, a hard pointer into the characters) sampled
//           for B drafts at once -> the chunks placed left to right as one line
// Architecture 2 (ghg version 2, tools/ckpt2ghg.py; gen2.c):
//   style:  reference ink -> whole lines in the model's frame -> a token per character (a
//           bidirectional GRU over its points) and the letter planner's pools
//   draft:  a text -> lines of whole words -> per line a plan (points per letter, pen lifts) from
//           the writer's own lines -> a decoder (two LSTM layers, attention over the tokens, the
//           tokens of the letter being drawn and the text around the pointer) whose pointer and
//           pen follow the plan -> the words, as drawn, line after line
#ifndef HW_GEN_H
#define HW_GEN_H

#include <stddef.h>
#include <stdint.h>
#include "sample.h"

#define HW_GEN_MAGIC "GHGN"
#define HW_GEN_VERSION 1                /* the file version of architecture 1 */
#define HW_GEN_VERSION_LINE 2           /* the file version of architecture 2 */
#define HW_GEN_KIND 3                   /* header word 14: the kind (ghm: 1 recognizer, 2 aligner) */
#define HW_GEN_ARCH_POINTER 1           /* architecture 1: the pointer decoder with a style vector */
#define HW_GEN_ARCH_LINE 2              /* architecture 2: the line decoder with reference tokens and a letter plan */
#define HW_GEN_MAXB 16                  /* drafts decoded in lockstep */
#define HW_GEN_MAXW 128                 /* the style vector's width, at most */
#define HW_GEN_NDSC 13                  /* the descriptor: the writer's measured proportions */
#define HW_GEN_MAXNC 48                 /* characters in one decoder job, primer included */
#define HW_GEN_MAXCLASS 1024
#define HW_GEN_LAYERS 2

struct hw_gen_cfg {
	uint32_t arch, emb, wdim, hid, ehid, nmix, ndsc, nclass, fhid, layers;
};

/* What the file fixes besides the weights: how the model was trained and sampled. */
struct hw_gen_recipe {
	float dscale;                   /* the descriptor is multiplied by it before the decoder */
	float sig_min, sig_max;         /* the mixture's log standard deviations are clamped to these */
	float bias;                     /* sampling bias: sharper mixtures (0: the model's own) */
	float adv, pen;                 /* thresholds on the advance and pen-lift probabilities */
	float maxpc;                    /* points per character at most (the advance is forced) */
	float ref_chars, ref_points;    /* a reference chunk: characters, points at most */
	float gen_chars;                /* a reference chunk's words are grouped to this many characters at most when a text's chunks are one word each (kept for the file format) */
	float gap;                      /* between chunks, x-heights */
	float step;                     /* point spacing of reference ink, x-heights */
	float enc_points;               /* the encoder's segment, points at most */
	char primer[16];                /* written before each chunk and dropped */
};

struct hw_gen;

/* Loads a ghg file; 0, or -1 with the reason in err (the reasons are in docs/generator.md). */
int hw_gen_load(struct hw_gen **out, const char *path, char *err, size_t errlen);
void hw_gen_free(struct hw_gen *g);
const struct hw_gen_cfg *hw_gen_cfg(const struct hw_gen *g);
const struct hw_gen_recipe *hw_gen_recipe(const struct hw_gen *g);
uint64_t hw_gen_hash(const struct hw_gen *g);            /* of the whole file */
size_t hw_gen_nchars(const struct hw_gen *g);            /* characters it writes */
uint32_t hw_gen_char(const struct hw_gen *g, size_t i);  /* the i-th character's code point */
/* class of a code point (2 and up), 0 if the generator can't write it */
int hw_gen_class(const struct hw_gen *g, uint32_t cp);

/* ---- the style */

struct gen2_style;

struct hw_gen_style {
	float w[HW_GEN_MAXW];           /* the encoder's vector (cfg.wdim of them; architecture 1) */
	float dsc[HW_GEN_NDSC];         /* the descriptor (architecture 1) */
	unsigned nchunks, nchars, npoints;   /* architecture 2: rows (lines), characters (tokens), points */
	double xh;                      /* the writer's x-height in the samples' units: the model's unit (hw_gen_style only) */
	double gap;                     /* the space between words a consumer that lays them out uses (x-heights) */
	struct gen2_style *line;        /* architecture 2: the tokens and the planner (hw_gen_style_free) */
};

/* frees what hw_gen_style allocated (architecture 2); the struct itself is the caller's */
void hw_gen_style_free(struct hw_gen_style *st);

/* One chunk of reference ink in the model's frame: x-heights, y up from the baseline, x from
 * the chunk's left edge, points about `step` apart; k[i] the index (into cls) of the character
 * point i belongs to, never decreasing; end[i] set where the pen is lifted after point i. */
struct hw_gen_chunk {
	size_t n, nchars;
	float *x, *y;
	unsigned char *end;
	int *k;
	uint32_t *cp;                   /* nchars: the characters, as code points */
	unsigned char *spb;             /* nchars: 1 where a word starts (not the first character of the chunk) */
};

/* the slant (median dx/dy of the steep downward steps) of a piece of ink; NAN (and *nsteps 0) when it has none */
double hw_gen_slant(const float *x, const float *y, const unsigned char *end, size_t n, size_t *nsteps);

void hw_gen_chunks_free(struct hw_gen_chunk *c, size_t n);
/* Reference chunks from the samples (the person's confirmed ones), as the model was trained on its
 * data (the data preparation of gen17): the unit is the writer's x-height, the median over the
 * samples of the median height of their small letters with strokes of their own (*xh, in the samples'
 * units); y up from the sample's baseline, the median bottom of its small letters; strokes are ordered
 * by their first character; a stroke several characters share is cut into parts of equal arc length
 * in their order; each stroke is resampled at most `step` apart; whole words are grouped as the
 * model was trained. *out malloc'd (hw_gen_chunks_free). Returns the number of chunks, or -1 with err. */
long hw_gen_chunks(const struct hw_gen *g, const struct hw_sample *s, size_t ns, struct hw_gen_chunk **out,
		   double *xh, char *err, size_t errlen);
/* The style from chunks: the encoder over segments of at most enc_points points, their
 * per-character estimates averaged; the descriptor from the chunks' measurements. */
int hw_gen_style_chunks(const struct hw_gen *g, const struct hw_gen_chunk *c, size_t nc, struct hw_gen_style *out,
			char *err, size_t errlen);
int hw_gen_style(const struct hw_gen *g, const struct hw_sample *s, size_t ns, struct hw_gen_style *out, char *err,
		 size_t errlen);

/* ---- drafts */

/* what the engine records of one decoder job, when asked (tests, trace) */
struct hw_gen_trace_job {
	int draft, chunk, nc, steps;
	const int *ids, *spb;           /* the job's characters (primer included) and their word starts */
	const float *u, *z;             /* the noise it drew: steps, steps x 2 */
	const float *o, *fl;            /* the raw outputs: steps x 6 nmix, steps x 2 (logits; architecture 1) */
	/* architecture 2 (NULL otherwise): a job is a line; ids are its characters (classes), spb[i] 1 where a word starts
	 * at character i (not the first); the plan (nc each: points, lift after, nc x kin inner lifts); the points */
	const float *pl, *plift, *pin;
	int kin, nmix;
	const float *x, *y;
	const unsigned char *end;
	const int *tok;
};

/* what a stream is handed: kind HW_GEN_EMIT_POINTS, n points of chunk `chunk` (the primer dropped; x, y as the
 * decoder gives them, in x-heights from the chunk's start, y up from the baseline; end: the pen lifts after the
 * point; ch: the code point index of the text the point belongs to), or HW_GEN_EMIT_CHUNK when the chunk is
 * complete: its x range (xmin, xmax over all its points, which a finished draft places the chunk by) and
 * ok = 0 when it gave nothing usable */
enum { HW_GEN_EMIT_POINTS = 1, HW_GEN_EMIT_CHUNK = 2 };
struct hw_gen_emit {
	int kind, chunk, nchunks, ok;
	size_t n;
	const float *x, *y;
	const unsigned char *end;
	const int *ch;
	float xmin, xmax;
	float gap;                      /* HW_GEN_EMIT_CHUNK, architecture 2: the model's own space from this word's xmax to the
					 * next word's first point in the same line (NAN: none; the consumer takes the style's) */
};

struct hw_gen_opts {
	int drafts;                     /* how many (at least 1) */
	uint64_t seed;
	int first;                      /* the first draft's number (a draft depends on its own number only) */
	int threads;                    /* 0 or 1: none; the result is the same for any number */
	float bias, adv, pen;           /* < 0: the file's */
	int maxpc;                      /* <= 0: the file's */
	const char *primer;             /* NULL: the file's */
	void (*trace)(void *arg, const struct hw_gen_trace_job *j);
	void *trace_arg;
	/* Streaming (one draft only): the chunks are decoded one after the other in text order and handed out while
	 * they decode, a few points at a time; the draft returned is the same as without. A nonzero return stops
	 * the decoding (hw_gen_draw then fails with "stopped"). */
	int (*stream)(void *arg, const struct hw_gen_emit *e);
	void *stream_arg;
	int group;                      /* chunks decoded together while streaming (a batch costs little more than one chunk); 0: 8
					 * (architecture 2: lines decoded together) */
	int samebias_set;               /* architecture 2: 0 the file's samebias, else `samebias` (a bonus on the attention */
	float samebias;                 /* logits of the drawn letter's own tokens) */
	int line_chars;                 /* architecture 2: characters of a line at most (whole words); 0 the file's, -1 one word a line */
};

/* One draft: a line of ink in the frame of the style (x-heights, y up from the baseline, from
 * x = 0); ch[i] the index (code points of the text) of the character point i belongs to;
 * per[c] the points character c (of the text, a space has none) has. */
struct hw_gen_draft {
	size_t n, nchars;
	float *x, *y;
	unsigned char *end;
	int *ch;
	int *per;
	int ok;                         /* 0: nothing usable came out */
	/* the chunks it was written in (one word each, placed one after the other):
	 * chunk c holds the points cpt[c] .. cpt[c+1] and the text's code points cfirst[c] .. clast[c]  */
	size_t nchunks;
	int *cpt, *cfirst, *clast;
};

void hw_gen_drafts_free(struct hw_gen_draft *d, size_t n);
/* opts->drafts drafts of `text` (UTF-8) in `style`, malloc'd. 0, or -1 with the reason in err
 * (a character the generator can't write, a word that doesn't fit a chunk). */
int hw_gen_draw(const struct hw_gen *g, const struct hw_gen_style *style, const char *text,
		const struct hw_gen_opts *opts, struct hw_gen_draft **out, char *err, size_t errlen);

/* ---- the engine's parts, for the tests and for the checks of a converted model */

/* One decoder job: the characters (ids: classes, 0 none), word starts, the style, and the noise
 * stream; u (steps) and z (steps x 2) replace the stream when given. */
struct hw_gen_job {
	int nc;
	int ids[HW_GEN_MAXNC], spb[HW_GEN_MAXNC + 1];
	float w[HW_GEN_MAXW], dsc[HW_GEN_NDSC];
	uint64_t stream;
	const float *u, *z;
	long nnoise;
};

struct hw_gen_run {
	size_t n;                       /* points */
	float *x, *y;
	unsigned char *end;
	int *k;                         /* the character (index in the job's ids) of each point */
	int steps;
	int job;                        /* its index in the jobs hw_gen_decode was given */
	int done;                       /* the decoder reached the job's last character */
	float *u, *z, *o, *fl;          /* as hw_gen_trace_job, malloc'd */
};

void hw_gen_runs_free(struct hw_gen_run *r, size_t n);
/* Decodes jobs with the sampling parameters in p (bias, adv, pen, maxpc), in lockstep batches
 * of at most HW_GEN_MAXB, on `threads` threads; with `trace` set the runs carry u, z, o and fl. */
struct hw_gen_params {
	float bias, adv, pen;
	int maxpc, trace;
	/* called on the decoding thread 0 after each point of any job; nonzero stops the decode */
	int (*step)(void *arg, const struct hw_gen_run *run);
	void *step_arg;
};
int hw_gen_decode(const struct hw_gen *g, const struct hw_gen_job *jobs, size_t nj, const struct hw_gen_params *p,
		  int threads, struct hw_gen_run **out);
/* The decoder given its inputs at every step (teacher forcing, one job): per step the classes of
 * the character, the one before and the one after, the 9 explicit inputs, the offset (2) and
 * the position inputs (3) the flags read. mdn: T x 6 nmix, flag: T x 2 (logits). */
int hw_gen_teacher(const struct hw_gen *g, const float *w, const float *dsc, const int *cur, const int *prv,
		   const int *nxt, const float *x, const float *off, const float *pos, long T, float *mdn, float *flag);
/* The encoder over one segment: x (T x 4: move, pen, y), the class of each point, the flags of
 * each character's last point; pooled and w (wdim). */
int hw_gen_encode(const struct hw_gen *g, const float *x, const int *cid, const float *re, long T, float *pooled,
		  float *w);

/* generate --stream / --serve (genstream.c): JSON lines as the ink is decoded. 0 done, 1 failed. */
int hw_gen_stream_once(const struct hw_gen *g, const struct hw_gen_style *st, const char *text, const struct hw_gen_opts *o, double xh);
int hw_gen_stream_serve(const struct hw_gen *g, const struct hw_gen_style *st, const struct hw_gen_opts *o, double xh);
/* generate --own (ownink.h): the words of `text` (NULL: serve requests) from runs of the person's own ink where the
 * book covers them, else from the model in the style of the samples ss (worked out on a thread while the first
 * words are written; ns 0: there is none, and such a word is left out). xh: em, 0 the book's. */
struct hw_ownink;
int hw_gen_stream_own(const struct hw_gen *g, struct hw_ownink *ink, const struct hw_sample *ss, size_t ns, const char *text,
		      const struct hw_gen_opts *o, double xh);

/* glassine-handwriting generate ... (gencli.c): argv without the command; 0 done, 1 failed, 2 usage */
int hw_gen_cli(int argc, char **argv);

#endif
