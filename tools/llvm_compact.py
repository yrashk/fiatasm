"""Find compact scalar x86 encodings for use when arithmetic flags are dead."""

import operator
import re

import z3

import means
from function_folds import encode, run
from llvm_strength import prove


def result(lib, stmt):
    paths = run(lib, stmt)
    if len(paths) != 1:
        return None
    guard, st, pc, trap = paths[0]
    if (guard or trap or pc != 4 or st.mem != "init_mem" or st.undef_when
            or set(st.scalars) - {"cf", "of", "sf", "zf", "pf", "af"}
            or any(k != ("reg", 0) and (k != ("reg", 1) or v != "init_r1")
                   for k, v in st.regs.items())):
        return None
    return st.term(st.get("reg", 0))


def matches(lib, stmt, want):
    expr = result(lib, stmt)
    if expr is None or re.search(r"init_(?!r[01]\b)|undef_", expr):
        return False
    decls = {f"init_r{i}": z3.BitVec(f"init_r{i}", 64) for i in (0, 1)}
    got = z3.parse_smt2_string(f"(assert (= {expr} init_r0))", decls=decls)[0].arg(0)
    return prove(got != want)


def logic_bytes(lib):
    """Find single-instruction logical forms for the full signed-byte domain."""
    from function_costs import cost

    x = z3.BitVec("init_r0", 64)
    options = [[], [], []]
    forms = {r.head + " rax, {}" for r in lib.rules if r.meaning
             and [p[2] for p in r.pat if p[0] == "cap"] == ["reg", None]}
    for form in sorted(forms):
        sample = form.format(83)
        if not lib.find(sample):
            continue
        for i, op in enumerate((operator.and_, operator.or_, operator.xor)):
            if not matches(lib, sample, op(x, 83)):
                continue
            literals = range(-128, 128)
            raw = encode("x64", [form.format(n) for n in literals])
            prefix = raw[sample][:3]
            if len(prefix) != 3 or prefix[0] != 0x48 or prefix[2] & 0xc7 != 0xc0:
                continue
            if any(raw.get(form.format(n)) != prefix + bytes([n & 255])
                   or not matches(lib, form.format(n), op(x, n)) for n in literals):
                continue
            fields = {sample.replace("rax", r): bytes([0x48 | (d >> 3), prefix[1],
                      prefix[2] | (d & 7), 83]) for r, (kind, d) in lib.regs.items() if kind == "reg"}
            if encode("x64", fields) != fields:
                continue
            lat, work = cost(lib, sample)
            lhs = cost(lib, "mov rcx, 83")
            rhs = cost(lib, sample.replace("83", "rcx"))
            if (lat, work) < (lhs[0] + rhs[0], lhs[1] + rhs[1]):
                options[i].append((lat, work, prefix))
    print("static constexpr unsigned char logic8[][2] = { // and, or, xor")
    for choices in options:
        _, _, raw = min(choices)
        print(f"  {{0x{raw[1]:02x}, {(raw[2] >> 3) & 7}}},")
    print("};")


def generate():
    lib = means.Lib("lib/x64.fi")
    zero, product = [], []
    for r in lib.rules:
        if not r.meaning:
            continue
        args = [p[2] for p in r.pat if p[0] == "cap"]
        if args == ["reg32", "reg32"]:
            stmt = r.head + " eax, eax"
            match = lib.find(stmt)
            if match and match[0] == r.meaning:
                zero.append(stmt)
        elif args == ["reg", "reg", None]:
            form = r.head + " rax, rcx, {}"
            match = lib.find(form.format(7))
            if match and match[0] == r.meaning and matches(
                    lib, form.format(7), z3.BitVec("init_r1", 64) * 7):
                product.append(form)
    # Use the existing encoder's register fields. A redundant bare REX
    # can be dropped on a 32-bit register-register instruction.
    clears = [(len(raw), stmt, raw[1]) for stmt, raw in encode("x64", zero).items()
              if len(raw) == 3 and raw[0] == 0x40 and raw[2] == 0xc0
              and matches(lib, stmt, 0)]
    _, clear, opcode = min(clears)
    products = []
    for form in product:
        literals = range(-128, 128)
        raw = encode("x64", [form.format(n) for n in literals])
        sample = raw.get(form.format(7), b"")
        if len(sample) != 4:
            continue
        for n in literals:
            stmt = form.format(n)
            if not matches(lib, stmt, z3.BitVec("init_r1", 64) * n):
                break
            if raw.get(stmt) != bytes([0x48, sample[1], 0xc1, n & 255]):
                break
        else:
            products.append((form, sample[1]))
    form, mul = min(products)
    # Check the emitter's register fields separately, including aliases.
    expected = {}
    for reg, (bank, d) in lib.regs.items():
        if bank == "reg32":
            expected[clear.replace("eax", reg)] = bytes([
                0x40 | (d >> 3) * 5, opcode, 0xc0 | (d & 7) * 9])
        if bank == "reg":
            for src, (kind, s) in lib.regs.items():
                if kind == "reg":
                    stmt = form.split()[0] + f" {reg}, {src}, -7"
                    expected[stmt] = bytes([0x48 | (d >> 3) << 2 | (s >> 3), mul,
                                            0xc0 | (d & 7) << 3 | (s & 7), 249])
    if encode("x64", expected) != expected:
        raise ValueError("register field mismatch")
    print("// Generated by tools/llvm_compact.py. Arithmetic flags must be dead.")
    logic_bytes(lib)
    print(f"static constexpr unsigned clear32 = 0x{opcode:02x}; // {clear}")
    print(f"static constexpr unsigned product8 = 0x{mul:02x}; // {form.format('imm8')}")


if __name__ == "__main__":
    generate()
