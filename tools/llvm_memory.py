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
        if [p[2] for p in rule.pat if p[0] == 'cap'] != [lib.regs[dst][0], 'reg', None]:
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


def comparisons(left, right):
    return [left == right, left != right, z3.UGT(left, right), z3.UGE(left, right),
            z3.ULT(left, right), z3.ULE(left, right), left > right, left >= right,
            left < right, left <= right]


def extended_tests(lib, tests):
    """Compose the proven memory flag relations with two operand embeddings.

    Both the data and the encoded byte are universal. Reject a literal at
    emission unless decoding and embedding the byte reconstructs it exactly.
    """
    separate = [cost(lib, s) for s in ("mov rax, [rbx + 97]", "cmp rax, 97")]
    print("static constexpr unsigned char extendedTests[3][2][10] = {")
    for size in (1, 2, 4):
        width = size * 8
        x = z3.BitVec("data", width)
        y = z3.SignExt(width - 8, z3.BitVec("field", 8))
        actual = comparisons(x, y)
        print("  {")
        for extend in (z3.ZeroExt, z3.SignExt):
            choices = []
            for p in range(10):
                targets = [comparisons(extend(w-width, x), extend(w-width, y))[p]
                           for w in (16, 32, 64) if w > width]
                matches = [(cost(lib, stmt), cc[q]) for stmt, cc in tests[size]
                           for q, cond in enumerate(actual)
                           if prove(z3.Or(*[cond != t for t in targets]))]
                rank, code = min(matches, default=((999, 999), 255))
                choices.append(code if rank < tuple(map(sum, zip(*separate))) else 255)
            print("    {" + ", ".join(map(str, choices)) + "},")
        print("  },")
    print("};")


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
    expected = comparisons(left, right)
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


def narrow_shifts(lib, src):
    """Try one reg32 instruction in place of sign extension, shift and truncation."""
    forms = sorted({r.head for r in lib.rules if r.meaning
                    and [p[2] for p in r.pat if p[0] == "cap"] == ["reg32", None]})
    rows = []
    for n in range(1, 32):
        # Compose the old recipe. Only the low word survives its final copy.
        _, ext, _, _ = run(lib, "movsx rax, eax")[0]
        _, wide, _, _ = run(lib, f"sar rax, {n}", ext)[0]
        want = wide.term(wide.get("reg", 0))
        choices = []
        for name in forms:
            stmt = f"{name} eax, {n}"
            if not lib.find(stmt):
                continue
            ((guard, state, pc, trap),) = run(lib, stmt)
            if (guard or trap or pc != 4 or state.undef_when or state.mem != "init_mem"
                    or set(state.regs) != {("reg", 0)}
                    or set(state.scalars) - {"cf", "of", "sf", "zf", "pf", "af"}):
                continue
            actual = state.term(state.get("reg", 0))
            if "init_" in actual.replace("init_r0", "") or "undef_" in actual:
                continue
            bad = z3.parse_smt2_string(
                f"(assert (distinct {actual} (bvand {want} #x00000000ffffffff)))",
                decls={"init_r0": dag.X})[0]
            if prove(bad):
                choices.append((*cost(lib, stmt), name))
        lat, _, name = min(choices)
        assert lat < cost(lib, "movsx rax, eax")[0] + cost(lib, f"sar rax, {n}")[0]
        rows.append((name, n))
    regs = [(r, d) for r, (bank, d) in lib.regs.items() if bank == "reg32"]
    probes = [f"0\t{name} {reg}, {n}\n" for name, n in rows for reg, _ in regs]
    raw = subprocess.check_output(["build/fiat", "--probe", src], text=True,
                                  input="".join(probes)).split("READY\n")[1].splitlines()
    shapes = {}
    for (_, n), (_, reg), line in zip(
            (pair for pair in rows for _ in regs), regs * len(rows), raw, strict=True):
        data = bytes.fromhex(line.split()[1])
        prefix = b"\x41" if reg >= 8 else b""
        tail = data[len(prefix):]
        assert tail[1] & 0xc7 == 0xc0 | (reg & 7)
        shape = tail[0], (tail[1] >> 3) & 7, len(tail) == 3
        assert shapes.setdefault(n != 1, shape) == shape
        assert data == prefix + tail[:2] + (bytes([n]) if shape[2] else b"")
    print("struct ShiftForm { unsigned char opcode, ext, literal; };")
    print("static constexpr ShiftForm wordShifts[] = {")
    for opcode, ext, literal in shapes.values():
        print(f"  {{0x{opcode:02x}, {ext}, {int(literal)}}},")
    print("};")


def scalar_forms(lib):
    """Lift destructive and flags-only candidates, checking register fields separately."""
    regs = [(r, d) for r, (bank, d) in lib.regs.items() if bank == "reg"]
    samples = (-(1 << 31), -65536, -129, 128, 65536, (1 << 31) - 1)
    for immediate in (True, False):
        signature = ["reg", None if immediate else "reg"]
        heads = {r.head for r in lib.rules if r.meaning
                 and [p[2] for p in r.pat if p[0] == "cap"] == signature}
        for head in sorted(heads):
            form = head + " rax, {}"
            operand = 97 if immediate else "rcx"
            if not lib.find(form.format(operand)):
                continue
            body = lib.bind(*lib.find(form.format(operand)))
            if any(a[0] not in ("wtmp", "wst", "wreg") for a in body):
                continue
            writes = any(a[0] == "wreg" for a in body)
            if not immediate and writes:
                continue
            sample = form.format(65536 if immediate else "rcx")
            raw = encode("x64", [sample]).get(sample, b"")
            if immediate:
                if len(raw) != 7 or raw[0] != 0x48 or raw[2] & 0xc7 != 0xc0:
                    continue
                second = lib.bind(*lib.find(form.format(98)))
                if any(lib.bind(*lib.find(form.format(n))) != lift(body, second, 64, n)
                       for n in samples):
                    continue
                body = lift(body, second, 64)
                probes = {form.format(n).replace("rax", r):
                          bytes([0x48 | (d >> 3), raw[1], raw[2] | (d & 7)]) +
                          n.to_bytes(4, "little", signed=True)
                          for r, d in regs for n in samples}
            else:
                if len(raw) != 3 or raw[0] != 0x48 or raw[2] != 0xc8:
                    continue
                probes = {f"{head} {dst}, {src}":
                          bytes([0x48 | (s >> 3) << 2 | d >> 3, raw[1],
                                 0xc0 | (s & 7) << 3 | (d & 7)])
                          for dst, d in regs for src, s in regs}
            if encode("x64", probes) != probes:
                continue
            state = means.Smt(lib, scalars={"literal": "((_ sign_extend 32) bits)"})
            ((guard, st, pc, trap),) = state.run(body, 0, 4)
            inputs = {("reg", 0): "init_r0"}
            if not immediate:
                inputs["reg", 1] = "init_r1"
            if (guard or trap or pc != 4 or st.undef_when or st.mem != "init_mem"
                    or set(st.regs) != set(inputs) or (not writes and st.regs != inputs)
                    or set(st.scalars) - {"literal", "cf", "of", "sf", "zf", "pf", "af"}):
                continue
            yield immediate, writes, st, raw, cost(lib, sample)


def scalar_covers(lib, branches):
    from llvm_predicates import binary_domains, conditions, discover, shared_operands
    targets, comparisons = binary_domains(lib)
    bits = z3.BitVec("bits", 32)
    literal = z3.SignExt(32, bits)
    decls = {"init_r0": dag.X, "init_r1": dag.Y, "bits": bits}
    candidates, values = {False: [], True: []}, {}
    move = cost(lib, "mov rcx, 65536")
    for immediate, writes, st, raw, score in scalar_forms(lib):
        if writes:
            term = st.term(st.get("reg", 0))
            got = z3.parse_smt2_string(f"(assert (= {term} init_r0))", decls=decls)[0].arg(0)
            for op, (target, combine) in targets.items():
                if not prove(got != z3.substitute(target, (dag.Y, literal))):
                    continue
                if score < (move[0] + combine[0], move[1] + combine[1]):
                    rank = score, raw[1], (raw[2] >> 3) & 7
                    values[op] = min(rank, values.get(op, rank))
            continue
        for cc, expr in conditions(lib, branches, st, decls):
            candidates[immediate].append(((score, cc, raw[1], (raw[2] >> 3) & 7), expr))
    print("static constexpr unsigned char logic32[][2] = { // and, or, xor")
    for op in ("and", "or", "xor"):
        _, opcode, ext = values.get(op, (None, 0, 0))
        print(f"  {{0x{opcode:02x}, {ext}}},")
    print("};")
    rows = discover(targets, comparisons, candidates, cost(lib, "test rax, rax"))
    rows += shared_operands(targets, comparisons, candidates[False], cost(lib, "cmp rax, rcx"))
    print("struct FlagCover { signed char factor, bias; unsigned char cc, opcode, ext; };")
    print("static constexpr FlagCover selectFlag(unsigned key) {")
    print("  switch (key) {")
    for op, w, pred, imm, factor, bias, cc, opcode, ext in rows:
        print(f"  case guardKey(Instruction::{op.capitalize()}, {w}, CmpInst::ICMP_{pred.upper()}, {imm}):"
              f" return {{{factor}, {bias}, {cc}, 0x{opcode:02x}, {ext}}};")
    print("  default: return {};\n  }\n}")


def relative_forms(lib):
    """Verify direct symbol reads and writes against a materialized base."""
    print("static constexpr unsigned char relativeOps[] = {")
    for store in (False, True):
        form = "mov [rip + {}], rax" if store else "mov rax, [rip + {}]"
        indirect = form.replace("rip", "rbx")
        direct = form.format(97)
        body = lift(*(lib.bind(*lib.find(form.format(n))) for n in (97, 98)), 64)
        # Offset zero from the same symbolic pointer must have the same
        # single access, width and destination as the relative form.
        ptr = ("call", "zext", [("k", 64), ("st", "literal")])
        expected = lib.bind(*lib.find(indirect.format(0)))
        def substitute(node):
            if node == ("bin", "+", lib.reg("rbx"), ("k", 0)):
                return ptr
            if isinstance(node, (list, tuple)):
                return type(node)(substitute(part) for part in node)
            return node
        assert body == substitute(expected)
        probes = {form.format(n).replace("rax", r): (d, n)
                  for r, (bank, d) in lib.regs.items() if bank == "reg"
                  for n in (0, 97, 65536)}
        raw = encode("x64", probes)
        opcode = raw[direct][1]
        for stmt, (d, n) in probes.items():
            assert raw[stmt] == bytes([0x48 | (d >> 3) << 2, opcode, 5 | (d & 7) << 3]) + (
                n - 7).to_bytes(4, "little", signed=True)
        baseline = cost(lib, "lea rbx, [rax + 8]")[0] + cost(lib, indirect.format(0))[0]
        print(f"  {opcode if cost(lib, direct)[0] < baseline else 0}, // {direct}")
    print("};")


def field_modes(lib):
    """Match the effective address only. The emitter retains the access width."""
    disp, delta, base, index = z3.BitVecs("disp delta base index", 64)
    decls = {"init_r3": base, "init_r1": index, "disp": disp}
    print("static constexpr bool fieldModes[] = {")
    for scale in (1, 2, 4, 8):
        addr = f"[rbx + rcx * {scale} + {{}}]"
        forms = ("lea rax, " + addr, "mov rax, " + addr, "mov " + addr + ", rax")
        lea, read, write = [lift(*(lib.bind(*lib.find(f.format(n))) for n in (97, 98)), 64)
                            for f in forms]
        # Require the exact same address in both memory directions.
        (assign,) = lea
        rhs = assign[-1]
        if (read != [assign[:-1] + (("call", "load", [("k", 8), rhs]),)]
                or write != [("store", ("k", 8), rhs, lib.reg("rax"))]):
            raise ValueError(addr)
        state = means.Smt(lib, scalars={"literal": "disp"})
        ((guard, state, pc, trap),) = state.run(lea, 0, 4)
        term = state.term(state.get("reg", 0))
        got = z3.parse_smt2_string(f"(assert (= {term} disp))", decls=decls)[0].arg(0)
        folded = z3.substitute(got, (disp, disp + delta))
        valid = (not guard and not trap and pc == 4 and not state.undef_when and
                 prove(folded != base + index * scale + disp + delta))
        # A second indexed access must not undo the saved LEA. Compare
        # even the worst case of four serial accesses of either kind.
        lat, load, store = [cost(lib, f.format(97))[0] for f in forms]
        extra = max(load - cost(lib, "mov rax, [rbx + 97]")[0],
                    store - cost(lib, "mov [rbx + 97], rax")[0])
        print(f"  {str(valid and 4 * max(extra, 0) < lat).lower()}, // scale {scale}")
    print("};")


def narrow_branches(lib, branches):
    """Compare a narrow signed predicate to a test on its zero-extended home."""
    print("struct NarrowGuard { unsigned imm; unsigned char opcode, ext, bytes, cc[4]; };")
    print("static constexpr NarrowGuard narrowGuards[] = {")
    for width, source in [(8, "cl"), (16, "cx")]:
        x = z3.BitVec("x", width)
        reg = z3.BitVec("home", 64)
        decls = {"init_r0": reg}
        expected = [x > -1, x >= 0, x < 0, x <= -1]
        candidates = []
        # Try constants at the input and signed-byte encoding boundaries.
        literals = sorted({0, 1, 127, 128, (1 << (width - 1)) - 1, 1 << (width - 1)})
        forms = {f"{op} rax, {n}": n for op in ("cmp", "test") for n in literals}
        baseline = cost(lib, f"movsx rax, {source}")[0] + cost(lib, "cmp rax, -1")[0]
        for stmt, raw in encode("x64", forms).items():
            latency, work = cost(lib, stmt)
            if latency >= baseline or len(raw) not in (4, 7):
                continue
            (path,) = run(lib, stmt)
            guard, state, pc, trap = path
            if (guard or trap or state.undef_when or pc != 4 or state.mem != "init_mem"
                    or state.regs != {("reg", 0): "init_r0"}
                    or set(state.scalars) - {"cf", "of", "sf", "zf", "pf", "af"}):
                continue
            found = {}
            for jump, cc in branches.items():
                paths = run(lib, jump, state.copy())
                if [p[2] for p in paths] != [512, 4] or "undef_" in paths[0][0]:
                    continue
                cond = z3.parse_smt2_string(f"(assert {paths[0][0]})", decls=decls)[0]
                cond = z3.substitute(cond, (reg, z3.ZeroExt(64 - width, x)))
                for i, want in enumerate(expected):
                    if prove(cond != want):
                        found[i] = min(cc, found.get(i, cc))
            if len(found) == 4:
                candidates.append((latency, work, len(raw), stmt, raw, found))
        _, _, size, stmt, raw, found = min(candidates)
        fields = {stmt.replace("rax", r): n for r, (kind, n) in lib.regs.items() if kind == "reg"}
        for text, data in encode("x64", fields).items():
            reg = fields[text]
            assert data == bytes([0x48 | (reg >> 3), raw[1], raw[2] | (reg & 7)]) + raw[3:]
        assert raw[2] & 0xc7 == 0xc0 and int.from_bytes(raw[3:], "little") == forms[stmt]
        cc = ", ".join(str(found[i]) for i in range(4))
        print(f"  {{{forms[stmt]}, 0x{raw[1]:02x}, {(raw[2] >> 3) & 7}, {size-3}, {{{cc}}}}},")
    print("};")


def generate():
    print("// Generated by tools/llvm_memory.py. Rows follow Native::machine().")
    print("static constexpr unsigned reloadCost[] = {")
    for params in (("x64", "rax", "rsp"), ("a64", "x0", "x1"), ("rv64", "x10", "x2")):
        latency, stmt = reload_cost(*params)
        print(f"    {latency}, // {stmt}")
    print("};")
    paths = ["lib/x64.fi", "tools/fm/x64_memory.fi", "tools/fm/x64_scalar.fi"]
    lib = means.Lib(*paths)
    jumps = {r.head + " 512" for r in lib.rules if r.meaning and len(r.pat) == 2
             and r.pat[1][0] == "cap" and r.pat[1][2] is None and "'pc'" in str(r.meaning.body)}
    branches = {s: raw[1] & 15 for s, raw in encode("x64", sorted(jumps)).items()
                if len(raw) == 6 and raw[0] == 15 and raw[1] >> 4 == 8}
    scalar_covers(lib, branches)
    relative_forms(lib)
    field_modes(lib)
    narrow_branches(lib, branches)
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
        narrow_shifts(lib, src)
        signed_reads(lib, src)
        narrow_results()
        probes = "".join(f"0\t{stmt.format(97)}\n" for stmt in stmts)
        lines = subprocess.check_output(["build/fiat", "--probe", src], text=True,
                                        input=probes).split("READY\n")[1].splitlines()
    tests = {n: [] for n in (1, 2, 4)}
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
        if family == "memoryTestsByWidth" and n in tests:
            assert not tests[n]  # one encoding per width in memoryTestsByWidth
            tests[n].append((stmt.format(97), cc))
        codes = ", ".join(map(str, cc))
        rows[family, n] = f"    {{0x{op:02x}, {(mod >> 3) & 7}, {{{codes}}}}},"
    extended_tests(lib, tests)
    print("struct MemoryTest { unsigned char opcode, extension, cc[10]; };")
    for family in ("memoryTestsByWidth", "memoryMasks"):
        print(f"static constexpr MemoryTest {family}[] = {{")
        for size in (1, 2, 4, 8):
            print(rows[family, size])
        print("};")


if __name__ == "__main__":
    generate()
