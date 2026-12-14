// Test and time the same functions, with inputs and checks outside the timer.
#include "count.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
typedef uint64_t U;
extern void (*const funcs[5][N])(U *);
extern const U rows[];
static U state[N][256];
static U now(void) {
    struct timespec t;
    if (clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &t))
        abort();
    return (U)t.tv_sec * 1000000000 + t.tv_nsec;
}
int main(int argc, char **argv) {
    int loops = argc > 1 ? atoi(argv[1]) : 10;
    const U *p = rows;
    for (int i = 0; i < N; i++) {
        U n = *p++;
        for (int j = 0; j < 12; j++, p += 2 * n) {
            for (int m = 0; m < 5; m++) {
                memcpy(state[i], p, 8 * n);
                funcs[m][i](state[i]);
                for (U k = 0; k < n; k++)
                    if (state[i][k] != p[n + k]) {
                        fprintf(stderr, "variant %d slice %d case %d slot %lu got %lx expected %lx\n", m,
                                i, j, k, state[i][k], p[n + k]);
                        return 1;
                    }
            }
        }
    }
    fprintf(stderr, "%d exact executions passed\n", 5 * 12 * N);
    puts("pair,variant,ns,loops");
    const char *names[] = {"llvm", "slot", "fixed", "cached", "joint"};
    for (int pair = -1; pair < 30; pair++)
        for (int k = 0; k < 5; k++) {
            int m = (pair + 1 + (pair >= 0 && (pair / 5) % 2 ? 4 - k : k)) % 5;
            U start = now();
            for (int rep = 0; rep < loops; rep++)
                for (int i = 0; i < N; i++)
                    funcs[m][i](state[i]);
            U elapsed = now() - start;
            if (pair >= 0)
                printf("%d,%s,%lu,%d\n", pair, names[m], elapsed, loops);
        }
    return 0;
}
