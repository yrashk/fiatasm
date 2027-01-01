/* Internal handoff from the validated binary reader to libfiat. */
#ifndef FIAT_WASM_LOWER_H
#define FIAT_WASM_LOWER_H
#include "wasm.h"

typedef struct {
    const char *arch;
    const uint8_t *field;
    size_t field_size;
    uint32_t target;
    int found, active, finished;
    char *text;
    size_t len, cap;
    const uint8_t *params;
    size_t nargs, locals, peak, dead_depth;
    uint8_t result;
} Lower;

const char *fw_lower(const uint8_t *, size_t, Lower *);
#endif
