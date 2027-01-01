/* WebAssembly Core 2.0 binary reader. No host dependencies or global state. */
#ifndef FIAT_WASM_H
#define FIAT_WASM_H
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

/* Check binary structure, including instruction boundaries. Does not check
 * static typing or instantiate code. Return NULL on success, otherwise a
 * static diagnostic and (optionally) the position reached in the input. */
const char *fw_decode(const uint8_t *bytes, size_t size, size_t *offset);
/* Also check Core 2.0 static types, control and module index spaces. */
const char *fw_validate(const uint8_t *bytes, size_t size, size_t *offset);

/* Experimental SysV x86-64 integer leaf API. Fiat rules are embedded.
 * The result owns its code and signature. Source bytes may be
 * released after compilation. Use fw_free after all concurrent calls end. */
typedef struct fw_program fw_program;
const char *fw_compile(const uint8_t *bytes, size_t size, const uint8_t *field,
                       size_t field_size, fw_program **out);
/* AOT variant. The returned program owns a non-executable image. */
const char *fw_aot(const uint8_t *bytes, size_t size, const uint8_t *field,
                   size_t field_size, fw_program **out);
/* Cross-compile a leaf for "x64", "a64" or "rv64" (RV64IM). */
const char *fw_aot_for(const char *target, const uint8_t *bytes, size_t size,
                       const uint8_t *field, size_t field_size, fw_program **out);
/* Borrow position-independent entry bytes until fw_free. Both modes use
 * int entry(uint64_t *slots). Supply *slots zero-initialized words with
 * the arguments in the first words (zero-extend i32). Successful calls
 * place the result in word 0. On traps discard the entire frame. */
const uint8_t *fw_image(const fw_program *, size_t *size, size_t *slots);
/* Argument and result slots hold unsigned bit patterns, i32 in the low
 * half. Return 0 on success, 11 unreachable, 12 divide by zero, 13 integer
 * overflow, -1 invalid arguments, -2 allocation failure. Traps leave the
 * result unchanged. */
int fw_call(const fw_program *, const uint64_t *args, size_t nargs, uint64_t *result);
void fw_free(fw_program *);

#ifdef __cplusplus
}
#endif
#endif
