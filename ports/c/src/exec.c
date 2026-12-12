/* exec.c – execution and settling (SPEC 3-6, 12; port level L2).
 *
 * Layer: the top of the engine. settle() runs the top-level nodes round after round until no
 * decree, ghost or arm floor changes (SPEC 3); each top-level cell starts with an empty scratch
 * arena. run_items() walks a list of items: a run capture (NAME...) splices its statements in,
 * a fitting shape window runs the shape's body, anything else is exec'd. apply() picks the
 * newest rule for a statement's head whose pattern matches and the first arm whose guard holds,
 * at or above the ratchet floor recorded for this rule path (SPEC 6); `next` continues below the
 * rule an arm runs under. Rule paths (World.dyn) name each expansion: "" at top level, then
 * ".N" per rule application or shape expansion. Nesting deeper than MAX_DEPTH is fatal.
 * While World.trace is set (an L3 query, query.c), exec reports each statement, apply_shape each
 * window and apply the rule and arm it took; a normal build pays one null check at each. */
#include "fp_internal.h"

static void run_items(World *w, Item *it, i64 n, int depth);

/* PARENT.N in scratch: the path of the Nth expansion under PARENT. */
static const char *rule_path(World *w, const char *parent, i64 n) {
  char b[4096];
  int l = snprintf(b, sizeof b, "%s.%lld", parent, (long long)n);
  if (l >= (int)sizeof b) die(w, w->at, "rules nest too deep");
  char *r = grab(&w->scratch, (size_t)l + 1);
  memcpy(r, b, (size_t)l + 1);
  return r;
}

/* Run node ids v in scope sc. */
static void run_body(World *w, const int32_t *v, i64 nv, const Scope *sc, int depth) {
  Item *it = grab(&w->scratch, sizeof *it * (size_t)(nv + 1));
  for (i64 i = 0; i < nv; i++) { it[i].node = v[i]; it[i].scope = *sc; }
  run_items(w, it, nv, depth);
}

void apply_shape(World *w, const Fit *fit, int depth) {
  if (w->trace) trace_shape(w, fit);
  if (depth > MAX_DEPTH) die(w, w->at, "rules nest too deep");
  const char *was = w->dyn, *me = rule_path(w, w->dyn, w->count++);
  i64 saved = w->count;
  w->count = 0; w->dyn = me;
  const fp_shape *s = &w->shapes.v[fit->shape];
  Scope sc = {fit->caps, true, w->pos, me};
  run_body(w, s->body, s->nbody, &sc, depth + 1);
  w->count = saved; w->dyn = was;
  if (w->trace) trace_pop(w);
}

/* NAME... alone, captured: the captured statements in its place. */
static const Cap *run_capture(World *w, const Item *i) {
  const fp_node *x = &w->nodes.v[i->node];
  if (x->k != FP_STMT || x->t.n != 1 || x->t.t[0].k != FP_ID || !is_run_name(w, x->t.t[0].sym)) return NULL;
  return lookup(i->scope.caps, x->t.t[0].sym);
}

static void run_items(World *w, Item *it, i64 n, int depth) {
  for (i64 i = 0; i < n;) {
    const Cap *c = run_capture(w, &it[i]);
    if (c) {
      Item *j = grab(&w->scratch, sizeof *j * (size_t)(n + c->nitems));
      memcpy(j, it, sizeof *j * (size_t)i);
      if (c->nitems) memcpy(j + i, c->items, sizeof *j * (size_t)c->nitems);
      memcpy(j + i + c->nitems, it + i + 1, sizeof *j * (size_t)(n - i - 1));
      it = j; n += c->nitems - 1;
      continue;
    }
    Fit fit;
    if (window(w, it + i, n - i, &fit)) { apply_shape(w, &fit, depth); i += fit.used; continue; }
    Scope sc = it[i].scope;
    if (!sc.has_pos) { sc.has_pos = true; sc.pos = w->pos; }
    exec(w, it[i].node, &sc, depth);
    i++;
  }
}

/* ---------------------------------------------------------------- rules */
/* Apply the rules for t's head; skip >= 0: only rules below it (`next`). */
static void apply(World *w, fp_span t, int depth, int32_t skip) {
  int32_t head = t.t[0].sym, r = first_rule(w, head);
  if (skip >= 0) {
    while (r >= 0 && r != skip) r = rule_below(w, r, head);
    r = r >= 0 ? rule_below(w, r, head) : first_rule(w, head);
  }
  const char *me = rule_path(w, w->dyn, w->count);
  Buf b = {0};
  buf_printf(&b, "^%lld", (long long)w->cell);
  buf_puts(&b, me);
  int32_t floor_sym = intern(w, b.d, (int)b.n);  /* ^CELL PATH: this rule path's ratchet floor */
  free(b.d);
  i64 floor = sym(w, floor_sym)->floor, idx = -1, hits = 0, here = w->pos;
  for (; r >= 0; r = rule_below(w, r, head)) {
    const Cap *caps = NULL;
    const fp_rule *rule = &w->rules.v[r];
    if (!match(w, rule->pat, rule->np, t.t, t.n, &caps)) continue;
    if (!hits++) w->count++;
    for (int i = 0; i < rule->na; i++) {
      const fp_arm *arm = &w->rules.v[r].arm[i];
      if (++idx < floor) continue;
      Scope sc = {caps, true, here, me};
      if (arm->guard.n) {
        Val v = eval(w, inst(w, arm->guard, &sc));
        if (v.st == V_INT) { if (!v.v) continue; }
        else diag(w, "guard: unknown value");    /* true for now; fatal if it never resolves */
      }
      if (idx != sym(w, floor_sym)->floor && idx) { sym(w, floor_sym)->floor = idx; w->changed = w->moved = true; }
      if (w->trace) trace_rule(w, r, i);
      const char *was = w->dyn;
      i64 saved = w->count;
      int32_t held = w->under;
      w->count = 0; w->dyn = sc.path = rule_path(w, me, idx); w->under = r;
      run_body(w, arm->body, arm->nbody, &sc, depth + 1);
      w->count = saved; w->dyn = was; w->under = held;
      return;
    }
  }
  diag(w, "%s: %s", hits ? "no arm applies" : "no rule", sym(w, head)->name);
}

/* ---------------------------------------------------------------- statements */
static void emit_le(World *w, i64 v, int width) {
  uint8_t b[8];
  for (int i = 0; i < width; i++) b[i] = (uint8_t)((u64)v >> (8 * i));
  buf_put(&w->out, b, (size_t)width);
  w->pos += width;
}

/* ghost NAME = E | ghost NAME[E] = E | ... = ? (forget) */
static void set_ghost(World *w, fp_span t) {
  i64 i = 2, index = 0;
  bool mem = false;
  if (t.n > 2 && isop(&t.t[2], OP_LB)) {
    i64 j = find_op(t, OP_EQ);
    if (j < 0) j = t.n;
    mem = true;
    Val v = eval(w, cut(t, 3, j - 1));
    if (v.st != V_INT) { diag(w, "ghost: unknown index"); return; }
    index = v.v; i = j;
  }
  if (i >= t.n || t.t[1].k != FP_ID || !isop(&t.t[i], OP_EQ)) { diag(w, "ghost NAME = E, or ghost NAME[E] = E"); return; }
  int32_t s = t.t[1].sym;
  if (!sym(w, s)->ghost) { diag(w, "ghost: %s is not a ghost", sym(w, s)->name); return; }
  fp_span e = cut(t, i + 1, t.n);
  Val v = UNKNOWN_VAL;
  if (!(e.n == 1 && isop(&e.t[0], OP_QUESTION))) {
    v = eval(w, e);
    if (v.st == V_UNKNOWN) diag(w, "ghost: unknown value");
    if (v.st == V_INT && e.n == 1 && e.t[0].k == FP_ID) v.cls = value_of(w, e.t[0].sym).cls;
  }
  if (mem) {
    GhostCell *g = ghost_cell(w, s, index);
    g->v = v; g->round = w->round;
  } else {
    Sym *y = sym(w, s);
    y->gval = v; y->ground = w->round; y->gflow = w->flow;
  }
}

/* let NAME [: CLASS] = EXPR */
static void stmt_let(World *w, fp_span t) {
  int32_t cls = -1;
  i64 i = 2;
  if (t.n > 3 && isop(&t.t[2], OP_COLON)) { cls = t.t[3].k == FP_ID ? t.t[3].sym : -1; i = 4; }
  if (i >= t.n || !isop(&t.t[i], OP_EQ) || t.t[1].k != FP_ID) { diag(w, "let NAME [: CLASS] = EXPR"); return; }
  Val a = eval(w, cut(t, i + 1, t.n));
  if (a.st == V_BYTES) diag(w, "a name holds a number");
  else if (a.st == V_UNKNOWN) diag(w, "let: unknown value");
  else decree(w, t.t[1].sym, a.v, a.addr, cls);
}

/* emit WIDTH, V... : little-endian; a byte string emits each byte at WIDTH. */
static void stmt_emit(World *w, fp_span r) {
  i64 i = 0;
  Val wv = eval(w, next_item(r, &i));
  if (wv.st != V_INT || (wv.v != 1 && wv.v != 2 && wv.v != 4 && wv.v != 8)) { diag(w, "emit: width is 1, 2, 4 or 8"); return; }
  int width = (int)wv.v;
  while (i <= r.n) {
    Val a = eval(w, next_item(r, &i));
    if (a.st == V_BYTES) { for (i64 j = 0; j < a.v; j++) emit_le(w, a.b[j], width); continue; }
    if (a.st == V_UNKNOWN) { diag(w, "emit: unknown value"); a.v = 0; }
    else if (width < 8 && (a.v < -((i64)1 << (8 * width - 1)) || a.v >= (i64)1 << 8 * width))
      diag(w, "emit: %lld does not fit %d bytes", (long long)a.v, width);
    emit_le(w, a.v, width);
  }
}

/* fill COUNT [, BYTE] */
static void stmt_fill(World *w, fp_span r) {
  i64 i = 0;
  Val v = eval(w, next_item(r, &i));
  i64 count = v.v, byte = 0;
  if (v.st != V_INT || count < 0 || count > MAX_FILL) { diag(w, "fill: bad count"); count = 0; }
  if (i <= r.n) {
    Val b = eval(w, next_item(r, &i));
    if (b.st != V_INT) diag(w, "fill: unknown byte");
    else byte = b.v;
  }
  uint8_t c = (uint8_t)byte;
  w->pos += count;
  while (count--) buf_put(&w->out, &c, 1);
}

void exec(World *w, int32_t node, const Scope *sc, int depth) {
  if (depth > MAX_DEPTH) die(w, w->at, "rules nest too deep");
  const fp_node *n = &w->nodes.v[node];
  if (n->k == FP_IF) {
    Val v = eval(w, inst(w, n->t, sc));
    if (v.st != V_INT) { diag(w, "if: condition is unknown"); v = UNKNOWN_VAL; }
    if (v.v) run_body(w, n->a, n->na, sc, depth);
    else run_body(w, n->b, n->nb, sc, depth);
    return;
  }
  if (n->k != FP_STMT) die(w, n->w, "rule inside a block");
  fp_span t = inst(w, n->t, sc);
  if (w->trace) trace_stmt(w, t);                /* an L3 query records the statement (query.c) */
  int32_t h = t.n && t.t[0].k == FP_ID ? t.t[0].sym : -1;
  if (h < 0) diag(w, "statement begins with a word");
  else if (t.n == 2 && isop(&t.t[1], OP_COLON)) {   /* LABEL: */
    decree(w, h, w->pos, 1, -1);
    w->flow++;
    if (!*sc->path && !t.t[0].local) w->scope = h;
  } else {
    fp_span rest = cut(t, 1, t.n);
    switch (h) {
      case KW_LET: stmt_let(w, t); break;
      case KW_EMIT: stmt_emit(w, rest); break;
      case KW_FILL: stmt_fill(w, rest); break;
      case KW_ORG: {
        Val v = eval(w, rest);
        if (v.st == V_INT) { w->org = v.v; w->has_org = true; }
        else diag(w, "org: unknown");
        break;
      }
      case KW_ASSERT: {
        i64 i = 0;
        Val v = eval(w, next_item(rest, &i));
        if (v.st != V_INT) diag(w, "assert: unknown");
        else if (!v.v) {                           /* a why that is one string token after the comma joins the message */
          const fp_tok *y = rest.t + i;
          if (i == rest.n - 1 && y->k == FP_STR) {
            buf_printf(&w->errs, "%s:%lld: assert failed: ", w->at.file, (long long)w->at.line);
            buf_put(&w->errs, y->p, (size_t)y->n);
            buf_put(&w->errs, "\n", 1);
          } else diag(w, "assert failed");
        }
        break;
      }
      case KW_GHOST: set_ghost(w, t); break;
      case KW_NEXT:                                /* outside an arm, `next` is an ordinary statement */
        if (t.n > 1 && w->under >= 0 && t.t[1].k == FP_ID) apply(w, rest, depth, w->under);
        else apply(w, t, depth, -1);
        break;
      default: apply(w, t, depth, -1);
    }
  }
  if (w->trace) trace_pop(w);
}

/* ---------------------------------------------------------------- settling */
static void start_round(World *w, int32_t lastover) {
  w->round++;
  w->changed = w->round == 1; w->moved = false; w->ndecreed = 0; w->flow++;
  w->pos = 0; w->out.n = 0; w->errs.n = 0; w->scope = SYM_TOP_SCOPE; w->shapes_head = -1;
  if (lastover >= 0) w->shapes.v[lastover].older = -1;
}

/* Did anything differ from the last round? Records this round's ghosts for the next. */
static bool round_changed(World *w) {
  bool changed = w->changed || w->ndecreed != w->last_ndecreed;
  w->last_ndecreed = w->ndecreed;
  for (i64 i = 0; i < w->cells.n; i++) {
    GhostCell *g = &w->cells.v[i];
    Val v = g->round == w->round ? g->v : UNKNOWN_VAL;
    if (!same_val(v, g->last)) changed = true;
    g->last = v;
  }
  for (i64 s = 0; s < w->syms.n; s++) {
    Sym *y = &w->syms.v[s];
    if (y->round == w->round && !same_val(y->val, y->old)) changed = true;
    else if (y->ghost) {
      Val v = ghost_reg(w, (int32_t)s);
      if (!same_val(v, y->glast)) changed = true;
      y->glast = v;
    }
  }
  return changed;
}

void settle(World *w, const int32_t *top, i64 ntop, int32_t lastover) {
  Item *it = xrealloc(NULL, sizeof *it * (size_t)(ntop + 1));   /* not scratch: it outlives every cell */
  for (i64 i = 0; i < ntop; i++) {
    memset(&it[i], 0, sizeof it[i]);
    it[i].node = top[i]; it[i].scope.path = "";
  }
  for (int quiet = 0;;) {
    start_round(w, lastover);
    for (i64 i = 0; i < ntop;) {
      const fp_node *n = &w->nodes.v[top[i]];
      if (n->k == FP_RULE) {                     /* rules become visible in order, each round */
        fp_rule *r = &w->rules.v[n->id];
        Sym *y = sym(w, r->pat[0].t.sym);
        r->older = y->rules_round == w->round ? y->rules : -1;
        y->rules = n->id; y->rules_round = w->round;
        i++;
        continue;
      }
      if (n->k == FP_SHAPE) {                    /* program shapes hang below the overlay shapes */
        w->shapes.v[n->id].older = w->shapes_head;
        w->shapes_head = n->id;
        if (lastover >= 0) w->shapes.v[lastover].older = w->shapes_head;
        i++;
        continue;
      }
      arena_reset(&w->scratch);
      w->cell = i; w->count = 0; w->dyn = ""; w->under = -1; w->has_org = false; w->at = n->w;
      Fit fit;
      if (window(w, it + i, ntop - i, &fit)) { apply_shape(w, &fit, 0); i += fit.used; }
      else {
        Scope sc = {NULL, true, w->pos, ""};
        exec(w, top[i], &sc, 0);
        i++;
      }
      if (w->has_org) w->pos = w->org;
    }
    if (!round_changed(w)) break;
    quiet = w->moved ? 0 : quiet + 1;
    if (quiet > MAX_QUIET_ROUNDS) { free(it); die(w, (fp_where){NULL, 0}, "counterfeit: these decrees never settle"); }
  }
  free(it);
}
