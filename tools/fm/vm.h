/* vm.h – running bound meanings (SPEC 15, issue #122). A straight run of statements, each a bound meaning with
 * its address and size, compiles to a flat list of operations whose operands point straight at the machine's
 * register and scalar cells, constants and temporaries. Semantics are those of Concrete in tools/means.py:
 * 64-bit wrapping values, `undefined` reads as a fixed value or stops, a trap ends the run.
 *
 * A compiled run is tied to the machine it was compiled for (its cells are that machine's). */
#ifndef FM_VM_H
#define FM_VM_H
#include "means.h"

typedef struct fm_mach fm_mach;
struct fm_mach {
  fm_lib *L;
  u64 **R;               /* R[file index][register] */
  u64 *S;                /* S[scalar index], each kept to its width */
  /* memory: 0 ok, nonzero fault (message in fault[]) */
  int (*load)(fm_mach *, int n, u64 a, u64 *v);
  int (*store)(fm_mach *, int n, u64 a, u64 v);
  void *mem;
  int undef_stop;        /* 1: reading `undefined` stops (fault) */
  u64 undef_val;
  char fault[1024];
};

fm_mach *fm_mach_new(fm_lib *L);          /* registers and scalars zero; no memory */

typedef struct { u64 at; int size; const char *text; fm_body *ir; } fm_stmt;
typedef struct fm_code fm_code;

/* Compile statements run[0..n) (each falls through to the next). dead_flags drops scalar writes a later
 * statement overwrites first (as dead_flags in tools/sim.py). NULL on error (fm_error()). */
fm_code *fm_compile(fm_mach *, const fm_stmt *run, int n, int dead_flags);
/* Run it. Returns 0 and sets *npc (the next pc), *trap (NULL: none) and *steps; -1 on a fault (m->fault). */
int fm_exec(fm_mach *, fm_code *, u64 *npc, const char **trap, int *steps);
void fm_code_free(fm_code *);               /* frees what fm_compile returned (NULL is fine) */
u64 fm_code_end(fm_code *);                 /* the address after the last statement */

/* IR walking helpers */
int fm_body_jumps(const fm_body *);         /* writes pc or traps anywhere */
#endif
