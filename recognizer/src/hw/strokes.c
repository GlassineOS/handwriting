// SPDX-License-Identifier: GPL-2.0-or-later
// The strokes of a sample line, read straight from its text (nearly all of a line's bytes):
// no JSON tree. It takes only what it reads exactly as json-c and strtod would, and says no
// to everything else, which sample.c then reads with json-c as a whole: comments, single
// quotes, escaped or repeated keys, numbers that aren't plain JSON or that it can't round
// for certain, and every error. So json-c stays the authority on what is accepted, and no
// error text is made here. With NEON (AArch64; armv7 built for it) long digit runs are read 16
// at a time; -DHW_NO_NEON keeps to the plain code, which gives the same numbers.
#include <float.h>
#include <math.h>
#include <stdlib.h>
#include <string.h>
#include "strokes.h"

#if defined(__ARM_NEON) && !defined(HW_NO_NEON) && __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
#include <arm_neon.h>
#define HW_NEON_DIGITS 1
#endif

/* ---------------------------------------------------------------- numbers */

static const uint64_t ipow10[17] = {
	1ULL, 10ULL, 100ULL, 1000ULL, 10000ULL, 100000ULL, 1000000ULL, 10000000ULL, 100000000ULL, 1000000000ULL,
	10000000000ULL, 100000000000ULL, 1000000000000ULL, 10000000000000ULL, 100000000000000ULL,
	1000000000000000ULL, 10000000000000000ULL
};

/* the powers of ten a double holds exactly */
static const double dpow10[23] = {
	1e0, 1e1, 1e2, 1e3, 1e4, 1e5, 1e6, 1e7, 1e8, 1e9, 1e10, 1e11, 1e12, 1e13, 1e14, 1e15, 1e16, 1e17,
	1e18, 1e19, 1e20, 1e21, 1e22
};

/* 10^-40 to 10^40: the top 128 bits of each, rounded down { high, low } */
#define POW_MIN -40
#define POW_MAX 40
static const uint64_t pow128[POW_MAX - POW_MIN + 1][2] = {
	{ 0x8b61313bbabce2c6ULL, 0x2323ac4b3b3da015ULL },    /* 1e-40 */
	{ 0xae397d8aa96c1b77ULL, 0xabec975e0a0d081aULL },    /* 1e-39 */
	{ 0xd9c7dced53c72255ULL, 0x96e7bd358c904a21ULL },    /* 1e-38 */
	{ 0x881cea14545c7575ULL, 0x7e50d64177da2e54ULL },    /* 1e-37 */
	{ 0xaa242499697392d2ULL, 0xdde50bd1d5d0b9e9ULL },    /* 1e-36 */
	{ 0xd4ad2dbfc3d07787ULL, 0x955e4ec64b44e864ULL },    /* 1e-35 */
	{ 0x84ec3c97da624ab4ULL, 0xbd5af13bef0b113eULL },    /* 1e-34 */
	{ 0xa6274bbdd0fadd61ULL, 0xecb1ad8aeacdd58eULL },    /* 1e-33 */
	{ 0xcfb11ead453994baULL, 0x67de18eda5814af2ULL },    /* 1e-32 */
	{ 0x81ceb32c4b43fcf4ULL, 0x80eacf948770ced7ULL },    /* 1e-31 */
	{ 0xa2425ff75e14fc31ULL, 0xa1258379a94d028dULL },    /* 1e-30 */
	{ 0xcad2f7f5359a3b3eULL, 0x096ee45813a04330ULL },    /* 1e-29 */
	{ 0xfd87b5f28300ca0dULL, 0x8bca9d6e188853fcULL },    /* 1e-28 */
	{ 0x9e74d1b791e07e48ULL, 0x775ea264cf55347dULL },    /* 1e-27 */
	{ 0xc612062576589ddaULL, 0x95364afe032a819dULL },    /* 1e-26 */
	{ 0xf79687aed3eec551ULL, 0x3a83ddbd83f52204ULL },    /* 1e-25 */
	{ 0x9abe14cd44753b52ULL, 0xc4926a9672793542ULL },    /* 1e-24 */
	{ 0xc16d9a0095928a27ULL, 0x75b7053c0f178293ULL },    /* 1e-23 */
	{ 0xf1c90080baf72cb1ULL, 0x5324c68b12dd6338ULL },    /* 1e-22 */
	{ 0x971da05074da7beeULL, 0xd3f6fc16ebca5e03ULL },    /* 1e-21 */
	{ 0xbce5086492111aeaULL, 0x88f4bb1ca6bcf584ULL },    /* 1e-20 */
	{ 0xec1e4a7db69561a5ULL, 0x2b31e9e3d06c32e5ULL },    /* 1e-19 */
	{ 0x9392ee8e921d5d07ULL, 0x3aff322e62439fcfULL },    /* 1e-18 */
	{ 0xb877aa3236a4b449ULL, 0x09befeb9fad487c2ULL },    /* 1e-17 */
	{ 0xe69594bec44de15bULL, 0x4c2ebe687989a9b3ULL },    /* 1e-16 */
	{ 0x901d7cf73ab0acd9ULL, 0x0f9d37014bf60a10ULL },    /* 1e-15 */
	{ 0xb424dc35095cd80fULL, 0x538484c19ef38c94ULL },    /* 1e-14 */
	{ 0xe12e13424bb40e13ULL, 0x2865a5f206b06fb9ULL },    /* 1e-13 */
	{ 0x8cbccc096f5088cbULL, 0xf93f87b7442e45d3ULL },    /* 1e-12 */
	{ 0xafebff0bcb24aafeULL, 0xf78f69a51539d748ULL },    /* 1e-11 */
	{ 0xdbe6fecebdedd5beULL, 0xb573440e5a884d1bULL },    /* 1e-10 */
	{ 0x89705f4136b4a597ULL, 0x31680a88f8953030ULL },    /* 1e-9 */
	{ 0xabcc77118461cefcULL, 0xfdc20d2b36ba7c3dULL },    /* 1e-8 */
	{ 0xd6bf94d5e57a42bcULL, 0x3d32907604691b4cULL },    /* 1e-7 */
	{ 0x8637bd05af6c69b5ULL, 0xa63f9a49c2c1b10fULL },    /* 1e-6 */
	{ 0xa7c5ac471b478423ULL, 0x0fcf80dc33721d53ULL },    /* 1e-5 */
	{ 0xd1b71758e219652bULL, 0xd3c36113404ea4a8ULL },    /* 1e-4 */
	{ 0x83126e978d4fdf3bULL, 0x645a1cac083126e9ULL },    /* 1e-3 */
	{ 0xa3d70a3d70a3d70aULL, 0x3d70a3d70a3d70a3ULL },    /* 1e-2 */
	{ 0xccccccccccccccccULL, 0xccccccccccccccccULL },    /* 1e-1 */
	{ 0x8000000000000000ULL, 0x0000000000000000ULL },    /* 1e0 */
	{ 0xa000000000000000ULL, 0x0000000000000000ULL },    /* 1e1 */
	{ 0xc800000000000000ULL, 0x0000000000000000ULL },    /* 1e2 */
	{ 0xfa00000000000000ULL, 0x0000000000000000ULL },    /* 1e3 */
	{ 0x9c40000000000000ULL, 0x0000000000000000ULL },    /* 1e4 */
	{ 0xc350000000000000ULL, 0x0000000000000000ULL },    /* 1e5 */
	{ 0xf424000000000000ULL, 0x0000000000000000ULL },    /* 1e6 */
	{ 0x9896800000000000ULL, 0x0000000000000000ULL },    /* 1e7 */
	{ 0xbebc200000000000ULL, 0x0000000000000000ULL },    /* 1e8 */
	{ 0xee6b280000000000ULL, 0x0000000000000000ULL },    /* 1e9 */
	{ 0x9502f90000000000ULL, 0x0000000000000000ULL },    /* 1e10 */
	{ 0xba43b74000000000ULL, 0x0000000000000000ULL },    /* 1e11 */
	{ 0xe8d4a51000000000ULL, 0x0000000000000000ULL },    /* 1e12 */
	{ 0x9184e72a00000000ULL, 0x0000000000000000ULL },    /* 1e13 */
	{ 0xb5e620f480000000ULL, 0x0000000000000000ULL },    /* 1e14 */
	{ 0xe35fa931a0000000ULL, 0x0000000000000000ULL },    /* 1e15 */
	{ 0x8e1bc9bf04000000ULL, 0x0000000000000000ULL },    /* 1e16 */
	{ 0xb1a2bc2ec5000000ULL, 0x0000000000000000ULL },    /* 1e17 */
	{ 0xde0b6b3a76400000ULL, 0x0000000000000000ULL },    /* 1e18 */
	{ 0x8ac7230489e80000ULL, 0x0000000000000000ULL },    /* 1e19 */
	{ 0xad78ebc5ac620000ULL, 0x0000000000000000ULL },    /* 1e20 */
	{ 0xd8d726b7177a8000ULL, 0x0000000000000000ULL },    /* 1e21 */
	{ 0x878678326eac9000ULL, 0x0000000000000000ULL },    /* 1e22 */
	{ 0xa968163f0a57b400ULL, 0x0000000000000000ULL },    /* 1e23 */
	{ 0xd3c21bcecceda100ULL, 0x0000000000000000ULL },    /* 1e24 */
	{ 0x84595161401484a0ULL, 0x0000000000000000ULL },    /* 1e25 */
	{ 0xa56fa5b99019a5c8ULL, 0x0000000000000000ULL },    /* 1e26 */
	{ 0xcecb8f27f4200f3aULL, 0x0000000000000000ULL },    /* 1e27 */
	{ 0x813f3978f8940984ULL, 0x4000000000000000ULL },    /* 1e28 */
	{ 0xa18f07d736b90be5ULL, 0x5000000000000000ULL },    /* 1e29 */
	{ 0xc9f2c9cd04674edeULL, 0xa400000000000000ULL },    /* 1e30 */
	{ 0xfc6f7c4045812296ULL, 0x4d00000000000000ULL },    /* 1e31 */
	{ 0x9dc5ada82b70b59dULL, 0xf020000000000000ULL },    /* 1e32 */
	{ 0xc5371912364ce305ULL, 0x6c28000000000000ULL },    /* 1e33 */
	{ 0xf684df56c3e01bc6ULL, 0xc732000000000000ULL },    /* 1e34 */
	{ 0x9a130b963a6c115cULL, 0x3c7f400000000000ULL },    /* 1e35 */
	{ 0xc097ce7bc90715b3ULL, 0x4b9f100000000000ULL },    /* 1e36 */
	{ 0xf0bdc21abb48db20ULL, 0x1e86d40000000000ULL },    /* 1e37 */
	{ 0x96769950b50d88f4ULL, 0x1314448000000000ULL },    /* 1e38 */
	{ 0xbc143fa4e250eb31ULL, 0x17d955a000000000ULL },    /* 1e39 */
	{ 0xeb194f8e1ae525fdULL, 0x5dcfab0800000000ULL },    /* 1e40 */
};

static uint64_t mul64(uint64_t a, uint64_t b, uint64_t *lo)
{
#ifdef __SIZEOF_INT128__
	__extension__ unsigned __int128 r = (unsigned __int128)a * b;
	*lo = (uint64_t)r;
	return (uint64_t)(r >> 64);
#else
	uint64_t al = (uint32_t)a, ah = a >> 32, bl = (uint32_t)b, bh = b >> 32;
	uint64_t ll = al * bl, lh = al * bh, hl = ah * bl;
	uint64_t mid = (ll >> 32) + (uint32_t)lh + (uint32_t)hl;
	*lo = mid << 32 | (uint32_t)ll;
	return ah * bh + (lh >> 32) + (hl >> 32) + (mid >> 32);
#endif
}

/* w * 10^q correctly rounded (w not 0), by the Eisel-Lemire method (as in Go's strconv,
 * eisel_lemire.go). 0 when it can't be sure, or the result is no normal double. */
static int eisel_lemire(uint64_t w, int q, double *out)
{
	if (q < POW_MIN || q > POW_MAX) return 0;
	const uint64_t *t = pow128[q - POW_MIN];
	int lz = __builtin_clzll(w);
	w <<= lz;
	/* floor(q * log2(10)) */
	int64_t p = 217706 * (int64_t)q;
	uint64_t exp2 = (uint64_t)((p >= 0 ? p / 65536 : -((-p + 65535) / 65536)) + 64 + 1023 - lz);
	uint64_t lo, hi = mul64(w, t[0], &lo);
	if ((hi & 0x1ff) == 0x1ff && lo + w < w) {
		uint64_t ylo, yhi = mul64(w, t[1], &ylo);
		uint64_t mlo = lo + yhi, mhi = hi + (mlo < lo);
		if ((mhi & 0x1ff) == 0x1ff && mlo + 1 == 0 && ylo + w < w) return 0;
		hi = mhi; lo = mlo;
	}
	uint64_t msb = hi >> 63, m = hi >> (msb + 9);
	exp2 -= 1 ^ msb;
	if (!lo && !(hi & 0x1ff) && (m & 3) == 1) return 0;          /* halfway */
	m += m & 1;
	m >>= 1;
	if (m >> 53) { m >>= 1; exp2++; }
	if (exp2 - 1 >= 0x7ff - 1) return 0;
	uint64_t bits = exp2 << 52 | (m & 0x000fffffffffffffULL);
	memcpy(out, &bits, sizeof *out);
	return 1;
}

#ifdef HW_NEON_DIGITS
/* How many of the 16 bytes at p are digits before the first that isn't (p[0..16) readable),
 * and their value. The digits are converted from the 16 bytes that end with the last one,
 * so they stand right-aligned (start: the first byte of the text, not to read before it). */
static int digits16(const char *p, const char *start, uint64_t *val)
{
	uint8x16_t d = vsubq_u8(vld1q_u8((const uint8_t *)p), vdupq_n_u8('0'));
	/* four bits per byte: set where it is a digit */
	uint8x8_t nib = vshrn_n_u16(vreinterpretq_u16_u8(vcleq_u8(d, vdupq_n_u8(9))), 4);
	uint64_t other = ~vget_lane_u64(vreinterpret_u64_u8(nib), 0);
	int n = other ? __builtin_ctzll(other) >> 2 : 16;
	if (!n || p + n - 16 < start) return n ? -1 : 0;
	static const uint8_t index[16] = { 0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15 };
	d = vsubq_u8(vld1q_u8((const uint8_t *)p + n - 16), vdupq_n_u8('0'));
	d = vandq_u8(d, vcgeq_u8(vld1q_u8(index), vdupq_n_u8((uint8_t)(16 - n))));
	/* 16 digits to 8 pairs, to 4 fours, to 2 eights */
	uint8x8x2_t b = vuzp_u8(vget_low_u8(d), vget_high_u8(d));
	uint16x8_t two = vmlal_u8(vmovl_u8(b.val[1]), b.val[0], vdup_n_u8(10));
	uint16x4x2_t h = vuzp_u16(vget_low_u16(two), vget_high_u16(two));
	uint32x4_t four = vmlal_n_u16(vmovl_u16(h.val[1]), h.val[0], 100);
	uint32x2x2_t f = vuzp_u32(vget_low_u32(four), vget_high_u32(four));
	uint32x2_t eight = vmla_n_u32(f.val[1], f.val[0], 10000);
	*val = (uint64_t)vget_lane_u32(eight, 0) * 100000000u + vget_lane_u32(eight, 1);
	return n;
}
#endif

/* the same for the 8 bytes at p, in a 64-bit register */
#if __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
static int digits8(const char *p, uint64_t *val)
{
	uint64_t v;
	memcpy(&v, p, 8);
	v ^= 0x3030303030303030ULL;             /* a digit's byte is now 0 to 9 */
	uint64_t other = (((v & 0x7f7f7f7f7f7f7f7fULL) + 0x7676767676767676ULL) | v) & 0x8080808080808080ULL;
	int n = other ? __builtin_ctzll(other) >> 3 : 8;
	if (!n) return 0;
	v <<= 8 * (8 - n);                      /* right-aligned, zeros before */
	v = v * 10 + (v >> 8);                  /* pairs, in the even bytes */
	v = ((v & 0x000000ff000000ffULL) * (100 + (1000000ULL << 32)) +
	     ((v >> 16) & 0x000000ff000000ffULL) * (1 + (10000ULL << 32))) >> 32;
	*val = (uint32_t)v;
	return n;
}
#endif

/* Appends the run of digits at *pp to *w; returns how many, -1 when w doesn't hold them. */
static int digits(const char **pp, const char *start, const char *end, uint64_t *w)
{
	const char *p = *pp;
	for (;;) {
		uint64_t v = 0;
		int n = -1, full = 0;
#ifdef HW_NEON_DIGITS
		if (end - p >= 16) { n = digits16(p, start, &v); full = 16; }
#endif
#if __BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__
		if (n < 0 && end - p >= 8) { n = digits8(p, &v); full = 8; }
#endif
		if (n < 0) {                    /* near the end: one by one */
			n = 0; full = 1;
			if ((unsigned)(*p - '0') <= 9) { n = 1; v = (uint64_t)(*p - '0'); }
		}
		if (n) {
			if (__builtin_mul_overflow(*w, ipow10[n], w) || __builtin_add_overflow(*w, v, w)) return -1;
			p += n;
		}
		if (n < full) break;
	}
	int n = (int)(p - *pp);
	*pp = p;
	return n;
}

/* One JSON number at *pp, as json-c reads it: an integer through int64 (so -0 is +0), else
 * as strtod. 0 when it isn't plain JSON or the value isn't certain here. */
static int number(const char **pp, const char *start, const char *end, double *out)
{
	const char *p = *pp;
	int neg = *p == '-';
	p += neg;
	uint64_t w = 0;
	if (*p == '0') p++;
	else if (digits(&p, start, end, &w) <= 0) return 0;
	int frac = 0, isint = 1;
	int64_t e = 0;
	if (*p == '.') {
		p++;
		frac = digits(&p, start, end, &w);
		if (frac <= 0) return 0;
		isint = 0;
	}
	if (*p == 'e' || *p == 'E') {
		p++;
		int eneg = *p == '-';
		if (*p == '-' || *p == '+') p++;
		int ne = 0;
		for (; (unsigned)(*p - '0') <= 9 && ne < 4; p++, ne++) e = e * 10 + (*p - '0');
		if (!ne) return 0;        /* a fifth digit is left: the caller refuses it */
		if (eneg) e = -e;
		isint = 0;
	}
	*pp = p;
	if (isint) {
		if (w > INT64_MAX) return 0;
		*out = (double)(neg ? -(int64_t)w : (int64_t)w);
		return 1;
	}
	int64_t q = e - frac;
	double v;
	if (!w) v = 0.0;
#if FLT_EVAL_METHOD == 0
	/* both exact doubles: one operation rounds once */
	else if (w <= (1ULL << 53) && q >= -22 && q <= 22) v = q < 0 ? (double)w / dpow10[-q] : (double)w * dpow10[q];
#endif
	else if (q < POW_MIN || q > POW_MAX || !eisel_lemire(w, (int)q, &v)) return 0;
	*out = neg ? -v : v;
	return 1;
}

/* ---------------------------------------------------------------- the strokes */

static const char *ws(const char *p)
{
	while (*p == ' ' || *p == '\n' || *p == '\r' || *p == '\t') p++;
	return p;
}

/* one stroke's points while it is read: six columns */
struct cols {
	double *c[6];
	size_t cap;
};

static int cols_grow(struct cols *b)
{
	size_t cap = b->cap ? b->cap * 2 : 512;
	for (int j = 0; j < 6; j++) {
		double *a = realloc(b->c[j], cap * sizeof *a);
		if (!a) return -1;
		b->c[j] = a;
	}
	b->cap = cap;
	return 0;
}

/* the stroke's arrays, just as long as it is */
static int ink_take(struct hw_ink *k, const struct cols *b, size_t n, int width)
{
	if (!n) return 0;
	double **to[6] = { &k->x, &k->y, &k->t, &k->p, &k->tx, &k->ty };
	for (int j = 0; j < 6; j++) {
		double *a = malloc(n * sizeof *a);
		if (!a) return -1;
		*to[j] = a;
		if (j < 3 || (j == 3 && width >= 4) || width == 6) memcpy(a, b->c[j], n * sizeof *a);
		else for (size_t i = 0; i < n; i++) a[i] = NAN;
	}
	k->n = k->cap = n;
	return 0;
}

/* the list of strokes at *pp: [[[x,y,t,...],...],...] */
static int strokes(const char **pp, const char *start, const char *end, struct hw_fast_strokes *f)
{
	struct cols b = { { NULL }, 0 };
	size_t cap = 0;
	int ok = 0;
	const char *p = *pp;
	if (*p != '[') goto out;
	p = ws(p + 1);
	while (*p != ']') {
		if (*p != '[') goto out;
		p = ws(p + 1);
		size_t n = 0;
		while (*p != ']') {
			if (*p != '[') goto out;
			p++;
			if (n == b.cap && cols_grow(&b)) goto out;
			int w = 0;
			for (;;) {
				p = ws(p);
				double v;
				if (w == 6 || !number(&p, start, end, &v)) goto out;
				b.c[w++][n] = v;
				p = ws(p);
				if (*p == ']') break;
				if (*p++ != ',') goto out;
			}
			if ((w != 3 && w != 4 && w != 6) || (f->width >= 0 && w != f->width)) goto out;
			f->width = w;
			n++;
			p = ws(p + 1);
			if (*p == ',') { p = ws(p + 1); if (*p != '[') goto out; }
			else if (*p != ']') goto out;
		}
		if (f->n == cap) {
			cap = cap ? cap * 2 : 64;
			struct hw_ink *s = realloc(f->strokes, (cap + 1) * sizeof *s);
			if (!s) goto out;
			f->strokes = s;
		}
		struct hw_ink *k = &f->strokes[f->n++];
		memset(k, 0, sizeof *k);
		if (ink_take(k, &b, n, f->width)) goto out;
		p = ws(p + 1);
		if (*p == ',') { p = ws(p + 1); if (*p != '[') goto out; }
		else if (*p != ']') goto out;
	}
	*pp = p + 1;
	if (!f->strokes && !(f->strokes = calloc(1, sizeof *f->strokes))) goto out;
	memset(&f->strokes[f->n], 0, sizeof *f->strokes);      /* one more, empty, as from calloc */
	ok = 1;
out:
	for (int j = 0; j < 6; j++) free(b.c[j]);
	return ok;
}

/* ---------------------------------------------------------------- the line */

/* past the string that starts at p (a quote); NULL when it has no end */
static const char *skip_string(const char *p)
{
	for (p++; *p != '"'; p++) {
		if (*p == '\\') p++;
		if (!*p) return NULL;
	}
	return p + 1;
}

/* past a value other than the strokes, by its brackets and strings only: json-c reads it
 * afterwards. NULL for anything that could make json-c see other brackets or strings (a
 * comment, a single-quoted string). */
static const char *skip_value(const char *p)
{
	if (*p == '"') return skip_string(p);
	if (*p == '{' || *p == '[') {
		for (int depth = 0; *p;) {
			if (*p == '"') {
				if (!(p = skip_string(p))) return NULL;
				continue;
			}
			if (*p == '/' || *p == '\'') return NULL;
			if (*p == '{' || *p == '[') depth++;
			else if ((*p == '}' || *p == ']') && !--depth) return p + 1;
			p++;
		}
		return NULL;
	}
	size_t n = strcspn(p, ",}] \t\r\n");
	if (!n || strcspn(p, "\"'/{[") < n) return NULL;
	return p + n;
}

void hw_fast_strokes_free(struct hw_fast_strokes *f)
{
	for (size_t i = 0; i < f->n; i++) hw_ink_free(&f->strokes[i]);
	free(f->strokes);
	memset(f, 0, sizeof *f);
}

int hw_fast_strokes(const char *line, size_t len, struct hw_fast_strokes *f)
{
	memset(f, 0, sizeof *f);
	f->width = -1;
	const char *end = line + len, *p = ws(line);
	int found = 0;
	if (*p++ != '{') return 0;
	for (;;) {
		p = ws(p);
		if (*p == '}') break;
		if (*p != '"') goto no;
		const char *k = ++p;
		while (*p && *p != '"' && *p != '\\') p++;
		if (*p != '"') goto no;
		int is_strokes = p - k == 7 && !memcmp(k, "strokes", 7);
		p = ws(p + 1);
		if (*p++ != ':') goto no;
		p = ws(p);
		if (is_strokes) {
			if (found++) goto no;           /* json-c keeps the last */
			f->from = (size_t)(p - line);
			if (!strokes(&p, line, end, f)) goto no;
			f->to = (size_t)(p - line);
		} else if (!(p = skip_value(p))) goto no;
		p = ws(p);
		if (*p == '}') break;
		if (*p++ != ',') goto no;
	}
	if (found) return 1;
no:
	hw_fast_strokes_free(f);
	return 0;
}
