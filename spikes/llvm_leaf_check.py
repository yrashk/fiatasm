"""Run generated eBPF leaves in the existing RFC 9669 model against native Clang."""

import ctypes
from pathlib import Path
import random
import platform
import shutil
import subprocess as sp
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from property_vm import bpf_step, MASK


def inverse_check():
    """Require a new prefix, an unseen field location and proof beyond probes."""
    import z3
    from llvm_leaf import bounded, dag, effect, inverse, productions, prove, signed_field

    lib = dag.means.Lib("lib/rv64.fi")
    x, y = dag.X, dag.Y
    # Withhold the single full-width step from the available library.
    atoms = [((1, 1), k, effect(lib, f"slli x10, x10, {k}", 10, 11, 4, 10))
             for k in (5, 6)]
    combine = effect(lib, "xor x10, x10, x11", 10, 11, 4, 10)
    endings = [((1, 1), 0, combine)]
    limited, visited, _ = productions(atoms, endings, 12, (1, 1), [], budget=2)
    assert visited == 2 and all(len(c[0][1]) == 1 for c in limited)
    choices, _, _ = productions(atoms, endings, 12, (1, 1), [])
    assert choices[0][0][1] == (6, 6)
    assert any(c[-1] == ((1 << 53)-1, False, False) for c in choices)
    # A single expensive step must lose to the cheaper two-step production.
    atoms.append(((3, 3), 12, x << 12))
    choices, _, _ = productions(atoms, endings, 12, (1, 1), [])
    assert choices[0][0][1] == (6, 6)

    # A 12-bit legal field need not be filled, nor appear after a
    # fixed number of instructions. Use only one available shift.
    for k, length, bits, depth in [(2, 6, 12, 5), (3, 3, 9, 6), (8, 1, 8, 7)]:
        term = effect(lib, f"slli x10, x10, {k}", 10, 11, 4, 10)
        choices, _, _ = productions([((1, 1), k, term)], endings, 12, (1, 1), [])
        best = choices[0]
        assert best[0][1] == (k,)*length and best[5] == depth
        assert best[-1][0].bit_count() == 64-bits

    # This synthetic producer drops an interior bit. Requiring a low
    # contiguous parent or a full 12-bit immediate would miss it.
    hi = (1 << 57)-(1 << 11)
    scattered = ((x & 1023) << 8) | ((x & hi) << 7)
    choices, _, _ = productions([((1, 1), 0, scattered)], endings, 12, (1, 1), [])
    assert choices[0][-1] == (hi | 1023, False, False)
    assert not productions([((1, 1), 0, x << 13)], endings, 12, (1, 1), [])[0]

    # The initial affine fit fails on carry propagation. Let the
    # generator use the two register meanings in either order.
    plus = effect(lib, "add x10, x10, x11", 10, 11, 4, 10)
    minus = effect(lib, "sub x10, x10, x11", 10, 11, 4, 10)
    assert inverse(x << 12, plus, 12) is None
    ops = [((1, 1), "+", plus), ((1, 1), "-", minus)]
    parent, _, _, _ = inverse(x << 12, plus, 12, ops)
    assert bounded(parent, 12, 5)
    assert not bounded(parent, 12, 4)

    # Move the immediate across the word boundary. The inverse has to
    # recover a noncontiguous field, even with the same operand widths.
    for offset in (7, 58):
        _, _, digit, _ = inverse(z3.RotateLeft(x << 12, offset),
                                 x ^ z3.RotateLeft(y, offset), 12)
        assert prove(digit != signed_field(z3.RotateRight(x, offset), 12))
    # This transfer agrees with XOR on every training preimage but
    # fails on digit 3. A sample-only recognizer would accept it.
    changed = z3.If(y == 3, y ^ 4, y)
    assert inverse(x << 12, x ^ changed, 12) is None
    print("inverse checks: composed prefix, cost ordering, rotated fields, false fit rejected")


def field_check():
    """A split field and PC bias must survive. Missing or coupled rows must fail."""
    from llvm_leaf import fields

    rows = [((d, 0, 0, k), (d << 4) | ((k-1) & 3) | (((k-1) & 12) << 8))
            for d in range(6) for k in range(2, 17)]
    fixed, parts = fields(rows)
    assert fixed == 0 and len(parts) == 3
    for invalid in (rows[:-1], rows[:-1] + [(rows[-1][0], rows[-1][1] ^ 1)]):
        try:
            fields(invalid)
        except ValueError:
            continue
        raise AssertionError("unverified encoding accepted")


def execute(code, a, b):
    regs = [None, a, b, None, None, None]
    assert code[-8:] == bytes.fromhex("9500000000000000") and len(code) % 8 == 0
    for i in range(0, len(code)-8, 8):
        ins = code[i:i+8]
        d, s = ins[1] & 15, ins[1] >> 4
        assert ins[0] & 15 == 15 and regs[s] is not None
        assert regs[d] is not None or ins[0] == 0xbf
        # The single-step reference uses r0 and r1 as the input pair.
        regs[d] = bpf_step(ins[:1] + b"\x10" + ins[2:], regs[d] or 0, regs[s], 0)["d0"]
    return regs[0]


def compile_leaf(root, ir, valid=True):
    bc = root / "leaf.bc"
    sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
    result = sp.run(["build/llvm-leaf", bc], capture_output=True)
    if not valid:
        assert result.returncode and not result.stdout
        return
    result.check_returncode()
    assert result.stdout == sp.check_output(["build/llvm-leaf", bc])
    return result.stdout


def run_frame(code, x, y):
    regs = [0, 504, y] + [0] * 7 + [512]
    pc = 0
    for _ in range(len(code)//8):
        ins = code[8*pc:8*pc+16]
        result = bpf_step(ins, 0, 0, x, registers=regs)
        x = result["memory"]
        if result["pc"] == MASK:
            return regs[0], x
        pc += result["pc"]
    raise AssertionError("missing exit")


def regions(root, asm):
    """Execute folded offsets and immediate pairs on both targets."""
    checks = []
    rng = random.Random(111)
    for i, delta in enumerate((-2048, -8, 8, 2040)):
        name = f"region{i}"
        ir = f"""define i64 @{name}(ptr %p, i64 %y) {{
          %a = getelementptr i64, ptr %p, i64 {delta//8}
          %v = load i64, ptr %a, align 8
          %b = getelementptr i8, ptr %p, i64 {delta}
          %d = add i64 %v, 4294967296
          %e = sub i64 %d, 4294967289
          %s = xor i64 %e, %y
          store i64 %s, ptr %b, align 8
          ret i64 %s
        }}"""
        code = compile_leaf(root, ir)
        rv = sp.check_output(["build/llvm-leaf-rv64", root/"leaf.bc"])
        assert len(code) <= 48 and len(rv) <= 24
        asm.append(f".balign 4\n.global {name}\n{name}:\n.byte " + ",".join(map(str, rv)))
        checks.append(f"extern U {name}(U*,U);")
        for _ in range(32):
            x, y = rng.getrandbits(64), rng.getrandbits(64)
            want = ((x+7) ^ y) & MASK
            regs = [0, 504-delta, y] + [0]*7 + [512]
            mem = x
            for j in range(0, len(code), 8):
                mem = bpf_step(code[j:j+8], 0, 0, mem, registers=regs)["memory"]
            assert regs[0] == mem == want
            checks.append(f"a[256]={x}UL; if ({name}(a+{256-delta//8},{y}UL)!={want}UL "
                          f"|| a[256]!={want}UL) return 1;")
        if i == 0:
            for bad in (ir.replace("load i64", "load volatile i64"),
                        ir.replace("i64 -256", "i64 %y"),
                        ir.replace("i64 -256", "i64 4096"),
                        ir.replace("ptr %b, align", "ptr %a, align")):
                compile_leaf(root, bad, valid=False)
                assert sp.run(["build/llvm-leaf-rv64", root/"leaf.bc"], capture_output=True).returncode
            compile_leaf(root, ir.replace("i64 -256", "i64 256"))
            assert sp.run(["build/llvm-leaf-rv64", root/"leaf.bc"], capture_output=True).returncode
    print("128 offset and immediate checks per target")
    return "static int regions(void) { U a[513]; " + " ".join(checks) + " return 0; }"


def shared_graphs(root, asm):
    """Keep arbitrary subsets of x, y, z and the shared result live."""
    rng = random.Random(108)
    checks = []
    for mask in range(22):
        name = f"graph{mask}"
        ir = [f"define i64 @{name}(i64 %x,i64 %y,i64 %z) {{",
              "%p = add i64 %x,%y", "%q = xor i64 %p,%z", "%r = xor i64 %q,%p"]
        last = "r"
        for bit, arg in enumerate("xyzpq"):
            if mask & (1 << bit):
                ir.append(f"%s{bit} = add i64 %{last},%{arg}")
                last = f"s{bit}"
        if 17 <= mask <= 18:
            # Move the last consumer over a use of p. When the
            # intervening value feeds r, the matcher must decline.
            rhs = "x" if mask == 17 else "g"
            ir = [ir[0], "%p = xor i64 %x,%y", "%q = xor i64 %p,%y",
                  "%g = add i64 %p,%z", f"%r = sub i64 %q,%{rhs}",
                  "%s = add i64 %r,%g"]
            last = "s"
        if mask >= 19:
            # Exercise a long reduction, a live input and the scan bound.
            depth = (12, 16, 34)[mask-19]
            ir = ir[:1]
            last = "x"
            for j in range(depth):
                ir.append(f"%v{j} = xor i64 %y,%{last}")
                last = f"v{j}"
            if mask == 20:
                ir.append(f"%s = sub i64 %x,%{last}")
                last = "s"
        code = compile_leaf(root, "\n".join(ir + [f"ret i64 %{last} }}"]))
        rv = sp.check_output(["build/llvm-leaf-rv64", root/"leaf.bc"])
        if mask == 19:
            assert len(code) == 16 and len(rv) == 4
        if mask == 17:
            assert len(code) <= 48 and len(rv) <= 20
        if mask == 8:
            assert len(code) <= 32 and len(rv) <= 16
        asm.append(f".balign 4\n.global {name}\n{name}:\n.byte " + ",".join(map(str, rv)))
        checks.append(f"extern U {name}(U,U,U);")
        for _ in range(16):
            x, y, z = [rng.getrandbits(64) for _ in range(3)]
            p = (x+y) & MASK
            want = (z + sum(v for i, v in enumerate((x,y,z,p,p^z)) if mask >> i & 1)) & MASK
            if mask >= 19:
                want = 0 if mask == 20 else x
            elif mask >= 17:
                want = ((x ^ y) + z) & MASK if mask == 17 else x
            regs = [0, x, y, z] + [0]*7
            for j in range(0, len(code)-8, 8):
                bpf_step(code[j:j+8], 0, 0, 0, registers=regs)
            assert regs[0] == want
            checks.append(f"if ({name}({x}UL,{y}UL,{z}UL) != {want}UL) return 1;")
    print("352 shared graph checks per target")
    return "static int graphs(void) { " + " ".join(checks) + " return 0; }"


def wide_constants(root, asm):
    """Exercise literal returns and register consumers on both execution models."""
    rng = random.Random(104)
    values = [0x123456789abcdef0, 1 << 63, (1 << 63)-1, 0xcccccccccccccccd,
              0x8008008008008008, 0xffff000000000001]
    for bits in (12, 32):
        limit = 1 << (bits-1)
        values.extend([limit, limit-1, -limit & MASK, (-limit-1) & MASK])
    values.extend(rng.getrandbits(64) for _ in range(18))
    checks = []
    for j, k in enumerate(values):
        for add in (False, True):
            name = f"wide{j}_{int(add)}"
            body = f"%r = add i64 %y, {k} ret i64 %r" if add else f"ret i64 {k}"
            code = compile_leaf(root, f"define i64 @{name}(i64 %x, i64 %y) {{ {body} }}")
            rv = sp.check_output(["build/llvm-leaf-rv64", root/"leaf.bc"])
            asm.append(f".balign 4\n.global {name}\n{name}:\n.byte " + ",".join(map(str, rv)))
            if not add:
                assert len(rv) <= 9*4 and len(code) <= 3*8
                if k == 1 << 63:
                    assert len(rv) == 3*4  # signed seed, one variable shift, return
            for y in (0, MASK, rng.getrandbits(64)):
                assert run_frame(code, 0, y)[0] == (k + add*y) & MASK
            checks.append(f"extern U {name}(U,U); if ({name}(0,x) != {k}UL + {int(add)}*x) return 98;")
    # A branch over a wide return must count every emitted slot.
    branch = compile_leaf(root, """define i64 @widearm(i64 %x, i64 %y) {
        %c = icmp eq i64 %y, 0
        br i1 %c, label %yes, label %no
      yes:
        ret i64 7
      no:
        ret i64 1311768467463790320
    }""")
    assert run_frame(branch, 0, 0)[0] == 7
    assert run_frame(branch, 0, 1)[0] == values[0]
    rv = sp.check_output(["build/llvm-leaf-rv64", root/"leaf.bc"])
    asm.append(".balign 4\n.global widearm\nwidearm:\n.byte " + ",".join(map(str, rv)))
    checks.append("extern U widearm(U,U); if (widearm(0,x) != (x ? 0x123456789abcdef0UL : 7)) return 97;")
    print(len(checks), "constant leaves per target")
    return "static int constants(U x) { " + " ".join(checks) + " return 0; }"


def paths(root):
    predicates = "eq ne slt sgt ult ugt ule uge".split()
    modules, asm, irs = [], [], []
    for j, pred in enumerate(predicates):
        ir = f"""define i64 @ref{j}(ptr %p, i64 %y) {{
          %v = load i64, ptr %p, align 8
          %x = add i64 %v, -16
          %test = icmp {pred} i64 %x, %y
          br i1 %test, label %yes, label %no
        yes:
          %a = xor i64 %x, %y
          store i64 %a, ptr %p, align 8
          ret i64 31
        no:
          %b = sub i64 %y, %x
          store i64 %b, ptr %p, align 8
          %again = load i64, ptr %p, align 8
          %z = mul i64 %again, 7
          ret i64 %z
        }}"""
        irs.append(ir)
        modules.append(compile_leaf(root, ir))
        rv = sp.check_output(["build/llvm-leaf-rv64", root/"leaf.bc"])
        assert rv == sp.check_output(["build/llvm-leaf-rv64", root/"leaf.bc"])
        asm.append(f".balign 4\n.global got{j}\ngot{j}:\n.byte " + ",".join(map(str, rv)))
    # All six RV64 homes are live. Only the right operand dies at sub.
    tight = """define i64 @ref_tight(i64 %a,i64 %b,i64 %c,i64 %d,i64 %e,i64 %f) {
      %x = sub i64 %a, %b
      %y = xor i64 %x, %a
      %p = add i64 %y, %c
      %q = add i64 %p, %d
      %r = add i64 %q, %e
      %z = add i64 %r, %f
      ret i64 %z
    }"""
    sp.run(["llvm-as", "-o", root/"tight.bc"], input=tight, text=True, check=True)
    rv = sp.check_output(["build/llvm-leaf-rv64", root/"tight.bc"])
    asm.append(".balign 4\n.global tight\ntight:\n.byte " + ",".join(map(str, rv)))
    # Force each combination of surviving inputs, including both-live
    # subtract and multiply. Shift counts are bounded by the test driver.
    arithmetic = []
    for op in "add sub mul and or xor shl lshr ashr".split():
        for live in range(4):
            j = len(arithmetic)
            lines = [f"define i64 @check{j}(i64 %x, i64 %y) {{", f"%z = {op} i64 %x, %y"]
            last = "%z"
            for bit, arg in enumerate(("x", "y")):
                if live & (1 << bit):
                    lines.append(f"%u{bit} = add i64 {last}, %{arg}")
                    last = f"%u{bit}"
            lines.append(f"ret i64 {last} }}")
            ir = "\n".join(lines)
            code = compile_leaf(root, ir)
            rv = sp.check_output(["build/llvm-leaf-rv64", root/"leaf.bc"])
            asm.append(f".balign 4\n.global alu{j}\nalu{j}:\n.byte " + ",".join(map(str, rv)))
            arithmetic.append((ir, code))
    # Clang emits a shared return phi for this conditional store.
    update = root/"update.bc"
    sp.run(["clang", "-O2", "-emit-llvm", "-c", "benchmarks/meaning/leaf.c", "-o", update],
           check=True)
    update_code = sp.check_output(["build/llvm-leaf", update])
    rv = sp.check_output(["build/llvm-leaf-rv64", update])
    asm.append(".balign 4\n.global update\nupdate:\n.byte " + ",".join(map(str, rv)))
    for x in range(1024):
        v = x * 0x123456789abcdef & MASK
        y = v if x % 2 else x + 1
        expected = (31, v) if v == y else ((v+3) & MASK, v*7 & MASK)
        assert run_frame(update_code, v, y) == expected
    print("C conditional store:", len(update_code), "eBPF bytes,", len(rv), "RV64 bytes")
    # Compare both the updated memory and return with Clang on each ISA.
    refs = irs + [ir for ir, _ in arithmetic]
    so = root/"paths.so"
    sp.run(["clang", "-shared", "-O2", "-fPIC", "-xir", "-", "-o", so],
           input="\n".join(refs), text=True, check=True)
    host = ctypes.CDLL(str(so))
    rng = random.Random(101)
    u = ctypes.c_uint64
    for j, code in enumerate(modules):
        ref = getattr(host, f"ref{j}")
        ref.argtypes, ref.restype = [ctypes.POINTER(u), u], u
        for i in range(1024):
            x = rng.getrandbits(64)
            y = (x-16) & MASK if i % 4 == 0 else rng.getrandbits(64)
            cell = u(x)
            assert run_frame(code, x, y) == (ref(ctypes.byref(cell), y), cell.value)
    for j, (_, code) in enumerate(arithmetic):
        f = getattr(host, f"check{j}")
        f.argtypes, f.restype = [u, u], u
        for k in range(256):
            x = rng.getrandbits(64)
            y = k % 64 if j >= 24 else rng.getrandbits(64)
            assert execute(code, x, y) == f(x, y)
    cc = ["clang", "--target=riscv64-linux-gnu", "-march=rv64im", "-mabi=lp64",
          "-O2", "-fno-pic", "-ffreestanding", "-fno-stack-protector"]
    driver = ['typedef unsigned long U;', '#include "linux.h"', "typedef U F(U*,U);"]
    driver.append(wide_constants(root, asm))
    driver.append(shared_graphs(root, asm))
    driver.append(regions(root, asm))
    driver += [f"extern F got{i}, ref{i};" for i in range(len(irs))]
    driver += ["extern F update;", "extern U tight(U,U,U,U,U,U);", "typedef U Alu(U,U);"]
    driver += [f"extern Alu alu{i}, check{i};" for i in range(len(arithmetic))]
    driver += ["static Alu *ops[][2] = {"] + [
        f"{{alu{i}, check{i}}}," for i in range(len(arithmetic))] + ["};"]
    driver += ["static F *pairs[][2] = {"] + [f"{{got{i}, ref{i}}}," for i in range(len(irs))]
    driver += ["""};
    int main(void) {
        if (graphs()) return 96;
        if (regions()) return 95;
        if (constants(0) || constants(~0UL) || constants(random64())) return 98;
        for (U j=0; j<sizeof(ops)/sizeof(*ops); ++j)
            for (U i=0; i<256; ++i) {
                U x=random64(), y=j>=24 ? i%64 : random64();
                if (ops[j][0](x,y)!=ops[j][1](x,y)) return 101+j;
            }
        for (U i=0; i<1024; ++i) {
            U x=random64(), v=x, y=i%2 ? x : i;
            if (tight(x,y,v,i,7,11)!=((x-y)^x)+v+i+18) return 99;
            U r=update(&v,y);
            if (r!=(x==y ? 31 : x+3) || v!=(x==y ? x : x*7)) return 100;
        }
        for (U j=0; j<sizeof(pairs)/sizeof(*pairs); ++j)
            for (U i=0; i<1024; ++i) {
                U a=random64(), b=a, y=i%4 ? random64() : a-16;
                U v=pairs[j][0](&a,y), w=pairs[j][1](&b,y);
                if (a!=b || v!=w) return j+1;
            }
        return 0;
    }"""]
    objs = []
    for lang, src in (("assembler", asm), ("ir", refs), ("c", driver)):
        obj = root/(lang+".o")
        sp.run([*cc, "-Ibenchmarks/meaning", "-x"+lang, "-c", "-", "-o", obj],
               input="\n".join(src)+"\n", text=True, check=True)
        objs.append(obj)
    sp.check_call(["ld.lld", "--no-relax", "-static", *objs, "-o", root/"run"])
    runner = [] if platform.machine() == "riscv64" else [
        shutil.which("qemu-riscv64") or "qemu-riscv64-static"]
    sp.check_call([*runner, root/"run"], timeout=30)
    # The branch target would exceed the finite encoding table.
    stores = "store i64 %y, ptr %p, align 8\n" * 16
    far = f"""define i64 @far(ptr %p, i64 %y) {{
      %test = icmp eq i64 %y, 1
      br i1 %test, label %yes, label %no
    yes:
      ret i64 2
    no:
      {stores}
      ret i64 %y
    }}"""
    compile_leaf(root, far, False)
    bad = sp.run(["build/llvm-leaf-rv64", root/"leaf.bc"], capture_output=True)
    assert bad.returncode and not bad.stdout
    # A direct arithmetic immediate replaces one literal load on each target.
    code = compile_leaf(root, "define i64 @offset(i64 %x) { %r = add i64 %x, 7 ret i64 %r }")
    assert len(code) == 24
    assert len(sp.check_output(["build/llvm-leaf-rv64", root/"leaf.bc"])) == 8
    for body in ("load volatile i64, ptr %p, align 8", "load i64, ptr %p, align 1"):
        compile_leaf(root, f"define i64 @bad(ptr %p,i64 %y) {{ %r = {body} ret i64 %r }}", False)
        bad = sp.run(["build/llvm-leaf-rv64", root/"leaf.bc"], capture_output=True)
        assert bad.returncode and not bad.stdout
    print("9216 liveness checks per target, 1024 saturated RV64 checks")
    print("8192 memory and branch checks each on eBPF and RV64")


def immediates(root):
    """Compare complete leaves with independent Fiat assembly, including sign edges."""
    from function_folds import encode

    from copy import copy
    from llvm_leaf import dag, domain

    lib = dag.means.Lib("lib/rv64.fi")
    rule = copy(lib.find("addi x10, x11, 1")[0].rule)
    assert domain(rule, 4, "+") == 12
    from llvm_leaf import upper_field
    upper = copy(lib.find("lui x10, 4096")[0].rule)
    assert upper_field(upper, 12, 4) == 0xfffff000
    parent_src = Path("lib/rv64.fi").read_text()
    source = Path(upper.file).read_text() + "\n" + parent_src
    upper.file = root / "bad_upper.fi"
    for old, new in (("(imm & 4095)", "(imm & 8191)"), ("(imm >> 12) & 0xFFFFF", "(imm >> 13) & 0xFFFFF")):
        assert old in source, old
        upper.file.write_text(source.replace(old, new))
        assert upper_field(upper, 12, 4) is None

    source = Path(rule.file).read_text() + "\n" + parent_src
    rule.file = root / "bad.fi"
    for old, new in (("fits(12, imm)", "fits(11, imm)"),
                     ("imm & 0xFFF", "imm & 0x7FF"),
                     ("rv.i 0, 0x13, d, s, v", "rv.i 0, 0x13, d, s, v + 1")):
        assert old in source, old
        rule.file.write_text(source.replace(old, new))
        try:
            domain(rule, 4, "+")
        except ValueError:
            continue
        raise AssertionError(new)

    bc = root / "imm.bc"
    for arch, compiler, width in (("ebpf", "build/llvm-leaf", 32),
                                  ("rv64", "build/llvm-leaf-rv64", 12)):
        limit = 1 << (width-1)
        cases = []
        ops = ["literal", "add", "and", "or", "xor"]
        if arch == "ebpf":
            ops.extend(["sub", "mul"])
        for k in (-limit-1, -limit, -limit+1, -limit//3, -17, 32, limit//3, limit-1, limit):
            for op in ops:
                body = f"ret i64 {k}" if op == "literal" else f"%r = {op} i64 %x, {k} ret i64 %r"
                ir = f"define i64 @f(i64 %x) {{ {body} }}"
                sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
                result = sp.run([compiler, bc], capture_output=True)
                result.check_returncode()
                if not -limit <= k < limit:
                    assert len(result.stdout) > (16 if arch == "ebpf" else 8)
                    continue
                if arch == "ebpf":
                    lines = ([f"mov r0, {k}"] if op == "literal" else
                             [f"{op} r1, {k}", "mov r0, r1"]) + ["exit"]
                else:
                    lines = [f"li x10, {k}" if op == "literal" else f"{op}i x10, x10, {k}",
                             "jalr x0, x1, 0"]
                cases.append((lines, result.stdout))
        raw = encode(arch, [s for lines, _ in cases for s in lines])
        for lines, code in cases:
            assert code == b"".join(raw[s] for s in lines), (lines, code.hex())
        print(arch, len(cases), "immediate leaves matched Fiat,", 2*len(ops), "wide fallbacks")


def main(root):
    immediates(root)
    inverse_check()
    field_check()
    paths(root)
    rng = random.Random(100)
    ops = "add sub mul and or xor shl lshr ashr".split()
    codes, source = [], []
    for j, op in enumerate(ops):
        # Keep both operands live, constrain shifts to the LLVM defined domain,
        # and use the same register twice in the final multiply.
        ir = f"""define i64 @f{j}(i64 %a, i64 %b) {{
          %k = and i64 %a, %b
          %x = {op} i64 %b, %a
          %y = sub i64 %x, %a
          %z = xor i64 %k, %y
          %r = mul i64 %z, %z
          ret i64 %r
        }}"""
        codes.append(compile_leaf(root, ir))
        source.append(ir)
    so = root / "ref.so"
    sp.run(["clang", "-O2", "-shared", "-fPIC", "-xir", "-", "-o", so],
           input="\n".join(source), text=True, check=True)
    ref = ctypes.CDLL(str(so))
    for j, code in enumerate(codes):
        f = getattr(ref, f"f{j}")
        f.restype = ctypes.c_uint64
        f.argtypes = [ctypes.c_uint64, ctypes.c_uint64]
        for i in range(1024):
            a = i % 64 if j >= 6 else rng.getrandbits(64)
            b = [0, MASK, 1 << 63][i] if i < 3 else rng.getrandbits(64)
            assert execute(code, a, b) == f(a, b)
    for body in ("udiv i64 %a, %b",):
        compile_leaf(root, f"define i64 @bad(i64 %a,i64 %b) {{ %r = {body} ret i64 %r }}", False)
    # Two still-live inputs need a copy when all six homes are occupied.
    compile_leaf(root, """define i64 @pressure(i64 %a, i64 %b, i64 %c, i64 %d, i64 %e) {
      %t = add i64 %a, %b
      %u = sub i64 %a, %b
      %v = xor i64 %a, %c
      %w = xor i64 %b, %d
      %r = xor i64 %t, %e
      ret i64 %r
    }""", False)
    bc = root / "source.bc"
    source = """unsigned long long mix(unsigned long long x, unsigned long long y) {
        return (x ^ y) * (x - y);
    }"""
    sp.run(["clang", "-O2", "-emit-llvm", "-xc", "-c", "-", "-o", bc],
           input=source, text=True, check=True)
    code = sp.check_output(["build/llvm-leaf", bc])
    for _ in range(1024):
        a, b = rng.getrandbits(64), rng.getrandbits(64)
        assert execute(code, a, b) == ((a ^ b) * (a - b)) & MASK
    print("C mix:", len(code), "bytes, 1024 results")
    print(len(codes) * 1024, "eBPF results matched Clang")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp))
