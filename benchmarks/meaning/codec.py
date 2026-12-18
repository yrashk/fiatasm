"""Build and execute upstream LZ4 and zlib examples and benchmark their libraries."""

import argparse
import hashlib
from itertools import permutations
from pathlib import Path
import platform
import shutil
from statistics import median
import subprocess as sp
import tempfile
import time


def run(*cmd):
    return sp.check_output(cmd, timeout=120)


def text_bytes(objects):
    lines = run("llvm-size", "--format=sysv", *objects).decode().splitlines()
    return sum(int(line.split()[1]) for line in lines if line.startswith(".text"))


def bench(cpu, root, opts):
    target = cpu + "-linux-gnu"
    cc = ["clang", "--target=" + target, "-O2", "-I" + str(opts.lz4 / "lib"), "-I" + str(opts.zlib)]
    runner = []
    if cpu != platform.machine():
        runner = [shutil.which("qemu-" + cpu) or "qemu-" + cpu + "-static"]
        if opts.cross:
            cc += ["--sysroot=" + str(opts.cross / target), "--gcc-toolchain=" + str(opts.cross)]
    sources = [opts.lz4 / "lib/lz4.c"] + [
        opts.zlib / (name + ".c")
        for name in "adler32 compress crc32 deflate infback inffast inflate inftrees trees uncompr zutil".split()
    ]
    examples = [opts.lz4 / "tests/decompress-partial.c", opts.zlib / "test/example.c"]
    paths = {}
    frontend = time.perf_counter()
    for source in sources + examples:
        bc = root / (source.stem + ".bc")
        flags = ["-DZ_SOLO"] if source == examples[1] else []
        run(
            *cc,
            *flags,
            "-fno-vectorize",
            "-fno-slp-vectorize",
            "-emit-llvm",
            "-c",
            source,
            "-o",
            bc,
        )
        paths[source] = (bc, flags)
    print(cpu, "C to scalar BC ms", round(1000 * (time.perf_counter() - frontend)), flush=True)
    samples = {}
    binaries = {}
    expected = None
    jobs = []
    kinds = ["clang", "fiat"]
    if opts.previous:
        kinds.append("previous")
    for kind in kinds:
        options = ["--page-reads"] if kind == "fiat" and opts.page_reads else []
        if kind == "fiat" and opts.timed_values:
            options.append("--timed-values")
        elif kind == "fiat" and opts.block_values:
            options.append("--block-values")
        if kind == "fiat" and opts.schedule_learned:
            options.append("--schedule-learned")
        if kind == "fiat" and opts.joint:
            options.append("--joint=" + opts.joint)
        objects = []
        start = time.perf_counter()
        for source in sources + examples:
            bc, flags = paths[source]
            obj = root / (source.stem + "-" + kind + ".o")
            if kind != "clang":
                run(
                    opts.previous if kind == "previous" else "build/llvm-object",
                    *options,
                    "tools/llvm_covers.json",
                    bc,
                    obj,
                )
            else:
                run(*cc, *flags, "-c", source, "-o", obj)
            objects.append(obj)
        elapsed = time.perf_counter() - start
        if kind != "clang":
            batch = []
            for (bc, _), obj in zip(paths.values(), objects):
                batch.extend([bc, obj.with_suffix(".batch.o")])
            compiler = opts.previous if kind == "previous" else "build/llvm-object"
            jobs.append((kind, [compiler, *options], batch, objects))
        lib = objects[:-2]
        link = [*cc, "-static", "-fuse-ld=lld"]
        results = []
        for i, example in enumerate(objects[-2:]):
            exe = root / ("upstream" + str(i))
            run(*link, example, *(lib[1:] if i else lib[:1]), "-o", exe)
            results.append(run(*runner, exe))
        exe = root / kind
        run(*link, "benchmarks/meaning/codec.c", *lib, "-o", exe)
        binaries[kind] = exe
        results.append(run(*runner, exe))
        if expected is None:
            expected = results
        elif results != expected:
            raise RuntimeError("upstream stdout or compressed streams differ")
        print(
            cpu,
            kind,
            "14 modules",
            round(elapsed * 1000),
            "ms",
            "codec text bytes",
            text_bytes(lib[:1]),
            text_bytes(lib[1:]),
            hashlib.sha256(results[-1]).hexdigest(),
            flush=True,
        )
        samples[kind] = []
    # Alternate batch order on identical bitcode and compare each compiler
    # against its own individual objects.
    durations = {name: [] for name, _, _, _ in jobs}
    for trial in range(5):
        for name, compiler, args, _ in (jobs if trial % 2 == 0 else reversed(jobs)):
            start = time.perf_counter()
            run(*compiler, "tools/llvm_covers.json", *args)
            durations[name].append(1000 * (time.perf_counter() - start))
    for name, _, args, objects in jobs:
        print(cpu, name, "median batch BC to object ms", round(median(durations[name]), 1))
        for obj, path in zip(objects, args[1::2]):
            if obj.read_bytes() != path.read_bytes():
                raise RuntimeError("batch and individual objects differ")
    # Compare the backends on identical scalar BC as a separate measurement.
    start = time.perf_counter()
    for bc, _ in paths.values():
        run(*cc[:3], "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", root / "baseline.o")
    print(
        cpu, "clang scalar BC to object ms", round(1000 * (time.perf_counter() - start)), flush=True
    )
    orders = (list(permutations(kinds)) * opts.cycles if opts.cycles else
              [kinds[::(-1)**trial] for trial in range(5)])
    for order in orders:
        for kind in order:
            times = run(*runner, binaries[kind], str(8 if runner else 64))
            samples[kind].append(list(map(float, times.split())))
    for i, name in enumerate(("lz4", "zlib")):
        clang, fiat = [median(row[i] for row in samples[k]) for k in ("clang", "fiat")]
        if opts.cycles:
            for a, b in [("fiat", "clang")] + ([("previous", "clang"), ("fiat", "previous")]
                                              if opts.previous else []):
                ratios = [x[i]/y[i] for x, y in zip(samples[a], samples[b])]
                print(cpu, name, a, "/", b, "paired median", round(median(ratios), 4),
                      "wins", sum(r < 1 for r in ratios), "/", len(ratios))
        if opts.previous:
            old = median(row[i] for row in samples["previous"])
            print(cpu, name, "previous us", old, "current / previous", round(fiat / old, 3))
        print(
            cpu,
            name,
            "us/roundtrip clang",
            clang,
            "fiat",
            fiat,
            "ratio",
            round(fiat / clang, 3),
            flush=True,
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lz4", type=Path)
    parser.add_argument("zlib", type=Path)
    parser.add_argument("--cross", type=Path, help="cross GCC prefix with <target>/lib")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--timed-values", action="store_true")
    mode.add_argument("--block-values", action="store_true")
    mode.add_argument("--joint", choices=["forms", "ties", "both", "learned", "chains", "loops", "paths", "local-paths", "priced", "budget", "hot", "abi", "entry", "wrap", "bind"])
    mode.add_argument("--schedule-learned", action="store_true", help="use calibrated x86 scheduling")
    mode.add_argument(
        "--page-reads",
        action="store_true",
        help="allow speculative same-page reads for the current backend",
    )
    parser.add_argument("--previous", type=Path, help="also compare a prior llvm-object executable")
    parser.add_argument("--cpus", nargs="+", default=["x86_64", "aarch64", "riscv64"])
    parser.add_argument("--cycles", type=int, default=0,
                        help="repeat all runtime orders this many times")
    opts = parser.parse_args()
    if opts.cycles < 0:
        parser.error("--cycles must be nonnegative")
    with tempfile.TemporaryDirectory() as d:
        for cpu in opts.cpus:
            bench(cpu, Path(d), opts)
