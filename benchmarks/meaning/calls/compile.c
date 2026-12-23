#include "function.h"
#include <time.h>
int main(int argc, char **argv) {
  if (argc != 6)
    return 1;
  int t = atoi(argv[1]), n = atoi(argv[2]);
  int policy = atoi(argv[5]);
  if (policy < 0 || policy > 11)
    return 1;
  unsigned prior = MF_INLINE | MF_ALLOCATE;
  unsigned all = prior | MF_DIAMOND | MF_SELECT | MF_LATCH;
  unsigned r24 = all | MF_FACTOR | MF_PAIR;
  unsigned variants[] = {0,
                         MF_INLINE,
                         MF_ALLOCATE,
                         r24 | MF_LEAF | MF_CHAIN,
                         r24 | MF_LEAF | MF_CHAIN,
                         prior | MF_DIAMOND,
                         prior | MF_DIAMOND | MF_SELECT,
                         prior,
                         all | MF_FACTOR,
                         all | MF_PAIR | MF_FORCE_PAIR,
                         r24 | MF_LEAF,
                         r24 | MF_CHAIN};
  unsigned flags = variants[policy];
  enum MRank rank = policy == 4 ? MF_SIZE : MF_SPEED;
  char *src = m_read(argv[3]);
  MModule m;
  unsigned char out[M_MODULE_BYTES];
  if (!src || t < 0 || t > 2 || n < 1 || m_parse_module(src, &m))
    return 1;
  size_t bytes = fm_emit_module_opts(&m, t, out, NULL, rank, flags);
  static unsigned char check[M_MODULE_BYTES];
  FILE *log = tmpfile();
  if (!log || fm_emit_module_opts(&m, t, check, log, rank, flags) != bytes ||
      memcmp(out, check, bytes))
    return 1;
  fclose(log);
  if (rank == MF_SIZE && bytes > fm_emit_module_opts(&m, t, check, NULL, rank, 0))
    return 1;
  clock_t start = clock();
  for (int k = 0; k < n; k++)
    if (fm_emit_module_opts(&m, t, out, NULL, rank, flags) != bytes)
      return 1;
  clock_t mid = clock();
  for (int k = 0; k < n; k++)
    if (m_parse_module(src, &m) || fm_emit_module_opts(&m, t, out, NULL, rank, flags) != bytes)
      return 1;
  clock_t end = clock();
  free(src);
  double ns = 1e9 / CLOCKS_PER_SEC / n;
  printf("%d %.1f %.1f\n", m.count, (mid - start) * ns, (end - mid) * ns);
  FILE *f = fopen(argv[4], "wb");
  return !f || fwrite(out, 1, bytes, f) != bytes || fclose(f);
}
