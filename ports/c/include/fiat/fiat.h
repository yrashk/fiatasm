/* fiat/fiat.h – C99 engine port of Fiat (docs/PORTS.md, #139).
 *
 * Layer: port L0 (tokens), L1 (model) and L2 (execution) of SPEC.md sections 1-6, 10.2 and 12.
 * Unlike seed/fiat0.c this library has no global state: every world (the program and each
 * `use` unit) is its own struct, rules, shapes and nodes live in arrays indexed by id, and
 * fatal errors unwind with longjmp, so one process can run many builds.
 * Also L3 (docs/QUERY.md): fp_query answers what a program's rules do.
 * Also L3 (docs/RULEDB.md): fp_rule_db learns a library's encoding forms from probe builds.
 * Also L4 (docs/CODEGEN.md): fp_emit_code writes C that rebuilds a parsed model through fp_build.
 * Also L4 (docs/ENCODERS.md): fp_emit_encoder writes C encoders from a rule database.
 * Also L5 (docs/SIMULATE.md): fp_meanings binds, simulates and exports to SMT-LIB2 a library's meanings.
 * Invariant: output is byte-identical to build/fiat0 (make portcheck).
 */
#ifndef FIAT_FIAT_H
#define FIAT_FIAT_H
#include <stddef.h>
#include <stdint.h>

/* ---- the model (L1) ---- */
enum { FP_NUM, FP_STR, FP_ID, FP_OP, FP_POS, FP_GRP };
typedef struct fp_tok {
  int32_t k;          /* FP_* */
  int32_t sym;        /* FP_ID: symbol id */
  int32_t local;      /* FP_ID: a local name already given its scope */
  int64_t v;          /* FP_NUM, FP_POS: value */
  int64_t n;          /* FP_STR: length; FP_GRP: count */
  const char *op;     /* FP_OP: one of the static operator strings, compared by pointer */
  const void *p;      /* FP_STR: bytes; FP_GRP: const fp_tok * */
} fp_tok;
typedef struct { const fp_tok *t; int64_t n; } fp_span;
typedef struct { const char *file; int64_t line; } fp_where;

typedef struct { int lit; fp_tok t; int32_t cap, cls; } fp_pat;            /* cls -1: none */
/* Annotations (SPEC 13) on a rule header, arm or shape: token lists from `@`, in source order; never run. */
typedef struct { const fp_span *v; int64_t n; } fp_notes;
typedef struct { fp_span guard; const int32_t *body; int64_t nbody; fp_notes notes; } fp_arm;
typedef struct { fp_pat *pat; int np; fp_arm *arm; int na; int32_t older; int over; fp_where w;
                 int32_t means; fp_notes notes; } fp_rule;                                  /* means: attached meaning (SPEC 15), -1: none; never run */
typedef struct { int32_t has; fp_pat *pat; int np; } fp_not;               /* has -1: a pattern */
typedef struct { int32_t many; int64_t lo, hi; fp_not *nots; int nn; fp_pat *pat; int np; } fp_sline;  /* hi < 0: block */
typedef struct { fp_sline *l; int nl; fp_span guard; const int32_t *body; int64_t nbody; int32_t older; fp_where w;
                 fp_notes notes; } fp_shape;
enum { FP_STMT, FP_IF, FP_RULE, FP_SHAPE };
typedef struct { int k; int32_t id; fp_span t; const int32_t *a, *b; int64_t na, nb; fp_where w; } fp_node;

/* ---- building (L2) ---- */
/* Reads a whole file. Returns a malloc'd buffer and its length in *n, or NULL. */
typedef uint8_t *(*fp_read_fn)(void *user, const char *path, int64_t *n);

typedef struct {
  int ok;                 /* 1: data holds the image */
  uint8_t *data; int64_t size;
  char *diag;             /* fiat0's stderr text without the leading "fiat: " */
} fp_result;

/* Assemble path with extra arguments and overlay files. read NULL reads the file system. */
fp_result fp_assemble(const char *path, int nargs, char **args, int nover, char **overs, fp_read_fn read, void *user);
/* The canonical model (docs/MODEL.md) of path and its overlays, loaded and parsed but not run:
 * on success data holds the text, the same bytes in every port. Rule and shape identity is
 * HEAD@HASH, the first 8 hex digits of SHA-256 over the canonical lines (SPEC 11). */
fp_result fp_dump_model(const char *path, int nover, char **overs, fp_read_fn read, void *user);
void fp_result_free(fp_result *r);
/* The answer to L3 query q (docs/QUERY.md: encode TEXT, line FILE:LINE, rules HEAD, class NAME,
 * show ID) about path, run with args and overlays: on success data holds the canonical text. */
fp_result fp_query(const char *path, const char *q, int nargs, char **args, int nover, char **overs, fp_read_fn read, void *user);

/* The rule database (docs/RULEDB.md) of the library at path, read from the file system: on success
 * data holds the text, the same bytes in every port and for every jobs (probe threads, at least 1). */
fp_result fp_rule_db(const char *path, int jobs);

/* A C99 encoder (docs/ENCODERS.md) generated from rule database text[0..n): on success data holds the
 * source, which depends only on the text and source (the name in its header comment). */
fp_result fp_emit_encoder(const char *text, int64_t n, const char *source);

/* ---- programs: parse, link, run (as ports/python/fiat/engine.py) ---- */
typedef struct fp_program fp_program;
/* Load and parse path and its overlays (source `with` files first) without running it, then link
 * the overlays, as parse_program. NULL on error, with the diagnostics in *diag (free it). */
fp_program *fp_parse(const char *path, int nover, char **overs, fp_read_fn read, void *user, char **diag);
/* Parse Fiat source src[0..len) under virtual filename name and append its top-level nodes
 * to p (from fp_parse or fp_build). Returns 1 on success, 0 on error with *diag set (free it). */
int fp_append_source(fp_program *p, const char *name, const char *src, int64_t len, char **diag);
/* The canonical model of a parsed or built program (docs/MODEL.md). */
fp_result fp_render(fp_program *p);
/* Link overlays if not yet linked, settle and give the image, as fiat0 IN OUT ARG... would.
 * Settling changes the program: run it once. */
fp_result fp_run(fp_program *p, int nargs, char **args);
void fp_program_free(fp_program *p);

/* ---- generated code (docs/CODEGEN.md) ---- */
/* C source that builds p's model through fp_build, with no lexing or parsing. src names the
 * source in its header comment. The text is pure ASCII and depends only on the model. */
fp_result fp_emit_code(fp_program *p, const char *src);
/* A generated model: code is a stream of int64 walked by fp_build, pool the bytes of symbol
 * names, strings and unit images, addressed by offset and length (format: src/build.c). */
#define FP_GEN_VERSION 2   /* 2: annotations */
typedef struct { const int64_t *code; int64_t ncode; const char *pool; int64_t npool; } fp_gen;
/* The program g describes, unlinked, as fp_parse's before linking. NULL and *diag if g is malformed. */
fp_program *fp_build(const fp_gen *g, fp_read_fn read, void *user, char **diag);

/* ---- meanings (L5, docs/SIMULATE.md) ---- */
/* fiat-c --meanings LIB[,LIB...] [--smt STATEMENT [PC [SIZE]] [--portable]], given the arguments after
 * --meanings: answers IR, RUN and SMT requests from stdin on stdout, or prints one SMT-LIB2 script.
 * Returns the exit status. */
int fp_meanings(int argc, char **argv);
#endif
