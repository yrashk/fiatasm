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
