// main.cpp – fiat0-compatible CLI over fiat/engine.hpp: fiat-cpp [--dump-model | --emit-code] [--with RULES.fi]... IN.fi OUT [ARG...]
// Writes OUT and exits 0, or prints "fiat: " and the diagnostics on stderr and exits 1.
// --dump-model writes the canonical model (docs/MODEL.md, fiat/model.hpp) to OUT instead of assembling.
// --emit-code writes C++ that builds the model directly (docs/CODEGEN.md, fiat/codegen.hpp).
// Runs the build on a thread with a 1 GiB stack: rules nest 256 deep.
#include <pthread.h>
#include <sys/stat.h>
#include <cstdio>
#include <fiat/codegen.hpp>
#include <fiat/model.hpp>

namespace {
std::vector<std::string> argv_;
int rc_ = 0;

int run() {
  size_t a = 1;
  std::vector<std::string> overs;
  std::string model;
  while (a + 1 < argv_.size() && (argv_[a] == "--with" || argv_[a] == "--dump-model" || argv_[a] == "--emit-code")) {
    if (argv_[a] != "--with") { model = argv_[a]; a++; continue; }
    overs.push_back(argv_[a + 1]); a += 2;
  }
  if (argv_.size() < a + 2) { std::fputs("usage: fiat-cpp [--dump-model | --emit-code] [--with RULES.fi]... IN.fi OUT [ARG...]\n", stderr); return 2; }
  std::string image;
  try {
    image = model == "--dump-model" ? fiat::dump_model(argv_[a], overs)
          : model == "--emit-code"  ? fiat::emit_code(argv_[a], overs)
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
