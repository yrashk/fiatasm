// main.cpp – fiat0-compatible CLI over fiat/engine.hpp:
//   fiat-cpp [--dump-model | --emit-code] [--with RULES.fi]... IN.fi OUT [ARG...]
// Writes OUT and exits 0, or prints "fiat: " and the diagnostics on stderr and exits 1.
// --dump-model writes the canonical model (docs/MODEL.md, fiat/dump.hpp) to OUT instead of assembling.
// --emit-code writes C++ that builds the model directly (docs/CODEGEN.md, fiat/codegen.hpp).
#include <span>
#include <vector>
#include <fiat/codegen.hpp>
#include <fiat/dump.hpp>
#include "cli.hpp"

namespace {
int run(std::span<const std::string> argv) {
  size_t a = 1;
  std::vector<std::string> overs;
  std::string mode;
  while (a + 1 < argv.size() && (argv[a] == "--with" || argv[a] == "--dump-model" || argv[a] == "--emit-code")) {
    if (argv[a] != "--with") { mode = argv[a]; a++; continue; }
    overs.push_back(argv[a + 1]);
    a += 2;
  }
  if (argv.size() < a + 2) { fiat::cli::say("usage: fiat-cpp [--dump-model | --emit-code] [--with RULES.fi]... IN.fi OUT [ARG...]\n"); return 2; }
  const std::string &in = argv[a];
  auto image = fiat::cli::attempt([&] {
    if (mode == "--dump-model") return fiat::dump_model(in, overs);
    if (mode == "--emit-code") return fiat::emit_code(in, overs);
    return fiat::assemble(in, {argv.begin() + static_cast<ptrdiff_t>(a) + 2, argv.end()}, overs);
  });
  return image && fiat::cli::write_out(argv[a + 1], *image, true) ? 0 : 1;
}
}  // namespace

int main(int argc, char **argv) {
  const std::vector<std::string> args(argv, argv + argc);
  return fiat::cli::on_big_stack([&] { return run(args); });
}
