"""Measure a frozen RV64 oracle against Fiat and LLVM on identical bitcode."""

import argparse
import csv
from functools import cache
from pathlib import Path
import re
import subprocess as sp
import sys

sys.path.insert(0, "tools")
from llvm_oracle import corpus, discover, emit, encode, solve

CC = ["clang", "-target", "riscv64-linux-gnu", "-march=rv64imfd", "-mabi=lp64d",
      "-ffreestanding", "-fno-pic", "-fno-stack-protector", "-O2"]


def generate(root, regions, lines):
    ir = ['target triple = "riscv64-unknown-linux-gnu"']
    ret = "jalr x0, x1, 0"
    codes = encode("rv64", sorted({ret} | {s for row in lines for s in row}))
    asm = [".text"]
    for i, region in enumerate(regions):
        ir.append(f"define i64 @r{i}(i64 %v0, i64 %v1) {{")
        for j, (op, a, b) in enumerate(region, 2):
            ir.append(f"%v{j} = {op} i64 %v{a}, %v{b}")
        ir.extend([f"ret i64 %v{len(region)+1}", "}"])
        asm.extend([f".globl r{i}", f"r{i}:"])
        for stmt in lines[i] + [ret]:
            assert len(codes[stmt]) == 4
            asm.append(".insn 4, 0x" + codes[stmt][::-1].hex())
    sp.run(["llvm-as", "-o", root/"raw.bc"], input="\n".join(ir), text=True, check=True)
    sp.run([*CC[:5], "-xassembler", "-c", "-", "-o", root/"oracle.o"],
           input="\n".join(asm)+"\n", text=True, check=True)
    sp.check_call(["opt", "-O2", root/"raw.bc", "-o", root/"opt.bc"])
    for mode in ("raw", "opt"):
        bc = root/f"{mode}.bc"
        with open(root/f"{mode}.log", "w") as log:
            sp.check_call(["build/llvm-object", "--no-regional", "tools/llvm_covers.json", bc,
                           root/f"fiat_{mode}.o"], stderr=log)
        sp.check_call(["llc", "-O2", "-mattr=+m,+f,+d", "-target-abi=lp64d", "-filetype=obj",
                       bc, "-o", root/f"llvm_{mode}.o"])


def execute(root, regions, objects):
    driver = ['typedef unsigned long U;', '#include "linux.h"', 'typedef U Fn(U,U);']
    for i in range(len(regions)):
        driver.append(f"extern Fn r{i};")
    driver += ["static Fn *const f[] = {" + ",".join(f"r{i}" for i in range(len(regions))) + "};",
               """int main(void) {
    for (U i=0; i<sizeof(f)/sizeof(*f); ++i) {
      U values[512];
      for (U j=0; j<512; ++j) {
        U x = j<64 ? 1UL<<j : random64();
        U y = j<64 ? ~x : random64();
        values[j] = f[i](x,y);
      }
      if (invoke(WRITE,1,(long)values,sizeof(values))!=sizeof(values)) return 1;
    }
    return 0;
}"""]
    sp.run([*CC, "-Ibenchmarks/meaning", "-xc", "-c", "-", "-o", root/"driver.o"],
           input="\n".join(driver), text=True, check=True)
    expected = None
    for name in objects:
        sp.check_call(["ld.lld", "-static", "--no-relax", root/"driver.o", root/f"{name}.o",
                       "-o", root/name])
        data = sp.check_output(["qemu-riscv64", root/name])
        assert len(data) == 4096*len(regions)
        if expected is None:
            expected = data
        assert data == expected, name


def disassemble(path):
    text = sp.check_output(["llvm-objdump", "--mattr=+m", "-d", "-M", "no-aliases,numeric",
                            "--no-show-raw-insn", path], text=True)
    result = {}
    for line in text.splitlines():
        if m := re.search(r"<r(\d+)>:", line):
            row = result[int(m[1])] = []
        elif m := re.match(r"\s*[0-9a-f]+:\s+(.+)", line):
            if not row or row[-1] != "jalr x0, 0x0(x1)":
                row.append(" ".join(m[1].split()))
    for row in result.values():
        assert row.pop() == "jalr x0, 0x0(x1)", row
    return result


def mca(bodies):
    # Keep each leaf separate. Repeated iterations expose carried dependencies.
    asm = []
    for i, body in enumerate(bodies):
        if body:
            asm.extend([f"# LLVM-MCA-BEGIN r{i}", *body, "# LLVM-MCA-END"])
    if not asm:
        return [0]*len(bodies)
    text = sp.check_output(["llvm-mca", "-mattr=+m", "-mtriple=riscv64", "-mcpu=sifive-u74",
                            "-iterations=100", "-instruction-info=false", "-resource-pressure=false"],
                           input="\n".join(asm)+"\n", text=True)
    cycles = iter(map(int, re.findall(r"Total Cycles:\s+(\d+)", text)))
    result = [next(cycles) if body else 0 for body in bodies]
    assert next(cycles, None) is None
    return result


def measure(lib, root, regions, answers, objects):
    @cache
    def price(stmt):
        # RV64 base forms here have a single cost per mnemonic.
        head = stmt.split()[0]
        rules = [m for m in lib.meanings() if m.head == head and m.rule]
        assert len(rules) == 1, stmt
        rule = rules[0].rule
        note = Path(rule.file).read_text().splitlines()[int(rule.where.rsplit(":", 1)[1])-2]
        assert note.startswith("@cost "), stmt
        return int(note.split()[1])

    rows = [dict(region=i, size=len(r), lower=l, upper=u)
            for i, (r, (_, l, u)) in enumerate(zip(regions, answers))]
    for name in objects:
        code = disassemble(root/f"{name}.o")
        bodies = []
        for i, row in enumerate(rows):
            lines = code[i]
            body = [s for s in lines if not re.match(r"(sd|ld) .*\(x2\)$|addi x2, x2,", s)]
            core = [s for s in body if not re.fullmatch(r"addi x\d+, x\d+, 0x0", s)]
            for suffix, seq in [("full", lines), ("body", body), ("core", core)]:
                row[name+"_"+suffix] = sum(map(price, seq))
            if name == "oracle":
                assert row[name+"_full"] == row["upper"]
            bodies.append(body)
        for row, cycles in zip(rows, mca(bodies), strict=True):
            row[name+"_cycles"] = cycles
    with open(root/"regions.csv", "w") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print("regions", len(rows), "exact", sum(r["lower"] == r["upper"] for r in rows))
    for name in objects:
        print(name, *(sum(r[name+"_"+s] for r in rows) for s in ("full","body","core","cycles")))
        winners = [r for r in rows if r[name+"_body"] > r["upper"]]
        print("wins", len(winners), "modeled faster/equal/slower",
              [sum((r[name+"_cycles"]-r["oracle_cycles"])*sign > 0 if sign else
                   r[name+"_cycles"] == r["oracle_cycles"] for r in winners)
               for sign in (1,0,-1)])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--count", type=int, default=32)
    parser.add_argument("--seed", type=int, default=88)
    args = parser.parse_args()
    if args.count < 1:
        parser.error("--count must be positive")
    root = args.root
    root.mkdir(exist_ok=True, parents=True)
    lib, forms, sources = discover()
    regions = list(corpus(sources, args.count, args.seed))
    answers, counts, proofs = solve(lib, forms, sources, regions)
    print("DAGs", counts, "queries", proofs, flush=True)
    lines = [emit(lib, forms, plan) for plan, _, _ in answers]
    generate(root, regions, lines)
    objects = ["oracle", "fiat_raw", "llvm_raw", "fiat_opt", "llvm_opt"]
    execute(root, regions, objects)
    measure(lib, root, regions, answers, objects)


if __name__ == "__main__":
    main()
