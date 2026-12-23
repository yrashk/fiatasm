// Compile one bounded i64 leaf. All target bytes come from the generated ABI table.
#include "llvm/Bitcode/BitcodeReader.h"
#include "llvm/Config/llvm-config.h"
#include "llvm/IR/Constants.h"
#include "llvm/IR/DataLayout.h"
#include "llvm/IR/Instructions.h"
#include "llvm/IR/Module.h"
#include "llvm/IR/Verifier.h"
#include "llvm/Support/MemoryBuffer.h"
#include "llvm/Support/raw_ostream.h"
#include <array>
#include <bit>
#include <chrono>
#include <vector>

using namespace llvm;
namespace {
#include "llvm_leaf.h"

const Form *lookup(StringRef name) {
  static const auto names = [] {
    std::array<StringRef, std::size(forms)> keys;
    for (unsigned i = 0; i < keys.size(); ++i)
      keys[i] = forms[i].name;
    return keys;
  }();
  for (unsigned i = 0; i < names.size(); ++i)
    if (name == names[i])
      return forms + i;
  return nullptr;
}

// Resolve the generated names once for the linked LLVM version.
// Graph matching probes several instructions before committing a plan.
const Form *instructionForm(const Instruction &i) {
  static const auto byOpcode = [] {
    std::array<const Form *, Instruction::OtherOpsEnd> table{};
    for (unsigned op = Instruction::BinaryOpsBegin; op < Instruction::BinaryOpsEnd; ++op)
      table[op] = lookup(Instruction::getOpcodeName(op));
    table[Instruction::Load] = lookup("load");
    table[Instruction::Store] = lookup("store");
    return table;
  }();
  unsigned op = i.getOpcode();
  return op < byOpcode.size() ? byOpcode[op] : nullptr;
}

bool scalar(Type *t) {
  return t->isIntegerTy(64) || (t->isPointerTy() && !t->getPointerAddressSpace());
}

// Keep the base live until the only memory consumer. DataLayout computes
// byte offsets, including structure padding and negative indices.
bool address(GetElementPtrInst &gep, int64_t &offset) {
  if (!gep.hasOneUse() || !gep.hasAllConstantIndices() || !scalar(gep.getType()))
    return false;
  auto *user = dyn_cast<Instruction>(*gep.user_begin());
  if (!user || user->getParent() != gep.getParent())
    return false;
  auto *load = dyn_cast<LoadInst>(user);
  auto *store = dyn_cast<StoreInst>(user);
  if (!(load && load->isSimple() && load->getAlign().value() >= 8 &&
        load->getType()->isIntegerTy(64)) &&
      !(store && store->getPointerOperand() == &gep && store->isSimple() &&
        store->getAlign().value() >= 8 && store->getValueOperand()->getType()->isIntegerTy(64)))
    return false;
  auto &layout = gep.getModule()->getDataLayout();
  APInt bytes(64, 0);
  if (layout.getIndexSizeInBits(0) != 64 || layout.getPointerSizeInBits(0) != 64 ||
      !layout.isLittleEndian() || !gep.accumulateConstantOffset(layout, bytes))
    return false;
  offset = bytes.getSExtValue();
  auto limit = offsets[store != nullptr].limit;
  return offset >= -limit && offset < limit;
}

struct Immediate {
  const Direct *encoding = nullptr;
  uint64_t bits = 0;
  ConstantInt *extra = nullptr;
};

Immediate parameter(Instruction &i, const Form *form, ConstantInt *k, bool pair) {
  int id = form-forms, op = graphId[id];
  if (op < 0)
    return {};
  auto fits = [](uint64_t v) {
    int64_t s = std::bit_cast<int64_t>(v);
    return low <= s && s <= high;
  };
  uint64_t value = k->getZExtValue();
  auto *next = i.getNextNode();
  if (pair && i.hasOneUse() && next && isa<BinaryOperator>(next) && *i.user_begin() == next) {
    auto *other = instructionForm(*next);
    unsigned flip = next->getOperand(0) != &i;
    auto *j = dyn_cast<ConstantInt>(next->getOperand(1-flip));
    if (j && other && (!flip || other->swap) && graphId[other-forms] >= 0) {
      auto &rule = folds[foldIndex[op][1+graphId[other-forms]]];
      if (rule.combine) {
        uint64_t result = rule.combine(value, j->getZExtValue());
        if (fits(result))
          return {direct+rule.target, result, j};
      }
    }
  }
  if (directIndex[id] >= 0 && fits(value))
    return {direct+directIndex[id], value};
  auto &rule = folds[foldIndex[op][0]];
  if (rule.combine) {
    uint64_t result = rule.combine(value, 0);
    if (fits(result))
      return {direct+rule.target, result};
  }
  return {};
}

struct State {
  SmallDenseMap<Value *, unsigned, 16> uses, loc;
  unsigned free = (1u << homes) - 1;
  std::vector<Word> &out;

  explicit State(std::vector<Word> &out) : out(out) {}

  void count(BasicBlock &bb) {
    for (auto &i : bb)
      for (auto &v : i.operands())
        if (!isa<BasicBlock>(v.get()))
          ++uses[v.get()];
  }

  bool ensure(Value *v) {
    if (loc.contains(v))
      return true;
    auto *c = dyn_cast<ConstantInt>(v);
    if (!c || !c->getType()->isIntegerTy(64) || !free)
      return false;
    unsigned dst = std::countr_zero(free);
    int64_t k = c->getSExtValue();
    if (k >= low && k <= high)
      out.push_back(literal(dst, 0, 0, k));
    else
      wide(out, dst, k);
    free &= ~(1u << dst);
    loc[v] = dst;
    return true;
  }

  void copy(unsigned dst, unsigned src) {
    static const Form *move = lookup("copy");
    if (dst != src)
      out.push_back(move->code(dst, 0, src, 0));
  }

  void release(Value *v) {
    if (!uses.lookup(v))
      free |= 1u << loc.lookup(v);
  }

  bool emitPlan(Value **inputs, unsigned n, unsigned live, Instruction *r,
                unsigned &id, unsigned *home, unsigned row = 0) {
    unsigned avail = free;

    for (unsigned i = 0; i < n; ++i) {
      auto pos = loc.find(inputs[i]);
      if (pos == loc.end())
        return false;
      home[i] = pos->second;
    }
    if (row && !live && r->hasOneUse() && isa<ReturnInst>(r->getNextNode()) &&
        *r->user_begin() == r->getNextNode()) {
      unsigned dest = 0;
      while (dest < n && home[dest] != 0)
        ++dest;
      if (dest < n || (free & 1)) {
        unsigned alt = graphRows[row][16+dest];
        if (alt && graphPlans[alt].scratch <= unsigned(std::popcount(free)))
          id = alt;
      }
    }
    auto &plan = graphPlans[id];
    for (unsigned i = 0; i < plan.scratch; ++i) {
      if (!avail)
        return false;
      home[n+i] = std::countr_zero(avail);
      avail &= avail-1;
    }
    for (unsigned i = 0; i < plan.count; ++i) {
      auto s = plan.steps[i];
      out.push_back(forms[s.form].code(home[s.dst], home[s.a], home[s.b], 0));
    }
    return true;
  }

  // Walk a single-use chain while its value has a proven representation.
  // Only the last node may escape. Until commit all counts remain intact.
  unsigned chain(Instruction &first, const Form *form) {
    int op = graphId[form-forms];
    if (op < 0 || !first.hasOneUse())
      return 0;
    Value *inputs[] = {first.getOperand(0), first.getOperand(1)};
    if (inputs[0] == inputs[1])
      return 0;
    unsigned state = chainStart[op], depth = 1, consumed[] = {1, 1};
    auto *last = &first;
    while (depth < 32 && last->hasOneUse()) {
      auto *next = last->getNextNode();
      if (!next || next != *last->user_begin() || !isa<BinaryOperator>(next))
        break;
      unsigned flip = next->getOperand(0) != last;
      auto *arg = next->getOperand(1-flip);
      unsigned slot = arg != inputs[0];
      if (arg != inputs[slot])
        break;
      auto *step = instructionForm(*next);
      if (!step || (op = graphId[step-forms]) < 0)
        break;
      unsigned after = chainEdge[((state-1)*graphOps + op)*4 + slot*2 + flip];
      if (!after)
        break;
      state = after;
      ++consumed[slot];
      ++depth;
      last = next;
    }
    if (depth < 4)
      return 0;
    unsigned live = (uses.lookup(inputs[0]) > consumed[0]) |
                    ((uses.lookup(inputs[1]) > consumed[1]) << 1);
    unsigned id = chainEnd[(state-1)*4 + live], home[5];
    if (!id || !emitPlan(inputs, 2, live, last, id, home))
      return 0;
    for (unsigned i = 0; i < 2; ++i) {
      uses[inputs[i]] -= consumed[i];
      release(inputs[i]);
    }
    if (uses.lookup(last)) {
      unsigned dst = home[graphPlans[id].r];
      loc[last] = dst;
      free &= ~(1u << dst);
    }
    return depth-1;
  }

  // Recover the ordered edges. The generator decides which connected
  // topologies have a cheaper implementation for this live set.
  bool graph(Instruction &p, const Form *first, Instruction *&pending, unsigned &skip) {
    auto *q = p.getNextNode();
    if (!q || !isa<BinaryOperator>(q) || !q->hasOneUse())
      return false;
    auto *next = q->getNextNode();
    if (!next || !isa<BinaryOperator>(next))
      return false;
    // A chain needs a fourth binary operation and a direct q -> r edge.
    // Share the short-graph checks before touching the transition table.
    if (*q->user_begin() == next && isa<BinaryOperator>(next->getNextNode()) &&
        (skip = chain(p, first)))
      return true;
    auto *r = next;
    if (*q->user_begin() != r) {
      // Only cross one scalar operation. Its operands remain counted
      // until it runs. An edge from it to r cannot have a home yet.
      r = next->getNextNode();
      if (!r || *q->user_begin() != r || !isa<BinaryOperator>(r))
        return false;
    }
    auto *second = instructionForm(*q), *last = instructionForm(*r);
    if (!second || !last)
      return false;
    int a = graphId[first-forms], b = graphId[second-forms], c = graphId[last-forms];
    if (a < 0 || b < 0 || c < 0)
      return false;
    auto *x = p.getOperand(0), *y = p.getOperand(1);
    if (x == y)
      return false;
    Value *inputs[] = {x, y, nullptr};
    unsigned consumed[] = {1, 1, 0, 0, 0};
    unsigned shape = 0;
    for (auto *node : {q, r}) {
      for (unsigned i = 0; i < 2; ++i) {
        auto *v = node->getOperand(i);
        unsigned slot = v == x ? 0 : v == y ? 1 : v == &p ? 3 : v == q ? 4 : 2;
        if (slot == 2) {
          if (inputs[2] && inputs[2] != v)
            return false;
          inputs[2] = v;
        }
        ++consumed[slot];
        shape = shape * (node == q ? 4 : 5) + slot;
      }
    }
    int index = graphShape[shape];
    if (index < 0)
      return false;
    unsigned key = (a*graphOps + b)*graphOps + c;
    uint64_t bit = uint64_t(1) << index;
    if (!(graphMask[key] & bit))
      return false;
    unsigned row = graphPacked[graphBase[key] + std::popcount(graphMask[key] & (bit-1))];
    unsigned n = inputs[2] ? 3 : 2;
    auto &up = uses.find(&p)->second;
    unsigned live = up > consumed[3] ? 8 : 0;
    unsigned *counts[3];
    for (unsigned i = 0; i < n; ++i) {
      counts[i] = &uses.find(inputs[i])->second;
      live |= (*counts[i] > consumed[i]) << i;
    }
    unsigned id = graphRows[row][live];
    if (!id)
      return false;
    unsigned home[5];
    if (!emitPlan(inputs, n, live, r, id, home, row))
      return false;
    auto &plan = graphPlans[id];
    for (unsigned i = 0; i < n; ++i)
      *counts[i] -= consumed[i];
    up -= consumed[3];
    --uses[q];
    for (unsigned i = 0; i < n; ++i)
      if (!(live & (1u << i)))
        free |= 1u << home[i];
    if (live & 8) {
      loc[&p] = home[plan.p];
      free &= ~(1u << home[plan.p]);
    }
    skip = 1;
    pending = r;
    if (uses.lookup(r)) {
      loc[r] = home[plan.r];
      free &= ~(1u << home[plan.r]);
    }
    return true;
  }

  bool body(BasicBlock &bb, ICmpInst *test = nullptr) {
    Instruction *pending = nullptr;
    unsigned skip = 0;
    for (auto &i : bb) {
      if (skip || pending == &i) {
        if (skip)
          --skip;
        if (pending == &i)
          pending = nullptr;
        continue;
      }
      if (i.isTerminator() || &i == test)
        continue;
      if (auto *gep = dyn_cast<GetElementPtrInst>(&i)) {
        int64_t offset;
        if (!address(*gep, offset))
          return false;
        // The base use transfers to the load or store. Indices are
        // compile-time only, even if the same literal was used earlier.
        for (Value *v : gep->indices()) {
          --uses[v];
          if (loc.contains(v))
            release(v);
        }
        continue;
      }
      auto *form = instructionForm(i);
      auto *result = &i;
      if (!form)
        return false;
      if (auto *store = dyn_cast<StoreInst>(&i)) {
        auto *p = store->getPointerOperand(), *v = store->getValueOperand();
        int64_t offset = 0;
        if (auto *gep = dyn_cast<GetElementPtrInst>(p)) {
          if (!address(*gep, offset))
            return false;
          p = gep->getPointerOperand();
        }
        if (!store->isSimple() || store->getAlign().value() < 8 ||
            !v->getType()->isIntegerTy(64) || !ensure(p) || !ensure(v))
          return false;
        out.push_back(offsets[1].code(loc.lookup(p), 0, loc.lookup(v), offset));
        --uses[p];
        --uses[v];
        release(p);
        release(v);
        continue;
      }
      if (!i.getType()->isIntegerTy(64))
        return false;
      unsigned dst;
      if (auto *load = dyn_cast<LoadInst>(&i)) {
        auto *p = load->getPointerOperand();
        int64_t offset = 0;
        if (auto *gep = dyn_cast<GetElementPtrInst>(p)) {
          if (!address(*gep, offset))
            return false;
          p = gep->getPointerOperand();
        }
        if (!load->isSimple() || load->getAlign().value() < 8 || !ensure(p))
          return false;
        --uses[p];
        release(p);
        if (!free)
          return false;
        dst = std::countr_zero(free);
        out.push_back(offsets[0].code(dst, 0, loc.lookup(p), offset));
      } else {
        if (!isa<BinaryOperator>(i))
          return false;
        if (!pending && graph(i, form, pending, skip))
          continue;
        auto *a = i.getOperand(0), *b = i.getOperand(1);
        if (form->swap && isa<ConstantInt>(a))
          std::swap(a, b);
        if (!ensure(a))
          return false;
        Immediate binding;
        if (auto *k = dyn_cast<ConstantInt>(b); k && !loc.contains(b))
          binding = parameter(i, form, k, !pending);
        auto *immediate = binding.encoding;
        if (binding.extra) {
          --uses[binding.extra];
          if (loc.contains(binding.extra))
            release(binding.extra);
          --uses[&i];
          result = i.getNextNode();
          skip = 1;
        }
        if (!immediate && !ensure(b))
          return false;
        --uses[a];
        --uses[b];
        // The generator prices live-input preservation and discovers
        // whether the result may overwrite either source or needs a copy.
        unsigned live = unsigned(uses.lookup(a) != 0) |
                        (unsigned(!immediate && uses.lookup(b) != 0) << 1);
        unsigned plan = (immediate ? immediate->plan : form->plan)[live];
        unsigned left = loc.lookup(a), right = immediate ? 0 : loc.lookup(b);
        switch (plan & 3) {
        case 0: dst = left; break;
        case 1: dst = right; break;
        default:
          if (!free)
            return false;
          dst = std::countr_zero(free);
        }
        if (plan & 4)
          std::swap(left, right);
        if (plan & 8) {
          copy(dst, left);
          left = dst;
        }
        out.push_back(immediate
                          ? immediate->code(dst, left, 0, binding.bits)
                          : form->code(dst, left, right, 0));
        release(a);
        if (!immediate)
          release(b);
      }
      if (uses.lookup(result)) {
        loc[result] = dst;
        free &= ~(1u << dst);
      }
    }
    return true;
  }

  bool finishValue(Value *value) {
    if (!ensure(value))
      return false;
    copy(0, loc.lookup(value));
    out.push_back(finish);
    return true;
  }

  bool finishBlock(BasicBlock &bb) {
    auto *ret = dyn_cast<ReturnInst>(bb.getTerminator());
    return ret && finishValue(ret->getReturnValue());
  }

  bool arm(BasicBlock &entry, BasicBlock &bb) const {
    // Both arms start with the same homes. Release values used only on
    // the other path, including constants materialized for the comparison.
    State child(out);
    // A terminal phi becomes a return on each incoming edge. Never
    // execute an operation from the other arm, including memory reads.
    BasicBlock *join = nullptr;
    if (isa<PHINode>(bb.front()))
      join = &bb;
    else if (auto *term = bb.getTerminator(); term->getNumSuccessors() == 1) {
#if LLVM_VERSION_MAJOR >= 23
      if (!isa<UncondBrInst>(term))
#else
      if (!isa<BranchInst>(term))
#endif
        return false;
      join = term->getSuccessor(0);
    }
    Value *value = nullptr;
    if (join) {
      auto *phi = dyn_cast<PHINode>(&join->front());
      auto *ret = dyn_cast<ReturnInst>(join->getTerminator());
      if (!phi || !ret || join->size() != 2 || ret->getReturnValue() != phi)
        return false;
      value = phi->getIncomingValueForBlock(join == &bb ? &entry : &bb);
      ++child.uses[value];
    }
    if (join != &bb)
      child.count(bb);
    for (auto &home : loc)
      if (child.uses.lookup(home.first)) {
        child.loc[home.first] = home.second;
        child.free &= ~(1u << home.second);
      }
    if (join != &bb && !child.body(bb))
      return false;
    return join ? child.finishValue(value) : child.finishBlock(bb);
  }
};

bool lower(Function &fn, std::vector<Word> &out) {
  if ((fn.size() != 1 && fn.size() != 3 && fn.size() != 4) || fn.isVarArg() ||
      fn.arg_size() > homes - argBase || !fn.getReturnType()->isIntegerTy(64))
    return false;
  State state(out);
  for (auto &bb : fn)
    state.count(bb);
  for (auto &a : fn.args()) {
    if (!scalar(a.getType()))
      return false;
    if (state.uses.lookup(&a)) {
      state.loc[&a] = a.getArgNo() + argBase;
      state.free &= ~(1u << state.loc[&a]);
    }
  }
  auto &entry = fn.front();
  if (fn.size() == 1)
    return state.body(entry) && state.finishBlock(entry);
  auto *br = entry.getTerminator();
#if LLVM_VERSION_MAJOR >= 23
  if (!isa<CondBrInst>(br))
#else
  if (!isa<BranchInst>(br) || br->getNumSuccessors() != 2)
#endif
    return false;
  if (br->getSuccessor(0) == br->getSuccessor(1))
    return false;
  auto *test = dyn_cast<ICmpInst>(br->getOperand(0));
  if (!test || !test->hasOneUse() || test->getParent() != &entry ||
      !test->getOperand(0)->getType()->isIntegerTy(64) || !state.body(entry, test))
    return false;
  auto *a = test->getOperand(0), *b = test->getOperand(1);
  if (!state.ensure(a) || !state.ensure(b))
    return false;
  for (auto &jump : jumps) {
    if (test->getPredicateName(test->getPredicate()) != jump.name)
      continue;
    auto at = out.size();
    out.emplace_back();
    if (!state.arm(entry, *br->getSuccessor(1)) || out.size() - at > reach)
      return false;
    out[at] = jump.code(state.loc.lookup(a), 0, state.loc.lookup(b), out.size() - at);
    return state.arm(entry, *br->getSuccessor(0));
  }
  return false;
}
} // namespace

#ifndef FIAT_LEAF_LIBRARY
int main(int argc, char **argv) {
  bool bench = argc == 3 && StringRef(argv[1]) == "--bench";
  if (!bench && argc != 2) {
    errs() << "usage: llvm-leaf [--bench] input.bc > output.bin\n";
    return 1;
  }
  auto buf = MemoryBuffer::getFile(argv[argc - 1]);
  if (!buf) {
    errs() << buf.getError().message() << "\n";
    return 1;
  }
  LLVMContext context;
  auto m = parseBitcodeFile((*buf)->getMemBufferRef(), context);
  if (!m) {
    logAllUnhandledErrors(m.takeError(), errs());
    return 1;
  }
  std::vector<Word> out;
  if (verifyModule(**m, &errs()) || (*m)->size() != 1 ||
      !lower(*(*m)->begin(), out)) {
    errs() << "unsupported leaf or insufficient volatile registers\n";
    return 1;
  }
  if (bench) {
    using namespace std::chrono;
    constexpr unsigned iterations = 100000;
    std::vector<Word> sample;
    sample.reserve(out.size());
    auto start = steady_clock::now();
    for (unsigned i = 0; i < iterations; ++i) {
      sample.clear();
      if (!lower(*(*m)->begin(), sample) || sample != out) {
        errs() << "inconsistent lowering\n";
        return 1;
      }
    }
    auto elapsed = duration_cast<nanoseconds>(steady_clock::now() - start);
    errs() << elapsed.count() / iterations << " ns/leaf (verified IR to checked bytes)\n";
  }
  for (auto &word : out)
    outs().write(reinterpret_cast<const char *>(word.data()), word.size());
}
#endif
