// fiat/encoder.hpp – encoder generator (docs/ENCODERS.md): a rule database in, one self-contained
// C++20 header out. Header-only; mirrors ports/python/fiat/encoder.py.
//
// Layer: port L4, over the rule database text (docs/RULEDB.md) only: no engine, no library. The
// header it writes needs nothing but the standard library, and encodes each learned rule as the
// engine does, for the operands its linear forms cover.
//
// Generated header (namespace fiat_encoder):
//   regs::CLASS           an enum class per register class (std::int64_t), in the database's order,
//                         with regs::info<E> (name, registers), regs::from_name<E>, regs::from_value<E>
//   RULEFN(...)           one function per rule with a linear form that is not pc: operands in pattern
//                         order, registers as their class's enum, numbers as std::int64_t. Returns the
//                         bytes, or std::nullopt when no form covers the operands (assemble with the
//                         engine then)
//   by_id, find_rule(id)  rule identity -> entry taking the operands as strings (a register by name or
//                         value, a number in decimal), sorted by id: the analogue of Python's BY_ID
//
// Names: a function is the rule's head and one word per operand (its class, or `n` for a number),
// joined by `_`, every character outside [A-Za-z0-9_] written `_`, a leading digit prefixed and a C++
// keyword (or a name the header itself uses) suffixed with `_`; a name seen before gets `_2`, `_3`, ...
// in rule order. Register enumerators and class names are sanitised the same way. Code's own helpers
// begin with `_fiat_`.
// Encoding: forms in database order; a form takes the operands when every register is in its regs and
// every number differs from its base only in learned bits (as 64-bit values) or is negative and at
// least its neg. Bytes are kept as little-endian 64-bit words (forms reach ~32 bytes): base XOR the
// columns of the differing operand bits XOR sign. Columns that form a field (runs(), as the reference
// finds them) are one shift and mask per word they touch; other columns are one test-and-XOR each.
// Invariants: the output depends only on the database text and its file name; same input, same bytes.
#pragma once
#include <algorithm>
#include <bit>
#include <cstdint>
#include <map>
#include <set>
#include <string>
#include <string_view>
#include <tuple>
#include <vector>
#include <fiat/core.hpp>

namespace fiat {
namespace enc {

using Bytes = std::vector<uint8_t>;

// A database number (0xHEX or -0xHEX) as a 64-bit value, mod 2^64.
[[nodiscard]] inline uint64_t parse_num(std::string_view s) {
  const bool neg = !s.empty() && s[0] == '-';
  if (neg) s.remove_prefix(1);
  if (s.size() < 2 || s[0] != '0' || s[1] != 'x') throw Die{"rule database: bad number " + std::string(s)};
  uint64_t v = 0;
  for (char c : s.substr(2)) {
    const int d = c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
    if (d < 0) throw Die{"rule database: bad number " + std::string(s)};
    v = v << 4 | static_cast<uint64_t>(d);
  }
  return neg ? ~v + 1 : v;
}

[[nodiscard]] inline Bytes hex_bytes(std::string_view s) {
  Bytes b;
  if (s == "-") return b;
  auto nib = [&](char c) -> int { return c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1; };
  if (s.size() % 2) throw Die{"rule database: bad bytes " + std::string(s)};
  for (size_t i = 0; i < s.size(); i += 2) {
    const int h = nib(s[i]), l = nib(s[i + 1]);
    if (h < 0 || l < 0) throw Die{"rule database: bad bytes " + std::string(s)};
    b.push_back(static_cast<uint8_t>(h << 4 | l));
  }
  return b;
}

struct Op {
  std::string name;
  std::optional<std::string> cls;  // nullopt: a number
  std::string base;
  std::map<int, Bytes> cols;        // operand bit -> column, by bit
  std::vector<std::string> regs;
  std::optional<uint64_t> neg;
  Bytes sign;
};

struct Form {
  std::string id;
  int k = 0;
  Bytes bytes;
  bool pc = false, linear = false;
  std::vector<Op> ops;
};

struct Rule { std::string id, head; std::vector<std::string> pat; std::string where; };

// A parsed rule database: rules in model order, classes (in order, registers in order) and forms.
struct Db {
  std::vector<Rule> rules;
  std::vector<std::pair<std::string, std::vector<std::pair<std::string, int64_t>>>> classes;
  std::vector<Form> forms;

  [[nodiscard]] const std::vector<std::pair<std::string, int64_t>> &cls(const std::string &c) const {
    for (const auto &[n, r] : classes)
      if (n == c) return r;
    throw Die{"rule database: no class " + c};
  }
  [[nodiscard]] int64_t value(const std::string &c, const std::string &reg) const {
    for (const auto &[n, v] : cls(c))
      if (n == reg) return v;
    throw Die{"rule database: no register " + reg + " in " + c};
  }
};

[[nodiscard]] inline std::vector<std::string> words(std::string_view l, bool on_space_only = false) {
  std::vector<std::string> w;
  size_t i = 0;
  auto sp = [&](char c) { return on_space_only ? c == ' ' : c == ' ' || c == '\t' || c == '\r' || c == '\v' || c == '\f'; };
  if (on_space_only) {
    size_t s = 0;
    for (; i <= l.size(); i++)
      if (i == l.size() || sp(l[i])) { w.emplace_back(l.substr(s, i - s)); s = i + 1; }
    return w;
  }
  while (i < l.size()) {
    while (i < l.size() && sp(l[i])) i++;
    const size_t s = i;
    while (i < l.size() && !sp(l[i])) i++;
    if (i > s) w.emplace_back(l.substr(s, i - s));
  }
  return w;
}

[[nodiscard]] inline std::string_view strip(std::string_view s) {
  while (!s.empty() && std::string_view(" \t\r\n\v\f").find(s.front()) != std::string_view::npos) s.remove_prefix(1);
  while (!s.empty() && std::string_view(" \t\r\n\v\f").find(s.back()) != std::string_view::npos) s.remove_suffix(1);
  return s;
}

[[nodiscard]] inline Db parse(std::string_view text) {
  std::vector<std::string_view> lines;
  for (size_t s = 0;;) {
    const size_t e = text.find('\n', s);
    lines.push_back(text.substr(s, e == std::string_view::npos ? std::string_view::npos : e - s));
    if (e == std::string_view::npos) break;
    s = e + 1;
  }
  auto at = [&](size_t i) -> std::string_view {
    if (i >= lines.size()) throw Die{"rule database: unexpected end"};
    return lines[i];
  };
  if (at(0) != "fiat-ruledb 1") throw Die{"not a fiat-ruledb 1 file"};
  Db db;
  size_t i = 1;
  for (; at(i) != "forms"; i++) {
    const std::string_view l = at(i), s = strip(l);
    if (l.starts_with("class ")) db.classes.emplace_back(std::string(l.substr(6)), std::vector<std::pair<std::string, int64_t>>{});
    else if (l.starts_with("  reg ") && !db.classes.empty()) {
      const auto w = words(s, true);
      if (w.size() != 3) throw Die{"rule database: bad reg line"};
      db.classes.back().second.emplace_back(w[2], static_cast<int64_t>(parse_num(w[1])));
    } else if (s.starts_with("rule ") && strip(at(i + 1)).starts_with("pat ")) {
      const auto w = words(s, true);
      auto pat = words(strip(at(i + 1)).substr(4), true);
      db.rules.push_back({w[1], pat[0], pat, w.size() > 2 ? w[2] : std::string()});
    }
  }
  for (i++; at(i) != "end"; i++) {
    const auto w = words(at(i));
    if (w.empty()) continue;
    const std::string &k = w[0];
    auto need = [&](size_t n) { if (w.size() < n) throw Die{"rule database: short " + k + " line"}; };
    auto form = [&]() -> Form & { if (db.forms.empty()) throw Die{"rule database: " + k + " outside a form"}; return db.forms.back(); };
    auto op = [&]() -> Op & { if (form().ops.empty()) throw Die{"rule database: " + k + " outside an op"}; return form().ops.back(); };
    if (k == "form") { need(3); db.forms.push_back({w[1], std::stoi(w[2]), {}, false, false, {}}); }
    else if (k == "bytes") { need(2); form().bytes = hex_bytes(w[1]); }
    else if (k == "pc") form().pc = true;
    else if (k == "op") { need(5); form().ops.push_back({w[1], w[2] == "num" ? std::nullopt : std::optional(w[2]), w[4], {}, {}, std::nullopt, {}}); }
    else if (k == "regs") op().regs.assign(w.begin() + 1, w.end());
    else if (k == "col") { need(3); op().cols[std::stoi(w[1])] = hex_bytes(w[2]); }
    else if (k == "neg") { need(4); op().neg = parse_num(w[1]); op().sign = hex_bytes(w[3]); }
    else if (k == "linear") { need(2); form().linear = w[1] == "1"; }
  }
  return db;
}

// C++ keywords and alternative tokens, and the names the generated header itself declares.
inline bool reserved(std::string_view s) {
  static const std::set<std::string_view> kw{
    "alignas", "alignof", "and", "and_eq", "asm", "auto", "bitand", "bitor", "bool", "break", "case", "catch", "char",
    "char8_t", "char16_t", "char32_t", "class", "compl", "concept", "const", "consteval", "constexpr", "constinit",
    "const_cast", "continue", "co_await", "co_return", "co_yield", "decltype", "default", "delete", "do", "double",
    "dynamic_cast", "else", "enum", "explicit", "export", "extern", "false", "final", "float", "for", "friend", "goto",
    "if", "import", "inline", "int", "long", "module", "mutable", "namespace", "new", "noexcept", "not", "not_eq",
    "nullptr", "operator", "or", "or_eq", "override", "private", "protected", "public", "register", "reinterpret_cast",
    "requires", "return", "short", "signed", "sizeof", "static", "static_assert", "static_cast", "struct", "switch",
    "template", "this", "thread_local", "throw", "true", "try", "typedef", "typeid", "typename", "union", "unsigned",
    "using", "virtual", "void", "volatile", "wchar_t", "while", "xor", "xor_eq",
    // names of the generated header, and macros the standard headers may define
    "std", "fiat_encoder", "regs", "info", "from_name", "from_value", "bytes", "rule", "by_id", "find_rule",
    "NULL", "EOF", "errno", "assert", "offsetof"};
  return kw.contains(s);
}

[[nodiscard]] inline std::string ident(std::string_view s) {
  std::string o;
  for (char c : s) o += (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_' ? c : '_';
  if (o.empty() || (o[0] >= '0' && o[0] <= '9')) o = "_" + o;
  return reserved(o) ? o + "_" : o;
}

// Distinct names: a name seen before gets _2, _3, ... (in call order).
struct Namer {
  std::map<std::string, int> seen;
  std::string operator()(const std::string &n) {
    const int k = ++seen[n];
    return k == 1 ? n : n + "_" + std::to_string(k);
  }
};

// Function name per rule id, for the rules with a usable form (linear, not pc), in rule order.
[[nodiscard]] inline std::vector<std::pair<std::string, std::string>> names(const Db &db) {
  std::map<std::string, const Form *> first;
  for (const auto &f : db.forms)
    if (!first.contains(f.id)) first[f.id] = &f;
  std::set<std::string> usable, done;
  for (const auto &f : db.forms)
    if (f.linear && !f.pc) usable.insert(f.id);
  Namer namer;
  std::vector<std::pair<std::string, std::string>> out;
  for (const auto &r : db.rules) {
    if (!usable.contains(r.id) || done.contains(r.id)) continue;
    done.insert(r.id);
    std::string n = ident(r.head);
    for (const auto &o : first.at(r.id)->ops) n += "_" + (o.cls ? ident(*o.cls) : std::string("n"));
    out.emplace_back(r.id, namer(reserved(n) ? n + "_" : n));
  }
  return out;
}

// A column as a little-endian integer of bytes, as 64-bit words.
[[nodiscard]] inline std::vector<uint64_t> to_words(const Bytes &b, size_t nw) {
  std::vector<uint64_t> w(std::max(nw, (b.size() + 7) / 8), 0);
  for (size_t i = 0; i < b.size(); i++) w[i / 8] |= uint64_t{b[i]} << (8 * (i % 8));
  return w;
}

struct Run { int bit, len, out; };  // operand bits [bit, bit+len) land on output bits [out, out+len)

// Columns as fields: runs of single-bit columns whose operand bits and output bits both count up by
// one, and the operand bits of the other columns (as the reference's runs()).
inline void runs(const std::map<int, Bytes> &cols, std::vector<Run> &fields, std::vector<int> &rest) {
  for (const auto &[i, b] : cols) {
    int p = -1, ones = 0;
    for (size_t j = 0; j < b.size(); j++)
      if (b[j]) { ones += std::popcount(b[j]); p = static_cast<int>(8 * j) + std::countr_zero(b[j]); }
    if (ones == 1) {
      if (!fields.empty() && fields.back().bit + fields.back().len == i && fields.back().out + fields.back().len == p) { fields.back().len++; continue; }
      fields.push_back({i, 1, p});
    } else rest.push_back(i);
  }
}

[[nodiscard]] inline std::string hex(uint64_t v) {
  static const char *d = "0123456789abcdef";
  std::string s;
  do { s.insert(s.begin(), d[v & 15]); v >>= 4; } while (v);
  return "0x" + s;
}
[[nodiscard]] inline std::string uhex(uint64_t v) { return hex(v) + "u"; }
[[nodiscard]] inline std::string i64(int64_t v) {
  return v == INT64_MIN ? "(-9223372036854775807 - 1)" : std::to_string(v);
}
[[nodiscard]] inline uint64_t low_mask(int n) { return n >= 64 ? ~uint64_t{0} : (uint64_t{1} << n) - 1; }

// A C++ string literal for s.
[[nodiscard]] inline std::string quote(std::string_view s) {
  std::string o = "\"";
  for (const char ch : s) {
    const auto c = static_cast<unsigned char>(ch);
    if (c == '"' || c == '\\') { o += '\\'; o += static_cast<char>(c); }
    else if (c >= 0x20 && c < 0x7f && c != '?') o += static_cast<char>(c);
    else { const char oct[] = {'\\', static_cast<char>('0' + (c >> 6)), static_cast<char>('0' + ((c >> 3) & 7)), static_cast<char>('0' + (c & 7)), 0}; o += oct; }
  }
  return o + "\"";
}

// A comment's text: one line, no trailing backslash.
[[nodiscard]] inline std::string comment(std::string_view s) {
  std::string o;
  for (char c : s) o += c == '\n' || c == '\r' ? ' ' : c;
  return o;
}

// Per word of the accumulator, the terms that XOR the columns of the set bits of d into it.
[[nodiscard]] inline std::map<size_t, std::vector<std::string>> spread(const std::string &d, const std::map<int, Bytes> &cols, size_t nw) {
  std::vector<Run> fields;
  std::vector<int> rest;
  runs(cols, fields, rest);
  std::map<size_t, std::vector<std::string>> t;
  for (Run r : fields) {
    while (r.len > 0) {  // split a field where it crosses a word
      const int off = r.out % 64, n = std::min(r.len, 64 - off);
      std::string x = r.bit == 0 ? d : "(" + d + " >> " + std::to_string(r.bit) + ")";
      if (!(r.bit == 0 && n == 64)) x = "(" + x + " & " + uhex(low_mask(n)) + ")";
      t[static_cast<size_t>(r.out / 64)].push_back(off == 0 ? x : "(" + x + " << " + std::to_string(off) + ")");
      r = {r.bit + n, r.len - n, r.out + n};
    }
  }
  for (int i : rest) {
    const auto w = to_words(cols.at(i), nw);
    for (size_t j = 0; j < w.size(); j++)
      if (w[j]) t[j].push_back("(((" + d + " >> " + std::to_string(i) + ") & 1) * " + uhex(w[j]) + ")");
  }
  return t;
}

// A test that register value r (uint64) is one of vals.
[[nodiscard]] inline std::string member(const std::string &r, std::vector<int64_t> vals) {
  std::sort(vals.begin(), vals.end());
  vals.erase(std::unique(vals.begin(), vals.end()), vals.end());
  if (vals.empty()) return "false";
  if (vals.front() >= 0 && vals.back() - vals.front() + 1 == static_cast<int64_t>(vals.size()))
    return vals.front() == 0 ? r + " < " + std::to_string(vals.back() + 1) + "u"
                             : "(" + r + " >= " + std::to_string(vals.front()) + "u && " + r + " <= " + std::to_string(vals.back()) + "u)";
  if (vals.front() >= 0 && vals.back() < 64) {
    uint64_t m = 0;
    for (int64_t v : vals) m |= uint64_t{1} << v;
    return "(" + r + " < 64u && ((" + uhex(m) + " >> " + r + ") & 1) != 0)";
  }
  std::string o = "(";
  for (size_t i = 0; i < vals.size(); i++) o += (i ? " || " : "") + r + " == " + uhex(static_cast<uint64_t>(vals[i]));
  return o + ")";
}

// Whether code names the identifier (or text) w, not as part of a longer identifier.
[[nodiscard]] inline bool uses(std::string_view code, std::string_view w) {
  auto idc = [](char c) { return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_'; };
  for (size_t i = code.find(w); i != std::string_view::npos; i = code.find(w, i + 1))
    if ((i == 0 || !idc(code[i - 1]) || !idc(w.front())) && (i + w.size() == code.size() || !idc(code[i + w.size()]) || !idc(w.back()))) return true;
  return false;
}

// The C++ encoder header for a rule database's text.
[[nodiscard]] inline std::string emit(std::string_view text, std::string_view source = {}) {
  const Db db = parse(text);
  const auto fn = names(db);
  std::map<std::string, std::vector<const Form *>> by;
  for (const auto &f : db.forms)
    if (f.linear && !f.pc) by[f.id].push_back(&f);
  std::map<std::string, const Rule *> rule_of;
  for (const auto &r : db.rules)
    if (!rule_of.contains(r.id)) rule_of[r.id] = &r;

  std::string o;
  auto line = [&](std::string_view l) { o.append(l).push_back('\n'); };
  line("// Encoders generated by fiat-cpp --emit-encoder from a rule database (docs/ENCODERS.md).");
  line("// Source: " + comment(source.empty() ? std::string_view("(text)") : source) + ". Do not edit: generate again.");
  line("//");
  line("// regs::CLASS: one enum class per register class; regs::from_name<E>, regs::from_value<E>.");
  line("// One function per rule: operands in pattern order (registers as their class, numbers as");
  line("// std::int64_t); the bytes, or std::nullopt when no form covers the operands.");
  line("// by_id / find_rule(id): rule identity -> entry taking the operands as strings.");
  line("#pragma once");
  for (const char *h : {"algorithm", "array", "charconv", "cstddef", "cstdint", "optional", "span", "string_view", "tuple", "type_traits", "utility", "vector"})
    line(std::string("#include <") + h + ">");
  line("");
  line("namespace fiat_encoder {");
  line("");
  line("using bytes = std::vector<std::uint8_t>;");
  line("");
  line("namespace regs {");
  line("");
  line("template <class E> struct info;");
  // class names
  Namer cnamer;
  std::map<std::string, std::string> ctype;
  for (const auto &[c, rs] : db.classes) {
    const std::string t = cnamer(ident(c));
    ctype[c] = t;
    Namer rn;
    std::vector<std::string> en;
    std::string e = "enum class " + t + " : std::int64_t {";
    for (size_t i = 0; i < rs.size(); i++) {
      en.push_back(rn(ident(rs[i].first)));
      e += (i ? ", " : " ") + en.back() + " = " + i64(rs[i].second);
    }
    line("");
    line(e + (rs.empty() ? "};" : " };"));
    line("template <> struct info<" + t + "> {");
    line("  static constexpr std::string_view name = " + quote(c) + ";");
    std::string r = "  static constexpr std::array<std::pair<std::string_view, " + t + ">, " + std::to_string(rs.size()) + "> registers{{";
    for (size_t i = 0; i < rs.size(); i++) r += (i ? ", " : "") + std::string("{") + quote(rs[i].first) + ", " + t + "::" + en[i] + "}";
    line(r + "}};");
    line("};");
  }
  line("");
  line("// The register of class E called n, if any.");
  line("template <class E> constexpr std::optional<E> from_name(std::string_view n) {");
  line("  for (const auto &[k, v] : info<E>::registers)");
  line("    if (k == n) return v;");
  line("  return std::nullopt;");
  line("}");
  line("// The register of class E with value v, if any.");
  line("template <class E> constexpr std::optional<E> from_value(std::int64_t v) {");
  line("  for (const auto &[k, r] : info<E>::registers)");
  line("    if (static_cast<std::int64_t>(r) == v) return r;");
  line("  return std::nullopt;");
  line("}");
  line("");
  line("}  // namespace regs");
  line("");
  line("template <std::size_t W> inline bytes _fiat_bytes(const std::array<std::uint64_t, W> &acc, std::size_t n) {");
  line("  bytes b(n);");
  line("  for (std::size_t i = 0; i < n; i++) b[i] = static_cast<std::uint8_t>(acc[i / 8] >> (8 * (i % 8)));");
  line("  return b;");
  line("}");

  for (const auto &[rid, name] : fn) {
    const auto &forms = by.at(rid);
    const Rule &r = *rule_of.at(rid);
    std::vector<std::string> args, params;
    Namer an;
    for (const auto &op : forms[0]->ops) {
      args.push_back(an(ident(op.name)));
      params.push_back((op.cls ? "regs::" + ctype.at(*op.cls) : std::string("std::int64_t")) + " " + args.back());
    }
    std::string pat;
    for (const auto &p : r.pat) pat += (pat.empty() ? "" : " ") + p;
    line("");
    line("// " + comment(pat) + "  (" + comment(rid) + ", " + comment(r.where) + "). The bytes, or std::nullopt.");
    std::string sig = "inline std::optional<bytes> " + name + "(";
    std::string sig_decl;
    std::string fb;  // the forms; declarations go before them only when used
    auto fline = [&](std::string_view l) { fb.append(l).push_back('\n'); };
    for (const Form *f : forms) {
      if (f->ops.size() != args.size()) throw Die{"rule database: forms of " + rid + " differ in operands"};
      const size_t n = f->bytes.size(), nw = std::max<size_t>(1, (n + 7) / 8);
      std::vector<std::string> conds, body;
      std::map<size_t, std::vector<std::string>> acc;
      auto add = [&](std::map<size_t, std::vector<std::string>> t) {
        for (auto &[w, v] : t) acc[w].insert(acc[w].end(), v.begin(), v.end());
      };
      for (size_t j = 0; j < args.size(); j++) {
        const Op &op = f->ops[j];
        const std::string &a = args[j];
        if (op.cls) {
          const std::string rv = "_fiat_r_" + a;
          std::vector<int64_t> allowed;
          for (const auto &g : op.regs) allowed.push_back(db.value(*op.cls, g));
          conds.push_back(member(rv, allowed));
          if (op.cols.empty()) continue;
          const uint64_t base = static_cast<uint64_t>(db.value(*op.cls, op.base));
          const std::string d = base ? "_fiat_d_" + a : rv;
          auto t = spread(d, op.cols, nw);
          if (t.empty()) continue;
          if (base) body.push_back("    const std::uint64_t " + d + " = " + rv + " ^ " + uhex(base) + ";");
          add(std::move(t));
        } else {
          const std::string v = "_fiat_n_" + a;
          const uint64_t base = parse_num(op.base);
          uint64_t mask = 0;
          for (const auto &[i, c] : op.cols) mask |= uint64_t{1} << i;
          const std::string x = base ? "(" + v + " ^ " + uhex(base) + ")" : v;
          const std::string within = ~mask ? "(" + x + " & " + uhex(~mask) + ") == 0" : "true";
          if (~mask) conds.push_back(op.neg ? "(" + within + " || (" + a + " < 0 && " + a + " >= " + i64(static_cast<int64_t>(*op.neg)) + "))" : within);
          const std::string d = ~mask || base ? "_fiat_d_" + a : v;
          if (auto t = spread(d, op.cols, nw); !t.empty()) {
            if (d != v) body.push_back("    const std::uint64_t " + d + " = " + (~mask ? x + " & " + uhex(mask) : x) + ";");
            add(std::move(t));
          }
          if (op.neg && ~mask) {
            const auto sw = to_words(op.sign, nw);
            std::string s;
            for (size_t w = 0; w < sw.size(); w++)
              if (sw[w]) s += " _fiat_acc[" + std::to_string(w) + "] ^= " + uhex(sw[w]) + ";";
            if (!s.empty()) body.push_back("    if (!(" + within + ")) {" + s + " }");
          }
        }
      }
      const auto bw = to_words(f->bytes, nw);
      std::string init;
      for (size_t w = 0; w < bw.size(); w++) init += (w ? ", " : "") + uhex(bw[w]);
      std::string cond;
      for (const auto &c : conds) cond += (cond.empty() ? "" : " && ") + c;
      fline("  if (" + (cond.empty() ? std::string("true") : cond) + ") {  // form " + std::to_string(f->k));
      fline("    " + std::string(acc.empty() && std::none_of(body.begin(), body.end(), [](const std::string &b) { return b.starts_with("    if ("); }) ? "const " : "") + "std::array<std::uint64_t, " + std::to_string(bw.size()) + "> _fiat_acc{" + init + "};");
      for (const auto &b : body)
        if (!b.starts_with("    if (")) fline(b);
      for (const auto &[w, ts] : acc) {
        std::string e;
        for (const auto &t : ts) e += (e.empty() ? "" : " ^ ") + t;
        fline("    _fiat_acc[" + std::to_string(w) + "] ^= " + e + ";");
      }
      for (const auto &b : body)
        if (b.starts_with("    if (")) fline(b);
      fline("    return _fiat_bytes(_fiat_acc, " + std::to_string(n) + ");");
      fline("  }");
    }
    for (size_t j = 0; j < args.size(); j++) {
      const std::string v = std::string("_fiat_") + (forms[0]->ops[j].cls ? "r_" : "n_") + args[j];
      if (uses(fb, v)) sig_decl += "  const std::uint64_t " + v + " = static_cast<std::uint64_t>(" + args[j] + ");\n";
      const bool used = uses(fb, v) || uses(fb, "(" + args[j] + " < 0");
      sig += (j ? ", " : "") + std::string(used ? "" : "[[maybe_unused]] ") + params[j];
    }
    line(sig + ") {");
    o += sig_decl + fb;
    line("  return std::nullopt;");
    line("}");
  }

  line("");
  line("// ------------------------------------------------------------------ by rule identity");
  line("");
  line("template <class T> inline std::optional<T> _fiat_arg(std::string_view s) {");
  line("  std::int64_t v = 0;");
  line("  const auto [p, ec] = std::from_chars(s.data(), s.data() + s.size(), v);");
  line("  const bool num = !s.empty() && ec == std::errc() && p == s.data() + s.size();");
  line("  if constexpr (std::is_enum_v<T>) {");
  line("    if (const auto r = regs::from_name<T>(s)) return r;");
  line("    return num ? regs::from_value<T>(v) : std::nullopt;");
  line("  } else {");
  line("    return num ? std::optional<T>(v) : std::nullopt;");
  line("  }");
  line("}");
  line("");
  line("template <class... A, std::size_t... I>");
  line("inline std::optional<bytes> _fiat_apply(std::optional<bytes> (*f)(A...), std::span<const std::string_view> a, std::index_sequence<I...>) {");
  line("  if (a.size() != sizeof...(A)) return std::nullopt;");
  line("  [[maybe_unused]] const std::tuple<std::optional<A>...> v{_fiat_arg<A>(a[I])...};");
  line("  if (!(std::get<I>(v).has_value() && ...)) return std::nullopt;");
  line("  return f(*std::get<I>(v)...);");
  line("}");
  line("template <auto F> inline std::optional<bytes> _fiat_entry(std::span<const std::string_view> a) {");
  line("  return [&]<class... A>(std::optional<bytes> (*f)(A...)) { return _fiat_apply(f, a, std::index_sequence_for<A...>{}); }(F);");
  line("}");
  line("");
  line("// A rule by identity: its operands as strings (a register by name or value, a number in decimal).");
  line("struct rule {");
  line("  std::string_view id;");
  line("  std::optional<bytes> (*encode)(std::span<const std::string_view>);");
  line("};");
  std::vector<std::pair<std::string, std::string>> sorted = fn;
  std::sort(sorted.begin(), sorted.end());
  line("");
  line("// Every rule with a function, sorted by id.");
  line("inline constexpr std::array<rule, " + std::to_string(sorted.size()) + "> by_id{{");
  for (const auto &[rid, name] : sorted) line("  {" + quote(rid) + ", &_fiat_entry<&" + name + ">},");
  line("}};");
  line("");
  line("// The rule with identity id, or nullptr.");
  line("inline const rule *find_rule(std::string_view id) {");
  line("  const auto *i = std::lower_bound(by_id.begin(), by_id.end(), id, [](const rule &r, std::string_view k) { return r.id < k; });");
  line("  return i != by_id.end() && i->id == id ? i : nullptr;");
  line("}");
  line("");
  line("}  // namespace fiat_encoder");
  return o;
}

}  // namespace enc

// The encoder header for the rule database at path (docs/ENCODERS.md).
template <Reader R = decltype(&read_file)>
[[nodiscard]] std::string emit_encoder(const std::string &path, R read = &read_file) {
  const auto text = read(path);
  if (!text) throw Die{"cannot read " + path};
  const auto sl = path.rfind('/');
  return enc::emit(*text, sl == std::string::npos ? path : path.substr(sl + 1));
}

}  // namespace fiat
