"""Infer ordered two-state recurrences from isolated input responses."""

import argparse
import itertools
from pathlib import Path
import subprocess
import tempfile

import means
from function_grammar import vocabulary
from function_recurrences import N, Y, ONE, MASK, execute, observed, term, verify_native

COUNTS = (0, 1, 2, 3, 4, 7, 15, 32, 63)


def update(key, x, y, z, op):
    before, a, b = key
    if before:
        y = op(b, y, z)
    x = op(a, x, y)
    if not before:
        y = op(b, y, z)
    return x, y


def response(key, probe, output=0):
    values = []
    for n in COUNTS:
        x, y, z = probe
        for _ in range(n):
            x, y = update(key, x, y, z, execute)
        values.append((x, y)[output])
    return tuple(values)


def library():
    # Breadth-first search over count-dependent temporaries. Each candidate
    # combines a temporary with an input, then with the running result.
    one = (1,) * len(COUNTS)
    zero = (0,) * len(COUNTS)
    seen = {COUNTS}
    level = {COUNTS: ()}
    lookup = {}
    for depth in range(4):
        following = {}
        for vector, steps in level.items():
            for join, last in itertools.product(range(6), repeat=2):
                unit = observed(last, zero, observed(join, vector, one))
                if unit in lookup or not any(unit):
                    continue
                # Require the inactive input to preserve a nonzero accumulator.
                if observed(last, one, observed(join, vector, zero)) != one:
                    continue
                lookup[unit] = (Y, 0, steps + ((join, Y),), last)
            if depth == 3:
                continue
            for code, arg in [(0, ONE), (1, ONE), (3, ONE), (7, ONE)] + [(k, N) for k in range(6)]:
                v = observed(code, vector, one if arg == ONE else COUNTS)
                if v not in seen:
                    following[v] = steps + ((code, arg),)
                    seen.add(v)
        level = following
    return lookup


def apply(program, n, x, y, op, lit):
    _, _, steps, last = program
    t = lit(n)
    for code, rhs in steps:
        t = op(code, t, {ONE: lit(1), N: lit(n), Y: y}[rhs])
    return op(last, x, t)


def candidate(parts, n, x, y, z, op, lit):
    x = apply(parts[0], n, x, y, op, lit)
    x = apply(parts[1], n, x, z, op, lit)
    y = apply(parts[2], n, y, z, op, lit)
    return x, y


def prove(key, parts):
    # Both live outputs at count zero and after stripping one iteration.
    x, y, z = "init_r0", "init_r1", "init_r2"
    a, b = update(key, x, y, z, term)
    checks = ["(set-logic QF_BV)"] + [f"(declare-const {i} (_ BitVec 64))" for i in (x, y, z)]
    for n in range(64):
        lhs = candidate(parts, n, x, y, z, term, means.bv)
        rhs = (x, y) if not n else candidate(parts, n - 1, a, b, z, term, means.bv)
        checks.extend(
            [
                "(push)",
                f"(assert (or (distinct {lhs[0]} {rhs[0]}) (distinct {lhs[1]} {rhs[1]})))",
                "(check-sat-using (then (using-params simplify :som true) smt))",
                "(pop)",
            ]
        )
    result = subprocess.check_output(["z3", "-in"], input="\n".join(checks) + "\n", text=True)
    if result.split() != ["unsat"] * 64:
        raise ValueError((key, result))


def discover():
    lib = library()
    ops = sorted(op for source, op in vocabulary() if source == Y)
    for key in itertools.product(range(2), ops, ops):
        # Test both projections independently. No assumed sign or series.
        parts = [lib.get(response(key, p)) for p in [(0, 1, 0), (0, 0, 1)]]
        parts.append(lib.get(response(key, (0, 0, 1), 1)))
        if not all(parts):
            continue
        for n in COUNTS:
            x, y, z = 37, MASK - 11, 0xFEEDBABEFEED
            actual = candidate(parts, n, x, y, z, execute, int)
            for _ in range(n):
                x, y = update(key, x, y, z, execute)
            if actual != (x, y):
                break
        else:
            prove(key, parts)
            yield key, parts


def verify(rows, check):
    # All components preserve the original count. Only their declared
    # accumulator and a private temporary may change between components.
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "coupled.meaning"
        for arch, target in zip(("x64", "a64", "rv64"), ("x64", "a64", "rv64im")):
            bodies = [
                verify_native(arch, [p[j] for _, p in rows], homes=homes)
                for j, homes in enumerate([(0, 2), (0, 3), (2, 3)])
            ]
            if not check:
                continue
            for i, ((before, a, b), _) in enumerate(rows):
                ops = ["x=x" + "+-*&|^"[a] + "y", "y=y" + "+-*&|^"[b] + "z"]
                if before:
                    ops.reverse()
                for tail in ("return x", "return x^y"):
                    path.write_text(
                        "\n".join(
                            [
                                "meaning probe(x:u64,n:u64,y:u64,z:u64)->u64",
                                "n=n&63",
                                "while n",
                                *ops,
                                "n=n-1",
                                "end",
                                tail,
                                "end",
                                "",
                            ]
                        )
                    )
                    raw = subprocess.check_output(
                        ["build/fiatm", "synth", "--target", target, path], text=True
                    )
                    body = b"".join(seq[i] for seq in bodies[: 2 if tail == "return x" else 3])
                    if bytes.fromhex(raw)[4 : 4 + len(body)] != body:
                        raise ValueError((target, path.read_text(), raw, body.hex()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-emission", action="store_true")
    rows = list(discover())
    verify(rows, parser.parse_args().check_emission)
    print("/* Generated by tools/function_coupled.py. Order, consumer op, producer op. */")
    for (before, a, b), parts in rows:
        print(f"  [{before}][{a}][{b}] = {{")
        for _, _, steps, last in parts:
            pairs = ", ".join(f"{{{k}, {r}}}" for k, r in steps)
            print(f"    {{{len(steps)+1}, {last}, {{{pairs}}}}},")
        print("  },")
