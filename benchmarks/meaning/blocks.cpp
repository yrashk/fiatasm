// Extract entire single-result scalar blocks for the offline oracle.
// PHIs are incoming values. Preserve the branch decision as a live output.
#include <llvm/IR/Constants.h>
#include <llvm/IR/Instructions.h>
#include <llvm/IR/Module.h>
#include <llvm/IRReader/IRReader.h>
#include <llvm/Support/SourceMgr.h>
#include <map>
#include <sstream>
using namespace llvm;

static unsigned bits(Type *t) {
  if (t->isPointerTy() && !t->getPointerAddressSpace())
    return 64;
  for (unsigned w : {1, 8, 32, 64})
    if (t->isIntegerTy(w))
      return w;
  throw "type";
}

static std::string extract(BasicBlock &bb, const DataLayout &dl) {
  auto *term = bb.getTerminator();
  Value *out = nullptr;
  if (auto *r = dyn_cast<ReturnInst>(term))
    out = r->getReturnValue();
  else if (StringRef(term->getOpcodeName()) == "br") {
    if (term->getNumSuccessors() == 2)
      out = term->getOperand(0);
  } else
    throw "exit";
  std::map<Value *, std::string> names;
  std::ostringstream args, code;
  unsigned inputs = 0, count = 0;
  auto ref = [&](Value *v) -> std::string {
    if (auto *c = dyn_cast<ConstantInt>(v)) {
      bits(v->getType());
      return std::to_string(c->getSExtValue());
    }
    if (isa<ConstantPointerNull>(v))
      return "0";
    if (isa<Constant>(v))
      throw "constant";
    auto &name = names[v];
    if (name.empty()) {
      if (inputs == 4 || bits(v->getType()) == 1)
        throw "inputs";
      name = "a" + std::to_string(inputs++);
      args << (v->getType()->isPointerTy() ? 0 : bits(v->getType())) << " ";
    }
    return name;
  };
  for (auto &i : bb) {
    if (&i == term || isa<PHINode>(i))
      continue;
    if (++count > 9)
      throw "length";
    for (auto *user : i.users())
      if (auto *u = cast<Instruction>(user); u->getParent() != &bb || isa<PHINode>(u)) {
        if (out && out != &i)
          throw "outputs";
        out = &i;
      }
    unsigned w = bits(i.getType());
    std::string op = i.getOpcodeName();
    if (auto *g = dyn_cast<GetElementPtrInst>(&i)) {
      APInt off(64, 0);
      if (!g->accumulateConstantOffset(dl, off) || !off.isSignedIntN(11))
        throw "address";
      code << "gep 64 " << ref(g->getPointerOperand()) << " " << off.getSExtValue();
    } else if (auto *ld = dyn_cast<LoadInst>(&i)) {
      if (!ld->isSimple() || w == 1 || ld->getType()->isPointerTy())
        throw "read";
      code << "load " << w << " " << ref(i.getOperand(0));
    } else if (isa<ZExtInst, TruncInst>(i) && w != 1 && bits(i.getOperand(0)->getType()) != 1) {
      code << op << " " << w << " " << ref(i.getOperand(0));
    } else {
      if (auto *cmp = dyn_cast<ICmpInst>(&i)) {
        op = cmp->getPredicateName(cmp->getPredicate()).str();
        w = bits(i.getOperand(0)->getType());
      } else if (op != "add" && op != "sub" && op != "and" && op != "or" &&
                 op != "xor" && op != "mul" && op != "shl" && op != "lshr")
        throw "opcode";
      if (w == 1 || (i.isShift() && (!isa<ConstantInt>(i.getOperand(1)) ||
           cast<ConstantInt>(i.getOperand(1))->getZExtValue() >= w)))
        throw "domain";
      code << op << " " << w << " " << ref(i.getOperand(0)) << " " << ref(i.getOperand(1));
    }
    names[&i] = "v" + std::to_string(count);
    code << ";";
  }
  if (count < 2 || !inputs || !out || names[out] != "v" + std::to_string(count))
    throw "boundary";
  return args.str() + "|" + code.str();
}

int main(int argc, char **argv) {
  LLVMContext ctx;
  SMDiagnostic err;
  for (int n = 1; n < argc; ++n) {
    auto m = parseIRFile(argv[n], err, ctx);
    if (!m || !m->getTargetTriple().isX86() || m->getDataLayout().getIndexSizeInBits(0) != 64)
      return 1;
    for (auto &f : *m) {
      unsigned j = 0;
      for (auto &bb : f) {
        outs() << n << ":" << f.getName() << ":" << j++ << "\t";
        try {
          outs() << extract(bb, m->getDataLayout());
        } catch (const char *reason) {
          outs() << reason;
        }
        outs() << "\n";
      }
    }
  }
}
