"""Compare Fiat and Clang with the same x86-64 function entry addresses."""

import argparse
import os
from pathlib import Path
import random
import re
import shlex
import time

from placement import bodies, run, symbols
from placement_pairs import report

BASE = 0x1000000
PHASES = (0, 16, 32, 48)


def alignments(obj, table):
    result = {}
    for row in run("llvm-readelf", "-SW", obj).decode().splitlines():
        if not re.search(r"\]\s+\.text\.\S+\s+PROGBITS\s", row):
            continue
        fields = row.split("]", 1)[1].split()
        name = fields[0][len(".text.") :]
        if (
            not re.fullmatch(r"[\w.$]+", name)
            or name in result
            or table.get(name) != (0, int(fields[4], 16))
        ):
            raise ValueError(row)
        result[name] = int(fields[-1])
        if result[name] not in (1, 2, 4, 8, 16, 32, 64):
            raise ValueError(row)
    if result.keys() != table.keys():
        raise ValueError("expected separate Clang function sections")
    return result


def layout(fiat, clang, align, phase):
    cursor = 0
    offsets = {}
    for name in fiat:
        a = max(16, align[name])
        # Reserve space for the previous function to move by 48 bytes.
        if a > 16:
            cursor = (cursor + 48 + a - 1) & -a
        offsets[name] = cursor + phase // a * a
        cursor += (max(fiat[name][1], clang[name][1]) + 15) & -16
    return offsets, cursor + 64


def build(root, bc, include, tool, options, driver="benchmarks/meaning/codec.c"):
    root.mkdir(exist_ok=True, parents=True)
    link = [
        "clang",
        "-O2",
        "-static",
        "-fuse-ld=lld",
        "-DCODEC_STDIN",
        "-DPAIR_CODECS",
        "-DSLIDE_WINDOW",
        *["-I" + str(p) for p in include],
        driver,
    ]
    compiler = [tool, *options, "tools/llvm_covers.json", bc]
    c = root / "clang.o"
    f = root / "fiat.o"
    start = time.perf_counter()
    run("clang", "-O2", "-ffunction-sections", "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", c)
    middle = time.perf_counter()
    env = os.environ.copy()
    for key in ("FIAT_NATURAL", "FIAT_SINK", "FIAT_PAIR"):
        env.pop(key, None)
    run(*compiler, f, env=dict(env, FIAT_NATURAL="1"), stderr=-1)
    end = time.perf_counter()
    clang, fiat = symbols(c), symbols(f)
    if not fiat or fiat.keys() != clang.keys():
        raise ValueError("function inventory differs")
    align = alignments(c, clang)
    original = bodies(f, fiat)
    print("functions", len(fiat), "overaligned", sum(a > 16 for a in align.values()))
    print("bytes Clang Fiat", *(sum(size for _, size in t.values()) for t in [clang, fiat]))
    print("cold ms Clang Fiat", 1000 * (middle - start), 1000 * (end - middle))
    for phase in PHASES:
        offsets, total = layout(fiat, clang, align, phase)
        data = "".join(f"{i}\n" for i in offsets.values()).encode()
        out = root / f"fiat-{phase}.o"
        run(*compiler, out, env=env, input=data, stderr=-1)
        if bodies(out, symbols(out)) != original:
            raise ValueError("Fiat function body changed")
        for j, obj in enumerate((c, out)):
            commands = [f"SECTIONS {{ .codec {BASE} : {{ FILL(0xcccccccc)"]
            if j:
                commands.append(f"*{obj.name}(.text)")
            else:
                for name, off in offsets.items():
                    commands.append(f". = {BASE+off}; *{obj.name}(.text.{name})")
            commands.extend([f". = {BASE+total};", "} } INSERT AFTER .text;"])
            script = root / "entries.ld"
            script.write_text("\n".join(commands) + "\n")
            exe = root / f"app-{phase}-{j}"
            run(*link, obj, "-Wl,-T," + str(script), "-o", exe)
            placed = symbols(exe, fiat)
            expected = {
                name: (BASE + off, (fiat if j else clang)[name][1]) for name, off in offsets.items()
            }
            if placed != expected:
                raise ValueError(
                    "mismatched linked symbol",
                    next(name for name in expected if placed.get(name) != expected[name]),
                )
    print("entry points verified")


def measure(root, data, seed, trials, log):
    payload = data.read_bytes()
    if len(payload) != 262144:
        raise ValueError("expected 256 KiB")
    bins = {(p, j): root / f"app-{p}-{j}" for p in PHASES for j in (0, 1)}
    if len({run(exe, input=payload) for exe in bins.values()}) != 1:
        raise ValueError("output mismatch")
    rng = random.Random(seed)
    with log.open("w") as dst:
        for i in range(trials):
            if i % 2 == 0:
                order = [(p, rng.randrange(2)) for p in rng.sample(PHASES, 4)]
            else:
                order = [(p, 1 - j) for p, j in reversed(order)]
            for p, j in order:
                row = {
                    k: list(map(float, run(bins[p, k], "1", input=payload).split()))
                    for k in (j, 1 - j)
                }
                if any(len(times) != 3 or min(times) <= 0 for times in row.values()):
                    raise ValueError(row)
                print("sample", i, p, row, file=dst, flush=True)
    report(log, 1, 0, True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("bc", type=Path)
    parser.add_argument("include", type=Path, nargs=3)
    parser.add_argument("--compiler", default="build/llvm-placement")
    parser.add_argument(
        "--options",
        type=shlex.split,
        default="--loop-spills --chain-blocks --split-guards --delay-reads --bitstream",
    )
    parser.add_argument("--input", action="append", type=Path, default=[])
    parser.add_argument("--trials", type=int, default=48)
    parser.add_argument("--seed", type=int, default=204)
    args = parser.parse_args()
    if args.trials < 2 or args.trials % 2:
        parser.error("expected a positive even trial count")
    build(args.directory, args.bc, args.include, args.compiler, args.options)
    for j, path in enumerate(args.input):
        print("input", path)
        measure(args.directory, path, args.seed + j, args.trials, args.directory / f"times-{j}")
