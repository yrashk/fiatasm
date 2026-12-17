"""Replay the frozen block proofs and summarize per-block measurements."""
import argparse
import csv
from pathlib import Path
from statistics import geometric_mean, median
import sys

sys.path.insert(0, "tools")
from llvm_block_oracle import solve


def report(rows):
    print(len(rows), "blocks,", len({r["block"] for r in rows}), "distinct bodies")
    for key in ("expansions", "pruned", "work", "score"):
        values = [int(row[key]) for row in rows]
        print(key, sum(values), "median", median(values), "max", max(values))
    for mode in ("fiat", "clang", "greedy", "oracle"):
        totals = [sum(float(row[f"{mode}_{k}"]) for row in rows) for k in ("bytes", "insns", "mca")]
        print(mode, "bytes/insns/mca", *[round(v, 2) for v in totals])
        for i in range(3):
            ratios = [float(r[f"oracle_{i}"])/float(r[f"{mode}_{i}"]) for r in rows]
            print(" trial", i, "ratio", round(geometric_mean(ratios), 4),
                  "ties or losses", sum(v >= 1 for v in ratios))


def replay(rows):
    greedy = []
    for row in rows:
        code, stats = solve(row["block"])
        assert "; ".join(code) == row["program"], row["source"]
        keys = ("score", "work", "expansions", "pruned", "attempt")
        assert stats == tuple(int(row[k]) for k in keys), row["source"]
        greedy.append(solve(row["block"], True)[1])
    print("Replayed", len(rows), "pairs, greedy score/work",
          sum(v[0] for v in greedy), sum(v[1] for v in greedy))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("tables", type=Path, nargs="+")
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    rows = []
    for path in args.tables:
        with path.open() as f:
            rows.extend(csv.DictReader(f))
    report(rows)
    if args.verify:
        replay(rows)
