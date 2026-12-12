// fiat/ruledb.hpp – the rule database (docs/RULEDB.md): a library's model plus the encoding forms
// learned from its rules. Header-only; mirrors ports/python/fiat/ruledb.py.
//
// Layer: port L3, over the engine (L2, fiat/settle.hpp), the model dump and rule identity (L1,
// fiat/dump.hpp) and the query trace (fiat/query.hpp). Every port writes the same text for the
// same library; tests/ruledb_check.py compares them and checks the forms against the engine.
//
// A form is one way a rule encodes: the rules and arms that ran (its path), the bytes of a base
// statement, and per operand the bits it moves when one bit of the operand flips (columns).
// Encoding a statement that takes the same path is then base bytes XOR the columns of the operand
// bits that differ from the base. Nothing is trusted: every register a form claims, every negative
// range and one statement with every operand set are assembled and compared.
//
// A probe is one build: the library's text with `org AT` and a statement appended as new last
// lines. Probes share nothing, so the caller may run them in parallel (Map, below); the forms and
// their numbers depend only on what each probe builds, never on scheduling.
// Invariants: no hash order or addresses reach the output; registers are sorted by value, then
// name (bytewise); operands are learned in pattern order, bits from 0 up. Number operands are
// carried as uint64 (Fiat values mod 2^64, as the reference's num() prints them); register values
// keep their sign, which matters where the reference compares or counts bits of signed values.
#pragma once
#include <algorithm>
#include <bit>
#include <deque>
#include <map>
#include <optional>
#include <fiat/query.hpp>

namespace fiat {

inline constexpr std::string_view RULEDB_VERSION = "fiat-ruledb 2";

// Runs body(i) for every i in [0, n), in any order and on any threads; must return when all ran.
using Map = std::function<void(size_t n, const std::function<void(size_t)> &body)>;
inline void map_in_order(size_t n, const std::function<void(size_t)> &body) { for (size_t i = 0; i < n; i++) body(i); }

namespace ruledb_detail {

inline constexpr uint64_t AT = 0x10000, AT2 = 0x11000;   // where probes sit; the second tells pc-relative forms
inline constexpr uint64_t AT3 = 0x12344;                 // relative forms are checked again here: not page aligned
inline constexpr uint64_t SEEDS[] = {0, 1, 2, 4, 8};     // number operands at base: the first the library accepts
inline constexpr size_t MAX_FORMS = 32;                  // forms learned per rule
inline constexpr unsigned BITS = 8;                      // bits of a number operand probed per step

// A 64-bit value as a Fiat number: hex, negative with a minus (2^63 stays positive).
[[nodiscard]] inline std::string num(uint64_t v) {
  char b[24];
  if ((v >> 63) && v != uint64_t{1} << 63) std::snprintf(b, sizeof b, "-0x%llx", static_cast<unsigned long long>(0 - v));
  else std::snprintf(b, sizeof b, "0x%llx", static_cast<unsigned long long>(v));
  return b;
}
[[nodiscard]] inline std::string hexb(const std::string &s) {
  static constexpr std::string_view hex = "0123456789abcdef";
  if (s.empty()) return "-";
  std::string o;
  for (char c : s) { const auto b = static_cast<unsigned char>(c); o += hex[b >> 4]; o += hex[b & 15]; }
  return o;
}
// Bytewise XOR, as long as the shorter.
[[nodiscard]] inline std::string xr(const std::string &a, const std::string &b) {
  std::string o(std::min(a.size(), b.size()), '\0');
  for (size_t i = 0; i < o.size(); i++) o[i] = static_cast<char>(a[i] ^ b[i]);
  return o;
}

// One frame of a probe's path. rule: an index into Lib::rules, SHAPE, or OTHER (a rule the library
// run does not hold live); id: the shape's or other rule's identity.
struct Step { int64_t rule; std::string id; size_t arm; };
inline constexpr int64_t SHAPE = -1, OTHER = -2;
// What a probe built: the statement's bytes, its path and the path's text (sig).
struct Got {
  std::string bytes;
  std::vector<Step> path;
  std::string sig;
  [[nodiscard]] bool rooted_at(size_t r) const { return !path.empty() && path[0].rule == static_cast<int64_t>(r); }
};
using Res = std::optional<Got>;
struct Probe { std::string text; uint64_t at; };

// The library, its register classes, its live rules and a probe runner.
class Lib {
 public:
  using Read = std::function<std::optional<std::string>(const std::string &)>;
  std::string path;
  Program pr;
  std::map<std::string, std::vector<std::pair<int64_t, std::string>>> classes;   // bytewise name order
  std::vector<RuleId> rules;     // live rules, model order
  std::vector<std::string> rid;  // their identities

  Lib(std::string p, Read read) : path(std::move(p)), base_(std::move(read)) {
    auto t = base_(path);
    if (!t) die({}, "cannot read " + path);
    if (!t->empty() && t->back() != '\n') *t += '\n';
    text_ = std::move(*t);
    first_ = static_cast<int64_t>(std::ranges::count(text_, '\n')) + 1;
    pr = parse_program(path, {}, {}, base_);
    World &w = *pr.w;
    Engine eng(w);
    eng.settle(pr.top, pr.lastover);
    if (!eng.state().errs.empty()) throw Diagnostics{std::move(eng.state().errs)};
    State &st = eng.state();
    for (SymId s : w.syms.ids()) {
      const Val &v = st[s].val;
      if (v.is_int() && v.cls && v.addr == 0) classes[w.S(v.cls).name].emplace_back(v.v, w.S(s).name);
    }
    for (auto &[_, c] : classes) std::ranges::sort(c);   // value, then name bytewise
    std::vector<bool> live(w.rules.size());
    for (SymId h : w.syms.ids())
      for (RuleId r = eng.first(h); r; r = eng.below(r, h)) live[r.index()] = true;
    const ModelWriter m(w);
    for (NodeId n : query_detail::walk(pr))
      if (auto rn = std::get_if<RuleNode>(&w.nodes[n].v); rn && live[rn->r.index()]) {
        at_[{*w.rules[rn->r].w.file, w.rules[rn->r].w.line}] = rules.size();   // probes parse afresh: matched by place
        rules.push_back(rn->r);
        rid.push_back(m.rule_id(w.rules[rn->r]));
      }
  }
  [[nodiscard]] const World &world() const { return *pr.w; }
  [[nodiscard]] const Rule &rule(size_t r) const { return pr.w->rules[rules[r]]; }

  // Each probe assembled alone after the library: its bytes and path, or nullopt where it fails.
  [[nodiscard]] std::vector<Res> run(const std::vector<Probe> &probes, const Map &map) const {
    std::vector<Res> out(probes.size());
    map(probes.size(), [&](size_t i) { out[i] = one(probes[i]); });
    return out;
  }

  [[nodiscard]] Res one(const Probe &p) const {
    const std::string text = text_ + "org " + num(p.at) + "\n" + p.text + "\n";
    try {
      Program q = parse_program(path, {}, {}, [&](const std::string &f) -> std::optional<std::string> { return f == path ? std::optional(text) : base_(f); });
      Trace tr(*q.w);
      Engine eng(*q.w);
      const std::string image = query_detail::settle(eng, q);
      for (size_t r : tr.roots) {
        const Trace::Frame &f = tr.frames[r];
        if (f.where.file && *f.where.file == path && f.where.line == first_ + 1) {
          Got g{image.substr(f.out0, f.out1 - f.out0), {}, {}};
          const ModelWriter m(*q.w);
          path_of(*q.w, m, tr, r, g.path);
          for (const Step &s : g.path) {
            if (!g.sig.empty()) g.sig += " / ";
            g.sig += s.rule == SHAPE ? "shape " + s.id : (s.rule == OTHER ? s.id : rid[static_cast<size_t>(s.rule)]) + " " + std::to_string(s.arm);
          }
          return g;
        }
      }
    } catch (const Diagnostics &) {
    } catch (const Die &) {
    }
    return std::nullopt;
  }

 private:
  Read base_;
  std::string text_;
  int64_t first_ = 0;   // the line of the probe's `org`; its statement is the next
  std::map<std::pair<std::string, int64_t>, size_t> at_;

  // The frames of one probe in preorder.
  void path_of(const World &w, const ModelWriter &m, const Trace &tr, size_t i, std::vector<Step> &out) const {
    const Trace::Frame &f = tr.frames[i];
    if (f.shape) out.push_back({SHAPE, m.shape_id(w.shapes[f.shape]), 0});
    else if (f.rule) {
      const Rule &r = w.rules[f.rule];
      auto it = r.w.file ? at_.find({*r.w.file, r.w.line}) : at_.end();
      if (it != at_.end()) out.push_back({static_cast<int64_t>(it->second), {}, f.arm});
      else out.push_back({OTHER, m.rule_id(r), f.arm});
    }
    for (size_t k : f.kids) path_of(w, m, tr, k, out);
  }
};

// One operand of a rule's pattern: a register of class cls, or a number (cls empty).
struct Operand { std::string name; size_t pos; std::optional<std::string> cls; };

struct Form {
  size_t rule = 0, k = 0;
  std::string sig;
  std::vector<uint64_t> base;
  std::string bytes;
  const std::vector<Operand> *ops = nullptr;
  bool pc = false, linear = true;
  size_t rel = SIZE_MAX;                  // the relative operand, SIZE_MAX none
  uint64_t bias = 0, off = 0;             // its bias K and base offset: base - (AT + K)
  // Operand j's base in the space it is learned in: the offset for the relative operand.
  [[nodiscard]] uint64_t b0(size_t j) const { return j == rel ? off : base[j]; }
  // The value operand j takes for x in its learned space, in a statement at at.
  [[nodiscard]] uint64_t at_val(size_t j, uint64_t x, uint64_t at = AT) const { return j == rel ? at + bias + x : x; }
  std::vector<std::map<unsigned, std::string>> cols;
  std::vector<std::vector<std::string>> regs;
  std::vector<std::optional<uint64_t>> neg;
  std::vector<std::optional<std::string>> sign;
};

struct Seed { size_t n; uint64_t seq; size_t rule; const std::vector<Operand> *ops; std::vector<uint64_t> vals; Got got; };

class Learner;

// A form's probes, step by step (Learner::steps in the reference): ask() gives the current step's
// probes, feed() takes their answers. Step 1: the base at AT2, the moved bases (each number operand
// plus AT2 - AT, at AT2) and every other register of each register operand; each step then flips the
// next window of BITS bits of each number operand and sets it to -(1 << b) for the next window of b.
// Last, one statement with every operand set. A pc form with a moved base that kept the bytes learns
// again with that operand relative: its base offset probed (Rebase), then windows and the check
// (also at AT3), and again with the next bias (next_bias) while the check fails.
class Stepper {
 public:
  Stepper(Learner &l, Form &f, size_t n);
  [[nodiscard]] bool done() const { return phase_ == Done; }
  [[nodiscard]] std::vector<Probe> ask() const;
  void feed(const std::vector<Res> &res, std::vector<Seed> &seeds);

 private:
  enum Phase { Windows, Rebase, Full, Done };
  struct Plan { char kind; size_t j; uint64_t v; std::vector<uint64_t> vals; uint64_t at; };   // kind: p s r b n o f
  Learner &l_;
  Form &f_;
  size_t n_;
  uint64_t seq_ = 0;
  Phase phase_ = Windows;
  bool first_ = true;
  std::vector<Plan> plan_;
  std::map<size_t, unsigned> bit_lo_, neg_lo_;
  std::map<size_t, bool> seen_;
  struct Hit { char kind; size_t j; uint64_t v; std::string bytes; };
  std::vector<Hit> hits_;
  std::string want_;
  size_t moved_ = SIZE_MAX;                   // the first operand whose moved base kept the bytes and path
  std::vector<uint64_t> obase_;               // the base and bytes as found
  std::string obytes_;
  void windows();
  void start();
  void relearn(uint64_t k);
  void fit();
};

class Learner {
 public:
  explicit Learner(const Lib &l, Map map) : lib(l), map_(std::move(map)) {}
  const Lib &lib;

  // The operands of rule r, or nullopt when it cannot be learned (a gap, or a class without registers).
  [[nodiscard]] std::optional<std::vector<Operand>> ops(const Rule &r) const {
    const World &w = lib.world();
    std::vector<Operand> o;
    for (size_t i = 0; i < r.pat.size(); i++) {
      const Pat &p = r.pat[i];
      if (p.lit) continue;
      if (w.many(p.cap)) return std::nullopt;
      std::optional<std::string> c;
      if (p.cls) c = w.S(p.cls).name;
      if (c && !lib.classes.contains(*c)) return std::nullopt;
      o.push_back({w.S(p.cap).name, i, c});
    }
    return o;
  }
  // The statement rule r matches with operand values vals: registers by name, numbers as numbers.
  [[nodiscard]] std::string text(size_t r, const std::vector<Operand> &ops, const std::vector<uint64_t> &vals) const {
    const World &w = lib.world();
    const ModelWriter m(w);
    const Rule &x = lib.rule(r);
    std::string out;
    size_t k = 0;
    for (size_t i = 0; i < x.pat.size(); i++) {
      if (i) out += ' ';
      if (k < ops.size() && ops[k].pos == i) {
        out += ops[k].cls ? reg(*ops[k].cls, vals[k]) : num(vals[k]);
        k++;
      } else if (auto id = as<Id>(x.pat[i].t)) out += w.S(id->sym).name;
      else out += m.tok(x.pat[i].t);
    }
    return out;
  }
  [[nodiscard]] const std::string &reg(const std::string &cls, uint64_t v) const {
    for (const auto &[x, n] : lib.classes.at(cls))
      if (static_cast<uint64_t>(x) == v) return n;
    throw Die{"rule-db: no register " + num(v) + " in " + cls};
  }
  [[nodiscard]] size_t order(const std::string &cls, const std::string &n) const {
    const auto &c = lib.classes.at(cls);
    return static_cast<size_t>(std::ranges::find_if(c, [&](const auto &e) { return e.second == n; }) - c.begin());
  }
  [[nodiscard]] std::vector<Res> run(const std::vector<Probe> &p) const { return lib.run(p, map_); }

  // Every learned form, ordered by rule (model order) and number.
  std::vector<const Form *> learn() {
    struct Todo { size_t r; const std::vector<Operand> *ops; std::vector<std::vector<uint64_t>> seeds; };
    std::vector<Todo> todo;
    std::vector<Probe> probes;
    for (size_t r = 0; r < lib.rules.size(); r++) {
      auto o = ops(lib.rule(r));
      if (!o) continue;
      const std::vector<Operand> &os = ops_.emplace_back(std::move(*o));
      Todo t{r, &os, {}};
      for (uint64_t s : SEEDS) {
        auto &v = t.seeds.emplace_back();
        for (const Operand &op : os) v.push_back(op.cls ? static_cast<uint64_t>(lib.classes.at(*op.cls)[0].first) : s);
        probes.push_back({text(r, os, v), AT});
      }
      todo.push_back(std::move(t));
    }
    const std::vector<Res> res = run(probes);
    std::vector<Form *> gen;
    size_t i = 0;
    for (const Todo &t : todo) {
      for (size_t k = 0; k < t.seeds.size(); k++)
        if (const Res &got = res[i + k]; got && got->rooted_at(t.r)) { add(t.r, t.ops, t.seeds[k], *got, gen); break; }
      i += t.seeds.size();
    }
    while (!gen.empty()) {
      std::vector<Seed> seeds;
      std::deque<Stepper> steps;
      for (size_t n = 0; n < gen.size(); n++) steps.emplace_back(*this, *gen[n], n);
      for (;;) {
        std::vector<Probe> all;
        std::vector<size_t> cut;
        for (const Stepper &s : steps) {
          if (s.done()) continue;
          for (Probe &p : s.ask()) all.push_back(std::move(p));
          cut.push_back(all.size());
        }
        if (cut.empty()) break;
        const std::vector<Res> got = run(all);
        size_t k = 0, c = 0;
        for (Stepper &s : steps) {
          if (s.done()) continue;
          s.feed(std::vector<Res>(got.begin() + static_cast<ptrdiff_t>(k), got.begin() + static_cast<ptrdiff_t>(cut[c])), seeds);
          k = cut[c++];
        }
      }
      std::ranges::sort(seeds, [](const Seed &a, const Seed &b) { return std::pair(a.n, a.seq) < std::pair(b.n, b.seq); });
      gen.clear();
      for (const Seed &s : seeds) add(s.rule, s.ops, s.vals, s.got, gen);
    }
    std::vector<const Form *> out;
    for (const Form &f : forms_) out.push_back(&f);
    std::ranges::sort(out, [](const Form *a, const Form *b) { return std::pair(a->rule, a->k) < std::pair(b->rule, b->k); });
    return out;
  }

  // Base bytes with the columns of the set bits of d; nullopt when a bit has no column.
  [[nodiscard]] static std::optional<std::string> pred(const Form &f, const std::map<unsigned, std::string> &cols, uint64_t d) {
    std::string out = f.bytes;
    for (unsigned i = 0; d; d >>= 1, i++)
      if (d & 1) {
        auto c = cols.find(i);
        if (c == cols.end()) return std::nullopt;
        out = xr(out, c->second);
      }
    return out;
  }
  [[nodiscard]] static uint64_t mask(const std::map<unsigned, std::string> &cols) {
    uint64_t m = 0;
    for (const auto &[i, _] : cols) m |= uint64_t{1} << i;
    return m;
  }

 private:
  Map map_;
  std::deque<Form> forms_;
  std::deque<std::vector<Operand>> ops_;
  std::map<size_t, std::map<std::string, size_t>> known_;   // per rule: forms by path

  void add(size_t r, const std::vector<Operand> *ops, const std::vector<uint64_t> &v, const Got &got, std::vector<Form *> &gen) {
    auto &forms = known_[r];
    if (forms.contains(got.sig) || forms.size() >= MAX_FORMS) return;
    Form &f = forms_.emplace_back();
    f.rule = r;
    f.k = forms.size();
    f.sig = got.sig;
    f.base = v;
    f.bytes = got.bytes;
    f.ops = ops;
    forms[got.sig] = f.k;
    gen.push_back(&f);
  }
};

inline Stepper::Stepper(Learner &l, Form &f, size_t n) : l_(l), f_(f), n_(n), obase_(f.base), obytes_(f.bytes) {
  const std::vector<Operand> &ops = *f.ops;
  plan_.push_back({'p', SIZE_MAX, 0, f.base, AT2});
  for (size_t j = 0; j < ops.size(); j++)
    if (!ops[j].cls) {
      auto x = f.base;
      x[j] += AT2 - AT;
      plan_.push_back({'s', j, 0, std::move(x), AT2});
    }
  start();
}

// Learning from scratch: no hits, every window at bit 0, the other registers and the first windows.
inline void Stepper::start() {
  const std::vector<Operand> &ops = *f_.ops;
  hits_.clear();
  bit_lo_.clear(); neg_lo_.clear(); seen_.clear();
  for (size_t j = 0; j < ops.size(); j++)
    if (!ops[j].cls) { bit_lo_[j] = 0; neg_lo_[j] = 0; seen_[j] = false; }
  for (size_t j = 0; j < ops.size(); j++)
    if (ops[j].cls)
      for (const auto &[v, _] : l_.lib.classes.at(*ops[j].cls))
        if (static_cast<uint64_t>(v) != f_.base[j]) {
          auto x = f_.base;
          x[j] = static_cast<uint64_t>(v);
          plan_.push_back({'r', j, x[j], std::move(x), AT});
        }
  windows();
  phase_ = Windows;
}

// The bias to try after k for a form of nb bytes, or none (biases() in the reference): 0, nb, then
// 1 .. nb-1 by their lowest set bit, highest first (4, 2, 6, 1, 3, 5, 7 for 8 bytes).
inline std::optional<uint64_t> next_bias(uint64_t k, uint64_t nb) {
  if (k == 0) return nb ? std::optional<uint64_t>{nb} : std::nullopt;
  bool after = k == nb;
  uint64_t low = 1;
  while (low * 2 < nb) low *= 2;
  for (; low; low >>= 1)
    for (uint64_t c = low; c < nb; c += 2 * low) {   // the values whose lowest set bit is low
      if (after) return c;
      if (c == k) after = true;
    }
  return std::nullopt;
}

// The first moved operand made relative with bias k, from the base as found: probe its base offset 0.
inline void Stepper::relearn(uint64_t k) {
  Form &f = f_;
  f.base = obase_;
  f.bytes = obytes_;
  f.rel = moved_;
  f.bias = k;
  f.cols.clear(); f.regs.clear(); f.neg.clear(); f.sign.clear();
  auto x = f.base;
  x[f.rel] = AT + k;
  plan_.push_back({'o', f.rel, 0, std::move(x), AT});
  phase_ = Rebase;
}

inline void Stepper::windows() {
  for (auto [j, lo] : bit_lo_)
    for (unsigned b = lo; b < std::min(lo + BITS, 64u); b++) {
      auto x = f_.base;
      x[j] = f_.at_val(j, f_.b0(j) ^ uint64_t{1} << b);
      plan_.push_back({'b', j, b, std::move(x), AT});
    }
  for (auto [j, lo] : neg_lo_)
    for (unsigned b = lo; b < std::min(lo + BITS, 64u); b++) {
      auto x = f_.base;
      x[j] = f_.at_val(j, 0 - (uint64_t{1} << b));
      plan_.push_back({'n', j, b, std::move(x), AT});
    }
}

inline std::vector<Probe> Stepper::ask() const {
  std::vector<Probe> out;
  for (const Plan &p : plan_) out.push_back({l_.text(f_.rule, *f_.ops, p.vals), p.at});
  return out;
}

inline void Stepper::feed(const std::vector<Res> &res, std::vector<Seed> &seeds) {
  Form &f = f_;
  if (phase_ == Full) {
    f.linear = std::ranges::all_of(res, [&](const Res &got) { return got && got->bytes == want_ && got->sig == f.sig; });
    std::string seen(f.bytes.size(), 0);
    for (const auto &cols : f.cols)
      for (const auto &[bit, column] : cols)
        for (size_t i = 0; i < column.size(); ++i) {
          if (seen[i] & column[i]) f.linear = false;
          seen[i] |= column[i];
        }
    plan_.clear();
    auto k = f.linear || f.rel == SIZE_MAX ? std::nullopt : next_bias(f.bias, f.bytes.size());
    if (!k) phase_ = Done;
    else relearn(*k);
    return;
  }
  if (phase_ == Rebase) {
    const Res &got = res[0];
    if (got && got->bytes.size() == f.bytes.size() && got->sig == f.sig) {
      f.base[f.rel] = AT + f.bias;
      f.bytes = got->bytes;
    }
    f.off = f.base[f.rel] - AT - f.bias;
    plan_.clear();
    start();
    return;
  }
  std::map<std::pair<char, size_t>, std::vector<std::pair<uint64_t, bool>>> win;
  for (size_t i = 0; i < plan_.size(); i++) {
    const Plan &p = plan_[i];
    const Res &got = res[i];
    const uint64_t seq = seq_++;
    if (p.kind == 'p') { f.pc = !got || got->bytes != f.bytes || got->sig != f.sig; continue; }
    if (p.kind == 's') {
      if (moved_ == SIZE_MAX && got && got->bytes == f.bytes && got->sig == f.sig) moved_ = p.j;
      continue;
    }
    const bool ok = got && got->rooted_at(f.rule);
    const bool same = ok && got->bytes.size() == f.bytes.size() && got->sig == f.sig;
    if (same) hits_.push_back({p.kind, p.j, p.v, got->bytes});
    else if (ok) seeds.push_back({n_, seq, f.rule, f.ops, p.vals, *got});
    win[{p.kind, p.j}].push_back({p.v, same});
  }
  plan_.clear();
  if (first_ && f.pc) {
    first_ = false;
    if (moved_ == SIZE_MAX) phase_ = Done;
    else relearn(0);
    return;
  }
  first_ = false;
  for (auto it = bit_lo_.begin(); it != bit_lo_.end();) {
    const auto &w = win[{'b', it->first}];
    const bool any = std::ranges::any_of(w, [](const auto &b) { return b.second; });
    if (any) seen_[it->first] = true;
    if ((seen_[it->first] && !any) || it->second + BITS >= 64) it = bit_lo_.erase(it);
    else { it->second += BITS; ++it; }
  }
  for (auto it = neg_lo_.begin(); it != neg_lo_.end();) {
    // a negative window counts from the lowest bit that kept the path (0 while none has)
    uint64_t low = 64;
    for (const Hit &h : hits_)
      if (h.kind == 'b' && h.j == it->first) low = std::min(low, h.v);
    if (low == 64) low = 0;
    const auto &w = win[{'n', it->first}];
    if (!std::ranges::all_of(w, [&](const auto &b) { return b.first < low || b.second; }) || it->second + BITS >= 64) it = neg_lo_.erase(it);
    else { it->second += BITS; ++it; }
  }
  if (!bit_lo_.empty() || !neg_lo_.empty()) { windows(); return; }
  fit();
}

// Fit: columns, registers and negative ranges from the probes that kept the path; then plan the check.
inline void Stepper::fit() {
  Form &f = f_;
  const std::vector<Operand> &ops = *f.ops;
  for (size_t j = 0; j < ops.size(); j++) {
    std::map<unsigned, std::string> cols;
    if (ops[j].cls) {
      const std::string &cls = *ops[j].cls;
      for (const Hit &h : hits_) {
        if (h.j != j) continue;
        const auto d = static_cast<int64_t>(h.v ^ f.base[j]);   // signed, as the reference: a negative d has no single bit
        if (d > 0 && std::has_single_bit(static_cast<uint64_t>(d))) cols.try_emplace(static_cast<unsigned>(std::countr_zero(static_cast<uint64_t>(d))), xr(h.bytes, f.bytes));
      }
      std::vector<std::string> ok{l_.reg(cls, f.base[j])};
      for (const Hit &h : hits_)
        if (h.j == j && Learner::pred(f, cols, h.v ^ f.base[j]) == h.bytes) ok.push_back(l_.reg(cls, h.v));
      std::ranges::sort(ok, [&](const std::string &a, const std::string &b) { return l_.order(cls, a) < l_.order(cls, b); });
      ok.erase(std::unique(ok.begin(), ok.end()), ok.end());
      f.cols.push_back(std::move(cols));
      f.regs.push_back(std::move(ok));
      f.neg.emplace_back();
      f.sign.emplace_back();
      continue;
    }
    std::map<unsigned, std::string> negs;
    for (const Hit &h : hits_) {
      if (h.j != j) continue;
      if (h.kind == 'b') cols[static_cast<unsigned>(h.v)] = xr(h.bytes, f.bytes);
      else if (h.kind == 'n') negs[static_cast<unsigned>(h.v)] = h.bytes;
    }
    const uint64_t m = Learner::mask(cols), bj = f.b0(j);
    // gaps: the bits below the highest learned bit not learned; lo: the lowest learned bit (0 with none)
    const uint64_t g = cols.empty() ? 0 : ((uint64_t{1} << cols.rbegin()->first) - 1) & ~m;
    const unsigned lo = cols.empty() ? 0 : cols.begin()->first;
    std::optional<uint64_t> low;
    std::string sign;
    const auto p = Learner::pred(f, cols, ((0 - (uint64_t{1} << lo)) ^ bj) & m);
    if (negs.contains(lo) && p) {
      sign = xr(*p, negs[lo]);
      for (unsigned b = lo; b < 64; b++) {
        const uint64_t nv = 0 - (uint64_t{1} << b);
        if (!negs.contains(b) || ((nv ^ bj) & g)) break;
        const auto q = Learner::pred(f, cols, (nv ^ bj) & m);
        if (!q || xr(*q, sign) != negs[b]) break;
        low = nv;
      }
    }
    f.cols.push_back(std::move(cols));
    f.regs.emplace_back();
    f.neg.push_back(low);
    f.sign.push_back(low ? std::optional(sign) : std::nullopt);
  }

  // The check: every operand set as far as the form allows, and the bytes the form predicts for it:
  // registers the one with the most bits differing from the base (the lowest such), numbers every learned bit.
  std::vector<uint64_t> full = f.base;
  want_ = f.bytes;
  for (size_t j = 0; j < ops.size(); j++) {
    uint64_t x;
    if (ops[j].cls) {
      const auto &c = l_.lib.classes.at(*ops[j].cls);
      // The reference counts the bits of |y ^ base| (Python's bin() of a signed value), ties to the lowest y.
      auto bits = [&](int64_t y) {
        const auto d = y ^ static_cast<int64_t>(f.base[j]);
        return std::popcount(d < 0 ? 0 - static_cast<uint64_t>(d) : static_cast<uint64_t>(d));
      };
      bool have = false;
      int64_t best = 0;
      for (const std::string &n : f.regs[j]) {
        const int64_t y = c[l_.order(*ops[j].cls, n)].first;
        if (!have || bits(y) > bits(best) || (bits(y) == bits(best) && y < best)) { best = y; have = true; }
      }
      x = static_cast<uint64_t>(best);
    } else {
      x = f.b0(j) ^ Learner::mask(f.cols[j]);
    }
    const auto p = Learner::pred(f, f.cols[j], x ^ f.b0(j));
    if (!p) throw Die{"rule-db: a form predicts nothing for its own check"};
    want_ = xr(want_, xr(*p, f.bytes));
    full[j] = f.at_val(j, x);
  }
  plan_.push_back({'f', SIZE_MAX, 0, full, AT});
  if (f.rel != SIZE_MAX) {
    full[f.rel] = f.at_val(f.rel, f.b0(f.rel) ^ Learner::mask(f.cols[f.rel]), AT3);
    plan_.push_back({'f', SIZE_MAX, 0, std::move(full), AT3});
  } else {
    plan_.push_back({'f', SIZE_MAX, 0, std::move(full), ~AT});
  }
  phase_ = Full;
}

}  // namespace ruledb_detail

// The rule database of the library at path, as text (docs/RULEDB.md). map runs the probes.
// Throws Diagnostics or Die when the library alone does not build.
template <Reader R = decltype(&read_file)>
[[nodiscard]] std::string rule_db(const std::string &path, Map map = map_in_order, R read = &read_file) {
  using namespace ruledb_detail;
  const Lib lib(path, std::move(read));
  Learner learner(lib, std::move(map));
  const std::vector<const Form *> forms = learner.learn();
  std::string out = std::string(RULEDB_VERSION) + "\n" + render(lib.world(), lib.pr.top, lib.pr.over);
  auto line = [&](const std::string &s) { out += s; out += '\n'; };
  for (const auto &[c, regs] : lib.classes) {
    line("class " + c);
    for (const auto &[v, n] : regs) line("  reg " + num(static_cast<uint64_t>(v)) + " " + n);
  }
  line("forms");
  for (const Form *f : forms) {
    line("form " + lib.rid[f->rule] + " " + std::to_string(f->k));
    line("  path " + f->sig);
    line("  bytes " + hexb(f->bytes));
    if (f->pc && f->rel == SIZE_MAX) { line("  pc"); continue; }
    const std::vector<Operand> &ops = *f->ops;
    for (size_t j = 0; j < ops.size(); j++) {
      if (ops[j].cls) {
        line("  op " + ops[j].name + " " + *ops[j].cls + " base " + learner.reg(*ops[j].cls, f->base[j]));
        std::string r = "    regs";
        for (const auto &n : f->regs[j]) r += " " + n;
        line(r);
      } else if (j == f->rel) {
        line("  op " + ops[j].name + " num rel " + std::to_string(f->bias) + " base " + num(f->off));
      } else {
        line("  op " + ops[j].name + " num base " + num(f->base[j]));
      }
      for (const auto &[i, c] : f->cols[j]) line("    col " + std::to_string(i) + " " + hexb(c));
      if (!ops[j].cls && f->neg[j]) line("    neg " + num(*f->neg[j]) + " sign " + hexb(*f->sign[j]));
    }
    line(std::string("  linear ") + (f->linear ? "1" : "0"));
  }
  line("end");
  return out;
}

}  // namespace fiat
