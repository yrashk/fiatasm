/* match.c – patterns, captures and instantiation (SPEC 4).
 *
 * Layer: under shape.c and exec.c. Captures are immutable linked lists in the scratch arena, newest
 * first, so backtracking restores a list by keeping the old head. A capture takes one or more
 * tokens up to a top-level comma, never splitting brackets; a classed capture (NAME:CLASS) takes
 * one name whose value has that class. inst() puts captures, `$` and local names into a node's
 * tokens; its result lives in scratch. */
#include "fp_internal.h"

const Cap *bind(World *w, const Cap *c, int32_t s, fp_span t) {
  Cap *x = grab(&w->scratch, sizeof *x);
  x->name = s; x->toks = t; x->next = c;
  return x;
}

const Cap *bind_run(World *w, const Cap *c, int32_t s, const Item *items, i64 n) {
  Cap *x = grab(&w->scratch, sizeof *x);
  x->name = s; x->items = items; x->nitems = n; x->is_run = true; x->next = c;
  return x;
}

bool match(World *w, const fp_pat *p, int np, const fp_tok *t, i64 nt, const Cap **caps) {
  if (!np) return !nt;
  if (!nt) return false;
  if (p->lit) return same_tok(t, &p->t) && match(w, p + 1, np - 1, t + 1, nt - 1, caps);
  const Cap *was = *caps;
  if (p->cls >= 0) {
    if (t->k != FP_ID) return false;
    Val v = value_of(w, t->sym);
    if (v.st == V_UNKNOWN || v.cls != p->cls) return false;
    *caps = bind(w, was, p->cap, (fp_span){t, 1});
    if (match(w, p + 1, np - 1, t + 1, nt - 1, caps)) return true;
    *caps = was;
    return false;
  }
  for (i64 e = 0, depth = 0; e < nt;) {           /* shortest capture first */
    const fp_tok *x = &t[e];
    if (x->k == FP_OP) {
      if (x->op == fp_ops[OP_LP] || x->op == fp_ops[OP_LB]) depth++;
      else if (x->op == fp_ops[OP_RP] || x->op == fp_ops[OP_RB]) { if (!depth--) return false; }
      else if (x->op == fp_ops[OP_COMMA] && !depth) return false;
    }
    e++;
    if (!depth) {
      *caps = bind(w, was, p->cap, (fp_span){t, e});
      if (match(w, p + 1, np - 1, t + e, nt - e, caps)) return true;
      *caps = was;
    }
  }
  return false;
}

/* A list edge: a group standing alone between commas or brackets is spliced flat. */
static bool is_edge(const fp_tok *t) {
  return t->k == FP_OP && (t->op == fp_ops[OP_COMMA] || t->op == fp_ops[OP_LB] || t->op == fp_ops[OP_RB]);
}

/* .local in a rule or shape body: ~CELL PATH .local, unique per expansion; at top level: LABEL.local. */
static int32_t local_name(World *w, int32_t s, const char *path) {
  Buf b = {0};
  const Sym *y = sym(w, s);
  if (*path) buf_printf(&b, "~%lld%s", (long long)w->cell, path);
  else buf_put(&b, sym(w, w->scope)->name, (size_t)sym(w, w->scope)->len);
  buf_put(&b, y->name, (size_t)y->len);
  int32_t r = intern(w, b.d, (int)b.n);
  free(b.d);
  return r;
}

fp_span inst(World *w, fp_span t, const Scope *sc) {
  fp_tok *o = grab(&w->scratch, sizeof *o * (size_t)(t.n + 1));
  i64 grouped = 0;                               /* tokens inside multi-token captures */
  for (i64 i = 0; i < t.n; i++) {
    fp_tok x = t.t[i];
    const Cap *c;
    if (x.k == FP_ID && !is_run_name(w, x.sym) && (c = lookup(sc->caps, x.sym)) && !c->is_run) {
      if (c->toks.n == 1) x = c->toks.t[0];
      else { memset(&x, 0, sizeof x); x.k = FP_GRP; x.n = c->toks.n; x.p = c->toks.t; grouped += x.n; }
    } else if (x.k == FP_OP && x.op == fp_ops[OP_DOLLAR] && sc->has_pos) {
      memset(&x, 0, sizeof x); x.k = FP_POS; x.v = sc->pos;
    } else if (x.k == FP_ID && sym(w, x.sym)->name[0] == '.') {
      x.sym = local_name(w, x.sym, sc->path); x.local = 1;
    }
    o[i] = x;
  }
  if (!grouped) return (fp_span){o, t.n};
  fp_tok *r = grab(&w->scratch, sizeof *r * (size_t)(t.n + grouped));
  i64 n = 0;
  for (i64 i = 0; i < t.n; i++) {
    if (o[i].k == FP_GRP && (i < 2 || is_edge(&o[i - 1])) && (i + 1 == t.n || is_edge(&o[i + 1]))) {
      const fp_tok *g = o[i].p;
      for (i64 j = 0; j < o[i].n; j++) r[n++] = g[j];
    } else r[n++] = o[i];
  }
  return (fp_span){r, n};
}
