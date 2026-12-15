// Scalar IR rewrites before allocation. No change to edges or block order.
#pragma once
struct LoopRewrites {
  const DataLayout &dl;
  unsigned hoists = 0, recurs = 0, shared = 0, forwarded = 0,
           invariantReads = 0, splitBases = 0;
  struct Cell {
    Value *base;
    uint64_t offset;
    unsigned size;
    Value *value;
    bool written = false;
  };
  Cell cell(Value *p, Value *v) {
    APInt offset(64, 0);
    if (auto *g = dyn_cast<GetElementPtrInst>(p);
        g && g->hasAllConstantIndices()) {
      APInt n(64, 0);
      if (g->accumulateConstantOffset(dl, n)) {
        offset = n;
        p = g->getPointerOperand();
      }
    }
    return {p, offset.getZExtValue(), width(v->getType()) / 8, v};
  }
  // Different symbolic bases may alias. With the same base, check both
  // circular distances so an interval wrapping past UINT64_MAX is safe.
  static bool separate(const Cell &a, const Cell &b) {
    return a.base == b.base && b.offset - a.offset >= a.size &&
           a.offset - b.offset >= b.size;
  }
  void share(BasicBlock &bb, SmallVectorImpl<Cell> &known) {
    for (auto &i : make_early_inc_range(bb)) {
      auto *load = dyn_cast<LoadInst>(&i);
      auto *store = dyn_cast<StoreInst>(&i);
      if (!load && !store) {
        if (i.mayWriteToMemory() ||
            isa<CallBase, FenceInst, AtomicRMWInst, AtomicCmpXchgInst>(i))
          known.clear();
        continue;
      }
      Value *v = load ? static_cast<Value *>(load) : store->getValueOperand();
      Value *p = load ? load->getPointerOperand() : store->getPointerOperand();
      if (!(load ? load->isSimple() : store->isSimple()) ||
          p->getType()->getPointerAddressSpace() ||
          !v->getType()->isIntegerTy() ||
          !(v->getType()->isIntegerTy(8) || v->getType()->isIntegerTy(16) ||
            v->getType()->isIntegerTy(32) || v->getType()->isIntegerTy(64))) {
        known.clear();
        continue;
      }
      Cell c = cell(p, v);
      if (store) {
        llvm::erase_if(known, [&](auto &old) {
          return separateByte != Source::Old || !separate(c, old);
        });
        if (sameByte != Source::Stored)
          continue;
        c.written = true;
      } else {
        auto it = llvm::find_if(known, [&](auto &old) {
          return c.base == old.base && c.offset == old.offset &&
                 c.size == old.size;
        });
        if (it != known.end()) {
          if (!it->written)
            ++shared;
          else
            ++forwarded;
          load->replaceAllUsesWith(it->value);
          load->eraseFromParent();
          continue;
        }
      }
      if (known.size() == 8)
        known.erase(known.begin());
      known.push_back(c);
    }
  }
  static uint64_t arithmetic(unsigned op, uint64_t l, uint64_t r) {
    switch (op) {
    case 0:
      return l + r;
    case 1:
      return l - r;
    case 2:
      return l * r;
    }
    throw std::runtime_error("unknown recurrence primitive");
  }
  // Split one invariant operand from an otherwise varying i64 index.
  // Keep constants available to the immediate/address folders.
  GetElementPtrInst *split(GetElementPtrInst *g, Loop &loop, BasicBlock *pre) {
    if (g->getNumIndices() != 1 ||
        !loop.isLoopInvariant(g->getPointerOperand()) ||
        !g->getType()->isPointerTy() ||
        g->getType()->getPointerAddressSpace() ||
        dl.getIndexSizeInBits(0) != 64)
      return g;
    auto *op = dyn_cast<BinaryOperator>(g->getOperand(1));
    if (!op || !op->hasOneUse() || !op->getType()->isIntegerTy(64) ||
        !loop.contains(op))
      return g;
    for (auto rule : splits) {
      if (rule.opcode != op->getOpcodeName())
        continue;
      auto *fixed = op->getOperand(rule.side);
      auto *varying = op->getOperand(1 - rule.side);
      if (isa<Constant>(fixed) || !loop.isLoopInvariant(fixed) ||
          loop.isLoopInvariant(varying))
        continue;
      IRBuilder<NoFolder> before(pre->getTerminator()), here(g);
      if (rule.op == 1)
        fixed = before.CreateNeg(fixed);
      else if (rule.op != 0)
        continue;
      auto *base = before.CreateGEP(g->getSourceElementType(),
                                    g->getPointerOperand(), fixed);
      auto *newGep = cast<GetElementPtrInst>(
          here.CreateGEP(g->getSourceElementType(), base, varying));
      g->replaceAllUsesWith(newGep);
      g->eraseFromParent();
      op->eraseFromParent();
      ++splitBases;
      return newGep;
    }
    return g;
  }
  bool induction(GetElementPtrInst &g, Loop &loop, BasicBlock *pre,
                 BasicBlock *latch) {
    if (!latch || g.getNumIndices() != 1 ||
        !loop.isLoopInvariant(g.getPointerOperand()) ||
        !g.getSourceElementType()->isSized() || !g.getType()->isPointerTy() ||
        g.getType()->getPointerAddressSpace())
      return false;
    auto *iv = dyn_cast<PHINode>(g.getOperand(1));
    if (!iv || iv->getParent() != loop.getHeader() ||
        iv->getNumIncomingValues() != 2 || !iv->getType()->isIntegerTy(64))
      return false;
    auto *step = dyn_cast<BinaryOperator>(iv->getIncomingValueForBlock(latch));
    if (!step || step->getParent() != latch || step->getOperand(0) != iv)
      return false;
    auto *amount = dyn_cast<ConstantInt>(step->getOperand(1));
    if (!amount)
      return false;
    auto stride = dl.getTypeAllocSize(g.getSourceElementType());
    if (stride.isScalable() || dl.getIndexSizeInBits(0) != 64)
      return false;
    for (auto rule : recurrences) {
      if (rule.opcode != step->getOpcodeName())
        continue;
      uint64_t delta =
          arithmetic(rule.update, 0,
                     arithmetic(rule.combine, amount->getZExtValue(),
                                stride.getFixedValue()));
      // Avoid adding a pointer phi for an already foldable single load.
      bool replaces = iv->hasNUses(2) && step->hasOneUse();
      if (!replaces && g.hasOneUse() && stride.getFixedValue() <= 8)
        continue;
      IRBuilder<NoFolder> before(pre->getTerminator()),
          header(&loop.getHeader()->front()), back(step);
      auto *start =
          before.CreateGEP(g.getSourceElementType(), g.getPointerOperand(),
                           iv->getIncomingValueForBlock(pre));
      auto *ptr = header.CreatePHI(g.getType(), 2);
      auto *next = back.CreateGEP(back.getInt8Ty(), ptr, back.getInt64(delta));
      ptr->addIncoming(start, pre);
      ptr->addIncoming(next, latch);
      g.replaceAllUsesWith(ptr);
      g.eraseFromParent();
      if (replaces) {
        iv->setIncomingValueForBlock(latch, PoisonValue::get(iv->getType()));
        step->eraseFromParent();
        iv->eraseFromParent();
      }
      ++recurs;
      return true;
    }
    return false;
  }
  LoopInfo info;
  void optimize(Function &f) {
    info.releaseMemory();
    bool hasPhi = false;
    SmallVector<Cell, 8> known;
    for (auto &bb : f) {
      // Carry facts only down an unambiguous path in layout order.
      if (bb.getSinglePredecessor() != bb.getPrevNode())
        known.clear();
      share(bb, known);
      hasPhi |= !bb.phis().empty();
    }
    if (!hasPhi)
      return;
    DominatorTree dt(f);
    info.analyze(dt);
    auto order = info.getLoopsInPreorder();
    for (auto *loop : reverse(order)) {
      auto *pre = loop->getLoopPreheader();
      if (!pre)
        continue;
      auto *latch = loop->getLoopLatch();
      bool clean = true;
      SmallVector<GetElementPtrInst *, 16> geps;
      for (auto *bb : loop->blocks())
        for (auto &i : *bb) {
          if (i.mayWriteToMemory() || isa<CallBase, FenceInst>(i) ||
              (isa<LoadInst>(i) && !cast<LoadInst>(i).isSimple()))
            clean = false;
          if (auto *g = dyn_cast<GetElementPtrInst>(&i))
            geps.push_back(g);
        }
      for (auto *g : geps) {
        if (g->use_empty())
          continue;
        if (llvm::all_of(g->operands(),
                         [&](Value *v) { return loop->isLoopInvariant(v); })) {
          g->moveBefore(*pre, pre->getTerminator()->getIterator());
          ++hoists;
        } else
          induction(*split(g, *loop, pre), *loop, pre, latch);
      }
      // A preheader enters the header unconditionally. Never speculate a
      // body load on the zero-iteration path or across a possible write.
      if (clean)
        for (auto &i : make_early_inc_range(*loop->getHeader())) {
          if (auto *l = dyn_cast<LoadInst>(&i);
              l && loop->isLoopInvariant(l->getPointerOperand())) {
            l->moveBefore(*pre, pre->getTerminator()->getIterator());
            ++invariantReads;
          }
        }
    }
  }
};
