"""Measure the i64 baseline and width-polymorphic grammars on scalar x64 bitcode."""

import argparse
from collections import Counter
import hashlib
from pathlib import Path
import re
import subprocess as sp
import tempfile

OBSERVERS = {"baseline": ["--no-observers"], "observers": []}
OUTPUTS = {"baseline": ["--no-outputs"], "outputs": []}
LAYOUT = {"baseline": ["--no-layout"], "layout": []}
MACHINE = {"baseline": ["--no-machine-plans"], "plans": []}
MODES = {"off": ["--no-grammar"], "i64": ["--i64-grammar"], "widths": []}
COUNTS = ("IR instructions", "grammar cuts", "grammar removals", "parameter cuts",
          "parameter removals", "parameter guards", "operand pairs", "cast cuts", "cast removals",
          "machine plans", "two-step plans", "estimated savings", "aligned loops",
          "padding bytes", "padding instructions", "layout choices", "dependent choices",
          "compact choices", "output bundles", "output tests", "output branches")
CC = ["clang", "--target=x86_64-linux-gnu", "-static", "-fno-pic"]


def frontend(source, profile, flags, path):
    options = ["-O2" if profile == "O2" else "-O0"]
    if profile == "promoted":
        options += ["-Xclang", "-disable-O0-optnone"]
    sp.run([*CC, *options, *flags, "-fno-vectorize", "-fno-slp-vectorize",
            "-emit-llvm", "-c", source, "-o", path], check=True)
    if profile == "promoted":
        sp.run(["opt", "-passes=mem2reg", path, "-o", path], check=True)


def census(paths):
    """Count scalar roots with a same-width grammar child before Fiat rewriting.

    This is a shape count. Uses, costs and literal guards can still veto a cut.
    Clang emits ordinary unquoted SSA names for these inputs.
    """
    table = Path("tools/llvm_grammar.h").read_text()
    ops = "|".join(s.lower() for s in re.findall(r"case Instruction::(\w+):", table))
    assert ops
    pattern = re.compile(rf"^  (%[-\w.$]+) = (?:{ops}) (?:\w+ )*i(32|64) ([^,]+), ([^,]+)")
    totals = Counter()
    for path in paths:
        text = sp.check_output(["llvm-dis", path, "-o", "-"], text=True)
        for body in text.split("\ndefine ")[1:]:
            nodes = {}
            for line in body.split("\n}", 1)[0].splitlines():
                if match := pattern.match(line):
                    name, width, lhs, rhs = match.groups()
                    nodes[name] = (width, lhs, rhs)
            for width, lhs, rhs in nodes.values():
                if any(arg in nodes and nodes[arg][0] == width for arg in (lhs, rhs)):
                    totals[width] += 1
    return totals["32"], totals["64"]


def collect(paths, options, keys=COUNTS):
    objects, counts = [], Counter()
    for path in paths:
        obj = path.with_suffix(".o")
        log = sp.run(["build/llvm-object", *options, "tools/llvm_covers.json", path, obj],
                     text=True, capture_output=True, check=True).stderr
        for key in keys:
            [value] = re.findall(r"(\d+) " + key + r"\b", log)
            counts[key] += int(value)
        objects.append(obj)
    sizes = sp.check_output(["size", *objects], text=True).splitlines()[1:]
    return objects, [counts[key] for key in keys] + [sum(int(s.split()[0]) for s in sizes)]


def execute(root, driver, objects):
    exe = root / "check"
    sp.run([*CC, "-O2", "-fuse-ld=lld", *driver, *objects, "-o", exe], check=True)
    return sp.check_output([exe], timeout=90, cwd=root)


def experiment(root, name, sources, flags, driver, modes, keys=COUNTS):
    for profile in ("O2", "O0", "promoted"):
        paths = []
        for source in sources:
            path = root / (source.stem + ".bc")
            frontend(source, profile, flags, path)
            paths.append(path)
        widths = census(paths)
        if profile == "O2":
            expected = execute(root, driver, paths)
        for mode, options in modes.items():
            objects, stats = collect(paths, options, keys)
            data = execute(root, driver, objects)
            if data != expected:
                raise RuntimeError(f"{name} {profile} {mode} output differs from Clang")
            print(name, profile, mode, *widths, *stats, hashlib.sha256(data).hexdigest(), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sqlite", type=Path)
    parser.add_argument("zlib", type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--observers", action="store_true", help="isolate shared parameter graphs")
    group.add_argument("--outputs", action="store_true", help="isolate joint result and flags")
    group.add_argument("--layout", action="store_true", help="isolate layout selection")
    group.add_argument("--machine", action="store_true", help="isolate machine literal plans")
    args = parser.parse_args()
    modes = (OBSERVERS if args.observers else OUTPUTS if args.outputs else LAYOUT if args.layout else
             MACHINE if args.machine else MODES)
    keys = COUNTS
    if args.observers:
        keys += ("observer pairs", "observer removals", "observer forks")
    print("workload profile mode nested32 nested64", *[key.replace(" ", "_") for key in keys], "text sha256")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        experiment(root, "SQLite", [args.sqlite / "sqlite3.c"],
                   ["-Xclang", "-mlong-double-64", "-ffp-contract=off",
                    "-DSQLITE_THREADSAFE=0", "-DSQLITE_OMIT_LOAD_EXTENSION"],
                   ["-I", args.sqlite, "benchmarks/meaning/sqlite.c"], modes, keys)
        files = "adler32 compress crc32 deflate infback inffast inflate inftrees trees uncompr zutil"
        experiment(root, "zlib", [args.zlib / (name + ".c") for name in files.split()],
                   ["-I", args.zlib], ["-I", args.zlib, "-DZ_SOLO", args.zlib / "test/example.c"], modes, keys)


if __name__ == "__main__":
    main()
