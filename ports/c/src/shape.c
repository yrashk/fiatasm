/* shape.c – shape windows (SPEC 5): does a run of statements fit a shape, and with what captures.
 *
 * Layer: under exec.c. window() tries the visible shapes, newest first (overlay shapes above the
 * program's), against the items starting at it[0]. A shape is a list of lines: statement patterns,
 * gaps (NAME... MIN, MAX: that many plain statements, shortest first, optionally excluding some)
 * and blocks (NAME...: anything up to the next line's match, with nested openers closed). Captures
 * must agree across lines; the guard must be known and true.
 * Speed deviations from fiat0 (docs/PORTS.md), neither changing a result:
 * - per-window line cache: nothing executes while a window fits, so an item's instantiated line
 *   cannot change during it; Item.line caches it for generation World.line_gen;
 * - first-word skip: a shape whose first line starts with a literal word other than the
 *   statement's first word cannot fit, so fit() is not tried. */
#include "fp_internal.h"

fp_span item_line(World *w, const Item *i) {
  const fp_node *n = &w->nodes.v[i->node];
  if (n->k != FP_STMT) return (fp_span){NULL, -1};
  if (!w->line_gen) return inst(w, n->t, &i->scope);
  Item *m = (Item *)i;                           /* items live in writable arenas; only the cache changes */
  if (m->line_gen != w->line_gen) { m->line = inst(w, n->t, &i->scope); m->line_gen = w->line_gen; }
  return m->line;
}

static bool hit(World *w, const fp_sline *l, fp_span t, const Cap **c) { return t.n > 0 && match(w, l->pat, l->np, t.t, t.n, c); }

/* Every capture in m that caps already binds is bound to the same tokens. */
static bool agree(const Cap *caps, const Cap *m, const char *exclude) {
  for (; m; m = m->next) {
    const Cap *h = lookup(caps, m->name);
    if (h && (h->is_run || !same_toks(h->toks.t, h->toks.n, m->toks.t, m->toks.n, exclude))) return false;
  }
  return true;
}

/* t contains x, at any depth; a one-name x also matches another name for the same register
 * (equal value and class). */
static bool mentions(World *w, fp_span t, fp_span x) {
  for (i64 i = 0; i < t.n; i++) {
    if (t.t[i].k == FP_GRP && mentions(w, (fp_span){t.t[i].p, t.t[i].n}, x)) return true;
    if (i + x.n <= t.n && same_toks(t.t + i, x.n, x.t, x.n, NULL)) return true;
    if (x.n == 1 && t.t[i].k == FP_ID && x.t[0].k == FP_ID) {
      Val a = value_of(w, t.t[i].sym), b = value_of(w, x.t[0].sym);
      if (a.st == V_INT && b.st == V_INT && a.cls >= 0 && a.cls == b.cls && a.v == b.v) return true;
    }
  }
  return false;
}

/* A gap statement that an exclusion (`! PATTERN`, `! has NAME`) rules out. */
static bool excluded(World *w, const fp_not *z, fp_span t, const Cap *caps) {
  if (z->has >= 0) {
    const Cap *c = lookup(caps, z->has);
    return c && !c->is_run && mentions(w, t, c->toks);
  }
  const Cap *m = NULL;
  return t.n > 0 && match(w, z->pat, z->np, t.t, t.n, &m) && agree(caps, m, NULL);
}

/* The fitted lines pass their exclusions and the guard. */
static bool allowed(World *w, int32_t si, const Cap *caps) {
  const fp_shape *s = &w->shapes.v[si];
  for (int k = 0; k < s->nl; k++) {
    const Cap *run = s->l[k].nn ? lookup(caps, s->l[k].many) : NULL;
    if (!run) continue;
    for (i64 e = 0; e < run->nitems; e++) {
      fp_span t = item_line(w, &run->items[e]);
      for (int q = 0; q < s->l[k].nn; q++) if (excluded(w, &s->l[k].nots[q], t, caps)) return false;
    }
  }
  if (!s->guard.n) return true;
  Scope sc = {caps, true, w->pos, ""};
  Val v = eval(w, inst(w, s->guard, &sc));     /* a fact: unknown counts as false */
  return v.st == V_INT && v.v;
}

/* Fit shape si's lines from k on to items from i on. */
static bool fit(World *w, int32_t si, int k, const Item *it, i64 n, i64 i, const Cap *caps, Fit *out) {
  const fp_shape *s = &w->shapes.v[si];
  if (k == s->nl) {
    if (!allowed(w, si, caps)) return false;
    out->shape = si; out->caps = caps; out->used = i;
    return true;
  }
  const fp_sline *l = &s->l[k];
  const Cap *m = NULL;
  if (l->many < 0) {                             /* a statement */
    if (i >= n || !hit(w, l, item_line(w, &it[i]), &m) || !agree(caps, m, fp_ops[OP_DOLLAR])) return false;
    for (; m; m = m->next) if (!lookup(caps, m->name)) caps = bind(w, caps, m->name, m->toks);
    return fit(w, si, k + 1, it, n, i + 1, caps, out);
  }
  if (l->hi >= 0) {                              /* a gap: MIN to MAX plain statements, shortest first */
    for (i64 j = i; j < n && j <= i + l->hi; j++) {
      if (j > i && w->nodes.v[it[j - 1].node].k != FP_STMT) return false;
      if (j - i >= l->lo && fit(w, si, k + 1, it, n, j, bind_run(w, caps, l->many, &it[i], j - i), out)) return true;
    }
    return false;
  }
  for (i64 j = i, depth = 0; j < n; j++) {       /* a block: nested openers need their own closers */
    fp_span t = item_line(w, &it[j]);
    if (hit(w, &s->l[k + 1], t, &m)) {
      if (depth) depth--;
      else if (fit(w, si, k + 1, it, n, j, bind_run(w, caps, l->many, &it[i], j - i), out)) return true;
    } else if (hit(w, &s->l[0], t, &m)) depth++;
  }
  return false;
}

bool window(World *w, const Item *it, i64 n, Fit *out) {
  int32_t s = w->overshapes >= 0 ? w->overshapes : w->shapes_head;
  if (s < 0) return false;
  w->line_gen = ++w->line_gens;                  /* nothing runs inside a window, so lines can be cached */
  fp_span first = item_line(w, it);
  bool found = false;
  if (first.n > 0)
    for (; s >= 0; s = w->shapes.v[s].older) {
      const fp_sline *l0 = &w->shapes.v[s].l[0];
      if (l0->many < 0 && l0->np && l0->pat[0].lit && !same_tok(first.t, &l0->pat[0].t)) continue;   /* first-word skip */
      if (fit(w, s, 0, it, n, 0, NULL, out)) { found = true; break; }
    }
  w->line_gen = 0;
  return found;
}
