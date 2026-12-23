/* Freestanding timing, diagnostics and deterministic inputs. */
int main(void);
#if defined(__x86_64__)
#define WRITE 1
#define CLOCK 228
#define EXIT 60
static long invoke(long n, long a, long b, long c) {
  __asm__ volatile("syscall" : "+a"(n) : "D"(a), "S"(b), "d"(c) : "rcx", "r11", "memory");
  return n;
}
#else
#define WRITE 64
#define CLOCK 113
#define EXIT 93
#ifdef __aarch64__
#define ARG "x"
#define SYS "x8"
#define CALL "svc 0"
#else
#define ARG "a"
#define SYS "a7"
#define CALL "ecall"
#endif
static long invoke(long n, long a, long b, long c) {
  register long x __asm__(ARG "0") = a, y __asm__(ARG "1") = b, z __asm__(ARG "2") = c,
                              id __asm__(SYS) = n;
  __asm__ volatile(CALL : "+r"(x) : "r"(y), "r"(z), "r"(id) : "memory");
  return x;
}
#endif
static U now(void) {
  U t[2];
  if (invoke(CLOCK, 2, (long)t, 0))
    invoke(EXIT, 2, 0, 0);
  return t[0] * 1000000000 + t[1];
}
static void output(U n) {
  char digits[32];
  int i = 32;
  digits[--i] = '\n';
  do {
    digits[--i] = '0' + n % 10;
    n /= 10;
  } while (n);
  invoke(WRITE, 1, (long)(digits + i), 32 - i);
}
static U random64(void) {
  static U x = 0x3141592653589793UL;
  x ^= x << 13;
  x ^= x >> 7;
  x ^= x << 17;
  return x;
}
__attribute__((noreturn)) void entry(void) {
  invoke(EXIT, main(), 0, 0);
  __builtin_unreachable();
}
#if defined(__x86_64__)
__asm__(".globl _start\n_start: call entry");
#elif defined(__riscv)
__asm__(".globl _start\n_start: j entry");
#else
__asm__(".globl _start\n_start: b entry");
#endif
