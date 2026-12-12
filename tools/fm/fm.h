/* fm.h – shared declarations of the meanings toolkit (issue #122): C replacements of tools/means.py,
 * tools/ieee.py, tools/dis.py and tools/sim.py. Tools only: building Fiat never needs these (AGENTS.md 13).
 *
 * Values are 64-bit and wrap (SPEC 15). Functions that can give `undefined` return FM_UNDEF; errors print
 * a message to stderr and return FM_ERR (or NULL). Nothing here depends on time, addresses or hash order. */
#ifndef FM_H
#define FM_H
#include <stddef.h>
#include <stdint.h>

typedef uint64_t u64;
typedef int64_t i64;

enum { FM_OK = 0, FM_UNDEF = 1, FM_ERR = -1 };

/* ---- ieee.c: IEEE 754 binary32/binary64, exact (port of tools/ieee.py) ----
 * name: an operation of ieee.OPS (fadd, fsub, fmul, fdiv, fsqrt, fma, f2i, i2f, f2f, feq, flt, fle, fmin, fmax,
 * fclass, fprop, fisnan, fissnan, frint, fjcvt, fbox, funbox). exc = 0 gives the value, 1 the exception flags
 * (`fexc.NAME`). Flags: NV 16, DZ 8, OF 4, UF 2, NX 1. Rounding modes: 0 RNE, 1 RTZ, 2 RDN, 3 RUP, 4 RMM. */
int fm_ieee_arity(const char *name);                  /* -1: not an operation */
int fm_ieee_call(const char *name, int exc, const u64 *args, int nargs, u64 *out);

/* ---- dis.c: rules run backwards (port of tools/dis.py) ---- */
/* The message fm_error() (means.h) gives for the last FM_ERR. */
void fm_seterr(const char *fmt, ...);

typedef struct fm_dis fm_dis;
fm_dis *fm_dis_new(const char *lib_path, const char *fiat_path);   /* fiat_path NULL: build/fiat beside tools */
/* Decode one statement at data (len bytes available) at address pc. Writes its text (NUL-terminated) and size.
 * plain = 1 also sets *pref: 1 if Fiat would pick these bytes for the text, 0 if not. Returns 1 decoded, 0 not. */
int fm_dis_one(fm_dis *, const uint8_t *data, size_t len, u64 pc, int plain, char *text, size_t cap,
               int *size, int *pref);
/* Check the first-pass candidates of many instructions in few probe builds; decoding them after is memo hits. */
void fm_dis_prefetch(fm_dis *, int n, const uint8_t *const *data, const size_t *len, const u64 *pc);
void fm_dis_free(fm_dis *);
int fm_dis_main(int argc, char **argv);     /* `fiatm dis` (dis_main.c); argv[1] is the library */
#endif
