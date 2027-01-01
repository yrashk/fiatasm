/* Internal handoff from the validated binary reader to libfiat. */
#ifndef FIAT_WASM_LOWER_H
#define FIAT_WASM_LOWER_H
#include "wasm.h"

struct fw_module {
    size_t size;
    uint8_t *bytes;
    uint64_t minimum, maximum;
    uint64_t *globals;
    size_t nglobals;
    struct segment {
        const uint8_t *bytes;
        uint32_t offset, size;
        int passive;
    } *segments;
    size_t nsegments;
    struct host_import {
        const uint8_t *module, *field, *params, *results;
        size_t module_size, field_size, nargs, nresults;
    } *imports;
    size_t nimports;
    int has_start;
    uint32_t start;
};

typedef struct {
    fw_module *init;
    const fw_module *module;
    const char *arch;
    const uint8_t *field;
    size_t field_size;
    uint32_t target;
    int found, active, finished, nested, start;
    size_t extra, body_peak;
    char *text;
    size_t len, cap;
    const uint8_t *params;
    size_t nargs, locals, peak, dead_depth;
    const uint8_t *results;
    size_t nresults;
} Lower;

const char *fw_lower(const uint8_t *, size_t, Lower *);
#endif
