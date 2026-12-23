/* Included once by function.c. Trace the two outcomes of a pure helper
 * into fresh value slots. The only observable effect is its return value.
 * Slot 0 holds the carried input. Slots 1..5 never alias the input, other
 * results, expression scratch or the countdown. */
enum { D_LIMIT = 5 };
typedef struct {
  MInsn code[D_LIMIT];
  unsigned induce;
  FILE *log;
  int len, split, join, pred, yes, no, work;
} Diamond;

static int diamond_def(Diamond *d, const MInsn *i, int *map, const Model *model) {
  int op = i->op == M_RET ? M_COPY : i->op;
  if (op == M_COPY && i->a.id >= 0)
    return map[i->a.id];
  if (d->len == D_LIMIT || op > M_COPY || op == M_DIV || op == M_REM)
    return -1;
  MInsn *o = &d->code[d->len++];
  *o = *i;
  o->op = op;
  o->dst = d->len;
  if (o->a.id >= 0)
    o->a.id = map[o->a.id];
  if (op < M_COPY && o->b.id >= 0)
    o->b.id = map[o->b.id];
  Weight w = op <= M_XOR                  ? model->op[op]
             : op == M_COPY               ? model->op[7]
             : op == M_SHL || op == M_SHR ? model->op[6]
                                          : (Weight){1, 1};
  d->work += w.latency + w.uops;
  return o->dst;
}
static int diamond_path(Diamond *d, const MProgram *f, int pc, int *map, const Model *model) {
  while (pc < f->len) {
    const MInsn *i = f->code + pc++;
    if (i->op == M_JMP) {
      if (i->dst < pc)
        return -1;
      pc = i->dst;
      continue;
    }
    int v = diamond_def(d, i, map, model);
    if (i->op == M_RET || v < 0)
      return v;
    map[i->dst] = v;
  }
  return -1;
}
static int diamond_plan(Diamond *d, const MProgram *f, enum MTarget t) {
  if (f->argc != 1 || f->calls || f->len > 16)
    return 0;
  int map[M_VARS + 1] = {0}, other[M_VARS + 1];
  d->work = d->len = 0;
  for (int j = 0; j < f->len; j++) {
    const MInsn *i = f->code + j;
    if (i->op == M_JZ) {
      if (i->a.id < 0)
        return 0;
      d->pred = map[i->a.id];
      d->split = d->len;
      memcpy(other, map, sizeof map);
      d->yes = diamond_path(d, f, j + 1, map, &models[t]);
      d->join = d->len;
      d->no = diamond_path(d, f, i->dst, other, &models[t]);
      return d->yes >= 0 && d->no >= 0;
    }
    if (i->op > M_COPY)
      return 0;
    int v = diamond_def(d, i, map, &models[t]);
    if (v < 0)
      return 0;
    map[i->dst] = v;
  }
  return 0;
}
static int diamond_dead(const Diamond *d, int from, int id) {
  if (id == d->yes || id == d->no)
    return 0;
  for (int k = from; k < d->len; k++) {
    const MInsn *i = d->code + k;
    if (i->a.id == id || (i->op < M_COPY && i->b.id == id))
      return 0;
  }
  return 1;
}
/* Every generated row has ten encodings: the two ABI input slots
 * crossed with the five non-aliasing destination homes above. */
typedef struct {
  Byte width, size, shift;
  uint64_t base[10][2];
} Induced;
#include "function_induce.h"

static int induced_cover(Emit *e, const Diamond *d, int k, int end) {
  const MInsn *i = d->code + k;
  if (!d->induce || i->a.id != 0 || i->op > M_SHR || i->b.id >= 0)
    return 0;
  int row = -1, n = 1;
  uint64_t value;
  if ((d->induce & MF_CHAIN) && k + 1 < end && i[1].op <= M_SHR && i[1].a.id == i->dst &&
      i[1].b.id < 0 && i->dst != d->pred && diamond_dead(d, k + 2, i->dst)) {
    row = induced_match(e->t, i->op, i[1].op, i->b.n, i[1].b.n, &value);
    if (row >= 0)
      n = 2;
  }
  if (row < 0 && (d->induce & MF_LEAF))
    row = induced_match(e->t, i->op, M_COPY, i->b.n, 0, &value);
  if (row < 0)
    return 0;
  const Induced *r = encodings + row;
  int dst = i[n - 1].dst;
  int slot = 5 * (home(e, 0) == arg_reg(e->t, 1)) + dst - 1;
  if (d->log)
    fprintf(d->log, "  induced row %d nodes %d slot %d\n", row, n, slot);
  if (r->width == 32) {
    int wide = value + 128 > 255;
    uint64_t bits = r->base[slot][wide];
    for (int j = 1; j < r->size; j++, bits >>= 8)
      byte(e, bits);
    if (wide)
      word(e, (uint32_t)value);
    else
      byte(e, (Byte)value);
  } else {
    word(e, (uint32_t)(r->base[slot][0] | (value << r->shift)));
  }
  return n;
}

/* Which representative did the generated composition table prove?
 * Only a literal test and a single conditional update of the carried
 * input qualify. The arms may be interchanged. */
static int iteration_class(const Diamond *d) {
  const MInsn *p = d->code, *u = p + 1;
  if (d->len != 2 || d->split != 1 || d->pred != 1 || p->op < M_EQ || p->op > M_GE ||
      p->a.id != 0 || p->b.id >= 0 || u->a.id != 0 || u->b.id >= 0 || u->op > M_SHR)
    return 0;
  int flip = d->join == 1;
  if (d->yes != (flip ? 0 : 2) || d->no != (flip ? 2 : 0))
    return 0;
  return iteration[p->op - M_EQ][u->op][flip];
}

static void diamond_ops(Emit *e, const Diamond *d, int begin, int end) {
  for (int k = begin; k < end; k++) {
    const MInsn *i = d->code + k;
    int used = induced_cover(e, d, k, end);
    if (used) {
      k += used - 1;
      continue;
    }
    /* Extend a discovered LEA cover by a signed displacement only when
     * the multiply has no other consumer. */
    if (e->t == MX && i->op == M_MUL && i->a.id >= 0 && i->b.id < 0 && i->b.n < 10 &&
        models[MX].lea[i->b.n].seed && k + 1 < end && i[1].op == M_ADD && i[1].a.id == i->dst &&
        i[1].b.id < 0 && i[1].b.n <= 127 && i->dst != d->pred && diamond_dead(d, k + 2, i->dst)) {
      MInsn fused = *i;
      fused.dst = i[1].dst;
      expand(e, &fused, &models[MX].lea[i->b.n]);
      e->p[-1] = (Byte)i[1].b.n;
      k++;
    } else
      expression(e, i, 0, NULL);
  }
}

/* Local control transfers. At most five definitions plus a prologue fit
 * comfortably in RV branch range. Reserve near x64 branches until patched. */
static Jump local_edge(Emit *e, int cond, int r, int nonzero) {
  MInsn edge = {0};
  /* A conservative distance requests a near x64 jump, short RV edge. */
  int offset = -256;
  int op = nonzero ? M_EQ : M_NE;
  return encode_branch(e, &edge, 0, &offset, cond, op, r, 0, 1, 0, false_edge[e->t][op - M_EQ]);
}
static void bind_local(Emit *e, Jump j, Byte *target) {
  int offset = (int)(target - e->base);
  Byte *end = e->p;
  patch(e, j, &offset);
  e->p = end;
}
static void diamond_body(Emit *e, const Diamond *d, int select, int result) {
  int state = home(e, 0), p = home(e, d->pred), y = home(e, d->yes), n = home(e, d->no);
  const MInsn *test = d->code;
  int flags = select && e->t == MX && d->split == 1 && d->pred == 1 && test->a.id == 0 &&
              test->b.id < 0 && diamond_dead(d, 1, 1);
  int mask = flags && test->op == M_AND && test->b.n < 256;
  int cmp = flags && test->op >= M_EQ && test->op <= M_GE && test->b.n <= INT32_MAX;
  if (!mask && !cmp)
    diamond_ops(e, d, 0, d->split);
  if (!select) {
    Jump skip = local_edge(e, 1, p, 0);
    diamond_ops(e, d, d->split, d->join);
    mov(e, state, y);
    Jump end = local_edge(e, 0, 0, 0);
    bind_local(e, skip, e->p);
    diamond_ops(e, d, d->join, d->len);
    mov(e, state, n);
    bind_local(e, end, e->p);
    return;
  }
  diamond_ops(e, d, d->split, d->join);
  diamond_ops(e, d, d->join, d->len);
  if (e->t == MX) {
    if (mask) {
      byte(e, 0x40);
      byte(e, 0xf6);
      byte(e, 0xc0 | state);
      byte(e, test->b.n);
    } else if (cmp) {
      byte(e, 0x48);
      int small = test->b.n <= 127;
      byte(e, small ? 0x83 : 0x81);
      byte(e, 0xf8 | state);
      if (small)
        byte(e, test->b.n);
      else
        word(e, (uint32_t)test->b.n);
    } else
      rr(e, 0x85, p, p);
    /* A tied true arm must keep the input until CMOV consumes it. */
    int invert = y == result, src = invert ? n : y;
    mov(e, result, invert ? y : n);
    static const int inverse[] = {M_NE, M_EQ, M_GE, M_GT, M_LE, M_LT};
    int op = cmp ? test->op : M_NE;
    if (invert)
      op = inverse[op - M_EQ];
    const Select *s = &selects[MX][op - M_EQ];
    word(e, s->base | (src >> 3) | ((uint32_t)(src & 7) << 24) | ((uint32_t)result << 27));
  } else if (e->t == MA) {
    word(e, 0xf100001fu | (p << 5));
    word(e, selects[MA][M_NE - M_EQ].base | result | (y << 5) | (n << 16));
  } else {
    /* mask = -(0 <u predicate). Choose between two full-width values. */
    word(e, 0x3033 | (p << 20) | (5 << 7));
    alu(e, M_SUB, 5, 0, 5);
    alu(e, M_XOR, 6, y, n);
    alu(e, M_AND, 6, 6, 5);
    alu(e, M_XOR, result, n, 6);
  }
}

/* A split with one definition on one side and two on the other.
 * Each arm is an expression tree over the original state and literals.
 * Match values, never variable names. The table indexes equalities
 * discharged by function_factor.py for arbitrary subterms. */
enum { F_CONSTANT = 1, F_LITERAL = 2, F_TIED = 4 };
static const struct {
  int forms, neutral;
} factor_rules[M_SHR + 1] = {
#include "function_factor.h"
};
typedef struct {
  Diamond inner;
  MInsn after;
  int kind;
  uint64_t yes, no;
} Factor;

static int factor_op(const MInsn *i) { return i->op <= M_XOR || i->op == M_SHL || i->op == M_SHR; }
static int factor_plan(const Diamond *d, Factor *f) {
  if (d->split != 1 || d->pred != 1 || d->len != 4 || (d->join != 2 && d->join != 3) ||
      d->yes != d->join || d->no != 4)
    return 0;
  int first = d->join == 3;
  const MInsn *a = d->code + (first ? 1 : 2), *b = a + 1, *s = d->code + (first ? 3 : 1);
  if (!factor_op(a) || !factor_op(b) || !factor_op(s) || a->a.id > 0 || a->b.id > 0 ||
      b->a.id != a->dst || s->a.id != 0)
    return 0;
  int forms = factor_rules[b->op].forms;
  int same = a->op == s->op && a->a.id == 0 && a->b.id == s->b.id &&
             (a->b.id == 0 || (a->b.id < 0 && a->b.n == s->b.n));
  f->inner = *d;
  f->after = *b;
  f->after.dst = f->after.a.id = 0;
  if (same && b->op <= M_XOR && b->b.id < 0 && (forms & F_CONSTANT)) {
    uint64_t neutral = (uint64_t)factor_rules[b->op].neutral;
    f->yes = first ? b->b.n : neutral;
    f->no = first ? neutral : b->b.n;
    f->inner.join = f->inner.len = 1;
    f->inner.yes = 4;
    f->inner.no = 5;
    f->after = *a;
    f->after.dst = 0;
    return F_CONSTANT;
  }
  if (b->op != s->op)
    return 0;
  int tied = b->b.id == a->dst && s->b.id == 0;
  int literal = b->b.id < 0 && s->b.id < 0 && b->b.n == s->b.n;
  if (!(forms & (tied ? F_TIED : literal ? F_LITERAL : 0)))
    return 0;
  f->inner.code[1] = *a;
  f->inner.code[1].dst = 2;
  f->inner.yes = first ? 2 : 0;
  f->inner.no = first ? 0 : 2;
  f->inner.join = first ? 2 : 1;
  f->inner.len = 2;
  if (tied)
    f->after.b.id = 0;
  return tied ? F_TIED : F_LITERAL;
}

static void factor_body(Emit *e, const Diamond *d, const Factor *f, int select) {
  int a = home(e, 0), tmp = home(e, 1);
  if (!f->kind) {
    diamond_body(e, d, select, a);
    return;
  }
  diamond_body(e, &f->inner, 1, f->kind == F_CONSTANT ? tmp : a);
  expression(e, &f->after, 0, NULL);
  if (f->kind == F_CONSTANT)
    alu(e, d->code[d->join == 3 ? 2 : 3].op, a, a, tmp);
}

/* ceil(n/2) without overflow. Odd counts enter slot two on the first
 * trip only. The original zero guard dominates both entry points. */
static Jump pair_entry(Emit *e, int c) {
  int odd = home(e, 1);
  if (e->t == MX) {
    mov(e, odd, c);
    byte(e, 0x48);
    byte(e, 0x83);
    byte(e, 0xe0 | odd);
    byte(e, 1);
  } else if (e->t == MA)
    word(e, 0x92400000u | (c << 5) | odd);
  else
    word(e, 0x107013 | (c << 15) | (odd << 7));
  shift(e, c, c, 0, PAIR_SHIFT);
  alu(e, PAIR_OP, c, c, odd);
  return local_edge(e, 1, odd, 1);
}

/* Compare the expected saved latches with setup and footprint.
 * The mean of a masked uniform count is mask/2. Each pair saves one
 * decrement and one branch. Cap the estimate for unknown
 * data distributions and decline unbounded or sparse masks. */
static int prefer_pair(const MInsn *start, int n, int count, const Model *model, int work) {
  uint64_t mask = UINT64_MAX;
  for (int k = 0; k < n; k++)
    if (start[k].dst == count)
      mask &= start[k].b.n;
  if (mask == UINT64_MAX || (mask & (mask + 1)))
    return 0;
  unsigned saved = (unsigned)(mask > 63 ? 63 : mask) / 4;
  unsigned setup = model->op[M_AND].uops + model->op[6].uops + model->op[PAIR_OP].uops + 3;
  return saved * (model->op[M_SUB].uops + 1) > setup + (unsigned)work / 4;
}

/* Recognize the edges and data dependencies of a terminal countdown.
 * No external entry, side exit or counter read by the helper is allowed. */
static size_t loop_candidate(const MModule *m, enum MTarget t, Byte *out, FILE *trace,
                             enum MRank mode, unsigned flags) {
  const MProgram *f = &m->unit[m->count - 1];
  if (!f->calls)
    return 0;
  const MInsn *first = f->code;
  int once = f->argc == 1 && f->len == 2 && first->op == M_CALL && first->a.id == 1 &&
             m_arg(first, 0) == 0 && first[1].op == M_RET && first[1].a.id == first->dst;
  if (!once && (f->argc != 2 || f->len < 5 || f->len > 8))
    return 0;
  int j = 0;
  while (j < 2 && f->code[j].op == M_AND) {
    const MInsn *i = f->code + j++;
    if (i->dst >= 2 || i->a.id != i->dst || i->b.id >= 0)
      return 0;
  }
  const MInsn *h = f->code + j;
  int len = f->len - j;
  int count = 1, state = 0;
  if (!once) {
    if ((len != 5 && len != 6) || h->op != M_JZ || h->dst != j + 4 || h[1].op != M_CALL ||
        h[1].a.id != 1 || h[2].op != M_SUB || h[3].op != M_JMP || h[3].dst != j ||
        h[len - 1].op != M_RET)
      return 0;
    count = h->a.id;
    state = h[1].dst;
    if (count < 0 || count >= 2 || state != 1 - count || m_arg(h + 1, 0) != state ||
        h[2].dst != count || h[2].a.id != count || h[2].b.id >= 0 || h[2].b.n != 1)
      return 0;
    if (len == 5
            ? h[4].a.id != state
            : (h[4].op != M_AND || h[4].a.id != state || h[4].b.id >= 0 || h[5].a.id != h[4].dst))
      return 0;
  }
  Diamond d;
  const MInsn *call = once ? first : h + 1;
  if (!diamond_plan(&d, &m->unit[call->b.id], t))
    return 0;
  d.induce = flags & (MF_LEAF | MF_CHAIN);
  d.log = trace;
  int stable = !once && (flags & MF_CHAIN) && iteration_class(&d) == 2;
  if (stable && trace)
    fprintf(trace, "  stable after first step\n");
  int select = (flags & MF_SELECT) && d.work <= 16 && (mode != MF_SIZE || t != MR);
  int latch = (flags & MF_LATCH) != 0;
  if (trace)
    fprintf(trace, "inline diamond %s %s work %d\n", select ? "select" : "branch",
            once    ? "once"
            : latch ? "latch"
                    : "header",
            d.work);
  Emit e = {.p = out, .base = out, .t = t};
  int a = arg_reg(t, state), c = arg_reg(t, count);
  e.regs[M_VARS] = t == MX ? 0 : t == MA ? 8 : 5;
  for (int k = 0; k < 2; k++)
    e.regs[k] = arg_reg(t, k);
  for (int k = 0; k < j; k++)
    expression(&e, f->code + k, 0, NULL);
  e.regs[0] = a;
  for (int k = 1; k <= D_LIMIT; k++)
    e.regs[k] = t == MX ? (int[]){0, 2, 1, 8, 9, 11}[k] : arg_reg(t, 0) + 1 + k;
  if (once) {
    diamond_body(&e, &d, select, a);
    mov(&e, t == MR ? 10 : 0, a);
    ret_insn(&e);
    return (size_t)(e.p - out);
  }
  Factor plan;
  plan.kind = select && (flags & MF_FACTOR) ? factor_plan(&d, &plan) : 0;
  int pair = !stable && latch && select && (flags & MF_PAIR) && mode != MF_SIZE &&
             ((flags & MF_FORCE_PAIR) || prefer_pair(first, j, count, &models[t], d.work));
  if (trace)
    fprintf(trace, "  factor %d lanes %d\n", plan.kind, 1 + pair);
  if (plan.kind == F_CONSTANT) {
    literal(&e, home(&e, 4), plan.yes);
    literal(&e, home(&e, 5), plan.no);
  }
  Byte *head = e.p;
  Jump exit = local_edge(&e, 1, c, 0);
  Jump skip = {0};
  if (pair)
    skip = pair_entry(&e, c);
  Byte *body = e.p;
  factor_body(&e, &d, &plan, select);
  if (pair) {
    bind_local(&e, skip, e.p);
    size_t size = (size_t)(e.p - body);
    memcpy(e.p, body, size);
    e.p += size;
  }
  /* Once the counter is masked, the kth copy is needed iff count > k.
   * Select bodies have no control transfers and preserve the counter. */
  uint64_t bound = UINT64_MAX;
  if (t == MX && select && latch && !stable && !pair && mode == MF_SPEED && (flags & MF_CHAIN))
    for (int k = 0; k < j; k++)
      if (first[k].dst == count)
        bound &= first[k].b.n;
  size_t width = (size_t)(e.p - body);
  if (bound <= 7 && width * bound <= 224) {
    Jump done[7];
    for (int k = 1; k < (int)bound; k++) {
      byte(&e, 0x83);
      byte(&e, 0xf8 | c);
      byte(&e, k);
      int near = (bound - k) * (width + 5) - 5 <= 127;
      if (!near)
        byte(&e, 0x0f);
      byte(&e, near ? 0x74 : 0x84);
      done[k] = (Jump){(int)(e.p - out), 0, near ? REL8 : REL32, 0};
      e.p += near ? 1 : 4;
      memcpy(e.p, body, width);
      e.p += width;
    }
    for (int k = 1; k < (int)bound; k++)
      bind_local(&e, done[k], e.p);
    if (trace)
      fprintf(trace, "  bounded copies %d\n", (int)bound);
  } else if (!stable) {
    if (latch && t == MX) {
      byte(&e, 0x48);
      byte(&e, 0xff);
      byte(&e, 0xc8 | c);
      if (e.p - body + 2 <= 128) {
        byte(&e, 0x75);
        byte(&e, (Byte)(body - e.p - 1));
      } else {
        byte(&e, 0x0f);
        byte(&e, 0x85);
        Jump back = {(int)(e.p - out), 0, REL32, 0};
        e.p += 4;
        bind_local(&e, back, body);
      }
    } else {
      e.regs[6] = c;
      MInsn dec = h[2];
      dec.dst = dec.a.id = 6;
      expression(&e, &dec, 0, NULL);
      Jump back = local_edge(&e, latch, c, 1);
      bind_local(&e, back, latch ? body : head);
    }
  }
  bind_local(&e, exit, e.p);
  if (len == 6) {
    MInsn suffix = h[4];
    suffix.dst = suffix.a.id = 0;
    expression(&e, &suffix, 0, NULL);
  }
  mov(&e, t == MR ? 10 : 0, a);
  ret_insn(&e);
  return (size_t)(e.p - out);
}
