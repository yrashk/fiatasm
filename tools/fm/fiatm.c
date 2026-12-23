/* fiatm.c – the meanings toolkit's command line (issue #122). Tools only: building Fiat never needs it.
 *
 *   fiatm sim [--lib FILE] [--stats] [--undef V|stop] ELF [ARG ...]   run an ELF on rules and meanings
 *   fiatm means LIB[,LIB...] [STATEMENT]                               list meanings, or bind one statement
 *   fiatm dis LIB IMAGE [ADDRESS [SKIP [LENGTH]]]                     disassemble: the rules run backwards
 *   fiatm serve [--dis LIB] LIB[,LIB...]                               requests for the Python checkers (serve.c)
 *   fiatm lift x64|a64|rv64 IMAGE [BASE_HEX] [--red-zone N]            native code to portable Lira (lift.c)
 *   fiatm synth LIB[,LIB...] MEANING [OPTIONS]                         synthesize instructions from meaning (synth.c)
 *
 * The binary lives in build/; libraries are found under the repository root, its parent. */
#define _XOPEN_SOURCE 700
#include "sim.h"
#include "serve.h"
#include "synth.h"
#include "function.h"
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static char g_root[PATH_MAX];
static const char *g_argv0;

const char *fm_root(void) {
  if (g_root[0]) return g_root;
  char exe[PATH_MAX];
  ssize_t n = readlink("/proc/self/exe", exe, sizeof exe - 1);
  if (n > 0) exe[n] = 0;
  else if (!g_argv0 || !realpath(g_argv0, exe)) { strcpy(g_root, "."); return g_root; }
  char *s = strrchr(exe, '/'); if (s) *s = 0;          /* build/ */
  s = strrchr(exe, '/'); if (s) *s = 0;                /* the repository */
  snprintf(g_root, sizeof g_root, "%s", exe);
  return g_root;
}

static int means_main(int argc, char **argv) {
  if (argc < 1) { fprintf(stderr, "usage: fiatm means LIB[,LIB...] [STATEMENT]\n"); return 2; }
  const char *paths[16]; int np = 0;
  char *libs = strdup(argv[0]);
  for (char *t = strtok(libs, ","); t && np < 16; t = strtok(NULL, ",")) paths[np++] = t;
  fm_lib *L = fm_lib_new(paths, np, NULL, 0);
  if (!L) { fprintf(stderr, "%s\n", fm_error()); return 1; }
  if (argc > 1) {
    fm_found f; fm_meaning *m = fm_find(L, argv[1], 0, &f);
    if (!m) { fprintf(stderr, "no meaning\n"); return 1; }
    printf("%s\n", m->where);
    fm_label lab = {"$", 0};
    fm_body *b = fm_bind(L, m, &f, &lab, 1);
    if (!b) { fprintf(stderr, "%s\n", fm_error()); return 1; }
    char *r = fm_ir_repr(b); printf("%s\n", r); free(r);
    return 0;
  }
  int rules = 0, have = 0;
  for (int i = 0; i < fm_lib_nrules(L); i++) { fm_rule *r = fm_lib_rule(L, i); if (fm_rule_helper(r)) continue; rules++; if (r->meaning) have++; }
  printf("%d/%d rules have meanings; %d standalone meanings\n", have, rules, fm_lib_nstandalone(L));
  for (int i = 0; i < fm_lib_nrules(L); i++) {
    fm_rule *r = fm_lib_rule(L, i);
    if (fm_rule_helper(r) || r->meaning) continue;
    char *t = fm_toks_text(r->toks, r->ntoks); printf("  no meaning: %s %s\n", r->where, t); free(t);
  }
  return 0;
}

int main(int argc, char **argv) {
  if (argc > 1 && !strcmp(argv[1], "eval-meaning")) return m_command(argc - 2, (const char *const *)(argv + 2));
  g_argv0 = argv[0];
  if (argc >= 2 && !strcmp(argv[1], "sim")) return fm_sim_main(argc - 2, argv + 2);
  if (argc >= 2 && !strcmp(argv[1], "dis")) return fm_dis_main(argc - 1, argv + 1);
  if (argc >= 2 && !strcmp(argv[1], "serve")) return fm_serve_main(argc - 2, argv + 2);
  if (argc >= 2 && !strcmp(argv[1], "lift")) return fm_lift_main(argc - 2, argv + 2);
  if (argc >= 3 && !strcmp(argv[1], "synth") && !strcmp(argv[2], "--dag")) return fm_dag_main(argc - 3, argv + 3);
  if (argc >= 3 && !strcmp(argv[1], "synth") && !strcmp(argv[2], "--target")) return fm_function_main(argc - 3, argv + 3);
  if (argc >= 2 && !strcmp(argv[1], "synth")) return fm_synth_main(argc - 2, argv + 2);
  if (argc >= 2 && !strcmp(argv[1], "means")) return means_main(argc - 2, argv + 2);
  fprintf(stderr, "usage: fiatm sim|means|serve|dis|lift|synth|eval-meaning ...\n");
  return 2;
}
