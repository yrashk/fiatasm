// Included inside LoopRewrites. Pair two visits to a small loop without
// speculating a load, store or exit test from the next iteration.
  bool pairCycles = false;
  unsigned pairedCycles = 0;
  SmallVector<BasicBlock *, 12> cycleOrder{};

  static BasicBlock *otherEdge(BasicBlock *bb, BasicBlock *known) {
    auto *t = bb->getTerminator();
    if (t->getSuccessor(0) == known)
      return t->getSuccessor(1);
    return t->getSuccessor(1) == known ? t->getSuccessor(0) : nullptr;
  }

  // Both ordinary layout and pairing preserve explicitly weighted choices.
  static BasicBlock *triangleSide(Loop &loop) {
    if (!loop.isInnermost() || loop.getNumBlocks() != 3 || !loop.getLoopPreheader())
      return nullptr;
    auto *head = loop.getHeader(), *latch = loop.getLoopLatch();
    if (!latch || latch == head || !latch->phis().empty())
      return nullptr;
    for (auto *bb : loop.blocks()) {
      auto *t = bb->getTerminator();
      if (StringRef(t->getOpcodeName()) != "br" || t->getNumSuccessors() != 2 ||
          (bb != latch && t->getMetadata(LLVMContext::MD_prof)))
        return nullptr;
    }
    auto *side = otherEdge(head, latch);
    if (!side || side == head || side == latch || !loop.contains(side) ||
        side->getSinglePredecessor() != head || !side->phis().empty() ||
        !is_contained(successors(side), latch))
      return nullptr;
    return side;
  }

  static bool canRepeat(BasicBlock *bb) {
    if (bb->hasAddressTaken())
      return false;
    for (auto &i : *bb) {
      if (i.isTerminator() || isa<PHINode, BinaryOperator, CastInst, ICmpInst,
                         GetElementPtrInst, SelectInst>(i))
        continue;
      if (auto *load = dyn_cast<LoadInst>(&i); load && load->isSimple())
        continue;
      if (auto *store = dyn_cast<StoreInst>(&i); store && store->isSimple())
        continue;
      return false;
    }
    return true;
  }

  bool pairCycle(Loop &loop, DominatorTree &dt) {
    auto *side = triangleSide(loop);
    if (!side || !llvm::all_of(loop.blocks(), canRepeat))
      return false;
    auto *head = loop.getHeader(), *latch = loop.getLoopLatch();
    auto *exit = otherEdge(latch, head);
    if (!exit || loop.contains(exit) || head->size() + latch->size() + side->size() > 48)
      return false;
    auto *stop = otherEdge(side, latch);
    if (!stop || loop.contains(stop) || stop == exit ||
        stop->getSinglePredecessor() != side || !stop->phis().empty())
      return false;
    for (auto &p : head->phis())
      if (p.getNumIncomingValues() != 2)
        return false;
    for (auto &p : exit->phis())
      if (!loop.isLoopInvariant(p.getIncomingValueForBlock(latch)))
        return false;

    // Only the private side exit can export changing values. Check each
    // external use at the incoming edge for phi users.
    SmallVector<Instruction *, 8> live;
    for (auto *bb : {head, side, latch})
      for (auto &i : *bb) {
        bool outside = false;
        for (auto &u : i.uses()) {
          auto *user = dyn_cast<Instruction>(u.getUser());
          if (!user)
            return false;
          if (loop.contains(user))
            continue;
          auto *phi = dyn_cast<PHINode>(user);
          auto *at = phi ? phi->getIncomingBlock(u) : user->getParent();
          if (bb == latch || !dt.dominates(stop, at))
            return false;
          outside = true;
        }
        if (outside)
          live.push_back(&i);
      }

    auto *f = head->getParent();
    DenseMap<Value *, Value *> copy;
    for (auto *bb : {head, side, latch})
      copy[bb] = BasicBlock::Create(f->getContext(), "again", f, stop);
    auto mapped = [&](Value *v) -> Value * {
      auto *w = copy.lookup(v);
      return w ? w : v;
    };
    // Map each phi to its ORIGINAL backedge operand in one step. Chasing
    // the map recursively would serialize parallel recurrences such as swaps.
    for (auto &p : head->phis())
      copy[&p] = p.getIncomingValueForBlock(latch);
    for (auto *bb : {head, side, latch}) {
      auto *dst = cast<BasicBlock>(copy[bb]);
      for (auto &i : *bb) {
        if (isa<PHINode>(i))
          continue;
        auto *next = i.clone();
        for (auto &u : next->operands())
          if (bb != latch || u.get() != head)
            u.set(mapped(u.get()));
        next->insertInto(dst, dst->end());
        copy[&i] = next;
      }
    }
    auto *a = cast<BasicBlock>(copy[head]), *b = cast<BasicBlock>(copy[side]);
    auto *c = cast<BasicBlock>(copy[latch]);
    SmallVector<std::pair<PHINode *, Instruction *>, 8> merges;
    for (auto *v : live) {
      auto *p = IRBuilder<NoFolder>(&stop->front()).CreatePHI(v->getType(), 2, "last");
      v->replaceUsesWithIf(p, [&](Use &u) {
        auto *bb = cast<Instruction>(u.getUser())->getParent();
        return bb != a && bb != b && bb != c && !loop.contains(bb);
      });
      merges.emplace_back(p, v);
    }
    // A mapped value may itself be live (e.g. a swap). Install inputs
    // after all replacements so they keep referring to the original values.
    for (auto [p, v] : merges) {
      p->addIncoming(v, side);
      p->addIncoming(mapped(v), b);
    }
    for (auto &p : head->phis()) {
      unsigned j = p.getBasicBlockIndex(latch);
      p.setIncomingValue(j, mapped(p.getIncomingValue(j)));
      p.setIncomingBlock(j, c);
    }
    for (auto &p : exit->phis())
      p.addIncoming(p.getIncomingValueForBlock(latch), c);
    latch->getTerminator()->replaceUsesOfWith(head, a);
    cycleOrder.append({head, side, latch, a, b, c});
    ++pairedCycles;
    return true;
  }

  void repeatCycles(Function &f, DominatorTree &dt) {
    if (!pairCycles || f.hasOptSize())
      return;
    // Only disjoint innermost loops. Bound growth and dominance rebuilds.
    for (auto *loop : info.getLoopsInPreorder())
      if (pairCycle(*loop, dt)) {
        dt.recalculate(f);
        if (cycleOrder.size() == 8 * 6)
          break;
      }
    if (!cycleOrder.empty()) {
      require(!verifyFunction(f, &errs()), "invalid paired loop");
      info.releaseMemory();
      info.analyze(dt);
    }
  }

  static void groupCycles(SmallVectorImpl<BasicBlock *> &order,
                          SmallVectorImpl<BasicBlock *> &members, unsigned width) {
    if (members.empty())
      return;
    DenseMap<BasicBlock *, unsigned> group;
    for (unsigned i = 0; i < members.size(); ++i)
      group[members[i]] = i - i % width;
    SmallVector<BasicBlock *, 32> out;
    for (auto *bb : order) {
      auto it = group.find(bb);
      if (it == group.end()) {
        out.push_back(bb);
      } else if (unsigned k = it->second; members[k]) {
        out.append(members.begin() + k, members.begin() + k + width);
        members[k] = nullptr;
      }
    }
    require(out.size() == order.size() && out.front() == order.front(),
            "invalid loop grouping");
    order.swap(out);
  }
