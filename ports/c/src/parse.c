/* parse.c – the parser (SPEC 2-5, port level L1): loaded lines to nodes, rules and shapes.
 *
 * Nodes, rules and shapes are appended to the World's tables in creation order, children before
 * parents; build.c replays the same order, so ids match. Child id lists are moved into perm.
 * While a rule or shape body is parsed its capture names are marked Sym.captured, so that
 * `ghost NAME` with a captured NAME does not declare a ghost. A source `with "path"` at top level
 * queues an overlay file (Ctx.src_overlays) instead of becoming a node. Annotations the loader
 * stacked on a rule header, an arm's `|` line or a shape's `rule` line are kept there (SPEC 13,
 * inert); those on any other line are dropped. */
#include "fp_internal.h"

fp_node node_new(int kind, fp_span t, fp_where at) {
  fp_node n;
  memset(&n, 0, sizeof n);
  n.k = kind; n.t = t; n.w = at; n.id = -1;
  return n;
}

static int32_t add_node(World *w, Ids *out, fp_node n) {
  if (n.k == FP_STMT && n.t.n > 1 && isid(&n.t.t[0], KW_GHOST) && n.t.t[1].k == FP_ID && !sym(w, n.t.t[1].sym)->captured)
    sym(w, n.t.t[1].sym)->ghost = true;
  int32_t id = (int32_t)w->nodes.n;
  *VEC_PUSH(w->nodes) = n;
  *VEC_PUSH(*out) = id;
  return id;
}

const int32_t *keep_ids(World *w, Ids *v) {
  int32_t *r = grab(&w->perm, sizeof *r * (size_t)(v->n + 1));
  if (v->n) memcpy(r, v->v, sizeof *r * (size_t)v->n);
  free(v->v);
  return r;
}

/* HEAD (NAME | NAME : CLASS | "word" | literal)...: the head and quoted words are literal. */
fp_pat *pattern(World *w, fp_span t, int *np, fp_where at) {
  if (!t.n || t.t[0].k != FP_ID) die(w, at, "a rule begins with a word");
  fp_pat *p = grab(&w->perm, sizeof *p * (size_t)t.n);
  int n = 0;
  p[n].lit = 1; p[n].t = t.t[0]; p[n].cls = -1; n++;
  for (i64 i = 1; i < t.n; i++) {
    fp_tok x = t.t[i];
    fp_pat *q = &p[n++];
    q->cls = -1;
    if (x.k == FP_ID) {
      q->t = x; q->cap = x.sym;
      if (i + 2 < t.n && isop(&t.t[i + 1], OP_COLON) && t.t[i + 2].k == FP_ID) { q->cls = t.t[i + 2].sym; i += 2; }
    } else if (x.k == FP_STR) {
      q->lit = 1; q->t.k = FP_ID; q->t.sym = intern(w, x.p, (int)x.n);
    } else {
      q->lit = 1; q->t = x;
    }
  }
  *np = n;
  return p;
}

static void mark_captures(World *w, const fp_pat *p, int n, int32_t run, bool on) {
  for (int i = 0; i < n; i++) if (!p[i].lit) sym(w, p[i].cap)->captured = on;
  if (run >= 0) sym(w, run)->captured = on;
}

static bool at_end(const World *w, i64 p) {
  return p < w->lines.n && w->lines.v[p].toks.n == 1 && isid(&w->lines.v[p].toks.t[0], KW_END);
}
static bool begins_id(const World *w, i64 p, int32_t s) { return p < w->lines.n && isid(&w->lines.v[p].toks.t[0], s); }
static bool begins_op(const World *w, i64 p, enum Op o) { return p < w->lines.n && isop(&w->lines.v[p].toks.t[0], o); }

/* NAME : as a two-item pattern: a capture, then the literal colon. */
static fp_pat *label_pattern(World *w, const fp_tok *x) {
  fp_pat *p = grab(&w->perm, sizeof *p * 2);
  p[0].t = x[0]; p[0].cap = x[0].sym; p[0].cls = -1;
  p[1].lit = 1; p[1].t = x[1]; p[1].cls = -1;
  return p;
}

/* `! PATTERN`, `! NAME :` or `! has NAME` after a gap; stored newest first (model order). */
static void parse_exclusion(World *w, fp_sline *gap, fp_span x, fp_where at) {
  fp_not *nots = grab(&w->perm, sizeof *nots * (size_t)(gap->nn + 1));
  if (gap->nn) memcpy(nots + 1, gap->nots, sizeof *nots * (size_t)gap->nn);
  gap->nots = nots; gap->nn++;
  fp_not *z = &nots[0];
  z->has = -1;
  if (x.n == 3 && isid(&x.t[1], KW_HAS) && x.t[2].k == FP_ID) z->has = x.t[2].sym;
  else if (x.n == 3 && x.t[1].k == FP_ID && isop(&x.t[2], OP_COLON)) { z->pat = label_pattern(w, x.t + 1); z->np = 2; }
  else z->pat = pattern(w, cut(x, 1, x.n), &z->np, at);
}

/* rule / lines / => [if GUARD] / body / end. p is the bare `rule` line. */
static i64 parse_shape(World *w, Ids *out, i64 p, fp_where at) {
  i64 q = p + 1;
  while (q < w->lines.n && !begins_op(w, q, OP_ARROW)) q++;
  if (q == w->lines.n) die(w, at, "shape has no =>");
  fp_shape s;
  memset(&s, 0, sizeof s);
  s.older = -1; s.w = at; s.notes = w->lines.v[p].notes;
  s.l = grab(&w->perm, sizeof *s.l * (size_t)(q - p));
  for (i64 i = p + 1; i < q; i++) {
    fp_span x = w->lines.v[i].toks;
    fp_where xw = w->lines.v[i].at;
    fp_sline *l = &s.l[s.nl], *prev = s.nl ? l - 1 : NULL;
    memset(l, 0, sizeof *l);
    l->many = -1;
    if (x.t[0].k == FP_ID && is_run_name(w, x.t[0].sym)) {
      l->many = x.t[0].sym; l->hi = -1;            /* NAME...: a block; NAME... MIN, MAX: a gap */
      if (x.n == 4 && x.t[1].k == FP_NUM && isop(&x.t[2], OP_COMMA) && x.t[3].k == FP_NUM && x.t[1].v >= 0 && x.t[1].v <= x.t[3].v) {
        l->lo = x.t[1].v; l->hi = x.t[3].v > MAX_GAP ? MAX_GAP : x.t[3].v;
      } else if (x.n != 1) die(w, xw, "a gap is NAME... MIN, MAX");
    } else if (isop(&x.t[0], OP_BANG)) {
      if (!prev || prev->many < 0 || prev->hi < 0) die(w, xw, "! follows a gap");
      parse_exclusion(w, prev, x, xw);
      continue;
    } else if (x.n == 2 && x.t[0].k == FP_ID && isop(&x.t[1], OP_COLON)) {
      l->pat = label_pattern(w, x.t); l->np = 2;
    } else l->pat = pattern(w, x, &l->np, xw);
    if (prev && l->many >= 0 && prev->many >= 0) die(w, xw, "two open runs in a row");
    s.nl++;
  }
  if (!s.nl || s.l[0].many >= 0 || s.l[s.nl - 1].many >= 0) die(w, at, "a shape begins and ends with a statement");
  fp_span g = w->lines.v[q].toks;
  if (g.n > 1) {
    if (!isid(&g.t[1], KW_IF)) die(w, at, "expected => or => if E");
    s.guard = cut(g, 2, g.n);
  }
  for (int i = 0; i < s.nl; i++) mark_captures(w, s.l[i].pat, s.l[i].np, s.l[i].many, true);
  Ids body = {0};
  p = parse(w, &body, q + 1, true);
  if (!at_end(w, p)) die(w, at, "block has no end");
  for (int i = 0; i < s.nl; i++) mark_captures(w, s.l[i].pat, s.l[i].np, s.l[i].many, false);
  s.nbody = body.n; s.body = keep_ids(w, &body);
  fp_node n = node_new(FP_SHAPE, (fp_span){0, 0}, at);
  n.id = (int32_t)w->shapes.n;
  *VEC_PUSH(w->shapes) = s;
  add_node(w, out, n);
  return p + 1;
}

typedef VEC(fp_arm) Arms;

static void add_arm(Arms *arms, fp_span guard, Ids *body, fp_notes notes, World *w) {
  fp_arm *a = VEC_PUSH(*arms);
  a->guard = guard; a->nbody = body->n; a->body = keep_ids(w, body); a->notes = notes;
}

/* rule PATTERN => STMT, or rule PATTERN / body / end, or rule PATTERN / | GUARD [=> STMT] ... / end. */
static i64 parse_rule(World *w, Ids *out, i64 p) {
  fp_span t = w->lines.v[p].toks;
  fp_where at = w->lines.v[p].at;
  i64 arrow = find_op(t, OP_ARROW);
  fp_rule r;
  memset(&r, 0, sizeof r);
  r.older = -1; r.w = at; r.means = w->lines.v[p].means; r.notes = w->lines.v[p].notes;
  Arms arms = {0};
  if (arrow >= 0) {
    r.pat = pattern(w, cut(t, 1, arrow), &r.np, at);
    mark_captures(w, r.pat, r.np, -1, true);
    Ids body = {0};
    add_node(w, &body, node_new(FP_STMT, cut(t, arrow + 1, t.n), at));
    add_arm(&arms, (fp_span){0, 0}, &body, (fp_notes){0}, w);
    p++;
  } else {
    r.pat = pattern(w, cut(t, 1, t.n), &r.np, at);
    p++;
    mark_captures(w, r.pat, r.np, -1, true);
    if (!begins_op(w, p, OP_BAR)) {
      Ids body = {0};
      p = parse(w, &body, p, true);
      add_arm(&arms, (fp_span){0, 0}, &body, (fp_notes){0}, w);
    } else while (begins_op(w, p, OP_BAR)) {
      fp_span x = w->lines.v[p].toks;
      fp_where xw = w->lines.v[p].at;
      fp_notes notes = w->lines.v[p].notes;
      i64 b = find_op(x, OP_ARROW);
      Ids body = {0};
      fp_span guard;
      if (b >= 0) { guard = cut(x, 1, b); add_node(w, &body, node_new(FP_STMT, cut(x, b + 1, x.n), xw)); p++; }
      else { guard = cut(x, 1, x.n); p = parse(w, &body, p + 1, true); }
      add_arm(&arms, guard, &body, notes, w);
    }
    if (!at_end(w, p)) die(w, at, "block has no end");
    p++;
  }
  mark_captures(w, r.pat, r.np, -1, false);
  r.arm = grab(&w->perm, sizeof *r.arm * (size_t)(arms.n + 1));
  if (arms.n) memcpy(r.arm, arms.v, sizeof *r.arm * (size_t)arms.n);
  r.na = (int)arms.n;
  free(arms.v);
  fp_node n = node_new(FP_RULE, (fp_span){0, 0}, at);
  n.id = (int32_t)w->rules.n;
  *VEC_PUSH(w->rules) = r;
  add_node(w, out, n);
  return p;
}

/* if COND / body / [else / body /] end */
static i64 parse_if(World *w, Ids *out, i64 p) {
  fp_span t = w->lines.v[p].toks;
  fp_where at = w->lines.v[p].at;
  Ids a = {0}, b = {0};
  p = parse(w, &a, p + 1, true);
  if (begins_id(w, p, KW_ELSE)) p = parse(w, &b, p + 1, true);
  if (!at_end(w, p)) die(w, at, "block has no end");
  fp_node n = node_new(FP_IF, cut(t, 1, t.n), at);
  n.na = a.n; n.a = keep_ids(w, &a);
  n.nb = b.n; n.b = keep_ids(w, &b);
  add_node(w, out, n);
  return p + 1;
}

/* Parse lines from p into out until the end of the lines, or, when inner, the end of a block
 * (`end`, `else` or `|`, which is not consumed). Returns the next line. */
i64 parse(World *w, Ids *out, i64 p, bool inner) {
  while (p < w->lines.n) {
    fp_span t = w->lines.v[p].toks;
    fp_where at = w->lines.v[p].at;
    const fp_tok *h = &t.t[0];
    if (inner && (isid(h, KW_END) || isid(h, KW_ELSE) || isop(h, OP_BAR))) return p;
    if (!inner && !w->ctx->loading_overlay && isid(h, KW_WITH)) {
      if (t.n != 2 || t.t[1].k != FP_STR) die(w, at, "with \"path\"");
      *VEC_PUSH(w->ctx->src_overlays) = xstrdup(resolve(w, at.file, t.t[1].p, t.t[1].n));
      p++;
    } else if (isid(h, KW_IF)) p = parse_if(w, out, p);
    else if (isid(h, KW_RULE)) p = t.n == 1 ? parse_shape(w, out, p, at) : parse_rule(w, out, p);
    else if (isid(h, KW_END)) die(w, at, "stray end");
    else if (isid(h, KW_ELSE)) die(w, at, "stray else");
    else { add_node(w, out, node_new(FP_STMT, t, at)); p++; }
  }
  return p;
}
