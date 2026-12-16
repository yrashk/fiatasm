"""Discover byte equality and bit packing for scalar integer mask consumers."""

from itertools import product
from pathlib import Path
import subprocess
import tempfile

import z3

from function_dag import means
from function_folds import run


def comparison(arch):
    # Each candidate must implement equality for two arbitrary vector inputs.
    # Check both halves independently, allowing no dependencies on other state.
    x = arch == "x64"
    lib = means.Lib(f"lib/{arch}.fi", "lib/gen/x64-sse.fi" if x else "lib/gen/a64-simd.fi")
    bank, src = ("xmm", 1) if x else ("freg", 4)
    shape = ["xmm", "xmm"] if x else ["v16b"] * 3
    for rule in lib.rules:
        if not rule.meaning or len(rule.pat) != 2 * len(shape):
            continue
        if [p[2] for p in rule.pat if p[0] == "cap"] != shape:
            continue
        stmt = rule.head + (" xmm0, xmm1" if x else " v0.16b, v0.16b, v4.16b")
        # A mixed lane sample eliminates arithmetic, FP and wider comparisons.
        machine = means.Machine(lib)
        machine.R[bank][src] = 0x0100010001000100
        machine.run(lib.bind(*lib.find(stmt)), 0, 4)
        if machine.R[bank][0] != 0x00ff00ff00ff00ff or any(machine.S.values()):
            continue
        ((guard, state, _, trap),) = run(lib, stmt)
        if guard or trap or state.undef_when or state.mem != "init_mem" or state.scalars:
            continue
        # A register can be read without being written. Conservatively
        # reserve every changed half and reject any other state effects.
        writes = {(file, i) for (file, i), value in state.regs.items()
                  if state.term(value) != f"init_{file}{i}"}
        if any(file not in (bank, bank + "h") for file, i in writes):
            continue
        changed = sum(1 << i for i in {i for file, i in writes})
        if changed != 1:  # only the destination, never the broadcast source
            continue
        solver = z3.SolverFor("QF_BV")
        solver.set(rlimit=100000)
        wrong = []
        for file in (bank, bank + "h"):
            a, b, out = z3.BitVecs("a b out", 64)
            expr = state.term(state.get(file, 0))
            actual = z3.parse_smt2_string(
                f"(assert (= out {expr}))",
                decls={f"init_{file}0": a, f"init_{file}{src}": b, "out": out},
            )[0].arg(1)
            lanes = [z3.If(z3.Extract(i+7, i, a) == z3.Extract(i+7, i, b),
                           z3.BitVecVal(255, 8), z3.BitVecVal(0, 8)) for i in range(0, 64, 8)]
            wrong.append(actual != z3.Concat(*reversed(lanes)))
        solver.add(z3.Or(*wrong))
        if solver.check() == z3.unsat:
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "simd.fi"
                path.write_text("\n".join(Path(f).read_text() for f in lib.paths))
                answer = subprocess.check_output(["build/fiat", "--probe", path],
                                                 input=f"0\t{stmt}\n", text=True)
            line = answer.split("READY\n")[1]
            if not line.startswith("OK "):
                raise ValueError(stmt)
            code = bytes.fromhex(line.split()[1])
            if len(code) != 4 or (x and code[:2] + code[3:] != bytes.fromhex("660fc1")):
                raise ValueError(stmt)
            return (code[2] if x else int.from_bytes(code, "little")), changed
    raise ValueError(arch)


def pack(n):
    # Each bit carries the index of an independent equality predicate.
    # LD2 deinterleaves halfwords, LD4 bytes. SRI, SLI and SHRN only
    # copy bits, so equality of these labels covers all predicate values.
    unit = 2 if n == 2 else 1
    start = [(j, tuple((i // unit * n + j) * unit + i % unit
                       for i in range(16) for _ in range(8))) for j in range(n)]
    goal = tuple(i * n // 4 for i in range(64))
    best = None

    def visit(rows, ops, self_used=False):
        nonlocal best
        if best and len(ops) >= len(best):
            return
        width = len(rows[0][1])
        if len(rows) == 1 and width == 64:
            reg, bits = rows[0]
            if bits == goal:
                best = ops + [0x9e660000 | (reg << 5)]  # fmov x0, dN
            return
        # Each remaining merge consumes one register. Narrowing is mandatory.
        if best and len(ops) + len(rows) + (width == 128) >= len(best):
            return
        if width == 128:
            for k in range(1, 9):
                narrow = [(r, tuple(v[i + k + b] for i in range(0, 128, 16)
                                    for b in range(8))) for r, v in rows]
                words = [0x0f008400 | ((16 - k) << 16) | r * 33 for r, _ in rows]
                visit(narrow, ops + words, self_used)
        if len(rows) == 1 and self_used:
            return
        pairs = list(zip(rows[::2], rows[1::2])) if len(rows) > 1 else [(rows[0], rows[0])]
        for left, k in product((False, True), range(1, 8)):
            merged, words = [], []
            for pair in pairs:
                (d, a), (s, b) = pair if left else reversed(pair)
                op = (0x2f005400 | ((8 + k) << 16)) if left else (0x2f004400 | ((16 - k) << 16))
                words.append(op | ((width == 128) << 30) | (s << 5) | d)
                bits = tuple(a[i] if i % 8 < k else b[i-k] for i in range(width)) if left else tuple(
                    a[i] if i % 8 >= 8-k else b[i+k] for i in range(width))
                merged.append((d, bits))
            visit(merged, ops + words, len(rows) == 1)

    visit(start, [])
    if not best:
        raise ValueError(n)
    return best


def generate():
    print("// Generated by tools/llvm_masks.py. Do not edit.")
    sse, writes = comparison("x64")
    print(f"static constexpr unsigned compareSSE = {sse:#x};")
    # The address and scalar inputs are read-only. The load writes XMM0,
    # the broadcast writes XMM1 and PMOVMSKB defines the scalar result.
    print(f"static constexpr unsigned maskXmmWrites = {writes | 1 | 2:#x};")
    neon, writes = comparison("a64")
    print(f"static constexpr unsigned compareNEON = {neon:#x};")
    for n in (1, 2, 4):
        ops = pack(n)
        # LDn and the compares write V0..V(n-1). Each packing instruction
        # writes Rd. The final FMOV instead defines the scalar result.
        changed = (1 << n) - 1
        for i in range(n):
            changed |= writes << i
        for word in ops[:-1]:
            changed |= 1 << (word & 31)
        if changed & ~0xf or ops[-1] & 31:
            raise ValueError("pack clobbers broadcast or has a fixed scalar destination")
        print(f"static constexpr unsigned pack{n}[] = {{" + ", ".join(map(hex, ops)) + "};")


if __name__ == "__main__":
    generate()
