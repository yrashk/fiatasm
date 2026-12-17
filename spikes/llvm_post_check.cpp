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
  n.x = true;
  n.sp = 4;
  return n;
}

int main() {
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
}
