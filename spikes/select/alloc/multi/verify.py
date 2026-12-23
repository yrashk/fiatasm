"""Execute each selected program as allocated code against the source interpreter."""
import random
import subprocess
import sys
import tempfile
from pathlib import Path
from lower import TRIPLE, read, emit
from check import evaluate


def verify(arch, db, table):
    atoms, rules = read(arch, db, table)
    execute(arch, [(key, emit(arch, atoms, program, "%result", ["%a","%b","%c"]))
                   for key, program in rules])


def execute(arch, rules):
    t = TRIPLE[arch]
    rng = random.Random(587)
    mask = (1 << 64)-1
    cases = [(n,n,n) for n in (0,1,mask,1<<63)]
    cases += [tuple(rng.getrandbits(64) for _ in range(3)) for i in range(28)]
    entry = {"rv64": "call compare; li a7, 93; ecall",
             "a64": "bl compare; mov x8, #93; svc #0",
             "x64": "call compare; mov %eax, %edi; mov $60, %eax; syscall"}
    flags = {"rv64":"-march=rv64gc_zba_zbb_zbs", "a64":"-march=armv8-a", "x64":"-mbmi"}
    ir = [f'target triple = "{t}-unknown-linux-gnu"']
    test = [".globl _start", "_start: "+entry[arch], ".section .rodata", ".balign 8",
            ".globl rows", "rows:"]
    for index, (key, body) in enumerate(rules):
        name = f"f{index}"
        ir.extend([f"define i64 @{name}(i64 %a, i64 %b, i64 %c) {{",
                   body,
                   "ret i64 %result", "}"])
        for x,y,z in cases:
            expected = evaluate(key,[x,y,z])
            test.append(f".quad {name}, {x}, {y}, {z}, {expected}")
    count = len(rules)*len(cases)
    with tempfile.TemporaryDirectory() as d:
        Path(d,"rules.ll").write_text("\n".join(ir)+"\n")
        Path(d,"data.s").write_text("\n".join(test)+"\n")
        Path(d,"main.c").write_text("""
typedef unsigned long U;
extern const struct Row { U (*fn)(U,U,U); U x,y,z,expected; } rows[];
int compare(void) {
    for(unsigned i=0;i<COUNT;i++) {
        const struct Row *r=rows+i;
        if(r->fn(r->x,r->y,r->z)!=r->expected) return 1;
    }
    return 0;
}
""")
        for src in ("data.s","rules.ll","main.c"):
            extra = [] if src=="data.s" else ["-O2", f"-DCOUNT={count}"]
            subprocess.run(["clang","--target="+t+"-linux-gnu",flags[arch],*extra,
                            "-c",src,"-o",src+".o"],cwd=d,check=True)
        subprocess.run(["ld.lld","-static","data.s.o","rules.ll.o","main.c.o"],cwd=d,check=True)
        subprocess.run(["qemu-"+t,"./a.out"],cwd=d,check=True,timeout=60)
    print(arch,len(rules),count,"passed")


if __name__ == "__main__":
    verify(*sys.argv[1:])
