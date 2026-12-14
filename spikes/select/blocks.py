"""Exercise the selector on numbered Clang IR. Emit fixed-register inline asm."""
import argparse
import collections
from pathlib import Path
import re
import subprocess

from basis import OPS, REG, read_basis

TRIPLE = dict(rv64="riscv64", x64="x86_64", a64="aarch64")
NODE = re.compile(r"  (%\d+) = (" + "|".join(OPS) +
                  r") (?:(?:nsw|nuw|exact|disjoint) )*i64 (%\d+), (-?\d+)$")


def blocks(lines):
    """Preserve boundaries and opaque instructions. Fuse only adjacent single-use SSA."""
    rows = []
    start = None
    for i, line in enumerate(lines):
        if line.startswith("define "):
            start = i + 1
        elif start is not None and line == "}":
            uses = collections.Counter(re.findall(r"%\d+\b", "\n".join(lines[start:i])))
            prev = None
            row = []
            for j in range(start, i):
                if re.match(r"^\d+:", lines[j]):
                    rows.append(row)
                    row, prev = [], None
                elif lines[j].strip() and not lines[j].lstrip().startswith(";"):
                    m = NODE.fullmatch(lines[j])
                    if m:
                        dst, op, src, k = m.groups()
                        join = src == prev and uses[src] == 2  # definition plus one use
                        row.append((j, ("," if join else "") + op + ":" + k))
                        prev = dst
                    else:
                        row.append((j, "/"))
                        prev = None
            rows.append(row)
            start = None
    return rows


def rewrite(arch, lines, row, plan, stats):
    i = 0
    hits = 0
    for item in plan.split():
        if item == "/":
            i += 1
            continue
        count, depth, code = item.split(":")
        end = i + int(count)
        window = row[i:end]
        if not window or any(not token.startswith(",") for _, token in window[1:]):
            raise ValueError("invalid cut")
        j, last = window[0][0], window[-1][0]
        src = NODE.fullmatch(lines[j])[3]
        dst = NODE.fullmatch(lines[last])[1]
        reg = REG[arch]
        flags = ",~{cc}" if arch == "x64" else ""
        asm = ".byte " + ",".join(map(str, bytes.fromhex(code))) if code else ""
        for idx, _ in window:
            lines[idx] = ""
        lines[last] = (f'  {dst} = call i64 asm "{asm}", '
                       f'"={{{reg}}},0{flags}"(i64 {src})')
        stats[int(depth)] += 1
        hits += end - i
        i = end
    if i != len(row):
        raise ValueError("wrong plan length")
    return hits


def main():
    p = argparse.ArgumentParser()
    p.add_argument("arch", choices=REG)
    p.add_argument("basis")
    p.add_argument("out", type=Path)
    p.add_argument("files", nargs="+", type=Path)
    args = p.parse_args()
    read_basis(args.basis, args.arch)
    if len({f.name for f in args.files}) != len(args.files):
        raise ValueError("duplicate output name")
    args.out.mkdir(parents=True, exist_ok=True)
    if any((args.out / f.name).resolve() == f.resolve() for f in args.files):
        raise ValueError("use a separate output directory")
    modules, jobs, inputs = {}, [], []
    total = sites = 0
    for f in args.files:
        lines = f.read_text().splitlines()
        if not any(s.startswith(f'target triple = "{TRIPLE[args.arch]}-') for s in lines):
            raise ValueError(f"wrong target in {f}")
        modules[f] = lines
        for row in blocks(lines):
            total += 1
            n = sum(token != "/" for _, token in row)
            if n:
                jobs.append((lines, row))
                inputs.append(" ".join(token for _, token in row))
                sites += n
    if not jobs:
        raise ValueError("no eligible blocks")
    data = "\n".join(inputs) + "\n"
    plans = subprocess.check_output(["build/select", args.basis], text=True, input=data)
    stats = collections.Counter()
    counts = [rewrite(args.arch, lines, row, plan, stats)
              for (lines, row), plan in zip(jobs, plans.splitlines(), strict=True)]
    print(f"{total} blocks, {len(jobs)} eligible, {sum(bool(n) for n in counts)} changed, "
          f"{sum(counts)}/{sites} eligible ops covered, windows by depth {sorted(stats.items())}")
    for f, lines in modules.items():
        dest = args.out / f.name
        dest.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
