/* main.c – fiat0-compatible CLI over fiat/fiat.h: fiat-c [--dump-model | --emit-code | --rule-db | --emit-encoder | --query Q] [--with RULES.fi]... IN.fi OUT [ARG...]
 * Writes OUT and exits 0, or prints "fiat: " and the diagnostics on stderr and exits 1.
 * --dump-model writes the canonical model (docs/MODEL.md) to OUT instead of assembling;
 * --emit-code writes C source that builds the model (docs/CODEGEN.md; run it with fiat-c-gen).
 * --rule-db writes the rule database (docs/RULEDB.md) of the library IN.fi, probing on FIAT_JOBS
 * threads (default: the online CPU count).
 * --emit-encoder writes a C99 encoder (docs/ENCODERS.md) generated from the rule database IN (run it
 * with fiat-c-encrun).
 * --query Q writes the answer to L3 query Q (docs/QUERY.md).
 * --meanings LIB[,LIB...] answers L5 requests on stdin (docs/SIMULATE.md; fp_meanings).
 * Runs the build on a thread with a 1 GiB stack: rules nest 256 deep. */
#include "fiat/fiat.h"
#include <pthread.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>

static int argc_; static char **argv_; static int rc_;
static void *run(void *unused) {
  (void)unused;
  if (argc_ > 1 && !strcmp(argv_[1], "--meanings")) { rc_ = fp_meanings(argc_ - 2, argv_ + 2); return NULL; }
  int a = 1, model = 0, code = 0, ruledb = 0, enc = 0, nover = 0; char *overs[256]; const char *query = NULL;
  while (a + 1 < argc_ && (!strcmp(argv_[a], "--with") || !strcmp(argv_[a], "--dump-model") || !strcmp(argv_[a], "--emit-code") ||
                           !strcmp(argv_[a], "--rule-db") || !strcmp(argv_[a], "--emit-encoder") ||
                           !strcmp(argv_[a], "--query"))) {
    if (!strcmp(argv_[a], "--dump-model")) { model = 1; a++; continue; }
    if (!strcmp(argv_[a], "--emit-code")) { code = 1; a++; continue; }
    if (!strcmp(argv_[a], "--rule-db")) { ruledb = 1; a++; continue; }
    if (!strcmp(argv_[a], "--emit-encoder")) { enc = 1; a++; continue; }
    if (!strcmp(argv_[a], "--query")) query = argv_[a + 1];
    else if (nover < 256) overs[nover++] = argv_[a + 1];
    a += 2;
  }
  if (argc_ - a < 2) { fputs("usage: fiat-c [--dump-model | --emit-code | --rule-db | --emit-encoder | --query Q] [--with RULES.fi]... IN.fi OUT [ARG...]\n", stderr); rc_ = 2; return NULL; }
  fp_result r;
  if (code) {
    char *diag; fp_program *p = fp_parse(argv_[a], nover, overs, NULL, NULL, &diag);
    if (p) { r = fp_emit_code(p, argv_[a]); fp_program_free(p); } else { memset(&r, 0, sizeof r); r.diag = diag; }
  } else if (ruledb) {
    const char *j = getenv("FIAT_JOBS");
    long n = j && *j ? strtol(j, NULL, 10) : sysconf(_SC_NPROCESSORS_ONLN);
    r = fp_rule_db(argv_[a], n < 1 ? 1 : n > 1024 ? 1024 : (int)n);
  } else if (enc) {
    FILE *in = fopen(argv_[a], "rb"); char *t = NULL; size_t n = 0, k;
    for (char blk[65536]; in && (k = fread(blk, 1, sizeof blk, in)) > 0; n += k) memcpy((t = realloc(t, n + k)) + n, blk, k);
    const char *base = strrchr(argv_[a], '/');
    if (in) { fclose(in); r = fp_emit_encoder(t ? t : "", (int64_t)n, base ? base + 1 : argv_[a]); }
    else { memset(&r, 0, sizeof r); r.diag = malloc(strlen(argv_[a]) + 32); if (r.diag) sprintf(r.diag, "cannot open %s\n", argv_[a]); }
    free(t);
  } else if (query) r = fp_query(argv_[a], query, argc_ - a - 2, argv_ + a + 2, nover, overs, NULL, NULL);
  else r = model ? fp_dump_model(argv_[a], nover, overs, NULL, NULL)
                   : fp_assemble(argv_[a], argc_ - a - 2, argv_ + a + 2, nover, overs, NULL, NULL);
  if (!r.ok) { fprintf(stderr, "fiat: %s", r.diag); fp_result_free(&r); rc_ = 1; return NULL; }
  FILE *f = fopen(argv_[a + 1], "wb");
  if (!f || (r.size && fwrite(r.data, 1, (size_t)r.size, f) != (size_t)r.size) || fclose(f)) { fputs("fiat: cannot write output\n", stderr); rc_ = 1; }
  else if (!code && !query && !ruledb && !enc) chmod(argv_[a + 1], 0755);
  fp_result_free(&r); return NULL;
}
#include "../../common/meaning.h"
int main(int argc, char **argv) {
  if (argc > 1 && !strcmp(argv[1], "--eval-meaning")) return m_command(argc - 2, (const char *const *)(argv + 2));
  argc_ = argc; argv_ = argv;
  pthread_attr_t at; pthread_attr_init(&at); pthread_attr_setstacksize(&at, (size_t)1 << 30);
  pthread_t t; if (pthread_create(&t, &at, run, NULL)) { run(NULL); return rc_; }
  pthread_join(t, NULL); return rc_;
}
