// Linux x86-64. Build with matched.py so all codec addresses fit in int.
#define _GNU_SOURCE
#include <signal.h>
#include <sys/time.h>
#include <ucontext.h>
#define main unprofiled
#include "codec.c"
#undef main

static volatile sig_atomic_t count;
static volatile sig_atomic_t pcs[65536];

static void sample(int sig, siginfo_t *info, void *context) {
  (void)sig;
  (void)info;
  sig_atomic_t i = count;
  if (i < 65536) {
    uintptr_t pc = ((ucontext_t *)context)->uc_mcontext.gregs[REG_RIP];
    pcs[i] = pc > INT32_MAX ? 0 : (sig_atomic_t)pc;
    count = i + 1;
  }
}

int main(int argc, char **argv) {
  if (argc == 1)
    return unprofiled(argc, argv);
  if (argc != 4)
    return 2;
  int which = atoi(argv[1]), ms = atoi(argv[2]), interval = atoi(argv[3]);
  if (which < 0 || which >= codecs || ms < 100 || ms > 30000 ||
      interval < 1000 || interval > 10000)
    return 2;
  if (fread(input, 1, N, stdin) != N || getchar() != EOF || ferror(stdin))
    return 3;
  roundtrip(which, N, 0);
  struct sigaction sa = {.sa_sigaction = sample, .sa_flags = SA_SIGINFO};
  struct itimerval timer = {{0, interval}, {0, interval}}, stop = {0};
  if (sigemptyset(&sa.sa_mask) || sigaction(SIGPROF, &sa, NULL) ||
      setitimer(ITIMER_PROF, &timer, NULL))
    return 4;
  unsigned rounds = 0;
  clock_t start = clock(), now;
  do {
    roundtrip(which, N, 0);
    rounds++;
    now = clock();
    if (start == (clock_t)-1 || now == (clock_t)-1)
      return 5;
  } while (now - start < (clock_t)ms * CLOCKS_PER_SEC / 1000);
  if (setitimer(ITIMER_PROF, &stop, NULL) || !count || count == 65536)
    return 6;
  sig_atomic_t n = count;
  printf("%u %.3f %d\n", rounds, 1e6 * (now - start) / CLOCKS_PER_SEC, n);
  for (int j = 0; j < n; j++)
    printf("%x\n", (unsigned)pcs[j]);
  return ferror(stdout);
}
