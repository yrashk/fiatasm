/* smt.c – C99 SMT-LIB2 equivalence checker for bound meanings (issue #150).
 *
 * Emits QF_ABV SMT-LIB2 from fm_body IR and runs Z3 (or FIATM_SOLVER) over a bidirectional pipe
 * with deterministic rlimit (no wall-clock timeouts). Parses counterexample models on SAT for CEGIS. */
#define _POSIX_C_SOURCE 200809L
#include "smt.h"
#include <ctype.h>
#include <errno.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

static void *xmalloc(size_t n) {
  void *p = calloc(1, n ? n : 1);
  if (!p) { fprintf(stderr, "fm: out of memory\n"); exit(2); }
  return p;
}
static void *xrealloc(void *p, size_t n) {
  void *q = realloc(p, n ? n : 1);
  if (!q) { fprintf(stderr, "fm: out of memory\n"); exit(2); }
  return q;
}

typedef struct { char *d; size_t n, cap; } Buf;
static void bput(Buf *b, const char *s, size_t n) {
  if (b->n + n + 1 > b->cap) { b->cap = 2 * (b->n + n + 1) + 256; b->d = xrealloc(b->d, b->cap); }
  memcpy(b->d + b->n, s, n); b->n += n; b->d[b->n] = 0;
}
static void bputs(Buf *b, const char *s) { bput(b, s, strlen(s)); }
static void bprintf(Buf *b, const char *fmt, ...) {
  char tmp[256]; va_list ap;
  va_start(ap, fmt); int n = vsnprintf(tmp, sizeof tmp, fmt, ap); va_end(ap);
  if (n < (int)sizeof tmp) { bput(b, tmp, (size_t)n); return; }
  char *big = xmalloc((size_t)n + 1);
  va_start(ap, fmt); vsnprintf(big, (size_t)n + 1, fmt, ap); va_end(ap);
  bput(b, big, (size_t)n); free(big);
}

/* Simple allocation pool freed at the end of fm_smt_equiv. */
typedef struct { void **p; int n, cap; } Pool;
static void *palloc(Pool *P, size_t n) {
  if (P->n == P->cap) { P->cap = P->cap ? 2 * P->cap : 64; P->p = xrealloc(P->p, sizeof *P->p * (size_t)P->cap); }
  void *r = xmalloc(n); P->p[P->n++] = r; return r;
}
static void pfree(Pool *P) {
  for (int i = 0; i < P->n; i++) free(P->p[i]);
  free(P->p); P->p = NULL; P->n = P->cap = 0;
}
static char *psprintf(Pool *P, const char *fmt, ...) {
  char tmp[256]; va_list ap;
  va_start(ap, fmt); int n = vsnprintf(tmp, sizeof tmp, fmt, ap); va_end(ap);
  char *r = palloc(P, (size_t)n + 1);
  if (n < (int)sizeof tmp) { memcpy(r, tmp, (size_t)n + 1); return r; }
  va_start(ap, fmt); vsnprintf(r, (size_t)n + 1, fmt, ap); va_end(ap);
  return r;
}

/* ---- supported-op check */

static int x_supported(const fm_x *x) {
  if (!x) return 1;
  switch (x->k) {
  case X_K: case X_REG: case X_ST: case X_TMP: case X_PC: case X_PCN: case X_UNDEF:
    return 1;
  case X_UN:
    return (!strcmp(x->s, "-") || !strcmp(x->s, "~") || !strcmp(x->s, "!")) && x_supported(x->a);
  case X_BIN:
    return x_supported(x->a) && x_supported(x->b);
  case X_CALL: {
    const char *f = x->s;
    for (int i = 0; i < x->nargs; i++) if (!x_supported(x->args[i])) return 0;
    if (!strcmp(f, "sext") || !strcmp(f, "zext"))
      return x->nargs == 2 && x->args[0]->k == X_K && x->args[0]->v <= 64 &&
             (!strcmp(f, "zext") || x->args[0]->v >= 1);
    if (!strcmp(f, "ult") || !strcmp(f, "ule") || !strcmp(f, "lshr") ||
        !strcmp(f, "udiv") || !strcmp(f, "urem") ||
        !strcmp(f, "mulh") || !strcmp(f, "mulhu") || !strcmp(f, "mulhsu"))
      return x->nargs == 2;
    if (!strcmp(f, "cpop") || !strcmp(f, "clz") || !strcmp(f, "ctz"))
      return x->nargs == 1;
    if (!strcmp(f, "load"))
      return x->nargs == 2 && x->args[0]->k == X_K &&
             (x->args[0]->v == 1 || x->args[0]->v == 2 || x->args[0]->v == 4 || x->args[0]->v == 8);
    return 0;
  }
  default:
    return 0;
  }
}

static int body_supported(const fm_body *b) {
  for (int i = 0; i < b->n; i++) {
    const fm_s *s = b->v[i];
    switch (s->k) {
    case S_TRAP: break;
    case S_STORE:
      if (s->a->k != X_K || (s->a->v != 1 && s->a->v != 2 && s->a->v != 4 && s->a->v != 8)) return 0;
      if (!x_supported(s->b) || !x_supported(s->c)) return 0;
      break;
    case S_WREG: case S_WST: case S_WTMP: case S_WPC:
      if (!x_supported(s->a)) return 0;
      break;
    case S_IF:
      if (!x_supported(s->a) || !body_supported(&s->th) || !body_supported(&s->el)) return 0;
      break;
    default:
      return 0;
    }
  }
  return 1;
}

int fm_smt_supported(const fm_body *body) { return body ? body_supported(body) : 0; }

/* ---- CSE hash table for (sort, term) -> name */

typedef struct { const char *key, *nm; } CseEnt;
typedef struct { CseEnt *t; size_t cap, n; } Cse;

static size_t hstr(const char *s) {
  size_t h = 14695981039346656037ull;
  for (; *s; s++) { h ^= (unsigned char)*s; h *= 1099511628211ull; }
  return h;
}
static const char *cse_get(const Cse *c, const char *key) {
  if (!c->cap) return NULL;
  size_t i = hstr(key) & (c->cap - 1);
  while (c->t[i].key) {
    if (!strcmp(c->t[i].key, key)) return c->t[i].nm;
    i = (i + 1) & (c->cap - 1);
  }
  return NULL;
}
static void cse_put(Cse *c, const char *key, const char *nm) {
  if (c->n * 2 >= c->cap) {
    size_t nc = c->cap ? c->cap * 2 : 256;
    CseEnt *nt = xmalloc(nc * sizeof *nt);
    for (size_t i = 0; i < c->cap; i++) if (c->t[i].key) {
      size_t j = hstr(c->t[i].key) & (nc - 1);
      while (nt[j].key) j = (j + 1) & (nc - 1);
      nt[j] = c->t[i];
    }
    free(c->t); c->t = nt; c->cap = nc;
  }
  size_t i = hstr(key) & (c->cap - 1);
  while (c->t[i].key) i = (i + 1) & (c->cap - 1);
  c->t[i].key = key; c->t[i].nm = nm; c->n++;
}

/* ---- symbolic execution context */

typedef struct { int f; u64 i; const char *v; } RVal;
typedef struct { int s; const char *v; } SVal;
typedef struct { const char *name; const char *v; } TVal;

typedef struct {
  RVal *r; int nr, capr;
  SVal *s; int ns, caps;
  TVal *t; int nt, capt;
  const char *mem;
  const char *trap;
  const char *defined;
  const char *pc;
  int has_wpc;
} SymState;

typedef struct { int f; u64 i; } RegKey;

typedef struct {
  fm_lib *L;
  Pool P;
  Buf decls;
  Buf defs;
  Cse cse;
  int nterm;
  int nundef;
  int uses_mem;
  RegKey *used_r; int nused_r, capused_r;
  int *used_s; int nused_s, capused_s;
  int bad;
  int is_spec;    /* 1 when executing spec, 0 when executing candidate */
  u64 cur_pc, cur_pcn;
} SmtCtx;

static const char *bv64(SmtCtx *X, u64 v) {
  return psprintf(&X->P, "#x%016llx", (unsigned long long)v);
}

static const char *def_term(SmtCtx *X, const char *sort, const char *expr) {
  const char *key = psprintf(&X->P, "%s\x01%s", sort, expr);
  const char *got = cse_get(&X->cse, key);
  if (got) return got;
  X->nterm++;
  const char *nm = psprintf(&X->P, "t.%d", X->nterm);
  bprintf(&X->defs, "(define-fun %s () %s %s)\n", nm, sort, expr);
  cse_put(&X->cse, key, nm);
  return nm;
}
static const char *mkbv(SmtCtx *X, const char *expr) { return def_term(X, "(_ BitVec 64)", expr); }
static const char *mkbool(SmtCtx *X, const char *expr) { return def_term(X, "Bool", expr); }
static const char *mkmem(SmtCtx *X, const char *expr) {
  return def_term(X, "(Array (_ BitVec 64) (_ BitVec 8))", expr);
}

static const char *and2(SmtCtx *X, const char *a, const char *b) {
  if (!strcmp(a, "true")) return b;
  if (!strcmp(b, "true")) return a;
  if (!strcmp(a, "false") || !strcmp(b, "false")) return "false";
  if (!strcmp(a, b)) return a;
  return mkbool(X, psprintf(&X->P, "(and %s %s)", a, b));
}
static const char *or2(SmtCtx *X, const char *a, const char *b) {
  if (!strcmp(a, "false")) return b;
  if (!strcmp(b, "false")) return a;
  if (!strcmp(a, "true") || !strcmp(b, "true")) return "true";
  if (!strcmp(a, b)) return a;
  return mkbool(X, psprintf(&X->P, "(or %s %s)", a, b));
}
static const char *not1(SmtCtx *X, const char *a) {
  if (!strcmp(a, "true")) return "false";
  if (!strcmp(a, "false")) return "true";
  return mkbool(X, psprintf(&X->P, "(not %s)", a));
}
static const char *ite_bv(SmtCtx *X, const char *c, const char *a, const char *b) {
  if (!strcmp(a, b)) return a;
  if (!strcmp(c, "true")) return a;
  if (!strcmp(c, "false")) return b;
  return mkbv(X, psprintf(&X->P, "(ite %s %s %s)", c, a, b));
}
static const char *ite_bool(SmtCtx *X, const char *c, const char *a, const char *b) {
  if (!strcmp(a, b)) return a;
  if (!strcmp(c, "true")) return a;
  if (!strcmp(c, "false")) return b;
  return mkbool(X, psprintf(&X->P, "(ite %s %s %s)", c, a, b));
}
static const char *ite_mem(SmtCtx *X, const char *c, const char *a, const char *b) {
  if (!strcmp(a, b)) return a;
  if (!strcmp(c, "true")) return a;
  if (!strcmp(c, "false")) return b;
  return mkmem(X, psprintf(&X->P, "(ite %s %s %s)", c, a, b));
}
static const char *bool_to_bv(SmtCtx *X, const char *c) {
  return ite_bv(X, c, bv64(X, 1), bv64(X, 0));
}
static const char *bv_nz(SmtCtx *X, const char *v) {
  if (!strcmp(v, "#x0000000000000000")) return "false";
  if (v[0] == '#') return "true";
  return mkbool(X, psprintf(&X->P, "(distinct %s #x0000000000000000)", v));
}

static const char *init_reg(SmtCtx *X, int f, u64 idx) {
  const fm_file *fl = fm_lib_file(X->L, f);
  if (fl && fl->zero >= 0 && idx == (u64)fl->zero) return "#x0000000000000000";
  for (int i = 0; i < X->nused_r; i++)
    if (X->used_r[i].f == f && X->used_r[i].i == idx)
      return psprintf(&X->P, "init_r_%d_%llu", f, (unsigned long long)idx);
  if (X->nused_r == X->capused_r) {
    X->capused_r = X->capused_r ? 2 * X->capused_r : 16;
    X->used_r = xrealloc(X->used_r, sizeof *X->used_r * (size_t)X->capused_r);
  }
  X->used_r[X->nused_r].f = f; X->used_r[X->nused_r].i = idx; X->nused_r++;
  const char *nm = psprintf(&X->P, "init_r_%d_%llu", f, (unsigned long long)idx);
  bprintf(&X->decls, "(declare-const %s (_ BitVec 64))\n", nm);
  return nm;
}

static const char *init_scal(SmtCtx *X, int s) {
  for (int i = 0; i < X->nused_s; i++)
    if (X->used_s[i] == s) return psprintf(&X->P, "init_s_%d", s);
  if (X->nused_s == X->capused_s) {
    X->capused_s = X->capused_s ? 2 * X->capused_s : 16;
    X->used_s = xrealloc(X->used_s, sizeof *X->used_s * (size_t)X->capused_s);
  }
  X->used_s[X->nused_s++] = s;
  const char *nm = psprintf(&X->P, "init_s_%d", s);
  bprintf(&X->decls, "(declare-const %s (_ BitVec 64))\n", nm);
  int bits = fm_lib_scalar(X->L, s)->bits;
  if (bits > 0 && bits < 64) {
    u64 mask = ((u64)1 << bits) - 1;
    bprintf(&X->decls, "(assert (= (bvand %s #x%016llx) %s))\n", nm, (unsigned long long)mask, nm);
  }
  return nm;
}

static const char *st_get_r(SmtCtx *X, const SymState *S, int f, u64 idx) {
  const fm_file *fl = fm_lib_file(X->L, f);
  if (fl && fl->zero >= 0 && idx == (u64)fl->zero) return "#x0000000000000000";
  for (int i = 0; i < S->nr; i++) if (S->r[i].f == f && S->r[i].i == idx) return S->r[i].v;
  return init_reg(X, f, idx);
}
static void st_set_r(SmtCtx *X, SymState *S, int f, u64 idx, const char *v) {
  const fm_file *fl = fm_lib_file(X->L, f);
  if (fl && fl->zero >= 0 && idx == (u64)fl->zero) return;
  for (int i = 0; i < S->nr; i++) if (S->r[i].f == f && S->r[i].i == idx) { S->r[i].v = v; return; }
  if (S->nr == S->capr) { S->capr = S->capr ? 2 * S->capr : 8; S->r = xrealloc(S->r, sizeof *S->r * (size_t)S->capr); }
  S->r[S->nr].f = f; S->r[S->nr].i = idx; S->r[S->nr].v = v; S->nr++;
}
static const char *st_get_s(SmtCtx *X, const SymState *S, int s) {
  for (int i = 0; i < S->ns; i++) if (S->s[i].s == s) return S->s[i].v;
  return init_scal(X, s);
}
static void st_set_s(SmtCtx *X, SymState *S, int s, const char *v) {
  int bits = fm_lib_scalar(X->L, s)->bits;
  if (bits > 0 && bits < 64) {
    u64 mask = ((u64)1 << bits) - 1;
    v = mkbv(X, psprintf(&X->P, "(bvand %s %s)", v, bv64(X, mask)));
  }
  for (int i = 0; i < S->ns; i++) if (S->s[i].s == s) { S->s[i].v = v; return; }
  if (S->ns == S->caps) { S->caps = S->caps ? 2 * S->caps : 8; S->s = xrealloc(S->s, sizeof *S->s * (size_t)S->caps); }
  S->s[S->ns].s = s; S->s[S->ns].v = v; S->ns++;
}
static const char *st_get_t(const SymState *S, const char *name) {
  for (int i = 0; i < S->nt; i++) if (!strcmp(S->t[i].name, name)) return S->t[i].v;
  return "#x0000000000000000";
}
static void st_set_t(SymState *S, const char *name, const char *v) {
  for (int i = 0; i < S->nt; i++) if (!strcmp(S->t[i].name, name)) { S->t[i].v = v; return; }
  if (S->nt == S->capt) { S->capt = S->capt ? 2 * S->capt : 8; S->t = xrealloc(S->t, sizeof *S->t * (size_t)S->capt); }
  S->t[S->nt].name = name; S->t[S->nt].v = v; S->nt++;
}
static SymState st_clone(const SymState *S) {
  SymState c = *S;
  if (S->nr) { c.r = xmalloc(sizeof *c.r * (size_t)S->nr); memcpy(c.r, S->r, sizeof *c.r * (size_t)S->nr); c.capr = S->nr; }
  else { c.r = NULL; c.capr = 0; }
  if (S->ns) { c.s = xmalloc(sizeof *c.s * (size_t)S->ns); memcpy(c.s, S->s, sizeof *c.s * (size_t)S->ns); c.caps = S->ns; }
  else { c.s = NULL; c.caps = 0; }
  if (S->nt) { c.t = xmalloc(sizeof *c.t * (size_t)S->nt); memcpy(c.t, S->t, sizeof *c.t * (size_t)S->nt); c.capt = S->nt; }
  else { c.t = NULL; c.capt = 0; }
  return c;
}
static void st_free(SymState *S) { free(S->r); free(S->s); free(S->t); memset(S, 0, sizeof *S); }

static const char *fresh_undef(SmtCtx *X) {
  X->nundef++;
  const char *nm = psprintf(&X->P, "undef_%d", X->nundef);
  bprintf(&X->decls, "(declare-const %s (_ BitVec 64))\n", nm);
  return nm;
}

/* ---- expression evaluation */

static const char *eval_cpop(SmtCtx *X, const char *v) {
  /* SWAR 64-bit popcount in BV64 */
  v = mkbv(X, psprintf(&X->P, "(bvsub %s (bvand (bvlshr %s #x0000000000000001) #x5555555555555555))", v, v));
  v = mkbv(X, psprintf(&X->P, "(bvadd (bvand %s #x3333333333333333) (bvand (bvlshr %s #x0000000000000002) #x3333333333333333))", v, v));
  v = mkbv(X, psprintf(&X->P, "(bvand (bvadd %s (bvlshr %s #x0000000000000004)) #x0f0f0f0f0f0f0f0f)", v, v));
  v = mkbv(X, psprintf(&X->P, "(bvlshr (bvmul %s #x0101010101010101) #x0000000000000038)", v));
  return v;
}

static const char *eval_clz(SmtCtx *X, const char *v) {
  const char *is0 = mkbool(X, psprintf(&X->P, "(= %s #x0000000000000000)", v));
  const char *n = bv64(X, 0);
  const char *x = v;
  const u64 masks[6] = {0xffffffff00000000ull, 0xffff000000000000ull, 0xff00000000000000ull,
                        0xf000000000000000ull, 0xc000000000000000ull, 0x8000000000000000ull};
  const int shifts[6] = {32, 16, 8, 4, 2, 1};
  for (int i = 0; i < 6; i++) {
    const char *z = mkbool(X, psprintf(&X->P, "(= (bvand %s %s) #x0000000000000000)", x, bv64(X, masks[i])));
    n = ite_bv(X, z, mkbv(X, psprintf(&X->P, "(bvadd %s %s)", n, bv64(X, (u64)shifts[i]))), n);
    x = ite_bv(X, z, mkbv(X, psprintf(&X->P, "(bvshl %s %s)", x, bv64(X, (u64)shifts[i]))), x);
  }
  return ite_bv(X, is0, bv64(X, 64), n);
}

static const char *eval_ctz(SmtCtx *X, const char *v) {
  const char *is0 = mkbool(X, psprintf(&X->P, "(= %s #x0000000000000000)", v));
  const char *n = bv64(X, 0);
  const char *x = v;
  const u64 masks[6] = {0x00000000ffffffffull, 0x000000000000ffffull, 0x00000000000000ffull,
                        0x000000000000000full, 0x0000000000000003ull, 0x0000000000000001ull};
  const int shifts[6] = {32, 16, 8, 4, 2, 1};
  for (int i = 0; i < 6; i++) {
    const char *z = mkbool(X, psprintf(&X->P, "(= (bvand %s %s) #x0000000000000000)", x, bv64(X, masks[i])));
    n = ite_bv(X, z, mkbv(X, psprintf(&X->P, "(bvadd %s %s)", n, bv64(X, (u64)shifts[i]))), n);
    x = ite_bv(X, z, mkbv(X, psprintf(&X->P, "(bvlshr %s %s)", x, bv64(X, (u64)shifts[i]))), x);
  }
  return ite_bv(X, is0, bv64(X, 64), n);
}

static const char *eval_x(SmtCtx *X, SymState *S, const fm_x *x) {
  if (X->bad) return "#x0000000000000000";
  switch (x->k) {
  case X_K: return bv64(X, x->v);
  case X_PC: return bv64(X, X->cur_pc);
  case X_PCN: return bv64(X, X->cur_pcn);
  case X_TMP: return st_get_t(S, x->s);
  case X_ST: {
    int k = fm_lib_scalar_index(X->L, x->s);
    if (k < 0) { X->bad = 1; return "#x0000000000000000"; }
    return st_get_s(X, S, k);
  }
  case X_REG: {
    int f = fm_lib_file_index(X->L, x->s);
    if (f < 0) { X->bad = 1; return "#x0000000000000000"; }
    const char *v = st_get_r(X, S, f, x->v);
    if (x->lo == 0 && x->bits == 64) return v;
    int hi = x->lo + x->bits - 1;
    if (x->bits == 64) return v;
    return mkbv(X, psprintf(&X->P, "((_ zero_extend %d) ((_ extract %d %d) %s))",
                            64 - x->bits, hi, x->lo, v));
  }
  case X_UNDEF:
    if (X->is_spec) S->defined = "false";
    return fresh_undef(X);
  case X_UN: {
    const char *a = eval_x(X, S, x->a);
    if (!strcmp(x->s, "-")) return mkbv(X, psprintf(&X->P, "(bvneg %s)", a));
    if (!strcmp(x->s, "~")) return mkbv(X, psprintf(&X->P, "(bvnot %s)", a));
    if (!strcmp(x->s, "!")) return bool_to_bv(X, mkbool(X, psprintf(&X->P, "(= %s #x0000000000000000)", a)));
    X->bad = 1; return "#x0000000000000000";
  }
  case X_BIN: {
    const char *a = eval_x(X, S, x->a);
    const char *b = eval_x(X, S, x->b);
    const char *o = x->s;
    if (!strcmp(o, "+")) return mkbv(X, psprintf(&X->P, "(bvadd %s %s)", a, b));
    if (!strcmp(o, "-")) return mkbv(X, psprintf(&X->P, "(bvsub %s %s)", a, b));
    if (!strcmp(o, "*")) return mkbv(X, psprintf(&X->P, "(bvmul %s %s)", a, b));
    if (!strcmp(o, "&")) return mkbv(X, psprintf(&X->P, "(bvand %s %s)", a, b));
    if (!strcmp(o, "|")) return mkbv(X, psprintf(&X->P, "(bvor %s %s)", a, b));
    if (!strcmp(o, "^")) return mkbv(X, psprintf(&X->P, "(bvxor %s %s)", a, b));
    if (!strcmp(o, "<<")) {
      const char *ok = mkbool(X, psprintf(&X->P, "(bvult %s #x0000000000000040)", b));
      return ite_bv(X, ok, mkbv(X, psprintf(&X->P, "(bvshl %s %s)", a, b)), "#x0000000000000000");
    }
    if (!strcmp(o, ">>")) {
      const char *ok = mkbool(X, psprintf(&X->P, "(bvult %s #x000000000000003f)", b));
      const char *sh = ite_bv(X, ok, b, "#x000000000000003f");
      return mkbv(X, psprintf(&X->P, "(bvashr %s %s)", a, sh));
    }
    if (!strcmp(o, "==")) return bool_to_bv(X, mkbool(X, psprintf(&X->P, "(= %s %s)", a, b)));
    if (!strcmp(o, "!=")) return bool_to_bv(X, mkbool(X, psprintf(&X->P, "(distinct %s %s)", a, b)));
    if (!strcmp(o, "<"))  return bool_to_bv(X, mkbool(X, psprintf(&X->P, "(bvslt %s %s)", a, b)));
    if (!strcmp(o, "<=")) return bool_to_bv(X, mkbool(X, psprintf(&X->P, "(bvsle %s %s)", a, b)));
    if (!strcmp(o, ">"))  return bool_to_bv(X, mkbool(X, psprintf(&X->P, "(bvsgt %s %s)", a, b)));
    if (!strcmp(o, ">=")) return bool_to_bv(X, mkbool(X, psprintf(&X->P, "(bvsge %s %s)", a, b)));
    if (!strcmp(o, "/") || !strcmp(o, "%")) {
      const char *nz = bv_nz(X, b);
      const char *q = mkbv(X, psprintf(&X->P, "(%s %s %s)", o[0] == '/' ? "bvsdiv" : "bvsrem", a, b));
      if (X->is_spec) { S->defined = and2(X, S->defined, nz); return q; }
      return ite_bv(X, nz, q, fresh_undef(X));
    }
    X->bad = 1; return "#x0000000000000000";
  }
  case X_CALL: {
    const char *f = x->s;
    if (!strcmp(f, "sext")) {
      int w = (int)x->args[0]->v;
      const char *v = eval_x(X, S, x->args[1]);
      if (w == 64) return v;
      return mkbv(X, psprintf(&X->P, "((_ sign_extend %d) ((_ extract %d 0) %s))", 64 - w, w - 1, v));
    }
    if (!strcmp(f, "zext")) {
      int w = (int)x->args[0]->v;
      const char *v = eval_x(X, S, x->args[1]);
      if (w == 64) return v;
      if (w == 0) return "#x0000000000000000";
      return mkbv(X, psprintf(&X->P, "((_ zero_extend %d) ((_ extract %d 0) %s))", 64 - w, w - 1, v));
    }
    if (!strcmp(f, "ult") || !strcmp(f, "ule")) {
      const char *a = eval_x(X, S, x->args[0]), *b = eval_x(X, S, x->args[1]);
      return bool_to_bv(X, mkbool(X, psprintf(&X->P, "(%s %s %s)", !strcmp(f, "ult") ? "bvult" : "bvule", a, b)));
    }
    if (!strcmp(f, "lshr")) {
      const char *a = eval_x(X, S, x->args[0]), *b = eval_x(X, S, x->args[1]);
      const char *ok = mkbool(X, psprintf(&X->P, "(bvult %s #x0000000000000040)", b));
      return ite_bv(X, ok, mkbv(X, psprintf(&X->P, "(bvlshr %s %s)", a, b)), "#x0000000000000000");
    }
    if (!strcmp(f, "udiv") || !strcmp(f, "urem")) {
      const char *a = eval_x(X, S, x->args[0]), *b = eval_x(X, S, x->args[1]);
      const char *nz = bv_nz(X, b);
      const char *q = mkbv(X, psprintf(&X->P, "(%s %s %s)", f[1] == 'd' ? "bvudiv" : "bvurem", a, b));
      if (X->is_spec) { S->defined = and2(X, S->defined, nz); return q; }
      return ite_bv(X, nz, q, fresh_undef(X));
    }
    if (!strcmp(f, "mulh") || !strcmp(f, "mulhu") || !strcmp(f, "mulhsu")) {
      const char *a = eval_x(X, S, x->args[0]), *b = eval_x(X, S, x->args[1]);
      const char *ea = !strcmp(f, "mulhu") ? "zero_extend" : "sign_extend";
      const char *eb = !strcmp(f, "mulh") ? "sign_extend" : "zero_extend";
      return mkbv(X, psprintf(&X->P, "((_ extract 127 64) (bvmul ((_ %s 64) %s) ((_ %s 64) %s)))", ea, a, eb, b));
    }
    if (!strcmp(f, "cpop")) return eval_cpop(X, eval_x(X, S, x->args[0]));
    if (!strcmp(f, "clz"))  return eval_clz(X, eval_x(X, S, x->args[0]));
    if (!strcmp(f, "ctz"))  return eval_ctz(X, eval_x(X, S, x->args[0]));
    if (!strcmp(f, "load")) {
      int n = (int)x->args[0]->v;
      const char *addr = eval_x(X, S, x->args[1]);
      X->uses_mem = 1;
      Buf b = {0};
      if (n < 8) bprintf(&b, "((_ zero_extend %d) ", 64 - 8 * n);
      if (n > 1) bputs(&b, "(concat");
      for (int k = n - 1; k >= 0; k--) {
        const char *ak = k == 0 ? addr : mkbv(X, psprintf(&X->P, "(bvadd %s %s)", addr, bv64(X, (u64)k)));
        bprintf(&b, "%s(select %s %s)", n > 1 ? " " : "", S->mem, ak);
      }
      if (n > 1) bputs(&b, ")");
      if (n < 8) bputs(&b, ")");
      const char *res = mkbv(X, b.d);
      free(b.d);
      return res;
    }
    X->bad = 1; return "#x0000000000000000";
  }
  default:
    X->bad = 1; return "#x0000000000000000";
  }
}

static void eval_body(SmtCtx *X, SymState *S, const fm_body *b);

static void merge_states(SmtCtx *X, SymState *out, const char *c, const SymState *th, const SymState *el) {
  /* Merge registers touched by either branch. */
  for (int i = 0; i < th->nr; i++) {
    const char *ev = st_get_r(X, el, th->r[i].f, th->r[i].i);
    st_set_r(X, out, th->r[i].f, th->r[i].i, ite_bv(X, c, th->r[i].v, ev));
  }
  for (int i = 0; i < el->nr; i++) {
    const char *tv = st_get_r(X, th, el->r[i].f, el->r[i].i);
    st_set_r(X, out, el->r[i].f, el->r[i].i, ite_bv(X, c, tv, el->r[i].v));
  }
  /* Merge scalars */
  for (int i = 0; i < th->ns; i++) {
    const char *ev = st_get_s(X, el, th->s[i].s);
    st_set_s(X, out, th->s[i].s, ite_bv(X, c, th->s[i].v, ev));
  }
  for (int i = 0; i < el->ns; i++) {
    const char *tv = st_get_s(X, th, el->s[i].s);
    st_set_s(X, out, el->s[i].s, ite_bv(X, c, tv, el->s[i].v));
  }
  /* Merge temporaries */
  for (int i = 0; i < th->nt; i++) {
    const char *ev = st_get_t(el, th->t[i].name);
    st_set_t(out, th->t[i].name, ite_bv(X, c, th->t[i].v, ev));
  }
  for (int i = 0; i < el->nt; i++) {
    const char *tv = st_get_t(th, el->t[i].name);
    st_set_t(out, el->t[i].name, ite_bv(X, c, tv, el->t[i].v));
  }
  out->mem = ite_mem(X, c, th->mem, el->mem);
  out->trap = ite_bool(X, c, th->trap, el->trap);
  out->defined = ite_bool(X, c, th->defined, el->defined);
  out->pc = ite_bv(X, c, th->pc, el->pc);
  out->has_wpc = th->has_wpc || el->has_wpc;
}

static void eval_body(SmtCtx *X, SymState *S, const fm_body *b) {
  for (int i = 0; i < b->n && !X->bad; i++) {
    const fm_s *s = b->v[i];
    switch (s->k) {
    case S_TRAP:
      S->trap = "true";
      return;
    case S_WTMP: {
      const char *v = eval_x(X, S, s->a);
      st_set_t(S, s->s, v);
      break;
    }
    case S_WST: {
      int k = fm_lib_scalar_index(X->L, s->s);
      if (k < 0) { X->bad = 1; return; }
      const char *v = eval_x(X, S, s->a);
      st_set_s(X, S, k, v);
      break;
    }
    case S_WPC: {
      S->pc = eval_x(X, S, s->a);
      S->has_wpc = 1;
      break;
    }
    case S_WREG: {
      int f = fm_lib_file_index(X->L, s->s);
      if (f < 0) { X->bad = 1; return; }
      const char *v = eval_x(X, S, s->a);
      if (s->lo == 0 && s->bits == 64) {
        st_set_r(X, S, f, s->i, v);
      } else if (!strcmp(s->mode, "zext")) {
        u64 mask = s->bits >= 64 ? ~(u64)0 : ((u64)1 << s->bits) - 1;
        const char *m = mkbv(X, psprintf(&X->P, "(bvand %s %s)", v, bv64(X, mask)));
        if (s->lo) m = mkbv(X, psprintf(&X->P, "(bvshl %s %s)", m, bv64(X, (u64)s->lo)));
        st_set_r(X, S, f, s->i, m);
      } else if (!strcmp(s->mode, "sext")) {
        const char *m = mkbv(X, psprintf(&X->P, "((_ sign_extend %d) ((_ extract %d 0) %s))",
                                         64 - s->bits, s->bits - 1, v));
        st_set_r(X, S, f, s->i, m);
      } else { /* merge */
        u64 mask = (s->bits >= 64 ? ~(u64)0 : ((u64)1 << s->bits) - 1) << s->lo;
        const char *old = st_get_r(X, S, f, s->i);
        const char *clr = mkbv(X, psprintf(&X->P, "(bvand %s %s)", old, bv64(X, ~mask)));
        const char *sh = s->lo ? mkbv(X, psprintf(&X->P, "(bvshl %s %s)", v, bv64(X, (u64)s->lo))) : v;
        const char *ins = mkbv(X, psprintf(&X->P, "(bvand %s %s)", sh, bv64(X, mask)));
        st_set_r(X, S, f, s->i, mkbv(X, psprintf(&X->P, "(bvor %s %s)", clr, ins)));
      }
      break;
    }
    case S_STORE: {
      int n = (int)s->a->v;
      const char *addr = eval_x(X, S, s->b);
      const char *val = eval_x(X, S, s->c);
      X->uses_mem = 1;
      for (int k = 0; k < n; k++) {
        const char *ak = k == 0 ? addr : mkbv(X, psprintf(&X->P, "(bvadd %s %s)", addr, bv64(X, (u64)k)));
        const char *bk = psprintf(&X->P, "((_ extract %d %d) %s)", 8 * k + 7, 8 * k, val);
        S->mem = mkmem(X, psprintf(&X->P, "(store %s %s %s)", S->mem, ak, bk));
      }
      break;
    }
    case S_IF: {
      const char *cond = bv_nz(X, eval_x(X, S, s->a));
      SymState th = st_clone(S);
      SymState el = st_clone(S);
      eval_body(X, &th, &s->th);
      eval_body(X, &el, &s->el);
      SymState merged = st_clone(S);
      merge_states(X, &merged, cond, &th, &el);
      st_free(&th); st_free(&el);
      st_free(S);
      *S = merged;
      break;
    }
    default:
      X->bad = 1; return;
    }
  }
}

/* ---- frame condition helpers */

static int is_scratch(const fm_smt_frame *F, int f, u64 idx) {
  if (!F) return 0;
  for (int i = 0; i < F->nscratch; i++)
    if (F->scratch_file[i] == f && F->scratch_idx[i] == idx) return 1;
  return 0;
}
static int is_clobber_scal(const fm_smt_frame *F, int s) {
  if (!F) return 0;
  for (int i = 0; i < F->nclobber; i++)
    if (F->clobber_scalar[i] == s) return 1;
  return 0;
}

/* ---- solver pipe & counterexample parser */

static int parse_bv_literal(const char *s, u64 *out) {
  if (s[0] == '#' && s[1] == 'x') {
    u64 v = 0;
    for (const char *p = s + 2; isxdigit((unsigned char)*p); p++) {
      int c = *p;
      v = (v << 4) | (u64)(isdigit(c) ? c - '0' : (c | 32) - 'a' + 10);
    }
    *out = v; return 1;
  }
  if (s[0] == '#' && s[1] == 'b') {
    u64 v = 0;
    for (const char *p = s + 2; *p == '0' || *p == '1'; p++) v = (v << 1) | (u64)(*p - '0');
    *out = v; return 1;
  }
  return 0;
}

static void parse_cex(const char *text, const SmtCtx *X, fm_smt_cex *cex) {
  memset(cex, 0, sizeof *cex);
  if (X->nused_r) {
    cex->reg_file = xmalloc(sizeof *cex->reg_file * (size_t)X->nused_r);
    cex->reg_idx = xmalloc(sizeof *cex->reg_idx * (size_t)X->nused_r);
    cex->reg_val = xmalloc(sizeof *cex->reg_val * (size_t)X->nused_r);
  }
  if (X->nused_s) {
    cex->scal_idx = xmalloc(sizeof *cex->scal_idx * (size_t)X->nused_s);
    cex->scal_val = xmalloc(sizeof *cex->scal_val * (size_t)X->nused_s);
  }
  for (int i = 0; i < X->nused_r; i++) {
    char key[64];
    snprintf(key, sizeof key, "(init_r_%d_%llu ", X->used_r[i].f, (unsigned long long)X->used_r[i].i);
    const char *p = strstr(text, key);
    u64 v = 0;
    if (p) { p += strlen(key); while (*p == ' ') p++; parse_bv_literal(p, &v); }
    cex->reg_file[cex->nregs] = X->used_r[i].f;
    cex->reg_idx[cex->nregs] = X->used_r[i].i;
    cex->reg_val[cex->nregs] = v;
    cex->nregs++;
  }
  for (int i = 0; i < X->nused_s; i++) {
    char key[64];
    snprintf(key, sizeof key, "(init_s_%d ", X->used_s[i]);
    const char *p = strstr(text, key);
    u64 v = 0;
    if (p) { p += strlen(key); while (*p == ' ') p++; parse_bv_literal(p, &v); }
    cex->scal_idx[cex->nscals] = X->used_s[i];
    cex->scal_val[cex->nscals] = v;
    cex->nscals++;
  }
}

void fm_smt_cex_free(fm_smt_cex *cex) {
  if (!cex) return;
  free(cex->reg_file); free(cex->reg_idx); free(cex->reg_val);
  free(cex->scal_idx); free(cex->scal_val);
  memset(cex, 0, sizeof *cex);
}

static int run_z3(const char *query, const SmtCtx *X, fm_smt_cex *cex) {
  int in_pipe[2], out_pipe[2];
  if (pipe(in_pipe) != 0) return FM_SMT_ERR;
  if (pipe(out_pipe) != 0) { close(in_pipe[0]); close(in_pipe[1]); return FM_SMT_ERR; }
  pid_t pid = fork();
  if (pid < 0) {
    close(in_pipe[0]); close(in_pipe[1]); close(out_pipe[0]); close(out_pipe[1]);
    return FM_SMT_ERR;
  }
  if (pid == 0) {
    dup2(in_pipe[0], 0);
    dup2(out_pipe[1], 1);
    close(in_pipe[0]); close(in_pipe[1]);
    close(out_pipe[0]); close(out_pipe[1]);
    const char *solver = getenv("FIATM_SOLVER");
    if (!solver || !*solver) solver = "z3";
    execlp(solver, solver, "-smt2", "-in", (char *)NULL);
    _exit(127);
  }
  close(in_pipe[0]); close(out_pipe[1]);
  FILE *to = fdopen(in_pipe[1], "w");
  FILE *from = fdopen(out_pipe[0], "r");
  if (!to || !from) {
    if (to) fclose(to); else close(in_pipe[1]);
    if (from) fclose(from); else close(out_pipe[0]);
    waitpid(pid, NULL, 0);
    return FM_SMT_ERR;
  }
  fputs(query, to);
  fputs("(check-sat)\n", to);
  fflush(to);

  char line[256];
  int res = FM_SMT_ERR;
  if (fgets(line, sizeof line, from)) {
    size_t n = strlen(line);
    while (n && (line[n - 1] == '\n' || line[n - 1] == '\r')) line[--n] = 0;
    if (!strcmp(line, "unsat")) res = FM_SMT_UNSAT;
    else if (!strcmp(line, "sat")) res = FM_SMT_SAT;
    else if (!strcmp(line, "unknown")) res = FM_SMT_UNKNOWN;
  }
  if (res == FM_SMT_SAT && cex && (X->nused_r > 0 || X->nused_s > 0)) {
    fputs("(get-value (", to);
    for (int i = 0; i < X->nused_r; i++)
      fprintf(to, " init_r_%d_%llu", X->used_r[i].f, (unsigned long long)X->used_r[i].i);
    for (int i = 0; i < X->nused_s; i++)
      fprintf(to, " init_s_%d", X->used_s[i]);
    fputs("))\n(exit)\n", to);
    fflush(to);
    Buf out = {0};
    char buf[1024];
    size_t nr;
    while ((nr = fread(buf, 1, sizeof buf, from)) > 0) bput(&out, buf, nr);
    if (out.d) parse_cex(out.d, X, cex);
    free(out.d);
  } else {
    fputs("(exit)\n", to);
    fflush(to);
  }
  fclose(to);
  fclose(from);
  int status = 0;
  waitpid(pid, &status, 0);
  return res;
}

int fm_smt_equiv(fm_lib *L, const fm_body *spec,
                 const fm_body *const *cand, int ncand,
                 const fm_smt_frame *frame, fm_smt_cex *cex) {
  if (!spec || !cand || ncand <= 0) return FM_SMT_ERR;
  if (!fm_smt_supported(spec)) return FM_SMT_ERR;
  for (int i = 0; i < ncand; i++) if (!fm_smt_supported(cand[i])) return FM_SMT_ERR;

  SmtCtx X; memset(&X, 0, sizeof X);
  X.L = L;

  /* Execute spec symbolically. */
  SymState sp; memset(&sp, 0, sizeof sp);
  sp.mem = "init_mem"; sp.trap = "false"; sp.defined = "true";
  X.is_spec = 1; X.cur_pc = 0x400000; X.cur_pcn = 0x400004;
  sp.pc = bv64(&X, X.cur_pcn);
  eval_body(&X, &sp, spec);

  /* Execute candidate sequence symbolically from the same initial state. */
  SymState ca; memset(&ca, 0, sizeof ca);
  ca.mem = "init_mem"; ca.trap = "false"; ca.defined = "true";
  X.is_spec = 0;
  for (int i = 0; i < ncand && !X.bad; i++) {
    ca.nt = 0; /* temporaries are per-statement */
    X.cur_pc = 0x400000 + (u64)i * 4;
    X.cur_pcn = X.cur_pc + 4;
    ca.pc = bv64(&X, X.cur_pcn);
    eval_body(&X, &ca, cand[i]);
  }

  int res = FM_SMT_ERR;
  if (!X.bad) {
    /* Collect all difference clauses between spec and cand. */
    const char *diff = "false";
    /* 1. Candidate must not trap when spec doesn't. */
    diff = or2(&X, diff, ca.trap);
    /* 2. Registers touched by either side, excluding scratch registers. */
    for (int i = 0; i < sp.nr; i++) {
      int f = sp.r[i].f; u64 idx = sp.r[i].i;
      if (is_scratch(frame, f, idx)) continue;
      const char *cv = st_get_r(&X, &ca, f, idx);
      if (strcmp(sp.r[i].v, cv))
        diff = or2(&X, diff, mkbool(&X, psprintf(&X.P, "(distinct %s %s)", sp.r[i].v, cv)));
    }
    for (int i = 0; i < ca.nr; i++) {
      int f = ca.r[i].f; u64 idx = ca.r[i].i;
      if (is_scratch(frame, f, idx)) continue;
      const char *sv = st_get_r(&X, &sp, f, idx);
      if (strcmp(sv, ca.r[i].v))
        diff = or2(&X, diff, mkbool(&X, psprintf(&X.P, "(distinct %s %s)", sv, ca.r[i].v)));
    }
    /* 3. Scalars touched by either side, excluding clobbered scalars. */
    for (int i = 0; i < sp.ns; i++) {
      int s = sp.s[i].s;
      if (is_clobber_scal(frame, s)) continue;
      const char *cv = st_get_s(&X, &ca, s);
      if (strcmp(sp.s[i].v, cv))
        diff = or2(&X, diff, mkbool(&X, psprintf(&X.P, "(distinct %s %s)", sp.s[i].v, cv)));
    }
    for (int i = 0; i < ca.ns; i++) {
      int s = ca.s[i].s;
      if (is_clobber_scal(frame, s)) continue;
      const char *sv = st_get_s(&X, &sp, s);
      if (strcmp(sv, ca.s[i].v))
        diff = or2(&X, diff, mkbool(&X, psprintf(&X.P, "(distinct %s %s)", sv, ca.s[i].v)));
    }
    /* 4. Memory */
    if (strcmp(sp.mem, ca.mem))
      diff = or2(&X, diff, mkbool(&X, psprintf(&X.P, "(distinct %s %s)", sp.mem, ca.mem)));
    /* 5. PC (if not ignored) */
    if ((!frame || !frame->ignore_pc) && (sp.has_wpc || ca.has_wpc) && strcmp(sp.pc, ca.pc))
      diff = or2(&X, diff, mkbool(&X, psprintf(&X.P, "(distinct %s %s)", sp.pc, ca.pc)));

    if (!strcmp(diff, "false")) {
      res = FM_SMT_UNSAT; /* syntactically identical! no solver call needed */
    } else {
      Buf q = {0};
      u64 rlimit = (frame && frame->rlimit) ? frame->rlimit : 500000;
      bprintf(&q, "(set-option :rlimit %llu)\n", (unsigned long long)rlimit);
      bputs(&q, X.uses_mem ? "(set-logic QF_ABV)\n" : "(set-logic QF_BV)\n");
      if (X.uses_mem) bputs(&q, "(declare-const init_mem (Array (_ BitVec 64) (_ BitVec 8)))\n");
      if (X.decls.d) bputs(&q, X.decls.d);
      if (X.defs.d) bputs(&q, X.defs.d);
      const char *ok_spec = and2(&X, not1(&X, sp.trap), sp.defined);
      bprintf(&q, "(assert (and %s %s))\n", ok_spec, diff);
      res = run_z3(q.d, &X, cex);
      free(q.d);
    }
  }

  st_free(&sp); st_free(&ca);
  free(X.decls.d); free(X.defs.d); free(X.cse.t);
  free(X.used_r); free(X.used_s);
  pfree(&X.P);
  return res;
}
