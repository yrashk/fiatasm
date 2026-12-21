// Included inside Emitter. Scratch lanes follow the FP argument ABI.
#include "llvm_fp_forms.h"
V fpLanes[2]{};
unsigned fpHits = 0, fpBypasses = 0;
static bool fpOperation(const Instruction &i) {
  return isa<FCmpInst, FPExtInst, FPTruncInst, SIToFPInst, FPToSIInst>(i) ||
         (isa<BinaryOperator>(i) && fp(i.getType()));
}
// Omit the integer home only when the next instruction reads that exact
// lane. Longer-lived values retain their home even on a scratch-lane hit.
bool fpBypass(V v, unsigned lane, const Instruction *next) {
  if (lane >= 2 || !next || !v->hasOneUse() ||
      !(fpOperation(*next) || (!lane && isa<ReturnInst>(next))) ||
      next->getNumOperands() <= lane || next->getOperand(lane) != v)
    return false;
  ++fpBypasses;
  return true;
}
static bool fp(Type *t) { return t->isFloatTy() || t->isDoubleTy(); }
void transferFP(int lane, int reg, bool toFP, bool wide = true) {
  if (x) {
    byte(0x66);
    rex(lane, reg, wide);
    byte(15);
    byte(toFP ? 0x6e : 0x7e);
    mod(lane, reg);
  } else if (a) {
    word((wide ? 0x9e660000 : 0x1e260000) | (toFP << 16) |
         (toFP ? reg * 32 + lane : lane * 32 + reg));
  } else {
    // Linux lp64d. FMV.W.X also NaN-boxes binary32 in an FLEN=64 lane.
    int f = 10 + lane;
    word((toFP ? 0xf0000053 : 0xe0000053) | (wide << 25) |
         ((toFP ? reg : f) << 15) | ((toFP ? f : reg) << 7));
    if (!wide && !toFP)
      extend(reg, 32);
  }
}
bool scalarFP(Instruction &i) {
  auto input = [&](unsigned k) {
    auto *v = i.getOperand(k);
    if (fpLanes[k] == v) {
      ++fpHits;
      return;
    }
    fpLanes[k] = v;
    get(v, ret);
    transferFP(k, ret, true, v->getType()->isDoubleTy());
  };
  auto op = i.getOpcode();
  bool wide = i.getType()->isDoubleTy();
  if (op == Instruction::SIToFP || op == Instruction::FPToSI) {
    bool toFP = op == Instruction::SIToFP;
    auto *v = i.getOperand(0);
    require((toFP ? i.getType() : v->getType())->isDoubleTy(),
            "expected binary64 conversion");
    if (toFP)
      get(v, ret, true);
    else
      input(0);
    if (x) {
      byte(0xf2);
      byte(0x48);
      byte(15);
      byte(toFP ? 0x2a : 0x2c);
      byte(0xc0);
    } else if (a)
      word(toFP ? 0x9e620000 : 0x9e780000);
    else
      word(toFP ? 0xd2257553 : 0xc2251553);
    if (!toFP)
      return false;
  } else if (op == Instruction::FPExt || op == Instruction::FPTrunc) {
    require(fp(i.getOperand(0)->getType()) && fp(i.getType()),
            "unsupported floating width");
    input(0);
    if (x) {
      byte(wide ? 0xf3 : 0xf2);
      byte(15);
      byte(0x5a);
      byte(0xc0);
    } else if (a)
      word(wide ? 0x1e22c000 : 0x1e624000);
    else
      word(wide ? 0x42050553 : 0x40157553);
  } else {
    input(0);
    input(1);
    if (auto *cmp = dyn_cast<FCmpInst>(&i)) {
      wide = cmp->getOperand(0)->getType()->isDoubleTy();
      auto pred = cmp->getPredicate();
      bool eq = pred == CmpInst::FCMP_OEQ, lt = pred == CmpInst::FCMP_OLT;
      require(eq || lt || pred == CmpInst::FCMP_OLE, "unexpanded fcmp");
      if (x) {
        // Compare rhs against lhs. Above and above-or-equal both exclude
        // unordered. Equality also needs PF clear.
        if (wide)
          byte(0x66);
        byte(15);
        byte(0x2e);
        byte(0xc8);
        byte(15);
        byte(eq ? 0x94 : lt ? 0x97 : 0x93);
        byte(0xc0);
        if (eq) {
          byte(15);
          byte(0x9b);
          byte(0xc4);
          byte(0x20);
          byte(0xe0);
        }
      } else if (a) {
        word(wide ? 0x1e612000 : 0x1e212000);
        word(0x1a9f07e0 | ((eq ? 1 : lt ? 5 : 8) << 12));
      } else
        word(0xa0b50553 | (wide << 25) | ((eq ? 2 : lt ? 1 : 0) << 12));
      return false;
    }
    unsigned k = op == Instruction::FAdd   ? 0
                 : op == Instruction::FSub ? 1
                 : op == Instruction::FMul ? 2
                 : op == Instruction::FDiv ? 3
                                           : 4;
    require(k < 4, "unsupported floating operation");
    word(fpBinary[machine()][4 * wide + k]);
  }
  fpLanes[0] = &i;
  if (fpBypass(&i, 0, i.getNextNode()))
    return true;
  transferFP(0, ret, false, wide);
  return false;
}

// Expand before liveness so new temporaries participate in allocation.
void expandScalars(Function &f) {
  SmallVector<Instruction *> work;
  for (auto &bb : f)
    for (auto &i : bb)
      if (isa<FCmpInst, UIToFPInst, FPToUIInst>(i) ||
          i.getOpcode() == Instruction::FNeg ||
          (isa<ICmpInst>(i) && i.getOperand(0)->getType()->isIntegerTy(128)) ||
          (isa<CallInst>(i) &&
           (cast<CallInst>(i).getIntrinsicID() == Intrinsic::fmuladd ||
            cast<CallInst>(i).getIntrinsicID() == Intrinsic::fabs ||
            cast<CallInst>(i).getIntrinsicID() == Intrinsic::ssub_sat)))
        work.push_back(&i);
  for (auto *i : work) {
    IRBuilder<NoFolder> b(i);
    Value *v = i->getOperand(0), *result = nullptr;
    Type *t = i->getType();
    if (auto *cmp = dyn_cast<FCmpInst>(i)) {
      Value *u = i->getOperand(1);
      auto p = cmp->getPredicate();
      bool invert = p >= CmpInst::FCMP_UNO;
      if (invert)
        p = CmpInst::getInversePredicate(p);
      switch (p) {
      case CmpInst::FCMP_FALSE:
        result = b.getFalse();
        break;
      case CmpInst::FCMP_OEQ:
        result = b.CreateFCmpOEQ(v, u);
        break;
      case CmpInst::FCMP_OLT:
        result = b.CreateFCmpOLT(v, u);
        break;
      case CmpInst::FCMP_OLE:
        result = b.CreateFCmpOLE(v, u);
        break;
      case CmpInst::FCMP_OGT:
        result = b.CreateFCmpOLT(u, v);
        break;
      case CmpInst::FCMP_OGE:
        result = b.CreateFCmpOLE(u, v);
        break;
      case CmpInst::FCMP_ONE: {
        auto *first = b.CreateFCmpOLT(v, u);
        result = b.CreateOr(first, b.CreateFCmpOLT(u, v));
        break;
      }
      case CmpInst::FCMP_ORD: {
        auto *first = b.CreateFCmpOEQ(v, v);
        result = b.CreateAnd(first, b.CreateFCmpOEQ(u, u));
        break;
      }
      default:
        throw std::runtime_error("unsupported fcmp");
      }
      if (invert)
        result = b.CreateNot(result);
    } else if (isa<UIToFPInst>(i)) {
      v = b.CreateZExt(v, b.getInt64Ty());
      auto *high = b.CreateICmpSLT(v, b.getInt64(0));
      // Shift right with a sticky low bit before signed conversion.
      auto *shifted = b.CreateLShr(v, 1);
      auto *half = b.CreateOr(shifted, b.CreateAnd(v, 1));
      auto *d = b.CreateSIToFP(b.CreateSelect(high, half, v), t);
      result = b.CreateSelect(high, b.CreateFAdd(d, d), d);
    } else if (isa<FPToUIInst>(i)) {
      require(v->getType()->isDoubleTy() && width(t) <= 64, "expected f64");
      auto *mid = ConstantFP::get(v->getType(), 0x1p63);
      auto *high = b.CreateFCmpOLE(mid, v);
      auto *low = b.CreateSelect(high, b.CreateFSub(v, mid), v);
      auto *bits = b.CreateFPToSI(low, b.getInt64Ty());
      auto *top = b.CreateSelect(high, b.getInt64(1ULL << 63), b.getInt64(0));
      result = b.CreateTruncOrBitCast(b.CreateOr(bits, top), t);
    } else if (auto *cmp = dyn_cast<ICmpInst>(i)) {
      require(cmp->isEquality(), "unsupported wide comparison");
      auto halves = [&](Value *u) -> std::pair<Value *, Value *> {
        if (auto *c = dyn_cast<ConstantInt>(u))
          return {b.getInt64(c->getValue().getLoBits(64).getZExtValue()),
                  b.getInt64(c->getValue().lshr(64).getZExtValue())};
        auto *l = dyn_cast<LoadInst>(u);
        require(l && l->isSimple() && l->hasOneUse(), "unsupported wide load");
        IRBuilder<NoFolder> at(l);
        auto *p = l->getPointerOperand();
        auto *q = at.CreateConstGEP1_64(b.getInt64Ty(), p, 1);
        return {at.CreateAlignedLoad(b.getInt64Ty(), p, Align(1)),
                at.CreateAlignedLoad(b.getInt64Ty(), q, Align(1))};
      };
      auto *u = i->getOperand(1);
      auto [lo, hi] = halves(v);
      auto [lo2, hi2] = halves(u);
      auto *sameLow = b.CreateICmpEQ(lo, lo2);
      result = b.CreateAnd(sameLow, b.CreateICmpEQ(hi, hi2));
      if (cmp->getPredicate() == CmpInst::ICMP_NE)
        result = b.CreateNot(result);
      i->dropAllReferences();
      for (auto *val : {v, u})
        if (auto *l = dyn_cast<LoadInst>(val))
          l->eraseFromParent();
    } else if (auto *call = dyn_cast<CallInst>(i);
               call && call->getIntrinsicID() == Intrinsic::fmuladd) {
      // llvm.fmuladd permits separate rounding. llvm.fma does not.
      result =
          b.CreateFAdd(b.CreateFMul(v, i->getOperand(1)), i->getOperand(2));
    } else if (auto *c = dyn_cast<CallInst>(i);
               c && c->getIntrinsicID() == Intrinsic::ssub_sat) {
      require(t->isIntegerTy(32), "expected i32 saturation");
      auto *left = b.CreateSExt(v, b.getInt64Ty());
      auto *d = b.CreateSub(left, b.CreateSExt(i->getOperand(1), b.getInt64Ty()));
      auto *lo = b.getInt64(INT32_MIN), *hi = b.getInt64(INT32_MAX);
      d = b.CreateSelect(b.CreateICmpSLT(d, lo), lo, d);
      result = b.CreateTrunc(b.CreateSelect(b.CreateICmpSGT(d, hi), hi, d), t);
    } else {
      require(fp(t), "unsupported sign operation");
      auto *bits = b.CreateBitCast(v, b.getIntNTy(width(t)));
      auto mask = 1ULL << (width(t) - 1);
      result = b.CreateBitCast(isa<CallInst>(i) ? b.CreateAnd(bits, ~mask)
                                                : b.CreateXor(bits, mask),
                               t);
    }
    i->replaceAllUsesWith(result);
    i->eraseFromParent();
  }
}

// Linux va_list layouts for scalar arguments. Save unnamed arguments
// before incoming() reuses any argument registers.
int vaBase = 0, linkSlot = 0;
void saveVarArgs(Function &f) {
  unsigned n = f.arg_size();
  for (auto &arg : f.args())
    require((arg.getType()->isIntegerTy() || arg.getType()->isPointerTy()) &&
                !arg.hasByValAttr() && !arg.hasStructRetAttr(),
            "unsupported variadic prefix");
  for (unsigned i = n; i < args.size(); ++i)
    stack(args[i], vaBase + 8 * i, true);
  if (!r)
    for (int i = 0; i < 8; ++i) {
      transferFP(i, tmp, false);
      stack(tmp, vaBase + 8 * args.size() + 16 * i, true);
    }
}
void vaStart(CallInst &c) {
  auto *f = c.getFunction();
  require(f->isVarArg(), "unexpected va_start");
  unsigned n = f->arg_size();
  get(c.getArgOperand(0), args[0]);
  auto field = [&](int off, int value, bool pointer, int bits = 64) {
    if (pointer)
      offset(args[1], sp, value);
    else
      imm(args[1], value);
    access(true, bits, args[1], args[0], off);
  };
  if (x) {
    field(0, 8 * n, false, 32);
    field(4, 48, false, 32);
    field(8, frame + 8, true);
    field(16, vaBase, true);
  } else if (a) {
    field(0, frame, true);
    field(8, vaBase + 64, true);
    field(16, vaBase + 192, true);
    field(24, 8 * int(n) - 64, false, 32);
    field(28, -128, false, 32);
  } else
    field(0, vaBase + 8 * n, true);
}
