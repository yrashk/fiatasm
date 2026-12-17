// RV64 regional matcher. A fact names two earlier SSA values and a
// proved function of them. Each plan mask is the set of paid operations.
#include "llvm_regional.h"

struct RVRegion {
  static constexpr unsigned limit = 24, inputs = 8;
  struct Node {
    unsigned op, a, b;
    uint64_t mask;
  } nodes[64];
  struct Fact { unsigned char x, y, state; };
  struct Row {
    Fact facts[6];
    unsigned count, plan, uses, deps;
  } rows[limit + inputs];
  Value *values[limit + inputs];
  unsigned leaves = 0, length = 0, next = inputs, result = 0;

  static bool eligible(Instruction &i) {
    return i.getType()->isIntegerTy(64) && regionalOp(i.getOpcode()) >= 0;
  }

  unsigned lookup(Value *v, bool partial) {
    for (unsigned i = inputs + length; i > inputs; --i)
      if (values[i - 1] == v)
        return i - 1;
    for (unsigned i = 0; i < leaves; ++i)
      if (values[i] == v)
        return i;
    if (leaves == inputs || (isa<Constant>(v) && !(partial && isa<ConstantInt>(v))))
      return 255;
    values[leaves] = v;
    rows[leaves] = {{}, 0, leaves, 0, 1u << leaves};
    nodes[leaves].mask = 0;
    return leaves++;
  }

  unsigned join(unsigned op, unsigned a, unsigned b) {
    unsigned id = next++;
    nodes[id] = {op, a, b, nodes[a].mask | nodes[b].mask | (uint64_t(1) << id)};
    return id;
  }

  unsigned build(unsigned id, unsigned x, unsigned y) {
    if (id < 2)
      return rows[id ? y : x].plan;
    auto p = regionalPlans[id];
    unsigned a = build(p.a, x, y);
    return join(p.op, a, p.a == p.b ? a : build(p.b, x, y));
  }

  unsigned state(unsigned id, unsigned x, unsigned y) const {
    if (id == x || id == y)
      return id != x;
    auto &r = rows[id];
    for (unsigned i = 0; i < r.count; ++i)
      if (r.facts[i].x == x && r.facts[i].y == y)
        return r.facts[i].state;
    return 255;
  }

  bool append(Instruction &inst, bool rewrite, bool partial = false) {
    unsigned a = lookup(inst.getOperand(0), partial), b = lookup(inst.getOperand(1), partial);
    if (a == 255 || b == 255)
      return false;
    ++rows[a].uses;
    ++rows[b].uses;
    unsigned op = regionalOp(inst.getOpcode());
    auto &r = rows[inputs + length];
    values[inputs + length++] = &inst;
    r.count = r.uses = 0;
    r.deps = rows[a].deps | rows[b].deps;
    unsigned base = next;
    r.plan = join(op, rows[a].plan, rows[b].plan);
    if (!rewrite)
      return true;
    auto consider = [&](unsigned x, unsigned y) {
      if (r.count == std::size(r.facts))
        return;
      for (unsigned i = 0; i < r.count; ++i)
        if (r.facts[i].x == x && r.facts[i].y == y)
          return;
      unsigned l = state(a, x, y), h = state(b, x, y);
      if (l == 255 || h == 255)
        return;
      unsigned id = regionalNext[op][l][h];
      if (id == 255)
        return;
      r.facts[r.count++] = {uint8_t(x), uint8_t(y), uint8_t(id)};
      // Try a replacement in scratch slots. Commit only a strict saving.
      unsigned saved = next;
      unsigned candidate = build(id, x, y);
      next = saved;
      if (std::popcount(nodes[candidate].mask) < std::popcount(nodes[r.plan].mask)) {
        next = base;
        r.plan = build(id, x, y);
      }
    };
    consider(std::min(a, b), std::max(a, b));
    for (unsigned child : {a, b})
      for (unsigned i = 0; i < rows[child].count; ++i) {
        auto f = rows[child].facts[i];
        consider(f.x, f.y);
      }
    return true;
  }

  unsigned saved() const {
    unsigned paid = std::popcount(nodes[result].mask);
    return paid < length ? length - paid : 0;
  }

  // Keep independent users intact. Rebuilding must not increase the number
  // of uses of a boundary value, which could be LLVM undef.
  bool replace() {
    if (!saved())
      return false;
    for (unsigned i = inputs; i + 1 < inputs + length; ++i)
      if (!values[i]->hasNUses(rows[i].uses))
        return false;
    unsigned uses[inputs] = {};
    for (uint64_t m = nodes[result].mask; m; m &= m - 1) {
      auto &node = nodes[std::countr_zero(m)];
      for (unsigned v : {node.a, node.b})
        if (v < inputs && ++uses[v] > rows[v].uses)
          return false;
    }
    auto *root = cast<Instruction>(values[inputs + length - 1]);
    if (result < inputs && !root->hasOneUse())
      return false;
    Value *out[64];
    std::copy_n(values, leaves, out);
    IRBuilder<NoFolder> builder(root);
    for (uint64_t m = nodes[result].mask; m; m &= m - 1) {
      unsigned i = std::countr_zero(m);
      auto &node = nodes[i];
      auto op = static_cast<Instruction::BinaryOps>(regionalOps[node.op].opcode);
      out[i] = builder.CreateBinOp(op, out[node.a], out[node.b]);
    }
    root->replaceAllUsesWith(out[result]);
    for (unsigned i = inputs + length; i > inputs; --i)
      cast<Instruction>(values[i - 1])->eraseFromParent();
    return true;
  }
};

// Noncontiguous arithmetic slice. External instructions remain in place.
// An output can use any earlier output with the same parameter boundary.
struct RVPartial : RVRegion {
  unsigned roots[limit], plans[limit], live = 0, reused = 0;
  uint64_t paid = 0;

  unsigned choose(unsigned root) {
    auto &r = rows[root];
    unsigned best = r.plan;
    int cost = std::popcount(nodes[best].mask & ~paid);
    if (!cost)
      return best;
    for (unsigned k = 0; k < live; ++k) {
      auto &prev = rows[roots[k]];
      for (unsigned i = 0; i < r.count; ++i) {
        auto f = r.facts[i];
        for (unsigned j = 0; j < prev.count; ++j) {
          auto g = prev.facts[j];
          if (f.x != g.x || f.y != g.y)
            continue;
          unsigned rule = regionalPair[g.state][f.state];
          if (rule == 1) {
            ++reused;
            return plans[k];
          }
          if (!rule || cost <= 1)
            continue;
          rule -= 2;
          unsigned slots[] = {rows[f.x].plan, rows[f.y].plan, plans[k]};
          unsigned a = slots[rule / 3 % 3], b = slots[rule % 3];
          int price = 1 + std::popcount((nodes[a].mask | nodes[b].mask) & ~paid);
          if (price < cost && next < std::size(nodes)) {
            best = join(rule / 9, a, b);
            cost = price;
          }
        }
      }
    }
    reused += best != r.plan;
    return best;
  }

  unsigned replaceOutputs() {
    for (unsigned i = inputs; i < inputs + length; ++i) {
      if (values[i]->hasNUses(rows[i].uses))
        continue;
      unsigned p = choose(i);
      if (p < inputs && !values[i]->hasOneUse())
        return 0;
      roots[live] = i;
      plans[live++] = p;
      paid |= nodes[p].mask;
    }
    unsigned price = std::popcount(paid);
    if (!live || price >= length)
      return 0;

    // No new boundary dependencies (possible poison), and no extra
    // references to a parameter that might carry an undef choice.
    unsigned deps[64], uses[inputs] = {};
    for (unsigned i = 0; i < leaves; ++i)
      deps[i] = 1u << i;
    for (uint64_t m = paid; m; m &= m - 1) {
      unsigned i = std::countr_zero(m);
      auto &p = nodes[i];
      deps[i] = deps[p.a] | deps[p.b];
      for (auto v : {p.a, p.b})
        if (v < inputs)
          ++uses[v];
    }
    for (unsigned k = 0; k < live; ++k) {
      unsigned p = plans[k];
      if (deps[p] & ~rows[roots[k]].deps)
        return 0;
      if (p < inputs)
        ++uses[p];
    }
    for (unsigned i = 0; i < leaves; ++i)
      if (uses[i] > rows[i].uses)
        return 0;

    // Materialize only the unpaid dependencies of each escaping definition
    // at its original position, before any external consumer can run.
    Value *out[64];
    std::copy_n(values, leaves, out);
    uint64_t emitted = 0;
    for (unsigned k = 0; k < live; ++k) {
      auto *root = cast<Instruction>(values[roots[k]]);
      IRBuilder<NoFolder> builder(root);
      unsigned p = plans[k];
      for (uint64_t m = nodes[p].mask & ~emitted; m; m &= m - 1) {
        unsigned i = std::countr_zero(m);
        auto &node = nodes[i];
        auto op = static_cast<Instruction::BinaryOps>(regionalOps[node.op].opcode);
        out[i] = builder.CreateBinOp(op, out[node.a], out[node.b]);
      }
      emitted |= nodes[p].mask;
      root->replaceAllUsesWith(out[p]);
    }
    for (unsigned i = inputs + length; i > inputs; --i)
      cast<Instruction>(values[i - 1])->eraseFromParent();
    return length - price;
  }
};
