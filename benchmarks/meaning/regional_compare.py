"""Replay regional.py inputs with leaf allocation and the generated grammar."""

import argparse
import csv
from pathlib import Path
import re
import shutil
from statistics import median
import subprocess as sp
from time import perf_counter_ns

from regional import discover, execute, measure

MODES = {"base": ["--no-regional"], "leaf": ["--leaf-only"], "grammar": ["--no-partial"]}


def compile_batch(src, dst, mode):
    cmd = ["build/llvm-object", *MODES[mode], "tools/llvm_covers.json", src, dst]
    start = perf_counter_ns()
    sp.run(cmd, stderr=sp.DEVNULL, check=True)
    return perf_counter_ns() - start


def timing(root, functions, trials):
    # Include reading, verification, allocation and writing a relocatable object.
    # Pin the whole process tree to one core when comparing runs.
    for profile in ("raw", "opt"):
        # Amortize startup with 64 copies in one module. Keep declarations,
        # attributes and target details outside the duplicated definitions.
        text = sp.check_output(["llvm-dis", root/f"{profile}.bc", "-o", "-"], text=True)
        block = re.compile(r"^define .*?i64 @r[0-9]+\(.*?^}", re.M | re.S)
        parts = block.findall(text)
        assert len(parts) == functions
        defs = "\n".join(parts)
        repeated = "\n".join(defs.replace("@r", f"@copy{i}_r") for i in range(64))
        src = root/f"{profile}-batch.bc"
        sp.run(["llvm-as", "-o", src], text=True, check=True,
               input=block.sub("", text) + "\n" + repeated)
        times = {k: [] for k in MODES}
        expected = {}
        for j in range(trials):
            order = list(MODES)
            cut = j % len(order)
            for mode in order[cut:]+order[:cut]:
                t = compile_batch(src, root/"repeat.o", mode)
                data = (root/"repeat.o").read_bytes()
                assert expected.setdefault(mode, data) == data
                times[mode].append(t/(64*functions))
        for mode, series in times.items():
            print(profile, mode, round(median(series)), "ns/function",
                  round(median(t/b for t, b in zip(series, times["base"])), 3), "x base")


def recovery(path):
    with open(path) as f:
        rows = [{k: int(v) for k, v in r.items()} for r in csv.DictReader(f)]
    for profile in ("raw", "opt"):
        for baseline in ("base", "leaf"):
            available = recovered = 0
            for r in rows:
                before = r[f"{baseline}_{profile}_body"]
                after = r[f"grammar_{profile}_body"]
                room = max(0, before - r["oracle_body"])
                available += room
                recovered += min(room, max(0, before - after))
            print(profile, baseline, "recovered", recovered, "of", available)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="completed regional.py run")
    parser.add_argument("root", type=Path)
    parser.add_argument("--trials", type=int, default=0)
    args = parser.parse_args()
    root = args.root
    root.mkdir(parents=True, exist_ok=True)
    with open(args.source/"regions.csv") as f:
        rows = list(csv.DictReader(f))
    regions = [range(int(row["size"])) for row in rows]
    answers = [(None, int(r["lower"]), int(r["upper"])) for r in rows]
    objects = ["oracle"]
    shutil.copyfile(args.source/"oracle.o", root/"oracle.o")
    for profile in ("raw", "opt"):
        bc = root/f"{profile}.bc"
        shutil.copyfile(args.source/bc.name, bc)
        for mode in MODES:
            name = f"{mode}_{profile}"
            objects.append(name)
            obj = root/f"{name}.o"
            compile_batch(bc, obj, mode)
            if mode == "base":
                assert obj.read_bytes() == (args.source/f"fiat_{profile}.o").read_bytes()
    execute(root, regions, objects)
    lib, _, _ = discover()
    measure(lib, root, regions, answers, objects)
    recovery(root/"regions.csv")
    if args.trials:
        timing(root, len(rows), args.trials)


if __name__ == "__main__":
    main()
