/* dis.c – rules run backwards: a disassembler derived from the rules that assemble (issue #122), ported from
 * tools/dis.py.
 *
 * Method. The library (includes inlined, as dis.py `flatten`) is handed to `fiat --probe`, which lists its
 * register names (REG) and rule patterns (RULE) and then assembles one statement per query. Each rule that is
 * not a helper (`rv.`, `x.`, `a.`, `l.`, `kw.`) is learned as one or more linear tables: assemble a base text,
 * then flip one operand bit at a time and record which output bits move (a column). A GF(2) basis of the
 * columns lets decoding solve for the operands; the answer is then ASSEMBLED again and compared with the
 * bytes, so a printed statement is never wrong. Floors plans (SPEC rule arms below the first), pc-relative
 * operands (detected by assembling at 4096), split register classes and a refused zero immediate (seeded with
 * 1, 2, 4, 8) follow dis.py step for step. A second pass (`enum`) tries each value of one small immediate for
 * encodings not linear in it (AArch64 LSL as UBFM).
 *
 * Invariants.
 * - Same answers as tools/dis.py: same probes in the same order, same tables in the same order (stable sort by
 *   length, longest first), same memo keys. Operand values are exact (signed 128-bit; Python ints are
 *   unbounded, but no learned value leaves +-2^65), words and column masks are arbitrary-width bit vectors.
 * - Deterministic: no hash order or addresses reach the output. Floors plans are tried in first-seen order
 *   (`()` first); dis.py iterates a Python set there, whose order depends on PYTHONHASHSEED.
 * - One deliberate difference: a table whose encoding is empty (L = 0, e.g. `rt.forget_vol` in rv64) never
 *   matches. dis.py lets it match any bytes, so `all` loops forever on the first undecodable byte.
 * - Errors set the message fm_error() gives (fm_seterr) and return NULL; only running out of memory exits.
 *
 * Probe protocol (src/fiat_cli.c run_probe_mode): query `POS FLOORS\tTEXT`, FLOORS `path=arm,...`; answer
 * `OK HEX [path:arm:narms;...]` or `ERR`. */
#define _POSIX_C_SOURCE 200809L
#include "fm.h"
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

__extension__ typedef __int128 i128;

/* ------------------------------------------------------------------ memory, strings */

static void *xmalloc(size_t n) {
  void *p = calloc(1, n ? n : 1);
  if (!p) { fprintf(stderr, "dis: out of memory\n"); exit(2); }
  return p;
}
static void *xrealloc(void *p, size_t n) {
  p = realloc(p, n ? n : 1);
  if (!p) { fprintf(stderr, "dis: out of memory\n"); exit(2); }
  return p;
}
static char *xstrdup(const char *s) { size_t n = strlen(s) + 1; char *p = xmalloc(n); memcpy(p, s, n); return p; }
#define GROW(p, n, cap) do { if ((n) == (cap)) { (cap) = (cap) ? 2 * (cap) : 16; \
  (p) = xrealloc((p), (size_t)(cap) * sizeof *(p)); } } while (0)

typedef struct { char *d; size_t n, cap; } Sb;   /* string builder, always NUL-terminated once used */
static void sb_put(Sb *b, const char *s, size_t n) {
  if (b->n + n + 1 > b->cap) { b->cap = (b->n + n + 1) * 2; b->d = xrealloc(b->d, b->cap); }
  memcpy(b->d + b->n, s, n); b->n += n; b->d[b->n] = 0;
}
static void sb_puts(Sb *b, const char *s) { sb_put(b, s, strlen(s)); }
static void sb_putc(Sb *b, char c) { sb_put(b, &c, 1); }

/* str() of a Python int */
static void i128_str(i128 v, char *out) {
  char t[48]; int n = 0, neg = v < 0;
  unsigned __int128 u = neg ? (unsigned __int128)0 - (unsigned __int128)v : (unsigned __int128)v;
  do { t[n++] = (char)('0' + (int)(u % 10)); u /= 10; } while (u);
  if (neg) *out++ = '-';
  while (n) *out++ = t[--n];
  *out = 0;
}
static int bitlen128(i128 v) {           /* abs(v).bit_length() */
  unsigned __int128 u = v < 0 ? (unsigned __int128)0 - (unsigned __int128)v : (unsigned __int128)v;
  int n = 0;
  while (u) { n++; u >>= 1; }
  return n;
}

/* ------------------------------------------------------------------ hash map (byte-string keys) */

typedef struct { u64 h; char *k; size_t kl; void *v; } HEnt;
typedef struct { HEnt *e; size_t cap, n; } HMap;

static u64 fnv(const char *k, size_t n) {
  u64 h = 1469598103934665603ull;
  for (size_t i = 0; i < n; i++) { h ^= (unsigned char)k[i]; h *= 1099511628211ull; }
  return h;
}
static HEnt *hm_find(HMap *m, const char *k, size_t kl, int add) {
  if (add && (m->n + 1) * 2 > m->cap) {
    size_t nc = m->cap ? m->cap * 2 : 1024;
    HEnt *ne = xmalloc(nc * sizeof *ne);
    for (size_t i = 0; i < m->cap; i++) if (m->e[i].k) {
      size_t j = m->e[i].h & (nc - 1);
      while (ne[j].k) j = (j + 1) & (nc - 1);
      ne[j] = m->e[i];
    }
    free(m->e); m->e = ne; m->cap = nc;
  }
  if (!m->cap) return NULL;
  u64 h = fnv(k, kl);
  size_t j = h & (m->cap - 1);
  while (m->e[j].k) {
    if (m->e[j].h == h && m->e[j].kl == kl && !memcmp(m->e[j].k, k, kl)) return &m->e[j];
    j = (j + 1) & (m->cap - 1);
  }
  if (!add) return NULL;
  m->e[j].h = h; m->e[j].k = xmalloc(kl ? kl : 1); memcpy(m->e[j].k, k, kl); m->e[j].kl = kl; m->e[j].v = NULL;
  m->n++;
  return &m->e[j];
}
static void hm_free(HMap *m, void (*fv)(void *)) {
  for (size_t i = 0; i < m->cap; i++) if (m->e[i].k) { free(m->e[i].k); if (fv && m->e[i].v) fv(m->e[i].v); }
  free(m->e); m->e = NULL; m->cap = m->n = 0;
}

/* ------------------------------------------------------------------ flatten (dis.py flatten) */

static int pyspace(int c) { return c == ' ' || (c >= '\t' && c <= '\r') || (c >= 0x1c && c <= 0x1f); }

/* os.path.abspath: absolute, normalised ('.', '..' and repeated slashes removed) */
static char *abspath(const char *p) {
  Sb in = {0}, out = {0};
  if (p[0] != '/') {
    char cwd[PATH_MAX];
    if (!getcwd(cwd, sizeof cwd)) strcpy(cwd, "/");
    sb_puts(&in, cwd); sb_putc(&in, '/');
  }
  sb_puts(&in, p);
  char **parts = NULL; int np = 0, cap = 0;
  char *s = in.d;
  while (*s) {
    while (*s == '/') s++;
    if (!*s) break;
    char *e = s;
    while (*e && *e != '/') e++;
    char c = *e; *e = 0;
    if (!strcmp(s, "..")) { if (np) np--; }
    else if (strcmp(s, ".")) { GROW(parts, np, cap); parts[np++] = s; }
    *e = c; s = e;
    if (*s) { *s = 0; s++; }
  }
  for (int i = 0; i < np; i++) { sb_putc(&out, '/'); sb_puts(&out, parts[i]); }
  if (!np) sb_putc(&out, '/');
  free(parts); free(in.d);
  return out.d;
}

/* `\s*include\s+"([^"]+)"\s*(;.*)?$` on one line (which ends in at most one '\n'); returns the name or NULL */
static char *match_include(const char *l) {
  while (pyspace((unsigned char)*l)) l++;
  if (strncmp(l, "include", 7)) return NULL;
  l += 7;
  if (!pyspace((unsigned char)*l)) return NULL;
  while (pyspace((unsigned char)*l)) l++;
  if (*l != '"') return NULL;
  const char *s = ++l;
  while (*l && *l != '"') l++;
  if (*l != '"' || l == s) return NULL;
  const char *e = l++;
  while (pyspace((unsigned char)*l)) l++;
  if (*l && *l != ';' && strcmp(l, "\n")) return NULL;
  char *r = xmalloc((size_t)(e - s) + 1);
  memcpy(r, s, (size_t)(e - s));
  return r;
}

static int flatten(Sb *out, const char *path0, char ***seen, int *nseen, int *cseen) {
  char *path = abspath(path0);
  for (int i = 0; i < *nseen; i++) if (!strcmp((*seen)[i], path)) { free(path); return 0; }
  GROW(*seen, *nseen, *cseen); (*seen)[(*nseen)++] = path;
  FILE *f = fopen(path, "rb");
  if (!f) { fm_seterr("dis: cannot read %s: %s", path, strerror(errno)); return -1; }
  Sb raw = {0};
  char buf[65536]; size_t k;
  while ((k = fread(buf, 1, sizeof buf, f)) > 0) sb_put(&raw, buf, k);
  fclose(f);
  /* universal newlines, as Python's text mode */
  Sb txt = {0};
  for (size_t i = 0; i < raw.n; i++) {
    if (raw.d[i] == '\r') { sb_putc(&txt, '\n'); if (i + 1 < raw.n && raw.d[i + 1] == '\n') i++; }
    else sb_putc(&txt, raw.d[i]);
  }
  free(raw.d);
  char *dir = xstrdup(path);
  *strrchr(dir, '/') = 0;
  int rc = 0;
  size_t i = 0;
  while (i < txt.n) {
    size_t e = i;
    while (e < txt.n && txt.d[e] != '\n') e++;
    int nl = e < txt.n;
    char *line = xmalloc(e - i + 2);
    memcpy(line, txt.d + i, e - i + (size_t)nl);
    char *inc = match_include(line);
    if (inc) {
      Sb ip = {0};
      if (inc[0] == '/') sb_puts(&ip, inc);
      else { sb_puts(&ip, dir); sb_putc(&ip, '/'); sb_puts(&ip, inc); }
      if (flatten(out, ip.d, seen, nseen, cseen)) rc = -1;
      free(ip.d); free(inc);
    } else {
      sb_put(out, txt.d + i, e - i);
      sb_putc(out, '\n');
    }
    free(line);
    i = e + (size_t)nl;
  }
  free(dir); free(txt.d);
  return rc;
}

/* ------------------------------------------------------------------ data model */

typedef struct { char *name; int n, cap; i64 *val; char **nm; } RegClass;   /* values in first-seen order */

typedef struct { char *s; int name; int cls; } Item;   /* name < 0: literal s; cls < 0: no class */
typedef struct {
  Item *it; int ni;
  char **names; int nn;        /* distinct capture names, first-seen order (a Python dict's keys) */
  int *capn, *capc; int ncap;  /* captures in order: name index, class index (-1: none) */
  int *freev; int nfree;       /* names of captures with no class, duplicates kept (dis.py `free`) */
  int missing;                 /* a class with no REG: the rule is not learned */
  char **clsname;              /* per item: the class as written (resolved after READY) */
} Rule;

typedef struct {
  int rule, L, nw, nm, ncols, nb, rel;
  u64 *f0, *mask;
  int *cn; i128 *cd; u64 *cq;  /* columns: name, step, moved bits (nw words each) */
  int *bpv; u64 *bvec, *bmm;   /* basis: pivot, vector (nw words), column mask (nm words) */
  i128 *base; char *fl; int *tops;
} Table;

typedef struct { uint8_t *data; int len; char *sig; char **np; int *nna; int nnodes; } Asm;   /* sig: (p, arm) list */

struct fm_dis {
  pid_t pid; FILE *to, *from; char *tmpdir, *tmpfile;
  RegClass *cls; int ncls, ccls;
  Rule *rules; int nrules, crules;
  Table *t; int nt, ct;
  HMap memo, vmemo;
  Sb tb;                       /* scratch text */
  int maxL;
};

static int find_cls(fm_dis *d, const char *name) {
  for (int i = 0; i < d->ncls; i++) if (!strcmp(d->cls[i].name, name)) return i;
  return -1;
}
static const char *reg_name(const RegClass *c, i128 v) {
  for (int i = 0; i < c->n; i++) if ((i128)c->val[i] == v) return c->nm[i];
  return NULL;
}

/* ------------------------------------------------------------------ the probe (dis.py asm) */

static void asm_free(void *p) {
  Asm *a = p;
  for (int i = 0; i < a->nnodes; i++) free(a->np[i]);
  free(a->np); free(a->nna); free(a->data); free(a->sig); free(a);
}

static int hexv(int c) { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1; }

static Asm *parse_ok(char *resp) {
  /* resp is stripped and starts with "OK " */
  char *h = resp + 3, *sp = strchr(h, ' ');
  char *sig = sp ? sp + 1 : NULL;
  if (sp) *sp = 0;
  Asm *a = xmalloc(sizeof *a);
  size_t hn = strlen(h);
  a->data = xmalloc(hn / 2 + 1);
  for (size_t i = 0; i + 1 < hn; i += 2) a->data[a->len++] = (uint8_t)(hexv(h[i]) * 16 + hexv(h[i + 1]));
  Sb s = {0};
  sb_puts(&s, "");
  int cap = 0;
  while (sig && *sig) {
    char *e = strchr(sig, ';');
    if (e) *e = 0;
    if (*sig) {                     /* p, arm, na = item.rsplit(':', 2) */
      char *c2 = strrchr(sig, ':');
      if (c2) {
        *c2 = 0;
        char *c1 = strrchr(sig, ':');
        if (c1) {
          *c1 = 0;
          long arm = strtol(c1 + 1, NULL, 10), na = strtol(c2 + 1, NULL, 10);
          if (a->nnodes == cap) { cap = cap ? 2 * cap : 4; a->np = xrealloc(a->np, (size_t)cap * sizeof *a->np);
                                  a->nna = xrealloc(a->nna, (size_t)cap * sizeof *a->nna); }
          a->np[a->nnodes] = xstrdup(sig); a->nna[a->nnodes++] = (int)na;
          char ab[32]; snprintf(ab, sizeof ab, "%ld", arm);
          sb_puts(&s, sig); sb_putc(&s, '\x1f'); sb_puts(&s, ab); sb_putc(&s, '\x1e');
        }
      }
    }
    sig = e ? e + 1 : NULL;
  }
  a->sig = s.d;
  return a;
}

static const Asm *fasm(fm_dis *d, const char *text, u64 pos, const char *fl) {
  Sb k = {0};
  sb_puts(&k, text); sb_putc(&k, 0);
  char pb[32]; snprintf(pb, sizeof pb, "%llu", (unsigned long long)pos);
  sb_puts(&k, pb); sb_putc(&k, 0); sb_puts(&k, fl);
  HEnt *e = hm_find(&d->memo, k.d, k.n, 0);
  if (e) { free(k.d); return e->v; }
  Asm *r = NULL;
  if (d->to) {
    fprintf(d->to, "%s %s\t%s\n", pb, fl, text);
    fflush(d->to);
    char *line = NULL; size_t lc = 0;
    ssize_t n = getline(&line, &lc, d->from);
    if (n > 0) {
      char *s = line, *t = line + n;
      while (s < t && pyspace((unsigned char)*s)) s++;
      while (t > s && pyspace((unsigned char)t[-1])) t--;
      *t = 0;
      if (!strncmp(s, "OK ", 3)) r = parse_ok(s);
    }
    free(line);
  }
  e = hm_find(&d->memo, k.d, k.n, 1);
  e->v = r;
  free(k.d);
  return r;
}

/* ------------------------------------------------------------------ text (dis.py text) */

static const char *text(fm_dis *d, const Rule *r, const i128 *val) {
  d->tb.n = 0; sb_puts(&d->tb, "");
  char nb[48];
  for (int i = 0; i < r->ni; i++) {
    const Item *x = &r->it[i];
    if (i) sb_putc(&d->tb, ' ');
    if (x->name < 0) sb_puts(&d->tb, x->s);
    else if (x->cls >= 0) { const char *n = reg_name(&d->cls[x->cls], val[x->name]); sb_puts(&d->tb, n ? n : "?"); }
    else { i128_str(val[x->name], nb); sb_puts(&d->tb, nb); }
  }
  return d->tb.d;
}

/* ------------------------------------------------------------------ bit vectors */

static void load_word(u64 *w, int nw, const uint8_t *b, int L) {
  memset(w, 0, (size_t)nw * sizeof *w);
  for (int i = 0; i < L; i++) w[i / 8] |= (u64)b[i] << (8 * (i % 8));
}
static int vzero(const u64 *w, int n) { for (int i = 0; i < n; i++) if (w[i]) return 0; return 1; }
static int vtop(const u64 *w, int n) {      /* bit_length() - 1 */
  for (int i = n - 1; i >= 0; i--) if (w[i]) { int b = 63; while (!(w[i] >> b & 1)) b--; return 64 * i + b; }
  return -1;
}
static int vbit(const u64 *w, int b) { return (int)(w[b / 64] >> (b % 64) & 1); }
static void vxor(u64 *a, const u64 *b, int n) { for (int i = 0; i < n; i++) a[i] ^= b[i]; }

/* ------------------------------------------------------------------ learning (dis.py learn_rule, learn) */

typedef struct { i128 *v; int n, cap; int nn; } VStack;   /* todo: a stack of value vectors */

static void vpush(VStack *s, const i128 *v) {
  if (s->n == s->cap) { s->cap = s->cap ? 2 * s->cap : 8; s->v = xrealloc(s->v, (size_t)s->cap * (size_t)s->nn * sizeof *s->v); }
  memcpy(s->v + (size_t)s->n * (size_t)s->nn, v, (size_t)s->nn * sizeof *v);
  s->n++;
}

/* probe(n, dv): -1 None, 0 no bits moved, 1 moved (q set) */
static int probe(fm_dis *d, const Rule *r, const i128 *b0, int n, i128 dv, const char *fl, const Asm *a0,
                 const u64 *f0, int nw, u64 *q, i128 *tmp) {
  memcpy(tmp, b0, (size_t)r->nn * sizeof *tmp);
  tmp[n] += dv;
  const Asm *a = fasm(d, text(d, r, tmp), 0, fl);
  if (!a || a->len != a0->len || strcmp(a->sig, a0->sig)) return -1;
  load_word(q, nw, a->data, a->len);
  vxor(q, f0, nw);
  return !vzero(q, nw);
}

static void learn(fm_dis *d, int ri, const i128 *zero, const Asm *first);

static void learn_rule(fm_dis *d, int ri) {
  Rule *r = &d->rules[ri];
  if (r->missing) return;
  i128 *zero = xmalloc((size_t)(r->nn + 1) * sizeof *zero);
  const Asm *first = fasm(d, text(d, r, zero), 0, "");
  if (first) { learn(d, ri, zero, first); free(zero); return; }
  /* an immediate whose zero is refused (a SIB scale of 1, 2, 4 or 8): learn from each small power of two */
  static const int seeds[4] = {1, 2, 4, 8};
  i128 *seed = xmalloc((size_t)(r->nn + 1) * sizeof *seed), *tmp = xmalloc((size_t)(r->nn + 1) * sizeof *tmp);
  for (int s = 0; s < 4; s++) {
    for (int c = 0; c < r->ncap; c++) seed[r->capn[c]] = r->capc[c] < 0 ? seeds[s] : 0;
    if (!fasm(d, text(d, r, seed), 0, "")) continue;
    for (int c = 0; c < r->ncap; c++) {     /* keep zero where zero is allowed: tables are linear about zero bits */
      if (r->capc[c] >= 0) continue;
      memcpy(tmp, seed, (size_t)r->nn * sizeof *tmp);
      tmp[r->capn[c]] = 0;
      if (fasm(d, text(d, r, tmp), 0, "")) seed[r->capn[c]] = 0;
    }
    learn(d, ri, seed, fasm(d, text(d, r, seed), 0, ""));
  }
  free(seed); free(tmp); free(zero);
}

static void learn(fm_dis *d, int ri, const i128 *zero, const Asm *first) {
  Rule *r = &d->rules[ri];
  int nn = r->nn;
  /* plans = {()} | {((p, i),) for nodes, 1 <= i < na}: first-seen order */
  char **plans = NULL; int np = 0, cp = 0;
  GROW(plans, np, cp); plans[np++] = xstrdup("");
  for (int k = 0; k < first->nnodes; k++)
    for (int i = 1; i < first->nna[k]; i++) {
      Sb s = {0}; char ib[16];
      snprintf(ib, sizeof ib, "%d", i);
      sb_puts(&s, first->np[k]); sb_putc(&s, '='); sb_puts(&s, ib);
      int dup = 0;
      for (int j = 0; j < np; j++) if (!strcmp(plans[j], s.d)) dup = 1;
      if (dup) free(s.d); else { GROW(plans, np, cp); plans[np++] = s.d; }
    }
  int rel = 0;
  if (r->nfree) {
    const Asm *far = fasm(d, text(d, r, zero), 4096, "");
    rel = far && (far->len != first->len || memcmp(far->data, first->data, (size_t)far->len));
    if (rel && r->nfree > 1) goto out;       /* one pc-relative operand at most */
  }
  i128 *b0 = xmalloc((size_t)(nn + 1) * sizeof *b0), *tmp = xmalloc((size_t)(nn + 1) * sizeof *tmp);
  char *isfree = xmalloc((size_t)nn + 1), *fixed = xmalloc((size_t)nn + 1);
  for (int k = 0; k < r->nfree; k++) isfree[r->freev[k]] = 1;
  for (int pl = 0; pl < np; pl++) {
    const char *fl = plans[pl];
    VStack todo = {0}; todo.nn = nn + 1;
    vpush(&todo, zero);
    if (r->nfree && !rel) {
      memcpy(tmp, zero, (size_t)nn * sizeof *tmp);
      for (int k = 0; k < r->nfree; k++) tmp[r->freev[k]] = -1;
      vpush(&todo, tmp);
    }
    i128 *base = xmalloc((size_t)(nn + 1) * sizeof *base);
    while (todo.n) {
      todo.n--;
      memcpy(base, todo.v + (size_t)todo.n * (size_t)todo.nn, (size_t)nn * sizeof *base);
      int anyfixed = 0;
      for (int n = 0; n < nn; n++) { fixed[n] = base[n] != zero[n] && !isfree[n]; anyfixed |= fixed[n]; }
      for (int bias = 0; bias < (rel ? 9 : 1); bias++) {
        memcpy(b0, base, (size_t)nn * sizeof *b0);
        int neg = 0;
        for (int k = 0; k < r->nfree; k++) neg |= base[r->freev[k]] < 0;
        for (int k = 0; k < r->nfree; k++) b0[r->freev[k]] = base[r->freev[k]] + bias;
        const Asm *a0 = fasm(d, text(d, r, b0), 0, fl);
        if (!a0) continue;
        int L = a0->len, nw = (L + 7) / 8, split = -1;
        u64 *f0 = xmalloc((size_t)(nw + 1) * sizeof *f0), *q = xmalloc((size_t)(nw + 1) * sizeof *q);
        load_word(f0, nw, a0->data, L);
        int ncols = 0, ccols = 0; int *cn = NULL; i128 *cd = NULL; u64 *cq = NULL;
#define ADDCOL(N, D) do { if (ncols == ccols) { ccols = ccols ? 2 * ccols : 16; \
    cn = xrealloc(cn, (size_t)ccols * sizeof *cn); cd = xrealloc(cd, (size_t)ccols * sizeof *cd); \
    cq = xrealloc(cq, (size_t)ccols * (size_t)(nw + 1) * sizeof *cq); } \
    cn[ncols] = (N); cd[ncols] = (D); memcpy(cq + (size_t)ncols * (size_t)nw, q, (size_t)nw * sizeof *q); ncols++; } while (0)
        for (int c = 0; c < r->ncap; c++) {
          int n = r->capn[c];
          if (r->capc[c] >= 0) {
            if (fixed[n]) continue;
            for (int i = 0; i < 6; i++) {
              if (!reg_name(&d->cls[r->capc[c]], (i128)1 << i)) continue;
              int p = probe(d, r, b0, n, (i128)1 << i, fl, a0, f0, nw, q, tmp);
              if (p < 0) split = n;
              else if (p) ADDCOL(n, (i128)1 << i);
            }
          } else {
            int top = -1, i, last = 63;
            for (i = 0; i < 64; i++) {
              i128 dv = neg ? -((i128)1 << i) : (i128)1 << i;
              int p = probe(d, r, b0, n, dv, fl, a0, f0, nw, q, tmp);
              if (p > 0) { ADDCOL(n, dv); top = i; }
              else if (p < 0 && top >= 0) { last = i; break; }
            }
            if (top >= 0 && !neg) {
              int p = probe(d, r, b0, n, -((i128)1 << last), fl, a0, f0, nw, q, tmp);
              if (p > 0) ADDCOL(n, -((i128)1 << last));
            }
          }
        }
#undef ADDCOL
        int nm = (ncols + 63) / 64, nb = 0;
        int *bpv = xmalloc((size_t)(ncols + 1) * sizeof *bpv);
        u64 *bvec = xmalloc((size_t)(ncols + 1) * (size_t)(nw + 1) * sizeof *bvec);
        u64 *bmm = xmalloc((size_t)(ncols + 1) * (size_t)(nm + 1) * sizeof *bmm);
        u64 *m = xmalloc((size_t)(nm + 1) * sizeof *m);
        for (int j = 0; j < ncols; j++) {
          memcpy(q, cq + (size_t)j * (size_t)nw, (size_t)nw * sizeof *q);
          memset(m, 0, (size_t)(nm + 1) * sizeof *m);
          m[j / 64] = (u64)1 << (j % 64);
          for (int b = 0; b < nb; b++)
            if (vbit(q, bpv[b])) { vxor(q, bvec + (size_t)b * (size_t)nw, nw); vxor(m, bmm + (size_t)b * (size_t)nm, nm); }
          if (!vzero(q, nw)) {
            bpv[nb] = vtop(q, nw);
            memcpy(bvec + (size_t)nb * (size_t)nw, q, (size_t)nw * sizeof *q);
            memcpy(bmm + (size_t)nb * (size_t)nm, m, (size_t)nm * sizeof *m);
            nb++;
          }
        }
        free(m);
        if (rel && nb != ncols) { free(f0); free(q); free(cn); free(cd); free(cq); free(bpv); free(bvec); free(bmm); continue; }
        GROW(d->t, d->nt, d->ct);
        Table *t = &d->t[d->nt++];
        memset(t, 0, sizeof *t);
        t->rule = ri; t->L = L; t->nw = nw; t->nm = nm; t->ncols = ncols; t->nb = nb; t->rel = rel;
        t->f0 = f0; t->cn = cn; t->cd = cd; t->cq = cq; t->bpv = bpv; t->bvec = bvec; t->bmm = bmm;
        t->mask = xmalloc((size_t)(nw + 1) * sizeof *t->mask);
        for (int j = 0; j < ncols; j++) for (int w = 0; w < nw; w++) t->mask[w] |= cq[(size_t)j * (size_t)nw + (size_t)w];
        t->base = xmalloc((size_t)(nn + 1) * sizeof *t->base);
        memcpy(t->base, b0, (size_t)nn * sizeof *b0);
        t->fl = xstrdup(fl);
        t->tops = xmalloc((size_t)(nn + 1) * sizeof *t->tops);
        for (int j = 0; j < ncols; j++) if (isfree[cn[j]] && bitlen128(cd[j]) > t->tops[cn[j]]) t->tops[cn[j]] = bitlen128(cd[j]);
        if (L > d->maxL) d->maxL = L;
        free(q);
        if (split >= 0 && !anyfixed && bias == 0) {
          int c = -1;
          for (int k = 0; k < r->ncap; k++) if (r->capn[k] == split) c = r->capc[k];   /* dict(caps)[split] */
          const RegClass *rc = &d->cls[c];
          for (int k = 0; k < rc->n; k++) if (rc->val[k]) {
            memcpy(tmp, zero, (size_t)nn * sizeof *tmp);
            tmp[split] = rc->val[k];
            vpush(&todo, tmp);
          }
        }
        if (!rel) break;
      }
    }
    free(base); free(todo.v);
  }
  free(b0); free(tmp); free(isfree); free(fixed);
out:
  for (int i = 0; i < np; i++) free(plans[i]);
  free(plans);
}

/* ------------------------------------------------------------------ setup */

static const char *default_fiat(void) {
  static char buf[PATH_MAX + 32];
  char exe[PATH_MAX];
  ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
  if (n > 0) {
    exe[n] = 0;
    char *sl = strrchr(exe, '/');
    if (sl) {
      *sl = 0;
      static const char *cand[] = {"/fiat", "/../../build/fiat", "/../build/fiat"};
      for (int i = 0; i < 3; i++) {
        snprintf(buf, sizeof buf, "%s%s", exe, cand[i]);
        if (access(buf, X_OK) == 0) return buf;
      }
    }
  }
  return "build/fiat";
}

static void split_ws(char *s, char ***tok, int *nt, int *ct) {
  *nt = 0;
  while (*s) {
    while (*s && pyspace((unsigned char)*s)) s++;
    if (!*s) break;
    char *e = s;
    while (*e && !pyspace((unsigned char)*e)) e++;
    GROW(*tok, *nt, *ct); (*tok)[(*nt)++] = s;
    if (*e) *e++ = 0;
    s = e;
  }
}

static int helper_head(const char *h) {   /* re.match(r'(rv|x|a|l|kw)\.', head) */
  static const char *p[] = {"rv.", "x.", "a.", "l.", "kw."};
  for (int i = 0; i < 5; i++) if (!strncmp(h, p[i], strlen(p[i]))) return 1;
  return 0;
}

fm_dis *fm_dis_new(const char *lib_path, const char *fiat_path) {
  fm_dis *d = xmalloc(sizeof *d);
  d->pid = -1;
  Sb flat = {0}; sb_puts(&flat, "");
  char **seen = NULL; int nseen = 0, cseen = 0;
  int rc = flatten(&flat, lib_path, &seen, &nseen, &cseen);
  for (int i = 0; i < nseen; i++) free(seen[i]);
  free(seen);
  if (rc) { free(flat.d); fm_dis_free(d); return NULL; }
  const char *tdir = getenv("TMPDIR");
  Sb tp = {0}; sb_puts(&tp, tdir && *tdir ? tdir : "/tmp"); sb_puts(&tp, "/fmdisXXXXXX");
  if (!mkdtemp(tp.d)) { fm_seterr("dis: mkdtemp: %s", strerror(errno)); free(tp.d); free(flat.d); fm_dis_free(d); return NULL; }
  d->tmpdir = tp.d;
  const char *bn = strrchr(lib_path, '/'); bn = bn ? bn + 1 : lib_path;
  Sb fp = {0}; sb_puts(&fp, d->tmpdir); sb_putc(&fp, '/'); sb_puts(&fp, bn);
  d->tmpfile = fp.d;
  FILE *f = fopen(d->tmpfile, "wb");
  if (!f || fwrite(flat.d, 1, flat.n, f) != flat.n) { fm_seterr("dis: cannot write %s", d->tmpfile); if (f) fclose(f); free(flat.d); fm_dis_free(d); return NULL; }
  fclose(f); free(flat.d);

  const char *fiat = fiat_path ? fiat_path : default_fiat();
  int pin[2], pout[2];
  if (pipe(pin) || pipe(pout)) { fm_seterr("dis: pipe: %s", strerror(errno)); fm_dis_free(d); return NULL; }
  fflush(NULL);
  pid_t pid = fork();
  if (pid < 0) { fm_seterr("dis: fork: %s", strerror(errno)); fm_dis_free(d); return NULL; }
  if (pid == 0) {
    dup2(pin[0], 0); dup2(pout[1], 1);
    close(pin[0]); close(pin[1]); close(pout[0]); close(pout[1]);
    execl(fiat, fiat, "--probe", d->tmpfile, (char *)NULL);
    fprintf(stderr, "dis: cannot run %s: %s\n", fiat, strerror(errno));
    _exit(127);
  }
  close(pin[0]); close(pout[1]);
  d->pid = pid;
  d->to = fdopen(pin[1], "w"); d->from = fdopen(pout[0], "r");

  /* header: REG and RULE records until READY; other records (STATE, MEANS) are not ours */
  char *line = NULL; size_t lc = 0;
  char **tok = NULL; int nt = 0, ct = 0;
  int ready = 0;
  while (getline(&line, &lc, d->from) > 0) {
    split_ws(line, &tok, &nt, &ct);
    if (nt == 1 && !strcmp(tok[0], "READY")) { ready = 1; break; }
    if (!nt) continue;
    if (!strcmp(tok[0], "REG") && nt == 4) {
      int c = find_cls(d, tok[1]);
      if (c < 0) { GROW(d->cls, d->ncls, d->ccls); c = d->ncls++; memset(&d->cls[c], 0, sizeof d->cls[c]); d->cls[c].name = xstrdup(tok[1]); }
      RegClass *rc = &d->cls[c];
      i64 v = (i64)strtoll(tok[2], NULL, 10);
      int dup = 0;
      for (int i = 0; i < rc->n; i++) if (rc->val[i] == v) dup = 1;   /* setdefault: the first name stays */
      if (!dup) {
        if (rc->n == rc->cap) { rc->cap = rc->cap ? 2 * rc->cap : 16; rc->val = xrealloc(rc->val, (size_t)rc->cap * sizeof *rc->val);
                                rc->nm = xrealloc(rc->nm, (size_t)rc->cap * sizeof *rc->nm); }
        rc->val[rc->n] = v; rc->nm[rc->n++] = xstrdup(tok[3]);
      }
    } else if (!strcmp(tok[0], "RULE") && nt >= 3) {
      if (helper_head(tok[1])) continue;   /* helpers encode; they are not instructions (means.HELPER_PREFIXES) */
      Rule r = {0};
      int ci = 0, cn = 0;
      for (int k = 3; k < nt; k++) {
        const char *s = tok[k];
        Item it = {0};
        char *cls = NULL;
        if (!strncmp(s, "L:", 2)) { it.s = xstrdup(s + 2); it.name = -1; }
        else if (!strncmp(s, "C:", 2)) {
          const char *c2 = strchr(s + 2, ':');
          if (!c2) continue;
          it.s = xmalloc((size_t)(c2 - s - 2) + 1); memcpy(it.s, s + 2, (size_t)(c2 - s - 2));
          if (c2[1]) cls = xstrdup(c2 + 1);
        } else if (!strncmp(s, "W:", 2)) it.s = xstrdup(s + 2);
        else continue;
        if (strncmp(s, "L:", 2)) {
          int n = -1;
          for (int j = 0; j < r.nn; j++) if (!strcmp(r.names[j], it.s)) n = j;
          if (n < 0) { GROW(r.names, r.nn, cn); n = r.nn; r.names[r.nn++] = xstrdup(it.s); }
          it.name = n;
        }
        GROW(r.it, r.ni, ci);
        r.clsname = xrealloc(r.clsname, (size_t)ci * sizeof *r.clsname);
        r.clsname[r.ni] = cls;
        r.it[r.ni++] = it;
      }
      GROW(d->rules, d->nrules, d->crules);
      d->rules[d->nrules++] = r;
    }
  }
  free(line); free(tok);
  if (!ready) { fm_seterr("dis: %s --probe %s ended before READY", fiat, lib_path); fm_dis_free(d); return NULL; }

  /* resolve classes (all REG records are in by now) and the capture lists */
  for (int ri = 0; ri < d->nrules; ri++) {
    Rule *r = &d->rules[ri];
    r->capn = xmalloc((size_t)(r->ni + 1) * sizeof *r->capn);
    r->capc = xmalloc((size_t)(r->ni + 1) * sizeof *r->capc);
    r->freev = xmalloc((size_t)(r->ni + 1) * sizeof *r->freev);
    for (int i = 0; i < r->ni; i++) {
      Item *x = &r->it[i];
      x->cls = -1;
      if (x->name < 0) continue;
      if (r->clsname[i]) { x->cls = find_cls(d, r->clsname[i]); if (x->cls < 0) r->missing = 1; }
      r->capn[r->ncap] = x->name; r->capc[r->ncap++] = x->cls;
      if (!r->clsname[i]) r->freev[r->nfree++] = x->name;
    }
  }
  for (int ri = 0; ri < d->nrules; ri++) learn_rule(d, ri);
  /* stable sort by length, longest first (a counting sort): equal lengths keep their order of learning */
  {
    int maxL = d->maxL;
    int *cnt = xmalloc((size_t)(maxL + 2) * sizeof *cnt);
    for (int i = 0; i < d->nt; i++) cnt[maxL - d->t[i].L]++;
    for (int i = 1; i <= maxL; i++) cnt[i] += cnt[i - 1];
    Table *st = xmalloc((size_t)(d->nt + 1) * sizeof *st);
    for (int i = d->nt - 1; i >= 0; i--) st[--cnt[maxL - d->t[i].L]] = d->t[i];
    free(d->t); d->t = st; d->ct = d->nt + 1;
    free(cnt);
  }
  return d;
}

void fm_dis_free(fm_dis *d) {
  if (!d) return;
  if (d->to) fclose(d->to);
  if (d->from) fclose(d->from);
  if (d->pid > 0) { int st; waitpid(d->pid, &st, 0); }
  if (d->tmpfile) { unlink(d->tmpfile); free(d->tmpfile); }
  if (d->tmpdir) { rmdir(d->tmpdir); free(d->tmpdir); }
  for (int i = 0; i < d->ncls; i++) {
    for (int k = 0; k < d->cls[i].n; k++) free(d->cls[i].nm[k]);
    free(d->cls[i].nm); free(d->cls[i].val); free(d->cls[i].name);
  }
  free(d->cls);
  for (int i = 0; i < d->nrules; i++) {
    Rule *r = &d->rules[i];
    for (int k = 0; k < r->ni; k++) { free(r->it[k].s); free(r->clsname[k]); }
    for (int k = 0; k < r->nn; k++) free(r->names[k]);
    free(r->it); free(r->clsname); free(r->names); free(r->capn); free(r->capc); free(r->freev);
  }
  free(d->rules);
  for (int i = 0; i < d->nt; i++) {
    Table *t = &d->t[i];
    free(t->f0); free(t->mask); free(t->cn); free(t->cd); free(t->cq); free(t->bpv); free(t->bvec); free(t->bmm);
    free(t->base); free(t->fl); free(t->tops);
  }
  free(d->t);
  hm_free(&d->memo, asm_free);
  hm_free(&d->vmemo, free);
  free(d->tb.d);
  free(d);
}

/* ------------------------------------------------------------------ decoding (dis.py one, enum) */

static int same(const Asm *a, const uint8_t *data, int L) { return a && a->len == L && !memcmp(a->data, data, (size_t)L); }

/* vmemo values: "\1" true / "\0" false for checks, "\0" none or "\1TEXT" for enum */
static HEnt *vkey(fm_dis *d, int ti, int kind, u64 pos, const uint8_t *data, int L) {
  Sb k = {0};
  sb_put(&k, (const char *)&ti, sizeof ti);
  char kc = (char)kind; sb_put(&k, &kc, 1);
  if (kind == 1) sb_put(&k, (const char *)&pos, sizeof pos);
  sb_put(&k, (const char *)data, (size_t)L);
  HEnt *e = hm_find(&d->vmemo, k.d, k.n, 1);
  free(k.d);
  return e;
}

static int finish(fm_dis *d, const char *x, const uint8_t *data, int L, u64 pc, int plain, char *out, size_t cap,
                  int *size, int *pref) {
  size_t n = strlen(x);
  if (cap) { if (n >= cap) n = cap - 1; memcpy(out, x, n); out[n] = 0; }
  if (size) *size = L;
  if (plain && pref) *pref = same(fasm(d, x, pc, ""), data, L);
  return 1;
}

int fm_dis_one(fm_dis *d, const uint8_t *data, size_t len, u64 pc, int plain, char *out, size_t cap, int *size,
               int *pref) {
  int nwmax = (d->maxL + 7) / 8 + 1;
  u64 *dw = xmalloc((size_t)nwmax * 3 * sizeof *dw), *q = dw + nwmax, *w = q + nwmax;
  int lim = len < (size_t)d->maxL ? (int)len : d->maxL;
  int nnmax = 1;
  for (int i = 0; i < d->nrules; i++) if (d->rules[i].nn + 1 > nnmax) nnmax = d->rules[i].nn + 1;
  i128 *v = xmalloc((size_t)nnmax * sizeof *v);
  load_word(dw, nwmax, data, lim);
  int ok = 0;
  for (int ti = 0; ti < d->nt && !ok; ti++) {
    Table *t = &d->t[ti];
    if (t->L > lim || t->L == 0) continue;   /* L = 0: see the header */
    const Rule *r = &d->rules[t->rule];
    int nw = t->nw;
    memcpy(q, dw, (size_t)nw * sizeof *q);
    if (t->L % 8) q[nw - 1] &= ((u64)1 << (8 * (t->L % 8))) - 1;
    vxor(q, t->f0, nw);
    int out_of_span = 0;    /* bits no column moves cannot be solved away: the same verdict, sooner */
    for (int i = 0; i < nw; i++) if (q[i] & ~t->mask[i]) out_of_span = 1;
    if (out_of_span) continue;
    u64 m[64]; u64 *mp = t->nm <= 64 ? m : xmalloc((size_t)t->nm * sizeof *mp);
    memset(mp, 0, (size_t)t->nm * sizeof *mp);
    for (int b = 0; b < t->nb; b++)
      if (vbit(q, t->bpv[b])) { vxor(q, t->bvec + (size_t)b * (size_t)nw, nw); vxor(mp, t->bmm + (size_t)b * (size_t)t->nm, t->nm); }
    if (!vzero(q, nw)) { if (mp != m) free(mp); continue; }
    memcpy(v, t->base, (size_t)r->nn * sizeof *v);
    for (int j = 0; j < t->ncols; j++) if (vbit(mp, j)) v[t->cn[j]] += t->cd[j];
    if (mp != m) free(mp);
    if (t->rel) for (int k = 0; k < r->nfree; k++) v[r->freev[k]] += (i128)pc;
    const char *x = text(d, r, v);
    if (strchr(x, '?')) continue;
    /* the check's answer depends only on the bytes, and on the address for a pc-relative rule */
    HEnt *e = vkey(d, ti, t->rel ? 1 : 0, pc, data, t->L);
    if (!e->v) {
      char *xs = xstrdup(x);
      char *res = xmalloc(1);
      res[0] = (char)same(fasm(d, xs, pc, t->fl), data, t->L);
      e = vkey(d, ti, t->rel ? 1 : 0, pc, data, t->L);
      e->v = res;
      free(xs);
    }
    if (((char *)e->v)[0]) {
      char *xs = xstrdup(text(d, r, v));
      ok = finish(d, xs, data, t->L, pc, plain, out, cap, size, pref);
      free(xs);
    }
  }
  /* second pass for an encoding not linear in its immediate (AArch64 LSL is UBFM with immr = -n, imms = 63 - n):
     try each value of one small free immediate, linear-solve the rest, and keep what assembles to the bytes */
  for (int ti = 0; ti < d->nt && !ok; ti++) {
    Table *t = &d->t[ti];
    const Rule *r = &d->rules[t->rule];
    if (t->L > lim || t->rel || r->nfree != 1) continue;
    int n = r->freev[0], top = t->tops[n];
    if (!(0 < top && top <= 7)) continue;
    int nw = t->nw;
    memcpy(w, dw, (size_t)nw * sizeof *w);
    if (t->L % 8) w[nw - 1] &= ((u64)1 << (8 * (t->L % 8))) - 1;
    int outside = 0;
    for (int i = 0; i < nw; i++) if ((w[i] ^ t->f0[i]) & ~t->mask[i]) outside = 1;
    if (outside) continue;
    HEnt *e = vkey(d, ti, 2, 0, data, t->L);
    if (!e->v) {
      char *res = NULL;
      u64 *mm = xmalloc((size_t)(t->nm + 1) * sizeof *mm);
      for (int k = 0; k < 1 << top && !res; k++) {
        memcpy(v, t->base, (size_t)r->nn * sizeof *v);
        v[n] = k;
        memcpy(q, w, (size_t)nw * sizeof *q);
        vxor(q, t->f0, nw);
        for (int j = 0; j < t->ncols; j++) if (t->cn[j] == n && ((i128)k & t->cd[j])) vxor(q, t->cq + (size_t)j * (size_t)nw, nw);
        memset(mm, 0, (size_t)(t->nm + 1) * sizeof *mm);
        for (int b = 0; b < t->nb; b++)
          if (vbit(q, t->bpv[b])) { vxor(q, t->bvec + (size_t)b * (size_t)nw, nw); vxor(mm, t->bmm + (size_t)b * (size_t)t->nm, t->nm); }
        for (int j = 0; j < t->ncols; j++) if (t->cn[j] != n && vbit(mm, j)) v[t->cn[j]] += t->cd[j];
        const char *x = text(d, r, v);
        if (strchr(x, '?')) continue;
        char *xs = xstrdup(x);
        if (same(fasm(d, xs, pc, t->fl), data, t->L)) { res = xmalloc(strlen(xs) + 2); res[0] = 1; strcpy(res + 1, xs); }
        free(xs);
      }
      free(mm);
      if (!res) { res = xmalloc(1); res[0] = 0; }
      e = vkey(d, ti, 2, 0, data, t->L);
      e->v = res;
    }
    const char *res = e->v;
    if (res[0]) {
      char *xs = xstrdup(res + 1);
      ok = finish(d, xs, data, t->L, pc, plain, out, cap, size, pref);
      free(xs);
    }
  }
  free(dw); free(v);
  return ok;
}
