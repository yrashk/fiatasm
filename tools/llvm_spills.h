// Included in Emitter. Positions are inclusive. All phis in a block
// write at the same position and their inputs live through the edge.
struct Segment {
  int start, end;
};
struct Range {
  V val;
  SmallVector<Segment, 4> live;
  unsigned priority = 0;
  bool pinned = false;
};
bool loopSpills = false;
unsigned joinedSpills = 0, prefixHits = 0, addressUses = 0;
struct Prefix {
  int home;
  bool emitted = false;
};
DenseMap<V, Prefix> prefixes;
DenseMap<V, SmallVector<V, 2>> prefixUsers;

// The ordinary store still happens. Only the instructions covered by
// the reservation may read this second copy.
int prefixDest(Instruction &i) {
  int dst = dest(&i, ret);
  if (dst == ret && !prefixes.empty()) {
    auto it = prefixes.find(&i);
    if (it != prefixes.end()) {
      it->second.emitted = true;
      dst = saved[-1 - it->second.home];
    }
  }
  return dst;
}

void withPrefixes(Instruction &i, V prev, int reg) {
  SmallVector<std::pair<V, int>, 4> restore;
  auto expose = [&](V v, int home) {
    int old = location(v);
    if (old >= 0) {
      restore.emplace_back(v, old);
      slot[v] = home;
    }
  };
  if (reg)
    expose(prev, reg);
  if (auto it = prefixUsers.find(&i); it != prefixUsers.end())
    for (auto v : it->second) {
      auto copy = prefixes.lookup(v);
      if (copy.emitted && location(v) >= 0) {
        expose(v, copy.home);
        ++prefixHits;
      }
    }
  instruction(i);
  for (auto [v, old] : restore)
    slot[v] = old;
}

void reservePrefixes(ArrayRef<Range *> spills, const DenseMap<V, int> &pos,
                     ArrayRef<int> depth, MutableArrayRef<unsigned> occupied,
                     unsigned palette) {
  for (auto *iv : spills) {
    auto *i = dyn_cast<Instruction>(iv->val);
    int start = iv->live.front().start;
    if (!depth[start] || !i ||
        !isa<GetElementPtrInst, TruncInst, SExtInst, ZExtInst>(i) ||
        !lateWrite(*i) || early.contains(i) || fold(i))
      continue;
    unsigned choices = palette & ~occupied[start];
    if (!choices)
      continue;
    int stop = std::min(start + 48, pos.lookup(i->getParent()->getTerminator()) - 1);
    SmallVector<const Instruction *, 8> users;
    auto add = [&](const User *u) {
      auto *op = dyn_cast<Instruction>(u);
      if (op && op->getParent() == i->getParent() && !op->isTerminator() &&
          !isa<PHINode, CallBase>(op) && !fold(op) &&
          pos.lookup(op) > start && pos.lookup(op) <= stop)
        users.push_back(op);
    };
    for (auto *u : i->users()) {
      if (auto *g = dyn_cast<GetElementPtrInst>(u); g && fold(g)) {
        for (auto *access : g->users())
          add(access);
      } else
        add(u);
    }
    llvm::sort(users, [&](auto *l, auto *r) { return pos.lookup(l) < pos.lookup(r); });
    int last = start, scanned = start;
    unsigned best = 0;
    for (auto *user : users) {
      while (scanned < pos.lookup(user) && choices)
        choices &= ~occupied[++scanned];
      if (!choices)
        break;
      best = choices;
      last = scanned;
    }
    if (!best)
      continue;
    int reg = std::countr_zero(best);
    for (int j = start; j <= last; ++j)
      occupied[j] |= 1u << reg;
    prefixes[i] = {-1 - reg};
    for (auto *user : users)
      if (pos.lookup(user) <= last)
        prefixUsers[user].push_back(i);
  }
}

// Prefer one stack home for both ends of a phi copy. All members of
// a set must be disjoint before the sets can be merged.
template <typename Frequency>
unsigned colorLoopSlots(ArrayRef<Range *> spills, ArrayRef<std::pair<int, Range *>> ordered,
                        const DenseMap<V, int> &pos, ArrayRef<int> depth,
                        Frequency frequency, int bytes) {
  struct Link {
    unsigned from, to, weight;
  };
  SmallVector<Link, 32> links;
  DenseMap<V, unsigned> index;
  for (unsigned i = 0; i < spills.size(); ++i)
    index[spills[i]->val] = i;
  for (unsigned i = 0; i < spills.size(); ++i)
    if (auto *phi = dyn_cast<PHINode>(spills[i]->val))
      for (unsigned j = 0; j < phi->getNumIncomingValues(); ++j) {
        int k = pos.lookup(phi->getIncomingBlock(j)->getTerminator());
        auto src = index.find(phi->getIncomingValue(j));
        if (depth[k] && src != index.end() && src->second != i)
          links.push_back({src->second, i, frequency(k)});
      }
  if (links.empty())
    return 0;
  std::stable_sort(links.begin(), links.end(),
                   [](Link l, Link r) { return l.weight > r.weight; });
  std::vector<SmallVector<unsigned, 2>> groups(spills.size());
  SmallVector<unsigned, 32> owner;
  for (unsigned i = 0; i < spills.size(); ++i) {
    owner.push_back(i);
    groups[i].push_back(i);
  }
  // Bound work on large joins. Declining a merge leaves both homes valid.
  unsigned joins = 0;
  size_t budget = 16 * depth.size();
  auto interfere = [&](unsigned a, unsigned b) {
    for (auto l : groups[a])
      for (auto r : groups[b])
        for (auto x : spills[l]->live)
          for (auto y : spills[r]->live) {
            if (!budget)
              return true;
            --budget;
            if (x.start <= y.end && y.start <= x.end)
              return true;
          }
    return false;
  };
  for (auto link : links) {
    unsigned a = owner[link.from], b = owner[link.to];
    if (a == b || interfere(a, b))
      continue;
    if (groups[a].size() > groups[b].size())
      std::swap(a, b);
    for (unsigned i : groups[a]) {
      owner[i] = b;
      groups[b].push_back(i);
    }
    groups[a].clear();
    ++joins;
  }
  // Scan 64 slots together. Assign sets in first-definition order.
  std::vector<std::vector<uint64_t>> taken;
  unsigned count = 0;
  for (auto entry : ordered) {
    auto &set = groups[owner[index.lookup(entry.second->val)]];
    if (set.empty())
      continue;
    unsigned bank = 0;
    uint64_t free = 0;
    for (;; ++bank) {
      // Limit scratch space to 32 bytes per position. The caller
      // overwrites all partial assignments with ordinary hull coloring.
      if (bank == 4)
        return 0;
      if (bank == taken.size())
        taken.emplace_back(depth.size());
      free = ~uint64_t(0);
      for (unsigned i : set)
        for (auto seg : spills[i]->live)
          for (int j = seg.start; j <= seg.end && free; ++j)
            free &= ~taken[bank][j];
      if (free)
        break;
    }
    auto dest = 64 * bank + std::countr_zero(free);
    count = std::max(count, dest + 1);
    for (unsigned i : set) {
      slot[spills[i]->val] = bytes + 8 * dest;
      for (auto seg : spills[i]->live)
        for (int j = seg.start; j <= seg.end; ++j)
          taken[bank][j] |= free & -free;
    }
    set.clear();
  }
  joinedSpills += joins;
  return count;
}

// Outside the ordinary allocation palette, x64 scalar instructions
// can use RAX for a spilled result, RDI for an input or address base
// and RSI for another operand. Track all three through the last read.
// A missing recipe or an untracked scratch use ends a reservation.
unsigned tempRanges = 0;
bool hasTemps = false;
enum TempRole : unsigned {
  ResultRole = 1,
  BaseRole = 2,
  RightRole = 4,
  EveryRole = 7
};

unsigned freeTemps(const Instruction &i, V candidate) {
  if (i.isTerminator() || isa<PHINode>(i))
    return 0;
  auto *t = i.getType();
  auto scalar = [](Type *t) { return t->isIntegerTy() || t->isPointerTy(); };
  if (!t->isVoidTy() && !scalar(t))
    return 0;
  // Aliases have no emission. Folded addresses and truncations read
  // their operands at the consumer, not here.
  if (aliases.contains(&i))
    return EveryRole;
  if (fold(&i))
    return isa<GetElementPtrInst, TruncInst>(i) ? EveryRole : 0;
  auto assigned = [&](V v) {
    if (auto root = aliases.lookup(v))
      v = root;
    return v == candidate || dest(v, -1) >= 0;
  };
  unsigned mask = assigned(&i) ? EveryRole : (BaseRole | RightRole);
  if (isa<ZExtInst, TruncInst, SExtInst, IntToPtrInst, PtrToIntInst,
          FreezeInst>(i))
    return mask;

  if (auto *g = dyn_cast<GetElementPtrInst>(&i)) {
    if (!lateWrite(i))
      return 0;
    if (!assigned(g->getPointerOperand()))
      mask &= ~BaseRole;
    if (!g->hasAllConstantIndices() &&
        (!plainScaled(*g) || !assigned(i.getOperand(1)) ||
         !i.getOperand(1)->getType()->isIntegerTy(64)))
      mask &= ~RightRole;
    return mask;
  }
  if (isa<LoadInst, StoreInst>(i)) {
    if (isa<StoreInst>(i)) {
      V value = i.getOperand(0);
      if (!scalar(value->getType()))
        return 0;
      if (auto *c = dyn_cast<TruncInst>(value); c && directStore(c))
        value = c->getOperand(0);
      mask = assigned(value) ? EveryRole : (BaseRole | ResultRole);
    }
    V ptr = i.getOperand(isa<StoreInst>(i));
    if (!assigned(ptr))
      mask &= ~BaseRole;
    // addressMode can use RAX to reload or widen the index.
    V index = foldedOffsets.lookup(ptr).index;
    if (index && (!assigned(index) || !index->getType()->isIntegerTy(64) ||
                  indices.contains(index)))
      mask &= ~ResultRole;
    return mask;
  }
  if (isa<BinaryOperator>(i)) {
    if (i.isIntDivRem() || (!t->isIntegerTy(32) && !t->isIntegerTy(64)))
      return 0;
    if (auto *prev = i.getPrevNode(); prev && loadRule(prev))
      return 0;
    if (i.isShift()) {
      if (!isa<ConstantInt>(i.getOperand(1)))
        return 0;
      if (!assigned(i.getOperand(0)) || i.getOpcode() == Instruction::AShr)
        mask &= ~BaseRole;
      return mask;
    }
    if (binary[i.getOpcode()].primitive >= 6)
      return 0;
  } else if (!bitCalls.contains(&i))
    return 0;
  if (!assigned(i.getOperand(0)))
    mask &= ~BaseRole;
  if (!assigned(i.getOperand(1)))
    mask &= ~RightRole;
  return mask;
}

void assignTemps(std::vector<Range *> &spills, const DenseMap<V, int> &pos,
                 ArrayRef<int> depth) {
  if (spills.empty() || joint != Default || blockValues || usesFP ||
      bitMode != 4)
    return;
  std::vector<unsigned char> busy(depth.size());
  for (auto *iv : spills) {
    if (iv->live.size() != 1 || iv->pinned || early.contains(iv->val) ||
        prefixes.contains(iv->val))
      continue;
    auto *def = dyn_cast<Instruction>(iv->val);
    if (!def || isa<PHINode>(def) || def->use_empty())
      continue;
    auto [begin, end] = iv->live.front();
    // Include the read position even for a definition with a late write.
    int first = pos.lookup(def);
    if (!depth[begin] || end <= first || end - first > 80 ||
        end >= pos.lookup(def->getParent()->getTerminator()))
      continue;
    unsigned choices = EveryRole;
    for (auto *i = def; i && choices && pos.lookup(i) <= end;
         i = i->getNextNode())
      choices &= freeTemps(*i, def) & ~busy[pos.lookup(i)];
    if (!choices)
      continue;
    // Append indices only after normal coloring. The original palette,
    // callee-save set and every later free-register mask stay unchanged.
    if (!hasTemps) {
      hasTemps = true;
      saved.insert(saved.end(), {ret, args[0], args[1]});
    }
    unsigned index = std::countr_zero(choices);
    slot[def] = -1 - int(saved.size() - 3 + index);
    for (int j = first; j <= end; ++j)
      busy[j] |= 1u << index;
    ++tempRanges;
  }
  if (hasTemps)
    std::erase_if(spills, [&](Range *iv) { return slot.contains(iv->val); });
}
