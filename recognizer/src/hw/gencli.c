// SPDX-License-Identifier: GPL-2.0-or-later
// glassine-handwriting generate: drafts of a text in a person's style as sample lines (docs/generator.md)
#include <errno.h>
#include <json-c/json.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include "gen.h"
#include "gen_int.h"
#include "genal.h"
#include "genq.h"
#include "genread.h"
#include "kit.h"
#include "model.h"
#include "ownink.h"
#include "recog.h"
#include "store.h"

static double now_s(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return (double)t.tv_sec + (double)t.tv_nsec * 1e-9;
}

static void usage(void)
{
	fputs("usage: glassine-handwriting generate --model DIR|FILE --style REFS.jsonl --text TEXT\n"
	      "           [--drafts N] [--seed S] [--first N] [--threads N] [--lang LANG] [--xh EM] [--baseline EM]\n"
	      "           [--bias B] [--adv P] [--pen P] [--stats FILE]\n"
	      "           [--align arc|local] [--recognizer FILE] [--reject-misread [CUT]] [--drop-rejected] [--score-cut X] [--steady PULL] [--raw] [--trace FILE] [--qtrace FILE] [--bench [--reps N]]\n"
	      "           [--group N] [--samebias S] [--line-chars N]   (architecture 2: always raw; N -1: one word a line)\n"
	      "       glassine-handwriting generate [--model DIR|FILE] --own [--lang LANG] (--stream --text TEXT | --serve) [--ink own|model] [--group N] [--threads N] [--seed S]\n", stderr);
}

static int own_add(void *arg, const struct hw_sample *s) { return hw_ownink_add(arg, s) < 0; }

/* the person's own ink, NULL when there is too little of it (or it can't be read): the model writes everything */
static struct hw_ownink *own_book(const char *lang, int threads)
{
	struct hw_ownink *b = hw_ownink_new();
	if (b && !hw_kit_own_ink(lang, threads, own_add, b) && hw_ownink_samples(b) >= HW_OWNINK_MIN && !hw_ownink_finish(b)) return b;
	hw_ownink_free(b);
	return NULL;
}

/* the draft as a sample line (docs/samples.md): em units, the model's unit the x-height xh em, the baseline `base` em down */
char *hw_gen_draft_line(const struct hw_gen_draft *d, const char *text, const char *lang, double xh, double base,
			const struct hw_gen *g, int number, unsigned long long seed, const struct hw_genq_report *q, int drafts)
{
	struct hw_sample s;
	memset(&s, 0, sizeof s);
	s.text = strdup(text);
	snprintf(s.lang, sizeof s.lang, "%s", lang);
	snprintf(s.source, sizeof s.source, "synthetic");
	snprintf(s.spans_source, sizeof s.spans_source, "exact");
	snprintf(s.units.xy, sizeof s.units.xy, "em");
	size_t nst = 0;
	for (size_t i = 0; i < d->n; i++) nst += d->end[i];
	if (d->n && !d->end[d->n - 1]) nst++;
	s.strokes = calloc(nst + 1, sizeof *s.strokes);
	s.nspans = d->nchars;
	s.spans = calloc(d->nchars + 1, sizeof *s.spans);
	int *cnt = calloc(d->nchars + 1, sizeof *cnt);
	for (size_t c = 0; c < d->nchars; c++) s.spans[c] = malloc((nst + 1) * sizeof **s.spans);
	s.nstrokes = nst;
	size_t si = 0;
	double t = 0;
	int fresh = 1;
	for (size_t i = 0; i < d->n; i++) {
		if (fresh && si) t += 0.11;
		fresh = 0;
		hw_ink_add(&s.strokes[si], (double)d->x[i] * xh, base - (double)d->y[i] * xh, t, NAN);
		t += 1.0 / 200;
		int c = d->ch[i];
		if (!cnt[c] || s.spans[c][cnt[c] - 1] != (int)si) s.spans[c][cnt[c]++] = (int)si;
		if (d->end[i]) { si++; fresh = 1; }
	}
	for (size_t c = 0; c < d->nchars; c++) s.spans[c][cnt[c]] = -1;
	char *line = hw_sample_format(&s);
	json_object *o = json_tokener_parse(line);
	free(line);
	json_object *pv = json_object_new_object(), *gen = json_object_new_object();
	char hash[24];
	snprintf(hash, sizeof hash, "%016llx", (unsigned long long)hw_gen_hash(g));
	json_object_object_add(gen, "model", json_object_new_string(hash));
	json_object_object_add(gen, "draft", json_object_new_int(number));
	json_object_object_add(gen, "seed", json_object_new_int64((int64_t)seed));
	if (q) {
		json_object *qo = json_object_new_object();
		json_object_object_add(gen, "drafts", json_object_new_int(drafts));
		json_object_object_add(qo, "chunks", json_object_new_int(q->chunks));
		json_object_object_add(qo, "rejected", json_object_new_int(q->rejected));
		json_object_object_add(qo, "all_rejected", json_object_new_int(q->all_rejected));
		if (hw_genread_on()) {
			json_object_object_add(qo, "rej_read", json_object_new_int(q->rej_read));
			json_object_object_add(qo, "read_chunks", json_object_new_int(q->read_chunks));
		}
		json_object_object_add(qo, "off_first", json_object_new_int(q->off_first));
		json_object_object_add(qo, "dots", json_object_new_int(q->dots));
		if (q->um_marks) json_object_object_add(qo, "um_marks", json_object_new_int(q->um_marks));
		json_object_object_add(gen, "quality", qo);
	}
	json_object_object_add(pv, "generator", gen);
	json_object_object_add(o, "provenance", pv);
	char *r = strdup(json_object_to_json_string_ext(o, JSON_C_TO_STRING_PLAIN | JSON_C_TO_STRING_NOSLASHESCAPE));
	json_object_put(o);
	hw_sample_free(&s);
	free(cnt);
	return r;
}

static void print_floats(FILE *f, const float *v, size_t n)
{
	fputc('[', f);
	for (size_t i = 0; i < n; i++) fprintf(f, "%s%.9g", i ? "," : "", v[i]);
	fputc(']', f);
}

struct tr { FILE *f; };

static void trace_job(void *arg, const struct hw_gen_trace_job *j)
{
	FILE *f = ((struct tr *)arg)->f;
	fprintf(f, "{\"draft\":%d,\"chunk\":%d,\"nc\":%d,\"steps\":%d,\"ids\":[", j->draft, j->chunk, j->nc, j->steps);
	for (int i = 0; i < j->nc; i++) fprintf(f, "%s%d", i ? "," : "", j->ids[i]);
	fputs("],\"spb\":[", f);
	for (int i = 0; i <= j->nc; i++) fprintf(f, "%s%d", i ? "," : "", j->spb[i]);
	fputs("],\"u\":", f);
	print_floats(f, j->u, (size_t)j->steps);
	fputs(",\"z\":", f);
	print_floats(f, j->z, (size_t)j->steps * 2);
	if (j->pl) {
		/* architecture 2: the plan, the outputs, the points */
		fputs(",\"pl\":", f);
		print_floats(f, j->pl, (size_t)j->nc);
		fputs(",\"plift\":", f);
		print_floats(f, j->plift, (size_t)j->nc);
		fputs(",\"pin\":", f);
		print_floats(f, j->pin, (size_t)j->nc * (size_t)j->kin);
		fputs(",\"o\":", f);
		print_floats(f, j->o, (size_t)j->steps * 6 * (size_t)j->nmix);
		fputs(",\"x\":", f);
		print_floats(f, j->x, (size_t)j->steps);
		fputs(",\"y\":", f);
		print_floats(f, j->y, (size_t)j->steps);
		fputs(",\"end\":[", f);
		for (int i = 0; i < j->steps; i++) fprintf(f, "%s%d", i ? "," : "", j->end[i]);
		fputs("],\"tok\":[", f);
		for (int i = 0; i < j->steps; i++) fprintf(f, "%s%d", i ? "," : "", j->tok[i]);
		fputc(']', f);
	}
	fputs("}\n", f);
}

static char *model_path(const char *m)
{
	struct stat st;
	char *p = malloc(strlen(m) + 20);
	if (!p) return NULL;
	if (!stat(m, &st) && S_ISDIR(st.st_mode)) sprintf(p, "%s/generator.ghg", m);
	else strcpy(p, m);
	return p;
}

int hw_gen_cli(int argc, char **argv)
{
	const char *model = NULL, *refs = NULL, *text = NULL, *lang = "en", *tracef = NULL, *qtracef = NULL, *statsf = NULL;
	int raw = 0, drafts_set = 0, stream = 0, serve = 0, own = 0, group = 0;
	struct hw_gen_opts o = { 1, 0, 0, 1, -1, -1, -1, 0, NULL, NULL, NULL, NULL, NULL, 0, 0, 0, 0 };
	double xh = 0, base = 1.0;      /* xh 0: the writer's own, measured on the reference ink */
	int bench = 0, reps = 3;
	const char *recf = NULL;
	const char *inkarg = NULL;      /* --own: whose ink, "own" (the default) or "model" */
	int alm = -1;                   /* letter labels: -1 the default */
	int misread = 0;
	double rcut = 0, scut = -1, steady = -1;
	int drop_rej = 0;
	for (int i = 0; i < argc; i++) {
		const char *a = argv[i], *v = i + 1 < argc ? argv[i + 1] : NULL;
		if (!strcmp(a, "--model") && v) model = argv[++i];
		else if (!strcmp(a, "--style") && v) refs = argv[++i];
		else if (!strcmp(a, "--text") && v) text = argv[++i];
		else if (!strcmp(a, "--lang") && v) lang = argv[++i];
		else if (!strcmp(a, "--drafts") && v) { o.drafts = atoi(argv[++i]); drafts_set = 1; }
		else if (!strcmp(a, "--stats") && v) statsf = argv[++i];
		else if (!strcmp(a, "--qtrace") && v) qtracef = argv[++i];
		else if (!strcmp(a, "--raw")) raw = 1;
		else if (!strcmp(a, "--stream")) stream = 1;
		else if (!strcmp(a, "--serve")) serve = 1;
		else if (!strcmp(a, "--own")) own = 1;
		else if (!strcmp(a, "--ink") && v) inkarg = argv[++i];
		else if (!strcmp(a, "--group") && v) group = atoi(argv[++i]);
		else if (!strcmp(a, "--samebias") && v) { o.samebias = (float)atof(argv[++i]); o.samebias_set = 1; }
		else if (!strcmp(a, "--line-chars") && v) o.line_chars = atoi(argv[++i]);
		else if (!strcmp(a, "--seed") && v) o.seed = strtoull(argv[++i], NULL, 10);
		else if (!strcmp(a, "--first") && v) o.first = atoi(argv[++i]);
		else if (!strcmp(a, "--threads") && v) o.threads = atoi(argv[++i]);
		else if (!strcmp(a, "--xh") && v) xh = atof(argv[++i]);
		else if (!strcmp(a, "--baseline") && v) base = atof(argv[++i]);
		else if (!strcmp(a, "--bias") && v) o.bias = (float)atof(argv[++i]);
		else if (!strcmp(a, "--adv") && v) o.adv = (float)atof(argv[++i]);
		else if (!strcmp(a, "--pen") && v) o.pen = (float)atof(argv[++i]);
		else if (!strcmp(a, "--trace") && v) tracef = argv[++i];
		else if (!strcmp(a, "--reps") && v) reps = atoi(argv[++i]);
		else if (!strcmp(a, "--bench")) bench = 1;
		else if (!strcmp(a, "--recognizer") && v) recf = argv[++i];
		else if (!strcmp(a, "--reject-misread")) { misread = 1; if (v && (v[0] == '.' || (v[0] >= '0' && v[0] <= '9'))) rcut = atof(argv[++i]); }
		else if (!strcmp(a, "--drop-rejected")) drop_rej = 1;
		else if (!strcmp(a, "--score-cut") && v) scut = atof(argv[++i]);
		else if (!strcmp(a, "--steady") && v) steady = atof(argv[++i]);
		else if (!strcmp(a, "--align") && v) {
			v = argv[++i];
			alm = !strcmp(v, "arc") ? HW_GEN_ALIGN_ARC : !strcmp(v, "local") ? HW_GEN_ALIGN_LOCAL : -2;
			if (alm == -2) { usage(); return 2; }
		}
		else { usage(); return 2; }
	}
	if (stream || serve) raw = 1;
	char gdir[4200];
	if (own && !model) { hw_kit_generator_dir(gdir, sizeof gdir); model = gdir; }
	if (!raw && !drafts_set) o.drafts = HW_GENQ_DRAFTS;
	if (!model || (!refs && !own) || (refs && own) || (!text && !serve) || (stream && serve) || ((stream || serve) && (bench || o.drafts != 1)) ||
	    (own && !(stream || serve)) || (inkarg && (!own || (strcmp(inkarg, "own") && strcmp(inkarg, "model")))) || o.drafts < 1 || o.drafts > 4096 || o.first < 0 || xh < 0 || reps < 1 || strlen(lang) > 30) {
		usage();
		return 2;
	}
	char err[256];
	if (recf || alm >= 0) {
		if (hw_gen_align_use(recf, alm >= 0 ? alm : HW_GEN_ALIGN_LOCAL, err, sizeof err)) {
			fprintf(stderr, "glassine-handwriting: %s: %s\n", recf, err);
			return 1;
		}
	}
	if (drop_rej || scut >= 0 || steady >= 0) {
		struct hw_genq_policy pol;
		hw_genq_policy_get(&pol);
		if (drop_rej) pol.keep_rejected = 0;
		if (scut >= 0) pol.score_cut = scut;
		if (steady >= 0) pol.steady = steady > 1 ? 1 : steady;
		hw_genq_policy_set(&pol);
	}
	if (misread && hw_genread_use(recf, lang, rcut, err, sizeof err)) {
		fprintf(stderr, "glassine-handwriting: reading: %s\n", err);
		return 1;
	}
	char *mp = model_path(model);
	struct hw_gen *g = NULL;
	if (!mp || hw_gen_load(&g, mp, err, sizeof err)) {
		fprintf(stderr, "glassine-handwriting: %s: %s\n", mp ? mp : model, mp ? err : "out of memory");
		free(mp);
		return 1;
	}
	free(mp);
	struct hw_gen_style st;
	memset(&st, 0, sizeof st);
	if (hw_gen2_of(g)) {
		/* architecture 2 writes the model's own draft: none of the quality steps */
		if (recf || alm >= 0 || misread || drop_rej || scut >= 0 || steady >= 0 || qtracef || statsf) {
			fputs("glassine-handwriting: a generator of architecture 2 has no quality steps (it writes raw drafts)\n", stderr);
			hw_gen_free(g);
			return 2;
		}
		raw = 1;
		if (!drafts_set) o.drafts = 1;
		hw_gen_set_style_threads(o.threads);
	}
	o.group = group;
	FILE *f = NULL;
	struct hw_sample *ss = NULL;
	size_t ns = 0, cap = 0, lineno = 0;
	char *line = NULL;
	size_t lcap = 0;
	int rc = 1;
	/* a language nothing here reads: the person's hand as the English model knows it (the app asks the same way) */
	char readby[36];
	if (own && hw_lang_base(lang, readby, sizeof readby) && hw_lang_get("en")) lang = "en";
	if (own && !(inkarg && !strcmp(inkarg, "model"))) {
		/* their own writing put together, the model for the words it doesn't cover (FR-039); display only */
		struct hw_ownink *book = own_book(lang, o.threads);
		if (book) {
			char why[64];
			if (hw_kit_style_ink(lang, &ss, &ns, why, sizeof why)) fprintf(stderr, "glassine-handwriting: the style: %s\n", why);
			o.drafts = 1;
			o.group = group;
			rc = hw_gen_stream_own(g, book, ss, ns, serve ? NULL : text, &o, xh);
			hw_ownink_free(book);
			goto out;
		}
	}
	if (own) {
		/* the person's own samples, as the kit chooses them (the app's Generator option): never written anywhere */
		char why[64];
		if (hw_kit_style_ink(lang, &ss, &ns, why, sizeof why)) {
			if (serve || stream) printf("{\"t\":\"error\",\"id\":\"0\",\"why\":\"%s\"}\n", why);
			fprintf(stderr, "glassine-handwriting: the style: %s\n", why);
			hw_gen_free(g);
			return 1;
		}
		goto have;
	}
	f = strcmp(refs, "-") ? fopen(refs, "re") : stdin;
	if (!f) { fprintf(stderr, "glassine-handwriting: %s: %s\n", refs, strerror(errno)); hw_gen_free(g); return 1; }
	while (getline(&line, &lcap, f) > 0) {
		lineno++;
		if (!line[strspn(line, " \t\r\n")]) continue;
		if (ns == cap) {
			cap = cap ? cap * 2 : 16;
			ss = realloc(ss, cap * sizeof *ss);
			if (!ss) { fputs("glassine-handwriting: out of memory\n", stderr); goto out; }
		}
		if (hw_json_generated(line)) {
			fprintf(stderr, "glassine-handwriting: %s:%zu: generated ink is never a style (spec 010 FR-010)\n", refs, lineno);
			goto out;
		}
		if (hw_sample_parse(line, &ss[ns], err, sizeof err)) {
			fprintf(stderr, "glassine-handwriting: %s:%zu: %s\n", refs, lineno, err);
			goto out;
		}
		ns++;
	}
	if (f != stdin) fclose(f);
	f = NULL;
have:;
	double t0 = now_s();
	if (hw_gen_style(g, ss, ns, &st, err, sizeof err)) {
		/* a stream says so too: the consumer reads only its output */
		if (stream || serve) {
			printf("{\"t\":\"error\",\"id\":\"0\",\"why\":\"style: ");
			for (const char *p = err; *p; p++) putchar(*p == '"' || *p == '\\' || (unsigned char)*p < 32 ? ' ' : *p);
			printf("\"}\n");
			fflush(stdout);
		}
		fprintf(stderr, "glassine-handwriting: style: %s\n", err);
		goto out;
	}
	double t_style = now_s() - t0;
	if (stream || serve) {
		o.drafts = 1;
		o.group = group;
		rc = stream ? hw_gen_stream_once(g, &st, text, &o, xh) : hw_gen_stream_serve(g, &st, &o, xh);
		goto out;
	}
	struct tr tr = { NULL };
	if (tracef) {
		tr.f = fopen(tracef, "we");
		if (!tr.f) { fprintf(stderr, "glassine-handwriting: %s: %s\n", tracef, strerror(errno)); goto out; }
		if (hw_gen2_of(g)) hw_gen2_trace_style(g, &st, tr.f);
		else {
			fputs("{\"style\":{\"w\":", tr.f);
			print_floats(tr.f, st.w, hw_gen_cfg(g)->wdim);
			fputs(",\"dsc\":", tr.f);
			print_floats(tr.f, st.dsc, HW_GEN_NDSC);
			fprintf(tr.f, ",\"xh\":%.9g,\"nchunks\":%u,\"npoints\":%u}}\n", st.xh, st.nchunks, st.npoints);
		}
		o.trace = trace_job;
		o.trace_arg = &tr;
	}
	if (!raw) {
		/* the quality steps (docs/generator.md): drafts, the broken ones rejected, the best chosen, dots, spacing; one line */
		char *sp = NULL;
		if (!statsf) {
			sp = malloc(strlen(model) + 24);
			if (sp) {
				struct stat sb;
				size_t ml = strlen(model);
				if (!stat(model, &sb) && S_ISDIR(sb.st_mode)) sprintf(sp, "%s/generator.ghq", model);
				else if (ml > 4 && !strcmp(model + ml - 4, ".ghg")) { memcpy(sp, model, ml - 1); strcpy(sp + ml - 1, "q"); }
				else sprintf(sp, "%s.ghq", model);
				statsf = sp;
			}
		}
		struct hw_genq_pool *pool = NULL;
		struct hw_genq_ref *ref = NULL;
		struct hw_gen_draft fin;
		struct hw_genq_report rep;
		memset(&fin, 0, sizeof fin);
		FILE *qt = NULL;
		if (!statsf || hw_genq_pool_load(&pool, statsf, err, sizeof err)) {
			fprintf(stderr, "glassine-handwriting: statistics of real handwriting: %s (--raw writes drafts without the quality steps)\n", statsf ? err : "out of memory");
			free(sp);
			goto out;
		}
		free(sp);
		t0 = now_s();
		if (hw_genq_ref_build(g, pool, ss, ns, &ref, err, sizeof err)) { fprintf(stderr, "glassine-handwriting: letters: %s\n", err); hw_genq_pool_free(pool); goto out; }
		double t_ref = now_s() - t0;
		if (qtracef && !(qt = fopen(qtracef, "we"))) { fprintf(stderr, "glassine-handwriting: %s: %s\n", qtracef, strerror(errno)); hw_genq_ref_free(ref); hw_genq_pool_free(pool); goto out; }
		double best = 0;
		for (int r = 0; r < (bench ? reps : 1); r++) {
			free(fin.x); free(fin.y); free(fin.end); free(fin.ch); free(fin.per);
			t0 = now_s();
			int wr = hw_genq_write(g, &st, ref, pool, text, &o, &fin, &rep, r ? NULL : qt, err, sizeof err);
			if (wr) {
				fprintf(stderr, "glassine-handwriting: %s\n", err);
				hw_genq_ref_free(ref); hw_genq_pool_free(pool); if (qt) fclose(qt);
				if (wr > 0) rc = 3;     /* not kept (FR-004, FR-005): no line, and not a failure */
				goto out;
			}
			double t = now_s() - t0;
			if (!r || t < best) best = t;
		}
		if (qt) fclose(qt);
		if (bench) {
			printf("bench\tstyle_ms\t%.1f\tletters_ms\t%.1f\tchunks\t%d\tdrafts\t%d\tthreads\t%d\tbest_ms\t%.1f\tdraw_ms\t%.1f\tselect_ms\t%.1f\tread_ms\t%.1f\tread_chunks\t%d\n", t_style * 1e3, t_ref * 1e3,
			       rep.chunks, rep.drafts, o.threads < 1 ? 1 : o.threads, best * 1e3, rep.draw_ms, rep.select_ms, rep.read_ms, rep.read_chunks);
		} else {
			char *l = hw_gen_draft_line(&fin, text, lang, xh > 0 ? xh : st.xh, base, g, 0, (unsigned long long)o.seed, &rep, o.drafts);
			puts(l);
			free(l);
		}
		free(fin.x); free(fin.y); free(fin.end); free(fin.ch); free(fin.per);
		hw_genq_ref_free(ref); hw_genq_pool_free(pool);
		rc = 0;
		goto out;
	}
	struct hw_gen_draft *dr = NULL;
	double t_draw = 0;
	size_t pts = 0;
	for (int r = 0; r < (bench ? reps : 1); r++) {
		hw_gen_drafts_free(dr, (size_t)o.drafts);
		dr = NULL;
		t0 = now_s();
		if (hw_gen_draw(g, &st, text, &o, &dr, err, sizeof err)) { fprintf(stderr, "glassine-handwriting: %s\n", err); goto out; }
		double t = now_s() - t0;
		if (!r || t < t_draw) t_draw = t;
	}
	for (int i = 0; i < o.drafts; i++) pts += dr[i].n;
	if (bench) {
		printf("bench\tstyle_ms\t%.1f\tchunks\t%u\tref_points\t%u\n", t_style * 1e3, st.nchunks, st.npoints);
		printf("bench\tdrafts\t%d\tthreads\t%d\tbest_ms\t%.1f\tpoints\t%zu\n", o.drafts, o.threads < 1 ? 1 : o.threads, t_draw * 1e3, pts);
		rc = 0;
	} else {
		int made = 0;
		for (int i = 0; i < o.drafts; i++) {
			if (!dr[i].ok) { fprintf(stderr, "glassine-handwriting: draft %d: nothing usable came out\n", o.first + i); continue; }
			char *l = hw_gen_draft_line(&dr[i], text, lang, xh > 0 ? xh : st.xh, base, g, o.first + i, (unsigned long long)o.seed, NULL, 0);
			puts(l);
			free(l);
			made++;
		}
		rc = made ? 0 : 1;
	}
	hw_gen_drafts_free(dr, (size_t)o.drafts);
	if (tr.f) fclose(tr.f);
out:
	hw_gen_style_free(&st);
	if (f && f != stdin) fclose(f);
	free(line);
	for (size_t i = 0; i < ns; i++) hw_sample_free(&ss[i]);
	free(ss);
	hw_gen_free(g);
	return rc;
}
