"""Compare direct DAG code with Clang -O2 under the same indirect-call harness."""

from pathlib import Path
import platform
import shutil
from statistics import median
import subprocess as sp
import tempfile


def compare(arch, cpu, d):
    kinds = {
        "count": ("rv64.clz.reg.reg 0", "rv64.cpop.reg.reg 7"),
        "select": ("rv64.max.reg.reg.reg 0 1", "a64.umin.reg.reg.reg 7 0"),
        "divide": ("rv64.divu.reg.reg.reg 0 1", "rv64.remu.reg.reg.reg 7 0"),
    }
    asm = [".text"]
    sizes = {}
    for name, (first, last) in kinds.items():
        p = d / "code.dag"
        p.write_text(f"""{first}
x64.add.reg.reg 3 2
a64.asrv.reg.reg.reg 4 1
rv64.mul.reg.reg.reg 5 3
a64.eor.reg.reg.reg 6 4
{last}
x64.sub.reg.reg 8 6
rv64.or.reg.reg.reg 9 5
""")
        data = bytes.fromhex(sp.check_output(["build/fiatm", "synth", "--dag", arch, p], text=True))
        sizes[name] = len(data)
        asm += [
            ".balign 16",
            f".global gen_{name}",
            f"gen_{name}:",
            ".byte " + ",".join(map(str, data)),
        ]
    (d / "gen.s").write_text("\n".join(asm) + "\n")
    cc = ["clang", f"--target={cpu}-linux-gnu", "-c"]
    if cpu == "riscv64":
        cc += ["-march=rv64im", "-mabi=lp64", "-mno-relax"]
    sp.check_call([*cc, d / "gen.s", "-o", d / "gen.o"])
    sp.check_call(
        [
            *cc,
            "-O2",
            "-ffreestanding",
            "-fno-pic",
            "-fno-stack-protector",
            "benchmarks/meaning/dag_runtime.c",
            "-o",
            d / "run.o",
        ]
    )
    sp.check_call(["ld.lld", "-static", "--no-relax", d / "gen.o", d / "run.o", "-o", d / "run"])
    symbols = sp.check_output(["llvm-nm", "-S", d / "run.o"], text=True).splitlines()
    runner = (
        []
        if cpu == platform.machine()
        else [shutil.which("qemu-" + cpu) or "qemu-" + cpu + "-static"]
    )
    samples = iter(map(int, sp.check_output([*runner, d / "run"], text=True).split()))
    for name in kinds:
        size = next(int(s.split()[1], 16) for s in symbols if s.endswith(" ref_" + name))
        times = [(next(samples), next(samples)) for _ in range(9)]
        ref, gen = map(median, zip(*times))
        print(f"{arch},{name},{size},{sizes[name]},{ref},{gen},{gen/ref:.3f}", flush=True)


if __name__ == "__main__":
    print("target,graph,clang_bytes,dag_bytes,clang_ns,dag_ns,ratio")
    with tempfile.TemporaryDirectory() as tmp:
        for a, c in (("x64", "x86_64"), ("a64", "aarch64"), ("rv64im", "riscv64")):
            compare(a, c, Path(tmp))
