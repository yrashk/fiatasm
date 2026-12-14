/* means.h – instruction meanings in C (SPEC 15, issue #122): reading libraries, finding the meaning of a
 * statement as written, and binding it to a closed IR. A port of the reader in tools/means.py; the IR prints
 * in that module's tuple notation (fm_ir_repr), so the two can be compared line for line.
 *
 * Bound IR (as tools/means.py). Expressions: K constant, REG (file, index, lo, bits, mode), ST scalar, TMP,
 * PC, PCN (pc.next), BIN, UN, CALL, UNDEF. Statements: WREG, WST, WTMP, WPC, STORE, IF, TRAP.
 * Memory is an arena per library: nothing is freed before the process ends, except a binding passed to
 * fm_body_free. */
#ifndef FM_MEANS_H
#define FM_MEANS_H
#include "fm.h"

/* ---- tokens (SPEC 2) */
typedef struct { char k; u64 n; const char *s; } fm_tok;   /* k: 'n' number, 'w' word, 's' string, 'o' op */

/* ---- expressions: parsed (V, FILE) and bound (the rest) share one node type */
enum { X_K, X_V, X_UN, X_BIN, X_CALL, X_FILE, X_REG, X_ST, X_TMP, X_PC, X_PCN, X_UNDEF };
typedef struct fm_x fm_x;
struct fm_x {
  int k;
  u64 v;                 /* K value; REG index */
  const char *s;         /* op, function, name, file */
  const char *mode;      /* REG: zext | sext | merge */
  int lo, bits;          /* REG */
  fm_x *a, *b;           /* UN, BIN, FILE index */
  fm_x **args; int nargs;
};

enum { S_TRAP, S_STORE, S_SET, S_SETF, S_IF, S_WREG, S_WST, S_WTMP, S_WPC };
typedef struct fm_s fm_s;
typedef struct { fm_s **v; int n; } fm_body;
struct fm_s {
  int k;
  const char *s;         /* TRAP why; SET/WST/WTMP name; SETF/WREG file */
  const char *mode;      /* WREG */
  u64 i; int lo, bits;   /* WREG */
  fm_x *a, *b, *c;       /* STORE n, address, value; SET value; SETF index, value; IF cond; W* value */
  fm_body th, el;        /* IF */
};

/* ---- patterns: ('lit', tok) or ('cap', name, class or NULL) */
typedef struct { int cap; fm_tok lit; const char *name, *cls; } fm_item;
typedef struct { fm_item *v; int n; } fm_pat;

typedef struct fm_rule fm_rule;
typedef struct fm_meaning {
  fm_pat pat; fm_body body; const char *where; fm_rule *rule;
} fm_meaning;
struct fm_rule {
  fm_tok *toks; int ntoks; const char *where, *file, *head;
  fm_pat pat; fm_meaning *meaning;
  int cost;  /* -1 = undetermined (absent @cost), >= 0 = declared @cost N (latency) */
  int uops;  /* -1 = undetermined (absent @cost), > 0 = declared uops=U (default 1) */
};

typedef struct { const char *name, *cls; u64 v; } fm_reg;
typedef struct { const char *name; int count, zero; } fm_file;            /* zero: -1 none */
typedef struct { const char *name; int bits; } fm_scalar;
typedef struct { const char *cls, *file, *mode; int lo, bits; } fm_slice;

typedef struct fm_lib fm_lib;
fm_lib *fm_lib_new(const char *const *paths, int npaths, const char *const *names_from, int nnames);

/* accessors (definition order, as the Python dicts iterate) */
int fm_lib_nfiles(fm_lib *); const fm_file *fm_lib_file(fm_lib *, int);
int fm_lib_nscalars(fm_lib *); const fm_scalar *fm_lib_scalar(fm_lib *, int);
int fm_lib_nslices(fm_lib *); const fm_slice *fm_lib_slice(fm_lib *, int);
int fm_lib_nregs(fm_lib *); const fm_reg *fm_lib_reg(fm_lib *, int);
int fm_lib_nlets(fm_lib *); const char *fm_lib_let(fm_lib *, int, u64 *value);
int fm_lib_nrules(fm_lib *); fm_rule *fm_lib_rule(fm_lib *, int);
int fm_lib_nstandalone(fm_lib *); fm_meaning *fm_lib_standalone(fm_lib *, int);
const fm_file *fm_lib_find_file(fm_lib *, const char *name);
int fm_lib_scalar_bits(fm_lib *, const char *name);                      /* -1: none */
int fm_lib_file_index(fm_lib *, const char *name);                       /* -1: none */
int fm_lib_scalar_index(fm_lib *, const char *name);                     /* -1: none */
const char *fm_intern(fm_lib *, const char *s);
int fm_rule_helper(const fm_rule *);

/* Captures of a match: name -> token range of the statement. */
typedef struct { const char *name; int lo, hi; } fm_cap;
typedef struct { fm_tok *t; int nt; fm_cap caps[32]; int ncaps; } fm_found;

/* The meaning of a statement as written (SPEC 5: later rules outrank earlier). portable: see tools/means.py. */
fm_meaning *fm_find(fm_lib *, const char *stmt, int portable, fm_found *out);
/* Labels for bind: name -> value ('$' is the address). */
typedef struct { const char *name; u64 v; } fm_label;
/* Bind: NULL on error (message in fm_error()). */
fm_body *fm_bind(fm_lib *, fm_meaning *, fm_found *, const fm_label *labels, int nlabels);
/* Parse a meaning body (one or more SPEC 15 statements, newline-separated) and bind against L. */
fm_body *fm_parse_and_bind(fm_lib *, const char *text, const fm_label *labels, int nlabels);
void fm_body_free(fm_body *);   /* frees one fm_bind result whole (NULL is fine); nothing else may be passed */
const char *fm_error(void);

/* Python tuple notation of a bound IR, as repr(list) in tools/means.py. Returns a malloc'd string. */
char *fm_ir_repr(const fm_body *);
char *fm_toks_text(const fm_tok *t, int n);      /* means.text(): tokens joined by spaces (malloc'd) */

/* ---- concrete operations (Concrete.unop/binop/call); FM_UNDEF where Python gives None */
u64 fm_unop(const char *op, u64 a);
int fm_binop(const char *op, u64 a, u64 b, u64 *out);
int fm_call(const char *f, const u64 *a, int n, u64 *out);    /* FM_ERR: unknown function or bad width */
#endif
