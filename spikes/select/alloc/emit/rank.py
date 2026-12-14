"""Use declared costs only between proven alternatives. Stable ties."""

from pathlib import Path
import sys
from bind import bind


def ranking(path):
    costs = {}
    for line in Path(path).read_text().splitlines():
        if line.startswith("rule "):
            where = str(Path(line.split()[2]).resolve())
        if line.startswith("  note @cost "):
            costs[where] = int(line.split()[2])
    if not costs:
        raise ValueError("missing cost metadata")

    def rank(lib, stmt):
        rule = lib.find(stmt)[0].rule
        return costs.get(rule.where, float("inf"))

    return rank


def train(arch, db, seed, model, root):
    rank = ranking(model)
    groups = {}

    def collect(lib, row):
        _, key, tie, raw, stmt = row.split(maxsplit=4)
        groups.setdefault(key, []).append((row, rank(lib, stmt), len(raw) // 2, int(tie)))

    bind(arch, db, seed, [], collect)
    for mode in ("size", "priced", "hybrid", "live"):

        def score(choice):
            _, cost, size, tie = choice
            if mode == "size":
                return size
            if mode == "priced":
                return cost
            # Equal weight to one byte and one declared cost unit.
            # Charge a 3-byte, one-unit copy for a live destructive operand.
            return size + cost + 4 * (mode == "live" and tie >= 0)

        with (Path(root) / (mode + ".db")).open("w") as f:
            for key, choices in sorted(groups.items(), key=lambda t: t[0].split(",")):
                print(min(choices, key=score)[0], file=f)


if __name__ == "__main__":
    train(*sys.argv[1:])
