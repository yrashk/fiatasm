"""Check all seven upstream bzip2 library modules and time sample2."""

import argparse
from pathlib import Path
import platform
import shutil
from statistics import median
import subprocess as sp
import tempfile
import time

from codec import run, text_bytes


def bench(cpu, root, opts):
    triple = cpu + "-linux-gnu"
    cc = ["clang", "--target=" + triple, "-O2", "-DBZ_NO_STDIO", "-fno-pic", "-I" + str(opts.src)]
    runner = []
    if cpu != platform.machine():
        runner = [shutil.which("qemu-" + cpu) or "qemu-" + cpu + "-static"]
        if opts.cross:
            cc += ["--sysroot=" + str(opts.cross / triple), "--gcc-toolchain=" + str(opts.cross)]
    batch = ["build/llvm-object", "tools/llvm_covers.json"]
    objects = {"clang": [], "fiat": []}
    for name in "blocksort huffman crctable randtable compress decompress bzlib".split():
        source = opts.src / (name + ".c")
        bc = root / (name + ".bc")
        run(*cc, "-fno-vectorize", "-fno-slp-vectorize", "-emit-llvm", "-c", source, "-o", bc)
        for kind, paths in objects.items():
            obj = root / (name + kind + ".o")
            paths.append(obj)
            if kind == "clang":
                run(*cc, "-c", source, "-o", obj)
            else:
                batch.extend([bc, obj])
                run(*batch[:2], bc, obj)
    cold = [p.read_bytes() for p in objects["fiat"]]
    times = []
    for _ in range(5):
        start = time.perf_counter()
        run(*batch)
        times.append(1000 * (time.perf_counter() - start))
    if cold != [p.read_bytes() for p in objects["fiat"]]:
        raise RuntimeError("batch and individual objects differ")
    print(cpu, "7 modules, median BC to ELF ms", round(median(times), 1), flush=True)

    def execute(kind, level, reps):
        data = (opts.src / f"sample{level}.ref").read_bytes()
        return sp.check_output(
            [*runner, root / kind, str(level), str(reps)], input=data, timeout=120
        )

    for kind, paths in objects.items():
        driver = Path(__file__).with_name("bzip.c")
        run(*cc, "-static", "-fuse-ld=lld", driver, *paths, "-o", root / kind)
        for level in (1, 2, 3):
            if execute(kind, level, 1) != (opts.src / f"sample{level}.bz2").read_bytes():
                raise RuntimeError(f"{kind} sample{level} stream mismatch")
        print(cpu, kind, "text", text_bytes(paths), "3 streams matched", flush=True)
    samples = {kind: [] for kind in objects}
    for trial in range(5):
        for kind in (objects if trial % 2 == 0 else reversed(objects)):
            samples[kind].append(float(execute(kind, 2, 2 if runner else 8)))
    clang, fiat = (median(samples[k]) for k in ("clang", "fiat"))
    print(cpu, "sample2 us clang", clang, "fiat", fiat, "ratio", round(fiat / clang, 3), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("src", type=Path)
    parser.add_argument("--cross", type=Path, help="cross GCC prefix with <target>/lib")
    parser.add_argument("--cpus", nargs="+", default=["x86_64", "aarch64", "riscv64"])
    args = parser.parse_args()
    for cpu in args.cpus:
        with tempfile.TemporaryDirectory() as d:
            bench(cpu, Path(d), args)
