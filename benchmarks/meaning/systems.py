"""Compile and execute every frozen systems case. Time only native x64."""

import argparse
import csv
from pathlib import Path
import platform
import shutil
from statistics import geometric_mean, median
import subprocess as sp
import sys
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--trials", type=int, default=7)
parser.add_argument("--repeat", type=int, default=10000)
parser.add_argument("--rank", choices=["speed", "size"], default="speed")
args = parser.parse_args()
if min(args.trials, args.repeat) < 0:
    parser.error("negative count")
here = Path(__file__).resolve().parent
names = ["copy", "move", "parity"]
sources = [Path("examples/meaning", n + ".meaning") for n in names]
data = "".join(p.read_text().strip().replace("\n", "@") + "\n" for p in sources)
writer = csv.writer(sys.stdout)
writer.writerow("kernel dst src length ns clang_ns ratio".split())


def run(*cmd):
    sp.run(cmd, check=True)


with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    run(
        "clang",
        "-std=c99",
        "-O3",
        "-Itools/fm",
        here / "compile.c",
        "tools/fm/function.c",
        "-o",
        d / "batch",
    )
    for idx, (target, cpu) in enumerate(
        [("x64", "x86_64"), ("a64", "aarch64"), ("rv64im", "riscv64")]
    ):
        trials = args.trials if cpu == platform.machine() == "x86_64" else 0
        cc = [
            "clang",
            f"--target={cpu}-linux-gnu",
            "-ffreestanding",
            "-fno-stack-protector",
            "-fno-pic",
            "-O2",
            "-c",
        ]
        if idx == 2:
            cc += ["-march=rv64im", "-mabi=lp64", "-mno-relax"]
        run(*cc, here / "systems_ref.c", "-o", d / "ref.o")
        syms = sp.check_output(["llvm-nm", "-S", d / "ref.o"], text=True)
        sizes = {s[3]: int(s[1], 16) for l in syms.splitlines() if len(s := l.split()) == 4}
        asm = [".text"]
        code = b""
        for name, path in zip(names, sources):
            cmd = ["build/fiatm", "synth", "--target", target, path, "--rank", args.rank]
            raw = sp.check_output(cmd)
            if sp.check_output(cmd) != raw:
                raise ValueError("unstable bytes")
            chunk = bytes.fromhex(raw.decode())
            code += chunk
            (d / name).write_bytes(chunk)
            asm += [".balign 32", f".global gen_{name}", f"gen_{name}:", f'.incbin "{d/name}"']
        rows = []
        for turn in range(4 if args.repeat else 1):
            out = sp.check_output(
                [d / "batch", str(idx), str(args.repeat), d / "bin", str(int(args.rank == "size"))],
                input=data,
                text=True,
            )
            if code != (d / "bin").read_bytes():
                raise ValueError("CLI vs batch")
            rows.append([list(map(float, l.split())) for l in out.splitlines()])
        for i, name in enumerate(names):
            print(
                "compile",
                target,
                name,
                *[median(v) for v in zip(*(r[i] for r in rows))],
                sizes["ref_" + name],
                file=sys.stderr,
            )
        if not trials:
            for i, expr in enumerate(("&", "|", "&", "|", "^")):
                suffix = " disjoint" if i >= 2 else ""
                path = d / "extra.meaning"
                path.write_text(
                    f"meaning test(d:bytes,s:bytes,n:u64)->bytes\nmap d=d{expr}s{suffix}\nend\n"
                )
                out = d / f"extra{i}"
                run(
                    "build/fiatm", "synth", "--target", target, path, "--rank", args.rank, "-o", out
                )
                asm += [".balign 32", f".global extra{i}", f"extra{i}:", f'.incbin "{out}"']
        (d / "gen.s").write_text("\n".join(asm) + "\n")
        run(*cc, "-Qunused-arguments", d / "gen.s", "-o", d / "gen.o")
        run(*cc, f"-DTRIALS={trials}", here / "systems.c", "-o", d / "run.o")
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
        runner = (
            []
            if cpu == platform.machine()
            else [shutil.which("qemu-" + cpu) or "qemu-" + cpu + "-static"]
        )
        result = sp.run([*runner, d / "run"], text=True, capture_output=True, timeout=180)
        if result.returncode:
            raise SystemExit((target, result.returncode, result.stdout[-100:], result.stderr))
        values = list(map(int, result.stdout.split()))
        step = 5 + 2 * trials
        if len(values) % step or not values:
            raise ValueError("truncated output")
        groups = [[] for _ in names]
        for j in range(0, len(values), step):
            f, dst, src, n, reps, *times = values[j : j + step]
            if trials:
                x, y = [median(times[k::2]) / reps for k in range(2)]
                groups[f].append(x / y)
                writer.writerow([names[f], dst, src, n, x, y, x / y])
        print(
            target, "checked", len(values) // step + 768 + (0 if trials else 650), file=sys.stderr
        )
        if trials:
            print(
                "geomean",
                *[geometric_mean(g) for g in groups],
                geometric_mean(sum(groups, [])),
                file=sys.stderr,
            )
