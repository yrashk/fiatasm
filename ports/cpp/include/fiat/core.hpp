// fiat/core.hpp – foundations of the C++20 port: strong ids, id-indexed tables, locations,
// errors and the file device (docs/PORTS.md). Header-only, standard library only.
//
// Layer: below L0; every other header includes this one.
// Invariants: an id is an index into exactly one table, typed by its tag, -1 when absent;
// all file reads go through one injectable Reader; fatal errors are Die, collected
// diagnostics are Diagnostics, both exceptions (fiat0 prints "fiat: " and exits 1).
#pragma once
#include <concepts>
#include <cstddef>
#include <cstdint>
#include <fstream>
#include <functional>
#include <memory>
#include <optional>
#include <ranges>
#include <sstream>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace fiat {

// ------------------------------------------------------------------ strong ids
template <class Tag> struct Ident {
  int32_t v = -1;
  [[nodiscard]] static constexpr Ident from(size_t i) { return Ident{static_cast<int32_t>(i)}; }
  [[nodiscard]] constexpr size_t index() const { return static_cast<size_t>(v); }
  constexpr explicit operator bool() const { return v >= 0; }
  constexpr bool operator==(const Ident &) const = default;
};
using SymId = Ident<struct SymTag>;
using NodeId = Ident<struct NodeTag>;
using RuleId = Ident<struct RuleTag>;
using ShapeId = Ident<struct ShapeTag>;
template <class T> concept StrongId = requires(T t, size_t i) {
  { t.v } -> std::convertible_to<int32_t>;
  { T::from(i) } -> std::same_as<T>;
};

// A table indexed by one id type only: nodes[NodeId], never nodes[RuleId].
template <StrongId I, class T> class IdVec {
 public:
  [[nodiscard]] T &operator[](I i) { return v_[i.index()]; }
  [[nodiscard]] const T &operator[](I i) const { return v_[i.index()]; }
  I push(T x) { v_.push_back(std::move(x)); return I::from(v_.size() - 1); }
  [[nodiscard]] size_t size() const { return v_.size(); }
  [[nodiscard]] bool empty() const { return v_.empty(); }
  [[nodiscard]] auto begin() const { return v_.begin(); }
  [[nodiscard]] auto end() const { return v_.end(); }
  [[nodiscard]] auto ids() const { return std::views::iota(size_t{0}, v_.size()) | std::views::transform(&I::from); }
 private:
  std::vector<T> v_;
};

template <class... F> struct overloaded : F... { using F::operator()...; };

// ------------------------------------------------------------------ locations and errors
using SharedStr = std::shared_ptr<const std::string>;
[[nodiscard]] inline SharedStr share_str(std::string s) { return std::make_shared<const std::string>(std::move(s)); }

struct Where { SharedStr file; int64_t line = 0; };
[[nodiscard]] inline std::string where_text(const Where &w) { return (w.file ? *w.file : std::string()) + ":" + std::to_string(w.line); }

struct Die { std::string message; };                 // fiat0: "fiat: MESSAGE", exit 1
struct Diagnostics { std::vector<std::string> lines; };
[[noreturn]] inline void die(const Where &w, const std::string &m) { throw Die{w.file ? where_text(w) + ": " + m : m}; }

// ------------------------------------------------------------------ the file device
template <class F> concept Reader = std::invocable<F, const std::string &> &&
  std::convertible_to<std::invoke_result_t<F, const std::string &>, std::optional<std::string>>;
[[nodiscard]] inline std::optional<std::string> read_file(const std::string &p) {
  std::ifstream f(p, std::ios::binary);
  if (!f) return std::nullopt;
  // Reading through the stream sets badbit on a device error. Copying
  // rdbuf() directly can leave the input stream's flags unchanged.
  std::string data;
  char block[65536];
  while (f.read(block, sizeof block)) data.append(block, sizeof block);
  if (f.bad() || !f.eof()) return std::nullopt;
  data.append(block, static_cast<size_t>(f.gcount()));
  return data;
}

// rel resolved against the directory of base, unless rel is absolute or base has no directory.
[[nodiscard]] inline std::string resolve(std::string_view base, std::string_view rel) {
  auto sl = base.rfind('/');
  return (!rel.empty() && rel[0] == '/') || sl == std::string_view::npos ? std::string(rel) : std::string(base.substr(0, sl + 1)).append(rel);
}

// What a program sees of its host: its ARGs (arg(N)) and the reader behind include, use, with, file().
struct Context {
  std::vector<std::string> args;
  std::function<std::optional<std::string>(const std::string &)> read;
};

}  // namespace fiat
