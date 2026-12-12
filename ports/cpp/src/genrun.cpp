// genrun.cpp – runner for files written by `fiat-cpp --emit-code` (docs/CODEGEN.md), linked
// with one generated object by ports/cpp/fiat-cpp-gen:
//   RUNNER --dump-model OUT    write the model the image builds, as fiat-cpp --dump-model would
//   RUNNER OUT [ARG...]        link, settle and write the image, as fiat0 IN.fi OUT ARG... would
// Prints "fiat: " and the diagnostics on stderr and exits 1 on failure. Runs on a 1 GiB stack.
#include <pthread.h>
#include <sys/stat.h>
#include <cstdio>
#include <fiat/built.hpp>
#include <fiat/model.hpp>

namespace {
std::vector<std::string> argv_;
int rc_ = 0;

int run() {
  if (argv_.size() < 2 || (argv_[1] == "--dump-model" && argv_.size() != 3)) {
    std::fputs("usage: fiat-cpp-gen GEN.cpp (--dump-model OUT | OUT [ARG...])\n", stderr); return 2;
  }
  bool model = argv_[1] == "--dump-model";
  const std::string &out = argv_[model ? 2 : 1];
  std::string image;
  try {
    if (model) {
      fiat::Program pr = fiat::built::program(fiat::generated::image);
      image = fiat::render(*pr.w, pr.top, pr.over);
    } else image = fiat::built::run(fiat::generated::image, {argv_.begin() + 2, argv_.end()});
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
  std::FILE *f = std::fopen(out.c_str(), "wb");
  if (!f || (!image.empty() && std::fwrite(image.data(), 1, image.size(), f) != image.size()) || std::fclose(f)) {
    std::fputs("fiat: cannot write output\n", stderr);
    return 1;
  }
  if (!model) chmod(out.c_str(), 0755);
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
