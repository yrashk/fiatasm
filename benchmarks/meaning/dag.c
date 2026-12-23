/* Warm C API throughput for a shared, mixed-source DAG. */
#include <fiat/dag.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

int main(int argc, char **argv) {
  static unsigned char out[FP_DAG_BYTES];
  const char *keys[] = {"rv64.andn.reg.reg.reg", "x64.add.reg.reg",     "a64.asrv.reg.reg.reg",
                        "rv64.mul.reg.reg.reg",  "a64.eor.reg.reg.reg", "rv64.sll.reg.reg.reg",
                        "x64.sub.reg.reg",       "rv64.or.reg.reg.reg"};
  fp_dag_node nodes[8] = {{0, 0, 1, 0}, {0, 3, 2, 0}, {0, 4, 1, 0}, {0, 5, 3, 0},
                          {0, 6, 4, 0}, {0, 7, 0, 0}, {0, 8, 6, 0}, {0, 9, 5, 0}};
  if (argc == 2 && !strcmp(argv[1], "imm")) {
    keys[0] = "rv64.addi.reg.reg.imm";
    keys[2] = "rv64.srai.reg.reg.imm";
    keys[3] = "x64.imul.reg.reg.imm";
    keys[5] = "rv64.slli.reg.reg.imm";
    nodes[0].literal = (uint64_t)-1234;
    nodes[2].literal = 17;
    nodes[3].literal = 0x12345;
    nodes[5].literal = 11;
  } else if (argc == 2 && !strcmp(argv[1], "composed")) {
    keys[0] = "rv64.rol.reg.reg.reg";
    keys[5] = "rv64.sh2add.uw.reg.reg.reg";
  } else if (argc == 2 && !strcmp(argv[1], "select")) {
    keys[0] = "rv64.max.reg.reg.reg";
    keys[5] = "a64.umin.reg.reg.reg";
  } else if (argc == 2 && !strcmp(argv[1], "count")) {
    keys[0] = "rv64.clz.reg.reg";
    keys[5] = "rv64.cpop.reg.reg";
  } else if (argc == 2 && !strcmp(argv[1], "divide")) {
    keys[0] = "rv64.divu.reg.reg.reg";
    keys[5] = "rv64.remu.reg.reg.reg";
  } else if (argc != 1)
    return 2;
  for (int i = 0; i < 8; i++)
    nodes[i].op = fp_dag_find(keys[i]);
  puts("target,nodes,lookup,round,ns,bytes");
  for (int round = 0; round < 10; round++)
    for (int t = 0; t < 3; t++)
      for (int n = 1; n <= 8; n *= 2)
        for (int lookup = 0; lookup < 2; lookup++) {
          size_t total = 0;
          int repeat = 50000;
          clock_t before = clock();
          for (int j = 0; j < repeat; j++) {
            if (lookup)
              for (int k = 0; k < n; k++)
                nodes[k].op = fp_dag_find(keys[k]);
            size_t size = fp_dag_emit(nodes, n, (enum fp_target)t, out, sizeof out);
            if (!size)
              return 1;
            total += size;
          }
          double ns = (double)(clock() - before) * 1e9 / CLOCKS_PER_SEC / repeat;
          if (round)
            printf("%d,%d,%d,%d,%.2f,%zu\n", t, n, lookup, round, ns, total / repeat);
        }
}
