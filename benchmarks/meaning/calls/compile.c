#include "function.h"
#include <time.h>
int main(int argc, char **argv) {
  if (argc != 5)
    return 1;
  int t = atoi(argv[1]), n = atoi(argv[2]);
  char *src = m_read(argv[3]);
  MModule m;
  unsigned char out[M_MODULE_BYTES];
  if (!src || t < 0 || t > 2 || n < 1 || m_parse_module(src, &m))
    return 1;
  size_t bytes = fm_emit_module(&m, t, out, NULL, MF_SPEED);
  clock_t start = clock();
  for (int k = 0; k < n; k++)
    if (fm_emit_module(&m, t, out, NULL, MF_SPEED) != bytes)
      return 1;
  clock_t mid = clock();
  for (int k = 0; k < n; k++)
    if (m_parse_module(src, &m) || fm_emit_module(&m, t, out, NULL, MF_SPEED) != bytes)
      return 1;
  clock_t end = clock();
  free(src);
  double ns = 1e9 / CLOCKS_PER_SEC / n;
  printf("%d %.1f %.1f\n", m.count, (mid - start) * ns, (end - mid) * ns);
  FILE *f = fopen(argv[4], "wb");
  return !f || fwrite(out, 1, bytes, f) != bytes || fclose(f);
}
