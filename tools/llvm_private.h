// Included by llvm_object.cpp. Prove a stack object private before
// removing any writes. Track constant offsets exactly and unsigned,
// non-wrapping advances as suffixes of the object.
static unsigned discardFields(AllocaInst &obj, const DataLayout &dl,
                              SmallPtrSetImpl<StoreInst *> &local) {
  if (!obj.isStaticAlloca() || obj.getAddressSpace() != 0 ||
      dl.getPointerSizeInBits(0) != 64 || dl.getIndexSizeInBits(0) != 64)
    return 0;
  auto size = obj.getAllocationSize(dl);
  if (!size || size->isScalable() || *size > 4096 || *size == 0)
    return 0;
  unsigned limit = size->getFixedValue();
  struct Path {
    Value *address;
    unsigned low;
    bool fixed;
  };
  struct Access {
    unsigned first, last;
    StoreInst *write;
  };
  SmallVector<Path, 8> paths{{&obj, 0, true}};
  SmallVector<GetElementPtrInst *, 8> cleanup;
  SmallVector<Access, 8> reads, writes;
  unsigned visits = 0;
  while (!paths.empty()) {
    auto [v, low, fixed] = paths.pop_back_val();
    for (Use &use : v->uses()) {
      // Bound the walk and the final pairwise interval check.
      if (++visits > 256)
        return 0;
      User *u = use.getUser();
      if (auto *g = dyn_cast<GetElementPtrInst>(u)) {
        if (!g->isInBounds() || use.getOperandNo() != 0)
          return 0;
        APInt disp(64, 0);
        if (g->accumulateConstantOffset(dl, disp)) {
          if (disp.ugt(limit - low))
            return 0;
          paths.push_back({g, low + unsigned(disp.getZExtValue()), fixed});
#if LLVM_VERSION_MAJOR >= 19
        } else if (g->hasNoUnsignedWrap()) {
          // Inbounds alone still permits a negative index.
          paths.push_back({g, low, false});
#endif
        } else
          return 0;
        cleanup.push_back(g);
        continue;
      }
      if (auto *call = dyn_cast<CallInst>(u))
        if (!call->hasOperandBundles() &&
            (call->getIntrinsicID() == Intrinsic::lifetime_start ||
             call->getIntrinsicID() == Intrinsic::lifetime_end))
          continue;
      auto *w = dyn_cast<StoreInst>(u);
      auto *r = dyn_cast<LoadInst>(u);
      // Storing the address itself escapes the object.
      if (w ? !w->isSimple() || use.getOperandNo() != w->getPointerOperandIndex()
            : !r || !r->isSimple())
        return 0;
      Type *type = w ? w->getValueOperand()->getType() : r->getType();
      auto bytes = dl.getTypeStoreSize(type);
      if (bytes.isScalable() || bytes > limit - low)
        return 0;
      unsigned end = fixed ? low + unsigned(bytes.getFixedValue()) : limit;
      (w ? writes : reads).push_back({low, end, w});
    }
  }
  unsigned removed = 0;
  for (auto w : writes)
    if (!llvm::any_of(reads, [&](auto r) {
          return w.first < r.last && r.first < w.last;
        })) {
      w.write->eraseFromParent();
      ++removed;
    } else
      local.insert(w.write);
  if (removed)
    for (auto *g : reverse(cleanup))
      if (g->use_empty())
        g->eraseFromParent();
  return removed;
}

static unsigned discardPrivateFields(Function &f, const DataLayout &dl,
                                     SmallPtrSetImpl<StoreInst *> &local) {
  SmallVector<AllocaInst *, 8> objects;
  for (auto &i : f.getEntryBlock())
    if (auto *a = dyn_cast<AllocaInst>(&i))
      objects.push_back(a);
  unsigned removed = 0;
  for (auto *a : objects)
    removed += discardFields(*a, dl, local);
  return removed;
}

// A read can move past a store to a private object when its address
// cannot derive from that object. Follow every path backwards to the
// read. Reject a cycle through the destination that would repeat it.
static bool canDelay(LoadInst &ld, Instruction &first,
                     const SmallPtrSetImpl<StoreInst *> &local) {
  Value *base = ld.getPointerOperand();
  unsigned bases = 16;
  while (auto *g = dyn_cast<GetElementPtrInst>(base)) {
    if (!bases--)
      return false;
    base = g->getPointerOperand();
  }
  if (!isa<LoadInst, GlobalVariable, Argument>(base))
    return false;

  auto *from = ld.getParent(), *to = first.getParent();
  SmallPtrSet<BasicBlock *, 32> seen{to};
  SmallVector<BasicBlock *, 32> work{to};
  unsigned budget = 256, edges = 256;
  bool reached = false;
  while (!work.empty()) {
    auto *bb = work.pop_back_val();
    auto end = bb == to ? first.getIterator() : bb->end();
    auto start = bb == from ? std::next(ld.getIterator()) : bb->begin();
    for (auto it = start; it != end; ++it) {
      if (!budget--)
        return false;
      if (auto *s = dyn_cast<StoreInst>(&*it); s && local.contains(s))
        continue;
      if (auto *other = dyn_cast<LoadInst>(&*it); other && !other->isSimple())
        return false;
      if (it->mayHaveSideEffects() || isa<CallBase, FenceInst>(&*it))
        return false;
    }
    if (bb == from) {
      reached = true;
      continue;
    }
    for (auto *pred : predecessors(bb)) {
      if (pred == to || !edges--)
        return false;
      if (seen.insert(pred).second)
        work.push_back(pred);
    }
  }
  return reached;
}

// Move only to a single consumer block. Include private zero extensions
// that would otherwise keep the load live at the original point.
static unsigned delayPrivateReads(Function &f,
                                  const SmallPtrSetImpl<StoreInst *> &local) {
  SmallVector<LoadInst *, 16> todo;
  for (auto &bb : f)
    for (auto &i : bb)
      if (auto *l = dyn_cast<LoadInst>(&i);
          l && l->isSimple() && !l->use_empty() && !l->hasNUsesOrMore(5) &&
          l->getType()->isIntegerTy())
        todo.push_back(l);
  unsigned moved = 0;
  for (auto *ld : todo) {
    Instruction *first = nullptr;
    SmallVector<ZExtInst *, 4> extensions;
    auto *from = ld->getParent();
    for (auto *use : ld->users()) {
      auto *dst = dyn_cast<Instruction>(use);
      if (auto *z = dyn_cast_or_null<ZExtInst>(dst);
          z && z->getParent() == from && z->hasOneUse()) {
        extensions.push_back(z);
        dst = dyn_cast<Instruction>(*z->user_begin());
      }
      if (!dst || isa<PHINode>(dst) || dst->getParent() == from ||
          (first && first->getParent() != dst->getParent())) {
        first = nullptr;
        break;
      }
      if (!first || dst->comesBefore(first))
        first = dst;
    }
    if (!first || !canDelay(*ld, *first, local))
      continue;
    auto &to = *first->getParent();
    auto *g = dyn_cast<GetElementPtrInst>(ld->getPointerOperand());
    if (g && g->hasOneUse() && g->getParent() == from && g->hasAllConstantIndices())
      g->moveBefore(to, first->getIterator());
    ld->moveBefore(to, first->getIterator());
    for (auto *ext : extensions)
      ext->moveBefore(to, first->getIterator());
    ++moved;
  }
  return moved;
}
