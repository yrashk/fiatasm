"""Count executed instructions inside natural loop blocks of a linked SQLite build."""

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from pathlib import Path
import subprocess as sp

from sqlite_allocation import profile


def report(executable, callgrind, ranges):
    counts = profile(callgrind)
    symbols = defaultdict(list)
    for line in sp.check_output(["nm", executable], text=True).splitlines():
        fields = line.split()
        if len(fields) == 3 and fields[1] in ("t", "T"):
            symbols[fields[2]].append(int(fields[0], 16))
    blocks = defaultdict(list)
    for line in ranges.read_text().splitlines():
        if line.startswith("BLOCK "):
            _, name, start, stop, size, chosen = line.split()
            kind = "selected" if int(chosen) else "single" if int(size) == 1 else "multi"
            blocks[name].append((int(start), int(stop), kind))
    if not blocks:
        raise ValueError("need --joint=loop-ranges, --joint=path-ranges, --joint=hot-ranges or --joint=priced-ranges output")
    visits, executed, static, multi = Counter(), Counter(), Counter(), Counter()
    for name, rows in blocks.items():
        if len(symbols[name]) != 1:
            raise ValueError(f"need one linked symbol for {name}")
        base = symbols[name][0]
        pcs = sorted(counts[name])
        last = 0
        for start, stop, kind in sorted(rows):
            if start < last or stop < start:
                raise ValueError(f"invalid block interval for {name}")
            last = stop
            lo, hi = bisect_left(pcs, base + start), bisect_left(pcs, base + stop)
            hits = sum(counts[name][pc] for pc in pcs[lo:hi])
            static[kind] += 1
            executed[kind] += int(hits > 0)
            visits[kind] += hits
            if kind == "multi":
                multi[name] += hits
    total = sum(sum(row.values()) for row in counts.values())
    print("group blocks reached instructions percent")
    for kind in ("selected", "single", "multi"):
        print(kind, static[kind], executed[kind], visits[kind], round(100 * visits[kind] / total, 3))
    print("all instructions", total)
    for name, n in multi.most_common(5):
        print("multi", name, n)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("executable", "callgrind", "ranges"):
        parser.add_argument(arg, type=Path)
    report(**vars(parser.parse_args()))
