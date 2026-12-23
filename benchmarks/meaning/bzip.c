// Exercise the unmodified BZ_NO_STDIO library. Time only the buffer API.
#include <bzlib.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

void bz_internal_error(int code) {
  fprintf(stderr, "bzip2 internal error %d\n", code);
  abort();
}

static char input[1000000], packed[1020000], output[1000000];

int main(int argc, char **argv) {
  if (argc != 3)
    return 1;
  int level = atoi(argv[1]), reps = atoi(argv[2]);
  unsigned size = fread(input, 1, sizeof input, stdin);
  if (!size || !feof(stdin) || reps < 1)
    return 2;
  struct timespec start, end;
  clock_gettime(CLOCK_MONOTONIC, &start);
  unsigned n = 0;
  for (int i = 0; i < reps; ++i) {
    n = sizeof packed;
    unsigned len = sizeof output;
    if (BZ2_bzBuffToBuffCompress(packed, &n, input, size, level, 0, 30) ||
        BZ2_bzBuffToBuffDecompress(output, &len, packed, n, 0, 0) || len != size ||
        memcmp(output, input, size))
      return 3;
  }
  clock_gettime(CLOCK_MONOTONIC, &end);
  if (reps == 1)
    return fwrite(packed, 1, n, stdout) != n;
  printf("%.3f\n", ((end.tv_sec - start.tv_sec) * 1e6 +
                    (end.tv_nsec - start.tv_nsec) / 1e3) / reps);
  return 0;
}
