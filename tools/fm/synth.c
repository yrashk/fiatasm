/* synth.c – `fiatm synth`: Tier 1 + Tier 2 instruction synthesis from meanings (issue #150).
 *
 *   fiatm synth LIB[,LIB...] MEANING [OPTIONS]
 *
 *   --max N             maximum instruction sequence length (1..3, default 2)
 *   --scratch R1,R2     registers allowed to be clobbered
 *   --clobber SPEC      scalars allowed to be clobbered: `flags` (default), `none`, or comma list
 *   --regs R1,R2        extra registers to include in operand pool
 *   --imm K1,K2         extra immediate constants to include in operand pool
 *   --limit N           number of proven solutions to report (default 1)
 *   --rank cost|size    ranking objective (default: cost; absent @cost is undetermined)
 *   --rlimit N          deterministic Z3 rlimit per proof (default 500000)
 *   --no-prove          skip Z3 equivalence proof (concrete filtering only)
 *   --no-asm            skip `fiat --probe` encodability check
 *   --file PATH         read MEANING from PATH (`-` for stdin)
 *   --emit-rule HEAD    format best solution as a Fiat `rule` with `@proven`
 *   --stats             print search statistics to stderr
 *
 * Algorithm:
 *   1. Parse and bind MEANING against LIB via fm_parse_and_bind. Extract read/write registers,
 *      written scalars, constants, and memory/PC usage.
 *   2. Build a deterministic test suite (16 edge/equal-operand states + 16 PRNG states), growing
 *      dynamically with Z3 counterexamples (CEGIS).
 *   3. Instantiate non-helper rules with meanings over the register/immediate pools, pruning any
 *      candidate that clobbers non-allowed registers/scalars, and pre-compile each to fm_code.
 *   4. Tier 1 (length 1): filter in vm.c with early exit on test 0, verify encodability via
 *      `fiat --probe`, and prove equivalence with Z3 (smt.c).
 *   5. Tier 2 (length 2..max): bottom-up search with observational-equivalence deduplication
 *      over the first 8 test states. Intermediate states are cached on each equivalence class so
 *      testing a length-d extension runs only ONE fm_exec on state 0. Survivors are verified on
 *      all tests, probed for encodability, and proved with Z3 (feeding SAT counterexamples back
 *      into the test suite). */
#define _XOPEN_SOURCE 700
#include "synth.h"
#include "sim.h"
#include "smt.h"
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

#define FP_STATES 8
#define INIT_TESTS 32
#define MAX_TESTS 128
#define MAX_TRACKED 32
#define MAX_SCAL_TRACKED 32
#define MAX_SEQ 4
#define MAX_CLASSES 4096

static void *xmalloc(size_t n) {
  void *p = calloc(1, n ? n : 1);
  if (!p) { fprintf(stderr, "synth: out of memory\n"); exit(2); }
  return p;
}
static void *xrealloc(void *p, size_t n) {
  void *q = realloc(p, n ? n : 1);
  if (!q) { fprintf(stderr, "synth: out of memory\n"); exit(2); }
  return q;
}
static char *xstrdup(const char *s) {
  size_t n = strlen(s) + 1;
  char *p = xmalloc(n);
  memcpy(p, s, n);
  return p;
}

/* ---- sparse memory for concrete VM */

typedef struct { u64 a; uint8_t b; } MByte;
typedef struct { MByte *v; int n, cap; } Mem;

static uint8_t mfill(u64 a) { return (uint8_t)(((unsigned __int128)a * 0x9E3779B97F4A7C15ull) >> 17); }
static int mfind(const Mem *M, u64 a) { for (int i = 0; i < M->n; i++) if (M->v[i].a == a) return i; return -1; }
static uint8_t mat(const Mem *M, u64 a) { int i = mfind(M, a); return i >= 0 ? M->v[i].b : mfill(a); }
static int mload(fm_mach *m, int n, u64 a, u64 *v) {
  Mem *M = m->mem; u64 r = 0;
  for (int k = 0; k < n; k++) r |= (u64)mat(M, a + (u64)k) << (8 * k);
  *v = r; return 0;
}
static int mstore(fm_mach *m, int n, u64 a, u64 v) {
  Mem *M = m->mem;
  for (int k = 0; k < n; k++) {
    u64 x = a + (u64)k; int i = mfind(M, x);
    if (i < 0) {
      if (M->n == M->cap) { M->cap = M->cap ? 2 * M->cap : 16; M->v = xrealloc(M->v, sizeof *M->v * (size_t)M->cap); }
      i = M->n++; M->v[i].a = x;
    }
    M->v[i].b = (uint8_t)(v >> (8 * k));
  }
  return 0;
}
static int mem_eq(const Mem *a, const Mem *b) {
  for (int i = 0; i < a->n; i++) if (mat(b, a->v[i].a) != a->v[i].b) return 0;
  for (int i = 0; i < b->n; i++) if (mat(a, b->v[i].a) != b->v[i].b) return 0;
  return 1;
}
static void mem_copy(Mem *dst, const Mem *src) {
  dst->n = src->n;
  if (src->n > dst->cap) { dst->cap = src->n; dst->v = xrealloc(dst->v, sizeof *dst->v * (size_t)dst->cap); }
  if (src->n) memcpy(dst->v, src->v, sizeof *dst->v * (size_t)src->n);
}

/* ---- persistent `fiat --probe` encodability checker */

typedef struct {
  const char *lib_paths[16];
  int nlibs;
  int started, dead;
  char *tmpdir, *tmpfile;
  pid_t pid;
  FILE *to, *from;
  int nprobes;
} Probe;

static void probe_stop(Probe *P) {
  if (P->to) { fclose(P->to); P->to = NULL; }
  if (P->from) { fclose(P->from); P->from = NULL; }
  if (P->pid > 0) { waitpid(P->pid, NULL, 0); P->pid = 0; }
  if (P->tmpfile) { unlink(P->tmpfile); free(P->tmpfile); P->tmpfile = NULL; }
  if (P->tmpdir) { rmdir(P->tmpdir); free(P->tmpdir); P->tmpdir = NULL; }
}

static int probe_start(Probe *P) {
  if (P->started) return P->dead ? -1 : 0;
  P->started = 1;
  const char *fiat = getenv("FIAT");
  char fbuf[4096];
  if (!fiat || !*fiat) {
    snprintf(fbuf, sizeof fbuf, "%s/build/fiat", FM_ROOT);
    fiat = fbuf;
  }
  const char *tdir = getenv("TMPDIR");
  char tp[4096];
  snprintf(tp, sizeof tp, "%s/fmsynthXXXXXX", (tdir && *tdir) ? tdir : "/tmp");
  if (!mkdtemp(tp)) { P->dead = 1; return -1; }
  P->tmpdir = xstrdup(tp);
  char tf[4096];
  snprintf(tf, sizeof tf, "%s/lib.fi", P->tmpdir);
  P->tmpfile = xstrdup(tf);
  FILE *f = fopen(P->tmpfile, "wb");
  if (!f) { P->dead = 1; return -1; }
  for (int i = 0; i < P->nlibs; i++) {
    char abs[4096];
    const char *p = realpath(P->lib_paths[i], abs) ? abs : P->lib_paths[i];
    fprintf(f, "include \"%s\"\n", p);
  }
  fclose(f);

  int pin[2], pout[2];
  if (pipe(pin) != 0) { P->dead = 1; return -1; }
  if (pipe(pout) != 0) { close(pin[0]); close(pin[1]); P->dead = 1; return -1; }
  fcntl(pin[0], F_SETFD, FD_CLOEXEC); fcntl(pin[1], F_SETFD, FD_CLOEXEC);
  fcntl(pout[0], F_SETFD, FD_CLOEXEC); fcntl(pout[1], F_SETFD, FD_CLOEXEC);
  fflush(NULL);
  pid_t pid = fork();
  if (pid < 0) {
    close(pin[0]); close(pin[1]); close(pout[0]); close(pout[1]);
    P->dead = 1; return -1;
  }
  if (pid == 0) {
    dup2(pin[0], 0); dup2(pout[1], 1);
    int devnull = open("/dev/null", O_WRONLY);
    if (devnull >= 0) { dup2(devnull, 2); close(devnull); }
    close(pin[0]); close(pin[1]); close(pout[0]); close(pout[1]);
    execl(fiat, fiat, "--probe", P->tmpfile, (char *)NULL);
    _exit(127);
  }
  close(pin[0]); close(pout[1]);
  P->pid = pid;
  P->to = fdopen(pin[1], "w");
  P->from = fdopen(pout[0], "r");
  if (!P->to || !P->from) { probe_stop(P); P->dead = 1; return -1; }

  char *line = NULL; size_t cap = 0;
  int ready = 0;
  while (getline(&line, &cap, P->from) > 0) {
    if (!strcmp(line, "READY\n") || !strcmp(line, "READY\r\n")) { ready = 1; break; }
  }
  free(line);
  if (!ready) { probe_stop(P); P->dead = 1; return -1; }
  return 0;
}

/* Returns byte length (>= 0) if stmt assembles cleanly, or -1 on refusal/error. */
static int probe_stmt(Probe *P, const char *stmt) {
  if (probe_start(P) != 0) return -1;
  P->nprobes++;
  fprintf(P->to, "0 \t%s\n", stmt);
  fflush(P->to);
  char *line = NULL; size_t cap = 0;
  ssize_t n = getline(&line, &cap, P->from);
  if (n <= 0) { free(line); P->dead = 1; return -1; }
  int bytes = -1;
  if (!strncmp(line, "OK ", 3)) {
    const char *h = line + 3;
    size_t hn = 0;
    while (isxdigit((unsigned char)h[hn])) hn++;
    bytes = (int)(hn / 2);
  }
  free(line);
  return bytes;
}

/* ---- IR inspection helpers */

typedef struct { int f; u64 i; } RegId;

typedef struct {
  RegId r[64]; int nr;
  int s[64]; int ns;
  u64 consts[64]; int nconsts;
  int uses_mem, writes_mem, uses_pc, writes_pc;
} IrInfo;

static void add_reg(RegId *arr, int *n, int max, int f, u64 i) {
  for (int k = 0; k < *n; k++) if (arr[k].f == f && arr[k].i == i) return;
  if (*n < max) { arr[*n].f = f; arr[*n].i = i; (*n)++; }
}
static void add_int(int *arr, int *n, int max, int v) {
  for (int k = 0; k < *n; k++) if (arr[k] == v) return;
  if (*n < max) arr[(*n)++] = v;
}
static void add_u64(u64 *arr, int *n, int max, u64 v) {
  for (int k = 0; k < *n; k++) if (arr[k] == v) return;
  if (*n < max) arr[(*n)++] = v;
}

static void walk_x(fm_lib *L, const fm_x *x, IrInfo *rd) {
  if (!x) return;
  switch (x->k) {
  case X_K: add_u64(rd->consts, &rd->nconsts, 64, x->v); break;
  case X_PC: case X_PCN: rd->uses_pc = 1; break;
  case X_REG: {
    int f = fm_lib_file_index(L, x->s);
    if (f >= 0) add_reg(rd->r, &rd->nr, 64, f, x->v);
    break;
  }
  case X_ST: {
    int s = fm_lib_scalar_index(L, x->s);
    if (s >= 0) add_int(rd->s, &rd->ns, 64, s);
    break;
  }
  case X_UN: walk_x(L, x->a, rd); break;
  case X_BIN: walk_x(L, x->a, rd); walk_x(L, x->b, rd); break;
  case X_CALL:
    if (!strcmp(x->s, "load")) rd->uses_mem = 1;
    for (int i = 0; i < x->nargs; i++) walk_x(L, x->args[i], rd);
    break;
  default: break;
  }
}

static void walk_body(fm_lib *L, const fm_body *b, IrInfo *rd, IrInfo *wr) {
  for (int i = 0; i < b->n; i++) {
    const fm_s *s = b->v[i];
    switch (s->k) {
    case S_WREG: {
      walk_x(L, s->a, rd);
      int f = fm_lib_file_index(L, s->s);
      if (f >= 0) {
        const fm_file *fl = fm_lib_file(L, f);
        if (!fl || fl->zero < 0 || s->i != (u64)fl->zero) {
          add_reg(wr->r, &wr->nr, 64, f, s->i);
          if (s->mode && !strcmp(s->mode, "merge") && !(s->lo == 0 && s->bits == 64))
            add_reg(rd->r, &rd->nr, 64, f, s->i);
        }
      }
      break;
    }
    case S_WST: {
      walk_x(L, s->a, rd);
      int k = fm_lib_scalar_index(L, s->s);
      if (k >= 0) add_int(wr->s, &wr->ns, 64, k);
      break;
    }
    case S_WTMP: walk_x(L, s->a, rd); break;
    case S_WPC: walk_x(L, s->a, rd); wr->writes_pc = 1; break;
    case S_STORE:
      walk_x(L, s->a, rd); walk_x(L, s->b, rd); walk_x(L, s->c, rd);
      wr->uses_mem = 1; wr->writes_mem = 1;
      break;
    case S_IF:
      walk_x(L, s->a, rd);
      walk_body(L, &s->th, rd, wr);
      walk_body(L, &s->el, rd, wr);
      break;
    default: break;
    }
  }
}

/* ---- synthesizer context */

typedef struct {
  u64 r[MAX_TRACKED];
  u64 s[MAX_SCAL_TRACKED];
  Mem mem;
  int trapped;
} Snap;

typedef struct {
  char *text;
  fm_body *ir;
  fm_code *code;
  uint32_t rmask, wmask;        /* bitmasks over tracked[] */
  uint32_t srmask, swmask;      /* bitmasks over tracked_scals[] */
  int writes_mem;
  int cost;                /* -1 = undetermined (absent @cost), >= 0 = declared @cost (latency) */
  int uops;                /* -1 = undetermined, > 0 = declared uops (default 1) */
  int asm_state;           /* 0 = unchecked, 1 = ok, -1 = rejected */
  int asm_bytes;
} Cand;

typedef struct {
  int seq[MAX_SEQ];
  int len;
  Snap st[FP_STATES];
  u64 fp;
  int cost;                /* -1 = undetermined, >= 0 = sum of @cost (latency) */
  int uops;                /* -1 = undetermined, > 0 = sum of uops */
} Node;

typedef struct {
  int seq[MAX_SEQ];
  int len;
  int bytes;
  int cost;                /* -1 = undetermined, >= 0 = sum of @cost (latency) */
  int uops;                /* -1 = undetermined, > 0 = sum of uops */
  char *joined;
} Sol;

typedef struct {
  const char *cls;
  const char **names;
  int *file;
  u64 *idx;
  int n, cap;
} ClsPool;

typedef struct {
  fm_lib *L;
  fm_mach *M;
  fm_body *spec;
  fm_code *spec_code;
  IrInfo spec_rd, spec_wr;

  /* Tracked state subset */
  RegId tracked[MAX_TRACKED];
  int ntracked;
  uint32_t spec_wmask;          /* registers written by spec */
  uint32_t scratch_mask;        /* registers allowed to be clobbered */
  uint32_t allowed_wmask;       /* spec_wmask | scratch_mask */

  int tracked_s[MAX_SCAL_TRACKED];
  int ntracked_s;
  int clobber_s[64];
  int nclobber_s;

  /* Test suite (CEGIS-extensible) */
  Snap inputs[MAX_TESTS];
  Snap wants[MAX_TESTS];
  int ntests;

  /* Pools */
  ClsPool *cpools;
  int ncpools;
  u64 *imms;
  int nimms, capimms;

  /* Candidates */
  Cand *cands;
  int ncands, capcands;

  /* Solutions */
  Sol *sols;
  int nsols, capsols;

  /* Options & probe */
  Probe probe;
  fm_smt_frame frame;
  int max_len, limit, collect_limit, rank_mode, no_prove, no_asm, stats;
  const char *emit_rule;

  /* Stats */
  u64 stat_evals, stat_smt, stat_cegis;
} Synth;

/* ---- register lookup helpers */

static int resolve_reg_name(fm_lib *L, const char *name, int *out_f, u64 *out_idx) {
  for (int i = 0; i < fm_lib_nregs(L); i++) {
    const fm_reg *r = fm_lib_reg(L, i);
    if (strcmp(r->name, name)) continue;
    /* Find slice or file for r->cls */
    for (int j = 0; j < fm_lib_nslices(L); j++) {
      const fm_slice *sl = fm_lib_slice(L, j);
      if (!strcmp(sl->cls, r->cls)) {
        int f = fm_lib_file_index(L, sl->file);
        if (f >= 0) { *out_f = f; *out_idx = r->v; return 1; }
      }
    }
    int f = fm_lib_file_index(L, r->cls);
    if (f >= 0) { *out_f = f; *out_idx = r->v; return 1; }
    if (fm_lib_nfiles(L) > 0) { *out_f = 0; *out_idx = r->v; return 1; }
  }
  return 0;
}

static int find_tracked(const Synth *S, int f, u64 idx) {
  for (int i = 0; i < S->ntracked; i++)
    if (S->tracked[i].f == f && S->tracked[i].i == idx) return i;
  return -1;
}
static int add_tracked(Synth *S, int f, u64 idx) {
  int i = find_tracked(S, f, idx);
  if (i >= 0) return i;
  if (S->ntracked >= MAX_TRACKED) return -1;
  i = S->ntracked++;
  S->tracked[i].f = f; S->tracked[i].i = idx;
  return i;
}
static int is_clobbered_s(const Synth *S, int s) {
  for (int i = 0; i < S->nclobber_s; i++) if (S->clobber_s[i] == s) return 1;
  return 0;
}
static int find_tracked_s(const Synth *S, int s) {
  for (int i = 0; i < S->ntracked_s; i++) if (S->tracked_s[i] == s) return i;
  return -1;
}

/* ---- running a compiled code snippet on a Snap */

static void load_snap(Synth *S, const Snap *in, Mem *mem, int seed_idx) {
  fm_mach *m = S->M;
  int ns = fm_lib_nscalars(S->L);
  u64 rng = 0x517cc1b727220a95ull ^ ((u64)(seed_idx + 1) * 0x9e3779b97f4a7c15ull);
  for (int i = 0; i < ns; i++) {
    int bits = fm_lib_scalar(S->L, i)->bits;
    u64 mask = (bits > 0 && bits < 64) ? ((u64)1 << bits) - 1 : ~(u64)0;
    rng ^= rng << 13; rng ^= rng >> 7; rng ^= rng << 17;
    m->S[i] = ((seed_idx == 0) ? 0 : (seed_idx == 1) ? mask : rng) & mask;
  }
  for (int i = 0; i < S->ntracked; i++) m->R[S->tracked[i].f][S->tracked[i].i] = in->r[i];
  for (int i = 0; i < S->ntracked_s; i++) m->S[S->tracked_s[i]] = in->s[i];
  if (S->spec_rd.uses_mem || S->spec_wr.uses_mem) {
    mem_copy(mem, &in->mem);
    m->mem = mem;
  }
}

static void save_snap(const Synth *S, Snap *out, const Mem *mem, int trapped) {
  const fm_mach *m = S->M;
  for (int i = 0; i < S->ntracked; i++) out->r[i] = m->R[S->tracked[i].f][S->tracked[i].i];
  for (int i = 0; i < S->ntracked_s; i++) out->s[i] = m->S[S->tracked_s[i]];
  if (S->spec_rd.uses_mem || S->spec_wr.uses_mem) mem_copy(&out->mem, mem);
  out->trapped = trapped;
}

static int run_one(Synth *S, fm_code *code, const Snap *in, Snap *out, int seed_idx) {
  Mem mem = {0};
  load_snap(S, in, &mem, seed_idx);
  S->M->undef_stop = (code == S->spec_code);
  S->M->undef_val = (seed_idx & 1) ? ~(u64)0 : 0;
  u64 npc = 0; const char *trap = NULL; int steps = 0;
  int rc = fm_exec(S->M, code, &npc, &trap, &steps);
  S->stat_evals++;
  int trapped = (rc != 0 || trap != NULL);
  save_snap(S, out, &mem, trapped);
  free(mem.v);
  return trapped;
}

static int run_seq(Synth *S, const int *seq, int len, const Snap *in, Snap *out, int seed_idx) {
  Mem mem = {0};
  load_snap(S, in, &mem, seed_idx);
  S->M->undef_stop = 0;
  S->M->undef_val = (seed_idx & 1) ? ~(u64)0 : 0;
  int trapped = 0;
  for (int k = 0; k < len; k++) {
    u64 npc = 0; const char *trap = NULL; int steps = 0;
    int rc = fm_exec(S->M, S->cands[seq[k]].code, &npc, &trap, &steps);
    S->stat_evals++;
    if (rc != 0 || trap != NULL) { trapped = 1; break; }
  }
  save_snap(S, out, &mem, trapped);
  free(mem.v);
  return trapped;
}

static int snap_matches_want(const Synth *S, const Snap *got, const Snap *want) {
  if (want->trapped) return 1; /* refinement: spec traps/undef -> don't care */
  if (got->trapped) return 0;
  for (int i = 0; i < S->ntracked; i++) {
    if (S->scratch_mask & (1u << i)) continue;
    if (got->r[i] != want->r[i]) return 0;
  }
  for (int i = 0; i < S->ntracked_s; i++) {
    if (got->s[i] != want->s[i]) return 0;
  }
  if ((S->spec_rd.uses_mem || S->spec_wr.uses_mem) && !mem_eq(&got->mem, &want->mem)) return 0;
  return 1;
}

/* ---- deterministic test suite construction */

static u64 xorshift64(u64 *state) {
  u64 x = *state;
  x ^= x << 13; x ^= x >> 7; x ^= x << 17;
  *state = x;
  return x;
}

static void build_tests(Synth *S) {
  static const u64 EDGES[16] = {
    0, 1, ~(u64)0, 2, 3, 7, 8, 63,
    64, 0x7ff, 0x800, 1ull << 31, (1ull << 31) - 1,
    1ull << 63, (1ull << 63) - 1, 0x5555555555555555ull
  };
  u64 rng = 0x9e3779b97f4a7c15ull;
  S->ntests = INIT_TESTS;
  for (int t = 0; t < INIT_TESTS; t++) {
    memset(&S->inputs[t], 0, sizeof S->inputs[t]);
    for (int i = 0; i < S->ntracked; i++) {
      const fm_file *fl = fm_lib_file(S->L, S->tracked[i].f);
      if (fl && fl->zero >= 0 && S->tracked[i].i == (u64)fl->zero) {
        S->inputs[t].r[i] = 0;
      } else if (t < 3) {
        /* First 3 tests: all equal edge values (0, 1, -1) to catch comparisons/cancels */
        S->inputs[t].r[i] = EDGES[t];
      } else if (t < 16) {
        S->inputs[t].r[i] = EDGES[(t * 5 + i * 7 + 3) % 16];
      } else {
        S->inputs[t].r[i] = xorshift64(&rng);
      }
    }
    for (int i = 0; i < S->ntracked_s; i++) {
      int bits = fm_lib_scalar(S->L, S->tracked_s[i])->bits;
      u64 mask = (bits > 0 && bits < 64) ? ((u64)1 << bits) - 1 : ~(u64)0;
      S->inputs[t].s[i] = (t < 2 ? (u64)t : xorshift64(&rng)) & mask;
    }
    run_one(S, S->spec_code, &S->inputs[t], &S->wants[t], t);
  }
}

static void add_cegis_test(Synth *S, const fm_smt_cex *cex) {
  if (S->ntests >= MAX_TESTS) return;
  int t = S->ntests++;
  memset(&S->inputs[t], 0, sizeof S->inputs[t]);
  for (int i = 0; i < cex->nregs; i++) {
    int k = find_tracked(S, cex->reg_file[i], cex->reg_idx[i]);
    if (k >= 0) S->inputs[t].r[k] = cex->reg_val[i];
  }
  for (int i = 0; i < cex->nscals; i++) {
    int k = find_tracked_s(S, cex->scal_idx[i]);
    if (k >= 0) S->inputs[t].s[k] = cex->scal_val[i];
  }
  run_one(S, S->spec_code, &S->inputs[t], &S->wants[t], t);
  S->stat_cegis++;
}

/* ---- register class & immediate pools */

static void add_imm(Synth *S, u64 v) {
  for (int i = 0; i < S->nimms; i++) if (S->imms[i] == v) return;
  if (S->nimms == S->capimms) { S->capimms = S->capimms ? 2 * S->capimms : 32; S->imms = xrealloc(S->imms, sizeof *S->imms * (size_t)S->capimms); }
  S->imms[S->nimms++] = v;
}

static void derive_imms(Synth *S, u64 c) {
  add_imm(S, c);
  add_imm(S, (u64)0 - c);
  add_imm(S, ~c);
  add_imm(S, c - 1);
  add_imm(S, c + 1);
  /* RV64/AArch64 split immediates */
  i64 sc = (i64)c;
  i64 lo12 = ((sc & 0xfff) ^ 0x800) - 0x800;
  u64 hi20 = (u64)(sc - lo12);
  add_imm(S, (u64)lo12);
  add_imm(S, hi20);
  add_imm(S, (hi20 >> 12) & 0xfffff);
  add_imm(S, c & 0xffff);
  add_imm(S, (c >> 16) & 0xffff);
  if (c > 0 && (c & (c - 1)) == 0) {
    int tz = 0; u64 tmp = c; while (!(tmp & 1)) { tz++; tmp >>= 1; }
    add_imm(S, (u64)tz);
    add_imm(S, (u64)(64 - tz));
  }
  if (c > 0 && ((c + 1) & c) == 0) {
    int bits = 0; u64 tmp = c; while (tmp) { bits++; tmp >>= 1; }
    add_imm(S, (u64)bits);
    add_imm(S, (u64)(64 - bits));
  }
}

static int cmp_u64(const void *a, const void *b) {
  i64 x = (i64)*(const u64 *)a, y = (i64)*(const u64 *)b;
  return (x > y) - (x < y);
}

static ClsPool *get_cpool(Synth *S, const char *cls, int create) {
  for (int i = 0; i < S->ncpools; i++) if (!strcmp(S->cpools[i].cls, cls)) return &S->cpools[i];
  if (!create) return NULL;
  S->cpools = xrealloc(S->cpools, sizeof *S->cpools * (size_t)(S->ncpools + 1));
  ClsPool *cp = &S->cpools[S->ncpools++];
  memset(cp, 0, sizeof *cp);
  cp->cls = cls;
  return cp;
}

static void add_to_cpool(ClsPool *cp, const char *name, int f, u64 idx) {
  /* Keep one canonical name per (file, idx) in this class. */
  for (int i = 0; i < cp->n; i++) if (cp->file[i] == f && cp->idx[i] == idx) return;
  if (cp->n == cp->cap) {
    cp->cap = cp->cap ? 2 * cp->cap : 8;
    cp->names = xrealloc(cp->names, sizeof *cp->names * (size_t)cp->cap);
    cp->file = xrealloc(cp->file, sizeof *cp->file * (size_t)cp->cap);
    cp->idx = xrealloc(cp->idx, sizeof *cp->idx * (size_t)cp->cap);
  }
  cp->names[cp->n] = name; cp->file[cp->n] = f; cp->idx[cp->n] = idx; cp->n++;
}

static void build_reg_pools(Synth *S, const char *spec_text) {
  /* Include zero register of any tracked file so e.g. `sub x10, x0, x11` is available. */
  int ntracked_orig = S->ntracked;
  for (int i = 0; i < ntracked_orig; i++) {
    const fm_file *fl = fm_lib_file(S->L, S->tracked[i].f);
    if (fl && fl->zero >= 0) add_tracked(S, S->tracked[i].f, (u64)fl->zero);
  }
  /* First pass: prefer register spellings that literally appear in spec_text. */
  for (int pass = 0; pass < 2; pass++) {
    for (int i = 0; i < fm_lib_nregs(S->L); i++) {
      const fm_reg *r = fm_lib_reg(S->L, i);
      int f = -1; u64 idx = 0;
      if (!resolve_reg_name(S->L, r->name, &f, &idx)) continue;
      if (find_tracked(S, f, idx) < 0) continue;
      if (pass == 0 && (!spec_text || !strstr(spec_text, r->name))) continue;
      ClsPool *cp = get_cpool(S, r->cls, 1);
      add_to_cpool(cp, r->name, f, idx);
    }
  }
}

/* ---- candidate instruction instantiation */

static int pat_equal(const fm_pat *a, const fm_pat *b) {
  if (a->n != b->n) return 0;
  for (int i = 0; i < a->n; i++) {
    if (a->v[i].cap != b->v[i].cap) return 0;
    if (a->v[i].cap) {
      if ((a->v[i].cls == NULL) != (b->v[i].cls == NULL)) return 0;
      if (a->v[i].cls && strcmp(a->v[i].cls, b->v[i].cls)) return 0;
    } else {
      if (a->v[i].lit.k != b->v[i].lit.k) return 0;
      if (a->v[i].lit.k == 'n' ? a->v[i].lit.n != b->v[i].lit.n : strcmp(a->v[i].lit.s, b->v[i].lit.s)) return 0;
    }
  }
  return 1;
}

static int unbound_skip(const fm_body *b, int allow_mem, int allow_pc) {
  for (int i = 0; i < b->n; i++) {
    const fm_s *s = b->v[i];
    if (s->k == S_STORE && !allow_mem) return 1;
    if (s->k == S_SET && !strcmp(s->s, "pc") && !allow_pc) return 1;
    if (s->k == S_IF && (unbound_skip(&s->th, allow_mem, allow_pc) || unbound_skip(&s->el, allow_mem, allow_pc))) return 1;
  }
  return 0;
}

static void format_stmt(const fm_pat *pat, const char **vals, char *out, size_t cap) {
  size_t pos = 0;
  int ci = 0;
  for (int i = 0; i < pat->n; i++) {
    const char *tok = NULL;
    char nbuf[32];
    if (pat->v[i].cap) {
      tok = vals[ci++];
    } else if (pat->v[i].lit.k == 'n') {
      snprintf(nbuf, sizeof nbuf, "%llu", (unsigned long long)pat->v[i].lit.n);
      tok = nbuf;
    } else {
      tok = pat->v[i].lit.s;
    }
    int is_punct = !pat->v[i].cap && pat->v[i].lit.k == 'o' &&
                   (!strcmp(tok, ",") || !strcmp(tok, "]") || !strcmp(tok, ")"));
    int prev_open = i > 0 && !pat->v[i - 1].cap && pat->v[i - 1].lit.k == 'o' &&
                    (!strcmp(pat->v[i - 1].lit.s, "[") || !strcmp(pat->v[i - 1].lit.s, "("));
    if (i > 0 && !is_punct && !prev_open && pos + 1 < cap) out[pos++] = ' ';
    size_t tn = strlen(tok);
    if (pos + tn < cap) { memcpy(out + pos, tok, tn); pos += tn; }
  }
  out[pos] = 0;
}

static void try_add_cand(Synth *S, const char *stmt) {
  fm_found f;
  fm_meaning *m = fm_find(S->L, stmt, 0, &f);
  if (!m) return;
  fm_label lab = {"$", 0x400000};
  fm_body *ir = fm_bind(S->L, m, &f, &lab, 1);
  if (!ir) return;
  if (!fm_smt_supported(ir)) { fm_body_free(ir); return; }

  IrInfo rd, wr; memset(&rd, 0, sizeof rd); memset(&wr, 0, sizeof wr);
  walk_body(S->L, ir, &rd, &wr);

  /* Skip instructions that write pc or touch memory when spec does not. */
  if (wr.writes_pc && !S->spec_wr.writes_pc) { fm_body_free(ir); return; }
  if ((rd.uses_mem || wr.uses_mem) && !(S->spec_rd.uses_mem || S->spec_wr.uses_mem)) { fm_body_free(ir); return; }

  /* Frame check: candidate may only write tracked registers in allowed_wmask! */
  uint32_t wmask = 0, rmask = 0;
  for (int i = 0; i < wr.nr; i++) {
    int k = find_tracked(S, wr.r[i].f, wr.r[i].i);
    if (k < 0 || !(S->allowed_wmask & (1u << k))) { fm_body_free(ir); return; }
    wmask |= 1u << k;
  }
  /* Also skip if candidate reads an untracked register (not in our register pool). */
  for (int i = 0; i < rd.nr; i++) {
    int k = find_tracked(S, rd.r[i].f, rd.r[i].i);
    if (k < 0) { fm_body_free(ir); return; }
    rmask |= 1u << k;
  }
  /* Frame check on scalars: may only write clobbered scalars or spec-written scalars. */
  uint32_t srmask = 0, swmask = 0;
  for (int i = 0; i < wr.ns; i++) {
    int s = wr.s[i];
    if (!is_clobbered_s(S, s)) {
      int k = find_tracked_s(S, s);
      if (k < 0) { fm_body_free(ir); return; }
      swmask |= 1u << k;
    }
  }
  for (int i = 0; i < rd.ns; i++) {
    int s = rd.s[i];
    int k = find_tracked_s(S, s);
    if (k >= 0) srmask |= 1u << k;
  }
  /* Skip pure no-ops (writes nothing). */
  if (!wmask && !swmask && !wr.writes_mem) { fm_body_free(ir); return; }

  /* Pre-compile for fast VM execution. */
  fm_stmt st = {0x400000, 4, stmt, ir};
  fm_code *code = fm_compile(S->M, &st, 1, 0);
  if (!code) { fm_body_free(ir); return; }

  if (S->ncands == S->capcands) {
    S->capcands = S->capcands ? 2 * S->capcands : 256;
    S->cands = xrealloc(S->cands, sizeof *S->cands * (size_t)S->capcands);
  }
  Cand *c = &S->cands[S->ncands++];
  memset(c, 0, sizeof *c);
  c->text = xstrdup(stmt);
  c->ir = ir;
  c->code = code;
  c->rmask = rmask; c->wmask = wmask;
  c->srmask = srmask; c->swmask = swmask;
  c->writes_mem = wr.writes_mem;
  c->cost = (m->rule && m->rule->cost >= 0) ? m->rule->cost : -1;
  c->uops = (m->rule && m->rule->uops > 0) ? m->rule->uops : -1;
}

typedef struct {
  int ncaps, nimms;
  const char *cls[8];
  const char *vals[8];
  char ibufs[8][32];
} InstCtx;

static void enum_caps(Synth *S, const fm_pat *pat, InstCtx *I, int k) {
  if (k == I->ncaps) {
    char stmt[256];
    format_stmt(pat, I->vals, stmt, sizeof stmt);
    try_add_cand(S, stmt);
    return;
  }
  if (I->cls[k]) {
    ClsPool *cp = get_cpool(S, I->cls[k], 0);
    if (!cp || !cp->n) return;
    for (int i = 0; i < cp->n; i++) {
      I->vals[k] = cp->names[i];
      enum_caps(S, pat, I, k + 1);
    }
  } else if (I->nimms == 2) {
    /* Compact pool for 2-immediate forms (e.g. x64 SIB lea [b + i*s + o], AArch64 bitfields). */
    static const i64 SMALL_IMMS[] = {0, 1, 2, 4, 8};
    for (size_t i = 0; i < sizeof SMALL_IMMS / sizeof SMALL_IMMS[0]; i++) {
      snprintf(I->ibufs[k], sizeof I->ibufs[k], "%lld", (long long)SMALL_IMMS[i]);
      I->vals[k] = I->ibufs[k];
      enum_caps(S, pat, I, k + 1);
    }
  } else {
    for (int i = 0; i < S->nimms; i++) {
      snprintf(I->ibufs[k], sizeof I->ibufs[k], "%lld", (long long)(i64)S->imms[i]);
      I->vals[k] = I->ibufs[k];
      enum_caps(S, pat, I, k + 1);
    }
  }
}

static void build_candidates(Synth *S) {
  int allow_mem = S->spec_rd.uses_mem || S->spec_wr.uses_mem;
  int allow_pc = S->spec_wr.writes_pc;
  int nr = fm_lib_nrules(S->L);
  /* Walk in definition order (core rules before extensions), deduplicating identical patterns. */
  const fm_pat **seen = xmalloc(sizeof *seen * (size_t)(nr + 1));
  int nseen = 0;

  for (int i = 0; i < nr; i++) {
    fm_rule *r = fm_lib_rule(S->L, i);
    if (fm_rule_helper(r) || !r->meaning) continue;
    int dup = 0;
    for (int j = 0; j < nseen; j++) if (pat_equal(seen[j], &r->pat)) { dup = 1; break; }
    if (dup) continue;
    seen[nseen++] = &r->pat;

    if (unbound_skip(&r->meaning->body, allow_mem, allow_pc)) continue;

    InstCtx I; memset(&I, 0, sizeof I);
    int nim = 0, ok = 1;
    for (int j = 0; j < r->pat.n; j++) {
      if (!r->pat.v[j].cap) continue;
      if (I.ncaps >= 5) { ok = 0; break; }
      I.cls[I.ncaps++] = r->pat.v[j].cls;
      if (!r->pat.v[j].cls) nim++;
    }
    I.nimms = nim;
    if (!ok || nim > 2) continue;
    if (nim == 2 && I.ncaps > 5) continue;
    enum_caps(S, &r->pat, &I, 0);
  }
  free(seen);
}

/* ---- verification & solution recording */

static int check_cand_asm(Synth *S, int ci) {
  if (S->no_asm) return 4;
  Cand *c = &S->cands[ci];
  if (c->asm_state == 1) return c->asm_bytes;
  if (c->asm_state == -1) return -1;
  int b = probe_stmt(&S->probe, c->text);
  if (b >= 0) { c->asm_state = 1; c->asm_bytes = b; return b; }
  c->asm_state = -1;
  return -1;
}

static int verify_and_record(Synth *S, const int *seq, int len) {
  /* 1. Encodability check on each instruction (cached per Cand). */
  int total_bytes = 0;
  for (int i = 0; i < len; i++) {
    int b = check_cand_asm(S, seq[i]);
    if (b < 0) return 0;
    total_bytes += b;
  }
  /* 2. Z3 equivalence proof (unless --no-prove). */
  if (!S->no_prove) {
    const fm_body *bodies[MAX_SEQ];
    for (int i = 0; i < len; i++) bodies[i] = S->cands[seq[i]].ir;
    fm_smt_cex cex; memset(&cex, 0, sizeof cex);
    S->stat_smt++;
    int r = fm_smt_equiv(S->L, S->spec, bodies, len, &S->frame, &cex);
    if (r == FM_SMT_SAT) {
      add_cegis_test(S, &cex);
      fm_smt_cex_free(&cex);
      return 0;
    }
    fm_smt_cex_free(&cex);
    if (r != FM_SMT_UNSAT) return 0;
  }
  /* 3. Record proven solution (deduplicated by text). */
  size_t tlen = 1;
  for (int i = 0; i < len; i++) tlen += strlen(S->cands[seq[i]].text) + 2;
  char *joined = xmalloc(tlen);
  joined[0] = 0;
  for (int i = 0; i < len; i++) {
    if (i) strcat(joined, "\n");
    strcat(joined, S->cands[seq[i]].text);
  }
  for (int i = 0; i < S->nsols; i++) {
    if (!strcmp(S->sols[i].joined, joined)) { free(joined); return 0; }
  }
  if (S->nsols == S->capsols) {
    S->capsols = S->capsols ? 2 * S->capsols : 8;
    S->sols = xrealloc(S->sols, sizeof *S->sols * (size_t)S->capsols);
  }
  int total_cost = 0, total_uops = 0;
  for (int i = 0; i < len; i++) {
    int cc = S->cands[seq[i]].cost;
    if (cc < 0) { total_cost = -1; break; }
    total_cost += cc;
  }
  for (int i = 0; i < len; i++) {
    int uu = S->cands[seq[i]].uops;
    if (uu < 0) { total_uops = -1; break; }
    total_uops += uu;
  }
  Sol *sol = &S->sols[S->nsols++];
  memcpy(sol->seq, seq, sizeof *seq * (size_t)len);
  sol->len = len; sol->bytes = total_bytes; sol->cost = total_cost; sol->uops = total_uops; sol->joined = joined;
  return 1;
}

/* ---- fingerprinting & observational-equivalence hash table */

enum { RANK_LATENCY = 0, RANK_THROUGHPUT = 1, RANK_SIZE = 2 };

static int seq_cost(const Synth *S, const int *seq, int len) {
  int total = 0;
  for (int i = 0; i < len; i++) {
    int c = S->cands[seq[i]].cost;
    if (c < 0) return -1;
    total += c;
  }
  return total;
}

static int seq_uops(const Synth *S, const int *seq, int len) {
  int total = 0;
  for (int i = 0; i < len; i++) {
    int u = S->cands[seq[i]].uops;
    if (u < 0) return -1;
    total += u;
  }
  return total;
}

static int node_better(int rank_mode, int ca, int ua, int cb, int ub) {
  if (rank_mode == RANK_THROUGHPUT) {
    int ka = ua > 0, kb = ub > 0;
    if (ka != kb) return ka > kb;
    if (ka && ua != ub) return ua < ub;
    int lka = ca >= 0, lkb = cb >= 0;
    if (lka != lkb) return lka > lkb;
    if (lka && ca != cb) return ca < cb;
    return 0;
  }
  /* RANK_LATENCY (default) */
  int ka = ca >= 0, kb = cb >= 0;
  if (ka != kb) return ka > kb;
  if (ka && ca != cb) return ca < cb;
  int uka = ua > 0, ukb = ub > 0;
  if (uka != ukb) return uka > ukb;
  if (uka && ua != ub) return ua < ub;
  return 0;
}

static u64 snap_fp(const Synth *S, const Snap *st) {
  u64 h = 14695981039346656037ull;
  for (int t = 0; t < FP_STATES; t++) {
    h ^= (u64)st[t].trapped + 1; h *= 1099511628211ull;
    for (int i = 0; i < S->ntracked; i++) { h ^= st[t].r[i]; h *= 1099511628211ull; }
    for (int i = 0; i < S->ntracked_s; i++) { h ^= st[t].s[i]; h *= 1099511628211ull; }
  }
  return h;
}

static int snap_vec_eq(const Synth *S, const Snap *a, const Snap *b) {
  for (int t = 0; t < FP_STATES; t++) {
    if (a[t].trapped != b[t].trapped) return 0;
    for (int i = 0; i < S->ntracked; i++) if (a[t].r[i] != b[t].r[i]) return 0;
    for (int i = 0; i < S->ntracked_s; i++) if (a[t].s[i] != b[t].s[i]) return 0;
    if ((S->spec_rd.uses_mem || S->spec_wr.uses_mem) && !mem_eq(&a[t].mem, &b[t].mem)) return 0;
  }
  return 1;
}

typedef struct { Node *nodes; int n, cap; int *ht; size_t htcap; } Layer;

static void layer_init(Layer *L, size_t htcap) {
  memset(L, 0, sizeof *L);
  L->htcap = htcap;
  L->ht = xmalloc(htcap * sizeof *L->ht);
  for (size_t i = 0; i < htcap; i++) L->ht[i] = -1;
}
static void layer_free(Layer *L) {
  for (int i = 0; i < L->n; i++)
    for (int t = 0; t < FP_STATES; t++) free(L->nodes[i].st[t].mem.v);
  free(L->nodes); free(L->ht);
  memset(L, 0, sizeof *L);
}
static int layer_find(const Synth *S, const Layer *L, u64 fp, const Snap *st) {
  size_t i = (size_t)fp & (L->htcap - 1);
  while (L->ht[i] >= 0) {
    const Node *nd = &L->nodes[L->ht[i]];
    if (nd->fp == fp && snap_vec_eq(S, nd->st, st)) return L->ht[i];
    i = (i + 1) & (L->htcap - 1);
  }
  return -1;
}
static int layer_has(const Synth *S, const Layer *L, u64 fp, const Snap *st) {
  return layer_find(S, L, fp, st) >= 0;
}
static int layer_add(const Synth *S, Layer *L, const int *seq, int len, const Snap *st, u64 fp) {
  int cost = len ? seq_cost(S, seq, len) : 0;
  int uops = len ? seq_uops(S, seq, len) : 0;
  int existing = layer_find(S, L, fp, st);
  if (existing >= 0) {
    /* Replace representative if this sequence has a strictly better known @cost/uops. */
    if (S->rank_mode != RANK_SIZE &&
        node_better(S->rank_mode, cost, uops, L->nodes[existing].cost, L->nodes[existing].uops)) {
      memcpy(L->nodes[existing].seq, seq, sizeof *seq * (size_t)len);
      L->nodes[existing].len = len;
      L->nodes[existing].cost = cost;
      L->nodes[existing].uops = uops;
    }
    return 0;
  }
  if (L->n >= MAX_CLASSES) return 0;
  if (L->n == L->cap) { L->cap = L->cap ? 2 * L->cap : 256; L->nodes = xrealloc(L->nodes, sizeof *L->nodes * (size_t)L->cap); }
  int idx = L->n++;
  Node *nd = &L->nodes[idx];
  memset(nd, 0, sizeof *nd);
  memcpy(nd->seq, seq, sizeof *seq * (size_t)len);
  nd->len = len; nd->fp = fp; nd->cost = cost; nd->uops = uops;
  for (int t = 0; t < FP_STATES; t++) {
    nd->st[t] = st[t];
    nd->st[t].mem.v = NULL; nd->st[t].mem.n = nd->st[t].mem.cap = 0;
    if (st[t].mem.n) mem_copy(&nd->st[t].mem, &st[t].mem);
  }
  size_t i = (size_t)fp & (L->htcap - 1);
  while (L->ht[i] >= 0) i = (i + 1) & (L->htcap - 1);
  L->ht[i] = idx;
  return 1;
}

/* ---- Tier 1 & Tier 2 search */

static void search_tier1(Synth *S) {
  Snap out; memset(&out, 0, sizeof out);
  for (int ci = 0; ci < S->ncands; ci++) {
    const Cand *c = &S->cands[ci];
    if (S->spec_wmask && !(c->wmask & S->spec_wmask)) continue;
    int ok = 1;
    for (int t = 0; t < S->ntests; t++) {
      run_one(S, c->code, &S->inputs[t], &out, t);
      if (!snap_matches_want(S, &out, &S->wants[t])) { ok = 0; break; }
    }
    if (ok) {
      int seq[1] = {ci};
      verify_and_record(S, seq, 1);
      if (S->nsols >= S->collect_limit) break;
    }
  }
  free(out.mem.v);
}

static void search_tier2(Synth *S) {
  Layer layers[MAX_SEQ];
  memset(layers, 0, sizeof layers);
  layer_init(&layers[0], 16384); /* identity state */
  u64 id_fp = snap_fp(S, S->inputs);
  int empty_seq[1] = {0};
  layer_add(S, &layers[0], empty_seq, 0, S->inputs, id_fp);

  /* Build layer[1]: observational-equivalence classes after 1 instruction. */
  layer_init(&layers[1], 16384);
  Snap buf[FP_STATES]; memset(buf, 0, sizeof buf);
  for (int ci = 0; ci < S->ncands; ci++) {
    int trapped_any = 0;
    for (int t = 0; t < FP_STATES; t++) {
      run_one(S, S->cands[ci].code, &S->inputs[t], &buf[t], t);
      if (buf[t].trapped && !S->wants[t].trapped) { trapped_any = 1; break; }
    }
    if (trapped_any) continue;
    u64 fp = snap_fp(S, buf);
    if (layer_has(S, &layers[0], fp, buf)) continue; /* no-op */
    int seq[1] = {ci};
    layer_add(S, &layers[1], seq, 1, buf, fp);
  }
  if (S->stats) fprintf(stderr, "synth: depth 1 classes = %d (from %d cands)\n", layers[1].n, S->ncands);

  Snap out; memset(&out, 0, sizeof out);
  for (int depth = 2; depth <= S->max_len && S->nsols < S->collect_limit; depth++) {
    Layer *prev = &layers[depth - 1];
    int build_next = (depth < S->max_len);
    if (build_next) layer_init(&layers[depth], 16384);

    for (int pi = 0; pi < prev->n && S->nsols < S->collect_limit; pi++) {
      const Node *nd = &prev->nodes[pi];
      uint32_t prev_w = S->cands[nd->seq[nd->len - 1]].wmask;
      uint32_t prev_sw = S->cands[nd->seq[nd->len - 1]].swmask;
      int prev_wm = S->cands[nd->seq[nd->len - 1]].writes_mem;

      for (int ci = 0; ci < S->ncands && S->nsols < S->collect_limit; ci++) {
        const Cand *c = &S->cands[ci];
        /* Dataflow pruning: next insn must consume something produced by prev's last insn. */
        if (!((c->rmask & prev_w) || (c->srmask & prev_sw) || prev_wm)) continue;

        /* Fast concrete check on state 0 using cached prev state (1 fm_exec!). */
        int can_finish = (!S->spec_wmask || (c->wmask & S->spec_wmask) ||
                          (nd->st[0].r[0] == S->wants[0].r[0]));
        run_one(S, c->code, &nd->st[0], &buf[0], 0);
        if (can_finish && snap_matches_want(S, &buf[0], &S->wants[0])) {
          int ok = 1;
          for (int t = 1; t < FP_STATES; t++) {
            run_one(S, c->code, &nd->st[t], &buf[t], t);
            if (!snap_matches_want(S, &buf[t], &S->wants[t])) { ok = 0; break; }
          }
          if (ok) {
            int seq[MAX_SEQ];
            memcpy(seq, nd->seq, sizeof *seq * (size_t)nd->len);
            seq[nd->len] = ci;
            for (int t = FP_STATES; t < S->ntests; t++) {
              run_seq(S, seq, depth, &S->inputs[t], &out, t);
              if (!snap_matches_want(S, &out, &S->wants[t])) { ok = 0; break; }
            }
            if (ok) {
              verify_and_record(S, seq, depth);
              if (S->nsols >= S->collect_limit) break;
            }
          }
        }

        if (build_next && layers[depth].n < MAX_CLASSES && !(buf[0].trapped && !S->wants[0].trapped)) {
          int trapped_any = 0;
          for (int t = 1; t < FP_STATES; t++) {
            run_one(S, c->code, &nd->st[t], &buf[t], t);
            if (buf[t].trapped && !S->wants[t].trapped) { trapped_any = 1; break; }
          }
          if (!trapped_any) {
            u64 fp = snap_fp(S, buf);
            int seen = 0;
            for (int d = 0; d < depth; d++)
              if (layer_has(S, &layers[d], fp, buf)) { seen = 1; break; }
            if (!seen) {
              int seq[MAX_SEQ];
              memcpy(seq, nd->seq, sizeof *seq * (size_t)nd->len);
              seq[nd->len] = ci;
              layer_add(S, &layers[depth], seq, depth, buf, fp);
            }
          }
        }
      }
    }
    if (build_next && S->stats)
      fprintf(stderr, "synth: depth %d classes = %d\n", depth, layers[depth].n);
    if (S->nsols >= S->limit) break;
  }

  free(out.mem.v);
  for (int t = 0; t < FP_STATES; t++) free(buf[t].mem.v);
  for (int d = 0; d < MAX_SEQ; d++) if (layers[d].ht) layer_free(&layers[d]);
}

static int cmp_sol_latency(const void *a, const void *b) {
  const Sol *x = a, *y = b;
  int xk = x->cost >= 0, yk = y->cost >= 0;
  if (xk != yk) return yk - xk; /* known @cost strictly beats undetermined */
  if (xk && x->cost != y->cost) return x->cost - y->cost;
  int xu = x->uops > 0, yu = y->uops > 0;
  if (xu != yu) return yu - xu;
  if (xu && x->uops != y->uops) return x->uops - y->uops;
  if (x->bytes != y->bytes) return x->bytes - y->bytes;
  if (x->len != y->len) return x->len - y->len;
  return strcmp(x->joined, y->joined);
}

static int cmp_sol_throughput(const void *a, const void *b) {
  const Sol *x = a, *y = b;
  int xu = x->uops > 0, yu = y->uops > 0;
  if (xu != yu) return yu - xu; /* known uops strictly beats undetermined */
  if (xu && x->uops != y->uops) return x->uops - y->uops;
  int xk = x->cost >= 0, yk = y->cost >= 0;
  if (xk != yk) return yk - xk;
  if (xk && x->cost != y->cost) return x->cost - y->cost;
  if (x->bytes != y->bytes) return x->bytes - y->bytes;
  if (x->len != y->len) return x->len - y->len;
  return strcmp(x->joined, y->joined);
}

static int cmp_sol_size(const void *a, const void *b) {
  const Sol *x = a, *y = b;
  if (x->bytes != y->bytes) return x->bytes - y->bytes;
  if (x->len != y->len) return x->len - y->len;
  return strcmp(x->joined, y->joined);
}

/* ---- CLI parsing & entrypoint */

static char *read_file_all(const char *path) {
  FILE *f = !strcmp(path, "-") ? stdin : fopen(path, "rb");
  if (!f) { fprintf(stderr, "synth: cannot open %s: %s\n", path, strerror(errno)); return NULL; }
  size_t cap = 1024, n = 0;
  char *buf = xmalloc(cap);
  size_t nr;
  while ((nr = fread(buf + n, 1, cap - n - 1, f)) > 0) {
    n += nr;
    if (cap - n - 1 == 0) { cap *= 2; buf = xrealloc(buf, cap); }
  }
  buf[n] = 0;
  if (f != stdin) fclose(f);
  return buf;
}

static void split_csv(const char *s, void (*cb)(const char *, void *), void *ud) {
  char *copy = xstrdup(s);
  for (char *t = strtok(copy, ","); t; t = strtok(NULL, ",")) {
    while (*t == ' ' || *t == '\t') t++;
    if (*t) cb(t, ud);
  }
  free(copy);
}

static void add_scratch_cb(const char *name, void *ud) {
  Synth *S = ud;
  int f = -1; u64 idx = 0;
  if (!resolve_reg_name(S->L, name, &f, &idx)) {
    fprintf(stderr, "synth: unknown scratch register '%s'\n", name);
    exit(2);
  }
  int k = add_tracked(S, f, idx);
  if (k >= 0) S->scratch_mask |= 1u << k;
}

static void add_extra_reg_cb(const char *name, void *ud) {
  Synth *S = ud;
  int f = -1; u64 idx = 0;
  if (!resolve_reg_name(S->L, name, &f, &idx)) {
    fprintf(stderr, "synth: unknown register '%s'\n", name);
    exit(2);
  }
  add_tracked(S, f, idx);
}

static void add_extra_imm_cb(const char *s, void *ud) {
  Synth *S = ud;
  i64 v = strtoll(s, NULL, 0);
  derive_imms(S, (u64)v);
}

static void add_flag_scalars(Synth *S, int skip_spec_written) {
  static const char *const FLAGS[] = {"cf", "pf", "af", "zf", "sf", "of", "nf", "vf", NULL};
  for (int i = 0; FLAGS[i]; i++) {
    int k = fm_lib_scalar_index(S->L, FLAGS[i]);
    if (k < 0) continue;
    if (skip_spec_written) {
      int sw = 0;
      for (int j = 0; j < S->spec_wr.ns; j++) if (S->spec_wr.s[j] == k) sw = 1;
      if (sw) continue;
    }
    add_int(S->clobber_s, &S->nclobber_s, 64, k);
  }
}

static void add_clobber_cb(const char *name, void *ud) {
  Synth *S = ud;
  if (!strcmp(name, "none")) return;
  if (!strcmp(name, "flags")) { add_flag_scalars(S, 0); return; }
  int k = fm_lib_scalar_index(S->L, name);
  if (k < 0) { fprintf(stderr, "synth: unknown clobber scalar '%s'\n", name); exit(2); }
  add_int(S->clobber_s, &S->nclobber_s, 64, k);
}

static void usage(void) {
  fprintf(stderr,
    "usage: fiatm synth LIB[,LIB...] [MEANING] [OPTIONS]\n"
    "       fiatm synth --target x64|a64|rv64im FILE [--trace] [-o RAW]\n"
    "  --max N           max sequence length (1..3, default 2)\n"
    "  --scratch R,...   registers allowed to be clobbered\n"
    "  --clobber S,...   scalars allowed to be clobbered (default: flags; or none)\n"
    "  --regs R,...      extra registers in operand pool\n"
    "  --imm K,...       extra immediates in operand pool\n"
    "  --limit N         max solutions to report (default 1)\n"
    "  --rank MODE       ranking: latency (or cost), throughput, or size (default: latency)\n"
    "  --rlimit N        Z3 rlimit per proof (default 500000)\n"
    "  --no-prove        skip Z3 proof (concrete only)\n"
    "  --no-asm          skip fiat --probe encodability check\n"
    "  --file PATH       read MEANING from file (`-` for stdin)\n"
    "  --emit-rule HEAD  emit best solution as a Fiat rule with @proven\n"
    "  --stats           print search statistics to stderr\n");
}

int fm_synth_main(int argc, char **argv) {
  if (argc < 1) { usage(); return 2; }
  Synth S; memset(&S, 0, sizeof S);
  S.max_len = 2; S.limit = 1; S.frame.ignore_pc = 1; S.frame.rlimit = 500000;

  const char *lib_arg = argv[0];
  const char *spec_arg = NULL;
  const char *file_arg = NULL;
  const char *scratch_arg = NULL;
  const char *clobber_arg = NULL;
  const char *regs_arg = NULL;
  const char *imm_arg = NULL;

  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "--max") && i + 1 < argc) { S.max_len = atoi(argv[++i]); }
    else if (!strcmp(argv[i], "--scratch") && i + 1 < argc) { scratch_arg = argv[++i]; }
    else if (!strcmp(argv[i], "--clobber") && i + 1 < argc) { clobber_arg = argv[++i]; }
    else if (!strcmp(argv[i], "--regs") && i + 1 < argc) { regs_arg = argv[++i]; }
    else if (!strcmp(argv[i], "--imm") && i + 1 < argc) { imm_arg = argv[++i]; }
    else if (!strcmp(argv[i], "--limit") && i + 1 < argc) { S.limit = atoi(argv[++i]); }
    else if (!strcmp(argv[i], "--rank") && i + 1 < argc) {
      const char *rk = argv[++i];
      if (!strcmp(rk, "cost") || !strcmp(rk, "latency")) S.rank_mode = RANK_LATENCY;
      else if (!strcmp(rk, "throughput")) S.rank_mode = RANK_THROUGHPUT;
      else if (!strcmp(rk, "size")) S.rank_mode = RANK_SIZE;
      else { fprintf(stderr, "synth: unknown --rank '%s' (expected latency, throughput, cost, or size)\n", rk); return 2; }
    }
    else if (!strcmp(argv[i], "--rlimit") && i + 1 < argc) { S.frame.rlimit = strtoull(argv[++i], NULL, 0); }
    else if (!strcmp(argv[i], "--no-prove")) { S.no_prove = 1; }
    else if (!strcmp(argv[i], "--no-asm")) { S.no_asm = 1; }
    else if (!strcmp(argv[i], "--file") && i + 1 < argc) { file_arg = argv[++i]; }
    else if (!strcmp(argv[i], "--emit-rule") && i + 1 < argc) { S.emit_rule = argv[++i]; }
    else if (!strcmp(argv[i], "--stats")) { S.stats = 1; }
    else if (argv[i][0] == '-') { usage(); return 2; }
    else if (!spec_arg) { spec_arg = argv[i]; }
    else { usage(); return 2; }
  }
  if (S.max_len < 1) S.max_len = 1;
  if (S.max_len > 3) S.max_len = 3;
  if (S.limit < 1) S.limit = 1;
  S.collect_limit = S.limit > 8 ? S.limit : 8;

  char *owned_spec = NULL;
  if (file_arg) {
    owned_spec = read_file_all(file_arg);
    if (!owned_spec) return 1;
    spec_arg = owned_spec;
  }
  if (!spec_arg) { usage(); return 2; }

  char *libs_copy = xstrdup(lib_arg);
  for (char *t = strtok(libs_copy, ","); t && S.probe.nlibs < 16; t = strtok(NULL, ","))
    S.probe.lib_paths[S.probe.nlibs++] = t;
  S.L = fm_lib_new(S.probe.lib_paths, S.probe.nlibs, NULL, 0);
  if (!S.L) { fprintf(stderr, "synth: %s\n", fm_error()); free(libs_copy); free(owned_spec); return 1; }

  fm_label lab = {"$", 0x400000};
  S.spec = fm_parse_and_bind(S.L, spec_arg, &lab, 1);
  if (!S.spec) { fprintf(stderr, "synth: %s\n", fm_error()); free(libs_copy); free(owned_spec); return 1; }
  if (!S.no_prove && !fm_smt_supported(S.spec)) {
    fprintf(stderr, "synth: meaning uses operations not supported by SMT verifier (use --no-prove for concrete-only)\n");
    fm_body_free(S.spec); free(libs_copy); free(owned_spec); return 1;
  }

  S.M = fm_mach_new(S.L);
  S.M->load = mload; S.M->store = mstore;
  S.M->undef_stop = 1;
  fm_stmt sp_st = {0x400000, 4, "<spec>", S.spec};
  S.spec_code = fm_compile(S.M, &sp_st, 1, 0);
  if (!S.spec_code) { fprintf(stderr, "synth: %s\n", fm_error()); return 1; }

  walk_body(S.L, S.spec, &S.spec_rd, &S.spec_wr);
  for (int i = 0; i < S.spec_rd.nr; i++) add_tracked(&S, S.spec_rd.r[i].f, S.spec_rd.r[i].i);
  for (int i = 0; i < S.spec_wr.nr; i++) {
    int k = add_tracked(&S, S.spec_wr.r[i].f, S.spec_wr.r[i].i);
    if (k >= 0) S.spec_wmask |= 1u << k;
  }
  if (scratch_arg) split_csv(scratch_arg, add_scratch_cb, &S);
  if (regs_arg) split_csv(regs_arg, add_extra_reg_cb, &S);
  S.allowed_wmask = S.spec_wmask | S.scratch_mask;

  /* Clobbered scalars: default = flags (except flags explicitly written by spec). */
  if (clobber_arg) split_csv(clobber_arg, add_clobber_cb, &S);
  else add_flag_scalars(&S, 1);

  /* Track all non-clobbered scalars mentioned by spec (or all non-clobbered scalars in L if small). */
  for (int i = 0; i < S.spec_rd.ns; i++)
    if (!is_clobbered_s(&S, S.spec_rd.s[i])) add_int(S.tracked_s, &S.ntracked_s, MAX_SCAL_TRACKED, S.spec_rd.s[i]);
  for (int i = 0; i < S.spec_wr.ns; i++)
    if (!is_clobbered_s(&S, S.spec_wr.s[i])) add_int(S.tracked_s, &S.ntracked_s, MAX_SCAL_TRACKED, S.spec_wr.s[i]);

  /* Build SMT frame condition. */
  int sc_f[MAX_TRACKED]; u64 sc_i[MAX_TRACKED]; int nsc = 0;
  for (int i = 0; i < S.ntracked; i++) {
    if (S.scratch_mask & (1u << i)) { sc_f[nsc] = S.tracked[i].f; sc_i[nsc] = S.tracked[i].i; nsc++; }
  }
  S.frame.scratch_file = sc_f; S.frame.scratch_idx = sc_i; S.frame.nscratch = nsc;
  S.frame.clobber_scalar = S.clobber_s; S.frame.nclobber = S.nclobber_s;

  /* Build immediate pool. */
  static const i64 BASE_IMMS[] = {0, 1, -1, 2, 3, 4, 8, 16, 32};
  for (size_t i = 0; i < sizeof BASE_IMMS / sizeof BASE_IMMS[0]; i++) add_imm(&S, (u64)BASE_IMMS[i]);
  for (int i = 0; i < S.spec_rd.nconsts; i++) derive_imms(&S, S.spec_rd.consts[i]);
  if (imm_arg) split_csv(imm_arg, add_extra_imm_cb, &S);
  qsort(S.imms, (size_t)S.nimms, sizeof *S.imms, cmp_u64);

  build_reg_pools(&S, spec_arg);
  build_tests(&S);
  build_candidates(&S);

  if (S.stats) {
    int costed = 0;
    for (int i = 0; i < S.ncands; i++) if (S.cands[i].cost >= 0) costed++;
    fprintf(stderr, "synth: %d tracked regs, %d imms, %d candidate insns (%d costed, %d undetermined)\n",
            S.ntracked, S.nimms, S.ncands, costed, S.ncands - costed);
  }

  search_tier1(&S);
  int best_t1_cost = -1, best_t1_uops = -1;
  for (int i = 0; i < S.nsols; i++) {
    if (S.sols[i].cost >= 0 && (best_t1_cost < 0 || S.sols[i].cost < best_t1_cost)) best_t1_cost = S.sols[i].cost;
    if (S.sols[i].uops > 0 && (best_t1_uops < 0 || S.sols[i].uops < best_t1_uops)) best_t1_uops = S.sols[i].uops;
  }
  /* Run Tier 2 if Tier 1 found too few solutions, OR if a 2-insn sequence could beat Tier 1's best cost/uops. */
  int need_t2 = S.nsols < S.limit ||
                (S.rank_mode == RANK_LATENCY && S.nsols > 0 && (best_t1_cost < 0 || best_t1_cost > 1)) ||
                (S.rank_mode == RANK_THROUGHPUT && S.nsols > 0 && (best_t1_uops < 0 || best_t1_uops > 2));
  if (need_t2 && S.max_len >= 2) search_tier2(&S);

  qsort(S.sols, (size_t)S.nsols, sizeof *S.sols,
        S.rank_mode == RANK_SIZE ? cmp_sol_size :
        (S.rank_mode == RANK_THROUGHPUT ? cmp_sol_throughput : cmp_sol_latency));

  if (S.stats) {
    fprintf(stderr, "synth: evals=%llu probes=%d smt=%llu cegis_cex=%llu sols=%d\n",
            (unsigned long long)S.stat_evals, S.probe.nprobes,
            (unsigned long long)S.stat_smt, (unsigned long long)S.stat_cegis, S.nsols);
  }

  int rc = S.nsols > 0 ? 0 : 1;
  if (S.nsols == 0) {
    fprintf(stderr, "synth: no sequence found (max=%d, candidates=%d)\n", S.max_len, S.ncands);
  } else if (S.emit_rule) {
    const Sol *best = &S.sols[0];
    if (best->cost >= 0) {
      if (best->uops > 1 || (best->cost == 0 && best->uops > 0))
        printf("@cost %d uops=%d\n", best->cost, best->uops);
      else
        printf("@cost %d\n", best->cost);
    }
    if (!S.no_prove) printf("@proven \"fiatm synth\"\n");
    printf("rule %s\n", S.emit_rule);
    for (int i = 0; i < best->len; i++) printf("  %s\n", S.cands[best->seq[i]].text);
    printf("end\n");
  } else {
    int show = S.nsols < S.limit ? S.nsols : S.limit;
    for (int i = 0; i < show; i++) {
      const Sol *sol = &S.sols[i];
      if (show > 1) {
        if (sol->cost >= 0)
          printf("; solution %d (%d insn, %d bytes, cost=%d, uops=%d%s)\n",
                 i + 1, sol->len, sol->bytes, sol->cost, sol->uops, S.no_prove ? "" : ", proven");
        else
          printf("; solution %d (%d insn, %d bytes, cost=undetermined%s)\n", i + 1, sol->len, sol->bytes, S.no_prove ? "" : ", proven");
      }
      for (int k = 0; k < sol->len; k++) printf("%s\n", S.cands[sol->seq[k]].text);
    }
  }

  probe_stop(&S.probe);
  for (int i = 0; i < S.ncands; i++) { free(S.cands[i].text); fm_body_free(S.cands[i].ir); fm_code_free(S.cands[i].code); }
  free(S.cands);
  for (int i = 0; i < S.nsols; i++) free(S.sols[i].joined);
  free(S.sols);
  for (int i = 0; i < S.ncpools; i++) { free(S.cpools[i].names); free(S.cpools[i].file); free(S.cpools[i].idx); }
  free(S.cpools); free(S.imms);
  for (int t = 0; t < S.ntests; t++) { free(S.inputs[t].mem.v); free(S.wants[t].mem.v); }
  fm_code_free(S.spec_code); fm_body_free(S.spec);
  free(libs_copy); free(owned_spec);
  return rc;
}
