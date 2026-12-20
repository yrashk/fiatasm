"""Count taken direct jumps in a static x86-64 vector_trace run.

The instruction after a conditional branch can have other predecessors.
Match each translated block to the next dispatched PC to disambiguate.
"""
import argparse
from collections import Counter, defaultdict
from pathlib import Path
import re

from placement import run, symbols
from vector_trace import translations


def edges(trace):
    ends = {pcs[0]: pcs[-1] for pcs, _ in translations(trace)}
    counts = Counter()
    last = None
    with trace.open() as lines:
        for line in lines:
            if line.startswith("Trace "):
                pc = int(line.split("/")[1], 16)
                if last is not None:
                    counts[last, pc] += 1
                last = ends[pc]
    return counts


def report(binary, obj, trace):
    owned = symbols(obj)
    targets = {}
    name = None
    prev = None
    for line in run("objdump", "-d", "--no-show-raw-insn", binary).decode().splitlines():
        if line.endswith(">:"):
            name = line.split("<")[1].split(">")[0]
        m = re.match(r"\s*([0-9a-f]+):\s+(\S+)", line)
        if not m:
            continue
        pc = int(m[1], 16)
        if prev is not None:
            targets[prev] = (*targets[prev], pc)
            prev = None
        if name in owned and m[2].startswith("j"):
            dest = re.match(r"\s+(?:0x)?([0-9a-f]+)\b", line[m.end():])
            if dest:
                targets[pc] = name, m[2] in ("jmp", "jmpq"), int(dest[1], 16)
                prev = pc
    counts = defaultdict(Counter)
    for (src, next_pc), n in edges(trace).items():
        if src not in targets:
            continue
        name, jump, dest, *following = targets[src]
        if not jump and not following:
            raise ValueError(f"missing fallthrough at {src:x}")
        fall = following[0] if following else None
        if next_pc != dest and (jump or next_pc != fall):
            raise ValueError((name, src, dest, fall, next_pc))
        c = counts[name]
        if not jump and dest == fall:
            c["ambiguous"] += n
            continue
        c["jump" if jump else "condition"] += n
        if next_pc == dest:
            if not jump:
                c["taken"] += n
            if abs(src - dest) > 2048:
                c["distant"] += n
    if not counts:
        raise ValueError("no dispatched direct branches in the object")
    total = sum(counts.values(), Counter())
    print(obj.name, "function conditions taken-conditions direct-jumps far-taken ambiguous")
    for name, c in [("total", total), *sorted(counts.items(), key=lambda x: -x[1]["condition"])[:10]]:
        print(name, *(c[k] for k in ("condition", "taken", "jump", "distant", "ambiguous")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("binary", "obj", "trace"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    report(args.binary, args.obj, args.trace)
