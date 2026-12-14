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


def check(generator, count):
    r = random.Random(21)
    ranks = ["size", "speed", "balanced", "latency", "throughput"]
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp)
        asm = [".text"]
        c = ["typedef unsigned long U;", '#include "linux.h"', "int main(void){"]
        for j in range(count):
            src = generator(r, j % 7)
            (d / str(j)).write_text(src)
            asm += [".balign 16", f".global test{j}", f"test{j}:", f'.incbin "{d}/b{j}"']
            c += [f"extern U test{j}(U,U,U,U,U,U);"]
            for _ in range(6):
                args = [str(r.getrandbits(64)) for _ in range(6)]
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
