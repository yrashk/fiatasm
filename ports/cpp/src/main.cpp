// main.cpp – fiat0-compatible CLI over fiat/engine.hpp: fiat-cpp [--dump-model] [--with RULES.fi]... IN.fi OUT [ARG...]
// Writes OUT and exits 0, or prints "fiat: " and the diagnostics on stderr and exits 1.
// --dump-model writes the canonical model (docs/MODEL.md, fiat/model.hpp) to OUT instead of assembling.
// Runs the build on a thread with a 1 GiB stack: rules nest 256 deep.
#include <pthread.h>
#include <sys/stat.h>
#include <cstdio>
#include <fiat/model.hpp>

namespace {
std::vector<std::string> argv_;
int rc_ = 0;

int run() {
  size_t a = 1;
  std::vector<std::string> overs;
  bool model = false;
  while (a + 1 < argv_.size() && (argv_[a] == "--with" || argv_[a] == "--dump-model")) {
    if (argv_[a] == "--dump-model") { model = true; a++; continue; }
    overs.push_back(argv_[a + 1]); a += 2;
  }
  if (argv_.size() < a + 2) { std::fputs("usage: fiat-cpp [--dump-model] [--with RULES.fi]... IN.fi OUT [ARG...]\n", stderr); return 2; }
  std::string image;
  try {
    image = model ? fiat::dump_model(argv_[a], overs)
                  : fiat::assemble(argv_[a], {argv_.begin() + static_cast<ptrdiff_t>(a) + 2, argv_.end()}, overs);
  } catch (const fiat::Diagnostics &d) {
    std::string s = "fiat: ";
    for (const auto &l : d.lines) s += l + "\n";
    std::fwrite(s.data(), 1, s.size(), stderr);
    return 1;
  } catch (const fiat::Die &d) {
    std::string s = "fiat: " + d.message + "\n";
    std::fwrite(s.data(), 1, s.size(), stderr);
    return 1;
  }
  std::FILE *f = std::fopen(argv_[a + 1].c_str(), "wb");
  if (!f || (!image.empty() && std::fwrite(image.data(), 1, image.size(), f) != image.size()) || std::fclose(f)) {
    std::fputs("fiat: cannot write output\n", stderr);
    return 1;
  }
  chmod(argv_[a + 1].c_str(), 0755);
  return 0;
}
}  // namespace

int main(int argc, char **argv) {
  argv_.assign(argv, argv + argc);
  pthread_attr_t at;
  pthread_attr_init(&at);
  pthread_attr_setstacksize(&at, size_t{1} << 30);
  pthread_t t;
  if (pthread_create(&t, &at, [](void *) -> void * { rc_ = run(); return nullptr; }, nullptr)) return run();
  pthread_join(t, nullptr);
  return rc_;
}
