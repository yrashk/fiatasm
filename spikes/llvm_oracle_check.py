"""Check enumeration against the unpruned two-instruction machine."""

import sys
from unittest.mock import patch

sys.path.insert(0, "tools")

import z3

from llvm_oracle import X, Y, check, dag, discover, emit, enumerate_dags, solve


def main():
    lib, forms, sources = discover()
    assert len(forms) == 6 and len(sources) == 5
    short = [f for f in forms.values() if f.price == 1]
    expected = set()
    for f in short:
        for a in (0, 1):
            for b in (0, 1):
                t = (f.head, *(sorted((a, b)) if f.symmetric else (a, b)))
                for g in short:
                    for i, j in ((2, 0), (2, 1), (0, 2), (1, 2), (2, 2)):
                        if g.symmetric and i > j:
                            i, j = j, i
                        values = [0, 1, t]
                        expected.add((g.head, values[i], values[j]))
    seen = set()
    counts = enumerate_dags(forms, 2, lambda n, _, t: seen.add(t) if n == 2 else None)
    assert seen == expected and counts[2] == len(expected)
    regions = [[("add", 0, 1), ("sub", 2, i)] for i in (0, 1)]
    regions += [[("sub", 0, 1), ("xor", 2, 0)], [("xor", 0, 1), ("add", 2, 2)]]
    answers, _, _ = solve(lib, forms, sources, regions, limit=2)
    assert [(lo, hi) for _, lo, hi in answers] == [(1, 1), (0, 0), (2, 2), (2, 2)]
    for plan, _, _ in answers:
        emit(lib, forms, plan)
    # An inconclusive identity query must not certify a more costly plan.
    with patch("llvm_oracle.check", return_value=z3.unknown):
        unresolved, _, _ = solve(lib, forms, sources, [regions[1]], limit=2)
        assert unresolved[0][1:] == (0, 2)
    # A counterexample must distinguish the two operand orders.
    failures = []
    assert check(X-Y, Y-X, failures) == z3.sat and failures
    x, y, want = failures[0]
    assert dag.eval_at(X-Y, dag.val(x), dag.val(y)) != want
    print("RV64 regional oracle matched exhaustive two-step search")


if __name__ == "__main__":
    main()
