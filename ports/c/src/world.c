/* world.c – operators, keywords, symbols, worlds and diagnostics.
 *
 * Layer: the shared state every stage works on. A World is one program or one `use` unit; it
 * interns symbols into an open-addressing table (FNV-1a, power-of-two size, at most half full).
 * Symbol ids are creation order, which generated code relies on (build.c). Hash order never
 * reaches output. die() unwinds to the entry point with longjmp; diag() collects a diagnostic
 * for the current round, which the round discards if it is not the last. */
#include "fp_internal.h"

/* Order is the operator number in generated code: append only. */
const char *const fp_ops[OP_COUNT] = {"=>", "<<", ">>", "==", "!=", "<=", ">=", "-", "+", "*", "/", "%", "&", "|", "^",
                                      "~", "!", "<", ">", "=", "(", ")", "[", "]", ",", ":", "$", "@", "#", "{", "}",
                                      "?", "\0"};

static const char *const KEYWORDS[NKEYWORDS] = {
  "end", "else", "if", "rule", "let", "emit", "fill", "org", "assert", "ghost", "next", "include", "with", "use",
  "as", "bytes", "known", "has", "last", "fits", "len", "file", "arg", "means", "state", "slice", "", "byteat"};

const char *op_lookup(const char *s, size_t n) {
  for (int i = 0; i < OP_COUNT; i++)
    if (strlen(fp_ops[i]) == n && !memcmp(fp_ops[i], s, n)) return fp_ops[i];
  if (n == 1 && !*s) return fp_ops[OP_NUL];   /* "\0" has no length of its own */
  return NULL;
}

int op_index(const char *op) {
  int i = 0;
  while (fp_ops[i] != op) i++;
  return i;
}

/* ---------------------------------------------------------------- symbols */
static u64 fnv1a(const char *s, int n) {
  u64 h = 14695981039346656037u;
  for (int i = 0; i < n; i++) h = (h ^ (unsigned char)s[i]) * 1099511628211u;
  return h;
}

static void rehash(World *w) {
  u64 cap = w->nslots ? w->nslots * 2 : 1 << 12;
  int32_t *t = xrealloc(NULL, sizeof *t * cap);
  for (u64 i = 0; i < cap; i++) t[i] = -1;
  for (i64 i = 0; i < w->syms.n; i++) {
    u64 j = w->syms.v[i].hash & (cap - 1);
    while (t[j] >= 0) j = (j + 1) & (cap - 1);
    t[j] = (int32_t)i;
  }
  free(w->slots);
  w->slots = t; w->nslots = cap;
}

/* The slot holding s, or the empty slot where it would go. */
static u64 slot_of(const World *w, const char *s, int n, u64 h) {
  u64 j = h & (w->nslots - 1);
  for (; w->slots[j] >= 0; j = (j + 1) & (w->nslots - 1)) {
    const Sym *y = &w->syms.v[w->slots[j]];
    if (y->hash == h && y->len == n && !memcmp(y->name, s, (size_t)n)) break;
  }
  return j;
}

int32_t sym_find(const World *w, const char *s, int n) {
  return w->nslots ? w->slots[slot_of(w, s, n, fnv1a(s, n))] : -1;
}

int32_t intern(World *w, const char *s, int n) {
  if ((u64)w->syms.n * 2 >= w->nslots) rehash(w);
  u64 h = fnv1a(s, n), j = slot_of(w, s, n, h);
  if (w->slots[j] >= 0) return w->slots[j];
  Sym *y = VEC_PUSH(w->syms);
  char *name = grab(&w->perm, (size_t)n + 1);
  memcpy(name, s, (size_t)n);
  y->name = name; y->len = n; y->hash = h;
  y->val = y->old = y->gval = y->glast = UNKNOWN_VAL;
  y->rules = y->over = -1;
  return w->slots[j] = (int32_t)(w->syms.n - 1);
}

/* ---------------------------------------------------------------- worlds */
World *world_new(Ctx *c) {
  World *w = xrealloc(NULL, sizeof *w);
  memset(w, 0, sizeof *w);
  w->ctx = c;
  *VEC_PUSH(c->worlds) = w;
  for (int k = 0; k < NKEYWORDS; k++) {
    int32_t s = intern(w, KEYWORDS[k], (int)strlen(KEYWORDS[k]));
    if (s != k) abort();                        /* keyword ids are fixed: a fresh world interns them first */
  }
  w->scope = SYM_TOP_SCOPE;
  w->shapes_head = w->overshapes = w->under = -1;
  w->dyn = "";
  return w;
}

void world_free(World *w) {
  arena_free(&w->perm); arena_free(&w->scratch);
  for (i64 i = 0; i < w->meanings.n; i++) free(w->meanings.v[i].lines.v);
  free(w->syms.v); free(w->slots); free(w->cells.v); free(w->cell_slots); free(w->lines.v); free(w->pending.v);
  free(w->nodes.v); free(w->rules.v); free(w->shapes.v); free(w->meanings.v); free(w->extras.v);
  free(w->out.d); free(w->errs.d);
  free(w);
}

/* ---------------------------------------------------------------- diagnostics */
void die(World *w, fp_where at, const char *f, ...) {
  Buf *b = &w->ctx->fatal;
  b->n = 0;
  if (at.file) buf_printf(b, "%s:%lld: ", at.file, (long long)at.line);
  va_list a;
  va_start(a, f); buf_vprintf(b, f, a); va_end(a);
  longjmp(w->ctx->jump, JUMP_FATAL);
}

void diag(World *w, const char *f, ...) {
  buf_printf(&w->errs, "%s:%lld: ", w->at.file, (long long)w->at.line);
  va_list a;
  va_start(a, f); buf_vprintf(&w->errs, f, a); va_end(a);
  buf_put(&w->errs, "\n", 1);
}

/* ---------------------------------------------------------------- tokens */
i64 find_op(fp_span t, enum Op o) {
  for (i64 i = 0; i < t.n; i++) if (isop(&t.t[i], o)) return i;
  return -1;
}

bool same_toks(const fp_tok *a, i64 n, const fp_tok *b, i64 m, const char *exclude) {
  if (n != m) return false;
  for (i64 i = 0; i < n; i++) {
    if (a[i].k != b[i].k) return false;
    switch (a[i].k) {
      case FP_NUM: case FP_POS: if (a[i].v != b[i].v) return false; break;
      case FP_ID: if (a[i].sym != b[i].sym) return false; break;
      case FP_OP: if (a[i].op != b[i].op || a[i].op == exclude) return false; break;
      case FP_STR: if (a[i].n != b[i].n || memcmp(a[i].p, b[i].p, (size_t)a[i].n)) return false; break;
      case FP_GRP: if (!same_toks(a[i].p, a[i].n, b[i].p, b[i].n, exclude)) return false; break;
    }
  }
  return true;
}
