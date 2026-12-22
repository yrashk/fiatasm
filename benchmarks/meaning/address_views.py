"""Search for byte-address views under the scalar loop contract in R239.

Use PYTHONPATH=tools. Work with 64-bit integral pointers, address space
zero and byte offsets. LLVM poison and pointer provenance are separate
obligations for the caller. No program or profile is read.
"""
from itertools import product

import z3

from llvm_predicates import X, Y, binary_domains, dag
from llvm_strength import prove


def discover(ops, extend):
    base, index = z3.BitVecs("base index", 64)
    old, new = z3.BitVecs("old new", 32)
    changed = z3.Bool("changed")

    def apply(op, a, b):
        return z3.substitute(ops[op][0], (X, a), (Y, b))

    def target(s):
        return apply("add", apply("add", base, index), extend(32, s))

    def view(op, state):
        return apply(op, base, extend(32, state))

    for pre, post in product(sorted(ops), repeat=2):
        first = view(pre, old)
        if not prove(apply(post, first, index) != target(old)):
            continue
        # A join forwards the previous view or builds it from an update.
        at_join = z3.If(changed, view(pre, new), first)
        goal = target(z3.If(changed, new, old))
        if not prove(apply(post, at_join, index) != goal):
            continue
        yield pre, post, ops[pre][1], ops[post][1]


if __name__ == "__main__":
    ops, _ = binary_domains(dag.means.Lib("lib/x64.fi"))
    print(len(ops) ** 2, "ordered pairs per extension")
    for extension in (z3.SignExt, z3.ZeroExt):
        rows = list(discover(ops, extension))
        if not rows:
            raise ValueError("no proved view")
        for row in rows:
            print(extension.__name__, *row)
