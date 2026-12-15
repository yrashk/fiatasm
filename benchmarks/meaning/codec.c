// The driver is linked once per compiler. Neither codec comes from a system
// library.
#include "lz4.h"
#include "zlib.h"
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

enum { N = 65536 };
static unsigned char input[N], compressed[2 * N], restored[N];

static void roundtrip(int z, int n, int record) {
  unsigned long length = sizeof compressed, out = sizeof restored;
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
    if (!repeats) {
      for (unsigned i = 0; i < sizeof sizes / sizeof *sizes; i++)
        for (int z = 0; z < 2; z++)
          roundtrip(z, sizes[i], 1);
      unsigned long crc = crc32(0, input, N);
      fwrite(&crc, sizeof crc, 1, stdout);
    }
  }
  if (repeats)
    for (int z = 0; z < 2; z++) {
      roundtrip(z, N, 0);
      clock_t start = clock();
      for (int i = 0; i < repeats; i++)
        roundtrip(z, N, 0);
      printf("%.3f\n", 1e6 * (clock() - start) / CLOCKS_PER_SEC / repeats);
    }
  return ferror(stdout);
}
