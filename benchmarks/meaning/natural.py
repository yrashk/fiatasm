"""Separate encode and decode with ordinary static linking on the matched.py inputs."""

import argparse
import random
from pathlib import Path
from statistics import geometric_mean

from placement import run
from placement_pairs import aggregate


def link(args):
    root = args.directory
    plain = root / "plain.o"
    run("clang", "-O2", "-Xclang", "-disable-llvm-passes", "-c", args.bc, "-o", plain)
    binaries = []
    for name in ("plain", "clang", "fiat", "previous"):
        exe = root / ("natural-" + name)
        run("clang", "-O2", "-static", "-fuse-ld=lld", "-DCODEC_STDIN", "-DPAIR_CODECS",
            "-DSLIDE_WINDOW", *["-I" + str(p) for p in args.include],
            "benchmarks/meaning/codec.c", root / (name + ".o"), "-o", exe)
        binaries.append(exe)
    return binaries


def sample(binaries, path, trials, seed, log):
    data = path.read_bytes()
    if len(data) != 262144:
        raise ValueError(path)
    if len({run(exe, input=data) for exe in binaries}) != 1:
        raise ValueError("output mismatch")
    rng = random.Random(seed)
    rows = []
    with log.open("w") as stream:
        for i in range(trials):
            order = rng.sample(range(4), 4) if i % 2 == 0 else order[::-1]
            row = {}
            for k in order:
                output = run(binaries[k], "1", "--phases", input=data)
                times = list(map(float, output.split()))
                if len(times) != 6 or min(times) <= 0:
                    raise ValueError(times)
                for j in (0, 2, 4):
                    times.append(times[j] + times[j + 1])
                row[k] = times
            print(i, row, file=stream, flush=True)
            rows.append(row)
    return rows


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path, help="matched.py output built with --previous")
    p.add_argument("bc", type=Path)
    p.add_argument("include", type=Path, nargs=3)
    p.add_argument("--input", type=Path, action="append", required=True)
    p.add_argument("--trials", type=int, default=48)
    p.add_argument("--seed", type=int, default=296)
    args = p.parse_args()
    if args.trials < 2 or args.trials % 2:
        p.error("expected a positive even trial count")
    binaries = link(args)
    groups = []
    for i, path in enumerate(args.input):
        print("input", path, flush=True)
        groups.append(sample(binaries, path, args.trials, args.seed + i,
                             args.directory / f"natural-{args.seed}-{i}.log"))
    print("| Phase | Sectioned / plain Clang | Current / plain Clang | Current / previous |")
    print("| --- | ---: | ---: | ---: |")
    totals = []
    for i, phase in enumerate(("LZ4 encode", "LZ4 decode", "zlib encode", "zlib decode",
                               "Zstd encode", "Zstd decode", "LZ4 sum", "zlib sum", "Zstd sum")):
        cells = []
        for a, b in ((1, 0), (2, 0), (2, 3)):
            ratios = [aggregate([g], a, b, i)[0] for g in groups]
            cells.append(geometric_mean(ratios))
        print("|", phase, "|", " | ".join(f"{x:.4f}" for x in cells), "|")
        if i >= 6:
            totals.append(cells)
    print("| Overall sum |", " | ".join(f"{geometric_mean(c):.4f}" for c in zip(*totals)), "|")
