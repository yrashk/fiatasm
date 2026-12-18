// Included inside Emitter. The Linux ABIs use two integer lanes for
// these small results. Keep lane zero in the ordinary allocation and
// give lane one a dedicated slot independent of instruction order.
DenseMap<V, int> highLane;
int returnBuffer = -1;
static bool pairType(Type *t) {
  if (auto *s = dyn_cast<StructType>(t))
    return s->getNumElements() == 2 && s->getElementType(0)->isIntegerTy(64) &&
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

// Recognize only exact templates and constraints. Inline assembly still
// creates a caller-save barrier. Preserve RBX across the CPUID instruction.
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
  if (x && op == "cmp $1, $2\ncmova $3, $0\n" &&
      spec == "=r,r,r,r,0,~{dirflag},~{fpsr},~{flags}" && c.arg_size() == 4 &&
      arg(0)->getType()->isIntegerTy(32) &&
      arg(1)->getType()->isIntegerTy(32) && c.getType()->isPointerTy() &&
      arg(2)->getType() == c.getType() && arg(3)->getType() == c.getType()) {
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

// Clang can turn struct copies into fixed-width vector loads and stores
// even with both vectorizers disabled. Split only plain integer transfers.
// Keep every load at its original program point, including across a phi.
void splitCopies(Function &f) {
  SmallVector<BitCastInst *> roots;
  SmallVector<Instruction *> work;
  auto collect = [&] {
    for (auto &bb : f)
      for (auto &i : bb) {
        if (auto *b = dyn_cast<BitCastInst>(&i);
            b && b->getType()->isIntegerTy() &&
            b->getOperand(0)->getType()->isVectorTy())
          roots.push_back(b);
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
  DenseMap<V, SmallVector<Value *>> lanes;
  for (auto *i : work) {
    if (isa<StoreInst>(i))
      continue;
    auto *t = dyn_cast<FixedVectorType>(i->getType());
    require(t && t->getNumElements() <= 32 &&
                (t->getElementType()->isIntegerTy() ||
                 t->getElementType()->isPointerTy()),
            "unsupported vector type");
    auto *elem = t->getElementType();
    unsigned size = width(elem);
    require(size == 8 || size == 16 || size == 32 || size == 64,
            "unsupported vector element");
    IRBuilder<NoFolder> b(i);
    auto &parts = lanes[i];
    for (unsigned j = 0; j < t->getNumElements(); ++j) {
      if (auto *l = dyn_cast<LoadInst>(i); l && l->isSimple()) {
        auto *p = b.CreateConstGEP1_64(elem, l->getPointerOperand(), j);
        parts.push_back(b.CreateAlignedLoad(elem, p, Align(1)));
      } else if (auto *phi = dyn_cast<PHINode>(i))
        parts.push_back(b.CreatePHI(elem, phi->getNumIncomingValues()));
      else
        throw std::runtime_error("unsupported vector operation");
    }
  }
  for (auto *i : work) {
    if (auto *s = dyn_cast<StoreInst>(i)) {
      auto it = lanes.find(s->getValueOperand());
      require(s->isSimple() && it != lanes.end(), "unsupported vector store");
      IRBuilder<NoFolder> b(i);
      unsigned j = 0;
      for (auto *v : it->second) {
        auto *p =
            b.CreateConstGEP1_64(v->getType(), s->getPointerOperand(), j++);
        b.CreateAlignedStore(v, p, Align(1));
      }
    } else if (auto *phi = dyn_cast<PHINode>(i)) {
      auto &parts = lanes[i];
      for (unsigned k = 0; k < phi->getNumIncomingValues(); ++k) {
        auto it = lanes.find(phi->getIncomingValue(k));
        require(it != lanes.end(), "unsupported vector phi");
        for (unsigned j = 0; j < parts.size(); ++j)
          cast<PHINode>(parts[j])->addIncoming(it->second[j],
                                               phi->getIncomingBlock(k));
      }
    }
    for (auto *u : i->users())
      require(isa<StoreInst, PHINode>(u), "unsupported vector use");
  }
  for (auto *i : work)
    i->dropAllReferences();
  for (auto *i : work)
    i->eraseFromParent();
}
