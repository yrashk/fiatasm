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
#ifdef CODEC_STDIN
  if (fread(input, 1, N, stdin) != N || getchar() != EOF || ferror(stdin))
    return 2;
#else
  uint32_t seed = 42;
  for (int j = 0; j < N; ++j) {
    seed = 1664525u * seed + 1013904223u;
    input[j] = j % 53 == 0 ? seed >> 24 : j % 127;
  }
#endif
  roundtrip(2, N, 1);
  return 0;
}
"""


def block_pcs(lines):
    # QEMU can split an x86 instruction at a disassembly chunk boundary,
    # then decode subsequent bytes at the wrong offsets. A .byte marks
    # that failure. Decode the complete translation block in that case.
    if any(".byte" in line for line in lines):
        from capstone import Cs, CS_ARCH_X86, CS_MODE_64
        raw = bytearray()
        start = int(lines[0].split(":")[0], 16)
        for line in lines:
            addr, data = line.split(":", 1)
            if int(addr, 16) != start + len(raw):
                raise ValueError("noncontiguous translation block")
            raw.extend(bytes.fromhex(data.strip().split("  ", 1)[0]))
        md = Cs(CS_ARCH_X86, CS_MODE_64)
        decoded = list(md.disasm_lite(bytes(raw), start))
        if not decoded or decoded[-1][0] + decoded[-1][1] != start + len(raw):
            raise ValueError(f"incomplete block at {start:x}")
        return [i[0] for i in decoded]
    return [int(line.split(":")[0], 16) for line in lines
            if not re.fullmatch(r"0x[0-9a-f]+:(?:\s+[0-9a-f]{2})+\s*", line)]


def translations(trace):
    # Fixed static ELF, no self-modifying code. Match disassembly by address,
    # excluding QEMU continuation lines for instructions longer than 8 bytes.
    blocks, times = {}, Counter()
    raw = []
    with trace.open() as lines:
        for line in lines:
            if line.startswith("0x"):
                raw.append(line)
                continue
            if raw:
                pcs = block_pcs(raw)
                blocks[pcs[0]] = pcs
                raw = []
            if line.startswith("Trace "):
                times[int(line.split("/")[1], 16)] += 1
    if not times or times.keys() - blocks.keys():
        raise ValueError("missing translated blocks")
    for addr, n in times.items():
        yield blocks[addr], n


def dispatch(trace):
    counts = Counter()
    for block, n in translations(trace):
        for pc in block:
            counts[pc] += n
    return counts


def report(binary, obj, trace, bitstream=False, hot_pc=None):
    counts = dispatch(trace)
    funcs, vec, ins = Counter(), Counter(), defaultdict(Counter)
    hot = defaultdict(list)
    owned = symbols(obj)
    name = None
    for line in run("objdump", "-d", "--no-show-raw-insn", binary).decode().splitlines():
        if line.endswith(">:"):
            name = line.split("<")[1].split(">")[0]
        elif name in owned and (m := re.match(r"\s*([0-9a-f]+):\s+(\S+)", line)):
            pc = int(m[1], 16)
            n = counts[pc]
            if n:
                funcs[name] += n
                if hot_pc is not None:
                    if n >= hot_pc:
                        hot[name].append(pc)
                    if m[2] in ("jmp", "jmpq"):
                        ins[name]["jumps"] += n
                        target = re.match(r"\s+(?:0x)?([0-9a-f]+)\b", line[m.end():])
                        if target and abs(int(target[1], 16) - pc) > 2048:
                            ins[name]["distant"] += n
                elif bitstream:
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
    if hot_pc is not None:
        print(obj.name, sum(funcs.values()), "instructions, hot threshold", hot_pc)
        print("function total hot-pcs span lines pages jumps distant")
        for name, n in funcs.most_common():
            pcs = hot.get(name)
            if pcs:
                # Count instruction starts, not all lines fetched by the CPU.
                print(name, n, len(pcs), max(pcs) - min(pcs), len({p >> 6 for p in pcs}),
                      len({p >> 12 for p in pcs}), ins[name]["jumps"], ins[name]["distant"])
        return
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
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--hot-pc", type=int, help="show layout for PCs executed at least this many times")
    mode.add_argument("--bitstream", action="store_true", help="report variable shifts, RCX moves and stack references")
    parser.add_argument("--input", type=Path, help="256 KiB file for the round trip")
    parser.add_argument("--variants", type=int, default=4, help="number of Fiat builds")
    args = parser.parse_args()
    if args.hot_pc is not None and args.hot_pc <= 0:
        parser.error("--hot-pc requires a positive execution count")
    payload = args.input.read_bytes() if args.input else None
    driver = args.root/"one.c"
    driver.write_text(DRIVER)
    for name in ["ref", *(f"run-natural-{i}" for i in range(args.variants))]:
        exe, obj = args.root/(name+"-trace"), args.root/(name+".o")
        run("clang", "-O2", "-static", "-fuse-ld=lld", "-Ibenchmarks/meaning",
            "-DPAIR_CODECS", "-DSLIDE_WINDOW", *["-I"+str(p) for p in args.include],
            *(["-DCODEC_STDIN"] if args.input else []), driver, obj, "-o", exe)
        log = args.root/"blocks.trace"
        data = run("qemu-x86_64", "-d", "exec,nochain,in_asm", "-D", log, exe, input=payload)
        if name == "ref":
            expected = data
        elif data != expected:
            raise ValueError(f"stream mismatch for {name}")
        report(exe, obj, log, args.bitstream, args.hot_pc)
