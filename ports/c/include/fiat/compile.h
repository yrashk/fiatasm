#ifndef FP_COMPILE_H
#define FP_COMPILE_H
#include "meaning.h"
#ifdef __cplusplus
extern "C" {
#endif
enum fp_target { FP_X64, FP_A64, FP_RV64IM };
enum { FP_SCALAR_BYTES = 128 * M_CODE + 32, FP_MODULE_BYTES = M_FUNCTIONS * FP_SCALAR_BYTES };
/* A successful preparation owns its data. Treat the result as immutable. */
int fp_prepare(fp_m_program p, MModule *out);
size_t fp_emit(const MModule *prepared, enum fp_target t, unsigned char *out, size_t capacity);
size_t fp_compile(fp_m_program p, enum fp_target t, unsigned char *out, size_t capacity);
/* Portable builder records for host bindings. */
size_t fp_compile_records(const unsigned char *data, size_t length, int target, unsigned char *out,
                          size_t capacity);
#ifdef __cplusplus
}
#endif
#endif
