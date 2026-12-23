"""Search for shorter producers of private count values with a shared literal.

Run with PYTHONPATH=tools from the repository root. Print the experimental
matcher on stdout. A rule applies only when a single consumer observes
exactly the indicated low count bits. The matcher uses LLVM opcode IDs.
"""

from collections import defaultdict
from functools import cache
import z3
from llvm_predicates import X, Y, dag, binary_domains, prove
from llvm_covers import defined
from llvm_bitstream import select


def word(x):
    return z3.BitVecVal(x, 64)


def forms():
    native = dag.means.Lib("lib/x64.fi")
    ir = dag.means.Lib("lib/llvm.fi")
    ops, _ = binary_domains(native)
    plans = [form for width in (32, 64) for form in select(width)]
    projections = sorted({b for _, _, _, b in plans})
    # Compare modeled register operations. Immediates, actual register
    # transfers and shared uses are a separate selection problem.
    shift_price = min((lat, work) for lat, work, _, _ in plans)
    # Allow the shifts of the LLVM subset under their actual definedness guards.
    # Candidates need only a total binary operation and a signed byte literal.
    terms = {k: v[0] for k, v in ops.items()}
    price = {k: v[1] for k, v in ops.items()}
    for name in ("shl", "lshr", "ashr"):
        valid, t = defined(ir, name)
        if not prove(z3.And(z3.ULT(Y, word(32)), z3.Not(valid))):
            raise ValueError(name)
        terms[name] = t
        price[name] = shift_price

    @cache
    def apply(op, x, k):
        return z3.simplify(z3.substitute(terms[op], (X, x), (Y, word(k))))

    @cache
    def signature(expr, b):
        return tuple(
            z3.simplify(z3.substitute(expr, (X, word(v)))).as_long() % (1 << b)
            for v in (0, 1, -1, 0x9E3779B97F4A7C15, 0x371A82D, 0xAB95458D91, 0x55AA)
        )

    if not projections or max(projections) > 8:
        raise ValueError("expected count projection to fit a byte")
    for bits in projections:
        table = defaultdict(list)
        table[signature(X, bits)].append(((0, 0), 0, "copy", 0, X))
        for op in sorted(ops):
            for k in range(-(1 << (bits - 1)), 1 << (bits - 1)):
                expr = apply(op, X, k)
                table[signature(expr, bits)].append((price[op], abs(k), op, k, expr))
        for bucket in table.values():
            bucket.sort(key=lambda r: r[:-1])
        for inner in sorted(terms):
            for outer in sorted(terms):
                for k in range(1, max(projections) + 1):
                    # The generator operates on full-width meanings. Check
                    # narrowing and optional zero extension as separate paths.
                    goals = []
                    for wi, wo in ((32, 32), (32, 64), (64, 64)):
                        src = X if wi == 64 else z3.ZeroExt(32, z3.Extract(31, 0, X))
                        if wi == 32 and inner == "ashr":
                            src = z3.SignExt(32, z3.Extract(31, 0, X))
                        mid = apply(inner, src, k)
                        if wi == 32:
                            extend = z3.SignExt if outer == "ashr" and wo == 32 else z3.ZeroExt
                            mid = extend(32, z3.Extract(31, 0, mid))
                        goals.append(apply(outer, mid, k))
                    for price2, _, op, literal, goal in table.get(signature(goals[-1], bits), []):
                        if price2 > price[outer]:
                            continue
                        if not prove(
                            z3.Or(
                                *[
                                    z3.Extract(bits - 1, 0, g) != z3.Extract(bits - 1, 0, goal)
                                    for g in goals
                                ]
                            ),
                            limit=500000,
                        ):
                            continue
                        yield bits, inner, outer, k, op, literal
                        break


def dump():
    rules = list(forms())
    print("static int rewrite(int first, int second, int k, unsigned bits, int &literal) {")
    print("if(k<=0||k>8)return 0;")
    print("switch ((first<<16)|(second<<8)|bits) {")
    groups = defaultdict(list)

    def name(op):
        if op == "copy":
            return "-1"
        return "Instruction::" + dict(shl="Shl", lshr="LShr", ashr="AShr").get(op, op.capitalize())

    for b, a, c, k, o, l in rules:
        groups[a, c, b].append((k, o, l))
    for (a, c, b), rows in sorted(groups.items()):
        print(f"case ({name(a)}<<16)|({name(c)}<<8)|{b}:")
        for k, o, l in rows:
            print(f" if(k=={k}){{literal={l};return {name(o)};}}")
        print(" return 0;")
    print("default:return 0;}\n}")
    print("//", len(rules), "rules", len(groups), "keys")


if __name__ == "__main__":
    dump()
