#include <fiat/engine.hpp>
#include <fiat/meaning.hpp>
#include <cassert>
#include <iostream>
using namespace fiat::meaning;
void show(const Program &p, const std::vector<std::string> &args) {
  std::cout << p.source() << "=" << p.evaluate(args) << "\n";
}
int main() {
  Meaning step{
      "step",
      {"x"},
      Block{}
          .if_else(bin("x", "==", 0), Block{}.assign("x", 6), Block{}.assign("x", bin("x", "+", 1)))
          .ret("x")};
  auto loop = Block{}.call("x", step.name, {"x"}).assign("n", bin("n", "-", 1));
  Meaning run{"run", {"x", "n"}, Block{}.while_do("n", loop).ret("x")};
  auto program = Program{}.add(step).add(run);
  auto &branch = program.functions[0].body.statements[0];
  assert(branch.kind == FP_M_IF && std::get<uint64_t>(branch.body[0].value.left.value) == 6);
  branch.body[0].value = 7;
  show(program, {"18446744073709551615", "3"});
  show(Program{}.add({"limit", {}, Block{}.ret(UINT64_MAX)}), {});
  auto io = Block{}.load("v", 8, "p", 0).store(8, "p", 0, "v").advance("p", 1);
  show(
      Program{}.add(
          {"consume", {{"p", Type::bytes}, "n"}, Block{}.while_do(bin("n", ">=", 1), io).ret("n")}),
      {"0x0102", "2"});
  show(Program{}.add({"apply",
                      {{"d", Type::bytes}, {"s", Type::bytes}, "n"},
                      Block{}.map("d", "s", "^", true),
                      Type::bytes}),
       {"0xff0f", "0x0f01", "2"});
  for (const auto &f : {run, Meaning{"bad\nend", {}, Block{}.ret(0)},
                        Meaning{"bad", {}, Block{}.ret(bin(0, "+ 1\nreturn", 3))}}) {
    try {
      Program{}.add(f).source();
      assert(false);
    } catch (const std::invalid_argument &) {
    }
  }
}
