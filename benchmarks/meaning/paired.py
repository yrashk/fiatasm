"""Compare emission on the same parsed inputs in two checkouts, alternating order."""

import argparse
import csv
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("baseline", type=Path)
parser.add_argument("--cc", default="clang")
parser.add_argument("--opt", default="-O3")
parser.add_argument("--repeat", type=int, default=10000)
parser.add_argument("--pairs", type=int, default=4)
parser.add_argument("--speed-only", action="store_true")
parser.add_argument("--suite", choices=["original", "heldout", "coupled"], default="original")
args = parser.parse_args()
if min(args.pairs, args.repeat) < 1:
    parser.error("expected positive counts")

if args.suite == "original":
    names = """gcd clamp mix sum pressure minimum maximum choose pick mac msub unfused
sum63 subtract stride toggle fallback scale parallel rolling""".split()
    sources = [Path(f"examples/meaning/{n}.meaning").read_text() for n in names]
else:
    if args.suite == "heldout":
        from heldout import corpus
    else:
        from coupled import corpus
    names, sources, _ = zip(*corpus())
data = "".join(src.strip().replace("\n", "@") + "\n" for src in sources)
modes = ["speed", "size", "balanced", "latency", "throughput"]
writer = csv.writer(sys.stdout)
writer.writerow(
    "mode target function base_ns new_ns base_parse_emit_ns new_parse_emit_ns base_bytes new_bytes identical".split()
)

with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    for side, root in enumerate((args.baseline, Path("."))):
        subprocess.run(
            [
                args.cc,
                args.opt,
                "-std=c99",
                "-Itools/fm",
                "benchmarks/meaning/compile.c",
                "tools/fm/function.c",
                "-o",
                d / str(side),
            ],
            check=True,
            cwd=root,
        )
    for rank, mode in enumerate(modes[:1] if args.speed_only else modes):
        for idx, arch in enumerate(["x64", "a64", "rv64im"]):
            runs = [[], []]
            for iteration in range(args.pairs):
                for side in ((1, 0) if iteration % 2 else (0, 1)):
                    path = d / f"{side}.bin"
                    rows = subprocess.check_output(
                        [d / str(side), str(idx), str(args.repeat), path, str(rank)],
                        input=data,
                        text=True,
                    ).splitlines()
                    code = path.read_bytes()
                    cursor = 0
                    current = []
                    for row in rows:
                        size, emit, total = row.split()
                        end = cursor + int(size)
                        current.append((float(emit), float(total), code[cursor:end]))
                        cursor = end
                    if cursor != len(code) or len(current) != len(names):
                        raise ValueError("bad batch")
                    runs[side].append(current)
            summary = []
            for j, name in enumerate(names):
                baseline, new = ([trial[j][2] for trial in group] for group in runs)
                if len(set(baseline)) != 1 or len(set(new)) != 1:
                    raise ValueError(f"unstable bytes for {name}")
                times = [median(row[j][k] for row in group) for k in (0, 1) for group in runs]
                summary.append(times)
                writer.writerow(
                    [mode, arch, name, *times, len(baseline[0]), len(new[0]), int(baseline == new)]
                )
            subsets = (
                [
                    ("original", summary[:17]),
                    ("ranking", summary[17:]),
                ]
                if args.suite == "original"
                else []
            )
            for label, subset in [*subsets, ("all", summary)]:
                print(
                    mode,
                    arch,
                    label,
                    *[round(median(v), 1) for v in zip(*subset)],
                    file=sys.stderr,
                    flush=True,
                )
