// Included inside Emitter. Compare scalar loop schedules before
// interval construction. Only the final allocator may commit a color.
DenseMap<V, unsigned> loopColors;
// A boundary value gets a downstream latency estimate and, if it feeds
// a phi, a preferred home shared by its alternative producers.
struct Demand {
  unsigned tail = 0, local = 0, home = 0;
};
bool localPaths = false, pricePaths = false;
struct Permutation {
  Instruction *original, *planned, *stop;
};
SmallVector<Permutation, 16> permutations;
void replayOrder(bool planned) {
  if (planned) {
    for (auto &step : permutations)
      step.planned->moveBefore(*step.stop->getParent(), step.stop->getIterator());
    return;
  }
  // Restore adjacent windows from right to left. The first instruction
  // of the next window can itself be this window's stopping point.
  for (size_t end = permutations.size(); end;) {
    auto *stop = permutations[end - 1].stop;
    size_t first = end - 1;
    while (first && permutations[first - 1].stop == stop)
      --first;
    for (size_t k = first; k < end; ++k) {
      auto &step = permutations[k];
      step.original->moveBefore(*stop->getParent(), stop->getIterator());
    }
    end = first;
  }
}
DenseMap<V, Demand> downstream;
unsigned pathBlocks = 0, pathWins = 0, pathEdges = 0;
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
  planBody(bb->front(), *branch, true);
}

void planBody(Instruction &first, Instruction &stop, bool self) {
  auto *bb = first.getParent();
  auto *branch = &stop;
  constexpr unsigned limit = 32;
  struct Node {
    Instruction *op;
    IssueCost cost;
    unsigned deps, users, prior, height, feedback, home, tail;
    bool tie, late;
  } nodes[limit]{};
  unsigned n = 0, phis = 0, memory = 0, retained = 0;
  for (auto it = first.getIterator(); &*it != branch; ++it) {
    auto &i = *it;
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
  if ((self && !phis) || n < phis + (self ? 3 : 2) || phis > saved.size())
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
      if (self)
        v.feedback = index(cast<PHINode>(v.op)->getIncomingValueForBlock(bb));
      retained |= v.feedback;
    } else {
      for (Value *arg : v.op->operands())
        v.deps |= index(arg);
      for (unsigned m = v.deps; m; m &= m - 1)
        nodes[std::countr_zero(m)].users |= 1u << j;
    }
    if (self) {
      for (auto *u : v.op->users())
        if (u == branch || cast<Instruction>(u)->getParent() != bb)
          retained |= 1u << j;
    } else {
      // Count uses outside the window, including side exits and backedges.
      for (auto *u : v.op->users())
        if (!index(u) || isa<PHINode>(u)) {
          retained |= 1u << j;
          break;
        }
      auto demand = downstream.lookup(v.op);
      v.home = demand.home;
      v.height = v.tail = demand.tail;
    }
  }
  // The order is forced if each operation must follow its predecessor.
  // Without a local donor the tied and untied trials are identical.
  bool forced = true, donor = false;
  for (unsigned j = phis; j < n; ++j) {
    auto &v = nodes[j];
    if (j > phis && !((v.deps | v.prior) & (1u << (j - 1))))
      forced = false;
    donor |= v.tie && (v.deps & ~retained);
  }
  if (self)
    ++loopTrials;
  else
    ++pathBlocks;
  if (forced && !donor)
    return;
  for (unsigned j = n; j-- > phis;) {
    auto &v = nodes[j];
    v.late = lateWrite(*v.op);
    v.height += v.cost.latency;
    for (unsigned m = v.deps; m; m &= m - 1) {
      auto &p = nodes[std::countr_zero(m)];
      p.height = std::max(p.height, v.height);
    }
  }

  // For a path window, score the time at its boundary including the
  // consumer chain in the next blocks. Local users are simulated below.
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
      bool late = tie || v.late;
      unsigned candidates = ~(late ? busy & ~freed : busy);
      // A destructive operation without a legal donation needs a copy.
      // Reuse an input only at its last read in this schedule.
      if (tie) {
        candidates &= freed;
        p.flags[pick] = v.op->isShift() ? Ties : Both;
      }
      unsigned target = 0;
      if (v.home)
        target = 1u << (v.home - 1);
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
    if (!self)
      for (unsigned j = phis; j < n; ++j)
        if (unsigned home = nodes[j].home)
          if (p.color[j] != home - 1)
            p.work += edgeMoveWork;
    for (unsigned j = 0; j < phis; ++j)
      if (auto src = nodes[j].feedback)
        if (p.color[std::countr_zero(src)] != p.color[j])
          p.work += edgeMoveWork;

    // Simulate two trips so a long latch path delays its actual consumers.
    unsigned ready[limit]{}, work = 0;
    for (unsigned trip = 0; trip < (self ? 2u : 1u); ++trip) {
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
        p.finish = std::max(p.finish, ready[j] + nodes[j].tail);
        work += nodes[j].cost.uops;
      }
    }
    return p;
  };

  Plan best = trial(0, false);
  bool won = false;
  for (unsigned mode = 0; mode < (forced ? 1u : 3u); ++mode)
    for (unsigned tied = !mode; tied <= unsigned(donor); ++tied) {
      auto p = trial(mode, tied);
      if (p.rank(saved.size()) < best.rank(saved.size())) {
        best = p;
        won = true;
      }
    }
  if (!won)
    return;
  if (self)
    ++loopWins;
  else
    ++pathWins;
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
    for (unsigned k = phis; k < n; ++k) {
      auto *op = nodes[best.order[k]].op;
      if (pricePaths)
        permutations.push_back({nodes[k].op, op, branch});
      else
        op->moveBefore(*bb, branch->getIterator());
    }
  }
}

// Walk each block once per sweep, including in nested loop forests.
// Only hints cross an edge. Never change control flow or memory order.
void planPaths(Function &f) {
  permutations.clear();
  downstream.clear();
  if (loops.info.empty())
    return;
  SmallVector<BasicBlock *, 64> blocks;
  for (auto &bb : f) {
    auto *loop = loopFor(&bb);
    if (!loop || loop->getNumBlocks() == 1)
      continue;
    blocks.push_back(&bb);
    if (localPaths)
      continue;
    unsigned color = 0;
    for (auto &phi : bb.phis())
      if (phi.getType()->isIntegerTy() || phi.getType()->isPointerTy())
        downstream[&phi].home = 1 + color++ % saved.size();
  }
  // Bound cyclic propagation. Restrict each edge to the same innermost
  // loop. Max takes the longer of competing successor chains.
  for (unsigned pass = 0; !localPaths && pass < 2; ++pass)
    for (auto *bb : llvm::reverse(blocks)) {
      auto *loop = loopFor(bb);
      for (auto &i : llvm::reverse(*bb)) {
        auto *phi = dyn_cast<PHINode>(&i);
        auto cost = LoopRewrites::timing(i);
        if (!phi && !cost.latency && !isa<ICmpInst>(i))
          continue;
        auto demand = downstream.lookup(&i);
        unsigned latency = phi ? 0 : cost.latency ? cost.latency : aluCost;
        unsigned tail = std::min(64u, latency + std::max(demand.tail, demand.local));
        for (Value *arg : i.operands()) {
          auto *src = dyn_cast<Instruction>(arg);
          if (!src || loopFor(src->getParent()) != loop)
            continue;
          auto &d = downstream[src];
          if (phi && demand.home && !d.home) {
            d.home = demand.home;
            ++pathEdges;
          }
          if (src->getParent() != bb || phi)
            d.tail = std::max(d.tail, tail);
          else
            d.local = std::max(d.local, tail);
        }
      }
    }
  for (auto *bb : blocks) {
    Instruction *first = nullptr;
    unsigned size = 0;
    for (auto it = bb->begin(); it != bb->end();) {
      auto &i = *it++;
      auto *store = dyn_cast<StoreInst>(&i);
      bool eligible = !i.getType()->isVectorTy() &&
          (isa<PHINode, ICmpInst>(i) ||
           (store && store->isSimple() && !store->getValueOperand()->getType()->isVectorTy()) ||
           (LoopRewrites::timing(i).latency && !i.mayHaveSideEffects()));
      if (first && (!eligible || size == 32)) {
        if (size >= 2)
          planBody(*first, i, false);
        first = nullptr;
        size = 0;
      }
      if (eligible) {
        if (!first)
          first = &i;
        ++size;
      }
    }
  }
}
