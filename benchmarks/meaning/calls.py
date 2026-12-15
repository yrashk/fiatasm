"""Build and execute closed meaning modules and two independent Clang controls."""

import argparse
import csv
from pathlib import Path
import platform
import shutil
from statistics import median
import subprocess as sp
import sys
import tempfile

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--trials", type=int, default=9)
parser.add_argument("--repeat", type=int, default=10000)
policies = [
    "direct",
    "inline",
    "allocate",
    "both",
    "size",
    "branch",
    "select",
    "r22",
    "factor",
    "pair",
    "leaf",
    "chain",
]
parser.add_argument("--policy", choices=policies, default="both")
parser.add_argument(
    "--baseline", type=Path, help="build the baseline CLI and timing driver from this checkout"
)
args = parser.parse_args()
if args.baseline and args.policy != "direct":
    parser.error("--baseline requires --policy direct")
policy = policies.index(args.policy)
if args.trials < 0 or args.repeat < 1:
    parser.error("invalid count")
here = Path(__file__).resolve().parent / "calls"
names = {
    "splitmix": ["mix"],
    "murmur": ["fmix"],
    "lcm": ["pair", "gcd"],
    "xxh8": ["lane", "avalanche"],
    "fnv4": ["update"],
    "cantor": ["pair32", "triangular"],
    "collatz": ["step"],
    "crcsteps": ["advance_crc"],
    "tent": ["iterate"],
    "xtime": ["double_byte"],
    "scramble": ["scramble_step"],
    "bounce": ["bounce_step"],
    "zig": ["zig_step"],
    "drift": ["drift_step"],
    "stridepick": ["stridepick_step"],
    "foldbits": ["foldbits_step"],
}
writer = csv.writer(sys.stdout)
writer.writerow(
    "policy isa execution kernel functions emit_ns text_ns bytes clang_bytes keep_bytes runtime_ns clang_ns keep_ns".split()
)


def run(*cmd):
    sp.run(cmd, check=True)


def distant_calls():
    # Exercise both a 16-deep call chain and a call over >4 KiB of intervening code.
    funcs = ["meaning inc(x:u64) -> u64\nreturn x + 1\nend"]
    prev = "inc"
    for k in range(14):
        funcs.append(
            f"meaning f{k}(x:u64) -> u64\nx = call {prev}(x)\n"
            + "x = x + 1\n" * 100
            + "return x\nend"
        )
        prev = f"f{k}"
    funcs.append(f"meaning far(x:u64) -> u64\nx = call inc(x)\nx = call {prev}(x)\nreturn x\nend")
    return "module\n" + "\n---\n".join(funcs) + "\n"


with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    (d / "far.meaning").write_text(distant_calls())
    root = args.baseline or Path(".")
    flags = [str(policy)]
    if args.baseline:
        driver = (root / "benchmarks/meaning/calls/compile.c").read_text()
        flags = ["3"] if "fm_emit_module_opts" in driver else []
    run(
        "clang",
        "-O3",
        "-std=c99",
        "-I" + str(root / "tools/fm"),
        root / "benchmarks/meaning/calls/compile.c",
        root / "tools/fm/function.c",
        "-o",
        d / "batch",
    )
    for idx, (target, cpu) in enumerate(
        [("x64", "x86_64"), ("a64", "aarch64"), ("rv64im", "riscv64")]
    ):
        cc = [
            "clang",
            f"--target={cpu}-linux-gnu",
            "-ffreestanding",
            "-fno-pic",
            "-fno-stack-protector",
            "-O2",
            "-c",
        ]
        if idx == 2:
            cc += ["-march=rv64im", "-mabi=lp64", "-mno-relax"]
        sizes = {}
        for prefix in ("", "keep_"):
            opts = ["-DKEEP", *(f"-D{s}=keep_{s}" for s in names)] if prefix else []
            obj = d / (prefix + "ref.o")
            run(*cc, *opts, here / "ref.c", "-o", obj)
            symbols = sp.check_output(["llvm-nm", "-S", obj], text=True)
            table = {s[3]: int(s[1], 16) for l in symbols.splitlines() if len(s := l.split()) == 4}
            for name, helpers in names.items():
                sizes[prefix + name] = table[prefix + name] + sum(table.get(h, 0) for h in helpers)
        asm = [".text"]
        results = []
        for name in [*names, "abi", "far"]:
            path = (d if name == "far" else here) / (name + ".meaning")
            out = d / name
            raw = None
            if policy in (3, 4) or args.baseline:
                cli = (args.baseline or Path(".")) / "build/fiatm"
                rank = "size" if args.policy == "size" else "speed"
                raw = bytes.fromhex(
                    sp.check_output(
                        [cli, "synth", "--target", target, path, "--rank", rank], text=True
                    )
                )
            repeat = args.repeat if name in names else 1
            rows = []
            for _ in range(5 if repeat > 1 else 1):
                rows.append(
                    list(
                        map(
                            float,
                            sp.check_output(
                                [d / "batch", str(idx), str(repeat), path, out, *flags]
                            ).split(),
                        )
                    )
                )
                if raw is None:
                    raw = out.read_bytes()
                if name == "far" and len(raw) < 4096:
                    raise ValueError("insufficient call distance")
                if raw != out.read_bytes():
                    raise ValueError("CLI mismatch")
            asm += [".balign 32", f".global gen_{name}", f"gen_{name}:", f'.incbin "{out}"']
            if name in names:
                count, emit, text = map(median, zip(*rows))
                results.append(
                    [name, int(count), emit, text, len(raw), sizes[name], sizes["keep_" + name]]
                )
        (d / "gen.s").write_text("\n".join(asm) + "\n")
        run(*cc, "-Qunused-arguments", d / "gen.s", "-o", d / "gen.o")
        run(*cc, f"-DTRIALS={args.trials}", here / "run.c", "-o", d / "run.o")
        run(
            "ld.lld",
            "-static",
            "--no-relax",
            d / "gen.o",
            d / "ref.o",
            d / "keep_ref.o",
            d / "run.o",
            "-o",
            d / "run",
        )
        runner = (
            []
            if cpu == platform.machine()
            else [shutil.which("qemu-" + cpu) or "qemu-" + cpu + "-static"]
        )
        values = list(map(int, sp.check_output([*runner, d / "run"], timeout=180).split()))
        if len(values) != len(names) * args.trials * 3:
            raise ValueError("missing samples")
        for i, row in enumerate(results):
            samples = values[i * args.trials * 3 : (i + 1) * args.trials * 3]
            times = [round(median(samples[j::3]) / 32768, 3) if samples else "" for j in range(3)]
            writer.writerow([args.policy, target, "qemu" if runner else "native", *row, *times])
        print(target, f"{len(names)+2} x 1024 call checks passed", file=sys.stderr)
