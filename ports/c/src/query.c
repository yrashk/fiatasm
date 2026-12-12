/* query.c – L3 queries (docs/QUERY.md): what a program's rules do, as canonical text.
 *
 * Layer: port L3, over the engine (exec.c, L2) and the model dump (model.c, L1); mirrors
 * ports/python/fiat/query.py. Every port answers a query with the same text (tests/query_check.py).
 *   encode TEXT     TEXT appended as a new last line of the program: its bytes and expansion tree
 *   line FILE:LINE  the expansion trees of the top-level statements at FILE:LINE
 *   rules HEAD      the rules for HEAD in the order apply tries them
 *   class NAME      the rules with a capture of class NAME, in model order
 *   show ID         the model of every rule and shape whose identity is ID
 *   means ID        the meanings of the rules and standalone meanings with identity ID, as trees
 *   notes @WORD     the rules and shapes annotated @WORD, with those annotations
 *
 * Recording: fp_query sets World.trace on the program's world only (units are other worlds), and
 * exec.c calls the trace_* hooks below, each behind one `if (w->trace)`. A Frame is a statement or
 * a shape window; frames whose stack is empty are roots, tagged with the top-level cell's location
 * (World.at, the file as the program names it). A root pushed in a new round discards the old
 * round's tree, so the tree left is the final round's, the one whose bytes are the image.
 * Memory: frames and their statement text live in Trace.mem; instantiated tokens live in the
 * world's scratch arena, reset every top-level cell, so each statement is printed when pushed.
 * Rule and shape ids, tokens and `show` come from model.c (model_id, model_toks, model_node). */
#include "fp_internal.h"

typedef struct Frame Frame;
struct Frame {
  Frame *kids, *last, *next;                     /* children in order; next sibling */
  int32_t shape, rule; int arm; i64 covers;      /* shape window (covers statements) or statement; -1: none */
  i64 at; size_t out0, out1;                     /* $ at the start; the output bytes it wrote */
  const char *toks;                              /* a statement's tokens, printed */
  fp_where where;                                /* a root's top-level location */
};

struct Trace {
  Arena mem;                                     /* the current round's frames and text */
  VEC(Frame *) stack;                            /* open frames, innermost last */
  Frame *roots, *last_root;
  i64 round;                                     /* the round the roots belong to */
  Buf text;                                      /* one statement's tokens while printing */
  bool quiet;                                    /* trace_root: frames only, no statement text */
};

static void append(Frame **first, Frame **last, Frame *f) {
  if (*last) (*last)->next = f; else *first = f;
  *last = f;
}

static Frame *push(World *w) {
  Trace *tr = w->trace;
  if (!tr->stack.n && w->round != tr->round) {   /* a new round: keep only the last round's tree */
    arena_reset(&tr->mem);
    tr->roots = tr->last_root = NULL;
    tr->round = w->round;
  }
  Frame *f = grab(&tr->mem, sizeof *f);
  f->shape = f->rule = f->arm = -1;
  f->at = w->pos; f->out0 = f->out1 = w->out.n;
  if (tr->stack.n) { Frame *p = tr->stack.v[tr->stack.n - 1]; append(&p->kids, &p->last, f); }
  else { f->where = w->at; append(&tr->roots, &tr->last_root, f); }
  *VEC_PUSH(tr->stack) = f;
  return f;
}

void trace_stmt(World *w, fp_span t) {
  Frame *f = push(w);
  if (w->trace->quiet) return;
  Buf *b = &w->trace->text;
  b->n = 0;
  model_toks(b, w, t.t, t.n);
  char *s = grab(&w->trace->mem, b->n + 1);
  if (b->n) memcpy(s, b->d, b->n);
  f->toks = s;
}

void trace_shape(World *w, const Fit *fit) {
  Frame *f = push(w);
  f->shape = fit->shape; f->covers = fit->used;
}

void trace_pop(World *w) {
  Trace *tr = w->trace;
  tr->stack.v[--tr->stack.n]->out1 = w->out.n;
}

void trace_rule(World *w, int32_t rule, int arm) {
  Frame *f = w->trace->stack.v[w->trace->stack.n - 1];
  f->rule = rule; f->arm = arm;
}

/* ---------------------------------------------------------------- answers */
/* End a line started at `from`: strip trailing spaces, then "\n". */
static void end_line(Buf *b, size_t from) {
  while (b->n > from && b->d[b->n - 1] == ' ') b->n--;
  buf_put(b, "\n", 1);
}

static void frame_lines(Buf *b, World *w, const Frame *f, int ind) {
  size_t from = b->n;
  for (int i = 0; i < ind; i++) buf_put(b, "  ", 2);
  buf_puts(b, f->shape >= 0 ? "shape " : "stmt ");
  if (f->shape >= 0) { model_id(b, w, FP_SHAPE, f->shape); buf_put(b, " ", 1); }
  buf_printf(b, "0x%llx +%lld", (unsigned long long)f->at, (long long)(f->out1 - f->out0));
  if (f->shape >= 0) buf_printf(b, " covers %lld", (long long)f->covers);
  else { buf_put(b, " ", 1); buf_puts(b, f->toks); }
  end_line(b, from);
  int deeper = ind + 1;
  if (f->rule >= 0) {
    for (int i = 0; i <= ind; i++) buf_put(b, "  ", 2);
    buf_puts(b, "rule "); model_id(b, w, FP_RULE, f->rule); buf_printf(b, " arm %d\n", f->arm);
    deeper = ind + 2;
  }
  for (const Frame *k = f->kids; k; k = k->next) frame_lines(b, w, k, deeper);
}

/* The bytes and trees of the roots at file:line. */
static void trees(Buf *b, World *w, const char *file, i64 line, const uint8_t *image) {
  size_t from = b->n;
  buf_puts(b, "bytes");
  for (const Frame *f = w->trace->roots; f; f = f->next)
    if (f->where.file && !strcmp(f->where.file, file) && f->where.line == line)
      for (size_t i = f->out0; i < f->out1; i++) buf_printf(b, " %02x", image[i]);
  end_line(b, from);
  for (const Frame *f = w->trace->roots; f; f = f->next)
    if (f->where.file && !strcmp(f->where.file, file) && f->where.line == line) frame_lines(b, w, f, 0);
}

/* Preorder frames of f: shape windows and statements a rule took. */
static void steps_of(const Frame *f, TraceSteps *out) {
  if (f->shape >= 0 || f->rule >= 0) {
    TraceStep *s = VEC_PUSH(*out);
    s->shape = f->shape; s->rule = f->shape >= 0 ? -1 : f->rule; s->arm = f->shape >= 0 ? 0 : f->arm;
  }
  for (const Frame *k = f->kids; k; k = k->next) steps_of(k, out);
}

bool trace_root(fp_program *p, const char *file, i64 line, Buf *bytes, TraceSteps *steps) {
  Trace tr;
  memset(&tr, 0, sizeof tr);
  tr.round = -1; tr.quiet = true;
  p->w->trace = &tr;
  fp_result r = fp_run(p, 0, NULL);
  bool found = false;
  if (r.ok)
    for (const Frame *f = tr.roots; f && !found; f = f->next)
      if (f->where.file && !strcmp(f->where.file, file) && f->where.line == line) {
        buf_put(bytes, r.data + f->out0, f->out1 - f->out0);
        steps_of(f, steps);
        found = true;
      }
  p->w->trace = NULL;
  arena_free(&tr.mem); free(tr.stack.v); free(tr.text.d);
  fp_result_free(&r);
  return found;
}

/* `encode`: the program's file read through the caller's device, with TEXT as a new last line. */
typedef struct { const char *path; Buf text; fp_read_fn read; void *user; } Appended;
static uint8_t *read_appended(void *user, const char *path, int64_t *n) {
  const Appended *a = user;
  if (strcmp(path, a->path)) return a->read(a->user, path, n);
  uint8_t *d = xrealloc(NULL, a->text.n + 1);
  memcpy(d, a->text.d, a->text.n + 1);
  *n = (int64_t)a->text.n;
  return d;
}

/* ---------------------------------------------------------------- means: meanings as trees */
/* A meaning statement (SPEC 15) as a fully bracketed tree; expressions by SPEC 4 precedence.
 * Each function appends to b; bad is set on any syntax error, and the caller reports the line. */
typedef struct { World *w; const fp_tok *t; i64 n, i; bool bad; } Tree;

static int tree_prec(const fp_tok *t) {
  if (t->k != FP_OP) return 0;
  const char *s = t->op; bool two = s[0] && s[1];
  switch (s[0]) {
    case '=': return two && s[1] == '=' ? 1 : 0;
    case '!': return two ? 1 : 0;
    case '<': case '>': return two && s[1] != '=' ? 5 : 1;
    case '|': return 2;
    case '^': return 3;
    case '&': return 4;
    case '+': case '-': return 6;
    case '*': case '/': case '%': return 7;
    default: return 0;
  }
}
static bool tree_op(Tree *x, enum Op o) {
  if (x->i < x->n && isop(&x->t[x->i], o)) { x->i++; return true; }
  return false;
}
static void tree_need(Tree *x, enum Op o) { if (!tree_op(x, o)) x->bad = true; }
static void tree_expr(Tree *x, Buf *b, int lv);
/* Comma-separated expressions after '(' up to its ')', each preceded by a space; their count. */
static int tree_args(Tree *x, Buf *b) {
  int k = 0;
  if (tree_op(x, OP_RP)) return 0;
  while (!x->bad) {
    buf_put(b, " ", 1); tree_expr(x, b, 1); k++;
    if (tree_op(x, OP_RP)) return k;
    tree_need(x, OP_COMMA);
  }
  return k;
}
static void tree_atom(Tree *x, Buf *b) {
  if (x->bad) return;
  if (x->i >= x->n) { x->bad = true; return; }
  const fp_tok *t = &x->t[x->i++];
  switch (t->k) {
    case FP_NUM: buf_printf(b, "%lld", (long long)t->v); return;
    case FP_STR: model_quote(b, t->p, t->n); return;
    case FP_OP:
      if (t->op == fp_ops[OP_LP]) { tree_expr(x, b, 1); tree_need(x, OP_RP); return; }
      if (t->op == fp_ops[OP_MINUS] || t->op == fp_ops[OP_TILDE] || t->op == fp_ops[OP_BANG]) {
        buf_puts(b, t->op == fp_ops[OP_MINUS] ? "(neg " : t->op == fp_ops[OP_TILDE] ? "(not " : "(lnot ");
        tree_atom(x, b); buf_put(b, ")", 1); return;
      }
      if (t->op == fp_ops[OP_DOLLAR]) { buf_put(b, "$", 1); return; }
      x->bad = true; return;
    case FP_ID: {
      const Sym *y = sym(x->w, t->sym);
      if (tree_op(x, OP_LP)) { buf_put(b, "(", 1); buf_put(b, y->name, (size_t)y->len); tree_args(x, b); buf_put(b, ")", 1); return; }
      if (tree_op(x, OP_LB)) {
        buf_puts(b, "(index "); buf_put(b, y->name, (size_t)y->len); buf_put(b, " ", 1);
        tree_expr(x, b, 1); tree_need(x, OP_RB); buf_put(b, ")", 1); return;
      }
      buf_put(b, y->name, (size_t)y->len); return;
    }
    default: x->bad = true;
  }
}
/* Precedence climbing: a left operand already in b becomes "(OP A B)". */
static void tree_expr(Tree *x, Buf *b, int lv) {
  size_t from = b->n;
  tree_atom(x, b);
  while (!x->bad && x->i < x->n) {
    const fp_tok *t = &x->t[x->i];
    int p = tree_prec(t);
    if (!p || p < lv) break;
    x->i++;
    size_t len = b->n - from;
    char *a = xrealloc(NULL, len + 1);
    memcpy(a, b->d + from, len);
    b->n = from;
    buf_printf(b, "(%s ", t->op); buf_put(b, a, len); buf_put(b, " ", 1);
    free(a);
    tree_expr(x, b, p + 1);
    buf_put(b, ")", 1);
  }
}
/* One statement into b, without indentation or newline; its kind: 'i' if, 'e' else, 'n' end, 's' other. */
static int tree_stmt(Tree *x, Buf *b) {
  const fp_tok *t = x->t;
  if (!x->n || t[0].k != FP_ID) { x->bad = true; return 's'; }
  const Sym *h = sym(x->w, t[0].sym);
  int kind = 's';
  x->i = 1;
  if (isid(&t[0], KW_IF)) { buf_puts(b, "if "); tree_expr(x, b, 1); kind = 'i'; }
  else if (isid(&t[0], KW_ELSE) || isid(&t[0], KW_END)) { kind = isid(&t[0], KW_ELSE) ? 'e' : 'n'; buf_puts(b, kind == 'e' ? "else" : "end"); }
  else if (h->len == 4 && !memcmp(h->name, "trap", 4)) {
    if (x->n != 2 || t[1].k != FP_STR) { x->bad = true; return kind; }
    buf_puts(b, "trap "); model_quote(b, t[1].p, t[1].n); x->i = 2;
  } else if (h->len == 5 && !memcmp(h->name, "store", 5) && tree_op(x, OP_LP)) {
    buf_puts(b, "store");
    if (tree_args(x, b) != 3) x->bad = true;
  } else {
    Buf dest = {0};
    if (tree_op(x, OP_LB)) {
      buf_puts(&dest, "(index "); buf_put(&dest, h->name, (size_t)h->len); buf_put(&dest, " ", 1);
      tree_expr(x, &dest, 1); tree_need(x, OP_RB); buf_put(&dest, ")", 1);
    } else buf_put(&dest, h->name, (size_t)h->len);
    tree_need(x, OP_EQ);
    if (dest.n == 2 && !memcmp(dest.d, "pc", 2)) buf_puts(b, "pc ");
    else { buf_puts(b, "set "); buf_put(b, dest.d, dest.n); buf_put(b, " ", 1); }
    free(dest.d);
    tree_expr(x, b, 1);
  }
  if (x->i != x->n) x->bad = true;
  return kind;
}
/* A meaning's statements, two spaces per level under its header; false and err set on a bad line. */
static bool means_lines(Buf *b, World *w, const Meaning *m, Buf *err) {
  int d = 1;
  for (i64 i = 0; i < m->lines.n; i++) {
    Tree x = {w, m->lines.v[i].t, m->lines.v[i].n, 0, false};
    Buf s = {0};
    int kind = tree_stmt(&x, &s);
    if (kind == 'e' || kind == 'n') d--;
    if (x.bad || d < 1) {
      model_where(err, m->at); buf_puts(err, ": not a meaning statement: ");
      model_toks(err, w, x.t, x.n); buf_put(err, "\n", 1);
      free(s.d); return false;
    }
    for (int k = 0; k < d; k++) buf_put(b, "  ", 2);
    buf_put(b, s.d, s.n); buf_put(b, "\n", 1);
    free(s.d);
    if (kind == 'i' || kind == 'e') d++;
  }
  if (d != 1) { model_where(err, m->at); buf_puts(err, ": means without end\n"); return false; }
  return true;
}
/* A standalone meaning's identity: its head and the digest of its pattern line. */
static void means_id(Buf *b, World *w, const Meaning *m) {
  Buf text = {0};
  buf_puts(&text, "  pat "); model_pattern(&text, w, m->pat, m->np); buf_put(&text, "\n", 1);
  char hex[9];
  sha256_hex8(text.d, text.n, hex);
  const Sym *y = sym(w, m->pat[0].t.sym);
  buf_put(b, y->name, (size_t)y->len); buf_printf(b, "@%s", hex);
  free(text.d);
}

/* Every rule and shape node, nested ones included, in model order. */
typedef struct { const char *arg; Buf *b; int hits; char mode; Buf *err; } Walk;
/* The annotations of notes whose word is word, into kept (reused). */
typedef VEC(fp_span) Spans;
static fp_notes notes_with(World *w, fp_notes notes, const char *word, Spans *kept) {
  kept->n = 0;
  for (i64 i = 0; i < notes.n; i++) {
    const fp_tok *t = &notes.v[i].t[1];
    const Sym *y = sym(w, t->sym);
    if ((size_t)y->len == strlen(word) && !memcmp(y->name, word, (size_t)y->len)) *VEC_PUSH(*kept) = notes.v[i];
  }
  fp_notes r = {kept->v, kept->n};
  return r;
}
static void walk(World *w, const int32_t *v, i64 n, Walk *k) {
  for (i64 i = 0; i < n; i++) {
    const fp_node *x = &w->nodes.v[v[i]];
    if (x->k == FP_IF) { walk(w, x->a, x->na, k); walk(w, x->b, x->nb, k); continue; }
    if (x->k != FP_RULE && x->k != FP_SHAPE) continue;
    bool show = k->mode == 's';
    if (k->mode == 'n') {                        /* notes @WORD: the matching header and arm notes */
      const char *word = k->arg + 1;
      Spans kept = {0};
      fp_notes head = x->k == FP_RULE ? w->rules.v[x->id].notes : w->shapes.v[x->id].notes;
      bool any = notes_with(w, head, word, &kept).n > 0;
      if (x->k == FP_RULE)
        for (int a = 0; a < w->rules.v[x->id].na && !any; a++) any = notes_with(w, w->rules.v[x->id].arm[a].notes, word, &kept).n > 0;
      if (any) {
        buf_puts(k->b, x->k == FP_RULE ? "rule " : "shape "); model_id(k->b, w, x->k, x->id);
        buf_put(k->b, " ", 1); model_where(k->b, x->w); buf_put(k->b, "\n", 1);
        model_notes(k->b, w, notes_with(w, head, word, &kept), -1, 1);
        if (x->k == FP_RULE)
          for (int a = 0; a < w->rules.v[x->id].na; a++) model_notes(k->b, w, notes_with(w, w->rules.v[x->id].arm[a].notes, word, &kept), a, 1);
      }
      free(kept.v);
      continue;
    }
    if (k->mode == 'm') {                        /* means ID: rules first, standalone meanings after */
      if (x->k != FP_RULE || k->err->n) continue;
      Buf id = {0};
      model_id(&id, w, FP_RULE, x->id);
      if (!strcmp(id.d, k->arg)) {
        k->hits++;
        int32_t mi = w->rules.v[x->id].means;
        buf_printf(k->b, "means %s ", k->arg);
        if (mi < 0) buf_puts(k->b, "none\n");
        else { model_where(k->b, w->meanings.v[mi].at); buf_put(k->b, "\n", 1); means_lines(k->b, w, &w->meanings.v[mi], k->err); }
      }
      free(id.d);
      continue;
    }
    if (show) {
      Buf id = {0};
      model_id(&id, w, x->k, x->id);
      if (!strcmp(id.d, k->arg)) { model_node(k->b, w, v[i], 0); k->hits++; }
      free(id.d);
    } else if (x->k == FP_RULE) {
      const fp_rule *r = &w->rules.v[x->id];
      bool hit = false;
      for (int j = 0; j < r->np; j++) hit |= r->pat[j].cls >= 0 && !strcmp(sym(w, r->pat[j].cls)->name, k->arg);
      if (hit) { buf_puts(k->b, "rule "); model_id(k->b, w, FP_RULE, x->id); buf_put(k->b, " ", 1); model_where(k->b, x->w); buf_put(k->b, "\n", 1); }
    }
  }
}

static fp_result answer(Buf *b) {
  fp_result r;
  memset(&r, 0, sizeof r);
  r.ok = 1; r.data = (uint8_t *)b->d; r.size = (int64_t)b->n;
  return r;
}

/* Parse (and for a tree, trace) the program, then settle it unless parse_only. NULL and *r on error. */
static fp_program *program(const char *path, int nargs, char **args, int nover, char **overs, fp_read_fn read, void *user,
                           Trace *tr, bool parse_only, fp_result *r) {
  char *diag;
  fp_program *p = fp_parse(path, nover, overs, read, user, &diag);
  memset(r, 0, sizeof *r);
  if (!p) { r->diag = diag; return NULL; }
  if (parse_only) return p;
  p->w->trace = tr;
  *r = fp_run(p, nargs, args);
  if (!r->ok) { fp_program_free(p); return NULL; }
  return p;
}

fp_result fp_query(const char *path, const char *q, int nargs, char **args, int nover, char **overs, fp_read_fn read, void *user) {
  if (!read) read = read_file;
  while (*q == ' ') q++;
  size_t ql = strlen(q);
  while (ql && q[ql - 1] == ' ') ql--;
  const char *sp = memchr(q, ' ', ql);
  size_t vl = sp ? (size_t)(sp - q) : ql;
  char *verb = xrealloc(NULL, vl + 1), *arg = xrealloc(NULL, ql - vl + 1);
  memcpy(verb, q, vl); verb[vl] = 0;
  const char *as = sp ? sp + 1 : q + ql;
  while (as < q + ql && *as == ' ') as++;
  memcpy(arg, as, (size_t)(q + ql - as)); arg[q + ql - as] = 0;
  Buf b = {0};
  buf_puts(&b, "fiat-query 1\n");
  size_t from = b.n;
  buf_puts(&b, verb); buf_put(&b, " ", 1); buf_puts(&b, arg); end_line(&b, from);

  fp_result r;
  Trace tr;
  memset(&tr, 0, sizeof tr);
  tr.round = -1;
  fp_program *p = NULL;
  Buf err = {0};                                 /* a query error, as die(None, ...) gives it */
  if (!strcmp(verb, "encode") || !strcmp(verb, "line")) {
    const char *file = path;
    i64 line = 0;
    Appended ap = {path, {0}, read, user};
    if (*verb == 'e') {
      int64_t n;
      uint8_t *d = read(user, path, &n);
      if (!d) buf_printf(&err, "cannot read %s\n", path);
      else {
        buf_put(&ap.text, d, (size_t)n);
        free(d);
        if (ap.text.n && ap.text.d[ap.text.n - 1] != '\n') buf_put(&ap.text, "\n", 1);
        buf_puts(&ap.text, arg); buf_put(&ap.text, "\n", 1);
        for (size_t i = 0; i < ap.text.n; i++) line += ap.text.d[i] == '\n';
        p = program(path, nargs, args, nover, overs, read_appended, &ap, &tr, false, &r);
      }
    } else {
      char *c = strrchr(arg, ':');
      const char *digits = c ? c + 1 : "";
      bool ok = c && c > arg && *digits;
      for (const char *d = digits; *d; d++) ok &= *d >= '0' && *d <= '9';
      if (!ok) buf_puts(&err, "query: line FILE:LINE\n");
      else { *c = 0; file = arg; line = strtoll(digits, NULL, 10); p = program(path, nargs, args, nover, overs, read, user, &tr, false, &r); }
    }
    if (p) { trees(&b, p->w, file, line, r.data); fp_result_free(&r); }
    free(ap.text.d);
  } else if (!strcmp(verb, "rules")) {
    p = program(path, nargs, args, nover, overs, read, user, NULL, false, &r);
    if (p) {
      fp_result_free(&r);
      World *w = p->w;
      int32_t h = sym_find(w, arg, (int)strlen(arg));
      for (int32_t x = h >= 0 ? first_rule(w, h) : -1; x >= 0; x = rule_below(w, x, h)) {
        buf_puts(&b, "rule "); model_id(&b, w, FP_RULE, x); buf_put(&b, " ", 1); model_where(&b, w->rules.v[x].w);
        buf_puts(&b, w->rules.v[x].over ? " overlay\n" : "\n");
      }
    }
  } else if (!strcmp(verb, "class") || !strcmp(verb, "show") || !strcmp(verb, "means") || !strcmp(verb, "notes")) {
    if (*verb == 'n' && (arg[0] != '@' || !arg[1])) buf_puts(&err, "query: notes @WORD\n");
    else p = program(path, nargs, args, nover, overs, read, user, NULL, true, &r);
    if (p) {
      Walk k = {arg, &b, 0, *verb, &err};
      walk(p->w, p->top.v, p->top.n, &k);
      walk(p->w, p->over.v, p->over.n, &k);
      if (*verb == 'm') {
        World *w = p->w;
        for (i64 i = 0; i < w->extras.n && !err.n; i++) {
          if (w->extras.v[i].meaning < 0) continue;
          const Meaning *m = &w->meanings.v[w->extras.v[i].meaning];
          if (!m->pat) continue;
          Buf id = {0};
          means_id(&id, w, m);
          if (!strcmp(id.d, arg)) {
            k.hits++;
            buf_printf(&b, "means %s ", arg); model_where(&b, m->at); buf_put(&b, "\n", 1);
            means_lines(&b, w, m, &err);
          }
          free(id.d);
        }
        if (!k.hits && !err.n) buf_printf(&err, "query: no rule or meaning %s\n", arg);
      }
      if (*verb == 's' && !k.hits) buf_printf(&err, "query: no rule or shape %s\n", arg);
    }
  } else buf_puts(&err, "query: encode TEXT, line FILE:LINE, rules HEAD, class NAME, show ID, means ID or notes @WORD\n");
  arena_free(&tr.mem); free(tr.stack.v); free(tr.text.d);
  free(verb); free(arg);
  bool ran = p != NULL;
  fp_program_free(p);
  if (err.n) { free(b.d); memset(&r, 0, sizeof r); r.diag = err.d; return r; }
  if (!ran) { free(b.d); return r; }             /* r: the program's diagnostics */
  return answer(&b);
}
