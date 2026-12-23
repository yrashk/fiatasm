"""Offline x86-64 SQLite dispatch comparison. Run from the repository root."""

import argparse
from array import array
from collections import Counter
from pathlib import Path
import re
import shutil
import subprocess as sp

from cfg_runtime import measure
from sqlite import normalize_abi

JOINT = ("forms", "ties", "both", "learned", "chains", "loops", "paths",
         "local-paths", "priced", "budget", "hot", "hot-spills")
FIAT = ("default", *JOINT, "cfg-regions", "carry", "block-values", "timed-values")
MODES = (*FIAT, "clang")
CC = ["clang", "-O2", "-static", "-fno-pic"]
SYMBOL = "sqlite3VdbeExec"


def build(root, bitcode, source):
    root.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(bitcode, root/"full.bc")
    normalize_abi(root)
    for part, flags in (("body", []), ("rest", ["--delete"])):
        sp.check_call(["llvm-extract", root/"base.bc", "--func=" + SYMBOL, *flags,
                       "-o", root/f"{part}.bc"])
    sp.check_call([*CC, "-I", source, "-c", "benchmarks/meaning/sqlite.c",
                   "-o", root/"driver.o"])
    for mode in ("rest", *MODES):
        obj = root/f"{mode}.o"
        bc = root/"rest.bc" if mode == "rest" else root/"body.bc"
        if mode == "clang":
            command = [*CC, "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", obj]
        else:
            flags = [] if mode in ("rest", "default") else [
                "--joint=" + mode if mode in JOINT else "--" + mode]
            command = ["build/llvm-object", *flags, "tools/llvm_covers.json", bc, obj]
        sp.check_call(command)
        if mode != "rest":
            sp.check_call([*CC, "-fuse-ld=lld", root/"driver.o", root/"rest.o",
                           obj, "-o", root/mode])
    sp.check_call(["c++", "-O3", "-std=c++17", "benchmarks/meaning/sqlite_dispatch.cpp",
                   "-o", root/"dispatch"])


def addresses(exe):
    symbols = sp.check_output(["nm", "-S", exe], text=True)
    [(start, size)] = re.findall(rf"^(\w+) (\w+) [tT] {SYMBOL}$", symbols, re.M)
    lines = sp.check_output(["objdump", "-dw", "--disassemble=" + SYMBOL, exe],
                            text=True).splitlines()
    # The 185-entry switch has a bounds check against 185 or 184.
    tables = []
    for i, line in enumerate(lines):
        match = re.match(r"\s*(\w+):.*\bjmp\s+\*(.*)", line)
        if not match or not any(re.search(r"\bcmp\s+\$0xb[89],", s) for s in lines[max(0,i-6):i]):
            continue
        absolute = re.fullmatch(r"0x(\w+)\(,%\w+,8\)", match[2])
        relative = re.search(r"lea\s+.*\(%rip\).*#\s+(\w+)", lines[i-3])
        if absolute:
            tables.append((match[1], absolute[1], "8"))
        elif relative and "movslq" in lines[i-2] and ",4)" in lines[i-2]:
            tables.append((match[1], relative[1], "4"))
    if len(tables) != 1:
        raise ValueError(f"{exe}: expected one main dispatch, found {tables}")
    return start, size, *tables[0]


def trace(root):
    expected = sp.check_output([root/"clang", "1"])
    for name in MODES:
        exe = root/name
        args = [root/"dispatch", *addresses(exe), root/f"{name}.events"]
        with (root/f"{name}.sql").open("wb") as sql, sp.Popen(
                ["valgrind", "--tool=lackey", "--trace-mem=yes", "--log-fd=2", exe, "1"],
                stdout=sql, stderr=sp.PIPE) as proc:
            result = sp.run(args, stdin=proc.stderr, capture_output=True, check=True)
            proc.stderr.close()
            if proc.wait():
                raise ValueError(f"{name}: Lackey failed")
        if (root/f"{name}.sql").read_bytes() != expected:
            raise ValueError(f"{name}: SQL mismatch")
        (root/f"{name}.txt").write_bytes(result.stdout)
        (root/f"{name}.total").write_bytes(result.stderr)


def read(root, name):
    ops, costs = bytearray(), array("Q")
    counts, work = Counter(), Counter()
    with (root/f"{name}.events").open() as f:
        for line in f:
            op, length = map(int, line.split())
            ops.append(op)
            costs.append(length)
            counts[op] += 1
            work[op] += length
    rows = (root/f"{name}.txt").read_text().splitlines()
    if not ops or len(rows) != len(counts):
        raise ValueError(f"{name}: incomplete trace")
    for row in rows:
        visits, op, length, _ = map(int, row.split())
        if visits != counts.pop(op) or length != work.pop(op):
            raise ValueError(f"{name}: dispatch totals disagree")
    total = (root/f"{name}.total").read_text()
    hidden = int(re.search(r"Interpreter instructions (\d+)", total)[1]) - sum(costs)
    if hidden < 0:
        raise ValueError(f"{name}: inconsistent interpreter total")
    return ops, costs, hidden


def inspect(root, name, opcode, expected):
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64
    from sqlite_allocation import classify, text_segment

    counts = {}
    with (root/f"{name}.events.pcs").open() as f:
        for row in f:
            op, pc, hits = map(int, row.split())
            if op == opcode:
                counts[pc] = hits
    if not counts or sum(counts.values()) != expected:
        raise ValueError(f"{name}: missing or inconsistent PC counts for {opcode}")
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    print(name, opcode, dict(classify(md, list(text_segment(root/name)), counts, None)))


def report(root, opcode=None):
    reference = None
    by_op, pairs, totals = {}, {}, {}
    for name in MODES:
        ops, costs, setup = read(root, name)
        if reference is None:
            reference, floor, entry = ops, costs[:], setup
        if ops != reference:
            raise ValueError(f"{name}: opcode sequence differs")
        work, contexts = Counter(), Counter()
        previous = None
        for i, (op, cost) in enumerate(zip(ops, costs)):
            work[op] += cost
            contexts[previous, op] += cost
            previous = op
            if name in FIAT and cost < floor[i]:
                floor[i] = cost
        totals[name] = sum(costs) + setup
        by_op[name], pairs[name] = work, contexts
        print(name, totals[name], "outside dispatch", setup)
    winner = min(FIAT, key=totals.get)
    print("best whole", winner, totals[winner])
    print("visits", len(reference), "opcodes", len(work), "contexts", len(contexts))
    for label, table in (("opcode", by_op), ("previous", pairs)):
        print(label, entry + sum(min(table[m][k] for m in FIAT) for k in table["default"]))
    print("visit", entry + sum(floor))
    print("opcode visits default best mode clang gap")
    for k, visits in Counter(reference).most_common():
        mode = min(FIAT, key=lambda m: by_op[m][k])
        best = by_op[mode][k]
        print(k, visits, by_op["default"][k], best, mode, by_op["clang"][k],
              best - by_op["clang"][k])
    if opcode is not None:
        for name in dict.fromkeys(("default", min(FIAT, key=lambda m: by_op[m][opcode]), "clang")):
            inspect(root, name, opcode, by_op[name][opcode])
    return winner


def cross(root, cycles):
    """Change the rest of SQLite independently from the interpreter."""
    from itertools import permutations
    from statistics import median
    from time import perf_counter_ns

    sp.check_call([*CC, "-Xclang", "-disable-llvm-passes", "-c",
                   root/"rest.bc", "-o", root/"other.o"])
    for body in ("default", "clang"):
        sp.check_call([*CC, "-fuse-ld=lld", root/"driver.o", root/"other.o",
                       root/f"{body}.o", "-o", root/("other-" + body)])
    samples = {m: [] for m in ("default", "clang", "other-default", "other-clang")}
    expected = sp.check_output([root/"other-clang", "10"])
    for i, order in enumerate([tuple(samples), *list(permutations(samples)) * cycles]):
        for name in order:
            start = perf_counter_ns()
            output = sp.check_output([root/name, "10"])
            elapsed = (perf_counter_ns() - start) / 1e6
            if output != expected:
                raise ValueError(f"{name}: SQL mismatch")
            if i:
                samples[name].append(elapsed)
    print("cross ms", {k: round(median(v), 3) for k, v in samples.items()})
    for a, b in (("default", "clang"), ("other-default", "other-clang"),
                 ("default", "other-default"), ("clang", "other-clang"),
                 ("default", "other-clang")):
        ratios = sorted(x/y for x, y in zip(samples[a], samples[b]))
        q = len(ratios) // 4
        print(a, "/", b, "paired median and quartiles",
              round(median(ratios), 4), round(ratios[q], 4), round(ratios[-q-1], 4))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--build", type=Path, help="optimized SQLite bitcode")
    parser.add_argument("--source", type=Path, help="directory with sqlite3.h")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument("--inspect", type=int, help="classify executed PCs for one opcode")
    parser.add_argument("--cycles", type=int, default=0)
    parser.add_argument("--cross", type=int, default=0, help="cycles of all 24 interpreter/rest orders")
    args = parser.parse_args()
    if args.build and not args.trace:
        parser.error("--build requires --trace to refresh measurements")
    if args.build:
        if not args.source:
            parser.error("--build needs --source")
        build(args.root, args.build, args.source)
    if args.trace:
        trace(args.root)
    best = report(args.root, args.inspect)
    if args.cycles:
        labels = {"0": "default", "1": best, "clang": "clang"}
        measure("sqlite", lambda k: sp.check_output([args.root/labels[k], "10"]), args.cycles)
    if args.cross:
        cross(args.root, args.cross)
