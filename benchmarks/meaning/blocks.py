"""Frozen sampling, proof and execution protocol for x86-64 block selection."""
import argparse
from collections import Counter, defaultdict
import csv
from hashlib import sha256
from pathlib import Path
import re
from statistics import geometric_mean, median
import subprocess as sp
import sys

sys.path.insert(0, "tools")
from llvm_block_oracle import PATHS, parse, solve, wrapper, verify

MODES = ("fiat", "clang", "oracle", "greedy")


def sample(paths):
    counts, pool = Counter(), defaultdict(list)
    rows = sp.check_output(["build/oracle-blocks", *paths], text=True)
    for row in rows.splitlines():
        name, block = row.split("\t")
        if "|" not in block:
            counts[block] += 1
            continue
        try:
            _, nodes, reads = parse(block)
        except ValueError as e:
            counts[str(e)] += 1
            continue
        group = ("read" if reads else "alu") + ("-long" if len(nodes) >= 4 else "-short")
        counts["eligible."+group] += 1
        digest = sha256(("98/"+name+"/"+block).encode()).hexdigest()
        pool[group].append((digest, name, block))
    print("census", sum(counts.values()), sorted(counts.items()))
    for group in sorted(pool):
        for _, name, block in sorted(pool[group])[:12]:
            yield group, name, block


def generated():
    rows = [
        "0 |gep 64 a0 -8;load 32 v1;eq 32 v2 0;",
        "0 64 |load 64 a0;ult 64 a1 v1;",
        "0 64 |load 64 a0;sgt 64 v1 a1;",
        "64 64 |add 64 a0 a1;mul 64 v1 7;xor 64 v2 v1;",
        "64 64 |shl 64 a0 3;add 64 a1 v1;",
        "64 64 |mul 64 a0 123456789123;xor 64 a1 123456789123;sub 64 v1 v2;",
        "64 64 64 |xor 64 a0 a1;sub 64 a2 a1;add 64 v1 v2;and 64 v3 v2;",
        "0 |load 8 a0;zext 64 v1;add 64 v2 91;",
        "64 |trunc 32 a0;lshr 32 v1 17;zext 64 v2;",
        "8 8 |xor 8 a0 a1;ne 8 v1 -1;",
        "32 32 |add 32 a0 a1;sle 32 v1 77;",
        "64 |add 64 a0 0;xor 64 v1 0;",
    ]
    assert not verify(rows[0], ["cmp4 [rdi + 0], 0", "sete al", "movzx rax, al"])
    assert not verify(rows[0], ["cmp8 [rdi + -8], 0", "sete al", "movzx rax, al"])
    assert not verify(rows[4], ["add rdi, rsi", "mov rax, rdi"])
    return [("test", str(i), line) for i, line in enumerate(rows)]


def encode(root, plans, mode):
    source = root/"forms.fi"
    source.write_text("".join(f'include "{Path(p).resolve()}"\n' for p in PATHS))
    stmts = sorted({"ret"} | {s for seq in plans for s in seq})
    codes = {}
    for start in range(0, len(stmts), 64):
        batch = stmts[start:start+64]
        lines = sp.check_output(["build/fiat", "--probe", source], text=True,
                                input="".join(f"0\t{s}\n" for s in batch))
        for stmt, line in zip(batch, lines.split("READY\n")[1].splitlines(), strict=True):
            assert line.startswith("OK "), (stmt, line)
            codes[stmt] = bytes.fromhex(line.split()[1])
    asm = [".text"]
    for i, code in enumerate(plans):
        raw = b"".join(codes[s] for s in (*code, "ret"))
        asm.extend([".p2align 4", f".globl f{i}", f"f{i}:", ".byte "+",".join(map(str, raw))])
    sp.run(["clang", "-c", "-xassembler", "-", "-o", root/(mode+".o")],
           input="\n".join(asm)+"\n", text=True, check=True)


def measure(root, mode, count):
    obj = root/(mode+".o")
    text = sp.check_output(["llvm-objdump", "-d", obj], text=True)
    (root/(mode+".dis")).write_text(text)
    bodies, sizes = {}, Counter()
    i = None
    for line in text.splitlines():
        if m := re.search(r"<f(\d+)>:", line):
            i = int(m[1])
            bodies[i] = []
        elif i is not None and (m := re.match(r"\s*\w+:\s+((?:[0-9a-f]{2} )*[0-9a-f]{2})\s+(.+)", line)):
            sizes[i] += len(m[1].split())
            insn = m[2].strip()
            if insn.startswith("ret"):
                i = None
            else:
                bodies[i].append(insn)
    assert i is None and len(bodies) == count and len(sizes) == count
    asm = []
    for j in range(count):
        if bodies[j]:
            asm.extend([f"# LLVM-MCA-BEGIN f{j}", *bodies[j], "# LLVM-MCA-END"])
    out = sp.check_output(["llvm-mca", "-mcpu=sapphirerapids", "-iterations=100",
                           "-instruction-info=false", "-resource-pressure=false"],
                          input="\n".join(asm)+"\n", text=True)
    (root/(mode+".mca")).write_text(out)
    cycles = iter(map(int, re.findall(r"Total Cycles:\s+(\d+)", out)))
    results = [(sizes[j], len(bodies[j])+1, next(cycles)/100 if bodies[j] else 0)
               for j in range(count)]
    assert next(cycles, None) is None
    sp.check_call(["llvm-objcopy", "--prefix-symbols="+mode, obj, root/(mode+"-named.o")])
    return results


def main(root, paths):
    root.mkdir(exist_ok=True, parents=True)
    selected = list(sample(paths)) if paths else generated()
    (root/"sample.txt").write_text("".join(f"{g} {n} {b}\n" for g, n, b in selected))
    rows, plans, greedy = [], [], []
    ir = ['target triple = "x86_64-unknown-linux-gnu"']
    for group, name, block in selected:
        try:
            code, stats = solve(block)
            base, _ = solve(block, True)
        except ValueError as e:
            if not paths:
                raise
            print("unsolved", name, str(e))
            continue
        ir.append(wrapper(block, "f"+str(len(rows))))
        plans.append(code)
        greedy.append(base)
        rows.append((group, name, block, *stats, "; ".join(code)))
    assert rows
    print("solved", len(rows), "of", len(selected), flush=True)
    src = root/"batch.ll"
    src.write_text("\n".join(ir)+"\n")
    bc = root/"batch.bc"
    sp.check_call(["llvm-as", src, "-o", bc])
    sp.check_call(["build/llvm-object", "tools/llvm_covers.json", bc, root/"fiat.o"],
                  stderr=(root/"fiat.log").open("w"))
    sp.check_call(["clang", "-O2", "-fno-pic", "-c", bc, "-o", root/"clang.o"])
    encode(root, plans, "oracle")
    encode(root, greedy, "greedy")
    results = [measure(root, m, len(rows)) for m in MODES]
    decls, table, widths = [], [], []
    for j, row in enumerate(rows):
        names = [f"{m}f{j}" for m in MODES]
        decls.append("extern Fn " + ", ".join(names) + ";")
        table.append("{" + ", ".join(names) + "}")
        widths.append("{" + ",".join(row[2].split("|")[0].split()) + "}")
    (root/"cases.h").write_text("\n".join(decls)+
        "\nstatic Fn *const cases[][4] = {"+",".join(table)+"};\n"+
        "static unsigned widths[][4] = {"+",".join(widths)+"};\n")
    exe = root/"bench"
    sp.check_call(["clang", "-O2", "-no-pie", "-I", root, "benchmarks/meaning/block_driver.c",
                   *(root/(m+"-named.o") for m in MODES), "-o", exe])
    with (root/"results.csv").open("w") as f:
        writer = csv.writer(f)
        writer.writerow(["group", "source", "block", "score", "work", "expansions", "pruned",
                         "attempt", "program", *(m+"_"+k for m in MODES for k in ("bytes", "insns", "mca"))])
        for j, row in enumerate(rows):
            writer.writerow([*row, *(v for result in results for v in result[j])])
    timing(root)


def timing(root):
    rows = list(csv.DictReader((root/"results.csv").open()))
    for trial in range(3):
        raw = sp.check_output([root/"bench"], text=True)
        (root/f"trial{trial}.txt").write_text(raw)
        data = {}
        for line in raw.splitlines():
            i, r, m, ns = map(int, line.split())
            data[i, r, m] = ns
        for m, mode in enumerate(MODES):
            for i, row in enumerate(rows):
                row[f"{mode}_{trial}"] = median(data[i, r, m] for r in range(16)) / 131072
        ratios = [[float(row[f"oracle_{trial}"])/float(row[f"{m}_{trial}"]) for row in rows]
                  for m in ("fiat", "clang", "greedy")]
        print("trial", trial, *(round(geometric_mean(r), 4) for r in ratios),
              "nonwins", sum(v >= 1 for v in ratios[0]))
    with (root/"measured.csv").open("w") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("inputs", type=Path, nargs="*")
    parser.add_argument("--retime", action="store_true")
    args = parser.parse_args()
    if args.retime:
        timing(args.root)
    else:
        main(args.root, args.inputs)
