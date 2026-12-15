/* Freestanding Clang references for the eight-node graphs in dag.c. */
typedef unsigned long U;
#include "linux.h"
typedef U Fn(U, U, U);
extern Fn gen_count, gen_select, gen_divide;

static inline U middle(U a, U y, U z) {
  U b = a + z;
  return ((U)((long)b >> (y & 63)) * a) ^ b;
}
static inline U finish(U a, U y, U z, U f) {
  U c = (U)((long)(a + z) >> (y & 63));
  return (f - c * a) | c;
}
__attribute__((noinline)) U ref_count(U x, U y, U z) {
  U a = x ? __builtin_clzl(x) : 64;
  return finish(a, y, z, __builtin_popcountl(middle(a, y, z)));
}
__attribute__((noinline)) U ref_select(U x, U y, U z) {
  U a = (long)x > (long)y ? x : y;
  U e = middle(a, y, z);
  return finish(a, y, z, e < x ? e : x);
}
__attribute__((noinline)) U ref_divide(U x, U y, U z) {
  U a = y ? x / y : ~0UL;
  U e = middle(a, y, z);
  return finish(a, y, z, x ? e % x : e);
}
static Fn *const pairs[][2] = {
    {ref_count, gen_count}, {ref_select, gen_select}, {ref_divide, gen_divide}};
static U input[1024][3];
static volatile U sink;
__attribute__((noinline)) static U measure(Fn *fn) {
  U total = 0, begin = now();
  for (int i = 0; i < 262144; i++) {
    U *v = input[i & 1023];
    total += fn(v[0], v[1], v[2]);
  }
  sink = total;
  return now() - begin;
}
int main(void) {
  for (int i = 0; i < 1024; i++) {
    input[i][0] = i % 31 ? random64() : 0;
    input[i][1] = i % 17 ? random64() : 0;
    input[i][2] = random64();
  }
  for (int k = 0; k < 3; k++) {
    for (int i = 0; i < 1024; i++) {
      U *v = input[i];
      if (pairs[k][0](v[0], v[1], v[2]) != pairs[k][1](v[0], v[1], v[2]))
        return k + 1;
    }
    for (int r = 0; r < 10; r++) {
      U times[2];
      for (int j = 0; j < 2; j++) {
        int t = (j + r) & 1;
        times[t] = measure(pairs[k][t]);
      }
      if (r) {
        output(times[0]);
        output(times[1]);
      }
    }
  }
  return 0;
}
