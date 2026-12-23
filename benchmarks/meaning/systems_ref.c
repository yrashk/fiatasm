/* Frozen freestanding Clang references. No system libc is linked. */
typedef unsigned char B;
typedef unsigned long U;
B *ref_copy(B *restrict d, const B *restrict s, U n) {
  for (U i = 0; i < n; i++)
    d[i] = s[i];
  return d;
}
B *ref_move(B *d, const B *s, U n) {
  if ((U)d - (U)s < n) {
    while (n) {
      --n;
      d[n] = s[n];
    }
  } else {
    for (U i = 0; i < n; i++)
      d[i] = s[i];
  }
  return d;
}
/* XOR a source into a parity shard. Overlaps read the original bytes. */
B *ref_parity(B *d, const B *s, U n) {
  if ((U)d - (U)s < n) {
    while (n) {
      --n;
      d[n] ^= s[n];
    }
  } else {
    for (U i = 0; i < n; i++)
      d[i] ^= s[i];
  }
  return d;
}
