/* Internal handoff from the validated binary reader to libfiat. */
#ifndef FIAT_WASM_LOWER_H
#define FIAT_WASM_LOWER_H
#include "wasm.h"

struct fw_module {
    size_t size;
    uint8_t *bytes;
    uint64_t minimum, maximum;
    int memory_bounded;
    struct resource_name {
        const uint8_t *module, *field;
        size_t module_size, field_size;
    } memory_import;
    struct global_plan {
        struct resource_name source;
        uint64_t bits, high;
        size_t slot;
        uint32_t from_global;
        uint8_t type, mut;
    } *globals;
    size_t nglobals, imported_globals, global_words;
    struct segment {
        const uint8_t *bytes;
        uint32_t offset, size, from_global;
        int passive;
    } *segments;
    size_t nsegments;
    struct host_import {
        const uint8_t *module, *field, *params, *results;
        size_t module_size, field_size, nargs, nresults;
    } *imports;
    size_t nimports;
    struct table_plan {
        uint32_t minimum, maximum;
        uint8_t type, bounded;
        struct resource_name source;
    } *tables;
    size_t ntables, imported_tables;
    struct element_plan {
        uint64_t *refs;
        uint32_t table, offset, size, mode, from_global;
    } *elements;
    size_t nelements;
    struct export_plan {
        const uint8_t *name;
        size_t size;
        uint32_t index;
        unsigned kind;
    } *exports;
    size_t nexports;
    struct signature_plan {
        const uint8_t *params, *results;
        size_t nargs, nresults;
    } *types;
    size_t ntypes;
    int has_start;
    uint32_t start;
};

/* Word offsets relative to the first global, shared by code and instance.
 * Segment and import pairs precede [base, &length, maximum] table triples. */
static inline size_t fw_table_slot(const fw_module *m, size_t index) {
    return m->global_words + 2 * (m->nsegments + m->nimports) + 3 * index;
}

static inline size_t fw_element_slot(const fw_module *m, size_t index) {
    return fw_table_slot(m, m->ntables) + 2 * index;
}

typedef struct {
    fw_module *init;
    const fw_module *module;
    const char *arch;
    const uint8_t *field;
    size_t field_size;
    uint32_t target;
    int found, active, finished, nested, start, fp;
    size_t extra, body_peak;
    size_t *local_slots;
    int simd, register_leaf, has_loop;
    /* Static use counts for per-function i32 locals. A stack-rule access
     * disqualifies the slot because that rule reads or writes the frame. */
    unsigned char local_uses[32];
    size_t pin_at;
    int pinned;
    unsigned loop_seen, calls_seen, extra_pins_safe, cache_peak, uses_selector;
    unsigned cached;
    size_t constant_at;
    unsigned peak_before_constant;
    uint64_t constant_value;
    struct cached_word {
        unsigned reg, local;
        /* Nonzero only for a successful unsigned byte load and its
         * constant left shifts whose maximum still fits in one page. */
        uint16_t byte_max;
        uint8_t type;
    } cache[6];
    char *text;
    size_t len, cap;
    const uint8_t *params;
    size_t nargs, locals, peak, dead_depth;
    const uint8_t *results;
    size_t nresults;
} Lower;

const char *fw_lower(const uint8_t *, size_t, Lower *);
#endif
