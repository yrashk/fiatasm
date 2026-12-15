typedef unsigned long U;
#ifdef KEEP
#define HELPER static __attribute__((noinline))
#else
#define HELPER static
#endif

HELPER U mix(U x) {
  x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9UL;
  x = (x ^ (x >> 27)) * 0x94d049bb133111ebUL;
  return x ^ (x >> 31);
}
U splitmix(U seed, U index) {
  seed += index * 0x9e3779b97f4a7c15UL;
  return mix(seed) ^ mix(seed + 0x9e3779b97f4a7c15UL);
}

HELPER U fmix(U h) {
  h = (h ^ (h >> 33)) * 0xff51afd7ed558ccdUL;
  h = (h ^ (h >> 33)) * 0xc4ceb9fe1a85ec53UL;
  return h ^ (h >> 33);
}
U murmur(U a, U b) {
  a += b;
  b += a;
  return fmix(a) + fmix(b);
}

HELPER U gcd(U a, U b) {
  while (b) {
    U t = a % b;
    a = b;
    b = t;
  }
  return a;
}
HELPER U pair(U a, U b) { return a ? a / gcd(a, b) * b : 0; }
U lcm(U a, U b) { return pair(pair(a, b), 60); }

HELPER U lane(U x) {
  x *= 14029467366897019727UL;
  return ((x << 31) | (x >> 33)) * 11400714785074694791UL;
}
HELPER U avalanche(U h) {
  h = (h ^ (h >> 33)) * 14029467366897019727UL;
  h = (h ^ (h >> 29)) * 1609587929392839161UL;
  return h ^ (h >> 32);
}
U xxh8(U word, U seed) {
  U h = (seed + 2870177450012600261UL + 8) ^ lane(word);
  return avalanche(((h << 27) | (h >> 37)) * 11400714785074694791UL + 9650029242287828579UL);
}

HELPER U update(U h, U x) { return (h ^ (x & 255)) * 1099511628211UL; }
U fnv4(U h, U word) {
  for (int i = 0; i < 4; i++)
    h = update(h, word >> (8 * i));
  return h;
}

HELPER U triangular(U n) { return (n * (n + 1)) >> 1; }
HELPER U pair32(U x, U y) { return triangular(x + y) + y; }
U cantor(U x, U y) { return pair32(x & 2147483647, y & 2147483647); }

HELPER U step(U n) { return (n & 1) ? 3 * n + 1 : n >> 1; }
U collatz(U n, U count) {
  for (U i = count & 15; i; i--)
    n = step(n);
  return n;
}

HELPER U advance_crc(U x) { return (x >> 1) ^ ((x & 1) ? 40961 : 0); }
U crcsteps(U x, U n) {
  for (U i = n & 31; i; i--)
    x = advance_crc(x);
  return x;
}

HELPER U iterate(U x) { return x < 128 ? 2 * x : 2 * (255 - x); }
U tent(U x, U n) {
  x &= 255;
  for (U i = n & 15; i; i--)
    x = iterate(x);
  return x;
}

HELPER U double_byte(U x) { return (x << 1) ^ ((x & 128) ? 27 : 0); }
U xtime(U x, U n) {
  for (U i = n & 7; i; i--)
    x = double_byte(x);
  return x & 255;
}
HELPER U scramble_step(U x) { return (x << 3) ^ ((x & 8) ? 101 : 0); }
U scramble(U x, U n) {
  n &= 15;
  while (n--)
    x = scramble_step(x);
  return x;
}
HELPER U bounce_step(U x) { return (x > 1024 ? x - 512 : x) >> 2; }
U bounce(U x, U n) {
  n &= 31;
  while (n--)
    x = bounce_step(x);
  return x;
}
HELPER U zig_step(U x) { return x < 37 ? x + 91 : x >> 1; }
U zig(U x, U n) {
  n &= 7;
  while (n--)
    x = zig_step(x);
  return x;
}
HELPER U drift_step(U x) { return (x >= 3000 ? x - 1777 : x) >> 1; }
U drift(U x, U n) {
  n &= 31;
  while (n--)
    x = drift_step(x);
  return x;
}
HELPER U stridepick_step(U x) { return x < 256 ? x * 5 - 333 : x + 783; }
U stridepick(U x, U n) {
  n &= 15;
  while (n--)
    x = stridepick_step(x);
  return x;
}
HELPER U foldbits_step(U x) { return x > 65535 ? (x ^ 1365) ^ 255 : x >> 3; }
U foldbits(U x, U n) {
  n &= 7;
  while (n--)
    x = foldbits_step(x);
  return x;
}
