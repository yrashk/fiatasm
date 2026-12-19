"""Instantiate holes in Fiat witnesses and index the resulting semantic functions."""

from collections import defaultdict
from pathlib import Path
import re
import subprocess
import sys
import z3
import means
from mine import OPS, REGS, forests
from check import evaluate, MASK
from discover import symbolic

X, Y = z3.BitVecs("X Y", 64)
samples = (0, 1, MASK, 0x5C2078A189AB42CD)


def shape(op, x, y):
    return (op, *("r" if s.startswith("%") else s for s in (x, y)))


def meaning(lib, arch, stmt, tie, size, arity):
    dest, src, *_ = [lib.reg(r)[2] for r in REGS[arch].split()]
    ir = lib.bind(*lib.find(stmt), labels={"$": 0})
    regs = {("reg", dest if tie == 0 else src): "X"} if arity else {}
    paths = means.Smt(lib, regs=regs).run(ir, 0, size)
    if len(paths) != 1:
        return None
    cond, state, pc, trap = paths[0]
    allowed = set("cf pf af zf sf of".split()) if arch == "x64" else set()
    if (
        cond
        or trap
        or pc != size
        or state.undef_when
        or state.mem != "init_mem"
        or state.scalars.keys() - allowed
    ):
        return None
    for reg, val in state.regs.items():
        if reg != ("reg", dest) and val != regs.get(
            reg, 0 if reg[1] == lib.files[reg[0]][1] else None
        ):
            return None
    term = state.term(state.get("reg", dest))
    if "init_" in term or "undef_" in term or (not arity and "X" in term):
        return None
    return z3.parse_smt2_string(f"(assert (= Y {term}))", decls={"Y": Y, "X": X})[0].arg(1)


def equal(expr, key):
    diff = z3.simplify(expr != symbolic(key, [X]))
    if z3.is_false(diff):
        return True
    solver = z3.Solver()
    solver.set(rlimit=50000)
    solver.add(diff)
    return solver.check() == z3.unsat


def bind(arch, db, seed, files, collect=None):
    lib = means.Lib(f"lib/{arch}.fi")
    wanted = {
        shape(*row[:3])
        for file in files
        for b in forests(Path(file).read_text().splitlines())
        for row in b.values()
    }
    if not files:
        # A frozen index for the unseen-module experiment. No test values.
        wanted = {
            (op, "r", str(n))
            for op in OPS
            for n in (range(64) if op in OPS[6:] else range(-64, 65))
        }
    literals = {int(t) for k in wanted for t in k[1:] if t != "r"}
    index = defaultdict(list)
    for k in sorted(wanted):
        if k.count("r") == 1:
            index[tuple(evaluate(k, [x]) for x in samples)].append(k)
    known, forms = {}, set()
    for file in (db, seed):
        for row in Path(file).read_text().splitlines():
            a, key, tie, code, stmt = row.split(maxsplit=4)
            assert a == arch
            k = tuple(key.split(","))
            if len(k) == 3:
                known.setdefault(k, row)
            if len(k) == 1 or (len(k) == 3 and k.count("r") == 1):
                for m in re.finditer(r"(?<![\w.])-?\d+\b", stmt):
                    forms.add((k.count("r"), int(tie), stmt[: m.start()] + "{}" + stmt[m.end() :]))
    if collect:
        for row in known.values():
            collect(lib, row)
    # Vary one slot at a time. Try small fields and parameters produced by
    # executing learned register operations on the literal and probe values.
    domain = set(range(-64, 65)) | literals
    for op, x, y in sorted(known):
        if x == y == "r":
            for k in literals:
                for v in (0, 1, MASK):
                    n = evaluate((op, x, y), [v, k & MASK])
                    domain.add(n if n < 1 << 63 else n - (1 << 64))
    if not files:
        domain = set(range(-64, 65))
    trials = [
        (arity, tie, form.format(k))
        for arity, tie, form in sorted(forms)
        for k in sorted(domain if arity else literals)
    ]
    requests = "".join(f"0 \t{s}\n" for _, _, s in trials)
    replies = (
        subprocess.check_output(
            ["build/fiat", "--probe", f"lib/{arch}.fi"], input=requests, text=True
        )
        .split("READY\n")[1]
        .splitlines()
    )
    for (arity, tie, stmt), reply in zip(trials, replies, strict=True):
        if not reply.startswith("OK "):
            continue
        code = reply.split()[1]
        size = len(code) // 2
        if arity and arch != "x64" and size != 4:
            continue
        expr = meaning(lib, arch, stmt, tie, size, arity)
        if expr is None:
            continue
        vals = tuple(
            z3.simplify(z3.substitute(expr, (X, z3.BitVecVal(x, 64)))).as_long()
            for x in samples[: 4 if arity else 1]
        )
        if arity:
            candidates = index.get(vals, [])
        else:
            n = vals[0] if vals[0] < 1 << 63 else vals[0] - (1 << 64)
            candidates = [(str(n),)] if n in literals else []
        for k in candidates:
            if (collect or k not in known) and equal(expr, k):
                row = f"{arch} {','.join(k)} {tie} {code} {stmt}"
                known.setdefault(k, row)
                if collect:
                    collect(lib, row)
    for k, row in sorted(known.items()):
        print(row)
    print(
        arch,
        len(forms),
        "forms",
        len(trials),
        "bindings",
        len(known),
        "accepted entries",
        len(wanted - known.keys()),
        "residual shapes",
        file=sys.stderr,
    )


if __name__ == "__main__":
    bind(*sys.argv[1:4], sys.argv[4:])
