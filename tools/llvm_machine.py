"""Mine register-only realizations of ALU literals without changing LLVM IR."""

from dataclasses import dataclass
from functools import lru_cache
import re

import z3

from function_costs import cost
from function_folds import encode
from llvm_compact import result
from llvm_parameters import primitives
from llvm_predicates import X, Y, binary_domains, dag, prove

MASK = (1 << 64) - 1
PROBES = (0, 1, MASK, 0x13579bdf2468ace0, 0x8000000000000000)


@dataclass
class Step:
    stmt: str
    expr: z3.BitVecRef
    price: tuple
    # A transfer can start a path in a fresh destination.
    transfer: bool
    count: int
    code: tuple


def alphabet(lib):
    names = {kind: [next(s for s, pair in lib.regs.items() if pair == (kind, i))
                    for i in range(16)] for kind in ("reg", "reg32", "reg16", "reg8")}
    forms = {}
    for rule in lib.rules:
        if not rule.meaning:
            continue
        args = [p[2] for p in rule.pat if p[0] == "cap"]
        if not args or args[0] not in ("reg", "reg32"):
            continue
        dst = names[args[0]][0]
        if args == ["reg"]:
            rhs = [("", 0)]
        elif args == ["reg", None]:
            rhs = [(", 1", 1)]
        elif len(args) == 2 and args[1] in names:
            rhs = [(", " + names[args[1]][1], 0)]
        else:
            continue
        for suffix, n in rhs:
            stmt = rule.head + " " + dst + suffix
            found = lib.find(stmt)
            if found and found[0] == rule.meaning:
                forms[stmt] = args, n
    for sample, raw in sorted(encode("x64", forms).items()):
        args, count = forms[sample]
        if count and raw[:2] != b"\x48\xc1":
            continue
        if not count and len(raw) not in (3, 4):
            continue
        # The encoder supports one REX prefix, optional 0F, opcode, ModRM
        # and an optional count byte. Learn the direction from ModRM.
        if raw[0] not in (64, 72) or (len(raw) == 4 and not count and raw[1] != 15):
            continue
        mod = raw[2 if count else -1]
        pair = len(args) == 2 and not count
        if mod < 192 or (pair and mod not in (193, 200)) or (not pair and mod & 7):
            continue
        wide = raw[0] == 72
        opcode = int.from_bytes(raw[1:2] if count else raw[1:-1], "big")
        for n in (range(1, 64) if count else [0]):
            for transfer in ([False, True] if pair else [False]):
                def render(d, s):
                    tail = ""
                    if pair:
                        tail = ", " + names[args[1]][s if transfer else d]
                    elif count:
                        tail = f", {n}"
                    return sample.split()[0] + " " + names[args[0]][d] + tail

                stmt = render(0, 1)
                body = lib.bind(*lib.find(stmt))
                if "load" in str(body) or "store" in str(body):
                    continue
                try:
                    text = result(lib, stmt)
                except KeyError:
                    continue
                source = "init_r1" if transfer else "init_r0"
                if not text or re.search("init_|undef_", text.replace(source, "")):
                    continue
                term = z3.parse_smt2_string(f"(assert (= {text} {source}))",
                                            decls={source: X})[0].arg(0)
                kind = (1 if mod == 193 else 2) if pair else 0
                field = 0 if pair else (mod >> 3) & 7
                # Validate rebinding over all register numbers, including
                # extension bits, before accepting a template.
                cases = {}
                for d in range(16):
                    for s in (range(16) if transfer else [d]):
                        reg, rm = [(field, d), (d, s), (s, d)][kind]
                        rex = raw[0] | ((reg >> 3) << 2) | (rm >> 3)
                        m = 192 | ((reg & 7) << 3) | (rm & 7)
                        cases[render(d, s)] = bytes([rex]) + raw[1:2 if count else -1] + bytes(
                            [m] + ([n] if count else []))
                if encode("x64", cases) != cases:
                    continue
                term = z3.simplify(term)
                # A constant self-operation needs no input copy. Kind 3
                # binds both register fields to the destination.
                independent = pair and not transfer and z3.is_bv_value(term)
                if independent:
                    kind = 3
                yield Step(stmt, term, cost(lib, stmt), transfer or independent, n,
                           (opcode, kind, field, int(wide), n))


@lru_cache(None)
def price(lib, name, base, k, tied):
    # Mirror the emitter's literal paths. Charge copies even on machines
    # with zero move latency, since they still consume front-end bandwidth.
    signed = k if k < 1 << 63 else k - (1 << 64)
    offset = signed if name == "add" else -signed
    if name in ("add", "sub") and -(1 << 31) <= offset < 1 << 31:
        return cost(lib, "lea rax, [rcx + 8]")
    if name == "mul" and -(1 << 31) <= signed < 1 << 31:
        return cost(lib, "imul rax, rcx, 7")
    lat, work = base
    if not tied:
        copy = cost(lib, "mov rax, rcx")
        work += copy[1]
        lat += copy[0]
    if not -(1 << 31) <= signed < 1 << 31:
        literal = cost(lib, "mov rcx, 4294967296")
        lat = max(lat, literal[0] + base[0])
        work += literal[1]
    return lat, work


def search(lib):
    targets, _ = binary_domains(lib)
    ops = list(zip(sorted(targets), primitives(targets), strict=True))
    steps = list(alphabet(lib))
    # Sample inversion. For each operator find a probe whose output is
    # the unknown literal or its negation. Prove this before using it.
    inverse = {}
    for name, _ in ops:
        term = targets[name][0]
        for j, v in enumerate(PROBES):
            t = z3.substitute(term, (X, z3.BitVecVal(v, 64)))
            for sign in (1, -1):
                if prove(t != sign * Y):
                    inverse[name] = j, sign
                    break
            if name in inverse:
                break
    assert len(inverse) == len(ops)
    best = {}
    probes = {w: [z3.BitVecVal(v & ((1 << w) - 1), 64) for v in PROBES]
              for w in (32, 64)}

    def consider(path, expr, w):
        mask = (1 << w) - 1
        sample = tuple(z3.simplify(z3.substitute(expr, (X, x))).as_long() for x in probes[w])
        if any(v > mask for v in sample):
            return
        latency, work = (sum(step.price[i] for step in path) for i in range(2))
        for name, (_, fn) in ops:
            j, sign = inverse[name]
            k = sample[j] * sign & mask
            if any(fn(v & mask, k) & mask != a for v, a in zip(PROBES, sample)):
                continue
            goal, base = targets[name]
            for tied in (False, True):
                if not tied and (not path or not path[0].transfer):
                    continue
                old = price(lib, name, base, k if w == 64 else 0, tied)
                score = latency + work
                if score >= sum(old) or latency > old[0]:
                    continue
                key = name, w, k, tied
                size = sum(3 + (s.code[0] > 255) + bool(s.count) for s in path)
                rank = score, latency, size, tuple(s.stmt for s in path)
                if key in best and best[key][0] <= rank:
                    continue
                want = z3.substitute(goal, (Y, z3.BitVecVal(k, 64))) & mask
                if prove(z3.And(X & ~mask == 0, expr != want)):
                    best[key] = rank, path, sum(old) - score

    for w in (32, 64):
        consider([], X, w)
        for a in steps:
            consider([a], a.expr, w)
            for b in steps:
                # One free count per path. Two count fields must agree.
                if a.count and b.count and a.count != b.count:
                    continue
                if b.transfer:
                    continue
                if not (a.transfer or a.count):
                    continue
                consider([a, b], z3.substitute(b.expr, (X, a.expr)), w)
    return best


def generate():
    best = search(dag.means.Lib("lib/x64.fi"))
    codes = sorted({s.code for _, path, _ in best.values() for s in path})
    assert 0 < len(codes) < 256
    print("// Generated by tools/llvm_machine.py. Zero denotes an empty step.")
    print("static constexpr struct { unsigned short opcode; unsigned char kind, field, wide, count; }")
    print("machineSteps[] = { {},")
    for code in codes:
        print("  {%d,%d,%d,%d,%d}," % code)
    print("};")
    print("struct MachinePlan { unsigned char first, second, saving; };")
    print("static constexpr MachinePlan machinePlan(unsigned op, unsigned w, uint64_t k, bool tied) {")
    print("  switch (op * 64 + w) {")
    for name, w in sorted({(name, w) for name, w, _, _ in best}):
        print(f"  case Instruction::{name.capitalize()} * 64 + {w}:\n    switch (k) {{")
        for key in sorted({k for op, bits, k, _ in best if (op, bits) == (name, w)}):
            plans = []
            for tied in (False, True):
                _, path, saving = best.get((name, w, key, tied), (None, [], 0))
                ids = [codes.index(s.code) + 1 for s in path] + [0, 0]
                plans.append("MachinePlan{%d,%d,%d}" % (ids[0], ids[1], saving))
            print(f"    case {key}ULL: return tied ? {plans[1]} : {plans[0]};")
        print("    }\n    break;")
    print("  }\n  return {};\n}")


if __name__ == "__main__":
    generate()
