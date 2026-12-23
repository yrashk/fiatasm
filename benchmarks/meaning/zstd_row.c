// Force the row matcher so the upstream level-one example cannot bypass it.
#define ZSTD_STATIC_LINKING_ONLY
#include "zstd.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { N = 256 * 1024 };
static unsigned char input[N], compressed[2 * N], restored[N];

static size_t check(size_t value) {
  if (ZSTD_isError(value)) {
    fprintf(stderr, "%s\n", ZSTD_getErrorName(value));
    exit(1);
  }
  return value;
}

int main(int argc, char **argv) {
  uint32_t x = 57;
  for (unsigned i = 0; i < N; ++i) {
    x = x * 1664525 + 1013904223;
    input[i] = i < 8192 || (i % 64) < 3 ? x >> 24 : input[i - 8192];
  }
  int repeats = argc == 2 ? atoi(argv[1]) : 0;
  ZSTD_CCtx *ctx = ZSTD_createCCtx();
  if (!ctx)
    return 1;
  for (int log = 4; log <= 6; ++log) {
    check(ZSTD_CCtx_setParameter(ctx, ZSTD_c_strategy, ZSTD_lazy));
    check(
        ZSTD_CCtx_setParameter(ctx, ZSTD_c_useRowMatchFinder, ZSTD_ps_enable));
    check(ZSTD_CCtx_setParameter(ctx, ZSTD_c_searchLog, log));
    clock_t start = clock();
    for (int i = 0; i <= repeats; ++i) {
      if (i == 1)
        start = clock();
      size_t len =
          check(ZSTD_compress2(ctx, compressed, sizeof compressed, input, N));
      size_t size = check(ZSTD_decompress(restored, N, compressed, len));
      if (size != N || memcmp(input, restored, N))
        return 2;
      if (!repeats) {
        fwrite(&len, sizeof len, 1, stdout);
        fwrite(compressed, 1, len, stdout);
      }
    }
    if (repeats)
      printf("%.3f\n", (clock() - start) * 1e6 / CLOCKS_PER_SEC / repeats);
  }
  ZSTD_freeCCtx(ctx);
  return 0;
}
