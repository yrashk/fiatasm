// fiat/image.hpp – the data a generated model holds (docs/CODEGEN.md). Header-only, no engine.
//
// Layer: port L4. `fiat-cpp --emit-code IN.fi GEN.cpp` (fiat/codegen.hpp) writes a file that
// includes only this header and defines fiat::generated::image: static tables, so a 1.5 MB model
// compiles in seconds at -O0. fiat::built::Builder (fiat/built.hpp) walks it into a World.
//
// Strings: string i is pool[str[i] .. str[i+1]) (bytes, may hold NUL); symbol i is string i.
// Code, int64 words, in order (n: a count, s: a symbol index or -1, x: a string index):
//   n                                   symbols (strings 0 .. n-1, in World::syms order)
//   n s...                              ghosts
//   n (s x)...                          use units and their bytes
//   n x...                              files, for wheres
//   n NODE...   n NODE...   n EXTRA...  top-level nodes, overlay nodes, extras
// WHERE  file line                      file: an index into files or -1
// TOKS   n TOK...
// TOK    0 s local | 1 op | 2 v | 3 v | 4 x | 5 TOKS   id, op (fiat::Op value, 32: NUL), num, pos, str, group
// PAT    n (lit TOK cap cls)...         cap, cls: s
// NODE   0 WHERE TOKS                   stmt
//        1 WHERE TOKS n NODE... n NODE...                         if, then and else
//        2 WHERE PAT n (TOKS n NODE...)... has MEANING? noted (NOTES NOTES...)?
//                                       rule, its arms, its meaning; if noted, the header's and each arm's notes
//        3 WHERE n (many lo hi n (has PAT?)... PAT)... TOKS n NODE... NOTES
//                                       shape: lines (nots: PAT when has < 0), guard, body, notes
// NOTES  n TOKS...                     annotations (SPEC 13), each from its `@`
// MEANING WHERE has_pat PAT? n TOKS...
// EXTRA  0 x TOKS WHERE | 1 MEANING     state/slice declaration (x: its kind) or meaning
// Children come before their parent in the code, so nodes are built in the parser's order.
#pragma once
#include <cstddef>
#include <cstdint>

namespace fiat::built {
struct Image {
  const char *pool;            // all strings, concatenated
  const uint32_t *str;         // nstr + 1 offsets into pool
  size_t nstr;
  const int64_t *code;
  size_t ncode;
};
}  // namespace fiat::built

namespace fiat::generated {
extern const fiat::built::Image image;   // defined by a generated file
}  // namespace fiat::generated
