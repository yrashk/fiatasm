"""Summarize three-way matched.py samples with equal input and placement weights.

Give one directory per linked module. Each must have the same ordered
inputs named times-0, times-1, ... . Leave one input out across every
codec and module at once. Omission ranges describe sensitivity only.
"""

import argparse
import ast
import math
from statistics import geometric_mean, median
from pathlib import Path

PHASES = (0, 16, 32, 48)


def read(path, width=3):
    rows = {p: [] for p in PHASES}
    for line in path.read_text().splitlines():
        tag, trial, offset, text = line.split(" ", 3)
        group = rows[int(offset)]
        row = ast.literal_eval(text)
        if tag != "sample" or int(trial) != len(group) or set(row) != {0, 1, 2}:
            raise ValueError(f"incomplete three-way sample in {path}")
        if len(group) % 2 and list(row) != list(reversed(group[-1])):
            raise ValueError(f"expected reversed order in {path}")
        for values in row.values():
            if len(values) != width or any(not math.isfinite(t) or t <= 0 for t in values):
                raise ValueError(f"expected positive times of the requested width in {path}")
        group.append(row)
    n = len(rows[0])
    if n < 2 or n % 2 or any(len(g) != n for g in rows.values()):
        raise ValueError(f"incomplete placements in {path}")
    return rows


def summarize(modules, a, b):
    ratios = {}
    for j, module in enumerate(modules):
        for i, sample in enumerate(module):
            for p, group in sample.items():
                for k in range(3):
                    ratios[j, i, p, k] = median(row[a][k] / row[b][k] for row in group)

    def omit(axis):
        scores = [geometric_mean(r for key, r in ratios.items() if key[axis] != item)
                  for item in sorted({key[axis] for key in ratios})]
        return f"{min(scores):.4f} to {max(scores):.4f}"

    return f"{geometric_mean(ratios.values()):.4f}", omit(1), omit(2), omit(3)


def phase_budget(modules):
    """Substitute the paired Clang measurement for one component at a time."""
    names = ("LZ4 encode", "LZ4 decode", "zlib encode", "zlib decode",
             "Zstd encode", "Zstd decode")
    groups = [group for module in modules for sample in module for group in sample.values()]

    def score(replace):
        def ratio(row, k):
            pair = (k, k + 1)
            return (sum(row[0 if i == replace else 1][i] for i in pair)
                    / sum(row[0][i] for i in pair))
        return geometric_mean(median(ratio(row, k) for row in g)
                              for g in groups for k in (0, 2, 4))

    print(f"Measured sum ratio {score(None):.4f}\n")
    print("| Phase | Mean paired excess in us | Ratio with phase at parity |")
    print("| --- | ---: | ---: |")
    for i, name in enumerate(names):
        delta = [median(row[1][i] - row[0][i] for row in g) for g in groups]
        print(f"| {name} | {sum(delta) / len(delta):.2f} | {score(i):.4f} |")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directories", type=Path, nargs="+")
    p.add_argument("--phases", action="store_true", help="estimate the effect of phase parity")
    args = p.parse_args()
    modules = []
    for directory in args.directories:
        count = len(list(directory.glob("times-*")))
        if count < 2 or (modules and count != len(modules[0])):
            p.error("need two or more corresponding inputs in every directory")
        modules.append([read(directory / f"times-{i}", 6 if args.phases else 3) for i in range(count)])
    if args.phases:
        phase_budget(modules)
        raise SystemExit
    print("| Ratio | All | Omit input | Omit placement | Omit codec |")
    print("| --- | ---: | ---: | ---: | ---: |")
    for name, a, b in (("Previous / Clang", 2, 0), ("Current / Clang", 1, 0),
                       ("Current / previous", 1, 2)):
        print("|", name, "|", " | ".join(summarize(modules, a, b)), "|")
