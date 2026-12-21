"""Exercise scalar spill and shift selection on defined, high-pressure loops.

Requires clang, llvm-as and an x86-64 BMI2 machine. Build llvm-object first.
Generate a module of independent functions per seed and retain the last IR.
"""

import argparse
from pathlib import Path
import random
import re
import subprocess as sp

COUNT = 24
CASES = 128


def function(seed, index, extended=False):
    rng = random.Random(seed)
    width = rng.randint(8, 25)
    code = [f"define i64 @kernel{index}(ptr %base, i64 %x, i64 %y) #0 {{", "entry:"]

    def emit(op):
        name = f"%t{len(code)}"
        code.append(f"  {name} = {op}")
        return name

    def simple(a, b):
        op = rng.choice(["add", "sub", "xor", "or", "mul", "and"])
        return emit(f"{op} i64 {a}, {b}")

    def ptr(a):
        idx = emit(f"and i64 {a}, 63")
        return emit(f"getelementptr i64, ptr %base, i64 {idx}")

    init = [simple(rng.choice(["%x", "%y"]), rng.getrandbits(64)) for _ in range(width)]
    code.extend(["  br label %loop", "loop:", "  %k = phi i64 [0,%entry], [%next,%loop]"])
    active = [f"%v{j}" for j in range(width)]
    for j in range(width):
        code.append(f"  %v{j} = phi i64 [{init[j]},%entry], [%new{j},%loop]")

    # The shift count is always within the operand width.
    def shift(a, b):
        w = rng.choice([32, 64])
        if w == 32:
            a = emit(f"trunc i64 {a} to i32")
            b = emit(f"trunc i64 {b} to i32")
        count = emit(f"and i{w} {b}, {w-1}")
        op = rng.choice(["lshr", "ashr", "shl", "mask"])
        if op == "mask":
            power = emit(f"shl i{w} 1, {count}")
            mask = emit(f"sub i{w} {power}, 1")
            val = emit(f"and i{w} {a}, {mask}")
        else:
            val = emit(f"{op} i{w} {a}, {count}")
        return emit(f"zext i32 {val} to i64") if w == 32 else val

    for _ in range(rng.randint(24, 64)):
        j, k = rng.sample(range(width), 2)
        a, b = active[j], active[k]
        kind = rng.randrange(14 if extended else 9)
        if kind < 3:
            val = shift(a, b)
        elif kind == 3:
            w = rng.choice([8, 16, 32])
            x = emit(f"trunc i64 {a} to i{w}")
            val = emit(f'{rng.choice(["zext","sext"])} i{w} {x} to i64')
        elif kind == 4:
            cond = emit(f"icmp ult i64 {a}, {b}")
            val = emit(f"select i1 {cond}, i64 {a}, i64 {b}")
        elif kind == 5:
            loaded = emit(f"load i64, ptr {ptr(a)}, align 8")
            val = simple(loaded, b)
        elif kind == 6:
            code.append(f"  store i64 {a}, ptr {ptr(b)}, align 8")
            val = simple(a, rng.getrandbits(64))
        elif extended and kind == 7:
            val = simple(a, rng.choice([-128, -1, 2, 7, 127, 128, 255, 65535, 2**31]))
        elif extended and kind == 8:
            op = rng.choice(["shl", "ashr", "lshr"])
            val = emit(f"{op} i64 {a}, {rng.randint(0,63)}")
        elif kind in (9, 10, 11):
            # At most 31 * 16 + 4 bytes into a 512-byte initialized buffer.
            w = rng.choice([8, 16, 32])
            stride = rng.choice([1, 2, 3, 4, 5, 8, 12, 16])
            idx = emit(f"and i64 {b}, {rng.choice([7,15,31])}")
            iw = rng.choice([32, 64])
            if iw == 32:
                idx = emit(f"trunc i64 {idx} to i32")
            addr = emit(f"getelementptr [{stride} x i8], ptr %base, i{iw} {idx}")
            if kind == 9:
                t = emit(f"trunc i64 {a} to i{w}")
                code.append(f"  store i{w} {t}, ptr {addr}, align 1")
                val = simple(a, b)
            else:
                t = emit(f"load i{w}, ptr {addr}, align 1")
                val = emit(f'{rng.choice(["zext","sext"])} i{w} {t} to i64')
        else:
            val = simple(a, b)
        active[j] = val
    # Preserve the state through the backedge. Observe the entire writable
    # buffer separately in the driver so no store can escape comparison.
    rng.shuffle(active)
    for j, val in enumerate(active):
        code.append(f"  %new{j} = xor i64 {val}, %k")
    code.extend(
        [
            "  %next = add i64 %k, 1",
            f"  %go = icmp ult i64 %next, {rng.randint(2,9)}",
            "  br i1 %go, label %loop, label %exit",
            "exit:",
        ]
    )
    result = "%new0"
    for j in range(1, width):
        result = emit(f"add i64 {result}, %new{j}")
    return "\n".join(code + [f"  ret i64 {result}", "}"])


def driver():
    names = [f"kernel{i}" for i in range(COUNT)]
    return (
        """#include <stdio.h>
#include <stdint.h>
typedef uint64_t U;
"""
        + "".join(f"extern U {name}(U*, U, U);\n" for name in names)
        + "U (*functions[])(U*,U,U)={"
        + ",".join(names)
        + "};\n"
        + """
static U step(U x){return x*6364136223846793005ULL+1442695040888963407ULL;}
int main(void) {
 U data[65], seed=42;
 for (unsigned int k=0;k<sizeof functions/sizeof functions[0];++k) {
  for(unsigned int i=0;i<"""
        + str(CASES)
        + """;++i){
    for(int j=0;j<64;++j)data[j]=seed=step(seed);
    U x=i==0?0:i==1?~(U)0:seed;
    data[64]=functions[k](data,x,(step(seed)&~63ULL)|(i&63));
    if(fwrite(data,sizeof data,1,stdout)!=1)return 1;
  }
 }
 return 0;
}
"""
    )


def run(*args):
    return sp.check_output(args, timeout=90)


def test(root, compiler, seeds, variants, extended=False, optimize=None):
    counts = [[0, 0, 0] for _ in variants]
    root.mkdir(parents=True, exist_ok=False)
    ll = root / "test.ll"
    bc = root / "test.bc"
    obj = root / "test.o"
    exe = root / "test"
    (root / "driver.c").write_text(driver())
    run("clang", "-O2", "-c", root / "driver.c", "-o", root / "driver.o")

    def execute():
        run("clang", "-fuse-ld=lld", "-no-pie", root / "driver.o", obj, "-o", exe)
        return run(exe)

    for seed in seeds:
        text = ['target triple = "x86_64-pc-linux-gnu"']
        text.extend(function(seed * COUNT + i, i, extended) for i in range(COUNT))
        text.append('attributes #0 = { "target-features"="+bmi2" }')
        if optimize == "Os":
            text[-1] = text[-1].replace("{ ", "{ optsize ")
        ll.write_text("\n".join(text) + "\n")
        if optimize:
            run(
                "opt",
                "-O2" if optimize == "Os" else "-" + optimize,
                "-disable-loop-unrolling",
                "-vectorize-loops=false",
                "-vectorize-slp=false",
                ll,
                "-o",
                bc,
            )
        else:
            run("llvm-as", ll, "-o", bc)
        run(
            "clang",
            "-O2",
            "-Wno-override-module",
            "-Xclang",
            "-disable-llvm-passes",
            "-c",
            bc,
            "-o",
            obj,
        )
        expected = execute()

        if len(expected) != 65 * 8 * COUNT * CASES:
            raise ValueError("incomplete output from Clang")
        for options, stats in zip(variants, counts):
            job = sp.run(
                [compiler, *options.split(), "tools/llvm_covers.json", bc, obj],
                stderr=sp.PIPE,
                text=True,
                timeout=90,
            )
            if job.returncode:
                raise ValueError((ll, seed, options, job.stderr))
            for i, label in enumerate(("joined slots", "bit shifts", "temporary ranges")):
                if match := re.search(r"(\d+) " + label + r"\b", job.stderr):
                    stats[i] += int(match[1])
            got = execute()
            if got != expected:
                index = next(
                    (i // 8 for i, (a, b) in enumerate(zip(got, expected)) if a != b),
                    min(len(got), len(expected)) // 8,
                )
                case, word = divmod(index, 65)
                kernel, arg = divmod(case, CASES)
                raise ValueError(
                    (ll, seed, options, "kernel", kernel, "input", arg, "output word", word)
                )
    for options, (joined, shifts, ranges) in zip(variants, counts):
        print(
            options,
            COUNT * CASES * len(seeds),
            "matched",
            joined,
            "joined slots",
            shifts,
            "bit shifts",
            ranges,
            "temporary ranges",
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--compiler", type=Path, default=Path("build/llvm-object"))
    parser.add_argument(
        "--options",
        action="append",
        help="Space-separated flags for one variant. Repeat to compare.",
    )
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--trials", type=int, default=16)
    parser.add_argument(
        "--extended",
        action="store_true",
        help="Include narrow unaligned memory, varied strides, immediate arithmetic and shifts",
    )
    parser.add_argument(
        "--optimize",
        choices=["O1", "O2", "Os"],
        help="Optimize each module once with opt before compiling with both backends",
    )
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("expected positive trial count")
    test(
        args.directory,
        args.compiler,
        range(args.seed, args.seed + args.trials),
        args.options
        or ["--bitstream", "--loop-spills --chain-blocks --split-guards --delay-reads --bitstream"],
        extended=args.extended,
        optimize=args.optimize,
    )
