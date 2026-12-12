/* genrun.c – runner for C written by `fiat-c --emit-code` (docs/CODEGEN.md), linked with one
 * generated file, which defines fiat_gen_program:
 *   GEN --dump-model OUT   write the model the generated code builds (docs/MODEL.md)
 *   GEN OUT [ARG...]       assemble it, as fiat0 IN.fi OUT ARG... would
 * Exits 0, or prints "fiat: " and the diagnostics and exits 1. Like main.c, it runs on a thread
 * with a 1 GiB stack: rules nest 256 deep. */
#include "fiat/fiat.h"
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>

fp_program *fiat_gen_program(fp_read_fn read, void *user, char **diag);
static int argc_; static char **argv_; static int rc_;
static void *run(void *unused) {
  (void)unused;
  int model = argc_ >= 3 && !strcmp(argv_[1], "--dump-model");
  if (argc_ < 2 || (model && argc_ != 3)) { fputs("usage: GEN --dump-model OUT | GEN OUT [ARG...]\n", stderr); rc_ = 2; return NULL; }
  char *diag; fp_program *p = fiat_gen_program(NULL, NULL, &diag); fp_result r;
  if (!p) { memset(&r, 0, sizeof r); r.diag = diag; }
  else { r = model ? fp_render(p) : fp_run(p, argc_ - 2, argv_ + 2); fp_program_free(p); }
  if (!r.ok) { fprintf(stderr, "fiat: %s", r.diag); fp_result_free(&r); rc_ = 1; return NULL; }
  const char *out = argv_[1 + model];
  FILE *f = fopen(out, "wb");
  if (!f || (r.size && fwrite(r.data, 1, (size_t)r.size, f) != (size_t)r.size) || fclose(f)) { fputs("fiat: cannot write output\n", stderr); rc_ = 1; }
  else if (!model) chmod(out, 0755);
  fp_result_free(&r); return NULL;
}
int main(int argc, char **argv) {
  argc_ = argc; argv_ = argv;
  pthread_attr_t at; pthread_attr_init(&at); pthread_attr_setstacksize(&at, (size_t)1 << 30);
  pthread_t t; if (pthread_create(&t, &at, run, NULL)) { run(NULL); return rc_; }
  pthread_join(t, NULL); return rc_;
}
