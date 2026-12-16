"""Mine memory operands, extension properties and private reload costs."""

from pathlib import Path
import subprocess
import tempfile

import z3

import means
from function_costs import cost
from function_folds import encode, run
from llvm_covers import dag, defined
from llvm_strength import prove

B = z3.BitVecSort(64)
MEM = z3.Array("mem", B, z3.BitVecSort(8))
BASE = z3.BitVec("base", 64)


def load(n):
    data = [MEM[BASE + 8 + j] for j in reversed(range(n))]
    return data[0] if n == 1 else z3.Concat(*data)


def read_sizes(node):
    # An equality over total arrays cannot rule out a wider access that
    # discards bytes but could fault at a page boundary.
    if isinstance(node, (list, tuple)):
        if node[:2] == ("call", "load"):
            yield node[2][0][1]
        for child in node:
            yield from read_sizes(child)


def pure_reads(lib, dst, base):
    d, b = lib.regs[dst][1], lib.regs[base][1]
    for rule in lib.rules:
        if not rule.meaning or len(rule.pat) != 8 or rule.head.startswith("c."):
            continue
        if [p[2] for p in rule.pat if p[0] == 'cap'] != ['reg', 'reg', None]:
            continue
        stmt = f"{rule.head} {dst}, [{base} + 8]"
        match = lib.find(stmt)
        if not match or match[0] != rule.meaning:
            continue
        paths = run(lib, stmt)
        if len(paths) != 1:
            continue
        guard, st, pc, trap = paths[0]
        if (guard or trap or pc != 4 or st.undef_when or st.scalars or st.mem != "init_mem"
                or st.regs.get(("reg", b)) != f"init_r{b}"
                or set(st.regs) != {("reg", d), ("reg", b)}):
            continue
        value = st.term(st.get("reg", d))
        decls = {"init_mem": MEM, f"init_r{b}": BASE, f"init_r{d}": z3.BitVec("old", 64)}
        expr = z3.parse_smt2_string(f"(assert (= {value} init_r{d}))", decls=decls)[0].arg(0)
        sizes = list(read_sizes(lib.bind(*match)))
        if len(sizes) == 1:
            yield expr, stmt, sizes[0]


def reload_cost(arch, dst, base):
    lib = means.Lib(f"lib/{arch}.fi")
    return min((cost(lib, stmt)[0], stmt) for expr, stmt, n in pure_reads(lib, dst, base)
               if n == 8 and prove(expr != load(8), "QF_ABV"))


def narrow_results():
    # Ask which binary operations preserve every common zero bit.
    # In particular the upper bits of both narrow inputs are zero.
    lib = means.Lib("lib/llvm.fi")
    mask = z3.BitVec("mask", 64)
    print("static constexpr const char *zeroPreserving[] = {")
    for name in ("add", "sub", "mul", "and", "or", "xor"):
        valid, result = defined(lib, name)
        if prove(z3.And(valid, dag.X & mask == 0, dag.Y & mask == 0, result & mask != 0)):
            print(f'    "{name}",')
    print("};")


def signed_reads(lib, src):
    forms = list(pure_reads(lib, "rax", "rsp"))
    probes = []
    for size in (1, 2, 4):
        want = z3.SignExt(64 - 8 * size, load(size))
        probes.append(min((cost(lib, stmt)[0], stmt) for expr, stmt, n in forms
                          if n == size and prove(expr != want, "QF_ABV"))[1])
    data = "".join(f"0\t{s}\n" for s in probes)
    lines = subprocess.check_output(["build/fiat", "--probe", src], input=data,
                                    text=True).split("READY\n")[1].splitlines()
    print("static constexpr unsigned short signedReads[] = {")
    for stmt, line in zip(probes, lines, strict=True):
        raw = bytes.fromhex(line.split()[1])
        assert raw[0] == 0x48 and raw[-3:] == bytes([0x44, 0x24, 8])
        assert len(raw) == 5 or (len(raw) == 6 and raw[1] == 15)
        print(f"    0x{raw[1:-3].hex()}, // {stmt}")
    print("};")


def lift(a, b, width, value=None):
    # Lift the bound constant and check its binding on signed byte samples.
    if a == b:
        return a
    if a == ("k", 97) and b == ("k", 98):
        if value is not None:
            return ("k", value % (1 << width))
        return ("call", "zext", [("k", width), ("st", "literal")])
    if not isinstance(a, (tuple, list)) or type(a) != type(b):
        raise ValueError((a, b))
    return type(a)(lift(x, y, width, value) for x, y in zip(a, b, strict=True))


def predicates(lib, stmt, branches, bits):
    a, b = [lib.bind(*lib.find(stmt.format(n))) for n in (97, 98)]
    (size,) = read_sizes(a)
    width = 8 * size
    for n in [*range(-128, 128), -(1 << (bits - 1)), (1 << (bits - 1)) - 1]:
        assert lib.bind(*lib.find(stmt.format(n))) == lift(a, b, width, n)
    # Infer the encoded immediate width from the probe. Vary every
    # bit of that field in the proof, including the sign bit.
    imm = z3.BitVec("lit", bits)
    state = means.Smt(lib, scalars={"literal": f"((_ sign_extend {64-bits}) lit)"})
    ((guard, st, pc, trap),) = state.run(lift(a, b, width), 0, 4)
    assert not guard and not trap and pc == 4 and not st.undef_when and st.mem == "init_mem"
    assert st.regs == {("reg", 4): "init_r4"}
    assert set(st.scalars) <= {"literal", "zf", "cf", "sf", "of", "af", "pf"}
    left, right = load(size), z3.SignExt(width - bits, imm)
    # ICmp predicate order, including signed and unsigned comparisons.
    expected = [left == right, left != right, z3.UGT(left, right), z3.UGE(left, right),
                z3.ULT(left, right), z3.ULE(left, right), left > right, left >= right,
                left < right, left <= right]
    expected.extend([(left & right) == 0, (left & right) != 0])
    decls = {"init_mem": MEM, "init_r4": BASE, "lit": imm}
    found = {}
    for branch, cc in branches.items():
        paths = run(lib, branch, st.copy())
        if len(paths) != 2 or [p[2] for p in paths] != [512, 4]:
            continue
        if "undef_" in paths[0][0]:
            continue
        condition = z3.parse_smt2_string(f"(assert {paths[0][0]})", decls=decls)[0]
        for i, want in enumerate(expected):
            if prove(condition != want, "QF_ABV"):
                found[i] = min(found.get(i, cc), cc)
    if all(i in found for i in range(10)):
        return size, "memoryTestsByWidth", [found[i] for i in range(10)]
    return size, "memoryMasks", [found[10], found[11]]


def generate():
    print("// Generated by tools/llvm_memory.py. Rows follow Native::machine().")
    print("static constexpr unsigned reloadCost[] = {")
    for params in (("x64", "rax", "rsp"), ("a64", "x0", "x1"), ("rv64", "x10", "x2")):
        latency, stmt = reload_cost(*params)
        print(f"    {latency}, // {stmt}")
    print("};")
    paths = ["lib/x64.fi", "tools/fm/x64_memory.fi"]
    lib = means.Lib(*paths)
    jumps = {r.head + " 512" for r in lib.rules if r.meaning and len(r.pat) == 2
             and r.pat[1][0] == "cap" and r.pat[1][2] is None and "'pc'" in str(r.meaning.body)}
    branches = {s: raw[1] & 15 for s, raw in encode("x64", sorted(jumps)).items()
                if len(raw) == 6 and raw[0] == 15 and raw[1] >> 4 == 8}
    stmts = []
    for rule in lib.rules:
        if not rule.meaning or not rule.where.split(":")[0].endswith(paths[1]):
            continue
        if rule.pat[1][0] == "cap":
            continue
        stmt = rule.head + " [rsp + 8], {}"
        stmts.append(stmt)
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "forms.fi"
        src.write_text("".join(f'include "{Path(p).resolve()}"\n' for p in paths))
        signed_reads(lib, src)
        narrow_results()
        probes = "".join(f"0\t{stmt.format(97)}\n" for stmt in stmts)
        lines = subprocess.check_output(["build/fiat", "--probe", src], text=True,
                                        input=probes).split("READY\n")[1].splitlines()
    rows = {}
    for stmt, line in zip(stmts, lines, strict=True):
        raw = bytes.fromhex(line.split()[1])
        start = 2 if raw[0] == 0x66 else 1
        op, mod, sib, disp = raw[start:start + 4]
        literal = raw[start + 4:]
        assert len(literal) in (1, 2, 4) and int.from_bytes(literal, "little") == 97
        n, family, cc = predicates(lib, stmt, branches, 8 * len(literal))
        assert raw[:start] == (bytes([0x66]) if n == 2 else b"") + bytes([0x48 if n == 8 else 0x40])
        assert sib == 36 and disp == 8 and mod & 0xc7 == 0x44
        assert len(literal) == (min(n, 4) if family == "memoryMasks" else 1)
        codes = ", ".join(map(str, cc))
        rows[family, n] = f"    {{0x{op:02x}, {(mod >> 3) & 7}, {{{codes}}}}},"
    print("struct MemoryTest { unsigned char opcode, extension, cc[10]; };")
    for family in ("memoryTestsByWidth", "memoryMasks"):
        print(f"static constexpr MemoryTest {family}[] = {{")
        for size in (1, 2, 4, 8):
            print(rows[family, size])
        print("};")


if __name__ == "__main__":
    generate()
