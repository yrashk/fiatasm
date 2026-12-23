"""Generate defined loops with permutations of spilled phi inputs.

Requires native x86-64 Linux, Clang, lld and llvm-as. Build llvm-object
first. On a mismatch the seed and IR path identify the reproducer.
"""

import argparse
import random
import re
import subprocess as sp
from pathlib import Path


def emit(seed, size, count):
    rng = random.Random(seed)
    f = [
        f"define i64 @case{count}(i64 %x, i64 %y) {{",
        "entry:",
        "  %a = alloca [32 x i64], align 8",
    ]
    # Keep every load initialized and every array subscript in bounds.
    v = ["%x", "%y"]

    def line(stmt):
        x = f"%t{len(f)}"
        f.append(f"  {x} = {stmt}")
        return x

    def op(a, b):
        return line(rng.choice(("xor", "add", "sub", "mul")) + f" i64 {a}, {b}")

    def stretch(a):
        w = rng.choice((8, 16, 32))
        x = line(f"trunc i64 {a} to i{w}")
        return line(rng.choice(("sext", "zext")) + f" i{w} {x} to i64")

    vals = [op(rng.choice(v), rng.getrandbits(64)) for i in range(size)]
    f += ["  br label %loop", "loop:", "  %k = phi i64 [0, %entry], [%next, %join]"]
    # Use independent permutations on the arms and on the backedge.
    rec = rng.sample(range(size), size)
    for i in range(size):
        f.append(f"  %r{i} = phi i64 [{vals[i]}, %entry], [%p{rec[i]}, %join]")
    r = [f"%r{i}" for i in range(size)]
    a = op(rng.choice(r), "%k")
    pos = line(f"and i64 {a}, 31")
    ptr = line(f"getelementptr i64, ptr %a, i64 {pos}")
    f.append(f"  store i64 {a}, ptr {ptr}, align 8")
    b = stretch(rng.choice(r))
    limit = rng.choice((2, 3, 4, 5))
    j = line(f"and i64 {b}, 7")
    f.append(
        f"  switch i64 {j}, label %b0 [ "
        + " ".join(f"i64 {i}, label %b{i}" for i in range(1, limit))
        + " ]"
    )
    incoming = []
    for k in range(limit):
        f.append(f"b{k}:")
        choice = rng.sample(r, len(r))
        if rng.randrange(3) == 0:
            f.append(f"  store i64 {choice[0]}, ptr {ptr}, align 8")
        t = line(f"load i64, ptr {ptr}, align 8")
        for i in range(min(size, rng.randrange(4, 16))):
            c = stretch(choice[i])
            if i == 3 and rng.randrange(2):
                t = line(f"call i64 @mix64(i64 {t}, i64 {c})")
            elif rng.randrange(4) == 1:
                flag = line(f"icmp ult i64 {c}, {t}")
                t = line(f"select i1 {flag}, i64 {c}, i64 {t}")
            else:
                t = op(t, c)
            choice[i] = t
        incoming.append(choice)
        f.append("  br label %join")
    f.append("join:")
    for i in range(size):
        f.append(
            f"  %p{i} = phi i64 "
            + ", ".join(f"[{entry[i]}, %b{k}]" for k, entry in enumerate(incoming))
        )
    f += [
        "  %next = add i64 %k, 1",
        f"  %again = icmp ult i64 %next, {rng.randrange(2,13)}",
        "  br i1 %again, label %loop, label %exit",
        "exit:",
    ]
    acc = line(f"load i64, ptr {ptr}, align 8")
    for i in rng.sample(range(size), size):
        acc = op(acc, f"%p{i}")
    f.extend([f"  ret i64 {acc}", "}"])
    return "\n".join(f) + "\n"


DRIVER = """#include <stdint.h>
#include <stdio.h>
typedef uint64_t W;
W mix64(W a, W b) { return (a * 313 + 0x78934671235ull) ^ (b >> 9); }
"""
CASES = 12
DRIVER += "\n".join(f"extern W case{i}(W, W);" for i in range(CASES))
DRIVER += "\nW (*const test[])(W,W)={" + ",".join(f"case{i}" for i in range(CASES)) + "};\n"
DRIVER += """
int main(void){
  W x = 0, y = ~x;
  for (unsigned i = 0; i < sizeof test / sizeof *test; i++)
    for (unsigned k = 0; k < 192; k++) {
      W z = test[i](x, y);
      fwrite(&z, 8, 1, stdout);
      x = (x + 0x123456789abcdef1ull) * 16807u;
      y = (y * 31337u) ^ (x >> 15);
    }
}
"""


def run(*args):
    return sp.run(args, check=True, stdout=sp.PIPE, timeout=120).stdout


def link_and_run(root, obj):
    exe = root / "run"
    run("clang", "-fuse-ld=lld", "-no-pie", root / "driver.o", obj, "-o", exe)
    return run(exe.resolve())


def module(seed):
    src = 'target triple = "x86_64-unknown-linux-gnu"\ndeclare i64 @mix64(i64,i64)\n'
    rng = random.Random(seed)
    sizes = [rng.choice((12, 16, 21, 24, 29, 32, 36, 48)) for _ in range(CASES)]
    if seed % 8 == 0:
        # More simultaneously live words than four 64-slot banks hold.
        sizes[-1] = 282
    return src + "".join(emit(seed * 100 + i, k, i) for i, k in enumerate(sizes))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--trials", type=int, default=16)
    parser.add_argument("--compiler", type=Path, default=Path("build/llvm-object"))
    parser.add_argument(
        "--options", action="append", help="Space-separated emitter flags. Repeat to compare modes."
    )
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("expected positive trial count")
    root = args.directory
    root.mkdir(parents=True, exist_ok=False)
    (root / "driver.c").write_text(DRIVER)
    run("clang", "-O2", "-c", root / "driver.c", "-o", root / "driver.o")
    options = args.options or ["--loop-spills", "--loop-spills --chain-blocks"]
    counts = [[0, 0] for _ in options]
    path = root / "sample.ll"
    bc = root / "sample.bc"
    for seed in range(args.seed, args.seed + args.trials):
        path.write_text(module(seed))
        run("llvm-as", path, "-o", bc)
        run(
            "clang",
            "-O2",
            "-Wno-override-module",
            "-Xclang",
            "-disable-llvm-passes",
            "-c",
            bc,
            "-o",
            root / "oracle.o",
        )
        expected = link_and_run(root, root / "oracle.o")
        if len(expected) != 8 * CASES * 192:
            raise ValueError("incomplete oracle output")
        for flags, stats in zip(options, counts):
            obj = root / "try.o"
            result = sp.run(
                [args.compiler, *flags.split(), "tools/llvm_covers.json", bc, obj],
                stderr=sp.PIPE,
                text=True,
                timeout=120,
            )
            if result.returncode:
                raise ValueError((seed, flags, result.stderr))
            for j, field in enumerate(("joined slots", "prefix reads")):
                if match := re.search(r"(\d+) " + field, result.stderr):
                    stats[j] += int(match[1])
            got = link_and_run(root, obj)
            if got != expected:
                index = next(
                    (i // 8 for i, (x, y) in enumerate(zip(got, expected)) if x != y), len(got) // 8
                )
                raise ValueError((path, seed, flags, "case", index // 192, "input", index % 192))
    for flags, (joins, reads) in zip(options, counts):
        print(
            flags,
            args.trials * CASES * 192,
            "matched",
            joins,
            "joined slots",
            reads,
            "prefix reads",
        )


if __name__ == "__main__":
    main()
