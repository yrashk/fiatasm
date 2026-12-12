/* sim.c – a simulator built from rules and meanings alone (issue #108 steps 4 and 6, #122). Port of tools/sim.py.
 *
 * Runs a static Linux RV64, AArch64 or x86-64 ELF, chosen by its e_machine. Bytes decode by running the rules
 * backwards (dis.c), each decoded statement is found and bound by its meaning (means.c), and straight runs up to
 * the first statement that can change the pc or trap compile into one operation list (vm.c), cached by address.
 * There is no hand-written decoder or instruction semantics.
 *
 * Linux services: read, write, openat, close, exit, exit_group and anonymous mmap, served by the host.
 * Output never depends on host addresses or time; --stats reports time on stderr only. */
#define _POSIX_C_SOURCE 200809L
#include "sim.h"
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#define PAGE 4096u
#define STACK_TOP 0x3fffffff000ull
#define STACK_SIZE (8ull << 20)
#define MMAP_BASE 0x2000000000ull

/* ---------------------------------------------------------------- memory: pages exist only inside mapped ranges */

typedef struct { u64 page; uint8_t *d; } Pg;
typedef struct {
  Pg *t; size_t cap, n;
  u64 (*ranges)[2]; int nr, capr;
  u64 tlb_page; uint8_t *tlb;
} Mem;

static void *xcalloc(size_t n, size_t k) {
  void *p = calloc(n ? n : 1, k ? k : 1);
  if (!p) { fprintf(stderr, "sim: out of memory\n"); exit(2); }
  return p;
}

static size_t ph(u64 p) { return (size_t)((p * 0x9E3779B97F4A7C15ull) >> 20); }
static uint8_t *page_find(Mem *M, u64 p) {
  if (!M->cap) return NULL;
  size_t j = ph(p) & (M->cap - 1);
  while (M->t[j].d) { if (M->t[j].page == p) return M->t[j].d; j = (j + 1) & (M->cap - 1); }
  return NULL;
}
static uint8_t *page_new(Mem *M, u64 p) {
  if (2 * (M->n + 1) > M->cap) {
    size_t cap = M->cap ? 2 * M->cap : 1024;
    Pg *t = xcalloc(cap, sizeof *t);
    for (size_t i = 0; i < M->cap; i++) if (M->t[i].d) {
      size_t j = ph(M->t[i].page) & (cap - 1);
      while (t[j].d) j = (j + 1) & (cap - 1);
      t[j] = M->t[i];
    }
    free(M->t); M->t = t; M->cap = cap;
  }
  size_t j = ph(p) & (M->cap - 1);
  while (M->t[j].d) j = (j + 1) & (M->cap - 1);
  M->t[j].page = p; M->t[j].d = xcalloc(PAGE, 1); M->n++;
  return M->t[j].d;
}
static void mem_map(Mem *M, u64 lo, u64 hi) {
  if (M->nr == M->capr) { M->capr = M->capr ? 2 * M->capr : 8; M->ranges = realloc(M->ranges, sizeof *M->ranges * (size_t)M->capr); }
  M->ranges[M->nr][0] = lo; M->ranges[M->nr][1] = hi; M->nr++;
}
/* the page of address a, made on first touch inside a mapped range; NULL: unmapped */
static uint8_t *page(Mem *M, u64 a) {
  u64 p = a / PAGE;
  if (M->tlb && M->tlb_page == p) return M->tlb;
  uint8_t *d = page_find(M, p);
  if (!d) {
    u64 b = p * PAGE;
    for (int i = 0; i < M->nr; i++) {
      u64 lo = M->ranges[i][0], hi = M->ranges[i][1];
      if ((lo <= b && b < hi) || (lo < b + PAGE && b + PAGE <= hi)) { d = page_new(M, p); break; }
    }
    if (!d) return NULL;
  }
  M->tlb_page = p; M->tlb = d;
  return d;
}

static int ld(fm_mach *m, int n, u64 a, u64 *v) {
  Mem *M = m->mem;
  u64 o = a & (PAGE - 1);
  if (n >= 0 && n <= 8 && o + (u64)n <= PAGE) {
    uint8_t *d = page(M, a);
    if (!d) { snprintf(m->fault, sizeof m->fault, "access to unmapped %#llx", (unsigned long long)(a & ~(u64)(PAGE - 1))); return -1; }
    u64 r = 0;
    for (int k = n - 1; k >= 0; k--) r = (r << 8) | d[o + (u64)k];
    *v = r; return 0;
  }
  u64 r = 0;
  for (int k = 0; k < n; k++) {
    u64 b;
    if (ld(m, 1, a + (u64)k, &b)) return -1;
    if (k < 8) r |= b << (8 * k);
  }
  *v = r; return 0;
}
static int st(fm_mach *m, int n, u64 a, u64 v) {
  Mem *M = m->mem;
  u64 o = a & (PAGE - 1);
  if (n >= 0 && n <= 8 && o + (u64)n <= PAGE) {
    uint8_t *d = page(M, a);
    if (!d) { snprintf(m->fault, sizeof m->fault, "access to unmapped %#llx", (unsigned long long)(a & ~(u64)(PAGE - 1))); return -1; }
    for (int k = 0; k < n; k++) d[o + (u64)k] = (uint8_t)(v >> (8 * k));
    return 0;
  }
  for (int k = 0; k < n; k++) if (st(m, 1, a + (u64)k, k < 8 ? v >> (8 * k) : 0)) return -1;
  return 0;
}
static int mem_write(fm_mach *m, u64 a, const uint8_t *data, size_t n) {
  for (size_t k = 0; k < n; k++) if (st(m, 1, a + k, data[k])) return -1;
  return 0;
}
static int mem_read(fm_mach *m, u64 a, uint8_t *out, size_t n) {
  for (size_t k = 0; k < n; k++) { u64 b; if (ld(m, 1, a + k, &b)) return -1; out[k] = (uint8_t)b; }
  return 0;
}

/* ---------------------------------------------------------------- ABIs */

typedef struct { u64 x86, gen; } Nr;
typedef struct {
  int machine; const char *lib, *trap;
  int nr, args[6]; int sp; const char *sp_scalar; int ret;
  int has_undef; u64 undef;
  const char *reset_name; u64 reset_value;
  const Nr *nrs; int nnrs;
} Abi;

static const Nr X64_NRS[] = {{0, 63}, {1, 64}, {257, 56}, {3, 57}, {60, 93}, {231, 94}, {9, 222}};
/* Per machine: lib, the trap a system call raises, its number register, argument registers, and where sp lives.
 * RV64 and AArch64 use the generic Linux numbers; x86-64 maps its own to them, and its result goes to rax. */
static const Abi ABIS[] = {
  {243, "rv64.fi", "ecall", 17, {10, 11, 12, 13, 14, 15}, 2, NULL, 10, 0, 0, NULL, 0, NULL, 0},
  {183, "a64.fi", "svc", 8, {0, 1, 2, 3, 4, 5}, -1, "sp", 0, 0, 0, NULL, 0, NULL, 0},
  {62, "x64.fi", "syscall", 0, {7, 6, 2, 10, 8, 9}, 4, NULL, 0, 1, 0, "mxcsr", 0x1F80, X64_NRS, 7},
};

/* ---------------------------------------------------------------- the simulator */

typedef struct { u64 pc; fm_code *code; } Blk;
struct fm_sim {
  Abi abi; fm_lib *L; fm_dis *dis; fm_mach *m; Mem mem;
  Blk *blocks; size_t bcap, nblocks;
  u64 pc, steps, brk;
  int exit_code, exited;
  int reg;                      /* the index of file "reg" */
};

static int machine_of(const char *path) {
  FILE *f = fopen(path, "rb");
  if (!f) { fprintf(stderr, "%s: cannot open\n", path); return -1; }
  uint8_t h[20]; size_t n = fread(h, 1, 20, f); fclose(f);
  if (n < 20 || memcmp(h, "\x7f" "ELF", 4) || h[4] != 2) { fprintf(stderr, "%s: not an ELF64 file\n", path); return -1; }
  return h[18] | h[19] << 8;
}

static fm_code *block(fm_sim *S, u64 pc) {
  fm_stmt run[64]; int n = 0;
  u64 at = pc;
  for (;;) {
    uint8_t code[16]; size_t have = 0;
    for (; have < 16; have++) { u64 b; if (ld(S->m, 1, at + have, &b)) break; code[have] = (uint8_t)b; }
    if (!have) { snprintf(S->m->fault, sizeof S->m->fault, "access to unmapped %#llx", (unsigned long long)(at & ~(u64)(PAGE - 1))); return NULL; }
    char text[512]; int size = 0, pref = 0;
    if (!fm_dis_one(S->dis, code, have, at, 0, text, sizeof text, &size, &pref)) {
      char hex[9]; for (int i = 0; i < 4 && (size_t)i < have; i++) sprintf(hex + 2 * i, "%02x", code[i]);
      snprintf(S->m->fault, sizeof S->m->fault, "cannot decode %s at %#llx", hex, (unsigned long long)at); return NULL;
    }
    fm_found *f = calloc(1, sizeof *f);
    fm_meaning *me = fm_find(S->L, text, 0, f);
    if (!me) { snprintf(S->m->fault, sizeof S->m->fault, "no meaning for '%s' at %#llx", text, (unsigned long long)at); return NULL; }
    fm_label lab = {"$", at};
    fm_body *ir = fm_bind(S->L, me, f, &lab, 1);
    if (!ir) { snprintf(S->m->fault, sizeof S->m->fault, "%s", fm_error()); return NULL; }
    run[n].at = at; run[n].size = size; run[n].text = strdup(text); run[n].ir = ir;
    n++;
    at += (u64)size;
    if (fm_body_jumps(ir) || n >= 64) break;
  }
  fm_code *c = fm_compile(S->m, run, n, 1);
  if (!c) snprintf(S->m->fault, sizeof S->m->fault, "cannot compile the block at %#llx", (unsigned long long)pc);
  return c;
}

static size_t bh(u64 pc) { return (size_t)((pc * 0x9E3779B97F4A7C15ull) >> 17); }
static fm_code *get_block(fm_sim *S, u64 pc) {
  if (S->bcap) {
    size_t j = bh(pc) & (S->bcap - 1);
    while (S->blocks[j].code) { if (S->blocks[j].pc == pc) return S->blocks[j].code; j = (j + 1) & (S->bcap - 1); }
  }
  fm_code *c = block(S, pc);
  if (!c) return NULL;
  if (2 * (S->nblocks + 1) > S->bcap) {
    size_t cap = S->bcap ? 2 * S->bcap : 4096;
    Blk *t = xcalloc(cap, sizeof *t);
    for (size_t i = 0; i < S->bcap; i++) if (S->blocks[i].code) {
      size_t j = bh(S->blocks[i].pc) & (cap - 1);
      while (t[j].code) j = (j + 1) & (cap - 1);
      t[j] = S->blocks[i];
    }
    free(S->blocks); S->blocks = t; S->bcap = cap;
  }
  size_t j = bh(pc) & (S->bcap - 1);
  while (S->blocks[j].code) j = (j + 1) & (S->bcap - 1);
  S->blocks[j].pc = pc; S->blocks[j].code = c; S->nblocks++;
  return c;
}

static u64 *sp_cell(fm_sim *S) {
  if (S->abi.sp >= 0) return &S->m->R[S->reg][S->abi.sp];
  return &S->m->S[fm_lib_scalar_index(S->L, S->abi.sp_scalar)];
}

static int load_elf(fm_sim *S, const char *path, int argc, char **argv) {
  FILE *f = fopen(path, "rb");
  if (!f) { fprintf(stderr, "%s: cannot open\n", path); return -1; }
  fseek(f, 0, SEEK_END); long sz = ftell(f); fseek(f, 0, SEEK_SET);
  uint8_t *img = malloc((size_t)sz + 1);
  if (fread(img, 1, (size_t)sz, f) != (size_t)sz) { fclose(f); return -1; }
  fclose(f);
  u64 entry, phoff; uint16_t phentsize, phnum;
  memcpy(&entry, img + 24, 8); memcpy(&phoff, img + 32, 8);
  memcpy(&phentsize, img + 54, 2); memcpy(&phnum, img + 56, 2);
  for (int k = 0; k < phnum; k++) {
    const uint8_t *p = img + phoff + (u64)k * phentsize;
    uint32_t type; u64 off, vaddr, filesz, memsz;
    memcpy(&type, p, 4); memcpy(&off, p + 8, 8); memcpy(&vaddr, p + 16, 8); memcpy(&filesz, p + 32, 8); memcpy(&memsz, p + 40, 8);
    if (type != 1) continue;
    mem_map(&S->mem, vaddr, vaddr + memsz);
    if (mem_write(S->m, vaddr, img + off, (size_t)filesz)) return -1;
  }
  free(img);
  mem_map(&S->mem, STACK_TOP - STACK_SIZE, STACK_TOP);
  /* the initial stack: argc, argv[], 0, envp[] (none), 0, auxv AT_NULL */
  u64 sp = STACK_TOP - PAGE;
  u64 *strs = xcalloc((size_t)argc + 1, sizeof *strs);
  for (int i = 0; i < argc; i++) {
    size_t n = strlen(argv[i]) + 1;
    sp -= n;
    if (mem_write(S->m, sp, (const uint8_t *)argv[i], n)) return -1;
    strs[i] = sp;
  }
  int nw = argc + 5;
  sp = (sp - 8 * (u64)nw) & ~(u64)15;
  if (st(S->m, 8, sp, (u64)argc)) return -1;
  for (int i = 0; i < argc; i++) if (st(S->m, 8, sp + 8 * (u64)(i + 1), strs[i])) return -1;
  for (int i = argc + 1; i < nw; i++) if (st(S->m, 8, sp + 8 * (u64)i, 0)) return -1;
  free(strs);
  *sp_cell(S) = sp;
  S->pc = entry;
  return 0;
}

fm_sim *fm_sim_new(const char *elf, const char *lib, int undef_given, int undef_stop, u64 undef_val) {
  int mach = machine_of(elf);
  if (mach < 0) return NULL;
  const Abi *A = NULL;
  for (size_t i = 0; i < sizeof ABIS / sizeof *ABIS; i++) if (ABIS[i].machine == mach) A = &ABIS[i];
  if (!A) { fprintf(stderr, "%s: machine %d has no ABI here (known: [62, 183, 243])\n", elf, mach); return NULL; }
  fm_sim *S = xcalloc(1, sizeof *S);
  S->abi = *A;
  char path[4096];
  if (lib) snprintf(path, sizeof path, "%s", lib);
  else snprintf(path, sizeof path, "%s/lib/%s", FM_ROOT, A->lib);
  const char *paths[1] = {path};
  S->L = fm_lib_new(paths, 1, NULL, 0);
  if (!S->L) { fprintf(stderr, "sim: %s\n", fm_error()); return NULL; }
  S->dis = fm_dis_new(path, NULL);
  if (!S->dis) return NULL;
  S->m = fm_mach_new(S->L);
  S->m->mem = &S->mem; S->m->load = ld; S->m->store = st;
  S->m->undef_stop = !A->has_undef; S->m->undef_val = A->undef;
  if (undef_given) { S->m->undef_stop = undef_stop; S->m->undef_val = undef_val; }
  if (A->reset_name) S->m->S[fm_lib_scalar_index(S->L, A->reset_name)] = A->reset_value;
  S->reg = fm_lib_file_index(S->L, "reg");
  S->brk = MMAP_BASE;
  return S;
}

static int syscall_(fm_sim *S) {
  u64 *a = S->m->R[S->reg];
  const int *A = S->abi.args;
  u64 raw = a[S->abi.nr], x0 = a[A[0]], x1 = a[A[1]], x2 = a[A[2]];
  i64 n = (i64)raw;
  if (S->abi.nrs) {
    n = -1;
    for (int i = 0; i < S->abi.nnrs; i++) if (S->abi.nrs[i].x86 == raw) n = (i64)S->abi.nrs[i].gen;
  }
  i64 r;
  if (n == 63) {                         /* read(fd, buf, len) */
    uint8_t *buf = malloc(x2 ? x2 : 1);
    ssize_t got = read((int)x0, buf, x2);
    if (got < 0) { snprintf(S->m->fault, sizeof S->m->fault, "read: %s", strerror(errno)); free(buf); return -1; }
    if (mem_write(S->m, x1, buf, (size_t)got)) { free(buf); return -1; }
    free(buf); r = got;
  } else if (n == 64) {                  /* write(fd, buf, len) */
    uint8_t *buf = malloc(x2 ? x2 : 1);
    if (mem_read(S->m, x1, buf, x2)) { free(buf); return -1; }
    ssize_t put = write((int)x0, buf, x2);
    free(buf);
    if (put < 0) { snprintf(S->m->fault, sizeof S->m->fault, "write: %s", strerror(errno)); return -1; }
    r = put;
  } else if (n == 56) {                  /* openat(dirfd, path, flags, mode) */
    char p[4096]; size_t k = 0;
    for (;; k++) { u64 b; if (k + 1 >= sizeof p) break; if (ld(S->m, 1, x1 + k, &b)) return -1; p[k] = (char)b; if (!b) break; }
    p[k] = 0;
    /* Linux flag numbers are the host's on Linux hosts */
    int fd = (i64)x0 == -100 ? open(p, (int)x2, (int)a[A[3]]) : openat((int)x0, p, (int)x2, (int)a[A[3]]);
    r = fd < 0 ? -errno : fd;
  } else if (n == 57) {                  /* close(fd) */
    r = close((int)x0) < 0 ? -errno : 0;
  } else if (n == 93 || n == 94) {       /* exit, exit_group */
    S->exit_code = (int)(x0 & 255); S->exited = 1;
    return 0;
  } else if (n == 222) {                 /* mmap(0, len, prot, flags, -1, 0): anonymous only */
    if (a[A[4]] != ~(u64)0) { snprintf(S->m->fault, sizeof S->m->fault, "mmap of a file"); return -1; }
    u64 size = (x1 + PAGE - 1) & ~(u64)(PAGE - 1);
    r = (i64)S->brk;
    mem_map(&S->mem, S->brk, S->brk + size);
    S->brk += size + PAGE;
  } else {
    snprintf(S->m->fault, sizeof S->m->fault, "syscall %llu", (unsigned long long)raw);
    return -1;
  }
  a[S->abi.ret] = (u64)r;
  return 0;
}

int fm_sim_run(fm_sim *S, int argc, char **argv) {
  if (load_elf(S, argv[0], argc, argv)) return -1;
  u64 pc = S->pc;
  while (!S->exited) {
    fm_code *c = get_block(S, pc);
    if (!c) return -1;
    u64 npc; const char *trap; int steps;
    if (fm_exec(S->m, c, &npc, &trap, &steps)) return -1;
    S->steps += (u64)steps;
    if (trap && !strcmp(trap, S->abi.trap)) { if (syscall_(S)) return -1; }
    else if (trap) { snprintf(S->m->fault, sizeof S->m->fault, "trap %s in the block at %#llx", trap, (unsigned long long)pc); return -1; }
    pc = S->pc = npc;
  }
  return 0;
}

const char *fm_sim_fault(fm_sim *S) { return S->m->fault; }
u64 fm_sim_steps(fm_sim *S) { return S->steps; }
size_t fm_sim_blocks(fm_sim *S) { return S->nblocks; }
int fm_sim_exit(fm_sim *S) { return S->exit_code; }

int fm_sim_main(int argc, char **argv) {
  const char *lib = NULL; int stats = 0, undef_given = 0, undef_stop = 0; u64 undef_val = 0;
  int i = 0;
  for (; i < argc; i++) {
    if (!strcmp(argv[i], "--lib") && i + 1 < argc) lib = argv[++i];
    else if (!strcmp(argv[i], "--stats")) stats = 1;
    else if (!strcmp(argv[i], "--undef") && i + 1 < argc) {
      undef_given = 1; i++;
      if (!strcmp(argv[i], "stop")) undef_stop = 1;
      else undef_val = (u64)strtoll(argv[i], NULL, 0);
    } else if (argv[i][0] == '-' && argv[i][1] == '-') { fprintf(stderr, "sim: unknown option %s\n", argv[i]); return 2; }
    else break;
  }
  if (i >= argc) {
    fprintf(stderr, "usage: fiatm sim [--lib FILE] [--stats] [--undef V|stop] ELF [ARG ...]\n");
    return 2;
  }
  struct timespec t0, t1; clock_gettime(CLOCK_MONOTONIC, &t0);
  fm_sim *S = fm_sim_new(argv[i], lib, undef_given, undef_stop, undef_val);
  if (!S) return 2;
  struct timespec t2; clock_gettime(CLOCK_MONOTONIC, &t2);
  if (fm_sim_run(S, argc - i, argv + i)) {
    fprintf(stderr, "sim: %s (after %llu statements)\n", S->m->fault, (unsigned long long)S->steps);
    return 125;
  }
  if (stats) {
    clock_gettime(CLOCK_MONOTONIC, &t1);
    double dt = (double)(t1.tv_sec - t0.tv_sec) + (double)(t1.tv_nsec - t0.tv_nsec) / 1e9;
    double ds = (double)(t2.tv_sec - t0.tv_sec) + (double)(t2.tv_nsec - t0.tv_nsec) / 1e9;
    fprintf(stderr, "sim: %llu statements in %.1fs (%.2f M/s), %zu blocks; learning the decoder %.1fs\n",
            (unsigned long long)S->steps, dt - ds, (double)S->steps / (dt - ds) / 1e6, S->nblocks, ds);
  }
  return S->exit_code;
}
