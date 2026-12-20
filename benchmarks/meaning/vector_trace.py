"""Count dispatched instructions in linked codec functions for one Zstd round trip."""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re
from placement import run, symbols

DRIVER = """
#define main combined
#include "codec.c"
#undef main
int main(void) {
  uint32_t seed = 42;
  for (int j = 0; j < N; ++j) {
    seed = 1664525u * seed + 1013904223u;
    input[j] = j % 53 == 0 ? seed >> 24 : j % 127;
  }
  roundtrip(2, N, 1);
  return 0;
}
"""


def dispatch(trace):
    # Fixed static ELF, no self-modifying code. Match disassembly by address,
    # excluding QEMU continuation lines for instructions longer than 8 bytes.
    blocks, times = {}, Counter()
    with trace.open() as lines:
        for line in lines:
            if line.startswith("IN:"):
                pcs = []
            elif line.startswith("0x"):
                if re.fullmatch(r"0x[0-9a-f]+:(?:\s+[0-9a-f]{2})+\s*", line):
                    continue
                pcs.append(int(line.split(":")[0], 16))
                blocks[pcs[0]] = pcs
            elif line.startswith("Trace "):
                times[int(line.split("/")[1], 16)] += 1
    if not times or times.keys() - blocks.keys():
        raise ValueError("missing translated blocks")
    counts = Counter()
    for addr, n in times.items():
        for pc in blocks[addr]:
            counts[pc] += n
    return counts


def report(binary, obj, trace, bitstream=False):
    counts = dispatch(trace)
    funcs, vec, ins = Counter(), Counter(), defaultdict(Counter)
    owned = symbols(obj)
    name = None
    for line in run("objdump", "-d", "--no-show-raw-insn", binary).decode().splitlines():
        if line.endswith(">:"):
            name = line.split("<")[1].split(">")[0]
        elif name in owned and (m := re.match(r"\s*([0-9a-f]+):\s+(\S+)", line)):
            n = counts[int(m[1], 16)]
            if n:
                funcs[name] += n
                if bitstream:
                    op = m[2]
                    if op in ("shrx", "shlx", "sarx", "bzhi", "bextr"):
                        ins[name][op] += n
                    if op in ("shr", "shl", "sar") and "%cl," in line:
                        ins[name]["shift-cl"] += n
                    if "(%rsp" in line:
                        ins[name]["stack"] += n
                    if op.startswith("mov") and "%rcx" in line:
                        ins[name]["move-rcx"] += n
                elif re.search(r"%[xyz]mm\d+", line):
                    vec[name] += n
                    ins[name][m[2]] += n
    if bitstream:
        print(obj.name, sum(funcs.values()), "instructions", dict(sum(ins.values(), Counter())))
    else:
        print(obj.name, sum(funcs.values()), "instructions,", sum(vec.values()), "vector register references")
    for k, n in funcs.most_common():
        if vec[k] or n >= 100000:
            if bitstream:
                print(k, n, dict(ins[k]))
            else:
                print(k, n, vec[k], dict(ins[k]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("include", type=Path, nargs=3)
    parser.add_argument("--bitstream", action="store_true", help="report variable shifts, RCX moves and stack references")
    args = parser.parse_args()
    driver = args.root/"one.c"
    driver.write_text(DRIVER)
    for name in ["ref", *(f"run-natural-{i}" for i in range(4))]:
        exe, obj = args.root/(name+"-trace"), args.root/(name+".o")
        run("clang", "-O2", "-static", "-fuse-ld=lld", "-Ibenchmarks/meaning",
            "-DPAIR_CODECS", "-DSLIDE_WINDOW", *["-I"+str(p) for p in args.include],
            driver, obj, "-o", exe)
        log = args.root/"blocks.trace"
        data = run("qemu-x86_64", "-d", "exec,nochain,in_asm", "-D", log, exe)
        if name == "ref":
            expected = data
        elif data != expected:
            raise ValueError(f"stream mismatch for {name}")
        report(exe, obj, log, args.bitstream)
