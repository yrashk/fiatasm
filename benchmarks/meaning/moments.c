#include <stdint.h>

#ifndef DRIVER
uint64_t moments(const uint32_t *data, unsigned n) {
    uint64_t a = 1, b = 2, c = 3;
    const uint32_t *end = data + n;
    while (data != end) {
        a += *data++;
        b += a;
        c += b;
    }
    return a ^ b ^ c;
}
#else
#include <stdio.h>
#include <time.h>

extern uint64_t moments(const uint32_t *, unsigned);

static uint64_t nanos(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

int main(void) {
    static uint32_t data[4096];
    uint64_t a = 1, b = 2, c = 3;
    for (unsigned i = 0; i < 4096; ++i) {
        data[i] = 2654435761u * i;
        a += data[i];
        b += a;
        c += b;
        if (moments(data, i + 1) != (a ^ b ^ c))
            return 1;
    }
    uint64_t total = 0, start = nanos();
    for (unsigned i = 0; i < 32768; ++i)
        total += moments(data, 4096);
    printf("%.3f\n", (nanos() - start) / 32768.0);
    return total != 32768 * (a ^ b ^ c);
}
#endif
