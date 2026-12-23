"""Mine recurrence terminals and synthesize a table of legal loop partitions."""

from pathlib import Path
import sys
import argparse
import tempfile
import subprocess
from function_recurrences import N, Y, discover, term, verify_native, equivalent

sys.path.insert(0, "ports/python")
from fiat.function import parse


def vocabulary():
    """Abstract names and constants away from loop-carried writes."""
    result = set()
    for path in sorted(Path("examples/meaning").glob("*.meaning")):
        _, code, buffer = parse(path.read_text())
        if buffer:
            continue
        for end, ins in enumerate(code):
            if ins[0] != "jump" or ins[1] >= end:
                continue
            head = ins[1]
            if code[head][0] != "test":
                continue
            n = code[head][2]
            for insn in code[head + 1 : end]:
                if len(insn) != 4:
                    continue
                op, d, a, b = insn
                if op in "+-*&|^" and d == a and d != n and b >= 0 and b != d:
                    result.add((N if b == n else Y, "+-*&|^".index(op)))
    # Recombine operand roles and observed operators. Only proven terminals survive.
    return {(s, op) for s, _ in result for _, op in result}


def partition(left, right, alias):
    # Compare two adjacent actions at *different* iterations. A valid
    # exchange permits stable partition by action for any trip count.
    # Bits denote equal destinations, left reads right, right reads left.
    (s, op), (t, other) = left, right
    if (alias & 1 and alias != 1) or (alias & 2 and s == N) or (alias & 4 and t == N):
        return None
    a, b = 0, 0 if alias & 1 else 1
    src = b if alias & 2 else 2
    rhs = a if alias & 4 else 3

    # Distinct symbolic inputs include coincident read-only values.
    def apply(order):
        v = [f"init_r{i}" for i in range(4)]
        actions = [(a, op, src), (b, other, rhs)]
        for index in order:
            d, code, r = actions[index]
            v[d] = term(code, v[d], v[r])
        return v[:2]

    return list(zip(apply([0, 1]), apply([1, 0])))


def key(row):
    return 6 * (row[0] == Y) + row[1]


def grammar(rows):
    table = [[0] * 12 for _ in range(12)]
    queries = []
    cells = []
    for left in rows:
        for right in rows:
            for alias in range(8):
                tests = partition(left[:2], right[:2], alias)
                if tests:
                    queries.extend(tests)
                    cells.append((key(left), key(right), alias))
    answers = iter(equivalent(queries))
    for i, j, alias in cells:
        x, y = next(answers), next(answers)
        if x and y:
            table[i][j] |= 1 << alias
    return table


def check(rows, table):
    # Reuse the proved component on two distinct assignments of ABI homes.
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "pair.meaning"
        for arch, target in zip(("x64", "a64", "rv64"), ("x64", "a64", "rv64im")):
            first = verify_native(arch, rows)
            second = verify_native(arch, rows, second=True)
            for i, left in enumerate(rows):
                for j, right in enumerate(rows):
                    mask = table[key(left)][key(right)]
                    for same in (0, 1):
                        if not mask & (1 << same):
                            continue

                        def update(row, d, y):
                            s, op = row[:2]
                            return d + "=" + d + "+-*&|^"[op] + ("n" if s == N else y)

                        path.write_text(
                            "\n".join(
                                [
                                    "meaning probe(x:u64,n:u64,y:u64,z:u64,v:u64)->u64",
                                    "n=n&63",
                                    "while n",
                                    update(left, "x", "y"),
                                    update(right, "x" if same else "z", "y" if same else "v"),
                                    "n=n-1",
                                    "end",
                                    "return x",
                                    "end",
                                    "",
                                ]
                            )
                        )
                        raw = subprocess.check_output(
                            ["build/fiatm", "synth", "--target", target, path], text=True
                        )
                        expected = first[i] + (first if same else second)[j]
                        if bytes.fromhex(raw)[4:-4] != expected:
                            raise ValueError((target, path.read_text(), raw, expected.hex()))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check-emission", action="store_true")
    args = p.parse_args()
    vocab = vocabulary()
    rows = [(s, *row) for s in (N, Y) for row in sorted(discover(s)) if (s, row[0]) in vocab]
    table = grammar(rows)
    if args.check_emission:
        check(rows, table)
    print("/* Generated by tools/function_grammar.py. Bits index the operand alias relation. */")
    for i, row in enumerate(table):
        if any(row):
            print(f"  [{i}] = {{" + ", ".join(map(str, row)) + "},")
