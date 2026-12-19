// SPDX-License-Identifier: GPL-2.0-or-later
// The generator engines' shared kernels (gen.c, gen2.c): matrices with rows padded to 16 floats, the matrix-vector
// product whose summation order does not depend on the batch or the thread, and a spinning barrier. Not an interface.
#ifndef HW_GENMAT_H
#define HW_GENMAT_H

#include <math.h>
#include <sched.h>
#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

typedef float v4f __attribute__((vector_size(16), aligned(4)));
#define LD(p) (*(const v4f *)(p))

static int pad16(int n) { return (n + 15) & ~15; }

/* ------------------------------------------------------------------ matrices */

/* rows x K, each row padded with zeros to ld (a multiple of 16) */
struct mat { int rows, K, ld; float *f; };

static float *zalloc(size_t n)
{
	float *p = calloc(n ? n : 1, sizeof *p);
	return p;
}

static int mat_make(struct mat *m, const float *src, int rows, int K, int src_ld)
{
	m->rows = rows; m->K = K; m->ld = pad16(K);
	m->f = zalloc((size_t)rows * m->ld);
	if (!m->f) return -1;
	for (int r = 0; r < rows; r++) memcpy(m->f + (size_t)r * m->ld, src + (size_t)r * src_ld, (size_t)K * sizeof(float));
	return 0;
}

/* Y[b * ldy + r] (+)= dot(row r, X[b * ldx ..]) for rows r0..r1 and b < B. Row r's dot product is
 * four vector accumulators (the weights' 16-float blocks, their four quarters apiece), added
 * (a0 + a1) + (a2 + a3), then across: the same for every B and every thread. X is padded with zeros. */
static inline __attribute__((always_inline)) void gemv_n(const struct mat *M, int r0, int r1, const float *X, int ldx,
							 float *Y, int ldy, int acc, const int B)
{
	const int ld = M->ld;
	for (int r = r0; r < r1; r++) {
		const float *w = M->f + (size_t)r * ld;
		v4f t[4][B];
		if (B <= 4) {
			_Pragma("GCC unroll 4") for (int u = 0; u < 4; u++)
				_Pragma("GCC unroll 4") for (int b = 0; b < B; b++) t[u][b] = (v4f){ 0, 0, 0, 0 };
			for (int k = 0; k < ld; k += 16) {
				_Pragma("GCC unroll 4") for (int u = 0; u < 4; u++) {
					v4f wv = LD(w + k + 4 * u);
					_Pragma("GCC unroll 4") for (int b = 0; b < B; b++)
						t[u][b] += wv * LD(X + (size_t)b * ldx + k + 4 * u);
				}
			}
		} else {
			_Pragma("GCC unroll 4") for (int u = 0; u < 4; u++) {
				v4f a[B];
				_Pragma("GCC unroll 16") for (int b = 0; b < B; b++) a[b] = (v4f){ 0, 0, 0, 0 };
				for (int k = 4 * u; k < ld; k += 16) {
					v4f wv = LD(w + k);
					_Pragma("GCC unroll 16") for (int b = 0; b < B; b++) a[b] += wv * LD(X + (size_t)b * ldx + k);
				}
				_Pragma("GCC unroll 16") for (int b = 0; b < B; b++) t[u][b] = a[b];
			}
		}
		_Pragma("GCC unroll 16") for (int b = 0; b < B; b++) {
			v4f s = (t[0][b] + t[1][b]) + (t[2][b] + t[3][b]);
			float v = (s[0] + s[1]) + (s[2] + s[3]);
			float *y = Y + (size_t)b * ldy + r;
			*y = acc ? *y + v : v;
		}
	}
}

static void gemv(const struct mat *M, int r0, int r1, const float *X, int ldx, float *Y, int ldy, int acc, int B)
{
	while (B > 0) {
		int g = B >= 16 ? 16 : B >= 12 ? 12 : B >= 8 ? 8 : B >= 6 ? 6 : B >= 4 ? 4 : B;
		switch (g) {
#define C(n) case n: gemv_n(M, r0, r1, X, ldx, Y, ldy, acc, n); break;
		C(1) C(2) C(3) C(4) C(6) C(8) C(12) C(16)
#undef C
		}
		X += (size_t)g * ldx; Y += (size_t)g * ldy; B -= g;
	}
}

static float sigm(float x) { return 1.f / (1.f + expf(-x)); }

struct barrier { atomic_int cnt, sense; int n; };

static void barrier_wait(struct barrier *b, int *ls)
{
	if (b->n <= 1) return;
	*ls = !*ls;
	if (atomic_fetch_add(&b->cnt, 1) == b->n - 1) { atomic_store(&b->cnt, 0); atomic_store(&b->sense, *ls); }
	else {
		int spins = 0;
		while (atomic_load(&b->sense) != *ls) if (++spins > 20000) { sched_yield(); spins = 0; }
	}
}

#endif
