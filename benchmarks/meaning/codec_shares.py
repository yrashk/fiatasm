"""Estimate function contributions from codec_samples.py JSON and matched timings."""

import argparse
import ast
from collections import Counter
import json
from pathlib import Path
from statistics import geometric_mean, median


def shares(path):
    rows = json.loads(path.read_text())
    result = []
    for compiler in (0, 1):
        bins = Counter()
        cells = set()
        for row in rows:
            if row["compiler"] != compiler:
                continue
            key = row["phase"], row["period"]
            if key in cells or sum(row["hits"].values()) != row["samples"]:
                raise ValueError("inconsistent samples")
            cells.add(key)
            bins.update({k: v / row["samples"] for k, v in row["hits"].items()})
        if cells != {(p, t) for p in (0, 16, 32, 48) for t in (1000, 1723)}:
            raise ValueError("missing cell")
        result.append(Counter({k: v / len(cells) for k, v in bins.items()}))
    return result, sum(r["samples"] for r in rows)


def timings(path, codec):
    rows = {str(p): [] for p in (0, 16, 32, 48)}
    for line in path.read_text().splitlines():
        if line.startswith("sample "):
            _, trial, p, data = line.split(" ", 3)
            values = ast.literal_eval(data)
            if int(trial) != len(rows[p]):
                raise ValueError("unexpected trial")
            rows[p].append(values[1][codec] / values[0][codec])
    if not rows["0"] or len({len(v) for v in rows.values()}) != 1:
        raise ValueError("unequal trial counts")
    return geometric_mean(median(v) for v in rows.values())


def report(root, baseline, order, limit):
    for i, label in enumerate(("lz4", "zlib", "zstd")):
        totals = Counter()
        ref, test = Counter(), Counter()
        samples = 0
        for index, timing in enumerate(order):
            (left, right), count = shares(root / f"{index}-{label}.json")
            ratio = timings(baseline / f"times-{timing}", i)
            samples += count
            ref.update(left)
            test.update({k: ratio * v for k, v in right.items()})
        totals.update(test)
        totals.subtract(ref)
        print(label, samples, "samples, percentage points of reference time")
        print("name reference candidate delta")
        scale = 100 / len(order)
        print("all %.2f %.2f %.2f" % (scale * sum(ref.values()), scale * sum(test.values()),
                                    scale * sum(totals.values())))
        for k in sorted(totals, key=lambda name: -abs(totals[name]))[:limit]:
            print(k, "%.2f %.2f %+.2f" % (scale * ref[k], scale * test[k], scale * totals[k]))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("samples", type=Path)
    p.add_argument("timings", type=Path)
    p.add_argument("--order", nargs="+", type=int, required=True,
                   help="matched.py timing file indices in sampler input order")
    p.add_argument("--limit", type=int, default=10)
    args = p.parse_args()
    report(args.samples, args.timings, args.order, args.limit)
