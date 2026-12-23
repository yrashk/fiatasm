// Link with one unmodified zlib adler32.o per compiler.
#include <stdint.h>
#include <stdio.h>
#include <time.h>

extern unsigned long adler32_z(unsigned long, const unsigned char *, size_t);

static uint64_t nanos(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

int main(void) {
    static unsigned char data[65536];
    for (size_t i = 0; i < sizeof(data); ++i)
        data[i] = (unsigned char)(i * 131 + i / 997);
    unsigned long sum = 1;
    for (size_t i = 0; i <= sizeof(data); i += 101)
        sum = adler32_z(sum, data, i);
    uint64_t start = nanos();
    for (int i = 0; i < 4096; ++i)
        sum = adler32_z(sum, data, sizeof(data));
    printf("%08lx %.3f\n", sum, (nanos() - start) / 4096000.0);
    return sum != 0x9b439071UL;
}
