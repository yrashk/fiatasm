"""Compare generated leaf compilers against saved binaries on identical IR."""

import argparse
from pathlib import Path
import re
from statistics import median
import subprocess as sp
import tempfile


def measure(old, new, bc, rounds):
    samples = [[], []]
    outputs = [None, None]
    for i in range(rounds + 1):
        for mode in (i % 2, 1 - i % 2):
            run = sp.run([(old, new)[mode], "--bench", bc], capture_output=True, check=True)
            if i:
                assert run.stdout == outputs[mode]
                samples[mode].append(int(re.search(rb"(\d+) ns/leaf", run.stderr)[1]))
            else:
                outputs[mode] = run.stdout
    print(new.name, "bytes", *map(len, outputs), "median ns", *map(median, samples),
          "paired", round(median(b/a for a, b in zip(*samples)), 3))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path, help="directory containing saved llvm-leaf and llvm-leaf-rv64")
    parser.add_argument("--pairs", type=int, default=11)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as root:
        for name, target in [("llvm-leaf", ["bpfel"]),
                             ("llvm-leaf-rv64", ["riscv64-linux-gnu", "-march=rv64im", "-mabi=lp64"])]:
            bc = Path(root)/"update.bc"
            sp.run(["clang", "-target", *target, "-O2", "-emit-llvm", "-c",
                    "benchmarks/meaning/leaf.c", "-o", bc], check=True)
            measure(args.previous/name, Path("build")/name, bc, args.pairs)
