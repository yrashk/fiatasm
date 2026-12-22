// Scalar IR rewrites before allocation. Optional cycle pairing changes the CFG.
#pragma once
#include "llvm_schedule.h"
#include "llvm_carry.h"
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
  void share(BasicBlock &bb, SmallVectorImpl<Cell> &known,
             SmallVectorImpl<Instruction *> *observers) {
    for (auto &i : make_early_inc_range(bb)) {
      auto *load = dyn_cast<LoadInst>(&i);
      auto *store = dyn_cast<StoreInst>(&i);
      if (observers && (store || isa<SExtInst, ZExtInst, ICmpInst, GetElementPtrInst>(i)))
        observers->push_back(&i);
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
  bool useCarry = false;
  unsigned carries = 0, doubleCarries = 0, retained = 0;

  // Replace an observed state with its own inductive transition. The
  // second recurrence can remain observable in its original coordinates.
  void carry(Loop &loop, BasicBlock *pre, BasicBlock *latch) {
    auto *header = loop.getHeader();
    auto step = [&](PHINode *p) -> BinaryOperator * {
      if (p->getParent() != header || p->getNumIncomingValues() != 2)
        return nullptr;
      auto *op = dyn_cast<BinaryOperator>(p->getIncomingValueForBlock(latch));
      if (!op || op->getOperand(0) != p || !loop.contains(op) ||
          !loop.isLoopInvariant(op->getOperand(1)) ||
          isa<UndefValue>(op->getOperand(1)) ||
          isa<UndefValue>(p->getIncomingValueForBlock(pre)))
        return nullptr;
      return op;
    };
    for (auto &p : header->phis()) {
      if (!p.getType()->isIntegerTy(64) || !p.hasNUses(2))
        continue;
      auto *dx = step(&p);
      if (!dx || !dx->hasOneUse())
        continue;
      auto it = p.user_begin();
      auto *view = dyn_cast<BinaryOperator>(*it == dx ? *++it : *it);
      if (!view || view->getOperand(0) != &p || !loop.contains(view) ||
          view->use_empty())
        continue;
      Value *y = view->getOperand(1);
      if (isa<UndefValue>(y))
        continue;
      PHINode *q = nullptr;
      BinaryOperator *dy = nullptr;
      if (!loop.isLoopInvariant(y)) {
        q = dyn_cast<PHINode>(y);
        if (!q || q == &p || !(dy = step(q)))
          continue;
      }
      for (auto law : carryLaws) {
        if (law.first != dx->getOpcode() || law.observe != view->getOpcode() ||
            law.second != (dy ? dy->getOpcode() : 0))
          continue;
        IRBuilder<> before(pre->getTerminator()), head(&header->front()),
            back(latch->getTerminator());
        auto op = [](unsigned code) { return static_cast<Instruction::BinaryOps>(code); };
        auto *initial = before.CreateBinOp(op(law.observe), p.getIncomingValueForBlock(pre),
                                          q ? q->getIncomingValueForBlock(pre) : y);
        Value *delta = dx->getOperand(1);
        if (law.prep)
          delta = before.CreateBinOp(op(law.prep), delta, dy ? dy->getOperand(1) : y);
        auto *state = head.CreatePHI(p.getType(), 2);
        auto *next = back.CreateBinOp(op(law.update), law.flip ? delta : state,
                                    law.flip ? state : delta);
        state->addIncoming(initial, pre);
        state->addIncoming(next, latch);
        view->replaceAllUsesWith(state);
        view->eraseFromParent();
        auto remove = [&](PHINode *phi, BinaryOperator *update) {
          phi->removeIncomingValue(latch, false);
          update->eraseFromParent();
          phi->eraseFromParent();
        };
        remove(&p, dx);
        if (q) {
          ++doubleCarries;
          if (q->hasOneUse() && dy->hasOneUse())
            remove(q, dy);
          else
            ++retained;
        }
        ++carries;
        return; // One change per loop. The phi iterator is invalid now.
      }
    }
  }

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

  // Discover a connected set of feedback expressions from its outputs.
  // Work only inside a single block. A leaf outside the grammar stays
  // where it was computed. Intermediate results cannot escape.
  bool decompose(PHINode &start, BasicBlock *bb, unsigned regs) {
    if (!start.getType()->isIntegerTy(64))
      return false;
    auto *root = dyn_cast<BinaryOperator>(start.getIncomingValueForBlock(bb));
    if (!root || root->getParent() != bb)
      return false;
    auto accepts = [](const SplitLaw &rule, unsigned op) {
      return op == rule.join || op == rule.inverse;
    };
    auto *law = llvm::find_if(splitLaws, [&](auto &rule) {
      return accepts(rule, root->getOpcode());
    });
    if (law == std::end(splitLaws))
      return false;

    constexpr unsigned limit = 4;
    SmallVector<Value *, 16> work{&start};
    SmallPtrSet<PHINode *, limit> states;
    SmallPtrSet<BinaryOperator *, 32> nodes, outputs;
    while (!work.empty()) {
      auto *i = dyn_cast<Instruction>(work.pop_back_val());
      if (!i || i->getParent() != bb)
        continue;
      if (auto *p = dyn_cast<PHINode>(i)) {
        if (!states.insert(p).second)
          continue;
        auto *out = dyn_cast<BinaryOperator>(p->getIncomingValueForBlock(bb));
        if (states.size() > limit || !out || out->getParent() != bb ||
            !accepts(*law, out->getOpcode()) || !outputs.insert(out).second)
          return false;
        work.push_back(out);
      } else if (auto *op = dyn_cast<BinaryOperator>(i);
                 op && accepts(*law, op->getOpcode()) && nodes.insert(op).second) {
        if (nodes.size() > 64)
          return false;
        work.push_back(op->getOperand(0));
        work.push_back(op->getOperand(1));
      }
    }
    if (states.size() < 2 || nodes.size() < 3 * states.size())
      return false;
    for (auto *op : nodes)
      for (auto *u : op->users()) {
        auto *user = cast<Instruction>(u);
        if (auto *bin = dyn_cast<BinaryOperator>(user); bin && nodes.contains(bin))
          continue;
        if (!outputs.contains(op) ||
            (user->getParent() == bb && !isa<PHINode>(user)))
          return false;
      }

    // Each row describes how many copies of each incoming value occur
    // in this expression. The offline laws justify collecting these
    // terms separately from the local DAG, including repeated paths.
    using Row = std::array<int, limit>;
    SmallDenseMap<Value *, Row, 16> rows;
    SmallVector<PHINode *, limit> inputs;
    SmallVector<BinaryOperator *, 16> order;
    SmallPtrSet<Value *, 16> live;
    for (auto &i : *bb) {
      if (auto *p = dyn_cast<PHINode>(&i)) {
        live.insert(p);
        if (states.contains(p)) {
          Row basis{};
          basis[inputs.size()] = 1;
          rows[p] = basis;
          inputs.push_back(p);
        }
        continue;
      }
      if (isa<CallBase>(i))
        return false;
      for (Value *v : i.operands())
        if (isa<Argument>(v) || (isa<Instruction>(v) &&
                                 cast<Instruction>(v)->getParent() != bb))
          live.insert(v);
      for (auto *u : i.users())
        if (cast<Instruction>(u)->getParent() != bb)
          live.insert(&i);
      auto *op = dyn_cast<BinaryOperator>(&i);
      if (!op || !nodes.contains(op))
        continue;
      order.push_back(op);
      auto row = rows.lookup(op->getOperand(0));
      auto rhs = rows.lookup(op->getOperand(1));
      for (unsigned k = 0; k < inputs.size(); ++k) {
        int n = row[k] + (op->getOpcode() == law->inverse ? -rhs[k] : rhs[k]);
        if (n < -64 || n > 64)
          return false;
        row[k] = law->repeat == Repeat::Parity ? n % 2
                 : law->repeat == Repeat::Once ? int(n != 0) : n;
      }
      rows[op] = row;
    }
    // The new outputs replace the incoming states on the backedge.
    // Charge for their local parts, a scale and a merge temporary.
    for (auto *out : outputs)
      live.erase(out);
    if (live.size() + states.size() + 2 > regs) {
      ++congested;
      return false;
    }

    // A null local value denotes the proven identity. Keep the original
    // arithmetic in place and bypass identity operations where possible.
    DenseMap<Value *, Value *> local;
    for (auto *p : inputs)
      local[p] = nullptr;
    auto part = [&](Value *v) { return local.contains(v) ? local.lookup(v) : v; };
    auto *unit = ConstantInt::get(start.getType(), law->unit);
    for (auto *op : order) {
      auto *l = part(op->getOperand(0)), *r = part(op->getOperand(1));
      if (!r || (!l && op->getOpcode() == law->join)) {
        local[op] = r ? r : l;
        continue;
      }
      op->dropPoisonGeneratingFlags();
      op->setOperand(0, l ? l : unit);
      op->setOperand(1, r);
    }
    IRBuilder<NoFolder> builder(order.back()->getNextNode());
    auto join = [&](Value *l, Value *r) -> Value * {
      if (!l || !r)
        return l ? l : r;
      return builder.CreateBinOp(static_cast<Instruction::BinaryOps>(law->join), l, r);
    };
    for (auto *p : inputs) {
      auto *out = cast<BinaryOperator>(p->getIncomingValueForBlock(bb));
      auto row = rows.lookup(out);
      Value *incoming = nullptr;
      for (unsigned k = 0; k < inputs.size(); ++k) {
        int n = row[k];
        if (!n)
          continue;
        Value *v = inputs[k];
        if (n > 1 && std::has_single_bit(unsigned(n)))
          v = builder.CreateShl(v, std::countr_zero(unsigned(n)));
        else if (n != 1)
          v = builder.CreateMul(v, builder.getInt64(n));
        incoming = join(incoming, v);
      }
      auto *result = join(incoming, part(out));
      if (result == out)
        continue;
      out->replaceUsesWithIf(result ? result : unit, [&](Use &use) {
        auto *user = cast<Instruction>(use.getUser());
        return user->getParent() != bb || isa<PHINode>(user);
      });
    }
    for (auto *op : reverse(order))
      if (op->use_empty())
        op->eraseFromParent();
    ++coupled;
    return true;
  }

  unsigned pairs = 0;
  // Factor independent inputs out of the path from a header phi back
  // to itself. Keep each partial result live for one instruction only.
  void shorten(PHINode &phi, BasicBlock *latch) {
    if (!phi.getType()->isIntegerTy())
      return;
    auto *root = dyn_cast<BinaryOperator>(phi.getIncomingValueForBlock(latch));
    if (!root || root->getParent() != latch)
      return;
    unsigned opcode = root->getOpcode();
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
    if (serial || chain.size() / 2 * cost < 2)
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

  unsigned scheduled = 0, pressureWins = 0, declined = 0;
  unsigned functionIndex = 0;
  raw_ostream *scheduleLog = nullptr;
  bool sourceOrder = false, learned = false;
  static constexpr unsigned windowLimit = 16;
  // Compare source order with two stable topological orders. Keep all
  // operands, flags and users. Simple loads keep their relative order.
  static IssueCost timing(Instruction &i) {
    if (auto *l = dyn_cast<LoadInst>(&i))
      return l->isSimple() ? IssueCost{loadCost, 1} : IssueCost{};
    if (isa<GetElementPtrInst>(i))
      return {simpleAddressCost, 1};
    if (isa<ZExtInst, SExtInst, TruncInst>(i))
      return {aluCost, 1};
    if (i.isShift() && !isa<ConstantInt>(i.getOperand(1)))
      return {};
    return issueCost(i.getOpcode());
  }

  void schedule(ArrayRef<Instruction *> ops) {
    unsigned n = ops.size();
    if (n < 5)
      return;
    struct Node {
      unsigned deps, users, height, prior, uses;
      IssueCost cost;
      bool escapes;
    } node[windowLimit]{};
    unsigned loads = 0;
    for (unsigned i = 0; i < n; ++i) {
      node[i].cost = timing(*ops[i]);
      if (isa<LoadInst>(ops[i])) {
        node[i].prior = loads;
        loads |= 1u << i;
      }
      for (unsigned j = 0; j < i; ++j)
        if (auto uses = llvm::count(ops[i]->operands(), ops[j])) {
          node[j].uses += uses;
          node[i].deps |= 1u << j;
          node[j].users |= 1u << i;
        }
    }
    for (unsigned i = n; i--;) {
      node[i].height += node[i].cost.latency;
      node[i].escapes = !ops[i]->hasNUses(node[i].uses);
      for (unsigned j = 0; j < i; ++j)
        if (node[i].deps & (1u << j))
          node[j].height = std::max(node[j].height, node[i].height);
    }
    struct Plan {
      unsigned order[windowLimit], peak, finish;
    };
    enum Order { Source, Critical, Pressure };
    auto plan = [&](Order mode) {
      Plan p{};
      unsigned done = 0, live = 0, work = 0, multiplier = 0;
      unsigned ready[windowLimit]{}, loadPort[2]{};
      for (unsigned k = 0; k < n; ++k) {
        std::pair<unsigned, unsigned> best{};
        unsigned pick = k, after = 0;
        for (unsigned i = 0; i < n; ++i) {
          unsigned bit = 1u << i;
          if ((done & bit) || ((node[i].deps | node[i].prior) & ~done))
            continue;
          unsigned next = live | bit;
          for (unsigned d = node[i].deps; d; d &= d - 1) {
            unsigned j = std::countr_zero(d);
            if (!node[j].escapes && !(node[j].users & ~(done | bit)))
              next &= ~(1u << j);
          }
          unsigned room = windowLimit - std::popcount(next);
          auto rank = mode == Pressure ? std::pair{room, node[i].height}
                                       : std::pair{node[i].height, room};
          if (rank > best) {
            best = rank;
            pick = i;
            after = next;
          }
          if (mode == Source)
            break;
        }
        p.order[k] = pick;
        done |= 1u << pick;
        live = after;
        p.peak = std::max(p.peak, unsigned(std::popcount(live)));
        // Estimate earliest completion with four-wide dispatch and
        // one pipelined integer multiplier. Independent work may issue
        // while earlier operations wait for their inputs.
        auto &op = node[pick];
        unsigned start = std::max(work / 4, ready[pick]);
        if (ops[pick]->getOpcode() == Instruction::Mul) {
          start = std::max(start, multiplier);
          multiplier = start + 1;
        }
        if (isa<LoadInst>(ops[pick])) {
          auto &port = loadPort[loadPort[0] <= loadPort[1] ? 0 : 1];
          start = std::max(start, port);
          port = start + 1;
        }
        work += op.cost.uops;
        unsigned end = start + op.cost.latency;
        p.finish = std::max(p.finish, end);
        for (unsigned u = op.users; u; u &= u - 1) {
          auto &t = ready[std::countr_zero(u)];
          t = std::max(t, end);
        }
      }
      return p;
    };
    // Keep adjacent load/consumer pairs available to the memory
    // operand selector, including pairs straddling the window.
    auto preserves = [&](const Plan &p) {
      if (!loads && !isa_and_nonnull<LoadInst>(ops.front()->getPrevNode()))
        return true;
      for (unsigned k = 0; k < n; ++k) {
        unsigned i = p.order[k];
        auto *prev = ops[i]->getPrevNode();
        if (isa_and_nonnull<LoadInst>(prev) &&
            (isa<LoadInst>(ops[i]) ||
             llvm::is_contained(ops[i]->operands(), prev)) &&
            (k ? p.order[k - 1] + 1 != i : i != 0))
          return false;
      }
      return !isa<LoadInst>(ops.back()) || p.order[n - 1] == n - 1;
    };
    Plan source = plan(Source), best = source;
    for (Order mode : {Critical, Pressure}) {
      Plan candidate = plan(mode);
      if (candidate.peak <= source.peak && candidate.finish <= source.finish &&
          std::tie(candidate.finish, candidate.peak) <
              std::tie(best.finish, best.peak) &&
          preserves(candidate))
        best = candidate;
    }
    if (best.peak == source.peak && best.finish == source.finish)
      return;
    // The offline learner sees paired binaries. The online decision
    // needs only facts already computed for this legal candidate.
    if (learned || scheduleLog) {
      bool mul = llvm::any_of(ops, [](Instruction *i) {
        return i->getOpcode() == Instruction::Mul;
      });
      unsigned key = (loads != 0) | (unsigned(mul) << 1) |
                     (unsigned(source.peak >= 4) << 2) |
                     (unsigned(best.peak < source.peak) << 3);
      if (scheduleLog)
        *scheduleLog << "schedule " << functionIndex << " " << key << "\n";
      else if (!(scheduleMask & (1u << key))) {
        ++declined;
        return;
      }
    }
    auto *stop = ops.back()->getNextNode();
    for (unsigned i = 0; i < n; ++i)
      ops[best.order[i]]->moveBefore(*stop->getParent(), stop->getIterator());
    ++scheduled;
    pressureWins += best.peak < source.peak;
  }

  void scheduleLoop(Loop &loop) {
    for (auto *bb : loop.blocks()) {
      SmallVector<Instruction *, windowLimit> window;
      for (auto &i : *bb) {
        if (!timing(i).latency) {
          schedule(window);
          window.clear();
          continue;
        }
        if (window.size() == windowLimit) {
          schedule(window);
          window.clear();
        }
        window.push_back(&i);
      }
    }
  }

  // A common loop exit test probes [base + index + extend(state)].
  // When all but one latch input forward state, carry base + extend(state)
  // through them. Keep the first probe independent of the delayed addresses.
  unsigned addressViews = 0;
  bool useViews = false;

  // Return a unique dominating use outside the header. Do not move a
  // computation to a phi or across the loop boundary.
  static Instruction *lateAddressUse(Loop &loop, DominatorTree &dom,
                                     Value *address, Instruction *skip) {
    if (address->hasNUsesOrMore(16))
      return nullptr;
    for (auto *user : address->users()) {
      auto *dst = dyn_cast<Instruction>(user);
      if (!dst || dst == skip || isa<PHINode>(dst) || dst->isEHPad() ||
          dst->getParent() == loop.getHeader() || !loop.contains(dst))
        continue;
      if (llvm::all_of(address->uses(), [&](Use &use) {
            return use.getUser() == skip || use.getUser() == dst ||
                   dom.dominates(dst, use);
          }))
        return dst;
    }
    return nullptr;
  }

  void carryAddress(Loop &loop, BasicBlock *pre, BasicBlock *latch,
                    DominatorTree &dom) {
    auto *header = loop.getHeader();
    if (!latch || latch == header || dl.getIndexSizeInBits(0) != 64 ||
        dl.getPointerSizeInBits(0) != 64 ||
        StringRef(pre->getTerminator()->getOpcodeName()) != "br")
      return;
    for (auto &i : *header) {
      auto *ext = dyn_cast<CastInst>(&i);
      if (!ext || !isa<SExtInst, ZExtInst>(ext) || !ext->hasOneUse() ||
          !ext->getType()->isIntegerTy(64) ||
          !ext->getOperand(0)->getType()->isIntegerTy(32))
        continue;
      auto *state = dyn_cast<PHINode>(ext->getOperand(0));
      if (!state || state->getParent() != header || state->getNumIncomingValues() != 2)
        continue;
      auto *next = dyn_cast<PHINode>(state->getIncomingValueForBlock(latch));
      if (!next || next->getParent() != latch || next->getNumIncomingValues() < 2 ||
          next->getNumIncomingValues() > 16)
        continue;
      unsigned changes = 0;
      for (unsigned j = 0; j < next->getNumIncomingValues(); ++j)
        if (next->getIncomingValue(j) != state)
          ++changes;
      if (changes != 1 || !llvm::all_of(predecessors(latch), [&](BasicBlock *bb) {
            return loop.contains(bb) &&
                   StringRef(bb->getTerminator()->getOpcodeName()) == "br";
          }))
        continue;
      auto byteGep = [&](GetElementPtrInst *p) {
        return p && p->getParent() == header && p->getNumIndices() == 1 &&
               p->getType()->isPointerTy() && p->getAddressSpace() == 0 &&
               p->getSourceElementType()->isIntegerTy(8) &&
               p->getOperand(1)->getType()->isIntegerTy(64);
      };
      auto *outer = dyn_cast<GetElementPtrInst>(*ext->user_begin());
      if (!byteGep(outer))
        continue;
      auto *inner = dyn_cast<GetElementPtrInst>(outer->getPointerOperand());
      if (!byteGep(inner) || !loop.isLoopInvariant(inner->getPointerOperand()))
        continue;
      auto *probe = dyn_cast_or_null<LoadInst>(outer->getNextNode());
      if (!probe || !probe->isSimple() || probe->getPointerOperand() != outer)
        continue;
      auto *useOuter = lateAddressUse(loop, dom, outer, probe);
      auto *useInner = lateAddressUse(loop, dom, inner, outer);
      if (!useOuter || !useInner)
        continue;

      // Plain byte GEPs permit intermediate pointers outside the object.
      // The final address has the original base and the same 64-bit sum.
      auto derive = [&](BasicBlock *bb, Value *value) {
        IRBuilder<NoFolder> b(bb->getTerminator());
        auto *index = b.CreateCast(ext->getOpcode(), value, ext->getType());
        return b.CreateGEP(b.getInt8Ty(), inner->getPointerOperand(), index);
      };
      auto *here = IRBuilder<NoFolder>(state).CreatePHI(outer->getType(), 2);
      auto *back = IRBuilder<NoFolder>(next).CreatePHI(
          outer->getType(), next->getNumIncomingValues());
      here->addIncoming(derive(pre, state->getIncomingValueForBlock(pre)), pre);
      here->addIncoming(back, latch);
      for (unsigned j = 0; j < next->getNumIncomingValues(); ++j) {
        auto *pred = next->getIncomingBlock(j);
        auto *v = next->getIncomingValue(j);
        back->addIncoming(v == state ? here : derive(pred, v), pred);
      }
      auto address = [&](Instruction *before) {
        IRBuilder<NoFolder> b(before);
        return b.CreateGEP(b.getInt8Ty(), here, inner->getOperand(1));
      };
      probe->setOperand(0, address(outer));
      outer->replaceAllUsesWith(address(useOuter));
      outer->eraseFromParent();
      inner->moveBefore(*useInner->getParent(), useInner->getIterator());
      ext->eraseFromParent();
      ++addressViews;
      return;
    }
  }

#include "llvm_cycles.h"

  template <class Finish>
  void optimize(Function &f, unsigned regs, bool pairSchedule, bool collect, Finish finish) {
    cycleOrder.clear();
    ++functionIndex;
    info.releaseMemory();
    bool hasPhi = false;
    SmallVector<Cell, 8> known;
    SmallVector<Instruction *, 32> observers;
    for (auto &bb : f) {
      // Carry facts only down an unambiguous path in layout order.
      if (bb.getSinglePredecessor() != bb.getPrevNode())
        known.clear();
      share(bb, known, collect ? &observers : nullptr);
      hasPhi |= !bb.phis().empty();
    }
    finish(observers);
    if (!hasPhi)
      return;
    DominatorTree dt(f);
    info.analyze(dt);
    repeatCycles(f, dt);
    auto order = info.getLoopsInPreorder();
    for (auto *loop : reverse(order)) {
      auto *pre = loop->getLoopPreheader();
      if (!pre)
        continue;
      auto *latch = loop->getLoopLatch();
      if (useViews)
        carryAddress(*loop, pre, latch, dt);
      if (useCarry && latch && loop->isInnermost())
        carry(*loop, pre, latch);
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
      bool splitState = false;
      if (latch == loop->getHeader())
        for (auto &phi : latch->phis())
          if (decompose(phi, latch, regs)) {
            splitState = true;
            break;
          }
      if (latch && pairSchedule && !splitState)
        for (auto &phi : loop->getHeader()->phis())
          shorten(phi, latch);
      if (pairSchedule && !sourceOrder && !splitState && loop->isInnermost())
        scheduleLoop(*loop);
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
