"""Alternate two checkouts on native x64 and retain every paired observation."""

import argparse
import csv
from pathlib import Path
import platform
from statistics import geometric_mean, median
import subprocess
import sys

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("baseline", type=Path)
parser.add_argument("--pairs", type=int, default=4)
parser.add_argument("--logs", type=Path, help="read existing runs from this directory")
args = parser.parse_args()
if args.pairs < 1 or platform.machine() != "x86_64":
    parser.error("requires native x64 and positive pair count")
driver = Path(__file__).resolve().with_name("run.py")
writer = csv.writer(sys.stdout)
writer.writerow("suite side pair function bytes clang_bytes ns clang_ns".split())
results = {}
for i in range(1, args.pairs + 1):
    for side in (i % 2, 1 - i % 2):
        for group, count in (("orig", 20), ("held", 24), ("coupled", 24)):
            if args.logs:
                output = (args.logs / f"{group}-{side}-{i}").read_text()
            else:
                cmd = [sys.executable, driver, "--count", "0", "--repeat", "500", "--native-x64"]
                if group != "orig":
                    cmd.append("--heldout" if group == "held" else "--coupled")
                output = subprocess.check_output(
                    cmd, cwd=Path(".") if side else args.baseline, text=True
                )
            lines = output.splitlines()
            if len(lines) != count + 2 or not lines[0].startswith("x64 "):
                raise ValueError(output)
            series = results.setdefault((group, side), {})
            for line in lines[2:]:
                name, _, _, size, clang_size, ns, clang_ns = line.split()
                series.setdefault(name, []).append(float(ns) / float(clang_ns))
                writer.writerow([group, side, i, name, size, clang_size, ns, clang_ns])
for (group, side), series in sorted(results.items()):
    if any(len(v) != args.pairs for v in series.values()):
        raise ValueError("unpaired observations")
    for excluded in ([None, "sum"] if group == "orig" else [None]):
        ratio = geometric_mean(median(v) for k, v in series.items() if k != excluded)
        print(
            group,
            "new" if side else "base",
            "without sum" if excluded else "all",
            round(ratio, 4),
            file=sys.stderr,
        )
