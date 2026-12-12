// cli.hpp – what the two command-line programs share (src/main.cpp, src/genrun.cpp): running on
// a big stack, reporting errors as fiat0 does, writing OUT.
//
// Layer: CLI, outside the header-only library. POSIX only (pthread stack size, chmod).
// Contract: on failure print "fiat: " and the diagnostics or the fatal message on stderr and
// return 1; on success write OUT whole and return 0.
#pragma once
#include <pthread.h>
#include <sys/stat.h>
#include <cstdio>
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

}  // namespace fiat::cli
