// Included inside Emitter by llvm-placement only. Compare whole stretches
// of pure integer work and unordered, nonvolatile reads within one block.
const char *sinkPolicy = std::getenv("FIAT_SINK");

void sinkWindow(ArrayRef<Instruction *> ops, Instruction &boundary, bool unary) {
  unsigned n = ops.size();
  if (n < 28 || n > 256 || llvm::count_if(ops, [](auto *op) {
        return isa<LoadInst>(op);
      }) < 3)
    return;

  struct Node {
    unsigned rank, last, uses = 0, inputs = 0;
  };
  SmallVector<Node, 128> graph;
  DenseMap<V, unsigned> pos;
  for (unsigned i = 0; i < n; ++i) {
    Node node{i, i};
    for (auto &v : ops[i]->operands())
      if (auto it = pos.find(v); it != pos.end()) {
        auto &source = graph[it->second];
        ++source.uses;
        source.last = i;
        ++node.inputs;
      }
    graph.push_back(node);
    pos[ops[i]] = i;
  }

  // A producer can move up to the earliest rank of its users. Break
  // ties in original order so every definition still precedes its uses.
  unsigned original = 0;
  SmallVector<unsigned, 128> order;
  for (unsigned i = n; i--;) {
    auto &node = graph[i];
    bool escapes = !ops[i]->hasNUses(node.uses);
    original += (escapes ? n : node.last) - i;
    node.last = escapes ? n : 0;
    order.push_back(i);
    if (!node.uses || (unary ? node.inputs > 1 :
        !isa<LoadInst, CastInst, GetElementPtrInst>(ops[i])))
      continue;
    node.rank = n;
    for (auto *user : ops[i]->users())
      if (auto it = pos.find(user); it != pos.end())
        node.rank = std::min(node.rank, graph[it->second].rank);
  }
  llvm::sort(order, [&](unsigned i, unsigned j) {
    return std::pair{graph[i].rank, i} < std::pair{graph[j].rank, j};
  });
  unsigned candidate = 0;
  for (unsigned i = n; i--;) {
    auto &node = graph[order[i]];
    candidate += std::max(i, node.last) - i;
    for (auto &v : ops[order[i]]->operands())
      if (auto it = pos.find(v); it != pos.end())
        graph[it->second].last = std::max(i, graph[it->second].last);
  }
  if (candidate < original)
    for (unsigned i : order)
      ops[i]->moveBefore(*boundary.getParent(), boundary.getIterator());
}

void sinkWindows(Function &f) {
  bool unary = StringRef(sinkPolicy) == "unary";
  require(unary || StringRef(sinkPolicy) == "reads", "invalid window policy");
  for (auto &bb : f) {
    if (bb.size() < 32)
      continue;
    SmallVector<Instruction *, 128> ops;
    for (auto &i : bb) {
      if (LoopRewrites::timing(i).latency || bitCalls.contains(&i))
        ops.push_back(&i);
      else {
        sinkWindow(ops, i, unary);
        ops.clear();
      }
    }
  }
}
