"""Differential test for scan projections and flag lifetimes in scalar loops."""

import argparse
from pathlib import Path
import random
import re
import subprocess as sp

from bit_loops import COUNT, CASES, driver, run


def function(seed, number):
    rng = random.Random(seed * COUNT + number)
    width = rng.choice((32, 64))
    bits = rng.choice((8, 16, 32))
    word = f"i{width}"
    op = rng.choice(("and", "or", "xor"))
    pred = rng.choice(("eq", "ne"))
    mask = rng.choice((1, 3, 7, 31, 63, 127))
    rhs = rng.choice((str(mask), "%b"))
    code = [
        f"define i64 @kernel{number}(ptr %base, i64 %x, i64 %y) #0 {{",
        "entry:",
        "  br label %head",
        "head:",
        "  %i = phi i64 [0, %entry], [%next, %join]",
        "  %v = phi i64 [%x, %entry], [%step, %join]",
        "  %q = phi i64 [%y, %entry], [%arg, %join]",
        f"  %nz = or i64 %v, {1 << rng.randrange(64)}",
        "  %ct = call i64 @llvm.cttz.i64(i64 %nz, i1 true)",
        f"  %small = trunc i64 %ct to i{bits}",
    ]
    if width == bits:
        a = "%small"
    else:
        code.append(f"  %a = zext i{bits} %small to {word}")
        a = "%a"
    if width == 32:
        code.extend(["  %b = trunc i64 %q to i32", "  %src = trunc i64 %v to i32"])
    else:
        code.extend(["  %b = add i64 %q, 0", "  %src = add i64 %v, 0"])
    code += [f"  %sum = add {word} %src, {a}", f"  %value = {op} {word} %sum, {rhs}"]
    if width == 32:
        code.append("  %wide = zext i32 %value to i64")
    wide = "%wide" if width == 32 else "%value"
    # Preserve the 512 byte buffer bound for all operations and counts.
    if op == "and" and rhs != "%b":
        idx = wide
    else:
        code.append(f"  %idx = and i64 {wide}, 127")
        idx = "%idx"
    code += [
        f"  %p = getelementptr i32, ptr %base, i64 {idx}",
        "  %data = load i32, ptr %p, align 4",
    ]
    value = "%value"
    if rng.randrange(3) == 0:
        # An intervening arithmetic instruction can replace the original flags.
        code.append("  %edit = sub i32 %data, 1")
        data = "%edit"
    else:
        data = "%data"
    code += [
        f"  %test = icmp {pred} {word} {value}, 0",
        "  br i1 %test, label %write, label %join",
        "write:",
        f"  %stored = xor i32 {data}, -1",
        f"  store i32 %stored, ptr {'%p' if number % 2 else '%base'}, align 4",
        "  br label %join",
        "join:",
        f"  %chosen = phi i32 [{data}, %head], [%stored, %write]",
        "  %delta = zext i32 %chosen to i64",
        f"  %arg = xor i64 {wide}, %delta",
        "  %step = add i64 %arg, %q",
        "  %next = add i64 %i, 1",
        f"  %more = icmp ult i64 %next, {rng.randint(3, 12)}",
        f"  %bottom = {rng.choice(('and', 'or', 'xor'))} i64 %arg, %step",
        "  %live = icmp ne i64 %bottom, 0",
        "  %again = select i1 %live, i1 %more, i1 false",
        "  br i1 %again, label %head, label %exit",
        "exit:",
        "  %ret = xor i64 %bottom, %step",
        "  ret i64 %ret",
        "}",
    ]
    return "\n".join(code)


def check(root, compiler, seeds, flags):
    root.mkdir(parents=True, exist_ok=False)
    (root / "driver.c").write_text(driver())
    run("clang", "-O2", "-c", root / "driver.c", "-o", root / "driver.o")
    ll, bc, obj, exe = [root / f"case.{ext}" for ext in ("ll", "bc", "o", "exe")]

    def execute():
        run("clang", "-no-pie", "-fuse-ld=lld", root / "driver.o", obj, "-o", exe)
        data = run(exe)
        if len(data) != COUNT * CASES * 65 * 8:
            raise ValueError("incomplete run")
        return data

    total = {}
    for seed in seeds:
        text = [
            'target triple = "x86_64-pc-linux-gnu"',
            "declare i64 @llvm.cttz.i64(i64, i1 immarg)",
        ]
        text.extend(function(seed, j) for j in range(COUNT))
        text.append('attributes #0 = { "target-features"="+bmi2" }')
        ll.write_text("\n".join(text) + "\n")
        run("llvm-as", ll, "-o", bc)
        run("clang", "-O2", "-Xclang", "-disable-llvm-passes", "-c", bc, "-o", obj)
        expected = execute()
        log = sp.check_output(
            [compiler, *flags, "tools/llvm_covers.json", bc, obj], stderr=sp.STDOUT, text=True
        )
        for num, name in re.findall(
            r"(\d+) (live flags|scan aliases|fall pads|fused branches)", log
        ):
            total[name] = total.get(name, 0) + int(num)
        actual = execute()
        if actual != expected:
            j = next(i for i, (x, y) in enumerate(zip(actual, expected)) if x != y)
            raise ValueError((seed, divmod(j // 520, CASES), j % 520))
    print(len(seeds) * COUNT * CASES, "matched", total)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("--compiler", default="build/llvm-object")
    p.add_argument("--seed", type=int, default=215)
    p.add_argument("--trials", type=int, default=32)
    args = p.parse_args()
    if args.trials < 1:
        p.error("positive trial count required")
    check(
        args.directory,
        args.compiler,
        range(args.seed, args.seed + args.trials),
        ["--loop-spills", "--chain-blocks", "--split-guards", "--delay-reads", "--bitstream"],
    )
