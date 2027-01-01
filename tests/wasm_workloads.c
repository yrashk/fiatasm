// Freestanding Wasm test workloads. Rebuild all inputs on each invocation
// so the seed fully determines the result even when instances are reused.
#include <stdint.h>

static uint32_t next(uint32_t *state) {
    *state = *state * 1664525u + 1013904223u;
    return *state;
}

// Find the first occurrence of a two-character word in a DNA string.
// The NUL terminator permits a lookahead even at the last character.
uint32_t string_search(uint32_t seed) {
    char text[129];
    static const char letters[] = "ACGT";
    uint32_t length = 1 + (seed & 127);
    for (uint32_t i = 0; i < length; ++i)
        text[i] = letters[next(&seed) >> 30];
    text[length] = 0;
    for (const char *p = text; *p; ++p)
        if (p[0] == 'G' && p[1] == 'T')
            return (uint32_t)(p - text);
    return UINT32_MAX;
}

// Insertion sort with duplicate keys. Fold the entire sorted sequence in
// order so errors in the middle of the array are visible to the caller.
uint32_t sort(uint32_t seed) {
    uint16_t keys[32];
    uint32_t n = 1 + (seed & 31);
    for (uint32_t i = 0; i < n; ++i)
        keys[i] = next(&seed) >> 22;
    for (uint32_t i = 1; i < n; ++i) {
        uint16_t key = keys[i];
        uint32_t j = i;
        while (j && keys[j - 1] > key) {
            keys[j] = keys[j - 1];
            --j;
        }
        keys[j] = key;
    }
    uint32_t result = 0;
    for (uint32_t i = 0; i < n; ++i)
        result = result * 1031u + keys[i];
    return result;
}

uint32_t djb2(uint32_t seed) {
    char text[129];
    uint32_t length = seed % 129;
    for (uint32_t i = 0; i < length; ++i)
        text[i] = 'a' + ((next(&seed) >> 16) % 26);
    text[length] = 0;
    uint32_t hash = 5381;
    for (const char *p = text; *p; ++p)
        hash = hash * 33u + *p;
    return hash;
}

uint32_t adler32(uint32_t seed) {
    uint8_t bytes[256];
    uint32_t n = 1 + (seed & 255);
    for (uint32_t i = 0; i < n; ++i)
        bytes[i] = next(&seed) >> 24;
    // For at most 256 bytes the sums fit in 32 bits before reduction.
    uint32_t a = 1, b = 0;
    for (uint32_t i = 0; i < n; ++i) {
        a += bytes[i];
        b += a;
    }
    return ((b % 65521) << 16) | (a % 65521);
}

// Each byte encodes an opcode and a five-bit immediate. The only branch
// skips forward one instruction, so execution is bounded by program size.
uint32_t interpreter(uint32_t seed) {
    uint8_t code[64];
    uint32_t acc = seed, saved = 0;
    for (uint32_t i = 0; i < sizeof code; ++i)
        code[i] = next(&seed) >> 24;
    uint32_t pc = 0;
    while (pc < sizeof code) {
        uint32_t insn = code[pc++], imm = insn & 31;
        switch (insn >> 5) {
        case 0: acc += imm; break;
        case 1: acc ^= imm; break;
        case 2: acc *= imm | 1u; break;
        case 3: acc <<= imm; break;
        case 4: acc >>= imm; break;
        case 5: saved = acc; break;
        case 6: acc += saved; break;
        case 7: if (acc & imm) ++pc; break;
        }
    }
    return acc;
}
