// Included in Emitter. Markers are private to this pass and never reach the ABI.
#include "llvm_bitstream.h"
unsigned bitMode = 0, bitShifts = 0, bitMasks = 0, bitTables = 0, bitPairs = 0, bitHomes = 0;
DenseMap<V, unsigned> bitCalls;
DenseMap<V, unsigned> bitPriority;
DenseMap<std::pair<Type *, Type *>, Function *> bitFns;

#include "llvm_unary.h"
unsigned unaryCounts = 0;

// A private shift/count argument can carry arbitrary high bits. Do not
// relax the representation if the value also escapes as ordinary data.
bool emitUnaryCount(Instruction &i, int out, unsigned w) {
  if (bitCalls.empty() || !i.hasOneUse() || (w != 8 && w != 16 && w != 32 && w != 64))
    return false;
  unsigned side = isa<ConstantInt>(i.getOperand(1)) ? 1 : 0;
  auto *k = dyn_cast<ConstantInt>(i.getOperand(side));
  auto *src = i.getOperand(1 - side);
  if (!k || isa<Constant>(src))
    return false;
  Value *count = &i;
  if (auto *z = dyn_cast<ZExtInst>(*i.user_begin()); z && z->hasOneUse())
    count = z;
  auto *c = dyn_cast<CallInst>(*count->user_begin());
  if (!c || !bitCalls.contains(c) || c->getArgOperand(1) != count)
    return false;
  auto bits = bitForms[c->getType()->isIntegerTy(64)][bitCalls.lookup(c)].countBits;
  if (bits > w)
    return false;
  auto form = unaryForm(i.getOpcode(), side, k->getValue().zextOrTrunc(bits).getSExtValue());
  if (!form.opcode)
    return false;
  get(src, out);
  rex(form.ext, out);
  byte(form.opcode);
  mod(form.ext, out);
  ++unaryCounts;
  return true;
}

static bool literal(Value *v, uint64_t n) {
  auto *k = dyn_cast<ConstantInt>(v);
  return k && k->equalsInt(n);
}

// Require a single inbounds index into a private immutable array. The
// original load must be defined, so the index selects an actual entry.
static Value *fieldTable(Value *mask, unsigned w, SmallVectorImpl<Instruction *> &dead) {
  auto *ext = dyn_cast<ZExtInst>(mask);
  auto *load = dyn_cast<LoadInst>(ext ? ext->getOperand(0) : mask);
  if (!load || !load->isSimple() || load->getPointerAddressSpace() || !load->hasOneUse() ||
      (ext && !ext->hasOneUse()))
    return nullptr;
  auto *g = dyn_cast<GetElementPtrInst>(load->getPointerOperand());
  if (!g || !g->isInBounds() || !g->hasOneUse() || g->getNumIndices() != 1 ||
      !g->getOperand(1)->getType()->isIntegerTy(64))
    return nullptr;
  auto *global = dyn_cast<GlobalVariable>(g->getPointerOperand());
  if (!global || !global->hasLocalLinkage() || !global->isConstant() ||
      !global->hasInitializer() || global->isThreadLocal())
    return nullptr;
  auto *ty = dyn_cast<ArrayType>(global->getValueType());
  if (!ty || ty->getElementType() != load->getType() ||
      ty->getNumElements() > std::min(w, load->getType()->getIntegerBitWidth()) ||
      !ty->getNumElements() ||
      global->getParent()->getDataLayout().getTypeAllocSize(g->getSourceElementType()) !=
          global->getParent()->getDataLayout().getTypeStoreSize(load->getType()))
    return nullptr;
  for (unsigned j = 0; j < ty->getNumElements(); ++j) {
    auto *v = global->getInitializer()->getAggregateElement(j);
    if (!v || !literal(v, (uint64_t(1) << j) - 1))
      return nullptr;
  }
  if (ext)
    dead.push_back(ext);
  dead.push_back(load);
  dead.push_back(g);
  return g->getOperand(1);
}

static Value *fieldCount(Value *mask, unsigned w, SmallVectorImpl<Instruction *> &dead) {
  auto *inv = dyn_cast<BinaryOperator>(mask);
  if (!inv || !inv->hasOneUse())
    return nullptr;
  auto *sh = dyn_cast<BinaryOperator>(inv->getOperand(0));
  if (!sh || !sh->hasOneUse() || sh->getOpcode() != Instruction::Shl ||
      isa<Constant>(sh->getOperand(1)))
    return nullptr;
  bool flip = inv->getOpcode() == Instruction::Xor;
  if (flip || inv->getOpcode() == Instruction::Add) {
    if (!literal(inv->getOperand(1), (UINT64_MAX >> (64 - w))))
      return nullptr;
  } else if (inv->getOpcode() != Instruction::Sub || !literal(inv->getOperand(1), 1))
    return nullptr;
  if (!literal(sh->getOperand(0), flip ? (UINT64_MAX >> (64 - w)) : 1))
    return nullptr;
  dead.push_back(inv);
  dead.push_back(sh);
  return sh->getOperand(1);
}

void bitRegions(Function &f) {
  bitCalls.clear();
  bitPriority.clear();
  auto attr = f.getFnAttribute("target-features");
  if (!attr.isValid())
    return;
  SmallVector<StringRef, 16> features;
  attr.getValueAsString().split(features, ',');
  if (!llvm::is_contained(features, "+bmi2") || llvm::is_contained(features, "-bmi2"))
    return;
  for (auto &bb : f) {
    // Fold masks before replacing the shifts that construct them.
    for (int phase = bitMode >= 2 ? 0 : 1; phase < 2; ++phase) {
      for (auto &i : make_early_inc_range(bb)) {
        // A frontend built for BMI2 can emit BZHI directly. Keep the
        // original instruction and reuse the proven low-field register form.
        if (!phase) {
          if (auto *call = dyn_cast<CallInst>(&i);
              call && !call->hasOperandBundles() && !call->isMustTailCall() &&
              call->getCallingConv() == CallingConv::C &&
              (call->getIntrinsicID() == Intrinsic::x86_bmi_bzhi_32 ||
               call->getIntrinsicID() == Intrinsic::x86_bmi_bzhi_64)) {
            bitCalls[call] = 3;
            ++bitMasks;
            continue;
          }
        }
        if (!(phase ? i.isShift() : i.getOpcode() == Instruction::And) ||
            !(i.getType()->isIntegerTy(32) || i.getType()->isIntegerTy(64)))
          continue;
        unsigned w = i.getType()->getIntegerBitWidth();
        Value *src = i.getOperand(0), *n = i.getOperand(1);
        SmallVector<Instruction *, 4> dead;
        unsigned kind = 3;
        if (phase) {
          if (isa<Constant>(n))
            continue;
          kind = i.getOpcode() == Instruction::Shl ? 0 : i.getOpcode() == Instruction::LShr ? 1 : 2;
          // The selected form ignores count bits above log2(w).
          auto *ext = dyn_cast<ZExtInst>(n);
          auto *mask = dyn_cast<BinaryOperator>(ext ? ext->getOperand(0) : n);
          if (mask && mask->getOpcode() == Instruction::And && mask->hasOneUse() &&
              (!ext || ext->hasOneUse()) && literal(mask->getOperand(1), w - 1) &&
              mask->getType()->getIntegerBitWidth() >= std::countr_zero(w)) {
            n = mask->getOperand(0);
            if (ext)
              dead.push_back(ext);
            dead.push_back(mask);
          }
          ++bitShifts;
        } else {
          // Check the right operand first to preserve existing pairings
          // when both inputs are masks. Failed matches leave dead empty.
          auto match = [&](Value *mask) -> Value * {
            if (auto *count = fieldCount(mask, w, dead))
              return count;
            auto *count = fieldTable(mask, w, dead);
            if (count)
              ++bitTables;
            return count;
          };
          Value *count = match(n);
          if (!count) {
            count = match(src);
            if (!count)
              continue;
            src = n;
          }
          n = count;
          ++bitMasks;
        }
        IRBuilder<NoFolder> b(&i);
        auto &fn = bitFns[{i.getType(), n->getType()}];
        if (!fn)
          fn = Function::Create(FunctionType::get(i.getType(), {i.getType(), n->getType()}, false),
                                Function::ExternalLinkage, "fiat.bits", f.getParent());
        auto *call = b.CreateCall(fn, {src, n});
        bitCalls[call] = kind;
        i.replaceAllUsesWith(call);
        i.eraseFromParent();
        for (auto *v : dead)
          v->eraseFromParent();
      }
    }
    if (bitMode < 3 || bitCalls.empty())
      continue;
    DenseMap<std::pair<V, V>, CallInst *> first;
    for (auto &i : make_early_inc_range(bb)) {
      auto *c = dyn_cast<CallInst>(&i);
      if (!c || !bitCalls.contains(c))
        continue;
      auto *src = c->getArgOperand(0), *n = c->getArgOperand(1);
      auto &prev = first[{src, n}];
      if (!prev) {
        prev = c;
        continue;
      }
      auto &forms = bitForms[c->getType()->isIntegerTy(64)];
      unsigned gain = forms[bitCalls.lookup(c)].uops + forms[bitCalls.lookup(prev)].uops;
      if (bitMode == 4) {
        // Both operations are pure and have identical inputs. Group the low
        // field and suffix at the first read. Let normal coloring reuse the
        // last source at the second write without displacing unrelated values.
        unsigned k = bitCalls.lookup(c), p = bitCalls.lookup(prev);
        if (!((k == 1 && p == 3) || (k == 3 && p == 1)))
          continue;
        if (prev->getNextNode() != c)
          c->moveBefore(bb, prev->getNextNode()->getIterator());
        bitPriority[prev] = bitPriority[c] = 0;
      } else {
        bitPriority[src] = bitPriority[n] = gain;
        bitPriority[prev] = bitPriority[c] = gain;
      }
      ++bitPairs;
    }
  }
}

void emitBits(CallInst &c, unsigned kind, int d) {
  int src = read(c.getArgOperand(0), args[0]);
  int n = read(c.getArgOperand(1), args[1]);
  auto form = bitForms[c.getType()->isIntegerTy(64)][kind];
  byte(0xc4);
  word(form.bits ^ ((d & 8) << 4) ^ ((src & 8) << 2) ^ (n << 11) ^
       (unsigned((d & 7) * 8 + (src & 7)) << 24));
  if (bitPriority.contains(&c) && dest(&c, -1) >= 0 &&
      dest(c.getArgOperand(0), -1) >= 0 && dest(c.getArgOperand(1), -1) >= 0)
    ++bitHomes;
}
