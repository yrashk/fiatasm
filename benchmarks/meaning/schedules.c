// Exercise the dictionary decoders and stored blocks outside codec.c's
// default round trip. Link the same driver against each set of objects.
#define LZ4_DISABLE_DEPRECATE_WARNINGS
#include "lz4.h"
#include "zlib.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { N = 65536 };
static char dict[N], input[N], prefix[2 * N], compressed[2 * N];
static LZ4_stream_t stream;

int main(int argc, char **argv) {
  int repeats = argc == 2 ? atoi(argv[1]) : 0;
  if (repeats < 1)
    return 2;
  uint32_t seed = 42;
  for (int i = 0; i < N; ++i) {
    seed = 1664525u * seed + 1013904223u;
    dict[i] = (char)(seed >> 24);
  }
  for (int i = 0; i < N; ++i)
    input[i] = dict[(i + 4096) % N] ^ (i % 53 == 0);
  memcpy(prefix, dict, N);
  char *dst = prefix + N;
  if (!LZ4_initStream(&stream, sizeof stream) ||
      LZ4_loadDict(&stream, dict, N) != N)
    return 3;
  int size = LZ4_compress_fast_continue(&stream, input, compressed, N,
                                         sizeof compressed, 1);
  // The block must actually reference the dictionary.
  if (size <= 0 || LZ4_decompress_safe(compressed, dst, size, N) >= 0)
    return 4;
  for (int mode = 0; mode < 3; ++mode) {
    int count = mode ? N - 127 : N;
    memset(dst, 0, N);
    clock_t start = clock();
    for (int j = 0; j < repeats; ++j) {
      int got = mode ? LZ4_decompress_safe_partial_usingDict(
                           compressed, dst, size, count, N,
                           mode == 1 ? prefix : dict, N)
                     : LZ4_decompress_safe_withPrefix64k(compressed, dst, size, N);
      if (got != count)
        return 5;
    }
    clock_t end = clock();
    if (memcmp(input, dst, count))
      return 6;
    printf("%.3f ", 1e6 * (end - start) / CLOCKS_PER_SEC / repeats);
  }
  clock_t start = clock();
  for (int j = 0; j < repeats; ++j) {
    unsigned long length = sizeof compressed, out = N;
    if (compress2((Bytef *)compressed, &length, (Bytef *)input, N, 0) != Z_OK ||
        uncompress((Bytef *)dst, &out, (Bytef *)compressed, length) != Z_OK ||
        out != N || memcmp(input, dst, N))
      return 7;
  }
  printf("%.3f\n", 1e6 * (clock() - start) / CLOCKS_PER_SEC / repeats);
  return 0;
}
