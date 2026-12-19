"""Factorial comparison of x64 vector grouping and nonzero scans on R128 bitcode."""
import argparse
import os
import random
import time
from pathlib import Path
from statistics import median
from placement import bodies, plan, run, symbols

FLAGS = [["--no-scan"], ["--vector-only"], [], ["--vector-blocks"]]


def measure(root, bc, include, seed, bitstream=False, allocation=False):
    modes = [[], ["--bit-shifts"], ["--bit-fields"], ["--bit-priority"]] if bitstream else FLAGS
    if allocation:
        modes = [[], ["--bit-fields"], ["--bit-priority"], ["--bitstream"]]
    root.mkdir(exist_ok=True, parents=True)
    link = ["clang", "-O2", "-static", "-fuse-ld=lld", "-DPAIR_CODECS", "-DSLIDE_WINDOW",
            *["-I"+str(path) for path in include], "benchmarks/meaning/codec.c"]
    start = time.perf_counter()
    run("clang", "-O2", "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", root/"ref.o")
    print("Clang ms", (time.perf_counter()-start)*1000)
    ref = root/"ref"
    run(*link, root/"ref.o", "-o", ref)
    expected = run(ref)
    tables, original, bins = [], {}, {}
    phases = ["natural", 0, 16, 32, 48]
    times = [[] for _ in modes]
    env = os.environ.copy()
    for var in ("FIAT_NATURAL", "FIAT_PAIR"):
        env.pop(var, None)
    for phase in phases:
        offsets = None if phase == "natural" else plan(tables, phase)
        data = "".join(f"{x}\n" for x in (offsets or {}).values()).encode()
        for m, flags in enumerate(modes):
            exe = root/f"run-{phase}-{m}"
            obj = exe.with_suffix(".o")
            tool = "build/llvm-placement" if offsets else "build/llvm-object"
            run(tool, *flags, "tools/llvm_covers.json", bc, obj, input=data, env=env)
            table = symbols(obj)
            body = bodies(obj, table)
            if not table or (tables and list(table) != list(tables[0])):
                raise ValueError("function order changed")
            if not offsets:
                tables.append(table)
                original[m] = body
                print(m, "bytes", sum(map(len, body.values())), "changed",
                      sum(body[k] != original[0][k] for k in body))
            elif body != original[m]:
                raise ValueError("body changed")
            run(*link, obj, "-o", exe)
            if run(exe) != expected:
                raise ValueError(f"bad stream {exe}")
            linked = symbols(exe, table)
            if not offsets and not m:
                base = linked[next(iter(table))][0]
            if offsets and any(linked[k][0] != base + pos for k, pos in offsets.items()):
                raise ValueError("entry addresses differ")
            bins[phase, m] = exe
    rng = random.Random(seed)
    samples = {p: [] for p in phases}
    for trial in range(24):
        if not trial % 2:
            rng.shuffle(phases)
            orders = [(p, rng.sample(range(5 if p == "natural" else 4), 5 if p == "natural" else 4))
                      for p in phases]
        else:
            orders = [(p, order[::-1]) for p, order in reversed(orders)]
        for p, order in orders:
            row = {}
            for m in order:
                row[m] = list(map(float, run(ref if m == 4 else bins[p,m], "1").split()))
            samples[p].append(row)
            print("sample", trial, p, row)
    for p, rows in samples.items():
        for i, name in enumerate(("lz4", "zlib", "zstd")):
            for control in ([0, 4] if p == "natural" else [0]):
                print(p, name, "vs", control, *[round(median(r[m][i]/r[control][i] for r in rows),4)
                                                for m in range(4)])
    for i in range(8):
        for m in range(4):
            j = (i+m) % 4
            start = time.perf_counter()
            run("build/llvm-object", *modes[j], "tools/llvm_covers.json", bc, root/"time.o", env=env)
            times[j].append(1000*(time.perf_counter()-start))
    print("ms", *map(median, times))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("bc", type=Path)
    parser.add_argument("include", type=Path, nargs=3)
    parser.add_argument("--seed", type=int, default=129)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--allocation", action="store_true", help="compare BMI2 field allocation policies")
    modes.add_argument("--bitstream", action="store_true",
                        help="compare BMI2 shift, low-field and register allocation stages")
    args = parser.parse_args()
    measure(args.root, args.bc, args.include, args.seed, args.bitstream, args.allocation)
