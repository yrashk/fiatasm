"""Compile the same slot contract with Clang. Pack the emitted bytes unchanged."""

from pathlib import Path
import sys, subprocess
from apply import TRIPLE
from mine import OPS
from slices import fixture


def reference(blocks):
    for i, b in enumerate(blocks):
        yield f"define void @llvmfn{i}(ptr %p) {{"
        values = {}
        for row in b.splitlines()[1:]:
            kind, k, x, y, d = map(int, row.split())
            for s in (x, y):
                if s >= 0 and s not in values:
                    yield f"%p{s} = getelementptr i64, ptr %p, i64 {s}"
                    yield f"%v{s} = load i64, ptr %p{s}, align 8"
                    values[s] = f"%v{s}"
            yield f"%v{d} = {OPS[kind//3]} i64 {values.get(x,k)}, {values.get(y,k)}"
            yield f"%p{d} = getelementptr i64, ptr %p, i64 {d}"
            yield f"store i64 %v{d}, ptr %p{d}, align 8"
            values[d] = f"%v{d}"
        yield "ret void\n}"


def build(arch, root, files):
    root = Path(root).resolve()
    blocks, data = fixture(arch, files)
    (root / "vectors").write_bytes(data)
    (root / "reference.ll").write_text("\n".join(reference(blocks)) + "\n")
    target = TRIPLE[arch] + "-linux-gnu"
    flags = {"rv64": ["-march=rv64g_zba_zbb_zbs"], "a64": ["-march=armv8-a"], "x64": ["-mbmi"]}[
        arch
    ]

    def check(*args):
        subprocess.run(args, check=True, cwd=root)

    check(
        "clang",
        "--target=" + target,
        *flags,
        "-O2",
        "-fno-vectorize",
        "-fno-slp-vectorize",
        "-c",
        "reference.ll",
    )
    sizes = {}
    nm = subprocess.check_output(["llvm-nm", "-S", root / "reference.o"], text=True)
    for row in nm.splitlines():
        if " llvmfn" in row:
            _, size, _, name = row.split()
            sizes[int(name[6:])] = int(size, 16)
    lengths = [[sizes[i] for i in range(len(blocks))]]
    asm = [".text"]
    modes = ["llvmfn", "slot", "fixed", "cached", "joint"]
    for name in modes[1:]:
        codes = (root / name).read_text().splitlines()
        if len(codes) != len(blocks):
            raise ValueError(name)
        lengths.append([len(s) // 2 for s in codes])
        blob = b"".join(bytes.fromhex(s) for s in codes)
        (root / (name + ".bin")).write_bytes(blob)
        offset = 0
        for i, n in enumerate(lengths[-1]):
            asm.extend([".balign 16", f'{name}{i}: .incbin "{name}.bin",{offset},{n}'])
            offset += n
    asm += [".section .rodata", ".balign 8", ".globl funcs", "funcs:"]
    asm.extend(f".quad {m}{i}" for m in modes for i in range(len(blocks)))
    asm += [".globl rows", 'rows: .incbin "vectors"', '.section .note.GNU-stack,"",@progbits']
    (root / "code.s").write_text("\n".join(asm) + "\n")
    (root / "size.csv").write_text(
        "llvm,slot,fixed,cached,joint\n"
        + "".join(",".join(map(str, r)) + "\n" for r in zip(*lengths, strict=True))
    )
    print(arch, len(blocks), list(map(sum, lengths)), flush=True)
    check("clang", "--target=" + target, *flags, "-c", "code.s")
    (root / "count.h").write_text(f"#define N {len(blocks)}\n")


if __name__ == "__main__":
    build(*sys.argv[1:3], sys.argv[3:])
