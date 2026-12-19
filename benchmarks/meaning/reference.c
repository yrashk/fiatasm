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
U ref_minimum(U a, U b) { return a < b ? a : b; }
U ref_maximum(U a, U b) { return a > b ? a : b; }
U ref_choose(U a, U b, U c, U d) { return a == b ? c : d; }
U ref_pick(U a, U b, U c, U d) { return a <= b ? c : d; }
U ref_mac(U a, U b, U c) { return (a * b) + c; }
U ref_msub(U a, U b, U c) { return c - (a * b); }
U ref_unfused(U a, U b, U c) { return (a * b) - c; }
U ref_sum63(U x, U n) {
  n &= 63;
  while (n) {
    x += n;
    n--;
  }
  return x;
}
U ref_subtract(U x, U n) {
  n &= 63;
  while (n) {
    x -= n;
    n--;
  }
  return x;
}
U ref_stride(U x, U n, U y) {
  n &= 63;
  while (n) {
    x += y;
    n--;
  }
  return x;
}
U ref_toggle(U x, U n, U y) {
  n &= 63;
  while (n) {
    x ^= y;
    n--;
  }
  return x;
}
U ref_fallback(U x, U n) {
  n &= 63;
  while (n) {
    x *= n;
    n--;
  }
  return x;
}
U ref_scale(U x, U y) { return x * 5 + y; }
U ref_parallel(U x, U y, U z) { return x * 5 + (y * z) * y; }
U ref_rolling(U x, U n, U y) {
  n &= 63;
  while (n--)
    x = (x * 9) ^ y;
  return x;
}
