// encrun.cpp – driver for headers written by `fiat-cpp --emit-encoder` (docs/ENCODERS.md), compiled
// with the generated header force-included (-include GEN) by ports/cpp/fiat-cpp-encrun.
//
// Reads requests `RULE-ID<TAB>@ADDR<TAB>ARG...` on stdin (the statement's address and a number in
// decimal, a register by name) and writes one
// answer line each: the bytes as lowercase hex, `-` TAB the reason when no form takes the operands
// (docs/ENCODERS.md, "Reasons"; `\` written `\\`, bytes outside printable ASCII `\xHH`), `?` for a rule
// id without a function. Uses only the generated header's by-identity entry (fiat_encoder::find_rule).
#include <charconv>
#include <cstdio>
#include <iostream>
#include <string>
#include <string_view>
#include <vector>

int main() {
  std::ios::sync_with_stdio(false);
  std::string line, out;
  std::vector<std::string_view> w;
  while (std::getline(std::cin, line)) {
    w.clear();
    for (size_t s = 0;;) {
      const size_t e = line.find('\t', s);
      w.push_back(std::string_view(line).substr(s, e == std::string::npos ? std::string::npos : e - s));
      if (e == std::string::npos) break;
      s = e + 1;
    }
    const fiat_encoder::rule *r = fiat_encoder::find_rule(w[0]);
    if (!r) { out += "?\n"; continue; }
    static const char *hx = "0123456789abcdef";
    std::int64_t at = 0;
    if (w.size() > 1 && w[1].starts_with('@'))
      std::from_chars(w[1].data() + 1, w[1].data() + w[1].size(), at);
    const auto a = std::span<const std::string_view>(w).subspan(std::min<std::size_t>(2, w.size()));
    const auto b = r->encode(at, a);
    if (!b) {
      out += "-\t";
      const auto reason = r->why(at, a).value_or("");
      for (const char ch : reason) {
        const auto c = static_cast<unsigned char>(ch);
        if (c == '\\') out += "\\\\";
        else if (c >= 0x20 && c < 0x7f) out += ch;
        else { out += "\\x"; out += hx[c >> 4]; out += hx[c & 15]; }
      }
      out += '\n';
      continue;
    }
    for (const auto c : *b) { out += hx[c >> 4]; out += hx[c & 15]; }
    out += '\n';
  }
  std::fwrite(out.data(), 1, out.size(), stdout);
  return 0;
}
