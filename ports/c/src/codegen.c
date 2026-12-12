/* codegen.c – fp_emit_code: C source that rebuilds a parsed model (docs/CODEGEN.md, level L4).
 *
 * Writes build.c's grammar as one int64 table, with macros naming the token kinds, and one pool
 * string. A table, not calls: gcc compiles a big initializer in a fraction of the time a big
 * function takes. Strings equal to a symbol name share its pool bytes. The text is pure ASCII
 * and depends only on the model (symbol ids are creation order, never hash order). */
#include "fp_internal.h"

typedef struct {
  World *w;
  Buf *b;                                        /* the CODE table's body */
  Buf pool;                                      /* the POOL string's bytes */
  i64 *sym_off;                                  /* pool offset of each symbol's name */
} Emitter;

static void put_num(Emitter *e, i64 v) {
  if (v == INT64_MIN) buf_puts(e->b, "INT64_MIN, ");   /* no literal for it in C */
  else buf_printf(e->b, "%lld, ", (long long)v);
}
static void put_newline(Emitter *e, int depth) {
  buf_put(e->b, "\n", 1);
  for (int i = 0; i < depth + 1; i++) buf_put(e->b, "  ", 2);
}
static i64 pool_add(Emitter *e, const void *d, i64 n) {
  i64 off = (i64)e->pool.n;
  if (n) buf_put(&e->pool, d, (size_t)n);
  return off;
}
static void put_where(Emitter *e, fp_where at) {
  put_num(e, at.file ? sym_find(e->w, at.file, (int)strlen(at.file)) : -1);
  put_num(e, at.line);
}

static void put_tok(Emitter *e, const fp_tok *x) {
  switch (x->k) {
    case FP_ID: buf_printf(e->b, "I(%d, %d), ", (int)x->sym, (int)x->local); return;
    case FP_OP: buf_printf(e->b, "O(%d), ", op_index(x->op)); return;
    case FP_STR: {
      int32_t s = sym_find(e->w, x->p, (int)x->n);
      i64 off = s >= 0 ? e->sym_off[s] : pool_add(e, x->p, x->n);
      buf_printf(e->b, "S(%lld, %lld), ", (long long)off, (long long)x->n);
      return;
    }
    case FP_GRP: {
      const fp_tok *g = x->p;
      buf_printf(e->b, "G(%lld), ", (long long)x->n);
      for (i64 i = 0; i < x->n; i++) put_tok(e, &g[i]);
      return;
    }
  }
  buf_puts(e->b, x->k == FP_NUM ? "N(" : "P(");  /* FP_NUM, FP_POS */
  if (x->v == INT64_MIN) buf_puts(e->b, "INT64_MIN), ");
  else buf_printf(e->b, "%lld), ", (long long)x->v);
}
static void put_toks(Emitter *e, fp_span t) {
  put_num(e, t.n);
  for (i64 i = 0; i < t.n; i++) put_tok(e, &t.t[i]);
}
static void put_pattern(Emitter *e, const fp_pat *p, int np) {
  put_num(e, np);
  for (int i = 0; i < np; i++) { put_num(e, p[i].lit); put_tok(e, &p[i].t); put_num(e, p[i].cap); put_num(e, p[i].cls); }
}
static void put_meaning(Emitter *e, const Meaning *m, int depth) {
  put_where(e, m->at);
  if (m->pat) { put_num(e, 1); put_pattern(e, m->pat, m->np); }
  else put_num(e, 0);
  put_num(e, m->lines.n);
  for (i64 i = 0; i < m->lines.n; i++) { put_newline(e, depth + 1); put_toks(e, m->lines.v[i]); }
}

static void put_notes(Emitter *e, fp_notes notes) {
  put_num(e, notes.n);
  for (i64 i = 0; i < notes.n; i++) put_toks(e, notes.v[i]);
}

static void put_body(Emitter *e, const int32_t *v, i64 n, int depth);
static void put_rule(Emitter *e, const fp_rule *r, int depth) {
  put_pattern(e, r->pat, r->np);
  put_num(e, r->na);
  for (int i = 0; i < r->na; i++) {
    put_newline(e, depth + 1);
    put_toks(e, r->arm[i].guard);
    put_body(e, r->arm[i].body, r->arm[i].nbody, depth + 2);
    put_notes(e, r->arm[i].notes);
  }
  if (r->means >= 0) { put_newline(e, depth + 1); put_num(e, 1); put_meaning(e, &e->w->meanings.v[r->means], depth + 1); }
  else put_num(e, 0);
  put_notes(e, r->notes);
}
static void put_shape(Emitter *e, const fp_shape *s, int depth) {
  put_num(e, s->nl);
  for (int i = 0; i < s->nl; i++) {
    const fp_sline *l = &s->l[i];
    put_newline(e, depth + 1);
    put_num(e, l->many); put_num(e, l->lo); put_num(e, l->hi); put_num(e, l->nn);
    for (int j = 0; j < l->nn; j++) { put_num(e, l->nots[j].has); put_pattern(e, l->nots[j].pat, l->nots[j].np); }
    put_pattern(e, l->pat, l->np);
  }
  put_newline(e, depth + 1);
  put_toks(e, s->guard);
  put_body(e, s->body, s->nbody, depth + 1);
  put_notes(e, s->notes);
}
static void put_node(Emitter *e, int32_t id, int depth) {
  static const char *const tag[] = {"FP_STMT, ", "FP_IF, ", "FP_RULE, ", "FP_SHAPE, "};
  const fp_node *n = &e->w->nodes.v[id];
  put_newline(e, depth);
  buf_puts(e->b, tag[n->k]);
  put_where(e, n->w);
  switch (n->k) {
    case FP_STMT: put_toks(e, n->t); break;
    case FP_IF: put_toks(e, n->t); put_body(e, n->a, n->na, depth + 1); put_body(e, n->b, n->nb, depth + 1); break;
    case FP_RULE: put_rule(e, &e->w->rules.v[n->id], depth); break;
    default: put_shape(e, &e->w->shapes.v[n->id], depth);
  }
}
static void put_body(Emitter *e, const int32_t *v, i64 n, int depth) {
  put_num(e, n);
  for (i64 i = 0; i < n; i++) put_node(e, v[i], depth);
}

/* The CODE table: symbols, ghosts, units, top-level and overlay nodes, extras. */
static void put_program(Emitter *e, const fp_program *p) {
  World *w = e->w;
  put_num(e, FP_GEN_VERSION);
  put_num(e, w->syms.n);
  for (i64 s = 0; s < w->syms.n; s++) {
    if (s % 8 == 0) put_newline(e, 0);
    e->sym_off[s] = pool_add(e, w->syms.v[s].name, w->syms.v[s].len);
    put_num(e, e->sym_off[s]); put_num(e, w->syms.v[s].len);
  }
  i64 nghost = 0, nunit = 0;
  for (i64 s = 0; s < w->syms.n; s++) { nghost += w->syms.v[s].ghost; nunit += w->syms.v[s].has_unit; }
  put_newline(e, 0); put_num(e, nghost);
  for (i64 s = 0; s < w->syms.n; s++) if (w->syms.v[s].ghost) put_num(e, s);
  put_newline(e, 0); put_num(e, nunit);
  for (i64 s = 0; s < w->syms.n; s++) {
    const Sym *y = &w->syms.v[s];
    if (!y->has_unit) continue;
    put_num(e, s); put_num(e, pool_add(e, y->unit_bytes, y->unit_len)); put_num(e, y->unit_len);
  }
  put_newline(e, 0); put_body(e, p->top.v, p->top.n, 0);
  put_newline(e, 0); put_body(e, p->over.v, p->over.n, 0);
  put_newline(e, 0); put_num(e, w->extras.n);
  for (i64 i = 0; i < w->extras.n; i++) {
    const Extra *x = &w->extras.v[i];
    put_newline(e, 0);
    if (x->meaning >= 0) { put_num(e, 1); put_meaning(e, &w->meanings.v[x->meaning], 0); }
    else { put_num(e, 0); put_num(e, x->kind); put_where(e, x->at); put_toks(e, x->toks); }
  }
}

/* s inside a C comment: ASCII, and never closing it. */
static void put_comment_text(Buf *b, const char *s) {
  for (size_t i = 0; s[i]; i++) {
    unsigned char c = (unsigned char)s[i];
    if (c < 0x20 || c >= 0x7f || (c == '/' && i && s[i - 1] == '*')) buf_printf(b, "\\x%02x", c);
    else buf_put(b, s + i, 1);
  }
}

/* The pool as a string literal, 96 bytes a line. Octal escapes are always three digits, so a
 * split never joins them with a following digit; `?` is escaped against trigraphs. */
static void put_pool_literal(Buf *b, const Buf *pool) {
  for (size_t i = 0; i < pool->n || !i; i++) {
    if (i % 96 == 0) buf_puts(b, i ? "\"\n  \"" : "\n  \"");
    if (i == pool->n) break;
    unsigned char c = (unsigned char)pool->d[i];
    if (c < 0x20 || c >= 0x7f || c == '"' || c == '\\' || c == '?') buf_printf(b, "\\%03o", c);
    else buf_put(b, &pool->d[i], 1);
  }
}

fp_result fp_emit_code(fp_program *p, const char *src) {
  World *w = p->w;
  Buf code = {0}, b = {0};
  Emitter e = {w, &code, {0}, xrealloc(NULL, sizeof *e.sym_off * (size_t)(w->syms.n + 1))};
  put_program(&e, p);
  buf_puts(&b, "/* The model of ");
  put_comment_text(&b, src);
  buf_puts(&b, ", generated by `fiat-c --emit-code`. Do not edit.\n");
  buf_puts(&b,
    " *\n"
    " * fiat_gen_program(read, user, diag) gives the program as fp_parse would before linking:\n"
    " * fp_render dumps it, fp_run assembles it (ports/c/include/fiat/fiat.h). FIAT_GEN_NAME renames\n"
    " * the function. CODE follows the grammar in ports/c/src/build.c; POOL holds symbol names,\n"
    " * strings and unit images, addressed by offset and length. */\n"
    "#include \"fiat/fiat.h\"\n\n"
    "#ifndef FIAT_GEN_NAME\n#define FIAT_GEN_NAME fiat_gen_program\n#endif\n"
    "#define I(sym, local) FP_ID, sym, local\n#define O(op) FP_OP, op\n#define N(v) FP_NUM, v\n#define P(v) FP_POS, v\n"
    "#define S(off, len) FP_STR, off, len\n#define G(n) FP_GRP, n\n\n"
    "static const char POOL[] =");
  put_pool_literal(&b, &e.pool);
  buf_puts(&b, "\";\n\nstatic const int64_t CODE[] = {");
  buf_put(&b, code.d, code.n);
  buf_puts(&b, "\n};\n\nstatic const fp_gen GEN = {CODE, sizeof CODE / sizeof *CODE, POOL, sizeof POOL - 1};\n"
               "fp_program *FIAT_GEN_NAME(fp_read_fn read, void *user, char **diag) { return fp_build(&GEN, read, user, diag); }\n");
  free(code.d); free(e.pool.d); free(e.sym_off);
  fp_result r;
  memset(&r, 0, sizeof r);
  r.ok = 1; r.size = (int64_t)b.n; r.data = (uint8_t *)b.d;
  return r;
}
