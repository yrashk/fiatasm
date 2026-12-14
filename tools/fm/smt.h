/* smt.h – C99 SMT-LIB2 equivalence checker for bound meanings (issue #150).
 *
 * Symbolically executes a target meaning (`spec`) and a candidate instruction sequence (`cand[0..ncand)`)
 * from the same symbolic initial state, emits QF_ABV SMT-LIB2 with a deterministic resource limit (`rlimit`),
 * and runs a solver (`z3 -smt2 -in`, or `FIATM_SOLVER`) over a pipe.
 *
 * When the solver returns SAT, optional counterexample extraction returns concrete initial register/scalar
 * values that distinguish the candidate from the spec (for CEGIS). */
#ifndef FM_SMT_H
#define FM_SMT_H
#include "means.h"

enum {
  FM_SMT_UNSAT = 0,    /* proven equivalent under the frame condition */
  FM_SMT_SAT = 1,      /* counterexample found */
  FM_SMT_UNKNOWN = 2,  /* solver returned unknown (e.g. rlimit reached) */
  FM_SMT_ERR = -1      /* solver error or unsupported operation */
};

typedef struct {
  int *scratch_file;
  u64 *scratch_idx;
  int nscratch;
  int *clobber_scalar;
  int nclobber;
  int ignore_pc;       /* 1: do not compare final pc (straight-line synthesis) */
  u64 rlimit;          /* deterministic Z3 rlimit (0 -> default 500000) */
} fm_smt_frame;

typedef struct {
  int *reg_file;
  u64 *reg_idx;
  u64 *reg_val;
  int nregs;
  int *scal_idx;
  u64 *scal_val;
  int nscals;
} fm_smt_cex;

void fm_smt_cex_free(fm_smt_cex *cex);

/* Prove that cand[0..ncand) refines spec under frame:
 *   forall init. (!spec_trap && spec_defined) => (!cand_trap && state_eq)
 * Returns FM_SMT_UNSAT, FM_SMT_SAT (filling *cex if non-NULL), FM_SMT_UNKNOWN, or FM_SMT_ERR. */
int fm_smt_equiv(fm_lib *L, const fm_body *spec,
                 const fm_body *const *cand, int ncand,
                 const fm_smt_frame *frame, fm_smt_cex *cex);

/* 1 if every expression/statement in body is supported by the QF_ABV emitter, 0 otherwise. */
int fm_smt_supported(const fm_body *body);
#endif
