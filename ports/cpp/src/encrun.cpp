// encrun.cpp – driver for headers written by `fiat-cpp --emit-encoder` (docs/ENCODERS.md), compiled
// with the generated header force-included (-include GEN) by ports/cpp/fiat-cpp-encrun.
//
// Reads requests `RULE-ID<TAB>ARG...` on stdin (a register by name, a number in decimal) and writes one
// answer line each: the bytes as lowercase hex, `-` when no form covers the operands, `?` for a rule
// id without a function. Uses only the generated header's by-identity entry (fiat_encoder::find_rule).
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
    const auto b = r->encode(std::span<const std::string_view>(w).subspan(1));
    if (!b) { out += "-\n"; continue; }
    static const char *hx = "0123456789abcdef";
    for (const auto c : *b) { out += hx[c >> 4]; out += hx[c & 15]; }
    out += '\n';
  }
  std::fwrite(out.data(), 1, out.size(), stdout);
  return 0;
}
