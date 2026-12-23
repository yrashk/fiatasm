// Included inside Emitter. A region has one exit and up to 16 definitions.
// Collect input edges once, including backedges, before changing any types.
struct Compatible {
  struct Node {
    Instruction *old;
    Instruction *wide;
    int op;
    unsigned start;
  };
  SmallVector<Node, 16> nodes;
  SmallVector<int, 32> edges;
  unsigned joins = 0, pairs = 0, external = 0;

  int index(Value *v) const {
    for (unsigned k = 0; k < nodes.size(); ++k)
      if (nodes[k].old == v)
        return k;
    return -1;
  }

  bool collect(Instruction *sink) {
    auto *root = cast<Instruction>(sink->getOperand(0));
    nodes.push_back({root, nullptr, -1, 0});
    for (unsigned k = 0; k < nodes.size(); ++k) {
      auto *i = nodes[k].old;
      nodes[k].start = edges.size();
      if (isa<PHINode>(i)) {
        if (i->getNumOperands() > 4)
          return false;
        ++joins;
      } else {
        nodes[k].op = mixedOp(i->getOpcode());
        pairs += !isa<Constant>(i->getOperand(0)) &&
                 !isa<Constant>(i->getOperand(1));
      }
      for (Value *v : i->operands()) {
        auto *child = dyn_cast<Instruction>(v);
        int id = -1;
        if (child && (isa<PHINode>(child) || mixedOp(child->getOpcode()) >= 0)) {
          id = index(v);
          if (id < 0) {
            if (nodes.size() == 16)
              return false;
            id = nodes.size();
            nodes.push_back({child, nullptr, -1, 0});
          }
        } else if (!isa<ConstantInt>(v)) {
          if (isa<Constant>(v) || (child && child->isTerminator()))
            return false;
          ++external;
        }
        edges.push_back(id);
      }
    }
    if (!pairs || !external || nodes.size() < 2)
      return false;
    // No new high bits may escape to a second observer.
    for (auto &n : nodes)
      for (auto *u : n.old->users())
        if (u != sink && index(u) < 0)
          return false;
    return true;
  }

  // Prove an inductive invariant. Each unknown starts with the proposed
  // exact home. A join intersects the edge guarantees. A failed exact
  // transfer can only weaken to a low slice, never regain high bits.
  unsigned solve(int j, unsigned exact) const {
    unsigned state[16];
    std::fill_n(state, nodes.size(), exact);
    bool changed;
    do {
      changed = false;
      for (unsigned k = 0; k < nodes.size(); ++k) {
        auto &n = nodes[k];
        auto input = [&](unsigned m) {
          int id = edges[n.start + m];
          return id < 0 ? exact : state[id];
        };
        unsigned result = exact;
        if (n.op < 0) {
          for (unsigned m = 0; m < n.old->getNumOperands(); ++m)
            if (input(m) == 1)
              result = 1;
        } else {
          unsigned a = std::countr_zero(input(0)), b = std::countr_zero(input(1));
          unsigned mask = compat[j][n.op][3 * a + b];
          if (!mask)
            return 0;
          result = mask & exact ? exact : 1;
        }
        if (state[k] != result) {
          state[k] = result;
          changed = true;
        }
      }
    } while (changed);
    return state[0];
  }

  // Report only phis that depend on themselves through selected edges.
  unsigned feedback() const {
    if (!joins)
      return 0;
    unsigned reach[16]{}, count = 0;
    for (unsigned k = 0; k < nodes.size(); ++k)
      for (unsigned m = 0; m < nodes[k].old->getNumOperands(); ++m) {
        int id = edges[nodes[k].start + m];
        if (id >= 0)
          reach[k] |= 1u << id;
      }
    for (unsigned k = 0; k < nodes.size(); ++k)
      for (unsigned i = 0; i < nodes.size(); ++i)
        if (reach[i] & (1u << k))
          reach[i] |= reach[k];
    for (unsigned k = 0; k < nodes.size(); ++k)
      count += nodes[k].op < 0 && (reach[k] & (1u << k));
    return count;
  }

  void emit(Instruction *sink, bool sign, bool exact) {
    auto *t = Type::getInt64Ty(sink->getContext());
    auto *placeholder = UndefValue::get(t);
    for (auto &n : nodes) {
      IRBuilder<NoFolder> b(n.old);
      if (n.op < 0)
        n.wide = b.CreatePHI(t, n.old->getNumOperands());
      else
        n.wide = cast<Instruction>(b.CreateBinOp(cast<BinaryOperator>(n.old)->getOpcode(),
                                                 placeholder, placeholder));
    }
    for (auto &n : nodes) {
      auto *phi = dyn_cast<PHINode>(n.old);
      for (unsigned m = 0; m < n.old->getNumOperands(); ++m) {
        int id = edges[n.start + m];
        Value *v = n.old->getOperand(m);
        if (id >= 0)
          v = nodes[id].wide;
        else if (auto *c = dyn_cast<ConstantInt>(v))
          v = ConstantInt::get(t, sign ? c->getValue().sext(64) : c->getValue().zext(64));
        else {
          IRBuilder<NoFolder> b(phi ? phi->getIncomingBlock(m)->getTerminator() : n.wide);
          v = sign ? b.CreateSExt(v, t) : b.CreateZExt(v, t);
        }
        if (phi)
          cast<PHINode>(n.wide)->addIncoming(v, phi->getIncomingBlock(m));
        else
          n.wide->setOperand(m, v);
      }
    }
    auto &root = nodes.front();
    if (exact && !isa<StoreInst>(sink)) {
      sink->replaceAllUsesWith(root.wide);
      sink->eraseFromParent();
    } else {
      IRBuilder<NoFolder> b(sink);
      sink->setOperand(0, b.CreateTrunc(root.wide, root.old->getType()));
    }
    for (auto &n : nodes)
      n.old->dropAllReferences();
    for (auto &n : nodes)
      n.old->eraseFromParent();
  }
};

bool useCompat = true;
unsigned compatibleGraphs = 0, compatiblePairs = 0, compatibleJoins = 0,
         compatibleSigned = 0, compatibleLow = 0, feedbackPhis = 0;

void compatibleRegion(Instruction *sink) {
  auto *root = dyn_cast<Instruction>(sink->getOperand(0));
  if (!root || (!isa<PHINode>(root) && mixedOp(root->getOpcode()) < 0))
    return;
  int j = mixIndex(root->getType());
  if (j < 0 || j == 3 || (x && j == 2))
    return; // Native x86 word operations already clear the high half.
  Compatible g;
  if (!g.collect(sink))
    return;
  auto price = demandCost[machine()][j];
  bool sign = isa<SExtInst>(sink);
  unsigned state = g.solve(j, sign ? 4 : 2);
  if (!state || (sign && state != 4))
    return;
  int gain = 0;
  for (auto &n : g.nodes) {
    if (n.op < 0)
      continue;
    if (r && useMixed && mixedProducer(*n.old, false).bits)
      continue;
    if (j < 2 && llvm::is_contained(zeroPreserving, StringRef(n.old->getOpcodeName())))
      continue;
    gain += price.zero;
  }
  if (sign) {
    gain += price.sign;
    for (auto &n : g.nodes)
      for (Value *v : n.old->operands())
        if (!isa<ConstantInt>(v) && g.index(v) < 0 &&
            !(v->hasOneUse() && isa<LoadInst>(v) && cast<LoadInst>(v)->isSimple()))
          gain -= int(price.sign);
  } else if (state == 1 && !isa<StoreInst>(sink))
    gain -= int(price.zero);
  if (gain <= 0)
    return;
  feedbackPhis += g.feedback();
  g.emit(sink, sign, state != 1);
  ++compatibleGraphs;
  compatibleJoins += g.joins;
  compatiblePairs += g.pairs;
  compatibleSigned += sign;
  compatibleLow += state == 1;
}
