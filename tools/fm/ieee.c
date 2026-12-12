/* ieee.c – IEEE 754 binary32 and binary64, exact: the C port of tools/ieee.py for the meanings toolkit (issue #122).
 *
 * Contract: fm.h (fm_ieee_arity, fm_ieee_call). Every operation of ieee.OPS gives the same value and flags as
 * tools/ieee.py, bit for bit, for every u64 argument Python accepts, including garbage above the format width;
 * where Python raises, this sets the message fm_error() gives and returns FM_ERR. tools/fm/ieee_check.py is the oracle.
 *
 * Method (mirrors ieee.py, never the host FPU): a positive magnitude is one of
 *   Q  dyadic   N * 2^E, N a bignum (sums, products, fma, conversions),
 *   D  quotient A / B * 2^E, A, B < 2^54 (division),
 *   S  root     sqrt(A * 2^E), A < 2^54 (square root),
 * and round_to rounds it once: log2floor, then `scaled` (floor, sign of fraction - 1/2, exact) at the k ieee.py
 * picks, then rnd. Tininess is detected after rounding, as in ieee.py.
 *
 * Sizes. Bignums are NW = 56 limbs (3584 bits). The widest is an fma sum aligned at its lower exponent: product
 * exponent -2148..1942 (106-bit mantissa), addend -1074..971 (53 bits), so at most 1942 + 1074 + 106 or
 * 971 + 2148 + 53 bits, both < 3200, plus a carry. unsigned __int128 is used where the bound is local:
 *   products of two mantissas (< 2^106);
 *   D: scaled at round_to's k has A * 2^s / B < 2^p, so A * 2^s < 2^p * B <= 2^106; for s < 0 the denominator
 *      B * 2^t is formed only for t < 64 (< 2^118), larger t gives floor 0 below one half;
 *   S: scaled at round_to's k has t2 = A * 2^s < 2^(2p) <= 2^106; for s < 0 the half test (2 fl + 1)^2 * 2^t
 *      is formed only for t < 60 with fl < 2^27 (< 2^116), larger t is below.
 * No global mutable state; nothing depends on time or addresses. */
#include "fm.h"
#include <stdio.h>
#include <string.h>

__extension__ typedef unsigned __int128 u128;

enum { NV = 16, DZ = 8, OF = 4, UF = 2, NX = 1 };

/* ---------------------------------------------------------------- formats */
typedef struct { int f, e, p, bias; } fmt;

static int getfmt(u64 f, fmt *F) {      /* ieee.FMT[f]; KeyError otherwise */
  if (f == 32) { F->f = 32; F->e = 8; F->p = 24; F->bias = 127; return 1; }
  if (f == 64) { F->f = 64; F->e = 11; F->p = 53; F->bias = 1023; return 1; }
  fm_seterr("ieee: format %llu", (unsigned long long)f);
  return 0;
}

static u64 pw(u64 n) { return n < 64 ? (u64)1 << n : 0; }          /* 2^n mod 2^64 */
static u64 canon(u64 f) { return f == 32 ? 0x7FC00000u : 0x7FF8000000000000u; }
static u64 pack(const fmt *F, u64 s, u64 ex, u64 fr) { return s << (F->f - 1) | ex << (F->p - 1) | fr; }
static u64 inf(const fmt *F, u64 s) { return pack(F, s, pw(F->e) - 1, 0); }
static u64 zero(const fmt *F, u64 s) { return pack(F, s, 0, 0); }

static void fields(const fmt *F, u64 x, u64 *s, u64 *ex, u64 *fr) {
  x &= F->f == 64 ? ~(u64)0 : 0xFFFFFFFFu;
  *s = x >> (F->f - 1);
  *ex = x >> (F->p - 1) & (pw(F->e) - 1);
  *fr = x & (pw(F->p - 1) - 1);
}

static int isnan_(const fmt *F, u64 x) {
  u64 s, ex, fr;
  fields(F, x, &s, &ex, &fr);
  return ex == pw(F->e) - 1 && fr != 0;
}

static int issnan(const fmt *F, u64 x) {
  u64 s, ex, fr;
  fields(F, x, &s, &ex, &fr);
  return ex == pw(F->e) - 1 && fr != 0 && !(fr >> (F->p - 2) & 1);
}

enum { UNAN, UINF, UNUM };
typedef struct { int kind, s; u64 M; int E; } unp;   /* NAN: s = signalling; INF: s = sign; NUM: (-1)^s M 2^E */

static void unpack(const fmt *F, u64 x, unp *u) {
  u64 s, ex, fr;
  fields(F, x, &s, &ex, &fr);
  if (ex == pw(F->e) - 1) {
    if (fr) { u->kind = UNAN; u->s = !(fr >> (F->p - 2) & 1); }
    else { u->kind = UINF; u->s = (int)s; }
    return;
  }
  u->kind = UNUM; u->s = (int)s;
  if (ex == 0) { u->M = fr; u->E = 1 - F->bias - (F->p - 1); }
  else { u->M = fr | pw(F->p - 1); u->E = (int)ex - F->bias - (F->p - 1); }
}

/* ---------------------------------------------------------------- bignum: little-endian limbs, n used */
#define NW 56
typedef struct { int n; u64 w[NW]; } big;

static int bitlen64(u64 x) {
  int n = 0;
  if (x >> 32) { n += 32; x >>= 32; }
  if (x >> 16) { n += 16; x >>= 16; }
  if (x >> 8) { n += 8; x >>= 8; }
  while (x) { n++; x >>= 1; }
  return n;
}

static int bitlen128(u128 x) { return x >> 64 ? 64 + bitlen64((u64)(x >> 64)) : bitlen64((u64)x); }

static void big_norm(big *a) { while (a->n > 0 && a->w[a->n - 1] == 0) a->n--; }

static void big_shl(big *r, u128 x, int sh) {      /* r = x << sh, sh >= 0 and sh / 64 + 3 <= NW */
  int q = sh / 64, b = sh % 64;
  u64 lo = (u64)x, hi = (u64)(x >> 64);
  memset(r->w, 0, sizeof(u64) * (size_t)q);
  r->w[q] = lo << b;
  r->w[q + 1] = b ? hi << b | lo >> (64 - b) : hi;
  r->w[q + 2] = b ? hi >> (64 - b) : 0;
  r->n = q + 3;
  big_norm(r);
}

static int big_cmp(const big *a, const big *b) {
  int i;
  if (a->n != b->n) return a->n < b->n ? -1 : 1;
  for (i = a->n - 1; i >= 0; i--)
    if (a->w[i] != b->w[i]) return a->w[i] < b->w[i] ? -1 : 1;
  return 0;
}

static void big_add(big *r, const big *a, const big *b) {   /* r may alias a */
  int n = a->n > b->n ? a->n : b->n, i;
  u64 c = 0;
  for (i = 0; i < n; i++) {
    u64 x = i < a->n ? a->w[i] : 0, y = i < b->n ? b->w[i] : 0, t = x + c;
    c = t < c;
    t += y;
    c += t < y;
    r->w[i] = t;
  }
  r->n = n;
  if (c) r->w[r->n++] = c;
}

static void big_sub(big *r, const big *a, const big *b) {   /* a >= b; r may alias a */
  int i;
  u64 c = 0;
  for (i = 0; i < a->n; i++) {
    u64 x = a->w[i], y = i < b->n ? b->w[i] : 0, t = x - y - c;
    c = x < y || (x == y && c);
    r->w[i] = t;
  }
  r->n = a->n;
  big_norm(r);
}

static void big_inc(big *a) {
  int i;
  for (i = 0; i < a->n; i++)
    if (++a->w[i]) return;
  a->w[a->n++] = 1;
}

static int big_bitlen(const big *a) { return a->n ? 64 * (a->n - 1) + bitlen64(a->w[a->n - 1]) : 0; }

static int big_bit(const big *a, int i) { return i / 64 < a->n ? (int)(a->w[i / 64] >> (i % 64) & 1) : 0; }

static int big_below(const big *a, int i) {        /* any bit below i set */
  int q = i / 64, j;
  for (j = 0; j < q && j < a->n; j++)
    if (a->w[j]) return 1;
  return q < a->n && i % 64 && (a->w[q] & (pw((u64)(i % 64)) - 1));
}

static u64 big_get64(const big *a, int r) {        /* (a >> r) mod 2^64 */
  int q = r / 64, b = r % 64;
  u64 lo = q < a->n ? a->w[q] : 0, hi = q + 1 < a->n ? a->w[q + 1] : 0;
  return b ? lo >> b | hi << (64 - b) : lo;
}

/* ---------------------------------------------------------------- exact magnitudes */
enum { MQ, MD, MS };
typedef struct { int kind, E; big N; u64 A, B; } mag;

static int floordiv2(int x) { return x >= 0 ? x / 2 : -((-x + 1) / 2); }   /* Python x // 2 */

static int log2floor(const mag *x) {
  int t;
  if (x->kind == MQ) return big_bitlen(&x->N) - 1 + x->E;
  if (x->kind == MS) return floordiv2(bitlen64(x->A) - 1 + x->E);
  t = bitlen64(x->A) - bitlen64(x->B);             /* A / B in [2^(t-1), 2^(t+1)) */
  if (t >= 0 ? x->A < x->B << t : x->A << -t < x->B) t--;
  return t + x->E;
}

static int cmp128(u128 a, u128 b) { return (a > b) - (a < b); }

/* x / 2^k as (floor, sign of (fraction - 1/2), exact); only at round_to's k, where floor < 2^p. */
static void scaled(const mag *x, int k, u64 *fl, int *h, int *exact) {
  int s;
  if (x->kind == MQ) {
    s = x->E - k;
    if (s >= 0) { *fl = big_get64(&x->N, 0) << s; *h = -1; *exact = 1; return; }
    {
      int half = big_bit(&x->N, -s - 1), st = big_below(&x->N, -s - 1);
      *fl = big_get64(&x->N, -s);
      *h = half ? st : -1;
      *exact = !half && !st;
    }
    return;
  }
  if (x->kind == MD) {
    u128 num, den;
    s = x->E - k;
    if (s >= 0) { num = (u128)x->A << s; den = x->B; }
    else if (-s >= 64) { *fl = 0; *h = -1; *exact = 0; return; }
    else { num = x->A; den = (u128)x->B << -s; }
    *fl = (u64)(num / den);
    num %= den;
    *h = cmp128(num << 1, den);
    *exact = num == 0;
    return;
  }
  s = x->E - 2 * k;                                 /* t2 = A * 2^s; fl = isqrt(floor(t2)) */
  {
    u128 T, r = 0, bit, rhs;
    u64 frac;
    int t = -s;
    if (s >= 0) { T = (u128)x->A << s; frac = 0; }
    else { T = t < 64 ? x->A >> t : 0; frac = t < 64 ? x->A & (pw((u64)t) - 1) : x->A; }
    bit = (u128)1 << ((bitlen128(T) + 1) / 2 * 2);  /* digit-by-digit integer square root */
    while (bit > T) bit >>= 2;
    {
      u128 n = T;
      while (bit) {
        if (n >= r + bit) { n -= r + bit; r = (r >> 1) + bit; }
        else r >>= 1;
        bit >>= 2;
      }
    }
    *fl = (u64)r;
    *exact = !frac && T == r * r;
    rhs = (2 * r + 1) * (2 * r + 1);
    if (s >= 0) *h = cmp128(T << 2, rhs);
    else if (t >= 60) *h = -1;
    else *h = cmp128((u128)x->A << 2, rhs << t);
  }
}

static int rnd(u64 fl, int h, int exact, int s, u64 rm, int *inc) {
  if (exact) { *inc = 0; return FM_OK; }
  switch (rm) {
  case 0: *inc = h > 0 || (h == 0 && (fl & 1)); return FM_OK;
  case 1: *inc = 0; return FM_OK;
  case 2: *inc = s; return FM_OK;
  case 3: *inc = 1 - s; return FM_OK;
  case 4: *inc = h >= 0; return FM_OK;
  }
  fm_seterr("ieee: rounding mode %llu", (unsigned long long)rm);
  return FM_ERR;
}

/* Round sign s and exact positive magnitude x to format F. */
static int round_to(const fmt *F, int s, const mag *x, u64 rm, u64 *out, u64 *flags) {
  int p = F->p, emin = 1 - F->bias, emax = F->bias, lg = log2floor(x), h, exact, inc, k, tiny;
  u64 fl, m;
  scaled(x, lg - (p - 1), &fl, &h, &exact);        /* tininess after rounding: unbounded exponent */
  if (rnd(fl, h, exact, s, rm, &inc)) return FM_ERR;
  m = fl + (u64)inc;
  tiny = lg + (int)(m >> p) < emin;
  k = (lg > emin ? lg : emin) - (p - 1);
  scaled(x, k, &fl, &h, &exact);
  if (rnd(fl, h, exact, s, rm, &inc)) return FM_ERR;
  m = fl + (u64)inc;
  *flags = exact ? 0 : NX;
  if (tiny && !exact) *flags |= UF;
  if (m >> p) { m >>= 1; k++; }
  if (m == 0) { *out = zero(F, (u64)s); return FM_OK; }
  if (m >> (p - 1)) {
    int ue = k + p - 1;
    if (ue > emax) {
      int bigr = rm == 0 || rm == 4 || (rm == 2 && s) || (rm == 3 && !s);
      *out = bigr ? inf(F, (u64)s) : pack(F, (u64)s, pw(F->e) - 2, pw(p - 1) - 1);
      *flags = OF | NX;
      return FM_OK;
    }
    *out = pack(F, (u64)s, (u64)(ue + F->bias), m - pw(p - 1));
    return FM_OK;
  }
  *out = pack(F, (u64)s, 0, m);
  return FM_OK;
}

/* (-1)^sx X 2^ex + (-1)^sy Y 2^ey as sign and dyadic magnitude; 0 when the sum is zero. */
static int dsum(int sx, u128 X, int ex, int sy, u128 Y, int ey, int *sign, mag *m) {
  int e0 = ex < ey ? ex : ey;
  big by;
  big_shl(&m->N, X, ex - e0);
  big_shl(&by, Y, ey - e0);
  m->kind = MQ;
  m->E = e0;
  if (sx == sy) { big_add(&m->N, &m->N, &by); *sign = sx; }
  else if (big_cmp(&m->N, &by) >= 0) { big_sub(&m->N, &m->N, &by); *sign = sx; }
  else { big_sub(&m->N, &by, &m->N); *sign = sy; }
  return m->N.n != 0;
}

static void dyadic(mag *m, u128 N, int E) { m->kind = MQ; m->E = E; big_shl(&m->N, N, 0); }

/* x / 2^0 of a float magnitude M 2^E: floor (bignum), half sign, exact (ieee.py scaled(('q', v), 0)). */
static void scaled0(u64 M, int E, big *fl, int *h, int *exact) {
  int r = -E, half, st;
  if (E >= 0) { big_shl(fl, M, E); *h = -1; *exact = 1; return; }
  big_shl(fl, r < 64 ? M >> r : 0, 0);
  half = r - 1 < 64 ? (int)(M >> (r - 1) & 1) : 0;
  st = r - 1 >= 64 ? M != 0 : (M & (pw((u64)(r - 1)) - 1)) != 0;
  *h = half ? st : -1;
  *exact = !half && !st;
}

/* ---------------------------------------------------------------- operations: each writes value and flags */
#define NANIN(A, B) ((A).kind == UNAN || (B).kind == UNAN)
#define SIGIN(A, B) (((A).kind == UNAN && (A).s) || ((B).kind == UNAN && (B).s))

static int add(const fmt *F, u64 a, u64 b, u64 rm, u64 *v, u64 *fl) {
  unp A, B;
  mag m;
  int sg;
  unpack(F, a, &A);
  unpack(F, b, &B);
  if (NANIN(A, B)) { *v = canon(F->f); *fl = SIGIN(A, B) ? NV : 0; return FM_OK; }
  if (A.kind == UINF && B.kind == UINF) {
    if (A.s == B.s) { *v = inf(F, (u64)A.s); *fl = 0; }
    else { *v = canon(F->f); *fl = NV; }
    return FM_OK;
  }
  if (A.kind == UINF || B.kind == UINF) { *v = inf(F, (u64)(A.kind == UINF ? A.s : B.s)); *fl = 0; return FM_OK; }
  if (!dsum(A.s, A.M, A.E, B.s, B.M, B.E, &sg, &m)) {
    *v = zero(F, (u64)(A.s == B.s && A.M == 0 && B.M == 0 ? A.s : rm == 2));
    *fl = 0;
    return FM_OK;
  }
  return round_to(F, sg, &m, rm, v, fl);
}

static int mul(const fmt *F, u64 a, u64 b, u64 rm, u64 *v, u64 *fl) {
  unp A, B;
  mag m;
  int s;
  unpack(F, a, &A);
  unpack(F, b, &B);
  if (NANIN(A, B)) { *v = canon(F->f); *fl = SIGIN(A, B) ? NV : 0; return FM_OK; }
  s = A.s ^ B.s;
  *fl = 0;
  if (A.kind == UINF || B.kind == UINF) {
    if ((A.kind == UNUM && A.M == 0) || (B.kind == UNUM && B.M == 0)) { *v = canon(F->f); *fl = NV; }
    else *v = inf(F, (u64)s);
    return FM_OK;
  }
  if (A.M == 0 || B.M == 0) { *v = zero(F, (u64)s); return FM_OK; }
  dyadic(&m, (u128)A.M * B.M, A.E + B.E);
  return round_to(F, s, &m, rm, v, fl);
}

static int divi(const fmt *F, u64 a, u64 b, u64 rm, u64 *v, u64 *fl) {
  unp A, B;
  mag m;
  int s;
  unpack(F, a, &A);
  unpack(F, b, &B);
  if (NANIN(A, B)) { *v = canon(F->f); *fl = SIGIN(A, B) ? NV : 0; return FM_OK; }
  s = A.s ^ B.s;
  *fl = 0;
  if (A.kind == UINF) {
    if (B.kind == UINF) { *v = canon(F->f); *fl = NV; }
    else *v = inf(F, (u64)s);
    return FM_OK;
  }
  if (B.kind == UINF) { *v = zero(F, (u64)s); return FM_OK; }
  if (B.M == 0) {
    if (A.M == 0) { *v = canon(F->f); *fl = NV; }
    else { *v = inf(F, (u64)s); *fl = DZ; }
    return FM_OK;
  }
  if (A.M == 0) { *v = zero(F, (u64)s); return FM_OK; }
  m.kind = MD; m.A = A.M; m.B = B.M; m.E = A.E - B.E;
  return round_to(F, s, &m, rm, v, fl);
}

static int sqrti(const fmt *F, u64 a, u64 rm, u64 *v, u64 *fl) {
  unp A;
  mag m;
  unpack(F, a, &A);
  *fl = 0;
  if (A.kind == UNAN) { *v = canon(F->f); *fl = A.s ? NV : 0; return FM_OK; }
  if (A.kind == UINF) {
    if (A.s) { *v = canon(F->f); *fl = NV; }
    else *v = a;                                    /* ieee.py returns the operand as given */
    return FM_OK;
  }
  if (A.M == 0) { *v = a; return FM_OK; }
  if (A.s) { *v = canon(F->f); *fl = NV; return FM_OK; }
  m.kind = MS; m.A = A.M; m.E = A.E;
  return round_to(F, 0, &m, rm, v, fl);
}

static int fma_(const fmt *F, u64 a, u64 b, u64 c, u64 rm, u64 *v, u64 *fl) {
  unp A, B, C;
  mag m;
  int zi, ps, sg;
  u128 prod;
  unpack(F, a, &A);
  unpack(F, b, &B);
  unpack(F, c, &C);
  zi = (A.kind == UINF && B.kind == UNUM && B.M == 0) || (B.kind == UINF && A.kind == UNUM && A.M == 0);
  *fl = 0;
  if (A.kind == UNAN || B.kind == UNAN || C.kind == UNAN) {
    int sig = (A.kind == UNAN && A.s) || (B.kind == UNAN && B.s) || (C.kind == UNAN && C.s);
    *v = canon(F->f);
    *fl = sig || zi ? NV : 0;
    return FM_OK;
  }
  if (zi) { *v = canon(F->f); *fl = NV; return FM_OK; }
  ps = A.s ^ B.s;
  if (A.kind == UINF || B.kind == UINF) {
    if (C.kind == UINF && C.s != ps) { *v = canon(F->f); *fl = NV; }
    else *v = inf(F, (u64)ps);
    return FM_OK;
  }
  if (C.kind == UINF) { *v = inf(F, (u64)C.s); return FM_OK; }
  prod = (u128)A.M * B.M;
  if (!dsum(ps, prod, A.E + B.E, C.s, C.M, C.E, &sg, &m)) {
    *v = zero(F, (u64)(ps == C.s && prod == 0 && C.M == 0 ? ps : rm == 2));
    return FM_OK;
  }
  return round_to(F, sg, &m, rm, v, fl);
}

/* Float to a bits-wide integer, two's complement, masked; results are reduced mod 2^64. */
static int to_int(const fmt *F, u64 a, u64 bits, u64 sgn, u64 rm, u64 *v, u64 *fl) {
  u64 mask, lo, hi, low;
  unp A;
  big m;
  int h, exact, inc, out;
  if (sgn && bits == 0) { fm_seterr("ieee: negative shift count"); return FM_ERR; }
  mask = pw(bits) - 1;
  lo = sgn ? (u64)0 - pw(bits - 1) : 0;
  hi = sgn ? pw(bits - 1) - 1 : mask;
  unpack(F, a, &A);
  if (A.kind == UNAN) { *v = hi & mask; *fl = NV; return FM_OK; }
  if (A.kind == UINF) { *v = (A.s ? lo : hi) & mask; *fl = NV; return FM_OK; }
  scaled0(A.M, A.E, &m, &h, &exact);                /* M = 0 gives (0, -1, exact) as ieee.py does */
  if (rnd(big_get64(&m, 0), h, exact, A.s, rm, &inc)) return FM_ERR;
  if (inc) big_inc(&m);
  if (A.s && m.n) {                                 /* v = -m < lo? */
    u64 bl = (u64)big_bitlen(&m);
    out = !sgn || bl > bits || (bl == bits && big_below(&m, (int)bits - 1));
    if (out) { *v = lo & mask; *fl = NV; return FM_OK; }
  } else if ((u64)big_bitlen(&m) > (sgn ? bits - 1 : bits)) {
    *v = hi & mask; *fl = NV; return FM_OK;
  }
  low = big_get64(&m, 0);
  *v = (A.s ? (u64)0 - low : low) & mask;
  *fl = exact ? 0 : NX;
  return FM_OK;
}

static int round_int(const fmt *F, u64 a, u64 rm, u64 *v, u64 *fl) {
  unp A;
  mag x;
  int h, exact, inc;
  u64 dummy;
  unpack(F, a, &A);
  *fl = 0;
  if (A.kind == UNAN) { *v = a | pw(F->p - 2); *fl = A.s ? NV : 0; return FM_OK; }   /* not masked, as ieee.py */
  if (A.kind == UINF || A.M == 0) { *v = a; return FM_OK; }
  scaled0(A.M, A.E, &x.N, &h, &exact);
  if (rnd(big_get64(&x.N, 0), h, exact, A.s, rm, &inc)) return FM_ERR;
  if (inc) big_inc(&x.N);
  *fl = exact ? 0 : NX;
  if (x.N.n == 0) { *v = zero(F, (u64)A.s); return FM_OK; }
  x.kind = MQ; x.E = 0;
  return round_to(F, A.s, &x, 0, v, &dummy);        /* integral and representable: exact */
}

static int js_convert(u64 a, u64 *v, u64 *fl) {
  fmt F;
  unp A;
  big m;
  int h, exact, ok, bl;
  u64 low;
  getfmt(64, &F);
  unpack(&F, a, &A);
  if (A.kind != UNUM) { *v = 0; *fl = NV; return FM_OK; }
  scaled0(A.M, A.E, &m, &h, &exact);
  bl = big_bitlen(&m);
  low = big_get64(&m, 0);
  ok = exact && (A.s ? bl <= 31 || (bl == 32 && low == pw(31)) : bl <= 31)
       && !(m.n == 0 && A.s && A.M != 0) && !(A.s && A.M == 0);
  *v = ((A.s ? (u64)0 - low : low) & 0xFFFFFFFFu) | (u64)ok << 32;
  *fl = ok ? 0 : NX;
  return FM_OK;
}

static int from_int(const fmt *F, u64 v, u64 bits, u64 sgn, u64 rm, u64 *out, u64 *fl) {
  mag m;
  int neg = 0;
  v &= pw(bits) - 1;
  if (sgn) {
    if (bits == 0) { fm_seterr("ieee: negative shift count"); return FM_ERR; }
    if (bits <= 64 && v >> (bits - 1)) { neg = 1; v = pw(bits) - v; }   /* |v - 2^bits| */
  }
  *fl = 0;
  if (v == 0) { *out = zero(F, 0); return FM_OK; }
  dyadic(&m, v, 0);
  return round_to(F, neg, &m, rm, out, fl);
}

static int convert(u64 to, u64 frm, u64 a, u64 rm, u64 *v, u64 *fl) {
  fmt T, R;
  unp A;
  mag m;
  if (!getfmt(frm, &R)) return FM_ERR;
  unpack(&R, a, &A);
  *fl = 0;
  if (A.kind == UNAN) { *v = canon(to); *fl = A.s ? NV : 0; return FM_OK; }   /* canon() takes any `to` */
  if (!getfmt(to, &T)) return FM_ERR;
  if (A.kind == UINF) { *v = inf(&T, (u64)A.s); return FM_OK; }
  if (A.M == 0) { *v = zero(&T, (u64)A.s); return FM_OK; }
  dyadic(&m, A.M, A.E);
  return round_to(&T, A.s, &m, rm, v, fl);
}

/* -1, 0, 1, or 2 when unordered. Bit patterns order magnitudes within a format; both zeros are equal. */
static int compare(const fmt *F, u64 a, u64 b) {
  u64 sa, ea, fa, sb, eb, fb;
  i64 x, y;
  if (isnan_(F, a) || isnan_(F, b)) return 2;
  fields(F, a, &sa, &ea, &fa);
  fields(F, b, &sb, &eb, &fb);
  x = (i64)(ea << (F->p - 1) | fa);
  y = (i64)(eb << (F->p - 1) | fb);
  if (sa) x = -x;
  if (sb) y = -y;
  return (x > y) - (x < y);
}

static void minmax(const fmt *F, u64 a, u64 b, int want_max, u64 *v, u64 *fl) {
  int na = isnan_(F, a), nb = isnan_(F, b), c;
  *fl = issnan(F, a) || issnan(F, b) ? NV : 0;
  if (na && nb) { *v = canon(F->f); return; }
  if (na || nb) { *v = na ? b : a; return; }
  c = compare(F, a, b);
  if (c == 0) {
    u64 sa = a >> (F->f - 1) & 1, sb = b >> (F->f - 1) & 1;
    *v = (want_max ? sa <= sb : sa >= sb) ? a : b;
    return;
  }
  *v = (c > 0) == want_max ? a : b;
}

static u64 classify(const fmt *F, u64 a) {
  unp A;
  u64 s, ex, fr;
  unpack(F, a, &A);
  fields(F, a, &s, &ex, &fr);
  if (A.kind == UNAN) return A.s ? 1u << 8 : 1u << 9;
  if (A.kind == UINF) return s ? 1u << 0 : 1u << 7;
  if (A.M == 0) return s ? 1u << 3 : 1u << 4;
  if (ex == 0) return s ? 1u << 2 : 1u << 5;
  return s ? 1u << 1 : 1u << 6;
}

static void prop(const fmt *F, u64 a, u64 b, u64 *v, u64 *fl) {
  u64 m = pw(F->f) - 1;
  *fl = 0;
  if (issnan(F, a)) { *v = (a | pw(F->p - 2)) & m; *fl = NV; }
  else if (issnan(F, b)) { *v = (b | pw(F->p - 2)) & m; *fl = NV; }
  else if (isnan_(F, a)) *v = a & m;
  else if (isnan_(F, b)) *v = b & m;
  else *v = canon(F->f);
}

/* ---------------------------------------------------------------- dispatch */
enum { OADD, OSUB, OMUL, ODIV, OSQRT, OFMA, OF2I, OI2F, OF2F, OEQ, OLT, OLE, OMIN, OMAX, OCLASS, OPROP,
       OISNAN, OISSNAN, ORINT, OJCVT, OBOX, OUNBOX, NOPS };
static const struct { const char *name; int arity; } OPS[NOPS] = {
  {"fadd", 4}, {"fsub", 4}, {"fmul", 4}, {"fdiv", 4}, {"fsqrt", 3}, {"fma", 5}, {"f2i", 5}, {"i2f", 5},
  {"f2f", 4}, {"feq", 3}, {"flt", 3}, {"fle", 3}, {"fmin", 3}, {"fmax", 3}, {"fclass", 2}, {"fprop", 3},
  {"fisnan", 2}, {"fissnan", 2}, {"frint", 3}, {"fjcvt", 2}, {"fbox", 2}, {"funbox", 2},
};

static int lookup(const char *name) {
  int i;
  for (i = 0; i < NOPS; i++)
    if (!strcmp(OPS[i].name, name)) return i;
  return -1;
}

int fm_ieee_arity(const char *name) {
  int i = lookup(name);
  return i < 0 ? -1 : OPS[i].arity;
}

int fm_ieee_call(const char *name, int exc, const u64 *x, int nargs, u64 *out) {
  int op = lookup(name), r = FM_OK, c;
  const char *pre = exc ? "fexc." : "";
  u64 v = 0, fl = 0;
  fmt F;
  if (op < 0) { fm_seterr("ieee: unknown operation %s%s", pre, name); return FM_ERR; }
  if (nargs != OPS[op].arity) {
    fm_seterr("ieee: %s%s takes %d arguments", pre, name, OPS[op].arity);
    return FM_ERR;
  }
  if (op != OF2F && x[0] != 32 && x[0] != 64) {
    fm_seterr("ieee: %s%s: format %llu", pre, name, (unsigned long long)x[0]);
    return FM_ERR;
  }
  if (op != OF2F) getfmt(x[0], &F);
  switch (op) {
  case OADD: r = add(&F, x[1], x[2], x[3], &v, &fl); break;
  case OSUB: r = add(&F, x[1], x[2] ^ pw(F.f - 1), x[3], &v, &fl); break;
  case OMUL: r = mul(&F, x[1], x[2], x[3], &v, &fl); break;
  case ODIV: r = divi(&F, x[1], x[2], x[3], &v, &fl); break;
  case OSQRT: r = sqrti(&F, x[1], x[2], &v, &fl); break;
  case OFMA: r = fma_(&F, x[1], x[2], x[3], x[4], &v, &fl); break;
  case OF2I: r = to_int(&F, x[1], x[2], x[3], x[4], &v, &fl); break;
  case OI2F: r = from_int(&F, x[1], x[2], x[3], x[4], &v, &fl); break;
  case OF2F: r = convert(x[0], x[1], x[2], x[3], &v, &fl); break;
  case OEQ: c = compare(&F, x[1], x[2]); v = c == 0; fl = issnan(&F, x[1]) || issnan(&F, x[2]) ? NV : 0; break;
  case OLT: c = compare(&F, x[1], x[2]); v = c == -1; fl = c == 2 ? NV : 0; break;
  case OLE: c = compare(&F, x[1], x[2]); v = c != 2 && c <= 0; fl = c == 2 ? NV : 0; break;
  case OMIN: minmax(&F, x[1], x[2], 0, &v, &fl); break;
  case OMAX: minmax(&F, x[1], x[2], 1, &v, &fl); break;
  case OCLASS: v = classify(&F, x[1]); break;
  case OPROP: prop(&F, x[1], x[2], &v, &fl); break;
  case OISNAN: v = (u64)isnan_(&F, x[1]); break;
  case OISSNAN: v = (u64)issnan(&F, x[1]); break;
  case ORINT: r = round_int(&F, x[1], x[2], &v, &fl); break;
  case OJCVT: r = js_convert(x[1], &v, &fl); break;
  case OBOX: v = F.f == 32 ? (x[1] & 0xFFFFFFFFu) | 0xFFFFFFFF00000000u : x[1]; break;
  case OUNBOX: v = F.f == 64 ? x[1] : x[1] >> 32 == 0xFFFFFFFFu ? x[1] & 0xFFFFFFFFu : 0x7FC00000u; break;
  }
  if (r != FM_OK) return FM_ERR;
  *out = exc ? fl : v;
  return FM_OK;
}
