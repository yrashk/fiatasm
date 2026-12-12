/* mach.c – `fiatm serve` machine requests: run bound meanings for a caller that keeps the machine state and memory
 * itself (tools/mcheck.py: tests compare against emulators, with a fill function for memory never written).
 *
 *   MK id here size IR             compile IR (Python literal notation) for address `here`, statement size `size`
 *   MX id undef R S                run compiled `id` from registers R and scalars S (those it uses; others keep
 *                                  their last values): R: file:index=v,...   S: name=v,...   undef: a value, or stop
 *                                  while it runs, each load asks the caller:  L n address   (answer: the value)
 *                                  and each store tells it:                   S n address value
 *                                  then: OK npc trap|- R' S'  (only what changed, as FILE:i=v,... and name=v,...)
 *                                  or FAULT message
 * The IR's register files and scalars are the served library's. */
#define _POSIX_C_SOURCE 200809L
#include "serve.h"
#include <stdlib.h>
#include <string.h>

/* ---------------------------------------------------------------- the IR literal parser */

typedef struct { const char *p; int bad; } Ps;

static void ws(Ps *P) { while (*P->p == ' ') P->p++; }
static int lit(Ps *P, char c) { ws(P); if (*P->p == c) { P->p++; return 1; } P->bad = 1; return 0; }
static int peek(Ps *P, char c) { ws(P); return *P->p == c; }
static const char *pstr(Ps *P) {
  ws(P);
  char q = *P->p;
  if (q != '\'' && q != '"') { P->bad = 1; return ""; }
  P->p++;
  char buf[512]; size_t n = 0;
  while (*P->p && *P->p != q && n < sizeof buf - 1) {
    if (*P->p == '\\' && P->p[1]) P->p++;
    buf[n++] = *P->p++;
  }
  buf[n] = 0;
  if (*P->p != q) { P->bad = 1; return ""; }
  P->p++;
  return fm_intern(NULL, buf);
}
static u64 pnum(Ps *P) {
  ws(P);
  char *e; u64 v = (u64)strtoull(P->p, &e, 10);
  if (e == P->p) P->bad = 1;
  P->p = e;
  return v;
}

static fm_x *px(Ps *P);
static fm_body pbody(Ps *P);

static fm_x *xmk(int k) { fm_x *x = calloc(1, sizeof *x); x->k = k; return x; }

static fm_x *px(Ps *P) {
  if (!lit(P, '(')) return NULL;
  const char *k = pstr(P);
  fm_x *x = NULL;
  if (!strcmp(k, "k")) { lit(P, ','); x = xmk(X_K); x->v = pnum(P); }
  else if (!strcmp(k, "reg")) {
    x = xmk(X_REG); lit(P, ','); x->s = pstr(P); lit(P, ','); x->v = pnum(P); lit(P, ','); x->lo = (int)pnum(P);
    lit(P, ','); x->bits = (int)pnum(P); lit(P, ','); x->mode = pstr(P);
  } else if (!strcmp(k, "st") || !strcmp(k, "tmp")) { x = xmk(k[0] == 's' ? X_ST : X_TMP); lit(P, ','); x->s = pstr(P); }
  else if (!strcmp(k, "pc") || !strcmp(k, "pcn") || !strcmp(k, "undef")) { x = xmk(k[0] == 'u' ? X_UNDEF : k[2] ? X_PCN : X_PC); lit(P, ','); }
  else if (!strcmp(k, "un")) { x = xmk(X_UN); lit(P, ','); x->s = pstr(P); lit(P, ','); x->a = px(P); }
  else if (!strcmp(k, "bin")) { x = xmk(X_BIN); lit(P, ','); x->s = pstr(P); lit(P, ','); x->a = px(P); lit(P, ','); x->b = px(P); }
  else if (!strcmp(k, "call")) {
    x = xmk(X_CALL); lit(P, ','); x->s = pstr(P); lit(P, ','); lit(P, '[');
    while (!P->bad && !peek(P, ']')) {
      x->args = realloc(x->args, sizeof *x->args * (size_t)(x->nargs + 1));
      x->args[x->nargs++] = px(P);
      if (peek(P, ',')) P->p++;
    }
    lit(P, ']');
  } else P->bad = 1;
  lit(P, ')');
  return P->bad ? NULL : x;
}

static void push(fm_body *b, fm_s *s) { b->v = realloc(b->v, sizeof *b->v * (size_t)(b->n + 1)); b->v[b->n++] = s; }

static fm_s *ps(Ps *P) {
  if (!lit(P, '(')) return NULL;
  const char *k = pstr(P);
  fm_s *s = calloc(1, sizeof *s);
  lit(P, ',');
  if (!strcmp(k, "trap")) { s->k = S_TRAP; s->s = pstr(P); }
  else if (!strcmp(k, "store")) { s->k = S_STORE; s->a = px(P); lit(P, ','); s->b = px(P); lit(P, ','); s->c = px(P); }
  else if (!strcmp(k, "wreg")) {
    s->k = S_WREG; s->s = pstr(P); lit(P, ','); s->i = pnum(P); lit(P, ','); s->lo = (int)pnum(P); lit(P, ',');
    s->bits = (int)pnum(P); lit(P, ','); s->mode = pstr(P); lit(P, ','); s->a = px(P);
  } else if (!strcmp(k, "wst") || !strcmp(k, "wtmp")) { s->k = k[1] == 's' ? S_WST : S_WTMP; s->s = pstr(P); lit(P, ','); s->a = px(P); }
  else if (!strcmp(k, "wpc")) { s->k = S_WPC; s->a = px(P); }
  else if (!strcmp(k, "if")) { s->k = S_IF; s->a = px(P); lit(P, ','); s->th = pbody(P); lit(P, ','); s->el = pbody(P); }
  else P->bad = 1;
  if (peek(P, ',')) P->p++;          /* ('pc',) style trailing comma */
  lit(P, ')');
  return P->bad ? NULL : s;
}

static fm_body pbody(Ps *P) {
  fm_body b = {0};
  if (!lit(P, '[')) return b;
  while (!P->bad && !peek(P, ']')) { fm_s *s = ps(P); if (!s) break; push(&b, s); if (peek(P, ',')) P->p++; }
  lit(P, ']');
  return b;
}

fm_body *fm_ir_parse(const char *s) {
  Ps P = {s, 0};
  fm_body b = pbody(&P);
  ws(&P);
  if (P.bad || *P.p) return NULL;
  fm_body *r = malloc(sizeof *r); *r = b;
  return r;
}

/* ---------------------------------------------------------------- running for the caller */

typedef struct { int id; fm_code *code; } Code;
typedef struct { Code *v; int n, cap; fm_mach *m; FILE *o; } Codes;

static int ld(fm_mach *m, int n, u64 a, u64 *v) {
  Codes *C = m->mem;
  fprintf(C->o, "L\t%d\t%llu\n", n, (unsigned long long)a); fflush(C->o);
  char buf[64];
  if (!fgets(buf, sizeof buf, stdin)) { snprintf(m->fault, sizeof m->fault, "no answer to a load"); return -1; }
  *v = (u64)strtoull(buf, NULL, 10);
  return 0;
}
static int st(fm_mach *m, int n, u64 a, u64 v) {
  Codes *C = m->mem;
  fprintf(C->o, "S\t%d\t%llu\t%llu\n", n, (unsigned long long)a, (unsigned long long)v);
  return 0;
}

static Codes *codes(fm_serve_state *S, FILE *o) {
  Codes *C = S->codes;
  if (!C) {
    C = calloc(1, sizeof *C);
    C->m = fm_mach_new(S->L); C->m->load = ld; C->m->store = st; C->m->mem = C;
    S->codes = C;
  }
  C->o = o;
  return C;
}

void fm_serve_mach(fm_serve_state *S, char **f, int nf, FILE *o) {
  Codes *C = codes(S, o);
  fm_mach *m = C->m;
  fm_lib *L = S->L;
  if (!strcmp(f[0], "MK") && nf >= 5) {
    fm_body *ir = fm_ir_parse(f[4]);
    if (!ir) { fputs("ERR\tbad IR\n", o); return; }
    fm_stmt s = {(u64)strtoull(f[2], NULL, 10), atoi(f[3]), "?", ir};
    fm_code *c = fm_compile(m, &s, 1, 0);
    if (!c) { fprintf(o, "ERR\t%s\n", fm_error()); return; }
    int id = atoi(f[1]);
    for (int i = 0; i < C->n; i++) if (C->v[i].id == id) { C->v[i].code = c; fputs("OK\n", o); return; }
    if (C->n == C->cap) { C->cap = C->cap ? 2 * C->cap : 64; C->v = realloc(C->v, sizeof *C->v * (size_t)C->cap); }
    C->v[C->n].id = id; C->v[C->n].code = c; C->n++;
    fputs("OK\n", o);
    return;
  }
  if (!strcmp(f[0], "MX") && nf >= 5) {
    int id = atoi(f[1]);
    fm_code *c = NULL;
    for (int i = 0; i < C->n; i++) if (C->v[i].id == id) c = C->v[i].code;
    if (!c) { fputs("ERR\tno such code\n", o); return; }
    if (!strcmp(f[2], "stop")) m->undef_stop = 1;
    else { m->undef_stop = 0; m->undef_val = (u64)strtoull(f[2], NULL, 10); }
    int nfiles = fm_lib_nfiles(L), nsc = fm_lib_nscalars(L);
    /* R: file:index=value,... */
    for (char *p = f[3]; *p; ) {
      char *colon = strchr(p, ':'), *eq = colon ? strchr(colon, '=') : NULL;
      if (!eq) break;
      *colon = 0;
      int fi = fm_lib_file_index(L, p);
      char *e; long i = strtol(colon + 1, NULL, 10); u64 v = (u64)strtoull(eq + 1, &e, 10);
      if (fi >= 0 && i >= 0 && i < fm_lib_file(L, fi)->count) m->R[fi][i] = v;
      p = e; if (*p == ',') p++;
    }
    for (char *p = f[4]; *p; ) {
      char *eq = strchr(p, '='); if (!eq) break;
      *eq = 0;
      int si = fm_lib_scalar_index(L, p);
      char *e; u64 v = (u64)strtoull(eq + 1, &e, 10);
      if (si >= 0) m->S[si] = v;
      p = e; if (*p == ',') p++;
    }
    u64 **R0 = malloc(sizeof *R0 * (size_t)(nfiles + 1));
    for (int i = 0; i < nfiles; i++) { int n = fm_lib_file(L, i)->count; R0[i] = malloc(sizeof(u64) * (size_t)(n + 1)); memcpy(R0[i], m->R[i], sizeof(u64) * (size_t)n); }
    u64 *S0 = malloc(sizeof(u64) * (size_t)(nsc + 1)); memcpy(S0, m->S, sizeof(u64) * (size_t)nsc);
    u64 npc; const char *trap; int steps;
    if (fm_exec(m, c, &npc, &trap, &steps)) fprintf(o, "FAULT\t%s\n", m->fault);
    else {
      fprintf(o, "OK\t%llu\t%s\t", (unsigned long long)npc, trap ? trap : "-");
      int first = 1;
      for (int i = 0; i < nfiles; i++) for (int r = 0; r < fm_lib_file(L, i)->count; r++)
        if (m->R[i][r] != R0[i][r]) { fprintf(o, "%s%s:%d=%llu", first ? "" : ",", fm_lib_file(L, i)->name, r, (unsigned long long)m->R[i][r]); first = 0; }
      fputc('\t', o);
      first = 1;
      for (int i = 0; i < nsc; i++)
        if (m->S[i] != S0[i]) { fprintf(o, "%s%s=%llu", first ? "" : ",", fm_lib_scalar(L, i)->name, (unsigned long long)m->S[i]); first = 0; }
      fputc('\n', o);
    }
    for (int i = 0; i < nfiles; i++) free(R0[i]);
    free(R0); free(S0);
    return;
  }
  fputs("ERR\tunknown machine request\n", o);
}
