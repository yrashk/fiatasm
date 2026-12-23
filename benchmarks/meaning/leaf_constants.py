"""Compare pool-free RV64IM constant leaves and execute the emitted bytes."""

import argparse
from pathlib import Path
import platform
import random
import shutil
import subprocess as sp
import tempfile


def compare(root, previous):
    rng = random.Random(105)
    groups = {
        "dense": [rng.getrandbits(64) for _ in range(256)],
        "single": [1 << i for i in range(64)],
        "edges": [(sign*(1 << i) + delta) % (1 << 64)
                  for i in (11, 12, 23, 31, 32, 43, 55, 63)
                  for sign in (-1, 1) for delta in (-1, 0, 1, 2047)],
    }
    values = [v for group in groups.values() for v in group]
    ir = [f"define i64 @f{i}() {{ ret i64 {v} }}" for i, v in enumerate(values)]
    obj, bc = root/"ref.o", root/"leaf.bc"
    sp.run(["llc", "-O2", "-mtriple=riscv64", "-mattr=+m", "-filetype=obj",
            "-riscv-disable-using-constant-pool-for-large-ints", "-o", obj],
           input="\n".join(ir), text=True, check=True)
    sizes = {}
    for line in sp.check_output(["llvm-nm", "-S", obj], text=True).splitlines():
        fields = line.split()
        if len(fields) == 4 and fields[2] == "T":
            sizes[fields[3]] = int(fields[1], 16)
    rows = []
    asm = [".text"]
    driver = ['typedef unsigned long U;', '#include "linux.h"', "int main(void) {"]
    for i, source in enumerate(ir):
        sp.run(["llvm-as", "-o", bc], input=source, text=True, check=True)
        old, new = [sp.check_output([folder/"llvm-leaf-rv64", bc])
                    for folder in (previous, Path("build"))]
        rows.append((len(old), len(new), sizes[f"f{i}"]))
        asm.append(f".balign 4\n.global f{i}\nf{i}:\n.byte " + ",".join(map(str, new)))
        driver.append(f"extern unsigned long f{i}(void); if (f{i}() != {values[i]}UL) return 1;")
    driver.append("return 0; }")
    for lang, src in (("assembler", asm), ("c", driver)):
        sp.run(["clang", "--target=riscv64-linux-gnu", "-march=rv64im", "-mabi=lp64",
                "-O2", "-fno-pic", "-ffreestanding", "-fno-stack-protector",
                "-Ibenchmarks/meaning", "-x"+lang, "-c", "-", "-o", root/lang],
               input="\n".join(src), text=True, check=True)
    sp.check_call(["ld.lld", "--no-relax", "-static", *[root/name for name in ("assembler", "c")],
                   "-o", root/"run"])
    runner = [] if platform.machine() == "riscv64" else [
        shutil.which("qemu-riscv64") or "qemu-riscv64-static"]
    sp.check_call([*runner, root/"run"], timeout=30)
    print("group count previous current LLVM smaller equal larger vs LLVM")
    for name, group in groups.items():
        subset, rows = rows[:len(group)], rows[len(group):]
        print(name, len(group), *map(sum, zip(*subset)),
              *(sum((n > ref)-(n < ref) == sign for _, n, ref in subset) for sign in (-1, 0, 1)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("previous", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        compare(Path(tmp), args.previous)
