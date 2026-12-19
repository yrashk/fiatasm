/* Offline only. Use the normal allocator on the generated, proved leaves.
 * Each fragment takes scratch operands, leaves its result in the accumulator
 * and preserves all graph homes. It has neither a return nor a call. */
#include "function.c"

int main(void) {
  int sizes[DAG_COUNT][3] = {{0}};
  for (int i = 0; i < DAG_COUNT; i++) {
    for (int t = 0; t < 3; t++) {
      const DagCover *c = &dag_ops[i].cover[t];
      if (c->count < 20)
        continue;
      fp_dag_node nodes[DAG_PARTS];
      Byte bytes[64 * DAG_PARTS + 128];
      if (c->count > DAG_PARTS)
        return 1;
      for (int j = 0; j < c->count; j++) {
        fp_dag_node v = dag_parts[c->offset + j];
        /* Local input 2 is the first temporary. Graph input 2 is reserved. */
        v.a += v.a >= 2;
        v.b += v.b >= 2;
        nodes[j] = v;
      }
      size_t n =
          dag_flat(nodes, c->count, (enum fp_target)t, bytes, sizeof bytes, dag_ops[i].arity);
      if (!n || n > 64 * DAG_PARTS - 128)
        return 1;
      sizes[i][t] = (int)n;
      printf("static const Byte fragment_%d_%d[] = {\n", i, t);
      for (size_t k = 0; k < n; k++)
        printf("%u,%s", (unsigned)bytes[k], k % 24 == 23 ? "\n" : "");
      puts("};");
    }
  }
  puts("static const DagFragment dag_fragments[sizeof dag_ops / sizeof *dag_ops][3] = {");
  for (int i = 0; i < DAG_COUNT; i++) {
    printf("  {");
    for (int t = 0; t < 3; t++) {
      if (sizes[i][t])
        printf("{%d,fragment_%d_%d},", sizes[i][t], i, t);
      else
        printf("{0,0},");
    }
    puts("},");
  }
  puts("};");
  return 0;
}
