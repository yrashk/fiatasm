"""Infer conservative unsigned result sizes by checking the LLVM meanings.

Run with PYTHONPATH=tools. Emit a C++ transfer table for experiments
with scalar i64 values. Entries are indices into the ordered width
lattice. Columns after the variable right-hand buckets represent
literal shift amounts 0..63 and apply only to shifts.
"""

import argparse

import z3
from llvm_covers import defined
from llvm_predicates import X, Y, dag, binary_domains
from llvm_strength import prove

widths = [0, 1, *range(8, 65, 8)]


def bounded(a, bits):
    if bits == 64:
        return a
    return a & ((1 << bits) - 1)


def transfer(guard, term, a, b, constant):
    x = bounded(X, a)
    y = z3.BitVecVal(b, 64) if constant else bounded(Y, b)
    g = z3.simplify(z3.substitute(guard, (X, x), (Y, y)))
    out = z3.simplify(z3.substitute(term, (X, x), (Y, y)))
    # Search a finite lattice. Only a checked upper bound can replace top.
    # A resource limit may skip a tighter bound. The full-width top element
    # is always valid, and only UNSAT lowers the upper endpoint.
    lo, hi = -1, len(widths) - 1
    while hi > lo + 1:
        mid = (lo + hi) // 2
        if prove(z3.And(g, z3.LShR(out, widths[mid]) != 0), limit=30000):
            hi = mid
        else:
            lo = mid
    return hi


def machine(term, guard, shift):
    # Mask only the machine shift count. Require agreement on every
    # defined LLVM input and totality after masking.
    if not shift:
        if not prove(z3.Not(guard)):
            raise ValueError("expected a total binary operation")
        return term
    result = z3.substitute(term, (Y, Y & 63))
    ok = z3.substitute(guard, (Y, Y & 63))
    if not prove(z3.Or(z3.Not(ok), z3.And(guard, term != result))):
        raise ValueError("unchecked count representation")
    return result


def exact(term, a, b, constant):
    # The image of bounded() contains every value of the bucket.
    # Binary search maintains a sufficient upper endpoint and a
    # counterexample to every smaller endpoint below lo.
    x = bounded(X, a)
    y = z3.BitVecVal(b, 64) if constant else bounded(Y, b)
    result = z3.simplify(z3.substitute(term, (X, x), (Y, y)))
    # A concrete value witnessing a set bit can rule out small buckets
    # before asking the universal question. It cannot certify an upper bound.
    ones = z3.BitVecVal(-1, 64)
    example = z3.simplify(z3.substitute(result, (X, ones), (Y, ones)))
    lo = sum(width < example.as_long().bit_length() for width in widths) - 1
    hi = len(widths) - 1
    while hi > lo + 1:
        mid = (lo + hi) // 2
        solver = z3.SolverFor("QF_BV")
        solver.set(rlimit=3000000)
        solver.add(z3.UGT(result, (1 << widths[mid]) - 1))
        answer = solver.check()
        if answer == z3.unsat:
            hi = mid
        elif answer == z3.sat:
            lo = mid
        else:
            raise ValueError(f"inconclusive transfer at {a}, {b}, literal={constant}")
    return hi


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exact", action="store_true",
                        help="require the tightest bucket and validate masked shifts")
    args = parser.parse_args()
    ir = dag.means.Lib("lib/llvm.fi")
    native = dag.means.Lib("lib/x64.fi")
    # Restrict the domain to operators with costed native matches and
    # the three partial LLVM shifts. The table tracks value bits only.
    ops, _ = binary_domains(native)
    terms = [*sorted(ops), "shl", "lshr", "ashr"]
    print("static constexpr unsigned widthBuckets[] = {", ", ".join(map(str, widths)), "};")
    print("static int widthOperator(int op){switch(op){")
    for i, op in enumerate(terms):
        enum = {"lshr": "LShr", "ashr": "AShr", "shl": "Shl"}.get(op, op.capitalize())
        print(f"case Instruction::{enum}:return {i};")
    print("default:return -1;}}")
    print(f"static constexpr int firstShift={len(ops)};")
    print(f"static constexpr uint8_t widthTransfers[][{len(widths)}][{len(widths)+64}]={{")
    for op in terms:
        g, t = defined(ir, op)
        if args.exact:
            full = machine(t, g, op not in ops)

        def lookup(a, b, literal):
            return exact(full, a, b, literal) if args.exact else transfer(g, t, a, b, literal)

        print("{ //", op, flush=True)
        for a in widths:
            row = [lookup(a, b, False) for b in widths]
            if op not in ops:
                row += [lookup(a, b, True) for b in range(64)]
            print("  {", ", ".join(str(n) for n in row), " },")
        print("},")
    print("};")


if __name__ == "__main__":
    main()
