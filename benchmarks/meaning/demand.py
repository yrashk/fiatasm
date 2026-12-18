"""Compare representation passes or saved compilers on an existing bitcode batch."""

import argparse
from pathlib import Path
import re
import resource
from statistics import median
import subprocess as sp
from time import perf_counter_ns


def child_ms():
    usage = resource.getrusage(resource.RUSAGE_CHILDREN)
    return 1000 * (usage.ru_utime + usage.ru_stime)


def measure(root, modules, pairs, previous, baseline, compat, emission, fusion=False, graphs=False, observers=False, cfg=False, carry=False, block_values=False, timed_values=False, joint_loops=False, joint_paths=False, priced=False, budget=False, hot=False, abi=None):
    root.mkdir(parents=True, exist_ok=True)
    samples = [[], []]
    cpu = [[], []]
    objects = [[root/f"{mode}-{i}.o" for i in range(len(modules))] for mode in range(2)]
    reference = [None, None]
    for i in range(pairs + 1):
        for mode in (i % 2, 1 - i % 2):
            batch = [v for pair in zip(modules, objects[mode]) for v in pair]
            flags = []
            if abi:
                flags = ["--joint=" + abi] if mode else []
            elif hot:
                flags = ["--joint=hot"] if mode else []
            elif budget:
                flags = ["--joint=budget"] if mode else []
            elif priced:
                flags = ["--joint=priced"] if mode else []
            elif joint_paths:
                flags = ["--joint=paths"] if mode else []
            elif joint_loops:
                flags = ["--joint=loops"] if mode else []
            elif timed_values:
                flags = ["--timed-values"] if mode else []
            elif block_values:
                flags = ["--block-values"] if mode else []
            elif carry:
                flags = ["--carry"] if mode else []
            elif cfg:
                flags = ["--cfg-regions"] if mode else []
            elif compat:
                flags = ["--ssa-reps" if mode else "--no-compat"]
            elif observers and not mode:
                flags = ["--no-observers"]
            elif graphs and not mode:
                flags = ["--no-graphs"]
            elif fusion and not mode:
                flags = ["--no-fusion"]
            elif not mode and not baseline:
                flags = ["--no-emission" if emission else "--no-demand"]
            compiler = baseline if baseline and not mode else "build/llvm-object"
            command = [compiler, *flags, "tools/llvm_covers.json", *batch]
            before = child_ms()
            start = perf_counter_ns()
            log = sp.run(command, capture_output=True, check=True, text=True).stderr
            elapsed = (perf_counter_ns() - start) / 1e6
            data = [obj.read_bytes() for obj in objects[mode]]
            if i:
                cpu[mode].append(child_ms() - before)
                samples[mode].append(elapsed)
                assert data == reference[mode]
                continue
            reference[mode] = data
            counts = re.findall(r"(\d+) demand (\w+)", log)
            if mode or not baseline:
                assert len(counts) == 5 * len(modules)
            totals = {k: sum(int(n) for n, name in counts if name == k) for _, k in counts}
            if mode:
                totals.update({"compatible " + key: sum(map(int, re.findall(
                    rf"(\d+) compatible {key}", log))) for key in ("graphs", "pairs", "joins", "signed", "low")})
                totals["feedback"] = sum(map(int, re.findall(r"(\d+) feedback phis", log)))
                for key in ("carried views", "paired views", "retained views",
                            "cfg tried", "cfg loops", "cfg wins", "cfg back", "cfg copies",
                            "word results", "omitted extensions", "short extensions",
                            "low joins", "low transfers", "fused fields", "fused flags",
                            "address graphs", "shared graphs", "graph producers",
                            "reserved inputs", "direct arguments", "unused arguments", "guarded frames", "guarded saves",
                            "hot trials", "hot moves", "hot rescues", "chains", "chain values",
                            "priced functions", "accepted functions", "spill vetoes", "budget skips",
                            "path windows", "path plans", "path edges",
                            "whole loops", "loop plans", "loop orders", "loop homes", "joint ties", "joint forms",
                            "value skips", "value copies", "value slots", "value addresses", "rebuilt loads", "earlier names", "late names",
                            "stride plans", "field splits", "shared splits",
                            "observer pairs", "observer removals", "observer forks"):
                    totals[key] = sum(map(int, re.findall(rf"(\d+) {key}", log)))
            sizes = sp.check_output(["llvm-size", "-A", *objects[mode]], text=True)
            text = sum(int(n) for n in re.findall(r"^\.text\s+(\d+)", sizes, re.M))
            print(mode, "text", text, totals)
            if previous and not mode:
                sp.run([previous, "tools/llvm_covers.json", *batch], check=True, capture_output=True)
                assert data == [obj.read_bytes() for obj in objects[mode]]
    for label, times in (("wall", samples), ("cpu", cpu)):
        print(label, "ms", *(round(median(v), 2) for v in times),
              "paired", round(median(y/x for x, y in zip(*times)), 3))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("modules", type=Path, nargs="+")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--previous", type=Path)
    group.add_argument("--baseline", type=Path, help="time a saved compiler directly")
    group.add_argument("--compat", action="store_true", help="isolate two-input rewrites")
    group.add_argument("--emission", action="store_true", help="isolate machine representation selection")
    group.add_argument("--observers", action="store_true", help="isolate shared parameter rewrites")
    group.add_argument("--graphs", action="store_true", help="isolate address graphs")
    group.add_argument("--fusion", action="store_true", help="isolate producer-consumer fusion")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--abi", choices=["abi", "entry", "wrap", "bind"])
    mode.add_argument("--hot", action="store_true")
    mode.add_argument("--budget", action="store_true")
    mode.add_argument("--priced", action="store_true")
    mode.add_argument("--joint-paths", action="store_true")
    mode.add_argument("--joint-loops", action="store_true")
    mode.add_argument("--timed-values", action="store_true")
    mode.add_argument("--block-values", action="store_true")
    mode.add_argument("--carry", action="store_true", help="enable inductive transitions")
    mode.add_argument("--cfg", action="store_true", help="enable connected region search on the new compiler")
    parser.add_argument("--pairs", type=int, default=11)
    args = parser.parse_args()
    if (args.cfg or args.carry or args.block_values or args.timed_values or args.joint_loops or args.joint_paths or args.priced or args.budget or args.hot or args.abi) and any((args.previous, args.compat, args.emission, args.fusion, args.graphs, args.observers)):
        parser.error("--cfg, --carry, --block-values, --timed-values, --joint-loops, --joint-paths, --priced, --budget, --hot and --abi can only be combined with --baseline or the default compiler")
    measure(args.root, args.modules, args.pairs, args.previous, args.baseline, args.compat, args.emission,
            args.fusion, args.graphs, args.observers, args.cfg, args.carry, args.block_values, args.timed_values, args.joint_loops, args.joint_paths, args.priced, args.budget, args.hot, args.abi)
