typedef unsigned long U;
typedef unsigned char B;
#include "linux.h"
typedef U Fn(B *, U, U);
extern Fn gen_xxh64, ref_xxh64, gen_xor_words, ref_xor_words;
#ifdef __x86_64__
#define MPROTECT 10
#else
#define MPROTECT 226
#endif
#include "settings.h"
#if !TRIALS
#include "probes.h"
#endif
static B pages[3 * 4096] __attribute__((aligned(4096)));
static B expected[4096];
static volatile U sink;
static Fn *const functions[2][2] = {{gen_xxh64, ref_xxh64}, {gen_xor_words, ref_xor_words}};
__attribute__((noinline)) static U time_kernel(Fn *fn, B *p, U len, U count) {
  U start = now(), sum = 0;
  for (U k = 0; k < count; k++)
    sum += fn(p, len, k);
  sink = sum;
  return now() - start;
}
int main(void) {
  B *data = pages + 4096;
  if (invoke(MPROTECT, (long)pages, 4096, 0) || invoke(MPROTECT, (long)(data + 4096), 4096, 0))
    return 2;
#if !TRIALS
  int err = probe(data);
  if (err) {
    output(err);
    return 6;
  }
#endif
  for (U k = 0; k < CASES + 516; k++) {
    U n = k < 516 ? k / 2 : random64() % 4097, off = k & 1 ? 4096 - n : 0, seed = random64();
    for (U i = 0; i < 4096; i++)
      data[i] = expected[i] = (B)random64();
    for (int j = 0; j < 2; j++) {
      U a = functions[j][0](data + off, n, seed);
      U b = functions[j][1](expected + off, n, seed);
      if (a != b) {
        output(k);
        output(n);
        output(j);
        output(a);
        output(b);
        return 3;
      }
      for (int i = 0; i < 4096; i++)
        if (data[i] != expected[i]) {
          output(k);
          output(n);
          output(j);
          output(i);
          return 4;
        }
    }
  }
  if (!TRIALS)
    return 0;
  const U sizes[] = {0, 1, 7, 8, 15, 31, 32, 33, 64, 256, 1024, 4096};
  for (int fn = 0; fn < 2; fn++)
    for (U j = 0; j < sizeof sizes / sizeof *sizes; j++) {
      U n = sizes[j], count = 1048576 / (n + 32);
      for (int t = 0; t < TRIALS; t++) {
        U time[2], check[2];
        for (int i = 0; i < 2; i++) {
          int side = (i + t) & 1;
          time[side] = time_kernel(functions[fn][side], data, n, count);
          check[side] = sink;
        }
        if (check[0] != check[1])
          return 5;
        output(fn);
        output(n);
        output(count);
        output(time[0]);
        output(time[1]);
      }
    }
  return 0;
}
