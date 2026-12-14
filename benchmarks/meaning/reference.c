/* Independent Clang inputs, in the order used by run.py. */
typedef unsigned long U;
U ref_gcd(U a, U b) {
  while (b) {
    U t = a % b;
    a = b;
    b = t;
  }
  return a;
}
U ref_clamp(U x, U lo, U hi) {
  if (x < lo)
    return lo;
  return x > hi ? hi : x;
}
U ref_mix(U x, U y) { return ((x >> 29) ^ y) * 0x9e3779b97f4a7c15UL + x; }
U ref_sum(U x, U n) {
  n &= 15;
  while (n)
    x += n--;
  return x;
}
U ref_pressure(U a, U b, U c, U d, U e, U f) {
  U p = a + b, q = c - d, r = e ^ f, s = p * q, t = s + r, u = t & b;
  return (d ? u / d : ~0UL) + c;
}
