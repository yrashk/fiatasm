// cli.hpp – what the two command-line programs share (src/main.cpp, src/genrun.cpp): running on
// a big stack, reporting errors as fiat0 does, writing OUT, running independent jobs in parallel.
//
// Layer: CLI, outside the header-only library. POSIX only (pthread stack size, chmod).
// Contract: on failure print "fiat: " and the diagnostics or the fatal message on stderr and
// return 1; on success write OUT whole and return 0.
#pragma once
#include <pthread.h>
#include <sys/stat.h>
#include <algorithm>
#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <exception>
#include <mutex>
#include <thread>
#include <vector>
#include <functional>
#include <string>
#include <string_view>
#include <fiat/core.hpp>

namespace fiat::cli {

inline void say(std::string_view s) { std::fwrite(s.data(), 1, s.size(), stderr); }

// make() as fiat0 would report it: its result, or nullopt after printing "fiat: ..." on stderr.
template <class F> [[nodiscard]] std::optional<std::string> attempt(F &&make) {
  try {
    return std::forward<F>(make)();
  } catch (const Diagnostics &d) {
    std::string s = "fiat: ";
    for (const auto &l : d.lines) s += l + "\n";
    say(s);
  } catch (const Die &d) {
    say("fiat: " + d.message + "\n");
  }
  return std::nullopt;
}

// Write data to path, executable if exec. False (after saying so) if it cannot.
[[nodiscard]] inline bool write_out(const std::string &path, std::string_view data, bool exec) {
  std::FILE *f = std::fopen(path.c_str(), "wb");
  if (!f || (!data.empty() && std::fwrite(data.data(), 1, data.size(), f) != data.size()) || std::fclose(f)) {
    say("fiat: cannot write output\n");
    return false;
  }
  if (exec) chmod(path.c_str(), 0755);
  return true;
}

// body() on a thread with a 1 GiB stack (rules nest 256 deep); on this thread if none can start.
[[nodiscard]] inline int on_big_stack(std::function<int()> body) {
  struct Job { std::function<int()> f; int rc = 0; } job{std::move(body)};
  pthread_attr_t at;
  pthread_attr_init(&at);
  pthread_attr_setstacksize(&at, size_t{1} << 30);
  pthread_t t;
  const bool started = pthread_create(&t, &at, [](void *p) -> void * { auto *j = static_cast<Job *>(p); j->rc = j->f(); return nullptr; }, &job) == 0;
  pthread_attr_destroy(&at);
  if (!started) return job.f();
  pthread_join(t, nullptr);
  return job.rc;
}

// A fiat::Map that runs body(i) for i in [0, n) on up to jobs threads, each on a 1 GiB stack, taking
// indexes from a shared counter; those that cannot start leave the work to the others and this one.
[[nodiscard]] inline std::function<void(size_t, const std::function<void(size_t)> &)> parallel(size_t jobs) {
  return [jobs](size_t n, const std::function<void(size_t)> &body) {
    struct Job { const std::function<void(size_t)> *body; size_t n; std::atomic<size_t> next{0}; std::exception_ptr err; std::mutex mu; };
    Job job{&body, n, {}, {}, {}};
    auto work = [](void *p) -> void * {
      auto *j = static_cast<Job *>(p);
      for (size_t i; (i = j->next.fetch_add(1)) < j->n;) {
        try {
          (*j->body)(i);
        } catch (...) {
          const std::lock_guard g(j->mu);
          if (!j->err) j->err = std::current_exception();
        }
      }
      return nullptr;
    };
    std::vector<pthread_t> ts;
    for (size_t k = 1; k < std::min(jobs, n); k++) {
      pthread_attr_t at;
      pthread_attr_init(&at);
      pthread_attr_setstacksize(&at, size_t{1} << 30);
      pthread_t t;
      if (pthread_create(&t, &at, work, &job) == 0) ts.push_back(t);
      pthread_attr_destroy(&at);
    }
    work(&job);
    for (pthread_t t : ts) pthread_join(t, nullptr);
    if (job.err) std::rethrow_exception(job.err);
  };
}

// FIAT_JOBS, or the CPU count.
[[nodiscard]] inline size_t jobs() {
  const char *e = std::getenv("FIAT_JOBS");
  const long v = e && *e ? std::strtol(e, nullptr, 10) : 0;
  if (v > 0) return static_cast<size_t>(v);
  return std::max(1u, std::thread::hardware_concurrency());
}

}  // namespace fiat::cli
