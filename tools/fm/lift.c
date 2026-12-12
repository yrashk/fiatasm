/* lift.c – `fiatm lift`: native machine code to portable Lira, from rules and meanings alone (#17, #108, #128, #148).
 *
 *   fiatm lift x64|a64|rv64 IMAGE [BASE] [--red-zone N]
 *       BASE hex, default 400000; prints Lira, one label per native statement. N: the bytes below the stack pointer
 *       the ABI keeps (default 128 on x64, System V; 0 on a64 and rv64, Linux).
 *
 * Bytes decode by running the native rules backwards (dis.c). A window of up to WINDOW statements (x86 `cmp` +
 * `jl`; the ten of x64 `div`) lifts to the first Lira statement whose portable meaning (lib/lira-means.fi and the
 * ABI meanings in lib/lira-{arch}.fi) agrees with the native meaning on sampled machine states (vm.c):
 *
 * 1. Candidates are the Lira patterns with a meaning, standalone first, then attached meanings of `lira-*` rules,
 *    filled with the window's own operands: its registers renamed through the Lira names the target library
 *    declares (r0..r6, s0..s4, ctx), its numbers, the small constants its meanings fold to (AArch64 UBFM's
 *    `64 - immr` is an LSL count) and the code addresses it computes. A code address is `lea`, never `set`, and
 *    prints as its label. A register where SPEC 7 takes a constant is not Lira: its meaning traps.
 * 2. A candidate survives when, on every sampled state its meaning defines, it gives the same next pc, trap,
 *    registers, memory writes and non-flag scalars as the native window, and it defines at least one state.
 *    `undefined` in a native meaning reads as 0; in a Lira meaning it leaves the state out. States are TRIES
 *    random ones, then one per pair of the window's registers made equal and per register set to each of its
 *    numbers, so a compare is decided on equal operands, not by chance. A window of more statements must also agree
 *    on RICH states drawn wider (sample_rich): it may compute what is almost always one constant.
 * 3. Not Lira state, so a window may leave them changed when nothing reads them after it (following branches; a
 *    return or an indirect jump ends them, as the ABI does): flags, which must be dead; the lowering scratch
 *    registers `t0`/`t1`; and up to STACK_DEAD bytes below the final stack pointer (a lowering that saves registers
 *    there), which within the ABI's red zone must be shown unread (stack_dead). The output says which:
 *    `; dead t1 = reg[11], stack 16`.
 * 4. Windows are chosen from the end back: at each statement the window with the fewest Lira statements for it
 *    and the rest, the shortest of those (rv64 `set r6, 0x123456789` is one `set`, not seven statements).
 * 5. A Lira statement with no meaning (`dev N`, `sys.*`: they leave the program) lifts a window when it assembles
 *    there to exactly the window's bytes (`; by bytes`).
 *
 * There is no instruction table: an instruction without a lift is refused, with the reason. FIATM_LIFT_WHY=STMT
 * prints why the candidate STMT is rejected. The lifter does not prove; tools/lift_check.py proves every lifted
 * window with Z3 (tools/mmodel.py), and checks a `by bytes` one by assembling it: Python only checks.
 * Output depends only on the image, the base and the libraries (fixed seeds, no hash order). */
#define _POSIX_C_SOURCE 200809L
#include "sim.h"
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <sys/wait.h>
#include <unistd.h>

#define WINDOW 12         /* statements lifted together at most: the longest lowering of one Lira statement */
#define TRIES 64          /* sampled states per candidate */
#define RICH 256          /* and richer ones for a window of more statements, once it agrees on those */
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
#define STACK_DEAD 256      /* bytes below the stack pointer a window may leave changed */
static uint8_t mem_at(const Mem *M, u64 a) { int i = mem_find(M, a); return i >= 0 ? M->v[i].b : fill(a); }
/* Memory agrees, except bytes in [sp - STACK_DEAD, sp): there *below grows to cover each difference. Below the
   stack pointer is not Lira state (Lira never addresses the stack); a lowering that saves registers there and
   restores them (x64 `div`) leaves them changed. */
static int mem_agree(const Mem *a, const Mem *b, u64 sp, int *below) {
  for (int pass = 0; pass < 2; pass++) {
    const Mem *m = pass ? b : a;
    for (int i = 0; i < m->n; i++) {
      u64 x = m->v[i].a;
      if (mem_at(a, x) == mem_at(b, x)) continue;
      u64 d = sp - x;
      if (d < 1 || d > STACK_DEAD) return 0;
      if ((int)d > *below) *below = (int)d;
    }
  }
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
  int gpr;                       /* the native general register file (`reg`) */
  int scratch[4], nscratch;      /* its lowering scratch registers: t0, t1 as lib/lira-{arch}.fi names them */
  int sp_reg, sp_scalar;         /* where the stack pointer is: a register of the file, or a scalar; -1 none */
  fm_rule **bytes; int nbytes;   /* Lira statements with no meaning (`dev N`, `sys.*`): lifted by their bytes */
  int red_zone;                  /* bytes below the stack pointer the ABI keeps (x86-64 System V: 128) */
  unsigned taint; int mem_sp, mem_other;   /* may hold a stack address: registers; stack memory; other memory */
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

/* A richer state for a window of more statements, which may compute a function that is almost always one value
 * (a64 mul, udiv, msub, then shifts by a register: 0 unless r1 is large with small low bits): each register is a
 * random value cut to a random width, then with its low six bits forced small, a power of two or one off, a small
 * value, or a number of the window. */
static void sample_rich(Lifter *X, State *s, u64 *rng, const u64 *nums, int nnums) {
  for (int i = 0; i < fm_lib_nfiles(X->N); i++)
    for (int r = 0; r < fm_lib_file(X->N, i)->count; r++) {
      u64 v = mix(rng) >> (mix(rng) % 64);
      switch (mix(rng) % 6) {
      case 0: break;
      case 1: v = (v & ~(u64)63) | (mix(rng) % 4); break;
      case 2: v = ((u64)1 << (mix(rng) % 64)) + (mix(rng) % 3) - 1; break;
      case 3: v = mix(rng) % 16; break;
      case 4: v = nnums ? nums[mix(rng) % (u64)nnums] + (mix(rng) % 3) - 1 : v; break;
      default: v = mix(rng); break;
      }
      s->R[i][r] = v;
    }
  for (int i = 0; i < fm_lib_nscalars(X->N); i++) {
    int b = fm_lib_scalar(X->N, i)->bits;
    s->S[i] = b >= 64 ? mix(rng) : mix(rng) & (((u64)1 << b) - 1);
  }
  s->mem.n = 0;
}

/* ---------------------------------------------------------------- decoded rows and IR walks */

typedef struct { u64 at; int size; char *text; fm_body *ir; fm_code *code; } Row;

/* A location a window may leave changed when nothing reads it later: a flag (scalar, idx -1) or a lowering
   scratch register (file, idx). */
typedef struct { const char *name; int idx; } Loc;
typedef struct { Loc v[16]; int n; } Live;

static int reads_x(const fm_x *x, const Live *l) {
  if (!x) return 0;
  for (int i = 0; i < l->n; i++)
    if ((x->k == X_ST && l->v[i].idx < 0 && !strcmp(x->s, l->v[i].name))
        || (x->k == X_REG && l->v[i].idx >= 0 && (int)x->v == l->v[i].idx && !strcmp(x->s, l->v[i].name))) return 1;
  if (reads_x(x->a, l) || reads_x(x->b, l)) return 1;
  for (int i = 0; i < x->nargs; i++) if (reads_x(x->args[i], l)) return 1;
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

static int loc_eq(Loc a, Loc b) { return a.idx == b.idx && !strcmp(a.name, b.name); }
static void live_drop(Live *l, Loc x) { for (int i = 0; i < l->n; i++) if (loc_eq(l->v[i], x)) { l->v[i] = l->v[--l->n]; return; } }
static void live_union(Live *a, const Live *b) {
  for (int i = 0; i < b->n; i++) {
    int has = 0; for (int j = 0; j < a->n; j++) if (loc_eq(a->v[j], b->v[i])) has = 1;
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
      if (reads_x(x->a, live)) return 1;
      int ok = 1; u64 c = fold(x->a, &env, &ok);
      if (ok) { if (flags_scan(c ? &x->th : &x->el, live, env)) return 1; continue; }
      Live l1 = *live, l2 = *live;
      if (flags_scan(&x->th, &l1, env) || flags_scan(&x->el, &l2, env)) return 1;
      *live = l1; live_union(live, &l2);
      continue;
    }
    if (reads_x(x->a, live) || reads_x(x->b, live) || reads_x(x->c, live)) return 1;
    if (x->k == S_WST) live_drop(live, (Loc){x->s, -1});
    else if (x->k == S_WREG && x->lo == 0 && (x->bits >= 64 || strcmp(x->mode, "merge"))) live_drop(live, (Loc){x->s, (int)x->i});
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

/* No statement from row k on reads a location of live before writing it, following branches. A return or an
   indirect jump ends them all: flags and lowering scratch registers do not cross calls or returns (ABI). */
static int dead(const Row *rows, int n, int k, char *seen, Live live) {
  while (k < n && live.n) {
    if (seen[k]) return 1;
    seen[k] = 1;
    Env env = {0};
    if (flags_scan(rows[k].ir, &live, env)) return 0;
    int all = 0, nt = 0, has_if = 0; u64 t[16];
    pcs(rows[k].ir, &all, t, &nt, &has_if);
    if (all) {
      if (nt != all) return 1;             /* a return or an indirect jump: flags do not cross it (ABI) */
      for (int i = 0; i < nt; i++) { int j = row_at(rows, n, t[i]); if (j >= 0 && !dead(rows, n, j, seen, live)) return 0; }
      if (!has_if) return 1;               /* an unconditional jump: its target was followed */
    }
    k++;
  }
  return 1;
}

/* The registers of file f a body may write, as a mask of indices below 32. */
static unsigned writes_regs(const fm_body *b, const char *f) {
  unsigned m = 0;
  for (int i = 0; i < b->n; i++) {
    const fm_s *x = b->v[i];
    if (x->k == S_WREG && !strcmp(x->s, f) && x->i < 32) m |= 1u << x->i;
    if (x->k == S_IF) m |= writes_regs(&x->th, f) | writes_regs(&x->el, f);
  }
  return m;
}

/* ---------------------------------------------------------------- the bytes a window leaves below the stack pointer
 *
 * A window may leave bytes below its final stack pointer changed (x64 `div` saves rax and rdx there) only when
 * nothing reads them after it. Below the stack pointer is dead under the AArch64 and RISC-V Linux ABIs; the x86-64
 * System V ABI keeps a 128-byte red zone, and Lira's `getsp` can hand the stack pointer to a register, so there the
 * bytes within red_zone of the stack pointer must be shown dead: the walk below follows the code after the window
 * (branches too) with the stack pointer as an exact offset from its end value, and fails when
 *   - a load at sp + c may touch a live byte, or one at an address the stack pointer may have reached (a register
 *     that may hold a stack address, from tainted() below) is made while any byte is live;
 *   - the stack pointer is set to anything but sp + c and a later load depends on it; or a jump is indirect.
 * A store at sp + c kills its bytes, a rising stack pointer kills the bytes that fall more than red_zone below it,
 * and a call or a return ends the walk (the callee owns the stack below the pointer; a return leaves the frame).
 * Taint is found once for the image, flow-insensitively: a register may hold a stack address if anything stores
 * one there, and memory too (a load then taints its target). The walk starts from that and clears a register its
 * code overwrites with an untainted value. */

typedef struct { const char *n; int off, ok; } SpTmp;
typedef struct { SpTmp t[32]; int k; unsigned taint_t; } SpEnv;    /* temporaries holding sp + off; tainted ones */

static int is_sp(const Lifter *X, const fm_x *x) {
  return (x->k == X_REG && X->sp_reg >= 0 && X->gpr >= 0 && (int)x->v == X->sp_reg && !strcmp(x->s, fm_lib_file(X->N, X->gpr)->name))
      || (x->k == X_ST && X->sp_scalar >= 0 && !strcmp(x->s, "sp"));
}
/* x is sp + *off */
static int sp_off(const Lifter *X, const fm_x *x, const SpEnv *E, int *off) {
  if (is_sp(X, x)) { *off = 0; return 1; }
  if (x->k == X_TMP) { for (int i = E->k - 1; i >= 0; i--) if (!strcmp(E->t[i].n, x->s)) { *off = E->t[i].off; return E->t[i].ok; } return 0; }
  if (x->k == X_BIN && (!strcmp(x->s, "+") || !strcmp(x->s, "-"))) {
    int o;
    if (x->b->k == X_K && sp_off(X, x->a, E, &o)) { long long c = (long long)x->b->v; *off = o + (int)(x->s[0] == '+' ? c : -c); return c > -65536 && c < 65536; }
    if (x->s[0] == '+' && x->a->k == X_K && sp_off(X, x->b, E, &o)) { long long c = (long long)x->a->v; *off = o + (int)c; return c > -65536 && c < 65536; }
  }
  return 0;
}
static int tmp_idx(const SpEnv *E, const char *n) { for (int i = E->k - 1; i >= 0; i--) if (!strcmp(E->t[i].n, n)) return i; return -1; }
static void tmp_set(SpEnv *E, const char *n, int ok, int off, int taint) {
  int i = tmp_idx(E, n);
  if (i < 0 && E->k < 32) i = E->k++;
  if (i < 0) return;
  E->t[i] = (SpTmp){n, off, ok};
  if (taint) E->taint_t |= 1u << i; else E->taint_t &= ~(1u << i);
}
static int is_load(const fm_x *x) { return x->k == X_CALL && !strcmp(x->s, "load") && x->nargs == 2; }

/* x may be a stack address: it reads the stack pointer, a tainted register or temporary, or a load from memory
   that may hold one */
static int tainted(const Lifter *X, const fm_x *x, unsigned regs, const SpEnv *E, int mem_sp, int mem_other) {
  if (!x) return 0;
  if (is_sp(X, x)) return 1;
  if (x->k == X_REG && X->gpr >= 0 && x->v < 32 && !strcmp(x->s, fm_lib_file(X->N, X->gpr)->name)) return regs >> x->v & 1;
  if (x->k == X_TMP) { int i = tmp_idx(E, x->s); return i >= 0 && (E->taint_t >> i & 1); }
  if (is_load(x)) { int o; if (sp_off(X, x->args[1], E, &o) ? mem_sp : mem_other) return 1; }
  if (tainted(X, x->a, regs, E, mem_sp, mem_other) || tainted(X, x->b, regs, E, mem_sp, mem_other)) return 1;
  for (int i = 0; i < x->nargs; i++) if (tainted(X, x->args[i], regs, E, mem_sp, mem_other)) return 1;
  return 0;
}

/* once per image: which registers, and which memory, may hold a stack address */
static void taint_body(Lifter *X, const fm_body *b, SpEnv *E, int *changed) {
  const char *f = X->gpr >= 0 ? fm_lib_file(X->N, X->gpr)->name : "";
  for (int i = 0; i < b->n; i++) {
    const fm_s *s = b->v[i];
    if (s->k == S_IF) { taint_body(X, &s->th, E, changed); taint_body(X, &s->el, E, changed); continue; }
    int t = tainted(X, s->k == S_STORE ? s->c : s->a, X->taint, E, X->mem_sp, X->mem_other), o;
    if (s->k == S_WREG && !strcmp(s->s, f) && (int)s->i != X->sp_reg && s->i < 32 && t && !(X->taint >> s->i & 1)) { X->taint |= 1u << s->i; *changed = 1; }
    if (s->k == S_WTMP) { o = 0; int ok = sp_off(X, s->a, E, &o); tmp_set(E, s->s, ok, o, t); }
    if (s->k == S_STORE && t) {
      int *m = sp_off(X, s->b, E, &o) ? &X->mem_sp : &X->mem_other;
      if (!*m) { *m = 1; *changed = 1; }
    }
  }
}
static void find_taint(Lifter *X, const Row *rows, int n) {
  for (int changed = 1; changed; ) {
    changed = 0;
    for (int k = 0; k < n; k++) { SpEnv E = {0}; taint_body(X, rows[k].ir, &E, &changed); }
  }
}

typedef struct { int d, exact; unsigned taint; unsigned char live[STACK_DEAD]; } Stk;

static int stk_any(const Stk *s) { for (int j = 0; j < STACK_DEAD; j++) if (s->live[j]) return 1; return 0; }
/* the byte at (end sp) + o, o < 0, is live[-o - 1] */
static void stk_kill(Stk *s, int lo, int n) { for (int o = lo; o < lo + n; o++) if (o < 0 && -o - 1 < STACK_DEAD) s->live[-o - 1] = 0; }
static void stk_deep(const Lifter *X, Stk *s) {        /* bytes more than red_zone below the stack pointer are dead */
  if (s->exact) for (int j = 0; j < STACK_DEAD; j++) if (s->d + j + 1 > X->red_zone) s->live[j] = 0;
}

/* 1 when x reads no live byte: its loads, innermost first */
static int stk_x(const Lifter *X, const fm_x *x, Stk *s, const SpEnv *E) {
  if (!x) return 1;
  if (!stk_x(X, x->a, s, E) || !stk_x(X, x->b, s, E)) return 0;
  for (int i = 0; i < x->nargs; i++) if (!stk_x(X, x->args[i], s, E)) return 0;
  if (!is_load(x)) return 1;
  int o, n = x->args[0]->k == X_K ? (int)x->args[0]->v : 8;
  if (sp_off(X, x->args[1], E, &o)) {
    if (!s->exact) return !stk_any(s);
    for (int k = 0; k < n; k++) { int a = s->d + o + k; if (a < 0 && -a - 1 < STACK_DEAD && s->live[-a - 1]) return 0; }
    return 1;
  }
  return !tainted(X, x->args[1], s->taint, E, X->mem_sp, X->mem_other) || !stk_any(s);
}

static int stk_body(const Lifter *X, const fm_body *b, Stk *s, SpEnv *E) {
  const char *f = X->gpr >= 0 ? fm_lib_file(X->N, X->gpr)->name : "";
  for (int i = 0; i < b->n; i++) {
    const fm_s *x = b->v[i];
    if (!stk_x(X, x->a, s, E) || !stk_x(X, x->b, s, E) || !stk_x(X, x->c, s, E)) return 0;
    if (x->k == S_IF) {
      Stk s2 = *s; SpEnv E2 = *E;
      if (!stk_body(X, &x->th, s, E) || !stk_body(X, &x->el, &s2, &E2)) return 0;
      if (!s2.exact || s2.d != s->d) s->exact = 0;
      s->taint |= s2.taint;
      for (int j = 0; j < STACK_DEAD; j++) s->live[j] |= s2.live[j];
      continue;
    }
    int o, t = tainted(X, x->k == S_STORE ? x->c : x->a, s->taint, E, X->mem_sp, X->mem_other);
    int to_sp = (x->k == S_WREG && !strcmp(x->s, f) && (int)x->i == X->sp_reg) || (x->k == S_WST && X->sp_scalar >= 0 && !strcmp(x->s, "sp"));
    if (to_sp) {
      if (s->exact && sp_off(X, x->a, E, &o)) s->d += o; else s->exact = 0;
      stk_deep(X, s);
    } else if (x->k == S_WREG && !strcmp(x->s, f) && x->i < 32) {
      if (t) s->taint |= 1u << x->i; else s->taint &= ~(1u << x->i);
    } else if (x->k == S_WTMP) { o = 0; int ok = sp_off(X, x->a, E, &o); tmp_set(E, x->s, ok, o, t); }
    else if (x->k == S_STORE && s->exact && x->a->k == X_K && sp_off(X, x->b, E, &o)) stk_kill(s, s->d + o, (int)x->a->v);
  }
  return 1;
}

/* body saves its own end as a return address: a call that links (a64 `bl`, rv64 `jal ra`) */
static int links(const fm_body *b, u64 ret) {
  for (int i = 0; i < b->n; i++) {
    const fm_s *x = b->v[i];
    if ((x->k == S_WREG || x->k == S_WST) && x->a && (x->a->k == X_PCN || (x->a->k == X_K && x->a->v == ret))) return 1;
    if (x->k == S_IF && (links(&x->th, ret) || links(&x->el, ret))) return 1;
  }
  return 0;
}

static int stk_same(const Stk *a, const Stk *b) {   /* a adds nothing to b */
  if (!a->exact || !b->exact || a->d != b->d || (a->taint & ~b->taint)) return 0;
  for (int j = 0; j < STACK_DEAD; j++) if (a->live[j] && !b->live[j]) return 0;
  return 1;
}

/* Nothing from row k on reads a live byte of s. *at is the row that may. */
static int stack_dead(const Lifter *X, const Row *rows, int n, int k, Stk **seen, Stk s, int *steps, int *at) {
  while (k < n && stk_any(&s)) {
    if (++*steps > 100000) { *at = k; return 0; }
    if (seen[k]) { if (stk_same(&s, seen[k])) return 1; *at = k; return 0; }   /* a loop around with another stack */
    seen[k] = malloc(sizeof s); *seen[k] = s;
    int d0 = s.d, ex0 = s.exact;
    SpEnv E = {0};
    if (!stk_body(X, rows[k].ir, &s, &E)) { *at = k; return 0; }
    int all = 0, nt = 0, has_if = 0; u64 t[16];
    pcs(rows[k].ir, &all, t, &nt, &has_if);
    if (all) {
      int down = !s.exact || !ex0 || s.d < d0, up = s.exact && ex0 && s.d > d0;
      if (nt == all && (down || links(rows[k].ir, rows[k].at + (u64)rows[k].size))) return 1;   /* a call */
      if (nt != all) { if (up) return 1; *at = k; return 0; }   /* a return pops; any other indirect jump fails */
      for (int i = 0; i < nt; i++) { int j = row_at(rows, n, t[i]); if (j >= 0 && !stack_dead(X, rows, n, j, seen, s, steps, at)) return 0; }
      if (!has_if) return 1;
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
/* A pinned state: register dst of the native register file set to register src (src >= 0) or to the number val. */
typedef struct { int dst, src; u64 val; } Pin;

static int agrees_code(Lifter *, Row *, int, const char *, u64, fm_code *, const u64 *, int, const Pin *, int, unsigned,
                       int *, State *, State *, State *);
static int agrees(Lifter *X, Row *win, int w, const char *stmt, u64 origin, u64 end, const u64 *nums, int nnums,
                  const Pin *pins, int npins, unsigned skip, int *below, State *base, State *a, State *b) {
  fm_found f;
  fm_meaning *mn = fm_find(X->L, stmt, 1, &f);
  if (!mn) { if (getenv("FIATM_LIFT_WHY") && !strcmp(getenv("FIATM_LIFT_WHY"), stmt)) fprintf(stderr, "lift: %s: no meaning\n", stmt); free(f.t); return 0; }
  fm_label lab = {"$", origin};
  fm_body *ir = fm_bind(X->L, mn, &f, &lab, 1);
  free(f.t);   /* the bound IR keeps no token: names are interned */
  if (!ir) return 0;
  fm_stmt one = {origin, (int)(end - origin), stmt, ir};
  fm_code *c = fm_compile(X->lm, &one, 1, 0);
  if (!c) { fm_body_free(ir); return 0; }
  int ok = agrees_code(X, win, w, stmt, origin, c, nums, nnums, pins, npins, skip, below, base, a, b);
  fm_code_free(c); fm_body_free(ir);   /* each candidate binds and compiles once: a whole image's lift must not grow with its tries */
  return ok;
}

static int agrees_code(Lifter *X, Row *win, int w, const char *stmt, u64 origin, fm_code *c, const u64 *nums, int nnums,
                       const Pin *pins, int npins, unsigned skip, int *below, State *base, State *a, State *b) {
  u64 rng = seed_of(stmt);
  int defined = 0;
  const char *why = getenv("FIATM_LIFT_WHY");   /* explain why this candidate is rejected (stderr) */
  int ex = why && !strcmp(why, stmt);
#define WHY(...) do { if (ex) { fprintf(stderr, "lift: %s at %#llx (%d statements), state %d: ", stmt, (unsigned long long)origin, w, k); fprintf(stderr, __VA_ARGS__); fputc('\n', stderr); } } while (0)
  *below = 0;
  /* TRIES sampled states, then one per pin: each pair of the window's registers equal, each register equal to each
     of its numbers. A compare of two registers is decided on the pinned states, not by chance (a64 `jne r6, r1`
     against `jeq r1, r1`). */
  for (int k = 0; k < TRIES + npins + (w > 1 ? RICH : 0); k++) {
    if (k < TRIES + npins) sample(X, base, &rng, k < TRIES ? k : 0, nums, nnums);
    else sample_rich(X, base, &rng, nums, nnums);
    if (k >= TRIES && k < TRIES + npins && X->gpr >= 0) {
      const Pin *p = &pins[k - TRIES];
      base->R[X->gpr][p->dst] = p->src >= 0 ? base->R[X->gpr][p->src] : p->val;
    }
    state_copy(X, a, base); state_copy(X, b, base);
    Out na, nb;
    if (run_native(X, win, w, a, &na)) return 0;
    run_lira(X, c, b, &nb);
    if (nb.undefined) { WHY("undefined in Lira: left out"); continue; }
    if (na.npc != nb.npc || !na.trap != !nb.trap || (na.trap && strcmp(na.trap, nb.trap))) {
      WHY("next pc %#llx native, %#llx Lira; trap %s native, %s Lira", (unsigned long long)na.npc, (unsigned long long)nb.npc,
          na.trap ? na.trap : "none", nb.trap ? nb.trap : "none");
      return 0;
    }
    for (int i = 0; i < fm_lib_nfiles(X->N); i++)
      for (int r = 0; r < fm_lib_file(X->N, i)->count; r++)
        if (a->R[i][r] != b->R[i][r] && !(i == X->gpr && r < 32 && (skip >> r & 1))) {
          WHY("%s[%d] = %#llx native, %#llx Lira", fm_lib_file(X->N, i)->name, r, (unsigned long long)a->R[i][r], (unsigned long long)b->R[i][r]);
          return 0;
        }
    for (int i = 0; i < fm_lib_nscalars(X->N); i++)
      if (a->S[i] != b->S[i] && !is_flag(X, fm_lib_scalar(X->N, i)->name)) {
        WHY("%s = %#llx native, %#llx Lira", fm_lib_scalar(X->N, i)->name, (unsigned long long)a->S[i], (unsigned long long)b->S[i]);
        return 0;
      }
    u64 sp = X->sp_reg >= 0 && X->gpr >= 0 ? a->R[X->gpr][X->sp_reg] : X->sp_scalar >= 0 ? a->S[X->sp_scalar] : 0;
    int d = *below;
    if (!mem_agree(&a->mem, &b->mem, sp, &d) || (d && !(X->sp_reg >= 0 || X->sp_scalar >= 0))) { WHY("memory differs"); return 0; }
    *below = d;
    defined = 1;
  }
  if (!defined && ex) fprintf(stderr, "lift: %s at %#llx (%d statements): no state defined\n", stmt, (unsigned long long)origin, w);
#undef WHY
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
        && (strcmp(r->head, "begin") || r->meaning->body.n))     /* an empty `begin` (x64) would lift any no-op */
      add_pat(X, r->meaning);
  }
}

typedef struct { char v[16][32]; int n; } Words;
static void words_add(Words *w, const char *s) {
  for (int i = 0; i < w->n; i++) if (!strcmp(w->v[i], s)) return;
  if (w->n < 16) snprintf(w->v[w->n++], sizeof w->v[0], "%s", s);
}
static int is_num(const char *s) { if (*s == '-') s++; if (!*s) return 0; for (; *s; s++) if (*s < '0' || *s > '9') return 0; return 1; }

/* Small constants (1..63: shift counts and bit positions) that fold out of a bound meaning, such as `64 - immr`
   in AArch64 UBFM: `lsl x6, x6, 3` decodes as `ubfm x6, x6, 61, 60`, whose text never says 3. */
static void folded(const fm_x *x, Words *nums) {
  if (!x) return;
  if (x->k == X_BIN || x->k == X_K) {
    Env E = {0}; int ok = 1; u64 v = fold(x, &E, &ok);
    if (ok && v >= 1 && v <= 63) { char b[32]; snprintf(b, sizeof b, "%llu", (unsigned long long)v); words_add(nums, b); }
  }
  folded(x->a, nums); folded(x->b, nums);
  for (int i = 0; i < x->nargs; i++) folded(x->args[i], nums);
}
static void folded_body(const fm_body *b, Words *nums) {
  for (int i = 0; i < b->n; i++) {
    const fm_s *x = b->v[i];
    folded(x->a, nums); folded(x->b, nums); folded(x->c, nums);
    if (x->k == S_IF) { folded_body(&x->th, nums); folded_body(&x->el, nums); }
  }
}

/* The window's registers (as Lira names) and numbers, in order of appearance after each head, then the small
   constants its meanings fold to. */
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
  for (int k = 0; k < w; k++) folded_body(win[k].ir, nums);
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
static int lift_window(Lifter *X, Row *rows, int nrows, int k, int w, unsigned skip, int *below, char *out, size_t cap,
                       long *tried) {
  Row *win = rows + k;
  u64 origin = win[0].at, end = win[w - 1].at + (u64)win[w - 1].size;
  Words regs, nums;
  operands(X, win, w, &regs, &nums);
  State *base = state_new(X), *a = state_new(X), *b = state_new(X);
  /* values the window computes whatever its inputs: code addresses (RV64 `auipc` + `addi`), kept when they are a
     statement's address or the image end, and for a longer window any constant it builds (RV64 `lui`, `addi`,
     `slli`, ... for `set r6, 0x123456789`): run it on two states and keep a register both runs leave equal */
  if (X->gpr >= 0) {
    u64 rng = seed_of(win[0].text);
    int nr = fm_lib_file(X->N, X->gpr)->count;
    sample(X, a, &rng, 0, NULL, 0); sample(X, b, &rng, 1, NULL, 0);
    u64 in_a[64] = {0}; for (int r = 0; r < nr && r < 64; r++) in_a[r] = a->R[X->gpr][r];
    Out o1, o2;
    int ok1 = !run_native(X, win, w, a, &o1), ok2 = w > 1 && !run_native(X, win, w, b, &o2);
    for (int r = 0; ok1 && r < nr; r++) {
      u64 v = a->R[X->gpr][r];
      int code = row_at(rows, nrows, v) >= 0 || v == rows[nrows - 1].at + (u64)rows[nrows - 1].size;
      int built = ok2 && r < 64 && v == b->R[X->gpr][r] && v != in_a[r] && r != X->sp_reg;
      if (code || built) { char s[32]; snprintf(s, sizeof s, "%lld", (long long)v); words_add(&nums, s); }
    }
  }
  u64 nv[16];
  for (int i = 0; i < nums.n; i++) nv[i] = (u64)strtoll(nums.v[i], NULL, 10);
  Pin pins[16 * 16 + 16 * 16]; int npins = 0, ri[16];
  for (int i = 0; i < regs.n; i++) { ri[i] = -1; for (int v = 0; v < 64; v++) if (X->lira_of[v] && !strcmp(X->lira_of[v], regs.v[i])) ri[i] = v; }
  for (int i = 0; i < regs.n; i++) for (int j = 0; j < regs.n; j++)
    if (i != j && ri[i] >= 0 && ri[j] >= 0) pins[npins++] = (Pin){ri[j], ri[i], 0};
  for (int i = 0; i < regs.n; i++) for (int j = 0; j < nums.n; j++)
    if (ri[i] >= 0) pins[npins++] = (Pin){ri[i], -1, nv[j]};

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
      /* a code address is `lea`, anything else `set`: the lift stays position-independent */
      const char *head = !p->v[0].cap && p->v[0].lit.k == 'w' ? p->v[0].lit.s : "";
      if ((!strcmp(head, "lea") || !strcmp(head, "set")) && nc == 2) {
        const char *t = val[1];
        u64 tv = (u64)strtoll(t, NULL, 10);
        int code = is_num(t) && (row_at(rows, nrows, tv) >= 0 || tv == rows[nrows - 1].at + (u64)rows[nrows - 1].size);
        if ((strcmp(head, "lea") == 0) != code) { for (int c = nc - 1; c >= 0; c--) { if (++at[c] < size[c]) break; at[c] = 0; } continue; }
      }
      render(p, val, rows, nrows, 0, stmt, sizeof stmt);
      (*tried)++;
      if (agrees(X, win, w, stmt, origin, end, nv, nums.n, pins, npins, skip, below, base, a, b)) { render(p, val, rows, nrows, 1, out, cap); found = 1; }
      for (int c = nc - 1; c >= 0; c--) { if (++at[c] < size[c]) break; at[c] = 0; }   /* itertools.product order */
    }
  }
  state_free(X, base); state_free(X, a); state_free(X, b);
  return found;
}

/* ---------------------------------------------------------------- statements without a meaning, by their bytes
 *
 * `dev N` and the `sys.*` shims leave the program (lib/lira-means.fi): no meaning, so sampling cannot pick them.
 * Byte identity can: such a statement lifts a window when it assembles at the window's address to exactly the
 * window's bytes. Its numbers come from the window, each also divided by 8 (a device slot is N*8 bytes). */

/* Assemble stmt with lib/lira-{arch}.fi at address at; 0 and the bytes in out (*n), or -1. */
static int assemble(Lifter *X, const char *stmt, u64 at, uint8_t *out, int cap, int *n) {
  char src[] = "/tmp/fiatm-lift-XXXXXX";
  int fd = mkstemp(src);
  if (fd < 0) return -1;
  char bin[64]; snprintf(bin, sizeof bin, "%s.bin", src);
  FILE *f = fdopen(fd, "w");
  fprintf(f, "include \"%s/lib/lira-%s.fi\"\norg %llu\n%s\n", FM_ROOT, X->arch, (unsigned long long)at, stmt);
  fclose(f);
  char fiat[4096]; snprintf(fiat, sizeof fiat, "%s/build/fiat", FM_ROOT);
  int rc = -1;
  pid_t pid = fork();
  if (pid == 0) {
    int nul = open("/dev/null", 1);
    if (nul >= 0) { dup2(nul, 1); dup2(nul, 2); }
    execl(fiat, fiat, src, bin, (char *)NULL);
    _exit(127);
  }
  int st = 0;
  if (pid > 0 && waitpid(pid, &st, 0) == pid && WIFEXITED(st) && WEXITSTATUS(st) == 0) {
    FILE *b = fopen(bin, "rb");
    if (b) { *n = (int)fread(out, 1, (size_t)cap, b); rc = feof(b) ? 0 : -1; fclose(b); }
  }
  unlink(src); unlink(bin);
  return rc;
}

/* The first statement without a meaning whose bytes are those from row k on; its row count, or 0. */
static int lift_bytes(Lifter *X, Row *rows, int nrows, int k, const uint8_t *image, u64 base, size_t size, char *out,
                      size_t cap) {
  Row *win = rows + k;
  int w = 0;
  while (w < WINDOW && k + w < nrows) w++;
  Words regs, nums;
  operands(X, win, w, &regs, &nums);
  int nn = nums.n;
  for (int i = 0; i < nn; i++) {
    long long v = strtoll(nums.v[i], NULL, 10);
    if (v % 8 == 0) { char b[32]; snprintf(b, sizeof b, "%lld", v / 8); words_add(&nums, b); }
  }
  for (int ri = 0; ri < X->nbytes; ri++) {
    const fm_pat *p = &X->bytes[ri]->pat;
    int nc = 0;
    for (int i = 0; i < p->n; i++) nc += p->v[i].cap;
    if (nc > 8) continue;
    long total = 1;
    for (int c = 0; c < nc; c++) total *= nums.n;
    int at[8] = {0};
    for (long it = 0; it < total; it++) {
      char val[32][32];
      for (int c = 0; c < nc; c++) snprintf(val[c], sizeof val[c], "%s", nums.v[at[c]]);
      for (int c = nc - 1; c >= 0; c--) { if (++at[c] < nums.n) break; at[c] = 0; }
      char stmt[512];
      render(p, val, rows, nrows, 0, stmt, sizeof stmt);
      uint8_t b[256]; int n = 0;
      if (assemble(X, stmt, win[0].at, b, sizeof b, &n) || n == 0) continue;
      u64 off = win[0].at - base;
      if (getenv("FIATM_LIFT_WHY")) fprintf(stderr, "lift: by bytes: %s at %#llx: %d bytes\n", stmt, (unsigned long long)win[0].at, n);
      if (off + (u64)n > size || memcmp(image + off, b, (size_t)n)) continue;
      int rowsn = 0; u64 len = 0;
      while (k + rowsn < nrows && len < (u64)n) len += (u64)rows[k + rowsn++].size;
      if (len != (u64)n) continue;           /* ends inside a statement */
      snprintf(out, cap, "%s", stmt);
      return rowsn;
    }
  }
  return 0;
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
  X->gpr = fm_lib_file_index(X->N, "reg");
  X->sp_reg = !strcmp(arch, "x64") ? 4 : !strcmp(arch, "rv64") ? 2 : -1;
  X->sp_scalar = fm_lib_scalar_index(X->N, "sp");
  X->red_zone = !strcmp(arch, "x64") ? 128 : 0;   /* @says "x86-64 System V psABI 3.2.2: the 128-byte area beyond %rsp is the red zone; AArch64 and RISC-V Linux keep none" */
  for (int i = 0; i < fm_lib_nregs(X->L); i++) {
    const fm_reg *r = fm_lib_reg(X->L, i);
    if ((!strcmp(r->name, "t0") || !strcmp(r->name, "t1")) && !strcmp(r->cls, "reg") && X->nscratch < 4) X->scratch[X->nscratch++] = (int)r->v;
  }
  int nf = fm_lib_nfiles(X->N), ns = fm_lib_nscalars(X->N);
  X->lf_of_n = xcalloc((size_t)nf + 1, sizeof(int)); X->ls_of_n = xcalloc((size_t)ns + 1, sizeof(int));
  for (int i = 0; i < nf; i++) X->lf_of_n[i] = fm_lib_file_index(X->L, fm_lib_file(X->N, i)->name);
  for (int i = 0; i < ns; i++) X->ls_of_n[i] = fm_lib_scalar_index(X->L, fm_lib_scalar(X->N, i)->name);
  lira_patterns(X);
  for (int i = 0; i < fm_lib_nrules(X->L); i++) {
    fm_rule *r = fm_lib_rule(X->L, i);
    if (r->meaning || strncmp(base_name(r->file), "lira-", 5) || !strcmp(base_name(r->file), "lira-means.fi")) continue;
    if (strcmp(r->head, "dev") && strncmp(r->head, "sys.", 4)) continue;
    X->bytes = realloc(X->bytes, sizeof *X->bytes * (size_t)(X->nbytes + 1));
    X->bytes[X->nbytes++] = r;
  }
  return 0;
}

int fm_lift_main(int argc, char **argv) {
  int red_zone = -1;                       /* --red-zone N: another ABI's (Windows x64 0, Apple arm64 128) */
  for (int i = 0; i + 1 < argc; i++)
    if (!strcmp(argv[i], "--red-zone")) {
      red_zone = atoi(argv[i + 1]);
      if (red_zone < 0 || red_zone > STACK_DEAD) red_zone = STACK_DEAD;
      for (int j = i; j + 2 < argc; j++) argv[j] = argv[j + 2];
      argc -= 2; break;
    }
  if (argc < 2 || (strcmp(argv[0], "x64") && strcmp(argv[0], "a64") && strcmp(argv[0], "rv64"))) {
    fprintf(stderr, "usage: fiatm lift x64|a64|rv64 IMAGE [BASE_HEX] [--red-zone N]\n"); return 2;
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
  if (red_zone >= 0) X.red_zone = red_zone;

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

  find_taint(&X, rows, nrows);
  Stk **sseen = xcalloc((size_t)nrows + 1, sizeof *sseen);
  char stack_why[600] = "";                 /* a window that agreed but leaves bytes below sp that may be read */
  int stack_at = -1;

  /* branch targets: a window may not have one inside it */
  u64 targets[MAXROWS]; int ntargets = 0;
  for (int i = 0; i < nrows; i++) { int all = 0, nt = 0; u64 t[16]; pcs(rows[i].ir, &all, t, &nt, NULL); for (int j = 0; j < nt && ntargets < MAXROWS; j++) targets[ntargets++] = t[j]; }

  /* From the end back: at each statement the window that lifts with the fewest Lira statements for it and the rest
     (cost), the shortest of those. A longer window is tried only when its rest costs less than the best so far, so
     where lifting each statement in turn works, merging must pay: rv64 `set r6, 0x123456789` (seven statements) is
     one `set`, and a lowering that a shorter window would cut through (x64 `div`: push, push, ..., pop, pop) is
     found whole. */
  long tried = 0;
  char *seen = xcalloc((size_t)nrows + 1, 1);
  char (*stmts)[512] = xcalloc((size_t)nrows + 1, sizeof *stmts);
  int *take = xcalloc((size_t)nrows + 1, sizeof *take);
  int *cost = xcalloc((size_t)nrows + 1, sizeof *cost);
  unsigned *usedv = xcalloc((size_t)nrows + 1, sizeof *usedv);
  int *belowv = xcalloc((size_t)nrows + 1, sizeof *belowv);
  int fail = -1;                            /* the last statement with no lift where the rest lifts: the reason */
  for (int i = nrows - 1; i >= 0; i--) {
    for (int w = 1; w <= WINDOW; w++) {
      if (i + w > nrows) break;
      if (i + w < nrows && !take[i + w]) continue;
      if (take[i] && 1 + cost[i + w] >= cost[i]) continue;   /* cannot beat the window found */
      int inside = 0;
      for (int j = 1; j < w; j++) for (int t = 0; t < ntargets; t++) if (targets[t] == rows[i + j].at) inside = 1;
      if (inside) break;                    /* a branch lands inside: the window is not one statement */
      Live fl = {0};
      for (int f = 0; X.flags[f]; f++) fl.v[fl.n++] = (Loc){X.flags[f], -1};
      memset(seen, 0, (size_t)nrows);
      if (!dead(rows, nrows, i + w, seen, fl)) continue;
      unsigned skip = 0;                    /* scratch registers nothing reads after the window */
      for (int s = 0; s < X.nscratch && X.gpr >= 0; s++) {
        Live one = {{{fm_lib_file(X.N, X.gpr)->name, X.scratch[s]}}, 1};
        memset(seen, 0, (size_t)nrows);
        if (X.scratch[s] < 32 && dead(rows, nrows, i + w, seen, one)) skip |= 1u << X.scratch[s];
      }
      char stmt[512]; int below = 0;
      if (!lift_window(&X, rows, nrows, i, w, skip, &below, stmt, sizeof stmt, &tried)) continue;
      if (below && X.red_zone) {            /* the bytes it leaves below the stack pointer: nothing may read them */
        Stk s; memset(&s, 0, sizeof s); s.exact = 1; s.taint = X.taint;
        for (int j = 0; j < below && j < STACK_DEAD; j++) s.live[j] = 1;
        stk_deep(&X, &s);
        for (int j = 0; j < nrows; j++) { free(sseen[j]); sseen[j] = NULL; }
        int steps = 0, at = -1;
        if (!stack_dead(&X, rows, nrows, i + w, sseen, s, &steps, &at)) {
          if (stack_at < 0 || i < stack_at) {
            stack_at = i;
            snprintf(stack_why, sizeof stack_why, " (%s would leave %d bytes below the stack pointer that '%s' at %#llx may read)",
                     stmt, below, at >= 0 ? rows[at].text : "?", at >= 0 ? (unsigned long long)rows[at].at : 0ull);
          }
          if (getenv("FIATM_LIFT_WHY")) fprintf(stderr, "lift:%s\n", stack_why);
          continue;
        }
      }
      take[i] = w; cost[i] = 1 + cost[i + w]; belowv[i] = below;
      memcpy(stmts[i], stmt, sizeof stmt);
      usedv[i] = 0;
      for (int j = 0; j < w; j++) usedv[i] |= writes_regs(rows[i + j].ir, X.gpr >= 0 ? fm_lib_file(X.N, X.gpr)->name : "") & skip;
    }
    if (!take[i]) {
      int w = lift_bytes(&X, rows, nrows, i, code, base, n, stmts[i], sizeof stmts[i]);
      if (w && (i + w == nrows || take[i + w])) { take[i] = w; cost[i] = 1 + cost[i + w]; snprintf(stmts[i] + strlen(stmts[i]), sizeof stmts[i] - strlen(stmts[i]), "    ; by bytes"); }
    }
    if (!take[i] && fail < 0) fail = i;
  }
  if (nrows && !take[0]) {
    int i = fail;
    fprintf(stderr, "lift: refusing to lift '%s' at %#llx: no Lira statement has its meaning%s\n", rows[i].text, (unsigned long long)rows[i].at,
            stack_at >= 0 && stack_at <= i && i < stack_at + WINDOW ? stack_why : "");
    return 1;
  }
  Buf out = {0};
  for (int i = 0; i < nrows; i += take[i]) {
    for (int j = 0; j < take[i]; j++) out_printf(&out, "L_%llx:\n", (unsigned long long)rows[i + j].at);
    out_printf(&out, "    %s", stmts[i]);
    /* the scratch registers the window writes and nothing reads after it: the one difference from the statement */
    int first = 1;
    for (int s = 0; s < X.nscratch; s++)
      if (usedv[i] >> X.scratch[s] & 1) { out_printf(&out, "%s t%d = reg[%d]", first ? "    ; dead" : ",", s, X.scratch[s]); first = 0; }
    /* and the bytes below the stack pointer it leaves changed, rounded up to 8 */
    if (belowv[i]) out_printf(&out, "%s stack %d", first ? "    ; dead" : ",", (belowv[i] + 7) / 8 * 8);
    out_printf(&out, "\n");
  }
  if (out.d) fputs(out.d, stdout);               /* all or nothing, as a refusal prints no Lira */
  if (getenv("FIATM_LIFT_STATS")) fprintf(stderr, "lift: %d statements, %ld candidates tried\n", nrows, tried);
  return 0;
}
