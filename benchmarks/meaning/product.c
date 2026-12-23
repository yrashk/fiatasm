#include <stdint.h>
#ifndef DRIVER

uint64_t product(const uint64_t *data, uint64_t n) {
    uint64_t result = 1;
    for (uint64_t i = 0; i < n; ++i)
        result *= data[i];
    return result;
}
#else
#include <stdio.h>
#include <time.h>

extern uint64_t product(const uint64_t *, uint64_t);

static uint64_t nanos(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

int main(void) {
    static uint64_t data[4096];
    uint64_t expected = 1;
    for (unsigned i = 0; i < 4096; ++i) {
        data[i] = 2 * i + 3;
        expected *= data[i];
    }
    for (unsigned i = 0; i < 16; ++i)
        if (product(data, i) * data[i] != product(data, i + 1))
            return 1;
    uint64_t total = 0, start = nanos();
    for (unsigned i = 0; i < 32768; ++i)
        total += product(data, 4096);
    printf("%.3f\n", (nanos() - start) / 32768.0);
    return total != 32768 * expected;
}
#endif
