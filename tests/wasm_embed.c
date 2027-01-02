/* Minimal C embedding and lifetime test. Run from any working directory. */
#include "../tools/fm/wasm.h"
#include <assert.h>
#include <string.h>

/* (func (export "f") (param i32 i32) (result i32)
 *   (i32.div_s (local.get 0) (local.get 1))) */
static const uint8_t wasm[] = {
    0,97,115,109,1,0,0,0, 1,7,1,96,2,127,127,1,127, 3,2,1,0,
    7,5,1,1,'f',0,0, 10,9,1,7,0,32,0,32,1,109,11
};

int main(void) {
    fw_program *p = NULL, *aot = NULL;
    uint8_t input[sizeof wasm], field = 'f';
    memcpy(input, wasm, sizeof input);
    assert(fw_compile(input, sizeof input - 1, &field, 1, &p) && !p);
    assert(fw_compile(input, sizeof input, NULL, 0, &p) && !p);
    assert(!fw_compile(input, sizeof input, &field, 1, &p));
    assert(!fw_aot(input, sizeof input, &field, 1, &aot));
    memset(input, 0, sizeof input);
    size_t n, m, slots, capacity;
    const uint8_t *x = fw_image(p, &n, &slots);
    const uint8_t *y = fw_image(aot, &m, &capacity);
    assert(n && n == m && slots == capacity && slots == 4 && !memcmp(x, y, n));
    uint64_t args[2] = {0x10000002a, 0}, result = 77;
    assert(fw_call(aot, args, 2, &result) == -1);
    fw_free(aot);
    assert(fw_call(p, args, 1, &result) == -1);
    assert(fw_call(p, args, 2, &result) == 12 && result == 77);
    args[1] = 3;
    assert(!fw_call(p, args, 2, &result) && result == 14);
    args[0] = 0x80000000;
    args[1] = UINT64_MAX;
    assert(fw_call(p, args, 2, &result) == 13 && result == 14);
    args[0] = 1;
    assert(!fw_call(p, args, 2, &result) && result == UINT32_MAX);
    fw_free(p);
    fw_free(NULL);
}
