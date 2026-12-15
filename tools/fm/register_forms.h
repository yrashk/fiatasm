#ifndef FM_REGISTER_FORMS_H
#define FM_REGISTER_FORMS_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
/* Internal bridge to function.c's generated register and immediate forms.
 * Target and op are MTarget and M_ADD..M_XOR. Caller ties d to lhs on MX.
 * out holds four bytes. A missing immediate form returns zero. */
unsigned fm_register_form(unsigned target, unsigned op, int d, int lhs, int rhs,
                          int literal, uint64_t value, unsigned char *out);
/* Rebind a generated one-instruction shift. MX requires d == lhs and CL. */
unsigned fm_shift_form(unsigned target, int op, int d, int lhs, int rhs, unsigned char *out);
/* Condition for the false edge, in M_EQ..M_GE order. */
unsigned fm_false_edge(unsigned target, unsigned index, int *swap);
#ifdef __cplusplus
}
#endif
#endif
