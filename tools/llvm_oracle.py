"""Offline RV64 regional search. No compiler output, profiles or fitted rules."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cache
import operator
import random

import z3

from function_costs import cost
from function_folds import encode
from llvm_covers import EXPRESSIONS, dag, defined

X, Y = dag.X, dag.Y
MASK = (1 << 64) - 1
# Concrete interpreter for flat binary BV terms, keyed by SMT primitive.
OPS = {z3.Z3_OP_BADD: operator.add, z3.Z3_OP_BSUB: operator.sub,
       z3.Z3_OP_BAND: operator.and_, z3.Z3_OP_BOR: operator.or_,
       z3.Z3_OP_BXOR: operator.xor, z3.Z3_OP_BMUL: operator.mul}
PROBES = ((0xf093c467512838af, 0x17845a76bd23efcc),
          (0x4321ef8776543210, 0x81b272ff1025b467),
          (0xffffffffffffffff, 1), (1, 0xffffffffffffffff),
          (0, 0x8000000000000000), (0x282fa07731c906ec, 0xac20d7735ebf1009))


def check(a, b, failures=None):
    solver = z3.SolverFor("QF_BV")
    solver.set(rlimit=500000)
    solver.add(a != b)
    result = solver.check()
    if result == z3.sat and failures is not None:
        model = solver.model()
        failures.append(tuple(model.eval(t, model_completion=True).as_long() for t in (X, Y, b)))
    return result


@dataclass
class Form:
    head: str
    term: object
    price: int
    execute: object
    symmetric: bool


def discover():
    lib = dag.means.Lib("lib/rv64.fi")
    source = dag.means.Lib("lib/llvm.fi")
    forms = {}
    for m in lib.meanings():
        if [p[2] for p in m.pat if p[0] == "cap"] != ["reg"] * 3:
            continue
        stmt = m.head + " x12, x10, x11"
        try:
            t = dag.term(dag.project(lib, stmt, m, 4, 12), (10, 11), False)
        except (ValueError, KeyError):
            continue
        fn = OPS.get(t.decl().kind())
        if not fn or not t.arg(0).eq(X) or not t.arg(1).eq(Y):
            continue
        price = cost(lib, stmt)[0]
        assert price > 0
        forms[m.head] = Form(m.head, t, price, fn, check(t, dag.apply(t, Y, X)) == z3.unsat)
    # Match source operations by meaning, independently of target spelling.
    sources = {}
    for m in source.meanings():
        if not m.head.startswith("llvm.") or [p[2] for p in m.pat if p[0] == "cap"] != ["reg"]*3:
            continue
        op = m.head[5:]
        if op not in EXPRESSIONS:
            continue
        valid, t = defined(source, op)
        if check(valid, z3.BoolVal(True)) != z3.unsat:
            continue
        for f in forms.values():
            if f.price == 1 and check(t, f.term) == z3.unsat:
                sources[op] = (f.head, t)
                break
    return lib, forms, sources


def corpus(sources, count, seed):
    rng = random.Random(seed)
    for size in (5, 8, 12, 20):
        for _ in range(count):
            # Every step consumes its predecessor. Older references create
            # sharing. No filtering by reducibility or observed code quality.
            region = []
            for i in range(size):
                a, b = i + 1, rng.randrange(i + 1) if i else 0
                if rng.getrandbits(1):
                    a, b = b, a
                region.append((rng.choice(sorted(sources)), a, b))
            yield region


def order(tree):
    # Hash-consed postorder. Leaves 0 and 1 denote the ABI arguments.
    ids = {0: 0, 1: 1}
    code = []

    def visit(t):
        if t not in ids:
            op, a, b = t
            code.append((op, visit(a), visit(b)))
            ids[t] = len(code) + 1
        return ids[t]

    visit(tree)
    return code


def enumerate_dags(forms, limit, observe):
    """Enumerate every connected straight-line DAG through the price bound."""
    counts = Counter()
    trees = [0, 1]
    samples = list(zip(*PROBES))

    def walk(price, pending, budget):
        n = len(trees)
        for f in forms.values():
            new = price + f.price
            if new > budget:
                continue
            for i in range(n):
                for j in range(i if f.symmetric else 0, n):
                    unused = pending & ~(1 << i | 1 << j)
                    # Each future binary node can reduce the number of
                    # unconsumed roots by at most one.
                    if unused.bit_count() > budget - new:
                        continue
                    values = tuple(f.execute(a, b) & MASK for a, b in zip(samples[i], samples[j]))
                    tree = (f.head, trees[i], trees[j])
                    if not unused and new == budget:
                        counts[new] += 1
                        observe(new, values, tree)
                    if new < budget:
                        trees.append(tree)
                        samples.append(values)
                        walk(new, unused | 1 << n, budget)
                        samples.pop()
                        trees.pop()

    for budget in range(1, limit + 1):
        walk(0, 0, budget)
    return counts


def solve(lib, forms, sources, regions, limit=4):
    targets = defaultdict(dict)
    goals = []
    for region in regions:
        terms = [X, Y]
        for op, a, b in region:
            t = dag.apply(sources[op][1], terms[a], terms[b])
            terms.append(t)
            sig = tuple(z3.simplify(dag.apply(t, dag.val(x), dag.val(y))).as_long()
                        for x, y in PROBES)
            targets[sig][t.get_id()] = t
        goals.append(terms)

    @cache
    def symbolic(tree):
        if isinstance(tree, int):
            return (X, Y)[tree]
        op, a, b = tree
        return dag.apply(forms[op].term, symbolic(a), symbolic(b))

    move = cost(lib, "addi x10, x11, 0")[0]

    def score(tree):
        return move if tree == 1 else sum(forms[op].price for op, _, _ in order(tree))

    best, unknown, proofs = {}, {}, Counter()

    failures = defaultdict(list)
    exhausted = Counter()

    def concrete(tree, x, y):
        if isinstance(tree, int):
            return (x, y)[tree]
        op, a, b = tree
        return forms[op].execute(concrete(a, x, y), concrete(b, x, y)) & MASK

    def observe(price, sig, tree):
        for key, t in targets.get(sig, {}).items():
            # Bound repeated inconclusive queries. The first unknown already
            # weakens the lower bound for all remaining (cost-ordered) DAGs.
            if exhausted[key] >= 4:
                continue
            if key in best and best[key][0] <= price:
                continue
            if any(concrete(tree, x, y) != want for x, y, want in failures[key]):
                continue
            result = check(symbolic(tree), t, failures[key])
            proofs[str(result)] += 1
            if result == z3.unsat:
                best[key] = price, tree
            elif result == z3.unknown:
                exhausted[key] += 1
                unknown[key] = min(price, unknown.get(key, limit+1))

    for i, sig in enumerate(zip(*PROBES)):
        observe(score(i), sig, i)
    counts = enumerate_dags(forms, limit, observe)
    answers = []
    for region, terms in zip(regions, goals):
        plans = [0, 1]
        original = [0, 1]
        for (op, a, b), t in zip(region, terms[2:]):
            head = sources[op][0]
            original.append((head, original[a], original[b]))
            choices = [(head, plans[a], plans[b]), original[-1]]
            if t.get_id() in best:
                choices.insert(0, best[t.get_id()][1])
            plans.append(min(choices, key=score))
        plan = plans[-1]
        key = terms[-1].get_id()
        upper = score(plan)
        lower = min(upper, limit + 1, unknown.get(key, limit+1))
        answers.append((plan, lower, upper))
    return answers, counts, proofs


def emit(lib, forms, plan):
    """Allocate caller-saved registers, then recheck physical instruction effects."""
    regs = [10, 11]
    free = [5, 6, 7, *range(12, 18), *range(28, 32)]
    code = order(plan)
    uses = Counter(v for _, a, b in code for v in (a, b))
    lines = []
    for k, (head, a, b) in enumerate(code):
        d = 10 if k == len(code)-1 else free.pop()
        stmt = f"{head} x{d}, x{regs[a]}, x{regs[b]}"
        lines.append(stmt)
        raw = dag.project(lib, stmt, lib.find(stmt)[0], 4, d)
        ids = list(dict.fromkeys((regs[a], regs[b])))
        actual = dag.term(raw, ids, False)
        expected = dag.apply(forms[head].term, X, X if a == b else Y)
        assert check(actual, expected) == z3.unsat
        regs.append(d)
        for v in (a, b):
            uses[v] -= 1
            if not uses[v] and v >= 2:
                free.append(regs[v])
    if plan == 1:
        stmt = "addi x10, x11, 0"
        raw = dag.project(lib, stmt, lib.find(stmt)[0], 4, 10)
        assert check(dag.term(raw, [11]), X) == z3.unsat
        lines.append(stmt)
    return lines
