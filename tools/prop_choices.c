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

/* Each input consumes a two-bit choice followed by zero, six or width bits.
 * The same decoder runs during generation, reduction and replay. The caller
 * supplies at most 66 bits per input, rounded up once for the whole row. */
struct cursor {
    const uint8_t *data;
    size_t pos;
};

static uint64_t take(struct cursor *c, unsigned width) {
    uint64_t v = 0;
    for (unsigned i = 0; i < width; ++i) {
        size_t k = c->pos++;
        v |= (uint64_t)((c->data[k / 8] >> (k % 8)) & 1) << i;
    }
    return v;
}

size_t prop_decode(const uint8_t *data, size_t bytes, const uint8_t *widths,
                   unsigned count, uint64_t *out) {
    struct cursor c = {data, 0};
    for (unsigned i = 0; i < count; ++i) {
        unsigned w = widths[i];
        if (!w || w > 64 || c.pos + 2 > bytes * 8) return 0;
        unsigned tag = take(&c, 2);
        unsigned n = tag == 3 ? w : tag ? 6 : 0;
        if (c.pos + n > bytes * 8) return 0;
        uint64_t v = take(&c, n);
        if (tag == 2) {
            uint64_t edge = edges[(v >> 1) % (sizeof edges / sizeof *edges)];
            v = (v & 1) ? -edge : edge;
        }
        out[i] = v & (UINT64_MAX >> (64 - w));
    }
    return c.pos;
}

void prop_fill(uint64_t *state, uint8_t *data, size_t bytes) {
    uint64_t v = 0;
    for (size_t i = 0; i < bytes; ++i) {
        if (!(i % 8)) v = draw(state);
        data[i] = (uint8_t)v;
        v >>= 8;
    }
}

void prop_edges(unsigned row, unsigned count, uint64_t *out, int floating) {
    size_t n = sizeof edges / sizeof *edges;
    for (unsigned i = 0; i < count; ++i) {
        uint64_t v;
        if (row == 0) v = 0;
        else if (row == 1) v = 1;
        else if (row == 2) v = i ? 3 : 10; /* #185 */
        else if (row == 3) v = i ? UINT64_MAX : UINT64_C(1) << 63;
        else if (row == 4) v = i ? 64 : UINT64_MAX;
        else if (row == 5) v = i ? 63 : UINT64_C(1) << 63;
        else if (row == 6) v = i ? 65 : INT64_MAX;
        /* IEEE binary64 and binary32 infinities, quiet/signaling NaNs and
         * subnormals. Pair opposite signs for sign-injection instructions. */
        else if (floating && row < 17) {
            static const uint64_t fp[] = {
                UINT64_C(0x7ff0000000000000), UINT64_C(0x7ff8000012345678),
                UINT64_C(0x7ff0000000000001), UINT64_C(0x000fffffffffffff),
                0x7f800000, 0x7fc12345, 0x7f800001, 0x007fffff,
                UINT64_C(0x8000000000000000), 0x80000000
            };
            uint64_t sign = (row < 11 || row == 15) ? UINT64_C(1) << 63 : UINT64_C(1) << 31;
            v = fp[row - 7] ^ (i ? sign : 0);
        }
        else v = edges[(row / 3 - 3 + i) % n];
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

/* The legal values are first + k * step, 0 <= k <= last_index.
 * Keep legal edge draws and map other choices into this progression.
 * last_index == UINT64_MAX means every word is legal. */
uint64_t prop_bounded(uint64_t v, uint64_t first, uint64_t step, uint64_t last_index) {
    if (last_index == UINT64_MAX) return v;
    if (v >= first && (v - first) % step == 0 && (v - first) / step <= last_index)
        return v;
    return first + (v % (last_index + 1)) * step;
}
