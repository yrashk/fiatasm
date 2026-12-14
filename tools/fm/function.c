/* Integer leaf lowering. All homes survive every edge. ABI glue, branches,
 * comparisons and exceptional cases follow lib/{x64,a64,rv64}.fi.
 * The ALU rows are selected by fiatm synth before distribution. */
#include "function.h"
typedef struct {
  uint32_t base;
  unsigned char width, dst, lhs, rhs, extension;
} Pattern;
static const Pattern patterns[3][6] = {
#include "function_patterns.h"
};
typedef unsigned char Byte;
typedef struct {
  Byte *p;
  enum MTarget t;
  int frame;
  int regs[M_VARS + 1];
} Emit;
static void byte(Emit *e, unsigned v) { *e->p++ = (Byte)v; }
static void word(Emit *e, uint32_t v) {
  for (int j = 0; j < 4; j++, v >>= 8)
    byte(e, v);
}
static void rr(Emit *e, unsigned op, int d, int s) {
  byte(e, 0x48 | (s >> 3) << 2 | (d >> 3));
  byte(e, op);
  byte(e, 0xc0 | (s & 7) << 3 | (d & 7));
}
static void mov(Emit *e, int d, int s) {
  if (d == s)
    return;
  if (e->t == MX)
    rr(e, 0x89, d, s);
  else if (e->t == MA)
    word(e, 0xaa0003e0u | (s << 16) | d);
  else
    word(e, 0x13 | (d << 7) | (s << 15));
}
static int home(Emit *e, int i) { return e->regs[i]; }
/* Fixed homes across control-flow edges. For straight-line functions reuse
 * dying inputs. The emitter reads both operands before committing a result. */
static void allocate(Emit *e, const MProgram *f) {
  static const int bank[3][13] = {{7, 6, 11, 1, 8, 9},
                                  {0, 1, 2, 3, 4, 5, 6, 7, 11, 12, 13, 14, 15},
                                  {10, 11, 12, 13, 14, 15, 16, 17, 7, 28, 29, 30, 31}};
  int cap = e->t == MX ? 6 : 13;
  e->regs[M_VARS] = e->t == MX ? 0 : e->t == MA ? 8 : 5;
  for (int i = 0; i < f->slots; i++)
    e->regs[i] = i < cap ? bank[e->t][i] : -1;
  int spills = f->slots > cap ? f->slots - cap : 0;
  if (spills) {
    int last[M_VARS + 1] = {0}, until[13] = {0};
    for (int j = 0; j < f->len; j++) {
      const MInsn *i = &f->code[j];
      if (i->op == M_JZ || i->op == M_JMP)
        goto finish;
      if (i->op != M_RET)
        last[i->dst] = j;
      if (i->a.id >= 0)
        last[i->a.id] = j;
      if (i->op < M_COPY && i->b.id >= 0)
        last[i->b.id] = j;
    }
    for (int i = 0; i < f->argc; i++)
      until[i] = last[i];
    int next = f->argc;
    spills = 0;
    for (int j = 0; j < f->len && next < f->slots; j++) {
      const MInsn *i = &f->code[j];
      if (i->op >= M_JZ || i->dst != next)
        continue;
      int k = 0;
      while (k < cap && until[k] > j)
        k++;
      if (k == cap) {
        e->regs[next] = -1;
        spills = 1;
      } else {
        e->regs[next] = bank[e->t][k];
        until[k] = last[next];
      }
      next++;
    }
  }
finish:
  /* Stack slots use lexical indices so spilled homes are stable at joins. */
  e->frame = spills ? ((f->slots - 6) * 8 + 15) & ~15 : 0;
}
static void adjust(Emit *e, int enter) {
  int n = e->frame;
  if (!n)
    return;
  if (e->t == MX) {
    byte(e, 0x48);
    byte(e, 0x81);
    byte(e, enter ? 0xec : 0xc4);
    word(e, n);
  } else if (e->t == MA)
    word(e, (enter ? 0xd10003ffu : 0x910003ffu) | (n << 10));
  else
    word(e, ((uint32_t)(enter ? -n : n) << 20) | 0x10113);
}
static void stack(Emit *e, int id, int r, int store) {
  int off = (id - 6) * 8;
  if (e->t == MX) {
    byte(e, 0x48 | ((r >> 3) << 2));
    byte(e, store ? 0x89 : 0x8b);
    byte(e, 0x84 | ((r & 7) << 3));
    byte(e, 0x24);
    word(e, off);
  } else if (e->t == MA)
    word(e, (store ? 0xf90003e0u : 0xf94003e0u) | (off << 7) | r);
  else if (store)
    word(e, 0x13023 | ((off >> 5) << 25) | (r << 20) | ((off & 31) << 7));
  else
    word(e, 0x13003 | (r << 7) | (off << 20));
}
static void literal(Emit *e, int r, uint64_t n) {
  if (e->t == MX) {
    byte(e, 0x48 | (r >> 3));
    byte(e, 0xb8 + (r & 7));
    word(e, (uint32_t)n);
    word(e, (uint32_t)(n >> 32));
  } else if (e->t == MA) {
    for (int k = 0; k < 4; k++, n >>= 16)
      if (!k || (n & 65535))
        word(e, (k ? 0xf2800000u : 0xd2800000u) | (k << 21) | ((n & 65535) << 5) | r);
  } else {
    /* Signed low digit. The unsigned carry wraps modulo 2^64. */
    unsigned lo = n & 4095;
    int more = n > 2047 && n < UINT64_MAX - 2047;
    if (more) {
      literal(e, r, (n + 2048) >> 12);
      word(e, 0xc01013 | (r << 15) | (r << 7));
    }
    if (lo || !more)
      word(e, 0x13 | (lo << 20) | ((more ? r : 0) << 15) | (r << 7));
  }
}
static int source(Emit *e, MValue v, int tmp) {
  if (v.id < 0) {
    literal(e, tmp, v.n);
    return tmp;
  }
  int r = home(e, v.id);
  if (r >= 0)
    return r;
  stack(e, v.id, tmp, 0);
  return tmp;
}
/* Unsigned div/rem are total. On zero, quotient = UINT64_MAX, remainder = dividend. */
static void divide(Emit *e, int d, int a, int b, int rem) {
  if (e->t == MR) {
    word(e, (rem ? 0x02007033 : 0x02005033) | (d << 7) | (a << 15) | (b << 20));
    return;
  }
  if (e->t == MA) {
    word(e, 0x9ac0080a | (a << 5) | (b << 16)); /* udiv x10,a,b */
    if (rem)
      word(e, 0x9b008140 | (b << 16) | (a << 10) | d);
    else {
      word(e, 0xf100001fu | (b << 5));
      word(e, 0xda9f1140u | d);
    } /* cmp b,0; csinv d,x10,xzr,ne */
    return;
  }
  rr(e, 0x85, b, b);
  byte(e, 0x75);
  byte(e, rem ? 2 : 9);
  if (!rem) {
    byte(e, 0x48);
    byte(e, 0xc7);
    byte(e, 0xc0);
    word(e, ~0u);
  }
  byte(e, 0xeb);
  byte(e, rem ? 8 : 5);
  byte(e, 0x31);
  byte(e, 0xd2);
  byte(e, 0x48 | (b >> 3));
  byte(e, 0xf7);
  byte(e, 0xf0 | (b & 7));
  if (rem)
    mov(e, 0, 2);
}
static void compare(Emit *e, int op, int d, int a, int b) {
  if (e->t == MX) {
    static const int cc[] = {4, 5, 2, 6, 7, 3};
    rr(e, 0x39, a, b);
    byte(e, 15);
    byte(e, 0x90 + cc[op - M_EQ]);
    byte(e, 0xc0);
    byte(e, 15);
    byte(e, 0xb6);
    byte(e, 0xc0);
    return;
  }
  if (e->t == MA) {
    static const int cc[] = {0, 1, 3, 9, 8, 2};
    word(e, 0xeb00001fu | (a << 5) | (b << 16));
    word(e, 0x9a9f07e0u | ((cc[op - M_EQ] ^ 1) << 12) | d);
    return;
  }
  if (op == M_EQ || op == M_NE) {
    word(e, 0x4033 | (a << 15) | (b << 20) | (d << 7));
    word(e, (op == M_EQ ? 0x103013 | (d << 15) : 0x3033 | (d << 20)) | (d << 7));
  } else {
    if (op == M_GT || op == M_LE) {
      int t = a;
      a = b;
      b = t;
    }
    word(e, 0x3033 | (a << 15) | (b << 20) | (d << 7));
    if (op == M_GE || op == M_LE)
      word(e, 0x104013 | (d << 15) | (d << 7));
  }
}
static void shift(Emit *e, int d, int a, int left, uint64_t k) {
  if (k >= 64) {
    literal(e, d, 0);
    return;
  }
  if (e->t == MX) {
    byte(e, 0x48);
    byte(e, 0xc1);
    byte(e, left ? 0xe0 : 0xe8);
    byte(e, k);
  } else if (e->t == MA)
    word(e,
         0xd3400000u | ((left ? (64 - k) % 64 : k) << 16) | ((left ? 63 - k : 63) << 10) | (a << 5) | d);
  else
    word(e, (left ? 0x1013 : 0x5013) | (k << 20) | (a << 15) | (d << 7));
}
static void expression(Emit *e, const MInsn *i) {
  int tmp = home(e, M_VARS), dst = home(e, i->dst), d = e->t == MX || dst < 0 ? tmp : dst;
  int a = source(e, i->a, tmp), op = i->op;
  if (op == M_COPY)
    d = a;
  else {
    if (e->t == MX) {
      mov(e, d, a);
      a = d;
    }
    if (op == M_SHL || op == M_SHR)
      shift(e, d, a, op == M_SHL, i->b.n);
    else {
      int b = source(e, i->b, e->t == MX ? 10 : e->t == MA ? 9 : 6);
      if (op <= M_XOR) {
        const Pattern *p = &patterns[e->t][op];
        uint32_t bits = p->base;
        if (e->t == MX) {
          bits |= ((uint32_t)(b & 7) << p->rhs) | ((uint32_t)(b >> 3) << p->extension);
          for (int j = 0; j < p->width; j++, bits >>= 8)
            byte(e, bits);
        } else {
          word(e, bits | ((uint32_t)d << p->dst) | ((uint32_t)a << p->lhs) | ((uint32_t)b << p->rhs));
        }
      } else if (op == M_DIV || op == M_REM)
        divide(e, d, a, b, op == M_REM);
      else
        compare(e, op, d, a, b);
    }
  }
  if (dst < 0)
    stack(e, i->dst, d, 1);
  else
    mov(e, dst, d);
}
size_t fm_emit_function(const MProgram *f, enum MTarget target, Byte *out, FILE *trace) {
  Emit e;
  e.p = out;
  e.t = target;
  allocate(&e, f);
  int offset[M_CODE], patch[M_CODE], jump[M_CODE], nj = 0;
  if (trace) {
    fprintf(trace, "%s args %d frame %d bytes\n", f->name, f->argc, e.frame);
    for (int v = 0; v < f->slots; v++) {
      int r = home(&e, v);
      if (r < 0)
        fprintf(trace, "v%d stack +%d\n", v, (v - 6) * 8);
      else
        fprintf(trace, "v%d register %d\n", v, r);
    }
  }
  adjust(&e, 1);
  if (target == MX && f->argc >= 3)
    mov(&e, 11, 2); /* reserve rdx for div */
  for (int j = 0; j < f->len; j++) {
    const MInsn *i = f->code + j;
    offset[j] = (int)(e.p - out);
    if (trace) {
      static const char *const op[] = {"+",  "-",  "*", "&",  "|", "^",  "/",    "%",  "<<",   ">>",
                                       "==", "!=", "<", "<=", ">", ">=", "copy", "jz", "jump", "return"};
      fprintf(trace, "%04x line %d record %d %s", (unsigned)offset[j], i->line, j, op[i->op]);
      if (i->op != M_RET)
        fprintf(trace, " -> %s%d", i->op >= M_JZ ? "record " : "v", i->dst);
      fputc('\n', trace);
    }
    if (i->op == M_NE && i->dst == M_VARS && i->b.id < 0 && !i->b.n && f->code[j + 1].op == M_JZ)
      continue;
    if (i->op == M_RET) {
      int r = source(&e, i->a, home(&e, M_VARS));
      mov(&e, target == MR ? 10 : 0, r);
      adjust(&e, 0);
      if (target == MX)
        byte(&e, 0xc3);
      else
        word(&e, target == MA ? 0xd65f03c0u : 0x8067);
    } else if (i->op == M_JZ || i->op == M_JMP) {
      if (i->op == M_JZ) {
        MValue test = i->a;
        if (test.id == M_VARS && f->code[j - 1].op == M_NE && f->code[j - 1].b.id < 0 &&
            !f->code[j - 1].b.n)
          test = f->code[j - 1].a;
        int r = source(&e, test, home(&e, M_VARS));
        if (target == MX) {
          rr(&e, 0x85, r, r);
          byte(&e, 15);
          byte(&e, 0x84);
        } else if (target == MA)
          word(&e, 0xb5000040u | r);
        else
          word(&e, 0x1463 | (r << 15)); /* bne r,zero,+8 */
      } else if (target == MX)
        byte(&e, 0xe9);
      jump[nj] = j;
      patch[nj++] = (int)(e.p - out);
      word(&e, 0);
    } else
      expression(&e, i);
  }
  size_t size = (size_t)(e.p - out);
  for (int k = 0; k < nj; k++) {
    uint32_t d = (uint32_t)(offset[f->code[jump[k]].dst] - patch[k]);
    e.p = out + patch[k];
    if (target == MX)
      word(&e, d - 4);
    else if (target == MA)
      word(&e, 0x14000000 | ((d >> 2) & 0x3ffffff));
    else
      word(&e, 0x6f | ((d & 0x100000) << 11) | ((d & 0x7fe) << 20) | ((d & 0x800) << 9) | (d & 0xff000));
  }
  return size;
}
int fm_function_main(int argc, char **argv) {
  int trace = 0;
  const char *path = NULL;
  if (argc < 2)
    goto usage;
  enum MTarget target;
  if (!strcmp(argv[0], "x64"))
    target = MX;
  else if (!strcmp(argv[0], "a64"))
    target = MA;
  else if (!strcmp(argv[0], "rv64") || !strcmp(argv[0], "rv64im"))
    target = MR;
  else
    goto usage;
  for (int i = 2; i < argc; i++) {
    if (!strcmp(argv[i], "--trace"))
      trace = 1;
    else if (!strcmp(argv[i], "-o") && i + 1 < argc && !path)
      path = argv[++i];
    else
      goto usage;
  }
  char *src = m_read(argv[1]);
  if (!src) {
    fprintf(stderr, "fiatm: cannot read %s as a meaning program\n", argv[1]);
    return 1;
  }
  MProgram f;
  int err = m_parse(src, &f);
  free(src);
  if (err) {
    fprintf(stderr, "%s:%d: invalid meaning statement, scope or program limit\n", argv[1], err);
    return 1;
  }
  Byte out[M_BYTES];
  size_t n = fm_emit_function(&f, target, out, trace ? stderr : NULL);
  if (!path) {
    for (size_t j = 0; j < n; j++)
      printf("%02x", out[j]);
    puts("");
    return fflush(stdout) != 0;
  }
  FILE *fp = fopen(path, "wb");
  if (!fp) {
    perror(path);
    return 1;
  }
  int bad = fwrite(out, 1, n, fp) != n;
  if (fclose(fp) || bad) {
    fprintf(stderr, "fiatm: write failed for %s\n", path);
    return 1;
  }
  return 0;
usage:
  fprintf(stderr, "usage: fiatm synth --target x64|a64|rv64im FILE [--trace] [-o RAW]\n");
  return 2;
}
