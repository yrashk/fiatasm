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

#ifdef __cplusplus
}
#endif
#endif
