typedef unsigned long U;
#include "../linux.h"
typedef U (*Fn)(U, U);
#define ROW(f) extern U f(U, U), gen_##f(U, U), keep_##f(U, U)
ROW(splitmix);
ROW(murmur);
ROW(lcm);
ROW(xxh8);
ROW(fnv4);
ROW(cantor);
ROW(collatz);
ROW(crcsteps);
ROW(tent);
ROW(xtime);
ROW(scramble);
ROW(bounce);
ROW(zig);
ROW(drift);
ROW(stridepick);
ROW(foldbits);
extern U gen_far(U);
extern U gen_abi(U, U, U, U, U, U);
static Fn rows[][3] = {{gen_splitmix, splitmix, keep_splitmix},
                       {gen_murmur, murmur, keep_murmur},
                       {gen_lcm, lcm, keep_lcm},
                       {gen_xxh8, xxh8, keep_xxh8},
                       {gen_fnv4, fnv4, keep_fnv4},
                       {gen_cantor, cantor, keep_cantor},
                       {gen_collatz, collatz, keep_collatz},
                       {gen_crcsteps, crcsteps, keep_crcsteps},
                       {gen_tent, tent, keep_tent},
                       {gen_xtime, xtime, keep_xtime},
                       {gen_scramble, scramble, keep_scramble},
                       {gen_bounce, bounce, keep_bounce},
                       {gen_zig, zig, keep_zig},
                       {gen_drift, drift, keep_drift},
                       {gen_stridepick, stridepick, keep_stridepick},
                       {gen_foldbits, foldbits, keep_foldbits}};
static U weight(U a, U b, U c, U d, U e, U f) {
  return ((((a * 3 + b) * 3 + c) * 3 + d) * 3 + e) * 3 + f;
}
static volatile U sink;
static U x[1024], y[1024];
int main(void) {
  for (int i = 0; i < 1024; i++) {
    U a = x[i] = i < 4 ? i / 2 : random64(), b = y[i] = i < 4 ? i % 2 : random64();
    U c = random64(), d = random64(), e = random64(), f = random64(), temp = a / 3;
    if (gen_far(a) != a + 1402)
      return 11;
    U result = gen_abi(a, b, c, d, e, f);
    for (int j = 0; j < 2; j++)
      a = weight(temp, weight(f, e, d, c, b, a), d, a, a, c);
    if (result != a + b)
      return 10;
  }
  for (unsigned k = 0; k < sizeof rows / sizeof rows[0]; k++) {
    for (int i = 0; i < 1024; i++) {
      U want = rows[k][1](x[i], y[i]);
      if (rows[k][0](x[i], y[i]) != want || rows[k][2](x[i], y[i]) != want)
        return 20 + k;
    }
    for (int t = 0; t < TRIALS; t++) {
      U elapsed[3];
      for (int j = 0; j < 3; j++) {
        int col = (j + t) % 3;
        Fn fn = rows[k][col];
        U sum = 0, start = now();
        for (int i = 0; i < 32768; i++)
          sum += fn(x[i & 1023], y[i & 1023]);
        sink = sum;
        elapsed[col] = now() - start;
      }
      for (int j = 0; j < 3; j++)
        output(elapsed[j]);
    }
  }
  return 0;
}
