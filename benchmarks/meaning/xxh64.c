/* XXH64 short inputs, little endian. Each function includes the full finalizer. */
typedef unsigned long U;
#ifdef REFERENCE
static U rotate(U x, int n) { return (x << n) | (x >> (64 - n)); }
static U hash(U seed, U *p, int n) {
  U h = seed + 2870177450012600261UL + 8 * n;
  for (int i = 0; i < n; i++) {
    h ^= rotate(p[i] * 14029467366897019727UL, 31) * 11400714785074694791UL;
    h = rotate(h, 27) * 11400714785074694791UL + 9650029242287828579UL;
  }
  h = (h ^ (h >> 33)) * 14029467366897019727UL;
  h = (h ^ (h >> 29)) * 1609587929392839161UL;
  return h ^ (h >> 32);
}
U ref1(U s, U a) { return hash(s, &a, 1); }
U ref2(U s, U a, U b) { return hash(s, (U[]){a, b}, 2); }
U ref3(U s, U a, U b, U c) { return hash(s, (U[]){a, b, c}, 3); }
#else
#include <stdio.h>
#include <time.h>
extern U XXH64(const void *, U, U);
typedef U F1(U, U), F2(U, U, U), F3(U, U, U, U);
extern F1 gen1, ref1;
extern F2 gen2, ref2;
extern F3 gen3, ref3;
static U data[4096][4];
static U now(void) {
  struct timespec t;
  clock_gettime(CLOCK_PROCESS_CPUTIME_ID, &t);
  return t.tv_sec * 1000000000UL + t.tv_nsec;
}
static volatile U sink;
__attribute__((noinline, noclone)) static double bench(F1 *a, F2 *b, F3 *c) {
  U start = now(), sum = 0;
  for (int i = 0; i < 524288; i++) {
    U *p = data[i & 4095];
    sum += a(p[0], p[1]) + b(p[0], p[1], p[2]) + c(p[0], p[1], p[2], p[3]);
  }
  sink = sum;
  return (now() - start) / 524288.;
}
int main(void) {
  U seed = 1;
  for (int i = 0; i < 4096; i++) {
    U *p = data[i];
    for (int k = 0; k < 4; k++) {
      seed ^= seed << 13;
      seed ^= seed >> 7;
      seed ^= seed << 17;
      p[k] = i < 2 ? 0UL - i : seed;
    }
    U a = XXH64(p + 1, 8, p[0]), b = XXH64(p + 1, 16, p[0]), c = XXH64(p + 1, 24, p[0]);
    if (a != gen1(p[0], p[1]) || b != gen2(p[0], p[1], p[2]) || c != gen3(p[0], p[1], p[2], p[3]) ||
        a != ref1(p[0], p[1]) || b != ref2(p[0], p[1], p[2]) || c != ref3(p[0], p[1], p[2], p[3]))
      return 1;
  }
  for (int k = 0; k < 11; k++) {
    double t[2];
    for (int j = 0; j < 2; j++) {
      int side = (j + k) & 1;
      t[side] = side ? bench(ref1, ref2, ref3) : bench(gen1, gen2, gen3);
    }
    printf("%.3f %.3f\n", t[0], t[1]);
  }
}
#endif
