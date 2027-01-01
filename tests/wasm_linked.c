/* Linked AOT runner. Only the module reader and instance runtime are linked. */
#include "../tools/fm/wasm.h"
#include <assert.h>
#include <string.h>

#define MODULE(m) extern const uint8_t m[], m##_end[]
#define ENTRY(f) extern int f(uint64_t *, uint64_t *)
MODULE(host);
MODULE(calls);
MODULE(state);
ENTRY(run);
ENTRY(outer);
ENTRY(recur);
ENTRY(pair);
ENTRY(read_byte);
ENTRY(update);
ENTRY(grow_memory);

static int callback(void *ctx, uint64_t *slots, uint8_t *memory, size_t size) {
    fw_instance *instance = *(fw_instance **)ctx;
    if (slots[0] == 0) return 42;
    assert(size == 65536 && memory[0] == 0);
    assert(fw_instance_grow(instance, 1) == 1);
    slots[0] *= 2;
    return 0;
}

static fw_module *module(const uint8_t *begin, const uint8_t *end) {
    fw_module *m;
    assert(!fw_module_new(begin, (uintptr_t)end - (uintptr_t)begin, &m));
    return m;
}

static void check(fw_instance *instance, fw_module *m, fw_entry entry,
                  const char *name, uint64_t arg, int trap, uint64_t value) {
    fw_program *p;
    assert(!fw_attach(m, (const uint8_t *)name, strlen(name), &p));
    uint64_t out = 123;
    assert(fw_linked(instance, p, entry, &arg, 1, &out) == trap);
    assert(out == (trap ? 123 : value));
    fw_free(p);
}

int main(void) {
    assert(fw_abi_version() == FW_ABI_VERSION);
    fw_instance *instance = NULL;
    fw_module *m = module(host, host_end);
    uint8_t i32 = 0x7f;
    fw_binding b = {"test", "grow", &i32, &i32, 1, 1, callback, &instance};
    assert(!fw_instance_link(m, &b, 1, &instance));
    check(instance, m, run, "run", 0, 42, 0);
    check(instance, m, run, "run", 9, 0, 20);
    fw_instance_free(instance);
    fw_module_free(m);

    m = module(calls, calls_end);
    assert(!fw_instance_new(m, &instance));
    check(instance, m, outer, "outer", 3, 0, 48);
    check(instance, m, outer, "outer", 0, 12, 0);
    check(instance, m, recur, "recur", 10000, 15, 0);
    check(instance, m, recur, "recur", 19, 0, 19);
    fw_program *p;
    assert(!fw_attach(m, (const uint8_t *)"pair", 4, &p));
    uint64_t arg = 1, results[2];
    assert(!fw_invoke_many(instance, p, pair, &arg, 1, results, 2));
    assert(results[0] == UINT64_MAX - 1 && results[1] == 33);
    fw_free(p);
    fw_instance_free(instance);
    fw_module_free(m);

    m = module(state, state_end);
    assert(!fw_instance_new(m, &instance));
    check(instance, m, read_byte, "read", 0, 0, 49);
    check(instance, m, update, "update", 0, 0, 8);
    check(instance, m, read_byte, "read", 0, 0, 28);
    check(instance, m, read_byte, "read", 65536, 14, 0);
    check(instance, m, grow_memory, "grow", 1, 0, 1);
    check(instance, m, read_byte, "read", 65536, 0, 8);
    fw_instance_free(instance);
    fw_module_free(m);
    return 0;
}
