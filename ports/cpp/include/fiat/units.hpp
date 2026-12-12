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

// Put overlay rules and shapes above the world's (SPEC 12). Returns the oldest overlay shape.
inline ShapeId link_program(World &w, const std::vector<NodeId> &over) {
  for (NodeId n : over) {
    const Node &x = w.nodes[n];
    std::visit(overloaded{
      [&](const RuleNode &rn) {
        Rule &r = w.rules[rn.r];
        Sym &h = w.S(r.head());
        r.over = true;
        r.older = h.over;
        h.over = rn.r;
      },
      [&](const ShapeNode &sn) {
        w.shapes[sn.s].older = w.overshapes;
        w.overshapes = sn.s;
      },
      [&](const auto &) { die(x.w, "an overlay holds only rules"); },
    }, x.v);
  }
  ShapeId last = w.overshapes;
  while (last && w.shapes[last].older) last = w.shapes[last].older;
  return last;
}

// Build the unit at path: a world of its own, with its own top-level `with` overlays (SPEC 10.2),
// wherever its `use` stands.
[[nodiscard]] inline Unit build_unit(const std::shared_ptr<Context> &ctx, const std::string &path, int depth) {
  World u(ctx);
  std::vector<std::string> mine;   // the unit's own `with` overlays apply inside it only
  std::vector<std::string> *sink = &mine;
  auto use = [&ctx](const std::string &p, int d) { return build_unit(ctx, p, d); };
  std::vector<NodeId> top, over;
  {
    Loader ld(u, use);
    ld.load(path, depth);
    Parser(u, ld.lines, sink).parse(top, 0, false);
  }
  sink = nullptr;
  for (const auto &p : mine) {
    Loader ld(u, use);
    ld.load(p, 0);
    Parser(u, ld.lines, nullptr).parse(over, 0, false);
  }
  Engine eng(u);
  eng.settle(top, link_program(u, over));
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
