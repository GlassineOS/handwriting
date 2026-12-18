// SPDX-License-Identifier: GPL-2.0-or-later
// The person's adaptation (spec FR-009): a small head trained on their samples on top of
// the frozen base encoder; checked on held-back samples and kept only when it does better.
#ifndef HW_ADAPT_H
#define HW_ADAPT_H

#include <stdint.h>
#include "model.h"

#define HW_GHA_MAGIC "GHWA"
#define HW_GHA_VERSION 1

struct hw_adapt_info {
	uint64_t base;          /* hash of the base model it was trained on */
	uint32_t rank, ntrain, nheld;
	float cer, cer_before;  /* on the held-back samples: this head, the one it replaced */
	int64_t time;
	float temp;             /* its calibration, fitted on the held-back samples (calib.h); 0: none */
};

/* 0 ok; -1 unreadable, or made for another base model */
int hw_adapt_load(const char *path, const struct hw_model *m, struct hw_head *h, struct hw_adapt_info *info);
int hw_adapt_info(const char *path, struct hw_adapt_info *info);
/* the file's bytes, malloc'd */
char *hw_adapt_serialize(const struct hw_head *h, const struct hw_adapt_info *info, size_t *len);

struct hw_adapt_opts {
	const char *lang;
	int force;              /* skip the idle and charging checks, and run even when nothing changed */
	int min_train, min_held;
	int epochs, rank, batch;
	float lr;
	int verbose;
	int requested;          /* the person asked in a client: charging is enough, idle isn't needed */
	int progress;           /* tab-separated progress lines on stdout (docs/recognizer.md) */
	int nokit;              /* learn from the real samples alone (spec 010: the kit's generated lines are left out) */
	int measure;            /* spec 010 SC-001: print the held-back error with and without the kit, write nothing */
};

/* one sample in five (by its id) is held back: never learned from, the adaptation's check.
 * The kit keeps its style and its texts away from them too. */
int hw_held_back(const char *id);

/* Which head a run keeps, by the character error on the held-back real samples: `inuse` the head
 * in use, `real` a head from the real samples alone, `kit` one from the real samples and the
 * generated lines (have_kit 0: there are none, `real` is not trained and `kit` is the only
 * candidate). With generated lines, that head is kept only when it is lower than the real-only
 * one; either kept must be lower than the head in use. */
enum { HW_ADAPT_NONE, HW_ADAPT_REAL, HW_ADAPT_KIT };
int hw_adapt_choose(double inuse, double real, double kit, int have_kit);

/* The keep rule (spec 001 FR-009): the held-back samples judged in parts: text (samples of more
 * than one character), the text of each language, and single characters. A head's result on them: */
#define HW_PARTS_LANGS 8
struct hw_adapt_parts {
	size_t tchars, terr;            /* text: characters, errors */
	size_t lchars, lerr;            /* single characters: samples, errors */
	int nlang;
	char lang[HW_PARTS_LANGS][36];
	size_t lc[HW_PARTS_LANGS], le[HW_PARTS_LANGS];       /* text characters and errors per language */
};
/* margins in character error (fractions), and the held-back counts below which a part is not
 * judged on its own */
#define HW_KEEP_TEXT 0.002
#define HW_KEEP_LANG 0.004      /* a language's margin is at least this, else one standard error of its rate */
#define HW_ADAPT_BLEND 0.5      /* the kept head: this share retrained, the rest the head in use */
#define HW_KEEP_LONE 0.015
#define HW_KEEP_MIN_LONE 40
#define HW_KEEP_MIN_TEXT 500
#define HW_KEEP_MIN_LANG 200
/* Whether `cand` is kept. `use` is the head in use, `best` the best one kept before (NULL: none), all
 * measured on the same held-back samples; `why` (may be NULL) gets "plain" or "rule" followed by what decided:
 * "ok", "no-gain", "text", "lone" or "lang:XX" (a static string). */
int hw_adapt_keep(const struct hw_adapt_parts *cand, const struct hw_adapt_parts *use,
		  const struct hw_adapt_parts *best, const char **why);

/* An adaptation belongs to a base model, so to the language that has it: for a language reading
 * with another's base model (a layer) that language. hw_lang_base (recog.h); -1 when no base
 * model reads lang. */
int hw_adapt_lang(const char *lang, char *out, size_t n);

/* What a run would use, without running: samples of the language to learn from and held
 * back, and how many came since the last run. 0, or -1 when the store can't be read. */
int hw_adapt_plan(const char *lang, long *train, long *held, long *fresh);

/* Runs one adaptation for opts->lang. Returns 1 kept (better), 0 not kept, 2 nothing to
 * do (too few samples, nothing new, not idle or not charging), -1 error. A line saying
 * what happened goes to stdout when verbose. */
int hw_adapt_run(const struct hw_adapt_opts *o);

/* Whether the device is charging (a mains or USB supply online, or a battery charging or
 * full; no battery at all counts as mains). $GLASSINE_HANDWRITING_SYSFS replaces
 * /sys/class/power_supply (tests). */
int hw_charging(void);
/* Whether the system is idle enough (1-minute load average below 1). */
int hw_idle(void);

#endif
