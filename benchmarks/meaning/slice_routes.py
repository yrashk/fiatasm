"""Discover ways to produce several slices of one zero-extended word.

Run with PYTHONPATH=tools. Observe the full GPR and allow dead arithmetic
flags. A route describes value dependencies. It makes no claim that the
register allocator can destroy a predecessor or that a narrow machine
instruction can replace a wide one.
"""

from itertools import product

import z3

import means
from function_costs import cost
from llvm_compact import result
from llvm_strength import prove

R0 = z3.BitVec("init_r0", 64)


def operations(lib, width):
    heads = sorted({r.head for r in lib.rules if r.meaning and
                    [p[2] for p in r.pat if p[0] == "cap"] == ["reg", None]})
    for head in heads:
        for k in range(1, width):
            stmt = f"{head} rax, {k}"
            if not lib.find(stmt):
                continue
            try:
                expr = result(lib, stmt)
            except KeyError:
                continue
            if expr is None or "undef_" in expr:
                continue
            try:
                term = z3.parse_smt2_string(f"(assert (= {expr} init_r0))",
                                            decls={"init_r0": R0})[0].arg(0)
            except z3.Z3Exception:
                # Reads additional state, e.g. carry.
                continue
            yield stmt, term, cost(lib, stmt)


def routes(width=32, step=8):
    """Choose the cheapest full-result instruction for each ordered edge."""
    assert 0 < step < width <= 64 and width % step == 0
    original = z3.ZeroExt(64 - width, z3.BitVec("input", width))
    targets = [z3.LShR(original, n) for n in range(0, width, step)]
    edges = [[] for _ in targets]
    lib = means.Lib("lib/x64.fi")
    for stmt, term, price in operations(lib, width):
        for i, src in enumerate(targets[:-1]):
            actual = z3.simplify(z3.substitute(term, (R0, src)))
            for j in range(i + 1, len(targets)):
                if prove(actual != targets[j]):
                    edges[j].append((i, price, stmt))
    for j, choices in enumerate(edges[1:], 1):
        best = {}
        for i, price, stmt in choices:
            if i not in best or price < best[i][0]:
                best[i] = (price, [stmt])
            elif price == best[i][0]:
                best[i][1].append(stmt)
        edges[j] = [(i, *best[i]) for i in sorted(best)]
    yield from product(*edges[1:])


if __name__ == "__main__":
    for route in routes():
        print(route)
