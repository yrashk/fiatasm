"""Compare whole llvm-object processes using pinned, reversed pairs.

Run under taskset on the desired core. Give each --variant as a compiler
path and flags, without the covers, input or output arguments. With
--with-clang, supply the Clang object last when using --expect. Its
flags match matched.py. If checking prior outputs, supply one
--expect object per compiler.
"""

import argparse
import hashlib
import random
import shlex
import subprocess
import tempfile
import time
from pathlib import Path
from statistics import median


def interval(ratios, seed):
    rng = random.Random(seed)
    pairs = len(ratios) // 2
    samples = sorted(
        median(ratios[2 * i + j] for i in rng.choices(range(pairs), k=pairs) for j in (0, 1))
        for _ in range(5000)
    )
    return median(ratios), samples[125], samples[4874]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bc", type=Path)
    parser.add_argument("--variant", type=shlex.split, action="append", required=True)
    parser.add_argument("--with-clang", action="store_true",
                        help="append Clang backend timing on the same bitcode")
    parser.add_argument("--expect", type=Path, action="append")
    parser.add_argument("--seed", type=int, default=152)
    parser.add_argument("--trials", type=int, default=80)
    args = parser.parse_args()
    clang_index = len(args.variant)
    if args.with_clang:
        args.variant.append(["clang", "-O2", "-ffunction-sections",
                             "-Xclang", "-disable-llvm-passes", "-c"])
    n = len(args.variant)
    if n < 2 or not all(args.variant):
        parser.error("provide at least two compiler commands")
    if args.trials < 2 or args.trials % 2:
        parser.error("expected an even, positive trial count")
    if args.expect and len(args.expect) != n:
        parser.error("provide an object for each command or omit --expect")
    rng = random.Random(args.seed)
    expected = [p.read_bytes() for p in args.expect] if args.expect else [None] * n
    samples = [[] for _ in args.variant]
    with tempfile.TemporaryDirectory() as tmp:
        obj = Path(tmp) / "out.o"

        def measure(i):
            if i == clang_index:
                cmd = [*args.variant[i], args.bc, "-o", obj]
            else:
                cmd = [*args.variant[i], "tools/llvm_covers.json", args.bc, obj]
            obj.unlink(missing_ok=True)
            start = time.perf_counter_ns()
            job = subprocess.run(cmd, stderr=subprocess.PIPE)
            ms = (time.perf_counter_ns() - start) / 1e6
            if job.returncode:
                raise RuntimeError(job.stderr.decode(errors="replace"))
            body = obj.read_bytes()
            if not body:
                raise ValueError("empty output")
            if expected[i] is None:
                expected[i] = body
            elif expected[i] != body:
                raise ValueError(f"variant {i} changed output on sample {len(samples[i])}")
            return ms

        for i in range(n):
            elapsed = measure(i)
            print("warm", i, elapsed, hashlib.sha256(expected[i]).hexdigest(), flush=True)
        for trial in range(args.trials):
            order = rng.sample(range(n), n) if trial % 2 == 0 else order[::-1]
            for i in order:
                samples[i].append(measure(i))
            print("ms", trial, *(s[-1] for s in samples), flush=True)
    print("median ms", *map(median, samples))
    for i, times in enumerate(samples[1:], 1):
        ratios = [b / a for a, b in zip(samples[0], times)]
        ratio, lo, hi = interval(ratios, args.seed)
        print(f"{i} vs 0 {ratio:.4f} [{lo:.4f}, {hi:.4f}]")


if __name__ == "__main__":
    main()
