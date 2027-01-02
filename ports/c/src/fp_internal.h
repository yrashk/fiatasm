/* fp_internal.h – the one internal header of the C port; the public API is include/fiat/fiat.h.
 *
 * Layer: SPEC.md 1-6, 10.2, 12 and 15 (port levels L0-L2), the canonical model (L1, docs/MODEL.md),
 * queries (L3, docs/QUERY.md) and generated code (L4, docs/CODEGEN.md). Modules, in pipeline order:
 *   mem.c      arenas, growable vectors and byte buffers
 *   world.c    operators, keywords, symbols, worlds, diagnostics, token comparison
 *   lex.c      one source line to tokens (L0)
 *   load.c     files to lines: include, use, annotations, meanings, state and slice
 *   parse.c    lines to nodes, rules and shapes (L1)
 *   eval.c     names, decrees, ghosts and expressions
 *   match.c    patterns, captures and instantiation
 *   shape.c    shape windows: fit, gaps, blocks, exclusions
 *   exec.c     statements, rule application and settling (L2)
 *   unit.c     `use` units, each built in its own world (SPEC 10.2)
 *   sha256.c, model.c   rule identity and the canonical model dump
 *   query.c    L3 queries (docs/QUERY.md): the expansion tree a traced run records, and the answers
 *   ruledb.c   the rule database (docs/RULEDB.md): forms learned from probe builds of a library
 *   program.c  the public entry points: parse, link, run, render
 *   build.c, codegen.c  generated code: the stream's reader (fp_build) and writer (fp_emit_code)
 *   encoder.c  generated encoders (docs/ENCODERS.md): rule database text to C99 (fp_emit_encoder)
 *   means.c, ieee.c, simulate.c, smt.c   L5 meanings (docs/SIMULATE.md): their own flat reader, the
 *              bound IR, exact IEEE 754, the interpreter and request loop, and the SMT-LIB2 export
 *
 * Where seed/fiat0.c's functions live now:
 *   lex -> lex.c lex            load -> load.c load          parse -> parse.c parse, parse_rule, parse_shape
 *   match, inst -> match.c      fit, window -> shape.c (line_ -> item_line)
 *   apply, exec, settle -> exec.c (run -> run_items, seq -> run_body, sub -> rule_path)
 *   load_unit -> unit.c         eval, expr, atom -> eval.c   die, err -> world.c die, diag
 *
 * Invariants:
 * - No global mutable state: a build hangs off one Ctx, which owns its Worlds (the program, then
 *   one per `use` unit). Fatal errors longjmp to Ctx.jump, set by the entry point (program.c, build.c).
 * - Output never depends on addresses, hash order or symbol order (AGENTS rule 5).
 * - Keyword symbols have fixed ids (enum Keyword): every world interns them first, in that order.
 * - Operators are the static strings in fp_ops, compared by pointer (fp_tok.op).
 * Memory: each World owns two arenas. `perm` lives as long as the world (source bytes, tokens,
 * names, patterns, node id lists, unit images); `scratch` is reset at each top-level cell (captures,
 * items, instantiated lines, rule paths). Growable tables (VEC) are malloc'd and freed in world_free.
 * Pointers into a VEC are invalidated by the next push. */
#ifndef FP_INTERNAL_H
#define FP_INTERNAL_H
#include "fiat/fiat.h"
#include <setjmp.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef int64_t i64;
typedef uint64_t u64;

#ifdef __GNUC__
#define FP_NORETURN __attribute__((noreturn))
#define FP_PRINTF(f, a) __attribute__((format(printf, f, a)))
#else
#define FP_NORETURN
#define FP_PRINTF(f, a)
#endif

/* ---------------------------------------------------------------- mem.c */
/* Exits the process on exhaustion, as fiat0 does. */
void *xrealloc(void *p, size_t n);
char *xstrdup(const char *s);

typedef struct Chunk { struct Chunk *next; size_t cap, used; } Chunk;
typedef struct { Chunk *head; } Arena;           /* bump allocator; memory is zeroed */
#define CHUNK_HEAD ((sizeof(Chunk) + 15) & ~(size_t)15)
void *arena_more(Arena *a, size_t n);           /* push a chunk with room for n bytes; returns it */
static inline void *grab(Arena *a, size_t n) {
  n = (n + 15) & ~(size_t)15;
  Chunk *k = a->head;
  if (!k || k->cap - k->used < n) k = arena_more(a, n);
  void *r = (char *)k + CHUNK_HEAD + k->used;
  k->used += n;
  return memset(r, 0, n);
}
void arena_reset(Arena *a);                      /* free all but the newest chunk and empty it */
void arena_free(Arena *a);

/* A growable array: VEC(T) x; VEC_PUSH(x) yields a pointer to a new, zeroed element. */
#define VEC(T) struct { T *v; i64 n, cap; }
#define VEC_RESERVE(x) \
  ((x).n == (x).cap ? (void)((x).v = xrealloc((x).v, sizeof *(x).v * (size_t)((x).cap = (x).cap * 2 + 16))) : (void)0)
#define VEC_PUSH(x) (VEC_RESERVE(x), memset(&(x).v[(x).n], 0, sizeof *(x).v), &(x).v[(x).n++])
typedef VEC(int32_t) Ids;                        /* node ids, in order */

/* Bytes, always NUL-terminated past n. */
typedef struct { char *d; size_t n, cap; } Buf;
void buf_reserve(Buf *b, size_t extra);
static inline void buf_put(Buf *b, const void *d, size_t n) {
  if (b->n + n + 1 > b->cap) buf_reserve(b, n);
  memcpy(b->d + b->n, d, n);
  b->n += n;
  b->d[b->n] = 0;
}
static inline void buf_puts(Buf *b, const char *s) { buf_put(b, s, strlen(s)); }
/* Formats up to 1023 bytes, truncating longer text as fiat0's say() does. */
void buf_printf(Buf *b, const char *f, ...) FP_PRINTF(2, 3);
void buf_vprintf(Buf *b, const char *f, va_list a);

/* ---------------------------------------------------------------- world.c: operators */
enum Op {
  OP_ARROW, OP_SHL, OP_SHR, OP_EQEQ, OP_NE, OP_LE, OP_GE, OP_MINUS, OP_PLUS, OP_STAR, OP_SLASH, OP_PERCENT,
  OP_AMP, OP_BAR, OP_CARET, OP_TILDE, OP_BANG, OP_LT, OP_GT, OP_EQ, OP_LP, OP_RP, OP_LB, OP_RB, OP_COMMA,
  OP_COLON, OP_DOLLAR, OP_AT, OP_HASH, OP_LBRACE, OP_RBRACE, OP_QUESTION, OP_NUL, OP_COUNT
};
/* The operator strings; the index is the op number generated code uses (codegen.c, build.c). */
extern const char *const fp_ops[OP_COUNT];
const char *op_lookup(const char *s, size_t n);  /* the static string for s[0..n), or NULL */
int op_index(const char *op);

/* ---------------------------------------------------------------- world.c: keywords */
/* Interned first by world_new, in this order, so their ids are the same in every world. */
enum Keyword {
  KW_END, KW_ELSE, KW_IF, KW_RULE, KW_LET, KW_EMIT, KW_FILL, KW_ORG, KW_ASSERT, KW_GHOST, KW_NEXT, KW_INCLUDE,
  KW_WITH, KW_USE, KW_AS, KW_BYTES, KW_KNOWN, KW_HAS, KW_LAST, KW_FITS, KW_LEN, KW_FILE, KW_ARG, KW_MEANS,
  KW_STATE, KW_SLICE,
  SYM_TOP_SCOPE,                                 /* "": the scope before the first top-level label */
  KW_BYTEAT,
  NKEYWORDS
};

/* ---------------------------------------------------------------- values */
typedef enum { V_UNKNOWN, V_INT, V_BYTES } ValState;
/* An integer, a byte string (v is its length) or unknown. addr counts positions folded in (0 or 1:
 * a label or $ is an address, and address - address is a number). cls is the class of a name
 * declared `let NAME : CLASS`, -1 none. */
typedef struct { ValState st; i64 addr, v; const uint8_t *b; int32_t cls; } Val;
#define UNKNOWN_VAL ((Val){V_UNKNOWN, 0, 0, NULL, -1})
static inline Val int_val(i64 v, i64 addr) { Val r = {V_INT, addr, v, NULL, -1}; return r; }
static inline Val bytes_val(const uint8_t *b, i64 n) { Val r = {V_BYTES, 0, n, b, -1}; return r; }

/* ---------------------------------------------------------------- symbols and ghosts */
typedef struct {
  const char *name; int len; u64 hash;
  Val val, old; i64 round;                       /* the decree of `round`, and the previous round's */
  int32_t rules, over; i64 rules_round;          /* newest rule and overlay rule for this head (rule ids) */
  bool ghost; Val gval, glast; i64 ground, gflow;   /* a ghost register: value, as of round and flow */
  bool captured;                                 /* while parsing: a capture name in scope */
  i64 floor;                                     /* ratchet: the lowest arm index this rule path may take */
  const uint8_t *unit_bytes; i64 unit_len; bool has_unit;   /* `use ... as NAME`: the unit's image */
  bool file_loaded; uint8_t *file; i64 file_len;            /* file(NAME) contents, NULL: unreadable */
} Sym;
typedef struct { int32_t sym; i64 index; Val v, last; i64 round; } GhostCell;   /* ghost NAME[index] */

/* ---------------------------------------------------------------- captures, scopes and items */
typedef struct Cap Cap;
typedef struct Item Item;
struct Cap {                                     /* a binding, newest first; lives in scratch */
  int32_t name; fp_span toks;                    /* a token capture */
  const Item *items; i64 nitems; bool is_run;    /* or a captured run of statements (gaps, blocks) */
  const Cap *next;
};
typedef struct { const Cap *caps; bool has_pos; i64 pos; const char *path; } Scope;   /* pos: $; path: local names */
struct Item {                                    /* a node waiting to run, with its scope */
  int32_t node; Scope scope;
  fp_span line; u64 line_gen;                    /* its instantiated line, cached for window line_gen */
};

/* ---------------------------------------------------------------- the context and worlds */
typedef enum { JUMP_FATAL = 1, JUMP_DIAGNOSTICS = 2 } JumpKind;   /* longjmp values; fatal text in Ctx.fatal */
typedef struct World World;
typedef struct Trace Trace;                      /* query.c: the expansion tree being recorded */
typedef struct {
  char **args; int nargs;                        /* arg(N), borrowed from fp_run's caller */
  VEC(char *) src_overlays;                      /* `with "path"` files, owned */
  bool loading_overlay;
  fp_read_fn read; void *user;
  jmp_buf jump; Buf fatal;
  VEC(World *) worlds;                           /* owned: the program first, then units */
} Ctx;

/* means: meaning of a rule header, -1 none; notes: the annotations stacked above the line */
typedef struct { fp_span toks; fp_where at; int32_t means; fp_notes notes; } SrcLine;
/* A meaning (SPEC 15): what a statement does, for tools; never run. pat NULL when attached to a rule. */
typedef struct { fp_pat *pat; int np; VEC(fp_span) lines; fp_where at; } Meaning;
/* kind KW_STATE / KW_SLICE: a declaration of toks; KW_MEANS: the meaning with index `meaning`. */
typedef struct { int32_t kind, meaning; fp_span toks; fp_where at; } Extra;

enum { MAX_DEPTH = 256, MAX_INCLUDE_DEPTH = 64, MAX_QUIET_ROUNDS = 64, MAX_GAP = 1 << 24, MAX_FILL = 1 << 26 };

struct World {
  Ctx *ctx;
  Arena perm, scratch;                           /* see the header comment */
  VEC(Sym) syms; int32_t *slots; u64 nslots;     /* symbols, and their open-addressing hash index */
  VEC(GhostCell) cells; i64 *cell_slots; u64 ncell_slots;
  VEC(SrcLine) lines;                            /* loaded, not yet parsed */
  VEC(fp_span) pending;                          /* load.c: annotations waiting for the line they describe */
  VEC(fp_node) nodes; VEC(fp_rule) rules; VEC(fp_shape) shapes;
  VEC(Meaning) meanings; VEC(Extra) extras;      /* extras: state, slice, unattached meanings in load order */
  /* settling (SPEC 3) */
  Buf out, errs; fp_where at;
  i64 round, ndecreed, last_ndecreed, flow, pos, org; bool changed, moved, has_org;
  int32_t shapes_head, overshapes, scope, under; /* shape chains; current label; rule an arm runs under */
  i64 cell, count; const char *dyn;              /* top-level cell; rule-path counter and path */
  u64 line_gen, line_gens;                       /* per-window line cache generation, 0 outside a window */
  Trace *trace;                                  /* an L3 query's recorder (query.c), NULL in a normal build */
};

/* ---------------------------------------------------------------- world.c */
World *world_new(Ctx *c);
void world_free(World *w);
int32_t intern(World *w, const char *s, int n);
int32_t sym_find(const World *w, const char *s, int n);   /* -1 if absent; never inserts */
static inline Sym *sym(World *w, int32_t s) { return &w->syms.v[s]; }
/* NAME...: a run name (gaps, blocks) */
static inline bool is_run_name(const World *w, int32_t s) {
  const Sym *y = &w->syms.v[s];
  return y->len > 3 && !memcmp(y->name + y->len - 3, "...", 3);
}
void die(World *w, fp_where at, const char *f, ...) FP_NORETURN FP_PRINTF(3, 4);   /* fatal */
void diag(World *w, const char *f, ...) FP_PRINTF(2, 3);                          /* a diagnostic at w->at */

static inline bool isid(const fp_tok *t, int32_t s) { return t->k == FP_ID && t->sym == s; }
static inline bool isop(const fp_tok *t, enum Op o) { return t->k == FP_OP && t->op == fp_ops[o]; }
static inline fp_span cut(fp_span t, i64 a, i64 b) { fp_span r = {t.t + a, b > a ? b - a : 0}; return r; }
i64 find_op(fp_span t, enum Op o);              /* index of the first o, -1 if none */
/* Token lists equal; an operator equal to `exclude` never matches. */
bool same_toks(const fp_tok *a, i64 n, const fp_tok *b, i64 m, const char *exclude);
static inline bool same_tok(const fp_tok *a, const fp_tok *b) { return same_toks(a, 1, b, 1, NULL); }

/* ---------------------------------------------------------------- lex.c, load.c, parse.c */
fp_span lex(World *w, const uint8_t *s, const uint8_t *e, fp_where at);
void load(World *w, const char *path, int depth);
char *resolve(World *w, const char *base, const uint8_t *rel, i64 n);
void add_line(World *w, fp_span t, fp_where at);
fp_pat *pattern(World *w, fp_span t, int *np, fp_where at);
i64 parse(World *w, Ids *out, i64 p, bool inner);
fp_node node_new(int kind, fp_span t, fp_where at);
const int32_t *keep_ids(World *w, Ids *v);      /* move v into perm; frees v */
Meaning *meaning_new(World *w, fp_where at, int32_t *index);

/* ---------------------------------------------------------------- eval.c */
void decree(World *w, int32_t s, i64 v, i64 addr, int32_t cls);
GhostCell *ghost_cell(World *w, int32_t s, i64 index);
static inline Val ghost_reg(World *w, int32_t s) {
  const Sym *y = sym(w, s);
  return y->ground == w->round && y->gflow == w->flow ? y->gval : UNKNOWN_VAL;
}
static inline Val ghost_mem(World *w, int32_t s, i64 index) {
  const GhostCell *g = ghost_cell(w, s, index);
  return g->round == w->round ? g->v : UNKNOWN_VAL;
}
/* What a name holds this round: a ghost's register, or a decree of this or the last round. */
static inline Val value_of(World *w, int32_t s) {
  const Sym *y = sym(w, s);
  return y->ghost ? ghost_reg(w, s) : y->round && y->round >= w->round - 1 ? y->val : UNKNOWN_VAL;
}
static inline bool same_val(Val a, Val b) {
  return a.st == b.st && a.addr == b.addr && a.v == b.v && a.cls == b.cls &&
         (a.st != V_BYTES || a.b == b.b || !memcmp(a.b, b.b, (size_t)a.v));
}
Val eval(World *w, fp_span t);
fp_span next_item(fp_span t, i64 *i);           /* one comma-separated item; *i moves past it */

/* ---------------------------------------------------------------- match.c */
static inline const Cap *lookup(const Cap *c, int32_t s) {
  for (; c; c = c->next) if (c->name == s) return c;
  return NULL;
}
const Cap *bind(World *w, const Cap *c, int32_t s, fp_span t);
const Cap *bind_run(World *w, const Cap *c, int32_t s, const Item *items, i64 n);
bool match(World *w, const fp_pat *p, int np, const fp_tok *t, i64 nt, const Cap **caps);
fp_span inst(World *w, fp_span t, const Scope *sc);

/* ---------------------------------------------------------------- shape.c, exec.c, unit.c */
typedef struct { int32_t shape; const Cap *caps; i64 used; } Fit;   /* a fitted window */
bool window(World *w, const Item *it, i64 n, Fit *fit);
fp_span item_line(World *w, const Item *i);
void apply_shape(World *w, const Fit *fit, int depth);
void exec(World *w, int32_t node, const Scope *sc, int depth);
void settle(World *w, const int32_t *top, i64 ntop, int32_t lastover);
/* Rule chains per head, as apply walks them: overlay rules first (linked once), then this round's
 * program rules, newest first. -1: none. */
static inline int32_t first_rule(World *w, int32_t head) {
  const Sym *y = sym(w, head);
  return y->over >= 0 ? y->over : y->rules_round == w->round ? y->rules : -1;
}
static inline int32_t rule_below(World *w, int32_t r, int32_t head) {
  const fp_rule *x = &w->rules.v[r];
  return x->older >= 0 ? x->older : x->over && sym(w, head)->rules_round == w->round ? sym(w, head)->rules : -1;
}
void load_unit(World *w, const char *path, int32_t prefix, int depth, fp_where at);
int32_t link_overlays(World *w, const Ids *over);   /* program.c: overlay rules and shapes above the world's */

/* ---------------------------------------------------------------- sha256.c, model.c */
void sha256_hex8(const void *d, size_t n, char out[9]);   /* the first 8 hex digits of SHA-256 */
void dump_model(World *w, Buf *b, const Ids *top, const Ids *over);
void model_toks(Buf *b, World *w, const fp_tok *t, i64 n);   /* tokens as the model prints them */
void model_where(Buf *b, fp_where at);                         /* FILE:LINE */
void model_quote(Buf *b, const uint8_t *s, i64 n);             /* a string token */
void model_pattern(Buf *b, World *w, const fp_pat *p, int np); /* a pattern as the model prints it */
void model_notes(Buf *b, World *w, fp_notes notes, int arm, int depth);   /* note [arm K] @WORD lines */
void model_node(Buf *b, World *w, int32_t node, int depth);   /* one node's model, depth levels in */
void model_id(Buf *b, World *w, int kind, int32_t id);        /* HEAD@ID of rule or shape id (kind FP_RULE, FP_SHAPE) */

/* ---------------------------------------------------------------- query.c: the recorder's hooks */
/* Called only while w->trace is set: a statement as instantiated (pop after it ran), a shape
 * window (pop after its body), and the rule and arm index (from 0) that took the open statement. */
void trace_stmt(World *w, fp_span t);
void trace_shape(World *w, const Fit *fit);
void trace_pop(World *w);
void trace_rule(World *w, int32_t rule, int arm);
/* For ruledb.c: run p (unrun) traced; false when it has diagnostics or no root frame at file:line.
 * Else the bytes that root wrote are appended to bytes and its frames, in preorder, to steps: a
 * shape window (rule -1) or a statement a rule took (shape -1); other statements are skipped. */
typedef struct { int32_t shape, rule; int arm; } TraceStep;
typedef VEC(TraceStep) TraceSteps;
bool trace_root(fp_program *p, const char *file, i64 line, Buf *bytes, TraceSteps *steps);

/* ---------------------------------------------------------------- program.c */
struct fp_program {
  Ctx *ctx; World *w;                            /* owned */
  Ids top, over;                                 /* top-level and overlay nodes */
  bool linked; int32_t lastover;                 /* oldest overlay shape, -1 none */
};
fp_program *program_new(fp_read_fn read, void *user);
uint8_t *read_file(void *user, const char *path, int64_t *n);   /* the file device: fp_read_fn over stdio */
char *fatal_text(Ctx *c, JumpKind how);          /* malloc'd diagnostics for a longjmp of kind how */

/* ---------------------------------------------------------------- L5 meanings (docs/SIMULATE.md)
 * A mirror of ports/python/fiat/{meanings,ieee754,simulate,smt}.py, function for function. Values are
 * u64, wrapping. Errors (Python's MeansError) longjmp to MnLib.jb with the message in MnLib.err;
 * the concrete operations instead return a status: 0 a value, 1 undefined (Python's None), -1 an
 * error whose message is in *err. Everything a request builds lives in MnLib.tmp, reset per request. */
typedef struct { char k; u64 n; const char *s; } MTok;          /* 'n' number, 'w' word, 's' string, 'o' op */
typedef struct MX MX;
/* Expressions, k: 'k' constant n, 'v' name s, 'f' file s[a], 'u' unary s a, 'b' binary s a b, 'c' call s
 * args, 'r' register (file s, index n, lo, bits, mode), 's' scalar s, 't' temporary s, 'p' pc,
 * 'n' pc.next, 'x' undefined. */
struct MX { char k; const char *s; u64 n; i64 lo, bits; const char *mode; MX *a, *b, **args; int na; };
typedef struct MS MS;
typedef struct { MS **v; int n; } MBody;
/* Statements, k: 'T' trap s, 'S' store e e2 e3, 's' set s = e, 'F' setf s[e] = e2, 'I' if e th el,
 * 'R' wreg (file s, idx, lo, bits, mode) = e, 'W' wst s = e, 'M' wtmp s = e, 'P' wpc e. */
struct MS { char k; const char *s; u64 idx; i64 lo, bits; const char *mode; MX *e, *e2, *e3; MBody th, el; };
typedef struct { const char **k; u64 *v; u64 cap, n; } MMap;  /* string -> u64, open addressing */
bool mmap_get(const MMap *m, const char *k, u64 *v);
void mmap_put(MMap *m, const char *k, u64 v);
void mmap_free(MMap *m);
typedef struct { const char *name; u64 n; bool has_zero; u64 zero; } MFile;
typedef struct { const char *name; u64 bits; } MScalar;
typedef struct { const char *cls; u64 v; } MReg;
typedef struct { const char *file; i64 lo, bits; const char *mode; } MSlice;
typedef struct { bool lit; MTok t; const char *name, *cls; } MPat;   /* a literal, or a capture (cls NULL: plain) */
typedef struct { MPat *pat; int np; MBody body; const char *where; } MMeaning;
typedef struct { const char *where, *file, *head; MPat *pat; int np; MMeaning *meaning; } MRule;
typedef VEC(int) MInts;
typedef struct MnLib {
  Arena perm, tmp;                               /* the library; one request */
  VEC(MReg) regs; MMap regi;                     /* register names, definition order; name -> index */
  MMap lets;                                     /* constants */
  VEC(MFile) files; MMap filei;                  /* state files, declaration order */
  VEC(MScalar) scalars; MMap scali;
  VEC(MSlice) slices; MMap slicei;               /* by register class */
  VEC(MRule) rules; VEC(MMeaning *) stand;       /* rules; standalone meanings */
  VEC(MInts) heads; MMap byhead, standhead;      /* head -> index into heads: rules, standalone meanings */
  MMap seen;                                     /* normalized paths read */
  jmp_buf *jb; Buf err;
} MnLib;
typedef struct { const char *name; int lo, hi; } MCap;
typedef struct { MTok *t; int n; MCap *caps; int ncaps; } MFound;

void mn_fail(MnLib *L, const char *f, ...) FP_NORETURN FP_PRINTF(2, 3);
void mn_printf(Buf *b, const char *f, ...) FP_PRINTF(2, 3);   /* buf_printf without truncation */
bool mn_load(MnLib *L, const char *paths);       /* comma-separated; false: L->err holds the message */
void mn_free(MnLib *L);
MMeaning *mn_find(MnLib *L, const char *stmt, bool portable, MFound *f);   /* NULL: no meaning */
MBody mn_bind(MnLib *L, MMeaning *m, MFound *f, u64 pc);                   /* labels: $ = pc */
void mn_ir(Buf *b, MBody body);                  /* the IR in Python notation (fm_ir_repr) */
u64 mn_unop(const char *o, u64 a);
int mn_binop(const char *o, u64 a, u64 b, u64 *r, Buf *err);
int mn_call(const char *f, const u64 *a, int n, u64 *r, Buf *err);
int mn_ieee_arity(const char *f);                /* -1: not an IEEE 754 builtin */
int mn_ieee_call(const char *f, bool exc, const u64 *x, int n, u64 *r, Buf *err);
u64 mn_ieee_canon(u64 w);
bool mn_known_file(MnLib *L, const char *f, u64 i);
int mn_file_index(MnLib *L, const char *f);      /* -1: none */
int mn_scalar_index(MnLib *L, const char *n);
/* smt.c: the SMT-LIB2 script of a bound meaning; longjmps to L->jb on an error. */
void mn_smt(MnLib *L, Buf *out, MBody ir, u64 here, u64 size, const char *stmt, const char *where);
#endif
