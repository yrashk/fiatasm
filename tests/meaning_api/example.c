#include <assert.h>
#include <fiat/compile.h>
#include <fiat/fiat.h>

static void show(fp_m_program p, int argc, const char *const *args) {
#ifdef FP_COMPILE
  static unsigned char code[FP_MODULE_BYTES];
  for (int t = 0; t < 3; t++) {
    size_t n = fp_compile(p, (enum fp_target)t, code, sizeof code);
    assert(n);
    for (size_t j = 0; j < n; j++)
      printf("%02x", code[j]);
    puts("");
  }
#endif
  char text[65537], out[128];
  assert(fp_m_source(p, text, sizeof text));
  assert(fp_m_evaluate(p, argc, args, out, sizeof out));
  printf("%s=%s\n", text, out);
}
int main(void) {
  fp_m_expr x = fp_m_ref("x"), n = fp_m_ref("n");
  fp_m_statement yes[] = {fp_m_assign("x", fp_m_num(6))};
  fp_m_block then_arm = {yes, 1};
  fp_m_block other = FP_M_BLOCK(fp_m_assign("x", fp_m_bin(x, "+", fp_m_num(1))));
  fp_m_function step = {
      .name = "step",
      .params = {{"x", 0}},
      .argc = 1,
      .body = FP_M_BLOCK(fp_m_if(fp_m_bin(x, "==", fp_m_num(0)), then_arm, other), fp_m_ret(x))};
  const char *args[] = {"x"};
  fp_m_block loop = FP_M_BLOCK(fp_m_call("x", step.name, 1, args),
                               fp_m_assign("n", fp_m_bin(n, "-", fp_m_num(1))));
  fp_m_function run = {.name = "run",
                       .params = {{"x", 0}, {"n", 0}},
                       .argc = 2,
                       .body = FP_M_BLOCK(fp_m_while(n, loop), fp_m_ret(x))};
  fp_m_program program = FP_M_PROGRAM(step, run);
  const fp_m_statement *branch = program.functions[0].body.items;
  assert(branch->kind == FP_M_IF && branch->body.items[0].value.left.number == 6);
  yes[0].value = fp_m_num(7);
  show(program, 2, (const char *[]){"18446744073709551615", "3"});
  fp_m_function limit = {.name = "limit", .body = FP_M_BLOCK(fp_m_ret(fp_m_num(UINT64_MAX)))};
  show(FP_M_PROGRAM(limit), 0, NULL);
  fp_m_block io = FP_M_BLOCK(fp_m_load("v", 8, "p", 0), fp_m_store(8, "p", 0, fp_m_ref("v")),
                             fp_m_advance("p", 1));
  fp_m_function consume = {
      .name = "consume",
      .params = {{"p", 1}, {"n", 0}},
      .argc = 2,
      .body = FP_M_BLOCK(fp_m_while(fp_m_bin(n, ">=", fp_m_num(1)), io), fp_m_ret(n))};
  show(FP_M_PROGRAM(consume), 2, (const char *[]){"0x0102", "2"});
  fp_m_function apply = {.name = "apply",
                         .params = {{"d", 1}, {"s", 1}, {"n", 0}},
                         .argc = 3,
                         .returns_bytes = 1,
                         .body = FP_M_BLOCK(fp_m_map("d", "s", "^", 1))};
  show(FP_M_PROGRAM(apply), 3, (const char *[]){"0xff0f", "0x0f01", "2"});
  char buf[1024];
  assert(!fp_m_source(program, buf, 8));
  assert(!fp_m_source(FP_M_PROGRAM(run), buf, sizeof buf));
  limit.name = "bad\nend";
  assert(!fp_m_source(FP_M_PROGRAM(limit), buf, sizeof buf));
  limit.name = "bad";
  limit.body = FP_M_BLOCK(fp_m_ret(fp_m_bin(x, "+ 1\nreturn", n)));
  assert(!fp_m_source(FP_M_PROGRAM(limit), buf, sizeof buf));
}
