// fiat/model.hpp – canonical model dump and rule identity (docs/MODEL.md). Header-only.
//
// Layer: port L1. The dump is a text rendering of what the engine parsed, the same in every
// port (make portcheck compares them); it mirrors ports/python/fiat/model.py line by line.
// Rule identity is head@hash, the first 8 hex digits of SHA-256 over the canonical text of the
// rule's pattern, guards and bodies, without locations or annotations (SPEC 11).
// Meanings and state declarations (SPEC 15) are dumped too, outside identity.
// Strings are bytes (latin-1 in the Python port); no hashing order or address reaches output.
#pragma once
#include <array>
#include <cstdint>
#include <string>
#include <string_view>
#include <vector>
#include <fiat/engine.hpp>

namespace fiat {

// ------------------------------------------------------------------ SHA-256 (FIPS 180-4)
namespace sha256_detail {
inline constexpr std::array<uint32_t, 64> K = {
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be,
  0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa,
  0x5cb0a9dc, 0x76f988da, 0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967, 0x27b70a85,
  0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3,
  0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070, 0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f,
  0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};
constexpr uint32_t rotr(uint32_t x, int n) { return (x >> n) | (x << (32 - n)); }
constexpr void block(std::array<uint32_t, 8> &h, const std::array<uint8_t, 64> &b) {
  std::array<uint32_t, 64> w{};
  for (int i = 0; i < 16; i++)
    w[i] = uint32_t{b[4 * i]} << 24 | uint32_t{b[4 * i + 1]} << 16 | uint32_t{b[4 * i + 2]} << 8 | uint32_t{b[4 * i + 3]};
  for (int i = 16; i < 64; i++) {
    uint32_t s0 = rotr(w[i - 15], 7) ^ rotr(w[i - 15], 18) ^ (w[i - 15] >> 3);
    uint32_t s1 = rotr(w[i - 2], 17) ^ rotr(w[i - 2], 19) ^ (w[i - 2] >> 10);
    w[i] = w[i - 16] + s0 + w[i - 7] + s1;
  }
  auto [a, bb, c, d, e, f, g, hh] = h;
  for (int i = 0; i < 64; i++) {
    uint32_t t1 = hh + (rotr(e, 6) ^ rotr(e, 11) ^ rotr(e, 25)) + ((e & f) ^ (~e & g)) + K[i] + w[i];
    uint32_t t2 = (rotr(a, 2) ^ rotr(a, 13) ^ rotr(a, 22)) + ((a & bb) ^ (a & c) ^ (bb & c));
    hh = g; g = f; f = e; e = d + t1; d = c; c = bb; bb = a; a = t1 + t2;
  }
  h[0] += a; h[1] += bb; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
}
}  // namespace sha256_detail

// The 32-byte SHA-256 digest of the bytes of s.
constexpr std::array<uint8_t, 32> sha256(std::string_view s) {
  std::array<uint32_t, 8> h = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
  std::array<uint8_t, 64> b{};
  size_t n = 0;
  for (char c : s) { b[n++] = static_cast<uint8_t>(c); if (n == 64) { sha256_detail::block(h, b); n = 0; } }
  uint64_t bits = static_cast<uint64_t>(s.size()) * 8;
  b[n++] = 0x80;
  if (n > 56) { while (n < 64) b[n++] = 0; sha256_detail::block(h, b); n = 0; }
  while (n < 56) b[n++] = 0;
  for (int i = 7; i >= 0; i--) b[n++] = static_cast<uint8_t>(bits >> (8 * i));
  sha256_detail::block(h, b);
  std::array<uint8_t, 32> o{};
  for (size_t i = 0; i < 32; i++) o[i] = static_cast<uint8_t>(h[i / 4] >> (24 - 8 * (i % 4)));
  return o;
}
static_assert(sha256("abc")[0] == 0xba && sha256("abc")[31] == 0xad, "SHA-256 of \"abc\" is ba78...15ad");
static_assert(sha256("")[0] == 0xe3 && sha256("")[31] == 0x55, "SHA-256 of \"\" is e3b0...b855");

// ------------------------------------------------------------------ the dump
inline constexpr std::string_view MODEL_VERSION = "fiat-model 1";

class ModelWriter {
 public:
  explicit ModelWriter(const World &w) : w_(w) {}

  // One token, canonically.
  std::string tok(const Tok &x) const {
    return std::visit(overloaded{
      [](const Num &n) { return std::to_string(n.v); },
      [this](const Id &i) { return name(i.sym); },
      [](const Op &o) { return o.s[0] ? std::string(o.s) : std::string("\\x00"); },
      [](const Str &s) { return quote(*s.s); },
      [](const Pos &p) { return "$" + std::to_string(p.v); },
      [this](const Grp &g) { return g.g->empty() ? std::string("( )") : "( " + toks(*g.g) + " )"; },
    }, x.v);
  }
  static std::string quote(std::string_view s) {
    static constexpr char hex[] = "0123456789abcdef";
    std::string o = "\"";
    for (char c : s) {
      auto b = static_cast<unsigned char>(c);
      if (c == '"' || c == '\\') { o += '\\'; o += c; }
      else if (b >= 0x20 && b < 0x7f) o += c;
      else { o += "\\x"; o += hex[b >> 4]; o += hex[b & 15]; }
    }
    return o + "\"";
  }
  std::string toks(std::span<const Tok> t) const {
    std::string o;
    for (size_t i = 0; i < t.size(); i++) { if (i) o += ' '; o += tok(t[i]); }
    return o;
  }
  // A pattern: the head bare, captures as NAME or NAME:CLASS, literal words quoted.
  std::string pattern(const std::vector<Pat> &p) const {
    std::string o;
    for (size_t i = 0; i < p.size(); i++) {
      const Pat &q = p[i];
      if (i) o += ' ';
      if (!q.lit) { o += name(q.cap); if (q.cls) o += ":" + name(q.cls); }
      else if (auto id = as<Id>(q.t); id && i) o += quote(name(id->sym));
      else o += tok(q.t);
    }
    return o;
  }

  void body(const std::vector<NodeId> &nodes, int ind, std::vector<std::string> &out) const {
    for (NodeId n : nodes) node(at(w_.nodes, n), ind, out);
  }
  void node(const Node &n, int ind, std::vector<std::string> &out) const {
    std::string sp(static_cast<size_t>(2 * ind), ' ');
    switch (n.k) {
      case Kind::Stmt: out.push_back(rstrip(sp + "stmt " + toks(*n.t))); break;
      case Kind::If:
        out.push_back(rstrip(sp + "if " + toks(*n.t)));
        body(n.a, ind + 1, out);
        if (!n.b.empty()) { out.push_back(sp + "else"); body(n.b, ind + 1, out); }
        out.push_back(sp + "end");
        break;
      case Kind::Rule: case Kind::Shape: {
        bool rule = n.k == Kind::Rule;
        auto text = rule ? rule_text(at(w_.rules, n.rule)) : shape_text(at(w_.shapes, n.shape));
        const Tok &h = rule ? at(w_.rules, n.rule).pat[0].t : at(w_.shapes, n.shape).l[0].pat[0].t;
        out.push_back(sp + (rule ? "rule " : "shape ") + name(as<Id>(h)->sym) + "@" + digest(text) + " " + where(n.w));
        for (auto &l : text) out.push_back(sp + l);
        if (const Meaning *m = rule ? at(w_.rules, n.rule).means.get() : nullptr) {   // outside identity: the meaning is not the rule
          out.push_back(sp + "  means " + where(m->w));
          meaning_lines(*m, ind + 2, out);
        }
        out.push_back(sp + "end");
        break;
      }
    }
  }
  // A meaning's body, one line per statement, nested by if/else/end.
  void meaning_lines(const Meaning &m, int ind, std::vector<std::string> &out) const {
    int d = ind;
    for (const Toks &t : m.lines) {
      auto id = as<Id>(t[0]);
      std::string_view h = id ? std::string_view(name(id->sym)) : std::string_view();
      if (h == "end") d--;
      out.push_back(std::string(static_cast<size_t>(2 * std::max(0, d - (h == "else"))), ' ') + toks(t));
      if (h == "if") d++;
    }
  }
  // A state or slice declaration, or a meaning not attached to a rule.
  void extra(const Extra &e, std::vector<std::string> &out) const {
    if (auto dc = std::get_if<Decl>(&e)) { out.push_back(rstrip(dc->kind + " " + where(dc->w) + " " + toks(dc->t))); return; }
    const Meaning &m = *std::get<std::shared_ptr<const Meaning>>(e);
    out.push_back("means " + where(m.w) + (m.has_pat ? " " + pattern(m.pat) : std::string()));
    meaning_lines(m, 1, out);
    out.push_back("end");
  }
  // The lines identity hashes: pattern, then each arm's guard and body.
  std::vector<std::string> rule_text(const Rule &r) const {
    std::vector<std::string> out{"  pat " + pattern(r.pat)};
    for (const Arm &m : r.arms) { out.push_back(rstrip("  arm " + toks(m.guard))); body(m.body, 2, out); }
    return out;
  }
  std::vector<std::string> shape_text(const Shape &s) const {
    std::vector<std::string> out;
    for (const SLine &l : s.l) {
      if (!l.many) out.push_back("  line " + pattern(l.pat));
      else if (l.hi < 0) out.push_back("  block " + name(l.many));
      else out.push_back("  gap " + name(l.many) + " " + std::to_string(l.lo) + " " + std::to_string(l.hi));
      for (const Not &q : l.nots) out.push_back(q.has ? "    not has " + name(q.has) : "    not " + pattern(q.pat));
    }
    if (!s.guard.empty()) out.push_back("  guard " + toks(s.guard));
    out.push_back("  body");
    body(s.body, 2, out);
    return out;
  }
  static std::string digest(const std::vector<std::string> &lines) {
    std::string all;
    for (const auto &l : lines) { all += l; all += '\n'; }
    static constexpr char hex[] = "0123456789abcdef";
    auto d = sha256(all);
    std::string o;
    for (size_t i = 0; i < 4; i++) { o += hex[d[i] >> 4]; o += hex[d[i] & 15]; }
    return o;
  }
  // head@hash for a parsed rule (SPEC 11).
  std::string rule_id(const Rule &r) const { return name(as<Id>(r.pat[0].t)->sym) + "@" + digest(rule_text(r)); }

 private:
  const World &w_;
  const std::string &name(SymId s) const { return at(w_.syms, s).name; }
  static std::string where(const Where &w) { return (w.file ? *w.file : std::string()) + ":" + std::to_string(w.line); }
  // Python str.rstrip() over latin-1: ASCII whitespace, \x1c-\x1f, \x85 and \xa0.
  static std::string rstrip(std::string s) {
    auto ws = [](unsigned char c) { return c == ' ' || (c >= 0x09 && c <= 0x0d) || (c >= 0x1c && c <= 0x1f) || c == 0x85 || c == 0xa0; };
    while (!s.empty() && ws(static_cast<unsigned char>(s.back()))) s.pop_back();
    return s;
  }
};

// head@hash for a rule parsed by w (SPEC 11).
inline std::string rule_id(const World &w, const Rule &r) { return ModelWriter(w).rule_id(r); }

// The canonical model of a loaded program: its world, top-level and overlay nodes.
inline std::string render(const World &w, const std::vector<NodeId> &top, const std::vector<NodeId> &over) {
  ModelWriter m(w);
  std::vector<std::string> out{std::string(MODEL_VERSION)};
  m.body(top, 0, out);
  if (!over.empty()) {
    out.push_back("overlays");
    m.body(over, 1, out);
    out.push_back("end");
  }
  for (const Extra &e : w.extras) m.extra(e, out);
  std::string s;
  for (const auto &l : out) { s += l; s += '\n'; }
  return s;
}

// The canonical model of the program at path and its overlays, as text. Throws Diagnostics or Die.
template <Reader R = decltype(&read_file)>
std::string dump_model(const std::string &path, std::vector<std::string> overlays = {}, R read = &read_file) {
  Program pr = parse_program(path, {}, std::move(overlays), read);
  return render(*pr.w, pr.top, pr.over);
}

}  // namespace fiat
