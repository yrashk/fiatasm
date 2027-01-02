// Linux x86-64 only. Loaded exclusively in the single profiling child.
// The handler does no allocation, logging, locking or non-signal-safe calls.
#define _GNU_SOURCE
#include <errno.h>
#include <signal.h>
#include <stdatomic.h>
#include <stdint.h>
#include <sys/syscall.h>
#include <time.h>
#include <ucontext.h>
#include <unistd.h>

_Static_assert(ATOMIC_LONG_LOCK_FREE == 2 && ATOMIC_INT_LOCK_FREE == 2,
               "signal handler requires lock-free counters");
static _Atomic uintptr_t base, length;
static _Atomic unsigned hits[1 << 20], outside, overruns;
static timer_t timer;

static void sample(int sig, siginfo_t *info, void *context) {
    (void)sig;
    if (info->si_code != SI_TIMER) return;
    uintptr_t pc = ((ucontext_t *)context)->uc_mcontext.gregs[REG_RIP];
    uintptr_t offset = pc - atomic_load_explicit(&base, memory_order_relaxed);
    if (offset < atomic_load_explicit(&length, memory_order_relaxed))
        atomic_fetch_add_explicit(hits + offset, 1, memory_order_relaxed);
    else
        atomic_fetch_add_explicit(&outside, 1, memory_order_relaxed);
    atomic_fetch_add_explicit(&overruns, info->si_overrun, memory_order_relaxed);
}

int profiler_init(void) {
    int sig = SIGRTMIN + 4;
    struct sigaction old, action = {.sa_flags = SA_SIGINFO | SA_RESTART, .sa_sigaction = sample};
    sigemptyset(&action.sa_mask);
    if (sigaction(sig, NULL, &old)) return errno;
    if (old.sa_handler != SIG_DFL) return EBUSY;
    if (sigaction(sig, &action, NULL)) return errno;
    sigset_t set;
    sigemptyset(&set);
    sigaddset(&set, sig);
    if (sigprocmask(SIG_UNBLOCK, &set, NULL)) return errno;
    struct sigevent event = {.sigev_notify = SIGEV_THREAD_ID, .sigev_signo = sig};
    event._sigev_un._tid = syscall(SYS_gettid);
    return timer_create(CLOCK_THREAD_CPUTIME_ID, &event, &timer) ? errno : 0;
}

int profile_image(uintptr_t start, size_t size) {
    if (!start || !size || size > sizeof hits / sizeof *hits) return EINVAL;
    base = start;
    length = size;
    for (size_t i = 0; i < size; i++) hits[i] = 0;
    outside = overruns = 0;
    return 0;
}

int profile_period(unsigned ns) {
    struct itimerspec ts = {.it_interval.tv_nsec = ns, .it_value.tv_nsec = ns};
    return timer_settime(timer, 0, &ts, NULL) ? errno : 0;
}

void profile_counts(unsigned *out) {
    size_t n = length;
    for (size_t i = 0; i < n; i++) out[i] = hits[i];
    out[n] = outside;
    out[n+1] = overruns;
}
