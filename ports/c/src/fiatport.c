/* fiatport.c – C99 engine port of Fiat; see include/fiatport.h for layer and invariants.
 * Function names follow seed/fiat0.c (lex, load, parse, match, inst, fit, apply, exec, settle,
 * load_unit) so the two can be read side by side, but all state lives in a World. Memory: P lives
 * as long as the world, S is wiped at each top-level cell (captures, items, instantiated tokens).
 * Programs are parsed, linked and run in separate steps (fp_parse, fp_run), as the Python port's
 * engine; the builder (fp_build) and emitter (fp_emit_code) turn a model into C and back (L4). */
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

typedef struct { fp_span t; fp_where w; int32_t means; } Line;   /* means: the meaning attached to a rule header, -1: none */
/* A meaning (SPEC 15): what a statement does, for tools; never run. pat NULL when attached to its rule. */
typedef struct { fp_pat *pat; int np; fp_span *l; i64 nl, cap; fp_where w; } Meaning;
typedef struct { int32_t kind, m; fp_span t; fp_where w; } Extra;   /* kind k_state/k_slice: a declaration of t; k_means: meaning m */
typedef struct World {
  Ctx *ctx; Arena P, S;
  u64 lgen, lgens;
  Sym *syms; int32_t nsyms, capsyms; int32_t *htab; u64 hcap;
  G *gs; i64 ngs, capgs; i64 *gh; u64 gcap;
  Line *L; i64 nL, capL;
  fp_node *nodes; int32_t nnodes, capnodes;
  fp_rule *rules; int32_t nrules, caprules;
  fp_shape *shapes; int32_t nshapes, capshapes;
  Meaning *ms; int32_t nms, capms; Extra *xs; int32_t nxs, capxs;   /* meanings and extras (state, slice, unattached meanings) in load order */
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
  free(w->nodes); free(w->rules); free(w->shapes); free(w->out.d); free(w->errs.d);
  for (int32_t i = 0; i < w->nms; i++) free(w->ms[i].l);
  free(w->ms); free(w->xs); free(w);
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
static void addline(World *w, fp_span t, fp_where at) { GROW(w->L, w->nL, w->capL); w->L[w->nL].t = t; w->L[w->nL].w = at; w->L[w->nL].means = -1; w->nL++; }
static fp_pat *pattern(World *w, fp_span t, int *np, fp_where at);
static void extra(World *w, int32_t kind, int32_t m, fp_span t, fp_where at) {
  GROW(w->xs, w->nxs, w->capxs); Extra *x = &w->xs[w->nxs++]; x->kind = kind; x->m = m; x->t = t; x->w = at;
}
static void mline(Meaning *m, fp_span t) { GROW(m->l, m->nl, m->cap); m->l[m->nl++] = t; }
static void load(World *w, const char *path, int depth) {
  i64 n = 0; uint8_t *d = w->ctx->read(w->ctx->user, path, &n);
  fp_where none = {NULL, 0};
  if (!d) die(w, none, "cannot read %s", path);
  uint8_t *keep = grab(&w->P, (size_t)n + 1); memcpy(keep, d, (size_t)n); free(d); d = keep;
  char *own = w->syms[sy(w, path)].name;
  fp_where top = {own, 1};
  if (depth > 64) die(w, top, "include cycle");
  i64 line = 0, md = 0;
  /* Meanings never run but are kept for tools: last is the L index of the rule header an attached
   * meaning would follow (-1: none), rd the depth of that rule's block, m the meaning being read. */
  i64 last = -1, rd = 0; int32_t m = -1;
  for (const uint8_t *s = d, *e = d + n; s <= e;) {
    const uint8_t *q = memchr(s, '\n', (size_t)(e - s)); if (!q) q = e;
    fp_where at = {own, ++line}; fp_span t = lex(w, s, q, at); s = q + 1;
    if (!t.n) continue;
    int32_t h = t.t[0].k == FP_ID ? t.t[0].sym : -1;
    if (md) { md += isid(&t.t[0], w->k_if) - isid(&t.t[0], w->k_end); if (md) mline(&w->ms[m], t); continue; }
    if ((h == w->k_means || h == w->k_state || h == w->k_slice) && !(t.n == 2 && isop(&t.t[1], O_COLON))) {
      md = h == w->k_means && (t.n == 1 || isop(&t.t[t.n - 1], O_ARROW));
      if (h != w->k_means) { extra(w, h, -1, cut(t, 1, t.n), at); continue; }
      GROW(w->ms, w->nms, w->capms); m = w->nms++; memset(&w->ms[m], 0, sizeof *w->ms); w->ms[m].w = at;
      i64 a = findop(t, O_ARROW);
      if (a >= 0) {
        if (a + 1 < t.n) mline(&w->ms[m], cut(t, a + 1, t.n));
        if (a > 1 && t.t[1].k == FP_ID) {   /* fiat0 skips meanings unread: a malformed pattern is dropped, no error */
          w->ms[m].pat = pattern(w, cut(t, 1, a), &w->ms[m].np, at);
          extra(w, h, m, t, at);
        }
      } else {
        if (t.n > 1) mline(&w->ms[m], cut(t, 1, t.n));
        if (last >= 0 && w->L[last].means < 0) w->L[last].means = m;
        else extra(w, h, m, t, at);      /* follows no rule, or a rule that has one */
      }
      last = -1; continue;
    }
    if (isop(&t.t[0], O_AT)) { if (t.n < 2 || t.t[1].k != FP_ID) die(w, at, "an annotation is @word ..."); continue; }
    if (rd) {
      if (h == w->k_if || (h == w->k_rule && findop(t, O_ARROW) < 0)) rd++;
      else if (h == w->k_end) rd--;
    } else if (h == w->k_rule && t.n > 1) { last = w->nL; rd = findop(t, O_ARROW) < 0; }
    else last = -1;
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
      if (pv->nn) { memcpy(nn + 1, pv->nots, sizeof *nn * (size_t)pv->nn); } pv->nots = nn; pv->nn++;   /* newest first */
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
      fp_rule r; memset(&r, 0, sizeof r); r.older = -1; r.w = at; r.means = w->L[p].means;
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
  /* Exports in bytewise name order (docs/MODEL.md), not symbol or hash order (AGENTS rule 5). */
  int32_t *ex = malloc(sizeof *ex * (size_t)(u->nsyms + 1)), nex = 0;
  for (int32_t s = 0; s < u->nsyms; s++) {
    Sym *y = &u->syms[s];
    if (y->round != u->round || y->val.st != INT || memchr(y->name, '.', (size_t)y->len) || memchr(y->name, '~', (size_t)y->len)) continue;
    int32_t i = nex++;
    for (; i > 0; i--) {   /* insertion sort: units export few names */
      Sym *z = &u->syms[ex[i - 1]]; int n = y->len < z->len ? y->len : z->len, c = memcmp(y->name, z->name, (size_t)n);
      if (c > 0 || (c == 0 && y->len > z->len)) break;
      ex[i] = ex[i - 1];
    }
    ex[i] = s;
  }
  for (int32_t e = 0; e < nex; e++) {
    Sym *y = &u->syms[ex[e]];
    fp_tok *ts = grab(&w->P, sizeof *ts * 6); int tn = 0;
    ts[tn].k = FP_ID; ts[tn++].sym = w->k_let;
    Buf q = {0}; put(&q, w->syms[prefix].name, (size_t)w->syms[prefix].len); put(&q, ".", 1); put(&q, y->name, (size_t)y->len);
    ts[tn].k = FP_ID; ts[tn++].sym = intern(w, q.d, (int)q.n); free(q.d);
    if (y->val.cls >= 0) { ts[tn].k = FP_OP; ts[tn++].op = O_COLON; ts[tn].k = FP_ID; ts[tn++].sym = intern(w, u->syms[y->val.cls].name, u->syms[y->val.cls].len); }
    ts[tn].k = FP_OP; ts[tn++].op = O_EQ; ts[tn].k = FP_NUM; ts[tn++].v = y->val.v;
    addline(w, (fp_span){ts, tn}, at);
  }
  free(ex);
}

/* ---------------------------------------------------------------- the canonical model (docs/MODEL.md) */
/* SHA-256 (FIPS 180-4), for rule and shape identity: head@ and the first 8 hex digits. */
static uint32_t ror(uint32_t x, int n) { return x >> n | x << (32 - n); }
static void sha_block(uint32_t h[8], const uint8_t *p) {
  static const uint32_t K[64] = {
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be,
    0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa,
    0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85,
    0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3,
    0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f,
    0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};
  uint32_t m[64], v[8];
  for (int i = 0; i < 16; i++) m[i] = (uint32_t)p[4 * i] << 24 | (uint32_t)p[4 * i + 1] << 16 | (uint32_t)p[4 * i + 2] << 8 | p[4 * i + 3];
  for (int i = 16; i < 64; i++)
    m[i] = m[i - 16] + (ror(m[i - 15], 7) ^ ror(m[i - 15], 18) ^ m[i - 15] >> 3) + m[i - 7] + (ror(m[i - 2], 17) ^ ror(m[i - 2], 19) ^ m[i - 2] >> 10);
  memcpy(v, h, sizeof v);
  for (int i = 0; i < 64; i++) {
    uint32_t t1 = v[7] + (ror(v[4], 6) ^ ror(v[4], 11) ^ ror(v[4], 25)) + ((v[4] & v[5]) ^ (~v[4] & v[6])) + K[i] + m[i];
    uint32_t t2 = (ror(v[0], 2) ^ ror(v[0], 13) ^ ror(v[0], 22)) + ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
    memmove(v + 1, v, sizeof *v * 7); v[4] += t1; v[0] = t1 + t2;
  }
  for (int i = 0; i < 8; i++) h[i] += v[i];
}
static void digest(const char *d, size_t n, char out[9]) {
  uint32_t h[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
  uint8_t t[128]; size_t i = 0;
  for (; i + 64 <= n; i += 64) sha_block(h, (const uint8_t *)d + i);
  size_t r = n - i, z = r < 56 ? 64 : 128; memset(t, 0, sizeof t); if (r) memcpy(t, d + i, r); t[r] = 0x80;
  for (int k = 0; k < 8; k++) t[z - 1 - k] = (uint8_t)((u64)n * 8 >> (8 * k));
  sha_block(h, t); if (z == 128) sha_block(h, t + 64);
  snprintf(out, 9, "%08x", (unsigned)h[0]);
}

/* Rendering. Each line goes to a Buf ending in "\n"; endl strips trailing whitespace as Python's
 * str.rstrip() would on latin-1 text. Bytes are written as they are: the dump is latin-1. */
static void endl(Buf *b, size_t from) {
  while (b->n > from && strchr(" \t\n\r\x0b\x0c\x1c\x1d\x1e\x1f\x85\xa0", b->d[b->n - 1]) && b->d[b->n - 1]) b->n--;
  put(b, "\n", 1);
}
static void indent(Buf *b, int ind) { for (int i = 0; i < ind; i++) put(b, "  ", 2); }
static void quote(Buf *b, const uint8_t *s, i64 n) {
  put(b, "\"", 1);
  for (i64 i = 0; i < n; i++) {
    if (s[i] == '"' || s[i] == '\\') { put(b, "\\", 1); put(b, s + i, 1); }
    else if (s[i] >= 0x20 && s[i] < 0x7f) put(b, s + i, 1);
    else putf(b, "\\x%02x", s[i]);
  }
  put(b, "\"", 1);
}
static void r_toks(World *w, Buf *b, const fp_tok *t, i64 n);
static void r_tok(World *w, Buf *b, const fp_tok *x) {
  switch (x->k) {
    case FP_NUM: putf(b, "%lld", (long long)x->v); break;
    case FP_ID: put(b, w->syms[x->sym].name, (size_t)w->syms[x->sym].len); break;
    case FP_OP: if (*x->op) put(b, x->op, strlen(x->op)); else put(b, "\\x00", 4); break;
    case FP_STR: quote(b, x->p, x->n); break;
    case FP_POS: putf(b, "$%lld", (long long)x->v); break;
    default: put(b, "( ", 2); r_toks(w, b, x->p, x->n); put(b, x->n ? " )" : ")", x->n ? 2 : 1);
  }
}
static void r_toks(World *w, Buf *b, const fp_tok *t, i64 n) { for (i64 i = 0; i < n; i++) { if (i) put(b, " ", 1); r_tok(w, b, &t[i]); } }
/* The head bare, captures NAME or NAME:CLASS, literal non-head words quoted. */
static void r_pattern(World *w, Buf *b, const fp_pat *p, int np) {
  for (int i = 0; i < np; i++) {
    if (i) put(b, " ", 1);
    const Sym *c = !p[i].lit ? &w->syms[p[i].cap] : p[i].t.k == FP_ID && i ? &w->syms[p[i].t.sym] : NULL;
    if (!p[i].lit) { put(b, c->name, (size_t)c->len); if (p[i].cls >= 0) { put(b, ":", 1); put(b, w->syms[p[i].cls].name, (size_t)w->syms[p[i].cls].len); } }
    else if (c) quote(b, (const uint8_t *)c->name, c->len);
    else r_tok(w, b, &p[i].t);
  }
}
static void r_node(World *w, Buf *b, int32_t id, int ind);
static void r_where(Buf *b, fp_where at) { put(b, at.file, strlen(at.file)); putf(b, ":%lld", (long long)at.line); }
/* A meaning's body, one line per statement, nested by if/else/end; not stripped. */
static void meaning_lines(World *w, Buf *b, const Meaning *m, int ind) {
  int d = ind;
  for (i64 i = 0; i < m->nl; i++) {
    const fp_tok *h = &m->l[i].t[0];
    if (isid(h, w->k_end)) d--;
    indent(b, d - isid(h, w->k_else)); r_toks(w, b, m->l[i].t, m->l[i].n); put(b, "\n", 1);
    if (isid(h, w->k_if)) d++;
  }
}
static void r_body(World *w, Buf *b, const int32_t *v, i64 n, int ind) { for (i64 i = 0; i < n; i++) r_node(w, b, v[i], ind); }
/* rule_text: the lines identity hashes – pattern, then each arm's guard and body. */
static void rule_text(World *w, Buf *b, const fp_rule *r) {
  put(b, "  pat ", 6); r_pattern(w, b, r->pat, r->np); put(b, "\n", 1);
  for (int i = 0; i < r->na; i++) {
    size_t s = b->n; put(b, "  arm ", 6); r_toks(w, b, r->arm[i].guard.t, r->arm[i].guard.n); endl(b, s);
    r_body(w, b, r->arm[i].body, r->arm[i].nbody, 2);
  }
}
/* shape_text: lines, gaps and their nots in model order, the guard, then the body. */
static void shape_text(World *w, Buf *b, const fp_shape *s) {
  for (int i = 0; i < s->nl; i++) {
    const fp_sline *l = &s->l[i]; const Sym *m = l->many >= 0 ? &w->syms[l->many] : NULL;
    if (!m) { put(b, "  line ", 7); r_pattern(w, b, l->pat, l->np); }
    else if (l->hi < 0) { put(b, "  block ", 8); put(b, m->name, (size_t)m->len); }
    else { put(b, "  gap ", 6); put(b, m->name, (size_t)m->len); putf(b, " %lld %lld", (long long)l->lo, (long long)l->hi); }
    put(b, "\n", 1);
    for (int k = 0; k < l->nn; k++) {
      const fp_not *q = &l->nots[k];
      if (q->has >= 0) { put(b, "    not has ", 12); put(b, w->syms[q->has].name, (size_t)w->syms[q->has].len); }
      else { put(b, "    not ", 8); r_pattern(w, b, q->pat, q->np); }
      put(b, "\n", 1);
    }
  }
  if (s->guard.n) { put(b, "  guard ", 8); r_toks(w, b, s->guard.t, s->guard.n); put(b, "\n", 1); }
  put(b, "  body\n", 7);
  r_body(w, b, s->body, s->nbody, 2);
}
static void r_node(World *w, Buf *b, int32_t id, int ind) {
  const fp_node *n = &w->nodes[id]; size_t s = b->n;
  if (n->k == FP_STMT) { indent(b, ind); put(b, "stmt ", 5); r_toks(w, b, n->t.t, n->t.n); endl(b, s); return; }
  if (n->k == FP_IF) {
    indent(b, ind); put(b, "if ", 3); r_toks(w, b, n->t.t, n->t.n); endl(b, s);
    r_body(w, b, n->a, n->na, ind + 1);
    if (n->nb) { indent(b, ind); put(b, "else\n", 5); r_body(w, b, n->b, n->nb, ind + 1); }
    indent(b, ind); put(b, "end\n", 4); return;
  }
  Buf t = {0}; int32_t head; char h[9];
  if (n->k == FP_RULE) { rule_text(w, &t, &w->rules[n->id]); head = w->rules[n->id].pat[0].t.sym; }
  else { shape_text(w, &t, &w->shapes[n->id]); head = w->shapes[n->id].l[0].pat[0].t.sym; }
  digest(t.d, t.n, h);
  indent(b, ind); putf(b, "%s ", n->k == FP_RULE ? "rule" : "shape"); put(b, w->syms[head].name, (size_t)w->syms[head].len);
  putf(b, "@%s ", h); r_where(b, n->w); put(b, "\n", 1);
  for (size_t i = 0; i < t.n;) { const char *e = memchr(t.d + i, '\n', t.n - i); indent(b, ind); put(b, t.d + i, (size_t)(e - t.d - i) + 1); i = (size_t)(e - t.d) + 1; }
  if (n->k == FP_RULE && w->rules[n->id].means >= 0) {   /* outside identity: the meaning is not the rule */
    const Meaning *m = &w->ms[w->rules[n->id].means];
    indent(b, ind + 1); put(b, "means ", 6); r_where(b, m->w); put(b, "\n", 1);
    meaning_lines(w, b, m, ind + 2);
  }
  indent(b, ind); put(b, "end\n", 4); free(t.d);
}
/* A state or slice declaration, or a meaning not attached to a rule. */
static void r_extra(World *w, Buf *b, const Extra *x) {
  size_t s = b->n; put(b, w->syms[x->kind].name, (size_t)w->syms[x->kind].len); put(b, " ", 1); r_where(b, x->w);
  if (x->m < 0) { put(b, " ", 1); r_toks(w, b, x->t.t, x->t.n); endl(b, s); return; }
  const Meaning *m = &w->ms[x->m];
  if (m->pat) { put(b, " ", 1); r_pattern(w, b, m->pat, m->np); }
  put(b, "\n", 1); meaning_lines(w, b, m, 1); put(b, "end\n", 4);
}
static void dump_model(World *w, Buf *b, const Ids *top, const Ids *over) {
  put(b, "fiat-model 1\n", 13);
  r_body(w, b, top->d, top->n, 0);
  if (over->n) { put(b, "overlays\n", 9); r_body(w, b, over->d, over->n, 1); put(b, "end\n", 4); }
  for (int32_t i = 0; i < w->nxs; i++) r_extra(w, b, &w->xs[i]);
}

static uint8_t *read_fs(void *user, const char *path, int64_t *n) {
  (void)user; FILE *f = fopen(path, "rb"); if (!f) return NULL;
  Buf b = {0}; char t[65536]; size_t k; while ((k = fread(t, 1, sizeof t, f)) > 0) put(&b, t, k);
  fclose(f); *n = (int64_t)b.n; if (!b.d) b.d = xrealloc(NULL, 1); return (uint8_t *)b.d;
}

/* ---------------------------------------------------------------- programs: parse, link, run
 * Mirrors ports/python/fiat/engine.py: fp_parse is parse_program (load, parse, then link the
 * overlays), fp_build (below) gives the same unlinked model from generated code, fp_run links if
 * needed and settles, fp_render dumps. Each entry point owns its setjmp. */
struct fp_program { Ctx *c; World *w; Ids top, over; int linked; int32_t lastover; };
static fp_program *program_new(fp_read_fn read, void *user) {
  init_ops();
  fp_program *p = xrealloc(NULL, sizeof *p); memset(p, 0, sizeof *p);
  Ctx *c = p->c = xrealloc(NULL, sizeof *c); memset(c, 0, sizeof *c);
  c->read = read ? read : read_fs; c->user = user; p->lastover = -1;
  return p;
}
void fp_program_free(fp_program *p) {
  if (!p) return;
  Ctx *c = p->c;
  free(p->top.d); free(p->over.d);
  for (int i = 0; i < c->nworlds; i++) world_free(c->worlds[i]);
  for (int i = 0; i < c->nsrc; i++) free(c->src_overs[i]);
  free(c->worlds); free(c->src_overs); free(c->fatal.d); free(c); free(p);
}
static char *fatal_text(Ctx *c, int how) {   /* how 1: a fatal message; 2: diagnostics */
  Buf *b = &c->fatal; if (how == 1) put(b, "\n", 1);
  return strcpy(xrealloc(NULL, b->n + 1), b->d ? b->d : "");
}
/* link_program: overlay rules and shapes above the program's (SPEC 12). */
static void link_program(fp_program *p) {
  World *w = p->w;
  for (i64 i = 0; i < p->over.n; i++) {
    fp_node *n = &w->nodes[p->over.d[i]];
    if (n->k == FP_RULE) { fp_rule *r = &w->rules[n->id]; int32_t h = r->pat[0].t.sym; r->over = 1; r->older = w->syms[h].over; w->syms[h].over = n->id; }
    else if (n->k == FP_SHAPE) { w->shapes[n->id].older = w->overshapes; w->overshapes = n->id; }
    else die(w, n->w, "an overlay holds only rules");
  }
  int32_t lastover = w->overshapes; while (lastover >= 0 && w->shapes[lastover].older >= 0) lastover = w->shapes[lastover].older;
  p->lastover = lastover; p->linked = 1;
}
fp_program *fp_parse(const char *path, int nover, char **overs, fp_read_fn read, void *user, char **diag) {
  fp_program *p = program_new(read, user); Ctx *c = p->c;
  int how = setjmp(c->jb);
  if (!how) {
    World *w = p->w = world_new(c);
    load(w, path, 0); parse(w, &p->top, 0, 0);
    c->loading_overlay = 1;
    int nsrc = c->nsrc;
    for (int i = 0; i < nsrc + nover; i++) { w->nL = 0; load(w, i < nsrc ? c->src_overs[i] : overs[i - nsrc], 0); parse(w, &p->over, 0, 0); }
    c->loading_overlay = 0;
    link_program(p);
    if (diag) *diag = NULL;
    return p;
  }
  if (diag) *diag = fatal_text(c, how);
  fp_program_free(p); return NULL;
}
fp_result fp_run(fp_program *p, int nargs, char **args) {
  fp_result res; memset(&res, 0, sizeof res);
  Ctx *c = p->c; World *w = p->w;
  int how = setjmp(c->jb);
  if (!how) {
    c->args = args; c->nargs = nargs;
    if (!p->linked) link_program(p);
    settle(w, p->top.d, p->top.n, p->lastover);
    if (w->errs.n) { res.diag = strcpy(xrealloc(NULL, w->errs.n + 1), w->errs.d); }
    else { res.ok = 1; res.size = (int64_t)w->out.n; res.data = xrealloc(NULL, w->out.n + 1); if (w->out.n) memcpy(res.data, w->out.d, w->out.n); }
  } else res.diag = fatal_text(c, how);
  return res;
}
fp_result fp_render(fp_program *p) {
  fp_result res; memset(&res, 0, sizeof res);
  Buf b = {0}; dump_model(p->w, &b, &p->top, &p->over);
  res.ok = 1; res.size = (int64_t)b.n; res.data = (uint8_t *)(b.d ? b.d : xrealloc(NULL, 1));
  return res;
}
static fp_result failed(char *diag) { fp_result r; memset(&r, 0, sizeof r); r.diag = diag; return r; }
fp_result fp_assemble(const char *path, int nargs, char **args, int nover, char **overs, fp_read_fn read, void *user) {
  char *diag; fp_program *p = fp_parse(path, nover, overs, read, user, &diag);
  if (!p) return failed(diag);
  fp_result r = fp_run(p, nargs, args); fp_program_free(p); return r;
}
fp_result fp_dump_model(const char *path, int nover, char **overs, fp_read_fn read, void *user) {
  char *diag; fp_program *p = fp_parse(path, nover, overs, read, user, &diag);
  if (!p) return failed(diag);
  fp_result r = fp_render(p); fp_program_free(p); return r;
}
void fp_result_free(fp_result *r) { free(r->data); free(r->diag); memset(r, 0, sizeof *r); }

/* ---------------------------------------------------------------- builder: a model from generated code
 * fp_build walks the stream fp_emit_code writes and makes the same world, nodes, meanings and
 * extras that loading the source gave, in the same creation order (children before parents), so
 * symbol, node, rule and shape ids match the parsed program's. Grammar of fp_gen.code:
 *   program := VERSION nsym (off len)^nsym nghost sym^nghost nunit (sym off len)^nunit body body nextra extra^nextra
 *   body    := n node^n                       (top-level, then overlay nodes)
 *   node    := FP_STMT where toks | FP_IF where toks body body
 *            | FP_RULE where pat narm (toks body)^narm (0 | 1 meaning) | FP_SHAPE where nline sline^nline toks body
 *   sline   := many lo hi nnot (has pat)^nnot pat         (many, has: -1 none; nots in model order)
 *   pat     := n (lit tok cap cls)^n           toks := n tok^n         where := file-sym line
 *   tok     := FP_NUM v | FP_POS v | FP_ID sym local | FP_OP op-index | FP_STR off len | FP_GRP toks
 *   meaning := where (0 | 1 pat) n toks^n      extra := 0 kind-sym where toks | 1 meaning
 * Pool offsets address fp_gen.pool; strings point into it, so it must outlive the program. */
typedef struct { World *w; const fp_gen *g; i64 i; } Rd;
static void bad(Rd *r) { fp_where none = {NULL, 0}; die(r->w, none, "generated model is malformed at %lld", (long long)r->i); }
static i64 nx(Rd *r) { if (r->i >= r->g->ncode) bad(r); return r->g->code[r->i++]; }
static i64 ix(Rd *r, i64 lo, i64 hi) { i64 v = nx(r); if (v < lo || v >= hi) { r->i--; bad(r); } return v; }   /* lo <= v < hi */
static int32_t b_sym(Rd *r) { return (int32_t)ix(r, 0, r->w->nsyms); }
static int32_t b_opt(Rd *r) { return (int32_t)ix(r, -1, r->w->nsyms); }
static const char *b_pool(Rd *r, i64 *n) { i64 o = ix(r, 0, r->g->npool + 1); *n = ix(r, 0, r->g->npool - o + 1); return r->g->pool + o; }
static fp_where b_where(Rd *r) { fp_where at; int32_t f = b_opt(r); at.file = f < 0 ? NULL : r->w->syms[f].name; at.line = nx(r); return at; }
static fp_span b_toks(Rd *r);
static void b_tok(Rd *r, fp_tok *t) {
  memset(t, 0, sizeof *t); t->k = (int32_t)ix(r, FP_NUM, FP_GRP + 1);
  switch (t->k) {
    case FP_NUM: case FP_POS: t->v = nx(r); break;
    case FP_ID: t->sym = b_sym(r); t->local = (int32_t)ix(r, 0, 2); break;
    case FP_OP: t->op = OPS[ix(r, 0, NOPS)]; break;
    case FP_STR: t->p = b_pool(r, &t->n); break;
    default: { fp_span g = b_toks(r); t->p = g.t; t->n = g.n; }
  }
}
static fp_span b_toks(Rd *r) {
  i64 n = ix(r, 0, r->g->ncode); fp_tok *o = grab(&r->w->P, sizeof *o * (size_t)(n + 1));
  for (i64 i = 0; i < n; i++) b_tok(r, &o[i]);
  fp_span s = {o, n}; return s;
}
static fp_pat *b_pat(Rd *r, int *np) {
  i64 n = ix(r, 0, r->g->ncode); *np = (int)n;
  if (!n) return NULL;
  fp_pat *p = grab(&r->w->P, sizeof *p * (size_t)n);
  for (i64 i = 0; i < n; i++) { p[i].lit = (int)ix(r, 0, 2); b_tok(r, &p[i].t); p[i].cap = (int32_t)ix(r, 0, r->w->nsyms); p[i].cls = b_opt(r); }
  return p;
}
static int32_t b_meaning(Rd *r) {
  World *w = r->w; fp_where at = b_where(r);
  GROW(w->ms, w->nms, w->capms); int32_t m = w->nms++; memset(&w->ms[m], 0, sizeof *w->ms); w->ms[m].w = at;
  if (ix(r, 0, 2)) w->ms[m].pat = b_pat(r, &w->ms[m].np);
  for (i64 i = 0, n = ix(r, 0, r->g->ncode); i < n; i++) { fp_span t = b_toks(r); mline(&w->ms[m], t); }
  return m;
}
static void b_body(Rd *r, Ids *out);
static const int32_t *b_ids(Rd *r, i64 *n) { Ids v = {0}; b_body(r, &v); *n = v.n; return keep_ids(r->w, &v); }
static void b_node(Rd *r, Ids *out) {
  World *w = r->w; int k = (int)ix(r, FP_STMT, FP_SHAPE + 1); fp_where at = b_where(r);
  fp_node n = stmt((fp_span){0, 0}, at); n.k = k;
  if (k == FP_STMT) n.t = b_toks(r);
  else if (k == FP_IF) { n.t = b_toks(r); n.a = b_ids(r, &n.na); n.b = b_ids(r, &n.nb); }
  else if (k == FP_RULE) {
    fp_rule x; memset(&x, 0, sizeof x); x.older = -1; x.w = at; x.means = -1;
    x.pat = b_pat(r, &x.np); if (!x.np || x.pat[0].t.k != FP_ID) bad(r);
    x.na = (int)ix(r, 0, r->g->ncode); x.arm = grab(&w->P, sizeof *x.arm * (size_t)(x.na + 1));
    for (int i = 0; i < x.na; i++) { x.arm[i].guard = b_toks(r); x.arm[i].body = b_ids(r, &x.arm[i].nbody); }
    if (ix(r, 0, 2)) x.means = b_meaning(r);
    GROW(w->rules, w->nrules, w->caprules); w->rules[w->nrules] = x; n.id = w->nrules++;
  } else {
    fp_shape s; memset(&s, 0, sizeof s); s.older = -1; s.w = at;
    s.nl = (int)ix(r, 1, r->g->ncode); s.l = grab(&w->P, sizeof *s.l * (size_t)s.nl);
    for (int i = 0; i < s.nl; i++) {
      fp_sline *l = &s.l[i]; l->many = b_opt(r); l->lo = nx(r); l->hi = nx(r);
      l->nn = (int)ix(r, 0, r->g->ncode); l->nots = l->nn ? grab(&w->P, sizeof *l->nots * (size_t)l->nn) : NULL;
      for (int j = 0; j < l->nn; j++) { l->nots[j].has = b_opt(r); l->nots[j].pat = b_pat(r, &l->nots[j].np); }
      l->pat = b_pat(r, &l->np);
    }
    if (s.l[0].many >= 0 || !s.l[0].np || s.l[0].pat[0].t.k != FP_ID) bad(r);
    s.guard = b_toks(r); s.body = b_ids(r, &s.nbody);
    GROW(w->shapes, w->nshapes, w->capshapes); w->shapes[w->nshapes] = s; n.id = w->nshapes++;
  }
  GROW(w->nodes, w->nnodes, w->capnodes); w->nodes[w->nnodes] = n;
  GROW(out->d, out->n, out->cap); out->d[out->n++] = w->nnodes++;
}
static void b_body(Rd *r, Ids *out) { for (i64 i = 0, n = ix(r, 0, r->g->ncode); i < n; i++) b_node(r, out); }
fp_program *fp_build(const fp_gen *g, fp_read_fn read, void *user, char **diag) {
  fp_program *p = program_new(read, user); Ctx *c = p->c;
  int how = setjmp(c->jb);
  if (!how) {
    World *w = p->w = world_new(c); Rd r = {w, g, 0};
    if (nx(&r) != FP_GEN_VERSION) { r.i = 0; bad(&r); }
    for (i64 i = 0, n = ix(&r, 0, INT32_MAX); i < n; i++) {   /* the symbol table, in the parsed program's order */
      i64 len; const char *s = b_pool(&r, &len);
      if (intern(w, s, (int)len) != i) bad(&r);
    }
    for (i64 i = 0, n = ix(&r, 0, w->nsyms + 1); i < n; i++) w->syms[b_sym(&r)].ghost = 1;
    for (i64 i = 0, n = ix(&r, 0, w->nsyms + 1); i < n; i++) {
      Sym *y = &w->syms[b_sym(&r)]; i64 len; y->ubytes = (const uint8_t *)b_pool(&r, &len); y->ulen = len; y->has_unit = 1;
    }
    b_body(&r, &p->top); b_body(&r, &p->over);
    for (i64 i = 0, n = ix(&r, 0, g->ncode); i < n; i++) {
      GROW(w->xs, w->nxs, w->capxs); Extra *x = &w->xs[w->nxs]; memset(x, 0, sizeof *x); x->m = -1;
      if (ix(&r, 0, 2)) { x->kind = w->k_means; x->m = b_meaning(&r); x->w = w->ms[x->m].w; }
      else { x->kind = b_sym(&r); x->w = b_where(&r); x->t = b_toks(&r); }
      w->nxs++;
    }
    if (r.i != g->ncode) bad(&r);
    if (diag) *diag = NULL;
    return p;
  }
  if (diag) *diag = fatal_text(c, how);
  fp_program_free(p); return NULL;
}

/* ---------------------------------------------------------------- emitter: C source for fp_build
 * Writes the grammar above as one int64 table, with macros naming the token kinds, and one pool
 * string. A table, not calls: gcc compiles a big initializer in a fraction of the time a big
 * function takes. Strings equal to a symbol name share its pool bytes. */
typedef struct { World *w; Buf *b; Buf pool; i64 *soff; } Em;
static void puts_(Buf *b, const char *s) { put(b, s, strlen(s)); }
static int32_t find(World *w, const char *s, int n) {     /* intern without inserting: -1 if absent */
  u64 h = fnv(s, n);
  for (u64 j = h & (w->hcap - 1); w->htab[j] >= 0; j = (j + 1) & (w->hcap - 1)) {
    Sym *y = &w->syms[w->htab[j]];
    if (y->hash == h && y->len == n && !memcmp(y->name, s, (size_t)n)) return w->htab[j];
  }
  return -1;
}
static void e_n(Em *e, i64 v) {
  if (v == INT64_MIN) put(e->b, "INT64_MIN, ", 11); else putf(e->b, "%lld, ", (long long)v);
}
static void e_nl(Em *e, int ind) { put(e->b, "\n", 1); for (int i = 0; i < ind + 1; i++) put(e->b, "  ", 2); }
static i64 e_pool(Em *e, const void *d, i64 n) { i64 o = (i64)e->pool.n; if (n) put(&e->pool, d, (size_t)n); return o; }
static void e_where(Em *e, fp_where at) {
  int32_t f = at.file ? find(e->w, at.file, (int)strlen(at.file)) : -1;
  e_n(e, f); e_n(e, at.line);
}
static void e_toks(Em *e, fp_span t);
static void e_tok(Em *e, const fp_tok *x) {
  switch (x->k) {
    case FP_NUM: put(e->b, "N(", 2); break;
    case FP_POS: put(e->b, "P(", 2); break;
    case FP_ID: putf(e->b, "I(%d, %d), ", (int)x->sym, (int)x->local); return;
    case FP_OP: { int i = 0; while (OPS[i] != x->op) i++; putf(e->b, "O(%d), ", i); return; }
    case FP_STR: {
      int32_t s = find(e->w, x->p, (int)x->n);
      i64 o = s >= 0 ? e->soff[s] : e_pool(e, x->p, x->n);
      putf(e->b, "S(%lld, %lld), ", (long long)o, (long long)x->n); return;
    }
    default: {
      const fp_tok *g = x->p; putf(e->b, "G(%lld), ", (long long)x->n);
      for (i64 i = 0; i < x->n; i++) e_tok(e, &g[i]);
      return;
    }
  }
  if (x->v == INT64_MIN) put(e->b, "INT64_MIN), ", 12); else putf(e->b, "%lld), ", (long long)x->v);
}
static void e_toks(Em *e, fp_span t) { e_n(e, t.n); for (i64 i = 0; i < t.n; i++) e_tok(e, &t.t[i]); }
static void e_pat(Em *e, const fp_pat *p, int np) {
  e_n(e, np);
  for (int i = 0; i < np; i++) { e_n(e, p[i].lit); e_tok(e, &p[i].t); e_n(e, p[i].cap); e_n(e, p[i].cls); }
}
static void e_meaning(Em *e, const Meaning *m, int ind) {
  e_where(e, m->w);
  if (m->pat) { e_n(e, 1); e_pat(e, m->pat, m->np); } else e_n(e, 0);
  e_n(e, m->nl);
  for (i64 i = 0; i < m->nl; i++) { e_nl(e, ind + 1); e_toks(e, m->l[i]); }
}
static void e_body(Em *e, const int32_t *v, i64 n, int ind);
static void e_node(Em *e, int32_t id, int ind) {
  World *w = e->w; const fp_node *n = &w->nodes[id];
  static const char *const tag[] = {"FP_STMT, ", "FP_IF, ", "FP_RULE, ", "FP_SHAPE, "};
  e_nl(e, ind); put(e->b, tag[n->k], strlen(tag[n->k])); e_where(e, n->w);
  if (n->k == FP_STMT) { e_toks(e, n->t); return; }
  if (n->k == FP_IF) { e_toks(e, n->t); e_body(e, n->a, n->na, ind + 1); e_body(e, n->b, n->nb, ind + 1); return; }
  if (n->k == FP_RULE) {
    const fp_rule *r = &w->rules[n->id];
    e_pat(e, r->pat, r->np); e_n(e, r->na);
    for (int i = 0; i < r->na; i++) { e_nl(e, ind + 1); e_toks(e, r->arm[i].guard); e_body(e, r->arm[i].body, r->arm[i].nbody, ind + 2); }
    if (r->means >= 0) { e_nl(e, ind + 1); e_n(e, 1); e_meaning(e, &w->ms[r->means], ind + 1); } else e_n(e, 0);
    return;
  }
  const fp_shape *s = &w->shapes[n->id];
  e_n(e, s->nl);
  for (int i = 0; i < s->nl; i++) {
    const fp_sline *l = &s->l[i];
    e_nl(e, ind + 1); e_n(e, l->many); e_n(e, l->lo); e_n(e, l->hi); e_n(e, l->nn);
    for (int j = 0; j < l->nn; j++) { e_n(e, l->nots[j].has); e_pat(e, l->nots[j].pat, l->nots[j].np); }
    e_pat(e, l->pat, l->np);
  }
  e_nl(e, ind + 1); e_toks(e, s->guard); e_body(e, s->body, s->nbody, ind + 1);
}
static void e_body(Em *e, const int32_t *v, i64 n, int ind) { e_n(e, n); for (i64 i = 0; i < n; i++) e_node(e, v[i], ind); }
static void e_comment(Buf *b, const char *s) {   /* s in a comment, ASCII and without its end */
  for (size_t i = 0; s[i]; i++) {
    unsigned char c = (unsigned char)s[i];
    if (c < 0x20 || c >= 0x7f || (c == '/' && i && s[i - 1] == '*')) putf(b, "\\x%02x", c); else put(b, s + i, 1);
  }
}
fp_result fp_emit_code(fp_program *p, const char *src) {
  World *w = p->w; Buf code = {0};
  Em e; memset(&e, 0, sizeof e); e.w = w; e.b = &code; e.soff = xrealloc(NULL, sizeof *e.soff * (size_t)(w->nsyms + 1));
  e_n(&e, FP_GEN_VERSION); e_n(&e, w->nsyms);
  for (int32_t s = 0; s < w->nsyms; s++) {
    if (s % 8 == 0) e_nl(&e, 0);
    e.soff[s] = e_pool(&e, w->syms[s].name, w->syms[s].len); e_n(&e, e.soff[s]); e_n(&e, w->syms[s].len);
  }
  int32_t ng = 0, nu = 0;
  for (int32_t s = 0; s < w->nsyms; s++) { ng += w->syms[s].ghost != 0; nu += w->syms[s].has_unit != 0; }
  e_nl(&e, 0); e_n(&e, ng);
  for (int32_t s = 0; s < w->nsyms; s++) if (w->syms[s].ghost) e_n(&e, s);
  e_nl(&e, 0); e_n(&e, nu);
  for (int32_t s = 0; s < w->nsyms; s++) if (w->syms[s].has_unit) { e_n(&e, s); e_n(&e, e_pool(&e, w->syms[s].ubytes, w->syms[s].ulen)); e_n(&e, w->syms[s].ulen); }
  e_nl(&e, 0); e_body(&e, p->top.d, p->top.n, 0);
  e_nl(&e, 0); e_body(&e, p->over.d, p->over.n, 0);
  e_nl(&e, 0); e_n(&e, w->nxs);
  for (int32_t i = 0; i < w->nxs; i++) {
    const Extra *x = &w->xs[i]; e_nl(&e, 0);
    if (x->m >= 0) { e_n(&e, 1); e_meaning(&e, &w->ms[x->m], 0); }
    else { e_n(&e, 0); e_n(&e, x->kind); e_where(&e, x->w); e_toks(&e, x->t); }
  }
  Buf b = {0};
  puts_(&b, "/* The model of "); e_comment(&b, src); puts_(&b, ", generated by `fiat-c --emit-code`. Do not edit.\n");
  puts_(&b,
    " *\n"
    " * fiat_gen_program(read, user, diag) gives the program as fp_parse would before linking:\n"
    " * fp_render dumps it, fp_run assembles it (ports/c/include/fiatport.h). FIAT_GEN_NAME renames\n"
    " * the function. CODE follows the grammar in ports/c/src/fiatport.c (\"builder\"); POOL holds\n"
    " * symbol names, strings and unit images, addressed by offset and length. */\n"
    "#include \"fiatport.h\"\n\n"
    "#ifndef FIAT_GEN_NAME\n#define FIAT_GEN_NAME fiat_gen_program\n#endif\n"
    "#define I(sym, local) FP_ID, sym, local\n#define O(op) FP_OP, op\n#define N(v) FP_NUM, v\n#define P(v) FP_POS, v\n"
    "#define S(off, len) FP_STR, off, len\n#define G(n) FP_GRP, n\n\n"
    "static const char POOL[] =");
  for (size_t i = 0; i < e.pool.n || !i; i++) {   /* octal escapes are always three digits, so a split never joins them */
    if (i % 96 == 0) puts_(&b, i ? "\"\n  \"" : "\n  \"");
    if (i == e.pool.n) break;
    unsigned char c = (unsigned char)e.pool.d[i];
    if (c < 0x20 || c >= 0x7f || c == '"' || c == '\\' || c == '?') putf(&b, "\\%03o", c); else put(&b, &e.pool.d[i], 1);
  }
  puts_(&b, "\";\n\nstatic const int64_t CODE[] = {");
  put(&b, code.d, code.n);
  puts_(&b, "\n};\n\nstatic const fp_gen GEN = {CODE, sizeof CODE / sizeof *CODE, POOL, sizeof POOL - 1};\n"
            "fp_program *FIAT_GEN_NAME(fp_read_fn read, void *user, char **diag) { return fp_build(&GEN, read, user, diag); }\n");
  free(code.d); free(e.pool.d); free(e.soff);
  fp_result r; memset(&r, 0, sizeof r); r.ok = 1; r.size = (int64_t)b.n; r.data = (uint8_t *)b.d;
  return r;
}
