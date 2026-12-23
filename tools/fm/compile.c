/* Lower structured builders directly to the same bounded IR used by fiatm. */
#include "../../ports/c/include/fiat/compile.h"
#include "function.h"
typedef struct {
  MScope scope;
  MProgram *f;
  const MModule *prior;
  int line, returned;
  uint64_t available;
} Lower;

static int identifier(const char *p, MToken *t) {
  if (!p || !m_alpha(*p))
    return 0;
  size_t n = 1;
  while (p[n]) {
    if (n == 63 || (!m_alpha(p[n]) && !m_digit(p[n])))
      return 0;
    n++;
  }
  *t = (MToken){p, n};
  return m_name(*t);
}
static int lookup(Lower *l, const char *name, int bind) {
  MToken t;
  if (!identifier(name, &t))
    return -1;
  MScope *s = &l->scope;
  int v = m_lookup(s, t);
  if (v < 0 && bind && s->count < M_VARS) {
    v = s->count++;
    s->names[v] = t;
    if (l->f->slots < s->count)
      l->f->slots = s->count;
  }
  return v;
}
static int atom(Lower *l, fp_m_atom a, MValue *v) {
  if (!a.name) {
    *v = (MValue){-1, a.number};
    return 1;
  }
  v->id = lookup(l, a.name, 0);
  return v->id >= !!l->f->buffer;
}
static MInsn *next_insn(Lower *l, int op) {
  if (l->f->len == M_CODE)
    return NULL;
  MInsn *i = l->f->code + l->f->len++;
  *i = (MInsn){.op = op, .line = l->line};
  return i;
}
static int op_id(const char *op) { return m_operator((MToken){op, strlen(op)}); }
static int lower_block(Lower *l, fp_m_block b, int depth) {
  if (depth > M_DEPTH || (b.count && !b.items))
    return 0;
  MProgram *f = l->f;
  int outer = l->scope.count;
  for (size_t k = 0; k < b.count; k++) {
    const fp_m_statement *s = b.items + k;
    if (l->returned)
      return 0;
    l->line++;
    int start = f->len;
    MInsn *i = next_insn(l, M_COPY);
    if (!i)
      return 0;
    if (f->buffer == 2) {
      if (s->kind != FP_M_MAP || lookup(l, s->target, 0) != 0 || lookup(l, s->source, 0) != 1)
        return 0;
      const char *op = s->value.op;
      if (op && *op && (op[1] || !strchr("&|^", *op)))
        return 0;
      i->op = M_MAP;
      i->a.id = op && *op ? op_id(op) : M_COPY;
      i->b.id = !!s->disjoint;
      l->returned = 1;
      continue;
    }
    switch (s->kind) {
    case FP_M_LOAD:
    case FP_M_STORE:
    case FP_M_ADVANCE: {
      int load = s->kind == FP_M_LOAD;
      if (!f->buffer || lookup(l, load ? s->source : s->target, 0) != 0)
        return 0;
      i->a.n = s->offset;
      if (s->kind == FP_M_ADVANCE) {
        if (!s->offset || s->offset > 32 || s->offset > l->available)
          return 0;
        i->op = M_ADVANCE;
        i->a.id = -1;
        l->available -= s->offset;
        continue;
      }
      if ((s->width != 8 && s->width != 32 && s->width != 64) || s->offset > 24 || s->offset % 8 ||
          s->offset + s->width / 8 > l->available)
        return 0;
      i->a.id = s->width / 8;
      if (!load) {
        if (s->value.op || !atom(l, s->value.left, &i->b))
          return 0;
        i->op = M_STORE;
        continue;
      }
      i->op = M_LOAD;
      break;
    }
    case FP_M_CALL: {
      if (!s->source || s->argc > M_ARGS || f->buffer)
        return 0;
      int u = 0;
      while (u < l->prior->count && strcmp(l->prior->unit[u].name, s->source))
        u++;
      if (u == l->prior->count || (size_t)l->prior->unit[u].argc != s->argc)
        return 0;
      for (size_t j = 0; j < s->argc; j++) {
        int v = lookup(l, s->args[j], 0);
        if (v < 0)
          return 0;
        i->a.n |= (uint64_t)v << (8 * j);
      }
      i->a.id = (int)s->argc;
      i->b.id = u;
      i->op = M_CALL;
      f->calls = 1;
      break;
    }
    case FP_M_ASSIGN:
    case FP_M_RETURN:
    case FP_M_WHILE:
    case FP_M_IF: {
      if (!atom(l, s->value.left, &i->a))
        return 0;
      if (s->value.op) {
        i->op = op_id(s->value.op);
        if (i->op == M_COPY || !atom(l, s->value.right, &i->b) ||
            ((i->op == M_SHL || i->op == M_SHR) && i->b.id >= 0))
          return 0;
      }
      if (s->kind == FP_M_ASSIGN)
        break;
      uint64_t bound = f->buffer && i->op == M_GE && i->a.id == 1 && i->b.id < 0 ? i->b.n : 0;
      if (i->op != M_COPY) {
        i->dst = M_VARS;
        i = next_insn(l, M_COPY);
        if (!i)
          return 0;
        i->a.id = M_VARS;
      }
      if (s->kind == FP_M_RETURN) {
        i->op = M_RET;
        l->returned = !depth;
        continue;
      }
      i->op = M_JZ;
      l->available = bound;
      if (!lower_block(l, s->body, depth + 1))
        return 0;
      l->available = 0;
      l->line++;
      if (s->kind == FP_M_WHILE) {
        MInsn *back = next_insn(l, M_JMP);
        if (!back || s->otherwise.count)
          return 0;
        back->dst = start;
      } else if (s->otherwise.count) {
        MInsn *skip = next_insn(l, M_JMP);
        if (!skip)
          return 0;
        i->dst = f->len;
        i = skip;
        if (!lower_block(l, s->otherwise, depth + 1))
          return 0;
        l->line++;
        l->available = 0;
      }
      i->dst = f->len;
      continue;
    }
    default:
      return 0;
    }
    i->dst = lookup(l, s->target, 1);
    if (i->dst < (f->buffer ? 2 : 0))
      return 0;
  }
  l->scope.count = outer;
  return 1;
}
int fp_prepare(fp_m_program p, MModule *out) {
  if (!out || !p.count || !p.functions || p.count > M_FUNCTIONS)
    return 0;
  out->count = 0;
  for (size_t j = 0; j < p.count; j++) {
    const fp_m_function *u = p.functions + j;
    MProgram *f = out->unit + j;
    Lower l;
    l.scope.count = l.returned = 0;
    l.line = 1;
    l.available = 0;
    l.f = f;
    l.prior = out;
    MToken name;
    if (u->argc > M_ARGS || !identifier(u->name, &name))
      return 0;
    for (size_t k = 0; k < j; k++)
      if (!strcmp(out->unit[k].name, u->name))
        return 0;
    memcpy(f->name, u->name, name.len + 1);
    f->slots = f->calls = f->len = 0;
    f->argc = (int)u->argc;
    f->buffer = u->returns_bytes ? 2 : (u->argc && u->params[0].bytes);
    if ((f->buffer && (p.count != 1 || u->argc < 2)) || (u->returns_bytes && u->argc != 3))
      return 0;
    for (int k = 0; k < f->argc; k++)
      if (!!u->params[k].bytes != (k < f->buffer) || lookup(&l, u->params[k].name, 1) != k)
        return 0;
    if (!lower_block(&l, u->body, 0) || !l.returned || (f->calls && f->slots > M_CALL_SLOTS) ||
        m_finish(f))
      return 0;
    out->count++;
  }
  return 1;
}
size_t fp_emit(const MModule *m, enum fp_target t, unsigned char *out, size_t cap) {
  if (!m || !out || (unsigned)t > FP_RV64IM || m->count < 1 || m->count > M_FUNCTIONS ||
      cap < (size_t)(m->count == 1 ? M_BYTES : M_MODULE_BYTES))
    return 0;
  return m->count == 1 ? fm_emit_function(m->unit, (enum MTarget)t, out, NULL)
                       : fm_emit_module(m, (enum MTarget)t, out, NULL, MF_SPEED);
}
size_t fp_compile(fp_m_program p, enum fp_target t, unsigned char *out, size_t cap) {
  MModule m;
  return fp_prepare(p, &m) ? fp_emit(&m, t, out, cap) : 0;
}
