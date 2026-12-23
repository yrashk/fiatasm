"""Search for one read and one shift feeding an accumulator.

Run with PYTHONPATH=tools. Model a single memory snapshot, a live
64-bit integer result and dead flags. The caller must establish that
the reads can be joined without crossing a memory or control effect.
"""

import z3

from llvm_bitstream import X as DATA, N as COUNT, candidates
from llvm_covers import defined
from llvm_memory import BASE, cost, load, means, prove, pure_reads
from llvm_predicates import X, Y, binary_domains


def apply(term, a, b):
    return z3.substitute(term, (X, a), (Y, b))


def search():
    lib = means.Lib("lib/x64.fi")
    src = means.Lib("lib/llvm.fi")
    valid, shift = defined(src, "shl")
    ops, _ = binary_domains(lib)
    reads = [r for d in ("rax", "eax") for r in pure_reads(lib, d, "rbx")]
    forms = list(candidates(64))
    acc = z3.BitVec("acc", 64)
    n = z3.BitVec("n", 32)
    k = z3.ZeroExt(32, n)
    for width in (1, 2, 4):
        lo = z3.ZeroExt(64 - width * 8, load(width))
        hi = z3.substitute(lo, (BASE, BASE + width))
        for word, stmt, size in reads:
            if size != width * 2:
                continue
            for price, expr in forms:
                joined = z3.substitute(expr, (DATA, word), (COUNT, k))
                # First require a representation of the sum of the
                # two shifted lanes. Check count zero as a cheap filter
                # before proving the identity for all defined counts.
                for delta in range(64):
                    second = z3.ZeroExt(32, n + delta)
                    scope = z3.And(apply(valid, lo, k), apply(valid, hi, second))
                    a, b = apply(shift, lo, k), apply(shift, hi, second)
                    add = ops["add"][0]
                    ref = apply(add, a, b)
                    zero = z3.substitute(joined != ref, (n, z3.BitVecVal(0, 32)))
                    if not prove(zero, "QF_ABV", 3000000):
                        continue
                    if not prove(z3.And(scope, joined != ref), "QF_ABV", 3000000):
                        continue
                    for name, (op, amount) in sorted(ops.items()):
                        full = apply(op, apply(op, acc, a), b)
                        compact = apply(op, acc, joined)
                        if prove(z3.And(scope, full != compact), "QF_ABV", 3000000):
                            yield width, delta, name, stmt, price[2], tuple(
                                x + y + z for x, y, z in zip(cost(lib, stmt), price[:2], amount, strict=True))


if __name__ == "__main__":
    rows = list(search())
    if not rows:
        raise ValueError("no proven shifted reads")
    for row in rows:
        print(*row)
