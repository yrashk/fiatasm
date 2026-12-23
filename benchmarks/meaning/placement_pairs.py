"""Aggregate matched vector_blocks.py trials, preserving the reversed pairs."""
import argparse
import ast
import random
from pathlib import Path
from statistics import geometric_mean, median


def aggregate(samples, variant, control, codec):
    # Take the median within each placement. Keep every placement in
    # each resample and use the same trial indices across placements.
    rng = random.Random(136)
    ratios = [[row[variant][codec] / row[control][codec] for row in group]
              for group in samples]
    pairs = len(ratios[0]) // 2
    estimates = []
    for _ in range(1000):
        indices = [2 * rng.randrange(pairs) for _ in range(pairs)]
        estimates.append(geometric_mean(
            median(group[i + j] for i in indices for j in (0, 1)) for group in ratios))
    estimates.sort()
    return geometric_mean(map(median, ratios)), estimates[25], estimates[974]


def report(path, variant, control, by_placement=False):
    rows = {p: [] for p in ("0", "16", "32", "48")}
    for line in path.read_text().splitlines():
        if not line.startswith("sample "):
            continue
        _, trial, placement, data = line.split(" ", 3)
        if placement == "natural":
            continue
        group = rows[placement]
        if int(trial) != len(group):
            raise ValueError("missing trial or concatenated runs")
        group.append(ast.literal_eval(data))
    sizes = {len(group) for group in rows.values()}
    if len(sizes) != 1 or min(sizes) < 2 or min(sizes) % 2:
        raise ValueError("expected complete pairs at all four offsets")
    labels = ("lz4", "zlib", "zstd")
    if len(rows["0"][0][control]) == 6:
        labels = [f"{codec}-{op}" for codec in labels for op in ("encode", "decode")]
    for index, label in enumerate(labels):
        ratio, low, high = aggregate(rows.values(), variant, control, index)
        print(f"{label} {ratio:.4f} [{low:.4f}, {high:.4f}]")
        if by_placement:
            for offset, group in rows.items():
                ratio, low, high = aggregate([group], variant, control, index)
                print(f"  +{offset} {ratio:.4f} [{low:.4f}, {high:.4f}]")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("log", type=Path)
    parser.add_argument("variant", type=int)
    parser.add_argument("control", type=int, nargs="?", default=0)
    parser.add_argument("--by-placement", action="store_true",
                        help="also show paired intervals for each entry offset")
    args = parser.parse_args()
    report(args.log, args.variant, args.control, args.by_placement)
