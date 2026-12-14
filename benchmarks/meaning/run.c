/* Freestanding Linux harness. No target libc or target linker scripts required. */
typedef unsigned long U;
typedef U (*Leaf)(U, U, U, U, U, U);
extern const Leaf functions[];
extern const U vectors[][7];
extern const U count;
#include "decl.h"
#include "linux.h"
static U input[1024][6];
static volatile U sink;
__attribute__((noinline)) static U bench(int fn, int side, int n) {
  U t = now(), acc = 0;
  for (int i = 0; i < n; i++) {
    U *p = input[i & 1023];
    acc += call(fn, side, p);
  }
  sink = acc;
  return now() - t;
}
int main(void) {
  for (U i = 0; i < count; i++) {
    const U *p = vectors[i];
    U actual = functions[i](p[0], p[1], p[2], p[3], p[4], p[5]);
    if (actual != p[6]) {
      output(i);
      output(actual);
      output(p[6]);
      return 1;
    }
  }
  for (int k = 0; k < 1024; k++)
    for (int j = 0; j < 6; j++)
      input[k][j] = k < 8 ? ((k >> (j % 3)) & 1 ? ~0UL : 0) : random64();
  for (int fn = 0; fn < N; fn++) {
    for (int k = 0; k < 1024; k++)
      if (call(fn, 0, input[k]) != call(fn, 1, input[k])) {
        output(fn);
        output(k);
        return 1;
      }
    for (int i = 0; i < 7; i++) {
      U a = bench(fn, i & 1, 65536), checksum = sink;
      U b = bench(fn, !(i & 1), 65536);
      if (checksum != sink)
        return 1;
      output(i & 1 ? b : a);
      output(i & 1 ? a : b);
    }
  }
  return 0;
}
