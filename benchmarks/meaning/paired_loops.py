"""R125. Match function entries for the three linked scalar codec libraries."""

import argparse
import os
from itertools import permutations
from pathlib import Path
import random
from statistics import median, quantiles
import time

from placement import bodies, plan, run, symbols


def compile_one(bc, obj, mode, offsets=None, packed=False):
    env = os.environ.copy()
    for key in ("FIAT_NATURAL", "FIAT_PAIR"):
        env.pop(key, None)
    if offsets is None:
        env["FIAT_NATURAL"] = "1"
    if mode and not packed:
        env["FIAT_PAIR"] = "1"
    data = "".join(f"{x}\n" for x in (offsets or {}).values())
    tool = "build/llvm-placement" if (mode and not packed) or offsets else "build/llvm-object"
    start = time.perf_counter()
    extra = (["--packed-copies"] if mode else ["--no-packed"]) if packed else []
    if isinstance(packed, Path):
        if not mode:
            tool = packed / Path(tool).name
        extra = ["--simd-regions"]
    elif packed == "regions":
        extra = ["--simd-regions"] if mode else []
    run(tool, *extra, "tools/llvm_covers.json", bc, obj, input=data.encode(), env=env)
    return 1000 * (time.perf_counter() - start)


def reference(root, bc, names, packed=False):
    """Natural placement. Balance all six orders including the Clang control."""
    exes = [root / name for name in ("pair-natural-0", "pair-natural-1", "clang")]
    samples = [[], [], []]
    for order in list(permutations(range(3))) * 4:
        for m in order:
            samples[m].append(list(map(float, run(exes[m], "1").split())))
    for i, name in enumerate(names):
        ratios = [median(a[i] / b[i] for a, b in zip(rows, samples[2]))
                  for rows in samples[:2]]
        print(name, "control/clang, packed/clang" if packed else "default/clang, paired/clang", *ratios)
    if names == ("scan",):
        return
    times = [[], [], []]
    for order in permutations(range(3)):
        for m in order:
            obj = root / "again.o"
            if m == 2:
                start = time.perf_counter()
                run("clang", "-O2", "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", obj)
                elapsed = 1000 * (time.perf_counter() - start)
            else:
                elapsed = compile_one(bc, obj, m, packed=packed)
            times[m].append(elapsed)
    print("control, packed, Clang ms" if packed else "default, paired, Clang ms", *map(median, times))


def sweep(root, bc, include, pairs, seed, packed=False):
    link = ["clang", "-O2", "-static", "-fuse-ld=lld", "-DPAIR_CODECS",
            *["-I" + str(path) for path in include], "benchmarks/meaning/codec.c"]
    if packed == "regions" or isinstance(packed, Path):
        link.insert(1, "-DSLIDE_WINDOW")
    if not include:
        link = ["clang", "-O2", "-static", "-fuse-ld=lld", "-DSCAN_DRIVER",
                "benchmarks/meaning/paired_scan.c"]
    ref = root / "clang"
    start = time.perf_counter()
    run("clang", "-O2", "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", root / "clang.o")
    print("Clang ms", 1000 * (time.perf_counter() - start))
    run(*link, root / "clang.o", "-o", ref)
    expected = run(ref)
    tables, originals, binaries = [], [], {}
    for phase in ("natural", 0, 16, 32, 48):
        offsets = None if phase == "natural" else plan(tables, phase)
        for mode in range(2):
            exe = root / f"pair-{phase}-{mode}"
            obj = exe.with_suffix(".o")
            compile_one(bc, obj, mode, offsets, packed)
            table = symbols(obj)
            body = bodies(obj, table)
            if not table or (tables and list(table) != list(tables[0])):
                raise ValueError("function set or order changed")
            if offsets is None:
                tables.append(table)
                originals.append(body)
            elif body != originals[mode]:
                raise ValueError("body changed under placement")
            run(*link, obj, "-o", exe)
            if run(exe) != expected and include:
                raise ValueError(f"stream differs from clang for {exe}")
            linked = symbols(exe, table)
            if phase == "natural" and not mode:
                base = linked[next(iter(table))][0]
            if offsets and any(linked[k][0] != base + pos for k, pos in offsets.items()):
                raise ValueError("linked addresses differ")
            binaries[phase, mode] = exe
    changed = sum(originals[0][k] != originals[1][k] for k in tables[0])
    if not changed:
        raise ValueError("no activity")
    print(changed, "changed of", len(tables[0]), "body bytes",
          *(sum(map(len, body.values())) for body in originals))
    times = [[], []]
    for i in range(8):
        for mode in (i % 2, 1 - i % 2):
            times[mode].append(compile_one(bc, root / "time.o", mode, packed=packed))
    print("control, packed ms" if packed else "default, paired ms", *map(median, times))
    rng = random.Random(seed)
    samples = {key: [] for key in binaries}
    phases = ["natural", 0, 16, 32, 48]
    for trial in range(2 * pairs):
        if trial % 2 == 0:
            rng.shuffle(phases)
            order = [(p, rng.randrange(2)) for p in phases]
        else:
            order = [(p, 1-m) for p, m in reversed(order)]
        for p, first in order:
            for m in (first, 1-first):
                row = tuple(map(float, run(binaries[p, m], "1").split()))
                samples[p, m].append(row)
                print("sample", trial, p, m, *row)
    names = ("lz4", "zlib", "zstd") if include else ("scan",)
    unit = "us" if include else "ns"
    for p in ("natural", 0, 16, 32, 48):
        for i, name in enumerate(names):
            a, b = ([row[i] for row in samples[p, m]] for m in range(2))
            ratios = [y/x for x, y in zip(a, b)]
            lo, mid, hi = quantiles(ratios, n=4)
            print(f"{p} {name} {unit} {median(a):.2f} {median(b):.2f} "
                  f"ratio {mid:.4f} IQR {lo:.4f} {hi:.4f}")

    reference(root, bc, names, packed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("bc", type=Path)
    parser.add_argument("include", type=Path, nargs="*", help="codec header directories, omit for scan")
    parser.add_argument("--pairs", type=int, default=12)
    parser.add_argument("--seed", type=int, default=125)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--region-baseline", type=Path,
                       help="compare --simd-regions with llvm-object and llvm-placement in this directory")
    modes.add_argument("--regions", action="store_true", help="compare SIMD regions on 256 KiB")
    modes.add_argument("--packed", action="store_true", help="compare --no-packed with --packed-copies")
    args = parser.parse_args()
    if args.region_baseline:
        args.packed = args.region_baseline
    if args.regions:
        args.packed = "regions"
    if args.packed and not args.include:
        parser.error("SIMD comparison needs codec bitcode and headers")
    if args.pairs < 1:
        parser.error("need at least one pair")
    args.root.mkdir(exist_ok=True, parents=True)
    sweep(args.root, args.bc, args.include, args.pairs, args.seed, args.packed)
