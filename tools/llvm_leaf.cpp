// Compile one register-only i64 leaf. All target bytes come from the generated ABI table.
#include "llvm/Bitcode/BitcodeReader.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/Verifier.h"
#include "llvm/Support/MemoryBuffer.h"
#include "llvm/Support/raw_ostream.h"
#include <array>
#include <bit>
#include <vector>

using namespace llvm;
namespace {
#include "llvm_leaf.h"

const Form *lookup(StringRef name) {
  for (auto &f : forms)
    if (name == f.name)
      return &f;
  return nullptr;
}

bool lower(Function &fn, std::vector<Word> &out) {
  if (fn.size() != 1 || fn.isVarArg() || fn.arg_size() >= homes ||
      !fn.getReturnType()->isIntegerTy(64))
    return false;
  DenseMap<Value *, unsigned> uses, loc;
  unsigned free = (1u << homes) - 1;
  for (auto &i : fn.front())
    for (auto &v : i.operands())
      ++uses[v.get()];
  for (auto &a : fn.args()) {
    if (!a.getType()->isIntegerTy(64))
      return false;
    if (uses.lookup(&a)) {
      loc[&a] = a.getArgNo() + 1;
      free &= ~(1u << loc[&a]);
    }
  }
  auto copy = [&](unsigned dst, unsigned src) {
    if (dst != src)
      out.push_back(lookup("copy")->code[dst * homes + src]);
  };
  for (auto &i : fn.front()) {
    if (auto *ret = dyn_cast<ReturnInst>(&i)) {
      auto *v = ret->getReturnValue();
      if (!loc.contains(v))
        return false;
      copy(0, loc.lookup(v));
      out.push_back(finish);
      return true;
    }
    auto *form = lookup(i.getOpcodeName());
    if (!form || !isa<BinaryOperator>(i) || !i.getType()->isIntegerTy(64))
      return false;
    auto *a = i.getOperand(0), *b = i.getOperand(1);
    if (!loc.contains(a) || !loc.contains(b))
      return false;
    --uses[a];
    --uses[b];
    if (form->swap && uses.lookup(a) && !uses.lookup(b))
      std::swap(a, b);
    unsigned left = loc.lookup(a), right = loc.lookup(b);
    if (uses.lookup(a) && !free)
      return false;
    unsigned dst = uses.lookup(a) ? std::countr_zero(free) : left;
    copy(dst, left);
    out.push_back(form->code[dst * homes + right]);
    if (!uses.lookup(a))
      free |= 1u << left;
    if (!uses.lookup(b))
      free |= 1u << right;
    if (uses.lookup(&i)) {
      loc[&i] = dst;
      free &= ~(1u << dst);
    }
  }
  return false;
}
} // namespace

int main(int argc, char **argv) {
  if (argc != 2) {
    errs() << "usage: llvm-leaf input.bc > output.bin\n";
    return 1;
  }
  auto buf = MemoryBuffer::getFile(argv[1]);
  if (!buf) {
    errs() << buf.getError().message() << "\n";
    return 1;
  }
  LLVMContext context;
  auto m = parseBitcodeFile((*buf)->getMemBufferRef(), context);
  if (!m) {
    logAllUnhandledErrors(m.takeError(), errs());
    return 1;
  }
  std::vector<Word> out;
  if (verifyModule(**m, &errs()) || (*m)->size() != 1 ||
      !lower(*(*m)->begin(), out)) {
    errs() << "unsupported leaf or insufficient volatile registers\n";
    return 1;
  }
  for (auto &word : out)
    outs().write(reinterpret_cast<const char *>(word.data()), word.size());
}
