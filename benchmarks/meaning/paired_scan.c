// Compile the scan alone to scalar bitcode. Link the driver separately.
#include <stdint.h>
#ifdef SCAN_DRIVER
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>

extern size_t scan(const uint64_t *, const uint64_t *, size_t);

int main(void) {
  size_t bytes = sysconf(_SC_PAGESIZE);
  uint64_t *a = mmap(NULL, bytes * 2, PROT_READ | PROT_WRITE,
                     MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
  uint64_t *b = calloc(1, bytes);
  if (!b || a == MAP_FAILED || mprotect((char *)a + bytes, bytes, PROT_NONE))
    abort();
  size_t n = bytes / sizeof(*a);
  for (size_t count = 0; count <= n; ++count) {
    for (size_t pos = 0; pos <= count; ++pos) {
      if (pos < count)
        b[pos] = 1;
      if (scan(a + n - count, b, count) != pos)
        abort();
      if (pos < count)
        b[pos] = 0;
    }
  }
  clock_t start = clock();
  size_t sum = 0;
  for (int i = 0; i < 100000; ++i)
    sum += scan(a, b, n);
  if (sum != 100000 * n)
    abort();
  printf("%.3f\n", 1e9 * (clock() - start) / CLOCKS_PER_SEC / 100000);
  return 0;
}
#else
#include <stddef.h>
size_t scan(const uint64_t *a, const uint64_t *b, size_t n) {
  size_t i = 0;
  while (i < n && a[i] == b[i])
    ++i;
  return i;
}
#endif
