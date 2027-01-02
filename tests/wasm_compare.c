/* Run the same seeded inputs as Node against linked or JIT-compiled Wasm code. */
#include "../tools/fm/wasm.h"
#include <stdio.h>
#include <string.h>
#include <stdlib.h>

extern const uint8_t workloads[], workloads_end[];
extern const uint32_t rows[][2];

struct test {
    const char *field;
    fw_entry entry;
    size_t count;
};
#include "workloads.h"

static void check(const char *error) {
    if (!error) return;
    fprintf(stderr, "%s\n", error);
    exit(1);
}

int main(void) {
    fw_module *m;
    fw_instance *instance;
    check(fw_module_new(workloads, (uintptr_t)workloads_end - (uintptr_t)workloads, &m));
    check(fw_instance_new(m, &instance));
    size_t pos = 0;
    for (size_t i = 0; i < sizeof tests / sizeof *tests; ++i) {
        const struct test *t = tests + i;
        fw_program *program;
#ifdef FW_TEST_JIT
        check(fw_export(m, (const uint8_t *)t->field, strlen(t->field), &program));
#else
        check(fw_attach(m, (const uint8_t *)t->field, strlen(t->field), &program));
#endif
        for (size_t j = 0; j < t->count; ++j, ++pos) {
            uint64_t arg = rows[pos][0], got = UINT64_MAX;
            int status = fw_invoke_many(instance, program, t->entry, &arg, 1, &got, 1);
            if (status || got != rows[pos][1]) {
                fprintf(stderr, "%s(%u) returned %llu (status %d), expected %u\n",
                        t->field, (unsigned)arg, (unsigned long long)got, status, rows[pos][1]);
                return 1;
            }
        }
        fw_free(program);
    }
    fw_instance_free(instance);
    fw_module_free(m);
    return 0;
}
