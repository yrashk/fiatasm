/* fiat0.c - Fiat stage 0: the bootstrap. One file, C99, libc only.
 *     cc -O2 -o fiat0 seed/fiat0.c      fiat0 [--with RULES.fi]... IN.fi OUT [ARG...]
 * Implements SPEC 1-6, 10.2 (use/bytes), and --with / with "path" – pure bootstrap.
 * Self-hosted Fiat (src/fiat-*.fi, build/fiat) is the independent implementation with tracing; tests compare them byte for byte. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <sys/stat.h>
typedef int64_t i64; typedef uint64_t u64;

/* ---------------------------------------------------------------- memory: P lives for ever, S for one cell */
typedef struct { char *p; size_t left; char *base; size_t cap; } Arena;
static Arena P, S;
static void *grab(Arena *a, size_t n) {
  n = (n + 15) & ~(size_t)15;
  if (n > a->left) {
    size_t c = n > (1u << 20) ? n : (1u << 20);
    char *b = malloc(c + 16); if (!b) { fputs("fiat: out of memory\n", stderr); exit(2); }
    *(char **)b = a->base; a->base = b; a->p = b + 16; a->left = a->cap = c;   /* chunks are chained */
  }
  void *r = a->p; a->p += n; a->left -= n; return memset(r, 0, n);
}
static void wipe(Arena *a) {          /* keep the newest chunk */
  if (!a->base) return;
  for (char *b = *(char **)a->base; b;) { char *n = *(char **)b; free(b); b = n; }
  *(char **)a->base = 0; a->p = a->base + 16; a->left = a->cap;
}
#define NEW(a, T, n) ((T *)grab(&(a), sizeof(T) * (size_t)(n)))
typedef struct { char *d; size_t n, cap; } Buf;
static void put(Buf *b, const void *d, size_t n) {
  if (b->n + n > b->cap) { b->cap = (b->n + n) * 2 + 64; b->d = realloc(b->d, b->cap); if (!b->d) exit(2); }
  memcpy(b->d + b->n, d, n); b->n += n;
}

/* ---------------------------------------------------------------- symbols, tokens, values */
typedef struct Sym Sym; typedef struct Tok Tok; typedef struct Rule Rule; typedef struct Node Node; typedef struct Shape Shape;
enum { NUM, STR, ID, OP, POS, GRP };
typedef struct { Tok *t; int n; } Span;
struct Tok { int k, n; i64 v; union { Sym *s; const char *b; Tok *g; } u; };   /* n: STR length, GRP count, or rewritten local ID */
enum { UNK, INT, BYTES };
typedef struct { int st, k; i64 v; const char *b; Sym *cls; } Val;
struct Sym {
  char *name; int len; u64 hash; Sym *next;
  Val val, old; int round;                       /* the decree. round = when it was made; readable this round and the next */
  Rule *rules, *over; int rround;           /* rules under this head, newest first */
  int ghost, capd; Val gval, glast; int ground, gflow;   /* ghost register; capd: a capture of the rule being parsed */
  int floor;                                /* when the symbol names an invocation path */
  char *file; i64 filen; int loaded;        /* when the symbol names a file */
  char *ubytes; i64 ulen; int has_unit;     /* when the symbol names a `use` unit */
};
static Sym *tab[1 << 14];
static Sym *intern(const char *s, int n) {
  u64 h = 14695981039346656037u; for (int i = 0; i < n; i++) h = (h ^ (unsigned char)s[i]) * 1099511628211u;
  Sym **b = &tab[h & ((1 << 14) - 1)];
  for (Sym *x = *b; x; x = x->next) if (x->hash == h && x->len == n && !memcmp(x->name, s, (size_t)n)) return x;
  Sym *x = NEW(P, Sym, 1); x->name = NEW(P, char, n + 1); memcpy(x->name, s, (size_t)n);
  x->len = n; x->hash = h; x->next = *b; return *b = x;
}
static Sym *sy(const char *s) { return intern(s, (int)strlen(s)); }
static int many(Sym *s) { return s->len > 3 && !strcmp(s->name + s->len - 3, "..."); }
typedef struct { const char *file; int line; } Where;

static Buf errs; static Where at;           /* diagnostics of this round */
static void say(Buf *b, const char *f, ...) { char t[1024]; va_list a; va_start(a, f); int n = vsnprintf(t, sizeof t, f, a); va_end(a); put(b, t, (size_t)(n < 1023 ? n : 1023)); }
#define ERR(...) (say(&errs, "%s:%d: ", at.file, at.line), say(&errs, __VA_ARGS__), say(&errs, "\n"))
static void die(Where w, const char *m) { if (w.file) fprintf(stderr, "fiat: %s:%d: %s\n", w.file, w.line, m); else fprintf(stderr, "fiat: %s\n", m); exit(1); }

static Sym *k_end, *k_else, *k_if, *k_rule, *k_let, *k_emit, *k_fill, *k_org, *k_assert, *k_ghost, *k_next, *k_include, *k_with, *k_use, *k_as, *k_bytes, *k_known, *k_has, *k_last, *k_fits, *k_len, *k_byteat, *k_file, *k_arg,
  *o_arrow, *o_bar, *o_colon, *o_comma, *o_lb, *o_rb, *o_lp, *o_rp, *o_dollar, *o_eq, *o_q, *o_at, *o_minus, *o_tilde, *o_bang;
static char **src_overs; static int nsrc_overs, cap_src_overs, loading_overlay;
static void load_unit(const char *path, Sym *prefix, int depth, Where w);
static int is(Tok t, int k, Sym *s) { return t.k == k && t.u.s == s; }
static int sameT(Tok *a, int n, Tok *b, int m, Sym *exclude) {
  if (n != m) return 0;
  for (int i = 0; i < n; i++) {
    if (a[i].k != b[i].k) return 0;
    switch (a[i].k) {
      case NUM: case POS: if (a[i].v != b[i].v) return 0; break;
      case ID: if (a[i].u.s != b[i].u.s) return 0; break;
      case OP: if (a[i].u.s != b[i].u.s || a[i].u.s == exclude) return 0; break;
      case STR: if (a[i].n != b[i].n || memcmp(a[i].u.b, b[i].u.b, (size_t)a[i].n)) return 0; break;
      case GRP: if (!sameT(a[i].u.g, a[i].n, b[i].u.g, b[i].n, exclude)) return 0; break;
    }
  }
  return 1;
}

/* ---------------------------------------------------------------- source */
typedef struct { Span t; Where w; } Line;
static Line *L; static int nL, capL;
static char *slurp(const char *path, i64 *n) {
  FILE *f = fopen(path, "rb"); if (!f) return 0;
  Buf b = {0}; char t[65536]; size_t k; while ((k = fread(t, 1, sizeof t, f)) > 0) put(&b, t, k);
  if (ferror(f)) { fclose(f); free(b.d); return 0; }
  fclose(f); put(&b, "", 1); *n = (i64)b.n - 1; return b.d;
}
static int idc(int c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '_' || c == '.'; }
static int hexv(int c) { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : 99; }
static Span lex(const char *s, const char *e, Where w) {
  Tok *o = NEW(P, Tok, e - s + 1); int n = 0;
  while (s < e) {
    unsigned char c = (unsigned char)*s;
    if (c == ' ' || c == '\t' || c == '\r') { s++; continue; }
    if (c == ';') break;
    Tok t = {0}; const char *b = s;
    if (c >= '0' && c <= '9') {
      int base = 10; const char *d = s;
      if (c == '0' && s + 2 < e + 0 && (s[1] | 32) == 'x' && (hexv(s[2]) < 16 || s[2] == '_')) base = 16, d = s + 2;
      else if (c == '0' && s + 2 < e + 0 && (s[1] | 32) == 'b' && (s[2] == '0' || s[2] == '1' || s[2] == '_')) base = 2, d = s + 2;
      u64 v = 0; while (d < e && (*d == '_' || hexv(*d) < base)) { if (*d != '_') v = v * (u64)base + (u64)hexv(*d); d++; }
      t.k = NUM; t.v = (i64)v; s = d;
    } else if (idc(c)) { while (s < e && idc((unsigned char)*s)) s++; t.k = ID; t.u.s = intern(b, (int)(s - b)); }
    else if (c == '"') {
      for (s++; s < e && *s != '"'; s++) {}
      if (s == e) die(w, "bad character '\"'");
      t.k = STR; t.u.b = b + 1; t.n = (int)(s - b - 1); s++;
    } else if (c == '\'' && s + 2 < e && s[1] != '\'' && s[2] == '\'') { t.k = NUM; t.v = (unsigned char)s[1]; s += 3; }
    else {
      static const char *two[] = {"=>", "<<", ">>", "==", "!=", "<=", ">="}; int l = 0;
      for (int i = 0; i < 7; i++) if (s + 1 < e && s[0] == two[i][0] && s[1] == two[i][1]) l = 2;
      if (!l && strchr("-+*/%&|^~!<>=()[],:$@#{}?", c)) l = 1;
      if (!l) die(w, "bad character");
      t.k = OP; t.u.s = intern(s, l); s += l;
    }
    o[n++] = t;
  }
  return (Span){o, n};
}
static void load(const char *path, int depth) {
  i64 n; char *d = slurp(path, &n); if (!d) { char m[600]; snprintf(m, sizeof m, "cannot read %s", path); die((Where){0, 0}, m); }
  if (depth > 64) die((Where){path, 1}, "include cycle");
  char *own = sy(path)->name; int line = 0, md = 0; /* md: if/end depth inside a skipped meaning, SPEC 15 */
  for (char *s = d, *e = d + n; s <= e;) {
    char *q = memchr(s, '\n', (size_t)(e - s)); if (!q) q = e;
    Where w = {own, ++line}; Span t = lex(s, q, w); s = q + 1;
    if (!t.n) continue;
    const char *h = t.t[0].k == ID ? t.t[0].u.s->name : "";
    if (md) { md += is(t.t[0], ID, k_if) - is(t.t[0], ID, k_end); continue; }
    if ((!strcmp(h, "means") || !strcmp(h, "state") || !strcmp(h, "slice")) && !(t.n == 2 && is(t.t[1], OP, o_colon))) { md = !strcmp(h, "means") && (t.n == 1 || is(t.t[t.n-1], OP, o_arrow)); continue; }
    if (is(t.t[0], OP, o_at)) { if (t.n < 2 || t.t[1].k != ID) die(w, "an annotation is @word ..."); continue; }
    if (is(t.t[0], ID, k_include)) {
      if (t.n != 2 || t.t[1].k != STR) die(w, "include \"path\"");
      char p[1024]; const char *sl = strrchr(path, '/'); int dl = t.t[1].u.b[0] == '/' || !sl ? 0 : (int)(sl - path + 1);
      snprintf(p, sizeof p, "%.*s%.*s", dl, path, t.t[1].n, t.t[1].u.b); load(p, depth + 1); continue;
    }
    if (is(t.t[0], ID, k_use) && t.n >= 2 && t.t[1].k == STR) {
      if (t.n != 4 || !is(t.t[2], ID, k_as) || t.t[3].k != ID) die(w, "use \"path\" as NAME");
      char p[1024]; const char *sl = strrchr(path, '/'); int dl = t.t[1].u.b[0] == '/' || !sl ? 0 : (int)(sl - path + 1);
      snprintf(p, sizeof p, "%.*s%.*s", dl, path, t.t[1].n, t.t[1].u.b); load_unit(p, t.t[3].u.s, depth + 1, w); continue;
    }
    if (nL == capL) L = realloc(L, sizeof *L * (size_t)(capL = capL * 2 + 256));
    L[nL++] = (Line){t, w};
  }
  if (md) die((Where){own, line}, "means without end");
}

/* ---------------------------------------------------------------- blocks */
typedef struct { Node *n; int c, cap; } Nodes;
typedef struct { int lit; Tok t; Sym *cap, *cls; } Pat;
typedef struct { Span guard; Nodes body; } Arm;
struct Rule { Pat *pat; int np, na; Arm *arm; Rule *older; int over; };
typedef struct Not { Sym *has; Pat *pat; int np; struct Not *next; } Not;
typedef struct { Sym *many; int lo, hi; Not *nots; Pat *pat; int np; } SLine;      /* hi < 0: a block, balanced */
struct Shape { SLine *l; int nl; Span guard; Nodes body; Shape *older; };
enum { STMT, IF, RULE, SHAPE };
struct Node { int k; Span t; Nodes a, b; Rule *r; Shape *sh; Where w; };
static Node *add(Nodes *v, Node n) {
  if (v->c == v->cap) v->n = realloc(v->n, sizeof(Node) * (size_t)(v->cap = v->cap * 2 + 4));
  if (n.k == STMT && n.t.n > 1 && is(n.t.t[0], ID, k_ghost) && n.t.t[1].k == ID && !n.t.t[1].u.s->capd) n.t.t[1].u.s->ghost = 1;
  v->n[v->c] = n; return &v->n[v->c++];
}
static Pat *pattern(Span t, int *np, Where w) {
  if (!t.n || t.t[0].k != ID) die(w, "a rule begins with a word");
  Pat *p = NEW(P, Pat, t.n); int n = 0; p[n++] = (Pat){1, t.t[0], 0, 0};
  for (int i = 1; i < t.n; i++) {
    Tok x = t.t[i];
    if (x.k == ID) {
      Pat q = {0, x, x.u.s, 0};
      if (i + 2 < t.n && is(t.t[i+1], OP, o_colon) && t.t[i+2].k == ID) { q.cls = t.t[i+2].u.s; i += 2; }
      p[n++] = q;
    } else if (x.k == STR) { Tok y = {0}; y.k = ID; y.u.s = intern(x.u.b, x.n); p[n++] = (Pat){1, y, 0, 0}; }
    else p[n++] = (Pat){1, x, 0, 0};
  }
  *np = n; return p;
}
static void capmark(Pat *p, int n, Sym *many, int on) { for (int i = 0; i < n; i++) if (!p[i].lit) p[i].cap->capd = on; if (many) many->capd = on; }   /* SPEC 5.2: a capture after `ghost` is not a ghost */
static int find(Span t, Sym *op) { for (int i = 0; i < t.n; i++) if (is(t.t[i], OP, op)) return i; return -1; }
static Span cut(Span t, int a, int b) { return (Span){t.t + a, b > a ? b - a : 0}; }
static int at_end(int p) { return p < nL && L[p].t.n == 1 && is(L[p].t.t[0], ID, k_end); }
static int begins(int p, int k, Sym *s) { return p < nL && is(L[p].t.t[0], k, s); }
static int parse(Nodes *out, int p, int inner) {
  while (p < nL) {
    Span t = L[p].t; Where w = L[p].w; Tok h = t.t[0];
    if (inner && (is(h, ID, k_end) || is(h, ID, k_else) || is(h, OP, o_bar))) return p;
    if (!inner && !loading_overlay && is(h, ID, k_with)) {
      if (t.n != 2 || t.t[1].k != STR) die(w, "with \"path\"");
      char fp[1024]; const char *sl = w.file ? strrchr(w.file, '/') : 0;
      int dl = t.t[1].u.b[0] == '/' || !sl ? 0 : (int)(sl - w.file + 1);
      snprintf(fp, sizeof fp, "%.*s%.*s", dl, w.file ? w.file : "", t.t[1].n, t.t[1].u.b);
      char *cp = NEW(P, char, strlen(fp) + 1); strcpy(cp, fp);
      if (nsrc_overs == cap_src_overs) src_overs = realloc(src_overs, sizeof *src_overs * (size_t)(cap_src_overs = cap_src_overs * 2 + 16));
      src_overs[nsrc_overs++] = cp; p++; continue;
    }
    if (is(h, ID, k_if)) {
      Node n = {0}; n.k = IF; n.t = cut(t, 1, t.n); n.w = w; p = parse(&n.a, p + 1, 1);
      if (begins(p, ID, k_else)) p = parse(&n.b, p + 1, 1);
      if (!at_end(p)) die(w, "block has no end");
      p++; add(out, n);
    } else if (is(h, ID, k_rule)) {
      Node n = {0}; n.w = w; int a = find(t, o_arrow);
      if (t.n == 1) {
        int q = p + 1; while (q < nL && !begins(q, OP, o_arrow)) q++;
        if (q == nL) die(w, "shape has no =>");
        Shape *s = NEW(P, Shape, 1); s->nl = q - p - 1; s->l = NEW(P, SLine, s->nl + 1);
        int raw = s->nl; s->nl = 0;
        for (int i = 0; i < raw; i++) {
          Span x = L[p+1+i].t; Where xw = L[p+1+i].w; SLine *l = &s->l[s->nl], *pv = s->nl ? l - 1 : 0;
          if (x.t[0].k == ID && many(x.t[0].u.s)) {
            l->many = x.t[0].u.s; l->hi = -1;
            if (x.n == 4 && x.t[1].k == NUM && is(x.t[2], OP, o_comma) && x.t[3].k == NUM && x.t[1].v >= 0 && x.t[1].v <= x.t[3].v) { l->lo = (int)x.t[1].v; l->hi = x.t[3].v > 1 << 24 ? 1 << 24 : (int)x.t[3].v; }
            else if (x.n != 1) die(xw, "a gap is NAME... MIN, MAX");
          } else if (is(x.t[0], OP, o_bang)) {
            if (!pv || !pv->many || pv->hi < 0) die(xw, "! follows a gap");
            Not *q = NEW(P, Not, 1); q->next = pv->nots; pv->nots = q;
            if (x.n == 3 && is(x.t[1], ID, k_has) && x.t[2].k == ID) q->has = x.t[2].u.s;
            else if (x.n == 3 && x.t[1].k == ID && is(x.t[2], OP, o_colon)) { q->pat = NEW(P, Pat, 2); q->np = 2; q->pat[0] = (Pat){0, x.t[1], x.t[1].u.s, 0}; q->pat[1] = (Pat){1, x.t[2], 0, 0}; }
            else q->pat = pattern(cut(x, 1, x.n), &q->np, xw);
            continue;
          }
          else if (x.n == 2 && x.t[0].k == ID && is(x.t[1], OP, o_colon)) { l->pat = NEW(P, Pat, 2); l->np = 2; l->pat[0] = (Pat){0, x.t[0], x.t[0].u.s, 0}; l->pat[1] = (Pat){1, x.t[1], 0, 0}; }
          else l->pat = pattern(x, &l->np, xw);
          if (pv && l->many && pv->many) die(xw, "two open runs in a row");
          s->nl++;
        }
        if (!s->nl || s->l[0].many || s->l[s->nl-1].many) die(w, "a shape begins and ends with a statement");
        Span g = L[q].t; if (g.n > 1) { if (!is(g.t[1], ID, k_if)) die(w, "expected => or => if E"); s->guard = cut(g, 2, g.n); }
        for (int i = 0; i < s->nl; i++) capmark(s->l[i].pat, s->l[i].np, s->l[i].many, 1);
        p = parse(&s->body, q + 1, 1); if (!at_end(p)) die(w, "block has no end");
        for (int i = 0; i < s->nl; i++) capmark(s->l[i].pat, s->l[i].np, s->l[i].many, 0);
        p++; n.k = SHAPE; n.sh = s; add(out, n); continue;
      }
      Rule *r = n.r = NEW(P, Rule, 1); n.k = RULE; Node one = {0}; one.w = w;
      if (a >= 0) {
        r->pat = pattern(cut(t, 1, a), &r->np, w); r->arm = NEW(P, Arm, 1); r->na = 1; capmark(r->pat, r->np, 0, 1);
        one.t = cut(t, a + 1, t.n); add(&r->arm[0].body, one); p++;
      } else {
        r->pat = pattern(cut(t, 1, t.n), &r->np, w); p++; capmark(r->pat, r->np, 0, 1);
        int cap = 0, d = 0; for (int q = p; q < nL; q++) { if (begins(q, ID, k_if)) d++; else if (at_end(q)) { if (!d) break; d--; } else if (!d && begins(q, OP, o_bar)) cap++; }
        r->arm = NEW(P, Arm, cap + 1);
        if (!begins(p, OP, o_bar)) { p = parse(&r->arm[0].body, p, 1); r->na = 1; }
        else while (begins(p, OP, o_bar)) {
          Arm *m = &r->arm[r->na++]; Span x = L[p].t; int b = find(x, o_arrow);
          if (b >= 0) { m->guard = cut(x, 1, b); one.w = L[p].w; one.t = cut(x, b + 1, x.n); add(&m->body, one); p++; }
          else { m->guard = cut(x, 1, x.n); p = parse(&m->body, p + 1, 1); }
        }
        if (!at_end(p)) die(w, "block has no end");
        p++;
      }
      capmark(r->pat, r->np, 0, 0); add(out, n);
    } else if (is(h, ID, k_end) || is(h, ID, k_else)) die(w, h.u.s == k_end ? "stray end" : "stray else");
    else { Node n = {0}; n.t = t; n.w = w; add(out, n); p++; }
  }
  return p;
}

/* ---------------------------------------------------------------- the world */
static int round_, changed, moved, ndecreed, flow, last_ndecreed;
static i64 pos, org; static int has_org;
static Sym *scope; static Buf out; static Shape *shapes, *overshapes;
static char **args; static int nargs;
static int cell, count_; static const char *dyn; static Rule *under;

typedef struct Item { Node *n; struct Cap *caps; int hasd; i64 d; const char *path; } Item;
typedef struct Cap { Sym *name; Span t; Item *items; int ni; struct Cap *next; } Cap;
static Cap *lookup(Cap *c, Sym *s) { for (; c; c = c->next) if (c->name == s) return c; return 0; }
static Cap *bind(Cap *c, Sym *s, Span t) { Cap *x = NEW(S, Cap, 1); x->name = s; x->t = t; x->next = c; return x; }
static const char *sub(const char *p, int n) { char b[4096]; int l = snprintf(b, sizeof b, "%s.%d", p, n); if (l >= (int)sizeof b) die(at, "rules nest too deep"); char *r = NEW(S, char, l + 1); memcpy(r, b, (size_t)l + 1); return r; }

static int sameV(Val a, Val b) { return a.st == b.st && a.k == b.k && a.v == b.v && a.cls == b.cls && (a.st != BYTES || a.b == b.b || !memcmp(a.b, b.b, (size_t)a.v)); }
static void decree(Sym *s, i64 v, int k, Sym *cls) {
  Val n = {INT, k, v, 0, cls};
  if (s->round == round_) { ERR("%s decreed twice", s->name); s->val = n; return; }   /* the later one stands until a round without this */
  s->old = s->round == round_ - 1 ? s->val : (Val){0};
  s->val = n; s->round = round_; ndecreed++;
}
/* ghost memory */
typedef struct G { Sym *s; i64 i; Val v, last; int round; struct G *next; } G;
static G *gtab[4096];
static G *cellof(Sym *s, i64 i) {
  G **b = &gtab[(s->hash ^ (u64)i * 1099511628211u) & 4095];
  for (G *g = *b; g; g = g->next) if (g->s == s && g->i == i) return g;
  G *g = NEW(P, G, 1); g->s = s; g->i = i; g->next = *b; return *b = g;
}
static Val greg(Sym *s) { return s->ground == round_ && s->gflow == flow ? s->gval : (Val){0}; }
static Val gmem(Sym *s, i64 i) { G *g = cellof(s, i); return g->round == round_ ? g->v : (Val){0}; }
static Val name(Sym *s) { return s->ghost ? greg(s) : s->round && s->round >= round_ - 1 ? s->val : (Val){0}; }

/* ---------------------------------------------------------------- expressions */
static Val eval(Span t);
static Val I(i64 v, int k) { return (Val){INT, k, v, 0, 0}; }
static int num(Val v, i64 *o) { if (v.st != INT) return 0; *o = v.v; return 1; }
static int prec(Tok t) {
  if (t.k != OP) return 0;
  const char *s = t.u.s->name; int two = s[1] != 0;
  switch (s[0]) {
    case '=': return two && s[1] == '=' ? 1 : 0;
    case '!': return two ? 1 : 0;
    case '<': case '>': return two && s[1] != '=' ? 5 : 1;
    case '|': return 2; case '^': return 3; case '&': return 4; case '+': case '-': return 6; case '*': case '/': case '%': return 7;
  }
  return 0;
}
typedef struct { Span t; int p; } Ex;
static int peek(Ex *x, Sym *op) { return x->p < x->t.n && is(x->t.t[x->p], OP, op); }
static Val expr(Ex *x, int lv);
static void close_(Ex *x, Sym *op) { if (!peek(x, op)) ERR("missing %s", op->name); x->p++; }
static Val atom(Ex *x) {
  if (x->p >= x->t.n) { ERR("expression ends early"); return (Val){0}; }
  Tok t = x->t.t[x->p++]; i64 v, n; Val a, b = {0};
  switch (t.k) {
    case NUM: return I(t.v, 0);
    case STR: return (Val){BYTES, 0, t.n, t.u.b, 0};
    case POS: return I(t.v, 1);
    case GRP: return eval((Span){t.u.g, t.n});
    case OP:
      if (t.u.s == o_lp) { a = expr(x, 1); close_(x, o_rp); return a; }
      if (t.u.s == o_minus || t.u.s == o_tilde || t.u.s == o_bang) {
        if (!num(atom(x), &v)) return (Val){0};
        return I(t.u.s == o_minus ? (i64)(0 - (u64)v) : t.u.s == o_tilde ? ~v : !v, 0);
      }
      break;
    case ID: {
      Sym *s = t.u.s;
      if (peek(x, o_lp) && (s == k_known || s == k_last)) {
        x->p++; Tok nm = x->p < x->t.n ? x->t.t[x->p] : t; x->p++;
        if (nm.k != ID || !nm.u.s->ghost) { while (x->p < x->t.n && !peek(x, o_rp)) x->p++; x->p++; return s == k_known ? I(0, 0) : (Val){0}; }
        if (peek(x, o_lb)) {
          x->p++; i64 i = 0; int ok = num(expr(x, 1), &i); x->p++; x->p++; if (!ok) return s == k_known ? I(0, 0) : (Val){0};
          a = s == k_known ? gmem(nm.u.s, i) : cellof(nm.u.s, i)->last;
        } else { x->p++; a = s == k_known ? greg(nm.u.s) : nm.u.s->glast; }
        if (s == k_known) return I(a.st != UNK, 0);
        a.cls = 0; return a;
      }
      if (peek(x, o_lp) && s == k_bytes) {
        x->p++; Tok nm = x->p < x->t.n ? x->t.t[x->p] : t; x->p++; close_(x, o_rp);
        if (nm.k != ID || !nm.u.s->has_unit) return (Val){0};
        return (Val){BYTES, 0, nm.u.s->ulen, nm.u.s->ubytes, 0};
      }
      if (peek(x, o_lp) && (s == k_fits || s == k_len || s == k_byteat || s == k_file || s == k_arg)) {
        x->p++; a = expr(x, 1); if (peek(x, o_comma)) { x->p++; b = expr(x, 1); }
        close_(x, o_rp);
        if (s == k_fits) { if (!num(a, &n) || !num(b, &v)) return (Val){0}; return I(n >= 64 || (n > 0 && v >= -((i64)1 << (n-1)) && v < (i64)1 << (n-1)), 0); }
        if (s == k_byteat) {
          if (a.st != BYTES || !num(b, &n) || n < 0 || n >= a.v) return (Val){0};
          return I((unsigned char)a.b[n], 0);
        }
        if (s == k_len) return a.st == BYTES ? I(a.v, 0) : (Val){0};
        if (s == k_arg) { if (!num(a, &n)) return (Val){0}; const char *r = n >= 0 && n < nargs ? args[n] : ""; return (Val){BYTES, 0, (i64)strlen(r), r, 0}; }
        if (a.st != BYTES) return (Val){0};
        Sym *f = intern(a.b, (int)a.v);
        if (!f->loaded) { f->file = slurp(f->name, &f->filen); f->loaded = 1; }
        if (!f->file) { ERR("cannot read %s", f->name); return (Val){0}; }
        return (Val){BYTES, 0, f->filen, f->file, 0};
      }
      if (s->ghost && peek(x, o_lb)) { x->p++; int ok = num(expr(x, 1), &v); x->p++; a = ok ? gmem(s, v) : (Val){0}; }
      else a = name(s);
      a.cls = 0; return a;
    }
  }
  ERR("unexpected %s", t.u.s->name); return (Val){0};
}
static Val binary(Sym *op, int pr, Val a, Val b) {
  if (a.st != INT || b.st != INT) return (Val){0};
  i64 x = a.v, y = b.v; const char *s = op->name;
  if (*s == '+' && a.k + b.k <= 1) return I((i64)((u64)x + (u64)y), a.k + b.k);
  if (*s == '-' && a.k >= b.k) return I((i64)((u64)x - (u64)y), a.k - b.k);
  switch (pr) {
    case 1: return I(*s == '=' ? x == y : *s == '!' ? x != y : *s == '<' ? (s[1] ? x <= y : x < y) : (s[1] ? x >= y : x > y), 0);
    case 2: return I(x | y, 0); case 3: return I(x ^ y, 0); case 4: return I(x & y, 0);
    case 5: if (y < 0 || y > 63) { ERR("shift out of range"); return (Val){0}; } return I(*s == '<' ? (i64)((u64)x << y) : x >> y, 0);
    case 6: return I(*s == '+' ? (i64)((u64)x + (u64)y) : (i64)((u64)x - (u64)y), 0);
  }
  if (*s == '*') return I((i64)((u64)x * (u64)y), 0);
  if (!y) { ERR("division by zero"); return (Val){0}; }
  if (y == -1) return I(*s == '/' ? (i64)(0 - (u64)x) : 0, 0);
  return I(*s == '/' ? x / y : x % y, 0);
}
static Val expr(Ex *x, int lv) {
  Val a = atom(x);
  while (x->p < x->t.n) {
    Tok t = x->t.t[x->p]; int p = prec(t); if (!p || p < lv) break;
    x->p++; Val b = expr(x, p + 1); a = binary(t.u.s, p, a, b);
  }
  return a;
}
static Val eval(Span t) { Ex x = {t, 0}; Val v = expr(&x, 1); if (x.p != t.n) ERR("trailing tokens"); return v; }
/* one comma-separated item; *i moves past it */
static Span item(Span t, int *i) {
  int a = *i, d = 0;
  for (; *i < t.n; ++*i) {
    Tok x = t.t[*i]; if (x.k != OP) continue;
    if (x.u.s == o_lp || x.u.s == o_lb) d++;
    if (x.u.s == o_rp || x.u.s == o_rb) d--;
    if (x.u.s == o_comma && !d) break;
  }
  Span r = cut(t, a, *i); ++*i; return r;
}

/* ---------------------------------------------------------------- patterns */
static int match(Pat *p, int np, Tok *t, int nt, Cap **caps) {
  if (!np) return !nt;
  if (!nt) return 0;
  if (p->lit) return sameT(t, 1, &p->t, 1, 0) && match(p + 1, np - 1, t + 1, nt - 1, caps);
  Cap *was = *caps;
  if (p->cls) {
    if (t->k != ID) return 0;
    Val v = name(t->u.s); if (v.st == UNK || v.cls != p->cls) return 0;
    *caps = bind(was, p->cap, (Span){t, 1});
    if (match(p + 1, np - 1, t + 1, nt - 1, caps)) return 1;
    *caps = was; return 0;
  }
  for (int e = 0, d = 0; e < nt;) {
    Tok x = t[e];
    if (x.k == OP) {
      if (x.u.s == o_lp || x.u.s == o_lb) d++;
      else if (x.u.s == o_rp || x.u.s == o_rb) { if (!d--) return 0; }
      else if (x.u.s == o_comma && !d) return 0;
    }
    e++;
    if (!d) { *caps = bind(was, p->cap, (Span){t, e}); if (match(p + 1, np - 1, t + e, nt - e, caps)) return 1; *caps = was; }
  }
  return 0;
}
/* a statement with its captures, $ and .locals put in */
static int edge(Tok t) { return t.k == OP && (t.u.s == o_comma || t.u.s == o_lb || t.u.s == o_rb); }
static Span inst(Span t, Cap *caps, int hasd, i64 d, const char *path) {
  Tok *o = NEW(S, Tok, t.n + 1); int extra = 0;
  for (int i = 0; i < t.n; i++) {
    Tok x = t.t[i]; Cap *c;
    if (x.k == ID && !many(x.u.s) && (c = lookup(caps, x.u.s)) && !c->items) {
      if (c->t.n == 1) x = c->t.t[0]; else { x = (Tok){0}; x.k = GRP; x.n = c->t.n; x.u.g = c->t.t; extra += x.n; }
    } else if (x.k == OP && x.u.s == o_dollar && hasd) { x = (Tok){0}; x.k = POS; x.v = d; }
    else if (x.k == ID && x.u.s->name[0] == '.') {
      char b[4400]; int l = *path ? snprintf(b, sizeof b, "~%d%s%s", cell, path, x.u.s->name) : snprintf(b, sizeof b, "%s%s", scope->name, x.u.s->name);
      x.u.s = intern(b, l); x.n = 1;
    }
    o[i] = x;
  }
  if (!extra) return (Span){o, t.n};
  Tok *r = NEW(S, Tok, t.n + extra); int n = 0;
  for (int i = 0; i < t.n; i++) {
    if (o[i].k == GRP && (i < 2 || edge(o[i-1])) && (i + 1 == t.n || edge(o[i+1]))) for (int j = 0; j < o[i].n; j++) r[n++] = o[i].u.g[j];
    else r[n++] = o[i];
  }
  return (Span){r, n};
}

/* ---------------------------------------------------------------- execution */
static void run(Item *it, int n, int depth);
static void seq(Nodes v, Cap *caps, i64 d, const char *path, int depth) {
  Item *it = NEW(S, Item, v.c + 1);
  for (int i = 0; i < v.c; i++) it[i] = (Item){&v.n[i], caps, 1, d, path};
  run(it, v.c, depth);
}
typedef struct { Shape *s; Cap *caps; int used; } Win;
static Span line_(Item *i) { return i->n->k == STMT ? inst(i->n->t, i->caps, i->hasd, i->d, i->path) : (Span){0, -1}; }
static int hit(SLine *l, Span t, Cap **c) { return t.n > 0 && match(l->pat, l->np, t.t, t.n, c); }
static int agree(Cap *caps, Cap *m, Sym *exclude) {
  for (; m; m = m->next) { Cap *h = lookup(caps, m->name); if (h && (h->items || !sameT(h->t.t, h->t.n, m->t.t, m->t.n, exclude))) return 0; }
  return 1;
}
static int mentions(Span t, Span w) {
  for (int i = 0; i < t.n; i++) {
    if (t.t[i].k == GRP && mentions((Span){t.t[i].u.g, t.t[i].n}, w)) return 1;
    if (i + w.n <= t.n && sameT(t.t + i, w.n, w.t, w.n, 0)) return 1;
    if (w.n == 1 && t.t[i].k == ID && w.t[0].k == ID) {   /* two spellings of one register */
      Val a = name(t.t[i].u.s), b = name(w.t[0].u.s);
      if (a.st == INT && b.st == INT && a.cls && a.cls == b.cls && a.v == b.v) return 1;
    }
  }
  return 0;
}
static int allowed(Shape *s, Cap *caps) {
  for (int k = 0; k < s->nl; k++) {
    Cap *r = s->l[k].nots ? lookup(caps, s->l[k].many) : 0; if (!r) continue;
    for (int e = 0; e < r->ni; e++) {
      Span t = line_(&r->items[e]);
      for (Not *q = s->l[k].nots; q; q = q->next) {
        Cap *c = q->has ? lookup(caps, q->has) : 0, *m = 0;
        if (q->has ? c && !c->items && mentions(t, c->t) : t.n > 0 && match(q->pat, q->np, t.t, t.n, &m) && agree(caps, m, 0)) return 0;
      }
    }
  }
  i64 v; return !s->guard.n || (num(eval(inst(s->guard, caps, 1, pos, "")), &v) && v);   /* a fact: unknown counts as false */
}
static Cap *hold(Cap *caps, Sym *s, Item *it, int n) { caps = bind(caps, s, (Span){0, 0}); caps->items = it; caps->ni = n; return caps; }
static int fit(Shape *s, int k, Item *it, int n, int i, Cap *caps, Win *w) {
  if (k == s->nl) { if (!allowed(s, caps)) return 0; *w = (Win){s, caps, i}; return 1; }
  SLine *l = &s->l[k]; Cap *m = 0;
  if (!l->many) {
    if (i >= n || !hit(l, line_(&it[i]), &m) || !agree(caps, m, o_dollar)) return 0;
    for (; m; m = m->next) if (!lookup(caps, m->name)) caps = bind(caps, m->name, m->t);
    return fit(s, k + 1, it, n, i + 1, caps, w);
  }
  if (l->hi >= 0) {                            /* a gap: MIN to MAX plain statements, shortest first */
    for (int j = i; j < n && j <= i + l->hi; j++) {
      if (j > i && it[j-1].n->k != STMT) return 0;
      if (j - i >= l->lo && fit(s, k + 1, it, n, j, hold(caps, l->many, &it[i], j - i), w)) return 1;
    }
    return 0;
  }
  for (int j = i, d = 0; j < n; j++) {         /* a block: nested openers need their own closers */
    Span t = line_(&it[j]);
    if (hit(&s->l[k+1], t, &m)) { if (d) d--; else if (fit(s, k + 1, it, n, j, hold(caps, l->many, &it[i], j - i), w)) return 1; }
    else if (hit(&s->l[0], t, &m)) d++;
  }
  return 0;
}
static int window(Item *it, int n, Win *w) {
  Shape *s = overshapes ? overshapes : shapes;
  if (!s || line_(it).n <= 0) return 0;
  for (; s; s = s->older) if (fit(s, 0, it, n, 0, 0, w)) return 1;
  return 0;
}
static void apply_shape(Win *w, int depth) {
  if (depth > 256) die(at, "rules nest too deep");
  const char *was = dyn, *me = sub(dyn, count_++); int save = count_;
  count_ = 0; dyn = me; seq(w->s->body, w->caps, pos, me, depth + 1); count_ = save; dyn = was;
}
static void exec(Node *n, Cap *caps, i64 d, const char *path, int depth);
static void run(Item *it, int n, int depth) {
  for (int i = 0; i < n;) {
    Node *x = it[i].n; Cap *c; Win w;
    if (x->k == STMT && x->t.n == 1 && x->t.t[0].k == ID && many(x->t.t[0].u.s) && (c = lookup(it[i].caps, x->t.t[0].u.s)) && c->name) {
      Item *j = NEW(S, Item, n + c->ni); memcpy(j, it, sizeof(Item) * (size_t)i);      /* splice captured statements */
      memcpy(j + i, c->items, sizeof(Item) * (size_t)c->ni); memcpy(j + i + c->ni, it + i + 1, sizeof(Item) * (size_t)(n - i - 1));
      it = j; n += c->ni - 1; continue;
    }
    if (window(it + i, n - i, &w)) { apply_shape(&w, depth); i += w.used; }
    else { exec(x, it[i].caps, it[i].hasd ? it[i].d : pos, it[i].path, depth); i++; }
  }
}
static Rule *first(Sym *h) { return h->over ? h->over : h->rround == round_ ? h->rules : 0; }
static Rule *below(Rule *r, Sym *h) { return r->older ? r->older : r->over && h->rround == round_ ? h->rules : 0; }
static void apply(Span t, int depth, Rule *skip) {
  Sym *h = t.t[0].u.s; Rule *r = first(h);
  if (skip) { while (r && r != skip) r = below(r, h); r = r ? below(r, h) : first(h); }
  const char *me = sub(dyn, count_); char b[4400]; int l = snprintf(b, sizeof b, "^%d%s", cell, me);
  Sym *fl = intern(b, l); int f = fl->floor, idx = -1, hits = 0; i64 here = pos;
  for (; r; r = below(r, h)) {
    Cap *caps = 0; if (!match(r->pat, r->np, t.t, t.n, &caps)) continue;
    if (!hits++) count_++;
    for (int i = 0; i < r->na; i++) {
      Arm *m = &r->arm[i]; if (++idx < f) continue;
      if (m->guard.n) {
        i64 v; if (num(eval(inst(m->guard, caps, 1, here, me)), &v)) { if (!v) continue; }
        else ERR("guard: unknown value");                        /* true for now; fatal if it never resolves */
      }
      if (idx != fl->floor && idx) { fl->floor = idx; changed = moved = 1; }
      const char *was = dyn; int save = count_; Rule *held = under;
      count_ = 0; dyn = sub(me, idx); under = r;
      seq(m->body, caps, here, dyn, depth + 1);
      count_ = save; dyn = was; under = held; return;
    }
  }
  ERR("%s: %s", hits ? "no arm applies" : "no rule", h->name);
}
static void emit(i64 v, int w) { char b[8]; for (int i = 0; i < w; i++) b[i] = (char)((u64)v >> (8 * i)); put(&out, b, (size_t)w); pos += w; }
static void set_ghost(Span t) {
  int i = 2, mem = 0; i64 ix = 0; Sym *s = t.n > 1 ? t.t[1].u.s : 0;
  if (t.n > 2 && is(t.t[2], OP, o_lb)) {
    int j = find(t, o_eq); if (j < 0) j = t.n;
    mem = 1; if (!num(eval(cut(t, 3, j - 1)), &ix)) { ERR("ghost: unknown index"); return; } i = j;
  }
  if (i >= t.n || t.t[1].k != ID || !is(t.t[i], OP, o_eq)) { ERR("ghost NAME = E, or ghost NAME[E] = E"); return; }
  if (!s->ghost) { ERR("ghost: %s is not a ghost", s->name); return; }
  Span e = cut(t, i + 1, t.n); Val v = {0};
  if (!(e.n == 1 && is(e.t[0], OP, o_q))) {
    v = eval(e); if (v.st == UNK) ERR("ghost: unknown value");
    if (v.st == INT && e.n == 1 && e.t[0].k == ID) v.cls = name(e.t[0].u.s).cls;
  }
  if (mem) { G *g = cellof(s, ix); g->v = v; g->round = round_; } else { s->gval = v; s->ground = round_; s->gflow = flow; }
}
static void exec(Node *n, Cap *caps, i64 d, const char *path, int depth) {
  if (depth > 256) die(at, "rules nest too deep");
  i64 v, x; int i = 0;
  if (n->k == IF) {
    if (!num(eval(inst(n->t, caps, 1, d, path)), &v)) { ERR("if: condition is unknown"); v = 0; }
    seq(v ? n->a : n->b, caps, d, path, depth); return;
  }
  if (n->k != STMT) die(n->w, "rule inside a block");
  Span t = inst(n->t, caps, 1, d, path);
  if (!t.n || t.t[0].k != ID) { ERR("statement begins with a word"); return; }
  Sym *h = t.t[0].u.s; Span r = cut(t, 1, t.n);
  if (t.n == 2 && is(t.t[1], OP, o_colon)) {
    decree(h, pos, 1, 0); flow++;
    if (!*path && !t.t[0].n) scope = h;
  } else if (h == k_let) {
    Sym *cls = 0; i = 2; if (t.n > 3 && is(t.t[2], OP, o_colon)) { cls = t.t[3].u.s; i = 4; }
    if (i >= t.n || !is(t.t[i], OP, o_eq) || t.t[1].k != ID) { ERR("let NAME [: CLASS] = EXPR"); return; }
    Val a = eval(cut(t, i + 1, t.n));
    if (a.st == BYTES) ERR("a name holds a number"); else if (a.st == UNK) ERR("let: unknown value"); else decree(t.t[1].u.s, a.v, a.k, cls);
  } else if (h == k_emit) {
    if (!num(eval(item(r, &i)), &x) || (x != 1 && x != 2 && x != 4 && x != 8)) { ERR("emit: width is 1, 2, 4 or 8"); return; }
    while (i <= r.n) {
      Val a = eval(item(r, &i));
      if (a.st == BYTES) for (i64 j = 0; j < a.v; j++) emit((unsigned char)a.b[j], (int)x);
      else {
        if (a.st == UNK) { ERR("emit: unknown value"); a.v = 0; }
        else if (x < 8 && (a.v < -((i64)1 << (8*x-1)) || a.v >= (i64)1 << 8*x)) ERR("emit: %lld does not fit %d bytes", (long long)a.v, (int)x);
        emit(a.v, (int)x);
      }
    }
  } else if (h == k_fill) {
    if (!num(eval(item(r, &i)), &v) || v < 0 || v > 1 << 26) { ERR("fill: bad count"); v = 0; }
    x = 0; if (i <= r.n && !num(eval(item(r, &i)), &x)) ERR("fill: unknown byte");
    char c = (char)x; pos += v; while (v--) put(&out, &c, 1);
  } else if (h == k_org) { if (num(eval(r), &v)) { org = v; has_org = 1; } else ERR("org: unknown"); }
  else if (h == k_assert) { if (!num(eval(item(r, &i)), &v)) ERR("assert: unknown"); else if (!v) {
      if (i == r.n - 1 && r.t[i].k == STR) { say(&errs, "%s:%d: assert failed: ", at.file, at.line); put(&errs, r.t[i].u.b, (size_t)r.t[i].n); put(&errs, "\n", 1); }
      else ERR("assert failed");
    } }
  else if (h == k_ghost) set_ghost(t);
  else if (h == k_next && t.n > 1 && under && t.t[1].k == ID) apply(r, depth, under);
  else apply(t, depth, 0);
}

/* ---------------------------------------------------------------- settling & isolated units */
static void settle_nodes(Nodes top, Shape *lastover) {
  Item *it = calloc((size_t)top.c + 1, sizeof *it); for (int i = 0; i < top.c; i++) it[i] = (Item){&top.n[i], 0, 0, 0, ""};
  for (int quiet = 0;;) {
    round_++; changed = round_ == 1; moved = 0; ndecreed = 0; flow++;
    pos = 0; out.n = 0; errs.n = 0; scope = sy(""); shapes = 0; if (lastover) lastover->older = 0;
    for (int i = 0; i < top.c;) {
      Node *n = &top.n[i];
      if (n->k == RULE) { Sym *h = n->r->pat[0].t.u.s; n->r->older = h->rround == round_ ? h->rules : 0; h->rules = n->r; h->rround = round_; i++; continue; }
      if (n->k == SHAPE) { n->sh->older = shapes; shapes = n->sh; if (lastover) lastover->older = shapes; i++; continue; }
      wipe(&S); cell = i; count_ = 0; dyn = ""; under = 0; has_org = 0; at = n->w; Win w;
      if (window(it + i, top.c - i, &w)) { apply_shape(&w, 0); i += w.used; }
      else { exec(n, 0, pos, "", 0); i++; }
      if (has_org) pos = org;
    }
    if (ndecreed != last_ndecreed) changed = 1;
    last_ndecreed = ndecreed;
    for (int i = 0; i < 4096; i++) for (G *g = gtab[i]; g; g = g->next) { Val v = g->round == round_ ? g->v : (Val){0}; if (!sameV(v, g->last)) changed = 1; g->last = v; }
    for (int i = 0; i < 1 << 14; i++) for (Sym *s = tab[i]; s; s = s->next) if (s->round == round_ && !sameV(s->val, s->old)) changed = 1; else if (s->ghost) { Val v = greg(s); if (!sameV(v, s->glast)) changed = 1; s->glast = v; }
    if (!changed) break;
    quiet = moved ? 0 : quiet + 1;
    if (quiet > 64) die((Where){0, 0}, "counterfeit: these decrees never settle");
  }
  free(it);
}
/* source `with` overlays from the first, then n CLI ones (argv pairs); the last overlay shape */
static Shape *overlays(int first, char **cli, int n) {
  Nodes over = {0}; loading_overlay = 1;
  for (int i = first; i < nsrc_overs; i++) { nL = 0; load(src_overs[i], 0); parse(&over, 0, 0); }
  for (int i = 0; i < n; i++) { nL = 0; load(cli[2*i+1], 0); parse(&over, 0, 0); }
  loading_overlay = 0;
  for (int i = 0; i < over.c; i++) {
    Node *n = &over.n[i];
    if (n->k == RULE) { Sym *h = n->r->pat[0].t.u.s; n->r->over = 1; n->r->older = h->over; h->over = n->r; }
    else if (n->k == SHAPE) { n->sh->older = overshapes; overshapes = n->sh; }
    else die(n->w, "an overlay holds only rules");
  }
  Shape *last = overshapes; while (last && last->older) last = last->older;
  return last;
}
static void load_unit(const char *path, Sym *prefix, int depth, Where w) {
  Line *sL = L; int snL = nL, scapL = capL; Buf sout = out, serrs = errs;
  i64 spos = pos, sorg = org; int shorg = has_org, sr = round_, sc = changed, sm = moved, sf = flow, snd = ndecreed, slnd = last_ndecreed;
  Shape *ssh = shapes, *sosh = overshapes; Sym *sscope = scope;
  Sym **stab = malloc(sizeof tab); memcpy(stab, tab, sizeof tab);
  G **sgtab = malloc(sizeof gtab); memcpy(sgtab, gtab, sizeof gtab);
  memset(tab, 0, sizeof tab); memset(gtab, 0, sizeof gtab);
  L = 0; nL = capL = 0; out = (Buf){0}; errs = (Buf){0}; pos = org = has_org = round_ = changed = moved = flow = ndecreed = last_ndecreed = 0; shapes = overshapes = 0;
  Sym *saved_kw[] = {k_end,k_else,k_if,k_rule,k_let,k_emit,k_fill,k_org,k_assert,k_ghost,k_next,k_include,k_with,k_use,k_as,k_bytes,k_known,k_has,k_last,k_fits,k_len,k_byteat,k_file,k_arg,o_arrow,o_bar,o_colon,o_comma,o_lb,o_rb,o_lp,o_rp,o_dollar,o_eq,o_q,o_at,o_minus,o_tilde,o_bang};
  Sym **kwp[] = {&k_end,&k_else,&k_if,&k_rule,&k_let,&k_emit,&k_fill,&k_org,&k_assert,&k_ghost,&k_next,&k_include,&k_with,&k_use,&k_as,&k_bytes,&k_known,&k_has,&k_last,&k_fits,&k_len,&k_byteat,&k_file,&k_arg,&o_arrow,&o_bar,&o_colon,&o_comma,&o_lb,&o_rb,&o_lp,&o_rp,&o_dollar,&o_eq,&o_q,&o_at,&o_minus,&o_tilde,&o_bang};
  for (size_t i = 0; i < sizeof kwp / sizeof *kwp; i++) *kwp[i] = sy(saved_kw[i]->name);
  Nodes utop = {0}; int sov = nsrc_overs, slo = loading_overlay; loading_overlay = 0; load(path, depth); parse(&utop, 0, 0);
  settle_nodes(utop, overlays(sov, 0, 0)); nsrc_overs = sov; loading_overlay = slo;   /* a unit's `with` is its own (SPEC 10.2) */
  if (errs.n) { fprintf(stderr, "fiat: %.*s", (int)errs.n, errs.d); exit(1); }
  char *ub = NEW(P, char, out.n + 1); if (out.n) memcpy(ub, out.d, out.n);
  prefix->ubytes = ub; prefix->ulen = (i64)out.n; prefix->has_unit = 1;
  Sym **utab = malloc(sizeof tab); memcpy(utab, tab, sizeof tab);
  int ur = round_;
  memcpy(tab, stab, sizeof tab); free(stab); memcpy(gtab, sgtab, sizeof gtab); free(sgtab);
  for (size_t i = 0; i < sizeof kwp / sizeof *kwp; i++) *kwp[i] = saved_kw[i];
  free(L); free(out.d); free(errs.d);
  L = sL; nL = snL; capL = scapL; out = sout; errs = serrs; pos = spos; org = sorg; has_org = shorg; round_ = sr; changed = sc; moved = sm; flow = sf; ndecreed = snd; last_ndecreed = slnd; shapes = ssh; overshapes = sosh; scope = sscope;
  for (int i = 0; i < 1 << 14; i++) for (Sym *s = utab[i]; s; s = s->next) {
    if (s->round != ur || s->val.st != INT || strchr(s->name, '.') || strchr(s->name, '~')) continue;
    char qn[512]; int ql = snprintf(qn, sizeof qn, "%s.%s", prefix->name, s->name);
    Tok *ts = NEW(P, Tok, 6); int tn = 0;
    ts[tn++] = (Tok){.k = ID, .u.s = k_let}; ts[tn++] = (Tok){.k = ID, .u.s = intern(qn, ql)};
    if (s->val.cls) { ts[tn++] = (Tok){.k = OP, .u.s = o_colon}; ts[tn++] = (Tok){.k = ID, .u.s = sy(s->val.cls->name)}; }
    ts[tn++] = (Tok){.k = OP, .u.s = o_eq}; ts[tn++] = (Tok){.k = NUM, .v = s->val.v};
    if (nL == capL) L = realloc(L, sizeof *L * (size_t)(capL = capL * 2 + 256));
    L[nL++] = (Line){(Span){ts, tn}, w};
  }
  free(utab);
}
int main(int argc, char **argv) {
  struct { Sym **p; const char *s; } kw[] = {{&k_end,"end"},{&k_else,"else"},{&k_if,"if"},{&k_rule,"rule"},{&k_let,"let"},{&k_emit,"emit"},{&k_fill,"fill"},{&k_org,"org"},
    {&k_assert,"assert"},{&k_ghost,"ghost"},{&k_next,"next"},{&k_include,"include"},{&k_with,"with"},{&k_use,"use"},{&k_as,"as"},{&k_bytes,"bytes"},{&k_known,"known"},{&k_has,"has"},{&k_last,"last"},{&k_fits,"fits"},{&k_len,"len"},{&k_byteat,"byteat"},{&k_file,"file"},{&k_arg,"arg"},
    {&o_arrow,"=>"},{&o_bar,"|"},{&o_colon,":"},{&o_comma,","},{&o_lb,"["},{&o_rb,"]"},{&o_lp,"("},{&o_rp,")"},{&o_dollar,"$"},{&o_eq,"="},{&o_q,"?"},{&o_at,"@"},{&o_minus,"-"},{&o_tilde,"~"},{&o_bang,"!"}};
  for (size_t i = 0; i < sizeof kw / sizeof *kw; i++) *kw[i].p = sy(kw[i].s);
  int a = 1, w0 = 1; Nodes top = {0};
  while (a + 1 < argc && !strcmp(argv[a], "--with")) a += 2;
  if (argc - a < 2) { fputs("usage: fiat0 [--with RULES.fi]... IN.fi OUT [ARG...]\n", stderr); return 2; }
  nL = 0; load(argv[a], 0); parse(&top, 0, 0); args = argv + a + 2; nargs = argc - a - 2;
  settle_nodes(top, overlays(0, argv + w0, (a - w0) / 2));
  if (errs.n) { fprintf(stderr, "fiat: %.*s", (int)errs.n, errs.d); return 1; }
  FILE *f = fopen(argv[a+1], "wb"); if (!f || (out.n && fwrite(out.d, 1, out.n, f) != out.n) || fclose(f)) die((Where){0, 0}, "cannot write output");
  chmod(argv[a+1], 0755); return 0;
}
