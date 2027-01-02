// Same record ABI as wasm_projects, with space for a complete token array.
#include <stdint.h>
#include <string.h>
#include "jsmn.h"

int KERNEL(const uint8_t *record, uint8_t *out) {
    uint32_t size;
    memcpy(&size, record, sizeof(size));
    if (size > STRIDE - sizeof(size)) return 0;
    jsmn_parser parser;
    jsmn_init(&parser);
    _Static_assert(TOKENS * sizeof(jsmntok_t) == WIDTH, "token layout");
    return jsmn_parse(&parser, (const char *)record + sizeof(size), size,
                      (jsmntok_t *)out, TOKENS) == TOKENS;
}
