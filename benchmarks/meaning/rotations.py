"""Find cost-bounded regroupings of connected pairs of binary meanings."""

from collections import defaultdict
from functools import cache
from itertools import permutations, product
import z3
from llvm_predicates import X, Y, dag, binary_domains, prove

Z = z3.BitVec("third", 64)


def constant(v):
    return z3.BitVecVal(v, 64)


def rotations():
    native = dag.means.Lib("lib/x64.fi")
    ops, _ = binary_domains(native)

    @cache
    def apply(op, a, b):
        return z3.simplify(z3.substitute(ops[op][0], (X, a), (Y, b)))

    def project(x, w):
        return x if w == 64 else z3.ZeroExt(64 - w, z3.Extract(w - 1, 0, x))

    def form(inner, outer, order, w, right=False):
        a, b, c = [project([X, Y, Z][i], w) for i in order]
        t = project(apply(inner, a, b), w)
        return project(apply(outer, c, t) if right else apply(outer, t, c), w)

    def cost(inner, outer):
        return tuple(x + y for x, y in zip(ops[inner][1], ops[outer][1]))

    def signature(expr):
        return tuple(
            z3.simplify(
                z3.substitute(expr, (X, constant(a)), (Y, constant(b)), (Z, constant(c)))
            ).as_long()
            for a, b, c in (
                (0, 1, 3),
                (1, 2, 4),
                (17, 55, 32),
                (-1, 0, -3),
                (-61, 191, 0x123456789ABCDEF),
                (0xABBADEEF, -102, 0x1B00),
            )
        )

    table = defaultdict(list)
    for a, b in product(sorted(ops), repeat=2):
        for order in permutations(range(3)):
            x = form(a, b, order, 64)
            table[signature(x)].append((cost(a, b), a, b, order, x))
    for key, rows in table.items():
        for budget, first, second, order, ref in rows:
            if order != (0, 1, 2):
                continue
            narrow = form(first, second, order, 32)
            for price, a, b, p, expr in rows:
                if p[2] == 2 or any(x > y for x, y in zip(price, budget)):
                    continue
                if prove(z3.Or(ref != expr, narrow != form(a, b, p, 32)), limit=500000):
                    right = prove(
                        z3.Or(
                            *[
                                form(first, second, order, w, True) != form(a, b, p, w, True)
                                for w in (32, 64)
                            ]
                        ),
                        limit=500000,
                    )
                    yield first, second, a, b, p, price, int(right)


def main():
    rules = sorted(rotations())
    print("//", len(rules), "proven rotations")
    print(
        "static constexpr struct Rotation{unsigned inner,outer,f,g,a,b,c,latency,work,right;} rotations[]={"
    )
    for i, j, f, g, p, cost, right in rules:
        codes = ", ".join("Instruction::" + s.capitalize() for s in (i, j, f, g))
        print("  {" + codes + ", " + ", ".join(map(str, (*p, *cost, right))) + "},")
    print("};")


if __name__ == "__main__":
    main()
