"""Rotate five variants and their reversals to balance order."""

from pathlib import Path
import sys
from time_runs import measure
from report import report

modes = ["orig", "neutral", "size", "priced", "hybrid"]
orders = [row[i:] + row[:i] for row in (modes, modes[::-1]) for i in range(len(row))]
if __name__ == "__main__":
    root = Path(sys.argv[1])
    with (root / "runtime.csv").open("w") as out:
        measure(root, out, orders)
    report(root, modes[1:])
