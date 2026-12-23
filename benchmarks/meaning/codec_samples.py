"""Profile Linux x86-64 codec functions at matched entry addresses.

Use the same directory, bitcode, includes, compiler and options as matched.py.
Keep the sampling driver in a separate output directory from ordinary timings.
"""

import argparse
from bisect import bisect_right
from collections import Counter
import json
from pathlib import Path
import random
import shlex

from matched import PHASES, build
from placement import run, symbols


def bins(root):
    names = symbols(root / "fiat.o")
    for phase in PHASES:
        for index in (0, 1):
            exe = root / f"app-{phase}-{index}"
            rows = sorted((p, p + n, name) for name, (p, n) in symbols(exe, names).items())
            if len(rows) != len(names):
                raise ValueError("missing definition")
            yield (phase, index), (exe, rows)


def collect(exe, rows, payload, codec, ms, interval):
    output = run(exe, str(codec), str(ms), str(interval), input=payload).splitlines()
    rounds, micros, total = output[0].split()
    if int(total) != len(output) - 1 or int(total) < 1:
        raise ValueError("bad sample count")
    starts = [a for a, _, _ in rows]
    pcs = Counter(int(x, 16) for x in output[1:])
    hits = Counter()
    for pc, count in pcs.items():
        k = bisect_right(starts, pc) - 1
        name = rows[k][2] if k >= 0 and pc < rows[k][1] else "<other>"
        hits[name] += count
    return dict(rounds=int(rounds), micros=float(micros), samples=int(total),
                hits=hits, pcs=pcs)


def measure(root, inputs, ms, seed):
    rng = random.Random(seed)
    apps = dict(bins(root))
    for i, datafile in enumerate(inputs):
        data = datafile.read_bytes()
        if len(data) != 262144:
            raise ValueError("expected a 256 KiB input")
        if len({run(exe, input=data) for exe, _ in apps.values()}) != 1:
            raise ValueError("different streams")
        for codec, label in enumerate(("lz4", "zlib", "zstd")):
            dest = root / f"{i}-{label}.json"
            rows = []
            for phase in rng.sample(PHASES, len(PHASES)):
                # Reverse compiler order, change sampling period between passes.
                k = rng.randrange(2)
                for period, order in ((1000, (k, 1-k)), (1723, (1-k, k))):
                    for j in order:
                        rec = collect(*apps[phase, j], data, codec, ms, period)
                        rows.append(dict(phase=phase, compiler=j, period=period, **rec))
            dest.write_text(json.dumps(rows, sort_keys=True))
            print(dest, sum(r["samples"] for r in rows), "samples", flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("root", type=Path)
    p.add_argument("bitcode", type=Path)
    p.add_argument("include", nargs=3, type=Path)
    p.add_argument("--compiler", type=Path, default=Path("build/llvm-placement"))
    p.add_argument("--options", default="")
    p.add_argument("--input", type=Path, action="append", required=True)
    p.add_argument("--ms", type=int, default=3000)
    p.add_argument("--seed", type=int, default=238)
    args = p.parse_args()
    build(args.root, args.bitcode, args.include, args.compiler, shlex.split(args.options),
          Path(__file__).with_suffix(".c"))
    measure(args.root, args.input, args.ms, args.seed)
