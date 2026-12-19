/* Version 1 builder records. Little-endian u64, NUL-terminated identifiers,
 * one-byte counts and tags. Blocks start with a little-endian u16 count.
 * Nothing in a record can name a register, instruction or jump target. */
#include "../../ports/c/include/fiat/compile.h"
typedef struct {
  const unsigned char *p, *end;
  fp_m_statement *next;
  size_t left;
  int bad;
} Reader;
static unsigned octet(Reader *r) {
  if (r->p == r->end) {
    r->bad = 1;
    return 0;
  }
  return *r->p++;
}
static const char *string(Reader *r) {
  const unsigned char *p = r->p;
  while (octet(r))
    if (r->p - p > 63) {
      r->bad = 1;
      return "";
    }
  return r->bad ? "" : (const char *)p;
}
static uint64_t number(Reader *r) {
  uint64_t v = 0;
  for (int k = 0; k < 8; k++)
    v |= (uint64_t)octet(r) << (k * 8);
  return v;
}
static int flag(Reader *r) {
  unsigned b = octet(r);
  if (b > 1)
    r->bad = 1;
  return b == 1;
}
static fp_m_atom read_atom(Reader *r) {
  if (flag(r))
    return (fp_m_atom){string(r), 0};
  return (fp_m_atom){NULL, number(r)};
}
static fp_m_block block(Reader *r, int depth) {
  unsigned n = octet(r);
  n |= octet(r) << 8;
  if (r->bad || n > r->left || depth > M_DEPTH) {
    r->bad = 1;
    return (fp_m_block){0};
  }
  fp_m_statement *base = r->next;
  memset(base, 0, n * sizeof *base);
  r->left -= n;
  r->next += n;
  for (unsigned k = 0; k < n && !r->bad; k++) {
    fp_m_statement *s = base + k;
    s->kind = (fp_m_kind)octet(r);
    switch (s->kind) {
    case FP_M_ASSIGN:
    case FP_M_RETURN:
    case FP_M_IF:
    case FP_M_WHILE:
      if (s->kind == FP_M_ASSIGN)
        s->target = string(r);
      s->value.left = read_atom(r);
      if (flag(r)) {
        s->value.op = string(r);
        s->value.right = read_atom(r);
      }
      if (s->kind == FP_M_IF || s->kind == FP_M_WHILE)
        s->body = block(r, depth + 1);
      if (s->kind == FP_M_IF)
        s->otherwise = block(r, depth + 1);
      break;
    case FP_M_CALL:
      s->target = string(r);
      s->source = string(r);
      s->argc = octet(r);
      if (s->argc > M_ARGS) {
        r->bad = 1;
        break;
      }
      for (size_t j = 0; j < s->argc; j++)
        s->args[j] = string(r);
      break;
    case FP_M_LOAD:
    case FP_M_STORE:
    case FP_M_ADVANCE:
      s->target = string(r);
      if (s->kind == FP_M_LOAD)
        s->source = string(r);
      if (s->kind != FP_M_ADVANCE)
        s->width = octet(r);
      s->offset = number(r);
      if (s->kind == FP_M_STORE)
        s->value.left = read_atom(r);
      break;
    case FP_M_MAP:
      s->target = string(r);
      s->source = string(r);
      s->value.op = string(r);
      s->disjoint = flag(r);
      break;
    default:
      r->bad = 1;
    }
  }
  return (fp_m_block){base, n};
}
size_t fp_compile_records(const unsigned char *data, size_t length, int target, unsigned char *out,
                          size_t capacity) {
  if (!data || length < 2 || length > 1048576 || target < 0 || target > FP_RV64IM)
    return 0;
  Reader r = {.p = data, .end = data + length};
  if (octet(&r) != 1)
    return 0;
  unsigned n = octet(&r);
  if (!n || n > M_FUNCTIONS)
    return 0;
  fp_m_function units[M_FUNCTIONS];
  /* The shortest valid statement occupies at least four bytes. */
  fp_m_statement small[16];
  r.left = length / 4 < n * M_CODE ? length / 4 : n * M_CODE;
  fp_m_statement *arena = r.left <= 16 ? small : malloc(r.left * sizeof *arena);
  if (!arena)
    return 0;
  r.next = arena;
  for (unsigned j = 0; j < n && !r.bad; j++) {
    fp_m_function *f = units + j;
    f->name = string(&r);
    f->argc = octet(&r);
    if (f->argc > M_ARGS) {
      r.bad = 1;
      break;
    }
    for (size_t k = 0; k < f->argc; k++) {
      f->params[k].name = string(&r);
      f->params[k].bytes = flag(&r);
    }
    f->returns_bytes = flag(&r);
    f->body = block(&r, 0);
  }
  size_t result = r.bad || r.p != r.end
                      ? 0
                      : fp_compile((fp_m_program){units, n}, (enum fp_target)target, out, capacity);
  if (arena != small)
    free(arena);
  return result;
}
