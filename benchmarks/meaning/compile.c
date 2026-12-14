/* Host-side selection benchmark and batch writer for differential testing. */
#include "function.h"
#include <time.h>
int main(int argc, char **argv) {
  if (argc != 4 && argc != 5)
    return 1;
  int target = atoi(argv[1]), repeat = atoi(argv[2]);
  int mode = argc == 5 ? atoi(argv[4]) : MF_SPEED;
  if (mode < MF_SPEED || mode > MF_THROUGHPUT)
    return 1;
  FILE *out = fopen(argv[3], "wb");
  if (!out || target < 0 || target > 2)
    return 1;
  char source[65537];
  unsigned char code[M_BYTES];
  MProgram f;
  /* Compare compact and traced emission outside the timing loop. */
  FILE *log = tmpfile();
  if (!log)
    return 1;
  while (fgets(source, sizeof source, stdin)) {
    size_t len = strlen(source);
    for (size_t i = 0; i < len; i++)
      if (source[i] == '@')
        source[i] = '\n';
    if (m_parse(source, &f))
      return 1;
    size_t bytes = fm_emit_ranked(&f, (enum MTarget)target, code, NULL, (enum MRank)mode);
    unsigned char traced[M_BYTES];
    rewind(log);
    size_t check = fm_emit_ranked(&f, (enum MTarget)target, traced, log, (enum MRank)mode);
    if (check != bytes || memcmp(traced, code, bytes)) {
      fprintf(stderr, "trace changed emitted bytes for %s\n", source);
      return 1;
    }
    if (fwrite(code, 1, bytes, out) != bytes)
      return 1;
    printf("%zu", bytes);
    if (repeat) {
      volatile size_t sum = 0;
      clock_t start = clock();
      for (int k = 0; k < repeat; k++)
        sum += fm_emit_ranked(&f, (enum MTarget)target, code, NULL, (enum MRank)mode);
      clock_t mid = clock();
      for (int k = 0; k < repeat; k++) {
        if (m_parse(source, &f))
          return 1;
        sum += fm_emit_ranked(&f, (enum MTarget)target, code, NULL, (enum MRank)mode);
      }
      clock_t end = clock();
      double ns = 1e9 / CLOCKS_PER_SEC / repeat;
      printf(" %.1f %.1f", (mid - start) * ns, (end - mid) * ns);
    }
    putchar('\n');
  }
  fclose(log);
  return fclose(out) != 0;
}
