/* Scalar oracle, whole-object frame checks and symmetric dispatch. */
typedef unsigned long U;
typedef unsigned char B;
#include "linux.h"
#include "systems_cases.h"
typedef B *(*Kernel)(B *, const B *, U);
#define DECL(name) extern B *gen_##name(B *, const B *, U), *ref_##name(B *, const B *, U)
DECL(copy);
DECL(move);
DECL(parity);
static Kernel pairs[][2] = {{gen_copy, ref_copy}, {gen_move, ref_move}, {gen_parity, ref_parity}};
#if TRIALS == 0
extern B *extra0(B *, const B *, U), *extra1(B *, const B *, U), *extra2(B *, const B *, U),
    *extra3(B *, const B *, U), *extra4(B *, const B *, U);
static Kernel extra[] = {extra0, extra1, extra2, extra3, extra4};
#endif
static B seed[8448], actual[8448];
static int verify(int f, U d, U s, U n) {
  for (int side = 0; side < 2; side++) {
    for (U i = 0; i < sizeof seed; i++)
      actual[i] = seed[i];
    if (pairs[f][side](actual + d, actual + s, n) != actual + d)
      return 1;
    for (U i = 0; i < sizeof seed; i++) {
      B expected = seed[i];
      if (i >= d && i < d + n)
        expected = (f == 2 ? expected : 0) ^ seed[s + i - d];
      if (actual[i] != expected) {
        output(f);
        output(d);
        output(s);
        output(n);
        output(i);
        output(side);
        return 2;
      }
    }
  }
  return 0;
}
__attribute__((noinline)) static U bench(Kernel fn, U d, U s, U n, U reps) {
  for (U i = 0; i < sizeof seed; i++)
    actual[i] = seed[i];
  U start = now();
  for (U j = 0; j < reps; j++)
    fn(actual + d, actual + s, n);
  return now() - start;
}
int main(void) {
  for (U i = 0; i < sizeof seed; i++)
    seed[i] = (B)random64();
#if TRIALS == 0
  // Check the other five map/alias combinations against snapshot bytes.
  for (int f = 0; f < 5; f++)
    for (U n = 0; n <= 129; n++) {
      U d = 65, s = f < 2 ? (n % 2 ? 64 : 66) : 257;
      for (U i = 0; i < sizeof seed; i++)
        actual[i] = seed[i];
      if (extra[f](actual + d, actual + s, n) != actual + d)
        return 3;
      for (U i = 0; i < sizeof seed; i++) {
        B a = seed[i];
        if (i >= d && i < d + n) {
          B b = seed[s + i - d];
          a = f == 4 ? a ^ b : (f % 2 ? a | b : a & b);
        }
        if (a != actual[i])
          return 4;
      }
    }
#endif
  for (int f = 0; f < 3; f++) {
    for (U i = 0; i < 256; i++) {
      U n = random64() % 4097;
      U d = random64() % (sizeof seed - n + 1), s = random64() % (sizeof seed - n + 1);
      if (!f) {
        d = i % 32;
        s = 4224 + i % 16;
      }
      if (verify(f, d, s, n))
        return 1;
    }
    for (U i = 0; i < sizeof lengths / sizeof *lengths; i++) {
      U n = lengths[i];
      for (U j = 0; j < sizeof layouts / sizeof *layouts; j++) {
        U d = layouts[j][0], s = layouts[j][1];
        if (!f && d < s + n && s < d + n)
          continue;
        if (verify(f, d, s, n))
          return 2;
        U reps = 1024 + 1048576 / (n + 32);
        output(f);
        output(d);
        output(s);
        output(n);
        output(reps);
        for (int t = 0; t < TRIALS; t++) {
          U a = bench(pairs[f][t & 1], d, s, n, reps);
          U b = bench(pairs[f][!(t & 1)], d, s, n, reps);
          output(t & 1 ? b : a);
          output(t & 1 ? a : b);
        }
      }
    }
  }
  return 0;
}
