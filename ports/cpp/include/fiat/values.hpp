// fiat/values.hpp – values (SPEC 6): unknown, a wrapping int64 or bytes, with a class.
//
// Layer: L2. Every integer is two's-complement 64-bit and wraps; division truncates toward zero
// and `>>` is arithmetic (docs/PORTS.md). addr counts how many positions an integer carries
// (a label is 1, a label difference 0), so label + label is not an address.
#pragma once
#include <fiat/core.hpp>

namespace fiat {

struct Val {
  enum class Kind : uint8_t { Unknown, Int, Bytes };
  Kind kind = Kind::Unknown;
  int64_t addr = 0, v = 0;   // Bytes: v is the length
  SharedStr b;
  SymId cls;

  [[nodiscard]] bool known() const { return kind != Kind::Unknown; }
  [[nodiscard]] bool is_int() const { return kind == Kind::Int; }
  [[nodiscard]] bool is_bytes() const { return kind == Kind::Bytes; }
  bool operator==(const Val &o) const {
    return kind == o.kind && addr == o.addr && v == o.v && cls == o.cls && (kind != Kind::Bytes || b == o.b || *b == *o.b);
  }
};
[[nodiscard]] inline Val int_val(int64_t v, int64_t addr = 0) { return {Val::Kind::Int, addr, v, nullptr, {}}; }
[[nodiscard]] inline Val bytes_val(SharedStr b) { auto n = static_cast<int64_t>(b->size()); return {Val::Kind::Bytes, 0, n, std::move(b), {}}; }
[[nodiscard]] inline Val nocls(Val a) { a.cls = {}; return a; }

[[nodiscard]] constexpr int64_t wrap_add(int64_t a, int64_t b) { return static_cast<int64_t>(static_cast<uint64_t>(a) + static_cast<uint64_t>(b)); }
[[nodiscard]] constexpr int64_t wrap_sub(int64_t a, int64_t b) { return static_cast<int64_t>(static_cast<uint64_t>(a) - static_cast<uint64_t>(b)); }
[[nodiscard]] constexpr int64_t wrap_mul(int64_t a, int64_t b) { return static_cast<int64_t>(static_cast<uint64_t>(a) * static_cast<uint64_t>(b)); }
[[nodiscard]] constexpr int64_t wrap_shl(int64_t a, int64_t n) { return static_cast<int64_t>(static_cast<uint64_t>(a) << n); }
static_assert(wrap_add(INT64_MAX, 1) == INT64_MIN && wrap_sub(0, INT64_MIN) == INT64_MIN && wrap_shl(1, 63) == INT64_MIN);

}  // namespace fiat
