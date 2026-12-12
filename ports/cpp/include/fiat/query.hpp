// fiat/query.hpp – L3 queries (docs/QUERY.md): what a program's rules do, as canonical text.
// Header-only; mirrors ports/python/fiat/query.py.
//
// Layer: port L3, over the engine (L2, fiat/settle.hpp) and the model dump (L1, fiat/dump.hpp),
// which prints every token, rule id, shape id and `show` line. Queries:
//   encode TEXT     TEXT appended as a new last line of the program: its bytes and expansion tree
//   line FILE:LINE  the expansion trees of the top-level statements at FILE:LINE
//   rules HEAD      the rules for HEAD in the order the engine tries them
//   class NAME      the rules with a capture of class NAME, in model order
//   show ID         the model of the rules and shapes whose identity is ID
//   means ID        the meanings of the rules and standalone meanings with identity ID, as trees
//   notes @WORD     the rules and shapes annotated @WORD, with those annotations
// Invariants: trees describe the final round, the one whose bytes are the image; a root is a
// frame entered with an empty stack and carries the location of its top-level statement (the
// window's first, for a shape). Recording costs nothing without a query: Trace is the world's
// Tracer only here, and the engine tests World::trace once per statement, shape and arm choice.
// Units (`use`) are other worlds and are never traced.
#pragma once
#include <algorithm>
#include <charconv>
#include <cstdio>
#include <fiat/dump.hpp>

namespace fiat {

inline constexpr std::string_view QUERY_VERSION = "fiat-query 1";

// Records the expansion tree of the round that runs, keeping the last round's.
class Trace final : public Tracer {
 public:
  // One statement or shape application. Kids index frames.
  struct Frame {
    ShapeId shape;           // set for a shape application
    size_t covers = 0;       // the statements the shape took
    Toks toks;               // the statement as instantiated
    int64_t at = 0;          // `$` at its start
    size_t out0 = 0, out1 = 0;
    RuleId rule;             // the rule that took the statement, if one did
    size_t arm = 0;
    std::vector<size_t> kids;
    Where where;             // roots only: the top-level statement's location
  };
  std::vector<Frame> frames;   // the current round's
  std::vector<size_t> roots;

  explicit Trace(World &w) : w_(w) { w_.trace = this; }
  ~Trace() override { w_.trace = nullptr; }
  Trace(const Trace &) = delete;
  Trace &operator=(const Trace &) = delete;

  void enter(const State &st, std::span<const Tok> stmt) override { push(st).toks.assign(stmt.begin(), stmt.end()); }
  void enter(const State &st, const Win &win) override {
    Frame &f = push(st);
    f.shape = win.s;
    f.covers = win.used;
  }
  void leave(const State &st) override {
    frames[stack_.back()].out1 = st.out.size();
    stack_.pop_back();
  }
  void rule(RuleId r, size_t arm) override {
    Frame &f = frames[stack_.back()];
    f.rule = r;
    f.arm = arm;
  }

 private:
  World &w_;
  std::vector<size_t> stack_;
  int64_t round_ = -1;

  Frame &push(const State &st) {
    if (stack_.empty() && st.round != round_) { round_ = st.round; roots.clear(); frames.clear(); }
    const size_t i = frames.size();
    Frame &f = frames.emplace_back();
    f.at = st.pos;
    f.out0 = f.out1 = st.out.size();
    if (stack_.empty()) { f.where = st.wat; roots.push_back(i); }
    else frames[stack_.back()].kids.push_back(i);
    stack_.push_back(i);
    return f;
  }
};

namespace query_detail {

using Out = ModelWriter::Out;

[[nodiscard]] inline std::string rstrip_spaces(std::string s) {
  while (!s.empty() && s.back() == ' ') s.pop_back();
  return s;
}
[[nodiscard]] inline std::string strip_spaces(std::string_view s) {
  while (!s.empty() && s.front() == ' ') s.remove_prefix(1);
  while (!s.empty() && s.back() == ' ') s.remove_suffix(1);
  return std::string(s);
}

// `0xAT +N`: where a frame starts and the bytes it wrote.
[[nodiscard]] inline std::string span_text(const Trace::Frame &f) {
  char b[48];
  std::snprintf(b, sizeof b, "0x%llx +%zu", static_cast<unsigned long long>(f.at), f.out1 - f.out0);
  return b;
}

inline void frame_lines(const World &w, const ModelWriter &m, const Trace &tr, size_t i, int ind, Out &out) {
  const Trace::Frame &f = tr.frames[i];
  const std::string sp(static_cast<size_t>(2 * ind), ' ');
  if (f.shape) {
    out.push_back(sp + "shape " + m.shape_id(w.shapes[f.shape]) + " " + span_text(f) + " covers " + std::to_string(f.covers));
    for (size_t k : f.kids) frame_lines(w, m, tr, k, ind + 1, out);
    return;
  }
  out.push_back(rstrip_spaces(sp + "stmt " + span_text(f) + " " + m.toks(f.toks)));
  int kid = ind + 1;
  if (f.rule) {
    out.push_back(sp + "  rule " + m.rule_id(w.rules[f.rule]) + " arm " + std::to_string(f.arm));
    kid = ind + 2;
  }
  for (size_t k : f.kids) frame_lines(w, m, tr, k, kid, out);
}

// The bytes the roots at (file, line) wrote, then their trees.
inline void trees(const World &w, const Trace &tr, const std::string &image, std::string_view file, int64_t line, Out &out) {
  static constexpr std::string_view hex = "0123456789abcdef";
  const ModelWriter m(w);
  std::vector<size_t> sel;
  for (size_t r : tr.roots) {
    const Where &at = tr.frames[r].where;
    if (at.file && *at.file == file && at.line == line) sel.push_back(r);
  }
  std::string b = "bytes";
  for (size_t r : sel)
    for (size_t i = tr.frames[r].out0; i < tr.frames[r].out1; i++) {
      const auto c = static_cast<unsigned char>(image[i]);
      b += ' ';
      b += hex[c >> 4];
      b += hex[c & 15];
    }
  out.push_back(b);
  for (size_t r : sel) frame_lines(w, m, tr, r, 0, out);
}

// Every rule and shape node, nested ones included, in model order.
inline void walk(const World &w, std::span<const NodeId> nodes, std::vector<NodeId> &into) {
  for (NodeId n : nodes) {
    const Node &x = w.nodes[n];
    if (std::holds_alternative<RuleNode>(x.v) || std::holds_alternative<ShapeNode>(x.v)) into.push_back(n);
    else if (auto f = std::get_if<IfNode>(&x.v)) { walk(w, f->then, into); walk(w, f->else_, into); }
  }
}
[[nodiscard]] inline std::vector<NodeId> walk(const Program &pr) {
  std::vector<NodeId> v;
  walk(*pr.w, pr.top, v);
  walk(*pr.w, pr.over, v);
  return v;
}

// A meaning statement (SPEC 15) as a fully bracketed tree; expressions by SPEC 4 precedence.
class MeaningTree {
 public:
  MeaningTree(const World &w, const ModelWriter &m, std::span<const Tok> t, const Where &at) : w_(w), m_(m), t_(t), at_(at) {}

  // One statement, without its if/else/end structure.
  std::string stmt() {
    auto id = t_.empty() ? nullptr : as<Id>(t_[0]);
    if (!id) bad();
    const std::string &h = w_.S(id->sym).name;
    i_ = 1;
    if (h == "if") return end("if " + expr(1));
    if (h == "else" || h == "end") return end(h);
    if (h == "trap") {
      auto s = t_.size() == 2 ? as<Str>(t_[1]) : nullptr;
      if (!s) bad();
      return "trap " + ModelWriter::quote(*s->s);
    }
    if (h == "store" && op(Op::LParen)) {
      std::vector<std::string> a = args();
      if (a.size() != 3) bad();
      return end("store " + a[0] + " " + a[1] + " " + a[2]);
    }
    std::string dest = h;
    if (op(Op::LBrack)) { const std::string e = expr(1); need(Op::RBrack); dest = "(index " + h + " " + e + ")"; }
    need(Op::Eq);
    const std::string e = expr(1);
    return end(dest == "pc" ? "pc " + e : "set " + dest + " " + e);
  }
  [[noreturn]] void bad() const { die(at_, "not a meaning statement: " + m_.toks(t_)); }

 private:
  const World &w_;
  const ModelWriter &m_;
  std::span<const Tok> t_;
  const Where &at_;
  size_t i_ = 0;

  bool op(Op o) {
    if (i_ < t_.size()) if (auto x = as<Op>(t_[i_]); x && *x == o) { i_++; return true; }
    return false;
  }
  void need(Op o) { if (!op(o)) bad(); }
  std::string end(std::string s) const { if (i_ != t_.size()) bad(); return s; }
  // Comma-separated expressions after '(' up to its ')'.
  std::vector<std::string> args() {
    std::vector<std::string> a;
    if (op(Op::RParen)) return a;
    for (;;) {
      a.push_back(expr(1));
      if (op(Op::RParen)) return a;
      need(Op::Comma);
    }
  }
  std::string atom() {
    if (i_ >= t_.size()) bad();
    const Tok &x = t_[i_++];
    if (auto n = as<Num>(x)) return std::to_string(n->v);
    if (auto s = as<Str>(x)) return ModelWriter::quote(*s->s);
    if (auto o = as<Op>(x)) {
      if (*o == Op::LParen) { std::string e = expr(1); need(Op::RParen); return e; }
      if (*o == Op::Minus) return "(neg " + atom() + ")";
      if (*o == Op::Tilde) return "(not " + atom() + ")";
      if (*o == Op::Bang) return "(lnot " + atom() + ")";
      if (*o == Op::Dollar) return "$";
      bad();
    }
    auto id = as<Id>(x);
    if (!id) bad();
    const std::string &n = w_.S(id->sym).name;
    if (op(Op::LParen)) {
      std::string o = "(" + n;
      for (const auto &a : args()) o += " " + a;
      return o + ")";
    }
    if (op(Op::LBrack)) { std::string e = expr(1); need(Op::RBrack); return "(index " + n + " " + e + ")"; }
    return n;
  }
  std::string expr(int lv) {
    std::string a = atom();
    while (i_ < t_.size()) {
      auto o = as<Op>(t_[i_]);
      const int p = o ? eval_detail::prec[static_cast<size_t>(*o)] : 0;
      if (!p || p < lv) break;
      i_++;
      a = "(" + std::string(text(*o)) + " " + a + " " + expr(p + 1) + ")";
    }
    return a;
  }
};

// A meaning's statements as trees, two spaces per level under its header.
inline void means_lines(const World &w, const ModelWriter &m, const Meaning &mn, Out &out) {
  int d = 1;
  for (const Toks &t : mn.lines) {
    MeaningTree x(w, m, t, mn.w);
    const std::string s = x.stmt();
    if (s == "else" || s == "end") d--;
    if (d < 1) x.bad();
    out.push_back(std::string(static_cast<size_t>(2 * d), ' ') + s);
    if (s.starts_with("if ") || s == "else") d++;
  }
  if (d != 1) die(mn.w, "means without end");
}

// A standalone meaning's identity: its head and the digest of its pattern line.
[[nodiscard]] inline std::string means_id(const World &w, const ModelWriter &m, const Meaning &mn) {
  return w.S(as<Id>(mn.pat[0].t)->sym).name + "@" + ModelWriter::digest({"  pat " + m.pattern(mn.pat)});
}

// Settle pr on eng, traced by whatever the world holds. The image; throws as run_program does.
[[nodiscard]] inline std::string settle(Engine &eng, const Program &pr) {
  eng.settle(pr.top, pr.lastover);
  State &st = eng.state();
  if (!st.errs.empty()) throw Diagnostics{std::move(st.errs)};
  return st.out;
}

// The trees of the roots at (file, line) of the program at path, read through read.
template <class R>
void traced(const std::string &path, const std::vector<std::string> &args, const std::vector<std::string> &overlays, R read,
            std::string_view file, int64_t line, Out &out) {
  Program pr = parse_program(path, args, overlays, std::move(read));
  Trace tr(*pr.w);
  Engine eng(*pr.w);
  const std::string image = settle(eng, pr);
  trees(*pr.w, tr, image, file, line, out);
}

}  // namespace query_detail

// The canonical answer to query q about the program at path. Throws Diagnostics or Die.
template <Reader R = decltype(&read_file)>
[[nodiscard]] std::string query(const std::string &path, std::string_view q, const std::vector<std::string> &args = {},
                                const std::vector<std::string> &overlays = {}, R read = &read_file) {
  using namespace query_detail;
  const std::string qs = strip_spaces(q);
  const size_t sp = qs.find(' ');
  const std::string verb = qs.substr(0, sp), arg = sp == std::string::npos ? std::string() : strip_spaces(std::string_view(qs).substr(sp + 1));
  Out out{std::string(QUERY_VERSION), rstrip_spaces(verb + " " + arg)};
  if (verb == "encode") {
    auto text = read(path);
    if (!text) die({}, "cannot read " + path);
    if (!text->empty() && text->back() != '\n') *text += '\n';
    *text += arg + '\n';
    const auto line = static_cast<int64_t>(std::ranges::count(*text, '\n'));
    auto appended = [&](const std::string &p) -> std::optional<std::string> { return p == path ? std::optional(*text) : read(p); };
    traced(path, args, overlays, appended, path, line, out);
  } else if (verb == "line") {
    const size_t c = arg.rfind(':');
    const std::string file = c == std::string::npos ? std::string() : arg.substr(0, c);
    const std::string_view n = c == std::string::npos ? std::string_view(arg) : std::string_view(arg).substr(c + 1);
    if (file.empty() || n.empty() || !std::ranges::all_of(n, [](char d) { return d >= '0' && d <= '9'; })) die({}, "query: line FILE:LINE");
    int64_t line = -1;   // a number too big for any line matches none
    std::from_chars(n.data(), n.data() + n.size(), line);
    traced(path, args, overlays, std::move(read), file, line, out);
  } else if (verb == "rules") {
    Program pr = parse_program(path, args, overlays, std::move(read));
    Engine eng(*pr.w);
    (void)settle(eng, pr);
    const World &w = *pr.w;
    const ModelWriter m(w);
    const SymId h = w.syms.find(arg);
    for (RuleId r = h ? eng.first(h) : RuleId{}; r; r = eng.below(r, h)) {
      const Rule &x = w.rules[r];
      out.push_back("rule " + m.rule_id(x) + " " + where_text(x.w) + (x.over ? " overlay" : ""));
    }
  } else if (verb == "class") {
    Program pr = parse_program(path, args, overlays, std::move(read));
    const World &w = *pr.w;
    const ModelWriter m(w);
    for (NodeId n : walk(pr))
      if (auto rn = std::get_if<RuleNode>(&w.nodes[n].v)) {
        const Rule &r = w.rules[rn->r];
        if (std::ranges::any_of(r.pat, [&](const Pat &p) { return p.cls && w.S(p.cls).name == arg; }))
          out.push_back("rule " + m.rule_id(r) + " " + where_text(w.nodes[n].w));
      }
  } else if (verb == "show") {
    Program pr = parse_program(path, args, overlays, std::move(read));
    const World &w = *pr.w;
    const ModelWriter m(w);
    std::vector<NodeId> hits;
    for (NodeId n : walk(pr)) {
      const Node &x = w.nodes[n];
      auto rn = std::get_if<RuleNode>(&x.v);
      if ((rn ? m.rule_id(w.rules[rn->r]) : m.shape_id(w.shapes[std::get<ShapeNode>(x.v).s])) == arg) hits.push_back(n);
    }
    if (hits.empty()) die({}, "query: no rule or shape " + arg);
    for (NodeId n : hits) m.node(w.nodes[n], 0, out);
  } else if (verb == "means") {
    Program pr = parse_program(path, args, overlays, std::move(read));
    const World &w = *pr.w;
    const ModelWriter m(w);
    size_t hits = 0;
    for (NodeId n : walk(pr))
      if (auto rn = std::get_if<RuleNode>(&w.nodes[n].v); rn && m.rule_id(w.rules[rn->r]) == arg) {
        hits++;
        const auto &mn = w.rules[rn->r].means;
        out.push_back("means " + arg + " " + (mn ? where_text(mn->w) : std::string("none")));
        if (mn) means_lines(w, m, *mn, out);
      }
    for (const Extra &e : w.extras)
      if (auto mp = std::get_if<SharedMeaning>(&e); mp && (*mp)->has_pat && means_id(w, m, **mp) == arg) {
        hits++;
        out.push_back("means " + arg + " " + where_text((*mp)->w));
        means_lines(w, m, **mp, out);
      }
    if (!hits) die({}, "query: no rule or meaning " + arg);
  } else if (verb == "notes") {
    if (arg.size() < 2 || arg[0] != '@') die({}, "query: notes @WORD");
    const std::string word = arg.substr(1);
    Program pr = parse_program(path, args, overlays, std::move(read));
    const World &w = *pr.w;
    const ModelWriter m(w);
    auto has = [&](const Notes &ns) {
      Notes o;
      for (const Toks &t : ns)
        if (auto id = as<Id>(t[1]); id && w.S(id->sym).name == word) o.push_back(t);
      return o;
    };
    for (NodeId n : walk(pr)) {
      const Node &x = w.nodes[n];
      const auto rn = std::get_if<RuleNode>(&x.v);
      const Notes notes = has(rn ? w.rules[rn->r].notes : w.shapes[std::get<ShapeNode>(x.v).s].notes);
      std::vector<Arm> arms;
      bool any = !notes.empty();
      if (rn)
        for (const Arm &a : w.rules[rn->r].arms) { arms.push_back(Arm{{}, {}, has(a.notes)}); any |= !arms.back().notes.empty(); }
      if (!any) continue;
      out.push_back((rn ? "rule " + m.rule_id(w.rules[rn->r]) : "shape " + m.shape_id(w.shapes[std::get<ShapeNode>(x.v).s])) + " " + where_text(x.w));
      m.note_lines(notes, arms, 1, out);
    }
  } else {
    die({}, "query: encode TEXT, line FILE:LINE, rules HEAD, class NAME, show ID, means ID or notes @WORD");
  }
  std::string s;
  for (const auto &l : out) { s += l; s += '\n'; }
  return s;
}

}  // namespace fiat
