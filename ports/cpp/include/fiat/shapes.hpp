// fiat/shapes.hpp – shapes (SPEC 5): fitting a multi-statement pattern to a window of items.
// fiat0: window, fit, allowed, mentions, agree.
//
// Layer: L2. Overlay shapes are tried first, then program shapes, newest first; the first that
// fits wins. Lines bind captures that later lines must agree with (`$` excepted); a gap
// NAME... LO, HI takes LO..HI plain statements, shortest first; a block NAME... runs to the
// next line's match, nesting on the first line's pattern; `!` exclusions and the guard decide last.
// Speed deviations from fiat0 (docs/PORTS.md, neither changes a result):
// - lines are cached per window: nothing runs while a window fits, so an item's instantiated
//   line cannot change during it;
// - first-word skip: a shape whose first line starts with another literal word cannot fit.
#pragma once
#include <fiat/eval.hpp>
#include <fiat/match.hpp>

namespace fiat {

// A fitted shape: its captures and how many items it covers.
struct Win { ShapeId s; Caps caps; size_t used; };

class Fitter {
 public:
  Fitter(State &st, Matcher &m, Evaluator &ev) : st_(st), w_(st.world()), m_(m), ev_(ev) {}

  // The first shape that fits a prefix of it, if any.
  [[nodiscard]] std::optional<Win> window(std::span<const Item> it) {
    ShapeId s = w_.overshapes ? w_.overshapes : st_.shapes_head;
    if (!s || it.empty()) return std::nullopt;
    ++gen_;   // a fresh window: every cached line is stale
    const Toks *t0 = line_at(it, 0);
    if (!t0 || t0->empty()) return std::nullopt;
    for (; s; s = w_.shapes[s].older) {
      const SLine &l0 = w_.shapes[s].l[0];   // a shape whose first word is not there cannot fit
      if (!l0.many && !l0.pat.empty() && l0.pat[0].lit && !same_t(std::span(*t0).first(1), std::span(&l0.pat[0].t, 1))) continue;
      if (auto w = fit(s, 0, it, 0, nullptr)) return w;
    }
    return std::nullopt;
  }

  // An item's statement, instantiated; nullopt if it is not a statement.
  [[nodiscard]] std::optional<Toks> line(const Item &i) {
    auto s = std::get_if<StmtNode>(&w_.nodes[i.n].v);
    if (!s) return std::nullopt;
    return m_.inst(*s->t, i.caps, i.dollar, *i.path);
  }

 private:
  struct Slot { uint64_t gen = 0; std::unique_ptr<const Toks> t; };
  State &st_;
  World &w_;
  Matcher &m_;
  Evaluator &ev_;
  std::vector<Slot> cache_;   // instantiated lines of the window's items, by index
  uint64_t gen_ = 0;

  const Toks *line_at(std::span<const Item> it, size_t i) {
    if (i >= cache_.size()) cache_.resize(i + 1);
    if (Slot &c = cache_[i]; c.gen != gen_) {
      auto t = line(it[i]);
      c.gen = gen_;
      c.t = t ? std::make_unique<const Toks>(std::move(*t)) : nullptr;
    }
    return cache_[i].t.get();
  }
  std::optional<Caps> hit(const SLine &l, const Toks *t) {
    if (!t || t->empty()) return std::nullopt;
    return m_.match(l.pat, *t, nullptr);
  }
  // Every capture in m that caps already binds is bound to the same tokens there.
  [[nodiscard]] static bool agree(const Caps &caps, const Caps &m, std::optional<Op> exclude) {
    for (const Cap *c = m.get(); c; c = c->next.get())
      if (auto h = lookup(caps, c->name); h && (h->items || !same_t(*h->t, *c->t, exclude))) return false;
    return true;
  }
  // t contains w, also inside groups; a one-word w also matches another name for the same register.
  bool mentions(std::span<const Tok> t, std::span<const Tok> w) {
    for (size_t i = 0; i < t.size(); i++) {
      if (auto g = as<Grp>(t[i]); g && mentions(*g->g, w)) return true;
      if (i + w.size() <= t.size() && same_t(t.subspan(i, w.size()), w)) return true;
      if (w.size() == 1)
        if (auto a = as<Id>(t[i]), b = as<Id>(w[0]); a && b) {
          Val x = st_.name(a->sym), y = st_.name(b->sym);
          if (x.is_int() && y.is_int() && x.cls && x.cls == y.cls && x.v == y.v) return true;
        }
    }
    return false;
  }
  // The exclusions on the shape's gaps and its guard allow these captures.
  bool allowed(const Shape &s, const Caps &caps) {
    for (const SLine &l : s.l) {
      if (l.nots.empty()) continue;
      auto r = lookup(caps, l.many);
      if (!r) continue;
      for (const Item &it : *r->items) {
        auto t = line(it);
        std::span<const Tok> ts = t ? std::span<const Tok>(*t) : std::span<const Tok>();
        for (const Not &q : l.nots) {
          if (q.has) {
            if (auto c = lookup(caps, q.has); c && !c->items && mentions(ts, *c->t)) return false;
          } else if (!ts.empty()) {
            if (auto m = m_.match(q.pat, ts, nullptr); m && agree(caps, *m, std::nullopt)) return false;
          }
        }
      }
    }
    if (s.guard.empty()) return true;
    Val v = ev_.eval(m_.inst(s.guard, caps, st_.pos, ""));   // a fact: unknown counts as false
    return v.is_int() && v.v;
  }
  // Fit lines k.. of shape si to items i.., with caps bound so far.
  std::optional<Win> fit(ShapeId si, size_t k, std::span<const Item> it, size_t i, Caps caps) {
    const Shape &s = w_.shapes[si];
    if (k == s.l.size()) return allowed(s, caps) ? std::optional(Win{si, caps, i}) : std::nullopt;
    const SLine &l = s.l[k];
    const size_t n = it.size();
    if (l.is_stmt()) {
      if (i >= n) return std::nullopt;
      auto m = hit(l, line_at(it, i));
      if (!m || !agree(caps, *m, Op::Dollar)) return std::nullopt;
      for (const Cap *x = m->get(); x; x = x->next.get())
        if (!lookup(caps, x->name)) caps = bind_cap(caps, x->name, x->t);
      return fit(si, k + 1, it, i + 1, std::move(caps));
    }
    auto held = [&](size_t j) {
      return bind_cap(caps, l.many, nullptr, std::make_shared<const std::vector<Item>>(it.begin() + static_cast<ptrdiff_t>(i), it.begin() + static_cast<ptrdiff_t>(j)));
    };
    if (l.is_gap()) {   // LO to HI plain statements, shortest first
      for (size_t j = i; j < n && static_cast<int64_t>(j) <= static_cast<int64_t>(i) + l.hi; j++) {
        if (j > i && !std::holds_alternative<StmtNode>(w_.nodes[it[j - 1].n].v)) return std::nullopt;
        if (static_cast<int64_t>(j - i) >= l.lo)
          if (auto r = fit(si, k + 1, it, j, held(j))) return r;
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
};

}  // namespace fiat
