// fiat/smt.hpp – SMT-LIB2 export of a statement's meaning (docs/SIMULATE.md §6).
//
// Layer: port L5, over fiat/meanings.hpp. Header-only; mirrors ports/python/fiat/smt.py term for
// term, so the text is byte-identical: the bound IR runs symbolically, inputs are declared
// constants, and every compound term gets a name (`(define-fun t.N () SORT TERM)`, the same sort
// and text always the same name, numbered in the order terms are built). Terms whose operands are
// all constants fold with the interpreter's operations. `if` runs both arms and merges with `ite`.
// Invariant: Python evaluates arguments left to right, C++ does not; every call whose arguments
// build terms is split into statements in Python's order.
//
// Names: in.r.FILE.N, in.s.NAME, in.mem, undef.N, out.pc, out.trap, out.r.FILE.N, out.s.NAME,
// out.mem. Floating point uses the FloatingPoint theory and Z3's fp.to_ieee_bv (QF_ABVFP).
#pragma once
#include <map>
#include <set>
#include <fiat/meanings.hpp>

namespace fiat::meanings::smt {

inline const std::string BV = "(_ BitVec 64)", B8 = "(_ BitVec 8)", MEM = "(Array (_ BitVec 64) (_ BitVec 8))";
inline const char *const RMS[] = {"RNE", "RTZ", "RTN", "RTP", "RNA"};
struct FpFmt { int e, p; };
[[nodiscard]] inline std::optional<FpFmt> fpfmt(u64 w) {
  if (w == 32) return FpFmt{8, 24};
  if (w == 64) return FpFmt{11, 53};
  return std::nullopt;
}

[[nodiscard]] inline std::string bv(u64 v, int w = 64) {
  if (w < 64) v &= (u64{1} << w) - 1;
  std::string s;
  if (w % 4 == 0) {
    static const char *hx = "0123456789abcdef";
    for (int i = w / 4 - 1; i >= 0; i--) s += hx[(v >> (4 * i)) & 15];
    return "#x" + s;
  }
  for (int i = w - 1; i >= 0; i--) s += (v >> i) & 1 ? '1' : '0';
  return "#b" + s;
}

// An operation the interpreter faults on: it exports as a fresh undef.N.
struct Fault {};

// A value: a constant or the name of a (_ BitVec 64) term.
struct V {
  bool term = false;
  u64 k = 0;
  std::string t;
  V() = default;
  V(u64 v) : k(v) {}  // NOLINT
  V(std::string s) : term(true), t(std::move(s)) {}  // NOLINT
  bool operator==(const V &o) const { return term == o.term && (term ? t == o.t : k == o.k); }
  [[nodiscard]] bool is_int() const { return !term; }
};

// The script: declarations and named definitions in order.
struct Out {
  std::vector<std::string> lines;
  std::unordered_map<std::string, std::string> names;
  size_t n = 0, undefs = 0;
  bool fp = false;
  std::string name(const std::string &sort, const std::string &term) {
    std::string key = sort;
    key += '\0';
    key += term;
    auto it = names.find(key);
    if (it != names.end()) return it->second;
    std::string nm = "t." + std::to_string(++n);
    lines.push_back("(define-fun " + nm + " () " + sort + " " + term + ")");
    names.emplace(std::move(key), nm);
    return nm;
  }
  std::string declare(const std::string &nm, const std::string &sort) {
    lines.push_back("(declare-const " + nm + " " + sort + ")");
    return nm;
  }
  V undef() { return V(declare("undef." + std::to_string(++undefs), BV)); }
};

// Registers by (file order, index), scalars by declaration order, temporaries by name.
struct State {
  std::map<std::pair<size_t, u64>, V> R;
  std::map<size_t, V> S;
  std::map<std::string, V> T;
  std::optional<std::string> mem;
  std::optional<V> npc;
  V trap = V(u64{0});
};

class Exporter {
 public:
  Out o;
  std::vector<std::string> traps;

  Exporter(const Lib &lib, u64 here, u64 size) : lib(lib), here(here), size(size) {}

  // ---- terms
  [[nodiscard]] static std::string t(const V &v) { return v.term ? v.t : bv(v.k); }
  V mk(const std::string &term) { return V(o.name(BV, term)); }
  std::string mkb(const std::string &term) { return o.name("Bool", term); }
  V b2v(const std::string &c) {
    if (c == "true") return V(u64{1});
    if (c == "false") return V(u64{0});
    return mk("(ite " + c + " " + bv(1) + " " + bv(0) + ")");
  }
  V ite(const std::string &c, const V &a, const V &b) {
    if (a == b) return a;
    if (c == "true") return a;
    if (c == "false") return b;
    return mk("(ite " + c + " " + t(a) + " " + t(b) + ")");
  }
  std::string nz(const V &v) {
    if (v.is_int()) return v.k ? "true" : "false";
    return mkb("(distinct " + v.t + " " + bv(0) + ")");
  }
  std::string eqb(const V &a, const V &b) {
    if (a.is_int() && b.is_int()) return a.k == b.k ? "true" : "false";
    return mkb("(= " + t(a) + " " + t(b) + ")");
  }
  std::string notb(const std::string &c) {
    if (c == "true") return "false";
    if (c == "false") return "true";
    return mkb("(not " + c + ")");
  }
  std::string andb(std::vector<std::string> cs) {
    std::vector<std::string> k;
    for (auto &c : cs)
      if (c != "true") k.push_back(c);
    for (auto &c : k)
      if (c == "false") return "false";
    if (k.empty()) return "true";
    if (k.size() == 1) return k[0];
    std::string s = "(and";
    for (auto &c : k) s += " " + c;
    return mkb(s + ")");
  }
  std::string orb(std::vector<std::string> cs) {
    std::vector<std::string> k;
    for (auto &c : cs)
      if (c != "false") k.push_back(c);
    for (auto &c : k)
      if (c == "true") return "true";
    if (k.empty()) return "false";
    if (k.size() == 1) return k[0];
    std::string s = "(or";
    for (auto &c : k) s += " " + c;
    return mkb(s + ")");
  }

  std::string input(const std::string &nm, const std::string &sort = BV) {
    auto it = inputs.find(nm);
    if (it != inputs.end()) return it->second;
    inputs[nm] = o.declare(nm, sort);
    return nm;
  }

  V reg(State &st, const std::string &f, u64 i) {
    if (!lib.files.has(f) || i >= lib.files.get(f).count) {
      if (auto it = st.R.find({lib.files.has(f) ? lib.files.order(f) : SIZE_MAX, i}); lib.files.has(f) && it != st.R.end()) return it->second;
      throw MeansError{"cannot compile ? (unknown register or state)"};
    }
    const std::pair<size_t, u64> key{lib.files.order(f), i};
    auto it = st.R.find(key);
    if (it != st.R.end()) return it->second;
    V v(input("in.r." + f + "." + std::to_string(i)));
    st.R[key] = v;
    return v;
  }
  V reg_at(State &st, std::pair<size_t, u64> key) { return reg(st, lib.files.names[key.first], key.second); }

  V scalar(State &st, size_t order) {
    auto it = st.S.find(order);
    if (it != st.S.end()) return it->second;
    V v(input("in.s." + lib.scalars.names[order]));
    st.S[order] = v;
    return v;
  }
  V scalar(State &st, const std::string &n) {
    if (!lib.scalars.has(n)) throw MeansError{"cannot compile ? (unknown register or state)"};
    return scalar(st, lib.scalars.order(n));
  }

  std::string memory(State &st) {
    if (!st.mem) st.mem = input("in.mem", MEM);
    return *st.mem;
  }

  // ---- integer operations
  V binop(const std::string &op, const V &a, const V &b) {
    if (a.is_int() && b.is_int()) {
      auto v = meanings::binop(op, a.k, b.k);
      return v ? V(*v) : o.undef();
    }
    const std::string A = t(a), B = t(b);
    static const std::map<std::string, std::string> ops = {{"+", "bvadd"}, {"-", "bvsub"}, {"*", "bvmul"}, {"&", "bvand"},
                                                           {"|", "bvor"}, {"^", "bvxor"}, {"<<", "bvshl"}, {">>", "bvashr"}};
    if (auto it = ops.find(op); it != ops.end()) return mk("(" + it->second + " " + A + " " + B + ")");
    static const std::map<std::string, std::string> cmps = {{"==", "="}, {"!=", "distinct"}, {"<", "bvslt"},
                                                            {"<=", "bvsle"}, {">", "bvsgt"}, {">=", "bvsge"}};
    if (auto it = cmps.find(op); it != cmps.end()) return b2v(mkb("(" + it->second + " " + A + " " + B + ")"));
    if (op == "/" || op == "%") {
      V q = mk(std::string("(") + (op == "/" ? "bvsdiv" : "bvsrem") + " " + A + " " + B + ")");
      auto c = eqb(b, V(u64{0}));
      V u = o.undef();
      return ite(c, u, q);
    }
    throw MeansError{"bad operator " + op};
  }

  V unop(const std::string &op, const V &a) {
    if (a.is_int()) return V(meanings::unop(op, a.k));
    if (op == "-") return mk("(bvneg " + a.t + ")");
    if (op == "~") return mk("(bvnot " + a.t + ")");
    return b2v(mkb("(= " + a.t + " " + bv(0) + ")"));
  }

  u64 constant(const V &v, const std::string &what) {
    if (!v.is_int()) throw MeansError{"SMT: " + what + " must be a constant"};
    return v.k;
  }

  // sext/zext of the low n bits, n a constant 1..64 (0 for zext).
  V ext(const std::string &f, u64 n, const V &x) {
    if (n == 64) return x;
    if (n == 0) return V(u64{0});
    return mk("((_ " + std::string(f == "sext" ? "sign" : "zero") + "_extend " + std::to_string(64 - n) + ") ((_ extract " +
              std::to_string(n - 1) + " 0) " + t(x) + "))");
  }

  V call(State *st, const std::string &f, const std::vector<V> &a);
  V bitmasks(const std::vector<V> &a);

  // ---- expressions and statements
  V ex(State &st, const Ex &x) {
    switch (x.kind) {
      case Ex::k: return V(x.n);
      case Ex::pc: return V(here);
      case Ex::pcn: return V(here + size);
      case Ex::tmp: {
        auto it = st.T.find(x.s);
        return it == st.T.end() ? V(u64{0}) : it->second;
      }
      case Ex::st: return scalar(st, x.s);
      case Ex::reg: {
        V v = reg(st, x.s, x.n);
        if (x.lo == 0 && x.bits == 64) return v;
        V sh = call(&st, "lshr", {v, V(x.lo)});
        return binop("&", sh, V(ones(static_cast<u64>(x.bits))));
      }
      case Ex::undef: return o.undef();
      case Ex::un: {
        V a = ex(st, *x.a[0]);
        return unop(x.s, a);
      }
      case Ex::bin: {
        V a = ex(st, *x.a[0]);
        V b = ex(st, *x.a[1]);
        return binop(x.s, a, b);
      }
      case Ex::call: {
        std::vector<V> a;
        for (const auto &y : x.a) a.push_back(ex(st, *y));
        return call(&st, x.s, a);
      }
      default: throw MeansError{"cannot compile ? (unknown register or state)"};
    }
  }

  void store(State &st, const V &nv, const V &a, const V &v) {
    const u64 n = constant(nv, "the width of store");
    std::string mem = memory(st);
    for (u64 k = 0; k < n; k++) {
      const std::string byte = k < 8 ? o.name(B8, "((_ extract " + std::to_string(8 * k + 7) + " " + std::to_string(8 * k) + ") " + t(v) + ")") : bv(0, 8);
      V addr = binop("+", a, V(k));
      mem = o.name(MEM, "(store " + mem + " " + t(addr) + " " + byte + ")");
    }
    st.mem = mem;
    stored = true;
  }

  void body(State &st, const Body &b) {
    for (const St &x : b) {
      switch (x.kind) {
        case St::trap: {
          auto it = std::find(traps.begin(), traps.end(), x.s);
          if (it == traps.end()) { traps.push_back(x.s); it = traps.end() - 1; }
          st.trap = V(static_cast<u64>(it - traps.begin()) + 1);
          break;
        }
        case St::store: {
          V n = ex(st, *x.a);
          V a = ex(st, *x.b);
          V v = ex(st, *x.c);
          store(st, n, a, v);
          break;
        }
        case St::if_: {
          V cv = ex(st, *x.a);
          auto c = nz(cv);
          if (c == "true") body(st, x.th);
          else if (c == "false") body(st, x.el);
          else {
            State th = st, el = st;
            body(th, x.th);
            body(el, x.el);
            merge(st, c, th, el);
          }
          break;
        }
        case St::wpc: st.npc = ex(st, *x.a); break;
        case St::wtmp: st.T[x.s] = ex(st, *x.a); break;
        case St::wst: {
          V v = ex(st, *x.a);
          if (!lib.scalars.has(x.s)) throw MeansError{"cannot compile ? (unknown register or state)"};
          const size_t ord = lib.scalars.order(x.s);
          st.S[ord] = binop("&", v, V(ones(lib.scalars.get(x.s))));
          wrote_s.insert(ord);
          break;
        }
        case St::wreg: {
          V v = ex(st, *x.a);
          const u64 mask = ones(static_cast<u64>(x.bits));
          V nv;
          if (x.lo == 0 && x.bits == 64) nv = v;
          else if (x.mode == "zext") {
            V m = binop("&", v, V(mask));
            nv = binop("<<", m, V(x.lo));
          } else if (x.mode == "sext") {
            nv = ext("sext", static_cast<u64>(x.bits), v);
          } else {
            const u64 mk_ = shl64(mask, x.lo);
            V old = reg(st, x.s, x.i);
            V keep = binop("&", old, V(M ^ mk_));
            V sh = binop("<<", v, V(x.lo));
            V put = binop("&", sh, V(mk_));
            nv = binop("|", keep, put);
          }
          if (!lib.files.has(x.s)) throw MeansError{"cannot compile ? (unknown register or state)"};
          const std::pair<size_t, u64> key{lib.files.order(x.s), x.i};
          st.R[key] = nv;
          wrote_r.insert(key);
          break;
        }
        default: throw MeansError{"cannot compile ? (unknown register or state)"};
      }
    }
  }

  // st = ite(c, th, el), field by field: pc, trap, registers, scalars, temporaries, memory.
  void merge(State &st, const std::string &c, State &th, State &el) {
    const V pcn(here + size);
    const V a = th.npc ? *th.npc : pcn, b = el.npc ? *el.npc : pcn;
    if (!th.npc && !el.npc) st.npc.reset();
    else st.npc = ite(c, a, b);
    st.trap = ite(c, th.trap, el.trap);
    std::set<std::pair<size_t, u64>> rk;
    for (auto &[k, _] : th.R) rk.insert(k);
    for (auto &[k, _] : el.R) rk.insert(k);
    for (auto &k : rk) {
      V x = reg_at(th, k);
      V y = reg_at(el, k);
      st.R[k] = ite(c, x, y);
    }
    std::set<size_t> sk;
    for (auto &[k, _] : th.S) sk.insert(k);
    for (auto &[k, _] : el.S) sk.insert(k);
    for (size_t k : sk) {
      V x = scalar(th, k);
      V y = scalar(el, k);
      st.S[k] = ite(c, x, y);
    }
    std::set<std::string> tk;
    for (auto &[k, _] : th.T) tk.insert(k);
    for (auto &[k, _] : el.T) tk.insert(k);
    for (auto &k : tk) {
      auto ix = th.T.find(k), iy = el.T.find(k);
      st.T[k] = ite(c, ix == th.T.end() ? V(u64{0}) : ix->second, iy == el.T.end() ? V(u64{0}) : iy->second);
    }
    if (th.mem != el.mem) {
      std::string x = memory(th);
      std::string y = memory(el);
      st.mem = o.name(MEM, "(ite " + c + " " + x + " " + y + ")");
    } else {
      st.mem = th.mem;  // both arms may store the same term: the store still happened
    }
  }

  std::vector<std::string> run(const Body &ir) {
    State st;
    body(st, ir);
    std::vector<std::string> out;
    out.push_back("(define-fun out.pc () " + BV + " " + t(st.npc ? *st.npc : V(here + size)) + ")");
    out.push_back("(define-fun out.trap () " + BV + " " + t(st.trap) + ")");
    for (auto &k : wrote_r) {
      V v = reg_at(st, k);
      out.push_back("(define-fun out.r." + lib.files.names[k.first] + "." + std::to_string(k.second) + " () " + BV + " " + t(v) + ")");
    }
    for (size_t k : wrote_s) {
      V v = scalar(st, k);
      out.push_back("(define-fun out.s." + lib.scalars.names[k] + " () " + BV + " " + t(v) + ")");
    }
    if (stored) {
      std::string m = memory(st);
      out.push_back("(define-fun out.mem () " + MEM + " " + m + ")");
    }
    std::vector<std::string> all = o.lines;
    all.insert(all.end(), out.begin(), out.end());
    return all;
  }

 private:
  const Lib &lib;
  u64 here, size;
  std::unordered_map<std::string, std::string> inputs;
  std::set<std::pair<size_t, u64>> wrote_r;
  std::set<size_t> wrote_s;
  bool stored = false;
};

// One IEEE 754 builtin over the FloatingPoint theory (docs/SIMULATE.md §6). a: its arguments; the
// format and the integer widths must be constants.
class FP {
 public:
  FP(Exporter &X, std::string f, std::vector<V> a) : X(X), f(std::move(f)), a(std::move(a)) {
    X.o.fp = true;
    const int n = ieee::arity(this->f);
    if (this->a.size() != static_cast<size_t>(n)) throw MeansError{"ieee: " + this->f + " takes " + std::to_string(n) + " arguments"};
    if (this->f != "f2f") {
      W = X.constant(this->a[0], "the format of " + this->f);
      if (!fpfmt(W)) throw Fault{};
    }
  }

  // (value, flags).
  std::pair<V, V> compute() {
    if (f == "fadd" || f == "fsub" || f == "fmul" || f == "fdiv" || f == "fsqrt" || f == "fma") return arith();
    if (f == "f2i") return f2i();
    if (f == "i2f") return i2f();
    if (f == "f2f") return f2f();
    const auto [e, p] = *fpfmt(W);
    if (f == "feq" || f == "flt" || f == "fle") {
      auto A = fp(W, a[1]);
      auto B = fp(W, a[2]);
      const char *op = f == "feq" ? "fp.eq" : f == "flt" ? "fp.lt" : "fp.leq";
      V v = X.b2v(X.mkb(std::string("(") + op + " " + A + " " + B + ")"));
      std::string nv;
      if (f == "feq") { auto x = issnan_bv(W, a[1]); auto y = issnan_bv(W, a[2]); nv = X.orb({x, y}); }
      else { auto x = isnan_bv(W, a[1]); auto y = isnan_bv(W, a[2]); nv = X.orb({x, y}); }
      return {v, fl(nv)};
    }
    if (f == "fmin" || f == "fmax") {
      auto A = fp(W, a[1]);
      auto B = fp(W, a[2]);
      auto na = isnan_bv(W, a[1]);
      auto nb = isnan_bv(W, a[2]);
      auto s1 = issnan_bv(W, a[1]);
      auto s2 = issnan_bv(W, a[2]);
      auto nv = X.orb({s1, s2});
      auto sa = sign_bv(W, a[1]);
      auto sb = sign_bv(W, a[2]);
      std::string eqpick, gt;
      if (f == "fmax") {
        auto ns = X.notb(sa);
        eqpick = X.orb({ns, sb});
        gt = X.mkb("(fp.gt " + A + " " + B + ")");
      } else {
        auto ns = X.notb(sb);
        eqpick = X.orb({sa, ns});
        gt = X.mkb("(fp.lt " + A + " " + B + ")");
      }
      auto eq = X.mkb("(fp.eq " + A + " " + B + ")");
      V i1 = X.ite(eqpick, a[1], a[2]);
      V i2 = X.ite(gt, a[1], a[2]);
      V ordered = X.ite(eq, i1, i2);
      auto both = X.andb({na, nb});
      V j1 = X.ite(nb, a[1], ordered);
      V j2 = X.ite(na, a[2], j1);
      V v = X.ite(both, V(ieee::canon(W)), j2);
      return {v, fl(nv)};
    }
    if (f == "fclass") {
      auto L = low(W, a[1]);
      auto sgn = X.mkb("(= ((_ extract " + num(W - 1) + " " + num(W - 1) + ") " + L + ") #b1)");
      auto ex = name("(_ BitVec " + num(e) + ")", "((_ extract " + num(W - 2) + " " + num(p - 1) + ") " + L + ")");
      auto fr = name("(_ BitVec " + num(p - 1) + ")", "((_ extract " + num(p - 2) + " 0) " + L + ")");
      auto ex1 = X.mkb("(= " + ex + " " + bv((u64{1} << e) - 1, e) + ")");
      auto ex0 = X.mkb("(= " + ex + " " + bv(0, e) + ")");
      auto fr0 = X.mkb("(= " + fr + " " + bv(0, p - 1) + ")");
      V v = X.ite(sgn, V(u64{1} << 1), V(u64{1} << 6));
      { V i = X.ite(sgn, V(u64{1} << 2), V(u64{1} << 5)); v = X.ite(ex0, i, v); }
      { auto c = X.andb({ex0, fr0}); V i = X.ite(sgn, V(u64{1} << 3), V(u64{1} << 4)); v = X.ite(c, i, v); }
      { auto c = X.andb({ex1, fr0}); V i = X.ite(sgn, V(u64{1} << 0), V(u64{1} << 7)); v = X.ite(c, i, v); }
      { auto c = isnan_bv(W, a[1]); auto c2 = issnan_bv(W, a[1]); V i = X.ite(c2, V(u64{1} << 8), V(u64{1} << 9)); v = X.ite(c, i, v); }
      return {v, V(u64{0})};
    }
    if (f == "fprop") {
      const u64 m = ones(W), q = u64{1} << (p - 2);
      V qa = X.binop("&", X.binop("|", a[1], V(q)), V(m));
      V qb = X.binop("&", X.binop("|", a[2], V(q)), V(m));
      V v;
      { auto c = isnan_bv(W, a[2]); V x = X.binop("&", a[2], V(m)); v = X.ite(c, x, V(ieee::canon(W))); }
      { auto c = isnan_bv(W, a[1]); V x = X.binop("&", a[1], V(m)); v = X.ite(c, x, v); }
      { auto c = issnan_bv(W, a[2]); v = X.ite(c, qb, v); }
      { auto c = issnan_bv(W, a[1]); v = X.ite(c, qa, v); }
      auto x = issnan_bv(W, a[1]);
      auto y = issnan_bv(W, a[2]);
      auto nv = X.orb({x, y});
      return {v, fl(nv)};
    }
    if (f == "fisnan") return {X.b2v(isnan_bv(W, a[1])), V(u64{0})};
    if (f == "fissnan") return {X.b2v(issnan_bv(W, a[1])), V(u64{0})};
    if (f == "frint") {
      auto A = fp(W, a[1]);
      auto r = rm(a[2]);
      auto I = name(sort(W), "(fp.roundToIntegral " + r + " " + A + ")");
      auto nan = isnan_bv(W, a[1]);
      auto pi = pred("fp.isInfinite", A);
      auto pz = pred("fp.isZero", A);
      auto keep = X.orb({pi, pz});
      V q = X.binop("|", a[1], V(u64{1} << (p - 2)));
      V b = bits(W, I);
      V k = X.ite(keep, a[1], b);
      V v = X.ite(nan, q, k);
      auto n1 = X.notb(nan);
      auto n2 = X.notb(keep);
      auto eq = X.mkb("(fp.eq " + I + " " + A + ")");
      auto n3 = X.notb(eq);
      auto nx = X.andb({n1, n2, n3});
      auto nv = issnan_bv(W, a[1]);
      return {v, fl(nv, "false", "false", "false", nx)};
    }
    if (f == "fjcvt") return jcvt();
    if (f == "fbox") {
      if (W == 32) {
        V lo = X.binop("&", a[1], V(u64{0xFFFFFFFF}));
        return {X.binop("|", lo, V(u64{0xFFFFFFFF00000000})), V(u64{0})};
      }
      return {a[1], V(u64{0})};
    }
    if (f == "funbox") {
      if (W == 64) return {a[1], V(u64{0})};
      V sh = X.call(nullptr, "lshr", {a[1], V(u64{32})});
      auto boxed = X.eqb(sh, V(u64{0xFFFFFFFF}));
      V lo = X.binop("&", a[1], V(u64{0xFFFFFFFF}));
      return {X.ite(boxed, lo, V(u64{0x7FC00000})), V(u64{0})};
    }
    throw MeansError{"ieee: unknown operation " + f};
  }

 private:
  Exporter &X;
  std::string f;
  std::vector<V> a;
  u64 W = 0;

  static std::string num(int64_t v) { return std::to_string(v); }
  // Format W, or its precision with ew exponent bits.
  static std::string sort(u64 W, int ew = 0) {
    const auto [e, p] = *fpfmt(W);
    return "(_ FloatingPoint " + num(ew ? ew : e) + " " + num(p) + ")";
  }
  std::string name(const std::string &s, const std::string &term) { return X.o.name(s, term); }
  // The low W bits of a value, a (_ BitVec W) term.
  std::string low(u64 W, const V &x) {
    if (W == 64) return Exporter::t(x);
    if (x.is_int()) return bv(x.k, 32);
    return name("(_ BitVec 32)", "((_ extract 31 0) " + x.t + ")");
  }
  std::string fp(u64 W, const V &x) {
    const auto [e, p] = *fpfmt(W);
    const std::string s = sort(W);
    return name(s, "((_ to_fp " + num(e) + " " + num(p) + ") " + low(W, x) + ")");
  }
  std::string widen(u64 W, const std::string &x) {
    const auto [e, p] = *fpfmt(W);
    return name(sort(W, e + 2), "((_ to_fp " + num(e + 2) + " " + num(p) + ") RNE " + x + ")");
  }
  std::string rm(const V &r) {
    if (r.is_int()) return r.k < 5 ? RMS[r.k] : "RNA";
    std::string t = "RNA";
    for (int k : {3, 2, 1, 0}) {
      auto c = X.eqb(r, V(static_cast<u64>(k)));
      t = name("RoundingMode", "(ite " + c + " " + RMS[k] + " " + t + ")");
    }
    return t;
  }
  // A non-NaN float as a zero-extended value.
  V bits(u64 W, const std::string &F) {
    auto b = name("(_ BitVec " + num(static_cast<int64_t>(W)) + ")", "(fp.to_ieee_bv " + F + ")");
    return W == 64 ? V(b) : X.mk("((_ zero_extend 32) " + b + ")");
  }
  std::string pred(const std::string &p, const std::string &F) { return X.mkb("(" + p + " " + F + ")"); }
  std::string isnan_bv(u64 W, const V &x) {
    const auto [e, p] = *fpfmt(W);
    auto L = low(W, x);
    auto ex = name("(_ BitVec " + num(e) + ")", "((_ extract " + num(static_cast<int64_t>(W) - 2) + " " + num(p - 1) + ") " + L + ")");
    auto fr = name("(_ BitVec " + num(p - 1) + ")", "((_ extract " + num(p - 2) + " 0) " + L + ")");
    auto c1 = X.mkb("(= " + ex + " " + bv((u64{1} << e) - 1, e) + ")");
    auto c2 = X.mkb("(distinct " + fr + " " + bv(0, p - 1) + ")");
    return X.andb({c1, c2});
  }
  std::string issnan_bv(u64 W, const V &x) {
    const auto [e, p] = *fpfmt(W);
    auto L = low(W, x);
    auto q = name("(_ BitVec 1)", "((_ extract " + num(p - 2) + " " + num(p - 2) + ") " + L + ")");
    auto n = isnan_bv(W, x);
    auto z = X.mkb("(= " + q + " #b0)");
    return X.andb({n, z});
  }
  // Bit W-1 of the 64-bit value (unmasked, as fmin/fmax read it).
  std::string sign_bv(u64 W, const V &x) { return X.mkb("(= ((_ extract " + num(static_cast<int64_t>(W) - 1) + " " + num(static_cast<int64_t>(W) - 1) + ") " + Exporter::t(x) + ") #b1)"); }

  V fl(const std::string &nv = "false", const std::string &dz = "false", const std::string &of = "false", const std::string &uf = "false", const std::string &nx = "false") {
    V v(u64{0});
    const std::pair<const std::string *, u64> fs[] = {{&nv, 16}, {&dz, 8}, {&of, 4}, {&uf, 2}, {&nx, 1}};
    for (auto [c, bit] : fs)
      if (*c != "false") { V i = X.ite(*c, V(bit), V(u64{0})); v = X.binop("|", v, i); }
    return v;
  }

  // OF, UF, NX of a rounded result: RW the result at format W's precision with ew exponent bits.
  std::tuple<std::string, std::string, std::string> rounding_flags(u64 W, const std::string &R_rtn, const std::string &R_rtp, const std::string &RW, int ew) {
    const auto [e, p] = *fpfmt(W);
    const std::string S = sort(W, ew);
    const int w = static_cast<int>(W);
    const u64 maxv = ieee::inf(W == 32 ? ieee::F32 : ieee::F64, 0) - 1;
    auto maxw = name(S, "((_ to_fp " + num(ew) + " " + num(p) + ") RNE ((_ to_fp " + num(e) + " " + num(p) + ") " + bv(maxv, w) + "))");
    auto minw = name(S, "((_ to_fp " + num(ew) + " " + num(p) + ") RNE ((_ to_fp " + num(e) + " " + num(p) + ") " + bv(u64{1} << (p - 1), w) + "))");
    auto absw = name(S, "(fp.abs " + RW + ")");
    auto p1 = pred("fp.isNaN", RW);
    auto p2 = pred("fp.isInfinite", RW);
    auto p3 = pred("fp.isZero", RW);
    auto fin = X.notb(X.orb({p1, p2, p3}));
    auto gt = X.mkb("(fp.gt " + absw + " " + maxw + ")");
    auto of = X.andb({fin, gt});
    auto rn = pred("fp.isNaN", R_rtn);
    auto n1 = X.notb(rn);
    auto eq = X.mkb("(fp.eq " + R_rtn + " " + R_rtp + ")");
    auto n2 = X.notb(eq);
    auto nx = X.andb({n1, n2});
    auto lt = X.mkb("(fp.lt " + absw + " " + minw + ")");
    auto tiny = X.andb({fin, lt});
    auto nof = X.notb(of);
    auto uf = X.andb({tiny, nx, nof});
    return {of, uf, nx};
  }

  std::pair<V, V> arith() {
    const auto [e, p] = *fpfmt(W);
    const std::string S = sort(W), SW = sort(W, e + 2);
    std::vector<V> args(a.begin() + 1, a.end() - 1);
    if (f == "fsub") args[1] = X.binop("^", args[1], V(u64{1} << (W - 1)));
    const V rmv = a.back();
    std::vector<std::string> F, Wd;
    for (auto &x : args) F.push_back(fp(W, x));
    for (auto &x : F) Wd.push_back(widen(W, x));
    const std::string op = f == "fadd" || f == "fsub" ? "fp.add" : f == "fmul" ? "fp.mul" : f == "fdiv" ? "fp.div" : f == "fsqrt" ? "fp.sqrt" : "fp.fma";
    auto at = [&](const std::string &r, const std::vector<std::string> &xs, const std::string &sort) {
      std::string s = "(" + op + " " + r;
      for (auto &x : xs) s += " " + x;
      return name(sort, s + ")");
    };
    auto r1 = rm(rmv);
    auto R = at(r1, F, S);
    auto R_rtn = at("RTN", F, S);
    auto R_rtp = at("RTP", F, S);
    auto r2 = rm(rmv);
    auto RW = at(r2, Wd, SW);
    std::vector<std::string> ns, ss;
    for (auto &x : args) ns.push_back(isnan_bv(W, x));
    auto nan_in = X.orb(ns);
    for (auto &x : args) ss.push_back(issnan_bv(W, x));
    auto snan = X.orb(ss);
    auto rnan = pred("fp.isNaN", R);
    auto nn = X.notb(nan_in);
    auto an = X.andb({rnan, nn});
    auto nv = X.orb({snan, an});
    if (f == "fma") {
      auto i0 = pred("fp.isInfinite", F[0]);
      auto z1 = pred("fp.isZero", F[1]);
      auto c1 = X.andb({i0, z1});
      auto i1 = pred("fp.isInfinite", F[1]);
      auto z0 = pred("fp.isZero", F[0]);
      auto c2 = X.andb({i1, z0});
      auto zi = X.orb({c1, c2});
      nv = X.orb({nv, zi});
    }
    std::string dz = "false";
    if (f == "fdiv") {
      auto z1 = pred("fp.isZero", F[1]);
      auto q0 = pred("fp.isNaN", F[0]);
      auto q1 = pred("fp.isInfinite", F[0]);
      auto q2 = pred("fp.isZero", F[0]);
      auto o = X.orb({q0, q1, q2});
      auto no = X.notb(o);
      dz = X.andb({z1, no});
    }
    auto [of, uf, nx] = rounding_flags(W, R_rtn, R_rtp, RW, e + 2);
    V b = bits(W, R);
    V v = X.ite(rnan, V(ieee::canon(W)), b);
    if (f == "fsqrt") {  // +inf and zeros: the operand as given, unmasked
      auto i0 = pred("fp.isInfinite", F[0]);
      auto p0 = pred("fp.isPositive", F[0]);
      auto c = X.andb({i0, p0});
      auto z0 = pred("fp.isZero", F[0]);
      auto keep = X.orb({c, z0});
      v = X.ite(keep, args[0], v);
    }
    return {v, fl(nv, dz, of, uf, nx)};
  }

  static std::string u128s(unsigned __int128 v) {
    if (!v) return "0";
    std::string s;
    while (v) { s += static_cast<char>('0' + static_cast<int>(v % 10)); v /= 10; }
    return {s.rbegin(), s.rend()};
  }

  std::pair<V, V> f2i() {
    const u64 N = X.constant(a[2], "the width of f2i");
    const u64 sgn = X.constant(a[3], "the signedness of f2i");
    if (N < 1 || N > 64) throw Fault{};
    const u64 mask = ones(N);
    const u64 lo = sgn ? u64{0} - (u64{1} << (N - 1)) : 0;
    const u64 hi = sgn ? (u64{1} << (N - 1)) - 1 : mask;
    auto A = fp(W, a[1]);
    auto r = rm(a[4]);
    auto I = name(sort(W), "(fp.roundToIntegral " + r + " " + A + ")");
    const auto [e, p] = *fpfmt(W);
    // an integral value as a float of format W (exact: a power of two)
    auto lit = [&](bool neg, unsigned __int128 v) {
      const std::string r = neg ? "(- " + u128s(v) + ".0)" : u128s(v) + ".0";
      return "((_ to_fp " + num(e) + " " + num(p) + ") RNE " + r + ")";
    };
    using u128 = unsigned __int128;
    std::string inr, conv;
    const std::string nb = "(_ BitVec " + num(static_cast<int64_t>(N)) + ")";
    if (sgn) {
      auto c1 = X.mkb("(fp.lt " + I + " " + lit(false, u128{1} << (N - 1)) + ")");
      auto c2 = X.mkb("(fp.geq " + I + " " + lit(true, u128{1} << (N - 1)) + ")");
      inr = X.andb({c1, c2});
      conv = name(nb, "((_ fp.to_sbv " + num(static_cast<int64_t>(N)) + ") RTZ " + I + ")");
    } else {
      auto c1 = X.mkb("(fp.lt " + I + " " + lit(false, u128{1} << N) + ")");
      auto c2 = X.mkb("(fp.geq " + I + " " + lit(false, 0) + ")");
      inr = X.andb({c1, c2});
      conv = name(nb, "((_ fp.to_ubv " + num(static_cast<int64_t>(N)) + ") RTZ " + I + ")");
    }
    V val = N == 64 ? V(conv) : X.mk("((_ zero_extend " + num(static_cast<int64_t>(64 - N)) + ") " + conv + ")");
    auto nan = pred("fp.isNaN", A);
    auto neg = pred("fp.isNegative", A);
    auto nn = X.notb(nan);
    auto pi = pred("fp.isInfinite", A);
    auto ni = X.notb(pi);
    auto fin = X.andb({nn, ni});
    auto ok = X.andb({fin, inr});
    auto nn2 = X.notb(nan);
    auto sc = X.andb({neg, nn2});
    V sat = X.ite(sc, V(lo & mask), V(hi & mask));
    V v = X.ite(ok, val, sat);
    auto eq = X.mkb("(fp.eq " + I + " " + A + ")");
    auto ne = X.notb(eq);
    auto nx = X.andb({ok, ne});
    auto nv = X.notb(ok);
    return {v, fl(nv, "false", "false", "false", nx)};
  }

  std::pair<V, V> i2f() {
    const u64 N = X.constant(a[2], "the width of i2f");
    const u64 sgn = X.constant(a[3], "the signedness of i2f");
    if (sgn && N == 0) throw Fault{};
    if (N > 64) throw Fault{};
    if (N == 0) return {V(u64{0}), V(u64{0})};
    const auto [e, p] = *fpfmt(W);
    const std::string x = N == 64 ? Exporter::t(a[1]) : name("(_ BitVec " + num(static_cast<int64_t>(N)) + ")", "((_ extract " + num(static_cast<int64_t>(N) - 1) + " 0) " + Exporter::t(a[1]) + ")");
    const std::string conv = sgn ? "to_fp" : "to_fp_unsigned";
    auto at = [&](const std::string &r) { return name(sort(W), "((_ " + conv + " " + num(e) + " " + num(p) + ") " + r + " " + x + ")"); };
    auto r = rm(a[4]);
    auto R = at(r);
    auto x1 = at("RTN");
    auto x2 = at("RTP");
    auto eq = X.mkb("(fp.eq " + x1 + " " + x2 + ")");
    auto nx = X.notb(eq);
    V b = bits(W, R);
    return {b, fl("false", "false", "false", "false", nx)};
  }

  std::pair<V, V> f2f() {
    const u64 to = X.constant(a[0], "the format of f2f");
    const u64 frm = X.constant(a[1], "the format of f2f");
    if (!fpfmt(frm)) throw Fault{};
    auto A = fp(frm, a[2]);
    auto nan = pred("fp.isNaN", A);
    auto snan = issnan_bv(frm, a[2]);
    if (!fpfmt(to)) throw Fault{};
    const auto [e, p] = *fpfmt(to);
    const int ew = std::max(e, fpfmt(frm)->e) + 2;
    auto at = [&](const std::string &r, bool wide) {
      const int x = wide ? ew : e;
      return name(sort(to, x), "((_ to_fp " + num(x) + " " + num(p) + ") " + r + " " + A + ")");
    };
    auto r = rm(a[3]);
    auto R = at(r, false);
    auto x1 = at("RTN", false);
    auto x2 = at("RTP", false);
    auto r2 = rm(a[3]);
    auto x3 = at(r2, true);
    auto [of, uf, nx] = rounding_flags(to, x1, x2, x3, ew);
    V b = bits(to, R);
    V v = X.ite(nan, V(ieee::canon(to)), b);
    return {v, fl(snan, "false", of, uf, nx)};
  }

  std::pair<V, V> jcvt() {
    const std::string x = Exporter::t(a[1]);
    V ex = X.mk("((_ zero_extend 53) ((_ extract 62 52) " + x + "))");
    V fr = X.mk("((_ zero_extend 12) ((_ extract 51 0) " + x + "))");
    auto neg = X.mkb("(= ((_ extract 63 63) " + x + ") #b1)");
    auto special = X.eqb(ex, V(u64{0x7FF}));
    auto sub = X.eqb(ex, V(u64{0}));
    V o1 = X.binop("|", fr, V(u64{1} << 52));
    V Mn = X.ite(sub, fr, o1);
    V e1 = X.ite(sub, V(u64{1}), ex);
    V E = X.binop("-", e1, V(u64{1075}));
    auto pos = X.mkb("(bvsge " + Exporter::t(E) + " " + bv(0) + ")");
    V t = X.unop("-", E);
    V m = X.call(nullptr, "lshr", {Mn, t});
    V sh = X.binop("<<", m, t);
    auto exact = X.eqb(sh, Mn);
    V sh2 = X.binop("<<", Mn, E);
    m = X.ite(pos, sh2, m);
    auto c1 = X.mkb("(bvule " + Exporter::t(m) + " " + bv(u64{1} << 31) + ")");
    V s1 = X.b2v(c1);
    auto c2 = X.mkb("(bvult " + Exporter::t(m) + " " + bv(u64{1} << 31) + ")");
    V s2 = X.b2v(c2);
    V small = X.ite(neg, s1, s2);
    auto np = X.notb(pos);
    auto ns = X.nz(small);
    auto m0 = X.eqb(m, V(u64{0}));
    auto mn0 = X.eqb(Mn, V(u64{0}));
    auto nmn0 = X.notb(mn0);
    auto a1 = X.andb({m0, neg, nmn0});
    auto na1 = X.notb(a1);
    auto mn0b = X.eqb(Mn, V(u64{0}));
    auto a2 = X.andb({neg, mn0b});
    auto na2 = X.notb(a2);
    auto ok = X.andb({np, exact, ns, na1, na2});
    V ng = X.unop("-", m);
    V sv = X.ite(neg, ng, m);
    V low = X.binop("&", sv, V(u64{0xFFFFFFFF}));
    V ob = X.ite(ok, V(u64{1} << 32), V(u64{0}));
    V or_ = X.binop("|", low, ob);
    V v = X.ite(special, V(u64{0}), or_);
    V f1 = X.ite(ok, V(u64{0}), V(u64{1}));
    V flags = X.ite(special, V(u64{16}), f1);
    return {v, flags};
  }
};

inline V Exporter::call(State *st, const std::string &f, const std::vector<V> &a) {
  bool all = f != "load";
  for (auto &x : a) all = all && x.is_int();
  if (all) {
    std::vector<u64> k;
    for (auto &x : a) k.push_back(x.k);
    std::optional<u64> v;
    try {
      v = meanings::call(f, k);
    } catch (const MeansError &) {
      return o.undef();  // the interpreter faults: the export says nothing about the run
    }
    return v ? V(*v) : o.undef();
  }
  std::vector<std::string> T;
  for (auto &x : a) T.push_back(t(x));
  if (f == "sext" || f == "zext") {
    if (a[0].is_int()) {
      const u64 n = a[0].k;
      if ((f == "sext" && (n < 1 || n > 64)) || n > 64) return o.undef();
      return ext(f, n, a[1]);
    }
    if (f == "zext") {
      auto c = mkb("(bvuge " + T[0] + " " + bv(64) + ")");
      V s = binop("<<", V(u64{1}), a[0]);
      V m = binop("-", s, V(u64{1}));
      V x = binop("&", a[1], m);
      return ite(c, a[1], x);
    }
    V sh = binop("-", V(u64{64}), a[0]);
    V l = binop("<<", a[1], sh);
    return binop(">>", l, sh);
  }
  if (f == "ult" || f == "ule") return b2v(mkb("(bv" + f + " " + T[0] + " " + T[1] + ")"));
  if (f == "lshr") return mk("(bvlshr " + T[0] + " " + T[1] + ")");
  if (f == "udiv" || f == "urem") {
    V q = mk("(bv" + f + " " + T[0] + " " + T[1] + ")");
    auto c = eqb(a[1], V(u64{0}));
    V u = o.undef();
    return ite(c, u, q);
  }
  if (f == "mulh" || f == "mulhu" || f == "mulhsu") {
    const std::string x = f == "mulh" || f == "mulhsu" ? "sign" : "zero", y = f == "mulh" ? "sign" : "zero";
    return mk("((_ extract 127 64) (bvmul ((_ " + x + "_extend 64) " + T[0] + ") ((_ " + y + "_extend 64) " + T[1] + ")))");
  }
  if (f == "udiv128" || f == "urem128" || f == "sdiv128" || f == "srem128") {
    const std::string op = f == "udiv128" ? "bvudiv" : f == "urem128" ? "bvurem" : f == "sdiv128" ? "bvsdiv" : "bvsrem";
    const std::string x = f[0] == 's' ? "sign" : "zero";
    V q = mk("((_ extract 63 0) (" + op + " (concat " + T[0] + " " + T[1] + ") ((_ " + x + "_extend 64) " + T[2] + ")))");
    auto c = eqb(a[2], V(u64{0}));
    V u = o.undef();
    return ite(c, u, q);
  }
  if (f == "load") {
    const u64 n = constant(a[0], "the width of load");
    const std::string mem = memory(*st);
    std::vector<std::string> parts;
    for (u64 k = 0; k < std::min<u64>(n, 8); k++) {
      V addr = binop("+", a[1], V(k));
      parts.push_back(o.name(B8, "(select " + mem + " " + t(addr) + ")"));
    }
    if (parts.empty()) return V(u64{0});
    std::string v;
    if (parts.size() == 1) v = parts.back();
    else {
      std::string s = "(concat";
      for (size_t i = parts.size(); i-- > 0;) s += " " + parts[i];
      v = o.name("(_ BitVec " + std::to_string(8 * parts.size()) + ")", s + ")");
    }
    return parts.size() == 8 ? V(v) : mk("((_ zero_extend " + std::to_string(64 - 8 * parts.size()) + ") " + v + ")");
  }
  if (f == "clz" || f == "ctz") {
    V v(u64{64});
    for (int k = 63; k >= 0; k--) {
      const int i = f == "clz" ? 63 - k : k;
      auto c = mkb("(= ((_ extract " + std::to_string(i) + " " + std::to_string(i) + ") " + T[0] + ") #b1)");
      v = ite(c, V(static_cast<u64>(k)), v);
    }
    return v;
  }
  if (f == "cpop") {
    std::string s = "(bvadd";
    for (int i = 0; i < 64; i++) s += " ((_ zero_extend 63) ((_ extract " + std::to_string(i) + " " + std::to_string(i) + ") " + T[0] + "))";
    return mk(s + ")");
  }
  if (f == "clmul" || f == "clmulh" || f == "clmulr") {
    const std::string w = o.name("(_ BitVec 128)", "((_ zero_extend 64) " + T[0] + ")");
    std::string acc = "(_ bv0 128)";
    for (int i = 0; i < 64; i++) {
      const std::string is = std::to_string(i);
      acc = o.name("(_ BitVec 128)", "(bvxor " + acc + " (ite (= ((_ extract " + is + " " + is + ") " + T[1] + ") #b1) (bvshl " + w + " (_ bv" + is + " 128)) (_ bv0 128)))");
    }
    const char *r = f == "clmul" ? "63 0" : f == "clmulh" ? "127 64" : "126 63";
    return mk(std::string("((_ extract ") + r + ") " + acc + ")");
  }
  if (f == "crc32") {
    const u64 nb = constant(a[3], "the byte count of crc32");
    if (nb > (u64{1} << 20)) return o.undef();
    V acc = binop("&", a[1], V(u64{0xFFFFFFFF}));
    for (u64 k = 0; k < 8 * nb; k++) {
      if (k < 64) {
        V sh = call(st, "lshr", {a[2], V(k)});
        V b = binop("&", sh, V(u64{1}));
        acc = binop("^", acc, b);
      }
      V sh = call(st, "lshr", {acc, V(u64{1})});
      V low = binop("&", acc, V(u64{1}));
      auto c = nz(low);
      V p = ite(c, a[0], V(u64{0}));
      acc = binop("^", sh, p);
    }
    return acc;
  }
  if (f == "fits") {
    const u64 n = constant(a[0], "the width of fits");
    if (n == 0) return o.undef();
    if (n >= 64) return V(u64{1});
    V e = ext("sext", n, a[1]);
    return b2v(eqb(e, a[1]));
  }
  if (f == "decodebitmasks") return bitmasks(a);
  const bool exc = f.starts_with("fexc.");
  if (exc || ieee::arity(f) >= 0) {
    try {
      auto r = FP(*this, exc ? f.substr(5) : f, a).compute();
      return exc ? r.second : r.first;
    } catch (const Fault &) {
      return o.undef();
    }
  }
  throw MeansError{f};
}

// decodebitmasks(N, immr, imms), not all constant: a case per element size. Reserved encodings and
// N above 1 (a fault in the interpreter) give a fresh undef.
inline V Exporter::bitmasks(const std::vector<V> &a) {
  const V &N = a[0], &immr = a[1], &imms = a[2];
  V bad = o.undef();
  std::vector<V> cases;
  for (u64 L = 1; L < 7; L++) {
    const u64 levels = (u64{1} << L) - 1, esize = u64{1} << L;
    V S = binop("&", imms, V(levels));
    V R = binop("&", immr, V(levels));
    V s1 = binop("+", S, V(u64{1}));
    V s2 = binop("<<", V(u64{1}), s1);
    V welem = binop("-", s2, V(u64{1}));
    const u64 emask = ones(esize);
    V r1 = call(nullptr, "lshr", {welem, R});
    V r2 = binop("-", V(esize), R);
    V r3 = binop("<<", welem, r2);
    V r4 = binop("|", r1, r3);
    V rot = binop("&", r4, V(emask));
    u64 rep = 0;
    for (u64 k = 0; k < 64; k += esize) rep |= u64{1} << k;
    auto c = eqb(S, V(levels));
    V m = binop("*", rot, V(rep));
    cases.push_back(ite(c, bad, m));
  }
  V v = bad;  // N = 0: the highest clear bit of imms (5..1) picks the size
  for (u64 L = 1; L < 6; L++) {
    V ni = unop("~", imms);
    V b = binop("&", ni, V(u64{1} << L));
    auto c = nz(b);
    v = ite(c, cases[L - 1], v);
  }
  auto c1 = eqb(N, V(u64{1}));
  auto c0 = eqb(N, V(u64{0}));
  V inner = ite(c0, v, bad);
  return ite(c1, cases[5], inner);
}

// The SMT-LIB2 script of a bound meaning at address here, size bytes long.
[[nodiscard]] inline std::vector<std::string> export_lines(const Lib &lib, const Body &ir, u64 here, u64 size, const std::string &stmt, const std::string &where) {
  Exporter X(lib, here, size);
  auto body = X.run(ir);
  char pcs[32];
  std::snprintf(pcs, sizeof pcs, "%#llx", static_cast<unsigned long long>(here));
  std::vector<std::string> out = {"; fiat meaning: " + stmt, "; where " + where, std::string("; pc ") + (here ? pcs : "0x0") + " size " + std::to_string(size)};
  for (size_t k = 0; k < X.traps.size(); k++) out.push_back("; trap " + std::to_string(k + 1) + " " + X.traps[k]);
  out.push_back(std::string("(set-logic ") + (X.o.fp ? "QF_ABVFP" : "QF_ABV") + ")");
  out.insert(out.end(), body.begin(), body.end());
  return out;
}

}  // namespace fiat::meanings::smt
