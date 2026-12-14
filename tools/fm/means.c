/* means.c – the reader of instruction meanings (SPEC 15, issue #122), ported from tools/means.py.
 *
 * Reads `.fi` libraries (includes followed): register names (`let NAME : CLASS = V`), constants, state and slice
 * declarations, rules and their attached meanings, and standalone meanings. fm_find gives the meaning of a
 * statement as written (SPEC 5 matching, later rules outrank earlier); fm_bind resolves captures and names and
 * folds constants into the closed IR of means.h. The concrete operations here (fm_unop, fm_binop, fm_call) are
 * also what the simulator runs.
 *
 * Invariant: for every input, fm_ir_repr(fm_bind(...)) equals repr(Lib.bind(...)) in tools/means.py, and an
 * error here is an error there (tools/fm/means_check.py). Names are interned, so a name compares by pointer. */
#define _POSIX_C_SOURCE 200809L
#include "means.h"
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef unsigned __int128 u128;

/* ------------------------------------------------------------------ memory, strings, errors */

static void *xmalloc(size_t n) {
  void *p = calloc(1, n ? n : 1);
  if (!p) { fprintf(stderr, "fm: out of memory\n"); exit(2); }
  return p;
}
static void *xrealloc(void *p, size_t n) {
  p = realloc(p, n ? n : 1);
  if (!p) { fprintf(stderr, "fm: out of memory\n"); exit(2); }
  return p;
}
/* Bound IR (fm_bind) is tracked in a region so fm_body_free can release one binding whole: binding shares
 * constants, captures and statements between branches, so its nodes do not form a tree that could be walked and
 * freed. Only nodes made while binding are tracked; names stay interned and meanings stay as read. */
typedef struct { void **p; int n, cap; } Region;
static Region *g_rg;
static void *track(void *p) {
  if (g_rg) {
    if (g_rg->n == g_rg->cap) { g_rg->cap = g_rg->cap ? 2 * g_rg->cap : 64; g_rg->p = xrealloc(g_rg->p, sizeof *g_rg->p * (size_t)g_rg->cap); }
    g_rg->p[g_rg->n++] = p;
  }
  return p;
}
static void *tmalloc(size_t n) { return track(xmalloc(n)); }
static void *trealloc(void *old, size_t n) {   /* a vector made while binding moves; one made before is not tracked */
  void *p = xrealloc(old, n);
  if (g_rg) {
    if (!old) track(p);
    else for (int i = g_rg->n - 1; i >= 0; i--) if (g_rg->p[i] == old) { g_rg->p[i] = p; break; }
  }
  return p;
}
#define PUSH(arr, n, cap, x) do { if ((n) == (cap)) { (cap) = (cap) ? 2 * (cap) : 8; \
  (arr) = xrealloc((arr), sizeof *(arr) * (cap)); } (arr)[(n)++] = (x); } while (0)

static char g_err[1024];
const char *fm_error(void) { return g_err; }
void fm_seterr(const char *fmt, ...) {
  va_list ap; va_start(ap, fmt); vsnprintf(g_err, sizeof g_err, fmt, ap); va_end(ap);
}
#define err fm_seterr

/* string interning: one table for the process */
static const char **g_in; static size_t g_inn, g_incap;
static size_t hstr(const char *s, size_t n) { size_t h = 1469598103934665603u; for (size_t i = 0; i < n; i++) h = (h ^ (unsigned char)s[i]) * 1099511628211u; return h; }
static const char *intern_n(const char *s, size_t n) {
  if (2 * (g_inn + 1) > g_incap) {
    size_t cap = g_incap ? 2 * g_incap : 1024;
    const char **t = xmalloc(sizeof *t * cap);
    for (size_t i = 0; i < g_incap; i++) if (g_in[i]) {
      size_t j = hstr(g_in[i], strlen(g_in[i])) & (cap - 1);
      while (t[j]) j = (j + 1) & (cap - 1);
      t[j] = g_in[i];
    }
    free(g_in); g_in = t; g_incap = cap;
  }
  size_t j = hstr(s, n) & (g_incap - 1);
  while (g_in[j]) {
    if (strlen(g_in[j]) == n && !memcmp(g_in[j], s, n)) return g_in[j];
    j = (j + 1) & (g_incap - 1);
  }
  char *c = xmalloc(n + 1); memcpy(c, s, n); c[n] = 0;
  g_in[j] = c; g_inn++;
  return c;
}
static const char *I(const char *s) { return intern_n(s, strlen(s)); }
const char *fm_intern(fm_lib *L, const char *s) { (void)L; return I(s); }

/* a growable string */
typedef struct { char *d; size_t n, cap; } Str;
static void sput(Str *b, const char *s, size_t n) {
  if (b->n + n + 1 > b->cap) { b->cap = 2 * (b->n + n + 1) + 64; b->d = xrealloc(b->d, b->cap); }
  memcpy(b->d + b->n, s, n); b->n += n; b->d[b->n] = 0;
}
static void sputs(Str *b, const char *s) { sput(b, s, strlen(s)); }
static void sprint(Str *b, const char *fmt, ...) {
  char tmp[256]; va_list ap; va_start(ap, fmt); int n = vsnprintf(tmp, sizeof tmp, fmt, ap); va_end(ap);
  if (n < (int)sizeof tmp) { sput(b, tmp, (size_t)n); return; }
  char *big = xmalloc((size_t)n + 1); va_start(ap, fmt); vsnprintf(big, (size_t)n + 1, fmt, ap); va_end(ap);
  sput(b, big, (size_t)n); free(big);
}

/* ------------------------------------------------------------------ SPEC 2 tokens */

static int is_alpha(int c) { return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_'; }
static int is_digit(int c) { return c >= '0' && c <= '9'; }
static int is_hex(int c) { return is_digit(c) || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F'); }
static int is_space(int c) { return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' || c == '\v'; }

/* lex(): tokens of one line, the comment removed. Returns the count, -1 on a bad character. */
static int lex(const char *line, fm_tok **out, const char *where) {
  fm_tok *v = NULL; int n = 0, cap = 0;
  size_t i = 0, L = strlen(line);
  while (i < L) {
    char c = line[i];
    if (c == ';') break;
    if (is_space((unsigned char)c)) { while (i < L && is_space((unsigned char)line[i])) i++; continue; }
    fm_tok t = {0};
    if (c == '0' && i + 2 < L + 1 && (line[i + 1] == 'x' || line[i + 1] == 'X') && i + 2 < L &&
        (is_hex((unsigned char)line[i + 2]) || line[i + 2] == '_')) {
      size_t j = i + 2; u64 v2 = 0;
      while (j < L && (is_hex((unsigned char)line[j]) || line[j] == '_')) {
        int ch = line[j];
        if (ch != '_') v2 = v2 * 16 + (u64)(is_digit(ch) ? ch - '0' : (ch | 32) - 'a' + 10);
        j++;
      }
      t.k = 'n'; t.n = v2; i = j;
    } else if (c == '0' && i + 2 < L && (line[i + 1] == 'b' || line[i + 1] == 'B') &&
               (line[i + 2] == '0' || line[i + 2] == '1' || line[i + 2] == '_')) {
      size_t j = i + 2; u64 v2 = 0;
      while (j < L && (line[j] == '0' || line[j] == '1' || line[j] == '_')) { if (line[j] != '_') v2 = v2 * 2 + (u64)(line[j] - '0'); j++; }
      t.k = 'n'; t.n = v2; i = j;
    } else if (is_digit((unsigned char)c)) {
      size_t j = i; u64 v2 = 0;
      while (j < L && (is_digit((unsigned char)line[j]) || line[j] == '_')) { if (line[j] != '_') v2 = v2 * 10 + (u64)(line[j] - '0'); j++; }
      t.k = 'n'; t.n = v2; i = j;
    } else if (c == '\'' && i + 2 < L && line[i + 1] != '\n' && line[i + 2] == '\'') {
      t.k = 'n'; t.n = (unsigned char)line[i + 1]; i += 3;
    } else if (is_alpha((unsigned char)c) || c == '.') {
      size_t j = i;
      while (j < L && (is_alpha((unsigned char)line[j]) || is_digit((unsigned char)line[j]) || line[j] == '.')) j++;
      t.k = 'w'; t.s = intern_n(line + i, j - i); i = j;
    } else if (c == '"' && memchr(line + i + 1, '"', L - i - 1)) {
      const char *e = memchr(line + i + 1, '"', L - i - 1);
      t.k = 's'; t.s = intern_n(line + i + 1, (size_t)(e - line - i - 1)); i = (size_t)(e - line) + 1;
    } else {
      static const char *two[] = {"=>", "<<", ">>", "==", "!=", "<=", ">="};
      int done = 0;
      for (int k = 0; k < 7 && !done; k++)
        if (i + 1 < L && line[i] == two[k][0] && line[i + 1] == two[k][1]) { t.k = 'o'; t.s = I(two[k]); i += 2; done = 1; }
      if (!done) {
        if (!strchr("-+*/%&|^~!<>=()[],:$@#{}?", c) || !c) {
          err("%s: bad character '%c'", where, c); free(v); return -1;
        }
        t.k = 'o'; t.s = intern_n(&c, 1); i++;
      }
    }
    PUSH(v, n, cap, t);
  }
  *out = v;
  return n;
}

static int tok_eq(const fm_tok *a, const fm_tok *b) {
  return a->k == b->k && (a->k == 'n' ? a->n == b->n : a->s == b->s);
}
static int is_op(const fm_tok *t, const char *o) { return t->k == 'o' && !strcmp(t->s, o); }
static int is_word(const fm_tok *t, const char *w) { return t->k == 'w' && !strcmp(t->s, w); }

char *fm_toks_text(const fm_tok *t, int n) {
  Str b = {0}; sputs(&b, "");
  for (int i = 0; i < n; i++) {
    if (i) sputs(&b, " ");
    if (t[i].k == 'n') sprint(&b, "%llu", (unsigned long long)t[i].n);
    else if (t[i].k == 's') sprint(&b, "\"%s\"", t[i].s);
    else sputs(&b, t[i].s);
  }
  return b.d;
}

/* ------------------------------------------------------------------ expressions and statements */

static const char *PREC_OPS[] = {"==", "!=", "<", "<=", ">", ">=", "|", "^", "&", "<<", ">>", "+", "-", "*", "/", "%"};
static const int PREC_LV[] = {1, 1, 1, 1, 1, 1, 2, 3, 4, 5, 5, 6, 6, 7, 7, 7};
static int prec(const fm_tok *t) {
  if (t->k != 'o') return 0;
  for (int i = 0; i < 16; i++) if (!strcmp(t->s, PREC_OPS[i])) return PREC_LV[i];
  return 0;
}

static const struct { const char *n; int a; } FUNCS[] = {
  {"sext", 2}, {"zext", 2}, {"ult", 2}, {"ule", 2}, {"lshr", 2}, {"udiv", 2}, {"urem", 2}, {"mulh", 2},
  {"mulhu", 2}, {"mulhsu", 2}, {"load", 2}, {"clz", 1}, {"ctz", 1}, {"cpop", 1}, {"clmul", 2}, {"clmulh", 2},
  {"clmulr", 2}, {"undefined", 0}, {"fexc", 1}, {"idx", 1}, {"fits", 2}, {"decodebitmasks", 3}, {"crc32", 4},
  {"udiv128", 3}, {"urem128", 3}, {"sdiv128", 3}, {"srem128", 3},
};
static int func_arity(const char *f) {
  for (size_t i = 0; i < sizeof FUNCS / sizeof *FUNCS; i++) if (!strcmp(FUNCS[i].n, f)) return FUNCS[i].a;
  return fm_ieee_arity(f);
}

static fm_x *xnew(int k) { fm_x *x = tmalloc(sizeof *x); x->k = k; return x; }
static fm_x *xk(u64 v) { fm_x *x = xnew(X_K); x->v = v; return x; }

typedef struct { const fm_tok *t; int n, p; const char *where; int bad; } Px;
static fm_x *ex(Px *P, int level);
static void perr(Px *P, const char *what) {
  if (!P->bad) { char *tx = fm_toks_text(P->t, P->n); err("%s: %s in %s", P->where, what, tx); free(tx); }
  P->bad = 1;
}
static int expect(Px *P, const char *o) {
  if (P->p >= P->n || !is_op(&P->t[P->p], o)) { char m[32]; snprintf(m, sizeof m, "expected '%s'", o); perr(P, m); return 0; }
  P->p++; return 1;
}
static fm_x *atom(Px *P) {
  if (P->bad) return NULL;
  if (P->p >= P->n) { perr(P, "expression ends early:"); return NULL; }
  const fm_tok *t = &P->t[P->p++];
  if (t->k == 'n') return xk(t->n);
  if (is_op(t, "(")) { fm_x *e = ex(P, 1); if (!expect(P, ")")) return NULL; return e; }
  if (t->k == 'o' && (!strcmp(t->s, "-") || !strcmp(t->s, "~") || !strcmp(t->s, "!"))) {
    fm_x *x = xnew(X_UN); x->s = t->s; x->a = atom(P); return P->bad ? NULL : x;
  }
  if (is_op(t, "$")) { fm_x *x = xnew(X_V); x->s = I("$"); return x; }
  if (t->k == 'w') {
    if (P->p < P->n && is_op(&P->t[P->p], "(")) {
      P->p++;
      fm_x **args = NULL; int na = 0, cap = 0;
      if (P->p < P->n && !is_op(&P->t[P->p], ")")) {
        for (;;) {
          fm_x *a = ex(P, 1); if (P->bad) return NULL;
          PUSH(args, na, cap, a);
          if (P->p < P->n && is_op(&P->t[P->p], ",")) { P->p++; continue; }
          break;
        }
      } else if (P->p >= P->n) { perr(P, "expression ends early:"); return NULL; }
      if (!expect(P, ")")) return NULL;
      if (func_arity(t->s) != na) {
        if (!P->bad) err("%s: unknown function %s/%d", P->where, t->s, na);
        P->bad = 1; return NULL;
      }
      fm_x *x = xnew(X_CALL); x->s = t->s; x->args = args; x->nargs = na; return x;
    }
    if (!strcmp(t->s, "undefined")) { fm_x *x = xnew(X_CALL); x->s = t->s; return x; }
    if (P->p < P->n && is_op(&P->t[P->p], "[")) {
      P->p++;
      fm_x *e = ex(P, 1); if (!expect(P, "]")) return NULL;
      fm_x *x = xnew(X_FILE); x->s = t->s; x->a = e; return x;
    }
    fm_x *x = xnew(X_V); x->s = t->s; return x;
  }
  { char m[64]; snprintf(m, sizeof m, "unexpected '%s'", t->k == 's' ? t->s : t->s); perr(P, m); }
  return NULL;
}
static fm_x *ex(Px *P, int level) {
  fm_x *a = atom(P);
  while (!P->bad && P->p < P->n && P->t[P->p].k == 'o' && prec(&P->t[P->p]) >= level) {
    const char *o = P->t[P->p].s; int pl = prec(&P->t[P->p]);
    P->p++;
    fm_x *b = ex(P, pl + 1);
    if (P->bad) return NULL;
    fm_x *x = xnew(X_BIN); x->s = o; x->a = a; x->b = b; a = x;
  }
  return P->bad ? NULL : a;
}
static fm_x *parse_expr(const fm_tok *t, int n, const char *where) {
  Px P = {t, n, 0, where, 0};
  fm_x *e = ex(&P, 1);
  if (P.bad) return NULL;
  if (P.p != n) { perr(&P, "trailing tokens"); return NULL; }
  return e;
}

/* split_args: top-level comma split. Returns the count; ranges in lo/hi. */
static int split_args(const fm_tok *t, int n, int *lo, int *hi, int max) {
  int parts = 0, d = 0, start = 0;
  for (int i = 0; i < n; i++) {
    if (t[i].k == 'o' && (!strcmp(t[i].s, "(") || !strcmp(t[i].s, "["))) d++;
    if (t[i].k == 'o' && (!strcmp(t[i].s, ")") || !strcmp(t[i].s, "]"))) d--;
    if (is_op(&t[i], ",") && d == 0) { if (parts < max) { lo[parts] = start; hi[parts] = i; } parts++; start = i + 1; }
  }
  if (parts < max) { lo[parts] = start; hi[parts] = n; }
  return parts + 1;
}

static fm_s *snew(int k) { fm_s *s = tmalloc(sizeof *s); s->k = k; return s; }
static void bpush(fm_body *b, fm_s *s) { b->v = trealloc(b->v, sizeof *b->v * (size_t)(b->n + 1)); b->v[b->n++] = s; }

static fm_s *parse_stmt(const fm_tok *t, int n, const char *where) {
  if (n && is_word(&t[0], "trap")) {
    if (n != 2 || t[1].k != 's') { err("%s: trap \"why\"", where); return NULL; }
    fm_s *s = snew(S_TRAP); s->s = t[1].s; return s;
  }
  if (n > 2 && is_word(&t[0], "store") && is_op(&t[1], "(") && is_op(&t[n - 1], ")")) {
    int lo[4], hi[4];
    int k = split_args(t + 2, n - 3, lo, hi, 4);
    if (k != 3) { err("%s: store(n, address, value)", where); return NULL; }
    fm_s *s = snew(S_STORE);
    s->a = parse_expr(t + 2 + lo[0], hi[0] - lo[0], where); if (!s->a) return NULL;
    s->b = parse_expr(t + 2 + lo[1], hi[1] - lo[1], where); if (!s->b) return NULL;
    s->c = parse_expr(t + 2 + lo[2], hi[2] - lo[2], where); if (!s->c) return NULL;
    return s;
  }
  if (n >= 3 && t[0].k == 'w' && is_op(&t[1], "=")) {
    fm_s *s = snew(S_SET); s->s = t[0].s; s->a = parse_expr(t + 2, n - 2, where);
    return s->a ? s : NULL;
  }
  if (n >= 5 && t[0].k == 'w' && is_op(&t[1], "[")) {
    int j = -1;
    for (int i = 0; i < n; i++) if (is_op(&t[i], "=")) { j = i; break; }
    if (j >= 0 && is_op(&t[j - 1], "]")) {
      fm_s *s = snew(S_SETF); s->s = t[0].s;
      s->a = parse_expr(t + 2, j - 3, where); if (!s->a) return NULL;
      s->b = parse_expr(t + j + 1, n - j - 1, where); if (!s->b) return NULL;
      return s;
    }
  }
  char *tx = fm_toks_text(t, n); err("%s: not a meaning statement: %s", where, tx); free(tx);
  return NULL;
}

typedef struct { fm_tok *t; int n; const char *where; } Line;

static int line_is(const Line *l, const char *w) { return l->n == 1 && is_word(&l->t[0], w); }

/* parse_block: statements from i up to else/end; *at is that line. Returns 0 on error. */
static int parse_block(Line *lines, int nl, int i, const char *where_end, fm_body *body, int *at) {
  for (;;) {
    if (i >= nl) { err("%s: means without end", where_end); return 0; }
    Line *l = &lines[i];
    if (line_is(l, "end") || line_is(l, "else")) { *at = i; return 1; }
    if (is_word(&l->t[0], "if")) {
      fm_s *s = snew(S_IF);
      s->a = parse_expr(l->t + 1, l->n - 1, l->where); if (!s->a) return 0;
      if (!parse_block(lines, nl, i + 1, where_end, &s->th, &i)) return 0;
      if (line_is(&lines[i], "else") && !parse_block(lines, nl, i + 1, where_end, &s->el, &i)) return 0;
      bpush(body, s);
      i++;
    } else {
      fm_s *s = parse_stmt(l->t, l->n, l->where); if (!s) return 0;
      bpush(body, s);
      i++;
    }
  }
}

/* ------------------------------------------------------------------ SPEC 5 patterns */

static fm_pat pattern(const fm_tok *t, int n) {
  fm_pat p = {0}; int cap = 0;
  fm_item it = {0}; it.lit = t[0];
  PUSH(p.v, p.n, cap, it);
  int i = 1;
  while (i < n) {
    fm_item x = {0};
    if (t[i].k == 'w') {
      if (i + 2 < n && is_op(&t[i + 1], ":") && t[i + 2].k == 'w') {
        x.cap = 1; x.name = t[i].s; x.cls = t[i + 2].s; PUSH(p.v, p.n, cap, x); i += 3; continue;
      }
      x.cap = 1; x.name = t[i].s; x.cls = NULL;
    } else if (t[i].k == 's') {
      x.lit.k = 'w'; x.lit.s = t[i].s;
    } else x.lit = t[i];
    PUSH(p.v, p.n, cap, x);
    i++;
  }
  return p;
}

/* ------------------------------------------------------------------ libraries */

typedef struct { const char *key; int *v; int n, cap; } Bucket;    /* head -> indices */
typedef struct { Bucket *b; int cap, n; } Map;

static int map_slot(Map *m, const char *key) {           /* keys are interned */
  if (2 * (m->n + 1) > m->cap) {
    int cap = m->cap ? 2 * m->cap : 64;
    Bucket *nb = xmalloc(sizeof *nb * (size_t)cap);
    for (int i = 0; i < m->cap; i++) if (m->b[i].key) {
      size_t j = ((size_t)m->b[i].key >> 3) * 11400714819323198485u >> 7 & (size_t)(cap - 1);
      while (nb[j].key) j = (j + 1) & (size_t)(cap - 1);
      nb[j] = m->b[i];
    }
    free(m->b); m->b = nb; m->cap = cap;
  }
  size_t j = ((size_t)key >> 3) * 11400714819323198485u >> 7 & (size_t)(m->cap - 1);
  while (m->b[j].key && m->b[j].key != key) j = (j + 1) & (size_t)(m->cap - 1);
  if (!m->b[j].key) { m->b[j].key = key; m->n++; }
  return (int)j;
}
static Bucket *map_get(const Map *m, const char *key) {
  if (!m->cap) return NULL;
  size_t j = ((size_t)key >> 3) * 11400714819323198485u >> 7 & (size_t)(m->cap - 1);
  while (m->b[j].key) { if (m->b[j].key == key) return &m->b[j]; j = (j + 1) & (size_t)(m->cap - 1); }
  return NULL;
}
static void map_add(Map *m, const char *key, int v) { int j = map_slot(m, key); Bucket *b = &m->b[j]; PUSH(b->v, b->n, b->cap, v); }
static void map_set(Map *m, const char *key, int v) { int j = map_slot(m, key); Bucket *b = &m->b[j]; b->n = 0; PUSH(b->v, b->n, b->cap, v); }
static int map_one(const Map *m, const char *key) { Bucket *b = map_get(m, key); return b && b->n ? b->v[0] : -1; }

struct fm_lib {
  fm_reg *regs; int nregs, capregs; Map regix;
  const char **letn; u64 *letv; int nlets, caplets; Map letix;
  fm_rule **rules; int nrules, caprules;
  fm_meaning **stand; int nstand, capstand;
  fm_file *files; int nfiles, capfiles; Map fileix;
  fm_scalar *scalars; int nscalars, capscalars; Map scalix;
  fm_slice *slices; int nslices, capslices; Map sliceix;
  const char **seen; int nseen, capseen;
  int names_only;
  Map by_head, stand_head;
  int failed;
};

int fm_lib_nfiles(fm_lib *L) { return L->nfiles; }
const fm_file *fm_lib_file(fm_lib *L, int i) { return &L->files[i]; }
int fm_lib_nscalars(fm_lib *L) { return L->nscalars; }
const fm_scalar *fm_lib_scalar(fm_lib *L, int i) { return &L->scalars[i]; }
int fm_lib_nslices(fm_lib *L) { return L->nslices; }
const fm_slice *fm_lib_slice(fm_lib *L, int i) { return &L->slices[i]; }
int fm_lib_nregs(fm_lib *L) { return L->nregs; }
const fm_reg *fm_lib_reg(fm_lib *L, int i) { return &L->regs[i]; }
int fm_lib_nlets(fm_lib *L) { return L->nlets; }
const char *fm_lib_let(fm_lib *L, int i, u64 *v) { *v = L->letv[i]; return L->letn[i]; }
int fm_lib_nrules(fm_lib *L) { return L->nrules; }
fm_rule *fm_lib_rule(fm_lib *L, int i) { return L->rules[i]; }
int fm_lib_nstandalone(fm_lib *L) { return L->nstand; }
fm_meaning *fm_lib_standalone(fm_lib *L, int i) { return L->stand[i]; }
const fm_file *fm_lib_find_file(fm_lib *L, const char *n) { int i = map_one(&L->fileix, I(n)); return i < 0 ? NULL : &L->files[i]; }
int fm_lib_file_index(fm_lib *L, const char *n) { return map_one(&L->fileix, I(n)); }
int fm_lib_scalar_index(fm_lib *L, const char *n) { return map_one(&L->scalix, I(n)); }
int fm_lib_scalar_bits(fm_lib *L, const char *n) { int i = map_one(&L->scalix, I(n)); return i < 0 ? -1 : L->scalars[i].bits; }

static const fm_reg *lib_reg(const fm_lib *L, const char *name) { int i = map_one(&L->regix, name); return i < 0 ? NULL : &L->regs[i]; }
static int lib_let(const fm_lib *L, const char *name, u64 *v) { int i = map_one(&L->letix, name); if (i < 0) return 0; *v = L->letv[i]; return 1; }

static const char *const HELPERS[] = {"rv", "x", "a", "l", "kw"};
int fm_rule_helper(const fm_rule *r) {
  const char *d = strchr(r->head, '.');
  if (!d) return 0;
  for (int i = 0; i < 5; i++) if ((size_t)(d - r->head) == strlen(HELPERS[i]) && !strncmp(r->head, HELPERS[i], (size_t)(d - r->head))) return 1;
  return 0;
}

/* skip: from a block opener at i, the index of its matching `end` (if/rule nesting) */
static int skip(Line *lines, int nl, int i) {
  int d = 1;
  while (d) {
    i++;
    if (i >= nl) return nl - 1;
    Line *l = &lines[i];
    int arrow = 0;
    for (int k = 0; k < l->n; k++) if (is_op(&l->t[k], "=>")) arrow = 1;
    if (is_word(&l->t[0], "if") || (is_word(&l->t[0], "rule") && !arrow)) d++;
    else if (line_is(l, "end")) d--;
  }
  return i;
}

static int const_eval(fm_lib *L, const fm_x *e, u64 *v) {
  switch (e->k) {
  case X_K: *v = e->v; return 1;
  case X_V: { const fm_reg *r = lib_reg(L, e->s); if (r) { *v = r->v; return 1; } return lib_let(L, e->s, v); }
  case X_UN: { u64 a; if (!const_eval(L, e->a, &a)) return 0; *v = fm_unop(e->s, a); return 1; }
  case X_BIN: { u64 a, b; if (!const_eval(L, e->a, &a) || !const_eval(L, e->b, &b)) return 0;
    return fm_binop(e->s, a, b, v) == FM_OK; }
  }
  return 0;
}

static void let_(fm_lib *L, Line *l) {
  fm_tok *t = l->t;
  if (l->n >= 6 && is_op(&t[2], ":") && t[3].k == 'w' && is_op(&t[4], "=")) {
    char save[1024]; strcpy(save, g_err);
    fm_x *e = parse_expr(t + 5, l->n - 5, l->where);
    u64 v;
    if (e && const_eval(L, e, &v)) {
      int i = map_one(&L->regix, t[1].s);
      fm_reg r = {t[1].s, t[3].s, v};
      if (i >= 0) L->regs[i] = r;
      else { PUSH(L->regs, L->nregs, L->capregs, r); map_set(&L->regix, t[1].s, L->nregs - 1); }
    }
    strcpy(g_err, save);
  } else if (l->n >= 4 && is_op(&t[2], "=")) {
    char save[1024]; strcpy(save, g_err);
    fm_x *e = parse_expr(t + 3, l->n - 3, l->where);
    u64 v;
    if (e && const_eval(L, e, &v)) {
      int i = map_one(&L->letix, t[1].s);
      if (i >= 0) L->letv[i] = v;
      else {
        int c2 = L->caplets;
        PUSH(L->letn, L->nlets, L->caplets, t[1].s);
        if (c2 != L->caplets) L->letv = xrealloc(L->letv, sizeof *L->letv * (size_t)L->caplets);
        L->letv[L->nlets - 1] = v;
        map_set(&L->letix, t[1].s, L->nlets - 1);
      }
    }
    strcpy(g_err, save);
  }
}

static int all_digits(const fm_tok *t) { return t->k == 'n'; }
static int is_wordish(const fm_tok *t) {              /* [\w.]+ */
  if (t->k == 'w') return 1;
  return 0;
}

static int state_(fm_lib *L, Line *l) {
  fm_tok *t = l->t + 1; int n = l->n - 1;
  if (is_word(&l->t[0], "slice")) {
    /* CLASS = FILE [ LO : HI ] write MODE */
    if (n == 10 && is_op(&t[1], "=") && is_op(&t[3], "[") && all_digits(&t[4]) && is_op(&t[5], ":") &&
        all_digits(&t[6]) && is_op(&t[7], "]") && is_word(&t[8], "write") &&
        (is_word(&t[9], "zext") || is_word(&t[9], "merge") || is_word(&t[9], "sext")) &&
        t[0].k == 'w' && t[2].k == 'w') {
      fm_slice s = {t[0].s, t[2].s, t[9].s, (int)t[4].n, (int)(t[6].n - t[4].n)};
      int i = map_one(&L->sliceix, s.cls);
      if (i >= 0) L->slices[i] = s;
      else { PUSH(L->slices, L->nslices, L->capslices, s); map_set(&L->sliceix, s.cls, L->nslices - 1); }
      return 1;
    }
    err("%s: slice CLASS = FILE[LO:HI] write zext|merge|sext", l->where); return 0;
  }
  if ((n == 4 || n == 6) && t[0].k == 'w' && is_op(&t[1], "[") && all_digits(&t[2]) && is_op(&t[3], "]") &&
      (n == 4 || (is_word(&t[4], "zero") && all_digits(&t[5])))) {
    fm_file f = {t[0].s, (int)t[2].n, n == 6 ? (int)t[5].n : -1};
    int i = map_one(&L->fileix, f.name);
    if (i >= 0) L->files[i] = f;
    else { PUSH(L->files, L->nfiles, L->capfiles, f); map_set(&L->fileix, f.name, L->nfiles - 1); }
    return 1;
  }
  /* NAME , NAME ... : BITS */
  int ok = n >= 3 && all_digits(&t[n - 1]) && is_op(&t[n - 2], ":");
  for (int i = 0; ok && i < n - 2; i++) ok = (i % 2 == 0) ? is_wordish(&t[i]) : is_op(&t[i], ",");
  if (ok && (n - 2) % 2 == 1) {
    for (int i = 0; i < n - 2; i += 2) {
      fm_scalar s = {t[i].s, (int)t[n - 1].n};
      int j = map_one(&L->scalix, s.name);
      if (j >= 0) L->scalars[j] = s;
      else { PUSH(L->scalars, L->nscalars, L->capscalars, s); map_set(&L->scalix, s.name, L->nscalars - 1); }
    }
    return 1;
  }
  err("%s: state FILE[N] [zero K]  or  state NAME, ... : BITS", l->where);
  return 0;
}

/* means: returns the new index, -1 on error */
static int means_(fm_lib *L, Line *lines, int nl, int i, fm_rule *last, int keep) {
  Line *l = &lines[i];
  if (!keep) {
    if (l->n == 1 || is_op(&l->t[l->n - 1], "=>")) return skip(lines, nl, i);
    return i;
  }
  int k = -1;
  for (int j = 0; j < l->n; j++) if (is_op(&l->t[j], "=>")) { k = j; break; }
  if (k >= 0) {
    fm_meaning *m = xmalloc(sizeof *m);
    m->pat = pattern(l->t + 1, k - 1); m->where = l->where;
    if (k == l->n - 1) { if (!parse_block(lines, nl, i + 1, l->where, &m->body, &i)) return -1; }
    else { fm_s *s = parse_stmt(l->t + k + 1, l->n - k - 1, l->where); if (!s) return -1; bpush(&m->body, s); }
    PUSH(L->stand, L->nstand, L->capstand, m);
    return i;
  }
  if (!last) { err("%s: an attached meaning must follow its rule (or write means PATTERN => ...)", l->where); return -1; }
  fm_meaning *m = xmalloc(sizeof *m);
  m->where = l->where;
  if (l->n == 1) { if (!parse_block(lines, nl, i + 1, l->where, &m->body, &i)) return -1; }
  else { fm_s *s = parse_stmt(l->t + 1, l->n - 1, l->where); if (!s) return -1; bpush(&m->body, s); }
  if (last->meaning) { err("%s: rule %s already has a meaning", l->where, last->where); return -1; }
  m->pat = last->pat; m->rule = last;
  last->meaning = m;
  return i;
}

/* os.path.normpath for the paths a library names */
static char *normpath(const char *p) {
  size_t n = strlen(p);
  char *out = xmalloc(n + 2);
  const char *parts[512]; size_t lens[512]; int np = 0;
  int abs_ = p[0] == '/';
  const char *s = p;
  while (*s) {
    while (*s == '/') s++;
    if (!*s) break;
    const char *e = strchr(s, '/'); size_t len = e ? (size_t)(e - s) : strlen(s);
    if (len == 1 && s[0] == '.') {}
    else if (len == 2 && s[0] == '.' && s[1] == '.') {
      if (np && !(lens[np - 1] == 2 && parts[np - 1][0] == '.' && parts[np - 1][1] == '.')) np--;
      else if (!abs_) { parts[np] = s; lens[np] = len; np++; }
    } else if (np < 512) { parts[np] = s; lens[np] = len; np++; }
    s += len;
  }
  size_t o = 0;
  if (abs_) out[o++] = '/';
  for (int i = 0; i < np; i++) { if (i) out[o++] = '/'; memcpy(out + o, parts[i], lens[i]); o += lens[i]; }
  if (!o) out[o++] = '.';
  out[o] = 0;
  return out;
}

static int load(fm_lib *L, const char *path0) {
  char *path = normpath(path0);
  const char *ip = I(path); free(path);
  for (int i = 0; i < L->nseen; i++) if (L->seen[i] == ip) return 1;
  PUSH(L->seen, L->nseen, L->capseen, ip);
  FILE *f = fopen(ip, "r");
  if (!f) { err("%s: cannot open", ip); return 0; }
  Line *lines = NULL; int nl = 0, cap = 0;
  char *buf = NULL; size_t bcap = 0; ssize_t got; int lineno = 0;
  while ((got = getline(&buf, &bcap, f)) >= 0) {
    lineno++;
    if (got && buf[got - 1] == '\n') buf[--got] = 0;
    char where[1200]; snprintf(where, sizeof where, "%s:%d", ip, lineno);
    fm_tok *t; int n = lex(buf, &t, where);
    if (n < 0) { free(buf); fclose(f); return 0; }
    if (n) { Line l = {t, n, I(where)}; PUSH(lines, nl, cap, l); }
  }
  free(buf); fclose(f);
  int i = 0; fm_rule *last = NULL; int pending_cost = -1, pending_uops = -1;
  while (i < nl) {
    Line *l = &lines[i];
    fm_tok *h = &l->t[0];
    if (is_op(h, "@")) {
      if (l->n >= 3 && is_word(&l->t[1], "cost") && l->t[2].k == 'n') {
        int lat = (int)l->t[2].n;
        int uops = 1;
        int ok_cost = (l->n == 3 && lat > 0);
        if (l->n == 6 && is_word(&l->t[3], "uops") && is_op(&l->t[4], "=") &&
            l->t[5].k == 'n' && l->t[5].n > 0) {
          uops = (int)l->t[5].n;
          ok_cost = 1;
        }
        if (ok_cost) { pending_cost = lat; pending_uops = uops; }
      }
      i++; continue;
    }
    int label = l->n == 2 && is_op(&l->t[1], ":");
    int arrow = -1;
    for (int k = 0; k < l->n; k++) if (is_op(&l->t[k], "=>")) { arrow = k; break; }
    if (is_word(h, "include") && l->n == 2 && l->t[1].k == 's') {
      char *inc;
      if (l->t[1].s[0] == '/') inc = strdup(l->t[1].s);
      else {
        const char *slash = strrchr(ip, '/');
        size_t dl = slash ? (size_t)(slash - ip) : 0;
        inc = xmalloc(dl + strlen(l->t[1].s) + 2);
        if (dl) { memcpy(inc, ip, dl); inc[dl] = '/'; strcpy(inc + dl + 1, l->t[1].s); }
        else strcpy(inc, l->t[1].s);
      }
      int ok = load(L, inc); free(inc);
      if (!ok) return 0;
      last = NULL; pending_cost = -1; pending_uops = -1;
    } else if (is_word(h, "let") && l->n >= 4) {
      let_(L, l); last = NULL; pending_cost = -1; pending_uops = -1;
    } else if (h->k == 'w' && (!strcmp(h->s, "state") || !strcmp(h->s, "slice")) && !label) {
      if (!state_(L, l)) return 0;
      pending_cost = -1; pending_uops = -1;
    } else if (is_word(h, "means") && !label) {
      i = L->names_only ? means_(L, lines, nl, i, NULL, 0) : means_(L, lines, nl, i, last, 1);
      if (i < 0) return 0;
      last = NULL; pending_cost = -1; pending_uops = -1;
    } else if (is_word(h, "rule") && L->names_only) {
      if (l->n == 1 || arrow < 0) i = skip(lines, nl, i);
      last = NULL; pending_cost = -1; pending_uops = -1;
    } else if (is_word(h, "rule")) {
      if (l->n == 1) { i = skip(lines, nl, i); last = NULL; pending_cost = -1; pending_uops = -1; }
      else {
        int a = arrow >= 0 ? arrow : l->n;
        fm_rule *r = xmalloc(sizeof *r);
        r->toks = l->t + 1; r->ntoks = a - 1; r->where = l->where; r->file = ip; r->head = l->t[1].s;
        if (l->t[1].k == 'n') { char tmp[32]; snprintf(tmp, sizeof tmp, "%llu", (unsigned long long)l->t[1].n); r->head = I(tmp); }
        r->pat = pattern(r->toks, r->ntoks);
        r->cost = pending_cost;
        r->uops = pending_uops;
        pending_cost = -1; pending_uops = -1;
        PUSH(L->rules, L->nrules, L->caprules, r);
        last = r;
        if (arrow < 0) i = skip(lines, nl, i);
      }
    } else { last = NULL; pending_cost = -1; pending_uops = -1; }
    i++;
  }
  return 1;
}

fm_lib *fm_lib_new(const char *const *paths, int np, const char *const *names_from, int nn) {
  fm_lib *L = xmalloc(sizeof *L);
  g_err[0] = 0;
  for (int i = 0; i < nn; i++) { L->names_only = 1; if (!load(L, names_from[i])) return NULL; }
  L->names_only = 0;
  for (int i = 0; i < np; i++) if (!load(L, paths[i])) return NULL;
  for (int i = 0; i < L->nrules; i++) map_add(&L->by_head, L->rules[i]->head, i);
  for (int i = 0; i < L->nstand; i++) {
    const fm_tok *h = &L->stand[i]->pat.v[0].lit;
    const char *k = h->k == 'n' ? NULL : h->s;
    if (h->k == 'n') { char tmp[32]; snprintf(tmp, sizeof tmp, "%llu", (unsigned long long)h->n); k = I(tmp); }
    map_add(&L->stand_head, k, i);
  }
  return L;
}

/* ------------------------------------------------------------------ matching */

typedef struct { const fm_pat *p; const fm_tok *t; int nt; const fm_lib *L; fm_cap *caps; int ncaps; } Mx;

static int go(Mx *M, int pi, int ti) {
  if (pi == M->p->n) return ti == M->nt;
  const fm_item *k = &M->p->v[pi];
  if (!k->cap) return ti < M->nt && tok_eq(&M->t[ti], &k->lit) && go(M, pi + 1, ti + 1);
  int save = M->ncaps;
  if (k->cls) {
    if (ti < M->nt && M->t[ti].k == 'w') {
      const fm_reg *r = lib_reg(M->L, M->t[ti].s);
      if (r && r->cls == k->cls) {
        fm_cap c = {k->name, ti, ti + 1}; M->caps[M->ncaps++] = c;
        if (go(M, pi + 1, ti + 1)) return 1;
        M->ncaps = save;
      }
    }
    return 0;
  }
  int d = 0;
  for (int e = ti; e < M->nt; e++) {
    const fm_tok *x = &M->t[e];
    if (x->k == 'o' && (!strcmp(x->s, "(") || !strcmp(x->s, "["))) d++;
    if (x->k == 'o' && (!strcmp(x->s, ")") || !strcmp(x->s, "]"))) d--;
    if (d < 0 || (is_op(x, ",") && d == 0)) return 0;
    if (d == 0) {
      fm_cap c = {k->name, ti, e + 1}; M->caps[M->ncaps++] = c;
      if (go(M, pi + 1, e + 1)) return 1;
      M->ncaps = save;
    }
  }
  return 0;
}
static int match(const fm_lib *L, const fm_pat *p, fm_found *f) {
  Mx M = {p, f->t, f->nt, L, f->caps, 0};
  if (p->n > 32) return 0;
  if (!go(&M, 0, 0)) return 0;
  /* a name captured twice keeps the later binding ({**c, name: ...}) */
  f->ncaps = M.ncaps;
  return 1;
}

static const char *basename_(const char *p) { const char *s = strrchr(p, '/'); return s ? s + 1 : p; }

fm_meaning *fm_find(fm_lib *L, const char *stmt, int portable, fm_found *f) {
  memset(f, 0, sizeof *f);
  int n = lex(stmt, &f->t, "?");
  if (n <= 0 || f->t[0].k != 'w') return NULL;
  f->nt = n;
  const char *h = f->t[0].s;
  Bucket *bs = map_get(&L->stand_head, h), *br = map_get(&L->by_head, h);
  if (portable) {
    for (int j = bs ? bs->n - 1 : -1; j >= 0; j--) if (match(L, &L->stand[bs->v[j]]->pat, f)) return L->stand[bs->v[j]];
    for (int j = br ? br->n - 1 : -1; j >= 0; j--) {
      fm_rule *r = L->rules[br->v[j]];
      if (match(L, &r->pat, f) && r->meaning && !strncmp(basename_(r->file), "lira-", 5)) return r->meaning;
    }
    return NULL;
  }
  for (int j = br ? br->n - 1 : -1; j >= 0; j--) {
    fm_rule *r = L->rules[br->v[j]];
    if (match(L, &r->pat, f)) {
      if (r->meaning) return r->meaning;
      break;
    }
  }
  for (int j = bs ? bs->n - 1 : -1; j >= 0; j--) if (match(L, &L->stand[bs->v[j]]->pat, f)) return L->stand[bs->v[j]];
  return NULL;
}

/* ------------------------------------------------------------------ concrete operations */

static i64 sg(u64 v) { return (i64)v; }

u64 fm_unop(const char *o, u64 a) {
  if (o[0] == '-') return (u64)0 - a;
  if (o[0] == '~') return ~a;
  return a == 0;
}

int fm_binop(const char *o, u64 a, u64 b, u64 *out) {
  switch (o[0]) {
  case '+': *out = a + b; return FM_OK;
  case '-': *out = a - b; return FM_OK;
  case '*': *out = a * b; return FM_OK;
  case '&': *out = a & b; return FM_OK;
  case '|': *out = a | b; return FM_OK;
  case '^': *out = a ^ b; return FM_OK;
  case '/': case '%': {
    if (!b) return FM_UNDEF;
    int nx = sg(a) < 0, ny = sg(b) < 0;
    u64 ax = nx ? (u64)0 - a : a, ay = ny ? (u64)0 - b : b;
    u64 q = ax / ay; if (nx != ny) q = (u64)0 - q;
    *out = o[0] == '/' ? q : a - q * b;
    return FM_OK;
  }
  case '<':
    if (o[1] == '<') { *out = b < 64 ? a << b : 0; return FM_OK; }
    *out = o[1] == '=' ? sg(a) <= sg(b) : sg(a) < sg(b); return FM_OK;
  case '>':
    if (o[1] == '>') { u64 s = b < 63 ? b : 63; *out = (u64)(sg(a) >> s); return FM_OK; }
    *out = o[1] == '=' ? sg(a) >= sg(b) : sg(a) > sg(b); return FM_OK;
  case '=': *out = a == b; return FM_OK;
  case '!': *out = a != b; return FM_OK;
  }
  err("bad operator %s", o);
  return FM_ERR;
}

static int bitlen(u64 x) { int n = 0; while (x) { n++; x >>= 1; } return n; }

static int decode_bit_masks(u64 N, u64 immr, u64 imms, u64 *out) {
  /* Arm ARM J1 DecodeBitMasks (immediate): the 64-bit wmask, or reserved */
  u128 combined = ((u128)N << 6) | (~imms & 0x3F);
  if (combined == 0) return FM_UNDEF;
  int length = 0; { u128 c = combined; while (c >>= 1) length++; }
  if (length < 1) return FM_UNDEF;
  if (length > 6) { err("decodebitmasks: N %llu", (unsigned long long)N); return FM_ERR; }
  u64 levels = ((u64)1 << length) - 1;
  u64 S = imms & levels, R = immr & levels;
  if (S == levels) return FM_UNDEF;
  int esize = 1 << length;
  u64 emask = esize == 64 ? ~(u64)0 : ((u64)1 << esize) - 1;
  u64 welem = S + 1 >= 64 ? ~(u64)0 : ((u64)1 << (S + 1)) - 1;
  if (R) welem = ((welem >> R) | (welem << (esize - (int)R))) & emask;
  u64 o = 0;
  for (int k = 0; k < 64; k += esize) o |= welem << k;
  *out = o;
  return FM_OK;
}

static int is_(const char *a, const char *b) { return !strcmp(a, b); }

int fm_call(const char *f, const u64 *a, int n, u64 *out) {
  if (is_(f, "sext")) {
    u64 w = a[0], x = a[1];
    if (w < 1 || w > 64) { err("sext width %llu", (unsigned long long)w); return FM_ERR; }
    if (w < 64) { x &= ((u64)1 << w) - 1; if (x >> (w - 1)) x -= (u64)1 << w; }
    *out = x; return FM_OK;
  }
  if (is_(f, "zext")) {
    u64 w = a[0];
    if (w > 64) { err("zext width %llu", (unsigned long long)w); return FM_ERR; }
    *out = w == 64 ? a[1] : a[1] & (((u64)1 << w) - 1); return FM_OK;
  }
  if (is_(f, "ult")) { *out = a[0] < a[1]; return FM_OK; }
  if (is_(f, "ule")) { *out = a[0] <= a[1]; return FM_OK; }
  if (is_(f, "lshr")) { *out = a[1] < 64 ? a[0] >> a[1] : 0; return FM_OK; }
  if (is_(f, "udiv") || is_(f, "urem")) {
    if (!a[1]) return FM_UNDEF;
    *out = f[1] == 'd' ? a[0] / a[1] : a[0] % a[1]; return FM_OK;
  }
  if (is_(f, "mulhu")) { *out = (u64)(((u128)a[0] * a[1]) >> 64); return FM_OK; }
  if (is_(f, "mulh")) {
    u64 h = (u64)(((u128)a[0] * a[1]) >> 64);
    if (sg(a[0]) < 0) h -= a[1];
    if (sg(a[1]) < 0) h -= a[0];
    *out = h; return FM_OK;
  }
  if (is_(f, "mulhsu")) {
    u64 h = (u64)(((u128)a[0] * a[1]) >> 64);
    if (sg(a[0]) < 0) h -= a[1];
    *out = h; return FM_OK;
  }
  if (is_(f, "udiv128") || is_(f, "urem128") || is_(f, "sdiv128") || is_(f, "srem128")) {
    u128 num = ((u128)a[0] << 64) | a[1];
    u64 d = a[2];
    if (f[0] == 's') {
      if (!d) return FM_UNDEF;
      int nn = (int)(a[0] >> 63), nd = sg(d) < 0;
      u128 an = nn ? (u128)0 - num : num;
      u128 ad = nd ? (u128)((u64)0 - d) : (u128)d;
      u128 q = an / ad, r = an % ad;
      if (nn != nd) q = (u128)0 - q;
      if (nn) r = (u128)0 - r;
      *out = (u64)(f[1] == 'd' ? q : r); return FM_OK;
    }
    if (!d) return FM_UNDEF;
    *out = (u64)(f[1] == 'd' ? num / d : num % d); return FM_OK;
  }
  if (is_(f, "clz")) { *out = (u64)(64 - bitlen(a[0])); return FM_OK; }
  if (is_(f, "ctz")) { u64 x = a[0]; int k = 0; if (!x) { *out = 64; return FM_OK; } while (!(x & 1)) { x >>= 1; k++; } *out = (u64)k; return FM_OK; }
  if (is_(f, "cpop")) { u64 x = a[0]; int k = 0; while (x) { k += (int)(x & 1); x >>= 1; } *out = (u64)k; return FM_OK; }
  if (is_(f, "crc32")) {
    u64 poly = a[0], acc = a[1] & 0xFFFFFFFFu, v = a[2], nb = a[3];
    if (nb > (u64)1 << 20) { err("crc32: %llu bytes", (unsigned long long)nb); return FM_ERR; }
    for (u64 k = 0; k < 8 * nb; k++) {
      acc ^= k < 64 ? (v >> k) & 1 : 0;
      acc = (acc >> 1) ^ ((acc & 1) ? poly : 0);
    }
    *out = acc; return FM_OK;
  }
  if (is_(f, "fits")) {
    u64 w = a[0]; i64 v = sg(a[1]);
    if (w == 0) { err("fits width 0"); return FM_ERR; }
    if (w >= 65) { *out = 1; return FM_OK; }
    if (w == 64) { *out = 1; return FM_OK; }
    i64 lim = (i64)1 << (w - 1);
    *out = -lim <= v && v < lim; return FM_OK;
  }
  if (is_(f, "decodebitmasks")) return decode_bit_masks(a[0], a[1], a[2], out);
  if (is_(f, "clmul") || is_(f, "clmulh") || is_(f, "clmulr")) {
    u128 x = 0;
    for (int i = 0; i < 64; i++) if ((a[1] >> i) & 1) x ^= (u128)a[0] << i;
    *out = is_(f, "clmul") ? (u64)x : is_(f, "clmulh") ? (u64)(x >> 64) : (u64)(x >> 63);
    return FM_OK;
  }
  if (!strncmp(f, "fexc.", 5)) return fm_ieee_call(f + 5, 1, a, n, out);
  if (fm_ieee_arity(f) >= 0) return fm_ieee_call(f, 0, a, n, out);
  err("%s", f);
  return FM_ERR;
}

/* ------------------------------------------------------------------ binding */

typedef struct {
  fm_lib *L; fm_meaning *m; fm_found *f;
  const fm_label *labels; int nlabels;
  const char *temps[256]; int ntemps;
  fm_x *capx[32]; int capdone[32];
  int bad;
} Bx;

static int has_temp(Bx *B, const char *n) { for (int i = 0; i < B->ntemps; i++) if (B->temps[i] == n) return 1; return 0; }
static int cap_index(Bx *B, const char *n) {            /* the latest binding of a name */
  for (int i = B->f->ncaps - 1; i >= 0; i--) if (B->f->caps[i].name == n) return i;
  return -1;
}
static int label(Bx *B, const char *n, u64 *v) {
  for (int i = 0; i < B->nlabels; i++) if (!strcmp(B->labels[i].name, n)) { *v = B->labels[i].v; return 1; }
  return 0;
}

static fm_x *reg_of(Bx *B, const char *name) {
  const fm_reg *r = lib_reg(B->L, name);
  int si = map_one(&B->L->sliceix, r->cls);
  fm_x *x = xnew(X_REG); x->v = r->v;
  if (si >= 0) { fm_slice *s = &B->L->slices[si]; x->s = s->file; x->lo = s->lo; x->bits = s->bits; x->mode = s->mode; return x; }
  if (map_one(&B->L->fileix, r->cls) < 0) {
    err("no state for register class %s (write `state %s[N]`)", r->cls, r->cls); B->bad = 1; return NULL;
  }
  x->s = r->cls; x->lo = 0; x->bits = 64; x->mode = I("zext");
  return x;
}

static fm_x *name_free(Bx *B, fm_x *e) {
  if (B->bad) return NULL;
  if (e->k == X_V) {
    u64 v;
    if (lib_reg(B->L, e->s)) return reg_of(B, e->s);
    if (label(B, e->s, &v)) return xk(v);
    if (lib_let(B->L, e->s, &v)) return xk(v);
    err("%s: unknown name %s in operand", B->m->where, e->s); B->bad = 1; return NULL;
  }
  if (e->k == X_UN) { fm_x *x = xnew(X_UN); x->s = e->s; x->a = name_free(B, e->a); return B->bad ? NULL : x; }
  if (e->k == X_BIN) { fm_x *x = xnew(X_BIN); x->s = e->s; x->a = name_free(B, e->a); x->b = name_free(B, e->b); return B->bad ? NULL : x; }
  if (e->k == X_CALL) {
    fm_x *x = xnew(X_CALL); x->s = e->s; x->nargs = e->nargs; x->args = tmalloc(sizeof *x->args * (size_t)(e->nargs + 1));
    for (int i = 0; i < e->nargs; i++) { x->args[i] = name_free(B, e->args[i]); if (B->bad) return NULL; }
    return x;
  }
  return e;
}

static fm_x *capture(Bx *B, int ci) {
  if (B->capdone[ci]) return B->capx[ci];
  fm_cap *c = &B->f->caps[ci];
  fm_x *x;
  if (c->hi - c->lo == 1 && B->f->t[c->lo].k == 'w' && lib_reg(B->L, B->f->t[c->lo].s)) x = reg_of(B, B->f->t[c->lo].s);
  else {
    fm_x *e = parse_expr(B->f->t + c->lo, c->hi - c->lo, B->m->where);
    if (!e) { B->bad = 1; return NULL; }
    x = name_free(B, e);
  }
  if (B->bad) return NULL;
  B->capx[ci] = x; B->capdone[ci] = 1;
  return x;
}

static int zero_reg(Bx *B, const fm_x *r) {
  int fi = map_one(&B->L->fileix, r->s);
  int z = fi < 0 ? -1 : B->L->files[fi].zero;
  return z >= 0 && r->v == (u64)z;
}

static fm_x *fold(Bx *B, fm_x *e) {
  if (B->bad) return NULL;
  if (e->k == X_REG && zero_reg(B, e)) return xk(0);
  if (e->k == X_UN && e->a->k == X_K) return xk(fm_unop(e->s, e->a->v));
  if (e->k == X_BIN && e->a->k == X_K && e->b->k == X_K) {
    if ((e->s[0] == '/' || e->s[0] == '%') && e->b->v == 0) return xnew(X_UNDEF);
    u64 v; int r = fm_binop(e->s, e->a->v, e->b->v, &v);
    if (r == FM_ERR) { B->bad = 1; return NULL; }
    return xk(v);
  }
  if (e->k == X_CALL && strcmp(e->s, "load")) {
    int all = 1;
    for (int i = 0; i < e->nargs; i++) if (e->args[i]->k != X_K) all = 0;
    if (all) {
      u64 a[8] = {0}, v;
      for (int i = 0; i < e->nargs && i < 8; i++) a[i] = e->args[i]->v;
      int r = fm_call(e->s, a, e->nargs, &v);
      if (r == FM_ERR) { B->bad = 1; return NULL; }
      return r == FM_UNDEF ? xnew(X_UNDEF) : xk(v);
    }
  }
  return e;
}

static fm_x *expr(Bx *B, fm_x *e);

static fm_x *filereg(Bx *B, const char *f, fm_x *ie);

static fm_x *fix(Bx *B, fm_x *e) {
  if (B->bad) return NULL;
  if (e->k == X_REG) return fold(B, e);
  if (e->k == X_UN) { fm_x *x = xnew(X_UN); x->s = e->s; x->a = fix(B, e->a); return B->bad ? NULL : fold(B, x); }
  if (e->k == X_BIN) {
    fm_x *x = xnew(X_BIN); x->s = e->s; x->a = fix(B, e->a); if (B->bad) return NULL;
    x->b = fix(B, e->b); return B->bad ? NULL : fold(B, x);
  }
  if (e->k == X_CALL) {
    fm_x *x = xnew(X_CALL); x->s = e->s; x->nargs = e->nargs; x->args = tmalloc(sizeof *x->args * (size_t)(e->nargs + 1));
    for (int i = 0; i < e->nargs; i++) { x->args[i] = fix(B, e->args[i]); if (B->bad) return NULL; }
    return fold(B, x);
  }
  return e;
}

static fm_x *expr(Bx *B, fm_x *e) {
  if (B->bad) return NULL;
  switch (e->k) {
  case X_K: return e;
  case X_V: {
    const char *n = e->s; u64 v; int ci;
    if (has_temp(B, n)) { fm_x *x = xnew(X_TMP); x->s = n; return x; }
    if ((ci = cap_index(B, n)) >= 0) return capture(B, ci);
    if (!strcmp(n, "pc")) return xnew(X_PC);
    if (!strcmp(n, "pc.next")) return xnew(X_PCN);
    if (map_one(&B->L->scalix, n) >= 0) { fm_x *x = xnew(X_ST); x->s = n; return x; }
    if (lib_reg(B->L, n)) return reg_of(B, n);
    if (label(B, n, &v)) return xk(v);
    if (lib_let(B->L, n, &v)) return xk(v);
    err("%s: unknown name %s", B->m->where, n); B->bad = 1; return NULL;
  }
  case X_FILE: return fold(B, filereg(B, e->s, e->a));
  case X_UN: { fm_x *x = xnew(X_UN); x->s = e->s; x->a = expr(B, e->a); return B->bad ? NULL : fold(B, x); }
  case X_BIN: {
    fm_x *x = xnew(X_BIN); x->s = e->s; x->a = expr(B, e->a); if (B->bad) return NULL;
    x->b = expr(B, e->b); return B->bad ? NULL : fold(B, x);
  }
  case X_CALL: {
    if (!strcmp(e->s, "undefined")) return xnew(X_UNDEF);
    if (!strcmp(e->s, "idx")) {
      int ci = e->nargs == 1 && e->args[0]->k == X_V ? cap_index(B, e->args[0]->s) : -1;
      if (ci < 0) { err("%s: idx takes a register operand", B->m->where); B->bad = 1; return NULL; }
      fm_x *r = capture(B, ci); if (B->bad) return NULL;
      if (r->k != X_REG) { err("%s: idx(%s): not a register", B->m->where, e->args[0]->s); B->bad = 1; return NULL; }
      return xk(r->v);
    }
    if (!strcmp(e->s, "fexc")) {
      if (e->nargs != 1 || e->args[0]->k != X_CALL || fm_ieee_arity(e->args[0]->s) < 0) {
        err("%s: fexc takes one floating-point operation", B->m->where); B->bad = 1; return NULL;
      }
      fm_x *in = e->args[0];
      char nm[64]; snprintf(nm, sizeof nm, "fexc.%s", in->s);
      fm_x *x = xnew(X_CALL); x->s = I(nm); x->nargs = in->nargs; x->args = tmalloc(sizeof *x->args * (size_t)(in->nargs + 1));
      for (int i = 0; i < in->nargs; i++) { x->args[i] = expr(B, in->args[i]); if (B->bad) return NULL; }
      return fold(B, x);
    }
    fm_x *x = xnew(X_CALL); x->s = e->s; x->nargs = e->nargs; x->args = tmalloc(sizeof *x->args * (size_t)(e->nargs + 1));
    for (int i = 0; i < e->nargs; i++) { x->args[i] = expr(B, e->args[i]); if (B->bad) return NULL; }
    return fold(B, x);
  }
  }
  err("bad expression"); B->bad = 1;
  return NULL;
}

static fm_x *filereg(Bx *B, const char *f, fm_x *ie) {
  int fi = map_one(&B->L->fileix, f);
  if (fi < 0) { err("%s: %s[...]: no state file %s", B->m->where, f, f); B->bad = 1; return NULL; }
  fm_x *i = expr(B, ie); if (B->bad) return NULL;
  i = fix(B, i); if (B->bad) return NULL;
  if (i->k != X_K || i->v >= (u64)B->L->files[fi].count) {
    err("%s: %s[...]: the index must be a constant register number", B->m->where, f); B->bad = 1; return NULL;
  }
  fm_x *x = xnew(X_REG); x->s = B->L->files[fi].name; x->v = i->v; x->lo = 0; x->bits = 64; x->mode = I("zext");
  return x;
}

static fm_s *wreg(Bx *B, fm_x *r, fm_x *v) {
  if (zero_reg(B, r)) { fm_s *s = snew(S_WTMP); s->s = I(".discard"); s->a = v; return s; }
  fm_s *s = snew(S_WREG); s->s = r->s; s->i = r->v; s->lo = r->lo; s->bits = r->bits; s->mode = r->mode; s->a = v;
  return s;
}

static int stmts(Bx *B, const fm_body *in, fm_body *out) {
  for (int j = 0; j < in->n; j++) {
    fm_s *st = in->v[j];
    if (st->k == S_TRAP) bpush(out, st);
    else if (st->k == S_STORE) {
      fm_s *s = snew(S_STORE);
      fm_x *a = expr(B, st->a); if (B->bad) return 0; s->a = fix(B, a); if (B->bad) return 0;
      a = expr(B, st->b); if (B->bad) return 0; s->b = fix(B, a); if (B->bad) return 0;
      a = expr(B, st->c); if (B->bad) return 0; s->c = fix(B, a); if (B->bad) return 0;
      bpush(out, s);
    } else if (st->k == S_SETF) {
      fm_x *r = filereg(B, st->s, st->a); if (B->bad) return 0;
      fm_x *v = expr(B, st->b); if (B->bad) return 0; v = fix(B, v); if (B->bad) return 0;
      bpush(out, wreg(B, r, v));
    } else if (st->k == S_IF) {
      fm_x *c = expr(B, st->a); if (B->bad) return 0; c = fix(B, c); if (B->bad) return 0;
      if (c->k == X_K) { if (!stmts(B, c->v ? &st->th : &st->el, out)) return 0; }
      else {
        fm_s *s = snew(S_IF); s->a = c;
        if (!stmts(B, &st->th, &s->th) || !stmts(B, &st->el, &s->el)) return 0;
        bpush(out, s);
      }
    } else {     /* S_SET */
      const char *n = st->s; int ci;
      fm_x *v = expr(B, st->a); if (B->bad) return 0; v = fix(B, v); if (B->bad) return 0;
      if (!strcmp(n, "pc")) { fm_s *s = snew(S_WPC); s->a = v; bpush(out, s); }
      else if ((ci = cap_index(B, n)) >= 0) {
        fm_x *r = capture(B, ci); if (B->bad) return 0;
        if (r->k != X_REG) { err("%s: cannot write operand %s: it is not a register", B->m->where, n); B->bad = 1; return 0; }
        bpush(out, wreg(B, r, v));
      } else if (map_one(&B->L->scalix, n) >= 0) { fm_s *s = snew(S_WST); s->s = n; s->a = v; bpush(out, s); }
      else if (lib_reg(B->L, n)) { fm_x *r = reg_of(B, n); if (B->bad) return 0; bpush(out, wreg(B, r, v)); }
      else {
        if (!has_temp(B, n)) { if (B->ntemps == 256) { err("too many temporaries"); B->bad = 1; return 0; } B->temps[B->ntemps++] = n; }
        fm_s *s = snew(S_WTMP); s->s = n; s->a = v; bpush(out, s);
      }
    }
  }
  return 1;
}

static int traps(const fm_body *b) {
  for (int i = 0; i < b->n; i++)
    if (b->v[i]->k == S_TRAP || (b->v[i]->k == S_IF && (traps(&b->v[i]->th) || traps(&b->v[i]->el)))) return 1;
  return 0;
}
static fm_body ends_at_trap(fm_body b) {
  fm_body out = {0};
  for (int j = 0; j < b.n; j++) {
    fm_s *x = b.v[j];
    if (x->k == S_TRAP) { bpush(&out, x); return out; }
    if (x->k == S_IF && j + 1 < b.n) {
      fm_body one = {&b.v[j], 1};
      if (traps(&one)) {
        fm_body th = {0}, el = {0};
        for (int i = 0; i < x->th.n; i++) bpush(&th, x->th.v[i]);
        for (int i = 0; i < x->el.n; i++) bpush(&el, x->el.v[i]);
        for (int i = j + 1; i < b.n; i++) { bpush(&th, b.v[i]); bpush(&el, b.v[i]); }
        fm_s *s = snew(S_IF); s->a = x->a; s->th = ends_at_trap(th); s->el = ends_at_trap(el);
        bpush(&out, s);
        return out;
      }
    }
    bpush(&out, x);
  }
  return out;
}

typedef struct { fm_body body; Region rg; } Bound;   /* body first: fm_body_free casts back */

fm_body *fm_bind(fm_lib *L, fm_meaning *m, fm_found *f, const fm_label *labels, int nlabels) {
  Bx B; memset(&B, 0, sizeof B);
  B.L = L; B.m = m; B.f = f; B.labels = labels; B.nlabels = nlabels;
  g_err[0] = 0;
  Bound *r = xmalloc(sizeof *r);
  Region *was = g_rg; g_rg = &r->rg;
  fm_body out = {0};
  int ok = stmts(&B, &m->body, &out);
  if (ok) r->body = ends_at_trap(out);
  g_rg = was;
  if (!ok) { fm_body_free(&r->body); return NULL; }
  return &r->body;
}

fm_body *fm_parse_and_bind(fm_lib *L, const char *text, const fm_label *labels, int nlabels) {
  g_err[0] = 0;
  Bound *r = xmalloc(sizeof *r);
  Region *was = g_rg; g_rg = &r->rg;
  Line *lines = NULL; int nl = 0, cap = 0;
  int ln = 0;
  const char *p = text;
  while (*p) {
    ln++;
    const char *e = strchr(p, '\n');
    size_t len = e ? (size_t)(e - p) : strlen(p);
    char *buf = tmalloc(len + 1);
    memcpy(buf, p, len); buf[len] = 0;
    char wbuf[64]; snprintf(wbuf, sizeof wbuf, "<spec>:%d", ln);
    const char *where = I(wbuf);
    fm_tok *t = NULL;
    int nt = lex(buf, &t, where);
    if (nt < 0) { g_rg = was; fm_body_free(&r->body); return NULL; }
    if (nt > 0) {
      if (nl == cap) { cap = cap ? 2 * cap : 16; lines = trealloc(lines, sizeof *lines * (size_t)cap); }
      lines[nl].t = t; lines[nl].n = nt; lines[nl].where = where; nl++;
    }
    p = e ? e + 1 : p + len;
  }
  if (nl == 0) { err("<spec>: empty meaning"); g_rg = was; fm_body_free(&r->body); return NULL; }
  /* Append a sentinel `end` unless wrapped in `means ... end`. */
  int start = 0;
  if (lines[0].n == 1 && is_word(&lines[0].t[0], "means")) {
    start = 1;
  } else {
    if (lines[0].n > 1 && is_word(&lines[0].t[0], "means")) {
      lines[0].t++; lines[0].n--;
    }
    if (nl == cap) { cap = cap ? 2 * cap : 16; lines = trealloc(lines, sizeof *lines * (size_t)cap); }
    fm_tok *et = tmalloc(sizeof *et); et->k = 'w'; et->s = I("end");
    lines[nl].t = et; lines[nl].n = 1; lines[nl].where = I("<spec>:end"); nl++;
  }
  fm_meaning m; memset(&m, 0, sizeof m);
  m.where = I("<spec>");
  int at = start;
  if (!parse_block(lines, nl, start, m.where, &m.body, &at)) {
    g_rg = was; fm_body_free(&r->body); return NULL;
  }
  if (at + 1 < nl) {
    err("%s: unexpected trailing statement after end", lines[at + 1].where);
    g_rg = was; fm_body_free(&r->body); return NULL;
  }
  fm_found empty; memset(&empty, 0, sizeof empty);
  Bx B; memset(&B, 0, sizeof B);
  B.L = L; B.m = &m; B.f = &empty; B.labels = labels; B.nlabels = nlabels;
  fm_body out = {0};
  int ok = stmts(&B, &m.body, &out);
  if (ok) r->body = ends_at_trap(out);
  g_rg = was;
  if (!ok) { fm_body_free(&r->body); return NULL; }
  return &r->body;
}

void fm_body_free(fm_body *b) {
  if (!b) return;
  Bound *r = (Bound *)b;
  for (int i = 0; i < r->rg.n; i++) free(r->rg.p[i]);
  free(r->rg.p); free(r);
}

/* ------------------------------------------------------------------ Python notation */

static void rstr(Str *b, const char *s) {
  int sq = strchr(s, '\'') != NULL, dq = strchr(s, '"') != NULL;
  char q = sq && !dq ? '"' : '\'';
  sput(b, &q, 1);
  for (const char *p = s; *p; p++) {
    if (*p == '\\') sputs(b, "\\\\");
    else if (*p == q) { sputs(b, "\\"); sput(b, p, 1); }
    else sput(b, p, 1);
  }
  sput(b, &q, 1);
}
static void rx(Str *b, const fm_x *x) {
  switch (x->k) {
  case X_K: sprint(b, "('k', %llu)", (unsigned long long)x->v); return;
  case X_REG: sputs(b, "('reg', "); rstr(b, x->s); sprint(b, ", %llu, %d, %d, ", (unsigned long long)x->v, x->lo, x->bits);
    rstr(b, x->mode); sputs(b, ")"); return;
  case X_ST: sputs(b, "('st', "); rstr(b, x->s); sputs(b, ")"); return;
  case X_TMP: sputs(b, "('tmp', "); rstr(b, x->s); sputs(b, ")"); return;
  case X_PC: sputs(b, "('pc',)"); return;
  case X_PCN: sputs(b, "('pcn',)"); return;
  case X_UNDEF: sputs(b, "('undef',)"); return;
  case X_V: sputs(b, "('v', "); rstr(b, x->s); sputs(b, ")"); return;
  case X_FILE: sputs(b, "('file', "); rstr(b, x->s); sputs(b, ", "); rx(b, x->a); sputs(b, ")"); return;
  case X_UN: sputs(b, "('un', "); rstr(b, x->s); sputs(b, ", "); rx(b, x->a); sputs(b, ")"); return;
  case X_BIN: sputs(b, "('bin', "); rstr(b, x->s); sputs(b, ", "); rx(b, x->a); sputs(b, ", "); rx(b, x->b); sputs(b, ")"); return;
  case X_CALL: sputs(b, "('call', "); rstr(b, x->s); sputs(b, ", [");
    for (int i = 0; i < x->nargs; i++) { if (i) sputs(b, ", "); rx(b, x->args[i]); }
    sputs(b, "])"); return;
  }
  sputs(b, "?");
}
static void rbody(Str *b, const fm_body *body);
static void rs(Str *b, const fm_s *s) {
  switch (s->k) {
  case S_TRAP: sputs(b, "('trap', "); rstr(b, s->s); sputs(b, ")"); return;
  case S_STORE: sputs(b, "('store', "); rx(b, s->a); sputs(b, ", "); rx(b, s->b); sputs(b, ", "); rx(b, s->c); sputs(b, ")"); return;
  case S_WREG: sputs(b, "('wreg', "); rstr(b, s->s); sprint(b, ", %llu, %d, %d, ", (unsigned long long)s->i, s->lo, s->bits);
    rstr(b, s->mode); sputs(b, ", "); rx(b, s->a); sputs(b, ")"); return;
  case S_WST: sputs(b, "('wst', "); rstr(b, s->s); sputs(b, ", "); rx(b, s->a); sputs(b, ")"); return;
  case S_WTMP: sputs(b, "('wtmp', "); rstr(b, s->s); sputs(b, ", "); rx(b, s->a); sputs(b, ")"); return;
  case S_WPC: sputs(b, "('wpc', "); rx(b, s->a); sputs(b, ")"); return;
  case S_SET: sputs(b, "('set', "); rstr(b, s->s); sputs(b, ", "); rx(b, s->a); sputs(b, ")"); return;
  case S_SETF: sputs(b, "('setf', "); rstr(b, s->s); sputs(b, ", "); rx(b, s->a); sputs(b, ", "); rx(b, s->b); sputs(b, ")"); return;
  case S_IF: sputs(b, "('if', "); rx(b, s->a); sputs(b, ", "); rbody(b, &s->th); sputs(b, ", "); rbody(b, &s->el); sputs(b, ")"); return;
  }
  sputs(b, "?");
}
static void rbody(Str *b, const fm_body *body) {
  sputs(b, "[");
  for (int i = 0; i < body->n; i++) { if (i) sputs(b, ", "); rs(b, body->v[i]); }
  sputs(b, "]");
}
char *fm_ir_repr(const fm_body *body) { Str b = {0}; rbody(&b, body); return b.d; }
