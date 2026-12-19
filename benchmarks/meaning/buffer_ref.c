/* Independent C comparison for the buffer kernels. Little-endian targets. */
typedef unsigned long U;
typedef unsigned char B;
#define P1 11400714785074694791UL
#define P2 14029467366897019727UL
#define P3 1609587929392839161UL
#define P4 9650029242287828579UL
#define P5 2870177450012600261UL
static U read8(B *p) {
  U v;
  __builtin_memcpy(&v, p, 8);
  return v;
}
static U rol(U x, int n) { return (x << n) | (x >> (64 - n)); }
static U round64(U h, U x) { return rol(h + x * P2, 31) * P1; }
U ref_xxh64(B *p, U n, U seed) {
  U h;
  if (n < 32)
    h = seed + P5;
  else {
    U acc[] = {seed + P1 + P2, seed + P2, seed, seed - P1};
    for (U i = 0; i < n / 32; i++, p += 32)
      for (int j = 0; j < 4; j++)
        acc[j] = round64(acc[j], read8(p + j * 8));
    h = rol(acc[0], 1) + rol(acc[1], 7) + rol(acc[2], 12) + rol(acc[3], 18);
    for (int j = 0; j < 4; j++)
      h = (h ^ round64(0, acc[j])) * P1 + P4;
  }
  h += n;
  for (U j = 0; j < (n % 32) / 8; j++, p += 8)
    h = rol(h ^ round64(0, read8(p)), 27) * P1 + P4;
  if (n & 4) {
    unsigned x;
    __builtin_memcpy(&x, p, 4);
    p += 4;
    h = rol(h ^ (P1 * x), 23) * P2 + P3;
  }
  for (U i = 0; i < (n & 3); i++)
    h = rol(h ^ (P5 * p[i]), 11) * P1;
  h = (h ^ (h >> 33)) * P2;
  h = (h ^ (h >> 29)) * P3;
  return h ^ (h >> 32);
}
U ref_xor_words(B *p, U n, U key) {
  while (n >= 8) {
    U x = read8(p) ^ key;
    __builtin_memcpy(p, &x, 8);
    p += 8;
    n -= 8;
  }
  while (n--)
    *p++ ^= (B)key;
  return 0;
}
