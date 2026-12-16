"""Compile the Zstandard library and both simple examples from unmodified C."""

import argparse
from pathlib import Path
import platform
import random
import re
from statistics import median
import subprocess as sp
import tempfile
import time

TARGETS = ("x86_64", "aarch64", "riscv64")
# The upstream example discards decoded bytes. Use the same library objects
# with a separate consumer to check every byte, even for empty input.
READER = """
#include <stdio.h>
#include <stdlib.h>
#include "zstd.h"
int main(void) {
    size_t cap = 2 << 20;
    void *src = malloc(cap), *dst = malloc(cap);
    if (!src || !dst) return 1;
    size_t n = fread(src, 1, cap, stdin);
    if (ferror(stdin) || !feof(stdin)) return 2;
    size_t len = ZSTD_decompress(dst, cap, src, n);
    if (ZSTD_isError(len)) return 3;
    return fwrite(dst, 1, len, stdout) != len;
}
"""


def build(opts, cpu, root):
    z = opts.source
    target = cpu + "-linux-gnu"
    cc = ["clang", "--target=" + target, "-O2", "-static", "-fno-pic"]
    if cpu != platform.machine() and opts.cross:
        cc += ["--sysroot=" + str(opts.cross / target), "--gcc-toolchain=" + str(opts.cross)]
    flags = ["-I" + str(z / "lib"), "-fno-vectorize", "-fno-slp-vectorize",
             "-DZSTD_DISABLE_ASM=1", "-DZSTD_LEGACY_SUPPORT=0", "-DZSTD_TRACE=0",
             "-DXXH_NAMESPACE=ZSTD_", "-DDYNAMIC_BMI2=0", "-DXXH_VECTOR=0"]
    if not opts.simd:
        flags.extend(["-DZSTD_NO_INTRINSICS", "-DXXH_NO_INLINE_HINTS"])
    sources = [p for d in ("common", "compress", "decompress")
               for p in sorted((z / "lib" / d).glob("*.c"))]
    sources += [z / "examples" / ("simple_" + k + ".c") for k in ("compression", "decompression")]
    if len(sources) != 28 or len({s.stem for s in sources}) != 28:
        raise ValueError("expected the Zstandard 1.5.7 source layout")
    modules = [root / (s.stem + ".bc") for s in sources]
    for src, bc in zip(sources, modules):
        sp.run([*cc, *flags, "-emit-llvm", "-c", src, "-o", bc], check=True)
    reader = root / "reader.o"
    sp.run([*cc, *flags, "-c", "-xc", "-", "-o", reader], input=READER, text=True, check=True)
    row = root / "row.o"
    if opts.simd:
        sp.run([*cc, *flags, "-c", "benchmarks/meaning/zstd_row.c", "-o", row], check=True)
    labels = ["fiat", "clang"] + (["previous"] if opts.previous else [])
    if opts.simd and cpu == platform.machine():
        labels.append("optimized")
    for label in labels:
        objects = [root / (label + bc.stem + ".o") for bc in modules]
        if label in ("fiat", "previous"):
            compiler = opts.previous if label == "previous" else "build/llvm-object"
            options = ["--joint=chains"] if opts.chains and label == "fiat" else []
            batch = [item for pair in zip(modules, objects) for item in pair]
            times = []
            for _ in range(5):
                start = time.perf_counter()
                run = sp.run([compiler, *options, "tools/llvm_covers.json", *batch],
                             stderr=sp.PIPE, text=True)
                if run.returncode:
                    raise RuntimeError(run.stderr)
                times.append(time.perf_counter() - start)
            print(cpu, label, "28 objects ms", round(median(times) * 1000, 2), flush=True)
        elif label == "optimized":
            normal = [flag for flag in flags if not flag.startswith("-fno-")]
            for src, obj in zip(sources[:-2], objects):
                sp.run([*cc, *normal, "-c", src, "-o", obj], check=True)
        else:
            for bc, obj in zip(modules, objects):
                sp.run([*cc, "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", obj], check=True)
        if opts.simd:
            sp.run([*cc, "-fuse-ld=lld", *objects[:-2], row, "-o", root / (label + "row")],
                   check=True)
        if label in ("optimized", "previous"):
            continue
        for main, name in zip([*objects[-2:], reader], ("compress", "decompress", "reader")):
            sp.run([*cc, "-fuse-ld=lld", *objects[:-2], main, "-o", root / (label + name)],
                   check=True)


def row_stats(binary):
    """Count x86-64 instructions up to the next symbol, including padding."""
    dump = sp.check_output(["llvm-objdump", "-d", "--no-show-raw-insn", binary], text=True)
    names = {f"<ZSTD_RowFindBestMatch_noDict_4_{i}>:" for i in (4, 5, 6)}
    found = set()
    active = False
    total = stack = moves = lea = 0
    for line in dump.splitlines():
        if line.endswith(">:"):
            name = line.split()[-1]
            active = name in names
            if active:
                found.add(name)
        elif active and (m := re.match(r"\s*[0-9a-f]+:\s+(\S+)\s*(.*)", line)):
            op, operands = m.groups()
            total += 1
            stack += "(%rsp" in operands
            moves += op == "movq" and "(" not in operands and "$" not in operands
            lea += op == "leaq"
    if found != names:
        raise ValueError(f"{binary} missing row symbols {sorted(names - found)}")
    print(binary.name, "instructions", total, "stack refs", stack, "register movq", moves, "leaq", lea)


def rows(cpu, root, previous, stats):
    native = cpu == platform.machine()
    runner = [] if native else ["qemu-" + cpu]
    labels = ["fiat", "clang"] + (["optimized"] if native else [])
    if previous:
        labels.insert(1, "previous")
    if stats and cpu == "x86_64":
        for label in labels:
            row_stats(root / (label + "row"))
    frames = [sp.check_output([*runner, root / (k + "row")], timeout=60) for k in labels]
    if not frames[0] or len(set(frames)) != 1:
        raise ValueError(f"{cpu} row frame mismatch")
    print(cpu, "16/32/64-byte row frames matched", flush=True)
    if native:
        samples = {k: [] for k in labels}
        for trial in range(10 if previous else 5):
            for label in labels if trial % 2 == 0 else reversed(labels):
                out = sp.check_output([root / (label + "row"), "32"], timeout=60)
                samples[label].append(list(map(float, out.split())))
        for i in range(3):
            print(cpu, 16 << i, "byte rows us/roundtrip",
                  {k: median(row[i] for row in samples[k]) for k in labels}, flush=True)


def check(cpu, root):
    runner = [] if cpu == platform.machine() else ["qemu-" + cpu]
    rng = random.Random(56)
    data = [b"", b"x", bytes(range(256)), rng.randbytes(131071),
            b"abcdefgh" * 16384, rng.randbytes(65535) * 3, b"compress me! " * 80000]
    src = root / "input"
    compressed = root / "input.zst"
    for raw in data:
        src.write_bytes(raw)
        frames = []
        for label in ("clang", "fiat"):
            compressed.unlink(missing_ok=True)
            sp.check_output([*runner, root / (label + "compress"), src], timeout=30)
            frames.append(compressed.read_bytes())
        if frames[0] != frames[1]:
            raise ValueError(f"{cpu} compressor mismatch on {len(raw)} bytes")
        for label, frame in zip(("fiat", "clang"), frames):
            compressed.write_bytes(frame)
            sp.check_output([*runner, root / (label + "decompress"), compressed], timeout=30)
            output = sp.check_output([*runner, root / (label + "reader")], input=frame, timeout=30)
            if output != raw:
                raise ValueError(f"{cpu} {label} decoder mismatch on {len(raw)} bytes")
    print(cpu, len(data), "identical frames and cross-decoded payloads", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("--simd", action="store_true", help="enable explicit SIMD and check row matching")
    parser.add_argument("--previous", type=Path, help="check and time another llvm-object on the same row inputs")
    parser.add_argument("--chains", action="store_true", help="use --joint=chains for the current backend")
    parser.add_argument("--row-stats", action="store_true", help="count x86-64 row instructions with llvm-objdump")
    parser.add_argument("--cross", type=Path)
    parser.add_argument("--cpus", choices=TARGETS, nargs="+", default=TARGETS)
    opts = parser.parse_args()
    if (opts.previous or opts.row_stats) and not opts.simd:
        parser.error("--previous and --row-stats require --simd")
    for cpu in opts.cpus:
        with tempfile.TemporaryDirectory() as tmp:
            build(opts, cpu, Path(tmp))
            check(cpu, Path(tmp))
            if opts.simd:
                rows(cpu, Path(tmp), opts.previous, opts.row_stats)
