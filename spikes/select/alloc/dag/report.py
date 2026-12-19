"""Show denominators, sizes and paired CPU time changes for a benchmark directory."""

from collections import defaultdict
import csv
from pathlib import Path
from statistics import median
import sys


def report(root, modes_to_show=("neutral", "priced")):
    sizes = list(csv.DictReader((root / "stats.csv").read_text().splitlines()))
    for a in ("rv64", "a64", "x64"):
        for mode in ("orig", *modes_to_show):
            rows = [r for r in sizes if r["arch"] == a and r["mode"] == mode]
            assert len(rows) == 27
            print(a, mode, {k: sum(int(r[k]) for r in rows) for k in ("bytes", "insns", "moves")})
    times = defaultdict(lambda: defaultdict(dict))
    for row in csv.DictReader((root / "runtime.csv").read_text().splitlines()):
        times[row["arch"], row["workload"]][row["variant"]][int(row["pair"])] = int(row["ns"])
    for key, modes in times.items():
        baseline = modes["orig"]
        print(*key, "LLVM median ns", median(baseline.values()))
        for mode in modes_to_show:
            assert modes[mode].keys() == baseline.keys()
            delta = [100 * (modes[mode][i] / t - 1) for i, t in baseline.items()]
            print(
                mode,
                "paired median %+.2f%%" % median(delta),
                "faster",
                sum(d < 0 for d in delta),
                "of",
                len(delta),
            )
        if "self" in modes:
            print("identical self-host control median ns", median(modes["self"].values()))


if __name__ == "__main__":
    report(Path(sys.argv[1]))
