"""Derive x64 comparison operand representations and flag consumers offline."""

from pathlib import Path
import subprocess
import tempfile

import z3

from llvm_memory import BASE, MEM, cost, encode, load, means, prove, read_sizes, run
from llvm_predicates import X, Y, binary_domains, conditions

PATHS = ("lib/x64.fi", "tools/fm/x64_operands.fi")
PRED = "eq ne ugt uge ult ule sgt sge slt sle".split()


def encoding(src, lib, head, bank, mem, n):
    # Infer the one-byte opcode and validate the emitter's ModRM convention.
    def names(cls):
        return sorted((i, name) for name, (kind, i) in lib.regs.items() if kind == cls)

    cases = {}
    for d, dst in names(bank):
        for s, rhs in names("reg" if mem else bank):
            field, base = (d, s) if mem else (s, d)
            stmt = head + " " + dst + ", " + (f"[{rhs} + 8]" if mem else rhs)
            rex = (72 if n == 8 else 64) | ((field >> 3) << 2) | (base >> 3)
            mod = (64 if mem else 192) | ((field & 7) << 3) | (base & 7)
            tail = [mod]
            if mem:
                if base & 7 == 4:
                    tail.append(36)
                tail.append(8)
            cases[stmt] = (bytes(([102] if n == 2 else []) + [rex]), bytes(tail))
    lines = subprocess.check_output(["build/fiat", "--probe", src], text=True,
                                    input="".join(f"0\t{s}\n" for s in cases))
    ops = set()
    for (prefix, tail), line in zip(cases.values(), lines.split("READY\n")[1].splitlines(),
                                    strict=True):
        raw = bytes.fromhex(line.split()[1])
        if len(raw) != len(prefix) + 1 + len(tail) or not (
                raw.startswith(prefix) and raw.endswith(tail)):
            return None
        ops.add(raw[len(prefix)])
    return ops.pop() if len(ops) == 1 else None


def forms(lib, branches, src):
    for n, bank in zip((1, 2, 4, 8), ("reg8", "reg16", "reg32", "reg")):
        names = {i: name for name, (kind, i) in lib.regs.items() if kind == bank}
        for rule in lib.rules:
            caps = [p[2] for p in rule.pat if p[0] == "cap"]
            mem = caps == [bank, "reg", None]
            if not rule.meaning or (not mem and caps != [bank, bank]):
                continue
            stmt = rule.head + " " + names[0] + ", " + ("[rcx + 8]" if mem else names[1])
            found = lib.find(stmt)
            if not found or found[0] != rule.meaning:
                continue
            body = lib.bind(*found)
            if any(a[0] not in ("wtmp", "wst") for a in body):
                continue
            if list(read_sizes(body)) != ([n] if mem else []):
                continue
            [(guard, st, pc, trap)] = run(lib, stmt)
            if (guard or trap or pc != 4 or st.undef_when or st.mem != "init_mem"
                    or st.regs != {("reg", 0): "init_r0", ("reg", 1): "init_r1"}
                    or set(st.scalars) - {"cf", "of", "sf", "zf", "pf", "af"}):
                continue
            opcode = encoding(src, lib, rule.head, bank, mem, n)
            if opcode is None:
                continue
            decls = {"init_r0": X, "init_r1": Y}
            if mem:
                decls.update(init_r1=BASE, init_mem=MEM)
            logic = "QF_ABV" if mem else "QF_BV"
            flags = list(conditions(lib, branches, st, decls, logic))
            yield mem, n, cost(lib, stmt), opcode, flags, logic


def signature(expr, w):
    sign = 1 << (w - 1)
    bits = []
    for a, b in [(0, 0), (0, 1), (1, 0), (sign, 0), (0, sign), (sign-1, sign)]:
        memory = z3.K(BASE.sort(), z3.BitVecVal(0, 8))
        for i in range(w // 8):
            memory = z3.Store(memory, BASE + 8 + i, (b >> (i * 8)) & 255)
        v = z3.simplify(z3.substitute(expr, (X, z3.BitVecVal(a, 64)),
                                     (Y, z3.BitVecVal(b, 64)), (MEM, memory)))
        assert z3.is_true(v) or z3.is_false(v)
        bits.append(z3.is_true(v))
    return bits


def generate():
    lib = means.Lib(*PATHS)
    jumps = sorted({r.head + " 512" for r in lib.rules if r.meaning and len(r.pat) == 2
                    and r.pat[1][0] == "cap" and r.pat[1][2] is None
                    and "'pc'" in str(r.meaning.body)})
    branches = {s: raw[1] & 15 for s, raw in encode("x64", jumps).items()
                if len(raw) == 6 and raw[0] == 15 and raw[1] >> 4 == 8}
    _, targets = binary_domains(lib)
    best = {}
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "forms.fi"
        src.write_text("".join(f'include "{Path(p).resolve()}"\n' for p in PATHS))
        pool = list(forms(lib, branches, src))
    for mem, n, price, op, flags, logic in pool:
        for mode in ([2, 3] if mem else [0, 1]):
            for j in range(4):
                w = 8 << j
                if n * 8 < w or (mem and n * 8 != w):
                    continue
                # Sign extension preserves both signed and unsigned order.
                l = z3.SignExt(64-w, z3.Extract(w-1, 0, X))
                r = z3.SignExt(64-w, load(n) if mem else z3.Extract(w-1, 0, Y))
                if mode == 3:
                    l, r = r, l
                domain = z3.And(X >> w == 0, Y >> w == 0) if not mode and w < 64 else True
                samples = [(cc, cond, signature(cond, w)) for cc, cond in flags]
                for k, name in enumerate(PRED):
                    goal = z3.substitute(targets[name], (X, l), (Y, r))
                    key = mode, j, k
                    expected = signature(goal, w)
                    for cc, cond, sample in samples:
                        if sample != expected:
                            continue
                        rank = price, int(n == 2), n, op, cc
                        if key in best and best[key] <= rank:
                            continue
                        if prove(z3.And(domain, cond != goal), logic, 2000000):
                            best[key] = rank
    print("// Generated by tools/llvm_representations.py in LLVM ICmp order.")
    print("static constexpr struct { unsigned char bytes, opcode, cc; } operands[4][4][10] = {")
    for mode in range(4):
        print("  {")
        for j in range(4):
            entries = [best[mode, j, k][2:] for k in range(10)]
            print("    {" + ", ".join("{%d,%d,%d}" % item for item in entries) + "},")
        print("  },")
    print("};")


if __name__ == "__main__":
    generate()
