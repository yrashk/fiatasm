// fiat/ieee754.hpp – IEEE 754 binary32 and binary64 for meanings (SPEC 15, docs/SIMULATE.md §5):
// exact, never the host FPU. Mirrors ports/python/fiat/ieee754.py (itself a mirror of tools/fm/ieee.c),
// operation for operation: the same value and flags for every 64-bit argument, garbage above the
// format width included, and the same error messages.
//
// Layer: port L5, below fiat/meanings.hpp. Header-only, standard library only.
// A positive magnitude is exact (Mag: N 2^E, A/B 2^E or sqrt(A 2^E)) over Big, a small unsigned
// bignum; round_to rounds it once in RISC-V mode RM (0 RNE, 1 RTZ, 2 RDN, 3 RUP, 4 RMM), detecting
// tininess after rounding. Flags are RISC-V's: NV 16, DZ 8, OF 4, UF 2, NX 1.
// Errors: MeansError with fiatm's message (also the error type of fiat/meanings.hpp).
#pragma once
#include <algorithm>
#include <bit>
#include <cstdint>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace fiat::meanings {

using u64 = uint64_t;
inline constexpr u64 M = ~u64{0};

// An error with fiatm's message (fm_error()).
struct MeansError {
  std::string msg;
};

// ------------------------------------------------------------------ unsigned bignum
// Little-endian 32-bit limbs, no leading zero limbs (zero is empty).
struct Big {
  std::vector<uint32_t> d;
  Big() = default;
  Big(u64 v) {  // NOLINT: implicit from a machine word
    while (v) { d.push_back(static_cast<uint32_t>(v)); v >>= 32; }
  }
  void trim() { while (!d.empty() && !d.back()) d.pop_back(); }
  [[nodiscard]] bool zero() const { return d.empty(); }
  [[nodiscard]] size_t bits() const { return d.empty() ? 0 : 32 * (d.size() - 1) + (32 - static_cast<size_t>(std::countl_zero(d.back()))); }
  [[nodiscard]] bool bit(size_t i) const { const size_t w = i / 32; return w < d.size() && (d[w] >> (i % 32)) & 1; }
  // Any of bits [0, n) set.
  [[nodiscard]] bool low_any(size_t n) const {
    for (size_t w = 0; w < d.size() && w * 32 < n; w++) {
      const size_t k = std::min<size_t>(32, n - w * 32);
      const uint32_t m = k == 32 ? ~0u : (1u << k) - 1;
      if (d[w] & m) return true;
    }
    return false;
  }
  [[nodiscard]] u64 low64() const { return (d.size() > 0 ? d[0] : 0) | (d.size() > 1 ? u64{d[1]} << 32 : 0); }
};

[[nodiscard]] inline int cmp(const Big &a, const Big &b) {
  if (a.d.size() != b.d.size()) return a.d.size() < b.d.size() ? -1 : 1;
  for (size_t i = a.d.size(); i-- > 0;)
    if (a.d[i] != b.d[i]) return a.d[i] < b.d[i] ? -1 : 1;
  return 0;
}
[[nodiscard]] inline Big add(const Big &a, const Big &b) {
  Big r;
  u64 c = 0;
  for (size_t i = 0; i < std::max(a.d.size(), b.d.size()) || c; i++) {
    c += (i < a.d.size() ? a.d[i] : 0) + u64{i < b.d.size() ? b.d[i] : 0u};
    r.d.push_back(static_cast<uint32_t>(c));
    c >>= 32;
  }
  r.trim();
  return r;
}
// a - b, a >= b.
[[nodiscard]] inline Big sub(const Big &a, const Big &b) {
  Big r;
  int64_t br = 0;
  for (size_t i = 0; i < a.d.size(); i++) {
    int64_t x = int64_t{a.d[i]} - (i < b.d.size() ? int64_t{b.d[i]} : 0) - br;
    br = x < 0;
    if (x < 0) x += int64_t{1} << 32;
    r.d.push_back(static_cast<uint32_t>(x));
  }
  r.trim();
  return r;
}
[[nodiscard]] inline Big mul(const Big &a, const Big &b) {
  Big r;
  if (a.zero() || b.zero()) return r;
  r.d.assign(a.d.size() + b.d.size(), 0);
  for (size_t i = 0; i < a.d.size(); i++) {
    u64 c = 0;
    for (size_t j = 0; j < b.d.size(); j++) {
      c += u64{a.d[i]} * b.d[j] + r.d[i + j];
      r.d[i + j] = static_cast<uint32_t>(c);
      c >>= 32;
    }
    for (size_t k = i + b.d.size(); c; k++) { c += r.d[k]; r.d[k] = static_cast<uint32_t>(c); c >>= 32; }
  }
  r.trim();
  return r;
}
[[nodiscard]] inline Big shl(const Big &a, size_t s) {
  if (a.zero()) return a;
  Big r;
  const size_t w = s / 32, b = s % 32;
  r.d.assign(w, 0);
  uint32_t carry = 0;
  for (uint32_t x : a.d) {
    r.d.push_back(b ? (x << b) | carry : x);
    carry = b ? x >> (32 - b) : 0;
  }
  if (carry) r.d.push_back(carry);
  r.trim();
  return r;
}
[[nodiscard]] inline Big shr(const Big &a, size_t s) {
  const size_t w = s / 32, b = s % 32;
  Big r;
  if (w >= a.d.size()) return r;
  for (size_t i = w; i < a.d.size(); i++) {
    const u64 lo = a.d[i], hi = i + 1 < a.d.size() ? a.d[i + 1] : 0;
    r.d.push_back(static_cast<uint32_t>(((hi << 32) | lo) >> b));
  }
  r.trim();
  return r;
}
// q = a / b, r = a % b, b nonzero.
inline void divmod(const Big &a, const Big &b, Big &q, Big &r) {
  q = Big{};
  r = Big{};
  const size_t n = a.bits();
  q.d.assign((n + 31) / 32, 0);
  for (size_t i = n; i-- > 0;) {
    r = shl(r, 1);
    if (a.bit(i)) { if (r.d.empty()) r.d.push_back(1); else r.d[0] |= 1; }
    if (cmp(r, b) >= 0) { r = sub(r, b); q.d[i / 32] |= 1u << (i % 32); }
  }
  q.trim();
}
[[nodiscard]] inline Big isqrt(const Big &n) {
  if (n.zero()) return n;
  Big x = shl(Big{1}, (n.bits() + 1) / 2 + 1), q, r;
  while (true) {
    divmod(n, x, q, r);
    Big y = shr(add(x, q), 1);
    if (cmp(y, x) >= 0) return x;
    x = std::move(y);
  }
}

namespace ieee {

inline constexpr int NV = 16, DZ = 8, OF = 4, UF = 2, NX = 1;

struct Fmt { int W, e, p, bias; };
inline constexpr Fmt F32{32, 8, 24, 127}, F64{64, 11, 53, 1023};

// 2^n mod 2^64.
[[nodiscard]] constexpr u64 pw(u64 n) { return n < 64 ? u64{1} << n : 0; }
[[nodiscard]] constexpr u64 canon(u64 f) { return f == 32 ? 0x7FC00000 : 0x7FF8000000000000; }
[[nodiscard]] constexpr u64 pack(const Fmt &F, u64 s, u64 ex, u64 fr) { return (s << (F.W - 1)) | (ex << (F.p - 1)) | fr; }
[[nodiscard]] constexpr u64 inf(const Fmt &F, u64 s) { return pack(F, s, pw(F.e) - 1, 0); }
[[nodiscard]] constexpr u64 zero(const Fmt &F, u64 s) { return pack(F, s, 0, 0); }

struct Fields { u64 s, ex, fr; };
[[nodiscard]] constexpr Fields fields(const Fmt &F, u64 x) {
  if (F.W == 32) x &= 0xFFFFFFFF;
  return {x >> (F.W - 1), (x >> (F.p - 1)) & (pw(F.e) - 1), x & (pw(F.p - 1) - 1)};
}
[[nodiscard]] constexpr bool isnan(const Fmt &F, u64 x) { auto f = fields(F, x); return f.ex == pw(F.e) - 1 && f.fr != 0; }
[[nodiscard]] constexpr bool issnan(const Fmt &F, u64 x) { auto f = fields(F, x); return f.ex == pw(F.e) - 1 && f.fr != 0 && !((f.fr >> (F.p - 2)) & 1); }

// nan (s: signalling) | inf (s: sign) | num: (-1)^s m 2^e.
struct Un { enum { Nan, Inf, Num } kind; u64 s; u64 m; int64_t e; };
[[nodiscard]] constexpr Un unpack(const Fmt &F, u64 x) {
  auto [s, ex, fr] = fields(F, x);
  if (ex == pw(F.e) - 1) return fr ? Un{Un::Nan, u64{!((fr >> (F.p - 2)) & 1)}, 0, 0} : Un{Un::Inf, s, 0, 0};
  if (ex == 0) return {Un::Num, s, fr, int64_t{1} - F.bias - (F.p - 1)};
  return {Un::Num, s, fr | pw(F.p - 1), static_cast<int64_t>(ex) - F.bias - (F.p - 1)};
}

// ---------------------------------------------------------------- exact magnitudes
// q: A 2^E; d: A / B 2^E; s: sqrt(A 2^E).
struct Mag { char k; Big A, B; int64_t E; };

[[nodiscard]] constexpr int64_t floordiv2(int64_t x) { return x >= 0 ? x / 2 : -((-x + 1) / 2); }
[[nodiscard]] inline int64_t log2floor(const Mag &x) {
  if (x.k == 'q') return static_cast<int64_t>(x.A.bits()) - 1 + x.E;
  if (x.k == 's') return floordiv2(static_cast<int64_t>(x.A.bits()) - 1 + x.E);
  int64_t t = static_cast<int64_t>(x.A.bits()) - static_cast<int64_t>(x.B.bits());
  if (t >= 0 ? cmp(x.A, shl(x.B, static_cast<size_t>(t))) < 0 : cmp(shl(x.A, static_cast<size_t>(-t)), x.B) < 0) t--;
  return t + x.E;
}

// x / 2^k: floor mod 2^64, sign of (fraction - 1/2), exact.
struct Scaled { u64 fl; int h; bool exact; };
[[nodiscard]] inline Scaled scaled(const Mag &x, int64_t k) {
  if (x.k == 'q') {
    const int64_t s = x.E - k;
    if (s >= 0) return {s >= 64 ? 0 : shl(x.A, static_cast<size_t>(s)).low64(), -1, true};
    const size_t r = static_cast<size_t>(-s);
    const bool half = x.A.bit(r - 1), st = x.A.low_any(r - 1);
    return {shr(x.A, r).low64(), half ? int{st} : -1, !half && !st};
  }
  if (x.k == 'd') {
    const int64_t s = x.E - k;
    Big num, den, q, r;
    if (s >= 0) { num = shl(x.A, static_cast<size_t>(s)); den = x.B; }
    else if (-s >= 64) return {0, -1, false};
    else { num = x.A; den = shl(x.B, static_cast<size_t>(-s)); }
    divmod(num, den, q, r);
    return {q.low64(), cmp(shl(r, 1), den), r.zero()};
  }
  const int64_t s = x.E - 2 * k, t = -s;
  Big T;
  bool frac = false;
  if (s >= 0) T = shl(x.A, static_cast<size_t>(s));
  else {
    T = t < 64 ? shr(x.A, static_cast<size_t>(t)) : Big{};
    frac = t < 64 ? x.A.low_any(static_cast<size_t>(t)) : !x.A.zero();
  }
  const Big r = isqrt(T);
  const bool exact = !frac && cmp(T, mul(r, r)) == 0;
  const Big r2 = add(shl(r, 1), Big{1}), rhs = mul(r2, r2);
  int h;
  if (s >= 0) h = cmp(shl(T, 2), rhs);
  else if (t >= 60) h = -1;
  else h = cmp(shl(x.A, 2), shl(rhs, static_cast<size_t>(t)));
  return {r.low64(), h, exact};
}

[[nodiscard]] inline u64 rnd(u64 fl, int h, bool exact, u64 s, u64 rm) {
  if (exact) return 0;
  switch (rm) {
    case 0: return h > 0 || (h == 0 && (fl & 1));
    case 1: return 0;
    case 2: return s;
    case 3: return 1 - s;
    case 4: return h >= 0;
    default: throw MeansError{"ieee: rounding mode " + std::to_string(rm)};
  }
}

struct VF { u64 v; u64 fl; };

// Round sign s and exact positive magnitude x to format F.
[[nodiscard]] inline VF round_to(const Fmt &F, u64 s, const Mag &x, u64 rm) {
  const int64_t p = F.p, emin = 1 - F.bias, emax = F.bias;
  const int64_t lg = log2floor(x);
  auto sc = scaled(x, lg - (p - 1));
  u64 m = sc.fl + rnd(sc.fl, sc.h, sc.exact, s, rm);
  const bool tiny = lg + static_cast<int64_t>(m >> p) < emin;
  int64_t k = std::max(lg, emin) - (p - 1);
  sc = scaled(x, k);
  m = sc.fl + rnd(sc.fl, sc.h, sc.exact, s, rm);
  u64 flags = sc.exact ? 0 : NX;
  if (tiny && !sc.exact) flags |= UF;
  if (m >> p) { m >>= 1; k++; }
  if (m == 0) return {zero(F, s), flags};
  if (m >> (p - 1)) {
    const int64_t ue = k + p - 1;
    if (ue > emax) {
      const bool big = rm == 0 || rm == 4 || (rm == 2 && s) || (rm == 3 && !s);
      return {big ? inf(F, s) : pack(F, s, pw(F.e) - 2, pw(p - 1) - 1), OF | NX};
    }
    return {pack(F, s, static_cast<u64>(ue + F.bias), m - pw(p - 1)), flags};
  }
  return {pack(F, s, 0, m), flags};
}

// (-1)^sx X 2^ex + (-1)^sy Y 2^ey: the sign and q magnitude (zero A when the sum is zero).
[[nodiscard]] inline std::pair<u64, Mag> dsum(u64 sx, const Big &X, int64_t ex, u64 sy, const Big &Y, int64_t ey) {
  const int64_t e0 = std::min(ex, ey);
  Big a = shl(X, static_cast<size_t>(ex - e0)), b = shl(Y, static_cast<size_t>(ey - e0));
  if (sx == sy) return {sx, Mag{'q', add(a, b), {}, e0}};
  if (cmp(a, b) >= 0) return {sx, Mag{'q', sub(a, b), {}, e0}};
  return {sy, Mag{'q', sub(b, a), {}, e0}};
}

// A float magnitude m 2^E at 2^0: floor, half sign, exact.
struct Scaled0 { Big fl; int h; bool exact; };
[[nodiscard]] inline Scaled0 scaled0(u64 Mn, int64_t E) {
  if (E >= 0) return {shl(Big{Mn}, static_cast<size_t>(E)), -1, true};
  const u64 r = static_cast<u64>(-E);
  const u64 fl = r < 64 ? Mn >> r : 0;
  const bool half = r - 1 < 64 ? (Mn >> (r - 1)) & 1 : false;
  const bool st = r - 1 >= 64 ? Mn != 0 : (Mn & (pw(r - 1) - 1)) != 0;
  return {Big{fl}, half ? int{st} : -1, !half && !st};
}

// ---------------------------------------------------------------- operations
[[nodiscard]] inline VF fadd(const Fmt &F, u64 a, u64 b, u64 rm) {
  const Un A = unpack(F, a), B = unpack(F, b);
  if (A.kind == Un::Nan || B.kind == Un::Nan)
    return {canon(F.W), u64((A.kind == Un::Nan && A.s) || (B.kind == Un::Nan && B.s) ? NV : 0)};
  if (A.kind == Un::Inf && B.kind == Un::Inf) return A.s == B.s ? VF{inf(F, A.s), 0} : VF{canon(F.W), NV};
  if (A.kind == Un::Inf || B.kind == Un::Inf) return {inf(F, A.kind == Un::Inf ? A.s : B.s), 0};
  auto [sg, m] = dsum(A.s, Big{A.m}, A.e, B.s, Big{B.m}, B.e);
  if (m.A.zero()) return {zero(F, A.s == B.s && A.m == 0 && B.m == 0 ? A.s : u64{rm == 2}), 0};
  return round_to(F, sg, m, rm);
}

[[nodiscard]] inline VF fmul(const Fmt &F, u64 a, u64 b, u64 rm) {
  const Un A = unpack(F, a), B = unpack(F, b);
  if (A.kind == Un::Nan || B.kind == Un::Nan)
    return {canon(F.W), u64((A.kind == Un::Nan && A.s) || (B.kind == Un::Nan && B.s) ? NV : 0)};
  const u64 s = A.s ^ B.s;
  if (A.kind == Un::Inf || B.kind == Un::Inf) {
    if ((A.kind == Un::Num && A.m == 0) || (B.kind == Un::Num && B.m == 0)) return {canon(F.W), NV};
    return {inf(F, s), 0};
  }
  if (A.m == 0 || B.m == 0) return {zero(F, s), 0};
  return round_to(F, s, Mag{'q', mul(Big{A.m}, Big{B.m}), {}, A.e + B.e}, rm);
}

[[nodiscard]] inline VF fdiv(const Fmt &F, u64 a, u64 b, u64 rm) {
  const Un A = unpack(F, a), B = unpack(F, b);
  if (A.kind == Un::Nan || B.kind == Un::Nan)
    return {canon(F.W), u64((A.kind == Un::Nan && A.s) || (B.kind == Un::Nan && B.s) ? NV : 0)};
  const u64 s = A.s ^ B.s;
  if (A.kind == Un::Inf) return B.kind == Un::Inf ? VF{canon(F.W), NV} : VF{inf(F, s), 0};
  if (B.kind == Un::Inf) return {zero(F, s), 0};
  if (B.m == 0) return A.m == 0 ? VF{canon(F.W), NV} : VF{inf(F, s), DZ};
  if (A.m == 0) return {zero(F, s), 0};
  return round_to(F, s, Mag{'d', Big{A.m}, Big{B.m}, A.e - B.e}, rm);
}

[[nodiscard]] inline VF fsqrt(const Fmt &F, u64 a, u64 rm) {
  const Un A = unpack(F, a);
  if (A.kind == Un::Nan) return {canon(F.W), u64(A.s ? NV : 0)};
  if (A.kind == Un::Inf) return A.s ? VF{canon(F.W), NV} : VF{a, 0};  // the operand as given, unmasked
  if (A.m == 0) return {a, 0};
  if (A.s) return {canon(F.W), NV};
  return round_to(F, 0, Mag{'s', Big{A.m}, {}, A.e}, rm);
}

[[nodiscard]] inline VF fma(const Fmt &F, u64 a, u64 b, u64 c, u64 rm) {
  const Un A = unpack(F, a), B = unpack(F, b), C = unpack(F, c);
  const bool zi = (A.kind == Un::Inf && B.kind == Un::Num && B.m == 0) || (B.kind == Un::Inf && A.kind == Un::Num && A.m == 0);
  if (A.kind == Un::Nan || B.kind == Un::Nan || C.kind == Un::Nan) {
    const bool sig = (A.kind == Un::Nan && A.s) || (B.kind == Un::Nan && B.s) || (C.kind == Un::Nan && C.s);
    return {canon(F.W), u64(sig || zi ? NV : 0)};
  }
  if (zi) return {canon(F.W), NV};
  const u64 ps = A.s ^ B.s;
  if (A.kind == Un::Inf || B.kind == Un::Inf) {
    if (C.kind == Un::Inf && C.s != ps) return {canon(F.W), NV};
    return {inf(F, ps), 0};
  }
  if (C.kind == Un::Inf) return {inf(F, C.s), 0};
  const Big prod = mul(Big{A.m}, Big{B.m});
  auto [sg, m] = dsum(ps, prod, A.e + B.e, C.s, Big{C.m}, C.e);
  if (m.A.zero()) return {zero(F, ps == C.s && prod.zero() && C.m == 0 ? ps : u64{rm == 2}), 0};
  return round_to(F, sg, m, rm);
}

[[nodiscard]] inline VF to_int(const Fmt &F, u64 a, u64 bits, u64 sgn, u64 rm) {
  if (sgn && bits == 0) throw MeansError{"ieee: negative shift count"};
  const u64 mask = pw(bits) - 1;
  const u64 lo = sgn ? u64{0} - pw(bits - 1) : 0;
  const u64 hi = sgn ? pw(bits - 1) - 1 : mask;
  const Un A = unpack(F, a);
  if (A.kind == Un::Nan) return {hi & mask, NV};
  if (A.kind == Un::Inf) return {(A.s ? lo : hi) & mask, NV};
  auto [m, h, exact] = scaled0(A.m, A.e);
  m = add(m, Big{rnd(m.low64(), h, exact, A.s, rm)});
  if (A.s && !m.zero()) {
    const u64 bl = m.bits();
    if (!sgn || bl > bits || (bl == bits && m.low_any(static_cast<size_t>(bits - 1)))) return {lo & mask, NV};
  } else if (u64{m.bits()} > (sgn ? bits - 1 : bits)) {
    return {hi & mask, NV};
  }
  const u64 low = m.low64();
  return {(A.s ? u64{0} - low : low) & mask, u64(exact ? 0 : NX)};
}

[[nodiscard]] inline VF round_int(const Fmt &F, u64 a, u64 rm) {
  const Un A = unpack(F, a);
  if (A.kind == Un::Nan) return {a | pw(F.p - 2), u64(A.s ? NV : 0)};  // not masked
  if (A.kind == Un::Inf || A.m == 0) return {a, 0};
  auto [m, h, exact] = scaled0(A.m, A.e);
  m = add(m, Big{rnd(m.low64(), h, exact, A.s, rm)});
  const u64 fl = exact ? 0 : NX;
  if (m.zero()) return {zero(F, A.s), fl};
  return {round_to(F, A.s, Mag{'q', m, {}, 0}, 0).v, fl};
}

[[nodiscard]] inline VF jcvt(u64 a) {
  const Fmt &F = F64;
  const Un A = unpack(F, a);
  if (A.kind != Un::Num) return {0, NV};
  const u64 s = A.s, Mn = A.m;
  auto sc = scaled0(Mn, A.e);
  const size_t bl = sc.fl.bits();
  const u64 low = sc.fl.low64();
  const bool ok = sc.exact && (s ? (bl <= 31 || (bl == 32 && low == u64{1} << 31)) : bl <= 31) &&
                  !(sc.fl.zero() && s && Mn != 0) && !(s && Mn == 0);
  return {(((s ? u64{0} - low : low) & 0xFFFFFFFF) | (u64{ok} << 32)), u64(ok ? 0 : NX)};
}

[[nodiscard]] inline VF from_int(const Fmt &F, u64 v, u64 bits, u64 sgn, u64 rm) {
  v &= pw(bits) - 1;
  u64 neg = 0;
  if (sgn) {
    if (bits == 0) throw MeansError{"ieee: negative shift count"};
    if (bits <= 64 && (v >> (bits - 1))) { neg = 1; v = pw(bits) - v; }
  }
  if (v == 0) return {zero(F, 0), 0};
  return round_to(F, neg, Mag{'q', Big{v}, {}, 0}, rm);
}

[[nodiscard]] inline const Fmt &getfmt(u64 f) {
  if (f == 32) return F32;
  if (f == 64) return F64;
  throw MeansError{"ieee: format " + std::to_string(f)};
}

[[nodiscard]] inline VF convert(u64 to, u64 frm, u64 a, u64 rm) {
  const Fmt &R = getfmt(frm);
  const Un A = unpack(R, a);
  if (A.kind == Un::Nan) return {canon(to), u64(A.s ? NV : 0)};
  const Fmt &T = getfmt(to);
  if (A.kind == Un::Inf) return {inf(T, A.s), 0};
  if (A.m == 0) return {zero(T, A.s), 0};
  return round_to(T, A.s, Mag{'q', Big{A.m}, {}, A.e}, rm);
}

// -1, 0, 1, or 2 when unordered.
[[nodiscard]] inline int compare(const Fmt &F, u64 a, u64 b) {
  if (isnan(F, a) || isnan(F, b)) return 2;
  const Fields A = fields(F, a), B = fields(F, b);
  int64_t x = static_cast<int64_t>((A.ex << (F.p - 1)) | A.fr), y = static_cast<int64_t>((B.ex << (F.p - 1)) | B.fr);
  if (A.s) x = -x;
  if (B.s) y = -y;
  return (x > y) - (x < y);
}

[[nodiscard]] inline VF minmax(const Fmt &F, u64 a, u64 b, bool want_max) {
  const bool na = isnan(F, a), nb = isnan(F, b);
  const u64 fl = issnan(F, a) || issnan(F, b) ? NV : 0;
  if (na && nb) return {canon(F.W), fl};
  if (na || nb) return {na ? b : a, fl};
  const int c = compare(F, a, b);
  if (c == 0) {
    const u64 sa = (a >> (F.W - 1)) & 1, sb = (b >> (F.W - 1)) & 1;
    return {(want_max ? sa <= sb : sa >= sb) ? a : b, fl};
  }
  return {(c > 0) == want_max ? a : b, fl};
}

[[nodiscard]] inline u64 classify(const Fmt &F, u64 a) {
  const Un A = unpack(F, a);
  const Fields f = fields(F, a);
  if (A.kind == Un::Nan) return A.s ? 1 << 8 : 1 << 9;
  if (A.kind == Un::Inf) return f.s ? 1 << 0 : 1 << 7;
  if (A.m == 0) return f.s ? 1 << 3 : 1 << 4;
  if (f.ex == 0) return f.s ? 1 << 2 : 1 << 5;
  return f.s ? 1 << 1 : 1 << 6;
}

[[nodiscard]] inline VF prop(const Fmt &F, u64 a, u64 b) {
  const u64 m = pw(F.W) - 1, q = pw(F.p - 2);
  if (issnan(F, a)) return {(a | q) & m, NV};
  if (issnan(F, b)) return {(b | q) & m, NV};
  if (isnan(F, a)) return {a & m, 0};
  if (isnan(F, b)) return {b & m, 0};
  return {canon(F.W), 0};
}

// The arity of a floating-point builtin, -1 if name is none.
[[nodiscard]] inline int arity(std::string_view name) {
  static constexpr std::pair<std::string_view, int> ops[] = {
      {"fadd", 4}, {"fsub", 4}, {"fmul", 4}, {"fdiv", 4}, {"fsqrt", 3}, {"fma", 5}, {"f2i", 5}, {"i2f", 5}, {"f2f", 4},
      {"feq", 3}, {"flt", 3}, {"fle", 3}, {"fmin", 3}, {"fmax", 3}, {"fclass", 2}, {"fprop", 3}, {"fisnan", 2},
      {"fissnan", 2}, {"frint", 3}, {"fjcvt", 2}, {"fbox", 2}, {"funbox", 2}};
  for (auto &[n, k] : ops)
    if (n == name) return k;
  return -1;
}

// fm_ieee_call: the value, or the flags when exc.
[[nodiscard]] inline u64 call(const std::string &name, bool exc, const std::vector<u64> &x) {
  const std::string pre = exc ? "fexc." : "";
  const int n = arity(name);
  if (n < 0) throw MeansError{"ieee: unknown operation " + pre + name};
  if (x.size() != static_cast<size_t>(n)) throw MeansError{"ieee: " + pre + name + " takes " + std::to_string(n) + " arguments"};
  if (name != "f2f" && x[0] != 32 && x[0] != 64) throw MeansError{"ieee: " + pre + name + ": format " + std::to_string(x[0])};
  const Fmt &F = x[0] == 32 ? F32 : F64;
  VF r{0, 0};
  if (name == "fadd") r = fadd(F, x[1], x[2], x[3]);
  else if (name == "fsub") r = fadd(F, x[1], x[2] ^ pw(F.W - 1), x[3]);
  else if (name == "fmul") r = fmul(F, x[1], x[2], x[3]);
  else if (name == "fdiv") r = fdiv(F, x[1], x[2], x[3]);
  else if (name == "fsqrt") r = fsqrt(F, x[1], x[2]);
  else if (name == "fma") r = fma(F, x[1], x[2], x[3], x[4]);
  else if (name == "f2i") r = to_int(F, x[1], x[2], x[3], x[4]);
  else if (name == "i2f") r = from_int(F, x[1], x[2], x[3], x[4]);
  else if (name == "f2f") r = convert(x[0], x[1], x[2], x[3]);
  else if (name == "feq" || name == "flt" || name == "fle") {
    const int c = compare(F, x[1], x[2]);
    if (name == "feq") r = {u64{c == 0}, u64(issnan(F, x[1]) || issnan(F, x[2]) ? NV : 0)};
    else if (name == "flt") r = {u64{c == -1}, u64(c == 2 ? NV : 0)};
    else r = {u64{c != 2 && c <= 0}, u64(c == 2 ? NV : 0)};
  } else if (name == "fmin" || name == "fmax") r = minmax(F, x[1], x[2], name == "fmax");
  else if (name == "fclass") r = {classify(F, x[1]), 0};
  else if (name == "fprop") r = prop(F, x[1], x[2]);
  else if (name == "fisnan") r = {u64{isnan(F, x[1])}, 0};
  else if (name == "fissnan") r = {u64{issnan(F, x[1])}, 0};
  else if (name == "frint") r = round_int(F, x[1], x[2]);
  else if (name == "fjcvt") r = jcvt(x[1]);
  else if (name == "fbox") r = {F.W == 32 ? (x[1] & 0xFFFFFFFF) | 0xFFFFFFFF00000000 : x[1], 0};
  else r = {F.W == 64 ? x[1] : (x[1] >> 32) == 0xFFFFFFFF ? x[1] & 0xFFFFFFFF : 0x7FC00000, 0};
  return exc ? r.fl : r.v;
}

}  // namespace ieee
}  // namespace fiat::meanings
