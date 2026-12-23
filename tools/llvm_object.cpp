// Scalar BC to relocatable ELF. LLVM reads and verifies the module. Fiat
// selects integer recipes. Native writes register forms and ELF relocations.
#include "fiat/dag.h"
#ifdef FIAT_PLACEMENT_BENCH
#include <cstdio>
#include "../benchmarks/meaning/backedges.h"
#endif
#include <atomic>
#include <bit>
#include <cstring>
#include <future>
#include <llvm/ADT/DenseSet.h>
#include <llvm/ADT/MapVector.h>
#include <llvm/ADT/SmallPtrSet.h>
#include <llvm/ADT/SetVector.h>
#include <llvm/Analysis/LoopInfo.h>
#include <llvm/Analysis/BlockFrequencyInfo.h>
#include <llvm/Analysis/BranchProbabilityInfo.h>
#include <llvm/Bitcode/BitcodeReader.h>
#include <llvm/Config/llvm-config.h>
#include <llvm/IR/CFG.h>
#include <llvm/IR/Constants.h>
#include <llvm/IR/Dominators.h>
#include <llvm/IR/IRBuilder.h>
#include <llvm/IR/InlineAsm.h>
#include <llvm/IR/Instructions.h>
#include <llvm/IR/Intrinsics.h>
#include <llvm/IR/IntrinsicsX86.h>
#include <llvm/IR/Module.h>
#include <llvm/IR/NoFolder.h>
#include <llvm/IR/Operator.h>
#include <llvm/IR/Verifier.h>
#include <llvm/Support/JSON.h>
#include <llvm/Support/MemoryBuffer.h>
#include <llvm/TargetParser/Triple.h>
#include <map>
#include <stdexcept>
#include <string_view>
#include <tuple>
#include <unordered_map>
#include <vector>
using namespace llvm;
using std::string, std::to_string;
using V = const Value *;
static void require(bool ok, std::string_view why) {
  if (!ok)
    throw std::runtime_error(string(why));
}
static unsigned width(Type *t) {
  if (t->isFloatTy() || t->isDoubleTy())
    return t->isFloatTy() ? 32 : 64;
  if (t->isPointerTy() && !t->getPointerAddressSpace())
    return 64;
  if (t->isIntegerTy() && t->getIntegerBitWidth() <= 64)
    return t->getIntegerBitWidth();
  throw std::runtime_error(
      "expected scalar integer, float, double or flat pointer");
}
static string symbol(const GlobalValue *g) {
  string n = g->getName().str();
  require(!n.empty() && !isdigit(static_cast<unsigned char>(n[0])) &&
              !n.starts_with(".Lfiat") &&
              n.find_first_not_of("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQR"
                                  "STUVWXYZ_0123456789.$") == string::npos,
          "unsupported symbol");
  return n;
}
#ifdef FIAT_PBQP_BENCH
#include "../benchmarks/meaning/sqlite_pbqp.h"
#endif
#include "llvm_native.h"
namespace {
#include "llvm_private.h"
#include "llvm_guards.h"
enum class Field { Zero, One, Literal, Negative, Power };
struct IndexRule {
  StringLiteral opcode;
  Field scale, disp;
};
enum class Source { Old, Stored };
struct Split {
  StringLiteral opcode;
  unsigned side, op;
};
struct Recurrence {
  StringLiteral opcode;
  unsigned combine, update;
};
struct ScanRule {
  unsigned lanes, bytes;
  Instruction::BinaryOps combine;
};
struct BranchPlan {
  bool early, result, flip;
};
struct LatchPlan {
  CmpInst::Predicate predicate;
  unsigned opcode, adjust, bits;
};
struct MemoryRule {
  StringLiteral opcode;
  unsigned side, primitive;
};
struct Reduction {
  unsigned width;
  uint64_t divisor;
  unsigned op;
  uint64_t parameter;
  unsigned shift;
};
#include "llvm_strength.h"
static constexpr unsigned guardKey(unsigned op, unsigned bits, unsigned pred, unsigned mode) {
  return (op << 16) | (bits << 8) | (pred << 2) | mode;
}
#include "llvm_memory.h"
#include "llvm_address_graphs.h"
#include "llvm_strides.h"
struct RegionTables {
  struct { unsigned char opcode, swap, copy; } forms[6];
  unsigned char next[6][16][6][2], cc[6][16][4][10];
};
#include "llvm_regions.h"
struct OutputForms {
  struct { unsigned char opcode, copy, cc[4][4][10]; } forms[2][6][2];
};
#include "llvm_outputs.h"
#include "llvm_grammar.h"
#include "llvm_regional_match.h"
struct MixRule {
  unsigned bits;
  int16_t param;
  uint8_t recipe, loose = 0;
};
#include "llvm_mixed.h"
#include "llvm_emit_reps.h"
#include "llvm_demand.h"
#include "llvm_compat.h"
#include "llvm_parameters.h"
#include "llvm_observers.h"
#include "llvm_machine.h"
#include "llvm_representations.h"

static bool grammarWidth(Type *t, bool narrow = true) {
  return t->isIntegerTy(64) ||
         (narrow && (t->isIntegerTy(8) || t->isIntegerTy(16) || t->isIntegerTy(32)));
}

// Move a pair of private extensions through an operator. With a matching
// truncation, projection discards both upper halves, even for mixed signs.
// Otherwise require the stronger full-width equality from the generator.
static unsigned castCut(Instruction &root) {
  auto *trunc = dyn_cast<TruncInst>(&root);
  auto *op = dyn_cast<BinaryOperator>(trunc ? trunc->getOperand(0) : &root);
  if (!op || !grammarWidth(op->getType()) || (trunc && !op->hasOneUse()))
    return 0;
  int id = grammarOp(op->getOpcode());
  if (id < 0)
    return 0;
  auto input = [&](Value *v) -> CastInst * {
    if (!isa<ZExtInst, SExtInst>(v) || !v->hasOneUse())
      return nullptr;
    return cast<CastInst>(v);
  };
  auto *l = input(op->getOperand(0));
  auto *r = input(op->getOperand(1));
  if (!l || !r || l->getSrcTy() != r->getSrcTy() || !grammarWidth(l->getSrcTy()))
    return 0;
  if (trunc) {
    if (root.getType() != l->getSrcTy())
      return 0;
  } else if (l->getOpcode() != r->getOpcode() ||
             !(extensionOps[isa<SExtInst>(l)] & (1u << id)) ||
             (op->hasOneUse() && isa<TruncInst>(*op->user_begin()))) {
    return 0;
  }
  IRBuilder<NoFolder> builder(&root);
  Value *out = builder.CreateBinOp(op->getOpcode(), l->getOperand(0), r->getOperand(0));
  if (!trunc)
    out = builder.CreateCast(l->getOpcode(), out, root.getType());
  root.replaceAllUsesWith(out);
  if (trunc)
    trunc->eraseFromParent();
  op->eraseFromParent();
  l->eraseFromParent();
  r->eraseFromParent();
  return trunc ? 3 : 1;
}

// A subtree represents outer(base, literal), with zero denoting no outer
// operation. The plan contains only pure instructions with no escaping use.
struct ParameterCut {
  static constexpr unsigned limit = 6;
  struct Part {
    int base;
    unsigned outer = 0;
    ConstantInt *literal = nullptr;
    unsigned latency = 0;
    unsigned arrival = 0;
  };
  struct Step {
    unsigned op;
    int left, right;
  };
  Step plan[limit];
  Value *leaves[limit + 1];
  BinaryOperator *old[limit];
  unsigned steps = 0, inputs = 0, count = 0, work = 0, guards = 0;

  static unsigned id(Value *v) {
    auto *op = dyn_cast<BinaryOperator>(v);
    return op ? grammarOp(op->getOpcode()) + 1 : 0;
  }
  static auto cost(unsigned op) { return grammarOps[op - 1]; }
  static ConstantInt *literal(unsigned op, ConstantInt *a, ConstantInt *b) {
    uint64_t bits = parameterBits(op, a->getZExtValue(), b->getZExtValue());
    return ConstantInt::get(a->getContext(), APInt(64, bits).zextOrTrunc(a->getBitWidth()));
  }
  static Value *emit(IRBuilder<NoFolder> &builder, unsigned op, Value *a, Value *b) {
    return builder.CreateBinOp(static_cast<Instruction::BinaryOps>(cost(op).opcode), a, b);
  }

  Part leaf(Value *v) {
    leaves[inputs++] = v;
    return {-int(inputs)};
  }

  Part collect(Value *v, BinaryOperator &root) {
    unsigned op = id(v);
    if (!op || count == limit)
      return leaf(v);
    auto *node = cast<BinaryOperator>(v);
    if (node != &root && (!node->hasOneUse() || node->getParent() != root.getParent()))
      return leaf(v);
    // Roll back a failed subtree and use its original value as a boundary.
    auto savedCount = count, savedSteps = steps, savedInputs = inputs;
    auto savedWork = work, savedGuards = guards;
    auto reject = [&] {
      count = savedCount;
      steps = savedSteps;
      inputs = savedInputs;
      work = savedWork;
      guards = savedGuards;
      return leaf(v);
    };
    old[count++] = node;
    work += cost(op).work;
    auto left = collect(node->getOperand(0), root);
    if (auto *k = dyn_cast<ConstantInt>(node->getOperand(1))) {
      if (!left.outer) {
        // Keep the base opaque unless it already carries a literal.
        left.outer = op;
        left.literal = k;
      } else if (auto rule = parameters.chain[op][left.outer]; rule.outer) {
        left.literal = literal(rule.combine, left.literal, k);
        left.outer = rule.outer;
      } else {
        auto g = parameters.guard[op][left.outer];
        if (!g.test)
          return reject();
        uint64_t mask = UINT64_MAX >> (64 - k->getBitWidth());
        uint64_t expected[] = {0, left.literal->getZExtValue(), k->getZExtValue(), mask};
        if ((parameterBits(g.test, expected[1], expected[2]) & mask) != expected[g.match])
          return reject();
        ++guards;
        left.literal = g.side ? k : left.literal;
        left.outer = g.outer;
        if (!g.outer) {
          // An absorbing literal removes the complete private subtree.
          steps = savedSteps;
          inputs = savedInputs;
          return leaf(left.literal);
        }
      }
      left.arrival += cost(op).latency;
      return left;
    }
    auto right = collect(node->getOperand(1), root);
    if (!left.outer && !right.outer)
      return reject();
    bool both = left.outer && right.outer;
    auto rule = both ? parameters.pair[op][left.outer][right.outer]
                     : parameters.carry[op][left.outer + right.outer][!left.outer];
    if (!rule.base)
      return reject();
    auto *k = both ? literal(rule.combine, left.literal, right.literal)
                   : left.outer ? left.literal : right.literal;
    unsigned latency = std::max(left.latency, right.latency) + cost(rule.base).latency;
    plan[steps] = {rule.base, left.base, right.base};
    return {int(steps++), rule.outer, k, latency,
            std::max(left.arrival, right.arrival) + cost(op).latency};
  }

  // The common right operand can also be a runtime value. Keep each
  // occurrence when it has outside users by declining the cut.
  unsigned shared(BinaryOperator &root, unsigned op) {
    auto *l = dyn_cast<BinaryOperator>(root.getOperand(0));
    auto *r = dyn_cast<BinaryOperator>(root.getOperand(1));
    if (!l || !r || l->getOperand(1) != r->getOperand(1) ||
        !l->hasOneUse() || !r->hasOneUse() ||
        l->getParent() != root.getParent() || r->getParent() != root.getParent())
      return 0;
    auto rule = parameters.shared[op][id(l)][id(r)];
    if (!rule.base)
      return 0;
    unsigned before = std::max(cost(id(l)).latency, cost(id(r)).latency) + cost(op).latency;
    unsigned after = cost(rule.base).latency + (rule.outer ? cost(rule.outer).latency : 0);
    if (after > before)
      return 0;
    IRBuilder<NoFolder> builder(&root);
    Value *out = emit(builder, rule.base, l->getOperand(0), r->getOperand(0));
    if (rule.outer)
      out = emit(builder, rule.outer, out, l->getOperand(1));
    root.replaceAllUsesWith(out);
    root.eraseFromParent();
    l->eraseFromParent();
    r->eraseFromParent();
    return rule.outer ? 1 : 2;
  }

  unsigned reduce(BinaryOperator &root, bool narrow) {
    unsigned op = id(&root);
    if (!op || !grammarWidth(root.getType(), narrow) ||
        (!id(root.getOperand(0)) && !id(root.getOperand(1))))
      return 0;
    if (unsigned saved = shared(root, op))
      return saved;
    Part part = collect(&root, root);
    unsigned size = steps + bool(part.outer);
    if (size >= count || part.latency + (part.outer ? cost(part.outer).latency : 0) > part.arrival)
      return 0;
    unsigned price = part.outer ? cost(part.outer).work : 0;
    for (unsigned i = 0; i < steps; ++i)
      price += cost(plan[i].op).work;
    if (price >= work)
      return 0;
    // Avoid introducing an extra materialization for a wide immediate.
    if (part.outer && !part.literal->getValue().isSignedIntN(32)) {
      bool wide = false;
      for (unsigned i = 0; i < count; ++i)
        if (auto *k = dyn_cast<ConstantInt>(old[i]->getOperand(1)))
          wide |= !k->getValue().isSignedIntN(32);
      if (!wide)
        return 0;
    }
    IRBuilder<NoFolder> builder(&root);
    Value *values[limit];
    auto get = [&](int n) { return n < 0 ? leaves[-n - 1] : values[n]; };
    for (unsigned i = 0; i < steps; ++i)
      values[i] = emit(builder, plan[i].op, get(plan[i].left), get(plan[i].right));
    Value *out = get(part.base);
    if (part.outer)
      out = emit(builder, part.outer, out, part.literal);
    root.replaceAllUsesWith(out);
    for (unsigned i = 0; i < count; ++i)
      old[i]->eraseFromParent();
    return count - size;
  }
};



// Two observers may use different immediate fields or share a producer.
// Each row proves one projection, so pairing requires identical base wires.
struct Observer {
  BinaryOperator *root;
  Value *left, *right;
  BinaryOperator *child[2];
  ConstantInt *field;
  unsigned base, tail;

  static unsigned split(Value *&v, BinaryOperator *&child, ConstantInt *&k) {
    unsigned id = ParameterCut::id(v);
    if (!id)
      return 0;
    auto *op = cast<BinaryOperator>(v);
    unsigned side = isa<ConstantInt>(op->getOperand(0)) ? 0 : 1;
    k = dyn_cast<ConstantInt>(op->getOperand(side));
    if (!k)
      return 0;
    child = op;
    v = op->getOperand(1 - side);
    return id + (side ? 0 : observerOps);
  }

  bool bind(BinaryOperator &op) {
    unsigned id = ParameterCut::id(&op);
    if (!id || !op.getType()->isIntegerTy(64) || op.use_empty() ||
        isa<Constant>(op.getOperand(0)) || isa<Constant>(op.getOperand(1)))
      return false;
    root = &op;
    left = op.getOperand(0);
    right = op.getOperand(1);
    ConstantInt *k = nullptr, *l = nullptr;
    unsigned a = split(left, child[0], k), b = split(right, child[1], l);
    auto rule = observerRules.rule[id][a][b];
    if (!rule.base || left == right || isa<Constant>(left) || isa<Constant>(right))
      return false;
    for (auto *c : child)
      if (c && c->getParent() != op.getParent())
        return false;
    base = rule.base;
    if (base > observerOps) {
      base -= observerOps;
      std::swap(left, right);
    }
    tail = rule.tail;
    if (rule.combine > observerOps)
      field = ParameterCut::literal(rule.combine - observerOps, l, k);
    else if (rule.combine)
      field = ParameterCut::literal(rule.combine, k, l);
    else
      field = k ? k : l;
    return field->getValue().isSignedIntN(32);
  }

  unsigned pairWith(Observer &first, unsigned &shared) {
    if (base != first.base || left != first.left || right != first.right ||
        field == first.field)
      return 0;
    // Price the union. A child with an outside use stays live and gives
    // no credit. Never remove a value that is also a boundary input.
    SmallVector<BinaryOperator *, 4> dead;
    unsigned before = 0, common = 0;
    for (Observer *view : {&first, this}) {
      before += ParameterCut::cost(ParameterCut::id(view->root)).work;
      for (auto *c : view->child) {
        if (!c || c == left || c == right || llvm::is_contained(dead, c))
          continue;
        if (c->hasNUsesOrMore(3) || !llvm::all_of(c->users(), [&](User *u) {
              return u == first.root || u == root;
            }))
          continue;
        common += !c->hasOneUse();
        dead.push_back(c);
        before += ParameterCut::cost(ParameterCut::id(c)).work;
      }
    }
    unsigned after = ParameterCut::cost(base).work + ParameterCut::cost(tail).work +
                     ParameterCut::cost(first.tail).work;
    if (dead.size() < 2 || after >= before)
      return 0;
    IRBuilder<NoFolder> builder(first.root);
    Value *value = ParameterCut::emit(builder, base, left, right);
    for (Observer *view : {&first, this}) {
      builder.SetInsertPoint(view->root);
      Value *out = ParameterCut::emit(builder, view->tail, value, view->field);
      view->root->replaceAllUsesWith(out);
      view->root->eraseFromParent();
    }
    for (auto *c : dead)
      c->eraseFromParent();
    shared += common;
    return dead.size() - 1;
  }
};

// Each cut is a closed set of instructions in reverse dependency order.
// Numbering the two boundary values locally lets constants and shared
// subgraphs participate without a separate immediate or tree grammar.
struct GrammarCut {
  static constexpr unsigned limit = 6;
  BinaryOperator *nodes[limit], *chosen[limit];
  Value *inputs[2];
  unsigned visits = 0, count = 0, result = 0, saving = 0;

  void price(unsigned n, Value *x, Value *y) {
    unsigned state[limit], arrival[limit], work = 0;
    for (unsigned i = n; i--;) {
      auto *node = nodes[i];
      unsigned op = grammarOp(node->getOpcode());
      unsigned args[2], start = 0;
      for (unsigned k = 0; k < 2; ++k) {
        auto *v = node->getOperand(k);
        if (v == x || v == y)
          args[k] = v != x;
        else {
          unsigned j = i + 1;
          while (j < n && nodes[j] != v)
            ++j;
          if (j == n)
            return;
          args[k] = state[j];
          start = std::max(start, arrival[j]);
        }
      }
      unsigned edge = grammar.next[op][args[0]][args[1]];
      if (!edge)
        return;
      state[i] = edge - 1;
      arrival[i] = start + grammarOps[op].latency;
      work += grammarOps[op].work;
    }
    auto s = grammarStates[state[0]];
    unsigned size = std::popcount(s.mask);
    if (size >= n || s.latency > arrival[0] || s.work >= work || work - s.work <= saving)
      return;
    // Duplicating an LLVM undef use can introduce independent choices.
    // A shared result is emitted once. Count operand slots, not tree paths.
    int uses[2] = {};
    for (unsigned i = 0; i < n; ++i)
      for (auto &u : nodes[i]->operands())
        if (u == x || u == y)
          ++uses[u != x];
    for (uint64_t mask = s.mask; mask; mask &= mask - 1) {
      auto part = grammarStates[std::countr_zero(mask)];
      for (int arg : {part.left, part.right})
        if (arg < 2 && --uses[arg] < 0)
          return;
    }
    if (state[0] == 1 && !y)
      return;
    inputs[0] = x;
    inputs[1] = y;
    count = n;
    result = state[0];
    saving = work - s.work;
    std::copy_n(nodes, n, chosen);
  }

  void explore(unsigned n) {
    ++visits;
    Value *front[limit + 1];
    unsigned m = 0;
    auto inside = [&](Value *v) {
      return std::find(nodes, nodes + n, v) != nodes + n;
    };
    for (unsigned i = 0; i < n; ++i)
      for (Value *v : nodes[i]->operands())
        if (!inside(v) && std::find(front, front + m, v) == front + m)
          front[m++] = v;
    if (m <= 2) {
      price(n, front[0], m == 2 ? front[1] : nullptr);
      if (m == 2)
        price(n, front[1], front[0]);
    }
    if (n == limit)
      return;
    for (unsigned i = 0; i < m && visits < 16; ++i) {
      auto *child = dyn_cast<BinaryOperator>(front[i]);
      if (!child || child->getParent() != nodes[0]->getParent() ||
          grammarOp(child->getOpcode()) < 0 || !child->comesBefore(nodes[n - 1]) ||
          !llvm::all_of(child->users(), inside))
        continue;
      nodes[n] = child;
      explore(n + 1);
    }
  }

  unsigned reduce(BinaryOperator &root, bool narrow) {
    if (!grammarWidth(root.getType(), narrow) || grammarOp(root.getOpcode()) < 0)
      return 0;
    // Give the two-output selector first refusal on adjacent flag paths.
    Instruction *last = &root;
    for (unsigned i = 0; i < limit; ++i) {
      auto *next = last->getNextNode();
      if (isa_and_nonnull<ICmpInst>(next))
        return 0;
      if (!isa_and_nonnull<BinaryOperator>(next) || next->getOperand(0) != last)
        break;
      last = next;
    }
    nodes[0] = &root;
    explore(1);
    if (!count)
      return 0;
    Value *values[std::size(grammarStates)];
    values[0] = inputs[0];
    values[1] = inputs[1];
    IRBuilder<NoFolder> builder(&root);
    for (uint64_t mask = grammarStates[result].mask; mask; mask &= mask - 1) {
      unsigned i = std::countr_zero(mask);
      auto part = grammarStates[i];
      auto op = static_cast<Instruction::BinaryOps>(grammarOps[part.op].opcode);
      values[i] = builder.CreateBinOp(op, values[part.left], values[part.right]);
    }
    root.replaceAllUsesWith(values[result]);
    for (unsigned i = 0; i < count; ++i)
      chosen[i]->eraseFromParent();
    return count - std::popcount(grammarStates[result].mask);
  }
};

#include "llvm_flexible.h"

const Reduction *reduction(const Instruction &i) {
  auto *literal = dyn_cast<ConstantInt>(i.getOperand(1));
  if (!literal)
    return nullptr;
  auto key = std::pair{width(i.getType()), literal->getZExtValue()};
  auto it = std::lower_bound(
      std::begin(reductions), std::end(reductions), key,
      [](auto &r, auto k) { return std::pair{r.width, r.divisor} < k; });
  return it != std::end(reductions) && it->width == key.first &&
                 it->divisor == key.second
             ? it
             : nullptr;
}
} // namespace
#include "llvm_loops.h"
#include "llvm_joint.h"
struct Emitter : Native {
  bool cfgRegions = false;
  unsigned cfgTried = 0, cfgLoops = 0, cfgWins = 0, cfgBack = 0, cfgCopies = 0;
  const DataLayout &dl;
  LoopRewrites loops{dl};
  struct Promotion {
    V value;
    int stackSlot, regIndex;
  };
  DenseMap<BasicBlock *, SmallVector<Promotion, 4>> reloads;
  struct Window : Promotion { bool entry; };
  DenseMap<const BasicBlock *, SmallVector<Window, 2>> windows;
  using Arc = std::pair<const BasicBlock *, const BasicBlock *>;
  struct Repair { int src, dst, offset; };
  DenseMap<Arc, SmallVector<Repair, 2>> repairs;
  DenseMap<Arc, unsigned> edgeHeat;
  unsigned dispatchHomes = 0;
  unsigned edgeLoads = 0, edgeMoves = 0;
  unsigned exchanges = 0, weightedTies = 0;
  unsigned carried = 0, joins = 0, joinReloads = 0;
  DenseMap<V, int> early;
  unsigned earlyWrites = 0;
  unsigned chains = 0, chainValues = 0;
  unsigned promoted = 0, localReuses = 0, localSpills = 0;
  BasicBlock *following = nullptr;
  Loop *loopFor(const BasicBlock *bb) {
    // Functions without phis skip loop analysis.
    return loops.info.empty() ? nullptr : loops.info.getLoopFor(bb);
  }
  struct Stub {
    BasicBlock *from, *to;
    unsigned id;
  };
  SmallVector<Stub, 16> stubs;
  // Change only the physical representation. The original GEPs and
  // phis still describe pointer provenance, exit values and liveness.
  struct Stream {
    BasicBlock *header, *latch;
    int base, delta;
    bool escapes;
  };
  DenseMap<V, Stream> streams;
  unsigned sharedStreams = 0;

  void planStreams() {
    streams.clear();
    if (r || loops.info.empty() || dl.getIndexSizeInBits(0) != 64)
      return;
    for (auto *loop : loops.info.getLoopsInPreorder()) {
      auto *head = loop->getHeader(), *back = loop->getLoopLatch();
      // A matched register must stay live through every intervening
      // block. Coalesced phi/update pairs guarantee this on the backedge.
      if (loop->getNumBlocks() > 6 || !loop->isInnermost() || !back ||
          head == back || !loop->getLoopPredecessor() ||
          head->getTerminator()->getNumSuccessors() > 2 ||
          back->getTerminator()->getNumSuccessors() != 2)
        continue;
      struct Cursor {
        PHINode *ptr;
        GetElementPtrInst *next;
        int reg;
        uint64_t stride;
      };
      SmallVector<Cursor, 4> cursors;
      for (auto &p : head->phis()) {
        if (p.getNumIncomingValues() != 2)
          continue;
        auto *g = dyn_cast<GetElementPtrInst>(p.getIncomingValueForBlock(back));
        int reg = dest(&p, -1);
        APInt offset(64, 0);
        if (reg < 0 || !g || g->getParent() != back ||
            g->getPointerOperand() != &p ||
            g->getPointerAddressSpace() || !g->hasAllConstantIndices() ||
            !g->accumulateConstantOffset(dl, offset) || offset.isZero() ||
            dest(g, -1) != reg)
          continue;
        cursors.push_back({&p, g, reg, offset.getZExtValue()});
      }
      for (auto [p, next, reg, step] : cursors) {
        if (!p->hasNUses(2))
          continue;
        auto *l = dyn_cast<LoadInst>(*p->user_begin());
        if (!l)
          l = dyn_cast<LoadInst>(*std::next(p->user_begin()));
        if (!l || l->getParent() != head || !l->isSimple() ||
            (fold(l) && !combinedLoads.contains(l) && !cmpLoad(l)))
          continue;
        // No observer on the early exit. The normal exit may copy
        // the updated pointer into one or more successor phis.
        if (!llvm::all_of(next->uses(), [&](Use &use) {
              auto *phi = dyn_cast<PHINode>(use.getUser());
              return phi && (phi == p || !loop->contains(phi)) &&
                     phi->getIncomingBlock(use) == back;
            }))
          continue;
        auto *base = llvm::find_if(cursors, [&](const Cursor &c) {
          return c.reg != reg && c.stride == step;
        });
        if (base == cursors.end())
          continue;
        Stream s{head, back, base->reg, reg, !next->hasOneUse()};
        for (V key : {V(head), V(back), V(p), V(next)})
          streams[key] = s;
        ++sharedStreams;
        break;
      }
    }
  }
  bool streamEdge(BasicBlock *from, BasicBlock *to, bool enter, bool emit) {
    if (streams.empty())
      return false;
    auto it = streams.find(enter ? to : from);
    if (it == streams.end())
      return false;
    auto &s = it->second;
    if (enter ? (to != s.header || from == s.latch)
              : (from != s.latch || to == s.header || !s.escapes))
      return false;
    if (emit)
      require(alu(enter ? streamEncode : streamDecode, s.delta, s.delta, s.base),
              "missing pointer stream form");
    return true;
  }
  bool copiesNeeded(BasicBlock *from, BasicBlock *to) {
    if (!repairs.empty() && repairs.contains({from, to}))
      return true;
    if (streamEdge(from, to, true, false) || streamEdge(from, to, false, false))
      return true;
    for (auto &p : to->phis()) {
      auto it = slot.find(p.getIncomingValueForBlock(from));
      if (it == slot.end() || it->second != location(&p))
        return true;
    }
    return false;
  }
  DenseMap<const BasicBlock *, unsigned> heat;
  unsigned placed = 0, deferred = 0;
  SmallPtrSet<const BasicBlock *, 32> cold;
  SmallVector<BasicBlock *, 32> traceLayout(Function &f) {
    // Profile counts guide placement and allocation. Keep every original
    // edge and phi copy, including paths absent from the training data.
    // The loop optimizer skips functions without phis, but a profile
    // can still describe a loop in such a function.
    LoopInfo extra;
    if (loops.info.empty()) {
      DominatorTree dom(f);
      extra.analyze(dom);
    }
    const auto &info = loops.info.empty() ? extra : loops.info;
    BranchProbabilityInfo prob(f, info);
    BlockFrequencyInfo freq(f, prob, info);
    SmallVector<BasicBlock *, 32> heads, order;
    uint64_t peak = 0;
    for (auto &bb : f) {
      heads.push_back(&bb);
      peak = std::max(peak, freq.getBlockFreq(&bb).getFrequency());
    }
    auto count = [&](BasicBlock *bb) {
      return freq.getBlockFreq(bb).getFrequency();
    };
    if (!useChains(f))
      std::stable_sort(heads.begin() + 1, heads.end(),
                       [&](auto *l, auto *r) { return count(l) > count(r); });
    // Match the 1..64 range of the default loop-depth estimate.
    for (auto *bb : heads) {
      heat[bb] = 1 + count(bb) / (peak / 64 + 1);
      auto *term = bb->getTerminator();
      for (unsigned i = 0; i < term->getNumSuccessors(); ++i) {
        auto *to = term->getSuccessor(i);
        if (to->hasNPredecessorsOrMore(2))
          edgeHeat[{bb, to}] += prob.getEdgeProbability(bb, i).scale(heat.lookup(bb));
      }
      if (bb != heads.front() && count(bb) < peak / 64)
        cold.insert(bb);
    }
    placed += f.size();
    deferred += cold.size();
    if (useChains(f))
      return chainLayout(f);
    SmallPtrSet<BasicBlock *, 32> seen;
    for (auto *start : heads) {
      for (auto *bb = start; bb && seen.insert(bb).second;) {
        order.push_back(bb);
        BasicBlock *best = nullptr;
        uint32_t weight = 0;
        auto *term = bb->getTerminator();
        for (unsigned i = 0; i < term->getNumSuccessors(); ++i) {
          auto *to = term->getSuccessor(i);
          if (seen.contains(to) || cold.contains(to) != cold.contains(bb))
            continue;
          auto score = prob.getEdgeProbability(bb, i).getNumerator();
          if (!best || score > weight ||
              (score == weight && to == bb->getNextNode())) {
            best = to;
            weight = score;
          }
        }
        bb = best;
      }
    }
    return order;
  }
  bool chainBlocks = false;
  // If a header branches directly to its latch or through one private
  // block, keep both paths contiguous. Only regroup complete innermost
  // loops. Preserve the chain order for explicitly weighted paths.
  unsigned triangles = 0;
  void groupTriangles(SmallVectorImpl<BasicBlock *> &order) {
    SmallVector<BasicBlock *, 12> members;
    for (auto *loop : loops.info.getLoopsInPreorder())
      if (auto *side = LoopRewrites::triangleSide(*loop)) {
        members.append({loop->getHeader(), side, loop->getLoopLatch()});
        ++triangles;
      }
    LoopRewrites::groupCycles(order, members, 3);
  }

  unsigned chained = 0;
  bool useChains(Function &f) const {
    return chainBlocks && !loops.info.empty() && f.size() >= 8;
  }
  // Keep liveness and phi copies on the original CFG. A chain can grow
  // only by attaching another chain's head to its tail.
  SmallVector<BasicBlock *, 32> chainLayout(Function &f) {
    struct Edge {
      unsigned from, to, weight;
    };
    SmallVector<Edge, 64> edges;
    SmallVector<BasicBlock *, 32> blocks;
    DenseMap<BasicBlock *, unsigned> number;
    for (auto &bb : f) {
      number[&bb] = blocks.size();
      blocks.push_back(&bb);
    }
    auto frequency = [&](BasicBlock *bb) {
      return heat.empty() ? 1u << (2 * std::min(loops.info.getLoopDepth(bb), 5u))
                          : heat.lookup(bb);
    };
    for (unsigned i = 0; i < blocks.size(); ++i) {
      auto *bb = blocks[i];
      if (bb->getTerminator()->getNumSuccessors() > 2)
        continue;
      for (auto *to : successors(bb)) {
        unsigned j = number.lookup(to);
        if (!j || j == i)
          continue;
        unsigned weight = std::min(frequency(bb), frequency(to));
        // An unconditional jump can disappear entirely. A conditional
        // edge can still need a branch or a stub for phi copies.
        if (bb->getTerminator()->getNumSuccessors() == 1)
          weight *= 3;
        if (loops.info.getLoopFor(bb) == loops.info.getLoopFor(to))
          weight *= 2;
        // Break ties by preferring original fallthrough, then forward edges.
        edges.push_back({i, j, 4 * weight + 2 * (j == i + 1) + (j > i)});
      }
    }
    std::stable_sort(edges.begin(), edges.end(),
                     [](Edge l, Edge r) { return l.weight > r.weight; });
    const unsigned end = blocks.size();
    SmallVector<unsigned, 32> next(end, end), opposite;
    SmallVector<bool, 32> head(end, true);
    for (unsigned i = 0; i < end; ++i)
      opposite.push_back(i);
    for (auto e : edges) {
      if (next[e.from] != end || !head[e.to] || opposite[e.to] == e.from)
        continue;
      // Only endpoints need the index of the opposite end. Rejecting
      // a tail's own head above keeps even loop backedges acyclic here.
      unsigned first = opposite[e.from], last = opposite[e.to];
      next[e.from] = e.to;
      head[e.to] = false;
      opposite[first] = last;
      opposite[last] = first;
      ++chained;
    }
    SmallVector<BasicBlock *, 32> order;
    for (unsigned i = 0; i < end; ++i)
      if (head[i])
        for (unsigned j = i; j != end; j = next[j])
          order.push_back(blocks[j]);
    require(order.size() == end, "incomplete block chains");
    groupTriangles(order);
    return order;
  }
  // Form traces without changing the CFG used for liveness. Stay inside a
  // loop, prefer a private successor, then preserve the original order.
  SmallVector<BasicBlock *, 32> layout(Function &f) {
    cold.clear();
    heat.clear();
    edgeHeat.clear();
    repairs.clear();
    if (f.size() >= 8 && llvm::any_of(f, [](BasicBlock &bb) {
          return bb.getTerminator()->getMetadata(LLVMContext::MD_prof) != nullptr;
        }))
      return traceLayout(f);
    if (useChains(f))
      return chainLayout(f);
    SmallVector<BasicBlock *, 32> order;
    SmallPtrSet<BasicBlock *, 32> seen;
    for (auto &start : f) {
      auto *bb = &start;
      while (bb && seen.insert(bb).second) {
        order.push_back(bb);
        auto *loop = loopFor(bb);
        if (!loop)
          break;
        BasicBlock *best = nullptr;
        int score = -1;
        for (auto *succ : successors(bb)) {
          if (seen.contains(succ) || !loop->contains(succ))
            continue;
          int rank = (succ->getSinglePredecessor() ? 2 : 0) +
                     (succ == bb->getNextNode());
          if (rank > score) {
            score = rank;
            best = succ;
          }
        }
        bb = best;
      }
    }
    return order;
  }

  // Offline variants vary the instruction and allocation independently.
  // The learned mode chooses both before constructing live intervals.
  enum Joint { Default, Forms, Ties, Both, Learned, Chains, Whole, Paths, Hot, HotSpills };
  Joint joint = Default;
  raw_ostream *loopReport = nullptr;
  bool chainMode() const { return x && joint == Chains; }
  DenseMap<V, unsigned> jointOps;
  unsigned jointRegions = 0, jointForms = 0, jointTies = 0;

#include "llvm_loop_plan.h"
  void planJoint(Function &f) {
    if (!x || joint == Default || joint == Chains || joint == Hot || joint == HotSpills)
      return;
    jointOps.clear();
    if (joint == Whole || joint == Paths) {
      loopColors.clear();
      if (joint == Paths) {
        if (!budgetPaths)
          return planPaths(f);
        // Bound both the exploratory walk and the expensive allocation
        // replay. Charge only functions with a concrete proposal.
        if (loops.info.empty())
          return;
        uint64_t size = f.getInstructionCount();
        if (size > replayLeft || size > 512) {
          ++budgetSkips;
          return;
        }
        planPaths(f);
        if (!loopColors.empty())
          replayLeft -= size;
        return;
      }
      for (auto *loop : loops.info.getLoopsInPreorder())
        planLoop(*loop);
      return;
    }
    SmallVector<Instruction *, 16> group;
    auto flush = [&] {
      if (group.size() >= 2) {
        unsigned key = group.front()->getType()->isIntegerTy(64) |
                       (unsigned(group.size() >= 6) << 1);
        for (auto *i : group) {
          auto *n = dyn_cast<ConstantInt>(i->getOperand(1));
          if (n && selfIndex(i->getOpcode(), n->getZExtValue()) >= 0)
            key |= 4;
          if (!i->hasOneUse())
            key |= 8;
        }
        unsigned plan = joint == Learned ? (jointPlans >> (2 * key)) & 3
                                         : unsigned(joint);
        if (plan) {
          ++jointRegions;
          for (auto *i : group)
            jointOps[i] = plan;
        }
      }
      group.clear();
    };
    for (auto &bb : f) {
      for (auto &i : bb) {
        bool eligible = isa<BinaryOperator>(i) &&
                        (i.getType()->isIntegerTy(32) ||
                         i.getType()->isIntegerTy(64)) &&
                        (localTies(i.getOpcode()) ||
                         (i.isShift() && isa<ConstantInt>(i.getOperand(1))));
        if (!eligible || group.size() == 16 ||
            (!group.empty() && group.front()->getType() != i.getType()))
          flush();
        if (eligible)
          group.push_back(&i);
      }
    }
  }

  bool jointTie(const Instruction &i) const {
    if (jointOps.empty() || !(jointOps.lookup(&i) & Ties))
      return false;
    return canJointTie(i);
  }
  bool canJointTie(const Instruction &i) const {
    if (auto *n = dyn_cast<ConstantInt>(i.getOperand(1))) {
      uint64_t mask = i.getOpcode() == Instruction::Shl ? shlTies
                      : i.getOpcode() == Instruction::LShr ? lshrTies : 0;
      return n->getZExtValue() < 64 && (mask >> n->getZExtValue() & 1);
    }
    // A delayed memory operand may need its address after the write.
    return localTies(i.getOpcode()) == 3 &&
           !isa<LoadInst, Constant>(i.getOperand(0)) &&
           !isa<LoadInst, Constant>(i.getOperand(1));
  }

  // These forms read all sources before writing the destination. Give
  // them a separate write position so a dying input can donate its home.
  bool lateWrite(const Instruction &i) {
    if (bitMode && bitCalls.contains(&i))
      return true;
    if (jointTie(i))
      return true;
    if (x && i.isShift() && i.getOpcode() != Instruction::AShr &&
        (i.getType()->isIntegerTy(32) || i.getType()->isIntegerTy(64)) &&
        isa<ConstantInt>(i.getOperand(1)) && chainSides(cast<BinaryOperator>(&i)))
      return true;
    // A literal RHS cannot alias the destructive x86 destination.
    if (x && isa<BinaryOperator>(i) && isa<ConstantInt>(i.getOperand(1)))
      switch (i.getOpcode()) {
      case Instruction::Add:
      case Instruction::Sub:
      case Instruction::Mul:
      case Instruction::And:
      case Instruction::Or:
      case Instruction::Xor:
        return true;
      }
    if (auto *g = dyn_cast<GetElementPtrInst>(&i)) {
      APInt off(64, 0);
      if (x && plainScaled(*g))
        return true;
      // The short immediate forms on AArch64 and RV64 also read the
      // old cursor before overwriting it. RV64 can coalesce the update
      // even though it has no base-plus-index memory form.
      return (x || isa<PHINode>(g->getPointerOperand())) &&
             g->hasAllConstantIndices() && g->accumulateConstantOffset(dl, off) &&
             off.isSignedIntN(x ? 32 : 12);
    }
    return isa<LoadInst, TruncInst, ZExtInst, SExtInst, PtrToIntInst,
               IntToPtrInst, FreezeInst>(i);
  }
  fp_target target;
  unsigned used, saveBase, callee;
  struct Address {
    int disp;
    V index = nullptr;
    int scale = 0;
    bool nested = false;
  };
  DenseMap<V, Address> foldedOffsets;
  DenseMap<V, int> slot;
  bool hasCalls = false;
  int vectorBase = 0;
  unsigned vectorSpills = 0, rebuilt = 0;
  DenseMap<V, std::pair<int, int>> rebuild;
  int location(V v) const {
    auto it = slot.find(v);
    require(it != slot.end(), "missing allocation");
    return it->second;
  }
  std::unordered_map<V, int> storage;
  std::unordered_map<V, unsigned> label;
  std::map<string, string> covers, cache;
  struct BinaryCover {
    const string *key = nullptr;
    unsigned primitive = 6;
  };
  BinaryCover binary[Instruction::BinaryOpsEnd]{};
  int frame;
  DenseMap<V, V> remainder;
  SmallPtrSet<V, 16> paired;
  DenseMap<V, V> aliases;
  unsigned sharedHomes = 0, residentCounts = 0;

  // Scalar homes hold zero-extended bits. Keep LLVM types and provenance
  // intact: this equivalence applies only to the emitted representation.
  static bool sameBits(const Instruction &i) {
    if (!isa<ZExtInst, PtrToIntInst, IntToPtrInst>(i) &&
        StringRef(i.getOpcodeName()) != "ptrtoaddr")
      return false;
    auto *src = i.getOperand(0);
    return !isa<Constant>(src) && width(src->getType()) <= width(i.getType());
  }
  unsigned pairs = 0, reduced = 0, addresses = 0, copies = 0;
  struct Index {
    V source;
    uint64_t scale, disp;
    V graph = nullptr;
  };
  DenseMap<V, Index> indices;
  // Only rewrite single-use i64 indices. Any narrower operation could
  // wrap before GEP extends it. Narrow homes already have zero high bits.
  void planTerm(const Instruction *i) {
    if (!i || !i->hasOneUse() || !i->getType()->isIntegerTy(64))
      return;
    if (isa<ZExtInst>(i)) {
      indices[i] = {i->getOperand(0), 1, 0};
      return;
    }
    if (!isa<BinaryOperator>(i))
      return;
    auto *lit = dyn_cast<ConstantInt>(i->getOperand(1));
    if (!lit)
      return;
    uint64_t n = lit->getZExtValue();
    auto field = [&](Field f) -> uint64_t {
      switch (f) {
      case Field::One:
        return 1;
      case Field::Literal:
        return n;
      case Field::Negative:
        return -n;
      case Field::Power:
        return uint64_t(1) << (n & 63);
      default:
        return 0;
      }
    };
    for (auto &rule : indexRules)
      if (rule.opcode == i->getOpcodeName()) {
        if (rule.scale == Field::Power && n >= 64)
          return;
        auto scale = field(rule.scale);
        if (!std::has_single_bit(scale))
          return;
        indices[i] = {i->getOperand(0), scale, field(rule.disp)};
        return;
      }
  }
  bool useGraphs = true, hasGraphs = false;
  unsigned graphCount = 0, graphShared = 0, graphNodes = 0;

  // Bind wires backwards. Repeated wires must denote the same SSA value.
  // The graph can cross unrelated instructions because only total integer
  // operations disappear. Memory consumers stay at their original sites.
  bool graphIndex(const Instruction *root) {
    if (!root || !isa<BinaryOperator>(root) || !root->getType()->isIntegerTy(64))
      return false;
    if (indices.contains(root))
      return true;
    bool fanout = !root->hasOneUse();
    if (!fanout && !isa<BinaryOperator>(root->getOperand(0)) &&
        !isa<BinaryOperator>(root->getOperand(1)))
      return false;
    if (root->hasNUsesOrMore(5))
      return false;
    for (auto &rule : addressGraphs) {
      if (rule.steps[rule.count - 1].op != root->getOpcode() ||
          (rule.count == 1 && !fanout))
        continue;
      V wires[5] = {};
      wires[1 + rule.count] = root;
      bool valid = true, shared = fanout;
      unsigned refs[5] = {};
      for (int j = rule.count - 1; j >= 0 && valid; --j) {
        auto step = rule.steps[j];
        auto *op = dyn_cast_or_null<BinaryOperator>(wires[j + 2]);
        if (!op || op->getOpcode() != step.op || op->getParent() != root->getParent()) {
          valid = false;
          break;
        }
        unsigned side = 0;
        for (unsigned id : {step.left, step.right}) {
          auto v = op->getOperand(side++);
          if (wires[id] && wires[id] != v)
            valid = false;
          wires[id] = v;
          ++refs[id];
        }
      }
      if (!valid || isa<Constant>(wires[0]) || !isa<ConstantInt>(wires[1]))
        continue;
      // Exact internal use counts exclude escaping results. Do not bind
      // two different producer slots to the same instruction.
      for (unsigned j = 2; j <= rule.count; ++j) {
        valid &= wires[j]->hasNUses(refs[j]) && !indices.contains(wires[j]);
        shared |= refs[j] > 1;
        for (unsigned k = 0; k < j; ++k)
          valid &= wires[j] != wires[k];
      }
      if (!valid)
        continue;
      uint64_t disp = cast<ConstantInt>(wires[1])->getZExtValue() * uint64_t(rule.factor);
      for (auto *user : root->users()) {
        auto *g = dyn_cast<GetElementPtrInst>(user);
        if (!g || g->getNumIndices() != 1 || g->getPointerAddressSpace() ||
            g->getParent() != root->getParent() || !g->getSourceElementType()->isSized())
          return false;
        auto size = dl.getTypeAllocSize(g->getSourceElementType());
        if (size.isScalable() || !size.getFixedValue() || size.getFixedValue() > 8)
          return false;
        uint64_t stride = size.getFixedValue(), scale = stride * rule.scale;
        if (scale > 8 || byteShifts[scale] < 0 || !fieldModes[byteShifts[scale]] ||
            !isInt<32>(int64_t(stride * disp)))
          return false;
      }
      for (unsigned j = 2; j <= rule.count + 1u; ++j)
        indices[wires[j]] = {wires[0], rule.scale, disp, root};
      hasGraphs = true;
      ++graphCount;
      graphShared += shared;
      graphNodes += rule.count;
      return true;
    }
    return false;
  }
  void planIndex(GetElementPtrInst &g) {
    if (g.getNumIndices() != 1 || !g.getSourceElementType()->isSized())
      return;
    auto *outer = dyn_cast<Instruction>(g.getOperand(1));
    if (x && useGraphs && dl.getIndexSizeInBits(0) == 64 && graphIndex(outer))
      return;
    planTerm(outer);
    if (!x || !outer || !indices.contains(outer))
      return;
    // Compose two verified affine fields modulo 2^64. Never cross a
    // narrower arithmetic operation that can wrap before extension.
    auto a = indices.lookup(outer);
    auto *inner = dyn_cast<Instruction>(a.source);
    planTerm(inner);
    if (inner && indices.contains(inner)) {
      auto b = indices.lookup(inner);
      if (a.scale * b.scale != 0) {
        indices[outer] = {b.source, a.scale * b.scale, a.disp + a.scale * b.disp};
        ++fusedIndices;
      } else
        indices.erase(inner);
    }
  }
  // Rewrite a term of the byte offset using the proved coefficient pair.
  template <class Terms> void simplify(Terms &terms, APInt &off) {
    if (terms.size() != 1)
      return;
    auto &[idx, scale] = terms.front();
    auto it = indices.find(idx);
    if (it == indices.end())
      return;
    auto v = it->second;
    off += scale * v.disp;
    scale *= v.scale;
  }
  int indexReg(V index, int scratch) {
    if (auto it = indices.find(index); it != indices.end())
      return read(it->second.source, scratch);
    return read(index, scratch, true);
  }
  void strength(Instruction &i, const Reduction &rule, bool rem) {
    // Keep the dividend live for the residual, including when it is spilled.
    int input = read(i.getOperand(0), x ? args[0] : tmp);
    int k = args[1], q = ret;
    if (rule.shift >= 64) {
      require(rule.op == 2, "unsupported high-half form");
      imm(k, rule.parameter);
      if (x) {
        mov(ret, input);
        rex(0, k);
        byte(0xf7);
        mod(4, k); // unsigned RDX:RAX
        shift(q, 2, rule.shift - 64, 1);
      } else {
        word(a ? 0x9bc07c00 | (k << 16) | (input << 5) | q
               : 0x02003033 | (k << 20) | (input << 15) | (q << 7));
        shift(q, q, rule.shift - 64, 1);
      }
    } else {
      if (rule.op == 0 && !rule.parameter)
        mov(q, input);
      else if (x && rule.op == 2 && isInt<32>(int64_t(rule.parameter))) {
        rex(q, input);
        byte(0x69);
        mod(q, input);
        word(rule.parameter);
      } else {
        imm(k, rule.parameter);
        alu(rule.op, q, input, k);
      }
      shift(q, q, rule.shift, 1);
    }
    V other = remainder.lookup(&i);
    if (rem || other) {
      int result = x ? 2 : tmp;
      imm(k, rule.divisor);
      alu(residualFirst, k, k, q);
      alu(residualLast, result, input, k);
      home(rem ? &i : other, result, true);
      if (other)
        ++pairs;
    }
    if (!rem)
      home(&i, q, true);
    reduced += 1 + bool(other);
  }
  size_t recipes = 0, ops = 0, fused = 0, patterns = 0;
  Emitter(Module &m, const json::Object &table) : dl(m.getDataLayout()) {
    auto arch = Triple(m.getTargetTriple()).getArch();
    x = arch == Triple::x86_64;
    a = arch == Triple::aarch64;
    r = arch == Triple::riscv64;
    require((x || a || r) && dl.isLittleEndian() && dl.getPointerSize() == 8 &&
                Triple(m.getTargetTriple()).isOSLinux(),
            "requires 64-bit little-endian Linux");
    if (r)
      if (auto *abi = m.getModuleFlag("target-abi"))
        require(isa<MDString>(abi) &&
                    cast<MDString>(abi)->getString() == "lp64d",
                "expected RISC-V lp64d");
    target = x ? FP_X64 : a ? FP_A64 : FP_RV64IM;
    sp = x ? 4 : a ? 31 : 2;
    ret = x ? 0 : a ? 0 : 10;
    tmp = x ? 10 : a ? 14 : 29;
    addr = x ? 11 : a ? 15 : 30;
    if (x) {
      args = {7, 6, 2, 1, 8, 9};
      saved = {3, 5, 12, 13, 14, 15};
    } else {
      for (int k = 0; k < 8; k++)
        args.push_back(a ? k : k + 10);
      for (int k = 0; k < (a ? 10 : 12); k++)
        saved.push_back(a ? k + 19 : k < 2 ? k + 8 : k + 16);
    }
    callee = saved.size();
    // Exclude both recipe inputs, the result and non-x64 address temporaries.
    if (x)
      saved.insert(saved.end(), {8, 9, 1, 2, 10, 11});
    else if (a)
      saved.insert(saved.end(),
                   {2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 16, 17});
    else
      saved.insert(saved.end(), {12, 13, 14, 15, 16, 17, 5, 6, 7, 28, 31});
    for (auto &kv : table) {
      auto key = kv.second.getAsString();
      require(key && fp_dag_arity(fp_dag_find(key->str().c_str())) == 2,
              "invalid binary cover");
      covers[kv.first.str()] = key->str();
    }
    // Resolve the supplied semantic cover once per opcode and module.
    for (unsigned op = Instruction::BinaryOpsBegin; op < Instruction::BinaryOpsEnd; ++op) {
      auto it = covers.find(Instruction::getOpcodeName(op));
      if (it == covers.end())
        continue;
      static constexpr StringLiteral keys[] = {
          "rv64.add.reg.reg.reg", "rv64.sub.reg.reg.reg",
          "rv64.mul.reg.reg.reg", "rv64.and.reg.reg.reg",
          "rv64.or.reg.reg.reg",  "rv64.xor.reg.reg.reg"};
      binary[op].key = &it->second;
      for (unsigned k = 0; k < std::size(keys); ++k)
        if (keys[k] == it->second)
          binary[op].primitive = k;
    }
  }
  Ref ref(const Constant *c) {
    if (auto *g = dyn_cast<GlobalValue>(c))
      return {symbol(g)};
    if (auto *gep = dyn_cast<GEPOperator>(c)) {
      APInt off(64, 0);
      require(gep->accumulateConstantOffset(dl, off),
              "nonconstant initializer");
      auto v = ref(cast<Constant>(gep->getPointerOperand()));
      v.addend = uint64_t(v.addend) + off.getZExtValue();
      return v;
    }
    throw std::runtime_error("unsupported constant expression");
  }
  unsigned signedLoads = 0, signedSpills = 0, cleanResults = 0, fusedIndices = 0;
  unsigned scaledProducts = 0, frameOperands = 0, predicateHomes = 0;
  void immediateProduct(int out, int src, int64_t n, bool wide) {
    rex(out, src, wide);
    bool small = isInt<8>(n);
    byte(small ? product8 : 0x69);
    mod(out, src);
    if (small) {
      byte(n);
      ++products;
    } else
      word(n);
  }
  void signedRead(unsigned width, int dst, int base, int disp, int index = -1,
                  int scale = 0) {
    // Just like rawAccess, a read into a different register preserves
    // the last frame slot. bind invalidates the fact at a label.
    bool keep = stackEnd == code.size() && dst != sp && dst != stackReg;
    auto op = signedReads[std::countr_zero(width / 8)];
    rex(dst, base, true, false, std::max(0, index));
    if (op > 255)
      byte(op >> 8);
    byte(op & 255);
    mem(dst, base, disp, index, scale);
    if (keep)
      stackEnd = code.size();
  }
  // The native frame is fixed between the prologue and epilogue.
  // Materialize escaping arguments at the call. Keep other pointer
  // representations (notably integer aliases) on the usual path.
  static bool frameAddress(const AllocaInst &al) {
    return simpleAddressCost < reloadCost[0] && al.isStaticAlloca() &&
           llvm::all_of(al.users(), [](auto *u) {
             return isa<LoadInst, StoreInst, GetElementPtrInst, CallInst>(u);
           });
  }
  bool useEmission = true, useSSA = false;
  unsigned wordResults = 0, omittedExtensions = 0, shortExtensions = 0,
           lowJoins = 0, lowTransfers = 0;

  // A skipped cleanup grants only the low bits. Follow every use through
  // copies and through operations which can pass upper bits onwards.
  // A normalizing consumer is a boundary: if its own cleanup is omitted
  // it independently establishes the same obligation at its output.
  bool acceptsLow(const Instruction &root, unsigned j) {
    const Instruction *work[12] = {&root};
    unsigned size = 1, budget = 24, joins = 0;
    for (unsigned k = 0; k < size; ++k) {
      for (auto &edge : work[k]->uses()) {
        if (!budget--)
          return false;
        auto *user = dyn_cast<Instruction>(edge.getUser());
        if (!user)
          return false;
        if (isa<TruncInst>(user) ||
            (isa<StoreInst>(user) && edge.getOperandNo() == 0))
          continue;
        if (isa<SExtInst>(user) && !aliases.contains(user))
          continue;
        if (!isa<PHINode>(user)) {
          int op = mixedOp(user->getOpcode());
          if (op < 0 || !(compat[j][op][0] & 1) || (x && fold(user)))
            return false;
          auto rule = r && useMixed ? mixedProducer(*user, mixedSign(user)) : MixRule{};
          if (rule.bits) {
            if (!rule.loose)
              return false;
            if (rule.loose == 2)
              continue;
          } else {
            // Ordinary add/sub/mul restore the result width, while clean
            // logic forms assume zero inputs and need a downstream proof.
            if (!(compat[j][op][4] & 2))
              continue;
            if (isa<ConstantInt>(user->getOperand(1)) && (compat[j][op][1] & 2))
              continue;
          }
        }
        if (std::find(work, work + size, user) != work + size)
          continue;
        if (size == std::size(work))
          return false;
        joins += isa<PHINode>(user);
        work[size++] = user;
      }
    }
    lowJoins += joins;
    lowTransfers += size - 1;
    return true;
  }

  void finishWidth(Instruction &i, int out, unsigned w) {
    if (useEmission && (w == 8 || w == 16 || w == 32)) {
      unsigned j = std::countr_zero(w / 8);
      if ((isa<BinaryOperator, TruncInst>(i)) && acceptsLow(i, j)) {
        ++omittedExtensions;
        return;
      }
      if (r && useMixed && demandCost[machine()][j].zero < rvCleanCost[j]) {
        auto rule = mixedTable.entry[j][mixedCast][0][3];
        if (rule.bits && rule.recipe == 5) {
          ++shortExtensions;
          return mixWord(rule, out, out, rule.param);
        }
      }
    }
    extend(out, w);
  }

  bool useMixed = true;
  unsigned mixedALU = 0, mixedReads = 0, mixedTests = 0, mixedCasts = 0;

  static int mixIndex(Type *t) {
    return t->isIntegerTy(8) ? 0 : t->isIntegerTy(16) ? 1 :
           t->isIntegerTy(32) ? 2 : t->isIntegerTy(64) ? 3 : -1;
  }
  static MixRule mixedLookup(int op, unsigned j, V rhs, bool sign, bool shift) {
    auto &choices = mixedTable.entry[j][op][sign];
    auto *c = dyn_cast<ConstantInt>(rhs);
    if (!c)
      return choices[0];
    uint64_t n = c->getZExtValue();
    if (!shift && !n && choices[2].bits)
      return choices[2];
    unsigned limit = shift ? (8u << j) - 1 : j ? 2046 : 127;
    return n <= limit ? choices[1] : MixRule{};
  }
  static MixRule mixedProducer(const Instruction &i, bool sign) {
    int j = mixIndex(i.getType());
    if (j < 0 || j == 3)
      return {};
    if (isa<TruncInst>(i) && mixIndex(i.getOperand(0)->getType()) >= 0)
      return mixedTable.entry[j][mixedCast][sign][3];
    int op = mixedOp(i.getOpcode());
    if (op < 0)
      return {};
    return mixedLookup(op, j, i.getOperand(1), sign, i.isShift());
  }
  // Only replace a canonical home when every use wants the signed value.
  // The alias extends the producer's lifetime through the cast's uses.
  static bool mixedSign(const Instruction *i) {
    if (!i || !i->hasOneUse())
      return false;
    auto *user = dyn_cast<SExtInst>(*i->user_begin());
    return user && user->getType()->isIntegerTy(64) &&
           (signedLoad(dyn_cast<LoadInst>(i)) || mixedProducer(*i, true).bits);
  }
  void mixWord(MixRule rule, int out, int src, int field) {
    word(rule.bits | unsigned(out) << 7 | unsigned(src) << 15 |
         unsigned(field) << 20);
  }
  void emitMix(MixRule rule, int out, V lhs, V rhs) {
    int src = read(lhs, args[0]), field = rule.param;
    if (rule.recipe < 2) {
      field = read(rhs, args[1]);
      if (rule.recipe)
        std::swap(src, field);
    } else if (rule.recipe != 5) {
      int n = cast<ConstantInt>(rhs)->getZExtValue();
      field = rule.recipe == 2 ? n : rule.recipe == 3 ? -n : n + 1;
    }
    mixWord(rule, out, src, field);
  }

  void get(V v, int reg, bool sign = false) {
    auto w = width(v->getType());
    if (x && isa<AllocaInst>(v) && !slot.contains(v))
      return offset(reg, sp, storage.at(v));
    if (auto *i = dyn_cast<ConstantInt>(v))
      imm(reg, sign ? i->getSExtValue() : i->getZExtValue());
    else if (auto *c = dyn_cast<ConstantFP>(v))
      imm(reg, c->getValueAPF().bitcastToAPInt().getZExtValue());
    else if (isa<ConstantPointerNull, UndefValue>(v))
      imm(reg, 0);
    else if (auto *expr = dyn_cast<ConstantExpr>(v);
             expr && expr->getOpcode() == Instruction::IntToPtr &&
             isa<ConstantInt>(expr->getOperand(0)))
      imm(reg, cast<ConstantInt>(expr->getOperand(0))
                   ->getValue()
                   .zextOrTrunc(64)
                   .getZExtValue());
    else if (auto *c = dyn_cast<Constant>(v)) {
      address(reg, ref(c));
    } else {
      if (x && sign && (w == 8 || w == 16 || w == 32)) {
        int src = dest(v, -1);
        if (src >= 0)
          return signExtend(reg, src, w);
        int n = location(v);
        if (n >= 0 && n < vectorBase && !rebuild.contains(v)) {
          ++signedSpills;
          return signedRead(w, reg, sp, n);
        }
      }
      if (r && useMixed && sign && w == 32) {
        auto rule = mixedTable.entry[2][mixedCast][1][3];
        if (rule.bits) {
          ++mixedCasts;
          return mixWord(rule, reg, read(v, reg), rule.param);
        }
      }
      home(v, reg);
      if (sign)
        extend(reg, w, true);
    }
  }
  unsigned flexibleDivs = 0, flexibleRems = 0;
  const SignedPlan *signedPlan(const Instruction &i) const {
    if (!x || (i.getOpcode() != Instruction::SDiv &&
               i.getOpcode() != Instruction::SRem))
      return nullptr;
    auto *literal = dyn_cast<ConstantInt>(i.getOperand(1));
    if (!literal || !literal->getType()->isIntegerTy() ||
        literal->getBitWidth() > 64 || literal->isNegative())
      return nullptr;
    uint64_t d = literal->getZExtValue();
    if (d < 2 || !std::has_single_bit(d))
      return nullptr;
    return &signedPlans[std::countr_zero(d)];
  }
  // A signed extension into the proven i64 domain preserves the quotient
  // and remainder for every positive divisor. Keep the dividend intact
  // until the final join. Neither the divider nor a call barrier is needed.
  void signedProgram(Instruction &i, const SignedPlan &p) {
    bool rem = i.getOpcode() == Instruction::SRem;
    int input = read(i.getOperand(0), args[0], true);
    int out = dest(&i, ret);
    int q = rem ? args[1] : out;
    require(input != q, "signed program input overlap");
    shift(q, input, p.n, p.first);
    if (p.h)
      shift(q, q, p.h, p.second);
    require(alu(p.op, q, q, input), "missing signed combine");
    shift(q, q, p.tail, p.last);
    if (rem) {
      shift(q, q, p.scale, 0);
      require(alu(p.join, out, input, q), "missing signed remainder");
      ++flexibleRems;
    } else
      ++flexibleDivs;
    extend(out, width(i.getType()));
    home(&i, out, true);
  }
  unsigned nativeSigned = 0;
  // Same sign/magnitude decomposition as graph() below. Only DIV itself
  // requires RDX:RAX. The sign operations use generated destructive forms.
  void signedDivide(Instruction &i) {
    auto adjust = [&](int value, int mask) {
      require(alu(signFirst, value, value, mask) &&
              alu(signLast, value, value, mask), "missing sign form");
    };
    int sign = args[0], divisor = args[1];
    get(i.getOperand(0), ret, true);
    get(i.getOperand(1), divisor, true);
    shift(sign, ret, signShift, signMode);
    shift(2, divisor, signShift, signMode);
    adjust(ret, sign);
    adjust(divisor, 2);
    V other = remainder.lookup(&i);
    bool rem = i.getOpcode() == Instruction::SRem;
    if (other)
      mov(tmp, sign);
    if (!rem)
      require(alu(signJoin, sign, sign, 2), "missing sign join");
    // On defined inputs the unsigned divisor is nonzero and the high
    // half is zero. Even abs(INT_MIN) fits the unsigned low half.
    imm(2, 0);
    rex(0, divisor);
    byte(0xf7);
    mod(6, divisor);
    auto finish = [&](V value, int reg, int mask) {
      adjust(reg, mask);
      extend(reg, width(i.getType()));
      home(value, reg, true);
    };
    if (other) {
      finish(other, 2, tmp);
      ++pairs;
    }
    finish(&i, rem ? 2 : ret, sign);
    ++nativeSigned;
  }
  // On LLVM-defined inputs signed division is unsigned division of
  // magnitudes followed by sign restoration. Use wrapping operations also
  // for INT_MIN. The remainder has the dividend's sign.
  std::vector<fp_dag_node> graph(const string &key) {
    if (key != "sdiv" && key != "srem")
      return {{fp_dag_find(key.c_str()), 0, 1, 0}};
    std::vector<fp_dag_node> nodes = {{0, 0, 0, 63}};
    auto op = [&](const string &name, unsigned lhs, unsigned rhs) {
      nodes.push_back({fp_dag_find(covers.at(name).c_str()), lhs, rhs, 0});
      return unsigned(nodes.size() + 2);
    };
    auto applySign = [&](unsigned v, unsigned mask) {
      return op("sub", op("xor", v, mask), mask);
    };
    unsigned sx = op("ashr", 0, 3), sy = op("ashr", 1, 3);
    unsigned u = applySign(0, sx), v = applySign(1, sy);
    unsigned result = op(key == "sdiv" ? "udiv" : "urem", u, v);
    applySign(result, key == "sdiv" ? op("xor", sx, sy) : sx);
    return nodes;
  }
  // A complete DAG recipe takes ABI arguments and returns an ABI value.
  // Inline it at the use site, checking the exact final return instruction.
  void recipe(const string &key) {
    auto &bytes = cache[key];
    if (bytes.empty()) {
      auto nodes = graph(key);
      unsigned char data[FP_DAG_BYTES];
      size_t size =
          fp_dag_emit(nodes.data(), nodes.size(), target, data, sizeof data);
      string end = x   ? "\xc3"
                   : a ? string("\xc0\x03\x5f\xd6", 4)
                       : string("\x67\x80\0\0", 4);
      require(size > end.size() &&
                  !memcmp(data + size - end.size(), end.data(), end.size()),
              "no inline cover: " + key);
      bytes.assign(reinterpret_cast<char *>(data), size - end.size());
    }
    code += bytes;
    ++recipes;
  }
  int dest(V v, int fallback) {
    auto it = slot.find(v);
    return it != slot.end() && it->second < 0 ? saved[-1 - it->second]
                                              : fallback;
  }
  int read(V v, int scratch, bool sign = false) {
    if (!sign || width(v->getType()) == 64) {
      int reg = dest(v, -1);
      if (reg >= 0)
        return reg;
    }
    get(v, scratch, sign);
    return scratch;
  }
  unsigned sharedBases = 0, indexed = 0, narrowStores = 0, loadOps = 0,
           spillOps = 0;
  static bool directStore(const Instruction *i) {
    if (!isa<TruncInst>(i) || !i->hasOneUse() || !i->getType()->isIntegerTy())
      return false;
    auto *st = dyn_cast<StoreInst>(*i->user_begin());
    unsigned w = i->getType()->getIntegerBitWidth();
    return st && st->isSimple() && w < 64 && (directStores & (1ULL << w));
  }
  // Two nearby consumers can share the addressing mode without extending
  // the base and index across a call or a block boundary.
  bool localPair(GetElementPtrInst &g) {
    if (!g.hasNUses(2))
      return false;
    unsigned budget = 6, left = 2;
    for (auto *i = g.getNextNode(); i && budget--; i = i->getNextNode()) {
      if (isa<CallBase>(i))
        return false;
      if ((isa<LoadInst>(i) && i->getOperand(0) == &g) ||
          (isa<StoreInst>(i) && i->getOperand(1) == &g))
        if (!--left)
          return true;
    }
    return false;
  }
  // A plain scaled address emits one LEA. Neither auxiliary register
  // needs to be kept free across it.
  bool plainScaled(const GetElementPtrInst &g) const {
    if (g.getNumIndices() != 1 || isa<Constant>(g.getOperand(1)) ||
        indices.contains(g.getOperand(1)) ||
        !g.getSourceElementType()->isSized())
      return false;
    auto stride = dl.getTypeAllocSize(g.getSourceElementType());
    return !stride.isScalable() && stride.getFixedValue() <= 8 &&
           byteShifts[stride.getFixedValue()] >= 0;
  }
  // The same test controls both deferred definitions and their only read.
  // A select can defer its comparison to another block. Never move a
  // memory access that far, even if the address itself is available.
  bool useFusion = true;
  unsigned fusedFields = 0, fusedFlags = 0;
  struct ExtendedTest {
    const LoadInst *load = nullptr;
    int cc = 0;
    int8_t field = 0;
  };
  ExtendedTest extendedTest(const Instruction *ext) const {
    if (!ext || !isa<ZExtInst, SExtInst>(ext) || !ext->hasOneUse())
      return {};
    auto *l = dyn_cast<LoadInst>(ext->getOperand(0));
    if (!l || !l->isSimple() || !l->hasOneUse() || l->getNextNode() != ext)
      return {};
    auto *c = dyn_cast_or_null<ICmpInst>(ext->getNextNode());
    if (!c || c->getOperand(0) != ext)
      return {};
    auto *k = dyn_cast<ConstantInt>(c->getOperand(1));
    auto *t = l->getType();
    if (!k || !(t->isIntegerTy(8) || t->isIntegerTy(16) || t->isIntegerTy(32)) ||
        !(k->getBitWidth() == 16 || k->getBitWidth() == 32 || k->getBitWidth() == 64))
      return {};
    if (c->hasOneUse()) {
      auto *u = cast<Instruction>(*c->user_begin());
      if (isa<SelectInst>(u) ||
          (StringRef(u->getOpcodeName()) == "br" && c->getNextNode() != u))
        return {};
    }
    unsigned w = width(t);
    bool sign = isa<SExtInst>(ext);
    auto narrow = k->getValue().trunc(w);
    if (!narrow.isSignedIntN(8) ||
        (sign ? narrow.sext(k->getBitWidth()) : narrow.zext(k->getBitWidth())) != k->getValue())
      return {};
    int cc = extendedTests[std::countr_zero(w / 8)][sign][c->getPredicate() - CmpInst::ICMP_EQ];
    if (cc == 255)
      return {};
    return {l, cc, int8_t(narrow.getSExtValue())};
  }
  unsigned fieldGroups = 0;
  // A scaled pointer and its constant-offset children can share the
  // original base and index. Only delay the address, never the access.
  void foldFields(GetElementPtrInst &g, Address root) {
    if (!x || g.getPointerAddressSpace() || dl.getIndexSizeInBits(0) != 64 ||
        g.hasNUsesOrMore(5))
      return;
    SmallVector<std::pair<GetElementPtrInst *, int>, 4> fields;
    SmallVector<Instruction *, 4> accesses;
    for (auto &use : g.uses()) {
      Use *edge = &use;
      if (auto *child = dyn_cast<GetElementPtrInst>(edge->getUser())) {
        APInt delta(64, 0);
        if (edge->getOperandNo() || !child->hasOneUse() ||
            !child->accumulateConstantOffset(dl, delta))
          return;
        delta += root.disp;
        if (!delta.isSignedIntN(32))
          return;
        fields.emplace_back(child, int(delta.getSExtValue()));
        edge = &*child->use_begin();
      }
      auto *access = dyn_cast<Instruction>(edge->getUser());
      if (!access || !(isa<LoadInst>(access) ||
                       (isa<StoreInst>(access) && edge->getOperandNo() == 1)))
        return;
      accesses.push_back(access);
    }
    if (fields.empty())
      return;
    unsigned left = accesses.size(), budget = 12;
    for (auto *i = g.getNextNode(); i && budget--; i = i->getNextNode()) {
      if (isa<CallBase>(i))
        return;
      if (llvm::is_contained(accesses, i) && !--left) {
        foldedOffsets[&g] = root;
        for (auto [field, disp] : fields)
          foldedOffsets[field] = {disp, root.index, root.scale, true};
        if (g.hasOneUse())
          ++fusedFields;
        else
          ++fieldGroups;
        return;
      }
    }
  }
  V foldedBase(V ptr, Address mode) {
    auto *base = cast<GetElementPtrInst>(ptr)->getPointerOperand();
    return mode.nested ? cast<GetElementPtrInst>(base)->getPointerOperand() : base;
  }
  // Keep a shared variable component in the ordinary GEP home. Move
  // only the constant field into each memory operand. No new live ranges.
  DenseMap<V, int> fieldOffsets;
  unsigned strideUses = 0, fieldSplits = 0, sharedSplits = 0;
  bool splitField(GetElementPtrInst &g, int disp) {
    if (g.use_empty() || g.hasNUsesOrMore(9) || (r && !isInt<12>(disp)))
      return false;
    for (auto &use : g.uses()) {
      auto *i = dyn_cast<Instruction>(use.getUser());
      if (!i || i->getParent() != g.getParent())
        return false;
      Type *t = nullptr;
      if (auto *l = dyn_cast<LoadInst>(i); l && l->isSimple())
        t = l->getType();
      if (auto *s = dyn_cast<StoreInst>(i); s && s->isSimple() && use.getOperandNo() == 1)
        t = s->getValueOperand()->getType();
      if (!t || (!t->isIntegerTy() && !t->isPointerTy()))
        return false;
      unsigned bits = width(t);
      if (bits != 8 && bits != 16 && bits != 32 && bits != 64)
        return false;
      unsigned size = bits / 8;
      if (!(strideFields[machine()] & size))
        return false;
      if (a && (disp < 0 || unsigned(disp) % size || unsigned(disp) / size >= 4096))
        return false;
    }
    fieldOffsets[&g] = disp;
    ++fieldSplits;
    sharedSplits += !g.hasOneUse();
    return true;
  }

  // The generator proves each table entry with distinct symbolic base
  // and index. Keep both intact until the final write, including aliases.
  void strideAddress(int out, int base, int index, unsigned plan, int disp) {
    unsigned first = plan & 255, last = plan >> 8;
    ++strideUses;
    if (x) {
      immediateProduct(tmp, index, first, true);
      rex(out, base, true, false, tmp);
      byte(0x8d);
      mem(out, base, disp, tmp, last);
    } else if (a) {
      word(0x8b000000 | (index << 16) | (first << 10) | (index << 5) | tmp);
      word(0x8b000000 | (tmp << 16) | (last << 10) | (base << 5) | out);
    } else {
      shift(tmp, index, first, 0);
      require(alu(last, tmp, tmp, index) && alu(0, out, base, tmp), "missing stride form");
    }
  }

  void foldAddress(GetElementPtrInst &g) {
    if (g.use_empty() || (x && foldedOffsets.contains(&g)))
      return;
    if ((x || a) && !g.hasAllConstantIndices() &&
        (g.hasOneUse() || (x ? !g.hasNUsesOrMore(5) : localPair(g)))) {
#if LLVM_VERSION_MAJOR >= 23
      SmallMapVector<Value *, APInt, 4> terms;
#else
      MapVector<Value *, APInt> terms;
#endif
      APInt off(64, 0);
      if (!g.collectOffset(dl, 64, terms, off))
        return;
      simplify(terms, off);
      if (terms.size() != 1 || !off.isSignedIntN(32))
        return;
      auto &[idx, scale] = terms.front();
      if (scale.ugt(8) || (!g.hasOneUse() && indices.contains(idx) &&
                           !(loopUpdates && updateAddresses.contains(&g))))
        return;
      int shift = byteShifts[scale.getZExtValue()];
      if (shift < 0)
        return;
      if (x && useFusion && g.hasOneUse() && fieldModes[shift] &&
          isa<GetElementPtrInst>(*g.user_begin())) {
        foldFields(g, {int(off.getSExtValue()), idx, shift});
        return;
      }
      if (!g.hasOneUse() && !localPair(g)) {
        if (fieldModes[shift])
          foldFields(g, {int(off.getSExtValue()), idx, shift});
        return;
      }
      for (auto &use : g.uses()) {
        auto *u = use.getUser();
        Type *t = nullptr;
        if (isa<LoadInst>(u))
          t = u->getType();
        if (isa<StoreInst>(u) && use.getOperandNo() == 1)
          t = u->getOperand(0)->getType();
        if (!t || (a && (off != 0 || (shift && width(t) != (8u << shift)))))
          return;
      }
      foldedOffsets[&g] = {int(off.getSExtValue()), idx, shift};
      ++indexed;
      return;
    }
    if (!g.hasOneUse()) {
      // One displacement, several consumers. Every access must be
      // encodable, and the GEP must never escape as a stored value.
      APInt off(64, 0);
      if (!g.hasAllConstantIndices() || !g.accumulateConstantOffset(dl, off) ||
          !off.isSignedIntN(32))
        return;
      int n = off.getSExtValue();
      if (r && !isInt<12>(n))
        return;
      for (auto &use : g.uses()) {
        Type *t = nullptr;
        if (auto *l = dyn_cast<LoadInst>(use.getUser()))
          t = l->getType();
        if (auto *s = dyn_cast<StoreInst>(use.getUser());
            s && use.getOperandNo() == 1)
          t = s->getValueOperand()->getType();
        if (!t) {
          if (x && isa<GetElementPtrInst>(use.getUser()))
            foldFields(g, {n});
          return;
        }
        unsigned size = (width(t) + 7) / 8;
        if (a && (n < 0 || n % size || n / size >= 4096))
          return;
      }
      ++sharedBases;
      foldedOffsets[&g] = {n};
      return;
    }
    auto *user = *g.user_begin();
    Type *t = nullptr;
    if (auto *l = dyn_cast<LoadInst>(user))
      t = l->getType();
    if (auto *st = dyn_cast<StoreInst>(user);
        st && st->getPointerOperand() == &g)
      t = st->getValueOperand()->getType();
    APInt off(64, 0);
    if (!t)
      return;
    if (!g.hasAllConstantIndices())
      return;
    if (!g.accumulateConstantOffset(dl, off) || !off.isSignedIntN(32))
      return;
    int n = off.getSExtValue(), size = (width(t) + 7) / 8;
    if (x || (r && isInt<12>(n)) ||
        (a && n >= 0 && n % size == 0 && n / size < 4096))
      foldedOffsets[&g] = {n};
  }
  // Delay only an adjacent simple load, compare and branch. No other
  // memory operation or path can intervene before the memory comparison.
  bool useRepresentations = true;
  unsigned represented = 0, sliced = 0, directReads = 0;
  static bool operandPair(V l, V b) {
    auto *t = l->getType();
    return b && !isa<Constant>(l) && !isa<Constant>(b) &&
           (t->isIntegerTy(8) || t->isIntegerTy(16) ||
            t->isIntegerTy(32) || t->isIntegerTy(64));
  }
  // A branch or select may defer its predicate beyond intervening side effects.
  bool adjacentOperand(const Instruction *i) const {
    if (!x || !useRepresentations || !i->hasOneUse())
      return false;
    auto *c = dyn_cast_or_null<ICmpInst>(i->getNextNode());
    if (!c || *i->user_begin() != c || !operandPair(c->getOperand(0), c->getOperand(1)))
      return false;
    if (!c->hasOneUse())
      return true;
    auto *user = *c->user_begin();
    return !isa<SelectInst>(user) &&
           (StringRef(cast<Instruction>(user)->getOpcodeName()) != "br" ||
            c->getNextNode() == user);
  }
  void operandCompare(unsigned p, V l, V b, const LoadInst *load, int target,
                      int result) {
    unsigned j = std::countr_zero(width(l->getType()) / 8u);
    unsigned mode = 0;
    auto unwrap = [&](V v) -> V {
      if (auto *t = dyn_cast<TruncInst>(v); t && adjacentOperand(t)) {
        ++sliced;
        mode = 1;
        return t->getOperand(0);
      }
      return v;
    };
    l = unwrap(l);
    b = unwrap(b);
    auto spilled = [&](V v) {
      auto it = slot.find(v);
      return it != slot.end() && it->second >= 0 && it->second < vectorBase &&
             !rebuild.contains(v);
    };
    if (load)
      mode = load == b ? 2 : 3;
    else if (spilled(b) || spilled(l))
      mode = spilled(b) ? 2 : 3;
    auto rule = operands[mode][j][p];
    if (mode >= 2) {
      int reg = read(mode == 2 ? l : b, args[1]);
      if (load) {
        memory(false, rule.bytes * 8, reg, load->getPointerOperand(),
               rule.opcode);
        ++directReads;
      } else {
        if (rule.bytes == 2)
          byte(0x66);
        rex(reg, sp, rule.bytes == 8, rule.bytes == 1 && reg >= 4);
        byte(rule.opcode);
        mem(reg, sp, location(mode == 2 ? b : l));
        ++spillOps;
      }
    } else {
      int dst = read(l, args[0]);
      int src = read(b, args[1]);
      if (rule.bytes == 2)
        byte(0x66);
      rex(src, dst, rule.bytes == 8, rule.bytes == 1 && (dst >= 4 || src >= 4));
      byte(rule.opcode);
      mod(src, dst);
    }
    ++represented;
    if (target >= 0)
      return jump(target, rule.cc);
    predicateResult(rule.cc, result);
  }
  bool cmpLoad(const Instruction *i) const {
    auto *l = dyn_cast<LoadInst>(i);
    if (!l || !l->isSimple() || !l->hasOneUse())
      return false;
    Type *t = l->getType();
    if (!t->isPointerTy() && !t->isIntegerTy(8) && !t->isIntegerTy(16) && !t->isIntegerTy(32) &&
        !t->isIntegerTy(64))
      return false;
    if (adjacentOperand(i))
      return true;
    auto *c = dyn_cast<ICmpInst>(l->getNextNode());
    return c && *l->user_begin() == c && c->hasOneUse() &&
           c->getNextNode() == *c->user_begin() &&
           StringRef(c->getNextNode()->getOpcodeName()) == "br";
  }
  // Delay a simple read only to its immediate, sole user. A second
  // opportunity arises after allocation when an operand lives on stack.
  const MemoryRule *loadRule(const Instruction *i) const {
    auto *l = dyn_cast<LoadInst>(i);
    if (!x || !l || !l->isSimple() || !l->hasOneUse() ||
        !(l->getType()->isIntegerTy(32) || l->getType()->isIntegerTy(64)))
      return nullptr;
    auto *u = dyn_cast<BinaryOperator>(l->getNextNode());
    if (!u || u != *l->user_begin() || indices.contains(u))
      return nullptr;
    for (auto &rule : memoryRules)
      if (u->getOperand(rule.side) == l && rule.opcode == u->getOpcodeName() &&
          !isa<ConstantInt>(u->getOperand(1 - rule.side)))
        return &rule;
    return nullptr;
  }
  void arithmeticMemory(unsigned op, unsigned w, int reg, int base, int disp,
                        int index = -1, int scale = 0) {
    static constexpr unsigned opcode[] = {0x03, 0x2b, 0xaf, 0x23, 0x0b, 0x33};
    rex(reg, base, w == 64, false, std::max(0, index));
    if (op == 2)
      byte(0x0f);
    byte(opcode[op]);
    mem(reg, base, disp, index, scale);
  }
  static const MemoryRule *residentRule(const Instruction &i, unsigned side) {
    if (!isa<BinaryOperator>(i) || (!i.getType()->isIntegerTy(32) &&
                                    !i.getType()->isIntegerTy(64)) ||
        isa<Constant>(i.getOperand(1 - side)))
      return nullptr;
    for (auto &rule : residentRules)
      if (rule.side == side && rule.opcode == i.getOpcodeName())
        return &rule;
    return nullptr;
  }
  bool memoryOperand(Instruction &i, unsigned w, int out) {
    if (!x || (w != 32 && w != 64))
      return false;
    if (auto *rule = i.getPrevNode() ? loadRule(i.getPrevNode()) : nullptr) {
      auto *load = cast<LoadInst>(i.getPrevNode());
      V ptr = load->getPointerOperand();
      Address mode{};
      if (auto it = foldedOffsets.find(ptr); it != foldedOffsets.end()) {
        mode = it->second;
        ptr = foldedBase(ptr, mode);
      }
      auto *lhs = i.getOperand(1 - rule->side);
      if (combinedLoads.contains(lhs))
        memory(false, w, out, cast<LoadInst>(lhs)->getPointerOperand());
      else
        get(lhs, out);
      int base = addressBase(ptr, mode);
      int index = mode.index ? indexReg(mode.index, args[1]) : -1;
      arithmeticMemory(rule->primitive, w, out, base, mode.disp, index,
                       mode.scale);
      ++loadOps;
      return true;
    }
    for (unsigned side : {1u, 0u}) {
      if (i.getOperand(side) == cached) {
        if (auto *rule = residentRule(i, side)) {
          get(i.getOperand(1 - side), out);
          require(alu(rule->primitive, out, out, ret, false, 0, w == 32),
                  "missing resident form");
          ++residentUses;
          return true;
        }
      }
      auto it = slot.find(i.getOperand(side));
      if (it == slot.end() || it->second < 0 || it->second >= vectorBase ||
          isa<ConstantInt>(i.getOperand(1 - side)))
        continue;
      for (auto &rule : memoryRules)
        if (rule.side == side && rule.opcode == i.getOpcodeName()) {
          get(i.getOperand(1 - side), out);
          arithmeticMemory(rule.primitive, w, out, sp, it->second);
          ++spillOps;
          return true;
        }
    }
    return false;
  }
  unsigned memoryTests = 0;
  int addressBase(V ptr, Address &mode) {
    if (x && isa<AllocaInst>(ptr) && !slot.contains(ptr)) {
      int64_t disp = int64_t(storage.at(ptr)) + mode.disp;
      if (isInt<32>(disp)) {
        ++frameOperands;
        mode.disp = int(disp);
        return sp;
      }
    }
    return read(ptr, args[0]);
  }
  std::tuple<Address, int, int> addressMode(V ptr) {
    Address mode{};
    if (!fieldOffsets.empty())
      mode.disp = fieldOffsets.lookup(ptr);
    if (auto it = foldedOffsets.find(ptr); it != foldedOffsets.end()) {
      mode = it->second;
      ptr = foldedBase(ptr, mode);
    }
    int base = addressBase(ptr, mode);
    int index = mode.index ? indexReg(mode.index, a ? tmp : ret) : -1;
    if (!streams.empty())
      if (auto it = streams.find(ptr); it != streams.end())
        index = it->second.base;
    return {mode, base, index};
  }
  unsigned relativeAccesses = 0;
  void memory(bool store, unsigned w, int reg, V ptr, int compareOpcode = 0, bool sign = false) {
    // Only substitute addresses already materialized by a PC32 relocation.
    // RIP cannot be combined with a SIB index.
    if (x && w == 64 && !compareOpcode && relativeOps[store] &&
        (isa<GlobalValue>(ptr) || (isa<GEPOperator>(ptr) && isa<Constant>(ptr)))) {
      auto symbol = ref(cast<Constant>(ptr));
      rex(reg, 0);
      byte(relativeOps[store]);
      byte(5 | ((reg & 7) << 3));
      symbol.addend = uint64_t(symbol.addend) - 4;
      relocate(R_X86_64_PC32, symbol);
      word(0);
      ++relativeAccesses;
      return;
    }
    auto [mode, base, index] = addressMode(ptr);
    if (a && index >= 0) {
      unsigned size = w <= 8 ? 0 : w == 16 ? 1 : w == 32 ? 2 : 3;
      require(!mode.disp && (!mode.scale || unsigned(mode.scale) == size) &&
                  (w <= 8 || w == 16 || w == 32 || w == 64),
              "unsupported indexed access");
      word(0x38206800u | (size << 30) | (store ? 0 : 0x400000) | (index << 16) |
           (mode.scale ? 0x1000 : 0) | (base << 5) | reg);
      if (sign)
        extend(reg, w, true);
    } else if (a && sign) {
      unsigned j = std::countr_zero(w / 8);
      require(mode.disp >= 0 && !(mode.disp & ((1 << j) - 1)) &&
                  (mode.disp >> j) < 4096, "invalid scaled signed load");
      word(demandCost[machine()][j].bits | unsigned(mode.disp >> j) << 10 |
           unsigned(base) << 5 | reg);
      ++demandLoads;
    } else if (compareOpcode) {
      if (w == 16)
        byte(0x66);
      rex(reg, base, w == 64, w == 8 && reg >= 4, std::max(0, index));
      byte(compareOpcode);
      mem(reg, base, mode.disp, index, mode.scale);
      ++memoryTests;
    } else
      access(store, w, reg, base, mode.disp, index, mode.scale);
  }
  unsigned decisions = 0, coalesced = 0;
  // Estimate the extra inputs kept live by delaying single-use comparisons.
  // Each comparison and the select also release a temporary.
  const BranchPlan *decision(const SelectInst *s) {
    if (!s->getType()->isIntegerTy(1) || !s->hasOneUse())
      return nullptr;
    auto *user = cast<Instruction>(*s->user_begin());
    if (StringRef(user->getOpcodeName()) != "br")
      return nullptr;
    for (unsigned side = 0; side < 2; ++side) {
      auto *lit = dyn_cast<ConstantInt>(s->getOperand(1 + side));
      if (!lit)
        continue;
      int extra = -1;
      for (auto *v : {s->getCondition(), V(s->getOperand(2 - side))}) {
        auto *cmp = dyn_cast<ICmpInst>(v);
        if (!cmp || !cmp->hasOneUse())
          continue;
        --extra;
        for (auto &op : cmp->operands())
          if (!isa<Constant>(op) && op->hasOneUse())
            ++extra;
      }
      if (extra > 0 && s->getNextNode() != user)
        return nullptr;
      return &branchPlans[side * 2 + lit->isOne()];
    }
    return nullptr;
  }
  unsigned maskBranches = 0;
  // For a shared load, ordered access or intervening instruction keep
  // the original read and the normal scalar predicate.
  static const LoadInst *maskRead(const Instruction *i) {
    if (!i || i->getOpcode() != Instruction::And || !i->hasOneUse())
      return nullptr;
    auto *l = dyn_cast<LoadInst>(i->getOperand(0));
    auto *mask = dyn_cast<ConstantInt>(i->getOperand(1));
    if (!l || !l->isSimple() || !l->hasOneUse() || l->getNextNode() != i ||
        !mask || !mask->getValue().isSignedIntN(32))
      return nullptr;
    unsigned w = mask->getBitWidth();
    if (w != 8 && w != 16 && w != 32 && w != 64)
      return nullptr;
    auto *cmp = dyn_cast<ICmpInst>(*i->user_begin());
    if (!cmp || cmp != i->getNextNode() || !cmp->hasOneUse() || !cmp->isEquality() ||
        cmp->getOperand(0) != i || !isa<ConstantInt>(cmp->getOperand(1)) ||
        !cast<ConstantInt>(cmp->getOperand(1))->isZero())
      return nullptr;
    auto *next = cmp->getNextNode();
    if (next != *cmp->user_begin() || StringRef(next->getOpcodeName()) != "br")
      return nullptr;
    return l;
  }
  static bool signedLoad(const LoadInst *l) {
    if (!l || !l->isSimple() || !l->hasOneUse())
      return false;
    auto *user = dyn_cast<SExtInst>(*l->user_begin());
    auto *t = l->getType();
    return user && user->getType()->isIntegerTy(64) &&
           (t->isIntegerTy(8) || t->isIntegerTy(16) || t->isIntegerTy(32));
  }
  unsigned coveredTests = 0, wordShiftCount = 0, wideLogic = 0;
  static uint64_t flagLiteral(const Instruction *i, const FlagCover &rule) {
    auto *rhs = cast<ConstantInt>(i->getOperand(1));
    uint64_t n = rhs->getBitWidth() == 32 ? uint64_t(rhs->getSExtValue())
                                         : rhs->getZExtValue();
    return n * uint64_t(rule.factor) + uint64_t(rule.bias);
  }
  FlagCover flagCover(const Instruction *i) {
    if (!i || !isa<BinaryOperator>(i) || !i->getType()->isIntegerTy() || !i->hasOneUse())
      return {};
    auto *cmp = dyn_cast_or_null<ICmpInst>(i->getNextNode());
    if (!cmp || cmp->getOperand(0) != i ||
        flagTests.contains(cmp))
      return {};
    // Retain the existing single-read memory covers.
    if (maskRead(i))
      return {};
    bool literal = isa<ConstantInt>(i->getOperand(1));
    if (!literal && (isa<LoadInst, Constant>(i->getOperand(0)) ||
                     isa<LoadInst, Constant>(i->getOperand(1))))
      return {};
    // Modes 0/1 compare against zero. Modes 2/3 reuse an original operand.
    V rhs = cmp->getOperand(1);
    unsigned mode = literal;
    if (!isa<ConstantInt>(rhs) || !cast<ConstantInt>(rhs)->isZero()) {
      if (literal || (rhs != i->getOperand(0) && rhs != i->getOperand(1)))
        return {};
      mode = rhs == i->getOperand(0) ? 2 : 3;
    }
    auto rule = selectFlag(guardKey(i->getOpcode(), width(i->getType()),
                                    cmp->getPredicate(), mode));
    if (rule.opcode && literal && !isInt<32>(int64_t(flagLiteral(i, rule))))
      return {};
    return rule;
  }
  bool fold(const Instruction *i) {
    if (loopUpdates && updateInputs.contains(i))
      return true;
    if (x && isa<AllocaInst>(i))
      return frameAddress(*cast<AllocaInst>(i));
    if (x && isa<LoadInst>(i))
      return combinedLoads.contains(i) || cmpLoad(i) || loadRule(i) ||
             (useFusion && extendedTest(i->getNextNode()).load == i) ||
             maskRead(i->getNextNode()) == i;
    if (x && useFusion && isa<SExtInst, ZExtInst>(i) && extendedTest(i).load)
      return true;
    if (x && ((i->getOpcode() == Instruction::And && maskRead(i)) || flagCover(i).opcode))
      return true;
    if (isa<TruncInst>(i))
      return directStore(i) || adjacentOperand(i);
    if (isa<GetElementPtrInst>(i))
      return foldedOffsets.contains(i);
    if (isa<BinaryOperator, ZExtInst>(i))
      return indices.contains(i);
    if (!isa<ICmpInst, SelectInst>(i))
      return false;
    if (!i->hasOneUse())
      return false;
    auto *user = cast<Instruction>(*i->user_begin());
    if (auto *sel = dyn_cast<SelectInst>(i))
      return decision(sel) != nullptr;
    // Delay only adjacent, single-use predicates. The select emits the
    // comparison and consumes its flags before any other IR operation.
    if (x && isa<ICmpInst>(i) && isa<SelectInst>(user) &&
        user->getOperand(0) == i && i->getNextNode() == user &&
        user->getType()->isIntegerTy() && !user->getType()->isIntegerTy(1)) {
      auto safe = [](V v) { return isa<ConstantInt>(v) || !isa<Constant>(v); };
      return safe(user->getOperand(1)) && safe(user->getOperand(2));
    }
    if (isa<ICmpInst>(i) && isa<SelectInst>(user) && fold(user))
      return true;
    if (!isa<ICmpInst>(i))
      return false;
    return StringRef(cast<Instruction>(*i->user_begin())->getOpcodeName()) ==
           "br";
  }
  unsigned literalLoads = 0, literalSpills = 0;
  unsigned flagSelects = 0, splitCalls = 0;
  int selectCC = -1;
  void predicateResult(int cc, int result) {
    if (result < 0) {
      selectCC = cc;
      return;
    }
    // SETcc writes only AL. Zero-extend straight into the allocated home.
    byte(15);
    byte(0x90 | cc);
    byte(0xc0);
    predicateHomes += result != ret;
    rex(result, ret, false);
    byte(0x0f);
    byte(0xb6);
    mod(result, ret);
  }
  // LLVM compares the low w bits. The selected instruction reads exactly
  // that many bits and sign extends its byte immediate to the same width.
  bool memoryLiteral(unsigned pred, V value, V literal, const LoadInst *load,
                     int target, int result, int overrideCC = -1, int8_t field = 0) {
    auto *c = dyn_cast_or_null<ConstantInt>(literal);
    if (overrideCC < 0 && !c && !isa_and_nonnull<ConstantPointerNull>(literal))
      return false;
    unsigned w = width(value->getType());
    if ((w != 8 && w != 16 && w != 32 && w != 64) ||
        (c && !c->getValue().isSignedIntN(8)))
      return false;
    int base = sp, index = -1;
    Address mode{};
    if (load) {
      std::tie(mode, base, index) = addressMode(load->getPointerOperand());
      ++literalLoads;
      ++memoryTests;
    } else {
      auto it = slot.find(value);
      if (it == slot.end() || it->second < 0 || it->second >= vectorBase ||
          rebuild.contains(value))
        return false;
      mode.disp = it->second;
      ++literalSpills;
      ++spillOps;
    }
    auto rule = memoryTestsByWidth[std::countr_zero(w / 8)];
    if (w == 16)
      byte(0x66);
    rex(rule.extension, base, w == 64, false, std::max(0, index));
    byte(rule.opcode);
    mem(rule.extension, base, mode.disp, index, mode.scale);
    byte(overrideCC >= 0 ? field : c ? c->getSExtValue() : 0);
    int cc = overrideCC >= 0 ? overrideCC : rule.cc[pred];
    if (target >= 0)
      jump(target, cc);
    else
      predicateResult(cc, result);
    return true;
  }
  unsigned narrowTests = 0, logicBytes = 0;
  // LLVM predicate order: eq,ne,ugt,uge,ult,ule,sgt,sge,slt,sle.
  void compare(CmpInst::Predicate pred, V l, V b, int targetLabel = -1,
               int result = 0) {
    unsigned p = pred - CmpInst::ICMP_EQ;
    require(p < 10, "invalid predicate");
    if (r && useMixed && b) {
      int j = mixIndex(l->getType());
      if (j >= 0 && (targetLabel < 0 || (p >= 6 && j < 3))) {
        auto rule = mixedLookup(mixedCmp + p, j, b, false, false);
        if (rule.bits) {
          emitMix(rule, ret, l, b);
          ++mixedTests;
          if (targetLabel >= 0) {
            word(0x463 | (ret << 15));
            jump(targetLabel);
          }
          return;
        }
      }
    }
    auto *left = dyn_cast<LoadInst>(l);
    auto *right = dyn_cast_or_null<LoadInst>(b);
    bool lm = x && left && cmpLoad(left), rm = x && right && cmpLoad(right);
    if (x && useFusion && b && isa<ConstantInt>(b)) {
      if (auto *ext = dyn_cast<Instruction>(l)) {
        if (auto t = extendedTest(ext); t.load) {
          auto *cmp = cast<ICmpInst>(ext->getNextNode());
          int cc = t.cc ^ (pred != cmp->getPredicate());
          require(memoryLiteral(p, t.load, nullptr, t.load, targetLabel, result, cc, t.field),
                  "missing extended comparison");
          ++fusedFlags;
          return;
        }
      }
    }
    if (x && memoryLiteral(p, l, b, lm ? left : nullptr, targetLabel, result))
      return;
    if (x && b) {
      auto *op = dyn_cast<Instruction>(l);
      if (auto rule = flagCover(op); rule.opcode) {
        bool literal = isa<ConstantInt>(op->getOperand(1));
        // For shared operands the two coefficients index the input registers.
        bool shared = !isa<ConstantInt>(b);
        V first = op->getOperand(shared ? rule.factor : 0);
        V second = op->getOperand(shared ? rule.bias : 1);
        int reg = read(first, args[0]);
        int field = literal ? rule.ext : first == second ? reg : read(second, args[1]);
        rex(field, reg);
        byte(rule.opcode);
        mod(field, reg);
        if (literal)
          word(flagLiteral(op, rule));
        ++coveredTests;
        auto *source = cast<ICmpInst>(op->getNextNode());
        int cc = rule.cc ^ (pred != source->getPredicate());
        if (targetLabel >= 0)
          return jump(targetLabel, cc);
        return predicateResult(cc, result);
      }
    }
    if (x && useRepresentations && operandPair(l, b))
      return operandCompare(p, l, b, lm ? left : rm ? right : nullptr, targetLabel, result);
    // Scalar homes are zero extended. Probe the original narrow sign
    // through the generated comparison without a dependent MOVSX.
    if (x && p >= 6 && !lm && !rm &&
        (l->getType()->isIntegerTy(8) || l->getType()->isIntegerTy(16))) {
      auto *literal = dyn_cast_or_null<ConstantInt>(b);
      int reg = dest(l, -1);
      if (literal && reg >= 0 &&
          ((p == 6 || p == 9) ? literal->isMinusOne() : literal->isZero())) {
        auto rule = narrowGuards[l->getType()->isIntegerTy(16)];
        rex(rule.ext, reg);
        byte(rule.opcode);
        mod(rule.ext, reg);
        if (rule.bytes == 1)
          byte(rule.imm);
        else
          word(rule.imm);
        ++narrowTests;
        int cc = rule.cc[p - 6];
        if (targetLabel >= 0)
          return jump(targetLabel, cc);
        return predicateResult(cc, result);
      }
    }
    // Compare i32 in its own width, including signed predicates. The low
    // word of a little-endian spill is the same operand as a register.
    bool narrow = x && l->getType()->isIntegerTy(8) &&
                  isa_and_nonnull<ConstantInt>(b) && !lm && !rm;
    bool word32 = x && l->getType()->isIntegerTy(32);
    bool signedRead = p >= 6 && !word32 && !narrow;
    int disp = -1;
    bool lhs = false;
    if (x && !signedRead && !lm && !rm && b && !isa<Constant>(b)) {
      auto spilled = [&](V value) {
        auto it = slot.find(value);
        return it != slot.end() && it->second >= 0 && it->second < vectorBase
                   ? it->second
                   : -1;
      };
      disp = spilled(b);
      if (disp < 0) {
        disp = spilled(l);
        lhs = disp >= 0;
      }
    }
    int u = lm || rm || lhs ? 0 : read(l, args[0], signedRead);
    auto *lit = dyn_cast_or_null<ConstantInt>(b);
    int64_t n = lit ? (p >= 6 || word32 ? lit->getSExtValue()
                                        : lit->getZExtValue())
                    : 0;
    bool immediate = (x && isa_and_nonnull<ConstantPointerNull>(b)) ||
                     (lit && ((x && isInt<32>(n)) || (a && n >= 0 && n < 4096) ||
                              (r && n == 0)));
    int v = b && !immediate && !lm && !rm && (disp < 0 || lhs)
                ? read(b, args[1], signedRead)
                : 0;
    int cc;
    if (p < 6) {
      // Complement the generated false edge for LLVM's true successor.
      static constexpr unsigned index[] = {0, 1, 4, 5, 2, 3};
      int swap;
      cc = fm_false_edge(machine(), index[p], &swap) ^ 1;
      if (swap) {
        std::swap(u, v);
        if (disp >= 0)
          lhs = !lhs;
      }
    } else {
      static constexpr int signedCC[][4] = {
          {15, 13, 12, 14}, {12, 10, 11, 13}, {4, 5, 4, 5}};
      cc = signedCC[machine()][p - 6];
      if (r && (p == 6 || p == 9))
        std::swap(u, v);
    }
    if (x || a) {
      if (lm || rm) {
        auto *load = lm ? left : right;
        int reg = read(lm ? b : l, args[1]);
        memory(false, width(load->getType()), reg, load->getPointerOperand(),
               (lm ? 0x38 : 0x3a) + (width(load->getType()) != 8));
      } else if (disp >= 0) {
        int reg = lhs ? v : u;
        rex(reg, sp, !word32);
        byte(lhs ? 0x39 : 0x3b);
        mem(reg, sp, disp);
        ++spillOps;
      } else if (narrow) {
        rex(0, u, false, (u & 7) >= 4);
        byte(0x80);
        mod(7, u);
        byte(n);
      } else if (x && immediate && !n) {
        // TEST clears CF and OF just as CMP against zero does.
        rex(u, u, !word32);
        byte(0x85);
        mod(u, u);
      } else if (x && immediate) {
        rex(0, u, !word32);
        byte(isInt<8>(n) ? 0x83 : 0x81);
        mod(7, u);
        if (isInt<8>(n))
          byte(n);
        else
          word(n);
      } else if (a && immediate)
        word(0xf100001f | (u << 5) | (n << 10));
      else if (x) {
        rex(b ? v : u, u, !word32);
        byte(b ? 0x39 : 0x85);
        mod(b ? v : u, u);
      } else
        word(0xeb00001f | (u << 5) | ((b ? v : 31) << 16));

      if (targetLabel >= 0)
        jump(targetLabel, cc);
      else if (x)
        predicateResult(cc, result);
      else
        word(0x9a9f07e0 | ((cc ^ 1) << 12));
    } else {

      if (targetLabel >= 0) {
        word(0x463 | ((cc ^ 1) << 12) | (u << 15) | (v << 20));
        jump(targetLabel);
      } else if (p < 2) {
        alu(5, ret, u, v);
        word((p ? 0x3033 | (ret << 20) : 0x103013 | (ret << 15)) | (ret << 7));
      } else {
        word(0x33 | ((p >= 6 ? 2 : 3) << 12) | (ret << 7) | (u << 15) |
             (v << 20));
        if (cc & 1)
          word(0x104013 | (ret << 15) | (ret << 7));
      }
    }
  }
  unsigned regions = 0, regionSteps = 0, regionCopies = 0;
  const ICmpInst *regionBranch = nullptr;
  unsigned regionCC = 0;

  bool useOutputs = true;
  unsigned outputBundles = 0, outputTests = 0, outputBranches = 0;

  // Consume a prefix of adjacent comparisons without moving any IR use
  // across a definition. SETcc, MOVZX and home stores preserve EFLAGS.
  ICmpInst *emitOutputs(BinaryOperator &z) {
    auto *first = dyn_cast_or_null<ICmpInst>(z.getNextNode());
    int op = regionOp(z.getOpcode());
    bool wide = z.getType()->isIntegerTy(64);
    if (!first || op < 0 || (!wide && !z.getType()->isIntegerTy(32)) ||
        z.use_empty() || aliases.contains(&z) || paired.contains(&z) || fold(&z))
      return nullptr;
    // Leave single dependent i64 comparisons to the path transducer.
    if (wide && first->getOperand(0) == &z &&
        !isa_and_nonnull<ICmpInst>(first->getNextNode()))
      return nullptr;
    V a = z.getOperand(0), b = z.getOperand(1);
    int left = dest(a, -1), right = dest(b, -1), out = dest(&z, -1);
    if (left < 0 || right < 0 || out < 0 || out == ret || left == right ||
        isa<LoadInst>(a) || isa<LoadInst>(b))
      return nullptr;
    bool flip = out == right;
    if (flip)
      std::swap(left, right);
    auto &form = outputForms.forms[wide][op][flip];
    if (!form.opcode || (out != left && !form.copy))
      return nullptr;
    auto node = [&](V v) {
      if (auto *k = dyn_cast<ConstantInt>(v))
        return k->isZero() ? 0 : -1;
      return v == a ? 1 : v == b ? 2 : v == &z ? 3 : -1;
    };
    ICmpInst *last = nullptr;
    for (auto *c = first; c; c = dyn_cast_or_null<ICmpInst>(c->getNextNode())) {
      int i = node(c->getOperand(0)), j = node(c->getOperand(1));
      if (i < 0 || j < 0 || aliases.contains(c) || paired.contains(c))
        break;
      unsigned code = form.cc[i][j][c->getPredicate() - CmpInst::ICMP_EQ];
      bool branch = fold(c);
      if (!code || (branch && (c->getNextNode() != z.getParent()->getTerminator() ||
                               StringRef(c->getNextNode()->getOpcodeName()) != "br" ||
                               reloads.contains(z.getParent()))))
        break;
      if (!last) {
        mov(out, left);
        rex(right, out, wide, true);
        byte(form.opcode);
        mod(right, out);
        ++outputBundles;
        ++ops;
      }
      last = c;
      ++outputTests;
      ++ops;
      if (branch) {
        regionBranch = c;
        regionCC = code - 1;
        ++outputBranches;
        break;
      }
      int reg = dest(c, ret);
      predicateResult(code - 1, reg);
      home(c, reg, true);
    }
    return last;
  }

  // Allocation is complete. Keep z in its original home. Every skipped
  // intermediate has exactly one use, the next node of the path.
  ICmpInst *emitRegion(BinaryOperator &z) {
    if (!z.getType()->isIntegerTy(64) || z.hasOneUse())
      return nullptr;
    int first = regionOp(z.getOpcode());
    if (first < 0 || !regionTables.forms[first].opcode)
      return nullptr;
    V a = z.getOperand(0), b = z.getOperand(1);
    if (a == b || isa<Constant, LoadInst>(a) || isa<Constant, LoadInst>(b))
      return nullptr;
    Instruction *last = &z;
    unsigned state = 0, steps = 0;
    while (auto *op = dyn_cast_or_null<BinaryOperator>(last->getNextNode())) {
      int j = regionOp(op->getOpcode());
      if (j < 0 || steps == 4 || !op->hasOneUse() || op->getOperand(0) != last)
        return nullptr;
      V arg = op->getOperand(1);
      if (arg != a && arg != b)
        return nullptr;
      unsigned next = regionTables.next[first][state][j][arg == b];
      if (!next)
        return nullptr;
      state = next - 1;
      last = op;
      ++steps;
    }
    auto *cmp = dyn_cast_or_null<ICmpInst>(last->getNextNode());
    if (!cmp || cmp->getOperand(0) != last)
      return nullptr;
    V rhs = cmp->getOperand(1);
    unsigned bound = rhs == a ? 1 : rhs == b ? 2 : rhs == &z ? 3 : 0;
    if (!bound && (!isa<ConstantInt>(rhs) || !cast<ConstantInt>(rhs)->isZero()))
      return nullptr;
    unsigned cc = regionTables.cc[first][state][bound][cmp->getPredicate() - CmpInst::ICMP_EQ];
    if (!cc || aliases.contains(&z) || fold(&z) || aliases.contains(cmp))
      return nullptr;
    bool branch = fold(cmp);
    if (branch && (cmp->getNextNode() != z.getParent()->getTerminator() ||
                   StringRef(cmp->getNextNode()->getOpcodeName()) != "br" ||
                   reloads.contains(z.getParent())))
      return nullptr;
    int left = dest(a, -1), right = dest(b, -1), out = dest(&z, -1);
    if (left < 0 || right < 0 || out < 0)
      return nullptr;
    auto form = regionTables.forms[first];
    if (out == right && form.swap)
      std::swap(left, right);
    if (out == right || (out != left && !form.copy))
      return nullptr;
    regionCopies += out != left;
    mov(out, left);
    rex(right, out);
    byte(form.opcode);
    mod(right, out);
    if (branch) {
      regionBranch = cmp;
      regionCC = cc - 1;
    } else {
      int reg = dest(cmp, ret);
      predicateResult(cc - 1, reg);
      home(cmp, reg, true);
    }
    ++regions;
    regionSteps += steps;
    ops += steps + 2;
    return cmp;
  }

  void condition(V value, unsigned id, bool invert = false) {
    if (auto *s = dyn_cast<SelectInst>(value)) {
      if (auto *plan = decision(s)) {
        ++decisions;
        bool take = plan->result != invert;
        unsigned skip = take ? id : fresh();
        condition(s->getCondition(), skip, !plan->early);
        condition(s->getOperand(plan->early ? 2 : 1), id, invert != plan->flip);
        if (!take)
          bind(skip);
        return;
      }
    }
    if (auto *c = dyn_cast<ICmpInst>(value); c && fold(c)) {
      ++fused;
      if (auto *l = x ? maskRead(c->getPrevNode()) : nullptr) {
        auto *m = cast<ConstantInt>(c->getPrevNode()->getOperand(1));
        unsigned bytes = m->getBitWidth() / 8;
        auto rule = memoryMasks[std::countr_zero(bytes)];
        auto [mode, base, index] = addressMode(l->getPointerOperand());
        if (bytes == 2)
          byte(0x66);
        rex(rule.extension, base, bytes == 8, false, std::max(0, index));
        byte(rule.opcode);
        mem(rule.extension, base, mode.disp, index, mode.scale);
        for (unsigned j = 0; j < std::min(bytes, 4u); ++j)
          byte(m->getZExtValue() >> (8 * j));
        ++maskBranches;
        return jump(id, rule.cc[(c->getPredicate() == CmpInst::ICMP_NE) != invert]);
      }
      if (flagTests.contains(c))
        return jump(
            id, ((c->getPredicate() == CmpInst::ICMP_EQ) != invert) ? 4 : 5);
      compare(invert ? c->getInversePredicate() : c->getPredicate(),
              c->getOperand(0), c->getOperand(1), id);
    } else
      compare(invert ? CmpInst::ICMP_EQ : CmpInst::ICMP_NE, value, nullptr, id);
  }
  void edge(BasicBlock *from, BasicBlock *to, bool fall = false) {
    streamEdge(from, to, false, true);
    // Parallel copy. A destination is safe as soon as no pending copy
    // reads its old value. Break cycles with the reserved temporary.
    struct Copy {
      V dst, src;
      int location;
    };
    SmallVector<Copy, 8> pending;
    SmallDenseMap<int, unsigned, 8> readers;
    for (auto &p : to->phis()) {
      V src = p.getIncomingValueForBlock(from);
      auto it = slot.find(src);
      if (it != slot.end()) {
        if (it->second == location(&p))
          continue;
        ++readers[it->second];
      }
      pending.push_back({&p, src, location(&p)});
    }
    while (!pending.empty()) {
      auto it =
          std::find_if(pending.begin(), pending.end(), [&](const Copy &c) {
            return !readers.lookup(c.location);
          });
      if (it == pending.end()) {
        // Remaining moves are disjoint cycles, each with one reader.
        auto &c = pending.back();
        if (x && edgeExchange && c.location < 0 && location(c.src) < 0) {
          auto other = std::find_if(pending.begin(), pending.end() - 1,
                                    [&](const Copy &d) {
            return d.location == location(c.src) && location(d.src) == c.location;
          });
          if (other != pending.end() - 1) {
            int dst = saved[-1 - c.location], src = saved[-1 - other->location];
            require(dst && src, "reserved accumulator on edge");
            rex(src, dst);
            byte(edgeExchange);
            mod(src, dst);
            ++exchanges;
            --readers[c.location];
            --readers[other->location];
            pending.pop_back();
            *other = pending.back();
            pending.pop_back();
            continue;
          }
        }
        home(c.src, x ? args[0] : tmp);
        --readers[location(c.src)];
        c.src = nullptr;
        continue;
      }
      if (!it->src)
        home(it->dst, x ? args[0] : tmp, true);
      else {
        int d = dest(it->dst, -1);
        if (d >= 0)
          get(it->src, d);
        else
          home(it->dst, read(it->src, ret), true);
        if (slot.contains(it->src))
          --readers[location(it->src)];
      }
      *it = pending.back();
      pending.pop_back();
    }
    streamEdge(from, to, true, true);
    // Fill after the preheader's parallel copy. All header phis write
    // registers, so they cannot overwrite this stack home.
    if (auto it = fill.find(from); it != fill.end())
      stack(ret, it->second);
    if (!repairs.empty())
      if (auto it = repairs.find({from, to}); it != repairs.end())
        for (auto r : it->second) {
          if (r.src < 0)
            stack(saved[r.dst], r.offset);
          else
            mov(saved[r.dst], saved[r.src]);
        }
    if (!fall)
      jump(label.at(to));
  }
  // These declarations have no machine instruction or register effects.
  // Keep them in the IR for lifetime and alias analysis.
  static bool noEmission(const CallInst &c) {
    switch (c.getIntrinsicID()) {
    case Intrinsic::vaend:
    case Intrinsic::lifetime_start:
    case Intrinsic::lifetime_end:
    case Intrinsic::assume:
    case Intrinsic::experimental_noalias_scope_decl:
    case Intrinsic::prefetch:
      return true;
    default:
      return false;
    }
  }
  // A short, nonvolatile memcpy has disjoint or identical ranges.
  // Cover the exact region with scalar accesses. Descending widths also
  // ensure every displacement fits the scaled AArch64 memory form.
  bool shortCopy(CallInst &c) const {
    if (c.getIntrinsicID() != Intrinsic::memcpy || c.hasOperandBundles())
      return false;
    auto *n = dyn_cast<ConstantInt>(c.getArgOperand(2));
    auto *vol = dyn_cast<ConstantInt>(c.getArgOperand(3));
    return n && n->getValue().ule(32) && vol && vol->isZero();
  }
  void copyBytes(CallInst &c) {
    ++copies;
    unsigned n = cast<ConstantInt>(c.getArgOperand(2))->getZExtValue();
    if (!n)
      return;
    int dst = read(c.getArgOperand(0), args[0]);
    int src = read(c.getArgOperand(1), args[1]);
    int value = x ? ret : tmp;
    for (unsigned off = 0; off < n;) {
      unsigned size = std::min(8u, std::bit_floor(n - off));
      access(false, 8 * size, value, src, off);
      access(true, 8 * size, value, dst, off);
      off += size;
    }
  }
#include "llvm_bitstream_match.h"
#include "llvm_count_forms.h"
  bool loopUpdates = false;
  unsigned memoryUpdates = 0;
  DenseMap<const StoreInst *, UnaryForm> updates;
  SmallPtrSet<V, 16> updateInputs, updateAddresses;

  // The load, operation and store become one memory instruction.
  // No other consumer may need the old value or the arithmetic result.
  void planUpdates(Function &f) {
    updates.clear();
    updateInputs.clear();
    updateAddresses.clear();
    if (loops.info.empty())
      return;
    for (auto &bb : f) {
      if (!loopFor(&bb))
        continue;
      for (auto &i : bb) {
        auto *st = dyn_cast<StoreInst>(&i);
        if (!st || !st->isSimple() || st->getPointerAddressSpace())
          continue;
        auto *op = dyn_cast_or_null<BinaryOperator>(st->getPrevNode());
        if (!op || !op->hasOneUse() || st->getValueOperand() != op ||
            (!op->getType()->isIntegerTy(32) && !op->getType()->isIntegerTy(64)))
          continue;
        auto *ld = dyn_cast_or_null<LoadInst>(op->getPrevNode());
        auto *ptr = st->getPointerOperand();
        if (!ld || !ld->isSimple() || !ld->hasOneUse() || ld->getPointerOperand() != ptr)
          continue;
        unsigned side = op->getOperand(0) == ld ? 1 : 0;
        auto *k = dyn_cast<ConstantInt>(op->getOperand(side));
        if (!k || op->getOperand(1 - side) != ld)
          continue;
        auto form = unaryForm(op->getOpcode(), side, k->getSExtValue());
        if (!form.memory)
          continue;
        updates[st] = form;
        updateInputs.insert(ld);
        updateInputs.insert(op);
        // Both uses now resolve to the same store in the liveness walk.
        if (ptr->hasNUses(2))
          updateAddresses.insert(ptr);
      }
    }
  }

  bool emitUpdate(StoreInst *st) {
    auto it = updates.find(st);
    if (it == updates.end())
      return false;
    auto [mode, base, index] = addressMode(st->getPointerOperand());
    auto form = it->second;
    bool wide = st->getValueOperand()->getType()->isIntegerTy(64);
    rex(form.ext, base, wide, false, std::max(index, 0));
    byte(form.opcode);
    mem(form.ext, base, mode.disp, index, mode.scale);
    ++memoryUpdates;
    return true;
  }

  unsigned countFeatures = 0, countSelected = 0;
  void enableCounts(Function &f) {
    countFeatures = 0;
    auto attr = f.getFnAttribute("target-features");
    if (!attr.isValid())
      return;
    SmallVector<StringRef, 16> features;
    attr.getValueAsString().split(features, ',');
    for (unsigned i = 0; i < std::size(countForms); ++i)
      if (llvm::is_contained(features, countForms[i].enable) &&
          !llvm::is_contained(features, countForms[i].disable))
        countFeatures |= 1u << i;
  }
  const CountForm *countForm(CallInst &c) const {
    if (!countFeatures || c.hasOperandBundles() || c.isMustTailCall() ||
        c.getCallingConv() != CallingConv::C)
      return nullptr;
    auto id = c.getIntrinsicID();
    if (id != Intrinsic::cttz && id != Intrinsic::ctlz && id != Intrinsic::ctpop)
      return nullptr;
    for (unsigned i = 0; i < std::size(countForms); ++i) {
      const auto &form = countForms[i];
      if ((countFeatures & (1u << i)) && id == form.intrinsic &&
          c.getType()->isIntegerTy(form.width))
        return &form;
    }
    return nullptr;
  }
  unsigned countViews = 0;
  bool countView(Instruction &i) {
    if (!x || bitMode != 4 || !isa<TruncInst>(i) || !i.getType()->isIntegerTy(32))
      return false;
    auto *c = dyn_cast<CallInst>(i.getOperand(0));
    if (!c || !c->getType()->isIntegerTy(64))
      return false;
    // A total count is at most 64. The fallback scans can leave an
    // arbitrary destination on a zero (poison) input. Share those
    // only into a word consumer which discards the upper half itself.
    if (!countForm(*c)) {
      auto id = c->getIntrinsicID();
      if ((id != Intrinsic::cttz && id != Intrinsic::ctlz) ||
          !registerIntrinsic(*c) || !i.hasOneUse())
        return false;
      auto *op = dyn_cast<BinaryOperator>(*i.user_begin());
      if (!op || op->getOperand(0) != &i)
        return false;
      auto *k = dyn_cast<ConstantInt>(op->getOperand(1));
      bool wordSum = op->getOpcode() == Instruction::Add && !isa<Constant>(op->getOperand(1));
      bool wordShift = op->getOpcode() == Instruction::LShr && k &&
                       !k->isZero() && k->getZExtValue() < 32;
      if (!wordSum && !wordShift)
        return false;
    }
    ++countViews;
    return true;
  }
  bool registerIntrinsic(CallInst &c) const {
    if (countForm(c))
      return true;
    if (bitMode && bitCalls.contains(&c))
      return true;
    if (r)
      return false;
    switch (c.getIntrinsicID()) {
    case Intrinsic::umin:
    case Intrinsic::umax:
    case Intrinsic::smin:
    case Intrinsic::smax:
      return true;
    case Intrinsic::ctlz:
      return x && useScan && !c.hasOperandBundles() &&
             (c.getType()->isIntegerTy(32) || c.getType()->isIntegerTy(64)) &&
             isa<ConstantInt>(c.getArgOperand(1)) &&
             cast<ConstantInt>(c.getArgOperand(1))->isOne();
    case Intrinsic::cttz:
      return c.getType()->isIntegerTy(64) &&
             cast<ConstantInt>(c.getArgOperand(1))->isOne();
    default:
      return false;
    }
  }
  void emitIntrinsic(CallInst &c, int d) {
    unsigned id = c.getIntrinsicID();
    if (bitMode)
      if (auto it = bitCalls.find(&c); it != bitCalls.end())
        return emitBits(c, it->second, d);
    bool sign = id == Intrinsic::smin || id == Intrinsic::smax;
    int l = read(c.getArgOperand(0), args[0], sign);
    if (auto *form = countForm(c)) {
      ++countSelected;
      if (form->prefix)
        byte(form->prefix);
      rex(d, l, form->width == 64);
      byte(15);
      byte(form->opcode);
      mod(d, l);
      return;
    }
    if (id == Intrinsic::ctlz) {
      ++scanCount;
      bool wide = c.getType()->isIntegerTy(64);
      if (!wide) {
        physical(d, l, 3); // clear the high half before the 64-bit scan
        l = d;
      }
      rex(d, l);
      byte(15);
      byte(0xbd);
      mod(d, l);
      rex(6, d);
      byte(0x83);
      mod(6, d);
      byte(scanXor[wide]);
      return;
    }
    if (id == Intrinsic::cttz) {
      // is_zero_poison permits the nonzero path of the CTZ cover.
      if (x) {
        rex(d, l);
        byte(15);
        byte(0xbc);
        mod(d, l);
      } else {
        word(0xdac00000 | (l << 5) | d);
        word(0xdac01000 | (d << 5) | d);
      }
      return;
    }
    int b = read(c.getArgOperand(1), args[1], sign);
    bool min = id == Intrinsic::umin || id == Intrinsic::smin;
    int swap;
    int cc = sign ? (min ? (x ? 13 : 10) : (x ? 12 : 11))
                  : fm_false_edge(machine(), min ? 2 : 5, &swap);
    if (x) {
      mov(d, l);
      rex(b, l);
      byte(0x39);
      mod(b, l);
      rex(d, b);
      byte(15);
      byte(0x40 | cc);
      mod(d, b);
    } else {
      word(0xeb00001f | (l << 5) | (b << 16));
      word(0x9a800000 | (l << 16) | (cc << 12) | (b << 5) | d);
    }
  }
#include "llvm_abi.h"
#include "llvm_fp.h"
#include "llvm_vector.h"
#include "llvm_packed.h"
  void call(CallInst &c) {
    auto *f = c.getCalledFunction();
    string name = f ? symbol(f) : "";
    require(c.getCallingConv() == CallingConv::C ||
                (f && f->hasLocalLinkage() &&
                 c.getCallingConv() == CallingConv::Fast),
            "unsupported calling convention");
    if (c.isInlineAsm())
      return assembly(c);
    if (f && f->isIntrinsic()) {
      auto is = [&](string stem) {
        return name.starts_with("llvm." + stem + ".");
      };
      if (noEmission(c))
        return;
      if (c.getIntrinsicID() == Intrinsic::vastart)
        return vaStart(c);
      if (is("memcpy") || is("memset") || is("memmove")) {
        require(cast<ConstantInt>(c.getArgOperand(3))->isZero(),
                "volatile intrinsic");
        name = is("memcpy") ? "memcpy" : is("memmove") ? "memmove" : "memset";
      } else {
        require(c.arg_size() > 0, "unsupported intrinsic " + name);
        V l = c.getArgOperand(0);
        auto w = width(l->getType());
        bool sign = is("smin") || is("smax");
        get(l, args[0], sign);
        if (auto *key = unaryCover(c.getIntrinsicID(), w)) {
          recipe(key);
          return;
        }
        require(is("umin") || is("umax") || sign || is("usub.sat"),
                "unsupported intrinsic " + name);
        get(c.getArgOperand(1), args[1], sign);
        if (is("usub.sat")) {
          recipe("rv64.maxu.reg.reg.reg");
          mov(args[0], ret);
          get(c.getArgOperand(1), args[1]);
          recipe(covers.at("sub"));
        } else
          recipe(string("rv64.") + (is("smin") || is("umin") ? "min" : "max") +
                 (sign ? "" : "u") + ".reg.reg.reg");
        return;
      }
    }

    require(!c.isMustTailCall() && !c.hasOperandBundles(),
            "unsupported call contract");
    outgoing(c, true);
    if (f)
      direct(name);
    else {
      get(c.getCalledOperand(), tmp);
      indirect();
    }
    if (fp(c.getType()))
      transferFP(0, ret, false, c.getType()->isDoubleTy());
  }
  // For ordinary coherent memory, each target emits one native access
  // at these widths. Keep ordered instructions non-simple in LLVM so
  // folds, load forwarding, hoisting and scan widening still exclude them.
  template <class Access>
  static bool scalarAccess(const Access &op, Type *type) {
    if (op.isSimple())
      return true;
    if (!op.isAtomic() && !op.getPointerAddressSpace() && fp(type))
      return op.getAlign().value() >= width(type) / 8;
    if (op.getPointerAddressSpace() ||
        !(type->isIntegerTy() || type->isPointerTy()) ||
        (op.isAtomic() && (op.getOrdering() != AtomicOrdering::Monotonic ||
                           op.getSyncScopeID() != SyncScope::System)))
      return false;
    unsigned bits = width(type);
    return (bits == 8 || bits == 16 || bits == 32 || bits == 64) &&
           op.getAlign().value() >= bits / 8;
  }

  // A PC-relative table stays local to the function. Route cases through
  // the same phi and loop-edge copies as conditional branches.
  bool denseSwitch(SwitchInst &s) {
    if (s.getNumCases() < 8 ||
        s.getCondition()->getType()->getIntegerBitWidth() > 64)
      return false;
    uint64_t lo = UINT64_MAX, hi = 0;
    for (auto c : s.cases()) {
      auto n = c.getCaseValue()->getZExtValue();
      lo = std::min(lo, n);
      hi = std::max(hi, n);
    }
    if (hi - lo >= 4096 || hi - lo >= 2ULL * s.getNumCases())
      return false;
    auto target = [&](BasicBlock *to) {
      if (!copiesNeeded(s.getParent(), to) && !fill.contains(s.getParent()))
        return label.at(to);
      unsigned id = fresh();
      stubs.push_back({s.getParent(), to, id});
      return id;
    };
    unsigned other = target(s.getDefaultDest());
    std::vector<unsigned> ids(hi - lo + 1, other);
    for (auto c : s.cases())
      ids[c.getCaseValue()->getZExtValue() - lo] = target(c.getCaseSuccessor());
    // A zero-based x86 table can index directly with the original
    // register. Rebasing needs a scratch because it changes the value.
    int index = args[0];
    if (x && !lo)
      index = read(s.getCondition(), index);
    else
      get(s.getCondition(), index);
    if (lo) {
      imm(args[1], lo);
      require(alu(1, args[0], args[0], args[1]), "switch subtraction");
    }
    dispatch(ids, other, index);
    return true;
  }
  void instruction(Instruction &i) {
    ++ops;
    if (isa<CallBase>(i))
      fpLanes[0] = fpLanes[1] = nullptr;
    auto v = [&](int k) { return i.getOperand(k); };
    if (auto *e = dyn_cast<ExtractValueInst>(&i)) {
      if (auto *c = dyn_cast<CallInst>(v(0)); c && c->isInlineAsm())
        home(c, ret);
      else
        lane(v(0), e->getIndices()[0], ret);
      return home(&i, ret, true);
    }
    if (auto *ins = dyn_cast<InsertValueInst>(&i)) {
      unsigned j = ins->getIndices()[0];
      if (j)
        get(v(1), ret);
      else
        lane(v(0), 1, ret);
      stack(ret, highLane.lookup(&i), true);
      if (j)
        lane(v(0), 0, ret);
      else
        get(v(1), ret);
      return home(&i, ret, true);
    }
    if (i.getType()->isAggregateType()) {
      auto &c = cast<CallInst>(i);
      call(c);
      if (!c.isInlineAsm())
        stack(x ? 2 : ret + 1, highLane.lookup(&i), true);
      return home(&i, ret, true);
    }
    unsigned w = i.getType()->isVoidTy() ? 0 : width(i.getType());
    auto *bb = i.getParent();
    if (isa<PHINode>(i) || paired.contains(&i) || aliases.contains(&i) ||
        fold(&i) || (isa<GetElementPtrInst>(i) && streams.contains(&i)))
      return;
    int out = ret;
    if (r && useMixed && isa<BinaryOperator, TruncInst>(i)) {
      auto rule = mixedProducer(i, mixedSign(&i));
      if (rule.bits) {
        out = dest(&i, ret);
        emitMix(rule, out, v(0), isa<TruncInst>(i) ? nullptr : v(1));
        ++mixedALU;
        return home(&i, out, true);
      }
    }
    if (fpOperation(i)) {
      broadcast = nullptr;
      if (scalarFP(i))
        return;
    } else if (isa<BinaryOperator>(i)) {
      StringRef op = i.getOpcodeName();
      bool signedDiv = op == "sdiv" || op == "srem";
      if (x && signedDiv) {
        if (auto *plan = signedPlan(i))
          return signedProgram(i, *plan);
        return signedDivide(i);
      }
      const auto &cover = binary[i.getOpcode()];
      unsigned k = cover.primitive;
      require(signedDiv || cover.key, "missing binary cover");
      bool forms = !jointOps.empty() && (jointOps.lookup(&i) & Forms);
      if (forms) {
        if (auto *c = dyn_cast<ConstantInt>(v(1))) {
          int scale = selfIndex(i.getOpcode(), c->getZExtValue());
          if (scale >= 0) {
            out = dest(&i, ret);
            int base = read(v(0), args[0]);
            rex(out, base, w == 64, false, base);
            byte(0x8d);
            mem(out, base, 0, base, scale);
            ++jointForms;
            return home(&i, out, true);
          }
        }
      }
      if (k < 6) {
        out = dest(&i, ret);
        if (bitMode == 4 && emitUnaryCount(i, out, w))
          return home(&i, out, true);
        if (memoryOperand(i, w, out))
          return home(&i, out, true);
        // Load a missing left input straight into the destructive
        // destination unless that would overwrite a live right input.
        bool direct = chainMode() && k != leaOp && dest(v(1), -1) != out;
        int l = read(v(0), direct ? out : args[0]);
        auto *literal = dyn_cast<ConstantInt>(v(1));
        uint64_t n = literal ? literal->getZExtValue() : 0;
        if (literal && x && w == 32)
          n = literal->getSExtValue();
        // LEA writes a fresh result without first copying the input.
        // A 32-bit destination keeps exactly the low word of the sum.
        bool native = x && (w == 32 || w == 64);
        if (native && literal && useMachinePlans &&
            literalPlan(i.getOpcode(), w, literal->getZExtValue(), out, l)) {
          ++patterns;
          return home(&i, out, true);
        }
        if (forms && k == leaOp && out != l && !literal &&
            dest(v(1), -1) == out && localTies(i.getOpcode()) == 3) {
          require(alu(k, out, out, l, false, 0, w == 32), "missing tied sum");
          ++jointForms;
        } else if (native && literal && k == imulOp && isInt<32>(int64_t(n))) {
          immediateProduct(out, l, n, w == 64);
        } else if (native && k == leaOp && !literal && out != l) {
          int index = read(v(1), args[1]);
          rex(out, l, w == 64, false, index);
          byte(0x8d);
          mem(out, l, 0, index);
        } else if (native && literal && (k == leaOp || k == negLeaOp) &&
                   isInt<32>(int64_t(k == negLeaOp ? -n : n))) {
          rex(out, l, w == 64);
          byte(0x8d);
          mem(out, l, int32_t(k == negLeaOp ? -n : n));
        } else if (native && literal && k >= 3 && isInt<8>(int64_t(n))) {
          // Project the generated form to the low word for i32.
          auto [opcode, ext] = logic8[k - 3];
          mov(out, l);
          rex(ext, out, w == 64);
          byte(opcode);
          mod(ext, out);
          byte(n);
          ++logicBytes;
        } else if (native && literal && k >= 3 && isInt<32>(int64_t(n)) &&
                   logic32[k - 3][0]) {
          auto [opcode, ext] = logic32[k - 3];
          mov(out, l);
          rex(ext, out, w == 64);
          byte(opcode);
          mod(ext, out);
          word(n);
          ++wideLogic;
        } else if (!literal || !alu(k, out, l, 0, true, n, w == 32)) {
          int rhs = read(v(1), args[1]);
          if (x && out == rhs && (localTies(i.getOpcode()) & 2))
            std::swap(l, rhs);
          if (a && useEmission && w == 32 && wordResult[k]) {
            word(wordResult[k] | unsigned(rhs) << 16 | unsigned(l) << 5 | out);
            ++wordResults;
            ++patterns;
            return home(&i, out, true);
          }
          alu(k, out, l, rhs, false, 0, w == 32);
        }
        ++patterns;
        if (w < 32 && llvm::is_contained(zeroPreserving, op)) {
          ++cleanResults;
          return home(&i, out, true);
        }
        if (x && w == 32)
          return home(&i, out, true);
      } else if ((op == "shl" || op == "ashr" || op == "lshr") &&
                 isa<ConstantInt>(v(1))) {
        out = dest(&i, ret);
        uint64_t count = cast<ConstantInt>(v(1))->getZExtValue();
        if (x && w == 32 && op == "ashr" && count && count < 32) {
          auto rule = wordShifts[count != 1];
          get(v(0), out);
          rex(rule.ext, out, false);
          byte(rule.opcode);
          mod(rule.ext, out);
          if (rule.literal)
            byte(count);
          ++wordShiftCount;
          return home(&i, out, true);
        }
        bool narrow = x && w == 32 && op != "ashr";
        int src = read(v(0), chainMode() ? out : args[0], op == "ashr");
        if (x && useLayout && w == 64 && count < 64 && src != out) {
          if (auto plan = layoutChoice(i.getOpcode(), count); plan.opcode) {
            auto *next = i.getNextNode();
            bool critical = llvm::any_of(i.users(), [&](User *u) {
              return u == next || (next && u == next->getNextNode()) ||
                     isa<PHINode>(u) || cast<Instruction>(u)->getParent() != bb;
            });
            reserveShift(plan, out, src, critical);
          }
        }
        shift(out, src, count & 63,
              op == "shl" ? 0 : op == "lshr" ? 1 : 2, narrow);
        if (narrow)
          return home(&i, out, true);
      } else if (i.isShift()) {
        out = dest(&i, ret);
        int l = read(v(0), chainMode() ? out : args[0], op == "ashr");
        int b = read(v(1), args[1]);
        if (x) {
          if (b == shiftCountReg)
            ++residentCounts;
          mov(shiftCountReg, b);
          mov(out, l);
          l = out;
          b = shiftCountReg;
        }
        unsigned char bytes[4];
        unsigned len = fm_shift_form(machine(), fp_dag_find(cover.key->c_str()), out,
                                     l, b, bytes);
        require(len, "missing register shift");
        code.append(reinterpret_cast<char *>(bytes), len);
        // Logical right shift cannot introduce high bits into an
        // already zero-extended scalar, including for a zero count.
        if (op == "lshr")
          return home(&i, out, true);
      } else if (op == "udiv" || op == "urem") {
        // LLVM excludes division by zero. Both inputs are zero extended.
        bool rem = op == "urem";
        if (auto *rule = reduction(i))
          return strength(i, *rule, rem);
        if (x) {
          get(v(0), ret);
          int b = read(v(1), args[1]);
          byte(0x31);
          byte(0xd2);
          rex(0, b, w > 32);
          byte(0xf7);
          mod(6, b);
          if (auto *other = remainder.lookup(&i)) {
            home(other, 2, true);
            ++pairs;
          }
          return home(&i, rem ? 2 : ret, true);
        }
        int l = read(v(0), args[0]), b = read(v(1), args[1]);
        out = dest(&i, ret);
        if (a) {
          word(0x9ac00800 | (b << 16) | (l << 5) | out);
          if (rem)
            word(0x9b008000 | (b << 16) | (l << 10) | (out << 5) | out);
        } else
          word((rem ? 0x02007033 : 0x02005033) | (b << 20) | (l << 15) |
               (out << 7));
        return home(&i, out, true);
      } else {
        get(v(0), args[0], signedDiv || op == "ashr");
        get(v(1), args[1], signedDiv);
        recipe(signedDiv ? op.str() : *cover.key);
      }
    } else if (auto *g = dyn_cast<GetElementPtrInst>(&i)) {
      if (rebuild.contains(g))
        return;
#if LLVM_VERSION_MAJOR >= 23
      SmallMapVector<Value *, APInt, 4> terms;
#else
      MapVector<Value *, APInt> terms;
#endif
      APInt off(64, 0);
      require(g->collectOffset(dl, 64, terms, off), "unsupported gep");
      simplify(terms, off);
      out = prefixDest(i);
      int base = read(g->getPointerOperand(), args[0]);
      if (terms.size() == 1 && off.isSignedIntN(32) &&
          !g->getPointerAddressSpace() && dl.getIndexSizeInBits(0) == 64) {
        auto &[idx, stride] = terms.front();
        unsigned plan = stride.ule(strideLimit) ? stridePlans[machine()][stride.getZExtValue()] : 0;
        if (!x && off != 0 && (plan || stride.isPowerOf2()) &&
            splitField(*g, int(off.getSExtValue())))
          off = 0;
        if (plan && (x || off == 0)) {
          strideAddress(out, base, indexReg(idx, args[1]), plan, int(off.getSExtValue()));
          return home(&i, out, true);
        }
      }
      if (x && terms.size() == 1 && off.isSignedIntN(32) &&
          terms.front().second.isPowerOf2() && terms.front().second.ule(8)) {
        int index = indexReg(terms.front().first, args[1]);
        rex(out, base, true, false, index);
        byte(0x8d);
        mem(out, base, off.getSExtValue(), index,
            terms.front().second.logBase2());
        return home(&i, out, true);
      }
      // Forward a single scaled term to the address adder. The general
      // GEP path already reserves tmp. Keep the base intact until the
      // final instruction, even when the result shares its register.
      if (x && terms.size() == 1 && off.isSignedIntN(32) &&
          terms.front().second.isSignedIntN(32) &&
          !terms.front().second.isPowerOf2()) {
        auto &[idx, scale] = terms.front();
        int src = indexReg(idx, args[1]);
        ++scaledProducts;
        immediateProduct(tmp, src, scale.getSExtValue(), true);
        if (out == base && !off)
          alu(leaOp, out, base, tmp);
        else {
          rex(out, base, true, false, tmp);
          byte(0x8d);
          mem(out, base, off.getSExtValue(), tmp);
        }
        return home(&i, out, true);
      }
      if (!x && terms.size() == 1 && off == 0 &&
          terms.front().second.isPowerOf2()) {
        int index = indexReg(terms.front().first, args[1]);
        unsigned n = terms.front().second.logBase2();
        if (a)
          word(0x8b000000 | (index << 16) | (n << 10) | (base << 5) | out);
        else {
          if (n) {
            shift(tmp, index, n, 0);
            index = tmp;
          }
          alu(0, out, base, index);
        }
        return home(&i, out, true);
      }
      if (off == 0)
        mov(out, base);
      else if (off.isSignedIntN(32))
        offset(out, base, off.getSExtValue());
      else {
        imm(tmp, off.getSExtValue());
        alu(0, out, base, tmp);
      }
      for (auto &[index, scale] : terms) {
        int s = indexReg(index, args[1]);
        if (scale != 1) {
          if (scale.isPowerOf2())
            shift(tmp, s, scale.logBase2(), 0);
          else {
            imm(addr, scale.getSExtValue());
            alu(2, tmp, s, addr);
          }
          s = tmp;
        }
        alu(0, out, out, s);
      }
    } else if (auto *ci = dyn_cast<ICmpInst>(&i)) {
      if (x)
        out = dest(&i, ret);
      compare(ci->getPredicate(), v(0), v(1), -1, out);
    } else if (isa<SelectInst>(i)) {
      if (x) {
        out = dest(&i, ret);
        int yes = dest(v(1), -1), cc = 5; // NE for an independent i1.
        if (auto *cmp = dyn_cast<ICmpInst>(v(0)); cmp && fold(cmp)) {
          selectCC = -1;
          compare(cmp->getPredicate(), cmp->getOperand(0), cmp->getOperand(1), -1, -1);
          require(selectCC >= 0, "missing select condition");
          cc = selectCC;
          // Register copies, spill loads and integer MOVs preserve flags.
          // imm(0) normally uses SUB, which would destroy the predicate.
          auto materialize = [&](V value, int d) {
            if (auto *c = dyn_cast<ConstantInt>(value); c && c->isZero()) {
              rex(0, d, false);
              byte(0xb8 + (d & 7));
              word(0);
            } else
              get(value, d);
          };
          if (yes < 0) {
            yes = args[1];
            materialize(v(1), yes);
          }
          materialize(v(2), out);
          ++flagSelects;
        } else {
          int pred = read(v(0), args[0]);
          yes = read(v(1), args[1]);
          get(v(2), out);
          rex(pred, pred, false);
          byte(0x85);
          mod(pred, pred);
        }
        rex(out, yes);
        byte(15);
        byte(0x40 | cc);
        mod(out, yes);
        return home(&i, out, true);
      }
      unsigned yes = fresh(), end = fresh();
      condition(v(0), yes);
      out = dest(&i, ret);
      get(v(2), out);
      jump(end);
      bind(yes);
      get(v(1), out);
      bind(end);
    } else if (isa<FreezeInst, BitCastInst, TruncInst, SExtInst, ZExtInst,
                   PtrToIntInst, IntToPtrInst>(i) ||
               StringRef(i.getOpcodeName()) == "ptrtoaddr") {
      out = prefixDest(i);
      if (out == ret && !early.empty())
        if (int home = early.lookup(&i))
          out = saved[-1 - home];
      if (x && isa<TruncInst>(i) && w == 32 && dest(v(0), -1) >= 0) {
        int src = dest(v(0), -1);
        physical(out, src, 3);
        return home(&i, out, true);
      }
      get(v(0), out, isa<SExtInst>(i));
    } else if (auto *l = dyn_cast<LoadInst>(&i)) {
      require(scalarAccess(*l, l->getType()), "unsupported ordered load");
      out = dest(&i, ret);
      if (x && signedLoad(l)) {
        // Keep the original read point even when the cast follows a
        // store or a branch. Only the extended representation is live.
        auto [mode, base, index] = addressMode(v(0));
        signedRead(w, out, base, mode.disp, index, mode.scale);
        ++signedLoads;
      } else if (r && useMixed && signedLoad(l)) {
        auto [mode, base, index] = addressMode(v(0));
        require(index < 0 && isInt<12>(mode.disp), "invalid signed read");
        word(mixedTable.load[mixIndex(l->getType())] | unsigned(out) << 7 |
             unsigned(base) << 15 | unsigned(mode.disp) << 20);
        ++mixedReads;
      } else
        memory(false, w, out, v(0), 0, a && useDemand && signedLoad(l));
    } else if (auto *s = dyn_cast<StoreInst>(&i)) {
      require(scalarAccess(*s, v(0)->getType()), "unsupported ordered store");
      if (loopUpdates && emitUpdate(s))
        return;
      V data = v(0);
      if (auto *t = dyn_cast<TruncInst>(data); t && directStore(t)) {
        data = t->getOperand(0);
        ++narrowStores;
      }
      memory(true, width(v(0)->getType()), read(data, args[1]), v(1));
    } else if (isa<AllocaInst>(i)) {
      if (x)
        out = dest(&i, ret);
      offset(out, sp, storage.at(&i));
    } else if (auto *c = dyn_cast<CallInst>(&i)) {
      if (auto it = packedCalls.find(c); it != packedCalls.end())
        return emitPacked(*c, it->second);
      if (auto n = maskCalls.lookup(c)) {
        out = dest(c, ret);
        emitMask(*c, n, out);
        return home(c, out, true);
      }
      if (!noEmission(*c))
        broadcast = nullptr;
      if (directChoice(*c))
        return emitChoice(*c);
      if (shortCopy(*c))
        return copyBytes(*c);
      if (registerIntrinsic(*c)) {
        out = dest(&i, ret);
        emitIntrinsic(*c, out);
        // The selected word forms clear the upper half for all counts.
        if (loopSpills && bitMode == 4 && w == 32 && bitCalls.contains(c))
          return home(&i, out, true);
      } else
        call(*c);
    }
#if LLVM_VERSION_MAJOR >= 23
    else if (auto *b = dyn_cast<UncondBrInst>(&i))
      edge(bb, b->getSuccessor(0), following == b->getSuccessor(0));
    else if (auto *b = dyn_cast<CondBrInst>(&i)) {
#else
    else if (auto *b = dyn_cast<BranchInst>(&i)) {
      if (b->isUnconditional())
        return edge(bb, b->getSuccessor(0), following == b->getSuccessor(0));
#endif
      auto *yes = b->getSuccessor(0), *no = b->getSuccessor(1);
      bool invert =
          yes == following ||
          (no != following && copiesNeeded(bb, yes) && !copiesNeeded(bb, no));
      if (invert)
        std::swap(yes, no);
      unsigned id = label.at(yes);
      if (copiesNeeded(bb, yes)) {
        id = fresh();
        stubs.push_back({bb, yes, id});
      }
      if (regionBranch && b->getCondition() == regionBranch) {
        jump(id, regionCC ^ invert);
        regionBranch = nullptr;
      } else
        condition(b->getCondition(), id, invert);
#ifdef FIAT_PLACEMENT_BENCH
      if (pairEnabled && id == label.at(yes))
        pairLatch(loopFor(bb), *bb, previousBlock);
#endif
      edge(bb, no, no == following);
    } else if (auto *s = dyn_cast<SwitchInst>(&i)) {
      if (denseSwitch(*s))
        return;
      for (auto c : s->cases()) {
        unsigned skip = fresh();
        compare(CmpInst::ICMP_NE, s->getCondition(), c.getCaseValue(), skip);
        edge(bb, c.getCaseSuccessor());
        bind(skip);
      }
      edge(bb, s->getDefaultDest());
    } else if (auto *e = dyn_cast<ReturnInst>(&i)) {
      V value = e->getReturnValue();
      if (returnBuffer >= 0)
        stack(ret, returnBuffer);
      else if (value && pairType(value->getType())) {
        lane(value, 0, ret);
        lane(value, 1, x ? 2 : ret + 1);
      } else if (value && fp(value->getType())) {
        if (value != fpLanes[0]) {
          get(value, ret);
          transferFP(0, ret, true, value->getType()->isDoubleTy());
        } else
          ++fpHits;
      } else if (value)
        get(value, ret,
            i.getFunction()->hasRetAttribute(Attribute::SExt) ||
                (r && value->getType()->isIntegerTy(32)));
      preserve(false);
      if (x)
        byte(0xc3);
      else
        word(a ? 0xd65f03c0 : 0x8067);
    } else if (isa<UnreachableInst>(i)) {
      if (x) {
        byte(15);
        byte(11);
      } else
        word(a ? 0xd4200000 : 0x100073);
    } else
      throw std::runtime_error(string("unsupported ") + i.getOpcodeName());
    if (w) {
      if (!isa<ICmpInst, SelectInst, ZExtInst, FreezeInst>(i) &&
          !(isa<LoadInst>(i) && w >= 8))
        finishWidth(i, out, w);
      home(&i, out, true);
    }
  }
#ifdef FIAT_PLACEMENT_BENCH
#include "../benchmarks/meaning/windows.h"
  // Apply the slots after resolving intra-function branches and tables.
  // External references remain symbolic until link time.
  void placeResolved() {
    std::map<size_t, Elf64_Sym *> functions;
    for (auto &[name, sym] : symbols)
      if (sym.st_shndx == Text)
        require(ELF64_ST_TYPE(sym.st_info) == STT_FUNC &&
                    functions.emplace(sym.st_value, &sym).second,
                "ambiguous text symbol");
    string placed;
    for (auto [start, sym] : functions) {
      size_t offset;
      require(std::scanf("%zu", &offset) == 1 && offset >= placed.size() &&
                  offset <= 0x7fffffff && offset % 16 == 0,
              "invalid function placement");
      placed.resize(offset, char(0xcc));
      placed.append(code, start, sym->st_size);
      sym->st_value = offset;
    }
    for (auto &rel : rels)
      if (rel.section == Text) {
        auto it = functions.upper_bound(rel.offset);
        require(it != functions.begin(), "missing relocation owner");
        auto [start, sym] = *--it;
        require(rel.offset - start < sym->st_size, "relocation in padding");
        rel.offset = sym->st_value + (rel.offset - start);
      }
    code.swap(placed);
  }

  const bool pairEnabled = std::getenv("FIAT_PAIR") != nullptr;
  BasicBlock *previousBlock = nullptr;

  // Duplicate only a contiguous trace ending at a conditional backedge.
  // Keep every early exit and all loads/stores in their original order.
  void pairLatch(Loop *loop, BasicBlock &bb, BasicBlock *previous) {
    if (!x || !loop || fixes.empty())
      return;
    auto *header = loop->getHeader();
    if ((header != &bb && header != previous) ||
        loop->getNumBlocks() != (header == &bb ? 1u : 2u))
      return;
    const size_t start = locations[label.at(header)], end = code.size();
    const Fix last = fixes.back();
    if (last.id != label.at(header) || last.pos + 4 != end ||
        start >= end || end - start > 32 || end - start < 6 ||
        (!sites.empty() && sites.back().pos >= start) ||
        (!entries.empty() && entries.back().pos >= start))
      return;
    unsigned op = uint8_t(code[last.pos - 1]);
    if ((op >> 4) != 8 || uint8_t(code[last.pos - 2]) != 15)
      return;
    for (auto *block : loop->blocks())
#if LLVM_VERSION_MAJOR >= 23
      if (!isa<CondBrInst, UncondBrInst>(block->getTerminator()) ||
#else
      if (!isa<BranchInst>(block->getTerminator()) ||
#endif
          llvm::any_of(*block, [](auto &i) { return isa<CallBase>(i); }))
        return;
    for (auto it = rels.rbegin(); it != rels.rend(); ++it)
      if (it->section == Text) {
        if (it->offset >= start)
          return;
        break;
      }
    size_t first = fixes.size() - 1;
    while (first && fixes[first - 1].pos > start) {
      const auto &edge = fixes[--first];
      // Only one conditional side exit to a label outside the trace.
      if (fixes.size() - first > 2 || uint8_t(code[edge.pos - 1]) == 0xe9 ||
          (locations[edge.id] >= start && locations[edge.id] < end))
        return;
    }
    const unsigned done = fresh();
    const size_t count = fixes.size();
    code.append(code, start, end - start);
    for (size_t i = first; i < count; ++i) {
      auto copy = fixes[i];
      copy.pos += end - start;
      fixes.push_back(copy);
    }
    fixes[count - 1].id = done;
    code[last.pos - 1] = char(0x80 + forwardExit[op & 15]);
    bind(done);
    if (std::getenv("FIAT_PAIR_LOG"))
      errs() << "paired " << start << " " << end - start << "\n";
  }
#endif
  void global(const GlobalValue &g, int align) {
    string s = symbol(&g);
    require(g.hasLocalLinkage() || g.hasExternalLinkage(),
            "unsupported linkage " + s);
    define(s, g.hasLocalLinkage(), isa<Function>(g), align);
  }
  void data(const Constant *c) {
    auto *t = c->getType();
    uint64_t size = dl.getTypeAllocSize(t);
    if (c->isNullValue() || isa<UndefValue>(c)) {
      init.append(size, 0);
      return;
    }
    if (auto *n = dyn_cast<ConstantFP>(c)) {
      require(fp(t), "wide FP initializer");
      uint64_t bits = n->getValueAPF().bitcastToAPInt().getZExtValue();
      init.append(reinterpret_cast<char *>(&bits), size);
      return;
    }
    if (auto *n = dyn_cast<ConstantInt>(c)) {
      require(t->getIntegerBitWidth() <= 64, "wide initializer");
      uint64_t bits = n->getZExtValue();
      require(size <= 8, "large scalar");
      init.append(reinterpret_cast<char *>(&bits), size);
      return;
    }
    if (auto *expr = dyn_cast<ConstantExpr>(c);
        expr && expr->getOpcode() == Instruction::IntToPtr &&
        isa<ConstantInt>(expr->getOperand(0))) {
      require(width(t) == 64, "unsupported pointer initializer");
      uint64_t bits = cast<ConstantInt>(expr->getOperand(0))
                          ->getValue()
                          .zextOrTrunc(64)
                          .getZExtValue();
      init.append(reinterpret_cast<char *>(&bits), 8);
      return;
    }
    if (t->isPointerTy()) {
      relocate(x   ? R_X86_64_64
               : a ? R_AARCH64_ABS64
                   : R_RISCV_64,
               ref(c), true);
      init.append(8, 0);
      return;
    }
    require(t->isArrayTy() || t->isStructTy(), "unsupported initializer");
    auto *st = dyn_cast<StructType>(t);
    auto count = st ? st->getNumElements() : t->getArrayNumElements();
    uint64_t pos = 0;
    for (unsigned k = 0; k < count; ++k) {
      auto *value = c->getAggregateElement(k);
      auto loc =
          st ? dl.getStructLayout(st)->getElementOffset(k).getFixedValue()
             : pos;
      if (loc > pos)
        init.append(loc - pos, 0);
      data(value);
      pos = loc + dl.getTypeAllocSize(value->getType());
    }
    if (size > pos)
      init.append(size - pos, 0);
  }
  // Follow a loop-carried value backwards through one iteration. Charge
  // only invariant leaves feeding a read on the recurrence, stopping at
  // phi nodes, calls, and unrelated blocks.
  struct Input {
    Loop *loop;
    V value;
    unsigned cost;
  };
  void recurrenceInputs(SmallVectorImpl<Input> &inputs) {
    if (!x || loops.info.empty())
      return;
    for (auto *loop : loops.info.getLoopsInPreorder()) {
      auto *latch = loop->getLoopLatch();
      if (!latch || !loop->getLoopPreheader())
        continue;
      SmallVector<std::pair<V, unsigned>, 16> work;
      for (auto &phi : loop->getHeader()->phis()) {
        if (work.size() == 64)
          break;
        work.push_back({phi.getIncomingValueForBlock(latch), 0});
      }
      for (unsigned budget = 64; budget && !work.empty(); --budget) {
        auto [v, path] = work.pop_back_val();
        if (isa<Constant>(v))
          continue;
        if (loop->isLoopInvariant(v)) {
          if (path)
            inputs.push_back({loop, v, path});
          continue;
        }
        auto *i = cast<Instruction>(v);
        if (i->getParent() != latch || isa<PHINode, CallBase>(i))
          continue;
        if (isa<LoadInst>(i))
          path += loadCost;
        else if (path)
          path += isa<GetElementPtrInst>(i) ? addressCost : aluCost;
        for (auto &operand : i->operands()) {
          auto *src = operand.get();
          if (path && loop->isLoopInvariant(src) && !src->getType()->isPointerTy() &&
              !residentRule(*i, operand.getOperandNo()))
            continue;
          work.push_back({src, path});
        }
      }
    }
  }
  // RAX is normally reserved for scratch results. A closed scalar loop
  // with every output already in a GPR can lend it to an immutable input.
  // Keep the canonical stack slot for exits and deferred phi copies.
  DenseMap<BasicBlock *, V> resident;
  DenseMap<BasicBlock *, int> fill;
  V cached = nullptr;
  unsigned splits = 0, residentUses = 0;
  bool spareResult(Loop *loop) {
    for (auto *bb : loop->blocks()) {
      if (resident.contains(bb))
        return false;
      for (auto &i : *bb) {
        if (isa<LoadInst, StoreInst>(i)) {
          // Indexed memory can need RAX for a reload or sign extension.
          V ptr = i.getOperand(isa<StoreInst>(i) ? 1 : 0);
          V index = foldedOffsets.lookup(ptr).index;
          if (index) {
            auto it = indices.find(index);
            if (it != indices.end())
              index = it->second.source;
            else if (width(index->getType()) != 64)
              return false;
            if (dest(index, -1) < 0)
              return false;
          }
        }
        if (fold(&i))
          continue;
        if (!i.getType()->isVoidTy() && dest(&i, -1) < 0)
          return false;
        if (isa<BinaryOperator>(i)) {
          if (i.isIntDivRem())
            return false;
        } else if (!isa<PHINode, GetElementPtrInst, CastInst, LoadInst,
                        StoreInst, FreezeInst>(i) &&
                   StringRef(i.getOpcodeName()) != "br")
          return false;
      }
    }
    return true;
  }
  DenseMap<V, unsigned> dependencyCosts(Function &f) {
    // Propagate latency from dependent reads and branch conditions
    // through the scalar SSA operands. Stop at loop boundaries and phis.
    DenseMap<V, unsigned> delay;
    for (auto &bb : f) {
      if (!loopFor(&bb))
        continue;
      for (auto &i : reverse(bb)) {
        unsigned path = delay.lookup(&i);
        if (isa<PHINode>(i) || isa<CallBase>(i))
          continue;
        if (isa<LoadInst>(i))
          path += loadCost;
        else if (i.isTerminator() && i.getNumSuccessors() == 2)
          path = 1;
        else if (!path)
          continue;
        else if (isa<GetElementPtrInst>(i))
          path += addressCost;
        else if (isa<BinaryOperator, ICmpInst>(i))
          path += aluCost;
        for (auto &op : i.operands()) {
          if (isa<Constant, BasicBlock>(op.get()))
            continue;
          auto &d = delay[op.get()];
          d = std::max(d, path);
        }
      }
    }
    return delay;
  }
  unsigned chainSides(const BinaryOperator *op) {
    if (!op || !(op->getType()->isIntegerTy(32) ||
                 op->getType()->isIntegerTy(64)))
      return 0;
    for (auto &u : op->operands())
      if (auto *ld = dyn_cast<LoadInst>(u.get()); ld && fold(ld))
        return 0;
    if (op->isShift()) {
      if (op->getOpcode() == Instruction::AShr)
        return 0;
      if (auto *n = dyn_cast<ConstantInt>(op->getOperand(1))) {
        auto mask = op->getOpcode() == Instruction::Shl ? shlTies : lshrTies;
        return n->getZExtValue() < 64 && (mask >> n->getZExtValue() & 1);
      }
      return 1;
    }
    // LEA and immediate IMUL already have independent destinations.
    if (op->getOpcode() == Instruction::Add ||
        (isa<ConstantInt>(op->getOperand(1)) &&
         (op->getOpcode() == Instruction::Mul ||
          op->getOpcode() == Instruction::Sub)))
      return 0;
    return localTies(op->getOpcode());
  }

  // Walk backwards from each use to its definition. Phi operands are used
  // on incoming edges and all phi results start together at block entry.
  // Track live segments separately so a call or a loop in an unrelated
  // block cannot force a spill. Endpoints interfere, including all phis.
  struct AllocationPrice {
    uint64_t memory = 0, copies = 0;
    unsigned spills = 0, saves = 0;
    bool winner = false;
  };
  unsigned hotTrials = 0, hotRescues = 0, hotMoves = 0;
  unsigned priced = 0, accepted = 0, spillVeto = 0, budgetSkips = 0;
  bool budgetPaths = false;
  uint64_t replayLeft = 0;
#include "llvm_spills.h"
  // A trial stops before stack slot numbering and later promotions.
  // Run the candidate first. A losing trial can finish the ordinary
  // allocation in place without another trip through the allocator.
  void allocate(Function &f, int &bytes, unsigned count,
                AllocationPrice *trial = nullptr, bool baseline = false) {
    std::vector<Range> ranges;
    DenseMap<V, int> pos;
    int next = 1;
    std::vector<int> barriers{0};
    bool leaf = true;
    unsigned vectorScratch = 0;
    hasCalls = false;
    SmallVector<std::pair<int, int>> fixed;
    SmallVector<std::pair<int, V>, 8> counts;
    remainder.clear();
    paired.clear();
    aliases.clear();
    foldedOffsets.clear();
    fieldOffsets.clear();
    ranges.reserve(count);
    pos.reserve(count + f.size());
    slot.reserve(count);
    addresses += indices.size();
    for (auto &arg : f.args())
      ranges.push_back({&arg, {{0, 0}}});
    for (auto &bb : f) {
      pos[&bb] = next++;
      Instruction *quotient = nullptr;
      for (auto &i : bb) {
        int point = isa<PHINode>(i) ? pos[&bb] : next++;
        pos[&i] = point;
        if (auto *g = dyn_cast<GetElementPtrInst>(&i))
          foldAddress(*g);
        bool signedDiv = i.getOpcode() == Instruction::SDiv ||
                         i.getOpcode() == Instruction::SRem;
        bool nativeSignedDiv = x && signedDiv && !signedPlan(i);
        if ((i.getOpcode() == Instruction::UDiv && (x || reduction(i))) ||
            (nativeSignedDiv && i.getOpcode() == Instruction::SDiv))
          quotient = &i;
        if (quotient &&
            ((i.getOpcode() == Instruction::URem && quotient->getOpcode() == Instruction::UDiv) ||
             (i.getOpcode() == Instruction::SRem && quotient->getOpcode() == Instruction::SDiv)) &&
            quotient->getOperand(0) == i.getOperand(0) &&
            quotient->getOperand(1) == i.getOperand(1)) {
          // Reserve both result homes at the quotient, including unused
          // results.
          point = pos.lookup(quotient);
          if (signedDiv)
            fixed.push_back({point, tmp}); // Save the dividend sign for SRem.
          remainder[quotient] = &i;
          paired.insert(&i);
          quotient = nullptr;
        }
        auto *call = dyn_cast<CallInst>(&i);
        // RAX, RDI and RSI are outside the palette. Only the true
        // pointer may need another scratch register at this point.
        bool choice = call && directChoice(*call);
        if (choice)
          fixed.push_back({point, tmp});
        hasCalls |= isa<CallBase>(i) && !(bitMode && bitCalls.contains(&i));
        // Inline masks read allocated GPRs and define only their allocated
        // result. Their vector temporaries are reserved separately below.
        bool packed = call && packedCalls.contains(call);
        bool mask = call && maskCalls.contains(call);
        if (packed) {
          auto &plan = packedCalls.find(call)->second;
          vectorScratch |= plan.block ? (call->arg_size() == 6 ? 30 : 14)
                                     : plan.region ? plan.region->mask : 6;
        }
        if (mask)
          vectorScratch |= maskXmmWrites;
        bool barrier = call && !choice && !mask && !packed && !noEmission(*call) &&
                       !shortCopy(*call) && !registerIntrinsic(*call);
        // Unsigned saturating subtract expands into scalar GPR recipes.
        if (barrier && call->getIntrinsicID() != Intrinsic::usub_sat)
          leaf = false;
        // Scalar SysV calls read arguments in order. At the read point,
        // reserve earlier argument destinations that could overwrite a
        // later input. RDI and RSI are permanently outside the palette.
        // Keep a separate full clobber point before writing the result.
        bool split = x && barrier && call->getCalledFunction() &&
                     !call->getCalledFunction()->isIntrinsic() &&
                     call->arg_size() <= args.size();
        for (unsigned j = 0; split && j < call->arg_size(); ++j) {
          Type *t = call->getArgOperand(j)->getType();
          split = (t->isIntegerTy() || t->isPointerTy()) && !call->getParamByValType(j);
        }
        if (split) {
          ++splitCalls;
          for (unsigned j = 2; j + 1 < call->arg_size(); ++j)
            fixed.push_back({point, args[j]});
          barriers.push_back(next++);
        } else if (barrier || (!x && signedDiv))
          barriers.push_back(point);
        if (x) {
          // Non-folded GEPs may need both scratch registers.
          if (auto *g = dyn_cast<GetElementPtrInst>(&i);
              g && !fold(g) && !lateWrite(*g)) {
            fixed.push_back({point, tmp});
            fixed.push_back({point, addr});
          }
          if (nativeSignedDiv || i.getOpcode() == Instruction::UDiv ||
              i.getOpcode() == Instruction::URem)
            fixed.push_back({point, 2});
          if (i.isShift() && !isa<ConstantInt>(i.getOperand(1))) {
            fixed.push_back({point, shiftCountReg});
            counts.push_back({point, i.getOperand(1)});
          }
        }
        if (!i.getType()->isVoidTy() && !fold(&i)) {
          if (sameBits(i) || countView(i) ||
              (r && useMixed && isa<SExtInst>(i) &&
               mixedSign(dyn_cast<Instruction>(i.getOperand(0)))) ||
              ((x || (a && useDemand)) && isa<SExtInst>(i) &&
               signedLoad(dyn_cast<LoadInst>(i.getOperand(0))))) {
            aliases[&i] = nullptr;
            continue;
          }
          if (split || lateWrite(i))
            point = next++;
          ranges.push_back({&i, {{point, point}}});
        }
      }
    }
    // Use natural loops, so a cold exit between a header and latch
    // doesn't compete with loop-carried values at the same weight.
    std::vector<int> depth(next);
    std::vector<BasicBlock *> ownerBlock(next);
    for (auto &bb : f) {
      int d = loops.info.empty() ? 0 : loops.info.getLoopDepth(&bb);
      std::fill(ownerBlock.begin() + pos[&bb],
                ownerBlock.begin() + pos[bb.getTerminator()] + 1, &bb);
      std::fill(depth.begin() + pos[&bb],
                depth.begin() + pos[bb.getTerminator()] + 1, d);
    }
    SmallVector<Input, 8> inputs;
    recurrenceInputs(inputs);
    DenseMap<V, unsigned> paths;
    for (auto [loop, v, cost] : inputs)
      if (v->getType()->isPointerTy())
        paths[v] = std::max(paths.lookup(v), cost);
    auto frequency = [&](int point) {
      return heat.empty() ? 1u << (2 * std::min(depth[point], 3))
                          : heat.lookup(ownerBlock[point]);
    };
    std::vector<uint64_t> memoryCost(trial ? ranges.size() : 0);
    std::vector<V> owner(next);
    std::vector<unsigned> index(next);
    for (auto &iv : ranges) {
      auto *def = isa<Argument>(iv.val)
                      ? &f.getEntryBlock()
                      : cast<Instruction>(iv.val)->getParent();
      SmallVector<const BasicBlock *, 16> work;
      auto visit = [&](const BasicBlock *bb, int end) {
        int b = pos.lookup(bb);
        if (bb == def)
          iv.live.front().end = std::max(iv.live.front().end, end);
        else if (owner[b] == iv.val) {
          auto &seg = iv.live[index[b]];
          seg.end = std::max(seg.end, end);
        } else {
          owner[b] = iv.val;
          index[b] = iv.live.size();
          iv.live.push_back({b, end});
          work.push_back(bb);
        }
      };
      // A spilled definition in a loop costs a store on every execution.
      // Phis already pay for stores on their incoming edges.
      int start = iv.live.front().start;
      bool local = loopSpills && depth[start] && !isa<PHINode>(iv.val);
      unsigned weight = local ? frequency(start) : 0;
      auto consume = [&](const Use &u) {
        auto *user = cast<Instruction>(u.getUser());
        while (fold(user))
          user = cast<Instruction>(*user->user_begin());
        if (auto *p = dyn_cast<PHINode>(user))
          user = p->getIncomingBlock(u)->getTerminator();
        int end = pos.lookup(user);
        unsigned uses = frequency(end);
        weight += uses;
        // Address operands can serialize a reload with a second load.
        // Count the resolved consumer, after following folded expressions.
        if (local && depth[end] && isa<LoadInst, GetElementPtrInst>(user)) {
          weight += uses;
          ++addressUses;
        }
        if (trial)
          memoryCost[&iv - ranges.data()] += (1ULL + frequency(end)) * loadCost;
        visit(user->getParent(), end);
      };
      // Trace every spelling to its actual reads, including phi edges.
      // A cast itself neither reads nor writes a machine location.
      SmallVector<V, 4> names{iv.val};
      while (!names.empty()) {
        for (auto &u : names.pop_back_val()->uses()) {
          if (auto it = aliases.find(u.getUser()); it != aliases.end()) {
            it->second = iv.val;
            names.push_back(it->first);
            continue;
          }
          // The graph may reconverge or supply several independent GEPs.
          // Charge every address to the leaf at its actual point of use.
          if (hasGraphs && isa<BinaryOperator>(u.getUser())) {
            if (V root = indices.lookup(u.getUser()).graph) {
              for (auto &end : root->uses())
                consume(end);
              continue;
            }
          }
          auto *g = dyn_cast<GetElementPtrInst>(u.getUser());
          if (g && foldedOffsets.contains(g) && !g->hasOneUse()) {
            for (auto &access : g->uses())
              consume(access);
          } else
            consume(u);
        }
      }
      while (!work.empty()) {
        auto *bb = work.pop_back_val();
        for (auto *pred : predecessors(bb))
          visit(pred, pos.lookup(pred->getTerminator()));
      }
      if (trial) {
        constexpr unsigned store = stackCost - loadCost;
        if (auto *phi = dyn_cast<PHINode>(iv.val)) {
          for (auto *pred : phi->blocks())
            memoryCost[&iv - ranges.data()] += (1ULL + frequency(pos.lookup(pred->getTerminator()))) * store;
        } else
          memoryCost[&iv - ranges.data()] += (1ULL + frequency(iv.live.front().start)) * store;
      }
      unsigned span = 0;
      for (auto seg : iv.live)
        span += seg.end - seg.start + 1;
      // A spilled phi also writes its home on each incoming edge.
      // Count those stores at the edge's loop weight. Cap the length
      // penalty for phis so long-lived loop state can compete with
      // short temporaries that already have memory forms.
      if (auto *phi = dyn_cast<PHINode>(iv.val)) {
        for (auto *pred : phi->blocks())
          weight += frequency(pos.lookup(pred->getTerminator()));
      }
      // Use the same cap for local definitions so that long chains
      // of address calculations can compete with short temporaries.
      if (local || isa<PHINode>(iv.val))
        span = std::min(span, 8u);
      // Repeated address uses pay for a dependent reload on every
      // access. Cap the length penalty for shared bases too.
      if (iv.val->getType()->isPointerTy() && !iv.val->hasOneUse())
        span = std::min(span, 32u);
#ifdef FIAT_PBQP_BENCH
      if (!heat.empty() && std::getenv("FIAT_BENCH_FREQUENCY"))
        span = 0;
#endif
      iv.priority = weight * 1024 / (3 + span);
      if (!bitPriority.empty())
        iv.priority *= 1 + bitPriority.lookup(iv.val);
      // Every iteration executes the dispatch before just one of its
      // cases. Give header computations credit for that fan-out. Phis
      // already receive credit for their incoming edges above.
      if (auto *op = dyn_cast<Instruction>(iv.val); op && !isa<PHINode>(op))
        if (auto *sw = dyn_cast<SwitchInst>(def->getTerminator());
            sw && sw->getNumCases() >= 8 && loops.info.isLoopHeader(def))
          iv.priority += 1024 * sw->getNumCases();
      if (!paths.empty() && iv.val->getType()->isPointerTy())
        iv.priority += 1024 * paths.lookup(iv.val);
    }
    SmallVector<Range *> ranking;
    ranking.reserve(ranges.size());
    for (auto &iv : ranges)
      ranking.push_back(&iv);
    std::stable_sort(ranking.begin(), ranking.end(), [](auto *l, auto *r) {
      return l->priority > r->priority;
    });
    unsigned preserved = (1u << callee) - 1, all = (1u << saved.size()) - 1;
    std::vector<unsigned> occupied(next);
    for (int point : barriers)
      occupied[point] = all ^ preserved;
    for (auto [point, reg] : fixed)
      occupied[point] |=
          1u << (std::find(saved.begin(), saved.end(), reg) - saved.begin());
    // Before ordinary coloring, let a repeated count own its fixed
    // register. Only reservations for that same SSA value are compatible.
    // A call, another count or an overlapping owner blocks the whole range.
    if (counts.size() >= 2) {
      auto reg = std::find(saved.begin(), saved.end(), shiftCountReg);
      require(reg != saved.end() && reg - saved.begin() >= callee,
              "expected caller-saved shift register");
      unsigned index = reg - saved.begin(), bit = 1u << index;
      std::vector<V> at(next);
      DenseMap<V, unsigned> uses;
      for (auto [point, value] : counts) {
        V root = aliases.lookup(value);
        at[point] = root ? root : value;
        ++uses[at[point]];
      }
      for (auto *iv : ranking) {
        if (uses.lookup(iv->val) < 2)
          continue;
        bool free = true;
        for (auto seg : iv->live)
          for (int k = seg.start; free && k <= seg.end; ++k)
            if ((occupied[k] & bit) && at[k] != iv->val)
              free = false;
        if (!free)
          continue;
        iv->pinned = true;
        slot[iv->val] = -1 - int(index);
        for (auto seg : iv->live)
          for (int k = seg.start; k <= seg.end; ++k)
            occupied[k] |= bit;
      }
    }
    // Pair a header phi with its latch definition before a short-lived
    // temporary gets the only register usable on both sides of the edge.
    DenseMap<V, Range *> byValue;
    DenseMap<V, Range *> mate;
    if (!loops.info.empty()) {
      byValue.reserve(ranges.size());
      for (auto &iv : ranges)
        byValue[iv.val] = &iv;
      for (auto *loop : loops.info.getLoopsInPreorder()) {
        auto *latch = loop->getLoopLatch();
        if (!latch)
          continue;
        for (auto &phi : loop->getHeader()->phis()) {
          auto *src =
              dyn_cast<Instruction>(phi.getIncomingValueForBlock(latch));
          if (!src || src == &phi || !loop->contains(src) ||
              mate.contains(src) || mate.contains(&phi))
            continue;
          if (auto *other = byValue.lookup(src)) {
            mate[&phi] = other;
            mate[src] = byValue.lookup(&phi);
          }
        }
      }
    }
    std::vector<Range *> marked(mate.empty() ? 0 : next);
    used = 0;
    std::vector<Range *> spills;
#ifdef FIAT_PBQP_BENCH
    if (x && allocation_bench::selected(f)) {
      allocation_bench::color(f, ranges, occupied, all, callee, used, slot,
                              spills, edgeHeat);
      ranking.clear();
    }
#endif
    // Incoming scalar arguments can stay in caller-saved registers.
    // Protect unread ABI sources below, even if coloring visits them
    // in a different order from the prologue.
    bool scalarEntry = x && !f.isVarArg() && f.arg_size() <= args.size() &&
                       llvm::all_of(f.args(), [](auto &arg) {
                         return !arg.hasByValAttr() && (arg.getType()->isIntegerTy() ||
                                                       arg.getType()->isPointerTy());
                       });
    if (scalarEntry)
      occupied[0] = 0;
    // Reserve incoming caller-saved homes for short entry intervals
    // before temporaries can take them. RDI and RSI remain scratch.
    if (scalarEntry && bindInputs && !ranking.empty()) {
      for (unsigned j = 2; j < f.arg_size(); ++j) {
        auto &iv = ranges[j];
        if (iv.live.size() != 1 || iv.live.front().end > 24 ||
            iv.val->use_empty() || slot.contains(iv.val))
          continue;
        unsigned reg = llvm::find(saved, args[j]) - saved.begin();
        if (reg >= saved.size())
          continue;
        unsigned bit = 1u << reg;
        auto end = occupied.begin() + iv.live.front().end + 1;
        if (std::any_of(occupied.begin(), end, [bit](unsigned mask) { return mask & bit; }))
          continue;
        for (auto it = occupied.begin(); it != end; ++it)
          *it |= bit;
        slot[iv.val] = -1 - int(reg);
        ++reservedInputs;
      }
    }
    for (auto *range : ranking) {
      auto &iv = *range;
      if (slot.contains(iv.val))
        continue;
      unsigned available = all, entry = 0;
      if (scalarEntry && isa<Argument>(iv.val)) {
        unsigned k = cast<Argument>(iv.val)->getArgNo();
        for (unsigned j = k; j < f.arg_size(); ++j) {
          auto it = llvm::find(saved, args[j]);
          if (it == saved.end())
            continue;
          unsigned bit = 1u << (it - saved.begin());
          if (j == k)
            entry = bit;
          else
            available &= ~bit;
        }
      }
      for (auto seg : iv.live) {
        for (int k = seg.start; k <= seg.end && available; k++)
          available &= ~occupied[k];
        if (!available)
          break;
      }
      if (!available) {
        if (auto *other = mate.lookup(iv.val))
          mate.erase(other->val);
        spills.push_back(&iv);
        continue;
      }
      Range *pair = mate.lookup(iv.val);
      if (pair && !slot.contains(pair->val)) {
        unsigned common = available;
        for (auto seg : iv.live)
          for (int k = seg.start; k <= seg.end; ++k)
            marked[k] = range;
        for (auto seg : pair->live) {
          for (int k = seg.start; common && k <= seg.end; ++k)
            common = marked[k] == range ? 0 : common & ~occupied[k];
          if (!common)
            break;
        }
        if (common)
          available = common;
        else
          pair = nullptr;
      } else
        pair = nullptr;
      unsigned affinity = 0, backedge = 0;
      uint64_t gains[16] = {};
      auto prefer = [&](V v, unsigned weight = 0) {
        if (V root = aliases.lookup(v))
          v = root;
        auto it = slot.find(v);
        if (it != slot.end()) {
          unsigned r = -1 - it->second;
          affinity |= 1u << r;
          if (weight)
            gains[r] += uint64_t(weight) * edgeMoveWork;
        }
      };
      if (auto *p = dyn_cast<PHINode>(iv.val)) {
        auto *loop = loopFor(p->getParent());
        for (unsigned j = 0; j < p->getNumIncomingValues(); ++j) {
          V src = p->getIncomingValue(j);
          prefer(src, x ? edgeHeat.lookup({p->getIncomingBlock(j), p->getParent()}) : 0);
          if (loop && loop->getHeader() == p->getParent() &&
              loop->contains(p->getIncomingBlock(j)) && slot.contains(src))
            backedge |= 1u << (-1 - slot.lookup(src));
        }
      } else if (auto *i = dyn_cast<Instruction>(iv.val); i && lateWrite(*i)) {
        prefer(i->getOperand(0));
        if (jointTie(*i)) {
          ++jointTies;
          if (!isa<ConstantInt>(i->getOperand(1)))
            prefer(i->getOperand(1));
        }
      }
      for (auto &use : iv.val->uses())
        if (auto *p = dyn_cast<PHINode>(use.getUser()))
          prefer(p, x ? edgeHeat.lookup({p->getIncomingBlock(use), p->getParent()}) : 0);
      if (available & backedge)
        available &= backedge;
      if (available & entry)
        available &= entry;
      if (available & affinity)
        available &= affinity;
      // Resolve competing join preferences only within legal colors.
      if (x && (available & affinity) && !std::has_single_bit(available)) {
        uint64_t best = 0;
        unsigned winners = 0;
        for (auto mask = available; mask; mask &= mask - 1) {
          unsigned r = std::countr_zero(mask);
          if (gains[r] > best) {
            winners = 0;
            best = gains[r];
          }
          if (gains[r] == best)
            winners |= 1u << r;
        }
        if (winners != available) {
          available = winners;
          ++weightedTies;
        }
      }
      if (available & ~preserved)
        available &= ~preserved;
      if ((joint == Whole || joint == Paths) && !loopColors.empty()) {
        auto it = loopColors.find(iv.val);
        if (it != loopColors.end() && (available & (1u << it->second))) {
          available = 1u << it->second;
          ++loopHomes;
        }
      }
      unsigned reg = std::countr_zero(available);
      for (auto seg : iv.live)
        for (int k = seg.start; k <= seg.end; k++)
          occupied[k] |= 1u << reg;
      slot[iv.val] = -1 - int(reg);
      if (pair) {
        for (auto seg : pair->live)
          for (int k = seg.start; k <= seg.end; ++k)
            occupied[k] |= 1u << reg;
        slot[pair->val] = slot[iv.val];
        ++coalesced;
      }
      if (reg < callee)
        used = std::max(used, reg + 1);
    }
    // Jointly recolor a join's live outputs and their predecessor definitions.
    // Index both ends so a value feeding another join pays that boundary too.
    if (cfgRegions && x && !loops.info.empty()) {
      struct Transfer {
        Range *src, *dst;
        uint64_t work;
        bool feedback;
      };
      DenseMap<Range *, SmallVector<Transfer, 2>> incident;
      auto resident = [&](V v) -> Range * {
        if (V root = aliases.lookup(v))
          v = root;
        return slot.contains(v) && slot.lookup(v) < 0 ? byValue.lookup(v) : nullptr;
      };
      for (auto &bb : f) {
        auto *loop = loopFor(&bb);
        for (auto &phi : bb.phis()) {
          auto *dst = resident(&phi);
          if (!dst)
            continue;
          for (unsigned i = 0; i < phi.getNumIncomingValues(); ++i) {
            auto *src = resident(phi.getIncomingValue(i));
            if (!src || src == dst)
              continue;
            auto *from = phi.getIncomingBlock(i);
            unsigned weight = heat.empty() ? frequency(pos.lookup(from->getTerminator()))
                                           : edgeHeat.lookup({from, &bb});
            Transfer t{src, dst, (1ULL + weight) * edgeMoveWork,
                       loop && loop->getHeader() == &bb && loop->contains(from)};
            incident[src].push_back(t);
            incident[dst].push_back(t);
          }
        }
      }
      constexpr unsigned limit = 8;
      std::vector<unsigned> owners(next);
      for (auto &bb : f) {
        if (!loopFor(&bb))
          continue;
        SmallVector<Range *, limit> bank;
        auto add = [&](Range *r) {
          if (r && !r->pinned && incident.count(r) && bank.size() < limit &&
              !llvm::is_contained(bank, r))
            bank.push_back(r);
        };
        for (auto &phi : bb.phis())
          add(resident(&phi));
        if (bank.size() < 2)
          continue;
        // Admit feedback definitions before preheader inputs.
        auto *loop = loopFor(&bb);
        for (bool inside : {true, false})
          for (auto &phi : bb.phis()) {
            if (!llvm::is_contained(bank, resident(&phi)))
              continue;
            for (unsigned j = 0; j < phi.getNumIncomingValues(); ++j)
              if (auto *def = dyn_cast<Instruction>(phi.getIncomingValue(j)))
                if (def->getParent() == phi.getIncomingBlock(j) &&
                    loop->contains(def) == inside)
                  add(resident(def));
          }
        unsigned points = 0, degree = 0;
        for (auto *r : bank) {
          degree += incident[r].size();
          for (auto s : r->live)
            points += s.end - s.start + 1;
        }
        if (points > 512 || degree > 64)
          continue;
        const unsigned n = bank.size();
        auto color = [&](Range *r) { return unsigned(-1 - slot.lookup(r->val)); };
        auto id = [&](Range *r) {
          auto it = llvm::find(bank, r);
          return it == bank.end() ? n + color(r) : unsigned(it - bank.begin());
        };
        struct Link {
          unsigned a, b;
          uint64_t work;
          bool feedback;
        };
        SmallVector<Link, 16> links;
        unsigned current[limit + 32], best[limit], choices[limit] = {};
        unsigned conflicts[limit] = {};
        bool feedback = false;
        for (unsigned i = 0; i < n; ++i) {
          auto *r = bank[i];
          best[i] = current[i] = color(r);
          choices[i] = 1u << current[i];
          for (auto t : incident[r]) {
            auto a = id(t.src), b = id(t.dst);
            choices[i] |= 1u << color(r == t.src ? t.dst : t.src);
            if (a == i || a >= n) {
              links.push_back({a, b, t.work, t.feedback});
              feedback |= t.feedback;
            }
          }
        }
        // A temporary permutation may free the only common register
        // for a producer and a consumer with different neighbors.
        unsigned palette = 0;
        for (unsigned i = 0; i < n; ++i)
          palette |= 1u << current[i];
        for (unsigned i = 0; i < n; ++i)
          choices[i] |= palette;
        for (unsigned i = 0; i < saved.size(); ++i)
          current[n + i] = i;
        struct Score {
          uint64_t work = 0, back = 0;
          unsigned copies = 0;
        };
        auto score = [&] {
          Score s;
          for (auto l : links)
            if (current[l.a] != current[l.b]) {
              s.work += l.work;
              s.back += l.feedback ? l.work : 0;
              ++s.copies;
            }
          return s;
        };
        Score initial = score(), winner = initial;
        if (!initial.copies)
          continue;
        ++cfgTried;
        cfgLoops += feedback;
        // Remove just these owners. Call barriers, fixed uses and every
        // external live range remain in the masks throughout the search.
        for (unsigned i = 0; i < n; ++i)
          for (auto s : bank[i]->live)
            for (int k = s.start; k <= s.end; ++k) {
              owners[k] |= 1u << i;
              occupied[k] &= ~(1u << current[i]);
            }
        for (unsigned i = 0; i < n; ++i)
          for (auto s : bank[i]->live)
            for (int k = s.start; k <= s.end; ++k) {
              choices[i] &= ~occupied[k];
              conflicts[i] |= owners[k];
            }
        unsigned visits = 0;
        auto search = [&](auto &self, unsigned i) -> void {
          if (i == n) {
            auto s = score();
            if (s.work < winner.work && s.back <= initial.back &&
                s.copies <= initial.copies) {
              winner = s;
              std::copy_n(current, n, best);
            }
            return;
          }
          unsigned mask = choices[i];
          for (unsigned j = 0; j < i; ++j)
            if (conflicts[i] & (1u << j))
              mask &= ~(1u << current[j]);
          while (mask && visits < 512) {
            ++visits;
            unsigned preferred = mask & (1u << color(bank[i]));
            current[i] = std::countr_zero(preferred ? preferred : mask);
            mask &= ~(1u << current[i]);
            self(self, i + 1);
          }
        };
        search(search, 0);
        cfgWins += winner.work < initial.work;
        cfgBack += winner.back < initial.back;
        cfgCopies += initial.copies - winner.copies;
        for (unsigned i = 0; i < n; ++i) {
          slot[bank[i]->val] = -1 - int(best[i]);
          for (auto s : bank[i]->live)
            for (int k = s.start; k <= s.end; ++k) {
              unsigned bit = 1u << best[i];
              require(!(occupied[k] & bit), "conflicting CFG assignment");
              occupied[k] |= bit;
              owners[k] = 0;
            }
        }
      }
    }
    early.clear();
    // Local recoloring after the global ranking. Reuse the register of
    // an input whose final read is the first instruction of this region.
    // Keep old reservations conservative. Never cross a block boundary.
    if (x && !loops.info.empty()) {
      unsigned recovered = 0;
      auto hot = [&](int point) {
        return depth[point] && (heat.empty() || frequency(point) >= 4);
      };
      // Before local reuse, every non-pinned assignment owns its bits
      // exclusively. Move one short neighbor to admit a spilled interval.
      // After reuse an endpoint may have two owners, so never clear it there.
      if ((joint == Hot || joint == HotSpills) && !spills.empty()) {
        std::vector<Range *> starts;
        const unsigned palette = (all & ~preserved) | ((1u << used) - 1);
        constexpr int span = 24;
        for (auto *iv : spills) {
          auto seg = iv->live.front();
          if (iv->live.size() != 1 || seg.end - seg.start > span ||
              !hot(seg.start) || !isa<Instruction>(iv->val))
            continue;
          ++hotTrials;
          unsigned free = palette;
          for (int k = seg.start; k <= seg.end; ++k)
            free &= ~occupied[k];
          if (!free) {
            if (starts.empty()) {
              starts.resize(next);
              for (auto &q : ranges)
                if (!q.pinned && q.live.size() == 1 &&
                    q.live.front().end - q.live.front().start <= span &&
                    isa<Instruction>(q.val) && !isa<PHINode>(q.val) &&
                    !mate.count(q.val))
                  starts[q.live.front().start] = &q;
            }
            // The displaced value can lose ties at its definition and
            // users. Charge all of them before trading for a stack round trip.
            for (int j = std::max(0, seg.start - span); j <= seg.end; ++j) {
              auto *q = starts[j];
              if (!q || q->live.front().end < seg.start || !slot.contains(q->val))
                continue;
              int end = q->live.front().end;
              if (q->val->hasNUsesOrMore((stackCost - 1) / edgeMoveWork))
                continue;
              unsigned bit = 1u << (-1 - slot.lookup(q->val));
              unsigned choices = palette;
              for (int k = j; k <= end && choices; ++k)
                choices &= ~occupied[k];
              for (int k = seg.start; k <= seg.end && choices; ++k)
                if ((k < j || k > end) && (occupied[k] & bit))
                  choices = 0;
              if (!choices)
                continue;
              int reg = std::countr_zero(choices);
              for (int k = j; k <= end; ++k)
                occupied[k] = (occupied[k] & ~bit) | (1u << reg);
              slot[q->val] = -1 - reg;
              free = bit;
              ++hotMoves;
              break;
            }
          }
          if (!free)
            continue;
          int reg = std::countr_zero(free);
          for (int k = seg.start; k <= seg.end; ++k)
            occupied[k] |= 1u << reg;
          slot[iv->val] = -1 - reg;
          ++recovered;
          ++hotRescues;
          if (loopReport)
            loopColors[iv->val] = reg;
        }
      }
      for (auto &iv : ranges) {
        auto seg = iv.live.front();
        if (iv.pinned || iv.live.size() != 1 || seg.end - seg.start > 16 ||
            (!depth[seg.start] && !isa<BinaryOperator>(iv.val)))
          continue;
        auto *i = cast<Instruction>(iv.val);
        int point = pos.lookup(i);
        auto reuse = [&](V src) {
          auto it = slot.find(src);
          if (it == slot.end() || it->second >= 0)
            return false;
          int home = it->second;
          if (slot.lookup(i) == home)
            return true;
          auto *from = byValue.lookup(src);
          if (!from || !llvm::any_of(from->live, [&](auto part) {
                return part.end == point;
              }))
            return false;
          if (auto *pair = mate.lookup(i); pair && slot.contains(pair->val) &&
              slot.lookup(pair->val) == slot.lookup(i))
            return false;
          unsigned bit = 1u << (-1 - home);
          for (int j = point + 1; j <= seg.end; ++j)
            if (occupied[j] & bit)
              return false;
          for (int j = point + 1; j <= seg.end; ++j)
            occupied[j] |= bit;
          recovered += !slot.contains(i);
          slot[i] = home;
          ++localReuses;
          return true;
        };
        if (auto *op = dyn_cast<BinaryOperator>(i)) {
          if (!i->getType()->isIntegerTy(32) && !i->getType()->isIntegerTy(64))
            continue;
          auto *l = op->getOperand(0), *r = op->getOperand(1);
          if (auto *n = dyn_cast<ConstantInt>(r)) {
            uint64_t mask = i->getOpcode() == Instruction::LShr ? lshrTies
                            : i->getOpcode() == Instruction::Shl ? shlTies
                                                                : 0;
            if (n->getZExtValue() < 64 && (mask >> n->getZExtValue() & 1))
              reuse(l);
            continue;
          }
          // A folded read may still need the base and index after the
          // destination has been written.
          if ((isa<LoadInst>(l) && fold(cast<Instruction>(l))) ||
              (isa<LoadInst>(r) && fold(cast<Instruction>(r))))
            continue;
          // A variable shift copies its count into reserved RCX before
          // writing the left input. The value can stay in that input's
          // register when it dies here. Never donate the count register.
          if (op->isShift() && op->getOpcode() != Instruction::AShr) {
            if (dest(l, -1) != shiftCountReg)
              reuse(l);
            continue;
          }
          unsigned sides = localTies(op->getOpcode());
          if ((sides & 1) && reuse(l))
            continue;
          if (sides & 2)
            reuse(r);
        } else if (isa<ZExtInst, TruncInst, PtrToIntInst, IntToPtrInst>(i))
          reuse(i->getOperand(0));
        else if (auto *ld = dyn_cast<LoadInst>(i)) {
          V idx = foldedOffsets.lookup(ld->getPointerOperand()).index;
          if (idx) {
            if (auto it = indices.find(idx); it != indices.end())
              idx = it->second.source;
            reuse(idx);
          }
        }
      }
      // Work backwards from an allocated result. Moving a producer
      // alone can break its own input tie, so move the whole tied prefix
      // or leave it alone. Keep the original occupancy as a conservative
      // bound. Neither the sink nor any spill decision changes.
      if (chainMode() || joint == Hot) {
        auto sourceHome = [&](V v) {
          V root = aliases.lookup(v);
          return slot.lookup(root ? root : v);
        };
        for (auto &iv : reverse(ranges)) {
          if (joint == Hot && !hot(iv.live.front().start))
            continue;
          auto *sink = dyn_cast<BinaryOperator>(iv.val);
          int home = slot.lookup(iv.val);
          unsigned legal = home < 0 ? chainSides(sink) : 0;
          if (!legal)
            continue;
          if (sourceHome(sink->getOperand(0)) == home ||
              sourceHome(sink->getOperand(1)) == home)
            continue;
          unsigned bit = 1u << (-1 - home);
          SmallVector<Range *, 6> best, path;
          unsigned score = 0;
          for (unsigned first = 0; first < 2; ++first) {
            unsigned side = first;
            if (!(legal & (1u << side)))
              continue;
            path.clear();
            unsigned cost = 0;
            auto *user = sink;
            while (path.size() < 6) {
              auto *src = dyn_cast<Instruction>(user->getOperand(side));
              if (!src || !src->hasOneUse() || src->getParent() != sink->getParent())
                break;
              auto *from = byValue.lookup(src);
              int old = slot.lookup(src);
              if (!from || old >= 0 || from->pinned || from->live.size() != 1)
                break;
              auto seg = from->live.front();
              if (seg.end != pos.lookup(user) || pos.lookup(sink) - seg.start > 24)
                break;
              bool free = true;
              for (int k = seg.start; k < seg.end; ++k)
                if (occupied[k] & bit)
                  free = false;
              if (!free)
                break;
              auto *op = dyn_cast<BinaryOperator>(src);
              if (!isa<LoadInst>(src) && (!op || !issueCost(op->getOpcode()).latency))
                break;
              path.push_back(from);
              cost += op ? issueCost(op->getOpcode()).latency : loadCost;
              unsigned tied = 0;
              if (op)
                for (unsigned j = 0; j < 2; ++j)
                  if (sourceHome(op->getOperand(j)) == old)
                    tied |= 1u << j;
              // Immediate IMUL and LEA can change destination without
              // adding a copy.
              if (op) {
                auto *lit = dyn_cast<ConstantInt>(op->getOperand(1));
                if ((op->getOpcode() == Instruction::Add && !lit) ||
                    (lit && (op->getOpcode() == Instruction::Mul ||
                             op->getOpcode() == Instruction::Add) &&
                     isInt<32>(lit->getSExtValue())))
                  tied = 0;
              }
              if (!tied) {
                if (cost > score) {
                  score = cost;
                  best = path;
                }
                break;
              }
              tied &= chainSides(op);
              if (!tied)
                break;
              user = op;
              side = std::countr_zero(tied);
            }
          }
          if (best.empty())
            continue;
          if (joint == Hot && loopReport)
            loopColors[sink] = 0;
          ++chains;
          chainValues += best.size();
          for (auto *from : best) {
            slot[from->val] = home;
            auto seg = from->live.front();
            for (int k = seg.start; k < seg.end; ++k)
              occupied[k] |= bit;
          }
        }
      }
      // A cast can have cold uses outside the loop as well. Keep its
      // stack home, but also put it in the next consumer's destination
      // when the register is free at the cast's write position.
      for (auto *iv : spills) {
        auto *cast = dyn_cast<CastInst>(iv->val);
        int start = iv->live.front().start;
        if (!cast || slot.contains(cast) || !depth[start] || !lateWrite(*cast))
          continue;
        auto *op = dyn_cast_or_null<BinaryOperator>(cast->getNextNode());
        if (!op || !slot.contains(op) || lateWrite(*op) ||
            pos.lookup(op) != start + 1)
          continue;
        unsigned side = op->getOperand(0) == cast ? 0 : 1;
        if (op->getOperand(side) != cast ||
            !(localTies(op->getOpcode()) & (1u << side)) ||
            !(op->getType()->isIntegerTy(32) || op->getType()->isIntegerTy(64)))
          continue;
        auto *other = op->getOperand(1 - side);
        if (auto *ld = dyn_cast<LoadInst>(other); ld && fold(ld))
          continue;
        int home = slot.lookup(op);
        unsigned bit = 1u << (-1 - home);
        if (occupied[start] & bit)
          continue;
        occupied[start] |= bit;
        if (cast->hasOneUse()) {
          slot[cast] = home;
          ++recovered;
        } else {
          early[cast] = home;
          ++earlyWrites;
        }
      }
      if (recovered)
        std::erase_if(spills, [&](auto *iv) { return slot.contains(iv->val); });
      localSpills += recovered;
    }
    if (trial) {
      AllocationPrice cost{0, 0, unsigned(spills.size()), used};
      for (auto *iv : spills)
        cost.memory += memoryCost[iv - ranges.data()];
      // Count moves between distinct assigned registers, including
      // the parallel copies on incoming edges. Spills are priced above.
      auto reg = [&](V v) {
        if (auto *root = aliases.lookup(v))
          v = root;
        return slot.lookup(v);
      };
      for (auto &iv : ranges) {
        int dst = reg(iv.val);
        if (dst >= 0)
          continue;
        if (auto *phi = dyn_cast<PHINode>(iv.val)) {
          for (unsigned j = 0; j < phi->getNumIncomingValues(); ++j) {
            int from = reg(phi->getIncomingValue(j));
            if (from < 0 && from != dst)
              cost.copies += (1ULL + frequency(pos.lookup(
                  phi->getIncomingBlock(j)->getTerminator()))) * edgeMoveWork;
          }
        } else if (auto *op = dyn_cast<BinaryOperator>(iv.val)) {
          unsigned sides = localTies(op->getOpcode());
          if (!sides || isa<Constant>(op->getOperand(1)))
            continue;
          int lhs = reg(op->getOperand(0)), rhs = reg(op->getOperand(1));
          if (lhs >= 0 || rhs >= 0 || lhs == dst || ((sides & 2) && rhs == dst))
            continue;
          unsigned extra = op->getOpcode() == Instruction::Add
                               ? addressCost - aluCost : edgeMoveWork;
          cost.copies += (1ULL + frequency(pos.lookup(op))) * extra;
        }
      }
      if (!baseline) {
        *trial = cost;
        return;
      }
      if (trial->memory > cost.memory || trial->spills > cost.spills ||
          trial->saves > cost.saves)
        ++spillVeto;
      else if (trial->memory + trial->copies < cost.memory + cost.copies) {
        trial->winner = true;
        return;
      }
    }
    prefixes.clear();
    prefixUsers.clear();
    bool splitHomes = loopSpills && !loops.info.empty() && !spills.empty();
    if (splitHomes)
      reservePrefixes(spills, pos, depth, occupied, (all & ~preserved) | ((1u << used) - 1));
    if (splitHomes)
      assignTemps(spills, pos, depth);
    // A dispatch loop often forwards most of its state unchanged.
    // If the loop header spilled, keep its single-use latch phi in
    // the same home. Parallel copies then skip unchanged inputs.
    SmallVector<std::pair<V, V>, 8> forwarded;
    if (!heat.empty() || x)
      for (auto *iv : spills) {
        auto *p = dyn_cast<PHINode>(iv->val);
        if (!p || (!heat.empty() && heat.lookup(p->getParent()) <= 1))
          continue;
        auto *sw = dyn_cast<SwitchInst>(p->getParent()->getTerminator());
        if (!sw || sw->getNumCases() < 8)
          continue;
        auto *back = mate.lookup(p);
        auto *q = back ? dyn_cast<PHINode>(back->val) : nullptr;
        if (!q || back->pinned || !slot.contains(q) || !q->hasOneUse() ||
            *q->user_begin() != p || q->getParent()->getSingleSuccessor() != p->getParent() ||
            !llvm::is_contained(q->incoming_values(), p))
          continue;
        // The previous iteration must be dead after the incoming
        // parallel copy. Reserve the home until the backedge.
        int start = pos[q->getParent()];
        int end = pos[q->getParent()->getTerminator()];
        if (llvm::any_of(iv->live, [&](auto seg) {
              return seg.start <= end && seg.end >= start;
            }))
          continue;
        iv->live.push_back({start, end});
        forwarded.push_back({q, p});
        ++dispatchHomes;
      }
    // Try exact segments for loop copies, otherwise use interval hulls.
    SmallVector<std::pair<int, Range *>> ordered;
    for (auto *iv : spills) {
      int first = next;
      for (auto seg : iv->live)
        first = std::min(first, seg.start);
      ordered.push_back({first, iv});
    }
    std::stable_sort(ordered.begin(), ordered.end(),
                     [](auto l, auto r) { return l.first < r.first; });
    unsigned slots = splitHomes ? colorLoopSlots(spills, ordered, pos, depth, frequency, bytes) : 0;
    if (!slots) {
      SmallVector<int> until;
      for (auto [first, iv] : ordered) {
        unsigned k = 0;
        while (k < until.size() && until[k] >= first)
          ++k;
        if (k == until.size())
          until.push_back(0);
        for (auto seg : iv->live)
          until[k] = std::max(until[k], seg.end);
        slot[iv->val] = bytes + 8 * k;
      }
      slots = until.size();
    }
    // A signed byte displacement saves three bytes on x86. Rank entire
    // slots after coloring so ranges sharing one slot move together.
    if (x && bytes < 128 && bytes + 8 * slots > 128) {
      SmallVector<unsigned> traffic(slots), order, offsets(slots);
      for (auto *iv : spills)
        traffic[(location(iv->val) - bytes) / 8] += 1 + iv->val->getNumUses();
      for (unsigned j = 0; j < slots; ++j)
        order.push_back(j);
      std::stable_sort(order.begin(), order.end(), [&](unsigned a, unsigned b) {
        return traffic[a] > traffic[b];
      });
      for (unsigned j = 0; j < order.size(); ++j)
        offsets[order[j]] = bytes + 8 * j;
      for (auto *iv : spills) {
        auto &n = slot[iv->val];
        n = offsets[(n - bytes) / 8];
      }
    }
    for (auto [q, p] : forwarded)
      slot[q] = location(p);
    // Split an invariant's stack live range at an innermost preheader.
    // Its original stack home remains canonical on every exit. Require a
    // free register through entry, all calls, fixed operands and backedges.
    reloads.clear();
    for (auto *loop : loops.info.getLoopsInPreorder()) {
      auto *pre = loop->getLoopPreheader();
      if (!pre || !loop->isInnermost() || spills.empty())
        continue;
      unsigned free = all & ~occupied[pos[pre->getTerminator()]];
      for (auto *bb : loop->blocks())
        for (int k = pos[bb]; free && k <= pos[bb->getTerminator()]; ++k)
          free &= ~occupied[k];
      if (!free)
        continue;
      for (auto *iv : spills) {
        if (!loop->isLoopInvariant(iv->val))
          continue;
        bool live = false, inside = false;
        for (auto seg : iv->live) {
          if (seg.start <= pos[pre->getTerminator()] &&
              seg.end >= pos[pre->getTerminator()])
            live = true;
          if (loop->contains(ownerBlock[seg.start]))
            inside = true;
        }
        if (!live || !inside ||
            !llvm::any_of(iv->val->users(), [&](const User *u) {
              return loop->contains(cast<Instruction>(u));
            }))
          continue;
        unsigned reg =
            std::countr_zero(free & ~preserved ? free & ~preserved : free);
        free &= ~(1u << reg);
        if (reg < callee)
          used = std::max(used, reg + 1);
        reloads[pre].push_back({iv->val, location(iv->val), int(reg)});
        ++promoted;
        if (!free)
          break;
      }
    }
    // In scalar SysV leaf functions a loop-invariant spill can live
    // in an unused XMM register. Keep stack operands that already
    // fold into arithmetic. Preheader promotions use stack homes.
    // Give these homes distinct parallel-copy identities beyond the
    // last spill slot, even when interval coloring reused a slot.
    rebuild.clear();
    vectorBase = bytes + 8 * slots;
    // XMM0 is the loaded row and XMM1 holds the broadcast across masks.
    unsigned freeXmm = usesFP ? 0 : 0xffffu & ~vectorScratch;
    if (x && leaf && freeXmm && !spills.empty() && !loops.info.empty() &&
        !f.hasFnAttribute(Attribute::NoImplicitFloat) &&
        (!f.hasFnAttribute("target-features") ||
         !f.getFnAttribute("target-features")
              .getValueAsString()
              .contains("-sse"))) {
      auto delay = dependencyCosts(f);
      for (auto *iv : spills) {
        V v = iv->val;
        if (auto *i = dyn_cast<Instruction>(v); i && loopFor(i->getParent()))
          continue;
        bool hot = false, foldable = false;
        for (auto *user : v->users()) {
          auto *i = cast<Instruction>(user);
          hot |= loopFor(i->getParent()) != nullptr;
          foldable |= isa<BinaryOperator>(i);
          if (auto *cmp = dyn_cast<ICmpInst>(i))
            foldable |= !cmp->isSigned();
        }
        // A stack load can issue independently. Charge the dependent
        // suffix against the nominal advantage of a vector round trip.
        if (transferCost + delay.lookup(v) >= stackCost)
          continue;
        if (!hot || foldable || llvm::any_of(reloads, [&](auto &entry) {
              return llvm::any_of(entry.second,
                                  [&](auto p) { return p.value == v; });
            }))
          continue;
        // A one-use constant address feeding a header phi can be
        // rebuilt on that edge if its base is live through the join.
        // No parallel copy may then overwrite the base register.
        if (auto *g = dyn_cast<GetElementPtrInst>(v);
            g && g->hasOneUse() && g->hasAllConstantIndices() &&
            !g->getPointerAddressSpace() && dl.getIndexSizeInBits(0) == 64 &&
            simpleAddressCost < transferCost) {
          auto *phi = dyn_cast<PHINode>(*g->user_begin());
          V base = g->getPointerOperand();
          auto *range = byValue.lookup(base);
          APInt disp(64, 0);
          if (phi && dest(phi, -1) >= 0 && range && dest(base, -1) >= 0 &&
              (!isa<Instruction>(base) ||
               cast<Instruction>(base)->getParent() != phi->getParent()) &&
              g->accumulateConstantOffset(dl, disp) && disp.isSignedIntN(32) &&
              llvm::any_of(range->live, [&](auto seg) {
                return seg.start == pos.lookup(phi->getParent());
              })) {
            rebuild[g] = {dest(base, -1), int(disp.getSExtValue())};
            ++rebuilt;
            continue;
          }
        }
        slot[v] = vectorBase + std::countr_zero(freeXmm);
        freeXmm &= freeXmm - 1;
        ++vectorSpills;
        if (!freeXmm)
          break;
      }
    }
    fill.clear();
    resident.clear();
    // Inputs are grouped in loop preorder. Match the longest dependent
    // path first, with operand traversal order breaking ties. A scalar
    // recipe can read RAX until the loop exits. Wide probes also need it.
    if (!pageReads && !spills.empty()) {
      for (size_t j = 0; j < inputs.size();) {
        auto *loop = inputs[j].loop;
        auto *pre = loop->getLoopPreheader();
        V best = nullptr;
        unsigned top = 0;
        do {
          const auto &input = inputs[j++];
          auto v = input.value;
          auto cost = input.cost;
          if (v->getType()->isPointerTy())
            continue;
          auto it = slot.find(v);
          if (cost <= top || it == slot.end() || it->second < 0 ||
              it->second >= vectorBase || rebuild.contains(v))
            continue;
          best = v;
          top = cost;
        } while (j < inputs.size() && inputs[j].loop == loop);
        if (best && !hasTemps && spareResult(loop)) {
          fill[pre] = location(best);
          for (auto *bb : loop->blocks())
            resident[bb] = best;
          ++splits;
        }
      }
    }
    // Resolve after coloring and vector spill placement. Loop reloads
    // are optional caches and leave the original home intact.
    for (auto [name, root] : aliases) {
      require(root, "missing scalar representation");
      slot[name] = location(root);
    }
    sharedHomes += aliases.size();
    // Cache immutable spill homes over two blocks. A read in the first
    // establishes dominance. The sole incoming edge carries the register
    // into the second. Other successors still see the canonical spill.
    windows.clear();
    if (!spills.empty() && f.size() > 1) {
      DenseMap<const BasicBlock *, unsigned> spare;
      for (auto &bb : f) {
        auto *loop = loopFor(&bb);
        if (reloads.contains(&bb) || resident.contains(&bb) ||
            fill.contains(&bb) ||
            (loop && reloads.contains(loop->getLoopPreheader())))
          continue;
        unsigned mask = all & (~preserved | ((1u << used) - 1));
        for (int k = pos[&bb]; mask && k <= pos[bb.getTerminator()]; ++k)
          mask &= ~occupied[k];
        if (mask)
          spare[&bb] = mask;
      }
      for (auto *iv : spills) {
        V v = iv->val;
        if (v->hasOneUse() || isa<PHINode>(v) || rebuild.contains(v) ||
            location(v) >= vectorBase || location(v) < 0 ||
            !(v->getType()->isIntegerTy() || v->getType()->isPointerTy()))
          continue;
        auto *def = dyn_cast<Instruction>(v);
        SmallVector<const BasicBlock *, 8> order;
        SmallDenseMap<const BasicBlock *, unsigned, 8> reads;
        for (auto *u : v->users()) {
          auto *i = cast<Instruction>(u);
          auto *bb = i->getParent();
          if (isa<PHINode>(i) || (def && def->getParent() == bb) ||
              !spare.lookup(bb) || (x && isa<ICmpInst>(i)))
            continue;
          if (!reads[bb]++)
            order.push_back(bb);
        }
        // Price each possible join register against a single local fill.
        // Opening a new window costs a fill on every predecessor visit.
        // A repair runs only on the edge that needs it.
        if (!heat.empty()) {
          SmallDenseMap<const BasicBlock *, int, 8> assigned;
          auto hot = order;
          std::stable_sort(hot.begin(), hot.end(), [&](auto *l, auto *r) {
            return heat.lookup(l) > heat.lookup(r);
          });
          for (auto *bb : hot) {
            int64_t count = heat.lookup(bb);
            unsigned available = spare.lookup(bb);
            if (count <= 1 || !reads.contains(bb) || !available ||
                !bb->hasNPredecessorsOrMore(2))
              continue;
            // A join use implies live-in on every edge. After the phi
            // copies each path must supply the selected register, even
            // when training never executed that edge.
            int64_t reload = reloadCost[machine()];
            int64_t local = count * ((reads.lookup(bb) - 1) * reload - aluCost);
            SmallVector<const BasicBlock *, 8> incoming;
            for (auto *pre : predecessors(bb)) {
              if (incoming.size() == 8) {
                incoming.clear();
                break;
              }
              if (!llvm::is_contained(incoming, pre))
                incoming.push_back(pre);
            }
            auto pick = [&](unsigned mask) {
              return std::countr_zero(mask & ~preserved ? mask & ~preserved : mask);
            };
            // Only read sources that survive phi destinations and all
            // earlier repairs. Later repairs run in insertion order.
            unsigned intact = ~occupied[pos[bb]];
            if (auto it = windows.find(bb); it != windows.end())
              for (auto w : it->second)
                intact &= ~(1u << w.regIndex);
            int destReg = pick(available);
            int64_t best = std::max<int64_t>(0, local);
            SmallVector<int, 8> sources;
            for (unsigned choices = available; incoming.size() >= 2 && choices;) {
              int dst = pick(choices);
              choices &= ~(1u << dst);
              SmallVector<int, 8> plan;
              int64_t score = local + count * reload;
              for (auto *pre : incoming) {
                // Charge at least one unit for the static repair code.
                int64_t weight = 1 + edgeHeat.lookup({pre, bb});
                int64_t gain = -weight * reload;
                int src = -1;
                auto known = assigned.find(pre);
                if (known != assigned.end()) {
                  if (intact & (1u << known->second)) {
                    src = known->second;
                    gain = src == dst ? 0 : -weight * aluCost;
                  }
                } else if (pre != bb && reads.contains(pre)) {
                  unsigned free = spare.lookup(pre) & intact;
                  if (free) {
                    int r = free & (1u << dst) ? dst : pick(free);
                    int64_t reuse = int64_t(reads.lookup(pre)) - 1;
                    int64_t value = heat.lookup(pre) * (reuse * reload - aluCost);
                    if (r != dst)
                      value -= weight * aluCost;
                    if (value > gain) {
                      gain = value;
                      src = r;
                    }
                  }
                }
                score += gain;
                plan.push_back(src);
              }
              if (score > best && llvm::any_of(plan, [](int r) { return r >= 0; })) {
                best = score;
                sources = plan;
                destReg = dst;
              }
            }
            if (best <= 0)
              continue;
            auto assign = [&](const BasicBlock *block, int r, bool entry) {
              windows[block].push_back({{v, location(v), r}, entry});
              spare[block] &= ~(1u << r);
              assigned[block] = r;
              reads.erase(block);
            };
            assign(bb, destReg, sources.empty());
            if (sources.empty()) {
              ++joinReloads;
              continue;
            }
            ++joins;
            for (unsigned j = 0; j < sources.size(); ++j) {
              auto *pre = incoming[j];
              int src = sources[j];
              if (src >= 0 && !assigned.contains(pre))
                assign(pre, src, true);
              if (src != destReg) {
                repairs[{pre, bb}].push_back({src, destReg, location(v)});
                ++(src < 0 ? edgeLoads : edgeMoves);
              }
            }
          }
        }
        for (auto *bb : order) {
          auto *pre = bb->getSinglePredecessor();
          if (!pre || bb == pre || !reads.contains(pre) || !reads.contains(bb))
            continue;
          // Estimate savings in half cycles. Discount a conditional
          // successor. Budget one simple operation at entry and one
          // per block for lost folding opportunities.
          unsigned weight = pre->getSingleSuccessor() == bb ? 2 : 1;
          unsigned reuse = 2 * (reads.lookup(pre) - 1) + weight * reads.lookup(bb);
          if (reuse * reloadCost[machine()] <= 6 * aluCost)
            continue;
          unsigned mask = spare.lookup(pre) & spare.lookup(bb);
          if (!mask)
            continue;
          // Prefer caller-saved registers. Do not buy a new save/restore
          // pair for one avoided reload.
          int r = std::countr_zero(mask & ~preserved ? mask & ~preserved : mask);
          for (auto *block : {pre, bb}) {
            windows[block].push_back({{v, location(v), r}, block == pre});
            spare[block] &= ~(1u << r);
            reads.erase(block);
          }
          ++carried;
        }
      }
    }
#ifdef FIAT_PBQP_BENCH
    errs() << "frame " << f.getName() << " " << bytes << " " << bytes + 8 * slots << "\n";
#endif
    bytes += 8 * slots;
    saveBase = bytes;
    if (!x)
      bytes += 8 * used;
  }
  void home(V v, int reg, bool write = false) {
    int n = location(v);
    if (!write && n >= 0 && !rebuild.empty()) {
      if (auto it = rebuild.find(v); it != rebuild.end())
        return offset(reg, it->second.first, it->second.second);
    }
    if (n >= vectorBase) {
      int xmm = n - vectorBase;
      byte(0x66);
      rex(xmm, reg);
      byte(0x0f);
      byte(write ? 0x6e : 0x7e);
      mod(xmm, reg);
    } else if (n >= 0)
      stack(reg, n, write);
    else if (write)
      mov(saved[-1 - n], reg);
    else
      mov(reg, saved[-1 - n]);
  }
  // frame is the full distance to the caller. On x86 pushes account for
  // part of it. Keep outgoing arguments at offset zero on every target.
  void preserve(bool write) {
    if (x) {
      int local = frame - 8 * used;
      if (!write && local)
        offset(sp, sp, local);
      for (unsigned i = 0; i < used; ++i) {
        int reg = saved[write ? i : used - i - 1];
        rex(0, reg, false);
        byte((write ? 0x50 : 0x58) + (reg & 7));
      }
      if (write && local)
        offset(sp, sp, -local);
      return;
    }
    if (write && frame)
      offset(sp, sp, -frame);
    for (unsigned i = 0; i < used; ++i) {
      unsigned off = saveBase + 8 * i;
      if (a && i + 1 < used && off <= 504) {
        word((write ? 0xa9000000 : 0xa9400000) | ((off / 8) << 15) |
             (saved[i + 1] << 10) | (sp << 5) | saved[i]);
        ++i;
      } else
        stack(saved[i], off, write);
    }
    if (hasCalls)
      stack(a ? 30 : 1, linkSlot, write);
    if (!write && frame)
      offset(sp, sp, frame);
  }
  unsigned reused = 0;
  SmallPtrSet<V, 16> combinedLoads, flagTests;
  void combineComparisons(Function &f) {
    combinedLoads.clear();
    flagTests.clear();
    if (!x)
      return;
    for (auto &bb : f) {
      auto *br = bb.getTerminator();
      if (StringRef(br->getOpcodeName()) != "br" || br->getNumSuccessors() != 2)
        continue;
      auto *cmp = dyn_cast<ICmpInst>(br->getOperand(0));
      if (!cmp || !cmp->isEquality() || !cmp->hasOneUse() ||
          cmp->getNextNode() != br)
        continue;
      auto *right = dyn_cast_or_null<LoadInst>(cmp->getPrevNode());
      auto *left =
          right ? dyn_cast_or_null<LoadInst>(right->getPrevNode()) : nullptr;
      if (!left || !left->isSimple() || !right->isSimple() ||
          !left->hasNUses(2) || !right->hasNUses(2) ||
          !(left->getType()->isIntegerTy(32) ||
            left->getType()->isIntegerTy(64)))
        continue;
      auto matches = [&](Instruction *i) {
        return (i->getOperand(0) == left && i->getOperand(1) == right) ||
               (i->getOperand(0) == right && i->getOperand(1) == left);
      };
      if (!matches(cmp))
        continue;
      auto *miss = br->getSuccessor(cmp->getPredicate() == CmpInst::ICMP_EQ);
      if (miss->getSinglePredecessor() != &bb || miss == &bb)
        continue;
      auto *op = dyn_cast<BinaryOperator>(&*miss->getFirstNonPHIIt());
      if (!op || !matches(op) || !llvm::is_contained(residues, op->getOpcode()))
        continue;
      unsigned side = op->getOperand(0) == right ? 0 : 1;
      if (!llvm::any_of(memoryRules, [&](auto rule) {
            return rule.side == side && rule.opcode == op->getOpcodeName();
          }))
        continue;
      // Compute the original mismatch result once. Its zero flag also
      // answers the branch. Both reads stay in the same order and width.
      op->dropPoisonGeneratingFlags();
      op->moveBefore(bb, cmp->getIterator());
      IRBuilder<NoFolder> b(cmp);
      auto *test = b.CreateICmp(cmp->getPredicate(), op,
                                ConstantInt::get(op->getType(), 0));
      cmp->replaceAllUsesWith(test);
      cmp->eraseFromParent();
      combinedLoads.insert(left);
      flagTests.insert(test);
      ++reused;
    }
  }
  unsigned scanLatches = 0;
  // Can the word also discharge the last equality in a counted loop?
  // Reuse only the original register allocation and original update order.
  ICmpInst *tailTest(BasicBlock *bb, V p, V q, unsigned aoff, unsigned boff,
                     ScanRule rule) {
    auto *loop = loopFor(bb);
    if (reloads.contains(bb) || fill.contains(bb) || windows.contains(bb) || !loop ||
        loop->getLoopLatch() != bb || rule.lanes + 1 != rule.bytes)
      return nullptr;
    auto *br = bb->getTerminator();
    if (StringRef(br->getOpcodeName()) != "br" || br->getNumSuccessors() != 2 ||
        br->getSuccessor(0) != loop->getHeader())
      return nullptr;
    auto *s = dyn_cast<SelectInst>(br->getOperand(0));
    if (!s || s->getParent() != bb || !decision(s))
      return nullptr;
    auto *zero = dyn_cast<ConstantInt>(s->getFalseValue());
    auto *cmp = dyn_cast<ICmpInst>(s->getCondition());
    auto *limit = dyn_cast<ICmpInst>(s->getTrueValue());
    if (!zero || !zero->isZero() || !cmp ||
        cmp->getPredicate() != CmpInst::ICMP_EQ || cmp->getParent() != bb ||
        !cmp->hasOneUse() || !limit || limit->getParent() != bb ||
        !limit->hasOneUse() || !fold(limit))
      return nullptr;
    for (int j = 0; j < 2; ++j) {
      auto *l = dyn_cast<LoadInst>(cmp->getOperand(j));
      if (!l || l->getParent() != bb || !l->isSimple() ||
          !l->getType()->isIntegerTy(8) || !l->hasOneUse())
        return nullptr;
      auto *g = dyn_cast<GetElementPtrInst>(l->getPointerOperand());
      APInt n(64, 0);
      if (!g || g->getParent() != bb || g->getPointerOperand() != (j ? q : p) ||
          !g->hasAllConstantIndices() || !g->accumulateConstantOffset(dl, n) ||
          n != (j ? boff : aoff) + rule.lanes)
        return nullptr;
    }
    for (auto &i : *bb) {
      if (&i == br || &i == s || &i == cmp || &i == limit ||
          &i == cmp->getOperand(0) || &i == cmp->getOperand(1))
        continue;
      if (!isa<GetElementPtrInst>(i) && i.getOpcode() != Instruction::Add &&
          i.getOpcode() != Instruction::Sub)
        return nullptr;
    }
    return limit;
  }
  unsigned firstDiffs = 0;
  // All early exits must feed a single pointer phi at a common join.
  // Keep the latch for a mismatch outside this prefix.
  PHINode *exitPointer(BasicBlock *bb, V p, unsigned off, unsigned lanes) {
    PHINode *result = nullptr;
    for (unsigned j = 0; j < lanes; ++j) {
      auto *br = bb->getTerminator();
      auto pred = cast<ICmpInst>(br->getOperand(0))->getPredicate();
      auto *out = br->getSuccessor(pred == CmpInst::ICMP_EQ);
      if (out->getSinglePredecessor() != bb || out->size() != 2 ||
          reloads.contains(out) || fill.contains(out) || windows.contains(out))
        return nullptr;
      auto *g = dyn_cast<GetElementPtrInst>(&out->front());
      auto *join = out->getSingleSuccessor();
      APInt n(64, 0);
      if (!g || !g->hasOneUse() || g->getPointerOperand() != p ||
          !g->hasAllConstantIndices() || !g->accumulateConstantOffset(dl, n) ||
          n != off + j || !join || windows.contains(join) ||
          !llvm::hasSingleElement(join->phis()))
        return nullptr;
      auto *phi = &*join->phis().begin();
      if (phi->getIncomingValueForBlock(out) != g || (result && result != phi))
        return nullptr;
      result = phi;
      bb = br->getSuccessor(pred == CmpInst::ICMP_NE);
    }
    return result;
  }
  // The fast edge skips only local temporaries. A failed probe falls
  // through to the original chain, which identifies the first mismatch.
  void probe(BasicBlock *start, V p, V q, unsigned aoff, unsigned boff,
             ScanRule rule, bool safe, BasicBlock *targetBlock) {
    auto *limit = tailTest(targetBlock, p, q, aoff, boff, rule);
    unsigned targetLabel = label.at(targetBlock);
    unsigned n = rule.bytes;
    int u = dest(p, -1), v = dest(q, -1);
    if (u < 0 || v < 0 || rule.combine != Instruction::Or)
      return;
    auto *result = x && limit && n == 8
                       ? exitPointer(start, p, aoff, rule.lanes)
                       : nullptr;
    unsigned slow = fresh(), mismatch = result ? fresh() : slow;
    // RV64 uses naturally aligned loads only. Alignment also implies
    // containment within one page because the sizes divide 4096.
    if (!x) {
      offset(args[0], u, aoff);
      offset(args[1], v, boff);
      u = args[0];
      v = args[1];
      aoff = boff = 0;
    }
    if (r) {
      require(alu(4, tmp, u, v), "scan pointer union");
      word(0x7013 | (tmp << 7) | (tmp << 15) | ((n - 1) << 20)); // andi
      word(0x463 | (tmp << 15)); // beq tmp, zero, +8
      jump(slow);
    } else if (!safe) {
      // Check each address on x86. Combining the offsets rejects too
      // many pairs close to neither boundary in the codec trace.
      if (x) {
        for (auto [reg, disp] : {std::pair{u, aoff}, std::pair{v, boff}}) {
          offset(ret, reg, disp);
          byte(0x25);
          word(4095);
          byte(0x3d);
          word(4096 - n);
          jump(slow, 7);
        }
      } else {
        require(alu(4, tmp, u, v), "scan pointer union");
        extend(tmp, 12);
        word(0xf100001f | ((4096 - n) << 10) | (tmp << 5));
        jump(slow, 8); // hi
      }
    }
    if (x) {
      access(false, n * 8, ret, u, aoff);
      if (n == 2)
        byte(0x66);
      rex(ret, v, n == 8);
      static_assert(mismatchOp == Instruction::Sub ||
                    mismatchOp == Instruction::Xor);
      byte(result ? (mismatchOp == Instruction::Sub ? 0x2b : 0x33) : 0x3b);
      mem(ret, v, boff);
      jump(limit ? mismatch : targetLabel, limit ? 5 : 4);
    } else {
      access(false, n * 8, tmp, u);
      access(false, n * 8, addr, v);
      if (a) {
        word(0xeb00001f | (tmp << 5) | (addr << 16));
        jump(limit ? slow : targetLabel, limit ? 1 : 0);
      } else {
        word((limit ? 0x463 : 0x1463) | (tmp << 15) | (addr << 20));
        jump(limit ? slow : targetLabel);
      }
    }
    if (limit) {
      auto *br = targetBlock->getTerminator();
      for (auto &i : *targetBlock)
        if (isa<BinaryOperator, GetElementPtrInst>(i)) {
          instruction(i);
          --ops;
        }
      if (copiesNeeded(targetBlock, br->getSuccessor(0))) {
        unsigned exit = fresh();
        condition(limit, exit, true);
        edge(targetBlock, br->getSuccessor(0));
        bind(exit);
      } else
        condition(limit, label.at(br->getSuccessor(0)));
      edge(targetBlock, br->getSuccessor(1));
      ++scanLatches;
    }
    if (result) {
      bind(mismatch);
      rex(ret, ret);
      byte(15);
      byte(0xbc);
      mod(ret, ret); // bsf, nonzero
      shift(ret, ret, mismatchShift, 1);
      byte(0x83);
      mod(7, ret);
      byte(rule.lanes);
      jump(targetLabel, 3); // last byte still needs latch updates
      rex(ret, u, true, false, ret);
      byte(0x8d);
      mem(ret, u, aoff, ret);
      home(result, ret, true);
      jump(label.at(result->getParent()));
      ++firstDiffs;
    }
    bind(slow);
    ++wide;
    guarded += !safe;
  }
  bool pageReads = false;
  unsigned wide = 0, guarded = 0;
  struct Lane {
    Value *base[2];
    uint64_t offset[2];
  };
  // Accept just two ordinary byte reads and their local address calculations.
  // No other definition may escape a block bypassed by the word test.
  BasicBlock *lane(BasicBlock *bb, Lane &out) {
    auto *br = bb->getTerminator();
    if (StringRef(br->getOpcodeName()) != "br" || br->getNumSuccessors() != 2)
      return nullptr;
    auto *cmp = dyn_cast<ICmpInst>(br->getOperand(0));
    if (!cmp || cmp->getParent() != bb || !cmp->isEquality() ||
        !cmp->hasOneUse())
      return nullptr;
    for (int j = 0; j < 2; ++j) {
      auto *l = dyn_cast<LoadInst>(cmp->getOperand(j));
      if (!l || l->getParent() != bb || !l->isSimple() ||
          !l->getType()->isIntegerTy(8) || !l->hasOneUse() ||
          l->getPointerAddressSpace())
        return nullptr;
      auto *ptr = l->getPointerOperand();
      out.offset[j] = 0;
      if (auto *g = dyn_cast<GetElementPtrInst>(ptr);
          g && g->getParent() == bb) {
        APInt n(64, 0);
        if (!g->hasAllConstantIndices() ||
            !g->accumulateConstantOffset(dl, n) || !g->hasOneUse() ||
            n.ugt(4095))
          return nullptr;
        out.offset[j] = n.getZExtValue();
        ptr = g->getPointerOperand();
      }
      out.base[j] = ptr;
    }
    for (auto &i : *bb) {
      if (&i == br || &i == cmp || isa<PHINode>(i))
        continue;
      if (isa<LoadInst>(i) && i.hasOneUse() && *i.user_begin() == cmp)
        continue;
      if (isa<GetElementPtrInst>(i) && i.hasOneUse()) {
        auto *l = dyn_cast<LoadInst>(*i.user_begin());
        if (l && l->getParent() == bb && l->hasOneUse() &&
            *l->user_begin() == cmp)
          continue;
      }
      return nullptr;
    }
    return br->getSuccessor(cmp->getPredicate() == CmpInst::ICMP_NE);
  }
  // Infer lower bounds on readable bytes at entry, before any caller
  // has been rewritten. Only direct, closed sets of calls qualify.
  DenseMap<V, uint64_t> inherited;
  uint64_t extent(V v) const {
    if (auto *a = dyn_cast<Argument>(v))
      return std::max(a->getDereferenceableBytes(), inherited.lookup(a));
    if (auto *a = dyn_cast<AllocaInst>(v); a && a->isStaticAlloca()) {
      auto size = a->getAllocationSize(dl);
      if (size && !size->isScalable())
        return size->getFixedValue();
    }
    return 0;
  }
  uint64_t actual(CallInst &call, unsigned index) const {
    uint64_t known = call.getParamDereferenceableBytes(index);
    // Keep entry facts only up to the first call, including lifetime
    // intrinsics. Later sites can still supply their own attributes.
    auto *bb = call.getParent();
    if (bb != &call.getFunction()->getEntryBlock())
      return known;
    V v = call.getArgOperand(index);
    APInt offset(64, 0);
    if (auto *g = dyn_cast<GetElementPtrInst>(v)) {
      if (g->getPointerAddressSpace() || !g->hasAllConstantIndices() ||
          !g->accumulateConstantOffset(dl, offset) || offset.isNegative())
        return known;
      v = g->getPointerOperand();
    }
    uint64_t n = extent(v);
    if (n <= offset.getZExtValue())
      return known;
    for (auto &i : *bb) {
      if (&i == &call)
        break;
      if (isa<CallBase>(i))
        return known;
    }
    return std::max(known, n - offset.getZExtValue());
  }
  void infer(Module &m) {
    if (dl.getIndexSizeInBits(0) != 64)
      return;
    SmallVector<Argument *, 16> pending;
    for (auto &f : m)
      if (f.hasLocalLinkage() && !f.isDeclaration() && !f.use_empty())
        for (auto &a : f.args())
          if (a.getType()->isPointerTy() &&
              !a.getType()->getPointerAddressSpace())
            pending.push_back(&a);
    // Simultaneous rounds make the depth budget independent of function
    // order. Unknown, escaping or recursive inputs cannot seed a proof.
    for (unsigned round = 0; round < 4; ++round) {
      SmallVector<std::pair<V, uint64_t>, 16> changes;
      for (auto *a : pending) {
        auto *f = a->getParent();
        uint64_t common = UINT64_MAX;
        for (auto &u : f->uses()) {
          auto *call = dyn_cast<CallInst>(u.getUser());
          if (!call || !call->isCallee(&u) ||
              call->getFunctionType() != f->getFunctionType()) {
            common = 0;
            break;
          }
          common = std::min(common, actual(*call, a->getArgNo()));
          if (!common)
            break;
        }
        if (common > extent(a))
          changes.push_back({a, common});
      }
      if (changes.empty())
        break;
      for (auto [arg, n] : changes)
        inherited[arg] = n;
    }
  }
  // A taken latch edge implies next < bound. Compute the largest
  // reachable counter, including the unconditional first iteration.
  // Return bytes remaining at the worst header visit for one operand.
  uint64_t readable(BasicBlock *header, V base) {
    if (header == &header->getParent()->getEntryBlock()) {
      return extent(base);
    }
    auto *loop = loopFor(header);
    auto *pre = loop->getLoopPreheader(), *latch = loop->getLoopLatch();
    if (!pre || !latch)
      return 0;
    auto *br = latch->getTerminator();
    if (StringRef(br->getOpcodeName()) != "br" || br->getNumSuccessors() != 2 ||
        br->getSuccessor(0) != header || br->getSuccessor(1) == header)
      return 0;
    V guard = br->getOperand(0);
    if (auto *s = dyn_cast<SelectInst>(guard)) {
      auto *no = dyn_cast<ConstantInt>(s->getFalseValue());
      if (!no || !no->isZero())
        return 0;
      guard = s->getTrueValue();
    }
    auto *cmp = dyn_cast<ICmpInst>(guard);
    if (!cmp || cmp->getPredicate() != CmpInst::ICMP_ULT ||
        !cmp->getOperand(0)->getType()->isIntegerTy(64))
      return 0;
    auto *next = dyn_cast<BinaryOperator>(cmp->getOperand(0));
    if (!next || next->getOpcode() != Instruction::Add ||
        next->getParent() != latch)
      return 0;
    auto *iv = dyn_cast<PHINode>(next->getOperand(0));
    auto *step = dyn_cast<ConstantInt>(next->getOperand(1));
    if (!iv || iv->getParent() != header || iv->getNumIncomingValues() != 2 ||
        iv->getIncomingValueForBlock(latch) != next || !step ||
        step->isZero() || step->isNegative())
      return 0;
    auto *seed = dyn_cast<ConstantInt>(iv->getIncomingValueForBlock(pre));
    if (!seed)
      return 0;
    auto *bound = dyn_cast<ConstantInt>(cmp->getOperand(1));
    if (!bound) {
      // A unique incoming edge to the preheader dominates the loop.
      auto *arg = dyn_cast<Argument>(cmp->getOperand(1));
      auto *pred = pre->getSinglePredecessor();
      if (!arg || !arg->hasAttribute(Attribute::NoUndef) || !pred)
        return 0;
      auto *test = pred->getTerminator();
      if (StringRef(test->getOpcodeName()) != "br" ||
          test->getNumSuccessors() != 2 || test->getSuccessor(0) != pre)
        return 0;
      auto *check = dyn_cast<ICmpInst>(test->getOperand(0));
      if (!check || check->getPredicate() != CmpInst::ICMP_ULE ||
          check->getOperand(0) != arg)
        return 0;
      bound = dyn_cast<ConstantInt>(check->getOperand(1));
      if (!bound)
        return 0;
    }
    uint64_t begin = seed->getZExtValue(), stride = step->getZExtValue(),
             limit = bound->getZExtValue();
    uint64_t distance =
        limit > begin ? ((limit - begin - 1) / stride) * stride : 0;
    if (begin + distance > UINT64_MAX - stride)
      return 0;
    auto *ptr = dyn_cast<PHINode>(base);
    if (!ptr || ptr->getParent() != header || ptr->getNumIncomingValues() != 2)
      return 0;
    auto *inc =
        dyn_cast<GetElementPtrInst>(ptr->getIncomingValueForBlock(latch));
    APInt delta(64, 0);
    if (!inc || inc->getPointerOperand() != ptr ||
        !inc->hasAllConstantIndices() ||
        !inc->accumulateConstantOffset(dl, delta) || delta != stride)
      return 0;
    V origin = ptr->getIncomingValueForBlock(pre);
    APInt offset(64, 0);
    if (auto *g = dyn_cast<GetElementPtrInst>(origin)) {
      if (!g->hasAllConstantIndices() ||
          !g->accumulateConstantOffset(dl, offset) || offset.isNegative())
        return 0;
      origin = g->getPointerOperand();
    }
    uint64_t size = extent(origin);
    if (size < distance || size - distance <= offset.getZExtValue())
      return 0;
    // Do not carry entry facts across frees or lifetime changes.
    if (hasCalls)
      return 0;
    return size - distance - offset.getZExtValue();
  }
  void scan(BasicBlock *start) {
    Lane first;
    auto *bb = start;
    BasicBlock *after[9] = {};
    unsigned count = 0;
    for (; count < 8;) {
      Lane cur;
      auto *next = lane(bb, cur);
      if (reloads.contains(bb) || fill.contains(bb) || windows.contains(bb) ||
          !next || next == start || !next->phis().empty() || next->getSinglePredecessor() != bb)
        break;
      if (count == 0)
        first = cur;
      else {
        bool same = true;
        for (int j = 0; j < 2; ++j)
          same &= cur.base[j] == first.base[j] &&
                  cur.offset[j] == first.offset[j] + count;
        if (!same)
          break;
      }
      after[++count] = next;
      bb = next;
    }
    if (count < 2)
      return;
    uint64_t left = readable(start, first.base[0]),
             right = readable(start, first.base[1]);
    for (auto rule : scanRules) {
      if (rule.lanes > count)
        continue;
      bool safe = left >= first.offset[0] + rule.bytes &&
                  right >= first.offset[1] + rule.bytes;
      if (!safe && (!pageReads || rule.lanes < 4))
        continue;
      probe(start, first.base[0], first.base[1], first.offset[0],
            first.offset[1], rule, safe, after[rule.lanes]);
      break;
    }
  }
  bool usesFP = false;
  bool useRegional = true, regionalRewrite = true;
  unsigned regionalLeaves = 0, regionalCuts = 0, regionalSavings = 0;

  // Fast leaf allocation. All inputs stay live in ABI registers until
  // the last operation. A failed allocation emits no partial function.
  bool simpleRegion(Function &f, bool rewrite) {
    if (f.size() != 1 || f.isVarArg() || f.arg_size() > 8 ||
        !f.getReturnType()->isIntegerTy(64))
      return false;
    for (auto &arg : f.args())
      if (!arg.getType()->isIntegerTy(64))
        return false;
    auto &bb = f.getEntryBlock();
    auto *ret = dyn_cast<ReturnInst>(bb.getTerminator());
    if (!ret || bb.size() < 3 || bb.size() > RVRegion::limit + 1)
      return false;
    RVRegion g;
    for (auto &i : bb)
      if (&i != ret && (!RVRegion::eligible(i) || !g.append(i, rewrite)))
        return false;
    if (ret->getReturnValue() != g.values[RVRegion::inputs + g.length - 1])
      return false;
    g.result = g.rows[RVRegion::inputs + g.length - 1].plan;
    // Local improvements can duplicate work across shared users.
    if (rewrite && std::popcount(g.nodes[g.result].mask) > int(g.length))
      return simpleRegion(f, false);
    unsigned reg[64], uses[64] = {};
    for (unsigned i = 0; i < g.leaves; ++i)
      reg[i] = 10 + cast<Argument>(g.values[i])->getArgNo();
    uint64_t mask = g.nodes[g.result].mask;
    for (uint64_t m = mask; m; m &= m - 1) {
      auto &node = g.nodes[std::countr_zero(m)];
      ++uses[node.a];
      ++uses[node.b];
    }
    unsigned free = (7u << 5) | (15u << 28);
    for (uint64_t m = mask; m; m &= m - 1) {
      unsigned i = std::countr_zero(m);
      auto &node = g.nodes[i];
      for (unsigned v : {node.a, node.b})
        if (!--uses[v] && v >= RVRegion::inputs)
          free |= 1u << reg[v];
      if (i != g.result && !free)
        return rewrite && simpleRegion(f, false);
      reg[i] = i == g.result ? 10 : std::countr_zero(free);
      free &= ~(1u << reg[i]);
    }
    global(f, 16);
    for (uint64_t m = mask; m; m &= m - 1) {
      unsigned i = std::countr_zero(m);
      auto &node = g.nodes[i];
      word(regionalOps[node.op].bits | reg[i] << 7 | reg[node.a] << 15 | reg[node.b] << 20);
    }
    mov(10, reg[g.result]);
    word(0x8067);
    finish(symbol(&f));
    ++regionalLeaves;
    regionalSavings += g.saved();
    ops += g.length + 1;
    return true;
  }

  bool useDemand = true;
  unsigned demandRegions = 0, demandJoins = 0, demandSteps = 0,
           demandRestores = 0, demandLoads = 0;

  bool demandSource(Instruction *i) const {
    // A fused memory predicate pays no separate extension cost.
    if (auto *l = dyn_cast<LoadInst>(i))
      return l->isSimple() && !(x && cmpLoad(l));
    return r && useMixed && mixedProducer(*i, true).bits;
  }

  // Grow a tree of constant-operand consumers. Each edge has one variable
  // input, so it cannot reconverge or introduce another poison dependency.
  void demandRegion(Instruction *root, int j) {
    auto price = demandCost[machine()][j];
    auto *phi = dyn_cast<PHINode>(root);
    int gain = 0;
    auto source = [&](Instruction *i) {
      if (!demandSource(i))
        return false;
      if (isa<LoadInst>(i))
        gain += int(reloadCost[machine()]) - int(price.read);
      return true;
    };
    if (phi) {
      if (phi->getNumIncomingValues() > 8)
        return;
      bool producer = false;
      for (Value *v : phi->incoming_values()) {
        if (isa<ConstantInt>(v))
          continue;
        auto *i = dyn_cast<Instruction>(v);
        if (!i || !i->hasOneUse() || !source(i))
          return;
        producer = true;
      }
      if (!producer)
        return;
    } else if (!source(root))
      return;

    struct Edge {
      Instruction *user;
      unsigned parent;
      int literal;
    };
    SmallVector<Edge, 16> plan{{root, 0, -1}};
    for (unsigned k = 0; k < plan.size(); ++k) {
      auto *v = plan[k].user;
      if (k && !isa<BinaryOperator>(v))
        continue;
      for (auto *u : v->users()) {
        auto *i = dyn_cast<Instruction>(u);
        if (!i || plan.size() >= 16)
          return;
        int literal = -1;
        if (isa<SExtInst>(i) && i->getType()->isIntegerTy(64))
          gain += price.sign;
        else if (isa<ZExtInst>(i))
          gain -= int(price.zero);
        else if (auto *g = dyn_cast<GetElementPtrInst>(i)) {
          if (g->getNumIndices() != 1 || !g->getType()->isPointerTy() ||
              g->getPointerAddressSpace() || dl.getIndexSizeInBits(0) != 64)
            return;
          gain += price.sign;
        } else if (auto *st = dyn_cast<StoreInst>(i)) {
          if (!st->isSimple() || st->getValueOperand() != v)
            return;
        } else if (isa<TruncInst>(i)) {
          // A narrower slice observes only the preserved low bits.
        } else {
          auto *cmp = dyn_cast<ICmpInst>(i);
          int op = cmp ? int(mixedCmp + cmp->getPredicate() - CmpInst::ICMP_EQ)
                       : mixedOp(i->getOpcode());
          if (op < 0 || i->getOperand(0) != v || !isa<ConstantInt>(i->getOperand(1)))
            return;
          unsigned bit = 1u << op;
          if (demandMasks[j][0] & bit)
            literal = 0;
          else if (demandMasks[j][1] & bit)
            literal = 1;
          else
            return;
          if (cmp && cmp->isSigned() && !(x && j == 2))
            gain += price.sign;
        }
        plan.push_back({i, k, literal});
      }
    }
    if (gain <= 0)
      return;
    auto *wide = Type::getInt64Ty(root->getContext());
    auto lift = [&](Value *v) -> Value * {
      if (auto *c = dyn_cast<ConstantInt>(v))
        return ConstantInt::get(wide, c->getValue().sext(64));
      IRBuilder<NoFolder> b(cast<Instruction>(v)->getNextNode());
      return b.CreateSExt(v, wide);
    };
    SmallVector<Value *, 16> values(plan.size());
    if (phi) {
      IRBuilder<NoFolder> b(phi);
      auto *next = b.CreatePHI(wide, phi->getNumIncomingValues());
      for (unsigned n = 0; n < phi->getNumIncomingValues(); ++n)
        next->addIncoming(lift(phi->getIncomingValue(n)), phi->getIncomingBlock(n));
      values[0] = next;
      ++demandJoins;
    } else
      values[0] = lift(root);
    for (unsigned k = 1; k < plan.size(); ++k) {
      auto [i, parent, literal] = plan[k];
      auto *v = values[parent];
      IRBuilder<NoFolder> b(i);
      if (literal >= 0) {
        auto n = cast<ConstantInt>(i->getOperand(1))->getValue();
        auto *rhs = ConstantInt::get(wide, literal ? n.zext(64) : n.sext(64));
        if (auto *cmp = dyn_cast<ICmpInst>(i)) {
          cmp->setOperand(0, v);
          cmp->setOperand(1, rhs);
        } else {
          values[k] = b.CreateBinOp(cast<BinaryOperator>(i)->getOpcode(), v, rhs);
          ++demandSteps;
        }
      } else if (isa<SExtInst>(i))
        i->replaceAllUsesWith(v);
      else if (isa<GetElementPtrInst>(i))
        i->setOperand(1, v);
      else if (isa<TruncInst>(i))
        i->setOperand(0, v);
      else {
        i->setOperand(0, b.CreateTrunc(v, root->getType()));
        demandRestores += isa<ZExtInst>(i);
      }
    }
    for (unsigned k = plan.size(); --k;)
      if (isa<BinaryOperator, SExtInst>(plan[k].user))
        plan[k].user->eraseFromParent();
    if (phi)
      phi->eraseFromParent();
    ++demandRegions;
  }

#include "llvm_compat_match.h"

  // Only observers credited by demandRegion can give a positive score.
  // Walk backwards through constant transfers instead of keeping a weak
  // handle for every narrow definition. Sharing may have forwarded loads,
  // so inspect the current operands after that traversal.
  void demandRegionsIn(ArrayRef<Instruction *> observers) {
    SmallVector<WeakVH, 16> roots, exits;
    SmallPtrSet<Instruction *, 16> queued;
    for (auto *i : observers) {
      auto *g = dyn_cast<GetElementPtrInst>(i);
      if (g && g->getNumIndices() != 1)
        continue;
      auto *v = dyn_cast<Instruction>(i->getOperand(g ? 1 : 0));
      if (!v)
        continue;
      int j = mixIndex(v->getType());
      if (j < 0 || j >= 3)
        continue;
      if (useCompat && !(x && j == 2) &&
          (isa<PHINode>(v) || mixedOp(v->getOpcode()) >= 0) &&
          ((isa<StoreInst>(i) && cast<StoreInst>(i)->isSimple()) ||
           (isa<ZExtInst, SExtInst>(i) && i->getType()->isIntegerTy(64))))
        exits.emplace_back(i);
      if (!useDemand || isa<StoreInst, ZExtInst>(i))
        continue;
      if (auto *cmp = dyn_cast<ICmpInst>(i);
          cmp && (!cmp->isSigned() || (x && j == 2) || !isa<ConstantInt>(cmp->getOperand(1))))
        continue;
      for (unsigned depth = 0; v && depth < 16; ++depth) {
        if ((isa<PHINode, LoadInst>(v) || (r && isa<TruncInst, BinaryOperator>(v))) &&
            !(v->hasOneUse() && isa<SExtInst>(*v->user_begin())) &&
            (isa<PHINode>(v) || demandSource(v)) && queued.insert(v).second)
          roots.emplace_back(v);
        int op = mixedOp(v->getOpcode());
        if (op < 0 || !((demandMasks[j][0] | demandMasks[j][1]) & (1u << op)) ||
            !isa<ConstantInt>(v->getOperand(1)))
          break;
        v = dyn_cast<Instruction>(v->getOperand(0));
      }
    }
    for (Value *v : roots)
      if (v)
        demandRegion(cast<Instruction>(v), mixIndex(v->getType()));
    for (Value *v : exits)
      if (v)
        compatibleRegion(cast<Instruction>(v));
  }

  bool usePartial = true;
  unsigned multiCuts = 0, sharedResults = 0, partialOutputs = 0;

  void partialRegions(Function &f) {
    for (auto &bb : f) {
      for (unsigned width : {32u, 64u}) {
        auto it = bb.begin();
        while (it != bb.end()) {
          RVPartial g;
          while (it != bb.end() && g.length < RVRegion::limit) {
            auto &i = *it;
            if (i.getType()->isIntegerTy(width) && regionalOp(i.getOpcode()) >= 0 &&
                !i.use_empty() && !g.append(i, true, true)) {
              // Retry with fresh input slots, or skip an unsupported leaf.
              if (g.length)
                break;
            }
            ++it;
          }
          if (g.length < 2)
            continue;
          if (unsigned saved = g.replaceOutputs()) {
            ++regionalCuts;
            regionalSavings += saved;
            multiCuts += g.live > 1;
            partialOutputs += g.live;
            sharedResults += g.reused;
          }
        }
      }
    }
  }

  void internalRegions(Function &f) {
    for (auto &bb : f)
      for (auto it = bb.begin(); it != bb.end();) {
        if (!RVRegion::eligible(*it)) {
          ++it;
          continue;
        }
        RVRegion g;
        while (it != bb.end() && g.length < RVRegion::limit && RVRegion::eligible(*it)) {
          auto &i = *it++;
          if (!g.append(i, true))
            break;
        }
        if (g.length < 2)
          continue;
        g.result = g.rows[RVRegion::inputs + g.length - 1].plan;
        if (g.replace()) {
          ++regionalCuts;
          regionalSavings += g.saved();
        }
      }
  }

  void priceAllocation(Function &f, int &bytes, unsigned count) {
    ++priced;
    AllocationPrice trial;
    auto stats = std::tie(addresses, splitCalls, jointTies, weightedTies, loopHomes,
                          coalesced, localReuses, earlyWrites, localSpills, fusedFields,
                          fieldGroups, fieldSplits, sharedSplits, strideUses, indexed, sharedBases);
    auto savedStats = std::apply([](auto... xs) { return std::tuple{xs...}; }, stats);
    replayOrder(true);
    allocate(f, bytes, count, &trial);
    replayOrder(false);
    stats = savedStats;
    slot.clear();
    auto flags = std::move(jointOps);
    auto colors = std::move(loopColors);
    jointOps.clear();
    loopColors.clear();
    allocate(f, bytes, count, &trial, true);
    if (!trial.winner)
      return;
    ++accepted;
    stats = savedStats;
    slot.clear();
    jointOps = std::move(flags);
    loopColors = std::move(colors);
    replayOrder(true);
    allocate(f, bytes, count);
  }

  bool useGuards = false;
  unsigned guards = 0, guardedReads = 0;

  // Lower two comparisons straight to conditional edges. A register
  // holding the first result can otherwise survive an entire loop.
  void splitGuards(Function &f) {
    for (auto &bb : make_early_inc_range(f)) {
#if LLVM_VERSION_MAJOR >= 23
      auto *br = dyn_cast<CondBrInst>(bb.getTerminator());
      if (!br)
        continue;
#else
      auto *br = dyn_cast<BranchInst>(bb.getTerminator());
      if (!br || br->isUnconditional())
        continue;
#endif
      auto *logic = dyn_cast<BinaryOperator>(br->getCondition());
      if (!logic || !logic->hasOneUse() || logic->getNextNode() != br)
        continue;
      auto *yes = br->getSuccessor(0), *no = br->getSuccessor(1);
      if (yes == no || yes == &bb || no == &bb)
        continue;
      auto *cmp = dyn_cast_or_null<ICmpInst>(logic->getPrevNode());
      if (!cmp || !cmp->hasOneUse())
        continue;
      unsigned side = logic->getOperand(1) == cmp ? 1 : 0;
      if (logic->getOperand(side) != cmp)
        continue;
      auto *left = dyn_cast<ICmpInst>(logic->getOperand(1 - side));
      if (!left)
        continue;
      int stop = earlyExit(logic->getOpcode(), left->hasOneUse());
      if (stop < 0)
        continue;

      auto *next = BasicBlock::Create(f.getContext(), "", &f, bb.getNextNode());
      // Only take a contiguous suffix of ordinary reads consumed by
      // this one comparison. Move them in their original order.
      while (auto *ld = dyn_cast_or_null<LoadInst>(cmp->getPrevNode())) {
        if (!ld->isSimple() || !ld->hasOneUse() || *ld->user_begin() != cmp)
          break;
        ld->moveBefore(*next, next->begin());
        ++guardedReads;
      }
      cmp->moveBefore(*next, next->end());
      IRBuilder<NoFolder>(next).CreateCondBr(cmp, yes, no);

      // The early exit gains a predecessor. Only the second comparison
      // reaches the other successor, so replace its old predecessor.
      for (auto &p : (stop ? yes : no)->phis())
        p.addIncoming(p.getIncomingValueForBlock(&bb), next);
      for (auto &p : (stop ? no : yes)->phis())
        p.setIncomingBlock(p.getBasicBlockIndex(&bb), next);
      br->setCondition(left);
      br->setSuccessor(stop ? 1 : 0, next);
      br->setMetadata(LLVMContext::MD_prof, nullptr);
      logic->eraseFromParent();
      ++guards;
    }
  }

  bool privateFields = false, deferLoads = false;
  unsigned deadWrites = 0, delayedReads = 0;
  void function(Function &f) {
    if (x && bitMode == 4)
      enableCounts(f);
    if (joint == Hot && loopReport)
      loopColors.clear();
    values.end = postEnd = stackEnd = SIZE_MAX;
    auto begin = layoutStart();
    require(!f.isVarArg() || f.arg_size() <= args.size(),
            "too many fixed arguments");
    require(!f.hasFnAttribute(Attribute::StrictFP), "unsupported strict FP");

    require((f.getCallingConv() == CallingConv::C ||
             (f.hasLocalLinkage() && f.getCallingConv() == CallingConv::Fast)),
            "unsupported function ABI");
    if (r && useRegional) {
      if (simpleRegion(f, regionalRewrite))
        return;
      if (regionalRewrite) {
        if (usePartial)
          partialRegions(f);
        else
          internalRegions(f);
      }
    }
    if (useGuards)
      splitGuards(f);
    if (privateFields) {
      SmallPtrSet<StoreInst *, 32> local;
      deadWrites += discardPrivateFields(f, dl, local);
      if (deferLoads && !local.empty())
        delayedReads += delayPrivateReads(f, local);
    }
    loops.optimize(f, saved.size(), x, useSSA, [&](ArrayRef<Instruction *> observers) {
      if (useSSA)
        demandRegionsIn(observers);
    });
    combineComparisons(f);
    if (bitMode)
      bitRegions(f);
#ifdef FIAT_PLACEMENT_BENCH
    if (x && sinkPolicy)
      sinkWindows(f);
#endif
    if (loopUpdates)
      planUpdates(f);
    planJoint(f);
    slot.clear();
    storage.clear();
    label.clear();
    int bytes = 0;
    usesFP = fp(f.getReturnType());
    for (auto &arg : f.args())
      usesFP |= fp(arg.getType());
    unsigned count = f.arg_size();
    indices.clear();
    hasGraphs = false;
    SmallVector<V, 4> pairValues;
    for (auto &bb : f) {
      label[&bb] = fresh();
      for (auto &i : bb) {
        ++count;
        usesFP |= fp(i.getType()) || isa<FCmpInst, FPToSIInst>(i);
        if (i.getType()->isAggregateType() &&
            !(isa<CallInst>(i) && cast<CallInst>(i).isInlineAsm())) {
          require(isa<InsertValueInst, CallInst>(i) && pairType(i.getType()),
                  "unsupported aggregate");
          pairValues.push_back(&i);
        }
        if (auto *g = dyn_cast<GetElementPtrInst>(&i))
          planIndex(*g);
        if (auto *c = dyn_cast<CallInst>(&i))
          if (!c->isInlineAsm() && !c->getIntrinsicID())
            bytes = std::max(bytes, outgoing(*c, false));
      }
    }

    if (usesFP || (f.isVarArg() && !r))
      require(!f.hasFnAttribute(Attribute::NoImplicitFloat), "FP disabled");
    highLane.clear();
    returnBuffer = -1;
    for (auto &arg : f.args()) {
      if (pairType(arg.getType())) {
        highLane[&arg] = bytes;
        bytes += 8;
      }
      if (x && arg.hasStructRetAttr()) {
        returnBuffer = bytes;
        bytes += 8;
      }
    }
    for (V value : pairValues) {
      highLane[value] = bytes;
      bytes += 8;
    }
    auto order = layout(f);
    if (pricePaths && !loopColors.empty())
      priceAllocation(f, bytes, count);
    else
      allocate(f, bytes, count);
    planStreams();
    LoopRewrites::groupCycles(order, loops.cycleOrder, 6);
    for (auto &bb : f)
      for (auto &i : bb)
        if (!i.getType()->isVoidTy()) {
          if (auto *al = dyn_cast<AllocaInst>(&i)) {
            auto n = al->getAllocationSize(dl);
            require(al->isStaticAlloca() && n && *n <= 1 << 24 &&
                        al->getAlign().value() <= 16,
                    "unsupported alloca");
            bytes = alignTo(bytes, 16);
            storage[al] = bytes;
            bytes += alignTo(n->getFixedValue(), 8);
          }
        }
    if (x) {
      if (f.isVarArg()) {
        vaBase = alignTo(bytes, 16);
        bytes = vaBase + 176;
      }
      bytes += 8 * used;
      frame = bytes || hasCalls ? alignTo(bytes + 8, 16) - 8 : 0;
    } else {
      frame = alignTo(bytes + (hasCalls ? 8 : 0), 16);
      linkSlot = frame - 8;
      if (f.isVarArg()) {
        vaBase = frame;
        frame += r ? 64 : 192;
      }
    }
    global(f, 16);
    size_t functionStart = code.size();
    SmallVector<unsigned, 0> blockEnds;
#ifdef FIAT_PBQP_BENCH
    const bool traceSites = allocation_bench::traced(f);
    size_t origin = code.size();
    SmallVector<std::pair<unsigned, const char *>, 32> sites;
    auto mark = [&](const char *name) {
      if (traceSites) {
        unsigned label = fresh();
        postEnd = SIZE_MAX;
        locations[label] = code.size();
        sites.emplace_back(label, name);
      }
    };
    mark("entry");
#endif
    auto *framed = wrapEntry ? guardBeforeFrame(f) : nullptr;
    preserve(true);
    if (f.isVarArg())
      saveVarArgs(f);
    fpLanes[0] = fpLanes[1] = nullptr;
    incoming(f);
    stubs.clear();
    for (unsigned j = 0; j < order.size(); ++j) {
      auto &bb = *order[j];
#ifdef FIAT_PLACEMENT_BENCH
      previousBlock = j ? order[j - 1] : nullptr;
#endif
      if (j)
        fpLanes[0] = fpLanes[1] = nullptr;
      broadcast = nullptr;
      following = j + 1 < order.size() ? order[j + 1] : nullptr;
      if (x && !cold.contains(&bb) && !loops.info.empty() &&
          loops.info.isLoopHeader(&bb)) {
        if (useLayout)
          reserveLoop();
        else {
          // Padding executes only on entry. Keep the backedge at the first
          // instruction of the loop.
          unsigned pad = (-code.size()) & 15;
          while (pad >= 3) {
            byte(0x0f);
            byte(0x1f);
            byte(0);
            pad -= 3;
          }
          if (pad == 2)
            byte(0x66);
          if (pad)
            byte(0x90);
        }
      }
      bind(label.at(&bb));
      auto window = windows.find(&bb);
      if (window != windows.end())
        for (auto p : window->second) {
          if (p.entry)
            stack(saved[p.regIndex], p.stackSlot);
          slot[p.value] = -1 - p.regIndex;
        }
      auto *loop = loopFor(&bb);
      auto it = reloads.find(loop ? loop->getLoopPreheader() : nullptr);
      if (it != reloads.end())
        for (auto p : it->second)
          slot[p.value] = -1 - p.regIndex;
      cached = resident.lookup(&bb);
      if (!cached && !streams.contains(&bb) && dl.getIndexSizeInBits(0) == 64 &&
          (&bb == &f.getEntryBlock() ||
           (loop && loop->isInnermost() && loop->getHeader() == &bb)))
        scan(&bb);
      bool bypass = framed && &bb == &f.getEntryBlock();
      if (bypass)
        edge(&bb, framed, following == framed);
      for (auto pos = bypass ? bb.end() : bb.begin(); pos != bb.end(); ++pos) {
        auto &i = *pos;
        if (x && isa<BinaryOperator>(i)) {
          auto &z = cast<BinaryOperator>(i);
          auto *end = useOutputs ? emitOutputs(z) : nullptr;
          if (!end)
            end = emitRegion(z);
          if (end) {
            pos = end->getIterator();
            continue;
          }
        }
        if (i.isTerminator())
          if (auto q = reloads.find(&bb); q != reloads.end())
            for (auto p : q->second)
              stack(saved[p.regIndex], p.stackSlot);
#ifdef FIAT_PBQP_BENCH
        mark(i.getOpcodeName());
#endif
        // Expose extra homes only at their scheduled reads. Later uses
        // and deferred edges must see the original stack slot.
        auto *prev = early.empty() ? nullptr : i.getPrevNode();
        int reg = prev ? early.lookup(prev) : 0;
        if (!prefixUsers.empty())
          withPrefixes(i, prev, reg);
        else if (reg) {
          int old = location(prev);
          slot[prev] = reg;
          instruction(i);
          slot[prev] = old;
        } else
          instruction(i);
      }
      if (loopReport) {
        // A position marker, never a jump target or a folding barrier.
        blockEnds.push_back(fresh());
        locations[blockEnds.back()] = code.size();
      }
      cached = nullptr;
      if (window != windows.end())
        for (auto p : window->second)
          slot[p.value] = p.stackSlot;
      if (it != reloads.end())
        for (auto p : it->second)
          slot[p.value] = p.stackSlot;
    }
    // Deferred copies can use the original stack homes. Promotion only
    // caches immutable inputs, so the homes still hold the same values.
#ifdef FIAT_PBQP_BENCH
    mark("edge");
#endif
    for (auto stub : stubs) {
      bind(stub.id);
      edge(stub.from, stub.to);
    }
    compact(begin);
    finishLayout(begin);
    if (loopReport)
      for (unsigned j = 0; j < order.size(); ++j) {
        auto *bb = order[j];
        if (auto *l = loopFor(bb)) {
          bool planned = llvm::any_of(*bb, [&](auto &i) { return loopColors.contains(&i); });
          *loopReport << "BLOCK " << symbol(&f) << " "
                      << locations[label.at(bb)] - functionStart << " "
                      << locations[blockEnds[j]] - functionStart << " "
                      << l->getNumBlocks() << " " << unsigned(planned) << "\n";
        }
      }
#ifdef FIAT_PBQP_BENCH
    for (auto [label, name] : sites)
      errs() << "site " << f.getName() << " " << locations[label] - origin << " " << name << "\n";
#endif
    string s = symbol(&f);
    finish(s);
    if (hasTemps) {
      saved.resize(saved.size() - 3);
      hasTemps = false;
    }
  }
  // Prefetch has no lowering. Drop its private address computation before
  // planning folds and live ranges. A shared input becomes eligible only
  // when we remove its last use, even across multiple hints.
  static void discardPrefetch(Function &decl) {
    SmallVector<Instruction *, 16> dead;
    for (auto *user : decl.users())
      if (auto *c = dyn_cast<CallInst>(user))
        if (c->getCalledFunction() == &decl && !c->hasOperandBundles())
          dead.push_back(c);
    while (!dead.empty()) {
      auto *i = dead.pop_back_val();
      for (Use &u : i->operands()) {
        auto *v = dyn_cast<Instruction>(u.get());
        if (!v)
          continue;
        u.set(nullptr);
        if (!v->use_empty())
          continue;
        auto *load = dyn_cast<LoadInst>(v);
        if ((load && load->isSimple()) ||
            isa<GetElementPtrInst, BinaryOperator, CastInst, ICmpInst,
                SelectInst, FreezeInst>(v))
          dead.push_back(v);
      }
      i->eraseFromParent();
    }
  }

  bool useMachinePlans = true;
  unsigned machineHits = 0, machinePairs = 0, machineSaving = 0;
  // First step reads the allocated source. Subsequent steps can only
  // consume the destination. Flags are dead at ordinary ALU sites.
  bool literalPlan(unsigned op, unsigned w, uint64_t k, int dst, int src) {
    auto plan = machinePlan(op, w, k, dst == src);
    if (!plan.saving)
      return false;
    for (unsigned id : {plan.first, plan.second}) {
      if (!id)
        break;
      auto s = machineSteps[id];
      int reg = !s.kind ? s.field : s.kind == 2 ? src : dst;
      int rm = s.kind == 1 ? src : dst;
      rex(reg, rm, s.wide, true);
      if (s.opcode > 255)
        byte(s.opcode >> 8);
      byte(s.opcode & 255);
      mod(reg, rm);
      if (s.count)
        byte(s.count);
      src = dst;
    }
    ++machineHits;
    machinePairs += plan.second != 0;
    machineSaving += plan.saving;
    return true;
  }
  bool useObservers = true;
  unsigned observerPairs = 0, observerRemoved = 0, observerShared = 0;

  void shareObservers(BasicBlock &bb) {
    Observer window[8];
    unsigned seen = 0;
    for (auto &i : make_early_inc_range(bb)) {
      auto *op = dyn_cast<BinaryOperator>(&i);
      if (!op || !op->getType()->isIntegerTy(64) ||
          (!isa<BinaryOperator>(op->getOperand(0)) && !isa<BinaryOperator>(op->getOperand(1))))
        continue;
      Observer current{};
      if (!current.bind(*op))
        continue;
      unsigned saved = 0;
      for (unsigned j = 0; j < std::min(seen, 8u) && !saved; ++j)
        saved = current.pairWith(window[(seen - 1 - j) % 8], observerShared);
      if (saved) {
        ++observerPairs;
        observerRemoved += saved;
        seen = 0;
      } else
        window[seen++ % 8] = current;
    }
  }

  bool useGrammar = true, useParameters = true, useWidths = true;
  unsigned castHits = 0, castRemoved = 0;
  unsigned parameterHits = 0, parameterRemoved = 0, parameterGuards = 0;
  unsigned grammarHits = 0, grammarRemoved = 0;
  void emit(Module &m) {
    require(m.alias_empty() && m.ifunc_empty() &&
                m.getModuleInlineAsm().empty(),
            "unsupported module extensions");

    for (auto &g : m.globals())
      if (g.hasInitializer()) {
        require(!g.isThreadLocal() && !g.hasSection(), "unsupported global");
        global(g, std::max(g.getAlign().valueOrOne().value(),
                           dl.getABITypeAlign(g.getValueType()).value()));
        data(g.getInitializer());
        string s = symbol(&g);
        finish(s);
      }

    // Expand before computing loop and live-range information. LLVM
    // reduces the count modulo the lane width. A zero count returns
    // the primary lane and must never shift by the full width.
    for (auto &decl : m) {
      if (decl.getIntrinsicID() == Intrinsic::prefetch) {
        discardPrefetch(decl);
        continue;
      }
      bool right = decl.getIntrinsicID() == Intrinsic::fshr;
      if ((!right && decl.getIntrinsicID() != Intrinsic::fshl) ||
          !decl.getReturnType()->isIntegerTy())
        continue;
      unsigned bits = decl.getReturnType()->getIntegerBitWidth();
      for (auto *user : make_early_inc_range(decl.users())) {
        auto *call = dyn_cast<CallInst>(user);
        if (!call || call->getCalledFunction() != &decl || bits > 64 ||
            call->hasOperandBundles())
          continue;
        IRBuilder<NoFolder> b(call);
        Value *hi = call->getArgOperand(0), *lo = call->getArgOperand(1);
        Value *primary = right ? lo : hi, *result = primary;
        auto *amount = call->getArgOperand(2);
        if (auto *count = dyn_cast<ConstantInt>(amount)) {
          unsigned n = count->getZExtValue() % bits;
          if (n) {
            unsigned left = right ? bits - n : n;
            auto *upper = b.CreateShl(hi, left);
            auto *lower = b.CreateLShr(lo, bits - left);
            result = b.CreateOr(upper, lower);
          }
        } else {
          if (bits != 8 && bits != 16 && bits != 32 && bits != 64)
            continue;
          // Both complementary counts are reduced before either shift.
          // At zero the two counts coincide, so ignore the other lane.
          auto *n = b.CreateAnd(amount, bits - 1);
          auto *other = b.CreateAnd(b.CreateNeg(n), bits - 1);
          auto *upper = b.CreateShl(hi, right ? other : n);
          auto *lower = b.CreateLShr(lo, right ? n : other);
          auto *zero = b.CreateICmpEQ(n, ConstantInt::get(n->getType(), 0));
          result = b.CreateSelect(zero, primary, b.CreateOr(upper, lower));
        }
        call->replaceAllUsesWith(result);
        call->eraseFromParent();
      }
    }
    for (auto &f : m)
      if (!f.isDeclaration()) {
        splitCopies(f);
        expandScalars(f);
        if (x && useWidths && useGrammar)
          for (auto &bb : f)
            for (auto &i : make_early_inc_range(bb))
              if (unsigned saved = castCut(i)) {
                ++castHits;
                castRemoved += saved;
              }
        if (x && useObservers)
          for (auto &bb : f)
            shareObservers(bb);
        if (x && useParameters)
          for (auto &bb : f)
            for (auto &i : make_early_inc_range(bb))
              if (auto *op = dyn_cast<BinaryOperator>(&i)) {
                ParameterCut cut;
                if (unsigned saved = cut.reduce(*op, useWidths)) {
                  ++parameterHits;
                  parameterRemoved += saved;
                  parameterGuards += cut.guards;
                }
              }
        if (x && useGrammar)
          for (auto &bb : f)
            for (auto &i : make_early_inc_range(bb))
              if (auto *op = dyn_cast<BinaryOperator>(&i))
                if (unsigned removed = GrammarCut().reduce(*op, useWidths)) {
                  ++grammarHits;
                  grammarRemoved += removed;
                }
      }
    infer(m);
    if (budgetPaths) {
      uint64_t size = 0;
      for (auto &f : m)
        size += f.getInstructionCount();
      replayLeft = std::max<uint64_t>(64, size / 8);
    }
    for (auto &f : m)
      if (!f.isDeclaration())
        function(f);
    resolve();
#ifdef FIAT_PLACEMENT_BENCH
    if (!std::getenv("FIAT_NATURAL"))
      placeResolved();
#endif
  }
};
int main(int argc, char **argv) try {
  bool spills = argc > 1 && StringRef(argv[1]) == "--loop-spills";
  if (spills) {
    ++argv;
    --argc;
  }
  bool chains = argc > 1 && StringRef(argv[1]) == "--chain-blocks";
  if (chains) {
    ++argv;
    --argc;
  }
  bool pair = chains && argc > 1 && StringRef(argv[1]) == "--pair-cycles";
  if (pair) {
    ++argv;
    --argc;
  }
  bool updates = argc > 1 && StringRef(argv[1]) == "--loop-updates";
  if (updates) {
    ++argv;
    --argc;
  }
  bool guards = argc > 1 && StringRef(argv[1]) == "--split-guards";
  if (guards) {
    ++argv;
    --argc;
  }
  bool delay = argc > 1 && StringRef(argv[1]) == "--delay-reads";
  bool fields = delay || (argc > 1 && StringRef(argv[1]) == "--private-fields");
  if (fields) {
    ++argv;
    --argc;
  }
  bool regions = argc > 1 && StringRef(argv[1]) == "--simd-regions";
  if (regions) {
    ++argv;
    --argc;
  }
  bool blocks = argc > 1 && StringRef(argv[1]) == "--vector-blocks";
  if (blocks) {
    ++argv;
    --argc;
  }
  bool carry = argc > 1 && StringRef(argv[1]) == "--carry";
  bool cfg = argc > 1 && StringRef(argv[1]) == "--cfg-regions";
  StringRef bitOption = argc > 1 ? argv[1] : "";
  unsigned bits = bitOption == "--bit-shifts" ? 1 : bitOption == "--bit-fields" ? 2 :
                  bitOption == "--bit-priority" ? 3 : bitOption == "--bitstream" ? 4 : 0;
  bool noScan = argc > 1 && StringRef(argv[1]) == "--no-scan";
  bool vectorOnly = argc > 1 && StringRef(argv[1]) == "--vector-only";
  bool packedCopies = argc > 1 && StringRef(argv[1]) == "--packed-copies";
  bool noPacked = argc > 1 && StringRef(argv[1]) == "--no-packed";
  bool noObservers = argc > 1 && StringRef(argv[1]) == "--no-observers";
  bool noGraphs = argc > 1 && StringRef(argv[1]) == "--no-graphs";
  bool noFusion = argc > 1 && StringRef(argv[1]) == "--no-fusion";
  bool noOperands = argc > 1 && StringRef(argv[1]) == "--no-representations";
  bool ssaReps = argc > 1 && StringRef(argv[1]) == "--ssa-reps";
  bool noEmission = argc > 1 && StringRef(argv[1]) == "--no-emission";
  bool noCompat = argc > 1 && StringRef(argv[1]) == "--no-compat";
  bool noDemand = argc > 1 && StringRef(argv[1]) == "--no-demand";
  bool noMixed = argc > 1 && StringRef(argv[1]) == "--no-mixed";
  bool noPartial = argc > 1 && StringRef(argv[1]) == "--no-partial";
  bool noRegional = argc > 1 && StringRef(argv[1]) == "--no-regional";
  bool leafOnly = argc > 1 && StringRef(argv[1]) == "--leaf-only";
  bool noOutputs = argc > 1 && StringRef(argv[1]) == "--no-outputs";
  bool timedValues = argc > 1 && StringRef(argv[1]) == "--timed-values";
  bool blockValues = argc > 1 && StringRef(argv[1]) == "--block-values";
  bool noLayout = argc > 1 && StringRef(argv[1]) == "--no-layout";
  bool noMachine = argc > 1 && StringRef(argv[1]) == "--no-machine-plans";
  bool i64Only = argc > 1 && StringRef(argv[1]) == "--i64-grammar";
  bool noParameters = argc > 1 && StringRef(argv[1]) == "--no-parameters";
  bool noGrammar = argc > 1 && StringRef(argv[1]) == "--no-grammar";
  bool pageReads = argc > 1 && StringRef(argv[1]) == "--page-reads";
  bool source = argc > 1 && StringRef(argv[1]) == "--schedule-source";
  bool candidates = argc > 1 && StringRef(argv[1]) == "--schedule-candidates";
  bool learned = argc > 1 && StringRef(argv[1]) == "--schedule-learned";
  bool abi = argc > 1 && StringRef(argv[1]) == "--joint=abi";
  bool bindInputs = abi || (argc > 1 && StringRef(argv[1]) == "--joint=bind");
  bool entryHomes = abi || (argc > 1 && StringRef(argv[1]) == "--joint=entry");
  bool wrapEntry = abi || (argc > 1 && StringRef(argv[1]) == "--joint=wrap");
  bool hotRanges = argc > 1 && StringRef(argv[1]) == "--joint=hot-ranges";
  bool pricedRanges = argc > 1 && StringRef(argv[1]) == "--joint=priced-ranges";
  bool budgetPaths = argc > 1 && StringRef(argv[1]) == "--joint=budget";
  bool pricePaths = budgetPaths || pricedRanges || (argc > 1 && StringRef(argv[1]) == "--joint=priced");
  bool localPaths = argc > 1 && StringRef(argv[1]) == "--joint=local-paths";
  bool pathRanges = argc > 1 && StringRef(argv[1]) == "--joint=path-ranges";
  bool loopRanges = argc > 1 && StringRef(argv[1]) == "--joint=loop-ranges";
  Emitter::Joint joint = Emitter::Default;
  if (argc > 1) {
    StringRef option(argv[1]);
    if (option == "--joint=hot-spills")
      joint = Emitter::HotSpills;
    else if (option == "--joint=hot" || hotRanges)
      joint = Emitter::Hot;
    else if (option == "--joint=paths" || pathRanges || localPaths || pricePaths)
      joint = Emitter::Paths;
    else if (option == "--joint=loops" || loopRanges)
      joint = Emitter::Whole;
    else if (option == "--joint=forms")
      joint = Emitter::Forms;
    else if (option == "--joint=ties")
      joint = Emitter::Ties;
    else if (option == "--joint=both")
      joint = Emitter::Both;
    else if (option == "--joint=chains")
      joint = Emitter::Chains;
    else if (option == "--joint=learned")
      joint = Emitter::Learned;
  }
  if (bits || noScan || vectorOnly || packedCopies || noPacked || bindInputs || entryHomes || wrapEntry || timedValues || blockValues || carry || cfg || noObservers || noGraphs || noFusion || ssaReps || noEmission || noCompat || noDemand || noMixed || noPartial || noRegional || leafOnly || noOutputs || noLayout || noMachine || i64Only || noOperands || noParameters || noGrammar || pageReads || source || candidates || learned || joint != Emitter::Default) {
    require(!(regions || blocks) || bits, "expected bitstream option after SIMD options");
    ++argv;
    --argc;
  }
  require(argc >= 4 && argc % 2 == 0,
          "usage: llvm-object [--loop-spills] [--chain-blocks [--pair-cycles]] [--loop-updates] [--split-guards] [--private-fields|--delay-reads] [--simd-regions] [--vector-blocks] [--bit-shifts|--bit-fields|--bit-priority|--bitstream|--no-scan|--vector-only|--packed-copies|--no-packed|--timed-values|--block-values|--carry|--cfg-regions|--no-observers|--no-graphs|--no-fusion|--ssa-reps|--no-emission|--no-compat|--no-demand|--no-mixed|--no-partial|--no-regional|--leaf-only|--no-outputs|--no-layout|--no-machine-plans|--i64-grammar|--no-representations|--no-parameters|--no-grammar|--page-reads|--schedule-source|"
          "--schedule-candidates|--schedule-learned|"
          "--joint=forms|ties|both|learned|chains|loops|loop-ranges|paths|path-ranges|local-paths|priced|priced-ranges|budget|hot|hot-ranges|hot-spills|abi|entry|wrap|bind] "
          "tools/llvm_covers.json input.bc "
          "output.o "
          "[input.bc output.o ...]");
  auto db = MemoryBuffer::getFile(argv[1]);
  require(bool(db), "cannot read covers");
  auto parsed = json::parse((*db)->getBuffer());
  if (!parsed)
    throw std::runtime_error(toString(parsed.takeError()));
  const auto *table = parsed->getAsObject();
  require(table != nullptr, "expected a cover table");
  struct Output {
    Object object;
    string report;
  };
  auto compile = [&](int i) -> Output {
    LLVMContext ctx;
    auto file = MemoryBuffer::getFile(argv[i]);
    require(bool(file), "cannot read bitcode");
    auto module = parseBitcodeFile((*file)->getMemBufferRef(), ctx);
    if (!module)
      throw std::runtime_error(toString(module.takeError()));
    auto &m = **module;
    string report;
    raw_string_ostream log(report);
    if (verifyModule(m, &log))
      throw std::runtime_error("invalid module " + report);
    Emitter e(m, *table);
    e.loops.useCarry = carry && e.x;
    e.cfgRegions = cfg;
    e.useRegions = regions;
    e.usePacked = !noPacked;
    e.loopSpills = spills && e.x;
    e.loopUpdates = updates && e.x;
    e.chainBlocks = chains && e.x;
    e.useGuards = guards && e.x;
    e.privateFields = fields && e.x;
    e.deferLoads = delay;
    e.bitMode = e.x ? bits : 0;
    e.useBlocks = e.x && (blocks || vectorOnly);
    e.useScan = !noScan && !vectorOnly;
    e.usePackedCopies = packedCopies || e.useBlocks;
    e.useObservers = !noObservers;
    e.useGraphs = !noGraphs;
    e.useFusion = !noFusion;
    e.pageReads = pageReads;
    e.useRepresentations = !noOperands;
    e.useSSA = ssaReps || noCompat;
    e.loops.pairCycles = e.x && chains && pair && !e.useSSA;
    e.loops.useViews = e.loopSpills && e.bitMode == 4 && !e.useSSA;
    e.useEmission = !(e.useSSA || noEmission || noDemand);
    e.useCompat = !noCompat;
    e.useDemand = !noDemand;
    e.useMixed = !noMixed;
    e.usePartial = !noPartial;
    e.useRegional = !noRegional;
    e.regionalRewrite = !leafOnly;
    e.useOutputs = !noOutputs;
    e.blockValues = blockValues || timedValues;
    e.timedValues = timedValues;
    e.useLayout = !noLayout;
    e.useMachinePlans = !noMachine;
    e.useWidths = !i64Only;
    e.useGrammar = !noGrammar;
    e.useParameters = !noGrammar && !noParameters;
    e.joint = joint;
    e.bindInputs = e.x && bindInputs;
    e.entryHomes = e.x && entryHomes;
    e.wrapEntry = e.x && wrapEntry;
    e.pricePaths = pricePaths && e.x;
    e.budgetPaths = budgetPaths && e.x;
    e.localPaths = localPaths;
    e.loopReport = (loopRanges || pathRanges || pricedRanges || hotRanges) && e.x ? &log : nullptr;
    e.loops.sourceOrder = source;
    e.loops.learned = learned;
    e.loops.scheduleLog = candidates ? &log : nullptr;
    e.emit(m);
    log << argv[i] << ": " << e.ops << " IR instructions, " << e.fpHits
        << " FP hits, " << e.fpBypasses << " FP bypasses, " << e.shortened
        << " short jumps, " << e.recipes
        << " DAG recipes, " << e.patterns << " register patterns, " << e.fused
        << " fused branches, " << e.chained << " chain edges, "
        << e.asmChoices << " direct asm, " << e.tempRanges << " temporary ranges, "
        << e.joinedSpills << " joined slots, " << e.prefixHits << " prefix reads, "
        << e.addressUses << " weighted addresses, " << e.deadWrites << " dead stores, "
        << e.guards << " split guards, " << e.guardedReads << " guarded loads, "
        << e.delayedReads << " delayed reads, " << e.pairs << " paired divisions, " << e.reduced
        << " reductions, " << e.addresses << " simplified indices, " << e.copies
        << " inline copies, " << e.loops.hoists << " hoists, " << e.loops.recurs
        << " recurrences, " << e.loops.pairs << " feedback pairs, "
        << e.sharedStreams << " shared streams, " << e.loops.coupled
        << " coupled blocks, " << e.loops.congested
        << " pressure skips, " << e.loops.scheduled << " scheduled windows, "
        << e.loops.pressureWins << " lower peaks, " << e.loops.declined
        << " declined schedules, " << e.loops.shared << " shared loads, "
        << e.loops.forwarded << " forwarded, " << e.loops.invariantReads
        << " invariant loads, " << e.memoryTests << " memory compares, "
        << e.represented << " operand pairs, " << e.sliced << " low slices, "
        << e.directReads << " operand loads, "
        << e.valueSkips << " value skips, " << e.valueCopies << " value copies, "
        << e.rebuiltLoads << " rebuilt loads, " << e.earlier << " earlier names, "
        << e.declined << " late names, "
        << e.valueSlots << " value slots, " << e.valueAddresses << " value addresses, "
        << e.postPairs << " post pairs, " << e.postLoads << " post reloads, "
        << e.postCopies << " post copies, " << e.flagSelects << " flag selects, " << e.splitCalls << " split calls, "
        << e.alignedLoops << " aligned loops, " << e.padBytes << " padding bytes, "
        << e.padInsns << " padding instructions, " << e.choices << " layout choices, "
        << e.criticalChoices << " dependent choices, " << e.directChoices << " compact choices, "
        << e.machineHits << " machine plans, " << e.machinePairs << " two-step plans, "
        << e.machineSaving << " estimated savings, "
        << e.castHits << " cast cuts, " << e.castRemoved << " cast removals, "
        << e.parameterHits << " parameter cuts, " << e.parameterRemoved
        << " parameter removals, " << e.parameterGuards << " parameter guards, "
        << e.grammarHits << " grammar cuts, " << e.grammarRemoved << " grammar removals, "
        << e.regionalLeaves << " regional leaves, " << e.regionalCuts << " regional cuts, "
        << e.regionalSavings << " regional savings, "
        << e.wordResults << " word results, " << e.omittedExtensions << " omitted extensions, "
        << e.shortExtensions << " short extensions, " << e.lowJoins << " low joins, "
        << e.lowTransfers << " low transfers, "
        << e.feedbackPhis << " feedback phis, "
        << e.compatibleGraphs << " compatible graphs, " << e.compatiblePairs << " compatible pairs, "
        << e.compatibleJoins << " compatible joins, " << e.compatibleSigned << " compatible signed, "
        << e.compatibleLow << " compatible low, "
        << e.demandRegions << " demand regions, " << e.demandJoins << " demand joins, "
        << e.demandSteps << " demand steps, " << e.demandRestores << " demand restores, "
        << e.demandLoads << " demand loads, "
        << e.mixedALU << " mixed alu, " << e.mixedReads << " mixed reads, "
        << e.mixedTests << " mixed tests, " << e.mixedCasts << " mixed casts, "
        << e.multiCuts << " multi-output cuts, " << e.partialOutputs << " live outputs, "
        << e.sharedResults << " shared results, "
        << e.outputBundles << " output bundles, " << e.outputTests << " output tests, "
        << e.outputBranches << " output branches, "
        << e.regions << " regions, " << e.regionSteps << " region steps, "
        << e.regionCopies << " region copies, "
        << e.wideLogic << " wide logicals, " << e.wordShiftCount << " word shifts, " << e.coveredTests << " covered tests, " << e.relativeAccesses << " relative accesses, "
        << e.loops.carries << " carried views, " << e.loops.doubleCarries << " paired views, "
        << e.loops.retained << " retained views, "
        << e.cfgTried << " cfg tried, " << e.cfgLoops << " cfg loops, "
        << e.cfgWins << " cfg wins, " << e.cfgBack << " cfg back, "
        << e.cfgCopies << " cfg copies, "
        << e.observerPairs << " observer pairs, " << e.observerRemoved << " observer removals, "
        << e.observerShared << " observer forks, " << e.graphCount << " address graphs, " << e.graphShared << " shared graphs, "
        << e.graphNodes << " graph producers, " << e.fusedFields << " fused fields, " << e.fusedFlags << " fused flags, "
        << e.fieldGroups << " field groups, " << e.sharedBases << " shared bases, " << e.loops.splitBases
        << " split bases, " << e.indexed << " indexed, " << e.narrowStores
        << " narrow stores, " << e.literalLoads << " literal loads, "
        << e.clears << " clears, " << e.products << " short products, "
        << e.strideUses << " stride plans, " << e.fieldSplits << " field splits, "
        << e.sharedSplits << " shared splits, " << e.scaledProducts << " scaled products, " << e.frameOperands
        << " frame operands, " << e.predicateHomes << " predicate homes, "
        << e.flexibleDivs << " flexible divisions, " << e.flexibleRems
        << " flexible remainders, "
        << e.nativeSigned << " signed divides, " << e.exchanges << " edge exchanges, " << e.weightedTies << " weighted ties, "
        << e.logicBytes << " logical bytes, " << e.narrowTests << " narrow tests, " << e.placed << " placed, " << e.deferred << " deferred, "
        << e.bypasses << " stack bypasses, "
        << e.maskBranches << " memory masks, " << e.signedLoads
        << " signed loads, " << e.signedSpills
        << " signed spills, " << e.cleanResults << " clean results, "
        << e.fusedIndices << " composed indices, " << e.dispatchHomes << " dispatch homes, " << e.joins << " join splits, " << e.joinReloads
        << " join reloads, " << e.edgeMoves << " edge moves, "
        << e.edgeLoads << " edge loads, " << e.carried << " carried spills, " << e.literalSpills
        << " literal spills, " << e.loadOps << " load ops, " << e.spillOps
        << " spill ops, " << e.promoted << " promotions, " << e.coalesced
        << " coalesced, " << e.sharedHomes << " shared homes, "
        << e.residentCounts << " resident shift counts, "
        << e.decisions << " decisions, " << e.loops.latches
        << " latch tests, " << e.loops.sharedSteps << " shared steps, "
        << e.wide << " wide, " << e.guarded << " guarded, " << e.scanLatches
        << " scan latches, " << e.reused << " residues, " << e.firstDiffs
        << " first differences, " << e.vectorSpills << " vector homes, "
        << e.bitShifts << " bit shifts, " << e.bitMasks << " bit fields, "
        << e.unaryCounts << " unary counts, " << e.bitTables << " bit tables, " << e.bitPairs << " bit pairs, " << e.bitHomes << " bit homes, "
        << e.loops.addressViews << " carried addresses, " << e.deadQueries << " dead queries, "
        << e.triangles << " grouped loops, "
        << e.loops.pairedCycles << " paired cycles, " << e.memoryUpdates << " memory updates, " << e.countViews << " count views, " << e.countSelected << " direct counts, " << e.scanCount << " scans, " << e.blockCount << " SIMD blocks, " << e.regionCount << " SIMD regions, " << e.packedCopies << " packed copies, " << e.packedCount << " packed stores, " << e.maskCount << " SIMD masks, " << e.reusedBroadcasts << " reused broadcasts, "
        << e.inherited.size() << " inherited bounds, " << e.rebuilt
        << " rebuilt addresses, " << e.splits << " resident splits, "
        << e.residentUses << " resident uses, " << e.chains << " chains, "
        << e.chainValues << " chain values, " << e.localReuses
        << " local ties, "
        << e.localSpills << " local spill recoveries, " << e.earlyWrites
        << " early writes, " << e.jointRegions << " joint regions, "
        << e.reservedInputs << " reserved inputs, " << e.entryWrites << " direct arguments, " << e.entrySkips << " unused arguments, "
        << e.wrapped << " guarded frames, " << e.skippedSaves << " guarded saves, "
        << e.hotTrials << " hot trials, " << e.hotRescues << " hot rescues, "
        << e.hotMoves << " hot moves, " << e.priced << " priced functions, " << e.accepted << " accepted functions, "
        << e.spillVeto << " spill vetoes, " << e.budgetSkips << " budget skips, "
        << e.pathBlocks << " path windows, " << e.pathWins << " path plans, "
        << e.pathEdges << " path edges, "
        << e.loopTrials << " whole loops, " << e.loopWins << " loop plans, "
        << e.loopOrders << " loop orders, " << e.loopHomes << " loop homes, "
        << e.jointForms << " joint forms, " << e.jointTies << " joint ties\n";
    return {std::move(static_cast<Object &>(e)), std::move(report)};
  };
  auto publish = [&](int i, Output out) {
    out.object.write(argv[i + 1]);
    errs() << out.report;
  };
  // Bound retained results while letting either worker pick up the next
  // module. Deferred futures retain errors until ordered publication.
  for (int i = 2; i < argc;) {
    int count = LLVM_ENABLE_THREADS ? std::min(8, (argc - i) / 2) : 1;
    if (count == 1) {
      publish(i, compile(i));
      i += 2;
      continue;
    }
    std::future<Output> jobs[8];
    for (int j = 0; j < count; ++j)
      jobs[j] = std::async(std::launch::deferred, compile, i + 2 * j);
    std::atomic<int> next{0};
    auto work = [&] {
      for (;;) {
        int j = next.fetch_add(1, std::memory_order_relaxed);
        if (j >= count)
          return;
        jobs[j].wait();
      }
    };
    auto worker = std::async(std::launch::async, work);
    work();
    worker.get();
    for (int j = 0; j < count; ++j)
      publish(i + 2 * j, jobs[j].get());
    i += count * 2;
  }
  return 0;
} catch (const std::exception &err) {
  errs() << "llvm-object: " << err.what() << "\n";
  return 1;
}
