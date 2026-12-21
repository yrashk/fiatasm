"""Factorial comparison of x64 vector grouping and nonzero scans on R128 bitcode."""
import argparse
import os
import random
import shlex
import time
from pathlib import Path
from statistics import median
from placement import bodies, plan, run, symbols

FLAGS = [["--no-scan"], ["--vector-only"], [], ["--vector-blocks"]]


def measure(root, bc, include, seed, bitstream=False, allocation=False,
            variants=None, corpus=None, split=False, trials=24, previous=None, zstd_level=3):
    modes = [[], ["--bit-shifts"], ["--bit-fields"], ["--bit-priority"]] if bitstream else FLAGS
    if allocation:
        modes = [[], ["--bit-fields"], ["--bit-priority"], ["--bitstream"]]
    if variants:
        modes = [shlex.split(flags) for flags in variants]
    policies = [flags.pop(0)[1:] if flags and flags[0] in ("@reads", "@unary", "@previous") else None
                for flags in modes]
    if "previous" in policies and previous is None:
        raise ValueError("@previous requires --previous pointing to an llvm-placement build")
    ref_id = len(modes)
    payload = corpus.read_bytes() if corpus else None
    if payload is not None and len(payload) != 262144:
        raise ValueError("expected a 256 KiB corpus")
    root.mkdir(exist_ok=True, parents=True)
    link = ["clang", "-O2", "-static", "-fuse-ld=lld", "-DPAIR_CODECS", f"-DFIAT_BENCH_ZSTD_LEVEL={zstd_level}", "-DSLIDE_WINDOW",
            *["-I"+str(path) for path in include], "benchmarks/meaning/codec.c"]
    if payload is not None:
        link.insert(1, "-DCODEC_STDIN")
    start = time.perf_counter()
    run("clang", "-O2", "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", root/"ref.o")
    print("Clang ms", (time.perf_counter()-start)*1000)
    ref = root/"ref"
    run(*link, root/"ref.o", "-o", ref)
    expected = run(ref, input=payload)
    tables, original, bins = [], {}, {}
    phases = ["natural", 0, 16, 32, 48]
    times = [[] for _ in modes]
    env = os.environ.copy()
    for var in ("FIAT_NATURAL", "FIAT_PAIR", "FIAT_SINK"):
        env.pop(var, None)

    def emit(index, obj, data=None):
        options = env.copy()
        if policies[index] in ("reads", "unary"):
            options["FIAT_SINK"] = policies[index]
        if data is None:
            options["FIAT_NATURAL"] = "1"
        tool = "build/llvm-placement" if data is not None or any(policies) else "build/llvm-object"
        if policies[index] == "previous":
            tool = previous.resolve()
        run(tool, *modes[index], "tools/llvm_covers.json", bc, obj, input=data, env=options)

    for phase in phases:
        offsets = None if phase == "natural" else plan(tables, phase)
        data = "".join(f"{x}\n" for x in (offsets or {}).values()).encode()
        for m in range(ref_id):
            exe = root/f"run-{phase}-{m}"
            obj = exe.with_suffix(".o")
            emit(m, obj, data if offsets else None)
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
            if run(exe, input=payload) != expected:
                raise ValueError(f"bad stream {exe}")
            linked = symbols(exe, table)
            if not offsets and not m:
                base = linked[next(iter(table))][0]
            if offsets and any(linked[k][0] != base + pos for k, pos in offsets.items()):
                raise ValueError("entry addresses differ")
            bins[phase, m] = exe
    rng = random.Random(seed)
    samples = {p: [] for p in phases}
    labels = ("lz4", "zlib", "zstd")
    extra = []
    if split:
        labels = [f"{codec}-{op}" for codec in labels for op in ("encode", "decode")]
        extra = ["--phases"]
    for trial in range(trials):
        if not trial % 2:
            rng.shuffle(phases)
            orders = []
            for p in phases:
                count = ref_id + (p == "natural")
                orders.append((p, rng.sample(range(count), count)))
        else:
            orders = [(p, order[::-1]) for p, order in reversed(orders)]
        for p, order in orders:
            row = {}
            for m in order:
                times_us = run(ref if m == ref_id else bins[p, m], "1", *extra, input=payload)
                row[m] = list(map(float, times_us.split()))
                if len(row[m]) != len(labels):
                    raise ValueError("unexpected timing output")
            samples[p].append(row)
            print("sample", trial, p, row)
    for p, rows in samples.items():
        for i, name in enumerate(labels):
            for control in ([0, ref_id] if p == "natural" else [0]):
                print(p, name, "vs", control, *[round(median(r[m][i]/r[control][i] for r in rows),4)
                                                for m in range(ref_id)])
    for i in range(8):
        for m in range(ref_id):
            j = (i+m) % ref_id
            start = time.perf_counter()
            emit(j, root/"time.o")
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
    modes.add_argument("--variant", action="append",
                       help="one flag string per build, optional @unary, @reads or @previous prefix")
    parser.add_argument("--previous", type=Path, help="saved llvm-placement for @previous variants")
    parser.add_argument("--input", type=Path, help="exactly 256 KiB to replace the periodic input")
    parser.add_argument("--phases", action="store_true", help="measure encoding and decoding separately")
    parser.add_argument("--zstd-level", type=int, default=3, help="compression level for all Zstd runs")
    parser.add_argument("--trials", type=int, default=24)
    args = parser.parse_args()
    if args.trials <= 0 or args.trials % 2:
        parser.error("--trials requires a positive even count")
    measure(args.root, args.bc, args.include, args.seed, args.bitstream, args.allocation,
            args.variant, args.input, args.phases, args.trials, args.previous, args.zstd_level)
