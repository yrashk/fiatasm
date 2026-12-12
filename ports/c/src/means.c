/* means.c – L5 meanings (docs/SIMULATE.md 3): read a library's state, rules and meanings, find the
 * meaning of a statement as written, bind it to a closed IR and print that IR.
 *
 * Layer: port L5. A mirror of ports/python/fiat/meanings.py (itself a mirror of tools/fm/means.c),
 * function for function: the same IR text and the same error messages. The reader is a flat line
 * reader of its own, not the L1 parser (load.c): it reads `include`, `let`, `state`, `slice`, `rule`
 * heads and `means` blocks only.
 * Errors longjmp to L->jb (mn_fail); the concrete operations (mn_unop, mn_binop, mn_call) return a
 * status instead. Library data lives in L->perm, a request's in L->tmp. Nothing depends on hash order
 * or addresses: maps are only looked up, never iterated. */
#include "fp_internal.h"

/* ---------------------------------------------------------------- support */
void mn_printf(Buf *b, const char *f, ...) {
  va_list a, c;
  va_start(a, f); va_copy(c, a);
  int n = vsnprintf(NULL, 0, f, a);
  va_end(a);
  if (n > 0) { buf_reserve(b, (size_t)n + 1); vsnprintf(b->d + b->n, (size_t)n + 1, f, c); b->n += (size_t)n; }
  va_end(c);
}

void mn_fail(MnLib *L, const char *f, ...) {
  va_list a, c;
  L->err.n = 0; if (L->err.d) L->err.d[0] = 0;
  va_start(a, f); va_copy(c, a);
  int n = vsnprintf(NULL, 0, f, a);
  va_end(a);
  if (n > 0) { buf_reserve(&L->err, (size_t)n + 1); vsnprintf(L->err.d, (size_t)n + 1, f, c); L->err.n = (size_t)n; }
  va_end(c);
  longjmp(*L->jb, 1);
}

static char *sdup(Arena *a, const char *s, size_t n) {
  char *r = grab(a, n + 1);
  memcpy(r, s, n);
  return r;
}

static u64 shash(const char *s) {
  u64 h = 1469598103934665603u;
  for (; *s; s++) h = (h ^ (unsigned char)*s) * 1099511628211u;
  return h;
}

bool mmap_get(const MMap *m, const char *k, u64 *v) {
  if (!m->cap) return false;
  for (u64 i = shash(k) & (m->cap - 1);; i = (i + 1) & (m->cap - 1)) {
    if (!m->k[i]) return false;
    if (!strcmp(m->k[i], k)) { if (v) *v = m->v[i]; return true; }
  }
}

void mmap_put(MMap *m, const char *k, u64 v) {
  if (2 * (m->n + 1) > m->cap) {
    MMap g = {NULL, NULL, m->cap ? m->cap * 2 : 64, 0};
    g.k = xrealloc(NULL, sizeof *g.k * g.cap); memset(g.k, 0, sizeof *g.k * g.cap);
    g.v = xrealloc(NULL, sizeof *g.v * g.cap);
    for (u64 i = 0; i < m->cap; i++) if (m->k[i]) mmap_put(&g, m->k[i], m->v[i]);
    mmap_free(m); *m = g;
  }
  u64 i = shash(k) & (m->cap - 1);
  for (; m->k[i]; i = (i + 1) & (m->cap - 1))
    if (!strcmp(m->k[i], k)) { m->v[i] = v; return; }
  m->k[i] = k; m->v[i] = v; m->n++;
}

void mmap_free(MMap *m) { free(m->k); free(m->v); m->k = NULL; m->v = NULL; m->cap = m->n = 0; }

int mn_file_index(MnLib *L, const char *f) { u64 i; return mmap_get(&L->filei, f, &i) ? (int)i : -1; }
int mn_scalar_index(MnLib *L, const char *n) { u64 i; return mmap_get(&L->scali, n, &i) ? (int)i : -1; }
bool mn_known_file(MnLib *L, const char *f, u64 i) { int k = mn_file_index(L, f); return k >= 0 && i < L->files.v[k].n; }

/* ---------------------------------------------------------------- SPEC 2 tokens (means.c lex) */
typedef VEC(MTok) Toks;

static bool m_alpha(int c) { return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_'; }
static bool m_digit(int c) { return c >= '0' && c <= '9'; }
static bool m_hex(int c) { return m_digit(c) || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F'); }
static int m_hexv(int c) { return m_digit(c) ? c - '0' : (c | 32) - 'a' + 10; }
static bool m_space(int c) { return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' || c == '\v'; }

static const char *const TWO[] = {"=>", "<<", ">>", "==", "!=", "<=", ">="};
static const char ONE[] = "-+*/%&|^~!<>=()[],:$@#{}?";
static const char *const ONE_S[] = {"-", "+", "*", "/", "%", "&", "|", "^", "~", "!", "<", ">", "=", "(", ")", "[",
                                    "]", ",", ":", "$", "@", "#", "{", "}", "?"};

/* Tokens of s[0..n), the comment removed, into *out (arena a). -1 on a bad character (message in err). */
static int m_lex(Arena *a, const char *s, size_t n, const char *where, MTok **out, Buf *err) {
  Toks v = {0};
  size_t i = 0;
  while (i < n) {
    unsigned char c = (unsigned char)s[i];
    MTok t = {0, 0, NULL};
    if (c == ';') break;
    if (m_space(c)) { while (i < n && m_space((unsigned char)s[i])) i++; continue; }
    if (c == '0' && i + 2 < n && (s[i + 1] == 'x' || s[i + 1] == 'X') && (m_hex((unsigned char)s[i + 2]) || s[i + 2] == '_')) {
      size_t j = i + 2; u64 x = 0;
      for (; j < n && (m_hex((unsigned char)s[j]) || s[j] == '_'); j++) if (s[j] != '_') x = x * 16 + (u64)m_hexv((unsigned char)s[j]);
      t.k = 'n'; t.n = x; i = j;
    } else if (c == '0' && i + 2 < n && (s[i + 1] == 'b' || s[i + 1] == 'B') && (s[i + 2] == '0' || s[i + 2] == '1' || s[i + 2] == '_')) {
      size_t j = i + 2; u64 x = 0;
      for (; j < n && (s[j] == '0' || s[j] == '1' || s[j] == '_'); j++) if (s[j] != '_') x = x * 2 + (u64)(s[j] - '0');
      t.k = 'n'; t.n = x; i = j;
    } else if (m_digit(c)) {
      size_t j = i; u64 x = 0;
      for (; j < n && (m_digit((unsigned char)s[j]) || s[j] == '_'); j++) if (s[j] != '_') x = x * 10 + (u64)(s[j] - '0');
      t.k = 'n'; t.n = x; i = j;
    } else if (c == '\'' && i + 2 < n && s[i + 1] != '\n' && s[i + 2] == '\'') {
      t.k = 'n'; t.n = (unsigned char)s[i + 1]; i += 3;
    } else if (m_alpha(c) || c == '.') {
      size_t j = i;
      while (j < n && (m_alpha((unsigned char)s[j]) || m_digit((unsigned char)s[j]) || s[j] == '.')) j++;
      t.k = 'w'; t.s = sdup(a, s + i, j - i); i = j;
    } else if (c == '"' && i + 1 < n && memchr(s + i + 1, '"', n - i - 1)) {
      const char *e = memchr(s + i + 1, '"', n - i - 1);
      t.k = 's'; t.s = sdup(a, s + i + 1, (size_t)(e - (s + i + 1))); i = (size_t)(e - s) + 1;
    } else {
      int k;
      for (k = 0; k < 7; k++) if (i + 1 < n && s[i] == TWO[k][0] && s[i + 1] == TWO[k][1]) break;
      if (k < 7) { t.k = 'o'; t.s = TWO[k]; i += 2; }
      else if (c && strchr(ONE, c)) { t.k = 'o'; t.s = ONE_S[strchr(ONE, c) - ONE]; i++; }
      else {
        err->n = 0;
        if (c < 0x80) mn_printf(err, "%s: bad character '%c'", where, c);   /* Python prints latin-1 as UTF-8 */
        else mn_printf(err, "%s: bad character '%c%c'", where, 0xC0 | c >> 6, 0x80 | (c & 0x3F));
        free(v.v);
        return -1;
      }
    }
    *VEC_PUSH(v) = t;
  }
  *out = grab(a, sizeof(MTok) * (size_t)(v.n ? v.n : 1));
  if (v.n) memcpy(*out, v.v, sizeof(MTok) * (size_t)v.n);
  free(v.v);
  return (int)v.n;
}

/* Tokens joined by spaces (fm_toks_text). */
static void m_text(Buf *b, const MTok *t, int n) {
  for (int i = 0; i < n; i++) {
    if (i) buf_puts(b, " ");
    if (t[i].k == 'n') mn_printf(b, "%llu", (unsigned long long)t[i].n);
    else if (t[i].k == 's') { buf_puts(b, "\""); buf_puts(b, t[i].s); buf_puts(b, "\""); }
    else buf_puts(b, t[i].s);
  }
}

static bool isop_(const MTok *t, const char *o) { return t->k == 'o' && !strcmp(t->s, o); }
static bool isword(const MTok *t, const char *w) { return t->k == 'w' && !strcmp(t->s, w); }
static bool tok_eq(const MTok *a, const MTok *b) {
  return a->k == b->k && (a->k == 'n' ? a->n == b->n : !strcmp(a->s, b->s));
}

/* ---------------------------------------------------------------- expressions and statements */
static int m_prec(const MTok *t) {
  static const char *const ops[] = {"==", "!=", "<", "<=", ">", ">=", "|", "^", "&", "<<", ">>", "+", "-", "*", "/", "%"};
  static const int pr[] = {1, 1, 1, 1, 1, 1, 2, 3, 4, 5, 5, 6, 6, 7, 7, 7};
  if (t->k != 'o') return 0;
  for (int i = 0; i < 16; i++) if (!strcmp(t->s, ops[i])) return pr[i];
  return 0;
}

static int func_arity(const char *f) {
  static const char *const fs[] = {"sext", "zext", "ult", "ule", "lshr", "udiv", "urem", "mulh", "mulhu", "mulhsu", "load",
                                   "clz", "ctz", "cpop", "clmul", "clmulh", "clmulr", "undefined", "fexc", "idx", "fits",
                                   "decodebitmasks", "crc32", "udiv128", "urem128", "sdiv128", "srem128"};
  static const int ar[] = {2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 1, 1, 1, 2, 2, 2, 0, 1, 1, 2, 3, 4, 3, 3, 3, 3};
  for (size_t i = 0; i < sizeof fs / sizeof *fs; i++) if (!strcmp(f, fs[i])) return ar[i];
  return mn_ieee_arity(f);
}

static MX *mx(Arena *a, char k) { MX *e = grab(a, sizeof *e); e->k = k; return e; }
static MX *mx_k(Arena *a, u64 n) { MX *e = mx(a, 'k'); e->n = n; return e; }
static MX *mx_s(Arena *a, char k, const char *s) { MX *e = mx(a, k); e->s = s; return e; }
static MX *mx_reg(Arena *a, const char *f, u64 i, i64 lo, i64 bits, const char *mode) {
  MX *e = mx_s(a, 'r', f); e->n = i; e->lo = lo; e->bits = bits; e->mode = mode; return e;
}

/* The expression parser of means.c: the first error wins. */
typedef struct { Arena *a; const MTok *t; int n, p; const char *where; Buf msg; bool failed; jmp_buf jb; } Px;

static FP_NORETURN void px_fail(Px *P, const char *what) {
  if (!P->failed) {
    P->failed = true;
    mn_printf(&P->msg, "%s: %s in ", P->where, what);
    m_text(&P->msg, P->t, P->n);
  }
  longjmp(P->jb, 1);
}

static void px_expect(Px *P, const char *o) {
  if (P->p >= P->n || !isop_(&P->t[P->p], o)) {
    char w[16]; snprintf(w, sizeof w, "expected '%s'", o); px_fail(P, w);
  }
  P->p++;
}

static MX *px_ex(Px *P, int level);

static MX *px_atom(Px *P) {
  if (P->p >= P->n) px_fail(P, "expression ends early:");
  const MTok *t = &P->t[P->p++];
  if (t->k == 'n') return mx_k(P->a, t->n);
  if (isop_(t, "(")) { MX *e = px_ex(P, 1); px_expect(P, ")"); return e; }
  if (t->k == 'o' && (!strcmp(t->s, "-") || !strcmp(t->s, "~") || !strcmp(t->s, "!"))) {
    MX *e = mx_s(P->a, 'u', t->s); e->a = px_atom(P); return e;
  }
  if (isop_(t, "$")) return mx_s(P->a, 'v', "$");
  if (t->k == 'w') {
    if (P->p < P->n && isop_(&P->t[P->p], "(")) {
      P->p++;
      VEC(MX *) args = {0};
      if (P->p < P->n && !isop_(&P->t[P->p], ")")) {
        for (;;) {
          MX *x = px_ex(P, 1);
          *VEC_PUSH(args) = x;
          if (P->p < P->n && isop_(&P->t[P->p], ",")) { P->p++; continue; }
          break;
        }
      } else if (P->p >= P->n) { free(args.v); px_fail(P, "expression ends early:"); }
      px_expect(P, ")");
      if (func_arity(t->s) != args.n) {
        if (!P->failed) { P->failed = true; mn_printf(&P->msg, "%s: unknown function %s/%d", P->where, t->s, (int)args.n); }
        free(args.v);
        longjmp(P->jb, 1);
      }
      MX *e = mx_s(P->a, 'c', t->s);
      e->na = (int)args.n;
      e->args = grab(P->a, sizeof(MX *) * (size_t)(e->na + 1));
      for (int i = 0; i < e->na; i++) e->args[i] = args.v[i];
      free(args.v);
      return e;
    }
    if (!strcmp(t->s, "undefined")) return mx_s(P->a, 'c', "undefined");
    if (P->p < P->n && isop_(&P->t[P->p], "[")) {
      P->p++;
      MX *e = mx_s(P->a, 'f', t->s);
      e->a = px_ex(P, 1); px_expect(P, "]");
      return e;
    }
    return mx_s(P->a, 'v', t->s);
  }
  {
    Buf w = {0};
    mn_printf(&w, "unexpected '%s'", t->s ? t->s : "");
    if (!P->failed) { P->failed = true; mn_printf(&P->msg, "%s: %s in ", P->where, w.d); m_text(&P->msg, P->t, P->n); }
    free(w.d);
    longjmp(P->jb, 1);
  }
}

static MX *px_ex(Px *P, int level) {
  MX *a = px_atom(P);
  while (P->p < P->n && P->t[P->p].k == 'o' && m_prec(&P->t[P->p]) >= level) {
    int pl = m_prec(&P->t[P->p]);
    MX *e = mx_s(P->a, 'b', P->t[P->p].s);
    P->p++;
    e->a = a; e->b = px_ex(P, pl + 1);
    a = e;
  }
  return a;
}

/* NULL with *msg (malloc'd) on an error. Note: px_atom leaks its argument vector on a longjmp out of
 * a nested call; that is bounded by the statement and only on errors. */
static MX *parse_expr_m(Arena *a, const MTok *t, int n, const char *where, char **msg) {
  Px *P = xrealloc(NULL, sizeof *P);
  memset(P, 0, sizeof *P);
  P->a = a; P->t = t; P->n = n; P->where = where;
  MX *e = NULL;
  if (!setjmp(P->jb)) {
    e = px_ex(P, 1);
    if (P->p != P->n) px_fail(P, "trailing tokens");
    *msg = NULL;
  } else { e = NULL; *msg = P->msg.d ? P->msg.d : xstrdup(""); P->msg.d = NULL; }
  free(P->msg.d); free(P);
  return e;
}

static MX *parse_expr(MnLib *L, Arena *a, const MTok *t, int n, const char *where) {
  char *msg;
  MX *e = parse_expr_m(a, t, n, where, &msg);
  if (!e) { L->err.n = 0; buf_puts(&L->err, msg); free(msg); longjmp(*L->jb, 1); }
  return e;
}

static MS *ms(Arena *a, char k) { MS *s = grab(a, sizeof *s); s->k = k; return s; }

static MS *parse_stmt(MnLib *L, Arena *a, const MTok *t, int n, const char *where) {
  if (n && isword(&t[0], "trap")) {
    if (n != 2 || t[1].k != 's') mn_fail(L, "%s: trap \"why\"", where);
    MS *s = ms(a, 'T'); s->s = t[1].s; return s;
  }
  if (n > 2 && isword(&t[0], "store") && isop_(&t[1], "(") && isop_(&t[n - 1], ")")) {
    const MTok *u = t + 2; int m = n - 3, d = 0, start = 0, np = 0, lo[3] = {0}, hi[3] = {0};
    for (int i = 0; i <= m; i++) {
      if (i < m && u[i].k == 'o' && (!strcmp(u[i].s, "(") || !strcmp(u[i].s, "["))) d++;
      if (i < m && u[i].k == 'o' && (!strcmp(u[i].s, ")") || !strcmp(u[i].s, "]"))) d--;
      if (i == m || (isop_(&u[i], ",") && d == 0)) { if (np < 3) { lo[np] = start; hi[np] = i; } np++; start = i + 1; }
    }
    if (np != 3) mn_fail(L, "%s: store(n, address, value)", where);
    MS *s = ms(a, 'S');
    s->e = parse_expr(L, a, u + lo[0], hi[0] - lo[0], where);
    s->e2 = parse_expr(L, a, u + lo[1], hi[1] - lo[1], where);
    s->e3 = parse_expr(L, a, u + lo[2], hi[2] - lo[2], where);
    return s;
  }
  if (n >= 3 && t[0].k == 'w' && isop_(&t[1], "=")) {
    MS *s = ms(a, 's'); s->s = t[0].s; s->e = parse_expr(L, a, t + 2, n - 2, where); return s;
  }
  if (n >= 5 && t[0].k == 'w' && isop_(&t[1], "[")) {
    int j = -1;
    for (int i = 0; i < n; i++) if (isop_(&t[i], "=")) { j = i; break; }
    if (j >= 0 && isop_(&t[j - 1], "]")) {
      MS *s = ms(a, 'F'); s->s = t[0].s;
      s->e = parse_expr(L, a, t + 2, j - 3, where);
      s->e2 = parse_expr(L, a, t + j + 1, n - j - 1, where);
      return s;
    }
  }
  Buf b = {0};
  m_text(&b, t, n);
  L->err.n = 0; mn_printf(&L->err, "%s: not a meaning statement: %s", where, b.d ? b.d : "");
  free(b.d);
  longjmp(*L->jb, 1);
}

typedef struct { MTok *t; int n; const char *where; } MLine;
typedef VEC(MLine) MLines;
typedef VEC(MS *) StmtV;

static bool line_is(const MLine *l, const char *w) { return l->n == 1 && isword(&l->t[0], w); }

static MBody body_of(Arena *a, StmtV *v) {
  MBody b = {grab(a, sizeof(MS *) * (size_t)(v->n + 1)), (int)v->n};
  if (v->n) memcpy(b.v, v->v, sizeof(MS *) * (size_t)v->n);
  free(v->v); v->v = NULL; v->n = v->cap = 0;
  return b;
}

/* Statements from line i up to `else` or `end` into body; returns that line's index. */
static i64 parse_block(MnLib *L, MLines *ls, i64 i, const char *where_end, MBody *out) {
  StmtV v = {0};
  for (;;) {
    if (i >= ls->n) { free(v.v); mn_fail(L, "%s: means without end", where_end); }
    MLine *l = &ls->v[i];
    if (line_is(l, "end") || line_is(l, "else")) { *out = body_of(&L->perm, &v); return i; }
    if (isword(&l->t[0], "if")) {
      MS *s = ms(&L->perm, 'I');
      s->e = parse_expr(L, &L->perm, l->t + 1, l->n - 1, l->where);
      i = parse_block(L, ls, i + 1, where_end, &s->th);
      if (line_is(&ls->v[i], "else")) i = parse_block(L, ls, i + 1, where_end, &s->el);
      *VEC_PUSH(v) = s;
      i++;
    } else {
      MS *s = parse_stmt(L, &L->perm, l->t, l->n, l->where);
      *VEC_PUSH(v) = s;
      i++;
    }
  }
}

/* ---------------------------------------------------------------- SPEC 5 patterns */
static MPat *pattern_of(Arena *a, const MTok *t, int n, int *np) {
  MPat *p = grab(a, sizeof(MPat) * (size_t)(n + 1));
  int k = 0;
  p[k].lit = true; p[k].t = t[0]; k++;
  for (int i = 1; i < n;) {
    const MTok *x = &t[i];
    if (x->k == 'w') {
      if (i + 2 < n && isop_(&t[i + 1], ":") && t[i + 2].k == 'w') { p[k].name = x->s; p[k].cls = t[i + 2].s; k++; i += 3; continue; }
      p[k].name = x->s; k++;
    } else if (x->k == 's') { p[k].lit = true; p[k].t.k = 'w'; p[k].t.s = x->s; k++; }
    else { p[k].lit = true; p[k].t = *x; k++; }
    i++;
  }
  *np = k;
  return p;
}

static const char *head_key(Arena *a, const MTok *t) {
  if (t->k == 'n') { char b[24]; snprintf(b, sizeof b, "%llu", (unsigned long long)t->n); return sdup(a, b, strlen(b)); }
  return t->s;
}

/* ---------------------------------------------------------------- libraries */
static i64 skip_block(MLines *ls, i64 i) {
  int d = 1;
  while (d) {
    i++;
    if (i >= ls->n) return ls->n - 1;
    MLine *l = &ls->v[i];
    bool arrow = false;
    for (int j = 0; j < l->n; j++) if (isop_(&l->t[j], "=>")) arrow = true;
    if (isword(&l->t[0], "if") || (isword(&l->t[0], "rule") && !arrow)) d++;
    else if (line_is(l, "end")) d--;
  }
  return i;
}

/* os.path.normpath, as means.c spells it (malloc'd). */
static char *normpath(const char *p) {
  size_t n = strlen(p);
  const char **parts = xrealloc(NULL, sizeof *parts * (n + 1));
  size_t *lens = xrealloc(NULL, sizeof *lens * (n + 1));
  int k = 0;
  bool ab = p[0] == '/';
  for (const char *s = p; ;) {
    const char *e = strchr(s, '/');
    size_t l = e ? (size_t)(e - s) : strlen(s);
    if (!(l == 0 || (l == 1 && s[0] == '.'))) {
      if (l == 2 && s[0] == '.' && s[1] == '.') {
        if (k && !(lens[k - 1] == 2 && !memcmp(parts[k - 1], "..", 2))) k--;
        else if (!ab) { parts[k] = s; lens[k++] = l; }
      } else { parts[k] = s; lens[k++] = l; }
    }
    if (!e) break;
    s = e + 1;
  }
  Buf b = {0};
  if (ab) buf_puts(&b, "/");
  for (int i = 0; i < k; i++) { if (i) buf_puts(&b, "/"); buf_put(&b, parts[i], lens[i]); }
  if (!b.n) buf_puts(&b, ".");
  free(parts); free(lens);
  return b.d;
}

static void head_add(MnLib *L, MMap *m, const char *head, int idx) {
  u64 h;
  if (!mmap_get(m, head, &h)) { h = (u64)L->heads.n; VEC_PUSH(L->heads); mmap_put(m, head, h); }
  *VEC_PUSH(L->heads.v[h]) = idx;
}

/* The constant value of e, or false (_const). */
static bool m_const(MnLib *L, const MX *e, u64 *v) {
  u64 a, b, i;
  switch (e->k) {
  case 'k': *v = e->n; return true;
  case 'v':
    if (mmap_get(&L->regi, e->s, &i)) { *v = L->regs.v[i].v; return true; }
    return mmap_get(&L->lets, e->s, v);
  case 'u': if (!m_const(L, e->a, &a)) return false; *v = mn_unop(e->s, a); return true;
  case 'b': {
    if (!m_const(L, e->a, &a) || !m_const(L, e->b, &b)) return false;
    Buf err = {0};
    int r = mn_binop(e->s, a, b, v, &err);
    free(err.d);
    return r == 0;
  }
  default: return false;
  }
}

static const char *tok_key(const MTok *t) { return t->k == 'n' ? NULL : t->s; }   /* a dict key Python can find */

static void m_let(MnLib *L, const MTok *t, int n, const char *where) {
  char *msg; u64 v;
  if (n >= 6 && isop_(&t[2], ":") && t[3].k == 'w' && isop_(&t[4], "=")) {
    MX *e = parse_expr_m(&L->tmp, t + 5, n - 5, where, &msg);
    if (!e) { free(msg); return; }
    if (m_const(L, e, &v) && tok_key(&t[1])) {
      u64 i;
      if (!mmap_get(&L->regi, t[1].s, &i)) { i = (u64)L->regs.n; VEC_PUSH(L->regs); mmap_put(&L->regi, t[1].s, i); }
      L->regs.v[i].cls = t[3].s; L->regs.v[i].v = v;
    }
  } else if (n >= 4 && isop_(&t[2], "=")) {
    MX *e = parse_expr_m(&L->tmp, t + 3, n - 3, where, &msg);
    if (!e) { free(msg); return; }
    if (m_const(L, e, &v) && tok_key(&t[1])) mmap_put(&L->lets, t[1].s, v);
  }
}

static void m_state(MnLib *L, const MTok *t0, int n0, const char *where) {
  const MTok *t = t0 + 1; int n = n0 - 1;
  u64 i;
  if (isword(&t0[0], "slice")) {
    if (n == 10 && isop_(&t[1], "=") && isop_(&t[3], "[") && t[4].k == 'n' && isop_(&t[5], ":") && t[6].k == 'n' &&
        isop_(&t[7], "]") && isword(&t[8], "write") && t[9].k == 'w' &&
        (!strcmp(t[9].s, "zext") || !strcmp(t[9].s, "merge") || !strcmp(t[9].s, "sext")) && t[0].k == 'w' && t[2].k == 'w') {
      if (!mmap_get(&L->slicei, t[0].s, &i)) { i = (u64)L->slices.n; VEC_PUSH(L->slices); mmap_put(&L->slicei, t[0].s, i); }
      MSlice *s = &L->slices.v[i];
      s->file = t[2].s; s->lo = (i64)t[4].n; s->bits = (i64)t[6].n - (i64)t[4].n; s->mode = t[9].s;
      return;
    }
    mn_fail(L, "%s: slice CLASS = FILE[LO:HI] write zext|merge|sext", where);
  }
  if ((n == 4 || n == 6) && t[0].k == 'w' && isop_(&t[1], "[") && t[2].k == 'n' && isop_(&t[3], "]") &&
      (n == 4 || (isword(&t[4], "zero") && t[5].k == 'n'))) {
    if (!mmap_get(&L->filei, t[0].s, &i)) { i = (u64)L->files.n; VEC_PUSH(L->files); mmap_put(&L->filei, t[0].s, i); }
    MFile *f = &L->files.v[i];
    f->name = t[0].s; f->n = t[2].n; f->has_zero = n == 6; f->zero = n == 6 ? t[5].n : 0;
    return;
  }
  bool ok = n >= 3 && t[n - 1].k == 'n' && isop_(&t[n - 2], ":");
  for (int k = 0; k < n - 2 && ok; k++) ok = k % 2 == 0 ? t[k].k == 'w' : isop_(&t[k], ",");
  if (ok && (n - 2) % 2 == 1) {
    for (int k = 0; k < n - 2; k += 2) {
      if (!mmap_get(&L->scali, t[k].s, &i)) { i = (u64)L->scalars.n; VEC_PUSH(L->scalars); mmap_put(&L->scali, t[k].s, i); }
      L->scalars.v[i].name = t[k].s; L->scalars.v[i].bits = t[n - 1].n;
    }
    return;
  }
  mn_fail(L, "%s: state FILE[N] [zero K]  or  state NAME, ... : BITS", where);
}

static i64 m_means(MnLib *L, MLines *ls, i64 i, int last) {
  MLine *l = &ls->v[i];
  const char *where = l->where;
  int k = -1;
  for (int j = 0; j < l->n; j++) if (isop_(&l->t[j], "=>")) { k = j; break; }
  if (k >= 0) {
    MMeaning *m = grab(&L->perm, sizeof *m);
    m->pat = k > 1 ? pattern_of(&L->perm, l->t + 1, k - 1, &m->np) : pattern_of(&L->perm, l->t + k, 1, &m->np);
    if (k == l->n - 1) i = parse_block(L, ls, i + 1, where, &m->body);
    else {
      MS *s = parse_stmt(L, &L->perm, l->t + k + 1, l->n - k - 1, where);
      m->body.v = grab(&L->perm, sizeof(MS *)); m->body.v[0] = s; m->body.n = 1;
    }
    m->where = where;
    *VEC_PUSH(L->stand) = m;
    return i;
  }
  if (last < 0) mn_fail(L, "%s: an attached meaning must follow its rule (or write means PATTERN => ...)", where);
  MBody body;
  if (l->n == 1) i = parse_block(L, ls, i + 1, where, &body);
  else {
    MS *s = parse_stmt(L, &L->perm, l->t + 1, l->n - 1, where);
    body.v = grab(&L->perm, sizeof(MS *)); body.v[0] = s; body.n = 1;
  }
  MRule *r = &L->rules.v[last];
  if (r->meaning) mn_fail(L, "%s: rule %s already has a meaning", where, r->where);
  MMeaning *m = grab(&L->perm, sizeof *m);
  m->pat = r->pat; m->np = r->np; m->body = body; m->where = where;
  r->meaning = m;
  return i;
}

static uint8_t *read_all(const char *p, size_t *n) {
  FILE *f = fopen(p, "rb");
  if (!f) return NULL;
  uint8_t *d = NULL; size_t k; *n = 0;
  for (char blk[65536]; (k = fread(blk, 1, sizeof blk, f)) > 0; *n += k) { d = xrealloc(d, *n + k + 1); memcpy(d + *n, blk, k); }
  if (ferror(f)) { fclose(f); free(d); return NULL; }
  fclose(f);
  if (!d) d = xrealloc(NULL, 1);
  d[*n] = 0;
  return d;
}

static void m_load(MnLib *L, const char *path0) {
  char *ipm = normpath(path0);
  if (mmap_get(&L->seen, ipm, NULL)) { free(ipm); return; }
  const char *ip = sdup(&L->perm, ipm, strlen(ipm));
  free(ipm);
  mmap_put(&L->seen, ip, 1);
  size_t n;
  uint8_t *src = read_all(ip, &n);
  if (!src) mn_fail(L, "%s: cannot open", ip);
  /* universal newlines, as Python's text mode reads */
  size_t w = 0;
  for (size_t r = 0; r < n; r++) {
    if (src[r] == '\r') { src[w++] = '\n'; if (r + 1 < n && src[r + 1] == '\n') r++; }
    else src[w++] = src[r];
  }
  n = w;
  MLines ls = {0};
  size_t s = 0; long no = 1;
  for (;; no++) {
    size_t e = s;
    while (e < n && src[e] != '\n') e++;
    char wb[64];
    int wl = snprintf(wb, sizeof wb, ":%ld", no);
    char *where = grab(&L->perm, strlen(ip) + (size_t)wl + 1);
    strcpy(where, ip); strcat(where, wb);
    MTok *t; Buf err = {0};
    int k = m_lex(&L->perm, (const char *)src + s, e - s, where, &t, &err);
    if (k < 0) { free(src); free(ls.v); L->err.n = 0; buf_puts(&L->err, err.d); free(err.d); longjmp(*L->jb, 1); }
    if (k) { MLine *l = VEC_PUSH(ls); l->t = t; l->n = k; l->where = where; }
    if (e >= n) break;
    s = e + 1;
  }
  free(src);
  /* the lines live in ls until the file is read; includes recurse with their own */
  i64 i = 0; int last = -1;
  jmp_buf *outer = L->jb, jb;
  L->jb = &jb;
  if (setjmp(jb)) { free(ls.v); L->jb = outer; longjmp(*outer, 1); }
  while (i < ls.n) {
    MLine *l = &ls.v[i];
    const MTok *h = &l->t[0];
    if (isop_(h, "@")) { i++; continue; }
    bool label = l->n == 2 && isop_(&l->t[1], ":");
    int arrow = -1;
    for (int j = 0; j < l->n; j++) if (isop_(&l->t[j], "=>")) { arrow = j; break; }
    if (isword(h, "include") && l->n == 2 && l->t[1].k == 's') {
      const char *inc = l->t[1].s;
      char *full = NULL;
      if (inc[0] != '/') {
        const char *d = strrchr(ip, '/');
        if (d && d > ip) {
          full = xrealloc(NULL, (size_t)(d - ip) + strlen(inc) + 2);
          memcpy(full, ip, (size_t)(d - ip)); full[d - ip] = '/'; strcpy(full + (d - ip) + 1, inc);
        }
      }
      const char *p = full ? sdup(&L->perm, full, strlen(full)) : inc;
      free(full);
      m_load(L, p);
      last = -1;
    } else if (isword(h, "let") && l->n >= 4) {
      m_let(L, l->t, l->n, l->where); last = -1;
    } else if (h->k == 'w' && (!strcmp(h->s, "state") || !strcmp(h->s, "slice")) && !label) {
      m_state(L, l->t, l->n, l->where);
    } else if (isword(h, "means") && !label) {
      i = m_means(L, &ls, i, last); last = -1;
    } else if (isword(h, "rule")) {
      if (l->n == 1) { i = skip_block(&ls, i); last = -1; }
      else {
        int a = arrow >= 0 ? arrow : l->n;
        MRule *r = VEC_PUSH(L->rules);
        r->where = l->where; r->file = ip; r->head = head_key(&L->perm, &l->t[1]);
        r->pat = pattern_of(&L->perm, l->t + 1, a - 1, &r->np);
        last = (int)L->rules.n - 1;
        if (arrow < 0) i = skip_block(&ls, i);
      }
    } else last = -1;
    i++;
  }
  L->jb = outer;
  free(ls.v);
}

bool mn_load(MnLib *L, const char *paths) {
  jmp_buf jb;
  L->jb = &jb;
  if (setjmp(jb)) return false;
  for (const char *s = paths;;) {
    const char *e = strchr(s, ',');
    size_t l = e ? (size_t)(e - s) : strlen(s);
    m_load(L, sdup(&L->perm, s, l));
    arena_reset(&L->tmp);
    if (!e) break;
    s = e + 1;
  }
  for (i64 i = 0; i < L->rules.n; i++) head_add(L, &L->byhead, L->rules.v[i].head, (int)i);
  for (i64 i = 0; i < L->stand.n; i++) head_add(L, &L->standhead, head_key(&L->perm, &L->stand.v[i]->pat[0].t), (int)i);
  return true;
}

void mn_free(MnLib *L) {
  for (i64 i = 0; i < L->heads.n; i++) free(L->heads.v[i].v);
  free(L->heads.v); free(L->regs.v); free(L->files.v); free(L->scalars.v); free(L->slices.v); free(L->rules.v); free(L->stand.v);
  mmap_free(&L->regi); mmap_free(&L->lets); mmap_free(&L->filei); mmap_free(&L->scali); mmap_free(&L->slicei);
  mmap_free(&L->byhead); mmap_free(&L->standhead); mmap_free(&L->seen);
  arena_free(&L->perm); arena_free(&L->tmp); free(L->err.d);
}

/* ---------------------------------------------------------------- finding */
typedef struct { MnLib *L; const MPat *pat; int np; const MTok *t; int nt; MCap *caps; int nc; } Matcher;

static bool go(Matcher *M, int pi, int ti) {
  if (pi == M->np) return ti == M->nt;
  const MPat *k = &M->pat[pi];
  if (k->lit) return ti < M->nt && tok_eq(&M->t[ti], &k->t) && go(M, pi + 1, ti + 1);
  if (k->cls) {
    u64 r;
    if (ti < M->nt && M->t[ti].k == 'w' && mmap_get(&M->L->regi, M->t[ti].s, &r) && !strcmp(M->L->regs.v[r].cls, k->cls)) {
      MCap c = {k->name, ti, ti + 1};
      M->caps[M->nc++] = c;
      if (go(M, pi + 1, ti + 1)) return true;
      M->nc--;
    }
    return false;
  }
  int d = 0;
  for (int e = ti; e < M->nt; e++) {
    const MTok *x = &M->t[e];
    if (x->k == 'o' && (!strcmp(x->s, "(") || !strcmp(x->s, "["))) d++;
    if (x->k == 'o' && (!strcmp(x->s, ")") || !strcmp(x->s, "]"))) d--;
    if (d < 0 || (isop_(x, ",") && d == 0)) return false;
    if (d == 0) {
      MCap c = {k->name, ti, e + 1};
      M->caps[M->nc++] = c;
      if (go(M, pi + 1, e + 1)) return true;
      M->nc--;
    }
  }
  return false;
}

static bool m_match(MnLib *L, const MPat *pat, int np, MTok *t, int nt, MFound *f) {
  if (np > 32) return false;
  MCap caps[40];
  Matcher M = {L, pat, np, t, nt, caps, 0};
  if (!go(&M, 0, 0)) return false;
  f->t = t; f->n = nt; f->ncaps = M.nc;
  f->caps = grab(&L->tmp, sizeof(MCap) * (size_t)(M.nc + 1));
  memcpy(f->caps, caps, sizeof(MCap) * (size_t)M.nc);
  return true;
}

MMeaning *mn_find(MnLib *L, const char *stmt, bool portable, MFound *f) {
  MTok *t; Buf err = {0};
  int n = m_lex(&L->tmp, stmt, strlen(stmt), "?", &t, &err);
  free(err.d);
  if (n <= 0 || t[0].k != 'w') return NULL;
  u64 hb, hr;
  MInts *bs = mmap_get(&L->standhead, t[0].s, &hb) ? &L->heads.v[hb] : NULL;
  MInts *br = mmap_get(&L->byhead, t[0].s, &hr) ? &L->heads.v[hr] : NULL;
  if (portable) {
    for (i64 j = bs ? bs->n - 1 : -1; j >= 0; j--) {
      MMeaning *m = L->stand.v[bs->v[j]];
      if (m_match(L, m->pat, m->np, t, n, f)) return m;
    }
    for (i64 j = br ? br->n - 1 : -1; j >= 0; j--) {
      MRule *r = &L->rules.v[br->v[j]];
      if (m_match(L, r->pat, r->np, t, n, f) && r->meaning) {
        const char *b = strrchr(r->file, '/');
        b = b ? b + 1 : r->file;
        if (!strncmp(b, "lira-", 5)) return r->meaning;
      }
    }
    return NULL;
  }
  for (i64 j = br ? br->n - 1 : -1; j >= 0; j--) {
    MRule *r = &L->rules.v[br->v[j]];
    if (m_match(L, r->pat, r->np, t, n, f)) {
      if (r->meaning) return r->meaning;
      break;
    }
  }
  for (i64 j = bs ? bs->n - 1 : -1; j >= 0; j--) {
    MMeaning *m = L->stand.v[bs->v[j]];
    if (m_match(L, m->pat, m->np, t, n, f)) return m;
  }
  return NULL;
}

/* ---------------------------------------------------------------- binding */
typedef struct { MnLib *L; Arena *a; MMeaning *m; MFound *f; u64 pc; VEC(const char *) temps; MX **capx; } Binder;

static int cap_index(Binder *B, const char *n) {
  for (int i = B->f->ncaps - 1; i >= 0; i--) if (!strcmp(B->f->caps[i].name, n)) return i;
  return -1;
}

static bool label(Binder *B, const char *n, u64 *v) {
  if (!strcmp(n, "$")) { *v = B->pc; return true; }
  return false;
}

static MX *reg_of(Binder *B, const char *name) {
  u64 i, s;
  mmap_get(&B->L->regi, name, &i);
  MReg *r = &B->L->regs.v[i];
  if (mmap_get(&B->L->slicei, r->cls, &s)) {
    MSlice *sl = &B->L->slices.v[s];
    return mx_reg(B->a, sl->file, r->v, sl->lo, sl->bits, sl->mode);
  }
  if (mn_file_index(B->L, r->cls) < 0) mn_fail(B->L, "no state for register class %s (write `state %s[N]`)", r->cls, r->cls);
  return mx_reg(B->a, r->cls, r->v, 0, 64, "zext");
}

static MX *name_free(Binder *B, MX *e) {
  u64 v;
  switch (e->k) {
  case 'v':
    if (mmap_get(&B->L->regi, e->s, NULL)) return reg_of(B, e->s);
    if (label(B, e->s, &v)) return mx_k(B->a, v);
    if (mmap_get(&B->L->lets, e->s, &v)) return mx_k(B->a, v);
    mn_fail(B->L, "%s: unknown name %s in operand", B->m->where, e->s);
  case 'u': { MX *r = mx_s(B->a, 'u', e->s); r->a = name_free(B, e->a); return r; }
  case 'b': { MX *r = mx_s(B->a, 'b', e->s); r->a = name_free(B, e->a); r->b = name_free(B, e->b); return r; }
  case 'c': {
    MX *r = mx_s(B->a, 'c', e->s); r->na = e->na;
    r->args = grab(B->a, sizeof(MX *) * (size_t)(e->na + 1));
    for (int i = 0; i < e->na; i++) r->args[i] = name_free(B, e->args[i]);
    return r;
  }
  default: return e;
  }
}

static MX *capture(Binder *B, int ci) {
  if (B->capx[ci]) return B->capx[ci];
  MCap *c = &B->f->caps[ci];
  MTok *t = B->f->t;
  MX *x;
  if (c->hi - c->lo == 1 && t[c->lo].k == 'w' && mmap_get(&B->L->regi, t[c->lo].s, NULL)) x = reg_of(B, t[c->lo].s);
  else x = name_free(B, parse_expr(B->L, B->a, t + c->lo, c->hi - c->lo, B->m->where));
  return B->capx[ci] = x;
}

static bool zero_reg(Binder *B, const MX *r) {
  int f = mn_file_index(B->L, r->s);
  return f >= 0 && B->L->files.v[f].has_zero && r->n == B->L->files.v[f].zero;
}

static MX *fold(Binder *B, MX *e) {
  if (e->k == 'r' && zero_reg(B, e)) return mx_k(B->a, 0);
  if (e->k == 'u' && e->a->k == 'k') return mx_k(B->a, mn_unop(e->s, e->a->n));
  if (e->k == 'b' && e->a->k == 'k' && e->b->k == 'k') {
    if ((!strcmp(e->s, "/") || !strcmp(e->s, "%")) && e->b->n == 0) return mx(B->a, 'x');
    u64 v; B->L->err.n = 0;
    if (mn_binop(e->s, e->a->n, e->b->n, &v, &B->L->err) < 0) longjmp(*B->L->jb, 1);
    return mx_k(B->a, v);
  }
  if (e->k == 'c' && strcmp(e->s, "load")) {
    u64 a[8], v;
    for (int i = 0; i < e->na; i++) { if (e->args[i]->k != 'k') return e; if (i < 8) a[i] = e->args[i]->n; }
    if (e->na > 8) return e;
    B->L->err.n = 0;
    int r = mn_call(e->s, a, e->na, &v, &B->L->err);
    if (r < 0) longjmp(*B->L->jb, 1);
    return r ? mx(B->a, 'x') : mx_k(B->a, v);
  }
  return e;
}

static MX *fix(Binder *B, MX *e) {
  switch (e->k) {
  case 'r': return fold(B, e);
  case 'u': { MX *r = mx_s(B->a, 'u', e->s); r->a = fix(B, e->a); return fold(B, r); }
  case 'b': { MX *r = mx_s(B->a, 'b', e->s); r->a = fix(B, e->a); r->b = fix(B, e->b); return fold(B, r); }
  case 'c': {
    MX *r = mx_s(B->a, 'c', e->s); r->na = e->na;
    r->args = grab(B->a, sizeof(MX *) * (size_t)(e->na + 1));
    for (int i = 0; i < e->na; i++) r->args[i] = fix(B, e->args[i]);
    return fold(B, r);
  }
  default: return e;
  }
}

static MX *filereg(Binder *B, const char *f, MX *ie);

static MX *bexpr(Binder *B, MX *e) {
  u64 v;
  switch (e->k) {
  case 'k': return e;
  case 'v': {
    const char *n = e->s;
    for (i64 i = 0; i < B->temps.n; i++) if (!strcmp(B->temps.v[i], n)) return mx_s(B->a, 't', n);
    int ci = cap_index(B, n);
    if (ci >= 0) return capture(B, ci);
    if (!strcmp(n, "pc")) return mx(B->a, 'p');
    if (!strcmp(n, "pc.next")) return mx(B->a, 'n');
    if (mmap_get(&B->L->scali, n, NULL)) return mx_s(B->a, 's', n);
    if (mmap_get(&B->L->regi, n, NULL)) return reg_of(B, n);
    if (label(B, n, &v)) return mx_k(B->a, v);
    if (mmap_get(&B->L->lets, n, &v)) return mx_k(B->a, v);
    mn_fail(B->L, "%s: unknown name %s", B->m->where, n);
  }
  case 'f': return fold(B, filereg(B, e->s, e->a));
  case 'u': { MX *r = mx_s(B->a, 'u', e->s); r->a = bexpr(B, e->a); return fold(B, r); }
  case 'b': { MX *r = mx_s(B->a, 'b', e->s); r->a = bexpr(B, e->a); r->b = bexpr(B, e->b); return fold(B, r); }
  case 'c': {
    const char *f = e->s;
    if (!strcmp(f, "undefined")) return mx(B->a, 'x');
    if (!strcmp(f, "idx")) {
      int ci = e->na == 1 && e->args[0]->k == 'v' ? cap_index(B, e->args[0]->s) : -1;
      if (ci < 0) mn_fail(B->L, "%s: idx takes a register operand", B->m->where);
      MX *r = capture(B, ci);
      if (r->k != 'r') mn_fail(B->L, "%s: idx(%s): not a register", B->m->where, e->args[0]->s);
      return mx_k(B->a, r->n);
    }
    if (!strcmp(f, "fexc")) {
      if (e->na != 1 || e->args[0]->k != 'c' || mn_ieee_arity(e->args[0]->s) < 0)
        mn_fail(B->L, "%s: fexc takes one floating-point operation", B->m->where);
      MX *in = e->args[0];
      char *nm = grab(B->a, strlen(in->s) + 6);
      strcpy(nm, "fexc."); strcat(nm, in->s);
      MX *r = mx_s(B->a, 'c', nm); r->na = in->na;
      r->args = grab(B->a, sizeof(MX *) * (size_t)(in->na + 1));
      for (int i = 0; i < in->na; i++) r->args[i] = bexpr(B, in->args[i]);
      return fold(B, r);
    }
    MX *r = mx_s(B->a, 'c', f); r->na = e->na;
    r->args = grab(B->a, sizeof(MX *) * (size_t)(e->na + 1));
    for (int i = 0; i < e->na; i++) r->args[i] = bexpr(B, e->args[i]);
    return fold(B, r);
  }
  default: mn_fail(B->L, "bad expression");
  }
}

static MX *filereg(Binder *B, const char *f, MX *ie) {
  int fi = mn_file_index(B->L, f);
  if (fi < 0) mn_fail(B->L, "%s: %s[...]: no state file %s", B->m->where, f, f);
  MX *i = fix(B, bexpr(B, ie));
  if (i->k != 'k' || i->n >= B->L->files.v[fi].n)
    mn_fail(B->L, "%s: %s[...]: the index must be a constant register number", B->m->where, f);
  return mx_reg(B->a, f, i->n, 0, 64, "zext");
}

static MS *wreg(Binder *B, MX *r, MX *v) {
  if (zero_reg(B, r)) { MS *s = ms(B->a, 'M'); s->s = ".discard"; s->e = v; return s; }
  MS *s = ms(B->a, 'R'); s->s = r->s; s->idx = r->n; s->lo = r->lo; s->bits = r->bits; s->mode = r->mode; s->e = v;
  return s;
}

static void bstmts(Binder *B, MBody body, StmtV *out) {
  for (int k = 0; k < body.n; k++) {
    MS *st = body.v[k];
    switch (st->k) {
    case 'T': *VEC_PUSH(*out) = st; break;
    case 'S': {
      MS *s = ms(B->a, 'S');
      s->e = fix(B, bexpr(B, st->e)); s->e2 = fix(B, bexpr(B, st->e2)); s->e3 = fix(B, bexpr(B, st->e3));
      *VEC_PUSH(*out) = s;
      break;
    }
    case 'F': {
      MX *r = filereg(B, st->s, st->e);
      MX *v = fix(B, bexpr(B, st->e2));
      MS *s = wreg(B, r, v);
      *VEC_PUSH(*out) = s;
      break;
    }
    case 'I': {
      MX *c = fix(B, bexpr(B, st->e));
      if (c->k == 'k') bstmts(B, c->n ? st->th : st->el, out);
      else {
        StmtV th = {0}, el = {0};
        bstmts(B, st->th, &th);
        bstmts(B, st->el, &el);
        MS *s = ms(B->a, 'I'); s->e = c; s->th = body_of(B->a, &th); s->el = body_of(B->a, &el);
        *VEC_PUSH(*out) = s;
      }
      break;
    }
    default: {   /* 's' */
      const char *n = st->s;
      MX *v = fix(B, bexpr(B, st->e));
      int ci = cap_index(B, n);
      MS *s;
      if (!strcmp(n, "pc")) { s = ms(B->a, 'P'); s->e = v; }
      else if (ci >= 0) {
        MX *r = capture(B, ci);
        if (r->k != 'r') mn_fail(B->L, "%s: cannot write operand %s: it is not a register", B->m->where, n);
        s = wreg(B, r, v);
      } else if (mmap_get(&B->L->scali, n, NULL)) { s = ms(B->a, 'W'); s->s = n; s->e = v; }
      else if (mmap_get(&B->L->regi, n, NULL)) s = wreg(B, reg_of(B, n), v);
      else {
        bool have = false;
        for (i64 i = 0; i < B->temps.n; i++) if (!strcmp(B->temps.v[i], n)) have = true;
        if (!have) {
          if (B->temps.n == 256) mn_fail(B->L, "too many temporaries");
          *VEC_PUSH(B->temps) = n;
        }
        s = ms(B->a, 'M'); s->s = n; s->e = v;
      }
      *VEC_PUSH(*out) = s;
    }
    }
  }
}

static bool has_trap(MBody b) {
  for (int i = 0; i < b.n; i++)
    if (b.v[i]->k == 'T' || (b.v[i]->k == 'I' && (has_trap(b.v[i]->th) || has_trap(b.v[i]->el)))) return true;
  return false;
}

/* Nothing runs after a trap: statements after an `if` that traps move into both arms. */
static MBody ends_at_trap(Arena *a, MBody b) {
  StmtV out = {0};
  for (int j = 0; j < b.n; j++) {
    MS *x = b.v[j];
    if (x->k == 'T') { *VEC_PUSH(out) = x; return body_of(a, &out); }
    MBody one = {&x, 1};
    if (x->k == 'I' && j + 1 < b.n && has_trap(one)) {
      int rest = b.n - j - 1;
      MBody th = {grab(a, sizeof(MS *) * (size_t)(x->th.n + rest + 1)), x->th.n + rest};
      MBody el = {grab(a, sizeof(MS *) * (size_t)(x->el.n + rest + 1)), x->el.n + rest};
      if (x->th.n) memcpy(th.v, x->th.v, sizeof(MS *) * (size_t)x->th.n);
      memcpy(th.v + x->th.n, b.v + j + 1, sizeof(MS *) * (size_t)rest);
      if (x->el.n) memcpy(el.v, x->el.v, sizeof(MS *) * (size_t)x->el.n);
      memcpy(el.v + x->el.n, b.v + j + 1, sizeof(MS *) * (size_t)rest);
      MS *s = ms(a, 'I'); s->e = x->e;
      s->th = ends_at_trap(a, th); s->el = ends_at_trap(a, el);
      *VEC_PUSH(out) = s;
      return body_of(a, &out);
    }
    *VEC_PUSH(out) = x;
  }
  return body_of(a, &out);
}

MBody mn_bind(MnLib *L, MMeaning *m, MFound *f, u64 pc) {
  Binder B = {L, &L->tmp, m, f, pc, {0}, NULL};
  B.capx = grab(&L->tmp, sizeof(MX *) * (size_t)(f->ncaps + 1));
  jmp_buf *outer = L->jb, jb;
  L->jb = &jb;
  if (setjmp(jb)) { free(B.temps.v); L->jb = outer; longjmp(*outer, 1); }
  StmtV out = {0};
  bstmts(&B, m->body, &out);
  MBody r = ends_at_trap(&L->tmp, body_of(&L->tmp, &out));
  free(B.temps.v);
  L->jb = outer;
  return r;
}

/* ---------------------------------------------------------------- Python notation (fm_ir_repr) */
static void rstr(Buf *b, const char *v) {
  char q = strchr(v, '\'') && !strchr(v, '"') ? '"' : '\'';
  buf_put(b, &q, 1);
  for (; *v; v++) {
    if (*v == '\\') buf_puts(b, "\\\\");
    else if (*v == q) { buf_puts(b, "\\"); buf_put(b, &q, 1); }
    else buf_put(b, v, 1);
  }
  buf_put(b, &q, 1);
}

static void rx(Buf *b, const MX *x) {
  switch (x->k) {
  case 'k': mn_printf(b, "('k', %llu)", (unsigned long long)x->n); return;
  case 'r':
    buf_puts(b, "('reg', "); rstr(b, x->s);
    mn_printf(b, ", %llu, %lld, %lld, ", (unsigned long long)x->n, (long long)x->lo, (long long)x->bits);
    rstr(b, x->mode); buf_puts(b, ")"); return;
  case 's': case 't': case 'v':
    mn_printf(b, "('%s', ", x->k == 's' ? "st" : x->k == 't' ? "tmp" : "v"); rstr(b, x->s); buf_puts(b, ")"); return;
  case 'p': buf_puts(b, "('pc',)"); return;
  case 'n': buf_puts(b, "('pcn',)"); return;
  case 'x': buf_puts(b, "('undef',)"); return;
  case 'f': buf_puts(b, "('file', "); rstr(b, x->s); buf_puts(b, ", "); rx(b, x->a); buf_puts(b, ")"); return;
  case 'u': buf_puts(b, "('un', "); rstr(b, x->s); buf_puts(b, ", "); rx(b, x->a); buf_puts(b, ")"); return;
  case 'b':
    buf_puts(b, "('bin', "); rstr(b, x->s); buf_puts(b, ", "); rx(b, x->a); buf_puts(b, ", "); rx(b, x->b); buf_puts(b, ")");
    return;
  case 'c':
    buf_puts(b, "('call', "); rstr(b, x->s); buf_puts(b, ", [");
    for (int i = 0; i < x->na; i++) { if (i) buf_puts(b, ", "); rx(b, x->args[i]); }
    buf_puts(b, "])"); return;
  default: buf_puts(b, "?");
  }
}

static void rs(Buf *b, const MS *s) {
  switch (s->k) {
  case 'T': buf_puts(b, "('trap', "); rstr(b, s->s); buf_puts(b, ")"); return;
  case 'S':
    buf_puts(b, "('store', "); rx(b, s->e); buf_puts(b, ", "); rx(b, s->e2); buf_puts(b, ", "); rx(b, s->e3); buf_puts(b, ")");
    return;
  case 'R':
    buf_puts(b, "('wreg', "); rstr(b, s->s);
    mn_printf(b, ", %llu, %lld, %lld, ", (unsigned long long)s->idx, (long long)s->lo, (long long)s->bits);
    rstr(b, s->mode); buf_puts(b, ", "); rx(b, s->e); buf_puts(b, ")"); return;
  case 'W': case 'M': case 's':
    mn_printf(b, "('%s', ", s->k == 'W' ? "wst" : s->k == 'M' ? "wtmp" : "set"); rstr(b, s->s); buf_puts(b, ", ");
    rx(b, s->e); buf_puts(b, ")"); return;
  case 'P': buf_puts(b, "('wpc', "); rx(b, s->e); buf_puts(b, ")"); return;
  case 'F': buf_puts(b, "('setf', "); rstr(b, s->s); buf_puts(b, ", "); rx(b, s->e); buf_puts(b, ", "); rx(b, s->e2); buf_puts(b, ")"); return;
  case 'I': buf_puts(b, "('if', "); rx(b, s->e); buf_puts(b, ", "); mn_ir(b, s->th); buf_puts(b, ", "); mn_ir(b, s->el); buf_puts(b, ")"); return;
  default: buf_puts(b, "?");
  }
}

void mn_ir(Buf *b, MBody body) {
  buf_puts(b, "[");
  for (int i = 0; i < body.n; i++) { if (i) buf_puts(b, ", "); rs(b, body.v[i]); }
  buf_puts(b, "]");
}

/* ---------------------------------------------------------------- concrete operations (means.c) */
static i64 sg(u64 v) { return (i64)v; }

u64 mn_unop(const char *o, u64 a) {
  if (!strcmp(o, "-")) return 0 - a;
  if (!strcmp(o, "~")) return ~a;
  return a == 0;
}

/* |a| / |b| truncated, as Python's abs(x) // abs(y) with the sign fixed after. */
static u64 sdiv_(u64 a, u64 b) {
  u64 x = sg(a) < 0 ? 0 - a : a, y = sg(b) < 0 ? 0 - b : b, q = x / y;
  return (sg(a) < 0) != (sg(b) < 0) ? 0 - q : q;
}

int mn_binop(const char *o, u64 a, u64 b, u64 *r, Buf *err) {
  if (!strcmp(o, "+")) *r = a + b;
  else if (!strcmp(o, "-")) *r = a - b;
  else if (!strcmp(o, "*")) *r = a * b;
  else if (!strcmp(o, "&")) *r = a & b;
  else if (!strcmp(o, "|")) *r = a | b;
  else if (!strcmp(o, "^")) *r = a ^ b;
  else if (!strcmp(o, "/") || !strcmp(o, "%")) {
    if (!b) return 1;
    u64 q = sdiv_(a, b);
    *r = o[0] == '/' ? q : a - q * b;
  } else if (!strcmp(o, "<<")) *r = b < 64 ? a << b : 0;
  else if (!strcmp(o, ">>")) { u64 s = b < 63 ? b : 63; *r = sg(a) < 0 ? ~(~a >> s) : a >> s; }
  else if (!strcmp(o, "<")) *r = sg(a) < sg(b);
  else if (!strcmp(o, "<=")) *r = sg(a) <= sg(b);
  else if (!strcmp(o, ">")) *r = sg(a) > sg(b);
  else if (!strcmp(o, ">=")) *r = sg(a) >= sg(b);
  else if (!strcmp(o, "==")) *r = a == b;
  else if (!strcmp(o, "!=")) *r = a != b;
  else { mn_printf(err, "bad operator %s", o); return -1; }
  return 0;
}

static int bitlen(u64 x) { int n = 0; while (x) { n++; x >>= 1; } return n; }

/* The high half of the unsigned 128-bit product. */
static u64 umulh(u64 a, u64 b) {
  u64 al = a & 0xFFFFFFFFu, ah = a >> 32, bl = b & 0xFFFFFFFFu, bh = b >> 32;
  u64 ll = al * bl, lh = al * bh, hl = ah * bl, hh = ah * bh;
  u64 mid = (ll >> 32) + (lh & 0xFFFFFFFFu) + (hl & 0xFFFFFFFFu);
  return hh + (lh >> 32) + (hl >> 32) + (mid >> 32);
}

/* (hi:lo) / d and % d, d != 0: the low 64 bits of the quotient. */
static void udivmod128(u64 hi, u64 lo, u64 d, u64 *q, u64 *r) {
  u64 rem = 0, qq = 0;
  for (int i = 127; i >= 0; i--) {
    u64 bit = i >= 64 ? hi >> (i - 64) & 1 : lo >> i & 1;
    int top = (int)(rem >> 63);
    rem = rem << 1 | bit;
    qq <<= 1;
    if (top || rem >= d) { rem -= d; qq |= 1; }
  }
  *q = qq; *r = rem;
}

static int decode_bit_masks(u64 N, u64 immr, u64 imms, u64 *r, Buf *err) {
  int length;
  if (N) length = bitlen(N) + 5;
  else {
    u64 c = ~imms & 0x3F;
    if (!c) return 1;
    length = bitlen(c) - 1;
  }
  if (length < 1) return 1;
  if (length > 6) { mn_printf(err, "decodebitmasks: N %llu", (unsigned long long)N); return -1; }
  u64 levels = ((u64)1 << length) - 1, S = imms & levels, R = immr & levels;
  if (S == levels) return 1;
  int esize = 1 << length;
  u64 emask = esize >= 64 ? ~(u64)0 : ((u64)1 << esize) - 1;
  u64 welem = S + 1 >= 64 ? ~(u64)0 : ((u64)1 << (S + 1)) - 1;
  if (R) welem = ((welem >> R) | (welem << (esize - (int)R))) & emask;
  u64 o = 0;
  for (int k = 0; k < 64; k += esize) o |= welem << k;
  *r = o;
  return 0;
}

int mn_call(const char *f, const u64 *a, int n, u64 *r, Buf *err) {
  (void)n;
  if (!strcmp(f, "sext")) {
    u64 w = a[0], x = a[1];
    if (w < 1 || w > 64) { mn_printf(err, "sext width %llu", (unsigned long long)w); return -1; }
    if (w < 64) { x &= ((u64)1 << w) - 1; if (x >> (w - 1)) x -= (u64)1 << w; }
    *r = x; return 0;
  }
  if (!strcmp(f, "zext")) {
    u64 w = a[0];
    if (w > 64) { mn_printf(err, "zext width %llu", (unsigned long long)w); return -1; }
    *r = w == 64 ? a[1] : a[1] & (((u64)1 << w) - 1); return 0;
  }
  if (!strcmp(f, "ult")) { *r = a[0] < a[1]; return 0; }
  if (!strcmp(f, "ule")) { *r = a[0] <= a[1]; return 0; }
  if (!strcmp(f, "lshr")) { *r = a[1] < 64 ? a[0] >> a[1] : 0; return 0; }
  if (!strcmp(f, "udiv") || !strcmp(f, "urem")) {
    if (!a[1]) return 1;
    *r = f[1] == 'd' ? a[0] / a[1] : a[0] % a[1]; return 0;
  }
  if (!strcmp(f, "mulhu")) { *r = umulh(a[0], a[1]); return 0; }
  if (!strcmp(f, "mulh")) { *r = umulh(a[0], a[1]) - (sg(a[0]) < 0 ? a[1] : 0) - (sg(a[1]) < 0 ? a[0] : 0); return 0; }
  if (!strcmp(f, "mulhsu")) { *r = umulh(a[0], a[1]) - (sg(a[0]) < 0 ? a[1] : 0); return 0; }
  if (!strcmp(f, "udiv128") || !strcmp(f, "urem128") || !strcmp(f, "sdiv128") || !strcmp(f, "srem128")) {
    u64 hi = a[0], lo = a[1], d = a[2], q, rem;
    if (!d) return 1;
    if (f[0] == 's') {
      bool nn = sg(hi) < 0, nd = sg(d) < 0;
      if (nn) { lo = 0 - lo; hi = ~hi + (lo == 0); }
      u64 ad = nd ? 0 - d : d;
      udivmod128(hi, lo, ad, &q, &rem);
      if (nn != nd) q = 0 - q;
      if (nn) rem = 0 - rem;
      *r = f[1] == 'd' ? q : rem;
      return 0;
    }
    udivmod128(hi, lo, d, &q, &rem);
    *r = f[1] == 'd' ? q : rem;
    return 0;
  }
  if (!strcmp(f, "clz")) { *r = (u64)(64 - bitlen(a[0])); return 0; }
  if (!strcmp(f, "ctz")) { u64 x = a[0]; int k = 0; if (!x) k = 64; else while (!(x >> k & 1)) k++; *r = (u64)k; return 0; }
  if (!strcmp(f, "cpop")) { int k = 0; for (u64 x = a[0]; x; x &= x - 1) k++; *r = (u64)k; return 0; }
  if (!strcmp(f, "crc32")) {
    u64 poly = a[0], acc = a[1] & 0xFFFFFFFFu, v = a[2], nb = a[3];
    if (nb > (u64)1 << 20) { mn_printf(err, "crc32: %llu bytes", (unsigned long long)nb); return -1; }
    for (u64 k = 0; k < 8 * nb; k++) {
      acc ^= k < 64 ? v >> k & 1 : 0;
      acc = (acc >> 1) ^ (acc & 1 ? poly : 0);
    }
    *r = acc; return 0;
  }
  if (!strcmp(f, "fits")) {
    u64 w = a[0]; i64 v = sg(a[1]);
    if (w == 0) { mn_printf(err, "fits width 0"); return -1; }
    if (w >= 64) { *r = 1; return 0; }
    i64 lim = (i64)((u64)1 << (w - 1));
    *r = -lim <= v && v < lim; return 0;
  }
  if (!strcmp(f, "decodebitmasks")) return decode_bit_masks(a[0], a[1], a[2], r, err);
  if (!strcmp(f, "clmul") || !strcmp(f, "clmulh") || !strcmp(f, "clmulr")) {
    u64 lo = 0, hi = 0;
    for (int i = 0; i < 64; i++)
      if (a[1] >> i & 1) { lo ^= a[0] << i; hi ^= i ? a[0] >> (64 - i) : 0; }
    *r = !strcmp(f, "clmul") ? lo : !strcmp(f, "clmulh") ? hi : (lo >> 63 | hi << 1);
    return 0;
  }
  if (!strncmp(f, "fexc.", 5)) return mn_ieee_call(f + 5, true, a, n, r, err);
  if (mn_ieee_arity(f) >= 0) return mn_ieee_call(f, false, a, n, r, err);
  mn_printf(err, "%s", f);
  return -1;
}
