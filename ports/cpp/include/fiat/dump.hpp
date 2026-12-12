// fiat/dump.hpp – canonical model dump and rule identity (docs/MODEL.md). Header-only.
//
// Layer: port L1. The dump is a text rendering of what the engine parsed, the same in every
// port (make portcheck compares them); it mirrors ports/python/fiat/model.py line by line.
// Rule identity is head@hash, the first 8 hex digits of SHA-256 over the canonical text of the
// rule's pattern, guards and bodies, without locations or annotations (SPEC 11).
// Annotations (SPEC 13) are dumped as note lines after the identity text.
// Meanings and state declarations (SPEC 15) are dumped too, outside identity.
// Strings are bytes (latin-1 in the Python port); no hashing order or address reaches output.
#pragma once
#include <fiat/engine.hpp>
#include <fiat/sha256.hpp>

namespace fiat {

inline constexpr std::string_view MODEL_VERSION = "fiat-model 2";

class ModelWriter {
 public:
  using Out = std::vector<std::string>;
  explicit ModelWriter(const World &w) : w_(w) {}

  // One token, canonically.
  [[nodiscard]] std::string tok(const Tok &x) const {
    return std::visit(overloaded{
      [](const Num &n) { return std::to_string(n.v); },
      [this](const Id &i) { return name(i.sym); },
      [](Op o) { return o == Op::Nul ? std::string("\\x00") : std::string(text(o)); },
      [](const Str &s) { return quote(*s.s); },
      [](const Pos &p) { return "$" + std::to_string(p.v); },
      [this](const Grp &g) { return g.g->empty() ? std::string("( )") : "( " + toks(*g.g) + " )"; },
    }, x.v);
  }
  [[nodiscard]] static std::string quote(std::string_view s) {
    std::string o = "\"";
    for (char c : s) {
      auto b = static_cast<unsigned char>(c);
      if (c == '"' || c == '\\') { o += '\\'; o += c; }
      else if (b >= 0x20 && b < 0x7f) o += c;
      else { o += "\\x"; o += hex[b >> 4]; o += hex[b & 15]; }
    }
    return o + "\"";
  }
  [[nodiscard]] std::string toks(std::span<const Tok> t) const {
    std::string o;
    for (size_t i = 0; i < t.size(); i++) { if (i) o += ' '; o += tok(t[i]); }
    return o;
  }
  // A pattern: the head bare, captures as NAME or NAME:CLASS, literal words quoted.
  [[nodiscard]] std::string pattern(const Pattern &p) const {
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

  void body(std::span<const NodeId> nodes, int ind, Out &out) const {
    for (NodeId n : nodes) node(w_.nodes[n], ind, out);
  }
  void node(const Node &n, int ind, Out &out) const {
    const std::string sp(static_cast<size_t>(2 * ind), ' ');
    std::visit(overloaded{
      [&](const StmtNode &s) { out.push_back(rstrip(sp + "stmt " + toks(*s.t))); },
      [&](const IfNode &f) {
        out.push_back(rstrip(sp + "if " + toks(*f.t)));
        body(f.then, ind + 1, out);
        if (!f.else_.empty()) { out.push_back(sp + "else"); body(f.else_, ind + 1, out); }
        out.push_back(sp + "end");
      },
      [&](const RuleNode &rn) {
        const Rule &r = w_.rules[rn.r];
        headed(sp, "rule ", r.head(), rule_text(r), n.w, out);
        note_lines(r.notes, r.arms, ind + 1, out);
        if (r.means) {   // outside identity: the meaning is not the rule
          out.push_back(sp + "  means " + where_text(r.means->w));
          meaning_lines(*r.means, ind + 2, out);
        }
        out.push_back(sp + "end");
      },
      [&](const ShapeNode &sn) {
        const Shape &s = w_.shapes[sn.s];
        headed(sp, "shape ", shape_head(s), shape_text(s), n.w, out);
        note_lines(s.notes, {}, ind + 1, out);
        out.push_back(sp + "end");
      },
    }, n.v);
  }
  // Annotations (SPEC 13), outside identity: the header's, then each arm's, in source order.
  void note_lines(const Notes &notes, std::span<const Arm> arms, int ind, Out &out) const {
    const std::string sp(static_cast<size_t>(2 * ind), ' ');
    auto note = [&](std::string_view arm, const Toks &t) { out.push_back(rstrip(sp + "note " + std::string(arm) + "@" + toks(std::span(t).subspan(1)))); };
    for (const Toks &t : notes) note("", t);
    for (size_t k = 0; k < arms.size(); k++)
      for (const Toks &t : arms[k].notes) note("arm " + std::to_string(k) + " ", t);
  }
  // A meaning's body, one line per statement, nested by if/else/end.
  void meaning_lines(const Meaning &m, int ind, Out &out) const {
    int d = ind;
    for (const Toks &t : m.lines) {
      auto id = as<Id>(t[0]);
      const std::string_view h = id ? std::string_view(name(id->sym)) : std::string_view();
      if (h == "end") d--;
      out.push_back(std::string(static_cast<size_t>(2 * std::max(0, d - (h == "else"))), ' ') + toks(t));
      if (h == "if") d++;
    }
  }
  // A state or slice declaration, or a meaning not attached to a rule.
  void extra(const Extra &e, Out &out) const {
    std::visit(overloaded{
      [&](const Decl &dc) { out.push_back(rstrip(dc.kind + " " + where_text(dc.w) + " " + toks(dc.t))); },
      [&](const SharedMeaning &m) {
        out.push_back("means " + where_text(m->w) + (m->has_pat ? " " + pattern(m->pat) : std::string()));
        meaning_lines(*m, 1, out);
        out.push_back("end");
      },
    }, e);
  }
  // The lines identity hashes: pattern, then each arm's guard and body.
  [[nodiscard]] Out rule_text(const Rule &r) const {
    Out out{"  pat " + pattern(r.pat)};
    for (const Arm &m : r.arms) { out.push_back(rstrip("  arm " + toks(m.guard))); body(m.body, 2, out); }
    return out;
  }
  [[nodiscard]] Out shape_text(const Shape &s) const {
    Out out;
    for (const SLine &l : s.l) {
      if (l.is_stmt()) out.push_back("  line " + pattern(l.pat));
      else if (l.is_block()) out.push_back("  block " + name(l.many));
      else out.push_back("  gap " + name(l.many) + " " + std::to_string(l.lo) + " " + std::to_string(l.hi));
      for (const Not &q : l.nots) out.push_back(q.has ? "    not has " + name(q.has) : "    not " + pattern(q.pat));
    }
    if (!s.guard.empty()) out.push_back("  guard " + toks(s.guard));
    out.push_back("  body");
    body(s.body, 2, out);
    return out;
  }
  [[nodiscard]] static std::string digest(const Out &lines) {
    std::string all;
    for (const auto &l : lines) { all += l; all += '\n'; }
    const auto d = sha256(all);
    std::string o;
    for (size_t i = 0; i < 4; i++) { o += hex[d[i] >> 4]; o += hex[d[i] & 15]; }
    return o;
  }
  // head@hash for a parsed rule (SPEC 11).
  [[nodiscard]] std::string rule_id(const Rule &r) const { return name(r.head()) + "@" + digest(rule_text(r)); }
  // head@hash for a parsed shape, its head the first word of its first line.
  [[nodiscard]] std::string shape_id(const Shape &s) const { return name(shape_head(s)) + "@" + digest(shape_text(s)); }
  [[nodiscard]] static SymId shape_head(const Shape &s) { return as<Id>(s.l[0].pat[0].t)->sym; }

 private:
  static constexpr std::string_view hex = "0123456789abcdef";
  const World &w_;
  [[nodiscard]] const std::string &name(SymId s) const { return w_.S(s).name; }
  // `rule HEAD@ID FILE:LINE` or `shape ...`, then the identity text.
  void headed(const std::string &sp, std::string_view kw, SymId head, const Out &text, const Where &w, Out &out) const {
    out.push_back(sp + std::string(kw) + name(head) + "@" + digest(text) + " " + where_text(w));
    for (const auto &l : text) out.push_back(sp + l);
  }
  // Python str.rstrip() over latin-1: ASCII whitespace, \x1c-\x1f, \x85 and \xa0.
  [[nodiscard]] static std::string rstrip(std::string s) {
    auto ws = [](unsigned char c) { return c == ' ' || (c >= 0x09 && c <= 0x0d) || (c >= 0x1c && c <= 0x1f) || c == 0x85 || c == 0xa0; };
    while (!s.empty() && ws(static_cast<unsigned char>(s.back()))) s.pop_back();
    return s;
  }
};

// head@hash for a rule parsed by w (SPEC 11).
[[nodiscard]] inline std::string rule_id(const World &w, const Rule &r) { return ModelWriter(w).rule_id(r); }

// The canonical model of a loaded program: its world, top-level and overlay nodes.
[[nodiscard]] inline std::string render(const World &w, std::span<const NodeId> top, std::span<const NodeId> over) {
  const ModelWriter m(w);
  ModelWriter::Out out{std::string(MODEL_VERSION)};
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
[[nodiscard]] std::string dump_model(const std::string &path, std::vector<std::string> overlays = {}, R read = &read_file) {
  Program pr = parse_program(path, {}, std::move(overlays), std::move(read));
  return render(*pr.w, pr.top, pr.over);
}

}  // namespace fiat
