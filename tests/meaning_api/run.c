#include "../../benchmarks/meaning/calls/ref.c"
extern U hash8(U, U);
#include "../../benchmarks/meaning/linux.h"
extern U loop(U, U), limit(void), consume(unsigned char *, U);
extern unsigned char *apply(unsigned char *, const unsigned char *, U);
int main(void) {
  if (limit() != ~0UL)
    return 1;
  for (int i = 0; i < 1024; i++) {
    U x = i ? random64() : ~0UL, n = i ? random64() % 32 : 3, y = x;
    U seed = random64();
    if (hash8(x, seed) != xxh8(x, seed))
      return 7;
    for (U k = 0; k < n; k++)
      y = y ? y + 1 : 7;
    if (loop(x, n) != y)
      return 2;
    unsigned char a[32], b[32], c[32];
    for (int k = 0; k < 32; k++) {
      a[k] = c[k] = (unsigned char)random64();
      b[k] = (unsigned char)random64();
    }
    if (consume(a, n))
      return 3;
    for (int k = 0; k < 32; k++)
      if (a[k] != c[k])
        return 4;
    if (apply(a, b, n) != a)
      return 5;
    for (U k = 0; k < 32; k++)
      if (a[k] != (c[k] ^ (k < n ? b[k] : 0)))
        return 6;
  }
  return 0;
}
