/* model.c – the canonical model dump (docs/MODEL.md, port level L1).
 *
 * Layer: reads a parsed or built World, never runs it. Output is the same bytes in every port:
 * `fiat-model 2`, the top-level nodes, an overlays section, then the extras. Lines with tokens are
 * right-stripped as Python's str.rstrip() would strip latin-1 text (the dump is latin-1; bytes
 * are written as they are). A rule's or shape's identity hashes its canonical lines, indented as
 * at top level, without location, annotations or meaning; annotations follow as `note` lines. */
#include "fp_internal.h"

/* End a line started at `from`: strip trailing whitespace, then "\n". */
static void end_line(Buf *b, size_t from) {
  while (b->n > from && b->d[b->n - 1] && strchr(" \t\n\r\x0b\x0c\x1c\x1d\x1e\x1f\x85\xa0", b->d[b->n - 1])) b->n--;
  buf_put(b, "\n", 1);
}
static void indent(Buf *b, int depth) { for (int i = 0; i < depth; i++) buf_put(b, "  ", 2); }
static void put_sym(Buf *b, World *w, int32_t s) { buf_put(b, sym(w, s)->name, (size_t)sym(w, s)->len); }
void model_where(Buf *b, fp_where at) { buf_puts(b, at.file); buf_printf(b, ":%lld", (long long)at.line); }

void model_quote(Buf *b, const uint8_t *s, i64 n) {
  buf_put(b, "\"", 1);
  for (i64 i = 0; i < n; i++) {
    if (s[i] == '"' || s[i] == '\\') { buf_put(b, "\\", 1); buf_put(b, s + i, 1); }
    else if (s[i] >= 0x20 && s[i] < 0x7f) buf_put(b, s + i, 1);
    else buf_printf(b, "\\x%02x", s[i]);
  }
  buf_put(b, "\"", 1);
}

static void put_tok(Buf *b, World *w, const fp_tok *x) {
  switch (x->k) {
    case FP_NUM: buf_printf(b, "%lld", (long long)x->v); break;
    case FP_ID: put_sym(b, w, x->sym); break;
    case FP_OP: buf_puts(b, *x->op ? x->op : "\\x00"); break;
    case FP_STR: model_quote(b, x->p, x->n); break;
    case FP_POS: buf_printf(b, "$%lld", (long long)x->v); break;
    default: buf_put(b, "( ", 2); model_toks(b, w, x->p, x->n); buf_puts(b, x->n ? " )" : ")");
  }
}
void model_toks(Buf *b, World *w, const fp_tok *t, i64 n) {
  for (i64 i = 0; i < n; i++) {
    if (i) buf_put(b, " ", 1);
    put_tok(b, w, &t[i]);
  }
}

/* The head bare, captures NAME or NAME:CLASS, literal words after the head quoted. */
void model_pattern(Buf *b, World *w, const fp_pat *p, int np) {
  for (int i = 0; i < np; i++) {
    if (i) buf_put(b, " ", 1);
    if (!p[i].lit) {
      put_sym(b, w, p[i].cap);
      if (p[i].cls >= 0) { buf_put(b, ":", 1); put_sym(b, w, p[i].cls); }
    } else if (p[i].t.k == FP_ID && i) {
      const Sym *y = sym(w, p[i].t.sym);
      model_quote(b, (const uint8_t *)y->name, y->len);
    } else put_tok(b, w, &p[i].t);
  }
}

/* A meaning's body, one line per statement, nested by if/else/end; not stripped. */
static void put_meaning_lines(Buf *b, World *w, const Meaning *m, int depth) {
  for (i64 i = 0; i < m->lines.n; i++) {
    const fp_span *l = &m->lines.v[i];
    if (isid(&l->t[0], KW_END)) depth--;
    indent(b, depth - isid(&l->t[0], KW_ELSE));
    model_toks(b, w, l->t, l->n);
    buf_put(b, "\n", 1);
    if (isid(&l->t[0], KW_IF)) depth++;
  }
}

static void put_body(Buf *b, World *w, const int32_t *v, i64 n, int depth) { for (i64 i = 0; i < n; i++) model_node(b, w, v[i], depth); }

/* The lines a rule's identity hashes: the pattern, then each arm's guard and body. */
static void rule_text(Buf *b, World *w, const fp_rule *r) {
  buf_puts(b, "  pat "); model_pattern(b, w, r->pat, r->np); buf_put(b, "\n", 1);
  for (int i = 0; i < r->na; i++) {
    size_t from = b->n;
    buf_puts(b, "  arm "); model_toks(b, w, r->arm[i].guard.t, r->arm[i].guard.n); end_line(b, from);
    put_body(b, w, r->arm[i].body, r->arm[i].nbody, 2);
  }
}

/* A shape's: lines, gaps and blocks with their exclusions in model order, the guard, the body. */
static void shape_text(Buf *b, World *w, const fp_shape *s) {
  for (int i = 0; i < s->nl; i++) {
    const fp_sline *l = &s->l[i];
    if (l->many < 0) { buf_puts(b, "  line "); model_pattern(b, w, l->pat, l->np); }
    else if (l->hi < 0) { buf_puts(b, "  block "); put_sym(b, w, l->many); }
    else { buf_puts(b, "  gap "); put_sym(b, w, l->many); buf_printf(b, " %lld %lld", (long long)l->lo, (long long)l->hi); }
    buf_put(b, "\n", 1);
    for (int k = 0; k < l->nn; k++) {
      const fp_not *q = &l->nots[k];
      if (q->has >= 0) { buf_puts(b, "    not has "); put_sym(b, w, q->has); }
      else { buf_puts(b, "    not "); model_pattern(b, w, q->pat, q->np); }
      buf_put(b, "\n", 1);
    }
  }
  if (s->guard.n) { buf_puts(b, "  guard "); model_toks(b, w, s->guard.t, s->guard.n); buf_put(b, "\n", 1); }
  buf_puts(b, "  body\n");
  put_body(b, w, s->body, s->nbody, 2);
}

/* The identity lines of rule or shape id (kind FP_RULE or FP_SHAPE) into text, and HEAD@ID into b. */
static void identity(Buf *b, Buf *text, World *w, int kind, int32_t id) {
  int32_t head;
  if (kind == FP_RULE) { rule_text(text, w, &w->rules.v[id]); head = w->rules.v[id].pat[0].t.sym; }
  else { shape_text(text, w, &w->shapes.v[id]); head = w->shapes.v[id].l[0].pat[0].t.sym; }
  char hex[9];
  sha256_hex8(text->d, text->n, hex);
  put_sym(b, w, head);
  buf_printf(b, "@%s", hex);
}

void model_id(Buf *b, World *w, int kind, int32_t id) {
  Buf text = {0};
  identity(b, &text, w, kind, id);
  free(text.d);
}

/* note [arm K] @WORD T...: each annotation of notes (arm K, or the header when arm < 0), stripped. */
void model_notes(Buf *b, World *w, fp_notes notes, int arm, int depth) {
  for (i64 i = 0; i < notes.n; i++) {
    size_t from = b->n;
    indent(b, depth);
    buf_puts(b, "note ");
    if (arm >= 0) buf_printf(b, "arm %d ", arm);
    buf_put(b, "@", 1);
    model_toks(b, w, notes.v[i].t + 1, notes.v[i].n - 1);
    end_line(b, from);
  }
}

/* rule|shape HEAD@ID FILE:LINE, the identity lines re-indented, the notes, the meaning, end. */
static void put_definition(Buf *b, World *w, const fp_node *n, int depth) {
  Buf text = {0};
  indent(b, depth);
  buf_puts(b, n->k == FP_RULE ? "rule " : "shape ");
  identity(b, &text, w, n->k, n->id);
  buf_put(b, " ", 1);
  model_where(b, n->w);
  buf_put(b, "\n", 1);
  for (size_t i = 0; i < text.n;) {
    const char *e = memchr(text.d + i, '\n', text.n - i);
    size_t len = (size_t)(e - text.d) + 1 - i;
    indent(b, depth); buf_put(b, text.d + i, len);
    i += len;
  }
  if (n->k == FP_RULE) {                         /* outside identity: annotations are claims about the rule */
    const fp_rule *r = &w->rules.v[n->id];
    model_notes(b, w, r->notes, -1, depth + 1);
    for (int k = 0; k < r->na; k++) model_notes(b, w, r->arm[k].notes, k, depth + 1);
  } else model_notes(b, w, w->shapes.v[n->id].notes, -1, depth + 1);
  if (n->k == FP_RULE && w->rules.v[n->id].means >= 0) {   /* outside identity: the meaning is not the rule */
    const Meaning *m = &w->meanings.v[w->rules.v[n->id].means];
    indent(b, depth + 1); buf_puts(b, "means "); model_where(b, m->at); buf_put(b, "\n", 1);
    put_meaning_lines(b, w, m, depth + 2);
  }
  indent(b, depth); buf_puts(b, "end\n");
  free(text.d);
}

void model_node(Buf *b, World *w, int32_t id, int depth) {
  const fp_node *n = &w->nodes.v[id];
  size_t from = b->n;
  switch (n->k) {
    case FP_STMT:
      indent(b, depth); buf_puts(b, "stmt "); model_toks(b, w, n->t.t, n->t.n); end_line(b, from);
      break;
    case FP_IF:
      indent(b, depth); buf_puts(b, "if "); model_toks(b, w, n->t.t, n->t.n); end_line(b, from);
      put_body(b, w, n->a, n->na, depth + 1);
      if (n->nb) { indent(b, depth); buf_puts(b, "else\n"); put_body(b, w, n->b, n->nb, depth + 1); }
      indent(b, depth); buf_puts(b, "end\n");
      break;
    default: put_definition(b, w, n, depth);
  }
}

/* A state or slice declaration, or a meaning not attached to a rule. */
static void put_extra(Buf *b, World *w, const Extra *x) {
  size_t from = b->n;
  put_sym(b, w, x->kind); buf_put(b, " ", 1); model_where(b, x->at);
  if (x->meaning < 0) { buf_put(b, " ", 1); model_toks(b, w, x->toks.t, x->toks.n); end_line(b, from); return; }
  const Meaning *m = &w->meanings.v[x->meaning];
  if (m->pat) { buf_put(b, " ", 1); model_pattern(b, w, m->pat, m->np); }
  buf_put(b, "\n", 1);
  put_meaning_lines(b, w, m, 1);
  buf_puts(b, "end\n");
}

void dump_model(World *w, Buf *b, const Ids *top, const Ids *over) {
  buf_puts(b, "fiat-model 2\n");
  put_body(b, w, top->v, top->n, 0);
  if (over->n) { buf_puts(b, "overlays\n"); put_body(b, w, over->v, over->n, 1); buf_puts(b, "end\n"); }
  for (i64 i = 0; i < w->extras.n; i++) put_extra(b, w, &w->extras.v[i]);
}
