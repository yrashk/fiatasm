/* unit.c – `use "path" as NAME` (SPEC 10.2): a unit built in isolation while loading.
 *
 * Layer: called by load.c. The unit gets its own World in the same Ctx (shared reader, fatal
 * buffer and arguments), is loaded, parsed and settled, and its diagnostics become the program's
 * fatal error. The program sees the image as bytes(NAME) and each exported number as a line
 * `let NAME.EXPORT [: CLASS] = V`. Exports are the unit's names decreed in its last round, with
 * no `.` or `~` (labels, not locals or rule paths), in bytewise name order (docs/MODEL.md), never
 * symbol or hash order (AGENTS rule 5). */
#include "fp_internal.h"

static bool is_export(const World *u, const Sym *y) {
  return y->round == u->round && y->val.st == V_INT && !memchr(y->name, '.', (size_t)y->len) &&
         !memchr(y->name, '~', (size_t)y->len);
}

static int by_name(const void *a, const void *b) {
  const Sym *x = *(const Sym *const *)a, *y = *(const Sym *const *)b;
  int c = memcmp(x->name, y->name, (size_t)(x->len < y->len ? x->len : y->len));
  return c ? c : (x->len > y->len) - (x->len < y->len);
}

/* let PREFIX.NAME [: CLASS] = V, as a loaded line of w. */
static void add_export(World *w, World *u, int32_t prefix, const Sym *y, fp_where at) {
  fp_tok *ts = grab(&w->perm, sizeof *ts * 6);
  int n = 0;
  ts[n].k = FP_ID; ts[n++].sym = KW_LET;
  Buf q = {0};
  buf_put(&q, sym(w, prefix)->name, (size_t)sym(w, prefix)->len);
  buf_put(&q, ".", 1);
  buf_put(&q, y->name, (size_t)y->len);
  ts[n].k = FP_ID; ts[n++].sym = intern(w, q.d, (int)q.n);
  free(q.d);
  if (y->val.cls >= 0) {
    const Sym *cls = sym(u, y->val.cls);
    ts[n].k = FP_OP; ts[n++].op = fp_ops[OP_COLON];
    ts[n].k = FP_ID; ts[n++].sym = intern(w, cls->name, cls->len);
  }
  ts[n].k = FP_OP; ts[n++].op = fp_ops[OP_EQ];
  ts[n].k = FP_NUM; ts[n++].v = y->val.v;
  add_line(w, (fp_span){ts, n}, at);
}

void load_unit(World *w, const char *path, int32_t prefix, int depth, fp_where at) {
  World *u = world_new(w->ctx);                  /* owned by the Ctx, freed with the program */
  Ids top = {0}, over = {0};
  Ctx *c = w->ctx;
  i64 first = c->src_overlays.n;
  bool outer = c->loading_overlay;
  c->loading_overlay = false;                    /* a unit is a world of its own, wherever its `use` stands */
  load(u, path, depth);
  parse(u, &top, 0, false);
  c->loading_overlay = true;                     /* the unit's own `with` overlays apply inside it only (SPEC 10.2) */
  for (i64 i = first; i < c->src_overlays.n; i++) { u->lines.n = 0; load(u, c->src_overlays.v[i], 0); parse(u, &over, 0, false); }
  c->loading_overlay = outer;
  for (i64 i = first; i < c->src_overlays.n; i++) free(c->src_overlays.v[i]);
  c->src_overlays.n = first;
  settle(u, top.v, top.n, link_overlays(u, &over));
  free(top.v); free(over.v);
  if (u->errs.n) {
    Buf *b = &w->ctx->fatal;
    b->n = 0;
    buf_put(b, u->errs.d, u->errs.n);
    longjmp(w->ctx->jump, JUMP_DIAGNOSTICS);
  }
  uint8_t *image = grab(&w->perm, u->out.n + 1);
  if (u->out.n) memcpy(image, u->out.d, u->out.n);
  Sym *p = sym(w, prefix);
  p->unit_bytes = image; p->unit_len = (i64)u->out.n; p->has_unit = true;
  const Sym **ex = xrealloc(NULL, sizeof *ex * (size_t)(u->syms.n + 1));
  size_t nex = 0;
  for (i64 s = 0; s < u->syms.n; s++) if (is_export(u, &u->syms.v[s])) ex[nex++] = &u->syms.v[s];
  qsort(ex, nex, sizeof *ex, by_name);
  for (size_t e = 0; e < nex; e++) add_export(w, u, prefix, ex[e], at);
  free(ex);
}
