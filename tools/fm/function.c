/* Integer function lowering. All homes survive every edge. ABI glue, branches,
 * comparisons and exceptional cases follow lib/{x64,a64,rv64}.fi.
 * The ALU rows are selected by fiatm synth before distribution. */
#include "function.h"
#include "register_forms.h"
typedef struct {
  uint32_t base;
  unsigned char width, dst, lhs, rhs, extension;
} Pattern;
static const Pattern patterns[3][6] = {
#include "function_patterns.h"
};
/* An action can interpolate the word or use a sparse table. In both
 * cases mask lists exactly the constants checked by the generator. */
typedef struct {
  uint64_t mask;
  uint32_t first, step;
  const uint32_t *sparse;
  uint32_t low, high; /* x64 tied-register bit contributions */
} Immediate;
typedef struct {
  unsigned char condition, swap;
} Edge;
#include "function_folds.h"
typedef unsigned char Byte;
typedef struct {
  Byte *p, *base;
  enum MTarget t;
  int frame, nsaved, buffer;
  int regs[M_VARS + 1];
  const MInsn *end;
  unsigned free_regs, cached;
  uint64_t constants[12];
  int nhot;
  uint64_t hot[4];
  int hotreg[4];
} Emit;
static void byte(Emit *e, unsigned v) { *e->p++ = (Byte)v; }
static inline void word(Emit *e, uint32_t v) {
  Byte *out = e->p;
  out[0] = (Byte)v;
  out[1] = (Byte)(v >> 8);
  out[2] = (Byte)(v >> 16);
  out[3] = (Byte)(v >> 24);
  e->p = out + 4;
}
static inline void rr(Emit *e, unsigned op, int d, int s) {
  Byte *p = e->p;
  p[0] = 0x48 | (s >> 3) << 2 | (d >> 3);
  p[1] = op;
  p[2] = 0xc0 | (s & 7) << 3 | (d & 7);
  e->p = p + 3;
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
  static const int bank[3][13] = {{7, 6, 11, 1, 8, 9, 10},
                                  {0, 1, 2, 3, 4, 5, 6, 7, 11, 12, 13, 14, 15},
                                  {10, 11, 12, 13, 14, 15, 16, 17, 7, 28, 29, 30, 31}};
  int cap = e->t == MX ? 6 : 13;
  e->regs[M_VARS] = e->t == MX ? 0 : e->t == MA ? 8 : 5;
  memcpy(e->regs, bank[e->t], (size_t)cap * sizeof(int));
  for (int i = cap; i < f->slots; i++)
    e->regs[i] = -1;
  int spills = f->slots > cap ? f->slots - cap : 0;
  if (f->straight && !f->buffer && (spills || (e->t == MX && f->slots > f->argc))) {
    /* With no literal RHS and no spills, r10 is never needed by source().
     * If the enlarged bank overflows, retry with the scratch reserved. */
    int borrow = e->t == MX && spills && !f->literal_rhs;
    const Byte *last = f->last;
    int until[13];
  retry:
    for (int k = 0; k < 13; k++)
      until[k] = 0;
    for (int i = 0; i < f->argc; i++)
      until[i] = last[i];
    int next = f->argc;
    spills = 0;
    for (int j = 0; j < f->len && next < f->slots; j++) {
      const MInsn *i = &f->code[j];
      if (i->op >= M_JZ || i->dst != next)
        continue;
      /* Coalesce a single-use producer with the implicit accumulator.
       * Require the next read on the left, never across an intervening
       * instruction, definition, or a competing read on the right. */
      if (e->t == MX && last[next] == j + 1 && j + 1 < f->len && i[1].a.id == next &&
          (i[1].op >= M_COPY || i[1].b.id != next)) {
        e->regs[next++] = 0;
        continue;
      }
      int k = 0;
      while (k < cap + borrow && until[k] > j)
        k++;
      if (k == cap + borrow && borrow) {
        borrow = 0;
        goto retry;
      }
      if (k == cap + borrow) {
        e->regs[next] = -1;
        spills = 1;
      } else {
        e->regs[next] = bank[e->t][k];
        until[k] = last[next];
      }
      next++;
    }
  }
  /* Stack slots use lexical indices so spilled homes are stable at joins. */
  e->frame = spills ? ((f->slots - 6) * 8 + 15) & ~15 : 0;
}
static void adjust(Emit *e, int enter) {
  int n = e->frame;
  if (!n)
    return;
  if (e->t == MX) {
    byte(e, 0x48);
    byte(e, n < 128 ? 0x83 : 0x81);
    byte(e, enter ? 0xec : 0xc4);
    if (n < 128)
      byte(e, n);
    else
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
    byte(e, (off < 128 ? 0x44 : 0x84) | ((r & 7) << 3));
    byte(e, 0x24);
    if (off < 128)
      byte(e, off);
    else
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
static void divide(Emit *e, int d, int a, int b, int rem, int nonzero) {
  if (e->t == MR) {
    word(e, (rem ? 0x02007033 : 0x02005033) | (d << 7) | (a << 15) | (b << 20));
    return;
  }
  if (e->t == MA) {
    if (nonzero && !rem) {
      word(e, 0x9ac00800u | (a << 5) | (b << 16) | d);
      return;
    }
    word(e, 0x9ac0080a | (a << 5) | (b << 16)); /* udiv x10,a,b */
    if (rem)
      word(e, 0x9b008140 | (b << 16) | (a << 10) | d);
    else {
      word(e, 0xf100001fu | (b << 5));
      word(e, 0xda9f1140u | d);
    } /* cmp b,0; csinv d,x10,xzr,ne */
    return;
  }
  if (!nonzero) {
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
  }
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
    byte(e, 0x48 | (d >> 3));
    byte(e, 0xc1);
    byte(e, (left ? 0xe0 : 0xe8) | (d & 7));
    byte(e, k);
  } else if (e->t == MA)
    word(e, 0xd3400000u | ((left ? (64 - k) % 64 : k) << 16) | ((left ? 63 - k : 63) << 10) |
                (a << 5) | d);
  else
    word(e, (left ? 0x1013 : 0x5013) | (k << 20) | (a << 15) | (d << 7));
}
static inline int fold_immediate(Emit *e, const MInsn *i, int d, int a, FILE *trace) {
  if (i->op > M_XOR || i->b.id >= 0 || i->b.n >= 64)
    return 0;
  unsigned k = (unsigned)i->b.n;
  const Immediate *p = &immediate[e->t][i->op];
  if (!((p->mask >> k) & 1))
    return 0;
  uint32_t bits = p->sparse ? p->sparse[k] : p->first + (k - 1) * p->step;
  if (e->t == MX)
    bits |= (d & 7) * p->low | (d >> 3) * p->high;
  else {
    const Pattern *layout = &patterns[e->t][i->op];
    bits |= (uint32_t)d << layout->dst | (uint32_t)a << layout->lhs;
  }
  if (trace)
    fprintf(trace, "  folded immediate %u\n", k);
  word(e, bits);
  return 1;
}
/* Only enabled on straight-line x64 functions with no frame or divide.
 * Keep repeated RHS literals in otherwise unused volatile registers.
 * The ordinary RHS scratch holds the last miss until the next miss. */
static int rhs_literal(Emit *e, const MInsn *i) {
  uint64_t n = i->b.n;
  for (unsigned bits = e->cached; bits; bits &= bits - 1) {
    int r = 0;
    while (!(bits & (1u << r)))
      r++;
    if (e->constants[r] == n)
      return r;
  }
  int r = 10;
  if (e->free_regs) {
    for (const MInsn *p = i + 1; p < e->end; p++) {
      if (p->op > M_XOR || p->b.id >= 0 || p->b.n != n)
        continue;
      r = 11;
      while (!(e->free_regs & (1u << r)))
        r--;
      e->free_regs ^= 1u << r;
      break;
    }
  }
  literal(e, r, n);
  e->constants[r] = n;
  e->cached |= 1u << r;
  return r;
}
static int rhs(Emit *e, const MInsn *i) {
  if (i->b.id < 0) {
    if (e->end)
      return rhs_literal(e, i);
    for (int k = 0; k < e->nhot; k++)
      if (e->hot[k] == i->b.n)
        return e->hotreg[k];
  }
  return source(e, i->b, e->t == MX ? 10 : e->t == MA ? 9 : 6);
}
static inline void alu(Emit *e, int op, int d, int a, int b) {
  const Pattern *p = &patterns[e->t][op];
  uint32_t bits = p->base;
  if (e->t == MX) {
    bits |= ((uint32_t)(d & 7) << p->dst) | ((uint32_t)(d >> 3) << p->lhs);
    bits |= ((uint32_t)(b & 7) << p->rhs) | ((uint32_t)(b >> 3) << p->extension);
    if (p->width == 3) {
      byte(e, bits);
      byte(e, bits >> 8);
      byte(e, bits >> 16);
    } else
      word(e, bits);
  } else {
    word(e, bits | ((uint32_t)d << p->dst) | ((uint32_t)a << p->lhs) | ((uint32_t)b << p->rhs));
  }
}
unsigned fm_register_form(unsigned target, unsigned op, int d, int lhs, int rhs,
                          int literal, uint64_t value, unsigned char *out) {
  Emit e = {.p = out, .t = (enum MTarget)target};
  if (literal) {
    MInsn i = {.op = (int)op, .b = {.id = -1, .n = value}};
    if (!fold_immediate(&e, &i, d, lhs, NULL))
      return 0;
  } else
    alu(&e, op, d, lhs, rhs);
  return (unsigned)(e.p - out);
}
unsigned fm_false_edge(unsigned target, unsigned index, int *swap) {
  Edge edge = false_edge[target][index];
  *swap = edge.swap;
  return edge.condition;
}
static void expression(Emit *e, const MInsn *i, int nonzero, FILE *trace) {
  int tmp = home(e, M_VARS), dst = home(e, i->dst), d = e->t == MX || dst < 0 ? tmp : dst;
  int a = source(e, i->a, tmp), op = i->op;
  if (op == M_COPY)
    d = a;
  else {
    if (e->t == MX) {
      /* Do not destroy a dying right input until it has been read. The
       * register assignment, rather than the source name, determines ties. */
      if ((op <= M_XOR || op == M_SHL || op == M_SHR) && dst >= 0 &&
          (i->b.id < 0 || home(e, i->b.id) != dst || a == dst)) {
        d = dst;
        if (trace)
          fprintf(trace, "  tied destination register %d\n", d);
      }
      mov(e, d, a);
      a = d;
    }
    if (op == M_SHL || op == M_SHR)
      shift(e, d, a, op == M_SHL, i->b.n);
    else if (!fold_immediate(e, i, d, a, trace)) {
      int b = rhs(e, i);
      if (op <= M_XOR) {
        alu(e, op, d, a, b);
      } else if (op == M_DIV || op == M_REM)
        divide(e, d, a, b, op == M_REM, nonzero);
      else
        compare(e, op, d, a, b);
    }
  }
  if (dst < 0)
    stack(e, i->dst, d, 1);
  else
    mov(e, dst, d);
}
/* Only the parser creates the unnamed condition temporary. Its sole use
 * is the following test, and no edge can enter between those records. */
static int predicate(const MInsn *i) {
  return i->op >= M_EQ && i->op <= M_GE && i->dst == M_VARS && i[1].op == M_JZ;
}
static int zero_test(const MInsn *i) {
  return (i->op == M_EQ || i->op == M_NE) && i->b.id < 0 && !i->b.n;
}
/* On the fallthrough of a test, infer just one nonzero value. An
 * alternate predecessor (including a loop backedge) kills that fact. */
static int guarded(const MInsn *i, int j, const Byte *target) {
  if (i->b.id < 0)
    return i->b.n != 0;
  if (!j || target[j] || i[-1].op != M_JZ)
    return 0;
  int id = i[-1].a.id;
  if (id == M_VARS && i[-2].op == M_NE && zero_test(i - 2))
    id = i[-2].a.id;
  return i->b.id == id;
}

enum Fixup { REL8, REL32, A_BRANCH, A_COND, R_JAL, R_BRANCH };
typedef struct {
  int where, dest;
  enum Fixup kind;
  uint32_t bits;
} Jump;
static inline Jump encode_branch(Emit *e, const MInsn *i, int j, const int *offset, int cond,
                                 int op, int a, int b, int test, int imm, Edge edge) {
  Jump jump = {0, i->dst, REL32, 0};
  if (e->t == MX) {
    if (imm) {
      byte(e, 0x48 | (a >> 3));
      byte(e, 0x83);
      byte(e, 0xf8 | (a & 7));
      byte(e, b);
    } else if (cond)
      rr(e, test ? 0x85 : 0x39, a, test ? a : b);
    /* The x64 worst case per record is two movabs, a guarded divide
     * and a spill (< 56 bytes). Backward distances are already known. */
    int small;
    if (i->dst > j) {
      int bound = 0;
      for (int k = 1; k < i->dst - j && bound <= 127; k++) {
        int code = i[k].op;
        bound += code == M_CALL   ? 128
                 : code == M_JMP  ? (e->buffer && i[k].dst < j + k ? 24 : 5)
                 : code == M_COPY ? 18
                                  : 56;
      }
      small = bound <= 127;
    } else
      small = e->p - e->base + 2 - offset[i->dst] <= 128;
    if (cond) {
      if (!small)
        byte(e, 15);
      byte(e, (small ? 0x70 : 0x80) | edge.condition);
    } else
      byte(e, small ? 0xeb : 0xe9);
    if (small)
      jump.kind = REL8;
  } else if (e->t == MA) {
    jump.kind = cond ? A_COND : A_BRANCH;
    if (cond) {
      if (test)
        jump.bits = (op == M_NE ? 0xb4000000u : 0xb5000000u) | a;
      else {
        word(e, imm ? 0xf100001fu | (a << 5) | (b << 10) : 0xeb00001fu | (a << 5) | (b << 16));
        jump.bits = 0x54000000u | edge.condition;
      }
    }
  } else {
    jump.kind = R_JAL;
    if (cond) {
      jump.bits = 0x63 | (edge.condition << 12) | (a << 15) | (b << 20);
      /* Forward records fit 128 bytes. Backward distances are known.
       * For distant targets invert the branch and skip one JAL. */
      if (i->dst > j ? i->dst - j <= 31 : e->p - e->base - offset[i->dst] <= 4096)
        jump.kind = R_BRANCH;
      else
        word(e, (jump.bits ^ 0x1000u) | 0x400u);
    }
  }
  jump.where = (int)(e->p - e->base);
  e->p += jump.kind == REL8 ? 1 : 4;
  return jump;
}
static Jump branch(Emit *e, const MInsn *i, int j, const int *offset, FILE *trace) {
  int cond = i->op == M_JZ;
  int op = M_NE, a = 0, b = 0, test = 1, imm = 0;
  Edge edge = {0, 0};
  if (cond) {
    MValue value = i->a;
    if (value.id == M_VARS && predicate(i - 1)) {
      op = i[-1].op;
      value = i[-1].a;
      test = zero_test(i - 1);
      imm = !test && i[-1].b.id < 0 && i[-1].b.n <= 127 && e->t != MR;
      if (imm)
        b = (int)i[-1].b.n;
      else if (!test)
        b = source(e, i[-1].b, e->t == MX ? 10 : e->t == MA ? 9 : 6);
      if (trace)
        fprintf(trace, "  fused comparison with false edge\n");
    }
    a = source(e, value, home(e, M_VARS));
    edge = false_edge[e->t][op - M_EQ];
    if (edge.swap) {
      int temp = a;
      a = b;
      b = temp;
    }
  }
  return encode_branch(e, i, j, offset, cond, op, a, b, test, imm, edge);
}
static void patch(Emit *e, Jump jump, const int *offset) {
  uint32_t d = (uint32_t)(offset[jump.dest] - jump.where);
  e->p = e->base + jump.where;
  switch (jump.kind) {
  case REL8:
    byte(e, d - 1);
    break;
  case REL32:
    word(e, d - 4);
    break;
  case A_BRANCH:
    word(e, 0x14000000 | ((d >> 2) & 0x3ffffff));
    break;
  case A_COND:
    word(e, jump.bits | (((d >> 2) & 0x7ffff) << 5));
    break;
  case R_BRANCH:
    word(e, jump.bits | ((d & 0x1000) << 19) | ((d & 0x7e0) << 20) | ((d & 0x1e) << 7) |
                ((d & 0x800) >> 4));
    break;
  case R_JAL:
    word(e,
         0x6f | ((d & 0x100000) << 11) | ((d & 0x7fe) << 20) | ((d & 0x800) << 9) | (d & 0xff000));
    break;
  }
}
typedef struct {
  uint32_t base;
  Byte swap;
} Select;
typedef struct {
  uint32_t base;
  Byte inner, outer, right;
} Fusion;
typedef struct {
  uint32_t base;
  Byte right;
} ShiftPair;
#include "function_regions.h"

static int reg(Emit *e, int id) { return id < 0 ? -1 : home(e, id); }
static int comparable(Emit *e, const MInsn *i) {
  return predicate(i) && reg(e, i->a.id) >= 0 && reg(e, i->b.id) >= 0;
}
/* yes and both comparison inputs must survive until the comparison.
 * The scratch register is disjoint from all named homes. */
static void select_value(Emit *e, const MInsn *i, int yes, int no) {
  const Select *p = &selects[e->t][i->op - M_EQ];
  int a = home(e, p->swap ? i->b.id : i->a.id), b = home(e, p->swap ? i->a.id : i->b.id),
      d = home(e, M_VARS);
  if (e->t == MX) {
    rr(e, 0x39, a, b);
    mov(e, d, no);
    word(e, p->base | (yes >> 3) | ((uint32_t)(yes & 7) << 24));
  } else {
    word(e, 0xeb00001fu | (a << 5) | (b << 16));
    word(e, p->base | d | (yes << 5) | (no << 16));
  }
}
/* Only speculate copies of registers. Work backwards from a final return,
 * so the overwritten home is dead and an earlier return retains priority. */
static int selection(Emit *e, const MInsn *i, int len, int j, const Byte *in) {
  if (e->t == MR || len < 4 || len > 8 || !comparable(e, i))
    return 0;
  int nested = len == 8, first = -1;
  if (nested) {
    if (i[1].dst != j + 4 || i[2].op != M_RET || (first = reg(e, i[2].a.id)) < 0 ||
        i[3].op != M_JMP || i[3].dst != j + 7 || in[1] || in[2] || in[3] || in[4] != 1 ||
        !comparable(e, i + 4))
      return 0;
    i += 4;
    in += 4;
    j += 4;
    len -= 4;
  }
  if (in[1] || in[2] || i[len - 1].op != M_RET)
    return 0;
  int yes = reg(e, i[2].a.id), no = reg(e, i[len - 1].a.id);
  if (len == 4) {
    if (i[1].dst != j + 3 || in[3] != 1 + nested)
      return 0;
    if (i[2].op != M_RET && !(i[2].op == M_COPY && i[2].dst == i[3].a.id))
      return 0;
  } else if (len == 6) {
    if (i[1].dst != j + 4 || i[2].op != M_COPY || i[3].op != M_JMP || i[3].dst != j + 5 ||
        i[4].op != M_COPY || i[4].dst != i[2].dst || i[5].a.id != i[2].dst || in[3] || in[4] != 1 ||
        in[5] != 1)
      return 0;
    no = reg(e, i[4].a.id);
  } else
    return 0;
  if (yes < 0 || no < 0)
    return 0;
  select_value(e, i, yes, no);
  if (nested)
    select_value(e, i - 4, first, home(e, M_VARS));
  return 1;
}
static int fusion(Emit *e, const MInsn *i, int len, const Byte *in) {
  if (e->t != MA || len != 3 || in[1] || in[2] || i[0].op > M_XOR || i[1].op > M_XOR ||
      i[2].op != M_RET || i[2].a.id != i[1].dst)
    return 0;
  int a = reg(e, i->a.id), b = reg(e, i->b.id);
  if (a < 0 || b < 0)
    return 0;
  for (size_t k = 0; k < sizeof fusions / sizeof *fusions; k++) {
    const Fusion *p = &fusions[k];
    if (i->op != p->inner || i[1].op != p->outer)
      continue;
    int used = p->right ? i[1].b.id : i[1].a.id, c = p->right ? i[1].a.id : i[1].b.id;
    if (used != i->dst || c == used || reg(e, c) < 0)
      continue;
    word(e, p->base | (a << 5) | (b << 16) | (home(e, c) << 10)); /* return in x0 */
    return 1;
  }
  return 0;
}
/* Straight-line only. The intermediate is dead if a definition precedes
 * every later read. A definition in the OR itself also kills the shift. */
static int dead_after(const MInsn *i, int len, int v) {
  if (i->dst == v)
    return 1;
  for (int k = 1; k < len; k++) {
    if (i[k].a.id == v || (i[k].op < M_COPY && i[k].b.id == v))
      return 0;
    if (i[k].op != M_RET && i[k].dst == v)
      return 1;
  }
  return 1;
}
typedef struct {
  uint64_t base;
  Byte size, shift, rex;
} Memory;
#include "function_memory.h"

static uint32_t variable(int id) { return (unsigned)id < M_VARS ? 1u << id : 0; }
/* Buffers keep stable homes through all joins. Prioritize loop operands
 * over cold locals and preserve any extra nonvolatile x64 homes. */
static const Byte saved[] = {3, 5, 12, 13, 14, 15};
static int paired(Emit *e, const MInsn *i, int len, const unsigned *live, int dry);
static void buffer_plan(Emit *e, const MProgram *f, unsigned *live, int divides,
                        const Byte *incoming) {
  int cap = e->t == MX ? 12 + !divides : 13;
  int score[M_VARS] = {0};
  uint32_t use[M_CODE], def[M_CODE];
  /* Only x64 needs shift-pair liveness. The other targets need
   * per-record analysis only under register pressure. */
  if (e->t == MX || f->slots > cap) {
    int depth = 0, loops[M_CODE] = {0}, changed = 0;
    live[f->len] = 0;
    /* Compute the first reverse sweep while collecting use and def.
     * Revisit only if a backedge has new information to propagate. */
    for (int j = f->len - 1; j >= 0; j--) {
      const MInsn *i = f->code + j;
      if (i->op == M_JMP && i->dst < j) {
        depth++;
        loops[i->dst]++;
      }
      uint32_t a = i->op <= M_RET && i->op != M_JMP ? variable(i->a.id) : 0;
      uint32_t b = (i->op < M_COPY || i->op == M_STORE) ? variable(i->b.id) : 0;
      use[j] = a | b;
      def[j] = (i->op <= M_COPY || i->op == M_LOAD) ? variable(i->dst) : 0;
      if (depth && f->slots > cap) {
        if (a)
          score[i->a.id] += depth;
        if (b)
          score[i->b.id] += depth;
        if (def[j])
          score[i->dst] += depth;
      }
      depth -= loops[j];
      uint32_t out = i->op == M_RET || i->op == M_JMP ? 0 : live[j + 1];
      if ((i->op == M_JZ || i->op == M_JMP) && i->dst > j)
        out |= live[i->dst];
      live[j] = use[j] | (out & ~def[j]);
      changed |= loops[j] && live[j];
    }
    while (e->t == MX && changed) {
      changed = 0;
      for (int j = f->len - 1; j >= 0; j--) {
        const MInsn *i = f->code + j;
        uint32_t out = i->op == M_RET || i->op == M_JMP ? 0 : live[j + 1];
        if (i->op == M_JZ || i->op == M_JMP)
          out |= live[i->dst];
        uint32_t v = use[j] | (out & ~def[j]);
        changed |= loops[j] && live[j] != v;
        live[j] = v;
      }
    }
  }
  for (int v = 6; v < f->slots; v++) {
    if (e->t == MX && v < cap)
      e->regs[v] = v == 12 ? 11 : saved[v - 6];
  }
  if (e->t == MX)
    e->nsaved = f->slots <= 6 ? 0 : f->slots >= 12 ? 6 : f->slots - 6;
  for (int v = cap; v < f->slots; v++) {
    int cold = -1;
    for (int k = 6; k < f->slots; k++)
      if (e->regs[k] >= 0 && score[k] < score[v] && (cold < 0 || score[k] < score[cold]))
        cold = k;
    if (cold >= 0) {
      e->regs[v] = e->regs[cold];
      e->regs[cold] = -1;
    }
  }
  e->frame = f->slots > cap ? ((f->slots - 6) * 8 + 15) & ~15 : 0;
  /* Look for repeated wide literals, allowing for shifts which will be
   * covered as one instruction. Never borrow a register that remains
   * referenced in the emitted program or is needed for ABI copies. */
  uint32_t used = (1u << f->argc) - 1;
  uint64_t values[12];
  int count[12] = {0}, nv = 0;
  for (int j = 0; j < f->len; j++) {
    const MInsn *i = f->code + j;
    if (e->t == MX && i->op == M_SHL && j + 3 < f->len && !incoming[j + 1] && !incoming[j + 2] &&
        paired(e, i, f->len - j, live + j, 1)) {
      used |= use[j] | def[j + 2];
      j += 2;
      continue;
    }
    if (e->t == MX)
      used |= use[j] | def[j];
    if (i->op > M_XOR || i->b.id >= 0 || i->b.n <= 2047)
      continue;
    int k = 0;
    while (k < nv && values[k] != i->b.n)
      k++;
    if (k == 12)
      continue;
    if (k == nv)
      values[nv++] = i->b.n;
    count[k]++;
  }
  int available[5], nr = 0;
  if (e->t == MX) {
    if (!divides && f->slots <= 12)
      available[nr++] = 11;
    for (int k = 6; k < f->slots && nr < 4; k++)
      if (!(used & variable(k)) && home(e, k) >= 0)
        available[nr++] = home(e, k);
  } else if (e->t == MA) {
    available[nr++] = 16;
    available[nr++] = 17;
    if (!divides)
      available[nr++] = 10;
    if (f->slots < 13)
      available[nr++] = 15;
  } else {
    for (int k = 18; k <= 21; k++)
      available[nr++] = k;
  }
  for (int k = 0; k < nr; k++) {
    int best = -1;
    for (int z = 0; z < nv; z++)
      if (count[z] > 1 && (best < 0 || count[z] > count[best]))
        best = z;
    if (best < 0)
      break;
    e->hotreg[k] = available[k];
    e->hot[k] = values[best];
    count[best] = 0;
    e->nhot++;
  }
  if (e->t == MR)
    e->frame += (8 * e->nhot + 15) & ~15;
}
static void save_regs(Emit *e, int restore) {
  if (e->t == MR) {
    for (int k = 0; k < e->nhot; k++)
      stack(e, 6 + e->frame / 8 - 1 - k, e->hotreg[k], !restore);
    return;
  }
  for (int k = 0; k < e->nsaved; k++) {
    int r = saved[restore ? e->nsaved - 1 - k : k];
    if (r >= 8)
      byte(e, 0x41);
    byte(e, (restore ? 0x58 : 0x50) | (r & 7));
  }
}
static void advance(Emit *e, int n, int post) {
  int a = home(e, 0), b = home(e, 1);
  if (e->t == MX) {
    byte(e, 0x48);
    byte(e, 0x83);
    byte(e, 0xc0 | a);
    byte(e, n);
    byte(e, 0x48);
    byte(e, 0x83);
    byte(e, 0xe8 | b);
    byte(e, n);
  } else if (e->t == MA) {
    if (!post)
      word(e, 0x91000000u | (n << 10) | (a << 5) | a);
    word(e, 0xd1000000u | (n << 10) | (b << 5) | b);
  } else {
    word(e, (n << 20) | (a << 15) | (a << 7) | 0x13);
    word(e, ((uint32_t)-n << 20) | (b << 15) | (b << 7) | 0x13);
  }
}
static int memory_access(Emit *e, const MInsn *i, int next, FILE *trace) {
  int store = i->op == M_STORE, w = i->a.id;
  const Memory *row = memory_forms[e->t][store * 3 + (w == 8 ? 2 : w == 4)];
  int post = next && !i->a.n && i[1].op == M_ADVANCE && i[1].a.n == (unsigned)w && row[4].size;
  const Memory *m = row + (post ? 4 : i->a.n / 8);
  int r = store ? source(e, i->b, home(e, M_VARS)) : home(e, i->dst);
  if (r < 0)
    r = home(e, M_VARS);
  uint64_t code = m->base | ((uint64_t)(m->rex ? r & 7 : r) << m->shift);
  if (m->rex)
    code |= (r >> 3) << 2;
  for (int k = 0; k < m->size; k++, code >>= 8)
    byte(e, code);
  if (!store && home(e, i->dst) < 0)
    stack(e, i->dst, r, 1);
  if (post) {
    advance(e, w, 1);
    if (trace)
      fprintf(trace, "  post-indexed access\n");
  }
  return post;
}

static int paired(Emit *e, const MInsn *i, int len, const unsigned *live, int dry) {
  if (len < 4 || i[1].op != M_SHR || i[2].op != M_OR || i[0].a.id != i[1].a.id ||
      i[0].dst == i[1].a.id || i[0].dst == i[1].dst || i[2].a.id != i[0].dst ||
      i[2].b.id != i[1].dst || i[0].b.n >= 64)
    return 0;
  const ShiftPair *p = &pairs[i[0].b.n];
  int a = reg(e, i[0].a.id), d = home(e, i[2].dst);
  if (!p->base || p->right != i[1].b.n || a < 0 || d < 0 ||
      (live ? (live[3] & ~variable(i[2].dst) & (variable(i[0].dst) | variable(i[1].dst))) != 0
            : (!dead_after(i + 2, len - 2, i[0].dst) || !dead_after(i + 2, len - 2, i[1].dst))))
    return 0;
  if (dry)
    return 1;
  mov(e, d, a);
  word(e, p->base | (d >> 3) | ((d & 7) << 16));
  return 1;
}
/* Re-test the original size guard at the latch. The header still handles
 * zero trips. Keep the two-record predicate adjacent for branch(). */
static int latch(Emit *e, const MProgram *f, int j, const int *offset, const Byte *in, Jump *result,
                 FILE *trace) {
  int h = f->code[j].dst;
  if (h + 2 >= j)
    return 0;
  const MInsn *head = f->code + h;
  if (head->op != M_GE || head->dst != M_VARS || head->a.id != 1 || head->b.id >= 0 ||
      head[1].op != M_JZ || head[1].dst != j + 1)
    return 0;
  MInsn pred[2] = {head[0], head[1]};
  pred[0].op = M_LT;
  pred[1].dst = h + 2;
  if (e->t == MX && head->b.n == 1 && !in[j] && f->code[j - 1].op == M_ADVANCE) {
    /* advance ends with sub remaining, stride. */
    int pos = (int)(e->p - e->base);
    if (pos + 2 - offset[h + 2] <= 128) {
      byte(e, 0x75);
      byte(e, offset[h + 2] - pos - 2);
      result->dest = -1;
      if (trace)
        fprintf(trace, "  latch uses remaining count flags\n");
      return 1;
    }
  }
  *result = branch(e, &pred[1], j, offset, trace);
  if (trace)
    fprintf(trace, "  bottom-tested backedge\n");
  return 1;
}

/* Group a short straight-line body when only the memory operands
 * observe the cursor. Preserve statement order, including aliases.
 * The original loop handles the remainder. */
static void group(Emit *e, const MProgram *f, int j, FILE *trace, const Byte *choices) {
  const MInsn *i = f->code + j;
  if (e->t != MX || i->op != M_GE || i->dst != M_VARS || i->a.id != 1 || i->b.id >= 0 ||
      (i->b.n != 8 && i->b.n != 16) || i[1].op != M_JZ)
    return;
  int stride = (int)i->b.n;
  int n = i[1].dst - j;
  if (n < 5 || n > 7 || i[n - 1].op != M_JMP || i[n - 1].dst != j || i[n - 2].op != M_ADVANCE ||
      i[n - 2].a.n != i->b.n)
    return;
  int mem = 0;
  for (int k = 2; k < n - 2; k++) {
    if (choices && choices[j + k])
      return;
    const MInsn *p = i + k;
    if (p->op == M_LOAD || p->op == M_STORE) {
      if (p->a.n || (p->op == M_STORE && p->b.id == 1))
        return;
      mem++;
    } else if (p->op > M_XOR || p->a.id == 1 || p->b.id == 1)
      return;
  }
  if (!mem)
    return;
  if (trace)
    fprintf(trace, "  group %d cursor steps\n", 32 / stride);
  byte(e, 0x48);
  byte(e, 0x83);
  byte(e, 0xfe);
  byte(e, 32);
  byte(e, 0x0f);
  byte(e, 0x82);
  Byte *exit = e->p;
  e->p += 4;
  Byte *body = e->p;
  for (int q = 0; q < 32 / stride; q++) {
    for (int k = 2; k < n - 2; k++) {
      MInsn step = i[k];
      if (step.op == M_LOAD || step.op == M_STORE) {
        step.a.n = stride * q;
        memory_access(e, &step, 0, NULL);
      } else
        expression(e, &step, 0, NULL);
    }
  }
  advance(e, 32, 0);
  byte(e, 0x48);
  byte(e, 0x83);
  byte(e, 0xfe);
  byte(e, 32);
  byte(e, 0x0f);
  byte(e, 0x83);
  word(e, (uint32_t)(body - e->p - 4));
  Byte *end = e->p;
  e->p = exit;
  word(e, (uint32_t)(end - exit - 4));
  e->p = end;
}

/* Offline proofs cover register values. The selector only compares costs.
 * A two-step cover needs the old input until the last instruction. */
typedef struct {
  Byte latency, uops;
} Weight;
typedef struct {
  Byte latency, uops, shift, tail;
  uint32_t seed;
} Cover;
typedef struct {
  Weight op[8];
  Cover mul[64], lea[10];
  uint64_t factors;
  uint16_t rank[64][2]; /* two bits per objective, indexed by factor and register tie */
} Model;
static const Model models[] = {
#include "function_costs.h"
};
static const Cover *alternative(Emit *e, const MInsn *i) {
  if (i->op != M_MUL || i->b.id >= 0 || i->b.n >= 64 || i->a.id < 0)
    return NULL;
  const Cover *c = &models[e->t].mul[i->b.n];
  int a = home(e, i->a.id), d = home(e, i->dst);
  if (!c->shift || a < 0 || d < 0 || (c->tail && a == d && a == home(e, M_VARS)))
    return NULL;
  return c;
}
static void expand(Emit *e, const MInsn *i, const Cover *c) {
  int a = home(e, i->a.id), d = home(e, i->dst);
  int t = c->tail && d == a ? home(e, M_VARS) : d;
  if (!c->shift) {
    word(e, c->seed | ((d >> 3) << 2) | ((a >> 3) * 3) | ((d & 7) << 19) |
                ((uint32_t)(a & 7) * 9 << 24));
    byte(e, 0);
    return;
  }
  if (e->t == MX)
    mov(e, t, a);
  if (c->seed)
    word(e, c->seed | (a << 16) | (a << 5) | t);
  else
    shift(e, t, a, 1, c->shift);
  if (c->tail) {
    const Pattern *p = &patterns[e->t][c->tail - 1];
    if (e->t == MX) {
      rr(e, (p->base >> 8) & 255, t, a);
      mov(e, d, t);
    } else
      word(e, p->base | (d << p->dst) | (t << p->lhs) | (a << p->rhs));
  }
}

/* Track the alternatives common to all longest dependency chains.
 * At equal arrival times shortening only one arm cannot shorten the join.
 * Loop replay propagates carried values once, independently of site count. */
typedef struct {
  unsigned time;
  uint32_t sites;
} Arrival;
static Arrival join(Arrival a, Arrival b) {
  if (a.time == b.time)
    a.sites &= b.sites;
  return a.time >= b.time ? a : b;
}
static uint32_t critical(const Model *m, const MProgram *f, const Byte *index, FILE *trace) {
  Arrival ready[M_VARS + 1] = {{0}}, end = {0}, zero = {0};
  int limit = -1;
  unsigned work = 0;
  for (int j = 0; j < f->len; j++) {
    const MInsn *i = f->code + j;
    if (i->op == M_JMP && i->dst < j && limit < 0) {
      limit = j;
      j = i->dst - 1;
      continue;
    }
    if (j == limit)
      limit = -1;
    if (i->op > M_COPY && i->op != M_LOAD)
      continue;
    int a = i->op == M_LOAD ? 0 : i->a.id;
    int b = i->op < M_COPY ? i->b.id : -1;
    Arrival v = a < 0 ? zero : ready[a];
    if (b >= 0)
      v = join(v, ready[b]);
    Weight w = i->op <= M_XOR                     ? m->op[i->op]
               : i->op == M_COPY                  ? m->op[7]
               : i->op == M_SHL || i->op == M_SHR ? m->op[6]
                                                  : (Weight){1, 1};
    if (index[j])
      v.sites |= UINT32_C(1) << (index[j] - 1);
    v.time += w.latency;
    work += w.uops;
    ready[i->dst] = v;
    end = join(end, v);
  }
  if (trace)
    fprintf(trace, "  path %u work %u critical mask %08x\n", end.time, work, end.sites);
  return 4 * end.time > work ? end.sites : 0;
}
static void plan(Emit *e, const MProgram *f, enum MRank mode, Byte *use, FILE *trace) {
  const Model *m = &models[e->t];
  Byte sites[32];
  int count = 0;
  memset(use, 0, (size_t)f->len);
  for (int j = 0; j < f->len; j++) {
    if (!alternative(e, f->code + j))
      continue;
    if (count == 32) {
      if (trace)
        fprintf(trace, "  cover budget exhausted at record %d\n", j);
      break;
    }
    sites[count] = j;
    use[j] = ++count;
  }
  uint32_t path =
      count && (mode == MF_SPEED || mode == MF_BALANCED) ? critical(m, f, use, trace) : 0;
  for (int k = 0; k < count; k++) {
    int j = sites[k];
    const MInsn *i = f->code + j;
    int tied = home(e, i->a.id) == home(e, i->dst);
    int rank = mode;
    if (!((path >> k) & 1)) {
      if (mode == MF_SPEED)
        rank = 5;
      if (mode == MF_BALANCED)
        rank = 6;
    }
    use[j] = (m->rank[i->b.n][tied] >> (rank * 2)) & 3;
    if (trace)
      fprintf(trace, "  record %d tied %d rank %d %s\n", j, tied, rank,
              use[j] == 2 ? "use lea"
              : use[j]    ? "use chain"
                          : "skip chain");
  }
}

static inline void ret_insn(Emit *e) {
  if (e->t == MX)
    byte(e, 0xc3);
  else
    word(e, e->t == MA ? 0xd65f03c0u : 0x8067);
}
/* A terminal masked countdown has one or two updates.
 * Require unique internal entries and distinct accumulator/counter homes.
 * The independent operand, if any, must remain invariant. */
typedef struct {
  Byte len, last;
  struct {
    Byte op, rhs;
  } step[4];
} Reduction;
static const Reduction reductions[2][6] = {
#include "function_recurrences.h"
};
static const Byte partitions[12][12] = {
#include "function_grammar.h"
};

static const Reduction coupled[2][6][6][3] = {
#include "function_coupled.h"
};

static int emit_reduction(Emit *e, int n, int dst, int y, const Reduction *p) {
  if (!p->len)
    return 0;
  int counter = home(e, n), acc = home(e, dst), t = home(e, M_VARS);
  if (e->t == MX)
    mov(e, t, counter);
  int a = e->t == MX ? t : counter;
  for (int k = 0; k < p->len - 1; k++) {
    int op = p->step[k].op, rhs = p->step[k].rhs;
    if (op >= 6)
      shift(e, t, a, op == 6, 1);
    else if (rhs == 3) {
      MInsn one = {op, 0, {0, 0}, {-1, 1}, 0};
      if (!fold_immediate(e, &one, t, a, NULL)) {
        return 0;
      }
    } else
      alu(e, op, t, a, rhs == 1 ? counter : home(e, y));
    a = t;
  }
  alu(e, p->last, acc, acc, a);
  return 1;
}

/* Return the number of additional records consumed. Keep the exit and
 * its return/join in the ordinary emitter. The original counter is dead. */
static int reduce_loop(Emit *e, const MProgram *f, int j, FILE *trace) {
  const MInsn *i = f->code + j;
  const Byte *in = f->incoming + j;
  int len = f->len - j, n = i->dst;
  if (i->a.id != n || i->b.id >= 0 || i->b.n >= 64 || n >= M_VARS || i[1].op != M_JZ ||
      i[1].a.id != n || in[1] != 1)
    return 0;
  int exit = i[1].dst - j;
  if ((exit != 5 && exit != 6) || exit >= len || len - exit > 2)
    return 0;
  const MInsn *dec = i + exit - 2;
  if (dec->op != M_SUB || dec->dst != n || dec->a.id != n || dec->b.id >= 0 || dec->b.n != 1 ||
      dec[1].op != M_JMP || dec[1].dst != j + 1 || i[len - 1].op != M_RET || i[len - 1].a.id == n)
    return 0;
  if (len - exit == 2 && (i[exit].op > M_XOR || i[exit].a.id == n || i[exit].b.id == n))
    return 0;
  for (int k = 2; k < exit; k++)
    if (in[k])
      return 0;
  const MInsn *u = i + 2;
  for (int k = 0; k < exit - 4; k++) {
    int x = u[k].dst, y = u[k].b.id;
    if (u[k].op > M_XOR || u[k].a.id != x || x >= M_VARS || x == n || y < 0 || y == x)
      return 0;
  }
  const Reduction *chain = NULL;
  int before = 0;
  if (exit == 6) {
    int l = u[0].op + 6 * (u[0].b.id != n), r = u[1].op + 6 * (u[1].b.id != n);
    unsigned alias =
        (u[0].dst == u[1].dst) | ((u[0].b.id == u[1].dst) << 1) | ((u[1].b.id == u[0].dst) << 2);
    if (alias == 2 || alias == 4) {
      // One directed edge. The producer must read a loop invariant.
      before = alias == 4;
      if (u[!before].b.id == n)
        return 0;
      chain = coupled[before][u[before].op][u[!before].op];
      if (!chain[0].len)
        return 0;
    } else if (!(partitions[l][r] & (1u << alias)))
      return 0;
    else if (trace)
      fprintf(trace, "  partition %d %d alias %u\n", l, r, alias);
  }
  Byte *start = e->p;
  if (!fold_immediate(e, i, home(e, n), home(e, n), NULL))
    return 0;
  if (chain) {
    int x = u[before].dst, y = u[!before].dst, z = u[!before].b.id;
    int live = len - exit == 2 || i[exit].a.id == y;
    if (!emit_reduction(e, n, x, y, chain) || !emit_reduction(e, n, x, z, chain + 1) ||
        (live && !emit_reduction(e, n, y, z, chain + 2))) {
      e->p = start;
      return 0;
    }
    if (trace)
      fprintf(trace, "  coupled %s producer live %d\n", before ? "new" : "old", live);
  } else
    for (int k = 0; k < exit - 4; k++) {
      int y = u[k].b.id;
      const Reduction *p = &reductions[y != n][u[k].op];
      if (!emit_reduction(e, n, u[k].dst, y, p)) {
        e->p = start;
        return 0;
      }
      if (trace)
        fprintf(trace, "  reduction op %d source %s steps %d\n", u[k].op,
                y == n ? "counter" : "invariant", p->len);
    }
  return exit - 1;
}

/* Leaf functions with register homes need no prologue, frame, memory
 * planner or spill handling. Keep the scratch and encoding rules shared. */
static size_t leaf(Emit *e, const MProgram *f, const Byte *use, enum MRank mode) {
  int offsets[32], nj = 0;
  Jump jumps[32];
  const Byte *in = f->incoming;
  int n = f->len;
  for (int j = 0; j < n; j++) {
    const MInsn *i = f->code + j;
    int op = i->op;
    if (in[j])
      offsets[j] = (int)(e->p - e->base);
    int r = -1, skip;
    if (op <= M_XOR) {
      if (op == M_AND && n - j >= 6 && n - j <= 8 && mode != MF_SIZE &&
          (skip = reduce_loop(e, f, j, NULL))) {
        j += skip;
        continue;
      }
      if (e->t == MA && n - j == 3 && fusion(e, i, 3, in + j)) {
        r = 0;
      } else if (use && use[j]) {
        expand(e, i, use[j] == 2 ? &models[MX].lea[i->b.n] : alternative(e, i));
        continue;
      } else if (i->a.id >= 0) {
        int a = home(e, i->a.id), d = home(e, i->dst);
        if (i->b.id >= 0) {
          int b = home(e, i->b.id);
          if (e->t != MX || b != d || a == d) {
            if (e->t == MX && a != d)
              mov(e, d, a);
            alu(e, op, d, a, b);
            continue;
          }
        } else if ((e->t != MX || a == d) && fold_immediate(e, i, d, a, NULL))
          continue;
      }
    } else if (op == M_JZ || op == M_JMP) {
      if (op == M_JMP) {
        if (!j || i[-1].op != M_RET || in[j])
          jumps[nj++] = encode_branch(e, i, j, offsets, 0, M_NE, 0, 0, 1, 0, (Edge){0, 0});
      } else if (i->a.id >= 0 && i->a.id != M_VARS) {
        Edge edge = false_edge[e->t][M_NE - M_EQ];
        int a = home(e, i->a.id);
        jumps[nj++] = encode_branch(e, i, j, offsets, 1, M_NE, edge.swap ? 0 : a, edge.swap ? a : 0,
                                    1, 0, edge);
      } else
        jumps[nj++] = branch(e, i, j, offsets, NULL);
      continue;
    } else if (op == M_RET) {
      r = source(e, i->a, home(e, M_VARS));
    } else if (predicate(i)) {
      if (!selection(e, i, n - j, j, in + j))
        continue;
      r = home(e, M_VARS);
    } else if (op == M_SHL && e->t == MX && f->straight && n - j >= 4 &&
               paired(e, i, n - j, NULL, 0)) {
      j += 2;
      continue;
    }
    if (r < 0) {
      expression(e, i, 0, NULL);
    } else {
      mov(e, e->t == MR ? 10 : 0, r);
      ret_insn(e);
      if (op != M_RET)
        break;
    }
  }
  size_t size = (size_t)(e->p - e->base);
  for (int k = 0; k < nj; k++)
    patch(e, jumps[k], offsets);
  return size;
}

size_t fm_emit_function(const MProgram *f, enum MTarget target, Byte *out, FILE *trace) {
  return fm_emit_ranked(f, target, out, trace, MF_SPEED);
}
/* The checked layouts include the argument moves, loop edges and ABI return. */
typedef struct {
  unsigned short size;
  const char *bytes;
} MapLayout;
static const MapLayout maps[3][4][2][2] = {
#include "function_maps.h"
};

typedef struct {
  Byte *start[M_FUNCTIONS];
  struct {
    Byte *p;
    int id;
  } fix[M_FUNCTIONS * M_CODE];
  int count;
  unsigned options;
  const int *colors;
} Links;
/* Exact backwards may-liveness for a closed scalar CFG. A loop may need
 * several passes. On budget exhaustion retain R21's conservative saves. */
static void cfg_live(const MProgram *f, unsigned *after) {
  unsigned before[M_CODE + 1];
  memset(before, 0, (f->len + 1) * sizeof *before);
  for (int round = 0; round < 16; round++) {
    int changed = 0;
    for (int j = f->len - 1; j >= 0; j--) {
      const MInsn *i = f->code + j;
      unsigned live = before[j + 1];
      if (i->op == M_RET)
        live = variable(i->a.id);
      else if (i->op == M_JMP)
        live = before[i->dst];
      else if (i->op == M_JZ)
        live |= before[i->dst] | variable(i->a.id);
      else {
        live &= ~variable(i->dst);
        if (i->op == M_CALL) {
          after[j] = live;
          for (int k = 0; k < i->a.id; k++)
            live |= variable(m_arg(i, k));
        } else {
          live |= variable(i->a.id);
          if (i->op < M_COPY)
            live |= variable(i->b.id);
        }
      }
      changed |= before[j] != live;
      before[j] = live;
    }
    if (!changed)
      return;
  }
  for (int j = 0; j < f->len; j++)
    after[j] = ~0u;
}

/* Calls use fixed homes. At joins conservatively preserve the entire bank.
 * On a linear path, kill definitions before adding uses, including a = call f(a). */
static void call_live(const MProgram *f, unsigned *after, unsigned options) {
  unsigned live = 0;
  for (int k = f->len - 1; k >= 0; k--) {
    const MInsn *i = f->code + k;
    if (i->op == M_JZ || i->op == M_JMP) {
      if (options & MF_ALLOCATE) {
        cfg_live(f, after);
        return;
      }
      for (int j = 0; j < f->len; j++)
        after[j] = ~0u;
      return;
    }
    if (i->op == M_CALL) {
      live &= ~(1u << i->dst);
      after[k] = live;
      for (int j = 0; j < i->a.id; j++)
        live |= 1u << m_arg(i, j);
    } else {
      if (i->op <= M_COPY && i->dst < M_VARS)
        live &= ~(1u << i->dst);
      if (i->a.id >= 0 && i->a.id < M_VARS)
        live |= 1u << i->a.id;
      if (i->op < M_COPY && i->b.id >= 0)
        live |= 1u << i->b.id;
    }
  }
}
static int arg_reg(enum MTarget t, int k) {
  static const int sysv[] = {7, 6, 2, 1, 8, 9};
  return t == MX ? sysv[k] : t == MA ? k : 10 + k;
}
/* Snapshot only sources overwritten by an earlier argument move. This also handles
 * cycles, repeated operands, spilled arguments and rdx reserved by division. */
static void emit_call(Emit *e, const MInsn *i, Links *links, int base, int homes, unsigned live,
                      int tail) {
  live &= ~(1u << i->dst);
  unsigned save = live, written = 0, reload = 0;
  for (int k = 0; k < i->a.id; k++) {
    int v = m_arg(i, k);
    int src = home(e, v), dst = arg_reg(e->t, k);
    if (src == dst)
      continue;
    if (src >= 0 && (written & (1u << src))) {
      save |= 1u << v;
      reload |= 1u << k;
    }
    written |= 1u << dst;
  }
  for (int v = 0; v < homes; v++)
    if (save & (1u << v))
      stack(e, base + v, home(e, v), 1);
  for (int k = 0; k < i->a.id; k++) {
    int v = m_arg(i, k), r = arg_reg(e->t, k);
    if (v >= homes || (reload & (1u << k)))
      stack(e, v < homes ? base + v : v, r, 0);
    else
      mov(e, r, home(e, v));
  }
  if (e->t == MX)
    byte(e, 0xe8);
  links->fix[links->count].p = e->p;
  links->fix[links->count++].id = i->b.id;
  e->p += 4;
  int result = e->t == MR ? 10 : 0, d = home(e, i->dst);
  if (tail)
    e->regs[i->dst] = result;
  else if (d < 0)
    stack(e, i->dst, result, 1);
  else
    mov(e, d, result);
  for (int v = 0; v < homes; v++)
    if (live & (1u << v))
      stack(e, base + v, home(e, v), 0);
}
static size_t emit_body(const MProgram *f, enum MTarget target, Byte *out, FILE *trace,
                        enum MRank mode, Links *links) {
  if (f->buffer == 2) {
    const MInsn *i = f->code;
    int op = i->a.id == M_COPY ? 0 : i->a.id - M_AND + 1;
    const MapLayout *m = &maps[target][op][i->b.id][mode == MF_SIZE];
    if (trace)
      fprintf(trace, "%s map %d %s %u bytes\n", f->name, op, i->b.id ? "disjoint" : "snapshot",
              (unsigned)m->size);
    memcpy(out, m->bytes, m->size);
    return m->size;
  }
  Emit e;
  e.base = e.p = out;
  e.t = target;
  e.buffer = f->buffer;
  if (links && links->colors) {
    e.frame = 0;
    memcpy(e.regs, links->colors, f->slots * sizeof(int));
    e.regs[M_VARS] = target == MX ? 0 : target == MA ? 8 : 5;
  } else
    allocate(&e, f);
  int base = 6 + e.frame / 8, homes = target == MX && f->slots > 6 ? 6 : f->slots;
  int ra = target == MA ? 30 : 1;
  if (f->calls) {
    /* SysV enters with rsp = 8 mod 16. Other ABIs need a saved link. */
    e.frame += ((homes * 8 + 8 + 15) & ~15) - (target == MX ? 8 : 0);
  }
  int offset[M_CODE], nj = 0;
  Jump jumps[M_CODE];
  const Byte *incoming = f->incoming;
  int divides = f->divides, straight = f->straight,
      choices = !f->calls && (f->factors & models[target].factors) != 0;
  if (target == MX && !divides)
    for (int v = 0; v < f->slots; v++)
      if (e.regs[v] == 11)
        e.regs[v] = 2;
  unsigned live[M_CODE + 1];
  if (f->calls)
    call_live(f, live, links->options);
  e.nsaved = e.nhot = 0;
  if (f->buffer)
    buffer_plan(&e, f, live, divides, incoming);
  Byte use[M_CODE];
  if (choices)
    plan(&e, f, mode, use, trace);
  e.end = NULL;
  if (!f->buffer && target == MX && straight && !divides && !e.frame && f->len >= 4) {
    e.free_regs =
        (1u << 11) | (1u << 9) | (1u << 8) | (1u << 7) | (1u << 6) | (1u << 2) | (1u << 1);
    e.cached = 0;
    for (int v = 0; v < f->slots; v++)
      e.free_regs &= ~(1u << e.regs[v]);
    e.end = f->code + f->len;
  }
  if (!trace && !f->buffer && !e.frame && !divides && f->len <= 32)
    return leaf(&e, f, choices ? use : NULL, mode);
  if (trace) {
    fprintf(trace, "%s args %d frame %d bytes\n", f->name, f->argc, e.frame + 8 * e.nsaved);
    if (f->buffer)
      fprintf(trace, "  cursor v0 remaining v1\n");
    for (int k = 0; k < e.nhot; k++)
      fprintf(trace, "  invariant 0x%llx in register %d\n", (unsigned long long)e.hot[k],
              e.hotreg[k]);
    for (int v = 0; v < f->slots; v++) {
      int r = home(&e, v);
      if (r < 0)
        fprintf(trace, "v%d stack +%d\n", v, (v - 6) * 8);
      else
        fprintf(trace, "v%d register %d\n", v, r);
    }
  }
  if (target == MX)
    save_regs(&e, 0);
  adjust(&e, 1);
  if (f->calls && target != MX)
    stack(&e, base + homes, ra, 1);
  if (target == MR)
    save_regs(&e, 0);
  for (int k = 0; k < e.nhot; k++)
    literal(&e, e.hotreg[k], e.hot[k]);
  if (target == MX && divides && f->argc >= 3)
    mov(&e, 11, 2); /* reserve rdx for div */
  for (int j = 0; j < f->len; j++) {
    const MInsn *i = f->code + j;
    offset[j] = (int)(e.p - out);
    if (trace) {
      static const char *const op[] = {
          "+",    "-",      "*",    "&",     "|",       "^",   "/",   "%",    "<<",
          ">>",   "==",     "!=",   "<",     "<=",      ">",   ">=",  "copy", "jz",
          "jump", "return", "load", "store", "advance", "map", "call"};
      fprintf(trace, "%04x line %d record %d %s", (unsigned)offset[j], i->line, j, op[i->op]);
      if (i->op == M_LOAD || i->op == M_STORE)
        fprintf(trace, " %d byte(s) at +%u", i->a.id, (unsigned)i->a.n);
      if (i->op == M_ADVANCE)
        fprintf(trace, " %u", (unsigned)i->a.n);
      if (i->op < M_RET || i->op == M_LOAD)
        fprintf(trace, " -> %s%d", i->op == M_JZ || i->op == M_JMP ? "record " : "v", i->dst);
      fputc('\n', trace);
    }

    if (i->op == M_CALL) {
      int tail = (links->options & MF_ALLOCATE) && j + 2 == f->len && !incoming[j + 1] &&
                 i[1].op == M_RET && i[1].a.id == i->dst;
      emit_call(&e, i, links, base, homes, tail ? 0 : live[j], tail);
      continue;
    }
    int len = f->len - j, r = -1, skip;
    if (i->op == M_AND && len >= 6 && len <= 8 && mode != MF_SIZE && !f->buffer && !e.frame &&
        !divides && (skip = reduce_loop(&e, f, j, trace))) {
      j += skip;
      continue;
    }
    if (f->buffer && i->op == M_JMP && i->dst < j &&
        latch(&e, f, j, offset, incoming, &jumps[nj], trace)) {
      if (jumps[nj].dest >= 0)
        nj++;
      continue;
    }
    if (f->buffer && mode != MF_SIZE && mode != MF_BALANCED && i->op == M_GE)
      group(&e, f, j, trace, choices ? use : NULL);
    if (i->op == M_ADVANCE) {
      advance(&e, (int)i->a.n, 0);
      continue;
    }
    if (i->op == M_LOAD || i->op == M_STORE) {
      int post = memory_access(&e, i, len > 1 && !incoming[j + 1], trace);
      j += post;
      continue;
    }
    if (i->op == M_SHL && target == MX && (straight || f->buffer) && len >= 4 && !incoming[j + 1] &&
        !incoming[j + 2] && paired(&e, i, len, f->buffer ? live + j : NULL, 0)) {
      if (trace)
        fprintf(trace, "  fused paired shifts\n");
      j += 2;
      continue;
    }
    if (fusion(&e, i, len, incoming + j)) {
      if (trace)
        fprintf(trace, "  fused arithmetic\n");
      r = 0;
    } else if (selection(&e, i, len, j, incoming + j)) {
      if (trace)
        fprintf(trace, "  conditional selection\n");
      r = home(&e, M_VARS);
    } else if (predicate(i))
      continue;
    if (r >= 0)
      j = f->len - 1;
    if (i->op == M_JMP && j && i[-1].op == M_RET && !incoming[j]) {
      if (trace)
        fprintf(trace, "  unreachable jump after return\n");
      continue;
    }
    if (r >= 0 || i->op == M_RET) {
      if (r < 0)
        r = source(&e, i->a, home(&e, M_VARS));
      mov(&e, target == MR ? 10 : 0, r);
      if (target == MR)
        save_regs(&e, 1);
      if (f->calls && target != MX)
        stack(&e, base + homes, ra, 0);
      adjust(&e, 0);
      if (target == MX)
        save_regs(&e, 1);
      ret_insn(&e);
    } else if (i->op == M_JZ || i->op == M_JMP) {
      jumps[nj++] = branch(&e, i, j, offset, trace);
    } else {
      int safe = (i->op == M_DIV || i->op == M_REM) && guarded(i, j, incoming);
      if (trace && safe)
        fprintf(trace, "  known nonzero divisor\n");
      if (choices && use[j])
        expand(&e, i, use[j] == 2 ? &models[MX].lea[i->b.n] : alternative(&e, i));
      else
        expression(&e, i, safe, trace);
    }
  }
  size_t size = (size_t)(e.p - out);
  for (int k = 0; k < nj; k++)
    patch(&e, jumps[k], offset);
  return size;
}
size_t fm_emit_ranked(const MProgram *f, enum MTarget target, Byte *out, FILE *trace,
                      enum MRank mode) {
  return f->calls ? 0 : emit_body(f, target, out, trace, mode, NULL);
}
/* Expand only complete, bounded straight-line call trees. The slot map
 * snapshots argument values, including aliases. Every write gets a fresh
 * definition, so a helper can never mutate its caller's binding. */
typedef struct {
  MProgram flat;
  const MModule *module;
  const Model *model;
  int visited, calls, work;
} Expansion;
static int expand_unit(Expansion *x, int id, int *map) {
  const MProgram *src = x->module->unit + id;
  MProgram *f = &x->flat;
  for (int j = 0; j < src->len; j++) {
    const MInsn *i = src->code + j;
    if (++x->visited > 64)
      return -1;
    if (i->op == M_CALL) {
      int args[M_VARS + 1];
      for (int k = 0; k < i->a.id; k++)
        args[k] = map[m_arg(i, k)];
      x->calls++;
      int result = expand_unit(x, i->b.id, args);
      if (result < 0)
        return -1;
      map[i->dst] = result;
      continue;
    }
    int op = i->op;
    if (op == M_RET && j + 1 != src->len)
      return -1;
    if ((op == M_RET || op == M_COPY) && i->a.id >= 0) {
      int a = map[i->a.id];
      if (op == M_RET)
        return a;
      map[i->dst] = a;
      continue;
    }
    if (op == M_RET)
      op = M_COPY;
    if (f->slots >= M_VARS || (op > M_XOR && op != M_SHL && op != M_SHR && op != M_COPY))
      return -1;
    MInsn *o = &f->code[f->len];
    *o = *i;
    o->op = op;
    o->dst = f->slots++;
    if (o->a.id >= 0) {
      o->a.id = map[o->a.id];
      f->last[o->a.id] = (Byte)f->len;
    }
    if (op != M_COPY) {
      if (o->b.id >= 0) {
        o->b.id = map[o->b.id];
        f->last[o->b.id] = (Byte)f->len;
      } else {
        f->literal_rhs = 1;
        if (op == M_MUL && o->a.id >= 0 && o->b.n < 64)
          f->factors |= UINT64_C(1) << o->b.n;
      }
    }
    Weight w = x->model->op[op <= M_XOR ? op : op == M_COPY ? 7 : 6];
    x->work += w.latency + w.uops;
    f->last[o->dst] = (Byte)f->len++;
    if (i->op == M_RET)
      return o->dst;
    map[i->dst] = o->dst;
  }
  return -1;
}

/* Color the expanded live intervals across former call boundaries. Reuse
 * a dying left input on destructive machines. The same scan bounds pressure
 * for both policies. Only the allocation policy installs these colors. */
static int color_flat(const MProgram *f, enum MTarget target, int *colors) {
  int cap = target == MX ? 6 : 13, until[13] = {0};
  static const int extra[2][7] = {{6, 7, 11, 12, 13, 14, 15}, {16, 17, 7, 28, 29, 30, 31}};
  int slot[M_VARS];
  for (int k = 0; k < f->argc; k++) {
    slot[k] = k;
    colors[k] = arg_reg(target, k);
    until[k] = f->last[k];
  }
  int peak = f->argc;
  for (int j = 0; j < f->len - 1; j++) {
    const MInsn *i = &f->code[j];
    int a = i->a.id, d = i->dst;
    int k = (a >= 0 && f->last[a] == j) ? slot[a] : 0;
    while (k < cap && until[k] > j)
      k++;
    if (k == cap)
      return -1;
    slot[d] = k;
    colors[d] = k < 6 ? arg_reg(target, k) : extra[target - MA][k - 6];
    until[k] = f->last[d];
    if (k >= peak)
      peak = k + 1;
  }
  return peak;
}
static int flatten(Expansion *x, const MModule *m, enum MTarget target, enum MRank mode,
                   int *colors) {
  const MProgram *entry = &m->unit[m->count - 1];
  if (!entry->calls)
    return 0;
  MProgram *f = &x->flat;
  x->module = m;
  x->model = &models[target];
  x->work = x->calls = x->visited = 0;
  f->len = f->calls = f->buffer = f->divides = f->literal_rhs = 0;
  f->straight = 1;
  f->factors = 0;
  f->argc = f->slots = entry->argc;
  int map[M_VARS + 1];
  for (int k = 0; k < f->argc; k++) {
    map[k] = k;
    f->last[k] = 0;
  }
  int result = expand_unit(x, m->count - 1, map);
  if (result < 0)
    return 0;
  f->last[result] = (Byte)f->len;
  f->code[f->len++] =
      (MInsn){.op = M_RET, .a = {result, 0}, .line = entry->code[entry->len - 1].line};
  memset(f->incoming, 0, (size_t)f->len);
  memcpy(f->name, entry->name, strlen(entry->name) + 1);
  int pressure = color_flat(f, target, colors);
  /* Budget in latency + uop units. Credit one frame and at most four
   * eliminated calls. Charge extra for using more than four homes. */
  int credit = 32 + 16 * (x->calls < 4 ? x->calls : 4);
  int cost = x->work + 2 * (pressure > 4 ? pressure - 4 : 0);
  return pressure >= 0 && (mode == MF_SIZE || cost <= credit);
}
static size_t direct_module(const MModule *m, enum MTarget target, Byte *out, FILE *trace,
                            enum MRank mode, unsigned options) {
  Links links;
  links.count = 0;
  links.options = options;
  links.colors = NULL;
  unsigned needed = 1u << (m->count - 1);
  size_t n = 0;
  /* Reverse definition order gives an entry at offset zero and forward-only
   * displacements. Even a full module fits the shortest reach (RV JAL). */
  for (int k = m->count - 1; k >= 0; k--) {
    if (!(needed & (1u << k)))
      continue;
    int first = links.count;
    links.start[k] = out + n;
    n += emit_body(&m->unit[k], target, out + n, trace, mode, &links);
    for (int j = first; j < links.count; j++)
      needed |= 1u << links.fix[j].id;
  }
  for (int k = 0; k < links.count; k++) {
    Emit e;
    e.p = links.fix[k].p;
    uint32_t d = (uint32_t)(links.start[links.fix[k].id] - e.p);
    if (target == MX)
      word(&e, d - 4);
    else if (target == MA)
      word(&e, 0x94000000u | (d >> 2));
    else
      word(&e, 0xef | ((d & 0x7fe) << 20) | ((d & 0x800) << 9) | (d & 0xff000));
  }
  return n;
}

#include "function_diamond.h"
size_t fm_emit_module_opts(const MModule *m, enum MTarget target, Byte *out, FILE *trace,
                           enum MRank mode, unsigned options) {
  Expansion x;
  int colors[M_VARS];
  if ((options & MF_INLINE) && flatten(&x, m, target, mode, colors)) {
    Links links;
    links.colors = (options & MF_ALLOCATE) ? colors : NULL;
    links.options = options;
    if (mode == MF_SIZE || mode == MF_BALANCED) {
      Byte small[M_BYTES];
      size_t candidate = emit_body(&x.flat, target, small, NULL, mode, &links);
      size_t direct = direct_module(m, target, out, NULL, mode, options);
      if (candidate > direct + (mode == MF_BALANCED ? direct / 8 : 0))
        return trace ? direct_module(m, target, out, trace, mode, options) : direct;
      if (!trace) {
        memcpy(out, small, candidate);
        return candidate;
      }
    }
    if (trace)
      fprintf(trace, "inline %d calls, weighted work %d\n", x.calls, x.work);
    return emit_body(&x.flat, target, out, trace, mode, &links);
  }
  if (options & MF_DIAMOND) {
    if (mode == MF_SIZE || mode == MF_BALANCED) {
      Byte candidate[M_BYTES];
      size_t n = loop_candidate(m, target, candidate, NULL, mode, options);
      if (n) {
        size_t base = direct_module(m, target, out, NULL, mode, options);
        if (n <= base) {
          if (trace)
            return loop_candidate(m, target, out, trace, mode, options);
          memcpy(out, candidate, n);
          return n;
        }
        if (!trace)
          return base;
      }
    } else {
      size_t n = loop_candidate(m, target, out, trace, mode, options);
      if (n)
        return n;
    }
  }
  return direct_module(m, target, out, trace, mode, options);
}
size_t fm_emit_module(const MModule *m, enum MTarget target, Byte *out, FILE *trace,
                      enum MRank mode) {
  return fm_emit_module_opts(m, target, out, trace, mode,
                             MF_INLINE | MF_ALLOCATE | MF_DIAMOND | MF_SELECT | MF_LATCH | MF_FACTOR | MF_PAIR | MF_LEAF | MF_CHAIN);
}
int fm_function_main(int argc, char **argv) {
  int trace = 0, ranked = 0;
  enum MRank mode = MF_SPEED;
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
    else if (!strcmp(argv[i], "--rank") && !ranked && i + 1 < argc) {
      const char *arg = argv[++i];
      ranked = 1;
      if (!strcmp(arg, "size"))
        mode = MF_SIZE;
      else if (!strcmp(arg, "balanced"))
        mode = MF_BALANCED;
      else if (!strcmp(arg, "latency") || !strcmp(arg, "cost"))
        mode = MF_LATENCY;
      else if (!strcmp(arg, "throughput"))
        mode = MF_THROUGHPUT;
      else if (strcmp(arg, "speed"))
        goto usage;
    } else if (!strcmp(argv[i], "-o") && i + 1 < argc && !path)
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
  MModule m;
  int module = !strncmp(src, "module\n", 7);
  int err = module ? m_parse_module(src, &m) : m_parse(src, &f);
  free(src);
  if (err) {
    fprintf(stderr, "%s:%d: invalid meaning statement, scope or program limit\n", argv[1], err);
    return 1;
  }
  Byte out[M_MODULE_BYTES];
  size_t n = module ? fm_emit_module(&m, target, out, trace ? stderr : NULL, mode)
                    : fm_emit_ranked(&f, target, out, trace ? stderr : NULL, mode);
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
  fprintf(stderr, "usage: fiatm synth --target x64|a64|rv64im FILE [--rank "
                  "speed|size|balanced|latency|throughput] [--trace] [-o RAW]\n");
  return 2;
}
#include "dag.h"

/* Use the register layout of the proven variable-shift cover. Reject any
 * change to its operand convention instead of silently patching new bytes. */
unsigned fm_shift_form(unsigned target, int op, int d, int lhs, int rhs, unsigned char *out) {
  if (target > MR || op <= 0 || op > DAG_COUNT)
    return 0;
  const DagCover *p = &dag_ops[op - 1].cover[target];
  if (p->steps != 1 || p->flip)
    return 0;
  if (target == MX) {
    if (d != lhs || rhs != 1 || p->length != 3 || p->data[0] != 0x48 ||
        p->data[1] != 0xd3 || (p->data[2] & 0xc7) != 0xc0)
      return 0;
    out[0] = p->data[0] | (d >> 3);
    out[1] = p->data[1];
    out[2] = p->data[2] | (d & 7);
    return 3;
  }
  const Pattern *layout = &patterns[target][M_ADD];
  unsigned a = target == MA ? 9 : 5, b = a + 1;
  uint32_t mask = (31u << layout->dst) | (31u << layout->lhs) | (31u << layout->rhs);
  uint32_t bits;
  memcpy(&bits, p->data, sizeof bits);
  if (p->length != 4 || (bits & mask) != ((a << layout->dst) | (a << layout->lhs) |
                                          (b << layout->rhs)))
    return 0;
  bits = (bits & ~mask) | ((unsigned)d << layout->dst) | ((unsigned)lhs << layout->lhs) |
         ((unsigned)rhs << layout->rhs);
  memcpy(out, &bits, sizeof bits);
  return 4;
}
