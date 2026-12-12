/* vm.c – compiling and running bound meanings (see vm.h). Port of Concrete.body in tools/means.py and of
 * dead_flags in tools/sim.py.
 *
 * Each IR expression node becomes at most one operation writing a fresh cell; leaves (constants, full-width
 * registers, scalars, temporaries) are read in place. Statements run in order, so a read sees earlier writes
 * exactly as the Python inlined code does. `if` is a conditional jump. Cells live in chunks that never move. */
#include "vm.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef unsigned __int128 u128;

static void *xcalloc(size_t n, size_t k) {
  void *p = calloc(n ? n : 1, k ? k : 1);
  if (!p) { fprintf(stderr, "fm: out of memory\n"); exit(2); }
  return p;
}

enum {
  O_ADD, O_SUB, O_MUL, O_AND, O_OR, O_XOR, O_SHL, O_SHR, O_LSHR, O_EQ, O_NE, O_LT, O_LE, O_GT, O_GE, O_ULT, O_ULE,
  O_DIV, O_REM, O_UDIV, O_UREM, O_NEG, O_NOT, O_LNOT, O_SLICE, O_SEXT, O_ZEXT, O_MULHU, O_MULH, O_MULHSU,
  O_CPOP, O_CLZ, O_CTZ, O_LOAD, O_CALL, O_UNDEF,
  O_MOV, O_MASK, O_WZEXT, O_WSEXT, O_WMERGE, O_STORE, O_WPC, O_TRAP, O_JZ, O_JMP, O_STEP
};

typedef struct {
  int op, n;             /* n: CALL arity; SLICE/W* lo; JZ/JMP target */
  u64 *d, *a, *b;
  u64 k;                 /* mask or width */
  const char *f;         /* CALL function; TRAP why */
  u64 **args;            /* CALL */
} Op;

struct fm_code {
  Op *ops; int n, cap;
  u64 **chunks; int nchunks, used;
  u64 end;
  int steps;
};

static u64 *cell(fm_code *c) {
  if (!c->nchunks || c->used == 256) {
    c->chunks = realloc(c->chunks, sizeof *c->chunks * (size_t)(c->nchunks + 1));
    c->chunks[c->nchunks++] = xcalloc(256, sizeof(u64));
    c->used = 0;
  }
  return &c->chunks[c->nchunks - 1][c->used++];
}
static u64 *konst(fm_code *c, u64 v) { u64 *p = cell(c); *p = v; return p; }
static Op *emit(fm_code *c, int op) {
  if (c->n == c->cap) { c->cap = c->cap ? 2 * c->cap : 64; c->ops = realloc(c->ops, sizeof *c->ops * (size_t)c->cap); }
  Op *o = &c->ops[c->n++]; memset(o, 0, sizeof *o); o->op = op;
  return o;
}

fm_mach *fm_mach_new(fm_lib *L) {
  fm_mach *m = xcalloc(1, sizeof *m);
  m->L = L;
  int nf = fm_lib_nfiles(L);
  m->R = xcalloc((size_t)nf + 1, sizeof *m->R);
  for (int i = 0; i < nf; i++) m->R[i] = xcalloc((size_t)fm_lib_file(L, i)->count + 1, sizeof(u64));
  m->S = xcalloc((size_t)fm_lib_nscalars(L) + 1, sizeof(u64));
  return m;
}

/* ---- compiling */

typedef struct { const char *name; u64 *c; } Tmp;
typedef struct {
  fm_mach *m; fm_code *c;
  u64 here; int size;
  Tmp tmps[256]; int ntmps;
  int bad;
} Cx;

static u64 *tmp_cell(Cx *X, const char *n) {
  for (int i = 0; i < X->ntmps; i++) if (X->tmps[i].name == n) return X->tmps[i].c;
  if (X->ntmps == 256) { X->bad = 1; return konst(X->c, 0); }
  X->tmps[X->ntmps].name = n; X->tmps[X->ntmps].c = cell(X->c);
  return X->tmps[X->ntmps++].c;
}

static u64 *reg_cell(Cx *X, const char *file, u64 i) {
  int f = fm_lib_file_index(X->m->L, file);
  if (f < 0 || i >= (u64)fm_lib_file(X->m->L, f)->count) { X->bad = 1; return konst(X->c, 0); }
  return &X->m->R[f][i];
}
static u64 *st_cell(Cx *X, const char *name) {
  int k = fm_lib_scalar_index(X->m->L, name);
  if (k < 0) { X->bad = 1; return konst(X->c, 0); }
  return &X->m->S[k];
}

static u64 bmask(int bits) { return bits >= 64 ? ~(u64)0 : ((u64)1 << bits) - 1; }

static const struct { const char *s; int op; } BINS[] = {
  {"+", O_ADD}, {"-", O_SUB}, {"*", O_MUL}, {"&", O_AND}, {"|", O_OR}, {"^", O_XOR}, {"<<", O_SHL}, {">>", O_SHR},
  {"==", O_EQ}, {"!=", O_NE}, {"<", O_LT}, {"<=", O_LE}, {">", O_GT}, {">=", O_GE}, {"/", O_DIV}, {"%", O_REM},
};
static const struct { const char *s; int op, n; } CALLS[] = {
  {"ult", O_ULT, 2}, {"ule", O_ULE, 2}, {"lshr", O_LSHR, 2}, {"udiv", O_UDIV, 2}, {"urem", O_UREM, 2},
  {"mulhu", O_MULHU, 2}, {"mulh", O_MULH, 2}, {"mulhsu", O_MULHSU, 2}, {"cpop", O_CPOP, 1}, {"clz", O_CLZ, 1},
  {"ctz", O_CTZ, 1}, {"load", O_LOAD, 2},
};

static u64 *ex(Cx *X, const fm_x *x) {
  fm_code *c = X->c;
  switch (x->k) {
  case X_K: return konst(c, x->v);
  case X_PC: return konst(c, X->here);
  case X_PCN: return konst(c, X->here + (u64)X->size);
  case X_TMP: return tmp_cell(X, x->s);
  case X_ST: return st_cell(X, x->s);
  case X_UNDEF: { Op *o = emit(c, O_UNDEF); o->d = cell(c); return o->d; }
  case X_REG: {
    u64 *r = reg_cell(X, x->s, x->v);
    if (x->lo == 0 && x->bits == 64) return r;
    Op *o = emit(c, O_SLICE); o->a = r; o->n = x->lo; o->k = bmask(x->bits); o->d = cell(c);
    return o->d;
  }
  case X_UN: {
    u64 *a = ex(X, x->a);
    Op *o = emit(c, x->s[0] == '-' ? O_NEG : x->s[0] == '~' ? O_NOT : O_LNOT); o->a = a; o->d = cell(c);
    return o->d;
  }
  case X_BIN: {
    u64 *a = ex(X, x->a), *b = ex(X, x->b);
    int op = -1;
    for (size_t i = 0; i < sizeof BINS / sizeof *BINS; i++) if (!strcmp(BINS[i].s, x->s)) op = BINS[i].op;
    if (op < 0) { X->bad = 1; return a; }
    Op *o = emit(c, op); o->a = a; o->b = b; o->d = cell(c);
    return o->d;
  }
  case X_CALL: {
    u64 *args[8] = {0};
    if (x->nargs > 8) { X->bad = 1; return konst(c, 0); }
    for (int i = 0; i < x->nargs; i++) args[i] = ex(X, x->args[i]);
    if ((!strcmp(x->s, "sext") || !strcmp(x->s, "zext")) && x->args[0]->k == X_K) {
      u64 w = x->args[0]->v;
      if (w >= 1 && w <= 64) {
        Op *o = emit(c, x->s[0] == 's' ? O_SEXT : O_ZEXT); o->a = args[1]; o->k = w; o->d = cell(c);
        return o->d;
      }
      if (w == 0 && x->s[0] == 'z') { Op *o = emit(c, O_ZEXT); o->a = args[1]; o->k = 0; o->d = cell(c); return o->d; }
    }
    for (size_t i = 0; i < sizeof CALLS / sizeof *CALLS; i++)
      if (!strcmp(CALLS[i].s, x->s) && CALLS[i].n == x->nargs) {
        Op *o = emit(c, CALLS[i].op); o->a = args[0]; o->b = args[1]; o->d = cell(c);
        return o->d;
      }
    Op *o = emit(c, O_CALL); o->f = x->s; o->n = x->nargs; o->d = cell(c);
    o->args = xcalloc((size_t)x->nargs + 1, sizeof *o->args);
    for (int i = 0; i < x->nargs; i++) o->args[i] = args[i];
    return o->d;
  }
  }
  X->bad = 1;
  return konst(c, 0);
}

static void st(Cx *X, const fm_body *b) {
  fm_code *c = X->c;
  for (int j = 0; j < b->n && !X->bad; j++) {
    const fm_s *s = b->v[j];
    switch (s->k) {
    case S_TRAP: { Op *o = emit(c, O_TRAP); o->f = s->s; break; }
    case S_STORE: {
      u64 *n = ex(X, s->a), *a = ex(X, s->b), *v = ex(X, s->c);
      Op *o = emit(c, O_STORE); o->d = n; o->a = a; o->b = v; break;
    }
    case S_IF: {
      u64 *cond = ex(X, s->a);
      int jz = c->n; Op *o = emit(c, O_JZ); o->a = cond;
      st(X, &s->th);
      if (s->el.n) {
        int jmp = c->n; emit(c, O_JMP);
        c->ops[jz].n = c->n;
        st(X, &s->el);
        c->ops[jmp].n = c->n;
      } else c->ops[jz].n = c->n;
      break;
    }
    case S_WPC: { u64 *v = ex(X, s->a); Op *o = emit(c, O_WPC); o->a = v; break; }
    case S_WTMP: {
      u64 *v = ex(X, s->a);
      u64 *t = tmp_cell(X, s->s);
      Op *o = emit(c, O_MOV); o->d = t; o->a = v; break;
    }
    case S_WST: {
      u64 *v = ex(X, s->a);
      int bits = fm_lib_scalar_bits(X->m->L, s->s);
      Op *o = emit(c, O_MASK); o->d = st_cell(X, s->s); o->a = v; o->k = bmask(bits);
      break;
    }
    case S_WREG: {
      u64 *v = ex(X, s->a);
      u64 *r = reg_cell(X, s->s, s->i);
      Op *o;
      if (s->lo == 0 && s->bits == 64) { o = emit(c, O_MOV); }
      else if (!strcmp(s->mode, "zext")) { o = emit(c, O_WZEXT); }
      else if (!strcmp(s->mode, "sext")) { o = emit(c, O_WSEXT); }
      else { o = emit(c, O_WMERGE); }
      o->d = r; o->a = v; o->n = s->lo; o->k = (u64)s->bits;
      break;
    }
    default: X->bad = 1;
    }
  }
}

/* ---- dead_flags */

typedef struct { const char *v[128]; int n; } Set;
static int has(Set *s, const char *n) { for (int i = 0; i < s->n; i++) if (s->v[i] == n) return 1; return 0; }
static void add(Set *s, const char *n) { if (!has(s, n) && s->n < 128) s->v[s->n++] = n; }
static void del(Set *s, const char *n) { for (int i = 0; i < s->n; i++) if (s->v[i] == n) { s->v[i] = s->v[--s->n]; return; } }

static void reads_x(const fm_x *x, Set *out) {
  if (!x) return;
  if (x->k == X_ST) { add(out, x->s); return; }
  if (x->a) reads_x(x->a, out);
  if (x->b) reads_x(x->b, out);
  for (int i = 0; i < x->nargs; i++) reads_x(x->args[i], out);
}
static void reads_s(const fm_s *s, Set *out);
static void reads_b(const fm_body *b, Set *out) { for (int i = 0; i < b->n; i++) reads_s(b->v[i], out); }
static void reads_s(const fm_s *s, Set *out) {      /* scalars_read in tools/sim.py */
  reads_x(s->a, out); reads_x(s->b, out); reads_x(s->c, out);
  if (s->k == S_IF) { reads_b(&s->th, out); reads_b(&s->el, out); }
}
static int traps_s(const fm_s *s) {
  if (s->k == S_TRAP) return 1;
  if (s->k == S_IF) { for (int i = 0; i < s->th.n; i++) if (traps_s(s->th.v[i])) return 1; for (int i = 0; i < s->el.n; i++) if (traps_s(s->el.v[i])) return 1; }
  return 0;
}
static int jumps_s(const fm_s *s) {
  if (s->k == S_TRAP || s->k == S_WPC) return 1;
  if (s->k == S_IF) { for (int i = 0; i < s->th.n; i++) if (jumps_s(s->th.v[i])) return 1; for (int i = 0; i < s->el.n; i++) if (jumps_s(s->el.v[i])) return 1; }
  return 0;
}
int fm_body_jumps(const fm_body *b) { for (int i = 0; i < b->n; i++) if (jumps_s(b->v[i])) return 1; return 0; }

static fm_body *dead_flags(const fm_stmt *run, int n) {
  fm_body *out = xcalloc((size_t)n + 1, sizeof *out);
  Set dead = {{0}, 0};
  for (int k = n - 1; k >= 0; k--) {
    const fm_body *ir = run[k].ir;
    fm_s **keep = xcalloc((size_t)ir->n + 1, sizeof *keep); int nk = 0;
    for (int j = ir->n - 1; j >= 0; j--) {
      fm_s *x = ir->v[j];
      if (x->k == S_WST) {
        if (has(&dead, x->s)) continue;
        add(&dead, x->s);
        Set r = {{0}, 0}; reads_x(x->a, &r);
        for (int i = 0; i < r.n; i++) del(&dead, r.v[i]);
      } else if (traps_s(x)) dead.n = 0;
      else { Set r = {{0}, 0}; reads_s(x, &r); for (int i = 0; i < r.n; i++) del(&dead, r.v[i]); }
      keep[nk++] = x;
    }
    out[k].n = nk; out[k].v = xcalloc((size_t)nk + 1, sizeof *out[k].v);
    for (int i = 0; i < nk; i++) out[k].v[i] = keep[nk - 1 - i];
    free(keep);
  }
  return out;
}

fm_code *fm_compile(fm_mach *m, const fm_stmt *run, int n, int dflags) {
  fm_code *c = xcalloc(1, sizeof *c);
  fm_body *bodies = dflags ? dead_flags(run, n) : NULL;
  for (int k = 0; k < n; k++) {
    Cx X; memset(&X, 0, sizeof X);
    X.m = m; X.c = c; X.here = run[k].at; X.size = run[k].size;
    st(&X, bodies ? &bodies[k] : run[k].ir);
    emit(c, O_STEP);
    if (X.bad) { fm_seterr("cannot compile %s (unknown register or state)", run[k].text ? run[k].text : "?"); fm_code_free(c); return NULL; }
    c->end = run[k].at + (u64)run[k].size;
  }
  c->steps = n;
  return c;
}
u64 fm_code_end(fm_code *c) { return c->end; }
void fm_code_free(fm_code *c) {
  if (!c) return;
  for (int i = 0; i < c->nchunks; i++) free(c->chunks[i]);
  free(c->chunks); free(c->ops); free(c);
}

/* ---- running */

static int undef(fm_mach *m, u64 *d) {
  if (m->undef_stop) { snprintf(m->fault, sizeof m->fault, "an undefined value was used"); return -1; }
  *d = m->undef_val;
  return 0;
}

int fm_exec(fm_mach *m, fm_code *c, u64 *npc_out, const char **trap_out, int *steps) {
  const Op *ops = c->ops;
  int pc = 0, n = c->n, done = 0, has_npc = 0;
  u64 npc = 0;
  const char *trap = NULL;
  while (pc < n) {
    const Op *o = &ops[pc++];
    u64 a, b;
    switch (o->op) {
    case O_ADD: *o->d = *o->a + *o->b; break;
    case O_SUB: *o->d = *o->a - *o->b; break;
    case O_MUL: *o->d = *o->a * *o->b; break;
    case O_AND: *o->d = *o->a & *o->b; break;
    case O_OR: *o->d = *o->a | *o->b; break;
    case O_XOR: *o->d = *o->a ^ *o->b; break;
    case O_SHL: b = *o->b; *o->d = b < 64 ? *o->a << b : 0; break;
    case O_SHR: b = *o->b; *o->d = (u64)((i64)*o->a >> (b < 63 ? b : 63)); break;
    case O_LSHR: b = *o->b; *o->d = b < 64 ? *o->a >> b : 0; break;
    case O_EQ: *o->d = *o->a == *o->b; break;
    case O_NE: *o->d = *o->a != *o->b; break;
    case O_LT: *o->d = (i64)*o->a < (i64)*o->b; break;
    case O_LE: *o->d = (i64)*o->a <= (i64)*o->b; break;
    case O_GT: *o->d = (i64)*o->a > (i64)*o->b; break;
    case O_GE: *o->d = (i64)*o->a >= (i64)*o->b; break;
    case O_ULT: *o->d = *o->a < *o->b; break;
    case O_ULE: *o->d = *o->a <= *o->b; break;
    case O_DIV: case O_REM: {
      a = *o->a; b = *o->b;
      if (!b) { if (undef(m, o->d)) return -1; break; }
      int nx = (i64)a < 0, ny = (i64)b < 0;
      u64 ax = nx ? (u64)0 - a : a, ay = ny ? (u64)0 - b : b, q = ax / ay;
      if (nx != ny) q = (u64)0 - q;
      *o->d = o->op == O_DIV ? q : a - q * b;
      break;
    }
    case O_UDIV: b = *o->b; if (!b) { if (undef(m, o->d)) return -1; } else *o->d = *o->a / b; break;
    case O_UREM: b = *o->b; if (!b) { if (undef(m, o->d)) return -1; } else *o->d = *o->a % b; break;
    case O_NEG: *o->d = (u64)0 - *o->a; break;
    case O_NOT: *o->d = ~*o->a; break;
    case O_LNOT: *o->d = *o->a == 0; break;
    case O_SLICE: *o->d = (*o->a >> o->n) & o->k; break;
    case O_SEXT: {
      a = *o->a; u64 w = o->k;
      if (w < 64) { a &= ((u64)1 << w) - 1; if (a >> (w - 1)) a -= (u64)1 << w; }
      *o->d = a; break;
    }
    case O_ZEXT: *o->d = o->k >= 64 ? *o->a : *o->a & (((u64)1 << o->k) - 1); break;
    case O_MULHU: *o->d = (u64)(((u128)*o->a * *o->b) >> 64); break;
    case O_MULH: {
      a = *o->a; b = *o->b; u64 h = (u64)(((u128)a * b) >> 64);
      if ((i64)a < 0) h -= b;
      if ((i64)b < 0) h -= a;
      *o->d = h; break;
    }
    case O_MULHSU: { a = *o->a; b = *o->b; u64 h = (u64)(((u128)a * b) >> 64); if ((i64)a < 0) h -= b; *o->d = h; break; }
    case O_CPOP: { a = *o->a; int k = 0; while (a) { a &= a - 1; k++; } *o->d = (u64)k; break; }
    case O_CLZ: { a = *o->a; int k = 64; while (a) { a >>= 1; k--; } *o->d = (u64)k; break; }
    case O_CTZ: { a = *o->a; int k = 0; if (!a) k = 64; else while (!(a & 1)) { a >>= 1; k++; } *o->d = (u64)k; break; }
    case O_LOAD: if (m->load(m, (int)*o->a, *o->b, o->d)) return -1; break;
    case O_CALL: {
      u64 args[8];
      for (int i = 0; i < o->n; i++) args[i] = *o->args[i];
      int r = fm_call(o->f, args, o->n, o->d);
      if (r == FM_UNDEF) { if (undef(m, o->d)) return -1; }
      else if (r != FM_OK) { snprintf(m->fault, sizeof m->fault, "%s: %s", o->f, fm_error()); return -1; }
      break;
    }
    case O_UNDEF: if (undef(m, o->d)) return -1; break;
    case O_MOV: *o->d = *o->a; break;
    case O_MASK: *o->d = *o->a & o->k; break;
    case O_WZEXT: *o->d = (*o->a & (((u64)1 << o->k) - 1)) << o->n; break;
    case O_WSEXT: {
      u64 t = *o->a & (((u64)1 << o->k) - 1);
      *o->d = t >> (o->k - 1) ? t - ((u64)1 << o->k) : t; break;
    }
    case O_WMERGE: {
      u64 mk = (((u64)1 << o->k) - 1) << o->n;
      *o->d = (*o->d & ~mk) | ((*o->a << o->n) & mk); break;
    }
    case O_STORE: if (m->store(m, (int)*o->d, *o->a, *o->b)) return -1; break;
    case O_WPC: npc = *o->a; has_npc = 1; break;
    case O_TRAP: trap = o->f; break;
    case O_JZ: if (!*o->a) pc = o->n; break;
    case O_JMP: pc = o->n; break;
    case O_STEP: done++; break;
    }
  }
  *npc_out = has_npc ? npc : c->end;
  *trap_out = trap;
  *steps = done;
  return 0;
}
