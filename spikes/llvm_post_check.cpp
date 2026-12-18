// Exercise the physical emitter without depending on the allocator's choices.
#include <llvm/ADT/ArrayRef.h>
#include <llvm/ADT/STLExtras.h>
#include <llvm/IR/Instruction.h>
#include <llvm/Support/MathExtras.h>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>
using namespace llvm;
using std::string, std::to_string;

static void require(bool ok, const char *why) {
  if (!ok)
    throw std::runtime_error(why);
}
#include "../tools/llvm_native.h"

static Native machine() {
  Native n{};
  n.blockValues = n.x = true;
  n.sp = 4;
  return n;
}

int main() {
  // Recover the same expression through a live sibling with a signed offset.
  auto t = machine();
  t.timedValues = true;
  t.offset(8, 1, 40);
  t.stack(8, 8, true);
  t.offset(9, 1, 48);
  t.imm(1, 0);
  t.imm(8, 0);
  auto pos = t.code.size();
  t.stack(10, 8);
  auto expected = machine();
  expected.offset(10, 9, -8);
  require(t.rebuiltLoads == 1 && t.code.substr(pos) == expected.code, "missing shorter path");
  t.bind(t.fresh());
  t.stack(10, 8);
  require(t.rebuiltLoads == 1, "stale base after label");

  auto u = machine();
  u.timedValues = true;
  u.physical(2, 1, 1);
  u.stack(2, 16, true);
  u.imm(2, 0);
  u.stack(7, 16);
  require(u.rebuiltLoads == 1 && u.postSrc == 1 && u.postOp == 1, "rebuild byte view");

  // A late alias is more expensive than a fresh LEA from the origin.
  auto path = machine();
  path.timedValues = true;
  path.offset(2, 1, 8);
  path.offset(3, 2, 8);
  path.offset(6, 1, 16);
  require(path.declined == 1 && path.valueAddresses == 0, "late address reused");
  path.offset(7, 2, 8);
  require(path.earlier == 1 && path.postSrc == 6, "missed earlier alias");

  for (int d = 0; d < 16; ++d)
    for (int s = 0; s < 16; ++s)
      for (int a = 0; a < 7; ++a)
        for (int b = 0; b < 7; ++b) {
          auto n = machine(), ref = machine();
          n.physical(d, s, a);
          n.physical(d, d, b);
          int winner = postPair[a][b];
          if (winner < 0) {
            ref.physical(d, s, a);
            ref.bind(ref.fresh());
            ref.physical(d, d, b);
          } else
            ref.physical(d, s, winner);
          require(n.code == ref.code, "physical chain lost its source");
        }
  for (int off : {0, 8, 120, 128, 4096})
    for (int op = 1; op < 7; ++op) {
      auto n = machine();
      n.stack(9, off);
      n.physical(9, 9, op);
      require(n.postLoads == unsigned(postRead[op].opcode != 0), "reload match");
      n.stack(8, off);
      require(!n.bypasses, "partial result passed as a full spill");
    }

  auto n = machine();
  n.mov(9, 6);
  n.mov(6, 9);
  require(n.postCopies == 1, "reverse copy");
  n.bind(n.fresh());
  n.extend(9, 8);
  require(!n.postPairs, "fold across label");
  n.stack(9, 8, true);
  n.mov(6, 7);
  n.access(false, 32, 3, 5);
  n.stack(8, 8);
  require(n.bypasses == 1, "missed independent transfer");
  n.mov(9, 7);
  n.stack(8, 8);
  n.bind(n.fresh());
  n.stack(8, 8);
  n.access(true, 8, 7, 5);
  n.stack(8, 8);
  n.byte(0x90);
  n.stack(8, 8);
  require(n.bypasses == 1, "stale reload after register, label, store or opaque byte");

  // A second physical name can retain the only copy of a spilled value.
  auto block = machine();
  block.stack(1, 8, true);
  block.mov(2, 1);
  block.imm(1, 123);
  block.stack(3, 16, true);
  block.stack(7, 8);
  require(block.valueSlots == 1 && block.postSrc == 2, "lost surviving alias");
  block.imm(2, 321);
  block.imm(7, 456);
  block.stack(6, 8);
  require(block.valueSlots == 1, "reused overwritten alias");
  block.stack(3, 136, true); // Same table index as 8.
  block.stack(6, 8);
  require(block.valueSlots == 1, "slot collision");
  block.stack(1, 9, true);
  block.stack(6, 8);
  require(block.valueSlots == 1, "overlapping unaligned write");

  for (int barrier = 0; barrier < 5; ++barrier) {
    auto b = machine();
    b.stack(1, 8, true);
    b.stack(2, 16, true);
    if (barrier == 0)
      b.bind(b.fresh());
    if (barrier == 1)
      b.access(true, 8, 2, 1);
    if (barrier == 2)
      b.byte(0x90);
    if (barrier == 3)
      b.offset(b.sp, b.sp, -8);
    if (barrier == 4)
      b.indirect();
    b.stack(3, 8);
    require(!b.valueSlots, "spill crossed a barrier");
  }

  auto a = machine();
  a.offset(9, 1, -24);
  a.imm(8, 42);
  a.offset(6, 9, 32);
  a.offset(7, 1, 8);
  require(a.valueAddresses == 1 && a.postSrc == 6, "different address paths");
  a.imm(1, 0);
  a.offset(7, 1, 8);
  require(a.valueAddresses == 1, "overwritten address base");
  a.access(false, 8, 8, 1);
  a.imm(2, 17);
  a.extend(8, 16);
  require(a.valueSkips == 1, "lost known high bits");
  a.signExtend(3, 8, 16);
  require(a.valueCopies == 1, "missing equivalent copy");
  auto before = a.code.size();
  a.signExtend(8, 8, 8);
  require(a.code.size() > before, "ignored possible negative byte");
}
