/* Replayable 64-bit choices for rule properties. The checker records the actual
 * words so a counterexample survives changes to the sampling distribution. */
#include <stdint.h>
#include <stddef.h>

static uint64_t draw(uint64_t *state) {
    /* SplitMix64 */
    uint64_t z = (*state += UINT64_C(0x9e3779b97f4a7c15));
    z = (z ^ (z >> 30)) * UINT64_C(0xbf58476d1ce4e5b9);
    z = (z ^ (z >> 27)) * UINT64_C(0x94d049bb133111eb);
    return z ^ (z >> 31);
}

static const uint64_t edges[] = {
    0, 1, 2, 3, 4, 7, 8, 31, 32, 63, 64, 127, 128, 129, 255, 256,
    2047, 2048, 4095, 4096, 16383, 16384, 65535, 65536,
    INT32_MAX, UINT64_C(1)<<31, UINT32_MAX, UINT64_C(1)<<32,
    INT64_MAX, UINT64_C(1)<<63, UINT64_MAX
};

void prop_draw(uint64_t *state, unsigned row, unsigned count, uint64_t *out) {
    size_t n = sizeof edges / sizeof *edges;
    for (unsigned i = 0; i < count; ++i) {
        uint64_t v = draw(state);
        if (row == 0) v = 0;
        else if (row == 1) v = 1;
        else if (row == 2) v = i ? 3 : 10; /* #185 */
        else if (row == 3) v = i ? UINT64_MAX : UINT64_C(1) << 63;
        else if (row == 4) v = i ? 64 : UINT64_MAX;
        else if (row == 5) v = i ? 63 : UINT64_C(1) << 63;
        else if (row == 6) v = i ? 65 : INT64_MAX;
        else if (row % 3 == 0) v = edges[(row / 3 - 1 + i) % n];
        else if (row % 3 == 1) v = -edges[v % n];
        else if (i && (v & 7) == 0) v = out[0];
        out[i] = v;
    }
}

/* Try the smallest simple values first, then clear individual high bits.
 * The caller only accepts candidates that reproduce the same failed check. */
uint64_t prop_smaller(uint64_t x, unsigned step) {
    if (step < 4) return step < x ? step : x;
    if (step < 68) return x & ~(UINT64_C(1) << (67 - step));
    return x;
}
