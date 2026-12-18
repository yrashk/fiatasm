// Included inside Emitter. Compare complete scalar self-loops before
// interval construction. Only the final allocator may commit a color.
DenseMap<V, unsigned> loopColors;
unsigned loopTrials = 0, loopWins = 0, loopOrders = 0, loopHomes = 0;

void planLoop(Loop &loop) {
  if (loop.getNumBlocks() != 1 || loop.getLoopLatch() != loop.getHeader())
    return;
  auto *bb = loop.getHeader();
  auto *branch = bb->getTerminator();
#if LLVM_VERSION_MAJOR >= 23
  if (!isa<CondBrInst>(branch))
#else
  if (!isa<BranchInst>(branch) || branch->getNumSuccessors() != 2)
#endif
    return;
  constexpr unsigned limit = 32;
  struct Node {
    Instruction *op;
    IssueCost cost;
    unsigned deps, users, prior, height, feedback;
    bool tie;
  } nodes[limit]{};
  unsigned n = 0, phis = 0, memory = 0, retained = 0;
  for (auto &i : *bb) {
    if (&i == branch)
      break;
    if (n == limit || i.getType()->isVectorTy())
      return;
    auto &v = nodes[n];
    v.op = &i;
    if (isa<PHINode>(i)) {
      if (!i.getType()->isIntegerTy() && !i.getType()->isPointerTy())
        return;
      ++phis;
    } else if (auto *s = dyn_cast<StoreInst>(&i)) {
      if (!s->isSimple() || s->getValueOperand()->getType()->isVectorTy())
        return;
      v.cost = {stackCost - loadCost, 1};
    } else if (isa<ICmpInst>(i)) {
      v.cost = {aluCost, 1};
      // Keep a fused latch comparison adjacent to its conditional jump.
      if (i.getNextNode() == branch)
        v.prior = (1u << n) - 1;
    } else {
      v.cost = LoopRewrites::timing(i);
      if (!v.cost.latency || i.mayHaveSideEffects())
        return;
    }
    if (i.mayReadOrWriteMemory()) {
      v.prior = memory;
      memory |= 1u << n;
    }
    if (isa<BinaryOperator>(i) && (i.getType()->isIntegerTy(32) ||
                                   i.getType()->isIntegerTy(64)))
      v.tie = canJointTie(i);
    ++n;
  }
  if (!phis || n < phis + 3 || phis > saved.size())
    return;
  auto index = [&](V val) {
    for (unsigned j = 0; j < n; ++j)
      if (nodes[j].op == val)
        return 1u << j;
    return 0u;
  };
  for (unsigned j = 0; j < n; ++j) {
    auto &v = nodes[j];
    if (j < phis) {
      v.feedback = index(cast<PHINode>(v.op)->getIncomingValueForBlock(bb));
      retained |= v.feedback;
    } else {
      for (Value *arg : v.op->operands())
        v.deps |= index(arg);
      for (unsigned m = v.deps; m; m &= m - 1)
        nodes[std::countr_zero(m)].users |= 1u << j;
    }
    for (auto *u : v.op->users())
      if (u == branch || cast<Instruction>(u)->getParent() != bb)
        retained |= 1u << j;
  }
  for (unsigned j = n; j-- > phis;) {
    auto &v = nodes[j];
    v.height += v.cost.latency;
    for (unsigned m = v.deps; m; m &= m - 1) {
      auto &p = nodes[std::countr_zero(m)];
      p.height = std::max(p.height, v.height);
    }
  }

  struct Plan {
    unsigned order[limit], color[limit], flags[limit];
    unsigned peak, work, finish;
    auto rank(unsigned regs) const {
      unsigned spill = peak > regs ? (peak - regs) * stackCost : 0;
      return std::tuple{finish + spill, work, peak};
    }
  };
  auto trial = [&](unsigned mode, bool ties) {
    Plan p{};
    unsigned done = (1u << phis) - 1, busy = done;
    p.peak = phis;
    for (unsigned j = 0; j < phis; ++j)
      p.color[j] = j;
    unsigned latency[limit]{};
    for (unsigned k = phis; k < n; ++k) {
      unsigned pick = k, dying = 0;
      std::pair<unsigned, unsigned> best{};
      for (unsigned j = phis; j < n; ++j) {
        auto &v = nodes[j];
        if ((done >> j & 1) || ((v.deps | v.prior) & ~done))
          continue;
        unsigned killed = 0;
        for (unsigned m = v.deps & ~retained; m; m &= m - 1) {
          unsigned src = std::countr_zero(m);
          if (!(nodes[src].users & ~(done | (1u << j))))
            killed |= 1u << src;
        }
        unsigned freed = std::popcount(killed);
        auto rank = mode == 2 ? std::pair{freed, v.height} : std::pair{v.height, freed};
        if (!mode || rank > best) {
          best = rank;
          pick = j;
          dying = killed;
        }
        if (!mode)
          break;
      }
      auto &v = nodes[pick];
      p.order[k] = pick;
      done |= 1u << pick;
      latency[pick] = v.cost.latency;
      p.work += v.cost.uops;
      unsigned freed = 0;
      for (unsigned m = dying; m; m &= m - 1)
        freed |= 1u << p.color[std::countr_zero(m)];
      bool tie = ties && v.tie && dying;
      bool late = tie || lateWrite(*v.op);
      unsigned candidates = ~(late ? busy & ~freed : busy);
      // A destructive operation without a legal donation needs a copy.
      // Reuse an input only at its last read in this schedule.
      if (tie) {
        candidates &= freed;
        p.flags[pick] = v.op->isShift() ? Ties : Both;
      }
      unsigned target = 0;
      for (unsigned j = 0; j < phis; ++j)
        if (nodes[j].feedback == (1u << pick))
          target |= 1u << p.color[j];
      if (target & candidates)
        candidates &= target;
      unsigned c = std::countr_zero(candidates);
      p.color[pick] = c;
      unsigned bit = v.op->getType()->isVoidTy() ? 0 : 1u << c;
      busy = (busy & ~freed) | bit;
      p.peak = std::max(p.peak, unsigned(std::popcount(busy | (late ? 0 : freed))));
      if (auto *op = dyn_cast<BinaryOperator>(v.op)) {
        bool literal = isa<ConstantInt>(op->getOperand(1));
        if (!literal && op->getOpcode() == Instruction::Add && !tie)
          latency[pick] = addressCost;
        if (localTies(op->getOpcode()) && !literal && !tie &&
            op->getOpcode() != Instruction::Add)
          p.work += edgeMoveWork;
      }
    }
    for (unsigned j = 0; j < phis; ++j)
      if (auto src = nodes[j].feedback)
        if (p.color[std::countr_zero(src)] != p.color[j])
          p.work += edgeMoveWork;

    // Simulate two trips so a long latch path delays its actual consumers.
    unsigned ready[limit]{}, work = 0;
    for (unsigned trip = 0; trip < 2; ++trip) {
      unsigned incoming[limit]{};
      for (unsigned j = 0; j < phis; ++j)
        if (auto src = nodes[j].feedback)
          incoming[j] = ready[std::countr_zero(src)];
      std::copy_n(incoming, phis, ready);
      for (unsigned k = phis; k < n; ++k) {
        unsigned j = p.order[k], start = work / 4;
        for (unsigned m = nodes[j].deps; m; m &= m - 1)
          start = std::max(start, ready[std::countr_zero(m)]);
        ready[j] = start + latency[j];
        p.finish = std::max(p.finish, ready[j]);
        work += nodes[j].cost.uops;
      }
    }
    return p;
  };

  Plan best = trial(0, false);
  bool won = false;
  ++loopTrials;
  for (unsigned mode = 0; mode < 3; ++mode)
    for (unsigned tied = !mode; tied <= 1; ++tied) {
      auto p = trial(mode, tied);
      if (p.rank(saved.size()) < best.rank(saved.size())) {
        best = p;
        won = true;
      }
    }
  if (!won)
    return;
  ++loopWins;
  bool moved = false;
  for (unsigned j = 0; j < n; ++j) {
    auto *op = nodes[j].op;
    if (best.flags[j])
      jointOps[op] = best.flags[j];
    if (!op->getType()->isVoidTy() && best.color[j] < saved.size())
      loopColors[op] = (best.color[j] + callee) % saved.size();
    moved |= j >= phis && best.order[j] != j;
  }
  if (moved) {
    ++loopOrders;
    for (unsigned k = phis; k < n; ++k)
      nodes[best.order[k]].op->moveBefore(*bb, branch->getIterator());
  }
}
