"""Run both complete buffer kernels on native Linux and QEMU user targets."""

import argparse
import ctypes
import os
import platform
import random
import subprocess as sp
import tempfile
import time
from pathlib import Path
from statistics import median, geometric_mean

import sys

sys.path.insert(0, "ports/python")
from fiat.function import evaluate


def probes():
    """Small native programs for displacements, tied operands, and loop fallbacks."""
    for off in [0, 8, 16, 24]:
        for width in [1, 4, 8]:
            bits = width * 8
            for mode in ["load", "store", "tie"]:
                ins = f"v=load{bits} p {off}"
                if mode == "store":
                    ins = f"store{bits} p {off} seed\n" + ins
                if mode == "tie":
                    ins = ins.replace("v=", "seed=") + "\nv=seed"
                yield f"if n>=32\n{ins}\nreturn v\nend\nreturn n"
    for width in [1, 4, 8]:
        bits = 8 * width
        yield f"if n>=8\nstore{bits} p 0 seed\nadvance p {width}\nend\nreturn n"
        yield f"if n>=8\nx=load{bits} p 0\nadvance p {width}\nreturn x\nend\nreturn n"
    yield "while n>=16\nx=load64 p 0\nx=x+seed\nstore64 p 0 x\nadvance p 16\nend\nreturn n"
    yield "while n>=8\nx=load64 p 0\nx=x+n\nstore64 p 0 x\nadvance p 8\nend\nreturn n"
    yield "while n>=8\nstore64 p 0 n\nadvance p 8\nend\nreturn n"
    yield "while n>=8\nadvance p 8\nif seed\nreturn n\nend\nend\nreturn n"
    yield "if n>=8\nstore64 p 0 seed\nadvance p 1\nx=load32 p 0\nreturn x\nend\nreturn n"
    # Force callee-saved registers, spills and a restored frame on early exit.
    yield "".join(
        f"t{i}=seed+{i}\n" for i in range(23)
    ) + "if n>=8\nx=load64 p 0\nx=x+t22\nstore64 p 0 x\nreturn x\nend\nreturn t21"
    yield "if n>=8\nstore64 p 0 0xffffffffffffffff\nend\nreturn n"


def write_probes(d, idx, asm):
    cases = [f"meaning check(p:bytes,n:u64,seed:u64)->u64\n{body}\nend" for body in probes()]
    rows = sp.check_output(
        [d / "emit", str(idx), "0", d / "probes"],
        text=True,
        input="".join(s.replace("\n", "@") + "\n" for s in cases),
    ).splitlines()
    lines = []
    offset = 0
    for j, (s, row) in enumerate(zip(cases, rows, strict=True)):
        asm.extend(
            [".balign 4", f".global test{j}", f"test{j}:", f'.incbin "{d}/probes",{offset},{row}']
        )
        offset += int(row)
        lines.append(f"extern Fn test{j};")
    lines.append("static int probe(B *page){")
    for j, s in enumerate(cases):
        for n in (0, 7, 32, 39, 128):
            seed = 0xFEDCBA9876543210
            buf = bytearray(range(n))
            result = evaluate(s, ["0x" + buf.hex(), str(n), str(seed)], buf)
            lines.append(
                f"{{static const B expected[]={{" + (",".join(map(str, buf)) or "0") + "};"
            )
            lines.append(f"B *p=page+4096-{n}; for(int k=0;k<{n};k++)p[k]=k;")
            lines.append(f"if(test{j}(p,{n},{seed}UL)!={result}UL)return {j+1};")
            lines.append(f"for(int k=0;k<{n};k++)if(p[k]!=expected[k])return {j+1};}}")
    lines.append("return 0;}")
    (d / "probes.h").write_text("\n".join(lines) + "\n")


here = Path("benchmarks/meaning")
names = ["xxh64", "xor_words"]
parser = argparse.ArgumentParser()
parser.add_argument("--count", type=int, default=10000)
parser.add_argument("--trials", type=int, default=7)
parser.add_argument("--repeat", type=int, default=30000)
modes = ["speed", "size", "balanced", "latency", "throughput"]
parser.add_argument("--rank", choices=modes, default="speed")
args = parser.parse_args()


def run(*cmd):
    sp.run(cmd, check=True)


sources = [Path("examples/meaning", n + ".meaning") for n in names]
with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    (d / "settings.h").write_text(f"#define CASES {args.count}\n#define TRIALS {args.trials}\n")
    run(
        os.getenv("CC", "cc"),
        "-O2",
        "-std=c99",
        "-Itools/fm",
        here / "compile.c",
        "tools/fm/function.c",
        "-o",
        d / "emit",
    )
    # Cross-check the independent C oracle against upstream when installed.
    try:
        oracle = ctypes.CDLL("libxxhash.so.0").XXH64
    except OSError:
        print("libxxhash unavailable, using C oracle only")
    else:
        run("cc", "-shared", "-O2", "-fPIC", here / "buffer_ref.c", "-o", d / "ref.so")
        ref = ctypes.CDLL(str(d / "ref.so")).ref_xxh64
        for f in [oracle, ref]:
            f.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint64]
            f.restype = ctypes.c_uint64
        rng = random.Random(150)
        for i in range(args.count + 258):
            n = i if i < 258 else rng.randrange(4097)
            data = rng.randbytes(n)
            seed = rng.getrandbits(64)
            if ref(data, n, seed) != oracle(data, n, seed):
                raise SystemExit(f"reference mismatch {i}")
        print("libxxhash comparisons", args.count + 258)
    for idx, (arch, machine) in enumerate(
        [("x64", "x86_64"), ("a64", "aarch64"), ("rv64im", "riscv64")]
    ):
        data = "".join(p.read_text().strip().replace("\n", "@") + "\n" for p in sources)
        rows = sp.check_output(
            [d / "emit", str(idx), str(args.repeat), d / "batch", str(modes.index(args.rank))],
            input=data,
            text=True,
        ).splitlines()
        code = bytearray()
        asm = [".text"]
        for name, source in zip(names, sources):
            run(
                "build/fiatm",
                "synth",
                "--target",
                arch,
                source,
                "--rank",
                args.rank,
                "-o",
                d / name,
            )
            code.extend((d / name).read_bytes())
            asm.extend([".balign 32", f".global gen_{name}", f"gen_{name}:", f'.incbin "{d/name}"'])
        if code != (d / "batch").read_bytes():
            raise SystemExit("batch and CLI differ")
        if args.trials == 0:
            write_probes(d, idx, asm)
        (d / "gen.s").write_text("\n".join(asm) + "\n")
        cc = [
            "clang",
            "--target=" + machine + "-linux-gnu",
            "-ffreestanding",
            "-fno-stack-protector",
            "-fno-pic",
            "-O2",
            "-c",
        ]
        if idx == 2:
            cc += ["-march=rv64im", "-mabi=lp64", "-mno-relax"]
        t = time.perf_counter()
        run(*cc, here / "buffer_ref.c", "-o", d / "ref.o")
        print(arch, "clang_process_ms", round((time.perf_counter() - t) * 1000, 2))
        syms = sp.check_output(["llvm-nm", "-S", d / "ref.o"], text=True)
        sizes = {s[3]: int(s[1], 16) for l in syms.splitlines() if len(s := l.split()) == 4}
        for name, row in zip(names, rows):
            print("compile", arch, name, row, sizes["ref_" + name], flush=True)
        run(*cc, "-I", d, here / "buffers.c", "-o", d / "run.o")
        run(*cc, "-Qunused-arguments", d / "gen.s", "-o", d / "gen.o")
        run(
            "ld.lld",
            "-static",
            "--no-relax",
            d / "gen.o",
            d / "ref.o",
            d / "run.o",
            "-o",
            d / "run",
        )
        runner = [] if machine == platform.machine() else ["qemu-" + machine]
        r = sp.run([*runner, d / "run"], capture_output=True, text=True, timeout=180)
        if r.returncode:
            raise SystemExit(f"{arch} failed {r.returncode} {r.stdout} {r.stderr}")
        print(arch, "guarded cases per kernel", args.count + 516)
        values = list(map(int, r.stdout.split()))
        if len(values) != 24 * 5 * args.trials:
            raise SystemExit("missing timing rows")
        samples = {}
        for k in range(0, len(values), 5):
            j, n, count, a, b = values[k : k + 5]
            samples.setdefault((j, n), []).append((a / count, b / count))
        ratios = []
        for (j, n), pairs in samples.items():
            a, b = map(median, zip(*pairs))
            ratios.append(a / b)
            print("runtime", arch, names[j], n, round(a, 3), round(b, 3))
        if ratios:
            print(arch, "geomean", round(geometric_mean(ratios), 3))
