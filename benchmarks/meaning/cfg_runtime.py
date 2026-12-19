"""Link and time R99 demand.py batches against Clang on identical x86-64 bitcode."""

import argparse
from itertools import permutations
from pathlib import Path
import random
from statistics import median
import subprocess as sp
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from zstd import READER


def link(root, source, sqlite, zstd):
    cc = ["clang", "--target=x86_64-linux-gnu", "-O2", "-static", "-fno-pic"]
    reader = root / "reader.o"
    sp.run([*cc, "-I", source/"zstd/lib", "-xc", "-c", "-", "-o", reader],
           input=READER, text=True, check=True)
    for label in ("0", "1", "clang"):
        for name, modules in (("sqlite", [sqlite]), ("zstd", sorted(zstd.glob("*.bc")))):
            batch = root / ("control-x86_64-" + name)
            objs = {}
            for i, bc in enumerate(modules):
                obj = batch / f"{label}-{i}.o"
                if label == "clang":
                    sp.run([*cc, "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", obj],
                           check=True)
                objs[bc.stem] = obj
            if name == "sqlite":
                sp.run([*cc, "-fuse-ld=lld", "-I", source/"sqlite", "benchmarks/meaning/sqlite.c",
                        *objs.values(), "-o", root/(label + name)], check=True)
            else:
                compress = objs.pop("simple_compression")
                objs.pop("simple_decompression")
                assert len(objs) == 26
                for suffix, main in (("compress", compress), ("reader", reader)):
                    sp.run([*cc, "-fuse-ld=lld", *objs.values(), main, "-o", root/(label + suffix)],
                           check=True)


def measure(name, run, cycles=0):
    samples = {k: [] for k in ("0", "1", "clang")}
    expected = run("clang")
    # The historical alternating order always places the candidate second.
    # For longer runs balance all positions and all adjacent pairs.
    if cycles:
        orders = [tuple(samples), *list(permutations(samples)) * cycles]
    else:
        orders = [list(samples)[::(-1)**i] for i in range(22)]
    for i, order in enumerate(orders):
        for label in order:
            start = perf_counter_ns()
            result = run(label)
            elapsed = (perf_counter_ns() - start) / 1e6
            if result != expected:
                raise ValueError(f"{label} {name} mismatch")
            if i:
                samples[label].append(elapsed)
    print(name, "ms", {k: round(median(v), 3) for k, v in samples.items()})
    if cycles:
        for a, b in (("0", "clang"), ("1", "clang"), ("1", "0")):
            ratios = sorted(x/y for x, y in zip(samples[a], samples[b]))
            q = len(ratios) // 4
            print(a, "/", b, "paired median, quartiles, wins",
                  round(median(ratios), 4), round(ratios[q], 4),
                  round(ratios[-1-q], 4), sum(r < 1 for r in ratios), "/", len(ratios))
        return
    for label in ("0", "clang"):
        ratios = sorted(a/b for a, b in zip(samples["1"], samples[label]))
        print("1 /", label, "median and middle 11", *(round(ratios[i], 4) for i in (10, 5, 15)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("root", "source", "sqlite", "zstd"):
        parser.add_argument(arg, type=Path)
    parser.add_argument("--reuse", action="store_true")
    parser.add_argument("--cycles", type=int, default=0,
                        help="repeat all six run orders this many times")
    opts = parser.parse_args()
    if opts.cycles < 0:
        parser.error("--cycles must be nonnegative")
    root = opts.root.resolve()
    if not opts.reuse:
        link(root, opts.source, opts.sqlite, opts.zstd)
    raw = random.Random(99).randbytes(65535) * 24

    def roundtrip(label):
        frame.unlink(missing_ok=True)
        sp.check_output([root/(label + "compress"), src], timeout=30)
        data = frame.read_bytes()
        if sp.check_output([root/(label + "reader")], input=data, timeout=30) != raw:
            raise ValueError("decoder mismatch")
        return data

    measure("sqlite", lambda k: sp.check_output([root/(k + "sqlite"), "10"], timeout=30), opts.cycles)
    with TemporaryDirectory(dir=root) as tmp:
        src = Path(tmp) / "input"
        src.write_bytes(raw)
        frame = Path(tmp) / "input.zst"
        measure("zstd", roundtrip, opts.cycles)
