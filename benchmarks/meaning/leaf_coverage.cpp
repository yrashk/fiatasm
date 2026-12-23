// Offline coverage census. Use the production matcher without extracting,
// rewriting or executing any part of an unsupported function.
#include "llvm/ADT/SmallPtrSet.h"
#define FIAT_LEAF_LIBRARY
#include "../../tools/llvm_leaf.cpp"

bool variableNode(Instruction *i) {
  if (!i || !isa<BinaryOperator>(i) || !i->getType()->isIntegerTy(64))
    return false;
  auto *form = instructionForm(*i);
  return form && graphId[form-forms] >= 0 &&
         !isa<Constant>(i->getOperand(0)) && !isa<Constant>(i->getOperand(1));
}

int main(int argc, char **argv) {
  unsigned functions = 0, accepted = 0, roots = 0, variables = 0;
  unsigned pairs = 0, triples = 0, connected = 0, bounded = 0;
  unsigned geps = 0, loads = 0, stores = 0, directHits = 0, remapped = 0;
  unsigned folded = 0, regionFunctions = 0, nonzero = 0;
  unsigned graphs = 0, chains = 0, matched = 0;
  std::vector<Word> out;
  for (int i = 1; i < argc; ++i) {
    LLVMContext context;
    auto buf = MemoryBuffer::getFile(argv[i]);
    if (!buf)
      return 1;
    auto module = parseBitcodeFile((*buf)->getMemBufferRef(), context);
    if (!module) {
      logAllUnhandledErrors(module.takeError(), errs());
      return 1;
    }
    if (verifyModule(**module, &errs()))
      return 1;
    for (auto &fn : **module) {
      if (fn.isDeclaration())
        continue;
      ++functions;
      out.clear();
      accepted += lower(fn, out);
      unsigned regions = loads + stores + remapped + folded;
      unsigned before = graphs + chains;
      for (auto &bb : fn) {
        for (auto &p : bb) {
          if (auto *gep = dyn_cast<GetElementPtrInst>(&p)) {
            ++geps;
            int64_t offset;
            if (!isa<Constant>(gep->getPointerOperand()) && address(*gep, offset)) {
              if (isa<LoadInst>(*gep->user_begin()))
                ++loads;
              else
                ++stores;
              nonzero += offset != 0;
            }
          }
          if (!p.getType()->isIntegerTy(64) || !isa<BinaryOperator>(p))
            continue;
          auto *form = instructionForm(p);
          if (!form || graphId[form-forms] < 0)
            continue;
          ++roots;
          unsigned flip = form->swap && isa<ConstantInt>(p.getOperand(0));
          if (auto *k = dyn_cast<ConstantInt>(p.getOperand(1-flip));
              k && !isa<Constant>(p.getOperand(flip))) {
            auto binding = parameter(p, form, k, true);
            if (binding.extra)
              ++folded;
            else if (binding.encoding) {
              if (directIndex[form-forms] < 0)
                ++remapped;
              else
                ++directHits;
            }
          }
          if (isa<Constant>(p.getOperand(0)) || isa<Constant>(p.getOperand(1)))
            continue;
          ++variables;
          auto *q = p.getNextNode();
          if (variableNode(q)) {
            ++pairs;
            auto *r = q->getNextNode();
            if (r && isa<BinaryOperator>(r) && q->hasOneUse() && *q->user_begin() != r)
              r = r->getNextNode();
            if (variableNode(r) && q->hasOneUse() && *q->user_begin() == r) {
              ++triples;
              if (q->getOperand(0) == &p || q->getOperand(1) == &p ||
                  r->getOperand(0) == &p || r->getOperand(1) == &p) {
                ++connected;
                SmallPtrSet<Value *, 4> inputs;
                for (auto *node : {&p, q, r})
                  for (Value *v : node->operands())
                    if (v != &p && v != q)
                      inputs.insert(v);
                bounded += inputs.size() <= 3;
              }
            }
          }
          // Assume external variables are resident. Count all uses, even
          // earlier ones, to avoid assuming an escaping register is dead.
          out.clear();
          State state(out);
          auto *node = &p;
          unsigned reg = argBase;
          for (unsigned j = 0; j < 4 && node && isa<BinaryOperator>(node);
               ++j, node = node->getNextNode()) {
            state.uses[node] = node->getNumUses();
            for (Value *v : node->operands()) {
              if (state.uses.count(v))
                continue;
              state.uses[v] = isa<Constant>(v) ? 0 : v->getNumUses();
              if (!isa<Constant>(v) && reg < homes) {
                state.loc[v] = reg;
                state.free &= ~(1u << reg++);
              }
            }
          }
          Instruction *pending = nullptr;
          unsigned skip = 0;
          if (state.graph(p, form, pending, skip)) {
            if (skip >= 3)
              ++chains;
            else
              ++graphs;
          }
        }
      }
      regionFunctions += regions != loads + stores + remapped + folded;
      matched += before != graphs + chains;
    }
  }
  outs() << "GEP " << geps << " loads " << loads << " stores " << stores
         << " nonzero " << nonzero << " direct " << directHits << " remapped " << remapped
         << " pairs folded " << folded << " region functions " << regionFunctions << "\n";
  outs() << "functions " << functions << " accepted " << accepted
         << " roots " << roots << " variable " << variables
         << " pairs " << pairs << " triples " << triples << " connected " << connected
         << " at most three inputs " << bounded << " graphs " << graphs
         << " chains " << chains << " functions with matches " << matched << "\n";
}
