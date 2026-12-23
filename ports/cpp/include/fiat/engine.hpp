// fiat/engine.hpp – C++20 engine port of Fiat (docs/PORTS.md, #140): the public API. Header-only.
//
// Layer: L0-L2 of SPEC.md sections 1-6, 10.2 and 12. Include this header; the others are its parts:
//   core.hpp     strong ids, IdVec, Where, Die/Diagnostics, Reader, Context
//   tokens.hpp   Op, Tok, same_t                     lexer.hpp   lex
//   model.hpp    Symbols, Keywords, nodes, World     parser.hpp  Parser          loader.hpp  Loader
//   values.hpp   Val, wrapping arithmetic            state.hpp   State (one settle's mutable state)
//   match.hpp    Caps, Item, Matcher                 eval.hpp    Evaluator
//   shapes.hpp   Fitter                              settle.hpp  Engine          units.hpp   build_unit
// and, outside the engine: dump.hpp (canonical model, rule identity), codegen.hpp, built.hpp, image.hpp,
// query.hpp (L3 queries, hooked in through settle.hpp's Tracer).
// Invariants: output is byte-identical to build/fiat0 (make portcheck); every value is a wrapping
// int64; no unordered-container iteration order reaches output.
//
// fiat0 (seed/fiat0.c) to this port:
//   lex           lexer.hpp     lex()
//   load          loader.hpp    Loader::load (use: Loader::add_unit)
//   parse         parser.hpp    Parser::parse, parse_rule, parse_shape; pattern: parse_pattern
//   match, inst   match.hpp     Matcher::match, Matcher::inst
//   eval/expr     eval.hpp      Evaluator::eval, expr, atom, atom_id, binary
//   window, fit   shapes.hpp    Fitter::window, fit, allowed, mentions, agree
//   apply, exec   settle.hpp    Engine::apply, exec, run, seq, apply_shape, set_ghost, emit
//   settle_nodes  settle.hpp    Engine::settle
//   load_unit     units.hpp     build_unit (+ Loader::add_unit)
//   main          engine.hpp    parse_program, link_program, run_program, assemble; src/main.cpp
#pragma once
#include <fiat/units.hpp>

namespace fiat {

// A loaded and parsed program, not yet settled: the root's top-level nodes, the overlay nodes
// (source `with` files, then --with files) and the oldest overlay shape (set by link_program).
struct Program { std::unique_ptr<World> w; std::vector<NodeId> top, over; ShapeId lastover; };


// Settle a linked program and return its image. Throws Diagnostics or Die.
[[nodiscard]] inline std::string run_program(World &w, const std::vector<NodeId> &top, ShapeId lastover) {
  Engine eng(w);
  eng.settle(top, lastover);
  State &st = eng.state();
  if (!st.errs.empty()) throw Diagnostics{std::move(st.errs)};
  return std::move(st.out);
}

// Load and parse the program at path and its overlays without running it, then link the
// overlays. Units named by `use` are built while loading (SPEC 10.2). Throws Diagnostics or Die.
template <Reader R = decltype(&read_file)>
[[nodiscard]] Program parse_program(const std::string &path, std::vector<std::string> args = {}, std::vector<std::string> overlays = {}, R read = &read_file) {
  auto ctx = std::make_shared<Context>();
  ctx->read = std::move(read);
  Program pr{std::make_unique<World>(ctx), {}, {}, {}};
  World &w = *pr.w;
  std::vector<std::string> with;            // source `with "path"` overlays
  std::vector<std::string> *sink = &with;   // nullptr once overlays load: `with` is then a statement
  auto use = [&ctx](const std::string &p, int d) { return build_unit(ctx, p, d); };
  {
    Loader ld(w, use);
    ld.load(path, 0);
    Parser(w, ld.lines, sink).parse(pr.top, 0, false);
  }
  ctx->args = std::move(args);
  sink = nullptr;
  with.insert(with.end(), overlays.begin(), overlays.end());
  for (const auto &p : with) {
    Loader ld(w, use);
    ld.load(p, 0);
    Parser(w, ld.lines, nullptr).parse(pr.over, 0, false);
  }
  pr.lastover = link_program(w, pr.over);
  return pr;
}

// Parse Fiat source text under virtual filename name and append its top-level nodes to pr
// (from parse_program or built::program). Throws Diagnostics or Die.
inline void append_source(Program &pr, const std::string &name, std::string_view src) {
  World &w = *pr.w;
  struct Restore {
    std::shared_ptr<Context> ctx;
    std::function<std::optional<std::string>(const std::string &)> prev;
    ~Restore() { ctx->read = std::move(prev); }
  } guard{w.ctx, std::move(w.ctx->read)};
  std::string copy(src);
  w.ctx->read = [&guard, &name, &copy](const std::string &p) -> std::optional<std::string> {
    if (p == name) return copy;
    return guard.prev(p);
  };
  std::vector<std::string> with;
  auto use = [&ctx = w.ctx](const std::string &p, int d) { return build_unit(ctx, p, d); };
  Loader ld(w, use);
  ld.load(name, 0);
  Parser(w, ld.lines, &with).parse(pr.top, 0, false);
  if (!with.empty()) {
    std::vector<NodeId> added;
    for (const auto &p : with) {
      Loader old(w, use);
      old.load(p, 0);
      Parser(w, old.lines, nullptr).parse(added, 0, false);
    }
    pr.over.insert(pr.over.end(), added.begin(), added.end());
    pr.lastover = link_program(w, added);
  }
}

// Assemble the file at path with extra arguments and overlay files. Returns the image.
// Throws Diagnostics or Die. read serves file contents.
template <Reader R = decltype(&read_file)>
[[nodiscard]] std::string assemble(const std::string &path, std::vector<std::string> args = {}, std::vector<std::string> overlays = {}, R read = &read_file) {
  Program pr = parse_program(path, std::move(args), std::move(overlays), std::move(read));
  return run_program(*pr.w, pr.top, pr.lastover);
}

}  // namespace fiat
