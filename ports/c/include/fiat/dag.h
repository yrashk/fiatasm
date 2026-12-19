#ifndef FP_DAG_H
#define FP_DAG_H
#include "compile.h"
#ifdef __cplusplus
extern "C" {
#endif
/* Values 0..2 are u64 parameters. Node i defines value i+3. Op zero
 * constructs a literal. Resolve all other IDs by name in this build. */
/* FP_DAG_BYTES is the minimum buffer. Compositions may need more.
 * FP_DAG_EXPANDED_BYTES covers the worst case without retrying. */
enum {
  FP_DAG_MAX = 64,
  FP_DAG_BYTES = 64 * FP_DAG_MAX + 64,
  FP_DAG_PARTS = 96,
  FP_DAG_EXPANDED_BYTES = 64 * FP_DAG_PARTS * FP_DAG_MAX + 128
};
typedef struct {
  int op;
  unsigned a, b;
  uint64_t literal;
} fp_dag_node;
int fp_dag_find(const char *key);
const char *fp_dag_name(int op);
int fp_dag_arity(int op);
/* Nonzero for a unary .imm family. Set literal to the sign- or
 * zero-extended field. Negative widths are signed, positive unsigned. */
int fp_dag_domain(int op);
int fp_dag_steps(int op, enum fp_target target);
size_t fp_dag_emit(const fp_dag_node *nodes, size_t count, enum fp_target target,
                   unsigned char *out, size_t capacity);
#ifdef __cplusplus
}
#endif
#endif
