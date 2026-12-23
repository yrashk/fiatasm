/* Keep typed lowering honest against the independent text path. */
#include "../../tools/fm/function.h"
#include <assert.h>
#include <fiat/compile.h>
static unsigned char direct[FP_MODULE_BYTES], text[FP_MODULE_BYTES];
static MModule compiled, parsed;
static void check(fp_m_program p, int valid) {
  static char source[65537];
  assert(!!fp_m_source(p, source, sizeof source) == valid);
  assert(fp_prepare(p, &compiled) == valid);
  if (!valid)
    return;
  if (p.count > 1)
    assert(!m_parse_module(source, &parsed));
  else
    assert(!m_parse(source, parsed.unit));
  for (int t = 0; t < 3; t++) {
    size_t n = fp_emit(&compiled, (enum fp_target)t, direct, sizeof direct);
    size_t m = p.count > 1 ? fm_emit_module(&parsed, (enum MTarget)t, text, NULL, MF_SPEED)
                           : fm_emit_function(parsed.unit, (enum MTarget)t, text, NULL);
    assert(n && n == m && !memcmp(text, direct, n));
  }
}
int main(void) {
  fp_m_expr x = fp_m_ref("x"), y = fp_m_ref("y"), z = fp_m_ref("z");
  fp_m_function f = {.name = "f", .params = {{"x", 0}, {"y", 0}}, .argc = 2};
  fp_m_program p = {&f, 1};
  static const char *ops[] = {"+",  "-",  "*",  "/",  "%", "&", "|",  "^",
                              "<<", ">>", "==", "!=", "<", ">", "<=", ">="};
  uint64_t seed = 37;
  for (int j = 0; j < 1024; j++) {
    seed = seed * 6364136223846793005ULL + 1;
    fp_m_expr value = fp_m_bin(x, ops[j % 16], fp_m_num(j % 2 ? seed : (uint64_t)j % 129));
    fp_m_block arm = FP_M_BLOCK(fp_m_assign("z", value), fp_m_assign("x", fp_m_bin(z, "^", y)));
    f.body =
        FP_M_BLOCK(fp_m_if(fp_m_bin(x, "<", y), arm, FP_M_BLOCK(fp_m_assign("x", y))), fp_m_ret(x));
    check(p, 1);
  }
  f.body = FP_M_BLOCK(fp_m_if(x, FP_M_BLOCK(fp_m_assign("z", y)), (fp_m_block){0}), fp_m_ret(z));
  check(p, 0);
  f.body = FP_M_BLOCK(fp_m_ret(fp_m_bin(x, ">>", y)));
  check(p, 0);
  f.body = FP_M_BLOCK(fp_m_ret(x), fp_m_ret(y));
  check(p, 0);
  f.body = FP_M_BLOCK(fp_m_ret(fp_m_bin(x, "+", fp_m_num(1))));
  check(p, 1);
  assert(!fp_compile(p, FP_X64, direct, 1));
  assert(!fp_compile(p, (enum fp_target)3, direct, sizeof direct));
  const char *args[] = {"x", "y"};
  fp_m_function g = {.name = "g",
                     .params = {{"y", 0}, {"x", 0}},
                     .argc = 2,
                     .body = FP_M_BLOCK(fp_m_call("z", "f", 2, args), fp_m_ret(z))};
  check(FP_M_PROGRAM(f, g), 1);
  check(FP_M_PROGRAM(g, f), 0);
  check(FP_M_PROGRAM(f, f), 0);
  f.params[0].bytes = 1;
  fp_m_block io = FP_M_BLOCK(fp_m_load("z", 64, "x", 0), fp_m_advance("x", 8));
  f.body = FP_M_BLOCK(fp_m_while(fp_m_bin(y, ">=", fp_m_num(8)), io), fp_m_ret(y));
  check(p, 1);
  f.body = FP_M_BLOCK(fp_m_while(fp_m_bin(y, ">=", fp_m_num(7)), io), fp_m_ret(y));
  check(p, 0);
  f.body = FP_M_BLOCK(fp_m_assign("y", fp_m_num(0)), fp_m_ret(y));
  check(p, 0);
  unsigned char record[] = {1, 1, 'f', 0, 0, 0, 1, 0, 1, 0, 42, 0, 0, 0, 0, 0, 0, 0, 0, 0};
  for (size_t n = 0; n <= sizeof record; n++)
    assert(!!fp_compile_records(record, n, 0, direct, sizeof direct) == (n == sizeof record - 1));
  for (size_t k = 0; k < sizeof record - 1; k++) {
    unsigned char save = record[k];
    for (int v = 0; v < 256; v++) {
      record[k] = (unsigned char)v;
      fp_compile_records(record, sizeof record - 1, 0, direct, sizeof direct);
    }
    record[k] = save;
  }
  puts("typed lowering, invalid inputs and record bounds passed");
}
