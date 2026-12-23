/* Compile as C99 and C++20. Measure the same affine function, varying the
 * immediate when building from scratch. No executable page allocation. */
#include <stdio.h>
#include <stdlib.h>
#include <time.h>
#ifdef __cplusplus
#include <fiat/meaning.hpp>
using namespace fiat::meaning;
static Program make_program(uint64_t n) {
  Program p;
  Block body;
  body.assign("x", bin("x", "*", 9)).ret(bin("x", "+", n));
  p.add({"mix", {"x"}, std::move(body)});
  return p;
}
#else
#include <fiat/compile.h>
static fp_m_program make_program(uint64_t n, fp_m_function *f, fp_m_statement *b) {
  fp_m_expr x = fp_m_ref("x");
  b[0] = fp_m_assign("x", fp_m_bin(x, "*", fp_m_num(9)));
  b[1] = fp_m_ret(fp_m_bin(x, "+", fp_m_num(n)));
  *f = (fp_m_function){.name = "mix", .params = {{"x", 0}}, .argc = 1, .body = {b, 2}};
  return (fp_m_program){f, 1};
}
#endif
int main(void) {
  static unsigned char code[FP_SCALAR_BYTES];
  static MModule m;
  const int n = 100000;
#ifdef __cplusplus
  const int modes = 4;
  const auto p = make_program(11);
  if (!p.prepare(m))
    return 1;
#else
  const int modes = 3;
  fp_m_statement b[2], fresh[2];
  fp_m_function f, g;
  fp_m_program p = make_program(11, &f, b);
  if (!fp_prepare(p, &m))
    return 1;
#endif
  for (int round = 0; round < 10; round++)
    for (int arch = 0; arch < 3; arch++)
      for (int k = 0; k < modes; k++) {
        enum fp_target t = (enum fp_target)arch;
        size_t sum = 0;
        clock_t start = clock();
        for (int i = 0; i < n; i++) {
          size_t bytes;
          if (!k)
            bytes = fp_emit(&m, t, code, sizeof code);
#ifdef __cplusplus
          else if (k == 1)
            bytes = p.compile(t, code);
          else if (k == 2)
            bytes = make_program(i & 127).compile(t, code);
          else
            bytes = borrowed::Scalar<2>("mix", {"x"})
                        .assign("x", borrowed::bin("x", "*", 9))
                        .ret(borrowed::bin("x", "+", i & 127))
                        .compile(t, code);
#else
          else if (k == 1)
            bytes = fp_compile(p, t, code, sizeof code);
          else
            bytes = fp_compile(make_program(i & 127, &g, fresh), t, code, sizeof code);
#endif
          if (!bytes)
            return 2;
          sum += bytes;
        }
        double ns = (double)(clock() - start) * 1e9 / CLOCKS_PER_SEC / n;
        if (round)
          printf("%d,%d,%d,%.2f,%zu\n", round, arch, k, ns, sum);
      }
}
