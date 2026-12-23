"""Compare generated scalar call modules to the Python interpreter on all three targets.

Run from the repository root. The seed and order fix the source text, rank
and inputs for each module. A failing process exits with its 1-based case.
"""

import random
import platform
import shutil
import subprocess as sp
import tempfile
import sys
from pathlib import Path

sys.path.insert(0, "ports/python")
from fiat.function import evaluate


def signature(ids):
    return ",".join(i + ":u64" for i in ids)


def branching(r, n):
    args = list("abcdef")
    code = ["module", f"meaning helper({signature(args[:n])}) -> u64", "v = 123"]
    for a in args[:n]:
        code += ["v = v * 137", "v = v + " + a]
    code += ["return v", "end", "---", f"meaning run({signature(args)}) -> u64"]
    for a in "ghijkl"[: r.randrange(7)]:
        code += [f"{a} = {r.choice(args)} + {r.choice(args)}"]
        args.append(a)
    for k in range(5):
        dst = r.choice(args)
        if k == 0:
            code += ["if a < b"]
        if k == 2:
            code += ["else"]
        code += [f"{dst} = call helper(" + ",".join(r.choices(args, k=n)) + ")"]
        if k == 3:
            code += ["end"]
        if r.randrange(3) == 1:
            code += [f"{dst} = {dst} / 11"]
    for a in args[1:]:
        code += ["a = a ^ " + a]
    code += ["return a", "end"]
    return "\n".join(code) + "\n"


def straight(r, n):
    args = list("abcdef")
    names = args[:n]
    code = ["module", f"meaning helper({signature(names)}) -> u64", "v = 123"]

    def stmt(ids):
        a = r.choice(ids)
        dst = r.choice(ids)
        op = r.choice(["+", "-", "*", "&", "|", "^", "<<", ">>"])
        b = (
            str(r.randrange(75))
            if op in ["<<", ">>"]
            else r.choice(ids + [str(r.getrandbits(64)), str(r.randrange(64))])
        )
        return f"{dst} = {a} {op} {b}"

    for _ in range(r.randrange(1, 8)):
        code += [stmt(names + ["v"])]
    code += [
        "return " + r.choice(names + ["v"]),
        "end",
        "---",
        f"meaning run({signature(args)}) -> u64",
    ]
    for k in range(2):
        code += [
            stmt(args),
            f"{r.choice(args)} = call helper(" + ",".join(r.choices(args, k=n)) + ")",
        ]
    for a in args[1:]:
        code += ["a = a ^ " + a]
    code += ["return a", "end"]
    return "\n".join(code) + "\n"


def diamond(r, n):
    """Mix early returns, joins and tied inputs. Always bound the iteration count."""
    cond = r.choice(["x", "bit", "x < 128", "x >= 7", "x == 0", "x != 1", "x > 255", "x <= 4096"])
    lines = ["module", "meaning step(x:u64) -> u64"]
    if cond == "bit":
        lines.append("bit = x & " + str(r.choice([0, 1, 3, 128, 255, 256, 1 << 63])))
    lines.append("if " + cond)
    scale = r.choice([2, 3, 5, 7, 9])
    bias = r.choice([0, 1, 127, 128])
    shift = r.choice([0, 1, 16, 63, 64, 65])
    a, b = r.choice(
        [
            ("x", "x ^ 255"),
            ("x >> " + str(shift), "x"),
            ("x + x", "x - 1"),
            ("x * " + str(scale), "x >> 2"),
            ("1", "x << 64"),
            ("255 - x", "x + 7"),
        ]
    )
    if n == 0:
        lines += [f"x = x * {scale}", f"return x + {bias}", "end", "return x >> 1"]
    elif n % 2:
        lines += ["return " + a, "end", "return " + b]
    else:
        lines += ["x = " + a, "else", "x = " + b, "end", "return x"]
    lines += ["end", "---"]
    if n == 6:
        lines += ["meaning run(x:u64) -> u64", "x = call step(x)", "return x", "end"]
        arity = 1
    else:
        params = "x:u64,n:u64" if n % 2 else "n:u64,x:u64"
        lines += [
            f"meaning run({params}) -> u64",
            "n = n & 15",
            "while n",
            "x = call step(x)",
            "n = n - 1",
            "end",
            "return x",
            "end",
        ]
        arity = 2
    return "\n".join(lines) + "\n", arity


def factored(r, n):
    """Exercise both orders of each split, plus nearly equal operands."""
    k = r.choice([0, 1, 63, 64, 2**64 - 1, r.getrandbits(64)])
    op = r.choice(["+", "-", "*", "^", "|", "&"])
    shift = r.choice([0, 1, 5, 63, 64, 65])
    common = f"x >> {shift}"
    if n < 3:
        long = [f"t = {common}", f"return t {op} {k}"]
        short = ["return " + (common if n != 2 else f"x >> {shift+1}")]
    else:
        last = r.choice([f"{op} {k}", f"<< {shift}", f">> {shift}"])
        long = [f"t = {k} - x", f"return t {last}" if n < 5 else f"return t {op} t"]
        short = [f"return x {last}" if n < 5 else f"return x {op} x"]
    if r.randrange(2):
        long, short = short, long
    cond = r.choice(["x < 7", "x >= 128", "x != 0", "x > 4294967296"])
    args = r.choice(["x:u64,n:u64", "n:u64,x:u64"])
    lines = [
        "module",
        "meaning step(x:u64) -> u64",
        "if " + cond,
        *long,
        "end",
        *short,
        "end",
        "---",
        f"meaning run({args}) -> u64",
        "n = n & " + str(r.choice([7, 31, 63, 45])),
        "while n",
        "x = call step(x)",
        "n = n - 1",
        "end",
        "return x",
        "end",
    ]
    return "\n".join(lines) + "\n", 2


def induced(r, n):
    k = r.choice(
        [
            0,
            1,
            127,
            128,
            129,
            2047,
            2048,
            4095,
            4096,
            2**31 - 1,
            2**31,
            2**31 + 1,
            2**64 - 1,
            r.getrandbits(64),
        ]
    )
    j = r.choice([1, 2, 3, 4, 5, 9, 15, 63, 64, 65, 2**64 - 1])
    cmp = r.choice(["==", "!=", "<", "<=", ">", ">="])
    op = r.choice(["+", "-", "&", "|", "^", "<<", ">>"])
    if n < 3:
        arm = [f"return x {op} {k}"]
        other = ["return x"]
    else:
        arm = [f"t = x {r.choice(['*','<<','+','-','^','&','|'])} {j}", f"return t {op} {k}"]
        other = [f"return x {r.choice(['+','-'])} {k}"]
    if r.randrange(2):
        arm, other = other, arm
    args = r.choice(["x:u64,n:u64", "n:u64,x:u64"])
    lines = [
        "module",
        "meaning step(x:u64) -> u64",
        f"if x {cmp} {r.choice([0,1,127,512])}",
        *arm,
        "end",
        *other,
        "end",
        "---",
        f"meaning run({args}) -> u64",
        "n = n & 31",
        "while n",
        "x = call step(x)",
        "n = n - 1",
        "end",
        "return x",
        "end",
    ]
    return "\n".join(lines) + "\n", 2


def check(generator, count):
    r = random.Random(21)
    ranks = ["size", "speed", "balanced", "latency", "throughput"]
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        asm = [".text"]
        c = ["typedef unsigned long U;", '#include "linux.h"', "int main(void){"]
        for j in range(count):
            case = generator(r, j % 7)
            src, arity = case if isinstance(case, tuple) else (case, 6)
            (d / str(j)).write_text(src)
            asm += [".balign 16", f".global test{j}", f"test{j}:", f'.incbin "{d}/b{j}"']
            c += [f"extern U test{j}({','.join(['U']*arity)});"]
            for sample in range(6):
                args = [str(r.getrandbits(64)) for _ in range(arity)]
                if arity < 6 and sample < 3:
                    args = [str((0, 1, 2**64 - 1)[sample])] * arity
                ans = evaluate(src, args)
                inputs = ",".join(a + "UL" for a in args)
                c += [f"if(test{j}({inputs})!={ans}UL)return {j+1};"]
        c += ["return 0;}"]
        (d / "main.c").write_text("\n".join(c))
        (d / "s.s").write_text("\n".join(asm) + "\n")
        for t, cpu in zip(["x64", "a64", "rv64im"], ["x86_64", "aarch64", "riscv64"]):
            for j in range(count):
                sp.check_call(
                    [
                        "build/fiatm",
                        "synth",
                        "--target",
                        t,
                        d / str(j),
                        "--rank",
                        ranks[j % len(ranks)],
                        "-o",
                        d / f"b{j}",
                    ]
                )
            sp.check_call(
                [
                    "clang",
                    "--target=" + cpu + "-linux-gnu",
                    "-ffreestanding",
                    "-O2",
                    "-fno-pic",
                    "-nostdlib",
                    "-fuse-ld=lld",
                    "-fno-stack-protector",
                    "-static",
                    "-Wl,--no-relax",
                    "-Ibenchmarks/meaning",
                    *(["-march=rv64im", "-mabi=lp64"] if t == "rv64im" else []),
                    d / "main.c",
                    d / "s.s",
                    "-o",
                    d / "run",
                ]
            )
            runner = (
                []
                if cpu == platform.machine()
                else [shutil.which("qemu-" + cpu) or "qemu-" + cpu + "-static"]
            )
            result = sp.run([*runner, d / "run"], timeout=120)
            if result.returncode:
                j = result.returncode - 1
                if 0 <= j < count:
                    print((d / str(j)).read_text(), ranks[j % len(ranks)], file=sys.stderr)
                raise SystemExit(f"{t} {generator.__name__} exit {result.returncode}")
            print(t, generator.__name__, count * 6, "passed", flush=True)


if __name__ == "__main__":
    check(straight, 210)
    check(branching, 70)
    check(diamond, 210)
    check(factored, 210)
    check(induced, 245)
