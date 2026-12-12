// genrun.cpp – runner for files written by `fiat-cpp --emit-code` (docs/CODEGEN.md), linked
// with one generated object by ports/cpp/fiat-cpp-gen:
//   RUNNER --dump-model OUT    write the model the image builds, as fiat-cpp --dump-model would
//   RUNNER OUT [ARG...]        link, settle and write the image, as fiat0 IN.fi OUT ARG... would
// Prints "fiat: " and the diagnostics on stderr and exits 1 on failure. Runs on a 1 GiB stack.
#include <span>
#include <vector>
#include <fiat/built.hpp>
#include <fiat/dump.hpp>
#include "cli.hpp"

namespace {
int run(std::span<const std::string> argv) {
  if (argv.size() < 2 || (argv[1] == "--dump-model" && argv.size() != 3)) {
    fiat::cli::say("usage: fiat-cpp-gen GEN.cpp (--dump-model OUT | OUT [ARG...])\n");
    return 2;
  }
  const bool model = argv[1] == "--dump-model";
  const std::string &out = argv[model ? 2 : 1];
  auto image = fiat::cli::attempt([&] {
    if (model) {
      fiat::Program pr = fiat::built::program(fiat::generated::image);
      return fiat::render(*pr.w, pr.top, pr.over);
    }
    return fiat::built::run(fiat::generated::image, {argv.begin() + 2, argv.end()});
  });
  return image && fiat::cli::write_out(out, *image, !model) ? 0 : 1;
}
}  // namespace

int main(int argc, char **argv) {
  const std::vector<std::string> args(argv, argv + argc);
  return fiat::cli::on_big_stack([&] { return run(args); });
}
