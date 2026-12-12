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
 * - Same tables as tools/dis.py (now removed): same probes in the same order, same tables in the same order
 *   (stable sort by length, longest first). Operand values are exact (signed 128-bit; no learned value leaves
 *   +-2^65), words and column masks are arbitrary-width bit vectors. Unlike dis.py, a free operand prints as its
 *   field's own bits, sign-extended (solve, `canon`), when that text assembles to the same bytes.
 * - Deterministic: no hash order or addresses reach the output. Floors plans are tried in first-seen order
 *   (`()` first); dis.py iterates a Python set there, whose order depends on PYTHONHASHSEED.
 * - One deliberate difference: a table whose encoding is empty (L = 0, e.g. `rt.forget_vol` in rv64) never
 *   matches. dis.py lets it match any bytes, so `all` loops forever on the first undecodable byte.
 * - Learning is cached (build/fiatm-cache, keyed by the library text and the fiat binary) and runs in
 *   FIATM_JOBS processes; both give exactly the tables of one cold single-process learn (sections below).
 * - Errors set the message fm_error() gives (fm_seterr) and return NULL; only running out of memory exits.
 *
 * Probe protocol (src/fiat_cli.c run_probe_mode): query `POS FLOORS\tTEXT`, FLOORS `path=arm,...`; answer
 * `OK HEX [path:arm:narms;...]` or `ERR`. */
#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif
#include "fm.h"
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#include <utime.h>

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
  pid_t pid; FILE *to, *from; char *tmpdir, *tmpfile, *fiat;
  char *flat, *libbase; size_t nflat;   /* the flattened library, written for the probe when it starts */
  int dead;                    /* the probe stopped answering: what was learned since is not to be trusted */
  int started;                 /* start_probe has run (lazily, when the tables came from the cache) */
  u64 key;                     /* cache key */
  RegClass *cls; int ncls, ccls;
  Rule *rules; int nrules, crules;
  Table *t; int nt, ct;
  HMap memo, vmemo;
  Sb tb;                       /* scratch text */
  int maxL;
  /* tables by one byte of the instruction (build_index): the tables, in order, that byte value b at byte ixpos
     allows are ixlist[ixoff[b]..ixoff[b + 1]); built on first use, NULL before */
  int ixpos, *ixoff, *ixlist;
  /* per table, for fm_dis_prefetch: candidates checked, and how many of them failed to assemble */
  int *tseen, *tfail;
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

static int start_probe(fm_dis *d, int parse);

static const Asm *fasm(fm_dis *d, const char *text, u64 pos, const char *fl) {
  Sb k = {0};
  sb_puts(&k, text); sb_putc(&k, 0);
  char pb[32]; snprintf(pb, sizeof pb, "%llu", (unsigned long long)pos);
  sb_puts(&k, pb); sb_putc(&k, 0); sb_puts(&k, fl);
  HEnt *e = hm_find(&d->memo, k.d, k.n, 0);
  if (e) { free(k.d); return e->v; }
  Asm *r = NULL;
  if (!d->started && start_probe(d, 0)) d->dead = 1;
  if (d->to) {
    fprintf(d->to, "%s %s\t%s\n", pb, fl, text);
    fflush(d->to);
    char *line = NULL; size_t lc = 0;
    ssize_t n = getline(&line, &lc, d->from);
    if (n <= 0) d->dead = 1;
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
  /* and pairs: each one-floor plan's own nodes floored again (x64 without REX and without displacement is two
     arms, of the rule and of its address helper); first-seen order after all one-floor plans */
  for (int p1 = 1, n1 = np; p1 < n1; p1++) {
    const Asm *a1 = fasm(d, text(d, r, zero), 0, plans[p1]);
    if (!a1) continue;
    size_t pl1 = strcspn(plans[p1], "=");
    for (int k = 0; k < a1->nnodes; k++) {
      if (strlen(a1->np[k]) == pl1 && !strncmp(a1->np[k], plans[p1], pl1)) continue;
      for (int i = 1; i < a1->nna[k]; i++) {
        Sb s = {0}, t = {0}; char ib[16];
        snprintf(ib, sizeof ib, "%d", i);
        sb_puts(&s, plans[p1]); sb_putc(&s, ','); sb_puts(&s, a1->np[k]); sb_putc(&s, '='); sb_puts(&s, ib);
        sb_puts(&t, a1->np[k]); sb_putc(&t, '='); sb_puts(&t, ib); sb_putc(&t, ','); sb_puts(&t, plans[p1]);
        int dup = 0;
        for (int j = 0; j < np; j++) if (!strcmp(plans[j], s.d) || !strcmp(plans[j], t.d)) dup = 1;
        free(t.d);
        if (dup) free(s.d); else { GROW(plans, np, cp); plans[np++] = s.d; }
      }
    }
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

/* ------------------------------------------------------------------ the probe process */

static void drop_tmp(fm_dis *d) {
  if (d->tmpfile) { unlink(d->tmpfile); free(d->tmpfile); d->tmpfile = NULL; }
  if (d->tmpdir) { rmdir(d->tmpdir); free(d->tmpdir); d->tmpdir = NULL; }
}

/* Start `fiat --probe` on the flattened library and read its header (REG and RULE records until READY; other
   records such as STATE and MEANS are not ours). parse = 0 (tables from the cache): the header is skipped. */
static int start_probe(fm_dis *d, int parse) {
  d->started = 1;
  /* the flattened library in a private temporary directory, removed as soon as the probe has read it */
  const char *tdir = getenv("TMPDIR");
  Sb tp = {0}; sb_puts(&tp, tdir && *tdir ? tdir : "/tmp"); sb_puts(&tp, "/fmdisXXXXXX");
  if (!mkdtemp(tp.d)) { fm_seterr("dis: mkdtemp: %s", strerror(errno)); free(tp.d); return -1; }
  d->tmpdir = tp.d;
  Sb fp = {0}; sb_puts(&fp, d->tmpdir); sb_putc(&fp, '/'); sb_puts(&fp, d->libbase);
  d->tmpfile = fp.d;
  FILE *f = fopen(d->tmpfile, "wb");
  int wok = f && fwrite(d->flat, 1, d->nflat, f) == d->nflat;
  if (f && fclose(f)) wok = 0;
  if (!wok) { fm_seterr("dis: cannot write %s", d->tmpfile); drop_tmp(d); return -1; }
  int pin[2], pout[2];
  if (pipe(pin)) { fm_seterr("dis: pipe: %s", strerror(errno)); drop_tmp(d); return -1; }
  if (pipe(pout)) { fm_seterr("dis: pipe: %s", strerror(errno)); close(pin[0]); close(pin[1]); drop_tmp(d); return -1; }
  /* no other process (a learning worker's probe) may hold these: EOF must reach the probe when we close */
  fcntl(pin[0], F_SETFD, FD_CLOEXEC); fcntl(pin[1], F_SETFD, FD_CLOEXEC);
  fcntl(pout[0], F_SETFD, FD_CLOEXEC); fcntl(pout[1], F_SETFD, FD_CLOEXEC);
  fflush(NULL);
  pid_t pid = fork();
  if (pid < 0) {
    fm_seterr("dis: fork: %s", strerror(errno));
    close(pin[0]); close(pin[1]); close(pout[0]); close(pout[1]);
    drop_tmp(d);
    return -1;
  }
  if (pid == 0) {
    dup2(pin[0], 0); dup2(pout[1], 1);
    close(pin[0]); close(pin[1]); close(pout[0]); close(pout[1]);
    execl(d->fiat, d->fiat, "--probe", d->tmpfile, (char *)NULL);
    fprintf(stderr, "dis: cannot run %s: %s\n", d->fiat, strerror(errno));
    _exit(127);
  }
  close(pin[0]); close(pout[1]);
  d->pid = pid;
  d->to = fdopen(pin[1], "w"); d->from = fdopen(pout[0], "r");
  char *line = NULL; size_t lc = 0;
  char **tok = NULL; int nt = 0, ct = 0;
  int ready = 0;
  while (getline(&line, &lc, d->from) > 0) {
    split_ws(line, &tok, &nt, &ct);
    if (nt == 1 && !strcmp(tok[0], "READY")) { ready = 1; break; }
    if (!nt || !parse) continue;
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
  drop_tmp(d);   /* the probe has read the library: it keeps it in memory from here on */
  if (!ready) {
    fm_seterr("dis: %s --probe %s ended before READY", d->fiat, d->libbase);
    fclose(d->to); fclose(d->from); d->to = d->from = NULL;
    return -1;
  }
  return 0;
}

/* ------------------------------------------------------------------ the learned-decoder cache
 *
 * build/fiatm-cache/dis-LIB-KEY.bin beside the fiat binary. KEY: 64-bit FNV-1a over CACHE_VERSION, the
 * flattened library text and the bytes of the fiat binary, so a change to any of them misses. The file holds
 * everything decoding reads (register names, rule patterns, tables), little-endian fixed widths, no pointers;
 * not the probe answers (decoding checks assemble at the statement's address, which learning never used);
 * it ends with the FNV-1a of all bytes before it. A file that does not parse in full is ignored and rewritten.
 * Written to a temporary name and renamed, so a reader never sees half a file. FIATM_NO_CACHE=1 disables it. */

#define CACHE_MAGIC "FMDIS\x1a\r\n"
#define CACHE_VERSION "fm-dis-cache 1"

static u64 fnv_more(u64 h, const void *p, size_t n) {
  const unsigned char *k = p;
  for (size_t i = 0; i < n; i++) { h ^= k[i]; h *= 1099511628211ull; }
  return h;
}

typedef struct { Sb b; } W;
static void w_u64(W *w, u64 v) { char c[8]; for (int i = 0; i < 8; i++) c[i] = (char)(v >> (8 * i)); sb_put(&w->b, c, 8); }
static void w_i32(W *w, int v) { u64 u = (uint32_t)v; char c[4]; for (int i = 0; i < 4; i++) c[i] = (char)(u >> (8 * i)); sb_put(&w->b, c, 4); }
static void w_i128(W *w, i128 v) { unsigned __int128 u = (unsigned __int128)v; w_u64(w, (u64)u); w_u64(w, (u64)(u >> 64)); }
static void w_str(W *w, const char *s) { if (!s) { w_i32(w, -1); return; } w_i32(w, (int)strlen(s)); sb_put(&w->b, s, strlen(s)); }

typedef struct { const unsigned char *p; size_t n, at; int bad; } R;
static int r_need(R *r, size_t k) { if (r->bad || r->n - r->at < k) { r->bad = 1; return 0; } return 1; }
static u64 r_u64(R *r) {
  if (!r_need(r, 8)) return 0;
  u64 v = 0;
  for (int i = 0; i < 8; i++) v |= (u64)r->p[r->at + (size_t)i] << (8 * i);
  r->at += 8; return v;
}
static int r_i32(R *r) {
  if (!r_need(r, 4)) return 0;
  uint32_t v = 0;
  for (int i = 0; i < 4; i++) v |= (uint32_t)r->p[r->at + (size_t)i] << (8 * i);
  r->at += 4; return (int)(int32_t)v;
}
static int r_count(R *r, int lim) {   /* a count in 0..lim, else the file is bad */
  int v = r_i32(r);
  if (v < 0 || v > lim) { r->bad = 1; return 0; }
  return v;
}
static i128 r_i128(R *r) { u64 lo = r_u64(r), hi = r_u64(r); return (i128)(((unsigned __int128)hi << 64) | lo); }
static char *r_str(R *r) {
  int n = r_i32(r);
  if (n == -1 && !r->bad) return NULL;
  if (n < 0 || !r_need(r, (size_t)n)) { r->bad = 1; return xstrdup(""); }
  char *s = xmalloc((size_t)n + 1);
  memcpy(s, r->p + r->at, (size_t)n); r->at += (size_t)n;
  return s;
}

static void write_table(W *wp, const fm_dis *d, const Table *t) {
  const Rule *r = &d->rules[t->rule];
  w_i32(wp, t->rule); w_i32(wp, t->L); w_i32(wp, t->ncols); w_i32(wp, t->nb); w_i32(wp, t->rel);
  for (int k = 0; k < t->nw; k++) { w_u64(wp, t->f0[k]); w_u64(wp, t->mask[k]); }
  for (int j = 0; j < t->ncols; j++) {
    w_i32(wp, t->cn[j]); w_i128(wp, t->cd[j]);
    for (int k = 0; k < t->nw; k++) w_u64(wp, t->cq[(size_t)j * (size_t)t->nw + (size_t)k]);
  }
  for (int b = 0; b < t->nb; b++) {
    w_i32(wp, t->bpv[b]);
    for (int k = 0; k < t->nw; k++) w_u64(wp, t->bvec[(size_t)b * (size_t)t->nw + (size_t)k]);
    for (int k = 0; k < t->nm; k++) w_u64(wp, t->bmm[(size_t)b * (size_t)t->nm + (size_t)k]);
  }
  for (int k = 0; k < r->nn; k++) { w_i128(wp, t->base[k]); w_i32(wp, t->tops[k]); }
  w_str(wp, t->fl);
}

/* one table; t starts zeroed, so a partial read frees cleanly; r->bad on any inconsistency */
static void read_table(R *rp, const fm_dis *d, Table *t, int maxL) {
  if (rp->bad) return;
  t->rule = r_count(rp, d->nrules - 1); t->L = r_count(rp, maxL);
  t->ncols = r_count(rp, 1 << 24); t->nb = r_count(rp, t->ncols); t->rel = r_i32(rp);
  if (rp->bad) return;
  t->nw = (t->L + 7) / 8; t->nm = (t->ncols + 63) / 64;
  int nw = t->nw, nm = t->nm, nn = d->rules[t->rule].nn;
  size_t need = (size_t)nw * 16 + (size_t)t->ncols * (20 + (size_t)nw * 8) + (size_t)t->nb * (4 + (size_t)(nw + nm) * 8)
                + (size_t)nn * 20;
  if (!r_need(rp, need)) return;
  t->f0 = xmalloc((size_t)(nw + 1) * 8); t->mask = xmalloc((size_t)(nw + 1) * 8);
  for (int j = 0; j < nw; j++) { t->f0[j] = r_u64(rp); t->mask[j] = r_u64(rp); }
  t->cn = xmalloc((size_t)(t->ncols + 1) * sizeof *t->cn); t->cd = xmalloc((size_t)(t->ncols + 1) * sizeof *t->cd);
  t->cq = xmalloc((size_t)(t->ncols + 1) * (size_t)(nw + 1) * 8);
  for (int j = 0; j < t->ncols; j++) {
    t->cn[j] = r_i32(rp); t->cd[j] = r_i128(rp);
    if (t->cn[j] < 0 || t->cn[j] >= nn) rp->bad = 1;
    for (int w = 0; w < nw; w++) t->cq[(size_t)j * (size_t)nw + (size_t)w] = r_u64(rp);
  }
  t->bpv = xmalloc((size_t)(t->nb + 1) * sizeof *t->bpv);
  t->bvec = xmalloc((size_t)(t->nb + 1) * (size_t)(nw + 1) * 8);
  t->bmm = xmalloc((size_t)(t->nb + 1) * (size_t)(nm + 1) * 8);
  for (int b = 0; b < t->nb; b++) {
    t->bpv[b] = r_i32(rp);
    if (t->bpv[b] < 0 || t->bpv[b] >= 64 * nw) rp->bad = 1;
    for (int w = 0; w < nw; w++) t->bvec[(size_t)b * (size_t)nw + (size_t)w] = r_u64(rp);
    for (int w = 0; w < nm; w++) t->bmm[(size_t)b * (size_t)nm + (size_t)w] = r_u64(rp);
  }
  t->base = xmalloc((size_t)(nn + 1) * sizeof *t->base); t->tops = xmalloc((size_t)(nn + 1) * sizeof *t->tops);
  for (int j = 0; j < nn; j++) { t->base[j] = r_i128(rp); t->tops[j] = r_i32(rp); }
  t->fl = r_str(rp);
  if (!t->fl) rp->bad = 1;
}

static void cache_save(fm_dis *d, const char *path) {
  W w = {{0}};
  sb_put(&w.b, CACHE_MAGIC, 8);
  w_str(&w, CACHE_VERSION);
  w_u64(&w, d->key);
  w_i32(&w, d->ncls);
  for (int i = 0; i < d->ncls; i++) {
    const RegClass *c = &d->cls[i];
    w_str(&w, c->name); w_i32(&w, c->n);
    for (int k = 0; k < c->n; k++) { w_u64(&w, (u64)c->val[k]); w_str(&w, c->nm[k]); }
  }
  w_i32(&w, d->nrules);
  for (int i = 0; i < d->nrules; i++) {
    const Rule *r = &d->rules[i];
    w_i32(&w, r->ni);
    for (int k = 0; k < r->ni; k++) { w_str(&w, r->it[k].s); w_i32(&w, r->it[k].name); w_i32(&w, r->it[k].cls); }
    w_i32(&w, r->nn);
    for (int k = 0; k < r->nn; k++) w_str(&w, r->names[k]);
    w_i32(&w, r->ncap);
    for (int k = 0; k < r->ncap; k++) { w_i32(&w, r->capn[k]); w_i32(&w, r->capc[k]); }
    w_i32(&w, r->nfree);
    for (int k = 0; k < r->nfree; k++) w_i32(&w, r->freev[k]);
    w_i32(&w, r->missing);
  }
  w_i32(&w, d->maxL);
  w_i32(&w, d->nt);
  for (int i = 0; i < d->nt; i++) write_table(&w, d, &d->t[i]);
  w_u64(&w, fnv_more(1469598103934665603ull, w.b.d, w.b.n));
  /* atomically: a temporary name in the same directory, then rename */
  Sb tmp = {0};
  char pb[32]; snprintf(pb, sizeof pb, ".%ld.tmp", (long)getpid());
  sb_puts(&tmp, path); sb_puts(&tmp, pb);
  FILE *f = fopen(tmp.d, "wb");
  int ok = f && fwrite(w.b.d, 1, w.b.n, f) == w.b.n;
  if (f && fclose(f)) ok = 0;
  if (!ok || rename(tmp.d, path)) { unlink(tmp.d); fm_seterr("dis: cannot write the cache %s", path); }
  free(tmp.d); free(w.b.d);
}

/* 0: loaded; -1: missing or not valid (d left without rules and tables) */
static int cache_load(fm_dis *d, const char *path) {
  FILE *f = fopen(path, "rb");
  if (!f) return -1;
  Sb raw = {0};
  char buf[65536]; size_t k;
  while ((k = fread(buf, 1, sizeof buf, f)) > 0) sb_put(&raw, buf, k);
  fclose(f);
  R r = {(const unsigned char *)raw.d, raw.n, 0, 0};
  if (raw.n < 16 || memcmp(raw.d, CACHE_MAGIC, 8)) { free(raw.d); return -1; }
  R tail = {(const unsigned char *)raw.d, raw.n, raw.n - 8, 0};
  if (r_u64(&tail) != fnv_more(1469598103934665603ull, raw.d, raw.n - 8)) { free(raw.d); return -1; }
  r.n = raw.n - 8; r.at = 8;
  char *ver = r_str(&r);
  int good = ver && !strcmp(ver, CACHE_VERSION) && r_u64(&r) == d->key && !r.bad;
  free(ver);
  if (!good) { free(raw.d); return -1; }
  const int LIM = 1 << 24;
  d->ncls = d->ccls = r_count(&r, LIM);
  d->cls = xmalloc((size_t)(d->ncls + 1) * sizeof *d->cls);
  for (int i = 0; i < d->ncls && !r.bad; i++) {
    RegClass *c = &d->cls[i];
    c->name = r_str(&r); c->n = c->cap = r_count(&r, LIM);
    c->val = xmalloc((size_t)(c->n + 1) * sizeof *c->val); c->nm = xmalloc((size_t)(c->n + 1) * sizeof *c->nm);
    for (int j = 0; j < c->n && !r.bad; j++) { c->val[j] = (i64)r_u64(&r); c->nm[j] = r_str(&r); }
    if (!c->name || !c->nm) r.bad = 1;
  }
  if (!r.bad) {
    d->nrules = d->crules = r_count(&r, LIM);
    d->rules = xmalloc((size_t)(d->nrules + 1) * sizeof *d->rules);
  }
  for (int i = 0; i < d->nrules && !r.bad; i++) {
    Rule *ru = &d->rules[i];
    ru->ni = r_count(&r, LIM);
    ru->it = xmalloc((size_t)(ru->ni + 1) * sizeof *ru->it);
    ru->clsname = xmalloc((size_t)(ru->ni + 1) * sizeof *ru->clsname);
    for (int j = 0; j < ru->ni && !r.bad; j++) { ru->it[j].s = r_str(&r); ru->it[j].name = r_i32(&r); ru->it[j].cls = r_i32(&r); }
    ru->nn = r_count(&r, LIM);
    ru->names = xmalloc((size_t)(ru->nn + 1) * sizeof *ru->names);
    for (int j = 0; j < ru->nn && !r.bad; j++) ru->names[j] = r_str(&r);
    ru->ncap = r_count(&r, ru->ni);
    ru->capn = xmalloc((size_t)(ru->ni + 1) * sizeof *ru->capn);
    ru->capc = xmalloc((size_t)(ru->ni + 1) * sizeof *ru->capc);
    ru->freev = xmalloc((size_t)(ru->ni + 1) * sizeof *ru->freev);
    for (int j = 0; j < ru->ncap && !r.bad; j++) { ru->capn[j] = r_i32(&r); ru->capc[j] = r_i32(&r); }
    ru->nfree = r_count(&r, ru->ni);
    for (int j = 0; j < ru->nfree && !r.bad; j++) ru->freev[j] = r_i32(&r);
    ru->missing = r_i32(&r);
    /* every index in range: a decoder from a bad file must not read outside its arrays */
    for (int j = 0; j < ru->ni && !r.bad; j++) {
      const Item *x = &ru->it[j];
      if (!x->s || x->name < -1 || x->name >= ru->nn || x->cls < -1 || x->cls >= d->ncls) r.bad = 1;
    }
    for (int j = 0; j < ru->nn && !r.bad; j++) if (!ru->names[j]) r.bad = 1;
    for (int j = 0; j < ru->ncap && !r.bad; j++)
      if (ru->capn[j] < 0 || ru->capn[j] >= ru->nn || ru->capc[j] < -1 || ru->capc[j] >= d->ncls) r.bad = 1;
    for (int j = 0; j < ru->nfree && !r.bad; j++) if (ru->freev[j] < 0 || ru->freev[j] >= ru->nn) r.bad = 1;
  }
  if (!r.bad) {
    d->maxL = r_count(&r, 1 << 20);
    d->nt = d->ct = r_count(&r, LIM);
    d->t = xmalloc((size_t)(d->nt + 1) * sizeof *d->t);
  }
  for (int i = 0; i < d->nt && !r.bad; i++) read_table(&r, d, &d->t[i], d->maxL);
  if (r.bad || r.at != r.n) {
    /* the caller forgets what was read (all arrays start zeroed, so a partial read frees cleanly) and relearns */
    free(raw.d);
    return -1;
  }
  free(raw.d);
  return 0;
}

/* free d's tables only */
static void forget_only_tables(fm_dis *d) {
  for (int i = 0; i < d->nt; i++) {
    Table *t = &d->t[i];
    free(t->f0); free(t->mask); free(t->cn); free(t->cd); free(t->cq); free(t->bpv); free(t->bvec); free(t->bmm);
    free(t->base); free(t->fl); free(t->tops);
  }
  free(d->t); d->t = NULL; d->nt = d->ct = 0;
}

/* forget a partly loaded cache (classes, rules, tables), as if nothing was read */
static void forget_tables(fm_dis *d) {
  for (int i = 0; i < d->ncls; i++) {
    for (int k = 0; k < d->cls[i].n; k++) free(d->cls[i].nm ? d->cls[i].nm[k] : NULL);
    free(d->cls[i].nm); free(d->cls[i].val); free(d->cls[i].name);
  }
  free(d->cls); d->cls = NULL; d->ncls = d->ccls = 0;
  for (int i = 0; i < d->nrules; i++) {
    Rule *r = &d->rules[i];
    for (int k = 0; k < r->ni; k++) { if (r->it) free(r->it[k].s); if (r->clsname) free(r->clsname[k]); }
    for (int k = 0; k < r->nn; k++) if (r->names) free(r->names[k]);
    free(r->it); free(r->clsname); free(r->names); free(r->capn); free(r->capc); free(r->freev);
  }
  free(d->rules); d->rules = NULL; d->nrules = d->crules = 0;
  for (int i = 0; i < d->nt; i++) {
    Table *t = &d->t[i];
    free(t->f0); free(t->mask); free(t->cn); free(t->cd); free(t->cq); free(t->bpv); free(t->bvec); free(t->bmm);
    free(t->base); free(t->fl); free(t->tops);
  }
  free(d->t); d->t = NULL; d->nt = d->ct = 0;
  d->maxL = 0;
}

static char *cache_path(fm_dis *d, const char *lib_path) {
  if (getenv("FIATM_NO_CACHE") && !strcmp(getenv("FIATM_NO_CACHE"), "1")) return NULL;
  Sb p = {0};
  const char *sl = strrchr(d->fiat, '/');
  if (sl) sb_put(&p, d->fiat, (size_t)(sl - d->fiat)); else sb_puts(&p, ".");
  sb_puts(&p, "/fiatm-cache");
  if (mkdir(p.d, 0777) && errno != EEXIST) { free(p.d); return NULL; }
  const char *bn = strrchr(lib_path, '/'); bn = bn ? bn + 1 : lib_path;
  size_t bl = strlen(bn);
  if (bl > 3 && !strcmp(bn + bl - 3, ".fi")) bl -= 3;
  char kb[24]; snprintf(kb, sizeof kb, "%016llx", (unsigned long long)d->key);
  sb_puts(&p, "/dis-"); sb_put(&p, bn, bl); sb_putc(&p, '-'); sb_puts(&p, kb); sb_puts(&p, ".bin");
  return p.d;
}

/* ------------------------------------------------------------------ learning in parallel
 *
 * FIATM_JOBS processes (default: online CPUs; 1: all in this one). Rule ri goes to share ri % jobs; share 0 is
 * learned here, each other share in a forked worker with its own `fiat --probe`, which sends its tables back
 * through a pipe (write_table records, then the FNV-1a of them). learn_rule reads nothing learned for another
 * rule (only REG, the rule itself and probe answers, which depend only on the query), so merging the shares
 * back in rule order gives exactly the tables of a single-process learn, whatever order workers finish in. The
 * length sort and the decoding passes (`one`, `enum`) run after the merge. A worker that fails (no probe, a
 * crash, a short or corrupt answer) has its share relearned here, so the result never depends on it. */

typedef struct { Table *t; int n; } Share;

static void take_tables(fm_dis *d, Share *sh) { sh->t = d->t; sh->n = d->nt; d->t = NULL; d->nt = d->ct = 0; }

static void learn_share(fm_dis *d, int k, int jobs) {
  for (int ri = k; ri < d->nrules; ri += jobs) learn_rule(d, ri);
}

static int write_all(int fd, const char *p, size_t n) {
  while (n) {
    ssize_t w = write(fd, p, n);
    if (w < 0) { if (errno == EINTR) continue; return -1; }
    p += w; n -= (size_t)w;
  }
  return 0;
}

static void worker(fm_dis *d, int k, int jobs, int fd) {
  /* the parent's probe is not ours: drop our copies of its pipes, start our own */
  if (d->to) fclose(d->to);
  if (d->from) fclose(d->from);
  d->to = d->from = NULL; d->pid = -1; d->started = 0;
  if (start_probe(d, 0)) _exit(1);
  learn_share(d, k, jobs);
  if (d->dead) _exit(1);
  W w = {{0}};
  w_i32(&w, d->nt);
  for (int i = 0; i < d->nt; i++) write_table(&w, d, &d->t[i]);
  w_u64(&w, fnv_more(1469598103934665603ull, w.b.d, w.b.n));
  int rc = write_all(fd, w.b.d, w.b.n);
  close(fd);
  fclose(d->to); fclose(d->from);
  int st; waitpid(d->pid, &st, 0);
  _exit(rc ? 1 : 0);
}

/* read a worker's answer; 0 and its tables, or -1 */
static int read_share(fm_dis *d, int fd, Share *sh) {
  Sb raw = {0};
  char buf[65536];
  for (;;) {
    ssize_t n = read(fd, buf, sizeof buf);
    if (n < 0 && errno == EINTR) continue;
    if (n <= 0) break;
    sb_put(&raw, buf, (size_t)n);
  }
  if (raw.n < 12) { free(raw.d); return -1; }
  R tail = {(const unsigned char *)raw.d, raw.n, raw.n - 8, 0};
  if (r_u64(&tail) != fnv_more(1469598103934665603ull, raw.d, raw.n - 8)) { free(raw.d); return -1; }
  R r = {(const unsigned char *)raw.d, raw.n - 8, 0, 0};
  sh->n = r_count(&r, 1 << 24);
  sh->t = xmalloc((size_t)(sh->n + 1) * sizeof *sh->t);
  for (int i = 0; i < sh->n && !r.bad; i++) read_table(&r, d, &sh->t[i], 1 << 20);
  free(raw.d);
  if (r.bad || r.at != r.n) {
    d->t = sh->t; d->nt = sh->n; forget_only_tables(d);
    sh->t = NULL; sh->n = 0;
    return -1;
  }
  return 0;
}

static void learn_all(fm_dis *d) {
  const char *e = getenv("FIATM_JOBS");
  long jobs = e && *e ? strtol(e, NULL, 10) : sysconf(_SC_NPROCESSORS_ONLN);
  if (jobs > d->nrules) jobs = d->nrules;
  if (jobs < 2) { learn_share(d, 0, 1); return; }
  int J = (int)jobs;
  pid_t *pid = xmalloc((size_t)J * sizeof *pid);
  int *fd = xmalloc((size_t)J * sizeof *fd);
  Share *sh = xmalloc((size_t)J * sizeof *sh);
  fflush(NULL);
  for (int k = 1; k < J; k++) {
    int p[2];
    pid[k] = -1; fd[k] = -1;
    if (pipe(p)) continue;                           /* relearned here below */
    fcntl(p[0], F_SETFD, FD_CLOEXEC); fcntl(p[1], F_SETFD, FD_CLOEXEC);
    pid[k] = fork();
    if (pid[k] == 0) { close(p[0]); worker(d, k, J, p[1]); }
    close(p[1]);
    if (pid[k] < 0) { close(p[0]); continue; }
    fd[k] = p[0];
  }
  learn_share(d, 0, J);
  take_tables(d, &sh[0]);
  for (int k = 1; k < J; k++) {
    int ok = -1;
    if (fd[k] >= 0) { ok = read_share(d, fd[k], &sh[k]); close(fd[k]); }
    if (pid[k] > 0) {
      int st;
      while (waitpid(pid[k], &st, 0) < 0 && errno == EINTR) {}
      if (!WIFEXITED(st) || WEXITSTATUS(st)) ok = -1;
    }
    if (ok) {
      if (sh[k].t) { d->t = sh[k].t; d->nt = sh[k].n; forget_only_tables(d); }
      learn_share(d, k, J);
      take_tables(d, &sh[k]);
    }
  }
  /* merge in rule order: a rule's tables are contiguous in its share, in the order it learned them */
  int total = 0, *at = xmalloc((size_t)J * sizeof *at);
  for (int k = 0; k < J; k++) { total += sh[k].n; at[k] = 0; }
  d->t = xmalloc((size_t)(total + 1) * sizeof *d->t); d->nt = 0; d->ct = total + 1; d->maxL = 0;
  for (int ri = 0; ri < d->nrules; ri++) {
    Share *s = &sh[ri % J];
    while (at[ri % J] < s->n && s->t[at[ri % J]].rule == ri) {
      Table *t = &s->t[at[ri % J]++];
      if (t->L > d->maxL) d->maxL = t->L;
      d->t[d->nt++] = *t;
    }
  }
  for (int k = 0; k < J; k++) free(sh[k].t);
  free(at); free(sh); free(fd); free(pid);
}

fm_dis *fm_dis_new(const char *lib_path, const char *fiat_path) {
  fm_dis *d = xmalloc(sizeof *d);
  const char *bn;
  d->pid = -1;
  Sb flat = {0}; sb_puts(&flat, "");
  char **seen = NULL; int nseen = 0, cseen = 0;
  int rc = flatten(&flat, lib_path, &seen, &nseen, &cseen);
  for (int i = 0; i < nseen; i++) free(seen[i]);
  free(seen);
  if (rc) { free(flat.d); fm_dis_free(d); return NULL; }
  d->libbase = xstrdup((bn = strrchr(lib_path, '/')) ? bn + 1 : lib_path);
  d->fiat = xstrdup(fiat_path ? fiat_path : default_fiat());

  /* the cache key: version, library text, fiat binary */
  u64 h = fnv_more(1469598103934665603ull, CACHE_VERSION, sizeof CACHE_VERSION);
  h = fnv_more(h, flat.d, flat.n);
  d->flat = flat.d; d->nflat = flat.n;
  FILE *fb = fopen(d->fiat, "rb");
  if (!fb) { fm_seterr("dis: cannot read %s: %s", d->fiat, strerror(errno)); fm_dis_free(d); return NULL; }
  char buf[65536]; size_t k;
  while ((k = fread(buf, 1, sizeof buf, fb)) > 0) h = fnv_more(h, buf, k);
  fclose(fb);
  d->key = h;
  char *cpath = cache_path(d, lib_path);
  if (cpath && cache_load(d, cpath) == 0) {   /* the probe starts on first use */
    utime(cpath, NULL);   /* marks the file as in use: a cache kept between runs (CI) drops files no run touched */
    free(cpath);
    return d;
  }
  forget_tables(d);

  if (start_probe(d, 1)) { free(cpath); fm_dis_free(d); return NULL; }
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
  learn_all(d);
  if (d->dead) { fm_seterr("dis: %s --probe stopped answering while learning", d->fiat); free(cpath); fm_dis_free(d); return NULL; }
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
  if (cpath) cache_save(d, cpath);
  free(cpath);
  return d;
}

void fm_dis_free(fm_dis *d) {
  if (!d) return;
  if (d->to) fclose(d->to);
  if (d->from) fclose(d->from);
  if (d->pid > 0) { int st; waitpid(d->pid, &st, 0); }
  drop_tmp(d);
  free(d->fiat); free(d->flat); free(d->libbase);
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
  free(d->ixoff); free(d->ixlist); free(d->tseen); free(d->tfail);
  hm_free(&d->memo, asm_free);
  hm_free(&d->vmemo, free);
  free(d->tb.d);
  free(d);
}

/* ------------------------------------------------------------------ decoding (dis.py one, enum) */

static int same(const Asm *a, const uint8_t *data, int L) { return a && a->len == L && !memcmp(a->data, data, (size_t)L); }

/* An index of the tables by one byte of the instruction, so that decoding solves only the tables that byte allows
   instead of all of them (thousands; solving was most of a decode). Table t can match byte value b at position p
   only if (b ^ f0) & ~mask is 0 in that byte, the first test solve makes; a table no longer than p is in every
   list, and an empty table (L = 0) in none, as solve never matches it. Lists keep table order, so the first match
   is the same table as in a full scan. The position is the one of bytes 0-3 with the shortest lists in total. */
static int ixbyte(const u64 *w, int p) { return (int)(w[p / 8] >> (8 * (p % 8)) & 0xff); }
static void build_index(fm_dis *d) {
  long best = -1;
  int pos = 0, top = d->maxL < 4 ? d->maxL : 4;
  for (int p = 0; p < top; p++) {
    long cost = 0;
    for (int ti = 0; ti < d->nt; ti++) {
      const Table *t = &d->t[ti];
      if (t->L == 0) continue;
      int m = ixbyte(t->mask, p), free_bits = 0;
      for (; m; m >>= 1) free_bits += m & 1;
      cost += t->L <= p ? 256 : 1L << free_bits;
    }
    if (best < 0 || cost < best) { best = cost; pos = p; }
  }
  d->ixpos = pos;
  d->ixoff = xmalloc(257 * sizeof *d->ixoff);
  int n = 0, cap = 0;
  d->ixlist = NULL;
  for (int b = 0; b < 256; b++) {
    d->ixoff[b] = n;
    for (int ti = 0; ti < d->nt; ti++) {
      const Table *t = &d->t[ti];
      if (t->L == 0) continue;
      if (t->L > pos && ((b ^ ixbyte(t->f0, pos)) & ~ixbyte(t->mask, pos) & 0xff)) continue;
      if (n == cap) { cap = cap ? 2 * cap : 1024; d->ixlist = xrealloc(d->ixlist, (size_t)cap * sizeof *d->ixlist); }
      d->ixlist[n++] = ti;
    }
  }
  d->ixoff[256] = n;
}
/* The tables to try, in order, for an instruction whose first lim bytes are data: [*lo, *hi) of d->ixlist. With
   fewer bytes than the index position, every table that fits is in any list. */
static void candidates(fm_dis *d, const uint8_t *data, int lim, int *lo, int *hi) {
  if (!d->ixoff) build_index(d);
  int b = lim > d->ixpos ? data[d->ixpos] : 0;
  *lo = d->ixoff[b]; *hi = d->ixoff[b + 1];
}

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

/* The text table ti solves the first bytes to (in d->tb), or NULL: too short, no solution, or a value no
   register of its class has. q and v are scratch of the sizes fm_dis_one allocates. */
/* canon: a table learned from -1 (a free operand counting down) solves a w-bit field to u - 2^w, with every bit
   the encoding ignores set (RV64 `auipc` drops the low 12). The source more likely wrote the field's own bits,
   sign-extended from bit w - 1 (`add x6, x6, 7`, not -4089; `auipc x16, 0`, not 4095), so solve gives that and sets
   *moved. The caller checks that text first and falls back to the raw one (canon 0) if it does not assemble. */
static const char *solve(fm_dis *d, int ti, const u64 *dw, u64 *q, i128 *v, int lim, u64 pc, int canon, int *moved) {
  if (moved) *moved = 0;
  Table *t = &d->t[ti];
  if (t->L > lim || t->L == 0) return NULL;   /* L = 0: see the header */
  const Rule *r = &d->rules[t->rule];
  int nw = t->nw;
  memcpy(q, dw, (size_t)nw * sizeof *q);
  if (t->L % 8) q[nw - 1] &= ((u64)1 << (8 * (t->L % 8))) - 1;
  vxor(q, t->f0, nw);
  for (int i = 0; i < nw; i++) if (q[i] & ~t->mask[i]) return NULL;   /* bits no column moves: no solution, sooner */
  u64 m[64]; u64 *mp = t->nm <= 64 ? m : xmalloc((size_t)t->nm * sizeof *mp);
  memset(mp, 0, (size_t)t->nm * sizeof *mp);
  for (int b = 0; b < t->nb; b++)
    if (vbit(q, t->bpv[b])) { vxor(q, t->bvec + (size_t)b * (size_t)nw, nw); vxor(mp, t->bmm + (size_t)b * (size_t)t->nm, t->nm); }
  if (!vzero(q, nw)) { if (mp != m) free(mp); return NULL; }
  memcpy(v, t->base, (size_t)r->nn * sizeof *v);
  for (int j = 0; j < t->ncols; j++) if (vbit(mp, j)) v[t->cn[j]] += t->cd[j];
  if (mp != m) free(mp);
  if (t->rel) for (int k = 0; k < r->nfree; k++) v[r->freev[k]] += (i128)pc;
  if (canon && !t->rel)
    for (int k = 0; k < r->nfree; k++) {
      int n = r->freev[k], w = t->tops[n];
      if (t->base[n] >= 0 || w < 2 || w > 120) continue;
      /* keep the bits the encoding holds (a column moves them), the rest 0, then sign-extend from bit w - 1 */
      i128 held = 0;
      for (int j = 0; j < t->ncols; j++) if (t->cn[j] == n) held |= -t->cd[j];
      i128 u = v[n] & held;
      if (u >> (w - 1) & 1) u -= (i128)1 << w;
      if (u != v[n]) { v[n] = u; if (moved) *moved = 1; }
    }
  const char *x = text(d, r, v);
  return strchr(x, '?') ? NULL : x;
}

static int dis_one(fm_dis *d, const uint8_t *data, size_t len, u64 pc, int plain, char *out, size_t cap, int *size,
                   int *pref, int second);

int fm_dis_one(fm_dis *d, const uint8_t *data, size_t len, u64 pc, int plain, char *out, size_t cap, int *size,
               int *pref) {
  return dis_one(d, data, len, pc, plain, out, cap, size, pref, 1);
}

/* second: also try the encodings not linear in an immediate, one value at a time (the prefetch leaves them out) */
static int dis_one(fm_dis *d, const uint8_t *data, size_t len, u64 pc, int plain, char *out, size_t cap, int *size,
                   int *pref, int second) {
  int nwmax = (d->maxL + 7) / 8 + 1;
  u64 *dw = xmalloc((size_t)nwmax * 3 * sizeof *dw), *q = dw + nwmax, *w = q + nwmax;
  int lim = len < (size_t)d->maxL ? (int)len : d->maxL;
  int nnmax = 1;
  for (int i = 0; i < d->nrules; i++) if (d->rules[i].nn + 1 > nnmax) nnmax = d->rules[i].nn + 1;
  i128 *v = xmalloc((size_t)nnmax * sizeof *v);
  load_word(dw, nwmax, data, lim);
  int ok = 0, lo, hi;
  candidates(d, data, lim, &lo, &hi);
  for (int k = lo; k < hi && !ok; k++) {
    int ti = d->ixlist[k];
    Table *t = &d->t[ti];
    const Rule *r = &d->rules[t->rule];
    int moved;
    const char *x = solve(d, ti, dw, q, v, lim, pc, 1, &moved);
    if (!x) continue;
    /* the check's answer depends only on the bytes, and on the address for a pc-relative rule; kind 3 is the raw
       text of a table whose canonical one (solve) failed */
    for (int raw = 0; raw <= moved && !ok; raw++) {
      if (raw && !(x = solve(d, ti, dw, q, v, lim, pc, 0, NULL))) break;
      int kind = raw ? 3 : t->rel ? 1 : 0;
      HEnt *e = vkey(d, ti, kind, pc, data, t->L);
      if (!e->v) {
        char *xs = xstrdup(x);
        char *res = xmalloc(1);
        res[0] = (char)same(fasm(d, xs, pc, t->fl), data, t->L);
        e = vkey(d, ti, kind, pc, data, t->L);
        e->v = res;
        free(xs);
      }
      if (((char *)e->v)[0]) {
        char *xs = xstrdup(text(d, r, v));
        ok = finish(d, xs, data, t->L, pc, plain, out, cap, size, pref);
        free(xs);
      }
    }
  }
  /* second pass for an encoding not linear in its immediate (AArch64 LSL is UBFM with immr = -n, imms = 63 - n):
     try each value of one small free immediate, linear-solve the rest, and keep what assembles to the bytes */
  for (int k = lo; k < hi && !ok && second; k++) {
    int ti = d->ixlist[k];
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

/* ------------------------------------------------------------------ prefetch: many checks, one probe build
 *
 * A check assembles a candidate text and compares the bytes. Each probe build loads the whole library, which is
 * most of its cost, so fm_dis_prefetch gathers the unchecked first-pass candidates of many instructions and has
 * the probe assemble them in one build ("*N", src/fiat_cli.c). It only fills vmemo, with the verdicts fm_dis_one
 * would reach: when a batch fails at a statement the probe names, that one is checked alone and the rest batched
 * again; a batch that fails otherwise is split in halves; a single candidate goes through fasm as before.
 * FIATM_BATCH_CHECK=1 also checks every batched result one at a time and stops on a difference. */

typedef struct { int ti, kind; u64 pos; uint8_t *data; int L; char *text; } Cand;

static char PENDING[1];

/* 0: got holds each statement's bytes; -1: the batch failed; 1 + K: it failed at statement K (the probe says
   "ERR K" when the diagnostic names one) */
static int fasm_batch(fm_dis *d, Cand *c, int n, uint8_t **got, int *gotn) {
  if (!d->started && start_probe(d, 0)) d->dead = 1;
  if (!d->to || d->dead) return -1;
  const char *fl = d->t[c[0].ti].fl;
  fprintf(d->to, "*%d%s%s\n", n, fl && *fl ? " " : "", fl ? fl : "");
  for (int i = 0; i < n; i++) fprintf(d->to, "%llu\t%s\n", (unsigned long long)c[i].pos, c[i].text);
  fflush(d->to);
  char *line = NULL; size_t lc = 0;
  ssize_t ln = getline(&line, &lc, d->from);
  if (ln <= 0) { d->dead = 1; free(line); return -1; }
  int rc = -1;
  if (!strncmp(line, "OK", 2)) {
    char *p = line + 2;
    int i = 0;
    for (; i < n; i++) {
      while (*p == ' ') p++;
      char *e = p;
      while (*e && *e != ' ' && *e != '\n') e++;
      got[i] = xmalloc((size_t)(e - p) / 2 + 1); gotn[i] = 0;
      if (!(e - p == 1 && *p == '-'))
        for (char *h = p; h + 1 < e; h += 2) got[i][gotn[i]++] = (uint8_t)(hexv(h[0]) * 16 + hexv(h[1]));
      p = e;
    }
    rc = 0;
  } else if (!strncmp(line, "ERR ", 4)) {
    long k = strtol(line + 4, NULL, 10);
    if (k >= 0 && k < n) rc = 1 + (int)k;
  }
  free(line);
  return rc;
}

/* A table whose candidates often fail to assemble (AArch64 `ubfx` read from an `lsr`: lsb + width > 64) would
   fail batch after batch, and each failure costs a build of the whole library (about 5 ms) where a candidate alone
   costs a build of the rules for its head (about 0.4 ms). So a table's candidates go alone once one in 16 of them
   has failed. The verdicts are the same either way. */
static int alone(const fm_dis *d, int ti) { return d->tfail[ti] && 16 * d->tfail[ti] >= d->tseen[ti]; }

static void verify(fm_dis *d, Cand *c, int n, int check) {
  if (n <= 0) return;
  char *res;
  if (n == 1) {
    res = xmalloc(1);
    const Asm *a = fasm(d, c[0].text, c[0].pos, d->t[c[0].ti].fl);
    res[0] = (char)same(a, c[0].data, c[0].L);
    vkey(d, c[0].ti, c[0].kind, c[0].pos, c[0].data, c[0].L)->v = res;
    d->tseen[c[0].ti]++; d->tfail[c[0].ti] += !a;
    return;
  }
  uint8_t **got = xmalloc((size_t)n * sizeof *got); int *gotn = xmalloc((size_t)n * sizeof *gotn);
  int rc = fasm_batch(d, c, n, got, gotn);
  if (rc > 0) {
    /* statement K failed the build: check it alone, as a single candidate always is, and the rest again */
    free(got); free(gotn);
    int k = rc - 1;
    verify(d, c + k, 1, check);
    Cand *rest = xmalloc((size_t)(n - 1) * sizeof *rest);
    memcpy(rest, c, (size_t)k * sizeof *rest);
    memcpy(rest + k, c + k + 1, (size_t)(n - 1 - k) * sizeof *rest);
    verify(d, rest, n - 1, check);
    free(rest);
    return;
  }
  if (rc) {
    free(got); free(gotn);
    verify(d, c, n / 2, check);
    verify(d, c + n / 2, n - n / 2, check);
    return;
  }
  for (int i = 0; i < n; i++) {
    res = xmalloc(1);
    res[0] = (char)(gotn[i] == c[i].L && !memcmp(got[i], c[i].data, (size_t)c[i].L));
    if (check) {
      const Asm *a = fasm(d, c[i].text, c[i].pos, d->t[c[i].ti].fl);
      int an = a ? a->len : -1;
      if (an != gotn[i] || (an > 0 && memcmp(a->data, got[i], (size_t)an))) {
        fprintf(stderr, "fiatm: FIATM_BATCH_CHECK: %s at %llu: batch %d bytes, alone %d\n", c[i].text,
                (unsigned long long)c[i].pos, gotn[i], an);
        exit(3);
      }
    }
    vkey(d, c[i].ti, c[i].kind, c[i].pos, c[i].data, c[i].L)->v = res;
    d->tseen[c[i].ti]++;
    free(got[i]);
  }
  free(got); free(gotn);
}

void fm_dis_prefetch(fm_dis *d, int n, const uint8_t *const *data, const size_t *len, const u64 *pc) {
  int nwmax = (d->maxL + 7) / 8 + 1, nnmax = 1;
  for (int i = 0; i < d->nrules; i++) if (d->rules[i].nn + 1 > nnmax) nnmax = d->rules[i].nn + 1;
  u64 *dw = xmalloc((size_t)nwmax * 2 * sizeof *dw), *q = dw + nwmax;
  i128 *v = xmalloc((size_t)nnmax * sizeof *v);
  size_t *off = calloc((size_t)n, sizeof *off);
  int check = getenv("FIATM_BATCH_CHECK") && !strcmp(getenv("FIATM_BATCH_CHECK"), "1");
  if (!d->tseen) { d->tseen = calloc((size_t)d->nt + 1, sizeof *d->tseen); d->tfail = calloc((size_t)d->nt + 1, sizeof *d->tfail); }
  for (int round = 0; round < 64; round++) {
    Cand *c = NULL; int nc = 0, cc = 0, live = 0;
    for (int i = 0; i < n; i++) {
      if (off[i] >= len[i]) continue;
      live++;
      const uint8_t *b = data[i] + off[i];
      int lim = len[i] - off[i] < (size_t)d->maxL ? (int)(len[i] - off[i]) : d->maxL;
      u64 at = pc[i] + off[i];
      load_word(dw, nwmax, b, lim);
      int lo, hi;
      candidates(d, b, lim, &lo, &hi);
      for (int k = lo; k < hi; k++) {
        int ti = d->ixlist[k];
        Table *t = &d->t[ti];
        const char *x = solve(d, ti, dw, q, v, lim, at, 1, NULL);
        if (!x) continue;
        HEnt *e = vkey(d, ti, t->rel ? 1 : 0, at, b, t->L);
        if (e->v == PENDING) continue;
        if (e->v) { if (((char *)e->v)[0]) break; continue; }   /* known: the first true one decides */
        e->v = PENDING;
        if (nc == cc) { cc = cc ? 2 * cc : 64; c = xrealloc(c, (size_t)cc * sizeof *c); }
        c[nc].ti = ti; c[nc].kind = t->rel ? 1 : 0; c[nc].pos = at; c[nc].L = t->L;
        c[nc].data = xmalloc((size_t)t->L); memcpy(c[nc].data, b, (size_t)t->L);
        c[nc].text = xstrdup(x); nc++;
      }
    }
    if (!live) { free(c); break; }
    /* one batch per floor set (a batch's floors hold for all of it): stable, so the order within each is kept */
    for (int a = 0; a < nc;) {
      const char *fa = d->t[c[a].ti].fl ? d->t[c[a].ti].fl : "";
      int b = a + 1;
      for (int k = a + 1; k < nc; k++) {
        const char *fk = d->t[c[k].ti].fl ? d->t[c[k].ti].fl : "";
        if (!strcmp(fk, fa)) { Cand x = c[k]; memmove(c + b + 1, c + b, (size_t)(k - b) * sizeof *c); c[b++] = x; }
      }
      /* candidates of tables that often fail go alone, the rest in one batch (stable) */
      int m = a;
      for (int k = a; k < b; k++) {
        if (alone(d, c[k].ti)) verify(d, c + k, 1, check);
        else { Cand x = c[k]; c[k] = c[m]; c[m++] = x; }
      }
      verify(d, c + a, m - a, check);
      a = b;
    }
    for (int k = 0; k < nc; k++) { free(c[k].data); free(c[k].text); }
    free(c);
    /* advance each run by what its instruction decodes to, first pass only (vmemo hits); a run the first pass cannot
       decode stops here, and D decodes it alone as before */
    for (int i = 0; i < n; i++) {
      if (off[i] >= len[i]) continue;
      int size = 0;
      char tx[8];
      if (!dis_one(d, data[i] + off[i], len[i] - off[i], pc[i] + off[i], 0, tx, sizeof tx, &size, NULL, 0) || size <= 0)
        off[i] = len[i];
      else off[i] += (size_t)size;
    }
  }
  free(off); free(dw); free(v);
}
