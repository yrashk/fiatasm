// fiat/engine.hpp – C++20 engine port of Fiat (docs/PORTS.md, #140). Header-only.
//
// Layer: port L0 (tokens), L1 (model) and L2 (execution) of SPEC.md sections 1-6, 10.2 and 12.
// Invariants: output is byte-identical to build/fiat0 (make portcheck); every value is a wrapping
// int64; no unordered-container iteration order reaches output. Function names follow
// seed/fiat0.c (lex, load, parse, match, inst, fit, apply, exec, settle, load_unit).
// Modern C++: tokens are a std::variant, ids are strong types (Ident<Tag>), file access is a
// Reader concept, fatal errors and unit diagnostics are exceptions.
#pragma once
#include <algorithm>
#include <cctype>
#include <concepts>
#include <cstdint>
#include <fstream>
#include <functional>
#include <iterator>
#include <memory>
#include <optional>
#include <span>
#include <sstream>
#include <string>
#include <string_view>
#include <unordered_map>
#include <utility>
#include <variant>
#include <vector>

namespace fiat {

// ------------------------------------------------------------------ strong ids
template <class Tag> struct Ident {
  int32_t v = -1;
  constexpr explicit operator bool() const { return v >= 0; }
  constexpr bool operator==(const Ident &) const = default;
};
using SymId = Ident<struct SymTag>;
using NodeId = Ident<struct NodeTag>;
using RuleId = Ident<struct RuleTag>;
using ShapeId = Ident<struct ShapeTag>;
template <class T> concept StrongId = requires(T t) { { t.v } -> std::convertible_to<int32_t>; };
template <StrongId I, class T> T &at(std::vector<T> &v, I i) { return v[static_cast<size_t>(i.v)]; }
template <StrongId I, class T> const T &at(const std::vector<T> &v, I i) { return v[static_cast<size_t>(i.v)]; }

// ------------------------------------------------------------------ tokens (L0)
struct Tok;
using Toks = std::vector<Tok>;
using SharedToks = std::shared_ptr<const Toks>;
struct Num { int64_t v; };
struct Pos { int64_t v; };
struct Str { std::shared_ptr<const std::string> s; };
struct Id { SymId sym; bool local = false; };   // local: a local name already given its scope
struct Op { const char *s; };                    // one of OPS, compared by pointer
struct Grp { SharedToks g; };
struct Tok { std::variant<Num, Str, Id, Op, Pos, Grp> v; };

template <class T> concept TokenKind =
  std::same_as<T, Num> || std::same_as<T, Str> || std::same_as<T, Id> || std::same_as<T, Op> || std::same_as<T, Pos> || std::same_as<T, Grp>;
template <TokenKind T> const T *as(const Tok &t) { return std::get_if<T>(&t.v); }
template <TokenKind T> bool is(const Tok &t) { return std::holds_alternative<T>(t.v); }

inline constexpr const char *OPS[] = {"=>", "<<", ">>", "==", "!=", "<=", ">=", "-", "+", "*", "/", "%", "&", "|", "^", "~", "!",
                                      "<", ">", "=", "(", ")", "[", "]", ",", ":", "$", "@", "#", "{", "}", "?"};
inline const char *op_of(std::string_view s) {
  for (const char *o : OPS) if (s.size() == (o[1] ? 2u : 1u) && s[0] == o[0] && (s.size() == 1 || s[1] == o[1])) return o;
  static const char nul[] = "";
  return s.size() == 1 && s[0] == 0 ? nul : nullptr;
}
inline const char *const O_ARROW = op_of("=>"), *const O_BAR = op_of("|"), *const O_COLON = op_of(":"), *const O_COMMA = op_of(","),
  *const O_LB = op_of("["), *const O_RB = op_of("]"), *const O_LP = op_of("("), *const O_RP = op_of(")"), *const O_DOLLAR = op_of("$"),
  *const O_EQ = op_of("="), *const O_Q = op_of("?"), *const O_AT = op_of("@"), *const O_MINUS = op_of("-"), *const O_TILDE = op_of("~"),
  *const O_BANG = op_of("!");
inline bool is_op(const Tok &t, const char *o) { auto p = as<Op>(t); return p && p->s == o; }

template <class... F> struct overloaded : F... { using F::operator()...; };

inline bool same_t(std::span<const Tok> a, std::span<const Tok> b, const char *exclude = nullptr) {
  if (a.size() != b.size()) return false;
  for (size_t i = 0; i < a.size(); i++) {
    const auto &x = a[i].v, &y = b[i].v;   // hot: get_if on known kinds, not visit
    if (x.index() != y.index()) return false;
    if (auto p = std::get_if<Id>(&x)) { if (p->sym != std::get_if<Id>(&y)->sym) return false; }
    else if (auto p = std::get_if<Op>(&x)) { if (p->s != std::get_if<Op>(&y)->s || p->s == exclude) return false; }
    else if (auto p = std::get_if<Num>(&x)) { if (p->v != std::get_if<Num>(&y)->v) return false; }
    else if (auto p = std::get_if<Pos>(&x)) { if (p->v != std::get_if<Pos>(&y)->v) return false; }
    else if (auto p = std::get_if<Str>(&x)) { if (*p->s != *std::get_if<Str>(&y)->s) return false; }
    else if (!same_t(*std::get_if<Grp>(&x)->g, *std::get_if<Grp>(&y)->g, exclude)) return false;
  }
  return true;
}

// ------------------------------------------------------------------ values
enum class St : uint8_t { Unk, Int, Bytes };
struct Val {
  St st = St::Unk;
  int64_t k = 0, v = 0;                         // Bytes: v is the length
  std::shared_ptr<const std::string> b;
  SymId cls;
  bool operator==(const Val &o) const {
    return st == o.st && k == o.k && v == o.v && cls == o.cls && (st != St::Bytes || b == o.b || *b == *o.b);
  }
};
inline Val int_val(int64_t v, int64_t k = 0) { return {St::Int, k, v, nullptr, {}}; }
inline Val bytes_val(std::shared_ptr<const std::string> b) { auto n = static_cast<int64_t>(b->size()); return {St::Bytes, 0, n, std::move(b), {}}; }
inline Val nocls(Val a) { a.cls = {}; return a; }
inline int64_t wrap_add(int64_t a, int64_t b) { return static_cast<int64_t>(static_cast<uint64_t>(a) + static_cast<uint64_t>(b)); }
inline int64_t wrap_sub(int64_t a, int64_t b) { return static_cast<int64_t>(static_cast<uint64_t>(a) - static_cast<uint64_t>(b)); }
inline int64_t wrap_mul(int64_t a, int64_t b) { return static_cast<int64_t>(static_cast<uint64_t>(a) * static_cast<uint64_t>(b)); }

// ------------------------------------------------------------------ the model (L1)
struct Where { std::shared_ptr<const std::string> file; int64_t line = 0; };
struct Sym {
  std::string name;
  Val val, old; int64_t round = 0, rround = 0;
  RuleId rules, over;
  bool ghost = false, capd = false;
  Val gval, glast; int64_t ground = 0, gflow = 0, floor = 0;
  std::shared_ptr<const std::string> ubytes;
};
struct Pat { bool lit; Tok t; SymId cap; SymId cls; };
struct Arm { Toks guard; std::vector<NodeId> body; };
// A meaning (SPEC 15): what a statement does, for tools; the engine never runs it. has_pat: a
// standalone meaning keyed by pat; otherwise it follows its rule. lines: its body, if/else/end included.
struct Meaning { bool has_pat = false; std::vector<Pat> pat; std::vector<Toks> lines; Where w; };
struct Decl { std::string kind; Toks t; Where w; };           // a `state` or `slice` declaration (SPEC 15)
using Extra = std::variant<Decl, std::shared_ptr<const Meaning>>;
struct Rule { std::vector<Pat> pat; std::vector<Arm> arms; RuleId older; bool over = false; Where w; std::shared_ptr<const Meaning> means; };
struct Not { SymId has; std::vector<Pat> pat; };
struct SLine { SymId many; int64_t lo = 0, hi = 0; std::vector<Not> nots; std::vector<Pat> pat; };   // hi < 0: block
struct Shape { std::vector<SLine> l; Toks guard; std::vector<NodeId> body; ShapeId older; Where w; };
enum class Kind : uint8_t { Stmt, If, Rule, Shape };
struct Node { Kind k = Kind::Stmt; RuleId rule; ShapeId shape; SharedToks t; std::vector<NodeId> a, b; Where w; };

// ------------------------------------------------------------------ captures and items
struct Cap;
using Caps = std::shared_ptr<const Cap>;
struct Item { NodeId n; Caps caps; bool hasd; int64_t d; std::shared_ptr<const std::string> path; };
using Items = std::shared_ptr<const std::vector<Item>>;
struct Cap { SymId name; SharedToks t; Items items; Caps next; };
inline Caps lookup(Caps c, SymId s) { for (; c; c = c->next) if (c->name == s) return c; return nullptr; }
inline Caps bind_cap(Caps c, SymId s, SharedToks t, Items items = nullptr) { return std::make_shared<const Cap>(Cap{s, std::move(t), std::move(items), std::move(c)}); }
inline SharedToks share(std::span<const Tok> t) { return std::make_shared<const Toks>(t.begin(), t.end()); }

// ------------------------------------------------------------------ errors and files
struct Die { std::string message; };                 // fiat0: "fiat: MESSAGE", exit 1
struct Diagnostics { std::vector<std::string> lines; };
[[noreturn]] inline void die(const Where &w, const std::string &m) {
  throw Die{w.file ? *w.file + ":" + std::to_string(w.line) + ": " + m : m};
}
template <class F> concept Reader = std::invocable<F, const std::string &> &&
  std::convertible_to<std::invoke_result_t<F, const std::string &>, std::optional<std::string>>;
inline std::optional<std::string> read_file(const std::string &p) {
  std::ifstream f(p, std::ios::binary);
  if (!f) return std::nullopt;
  std::ostringstream s; s << f.rdbuf();
  if (f.bad()) return std::nullopt;
  return s.str();
}
struct Ctx {
  std::vector<std::string> args, src_overs;
  bool loading_overlay = false;
  std::function<std::optional<std::string>(const std::string &)> read;
};

struct TransparentHash {
  using is_transparent = void;
  size_t operator()(std::string_view s) const { return std::hash<std::string_view>{}(s); }
};

class World {
 public:
  std::shared_ptr<Ctx> ctx;
  std::vector<Sym> syms;
  std::vector<Node> nodes;
  std::vector<Rule> rules;
  std::vector<Shape> shapes;
  std::string out;
  std::vector<std::string> errs;

  explicit World(std::shared_ptr<Ctx> c) : ctx(std::move(c)) {
    for (auto [p, s] : {std::pair{&k_end, "end"}, {&k_else, "else"}, {&k_if, "if"}, {&k_rule, "rule"}, {&k_let, "let"}, {&k_emit, "emit"},
                        {&k_fill, "fill"}, {&k_org, "org"}, {&k_assert, "assert"}, {&k_ghost, "ghost"}, {&k_next, "next"},
                        {&k_include, "include"}, {&k_with, "with"}, {&k_use, "use"}, {&k_as, "as"}, {&k_bytes, "bytes"},
                        {&k_known, "known"}, {&k_has, "has"}, {&k_last, "last"}, {&k_fits, "fits"}, {&k_len, "len"}, {&k_file, "file"},
                        {&k_arg, "arg"}, {&k_means, "means"}, {&k_state, "state"}, {&k_slice, "slice"}})
      *p = sy(s);
    scope = sy("");
  }

  SymId sy(std::string_view s) {
    if (auto i = tab.find(s); i != tab.end()) return i->second;
    { Sym y; y.name = std::string(s); syms.push_back(std::move(y)); }
    SymId id{static_cast<int32_t>(syms.size() - 1)};
    tab.emplace(std::string(s), id);
    return id;
  }
  Sym &S(SymId s) { return at(syms, s); }

  // ---------------------------------------------------------------- source (L0)
  Toks lex(std::string_view s, const Where &w) {
    Toks o;
    size_t i = 0, e = s.size();
    auto idc = [](unsigned char c) { return std::isalnum(c) || c == '_' || c == '.'; };
    auto hexv = [](unsigned char c) -> unsigned { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : 99; };
    while (i < e) {
      unsigned char c = static_cast<unsigned char>(s[i]);
      if (c == ' ' || c == '\t' || c == '\r') { i++; continue; }
      if (c == ';') break;
      if (c >= '0' && c <= '9') {
        unsigned base = 10; size_t d = i;
        if (c == '0' && i + 2 < e && (s[i + 1] | 32) == 'x' && (hexv(s[i + 2]) < 16 || s[i + 2] == '_')) base = 16, d = i + 2;
        else if (c == '0' && i + 2 < e && (s[i + 1] | 32) == 'b' && (s[i + 2] == '0' || s[i + 2] == '1' || s[i + 2] == '_')) base = 2, d = i + 2;
        uint64_t v = 0;
        for (; d < e && (s[d] == '_' || hexv(s[d]) < base); d++) if (s[d] != '_') v = v * base + hexv(s[d]);
        o.push_back({Num{static_cast<int64_t>(v)}}); i = d;
      } else if (idc(c)) {
        size_t b = i;
        while (i < e && idc(static_cast<unsigned char>(s[i]))) i++;
        o.push_back({Id{sy(s.substr(b, i - b))}});
      } else if (c == '"') {
        size_t j = s.find('"', i + 1);
        if (j == std::string_view::npos) die(w, "bad character '\"'");
        o.push_back({Str{std::make_shared<const std::string>(s.substr(i + 1, j - i - 1))}}); i = j + 1;
      } else if (c == '\'' && i + 2 < e && s[i + 1] != '\'' && s[i + 2] == '\'') {
        o.push_back({Num{static_cast<unsigned char>(s[i + 1])}}); i += 3;
      } else {
        const char *op = nullptr; size_t l = 0;
        if (i + 1 < e) if (auto t = op_of(s.substr(i, 2)); t && std::string_view(t).size() == 2) op = t, l = 2;
        if (!op) op = op_of(s.substr(i, 1)), l = 1;
        if (!op) die(w, "bad character");
        o.push_back({Op{op}}); i += l;
      }
    }
    return o;
  }
  static std::string resolve(const std::string &base, std::string_view rel) {
    auto sl = base.rfind('/');
    return (!rel.empty() && rel[0] == '/') || sl == std::string::npos ? std::string(rel) : base.substr(0, sl + 1) + std::string(rel);
  }
  void load(const std::string &path, int depth) {
    auto d = ctx->read(path);
    if (!d) die({}, "cannot read " + path);
    auto own = std::make_shared<const std::string>(path);
    if (depth > 64) die({own, 1}, "include cycle");
    sy(path);
    int64_t md = 0, line = 0;
    // Meanings (SPEC 15) never run, but are kept for tools: last is the rule header line an
    // attached meaning would follow, rd the depth of its block, m the meaning being read.
    SharedToks last; int64_t rd = 0; std::shared_ptr<Meaning> m;
    std::string_view all(*d);
    for (size_t s = 0; s <= all.size();) {   // s past the end: the last line is read
      size_t q = all.find('\n', s); if (q == std::string_view::npos) q = all.size();
      Where w{own, ++line};
      auto tp = std::make_shared<const Toks>(lex(all.substr(s, q - s), w));
      const Toks &t = *tp;
      s = q + 1;
      if (!t.empty()) {
        SymId h = as<Id>(t[0]) ? as<Id>(t[0])->sym : SymId{};
        auto arrow = [](const Toks &x) { return std::ranges::find_if(x, [](const Tok &y) { return is_op(y, O_ARROW); }); };
        if (md) { md += is_id(t[0], k_if) - is_id(t[0], k_end); if (md) m->lines.push_back(t); continue; }
        if ((h == k_means || h == k_state || h == k_slice) && !(t.size() == 2 && is_op(t[1], O_COLON))) {
          md = h == k_means && (t.size() == 1 || is_op(t.back(), O_ARROW));
          if (h != k_means) { extras.emplace_back(std::in_place_type<Decl>, S(h).name, Toks(t.begin() + 1, t.end()), w); continue; }
          m = std::make_shared<Meaning>(); m->w = w;
          if (auto a = arrow(t); a != t.end()) {
            size_t ai = static_cast<size_t>(a - t.begin());
            if (ai + 1 < t.size()) m->lines.emplace_back(a + 1, t.end());
            if (ai > 1 && is<Id>(t[1])) {   // fiat0 skips meanings unread: a malformed pattern is dropped, no error
              m->has_pat = true; m->pat = pattern(std::span(t).subspan(1, ai - 1), w);
              extras.push_back(m);
            }
          } else {
            if (t.size() > 1) m->lines.emplace_back(t.begin() + 1, t.end());
            if (last && !meant.contains(last.get())) meant.emplace(last.get(), std::pair{last, m});
            else extras.push_back(m);   // follows no rule, or a rule that has one
          }
          last = nullptr;
          continue;
        }
        if (is_op(t[0], O_AT)) { if (t.size() < 2 || !is<Id>(t[1])) die(w, "an annotation is @word ..."); continue; }
        if (rd) {
          if (h == k_if || (h == k_rule && arrow(t) == t.end())) rd++;
          else if (h == k_end) rd--;
        } else if (h == k_rule && t.size() > 1) { last = tp; rd = arrow(t) == t.end(); }
        else last = nullptr;
        if (h == k_include) {
          if (t.size() != 2 || !is<Str>(t[1])) die(w, "include \"path\"");
          load(resolve(path, *as<Str>(t[1])->s), depth + 1);
        } else if (h == k_use && t.size() >= 2 && is<Str>(t[1])) {
          if (t.size() != 4 || !is_id(t[2], k_as) || !is<Id>(t[3])) die(w, "use \"path\" as NAME");
          load_unit(resolve(path, *as<Str>(t[1])->s), as<Id>(t[3])->sym, depth + 1, w);
        } else lines.push_back({tp, w});
      }
    }
    if (md) die({own, line}, "means without end");
  }

  // ---------------------------------------------------------------- blocks (L1)
  size_t parse(std::vector<NodeId> &out, size_t p, bool inner) {
    while (p < lines.size()) {
      auto [tp, w] = lines[p];
      const Toks &t = *tp;
      const Tok &h = t[0];
      if (inner && (is_id(h, k_end) || is_id(h, k_else) || is_op(h, O_BAR))) return p;
      if (!inner && !ctx->loading_overlay && is_id(h, k_with)) {
        if (t.size() != 2 || !is<Str>(t[1])) die(w, "with \"path\"");
        ctx->src_overs.push_back(resolve(w.file ? *w.file : "", *as<Str>(t[1])->s));
        p++; continue;
      }
      if (is_id(h, k_if)) {
        Node n{Kind::If, {}, {}, share(std::span(t).subspan(1)), {}, {}, w};
        p = parse(n.a, p + 1, true);
        if (begins_id(p, k_else)) p = parse(n.b, p + 1, true);
        if (!at_end(p)) die(w, "block has no end");
        p++; add(out, std::move(n));
      } else if (is_id(h, k_rule)) {
        if (t.size() == 1) { p = parse_shape(out, p, w); continue; }
        auto a = std::ranges::find_if(t, [](const Tok &x) { return is_op(x, O_ARROW); });
        Rule r; r.w = w;
        if (auto mt = meant.find(tp.get()); mt != meant.end()) r.means = mt->second.second;
        if (a != t.end()) {
          size_t ai = static_cast<size_t>(a - t.begin());
          r.pat = pattern(std::span(t).subspan(1, ai - 1), w); capmark(r.pat, {}, true);
          Arm m; add(m.body, stmt(std::span(t).subspan(ai + 1), w)); r.arms.push_back(std::move(m)); p++;
        } else {
          r.pat = pattern(std::span(t).subspan(1), w); p++; capmark(r.pat, {}, true);
          if (!begins_op(p, O_BAR)) { Arm m; p = parse(m.body, p, true); r.arms.push_back(std::move(m)); }
          else while (begins_op(p, O_BAR)) {
            auto [xp, xw] = lines[p];
            const Toks &x = *xp;
            Arm m;
            auto b = std::ranges::find_if(x, [](const Tok &y) { return is_op(y, O_ARROW); });
            if (b != x.end()) {
              size_t bi = static_cast<size_t>(b - x.begin());
              m.guard.assign(x.begin() + 1, x.begin() + static_cast<ptrdiff_t>(bi)); add(m.body, stmt(std::span(x).subspan(bi + 1), xw)); p++;
            } else { m.guard.assign(x.begin() + 1, x.end()); p = parse(m.body, p + 1, true); }
            r.arms.push_back(std::move(m));
          }
          if (!at_end(p)) die(w, "block has no end");
          p++;
        }
        capmark(r.pat, {}, false);
        rules.push_back(std::move(r));
        Node n{Kind::Rule, RuleId{static_cast<int32_t>(rules.size() - 1)}, {}, share({}), {}, {}, w};
        add(out, std::move(n));
      } else if (is_id(h, k_end) || is_id(h, k_else)) die(w, is_id(h, k_end) ? "stray end" : "stray else");
      else { add(out, stmt(t, w)); p++; }
    }
    return p;
  }

  // ---------------------------------------------------------------- building
  void settle(const std::vector<NodeId> &top, ShapeId lastover) {
    std::vector<Item> it;
    auto empty = std::make_shared<const std::string>();
    for (NodeId n : top) it.push_back({n, nullptr, false, 0, empty});
    for (int quiet = 0;;) {
      round++; changed = round == 1; moved = false; ndecreed = 0; flow++;
      pos = 0; out.clear(); errs.clear(); scope = sy(""); shapes_head = {};
      if (lastover) at(shapes, lastover).older = {};
      for (size_t i = 0; i < top.size();) {
        Node &n = at(nodes, top[i]);
        if (n.k == Kind::Rule) {
          Rule &r = at(rules, n.rule); SymId h = as<Id>(r.pat[0].t)->sym;
          r.older = S(h).rround == round ? S(h).rules : RuleId{}; S(h).rules = n.rule; S(h).rround = round; i++; continue;
        }
        if (n.k == Kind::Shape) {
          at(shapes, n.shape).older = shapes_head; shapes_head = n.shape;
          if (lastover) at(shapes, lastover).older = shapes_head;
          i++; continue;
        }
        cell = static_cast<int64_t>(i); count = 0; dyn = empty; under = {}; has_org = false; wat = n.w;
        if (auto win = window(std::span(it).subspan(i))) { apply_shape(*win, 0); i += win->used; }
        else { exec(top[i], nullptr, pos, empty, 0); i++; }
        if (has_org) pos = org;
      }
      if (ndecreed != last_ndecreed) changed = true;
      last_ndecreed = ndecreed;
      for (auto &[key, g] : gtab) {
        Val v = g.round == round ? g.v : Val{};
        if (!(v == g.last)) changed = true;
        g.last = v;
      }
      for (size_t s = 0; s < syms.size(); s++) {
        Sym &y = syms[s];
        if (y.round == round && !(y.val == y.old)) changed = true;
        else if (y.ghost) { Val v = greg(SymId{static_cast<int32_t>(s)}); if (!(v == y.glast)) changed = true; y.glast = v; }
      }
      if (!changed) break;
      quiet = moved ? 0 : quiet + 1;
      if (quiet > 64) die({}, "counterfeit: these decrees never settle");
    }
  }
  std::vector<std::pair<SharedToks, Where>> lines;
  ShapeId overshapes;
  std::vector<Extra> extras;   // state, slice and standalone or unattached meanings, in load order
  // Instantiated lines of the items a window is fitting, by index; nothing runs inside a window.
  struct LineSlot { uint64_t gen = 0; std::shared_ptr<const Toks> t; };
  std::vector<LineSlot> lc;
  uint64_t lgen = 0;

 private:
  struct G { Val v, last; int64_t round = 0; };
  struct GKey {
    SymId s; int64_t i;
    bool operator==(const GKey &) const = default;
  };
  struct GHash { size_t operator()(const GKey &k) const { return std::hash<int64_t>{}(k.i * 1099511628211LL ^ k.s.v); } };
  struct Win { ShapeId s; Caps caps; size_t used; };
  struct Ex { std::span<const Tok> t; size_t p = 0; };

  std::unordered_map<std::string, SymId, TransparentHash, std::equal_to<>> tab;
  std::unordered_map<std::string, std::optional<std::shared_ptr<const std::string>>> files;
  std::unordered_map<GKey, G, GHash> gtab;
  // Rule header line -> its attached meaning; the key line is held so its address stays unique.
  std::unordered_map<const Toks *, std::pair<SharedToks, std::shared_ptr<const Meaning>>> meant;
  SymId k_end, k_else, k_if, k_rule, k_let, k_emit, k_fill, k_org, k_assert, k_ghost, k_next, k_include, k_with, k_use, k_as,
    k_bytes, k_known, k_has, k_last, k_fits, k_len, k_file, k_arg, k_means, k_state, k_slice, scope;
  Where wat;
  int64_t round = 0, ndecreed = 0, flow = 0, last_ndecreed = 0, pos = 0, org = 0, cell = 0, count = 0;
  bool changed = false, moved = false, has_org = false;
  ShapeId shapes_head;
  RuleId under;
  std::shared_ptr<const std::string> dyn = std::make_shared<const std::string>();

  bool is_id(const Tok &t, SymId s) const { auto p = as<Id>(t); return p && p->sym == s; }
  bool many(SymId s) const { const auto &n = at(syms, s).name; return n.size() > 3 && n.ends_with("..."); }
  void err(const std::string &m) { errs.push_back((wat.file ? *wat.file : std::string()) + ":" + std::to_string(wat.line) + ": " + m); }

  // ---------------------------------------------------------------- blocks (L1), continued
  void add(std::vector<NodeId> &v, Node n) {
    if (n.k == Kind::Stmt && n.t->size() > 1 && is_id((*n.t)[0], k_ghost))
      if (auto g = as<Id>((*n.t)[1]); g && !S(g->sym).capd) S(g->sym).ghost = true;
    nodes.push_back(std::move(n));
    v.push_back(NodeId{static_cast<int32_t>(nodes.size() - 1)});
  }
  static Node stmt(std::span<const Tok> t, const Where &w) { return Node{Kind::Stmt, {}, {}, share(t), {}, {}, w}; }
  std::vector<Pat> pattern(std::span<const Tok> t, const Where &w) {
    if (t.empty() || !is<Id>(t[0])) die(w, "a rule begins with a word");
    std::vector<Pat> p{Pat{true, t[0], {}, {}}};
    for (size_t i = 1; i < t.size(); i++) {
      if (auto id = as<Id>(t[i])) {
        Pat q{false, t[i], id->sym, {}};
        if (i + 2 < t.size() && is_op(t[i + 1], O_COLON) && is<Id>(t[i + 2])) { q.cls = as<Id>(t[i + 2])->sym; i += 2; }
        p.push_back(q);
      } else if (auto s = as<Str>(t[i])) p.push_back(Pat{true, Tok{Id{sy(*s->s)}}, {}, {}});
      else p.push_back(Pat{true, t[i], {}, {}});
    }
    return p;
  }
  void capmark(const std::vector<Pat> &p, SymId mny, bool on) {
    for (const auto &q : p) if (!q.lit) S(q.cap).capd = on;
    if (mny) S(mny).capd = on;
  }
  bool at_end(size_t p) const { return p < lines.size() && lines[p].first->size() == 1 && is_id((*lines[p].first)[0], k_end); }
  bool begins_id(size_t p, SymId s) const { return p < lines.size() && is_id((*lines[p].first)[0], s); }
  bool begins_op(size_t p, const char *o) const { return p < lines.size() && is_op((*lines[p].first)[0], o); }
  static std::vector<Pat> label_pat(const Tok &a, const Tok &b) { return {Pat{false, a, as<Id>(a)->sym, {}}, Pat{true, b, {}, {}}}; }
  size_t parse_shape(std::vector<NodeId> &out, size_t p, const Where &w) {
    size_t q = p + 1;
    while (q < lines.size() && !begins_op(q, O_ARROW)) q++;
    if (q == lines.size()) die(w, "shape has no =>");
    Shape s; s.w = w;
    for (size_t i = p + 1; i < q; i++) {
      auto [xp, xw] = lines[i];
      const Toks &x = *xp;
      SLine *pv = s.l.empty() ? nullptr : &s.l.back();
      SLine l;
      if (auto id = as<Id>(x[0]); id && many(id->sym)) {
        l.many = id->sym; l.hi = -1;
        if (x.size() == 4 && is<Num>(x[1]) && is_op(x[2], O_COMMA) && is<Num>(x[3]) && as<Num>(x[1])->v >= 0 && as<Num>(x[1])->v <= as<Num>(x[3])->v) {
          l.lo = as<Num>(x[1])->v; l.hi = std::min<int64_t>(as<Num>(x[3])->v, 1 << 24);
        } else if (x.size() != 1) die(xw, "a gap is NAME... MIN, MAX");
      } else if (is_op(x[0], O_BANG)) {
        if (!pv || !pv->many || pv->hi < 0) die(xw, "! follows a gap");
        Not nq;
        if (x.size() == 3 && is_id(x[1], k_has) && is<Id>(x[2])) nq.has = as<Id>(x[2])->sym;
        else if (x.size() == 3 && is<Id>(x[1]) && is_op(x[2], O_COLON)) nq.pat = label_pat(x[1], x[2]);
        else nq.pat = pattern(std::span(x).subspan(1), xw);
        pv->nots.insert(pv->nots.begin(), std::move(nq));
        continue;
      } else if (x.size() == 2 && is<Id>(x[0]) && is_op(x[1], O_COLON)) l.pat = label_pat(x[0], x[1]);
      else l.pat = pattern(x, xw);
      if (pv && l.many && pv->many) die(xw, "two open runs in a row");
      s.l.push_back(std::move(l));
    }
    if (s.l.empty() || s.l.front().many || s.l.back().many) die(w, "a shape begins and ends with a statement");
    const Toks &g = *lines[q].first;
    if (g.size() > 1) {
      if (!is_id(g[1], k_if)) die(w, "expected => or => if E");
      s.guard.assign(g.begin() + 2, g.end());
    }
    for (const auto &l : s.l) capmark(l.pat, l.many, true);
    p = parse(s.body, q + 1, true);
    if (!at_end(p)) die(w, "block has no end");
    for (const auto &l : s.l) capmark(l.pat, l.many, false);
    shapes.push_back(std::move(s));
    add(out, Node{Kind::Shape, {}, ShapeId{static_cast<int32_t>(shapes.size() - 1)}, share({}), {}, {}, w});
    return p + 1;
  }

  // ---------------------------------------------------------------- the world
  std::shared_ptr<const std::string> sub(const std::string &p, int64_t n) {
    auto r = p + "." + std::to_string(n);
    if (r.size() >= 4096) die(wat, "rules nest too deep");
    return std::make_shared<const std::string>(std::move(r));
  }
  void decree(SymId s, int64_t v, int64_t k, SymId cls) {
    Val n{St::Int, k, v, nullptr, cls};
    Sym &y = S(s);
    if (y.round == round) { err(y.name + " decreed twice"); y.val = n; return; }
    y.old = y.round == round - 1 ? y.val : Val{};
    y.val = n; y.round = round; ndecreed++;
  }
  G &cellof(SymId s, int64_t i) { return gtab[GKey{s, i}]; }
  Val greg(SymId s) { const Sym &y = S(s); return y.ground == round && y.gflow == flow ? y.gval : Val{}; }
  Val gmem(SymId s, int64_t i) { G &g = cellof(s, i); return g.round == round ? g.v : Val{}; }
  Val name(SymId s) { const Sym &y = S(s); if (y.ghost) return greg(s); return y.round && y.round >= round - 1 ? y.val : Val{}; }

  // ---------------------------------------------------------------- expressions
  Val eval(std::span<const Tok> t) { Ex x{t}; Val v = expr(x, 1); if (x.p != t.size()) err("trailing tokens"); return v; }
  static int prec(const Tok &t) {
    auto o = as<Op>(t); if (!o) return 0;
    std::string_view s = o->s; bool two = s.size() > 1;
    switch (s[0]) {
      case '=': return two && s[1] == '=';
      case '!': return two;
      case '<': case '>': return two && s[1] != '=' ? 5 : 1;
      case '|': return 2; case '^': return 3; case '&': return 4; case '+': case '-': return 6; case '*': case '/': case '%': return 7;
    }
    return 0;
  }
  static bool peek(const Ex &x, const char *o) { return x.p < x.t.size() && is_op(x.t[x.p], o); }
  void close(Ex &x, const char *o) { if (!peek(x, o)) err(std::string("missing ") + o); x.p++; }
  Val atom(Ex &x) {
    if (x.p >= x.t.size()) { err("expression ends early"); return {}; }
    const Tok t = x.t[x.p++];
    return std::visit(overloaded{
      [&](const Num &n) { return int_val(n.v); },
      [&](const Str &s) { return bytes_val(s.s); },
      [&](const Pos &n) { return int_val(n.v, 1); },
      [&](const Grp &g) { return eval(*g.g); },
      [&](const Op &o) -> Val {
        if (o.s == O_LP) { Val a = expr(x, 1); close(x, O_RP); return a; }
        if (o.s == O_MINUS || o.s == O_TILDE || o.s == O_BANG) {
          Val a = atom(x); if (a.st != St::Int) return {};
          return int_val(o.s == O_MINUS ? wrap_sub(0, a.v) : o.s == O_TILDE ? ~a.v : !a.v);
        }
        err(std::string("unexpected ") + o.s); return {};
      },
      [&](const Id &id) { return atom_id(x, id.sym, t); },
    }, t.v);
  }
  Val atom_id(Ex &x, SymId s, const Tok &t) {
    if ((s == k_known || s == k_last) && peek(x, O_LP)) {
      bool known = s == k_known; Val zero = known ? int_val(0) : Val{};
      x.p++; Tok nm = x.p < x.t.size() ? x.t[x.p] : t; x.p++;
      auto g = as<Id>(nm);
      if (!g || !S(g->sym).ghost) { while (x.p < x.t.size() && !peek(x, O_RP)) x.p++; x.p++; return zero; }
      Val a;
      if (peek(x, O_LB)) {
        x.p++; Val i = expr(x, 1); x.p += 2; if (i.st != St::Int) return zero;
        a = known ? gmem(g->sym, i.v) : cellof(g->sym, i.v).last;
      } else { x.p++; a = known ? greg(g->sym) : S(g->sym).glast; }
      if (known) return int_val(a.st != St::Unk);
      return nocls(a);
    }
    if (s == k_bytes && peek(x, O_LP)) {
      x.p++; Tok nm = x.p < x.t.size() ? x.t[x.p] : t; x.p++; close(x, O_RP);
      auto u = as<Id>(nm);
      if (!u || !S(u->sym).ubytes) return {};
      return bytes_val(S(u->sym).ubytes);
    }
    if ((s == k_fits || s == k_len || s == k_file || s == k_arg) && peek(x, O_LP)) {
      x.p++; Val a = expr(x, 1), b;
      if (peek(x, O_COMMA)) { x.p++; b = expr(x, 1); }
      close(x, O_RP);
      if (s == k_fits) {
        if (a.st != St::Int || b.st != St::Int) return {};
        int64_t n = a.v, v = b.v;
        return int_val(n >= 64 || (n > 0 && v >= -(int64_t{1} << (n - 1)) && v < int64_t{1} << (n - 1)));
      }
      if (s == k_len) return a.st == St::Bytes ? int_val(a.v) : Val{};
      if (s == k_arg) {
        if (a.st != St::Int) return {};
        return bytes_val(std::make_shared<const std::string>(a.v >= 0 && static_cast<size_t>(a.v) < ctx->args.size() ? ctx->args[static_cast<size_t>(a.v)] : ""));
      }
      if (a.st != St::Bytes) return {};
      const std::string &f = *a.b;
      sy(f);
      auto it = files.find(f);
      if (it == files.end()) {
        auto d = ctx->read(f);
        it = files.emplace(f, d ? std::optional(std::make_shared<const std::string>(std::move(*d))) : std::nullopt).first;
      }
      if (!it->second) { err("cannot read " + f); return {}; }
      return bytes_val(*it->second);
    }
    Val a;
    if (S(s).ghost && peek(x, O_LB)) { x.p++; Val i = expr(x, 1); x.p++; a = i.st == St::Int ? gmem(s, i.v) : Val{}; }
    else a = name(s);
    return nocls(a);
  }
  Val binary(const char *op, int pr, const Val &a, const Val &b) {
    if (a.st != St::Int || b.st != St::Int) return {};
    int64_t x = a.v, y = b.v; char c = op[0]; bool two = op[0] && op[1];
    if (c == '+' && a.k + b.k <= 1) return int_val(wrap_add(x, y), a.k + b.k);
    if (c == '-' && a.k >= b.k) return int_val(wrap_sub(x, y), a.k - b.k);
    switch (pr) {
      case 1: return int_val(c == '=' ? x == y : c == '!' ? x != y : c == '<' ? (two ? x <= y : x < y) : (two ? x >= y : x > y));
      case 2: return int_val(x | y);
      case 3: return int_val(x ^ y);
      case 4: return int_val(x & y);
      case 5:
        if (y < 0 || y > 63) { err("shift out of range"); return {}; }
        return int_val(c == '<' ? static_cast<int64_t>(static_cast<uint64_t>(x) << y) : x >> y);
      case 6: return int_val(c == '+' ? wrap_add(x, y) : wrap_sub(x, y));
    }
    if (c == '*') return int_val(wrap_mul(x, y));
    if (!y) { err("division by zero"); return {}; }
    if (y == -1) return int_val(c == '/' ? wrap_sub(0, x) : 0);
    return int_val(c == '/' ? x / y : x % y);
  }
  Val expr(Ex &x, int lv) {
    Val a = atom(x);
    while (x.p < x.t.size()) {
      const Tok &t = x.t[x.p]; int p = prec(t);
      if (!p || p < lv) break;
      x.p++; Val b = expr(x, p + 1); a = binary(as<Op>(t)->s, p, a, b);
    }
    return a;
  }
  // One comma-separated item from index i: the item, and the index past the comma.
  static std::pair<std::span<const Tok>, size_t> item(std::span<const Tok> t, size_t i) {
    size_t a = i; int d = 0;
    for (; i < t.size(); i++) {
      if (is_op(t[i], O_LP) || is_op(t[i], O_LB)) d++;
      else if (is_op(t[i], O_RP) || is_op(t[i], O_RB)) d--;
      else if (is_op(t[i], O_COMMA) && !d) break;
    }
    return {t.subspan(a, i - a), i + 1};
  }

  // ---------------------------------------------------------------- patterns
  std::optional<Caps> match(std::span<const Pat> p, std::span<const Tok> t, Caps caps) {
    if (p.empty()) return t.empty() ? std::optional(caps) : std::nullopt;
    if (t.empty()) return std::nullopt;
    const Pat &q = p[0];
    if (q.lit) return same_t(t.first(1), std::span(&q.t, 1)) ? match(p.subspan(1), t.subspan(1), std::move(caps)) : std::nullopt;
    if (q.cls) {
      auto id = as<Id>(t[0]); if (!id) return std::nullopt;
      Val v = name(id->sym);
      if (v.st == St::Unk || v.cls != q.cls) return std::nullopt;
      return match(p.subspan(1), t.subspan(1), bind_cap(caps, q.cap, share(t.first(1))));
    }
    int d = 0;
    for (size_t e = 0; e < t.size(); e++) {
      if (is_op(t[e], O_LP) || is_op(t[e], O_LB)) d++;
      else if (is_op(t[e], O_RP) || is_op(t[e], O_RB)) { if (!d--) return std::nullopt; }
      else if (is_op(t[e], O_COMMA) && !d) return std::nullopt;
      if (!d) if (auto r = match(p.subspan(1), t.subspan(e + 1), bind_cap(caps, q.cap, share(t.first(e + 1))))) return r;
    }
    return std::nullopt;
  }
  static bool edge(const Tok &t) { return is_op(t, O_COMMA) || is_op(t, O_LB) || is_op(t, O_RB); }
  // A statement with its captures, $ and .locals put in.
  Toks inst(std::span<const Tok> t, const Caps &caps, bool hasd, int64_t d, const std::string &path) {
    Toks o; o.reserve(t.size());
    bool extra = false;
    for (const Tok &x : t) {
      if (auto id = as<Id>(x)) {
        auto c = lookup(caps, id->sym);
        if (c && !c->items && !many(id->sym)) {
          if (c->t->size() == 1) o.push_back((*c->t)[0]);
          else { o.push_back({Grp{c->t}}); extra = true; }
          continue;
        }
        if (S(id->sym).name.starts_with('.')) {
          std::string nm = !path.empty() ? "~" + std::to_string(cell) + path + S(id->sym).name : S(scope).name + S(id->sym).name;
          o.push_back({Id{sy(nm), true}});
          continue;
        }
      } else if (hasd && is_op(x, O_DOLLAR)) { o.push_back({Pos{d}}); continue; }
      o.push_back(x);
    }
    if (!extra) return o;
    Toks r;
    for (size_t i = 0; i < o.size(); i++) {
      auto g = as<Grp>(o[i]);
      if (g && (i < 2 || edge(o[i - 1])) && (i + 1 == o.size() || edge(o[i + 1]))) r.insert(r.end(), g->g->begin(), g->g->end());
      else r.push_back(o[i]);
    }
    return r;
  }

  // ---------------------------------------------------------------- execution
  void seq(const std::vector<NodeId> &v, const Caps &caps, int64_t d, const std::shared_ptr<const std::string> &path, int depth) {
    std::vector<Item> it;
    it.reserve(v.size());
    for (NodeId n : v) it.push_back({n, caps, true, d, path});
    run(std::move(it), depth);
  }
  std::optional<Toks> line(const Item &i) {
    const Node &n = at(nodes, i.n);
    if (n.k != Kind::Stmt) return std::nullopt;
    return inst(*n.t, i.caps, i.hasd, i.d, *i.path);
  }
  const Toks *line_at(std::span<const Item> it, size_t i) {
    if (i >= lc.size()) lc.resize(i + 1);
    if (LineSlot &c = lc[i]; c.gen != lgen) {
      auto t = line(it[i]);
      c.gen = lgen;
      c.t = t ? std::make_shared<const Toks>(std::move(*t)) : nullptr;
    }
    return lc[i].t.get();
  }
  std::optional<Caps> hit(const SLine &l, const Toks *t) {
    if (!t || t->empty()) return std::nullopt;
    return match(l.pat, *t, nullptr);
  }
  bool agree(const Caps &caps, Caps m, const char *exclude) {
    for (; m; m = m->next)
      if (auto h = lookup(caps, m->name); h && (h->items || !same_t(*h->t, *m->t, exclude))) return false;
    return true;
  }
  bool mentions(std::span<const Tok> t, std::span<const Tok> w) {
    for (size_t i = 0; i < t.size(); i++) {
      if (auto g = as<Grp>(t[i]); g && mentions(*g->g, w)) return true;
      if (i + w.size() <= t.size() && same_t(t.subspan(i, w.size()), w)) return true;
      if (w.size() == 1)
        if (auto a = as<Id>(t[i]), b = as<Id>(w[0]); a && b) {   // two spellings of one register
          Val x = name(a->sym), y = name(b->sym);
          if (x.st == St::Int && y.st == St::Int && x.cls && x.cls == y.cls && x.v == y.v) return true;
        }
    }
    return false;
  }
  bool allowed(ShapeId si, const Caps &caps) {
    const Shape &s = at(shapes, si);
    for (const SLine &l : s.l) {
      if (l.nots.empty()) continue;
      auto r = lookup(caps, l.many); if (!r) continue;
      for (const Item &it : *r->items) {
        auto t = line(it);
        std::span<const Tok> ts = t ? std::span<const Tok>(*t) : std::span<const Tok>();
        for (const Not &q : l.nots) {
          if (q.has) {
            if (auto c = lookup(caps, q.has); c && !c->items && mentions(ts, *c->t)) return false;
          } else if (!ts.empty()) {
            if (auto m = match(q.pat, ts, nullptr); m && agree(caps, *m, nullptr)) return false;
          }
        }
      }
    }
    if (s.guard.empty()) return true;
    Val v = eval(inst(s.guard, caps, true, pos, ""));   // a fact: unknown counts as false
    return v.st == St::Int && v.v;
  }
  std::optional<Win> fit(ShapeId si, size_t k, std::span<const Item> it, size_t i, Caps caps) {
    const Shape &s = at(shapes, si);
    if (k == s.l.size()) return allowed(si, caps) ? std::optional(Win{si, caps, i}) : std::nullopt;
    const SLine &l = s.l[k];
    size_t n = it.size();
    if (!l.many) {
      if (i >= n) return std::nullopt;
      auto m = hit(l, line_at(it, i));
      if (!m || !agree(caps, *m, O_DOLLAR)) return std::nullopt;
      for (Caps x = *m; x; x = x->next) if (!lookup(caps, x->name)) caps = bind_cap(caps, x->name, x->t);
      return fit(si, k + 1, it, i + 1, std::move(caps));
    }
    auto held = [&](size_t j) { return bind_cap(caps, l.many, nullptr, std::make_shared<const std::vector<Item>>(it.begin() + static_cast<ptrdiff_t>(i), it.begin() + static_cast<ptrdiff_t>(j))); };
    if (l.hi >= 0) {   // a gap: MIN to MAX plain statements, shortest first
      for (size_t j = i; j < n && static_cast<int64_t>(j) <= static_cast<int64_t>(i) + l.hi; j++) {
        if (j > i && at(nodes, it[j - 1].n).k != Kind::Stmt) return std::nullopt;
        if (static_cast<int64_t>(j - i) >= l.lo) if (auto r = fit(si, k + 1, it, j, held(j))) return r;
      }
      return std::nullopt;
    }
    int d = 0;   // a block: nested openers need their own closers
    for (size_t j = i; j < n; j++) {
      auto t = line_at(it, j);
      if (hit(s.l[k + 1], t)) {
        if (d) d--;
        else if (auto r = fit(si, k + 1, it, j, held(j))) return r;
      } else if (hit(s.l[0], t)) d++;
    }
    return std::nullopt;
  }
  std::optional<Win> window(std::span<const Item> it) {
    ShapeId s = overshapes ? overshapes : shapes_head;
    if (!s || it.empty()) return std::nullopt;
    ++lgen;   // a fresh window: every cached line is stale
    const Toks *t0 = line_at(it, 0);
    if (!t0 || t0->empty()) return std::nullopt;
    for (; s; s = at(shapes, s).older) {
      const SLine &l0 = at(shapes, s).l[0];   // a shape whose first word is not there cannot fit
      if (!l0.many && !l0.pat.empty() && l0.pat[0].lit && !same_t(std::span(*t0).first(1), std::span(&l0.pat[0].t, 1))) continue;
      if (auto w = fit(s, 0, it, 0, nullptr)) return w;
    }
    return std::nullopt;
  }
  void apply_shape(const Win &w, int depth) {
    if (depth > 256) die(wat, "rules nest too deep");
    auto was = dyn, me = sub(*dyn, count++);
    int64_t save = count;
    count = 0; dyn = me;
    seq(at(shapes, w.s).body, w.caps, pos, me, depth + 1);
    count = save; dyn = was;
  }
  void run(std::vector<Item> it, int depth) {
    for (size_t i = 0; i < it.size();) {
      const Node &x = at(nodes, it[i].n);
      if (x.k == Kind::Stmt && x.t->size() == 1)
        if (auto id = as<Id>((*x.t)[0]); id && many(id->sym))
          if (auto c = lookup(it[i].caps, id->sym)) {   // splice captured statements
            auto items = c->items;
            it.erase(it.begin() + static_cast<ptrdiff_t>(i));
            if (items) it.insert(it.begin() + static_cast<ptrdiff_t>(i), items->begin(), items->end());
            continue;
          }
      if (auto w = window(std::span(it).subspan(i))) { apply_shape(*w, depth); i += w->used; }
      else { Item cur = it[i]; exec(cur.n, cur.caps, cur.hasd ? cur.d : pos, cur.path, depth); i++; }
    }
  }
  RuleId first(SymId h) { const Sym &y = S(h); return y.over ? y.over : y.rround == round ? y.rules : RuleId{}; }
  RuleId below(RuleId r, SymId h) {
    const Rule &x = at(rules, r);
    return x.older ? x.older : x.over && S(h).rround == round ? S(h).rules : RuleId{};
  }
  void apply(std::span<const Tok> t, int depth, RuleId skip) {
    SymId h = as<Id>(t[0])->sym;
    RuleId r = first(h);
    if (skip) { while (r && r != skip) r = below(r, h); r = r ? below(r, h) : first(h); }
    auto me = sub(*dyn, count);
    SymId fl = sy("^" + std::to_string(cell) + *me);
    int64_t f = S(fl).floor, idx = -1, hits = 0, here = pos;
    for (; r; r = below(r, h)) {
      auto caps = match(at(rules, r).pat, t, nullptr);
      if (!caps) continue;
      if (!hits++) count++;
      for (const Arm &m : at(rules, r).arms) {
        if (++idx < f) continue;
        if (!m.guard.empty()) {
          Val v = eval(inst(m.guard, *caps, true, here, *me));
          if (v.st == St::Int) { if (!v.v) continue; }
          else err("guard: unknown value");   // true for now; fatal if it never resolves
        }
        if (idx != S(fl).floor && idx) { S(fl).floor = idx; changed = moved = true; }
        auto was = dyn; int64_t save = count; RuleId held = under;
        count = 0; dyn = sub(*me, idx); under = r;
        seq(m.body, *caps, here, dyn, depth + 1);
        count = save; dyn = was; under = held;
        return;
      }
    }
    err(std::string(hits ? "no arm applies" : "no rule") + ": " + S(h).name);
  }
  void emit(int64_t v, int64_t w) {
    for (int64_t i = 0; i < w; i++) out.push_back(static_cast<char>(static_cast<uint64_t>(v) >> (8 * i)));
    pos += w;
  }
  void set_ghost(std::span<const Tok> t) {
    size_t n = t.size(), i = 2; bool mem = false; int64_t ix = 0;
    if (n > 2 && is_op(t[2], O_LB)) {
      auto j = static_cast<size_t>(std::ranges::find_if(t, [](const Tok &x) { return is_op(x, O_EQ); }) - t.begin());
      mem = true;
      Val v = eval(j > 4 ? t.subspan(3, j - 4) : std::span<const Tok>());
      if (v.st != St::Int) { err("ghost: unknown index"); return; }
      ix = v.v; i = j;
    }
    auto id = n > 1 ? as<Id>(t[1]) : nullptr;
    if (i >= n || !id || !is_op(t[i], O_EQ)) { err("ghost NAME = E, or ghost NAME[E] = E"); return; }
    SymId s = id->sym;
    if (!S(s).ghost) { err("ghost: " + S(s).name + " is not a ghost"); return; }
    auto e = t.subspan(i + 1);
    Val v;
    if (!(e.size() == 1 && is_op(e[0], O_Q))) {
      v = eval(e);
      if (v.st == St::Unk) err("ghost: unknown value");
      if (v.st == St::Int && e.size() == 1) if (auto x = as<Id>(e[0])) v.cls = name(x->sym).cls;
    }
    if (mem) { G &g = cellof(s, ix); g.v = v; g.round = round; }
    else { Sym &y = S(s); y.gval = v; y.ground = round; y.gflow = flow; }
  }
  void exec(NodeId ni, const Caps &caps, int64_t d, const std::shared_ptr<const std::string> &path, int depth) {
    if (depth > 256) die(wat, "rules nest too deep");
    const Node &n = at(nodes, ni);
    if (n.k == Kind::If) {
      Val v = eval(inst(*n.t, caps, true, d, *path));
      if (v.st != St::Int) { err("if: condition is unknown"); v = {}; }
      seq(v.v ? n.a : n.b, caps, d, path, depth);
      return;
    }
    if (n.k != Kind::Stmt) die(n.w, "rule inside a block");
    Toks tv = inst(*n.t, caps, true, d, *path);
    std::span<const Tok> t = tv;
    auto hid = t.empty() ? nullptr : as<Id>(t[0]);
    if (!hid) { err("statement begins with a word"); return; }
    SymId h = hid->sym;
    auto r = t.subspan(1);
    if (t.size() == 2 && is_op(t[1], O_COLON)) {
      decree(h, pos, 1, {}); flow++;
      if (path->empty() && !hid->local) scope = h;
    } else if (h == k_let) {
      SymId cls; size_t i = 2;
      if (t.size() > 3 && is_op(t[2], O_COLON)) { if (auto c = as<Id>(t[3])) cls = c->sym; i = 4; }
      auto nm = as<Id>(t[1]);
      if (i >= t.size() || !is_op(t[i], O_EQ) || !nm) { err("let NAME [: CLASS] = EXPR"); return; }
      Val a = eval(t.subspan(i + 1));
      if (a.st == St::Bytes) err("a name holds a number");
      else if (a.st == St::Unk) err("let: unknown value");
      else decree(nm->sym, a.v, a.k, cls);
    } else if (h == k_emit) {
      auto [e, i] = item(r, 0);
      Val x = eval(e);
      if (x.st != St::Int || (x.v != 1 && x.v != 2 && x.v != 4 && x.v != 8)) { err("emit: width is 1, 2, 4 or 8"); return; }
      while (i <= r.size()) {
        auto [e2, j] = item(r, i); i = j;
        Val a = eval(e2);
        if (a.st == St::Bytes) for (unsigned char c : *a.b) emit(c, x.v);
        else {
          if (a.st == St::Unk) { err("emit: unknown value"); a.v = 0; }
          else if (x.v < 8 && (a.v < -(int64_t{1} << (8 * x.v - 1)) || a.v >= int64_t{1} << (8 * x.v)))
            err("emit: " + std::to_string(a.v) + " does not fit " + std::to_string(x.v) + " bytes");
          emit(a.v, x.v);
        }
      }
    } else if (h == k_fill) {
      auto [e, i] = item(r, 0);
      Val v = eval(e);
      int64_t cnt = v.v;
      if (v.st != St::Int || cnt < 0 || cnt > 1 << 26) { err("fill: bad count"); cnt = 0; }
      int64_t x = 0;
      if (i <= r.size()) { Val b = eval(item(r, i).first); if (b.st != St::Int) err("fill: unknown byte"); else x = b.v; }
      pos += cnt; out.append(static_cast<size_t>(cnt), static_cast<char>(x));
    } else if (h == k_org) {
      Val v = eval(r);
      if (v.st == St::Int) { org = v.v; has_org = true; } else err("org: unknown");
    } else if (h == k_assert) {
      Val v = eval(item(r, 0).first);
      if (v.st != St::Int) err("assert: unknown"); else if (!v.v) err("assert failed");
    } else if (h == k_ghost) set_ghost(t);
    else if (h == k_next && t.size() > 1 && under && is<Id>(t[1])) apply(r, depth, under);
    else apply(t, depth, {});
  }

  void load_unit(const std::string &path, SymId prefix, int depth, const Where &w) {
    World u(ctx);
    u.load(path, depth);
    std::vector<NodeId> top;
    u.parse(top, 0, false);
    u.settle(top, {});
    if (!u.errs.empty()) throw Diagnostics{u.errs};
    S(prefix).ubytes = std::make_shared<const std::string>(u.out);
    // Exports in bytewise name order (docs/MODEL.md), not symbol order (AGENTS rule 5).
    std::vector<const Sym *> ex;
    for (const Sym &s : u.syms)
      if (s.round == u.round && s.val.st == St::Int && s.name.find_first_of(".~") == std::string::npos) ex.push_back(&s);
    std::sort(ex.begin(), ex.end(), [](const Sym *a, const Sym *b) {
      return std::lexicographical_compare(a->name.begin(), a->name.end(), b->name.begin(), b->name.end(),
                                          [](char x, char y) { return (unsigned char)x < (unsigned char)y; });
    });
    for (const Sym *sp : ex) {
      const Sym &s = *sp;
      Toks ts{{Id{k_let}}, {Id{sy(S(prefix).name + "." + s.name)}}};
      if (s.val.cls) { ts.push_back({Op{O_COLON}}); ts.push_back({Id{sy(at(u.syms, s.val.cls).name)}}); }
      ts.push_back({Op{O_EQ}}); ts.push_back({Num{s.val.v}});
      lines.push_back({std::make_shared<const Toks>(std::move(ts)), w});
    }
  }
};

// A loaded and parsed program, not yet settled: the root's top-level nodes, the overlay nodes
// (source `with` files, then --with files) and the oldest overlay shape (set by link_program).
struct Program { std::unique_ptr<World> w; std::vector<NodeId> top, over; ShapeId lastover; };

// Put overlay rules and shapes above the program's (SPEC 12). Returns the oldest overlay shape.
inline ShapeId link_program(World &w, const std::vector<NodeId> &over) {
  for (NodeId n : over) {
    Node &x = at(w.nodes, n);
    if (x.k == Kind::Rule) {
      Rule &r = at(w.rules, x.rule); SymId h = as<Id>(r.pat[0].t)->sym;
      r.over = true; r.older = w.S(h).over; w.S(h).over = x.rule;
    } else if (x.k == Kind::Shape) {
      at(w.shapes, x.shape).older = w.overshapes; w.overshapes = x.shape;
    } else die(x.w, "an overlay holds only rules");
  }
  ShapeId last = w.overshapes;
  while (last && at(w.shapes, last).older) last = at(w.shapes, last).older;
  return last;
}

// Settle a linked program and return its image. Throws Diagnostics or Die.
inline std::string run_program(World &w, const std::vector<NodeId> &top, ShapeId lastover) {
  w.settle(top, lastover);
  if (!w.errs.empty()) throw Diagnostics{w.errs};
  return w.out;
}

// Load and parse the program at path and its overlays without running it, then link the
// overlays. Units named by `use` are built while loading (SPEC 10.2). Throws Diagnostics or Die.
template <Reader R = decltype(&read_file)>
Program parse_program(const std::string &path, std::vector<std::string> args = {}, std::vector<std::string> overlays = {}, R read = &read_file) {
  auto ctx = std::make_shared<Ctx>();
  ctx->read = read;
  Program pr{std::make_unique<World>(ctx), {}, {}, {}};
  World &w = *pr.w;
  w.load(path, 0);
  w.parse(pr.top, 0, false);
  ctx->args = std::move(args);
  ctx->loading_overlay = true;
  std::vector<std::string> files = ctx->src_overs;
  files.insert(files.end(), overlays.begin(), overlays.end());
  for (const auto &p : files) { w.lines.clear(); w.load(p, 0); w.parse(pr.over, 0, false); }
  ctx->loading_overlay = false;
  pr.lastover = link_program(w, pr.over);
  return pr;
}

// Assemble the file at path with extra arguments and overlay files. Returns the image.
// Throws Diagnostics or Die. read serves file contents.
template <Reader R = decltype(&read_file)>
std::string assemble(const std::string &path, std::vector<std::string> args = {}, std::vector<std::string> overlays = {}, R read = &read_file) {
  Program pr = parse_program(path, std::move(args), std::move(overlays), read);
  return run_program(*pr.w, pr.top, pr.lastover);
}

}  // namespace fiat
