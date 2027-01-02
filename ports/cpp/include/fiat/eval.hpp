// fiat/eval.hpp – expressions (SPEC 6): precedence climbing over a token span. fiat0: eval, expr, atom.
//
// Layer: L2. Reads names and ghosts through State; reports problems as diagnostics and yields
// an unknown value, never throws. Builtins: known(G), last(G), bytes(UNIT), fits(N, V),
// len(B), byteat(B, I), file(PATH), arg(N); a ghost may be indexed G[E].
// Invariants: arithmetic wraps; `+`/`-` keep address counts only while the result is still a
// position or a difference (values.hpp); shifts outside 0..63 and division by zero are errors.
#pragma once
#include <fiat/state.hpp>

namespace fiat {

namespace eval_detail {
// Binding power of a binary operator; 0: not binary.
inline constexpr auto prec = [] {
  std::array<int, op_count> t{};
  for (Op o : {Op::EqEq, Op::Ne, Op::Lt, Op::Le, Op::Gt, Op::Ge}) t[static_cast<size_t>(o)] = 1;
  t[static_cast<size_t>(Op::Bar)] = 2;
  t[static_cast<size_t>(Op::Caret)] = 3;
  t[static_cast<size_t>(Op::Amp)] = 4;
  t[static_cast<size_t>(Op::Shl)] = t[static_cast<size_t>(Op::Shr)] = 5;
  t[static_cast<size_t>(Op::Plus)] = t[static_cast<size_t>(Op::Minus)] = 6;
  t[static_cast<size_t>(Op::Star)] = t[static_cast<size_t>(Op::Slash)] = t[static_cast<size_t>(Op::Percent)] = 7;
  return t;
}();
}  // namespace eval_detail

// One comma-separated item of t from index i (brackets nest): the item, and the index past its comma.
[[nodiscard]] inline std::pair<std::span<const Tok>, size_t> item(std::span<const Tok> t, size_t i) {
  size_t a = i;
  int d = 0;
  for (; i < t.size(); i++) {
    if (is_op(t[i], Op::LParen) || is_op(t[i], Op::LBrack)) d++;
    else if (is_op(t[i], Op::RParen) || is_op(t[i], Op::RBrack)) d--;
    else if (is_op(t[i], Op::Comma) && !d) break;
  }
  return {t.subspan(a, i - a), i + 1};
}

class Evaluator {
 public:
  explicit Evaluator(State &st) : st_(st), w_(st.world()), k_(w_.k) {}

  // The value of all of t; trailing tokens are an error.
  [[nodiscard]] Val eval(std::span<const Tok> t) {
    Cursor x{t};
    Val v = expr(x, 1);
    if (x.p != t.size()) st_.err("trailing tokens");
    return v;
  }

 private:
  struct Cursor {
    std::span<const Tok> t;
    size_t p = 0;
    [[nodiscard]] bool done() const { return p >= t.size(); }
    [[nodiscard]] bool peek(Op o) const { return p < t.size() && is_op(t[p], o); }
  };
  State &st_;
  World &w_;
  const Keywords &k_;

  [[nodiscard]] static int prec(const Tok &t) { auto o = as<Op>(t); return o ? eval_detail::prec[static_cast<size_t>(*o)] : 0; }
  void close(Cursor &x, Op o) {
    if (!x.peek(o)) st_.err("missing " + std::string(text(o)));
    x.p++;
  }

  Val expr(Cursor &x, int lv) {
    Val a = atom(x);
    while (!x.done()) {
      const Tok &t = x.t[x.p];
      const int p = prec(t);
      if (!p || p < lv) break;
      x.p++;
      Val b = expr(x, p + 1);
      a = binary(*as<Op>(t), a, b);
    }
    return a;
  }

  Val atom(Cursor &x) {
    if (x.done()) { st_.err("expression ends early"); return {}; }
    const Tok &t = x.t[x.p++];
    return std::visit(overloaded{
      [](const Num &n) { return int_val(n.v); },
      [](const Str &s) { return bytes_val(s.s); },
      [](const Pos &n) { return int_val(n.v, 1); },
      [&](const Grp &g) { return eval(*g.g); },
      [&](Op o) -> Val {
        if (o == Op::LParen) { Val a = expr(x, 1); close(x, Op::RParen); return a; }
        if (o == Op::Minus || o == Op::Tilde || o == Op::Bang) {
          Val a = atom(x);
          if (!a.is_int()) return {};
          return int_val(o == Op::Minus ? wrap_sub(0, a.v) : o == Op::Tilde ? ~a.v : !a.v);
        }
        st_.err("unexpected " + std::string(text(o)));
        return {};
      },
      [&](const Id &id) { return atom_id(x, id.sym, t); },
    }, t.v);
  }

  // A word: a builtin call, an indexed ghost or a name.
  Val atom_id(Cursor &x, SymId s, const Tok &t) {
    if ((s == k_.known || s == k_.last) && x.peek(Op::LParen)) return ghost_query(x, s == k_.known, t);
    if (s == k_.bytes && x.peek(Op::LParen)) {
      x.p++;
      const Tok nm = x.done() ? t : x.t[x.p];
      x.p++;
      close(x, Op::RParen);
      auto u = as<Id>(nm);
      if (!u || !w_.S(u->sym).ubytes) return {};
      return bytes_val(w_.S(u->sym).ubytes);
    }
    if ((s == k_.fits || s == k_.len || s == k_.file || s == k_.arg || s == k_.byteat) && x.peek(Op::LParen)) {
      x.p++;
      Val a = expr(x, 1), b;
      if (x.peek(Op::Comma)) { x.p++; b = expr(x, 1); }
      close(x, Op::RParen);
      if (s == k_.fits) {
        if (!a.is_int() || !b.is_int()) return {};
        const int64_t n = a.v, v = b.v;
        return int_val(n >= 64 || (n > 0 && v >= -(int64_t{1} << (n - 1)) && v < int64_t{1} << (n - 1)));
      }
      if (s == k_.byteat) {
        if (!a.is_bytes() || !b.is_int() || b.v < 0 || b.v >= a.v) return {};
        return int_val(static_cast<unsigned char>((*a.b)[static_cast<size_t>(b.v)]));
      }
      if (s == k_.len) return a.is_bytes() ? int_val(a.v) : Val{};
      if (s == k_.arg) {
        if (!a.is_int()) return {};
        const auto &args = w_.ctx->args;
        return bytes_val(share_str(a.v >= 0 && static_cast<size_t>(a.v) < args.size() ? args[static_cast<size_t>(a.v)] : ""));
      }
      if (!a.is_bytes()) return {};
      const std::string &f = *a.b;
      (void)st_.intern(f);   // fiat0 interns the path: SymIds depend on it
      const auto &d = st_.file(f);
      if (!d) { st_.err("cannot read " + f); return {}; }
      return bytes_val(*d);
    }
    Val a;
    if (w_.S(s).ghost && x.peek(Op::LBrack)) {
      x.p++;
      Val i = expr(x, 1);
      x.p++;
      a = i.is_int() ? st_.gmem(s, i.v) : Val{};
    } else a = st_.name(s);
    return nocls(a);
  }

  // known(G), known(G[E]): 1 if set this round, else 0. last(G), last(G[E]): last round's value.
  // Not a ghost: known is 0, last unknown, and the arguments are skipped unread.
  Val ghost_query(Cursor &x, bool known, const Tok &t) {
    const Val zero = known ? int_val(0) : Val{};
    x.p++;
    const Tok nm = x.done() ? t : x.t[x.p];
    x.p++;
    auto g = as<Id>(nm);
    if (!g || !w_.S(g->sym).ghost) {
      while (!x.done() && !x.peek(Op::RParen)) x.p++;
      x.p++;
      return zero;
    }
    Val a;
    if (x.peek(Op::LBrack)) {
      x.p++;
      Val i = expr(x, 1);
      x.p += 2;
      if (!i.is_int()) return zero;
      a = known ? st_.gmem(g->sym, i.v) : st_.gcell(g->sym, i.v).last;
    } else {
      x.p++;
      a = known ? st_.greg(g->sym) : st_[g->sym].glast;
    }
    if (known) return int_val(a.known());
    return nocls(a);
  }

  Val binary(Op op, const Val &a, const Val &b) {
    if (!a.is_int() || !b.is_int()) return {};
    const int64_t x = a.v, y = b.v;
    if (op == Op::Plus && a.addr + b.addr <= 1) return int_val(wrap_add(x, y), a.addr + b.addr);
    if (op == Op::Minus && a.addr >= b.addr) return int_val(wrap_sub(x, y), a.addr - b.addr);
    switch (op) {
      case Op::EqEq: return int_val(x == y);
      case Op::Ne: return int_val(x != y);
      case Op::Lt: return int_val(x < y);
      case Op::Le: return int_val(x <= y);
      case Op::Gt: return int_val(x > y);
      case Op::Ge: return int_val(x >= y);
      case Op::Bar: return int_val(x | y);
      case Op::Caret: return int_val(x ^ y);
      case Op::Amp: return int_val(x & y);
      case Op::Shl: case Op::Shr:
        if (y < 0 || y > 63) { st_.err("shift out of range"); return {}; }
        return int_val(op == Op::Shl ? wrap_shl(x, y) : x >> y);
      case Op::Plus: return int_val(wrap_add(x, y));
      case Op::Minus: return int_val(wrap_sub(x, y));
      case Op::Star: return int_val(wrap_mul(x, y));
      default: break;   // Slash, Percent
    }
    if (!y) { st_.err("division by zero"); return {}; }
    if (y == -1) return int_val(op == Op::Slash ? wrap_sub(0, x) : 0);
    return int_val(op == Op::Slash ? x / y : x % y);
  }
};

}  // namespace fiat
