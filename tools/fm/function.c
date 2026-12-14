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
  int frame;
  int regs[M_VARS + 1];
  const MInsn *end;
  unsigned free_regs, cached;
  uint64_t constants[12];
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
  static const int bank[3][13] = {{7, 6, 11, 1, 8, 9, 10},
                                  {0, 1, 2, 3, 4, 5, 6, 7, 11, 12, 13, 14, 15},
                                  {10, 11, 12, 13, 14, 15, 16, 17, 7, 28, 29, 30, 31}};
  int cap = e->t == MX ? 6 : 13;
  e->regs[M_VARS] = e->t == MX ? 0 : e->t == MA ? 8 : 5;
  for (int i = 0; i < f->slots; i++)
    e->regs[i] = i < cap ? bank[e->t][i] : -1;
  int spills = f->slots > cap ? f->slots - cap : 0;
  if (spills || (e->t == MX && f->slots > f->argc)) {
    /* With no literal RHS and no spills, r10 is never needed by source().
     * If the enlarged bank overflows, retry with the scratch reserved. */
    int borrow = e->t == MX && spills;
    int last[M_VARS + 1] = {0}, until[13] = {0};
    for (int j = 0; j < f->len; j++) {
      const MInsn *i = &f->code[j];
      if (i->op == M_JZ || i->op == M_JMP)
        goto finish;
      if (i->op < M_COPY && i->b.id < 0)
        borrow = 0;
      if (i->op != M_RET)
        last[i->dst] = j;
      if (i->a.id >= 0)
        last[i->a.id] = j;
      if (i->op < M_COPY && i->b.id >= 0)
        last[i->b.id] = j;
    }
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
    word(e,
         0xd3400000u | ((left ? (64 - k) % 64 : k) << 16) | ((left ? 63 - k : 63) << 10) | (a << 5) | d);
  else
    word(e, (left ? 0x1013 : 0x5013) | (k << 20) | (a << 15) | (d << 7));
}
static int fold_immediate(Emit *e, const MInsn *i, int d, int a, FILE *trace) {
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
      int b = e->end && i->b.id < 0 ? rhs_literal(e, i)
                                    : source(e, i->b,
                                             e->t == MX   ? 10
                                             : e->t == MA ? 9
                                                          : 6);
      if (op <= M_XOR) {
        const Pattern *p = &patterns[e->t][op];
        uint32_t bits = p->base;
        if (e->t == MX) {
          bits |= ((uint32_t)(d & 7) << p->dst) | ((uint32_t)(d >> 3) << p->lhs);
          bits |= ((uint32_t)(b & 7) << p->rhs) | ((uint32_t)(b >> 3) << p->extension);
          for (int j = 0; j < p->width; j++, bits >>= 8)
            byte(e, bits);
        } else {
          word(e, bits | ((uint32_t)d << p->dst) | ((uint32_t)a << p->lhs) | ((uint32_t)b << p->rhs));
        }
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
static Jump branch(Emit *e, const MInsn *i, int j, const int *offset, FILE *trace) {
  int cond = i->op == M_JZ;
  int op = M_NE, a = 0, b = 0, test = 1;
  Edge edge = {0, 0};
  if (cond) {
    MValue value = i->a;
    if (value.id == M_VARS && predicate(i - 1)) {
      op = i[-1].op;
      value = i[-1].a;
      test = zero_test(i - 1);
      if (!test)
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
  Jump jump = {0, i->dst, REL32, 0};
  if (e->t == MX) {
    if (cond)
      rr(e, test ? 0x85 : 0x39, a, test ? a : b);
    /* The x64 worst case per record is two movabs, a guarded divide
     * and a spill (< 56 bytes). Backward distances are already known. */
    int small;
    if (i->dst > j) {
      int bound = 0;
      for (int k = 1; k < i->dst - j && bound <= 127; k++) {
        int code = i[k].op;
        bound += code == M_JMP ? 5 : code == M_COPY ? 18 : 56;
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
        word(e, 0xeb00001fu | (a << 5) | (b << 16));
        jump.bits = 0x54000000u | edge.condition;
      }
    }
  } else {
    jump.kind = R_JAL;
    if (cond) {
      jump.bits = 0x63 | (edge.condition << 12) | (a << 15) | (b << 20);
      /* JZ edges always point forward. Each record fits 128 bytes.
       * For distant targets invert the branch and skip one JAL. */
      if (i->dst - j <= 31)
        jump.kind = R_BRANCH;
      else
        word(e, (jump.bits ^ 0x1000u) | 0x400u);
    }
  }
  jump.where = (int)(e->p - e->base);
  e->p += jump.kind == REL8 ? 1 : 4;
  return jump;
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
    word(e, 0x6f | ((d & 0x100000) << 11) | ((d & 0x7fe) << 20) | ((d & 0x800) << 9) | (d & 0xff000));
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
    if (i[1].dst != j + 4 || i[2].op != M_RET || (first = reg(e, i[2].a.id)) < 0 || i[3].op != M_JMP ||
        i[3].dst != j + 7 || in[1] || in[2] || in[3] || in[4] != 1 || !comparable(e, i + 4))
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
static int paired(Emit *e, const MInsn *i, int len) {
  if (len < 4 || i[1].op != M_SHR || i[2].op != M_OR || i[0].a.id != i[1].a.id ||
      i[0].dst == i[1].a.id || i[0].dst == i[1].dst || i[2].a.id != i[0].dst || i[2].b.id != i[1].dst ||
      i[0].b.n >= 64)
    return 0;
  const ShiftPair *p = &pairs[i[0].b.n];
  int a = reg(e, i[0].a.id), d = home(e, i[2].dst);
  if (!p->base || p->right != i[1].b.n || a < 0 || d < 0 || !dead_after(i + 2, len - 2, i[0].dst) ||
      !dead_after(i + 2, len - 2, i[1].dst))
    return 0;
  mov(e, d, a);
  word(e, p->base | (d >> 3) | ((d & 7) << 16));
  return 1;
}
size_t fm_emit_function(const MProgram *f, enum MTarget target, Byte *out, FILE *trace) {
  Emit e;
  e.base = e.p = out;
  e.t = target;
  allocate(&e, f);
  int offset[M_CODE], nj = 0;
  Jump jumps[M_CODE];
  Byte incoming[M_CODE] = {0};
  int divides = 0, straight = 1;
  for (int j = 0; j < f->len; j++) {
    const MInsn *i = &f->code[j];
    divides |= i->op == M_DIV || i->op == M_REM;
    if (i->op == M_JMP || i->op == M_JZ) {
      incoming[i->dst]++;
      straight = 0;
    }
  }
  if (target == MX && !divides)
    for (int v = 0; v < f->slots; v++)
      if (e.regs[v] == 11)
        e.regs[v] = 2;
  e.end = NULL;
  if (target == MX && straight && !divides && !e.frame && f->len >= 4) {
    e.free_regs = (1u << 11) | (1u << 9) | (1u << 8) | (1u << 7) | (1u << 6) | (1u << 2) | (1u << 1);
    e.cached = 0;
    for (int v = 0; v < f->slots; v++)
      e.free_regs &= ~(1u << e.regs[v]);
    e.end = f->code + f->len;
  }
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
  if (target == MX && divides && f->argc >= 3)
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

    int len = f->len - j, r = -1;
    if (i->op == M_SHL && straight && target == MX && paired(&e, i, len)) {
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
      adjust(&e, 0);
      if (target == MX)
        byte(&e, 0xc3);
      else
        word(&e, target == MA ? 0xd65f03c0u : 0x8067);
    } else if (i->op == M_JZ || i->op == M_JMP) {
      jumps[nj++] = branch(&e, i, j, offset, trace);
    } else {
      int safe = (i->op == M_DIV || i->op == M_REM) && guarded(i, j, incoming);
      if (trace && safe)
        fprintf(trace, "  known nonzero divisor\n");
      expression(&e, i, safe, trace);
    }
  }
  size_t size = (size_t)(e.p - out);
  for (int k = 0; k < nj; k++)
    patch(&e, jumps[k], offset);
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
