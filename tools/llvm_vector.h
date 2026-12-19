// Included inside Emitter. Follow each scalar result bit back through
// lane operations to an equality between one loaded byte and a scalar.
#include "llvm_masks.h"
struct ByteSource {
  Instruction *load;
  Value *pointer;
  unsigned blocks, index;
};
struct MaskTrace {
  SmallSetVector<Instruction *, 32> consumed;
  Value *needle = nullptr;

  static bool vectorOf(Value *v, unsigned lanes, unsigned bits) {
    auto *t = dyn_cast<FixedVectorType>(v->getType());
    return t && t->getNumElements() == lanes &&
           t->getElementType()->isIntegerTy(bits);
  }
  static StringRef intrinsic(CallInst *c) {
    require(c && c->getIntrinsicID() && !c->hasOperandBundles(),
            "unsupported mask call");
    return c->getCalledFunction()->getName();
  }
  static unsigned constant(Value *v) {
    auto *k = dyn_cast<ConstantInt>(v);
    require(k && k->getValue().ult(256), "unsupported mask index");
    return k->getZExtValue();
  }
  ByteSource source(Value *v, unsigned j) {
    // Shuffles select bytes, with no requirement that operands be adjacent.
    while (auto *sh = dyn_cast<ShuffleVectorInst>(v)) {
      consumed.insert(sh);
      require(sh->getType()->getElementType()->isIntegerTy(8) &&
                  isa<FixedVectorType>(sh->getType()) &&
                  j < cast<FixedVectorType>(sh->getType())->getNumElements() &&
                  sh->getMaskValue(j) >= 0,
              "undefined mask lane");
      unsigned n =
          cast<FixedVectorType>(sh->getOperand(0)->getType())->getNumElements();
      j = sh->getMaskValue(j);
      v = sh->getOperand(j / n);
      j %= n;
    }
    require(vectorOf(v, 16, 8) && j < 16, "unsupported byte source");
    if (auto *l = dyn_cast<LoadInst>(v)) {
      require(l->isSimple(), "volatile or atomic mask load");
      consumed.insert(l);
      return {l, l->getPointerOperand(), 1, j};
    }
    if (auto *b = dyn_cast<BitCastInst>(v)) {
      consumed.insert(b);
      v = b->getOperand(0);
    }
    auto *e = dyn_cast<ExtractValueInst>(v);
    require(e && e->getNumIndices() == 1, "unsupported interleaved load");
    auto *c = dyn_cast<CallInst>(e->getAggregateOperand());
    StringRef name = intrinsic(c);
    unsigned n = name == "llvm.aarch64.neon.ld2.v8i16.p0"   ? 2
                 : name == "llvm.aarch64.neon.ld4.v16i8.p0" ? 4
                                                            : 0;
    require(n && vectorOf(e, n == 2 ? 8 : 16, n == 2 ? 16 : 8),
            "unsupported interleaving");
    consumed.insert(c);
    consumed.insert(e);
    unsigned unit = n == 2 ? 2 : 1;
    return {c, c->getArgOperand(0), n,
            (j / unit * n + e->getIndices()[0]) * unit + j % unit};
  }
  ByteSource trace(Value *v, unsigned bit) {
    for (unsigned depth = 0; depth < 32; ++depth) {
      auto *i = dyn_cast<Instruction>(v);
      require(i && isa<FixedVectorType>(i->getType()),
              "unsupported mask value");
      consumed.insert(i);
      v = i->getOperand(0);
      if (isa<BitCastInst>(i))
        continue;
      if (auto *cmp = dyn_cast<ICmpInst>(i)) {
        require(cmp->getPredicate() == ICmpInst::ICMP_EQ,
                "unsupported mask comparison");
        for (int k : {0, 1}) {
          auto *sh = dyn_cast<ShuffleVectorInst>(cmp->getOperand(k));
          if (!sh ||
              !llvm::all_of(sh->getShuffleMask(), [](int m) { return m == 0; }))
            continue;
          auto *ins = dyn_cast<InsertElementInst>(sh->getOperand(0));
          if (!ins || constant(ins->getOperand(2)) ||
              !ins->getOperand(1)->getType()->isIntegerTy(8))
            continue;
          consumed.insert(sh);
          consumed.insert(ins);
          Value *byte = ins->getOperand(1);
          require(!needle || needle == byte, "mixed mask needles");
          needle = byte;
          return source(cmp->getOperand(1 - k), bit);
        }
        throw std::runtime_error("unsupported vector comparison");
      }
      if (isa<SExtInst>(i) && vectorOf(i, 16, 8) && vectorOf(v, 16, 1))
        bit /= 8;
      else if (isa<TruncInst>(i) && vectorOf(i, 8, 8) && vectorOf(v, 8, 16))
        bit += (bit / 8) * 8;
      else if (i->getOpcode() == Instruction::LShr && vectorOf(i, 8, 16)) {
        auto *c = dyn_cast<Constant>(i->getOperand(1));
        require(c && c->getSplatValue(), "nonuniform mask shift");
        unsigned shift = constant(c->getSplatValue());
        require(bit % 16 + shift < 16, "mask includes zero fill");
        bit += shift;
      } else if (auto *c = dyn_cast<CallInst>(i)) {
        auto name = intrinsic(c);
        bool left = name == "llvm.aarch64.neon.vsli.v8i8";
        require(left || name == "llvm.aarch64.neon.vsri.v16i8",
                "unsupported mask insert");
        unsigned shift = constant(c->getArgOperand(2));
        require(shift && shift < 8, "unsupported mask insert amount");
        if (left ? bit % 8 >= shift : bit % 8 + shift < 8) {
          v = c->getArgOperand(1);
          bit = left ? bit - shift : bit + shift;
        }
      } else
        throw std::runtime_error("unsupported mask operation");
    }
    throw std::runtime_error("mask expression too deep");
  }
};

DenseMap<V, unsigned> maskCalls;
Function *maskFn = nullptr;
void lowerMasks(Function &f, ArrayRef<BitCastInst *> roots) {
  auto features = f.getFnAttribute("target-features");
  require(!f.hasFnAttribute(Attribute::NoImplicitFloat) &&
              (!features.isValid() ||
               !features.getValueAsString().contains(x ? "-sse2" : "-neon")),
          "SIMD disabled for function");
  MaskTrace t;
  DominatorTree dom(f);
  for (auto *root : roots) {
    t.needle = nullptr;
    unsigned width = root->getType()->getIntegerBitWidth();
    require((x && (width == 16 || width == 32)) || (a && width == 64),
            "unsupported mask width");
    SmallVector<ByteSource, 2> loads;
    for (unsigned bit = 0; bit < width; ++bit) {
      auto src = t.trace(root->getOperand(0), bit);
      unsigned j = x ? bit / 16 : 0;
      if (loads.size() == j)
        loads.push_back(src);
      require(src.load == loads[j].load &&
                  (x ? src.blocks == 1 && src.index == bit % 16
                     : src.index == bit * src.blocks / 4),
              "unsupported mask permutation");
    }
    IRBuilder<NoFolder> sink(root);
    Value *result = nullptr;
    for (auto src : loads) {
      auto *def = dyn_cast<Instruction>(t.needle);
      require(!def || dom.dominates(def, src.load),
              "mask input unavailable at load");
      require(src.pointer->getType()->isPointerTy() &&
                  !src.pointer->getType()->getPointerAddressSpace(),
              "unsupported mask address");
      IRBuilder<NoFolder> b(src.load);
      if (!maskFn) {
        auto *ty = FunctionType::get(b.getInt64Ty(),
                                     {b.getPtrTy(), b.getInt8Ty()}, false);
        maskFn = Function::Create(ty, Function::ExternalLinkage, "fiat.mask",
                                  f.getParent());
      }
      // Use an internal marker to expose both scalar inputs to allocation.
      // Only the specific instructions recorded here bypass the ABI barrier.
      auto *call = b.CreateCall(maskFn, {src.pointer, t.needle});
      maskCalls[call] = src.blocks;
      Value *part = sink.CreateTruncOrBitCast(call, root->getType());
      result = result ? sink.CreateOr(result, sink.CreateShl(part, 16)) : part;
    }
    root->replaceAllUsesWith(result);
    t.consumed.insert(root);
  }
  // Preserve independently consumed bytes at the original memory point.
  SmallVector<ExtractElementInst *> extracts;
  for (auto *i : t.consumed)
    for (auto *u : i->users())
      if (auto *e = dyn_cast<ExtractElementInst>(u))
        extracts.push_back(e);
  for (auto *e : extracts) {
    auto src =
        t.source(e->getOperand(0), MaskTrace::constant(e->getOperand(1)));
    IRBuilder<NoFolder> b(src.load);
    auto *p = b.CreateConstGEP1_64(b.getInt8Ty(), src.pointer, src.index);
    e->replaceAllUsesWith(b.CreateLoad(b.getInt8Ty(), p));
    t.consumed.insert(e);
  }
  for (auto *i : t.consumed)
    for (auto *u : i->users())
      require(t.consumed.contains(dyn_cast<Instruction>(u)),
              "escaping mask intermediate");
  for (auto *i : t.consumed)
    i->dropAllReferences();
  for (auto *i : t.consumed)
    i->eraseFromParent();
}
// The comparison preserves the broadcast source. Track that value only
// within a straight-line region. Real calls can overwrite vector state.
V broadcast = nullptr;
unsigned maskCount = 0, reusedBroadcasts = 0;
void emitMask(CallInst &c, unsigned n, int out) {
  int base = read(c.getArgOperand(0), args[0]);
  V needle = c.getArgOperand(1);
  ++maskCount;
  if (needle == broadcast)
    ++reusedBroadcasts;
  else {
    int src = read(needle, args[1]);
    if (x) {
      byte(0x66);
      rex(1, src, false);
      byte(0x0f);
      byte(0x6e);
      mod(1, src); // movd xmm1, r32
      for (int b : {0x66, 0x0f, 0x60, 0xc9, 0x66, 0x0f, 0x61, 0xc9,
                    0x66, 0x0f, 0x70, 0xc9, 0})
        byte(b);
    } else
      word(0x4e010c04 | (src << 5)); // dup v4.16b, wN
    broadcast = needle;
  }
  if (x) {
    byte(0xf3);
    rex(0, base, false);
    byte(0x0f);
    byte(0x6f);
    mem(0, base, 0); // movdqu xmm0, [base]
    byte(0x66);
    byte(0x0f);
    byte(compareSSE);
    mod(0, 1);
    byte(0x66);
    rex(out, 0, false);
    byte(0x0f);
    byte(0xd7);
    mod(out, 0); // pmovmskb r32, xmm0
  } else {
    word((n == 1 ? 0x3dc00000 : n == 2 ? 0x4c408400 : 0x4c400000) |
         (base << 5));
    for (unsigned i = 0; i < n; ++i)
      word(compareNEON | (i << 5) | i);
    ArrayRef<unsigned> words = n == 1   ? ArrayRef<unsigned>(pack1)
                               : n == 2 ? ArrayRef<unsigned>(pack2)
                                        : ArrayRef<unsigned>(pack4);
    for (unsigned op : words.drop_back())
      word(op);
    word(words.back() | out); // fmov xN, dM
  }
}
