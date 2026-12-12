/* ruledb.c – the rule database (docs/RULEDB.md): a library's model plus the forms learned from its rules.
 *
 * Layer: port L3, over the engine (L2, exec.c), the model dump (L1, model.c) and the query trace
 * (query.c trace_root); mirrors ports/python/fiat/ruledb.py, which is the reference: every port
 * writes the same text for the same library (tests/ruledb_check.py).
 *
 * A form is one way a rule encodes: the rules and arms that ran (its path), the bytes of a base
 * statement, and per operand the columns: the bits that move when one operand bit flips. Each probe
 * is its own build of the library's text with `org AT` and the statement appended as new last lines.
 *
 * A pc form whose operand, moved with the statement, keeps its bytes has a relative operand: it is
 * learned again over its offset v - (address + K) (docs/RULEDB.md, "Relative operands").
 *
 * Scheduling: a batch is a list of probes run by up to `jobs` threads (each with a 1 GiB stack: rules
 * nest 256 deep); answers land at their probe's index, so nothing depends on the job count. Generation
 * 0 runs the SEEDS one at a time per rule (a later seed only where the earlier ones failed: probes are
 * independent, so this equals running all five). Each later batch holds the current step of every
 * form of the generation; seeds of the next generation are ordered by (form, probe sequence number).
 *
 * Invariants: no global state (the Lib is passed down; probes share it read-only); no hash order or
 * addresses reach the output; registers are sorted by value, then name bytewise.
 * Values: register operands hold their class value (int64); number operands are 64-bit patterns
 * (uint64), which is all the reference's unbounded integers show (num() masks to 64 bits). Where
 * the reference treats a negative register value as a Python integer (single-bit test, bit count)
 * this file does the same explicitly. */
#include "fp_internal.h"
#include <pthread.h>

#define AT 0x10000
#define AT2 0x11000            /* the base again here: different bytes or path mark a pc form */
#define AT3 0x12344            /* relative forms are checked again here: not page aligned */
#define BITS 8                 /* bits of a number operand probed per step */
#define MAX_FORMS 32           /* forms learned per rule */
static const u64 SEEDS[] = {0, 1, 2, 4, 8};
#define NSEEDS 5

/* ---------------------------------------------------------------- text helpers */
static void put_num(Buf *b, u64 v) {           /* a 64-bit value as a Fiat number */
  if (v >> 63 && v != (u64)1 << 63) buf_printf(b, "-0x%llx", (unsigned long long)(0 - v));
  else buf_printf(b, "0x%llx", (unsigned long long)v);
}

static void put_hex(Buf *b, const uint8_t *d, i64 n) {
  if (!n) { buf_put(b, "-", 1); return; }
  static const char hx[] = "0123456789abcdef";
  for (i64 i = 0; i < n; i++) { char c[2] = {hx[d[i] >> 4], hx[d[i] & 15]}; buf_put(b, c, 2); }
}

static char *take(Buf *b) { char *s = b->d ? b->d : xstrdup(""); memset(b, 0, sizeof *b); return s; }

/* ---------------------------------------------------------------- the library */
typedef struct { i64 v; const char *name; } Reg;
typedef struct { const char *name; Reg *r; int n; } Class;
typedef struct { const char *path; uint8_t *d; i64 n; } File;
typedef struct { const char *file; i64 line; int lib; } At;

typedef struct {
  const char *path;
  uint8_t *text; i64 ntext, first;               /* the library's text, ending in a newline; its line count + 1 */
  VEC(File) files;                               /* every other file the library run read, served to probes */
  fp_program *p; World *w;                       /* the library, run */
  VEC(Class) cls;                                /* sorted by name, bytewise */
  VEC(int32_t) rules;                            /* live rules (rule ids of w) in model order */
  char **rid;                                    /* per entry of rules */
  At *at; i64 nat;                               /* rule places, sorted, the last in model order per place */
  char **shape_id;                               /* per shape of w */
  int jobs;
} Lib;

static uint8_t *dup_bytes(const uint8_t *d, i64 n) {
  uint8_t *r = xrealloc(NULL, (size_t)n + 1);
  if (n) memcpy(r, d, (size_t)n);
  r[n] = 0;
  return r;
}

/* The library run's file device: records what it reads. */
static uint8_t *read_recording(void *user, const char *path, int64_t *n) {
  Lib *l = user;
  uint8_t *d = read_file(NULL, path, n);
  if (d && strcmp(path, l->path)) { File *f = VEC_PUSH(l->files); f->path = xstrdup(path); f->d = dup_bytes(d, *n); f->n = *n; }
  return d;
}

/* A probe's file device: the library's text with the probe's lines, else the recorded files. */
typedef struct { const Lib *lib; const char *tail; size_t ntail; } ProbeRead;
static uint8_t *read_probe(void *user, const char *path, int64_t *n) {
  const ProbeRead *pr = user;
  const Lib *l = pr->lib;
  if (!strcmp(path, l->path)) {
    uint8_t *d = xrealloc(NULL, (size_t)l->ntext + pr->ntail + 1);
    memcpy(d, l->text, (size_t)l->ntext);
    memcpy(d + l->ntext, pr->tail, pr->ntail);
    *n = l->ntext + (i64)pr->ntail;
    d[*n] = 0;
    return d;
  }
  for (i64 i = 0; i < l->files.n; i++)
    if (!strcmp(l->files.v[i].path, path)) { *n = l->files.v[i].n; return dup_bytes(l->files.v[i].d, *n); }
  return read_file(NULL, path, n);
}

static int cmp_reg(const void *a, const void *b) {
  const Reg *x = a, *y = b;
  if (x->v != y->v) return x->v < y->v ? -1 : 1;
  return strcmp(x->name, y->name);
}
static int cmp_class(const void *a, const void *b) { return strcmp(((const Class *)a)->name, ((const Class *)b)->name); }
static int cmp_at(const void *a, const void *b) {
  const At *x = a, *y = b;
  int c = strcmp(x->file, y->file);
  if (c) return c;
  if (x->line != y->line) return x->line < y->line ? -1 : 1;
  return x->lib < y->lib ? -1 : x->lib > y->lib;
}

static int class_of(const Lib *l, const char *name) {
  for (i64 i = 0; i < l->cls.n; i++) if (!strcmp(l->cls.v[i].name, name)) return (int)i;
  return -1;
}

static void walk_rules(World *w, const int32_t *v, i64 n, const bool *live, Lib *l) {
  for (i64 i = 0; i < n; i++) {
    const fp_node *x = &w->nodes.v[v[i]];
    if (x->k == FP_IF) { walk_rules(w, x->a, x->na, live, l); walk_rules(w, x->b, x->nb, live, l); }
    else if (x->k == FP_RULE && live[x->id]) *VEC_PUSH(l->rules) = x->id;
  }
}

/* Load and run the library; NULL and *diag on error. */
static Lib *lib_new(const char *path, int jobs, char **diag) {
  Lib *l = xrealloc(NULL, sizeof *l);
  memset(l, 0, sizeof *l);
  l->path = path; l->jobs = jobs;
  int64_t n;
  uint8_t *d = read_file(NULL, path, &n);
  if (!d) { Buf e = {0}; buf_printf(&e, "cannot read %s\n", path); *diag = take(&e); free(l); return NULL; }
  if (n && d[n - 1] != '\n') { d = xrealloc(d, (size_t)n + 2); d[n++] = '\n'; d[n] = 0; }
  l->text = d; l->ntext = n; l->first = 1;
  for (i64 i = 0; i < n; i++) l->first += d[i] == '\n';
  l->p = fp_parse(path, 0, NULL, read_recording, l, diag);
  if (!l->p) return l;                           /* caller frees */
  fp_result r = fp_run(l->p, 0, NULL);
  if (!r.ok) { *diag = r.diag; r.diag = NULL; fp_result_free(&r); fp_program_free(l->p); l->p = NULL; return l; }
  fp_result_free(&r);
  World *w = l->w = l->p->w;
  /* registers: names decreed `let NAME : CLASS = N` with a number (not an address) */
  for (i64 s = 0; s < w->syms.n; s++) {
    const Val *v = &w->syms.v[s].val;
    if (v->st != V_INT || v->cls < 0 || v->addr != 0) continue;
    const char *cn = sym(w, v->cls)->name;
    int c = class_of(l, cn);
    if (c < 0) { Class *k = VEC_PUSH(l->cls); k->name = cn; c = (int)l->cls.n - 1; }
    Class *k = &l->cls.v[c];
    k->r = xrealloc(k->r, sizeof *k->r * (size_t)(k->n + 1));
    k->r[k->n].v = v->v; k->r[k->n++].name = w->syms.v[s].name;
  }
  for (i64 i = 0; i < l->cls.n; i++) qsort(l->cls.v[i].r, (size_t)l->cls.v[i].n, sizeof(Reg), cmp_reg);
  qsort(l->cls.v, (size_t)l->cls.n, sizeof(Class), cmp_class);
  /* live rules: those apply can reach, in model order */
  bool *live = xrealloc(NULL, (size_t)w->rules.n + 1);
  memset(live, 0, (size_t)w->rules.n + 1);
  for (i64 s = 0; s < w->syms.n; s++)
    for (int32_t x = first_rule(w, (int32_t)s); x >= 0; x = rule_below(w, x, (int32_t)s)) live[x] = true;
  walk_rules(w, l->p->top.v, l->p->top.n, live, l);
  walk_rules(w, l->p->over.v, l->p->over.n, live, l);
  free(live);
  l->rid = xrealloc(NULL, sizeof *l->rid * (size_t)(l->rules.n + 1));
  l->at = xrealloc(NULL, sizeof *l->at * (size_t)(l->rules.n + 1));
  for (i64 i = 0; i < l->rules.n; i++) {
    Buf b = {0};
    model_id(&b, w, FP_RULE, l->rules.v[i]);
    l->rid[i] = take(&b);
    const fp_where *at = &w->rules.v[l->rules.v[i]].w;
    l->at[i].file = at->file ? at->file : ""; l->at[i].line = at->line; l->at[i].lib = (int)i;
  }
  qsort(l->at, (size_t)l->rules.n, sizeof(At), cmp_at);
  for (i64 i = 0; i < l->rules.n; i++)            /* keep the last of each place, as a dict would */
    if (!l->nat || cmp_at(&(At){l->at[i].file, l->at[i].line, 0}, &(At){l->at[l->nat - 1].file, l->at[l->nat - 1].line, 0}))
      l->at[l->nat++] = l->at[i];
    else l->at[l->nat - 1] = l->at[i];
  l->shape_id = xrealloc(NULL, sizeof *l->shape_id * (size_t)(w->shapes.n + 1));
  for (i64 i = 0; i < w->shapes.n; i++) { Buf b = {0}; model_id(&b, w, FP_SHAPE, (int32_t)i); l->shape_id[i] = take(&b); }
  return l;
}

static void lib_free(Lib *l) {
  if (!l) return;
  for (i64 i = 0; i < l->files.n; i++) { free((char *)l->files.v[i].path); free(l->files.v[i].d); }
  for (i64 i = 0; i < l->cls.n; i++) free(l->cls.v[i].r);
  for (i64 i = 0; i < l->rules.n && l->rid; i++) free(l->rid[i]);
  for (i64 i = 0; l->shape_id && i < l->w->shapes.n; i++) free(l->shape_id[i]);
  free(l->files.v); free(l->cls.v); free(l->rules.v); free(l->rid); free(l->at); free(l->shape_id); free(l->text);
  fp_program_free(l->p);
  free(l);
}

/* The live rule (index in l->rules) at a place, the last in model order; -1 none. */
static int lib_at(const Lib *l, const fp_where *w) {
  At k = {w->file ? w->file : "", w->line, 0};
  i64 lo = 0, hi = l->nat;
  while (lo < hi) {
    i64 m = (lo + hi) / 2;
    At x = l->at[m]; x.lib = 0;
    int c = cmp_at(&x, &k);
    if (!c) return l->at[m].lib;
    if (c < 0) lo = m + 1; else hi = m;
  }
  return -1;
}

/* ---------------------------------------------------------------- probes */
typedef struct { char *text; u64 at; } Probe;  /* the statement and where it sits */
typedef struct {
  bool ok;                                       /* the build had no diagnostics and a root at the statement */
  uint8_t *b; i64 nb;                            /* the bytes the statement wrote */
  char *sig;                                     /* its path: RULE-ID ARM / shape SHAPE-ID / ... */
  int root;                                      /* the first frame's live rule (index in l->rules), -1 none */
} Ans;

static void ans_free(Ans *a) { free(a->b); free(a->sig); memset(a, 0, sizeof *a); }

static Ans probe_one(const Lib *l, const Probe *pr) {
  Ans a;
  memset(&a, 0, sizeof a);
  a.root = -1;
  Buf tail = {0};
  buf_puts(&tail, "org "); put_num(&tail, pr->at); buf_put(&tail, "\n", 1);
  buf_puts(&tail, pr->text); buf_put(&tail, "\n", 1);
  ProbeRead rd = {l, tail.d, tail.n};
  char *diag = NULL;
  fp_program *p = fp_parse(l->path, 0, NULL, read_probe, &rd, &diag);
  free(diag);
  if (p) {
    Buf bytes = {0}, sig = {0};
    TraceSteps steps = {0};
    if (trace_root(p, l->path, l->first + 1, &bytes, &steps)) {
      World *w = p->w;
      for (i64 i = 0; i < steps.n; i++) {
        const TraceStep *s = &steps.v[i];
        if (i) buf_puts(&sig, " / ");
        if (s->shape >= 0) {
          buf_puts(&sig, "shape ");
          const fp_where *x = &w->shapes.v[s->shape].w, *y = s->shape < l->w->shapes.n ? &l->w->shapes.v[s->shape].w : NULL;
          if (y && x->line == y->line && !strcmp(x->file ? x->file : "", y->file ? y->file : "")) buf_puts(&sig, l->shape_id[s->shape]);
          else model_id(&sig, w, FP_SHAPE, s->shape);
        } else {
          int k = lib_at(l, &w->rules.v[s->rule].w);
          if (!i) a.root = k;
          if (k >= 0) buf_puts(&sig, l->rid[k]); else model_id(&sig, w, FP_RULE, s->rule);
          buf_printf(&sig, " %d", s->arm);
        }
      }
      a.ok = true; a.nb = (i64)bytes.n; a.b = (uint8_t *)take(&bytes); a.sig = take(&sig);
    }
    free(bytes.d); free(sig.d); free(steps.v);
    fp_program_free(p);
  }
  free(tail.d);
  return a;
}

typedef struct { const Lib *l; const Probe *pr; Ans *ans; i64 n, next; pthread_mutex_t mu; } Pool;

static void *worker(void *arg) {
  Pool *q = arg;
  for (;;) {
    pthread_mutex_lock(&q->mu);
    i64 i = q->next++;
    pthread_mutex_unlock(&q->mu);
    if (i >= q->n) return NULL;
    q->ans[i] = probe_one(q->l, &q->pr[i]);
  }
}

/* Answer every probe, ans[i] for pr[i], on up to l->jobs threads (this one included). */
static void run_probes(const Lib *l, const Probe *pr, Ans *ans, i64 n) {
  Pool q = {l, pr, ans, n, 0, PTHREAD_MUTEX_INITIALIZER};
  i64 extra = l->jobs - 1 < n - 1 ? l->jobs - 1 : n - 1;
  pthread_t *t = xrealloc(NULL, sizeof *t * (size_t)(extra > 0 ? extra : 1));
  i64 started = 0;
  if (extra > 0) {
    pthread_attr_t at;
    pthread_attr_init(&at);
    pthread_attr_setstacksize(&at, (size_t)1 << 30);
    while (started < extra && !pthread_create(&t[started], &at, worker, &q)) started++;
    pthread_attr_destroy(&at);
  }
  worker(&q);
  for (i64 i = 0; i < started; i++) pthread_join(t[i], NULL);
  free(t);
  pthread_mutex_destroy(&q.mu);
}

/* ---------------------------------------------------------------- forms */
typedef struct { const char *name; int pos, cls; } Op;   /* cls: index in l->cls, -1 a number */
typedef struct { bool has[64]; uint8_t *col[64]; } Cols;
typedef struct {
  int rule, k;                                   /* rule: index in l->rules */
  char *sig; uint8_t *b; i64 nb;
  u64 *base;
  const Op *ops; int nops;
  bool pc, linear;
  int rel; u64 bias, off;                        /* the relative operand (-1 none), its bias K and base offset */
  Cols *cols;                                    /* per operand */
  int **regs; int *nregs;                        /* per register operand: indices in its class, in class order */
  bool *has_neg; u64 *neg; uint8_t **sign;       /* per number operand */
} Form;

typedef struct { Op *ops; int nops; bool ok; } RuleOps;

/* The operands of rule x, or ok false when it cannot be learned (a gap, or a class without registers). */
static RuleOps rule_ops(const Lib *l, int x) {
  RuleOps o = {NULL, 0, true};
  const fp_rule *r = &l->w->rules.v[l->rules.v[x]];
  for (int i = 0; i < r->np; i++) {
    const fp_pat *p = &r->pat[i];
    if (p->lit) continue;
    int c = -1;
    if (is_run_name(l->w, p->cap)) o.ok = false;
    else if (p->cls >= 0 && (c = class_of(l, sym(l->w, p->cls)->name)) < 0) o.ok = false;
    if (!o.ok) { free(o.ops); o.ops = NULL; o.nops = 0; return o; }
    o.ops = xrealloc(o.ops, sizeof *o.ops * (size_t)(o.nops + 1));
    o.ops[o.nops].name = sym(l->w, p->cap)->name; o.ops[o.nops].pos = i; o.ops[o.nops++].cls = c;
  }
  return o;
}

/* The first register of class c with value v (as the reference names a value), -1 none. */
static int reg_of(const Lib *l, int c, i64 v) {
  const Class *k = &l->cls.v[c];
  for (int i = 0; i < k->n; i++) if (k->r[i].v == v) return i;
  return -1;
}

/* The statement rule x matches with operand values vals. */
static char *stmt_text(const Lib *l, int x, const Op *ops, int nops, const u64 *vals) {
  const fp_rule *r = &l->w->rules.v[l->rules.v[x]];
  Buf b = {0};
  int j = 0;
  for (int i = 0; i < r->np; i++) {
    if (i) buf_put(&b, " ", 1);
    if (j < nops && ops[j].pos == i) {
      if (ops[j].cls >= 0) buf_puts(&b, l->cls.v[ops[j].cls].r[reg_of(l, ops[j].cls, (i64)vals[j])].name);
      else put_num(&b, vals[j]);
      j++;
    } else if (r->pat[i].t.k == FP_ID) buf_puts(&b, sym(l->w, r->pat[i].t.sym)->name);
    else model_toks(&b, l->w, &r->pat[i].t, 1);
  }
  return take(&b);
}

static bool same_bytes(const uint8_t *a, i64 na, const uint8_t *b, i64 nb) {
  return na == nb && (!na || !memcmp(a, b, (size_t)na));
}

static uint8_t *xor_bytes(const uint8_t *a, const uint8_t *b, i64 n) {
  uint8_t *r = xrealloc(NULL, (size_t)n + 1);
  for (i64 i = 0; i < n; i++) r[i] = a[i] ^ b[i];
  return r;
}

static u64 mask_of(const Cols *c) {
  u64 m = 0;
  for (int i = 0; i < 64; i++) if (c->has[i]) m |= (u64)1 << i;
  return m;
}

/* Base bytes with the columns of the set bits of d, into out (f->nb bytes); false when a bit has no column. */
static bool pred(const Form *f, const Cols *c, u64 d, uint8_t *out) {
  memcpy(out, f->b, (size_t)f->nb);
  for (int i = 0; i < 64; i++)
    if (d >> i & 1) {
      if (!c->has[i]) return false;
      for (i64 k = 0; k < f->nb; k++) out[k] ^= c->col[i][k];
    }
  return true;
}

/* Bits set in a signed value as Python's bin() counts them: of its magnitude. */
static int py_bits(i64 d) {
  u64 m = d < 0 ? 0 - (u64)d : (u64)d;
  int n = 0;
  for (; m; m &= m - 1) n++;
  return n;
}

/* Operand j's base in the space it is learned in: the offset for the relative operand. */
static u64 b0(const Form *f, int j) { return j == f->rel ? f->off : f->base[j]; }
/* The value operand j takes for x in its learned space, in a statement at at. */
static u64 at_val(const Form *f, int j, u64 x, u64 at) { return j == f->rel ? at + f->bias + x : x; }
/* The bits below the highest learned bit that are not learned: a negative value keeps the base's. */
static u64 gaps_of(const Cols *c) {
  int top = -1;
  for (int i = 0; i < 64; i++) if (c->has[i]) top = i;
  return top < 0 ? 0 : (((u64)1 << top) - 1) & ~mask_of(c);
}

/* A probe that kept the form's path: kind 'r' (b: the register's value), 'b' or 'n' (b: the bit). */
typedef struct { char kind; int j; i64 b; uint8_t *bytes; } Hit;
/* A probe that took the same rule by another path: a seed of the next generation. */
typedef struct { int n, seq, rule; const Op *ops; int nops; u64 *vals; Ans ans; } Seed;
typedef VEC(Seed) Seeds;
typedef struct { char kind; int j, b; u64 *vals; u64 at; } Plan;

/* One form's probes, step by step (Learner.steps in the reference). Phases: windows (the first round
 * also holds the pc probe, the moved bases and the registers), then the full check; a relative form
 * then probes its base offset ('o') and learns again, with the next bias while the check fails. */
enum { WINDOWS, REBASE, FULL };
typedef struct {
  Form *f; int n, seq;
  VEC(Hit) hits;
  int *bit_lo, *neg_lo; bool *bit_on, *neg_on, *seen;   /* per operand; number operands only */
  bool first, done;
  int phase, moved;                              /* moved: the first operand whose moved base kept the bytes */
  u64 *obase; uint8_t *ob;                       /* the base and bytes as found */
  uint8_t *want;
  VEC(Plan) plan;
} Step;

/* The form's base values with operand j (none when j < 0) set to v. */
static u64 *put_val(const Form *f, int j, u64 v) {
  u64 *x = xrealloc(NULL, sizeof *x * (size_t)(f->nops + 1));
  memcpy(x, f->base, sizeof *x * (size_t)f->nops);
  if (j >= 0) x[j] = v;
  return x;
}

static void plan_add(Step *s, char kind, int j, int b, u64 *vals, u64 at) {
  Plan *p = VEC_PUSH(s->plan);
  p->kind = kind; p->j = j; p->b = b; p->vals = vals; p->at = at;
}

static void plan_windows(Step *s) {
  const Form *f = s->f;
  for (int j = 0; j < f->nops; j++)
    if (s->bit_on[j])
      for (int b = s->bit_lo[j]; b < s->bit_lo[j] + BITS && b < 64; b++) plan_add(s, 'b', j, b, put_val(f, j, at_val(f, j, b0(f, j) ^ (u64)1 << b, AT)), AT);
  for (int j = 0; j < f->nops; j++)
    if (s->neg_on[j])
      for (int b = s->neg_lo[j]; b < s->neg_lo[j] + BITS && b < 64; b++) plan_add(s, 'n', j, b, put_val(f, j, at_val(f, j, 0 - ((u64)1 << b), AT)), AT);
}

static void plan_clear(Step *s) {
  for (i64 i = 0; i < s->plan.n; i++) free(s->plan.v[i].vals);
  s->plan.n = 0;
}

/* Start learning from scratch: no hits, every window at bit 0, the registers and the first windows. */
static void step_start(const Lib *l, Step *s) {
  Form *f = s->f;
  for (i64 k = 0; k < s->hits.n; k++) free(s->hits.v[k].bytes);
  s->hits.n = 0;
  for (int j = 0; j < f->nops; j++) { s->bit_lo[j] = s->neg_lo[j] = 0; s->bit_on[j] = s->neg_on[j] = f->ops[j].cls < 0; s->seen[j] = false; }
  for (int j = 0; j < f->nops; j++)
    if (f->ops[j].cls >= 0) {
      const Class *c = &l->cls.v[f->ops[j].cls];
      for (int i = 0; i < c->n; i++)
        if ((u64)c->r[i].v != f->base[j]) plan_add(s, 'r', j, i, put_val(f, j, (u64)c->r[i].v), AT);
    }
  plan_windows(s);
  s->phase = WINDOWS;
}

static void step_init(const Lib *l, Step *s, Form *f, int n) {
  memset(s, 0, sizeof *s);
  s->f = f; s->n = n; s->first = true; s->moved = -1;
  int k = f->nops + 1;
  s->bit_lo = xrealloc(NULL, sizeof(int) * (size_t)k); s->neg_lo = xrealloc(NULL, sizeof(int) * (size_t)k);
  s->bit_on = xrealloc(NULL, (size_t)k); s->neg_on = xrealloc(NULL, (size_t)k); s->seen = xrealloc(NULL, (size_t)k);
  s->obase = put_val(f, -1, 0);
  s->ob = dup_bytes(f->b, f->nb);
  plan_add(s, 'p', -1, 0, put_val(f, -1, 0), AT2);
  for (int j = 0; j < f->nops; j++)
    if (f->ops[j].cls < 0) plan_add(s, 's', j, 0, put_val(f, j, f->base[j] + AT2 - AT), AT2);
  step_start(l, s);
}

/* Forget what fitting found. */
static void form_reset(Form *f) {
  for (int j = 0; j < f->nops; j++) {
    for (int i = 0; i < 64; i++) { free(f->cols[j].col[i]); f->cols[j].col[i] = NULL; f->cols[j].has[i] = false; }
    free(f->regs[j]); f->regs[j] = NULL; f->nregs[j] = 0;
    free(f->sign[j]); f->sign[j] = NULL; f->has_neg[j] = false;
  }
}

/* The bias to try after k for a form of nb bytes, or -1 (biases() in the reference): 0, nb, then 1 .. nb-1
 * by their lowest set bit, highest first (4, 2, 6, 1, 3, 5, 7 for 8 bytes). */
static i64 next_bias(u64 k, int nb) {
  if (k == 0) return nb ? nb : -1;
  bool after = k == (u64)nb;
  u64 low = 1;
  while (low * 2 < (u64)nb) low *= 2;
  for (; low; low >>= 1)
    for (u64 c = low; c < (u64)nb; c += 2 * low) {   /* the values whose lowest set bit is low */
      if (after) return (i64)c;
      if (c == k) after = true;
    }
  return -1;
}

/* Make the first moved operand relative with bias k, from the base as found: probe its base offset 0. */
static void step_relearn(Step *s, u64 k) {
  Form *f = s->f;
  memcpy(f->base, s->obase, sizeof *f->base * (size_t)f->nops);
  free(f->b); f->b = dup_bytes(s->ob, f->nb);
  f->rel = s->moved; f->bias = k;
  form_reset(f);
  plan_add(s, 'o', f->rel, 0, put_val(f, f->rel, AT + k), AT);
  s->phase = REBASE;
}

static void fit(const Lib *l, Form *f, const Step *s);
static void full(const Lib *l, Form *f, u64 *v, uint8_t *want);

/* Feed the answers to the current plan; plan the next step, or mark the stepper done. */
static void step_feed(const Lib *l, Step *s, Ans *res, Seeds *seeds) {
  Form *f = s->f;
  if (s->phase == FULL) {
    f->linear = true;
    /* Two columns changing one output bit need not combine by XOR. */
    for (i64 k = 0; k < f->nb; k++) {
      unsigned seen = 0;
      for (int j = 0; j < f->nops; j++)
        for (int b = 0; b < 64; b++) if (f->cols[j].has[b]) {
          unsigned bits = f->cols[j].col[b][k];
          if (seen & bits) f->linear = false;
          seen |= bits;
        }
    }
    for (i64 i = 0; i < s->plan.n; i++) {
      const Ans *g = &res[i];
      if (!g->ok || !same_bytes(g->b, g->nb, s->want, f->nb) || strcmp(g->sig, f->sig)) f->linear = false;
    }
    plan_clear(s);
    i64 k = f->linear || f->rel < 0 ? -1 : next_bias(f->bias, f->nb);
    if (k < 0) s->done = true;
    else step_relearn(s, (u64)k);
    return;
  }
  if (s->phase == REBASE) {
    const Ans *g = &res[0];
    if (g->ok && g->nb == f->nb && !strcmp(g->sig, f->sig)) {
      f->base[f->rel] = AT + f->bias;
      memcpy(f->b, g->b, (size_t)f->nb);
    }
    f->off = f->base[f->rel] - AT - f->bias;
    plan_clear(s);
    step_start(l, s);
    return;
  }
  int k = f->nops + 1;
  int *wn = xrealloc(NULL, sizeof(int) * (size_t)k * 2), *wany = xrealloc(NULL, sizeof(int) * (size_t)k * 2), *wall = xrealloc(NULL, sizeof(int) * (size_t)k * 2);
  for (int i = 0; i < 2 * k; i++) { wn[i] = 0; wany[i] = 0; wall[i] = 1; }
  for (i64 i = 0; i < s->plan.n; i++) {
    Plan *p = &s->plan.v[i];
    Ans *g = &res[i];
    int seq = s->seq++;
    if (p->kind == 'p') {
      f->pc = !g->ok || !same_bytes(g->b, g->nb, f->b, f->nb) || strcmp(g->sig, f->sig);
      continue;
    }
    if (p->kind == 's') {
      if (s->moved < 0 && g->ok && same_bytes(g->b, g->nb, f->b, f->nb) && !strcmp(g->sig, f->sig)) s->moved = p->j;
      continue;
    }
    bool ok = g->ok && g->root == f->rule;      /* root is -1 for an empty path */
    bool same = ok && g->nb == f->nb && !strcmp(g->sig, f->sig);
    if (same) {
      Hit *h = VEC_PUSH(s->hits);
      h->kind = p->kind; h->j = p->j; h->b = p->kind == 'r' ? l->cls.v[f->ops[p->j].cls].r[p->b].v : p->b;
      h->bytes = g->b; g->b = NULL;
    } else if (ok) {
      Seed *e = VEC_PUSH(*seeds);
      e->n = s->n; e->seq = seq; e->rule = f->rule; e->ops = f->ops; e->nops = f->nops;
      e->vals = p->vals; p->vals = NULL;
      e->ans = *g; memset(g, 0, sizeof *g);
    }
    int w = (p->kind == 'n') * k + p->j;
    if (p->kind == 'b') { wn[w]++; wany[w] |= same; wall[w] &= same; }
  }
  if (s->first && f->pc) {
    plan_clear(s);
    s->first = false;
    if (s->moved < 0) s->done = true; else step_relearn(s, 0);
    goto out;
  }
  /* a negative window counts from the lowest bit that kept the path (0 while none has) */
  for (i64 i = 0; i < s->plan.n; i++) {
    const Plan *p = &s->plan.v[i];
    if (p->kind != 'n') continue;
    int low = 64;
    for (i64 h = 0; h < s->hits.n; h++)
      if (s->hits.v[h].kind == 'b' && s->hits.v[h].j == p->j && s->hits.v[h].b < low) low = (int)s->hits.v[h].b;
    if (low == 64) low = 0;
    if (p->b < low) continue;
    bool same = res[i].ok && res[i].root == f->rule && res[i].nb == f->nb && !strcmp(res[i].sig, f->sig);
    wall[k + p->j] &= same;
  }
  plan_clear(s);
  s->first = false;
  for (int j = 0; j < f->nops; j++)
    if (s->bit_on[j]) {
      if (wany[j]) s->seen[j] = true;
      if ((s->seen[j] && !wany[j]) || s->bit_lo[j] + BITS >= 64) s->bit_on[j] = false;
      else s->bit_lo[j] += BITS;
    }
  for (int j = 0; j < f->nops; j++)
    if (s->neg_on[j]) {
      int w = k + j;
      if (!wall[w] || s->neg_lo[j] + BITS >= 64) s->neg_on[j] = false;
      else s->neg_lo[j] += BITS;
    }
  bool more = false;
  for (int j = 0; j < f->nops; j++) more |= s->bit_on[j] || s->neg_on[j];
  if (more) { plan_windows(s); goto out; }
  fit(l, f, s);
  u64 *v = xrealloc(NULL, sizeof *v * (size_t)(f->nops + 1));
  free(s->want);
  s->want = xrealloc(NULL, (size_t)f->nb + 1);
  full(l, f, v, s->want);
  plan_add(s, 'f', -1, 0, v, AT);
  if (f->rel >= 0) {
    int j = f->rel;
    plan_add(s, 'f', -1, 0, put_val(f, -1, 0), AT3);
    u64 *w = s->plan.v[s->plan.n - 1].vals;
    memcpy(w, v, sizeof *w * (size_t)f->nops);
    w[j] = at_val(f, j, b0(f, j) ^ mask_of(&f->cols[j]), AT3);
  } else {
    u64 *w = put_val(f, -1, 0);
    memcpy(w, v, sizeof *w * (size_t)f->nops);
    plan_add(s, 'f', -1, 0, w, ~(u64)AT);
  }
  s->phase = FULL;
out:
  free(wn); free(wany); free(wall);
}

static int cmp_int(const void *a, const void *b) { int x = *(const int *)a, y = *(const int *)b; return x < y ? -1 : x > y; }

/* Columns, registers and negative ranges of a form from the probes that kept its path. */
static void fit(const Lib *l, Form *f, const Step *s) {
  uint8_t *tmp = xrealloc(NULL, (size_t)f->nb + 1);
  for (int j = 0; j < f->nops; j++) {
    Cols *c = &f->cols[j];
    i64 base = (i64)f->base[j];
    if (f->ops[j].cls >= 0) {
      int cl = f->ops[j].cls;
      for (i64 i = 0; i < s->hits.n; i++) {
        const Hit *h = &s->hits.v[i];
        if (h->j != j) continue;
        i64 d = h->b ^ base;                       /* as Python integers: a negative d is never one bit */
        if (d > 0 && !(d & (d - 1))) {
          int b = 0;
          while (!((u64)d >> b & 1)) b++;
          if (!c->has[b]) { c->has[b] = true; c->col[b] = xor_bytes(h->bytes, f->b, f->nb); }
        }
      }
      int *ok = xrealloc(NULL, sizeof(int) * (size_t)(s->hits.n + 1)), n = 0;
      ok[n++] = reg_of(l, cl, base);
      for (i64 i = 0; i < s->hits.n; i++) {
        const Hit *h = &s->hits.v[i];
        if (h->j == j && pred(f, c, (u64)(h->b ^ base), tmp) && !memcmp(tmp, h->bytes, (size_t)f->nb)) ok[n++] = reg_of(l, cl, h->b);
      }
      qsort(ok, (size_t)n, sizeof(int), cmp_int);
      int m = 0;
      for (int i = 0; i < n; i++) if (!m || ok[m - 1] != ok[i]) ok[m++] = ok[i];
      f->regs[j] = ok; f->nregs[j] = m;
      continue;
    }
    const uint8_t *negs[64] = {0};
    for (i64 i = 0; i < s->hits.n; i++) {
      const Hit *h = &s->hits.v[i];
      if (h->j != j) continue;
      if (h->kind == 'b') { free(c->col[h->b]); c->has[h->b] = true; c->col[h->b] = xor_bytes(h->bytes, f->b, f->nb); }
      else if (h->kind == 'n') negs[h->b] = h->bytes;
    }
    u64 mask = mask_of(c), g = gaps_of(c), bj = b0(f, j);
    int lo = 0;
    while (lo < 64 && !c->has[lo]) lo++;
    if (lo == 64) lo = 0;
    uint8_t *sign = NULL;
    bool low = false; u64 lowv = 0;
    if (negs[lo] && pred(f, c, ((0 - ((u64)1 << lo)) ^ bj) & mask, tmp)) {
      sign = xor_bytes(tmp, negs[lo], f->nb);
      for (int b = lo; b < 64; b++) {
        if (!negs[b] || (((0 - ((u64)1 << b)) ^ bj) & g)) break;
        if (!pred(f, c, ((0 - ((u64)1 << b)) ^ bj) & mask, tmp)) break;
        for (i64 k = 0; k < f->nb; k++) tmp[k] ^= sign[k];
        if (memcmp(tmp, negs[b], (size_t)f->nb)) break;
        low = true; lowv = 0 - ((u64)1 << b);
      }
    }
    f->has_neg[j] = low; f->neg[j] = lowv;
    if (low) f->sign[j] = sign; else free(sign);
  }
  free(tmp);
}

/* Every operand set as far as the form allows, and the bytes the form predicts for it. */
static void full(const Lib *l, Form *f, u64 *v, uint8_t *want) {
  uint8_t *p = xrealloc(NULL, (size_t)f->nb + 1);
  memcpy(want, f->b, (size_t)f->nb);
  for (int j = 0; j < f->nops; j++) {
    u64 x;
    if (f->ops[j].cls >= 0) {
      const Class *c = &l->cls.v[f->ops[j].cls];
      i64 base = (i64)f->base[j], best = 0;
      int bits = -1;
      for (int i = 0; i < f->nregs[j]; i++) {      /* the most bits differing from the base, then the lowest */
        i64 y = c->r[f->regs[j][i]].v;
        int n = py_bits(y ^ base);
        if (n > bits || (n == bits && y < best)) { bits = n; best = y; }
      }
      x = (u64)best;
    } else x = b0(f, j) ^ mask_of(&f->cols[j]);
    if (!pred(f, &f->cols[j], x ^ b0(f, j), p)) abort();   /* the reference asserts this */
    for (i64 k = 0; k < f->nb; k++) want[k] ^= p[k] ^ f->b[k];
    v[j] = at_val(f, j, x, AT);
  }
  free(p);
}

/* ---------------------------------------------------------------- learning */
typedef VEC(Form *) Forms;
typedef VEC(char *) Paths;
typedef struct {
  const Lib *l;
  Forms forms;                                   /* in the order found */
  Paths *known;                                  /* per rule: the paths of its forms */
} Learner;

static void add_form(Learner *L, int rule, const Op *ops, int nops, const u64 *v, Ans *got, Forms *gen) {
  Paths *k = &L->known[rule];
  if (k->n >= MAX_FORMS) return;
  for (i64 i = 0; i < k->n; i++) if (!strcmp(k->v[i], got->sig)) return;
  Form *f = xrealloc(NULL, sizeof *f);
  memset(f, 0, sizeof *f);
  f->rule = rule; f->k = (int)k->n; f->sig = got->sig; f->b = got->b; f->nb = got->nb;
  got->sig = NULL; got->b = NULL;
  f->ops = ops; f->nops = nops; f->linear = true; f->rel = -1;
  int m = nops + 1;
  f->base = xrealloc(NULL, sizeof *f->base * (size_t)m);
  memcpy(f->base, v, sizeof *f->base * (size_t)nops);
  f->cols = xrealloc(NULL, sizeof *f->cols * (size_t)m); memset(f->cols, 0, sizeof *f->cols * (size_t)m);
  f->regs = xrealloc(NULL, sizeof *f->regs * (size_t)m); memset(f->regs, 0, sizeof *f->regs * (size_t)m);
  f->nregs = xrealloc(NULL, sizeof *f->nregs * (size_t)m); memset(f->nregs, 0, sizeof *f->nregs * (size_t)m);
  f->has_neg = xrealloc(NULL, (size_t)m); memset(f->has_neg, 0, (size_t)m);
  f->neg = xrealloc(NULL, sizeof *f->neg * (size_t)m);
  f->sign = xrealloc(NULL, sizeof *f->sign * (size_t)m); memset(f->sign, 0, sizeof *f->sign * (size_t)m);
  *VEC_PUSH(*k) = f->sig;
  *VEC_PUSH(L->forms) = f;
  *VEC_PUSH(*gen) = f;
}

static int cmp_seed(const void *a, const void *b) {
  const Seed *x = a, *y = b;
  if (x->n != y->n) return x->n < y->n ? -1 : 1;
  return x->seq < y->seq ? -1 : x->seq > y->seq;
}

static int cmp_form(const void *a, const void *b) {
  const Form *x = *(Form *const *)a, *y = *(Form *const *)b;
  if (x->rule != y->rule) return x->rule < y->rule ? -1 : 1;
  return x->k < y->k ? -1 : x->k > y->k;
}

static void learn(Learner *L, RuleOps *ro) {
  const Lib *l = L->l;
  i64 nr = l->rules.n;
  Forms gen = {0};
  /* generation 0: the first seed whose probe the rule itself takes */
  bool *found = xrealloc(NULL, (size_t)nr + 1);
  memset(found, 0, (size_t)nr + 1);
  for (int s = 0; s < NSEEDS; s++) {
    VEC(Probe) pr = {0};
    VEC(int) who = {0};
    VEC(u64 *) vals = {0};
    for (i64 x = 0; x < nr; x++) {
      if (!ro[x].ok || found[x]) continue;
      u64 *v = xrealloc(NULL, sizeof *v * (size_t)(ro[x].nops + 1));
      for (int j = 0; j < ro[x].nops; j++) v[j] = ro[x].ops[j].cls >= 0 ? (u64)l->cls.v[ro[x].ops[j].cls].r[0].v : SEEDS[s];
      Probe *p = VEC_PUSH(pr); p->text = stmt_text(l, (int)x, ro[x].ops, ro[x].nops, v); p->at = AT;
      *VEC_PUSH(who) = (int)x; *VEC_PUSH(vals) = v;
    }
    Ans *res = xrealloc(NULL, sizeof *res * (size_t)(pr.n + 1));
    run_probes(l, pr.v, res, pr.n);
    /* a rule found in this round was not found in an earlier one; gen is put in rule order below */
    for (i64 i = 0; i < pr.n; i++) {
      int x = who.v[i];
      if (res[i].ok && res[i].root == x) { found[x] = true; add_form(L, x, ro[x].ops, ro[x].nops, vals.v[i], &res[i], &gen); }
      free(pr.v[i].text); ans_free(&res[i]); free(vals.v[i]);
    }
    free(res); free(pr.v); free(who.v); free(vals.v);
  }
  free(found);
  qsort(gen.v, (size_t)gen.n, sizeof *gen.v, cmp_form);   /* generation 0 in rule order */
  while (gen.n) {
    Seeds seeds = {0};
    Step *st = xrealloc(NULL, sizeof *st * (size_t)gen.n);
    for (i64 i = 0; i < gen.n; i++) step_init(l, &st[i], gen.v[i], (int)i);
    for (;;) {
      VEC(Probe) pr = {0};
      for (i64 i = 0; i < gen.n; i++)
        for (i64 k = 0; !st[i].done && k < st[i].plan.n; k++) {
          const Plan *p = &st[i].plan.v[k];
          Probe *q = VEC_PUSH(pr); q->text = stmt_text(l, st[i].f->rule, st[i].f->ops, st[i].f->nops, p->vals); q->at = p->at;
        }
      if (!pr.n) break;
      Ans *res = xrealloc(NULL, sizeof *res * (size_t)pr.n);
      run_probes(l, pr.v, res, pr.n);
      i64 at = 0;
      for (i64 i = 0; i < gen.n; i++) {
        if (st[i].done) continue;
        i64 n = st[i].plan.n;
        step_feed(l, &st[i], res + at, &seeds);
        at += n;
      }
      for (i64 i = 0; i < pr.n; i++) { ans_free(&res[i]); free(pr.v[i].text); }
      free(res); free(pr.v);
    }
    for (i64 i = 0; i < gen.n; i++) {
      Step *s = &st[i];
      for (i64 k = 0; k < s->hits.n; k++) free(s->hits.v[k].bytes);
      free(s->hits.v); free(s->bit_lo); free(s->neg_lo); free(s->bit_on); free(s->neg_on); free(s->seen); free(s->want);
      free(s->obase); free(s->ob);
      plan_clear(s); free(s->plan.v);
    }
    free(st);
    qsort(seeds.v, (size_t)seeds.n, sizeof *seeds.v, cmp_seed);
    gen.n = 0;
    for (i64 i = 0; i < seeds.n; i++) {
      Seed *e = &seeds.v[i];
      add_form(L, e->rule, e->ops, e->nops, e->vals, &e->ans, &gen);
      ans_free(&e->ans); free(e->vals);
    }
    free(seeds.v);
  }
  free(gen.v);
  qsort(L->forms.v, (size_t)L->forms.n, sizeof *L->forms.v, cmp_form);
}

/* ---------------------------------------------------------------- output */
static void put_form(Buf *b, const Lib *l, const Form *f) {
  buf_printf(b, "form %s %d\n", l->rid[f->rule], f->k);
  buf_puts(b, "  path "); buf_puts(b, f->sig); buf_put(b, "\n", 1);
  buf_puts(b, "  bytes "); put_hex(b, f->b, f->nb); buf_put(b, "\n", 1);
  if (f->pc && f->rel < 0) { buf_puts(b, "  pc\n"); return; }
  for (int j = 0; j < f->nops; j++) {
    const Op *o = &f->ops[j];
    if (o->cls >= 0) {
      const Class *c = &l->cls.v[o->cls];
      buf_printf(b, "  op %s %s base %s\n", o->name, c->name, c->r[reg_of(l, o->cls, (i64)f->base[j])].name);
      buf_puts(b, "    regs");
      for (int i = 0; i < f->nregs[j]; i++) { buf_put(b, " ", 1); buf_puts(b, c->r[f->regs[j][i]].name); }
      buf_put(b, "\n", 1);
    } else if (j == f->rel) {
      buf_printf(b, "  op %s num rel %d base ", o->name, (int)f->bias); put_num(b, f->off); buf_put(b, "\n", 1);
    } else {
      buf_printf(b, "  op %s num base ", o->name); put_num(b, f->base[j]); buf_put(b, "\n", 1);
    }
    for (int i = 0; i < 64; i++)
      if (f->cols[j].has[i]) { buf_printf(b, "    col %d ", i); put_hex(b, f->cols[j].col[i], f->nb); buf_put(b, "\n", 1); }
    if (o->cls < 0 && f->has_neg[j]) {
      buf_puts(b, "    neg "); put_num(b, f->neg[j]); buf_puts(b, " sign "); put_hex(b, f->sign[j], f->nb); buf_put(b, "\n", 1);
    }
  }
  buf_printf(b, "  linear %d\n", f->linear);
}

static void form_free(Form *f) {
  for (int j = 0; j < f->nops; j++) {
    for (int i = 0; i < 64; i++) free(f->cols[j].col[i]);
    free(f->regs[j]); free(f->sign[j]);
  }
  free(f->sig); free(f->b); free(f->base); free(f->cols); free(f->regs); free(f->nregs); free(f->has_neg); free(f->neg); free(f->sign);
  free(f);
}

fp_result fp_rule_db(const char *path, int jobs) {
  fp_result r;
  memset(&r, 0, sizeof r);
  char *diag = NULL;
  Lib *l = lib_new(path, jobs < 1 ? 1 : jobs, &diag);
  if (!l || !l->p) { lib_free(l); r.diag = diag; return r; }
  Buf b = {0};
  buf_puts(&b, "fiat-ruledb 2\n");
  fp_result m = fp_render(l->p);
  buf_put(&b, m.data, (size_t)m.size);
  if (m.size && m.data[m.size - 1] != '\n') buf_put(&b, "\n", 1);
  fp_result_free(&m);
  for (i64 i = 0; i < l->cls.n; i++) {
    const Class *c = &l->cls.v[i];
    buf_printf(&b, "class %s\n", c->name);
    for (int k = 0; k < c->n; k++) { buf_puts(&b, "  reg "); put_num(&b, (u64)c->r[k].v); buf_printf(&b, " %s\n", c->r[k].name); }
  }
  buf_puts(&b, "forms\n");
  RuleOps *ro = xrealloc(NULL, sizeof *ro * (size_t)(l->rules.n + 1));
  for (i64 x = 0; x < l->rules.n; x++) ro[x] = rule_ops(l, (int)x);
  Learner L = {l, {0}, NULL};
  L.known = xrealloc(NULL, sizeof *L.known * (size_t)(l->rules.n + 1));
  memset(L.known, 0, sizeof *L.known * (size_t)(l->rules.n + 1));
  learn(&L, ro);
  for (i64 i = 0; i < L.forms.n; i++) { put_form(&b, l, L.forms.v[i]); form_free(L.forms.v[i]); }
  buf_puts(&b, "end\n");
  for (i64 x = 0; x < l->rules.n; x++) { free(ro[x].ops); free(L.known[x].v); }
  free(ro); free(L.known); free(L.forms.v);
  lib_free(l);
  r.ok = 1; r.size = (i64)b.n; r.data = (uint8_t *)take(&b);
  return r;
}
