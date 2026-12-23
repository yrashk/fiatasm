"""Lower selected chains through distinct SSA outputs, preserving tied operands."""
from collections import Counter
from pathlib import Path
import hashlib
import json
import subprocess
import sys
from apply import TRIPLE, asm_call, encode, load, select
from mine import forests


def costs(atoms, program):
    # One instruction costs four ticks. Estimate the extra live values that
    # must survive a step and the external inputs that may need tied copies.
    tied, pressure = 0, 0
    for j, (idx, refs) in enumerate(program):
        tie = atoms[idx][1]
        future = {v for _, args in program[j+1:] for v in args}
        if tie >= 0 and refs[tie] >= 0:
            tied |= 1 << refs[tie]
            pressure += 2 * (refs[tie] in future)
        pressure += sum(v >= -j for v in future)
    return len(program)*4+pressure, tied


def emit(arch, atoms, program, dst, args):
    values = dict(enumerate(args))
    lines = []
    for i, (idx, refs) in enumerate(program, 1):
        name = dst if i == len(program) else f"%chain.{dst[1:]}.{i}"
        key, tie, asm = atoms[idx]
        if len(refs) != key.count("r"):
            raise ValueError("arity mismatch")
        lines.append(asm_call(arch, name, [values[v] for v in refs], tie, asm, False))
        values[-i] = name
    return "\n".join(lines)


def read(arch, db, table):
    data = json.loads(Path(table).read_text())
    if data["sha256"] != hashlib.sha256(Path(db).read_bytes()).hexdigest():
        raise ValueError("wrong basis")
    return list(load(arch, db)), data["rules"]


def lower(arch, db, table, directory, files):
    atoms, rules = read(arch, db, table)
    # Keep the same rule set for the two ablations.
    cuts = [(k, i, "") for i, (k, _) in enumerate(rules)]
    blocks, lines, owners = [], {}, []
    for path in map(Path, files):
        text = path.read_text()
        if '%chain.' in text or f'target triple = "{TRIPLE[arch]}-' not in text:
            raise ValueError(path)
        lines[path] = text.splitlines()
        for nodes in forests(lines[path]):
            if nodes:
                blocks.append(nodes)
                owners.append(path)
    body = "".join(encode(b)+"\n" for b in blocks)
    for mode in ("neutral", "priced"):
        header = []
        for key, prog in rules:
            cost, mask = costs(atoms, prog) if mode=="priced" else (4*len(prog), 0)
            header.append(f"!{cost} {mask} "+ " ".join(key))
        data = "\n".join(header)+"\n\n"+body
        run = subprocess.run(["build/cover"], input=data, capture_output=True, text=True, check=True)
        print(arch, mode, run.stderr.strip())
        out = {p: row.copy() for p, row in lines.items()}
        stats = Counter()
        for path, b, row in zip(owners, blocks, run.stdout.splitlines(), strict=True):
            for dst, args, idx, _, size in select(b, map(int, row.split()), cuts):
                prog = rules[idx][1]
                stats[path.name, size, len(prog)] += 1
                out[path][b[dst][3]] = emit(arch, atoms, prog, dst, args)
        for path, text in out.items():
            dest = Path(directory)/mode/path.name
            if dest.resolve() == path.resolve():
                raise ValueError("use a separate output directory")
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_text("\n".join(text)+"\n")
        for (file, n, k), count in sorted(stats.items()):
            print(arch, mode, file, n, k, count)


if __name__ == "__main__":
    lower(*sys.argv[1:5], sys.argv[5:])
