/* smt.c – the SMT-LIB2 export of a statement's meaning (docs/SIMULATE.md 6).
 *
 * Layer: port L5. A mirror of ports/python/fiat/smt.py, term for term, so the text is byte-identical:
 * the bound IR runs symbolically; inputs are declared constants; every compound term gets a name
 * (`(define-fun t.N () SORT TERM)`), the same sort and text always the same name, numbered in the order
 * terms are built. C leaves the order of argument evaluation open, so every call that builds a term
 * is its own statement, in Python's left-to-right order.
 * A value (SV) is a 64-bit constant or the name of a (_ BitVec 64) term; a Bool is "true", "false" or
 * a name. Errors longjmp to L->jb (mn_fail); an operation the interpreter faults on longjmps to
 * X.fault and exports as a fresh undef.N. Strings live in L->tmp. */
#include "fp_internal.h"

typedef struct { bool k; u64 v; const char *t; } SV;
#define M64 (~(u64)0)
static const char BV[] = "(_ BitVec 64)", B8[] = "(_ BitVec 8)", MEMS[] = "(Array (_ BitVec 64) (_ BitVec 8))";
static const char *const RMS[] = {"RNE", "RTZ", "RTN", "RTP", "RNA"};

typedef struct { int f; u64 i; SV v; } RE;
typedef struct { int s; SV v; } SE;
typedef struct { const char *name; SV v; } TE;
typedef struct { VEC(RE) R; VEC(SE) S; VEC(TE) T; const char *mem; bool has_npc; SV npc; SV trap; } State;
typedef struct { int f; u64 i; } RK;

typedef struct {
  MnLib *L; Arena *a; u64 here, size;
  Buf lines; int n, undefs; bool fp;
  MMap names; VEC(const char *) nm;              /* (sort, term) -> name */
  MMap inputs;                                   /* input key -> name index */
  VEC(const char *) traps;
  VEC(RK) wrote_r; VEC(int) wrote_s;
  bool stored;
  jmp_buf *fault;
} X;

static SV K(u64 v) { SV r = {true, v, NULL}; return r; }
static SV N(const char *t) { SV r = {false, 0, t}; return r; }
static bool sv_eq(SV a, SV b) { return a.k == b.k && (a.k ? a.v == b.v : !strcmp(a.t, b.t)); }
static bool is(const char *c, const char *w) { return !strcmp(c, w); }

static const char *S(X *x, const char *f, ...) FP_PRINTF(2, 3);
static const char *S(X *x, const char *f, ...) {
  va_list a, c;
  va_start(a, f); va_copy(c, a);
  int n = vsnprintf(NULL, 0, f, a);
  va_end(a);
  char *r = grab(x->a, (size_t)n + 1);
  vsnprintf(r, (size_t)n + 1, f, c);
  va_end(c);
  return r;
}

static const char *bvw(X *x, u64 v, int w) {
  u64 m = w >= 64 ? M64 : ((u64)1 << w) - 1;
  v &= m;
  if (w % 4 == 0) return S(x, "#x%0*llx", w / 4, (unsigned long long)v);
  char *r = grab(x->a, (size_t)w + 3);
  r[0] = '#'; r[1] = 'b';
  for (int i = 0; i < w; i++) r[2 + i] = (char)('0' + (v >> (w - 1 - i) & 1));
  return r;
}
static const char *bv(X *x, u64 v) { return bvw(x, v, 64); }
static const char *T(X *x, SV v) { return v.k ? bv(x, v.v) : v.t; }

static void line(X *x, const char *s) { buf_puts(&x->lines, s); buf_puts(&x->lines, "\n"); }

static const char *name(X *x, const char *sort, const char *term) {
  const char *key = S(x, "%s\x01%s", sort, term);
  u64 i;
  if (mmap_get(&x->names, key, &i)) return x->nm.v[i];
  x->n++;
  const char *nm = S(x, "t.%d", x->n);
  line(x, S(x, "(define-fun %s () %s %s)", nm, sort, term));
  *VEC_PUSH(x->nm) = nm;
  mmap_put(&x->names, key, (u64)(x->nm.n - 1));
  return nm;
}

static const char *declare(X *x, const char *nm, const char *sort) { line(x, S(x, "(declare-const %s %s)", nm, sort)); return nm; }
static SV undef(X *x) { x->undefs++; return N(declare(x, S(x, "undef.%d", x->undefs), BV)); }
static SV mk(X *x, const char *term) { return N(name(x, BV, term)); }
static const char *mkb(X *x, const char *term) { return name(x, "Bool", term); }

static SV b2v(X *x, const char *c) {
  if (is(c, "true")) return K(1);
  if (is(c, "false")) return K(0);
  return mk(x, S(x, "(ite %s %s %s)", c, bv(x, 1), bv(x, 0)));
}

static SV ite(X *x, const char *c, SV a, SV b) {
  if (sv_eq(a, b)) return a;
  if (is(c, "true")) return a;
  if (is(c, "false")) return b;
  return mk(x, S(x, "(ite %s %s %s)", c, T(x, a), T(x, b)));
}

static const char *nz(X *x, SV v) {
  if (v.k) return v.v ? "true" : "false";
  return mkb(x, S(x, "(distinct %s %s)", v.t, bv(x, 0)));
}

static const char *eqb(X *x, SV a, SV b) {
  if (a.k && b.k) return a.v == b.v ? "true" : "false";
  return mkb(x, S(x, "(= %s %s)", T(x, a), T(x, b)));
}

static const char *notb(X *x, const char *c) {
  if (is(c, "true")) return "false";
  if (is(c, "false")) return "true";
  return mkb(x, S(x, "(not %s)", c));
}

static const char *andor(X *x, bool and_, const char **cs, int n) {
  const char *keep[8]; int k = 0;
  const char *unit = and_ ? "true" : "false", *zero = and_ ? "false" : "true";
  for (int i = 0; i < n; i++) if (!is(cs[i], unit)) keep[k++] = cs[i];
  for (int i = 0; i < k; i++) if (is(keep[i], zero)) return zero;
  if (!k) return unit;
  if (k == 1) return keep[0];
  Buf b = {0};
  buf_puts(&b, and_ ? "(and" : "(or");
  for (int i = 0; i < k; i++) { buf_puts(&b, " "); buf_puts(&b, keep[i]); }
  buf_puts(&b, ")");
  const char *r = mkb(x, b.d);
  free(b.d);
  return r;
}
static const char *and2(X *x, const char *a, const char *b) { const char *c[2] = {a, b}; return andor(x, true, c, 2); }
static const char *or2(X *x, const char *a, const char *b) { const char *c[2] = {a, b}; return andor(x, false, c, 2); }
static const char *and3(X *x, const char *a, const char *b, const char *d) { const char *c[3] = {a, b, d}; return andor(x, true, c, 3); }
static const char *or3(X *x, const char *a, const char *b, const char *d) { const char *c[3] = {a, b, d}; return andor(x, false, c, 3); }

static const char *input(X *x, const char *key, const char *nm, const char *sort) {
  u64 i;
  if (mmap_get(&x->inputs, key, &i)) return x->nm.v[i];
  declare(x, nm, sort);
  *VEC_PUSH(x->nm) = nm;
  mmap_put(&x->inputs, key, (u64)(x->nm.n - 1));
  return nm;
}

static SV reg(X *x, State *st, int f, u64 i) {
  for (i64 k = 0; k < st->R.n; k++) if (st->R.v[k].f == f && st->R.v[k].i == i) return st->R.v[k].v;
  const char *fn = x->L->files.v[f].name;
  const char *nm = S(x, "in.r.%s.%llu", fn, (unsigned long long)i);
  SV v = N(input(x, S(x, "r\x01%s", nm), nm, BV));
  RE *e = VEC_PUSH(st->R); e->f = f; e->i = i; e->v = v;
  return v;
}

static SV reg_named(X *x, State *st, const char *f, u64 i) {
  if (!mn_known_file(x->L, f, i)) mn_fail(x->L, "cannot compile ? (unknown register or state)");
  return reg(x, st, mn_file_index(x->L, f), i);
}

static SV scalar(X *x, State *st, int s) {
  for (i64 k = 0; k < st->S.n; k++) if (st->S.v[k].s == s) return st->S.v[k].v;
  const char *nm = S(x, "in.s.%s", x->L->scalars.v[s].name);
  SV v = N(input(x, S(x, "s\x01%s", nm), nm, BV));
  SE *e = VEC_PUSH(st->S); e->s = s; e->v = v;
  return v;
}

static const char *memory(X *x, State *st) {
  if (!st->mem) st->mem = input(x, "mem", "in.mem", MEMS);
  return st->mem;
}

static void set_r(State *st, int f, u64 i, SV v) {
  for (i64 k = 0; k < st->R.n; k++) if (st->R.v[k].f == f && st->R.v[k].i == i) { st->R.v[k].v = v; return; }
  RE *e = VEC_PUSH(st->R); e->f = f; e->i = i; e->v = v;
}
static void set_s(State *st, int s, SV v) {
  for (i64 k = 0; k < st->S.n; k++) if (st->S.v[k].s == s) { st->S.v[k].v = v; return; }
  SE *e = VEC_PUSH(st->S); e->s = s; e->v = v;
}
static void set_t(State *st, const char *n, SV v) {
  for (i64 k = 0; k < st->T.n; k++) if (!strcmp(st->T.v[k].name, n)) { st->T.v[k].v = v; return; }
  TE *e = VEC_PUSH(st->T); e->name = n; e->v = v;
}
static bool get_t(State *st, const char *n, SV *v) {
  for (i64 k = 0; k < st->T.n; k++) if (!strcmp(st->T.v[k].name, n)) { *v = st->T.v[k].v; return true; }
  return false;
}

static void st_copy(State *d, const State *s) {
  memset(d, 0, sizeof *d);
  for (i64 k = 0; k < s->R.n; k++) *VEC_PUSH(d->R) = s->R.v[k];
  for (i64 k = 0; k < s->S.n; k++) *VEC_PUSH(d->S) = s->S.v[k];
  for (i64 k = 0; k < s->T.n; k++) *VEC_PUSH(d->T) = s->T.v[k];
  d->mem = s->mem; d->has_npc = s->has_npc; d->npc = s->npc; d->trap = s->trap;
}
static void st_free(State *s) { free(s->R.v); free(s->S.v); free(s->T.v); }

/* ---------------------------------------------------------------- integer operations */
static SV binop(X *x, const char *o, SV a, SV b) {
  if (a.k && b.k) {
    u64 v; Buf err = {0};
    int r = mn_binop(o, a.v, b.v, &v, &err);
    free(err.d);
    if (r < 0) mn_fail(x->L, "bad operator %s", o);
    return r ? undef(x) : K(v);
  }
  const char *A = T(x, a), *B = T(x, b);
  static const char *const ops[][2] = {{"+", "bvadd"}, {"-", "bvsub"}, {"*", "bvmul"}, {"&", "bvand"}, {"|", "bvor"},
                                       {"^", "bvxor"}, {"<<", "bvshl"}, {">>", "bvashr"}};
  for (int i = 0; i < 8; i++) if (is(o, ops[i][0])) return mk(x, S(x, "(%s %s %s)", ops[i][1], A, B));
  static const char *const cmp[][2] = {{"==", "="}, {"!=", "distinct"}, {"<", "bvslt"}, {"<=", "bvsle"}, {">", "bvsgt"}, {">=", "bvsge"}};
  for (int i = 0; i < 6; i++) if (is(o, cmp[i][0])) return b2v(x, mkb(x, S(x, "(%s %s %s)", cmp[i][1], A, B)));
  if (is(o, "/") || is(o, "%")) {
    SV q = mk(x, S(x, "(%s %s %s)", is(o, "/") ? "bvsdiv" : "bvsrem", A, B));
    const char *c = eqb(x, b, K(0));
    SV u = undef(x);
    return ite(x, c, u, q);
  }
  mn_fail(x->L, "bad operator %s", o);
}
static SV bin(X *x, const char *o, SV a, u64 b) { return binop(x, o, a, K(b)); }

static SV unop(X *x, const char *o, SV a) {
  if (a.k) return K(mn_unop(o, a.v));
  if (is(o, "-")) return mk(x, S(x, "(bvneg %s)", a.t));
  if (is(o, "~")) return mk(x, S(x, "(bvnot %s)", a.t));
  return b2v(x, mkb(x, S(x, "(= %s %s)", a.t, bv(x, 0))));
}

static u64 cnst(X *x, SV v, const char *what) {
  if (!v.k) mn_fail(x->L, "SMT: %s must be a constant", what);
  return v.v;
}

static SV ext(X *x, bool sext, u64 n, SV v) {
  if (n == 64) return v;
  if (n == 0) return K(0);
  return mk(x, S(x, "((_ %s_extend %llu) ((_ extract %llu 0) %s))", sext ? "sign" : "zero", (unsigned long long)(64 - n),
                 (unsigned long long)(n - 1), T(x, v)));
}

static SV call(X *x, State *st, const char *f, SV *a, int n);
static SV lshr(X *x, SV v, SV k) { SV a[2] = {v, k}; return call(x, NULL, "lshr", a, 2); }
static SV bitmasks(X *x, SV *a);
static void fp_compute(X *x, const char *f, SV *a, int n, SV *v, SV *fl);

static SV call(X *x, State *st, const char *f, SV *a, int n) {
  bool allk = strcmp(f, "load") != 0;
  for (int i = 0; i < n; i++) if (!a[i].k) allk = false;
  if (allk) {
    u64 v[8], r; Buf err = {0};
    for (int i = 0; i < n && i < 8; i++) v[i] = a[i].v;
    int s = mn_call(f, v, n, &r, &err);
    free(err.d);
    return s ? undef(x) : K(r);
  }
  const char *t[8];
  for (int i = 0; i < n && i < 8; i++) t[i] = T(x, a[i]);
  if (is(f, "sext") || is(f, "zext")) {
    bool sx = is(f, "sext");
    if (a[0].k) {
      u64 w = a[0].v;
      if ((sx && !(1 <= w && w <= 64)) || w > 64) return undef(x);
      return ext(x, sx, w, a[1]);
    }
    if (!sx) {
      const char *c = mkb(x, S(x, "(bvuge %s %s)", t[0], bv(x, 64)));
      SV s1 = binop(x, "<<", K(1), a[0]);
      SV s2 = bin(x, "-", s1, 1);
      SV s3 = binop(x, "&", a[1], s2);
      return ite(x, c, a[1], s3);
    }
    SV sh = binop(x, "-", K(64), a[0]);
    SV l = binop(x, "<<", a[1], sh);
    return binop(x, ">>", l, sh);
  }
  if (is(f, "ult") || is(f, "ule")) return b2v(x, mkb(x, S(x, "(bv%s %s %s)", f, t[0], t[1])));
  if (is(f, "lshr")) return mk(x, S(x, "(bvlshr %s %s)", t[0], t[1]));
  if (is(f, "udiv") || is(f, "urem")) {
    SV q = mk(x, S(x, "(bv%s %s %s)", f, t[0], t[1]));
    const char *c = eqb(x, a[1], K(0));
    SV u = undef(x);
    return ite(x, c, u, q);
  }
  if (is(f, "mulh") || is(f, "mulhu") || is(f, "mulhsu")) {
    const char *p = is(f, "mulhu") ? "zero" : "sign", *q = is(f, "mulh") ? "sign" : "zero";
    return mk(x, S(x, "((_ extract 127 64) (bvmul ((_ %s_extend 64) %s) ((_ %s_extend 64) %s)))", p, t[0], q, t[1]));
  }
  if (is(f, "udiv128") || is(f, "urem128") || is(f, "sdiv128") || is(f, "srem128")) {
    const char *op = is(f, "udiv128") ? "bvudiv" : is(f, "urem128") ? "bvurem" : is(f, "sdiv128") ? "bvsdiv" : "bvsrem";
    SV q = mk(x, S(x, "((_ extract 63 0) (%s (concat %s %s) ((_ %s_extend 64) %s)))", op, t[0], t[1], f[0] == 's' ? "sign" : "zero", t[2]));
    const char *c = eqb(x, a[2], K(0));
    SV u = undef(x);
    return ite(x, c, u, q);
  }
  if (is(f, "load")) {
    u64 w = cnst(x, a[0], "the width of load");
    const char *mem = memory(x, st);
    int np = w < 8 ? (int)w : 8;
    const char *parts[8];
    for (int k = 0; k < np; k++) {
      SV ad = bin(x, "+", a[1], (u64)k);
      parts[k] = name(x, B8, S(x, "(select %s %s)", mem, T(x, ad)));
    }
    if (!np) return K(0);
    const char *v;
    if (np == 1) v = parts[0];
    else {
      Buf b = {0};
      buf_puts(&b, "(concat");
      for (int k = np - 1; k >= 0; k--) { buf_puts(&b, " "); buf_puts(&b, parts[k]); }
      buf_puts(&b, ")");
      v = name(x, S(x, "(_ BitVec %d)", 8 * np), b.d);
      free(b.d);
    }
    return np == 8 ? N(v) : mk(x, S(x, "((_ zero_extend %d) %s)", 64 - 8 * np, v));
  }
  if (is(f, "clz") || is(f, "ctz")) {
    SV v = K(64);
    for (int k = 63; k >= 0; k--) {
      int i = is(f, "clz") ? 63 - k : k;
      const char *c = mkb(x, S(x, "(= ((_ extract %d %d) %s) #b1)", i, i, t[0]));
      v = ite(x, c, K((u64)k), v);
    }
    return v;
  }
  if (is(f, "cpop")) {
    Buf b = {0};
    buf_puts(&b, "(bvadd");
    for (int i = 0; i < 64; i++) mn_printf(&b, " ((_ zero_extend 63) ((_ extract %d %d) %s))", i, i, t[0]);
    buf_puts(&b, ")");
    SV r = mk(x, b.d);
    free(b.d);
    return r;
  }
  if (is(f, "clmul") || is(f, "clmulh") || is(f, "clmulr")) {
    const char *w = name(x, "(_ BitVec 128)", S(x, "((_ zero_extend 64) %s)", t[0]));
    const char *acc = "(_ bv0 128)";
    for (int i = 0; i < 64; i++)
      acc = name(x, "(_ BitVec 128)", S(x, "(bvxor %s (ite (= ((_ extract %d %d) %s) #b1) (bvshl %s (_ bv%d 128)) (_ bv0 128)))",
                                         acc, i, i, t[1], w, i));
    int hi = is(f, "clmul") ? 63 : is(f, "clmulh") ? 127 : 126, lo = is(f, "clmul") ? 0 : is(f, "clmulh") ? 64 : 63;
    return mk(x, S(x, "((_ extract %d %d) %s)", hi, lo, acc));
  }
  if (is(f, "crc32")) {
    u64 nb = cnst(x, a[3], "the byte count of crc32");
    if (nb > (u64)1 << 20) return undef(x);
    SV acc = bin(x, "&", a[1], 0xFFFFFFFFu);
    for (u64 k = 0; k < 8 * nb; k++) {
      if (k < 64) {
        SV s = lshr(x, a[2], K(k));
        SV b = bin(x, "&", s, 1);
        acc = binop(x, "^", acc, b);
      }
      SV s = lshr(x, acc, K(1));
      SV lo = bin(x, "&", acc, 1);
      const char *c = nz(x, lo);
      SV p = ite(x, c, a[0], K(0));
      acc = binop(x, "^", s, p);
    }
    return acc;
  }
  if (is(f, "fits")) {
    u64 w = cnst(x, a[0], "the width of fits");
    if (w == 0) return undef(x);
    if (w >= 64) return K(1);
    SV e = ext(x, true, w, a[1]);
    return b2v(x, eqb(x, e, a[1]));
  }
  if (is(f, "decodebitmasks")) return bitmasks(x, a);
  bool exc = !strncmp(f, "fexc.", 5);
  if (exc || mn_ieee_arity(f) >= 0) {
    jmp_buf jb, *outer = x->fault;
    x->fault = &jb;
    SV v, fl;
    if (setjmp(jb)) { x->fault = outer; return undef(x); }
    fp_compute(x, exc ? f + 5 : f, a, n, &v, &fl);
    x->fault = outer;
    return exc ? fl : v;
  }
  mn_fail(x->L, "%s", f);
}

/* decodebitmasks(N, immr, imms), not all constant: a case per element size. */
static SV bitmasks(X *x, SV *a) {
  SV Nn = a[0], immr = a[1], imms = a[2];
  SV bad = undef(x);
  SV cases[6];
  for (int L = 1; L <= 6; L++) {
    u64 levels = ((u64)1 << L) - 1, esize = (u64)1 << L;
    SV Sv = bin(x, "&", imms, levels);
    SV R = bin(x, "&", immr, levels);
    SV s1 = bin(x, "+", Sv, 1);
    SV s2 = binop(x, "<<", K(1), s1);
    SV welem = bin(x, "-", s2, 1);
    u64 emask = esize == 64 ? M64 : ((u64)1 << esize) - 1;
    SV l = lshr(x, welem, R);
    SV d = binop(x, "-", K(esize), R);
    SV h = binop(x, "<<", welem, d);
    SV o = binop(x, "|", l, h);
    SV rot = bin(x, "&", o, emask);
    u64 rep = 0;
    for (u64 k = 0; k < 64; k += esize) rep |= (u64)1 << k;
    const char *c = eqb(x, Sv, K(levels));
    SV m = bin(x, "*", rot, rep);
    cases[L - 1] = ite(x, c, bad, m);
  }
  SV v = bad;
  for (int L = 1; L <= 5; L++) {
    SV ni = unop(x, "~", imms);
    SV b = bin(x, "&", ni, (u64)1 << L);
    const char *c = nz(x, b);
    v = ite(x, c, cases[L - 1], v);
  }
  const char *c1 = eqb(x, Nn, K(1));
  const char *c0 = eqb(x, Nn, K(0));
  SV in = ite(x, c0, v, bad);
  return ite(x, c1, cases[5], in);
}

/* ---------------------------------------------------------------- expressions and statements */
static SV ex(X *x, State *st, const MX *e) {
  switch (e->k) {
  case 'k': return K(e->n);
  case 'p': return K(x->here);
  case 'n': return K(x->here + x->size);
  case 't': { SV v; return get_t(st, e->s, &v) ? v : K(0); }
  case 's': {
    int s = mn_scalar_index(x->L, e->s);
    if (s < 0) mn_fail(x->L, "cannot compile ? (unknown register or state)");
    return scalar(x, st, s);
  }
  case 'r': {
    SV v = reg_named(x, st, e->s, e->n);
    if (e->lo == 0 && e->bits == 64) return v;
    SV s = lshr(x, v, K((u64)e->lo));
    return bin(x, "&", s, e->bits >= 64 ? M64 : ((u64)1 << e->bits) - 1);
  }
  case 'x': return undef(x);
  case 'u': { SV a = ex(x, st, e->a); return unop(x, e->s, a); }
  case 'b': { SV a = ex(x, st, e->a); SV b = ex(x, st, e->b); return binop(x, e->s, a, b); }
  case 'c': {
    SV a[8];
    for (int i = 0; i < e->na && i < 8; i++) a[i] = ex(x, st, e->args[i]);
    return call(x, st, e->s, a, e->na);
  }
  default: mn_fail(x->L, "cannot compile ? (unknown register or state)");
  }
}

static void store(X *x, State *st, SV n, SV a, SV v) {
  u64 w = cnst(x, n, "the width of store");
  const char *mem = memory(x, st);
  for (u64 k = 0; k < w; k++) {
    const char *byte = k < 8 ? name(x, B8, S(x, "((_ extract %llu %llu) %s)", (unsigned long long)(8 * k + 7),
                                             (unsigned long long)(8 * k), T(x, v)))
                             : bvw(x, 0, 8);
    SV ad = bin(x, "+", a, k);
    mem = name(x, MEMS, S(x, "(store %s %s %s)", mem, T(x, ad), byte));
  }
  st->mem = mem;
  x->stored = true;
}

static int cmp_rk(const void *a, const void *b) {
  const RK *p = a, *q = b;
  if (p->f != q->f) return p->f < q->f ? -1 : 1;
  return p->i < q->i ? -1 : p->i > q->i;
}
static int cmp_int(const void *a, const void *b) { int p = *(const int *)a, q = *(const int *)b; return (p > q) - (p < q); }
static int cmp_str(const void *a, const void *b) { return strcmp(*(const char *const *)a, *(const char *const *)b); }

static void merge(X *x, State *st, const char *c, State *th, State *el) {
  SV pcn = K(x->here + x->size);
  SV a = th->has_npc ? th->npc : pcn, b = el->has_npc ? el->npc : pcn;
  if (!th->has_npc && !el->has_npc) st->has_npc = false;
  else { st->npc = ite(x, c, a, b); st->has_npc = true; }
  st->trap = ite(x, c, th->trap, el->trap);
  VEC(RK) rk = {0};
  for (int s = 0; s < 2; s++) {
    State *z = s ? el : th;
    for (i64 k = 0; k < z->R.n; k++) {
      bool have = false;
      for (i64 j = 0; j < rk.n; j++) if (rk.v[j].f == z->R.v[k].f && rk.v[j].i == z->R.v[k].i) have = true;
      if (!have) { RK *r = VEC_PUSH(rk); r->f = z->R.v[k].f; r->i = z->R.v[k].i; }
    }
  }
  if (rk.n) qsort(rk.v, (size_t)rk.n, sizeof *rk.v, cmp_rk);
  for (i64 j = 0; j < rk.n; j++) {
    SV p = reg(x, th, rk.v[j].f, rk.v[j].i);
    SV q = reg(x, el, rk.v[j].f, rk.v[j].i);
    set_r(st, rk.v[j].f, rk.v[j].i, ite(x, c, p, q));
  }
  free(rk.v);
  VEC(int) sk = {0};
  for (int s = 0; s < 2; s++) {
    State *z = s ? el : th;
    for (i64 k = 0; k < z->S.n; k++) {
      bool have = false;
      for (i64 j = 0; j < sk.n; j++) if (sk.v[j] == z->S.v[k].s) have = true;
      if (!have) *VEC_PUSH(sk) = z->S.v[k].s;
    }
  }
  if (sk.n) qsort(sk.v, (size_t)sk.n, sizeof *sk.v, cmp_int);
  for (i64 j = 0; j < sk.n; j++) {
    SV p = scalar(x, th, sk.v[j]);
    SV q = scalar(x, el, sk.v[j]);
    set_s(st, sk.v[j], ite(x, c, p, q));
  }
  free(sk.v);
  VEC(const char *) tk = {0};
  for (int s = 0; s < 2; s++) {
    State *z = s ? el : th;
    for (i64 k = 0; k < z->T.n; k++) {
      bool have = false;
      for (i64 j = 0; j < tk.n; j++) if (!strcmp(tk.v[j], z->T.v[k].name)) have = true;
      if (!have) *VEC_PUSH(tk) = z->T.v[k].name;
    }
  }
  if (tk.n) qsort(tk.v, (size_t)tk.n, sizeof *tk.v, cmp_str);
  for (i64 j = 0; j < tk.n; j++) {
    SV p = K(0), q = K(0);
    get_t(th, tk.v[j], &p); get_t(el, tk.v[j], &q);
    set_t(st, tk.v[j], ite(x, c, p, q));
  }
  free(tk.v);
  bool differ = (th->mem == NULL) != (el->mem == NULL) || (th->mem && strcmp(th->mem, el->mem));
  if (differ) {
    const char *p = memory(x, th);
    const char *q = memory(x, el);
    st->mem = name(x, MEMS, S(x, "(ite %s %s %s)", c, p, q));
  } else {
    st->mem = th->mem;  // both arms may store the same term: the store still happened
  }
}

static void body(X *x, State *st, MBody b) {
  for (int k = 0; k < b.n; k++) {
    const MS *s = b.v[k];
    switch (s->k) {
    case 'T': {
      i64 j;
      for (j = 0; j < x->traps.n; j++) if (!strcmp(x->traps.v[j], s->s)) break;
      if (j == x->traps.n) *VEC_PUSH(x->traps) = s->s;
      st->trap = K((u64)j + 1);
      break;
    }
    case 'S': { SV n = ex(x, st, s->e); SV a = ex(x, st, s->e2); SV v = ex(x, st, s->e3); store(x, st, n, a, v); break; }
    case 'I': {
      SV cv = ex(x, st, s->e);
      const char *c = nz(x, cv);
      if (is(c, "true")) body(x, st, s->th);
      else if (is(c, "false")) body(x, st, s->el);
      else {
        State th, el;
        st_copy(&th, st); st_copy(&el, st);
        body(x, &th, s->th);
        body(x, &el, s->el);
        merge(x, st, c, &th, &el);
        st_free(&th); st_free(&el);
      }
      break;
    }
    case 'P': st->npc = ex(x, st, s->e); st->has_npc = true; break;
    case 'M': { SV v = ex(x, st, s->e); set_t(st, s->s, v); break; }
    case 'W': {
      SV v = ex(x, st, s->e);
      int si = mn_scalar_index(x->L, s->s);
      if (si < 0) mn_fail(x->L, "cannot compile ? (unknown register or state)");
      u64 bits = x->L->scalars.v[si].bits;
      set_s(st, si, bin(x, "&", v, bits >= 64 ? M64 : ((u64)1 << bits) - 1));
      bool have = false;
      for (i64 j = 0; j < x->wrote_s.n; j++) if (x->wrote_s.v[j] == si) have = true;
      if (!have) *VEC_PUSH(x->wrote_s) = si;
      break;
    }
    case 'R': {
      SV v = ex(x, st, s->e);
      int f = mn_file_index(x->L, s->s);
      if (f < 0) mn_fail(x->L, "cannot compile ? (unknown register or state)");
      u64 mask = s->bits >= 64 ? M64 : ((u64)1 << s->bits) - 1;
      SV nv;
      if (s->lo == 0 && s->bits == 64) nv = v;
      else if (!strcmp(s->mode, "zext")) { SV m = bin(x, "&", v, mask); nv = bin(x, "<<", m, (u64)s->lo); }
      else if (!strcmp(s->mode, "sext")) nv = ext(x, true, (u64)s->bits, v);
      else {
        u64 mk_ = s->lo >= 64 ? 0 : mask << s->lo;
        SV o = reg_named(x, st, s->s, s->idx);
        SV p = bin(x, "&", o, M64 ^ mk_);
        SV q = bin(x, "<<", v, (u64)s->lo);
        SV r = bin(x, "&", q, mk_);
        nv = binop(x, "|", p, r);
      }
      set_r(st, f, s->idx, nv);
      bool have = false;
      for (i64 j = 0; j < x->wrote_r.n; j++) if (x->wrote_r.v[j].f == f && x->wrote_r.v[j].i == s->idx) have = true;
      if (!have) { RK *r = VEC_PUSH(x->wrote_r); r->f = f; r->i = s->idx; }
      break;
    }
    default: mn_fail(x->L, "cannot compile ? (unknown register or state)");
    }
  }
}

/* ---------------------------------------------------------------- floating point (docs/SIMULATE.md 6) */
typedef struct { X *x; const char *f; SV *a; int n; u64 W; } FP;

static void fmt_of(u64 W, int *e, int *p) { if (W == 32) { *e = 8; *p = 24; } else { *e = 11; *p = 53; } }
static bool fmt_ok(u64 W) { return W == 32 || W == 64; }
static FP_NORETURN void fp_fault(X *x) { longjmp(*x->fault, 1); }

static const char *sortw(X *x, u64 W, int ew) { int e, p; fmt_of(W, &e, &p); return S(x, "(_ FloatingPoint %d %d)", ew ? ew : e, p); }

static const char *low(X *x, u64 W, SV v) {
  if (W == 64) return T(x, v);
  if (v.k) return bvw(x, v.v, 32);
  return name(x, "(_ BitVec 32)", S(x, "((_ extract 31 0) %s)", v.t));
}

static const char *fpv(X *x, u64 W, SV v) {
  int e, p; fmt_of(W, &e, &p);
  const char *l = low(x, W, v);
  return name(x, sortw(x, W, 0), S(x, "((_ to_fp %d %d) %s)", e, p, l));
}

static const char *widen(X *x, u64 W, const char *F) {
  int e, p; fmt_of(W, &e, &p);
  return name(x, sortw(x, W, e + 2), S(x, "((_ to_fp %d %d) RNE %s)", e + 2, p, F));
}

static const char *rmode(X *x, SV r) {
  if (r.k) return r.v < 5 ? RMS[r.v] : "RNA";
  const char *t = "RNA";
  for (int k = 3; k >= 0; k--) {
    const char *c = eqb(x, r, K((u64)k));
    t = name(x, "RoundingMode", S(x, "(ite %s %s %s)", c, RMS[k], t));
  }
  return t;
}

static SV fbits(X *x, u64 W, const char *F) {
  const char *b = name(x, S(x, "(_ BitVec %d)", (int)W), S(x, "(fp.to_ieee_bv %s)", F));
  return W == 64 ? N(b) : mk(x, S(x, "((_ zero_extend 32) %s)", b));
}

static const char *pred(X *x, const char *p, const char *F) { return mkb(x, S(x, "(%s %s)", p, F)); }

static const char *isnan_bv(X *x, u64 W, SV v) {
  int e, p; fmt_of(W, &e, &p);
  const char *L = low(x, W, v);
  const char *ex_ = name(x, S(x, "(_ BitVec %d)", e), S(x, "((_ extract %d %d) %s)", (int)W - 2, p - 1, L));
  const char *fr = name(x, S(x, "(_ BitVec %d)", p - 1), S(x, "((_ extract %d 0) %s)", p - 2, L));
  const char *c1 = mkb(x, S(x, "(= %s %s)", ex_, bvw(x, ((u64)1 << e) - 1, e)));
  const char *c2 = mkb(x, S(x, "(distinct %s %s)", fr, bvw(x, 0, p - 1)));
  return and2(x, c1, c2);
}

static const char *issnan_bv(X *x, u64 W, SV v) {
  int e, p; fmt_of(W, &e, &p);
  const char *L = low(x, W, v);
  const char *q = name(x, "(_ BitVec 1)", S(x, "((_ extract %d %d) %s)", p - 2, p - 2, L));
  const char *n = isnan_bv(x, W, v);
  const char *c = mkb(x, S(x, "(= %s #b0)", q));
  return and2(x, n, c);
}

static const char *sign_bv(X *x, u64 W, SV v) {
  return mkb(x, S(x, "(= ((_ extract %d %d) %s) #b1)", (int)W - 1, (int)W - 1, T(x, v)));
}

static SV flags(X *x, const char *nv, const char *dz, const char *of, const char *uf, const char *nx) {
  const char *cs[5] = {nv, dz, of, uf, nx};
  static const u64 bit[5] = {16, 8, 4, 2, 1};
  SV v = K(0);
  for (int i = 0; i < 5; i++)
    if (!is(cs[i], "false")) { SV t = ite(x, cs[i], K(bit[i]), K(0)); v = binop(x, "|", v, t); }
  return v;
}

static void rounding_flags(X *x, u64 W, const char *R_rtn, const char *R_rtp, const char *RW, int ew,
                           const char **of, const char **uf, const char **nx) {
  int e, p; fmt_of(W, &e, &p);
  const char *Sw = sortw(x, W, ew);
  u64 maxf = W == 32 ? 0x7F7FFFFFu : 0x7FEFFFFFFFFFFFFFu;
  const char *maxw = name(x, Sw, S(x, "((_ to_fp %d %d) RNE ((_ to_fp %d %d) %s))", ew, p, e, p, bvw(x, maxf, (int)W)));
  const char *minw = name(x, Sw, S(x, "((_ to_fp %d %d) RNE ((_ to_fp %d %d) %s))", ew, p, e, p, bvw(x, (u64)1 << (p - 1), (int)W)));
  const char *absw = name(x, Sw, S(x, "(fp.abs %s)", RW));
  const char *a1 = pred(x, "fp.isNaN", RW);
  const char *a2 = pred(x, "fp.isInfinite", RW);
  const char *a3 = pred(x, "fp.isZero", RW);
  const char *fin = notb(x, or3(x, a1, a2, a3));
  const char *gt = mkb(x, S(x, "(fp.gt %s %s)", absw, maxw));
  *of = and2(x, fin, gt);
  const char *n1 = notb(x, pred(x, "fp.isNaN", R_rtn));
  const char *n2 = notb(x, mkb(x, S(x, "(fp.eq %s %s)", R_rtn, R_rtp)));
  *nx = and2(x, n1, n2);
  const char *lt = mkb(x, S(x, "(fp.lt %s %s)", absw, minw));
  const char *tiny = and2(x, fin, lt);
  const char *nof = notb(x, *of);
  *uf = and3(x, tiny, *nx, nof);
}

static void fp_arith(FP *P, SV *v, SV *fl) {
  X *x = P->x; u64 W = P->W; const char *f = P->f;
  int e, p; fmt_of(W, &e, &p);
  const char *Sn = sortw(x, W, 0), *SW = sortw(x, W, e + 2);
  int na = P->n - 2;
  SV args[3];
  for (int i = 0; i < na; i++) args[i] = P->a[1 + i];
  if (is(f, "fsub")) args[1] = bin(x, "^", args[1], (u64)1 << (W - 1));
  SV rmv = P->a[P->n - 1];
  const char *F[3], *Wd[3];
  for (int i = 0; i < na; i++) F[i] = fpv(x, W, args[i]);
  for (int i = 0; i < na; i++) Wd[i] = widen(x, W, F[i]);
  const char *op = is(f, "fadd") || is(f, "fsub") ? "fp.add" : is(f, "fmul") ? "fp.mul" : is(f, "fdiv") ? "fp.div"
                 : is(f, "fsqrt") ? "fp.sqrt" : "fp.fma";
  Buf xs = {0}, ws = {0};
  for (int i = 0; i < na; i++) { buf_puts(&xs, " "); buf_puts(&xs, F[i]); buf_puts(&ws, " "); buf_puts(&ws, Wd[i]); }
  const char *r1 = rmode(x, rmv);
  const char *R = name(x, Sn, S(x, "(%s %s%s)", op, r1, xs.d));
  const char *R_rtn = name(x, Sn, S(x, "(%s RTN%s)", op, xs.d));
  const char *R_rtp = name(x, Sn, S(x, "(%s RTP%s)", op, xs.d));
  const char *r2 = rmode(x, rmv);
  const char *RW = name(x, SW, S(x, "(%s %s%s)", op, r2, ws.d));
  free(xs.d); free(ws.d);
  const char *cs[3];
  for (int i = 0; i < na; i++) cs[i] = isnan_bv(x, W, args[i]);
  const char *nan_in = andor(x, false, cs, na);
  for (int i = 0; i < na; i++) cs[i] = issnan_bv(x, W, args[i]);
  const char *snan = andor(x, false, cs, na);
  const char *rnan = pred(x, "fp.isNaN", R);
  const char *nn = notb(x, nan_in);
  const char *an = and2(x, rnan, nn);
  const char *nv = or2(x, snan, an);
  if (is(f, "fma")) {
    const char *i0 = pred(x, "fp.isInfinite", F[0]);
    const char *z1 = pred(x, "fp.isZero", F[1]);
    const char *p1 = and2(x, i0, z1);
    const char *i1 = pred(x, "fp.isInfinite", F[1]);
    const char *z0 = pred(x, "fp.isZero", F[0]);
    const char *p2 = and2(x, i1, z0);
    const char *zi = or2(x, p1, p2);
    nv = or2(x, nv, zi);
  }
  const char *dz = "false";
  if (is(f, "fdiv")) {
    const char *z1 = pred(x, "fp.isZero", F[1]);
    const char *a0 = pred(x, "fp.isNaN", F[0]);
    const char *b0 = pred(x, "fp.isInfinite", F[0]);
    const char *c0 = pred(x, "fp.isZero", F[0]);
    const char *n0 = notb(x, or3(x, a0, b0, c0));
    dz = and2(x, z1, n0);
  }
  const char *of, *uf, *nx;
  rounding_flags(x, W, R_rtn, R_rtp, RW, e + 2, &of, &uf, &nx);
  SV bits = fbits(x, W, R);
  SV val = ite(x, rnan, K(mn_ieee_canon(W)), bits);
  if (is(f, "fsqrt")) {
    const char *i0 = pred(x, "fp.isInfinite", F[0]);
    const char *p0 = pred(x, "fp.isPositive", F[0]);
    const char *a = and2(x, i0, p0);
    const char *z0 = pred(x, "fp.isZero", F[0]);
    const char *keep = or2(x, a, z0);
    val = ite(x, keep, args[0], val);
  }
  *v = val;
  *fl = flags(x, nv, dz, of, uf, nx);
}

static const char *lit(X *x, int e, int p, int sgn, int pow2) {   /* (-1)^sgn 2^pow2, or 0 when pow2 < 0 */
  char d[64];
  if (pow2 < 0) strcpy(d, "0");
  else if (pow2 < 64) snprintf(d, sizeof d, "%llu", (unsigned long long)((u64)1 << pow2));
  else strcpy(d, "18446744073709551616");
  return sgn ? S(x, "((_ to_fp %d %d) RNE (- %s.0))", e, p, d) : S(x, "((_ to_fp %d %d) RNE %s.0)", e, p, d);
}

static void fp_f2i(FP *P, SV *v, SV *fl) {
  X *x = P->x; SV *a = P->a; u64 W = P->W;
  u64 Nw = cnst(x, a[2], "the width of f2i");
  u64 sgn = cnst(x, a[3], "the signedness of f2i");
  if (!(1 <= Nw && Nw <= 64)) fp_fault(x);
  int Ni = (int)Nw;
  u64 mask = Nw >= 64 ? M64 : ((u64)1 << Nw) - 1;
  u64 lo = sgn ? 0 - ((u64)1 << (Nw - 1)) : 0, hi = sgn ? ((u64)1 << (Nw - 1)) - 1 : mask;
  const char *A = fpv(x, W, a[1]);
  int e, p; fmt_of(W, &e, &p);
  const char *rm = rmode(x, a[4]);
  const char *I = name(x, sortw(x, W, 0), S(x, "(fp.roundToIntegral %s %s)", rm, A));
  const char *inr, *conv;
  if (sgn) {
    const char *c1 = mkb(x, S(x, "(fp.lt %s %s)", I, lit(x, e, p, 0, Ni - 1)));
    const char *c2 = mkb(x, S(x, "(fp.geq %s %s)", I, lit(x, e, p, 1, Ni - 1)));
    inr = and2(x, c1, c2);
    conv = name(x, S(x, "(_ BitVec %d)", Ni), S(x, "((_ fp.to_sbv %d) RTZ %s)", Ni, I));
  } else {
    const char *c1 = mkb(x, S(x, "(fp.lt %s %s)", I, lit(x, e, p, 0, Ni)));
    const char *c2 = mkb(x, S(x, "(fp.geq %s %s)", I, lit(x, e, p, 0, -1)));
    inr = and2(x, c1, c2);
    conv = name(x, S(x, "(_ BitVec %d)", Ni), S(x, "((_ fp.to_ubv %d) RTZ %s)", Ni, I));
  }
  SV val = Ni == 64 ? N(conv) : mk(x, S(x, "((_ zero_extend %d) %s)", 64 - Ni, conv));
  const char *nan = pred(x, "fp.isNaN", A);
  const char *neg = pred(x, "fp.isNegative", A);
  const char *n1 = notb(x, nan);
  const char *n2 = notb(x, pred(x, "fp.isInfinite", A));
  const char *fin = and2(x, n1, n2);
  const char *ok = and2(x, fin, inr);
  const char *nn = notb(x, nan);
  const char *ng = and2(x, neg, nn);
  SV sat = ite(x, ng, K(lo & mask), K(hi & mask));
  *v = ite(x, ok, val, sat);
  const char *eq = notb(x, mkb(x, S(x, "(fp.eq %s %s)", I, A)));
  const char *nx = and2(x, ok, eq);
  const char *nv = notb(x, ok);
  *fl = flags(x, nv, "false", "false", "false", nx);
}

static void fp_i2f(FP *P, SV *v, SV *fl) {
  X *x = P->x; SV *a = P->a; u64 W = P->W;
  u64 Nw = cnst(x, a[2], "the width of i2f");
  u64 sgn = cnst(x, a[3], "the signedness of i2f");
  if (sgn && Nw == 0) fp_fault(x);
  if (Nw > 64) fp_fault(x);
  if (Nw == 0) { *v = K(0); *fl = K(0); return; }
  int e, p; fmt_of(W, &e, &p);
  int Ni = (int)Nw;
  const char *xv = Ni == 64 ? T(x, a[1]) : name(x, S(x, "(_ BitVec %d)", Ni), S(x, "((_ extract %d 0) %s)", Ni - 1, T(x, a[1])));
  const char *conv = sgn ? "to_fp" : "to_fp_unsigned";
  const char *Sn = sortw(x, W, 0);
  const char *rm = rmode(x, a[4]);
  const char *R = name(x, Sn, S(x, "((_ %s %d %d) %s %s)", conv, e, p, rm, xv));
  const char *rn = name(x, Sn, S(x, "((_ %s %d %d) RTN %s)", conv, e, p, xv));
  const char *rp = name(x, Sn, S(x, "((_ %s %d %d) RTP %s)", conv, e, p, xv));
  const char *nx = notb(x, mkb(x, S(x, "(fp.eq %s %s)", rn, rp)));
  *v = fbits(x, W, R);
  *fl = flags(x, "false", "false", "false", "false", nx);
}

static void fp_f2f(FP *P, SV *v, SV *fl) {
  X *x = P->x; SV *a = P->a;
  u64 to = cnst(x, a[0], "the format of f2f");
  u64 frm = cnst(x, a[1], "the format of f2f");
  if (!fmt_ok(frm)) fp_fault(x);
  const char *A = fpv(x, frm, a[2]);
  const char *nan = pred(x, "fp.isNaN", A);
  const char *snan = issnan_bv(x, frm, a[2]);
  if (!fmt_ok(to)) fp_fault(x);
  int e, p, fe, fp_; fmt_of(to, &e, &p); fmt_of(frm, &fe, &fp_);
  int ew = (e > fe ? e : fe) + 2;
  const char *rm = rmode(x, a[3]);
  const char *R = name(x, sortw(x, to, e), S(x, "((_ to_fp %d %d) %s %s)", e, p, rm, A));
  const char *rn = name(x, sortw(x, to, e), S(x, "((_ to_fp %d %d) RTN %s)", e, p, A));
  const char *rp = name(x, sortw(x, to, e), S(x, "((_ to_fp %d %d) RTP %s)", e, p, A));
  const char *rm2 = rmode(x, a[3]);
  const char *RW = name(x, sortw(x, to, ew), S(x, "((_ to_fp %d %d) %s %s)", ew, p, rm2, A));
  const char *of, *uf, *nx;
  rounding_flags(x, to, rn, rp, RW, ew, &of, &uf, &nx);
  SV bits = fbits(x, to, R);
  *v = ite(x, nan, K(mn_ieee_canon(to)), bits);
  *fl = flags(x, snan, "false", of, uf, nx);
}

static void fp_jcvt(FP *P, SV *v, SV *fl) {
  X *x = P->x; SV *a = P->a;
  const char *xv = T(x, a[1]);
  SV ex_ = mk(x, S(x, "((_ zero_extend 53) ((_ extract 62 52) %s))", xv));
  SV fr = mk(x, S(x, "((_ zero_extend 12) ((_ extract 51 0) %s))", xv));
  const char *neg = mkb(x, S(x, "(= ((_ extract 63 63) %s) #b1)", xv));
  const char *special = eqb(x, ex_, K(0x7FF));
  const char *sub = eqb(x, ex_, K(0));
  SV fo = bin(x, "|", fr, (u64)1 << 52);
  SV Mn = ite(x, sub, fr, fo);
  SV e1 = ite(x, sub, K(1), ex_);
  SV E = bin(x, "-", e1, 1075);
  const char *pos = mkb(x, S(x, "(bvsge %s %s)", T(x, E), bv(x, 0)));
  SV t = unop(x, "-", E);
  SV m = lshr(x, Mn, t);
  SV back = binop(x, "<<", m, t);
  const char *exact = eqb(x, back, Mn);
  SV up = binop(x, "<<", Mn, E);
  m = ite(x, pos, up, m);
  SV s1 = b2v(x, mkb(x, S(x, "(bvule %s %s)", T(x, m), bv(x, (u64)1 << 31))));
  SV s2 = b2v(x, mkb(x, S(x, "(bvult %s %s)", T(x, m), bv(x, (u64)1 << 31))));
  SV small = ite(x, neg, s1, s2);
  const char *k1 = notb(x, pos);
  const char *k3 = nz(x, small);
  const char *m0 = eqb(x, m, K(0));
  const char *mn0 = eqb(x, Mn, K(0));
  const char *nmn0 = notb(x, mn0);
  const char *c4[3] = {m0, neg, nmn0};
  const char *k4 = notb(x, andor(x, true, c4, 3));
  const char *mn0b = eqb(x, Mn, K(0));
  const char *k5 = notb(x, and2(x, neg, mn0b));
  const char *c5[5] = {k1, exact, k3, k4, k5};
  const char *ok = andor(x, true, c5, 5);
  SV nm = unop(x, "-", m);
  SV sm = ite(x, neg, nm, m);
  SV lw = bin(x, "&", sm, 0xFFFFFFFFu);
  SV okb = ite(x, ok, K((u64)1 << 32), K(0));
  SV o = binop(x, "|", lw, okb);
  *v = ite(x, special, K(0), o);
  SV inner = ite(x, ok, K(0), K(1));
  *fl = ite(x, special, K(16), inner);
}

static void fp_compute(X *x, const char *f, SV *a, int n, SV *v, SV *fl) {
  x->fp = true;
  int ar = mn_ieee_arity(f);
  if (n != ar) mn_fail(x->L, "ieee: %s takes %d arguments", f, ar);
  FP P = {x, f, a, n, 0};
  if (!is(f, "f2f")) {
    P.W = cnst(x, a[0], S(x, "the format of %s", f));
    if (!fmt_ok(P.W)) fp_fault(x);
  }
  u64 W = P.W;
  if (is(f, "fadd") || is(f, "fsub") || is(f, "fmul") || is(f, "fdiv") || is(f, "fsqrt") || is(f, "fma")) { fp_arith(&P, v, fl); return; }
  if (is(f, "f2i")) { fp_f2i(&P, v, fl); return; }
  if (is(f, "i2f")) { fp_i2f(&P, v, fl); return; }
  if (is(f, "f2f")) { fp_f2f(&P, v, fl); return; }
  int e, p; fmt_of(W, &e, &p);
  if (is(f, "feq") || is(f, "flt") || is(f, "fle")) {
    const char *A = fpv(x, W, a[1]);
    const char *B = fpv(x, W, a[2]);
    const char *op = is(f, "feq") ? "fp.eq" : is(f, "flt") ? "fp.lt" : "fp.leq";
    *v = b2v(x, mkb(x, S(x, "(%s %s %s)", op, A, B)));
    const char *c1 = is(f, "feq") ? issnan_bv(x, W, a[1]) : isnan_bv(x, W, a[1]);
    const char *c2 = is(f, "feq") ? issnan_bv(x, W, a[2]) : isnan_bv(x, W, a[2]);
    const char *nv = or2(x, c1, c2);
    *fl = flags(x, nv, "false", "false", "false", "false");
    return;
  }
  if (is(f, "fmin") || is(f, "fmax")) {
    const char *A = fpv(x, W, a[1]);
    const char *B = fpv(x, W, a[2]);
    const char *na = isnan_bv(x, W, a[1]);
    const char *nb = isnan_bv(x, W, a[2]);
    const char *s1 = issnan_bv(x, W, a[1]);
    const char *s2 = issnan_bv(x, W, a[2]);
    const char *nv = or2(x, s1, s2);
    const char *sa = sign_bv(x, W, a[1]);
    const char *sb = sign_bv(x, W, a[2]);
    const char *eqpick, *gt;
    if (is(f, "fmax")) { const char *ns = notb(x, sa); eqpick = or2(x, ns, sb); gt = mkb(x, S(x, "(fp.gt %s %s)", A, B)); }
    else { const char *ns = notb(x, sb); eqpick = or2(x, sa, ns); gt = mkb(x, S(x, "(fp.lt %s %s)", A, B)); }
    const char *eq = mkb(x, S(x, "(fp.eq %s %s)", A, B));
    SV i1 = ite(x, eqpick, a[1], a[2]);
    SV i2 = ite(x, gt, a[1], a[2]);
    SV ordered = ite(x, eq, i1, i2);
    const char *both = and2(x, na, nb);
    SV j1 = ite(x, nb, a[1], ordered);
    SV j2 = ite(x, na, a[2], j1);
    *v = ite(x, both, K(mn_ieee_canon(W)), j2);
    *fl = flags(x, nv, "false", "false", "false", "false");
    return;
  }
  if (is(f, "fclass")) {
    const char *L = low(x, W, a[1]);
    const char *sgn = mkb(x, S(x, "(= ((_ extract %d %d) %s) #b1)", (int)W - 1, (int)W - 1, L));
    const char *ex_ = name(x, S(x, "(_ BitVec %d)", e), S(x, "((_ extract %d %d) %s)", (int)W - 2, p - 1, L));
    const char *fr = name(x, S(x, "(_ BitVec %d)", p - 1), S(x, "((_ extract %d 0) %s)", p - 2, L));
    const char *ex1 = mkb(x, S(x, "(= %s %s)", ex_, bvw(x, ((u64)1 << e) - 1, e)));
    const char *ex0 = mkb(x, S(x, "(= %s %s)", ex_, bvw(x, 0, e)));
    const char *fr0 = mkb(x, S(x, "(= %s %s)", fr, bvw(x, 0, p - 1)));
    SV r = ite(x, sgn, K(1 << 1), K(1 << 6));
    SV i = ite(x, sgn, K(1 << 2), K(1 << 5));
    r = ite(x, ex0, i, r);
    const char *z = and2(x, ex0, fr0);
    i = ite(x, sgn, K(1 << 3), K(1 << 4));
    r = ite(x, z, i, r);
    const char *in = and2(x, ex1, fr0);
    i = ite(x, sgn, K(1 << 0), K(1 << 7));
    r = ite(x, in, i, r);
    const char *nn = isnan_bv(x, W, a[1]);
    const char *sn = issnan_bv(x, W, a[1]);
    i = ite(x, sn, K(1 << 8), K(1 << 9));
    *v = ite(x, nn, i, r);
    *fl = K(0);
    return;
  }
  if (is(f, "fprop")) {
    u64 m = W >= 64 ? M64 : ((u64)1 << W) - 1, q = (u64)1 << (p - 2);
    SV qa = bin(x, "&", bin(x, "|", a[1], q), m);
    SV qb = bin(x, "&", bin(x, "|", a[2], q), m);
    const char *c = isnan_bv(x, W, a[2]);
    SV t = bin(x, "&", a[2], m);
    SV r = ite(x, c, t, K(mn_ieee_canon(W)));
    c = isnan_bv(x, W, a[1]);
    t = bin(x, "&", a[1], m);
    r = ite(x, c, t, r);
    c = issnan_bv(x, W, a[2]);
    r = ite(x, c, qb, r);
    c = issnan_bv(x, W, a[1]);
    r = ite(x, c, qa, r);
    *v = r;
    const char *s1 = issnan_bv(x, W, a[1]);
    const char *s2 = issnan_bv(x, W, a[2]);
    *fl = flags(x, or2(x, s1, s2), "false", "false", "false", "false");
    return;
  }
  if (is(f, "fisnan")) { *v = b2v(x, isnan_bv(x, W, a[1])); *fl = K(0); return; }
  if (is(f, "fissnan")) { *v = b2v(x, issnan_bv(x, W, a[1])); *fl = K(0); return; }
  if (is(f, "frint")) {
    const char *A = fpv(x, W, a[1]);
    const char *rm = rmode(x, a[2]);
    const char *I = name(x, sortw(x, W, 0), S(x, "(fp.roundToIntegral %s %s)", rm, A));
    const char *nan = isnan_bv(x, W, a[1]);
    const char *k1 = pred(x, "fp.isInfinite", A);
    const char *k2 = pred(x, "fp.isZero", A);
    const char *keep = or2(x, k1, k2);
    SV qn = bin(x, "|", a[1], (u64)1 << (p - 2));
    SV b = fbits(x, W, I);
    SV kv = ite(x, keep, a[1], b);
    *v = ite(x, nan, qn, kv);
    const char *n1 = notb(x, nan);
    const char *n2 = notb(x, keep);
    const char *n3 = notb(x, mkb(x, S(x, "(fp.eq %s %s)", I, A)));
    const char *nx = and3(x, n1, n2, n3);
    const char *sn = issnan_bv(x, W, a[1]);
    *fl = flags(x, sn, "false", "false", "false", nx);
    return;
  }
  if (is(f, "fjcvt")) { fp_jcvt(&P, v, fl); return; }
  if (is(f, "fbox")) {
    if (W == 32) { SV l = bin(x, "&", a[1], 0xFFFFFFFFu); *v = bin(x, "|", l, 0xFFFFFFFF00000000u); }
    else *v = a[1];
    *fl = K(0);
    return;
  }
  if (is(f, "funbox")) {
    if (W == 64) { *v = a[1]; *fl = K(0); return; }
    SV h = lshr(x, a[1], K(32));
    const char *boxed = eqb(x, h, K(0xFFFFFFFFu));
    SV l = bin(x, "&", a[1], 0xFFFFFFFFu);
    *v = ite(x, boxed, l, K(0x7FC00000u));
    *fl = K(0);
    return;
  }
  mn_fail(x->L, "ieee: unknown operation %s", f);
}

/* ---------------------------------------------------------------- the script */
void mn_smt(MnLib *L, Buf *out, MBody ir, u64 here, u64 size, const char *stmt, const char *where) {
  X *x = xrealloc(NULL, sizeof *x);
  memset(x, 0, sizeof *x);
  x->L = L; x->a = &L->tmp; x->here = here; x->size = size;
  State *st = xrealloc(NULL, sizeof *st);
  memset(st, 0, sizeof *st);
  st->trap = K(0);
  jmp_buf *outer = L->jb, jb;
  L->jb = &jb;
  if (setjmp(jb)) {
    st_free(st); free(st);
    free(x->lines.d); mmap_free(&x->names); mmap_free(&x->inputs); free(x->nm.v); free(x->traps.v);
    free(x->wrote_r.v); free(x->wrote_s.v); free(x);
    L->jb = outer;
    longjmp(*outer, 1);
  }
  body(x, st, ir);
  Buf o = {0};
  mn_printf(&o, "(define-fun out.pc () %s %s)\n", BV, T(x, st->has_npc ? st->npc : K(here + size)));
  mn_printf(&o, "(define-fun out.trap () %s %s)\n", BV, T(x, st->trap));
  if (x->wrote_r.n) qsort(x->wrote_r.v, (size_t)x->wrote_r.n, sizeof *x->wrote_r.v, cmp_rk);
  for (i64 k = 0; k < x->wrote_r.n; k++) {
    SV v = reg(x, st, x->wrote_r.v[k].f, x->wrote_r.v[k].i);
    mn_printf(&o, "(define-fun out.r.%s.%llu () %s %s)\n", L->files.v[x->wrote_r.v[k].f].name,
              (unsigned long long)x->wrote_r.v[k].i, BV, T(x, v));
  }
  if (x->wrote_s.n) qsort(x->wrote_s.v, (size_t)x->wrote_s.n, sizeof *x->wrote_s.v, cmp_int);
  for (i64 k = 0; k < x->wrote_s.n; k++) {
    SV v = scalar(x, st, x->wrote_s.v[k]);
    mn_printf(&o, "(define-fun out.s.%s () %s %s)\n", L->scalars.v[x->wrote_s.v[k]].name, BV, T(x, v));
  }
  if (x->stored) { const char *m = memory(x, st); mn_printf(&o, "(define-fun out.mem () %s %s)\n", MEMS, m); }
  mn_printf(out, "; fiat meaning: %s\n; where %s\n; pc 0x%llx size %llu\n", stmt, where, (unsigned long long)here,
            (unsigned long long)size);
  for (i64 k = 0; k < x->traps.n; k++) mn_printf(out, "; trap %d %s\n", (int)k + 1, x->traps.v[k]);
  mn_printf(out, "(set-logic %s)\n", x->fp ? "QF_ABVFP" : "QF_ABV");
  buf_put(out, x->lines.d ? x->lines.d : "", x->lines.n);
  buf_put(out, o.d, o.n - 1);                      /* the last newline is the caller's */
  free(o.d);
  L->jb = outer;
  st_free(st); free(st);
  free(x->lines.d); mmap_free(&x->names); mmap_free(&x->inputs); free(x->nm.v); free(x->traps.v);
  free(x->wrote_r.v); free(x->wrote_s.v); free(x);
}
