// fiat/tokens.hpp – tokens (SPEC 2): the operator set, the token variant and token equality.
//
// Layer: L0. A token is one of Num, Str, Id, Op, Pos (a resolved `$`) or Grp (a capture of
// several tokens put in as one). Operators are an enum class in fiat0's table order; codegen
// writes that index (fiat/image.hpp), so the order is part of the generated format.
// Invariants: tokens are immutable values; shared parts (strings, groups) are never mutated.
#pragma once
#include <algorithm>
#include <array>
#include <optional>
#include <span>
#include <variant>
#include <fiat/core.hpp>

namespace fiat {

// ------------------------------------------------------------------ operators
enum class Op : uint8_t {
  Arrow, Shl, Shr, EqEq, Ne, Le, Ge, Minus, Plus, Star, Slash, Percent, Amp, Bar, Caret, Tilde, Bang,
  Lt, Gt, Eq, LParen, RParen, LBrack, RBrack, Comma, Colon, Dollar, At, Hash, LBrace, RBrace, Quest,
  Nul,   // a NUL byte in source: lexes as an operator, matches only itself
};
inline constexpr size_t op_count = 33;
inline constexpr std::array<std::string_view, op_count> op_text = {
  "=>", "<<", ">>", "==", "!=", "<=", ">=", "-", "+", "*", "/", "%", "&", "|", "^", "~", "!",
  "<", ">", "=", "(", ")", "[", "]", ",", ":", "$", "@", "#", "{", "}", "?", std::string_view("\0", 1)};
[[nodiscard]] constexpr std::string_view text(Op o) { return op_text[static_cast<size_t>(o)]; }

// The operator spelled exactly s, if any.
[[nodiscard]] constexpr std::optional<Op> op_of(std::string_view s) {
  for (size_t i = 0; i < op_count; i++)
    if (op_text[i] == s) return static_cast<Op>(i);
  return std::nullopt;
}
static_assert(op_of("=>") == Op::Arrow && op_of("?") == Op::Quest && op_of(std::string_view("\0", 1)) == Op::Nul && !op_of("=<"));

// ------------------------------------------------------------------ tokens
struct Tok;
using Toks = std::vector<Tok>;
using SharedToks = std::shared_ptr<const Toks>;
struct Num { int64_t v; };
struct Pos { int64_t v; };
struct Str { SharedStr s; };
struct Id { SymId sym; bool local = false; };   // local: a local name already given its scope
struct Grp { SharedToks g; };
struct Tok { std::variant<Num, Str, Id, Op, Pos, Grp> v; };

template <class T> concept TokenKind =
  std::same_as<T, Num> || std::same_as<T, Str> || std::same_as<T, Id> || std::same_as<T, Op> || std::same_as<T, Pos> || std::same_as<T, Grp>;
// The variant index of kind T, for switches.
template <class T, class... Ts> consteval size_t index_in(const std::variant<Ts...> *) {
  size_t i = 0;
  (void)((std::is_same_v<T, Ts> || (++i, false)) || ...);
  return i;
}
template <TokenKind T> inline constexpr size_t kind_index = index_in<T>(static_cast<const decltype(Tok::v) *>(nullptr));
static_assert(kind_index<Num> == 0 && kind_index<Grp> == 5);
template <TokenKind T> [[nodiscard]] const T *as(const Tok &t) { return std::get_if<T>(&t.v); }
template <TokenKind T> [[nodiscard]] bool is(const Tok &t) { return std::holds_alternative<T>(t.v); }
[[nodiscard]] inline bool is_op(const Tok &t, Op o) { auto p = as<Op>(t); return p && *p == o; }
[[nodiscard]] inline bool is_id(const Tok &t, SymId s) { auto p = as<Id>(t); return p && p->sym == s; }
[[nodiscard]] inline SharedToks share(std::span<const Tok> t) { return std::make_shared<const Toks>(t.begin(), t.end()); }

// The index of the first token equal to operator o, if any.
[[nodiscard]] inline std::optional<size_t> find_op(std::span<const Tok> t, Op o) {
  auto i = std::ranges::find_if(t, [o](const Tok &x) { return is_op(x, o); });
  return i == t.end() ? std::nullopt : std::optional(static_cast<size_t>(i - t.begin()));
}

// Token-wise equality; Grp compares by content. An exclude operator equals nothing, itself included.
[[nodiscard]] inline bool same_t(std::span<const Tok> a, std::span<const Tok> b, std::optional<Op> exclude = std::nullopt) {
  if (a.size() != b.size()) return false;
  for (size_t i = 0; i < a.size(); i++) {
    const auto &x = a[i].v, &y = b[i].v;   // hot: a switch on the kind, not visit
    if (x.index() != y.index()) return false;
    switch (x.index()) {
      case kind_index<Id>: if (std::get_if<Id>(&x)->sym != std::get_if<Id>(&y)->sym) return false; break;
      case kind_index<Op>: if (*std::get_if<Op>(&x) != *std::get_if<Op>(&y) || *std::get_if<Op>(&x) == exclude) return false; break;
      case kind_index<Num>: if (std::get_if<Num>(&x)->v != std::get_if<Num>(&y)->v) return false; break;
      case kind_index<Pos>: if (std::get_if<Pos>(&x)->v != std::get_if<Pos>(&y)->v) return false; break;
      case kind_index<Str>: if (*std::get_if<Str>(&x)->s != *std::get_if<Str>(&y)->s) return false; break;
      default: if (!same_t(*std::get_if<Grp>(&x)->g, *std::get_if<Grp>(&y)->g, exclude)) return false;
    }
  }
  return true;
}

}  // namespace fiat
