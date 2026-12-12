/* serve.c – `fiatm serve`: meanings and decoding for the Python checkers (prove.py, mcheck.py, mmodel.py, lift_check.py),
 * which keep only their SMT side. One request per line on stdin, one answer per line on stdout; fields are
 * separated by tabs. Values print in decimal; IR prints in the Python literal notation of means.h.
 *
 * Start: `fiatm serve [--dis LIB] LIB[,LIB...]`. It first describes the library, one record per line, then READY:
 *   FILE name count zero        SCALAR name bits        SLICE class file lo bits mode
 *   REG name class value        LET name value
 *   RULE index where file head helper meaning-where|- tokens pattern body|-   (tokens, pattern, body: Python literals)
 *   STAND index where pattern body
 * Requests:
 *   F portable STATEMENT                  -> OK R|S index | NONE        the meaning that applies
 *   B portable STATEMENT LABELS           -> OK where IR | NONE | ERR message
 *                                            LABELS: name=value pairs separated by spaces ($ is the address)
 *   D pc hexbytes plain                   -> OK text size pref | NONE   decode one statement (--dis library)
 *   X pc hexbytes                         -> OK {text size B IR | text size N - | text size E message}...
 *                                            decode, find and bind each statement of the run in turn, as D (plain
 *                                            0, at most 64 bytes), F 0 and B 0 with $=its address would: B bound,
 *                                            N no meaning, E bind error. Stops at the end or at bytes no rule
 *                                            decodes, which the client then asks about with D.
 *   C op args...                          -> OK value | UNDEF | ERR message
 *                                            op: a function (sext, fadd, fexc.fadd, ...), bin:OP or un:OP
 *   M ...                                 machines: see mach.c */
#define _POSIX_C_SOURCE 200809L
#include "serve.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static void rtok(FILE *o, const fm_tok *t) {
  if (t->k == 'n') fprintf(o, "('n', %llu)", (unsigned long long)t->n);
  else {
    fprintf(o, "('%c', ", t->k);
    int sq = strchr(t->s, '\'') != NULL, dq = strchr(t->s, '"') != NULL;
    char q = sq && !dq ? '"' : '\'';
    fputc(q, o);
    for (const char *p = t->s; *p; p++) { if (*p == '\\' || *p == q) fputc('\\', o); fputc(*p, o); }
    fputc(q, o);
    fputc(')', o);
  }
}
static void rpat(FILE *o, const fm_pat *p) {
  fputc('[', o);
  for (int i = 0; i < p->n; i++) {
    if (i) fputs(", ", o);
    const fm_item *it = &p->v[i];
    if (!it->cap) { fputs("('lit', ", o); rtok(o, &it->lit); fputc(')', o); }
    else if (it->cls) fprintf(o, "('cap', '%s', '%s')", it->name, it->cls);
    else fprintf(o, "('cap', '%s', None)", it->name);
  }
  fputc(']', o);
}

static int split(char *line, char **f, int max) {
  int n = 0;
  f[n++] = line;
  for (char *p = line; *p && n < max; p++) if (*p == '\t') { *p = 0; f[n++] = p + 1; }
  return n;
}

static int labels_of(char *s, fm_label *out, int max) {
  int n = 0;
  for (char *t = strtok(s, " "); t && n < max; t = strtok(NULL, " ")) {
    char *eq = strchr(t, '=');
    if (!eq) continue;
    *eq = 0;
    out[n].name = t; out[n].v = (u64)strtoull(eq + 1, NULL, 10);
    if (eq[1] == '-') out[n].v = (u64)strtoll(eq + 1, NULL, 10);
    n++;
  }
  return n;
}

int fm_serve_main(int argc, char **argv) {
  const char *dislib = NULL;
  int i = 0;
  for (; i < argc && !strncmp(argv[i], "--", 2); i++)
    if (!strcmp(argv[i], "--dis") && i + 1 < argc) dislib = argv[++i];
  if (i >= argc) { fprintf(stderr, "usage: fiatm serve [--dis LIB] LIB[,LIB...]\n"); return 2; }
  const char *paths[16]; int np = 0;
  char *libs = strdup(argv[i]);
  for (char *t = strtok(libs, ","); t && np < 16; t = strtok(NULL, ",")) paths[np++] = t;
  fm_lib *L = fm_lib_new(paths, np, NULL, 0);
  if (!L) { printf("ERR\t%s\n", fm_error()); return 1; }
  FILE *o = stdout;
  for (int k = 0; k < fm_lib_nfiles(L); k++) { const fm_file *f = fm_lib_file(L, k); fprintf(o, "FILE\t%s\t%d\t%d\n", f->name, f->count, f->zero); }
  for (int k = 0; k < fm_lib_nscalars(L); k++) { const fm_scalar *s = fm_lib_scalar(L, k); fprintf(o, "SCALAR\t%s\t%d\n", s->name, s->bits); }
  for (int k = 0; k < fm_lib_nslices(L); k++) { const fm_slice *s = fm_lib_slice(L, k); fprintf(o, "SLICE\t%s\t%s\t%d\t%d\t%s\n", s->cls, s->file, s->lo, s->bits, s->mode); }
  for (int k = 0; k < fm_lib_nregs(L); k++) { const fm_reg *r = fm_lib_reg(L, k); fprintf(o, "REG\t%s\t%s\t%llu\n", r->name, r->cls, (unsigned long long)r->v); }
  for (int k = 0; k < fm_lib_nlets(L); k++) { u64 v; const char *n = fm_lib_let(L, k, &v); fprintf(o, "LET\t%s\t%llu\n", n, (unsigned long long)v); }
  for (int k = 0; k < fm_lib_nrules(L); k++) {
    fm_rule *r = fm_lib_rule(L, k);
    fprintf(o, "RULE\t%d\t%s\t%s\t%s\t%d\t%s\t[", k, r->where, r->file, r->head, fm_rule_helper(r), r->meaning ? r->meaning->where : "-");
    for (int j = 0; j < r->ntoks; j++) { if (j) fputs(", ", o); rtok(o, &r->toks[j]); }
    fputs("]\t", o); rpat(o, &r->pat);
    if (r->meaning) { char *b = fm_ir_repr(&r->meaning->body); fprintf(o, "\t%s\n", b); free(b); } else fputs("\t-\n", o);
  }
  for (int k = 0; k < fm_lib_nstandalone(L); k++) {
    fm_meaning *m = fm_lib_standalone(L, k);
    fprintf(o, "STAND\t%d\t%s\t", k, m->where); rpat(o, &m->pat);
    char *b = fm_ir_repr(&m->body); fprintf(o, "\t%s\n", b); free(b);
  }
  fm_dis *dis = NULL;
  fm_serve_state st = {L, NULL};
  fprintf(o, "READY\n"); fflush(o);
  char *line = NULL; size_t cap = 0; ssize_t n;
  while ((n = getline(&line, &cap, stdin)) > 0) {
    if (line[n - 1] == '\n') line[--n] = 0;
    char *f[16]; int nf = split(line, f, 16);
    if (!strcmp(f[0], "F") && nf >= 3) {
      fm_found fd; fm_meaning *m = fm_find(L, f[2], f[1][0] == '1', &fd);
      if (!m) fputs("NONE\n", o);
      else if (m->rule) { int idx = -1; for (int k = 0; k < fm_lib_nrules(L); k++) if (fm_lib_rule(L, k) == m->rule) idx = k; fprintf(o, "OK\tR\t%d\n", idx); }
      else { int idx = -1; for (int k = 0; k < fm_lib_nstandalone(L); k++) if (fm_lib_standalone(L, k) == m) idx = k; fprintf(o, "OK\tS\t%d\n", idx); }
    } else if (!strcmp(f[0], "B") && nf >= 3) {
      fm_found fd; fm_meaning *m = fm_find(L, f[2], f[1][0] == '1', &fd);
      if (!m) { fputs("NONE\n", o); fflush(o); continue; }
      fm_label lab[256]; int nl = nf >= 4 ? labels_of(f[3], lab, 256) : 0;
      fm_body *b = fm_bind(L, m, &fd, lab, nl);
      if (!b) { fprintf(o, "ERR\t%s\n", fm_error()); fflush(o); continue; }
      char *r = fm_ir_repr(b); fprintf(o, "OK\t%s\t%s\n", m->where, r); free(r);
    } else if (!strcmp(f[0], "D") && nf >= 4) {
      if (!dis) dis = fm_dis_new(dislib ? dislib : paths[0], NULL);
      if (!dis) { fputs("ERR\tcannot learn the decoder\n", o); fflush(o); continue; }
      size_t hl = strlen(f[2]) / 2; uint8_t *bytes = malloc(hl + 1);
      for (size_t k = 0; k < hl; k++) { unsigned v; sscanf(f[2] + 2 * k, "%2x", &v); bytes[k] = (uint8_t)v; }
      char text[1024]; int size = 0, pref = 0;
      int ok = fm_dis_one(dis, bytes, hl, (u64)strtoull(f[1], NULL, 10), f[3][0] == '1', text, sizeof text, &size, &pref);
      free(bytes);
      if (!ok) fputs("NONE\n", o);
      else fprintf(o, "OK\t%s\t%d\t%d\n", text, size, pref);
    } else if (!strcmp(f[0], "X") && nf >= 3) {
      if (!dis) dis = fm_dis_new(dislib ? dislib : paths[0], NULL);
      if (!dis) { fputs("ERR\tcannot learn the decoder\n", o); fflush(o); continue; }
      size_t hl = strlen(f[2]) / 2, at = 0; uint8_t *bytes = malloc(hl + 1);
      for (size_t k = 0; k < hl; k++) { unsigned v; sscanf(f[2] + 2 * k, "%2x", &v); bytes[k] = (uint8_t)v; }
      u64 pc = (u64)strtoull(f[1], NULL, 10);
      fputs("OK", o);
      while (at < hl) {
        char text[1024]; int size = 0, pref = 0;
        size_t len = hl - at < 64 ? hl - at : 64;      /* means.Dis.one passes at most 64 bytes */
        if (!fm_dis_one(dis, bytes + at, len, pc, 0, text, sizeof text, &size, &pref) || size <= 0) break;
        fprintf(o, "\t%s\t%d", text, size);
        fm_found fd; fm_meaning *m = fm_find(L, text, 0, &fd);
        if (!m) fputs("\tN\t-", o);
        else {
          fm_label lab[1] = {{"$", pc}};
          fm_body *b = fm_bind(L, m, &fd, lab, 1);
          if (!b) fprintf(o, "\tE\t%s", fm_error());
          else { char *r = fm_ir_repr(b); fprintf(o, "\tB\t%s", r); free(r); }
        }
        at += (size_t)size; pc += (u64)size;
      }
      free(bytes);
      fputc('\n', o);
    } else if (!strcmp(f[0], "P") && nf >= 2) {
      /* P PC:HEX,PC:HEX,...: prefetch the decoder's checks for these instructions (fm_dis_prefetch) */
      if (!dis) dis = fm_dis_new(dislib ? dislib : paths[0], NULL);
      if (!dis) { fputs("ERR\tcannot learn the decoder\n", o); fflush(o); continue; }
      int n = 1;
      for (const char *p = f[1]; *p; p++) n += *p == ',';
      const uint8_t **dv = malloc((size_t)n * sizeof *dv); size_t *lv = malloc((size_t)n * sizeof *lv);
      u64 *pv = malloc((size_t)n * sizeof *pv);
      int k = 0;
      for (char *p = f[1]; *p && k < n;) {
        char *e = strchr(p, ','); if (e) *e = 0;
        char *c = strchr(p, ':');
        if (c) {
          size_t hl = strlen(c + 1) / 2; uint8_t *b = malloc(hl + 1);
          for (size_t j = 0; j < hl; j++) { unsigned x; sscanf(c + 1 + 2 * j, "%2x", &x); b[j] = (uint8_t)x; }
          pv[k] = (u64)strtoull(p, NULL, 10); dv[k] = b; lv[k] = hl; k++;
        }
        if (!e) break;
        p = e + 1;
      }
      fm_dis_prefetch(dis, k, dv, lv, pv);
      for (int j = 0; j < k; j++) free((void *)dv[j]);
      free(dv); free(lv); free(pv);
      fputs("OK\n", o);
    } else if (!strcmp(f[0], "C") && nf >= 2) {
      u64 a[8] = {0}, v = 0; int na = nf - 2 > 8 ? 8 : nf - 2;
      for (int k = 0; k < na; k++) a[k] = (u64)strtoull(f[2 + k], NULL, 10);
      int r;
      if (!strncmp(f[1], "bin:", 4)) r = fm_binop(f[1] + 4, a[0], a[1], &v);
      else if (!strncmp(f[1], "un:", 3)) { v = fm_unop(f[1] + 3, a[0]); r = FM_OK; }
      else r = fm_call(f[1], a, na, &v);
      if (r == FM_OK) fprintf(o, "OK\t%llu\n", (unsigned long long)v);
      else if (r == FM_UNDEF) fputs("UNDEF\n", o);
      else fprintf(o, "ERR\t%s\n", fm_error());
    } else if (f[0][0] == 'M') {
      fm_serve_mach(&st, f, nf, o);
    } else fputs("ERR\tunknown request\n", o);
    fflush(o);
  }
  return 0;
}
