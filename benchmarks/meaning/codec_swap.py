"""Swap five codec functions with fixed addresses and time each direction."""

import argparse
from collections import defaultdict
from pathlib import Path
import random
import re
from statistics import median

from placement import run
from sqlite_swap import CC, symbols

HOT = ("HIST_count_parallel_wksp", "ZSTD_buildSequencesStatistics",
       "ZSTD_decompressSequences", "ZSTD_encodeSequences", "ZSTD_compressBlock_doubleFast")
CASES = ("control", *HOT, "all")
DRIVER = """
#define main combined
#include "codec.c"
#undef main
int main(int argc, char **argv) {
  if (argc < 2)
    return combined(argc, argv);
  uint32_t seed = 42;
  for (int k = 0; k < 3; k++)
    for (int j = 0; j < N; j++) {
      seed = 1664525u * seed + 1013904223u;
      input[j] = j % 53 == 0 ? seed >> 24 : j % 127;
    }
  if (argc > 2 && fread(input, 1, N, stdin) != N)
    return 1;
  roundtrip(2, N, 0);
  int runs = atoi(argv[1]);
  if (!runs) {
    roundtrip(2, N, 1);
    return ferror(stdout);
  }
  phases(2, runs);
  return 0;
}
"""


def parts(root, bc, include, chained=False, spills=False):
    driver = root / "one.c"
    driver.write_text(DRIVER)
    run(*CC, "-Ibenchmarks/meaning", "-DPAIR_CODECS", "-DSLIDE_WINDOW",
        *["-I"+str(p) for p in include], "-c", driver, "-o", root/"driver.o")
    clang = ["clang", "-O2", "-Xclang", "-disable-llvm-passes", "-c"]
    run(*clang, bc, "-o", root/"ref.o")
    run(*CC, "-fuse-ld=lld", root/"driver.o", root/"ref.o", "-o", root/"ref")
    # The ELF boundary requires the C ABI. Convert direct fastcc definitions
    # and calls together before extraction. Reject any unexpected spelling.
    ir = run("llvm-dis", bc, "-o", "-")
    ir = re.sub(rb"(?m)^((?:define|declare|  [^\n\"]*?\bcall) [^\n\"]*?)\bfastcc ", rb"\1", ir)
    if b" fastcc " in ir:
        raise ValueError("unhandled fastcc use")
    run("llvm-as", "-o", root/"base.bc", input=ir)
    for name in (*HOT, "rest"):
        part = root/(name+".bc")
        flags = ["--func="+name] if name != "rest" else ["--delete", *["--func="+n for n in HOT]]
        run("llvm-extract", *flags, root/"base.bc", "-o", part)
        fiat, ref = [root/(b+name+".o") for b in "fc"]
        run("build/llvm-object", *(["--loop-spills"] if spills else []),
            *(["--chain-blocks", "--split-guards"] if chained or spills else []),
            "--delay-reads", "--bitstream", "tools/llvm_covers.json", part, fiat)
        run(*clang, part, "-o", ref)
        if name != "rest":
            for b, obj in zip("fc", [fiat, ref]):
                run("llvm-objcopy", "--redefine-sym", f"{name}={b}{name}", obj)


def invoke(exe, data, reps):
    return run(exe, str(reps), *(["source"] if data is not None else []), input=data)


def link(root, layout, base, full, streams):
    bodies = [root/(b+n+".o") for n in HOT for b in layout]
    alt = "c" if base == "f" else "f"
    fixed = None
    for case in CASES:
        targets = {n: (alt if case in (n, "all") else base) + n for n in HOT}
        flags = [f"-Wl,--defsym={n}={target}" for n, target in targets.items()]
        exe = root/f"{layout}-{base}-{case}"
        run(*CC, "-fuse-ld=lld", root/"driver.o", root/(base+"rest.o"), *bodies, *flags, "-o", exe)
        table = symbols(exe)
        for n, target in targets.items():
            if table.pop(n)[0] != table[target][0]:
                raise ValueError(f"incorrect binding for {n} in {exe}")
        if fixed is None:
            fixed = table
        if fixed != table:
            raise ValueError(f"layout changed in {exe}")
        if run(exe) != full or any(invoke(exe, data, 0) != result for data, result in streams):
            raise ValueError(f"codec mismatch in {exe}")


def measure(root, payload, trials, seed):
    groups = [(layout, base, i) for layout in ("fc", "cf") for base in "fc" for i in range(len(payload))]
    rng = random.Random(seed)
    with (root/"samples.txt").open("w") as out:
        for trial in range(trials):
            if trial % 2 == 0:
                rng.shuffle(groups)
                orders = [(g, rng.sample(CASES, len(CASES))) for g in groups]
            else:
                orders = [(g, order[::-1]) for g, order in reversed(orders)]
            for (layout, base, i), order in orders:
                for case in order:
                    exe = root/f"{layout}-{base}-{case}"
                    enc, dec = invoke(exe, payload[i], 48).decode().split()
                    print(trial, layout, base, i, case, enc, dec, file=out, flush=True)


def report(path):
    rows = defaultdict(dict)
    for line in path.read_text().splitlines():
        t, layout, base, i, case, enc, dec = line.split()
        rows[int(t), layout, base, int(i)][case] = float(enc), float(dec), float(enc)+float(dec)
    trials = max(k[0] for k in rows) + 1
    if trials % 2:
        raise ValueError("need full forward/reverse pairs")
    print("input base layout case encode decode sum")
    for i in sorted({k[3] for k in rows}):
        for base in "fc":
            for layout in ("fc", "cf"):
                for case in CASES[1:]:
                    pairs = []
                    for t in range(0, trials, 2):
                        a, b = [rows[j, layout, base, i] for j in (t, t+1)]
                        pairs.append([(a[case][k]*b[case][k]/a["control"][k]/b["control"][k])**0.5
                                      for k in range(3)])
                    print(i, base, layout, case, *[round(median(x), 4) for x in zip(*pairs)])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("bc", type=Path)
    parser.add_argument("source", type=Path)
    parser.add_argument("include", type=Path, nargs=3)
    parser.add_argument("--chained", action="store_true", help="enable block chaining and split guards")
    parser.add_argument("--loop-spills", action="store_true",
                        help="enable R154 spill allocation and --chained")
    parser.add_argument("--extra", type=Path, action="append", default=[],
                        help="additional 256 KiB input in report order, repeatable")
    parser.add_argument("--seed", type=int, default=135)
    parser.add_argument("--trials", type=int, default=64)
    args = parser.parse_args()
    if args.trials <= 0 or args.trials % 2:
        parser.error("need a positive even trial count")
    payload = [None, args.source.read_bytes(), *(p.read_bytes() for p in args.extra)]
    if any(len(v) != 262144 for v in payload[1:]):
        parser.error("expected 256 KiB")
    args.root.mkdir(parents=True, exist_ok=True)
    parts(args.root, args.bc, args.include, args.chained, args.loop_spills)
    ref = args.root/"ref"
    full = run(ref)
    streams = [(data, invoke(ref, data, 0)) for data in payload]
    for layout in ("fc", "cf"):
        for base in "fc":
            link(args.root, layout, base, full, streams)
    measure(args.root, payload, args.trials, args.seed)
    report(args.root/"samples.txt")
