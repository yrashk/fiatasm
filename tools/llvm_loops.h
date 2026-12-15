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
  SmallVector<GetElementPtrInst *, 8> dead;
  unsigned latches = 0, sharedSteps = 0;
  // A taken backedge must imply the test in the generated induction
  // proof. Restrict the rewrite to a unique entry and unique latch.
  void adjustLatch(Loop &loop, BasicBlock *pre, BasicBlock *latch) {
    if (!latch)
      return;
    auto *br = latch->getTerminator();
    if (StringRef(br->getOpcodeName()) != "br" || br->getNumSuccessors() != 2 ||
        br->getSuccessor(0) != loop.getHeader() ||
        br->getSuccessor(1) == loop.getHeader())
      return;
    Value *guard = br->getOperand(0);
    if (auto *sel = dyn_cast<SelectInst>(guard)) {
      if (!sel->hasOneUse())
        return;
      auto zero = [](Value *v) {
        auto *c = dyn_cast<ConstantInt>(v);
        return c && c->isZero();
      };
      if (zero(sel->getFalseValue()))
        guard = sel->getTrueValue();
      else if (zero(sel->getTrueValue()))
        guard = sel->getFalseValue();
      else
        return;
    }
    auto *cmp = dyn_cast<ICmpInst>(guard);
    if (!cmp || !cmp->hasOneUse() || cmp->getParent() != latch)
      return;
    auto *iv = dyn_cast<PHINode>(cmp->getOperand(0));
    auto *bound = dyn_cast<ConstantInt>(cmp->getOperand(1));
    if (!iv || !bound || !iv->getType()->isIntegerTy(64) ||
        iv->getParent() != loop.getHeader() || iv->getNumIncomingValues() != 2)
      return;
    auto *seed = dyn_cast<ConstantInt>(iv->getIncomingValueForBlock(pre));
    auto *step = dyn_cast<BinaryOperator>(iv->getIncomingValueForBlock(latch));
    if (!seed || !step || step->getParent() != latch ||
        step->getOperand(0) != iv || !step->comesBefore(cmp))
      return;
    auto *amount = dyn_cast<ConstantInt>(step->getOperand(1));
    if (!amount)
      return;
    for (auto rule : latchPlans) {
      if (cmp->getPredicate() != rule.predicate ||
          step->getOpcode() != rule.opcode ||
          seed->getValue().getActiveBits() > rule.bits ||
          bound->getValue().getActiveBits() > rule.bits ||
          amount->getValue().getActiveBits() > rule.bits)
        continue;
      auto n = arithmetic(rule.adjust, bound->getZExtValue(),
                          amount->getZExtValue());
      // A previously unobserved final update must be wrapping even when
      // the source marked a dead overflow as poison.
      step->dropPoisonGeneratingFlags();
      IRBuilder<NoFolder> b(cmp);
      cmp->replaceAllUsesWith(
          b.CreateICmp(rule.predicate, step, b.getInt64(n)));
      cmp->eraseFromParent();
      ++latches;
      return;
    }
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
      // Reuse the same proven address update for a latch access to
      // base[step(iv)]. Avoid keeping a second base/index pair live.
      for (auto *u : step->users()) {
        auto *other = dyn_cast<GetElementPtrInst>(u);
        if (other && other->getParent() == latch &&
            other->getNumIndices() == 1 &&
            other->getPointerOperand() == g.getPointerOperand() &&
            other->getSourceElementType() == g.getSourceElementType() &&
            !other->use_empty()) {
          other->replaceAllUsesWith(next);
          dead.push_back(other);
          ++sharedSteps;
        }
      }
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
  struct Link {
    BinaryOperator *op;
    Value *input;
  };
  unsigned coupled = 0, congested = 0;

  // Recover a second chain feeding each update of the first. The links
  // run backwards, from the latch outputs to the two header phis.
  void couple(PHINode &phi, BasicBlock *bb, ArrayRef<Link> chain, unsigned regs) {
    if (phi.getParent() != bb || !phi.getType()->isIntegerTy(64) ||
        chain.size() % 2)
      return;
    unsigned opcode = chain.front().op->getOpcode();
    auto *plan = llvm::find_if(coupledPlans, [&](auto &p) {
      return p.source == opcode && p.count == chain.size();
    });
    if (plan == std::end(coupledPlans))
      return;
    Value *seed = nullptr;
    PHINode *base = nullptr;
    for (unsigned i = 0; i < chain.size(); ++i) {
      auto *op = dyn_cast<BinaryOperator>(chain[i].input);
      if (!op || op->getParent() != bb || op->getOpcode() != opcode ||
          (i && !op->hasNUses(2)))
        return;
      Value *a = op->getOperand(0), *b = op->getOperand(1);
      if (i + 1 < chain.size()) {
        if (b == chain[i + 1].input)
          std::swap(a, b);
        if (a != chain[i + 1].input)
          return;
      } else {
        if (!isa<PHINode>(a))
          std::swap(a, b);
        base = dyn_cast<PHINode>(a);
        if (!base || base == &phi || base->getParent() != bb ||
            base->getIncomingValueForBlock(bb) != chain.front().input)
          return;
      }
      if (!isa<ZExtInst, Argument>(b))
        return;
      seed = b;
    }
    // A use before the merge still needs the original prefix.
    for (auto *u : chain.front().input->users())
      if (u != base && u != chain.front().op &&
          cast<Instruction>(u)->getParent() == bb)
        return;
    // Reserve four slots for the two local sums, the shifted carry
    // and a merge temporary. Count distinct boundary values once.
    SmallPtrSet<Value *, 16> live;
    for (auto &i : *bb) {
      if (isa<PHINode>(i)) {
        live.insert(&i);
        continue;
      }
      if (isa<CallBase>(i))
        return;
      for (Value *v : i.operands())
        if (isa<Argument>(v) || (isa<Instruction>(v) &&
                                 cast<Instruction>(v)->getParent() != bb))
          live.insert(v);
      for (auto *u : i.users())
        if (cast<Instruction>(u)->getParent() != bb)
          live.insert(&i);
    }
    if (live.size() + 4 > regs) {
      ++congested;
      return;
    }

    // Start the local computation with the first input as both seeds.
    auto *first = cast<Instruction>(chain.back().input);
    auto *last = cast<Instruction>(chain.front().input);
    auto *root = chain.front().op;
    first->replaceAllUsesWith(seed);
    chain.back().op->replaceAllUsesWith(seed);
    first->eraseFromParent();
    chain.back().op->eraseFromParent();
    for (auto item : chain.drop_back()) {
      item.op->dropPoisonGeneratingFlags();
      cast<Instruction>(item.input)->dropPoisonGeneratingFlags();
    }
    IRBuilder<NoFolder> builder(root->getNextNode());
    auto build = [&](unsigned op, Value *l, Value *r) {
      return builder.CreateBinOp(static_cast<Instruction::BinaryOps>(op), l, r);
    };
    auto *u = build(plan->first, base, last);
    Value *index = base;
    if (plan->shift)
      index = builder.CreateShl(index, plan->shift);
    Value *incoming = plan->mix ? build(plan->mix, &phi, index) : &phi;
    auto *w = build(plan->finish, incoming, root);
    last->replaceUsesWithIf(u, [&](Use &use) {
      return use.getUser() != u && use.getUser() != root;
    });
    root->replaceUsesWithIf(w, [&](Use &use) { return use.getUser() != w; });
    ++coupled;
  }

  unsigned pairs = 0;
  // Factor independent inputs out of the path from a header phi back
  // to itself. Keep each partial result live for one instruction only.
  void shorten(PHINode &phi, BasicBlock *latch, unsigned regs,
               bool pairSchedule) {
    if (!phi.getType()->isIntegerTy())
      return;
    auto *root = dyn_cast<BinaryOperator>(phi.getIncomingValueForBlock(latch));
    if (!root || root->getParent() != latch)
      return;
    unsigned opcode = root->getOpcode();
    if (!pairSchedule &&
        (!phi.getType()->isIntegerTy(64) || phi.getParent() != latch ||
         !llvm::any_of(coupledPlans, [&](auto &p) { return p.source == opcode; })))
      return;
    unsigned cost = feedbackCost(opcode, phi.getType()->getIntegerBitWidth());
    if (!cost)
      return;
    SmallVector<Link, 16> chain;
    auto *cur = root;
    for (;;) {
      if (chain.size() == 16)
        return;
      Value *a = cur->getOperand(0), *b = cur->getOperand(1);
      auto link = [&](Value *v) {
        auto *op = dyn_cast<BinaryOperator>(v);
        return op && op->getParent() == latch && op->getOpcode() == opcode &&
               op->hasOneUse();
      };
      if (b == &phi || (a != &phi && !link(a)))
        std::swap(a, b);
      if (isa<Constant>(b) || b == &phi)
        return;
      chain.push_back({cur, b});
      if (a == &phi)
        break;
      if (!link(a))
        return;
      cur = cast<BinaryOperator>(a);
    }
    // Only the independent pair schedule uses x86 register costs.
    if (chain.size() < 2)
      return;
    // If every input consumes the preceding input, a parallel chain
    // still sets the pace. Pairing adds a step after the last input.
    bool serial = true;
    for (unsigned j = 1; j < chain.size(); ++j) {
      auto *input = dyn_cast<Instruction>(chain[j - 1].input);
      if (!input || input->getParent() != latch ||
          !llvm::is_contained(input->operands(), chain[j].input)) {
        serial = false;
        break;
      }
    }
    if (serial) {
      couple(phi, latch, chain, regs);
      return;
    }
    if (!pairSchedule || chain.size() / 2 * cost < 2)
      return;
    Value *acc = &phi;
    for (unsigned j = chain.size(); j >= 2; j -= 2) {
      auto [left, a] = chain[j - 1];
      auto [right, b] = chain[j - 2];
      left->moveBefore(*latch, right->getIterator());
      // Regrouping changes intermediate overflows and disjointness.
      left->dropPoisonGeneratingFlags();
      right->dropPoisonGeneratingFlags();
      left->setOperand(0, a);
      left->setOperand(1, b);
      right->setOperand(0, acc);
      right->setOperand(1, left);
      acc = right;
      ++pairs;
    }
  }

  void optimize(Function &f, unsigned regs, bool pairSchedule) {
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
      for (auto *g : dead)
        g->eraseFromParent();
      dead.clear();
      adjustLatch(*loop, pre, latch);
      if (latch)
        for (auto &phi : loop->getHeader()->phis())
          shorten(phi, latch, regs, pairSchedule);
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
