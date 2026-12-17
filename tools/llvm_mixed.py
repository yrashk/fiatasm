"""Mine RV64 producers indexed by source operation and demanded representation."""

from collections import defaultdict
from dataclasses import dataclass
import sys

import z3

from function_costs import cost
from function_folds import encode
from llvm_covers import dag, defined
from llvm_memory import load, pure_reads
from llvm_strength import WIDTHS, prove

X, Y = dag.X, dag.Y
BIN = "add sub mul and or xor shl lshr ashr".split()
CMP = "eq ne ugt uge ult ule sgt sge slt sle".split()
SHIFT = {"shl", "lshr", "ashr"}


def project(v, w, signed=False):
    return (z3.SignExt if signed else z3.ZeroExt)(64-w, z3.Extract(w-1, 0, v))


@dataclass
class Form:
    name: str
    bits: int
    price: tuple
    expr: object
    field: int


def bits_for(head, field, memory=False):
    def stmt(d, a, b):
        if memory:
            return f"{head} x{d}, [x{a} + {b}]"
        return f"{head} x{d}, x{a}, " + (str(b) if field else f"x{b}")

    # Validate the RV I/R format, including high registers and tied fields.
    values = {0: [1, 11, 31], 5: [0, 1, 31], 6: [0, 1, 32, 63],
              12: [-2048, -1, 0, 1, 2047]}[field]
    cases = [(d, a, b) for b in values for d, a in
             [(12, 10), (31, 31), (1, 31), (31, 1), (11, 11)]]
    raw = encode("rv64", [stmt(*case) for case in cases])
    mask = (1 << (field or 5))-1
    bits = int.from_bytes(raw[stmt(*cases[0])], "little") & ~(mask << 20 | 0xf8f80)
    for d, a, b in cases:
        word = bits | (b & mask) << 20 | a << 15 | d << 7
        assert raw[stmt(d, a, b)] == word.to_bytes(4, "little")
    return bits


def symbolic(lib, stmt):
    # Bind the immediate as an independent symbolic register. Require a
    # single unconditional assignment with no effects or hidden inputs.
    def replace(node, v):
        if node == ("k", 17):
            return v
        if isinstance(node, (list, tuple)):
            return type(node)(replace(x, v) for x in node)
        return node

    body = lib.bind(*lib.find(stmt))
    assert replace(body, ("k", 19)) == lib.bind(*lib.find(stmt.replace("17", "19")))
    assert len(body) == 1 and body[0][:3] == ("wreg", "reg", 12)
    ir = replace(body, ("reg", "reg", 11, 0, 64, "zext"))
    [(cond, state, pc, trap)] = dag.means.Smt(lib).run(ir, 0, 4)
    assert not (cond or trap or state.undef_when or state.scalars) and pc == 4
    assert state.mem == "init_mem" and set(state.regs) == {("reg", i) for i in (10, 11, 12)}
    return dag.term(state.term(state.get("reg", 12)), (10, 11), False)


def inventory(lib):
    for head in dag.BASE["rv64"].split():
        reg = head + " x12, x10, x11"
        imm = head + " x12, x10, 17"
        if lib.find(reg) and not lib.find(imm):
            m = lib.find(reg)[0]
            if len(m.body) != 1 or m.body[0][0] != "set":
                continue
            expr = dag.term(dag.project(lib, reg, m, 4, 12), (10, 11), False)
            yield Form(head, bits_for(head, 0), cost(lib, reg), expr, 0)
        elif lib.find(imm):
            probes = [imm.replace("17", str(i)) for i in (32, 64)]
            raw = encode("rv64", probes)
            field = 12 if probes[1] in raw else 6 if probes[0] in raw else 5
            yield Form(head, bits_for(head, field), cost(lib, imm), symbolic(lib, imm), field)


def signature(expr, samples):
    return tuple(dag.eval_at(expr, dag.val(x), dag.val(y)) for x, y in samples)


def search(forms, w, mode, shift):
    # mode 0 is register-register, 1 a small nonnegative literal, 2 zero,
    # 3 a unary projection from an arbitrary register.
    limit = w-1 if shift else min(2046, (1 << (w-1))-1)
    bound = (1 << w)-1
    high = 1 << (w-1)
    values = [0, 1, 2, high, high-1, bound, 0x9b55ccdaad37caec]
    samples = [(x & (dag.MASK if mode == 3 else bound),
                0 if mode >= 2 else y % (limit+1 if shift or mode else bound+1))
               for x in values for y in (0, 1, 3, limit, high, bound)]
    guard = z3.And(z3.BoolVal(True) if mode == 3 else z3.ULE(X, bound),
                   z3.ULE(Y, 0 if mode >= 2 else limit if shift or mode else bound))
    buckets = defaultdict(list)
    for f in forms:
        if not f.field:
            choices = [(0, X, Y), (1, Y, X)] if mode == 0 else []
        else:
            choices = []
            if mode == 1:
                choices += [(2, X, Y), (3, X, -Y), (4, X, Y+1)]
            if mode >= 2:
                choices += [(5, X, dag.val(k)) for k in (0, 1, -1, w-1, bound)]
        for recipe, a, b in choices:
            if f.field:
                if mode >= 2 and not -(1 << 11) <= b.as_signed_long() < (1 << 11):
                    continue
                fits = b == project(b, 12, True) if f.field == 12 else z3.ULT(b, 1 << f.field)
                if not prove(z3.And(guard, z3.Not(fits))):
                    continue
            expr = dag.apply(f.expr, a, b)
            param = b.as_signed_long() if recipe == 5 else 0
            buckets[signature(expr, samples)].append((f.price, f.name, recipe, param, f.bits, expr))

    def match(goal):
        for price, name, action, param, bits, expr in sorted(
                buckets.get(signature(goal, samples), ()), key=lambda x: x[:5]):
            if prove(z3.And(guard, expr != goal), limit=500000):
                return name, bits, action, param, expr
    return match


def generate():
    lib = dag.means.Lib("lib/rv64.fi")
    source = dag.means.Lib("lib/llvm.fi")
    forms = list(inventory(lib))
    names = BIN + ["icmp."+n for n in CMP] + ["cast"]
    terms = {name: defined(source, name) for name in names[:-1]}
    print("// Generated by tools/llvm_mixed.py. Zero means no proved cover.")
    print("static constexpr int mixedOp(unsigned op) {\n  switch (op) {")
    for i, op in enumerate(BIN):
        print(f"  case Instruction::{op.capitalize().replace("shr", "Shr")}: return {i};")
    print("  default: return -1;\n  }\n}")
    print(f"static constexpr unsigned mixedCmp = {len(BIN)}, mixedCast = {len(names)-1};")
    print("static constexpr auto mixedTable = [] {")
    print(f"  struct {{ MixRule entry[4][{len(names)}][2][4]; unsigned load[3]; }} t{{}};")
    hits = 0
    for j, w in enumerate(WIDTHS):
        for mode in range(4):
            for shift in (False, True):
                if shift and mode >= 2:
                    continue
                match = search(forms, w, mode, shift)
                for i, name in enumerate(names):
                    if (name == "cast") != (mode == 3) or (name in SHIFT) != shift:
                        continue
                    pred = name.startswith("icmp.")
                    if w == 64 and not pred:
                        continue
                    if name == "cast":
                        value = X
                    else:
                        valid, expr = terms[name]
                        a = project(X, w, name == "ashr" or pred)
                        b = project(Y, w, pred)
                        assert prove(z3.And(z3.ULT(Y, w) if shift else True,
                                                z3.Not(dag.apply(valid, a, b))))
                        value = dag.apply(expr, a, b)
                    for sign in range(1 if pred else 2):
                        hit = match(project(value, w, sign))
                        if hit:
                            op, bits, recipe, param, result = hit
                            # Recheck the chosen encoding without the zero-home
                            # precondition. Preserve only literal constraints.
                            loose = 0
                            if not pred and not shift and mode < 3:
                                bound = min(2046, (1 << (w-1))-1)
                                domain = (True, z3.ULE(Y, bound), Y == 0)[mode]
                                goal = project(value, w, sign)
                                if prove(z3.And(domain, result != goal)):
                                    loose = 2
                                elif prove(z3.And(domain, project(result, w) != project(goal, w))):
                                    loose = 1
                            suffix = f", {loose}" if loose else ""
                            print(f"  t.entry[{j}][{i}][{sign}][{mode}] = "
                                  f"{{0x{bits:x}, {param}, {recipe}{suffix}}}; // {name} -> {op}")
                            hits += 1
    reads = list(pure_reads(lib, "x12", "x10"))
    for i, w in enumerate(WIDTHS[:-1]):
        goal = z3.SignExt(64-w, load(w//8))
        price, stmt = min((cost(lib, s), s) for expr, s, n in reads
                          if n*8 == w and prove(expr != goal, "QF_ABV"))
        # The address is exactly base plus the captured displacement.
        body = lib.find(stmt)[0].body
        assert len(body) == 1 and body[0][0] == "set"
        assert str(body).count("'load'") == 1
        assert str(body).count("('v', 'b')") == str(body).count("('v', 'o')") == 1
        assert str(("call", "load", [("k", w//8), ("bin", "+", ("v", "b"), ("v", "o"))])) in str(body)
        head = stmt.split()[0]
        bits = bits_for(head, 12, True)
        print(f"  t.load[{i}] = 0x{bits:x}; // {head} {price}")
    print("  return t;\n}();")
    print(len(forms), "forms,", hits, "typed productions", file=sys.stderr)


if __name__ == "__main__":
    generate()
