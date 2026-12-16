"""Build unmodified CoreMark, including main and the POSIX port, with both backends."""

import argparse
from pathlib import Path
import platform
import re
from statistics import median
import subprocess as sp
import tempfile
import time

UNITS = ("core_main", "core_list_join", "core_matrix", "core_state", "core_util", "posix/core_portme")
TARGETS = ("x86_64", "aarch64", "riscv64")
SEEDS = (("0", "e9f5"), ("0x3415", "18f2"))
MIN_TICKS = 10_000_000  # Linux clock() at one million ticks per second.


def run(*args):
    return sp.check_output(args, text=True)


def emit(command):
    result = sp.run(command, stderr=sp.PIPE, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr)


def text_size(objects):
    lines = run("llvm-size", *objects).splitlines()
    return sum(int(line.split()[0]) for line in lines[1:])


def build(opts, cpu, root):
    target = cpu + "-linux-gnu"
    cc = ["clang", "--target=" + target, "-O2", "-static", "-fno-pic"]
    if cpu != platform.machine() and opts.cross:
        cc += ["--sysroot=" + str(opts.cross / target), "--gcc-toolchain=" + str(opts.cross)]
    flags = ["-I" + str(opts.source), "-I" + str(opts.source / "posix"),
             "-DUSE_CLOCK=1", "-DHAS_FLOAT=0", "-DITERATIONS=0"]
    scalar = ["-fno-vectorize", "-fno-slp-vectorize"]
    sources = [opts.source / (name + ".c") for name in UNITS]
    modules = [root / (src.stem + ".bc") for src in sources]
    for src, bc in zip(sources, modules):
        run(*cc, *flags, *scalar, '-DFLAGS_STR="scalar -O2"', "-emit-llvm", "-c", src, "-o", bc)
    paths = {}
    times = {}
    for label in ("fiat", "scalar", "clang"):
        objects = [root / (label + bc.stem + ".o") for bc in modules]
        start = time.perf_counter()
        if label == "fiat":
            batch = [item for pair in zip(modules, objects) for item in pair]
            command = ["build/llvm-object", "tools/llvm_covers.json", *batch]
            samples = []
            for _ in range(5):
                start = time.perf_counter()
                emit(command)
                samples.append(time.perf_counter() - start)
            times[label] = median(samples)
            for bc, obj in zip(modules, objects):
                other = root / "single.o"
                emit([*command[:2], bc, other])
                if other.read_bytes() != obj.read_bytes():
                    raise ValueError(f"batch differs for {bc}")
        else:
            for src, bc, obj in zip(sources, modules, objects):
                if label == "scalar":
                    run(*cc, "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", obj)
                else:
                    run(*cc, *flags, '-DFLAGS_STR="-O2"', "-c", src, "-o", obj)
            times[label] = time.perf_counter() - start
        paths[label] = root / label
        run(*cc, "-fuse-ld=lld", *objects, "-o", paths[label])
        print(cpu, label, "objects ms", round(1000 * times[label], 2),
              "text bytes", text_size(objects), flush=True)
    return paths


def invoke(runner, exe, seed, expected, count):
    output = run(*runner, exe, seed, seed, "0x66", str(count), "7", "1", "2000")

    def number(field):
        return int(re.search(r"^" + field + r"\s*:\s*(\d+)", output, re.M)[1])

    ticks = number("Total ticks")
    crc = dict(re.findall(r"^(?:\[0\])?(seedcrc|crc\w+)\s*:\s*0x([a-f0-9]+)", output, re.M))
    if (number("Iterations") != count or number("CoreMark Size") != 666
            or crc.get("seedcrc") != expected
            or set(crc) != {"seedcrc", "crclist", "crcmatrix", "crcstate", "crcfinal"}):
        raise ValueError(output)
    if ticks < MIN_TICKS:
        if output.count("ERROR!") != 1 or "Must execute for at least 10 secs" not in output:
            raise ValueError(output)
    elif "Correct operation validated" not in output or "ERROR!" in output:
        raise ValueError(output)
    return ticks, crc


def bench(opts, cpu, paths):
    runner = [] if cpu == platform.machine() else ["qemu-" + cpu]
    for seed, expected in SEEDS:
        count = 1000
        while True:
            results = {k: invoke(runner, path, seed, expected, count) for k, path in paths.items()}
            if any(crc != results["clang"][1] for _, crc in results.values()):
                raise ValueError(f"CRC mismatch {results}")
            shortest = min(t for t, _ in results.values())
            if shortest >= MIN_TICKS:
                break
            if not shortest or count >= 10_000_000:
                raise ValueError("CoreMark timing failed")
            count = min(10_000_000, max(count + 1, count * 12_000_000 // shortest))
        print(cpu, "seed", seed, "iterations", count, "validated", results["clang"][1],
              "us/iteration", {k: round(t/count, 3) for k, (t, _) in results.items()}, flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--cross", type=Path)
    parser.add_argument("--cpus", choices=TARGETS, nargs="+", default=TARGETS)
    opts = parser.parse_args()
    sp.run(["md5sum", "-c", "coremark.md5"], cwd=opts.source, check=True)
    for cpu in opts.cpus:
        with tempfile.TemporaryDirectory() as tmp:
            bench(opts, cpu, build(opts, cpu, Path(tmp)))
