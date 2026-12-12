/* ieee.c – IEEE 754 binary32 and binary64 for meanings (SPEC 15, docs/SIMULATE.md 5): exact, never
 * the host FPU.
 *
 * Layer: port L5. A mirror of ports/python/fiat/ieee754.py, operation for operation: the same value
 * and flags for every 64-bit argument, garbage above the format width included, and the same errors.
 * Flags are RISC-V's: NV 16, DZ 8, OF 4, UF 2, NX 1. Rounding modes: 0 RNE, 1 RTZ, 2 RDN, 3 RUP, 4 RMM.
 *
 * A positive magnitude is exact: Q is N * 2^E (N a bignum: sums, products, conversions), D is
 * A / B * 2^E (division), S is sqrt(A * 2^E) (square root), A and B below 2^54. round_to rounds it
 * once, detecting tininess after rounding. Bignums are 128 limbs of 32 bits: the widest value is an
 * fma sum aligned at its lower exponent, under 3200 bits. Conversions to integers never need one:
 * an integral magnitude is kept as base << shift. */
#include "fp_internal.h"

enum { NV = 16, DZ = 8, OF = 4, UF = 2, NX = 1 };

/* ---------------------------------------------------------------- bignums: little-endian 32-bit limbs */
#define BW 128
typedef struct { int n; uint32_t w[BW]; } Big;

static void big_norm(Big *a) { while (a->n > 0 && !a->w[a->n - 1]) a->n--; }
static void big_set(Big *a, u64 v) { a->w[0] = (uint32_t)v; a->w[1] = (uint32_t)(v >> 32); a->n = 2; big_norm(a); }
static bool big_zero(const Big *a) { return a->n == 0; }
static u64 big_low(const Big *a) { return (a->n > 0 ? a->w[0] : 0) | (u64)(a->n > 1 ? a->w[1] : 0) << 32; }

static int bitlen64(u64 x) { int n = 0; while (x) { n++; x >>= 1; } return n; }
static int big_bitlen(const Big *a) { return a->n ? 32 * (a->n - 1) + bitlen64(a->w[a->n - 1]) : 0; }
static int big_bit(const Big *a, int i) { return i / 32 < a->n ? (int)(a->w[i / 32] >> (i % 32) & 1) : 0; }
static bool big_below(const Big *a, int i) {          /* any bit below i set */
  for (int j = 0; j < i / 32 && j < a->n; j++) if (a->w[j]) return true;
  return i / 32 < a->n && i % 32 && (a->w[i / 32] & ((1u << (i % 32)) - 1));
}

static void big_shl(Big *r, const Big *a, int s) {   /* r may alias a */
  if (big_zero(a)) { r->n = 0; return; }
  int q = s / 32, b = s % 32, n = a->n + q + 1;
  for (int i = n - 1; i >= 0; i--) {
    int j = i - q;
    uint32_t hi = j >= 0 && j < a->n ? a->w[j] : 0, lo = j - 1 >= 0 && j - 1 < a->n ? a->w[j - 1] : 0;
    r->w[i] = b ? hi << b | lo >> (32 - b) : hi;
  }
  r->n = n;
  big_norm(r);
}

static void big_shr(Big *r, const Big *a, int s) {   /* r may alias a */
  int q = s / 32, b = s % 32, n = a->n - q;
  if (n <= 0) { r->n = 0; return; }
  for (int i = 0; i < n; i++) {
    uint32_t lo = a->w[i + q], hi = i + q + 1 < a->n ? a->w[i + q + 1] : 0;
    r->w[i] = b ? lo >> b | hi << (32 - b) : lo;
  }
  r->n = n;
  big_norm(r);
}

static int big_cmp(const Big *a, const Big *b) {
  if (a->n != b->n) return a->n < b->n ? -1 : 1;
  for (int i = a->n - 1; i >= 0; i--) if (a->w[i] != b->w[i]) return a->w[i] < b->w[i] ? -1 : 1;
  return 0;
}

static void big_add(Big *r, const Big *a, const Big *b) {
  int n = a->n > b->n ? a->n : b->n;
  u64 c = 0;
  for (int i = 0; i < n; i++) {
    c += (u64)(i < a->n ? a->w[i] : 0) + (i < b->n ? b->w[i] : 0);
    r->w[i] = (uint32_t)c; c >>= 32;
  }
  r->n = n;
  if (c) r->w[r->n++] = (uint32_t)c;
}

static void big_sub(Big *r, const Big *a, const Big *b) {   /* a >= b */
  i64 c = 0;
  for (int i = 0; i < a->n; i++) {
    c += (i64)a->w[i] - (i < b->n ? (i64)b->w[i] : 0);
    r->w[i] = (uint32_t)c; c = c < 0 ? -1 : 0;
  }
  r->n = a->n;
  big_norm(r);
}

static void big_mul(Big *r, const Big *a, const Big *b) {   /* r distinct from a, b */
  int n = a->n + b->n;
  memset(r->w, 0, sizeof(uint32_t) * (size_t)n);
  for (int i = 0; i < a->n; i++) {
    u64 c = 0;
    for (int j = 0; j < b->n; j++) {
      c += (u64)a->w[i] * b->w[j] + r->w[i + j];
      r->w[i + j] = (uint32_t)c; c >>= 32;
    }
    r->w[i + b->n] = (uint32_t)c;
  }
  r->n = n;
  big_norm(r);
}

static void big_divmod(Big *q, Big *r, const Big *a, const Big *d) {   /* d != 0 */
  Big t;
  q->n = 0; r->n = 0;
  int n = big_bitlen(a);
  memset(q->w, 0, sizeof q->w);
  for (int i = n - 1; i >= 0; i--) {
    big_shl(&t, r, 1);
    if (big_bit(a, i)) { if (!t.n) t.n = 1, t.w[0] = 0; t.w[0] |= 1; }
    *r = t;
    if (big_cmp(r, d) >= 0) { big_sub(r, r, d); q->w[i / 32] |= 1u << (i % 32); }
  }
  q->n = (n + 31) / 32;
  big_norm(q);
}

static void big_isqrt(Big *r, const Big *a) {
  Big c, sq;
  r->n = 0;
  for (int b = (big_bitlen(a) + 1) / 2; b >= 0; b--) {
    Big one; big_set(&one, 1); big_shl(&one, &one, b);
    big_add(&c, r, &one);
    big_mul(&sq, &c, &c);
    if (big_cmp(&sq, a) <= 0) *r = c;
  }
}

/* ---------------------------------------------------------------- formats */
typedef struct { int w, e, p, bias; } Fmt;
static const Fmt F32 = {32, 8, 24, 127}, F64 = {64, 11, 53, 1023};

static u64 pw(u64 n) { return n < 64 ? (u64)1 << n : 0; }   /* 2^n mod 2^64 */
u64 mn_ieee_canon(u64 f) { return f == 32 ? 0x7FC00000u : 0x7FF8000000000000u; }
static u64 pack(const Fmt *F, u64 s, u64 ex, u64 fr) { return s << (F->w - 1) | ex << (F->p - 1) | fr; }
static u64 inf_(const Fmt *F, u64 s) { return pack(F, s, pw((u64)F->e) - 1, 0); }
static u64 zero_(const Fmt *F, u64 s) { return pack(F, s, 0, 0); }

static void fields(const Fmt *F, u64 x, u64 *s, u64 *ex, u64 *fr) {
  x &= F->w == 64 ? ~(u64)0 : 0xFFFFFFFFu;
  *s = x >> (F->w - 1);
  *ex = x >> (F->p - 1) & (pw((u64)F->e) - 1);
  *fr = x & (pw((u64)F->p - 1) - 1);
}

static bool is_nan(const Fmt *F, u64 x) {
  u64 s, ex, fr; fields(F, x, &s, &ex, &fr);
  return ex == pw((u64)F->e) - 1 && fr != 0;
}

static bool is_snan(const Fmt *F, u64 x) {
  u64 s, ex, fr; fields(F, x, &s, &ex, &fr);
  return ex == pw((u64)F->e) - 1 && fr != 0 && !(fr >> (F->p - 2) & 1);
}

enum { UNAN, UINF, UNUM };
typedef struct { int kind, s; u64 M; int E; } Unp;   /* NAN: s signalling; INF: s sign; NUM: (-1)^s M 2^E */

static Unp unpack(const Fmt *F, u64 x) {
  u64 s, ex, fr; Unp u;
  fields(F, x, &s, &ex, &fr);
  if (ex == pw((u64)F->e) - 1) {
    if (fr) { u.kind = UNAN; u.s = !(fr >> (F->p - 2) & 1); } else { u.kind = UINF; u.s = (int)s; }
    u.M = 0; u.E = 0;
    return u;
  }
  u.kind = UNUM; u.s = (int)s;
  if (ex == 0) { u.M = fr; u.E = 1 - F->bias - (F->p - 1); }
  else { u.M = fr | pw((u64)F->p - 1); u.E = (int)ex - F->bias - (F->p - 1); }
  return u;
}

/* ---------------------------------------------------------------- exact magnitudes */
typedef struct { char kind; Big N; int E; u64 A, B; } Mag;   /* 'q', 'd', 's' */

static int floordiv2(int x) { return x >= 0 ? x / 2 : -((-x + 1) / 2); }
static int cmpi(int c) { return (c > 0) - (c < 0); }

static int log2floor(const Mag *x) {
  if (x->kind == 'q') return big_bitlen(&x->N) - 1 + x->E;
  if (x->kind == 's') return floordiv2(bitlen64(x->A) - 1 + x->E);
  int t = bitlen64(x->A) - bitlen64(x->B);
  if (t >= 0 ? x->A < x->B << t : x->A << -t < x->B) t--;
  return t + x->E;
}

/* x / 2^k as (floor mod 2^64, sign of (fraction - 1/2), exact). */
static void scaled(const Mag *x, int k, u64 *fl, int *h, bool *exact) {
  if (x->kind == 'q') {
    int s = x->E - k;
    if (s >= 0) { *fl = s < 64 ? big_low(&x->N) << s : 0; *h = -1; *exact = true; return; }
    int half = big_bit(&x->N, -s - 1);
    bool st = big_below(&x->N, -s - 1);
    Big t; big_shr(&t, &x->N, -s);
    *fl = big_low(&t); *h = half ? st : -1; *exact = !half && !st;
    return;
  }
  if (x->kind == 'd') {
    int s = x->E - k;
    Big num, den, q, r;
    if (s >= 0) { big_set(&num, x->A); big_shl(&num, &num, s); big_set(&den, x->B); }
    else if (-s >= 64) { *fl = 0; *h = -1; *exact = false; return; }
    else { big_set(&num, x->A); big_set(&den, x->B); big_shl(&den, &den, -s); }
    big_divmod(&q, &r, &num, &den);
    Big r2; big_shl(&r2, &r, 1);
    *fl = big_low(&q); *h = big_cmp(&r2, &den); *exact = big_zero(&r);
    return;
  }
  int s = x->E - 2 * k, t = -s;
  Big T, r, sq, rhs, lhs;
  bool frac;
  big_set(&T, x->A);
  if (s >= 0) { big_shl(&T, &T, s); frac = false; }
  else {
    if (t < 64) { big_set(&T, x->A >> t); frac = (x->A & (pw((u64)t) - 1)) != 0; }
    else { T.n = 0; frac = x->A != 0; }
  }
  big_isqrt(&r, &T);
  big_mul(&sq, &r, &r);
  *exact = !frac && big_cmp(&T, &sq) == 0;
  Big r21, one; big_shl(&r21, &r, 1); big_set(&one, 1); big_add(&r21, &r21, &one);
  big_mul(&rhs, &r21, &r21);
  if (s >= 0) { big_shl(&lhs, &T, 2); *h = cmpi(big_cmp(&lhs, &rhs)); }
  else if (t >= 60) *h = -1;
  else { big_set(&lhs, x->A); big_shl(&lhs, &lhs, 2); big_shl(&rhs, &rhs, t); *h = cmpi(big_cmp(&lhs, &rhs)); }
  *fl = big_low(&r);
}

static int rnd(u64 fl, int h, bool exact, int s, u64 rm, u64 *r, Buf *err) {
  if (exact) { *r = 0; return 0; }
  switch (rm) {
  case 0: *r = h > 0 || (h == 0 && (fl & 1)); return 0;
  case 1: *r = 0; return 0;
  case 2: *r = (u64)s; return 0;
  case 3: *r = (u64)(1 - s); return 0;
  case 4: *r = h >= 0; return 0;
  default: mn_printf(err, "ieee: rounding mode %llu", (unsigned long long)rm); return -1;
  }
}

/* Round sign s and exact positive magnitude x to format F. */
static int round_to(const Fmt *F, int s, const Mag *x, u64 rm, u64 *v, int *flags, Buf *err) {
  int p = F->p, emin = 1 - F->bias, emax = F->bias;
  int lg = log2floor(x);
  u64 fl, m, d; int h; bool exact;
  scaled(x, lg - (p - 1), &fl, &h, &exact);
  if (rnd(fl, h, exact, s, rm, &d, err)) return -1;
  m = fl + d;
  bool tiny = lg + (int)(m >> p) < emin;
  int k = (lg > emin ? lg : emin) - (p - 1);
  scaled(x, k, &fl, &h, &exact);
  if (rnd(fl, h, exact, s, rm, &d, err)) return -1;
  m = fl + d;
  *flags = exact ? 0 : NX;
  if (tiny && !exact) *flags |= UF;
  if (m >> p) { m >>= 1; k++; }
  if (m == 0) { *v = zero_(F, (u64)s); return 0; }
  if (m >> (p - 1)) {
    int ue = k + p - 1;
    if (ue > emax) {
      bool big = rm == 0 || rm == 4 || (rm == 2 && s) || (rm == 3 && !s);
      *v = big ? inf_(F, (u64)s) : pack(F, (u64)s, pw((u64)F->e) - 2, pw((u64)p - 1) - 1);
      *flags = OF | NX;
      return 0;
    }
    *v = pack(F, (u64)s, (u64)(ue + F->bias), m - pw((u64)p - 1));
    return 0;
  }
  *v = pack(F, (u64)s, 0, m);
  return 0;
}

/* (-1)^sx X 2^ex + (-1)^sy Y 2^ey as a sign and Q magnitude (N == 0 when the sum is zero). */
static int dsum(int sx, const Big *X, int ex, int sy, const Big *Y, int ey, Mag *m) {
  int e0 = ex < ey ? ex : ey, sg;
  Big a, b;
  big_shl(&a, X, ex - e0); big_shl(&b, Y, ey - e0);
  m->kind = 'q'; m->E = e0;
  if (sx == sy) { big_add(&m->N, &a, &b); sg = sx; }
  else if (big_cmp(&a, &b) >= 0) { big_sub(&m->N, &a, &b); sg = sx; }
  else { big_sub(&m->N, &b, &a); sg = sy; }
  return sg;
}

static void mag_q(Mag *m, u64 N, int E) { m->kind = 'q'; big_set(&m->N, N); m->E = E; }

/* A float magnitude M 2^E at 2^0: (floor, half sign, exact); E >= 0 gives M << E as base and shift. */
static void scaled0(u64 Mn, int E, u64 *base, int *sh, int *h, bool *exact) {
  if (E >= 0) { *base = Mn; *sh = E; *h = -1; *exact = true; return; }
  int r = -E;
  *sh = 0;
  *base = r < 64 ? Mn >> r : 0;
  int half = r - 1 < 64 ? (int)(Mn >> (r - 1) & 1) : 0;
  bool st = r - 1 >= 64 ? Mn != 0 : (Mn & (pw((u64)r - 1) - 1)) != 0;
  *h = half ? st : -1;
  *exact = !half && !st;
}

/* ---------------------------------------------------------------- operations: value and flags */
#define NANFLAG(A, B) (((A).kind == UNAN && (A).s) || ((B).kind == UNAN && (B).s) ? NV : 0)

static int op_add(const Fmt *F, u64 a, u64 b, u64 rm, u64 *v, int *fl, Buf *err) {
  Unp A = unpack(F, a), B = unpack(F, b);
  if (A.kind == UNAN || B.kind == UNAN) { *v = mn_ieee_canon((u64)F->w); *fl = NANFLAG(A, B); return 0; }
  if (A.kind == UINF && B.kind == UINF) {
    if (A.s == B.s) { *v = inf_(F, (u64)A.s); *fl = 0; } else { *v = mn_ieee_canon((u64)F->w); *fl = NV; }
    return 0;
  }
  if (A.kind == UINF || B.kind == UINF) { *v = inf_(F, (u64)(A.kind == UINF ? A.s : B.s)); *fl = 0; return 0; }
  Big X, Y; Mag m;
  big_set(&X, A.M); big_set(&Y, B.M);
  int sg = dsum(A.s, &X, A.E, B.s, &Y, B.E, &m);
  if (big_zero(&m.N)) {
    *v = zero_(F, (u64)(A.s == B.s && A.M == 0 && B.M == 0 ? A.s : rm == 2)); *fl = 0; return 0;
  }
  return round_to(F, sg, &m, rm, v, fl, err);
}

static int op_mul(const Fmt *F, u64 a, u64 b, u64 rm, u64 *v, int *fl, Buf *err) {
  Unp A = unpack(F, a), B = unpack(F, b);
  if (A.kind == UNAN || B.kind == UNAN) { *v = mn_ieee_canon((u64)F->w); *fl = NANFLAG(A, B); return 0; }
  int s = A.s ^ B.s;
  *fl = 0;
  if (A.kind == UINF || B.kind == UINF) {
    if ((A.kind == UNUM && A.M == 0) || (B.kind == UNUM && B.M == 0)) { *v = mn_ieee_canon((u64)F->w); *fl = NV; }
    else *v = inf_(F, (u64)s);
    return 0;
  }
  if (A.M == 0 || B.M == 0) { *v = zero_(F, (u64)s); return 0; }
  Big X, Y; Mag m;
  big_set(&X, A.M); big_set(&Y, B.M);
  m.kind = 'q'; m.E = A.E + B.E; big_mul(&m.N, &X, &Y);
  return round_to(F, s, &m, rm, v, fl, err);
}

static int op_div(const Fmt *F, u64 a, u64 b, u64 rm, u64 *v, int *fl, Buf *err) {
  Unp A = unpack(F, a), B = unpack(F, b);
  if (A.kind == UNAN || B.kind == UNAN) { *v = mn_ieee_canon((u64)F->w); *fl = NANFLAG(A, B); return 0; }
  int s = A.s ^ B.s;
  *fl = 0;
  if (A.kind == UINF) {
    if (B.kind == UINF) { *v = mn_ieee_canon((u64)F->w); *fl = NV; } else *v = inf_(F, (u64)s);
    return 0;
  }
  if (B.kind == UINF) { *v = zero_(F, (u64)s); return 0; }
  if (B.M == 0) {
    if (A.M == 0) { *v = mn_ieee_canon((u64)F->w); *fl = NV; } else { *v = inf_(F, (u64)s); *fl = DZ; }
    return 0;
  }
  if (A.M == 0) { *v = zero_(F, (u64)s); return 0; }
  Mag m; m.kind = 'd'; m.A = A.M; m.B = B.M; m.E = A.E - B.E;
  return round_to(F, s, &m, rm, v, fl, err);
}

static int op_sqrt(const Fmt *F, u64 a, u64 rm, u64 *v, int *fl, Buf *err) {
  Unp A = unpack(F, a);
  *fl = 0;
  if (A.kind == UNAN) { *v = mn_ieee_canon((u64)F->w); *fl = A.s ? NV : 0; return 0; }
  if (A.kind == UINF) { if (A.s) { *v = mn_ieee_canon((u64)F->w); *fl = NV; } else *v = a; return 0; }
  if (A.M == 0) { *v = a; return 0; }
  if (A.s) { *v = mn_ieee_canon((u64)F->w); *fl = NV; return 0; }
  Mag m; m.kind = 's'; m.A = A.M; m.E = A.E;
  return round_to(F, 0, &m, rm, v, fl, err);
}

static int op_fma(const Fmt *F, u64 a, u64 b, u64 c, u64 rm, u64 *v, int *fl, Buf *err) {
  Unp A = unpack(F, a), B = unpack(F, b), C = unpack(F, c);
  bool zi = (A.kind == UINF && B.kind == UNUM && B.M == 0) || (B.kind == UINF && A.kind == UNUM && A.M == 0);
  *fl = 0;
  if (A.kind == UNAN || B.kind == UNAN || C.kind == UNAN) {
    bool sig = (A.kind == UNAN && A.s) || (B.kind == UNAN && B.s) || (C.kind == UNAN && C.s);
    *v = mn_ieee_canon((u64)F->w); *fl = sig || zi ? NV : 0; return 0;
  }
  if (zi) { *v = mn_ieee_canon((u64)F->w); *fl = NV; return 0; }
  int ps = A.s ^ B.s;
  if (A.kind == UINF || B.kind == UINF) {
    if (C.kind == UINF && C.s != ps) { *v = mn_ieee_canon((u64)F->w); *fl = NV; } else *v = inf_(F, (u64)ps);
    return 0;
  }
  if (C.kind == UINF) { *v = inf_(F, (u64)C.s); return 0; }
  Big X, Y, P, Z; Mag m;
  big_set(&X, A.M); big_set(&Y, B.M); big_mul(&P, &X, &Y); big_set(&Z, C.M);
  int sg = dsum(ps, &P, A.E + B.E, C.s, &Z, C.E, &m);
  if (big_zero(&m.N)) { *v = zero_(F, (u64)(ps == C.s && big_zero(&P) && C.M == 0 ? ps : rm == 2)); return 0; }
  return round_to(F, sg, &m, rm, v, fl, err);
}

static int op_to_int(const Fmt *F, u64 a, u64 bits, u64 sgn, u64 rm, u64 *v, int *fl, Buf *err) {
  if (sgn && bits == 0) { mn_printf(err, "ieee: negative shift count"); return -1; }
  u64 mask = pw(bits) - 1, lo = sgn ? 0 - pw(bits - 1) : 0, hi = sgn ? pw(bits - 1) - 1 : mask;
  Unp A = unpack(F, a);
  if (A.kind == UNAN) { *v = hi & mask; *fl = NV; return 0; }
  if (A.kind == UINF) { *v = (A.s ? lo : hi) & mask; *fl = NV; return 0; }
  u64 base, d; int sh, h; bool exact;
  scaled0(A.M, A.E, &base, &sh, &h, &exact);
  if (rnd(base, h, exact, A.s, rm, &d, err)) return -1;
  base += d;
  u64 bl = base ? (u64)(bitlen64(base) + sh) : 0;
  if (A.s && base) {
    int tz = 0; while (!(base >> tz & 1)) tz++;
    bool below = (u64)(sh + tz) < bits - 1;     /* any bit of base << sh below bits - 1 */
    if (!sgn || bl > bits || (bl == bits && below)) { *v = lo & mask; *fl = NV; return 0; }
  } else if (bl > (sgn ? bits - 1 : bits)) { *v = hi & mask; *fl = NV; return 0; }
  u64 low = sh < 64 ? base << sh : 0;
  *v = (A.s ? 0 - low : low) & mask; *fl = exact ? 0 : NX;
  return 0;
}

static int op_round_int(const Fmt *F, u64 a, u64 rm, u64 *v, int *fl, Buf *err) {
  Unp A = unpack(F, a);
  if (A.kind == UNAN) { *v = a | pw((u64)F->p - 2); *fl = A.s ? NV : 0; return 0; }
  if (A.kind == UINF || A.M == 0) { *v = a; *fl = 0; return 0; }
  u64 base, d; int sh, h; bool exact;
  scaled0(A.M, A.E, &base, &sh, &h, &exact);
  if (rnd(base, h, exact, A.s, rm, &d, err)) return -1;
  base += d;
  *fl = exact ? 0 : NX;
  if (base == 0) { *v = zero_(F, (u64)A.s); return 0; }
  Mag m; mag_q(&m, base, sh);
  int f2;
  return round_to(F, A.s, &m, 0, v, &f2, err);
}

static void op_jcvt(u64 a, u64 *v, int *fl) {
  Unp A = unpack(&F64, a);
  if (A.kind != UNUM) { *v = 0; *fl = NV; return; }
  int s = A.s, sh, h; u64 base; bool exact;
  scaled0(A.M, A.E, &base, &sh, &h, &exact);
  u64 bl = base ? (u64)(bitlen64(base) + sh) : 0, low = sh < 64 ? base << sh : 0;
  bool mz = base == 0;
  bool ok = exact && (s ? (bl <= 31 || (bl == 32 && low == (u64)1 << 31)) : bl <= 31) &&
            !(mz && s && A.M != 0) && !(s && A.M == 0);
  *v = ((s ? 0 - low : low) & 0xFFFFFFFFu) | (u64)ok << 32;
  *fl = ok ? 0 : NX;
}

static int op_from_int(const Fmt *F, u64 x, u64 bits, u64 sgn, u64 rm, u64 *v, int *fl, Buf *err) {
  x &= pw(bits) - 1;
  int neg = 0;
  if (sgn) {
    if (bits == 0) { mn_printf(err, "ieee: negative shift count"); return -1; }
    if (bits <= 64 && x >> (bits - 1)) { neg = 1; x = pw(bits) - x; }
  }
  if (x == 0) { *v = zero_(F, 0); *fl = 0; return 0; }
  Mag m; mag_q(&m, x, 0);
  return round_to(F, neg, &m, rm, v, fl, err);
}

static const Fmt *getfmt(u64 f, Buf *err) {
  if (f == 32) return &F32;
  if (f == 64) return &F64;
  mn_printf(err, "ieee: format %llu", (unsigned long long)f);
  return NULL;
}

static int op_convert(u64 to, u64 frm, u64 a, u64 rm, u64 *v, int *fl, Buf *err) {
  const Fmt *R = getfmt(frm, err), *T;
  if (!R) return -1;
  Unp A = unpack(R, a);
  *fl = 0;
  if (A.kind == UNAN) { *v = mn_ieee_canon(to); *fl = A.s ? NV : 0; return 0; }
  if (!(T = getfmt(to, err))) return -1;
  if (A.kind == UINF) { *v = inf_(T, (u64)A.s); return 0; }
  if (A.M == 0) { *v = zero_(T, (u64)A.s); return 0; }
  Mag m; mag_q(&m, A.M, A.E);
  return round_to(T, A.s, &m, rm, v, fl, err);
}

static int compare(const Fmt *F, u64 a, u64 b) {   /* -1, 0, 1, or 2 when unordered */
  if (is_nan(F, a) || is_nan(F, b)) return 2;
  u64 sa, ea, fa, sb, eb, fb;
  fields(F, a, &sa, &ea, &fa); fields(F, b, &sb, &eb, &fb);
  i64 x = (i64)(ea << (F->p - 1) | fa), y = (i64)(eb << (F->p - 1) | fb);
  if (sa) x = -x;
  if (sb) y = -y;
  return (x > y) - (x < y);
}

static void op_minmax(const Fmt *F, u64 a, u64 b, bool want_max, u64 *v, int *fl) {
  bool na = is_nan(F, a), nb = is_nan(F, b);
  *fl = is_snan(F, a) || is_snan(F, b) ? NV : 0;
  if (na && nb) { *v = mn_ieee_canon((u64)F->w); return; }
  if (na || nb) { *v = na ? b : a; return; }
  int c = compare(F, a, b);
  if (c == 0) {
    u64 sa = a >> (F->w - 1) & 1, sb = b >> (F->w - 1) & 1;
    *v = (want_max ? sa <= sb : sa >= sb) ? a : b;
    return;
  }
  *v = (c > 0) == want_max ? a : b;
}

static u64 op_classify(const Fmt *F, u64 a) {
  Unp A = unpack(F, a);
  u64 s, ex, fr; fields(F, a, &s, &ex, &fr);
  if (A.kind == UNAN) return A.s ? 1 << 8 : 1 << 9;
  if (A.kind == UINF) return s ? 1 << 0 : 1 << 7;
  if (A.M == 0) return s ? 1 << 3 : 1 << 4;
  if (ex == 0) return s ? 1 << 2 : 1 << 5;
  return s ? 1 << 1 : 1 << 6;
}

static void op_prop(const Fmt *F, u64 a, u64 b, u64 *v, int *fl) {
  u64 m = pw((u64)F->w) - 1, q = pw((u64)F->p - 2);
  *fl = 0;
  if (is_snan(F, a)) { *v = (a | q) & m; *fl = NV; }
  else if (is_snan(F, b)) { *v = (b | q) & m; *fl = NV; }
  else if (is_nan(F, a)) *v = a & m;
  else if (is_nan(F, b)) *v = b & m;
  else *v = mn_ieee_canon((u64)F->w);
}

static const char *const OPS[] = {"fadd", "fsub", "fmul", "fdiv", "fsqrt", "fma", "f2i", "i2f", "f2f", "feq", "flt",
                                  "fle", "fmin", "fmax", "fclass", "fprop", "fisnan", "fissnan", "frint", "fjcvt",
                                  "fbox", "funbox"};
static const int ARITY[] = {4, 4, 4, 4, 3, 5, 5, 5, 4, 3, 3, 3, 3, 3, 2, 3, 2, 2, 3, 2, 2, 2};

int mn_ieee_arity(const char *f) {
  for (size_t i = 0; i < sizeof OPS / sizeof *OPS; i++) if (!strcmp(f, OPS[i])) return ARITY[i];
  return -1;
}

int mn_ieee_call(const char *name, bool exc, const u64 *x, int n, u64 *r, Buf *err) {
  const char *pre = exc ? "fexc." : "";
  int ar = mn_ieee_arity(name);
  if (ar < 0) { mn_printf(err, "ieee: unknown operation %s%s", pre, name); return -1; }
  if (n != ar) { mn_printf(err, "ieee: %s%s takes %d arguments", pre, name, ar); return -1; }
  if (strcmp(name, "f2f") && x[0] != 32 && x[0] != 64) {
    mn_printf(err, "ieee: %s%s: format %llu", pre, name, (unsigned long long)x[0]); return -1;
  }
  const Fmt *F = x[0] == 32 ? &F32 : &F64;
  u64 v = 0; int fl = 0, st = 0;
  if (!strcmp(name, "fadd")) st = op_add(F, x[1], x[2], x[3], &v, &fl, err);
  else if (!strcmp(name, "fsub")) st = op_add(F, x[1], x[2] ^ pw((u64)F->w - 1), x[3], &v, &fl, err);
  else if (!strcmp(name, "fmul")) st = op_mul(F, x[1], x[2], x[3], &v, &fl, err);
  else if (!strcmp(name, "fdiv")) st = op_div(F, x[1], x[2], x[3], &v, &fl, err);
  else if (!strcmp(name, "fsqrt")) st = op_sqrt(F, x[1], x[2], &v, &fl, err);
  else if (!strcmp(name, "fma")) st = op_fma(F, x[1], x[2], x[3], x[4], &v, &fl, err);
  else if (!strcmp(name, "f2i")) st = op_to_int(F, x[1], x[2], x[3], x[4], &v, &fl, err);
  else if (!strcmp(name, "i2f")) st = op_from_int(F, x[1], x[2], x[3], x[4], &v, &fl, err);
  else if (!strcmp(name, "f2f")) st = op_convert(x[0], x[1], x[2], x[3], &v, &fl, err);
  else if (!strcmp(name, "feq") || !strcmp(name, "flt") || !strcmp(name, "fle")) {
    int c = compare(F, x[1], x[2]);
    if (name[1] == 'e') { v = c == 0; fl = is_snan(F, x[1]) || is_snan(F, x[2]) ? NV : 0; }
    else if (name[2] == 't') { v = c == -1; fl = c == 2 ? NV : 0; }
    else { v = c != 2 && c <= 0; fl = c == 2 ? NV : 0; }
  } else if (!strcmp(name, "fmin") || !strcmp(name, "fmax")) op_minmax(F, x[1], x[2], name[2] == 'a', &v, &fl);
  else if (!strcmp(name, "fclass")) v = op_classify(F, x[1]);
  else if (!strcmp(name, "fprop")) op_prop(F, x[1], x[2], &v, &fl);
  else if (!strcmp(name, "fisnan")) v = is_nan(F, x[1]);
  else if (!strcmp(name, "fissnan")) v = is_snan(F, x[1]);
  else if (!strcmp(name, "frint")) st = op_round_int(F, x[1], x[2], &v, &fl, err);
  else if (!strcmp(name, "fjcvt")) op_jcvt(x[1], &v, &fl);
  else if (!strcmp(name, "fbox")) v = F->w == 32 ? (x[1] & 0xFFFFFFFFu) | 0xFFFFFFFF00000000u : x[1];
  else v = F->w == 64 ? x[1] : x[1] >> 32 == 0xFFFFFFFFu ? x[1] & 0xFFFFFFFFu : 0x7FC00000u;
  if (st) return -1;
  *r = exc ? (u64)fl : v;
  return 0;
}
