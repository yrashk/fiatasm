// fiat/settle.hpp – running a program to a fixed point (SPEC 6-9, 12). fiat0: settle, run, exec,
// apply, apply_shape, emit, set_ghost.
//
// Layer: L2. An Engine settles one World: each round runs the top-level nodes in order, rules
// and shapes taking effect where they stand, until a round changes nothing (no decree, ghost or
// rule floor moved). Rule arms ratchet: a rule site's floor only rises, so later rounds never
// pick an earlier arm (`moved`). 64 quiet rounds without a ratchet step is counterfeit.
// Invariants: overlay rules and shapes sit above the program's (link_program); a rule site is
// named by the top-level cell and the path of sites above it, so floors and `.locals` are stable
// across rounds; nothing in the output depends on hash order or addresses.
// L3 queries attach a Tracer to the world (World::trace); without one each hook is a null test.
#pragma once
#include <fiat/shapes.hpp>

namespace fiat {

// What a query (fiat/query.hpp) records while a program settles: each statement as instantiated
// and each shape application (enter ... leave, nested), and the rule and arm that took the
// statement entered last. Hooks see the state as it is when they fire.
class Tracer {
 public:
  virtual ~Tracer() = default;
  virtual void enter(const State &st, std::span<const Tok> stmt) = 0;
  virtual void enter(const State &st, const Win &shape) = 0;
  virtual void leave(const State &st) = 0;
  virtual void rule(RuleId r, size_t arm) = 0;   // arm: its index within rule r, from 0
};

class Engine {
 public:
  explicit Engine(World &w) : w_(w), k_(w.k), st_(w), m_(st_), ev_(st_), fit_(st_, m_, ev_) {}

  // Settle the top-level nodes; lastover: the oldest overlay shape (program shapes chain below it).
  void settle(std::span<const NodeId> top, ShapeId lastover) {
    const SharedStr empty = share_str({});
    std::vector<Item> it;
    it.reserve(top.size());
    for (NodeId n : top) it.push_back({n, nullptr, std::nullopt, empty});
    for (int quiet = 0;;) {
      st_.round++;
      st_.changed = st_.round == 1;
      st_.moved = false;
      st_.ndecreed = 0;
      st_.flow++;
      st_.pos = 0;
      st_.out.clear();
      st_.errs.clear();
      st_.scope = k_.empty;
      st_.shapes_head = {};
      if (lastover) w_.shapes[lastover].older = {};
      for (size_t i = 0; i < top.size();) {
        const Node &n = w_.nodes[top[i]];
        if (auto rn = std::get_if<RuleNode>(&n.v)) {   // a rule takes effect here, newest first
          Rule &r = w_.rules[rn->r];
          SymState &y = st_[r.head()];
          r.older = y.rround == st_.round ? y.rules : RuleId{};
          y.rules = rn->r;
          y.rround = st_.round;
          i++;
          continue;
        }
        if (auto sn = std::get_if<ShapeNode>(&n.v)) {
          w_.shapes[sn->s].older = st_.shapes_head;
          st_.shapes_head = sn->s;
          if (lastover) w_.shapes[lastover].older = st_.shapes_head;
          i++;
          continue;
        }
        st_.cell = static_cast<int64_t>(i);
        st_.count = 0;
        st_.dyn = empty;
        st_.under = {};
        st_.has_org = false;
        st_.wat = n.w;
        if (auto win = fit_.window(std::span(it).subspan(i))) {
          apply_shape(*win, 0);
          i += win->used;
        } else {
          exec(top[i], nullptr, st_.pos, empty, 0);
          i++;
        }
        if (st_.has_org) st_.pos = st_.org;
      }
      if (st_.ndecreed != st_.last_ndecreed) st_.changed = true;
      st_.last_ndecreed = st_.ndecreed;
      st_.each_cell([this](GhostCell &g) {
        Val v = g.round == st_.round ? g.v : Val{};
        if (!(v == g.last)) st_.changed = true;
        g.last = v;
      });
      for (size_t s = 0, n = st_.nsyms(); s < n; s++) {
        const SymId id = SymId::from(s);
        SymState &y = st_[id];
        if (y.round == st_.round && !(y.val == y.old)) st_.changed = true;
        else if (w_.S(id).ghost) {
          Val v = st_.greg(id);
          if (!(v == y.glast)) st_.changed = true;
          y.glast = v;
        }
      }
      if (!st_.changed) break;
      quiet = st_.moved ? 0 : quiet + 1;
      if (quiet > 64) die({}, "counterfeit: these decrees never settle");
    }
  }

  [[nodiscard]] State &state() { return st_; }

  // The newest rule for head h: overlay rules first, then this round's program rules.
  [[nodiscard]] RuleId first(SymId h) {
    if (RuleId o = w_.S(h).over) return o;
    const SymState &y = st_[h];
    return y.rround == st_.round ? y.rules : RuleId{};
  }
  // The rule after r for head h: overlay rules lead into program rules.
  [[nodiscard]] RuleId below(RuleId r, SymId h) {
    const Rule &x = w_.rules[r];
    if (x.older) return x.older;
    const SymState &y = st_[h];
    return x.over && y.rround == st_.round ? y.rules : RuleId{};
  }

 private:
  World &w_;
  const Keywords &k_;
  State st_;
  Matcher m_;
  Evaluator ev_;
  Fitter fit_;

  // Enters a rule site for one body: its path, site counter and `next` rule; restores them on exit.
  class Site {
   public:
    Site(State &st, SharedStr path, RuleId under) : st_(st), dyn_(std::move(st.dyn)), count_(st.count), under_(st.under) {
      st.dyn = std::move(path);
      st.count = 0;
      st.under = under;
    }
    ~Site() { st_.dyn = std::move(dyn_); st_.count = count_; st_.under = under_; }
    Site(const Site &) = delete;
    Site &operator=(const Site &) = delete;
   private:
    State &st_;
    SharedStr dyn_;
    int64_t count_;
    RuleId under_;
  };

  // Tells the world's Tracer, if any, of a statement or shape application for its lifetime.
  class Traced {
   public:
    template <class What> Traced(Tracer *t, const State &st, const What &what) : t_(t), st_(st) {
      if (t_) [[unlikely]] t_->enter(st_, what);
    }
    ~Traced() { if (t_) [[unlikely]] t_->leave(st_); }
    Traced(const Traced &) = delete;
    Traced &operator=(const Traced &) = delete;
   private:
    Tracer *t_;
    const State &st_;
  };

  // PATH.N: the name of the Nth rule site under PATH.
  [[nodiscard]] SharedStr sub(const std::string &p, int64_t n) const {
    auto r = p + "." + std::to_string(n);
    if (r.size() >= 4096) die(st_.wat, "rules nest too deep");
    return share_str(std::move(r));
  }

  void seq(const std::vector<NodeId> &v, const Caps &caps, int64_t d, const SharedStr &path, int depth) {
    std::vector<Item> it;
    it.reserve(v.size());
    for (NodeId n : v) it.push_back({n, caps, d, path});
    run(std::move(it), depth);
  }
  // Run items in order: a NAME... statement splices its captured run, a fitting shape takes a window.
  void run(std::vector<Item> it, int depth) {
    for (size_t i = 0; i < it.size();) {
      if (auto s = std::get_if<StmtNode>(&w_.nodes[it[i].n].v); s && s->t->size() == 1)
        if (auto id = as<Id>((*s->t)[0]); id && w_.many(id->sym))
          if (auto c = lookup(it[i].caps, id->sym)) {
            Items items = c->items;   // c dies with the item it came from
            it.erase(it.begin() + static_cast<ptrdiff_t>(i));
            if (items) it.insert(it.begin() + static_cast<ptrdiff_t>(i), items->begin(), items->end());
            continue;
          }
      if (auto win = fit_.window(std::span(it).subspan(i))) {
        apply_shape(*win, depth);
        i += win->used;
      } else {
        const Item cur = it[i];
        exec(cur.n, cur.caps, cur.dollar.value_or(st_.pos), cur.path, depth);
        i++;
      }
    }
  }
  void apply_shape(const Win &w, int depth) {
    const Traced traced(w_.trace, st_, w);
    if (depth > 256) die(st_.wat, "rules nest too deep");
    auto me = sub(*st_.dyn, st_.count++);
    Site site(st_, me, st_.under);
    seq(w_.shapes[w.s].body, w.caps, st_.pos, me, depth + 1);
  }

  // Run the first arm, at or above this site's floor, of the newest rule matching t; skip: for
  // `next`, start below that rule.
  void apply(std::span<const Tok> t, int depth, RuleId skip) {
    const SymId h = as<Id>(t[0])->sym;
    RuleId r = first(h);
    if (skip) {
      while (r && r != skip) r = below(r, h);
      r = r ? below(r, h) : first(h);
    }
    const auto me = sub(*st_.dyn, st_.count);
    const SymId fl = st_.intern("^" + std::to_string(st_.cell) + *me);
    const int64_t f = st_[fl].floor, here = st_.pos;
    int64_t idx = -1, hits = 0;
    for (; r; r = below(r, h)) {
      auto caps = m_.match(w_.rules[r].pat, t, nullptr);
      if (!caps) continue;
      if (!hits++) st_.count++;
      for (const Arm &m : w_.rules[r].arms) {
        if (++idx < f) continue;
        if (!m.guard.empty()) {
          Val v = ev_.eval(m_.inst(m.guard, *caps, here, *me));
          if (v.is_int()) { if (!v.v) continue; }
          else st_.err("guard: unknown value");   // true for now; fatal if it never resolves
        }
        if (idx != st_[fl].floor && idx) { st_[fl].floor = idx; st_.changed = st_.moved = true; }
        if (Tracer *tr = w_.trace) [[unlikely]] tr->rule(r, static_cast<size_t>(&m - w_.rules[r].arms.data()));
        Site site(st_, sub(*me, idx), r);
        seq(m.body, *caps, here, st_.dyn, depth + 1);
        return;
      }
    }
    st_.err(std::string(hits ? "no arm applies" : "no rule") + ": " + w_.S(h).name);
  }

  void emit(int64_t v, int64_t width) {
    for (int64_t i = 0; i < width; i++) st_.out.push_back(static_cast<char>(static_cast<uint64_t>(v) >> (8 * i)));
    st_.pos += width;
  }
  // ghost NAME = E | ?, ghost NAME[E] = E | ?
  void set_ghost(std::span<const Tok> t) {
    const size_t n = t.size();
    size_t i = 2;
    std::optional<int64_t> ix;
    if (n > 2 && is_op(t[2], Op::LBrack)) {
      const size_t j = find_op(t, Op::Eq).value_or(n);
      Val v = ev_.eval(j > 4 ? t.subspan(3, j - 4) : std::span<const Tok>());
      if (!v.is_int()) { st_.err("ghost: unknown index"); return; }
      ix = v.v;
      i = j;
    }
    auto id = n > 1 ? as<Id>(t[1]) : nullptr;
    if (i >= n || !id || !is_op(t[i], Op::Eq)) { st_.err("ghost NAME = E, or ghost NAME[E] = E"); return; }
    const SymId s = id->sym;
    if (!w_.S(s).ghost) { st_.err("ghost: " + w_.S(s).name + " is not a ghost"); return; }
    auto e = t.subspan(i + 1);
    Val v;
    if (!(e.size() == 1 && is_op(e[0], Op::Quest))) {
      v = ev_.eval(e);
      if (!v.known()) st_.err("ghost: unknown value");
      if (v.is_int() && e.size() == 1)
        if (auto x = as<Id>(e[0])) v.cls = st_.name(x->sym).cls;
    }
    if (ix) {
      GhostCell &g = st_.gcell(s, *ix);
      g.v = v;
      g.round = st_.round;
    } else {
      SymState &y = st_[s];
      y.gval = v;
      y.ground = st_.round;
      y.gflow = st_.flow;
    }
  }

  void exec(NodeId ni, const Caps &caps, int64_t d, const SharedStr &path, int depth) {
    if (depth > 256) die(st_.wat, "rules nest too deep");
    const Node &n = w_.nodes[ni];
    if (auto in = std::get_if<IfNode>(&n.v)) {
      Val v = ev_.eval(m_.inst(*in->t, caps, d, *path));
      if (!v.is_int()) { st_.err("if: condition is unknown"); v = {}; }
      seq(v.v ? in->then : in->else_, caps, d, path, depth);
      return;
    }
    auto sn = std::get_if<StmtNode>(&n.v);
    if (!sn) die(n.w, "rule inside a block");
    const Toks tv = m_.inst(*sn->t, caps, d, *path);
    const std::span<const Tok> t = tv;
    const Traced traced(w_.trace, st_, t);
    auto hid = t.empty() ? nullptr : as<Id>(t[0]);
    if (!hid) { st_.err("statement begins with a word"); return; }
    const SymId h = hid->sym;
    const auto r = t.subspan(1);
    if (t.size() == 2 && is_op(t[1], Op::Colon)) {   // LABEL:
      st_.decree(h, st_.pos, 1, {});
      st_.flow++;
      if (path->empty() && !hid->local) st_.scope = h;
    } else if (h == k_.let) {
      SymId cls;
      size_t i = 2;
      if (t.size() > 3 && is_op(t[2], Op::Colon)) { if (auto c = as<Id>(t[3])) cls = c->sym; i = 4; }
      auto nm = as<Id>(t[1]);
      if (i >= t.size() || !is_op(t[i], Op::Eq) || !nm) { st_.err("let NAME [: CLASS] = EXPR"); return; }
      Val a = ev_.eval(t.subspan(i + 1));
      if (a.is_bytes()) st_.err("a name holds a number");
      else if (!a.known()) st_.err("let: unknown value");
      else st_.decree(nm->sym, a.v, a.addr, cls);
    } else if (h == k_.emit) {
      auto [e, i] = item(r, 0);
      Val x = ev_.eval(e);
      if (!x.is_int() || (x.v != 1 && x.v != 2 && x.v != 4 && x.v != 8)) { st_.err("emit: width is 1, 2, 4 or 8"); return; }
      while (i <= r.size()) {
        auto [e2, j] = item(r, i);
        i = j;
        Val a = ev_.eval(e2);
        if (a.is_bytes()) for (unsigned char c : *a.b) emit(c, x.v);
        else {
          if (!a.known()) { st_.err("emit: unknown value"); a.v = 0; }
          else if (x.v < 8 && (a.v < -(int64_t{1} << (8 * x.v - 1)) || a.v >= int64_t{1} << (8 * x.v)))
            st_.err("emit: " + std::to_string(a.v) + " does not fit " + std::to_string(x.v) + " bytes");
          emit(a.v, x.v);
        }
      }
    } else if (h == k_.fill) {
      auto [e, i] = item(r, 0);
      Val v = ev_.eval(e);
      int64_t cnt = v.v;
      if (!v.is_int() || cnt < 0 || cnt > 1 << 26) { st_.err("fill: bad count"); cnt = 0; }
      int64_t x = 0;
      if (i <= r.size()) {
        Val b = ev_.eval(item(r, i).first);
        if (!b.is_int()) st_.err("fill: unknown byte");
        else x = b.v;
      }
      st_.pos += cnt;
      st_.out.append(static_cast<size_t>(cnt), static_cast<char>(x));
    } else if (h == k_.org) {
      Val v = ev_.eval(r);
      if (v.is_int()) { st_.org = v.v; st_.has_org = true; }
      else st_.err("org: unknown");
    } else if (h == k_.assert_) {
      auto [e, i] = item(r, 0);
      Val v = ev_.eval(e);
      if (!v.is_int()) st_.err("assert: unknown");
      else if (!v.v) {  // a why that is one string token after the comma joins the message
        const Str *why = i + 1 == r.size() ? std::get_if<Str>(&r[i].v) : nullptr;
        st_.err(why ? "assert failed: " + std::string(*why->s) : std::string("assert failed"));
      }
    } else if (h == k_.ghost) set_ghost(t);
    else if (h == k_.next && t.size() > 1 && st_.under && is<Id>(t[1])) apply(r, depth, st_.under);
    else apply(t, depth, {});
  }
};

}  // namespace fiat
