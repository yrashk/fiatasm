// fiat/built.hpp – builds a generated model (fiat/image.hpp) into a World: no lexer, no parser.
//
// Layer: port L4, mirroring ports/python/fiat/built.py. program(image, read) gives the World,
// top-level nodes and overlay nodes that parse_program would give before link_program; run()
// links, settles and returns the image as fiat0 IN.fi OUT ARG... would write it.
// Invariants: symbols are interned in the image's order, so SymIds equal the source world's;
// nodes, rules and shapes are appended children first, as World::parse appends them. Ghost flags
// and use-unit bytes come from tables (units are not rebuilt). A malformed image throws Die.
#pragma once
#include <fiat/engine.hpp>
#include <fiat/image.hpp>

namespace fiat::built {

class Builder {
 public:
  Builder(const Image &im, std::shared_ptr<Ctx> ctx) : im_(im), w_(std::make_unique<World>(std::move(ctx))) {}

  // The program the image holds, not yet linked (lastover is empty).
  Program build() {
    World &w = *w_;
    size_t n = count();
    for (size_t i = 0; i < n; i++)
      if (w.sy(str(static_cast<int64_t>(i))).v != static_cast<int32_t>(i)) bad("symbol order");
    syms_ = n;
    for (size_t g = count(); g--;) w.S(sym(next())).ghost = true;
    for (size_t u = count(); u--;) { SymId s = sym(next()); w.S(s).ubytes = std::make_shared<const std::string>(str(next())); }
    for (size_t f = count(); f--;) files_.push_back(std::make_shared<const std::string>(str(next())));
    Program pr{nullptr, {}, {}, {}};
    pr.top = body();
    pr.over = body();
    for (size_t e = count(); e--;) {
      if (next() == 0) {
        std::string kind = str(next());
        Toks t = toks();
        w.extras.emplace_back(std::in_place_type<Decl>, std::move(kind), std::move(t), where());
      } else w.extras.emplace_back(meaning());
    }
    if (p_ != im_.ncode) bad("trailing code");
    pr.w = std::move(w_);
    return pr;
  }

 private:
  const Image &im_;
  std::unique_ptr<World> w_;
  size_t p_ = 0, syms_ = 0;
  std::vector<std::shared_ptr<const std::string>> files_;

  [[noreturn]] static void bad(const char *what) { throw Die{std::string("generated model is malformed: ") + what}; }
  int64_t next() { if (p_ >= im_.ncode) bad("code ends early"); return im_.code[p_++]; }
  size_t count() { int64_t n = next(); if (n < 0 || static_cast<uint64_t>(n) > im_.ncode) bad("count"); return static_cast<size_t>(n); }
  std::string str(int64_t i) const {
    if (i < 0 || static_cast<size_t>(i) >= im_.nstr) bad("string index");
    auto b = im_.str[i], e = im_.str[i + 1];
    return std::string(im_.pool + b, e - b);
  }
  SymId sym(int64_t i) const {
    if (i < -1 || i >= static_cast<int64_t>(syms_)) bad("symbol index");
    return SymId{static_cast<int32_t>(i)};
  }
  Where where() {
    int64_t f = next(), line = next();
    if (f < -1 || f >= static_cast<int64_t>(files_.size())) bad("file index");
    return Where{f < 0 ? nullptr : files_[static_cast<size_t>(f)], line};
  }
  Tok tok() {
    switch (next()) {
      case 0: { SymId s = sym(next()); return Tok{Id{s, next() != 0}}; }
      case 1: {
        int64_t o = next();
        if (o == 32) return Tok{Op{op_of(std::string_view("\0", 1))}};
        if (o < 0 || o >= 32) bad("operator");
        return Tok{Op{OPS[o]}};
      }
      case 2: return Tok{Num{next()}};
      case 3: return Tok{Pos{next()}};
      case 4: return Tok{Str{std::make_shared<const std::string>(str(next()))}};
      case 5: return Tok{Grp{std::make_shared<const Toks>(toks())}};
    }
    bad("token kind");
  }
  Toks toks() { Toks t; for (size_t n = count(); n--;) t.push_back(tok()); return t; }
  std::vector<Pat> pat() {
    std::vector<Pat> p;
    for (size_t n = count(); n--;) {
      bool lit = next() != 0;
      Tok t = tok();
      SymId cap = sym(next()), cls = sym(next());
      p.push_back(Pat{lit, std::move(t), cap, cls});
    }
    return p;
  }
  std::shared_ptr<const Meaning> meaning() {
    auto m = std::make_shared<Meaning>();
    m->w = where();
    m->has_pat = next() != 0;
    if (m->has_pat) m->pat = pat();
    for (size_t n = count(); n--;) m->lines.push_back(toks());
    return m;
  }
  std::vector<NodeId> body() { std::vector<NodeId> b; for (size_t n = count(); n--;) b.push_back(node()); return b; }
  NodeId add(Node n) { w_->nodes.push_back(std::move(n)); return NodeId{static_cast<int32_t>(w_->nodes.size() - 1)}; }
  NodeId node() {
    World &w = *w_;
    int64_t k = next();
    Where at_ = where();
    switch (k) {
      case 0: return add(Node{Kind::Stmt, {}, {}, std::make_shared<const Toks>(toks()), {}, {}, at_});
      case 1: {
        auto t = std::make_shared<const Toks>(toks());
        auto a = body();
        auto b = body();
        return add(Node{Kind::If, {}, {}, std::move(t), std::move(a), std::move(b), at_});
      }
      case 2: {
        Rule r; r.w = at_;
        r.pat = pat();
        for (size_t n = count(); n--;) { Arm m; m.guard = toks(); m.body = body(); r.arms.push_back(std::move(m)); }
        if (next()) r.means = meaning();
        w.rules.push_back(std::move(r));
        return add(Node{Kind::Rule, RuleId{static_cast<int32_t>(w.rules.size() - 1)}, {}, share({}), {}, {}, at_});
      }
      case 3: {
        Shape s; s.w = at_;
        for (size_t n = count(); n--;) {
          SLine l;
          l.many = sym(next()); l.lo = next(); l.hi = next();
          for (size_t m = count(); m--;) { Not q; q.has = sym(next()); if (!q.has) q.pat = pat(); l.nots.push_back(std::move(q)); }
          l.pat = pat();
          s.l.push_back(std::move(l));
        }
        s.guard = toks();
        s.body = body();
        w.shapes.push_back(std::move(s));
        return add(Node{Kind::Shape, {}, ShapeId{static_cast<int32_t>(w.shapes.size() - 1)}, share({}), {}, {}, at_});
      }
    }
    bad("node kind");
  }
};

// The world, top-level nodes and overlay nodes the image holds, as parse_program gives them
// before link_program. Throws Die if the image is malformed.
template <Reader R = decltype(&read_file)>
Program program(const Image &im, R read = &read_file) {
  auto ctx = std::make_shared<Ctx>();
  ctx->read = read;
  return Builder(im, std::move(ctx)).build();
}

// Assemble the image with ARGs, as fiat0 IN.fi OUT ARG... would. Throws Diagnostics or Die.
template <Reader R = decltype(&read_file)>
std::string run(const Image &im, std::vector<std::string> args = {}, R read = &read_file) {
  Program pr = program(im, read);
  pr.w->ctx->args = std::move(args);
  pr.lastover = link_program(*pr.w, pr.over);
  return run_program(*pr.w, pr.top, pr.lastover);
}

}  // namespace fiat::built
