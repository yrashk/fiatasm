// fiat/meanings.hpp – meanings (SPEC 15): read a library's state, rules and meanings, find the
// meaning of a statement as written, and bind it to a closed IR (docs/SIMULATE.md §3).
//
// Layer: port L5, beside the L1 loader and independent of it. Header-only; mirrors
// ports/python/fiat/meanings.py (itself a mirror of tools/fm/means.c), function for function, so
// the IR text (ir_repr) and the error messages are the same. The reader is its own flat line
// reader: it reads only `include`, `let`, `state`, `slice`, `rule` heads and `means` blocks.
//
//   Lib lib(paths)              read libraries (includes followed); throws MeansError
//   lib.find(stmt, portable)    the meaning that applies and the captures, or nullopt
//   lib.bind(m, found, pc)      the bound IR, a list of statements; throws MeansError
//   ir_repr(body)               the IR in Python literal notation, as fiatm prints it
//   unop, binop, call           concrete 64-bit operations (nullopt: undefined; MeansError: an error)
//
// Bound IR. Expressions: k, reg (file, index, lo, bits, mode), st, tmp, pc, pcn, undef, un, bin,
// call. Statements: wreg, wst, wtmp, wpc, store, if, trap. Unbound bodies also hold v, file, set
// and setf. Values are u64; every operation wraps modulo 2^64.
#pragma once
#include <cstdio>
#include <deque>
#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>
#include <fiat/ieee754.hpp>

namespace fiat::meanings {

// ------------------------------------------------------------------ SPEC 2 tokens (means.c lex)
// k: 'n' a number, 'w' a word, 's' a string, 'o' an operator.
struct Tok {
  char k = 0;
  u64 n = 0;
  std::string s;
  bool operator==(const Tok &o) const { return k == o.k && (k == 'n' ? n == o.n : s == o.s); }
};
using Toks = std::vector<Tok>;

namespace detail {
[[nodiscard]] inline bool alpha(char c) { return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || c == '_'; }
[[nodiscard]] inline bool digit(char c) { return c >= '0' && c <= '9'; }
[[nodiscard]] inline int hexv(char c) {
  if (digit(c)) return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}
[[nodiscard]] inline bool space(char c) { return c == ' ' || c == '\t' || c == '\r' || c == '\n' || c == '\f' || c == '\v'; }
}  // namespace detail

// The tokens of one line, the comment removed.
[[nodiscard]] inline Toks lex(const std::string &line, const std::string &where) {
  using namespace detail;
  static const std::string_view two[] = {"=>", "<<", ">>", "==", "!=", "<=", ">="};
  static const std::string_view one = "-+*/%&|^~!<>=()[],:$@#{}?";
  Toks out;
  size_t i = 0;
  const size_t n = line.size();
  while (i < n) {
    const char c = line[i];
    if (c == ';') break;
    if (space(c)) { while (i < n && space(line[i])) i++; continue; }
    if (c == '0' && i + 2 < n && (line[i + 1] == 'x' || line[i + 1] == 'X') && (hexv(line[i + 2]) >= 0 || line[i + 2] == '_')) {
      size_t j = i + 2;
      u64 v = 0;
      for (; j < n && (hexv(line[j]) >= 0 || line[j] == '_'); j++)
        if (line[j] != '_') v = v * 16 + static_cast<u64>(hexv(line[j]));
      out.push_back({'n', v, {}});
      i = j;
    } else if (c == '0' && i + 2 < n && (line[i + 1] == 'b' || line[i + 1] == 'B') && (line[i + 2] == '0' || line[i + 2] == '1' || line[i + 2] == '_')) {
      size_t j = i + 2;
      u64 v = 0;
      for (; j < n && (line[j] == '0' || line[j] == '1' || line[j] == '_'); j++)
        if (line[j] != '_') v = v * 2 + static_cast<u64>(line[j] - '0');
      out.push_back({'n', v, {}});
      i = j;
    } else if (digit(c)) {
      size_t j = i;
      u64 v = 0;
      for (; j < n && (digit(line[j]) || line[j] == '_'); j++)
        if (line[j] != '_') v = v * 10 + static_cast<u64>(line[j] - '0');
      out.push_back({'n', v, {}});
      i = j;
    } else if (c == '\'' && i + 2 < n && line[i + 1] != '\n' && line[i + 2] == '\'') {
      out.push_back({'n', static_cast<u64>(static_cast<unsigned char>(line[i + 1])), {}});
      i += 3;
    } else if (alpha(c) || c == '.') {
      size_t j = i;
      while (j < n && (alpha(line[j]) || digit(line[j]) || line[j] == '.')) j++;
      out.push_back({'w', 0, line.substr(i, j - i)});
      i = j;
    } else if (c == '"' && line.find('"', i + 1) != std::string::npos) {
      const size_t e = line.find('"', i + 1);
      out.push_back({'s', 0, line.substr(i + 1, e - i - 1)});
      i = e + 1;
    } else {
      const std::string_view t = std::string_view(line).substr(i, 2);
      bool done = false;
      if (t.size() == 2)
        for (auto x : two)
          if (x == t) { out.push_back({'o', 0, std::string(t)}); i += 2; done = true; break; }
      if (done) continue;
      if (one.find(c) != std::string_view::npos) { out.push_back({'o', 0, std::string(1, c)}); i++; continue; }
      throw MeansError{where + ": bad character '" + std::string(1, c) + "'"};
    }
  }
  return out;
}

// Tokens joined by spaces (fm_toks_text).
[[nodiscard]] inline std::string text(const Toks &t, size_t lo = 0, size_t hi = std::string::npos) {
  std::string s;
  hi = std::min(hi, t.size());
  for (size_t i = lo; i < hi; i++) {
    if (i > lo) s += ' ';
    if (t[i].k == 'n') s += std::to_string(t[i].n);
    else if (t[i].k == 's') s += '"' + t[i].s + '"';
    else s += t[i].s;
  }
  return s;
}
[[nodiscard]] inline bool is_op(const Tok &t, std::string_view o) { return t.k == 'o' && t.s == o; }
[[nodiscard]] inline bool is_word(const Tok &t, std::string_view w) { return t.k == 'w' && t.s == w; }

// ------------------------------------------------------------------ the IR
struct Ex;
using ExP = std::shared_ptr<const Ex>;
struct Ex {
  enum K { k, reg, st, tmp, pc, pcn, undef, un, bin, call, v, file } kind;
  u64 n = 0;           // k: the value; reg: the index
  std::string s;       // reg, file: the file; st, tmp, v: the name; un, bin: the operator; call: the function
  u64 lo = 0;          // reg
  int64_t bits = 0;    // reg
  std::string mode;    // reg
  std::vector<ExP> a;  // un: 1, bin: 2, call: the arguments, file: the index
};
[[nodiscard]] inline ExP mk(Ex e) { return std::make_shared<const Ex>(std::move(e)); }
[[nodiscard]] inline ExP konst(u64 v) { return mk({Ex::k, v, {}, 0, 0, {}, {}}); }
[[nodiscard]] inline ExP leaf(Ex::K k, std::string s = {}) { return mk({k, 0, std::move(s), 0, 0, {}, {}}); }
[[nodiscard]] inline ExP node(Ex::K k, std::string s, std::vector<ExP> a) { return mk({k, 0, std::move(s), 0, 0, {}, std::move(a)}); }
[[nodiscard]] inline ExP regx(std::string f, u64 i, u64 lo, int64_t bits, std::string mode) { return mk({Ex::reg, i, std::move(f), lo, bits, std::move(mode), {}}); }

struct St {
  enum K { trap, store, wreg, wst, wtmp, wpc, if_, set, setf } kind;
  std::string s;                // trap: why; wst, wtmp, set: the name; wreg, setf: the file
  u64 i = 0, lo = 0;            // wreg
  int64_t bits = 0;             // wreg
  std::string mode;             // wreg
  ExP a, b, c;                  // store: n, address, value; wreg, wst, wtmp, wpc, set: a; if: a; setf: index a, value b
  std::vector<St> th, el;       // if
};
using Body = std::vector<St>;

// ------------------------------------------------------------------ concrete operations (means.c)
[[nodiscard]] inline int64_t sg(u64 v) { return static_cast<int64_t>(v); }
[[nodiscard]] inline u64 ones(u64 bits) { return bits >= 64 ? M : (u64{1} << bits) - 1; }
[[nodiscard]] inline u64 shl64(u64 a, u64 b) { return b < 64 ? a << b : 0; }
[[nodiscard]] inline u64 shr64(u64 a, u64 b) { return b < 64 ? a >> b : 0; }
[[nodiscard]] inline u64 sar64(u64 a, u64 b) { return static_cast<u64>(sg(a) >> std::min<u64>(b, 63)); }
[[nodiscard]] inline size_t bitlen(u64 x) { return 64 - static_cast<size_t>(std::countl_zero(x)); }

[[nodiscard]] inline u64 unop(const std::string &o, u64 a) {
  if (o == "-") return u64{0} - a;
  if (o == "~") return ~a;
  return a == 0;
}

// nullopt: undefined (a zero divisor).
[[nodiscard]] inline std::optional<u64> binop(const std::string &o, u64 a, u64 b) {
  if (o == "+") return a + b;
  if (o == "-") return a - b;
  if (o == "*") return a * b;
  if (o == "&") return a & b;
  if (o == "|") return a | b;
  if (o == "^") return a ^ b;
  if (o == "/" || o == "%") {
    if (!b) return std::nullopt;
    const int64_t x = sg(a), y = sg(b);
    const u64 ax = x < 0 ? u64{0} - a : a, ay = y < 0 ? u64{0} - b : b;
    u64 q = ax / ay;
    if ((x < 0) != (y < 0)) q = u64{0} - q;
    return o == "/" ? q : a - q * b;
  }
  if (o == "<<") return shl64(a, b);
  if (o == ">>") return sar64(a, b);
  if (o == "<") return sg(a) < sg(b);
  if (o == "<=") return sg(a) <= sg(b);
  if (o == ">") return sg(a) > sg(b);
  if (o == ">=") return sg(a) >= sg(b);
  if (o == "==") return a == b;
  if (o == "!=") return a != b;
  throw MeansError{"bad operator " + o};
}

[[nodiscard]] inline std::optional<u64> decode_bit_masks(u64 N, u64 immr, u64 imms) {
  const u64 low = ~imms & 0x3F;
  if (N == 0 && low == 0) return std::nullopt;
  // bit length of (N << 6) | low, minus one
  const size_t length = N ? bitlen(N) + 6 - 1 : bitlen(low) - 1;
  if (length < 1) return std::nullopt;
  if (length > 6) throw MeansError{"decodebitmasks: N " + std::to_string(N)};
  const u64 levels = (u64{1} << length) - 1, S = imms & levels, R = immr & levels;
  if (S == levels) return std::nullopt;
  const u64 esize = u64{1} << length, emask = ones(esize);
  u64 welem = S + 1 >= 64 ? M : (u64{1} << (S + 1)) - 1;
  if (R) welem = ((welem >> R) | shl64(welem, esize - R)) & emask;
  u64 o = 0;
  for (u64 k = 0; k < 64; k += esize) o |= welem << k;
  return o;
}

// The arities of the integer builtins; floating-point ones come from ieee::arity.
[[nodiscard]] inline int func_arity(const std::string &f) {
  static const std::unordered_map<std::string, int> funcs = {
      {"sext", 2}, {"zext", 2}, {"ult", 2}, {"ule", 2}, {"lshr", 2}, {"udiv", 2}, {"urem", 2}, {"mulh", 2},
      {"mulhu", 2}, {"mulhsu", 2}, {"load", 2}, {"clz", 1}, {"ctz", 1}, {"cpop", 1}, {"clmul", 2}, {"clmulh", 2},
      {"clmulr", 2}, {"undefined", 0}, {"fexc", 1}, {"idx", 1}, {"fits", 2}, {"decodebitmasks", 3}, {"crc32", 4},
      {"udiv128", 3}, {"urem128", 3}, {"sdiv128", 3}, {"srem128", 3}};
  auto it = funcs.find(f);
  return it != funcs.end() ? it->second : ieee::arity(f);
}

// A builtin on constants (fm_call): the value, nullopt for undefined; MeansError on a bad width or name.
[[nodiscard]] inline std::optional<u64> call(const std::string &f, const std::vector<u64> &a) {
  using u128 = unsigned __int128;
  using i128 = __int128;
  if (f == "sext") {
    const u64 w = a[0];
    u64 x = a[1];
    if (w < 1 || w > 64) throw MeansError{"sext width " + std::to_string(w)};
    if (w < 64) {
      x &= (u64{1} << w) - 1;
      if (x >> (w - 1)) x -= u64{1} << w;
    }
    return x;
  }
  if (f == "zext") {
    if (a[0] > 64) throw MeansError{"zext width " + std::to_string(a[0])};
    return a[0] == 64 ? a[1] : a[1] & ((u64{1} << a[0]) - 1);
  }
  if (f == "ult") return a[0] < a[1];
  if (f == "ule") return a[0] <= a[1];
  if (f == "lshr") return shr64(a[0], a[1]);
  if (f == "udiv" || f == "urem") {
    if (!a[1]) return std::nullopt;
    return f == "udiv" ? a[0] / a[1] : a[0] % a[1];
  }
  if (f == "mulhu") return static_cast<u64>((u128{a[0]} * a[1]) >> 64);
  if (f == "mulh") return static_cast<u64>((i128{sg(a[0])} * sg(a[1])) >> 64);
  if (f == "mulhsu") return static_cast<u64>((i128{sg(a[0])} * static_cast<i128>(a[1])) >> 64);
  if (f == "udiv128" || f == "urem128" || f == "sdiv128" || f == "srem128") {
    const u128 num = (u128{a[0]} << 64) | a[1];
    const u64 d = a[2];
    if (!d) return std::nullopt;
    if (f[0] == 's') {
      const bool nneg = a[0] >> 63, dneg = sg(d) < 0;
      const u128 an = nneg ? u128{0} - num : num, ad = dneg ? u64{0} - d : d;
      u128 q = an / ad, r = an % ad;
      if (nneg != dneg) q = u128{0} - q;
      if (nneg) r = u128{0} - r;
      return static_cast<u64>(f[1] == 'd' ? q : r);
    }
    return static_cast<u64>(f[1] == 'd' ? num / d : num % d);
  }
  if (f == "clz") return 64 - bitlen(a[0]);
  if (f == "ctz") return a[0] ? static_cast<u64>(std::countr_zero(a[0])) : 64;
  if (f == "cpop") return static_cast<u64>(std::popcount(a[0]));
  if (f == "crc32") {
    const u64 poly = a[0], v = a[2], nb = a[3];
    u64 acc = a[1] & 0xFFFFFFFF;
    if (nb > (u64{1} << 20)) throw MeansError{"crc32: " + std::to_string(nb) + " bytes"};
    for (u64 k = 0; k < 8 * nb; k++) {
      acc ^= k < 64 ? (v >> k) & 1 : 0;
      acc = (acc >> 1) ^ (acc & 1 ? poly : 0);
    }
    return acc;
  }
  if (f == "fits") {
    const u64 w = a[0];
    const int64_t v = sg(a[1]);
    if (w == 0) throw MeansError{"fits width 0"};
    if (w >= 64) return 1;
    const int64_t lim = int64_t{1} << (w - 1);
    return -lim <= v && v < lim;
  }
  if (f == "decodebitmasks") return decode_bit_masks(a[0], a[1], a[2]);
  if (f == "clmul" || f == "clmulh" || f == "clmulr") {
    u128 x = 0;
    for (int i = 0; i < 64; i++)
      if ((a[1] >> i) & 1) x ^= u128{a[0]} << i;
    return static_cast<u64>(f == "clmul" ? x : f == "clmulh" ? x >> 64 : x >> 63);
  }
  if (f.starts_with("fexc.")) return ieee::call(f.substr(5), true, a);
  if (ieee::arity(f) >= 0) return ieee::call(f, false, a);
  throw MeansError{f};
}

// ------------------------------------------------------------------ expressions and statements
namespace detail {
[[nodiscard]] inline int prec(const Tok &t) {
  if (t.k != 'o') return 0;
  static const std::unordered_map<std::string, int> p = {{"==", 1}, {"!=", 1}, {"<", 1}, {"<=", 1}, {">", 1}, {">=", 1},
                                                         {"|", 2}, {"^", 3}, {"&", 4}, {"<<", 5}, {">>", 5},
                                                         {"+", 6}, {"-", 6}, {"*", 7}, {"/", 7}, {"%", 7}};
  auto it = p.find(t.s);
  return it == p.end() ? 0 : it->second;
}

struct Bad {};

// The expression parser of means.c: the first error wins, as fiatm reports it.
struct Px {
  const Toks &t;
  size_t lo, n, p;
  std::string where;
  std::optional<std::string> msg;

  [[noreturn]] void fail(const std::string &what) {
    if (!msg) msg = where + ": " + what + " in " + text(t, lo, n);
    throw Bad{};
  }
  void expect(const char *o) {
    if (p >= n || !is_op(t[p], o)) fail(std::string("expected '") + o + "'");
    p++;
  }
  ExP atom() {
    if (p >= n) fail("expression ends early:");
    const Tok &x = t[p++];
    if (x.k == 'n') return konst(x.n);
    if (is_op(x, "(")) { auto e = ex(1); expect(")"); return e; }
    if (x.k == 'o' && (x.s == "-" || x.s == "~" || x.s == "!")) return node(Ex::un, x.s, {atom()});
    if (is_op(x, "$")) return leaf(Ex::v, "$");
    if (x.k == 'w') {
      if (p < n && is_op(t[p], "(")) {
        p++;
        std::vector<ExP> args;
        if (p < n && !is_op(t[p], ")")) {
          while (true) {
            args.push_back(ex(1));
            if (p < n && is_op(t[p], ",")) { p++; continue; }
            break;
          }
        } else if (p >= n) {
          fail("expression ends early:");
        }
        expect(")");
        if (func_arity(x.s) != static_cast<int>(args.size())) {
          if (!msg) msg = where + ": unknown function " + x.s + "/" + std::to_string(args.size());
          throw Bad{};
        }
        return node(Ex::call, x.s, std::move(args));
      }
      if (x.s == "undefined") return node(Ex::call, "undefined", {});
      if (p < n && is_op(t[p], "[")) {
        p++;
        auto e = ex(1);
        expect("]");
        return node(Ex::file, x.s, {e});
      }
      return leaf(Ex::v, x.s);
    }
    fail("unexpected '" + (x.k == 's' ? x.s : x.s) + "'");
  }
  ExP ex(int level) {
    auto a = atom();
    while (p < n && t[p].k == 'o' && prec(t[p]) >= level) {
      const std::string o = t[p].s;
      const int pl = prec(t[p]);
      p++;
      auto b = ex(pl + 1);
      a = node(Ex::bin, o, {a, b});
    }
    return a;
  }
};
}  // namespace detail

// The expression of tokens t[lo, hi).
[[nodiscard]] inline ExP parse_expr(const Toks &t, size_t lo, size_t hi, const std::string &where) {
  detail::Px P{t, lo, hi, lo, where, std::nullopt};
  try {
    auto e = P.ex(1);
    if (P.p != P.n) P.fail("trailing tokens");
    return e;
  } catch (const detail::Bad &) {
    throw MeansError{*P.msg};
  }
}

namespace detail {
// Top-level comma split of t[lo, hi): [lo, hi) ranges.
[[nodiscard]] inline std::vector<std::pair<size_t, size_t>> split_args(const Toks &t, size_t lo, size_t hi) {
  std::vector<std::pair<size_t, size_t>> parts;
  int d = 0;
  size_t start = lo;
  for (size_t i = lo; i < hi; i++) {
    const Tok &x = t[i];
    if (x.k == 'o' && (x.s == "(" || x.s == "[")) d++;
    if (x.k == 'o' && (x.s == ")" || x.s == "]")) d--;
    if (is_op(x, ",") && d == 0) { parts.emplace_back(start, i); start = i + 1; }
  }
  parts.emplace_back(start, hi);
  return parts;
}
}  // namespace detail

[[nodiscard]] inline St parse_stmt(const Toks &t, size_t lo, const std::string &where) {
  const size_t n = t.size() - lo;
  auto T = [&](size_t i) -> const Tok & { return t[lo + i]; };
  if (n && is_word(T(0), "trap")) {
    if (n != 2 || T(1).k != 's') throw MeansError{where + ": trap \"why\""};
    return St{St::trap, T(1).s, 0, 0, 0, {}, {}, {}, {}, {}, {}};
  }
  if (n > 2 && is_word(T(0), "store") && is_op(T(1), "(") && is_op(T(n - 1), ")")) {
    auto a = detail::split_args(t, lo + 2, lo + n - 1);
    if (a.size() != 3) throw MeansError{where + ": store(n, address, value)"};
    auto x = parse_expr(t, a[0].first, a[0].second, where);
    auto y = parse_expr(t, a[1].first, a[1].second, where);
    auto z = parse_expr(t, a[2].first, a[2].second, where);
    return St{St::store, {}, 0, 0, 0, {}, x, y, z, {}, {}};
  }
  if (n >= 3 && T(0).k == 'w' && is_op(T(1), "=")) return St{St::set, T(0).s, 0, 0, 0, {}, parse_expr(t, lo + 2, lo + n, where), {}, {}, {}, {}};
  if (n >= 5 && T(0).k == 'w' && is_op(T(1), "[")) {
    size_t j = 0;
    bool found = false;
    for (; j < n; j++)
      if (is_op(T(j), "=")) { found = true; break; }
    if (found && is_op(T(j - 1), "]")) {
      auto i = parse_expr(t, lo + 2, lo + j - 1, where);
      auto v = parse_expr(t, lo + j + 1, lo + n, where);
      return St{St::setf, T(0).s, 0, 0, 0, {}, i, v, {}, {}, {}};
    }
  }
  throw MeansError{where + ": not a meaning statement: " + text(t, lo)};
}

struct Line {
  Toks t;
  std::string where;
};

namespace detail {
[[nodiscard]] inline bool line_is(const Line &l, std::string_view w) { return l.t.size() == 1 && is_word(l.t[0], w); }

// Statements from line i up to `else` or `end` into body; returns that line's index.
inline size_t parse_block(const std::vector<Line> &lines, size_t i, const std::string &where_end, Body &body) {
  while (true) {
    if (i >= lines.size()) throw MeansError{where_end + ": means without end"};
    const auto &[t, where] = lines[i];
    if (line_is(lines[i], "end") || line_is(lines[i], "else")) return i;
    if (is_word(t[0], "if")) {
      auto c = parse_expr(t, 1, t.size(), where);
      Body th, el;
      i = parse_block(lines, i + 1, where_end, th);
      if (line_is(lines[i], "else")) i = parse_block(lines, i + 1, where_end, el);
      St s{St::if_, {}, 0, 0, 0, {}, c, {}, {}, std::move(th), std::move(el)};
      body.push_back(std::move(s));
      i++;
    } else {
      body.push_back(parse_stmt(t, 0, where));
      i++;
    }
  }
}
}  // namespace detail

// ------------------------------------------------------------------ SPEC 5 patterns
// A literal token, or a capture with an optional class; the first item is always a literal.
struct PItem {
  bool lit;
  Tok tok;
  std::string name;
  std::optional<std::string> cls;
};
using Pattern = std::vector<PItem>;

[[nodiscard]] inline Pattern pattern(const Toks &t, size_t lo, size_t hi) {
  Pattern p{{true, t[lo], {}, std::nullopt}};
  for (size_t i = lo + 1; i < hi;) {
    const Tok &x = t[i];
    if (x.k == 'w') {
      if (i + 2 < hi && is_op(t[i + 1], ":") && t[i + 2].k == 'w') {
        p.push_back({false, {}, x.s, t[i + 2].s});
        i += 3;
        continue;
      }
      p.push_back({false, {}, x.s, std::nullopt});
    } else if (x.k == 's') {
      p.push_back({true, Tok{'w', 0, x.s}, {}, std::nullopt});
    } else {
      p.push_back({true, x, {}, std::nullopt});
    }
    i++;
  }
  return p;
}

[[nodiscard]] inline std::string head_key(const Tok &t) { return t.k == 'n' ? std::to_string(t.n) : t.s; }

// ------------------------------------------------------------------ libraries
struct Rule;
struct Meaning {
  Pattern pat;
  Body body;
  std::string where;
  const Rule *rule = nullptr;
};
struct Rule {
  std::string where, file, head;
  Pattern pat;
  const Meaning *meaning = nullptr;
};

// What a pattern matched: the statement's tokens and the captures (name, lo, hi) in pattern order.
struct Cap {
  std::string name;
  size_t lo, hi;
};
struct Found {
  Toks t;
  std::vector<Cap> caps;
};

// os.path.normpath, as means.c spells it.
[[nodiscard]] inline std::string normpath(const std::string &p) {
  std::vector<std::string> parts;
  const bool ab = !p.empty() && p[0] == '/';
  size_t i = 0;
  while (i <= p.size()) {
    size_t j = p.find('/', i);
    if (j == std::string::npos) j = p.size();
    const std::string x = p.substr(i, j - i);
    i = j + 1;
    if (x.empty() || x == ".") continue;
    if (x == "..") {
      if (!parts.empty() && parts.back() != "..") parts.pop_back();
      else if (!ab) parts.push_back(x);
    } else {
      parts.push_back(x);
    }
  }
  std::string s = ab ? "/" : "";
  for (size_t k = 0; k < parts.size(); k++) s += (k ? "/" : "") + parts[k];
  return s.empty() ? "." : s;
}

// A table that keeps first-insertion order; a later insertion of the same key replaces in place.
template <class V> struct Ordered {
  std::vector<std::string> names;
  std::unordered_map<std::string, std::pair<size_t, V>> at;
  void put(const std::string &k, V v) {
    auto it = at.find(k);
    if (it != at.end()) it->second.second = std::move(v);
    else { at.emplace(k, std::pair{names.size(), std::move(v)}); names.push_back(k); }
  }
  [[nodiscard]] bool has(const std::string &k) const { return at.contains(k); }
  [[nodiscard]] const V &get(const std::string &k) const { return at.at(k).second; }
  [[nodiscard]] size_t order(const std::string &k) const { return at.at(k).first; }
  [[nodiscard]] size_t size() const { return names.size(); }
};

struct FileDecl { u64 count; std::optional<u64> zero; };
struct SliceDecl { std::string file; u64 lo; int64_t bits; std::string mode; };

inline std::string read_file(const std::string &p) {
  std::FILE *f = std::fopen(p.c_str(), "rb");
  if (!f) throw MeansError{p + ": cannot open"};
  std::string s;
  char buf[65536];
  size_t k;
  while ((k = std::fread(buf, 1, sizeof buf, f)) > 0) s.append(buf, k);
  const bool bad = std::ferror(f);
  std::fclose(f);
  if (bad) throw MeansError{p + ": cannot open"};
  // universal newlines, as Python's text mode reads it
  std::string o;
  o.reserve(s.size());
  for (size_t i = 0; i < s.size(); i++) {
    if (s[i] == '\r') { o += '\n'; if (i + 1 < s.size() && s[i + 1] == '\n') i++; }
    else o += s[i];
  }
  return o;
}

class Lib {
 public:
  std::unordered_map<std::string, std::pair<std::string, u64>> regs;  // name -> (class, value)
  std::unordered_map<std::string, u64> lets;
  std::deque<Rule> rules;
  std::deque<Meaning> standalone;
  std::deque<Meaning> attached;
  Ordered<FileDecl> files;
  Ordered<u64> scalars;  // name -> bits
  std::unordered_map<std::string, SliceDecl> slices;

  explicit Lib(const std::vector<std::string> &paths) {
    for (const auto &p : paths) load(p);
    for (size_t i = 0; i < rules.size(); i++) by_head_[rules[i].head].push_back(i);
    for (size_t i = 0; i < standalone.size(); i++) stand_head_[head_key(standalone[i].pat[0].tok)].push_back(i);
  }

  // The meaning of a statement as written and what it matched (fm_find).
  [[nodiscard]] std::optional<std::pair<const Meaning *, Found>> find(const std::string &stmt, bool portable) const {
    Toks t;
    try { t = lex(stmt, "?"); } catch (const MeansError &) { return std::nullopt; }
    if (t.empty() || t[0].k != 'w') return std::nullopt;
    static const std::vector<size_t> none;
    auto bsi = stand_head_.find(t[0].s), bri = by_head_.find(t[0].s);
    const auto &bs = bsi == stand_head_.end() ? none : bsi->second;
    const auto &br = bri == by_head_.end() ? none : bri->second;
    if (portable) {
      for (size_t k = bs.size(); k-- > 0;)
        if (auto f = match(standalone[bs[k]].pat, t)) return std::pair{&standalone[bs[k]], std::move(*f)};
      for (size_t k = br.size(); k-- > 0;) {
        const Rule &r = rules[br[k]];
        auto f = match(r.pat, t);
        if (f && r.meaning) {
          const size_t sl = r.file.rfind('/');
          if ((sl == std::string::npos ? r.file : r.file.substr(sl + 1)).starts_with("lira-")) return std::pair{r.meaning, std::move(*f)};
        }
      }
      return std::nullopt;
    }
    for (size_t k = br.size(); k-- > 0;) {
      const Rule &r = rules[br[k]];
      if (auto f = match(r.pat, t)) {
        if (r.meaning) return std::pair{r.meaning, std::move(*f)};
        break;
      }
    }
    for (size_t k = bs.size(); k-- > 0;)
      if (auto f = match(standalone[bs[k]].pat, t)) return std::pair{&standalone[bs[k]], std::move(*f)};
    return std::nullopt;
  }

  // The meaning with captures and names resolved and constants folded (fm_bind); `$` is pc.
  [[nodiscard]] Body bind(const Meaning &m, const Found &f, u64 pc) const;

 private:
  std::unordered_map<std::string, std::vector<size_t>> by_head_, stand_head_;
  std::unordered_set<std::string> seen_;

  std::optional<u64> constant(const ExP &e) const {
    switch (e->kind) {
      case Ex::k: return e->n;
      case Ex::v: {
        if (auto it = regs.find(e->s); it != regs.end()) return it->second.second;
        if (auto it = lets.find(e->s); it != lets.end()) return it->second;
        return std::nullopt;
      }
      case Ex::un: {
        auto a = constant(e->a[0]);
        if (!a) return std::nullopt;
        return unop(e->s, *a);
      }
      case Ex::bin: {
        auto a = constant(e->a[0]), b = constant(e->a[1]);
        if (!a || !b) return std::nullopt;
        return binop(e->s, *a, *b);
      }
      default: return std::nullopt;
    }
  }

  void let(const Toks &t, const std::string &where) {
    const size_t n = t.size();
    const std::string name = head_key(t[1]);
    try {
      if (n >= 6 && is_op(t[2], ":") && t[3].k == 'w' && is_op(t[4], "=")) {
        if (auto v = constant(parse_expr(t, 5, n, where))) regs[name] = {t[3].s, *v};
      } else if (n >= 4 && is_op(t[2], "=")) {
        if (auto v = constant(parse_expr(t, 3, n, where))) lets[name] = *v;
      }
    } catch (const MeansError &) {
    }
  }

  void state(const Toks &t0, const std::string &where) {
    const size_t n = t0.size() - 1;
    auto t = [&](size_t i) -> const Tok & { return t0[i + 1]; };
    if (is_word(t0[0], "slice")) {
      if (n == 10 && is_op(t(1), "=") && is_op(t(3), "[") && t(4).k == 'n' && is_op(t(5), ":") && t(6).k == 'n' &&
          is_op(t(7), "]") && is_word(t(8), "write") && t(9).k == 'w' && (t(9).s == "zext" || t(9).s == "merge" || t(9).s == "sext") &&
          t(0).k == 'w' && t(2).k == 'w') {
        slices[t(0).s] = {t(2).s, t(4).n, static_cast<int64_t>(t(6).n - t(4).n), t(9).s};
        return;
      }
      throw MeansError{where + ": slice CLASS = FILE[LO:HI] write zext|merge|sext"};
    }
    if ((n == 4 || n == 6) && t(0).k == 'w' && is_op(t(1), "[") && t(2).k == 'n' && is_op(t(3), "]") &&
        (n == 4 || (is_word(t(4), "zero") && t(5).k == 'n'))) {
      files.put(t(0).s, FileDecl{t(2).n, n == 6 ? std::optional<u64>(t(5).n) : std::nullopt});
      return;
    }
    bool ok = n >= 3 && t(n - 1).k == 'n' && is_op(t(n - 2), ":");
    for (size_t i = 0; i + 2 < n; i++) {
      if (!ok) break;
      ok = i % 2 == 0 ? t(i).k == 'w' : is_op(t(i), ",");
    }
    if (ok && (n - 2) % 2 == 1) {
      for (size_t i = 0; i + 2 < n; i += 2) scalars.put(t(i).s, t(n - 1).n);
      return;
    }
    throw MeansError{where + ": state FILE[N] [zero K]  or  state NAME, ... : BITS"};
  }

  size_t means(const std::vector<Line> &lines, size_t i, Rule *last) {
    const auto &[t, where] = lines[i];
    size_t k = 0;
    bool arrow = false;
    for (; k < t.size(); k++)
      if (is_op(t[k], "=>")) { arrow = true; break; }
    if (arrow) {
      Meaning m;
      m.pat = k > 1 ? pattern(t, 1, k) : pattern(t, k, k + 1);
      if (k == t.size() - 1) i = detail::parse_block(lines, i + 1, where, m.body);
      else m.body.push_back(parse_stmt(t, k + 1, where));
      m.where = where;
      standalone.push_back(std::move(m));
      return i;
    }
    if (!last) throw MeansError{where + ": an attached meaning must follow its rule (or write means PATTERN => ...)"};
    Body body;
    if (t.size() == 1) i = detail::parse_block(lines, i + 1, where, body);
    else body.push_back(parse_stmt(t, 1, where));
    if (last->meaning) throw MeansError{where + ": rule " + last->where + " already has a meaning"};
    attached.push_back(Meaning{last->pat, std::move(body), where, last});
    last->meaning = &attached.back();
    return i;
  }

  // From a block opener at i, the index of its matching `end` (if/rule nesting).
  static size_t skip(const std::vector<Line> &lines, size_t i) {
    int d = 1;
    while (d) {
      i++;
      if (i >= lines.size()) return lines.size() - 1;
      const Toks &t = lines[i].t;
      bool arrow = false;
      for (const auto &x : t) arrow = arrow || is_op(x, "=>");
      if (is_word(t[0], "if") || (is_word(t[0], "rule") && !arrow)) d++;
      else if (detail::line_is(lines[i], "end")) d--;
    }
    return i;
  }

  void load(const std::string &path0) {
    const std::string ip = normpath(path0);
    if (seen_.contains(ip)) return;
    seen_.insert(ip);
    const std::string src = read_file(ip);
    std::vector<Line> lines;
    size_t no = 1, s = 0;
    while (true) {
      size_t e = src.find('\n', s);
      const std::string line = src.substr(s, e == std::string::npos ? std::string::npos : e - s);
      std::string where = ip + ":" + std::to_string(no);
      Toks t = lex(line, where);
      if (!t.empty()) lines.push_back({std::move(t), std::move(where)});
      if (e == std::string::npos) break;
      s = e + 1;
      no++;
    }
    Rule *last = nullptr;
    for (size_t i = 0; i < lines.size(); i++) {
      const Toks &t = lines[i].t;
      const std::string &where = lines[i].where;
      const Tok &h = t[0];
      if (is_op(h, "@")) continue;
      const bool label = t.size() == 2 && is_op(t[1], ":");
      size_t arrow = t.size();
      for (size_t j = 0; j < t.size(); j++)
        if (is_op(t[j], "=>")) { arrow = j; break; }
      if (is_word(h, "include") && t.size() == 2 && t[1].k == 's') {
        std::string inc = t[1].s;
        if (!inc.starts_with("/")) {
          const size_t d = ip.rfind('/');
          if (d != std::string::npos && d > 0) inc = ip.substr(0, d) + "/" + inc;
        }
        load(inc);
        last = nullptr;
      } else if (is_word(h, "let") && t.size() >= 4) {
        let(t, where);
        last = nullptr;
      } else if (h.k == 'w' && (h.s == "state" || h.s == "slice") && !label) {
        state(t, where);
      } else if (is_word(h, "means") && !label) {
        i = means(lines, i, last);
        last = nullptr;
      } else if (is_word(h, "rule")) {
        if (t.size() == 1) {
          i = skip(lines, i);
          last = nullptr;
        } else {
          rules.push_back(Rule{where, ip, head_key(t[1]), pattern(t, 1, std::max<size_t>(arrow, 2)), nullptr});
          last = &rules.back();
          if (arrow == t.size()) i = skip(lines, i);
        }
      } else {
        last = nullptr;
      }
    }
  }

  std::optional<Found> match(const Pattern &pat, const Toks &t) const {
    if (pat.size() > 32) return std::nullopt;
    std::vector<Cap> caps;
    const size_t nt = t.size();
    std::function<bool(size_t, size_t)> go = [&](size_t pi, size_t ti) -> bool {
      if (pi == pat.size()) return ti == nt;
      const PItem &k = pat[pi];
      if (k.lit) return ti < nt && t[ti] == k.tok && go(pi + 1, ti + 1);
      if (k.cls) {
        if (ti < nt && t[ti].k == 'w') {
          auto r = regs.find(t[ti].s);
          if (r != regs.end() && r->second.first == *k.cls) {
            caps.push_back({k.name, ti, ti + 1});
            if (go(pi + 1, ti + 1)) return true;
            caps.pop_back();
          }
        }
        return false;
      }
      int d = 0;
      for (size_t e = ti; e < nt; e++) {
        const Tok &x = t[e];
        if (x.k == 'o' && (x.s == "(" || x.s == "[")) d++;
        if (x.k == 'o' && (x.s == ")" || x.s == "]")) d--;
        if (d < 0 || (is_op(x, ",") && d == 0)) return false;
        if (d == 0) {
          caps.push_back({k.name, ti, e + 1});
          if (go(pi + 1, e + 1)) return true;
          caps.pop_back();
        }
      }
      return false;
    };
    if (!go(0, 0)) return std::nullopt;
    return Found{t, std::move(caps)};
  }
};

// ------------------------------------------------------------------ binding
namespace detail {
class Binder {
 public:
  Binder(const Lib &L, const Meaning &m, const Found &f, u64 pc) : L(L), m(m), f(f), pc(pc) {}

  Body run() {
    Body out;
    stmts(m.body, out);
    return ends_at_trap(out);
  }

 private:
  const Lib &L;
  const Meaning &m;
  const Found &f;
  u64 pc;
  std::vector<std::string> temps;
  std::map<size_t, ExP> capx;

  [[nodiscard]] std::optional<u64> label(const std::string &n) const { return n == "$" ? std::optional<u64>(pc) : std::nullopt; }

  [[nodiscard]] int cap_index(const std::string &n) const {
    for (size_t i = f.caps.size(); i-- > 0;)
      if (f.caps[i].name == n) return static_cast<int>(i);
    return -1;
  }

  ExP reg_of(const std::string &name) const {
    const auto &[cls, v] = L.regs.at(name);
    if (auto it = L.slices.find(cls); it != L.slices.end()) return regx(it->second.file, v, it->second.lo, it->second.bits, it->second.mode);
    if (!L.files.has(cls)) throw MeansError{"no state for register class " + cls + " (write `state " + cls + "[N]`)"};
    return regx(cls, v, 0, 64, "zext");
  }

  ExP name_free(const ExP &e) const {
    switch (e->kind) {
      case Ex::v: {
        if (L.regs.contains(e->s)) return reg_of(e->s);
        if (auto v = label(e->s)) return konst(*v);
        if (auto it = L.lets.find(e->s); it != L.lets.end()) return konst(it->second);
        throw MeansError{m.where + ": unknown name " + e->s + " in operand"};
      }
      case Ex::un: return node(Ex::un, e->s, {name_free(e->a[0])});
      case Ex::bin: {
        auto a = name_free(e->a[0]);
        auto b = name_free(e->a[1]);
        return node(Ex::bin, e->s, {a, b});
      }
      case Ex::call: {
        std::vector<ExP> a;
        for (const auto &x : e->a) a.push_back(name_free(x));
        return node(Ex::call, e->s, std::move(a));
      }
      default: return e;
    }
  }

  ExP capture(size_t ci) {
    if (auto it = capx.find(ci); it != capx.end()) return it->second;
    const auto &[name, lo, hi] = f.caps[ci];
    const Toks &t = f.t;
    ExP x = hi - lo == 1 && t[lo].k == 'w' && L.regs.contains(t[lo].s) ? reg_of(t[lo].s) : name_free(parse_expr(t, lo, hi, m.where));
    capx[ci] = x;
    return x;
  }

  [[nodiscard]] bool zero_reg(const Ex &r) const {
    if (!L.files.has(r.s)) return false;
    const auto &fd = L.files.get(r.s);
    return fd.zero && r.n == *fd.zero;
  }

  ExP fold(const ExP &e) const {
    switch (e->kind) {
      case Ex::reg: return zero_reg(*e) ? konst(0) : e;
      case Ex::un: return e->a[0]->kind == Ex::k ? konst(unop(e->s, e->a[0]->n)) : e;
      case Ex::bin:
        if (e->a[0]->kind == Ex::k && e->a[1]->kind == Ex::k) {
          if ((e->s == "/" || e->s == "%") && e->a[1]->n == 0) return leaf(Ex::undef);
          return konst(*binop(e->s, e->a[0]->n, e->a[1]->n));
        }
        return e;
      case Ex::call: {
        if (e->s == "load") return e;
        std::vector<u64> a;
        for (const auto &x : e->a) {
          if (x->kind != Ex::k) return e;
          a.push_back(x->n);
        }
        auto v = call(e->s, a);
        return v ? konst(*v) : leaf(Ex::undef);
      }
      default: return e;
    }
  }

  ExP fix(const ExP &e) const {
    switch (e->kind) {
      case Ex::reg: return fold(e);
      case Ex::un: return fold(node(Ex::un, e->s, {fix(e->a[0])}));
      case Ex::bin: {
        auto a = fix(e->a[0]);
        auto b = fix(e->a[1]);
        return fold(node(Ex::bin, e->s, {a, b}));
      }
      case Ex::call: {
        std::vector<ExP> a;
        for (const auto &x : e->a) a.push_back(fix(x));
        return fold(node(Ex::call, e->s, std::move(a)));
      }
      default: return e;
    }
  }

  [[nodiscard]] bool is_temp(const std::string &n) const { return std::find(temps.begin(), temps.end(), n) != temps.end(); }

  ExP expr(const ExP &e) {
    switch (e->kind) {
      case Ex::k: return e;
      case Ex::v: {
        const std::string &n = e->s;
        if (is_temp(n)) return leaf(Ex::tmp, n);
        if (int ci = cap_index(n); ci >= 0) return capture(static_cast<size_t>(ci));
        if (n == "pc") return leaf(Ex::pc);
        if (n == "pc.next") return leaf(Ex::pcn);
        if (L.scalars.has(n)) return leaf(Ex::st, n);
        if (L.regs.contains(n)) return reg_of(n);
        if (auto v = label(n)) return konst(*v);
        if (auto it = L.lets.find(n); it != L.lets.end()) return konst(it->second);
        throw MeansError{m.where + ": unknown name " + n};
      }
      case Ex::file: return fold(filereg(e->s, e->a[0]));
      case Ex::un: return fold(node(Ex::un, e->s, {expr(e->a[0])}));
      case Ex::bin: {
        auto a = expr(e->a[0]);
        auto b = expr(e->a[1]);
        return fold(node(Ex::bin, e->s, {a, b}));
      }
      case Ex::call: {
        const std::string &fn = e->s;
        if (fn == "undefined") return leaf(Ex::undef);
        if (fn == "idx") {
          const auto &a = e->a;
          const int ci = a.size() == 1 && a[0]->kind == Ex::v ? cap_index(a[0]->s) : -1;
          if (ci < 0) throw MeansError{m.where + ": idx takes a register operand"};
          auto r = capture(static_cast<size_t>(ci));
          if (r->kind != Ex::reg) throw MeansError{m.where + ": idx(" + a[0]->s + "): not a register"};
          return konst(r->n);
        }
        if (fn == "fexc") {
          const auto &a = e->a;
          if (a.size() != 1 || a[0]->kind != Ex::call || ieee::arity(a[0]->s) < 0) throw MeansError{m.where + ": fexc takes one floating-point operation"};
          std::vector<ExP> args;
          for (const auto &x : a[0]->a) args.push_back(expr(x));
          return fold(node(Ex::call, "fexc." + a[0]->s, std::move(args)));
        }
        std::vector<ExP> args;
        for (const auto &x : e->a) args.push_back(expr(x));
        return fold(node(Ex::call, fn, std::move(args)));
      }
      default: throw MeansError{"bad expression"};
    }
  }

  ExP filereg(const std::string &fl, const ExP &ie) {
    if (!L.files.has(fl)) throw MeansError{m.where + ": " + fl + "[...]: no state file " + fl};
    auto i = fix(expr(ie));
    if (i->kind != Ex::k || i->n >= L.files.get(fl).count) throw MeansError{m.where + ": " + fl + "[...]: the index must be a constant register number"};
    return regx(fl, i->n, 0, 64, "zext");
  }

  St wreg(const ExP &r, ExP v) const {
    if (zero_reg(*r)) return St{St::wtmp, ".discard", 0, 0, 0, {}, std::move(v), {}, {}, {}, {}};
    return St{St::wreg, r->s, r->n, r->lo, r->bits, r->mode, std::move(v), {}, {}, {}, {}};
  }

  void stmts(const Body &body, Body &out) {
    for (const St &st : body) {
      switch (st.kind) {
        case St::trap: out.push_back(st); break;
        case St::store: {
          auto n = fix(expr(st.a));
          auto a = fix(expr(st.b));
          auto v = fix(expr(st.c));
          out.push_back(St{St::store, {}, 0, 0, 0, {}, n, a, v, {}, {}});
          break;
        }
        case St::setf: {
          auto r = filereg(st.s, st.a);
          out.push_back(wreg(r, fix(expr(st.b))));
          break;
        }
        case St::if_: {
          auto c = fix(expr(st.a));
          if (c->kind == Ex::k) {
            stmts(c->n ? st.th : st.el, out);
          } else {
            Body th, el;
            stmts(st.th, th);
            stmts(st.el, el);
            out.push_back(St{St::if_, {}, 0, 0, 0, {}, c, {}, {}, std::move(th), std::move(el)});
          }
          break;
        }
        default: {  // set
          const std::string &n = st.s;
          auto v = fix(expr(st.a));
          const int ci = cap_index(n);
          if (n == "pc") {
            out.push_back(St{St::wpc, {}, 0, 0, 0, {}, v, {}, {}, {}, {}});
          } else if (ci >= 0) {
            auto r = capture(static_cast<size_t>(ci));
            if (r->kind != Ex::reg) throw MeansError{m.where + ": cannot write operand " + n + ": it is not a register"};
            out.push_back(wreg(r, v));
          } else if (L.scalars.has(n)) {
            out.push_back(St{St::wst, n, 0, 0, 0, {}, v, {}, {}, {}, {}});
          } else if (L.regs.contains(n)) {
            out.push_back(wreg(reg_of(n), v));
          } else {
            if (!is_temp(n)) {
              if (temps.size() == 256) throw MeansError{"too many temporaries"};
              temps.push_back(n);
            }
            out.push_back(St{St::wtmp, n, 0, 0, 0, {}, v, {}, {}, {}, {}});
          }
        }
      }
    }
  }

  static bool traps(const Body &b) {
    for (const auto &x : b)
      if (x.kind == St::trap || (x.kind == St::if_ && (traps(x.th) || traps(x.el)))) return true;
    return false;
  }

  // Nothing runs after a trap: statements after an `if` that traps move into both arms.
  static Body ends_at_trap(const Body &b) {
    Body out;
    for (size_t j = 0; j < b.size(); j++) {
      const St &x = b[j];
      if (x.kind == St::trap) { out.push_back(x); return out; }
      if (x.kind == St::if_ && j + 1 < b.size() && traps({x})) {
        Body th = x.th, el = x.el;
        th.insert(th.end(), b.begin() + static_cast<ptrdiff_t>(j) + 1, b.end());
        el.insert(el.end(), b.begin() + static_cast<ptrdiff_t>(j) + 1, b.end());
        out.push_back(St{St::if_, {}, 0, 0, 0, {}, x.a, {}, {}, ends_at_trap(th), ends_at_trap(el)});
        return out;
      }
      out.push_back(x);
    }
    return out;
  }
};
}  // namespace detail

inline Body Lib::bind(const Meaning &m, const Found &f, u64 pc) const { return detail::Binder(*this, m, f, pc).run(); }

// ------------------------------------------------------------------ Python notation (fm_ir_repr)
[[nodiscard]] inline std::string rstr(const std::string &v) {
  const char q = v.find('\'') != std::string::npos && v.find('"') == std::string::npos ? '"' : '\'';
  std::string s(1, q);
  for (char c : v) {
    if (c == '\\') s += "\\\\";
    else if (c == q) { s += '\\'; s += c; }
    else s += c;
  }
  return s + q;
}

[[nodiscard]] inline std::string rx(const Ex &x) {
  switch (x.kind) {
    case Ex::k: return "('k', " + std::to_string(x.n) + ")";
    case Ex::reg: return "('reg', " + rstr(x.s) + ", " + std::to_string(x.n) + ", " + std::to_string(x.lo) + ", " + std::to_string(x.bits) + ", " + rstr(x.mode) + ")";
    case Ex::st: return "('st', " + rstr(x.s) + ")";
    case Ex::tmp: return "('tmp', " + rstr(x.s) + ")";
    case Ex::v: return "('v', " + rstr(x.s) + ")";
    case Ex::pc: return "('pc',)";
    case Ex::pcn: return "('pcn',)";
    case Ex::undef: return "('undef',)";
    case Ex::file: return "('file', " + rstr(x.s) + ", " + rx(*x.a[0]) + ")";
    case Ex::un: return "('un', " + rstr(x.s) + ", " + rx(*x.a[0]) + ")";
    case Ex::bin: return "('bin', " + rstr(x.s) + ", " + rx(*x.a[0]) + ", " + rx(*x.a[1]) + ")";
    case Ex::call: {
      std::string s = "('call', " + rstr(x.s) + ", [";
      for (size_t i = 0; i < x.a.size(); i++) s += (i ? ", " : "") + rx(*x.a[i]);
      return s + "])";
    }
  }
  return "?";
}

[[nodiscard]] inline std::string ir_repr(const Body &body);
[[nodiscard]] inline std::string rs(const St &s) {
  switch (s.kind) {
    case St::trap: return "('trap', " + rstr(s.s) + ")";
    case St::store: return "('store', " + rx(*s.a) + ", " + rx(*s.b) + ", " + rx(*s.c) + ")";
    case St::wreg: return "('wreg', " + rstr(s.s) + ", " + std::to_string(s.i) + ", " + std::to_string(s.lo) + ", " + std::to_string(s.bits) + ", " + rstr(s.mode) + ", " + rx(*s.a) + ")";
    case St::wst: return "('wst', " + rstr(s.s) + ", " + rx(*s.a) + ")";
    case St::wtmp: return "('wtmp', " + rstr(s.s) + ", " + rx(*s.a) + ")";
    case St::set: return "('set', " + rstr(s.s) + ", " + rx(*s.a) + ")";
    case St::wpc: return "('wpc', " + rx(*s.a) + ")";
    case St::setf: return "('setf', " + rstr(s.s) + ", " + rx(*s.a) + ", " + rx(*s.b) + ")";
    case St::if_: return "('if', " + rx(*s.a) + ", " + ir_repr(s.th) + ", " + ir_repr(s.el) + ")";
  }
  return "?";
}
[[nodiscard]] inline std::string ir_repr(const Body &body) {
  std::string s = "[";
  for (size_t i = 0; i < body.size(); i++) s += (i ? ", " : "") + rs(body[i]);
  return s + "]";
}

}  // namespace fiat::meanings
