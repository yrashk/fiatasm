"""Compare mined values with one R26 scalar expression. Run after building fiatm."""

from collections import defaultdict
import sys
import subprocess

sys.path.insert(0, "tools")
from function_dag import VALUES, X, Y, discover, signature, prove, val, z3


def expressions(a, b):
    yield a + b
    yield a - b
    yield a * b
    yield a & b
    yield a | b
    yield a ^ b
    yield z3.UDiv(a, b)
    yield z3.URem(a, b)
    for pred in (a == b, a != b, z3.ULT(a, b), z3.ULE(a, b), z3.UGT(a, b), z3.UGE(a, b)):
        yield z3.If(pred, val(1), val(0))
    if z3.is_bv_value(b):
        yield a << b
        yield z3.LShR(a, b)


baseline = defaultdict(list)
for b in [X, Y, *map(val, VALUES)]:
    for a, c in [(X, b), (b, X)]:
        for term in expressions(a, c):
            baseline[signature(term)].append(term)
baseline[signature(X)].append(X)
ops, inv = discover()
lines = subprocess.check_output(["build/fiatm", "synth", "--dag", "--list"], text=True).splitlines()
counts = defaultdict(list)
for op, line in zip(ops, lines, strict=True):
    key, arity, *steps = line.split()
    assert key == op.key
    if op.domain:
        counts["parameterized"].append(op)
        if all(map(int, steps)):
            counts["portable families"].append(op)
        continue
    hit = any(prove(op.term, expr) for expr in baseline[signature(op.term)])
    all_three = all(map(int, steps))
    counts["R26 single expression" if hit else "outside sample"].append(op)
    if all_three:
        counts["fixed all targets"].append(op)
    if all_three and not hit:
        counts["fixed additional"].append(op)
    if all_three or hit:
        counts["union"].append(op)
print(len(inv), "source forms", len(ops), "source instances")
for label, group in sorted(counts.items()):
    print(label, len(group), "instances", len(set(o.index for o in group)), "forms")
