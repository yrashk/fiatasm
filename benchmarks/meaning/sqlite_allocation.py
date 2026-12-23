"""Classify executed x86-64 instructions at Callgrind PCs, including inline tables."""

import argparse
from bisect import bisect_right
import subprocess as sp
from collections import Counter, defaultdict
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64, CS_OP_REG, CS_OP_MEM
from capstone.x86_const import X86_REG_RSP


def profile(path, required="sqlite3VdbeExec"):
    counts = defaultdict(Counter)
    skip = False
    with path.open() as stream:
        for line in stream:
            if line.startswith("fn="):
                name = line.strip()[3:].split("'")[0]
            elif line.startswith("calls="):
                skip = True  # Inclusive cost line for the callee.
            elif line.startswith("0x"):
                fields = line.split()
                if not skip and len(fields) > 2 and int(fields[2]):
                    counts[name][int(fields[0], 16)] += int(fields[2])
                skip = False
    if not counts.get(required):
        raise ValueError("need uncompressed Callgrind instruction positions and names")
    return counts


def text_segment(path):
    buf = path.read_bytes()
    if buf[:6] != b"\x7fELF\x02\x01" or struct.unpack_from("<H", buf, 18)[0] != 62:
        raise ValueError("expected x86-64 ELF")
    ph = struct.unpack_from("<Q", buf, 32)[0]
    stride, count = struct.unpack_from("<HH", buf, 54)
    for i in range(count):
        kind, flags, offset, addr, _, size = struct.unpack_from("<IIQQQQ", buf, ph + i * stride)
        if kind == 1 and flags & 1:
            yield addr, buf[offset:offset + size]


def classify(md, segments, counts, frame):
    result = Counter()
    for pc, n in counts.items():
        buf, offset = next((buf, pc - base) for base, buf in segments
                           if base <= pc < base + len(buf))
        ins = next(md.disasm(buf[offset:offset + 15], pc, 1))
        result["instructions"] += n
        ops = ins.operands
        if ins.mnemonic == "lea":
            result["addresses"] += n
        elif ins.mnemonic == "mov" and all(o.type == CS_OP_REG for o in ops):
            result["copies64" if ops[0].size == 8 else "copiesNarrow"] += n
        else:
            for op in ops:
                if op.type != CS_OP_MEM or op.mem.base != X86_REG_RSP or op.mem.index:
                    continue
                result["stack"] += n
                if frame and frame[0] <= op.mem.disp and op.mem.disp + op.size <= frame[1]:
                    if ins.mnemonic == "mov" and op.size == 8:
                        result["spillStores" if ops[0].type == CS_OP_MEM else "spillLoads"] += n
                    else:
                        result["otherSpill"] += n
    return result


def report(exe, trace, log, names):
    frames = {}
    sites = defaultdict(dict)
    if log:
        for line in log.read_text().splitlines():
            if line.startswith("frame "):
                _, name, begin, end = line.split()
                frames[name] = int(begin), int(end)
            elif line.startswith("site "):
                _, name, offset, label = line.split()
                # A folded operation can share an offset with its consumer.
                sites[name][int(offset)] = label
    if sites:
        symbols = sp.check_output(["llvm-nm", "--defined-only", exe], text=True)
        starts = {name: int(addr, 16) for addr, kind, name in
                  (line.split() for line in symbols.splitlines() if len(line.split()) == 3)
                  if kind in ("T", "t")}
    by_op = defaultdict(Counter)
    counts = profile(trace)
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    segments = list(text_segment(exe))
    columns = ["instructions", "stack", "copies64", "copiesNarrow", "addresses"]
    if log:
        columns += ["spillLoads", "spillStores", "otherSpill", "idealized"]
    print("symbol", *columns, sep=",")
    total = Counter()
    for name in names:
        if name not in counts or (log and name not in frames):
            raise ValueError(f"missing function {name}")
        if sites:
            # Markers are relative to the function after branch shortening.
            offsets = sorted(sites[name])
            if not offsets or offsets[0] != 0:
                raise ValueError(f"missing entry marker for {name}")
            groups = defaultdict(dict)
            for pc, count in counts[name].items():
                pos = bisect_right(offsets, pc - starts[name]) - 1
                if pos < 0:
                    raise ValueError(f"PC before {name}")
                groups[sites[name][offsets[pos]]][pc] = count
            c = Counter()
            for op, group in groups.items():
                part = classify(md, segments, group, frames[name])
                by_op[op].update(part)
                c.update(part)
        else:
            c = classify(md, segments, counts[name], frames.get(name))
        if log:
            c["idealized"] = c["instructions"] - c["spillLoads"] - c["spillStores"]
        print(name, *(c[k] for k in columns), sep=",")
        total.update(c)
    print("selected", *(total[k] for k in columns), sep=",")
    if sites:
        print("lowering,instructions,copies64,addresses")
        for op, c in sorted(by_op.items()):
            print(op, c["instructions"], c["copies64"], c["addresses"], sep=",")


def study(root, cc, source, expected):
    """Run optional allocator controls on identical optimized bitcode."""
    import os
    from time import perf_counter

    def trace(label):
        log = root / (label + ".call")
        out = sp.check_output(["valgrind", "--tool=callgrind", "--dump-instr=yes",
                               "--compress-pos=no", "--compress-strings=no",
                               "--collect-jumps=yes", "--cache-sim=yes", "--branch-sim=yes",
                               "--I1=32768,8,64", "--D1=32768,8,64", "--LL=8388608,16,64",
                               "--callgrind-out-file=" + str(log), root / label, "1"])
        if out != expected:
            raise ValueError(f"{label}: SQL mismatch under Callgrind")
        return log

    fiat = trace("standalone")
    clang = trace("unsplit")
    baseline, reference = profile(fiat), profile(clang)
    matched = baseline.keys() & reference.keys()
    names = sorted(matched, key=lambda n: (-sum(baseline[n].values()), n))[:10]
    from sqlite_chains import report as chains

    for label, counts in (("standalone", baseline), ("unsplit", reference)):
        chains(root / label, counts, list(text_segment(root / label)), names, limit=20)
    targets = ",".join(names)
    # Build the unmodified control first. Its object must match production
    # byte for byte before its private spill offsets can label the trace.
    controls = {
        "control": {"FIAT_BENCH_SITES": targets},
        "pbqp": {"FIAT_PBQP": targets},
        "affinity": {"FIAT_PBQP": targets, "FIAT_PBQP_PHI": "1"},
        "frequency": {"FIAT_BENCH_FREQUENCY": "1"},
    }
    env = {k: v for k, v in os.environ.items() if not k.startswith(("FIAT_PBQP", "FIAT_BENCH_"))}
    print("unsplit")
    report(root / "unsplit", clang, None, names)
    for label, options in controls.items():
        obj = root / (label + ".o")
        frames = root / (label + ".log")
        with frames.open("wb") as log:
            start = perf_counter()
            sp.run(["build/llvm-allocation", "tools/llvm_covers.json", root / "full.bc", obj],
                   env=env | options, stderr=log, check=True)
            elapsed = 1000 * (perf_counter() - start)
        if label == "control":
            if obj.read_bytes() != (root / "fiat.o").read_bytes():
                raise ValueError("instrumentation changed the production object")
            exe, counts = root / "standalone", fiat
        else:
            if "FIAT_PBQP" in options:
                allocated = {line.split()[1] for line in frames.read_text().splitlines()
                             if line.startswith("pbqp ")}
                if allocated != set(names):
                    raise ValueError(f"PBQP coverage mismatch: {allocated ^ set(names)}")
            exe = root / label
            sp.run([*cc, "-fuse-ld=lld", "-I" + str(source), "benchmarks/meaning/sqlite.c",
                    obj, "-o", exe], check=True)
            if sp.check_output([exe]) != expected:
                raise ValueError(f"{label}: SQL mismatch")
            counts = trace(label)
        print(label, "backend ms", round(elapsed, 1))
        report(exe, counts, frames, names)
    return list(controls)[1:]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("trace", type=Path)
    parser.add_argument("names", help="comma-separated function list")
    parser.add_argument("--frames", type=Path)
    args = parser.parse_args()
    report(args.exe, args.trace, args.frames, args.names.split(","))
