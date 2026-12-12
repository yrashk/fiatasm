/* program.c – the public entry points of include/fiat/fiat.h: parse, link, run, render.
 *
 * Layer: the API, mirroring ports/python/fiat/engine.py: fp_parse is parse_program (load and parse
 * the program, then source `with` overlays, then caller overlays, then link), fp_build (build.c)
 * gives the same unlinked model from generated code, fp_run links if needed and settles, fp_render
 * dumps. Each entry point owns its setjmp; nothing it returns points into a freed world.
 * Ownership: an fp_program owns its Ctx, which owns every World; fp_result buffers are malloc'd
 * and freed by fp_result_free. */
#include "fp_internal.h"

uint8_t *read_file(void *user, const char *path, int64_t *n) {
  (void)user;
  FILE *f = fopen(path, "rb");
  if (!f) return NULL;
  Buf b = {0};
  char t[65536];
  size_t k;
  while ((k = fread(t, 1, sizeof t, f)) > 0) buf_put(&b, t, k);
  if (ferror(f)) { fclose(f); free(b.d); return NULL; }
  fclose(f);
  *n = (int64_t)b.n;
  return (uint8_t *)(b.d ? b.d : xrealloc(NULL, 1));
}

fp_program *program_new(fp_read_fn read, void *user) {
  fp_program *p = xrealloc(NULL, sizeof *p);
  memset(p, 0, sizeof *p);
  Ctx *c = p->ctx = xrealloc(NULL, sizeof *c);
  memset(c, 0, sizeof *c);
  c->read = read ? read : read_file;
  c->user = user;
  p->lastover = -1;
  return p;
}

void fp_program_free(fp_program *p) {
  if (!p) return;
  Ctx *c = p->ctx;
  free(p->top.v); free(p->over.v);
  for (i64 i = 0; i < c->worlds.n; i++) world_free(c->worlds.v[i]);
  for (i64 i = 0; i < c->src_overlays.n; i++) free(c->src_overlays.v[i]);
  free(c->worlds.v); free(c->src_overlays.v); free(c->fatal.d);
  free(c); free(p);
}

char *fatal_text(Ctx *c, JumpKind how) {
  if (how == JUMP_FATAL) buf_put(&c->fatal, "\n", 1);   /* diagnostics already end in one */
  return xstrdup(c->fatal.d ? c->fatal.d : "");
}

/* Overlay rules and shapes above the world's (SPEC 12). The oldest overlay shape, or -1. */
int32_t link_overlays(World *w, const Ids *over) {
  for (i64 i = 0; i < over->n; i++) {
    const fp_node *n = &w->nodes.v[over->v[i]];
    if (n->k == FP_RULE) {
      fp_rule *r = &w->rules.v[n->id];
      Sym *y = sym(w, r->pat[0].t.sym);
      r->over = 1; r->older = y->over; y->over = n->id;
    } else if (n->k == FP_SHAPE) {
      w->shapes.v[n->id].older = w->overshapes;
      w->overshapes = n->id;
    } else die(w, n->w, "an overlay holds only rules");
  }
  int32_t last = w->overshapes;                  /* settle hangs program shapes below the oldest */
  while (last >= 0 && w->shapes.v[last].older >= 0) last = w->shapes.v[last].older;
  return last;
}

static void link_program(fp_program *p) {
  p->lastover = link_overlays(p->w, &p->over);
  p->linked = true;
}

fp_program *fp_parse(const char *path, int nover, char **overs, fp_read_fn read, void *user, char **diag_out) {
  fp_program *p = program_new(read, user);
  Ctx *c = p->ctx;
  int how = setjmp(c->jump);
  if (!how) {
    World *w = p->w = world_new(c);
    load(w, path, 0);
    parse(w, &p->top, 0, false);
    c->loading_overlay = true;
    i64 nsrc = c->src_overlays.n;
    for (i64 i = 0; i < nsrc + nover; i++) {
      w->lines.n = 0;
      load(w, i < nsrc ? c->src_overlays.v[i] : overs[i - nsrc], 0);
      parse(w, &p->over, 0, false);
    }
    c->loading_overlay = false;
    link_program(p);
    if (diag_out) *diag_out = NULL;
    return p;
  }
  if (diag_out) *diag_out = fatal_text(c, (JumpKind)how);
  fp_program_free(p);
  return NULL;
}

static fp_result result_ok(uint8_t *data, size_t n) {
  fp_result r;
  memset(&r, 0, sizeof r);
  r.ok = 1; r.data = data; r.size = (int64_t)n;
  return r;
}

static fp_result result_failed(char *diag) {
  fp_result r;
  memset(&r, 0, sizeof r);
  r.diag = diag;
  return r;
}

fp_result fp_run(fp_program *p, int nargs, char **args) {
  Ctx *c = p->ctx;
  World *w = p->w;
  int how = setjmp(c->jump);
  if (how) return result_failed(fatal_text(c, (JumpKind)how));
  c->args = args; c->nargs = nargs;
  if (!p->linked) link_program(p);
  settle(w, p->top.v, p->top.n, p->lastover);
  if (w->errs.n) return result_failed(xstrdup(w->errs.d));
  uint8_t *image = xrealloc(NULL, w->out.n + 1);
  if (w->out.n) memcpy(image, w->out.d, w->out.n);
  return result_ok(image, w->out.n);
}

fp_result fp_render(fp_program *p) {
  Buf b = {0};
  dump_model(p->w, &b, &p->top, &p->over);
  return result_ok((uint8_t *)(b.d ? b.d : xrealloc(NULL, 1)), b.n);
}

fp_result fp_assemble(const char *path, int nargs, char **args, int nover, char **overs, fp_read_fn read, void *user) {
  char *diag;
  fp_program *p = fp_parse(path, nover, overs, read, user, &diag);
  if (!p) return result_failed(diag);
  fp_result r = fp_run(p, nargs, args);
  fp_program_free(p);
  return r;
}

fp_result fp_dump_model(const char *path, int nover, char **overs, fp_read_fn read, void *user) {
  char *diag;
  fp_program *p = fp_parse(path, nover, overs, read, user, &diag);
  if (!p) return result_failed(diag);
  fp_result r = fp_render(p);
  fp_program_free(p);
  return r;
}

void fp_result_free(fp_result *r) {
  free(r->data); free(r->diag);
  memset(r, 0, sizeof *r);
}
