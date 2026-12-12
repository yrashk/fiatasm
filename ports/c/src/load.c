/* load.c – the loader: files to lines (SPEC 2, 10, 15).
 *
 * Layer: between the lexer and the parser. load() reads a file through Ctx.read, keeps its bytes in
 * perm, lexes it line by line and appends non-empty lines to World.lines, expanding `include` in
 * place and building `use` units on the spot (unit.c). Annotations (`@word ...`) are checked and
 * stack onto the next line appended (SrcLine.notes), so the parser can keep those on rule headers,
 * arms and shapes; a `means`, `state`, `slice`, `include` or `use` line drops them (docs/MODEL.md).
 * `state`, `slice` and `means` never run (SPEC 15) but are kept for the model dump:
 * declarations go to World.extras; a meaning attaches to the closest preceding `rule NAME ...`
 * header when nothing but annotations, declarations and the rule's own block come between,
 * otherwise it is an extra too. A malformed standalone `means` pattern is dropped without error,
 * as fiat0 skips meanings unread. */
#include "fp_internal.h"

char *resolve(World *w, const char *base, const uint8_t *rel, i64 n) {
  const char *slash = base ? strrchr(base, '/') : NULL;
  size_t dir = (n > 0 && rel[0] == '/') || !slash ? 0 : (size_t)(slash - base + 1);
  char *p = grab(&w->perm, dir + (size_t)n + 1);
  memcpy(p, base, dir);
  memcpy(p + dir, rel, (size_t)n);
  return p;
}

void add_line(World *w, fp_span t, fp_where at) {
  SrcLine *l = VEC_PUSH(w->lines);
  l->toks = t; l->at = at; l->means = -1;
}

static void add_extra(World *w, int32_t kind, int32_t meaning, fp_span t, fp_where at) {
  Extra *x = VEC_PUSH(w->extras);
  x->kind = kind; x->meaning = meaning; x->toks = t; x->at = at;
}

Meaning *meaning_new(World *w, fp_where at, int32_t *index) {
  *index = (int32_t)w->meanings.n;
  Meaning *m = VEC_PUSH(w->meanings);
  m->at = at;
  return m;
}

static void meaning_line(World *w, int32_t m, fp_span t) { *VEC_PUSH(w->meanings.v[m].lines) = t; }

/* What load() tracks across lines of one file for meanings and annotations. */
typedef struct {
  i64 rule_line;        /* World.lines index of the rule header a meaning would attach to, -1 none */
  i64 rule_depth;       /* open blocks inside that rule */
  i64 means_depth;      /* > 0 while reading a meaning's body: open if/means blocks */
  int32_t meaning;      /* the meaning being read */
} MeansState;

/* A `means`, `state` or `slice` line. */
static void load_declaration(World *w, MeansState *ms, int32_t head, fp_span t, fp_where at) {
  w->pending.n = 0;                              /* the model keeps annotations on rules, arms and shapes only */
  if (head != KW_MEANS) { add_extra(w, head, -1, cut(t, 1, t.n), at); return; }
  ms->means_depth = t.n == 1 || isop(&t.t[t.n - 1], OP_ARROW);
  int32_t m;
  meaning_new(w, at, &m);
  ms->meaning = m;
  i64 arrow = find_op(t, OP_ARROW);
  if (arrow >= 0) {                              /* standalone: means PATTERN => ... */
    if (arrow + 1 < t.n) meaning_line(w, m, cut(t, arrow + 1, t.n));
    if (arrow > 1 && t.t[1].k == FP_ID) {
      int np;
      fp_pat *pat = pattern(w, cut(t, 1, arrow), &np, at);
      w->meanings.v[m].pat = pat; w->meanings.v[m].np = np;
      add_extra(w, head, m, t, at);
    }
  } else {                                       /* attached, or following no rule */
    if (t.n > 1) meaning_line(w, m, cut(t, 1, t.n));
    if (ms->rule_line >= 0 && w->lines.v[ms->rule_line].means < 0) w->lines.v[ms->rule_line].means = m;
    else add_extra(w, head, m, t, at);
  }
  ms->rule_line = -1;
}

/* Track the rule header a meaning may follow, and the depth of that rule's block. */
static void track_rule(World *w, MeansState *ms, int32_t head, fp_span t) {
  if (ms->rule_depth) {
    if (head == KW_IF || (head == KW_RULE && find_op(t, OP_ARROW) < 0)) ms->rule_depth++;
    else if (head == KW_END) ms->rule_depth--;
  } else if (head == KW_RULE && t.n > 1) {
    ms->rule_line = w->lines.n;
    ms->rule_depth = find_op(t, OP_ARROW) < 0;
  } else ms->rule_line = -1;
}

void load(World *w, const char *path, int depth) {
  i64 n = 0;
  uint8_t *raw = w->ctx->read(w->ctx->user, path, &n);
  if (!raw) die(w, (fp_where){NULL, 0}, "cannot read %s", path);
  uint8_t *d = grab(&w->perm, (size_t)n + 1);   /* tokens point into these bytes */
  memcpy(d, raw, (size_t)n);
  free(raw);
  const char *file = sym(w, intern(w, path, (int)strlen(path)))->name;
  if (depth > MAX_INCLUDE_DEPTH) die(w, (fp_where){file, 1}, "include cycle");
  MeansState ms = {-1, 0, 0, -1};
  w->pending.n = 0;
  i64 line = 0;
  for (const uint8_t *s = d, *e = d + n; s <= e;) {
    const uint8_t *q = memchr(s, '\n', (size_t)(e - s));
    if (!q) q = e;
    fp_where at = {file, ++line};
    fp_span t = lex(w, s, q, at);
    s = q + 1;
    if (!t.n) continue;
    int32_t head = t.t[0].k == FP_ID ? t.t[0].sym : -1;
    if (ms.means_depth) {
      ms.means_depth += isid(&t.t[0], KW_IF) - isid(&t.t[0], KW_END);
      if (ms.means_depth) meaning_line(w, ms.meaning, t);
      continue;
    }
    if ((head == KW_MEANS || head == KW_STATE || head == KW_SLICE) && !(t.n == 2 && isop(&t.t[1], OP_COLON))) {
      load_declaration(w, &ms, head, t, at);
      continue;
    }
    if (isop(&t.t[0], OP_AT)) {
      if (t.n < 2 || t.t[1].k != FP_ID) die(w, at, "an annotation is @word ...");
      *VEC_PUSH(w->pending) = t;
      continue;
    }
    track_rule(w, &ms, head, t);
    if (head == KW_INCLUDE || head == KW_USE) w->pending.n = 0;
    if (head == KW_INCLUDE) {
      if (t.n != 2 || t.t[1].k != FP_STR) die(w, at, "include \"path\"");
      load(w, resolve(w, path, t.t[1].p, t.t[1].n), depth + 1);
      continue;
    }
    if (head == KW_USE && t.n >= 2 && t.t[1].k == FP_STR) {
      if (t.n != 4 || !isid(&t.t[2], KW_AS) || t.t[3].k != FP_ID) die(w, at, "use \"path\" as NAME");
      load_unit(w, resolve(w, path, t.t[1].p, t.t[1].n), t.t[3].sym, depth + 1, at);
      continue;
    }
    add_line(w, t, at);
    if (w->pending.n) {
      fp_span *v = grab(&w->perm, sizeof *v * (size_t)w->pending.n);
      memcpy(v, w->pending.v, sizeof *v * (size_t)w->pending.n);
      w->lines.v[w->lines.n - 1].notes = (fp_notes){v, w->pending.n};
      w->pending.n = 0;
    }
  }
  w->pending.n = 0;                              /* annotations ending a file describe nothing */
  if (ms.means_depth) die(w, (fp_where){file, line}, "means without end");
}
