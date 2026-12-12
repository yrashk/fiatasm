/* simulate.c – run one statement's meaning, and the `--meanings` request loop (docs/SIMULATE.md 2, 4).
 *
 * Layer: port L5. A mirror of ports/python/fiat/simulate.py. A bound IR (means.c) runs over a machine
 * state with exact 64-bit semantics, in the order tools/fm/vm.c runs it: expressions depth first,
 * left to right, every argument before its operation; `if` runs one arm; `trap` records its reason
 * and execution goes on; without a pc write the next pc is pc + size.
 * `undefined` reads as a fixed value, stops the run (`stop`) or is tracked bit by bit (`track`): every
 * value is a pair (v, u), u the undefined bits, v & u == 0 (docs/SIMULATE.md 4.3).
 * A fault longjmps to Run.jb with its message in Run.msg; an IR naming state the library lacks is an
 * error (mn_fail). Memory is a hash of written bytes over the fill function; nothing is iterated. */
#include "fp_internal.h"

typedef struct { u64 v, u; } VU;
#define ALL (~(u64)0)

/* ---------------------------------------------------------------- memory */
typedef struct { u64 *a; uint8_t *b, *u, *used; u64 cap, n; } Mem;   /* explicit bytes: address -> (byte, mask) */
typedef struct { Mem m; bool fill; u64 seed; } Memory;

static u64 fill_byte(u64 seed, u64 a) {
  u64 z = a + seed * 0x9E3779B97F4A7C15u;
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9u;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBu;
  return (z ^ (z >> 31)) & 0xFF;
}

static u64 ahash(u64 a) { a ^= a >> 33; a *= 0xff51afd7ed558ccdu; a ^= a >> 33; return a; }

static void mem_put(Mem *m, u64 a, uint8_t b, uint8_t u) {
  if (2 * (m->n + 1) > m->cap) {
    Mem g = {0};
    g.cap = m->cap ? m->cap * 2 : 256;
    g.a = xrealloc(NULL, sizeof *g.a * g.cap); g.b = xrealloc(NULL, g.cap); g.u = xrealloc(NULL, g.cap);
    g.used = xrealloc(NULL, g.cap); memset(g.used, 0, g.cap);
    for (u64 i = 0; i < m->cap; i++) if (m->used[i]) mem_put(&g, m->a[i], m->b[i], m->u[i]);
    free(m->a); free(m->b); free(m->u); free(m->used);
    *m = g;
  }
  u64 i = ahash(a) & (m->cap - 1);
  for (; m->used[i] && m->a[i] != a; i = (i + 1) & (m->cap - 1)) {}
  if (!m->used[i]) { m->used[i] = 1; m->a[i] = a; m->n++; }
  m->b[i] = b; m->u[i] = u;
}

static bool mem_get(const Mem *m, u64 a, uint8_t *b, uint8_t *u) {
  if (!m->cap) return false;
  for (u64 i = ahash(a) & (m->cap - 1); m->used[i]; i = (i + 1) & (m->cap - 1))
    if (m->a[i] == a) { *b = m->b[i]; *u = m->u[i]; return true; }
  return false;
}

static void mem_free(Mem *m) { free(m->a); free(m->b); free(m->u); free(m->used); memset(m, 0, sizeof *m); }

static void byte_at(Memory *M, u64 a, u64 *b, u64 *u) {
  uint8_t x, y;
  if (mem_get(&M->m, a, &x, &y)) { *b = x; *u = y; return; }
  *b = M->fill ? fill_byte(M->seed, a) : 0; *u = 0;
}

/* ---------------------------------------------------------------- the machine and a run */
typedef struct { VU **R; VU *S; VU **R0; VU *S0; Memory mem; } Machine;
typedef struct { u64 n, a, v, u; } Store;
typedef struct { u64 n, a; } Load;
typedef struct { const char *name; VU v; } Tmp;

typedef struct {
  MnLib *L; Machine *m; u64 here, size;
  int undef; u64 uval;                           /* 0 a value, 1 stop, 2 track */
  VEC(Tmp) tmp; bool has_npc; VU npc; const char *trap;
  VEC(Store) stores; VEC(Load) loads;
  jmp_buf jb; Buf msg;
} Run;

static FP_NORETURN void fault(Run *r, const char *f, const char *g) {
  r->msg.n = 0; buf_puts(&r->msg, f); if (g) buf_puts(&r->msg, g);
  longjmp(r->jb, 1);
}

static FP_NORETURN void bad_ir(MnLib *L) { mn_fail(L, "cannot compile ? (unknown register or state)"); }

static const char *const BINS[] = {"+", "-", "*", "&", "|", "^", "<<", ">>", "==", "!=", "<", "<=", ">", ">=", "/", "%"};
static const char *const BOOLS[] = {"==", "!=", "<", "<=", ">", ">=", "!", "ult", "ule", "fits", "feq", "flt", "fle", "fisnan", "fissnan"};
static bool in_list(const char *s, const char *const *l, size_t n) { for (size_t i = 0; i < n; i++) if (!strcmp(s, l[i])) return true; return false; }
static bool is_bool(const char *s) { return in_list(s, BOOLS, sizeof BOOLS / sizeof *BOOLS); }

/* An IR fiatm cannot compile raises before it runs, as `MK` does. */
static void check_ex(MnLib *L, const MX *x) {
  switch (x->k) {
  case 'r': if (!mn_known_file(L, x->s, x->n)) bad_ir(L); return;
  case 's': if (mn_scalar_index(L, x->s) < 0) bad_ir(L); return;
  case 'u': check_ex(L, x->a); return;
  case 'b': check_ex(L, x->a); check_ex(L, x->b); if (!in_list(x->s, BINS, 16)) bad_ir(L); return;
  case 'c': if (x->na > 8) bad_ir(L); for (int i = 0; i < x->na; i++) check_ex(L, x->args[i]); return;
  case 'k': case 'p': case 'n': case 't': case 'x': return;
  default: bad_ir(L);
  }
}

static void check_ir(MnLib *L, MBody b) {
  for (int i = 0; i < b.n; i++) {
    const MS *s = b.v[i];
    switch (s->k) {
    case 'S': check_ex(L, s->e); check_ex(L, s->e2); check_ex(L, s->e3); break;
    case 'I': check_ex(L, s->e); check_ir(L, s->th); check_ir(L, s->el); break;
    case 'P': case 'M': check_ex(L, s->e); break;
    case 'W': check_ex(L, s->e); if (mn_scalar_index(L, s->s) < 0) bad_ir(L); break;
    case 'R': check_ex(L, s->e); if (!mn_known_file(L, s->s, s->idx)) bad_ir(L); break;
    case 'T': break;
    default: bad_ir(L);
    }
  }
}

static u64 ones(i64 bits) { return bits >= 64 ? ALL : ((u64)1 << bits) - 1; }
static u64 shr(u64 x, i64 n) { return n >= 64 ? 0 : x >> n; }
static u64 shl(u64 x, i64 n) { return n >= 64 ? 0 : x << n; }
static u64 sar(u64 x, u64 n) { return (i64)x < 0 ? ~(~x >> n) : x >> n; }
static u64 sext_(i64 n, u64 x) {
  if (n >= 64) return x;
  x &= ((u64)1 << n) - 1;
  return x >> (n - 1) ? x - ((u64)1 << n) : x;
}
static u64 wrap_up(u64 u) {                      /* bits a carry from the lowest undefined bit can reach */
  if (!u) return 0;
  int k = 0; while (!(u >> k & 1)) k++;
  return ALL << k;
}

static VU undefined(Run *r) {
  VU x = {0, 0};
  if (r->undef == 2) x.u = ALL;
  else if (r->undef == 1) fault(r, "an undefined value was used", NULL);
  else x.v = r->uval;
  return x;
}

static VU reg_get(Run *r, const char *f, u64 i) {
  int k = mn_file_index(r->L, f);
  if (k < 0 || i >= r->L->files.v[k].n) bad_ir(r->L);
  return r->m->R[k][i];
}

static VU un(Run *r, const char *o, VU a) {
  (void)r;
  VU x = {0, 0};
  if (!a.u) { x.v = mn_unop(o, a.v); return x; }
  if (!strcmp(o, "~")) { x.v = ~a.v & ~a.u; x.u = a.u; return x; }
  if (!strcmp(o, "-")) { u64 U = wrap_up(a.u); x.v = (0 - a.v) & ~U; x.u = U; return x; }
  if (!a.v) x.u = 1;
  return x;
}

static VU bin(Run *r, const char *o, VU a, VU b) {
  VU x = {0, 0};
  if (!a.u && !b.u) {
    u64 v; Buf err = {0};
    int st = mn_binop(o, a.v, b.v, &v, &err);
    if (st < 0) { r->L->err.n = 0; buf_puts(&r->L->err, err.d); free(err.d); longjmp(*r->L->jb, 1); }
    free(err.d);
    if (st) return undefined(r);
    x.v = v; return x;
  }
  if (!strcmp(o, "&")) { x.u = (a.u | b.u) & ~(~a.v & ~a.u) & ~(~b.v & ~b.u); x.v = a.v & b.v & ~x.u; return x; }
  if (!strcmp(o, "|")) { x.u = (a.u | b.u) & ~(a.v & ~a.u) & ~(b.v & ~b.u); x.v = (a.v | b.v) & ~x.u; return x; }
  if (!strcmp(o, "^")) { x.u = a.u | b.u; x.v = (a.v ^ b.v) & ~x.u; return x; }
  if (!strcmp(o, "+") || !strcmp(o, "-") || !strcmp(o, "*")) {
    u64 U = wrap_up(a.u | b.u), v; Buf err = {0};
    mn_binop(o, a.v, b.v, &v, &err); free(err.d);
    x.v = v & ~U; x.u = U; return x;
  }
  if (!strcmp(o, "<<") || !strcmp(o, ">>")) {
    if (b.u) { x.u = ALL; return x; }
    if (o[0] == '<') { x.u = b.v < 64 ? a.u << b.v : 0; x.v = b.v < 64 ? (a.v << b.v) & ~x.u : 0; return x; }
    u64 s = b.v < 63 ? b.v : 63;
    x.u = sar(a.u, s); x.v = sar(a.v, s) & ~x.u; return x;
  }
  if (is_bool(o)) { x.u = 1; return x; }
  x.u = ALL; return x;
}

static VU call(Run *r, const char *f, VU *a, int n) {
  VU x = {0, 0};
  if (!strcmp(f, "load")) {
    if (a[0].u || a[1].u) fault(r, "an undefined address was used", NULL);
    for (u64 k = 0; k < a[0].v; k++) {
      u64 b, u;
      byte_at(&r->m->mem, a[1].v + k, &b, &u);
      if (k < 8) { x.v |= b << (8 * k); x.u |= u << (8 * k); }
    }
    Load *l = VEC_PUSH(r->loads); l->n = a[0].v; l->a = a[1].v;
    return x;
  }
  bool any = false;
  for (int i = 0; i < n; i++) if (a[i].u) any = true;
  if (!any) {
    u64 v[8], res; Buf err = {0};
    for (int i = 0; i < n && i < 8; i++) v[i] = a[i].v;
    int st = mn_call(f, v, n, &res, &err);
    if (st < 0) { r->msg.n = 0; mn_printf(&r->msg, "%s: %s", f, err.d ? err.d : ""); free(err.d); longjmp(r->jb, 1); }
    free(err.d);
    if (st) return undefined(r);
    x.v = res; return x;
  }
  if ((!strcmp(f, "sext") || !strcmp(f, "zext")) && !a[0].u) {
    u64 p[2] = {a[0].v, a[1].v}, q[2] = {a[0].v, a[1].u}; Buf err = {0};
    if (mn_call(f, p, 2, &x.v, &err) < 0 || mn_call(f, q, 2, &x.u, &err) < 0) {
      r->msg.n = 0; mn_printf(&r->msg, "%s: %s", f, err.d ? err.d : ""); free(err.d); longjmp(r->jb, 1);
    }
    free(err.d);
    return x;
  }
  if (!strcmp(f, "lshr") && !a[1].u) { x.v = shr(a[0].v, (i64)(a[1].v < 64 ? a[1].v : 64)); x.u = shr(a[0].u, (i64)(a[1].v < 64 ? a[1].v : 64)); return x; }
  if (is_bool(f)) { x.u = 1; return x; }
  x.u = ALL; return x;
}

static VU ex(Run *r, const MX *x) {
  VU z = {0, 0};
  switch (x->k) {
  case 'k': z.v = x->n; return z;
  case 'p': z.v = r->here; return z;
  case 'n': z.v = r->here + r->size; return z;
  case 't':
    for (i64 i = 0; i < r->tmp.n; i++) if (!strcmp(r->tmp.v[i].name, x->s)) return r->tmp.v[i].v;
    return z;
  case 's': { int k = mn_scalar_index(r->L, x->s); if (k < 0) bad_ir(r->L); return r->m->S[k]; }
  case 'r': {
    VU v = reg_get(r, x->s, x->n);
    if (x->lo == 0 && x->bits == 64) return v;
    u64 mk = ones(x->bits);
    z.v = shr(v.v, x->lo) & mk; z.u = shr(v.u, x->lo) & mk;
    return z;
  }
  case 'x': return undefined(r);
  case 'u': return un(r, x->s, ex(r, x->a));
  case 'b': { VU a = ex(r, x->a); VU b = ex(r, x->b); return bin(r, x->s, a, b); }
  case 'c': {
    VU a[8];
    for (int i = 0; i < x->na && i < 8; i++) a[i] = ex(r, x->args[i]);
    return call(r, x->s, a, x->na);
  }
  default: bad_ir(r->L);
  }
}

static void body(Run *r, MBody b) {
  for (int i = 0; i < b.n; i++) {
    const MS *st = b.v[i];
    switch (st->k) {
    case 'T': r->trap = st->s; break;
    case 'S': {
      VU n = ex(r, st->e); VU a = ex(r, st->e2); VU v = ex(r, st->e3);
      if (n.u || a.u) fault(r, "an undefined address was used", NULL);
      u64 mk = n.v >= 8 ? ALL : ((u64)1 << (8 * n.v)) - 1;
      Store *s = VEC_PUSH(r->stores); s->n = n.v; s->a = a.v; s->v = v.v & mk; s->u = v.u & mk;
      for (u64 k = 0; k < n.v; k++)
        mem_put(&r->m->mem.m, a.v + k, k < 8 ? (uint8_t)(v.v >> (8 * k)) : 0, k < 8 ? (uint8_t)(v.u >> (8 * k)) : 0);
      break;
    }
    case 'I': {
      VU c = ex(r, st->e);
      if (c.v) body(r, st->th);
      else if (!c.u) body(r, st->el);
      else fault(r, "an undefined condition was used", NULL);
      break;
    }
    case 'P': r->npc = ex(r, st->e); r->has_npc = true; break;
    case 'M': {
      VU v = ex(r, st->e);
      i64 k;
      for (k = 0; k < r->tmp.n; k++) if (!strcmp(r->tmp.v[k].name, st->s)) break;
      if (k == r->tmp.n) { Tmp *t = VEC_PUSH(r->tmp); t->name = st->s; }
      r->tmp.v[k].v = v;
      break;
    }
    case 'W': {
      VU v = ex(r, st->e);
      int k = mn_scalar_index(r->L, st->s);
      if (k < 0) bad_ir(r->L);
      u64 mk = ones((i64)r->L->scalars.v[k].bits);
      r->m->S[k].v = v.v & mk; r->m->S[k].u = v.u & mk;
      break;
    }
    case 'R': {
      VU v = ex(r, st->e);
      VU o = reg_get(r, st->s, st->idx);
      u64 nv, nu;
      if (st->lo == 0 && st->bits == 64) { nv = v.v; nu = v.u; }
      else if (!strcmp(st->mode, "zext")) { u64 mk = ones(st->bits); nv = shl(v.v & mk, st->lo); nu = shl(v.u & mk, st->lo); }
      else if (!strcmp(st->mode, "sext")) { nv = sext_(st->bits, v.v); nu = sext_(st->bits, v.u); }
      else {
        u64 mk = shl(ones(st->bits), st->lo);
        nv = (o.v & ~mk) | (shl(v.v, st->lo) & mk); nu = (o.u & ~mk) | (shl(v.u, st->lo) & mk);
      }
      VU *d = &r->m->R[mn_file_index(r->L, st->s)][st->idx];
      d->v = nv & ~nu; d->u = nu;
      break;
    }
    default: bad_ir(r->L);
    }
  }
}

/* ---------------------------------------------------------------- the request loop */
typedef struct { bool ok; char msg[512]; } Bad;

static void bad(Bad *e, const char *f, const char *x) {
  if (!e->ok) return;
  e->ok = false;
  snprintf(e->msg, sizeof e->msg, f, x);
}

/* A number: decimal or 0x hex, a leading - negating modulo 2^64 (simulate.num). */
static u64 num(const char *t0, Bad *e) {
  while (*t0 == ' ' || *t0 == '\t' || *t0 == '\n' || *t0 == '\r' || *t0 == '\f' || *t0 == '\v') t0++;
  size_t n = strlen(t0);
  while (n && strchr(" \t\n\r\f\v", t0[n - 1])) n--;
  char t[128];
  if (n >= sizeof t) n = sizeof t - 1;
  memcpy(t, t0, n); t[n] = 0;
  if (t[0] == '-') return 0 - num(t + 1, e);
  int base = 10; const char *s = t;
  if (t[0] == '0' && (t[1] == 'x' || t[1] == 'X')) { base = 16; s = t + 2; }
  u64 v = 0; bool any = false, prev_us = true;
  if (*s == '+' && base == 10) s++;
  for (; *s; s++) {
    int d;
    if (*s == '_' && !prev_us) { prev_us = true; continue; }
    if (*s >= '0' && *s <= '9') d = *s - '0';
    else if (base == 16 && (*s | 32) >= 'a' && (*s | 32) <= 'f') d = (*s | 32) - 'a' + 10;
    else { any = false; break; }
    v = v * (u64)base + (u64)d; any = true; prev_us = false;
  }
  if (!any || prev_us) {
    char m[200]; snprintf(m, sizeof m, "invalid literal for int() with base %d: '%%s'", base);
    bad(e, m, t);
  }
  return v;
}

static void hx(Buf *b, u64 v, u64 u) {
  if (u) mn_printf(b, "0x%llx/0x%llx", (unsigned long long)v, (unsigned long long)u);
  else mn_printf(b, "0x%llx", (unsigned long long)v);
}

static char *field(char **s, char sep) {        /* the next sep-separated field, cut in place */
  char *f = *s, *e = strchr(f, sep);
  if (e) { *e = 0; *s = e + 1; } else *s = NULL;
  return f;
}

static bool empty_field(const char *f) { return !*f || !strcmp(f, "-"); }

static void parse_state(MnLib *L, Machine *m, char *regs, char *scalars, char *mem, Bad *e) {
  if (!empty_field(regs)) for (char *s = regs; s && e->ok;) {
    char *it = field(&s, ','), *eq = strchr(it, '=');
    if (!eq) { bad(e, "%s", "not enough values to unpack (expected 2, got 1)"); return; }
    *eq = 0;
    char *colon = strrchr(it, ':');
    if (!colon) { bad(e, "%s", "not enough values to unpack (expected 2, got 1)"); return; }
    *colon = 0;
    u64 i = num(colon + 1, e);
    int k = mn_file_index(L, it);
    if (!e->ok) return;
    if (k < 0 || i >= L->files.v[k].n) {
      char w[300]; snprintf(w, sizeof w, "no register %.200s:%llu", it, (unsigned long long)i); bad(e, "%s", w); return;
    }
    m->R[k][i].v = num(eq + 1, e); m->R[k][i].u = 0;
  }
  if (!empty_field(scalars)) for (char *s = scalars; s && e->ok;) {
    char *it = field(&s, ','), *eq = strchr(it, '=');
    if (!eq) { bad(e, "%s", "not enough values to unpack (expected 2, got 1)"); return; }
    *eq = 0;
    int k = mn_scalar_index(L, it);
    if (k < 0) { char w[300]; snprintf(w, sizeof w, "no scalar %.200s", it); bad(e, "%s", w); return; }
    m->S[k].v = num(eq + 1, e) & ones((i64)L->scalars.v[k].bits); m->S[k].u = 0;
  }
  if (!empty_field(mem)) for (char *s = mem; s && e->ok;) {
    char *it = field(&s, ',');
    if (!strcmp(it, "zero")) m->mem.fill = false;
    else if (!strncmp(it, "fill:", 5)) { m->mem.fill = true; m->mem.seed = num(it + 5, e); }
    else {
      char *colon = strchr(it, ':');
      if (!colon) { bad(e, "%s", "not enough values to unpack (expected 2, got 1)"); return; }
      *colon = 0;
      u64 a = num(it, e);
      const char *b = colon + 1;
      for (size_t k = 0; k + 1 < strlen(b) + 0 && k / 2 < strlen(b) / 2; k += 2) {
        char hb[3] = {b[k], b[k + 1], 0}; Bad z = {true, ""};
        char tmp[8]; snprintf(tmp, sizeof tmp, "0x%s", hb);
        u64 v = num(tmp, &z);
        if (!z.ok) { char w[64]; snprintf(w, sizeof w, "invalid literal for int() with base 16: '%s'", hb); bad(e, "%s", w); return; }
        mem_put(&m->mem.m, a + k / 2, (uint8_t)v, 0);
      }
    }
  }
}

static void machine_new(MnLib *L, Machine *m) {
  memset(m, 0, sizeof *m);
  i64 nf = L->files.n, ns = L->scalars.n;
  m->R = xrealloc(NULL, sizeof(VU *) * (size_t)(nf + 1)); m->R0 = xrealloc(NULL, sizeof(VU *) * (size_t)(nf + 1));
  for (i64 k = 0; k < nf; k++) {
    size_t c = (size_t)L->files.v[k].n;
    m->R[k] = xrealloc(NULL, sizeof(VU) * (c + 1)); memset(m->R[k], 0, sizeof(VU) * (c + 1));
    m->R0[k] = xrealloc(NULL, sizeof(VU) * (c + 1));
  }
  m->S = xrealloc(NULL, sizeof(VU) * (size_t)(ns + 1)); memset(m->S, 0, sizeof(VU) * (size_t)(ns + 1));
  m->S0 = xrealloc(NULL, sizeof(VU) * (size_t)(ns + 1));
}

static void machine_free(MnLib *L, Machine *m) {
  for (i64 k = 0; k < L->files.n; k++) { free(m->R[k]); free(m->R0[k]); }
  free(m->R); free(m->R0); free(m->S); free(m->S0); mem_free(&m->mem.m);
}

static bool same(VU a, VU b) { return a.v == b.v && a.u == b.u; }

static void answer_run(MnLib *L, Machine *m, Run *r, Buf *out) {
  buf_puts(out, "OK\t");
  if (r->has_npc) hx(out, r->npc.v, r->npc.u); else hx(out, r->here + r->size, 0);
  buf_puts(out, "\t");
  buf_puts(out, r->trap ? r->trap : "-");
  buf_puts(out, "\t");
  size_t n0 = out->n;
  for (i64 k = 0; k < L->files.n; k++)
    for (u64 i = 0; i < L->files.v[k].n; i++)
      if (!same(m->R[k][i], m->R0[k][i])) {
        if (out->n > n0) buf_puts(out, ",");
        mn_printf(out, "%s:%llu=", L->files.v[k].name, (unsigned long long)i); hx(out, m->R[k][i].v, m->R[k][i].u);
      }
  if (out->n == n0) buf_puts(out, "-");
  buf_puts(out, "\t"); n0 = out->n;
  for (i64 k = 0; k < L->scalars.n; k++)
    if (!same(m->S[k], m->S0[k])) {
      if (out->n > n0) buf_puts(out, ",");
      mn_printf(out, "%s=", L->scalars.v[k].name); hx(out, m->S[k].v, m->S[k].u);
    }
  if (out->n == n0) buf_puts(out, "-");
  buf_puts(out, "\t"); n0 = out->n;
  for (i64 k = 0; k < r->stores.n; k++) {
    if (k) buf_puts(out, ",");
    mn_printf(out, "%llu@0x%llx=", (unsigned long long)r->stores.v[k].n, (unsigned long long)r->stores.v[k].a);
    hx(out, r->stores.v[k].v, r->stores.v[k].u);
  }
  if (out->n == n0) buf_puts(out, "-");
  buf_puts(out, "\t"); n0 = out->n;
  for (i64 k = 0; k < r->loads.n; k++) {
    if (k) buf_puts(out, ",");
    mn_printf(out, "%llu@0x%llx", (unsigned long long)r->loads.v[k].n, (unsigned long long)r->loads.v[k].a);
  }
  if (out->n == n0) buf_puts(out, "-");
}

static int count_fields(const char *s) { int n = 1; for (; *s; s++) n += *s == '\t'; return n; }

/* One request line (modified in place) -> the answer lines in out, each ending in a newline. */
static void request(MnLib *L, char *line, Buf *out) {
  Bad e = {true, ""};
  volatile int nf = count_fields(line);
  char *s = line, *f[9] = {0};
  for (int i = 0; i < nf && i < 9; i++) f[i] = field(&s, '\t');
  jmp_buf jb;
  L->jb = &jb;
  Machine *volatile mach = NULL;
  size_t n0 = out->n;
  if (setjmp(jb)) {
    if (mach) { machine_free(L, mach); free(mach); }
    out->n = n0; out->d[n0] = 0;
    buf_puts(out, "ERR\t"); buf_puts(out, L->err.d ? L->err.d : ""); buf_puts(out, "\n");
    return;
  }
  if (!strcmp(f[0], "IR") && nf == 4) {
    u64 pc = num(f[2], &e);
    if (!e.ok) goto bad;
    MFound fd;
    MMeaning *m = mn_find(L, f[3], !strcmp(f[1], "p"), &fd);
    if (!m) { buf_puts(out, "NONE\n"); return; }
    MBody ir = mn_bind(L, m, &fd, pc);
    buf_puts(out, "OK\t"); buf_puts(out, m->where); buf_puts(out, "\t"); mn_ir(out, ir); buf_puts(out, "\n");
    return;
  }
  if (!strcmp(f[0], "RUN") && nf == 9) {
    u64 pc = num(f[2], &e), size = num(f[3], &e);
    int undef = !strcmp(f[4], "track") ? 2 : !strcmp(f[4], "stop") ? 1 : 0;
    u64 uval = undef ? 0 : num(f[4], &e);
    if (!e.ok) goto bad;
    Machine *mm = xrealloc(NULL, sizeof *mm);
    machine_new(L, mm);
    mach = mm;
    parse_state(L, mm, f[5], f[6], f[7], &e);
    if (!e.ok) { machine_free(L, mm); free(mm); mach = NULL; goto bad; }
    MFound fd;
    MMeaning *m = mn_find(L, f[8], !strcmp(f[1], "p"), &fd);
    if (!m) { machine_free(L, mm); free(mm); mach = NULL; buf_puts(out, "NONE\n"); return; }
    MBody ir = mn_bind(L, m, &fd, pc);
    for (i64 k = 0; k < L->files.n; k++) memcpy(mm->R0[k], mm->R[k], sizeof(VU) * (size_t)L->files.v[k].n);
    memcpy(mm->S0, mm->S, sizeof(VU) * (size_t)L->scalars.n);
    check_ir(L, ir);
    Run *r = xrealloc(NULL, sizeof *r);
    memset(r, 0, sizeof *r);
    r->L = L; r->m = mm; r->here = pc; r->size = size; r->undef = undef; r->uval = uval;
    if (setjmp(r->jb)) {
      buf_puts(out, "FAULT\t"); buf_puts(out, r->msg.d ? r->msg.d : ""); buf_puts(out, "\n");
    } else {
      body(r, ir);
      answer_run(L, mm, r, out);
      buf_puts(out, "\n");
    }
    free(r->tmp.v); free(r->stores.v); free(r->loads.v); free(r->msg.d); free(r);
    mach = NULL; machine_free(L, mm); free(mm);
    return;
  }
  if (!strcmp(f[0], "SMT") && nf == 5) {
    u64 pc = num(f[2], &e);
    if (!e.ok) goto bad;
    MFound fd;
    MMeaning *m = mn_find(L, f[4], !strcmp(f[1], "p"), &fd);
    if (!m) { buf_puts(out, "NONE\n"); return; }
    MBody ir = mn_bind(L, m, &fd, pc);
    u64 size = num(f[3], &e);
    if (!e.ok) goto bad;
    Buf text = {0};
    mn_smt(L, &text, ir, pc, size, f[4], m->where);
    int lines = 1;
    for (size_t i = 0; i < text.n; i++) lines += text.d[i] == '\n';
    mn_printf(out, "OK\t%d\n", lines);
    buf_puts(out, text.d ? text.d : ""); buf_puts(out, "\n");
    free(text.d);
    return;
  }
  buf_puts(out, "BAD\tunknown request\n");
  return;
bad:
  buf_puts(out, "BAD\t"); buf_puts(out, e.msg); buf_puts(out, "\n");
}

static const char USAGE[] =
  "usage: fiat --meanings LIB[,LIB...]                       requests on stdin (docs/SIMULATE.md)\n"
  "       fiat --meanings LIB[,LIB...] --smt STATEMENT [PC [SIZE]] [--portable]   SMT-LIB2 on stdout\n";

int fp_meanings(int argc, char **argv) {
  if (argc < 1) { fputs(USAGE, stderr); return 2; }
  MnLib *L = xrealloc(NULL, sizeof *L);
  memset(L, 0, sizeof *L);
  if (!mn_load(L, argv[0])) { printf("ERR\t%s\n", L->err.d ? L->err.d : ""); mn_free(L); free(L); return 1; }
  int rc = 0;
  Buf out = {0};
  if (argc == 1) {
    fputs("READY\n", stdout); fflush(stdout);
    Buf line = {0};
    char blk[4096];
    for (bool more = true; more;) {
      line.n = 0;
      more = false;
      while (fgets(blk, sizeof blk, stdin)) {
        buf_puts(&line, blk);
        if (line.n && line.d[line.n - 1] == '\n') { more = true; break; }
      }
      if (!line.n) break;
      more = true;
      size_t n = line.n;
      if (n && line.d[n - 1] == '\n') line.d[--n] = 0;
      if (n && line.d[n - 1] == '\r') line.d[--n] = 0;
      if (!n) continue;
      out.n = 0;
      request(L, line.d, &out);
      arena_reset(&L->tmp);
      fwrite(out.d, 1, out.n, stdout);
      fflush(stdout);
    }
    free(line.d);
  } else if (!strcmp(argv[1], "--smt") && argc >= 3) {
    bool portable = false;
    const char *pos[2] = {"0", "4"}; int np = 0;
    for (int i = 3; i < argc; i++) {
      if (!strcmp(argv[i], "--portable")) portable = true;
      else if (np < 2) pos[np++] = argv[i];
    }
    for (int i = 1; i < argc; i++) if (!strcmp(argv[i], "--portable")) portable = true;
    Buf req = {0};
    mn_printf(&req, "SMT\t%s\t%s\t%s\t%s", portable ? "p" : "n", pos[0], pos[1], argv[2]);
    request(L, req.d, &out);
    free(req.d);
    if (!strncmp(out.d, "OK\t", 3)) fputs(strchr(out.d, '\n') + 1, stdout);
    else { char *nl = strchr(out.d, '\n'); if (nl) *nl = 0; fprintf(stderr, "fiat: %s\n", out.d); rc = 1; }
  } else { fputs(USAGE, stderr); rc = 2; }
  free(out.d);
  mn_free(L); free(L);
  return rc;
}
