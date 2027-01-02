/* eval.c – values in scope and expressions (SPEC 3, 6, 14).
 *
 * Layer: under exec.c and shape.c. A name holds a decree for the round that made it and the next
 * (value_of in fp_internal.h); a second decree in one round is a diagnostic. Ghost registers live
 * in their Sym, ghost memory cells in an open-addressing table keyed by (symbol, index); neither's
 * order reaches output. Expressions are precedence climbing over instantiated tokens; arithmetic
 * wraps at 64 bits, `/` truncates toward zero and `>>` is arithmetic. An unknown operand makes
 * the result unknown; a parse error is a diagnostic and yields unknown. */
#include "fp_internal.h"

/* ---------------------------------------------------------------- decrees and ghosts */
void decree(World *w, int32_t s, i64 v, i64 addr, int32_t cls) {
  Val n = {V_INT, addr, v, NULL, cls};
  Sym *y = sym(w, s);
  if (y->round == w->round) { diag(w, "%s decreed twice", y->name); y->val = n; return; }
  y->old = y->round == w->round - 1 ? y->val : UNKNOWN_VAL;
  y->val = n; y->round = w->round;
  w->ndecreed++;
}

static u64 cell_hash(int32_t s, i64 index) { return (u64)s * 1099511628211u ^ (u64)index * 14029467366897019727u; }

static void cells_rehash(World *w) {
  u64 cap = w->ncell_slots ? w->ncell_slots * 2 : 1 << 10;
  i64 *t = xrealloc(NULL, sizeof *t * cap);
  for (u64 j = 0; j < cap; j++) t[j] = -1;
  for (i64 k = 0; k < w->cells.n; k++) {
    u64 j = cell_hash(w->cells.v[k].sym, w->cells.v[k].index) & (cap - 1);
    while (t[j] >= 0) j = (j + 1) & (cap - 1);
    t[j] = k;
  }
  free(w->cell_slots);
  w->cell_slots = t; w->ncell_slots = cap;
}

GhostCell *ghost_cell(World *w, int32_t s, i64 index) {
  if ((u64)w->cells.n * 2 >= w->ncell_slots) cells_rehash(w);
  u64 mask = w->ncell_slots - 1, j = cell_hash(s, index) & mask;
  for (; w->cell_slots[j] >= 0; j = (j + 1) & mask) {
    GhostCell *g = &w->cells.v[w->cell_slots[j]];
    if (g->sym == s && g->index == index) return g;
  }
  w->cell_slots[j] = w->cells.n;
  GhostCell *g = VEC_PUSH(w->cells);
  g->sym = s; g->index = index; g->v = g->last = UNKNOWN_VAL; g->round = 0;
  return g;
}

/* ---------------------------------------------------------------- expressions */
enum Prec { PREC_NONE, PREC_CMP, PREC_OR, PREC_XOR, PREC_AND, PREC_SHIFT, PREC_ADD, PREC_MUL };

typedef struct { fp_span t; i64 p; } Parser;   /* tokens and the next one */

static Val expr(World *w, Parser *x, int min_prec);

static int prec(const fp_tok *t) {
  if (t->k != FP_OP) return PREC_NONE;
  const char *s = t->op;
  bool two = s[0] && s[1];
  switch (s[0]) {
    case '=': return two && s[1] == '=' ? PREC_CMP : PREC_NONE;   /* "==", not "=" or "=>" */
    case '!': return two ? PREC_CMP : PREC_NONE;
    case '<': case '>': return two && s[1] != '=' ? PREC_SHIFT : PREC_CMP;
    case '|': return PREC_OR;
    case '^': return PREC_XOR;
    case '&': return PREC_AND;
    case '+': case '-': return PREC_ADD;
    case '*': case '/': case '%': return PREC_MUL;
  }
  return PREC_NONE;
}

static bool peek(const Parser *x, enum Op o) { return x->p < x->t.n && isop(&x->t.t[x->p], o); }
static void expect(World *w, Parser *x, enum Op o) {
  if (!peek(x, o)) diag(w, "missing %s", fp_ops[o]);
  x->p++;
}
static Val classless(Val a) { a.cls = -1; return a; }

/* known(G) / known(G[i]) / last(G) / last(G[i]): a ghost's knowledge; anything else is unknown. */
static Val ghost_query(World *w, Parser *x, const fp_tok *kw) {
  bool known = kw->sym == KW_KNOWN;
  Val none = known ? int_val(0, 0) : UNKNOWN_VAL, a;
  x->p++;
  fp_tok nm = x->p < x->t.n ? x->t.t[x->p] : *kw;
  x->p++;
  if (nm.k != FP_ID || !sym(w, nm.sym)->ghost) {
    while (x->p < x->t.n && !peek(x, OP_RP)) x->p++;
    x->p++;
    return none;
  }
  if (peek(x, OP_LB)) {
    x->p++;
    Val i = expr(w, x, PREC_CMP);
    x->p += 2;                                   /* ] ) */
    if (i.st != V_INT) return none;
    a = known ? ghost_mem(w, nm.sym, i.v) : ghost_cell(w, nm.sym, i.v)->last;
  } else {
    x->p++;
    a = known ? ghost_reg(w, nm.sym) : sym(w, nm.sym)->glast;
  }
  if (known) return int_val(a.st != V_UNKNOWN, 0);
  return classless(a);
}

/* bytes(UNIT): the image of a `use` unit. */
static Val unit_bytes(World *w, Parser *x, const fp_tok *kw) {
  x->p++;
  fp_tok nm = x->p < x->t.n ? x->t.t[x->p] : *kw;
  x->p++;
  expect(w, x, OP_RP);
  if (nm.k != FP_ID || !sym(w, nm.sym)->has_unit) return UNKNOWN_VAL;
  return bytes_val(sym(w, nm.sym)->unit_bytes, sym(w, nm.sym)->unit_len);
}

/* file(PATH): read once through Ctx.read and kept in perm; unreadable is a diagnostic. */
static Val file_bytes(World *w, Val path) {
  int32_t f = intern(w, (const char *)path.b, (int)path.v);
  Sym *y = sym(w, f);
  if (!y->file_loaded) {
    i64 n = 0;
    uint8_t *d = w->ctx->read(w->ctx->user, y->name, &n);
    y->file_loaded = true;
    if (d) {
      y->file = grab(&w->perm, (size_t)n + 1);
      memcpy(y->file, d, (size_t)n);
      y->file_len = n;
      free(d);
    }
  }
  if (!y->file) { diag(w, "cannot read %s", y->name); return UNKNOWN_VAL; }
  return bytes_val(y->file, y->file_len);
}

/* fits(N, V), len(B), file(PATH), arg(I), byteat(B, I) */
static Val builtin(World *w, Parser *x, int32_t fn) {
  x->p++;
  Val a = expr(w, x, PREC_CMP), b = UNKNOWN_VAL;
  if (peek(x, OP_COMMA)) { x->p++; b = expr(w, x, PREC_CMP); }
  expect(w, x, OP_RP);
  switch (fn) {
    case KW_FITS: {
      if (a.st != V_INT || b.st != V_INT) return UNKNOWN_VAL;
      i64 n = a.v, v = b.v;
      return int_val(n >= 64 || (n > 0 && v >= -((i64)1 << (n - 1)) && v < (i64)1 << (n - 1)), 0);
    }
    case KW_BYTEAT:
      if (a.st != V_BYTES || b.st != V_INT || b.v < 0 || b.v >= a.v) return UNKNOWN_VAL;
      return int_val(a.b[b.v], 0);
    case KW_LEN: return a.st == V_BYTES ? int_val(a.v, 0) : UNKNOWN_VAL;
    case KW_ARG: {
      if (a.st != V_INT) return UNKNOWN_VAL;
      const char *r = a.v >= 0 && a.v < w->ctx->nargs ? w->ctx->args[a.v] : "";
      return bytes_val((const uint8_t *)r, (i64)strlen(r));
    }
    default: return a.st == V_BYTES ? file_bytes(w, a) : UNKNOWN_VAL;
  }
}

static Val atom(World *w, Parser *x) {
  if (x->p >= x->t.n) { diag(w, "expression ends early"); return UNKNOWN_VAL; }
  const fp_tok *t = &x->t.t[x->p++];
  switch (t->k) {
    case FP_NUM: return int_val(t->v, 0);
    case FP_STR: return bytes_val(t->p, t->n);
    case FP_POS: return int_val(t->v, 1);
    case FP_GRP: { fp_span g = {t->p, t->n}; return eval(w, g); }
    case FP_OP: {
      if (t->op == fp_ops[OP_LP]) { Val a = expr(w, x, PREC_CMP); expect(w, x, OP_RP); return a; }
      bool neg = t->op == fp_ops[OP_MINUS], inv = t->op == fp_ops[OP_TILDE];
      if (neg || inv || t->op == fp_ops[OP_BANG]) {
        Val a = atom(w, x);
        if (a.st != V_INT) return UNKNOWN_VAL;
        return int_val(neg ? (i64)(0 - (u64)a.v) : inv ? ~a.v : !a.v, 0);
      }
      diag(w, "unexpected %s", t->op);
      return UNKNOWN_VAL;
    }
  }
  int32_t s = t->sym;
  if ((s == KW_KNOWN || s == KW_LAST) && peek(x, OP_LP)) return ghost_query(w, x, t);
  if (s == KW_BYTES && peek(x, OP_LP)) return unit_bytes(w, x, t);
  if ((s == KW_FITS || s == KW_LEN || s == KW_FILE || s == KW_ARG || s == KW_BYTEAT) && peek(x, OP_LP))
    return builtin(w, x, s);
  if (sym(w, s)->ghost && peek(x, OP_LB)) {      /* G[i] */
    x->p++;
    Val i = expr(w, x, PREC_CMP);
    x->p++;
    return classless(i.st == V_INT ? ghost_mem(w, s, i.v) : UNKNOWN_VAL);
  }
  return classless(value_of(w, s));
}

static i64 wrap_add(i64 x, i64 y) { return (i64)((u64)x + (u64)y); }
static i64 wrap_sub(i64 x, i64 y) { return (i64)((u64)x - (u64)y); }

static Val binary(World *w, const char *op, int pr, Val a, Val b) {
  if (a.st != V_INT || b.st != V_INT) return UNKNOWN_VAL;
  i64 x = a.v, y = b.v;
  char c = op[0];
  bool two = op[0] && op[1];
  /* Address arithmetic: address + number, address - address, address - number. */
  if (c == '+' && a.addr + b.addr <= 1) return int_val(wrap_add(x, y), a.addr + b.addr);
  if (c == '-' && a.addr >= b.addr) return int_val(wrap_sub(x, y), a.addr - b.addr);
  switch (pr) {
    case PREC_CMP:
      return int_val(c == '=' ? x == y : c == '!' ? x != y : c == '<' ? (two ? x <= y : x < y) : (two ? x >= y : x > y), 0);
    case PREC_OR: return int_val(x | y, 0);
    case PREC_XOR: return int_val(x ^ y, 0);
    case PREC_AND: return int_val(x & y, 0);
    case PREC_SHIFT:
      if (y < 0 || y > 63) { diag(w, "shift out of range"); return UNKNOWN_VAL; }
      return int_val(c == '<' ? (i64)((u64)x << y) : x >> y, 0);
    case PREC_ADD: return int_val(c == '+' ? wrap_add(x, y) : wrap_sub(x, y), 0);
  }
  if (c == '*') return int_val((i64)((u64)x * (u64)y), 0);
  if (!y) { diag(w, "division by zero"); return UNKNOWN_VAL; }
  if (y == -1) return int_val(c == '/' ? (i64)(0 - (u64)x) : 0, 0);   /* INT64_MIN / -1 wraps */
  return int_val(c == '/' ? x / y : x % y, 0);
}

static Val expr(World *w, Parser *x, int min_prec) {
  Val a = atom(w, x);
  while (x->p < x->t.n) {
    const fp_tok *t = &x->t.t[x->p];
    int p = prec(t);
    if (!p || p < min_prec) break;
    x->p++;
    Val b = expr(w, x, p + 1);
    a = binary(w, t->op, p, a, b);
  }
  return a;
}

Val eval(World *w, fp_span t) {
  Parser x = {t, 0};
  Val v = expr(w, &x, PREC_CMP);
  if (x.p != t.n) diag(w, "trailing tokens");
  return v;
}

fp_span next_item(fp_span t, i64 *i) {
  i64 a = *i, depth = 0;
  for (; *i < t.n; ++*i) {
    const fp_tok *x = &t.t[*i];
    if (x->k != FP_OP) continue;
    if (x->op == fp_ops[OP_LP] || x->op == fp_ops[OP_LB]) depth++;
    else if (x->op == fp_ops[OP_RP] || x->op == fp_ops[OP_RB]) depth--;
    else if (x->op == fp_ops[OP_COMMA] && !depth) break;
  }
  fp_span r = cut(t, a, *i);
  ++*i;
  return r;
}
