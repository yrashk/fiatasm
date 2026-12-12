/* fiatport.c – C99 engine port of Fiat; see include/fiatport.h for layer and invariants.
 * Function names follow seed/fiat0.c (lex, load, parse, match, inst, fit, apply, exec, settle,
 * load_unit) so the two can be read side by side, but all state lives in a World. Memory: P lives
 * as long as the world, S is wiped at each top-level cell (captures, items, instantiated tokens). */
#include "fiatport.h"
#include <setjmp.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int64_t i64; typedef uint64_t u64;

/* ---------------------------------------------------------------- memory */
typedef struct Chunk { struct Chunk *next; size_t cap, used; } Chunk;
typedef struct { Chunk *head; } Arena;
static void *xrealloc(void *p, size_t n) { void *r = realloc(p, n ? n : 1); if (!r) { fputs("fiat: out of memory\n", stderr); exit(2); } return r; }
static void *grab(Arena *a, size_t n) {
  n = (n + 15) & ~(size_t)15;
  if (!a->head || a->head->cap - a->head->used < n) {
    size_t c = n > (1u << 20) ? n : (1u << 20);
    Chunk *k = xrealloc(NULL, sizeof(Chunk) + 16 + c); k->cap = c; k->used = 0; k->next = a->head; a->head = k;
  }
  void *r = (char *)(a->head + 1) + 16 + a->head->used; a->head->used += n; return memset(r, 0, n);
}
static void wipe(Arena *a) {     /* keep the newest chunk */
  if (!a->head) return;
  for (Chunk *k = a->head->next; k;) { Chunk *n = k->next; free(k); k = n; }
  a->head->next = NULL; a->head->used = 0;
}
static void drop(Arena *a) { for (Chunk *k = a->head; k;) { Chunk *n = k->next; free(k); k = n; } a->head = NULL; }
typedef struct { char *d; size_t n, cap; } Buf;
static void put(Buf *b, const void *d, size_t n) {
  if (b->n + n + 1 > b->cap) { b->cap = (b->n + n + 1) * 2 + 64; b->d = xrealloc(b->d, b->cap); }
  memcpy(b->d + b->n, d, n); b->n += n; b->d[b->n] = 0;
}
static void putf(Buf *b, const char *f, ...) {
  char t[1024]; va_list a; va_start(a, f); int n = vsnprintf(t, sizeof t, f, a); va_end(a);
  put(b, t, (size_t)(n < (int)sizeof t ? n : (int)sizeof t - 1));
}
#define GROW(p, n, cap) do { if ((n) == (cap)) { (cap) = (cap) * 2 + 16; (p) = xrealloc((p), sizeof *(p) * (size_t)(cap)); } } while (0)

/* ---------------------------------------------------------------- operators: static strings, compared by pointer */
static const char *const OPS[] = {"=>", "<<", ">>", "==", "!=", "<=", ">=", "-", "+", "*", "/", "%", "&", "|", "^", "~", "!", "<", ">",
                                  "=", "(", ")", "[", "]", ",", ":", "$", "@", "#", "{", "}", "?", "\0"};
#define NOPS (int)(sizeof OPS / sizeof *OPS)
static const char *op_of(const char *s, int n) {
  for (int i = 0; i < NOPS; i++) if ((int)strlen(OPS[i]) == n && !memcmp(OPS[i], s, (size_t)n)) return OPS[i];
  if (n == 1 && !*s) return OPS[NOPS - 1];
  return NULL;
}
#define OP(s) op_of(s, (int)strlen(s))

/* ---------------------------------------------------------------- values and symbols */
enum { UNK, INT, BYTES };
typedef struct { int st; i64 k, v; const uint8_t *b; int32_t cls; } Val;      /* BYTES: v is the length */
static const Val UNKV = {UNK, 0, 0, NULL, -1};
static Val I(i64 v, i64 k) { Val r = {INT, k, v, NULL, -1}; return r; }
static Val B(const uint8_t *b, i64 n) { Val r = {BYTES, 0, n, b, -1}; return r; }
static int sameV(Val a, Val b) {
  return a.st == b.st && a.k == b.k && a.v == b.v && a.cls == b.cls && (a.st != BYTES || a.b == b.b || !memcmp(a.b, b.b, (size_t)a.v));
}
typedef struct {
  char *name; int len; u64 hash;
  Val val, old; i64 round, rround; int32_t rules, over;
  int ghost, capd; Val gval, glast; i64 ground, gflow, floor;
  const uint8_t *ubytes; i64 ulen; int has_unit;
  int loaded; uint8_t *file; i64 filen;          /* when the symbol names a file read by file() */
} Sym;
typedef struct { int32_t s; i64 i; Val v, last; i64 round; } G;

/* ---------------------------------------------------------------- captures and items */
typedef struct Cap Cap;
typedef struct { int32_t n; const Cap *caps; int hasd; i64 d; const char *path; fp_span lc; u64 lgen; } Item;  /* lc: line, cached for window lgen */
struct Cap { int32_t name; fp_span t; const Item *items; i64 ni; int has_items; const Cap *next; };

/* ---------------------------------------------------------------- context and world */
typedef struct {
  char **args; int nargs;
  char **src_overs; int nsrc, capsrc;
  int loading_overlay;
  fp_read_fn read; void *user;
  jmp_buf jb; Buf fatal;              /* longjmp(jb, 1): fatal message; 2: diagnostics */
  struct World **worlds; int nworlds, capworlds;
} Ctx;

typedef struct { fp_span t; fp_where w; } Line;
typedef struct World {
  Ctx *ctx; Arena P, S;
  u64 lgen, lgens;
  Sym *syms; int32_t nsyms, capsyms; int32_t *htab; u64 hcap;
  G *gs; i64 ngs, capgs; i64 *gh; u64 gcap;
  Line *L; i64 nL, capL;
  fp_node *nodes; int32_t nnodes, capnodes;
  fp_rule *rules; int32_t nrules, caprules;
  fp_shape *shapes; int32_t nshapes, capshapes;
  Buf out, errs; fp_where at;
  i64 round, ndecreed, flow, last_ndecreed, pos, org; int changed, moved, has_org;
  int32_t shapes_head, overshapes, scope, under;
  i64 cell, count; const char *dyn;
  int32_t k_end, k_else, k_if, k_rule, k_let, k_emit, k_fill, k_org, k_assert, k_ghost, k_next, k_include, k_with, k_use, k_as,
    k_bytes, k_known, k_has, k_last, k_fits, k_len, k_file, k_arg, k_means, k_state, k_slice;
} World;

static const char *O_ARROW, *O_BAR, *O_COLON, *O_COMMA, *O_LB, *O_RB, *O_LP, *O_RP, *O_DOLLAR, *O_EQ, *O_Q, *O_AT, *O_MINUS, *O_TILDE, *O_BANG;
static void init_ops(void) {
  O_ARROW = OP("=>"); O_BAR = OP("|"); O_COLON = OP(":"); O_COMMA = OP(","); O_LB = OP("["); O_RB = OP("]"); O_LP = OP("(");
  O_RP = OP(")"); O_DOLLAR = OP("$"); O_EQ = OP("="); O_Q = OP("?"); O_AT = OP("@"); O_MINUS = OP("-"); O_TILDE = OP("~"); O_BANG = OP("!");
}

static void die(World *w, fp_where at, const char *f, ...) {
  Buf *b = &w->ctx->fatal; b->n = 0;
  if (at.file) putf(b, "%s:%lld: ", at.file, (long long)at.line);
  char t[1024]; va_list a; va_start(a, f); int n = vsnprintf(t, sizeof t, f, a); va_end(a);
  put(b, t, (size_t)(n < (int)sizeof t ? n : (int)sizeof t - 1));
  longjmp(w->ctx->jb, 1);
}
static void err(World *w, const char *f, ...) {
  putf(&w->errs, "%s:%lld: ", w->at.file, (long long)w->at.line);
  char t[1024]; va_list a; va_start(a, f); int n = vsnprintf(t, sizeof t, f, a); va_end(a);
  put(&w->errs, t, (size_t)(n < (int)sizeof t ? n : (int)sizeof t - 1)); put(&w->errs, "\n", 1);
}

static u64 fnv(const char *s, int n) { u64 h = 14695981039346656037u; for (int i = 0; i < n; i++) h = (h ^ (unsigned char)s[i]) * 1099511628211u; return h; }
static void rehash(World *w) {
  u64 cap = w->hcap ? w->hcap * 2 : 1 << 12; int32_t *t = xrealloc(NULL, sizeof *t * cap);
  for (u64 i = 0; i < cap; i++) t[i] = -1;
  for (int32_t i = 0; i < w->nsyms; i++) { u64 j = w->syms[i].hash & (cap - 1); while (t[j] >= 0) j = (j + 1) & (cap - 1); t[j] = i; }
  free(w->htab); w->htab = t; w->hcap = cap;
}
static int32_t intern(World *w, const char *s, int n) {
  if ((u64)w->nsyms * 2 >= w->hcap) rehash(w);
  u64 h = fnv(s, n), j = h & (w->hcap - 1);
  for (; w->htab[j] >= 0; j = (j + 1) & (w->hcap - 1)) {
    Sym *y = &w->syms[w->htab[j]];
    if (y->hash == h && y->len == n && !memcmp(y->name, s, (size_t)n)) return w->htab[j];
  }
  GROW(w->syms, w->nsyms, w->capsyms);
  Sym *y = &w->syms[w->nsyms]; memset(y, 0, sizeof *y);
  y->name = grab(&w->P, (size_t)n + 1); memcpy(y->name, s, (size_t)n); y->len = n; y->hash = h;
  y->val = y->old = y->gval = y->glast = UNKV; y->rules = y->over = -1;
  w->htab[j] = w->nsyms; return w->nsyms++;
}
static int32_t sy(World *w, const char *s) { return intern(w, s, (int)strlen(s)); }
static int many(World *w, int32_t s) { Sym *y = &w->syms[s]; return y->len > 3 && !memcmp(y->name + y->len - 3, "...", 3); }
static int isid(const fp_tok *t, int32_t s) { return t->k == FP_ID && t->sym == s; }
static int isop(const fp_tok *t, const char *o) { return t->k == FP_OP && t->op == o; }

static World *world_new(Ctx *c) {
  World *w = xrealloc(NULL, sizeof *w); memset(w, 0, sizeof *w); w->ctx = c;
  GROW(c->worlds, c->nworlds, c->capworlds); c->worlds[c->nworlds++] = w;
  struct { int32_t *p; const char *s; } kw[] = {{&w->k_end, "end"}, {&w->k_else, "else"}, {&w->k_if, "if"}, {&w->k_rule, "rule"},
    {&w->k_let, "let"}, {&w->k_emit, "emit"}, {&w->k_fill, "fill"}, {&w->k_org, "org"}, {&w->k_assert, "assert"}, {&w->k_ghost, "ghost"},
    {&w->k_next, "next"}, {&w->k_include, "include"}, {&w->k_with, "with"}, {&w->k_use, "use"}, {&w->k_as, "as"}, {&w->k_bytes, "bytes"},
    {&w->k_known, "known"}, {&w->k_has, "has"}, {&w->k_last, "last"}, {&w->k_fits, "fits"}, {&w->k_len, "len"}, {&w->k_file, "file"},
    {&w->k_arg, "arg"}, {&w->k_means, "means"}, {&w->k_state, "state"}, {&w->k_slice, "slice"}};
  for (size_t i = 0; i < sizeof kw / sizeof *kw; i++) *kw[i].p = sy(w, kw[i].s);
  w->scope = sy(w, ""); w->shapes_head = w->overshapes = w->under = -1; w->dyn = "";
  return w;
}
static void world_free(World *w) {
  drop(&w->P); drop(&w->S); free(w->syms); free(w->htab); free(w->gs); free(w->gh); free(w->L);
  free(w->nodes); free(w->rules); free(w->shapes); free(w->out.d); free(w->errs.d); free(w);
}

static int sameT(const fp_tok *a, i64 n, const fp_tok *b, i64 m, const char *exclude) {
  if (n != m) return 0;
  for (i64 i = 0; i < n; i++) {
    if (a[i].k != b[i].k) return 0;
    switch (a[i].k) {
      case FP_NUM: case FP_POS: if (a[i].v != b[i].v) return 0; break;
      case FP_ID: if (a[i].sym != b[i].sym) return 0; break;
      case FP_OP: if (a[i].op != b[i].op || a[i].op == exclude) return 0; break;
      case FP_STR: if (a[i].n != b[i].n || memcmp(a[i].p, b[i].p, (size_t)a[i].n)) return 0; break;
      case FP_GRP: if (!sameT(a[i].p, a[i].n, b[i].p, b[i].n, exclude)) return 0; break;
    }
  }
  return 1;
}
static fp_span cut(fp_span t, i64 a, i64 b) { fp_span r = {t.t + a, b > a ? b - a : 0}; return r; }
static i64 findop(fp_span t, const char *o) { for (i64 i = 0; i < t.n; i++) if (isop(&t.t[i], o)) return i; return -1; }

/* ---------------------------------------------------------------- source (L0) */
static int idc(int c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '.'; }
static int hexv(int c) { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : 99; }
static fp_span lex(World *w, const uint8_t *s, const uint8_t *e, fp_where at) {
  fp_tok *o = grab(&w->P, sizeof *o * (size_t)(e - s + 1)); i64 n = 0;
  while (s < e) {
    int c = *s;
    if (c == ' ' || c == '\t' || c == '\r') { s++; continue; }
    if (c == ';') break;
    fp_tok t; memset(&t, 0, sizeof t); const uint8_t *b = s;
    if (c >= '0' && c <= '9') {
      int base = 10; const uint8_t *d = s;
      if (c == '0' && s + 2 < e && (s[1] | 32) == 'x' && (hexv(s[2]) < 16 || s[2] == '_')) base = 16, d = s + 2;
      else if (c == '0' && s + 2 < e && (s[1] | 32) == 'b' && (s[2] == '0' || s[2] == '1' || s[2] == '_')) base = 2, d = s + 2;
      u64 v = 0;
      for (; d < e && (*d == '_' || hexv(*d) < base); d++) if (*d != '_') v = v * (u64)base + (u64)hexv(*d);
      t.k = FP_NUM; t.v = (i64)v; s = d;
    } else if (idc(c)) {
      while (s < e && idc(*s)) s++;
      t.k = FP_ID; t.sym = intern(w, (const char *)b, (int)(s - b));
    } else if (c == '"') {
      for (s++; s < e && *s != '"'; s++) {}
      if (s == e) die(w, at, "bad character '\"'");
      t.k = FP_STR; t.p = b + 1; t.n = s - b - 1; s++;
    } else if (c == '\'' && s + 2 < e && s[1] != '\'' && s[2] == '\'') { t.k = FP_NUM; t.v = s[1]; s += 3; }
    else {
      const char *op = s + 1 < e ? op_of((const char *)s, 2) : NULL;
      int l = 2;
      if (!op || (op[0] != '=' && op[0] != '<' && op[0] != '>' && op[0] != '!') || strlen(op) != 2) { op = op_of((const char *)s, 1); l = 1; }
      if (!op) die(w, at, "bad character");
      t.k = FP_OP; t.op = op; s += l;
    }
    o[n++] = t;
  }
  fp_span r = {o, n}; return r;
}
static char *resolve(World *w, const char *base, const uint8_t *rel, i64 n) {
  const char *sl = base ? strrchr(base, '/') : NULL;
  size_t dl = (n > 0 && rel[0] == '/') || !sl ? 0 : (size_t)(sl - base + 1);
  char *p = grab(&w->P, dl + (size_t)n + 1); memcpy(p, base, dl); memcpy(p + dl, rel, (size_t)n); return p;
}
static void load_unit(World *w, const char *path, int32_t prefix, int depth, fp_where at);
static void addline(World *w, fp_span t, fp_where at) { GROW(w->L, w->nL, w->capL); w->L[w->nL].t = t; w->L[w->nL].w = at; w->nL++; }
static void load(World *w, const char *path, int depth) {
  i64 n = 0; uint8_t *d = w->ctx->read(w->ctx->user, path, &n);
  fp_where none = {NULL, 0};
  if (!d) die(w, none, "cannot read %s", path);
  uint8_t *keep = grab(&w->P, (size_t)n + 1); memcpy(keep, d, (size_t)n); free(d); d = keep;
  char *own = w->syms[sy(w, path)].name;
  fp_where top = {own, 1};
  if (depth > 64) die(w, top, "include cycle");
  i64 line = 0, md = 0;
  for (const uint8_t *s = d, *e = d + n; s <= e;) {
    const uint8_t *q = memchr(s, '\n', (size_t)(e - s)); if (!q) q = e;
    fp_where at = {own, ++line}; fp_span t = lex(w, s, q, at); s = q + 1;
    if (!t.n) continue;
    int32_t h = t.t[0].k == FP_ID ? t.t[0].sym : -1;
    if (md) { md += isid(&t.t[0], w->k_if) - isid(&t.t[0], w->k_end); continue; }
    if ((h == w->k_means || h == w->k_state || h == w->k_slice) && !(t.n == 2 && isop(&t.t[1], O_COLON))) {
      md = h == w->k_means && (t.n == 1 || isop(&t.t[t.n - 1], O_ARROW)); continue;
    }
    if (isop(&t.t[0], O_AT)) { if (t.n < 2 || t.t[1].k != FP_ID) die(w, at, "an annotation is @word ..."); continue; }
    if (h == w->k_include) {
      if (t.n != 2 || t.t[1].k != FP_STR) die(w, at, "include \"path\"");
      load(w, resolve(w, path, t.t[1].p, t.t[1].n), depth + 1); continue;
    }
    if (h == w->k_use && t.n >= 2 && t.t[1].k == FP_STR) {
      if (t.n != 4 || !isid(&t.t[2], w->k_as) || t.t[3].k != FP_ID) die(w, at, "use \"path\" as NAME");
      load_unit(w, resolve(w, path, t.t[1].p, t.t[1].n), t.t[3].sym, depth + 1, at); continue;
    }
    addline(w, t, at);
  }
  if (md) { fp_where end = {own, line}; die(w, end, "means without end"); }
}

/* ---------------------------------------------------------------- blocks (L1) */
typedef struct { int32_t *d; i64 n, cap; } Ids;
static int32_t add(World *w, Ids *v, fp_node n) {
  if (n.k == FP_STMT && n.t.n > 1 && isid(&n.t.t[0], w->k_ghost) && n.t.t[1].k == FP_ID && !w->syms[n.t.t[1].sym].capd) w->syms[n.t.t[1].sym].ghost = 1;
  GROW(w->nodes, w->nnodes, w->capnodes); w->nodes[w->nnodes] = n;
  GROW(v->d, v->n, v->cap); v->d[v->n++] = w->nnodes; return w->nnodes++;
}
static const int32_t *keep_ids(World *w, Ids *v) { int32_t *r = grab(&w->P, sizeof *r * (size_t)(v->n + 1)); if (v->n) memcpy(r, v->d, sizeof *r * (size_t)v->n); free(v->d); return r; }
static fp_node stmt(fp_span t, fp_where at) { fp_node n; memset(&n, 0, sizeof n); n.k = FP_STMT; n.t = t; n.w = at; n.id = -1; return n; }
static fp_pat *pattern(World *w, fp_span t, int *np, fp_where at) {
  if (!t.n || t.t[0].k != FP_ID) die(w, at, "a rule begins with a word");
  fp_pat *p = grab(&w->P, sizeof *p * (size_t)t.n); int n = 0;
  p[n].lit = 1; p[n].t = t.t[0]; p[n].cls = -1; n++;
  for (i64 i = 1; i < t.n; i++) {
    fp_tok x = t.t[i]; fp_pat q; memset(&q, 0, sizeof q); q.cls = -1;
    if (x.k == FP_ID) {
      q.t = x; q.cap = x.sym;
      if (i + 2 < t.n && isop(&t.t[i + 1], O_COLON) && t.t[i + 2].k == FP_ID) { q.cls = t.t[i + 2].sym; i += 2; }
    } else if (x.k == FP_STR) { q.lit = 1; q.t.k = FP_ID; q.t.sym = intern(w, x.p, (int)x.n); }
    else { q.lit = 1; q.t = x; }
    p[n++] = q;
  }
  *np = n; return p;
}
static void capmark(World *w, fp_pat *p, int n, int32_t mny, int on) {
  for (int i = 0; i < n; i++) if (!p[i].lit) w->syms[p[i].cap].capd = on;
  if (mny >= 0) w->syms[mny].capd = on;
}
static int at_end(World *w, i64 p) { return p < w->nL && w->L[p].t.n == 1 && isid(&w->L[p].t.t[0], w->k_end); }
static int begins_id(World *w, i64 p, int32_t s) { return p < w->nL && isid(&w->L[p].t.t[0], s); }
static int begins_op(World *w, i64 p, const char *o) { return p < w->nL && isop(&w->L[p].t.t[0], o); }
static fp_pat *label_pat(World *w, const fp_tok *x) {
  fp_pat *p = grab(&w->P, sizeof *p * 2);
  p[0].t = x[0]; p[0].cap = x[0].sym; p[0].cls = -1; p[1].lit = 1; p[1].t = x[1]; p[1].cls = -1; return p;
}
static i64 parse(World *w, Ids *out, i64 p, int inner);
static i64 parse_shape(World *w, Ids *out, i64 p, fp_where at) {
  i64 q = p + 1;
  while (q < w->nL && !begins_op(w, q, O_ARROW)) q++;
  if (q == w->nL) die(w, at, "shape has no =>");
  fp_shape s; memset(&s, 0, sizeof s); s.older = -1; s.w = at;
  s.l = grab(&w->P, sizeof *s.l * (size_t)(q - p));
  for (i64 i = p + 1; i < q; i++) {
    fp_span x = w->L[i].t; fp_where xw = w->L[i].w;
    fp_sline *l = &s.l[s.nl], *pv = s.nl ? l - 1 : NULL;
    memset(l, 0, sizeof *l); l->many = -1;
    if (x.t[0].k == FP_ID && many(w, x.t[0].sym)) {
      l->many = x.t[0].sym; l->hi = -1;
      if (x.n == 4 && x.t[1].k == FP_NUM && isop(&x.t[2], O_COMMA) && x.t[3].k == FP_NUM && x.t[1].v >= 0 && x.t[1].v <= x.t[3].v) {
        l->lo = x.t[1].v; l->hi = x.t[3].v > 1 << 24 ? 1 << 24 : x.t[3].v;
      } else if (x.n != 1) die(w, xw, "a gap is NAME... MIN, MAX");
    } else if (isop(&x.t[0], O_BANG)) {
      if (!pv || pv->many < 0 || pv->hi < 0) die(w, xw, "! follows a gap");
      fp_not *nn = grab(&w->P, sizeof *nn * (size_t)(pv->nn + 1));
      memcpy(nn + 1, pv->nots, sizeof *nn * (size_t)pv->nn); pv->nots = nn; pv->nn++;   /* newest first */
      nn->has = -1;
      if (x.n == 3 && isid(&x.t[1], w->k_has) && x.t[2].k == FP_ID) nn->has = x.t[2].sym;
      else if (x.n == 3 && x.t[1].k == FP_ID && isop(&x.t[2], O_COLON)) { nn->pat = label_pat(w, x.t + 1); nn->np = 2; }
      else nn->pat = pattern(w, cut(x, 1, x.n), &nn->np, xw);
      continue;
    } else if (x.n == 2 && x.t[0].k == FP_ID && isop(&x.t[1], O_COLON)) { l->pat = label_pat(w, x.t); l->np = 2; }
    else l->pat = pattern(w, x, &l->np, xw);
    if (pv && l->many >= 0 && pv->many >= 0) die(w, xw, "two open runs in a row");
    s.nl++;
  }
  if (!s.nl || s.l[0].many >= 0 || s.l[s.nl - 1].many >= 0) die(w, at, "a shape begins and ends with a statement");
  fp_span g = w->L[q].t;
  if (g.n > 1) { if (!isid(&g.t[1], w->k_if)) die(w, at, "expected => or => if E"); s.guard = cut(g, 2, g.n); }
  for (int i = 0; i < s.nl; i++) capmark(w, s.l[i].pat, s.l[i].np, s.l[i].many, 1);
  Ids body = {0}; p = parse(w, &body, q + 1, 1);
  if (!at_end(w, p)) die(w, at, "block has no end");
  for (int i = 0; i < s.nl; i++) capmark(w, s.l[i].pat, s.l[i].np, s.l[i].many, 0);
  s.nbody = body.n; s.body = keep_ids(w, &body);
  GROW(w->shapes, w->nshapes, w->capshapes); w->shapes[w->nshapes] = s;
  fp_node n = stmt((fp_span){0, 0}, at); n.k = FP_SHAPE; n.id = w->nshapes++; add(w, out, n);
  return p + 1;
}
static i64 parse(World *w, Ids *out, i64 p, int inner) {
  while (p < w->nL) {
    fp_span t = w->L[p].t; fp_where at = w->L[p].w; const fp_tok *h = &t.t[0];
    if (inner && (isid(h, w->k_end) || isid(h, w->k_else) || isop(h, O_BAR))) return p;
    if (!inner && !w->ctx->loading_overlay && isid(h, w->k_with)) {
      if (t.n != 2 || t.t[1].k != FP_STR) die(w, at, "with \"path\"");
      Ctx *c = w->ctx; GROW(c->src_overs, c->nsrc, c->capsrc);
      char *r = resolve(w, at.file, t.t[1].p, t.t[1].n); c->src_overs[c->nsrc++] = strcpy(xrealloc(NULL, strlen(r) + 1), r);
      p++; continue;
    }
    if (isid(h, w->k_if)) {
      Ids a = {0}, b = {0};
      p = parse(w, &a, p + 1, 1);
      if (begins_id(w, p, w->k_else)) p = parse(w, &b, p + 1, 1);
      if (!at_end(w, p)) die(w, at, "block has no end");
      p++;
      fp_node n = stmt(cut(t, 1, t.n), at); n.k = FP_IF; n.na = a.n; n.a = keep_ids(w, &a); n.nb = b.n; n.b = keep_ids(w, &b);
      add(w, out, n);
    } else if (isid(h, w->k_rule)) {
      if (t.n == 1) { p = parse_shape(w, out, p, at); continue; }
      i64 a = findop(t, O_ARROW);
      fp_rule r; memset(&r, 0, sizeof r); r.older = -1; r.w = at;
      fp_arm *arms = NULL; int narms = 0, caparms = 0;
      if (a >= 0) {
        r.pat = pattern(w, cut(t, 1, a), &r.np, at); capmark(w, r.pat, r.np, -1, 1);
        Ids body = {0}; add(w, &body, stmt(cut(t, a + 1, t.n), at));
        GROW(arms, narms, caparms); memset(&arms[narms], 0, sizeof *arms); arms[narms].nbody = body.n; arms[narms].body = keep_ids(w, &body); narms++;
        p++;
      } else {
        r.pat = pattern(w, cut(t, 1, t.n), &r.np, at); p++; capmark(w, r.pat, r.np, -1, 1);
        if (!begins_op(w, p, O_BAR)) {
          Ids body = {0}; p = parse(w, &body, p, 1);
          GROW(arms, narms, caparms); memset(&arms[narms], 0, sizeof *arms); arms[narms].nbody = body.n; arms[narms].body = keep_ids(w, &body); narms++;
        } else while (begins_op(w, p, O_BAR)) {
          fp_span x = w->L[p].t; fp_where xw = w->L[p].w; i64 b = findop(x, O_ARROW); Ids body = {0}; fp_span guard;
          if (b >= 0) { guard = cut(x, 1, b); add(w, &body, stmt(cut(x, b + 1, x.n), xw)); p++; }
          else { guard = cut(x, 1, x.n); p = parse(w, &body, p + 1, 1); }
          GROW(arms, narms, caparms); arms[narms].guard = guard; arms[narms].nbody = body.n; arms[narms].body = keep_ids(w, &body); narms++;
        }
        if (!at_end(w, p)) die(w, at, "block has no end");
        p++;
      }
      capmark(w, r.pat, r.np, -1, 0);
      r.arm = grab(&w->P, sizeof *r.arm * (size_t)(narms + 1)); if (narms) memcpy(r.arm, arms, sizeof *arms * (size_t)narms); r.na = narms; free(arms);
      GROW(w->rules, w->nrules, w->caprules); w->rules[w->nrules] = r;
      fp_node n = stmt((fp_span){0, 0}, at); n.k = FP_RULE; n.id = w->nrules++; add(w, out, n);
    } else if (isid(h, w->k_end) || isid(h, w->k_else)) die(w, at, isid(h, w->k_end) ? "stray end" : "stray else");
    else { add(w, out, stmt(t, at)); p++; }
  }
  return p;
}

/* ---------------------------------------------------------------- the world */
static const char *sub(World *w, const char *p, i64 n) {
  char b[4096]; int l = snprintf(b, sizeof b, "%s.%lld", p, (long long)n);
  if (l >= (int)sizeof b) die(w, w->at, "rules nest too deep");
  char *r = grab(&w->S, (size_t)l + 1); memcpy(r, b, (size_t)l + 1); return r;
}
static void decree(World *w, int32_t s, i64 v, i64 k, int32_t cls) {
  Val n = {INT, k, v, NULL, cls}; Sym *y = &w->syms[s];
  if (y->round == w->round) { err(w, "%s decreed twice", y->name); y->val = n; return; }
  y->old = y->round == w->round - 1 ? y->val : UNKV; y->val = n; y->round = w->round; w->ndecreed++;
}
static G *cellof(World *w, int32_t s, i64 i) {
  if ((u64)w->ngs * 2 >= w->gcap) {
    u64 cap = w->gcap ? w->gcap * 2 : 1 << 10; i64 *t = xrealloc(NULL, sizeof *t * cap);
    for (u64 j = 0; j < cap; j++) t[j] = -1;
    for (i64 k = 0; k < w->ngs; k++) { u64 j = ((u64)w->gs[k].s * 1099511628211u ^ (u64)w->gs[k].i * 14029467366897019727u) & (cap - 1); while (t[j] >= 0) j = (j + 1) & (cap - 1); t[j] = k; }
    free(w->gh); w->gh = t; w->gcap = cap;
  }
  u64 j = ((u64)s * 1099511628211u ^ (u64)i * 14029467366897019727u) & (w->gcap - 1);
  for (; w->gh[j] >= 0; j = (j + 1) & (w->gcap - 1)) if (w->gs[w->gh[j]].s == s && w->gs[w->gh[j]].i == i) return &w->gs[w->gh[j]];
  GROW(w->gs, w->ngs, w->capgs);
  G *g = &w->gs[w->ngs]; g->s = s; g->i = i; g->v = g->last = UNKV; g->round = 0;
  w->gh[j] = w->ngs++; return g;
}
static Val greg(World *w, int32_t s) { Sym *y = &w->syms[s]; return y->ground == w->round && y->gflow == w->flow ? y->gval : UNKV; }
static Val gmem(World *w, int32_t s, i64 i) { G *g = cellof(w, s, i); return g->round == w->round ? g->v : UNKV; }
static Val name(World *w, int32_t s) { Sym *y = &w->syms[s]; return y->ghost ? greg(w, s) : y->round && y->round >= w->round - 1 ? y->val : UNKV; }

/* ---------------------------------------------------------------- expressions */
typedef struct { fp_span t; i64 p; } Ex;
static Val eval(World *w, fp_span t);
static Val expr(World *w, Ex *x, int lv);
static int prec(const fp_tok *t) {
  if (t->k != FP_OP) return 0;
  const char *s = t->op; int two = s[0] && s[1];
  switch (s[0]) {
    case '=': return two && s[1] == '=';
    case '!': return two;
    case '<': case '>': return two && s[1] != '=' ? 5 : 1;
    case '|': return 2; case '^': return 3; case '&': return 4; case '+': case '-': return 6; case '*': case '/': case '%': return 7;
  }
  return 0;
}
static int peek(Ex *x, const char *o) { return x->p < x->t.n && isop(&x->t.t[x->p], o); }
static void close_(World *w, Ex *x, const char *o) { if (!peek(x, o)) err(w, "missing %s", o); x->p++; }
static Val nocls(Val a) { a.cls = -1; return a; }
static Val atom(World *w, Ex *x) {
  if (x->p >= x->t.n) { err(w, "expression ends early"); return UNKV; }
  fp_tok t = x->t.t[x->p++]; Val a, b = UNKV;
  switch (t.k) {
    case FP_NUM: return I(t.v, 0);
    case FP_STR: return B(t.p, t.n);
    case FP_POS: return I(t.v, 1);
    case FP_GRP: { fp_span g = {t.p, t.n}; return eval(w, g); }
    case FP_OP:
      if (t.op == O_LP) { a = expr(w, x, 1); close_(w, x, O_RP); return a; }
      if (t.op == O_MINUS || t.op == O_TILDE || t.op == O_BANG) {
        a = atom(w, x); if (a.st != INT) return UNKV;
        return I(t.op == O_MINUS ? (i64)(0 - (u64)a.v) : t.op == O_TILDE ? ~a.v : !a.v, 0);
      }
      err(w, "unexpected %s", t.op); return UNKV;
  }
  int32_t s = t.sym;
  if ((s == w->k_known || s == w->k_last) && peek(x, O_LP)) {
    int known = s == w->k_known; Val zero = known ? I(0, 0) : UNKV;
    x->p++; fp_tok nm = x->p < x->t.n ? x->t.t[x->p] : t; x->p++;
    if (nm.k != FP_ID || !w->syms[nm.sym].ghost) { while (x->p < x->t.n && !peek(x, O_RP)) x->p++; x->p++; return zero; }
    if (peek(x, O_LB)) {
      x->p++; Val i = expr(w, x, 1); x->p += 2; if (i.st != INT) return zero;
      a = known ? gmem(w, nm.sym, i.v) : cellof(w, nm.sym, i.v)->last;
    } else { x->p++; a = known ? greg(w, nm.sym) : w->syms[nm.sym].glast; }
    if (known) return I(a.st != UNK, 0);
    return nocls(a);
  }
  if (s == w->k_bytes && peek(x, O_LP)) {
    x->p++; fp_tok nm = x->p < x->t.n ? x->t.t[x->p] : t; x->p++; close_(w, x, O_RP);
    if (nm.k != FP_ID || !w->syms[nm.sym].has_unit) return UNKV;
    return B(w->syms[nm.sym].ubytes, w->syms[nm.sym].ulen);
  }
  if ((s == w->k_fits || s == w->k_len || s == w->k_file || s == w->k_arg) && peek(x, O_LP)) {
    x->p++; a = expr(w, x, 1); if (peek(x, O_COMMA)) { x->p++; b = expr(w, x, 1); }
    close_(w, x, O_RP);
    if (s == w->k_fits) {
      if (a.st != INT || b.st != INT) return UNKV;
      i64 n = a.v, v = b.v; return I(n >= 64 || (n > 0 && v >= -((i64)1 << (n - 1)) && v < (i64)1 << (n - 1)), 0);
    }
    if (s == w->k_len) return a.st == BYTES ? I(a.v, 0) : UNKV;
    if (s == w->k_arg) {
      if (a.st != INT) return UNKV;
      const char *r = a.v >= 0 && a.v < w->ctx->nargs ? w->ctx->args[a.v] : ""; return B((const uint8_t *)r, (i64)strlen(r));
    }
    if (a.st != BYTES) return UNKV;
    int32_t f = intern(w, (const char *)a.b, (int)a.v); Sym *y = &w->syms[f];
    if (!y->loaded) {
      i64 n = 0; uint8_t *d = w->ctx->read(w->ctx->user, y->name, &n);
      y = &w->syms[f]; y->loaded = 1;
      if (d) { y->file = grab(&w->P, (size_t)n + 1); memcpy(y->file, d, (size_t)n); y->filen = n; free(d); }
    }
    if (!y->file) { err(w, "cannot read %s", y->name); return UNKV; }
    return B(y->file, y->filen);
  }
  if (w->syms[s].ghost && peek(x, O_LB)) { x->p++; Val i = expr(w, x, 1); x->p++; a = i.st == INT ? gmem(w, s, i.v) : UNKV; }
  else a = name(w, s);
  return nocls(a);
}
static Val binary(World *w, const char *op, int pr, Val a, Val b) {
  if (a.st != INT || b.st != INT) return UNKV;
  i64 x = a.v, y = b.v; char c = op[0]; int two = op[0] && op[1];
  if (c == '+' && a.k + b.k <= 1) return I((i64)((u64)x + (u64)y), a.k + b.k);
  if (c == '-' && a.k >= b.k) return I((i64)((u64)x - (u64)y), a.k - b.k);
  switch (pr) {
    case 1: return I(c == '=' ? x == y : c == '!' ? x != y : c == '<' ? (two ? x <= y : x < y) : (two ? x >= y : x > y), 0);
    case 2: return I(x | y, 0);
    case 3: return I(x ^ y, 0);
    case 4: return I(x & y, 0);
    case 5: if (y < 0 || y > 63) { err(w, "shift out of range"); return UNKV; } return I(c == '<' ? (i64)((u64)x << y) : x >> y, 0);
    case 6: return I(c == '+' ? (i64)((u64)x + (u64)y) : (i64)((u64)x - (u64)y), 0);
  }
  if (c == '*') return I((i64)((u64)x * (u64)y), 0);
  if (!y) { err(w, "division by zero"); return UNKV; }
  if (y == -1) return I(c == '/' ? (i64)(0 - (u64)x) : 0, 0);
  return I(c == '/' ? x / y : x % y, 0);
}
static Val expr(World *w, Ex *x, int lv) {
  Val a = atom(w, x);
  while (x->p < x->t.n) {
    const fp_tok *t = &x->t.t[x->p]; int p = prec(t); if (!p || p < lv) break;
    x->p++; Val b = expr(w, x, p + 1); a = binary(w, t->op, p, a, b);
  }
  return a;
}
static Val eval(World *w, fp_span t) { Ex x = {t, 0}; Val v = expr(w, &x, 1); if (x.p != t.n) err(w, "trailing tokens"); return v; }
/* one comma-separated item; *i moves past it */
static fp_span item(fp_span t, i64 *i) {
  i64 a = *i, d = 0;
  for (; *i < t.n; ++*i) {
    const fp_tok *x = &t.t[*i]; if (x->k != FP_OP) continue;
    if (x->op == O_LP || x->op == O_LB) d++;
    else if (x->op == O_RP || x->op == O_RB) d--;
    else if (x->op == O_COMMA && !d) break;
  }
  fp_span r = cut(t, a, *i); ++*i; return r;
}

/* ---------------------------------------------------------------- patterns */
static const Cap *lookup(const Cap *c, int32_t s) { for (; c; c = c->next) if (c->name == s) return c; return NULL; }
static const Cap *bind(World *w, const Cap *c, int32_t s, fp_span t) { Cap *x = grab(&w->S, sizeof *x); x->name = s; x->t = t; x->next = c; return x; }
static const Cap *hold(World *w, const Cap *c, int32_t s, const Item *it, i64 n) {
  Cap *x = grab(&w->S, sizeof *x); x->name = s; x->items = it; x->ni = n; x->has_items = 1; x->next = c; return x;
}
static int match(World *w, const fp_pat *p, int np, const fp_tok *t, i64 nt, const Cap **caps) {
  if (!np) return !nt;
  if (!nt) return 0;
  if (p->lit) return sameT(t, 1, &p->t, 1, NULL) && match(w, p + 1, np - 1, t + 1, nt - 1, caps);
  const Cap *was = *caps;
  if (p->cls >= 0) {
    if (t->k != FP_ID) return 0;
    Val v = name(w, t->sym); if (v.st == UNK || v.cls != p->cls) return 0;
    *caps = bind(w, was, p->cap, (fp_span){t, 1});
    if (match(w, p + 1, np - 1, t + 1, nt - 1, caps)) return 1;
    *caps = was; return 0;
  }
  for (i64 e = 0, d = 0; e < nt;) {
    const fp_tok *x = &t[e];
    if (x->k == FP_OP) {
      if (x->op == O_LP || x->op == O_LB) d++;
      else if (x->op == O_RP || x->op == O_RB) { if (!d--) return 0; }
      else if (x->op == O_COMMA && !d) return 0;
    }
    e++;
    if (!d) { *caps = bind(w, was, p->cap, (fp_span){t, e}); if (match(w, p + 1, np - 1, t + e, nt - e, caps)) return 1; *caps = was; }
  }
  return 0;
}
static int edge(const fp_tok *t) { return t->k == FP_OP && (t->op == O_COMMA || t->op == O_LB || t->op == O_RB); }
/* a statement with its captures, $ and .locals put in */
static fp_span inst(World *w, fp_span t, const Cap *caps, int hasd, i64 d, const char *path) {
  fp_tok *o = grab(&w->S, sizeof *o * (size_t)(t.n + 1)); i64 extra = 0;
  for (i64 i = 0; i < t.n; i++) {
    fp_tok x = t.t[i]; const Cap *c;
    if (x.k == FP_ID && !many(w, x.sym) && (c = lookup(caps, x.sym)) && !c->has_items) {
      if (c->t.n == 1) x = c->t.t[0];
      else { memset(&x, 0, sizeof x); x.k = FP_GRP; x.n = c->t.n; x.p = c->t.t; extra += x.n; }
    } else if (x.k == FP_OP && x.op == O_DOLLAR && hasd) { memset(&x, 0, sizeof x); x.k = FP_POS; x.v = d; }
    else if (x.k == FP_ID && w->syms[x.sym].name[0] == '.') {
      Buf b = {0};
      if (*path) { putf(&b, "~%lld%s", (long long)w->cell, path); put(&b, w->syms[x.sym].name, (size_t)w->syms[x.sym].len); }
      else { put(&b, w->syms[w->scope].name, (size_t)w->syms[w->scope].len); put(&b, w->syms[x.sym].name, (size_t)w->syms[x.sym].len); }
      x.sym = intern(w, b.d, (int)b.n); x.local = 1; free(b.d);
    }
    o[i] = x;
  }
  if (!extra) return (fp_span){o, t.n};
  fp_tok *r = grab(&w->S, sizeof *r * (size_t)(t.n + extra)); i64 n = 0;
  for (i64 i = 0; i < t.n; i++) {
    if (o[i].k == FP_GRP && (i < 2 || edge(&o[i - 1])) && (i + 1 == t.n || edge(&o[i + 1]))) { const fp_tok *g = o[i].p; for (i64 j = 0; j < o[i].n; j++) r[n++] = g[j]; }
    else r[n++] = o[i];
  }
  return (fp_span){r, n};
}

/* ---------------------------------------------------------------- execution */
typedef struct { int32_t s; const Cap *caps; i64 used; } Win;
static void run(World *w, Item *it, i64 n, int depth);
static void exec(World *w, int32_t node, const Cap *caps, i64 d, const char *path, int depth);
static void seq(World *w, const int32_t *v, i64 nv, const Cap *caps, i64 d, const char *path, int depth) {
  Item *it = grab(&w->S, sizeof *it * (size_t)(nv + 1));
  for (i64 i = 0; i < nv; i++) { it[i].n = v[i]; it[i].caps = caps; it[i].hasd = 1; it[i].d = d; it[i].path = path; }
  run(w, it, nv, depth);
}
static fp_span line_(World *w, const Item *i) {
  fp_node *n = &w->nodes[i->n]; if (n->k != FP_STMT) return (fp_span){NULL, -1};
  if (!w->lgen) return inst(w, n->t, i->caps, i->hasd, i->d, i->path);
  Item *m = (Item *)i;                          /* items live in writable arenas; only the cache changes */
  if (m->lgen != w->lgen) { m->lc = inst(w, n->t, i->caps, i->hasd, i->d, i->path); m->lgen = w->lgen; }
  return m->lc;
}
static int hit(World *w, const fp_sline *l, fp_span t, const Cap **c) { return t.n > 0 && match(w, l->pat, l->np, t.t, t.n, c); }
static int agree(const Cap *caps, const Cap *m, const char *exclude) {
  for (; m; m = m->next) { const Cap *h = lookup(caps, m->name); if (h && (h->has_items || !sameT(h->t.t, h->t.n, m->t.t, m->t.n, exclude))) return 0; }
  return 1;
}
static int mentions(World *w, fp_span t, fp_span x) {
  for (i64 i = 0; i < t.n; i++) {
    if (t.t[i].k == FP_GRP && mentions(w, (fp_span){t.t[i].p, t.t[i].n}, x)) return 1;
    if (i + x.n <= t.n && sameT(t.t + i, x.n, x.t, x.n, NULL)) return 1;
    if (x.n == 1 && t.t[i].k == FP_ID && x.t[0].k == FP_ID) {   /* two spellings of one register */
      Val a = name(w, t.t[i].sym), b = name(w, x.t[0].sym);
      if (a.st == INT && b.st == INT && a.cls >= 0 && a.cls == b.cls && a.v == b.v) return 1;
    }
  }
  return 0;
}
static int allowed(World *w, int32_t si, const Cap *caps) {
  fp_shape *s = &w->shapes[si];
  for (int k = 0; k < s->nl; k++) {
    const Cap *r = s->l[k].nn ? lookup(caps, s->l[k].many) : NULL; if (!r) continue;
    for (i64 e = 0; e < r->ni; e++) {
      fp_span t = line_(w, &r->items[e]);
      for (int q = 0; q < s->l[k].nn; q++) {
        const fp_not *z = &s->l[k].nots[q];
        if (z->has >= 0) { const Cap *c = lookup(caps, z->has); if (c && !c->has_items && mentions(w, t, c->t)) return 0; }
        else { const Cap *m = NULL; if (t.n > 0 && match(w, z->pat, z->np, t.t, t.n, &m) && agree(caps, m, NULL)) return 0; }
      }
    }
  }
  if (!s->guard.n) return 1;
  Val v = eval(w, inst(w, s->guard, caps, 1, w->pos, ""));   /* a fact: unknown counts as false */
  return v.st == INT && v.v;
}
static int fit(World *w, int32_t si, int k, const Item *it, i64 n, i64 i, const Cap *caps, Win *win) {
  fp_shape *s = &w->shapes[si];
  if (k == s->nl) { if (!allowed(w, si, caps)) return 0; win->s = si; win->caps = caps; win->used = i; return 1; }
  const fp_sline *l = &s->l[k]; const Cap *m = NULL;
  if (l->many < 0) {
    if (i >= n || !hit(w, l, line_(w, &it[i]), &m) || !agree(caps, m, O_DOLLAR)) return 0;
    for (; m; m = m->next) if (!lookup(caps, m->name)) caps = bind(w, caps, m->name, m->t);
    return fit(w, si, k + 1, it, n, i + 1, caps, win);
  }
  if (l->hi >= 0) {                            /* a gap: MIN to MAX plain statements, shortest first */
    for (i64 j = i; j < n && j <= i + l->hi; j++) {
      if (j > i && w->nodes[it[j - 1].n].k != FP_STMT) return 0;
      if (j - i >= l->lo && fit(w, si, k + 1, it, n, j, hold(w, caps, l->many, &it[i], j - i), win)) return 1;
    }
    return 0;
  }
  for (i64 j = i, d = 0; j < n; j++) {        /* a block: nested openers need their own closers */
    fp_span t = line_(w, &it[j]);
    if (hit(w, &s->l[k + 1], t, &m)) { if (d) d--; else if (fit(w, si, k + 1, it, n, j, hold(w, caps, l->many, &it[i], j - i), win)) return 1; }
    else if (hit(w, &s->l[0], t, &m)) d++;
  }
  return 0;
}
static int window(World *w, const Item *it, i64 n, Win *win) {
  int32_t s = w->overshapes >= 0 ? w->overshapes : w->shapes_head;
  if (s < 0) return 0;
  w->lgen = ++w->lgens;                         /* nothing runs inside a window, so lines can be cached */
  fp_span t0 = line_(w, it); int r = 0;
  if (t0.n > 0)
    for (; s >= 0; s = w->shapes[s].older) {
      const fp_sline *l0 = &w->shapes[s].l[0];   /* a shape whose first word is not there cannot fit */
      if (l0->many < 0 && l0->np && l0->pat[0].lit && !sameT(t0.t, 1, &l0->pat[0].t, 1, NULL)) continue;
      if (fit(w, s, 0, it, n, 0, NULL, win)) { r = 1; break; }
    }
  w->lgen = 0;
  return r;
}
static void apply_shape(World *w, Win *win, int depth) {
  if (depth > 256) die(w, w->at, "rules nest too deep");
  const char *was = w->dyn, *me = sub(w, w->dyn, w->count++); i64 save = w->count;
  w->count = 0; w->dyn = me;
  seq(w, w->shapes[win->s].body, w->shapes[win->s].nbody, win->caps, w->pos, me, depth + 1);
  w->count = save; w->dyn = was;
}
static void run(World *w, Item *it, i64 n, int depth) {
  for (i64 i = 0; i < n;) {
    fp_node *x = &w->nodes[it[i].n]; const Cap *c; Win win;
    if (x->k == FP_STMT && x->t.n == 1 && x->t.t[0].k == FP_ID && many(w, x->t.t[0].sym) && (c = lookup(it[i].caps, x->t.t[0].sym))) {
      Item *j = grab(&w->S, sizeof *j * (size_t)(n + c->ni)); memcpy(j, it, sizeof *j * (size_t)i);      /* splice captured statements */
      if (c->ni) memcpy(j + i, c->items, sizeof *j * (size_t)c->ni);
      memcpy(j + i + c->ni, it + i + 1, sizeof *j * (size_t)(n - i - 1));
      it = j; n += c->ni - 1; continue;
    }
    if (window(w, it + i, n - i, &win)) { apply_shape(w, &win, depth); i += win.used; }
    else { exec(w, it[i].n, it[i].caps, it[i].hasd ? it[i].d : w->pos, it[i].path, depth); i++; }
  }
}
static int32_t first(World *w, int32_t h) { Sym *y = &w->syms[h]; return y->over >= 0 ? y->over : y->rround == w->round ? y->rules : -1; }
static int32_t below(World *w, int32_t r, int32_t h) {
  fp_rule *x = &w->rules[r]; return x->older >= 0 ? x->older : x->over && w->syms[h].rround == w->round ? w->syms[h].rules : -1;
}
static void apply(World *w, fp_span t, int depth, int32_t skip) {
  int32_t h = t.t[0].sym, r = first(w, h);
  if (skip >= 0) { while (r >= 0 && r != skip) r = below(w, r, h); r = r >= 0 ? below(w, r, h) : first(w, h); }
  const char *me = sub(w, w->dyn, w->count);
  Buf b = {0}; putf(&b, "^%lld", (long long)w->cell); put(&b, me, strlen(me));
  int32_t fl = intern(w, b.d, (int)b.n); free(b.d);
  i64 f = w->syms[fl].floor, idx = -1, hits = 0, here = w->pos;
  for (; r >= 0; r = below(w, r, h)) {
    const Cap *caps = NULL; fp_rule *rr = &w->rules[r];
    if (!match(w, rr->pat, rr->np, t.t, t.n, &caps)) continue;
    if (!hits++) w->count++;
    for (int i = 0; i < rr->na; i++) {
      fp_arm *m = &w->rules[r].arm[i]; if (++idx < f) continue;
      if (m->guard.n) {
        Val v = eval(w, inst(w, m->guard, caps, 1, here, me));
        if (v.st == INT) { if (!v.v) continue; }
        else err(w, "guard: unknown value");                     /* true for now; fatal if it never resolves */
      }
      if (idx != w->syms[fl].floor && idx) { w->syms[fl].floor = idx; w->changed = w->moved = 1; }
      const char *was = w->dyn; i64 save = w->count; int32_t held = w->under;
      w->count = 0; w->dyn = sub(w, me, idx); w->under = r;
      seq(w, m->body, m->nbody, caps, here, w->dyn, depth + 1);
      w->count = save; w->dyn = was; w->under = held; return;
    }
  }
  err(w, "%s: %s", hits ? "no arm applies" : "no rule", w->syms[h].name);
}
static void emit(World *w, i64 v, int n) { uint8_t b[8]; for (int i = 0; i < n; i++) b[i] = (uint8_t)((u64)v >> (8 * i)); put(&w->out, b, (size_t)n); w->pos += n; }
static void set_ghost(World *w, fp_span t) {
  i64 i = 2, ix = 0; int mem = 0;
  if (t.n > 2 && isop(&t.t[2], O_LB)) {
    i64 j = findop(t, O_EQ); if (j < 0) j = t.n;
    mem = 1; Val v = eval(w, cut(t, 3, j - 1)); if (v.st != INT) { err(w, "ghost: unknown index"); return; } ix = v.v; i = j;
  }
  if (i >= t.n || t.t[1].k != FP_ID || !isop(&t.t[i], O_EQ)) { err(w, "ghost NAME = E, or ghost NAME[E] = E"); return; }
  int32_t s = t.t[1].sym;
  if (!w->syms[s].ghost) { err(w, "ghost: %s is not a ghost", w->syms[s].name); return; }
  fp_span e = cut(t, i + 1, t.n); Val v = UNKV;
  if (!(e.n == 1 && isop(&e.t[0], O_Q))) {
    v = eval(w, e); if (v.st == UNK) err(w, "ghost: unknown value");
    if (v.st == INT && e.n == 1 && e.t[0].k == FP_ID) v.cls = name(w, e.t[0].sym).cls;
  }
  if (mem) { G *g = cellof(w, s, ix); g->v = v; g->round = w->round; }
  else { Sym *y = &w->syms[s]; y->gval = v; y->ground = w->round; y->gflow = w->flow; }
}
static void exec(World *w, int32_t node, const Cap *caps, i64 d, const char *path, int depth) {
  if (depth > 256) die(w, w->at, "rules nest too deep");
  fp_node *n = &w->nodes[node];
  if (n->k == FP_IF) {
    const int32_t *a = n->a, *b = n->b; i64 na = n->na, nb = n->nb;
    Val v = eval(w, inst(w, n->t, caps, 1, d, path));
    if (v.st != INT) { err(w, "if: condition is unknown"); v = UNKV; }
    if (v.v) seq(w, a, na, caps, d, path, depth); else seq(w, b, nb, caps, d, path, depth);
    return;
  }
  if (n->k != FP_STMT) die(w, n->w, "rule inside a block");
  fp_span t = inst(w, n->t, caps, 1, d, path);
  if (!t.n || t.t[0].k != FP_ID) { err(w, "statement begins with a word"); return; }
  int32_t h = t.t[0].sym; fp_span r = cut(t, 1, t.n); i64 i = 0, x;
  if (t.n == 2 && isop(&t.t[1], O_COLON)) {
    decree(w, h, w->pos, 1, -1); w->flow++;
    if (!*path && !t.t[0].local) w->scope = h;
  } else if (h == w->k_let) {
    int32_t cls = -1; i = 2;
    if (t.n > 3 && isop(&t.t[2], O_COLON)) { cls = t.t[3].k == FP_ID ? t.t[3].sym : -1; i = 4; }
    if (i >= t.n || !isop(&t.t[i], O_EQ) || t.t[1].k != FP_ID) { err(w, "let NAME [: CLASS] = EXPR"); return; }
    Val a = eval(w, cut(t, i + 1, t.n));
    if (a.st == BYTES) err(w, "a name holds a number"); else if (a.st == UNK) err(w, "let: unknown value"); else decree(w, t.t[1].sym, a.v, a.k, cls);
  } else if (h == w->k_emit) {
    Val wv = eval(w, item(r, &i));
    if (wv.st != INT || (wv.v != 1 && wv.v != 2 && wv.v != 4 && wv.v != 8)) { err(w, "emit: width is 1, 2, 4 or 8"); return; }
    x = wv.v;
    while (i <= r.n) {
      Val a = eval(w, item(r, &i));
      if (a.st == BYTES) for (i64 j = 0; j < a.v; j++) emit(w, a.b[j], (int)x);
      else {
        if (a.st == UNK) { err(w, "emit: unknown value"); a.v = 0; }
        else if (x < 8 && (a.v < -((i64)1 << (8 * x - 1)) || a.v >= (i64)1 << 8 * x)) err(w, "emit: %lld does not fit %d bytes", (long long)a.v, (int)x);
        emit(w, a.v, (int)x);
      }
    }
  } else if (h == w->k_fill) {
    Val v = eval(w, item(r, &i)); i64 cnt = v.v;
    if (v.st != INT || cnt < 0 || cnt > 1 << 26) { err(w, "fill: bad count"); cnt = 0; }
    x = 0; if (i <= r.n) { Val b = eval(w, item(r, &i)); if (b.st != INT) err(w, "fill: unknown byte"); else x = b.v; }
    uint8_t c = (uint8_t)x; w->pos += cnt; while (cnt--) put(&w->out, &c, 1);
  } else if (h == w->k_org) { Val v = eval(w, r); if (v.st == INT) { w->org = v.v; w->has_org = 1; } else err(w, "org: unknown"); }
  else if (h == w->k_assert) { Val v = eval(w, item(r, &i)); if (v.st != INT) err(w, "assert: unknown"); else if (!v.v) err(w, "assert failed"); }
  else if (h == w->k_ghost) set_ghost(w, t);
  else if (h == w->k_next && t.n > 1 && w->under >= 0 && t.t[1].k == FP_ID) apply(w, r, depth, w->under);
  else apply(w, t, depth, -1);
}

/* ---------------------------------------------------------------- settling & isolated units */
static void settle(World *w, const int32_t *top, i64 ntop, int32_t lastover) {
  Item *it = xrealloc(NULL, sizeof *it * (size_t)(ntop + 1));
  for (i64 i = 0; i < ntop; i++) { it[i].n = top[i]; it[i].caps = NULL; it[i].hasd = 0; it[i].d = 0; it[i].path = ""; it[i].lgen = 0; }
  for (int quiet = 0;;) {
    w->round++; w->changed = w->round == 1; w->moved = 0; w->ndecreed = 0; w->flow++;
    w->pos = 0; w->out.n = 0; w->errs.n = 0; w->scope = sy(w, ""); w->shapes_head = -1;
    if (lastover >= 0) w->shapes[lastover].older = -1;
    for (i64 i = 0; i < ntop;) {
      fp_node *n = &w->nodes[top[i]];
      if (n->k == FP_RULE) {
        fp_rule *r = &w->rules[n->id]; int32_t h = r->pat[0].t.sym;
        r->older = w->syms[h].rround == w->round ? w->syms[h].rules : -1; w->syms[h].rules = n->id; w->syms[h].rround = w->round; i++; continue;
      }
      if (n->k == FP_SHAPE) { w->shapes[n->id].older = w->shapes_head; w->shapes_head = n->id; if (lastover >= 0) w->shapes[lastover].older = w->shapes_head; i++; continue; }
      wipe(&w->S); w->cell = i; w->count = 0; w->dyn = ""; w->under = -1; w->has_org = 0; w->at = n->w; Win win;
      if (window(w, it + i, ntop - i, &win)) { apply_shape(w, &win, 0); i += win.used; }
      else { exec(w, top[i], NULL, w->pos, "", 0); i++; }
      if (w->has_org) w->pos = w->org;
    }
    if (w->ndecreed != w->last_ndecreed) w->changed = 1;
    w->last_ndecreed = w->ndecreed;
    for (i64 i = 0; i < w->ngs; i++) { G *g = &w->gs[i]; Val v = g->round == w->round ? g->v : UNKV; if (!sameV(v, g->last)) w->changed = 1; g->last = v; }
    for (int32_t s = 0; s < w->nsyms; s++) {
      Sym *y = &w->syms[s];
      if (y->round == w->round && !sameV(y->val, y->old)) w->changed = 1;
      else if (y->ghost) { Val v = greg(w, s); if (!sameV(v, y->glast)) w->changed = 1; y->glast = v; }
    }
    if (!w->changed) break;
    quiet = w->moved ? 0 : quiet + 1;
    if (quiet > 64) { fp_where none = {NULL, 0}; free(it); die(w, none, "counterfeit: these decrees never settle"); }
  }
  free(it);
}
static void load_unit(World *w, const char *path, int32_t prefix, int depth, fp_where at) {
  World *u = world_new(w->ctx);
  Ids top = {0};
  load(u, path, depth); parse(u, &top, 0, 0); settle(u, top.d, top.n, -1); free(top.d);
  if (u->errs.n) { Buf *b = &w->ctx->fatal; b->n = 0; put(b, u->errs.d, u->errs.n); longjmp(w->ctx->jb, 2); }
  uint8_t *ub = grab(&w->P, u->out.n + 1); if (u->out.n) memcpy(ub, u->out.d, u->out.n);
  Sym *p = &w->syms[prefix]; p->ubytes = ub; p->ulen = (i64)u->out.n; p->has_unit = 1;
  for (int32_t s = 0; s < u->nsyms; s++) {
    Sym *y = &u->syms[s];
    if (y->round != u->round || y->val.st != INT || memchr(y->name, '.', (size_t)y->len) || memchr(y->name, '~', (size_t)y->len)) continue;
    fp_tok *ts = grab(&w->P, sizeof *ts * 6); int tn = 0;
    ts[tn].k = FP_ID; ts[tn++].sym = w->k_let;
    Buf q = {0}; put(&q, w->syms[prefix].name, (size_t)w->syms[prefix].len); put(&q, ".", 1); put(&q, y->name, (size_t)y->len);
    ts[tn].k = FP_ID; ts[tn++].sym = intern(w, q.d, (int)q.n); free(q.d);
    if (y->val.cls >= 0) { ts[tn].k = FP_OP; ts[tn++].op = O_COLON; ts[tn].k = FP_ID; ts[tn++].sym = intern(w, u->syms[y->val.cls].name, u->syms[y->val.cls].len); }
    ts[tn].k = FP_OP; ts[tn++].op = O_EQ; ts[tn].k = FP_NUM; ts[tn++].v = y->val.v;
    addline(w, (fp_span){ts, tn}, at);
  }
}

static uint8_t *read_fs(void *user, const char *path, int64_t *n) {
  (void)user; FILE *f = fopen(path, "rb"); if (!f) return NULL;
  Buf b = {0}; char t[65536]; size_t k; while ((k = fread(t, 1, sizeof t, f)) > 0) put(&b, t, k);
  fclose(f); *n = (int64_t)b.n; if (!b.d) b.d = xrealloc(NULL, 1); return (uint8_t *)b.d;
}

fp_result fp_assemble(const char *path, int nargs, char **args, int nover, char **overs, fp_read_fn read, void *user) {
  init_ops();
  fp_result res; memset(&res, 0, sizeof res);
  Ctx *c = xrealloc(NULL, sizeof *c); memset(c, 0, sizeof *c);
  c->read = read ? read : read_fs; c->user = user;
  Ids top = {0}, over = {0};
  int how = setjmp(c->jb);
  if (!how) {
    World *w = world_new(c);
    load(w, path, 0); parse(w, &top, 0, 0); c->args = args; c->nargs = nargs;
    c->loading_overlay = 1;
    int nsrc = c->nsrc;
    for (int i = 0; i < nsrc + nover; i++) { w->nL = 0; load(w, i < nsrc ? c->src_overs[i] : overs[i - nsrc], 0); parse(w, &over, 0, 0); }
    c->loading_overlay = 0;
    for (i64 i = 0; i < over.n; i++) {
      fp_node *n = &w->nodes[over.d[i]];
      if (n->k == FP_RULE) { fp_rule *r = &w->rules[n->id]; int32_t h = r->pat[0].t.sym; r->over = 1; r->older = w->syms[h].over; w->syms[h].over = n->id; }
      else if (n->k == FP_SHAPE) { w->shapes[n->id].older = w->overshapes; w->overshapes = n->id; }
      else die(w, n->w, "an overlay holds only rules");
    }
    int32_t lastover = w->overshapes; while (lastover >= 0 && w->shapes[lastover].older >= 0) lastover = w->shapes[lastover].older;
    settle(w, top.d, top.n, lastover);
    if (w->errs.n) { res.diag = strcpy(xrealloc(NULL, w->errs.n + 1), w->errs.d); }
    else { res.ok = 1; res.size = (int64_t)w->out.n; res.data = xrealloc(NULL, w->out.n + 1); if (w->out.n) memcpy(res.data, w->out.d, w->out.n); }
  } else {
    Buf *b = &c->fatal; if (how == 1) put(b, "\n", 1);
    res.diag = strcpy(xrealloc(NULL, b->n + 1), b->d ? b->d : "");
  }
  free(top.d); free(over.d);
  for (int i = 0; i < c->nworlds; i++) world_free(c->worlds[i]);
  for (int i = 0; i < c->nsrc; i++) free(c->src_overs[i]);
  free(c->worlds); free(c->src_overs); free(c->fatal.d); free(c);
  return res;
}
void fp_result_free(fp_result *r) { free(r->data); free(r->diag); memset(r, 0, sizeof *r); }
