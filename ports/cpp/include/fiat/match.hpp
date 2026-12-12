// fiat/match.hpp – captures, pattern matching and instantiation (SPEC 4). fiat0: match, inst.
//
// Layer: L2. Captures are an immutable, shared linked list (newest first), so a failed match
// branch costs nothing to undo. An Item is a statement to run with the captures, `$` and
// rule-site path it was reached with; a NAME... capture holds a run of Items.
// Invariants: a capture never spans an unbalanced bracket or a top-level comma; a class
// capture NAME:CLASS takes one word whose value has that class; inst puts a multi-token
// capture in as a Grp unless it stands alone between commas or brackets.
#pragma once
#include <fiat/state.hpp>

namespace fiat {

struct Cap;
using Caps = std::shared_ptr<const Cap>;
struct Item {
  NodeId n;
  Caps caps;
  std::optional<int64_t> dollar;   // `$` for this statement; none: the position when it runs
  SharedStr path;                  // the rule-site path its `.locals` are named under
};
using Items = std::shared_ptr<const std::vector<Item>>;
struct Cap { SymId name; SharedToks t; Items items; Caps next; };   // items: a NAME... capture

[[nodiscard]] inline const Cap *lookup(const Caps &c, SymId s) {
  for (const Cap *p = c.get(); p; p = p->next.get()) if (p->name == s) return p;
  return nullptr;
}
[[nodiscard]] inline Caps bind_cap(Caps c, SymId s, SharedToks t, Items items = nullptr) {
  return std::make_shared<const Cap>(Cap{s, std::move(t), std::move(items), std::move(c)});
}

class Matcher {
 public:
  explicit Matcher(State &st) : st_(st), w_(st.world()) {}

  // The captures that make p match all of t, added to caps; nullopt if it does not match.
  [[nodiscard]] std::optional<Caps> match(std::span<const Pat> p, std::span<const Tok> t, Caps caps) {
    if (p.empty()) return t.empty() ? std::optional(caps) : std::nullopt;
    if (t.empty()) return std::nullopt;
    const Pat &q = p[0];
    if (q.lit) return same_t(t.first(1), std::span(&q.t, 1)) ? match(p.subspan(1), t.subspan(1), std::move(caps)) : std::nullopt;
    if (q.cls) {
      auto id = as<Id>(t[0]);
      if (!id) return std::nullopt;
      Val v = st_.name(id->sym);
      if (!v.known() || v.cls != q.cls) return std::nullopt;
      return match(p.subspan(1), t.subspan(1), bind_cap(caps, q.cap, share(t.first(1))));
    }
    int d = 0;   // shortest capture first, balanced, never across a top-level comma
    for (size_t e = 0; e < t.size(); e++) {
      if (is_op(t[e], Op::LParen) || is_op(t[e], Op::LBrack)) d++;
      else if (is_op(t[e], Op::RParen) || is_op(t[e], Op::RBrack)) { if (!d--) return std::nullopt; }
      else if (is_op(t[e], Op::Comma) && !d) return std::nullopt;
      if (!d)
        if (auto r = match(p.subspan(1), t.subspan(e + 1), bind_cap(caps, q.cap, share(t.first(e + 1))))) return r;
    }
    return std::nullopt;
  }

  // A statement with its captures, `$` (if dollar) and `.locals` put in. A local is named
  // ~CELL PATH .x inside a rule site, SCOPE.x at top level.
  [[nodiscard]] Toks inst(std::span<const Tok> t, const Caps &caps, std::optional<int64_t> dollar, std::string_view path) {
    Toks o;
    o.reserve(t.size());
    bool grouped = false;
    for (const Tok &x : t) {
      if (auto id = as<Id>(x)) {
        if (auto c = lookup(caps, id->sym); c && !c->items && !w_.many(id->sym)) {
          if (c->t->size() == 1) o.push_back((*c->t)[0]);
          else { o.push_back({Grp{c->t}}); grouped = true; }
          continue;
        }
        if (const std::string &nm = w_.S(id->sym).name; nm.starts_with('.')) {
          std::string local = !path.empty() ? "~" + std::to_string(st_.cell) + std::string(path) + nm : w_.S(st_.scope).name + nm;
          o.push_back({Id{st_.intern(local), true}});
          continue;
        }
      } else if (dollar && is_op(x, Op::Dollar)) {
        o.push_back({Pos{*dollar}});
        continue;
      }
      o.push_back(x);
    }
    if (!grouped) return o;
    auto edge = [](const Tok &x) { return is_op(x, Op::Comma) || is_op(x, Op::LBrack) || is_op(x, Op::RBrack); };
    Toks r;
    for (size_t i = 0; i < o.size(); i++) {
      auto g = as<Grp>(o[i]);
      if (g && (i < 2 || edge(o[i - 1])) && (i + 1 == o.size() || edge(o[i + 1]))) r.insert(r.end(), g->g->begin(), g->g->end());
      else r.push_back(o[i]);
    }
    return r;
  }

 private:
  State &st_;
  World &w_;
};

}  // namespace fiat
