"""Compare whole-module or mixed SQLite emission with Clang."""

import argparse
from collections import Counter
import hashlib
import os
from pathlib import Path
import platform
import re
from statistics import median, quantiles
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


def normalize_abi(root):
    # llvm-extract externalizes internal symbols. Give internal fastcc
    # definitions and their call sites the same C ABI before separating
    # them. The unsplit control keeps the original calling conventions.
    text = sp.check_output(["llvm-dis", root / "full.bc", "-o", "-"], text=True)
    text = re.sub(r"(?m)^(define internal |  .*?call )fastcc ", r"\1", text)
    if "fastcc " in text:
        raise ValueError("unhandled fastcc in SQLite input")
    sp.run(["llvm-as", "-o", root / "base.bc"], input=text, text=True, check=True)
    return text


def partition(root, cpu, report):
    text = normalize_abi(root)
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


def functions(path):
    if path.suffix == ".o":
        # RV64 relocation anchors are local text symbols of type NOTYPE.
        table = sp.check_output(["llvm-readelf", "-Ws", path], text=True)
        return {fields[7] for fields in map(str.split, table.splitlines())
                if len(fields) >= 8 and fields[3] == "FUNC" and fields[6] != "UND"}
    symbols = sp.check_output(["llvm-nm", "--defined-only", path], text=True)
    return {line.split()[2] for line in symbols.splitlines()
            if len(line.split()) == 3 and line.split()[1] in ("t", "T")}


def timed(cmd):
    start = perf_counter()
    sp.run(cmd, check=True)
    return (perf_counter() - start) * 1000


def trace_dispatch(exe, expected):
    """Estimate guest instruction counts from translated blocks, never host cycles."""
    symbols = sp.check_output(["llvm-nm", "-S", exe], text=True)
    start, size = next(line.split()[:2] for line in symbols.splitlines()
                       if line.endswith(" sqlite3VdbeExec"))
    cmd = ["qemu-x86_64", "-d", "in_asm,exec,nochain", "-dfilter",
           f"0x{start}+0x{size}", exe, "1"]
    blocks, visits, starts = {}, Counter(), {}
    insn = re.compile(rb"0x([0-9a-f]+):\s+(?:[0-9a-f]{2} )+\s*([a-z]\w*)")
    with tempfile.TemporaryFile() as out, sp.Popen(cmd, stdout=out, stderr=sp.PIPE) as proc:
        block = None
        for line in proc.stderr:
            if line.startswith(b"Trace "):
                visits[int(line.split(b"/", 2)[1], 16)] += 1
            elif line.startswith(b"IN:"):
                block = None
            elif m := insn.match(line):
                if block is None:
                    block = Counter()
                    pc = int(m[1], 16)
                    blocks[pc] = block
                    starts[pc] = Counter()
                starts[pc][int(m[1], 16) // 64] += 1
                block["instructions"] += 1
                if b"(%rsp" in line and not m[2].startswith((b"lea", b"nop")):
                    block["stack"] += 1
                if m[2].startswith(b"j"):
                    block["jumps"] += 1
        out.seek(0)
        if proc.wait() or out.read() != expected or not visits:
            raise ValueError(f"{exe.name}: incomplete QEMU trace or SQL mismatch")
    totals, lines = Counter(), Counter()
    for pc, count in visits.items():
        for line, n in starts[pc].items():
            lines[line] += count * n
        for key, n in blocks[pc].items():
            totals[key] += count * n
    # Instruction starts measure spatial concentration, not hardware misses.
    remaining = totals["instructions"] * 0.95
    for i, (_, count) in enumerate(lines.most_common(), 1):
        remaining -= count
        if remaining <= 0:
            totals["lines95"] = i
            break
    totals["lines"] = len(lines)
    print(exe.name, "sqlite3VdbeExec", dict(totals), flush=True)


def cache_profile(exe, expected):
    """Simulate one database at three instruction-cache capacities."""
    for kib, ways in ((32, 8), (48, 12), (64, 8)):
        path = exe.with_suffix(".cg")
        cmd = ["valgrind", "--tool=cachegrind", "--cache-sim=yes", "--branch-sim=yes",
               f"--I1={kib * 1024},{ways},64", "--D1=32768,8,64", "--LL=8388608,16,64",
               f"--cachegrind-out-file={path}", exe, "1"]
        if sp.check_output(cmd, timeout=180) != expected:
            raise ValueError(f"{exe.name}: Cachegrind SQL mismatch")
        lines = path.read_text().splitlines()
        events = next(s.split()[1:] for s in lines if s.startswith("events:"))
        summary = next(s.split()[1:] for s in lines if s.startswith("summary:"))
        counts = dict(zip(events, map(int, summary), strict=True))
        print(exe.name, "simulated I1 KiB", kib, "instructions", counts["Ir"],
              "I1 misses", counts["I1mr"], "D1 misses", counts["D1mr"] + counts["D1mw"],
              "branch misses", counts["Bcm"] + counts["Bim"], flush=True)


def train(root, source, cc, runtime):
    """Attach LLVM edge counts before handing identical bitcode to all backends."""
    start = perf_counter()
    src, instrumented = root / "full.bc", root / "instrumented.bc"
    obj, exe = root / "training.o", root / "training"
    raw, profile = root / "training.profraw", root / "training.profdata"
    sp.run(["opt", "-passes=pgo-instr-gen,instrprof", src, "-o", instrumented], check=True)
    sp.run([*cc, "-Xclang", "-disable-llvm-passes", "-c", instrumented, "-o", obj], check=True)
    sp.run([*cc, "-fuse-ld=lld", "-I" + str(source), "benchmarks/meaning/sqlite_train.c",
            obj, "-Wl,-u,__llvm_profile_runtime", runtime, "-o", exe], check=True)
    sp.run([exe], env={**os.environ, "LLVM_PROFILE_FILE": str(raw)}, check=True, timeout=90)
    sp.run(["llvm-profdata", "merge", raw, "-o", profile], check=True)
    weighted = root / "weighted.bc"
    sp.run(["opt", "-passes=pgo-instr-use", "-pgo-test-profile-file=" + str(profile),
            src, "-o", weighted], check=True)
    weighted.replace(src)
    print("offline training ms", round(1000 * (perf_counter() - start), 1), flush=True)


def bench(opts, cpu, root):
    target = cpu + "-linux-gnu"
    native = cpu == platform.machine()
    cc = ["clang", "--target=" + target, "-O2", "-static", "-fno-pic"]
    if not native and opts.cross:
        cc += ["--sysroot=" + str(opts.cross / target), "--gcc-toolchain=" + str(opts.cross)]
    # Use an identical binary64 frontend profile for both backends.
    profile = ["-Xclang", "-mlong-double-64", "-ffp-contract=off"] if opts.standalone else []
    frontend = timed([*cc, *profile, "-DSQLITE_THREADSAFE=0", "-DSQLITE_OMIT_LOAD_EXTENSION",
           "-fno-vectorize", "-fno-slp-vectorize", "-emit-llvm", "-c",
           opts.source / "sqlite3.c", "-o", root / "full.bc"])
    print(cpu, "frontend ms", round(frontend, 1), flush=True)
    if opts.train:
        train(root, opts.source, cc, opts.train)
    if opts.standalone:
        sources = {"fiat": "full", "full": "full"}
        links = {"standalone": ["fiat"], "unsplit": ["full"]}
        if opts.baseline:
            sources["baseline"] = "full"
            links["baseline"] = ["baseline"]
    else:
        start = perf_counter()
        partition(root, cpu, opts.report)
        print(cpu, "partition ms", round(1000 * (perf_counter() - start), 1), flush=True)
        sources = {"fiat": "part", "other": "other", "part": "part", "full": "full"}
        links = {"mixed": ["fiat", "other"], "split": ["part", "other"], "unsplit": ["full"]}
    for label, source in sources.items():
        src = root / (source + ".bc")
        obj = root / (label + ".o")
        if label in ("fiat", "baseline"):
            tool = opts.baseline if label == "baseline" else "build/llvm-object"
            elapsed = timed([tool, "tools/llvm_covers.json", src, obj])
        else:
            elapsed = timed([*cc, "-Xclang", "-disable-llvm-passes", "-c", src, "-o", obj])
        sections = sp.check_output(["llvm-size", "--format=sysv", obj], text=True)
        size = sum(int(line.split()[1]) for line in sections.splitlines() if line.startswith(".text"))
        print(cpu, label, "backend ms", round(elapsed, 1), "text bytes", size, flush=True)

    runner = [] if native else ["qemu-" + cpu]
    outputs = {}
    if opts.standalone:
        expected = functions(root / "full.bc")
        actual = functions(root / "fiat.o")
        if not {"sqlite3_step", "sqlite3VdbeExec"} <= expected or expected != actual:
            raise ValueError(f"{cpu}: SQLite symbol mismatch {expected ^ actual}")
        if opts.baseline and functions(root / "baseline.o") != expected:
            raise ValueError(f"{cpu}: incomplete baseline")
        print(cpu, len(actual), "Fiat definitions, no fallback", flush=True)
    for label, files in links.items():
        exe = root / label
        sp.run([*cc, "-fuse-ld=lld", "-I" + str(opts.source), "benchmarks/meaning/sqlite.c",
                *[root / (f + ".o") for f in files], "-o", exe], check=True)
        outputs[label] = sp.check_output([*runner, exe], timeout=90)
    result = outputs["unsplit"]
    if (len(set(outputs.values())) != 1 or not result.endswith(b"\nok\n") or
            not result.startswith(b"4096|8390656|row-00001|row-04096\n")):
        raise ValueError(f"{cpu}: SQL output or integrity mismatch")
    print(cpu, "matched", hashlib.sha256(result).hexdigest(), flush=True)
    if opts.allocation_study:
        from sqlite_allocation import study

        for label in study(root, cc, opts.source, result):
            outputs[label] = result
    if opts.cachegrind:
        for label in links:
            cache_profile(root / label, result)
    if opts.swaps:
        import sqlite_swap

        normalize_abi(root)
        sqlite_swap.run(root, opts.source, result, opts.swaps)
    if opts.trace_dispatch and cpu == "x86_64":
        for label in links:
            trace_dispatch(root / label, result)
    if native:
        labels = list(outputs)
        samples = {k: [] for k in labels}
        trials, repeats = (22, 24) if opts.standalone else (12, 12)
        if opts.baseline:
            trials = 24
        if opts.allocation_study:
            trials, repeats = 45, 12
        for i in range(trials):
            offset = i % len(labels)
            for k in labels[offset:] + labels[:offset]:
                start = perf_counter()
                out = sp.check_output([root / k, str(repeats)], timeout=90)
                samples[k].append(1000 * (perf_counter() - start) / repeats)
                if out != result * repeats:
                    raise ValueError(f"{k}: repeated SQL output mismatch")
        print(cpu, "median ms/database", {k: round(median(v), 3) for k, v in samples.items()}, flush=True)

        if opts.allocation_study:
            for label in labels:
                for ref in ("standalone", "unsplit"):
                    ratios = [a / b for a, b in zip(samples[label], samples[ref])]
                    print(label, "/", ref, [round(v, 4) for v in quantiles(ratios)])
        if opts.baseline:
            for ref in ("baseline", "unsplit"):
                ratios = [a / b for a, b in zip(samples["standalone"], samples[ref])]
                print(cpu, "standalone /", ref, "quartiles",
                      [round(v, 4) for v in quantiles(ratios)], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="SQLite 3.46.1 amalgamation directory")
    parser.add_argument("--cpus", choices=TARGETS, nargs="+", default=TARGETS)
    parser.add_argument("--cross", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--standalone", action="store_true", help="compile the entire binary64 module")
    mode.add_argument("--report", type=Path, help="write per-target function ownership tables")
    parser.add_argument("--baseline", type=Path, help="also compare an older standalone llvm-object")
    parser.add_argument("--trace-dispatch", action="store_true",
                        help="count x86-64 SQLite interpreter instructions under QEMU")
    parser.add_argument("--train", type=Path, metavar="PROFILE_RUNTIME",
                        help="use LLVM edge counts from separate SQL and the given compiler-rt archive")
    parser.add_argument("--cachegrind", action="store_true",
                        help="simulate instruction caches for native x86-64 executables")
    parser.add_argument("--swaps", type=Path, metavar="CSV",
                        help="measure native x86-64 function substitutions and save raw trials")
    parser.add_argument("--allocation-study", action="store_true",
                        help="profile Fiat and experimental PBQP controls on trained SQLite")
    args = parser.parse_args()
    if args.allocation_study and not args.train:
        parser.error("--allocation-study requires --train")
    if (args.swaps or args.cachegrind or args.train) and (
            not args.standalone or list(args.cpus) != ["x86_64"] or platform.machine() != "x86_64"):
        parser.error("profiling requires --standalone --cpus x86_64 on x86-64")
    if args.baseline and not args.standalone:
        parser.error("--baseline requires --standalone")
    for cpu in args.cpus:
        with tempfile.TemporaryDirectory() as tmp:
            bench(args, cpu, Path(tmp))
