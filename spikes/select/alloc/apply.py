"""Use the same productions with fixed and allocator-chosen operands."""
from collections import Counter
from pathlib import Path
import re
import subprocess
import sys
from mine import forests, OPS, REGS

TRIPLE = dict(rv64="riscv64", a64="aarch64", x64="x86_64")


def template(arch, asm, tie, n):
    # Register roles come from the distinct physical witnesses used by synth.
    names = REGS[arch].split()
    slots = {}
    for j, name in enumerate(names[:n+1]):
        if tie >= 0 and j == tie+1:
            continue
        slot = "$" + str(j)
        if arch == "rv64":
            slots["a"+str(j)] = slot
        elif arch == "a64":
            slots[name] = slot
            slots["w"+str(j)] = "${%d:w}" % j
        else:
            slots["%"+name] = slot
            slots["%e"+name[1:]] = "${%d:k}" % j
            slots[("%al", "%dil", "%sil", "%dl")[j]] = "${%d:b}" % j
    if arch == "x64":
        asm = asm.partition("#")[0].replace("$", "$$").rstrip()
    seen = set()

    def sub(m):
        reg = m[0]
        seen.add(reg)
        return slots[reg]

    regex = {"x64": r"%\w+", "a64": r"\b[wx]\d+\b", "rv64": r"\ba\d+\b"}
    result = re.sub(regex[arch], sub, asm)
    used = {int(re.search(r"\d+", slots[r])[0]) for r in seen}
    expected = set(range(n+1))
    if tie >= 0:
        expected.remove(tie+1)
    if used != expected:
        raise ValueError(asm)
    return result


def load(arch, db, materializers=False):
    rows = [line.split(maxsplit=4) for line in Path(db).read_text().splitlines()]
    args = ["llvm-mc", "--disassemble", "--triple="+TRIPLE[arch]]
    if arch == "rv64":
        args.append("--mattr=+m,+zba,+zbb,+zbs")
    data = "".join(" ".join(hex(b) for b in bytes.fromhex(row[3]))+"\n" for row in rows)
    p = subprocess.run(args, input=data, text=True, capture_output=True, check=True)
    if p.stderr:
        raise ValueError(p.stderr)
    code = [s.strip() for s in p.stdout.splitlines() if s.strip() and s.strip() != ".text"]
    instructions = iter(code)
    for target, key, tie, raw, _ in rows:
        count = len(raw)//8 if materializers and arch != "x64" else 1
        if target != arch:
            raise ValueError("wrong database")
        terms = key.split(",")
        body = [template(arch, next(instructions), int(tie), terms.count("r")) for _ in range(count)]
        yield terms, int(tie), r"\0A\09".join(body)
    if next(instructions, None) is not None:
        raise ValueError("unexpected extra instructions")


def encode(nodes):
    ids = {}
    parts = []
    for v, (op, x, y, _, single) in nodes.items():
        parts.append(op)
        for s in (x, y):
            parts.append(ids.get(s, "r") if s.startswith("%") else s)
        if single:
            ids[v] = "@"+str(len(parts)//3-1)
    return " ".join(parts)


def asm_call(arch, dst, args, tie, asm, fixed):
    names = REGS[arch].split()
    fields = ["{"+v+"}" if fixed else "r" for v in names[:len(args)+1]]
    fields[0] = "=" + fields[0]
    if tie >= 0:
        fields[tie+1] = "0"
    if arch == "x64":
        fields.append("~{flags}")
    params = ", ".join("i64 "+v for v in args)
    return f'  {dst} = call i64 asm "{asm}", "{",".join(fields)}"({params})'


def select(nodes, plan, rules):
    skipped = set()
    for v, i in reversed(list(zip(nodes, plan, strict=True))):
        if i < 0 or v in skipped:
            continue
        key, tie, asm = rules[i]
        tokens, args = iter(key), []

        def walk(s):
            t = next(tokens)
            if t == "r":
                assert s.startswith("%")
                args.append(s)
            elif t in OPS:
                op, x, y, _, single = nodes[s]
                assert t == op and (s == v or single)
                skipped.add(s)
                walk(x)
                walk(y)
            else:
                assert t == s
        walk(v)
        yield v, args, tie, asm, len(key)//2


def run(arch, db, directory, files):
    rules = list(load(arch, db))
    header = "\n".join(" ".join(r[0]) for r in rules) + "\n\n"
    for f in map(Path, files):
        lines = f.read_text().splitlines()
        if not any(s.startswith(f'target triple = "{TRIPLE[arch]}-') for s in lines):
            raise ValueError(f)
        blocks = [b for b in forests(lines) if b]
        data = header + "".join(encode(b)+"\n" for b in blocks)
        out = subprocess.check_output(["build/cover"], input=data, text=True)
        modes = {m: lines.copy() for m in ["fixed", "free", "fused"]}
        counts = Counter()
        for b, row in zip(blocks, out.splitlines(), strict=True):
            for v, args, tie, asm, size in select(b, map(int, row.split()), rules):
                counts[size] += 1
                for mode, text in modes.items():
                    if mode != "fused" or size > 1:
                        # Keep numbered definitions. LLVM deletes unused children.
                        text[b[v][3]] = asm_call(arch, v, args, tie, asm, mode == "fixed")
        print(f.name, sum(map(len, blocks)), sorted(counts.items()))
        for mode, text in modes.items():
            dest = Path(directory)/mode/f.name
            if dest.resolve() == f.resolve():
                raise ValueError("use separate output")
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_text("\n".join(text)+"\n")


if __name__ == "__main__":
    run(*sys.argv[1:4], sys.argv[4:])
