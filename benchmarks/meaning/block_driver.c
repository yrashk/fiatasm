// Native SysV AMD64 harness. The generated assembly labels accept the
// low bits of up to four integer argument registers and return a full RAX.
#include <stdint.h>
#include <stdio.h>
#include <time.h>

typedef uint64_t U;
typedef U Fn(U, U, U, U);
#include "cases.h"

static U seed = 98;
static U next(void) {
  seed ^= seed << 13;
  seed ^= seed >> 7;
  return seed ^= seed << 17;
}

static U now(void) {
  struct timespec t;
  clock_gettime(CLOCK_MONOTONIC_RAW, &t);
  return (U)t.tv_sec * 1000000000 + t.tv_nsec;
}

static U args[256][4], data[512];
static volatile U sink;

int main(void) {
  for (unsigned i = 0; i < sizeof(cases)/sizeof(*cases); i++) {
    for (int n = 0; n < 256; n++) {
      for (int k = 0; k < 512; k++)
        data[k] = n < 2 ? -(U)n : next();
      U *a = args[n];
      for (int j = 0; j < 4; j++) {
        unsigned w = widths[i][j];
        U v = n < 2 ? -(U)n : n < 66 ? (U)1 << (n-2) : next();
        a[j] = w ? v & (~(U)0 >> (64-w)) : (U)&data[192+j*32];
      }
      U result = 0;
      for (int m = 0; m < 4; m++) {
        U value = cases[i][m](a[0], a[1], a[2], a[3]);
        if (m && value != result) {
          fprintf(stderr, "mismatch block %u input %d mode %d\n", i, n, m);
          return 1;
        }
        result = value;
      }
    }
    for (int round = -4; round < 16; round++)
      for (int j = 0; j < 4; j++) {
        int m = (j + round + 4) % 4;
        Fn *f = cases[i][m];
        U sum = 0, start = now();
        for (int n = 0; n < 131072; n++) {
          U *a = args[n & 255];
          sum += f(a[0], a[1], a[2], a[3]);
        }
        U elapsed = now() - start;
        sink = sum;
        if (round >= 0)
          printf("%u %d %d %lu\n", i, round, m, (unsigned long)elapsed);
      }
  }
}
