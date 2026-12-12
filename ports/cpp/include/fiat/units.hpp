// fiat/units.hpp – `use "path" as NAME` units (SPEC 10.2): built in isolation while loading.
// fiat0: load_unit.
//
// Layer: L2. A unit is a whole program in its own World that shares only the Context (reader)
// and the source-overlay list: it is loaded, parsed and settled, and its image and exports go
// back to the loader (fiat/loader.hpp) of the program that uses it.
// Invariants: exports are the unit's settled integer names without `.` or `~`, in bytewise name
// order (docs/MODEL.md), never symbol or hash order (AGENTS rule 5). A unit's diagnostics are
// the user's: they are thrown as Diagnostics.
#pragma once
#include <algorithm>
#include <fiat/loader.hpp>
#include <fiat/settle.hpp>

namespace fiat {

// Build the unit at path. with: where its top-level `with` lines go (nullptr while overlays load).
[[nodiscard]] inline Unit build_unit(const std::shared_ptr<Context> &ctx, std::vector<std::string> *with, const std::string &path, int depth) {
  World u(ctx);
  Loader ld(u, [&ctx, with](const std::string &p, int d) { return build_unit(ctx, with, p, d); });
  ld.load(path, depth);
  std::vector<NodeId> top;
  Parser(u, ld.lines, with).parse(top, 0, false);
  Engine eng(u);
  eng.settle(top, {});
  State &st = eng.state();
  if (!st.errs.empty()) throw Diagnostics{st.errs};
  Unit out{share_str(st.out), {}};
  for (SymId s : u.syms.ids()) {
    const SymState &y = st[s];
    const std::string &name = u.S(s).name;
    if (y.round != st.round || !y.val.is_int() || name.find_first_of(".~") != std::string::npos) continue;
    out.exports.push_back({name, y.val.cls ? std::optional(u.S(y.val.cls).name) : std::nullopt, y.val.v});
  }
  std::ranges::sort(out.exports, {}, &Export::name);   // std::string orders bytes as unsigned char
  return out;
}

}  // namespace fiat
