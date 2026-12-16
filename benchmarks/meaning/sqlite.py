"""Compare mixed Fiat/Clang SQLite with split and unsplit Clang controls."""

import argparse
from collections import Counter
import hashlib
from pathlib import Path
import platform
import re
from statistics import median
import subprocess as sp
import tempfile
from time import perf_counter

TARGETS = ("x86_64", "aarch64", "riscv64")
# This filter describes the scalar SQLite 3.46.1 build below. A failure in
# a selected function aborts the run. Never silently retry it with Clang.
EXCLUSIONS = {
    "variadic": r"^define .*?\.\.\.",
    "floating": r"\b(?:double|float|x86_fp80|fp128)\b",
    "synchronization": r"\b(?:cmpxchg|atomicrmw|fence)\b",
    "wide": r"\bi128\b|<\d+ x ",
    "intrinsic": r"@llvm\.(?:ssub|scmp|va_)",
}


def partition(root, cpu, report):
    # llvm-extract externalizes internal symbols. Give internal fastcc
    # definitions and their call sites the same C ABI before separating
    # them. The unsplit control keeps the original calling conventions.
    text = sp.check_output(["llvm-dis", root / "full.bc", "-o", "-"], text=True)
    text = re.sub(r"(?m)^(define internal |  .*?call )fastcc ", r"\1", text)
    if "fastcc " in text:
        raise ValueError("unhandled fastcc in SQLite input")
    sp.run(["llvm-as", "-o", root / "base.bc"], input=text, text=True, check=True)
    functions = {}
    for match in re.finditer(r"(?ms)^define [^\n]*?@([\w.$-]+)\([^\n]*\{\n.*?^}", text):
        functions[match[1]] = next(
            (k for k, pattern in EXCLUSIONS.items() if re.search(pattern, match[0])), "fiat"
        )
    if len(functions) != len(re.findall(r"(?m)^define ", text)):
        raise ValueError("unparsed definition")
    names = [name for name, kind in functions.items() if kind == "fiat"]
    if not {"sqlite3_open", "sqlite3_exec", "sqlite3_prepare_v2", "sqlite3BtreeInsert"} <= set(names):
        raise ValueError("missing SQLite coverage")
    print(cpu, len(functions), "definitions", dict(Counter(functions.values())), flush=True)
    if report:
        report.mkdir(parents=True, exist_ok=True)
        (report / (cpu + ".tsv")).write_text("function\tpartition\n" + "".join(
            f"{name}\t{kind}\n" for name, kind in sorted(functions.items())))
    for label, options in [("part", []), ("other", ["--delete"])]:
        sp.run(["llvm-extract", root / "base.bc", *options, *["--func=" + f for f in names],
                "-o", root / (label + ".bc")], check=True)


def timed(cmd):
    start = perf_counter()
    sp.run(cmd, check=True)
    return (perf_counter() - start) * 1000


def bench(opts, cpu, root):
    target = cpu + "-linux-gnu"
    native = cpu == platform.machine()
    cc = ["clang", "--target=" + target, "-O2", "-static", "-fno-pic"]
    if not native and opts.cross:
        cc += ["--sysroot=" + str(opts.cross / target), "--gcc-toolchain=" + str(opts.cross)]
    timed([*cc, "-DSQLITE_THREADSAFE=0", "-DSQLITE_OMIT_LOAD_EXTENSION",
           "-fno-vectorize", "-fno-slp-vectorize", "-emit-llvm", "-c",
           opts.source / "sqlite3.c", "-o", root / "full.bc"])
    start = perf_counter()
    partition(root, cpu, opts.report)
    print(cpu, "partition ms", round(1000 * (perf_counter() - start), 1), flush=True)
    for label in ["fiat", "other", "part", "full"]:
        src = root / (("part" if label == "fiat" else label) + ".bc")
        compiler = (["build/llvm-object", "tools/llvm_covers.json"] if label == "fiat"
                    else [*cc, "-Xclang", "-disable-llvm-passes", "-c"])
        obj = root / (label + ".o")
        args = [*compiler, src, obj] if label == "fiat" else [*compiler, src, "-o", obj]
        elapsed = timed(args)
        sections = sp.check_output(["llvm-size", "--format=sysv", obj], text=True)
        size = sum(int(line.split()[1]) for line in sections.splitlines() if line.startswith(".text"))
        print(cpu, label, "backend ms", round(elapsed, 1), "text bytes", size, flush=True)

    runner = [] if native else ["qemu-" + cpu]
    outputs = {}
    for label, files in [("mixed", ["fiat", "other"]), ("split", ["part", "other"]),
                         ("unsplit", ["full"])]:
        exe = root / label
        sp.run([*cc, "-fuse-ld=lld", "-I" + str(opts.source), "benchmarks/meaning/sqlite.c",
                *[root / (f + ".o") for f in files], "-o", exe], check=True)
        outputs[label] = sp.check_output([*runner, exe], timeout=90)
    result = outputs["unsplit"]
    if (len(set(outputs.values())) != 1 or not result.endswith(b"\nok\n") or
            not result.startswith(b"4096|8390656|row-00001|row-04096\n")):
        raise ValueError(f"{cpu}: SQL output or integrity mismatch")
    print(cpu, "matched", hashlib.sha256(result).hexdigest(), flush=True)
    if native:
        labels = list(outputs)
        samples = {k: [] for k in labels}
        for i in range(12):
            for k in labels[i % 3:] + labels[:i % 3]:
                start = perf_counter()
                out = sp.check_output([root / k, "12"], timeout=90)
                samples[k].append(1000 * (perf_counter() - start) / 12)
                if out != result * 12:
                    raise ValueError(f"{k}: repeated SQL output mismatch")
        print(cpu, "median ms/database", {k: round(median(v), 3) for k, v in samples.items()})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="SQLite 3.46.1 amalgamation directory")
    parser.add_argument("--cpus", choices=TARGETS, nargs="+", default=TARGETS)
    parser.add_argument("--cross", type=Path)
    parser.add_argument("--report", type=Path, help="write per-target function ownership tables")
    args = parser.parse_args()
    for cpu in args.cpus:
        with tempfile.TemporaryDirectory() as tmp:
            bench(args, cpu, Path(tmp))
