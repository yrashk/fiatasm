/* lift.c – `fiatm lift`: native machine code to portable Lira, from rules and meanings alone (#17, #108, #128).
 *
 *   fiatm lift x64|a64|rv64 IMAGE [BASE]     BASE hex, default 400000; prints Lira, one label per native statement
 *
 * Bytes decode by running the native rules backwards (dis.c). Each statement, or a window of two such as x86
 * `cmp` + `jl`, lifts to the first Lira statement whose portable meaning (lib/lira-means.fi and the ABI meanings
 * in lib/lira-{arch}.fi) agrees with the native meaning on sampled machine states (vm.c):
 *
 * 1. Candidates are the Lira patterns with a meaning, standalone first, then attached meanings of `lira-*` rules,
 *    filled with the window's own operands: its registers renamed through the Lira names the target library
 *    declares (r0..r6, s0..s4, ctx), and its numbers. A code address in a `t` operand prints as its label.
 *    A register where SPEC 7 takes a constant is not Lira: its meaning traps, so it never survives.
 * 2. A candidate survives when, on every sampled state its meaning defines, it gives the same next pc, trap,
 *    registers, memory writes and non-flag scalars as the native window, and it defines at least one state.
 *    `undefined` in a native meaning reads as 0; in a Lira meaning it leaves the state out.
 * 3. Flags are not Lira state: a window's flags must be dead after it (no later statement reads one before
 *    writing it, following branches; a return or an indirect jump ends them, as the ABI does).
 *
 * There is no instruction table: an instruction without a lift is refused, with the reason. The lifter does not
 * prove; spikes/lsp_check.py proves every lifted window with Z3 (tools/mmodel.py), as Python only checks.
 * Output depends only on the image, the base and the libraries (fixed seeds, no hash order). */
#define _POSIX_C_SOURCE 200809L
#include "sim.h"
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define WINDOW 2          /* statements lifted together at most: a flag producer and its consumer */
#define TRIES 64          /* sampled states per candidate */
#define MAXROWS 4096

static void *xcalloc(size_t n, size_t k) {
  void *p = calloc(n ? n : 1, k ? k : 1);
  if (!p) { fprintf(stderr, "lift: out of memory\n"); exit(2); }
  return p;
}

static const char *const FLAGS_X64[] = {"cf", "pf", "af", "zf", "sf", "of", NULL};
static const char *const FLAGS_A64[] = {"nf", "zf", "cf", "vf", NULL};
static const char *const FLAGS_NONE[] = {NULL};

/* ---------------------------------------------------------------- sparse memory: written bytes over a fill */

typedef struct { u64 a; uint8_t b; } Byte;
typedef struct { Byte *v; int n, cap; } Mem;

static uint8_t fill(u64 a) { return (uint8_t)(((unsigned __int128)a * 0x9E3779B97F4A7C15ull) >> 17); }
static int mem_find(const Mem *M, u64 a) { for (int i = 0; i < M->n; i++) if (M->v[i].a == a) return i; return -1; }
static int mem_load(fm_mach *m, int n, u64 a, u64 *v) {
  Mem *M = m->mem; u64 r = 0;
  for (int k = 0; k < n; k++) { u64 x = a + (u64)k; int i = mem_find(M, x); r |= (u64)(i >= 0 ? M->v[i].b : fill(x)) << (8 * k); }
  *v = r;
  return 0;
}
static void mem_put(Mem *M, int n, u64 a, u64 v) {
  for (int k = 0; k < n; k++) {
    u64 x = a + (u64)k; int i = mem_find(M, x);
    if (i < 0) {
      if (M->n == M->cap) { M->cap = M->cap ? 2 * M->cap : 16; M->v = realloc(M->v, sizeof *M->v * (size_t)M->cap); }
      i = M->n++; M->v[i].a = x;
    }
    M->v[i].b = (uint8_t)(v >> (8 * k));
  }
}
static int mem_store(fm_mach *m, int n, u64 a, u64 v) { mem_put(m->mem, n, a, v); return 0; }
static int mem_same(const Mem *a, const Mem *b) {
  if (a->n != b->n) return 0;
  for (int i = 0; i < a->n; i++) { int j = mem_find(b, a->v[i].a); if (j < 0 || b->v[j].b != a->v[i].b) return 0; }
  return 1;
}

/* ---------------------------------------------------------------- machine states in the native library's shape */

typedef struct { u64 **R; u64 *S; Mem mem; } State;

typedef struct {
  const char *arch;
  fm_lib *N, *L;                 /* native library; Lira library (lira-{arch}.fi, lira-means.fi) */
  fm_dis *D;
  fm_mach *nm, *lm;              /* a machine for each; states are copied in and out */
  const char *const *flags;
  const char *lira_of[64];       /* native register index -> Lira name, from the Lira library's `reg` class */
  int *lf_of_n, *ls_of_n;        /* Lira file / scalar index for each native one, -1 none */
  fm_pat **pats; int npats;      /* candidate patterns in the order tried */
  char *jumps;                   /* jumps[i]: pattern i's meaning may set the pc */
} Lifter;

static State *state_new(Lifter *X) {
  State *s = xcalloc(1, sizeof *s);
  int nf = fm_lib_nfiles(X->N);
  s->R = xcalloc((size_t)nf + 1, sizeof *s->R);
  for (int i = 0; i < nf; i++) s->R[i] = xcalloc((size_t)fm_lib_file(X->N, i)->count + 1, sizeof(u64));
  s->S = xcalloc((size_t)fm_lib_nscalars(X->N) + 1, sizeof(u64));
  return s;
}
static void state_copy(Lifter *X, State *d, const State *s) {
  for (int i = 0; i < fm_lib_nfiles(X->N); i++) memcpy(d->R[i], s->R[i], sizeof(u64) * (size_t)fm_lib_file(X->N, i)->count);
  memcpy(d->S, s->S, sizeof(u64) * (size_t)fm_lib_nscalars(X->N));
  d->mem.n = 0;
  for (int i = 0; i < s->mem.n; i++) mem_put(&d->mem, 1, s->mem.v[i].a, s->mem.v[i].b);
}
static void state_free(Lifter *X, State *s) {
  for (int i = 0; i < fm_lib_nfiles(X->N); i++) free(s->R[i]);
  free(s->R); free(s->S); free(s->mem.v); free(s);
}
static int is_flag(Lifter *X, const char *n) { for (int i = 0; X->flags[i]; i++) if (!strcmp(X->flags[i], n)) return 1; return 0; }

/* Copy a state into a machine (native: the native library's, same shape; else the Lira library's, by name). */
static void put(Lifter *X, fm_mach *m, State *s, int native) {
  int nf = fm_lib_nfiles(X->N), ns = fm_lib_nscalars(X->N);
  if (native) {
    for (int i = 0; i < nf; i++) memcpy(m->R[i], s->R[i], sizeof(u64) * (size_t)fm_lib_file(X->N, i)->count);
    memcpy(m->S, s->S, sizeof(u64) * (size_t)ns);
  } else {
    for (int i = 0; i < fm_lib_nscalars(X->L); i++) m->S[i] = 0;
    for (int i = 0; i < nf; i++) if (X->lf_of_n[i] >= 0) {
      int c = fm_lib_file(X->N, i)->count, d = fm_lib_file(X->L, X->lf_of_n[i])->count;
      memcpy(m->R[X->lf_of_n[i]], s->R[i], sizeof(u64) * (size_t)(c < d ? c : d));
    }
    for (int i = 0; i < ns; i++) if (X->ls_of_n[i] >= 0) m->S[X->ls_of_n[i]] = s->S[i];
  }
  m->mem = &s->mem;
}
static void get(Lifter *X, fm_mach *m, State *s, int native) {
  int nf = fm_lib_nfiles(X->N), ns = fm_lib_nscalars(X->N);
  if (native) {
    for (int i = 0; i < nf; i++) memcpy(s->R[i], m->R[i], sizeof(u64) * (size_t)fm_lib_file(X->N, i)->count);
    memcpy(s->S, m->S, sizeof(u64) * (size_t)ns);
  } else {
    for (int i = 0; i < nf; i++) if (X->lf_of_n[i] >= 0) {
      int c = fm_lib_file(X->N, i)->count, d = fm_lib_file(X->L, X->lf_of_n[i])->count;
      memcpy(s->R[i], m->R[X->lf_of_n[i]], sizeof(u64) * (size_t)(c < d ? c : d));
    }
    for (int i = 0; i < ns; i++) if (X->ls_of_n[i] >= 0) s->S[i] = m->S[X->ls_of_n[i]];
  }
}

/* splitmix64, seeded by the candidate's text: the states depend on nothing else */
static u64 mix(u64 *x) { u64 z = (*x += 0x9E3779B97F4A7C15ull); z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ull; z = (z ^ (z >> 27)) * 0x94D049BB133111EBull; return z ^ (z >> 31); }
static u64 seed_of(const char *s) { u64 h = 0xcbf29ce484222325ull; for (; *s; s++) h = (h ^ (uint8_t)*s) * 0x100000001b3ull; return h; }

/* State k of a candidate: odd states draw every register from a few values: a random one, a small one, an
 * address, 0, and each number of the window with its neighbours, so equal operands, compares with the window's
 * constants and small shift counts are common; even states are uniformly random. Sampling only filters: a
 * candidate that survives is not proved (spikes/lsp_check.py proves it). */
static void sample(Lifter *X, State *s, u64 *rng, int k, const u64 *nums, int nnums) {
  u64 vals[3 + 3 * 16 + 1] = {mix(rng), mix(rng) % 64, 0x401000 + mix(rng) % 4096, 0};
  int nv = 4;
  for (int i = 0; i < nnums && i < 16; i++) { vals[nv++] = nums[i]; vals[nv++] = nums[i] - 1; vals[nv++] = nums[i] + 1; }
  for (int i = 0; i < fm_lib_nfiles(X->N); i++)
    for (int r = 0; r < fm_lib_file(X->N, i)->count; r++) s->R[i][r] = k % 2 ? vals[mix(rng) % (u64)nv] : mix(rng);
  for (int i = 0; i < fm_lib_nscalars(X->N); i++) {
    int b = fm_lib_scalar(X->N, i)->bits;
    s->S[i] = b >= 64 ? mix(rng) : mix(rng) & (((u64)1 << b) - 1);
  }
  s->mem.n = 0;
}

/* ---------------------------------------------------------------- decoded rows and IR walks */

typedef struct { u64 at; int size; char *text; fm_body *ir; fm_code *code; } Row;

static int reads_x(const fm_x *x, const char *const *live, int nlive) {
  if (!x) return 0;
  if (x->k == X_ST) for (int i = 0; i < nlive; i++) if (!strcmp(x->s, live[i])) return 1;
  if (reads_x(x->a, live, nlive) || reads_x(x->b, live, nlive)) return 1;
  for (int i = 0; i < x->nargs; i++) if (reads_x(x->args[i], live, nlive)) return 1;
  return 0;
}

/* The value of x when built only from constants and known temporaries (env), else 0 with *ok = 0. */
typedef struct { const char *n[64]; u64 v[64]; int k; } Env;
static u64 fold(const fm_x *x, const Env *E, int *ok) {
  if (x->k == X_K) return x->v;
  if (x->k == X_TMP) { for (int i = E->k - 1; i >= 0; i--) if (!strcmp(E->n[i], x->s)) return E->v[i]; *ok = 0; return 0; }
  if (x->k == X_BIN) {
    u64 a = fold(x->a, E, ok), b = fold(x->b, E, ok);
    if (!*ok) return 0;
    const char *o = x->s;
    if (!strcmp(o, "==")) return a == b;
    if (!strcmp(o, "!=")) return a != b;
    if (!strcmp(o, "+")) return a + b;
    if (!strcmp(o, "-")) return a - b;
    if (!strcmp(o, "&")) return a & b;
    if (!strcmp(o, "|")) return a | b;
    if (!strcmp(o, "^")) return a ^ b;
  }
  *ok = 0;
  return 0;
}
static void env_set(Env *E, const char *n, int known, u64 v) {
  for (int i = 0; i < E->k; i++) if (!strcmp(E->n[i], n)) { E->n[i] = E->n[--E->k]; E->v[i] = E->v[E->k]; break; }
  if (known && E->k < 64) { E->n[E->k] = n; E->v[E->k++] = v; }
}

typedef struct { const char *v[16]; int n; } Live;
static void live_drop(Live *l, const char *n) { for (int i = 0; i < l->n; i++) if (!strcmp(l->v[i], n)) { l->v[i] = l->v[--l->n]; return; } }
static void live_union(Live *a, const Live *b) {
  for (int i = 0; i < b->n; i++) {
    int has = 0; for (int j = 0; j < a->n; j++) if (!strcmp(a->v[j], b->v[i])) has = 1;
    if (!has && a->n < 16) a->v[a->n++] = b->v[i];
  }
}

/* Walk body in order. Returns 1 when a statement reads a live flag before writing it; *live becomes what stays
 * live after it. An `if` whose condition folds takes only its arm; otherwise a flag dies only if both arms
 * write it. */
static int flags_scan(const fm_body *b, Live *live, Env env) {
  for (int i = 0; i < b->n; i++) {
    const fm_s *x = b->v[i];
    if (x->k == S_IF) {
      if (reads_x(x->a, live->v, live->n)) return 1;
      int ok = 1; u64 c = fold(x->a, &env, &ok);
      if (ok) { if (flags_scan(c ? &x->th : &x->el, live, env)) return 1; continue; }
      Live l1 = *live, l2 = *live;
      if (flags_scan(&x->th, &l1, env) || flags_scan(&x->el, &l2, env)) return 1;
      *live = l1; live_union(live, &l2);
      continue;
    }
    if (reads_x(x->a, live->v, live->n) || reads_x(x->b, live->v, live->n) || reads_x(x->c, live->v, live->n)) return 1;
    if (x->k == S_WST) live_drop(live, x->s);
    else if (x->k == S_WTMP) { int ok = 1; u64 v = fold(x->a, &env, &ok); env_set(&env, x->s, ok, v); }
  }
  return 0;
}

/* pc writes anywhere in body: counts all, and those to a constant (their targets in t[]) */
static void pcs(const fm_body *b, int *all, u64 *t, int *nt, int *has_if) {
  for (int i = 0; i < b->n; i++) {
    const fm_s *x = b->v[i];
    if (x->k == S_WPC) { (*all)++; if (x->a->k == X_K && *nt < 16) t[(*nt)++] = x->a->v; }
    if (x->k == S_IF) { if (has_if) *has_if = 1; pcs(&x->th, all, t, nt, NULL); pcs(&x->el, all, t, nt, NULL); }
  }
}

static int row_at(const Row *rows, int n, u64 a) { for (int i = 0; i < n; i++) if (rows[i].at == a) return i; return -1; }

/* No statement from row k on reads a flag before writing it, following branches. */
static int flags_dead(Lifter *X, const Row *rows, int n, int k, char *seen) {
  if (!X->flags[0]) return 1;
  Live live = {0};
  for (int i = 0; X->flags[i]; i++) live.v[live.n++] = X->flags[i];
  while (k < n && live.n) {
    if (seen[k]) return 1;
    seen[k] = 1;
    Env env = {0};
    if (flags_scan(rows[k].ir, &live, env)) return 0;
    int all = 0, nt = 0, has_if = 0; u64 t[16];
    pcs(rows[k].ir, &all, t, &nt, &has_if);
    if (all) {
      if (nt != all) return 1;             /* a return or an indirect jump: flags do not cross it (ABI) */
      for (int i = 0; i < nt; i++) { int j = row_at(rows, n, t[i]); if (j >= 0 && !flags_dead(X, rows, n, j, seen)) return 0; }
      if (!has_if) return 1;               /* an unconditional jump: its target was followed */
    }
    k++;
  }
  return 1;
}

/* ---------------------------------------------------------------- running a window and a candidate */

typedef struct { u64 npc; const char *trap; int undefined; } Out;

static int run_native(Lifter *X, Row *win, int w, State *s, Out *o) {
  fm_mach *m = X->nm;
  put(X, m, s, 1);
  m->undef_stop = 0; m->undef_val = 0;
  u64 pc = win[0].at, end = win[w - 1].at + (u64)win[w - 1].size;
  o->trap = NULL; o->undefined = 0;
  for (int step = 0; step <= w; step++) {
    int k = -1; for (int i = 0; i < w; i++) if (win[i].at == pc) k = i;
    if (k < 0) break;
    u64 npc; const char *trap; int steps;
    if (fm_exec(m, win[k].code, &npc, &trap, &steps)) { fprintf(stderr, "lift: %s at %#llx: %s\n", win[k].text, (unsigned long long)pc, m->fault); return -1; }
    if (trap) { o->trap = trap; break; }
    if (npc <= win[k].at && npc != end) { pc = npc; break; }
    pc = npc;
  }
  o->npc = pc;
  get(X, m, s, 1);
  return 0;
}

static void run_lira(Lifter *X, fm_code *c, State *s, Out *o) {
  fm_mach *m = X->lm;
  put(X, m, s, 0);
  m->undef_stop = 1;
  const char *trap; int steps;
  o->trap = NULL; o->undefined = 0;
  if (fm_exec(m, c, &o->npc, &trap, &steps)) { o->undefined = 1; return; }    /* only `undefined` faults here */
  o->trap = trap;
  get(X, m, s, 0);
}

/* The candidate agrees with the native window on every sampled state it defines, and defines one. */
static int agrees(Lifter *X, Row *win, int w, const char *stmt, u64 origin, u64 end, const u64 *nums, int nnums,
                  State *base, State *a, State *b) {
  fm_found f;
  fm_meaning *mn = fm_find(X->L, stmt, 1, &f);
  if (!mn) return 0;
  fm_label lab = {"$", origin};
  fm_body *ir = fm_bind(X->L, mn, &f, &lab, 1);
  if (!ir) return 0;
  fm_stmt one = {origin, (int)(end - origin), stmt, ir};
  fm_code *c = fm_compile(X->lm, &one, 1, 0);
  if (!c) return 0;
  u64 rng = seed_of(stmt);
  int defined = 0;
  for (int k = 0; k < TRIES; k++) {
    sample(X, base, &rng, k, nums, nnums);
    state_copy(X, a, base); state_copy(X, b, base);
    Out na, nb;
    if (run_native(X, win, w, a, &na)) return 0;
    run_lira(X, c, b, &nb);
    if (nb.undefined) continue;
    if (na.npc != nb.npc || !na.trap != !nb.trap || (na.trap && strcmp(na.trap, nb.trap))) return 0;
    for (int i = 0; i < fm_lib_nfiles(X->N); i++)
      if (memcmp(a->R[i], b->R[i], sizeof(u64) * (size_t)fm_lib_file(X->N, i)->count)) return 0;
    for (int i = 0; i < fm_lib_nscalars(X->N); i++)
      if (a->S[i] != b->S[i] && !is_flag(X, fm_lib_scalar(X->N, i)->name)) return 0;
    if (!mem_same(&a->mem, &b->mem)) return 0;
    defined = 1;
  }
  return defined;
}

/* ---------------------------------------------------------------- candidates */

static int same_item(const fm_item *a, const fm_item *b) {
  if (a->cap != b->cap) return 0;
  if (a->cap) return !strcmp(a->name, b->name) && !a->cls == !b->cls && (!a->cls || !strcmp(a->cls, b->cls));
  if (a->lit.k != b->lit.k) return 0;
  return a->lit.k == 'n' ? a->lit.n == b->lit.n : !strcmp(a->lit.s, b->lit.s);
}
static int same_pat(const fm_pat *a, const fm_pat *b) {
  if (a->n != b->n) return 0;
  for (int i = 0; i < a->n; i++) if (!same_item(&a->v[i], &b->v[i])) return 0;
  return 1;
}
/* A meaning, as written or bound, may set the pc. Traps do not count: a native divide traps where Lira's is
 * undefined, and the two still agree on every state Lira defines. */
static int may_jump(const fm_body *b) {
  for (int i = 0; i < b->n; i++) {
    const fm_s *x = b->v[i];
    if (x->k == S_WPC || (x->k == S_SET && !strcmp(x->s, "pc"))) return 1;
    if (x->k == S_IF && (may_jump(&x->th) || may_jump(&x->el))) return 1;
  }
  return 0;
}
static void add_pat(Lifter *X, fm_meaning *m) {
  for (int i = 0; i < X->npats; i++) if (same_pat(X->pats[i], &m->pat)) return;
  X->pats = realloc(X->pats, sizeof *X->pats * (size_t)(X->npats + 1));
  X->jumps = realloc(X->jumps, (size_t)(X->npats + 1));
  X->jumps[X->npats] = (char)may_jump(&m->body);
  X->pats[X->npats++] = &m->pat;
}
static const char *base_name(const char *p) { const char *s = strrchr(p, '/'); return s ? s + 1 : p; }

/* Portable Lira statement patterns with a meaning, in the order candidates are tried. */
static void lira_patterns(Lifter *X) {
  for (int i = 0; i < fm_lib_nstandalone(X->L); i++) add_pat(X, fm_lib_standalone(X->L, i));
  for (int i = 0; i < fm_lib_nrules(X->L); i++) {
    fm_rule *r = fm_lib_rule(X->L, i);
    if (r->meaning && !strncmp(base_name(r->file), "lira-", 5) && strncmp(r->head, "l.", 2) && strncmp(r->head, "q.", 2)
        && strcmp(r->head, "begin"))
      add_pat(X, r->meaning);
  }
}

typedef struct { char v[16][32]; int n; } Words;
static void words_add(Words *w, const char *s) {
  for (int i = 0; i < w->n; i++) if (!strcmp(w->v[i], s)) return;
  if (w->n < 16) snprintf(w->v[w->n++], sizeof w->v[0], "%s", s);
}
static int is_num(const char *s) { if (*s == '-') s++; if (!*s) return 0; for (; *s; s++) if (*s < '0' || *s > '9') return 0; return 1; }

/* The window's registers (as Lira names) and numbers, in order of appearance after each head. */
static void operands(Lifter *X, Row *win, int w, Words *regs, Words *nums) {
  regs->n = nums->n = 0;
  for (int k = 0; k < w; k++) {
    const char *p = win[k].text; int first = 1;
    while (*p) {
      const char *q = p;
      if (*q == '-') q++;
      const char *e = q;
      while (*e == '_' || (*e >= '0' && *e <= '9') || (*e >= 'a' && *e <= 'z') || (*e >= 'A' && *e <= 'Z')) e++;
      if (e == q) { p++; continue; }
      char tok[64]; size_t n = (size_t)(e - p) < sizeof tok - 1 ? (size_t)(e - p) : sizeof tok - 1;
      memcpy(tok, p, n); tok[n] = 0;
      p = e;
      if (first) { first = 0; continue; }
      int ri = -1;
      for (int i = 0; i < fm_lib_nregs(X->N); i++) if (!strcmp(fm_lib_reg(X->N, i)->name, tok)) ri = i;
      if (ri >= 0) { u64 v = fm_lib_reg(X->N, ri)->v; if (v < 64 && X->lira_of[v]) words_add(regs, X->lira_of[v]); }
      else if (is_num(tok)) { char b[32]; snprintf(b, sizeof b, "%lld", strtoll(tok, NULL, 10)); words_add(nums, b); }
    }
  }
}

/* The statement for pattern p with values val[] for its captures; labels: a code address in `t` is its label. */
static void render(const fm_pat *p, char val[][32], const Row *rows, int nrows, int labels, char *out, size_t cap) {
  size_t n = 0; int c = 0; out[0] = 0;
  for (int i = 0; i < p->n; i++) {
    char word[64];
    if (!p->v[i].cap) { char *t = fm_toks_text(&p->v[i].lit, 1); snprintf(word, sizeof word, "%s", t); free(t); }
    else {
      const char *v = val[c++];
      if (labels && !strcmp(p->v[i].name, "t") && is_num(v) && row_at(rows, nrows, (u64)strtoll(v, NULL, 10)) >= 0)
        snprintf(word, sizeof word, "L_%llx", (unsigned long long)strtoll(v, NULL, 10));
      else snprintf(word, sizeof word, "%s", v);
    }
    n += (size_t)snprintf(out + n, n < cap ? cap - n : 0, "%s%s", i ? " " : "", word);
  }
  /* ' ,' -> ',', '[ ' -> '[', ' ]' -> ']' */
  char *d = out;
  for (const char *s = out; *s; s++) {
    if (s[0] == ' ' && (s[1] == ',' || s[1] == ']')) continue;
    if (s[0] == '[' && s[1] == ' ') { *d++ = '['; s++; continue; }
    *d++ = *s;
  }
  *d = 0;
}

/* The first candidate for the window that agrees; writes its labelled text to out. */
static int lift_window(Lifter *X, Row *rows, int nrows, int k, int w, char *out, size_t cap, long *tried) {
  Row *win = rows + k;
  u64 origin = win[0].at, end = win[w - 1].at + (u64)win[w - 1].size;
  Words regs, nums;
  operands(X, win, w, &regs, &nums);
  u64 nv[16];
  for (int i = 0; i < nums.n; i++) nv[i] = (u64)strtoll(nums.v[i], NULL, 10);
  State *base = state_new(X), *a = state_new(X), *b = state_new(X);
  int found = 0;
  int jumps = 0;
  for (int k2 = 0; k2 < w; k2++) jumps |= may_jump(win[k2].ir);
  for (int pi = 0; pi < X->npats && !found; pi++) {
    const fm_pat *p = X->pats[pi];
    if (X->jumps[pi] != jumps) continue;     /* a window that may branch lifts to a statement that may, and back */
    int caps[32], nc = 0;
    for (int i = 0; i < p->n && nc < 32; i++) if (p->v[i].cap) caps[nc++] = i;
    int size[32], at[32]; long total = 1;
    for (int c = 0; c < nc; c++) { size[c] = p->v[caps[c]].cls ? regs.n : regs.n + nums.n; at[c] = 0; total *= size[c]; }
    for (long it = 0; it < total && !found; it++) {
      char val[32][32];
      for (int c = 0; c < nc; c++) snprintf(val[c], sizeof val[c], "%s", at[c] < regs.n ? regs.v[at[c]] : nums.v[at[c] - regs.n]);
      char stmt[512];
      render(p, val, rows, nrows, 0, stmt, sizeof stmt);
      (*tried)++;
      if (agrees(X, win, w, stmt, origin, end, nv, nums.n, base, a, b)) { render(p, val, rows, nrows, 1, out, cap); found = 1; }
      for (int c = nc - 1; c >= 0; c--) { if (++at[c] < size[c]) break; at[c] = 0; }   /* itertools.product order */
    }
  }
  state_free(X, base); state_free(X, a); state_free(X, b);
  return found;
}

/* ---------------------------------------------------------------- the command */

typedef struct { char *d; size_t n, cap; } Buf;
static void out_printf(Buf *o, const char *fmt, ...) {
  va_list ap; va_start(ap, fmt);
  char buf[1024]; int k = vsnprintf(buf, sizeof buf, fmt, ap);
  va_end(ap);
  if (k < 0) return;
  if (o->n + (size_t)k + 1 > o->cap) { o->cap = 2 * (o->n + (size_t)k + 1); o->d = realloc(o->d, o->cap); }
  memcpy(o->d + o->n, buf, (size_t)k + 1); o->n += (size_t)k;
}

static int setup(Lifter *X, const char *arch) {
  char np[4096], lp[4096], mp[4096];
  snprintf(np, sizeof np, "%s/lib/%s.fi", FM_ROOT, arch);
  snprintf(lp, sizeof lp, "%s/lib/lira-%s.fi", FM_ROOT, arch);
  snprintf(mp, sizeof mp, "%s/lib/lira-means.fi", FM_ROOT);
  const char *npaths[1] = {np}, *lpaths[2] = {lp, mp};
  X->arch = arch;
  X->flags = !strcmp(arch, "x64") ? FLAGS_X64 : !strcmp(arch, "a64") ? FLAGS_A64 : FLAGS_NONE;
  if (!(X->N = fm_lib_new(npaths, 1, NULL, 0)) || !(X->L = fm_lib_new(lpaths, 2, NULL, 0)) || !(X->D = fm_dis_new(np, NULL))) {
    fprintf(stderr, "lift: %s\n", fm_error()); return -1;
  }
  X->nm = fm_mach_new(X->N); X->nm->load = mem_load; X->nm->store = mem_store;
  X->lm = fm_mach_new(X->L); X->lm->load = mem_load; X->lm->store = mem_store;
  for (int i = 0; i < fm_lib_nregs(X->L); i++) {
    const fm_reg *r = fm_lib_reg(X->L, i);
    const char *n = r->name;
    int lira = (n[0] == 'r' && n[1] >= '0' && n[1] <= '6' && !n[2]) || (n[0] == 's' && n[1] >= '0' && n[1] <= '4' && !n[2])
               || !strcmp(n, "ctx");
    if (lira && !strcmp(r->cls, "reg") && r->v < 64) X->lira_of[r->v] = n;
  }
  int nf = fm_lib_nfiles(X->N), ns = fm_lib_nscalars(X->N);
  X->lf_of_n = xcalloc((size_t)nf + 1, sizeof(int)); X->ls_of_n = xcalloc((size_t)ns + 1, sizeof(int));
  for (int i = 0; i < nf; i++) X->lf_of_n[i] = fm_lib_file_index(X->L, fm_lib_file(X->N, i)->name);
  for (int i = 0; i < ns; i++) X->ls_of_n[i] = fm_lib_scalar_index(X->L, fm_lib_scalar(X->N, i)->name);
  lira_patterns(X);
  return 0;
}

int fm_lift_main(int argc, char **argv) {
  if (argc < 2 || (strcmp(argv[0], "x64") && strcmp(argv[0], "a64") && strcmp(argv[0], "rv64"))) {
    fprintf(stderr, "usage: fiatm lift x64|a64|rv64 IMAGE [BASE_HEX]\n"); return 2;
  }
  FILE *f = fopen(argv[1], "rb");
  if (!f) { perror(argv[1]); return 1; }
  size_t n = 0, cap = 1 << 16; uint8_t *code = malloc(cap); size_t k;
  while (code && (k = fread(code + n, 1, cap - n, f)) > 0) { n += k; if (n == cap) code = realloc(code, cap *= 2); }
  fclose(f);
  if (!code) return 2;
  u64 base = argc > 2 ? strtoull(argv[2], NULL, 16) : 0x400000;
  Lifter X; memset(&X, 0, sizeof X);
  if (setup(&X, argv[0])) return 1;

  /* decode */
  Row *rows = xcalloc(MAXROWS, sizeof *rows); int nrows = 0;
  char text[4096];
  for (size_t o = 0; o < n; ) {
    size_t w = n - o < 64 ? n - o : 64;
    int size = 0, pref = 1;
    if (!fm_dis_one(X.D, code + o, w, base + o, 1, text, sizeof text, &size, &pref)) {
      fprintf(stderr, "lift: cannot decode %02x at %#llx\n", code[o], (unsigned long long)(base + o)); return 1;
    }
    fm_found fd;
    fm_meaning *m = fm_find(X.N, text, 0, &fd);
    if (!m) { fprintf(stderr, "lift: no meaning for '%s' at %#llx\n", text, (unsigned long long)(base + o)); return 1; }
    fm_label lab = {"$", base + o};
    fm_body *ir = fm_bind(X.N, m, &fd, &lab, 1);
    if (!ir) { fprintf(stderr, "lift: %s: %s\n", text, fm_error()); return 1; }
    if (nrows == MAXROWS) { fprintf(stderr, "lift: more than %d statements\n", MAXROWS); return 1; }
    Row *r = &rows[nrows++];
    r->at = base + o; r->size = size; r->text = strdup(text); r->ir = ir;
    fm_stmt s = {r->at, size, r->text, ir};
    if (!(r->code = fm_compile(X.nm, &s, 1, 0))) { fprintf(stderr, "lift: %s: %s\n", text, fm_error()); return 1; }
    o += (size_t)size;
  }

  /* branch targets: a window may not have one inside it */
  u64 targets[MAXROWS]; int ntargets = 0;
  for (int i = 0; i < nrows; i++) { int all = 0, nt = 0; u64 t[16]; pcs(rows[i].ir, &all, t, &nt, NULL); for (int j = 0; j < nt && ntargets < MAXROWS; j++) targets[ntargets++] = t[j]; }

  Buf out = {0};
  long tried = 0;
  char *seen = xcalloc((size_t)nrows + 1, 1);
  for (int i = 0; i < nrows; ) {
    char stmt[512]; int done = 0;
    for (int w = 1; w <= WINDOW && !done; w++) {
      if (i + w > nrows) break;
      int inside = 0;
      for (int j = 1; j < w; j++) for (int t = 0; t < ntargets; t++) if (targets[t] == rows[i + j].at) inside = 1;
      if (inside) break;                    /* a branch lands inside: the window is not one statement */
      memset(seen, 0, (size_t)nrows);
      if (!flags_dead(&X, rows, nrows, i + w, seen)) continue;
      if (lift_window(&X, rows, nrows, i, w, stmt, sizeof stmt, &tried)) done = w;
    }
    if (!done) { fprintf(stderr, "lift: refusing to lift '%s' at %#llx: no Lira statement has its meaning\n", rows[i].text, (unsigned long long)rows[i].at); return 1; }
    for (int j = 0; j < done; j++) out_printf(&out, "L_%llx:\n", (unsigned long long)rows[i + j].at);
    out_printf(&out, "    %s\n", stmt);
    i += done;
  }
  if (out.d) fputs(out.d, stdout);               /* all or nothing, as a refusal prints no Lira */
  if (getenv("FIATM_LIFT_STATS")) fprintf(stderr, "lift: %d statements, %ld candidates tried\n", nrows, tried);
  return 0;
}
