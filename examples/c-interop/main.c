/* main.c – C driver linking against Fiat-assembled ET_REL object (dot_x64.o / dot_a64.o). */
#include <stdio.h>

long c_postprocess(long sum) {
    return sum * 2 + 1;
}

extern long fiat_dot_scaled(const long *a, const long *b, long n);

int main(void) {
    const long a[] = {1, 2, 3, 4};
    const long b[] = {5, 6, 7, 8};
    long got = fiat_dot_scaled(a, b, 4);
    /* dot(a, b) = 1*5 + 2*6 + 3*7 + 4*8 = 70; c_postprocess(70) = 141 */
    if (got != 141) {
        fprintf(stderr, "c-interop mismatch: got %ld, want 141\n", got);
        return 1;
    }
    printf("c-interop ok: fiat_dot_scaled = %ld\n", got);
    return 0;
}
