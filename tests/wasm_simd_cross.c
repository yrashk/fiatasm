/* Replay stateful SIMD scripts in order on a statically linked target. */
#include "../tools/fm/wasm.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

struct row {
    uint64_t script_line, target, nargs, status;
    uint64_t args[6], expected[2], mask[2];
};
struct function {
    const uint8_t *name;
    size_t length;
    fw_entry entry;
};
struct fixture {
    const uint8_t *data, *end;
    const char *script;
    size_t first, count, nrows;
};
extern const struct row rows[];
#include "fixtures.h"

static void checked(const char *error) {
    if (error) {
        fprintf(stderr, "%s\n", error);
        exit(1);
    }
}

int main(void) {
    size_t pos = 0;
    for (size_t i = 0; i < sizeof fixtures / sizeof *fixtures; ++i) {
        const struct fixture *f = fixtures + i;
        fw_module *m;
        fw_instance *instance;
        checked(fw_module_new(f->data, (uintptr_t)f->end - (uintptr_t)f->data, &m));
        checked(fw_instance_new(m, &instance));
        fw_program **compiled = calloc(f->count, sizeof *compiled);
        if (!compiled) return 2;
        for (size_t j = 0; j < f->count; ++j) {
            const struct function *fn = functions + f->first + j;
            checked(fw_attach(m, fn->name, fn->length, &compiled[j]));
        }
        for (size_t j = 0; j < f->nrows; ++j, ++pos) {
            const struct row *r = rows + pos;
            if (r->target >= f->count || r->nargs > 6) return 2;
            const struct function *fn = functions + f->first + r->target;
            uint64_t out[2] = {123, 123};
            int status = fw_invoke_many(instance, compiled[r->target], fn->entry,
                                        r->args, r->nargs, out, 2);
            if ((uint64_t)status != r->status ||
                (out[0] & r->mask[0]) != r->expected[0] ||
                (out[1] & r->mask[1]) != r->expected[1]) {
                fprintf(stderr, "%s:%lu: status %d, got %016lx %016lx, expected %016lx %016lx\n",
                        f->script, (unsigned long)r->script_line, status, (unsigned long)out[0],
                        (unsigned long)out[1], (unsigned long)r->expected[0],
                        (unsigned long)r->expected[1]);
                return 1;
            }
        }
        for (size_t j = 0; j < f->count; ++j) fw_free(compiled[j]);
        free(compiled);
        fw_instance_free(instance);
        fw_module_free(m);
    }
    return 0;
}
