"""Infer conservative unsigned result sizes by checking the LLVM meanings.

Run with PYTHONPATH=tools. Emit a C++ transfer table for experiments
with scalar i64 values. Entries are indices into the ordered width
lattice. Columns after the variable right-hand buckets represent
literal shift amounts 0..63 and apply only to shifts.
"""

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


def main():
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
        print("{ //", op, flush=True)
        for a in widths:
            row = [transfer(g, t, a, b, False) for b in widths]
            if op not in ops:
                row += [transfer(g, t, a, b, True) for b in range(64)]
            print("  {", ", ".join(str(n) for n in row), " },")
        print("},")
    print("};")


if __name__ == "__main__":
    main()
