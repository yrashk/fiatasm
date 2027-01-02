// Compile separately to keep the Node entry and the timed entry's
// per-record call identical. Counts and byte offsets come from the harness.
#include <stdint.h>

extern int KERNEL(const uint8_t *record, uint8_t *out);

unsigned BATCH(uint8_t *base) {
    for (unsigned i = 0; i < ROWS; ++i) {
        if (!KERNEL(base + i * STRIDE, base + OUT + i * WIDTH))
            return i;
    }
    return ROWS;
}
