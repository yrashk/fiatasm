"""Discover binary scalar FP forms in the two scratch lanes used by llvm-object."""

from itertools import product

import z3

import means
from function_folds import encode

OPS = ("fadd", "fsub", "fmul", "fdiv")


def primitives(node):
    if isinstance(node, (list, tuple)):
        if node and node[0] == "call" and node[1] in OPS:
            yield node[1], node[2][0][1]
        for child in node:
            yield from primitives(child)


class Scalar(means.Smt):
    """Abstract a shared IEEE primitive, keeping its arguments symbolic.

    The target must work for *any* result of that same operation with
    those operands and rounding. NaN inputs imply NaN outputs. Keep the
    status bits arbitrary and compare results modulo NaN payloads.
    """

    def copy(self):
        child = Scalar(self.lib, self.regs, self.scalars, self.mem)
        child.size = self.size
        child.undef_when = self.undef_when.copy()
        return child

    def call(self, name, args):
        if name.startswith("fexc."):
            return "(bvand flags #x000000000000001f)"
        if name not in (*OPS, "fprop", "fisnan"):
            return super().call(name, args)
        bits, *values = args
        a, *rest = map(self.term, values)
        if name == "fisnan":
            return f"(ite (nan {a}) {means.bv(1)} {means.bv(0)})"
        b = rest[0]
        test = f"(or (nan {a}) (nan {b}))"
        if name == "fprop":
            return f"(ite {test} propagated arbitrary)"
        return f"(ite {test} qnan ({name}{bits} (low {a}) (low {b}) {rest[1]}))"


def matches(lib, ir, bank, first, op, bits, boxed):
    mask = (1 << bits) - 1
    inf = 0x7f800000 if bits == 32 else 0x7ff0000000000000
    qnan = inf | ((1 << (bits - 1)) - inf) // 2
    upper = means.M ^ mask if boxed else 0
    bv = means.bv
    setup = f"""
    (define-sort B () (_ BitVec 64))
    (declare-const lhs B) (declare-const rhs B)
    (declare-const status B) (declare-const flags B) (declare-const arbitrary B)
    (declare-const payload B)
    (declare-fun {op}{bits} (B B B) B)
    (define-fun low ((x B)) B (bvand x {bv(mask)}))
    (define-fun nan ((x B)) Bool (bvugt (bvand x {bv(mask >> 1)}) {bv(inf)}))
    (define-fun qnan () B {bv(qnan)})
    (define-fun propagated () B (bvor (low payload) qnan))
    (define-fun canon ((x B)) B (ite (nan x) qnan (low x)))
    """
    regs = {(bank, first): "lhs", (bank, first + 1): "rhs"}
    machine = Scalar(lib, regs, {"mxcsr": "(bvor #x0000000000001f80 (bvand status #x000000000000003f))",
                                 "frm": 0, "fflags": "(bvand status #x000000000000001f)"})
    want = machine.call(op, [bits, "lhs", "rhs", 0])
    solver = z3.SolverFor("QF_UFBV")
    solver.set(rlimit=200000)
    bad = []
    for guard, state, pc, trap in machine.run(ir, 0, 4):
        if trap or pc != 4 or state.mem != "init_mem" or state.undef_when:
            return False
        if set(state.regs) - {*regs, (bank + "h", first)}:
            return False
        if set(state.scalars) - {"mxcsr", "fflags", "frm"}:
            return False
        got = state.term(state.get(bank, first))
        bad.append(f"""(and {guard or 'true'} (or
          (distinct (canon {got}) (canon {want}))
          (distinct (bvand {got} {bv(upper)}) {bv(upper)})
          (distinct {state.term(state.get(bank, first + 1))} rhs)
          (distinct (bvand {state.term(state.st('mxcsr'))} {bv(0xffffffc0)}) {bv(0x1f80)})
          (distinct {state.term(state.st('frm'))} {bv(0)})))""")
    solver.from_string(setup + f"""
      (assert (= (bvand lhs {bv(upper)}) {bv(upper)}))
      (assert (= (bvand rhs {bv(upper)}) {bv(upper)}))
      (assert (or {' '.join(bad)}))""")
    return solver.check() == z3.unsat


def check(lib, ir, bank, first, op, bits, boxed):
    # The LLVM value profile observes a canonical NaN. Native targets may
    # preserve payloads. Do check the quiet bit, signed zero and RV boxing.
    sign = 1 << (bits - 1)
    inf = 0x7f800000 if bits == 32 else 0x7ff0000000000000
    quiet = (sign - inf) >> 1
    mask = 2 * sign - 1
    upper = means.M ^ mask if boxed else 0
    one = 0x3f800000 if bits == 32 else 0x3ff0000000000000
    samples = (0, sign, 1, one, one + 1, one | sign, inf - 1, inf, inf | sign,
               inf + 1, inf + quiet + 7)
    run = means.Concrete.build(ir, 0, 4, lib.scalars, lib)
    for a, b in product(samples, repeat=2):
        machine = means.Machine(lib)
        machine.R[bank][first:first + 2] = [upper | a, upper | b]
        expected = means.Concrete.call(op, [bits, a, b, 0])
        assert run(machine.R, machine.S, machine.mem, lambda: 0) == (4, None)
        got = machine.R[bank][first]
        assert not boxed or got & upper == upper
        got &= mask
        if (expected & (sign - 1)) > inf:
            assert (got & (inf | quiet)) == inf | quiet
        else:
            assert got == expected, (op, bits, a, b, got, expected)
        assert machine.R[bank][first + 1] == upper | b
        assert not machine.mem.b
        assert all(k in ("mxcsr", "fflags") or not v for k, v in machine.S.items())
        for file, values in machine.R.items():
            if file != bank:
                assert not any(values)
            else:
                assert not any(values[:first] + values[first + 2:])


def mine(arch, targets):
    lib = means.Lib(f"lib/{arch}.fi")
    bank, first = ("xmm", 0) if arch == "x64" else ("freg", 10 if arch == "rv64" else 0)
    registers = {(cls, i): name for name, (cls, i) in lib.regs.items()
                 if (cls == bank or lib.slices.get(cls, (None,))[0] == bank)}
    slots = [first, first + 1] if arch == "x64" else [first, first, first + 1]
    forms = {}
    for rule in lib.rules:
        if not rule.meaning or len(rule.pat) != 2 * len(slots):
            continue
        caps = [p[2] for p in rule.pat if p[0] == "cap"]
        if len(caps) != len(slots) or len(set(caps)) != 1 or (caps[0], first) not in registers:
            continue
        calls = set(primitives(rule.meaning.body))
        if len(calls) != 1:
            continue
        key, = calls
        stmt = rule.head + " " + ", ".join(registers[caps[0], i] for i in slots)
        binding = lib.find(stmt)
        if not binding or binding[0] != rule.meaning:
            continue
        ir = lib.bind(*binding)
        # Reject packed instructions even if the low lane matches.
        if any(s[0] == "wreg" and s[1] != bank and s[-1] != ("k", 0) for s in ir):
            continue
        if not matches(lib, ir, bank, first, *key, arch == "rv64"):
            continue
        check(lib, ir, bank, first, *key, arch == "rv64")
        assert key not in forms, (stmt, forms.get(key))
        forms[key] = stmt
    assert set(forms) == set(targets), forms
    codes = encode(arch, forms.values())
    for key in targets:
        code = codes[forms[key]]
        # The x64 assembler emits an empty REX for these low SSE registers.
        if arch == "x64" and len(code) == 5 and code[1] == 0x40:
            code = code[:1] + code[2:]
        assert len(code) == 4
        yield int.from_bytes(code, "little"), forms[key]


def generate():
    llvm = means.Lib("lib/llvm.fi")
    targets = []
    for bits in (32, 64):
        for name in OPS:
            ir = llvm.bind(*llvm.find(f"llvm.{name} v2, v0, v1"))
            # LLVM's resolved meaning is binary64. Instantiate the same
            # primitive at binary32 for the float IR type.
            call = ir[0][-1]
            assert ir == [("wreg", "reg", 2, 0, 64, "zext",
                           ("call", call[1], [("k", 64), llvm.reg("v0"), llvm.reg("v1"), ("k", 0)]))]
            targets.append((call[1], bits))
    print("// Generated by tools/llvm_fp_forms.py. Rows follow Native::machine().")
    print("static constexpr uint32_t fpBinary[3][8] = {")
    for arch in ("x64", "a64", "rv64"):
        print("    {")
        for code, stmt in mine(arch, targets):
            print(f"        0x{code:08x}, // {stmt}")
        print("    },")
    print("};")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("run generation with Python assertions enabled")
    generate()
