"""Replay the most common return to a hot translation in llvm-mca.

Use the static x86-64 executable and exec,nochain,in_asm log from
vector_trace.py. This measures just one observed path per function.
"""

import argparse
from collections import Counter
from pathlib import Path
import re
from placement import run
from vector_trace import translations


def instructions(binary, names):
    text = run(
        "llvm-objdump",
        "-d",
        "--no-show-raw-insn",
        "--disassemble-symbols=" + ",".join(names),
        binary,
    ).decode()
    code = {}
    owner = {}
    fn = None
    for line in text.splitlines():
        if line.endswith(">:"):
            fn = line.split("<")[1].split(">")[0]
            continue
        m = re.match(r"\s*([\da-f]+):\s+(.*)", line)
        if m and fn in names:
            pc = int(m[1], 16)
            code[pc] = m[2].split("#")[0].strip()
            owner[pc] = fn
    return code, owner


def paths(binary, trace, names, addresses=False):
    code, owner = instructions(binary, names)
    pcs = {}
    weights = {name: Counter() for name in names}
    for block, n in translations(trace):
        name = owner.get(block[0])
        if name and all(owner.get(pc) == name for pc in block):
            pcs[block[0]] = block
            weights[name][block[0]] = n
    for name in names:
        if not weights[name]:
            raise ValueError(f"no complete translation for {name}")
    # Use the lowest PC among translations with maximal dispatch count.
    start = {
        name: max(values, key=lambda pc: (values[pc], -pc)) for name, values in weights.items()
    }
    repeats = {name: Counter() for name in names}
    active = None
    with trace.open() as lines:
        for line in lines:
            if not line.startswith("Trace "):
                continue
            pc = int(line.split("/")[1], 16)
            name = owner.get(pc)
            if not name or pc not in pcs:
                active = None
                continue
            if active != name:
                active = None
            if pc == start[name]:
                if active:
                    repeats[name][tuple(path)] += 1
                active = name
                path = []
            if active:
                path.append(pc)
                if len(path) > 128:
                    active = None
    for name in names:
        if not repeats[name]:
            raise ValueError(f"no return path within 128 translations for {name}")
        route, count = repeats[name].most_common(1)[0]
        sequence = [p if addresses else code[p] for key in route for p in pcs[key]]
        yield name, start[name], weights[name][start[name]], count, sequence


def analyze(code, cpu, ordered=False):
    rows = [".text", ".Ltarget:"]
    for line in code:
        if re.match(r"j\w+\s+0x", line):
            line = line.split()[0] + " .Ltarget"
        if line.startswith(("call", "ret")):
            raise ValueError("path crosses call or return")
        rows.append(line)
    # Model the dynamic order. Direct branch targets are symbolic
    # because the analyzer does not follow control flow.
    alias = "-noalias=false" if ordered else "-noalias=true"
    output = run(
        "llvm-mca",
        alias,
        "-mcpu=" + cpu,
        "-iterations=100",
        input=("\n".join(rows) + "\n").encode(),
    ).decode()
    numbers = {}
    for line in output.splitlines():
        if ":" in line:
            key, number = line.split(":", 1)
            numbers[key.strip()] = number.strip()
    if int(numbers["Instructions"]) != 100 * len(code):
        raise ValueError("lost instructions")
    return [
        len(code),
        int(numbers["Total uOps"]) / 100,
        int(numbers["Total Cycles"]) / 100,
        numbers["Block RThroughput"],
    ]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("trace", type=Path)
    parser.add_argument("functions", nargs="+")
    parser.add_argument("--cpu", default="sapphirerapids")
    parser.add_argument(
        "--ordered", action="store_true", help="allow llvm-mca to assume memory may alias"
    )
    args = parser.parse_args()
    print("function pc visits modal instructions uops cycles throughput")
    for name, start, visits, count, code in paths(args.binary, args.trace, args.functions):
        print(name, hex(start), visits, count, *analyze(code, args.cpu, args.ordered))
