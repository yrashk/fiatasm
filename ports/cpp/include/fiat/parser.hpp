// fiat/parser.hpp – loaded lines to model nodes: blocks, rules, arms, shapes (SPEC 3-5). fiat0: parse.
//
// Layer: L1. Input is the flat line list the loader (fiat/loader.hpp) produced; output is nodes,
// rules and shapes appended to a World, children before their parent, as fiat0 appends them.
// Invariants: a `ghost NAME` statement marks NAME a ghost unless NAME is a capture of an
// enclosing rule or shape (capture marks are set and cleared symmetrically around each body).
// Top-level `with "path"` lines are collected for the caller unless overlays are being parsed.
#pragma once
#include <fiat/model.hpp>

namespace fiat {

// One non-empty source line after loading; means: the meaning attached to this rule header, if any;
// notes: the annotations stacked above it (the parser keeps those on rule headers, arms and shapes).
struct Line { SharedToks t; Where w; SharedMeaning means; Notes notes = {}; };

// A rule or shape pattern from the tokens after `rule`: the head, then captures NAME or NAME:CLASS,
// quoted words as literal words, anything else literal.
[[nodiscard]] inline Pattern parse_pattern(std::span<const Tok> t, const Where &w, Symbols &syms) {
  if (t.empty() || !is<Id>(t[0])) die(w, "a rule begins with a word");
  Pattern p{Pat{true, t[0], {}, {}}};
  for (size_t i = 1; i < t.size(); i++) {
    if (auto id = as<Id>(t[i])) {
      Pat q{false, t[i], id->sym, {}};
      if (i + 2 < t.size() && is_op(t[i + 1], Op::Colon) && is<Id>(t[i + 2])) { q.cls = as<Id>(t[i + 2])->sym; i += 2; }
      p.push_back(std::move(q));
    } else if (auto s = as<Str>(t[i])) p.push_back(Pat{true, Tok{Id{syms.intern(*s->s)}}, {}, {}});
    else p.push_back(Pat{true, t[i], {}, {}});
  }
  return p;
}

class Parser {
 public:
  // with: where top-level `with "path"` overlays go; nullptr while parsing overlays (then `with` is a statement).
  Parser(World &w, std::span<const Line> lines, std::vector<std::string> *with) : w_(w), k_(w.k), lines_(lines), with_(with) {}

  // Parse lines from p into out until the end, or, if inner, a line starting `end`, `else` or `|`.
  // Returns the index of the line that stopped it.
  size_t parse(std::vector<NodeId> &out, size_t p, bool inner) {
    while (p < lines_.size()) {
      const Line &ln = lines_[p];
      const Toks &t = *ln.t;
      const Where &w = ln.w;
      const Tok &h = t[0];
      if (inner && (is_id(h, k_.end) || is_id(h, k_.else_) || is_op(h, Op::Bar))) return p;
      if (!inner && with_ && is_id(h, k_.with)) {
        if (t.size() != 2 || !is<Str>(t[1])) die(w, "with \"path\"");
        with_->push_back(resolve(w.file ? std::string_view(*w.file) : std::string_view(), *as<Str>(t[1])->s));
        p++;
        continue;
      }
      if (is_id(h, k_.if_)) {
        IfNode n{share(std::span(t).subspan(1)), {}, {}};
        p = parse(n.then, p + 1, true);
        if (begins_id(p, k_.else_)) p = parse(n.else_, p + 1, true);
        if (!at_end(p)) die(w, "block has no end");
        p++;
        add(out, Node{std::move(n), w});
      } else if (is_id(h, k_.rule)) {
        p = t.size() == 1 ? parse_shape(out, p, w) : parse_rule(out, p, ln);
      } else if (is_id(h, k_.end) || is_id(h, k_.else_)) {
        die(w, is_id(h, k_.end) ? "stray end" : "stray else");
      } else {
        add(out, stmt(t, w));
        p++;
      }
    }
    return p;
  }

 private:
  World &w_;
  const Keywords &k_;
  std::span<const Line> lines_;
  std::vector<std::string> *with_;
  std::vector<bool> capd_;   // by SymId: a capture of an enclosing rule or shape

  void add(std::vector<NodeId> &v, Node n) {
    if (auto s = std::get_if<StmtNode>(&n.v); s && s->t->size() > 1 && is_id((*s->t)[0], k_.ghost))
      if (auto g = as<Id>((*s->t)[1]); g && !captured(g->sym)) w_.S(g->sym).ghost = true;
    v.push_back(w_.nodes.push(std::move(n)));
  }
  [[nodiscard]] static Node stmt(std::span<const Tok> t, const Where &w) { return Node{StmtNode{share(t)}, w}; }
  [[nodiscard]] Pattern pattern(std::span<const Tok> t, const Where &w) { return parse_pattern(t, w, w_.syms); }
  [[nodiscard]] bool captured(SymId s) const { return s.index() < capd_.size() && capd_[s.index()]; }
  void mark(SymId s, bool on) {
    if (s.index() >= capd_.size()) capd_.resize(w_.syms.size());
    capd_[s.index()] = on;
  }
  void capmark(const Pattern &p, SymId many, bool on) {
    for (const Pat &q : p) if (!q.lit) mark(q.cap, on);
    if (many) mark(many, on);
  }
  [[nodiscard]] const Toks &toks(size_t p) const { return *lines_[p].t; }
  [[nodiscard]] bool at_end(size_t p) const { return p < lines_.size() && toks(p).size() == 1 && is_id(toks(p)[0], k_.end); }
  [[nodiscard]] bool begins_id(size_t p, SymId s) const { return p < lines_.size() && is_id(toks(p)[0], s); }
  [[nodiscard]] bool begins_op(size_t p, Op o) const { return p < lines_.size() && is_op(toks(p)[0], o); }

  // `rule PAT => STMT`, `rule PAT` BODY `end`, or `rule PAT` then `| GUARD [=> STMT]` arms and `end`.
  size_t parse_rule(std::vector<NodeId> &out, size_t p, const Line &ln) {
    const Toks &t = *ln.t;
    const Where &w = ln.w;
    Rule r;
    r.w = w;
    r.means = ln.means;
    r.notes = ln.notes;
    if (auto a = find_op(t, Op::Arrow)) {
      const size_t ai = *a;
      r.pat = pattern(std::span(t).subspan(1, ai - 1), w);
      capmark(r.pat, {}, true);
      Arm m;
      add(m.body, stmt(std::span(t).subspan(ai + 1), w));
      r.arms.push_back(std::move(m));
      p++;
    } else {
      r.pat = pattern(std::span(t).subspan(1), w);
      p++;
      capmark(r.pat, {}, true);
      if (!begins_op(p, Op::Bar)) {
        Arm m;
        p = parse(m.body, p, true);
        r.arms.push_back(std::move(m));
      } else while (begins_op(p, Op::Bar)) {
        const Toks &x = toks(p);
        Arm m;
        m.notes = lines_[p].notes;
        if (auto b = find_op(x, Op::Arrow)) {
          const size_t bi = *b;
          m.guard.assign(x.begin() + 1, x.begin() + static_cast<ptrdiff_t>(bi));
          add(m.body, stmt(std::span(x).subspan(bi + 1), lines_[p].w));
          p++;
        } else {
          m.guard.assign(x.begin() + 1, x.end());
          p = parse(m.body, p + 1, true);
        }
        r.arms.push_back(std::move(m));
      }
      if (!at_end(p)) die(w, "block has no end");
      p++;
    }
    capmark(r.pat, {}, false);
    add(out, Node{RuleNode{w_.rules.push(std::move(r))}, w});
    return p;
  }

  [[nodiscard]] static Pattern label_pat(const Tok &a, const Tok &b) { return {Pat{false, a, as<Id>(a)->sym, {}}, Pat{true, b, {}, {}}}; }
  // `rule` alone, then lines, gaps, blocks and exclusions, then `=> [if GUARD]`, the body and `end`.
  size_t parse_shape(std::vector<NodeId> &out, size_t p, const Where &w) {
    size_t q = p + 1;
    while (q < lines_.size() && !begins_op(q, Op::Arrow)) q++;
    if (q == lines_.size()) die(w, "shape has no =>");
    Shape s;
    s.w = w;
    s.notes = lines_[p].notes;
    for (size_t i = p + 1; i < q; i++) {
      const Toks &x = toks(i);
      const Where &xw = lines_[i].w;
      SLine *pv = s.l.empty() ? nullptr : &s.l.back();
      SLine l;
      if (auto id = as<Id>(x[0]); id && w_.many(id->sym)) {
        l.many = id->sym;
        l.hi = -1;
        if (x.size() == 4 && is<Num>(x[1]) && is_op(x[2], Op::Comma) && is<Num>(x[3]) && as<Num>(x[1])->v >= 0 && as<Num>(x[1])->v <= as<Num>(x[3])->v) {
          l.lo = as<Num>(x[1])->v;
          l.hi = std::min<int64_t>(as<Num>(x[3])->v, 1 << 24);
        } else if (x.size() != 1) die(xw, "a gap is NAME... MIN, MAX");
      } else if (is_op(x[0], Op::Bang)) {
        if (!pv || !pv->is_gap()) die(xw, "! follows a gap");
        Not nq;
        if (x.size() == 3 && is_id(x[1], k_.has) && is<Id>(x[2])) nq.has = as<Id>(x[2])->sym;
        else if (x.size() == 3 && is<Id>(x[1]) && is_op(x[2], Op::Colon)) nq.pat = label_pat(x[1], x[2]);
        else nq.pat = pattern(std::span(x).subspan(1), xw);
        pv->nots.insert(pv->nots.begin(), std::move(nq));
        continue;
      } else if (x.size() == 2 && is<Id>(x[0]) && is_op(x[1], Op::Colon)) l.pat = label_pat(x[0], x[1]);
      else l.pat = pattern(x, xw);
      if (pv && l.many && pv->many) die(xw, "two open runs in a row");
      s.l.push_back(std::move(l));
    }
    if (s.l.empty() || s.l.front().many || s.l.back().many) die(w, "a shape begins and ends with a statement");
    if (const Toks &g = toks(q); g.size() > 1) {
      if (!is_id(g[1], k_.if_)) die(w, "expected => or => if E");
      s.guard.assign(g.begin() + 2, g.end());
    }
    for (const SLine &l : s.l) capmark(l.pat, l.many, true);
    p = parse(s.body, q + 1, true);
    if (!at_end(p)) die(w, "block has no end");
    for (const SLine &l : s.l) capmark(l.pat, l.many, false);
    add(out, Node{ShapeNode{w_.shapes.push(std::move(s))}, w});
    return p + 1;
  }
};

}  // namespace fiat
