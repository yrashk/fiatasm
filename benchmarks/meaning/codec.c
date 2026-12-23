// codec.py links both libraries from each compiler. The placement experiment
// links a fixed zlib and times only LZ4.
#include "lz4.h"
#include "zlib.h"
#ifdef PAIR_CODECS
#include "zstd.h"
#ifndef FIAT_BENCH_ZSTD_LEVEL
#define FIAT_BENCH_ZSTD_LEVEL 3
#endif
enum { codecs = 3 };
#else
enum { codecs = 2 };
#endif
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#ifdef SLIDE_WINDOW
enum { N = 262144 };
#else
enum { N = 65536 };
#endif
static unsigned char input[N], compressed[2 * N], restored[N];

static void roundtrip(int z, int n, int record) {
  unsigned long length = sizeof compressed, out = sizeof restored;
#ifdef PAIR_CODECS
  if (z == 2) {
    length = ZSTD_compress(compressed, sizeof compressed, input, n, FIAT_BENCH_ZSTD_LEVEL);
    if (ZSTD_isError(length) ||
        ZSTD_decompress(restored, N, compressed, length) != (size_t)n)
      abort();
  } else
#endif
  if (z) {
    if (compress2(compressed, &length, input, n, 6) != Z_OK ||
        uncompress(restored, &out, compressed, length) != Z_OK ||
        out != (unsigned)n)
      abort();
  } else {
    int size = LZ4_compress_default((char *)input, (char *)compressed, n,
                                    sizeof compressed);
    if (size <= 0 ||
        LZ4_decompress_safe((char *)compressed, (char *)restored, size, N) != n)
      abort();
    length = size;
  }
  if (memcmp(input, restored, n))
    abort();
  if (record) {
    fwrite(&length, sizeof length, 1, stdout);
    fwrite(compressed, 1, length, stdout);
  }
}

// Time each direction on the same input as the round-trip benchmark.
// Verify the output outside the timed region.
static void phases(int z, int repeats) {
  unsigned long length = 0;
  clock_t start = clock();
  for (int i = 0; i < repeats; ++i) {
#ifdef PAIR_CODECS
    if (z == 2) {
      length = ZSTD_compress(compressed, sizeof compressed, input, N, FIAT_BENCH_ZSTD_LEVEL);
      if (ZSTD_isError(length))
        abort();
    } else
#endif
    if (z) {
      length = sizeof compressed;
      if (compress2(compressed, &length, input, N, 6) != Z_OK)
        abort();
    } else {
      int size = LZ4_compress_default((char *)input, (char *)compressed, N,
                                      sizeof compressed);
      if (size <= 0)
        abort();
      length = size;
    }
  }
  clock_t middle = clock();
  for (int i = 0; i < repeats; ++i) {
#ifdef PAIR_CODECS
    if (z == 2) {
      if (ZSTD_decompress(restored, N, compressed, length) != N)
        abort();
    } else
#endif
    if (z) {
      unsigned long out = N;
      if (uncompress(restored, &out, compressed, length) != Z_OK || out != N)
        abort();
    } else if (LZ4_decompress_safe((char *)compressed, (char *)restored,
                                   (int)length, N) != N)
      abort();
  }
  clock_t finish = clock();
  if (memcmp(input, restored, N))
    abort();
  double scale = 1e6 / CLOCKS_PER_SEC / repeats;
  printf("%.3f %.3f\n", scale * (middle - start), scale * (finish - middle));
}

int main(int argc, char **argv) {
  int repeats = argc > 1 ? atoi(argv[1]) : 0;
  uint32_t seed = 42;
  int sizes[] = {0, 1, 3, 8, 12, 13, 31, 255, 256, 4095, 8192, 32769, 65535, N};
  for (int kind = 0; kind < 3; kind++) {
    for (int j = 0; j < N; j++) {
      seed = 1664525u * seed + 1013904223u;
      input[j] = kind == 0     ? 0
                 : kind == 1   ? seed >> 24
                 : j % 53 == 0 ? seed >> 24
                               : j % 127;
    }
#ifdef CODEC_STDIN
    // Replace just the timed input. Keep zero and random stream checks.
    if (kind == 2 && (fread(input, 1, N, stdin) != N || getchar() != EOF || ferror(stdin)))
      return 2;
#endif
    if (!repeats) {
      for (unsigned i = 0; i < sizeof sizes / sizeof *sizes; i++)
        for (int z = 0; z < codecs; z++)
          roundtrip(z, sizes[i], 1);
      unsigned long crc = crc32(0, input, N);
      fwrite(&crc, sizeof crc, 1, stdout);
    }
  }
  if (repeats)
    for (int z = 0; z < codecs; z++) {
#ifdef PAIR_CODECS
      repeats = (z == 1 ? 12 : 256) / (N / 65536);
#endif
      roundtrip(z, N, 0);
      if (argc == 3 && !strcmp(argv[2], "--phases")) {
        phases(z, repeats);
        continue;
      }
      clock_t start = clock();
      for (int i = 0; i < repeats; i++)
        roundtrip(z, N, 0);
      printf("%.3f\n", 1e6 * (clock() - start) / CLOCKS_PER_SEC / repeats);
      if (argc == 3 && !strcmp(argv[2], "--lz4-only"))
        break;
    }
  return ferror(stdout);
}
