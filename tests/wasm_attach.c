/* Check allocation and lifetime of AOT metadata without assembling code.
 * First input is the vector regression. The declared signature (v128,i32)
 * -> v128 has three declared tags and five physical words. */
#include "../tools/fm/wasm_lower.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    assert(argc >= 2);
    size_t exports = 0;
    for (int i = 1; i < argc; ++i) {
        FILE *file = fopen(argv[i], "rb");
        assert(file && !fseek(file, 0, SEEK_END));
        long length = ftell(file);
        assert(length >= 0 && !fseek(file, 0, SEEK_SET));
        uint8_t *bytes = malloc((size_t)length + 1);
        assert(bytes && fread(bytes, 1, length, file) == (size_t)length);
        fclose(file);
        fw_module *module;
        const char *error = fw_module_new(bytes, length, &module);
        free(bytes);
        if (error) {
            assert(i > 1 && !module);
            continue; /* Negative fixtures are checked by wasm_binary.py. */
        }
        if (module->has_start) {
            fw_program *start;
            assert(!fw_attach_start(module, &start));
            fw_free(start);
        }
        for (size_t j = 0; j < module->nexports; ++j) {
            const struct export_plan *e = module->exports + j;
            if (e->kind != 0) continue;
            fw_program *program;
            error = fw_attach(module, e->name, e->size, &program);
            if (error) {
                fprintf(stderr, "%s: %s\n", argv[i], error);
                return 1;
            }
            size_t size, slots;
            assert(!fw_image(program, &size, &slots) && !size && slots);
            if (i == 1) assert(slots >= 5);
            fw_free(program);
            if (i == 1) {
                assert(!fw_attach_function(module, e->index, &program));
                fw_free(program);
                assert(fw_attach_function(module, UINT32_MAX, &program) && !program);
            }
            ++exports;
        }
        fw_module_free(module);
        if (i == 1) assert(exports == 1);
    }
    printf("checked metadata for %zu function exports\n", exports);
    return 0;
}
