// Included by llvm_object.cpp. Prove a stack object private before
// removing any writes. Track constant offsets exactly and unsigned,
// non-wrapping advances as suffixes of the object.
static unsigned discardFields(AllocaInst &obj, const DataLayout &dl) {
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
        if (call->getIntrinsicID() == Intrinsic::lifetime_start ||
            call->getIntrinsicID() == Intrinsic::lifetime_end)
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
    }
  if (removed)
    for (auto *g : reverse(cleanup))
      if (g->use_empty())
        g->eraseFromParent();
  return removed;
}

static unsigned discardPrivateFields(Function &f, const DataLayout &dl) {
  SmallVector<AllocaInst *, 8> objects;
  for (auto &i : f.getEntryBlock())
    if (auto *a = dyn_cast<AllocaInst>(&i))
      objects.push_back(a);
  unsigned removed = 0;
  for (auto *a : objects)
    removed += discardFields(*a, dl);
  return removed;
}
