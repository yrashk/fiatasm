"""Mine small register graphs offline using verified leaf forms."""

import itertools
from functools import lru_cache

import z3

from llvm_strength import prove


def generate(names, selected, targets, independent, x, y):
    # Every form here has already passed the per-binding checks, including
    # aliases. Exclude partial operations: this table has no path guards.
    ops = [n for n in names if n != "copy" and n in targets and prove(z3.Not(targets[n][0]))]
    inputs = (x, y, z3.BitVec("leaf_z", 64))
    op_ids = {n: i for i, n in enumerate(ops)}
    prices = {n: selected[n][0][0] for n in ops + ["copy"]}
    forms = {n: names.index(n) for n in prices}
    # Concrete signatures select possible equivalences. Only an UNSAT
    # counterexample query merges distinct symbolic expressions.
    values = list(inputs)
    buckets = {}
    probes = [(0, 1, -1), (-1, 0, 1), (3, -5, 17), (103, 73, 25),
              (0x243f6a8885a308d3, 0x13198a2e03707344, 0xa4093822299f31d0)]
    bindings = [tuple((v, z3.BitVecVal(k, 64)) for v, k in zip(inputs, row)) for row in probes]

    for i, v in enumerate(values):
        sig = tuple(z3.simplify(z3.substitute(v, *env)).as_long() for env in bindings)
        buckets[sig] = [i]

    @lru_cache(None)
    def combine(name, a, b):
        if name == "copy":
            return b
        expr = targets[name][1]
        term = z3.simplify(z3.substitute(expr, (x, values[a]), (y, values[b])))
        sig = tuple(z3.simplify(z3.substitute(term, *env)).as_long() for env in bindings)
        bucket = buckets.setdefault(sig, [])
        for i in bucket:
            if term.eq(values[i]) or prove(term != values[i]):
                return i
        bucket.append(len(values))
        values.append(term)
        return len(values)-1

    def actions(state):
        defined = [i for i, v in enumerate(state) if v >= 0]
        # Allocate scratch slots in first-use order.
        destinations = defined + ([state.index(-1)] if -1 in state else [])
        for name in prices:
            free = selected[name][1] in independent
            for a, b in itertools.product(defined, repeat=2):
                if name == "copy" and a != 0:
                    continue
                value = combine(name, state[a], state[b])
                for d in destinations if free or name == "copy" else [a]:
                    if value != state[d]:
                        yield (forms[name], d, a, b), prices[name], state[:d]+(value,)+state[d+1:]

    def candidates(n):
        """Keep independent homes for every live value, including the result."""
        table = {}
        def visit(state, steps, cost):
            valid = sum(1 << i for i in range(n) if state[i] == i)
            live = valid
            while True:
                available = [(i, v) for i, v in enumerate(state) if v >= 0 and not live >> i & 1]
                for r, value in available:
                    for p, other in [(-1, -1)] + available:
                        if r == p:
                            continue
                        key = live, other, value
                        rank = (cost, len(steps), len(state)-state.count(-1)-n, r, p, steps)
                        if key not in table or rank < table[key]:
                            table[key] = rank
                if not live:
                    break
                live = (live-1) & valid
            if len(steps) < 2:
                for step, price, after in actions(state):
                    visit(after, steps+(step,), tuple(a+b for a, b in zip(cost, price)))
        visit(tuple(range(n))+(-1, -1), (), (0, 0))
        return table

    plans = {(): 0}
    rows = {(0,)*16: 0}
    grid = []
    count = shared = 0
    tables = {n: candidates(n) for n in (2, 3)}
    for a, b, c in itertools.product(ops, repeat=3):
        baseline = tuple(map(sum, zip(prices[a], prices[b], prices[c])))
        first = combine(a, 0, 1)
        for z, rev_b, rev_c in itertools.product(range(3), range(2), range(2)):
            n = 3 if z == 2 else 2
            second = combine(b, z, first) if rev_b else combine(b, first, z)
            result = combine(c, second, first) if rev_c else combine(c, first, second)
            row = [0]*16
            for live in range(1 << n):
                for keep in (False, True):
                    rank = tables[n].get((live, first if keep else -1, result))
                    if rank is None or rank[0] >= baseline:
                        continue
                    _, _, scratch, r, p, steps = rank
                    plan = scratch, r, max(p, 0), steps
                    row[live+8*keep] = plans.setdefault(plan, len(plans))
                    count += 1
                    shared += keep
            grid.append(rows.setdefault(tuple(row), len(rows)))

    assert len(plans) < 65536 and len(rows) < 65536
    print("constexpr unsigned graphOps =", len(ops), ";")
    print("constexpr int graphId[] = {" + ",".join(str(op_ids.get(n, -1)) for n in names) + "};")
    print("constexpr uint16_t graphGrid[] = {" + ",".join(map(str, grid)) + "};")
    print("constexpr uint16_t graphRows[][16] = {")
    for row in rows:
        print("  {" + ",".join(map(str, row)) + "},")
    print("};")
    print("struct GraphStep { uint8_t form, dst, a, b; };")
    print("constexpr struct GraphPlan { uint8_t scratch, r, p, count; GraphStep steps[2]; } graphPlans[] = {")
    print("  {},")
    for scratch, r, p, steps in list(plans)[1:]:
        data = ",".join("{" + ",".join(map(str, step)) + "}" for step in steps)
        print(f"  {{{scratch},{r},{p},{len(steps)},{{{data}}}}},")
    print("};")
    return len(grid), count, shared, len(plans)-1
