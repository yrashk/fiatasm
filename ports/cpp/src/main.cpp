// main.cpp – fiat0-compatible CLI over fiat/engine.hpp:
//   fiat-cpp [--dump-model | --emit-code | --rule-db | --emit-encoder | --query Q] [--with RULES.fi]... IN.fi OUT [ARG...]
// Writes OUT and exits 0, or prints "fiat: " and the diagnostics on stderr and exits 1.
// --dump-model writes the canonical model (docs/MODEL.md, fiat/dump.hpp) to OUT instead of assembling.
// --emit-code writes C++ that builds the model directly (docs/CODEGEN.md, fiat/codegen.hpp).
// --rule-db writes the rule database of the library IN.fi (docs/RULEDB.md, fiat/ruledb.hpp) to OUT,
// probing on FIAT_JOBS threads (default: the CPU count); --with and ARGs are ignored, as in the reference.
// --emit-encoder writes a C++ encoder header (docs/ENCODERS.md, fiat/encoder.hpp) generated from the
// rule database IN; --with and ARGs are ignored.
// --query Q writes the answer to query Q (docs/QUERY.md, fiat/query.hpp) to OUT instead of assembling.
// --meanings LIB[,LIB...] answers simulation and SMT requests on stdin (docs/SIMULATE.md, fiat/simulate.hpp).
#include <span>
#include <vector>
#include <fiat/codegen.hpp>
#include <fiat/dump.hpp>
#include <fiat/encoder.hpp>
#include <fiat/query.hpp>
#include <fiat/ruledb.hpp>
#include <fiat/simulate.hpp>
#include "cli.hpp"

namespace {
int run(std::span<const std::string> argv) {
  if (argv.size() > 1 && argv[1] == "--meanings") return fiat::meanings::main({argv.begin() + 2, argv.end()});
  size_t a = 1;
  std::vector<std::string> overs;
  std::string mode;
  std::optional<std::string> q;
  while (a + 1 < argv.size() && (argv[a] == "--with" || argv[a] == "--dump-model" || argv[a] == "--emit-code" || argv[a] == "--rule-db" || argv[a] == "--emit-encoder" || argv[a] == "--query")) {
    if (argv[a] == "--dump-model" || argv[a] == "--emit-code" || argv[a] == "--rule-db" || argv[a] == "--emit-encoder") { mode = argv[a]; a++; continue; }
    (argv[a] == "--with" ? overs.emplace_back() : q.emplace()) = argv[a + 1];
    a += 2;
  }
  if (argv.size() < a + 2) { fiat::cli::say("usage: fiat-cpp [--dump-model | --emit-code | --rule-db | --emit-encoder | --query Q] [--with RULES.fi]... IN.fi OUT [ARG...]\n"); return 2; }
  const std::string &in = argv[a];
  const std::vector<std::string> args(argv.begin() + static_cast<ptrdiff_t>(a) + 2, argv.end());
  auto image = fiat::cli::attempt([&] {
    if (q) return fiat::query(in, *q, args, overs);
    if (mode == "--dump-model") return fiat::dump_model(in, overs);
    if (mode == "--emit-code") return fiat::emit_code(in, overs);
    if (mode == "--emit-encoder") return fiat::emit_encoder(in);
    if (mode == "--rule-db") return fiat::rule_db(in, fiat::cli::parallel(fiat::cli::jobs()));
    return fiat::assemble(in, args, overs);
  });
  return image && fiat::cli::write_out(argv[a + 1], *image, true) ? 0 : 1;
}
}  // namespace

#include "../../common/meaning.h"
int main(int argc, char **argv) {
  if (argc > 1 && !strcmp(argv[1], "--eval-meaning")) return m_command(argc - 2, (const char *const *)(argv + 2));
  const std::vector<std::string> args(argv, argv + argc);
  return fiat::cli::on_big_stack([&] { return run(args); });
}
