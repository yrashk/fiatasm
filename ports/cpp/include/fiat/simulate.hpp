// fiat/simulate.hpp – simulate one statement on its meaning, and the `--meanings` request loop
// (docs/SIMULATE.md §2, §4).
//
// Layer: port L5, over fiat/meanings.hpp and fiat/smt.hpp. Header-only; mirrors
// ports/python/fiat/simulate.py. A bound IR runs over a machine state with exact 64-bit semantics
// in the order tools/fm/vm.c runs it: expressions depth first, left to right, every argument
// before its operation; `if` runs one arm; `trap` records its reason and execution goes on; a
// statement that does not write pc falls through to pc + size.
// `undefined` reads as a fixed value, stops the run (`stop`), or is tracked bit by bit (`track`):
// every value is a pair (v, u), u the mask of undefined bits and v & u == 0.
//
//   run(lib, ir, mach, here, size, undef)   the Result; throws Fault, or MeansError for an IR
//                                           naming state the library lacks
//   request(lib, line)                      one request line -> the answer lines
//   main(argv)                              the arguments after --meanings
#pragma once
#include <iostream>
#include <fiat/smt.hpp>

namespace fiat::meanings {

// The run stopped (docs/SIMULATE.md §4.4).
struct Fault {
  std::string msg;
};
// A malformed request (Python's ValueError).
struct BadRequest {
  std::string msg;
};

using Val = std::pair<u64, u64>;  // (value, undefined mask)

// The seeded content of memory never written (splitmix64 of the address).
[[nodiscard]] inline u64 fill_byte(u64 seed, u64 a) {
  u64 z = a + seed * 0x9E3779B97F4A7C15;
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EB;
  return (z ^ (z >> 31)) & 0xFF;
}

// Byte memory: explicit bytes, else the fill function (no seed: zero). Bytes carry an undefined mask.
struct Memory {
  std::optional<u64> seed;
  std::unordered_map<u64, std::pair<uint8_t, uint8_t>> b;
  [[nodiscard]] std::pair<u64, u64> byte(u64 a) const {
    if (auto it = b.find(a); it != b.end()) return {it->second.first, it->second.second};
    return {seed ? fill_byte(*seed, a) : 0, 0};
  }
  [[nodiscard]] Val load(u64 n, u64 a) const {
    u64 v = 0, u = 0;
    for (u64 k = 0; k < std::min<u64>(n, 8); k++) {  // bytes past the eighth are read but not kept
      auto [x, y] = byte(a + k);
      v |= x << (8 * k);
      u |= y << (8 * k);
    }
    return {v, u};
  }
  void store(u64 n, u64 a, u64 v, u64 u) {
    for (u64 k = 0; k < n; k++)
      b[a + k] = {static_cast<uint8_t>(k < 8 ? (v >> (8 * k)) & 255 : 0), static_cast<uint8_t>(k < 8 ? (u >> (8 * k)) & 255 : 0)};
  }
};

// Registers per file (declaration order) and scalars (declaration order).
struct Machine {
  std::vector<std::vector<Val>> R;
  std::vector<Val> S;
  Memory mem;
  explicit Machine(const Lib &lib) {
    for (const auto &f : lib.files.names) R.emplace_back(lib.files.get(f).count, Val{0, 0});
    S.assign(lib.scalars.size(), Val{0, 0});
  }
};

struct Result {
  Val npc;
  std::optional<std::string> trap;
  std::vector<std::tuple<u64, u64, u64, u64>> stores;  // n, address, value, mask
  std::vector<std::pair<u64, u64>> loads;              // n, address
};

namespace detail {
[[noreturn]] inline void cannot_compile() { throw MeansError{"cannot compile ? (unknown register or state)"}; }

[[nodiscard]] inline bool is_bin(const std::string &o) {
  static const std::unordered_set<std::string> s = {"+", "-", "*", "&", "|", "^", "<<", ">>", "==", "!=", "<", "<=", ">", ">=", "/", "%"};
  return s.contains(o);
}
[[nodiscard]] inline bool is_bool(const std::string &o) {
  static const std::unordered_set<std::string> s = {"==", "!=", "<", "<=", ">", ">=", "!", "ult", "ule", "fits", "feq", "flt", "fle", "fisnan", "fissnan"};
  return s.contains(o);
}

// An IR fiatm cannot compile (a register, scalar or node the library lacks) is refused before it runs, as `MK` does.
inline void check_ir(const Lib &lib, const Body &body) {
  auto reg = [&](const std::string &f, u64 i) {
    if (!lib.files.has(f) || i >= lib.files.get(f).count) cannot_compile();
  };
  std::function<void(const Ex &)> ex = [&](const Ex &x) {
    switch (x.kind) {
      case Ex::reg: reg(x.s, x.n); break;
      case Ex::st: if (!lib.scalars.has(x.s)) cannot_compile(); break;
      case Ex::un: ex(*x.a[0]); break;
      case Ex::bin:
        ex(*x.a[0]);
        ex(*x.a[1]);
        if (!is_bin(x.s)) cannot_compile();
        break;
      case Ex::call:
        if (x.a.size() > 8) cannot_compile();
        for (const auto &y : x.a) ex(*y);
        break;
      case Ex::k: case Ex::pc: case Ex::pcn: case Ex::tmp: case Ex::undef: break;
      default: cannot_compile();
    }
  };
  for (const St &st : body) {
    switch (st.kind) {
      case St::store: ex(*st.a); ex(*st.b); ex(*st.c); break;
      case St::if_: ex(*st.a); check_ir(lib, st.th); check_ir(lib, st.el); break;
      case St::wpc: case St::wtmp: ex(*st.a); break;
      case St::wst: ex(*st.a); if (!lib.scalars.has(st.s)) cannot_compile(); break;
      case St::wreg: ex(*st.a); reg(st.s, st.i); break;
      case St::trap: break;
      default: cannot_compile();
    }
  }
}

[[nodiscard]] inline u64 wrap_up(u64 u) { return u ? M << std::countr_zero(u) : 0; }  // bits a carry from the lowest undefined bit reaches
[[nodiscard]] inline u64 sext_bits(int64_t n, u64 x) {
  if (n <= 0) throw BadRequest{"negative shift count"};
  if (n >= 64) return x;
  x &= (u64{1} << n) - 1;
  return x >> (n - 1) ? x - (u64{1} << n) : x;
}

class Run {
 public:
  Run(const Lib &lib, Machine &m, u64 here, u64 size, std::optional<u64> fixed, bool track)
      : lib(lib), m(m), here(here), size(size), fixed(fixed), track(track) {}
  std::map<std::string, Val> tmp;
  std::optional<Val> npc;
  std::optional<std::string> trap;
  Result res;

  Val undefined() const {
    if (track) return {0, M};
    if (!fixed) throw Fault{"an undefined value was used"};
    return {*fixed, 0};
  }

  Val ex(const Ex &x) {
    switch (x.kind) {
      case Ex::k: return {x.n, 0};
      case Ex::pc: return {here, 0};
      case Ex::pcn: return {here + size, 0};
      case Ex::tmp: {
        auto it = tmp.find(x.s);
        return it == tmp.end() ? Val{0, 0} : it->second;
      }
      case Ex::st:
        if (!lib.scalars.has(x.s)) cannot_compile();
        return m.S[lib.scalars.order(x.s)];
      case Ex::reg: {
        auto [v, u] = reg(x.s, x.n);
        if (x.lo == 0 && x.bits == 64) return {v, u};
        const u64 mk = ones(static_cast<u64>(x.bits));
        return {shr64(v, x.lo) & mk, shr64(u, x.lo) & mk};
      }
      case Ex::undef: return undefined();
      case Ex::un: return un(x.s, ex(*x.a[0]));
      case Ex::bin: {
        Val a = ex(*x.a[0]);
        Val b = ex(*x.a[1]);
        return bin(x.s, a, b);
      }
      case Ex::call: {
        std::vector<Val> args;
        for (const auto &y : x.a) args.push_back(ex(*y));
        return call(x.s, args);
      }
      default: cannot_compile();
    }
  }

  Val &reg(const std::string &f, u64 i) {
    if (!lib.files.has(f)) cannot_compile();
    auto &file = m.R[lib.files.order(f)];
    if (i >= file.size()) cannot_compile();
    return file[i];
  }

  Val un(const std::string &o, Val a) {
    auto [v, u] = a;
    if (!u) return {unop(o, v), 0};
    if (o == "~") return {~v & ~u, u};
    if (o == "-") { const u64 U = wrap_up(u); return {(u64{0} - v) & ~U, U}; }
    return v ? Val{0, 0} : Val{0, 1};
  }

  Val bin(const std::string &o, Val a, Val b) {
    auto [va, ua] = a;
    auto [vb, ub] = b;
    if (!ua && !ub) {
      auto r = binop(o, va, vb);
      return r ? Val{*r, 0} : undefined();
    }
    if (o == "&") { const u64 u = (ua | ub) & ~(~va & ~ua) & ~(~vb & ~ub); return {va & vb & ~u, u}; }
    if (o == "|") { const u64 u = (ua | ub) & ~(va & ~ua) & ~(vb & ~ub); return {(va | vb) & ~u, u}; }
    if (o == "^") { const u64 u = ua | ub; return {(va ^ vb) & ~u, u}; }
    if (o == "+" || o == "-" || o == "*") { const u64 U = wrap_up(ua | ub); return {*binop(o, va, vb) & ~U, U}; }
    if (o == "<<" || o == ">>") {
      if (ub) return {0, M};
      if (o == "<<") { const u64 u = shl64(ua, vb); return {vb < 64 ? (va << vb) & ~u : 0, u}; }
      const u64 u = sar64(ua, vb);
      return {sar64(va, vb) & ~u, u};
    }
    if (is_bool(o)) return {0, 1};
    return {0, M};
  }

  Val call(const std::string &f, const std::vector<Val> &args) {
    if (f == "load") {
      auto [n, un] = args[0];
      auto [a, ua] = args[1];
      if (un || ua) throw Fault{"an undefined address was used"};
      Val v = m.mem.load(n, a);
      res.loads.emplace_back(n, a);
      return v;
    }
    bool defined = true;
    for (auto &x : args) defined = defined && !x.second;
    if (defined) {
      std::vector<u64> k;
      for (auto &x : args) k.push_back(x.first);
      std::optional<u64> r;
      try {
        r = meanings::call(f, k);
      } catch (const MeansError &e) {
        throw Fault{f + ": " + e.msg};
      }
      return r ? Val{*r, 0} : undefined();
    }
    if ((f == "sext" || f == "zext") && !args[0].second) {
      const u64 w = args[0].first;
      auto [v, u] = args[1];
      try {
        const u64 x = *meanings::call(f, {w, v});
        const u64 y = *meanings::call(f, {w, u});
        return {x, y};
      } catch (const MeansError &e) {
        throw Fault{f + ": " + e.msg};
      }
    }
    if (f == "lshr" && !args[1].second) {
      auto [v, u] = args[0];
      const u64 n = args[1].first;
      return {shr64(v, n), shr64(u, n)};
    }
    if (is_bool(f)) return {0, 1};
    return {0, M};
  }

  void body(const Body &b) {
    for (const St &st : b) {
      switch (st.kind) {
        case St::trap: trap = st.s; break;
        case St::store: {
          auto [n, un] = ex(*st.a);
          auto [a, ua] = ex(*st.b);
          auto [v, uv] = ex(*st.c);
          if (un || ua) throw Fault{"an undefined address was used"};
          const u64 mk = n >= 8 ? M : (u64{1} << (8 * n)) - 1;
          res.stores.emplace_back(n, a, v & mk, uv & mk);
          m.mem.store(n, a, v, uv);
          break;
        }
        case St::if_: {
          auto [v, u] = ex(*st.a);
          if (v) body(st.th);
          else if (!u) body(st.el);
          else throw Fault{"an undefined condition was used"};
          break;
        }
        case St::wpc: npc = ex(*st.a); break;
        case St::wtmp: tmp[st.s] = ex(*st.a); break;
        case St::wst: {
          auto [v, u] = ex(*st.a);
          if (!lib.scalars.has(st.s)) cannot_compile();
          const u64 mk = ones(lib.scalars.get(st.s));
          m.S[lib.scalars.order(st.s)] = {v & mk, u & mk};
          break;
        }
        case St::wreg: {
          auto [v, u] = ex(*st.a);
          Val &r = reg(st.s, st.i);
          auto [ov, ou] = r;
          u64 nv, nu;
          if (st.lo == 0 && st.bits == 64) { nv = v; nu = u; }
          else if (st.mode == "zext") {
            const u64 mk = ones(static_cast<u64>(st.bits));
            nv = shl64(v & mk, st.lo);
            nu = shl64(u & mk, st.lo);
          } else if (st.mode == "sext") {
            nv = sext_bits(st.bits, v);
            nu = sext_bits(st.bits, u);
          } else {
            const u64 mk = shl64(ones(static_cast<u64>(st.bits)), st.lo);
            nv = (ov & ~mk) | (shl64(v, st.lo) & mk);
            nu = (ou & ~mk) | (shl64(u, st.lo) & mk);
          }
          r = {nv & ~nu, nu};
          break;
        }
        default: cannot_compile();
      }
    }
  }

 private:
  const Lib &lib;
  Machine &m;
  u64 here, size;
  std::optional<u64> fixed;
  bool track;
};
}  // namespace detail

// undef: "track", "stop" or a number.
struct Undef {
  bool track = false;
  std::optional<u64> value;
};

inline Result run(const Lib &lib, const Body &ir, Machine &mach, u64 here, u64 size, const Undef &undef) {
  detail::check_ir(lib, ir);
  detail::Run r(lib, mach, here, size, undef.value, undef.track);
  r.body(ir);
  r.res.npc = r.npc ? *r.npc : Val{here + size, 0};
  r.res.trap = r.trap;
  return std::move(r.res);
}

// ---------------------------------------------------------------- the request loop
namespace detail {
[[nodiscard]] inline std::string strip(const std::string &s) {
  size_t a = 0, b = s.size();
  while (a < b && space(s[a])) a++;
  while (b > a && space(s[b - 1])) b--;
  return s.substr(a, b - a);
}

// Python's int(t, base) & M, for the digits Python accepts.
[[nodiscard]] inline u64 parse_int(const std::string &t, int base) {
  auto bad = [&]() -> BadRequest { return BadRequest{"invalid literal for int() with base " + std::to_string(base) + ": '" + t + "'"}; };
  std::string s = strip(t);
  size_t i = 0;
  bool neg = false;
  if (i < s.size() && (s[i] == '+' || s[i] == '-')) neg = s[i++] == '-';
  if (base == 16 && i + 1 < s.size() && s[i] == '0' && (s[i + 1] == 'x' || s[i + 1] == 'X')) {
    i += 2;
    if (i < s.size() && s[i] == '_') i++;
  }
  if (i >= s.size()) throw bad();
  u64 v = 0;
  bool prev_us = true;
  for (; i < s.size(); i++) {
    if (s[i] == '_') {
      if (prev_us) throw bad();
      prev_us = true;
      continue;
    }
    const int d = hexv(s[i]);
    if (d < 0 || d >= base) throw bad();
    v = v * static_cast<u64>(base) + static_cast<u64>(d);
    prev_us = false;
  }
  if (prev_us) throw bad();
  return neg ? u64{0} - v : v;
}
}  // namespace detail

[[nodiscard]] inline u64 num(const std::string &t0) {
  const std::string t = detail::strip(t0);
  if (t.starts_with("-")) return u64{0} - num(t.substr(1));
  if (t.starts_with("0x") || t.starts_with("0X")) return detail::parse_int(t, 16);
  return detail::parse_int(t, 10);
}

[[nodiscard]] inline std::string hx(u64 v, u64 u = 0) {
  char b[48];
  auto one = [](char *p, size_t n, u64 x) { std::snprintf(p, n, "0x%llx", static_cast<unsigned long long>(x)); };
  one(b, sizeof b, v);
  std::string s = b;
  if (u) { one(b, sizeof b, u); s += "/" + std::string(b); }
  return s;
}

namespace detail {
[[nodiscard]] inline std::vector<std::string> split(const std::string &s, char c) {
  std::vector<std::string> out;
  size_t a = 0;
  while (true) {
    const size_t b = s.find(c, a);
    out.push_back(s.substr(a, b == std::string::npos ? std::string::npos : b - a));
    if (b == std::string::npos) return out;
    a = b + 1;
  }
}
[[nodiscard]] inline std::vector<std::string> items(const std::string &f) {
  if (f.empty() || f == "-") return {};
  return split(f, ',');
}
[[nodiscard]] inline std::pair<std::string, std::string> cut(const std::string &s, char c, bool last) {
  const size_t k = last ? s.rfind(c) : s.find(c);
  if (k == std::string::npos) throw BadRequest{"not enough values to unpack (expected 2, got 1)"};
  return {s.substr(0, k), s.substr(k + 1)};
}

inline Machine parse_state(const Lib &lib, const std::string &regs, const std::string &scalars, const std::string &mem) {
  Machine mach(lib);
  for (const auto &it : items(regs)) {
    auto [fi, v] = cut(it, '=', false);
    auto [f, is] = cut(fi, ':', true);
    const u64 i = num(is);
    if (!lib.files.has(f) || i >= mach.R[lib.files.order(f)].size()) throw BadRequest{"no register " + f + ":" + std::to_string(i)};
    mach.R[lib.files.order(f)][i] = {num(v), 0};
  }
  for (const auto &it : items(scalars)) {
    auto [n, v] = cut(it, '=', false);
    if (!lib.scalars.has(n)) throw BadRequest{"no scalar " + n};
    mach.S[lib.scalars.order(n)] = {num(v) & ones(lib.scalars.get(n)), 0};
  }
  for (const auto &it : items(mem)) {
    if (it == "zero") mach.mem.seed.reset();
    else if (it.starts_with("fill:")) mach.mem.seed = num(it.substr(5));
    else {
      auto [as, b] = cut(it, ':', false);
      const u64 a = num(as);
      for (size_t k = 0; k < b.size() / 2; k++) mach.mem.b[a + k] = {static_cast<uint8_t>(parse_int(b.substr(2 * k, 2), 16)), 0};
    }
  }
  return mach;
}

// OK npc trap regs scalars stores loads, each changed item once (docs/SIMULATE.md §2.2).
inline std::string answer_run(const Lib &lib, const Machine &mach, const Machine &start, const Result &res) {
  auto join = [](const std::vector<std::string> &v) {
    if (v.empty()) return std::string("-");
    std::string s;
    for (size_t i = 0; i < v.size(); i++) s += (i ? "," : "") + v[i];
    return s;
  };
  std::vector<std::string> regs, sts, stores, loads;
  for (size_t f = 0; f < lib.files.size(); f++)
    for (size_t i = 0; i < mach.R[f].size(); i++)
      if (mach.R[f][i] != start.R[f][i]) regs.push_back(lib.files.names[f] + ":" + std::to_string(i) + "=" + hx(mach.R[f][i].first, mach.R[f][i].second));
  for (size_t k = 0; k < lib.scalars.size(); k++)
    if (mach.S[k] != start.S[k]) sts.push_back(lib.scalars.names[k] + "=" + hx(mach.S[k].first, mach.S[k].second));
  for (auto &[n, a, v, u] : res.stores) stores.push_back(std::to_string(n) + "@" + hx(a) + "=" + hx(v, u));
  for (auto &[n, a] : res.loads) loads.push_back(std::to_string(n) + "@" + hx(a));
  return "OK\t" + hx(res.npc.first, res.npc.second) + "\t" + (res.trap ? *res.trap : "-") + "\t" + join(regs) + "\t" + join(sts) + "\t" +
         join(stores) + "\t" + join(loads);
}

struct Bound {
  const Meaning *m = nullptr;
  Body ir;
};
inline Bound bound(const Lib &lib, const std::string &kind, u64 pc, const std::string &stmt) {
  auto found = lib.find(stmt, kind == "p");
  if (!found) return {};
  return {found->first, lib.bind(*found->first, found->second, pc)};
}
}  // namespace detail

// One request line -> the answer lines.
inline std::vector<std::string> request(const Lib &lib, const std::string &line) {
  using namespace detail;
  const auto f = split(line, '\t');
  try {
    if (f[0] == "IR" && f.size() == 4) {
      auto b = bound(lib, f[1], num(f[2]), f[3]);
      if (!b.m) return {"NONE"};
      return {"OK\t" + b.m->where + "\t" + ir_repr(b.ir)};
    }
    if (f[0] == "RUN" && f.size() == 9) {
      const u64 pc = num(f[2]), size = num(f[3]);
      Undef undef;
      if (f[4] == "track") undef.track = true;
      else if (f[4] != "stop") undef.value = num(f[4]);
      Machine mach = parse_state(lib, f[5], f[6], f[7]);
      auto b = bound(lib, f[1], pc, f[8]);
      if (!b.m) return {"NONE"};
      const Machine start = mach;
      Result res;
      try {
        res = run(lib, b.ir, mach, pc, size, undef);
      } catch (const Fault &e) {
        return {"FAULT\t" + e.msg};
      }
      return {answer_run(lib, mach, start, res)};
    }
    if (f[0] == "SMT" && f.size() == 5) {
      const u64 pc = num(f[2]);
      auto b = bound(lib, f[1], pc, f[4]);
      if (!b.m) return {"NONE"};
      auto lines = smt::export_lines(lib, b.ir, pc, num(f[3]), f[4], b.m->where);
      std::vector<std::string> out = {"OK\t" + std::to_string(lines.size())};
      out.insert(out.end(), lines.begin(), lines.end());
      return out;
    }
  } catch (const MeansError &e) {
    return {"ERR\t" + e.msg};
  } catch (const BadRequest &e) {
    return {"BAD\t" + e.msg};
  }
  return {"BAD\tunknown request"};
}

inline void serve(const Lib &lib, std::istream &in, std::ostream &out) {
  std::string line;
  while (std::getline(in, line)) {
    if (!line.empty() && line.back() == '\r') line.pop_back();
    if (line.empty()) continue;
    std::string s;
    for (const auto &l : request(lib, line)) s += l + "\n";
    out << s << std::flush;
  }
}

inline constexpr std::string_view usage =
    "usage: fiat --meanings LIB[,LIB...]                       requests on stdin (docs/SIMULATE.md)\n"
    "       fiat --meanings LIB[,LIB...] --smt STATEMENT [PC [SIZE]] [--portable]   SMT-LIB2 on stdout\n";

// argv: the arguments after --meanings.
inline int main(const std::vector<std::string> &argv) {
  if (argv.empty()) { std::cerr << usage; return 2; }
  std::optional<Lib> lib;
  try {
    lib.emplace(detail::split(argv[0], ','));
  } catch (const MeansError &e) {
    std::cout << "ERR\t" << e.msg << "\n";
    return 1;
  }
  const std::vector<std::string> rest(argv.begin() + 1, argv.end());
  if (rest.empty()) {
    std::cout << "READY\n" << std::flush;
    serve(*lib, std::cin, std::cout);
    return 0;
  }
  if (rest[0] == "--smt" && rest.size() >= 2) {
    const bool portable = std::find(rest.begin(), rest.end(), "--portable") != rest.end();
    std::vector<std::string> pos;
    for (size_t i = 2; i < rest.size(); i++)
      if (rest[i] != "--portable") pos.push_back(rest[i]);
    const std::string pc = pos.empty() ? "0" : pos[0], size = pos.size() > 1 ? pos[1] : "4";
    auto ans = request(*lib, std::string(portable ? "SMT\tp\t" : "SMT\tn\t") + pc + "\t" + size + "\t" + rest[1]);
    if (ans[0].starts_with("OK")) {
      std::string s;
      for (size_t i = 1; i < ans.size(); i++) s += ans[i] + "\n";
      std::cout << s;
      return 0;
    }
    std::cerr << "fiat: " << ans[0] << "\n";
    return 1;
  }
  std::cerr << usage;
  return 2;
}

}  // namespace fiat::meanings
