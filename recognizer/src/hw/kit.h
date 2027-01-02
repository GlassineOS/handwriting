// SPDX-License-Identifier: GPL-2.0-or-later
// Kits (spec 010, docs/recognizer.md "Generated lines (kits)"): lines of ink the generator wrote in
// the person's style, kept apart from their samples for one base model's adaptation.
#ifndef HW_KIT_H
#define HW_KIT_H

#include <stddef.h>
#include <stdint.h>

#define HW_KIT_CAP 5                    /* generated lines per real sample at most (FR-009) */
#define HW_KIT_MIN_SAMPLES 20           /* real samples generation needs (FR-003) */
#define HW_KIT_MAX_STYLE 40             /* real samples a kit's style is worked out from, at most */
#define HW_KIT_MINUTES 90               /* device time a day (FR-002) */
#define HW_KIT_MIB 200                  /* space (FR-002) */

/* ---- the generator package (spec 007 FR-002): generator.ghg, generator.ghq and its terms */

/* the directory the generator is looked up in: $GLASSINE_HANDWRITING_GENERATOR, else
 * $XDG_DATA_HOME/glassine/handwriting-generator when it holds generator.ghg, else
 * /usr/share/glassine/handwriting-generator */
void hw_kit_generator_dir(char *out, size_t n);

struct hw_sample;
/* The person's own style ink for `lang`, the kit's choice of samples (generate --own): 0 with *ss, *nss (free
 * each with hw_sample_free, then the array), or 1 with the reason in why (few-samples, error). */
int hw_kit_style_ink(const char *lang, struct hw_sample **ss, size_t *nss, char *why, size_t n);

/* All the samples the person's own ink may be put together from for `lang` (ownink.h, spec 007 FR-039), one at a
 * time: take(arg, sample), nonzero to stop. 0, or -1. */
int hw_kit_own_ink(const char *lang, int threads, int (*take)(void *arg, const struct hw_sample *s), void *arg);

/* ---- what the kit page shows */

struct hw_kit_status {
	int generator;          /* 1 usable (loads), 2 usable by generate --own only (architecture 2: no kit lines),
	                         * 0 not installed, -1 installed but unusable */
	char generator_id[17];  /* its hash, "" when none */
	int enabled;            /* the switch (setting `generation`, on by default) */
	int learning;           /* learning is on (spec 001 FR-010) */
	int base;               /* a base model reads the language */
	long real, need;        /* real samples a style can be worked out from, and the minimum */
	long train, target;     /* real samples adaptation learns from; the kit's size at most HW_KIT_CAP per */
	long lines;             /* this kit's lines (made with the base model in use) */
	long long bytes;        /* this kit's space */
	long long bytes_all;    /* the space of all kits */
	long long last;         /* when a line was last made (0: never) */
	long rejected;          /* pieces not kept */
	long secs_today, secs_limit;
	long long bytes_limit;
	char stop[24];          /* why the last run ended, "" none */
	long long stop_time;
};

/* The status of the language's kit (the base model's: a layer's is its base's). 0, -1 on an error. */
int hw_kit_status(const char *lang, struct hw_kit_status *s);
/* limits and switch from handwriting.conf */
int hw_kit_enabled(void);
long hw_kit_minutes(void);
long hw_kit_mib(void);
/* the setting `generation_read`: 1 when a kit run reads every chunk and keeps none read too far from its text (off by default) */
int hw_kit_reading(void);

/* ---- lines */

struct hw_kit_line {
	char id[17], lang[36];
	long bytes;
	long long time;
	char *text;
	char *style;            /* the style record's id: the samples the line was written from */
};
struct hw_kit_list { struct hw_kit_line *l; size_t n; };
/* The lines of the language's kit (the base model's), in the order made; all kits when lang is NULL.
 * Lines of another base model are listed too (they are removed by the next run). 0, or -1. */
int hw_kit_list(const char *lang, struct hw_kit_list *out);
void hw_kit_list_free(struct hw_kit_list *l);
/* one line's JSON (sample format with provenance), malloc'd; NULL none */
char *hw_kit_line(const char *id);
/* removes one line (1), none such (0), an error (-1); all (lang NULL: every kit) returns the
 * number removed. Nothing but the kit is touched. */
int hw_kit_remove(const char *id);
long hw_kit_remove_all(const char *lang);

/* The JSON lines of the kit for an adaptation of base model `base` (its hash): at most max, in
 * the order made; a kit made with another base model gives none. 0, -1 on an error. malloc'd. */
int hw_kit_read(const char *lang, uint64_t base, size_t max, char ***json, size_t *n);

/* ---- following the samples (FR-012), called by the store with its lock held */

/* every kit goes (all samples erased) */
void hw_kit_erase_locked(void);
/* lines written from any of these samples go (ids of 16 hex digits) */
void hw_kit_drop_locked(const char (*ids)[17], size_t n);

/* ---- the run */

struct hw_kit_opts {
	const char *lang;
	int force;              /* skip the charging and idle checks (tests) */
	int requested;          /* the person asked in a client: charging is enough, idle isn't needed */
	int progress;           /* tab-separated progress lines on stdout */
	long max_lines;         /* stop after this many lines (0: none) */
};
/* Writes lines for the language's kit until its target, a limit, the charger is unplugged, the
 * person writes (hw_kit_pause) or SIGTERM. Returns 0 ended (the reason is in the status),
 * 2 nothing to do or not now, -1 an error (reason on stderr). */
int hw_kit_run(const struct hw_kit_opts *o);
/* the pid of a kit run that is going (kit.run names a live glassine-handwriting process), 0 none; a stale pid is none */
long hw_kit_running(void);
/* asks a running kit run to stop (the person is writing); 1 when one was running */
int hw_kit_pause(void);

/* ---- spec 010 SC-003: the spot rate of the first answers of "Which one did you write?" */

struct hw_kit_spot { long first, own, imitation, cant; double rate; };
/* from answers.jsonl (docs/samples.md): the first answer to each pair, the first `limit` of them */
int hw_kit_spot(const char *path, const char *set, long limit, struct hw_kit_spot *out);

#endif
