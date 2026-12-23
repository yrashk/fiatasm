"""Compare two leaf compilers and LLVM on seeded, shared i64 graphs."""

import argparse
import itertools
import operator
from pathlib import Path
import platform
import random
import shutil
from statistics import median
import subprocess as sp
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
from property_vm import bpf_step, MASK


OPS = dict(add=operator.add, sub=operator.sub, mul=operator.mul,
           **{"and": operator.and_, "or": operator.or_, "xor": operator.xor})


def connected(rng):
    # Independently sample forward edges and reject disconnected programs.
    while True:
        u, v = rng.sample("xyzp", 2)
        w, t = rng.sample("xyzpq", 2)
        if "q" in (w, t) and "p" in (u, v, w, t):
            return [(rng.choice(list(OPS)), a, b)
                    for a, b in [("x", "y"), (u, v), (w, t)]]


def operand(value):
    return str(value) if isinstance(value, int) else "%"+value


def cases(mixed, chains, immediates=False):
    rng = random.Random(108)
    shapes = list(itertools.product(OPS, OPS, OPS, range(3), range(2), range(2)))
    for i, (a, b, c, z, flip, reverse) in enumerate(rng.sample(shapes, 256)):
        # Half keep p alive. The other input uses vary independently.
        live = rng.randrange(8) | ((i % 2) << 3)
        args = ["x", "y", "z", "p"]
        graph = [(a, "x", "y"), (b, *([args[z], "p"] if flip else ["p", args[z]])),
                 (c, *(["q", "p"] if reverse else ["p", "q"]))]
        names = ["p", "q", "r"]
        for bit, v in enumerate(args):
            if live >> bit & 1:
                graph.append(("add", names[-1], v))
                names.append(f"s{bit}")
        if mixed:
            graph = connected(rng)
            names = ["p", "q", "r"]
            if i % 2:
                graph.insert(2, (rng.choice(list(OPS)), *rng.sample("xyzp", 2)))
                names.insert(2, "gap")
                graph.append(("add", "gap", "r"))
                names.append("result")
        if chains:
            names = [f"v{j}" for j in range(rng.randint(4, 16))]
            graph = [(rng.choice(list(OPS)), "x", "y")]
            for prev in names[:-1]:
                pair = [prev, rng.choice("xy")]
                if rng.getrandbits(1):
                    pair.reverse()
                graph.append((rng.choice(list(OPS)), *pair))
            if i % 2:
                graph.append(("add", names[-1], rng.choice("xy")))
                names.append("result")
        if immediates:
            a, b = list(itertools.product(OPS, repeat=2))[(i//2) % len(OPS)**2]
            graph = [(a, "x", rng.randrange(-2048, 2048)),
                     (b, "p", rng.randrange(-2048, 2048))]
            names = ["p", "q"]
            if i % 2:
                graph.append(("add", "q", "x"))
                names.append("result")
        lines = [f"define i64 @f{i}(i64 %x, i64 %y, i64 %z) {{"]
        for name, (op, left, right) in zip(names, graph):
            lines.append(f"%{name} = {op} i64 {operand(left)}, {operand(right)}")
        lines.append(f"ret i64 %{names[-1]} }}")
        tests = []
        for x, y, t in [(0, MASK, 1 << 63), (MASK, 1, 0)] + [
                tuple(rng.getrandbits(64) for _ in range(3)) for _ in range(6)]:
            env = dict(x=x, y=y, z=t)
            for name, (op, left, right) in zip(names, graph):
                env[name] = OPS[op](env.get(left, left), env.get(right, right)) & MASK
            tests.append((x, y, t, env[names[-1]]))
        yield "\n".join(lines), tests


def run(root, old, timing, mixed, chains, immediates):
    corpus = list(cases(mixed, chains, immediates))
    asm = [".text"]
    driver = ["typedef unsigned long U;", '#include "linux.h"', "int main(void) {"]
    ir = "\n".join(src for src, _ in corpus)
    for arch, name in (("bpfel", "llvm-leaf"), ("riscv64", "llvm-leaf-rv64")):
        ref = root/"ref.o"
        flags = ["-mattr=+m"] if arch == "riscv64" else []
        sp.run(["llc", "-O2", "-mtriple="+arch, *flags, "-filetype=obj", "-o", ref],
               input=ir, text=True, check=True)
        sizes = {f[3]: int(f[1], 16) for line in sp.check_output(["llvm-nm", "-S", ref], text=True).splitlines()
                 if len(f := line.split()) == 4 and f[2] == "T"}
        rows, times = [], []
        for i, (source, tests) in enumerate(corpus):
            bc = root/f"f{i}.bc"
            if not bc.exists():
                sp.run(["llvm-as", "-o", bc], input=source, text=True, check=True)
            pair = [old/name, Path("build")/name]
            if timing:
                output, ns = [None, None], [0, 0]
                for mode in (i % 2, 1 - i % 2):
                    result = sp.run([pair[mode], "--bench", bc], capture_output=True, check=True)
                    output[mode] = result.stdout
                    ns[mode] = int(result.stderr.split()[0])
                before, code = output
                times.append(ns)
            else:
                before, code = [sp.check_output([compiler, bc]) for compiler in pair]
            rows.append((len(before), len(code), sizes[f"f{i}"]))
            if arch == "bpfel":
                for x, y, z, want in tests:
                    regs = [0, x, y, z] + [0]*7
                    for j in range(0, len(code), 8):
                        result = bpf_step(code[j:j+8], 0, 0, 0, registers=regs)
                        assert result["pc"] == (MASK if j+8 == len(code) else 1)
                    assert regs[0] == want, source
            else:
                asm.append(f".balign 4\n.global f{i}\nf{i}:\n.byte " + ",".join(map(str, code)))
                driver.append(f"extern U f{i}(U,U,U);")
                for x, y, z, want in tests:
                    driver.append(f"if (f{i}({x}UL,{y}UL,{z}UL) != {want}UL) return 1;")
        if times:
            print(arch, "median ns", *map(median, zip(*times)),
                  "paired", round(median(v/u for u, v in times), 3),
                  "aggregate", round(sum(v for u, v in times)/sum(u for u, v in times), 3))
        subset = "live x" if immediates else "extra add" if chains else "gap" if mixed else "shared live"
        for label, group in (("all", rows), (subset, rows[1::2])):
            print(arch, label, "previous/current/LLVM bytes", *map(sum, zip(*group)),
                  "smaller/equal/larger vs previous",
                  *(sum((v > u)-(v < u) == s for u, v, _ in group) for s in (-1, 0, 1)))
    driver.append("return 0; }")
    for lang, src in (("assembler", asm), ("c", driver)):
        sp.run(["clang", "--target=riscv64-linux-gnu", "-march=rv64im", "-mabi=lp64",
                "-O2", "-fno-pic", "-ffreestanding", "-fno-stack-protector",
                "-Ibenchmarks/meaning", "-x"+lang, "-c", "-", "-o", root/lang],
               input="\n".join(src), text=True, check=True)
    sp.check_call(["ld.lld", "--no-relax", "-static", root/"assembler", root/"c", "-o", root/"run"])
    runner = [] if platform.machine() == "riscv64" else [
        shutil.which("qemu-riscv64") or "qemu-riscv64-static"]
    sp.check_call([*runner, root/"run"], timeout=30)
    print("2048 results per target passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path)
    parser.add_argument("--time", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--immediates", action="store_true", help="sample signed constants across opcode pairs")
    mode.add_argument("--chains", action="store_true", help="sample two-input chains of depth 4 to 17")
    mode.add_argument("--mixed", action="store_true",
                        help="sample connected graphs with direct returns or one intervening operation")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), args.previous, args.time, args.mixed, args.chains, args.immediates)
