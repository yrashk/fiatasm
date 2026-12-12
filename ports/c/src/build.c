/* build.c – fp_build: a model from generated code (docs/CODEGEN.md, port level L4).
 *
 * Walks the int64 stream fp_emit_code (codegen.c) writes and makes the same world, nodes, meanings
 * and extras that loading the source gave, in the same creation order (children before parents),
 * so symbol, node, rule and shape ids match the parsed program's. Every number is range-checked:
 * a malformed stream is a fatal "generated model is malformed at INDEX", never a crash.
 * Grammar of fp_gen.code:
 *   program := VERSION nsym (off len)^nsym nghost sym^nghost nunit (sym off len)^nunit body body nextra extra^nextra
 *   body    := n node^n                       (top-level, then overlay nodes)
 *   node    := FP_STMT where toks | FP_IF where toks body body
 *            | FP_RULE where pat narm (toks body notes)^narm (0 | 1 meaning) notes
 *            | FP_SHAPE where nline sline^nline toks body notes
 *   sline   := many lo hi nnot (has pat)^nnot pat         (many, has: -1 none; nots in model order)
 *   pat     := n (lit tok cap cls)^n           toks := n tok^n         where := file-sym line
 *   tok     := FP_NUM v | FP_POS v | FP_ID sym local | FP_OP op-index | FP_STR off len | FP_GRP toks
 *   meaning := where (0 | 1 pat) n toks^n      extra := 0 kind-sym where toks | 1 meaning
 *   notes   := n toks^n                        (annotations, each from its `@`; version 2)
 * Pool offsets address fp_gen.pool; strings and unit images point into it, so it must outlive
 * the program. */
#include "fp_internal.h"

typedef struct { World *w; const fp_gen *g; i64 i; } Reader;

static void malformed(Reader *r) FP_NORETURN;
static void malformed(Reader *r) { die(r->w, (fp_where){NULL, 0}, "generated model is malformed at %lld", (long long)r->i); }

static i64 next(Reader *r) {
  if (r->i >= r->g->ncode) malformed(r);
  return r->g->code[r->i++];
}
static i64 next_in(Reader *r, i64 lo, i64 hi) {  /* lo <= v < hi */
  i64 v = next(r);
  if (v < lo || v >= hi) { r->i--; malformed(r); }
  return v;
}
static i64 next_count(Reader *r) { return next_in(r, 0, r->g->ncode); }
static bool next_flag(Reader *r) { return next_in(r, 0, 2) != 0; }
static int32_t next_sym(Reader *r) { return (int32_t)next_in(r, 0, r->w->syms.n); }
static int32_t next_sym_or_none(Reader *r) { return (int32_t)next_in(r, -1, r->w->syms.n); }
static const char *next_pool(Reader *r, i64 *n) {
  i64 off = next_in(r, 0, r->g->npool + 1);
  *n = next_in(r, 0, r->g->npool - off + 1);
  return r->g->pool + off;
}
static fp_where next_where(Reader *r) {
  int32_t f = next_sym_or_none(r);
  fp_where at = {f < 0 ? NULL : sym(r->w, f)->name, 0};
  at.line = next(r);
  return at;
}

static fp_span read_toks(Reader *r);
static void read_tok(Reader *r, fp_tok *t) {
  memset(t, 0, sizeof *t);
  t->k = (int32_t)next_in(r, FP_NUM, FP_GRP + 1);
  switch (t->k) {
    case FP_NUM: case FP_POS: t->v = next(r); break;
    case FP_ID: t->sym = next_sym(r); t->local = next_flag(r); break;
    case FP_OP: t->op = fp_ops[next_in(r, 0, OP_COUNT)]; break;
    case FP_STR: t->p = next_pool(r, &t->n); break;
    default: { fp_span g = read_toks(r); t->p = g.t; t->n = g.n; }
  }
}
static fp_span read_toks(Reader *r) {
  i64 n = next_count(r);
  fp_tok *o = grab(&r->w->perm, sizeof *o * (size_t)(n + 1));
  for (i64 i = 0; i < n; i++) read_tok(r, &o[i]);
  return (fp_span){o, n};
}
static fp_pat *read_pattern(Reader *r, int *np) {
  i64 n = next_count(r);
  *np = (int)n;
  if (!n) return NULL;
  fp_pat *p = grab(&r->w->perm, sizeof *p * (size_t)n);
  for (i64 i = 0; i < n; i++) {
    p[i].lit = next_flag(r);
    read_tok(r, &p[i].t);
    p[i].cap = next_sym(r);
    p[i].cls = next_sym_or_none(r);
  }
  return p;
}
static int32_t read_meaning(Reader *r) {
  World *w = r->w;
  int32_t m;
  meaning_new(w, next_where(r), &m);
  if (next_flag(r)) {
    int np;
    fp_pat *pat = read_pattern(r, &np);
    w->meanings.v[m].pat = pat; w->meanings.v[m].np = np;
  }
  for (i64 i = 0, n = next_count(r); i < n; i++) {
    fp_span t = read_toks(r);
    *VEC_PUSH(w->meanings.v[m].lines) = t;
  }
  return m;
}

static fp_notes read_notes(Reader *r) {
  i64 n = next_count(r);
  fp_span *v = n ? grab(&r->w->perm, sizeof *v * (size_t)n) : NULL;
  for (i64 i = 0; i < n; i++) {
    v[i] = read_toks(r);
    if (v[i].n < 2 || !isop(&v[i].t[0], OP_AT) || v[i].t[1].k != FP_ID) malformed(r);
  }
  return (fp_notes){v, n};
}

static void read_body(Reader *r, Ids *out);
static const int32_t *read_ids(Reader *r, i64 *n) {
  Ids v = {0};
  read_body(r, &v);
  *n = v.n;
  return keep_ids(r->w, &v);
}

static int32_t read_rule(Reader *r, fp_where at) {
  World *w = r->w;
  fp_rule x;
  memset(&x, 0, sizeof x);
  x.older = -1; x.w = at; x.means = -1;
  x.pat = read_pattern(r, &x.np);
  if (!x.np || x.pat[0].t.k != FP_ID) malformed(r);
  x.na = (int)next_count(r);
  x.arm = grab(&w->perm, sizeof *x.arm * (size_t)(x.na + 1));
  for (int i = 0; i < x.na; i++) {
    x.arm[i].guard = read_toks(r); x.arm[i].body = read_ids(r, &x.arm[i].nbody); x.arm[i].notes = read_notes(r);
  }
  if (next_flag(r)) x.means = read_meaning(r);
  x.notes = read_notes(r);
  *VEC_PUSH(w->rules) = x;
  return (int32_t)(w->rules.n - 1);
}

static int32_t read_shape(Reader *r, fp_where at) {
  World *w = r->w;
  fp_shape s;
  memset(&s, 0, sizeof s);
  s.older = -1; s.w = at;
  s.nl = (int)next_in(r, 1, r->g->ncode);
  s.l = grab(&w->perm, sizeof *s.l * (size_t)s.nl);
  for (int i = 0; i < s.nl; i++) {
    fp_sline *l = &s.l[i];
    l->many = next_sym_or_none(r); l->lo = next(r); l->hi = next(r);
    l->nn = (int)next_count(r);
    l->nots = l->nn ? grab(&w->perm, sizeof *l->nots * (size_t)l->nn) : NULL;
    for (int j = 0; j < l->nn; j++) { l->nots[j].has = next_sym_or_none(r); l->nots[j].pat = read_pattern(r, &l->nots[j].np); }
    l->pat = read_pattern(r, &l->np);
  }
  if (s.l[0].many >= 0 || !s.l[0].np || s.l[0].pat[0].t.k != FP_ID) malformed(r);
  s.guard = read_toks(r);
  s.body = read_ids(r, &s.nbody);
  s.notes = read_notes(r);
  *VEC_PUSH(w->shapes) = s;
  return (int32_t)(w->shapes.n - 1);
}

static void read_node(Reader *r, Ids *out) {
  World *w = r->w;
  int k = (int)next_in(r, FP_STMT, FP_SHAPE + 1);
  fp_where at = next_where(r);
  fp_node n = node_new(k, (fp_span){0, 0}, at);
  switch (k) {
    case FP_STMT: n.t = read_toks(r); break;
    case FP_IF: n.t = read_toks(r); n.a = read_ids(r, &n.na); n.b = read_ids(r, &n.nb); break;
    case FP_RULE: n.id = read_rule(r, at); break;
    default: n.id = read_shape(r, at);
  }
  *VEC_PUSH(w->nodes) = n;
  *VEC_PUSH(*out) = (int32_t)(w->nodes.n - 1);
}

static void read_body(Reader *r, Ids *out) {
  for (i64 i = 0, n = next_count(r); i < n; i++) read_node(r, out);
}

static void read_extra(Reader *r) {
  World *w = r->w;
  Extra x = {0, -1, {NULL, 0}, {NULL, 0}};
  if (next_flag(r)) { x.kind = KW_MEANS; x.meaning = read_meaning(r); x.at = w->meanings.v[x.meaning].at; }
  else { x.kind = next_sym(r); x.at = next_where(r); x.toks = read_toks(r); }
  *VEC_PUSH(w->extras) = x;
}

static void read_program(Reader *r, fp_program *p) {
  World *w = r->w;
  if (next(r) != FP_GEN_VERSION) { r->i = 0; malformed(r); }
  for (i64 i = 0, n = next_in(r, 0, INT32_MAX); i < n; i++) {   /* the symbol table, in the parsed program's order */
    i64 len;
    const char *s = next_pool(r, &len);
    if (intern(w, s, (int)len) != i) malformed(r);
  }
  for (i64 i = 0, n = next_in(r, 0, w->syms.n + 1); i < n; i++) sym(w, next_sym(r))->ghost = true;
  for (i64 i = 0, n = next_in(r, 0, w->syms.n + 1); i < n; i++) {
    Sym *y = sym(w, next_sym(r));
    i64 len;
    y->unit_bytes = (const uint8_t *)next_pool(r, &len);
    y->unit_len = len; y->has_unit = true;
  }
  read_body(r, &p->top);
  read_body(r, &p->over);
  for (i64 i = 0, n = next_count(r); i < n; i++) read_extra(r);
  if (r->i != r->g->ncode) malformed(r);
}

fp_program *fp_build(const fp_gen *g, fp_read_fn read, void *user, char **diag_out) {
  fp_program *p = program_new(read, user);
  Ctx *c = p->ctx;
  int how = setjmp(c->jump);
  if (!how) {
    Reader r = {p->w = world_new(c), g, 0};
    read_program(&r, p);
    if (diag_out) *diag_out = NULL;
    return p;
  }
  if (diag_out) *diag_out = fatal_text(c, (JumpKind)how);
  fp_program_free(p);
  return NULL;
}
