"""Mine parameterized address forms and unsigned quotient programs offline."""

import argparse
from functools import cache
import operator
import re
import subprocess
from pathlib import Path

import z3

from llvm_covers import dag, defined

WIDTHS = (8, 16, 32, 64)
MANIFEST = Path("tools/llvm_divisors.txt")
# Register form numbers in ports/common/meaning.h.
ALU = {"add": 0, "sub": 1, "mul": 2}
OPS = {
    "add": operator.add,
    "sub": operator.sub,
    "mul": operator.mul,
    "shl": operator.lshift,
    "lshr": z3.LShR,
    "udiv": z3.UDiv,
}


def prove(bad, logic="QF_BV"):
    s = z3.SolverFor(logic)
    s.set(rlimit=100000)
    s.add(bad)
    return s.check() == z3.unsat


def meanings():
    lib = dag.means.Lib("lib/llvm.fi")
    x, y = dag.X, dag.Y
    result = {}
    for name, op in OPS.items():
        guard, expr = defined(lib, name)
        valid = y != 0 if name == "udiv" else z3.ULT(y, 64) if name in ("lshr", "shl") else True
        if not prove(z3.Or(guard != valid, z3.And(guard, expr != op(x, y)))):
            raise ValueError(name)
        result[name] = expr
    return result


def address(expr):
    # Enumerate fields of a base + scaled index + displacement operand.
    x, c = dag.X, dag.Y
    for name, op in expr.items():
        if name == "udiv":
            continue
        for scale, s in (("One", 1), ("Literal", c), ("Power", dag.val(1) << c)):
            for offset, t in (("Zero", 0), ("Literal", c), ("Negative", -c)):
                cond = z3.ULT(c, 64) if name in ("shl", "lshr") else True
                # Filter cheaply before attempting a symbolic equality.
                if any(
                    not z3.is_true(z3.simplify(dag.apply(op == s * x + t, dag.val(u), dag.val(v))))
                    for u, v in ((1, 3), (17, 5))
                ):
                    continue
                if prove(z3.And(cond, op != x * s + t)):
                    yield name, scale, offset


def first(lo, hi, predicate):
    """First satisfying parameter of a nondecreasing function, or hi."""
    while lo < hi:
        mid = (lo + hi) // 2
        if predicate(mid):
            hi = mid
        else:
            lo = mid + 1
    return lo


def search(width, divisor, meaning):
    # Lift the checked unsigned operations to nonnegative integers. With
    # w-bit inputs and parameters a double-width intermediate cannot wrap.
    limit = 1 << width

    @cache
    def target(x):
        return z3.simplify(dag.apply(meaning, dag.val(x), dag.val(divisor))).as_long()

    probes = [limit - 1, limit // 2, 1]
    for val in (1, target(limit - 1)):
        p = first(0, limit, lambda x: target(x) >= val)
        probes.extend([p - 1, p])
    # Enumerate monotone binary primitives with a parameter hole, followed
    # by a bit slice. Infer parameters solely by evaluating candidate outputs.
    for shift in range(2 * width):
        for name, op in (("add", operator.add), ("mul", operator.mul)):

            if shift >= 64 and name != "mul":
                continue  # Only multiplication has a high-half lowering.

            def run(v, k):
                return op(v, k) >> shift

            # Any match must satisfy every lower bound. Learn the smallest
            # possible parameter, then check the corresponding upper bounds.
            k = 0
            for v in probes:
                if run(v, k) < target(v):
                    k = first(k, limit, lambda n: run(v, n) >= target(v))
                if k == limit or run(v, k) != target(v):
                    break
            else:
                if not all(run(v, k) == target(v) for v in probes):
                    continue
                if shift < 64 and op(limit - 1, k) >= 1 << 64:
                    continue
                x = z3.Int("input")
                if prove(
                    z3.And(x >= 0, x < limit, x / divisor != op(x, k) / (1 << shift)), "QF_LIA"
                ):
                    return name, k, shift
    return None


def residual():
    # Search two binary operations on the original inputs and the quotient.
    x, d = dag.X, dag.Y
    lib = dag.means.Lib("lib/llvm.fi")
    guard, rem = defined(lib, "urem")
    q = defined(lib, "udiv")[1]
    for one in ("add", "sub", "mul"):
        for two in ("add", "sub", "mul"):
            trial = OPS[two](x, OPS[one](d, q))
            if prove(z3.And(guard, trial != rem)):
                return one, two
    raise ValueError("no residual")


def recurrence(expr):
    # Find a state update that commutes with the byte-address map.
    # Reduce polynomial candidates in the bitvector ring before bit-blasting.
    x, step = dag.X, dag.Y
    base, stride = z3.BitVecs("base stride", 64)

    def address(i):
        return dag.apply(expr["add"], base, dag.apply(expr["mul"], stride, i))

    for name in ALU:
        goal = address(expr[name])
        for combine in ALU:
            delta = dag.apply(expr[combine], step, stride)
            for update in ALU:
                trial = dag.apply(expr[update], address(x), delta)
                diff = z3.simplify(goal - trial, som=True)
                if prove(diff != 0):
                    yield name, combine, update


def invariant(expr):
    # Look for an index operand that can become a displacement in a
    # precomputed base. Prove the result for every base and element size.
    x, y = dag.X, dag.Y
    b, s = z3.BitVecs("base stride", 64)

    def gep(base, idx):
        return dag.apply(expr["add"], base, dag.apply(expr["mul"], idx, s))

    for name in ALU:
        for side, stable in enumerate((x, y)):
            other = (y, x)[side]
            for op in ALU:
                term = dag.apply(expr[op], dag.val(0), stable)
                diff = gep(b, expr[name]) - gep(gep(b, term), other)
                if prove(z3.simplify(diff, som=True) != 0):
                    yield name, side, op


def shared_memory():
    # Byte-array laws underlying exact forwarding and disjoint bypass.
    m = z3.Array("mem", z3.BitVecSort(64), z3.BitVecSort(8))
    x, y = dag.X, dag.Y
    value = z3.BitVec("byte", 8)
    changed = z3.Store(m, x, value)
    for guard in (x == y, x != y):
        for name, source in (("Old", m[y]), ("Stored", value)):
            if prove(z3.And(guard, changed[y] != source), "QF_ABV"):
                yield name
                break
        else:
            raise ValueError("no reusable byte source")


def generate():
    expr = meanings()
    forms = list(address(expr))
    same, apart = shared_memory()
    first_op, last_op = residual()
    print("// Generated by tools/llvm_strength.py. Do not edit.")
    print(
        "static constexpr unsigned residualFirst = %d, residualLast = %d;"
        % (ALU[first_op], ALU[last_op])
    )
    print("static constexpr IndexRule indexRules[] = {")
    for name, scale, disp in forms:
        print(f'  {{"{name}", Field::{scale}, Field::{disp}}},')
    print("};")
    print("static constexpr Recurrence recurrences[] = {")
    for name, combine, update in recurrence(expr):
        print(f'  {{"{name}", {ALU[combine]}, {ALU[update]}}},')
    print("};")
    print(f"static constexpr Source sameByte = Source::{same}, separateByte = Source::{apart};")
    print("static constexpr Split splits[] = {")
    for name, side, op in invariant(expr):
        print(f'  {{"{name}", {side}, {ALU[op]}}},')
    print("};")
    print("static constexpr Reduction reductions[] = {")
    divisors = sorted(set(range(1, 33)) | set(map(int, MANIFEST.read_text().split())))
    for width in WIDTHS:
        for d in divisors:
            if not 0 < d < 1 << width:
                continue
            answer = search(width, d, expr["udiv"])
            if answer:
                name, k, n = answer
                print(f"  {{{width}, {d}ULL, {ALU[name]}, {k}ULL, {n}}},")
    print("};")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scan", type=Path, nargs="+", help="list positive literal divisors from bitcode"
    )
    opts = parser.parse_args()
    if opts.scan:
        found = set()
        for path in opts.scan:
            ir = subprocess.check_output(["llvm-dis", path, "-o", "-"], text=True)
            found.update(
                map(
                    int,
                    re.findall(r"\b(?:udiv|urem) (?:exact )?i(?:8|16|32|64) [^,\n]+, (\d+)", ir),
                )
            )
        print(*sorted(found), sep="\n")
    else:
        generate()
