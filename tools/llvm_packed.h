// Included inside Emitter. Only calls created here bypass the normal call ABI.
#include "llvm_simd.h"
struct PackedPlan {
  const PackedCode *form;
  bool wide;
};
DenseMap<V, PackedPlan> packedCalls;
Function *packedFn = nullptr;
unsigned packedCount = 0;

static int shuffleOp(ShuffleVectorInst &s, unsigned n) {
  if (s.getShuffleMask().size() != n)
    return -1;
  for (int op = Veczip1; op <= Vectrn2; ++op) {
    unsigned part = (op - Veczip1) % 2;
    bool match = true;
    for (unsigned i = 0; i < n; ++i) {
      unsigned index = op <= Veczip2 ? i % 2 * n + part * (n / 2) + i / 2
                       : op <= Vecuzp2 ? i * 2 + part
                                      : i % 2 * n + (i & ~1u) + part;
      match &= s.getMaskValue(i) == int(index);
    }
    if (match)
      return op;
  }
  return -1;
}

bool usePacked = true, usePackedCopies = false;
unsigned packedCopies = 0;
Function *copyFn[2] = {};

// Some vectorizers group two reads before either write. Keep the complete
// group intact even when the destination overlaps the second input.
unsigned packCopies(StoreInst &s, bool avx) {
  auto *ty = dyn_cast<FixedVectorType>(s.getValueOperand()->getType());
  if (!ty || !ty->getElementType()->isIntegerTy())
    return 0;
  auto w = ty->getScalarSizeInBits();
  if (w != 8 && w != 16 && w != 32 && w != 64)
    return 0;
  auto n = ty->getNumElements();
  if (n != 128 / w && !(avx && n == 256 / w))
    return 0;
  auto source = [&](StoreInst *store) -> LoadInst * {
    if (!store || !store->isSimple() || store->getPointerAddressSpace())
      return nullptr;
    auto *load = dyn_cast<LoadInst>(store->getValueOperand());
    return load && load->getType() == ty && load->isSimple() && load->hasOneUse() &&
                   !load->getPointerAddressSpace() && load->getParent() == s.getParent()
               ? load : nullptr;
  };
  auto *one = source(&s);
  if (!one)
    return 0;
  auto *next = dyn_cast<StoreInst>(s.getNextNode());
  auto *two = source(next);
  if (two && !one->comesBefore(two))
    return 0;
  unsigned budget = 12;
  for (auto *i = one->getNextNode(); i != &s; i = i->getNextNode())
    if (!budget-- || (i != two && !isa<GetElementPtrInst>(i)))
      return 0;
  IRBuilder<NoFolder> b(&s);
  SmallVector<Value *, 4> operands{one->getPointerOperand()};
  if (two)
    operands.push_back(two->getPointerOperand());
  operands.push_back(s.getPointerOperand());
  if (two)
    operands.push_back(next->getPointerOperand());
  auto &fn = copyFn[two != nullptr];
  if (!fn) {
    SmallVector<Type *, 4> types(operands.size(), b.getPtrTy());
    fn = Function::Create(FunctionType::get(b.getVoidTy(), types, false),
                          Function::ExternalLinkage, "fiat.packed.copy", s.getModule());
  }
  packedCalls[b.CreateCall(fn, operands)] = {nullptr, n * w == 256};
  s.eraseFromParent();
  one->eraseFromParent();
  if (two) {
    next->eraseFromParent();
    two->eraseFromParent();
    return 2;
  }
  return 1;
}

bool packStore(StoreInst &s, bool avx) {
  auto *root = dyn_cast<Instruction>(s.getValueOperand());
  auto *ty = dyn_cast<FixedVectorType>(s.getValueOperand()->getType());
  if (!s.isSimple() || s.getPointerAddressSpace() || !root || !root->hasOneUse() ||
      !ty || !ty->getElementType()->isIntegerTy())
    return false;
  unsigned w = ty->getScalarSizeInBits(), n = ty->getNumElements();
  if ((w != 8 && w != 16 && w != 32 && w != 64) || n > 32 ||
      (n * w != 128 && !(avx && n * w == 256)))
    return false;
  int op = -1;
  Instruction *node = root;
  switch (root->getOpcode()) {
  case Instruction::Add: op = Vecadd; break;
  case Instruction::Sub: op = Vecsub; break;
  case Instruction::Mul: op = Vecmul; break;
  case Instruction::And: op = Vecand; break;
  case Instruction::Or: op = Vecorr; break;
  case Instruction::Xor: op = Veceor; break;
  case Instruction::ShuffleVector:
    op = shuffleOp(*cast<ShuffleVectorInst>(root), n);
    break;
  case Instruction::Call:
    switch (cast<CallInst>(root)->getIntrinsicID()) {
    case Intrinsic::smin: op = Vecsmin; break;
    case Intrinsic::smax: op = Vecsmax; break;
    case Intrinsic::umin: op = Vecumin; break;
    case Intrinsic::umax: op = Vecumax; break;
    default: return false;
    }
    break;
  case Instruction::SExt:
  case Instruction::Select: {
    auto *cmp = dyn_cast<ICmpInst>(root->getOperand(0));
    if (!cmp || !cmp->hasOneUse())
      return false;
    node = cmp;
    auto pred = cmp->getPredicate();
    if (isa<SExtInst>(root)) {
      if (pred == CmpInst::ICMP_EQ) op = Veccmeq;
      if (pred == CmpInst::ICMP_SGT) op = Veccmgt;
      if (pred == CmpInst::ICMP_UGT) op = Veccmhi;
    } else {
      if (root->getOperand(1) != cmp->getOperand(0) ||
          root->getOperand(2) != cmp->getOperand(1))
        return false;
      if (pred == CmpInst::ICMP_SGT) op = Vecsmax;
      if (pred == CmpInst::ICMP_SLT) op = Vecsmin;
      if (pred == CmpInst::ICMP_UGT) op = Vecumax;
      if (pred == CmpInst::ICMP_ULT) op = Vecumin;
    }
    break;
  }
  default: return false;
  }
  if (op < 0)
    return false;
  bool wide = n * w == 256;
  auto &code = packedForms[op][std::countr_zero(w) - 3][a ? 2 : wide];
  if (!code.size)
    return false;
  auto *lhs = dyn_cast<LoadInst>(node->getOperand(0));
  auto *rhs = dyn_cast<LoadInst>(node->getOperand(1));
  if (!lhs || !rhs || lhs == rhs || lhs->getType() != ty || rhs->getType() != ty)
    return false;
  // Do not sink a read through another effect or a potentially trapping operation.
  for (auto *l : {lhs, rhs}) {
    if (!l->isSimple() || l->getPointerAddressSpace() || l->getParent() != s.getParent())
      return false;
    for (auto *u : l->users())
      if (u != root && u != node)
        return false;
    unsigned budget = 16;
    for (auto *i = l->getNextNode(); i != &s; i = i->getNextNode())
      if (!budget-- || (i != lhs && i != rhs && i != node && i != root &&
                        !isa<GetElementPtrInst, CastInst>(i)))
        return false;
  }
  IRBuilder<NoFolder> b(&s);
  if (!packedFn) {
    auto *p = b.getPtrTy();
    auto *type = FunctionType::get(b.getVoidTy(), {p, p, p}, false);
    packedFn = Function::Create(type, Function::ExternalLinkage, "fiat.packed", s.getModule());
  }
  auto *call = b.CreateCall(packedFn, {lhs->getPointerOperand(), rhs->getPointerOperand(),
                                      s.getPointerOperand()});
  packedCalls[call] = {&code, wide};
  s.eraseFromParent();
  root->eraseFromParent();
  if (node != root)
    node->eraseFromParent();
  lhs->eraseFromParent();
  rhs->eraseFromParent();
  return true;
}

void emitPacked(CallInst &c, PackedPlan plan) {
  broadcast = nullptr;

  auto transfer = [&](int arg, int reg, bool store) {
    int base = read(c.getArgOperand(arg), args[0]);
    if (x) {
      // Unaligned MOVDQU / VMOVDQU. The compiler reserves registers 1 and 2.
      if (plan.wide) {
        byte(0xc4);
        byte(base < 8 ? 0xe1 : 0xc1);
        byte(0x7e);
      } else {
        byte(0xf3);
        rex(reg, base, false);
        byte(0x0f);
      }
      byte(store ? 0x7f : 0x6f);
      mem(reg, base, 0);
    } else
      word((store ? 0x3d800000 : 0x3dc00000) | (base << 5) | reg);
  };
  transfer(0, 1, false);
  if (plan.form) {
    ++packedCount;
    transfer(1, 2, false);
    code.append(reinterpret_cast<const char *>(plan.form->data), plan.form->size);
    transfer(2, 1, true);
  } else if (c.arg_size() == 4) {
    packedCopies += 2;
    transfer(1, 2, false);
    transfer(2, 1, true);
    transfer(3, 2, true);
  } else {
    ++packedCopies;
    transfer(1, 1, true);
  }
  if (plan.wide)
    code.append("\xc5\xf8\x77", 3); // vzeroupper
  values.end = postEnd = stackEnd = SIZE_MAX;
}
