/* main.c – fiat0-compatible CLI over fiatport.h: fiat-c [--with RULES.fi]... IN.fi OUT [ARG...]
 * Writes OUT and exits 0, or prints "fiat: " and the diagnostics on stderr and exits 1.
 * Runs the build on a thread with a 1 GiB stack: rules nest 256 deep. */
#include "fiatport.h"
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>

static int argc_; static char **argv_; static int rc_;
static void *run(void *unused) {
  (void)unused;
  int a = 1;
  while (a + 1 < argc_ && !strcmp(argv_[a], "--with")) a += 2;
  if (argc_ - a < 2) { fputs("usage: fiat-c [--with RULES.fi]... IN.fi OUT [ARG...]\n", stderr); rc_ = 2; return NULL; }
  char *overs[256]; int nover = 0;
  for (int i = 1; i < a && nover < 256; i += 2) overs[nover++] = argv_[i + 1];
  fp_result r = fp_assemble(argv_[a], argc_ - a - 2, argv_ + a + 2, nover, overs, NULL, NULL);
  if (!r.ok) { fprintf(stderr, "fiat: %s", r.diag); fp_result_free(&r); rc_ = 1; return NULL; }
  FILE *f = fopen(argv_[a + 1], "wb");
  if (!f || (r.size && fwrite(r.data, 1, (size_t)r.size, f) != (size_t)r.size) || fclose(f)) { fputs("fiat: cannot write output\n", stderr); rc_ = 1; }
  else chmod(argv_[a + 1], 0755);
  fp_result_free(&r); return NULL;
}
int main(int argc, char **argv) {
  argc_ = argc; argv_ = argv;
  pthread_attr_t at; pthread_attr_init(&at); pthread_attr_setstacksize(&at, (size_t)1 << 30);
  pthread_t t; if (pthread_create(&t, &at, run, NULL)) { run(NULL); return rc_; }
  pthread_join(t, NULL); return rc_;
}
