"""Paired x86-64 entry placement experiment. See R124 for input preparation."""

import argparse
import random
import subprocess as sp
import time
from pathlib import Path
from statistics import median, quantiles


def run(*cmd, **kw):
    return sp.check_output(cmd, timeout=120, **kw)


def symbols(path, wanted=None):
    result = {}
    for line in run("llvm-nm", "-nS", path).decode().splitlines():
        row = line.split()
        if len(row) == 4 and row[2] in ("T", "t"):
            addr, size, _, name = row
            if wanted is not None and name not in wanted:
                continue
            if name in result:
                raise ValueError(f"ambiguous symbol {name}")
            result[name] = int(addr, 16), int(size, 16)
    return result


def bodies(obj, table):
    raw = obj.with_suffix(".text")
    run("llvm-objcopy", "--dump-section", f".text={raw}", obj, "/dev/null")
    data = raw.read_bytes()
    return {k: data[a:a+n] for k, (a, n) in table.items()}


def plan(tables, phase):
    offsets = {}
    cursor = phase
    for name in tables[0]:
        offsets[name] = cursor
        cursor += (max(t[name][1] for t in tables) + 15) & ~15
    return offsets


def build(args):
    sqlite = args.kind == "sqlite"
    link = ["clang", "--target=x86_64-linux-gnu", "-O2", "-static", "-fuse-ld=lld",
            "-I" + str(args.include)]
    if sqlite:
        link += ["-fno-pic"]
    driver = "benchmarks/meaning/" + ("sqlite.c" if sqlite else "codec.c")
    tables, originals = [], []
    binaries = {}
    expected = None
    for phase in ("natural", 0, 16, 32, 48):
        shift = 0
        if phase != "natural" and args.match_end:
            shift = tables[0][args.match_end][1] - tables[1][args.match_end][1]
            if shift <= 0 or shift % 16:
                raise ValueError("need a positive multiple of 16 bytes saved")
        offsets = None if phase == "natural" else plan(tables, phase)
        pair = []
        for mode in range(2):
            exe = args.root / f"{args.kind}-{phase}-{mode}"
            obj = exe.with_suffix(".o")
            compiler = "build/llvm-placement" if offsets else "build/llvm-object"
            if shift and mode:
                offsets[args.match_end] += shift
            manifest = "".join(f"{x}\n" for x in offsets.values()) if offsets else ""
            run(compiler, *(["--joint=abi"] if mode else []),
                "tools/llvm_covers.json", args.bc, obj, input=manifest.encode())
            table = symbols(obj)
            body = bodies(obj, table)
            if not table or (tables and list(table) != list(tables[0])):
                raise ValueError("function set or order changed")
            if offsets is None:
                tables.append(table)
                originals.append(body)
            else:
                for name, pos in offsets.items():
                    if table[name][0] != pos or body[name] != originals[mode][name]:
                        raise ValueError(f"placement or bytes changed for {name}")
            run(*link, driver, obj, *([] if sqlite else ["-lz"]), "-o", exe)
            output = run(exe)
            if expected is None:
                expected = output
            if expected != output:
                raise ValueError(f"output differs for {exe}")
            linked = symbols(exe, table)
            pair.append([linked[k][0] - (shift if mode and k == args.match_end else 0)
                         for k in table])
            binaries[phase, mode] = exe
        mismatch = sum(a != b for a, b in zip(*pair))
        print(phase, len(pair[0]), "anchors, differing", mismatch, "first", hex(pair[0][0]))
        if offsets and (mismatch or pair[0][0] - phase != base):
            raise ValueError("linked addresses differ")
        if phase == "natural":
            base = pair[0][0]
    if args.match_end:
        # Compare two placements of the same ABI code, holding other entries fixed.
        for phase in (0, 16, 32, 48):
            prev = args.control / binaries[phase, 1].name
            now = binaries[phase, 1]
            if run(prev) != expected:
                raise ValueError("control output differs")
            control = symbols(prev, tables[1])
            current = symbols(now, tables[1])
            if any(current[k][0] != a + (shift if k == args.match_end else 0)
                   for k, (a, _) in control.items()):
                raise ValueError("control layout differs")
            obj = prev.with_suffix(".o")
            if bodies(obj, symbols(obj)) != originals[1]:
                raise ValueError("control bodies differ")
            binaries[phase, 0] = prev
        del binaries["natural", 0], binaries["natural", 1]
    return binaries


def measure(args, binaries):
    rng = random.Random(args.seed)
    phases = list(dict.fromkeys(p for p, _ in binaries))
    samples = {key: [] for key in binaries}
    for trial in range(2 * args.pairs):
        if trial % 2 == 0:
            rng.shuffle(phases)
            order = [(p, rng.randrange(2)) for p in phases]
        else:
            order = [(p, 1-m) for p, m in reversed(order)]
        for p, first in order:
            for m in (first, 1-first):
                exe = binaries[p, m]
                if args.kind == "sqlite":
                    start = time.perf_counter_ns()
                    run(exe, "3")
                    us = (time.perf_counter_ns() - start) / 3000
                else:
                    us = float(run(exe, "256", "--lz4-only"))
                samples[p, m].append(us)
                print("sample", trial, p, m, us)
    label = "shifted/abi" if args.match_end else "abi/default"
    for p, mode in binaries:
        if mode:
            continue
        a, b = (samples[p, m] for m in range(2))
        ratios = [y/x for x, y in zip(a, b)]
        lo, mid, hi = quantiles(ratios, n=4)
        print(f"{p} us {median(a):.2f} {median(b):.2f} {label} "
              f"{mid:.4f} IQR {lo:.4f} {hi:.4f} wins {sum(x < 1 for x in ratios)}/{len(a)}")


def report(args):
    """Compare phase-zero executed PCs with the linked bytes at each address."""
    from sqlite_allocation import profile, text_segment
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    for mode in range(2):
        exe = args.root / f"{args.kind}-0-{mode}"
        table = symbols(exe.with_suffix(".o"))
        counts = profile(exe.with_suffix(".call"), "sqlite3VdbeExec"
                         if args.kind == "sqlite" else "LZ4_compress_default")
        linked = symbols(exe, table)
        segments = list(text_segment(exe))
        total = 0
        rows = []
        for name, (start, size) in linked.items():
            if not counts.get(name):
                continue
            visits = counts[name]
            total += sum(visits.values())
            split = 0
            for pc, weight in visits.items():
                if not start <= pc < start + size:
                    raise ValueError(f"trace outside {name}")
                buf, i = next((buf, pc-base) for base, buf in segments
                              if base <= pc < base + len(buf))
                ins = next(md.disasm(buf[i:i+15], pc, 1))
                if ins.mnemonic.startswith("j") and pc % 32 + ins.size > 32:
                    split += weight
            pc, n = visits.most_common(1)[0]
            rows.append((sum(visits.values()), name, split, hex(pc), n))
        print("mode", mode, "instructions", total, "jumps crossing 32B", sum(r[2] for r in rows))
        for row in sorted(rows, reverse=True)[:10]:
            print(*row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=["sqlite", "lz4"])
    parser.add_argument("root", type=Path)
    parser.add_argument("bc", type=Path, nargs="?")
    parser.add_argument("include", type=Path, nargs="?")
    parser.add_argument("--pairs", type=int, default=16)
    parser.add_argument("--seed", type=int, default=124)
    parser.add_argument("--match-end", help="move one ABI function to its default end")
    parser.add_argument("--control", type=Path, help="original sweep directory")
    parser.add_argument("--report", action="store_true", help="read phase-zero Callgrind traces")
    args = parser.parse_args()
    if not args.report and not args.include:
        parser.error("supply bitcode and include directory for timing")
    if bool(args.match_end) != bool(args.control) or (
            args.control and args.control.resolve() == args.root.resolve()):
        parser.error("use --match-end with a separate --control directory")
    if args.pairs < 1:
        parser.error("need at least one pair")
    args.root.mkdir(exist_ok=True, parents=True)
    if args.report:
        report(args)
    else:
        measure(args, build(args))
