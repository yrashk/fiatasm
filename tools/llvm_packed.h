// Included inside Emitter. Only calls created here bypass the normal call ABI.
#include "llvm_simd.h"
#include "llvm_simd_regions.h"
#include "llvm_simd_blocks.h"
struct PackedPlan {
  const PackedCode *form;
  bool wide;
  const SubRegion *region = nullptr;
  const BlockCode *block = nullptr;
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

bool useRegions = false;
unsigned regionCount = 0;
Function *regionFn[2] = {};

// Match a closed region. Allow a shared broadcast, but no extra users of
// loaded lanes or computed outputs. All reads still precede both writes.
unsigned packRegion(StoreInst &s) {
  auto *ty = dyn_cast<FixedVectorType>(s.getValueOperand()->getType());
  if (!ty || (ty->getNumElements() != 8 && ty->getNumElements() != 4) ||
      !ty->getElementType()->isIntegerTy(128 / ty->getNumElements()))
    return 0;
  struct Item {
    StoreInst *store;
    TruncInst *trunc;
    CallInst *sub;
    ZExtInst *ext;
    LoadInst *load;
  } items[2]{};
  unsigned count = 0;
  auto match = [&](StoreInst *store) {
    if (!store || !store->isSimple() || store->getPointerAddressSpace() ||
        store->getValueOperand()->getType() != ty)
      return false;
    auto *root = store->getValueOperand();
    auto *trunc = dyn_cast<TruncInst>(root);
    auto *sub = dyn_cast<CallInst>(trunc ? trunc->getOperand(0) : root);
    if (!sub || sub->getIntrinsicID() != Intrinsic::usub_sat || sub->hasOperandBundles() ||
        !sub->hasOneUse() || sub->getParent() != s.getParent() ||
        !sub->getType()->getScalarType()->isIntegerTy(32))
      return false;
    auto *ext = dyn_cast<ZExtInst>(sub->getArgOperand(0));
    if (bool(ext) != bool(trunc) ||
        (ext && (!ext->hasOneUse() || !trunc->hasOneUse() || ext->getParent() != s.getParent())))
      return false;
    auto *load = dyn_cast<LoadInst>(ext ? ext->getOperand(0) : sub->getArgOperand(0));
    if (!load || load->getType() != ty || !load->hasOneUse() || !load->isSimple() ||
        load->getPointerAddressSpace() || load->getParent() != s.getParent() ||
        (count && sub->getArgOperand(1) != items[0].sub->getArgOperand(1)))
      return false;
    items[count++] = {store, trunc, sub, ext, load};
    return true;
  };
  if (!match(&s))
    return 0;
  auto *sh = dyn_cast<ShuffleVectorInst>(items[0].sub->getArgOperand(1));
  if (!sh || !llvm::all_of(sh->getShuffleMask(), [](int i) { return i == 0; }))
    return 0;
  auto *ins = dyn_cast<InsertElementInst>(sh->getOperand(0));
  auto *index = ins ? dyn_cast<ConstantInt>(ins->getOperand(2)) : nullptr;
  if (!index || !index->isZero())
    return 0;
  match(dyn_cast<StoreInst>(s.getNextNode()));
  auto *first = items[0].load;
  if (count == 2 && items[1].load->comesBefore(first))
    first = items[1].load;
  unsigned budget = 16;
  for (auto *i = first->getNextNode(); i != &s; i = i->getNextNode()) {
    bool allowed = isa<GetElementPtrInst>(i);
    for (unsigned j = 0; j < count; ++j) {
      auto &v = items[j];
      allowed |= i == v.load || i == v.ext || i == v.sub || i == v.trunc;
    }
    if (!budget-- || !allowed)
      return 0;
  }
  IRBuilder<NoFolder> b(&s);
  Value *scalar = ins->getOperand(1);
  bool narrow = ty->getNumElements() == 8;
  if (narrow && clampSub) {
    IRBuilder<NoFolder> prep(ins);
    auto *limit = prep.getInt32(65535);
    scalar = prep.CreateSelect(prep.CreateICmpULT(scalar, limit), scalar, limit);
  }
  SmallVector<Value *, 5> operands;
  for (unsigned j = 0; j < count; ++j)
    operands.push_back(items[j].load->getPointerOperand());
  for (unsigned j = 0; j < count; ++j)
    operands.push_back(items[j].store->getPointerOperand());
  operands.push_back(scalar);
  auto &fn = regionFn[count - 1];
  if (!fn) {
    SmallVector<Type *, 5> types(count * 2, b.getPtrTy());
    types.push_back(b.getInt32Ty());
    fn = Function::Create(FunctionType::get(b.getVoidTy(), types, false),
                          Function::ExternalLinkage, "fiat.packed.sub", s.getModule());
  }
  packedCalls[b.CreateCall(fn, operands)] = {nullptr, false, &subRegions[!narrow][count - 1]};
  for (unsigned j = 0; j < count; ++j) {
    auto &v = items[j];
    v.store->eraseFromParent();
    if (v.trunc)
      v.trunc->eraseFromParent();
    v.sub->eraseFromParent();
    if (v.ext)
      v.ext->eraseFromParent();
    v.load->eraseFromParent();
  }
  return count;
}

bool useBlocks = false, useScan = true;
unsigned blockCount = 0, scanCount = 0;
Function *blockFn[3] = {};

// Match two independent stores, a common right input or a private chain.
// Require the whole read interval to be free of intervening effects.
unsigned packBlock(StoreInst &s) {
  auto *ty = dyn_cast<FixedVectorType>(s.getValueOperand()->getType());
  if (!ty || !ty->getElementType()->isIntegerTy() || !s.isSimple() ||
      s.getPointerAddressSpace())
    return 0;
  unsigned w = ty->getScalarSizeInBits();
  if ((w != 8 && w != 16 && w != 32 && w != 64) || ty->getNumElements() != 128 / w)
    return 0;
  auto *one = dyn_cast<BinaryOperator>(s.getValueOperand());
  if (!one || !one->hasOneUse() || one->getParent() != s.getParent())
    return 0;
  unsigned op;
  switch (one->getOpcode()) {
  case Instruction::Add: op = Vecadd; break;
  case Instruction::Sub: op = Vecsub; break;
  case Instruction::Mul: op = Vecmul; break;
  case Instruction::And: op = Vecand; break;
  case Instruction::Or: op = Vecorr; break;
  case Instruction::Xor: op = Veceor; break;
  default: return 0;
  }
  auto *next = dyn_cast<StoreInst>(s.getNextNode());
  auto *inner = dyn_cast<BinaryOperator>(one->getOperand(0));
  if (!inner && (!next || !next->isSimple() || next->getPointerAddressSpace()))
    return 0;
  auto *two = inner ? one : dyn_cast<BinaryOperator>(next->getValueOperand());
  if (inner)
    one = inner;
  if (!two || !two->hasOneUse() || !one->hasOneUse() || two->getType() != ty ||
      one->getOpcode() != two->getOpcode() || one->getParent() != s.getParent() ||
      two->getParent() != s.getParent())
    return 0;
  bool shared = !inner && one->getOperand(1) == two->getOperand(1);
  unsigned shape = inner ? 2 : shared;
  auto &plan = blockCode[op][std::countr_zero(w) - 3][shape];
  if (!plan.size)
    return 0;
  SmallVector<Value *, 4> inputs{one->getOperand(0), one->getOperand(1)};
  if (!inner)
    inputs.push_back(two->getOperand(0));
  if (!shared)
    inputs.push_back(two->getOperand(1));
  SmallVector<Value *, 6> args;
  Instruction *start = &s;
  for (auto *v : inputs) {
    auto *load = dyn_cast<LoadInst>(v);
    if (!load || !load->isSimple() || load->getPointerAddressSpace() ||
        load->getParent() != s.getParent() || !load->comesBefore(&s) ||
        !load->hasNUses(shared && v == inputs[1] ? 2 : 1))
      return 0;
    if (load->comesBefore(start))
      start = load;
    args.push_back(load->getPointerOperand());
  }
  unsigned budget = 16;
  for (auto *i = start; i != &s; i = i->getNextNode())
    if (!budget-- || (i != one && i != two && !isa<GetElementPtrInst>(i) &&
                      !llvm::is_contained(inputs, i)))
      return 0;
  args.push_back(s.getPointerOperand());
  if (!inner)
    args.push_back(next->getPointerOperand());
  IRBuilder<NoFolder> b(&s);
  auto &fn = blockFn[shape];
  if (!fn) {
    SmallVector<Type *, 6> types(args.size(), b.getPtrTy());
    fn = Function::Create(FunctionType::get(b.getVoidTy(), types, false),
                          Function::ExternalLinkage, "fiat.packed.block", s.getModule());
  }
  packedCalls[b.CreateCall(fn, args)] = {nullptr, false, nullptr, &plan};
  s.eraseFromParent();
  if (!inner)
    next->eraseFromParent();
  two->eraseFromParent();
  one->eraseFromParent();
  for (auto *v : inputs)
    cast<LoadInst>(v)->eraseFromParent();
  return inner ? 1 : 2;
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
    if (cast<CallInst>(root)->hasOperandBundles())
      return false;
    switch (cast<CallInst>(root)->getIntrinsicID()) {
    case Intrinsic::uadd_sat: op = Vecuqadd; break;
    case Intrinsic::usub_sat: op = Vecuqsub; break;
    case Intrinsic::sadd_sat: op = Vecsqadd; break;
    case Intrinsic::ssub_sat: op = Vecsqsub; break;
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
      // Unaligned MOVDQU / VMOVDQU. Scratch registers come from the plan.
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
  if (auto *p = plan.block) {
    ++blockCount;
    unsigned n = c.arg_size() == 6 ? 4 : 3;
    for (unsigned i = 1; i < n; ++i)
      transfer(i, i + 1, false);
    code.append(reinterpret_cast<const char *>(p->bytes), p->size);
    transfer(n, p->first, true);
    if (c.arg_size() > 4)
      transfer(n + 1, p->second, true);
  } else if (auto *r = plan.region) {
    ++regionCount;
    bool pair = c.arg_size() == 5;
    if (pair)
      transfer(1, 4, false);
    bool narrow = r == &subRegions[0][pair];
    auto splat = [&](int d, int src) {
      byte(0x66);
      rex(d, src, false);
      byte(0x0f);
      byte(0x6e); // movd
      mod(d, src);
      if (narrow) {
        code.append("\x66\x0f\x61", 3); // punpcklwd
        mod(d, d);
      }
      code.append("\x66\x0f\x70", 3); // pshufd
      mod(d, d);
      byte(0);
    };
    splat(2, read(c.getArgOperand(c.arg_size() - 1), args[0]));
    if (r->setup) {
      imm(args[0], r->bias);
      splat(3, args[0]);
    }
    code.append(reinterpret_cast<const char *>(r->data), r->size);
    transfer(pair ? 2 : 1, r->first, true);
    if (pair)
      transfer(3, r->second, true);
  } else if (plan.form) {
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
