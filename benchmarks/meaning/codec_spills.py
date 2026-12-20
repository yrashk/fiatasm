"""Measure executed x86-64 spill-slot accesses on the vector_trace workload."""

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path
import subprocess

from capstone import Cs, CS_ARCH_X86, CS_MODE_64, CS_OP_MEM, CS_AC_READ, CS_AC_WRITE
from capstone.x86_const import X86_REG_RSP

from placement import run, symbols
from sqlite_allocation import text_segment
from vector_trace import DRIVER, dispatch


def frames_for(root, obj, bc, flags):
    # Labels are valid only if the diagnostic compiler reproduces the object.
    copy = root / "measured.o"
    log = subprocess.run(["build/llvm-allocation", *flags, "tools/llvm_covers.json",
                          bc, copy], stderr=subprocess.PIPE, text=True, check=True)
    if copy.read_bytes() != obj.read_bytes():
        raise ValueError("frame log and measured object differ")
    frames = {}
    for line in log.stderr.splitlines():
        if line.startswith("frame "):
            _, name, low, high = line.split()
            frames[name] = int(low), int(high)
    return frames


def measure(binary, obj, trace, frames):
    linked = symbols(binary, symbols(obj))
    table = sorted((addr, addr + size, name) for name, (addr, size) in linked.items())
    starts = [lo for lo, _, _ in table]
    segments = list(text_segment(binary))
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    groups = defaultdict(Counter)
    for pc, n in dispatch(trace).items():
        idx = bisect_right(starts, pc) - 1
        if idx < 0 or pc >= table[idx][1]:
            continue
        name = table[idx][2]
        low, high = frames[name]
        buf, off = next((data, pc - base) for base, data in segments
                        if base <= pc < base + len(data))
        ins = next(md.disasm(buf[off:off+15], pc, 1))
        c = groups[name]
        c["total"] += n
        for op in ins.operands:
            if op.type != CS_OP_MEM or op.mem.base != X86_REG_RSP:
                continue
            if ins.mnemonic == "lea" or ins.mnemonic == "nop":
                c["address"] += n
            elif op.mem.index:
                c["indexed"] += n
            elif low <= op.mem.disp and op.mem.disp + op.size <= high:
                if not op.access:
                    raise ValueError(f"no memory access information at {pc:x}")
                # Count a read-modify-write once in each direction.
                if op.access & CS_AC_READ:
                    c["read"] += n
                    if ins.mnemonic != "mov":
                        c["nonmov-read"] += n
                if op.access & CS_AC_WRITE:
                    c["write"] += n
            else:
                c["other"] += n
    if not groups:
        raise ValueError("no codec instructions")
    columns = ["total", "read", "write", "nonmov-read", "other", "address", "indexed"]
    print("function", *columns)
    for name, row in sorted(groups.items(), key=lambda item: -item[1]["total"]):
        if row["total"] >= 100000:
            print(name, *[row[k] for k in columns])
    print("all", *[sum(row[k] for row in groups.values()) for k in columns])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", type=Path, help="256 KiB file for the round trip")
    parser.add_argument("root", type=Path)
    parser.add_argument("bc", type=Path)
    parser.add_argument("include", type=Path, nargs=3)
    parser.add_argument("flags", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    args.root.mkdir(parents=True, exist_ok=True)
    driver, obj, binary, trace = [args.root / f for f in
                                  ("one.c", "one.o", "one", "one.trace")]
    driver.write_text(DRIVER)
    run("build/llvm-object", *args.flags, "tools/llvm_covers.json", args.bc, obj)
    frames = frames_for(args.root, obj, args.bc, args.flags)
    run("clang", "-O2", "-static", "-fuse-ld=lld", "-Ibenchmarks/meaning",
        "-DPAIR_CODECS", "-DSLIDE_WINDOW", *["-I"+str(p) for p in args.include],
        *(["-DCODEC_STDIN"] if args.input else []), driver, obj, "-o", binary)
    run("qemu-x86_64", "-d", "exec,nochain,in_asm", "-D", trace, binary,
        input=args.input.read_bytes() if args.input else None)
    measure(binary, obj, trace, frames)
