// fiat/lexer.hpp – one source line to tokens (SPEC 2). fiat0: lex.
//
// Layer: L0. Pure apart from the Interner it is given, which turns a word into its SymId.
// Invariants: numbers wrap to 64 bits (`-9223372036854775808` is `-` applied to a wrapped
// literal); `;` starts a comment; `'c'` is the byte c; a bad character is fatal at w.
#pragma once
#include <array>
#include <fiat/tokens.hpp>

namespace fiat {

template <class F> concept Interner = std::invocable<F, std::string_view> && std::same_as<std::invoke_result_t<F, std::string_view>, SymId>;

namespace lex_detail {
// Digit value of every byte, 99 for a non-digit; word bytes are ASCII alnum, `_` and `.`.
inline constexpr auto digit = [] {
  std::array<uint8_t, 256> t{};
  for (unsigned c = 0; c < 256; c++)
    t[c] = c >= '0' && c <= '9' ? uint8_t(c - '0') : c >= 'a' && c <= 'f' ? uint8_t(c - 'a' + 10) : c >= 'A' && c <= 'F' ? uint8_t(c - 'A' + 10) : 99;
  return t;
}();
inline constexpr auto word = [] {
  std::array<bool, 256> t{};
  for (unsigned c = 0; c < 256; c++)
    t[c] = (c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || c == '_' || c == '.';
  return t;
}();
[[nodiscard]] constexpr unsigned dv(char c) { return digit[static_cast<unsigned char>(c)]; }
[[nodiscard]] constexpr bool wordc(char c) { return word[static_cast<unsigned char>(c)]; }
}  // namespace lex_detail

// The tokens of one line s (no newline), read at w.
template <Interner F> [[nodiscard]] Toks lex(std::string_view s, const Where &w, F &&intern) {
  using namespace lex_detail;
  Toks o;
  size_t i = 0;
  const size_t e = s.size();
  while (i < e) {
    const char c = s[i];
    if (c == ' ' || c == '\t' || c == '\r') { i++; continue; }
    if (c == ';') break;
    if (c >= '0' && c <= '9') {
      unsigned base = 10;
      size_t d = i;
      if (c == '0' && i + 2 < e && (s[i + 1] | 32) == 'x' && (dv(s[i + 2]) < 16 || s[i + 2] == '_')) base = 16, d = i + 2;
      else if (c == '0' && i + 2 < e && (s[i + 1] | 32) == 'b' && (s[i + 2] == '0' || s[i + 2] == '1' || s[i + 2] == '_')) base = 2, d = i + 2;
      uint64_t v = 0;
      for (; d < e && (s[d] == '_' || dv(s[d]) < base); d++)
        if (s[d] != '_') v = v * base + dv(s[d]);
      o.push_back({Num{static_cast<int64_t>(v)}});
      i = d;
    } else if (wordc(c)) {
      const size_t b = i;
      while (i < e && wordc(s[i])) i++;
      o.push_back({Id{intern(s.substr(b, i - b))}});
    } else if (c == '"') {
      const size_t j = s.find('"', i + 1);
      if (j == std::string_view::npos) die(w, "bad character '\"'");
      o.push_back({Str{share_str(std::string(s.substr(i + 1, j - i - 1)))}});
      i = j + 1;
    } else if (c == '\'' && i + 2 < e && s[i + 1] != '\'' && s[i + 2] == '\'') {
      o.push_back({Num{static_cast<unsigned char>(s[i + 1])}});
      i += 3;
    } else {
      std::optional<Op> op = i + 1 < e ? op_of(s.substr(i, 2)) : std::nullopt;
      size_t l = 2;
      if (!op) op = op_of(s.substr(i, 1)), l = 1;
      if (!op) die(w, "bad character");
      o.push_back({*op});
      i += l;
    }
  }
  return o;
}

}  // namespace fiat
