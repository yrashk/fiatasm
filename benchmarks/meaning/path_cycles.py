"""Estimate critical recurrences in repeated x86-64 translation paths."""

import argparse
from collections import defaultdict
from fractions import Fraction
from pathlib import Path
import re

from capstone import (
    Cs,
    CS_ARCH_X86,
    CS_MODE_64,
    CS_OP_MEM,
    CS_OP_REG,
    CS_AC_READ,
    CS_AC_WRITE,
)

from path_mca import paths
from sqlite_allocation import text_segment
from sqlite_chains import bank


def costs():
    # Use only unambiguous mnemonic costs. Split MOVs by direction
    # and distinguish indexed LEAs. Other operations use the ADD proxy.
    prices = defaultdict(set)
    for file in ["lib/x64.fi", "lib/gen/x64-ext.fi"]:
        for value, name, args in re.findall(
            r"^@cost (\d+)(?: uops=\d+)?\nrule (\w+) +([^\n=]+)",
            Path(file).read_text(),
            re.M,
        ):
            if "[" in args:
                if name == "lea":
                    key = "indexed" if "*" in args else "simple"
                elif name == "mov":
                    key = "store" if args.startswith("[") else "load"
                else:
                    continue
            elif name == "mov":
                if not re.fullmatch(r"d:reg, s:reg", args.strip()):
                    continue
                key = "copy"
            else:
                key = name
            prices[key].add(int(value))
    return {k: next(iter(v)) for k, v in prices.items() if len(v) == 1}


def register(name, write):
    root = bank(name)
    if not root:
        return {name}
    if name in ("ah", "bh", "ch", "dh"):
        return {(root, 1)}
    if name.startswith("r") and not name.endswith(("d", "b", "w")):
        width = 8
    elif name.startswith("e") or name.endswith("d"):
        width = 8 if write else 4
    elif name.endswith(("l", "b")):
        width = 1
    else:
        width = 2
    return {(root, j) for j in range(width)}


def event(ins, price, free):
    # Charge folded load latency only to paths via the memory input.
    # A dependent register can become ready after the load issued.
    reads, writes = ins.regs_access()

    def regs(ids, write):
        return set().union(*(register(ins.reg_name(r), write) for r in ids))

    r, w = regs(reads, False), regs(writes, True)
    if w.intersection({"rsp", "esp", "sp", "spl"}) or ins.mnemonic.startswith(
        ("call", "ret")
    ):
        raise ValueError("expected a call-free path with fixed stack pointer")
    op = ins.mnemonic
    args = ins.operands
    if op == "nop":
        return {}, set()
    if (
        op in ("xor", "sub")
        and args[0].type == args[1].type == CS_OP_REG
        and args[0].reg == args[1].reg
    ):
        r.clear()
    if op == "lea":
        return dict.fromkeys(r, price["indexed" if args[1].mem.index else "simple"]), w
    latency = price.get(op, price["add"])
    if op.startswith("mov"):
        latency = price["add"]
        if (
            op == "mov"
            and args[0].type == args[1].type == CS_OP_REG
            and args[0].size == 8
        ):
            latency = price["copy"]
    delay = {}
    for a in args:
        if a.type != CS_OP_MEM:
            continue
        stack = ins.reg_name(a.mem.base) == "rsp" and not a.mem.index
        if not a.access:
            raise ValueError("unknown memory direction")
        if op.startswith("mov"):
            latency = 0
        for mode, kind, side in [(CS_AC_READ, "load", r), (CS_AC_WRITE, "store", w)]:
            if a.access & mode:
                if stack:
                    side.update(
                        ("stack", k) for k in range(a.mem.disp, a.mem.disp + a.size)
                    )
                if not (free and stack):
                    if kind == "load":
                        inputs = regs(
                            [reg for reg in (a.mem.base, a.mem.index) if reg], False
                        )
                        inputs.update(
                            k for k in r if isinstance(k, tuple) and k[0] == "stack"
                        )
                        delay = dict.fromkeys(inputs, price[kind])
                    else:
                        latency += price[kind]
    return {v: latency + delay.get(v, 0) for v in r}, w


def recurrence(events):
    # Starting at the last writes from a prior traversal, propagate the
    # longest path from each writer through one copy of the straight line.
    last = {v: i for i, (_, out) in enumerate(events) for v in out}
    states = {v: {i: (0, ())} for v, i in last.items()}
    links = {}
    for i, (reads, writes) in enumerate(events):
        reach = {}
        for v in sorted(reads, key=str):
            cost = reads[v]
            for src, (n, path) in states.get(v, {}).items():
                if src not in reach or n + cost > reach[src][0]:
                    reach[src] = (n + cost, path + ((i, cost),))
        for v in writes:
            states[v] = reach
    for v, dst in sorted(last.items(), key=lambda e: str(e[0])):
        for src, edge in states[v].items():
            links.setdefault(src, {})[dst] = edge

    # A maximum mean cycle can be simple. Check every possible length
    # up to the number of writers that have outgoing edges.
    if len(links) > 128:
        raise ValueError("too many boundary writers")
    best = (Fraction(0), 0, ())
    for start in sorted(links):
        row = {start: (0, ())}
        for length in range(1, len(links) + 1):
            update = {}
            for mid, (value, path) in row.items():
                for dst, (n, fragment) in links.get(mid, {}).items():
                    if dst not in update or value + n > update[dst][0]:
                        update[dst] = (value + n, path + fragment)
            row = update
            if start in row:
                value, path = row[start]
                if Fraction(value, length) > best[0]:
                    best = Fraction(value, length), length, path
    return best


def report(binary, trace, names, detail):
    prices = costs()
    decoder = Cs(CS_ARCH_X86, CS_MODE_64)
    decoder.detail = True
    segments = list(text_segment(binary))

    def decode(pc):
        data = next(
            x[pc - base : pc - base + 15]
            for base, x in segments
            if base <= pc < base + len(x)
        )
        return next(decoder.disasm(data, pc))

    print("function modal visits full free-stack simple-lea traversals")
    for fn, _, visits, n, pcs in paths(binary, trace, names, addresses=True):
        ins = [decode(pc) for pc in pcs]

        def score(model, free=False):
            return recurrence([event(i, model, free) for i in ins])

        full, k, path = score(prices)
        print(
            fn,
            n,
            visits,
            full,
            score(prices, True)[0],
            score(dict(prices, indexed=prices["simple"]))[0],
            k,
        )
        if detail:
            for j, cost in path:
                print(
                    f"  {ins[j].address:#x} +{cost} {ins[j].mnemonic} {ins[j].op_str}"
                )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary", type=Path)
    parser.add_argument("trace", type=Path)
    parser.add_argument("functions", nargs="+")
    parser.add_argument(
        "--detail", action="store_true", help="print one maximum mean cycle"
    )
    args = parser.parse_args()
    report(args.binary, args.trace, args.functions, args.detail)
