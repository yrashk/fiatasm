/* fiatport.h – C99 engine port of Fiat (docs/PORTS.md, #139).
 *
 * Layer: port L0 (tokens), L1 (model) and L2 (execution) of SPEC.md sections 1-6, 10.2 and 12.
 * Unlike seed/fiat0.c this library has no global state: every world (the program and each
 * `use` unit) is its own struct, rules, shapes and nodes live in arrays indexed by id, and
 * fatal errors unwind with longjmp, so one process can run many builds.
 * Invariant: output is byte-identical to build/fiat0 (make portcheck).
 */
#ifndef FIATPORT_H
#define FIATPORT_H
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
typedef struct { fp_span guard; const int32_t *body; int64_t nbody; } fp_arm;
typedef struct { fp_pat *pat; int np; fp_arm *arm; int na; int32_t older; int over; fp_where w;
                 int32_t means; } fp_rule;                                  /* means: attached meaning (SPEC 15), -1: none; never run */
typedef struct { int32_t has; fp_pat *pat; int np; } fp_not;               /* has -1: a pattern */
typedef struct { int32_t many; int64_t lo, hi; fp_not *nots; int nn; fp_pat *pat; int np; } fp_sline;  /* hi < 0: block */
typedef struct { fp_sline *l; int nl; fp_span guard; const int32_t *body; int64_t nbody; int32_t older; fp_where w; } fp_shape;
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
#endif
