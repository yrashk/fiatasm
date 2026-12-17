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
        returns = {}
        def visit(state, steps, cost):
            valid = sum(1 << i for i in range(n) if state[i] == i)
            live = valid
            while True:
                available = [(i, v) for i, v in enumerate(state) if v >= 0 and not live >> i & 1]
                for r, value in available:
                    # Also keep the best way to finish in each ABI home.
                    # The first scratch can be bound to a free return register.
                    if not live and r <= n:
                        rank = (cost, len(steps), len(state)-state.count(-1)-n, r, -1, steps)
                        if (value, r) not in returns or rank < returns[value, r]:
                            returns[value, r] = rank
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
        return table, returns

    plans = {(): 0}
    def intern(rank):
        _, _, scratch, r, p, steps = rank
        return plans.setdefault((scratch, r, max(p, 0), steps), len(plans))

    # Enumerate ordered edges into q and r over x,y,z,p,q. Retain every
    # connected wiring with distinct operands and a single use of q.
    shapes = []
    index = [-1]*400
    for u, v in itertools.permutations(range(4), 2):
        for w, t in itertools.permutations(range(5), 2):
            if 4 in (w, t) and 3 in (u, v, w, t):
                index[(u*4+v)*25 + w*5+t] = len(shapes)
                shapes.append((u, v, w, t))
    rows = {(0,)*20: 0}
    grid = []
    count = shared = direct = 0
    tables = {n: candidates(n) for n in (2, 3)}
    for a, b, c in itertools.product(ops, repeat=3):
        baseline = tuple(map(sum, zip(prices[a], prices[b], prices[c])))
        first = combine(a, 0, 1)
        for u, v, w, t in shapes:
            n = 3 if 2 in (u, v, w, t) else 2
            table, returns = tables[n]
            ids = [0, 1, 2, first]
            ids.append(combine(b, ids[u], ids[v]))
            result = combine(c, ids[w], ids[t])
            row = [0]*20
            for live in range(1 << n):
                for keep in (False, True):
                    rank = table.get((live, first if keep else -1, result))
                    if rank is None or rank[0] >= baseline:
                        continue
                    row[live+8*keep] = intern(rank)
                    count += 1
                    shared += keep
            if row[0]:
                best = table[0, -1, result]
                moved = tuple(a+b for a, b in zip(best[0], prices["copy"]))
                for home in range(n+1):
                    alt = returns.get((result, home))
                    if home != best[3] and alt and alt[0] < moved:
                        row[16+home] = intern(alt)
                        direct += 1
            grid.append(rows.setdefault(tuple(row), len(rows)))

    assert len(plans) < 65536 and len(rows) < 65536 and len(shapes) < 128
    print("constexpr unsigned graphShapes =", len(shapes), ";")
    print("constexpr int8_t graphShape[] = {" + ",".join(map(str, index)) + "};")
    print("constexpr unsigned graphOps =", len(ops), ";")
    print("constexpr int graphId[] = {" + ",".join(str(op_ids.get(n, -1)) for n in names) + "};")
    print("constexpr uint16_t graphGrid[] = {" + ",".join(map(str, grid)) + "};")
    print("constexpr uint16_t graphRows[][20] = {")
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
    return len(grid), count, shared, len(plans)-1, direct
