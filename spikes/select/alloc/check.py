"""Exercise every learned template under LLVM allocation and QEMU."""
from pathlib import Path
import random
import subprocess
import sys
import tempfile

from apply import TRIPLE, asm_call, load
from mine import OPS

MASK = (1 << 64) - 1


def evaluate(key, args):
    tokens, values = iter(key), iter(args)

    def visit():
        t = next(tokens)
        if t == "r":
            return next(values)
        if t not in OPS:
            return int(t) & MASK
        x, y = visit(), visit()
        if t == "ashr":
            return ((x if x < 1 << 63 else x - (1 << 64)) >> y) & MASK
        if t in ("shl", "lshr"):
            return (x << y if t == "shl" else x >> y) & MASK
        return dict(zip(OPS, (x+y, x-y, x*y, x & y, x | y, x ^ y)))[t] & MASK

    return visit()


def check(arch, db):
    t = TRIPLE[arch]
    args = ["%x", "%y", "%z"]
    rng = random.Random(123)
    samples = [(x, x, x) for x in (0, 1, MASK, 1 << 63)]
    samples.extend(tuple(rng.getrandbits(64) for _ in args) for _ in range(252))
    ir = [f'target triple = "{t}-unknown-linux-gnu"']
    harness = ["typedef unsigned long U;"]
    tests = []
    rules = list(load(arch, db))
    assert rules
    for i, (key, tie, asm) in enumerate(rules):
        n = key.count("r")
        for fixed in (0, 1):
            name = f"case_{i}_{fixed}"
            ir.extend([f"define i64 @{name}(i64 %x, i64 %y, i64 %z) {{",
                       asm_call(arch, "%res", args[:n], tie, asm, fixed),
                       "  ret i64 %res", "}"])
            harness.append(f"extern U {name}(U,U,U);")
        for x, y, z in samples:
            value = evaluate(key, [x, y, z])
            tests.append(f"{{case_{i}_0,case_{i}_1,{x}UL,{y}UL,{z}UL,{value}UL}},")
    harness += ["typedef U (*F)(U,U,U);",
                "static const struct row { F free, fixed; U x,y,z,result; } rows[] = {",
                *tests, "};", "int compare(void) {",
                "  for (unsigned i=0; i<sizeof rows/sizeof *rows; i++) {",
                "    const struct row *r = &rows[i];",
                "    if (r->free(r->x,r->y,r->z) != r->result ||",
                "        r->fixed(r->x,r->y,r->z) != r->result) return 1+i/256%254;",
                "  } return 0;", "}"]
    start = {"rv64": "call compare; li a7, 93; ecall",
             "a64": "bl compare; mov x8, #93; svc #0",
             "x64": "call compare; mov %eax, %edi; mov $60, %eax; syscall"}
    flags = {"rv64": "-march=rv64gc_zba_zbb_zbs", "x64": "-mbmi", "a64": "-march=armv8-a"}
    with tempfile.TemporaryDirectory() as td:
        for src, content in [("test.ll", ir), ("main.c", harness),
                             ("start.s", [".globl _start", "_start: "+start[arch]])]:
            Path(td, src).write_text("\n".join(content)+"\n")
            subprocess.run(["clang", "--target="+t+"-linux-gnu", flags[arch], "-O2",
                            "-c", src, "-o", src+".o"], cwd=td, check=True)
        subprocess.run(["ld.lld", "-static", "start.s.o", "test.ll.o", "main.c.o"],
                       cwd=td, check=True)
        subprocess.run(["qemu-"+t, "./a.out"], cwd=td, check=True, timeout=60)
    print(arch, len(rules), "templates,", 2*len(tests), "checks passed")


if __name__ == "__main__":
    check(*sys.argv[1:])
