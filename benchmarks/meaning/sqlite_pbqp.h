// Benchmark-only adapter. Use LLVM's PBQP register allocator on Fiat's
// scalar live ranges. No LLVM instruction selection or rewriting runs.
#pragma once
#include <cstdlib>
#include <llvm/CodeGen/LiveIntervals.h>
#include <llvm/CodeGen/MachineBlockFrequencyInfo.h>
#include <llvm/CodeGen/MachineModuleInfo.h>
#include <llvm/CodeGen/RegAllocPBQP.h>
#include <llvm/MC/TargetRegistry.h>
#include <llvm/Support/TargetSelect.h>
#include <llvm/Target/TargetMachine.h>

namespace allocation_bench {
using namespace llvm;
static bool listed(const Function &f, const char *list) {
  return list && ("," + std::string(list) + ",").find(
                     "," + f.getName().str() + ",") != std::string::npos;
}

static bool selected(const Function &f) {
  return listed(f, std::getenv("FIAT_PBQP"));
}
static bool traced(const Function &f) {
  static const auto *names = std::getenv("FIAT_BENCH_SITES");
  return listed(f, names);
}

static std::unique_ptr<TargetMachine> target() {
  InitializeNativeTarget();
  Triple triple("x86_64-unknown-linux-gnu");
  std::string error;
  auto *t = TargetRegistry::lookupTarget(triple, error);
  if (!t)
    throw std::runtime_error(error);
  return std::unique_ptr<TargetMachine>(
      t->createTargetMachine(triple, "generic", "", TargetOptions(), std::nullopt));
}

template<class Range, class Heat>
void color(Function &f, std::vector<Range> &ranges, std::vector<unsigned> &occupied,
           unsigned all, unsigned callee, unsigned &used, DenseMap<V, int> &slot,
           std::vector<Range *> &spills, const Heat &heat) {
  // The LLVM graph owns references to these objects. All constraints
  // and costs come from Fiat, so the analysis objects remain empty.
  static auto tm = target();
  MachineModuleInfo mmi(tm.get());
  LiveIntervalsWrapperPass lis;
  MachineBlockFrequencyInfo mbfi;
  PBQP::RegAlloc::PBQPRAGraph graph({mmi.getOrCreateMachineFunction(f), lis.getLIS(), mbfi});
  using Node = PBQP::GraphBase::NodeId;
  struct Item {
    Node id;
    Range *range;
    SmallVector<unsigned, 12> regs;
  };
  std::vector<Item> nodes;
  std::vector<SmallVector<unsigned, 8>> active(occupied.size());
  std::vector<unsigned> seen(ranges.size(), ~0u);
  for (auto &iv : ranges) {
    if (slot.contains(iv.val))
      continue;
    unsigned mask = all;
    for (auto seg : iv.live)
      for (int k = seg.start; mask && k <= seg.end; ++k)
        mask &= ~occupied[k];
    if (!mask) {
      spills.push_back(&iv);
      continue;
    }
    // Selection zero means spill. Prefer caller-saved colors on ties.
    PBQP::Vector cost(1 + std::popcount(mask), 0);
    cost[0] = std::max(1u, iv.priority);
    Item item{0, &iv, {}};
    for (unsigned i = 0; i < std::bit_width(all); ++i) {
      unsigned r = (callee + i) % std::bit_width(all);
      if (mask & (1u << r))
        item.regs.push_back(r);
    }
    item.id = graph.addNode(std::move(cost));
    unsigned n = nodes.size();
    for (auto seg : iv.live) {
      for (int k = seg.start; k <= seg.end; ++k) {
        for (unsigned j : active[k]) {
          if (j == n || seen[j] == n)
            continue;
          seen[j] = n;
          auto &prev = nodes[j];
          PBQP::Matrix edge(prev.regs.size() + 1, item.regs.size() + 1, 0);
          bool conflict = false;
          for (unsigned a = 0; a < prev.regs.size(); ++a)
            for (unsigned b = 0; b < item.regs.size(); ++b)
              if (prev.regs[a] == item.regs[b]) {
                edge[a + 1][b + 1] = std::numeric_limits<float>::infinity();
                conflict = true;
              }
          if (conflict)
            graph.addEdge(prev.id, item.id, std::move(edge));
        }
        active[k].push_back(n);
      }
    }
    nodes.push_back(std::move(item));
  }
  // Second control: discourage different colors across hot phi edges.
  // A hard interference already rules out sharing, so skip that pair.
  if (std::getenv("FIAT_PBQP_PHI")) {
    DenseMap<V, unsigned> index;
    for (unsigned j = 0; j < nodes.size(); ++j)
      index[nodes[j].range->val] = j;
    std::map<std::pair<unsigned, unsigned>, unsigned> weights;
    for (unsigned j = 0; j < nodes.size(); ++j) {
      auto *phi = dyn_cast<PHINode>(nodes[j].range->val);
      if (!phi)
        continue;
      for (unsigned k = 0; k < phi->getNumIncomingValues(); ++k) {
        auto it = index.find(phi->getIncomingValue(k));
        if (it != index.end() && it->second != j)
          weights[std::minmax(it->second, j)] +=
              1 + heat.lookup({phi->getIncomingBlock(k), phi->getParent()});
      }
    }
    for (auto [pair, weight] : weights) {
      auto &l = nodes[pair.first], &r = nodes[pair.second];
      if (graph.findEdge(l.id, r.id) != PBQP::GraphBase::invalidEdgeId())
        continue;
      PBQP::Matrix cost(l.regs.size() + 1, r.regs.size() + 1, 128 * weight);
      for (unsigned a = 0; a < l.regs.size(); ++a)
        for (unsigned b = 0; b < r.regs.size(); ++b)
          if (l.regs[a] == r.regs[b])
            cost[a + 1][b + 1] = 0;
      graph.addEdge(l.id, r.id, std::move(cost));
    }
  }
  auto solution = PBQP::RegAlloc::solve(graph);
  for (auto &node : nodes) {
    auto choice = solution.getSelection(node.id);
    if (!choice) {
      spills.push_back(node.range);
      continue;
    }
    require(choice <= node.regs.size(), "bad PBQP color");
    unsigned r = node.regs[choice - 1];
    for (auto seg : node.range->live)
      for (int k = seg.start; k <= seg.end; ++k) {
        require(!(occupied[k] & (1u << r)), "PBQP conflict");
        occupied[k] |= 1u << r;
      }
    slot[node.range->val] = -1 - int(r);
    if (r < callee)
      used = std::max(used, r + 1);
  }
  errs() << "pbqp " << f.getName() << " " << nodes.size() << " " << spills.size() << "\n";
}
} // namespace allocation_bench
