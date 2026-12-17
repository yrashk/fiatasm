"""Discover ALU + comparison covers from Fiat libraries, without a program corpus."""

import z3

from function_costs import cost
from function_folds import run
from llvm_covers import dag, defined
from llvm_strength import prove

X, Y = dag.X, dag.Y
ZERO = z3.BitVecVal(0, 64)


def binary_domains(lib):
    """Use only total binary SSA meanings. Keep an independent register baseline."""
    source = dag.means.Lib("lib/llvm.fi")
    values, comparisons = {}, {}
    for rule in source.rules:
        if not rule.meaning or not rule.head.startswith("llvm."):
            continue
        if [p[2] for p in rule.pat if p[0] == "cap"] != ["reg"] * 3:
            continue
        name = rule.head[5:]
        valid, term = defined(source, name)
        if not prove(z3.Not(valid)):
            continue
        if name.startswith("icmp."):
            comparisons[name[5:]] = term != 0
        else:
            values[name] = term

    # Match the cost baseline by effect, including different ISA spellings.
    from llvm_compact import matches
    costs = {}
    for head in sorted({r.head for r in lib.rules if r.meaning and
                        [p[2] for p in r.pat if p[0] == "cap"] == ["reg", "reg"]}):
        stmt = head + " rax, rcx"
        if not lib.find(stmt):
            continue
        body = lib.bind(*lib.find(stmt))
        if not any(a[0] == "wreg" for a in body) or any(
                a[0] not in ("wreg", "wtmp", "wst") for a in body):
            continue
        for op, target in values.items():
            try:
                equivalent = matches(lib, stmt, z3.substitute(target,
                    (X, z3.BitVec("init_r0", 64)), (Y, z3.BitVec("init_r1", 64))))
            except KeyError:  # Unsupported symbolic primitive.
                break
            if equivalent:
                price = cost(lib, stmt)
                costs[op] = min(price, costs.get(op, price))
    return {k: (v, costs[k]) for k, v in values.items() if k in costs}, comparisons


def conditions(lib, branches, state, decls, logic="QF_BV"):
    """Validate both polarities because layout can invert a branch."""
    by_cc = {}
    for jump, cc in branches.items():
        paths = run(lib, jump, state.copy())
        if [p[2] for p in paths] != [512, 4] or "undef_" in paths[0][0]:
            continue
        term = paths[0][0]
        for symbol in decls:
            term = term.replace(symbol, "")
        if "init_" in term:
            continue
        by_cc[cc] = z3.parse_smt2_string(f"(assert {paths[0][0]})", decls=decls)[0]
    for cc, cond in sorted(by_cc.items()):
        if cc ^ 1 in by_cc and prove(cond == by_cc[cc ^ 1], logic):
            yield cc, cond


def solve(pool, width, immediate, goal):
    """Synthesize the opcode, condition and small affine coefficients.

    Search over the canonical zero-extended homes. CEGIS may reject a valid
    cover when it runs out of rounds. Only an UNSAT mismatch admits one.
    """
    choice = z3.BitVec("choice", 8)
    a, b = z3.BitVecs("factor bias", 2)
    source = z3.SignExt(32, z3.Extract(31, 0, Y)) if width == 32 else Y
    literal = z3.SignExt(62, a) * source + z3.SignExt(62, b)
    fits = literal == z3.SignExt(32, z3.Extract(31, 0, literal))
    domain = z3.BoolVal(True) if width == 64 else z3.And(
        z3.ULT(X, 1 << width), z3.ULT(Y, 1 << width))
    bits = z3.BitVec("bits", 32)

    def at(expr, x, y):
        return z3.simplify(z3.substitute(expr, (X, x), (Y, y)))

    # Use one choice for all observations. Share the symbolic immediate
    # between the candidate instructions, never between different inputs.
    assert 0 < len(pool) < 256
    options = [z3.simplify(z3.substitute(c, (bits, z3.Extract(31, 0, literal))))
               for _, c in pool]
    mux = z3.Or(*(z3.And(choice == j, c) for j, c in enumerate(options)))
    solver = z3.Optimize()
    solver.set(rlimit=1000000)
    if immediate:
        solver.minimize(z3.BV2Int(b))
        solver.minimize(z3.BV2Int(a))
    solver.minimize(z3.BV2Int(choice))
    solver.add(z3.ULT(choice, len(pool)))

    def observe(x, y, seed=False):
        ok = at(mux, x, y) == at(goal, x, y)
        if immediate:
            legal = at(fits, x, y)
            ok = z3.And(legal, ok) if seed else z3.Implies(legal, ok)
        solver.add(ok)

    mask = (1 << width) - 1
    for u, v in [(0, 0), (0, 1), (1, 0), (1, 1), (2, 1), (-1, 1), (-1, 0),
                 (3, 3), (0, 5), (1 << (width - 1), 2)]:
        observe(z3.BitVecVal(u & mask, 64), z3.BitVecVal(v, 64), True)
    for _ in range(32):
        if solver.check() != z3.sat:
            break
        model = solver.model()
        pick = model.eval(choice).as_long()
        scale, bias = (model.eval(v, model_completion=True).as_signed_long() for v in (a, b))

        def bind(expr):
            return z3.simplify(z3.substitute(expr, (a, model[a]), (b, model[b])))
        check = z3.SolverFor("QF_BV")
        check.set(rlimit=200000)
        check.add(domain, bind(options[pick]) != goal)
        if immediate:
            check.add(bind(fits))
        status = check.check()
        if status == z3.unsat:
            return pool[pick][0], scale, bias
        if status != z3.sat:
            break
        counter = check.model()
        observe(*(counter.eval(v, model_completion=True) for v in (X, Y)))


def discover(targets, comparisons, candidates, test):
    rows = []
    for op, (term, combine) in sorted(targets.items()):
        baseline = combine[0] + test[0], combine[1] + test[1]
        for width in (8, 16, 32, 64):
            # Sign extending both sides preserves signed and unsigned order.
            value = z3.SignExt(64 - width, z3.Extract(width - 1, 0, term))
            for name, cmp in sorted(comparisons.items()):
                goal = z3.simplify(z3.substitute(cmp, (X, value), (Y, ZERO)))
                if z3.is_true(goal) or z3.is_false(goal):
                    continue
                for immediate in (False, True):
                    pool = sorted(((key, c) for key, c in candidates[immediate] if key[0] < baseline), key=lambda t: t[0])
                    if not pool:
                        continue
                    result = solve(pool, width, immediate, goal)
                    if result:
                        (_, cc, opcode, ext), factor, bias = result
                        rows.append((op, width, name, int(immediate), factor, bias, cc, opcode, ext))
    return rows


def shared_operands(targets, comparisons, candidates, compare):
    """Match predicates on the result and either input. Allow repeated registers."""
    rows = []
    for width in (8, 16, 32, 64):
        def widen(term):
            return z3.SignExt(64 - width, z3.Extract(width - 1, 0, term))

        mask = (1 << width) - 1
        points = [0, 1, 2, mask >> 1, 1 << (width - 1), mask]
        samples = [(z3.BitVecVal(u, 64), z3.BitVecVal(v, 64))
                   for u in points for v in points]

        def signature(expr):
            return tuple(z3.is_true(z3.simplify(z3.substitute(expr, (X, u), (Y, v))))
                         for u, v in samples)

        buckets = {}
        for key, expr in sorted(candidates, key=lambda item: item[0]):
            for left, right in ((0, 1), (1, 0), (0, 0), (1, 1)):
                wired = z3.substitute(expr, (X, (X, Y)[left]), (Y, (X, Y)[right]))
                buckets.setdefault(signature(wired), []).append((key, left, right, wired))
        domain = z3.And(z3.ULE(X, mask), z3.ULE(Y, mask))
        for op, (term, combine) in sorted(targets.items()):
            baseline = combine[0] + compare[0], combine[1] + compare[1]
            for name, cmp in sorted(comparisons.items()):
                for mode, operand in enumerate((X, Y), 2):
                    goal = z3.simplify(z3.substitute(cmp, (X, widen(term)), (Y, widen(operand))))
                    if z3.is_true(goal) or z3.is_false(goal):
                        continue
                    stamp = signature(goal)
                    # Leave apparent tautologies to constant folding.
                    if all(stamp) or not any(stamp):
                        continue
                    for key, left, right, wired in buckets.get(stamp, ()):
                        score, cc, opcode, ext = key
                        if score < baseline and prove(z3.And(domain, wired != goal), limit=1000000):
                            rows.append((op, width, name, mode, left, right, cc, opcode, ext))
                            break
    return rows
