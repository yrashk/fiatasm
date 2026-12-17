"""Offline experiment. Mine two live outputs from three-operation SSA graphs."""

from collections import defaultdict

import z3

from function_costs import cost
from function_folds import encode, run
from llvm_memory import means
from llvm_predicates import X, Y, ZERO, binary_domains, conditions
from llvm_strength import prove


def signature(expr):
    values = [0, 1, 2, 3, 1 << 63, (1 << 63) - 1, -1, -3]
    samples = [z3.BitVecVal(v, 64) for v in values]
    bits = 0
    for x in samples:
        for y in samples:
            value = z3.simplify(z3.substitute(expr, (X, x), (Y, y)))
            assert z3.is_true(value) or z3.is_false(value)
            bits = bits * 2 + z3.is_true(value)
    return bits


def producers(lib, branches):
    heads = {r.head for r in lib.rules if r.meaning and
             [p[2] for p in r.pat if p[0] == "cap"] == ["reg", "reg"]}
    for head in sorted(heads):
        stmt = head + " rax, rcx"
        if not lib.find(stmt):
            continue
        body = lib.bind(*lib.find(stmt))
        if any(a[0] not in ("wtmp", "wst", "wreg") for a in body):
            continue
        try:
            paths = run(lib, stmt)
        except KeyError:  # Unsupported symbolic primitive.
            continue
        if len(paths) != 1:
            continue
        guard, state, pc, trap = paths[0]
        if (guard or trap or pc != 4 or state.undef_when or state.mem != "init_mem"
                or set(state.regs) != {("reg", 0), ("reg", 1)}
                or state.regs["reg", 1] != "init_r1"
                or set(state.scalars) - {"cf", "of", "sf", "zf", "pf", "af"}):
            continue
        term = state.term(state.get("reg", 0))
        decls = {"init_r0": X, "init_r1": Y}
        if "init_" in term.replace("init_r0", "").replace("init_r1", ""):
            continue
        if "undef_" in term or "init_r0" not in term or "init_r1" not in term:
            continue
        value = z3.parse_smt2_string(f"(assert (= {term} init_r0))", decls=decls)[0].arg(0)
        flags = defaultdict(list)
        for cc, expr in conditions(lib, branches, state, decls):
            flags[signature(expr)].append((cc, expr))
        yield head, cost(lib, stmt), value, flags


def mine():
    lib = means.Lib("lib/x64.fi")
    jumps = sorted({r.head + " 512" for r in lib.rules if r.meaning and len(r.pat) == 2
                    and r.pat[1][0] == "cap" and r.pat[1][2] is None
                    and "'pc'" in str(r.meaning.body)})
    branches = {s: raw[1] & 15 for s, raw in encode("x64", jumps).items()
                if len(raw) == 6 and raw[0] == 15 and raw[1] >> 4 == 8}
    targets, comparisons = binary_domains(lib)
    compare = cost(lib, "cmp rax, rcx")
    for head, price, value, flags in list(producers(lib, branches)):
        for first, (z, p) in sorted(targets.items()):
            if not prove(value != z):
                continue
            for second, (op, q) in sorted(targets.items()):
                if price >= tuple(map(sum, zip(p, q, compare))):
                    continue
                for arg, v in (("x", X), ("y", Y)):
                    w = z3.substitute(op, (X, z), (Y, v))
                    for rhs, bound in (("0", ZERO), ("x", X), ("y", Y), ("z", z)):
                        for pred, cmp in sorted(comparisons.items()):
                            goal = z3.substitute(cmp, (X, w), (Y, bound))
                            stamp = signature(goal)
                            if stamp in (0, (1 << 64) - 1):
                                continue
                            for cc, expr in flags.get(stamp, ()):
                                if prove(z3.Or(value != z, expr != goal), limit=1000000):
                                    print(first, second, arg, pred, rhs, head, cc)
                                    break


if __name__ == "__main__":
    mine()
