// Included inside Emitter. The Linux ABIs use two integer lanes for
// these small results. Keep lane zero in the ordinary allocation and
// give lane one a dedicated slot independent of instruction order.
DenseMap<V, int> highLane;
int returnBuffer = -1;
bool pairType(Type *t) const {
  if (auto *s = dyn_cast<StructType>(t))
    return s->getNumElements() == 2 &&
           (s->getElementType(0)->isIntegerTy(64) ||
            (x && s->getElementType(0)->isPointerTy() &&
             !s->getElementType(0)->getPointerAddressSpace() && dl.getPointerSizeInBits(0) == 64)) &&
           s->getElementType(1)->isIntegerTy(64);
  auto *v = dyn_cast<ArrayType>(t);
  return v && v->getNumElements() == 2 && v->getElementType()->isIntegerTy(64);
}
void lane(V v, unsigned i, int reg) {
  require(pairType(v->getType()) && i < 2, "unsupported aggregate lane");
  if (auto *c = dyn_cast<Constant>(v)) {
    auto *part = c->getAggregateElement(i);
    require(part, "invalid lane");
    get(part, reg);
  } else if (!i)
    home(v, reg);
  else {
    require(highLane.contains(v), "missing aggregate home");
    stack(reg, highLane.lookup(v));
  }
}

// SysV byval arguments have their own stack cursor. They do not
// consume integer registers, even when followed by scalar arguments.
int byvalSize(Type *t, MaybeAlign align) {
  require(x && align.valueOrOne() <= Align(8) &&
              dl.getABITypeAlign(t) <= Align(8),
          "unsupported byval ABI");
  auto size = dl.getTypeAllocSize(t);
  require(!size.isScalable() && size && size <= 65536,
          "unsupported byval size");
  return size.getFixedValue();
}
int outgoing(CallInst &c, bool emit) {
  unsigned k = 0, floating = 0;
  int bytes = 0;
  // Lowered memcpy/memmove/memset omit the LLVM volatile flag.
  unsigned n = c.getIntrinsicID() ? 3 : c.arg_size();
  for (unsigned i = 0; i < n; ++i) {
    V v = c.getArgOperand(i);
    // RISC-V passes unnamed floating arguments in the integer sequence.
    if (fp(v->getType()) && !(r && i >= c.getFunctionType()->getNumParams())) {
      require(floating < 8, "stack floating argument");
      if (emit) {
        get(v, tmp);
        transferFP(floating, tmp, true, v->getType()->isDoubleTy());
      }
      ++floating;
      continue;
    }
    if (auto *t = c.getParamByValType(i)) {
      int size = byvalSize(t, c.getParamAlign(i));
      if (emit) {
        get(v, tmp);
        for (int j = 0; j < size;) {
          int n = std::bit_floor(unsigned(std::min(8, size - j)));
          access(false, 8 * n, addr, tmp, j);
          access(true, 8 * n, addr, sp, bytes + j);
          j += n;
        }
      }
      bytes += alignTo(size, 8);
      continue;
    }
    if (c.paramHasAttr(i, Attribute::StructRet)) {
      require(!i, "misplaced sret");
      if (a) {
        if (emit)
          get(v, 8);
        continue;
      }
    }
    bool pair = pairType(v->getType());
    require(!pair || (!x && k + 2 <= args.size() &&
                      !c.getFunctionType()->isVarArg()),
            "unsupported aggregate call");
    for (unsigned j = 0; j < (pair ? 2u : 1u); ++j, ++k) {
      if (emit) {
        int reg = k < args.size() ? args[k] : tmp;
        if (pair)
          lane(v, j, reg);
        else
          get(v, reg,
              c.paramHasAttr(i, Attribute::SExt) ||
                  (r && v->getType()->isIntegerTy(32)));
        if (k >= args.size())
          stack(reg, bytes, true);
      }
      if (k >= args.size())
        bytes += 8;
    }
  }
  if (emit && x && c.getFunctionType()->isVarArg())
    imm(ret, floating);
  return bytes;
}
// A guard can run in the caller's register assignment. Match the entire
// entry block so moving the test before the frame cannot skip effects or
// leave any unmaterialized value live on the framed edge.
bool entryHomes = false, wrapEntry = false, bindInputs = false;
unsigned reservedInputs = 0;
unsigned entryWrites = 0, entrySkips = 0, wrapped = 0, skippedSaves = 0;

BasicBlock *guardBeforeFrame(Function &f) {
  auto &bb = f.getEntryBlock();
  auto *br = bb.getTerminator();
  if (!frame || f.isVarArg() || f.arg_size() > args.size() ||
      StringRef(br->getOpcodeName()) != "br" || br->getNumSuccessors() != 2 ||
      br->getSuccessor(0) == br->getSuccessor(1))
    return nullptr;
  for (auto &arg : f.args())
    if (arg.hasByValAttr() || arg.hasStructRetAttr() ||
        !(arg.getType()->isIntegerTy() || arg.getType()->isPointerTy()))
      return nullptr;
  auto *cmp = dyn_cast<ICmpInst>(br->getOperand(0));
  if (!cmp || !cmp->hasOneUse() || cmp != br->getPrevNode())
    return nullptr;
  auto *lhs = cmp->getOperand(0);
  auto *rhs = cmp->getOperand(1);
  auto *literal = dyn_cast<ConstantInt>(rhs);
  if (literal ? !literal->getValue().isSignedIntN(8) : !isa<ConstantPointerNull>(rhs))
    return nullptr;
  unsigned w = width(lhs->getType());
  if (w != 8 && w != 16 && w != 32 && w != 64)
    return nullptr;
  Instruction *first = cmp;
  auto *load = dyn_cast<LoadInst>(lhs);
  int disp = 0;
  if (load) {
    if (load->getPointerAddressSpace() || !load->isSimple() || !load->hasOneUse() || load != cmp->getPrevNode())
      return nullptr;
    first = load;
    lhs = load->getPointerOperand();
    if (auto *g = dyn_cast<GetElementPtrInst>(lhs)) {
      APInt off(64, 0);
      if (!g->hasOneUse() || g != load->getPrevNode() ||
          dl.getIndexSizeInBits(g->getPointerAddressSpace()) != 64 ||
          !g->accumulateConstantOffset(dl, off) || !off.isSignedIntN(32))
        return nullptr;
      first = g;
      lhs = g->getPointerOperand();
      disp = off.getSExtValue();
    }
  }
  auto *arg = dyn_cast<Argument>(lhs);
  if (!arg || first != &bb.front())
    return nullptr;
  for (unsigned side : {0u, 1u}) {
    auto *exit = br->getSuccessor(side);
    auto *end = dyn_cast<ReturnInst>(exit->getTerminator());
    if (!end || &*exit->getFirstNonPHIIt() != end)
      continue;
    Value *v = end->getReturnValue();
    if (auto *phi = dyn_cast_or_null<PHINode>(v); phi && phi->getParent() == exit)
      v = phi->getIncomingValueForBlock(&bb);
    if (v && !isa<Argument, ConstantInt, ConstantPointerNull>(v))
      continue;
    // The generated r/m comparison reads exactly the source width.
    // Neither edge needs a copy of the condition or the load.
    int base = args[arg->getArgNo()];
    auto rule = memoryTestsByWidth[std::countr_zero(w / 8)];
    if (w == 16)
      byte(0x66);
    rex(rule.extension, base, w == 64, !load && w == 8 && base >= 4);
    byte(rule.opcode);
    if (load)
      mem(rule.extension, base, disp);
    else
      mod(rule.extension, base);
    byte(literal ? literal->getSExtValue() : 0);
    unsigned slow = fresh();
    jump(slow, rule.cc[cmp->getPredicate() - CmpInst::ICMP_EQ] ^ (side == 0));
    if (v) {
      bool sign = f.hasRetAttribute(Attribute::SExt);
      if (auto *a = dyn_cast<Argument>(v)) {
        mov(ret, args[a->getArgNo()]);
        extend(ret, width(v->getType()), sign);
      } else
        get(v, ret, sign);
    }
    byte(0xc3);
    bind(slow);
    ++wrapped;
    skippedSaves += used;
    return br->getSuccessor(1 - side);
  }
  return nullptr;
}

void incoming(Function &f) {
  int off = frame + (x ? 8 : 0);
  unsigned k = 0, floating = 0;
  for (auto &arg : f.args()) {
    if (fp(arg.getType())) {
      require(floating < 8, "stack floating argument");
      unsigned lane = floating++;
      if (lane < 2)
        fpLanes[lane] = &arg;
      if (fpBypass(&arg, lane, &f.getEntryBlock().front()))
        continue;
      transferFP(lane, tmp, false, arg.getType()->isDoubleTy());
      home(&arg, tmp, true);
      continue;
    }
    if (arg.hasStructRetAttr()) {
      require(!arg.getArgNo(), "misplaced sret");
      if (x)
        stack(args[0], returnBuffer, true);
    }
    if (arg.hasByValAttr()) {
      offset(ret, sp, off);
      off +=
          alignTo(byvalSize(arg.getParamByValType(), arg.getParamAlign()), 8);
    } else if (a && arg.hasStructRetAttr()) {
      home(&arg, 8, true);
      continue;
    } else if (pairType(arg.getType())) {
      require(!x && k + 2 <= args.size(), "unsupported aggregate argument");
      mov(ret, args[k++]);
      stack(args[k++], highLane.lookup(&arg), true);
    } else {
      // Bind the zero extension directly to its allocated register.
      // The entry interference mask protects later incoming arguments.
      if (entryHomes && k < args.size()) {
        if (arg.use_empty()) {
          ++k;
          ++entrySkips;
          continue;
        }
        unsigned w = width(arg.getType());
        int out = dest(&arg, -1);
        if (out >= 0 && (w == 8 || w == 16 || w == 32)) {
          physical(out, args[k++], 1 + std::countr_zero(w / 8));
          ++entryWrites;
          continue;
        }
      }
      // A full-width scalar already has the representation its home needs.
      if (k < args.size() && width(arg.getType()) == 64) {
        home(&arg, args[k++], true);
        continue;
      }
      if (k < args.size())
        mov(ret, args[k++]);
      else {
        stack(ret, off);
        off += 8;
      }
      extend(ret, width(arg.getType()));
    }
    home(&arg, ret, true);
  }
}

// One exact tied pointer selection. Both the fixed and flexible
// encodings must recognize the same input widths and constraints.
bool pointerChoice(const CallInst &c, const InlineAsm &ia) const {
  StringRef op = ia.getAsmString(), spec = ia.getConstraintString();
  auto arg = [&](unsigned i) { return c.getArgOperand(i); };
  return op == "cmp $1, $2\ncmova $3, $0\n" &&
      spec == "=r,r,r,r,0,~{dirflag},~{fpsr},~{flags}" && c.arg_size() == 4 &&
      arg(0)->getType()->isIntegerTy(32) &&
      arg(1)->getType()->isIntegerTy(32) && c.getType()->isPointerTy() &&
      arg(2)->getType() == c.getType() && arg(3)->getType() == c.getType();
}

bool directChoice(const CallInst &c) const {
  if (!loopSpills || bitMode != 4 || !c.isInlineAsm() || c.isMustTailCall() ||
      c.hasOperandBundles() || c.getCallingConv() != CallingConv::C)
    return false;
  auto *ia = cast<InlineAsm>(c.getCalledOperand());
  return !ia->isAlignStack() && ia->getDialect() == InlineAsm::AD_ATT &&
         pointerChoice(c, *ia);
}

unsigned asmChoices = 0;
void emitChoice(CallInst &c) {
  int left = read(c.getArgOperand(0), args[0]);
  int right = read(c.getArgOperand(1), args[1]);
  int yes = read(c.getArgOperand(2), tmp);
  int out = dest(&c, ret);
  require(out != left && out != right && out != yes, "choice overlap");
  get(c.getArgOperand(3), out);
  rex(left, right, false);
  byte(0x39);
  mod(left, right);
  rex(out, yes);
  byte(15);
  byte(0x47);
  mod(out, yes);
  home(&c, out, true);
  ++asmChoices;
}

unsigned deadQueries = 0;

// Other inline assembly retains its caller-save barrier.
// Preserve RBX across the CPUID instruction.
void assembly(CallInst &c) {
  auto *ia = cast<InlineAsm>(c.getCalledOperand());
  StringRef op = ia->getAsmString(), spec = ia->getConstraintString();
  require(!c.isMustTailCall() && !c.hasOperandBundles() &&
              !ia->isAlignStack() && ia->getDialect() == InlineAsm::AD_ATT,
          "unsupported asm contract");
  if (c.getType()->isVoidTy() && c.arg_empty()) {
    if (op.empty() && spec.empty())
      return;
    if (x && spec == "~{dirflag},~{fpsr},~{flags}") {
      if (op.empty())
        return;
      if (op == "nop")
        return byte(0x90);
      if (op.consume_front(".p2align ") && op.size() == 1 && op[0] >= '0' &&
          op[0] <= '6') {
        unsigned align = 1u << (op[0] - '0');
        textAlignment = std::max<size_t>(textAlignment, align);
        while (code.size() % align)
          byte(0x90);
        return;
      }
    }
  }
  auto arg = [&](unsigned i) { return c.getArgOperand(i); };
  if (op.empty() && spec == "=r,0" && c.arg_size() == 1 &&
      c.getType() == arg(0)->getType() && c.getType()->isIntegerTy(32))
    return get(arg(0), ret);
  if (x && pointerChoice(c, *ia)) {
    get(arg(0), args[0]);
    get(arg(1), args[1]);
    get(arg(2), tmp);
    get(arg(3), ret);
    byte(0x39);
    mod(args[0], args[1]);
    rex(ret, tmp);
    byte(15);
    byte(0x47);
    mod(ret, tmp);
    return;
  }
  if (x && op == "cpuid") {
    bool leaf =
        spec == "={ax},{ax},~{ebx},~{ecx},~{edx},~{dirflag},~{fpsr},~{flags}";
    bool sub = spec ==
               "={ax},={bx},={cx},{ax},{cx},~{edx},~{dirflag},~{fpsr},~{flags}";
    auto *s = dyn_cast<StructType>(c.getType());
    require(
        (leaf || sub ||
         spec == "={ax},={cx},={dx},{ax},~{ebx},~{dirflag},~{fpsr},~{flags}") &&
            c.arg_size() == (sub ? 2u : 1u) &&
            arg(0)->getType()->isIntegerTy(32) &&
            (!sub || arg(1)->getType()->isIntegerTy(32)) &&
            (leaf ? c.getType()->isIntegerTy(32)
                  : s && s->getNumElements() == 3 &&
                        llvm::all_of(
                            s->elements(),
                            [](Type *t) { return t->isIntegerTy(32); })),
        "unsupported cpuid signature");
    // A serializing barrier must be declared sideeffect. Only omit a
    // known, non-throwing register query with no observable output.
    if (c.use_empty() && !c.hasOperandBundles() &&
        !ia->hasSideEffects() && !ia->canThrow() &&
        c.doesNotAccessMemory() && c.doesNotThrow() && !c.isConvergent() &&
        !c.doesNotReturn()) {
      ++deadQueries;
      return;
    }
    get(arg(0), ret);
    if (sub)
      get(arg(1), 1);
    mov(tmp, 3);
    byte(15);
    byte(0xa2);
    if (!leaf) {
      for (auto *u : c.users()) {
        auto *e = dyn_cast<ExtractValueInst>(u);
        require(e && e->getIndices()[0] == 1, "unsupported cpuid projection");
      }
      mov(ret, sub ? 3 : 1);
    }
    mov(3, tmp);
    return;
  }
  throw std::runtime_error("unsupported inline asm " + op.str());
}

// Lower masks first, then packed stores. Scalar lanes preserve load points.
void splitCopies(Function &f) {
  SmallVector<BitCastInst *> roots;
  SmallVector<Instruction *> work;
  auto collect = [&] {
    for (auto &bb : f)
      for (auto &i : bb) {
        if (auto *b = dyn_cast<BitCastInst>(&i);
            b && b->getType()->isIntegerTy() &&
            b->getOperand(0)->getType()->isVectorTy()) {
          auto *cmp = dyn_cast<ICmpInst>(b->getOperand(0));
          if ((a && b->getType()->isIntegerTy(64) &&
               b->getOperand(0)->getType()->getScalarType()->isIntegerTy(8)) ||
              (x && cmp &&
               (b->getType()->isIntegerTy(16) || b->getType()->isIntegerTy(32)) &&
               cmp->getOperand(0)->getType()->getScalarType()->isIntegerTy(8) &&
               (isa<ShuffleVectorInst>(cmp->getOperand(0)) ||
                isa<ShuffleVectorInst>(cmp->getOperand(1)))))
            roots.push_back(b);
        }
        if (i.getType()->isVectorTy() ||
            (isa<StoreInst>(i) && i.getOperand(0)->getType()->isVectorTy()))
          work.push_back(&i);
      }
  };
  collect();
  if (!roots.empty()) {
    lowerMasks(f, roots);
    roots.clear();
    work.clear();
    collect();
  }
  if (work.empty())
    return;
  auto features = f.getFnAttribute("target-features");
  StringRef flags = features.isValid() ? features.getValueAsString() : StringRef();
  if (usePacked && (a || x) && !f.hasFnAttribute(Attribute::NoImplicitFloat) &&
      !flags.contains(x ? "-sse2" : "-neon") && !flags.contains("+strict-align")) {
    SmallVector<StoreInst *> stores;
    for (auto *i : work)
      if (auto *s = dyn_cast<StoreInst>(i))
        stores.push_back(s);
    bool changed = false;
    bool avx = x && flags.contains("+avx2") && !flags.contains("-avx2");
    for (unsigned k = 0; k < stores.size(); ++k) {
      if (unsigned grouped = x && useBlocks ? packBlock(*stores[k]) : 0) {
        changed = true;
        k += grouped - 1;
      } else if (unsigned grouped = x && useRegions ? packRegion(*stores[k]) : 0) {
        changed = true;
        k += grouped - 1;
      } else if (unsigned copied = usePackedCopies ? packCopies(*stores[k], avx) : 0) {
        changed = true;
        k += copied - 1;
      } else
        changed |= packStore(*stores[k], avx);
    }
    if (changed) {
      work.clear();
      collect();
      if (work.empty())
        return;
    }
  }

  // Resolve operands recursively because block order need not be dominance
  // order. Create phi results first and connect their backedges afterwards.
  DenseMap<V, SmallVector<Value *>> lanes;
  auto laneAt = [&](auto &self, Value *v, unsigned j, unsigned depth) -> Value * {
    auto *t = dyn_cast<FixedVectorType>(v->getType());
    require(t && t->getNumElements() <= 64 && j < t->getNumElements() && depth < 256,
            "unsupported vector shape");
    auto *elem = t->getElementType();
    unsigned size = width(elem);
    require((elem->isIntegerTy() || elem->isPointerTy()) &&
                (size == 1 || size == 8 || size == 16 || size == 32 || size == 64),
            "unsupported vector element");
    if (auto *c = dyn_cast<Constant>(v)) {
      auto *part = c->getAggregateElement(j);
      require(part, "unsupported vector constant");
      return part;
    }
    auto *i = dyn_cast<Instruction>(v);
    require(i, "unsupported vector ABI");
    auto &parts = lanes[i];
    if (parts.empty())
      parts.resize(t->getNumElements());
    if (parts[j])
      return parts[j];
    IRBuilder<NoFolder> b(i);
    auto input = [&](unsigned k) { return self(self, i->getOperand(k), j, depth + 1); };
    Value *result = nullptr;
    if (auto *l = dyn_cast<LoadInst>(i); l && l->isSimple() && size >= 8) {
      auto *p = b.CreateConstGEP1_64(elem, l->getPointerOperand(), j);
      result = b.CreateAlignedLoad(elem, p, Align(1));
    } else if (auto *phi = dyn_cast<PHINode>(i))
      result = b.CreatePHI(elem, phi->getNumIncomingValues());
    else if (auto *bin = dyn_cast<BinaryOperator>(i)) {
      auto op = bin->getOpcode();
      require(op == Instruction::Add || op == Instruction::Sub || op == Instruction::Mul ||
                  op == Instruction::And || op == Instruction::Or || op == Instruction::Xor ||
                  op == Instruction::Shl || op == Instruction::LShr || op == Instruction::AShr,
              "unsupported vector binary operation");
      auto *left = input(0);
      result = b.CreateBinOp(op, left, input(1));
    } else if (auto *cmp = dyn_cast<ICmpInst>(i)) {
      auto *left = input(0);
      result = b.CreateICmp(cmp->getPredicate(), left, input(1));
    } else if (auto *sel = dyn_cast<SelectInst>(i)) {
      auto *cond = sel->getCondition()->getType()->isVectorTy() ? input(0) : sel->getCondition();
      auto *yes = input(1);
      result = b.CreateSelect(cond, yes, input(2));
    } else if (isa<SExtInst, ZExtInst, TruncInst>(i))
      result = b.CreateCast(cast<CastInst>(i)->getOpcode(), input(0), elem);
    else if (isa<FreezeInst>(i))
      result = b.CreateFreeze(input(0));
    else if (auto *g = dyn_cast<GetElementPtrInst>(i)) {
      auto get = [&](unsigned k) {
        return i->getOperand(k)->getType()->isVectorTy() ? input(k) : i->getOperand(k);
      };
      auto *base = get(0);
      SmallVector<Value *> indices;
      for (unsigned k = 1; k < i->getNumOperands(); ++k)
        indices.push_back(get(k));
      result = b.CreateGEP(g->getSourceElementType(), base, indices);
    } else if (auto *sh = dyn_cast<ShuffleVectorInst>(i)) {
      unsigned n = cast<FixedVectorType>(sh->getOperand(0)->getType())->getNumElements();
      int k = sh->getMaskValue(j);
      result = k < 0 ? PoisonValue::get(elem)
                     : self(self, sh->getOperand(k / n), k % n, depth + 1);
    } else if (auto *ins = dyn_cast<InsertElementInst>(i)) {
      auto *k = dyn_cast<ConstantInt>(ins->getOperand(2));
      require(k && k->getValue().ult(t->getNumElements()), "unsupported vector insertion");
      result = k->equalsInt(j) ? ins->getOperand(1) : input(0);
    } else if (auto *c = dyn_cast<CallInst>(i)) {
      auto id = c->getIntrinsicID();
      if (id == Intrinsic::abs) {
        auto *arg = input(0);
        auto *neg = b.CreateNeg(arg);
        auto *negative = b.CreateICmpSLT(arg, ConstantInt::get(elem, 0));
        return lanes[i][j] = b.CreateSelect(negative, neg, arg);
      }
      if ((id == Intrinsic::sadd_sat || id == Intrinsic::ssub_sat || id == Intrinsic::uadd_sat) &&
          (size == 8 || size == 16)) {
        bool sign = id != Intrinsic::uadd_sat;
        auto *left = b.CreateIntCast(input(0), b.getInt32Ty(), sign);
        auto *right = b.CreateIntCast(input(1), b.getInt32Ty(), sign);
        auto *val = id == Intrinsic::ssub_sat ? b.CreateSub(left, right) : b.CreateAdd(left, right);
        int low = sign ? -(1 << (size - 1)) : 0;
        auto *lo = b.getInt32(low);
        auto *hi = b.getInt32(low + (1 << size) - 1);
        val = b.CreateSelect(b.CreateICmpSLT(val, lo), lo, val);
        val = b.CreateSelect(b.CreateICmpSGT(val, hi), hi, val);
        return lanes[i][j] = b.CreateTrunc(val, elem);
      }
      if (id == Intrinsic::usub_sat) {
        auto *left = input(0);
        auto *right = input(1);
        // IRBuilder calls append in evaluation order. Put the comparison
        // next to the select regardless of the host C++ compiler.
        auto *diff = b.CreateSub(left, right);
        auto *below = b.CreateICmpULT(left, right);
        return lanes[i][j] = b.CreateSelect(below, ConstantInt::get(elem, 0), diff);
      }
      require(id == Intrinsic::smin || id == Intrinsic::smax ||
                  id == Intrinsic::umin || id == Intrinsic::umax,
              "unsupported vector intrinsic");
      auto *left = input(0);
      auto *right = input(1);
      auto pred = id == Intrinsic::smin ? CmpInst::ICMP_SLT
                  : id == Intrinsic::smax ? CmpInst::ICMP_SGT
                  : id == Intrinsic::umin ? CmpInst::ICMP_ULT : CmpInst::ICMP_UGT;
      result = b.CreateSelect(b.CreateICmp(pred, left, right), left, right);
    }
    require(result, "unsupported vector operation");
    // Recursive insertions may have moved the DenseMap.
    return lanes[i][j] = result;
  };
  SmallPtrSet<Instruction *, 32> remove;
  for (auto *i : work) {
    remove.insert(i);
    if (isa<StoreInst>(i))
      continue;
    auto *t = dyn_cast<FixedVectorType>(i->getType());
    require(t, "unsupported scalable vector");
    for (unsigned j = 0; j < t->getNumElements(); ++j)
      laneAt(laneAt, i, j, 0);
  }
  for (auto *i : work) {
    if (auto *s = dyn_cast<StoreInst>(i)) {
      auto *v = s->getValueOperand();
      auto *t = dyn_cast<FixedVectorType>(v->getType());
      require(s->isSimple() && t && width(t->getElementType()) >= 8,
              "unsupported vector store");
      IRBuilder<NoFolder> b(i);
      for (unsigned j = 0; j < t->getNumElements(); ++j) {
        auto *part = laneAt(laneAt, v, j, 0);
        auto *p = b.CreateConstGEP1_64(part->getType(), s->getPointerOperand(), j);
        b.CreateAlignedStore(part, p, Align(1));
      }
    } else if (auto *phi = dyn_cast<PHINode>(i)) {
      auto &parts = lanes[i];
      for (unsigned k = 0; k < phi->getNumIncomingValues(); ++k)
        for (unsigned j = 0; j < parts.size(); ++j)
          cast<PHINode>(parts[j])->addIncoming(laneAt(laneAt, phi->getIncomingValue(k), j, 0),
                                               phi->getIncomingBlock(k));
    }
    for (auto *u : i->users()) {
      auto *use = dyn_cast<Instruction>(u);
      require(use, "unsupported vector use");
      if (remove.contains(use))
        continue;
      auto &parts = lanes[i];
      Value *out = nullptr;
      if (auto *e = dyn_cast<ExtractElementInst>(use)) {
        auto *index = dyn_cast<ConstantInt>(e->getIndexOperand());
        require(index && index->getValue().ult(parts.size()), "unsupported vector extraction");
        out = parts[index->getZExtValue()];
      } else if (auto *bc = dyn_cast<BitCastInst>(use)) {
        auto *ty = bc->getType();
        require(ty->isIntegerTy() && width(ty) <= 64 && parts.front()->getType()->isIntegerTy(),
                "unsupported mask cast");
        IRBuilder<NoFolder> b(bc);
        out = ConstantInt::get(ty, 0);
        for (unsigned k = 0; k < parts.size(); ++k)
          out = b.CreateOr(out, b.CreateShl(b.CreateZExtOrTrunc(parts[k], ty),
                                            k * width(parts[k]->getType())));
      } else if (auto *c = dyn_cast<CallInst>(use)) {
        auto id = c->getIntrinsicID();
        auto op = id == Intrinsic::vector_reduce_add ? Instruction::Add
                  : id == Intrinsic::vector_reduce_and ? Instruction::And
                  : id == Intrinsic::vector_reduce_or ? Instruction::Or
                  : Instruction::Xor;
        require(op != Instruction::Xor || id == Intrinsic::vector_reduce_xor ||
                    id == Intrinsic::vector_reduce_umax,
                "unsupported vector reduction");
        IRBuilder<NoFolder> b(c);
        out = parts.front();
        for (auto *part : ArrayRef<Value *>(parts).drop_front())
          out = id == Intrinsic::vector_reduce_umax
                    ? b.CreateSelect(b.CreateICmpUGT(out, part), out, part)
                    : b.CreateBinOp(op, out, part);
      }
      require(out, "unsupported vector use");
      use->replaceAllUsesWith(out);
      remove.insert(use);
    }
  }
  for (auto *i : remove)
    i->dropAllReferences();
  for (auto *i : remove)
    i->eraseFromParent();
}
