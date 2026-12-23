"""Compare dynamic x64 instruction counts on byte-identical codec streams.

Example (from the repository root, with QEMU user mode and Capstone)::

    python3 benchmarks/meaning/codec_work.py clang.o fiat.o \
        --include lz4/lib zlib zstd/lib --input sample --input other
"""

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from pathlib import Path
import subprocess as sp
from tempfile import TemporaryDirectory

from capstone import CS_ARCH_X86, CS_MODE_64, CS_OP_MEM, CS_OP_REG, Cs
from capstone.x86_const import X86_REG_RSP

from placement import symbols
from sqlite_allocation import text_segment
from vector_trace import DRIVER, dispatch


def observe(exe, data):
    # Drain the trace while the child runs. A large frame may fill a stdout
    # pipe, so record the compressed stream in a separate file.
    output = exe.with_suffix(".out")
    with data.open("rb") as src, output.open("wb") as dst:
        with sp.Popen(["qemu-x86_64", "-d", "exec,nochain,in_asm", exe],
                      stdin=src, stdout=dst, stderr=sp.PIPE, text=True) as job:
            class Trace:
                def open(self):
                    return job.stderr

            counts = dispatch(Trace())
            if job.wait():
                raise ValueError(f"{exe} failed on {data}")
    return counts, output.read_bytes()


def classify(exe, obj, counts):
    linked = symbols(exe, symbols(obj))
    rows = sorted((a, a + size, name) for name, (a, size) in linked.items())
    starts = [r[0] for r in rows]
    segments = list(text_segment(exe))
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    results = defaultdict(Counter)
    for pc, n in counts.items():
        k = bisect_right(starts, pc) - 1
        if k < 0 or pc >= rows[k][1]:
            continue
        code = next(buf[pc-a:pc-a+15] for a, buf in segments if a <= pc < a + len(buf))
        insn = next(md.disasm(code, pc, 1), None)
        if insn is None:
            raise ValueError(f"undecodable PC {pc:#x}")
        c = results[rows[k][2]]
        c["insns"] += n
        c["bytes"] += n * insn.size
        if any(o.type == CS_OP_MEM and o.mem.base == X86_REG_RSP for o in insn.operands):
            c["rsp"] += n
        if insn.mnemonic == "mov" and all(o.type == CS_OP_REG for o in insn.operands):
            c["copies"] += n
        if insn.mnemonic == "lea":
            c["lea"] += n
        if insn.mnemonic.startswith("j"):
            c["jumps"] += n
    if not results:
        raise ValueError("no executed symbols")
    return results


def profile(root, op, args):
    src = root / "case.c"
    src.write_text(DRIVER.replace("roundtrip(2,", f"roundtrip({op},"))
    results, expected = [], []
    for j, obj in enumerate((args.reference, args.candidate)):
        exe = root / f"run{j}"
        sp.run(["clang", "-O2", "-static", "-fuse-ld=lld", "-Ibenchmarks/meaning",
                "-DPAIR_CODECS", "-DSLIDE_WINDOW", "-DCODEC_STDIN", *["-I" + d for d in args.include],
                src, obj, "-o", exe], check=True)
        counts = Counter()
        for i, path in enumerate(args.input):
            pcs, stream = observe(exe, path)
            if not j:
                expected.append(stream)
            elif stream != expected[i]:
                raise ValueError(f"{obj} changed the stream on {path}")
            counts.update(pcs)
        results.append(classify(exe, obj, counts))
    return results


def report(ref, test, limit):
    def row(name, a, b):
        print(name, a["insns"], b["insns"],
              *(b[k] - a[k] for k in ("insns", "rsp", "copies", "lea", "jumps", "bytes")),
              flush=True)

    def total(items):
        c = Counter()
        for counts in items.values():
            c.update(counts)
        return c

    print("name reference candidate delta rsp copies lea jumps bytes")
    row("all", total(ref), total(test))
    names = sorted(ref.keys() | test.keys())
    names.sort(key=lambda name: ref[name]["insns"] - test[name]["insns"])
    for name in names[:limit]:
        row(name, ref[name], test[name])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("reference", type=Path)
    p.add_argument("candidate", type=Path)
    p.add_argument("--include", nargs=3, required=True, metavar=("LZ4", "ZLIB", "ZSTD"))
    p.add_argument("--input", type=Path, action="append", required=True)
    p.add_argument("--top", type=int, default=6)
    p.add_argument("--codec", choices=("lz4", "zlib", "zstd"))
    args = p.parse_args()
    with TemporaryDirectory() as root:
        for op, name in enumerate(("lz4", "zlib", "zstd")):
            if not args.codec or name == args.codec:
                print(name, flush=True)
                report(*profile(Path(root), op, args), args.top)
