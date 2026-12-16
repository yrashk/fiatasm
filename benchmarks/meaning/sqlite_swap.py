"""Compare SQLite function bodies with both alternatives linked at fixed addresses."""

import csv
from pathlib import Path
import random
from statistics import median, quantiles
import subprocess as sp
from time import perf_counter

# Chosen from R67's native samples before timing any replacements.
HOT = ("sqlite3VdbeExec", "sqlite3BtreeIndexMoveto", "sqlite3BtreeTableMoveto",
       "checkTreePage", "sqlite3VdbeRecordCompareWithSkip", "sqlite3_str_vappendf",
       "sqlite3BtreeInsert")
CASES = ("control", *HOT, "all")
CC = ["clang", "-O2", "-static", "-fno-pic"]


def compile_parts(root, source):
    sp.run([*CC, "-I" + str(source), "-c", "benchmarks/meaning/sqlite.c",
            "-o", root / "driver.o"], check=True)
    for name in (*HOT, "rest"):
        src = root / (name + ".bc")
        options = ["--func=" + name] if name != "rest" else [
            "--delete", *["--func=" + n for n in HOT]]
        sp.run(["llvm-extract", root / "base.bc", *options, "-o", src], check=True)
        for backend in "fc":
            obj = root / (backend + name + ".o")
            if backend == "f":
                sp.run(["build/llvm-object", "tools/llvm_covers.json", src, obj], check=True)
            else:
                sp.run([*CC, "-Xclang", "-disable-llvm-passes", "-c", src, "-o", obj], check=True)
            if name != "rest":
                sp.run(["llvm-objcopy", "--redefine-sym", name + "=" + backend + name, obj],
                       check=True)


def symbols(exe):
    table = sp.check_output(["llvm-nm", "--defined-only", "-S", exe], text=True)
    return {row[3]: (int(row[0], 16), int(row[1], 16))
            for row in map(str.split, table.splitlines()) if len(row) == 4 and row[2] in ("T", "t")}


def link_group(root, layout, base, expected):
    # Both bodies remain present. Only the seven public linker aliases vary.
    # Check the final addresses including the functions outside the experiment.
    cases = CASES
    if layout == "copy":
        # Relink the same object at two addresses. Only dispatch moves.
        cases = ("control", HOT[0])
        original = root / (base + HOT[0] + ".o")
        copy = root / ("copy" + base + ".o")
        sp.run(["llvm-objcopy", "--redefine-sym", base + HOT[0] + "=copy" + HOT[0],
                original, copy], check=True)
        bodies = [original, copy, *[root / (base + n + ".o") for n in HOT[1:]]]
    else:
        bodies = [root / (b + n + ".o") for n in HOT for b in layout]
    other = "c" if base == "f" else "f"
    exes = {}
    if layout == "copy":
        other = "copy"
    for case in cases:
        choices = {n: (other if case in ("all", n) else base) + n for n in HOT}
        flags = [f"-Wl,--defsym={n}={target}" for n, target in choices.items()]
        exe = root / f"{layout}-{base}-{case}"
        sp.run([*CC, "-fuse-ld=lld", root / "driver.o", root / (base + "rest.o"),
                *bodies, *flags, "-o", exe], check=True)
        text = symbols(exe)
        for n, target in choices.items():
            if text.pop(n)[0] != text[target][0]:
                raise ValueError(f"{exe.name}: wrong binding for {n}")
        if case == "control":
            fixed = text
            if layout == "fc" and base == "f":
                for n in HOT:
                    print(n, "bytes Fiat / Clang", text["f" + n][1], text["c" + n][1])
        elif fixed != text:
            raise ValueError(f"{exe.name}: function layout changed")
        if sp.check_output([exe, "1"], timeout=90) != expected:
            raise ValueError(f"{exe.name}: SQL mismatch")
        exes[case] = exe
    return exes


def run(root, source, expected, report):
    compile_parts(root, source)
    groups = [(layout, base) for layout in ("fc", "cf", "copy") for base in "fc"]
    exes = {g: link_group(root, *g, expected) for g in groups}
    samples = {g: {case: [] for case in exes[g]} for g in groups}
    rng = random.Random(68)
    with Path(report).open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(("trial", "layout", "base", "swap", "ms_per_database"))
        for trial in range(18):
            order = groups.copy()
            rng.shuffle(order)
            for g in order:
                cases = list(exes[g])
                rng.shuffle(cases)
                for case in cases:
                    start = perf_counter()
                    out = sp.check_output([exes[g][case], "10"], timeout=90)
                    ms = 100 * (perf_counter() - start)
                    if out != expected * 10:
                        raise ValueError(f"{g} {case}: repeated SQL mismatch")
                    samples[g][case].append(ms)
                    writer.writerow((trial, *g, case, ms))
            stream.flush()
    for g, times in samples.items():
        control = times["control"]
        print(*g, "control ms", round(median(control), 3))
        for case in list(times)[1:]:
            ratios = [a / b for a, b in zip(times[case], control, strict=True)]
            print(*g, case, "paired quartiles", [round(v, 4) for v in quantiles(ratios)])
