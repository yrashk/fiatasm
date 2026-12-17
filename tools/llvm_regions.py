"""Generate a bounded transducer for an i64 value and a dependent predicate."""

from collections import defaultdict

import z3

from function_costs import cost
from function_folds import encode, run
from llvm_memory import means
from llvm_predicates import X, Y, ZERO, binary_domains, conditions
from llvm_strength import prove


def signature(expr):
    values = [0, 1, 2, 3, 1 << 63, (1 << 63) - 1, -1, -3]
    samples = [z3.BitVecVal(v, 64) for v in values]
    bits = 0
    for x in samples:
        for y in samples:
            value = z3.simplify(z3.substitute(expr, (X, x), (Y, y)))
            assert z3.is_true(value) or z3.is_false(value)
            bits = bits * 2 + z3.is_true(value)
    return bits


def producers(lib, branches, bank="reg", stamp=signature):
    heads = {r.head for r in lib.rules if r.meaning and
             [p[2] for p in r.pat if p[0] == "cap"] == [bank, bank]}
    for head in sorted(heads):
        stmt = head + (" rax, rcx" if bank == "reg" else " eax, ecx")
        if not lib.find(stmt):
            continue
        body = lib.bind(*lib.find(stmt))
        if any(a[0] not in ("wtmp", "wst", "wreg") for a in body):
            continue
        try:
            paths = run(lib, stmt)
        except KeyError:  # Unsupported symbolic primitive.
            continue
        if len(paths) != 1:
            continue
        guard, state, pc, trap = paths[0]
        if (guard or trap or pc != 4 or state.undef_when or state.mem != "init_mem"
                or set(state.regs) != {("reg", 0), ("reg", 1)}
                or state.regs["reg", 1] != "init_r1"
                or set(state.scalars) - {"cf", "of", "sf", "zf", "pf", "af"}):
            continue
        term = state.term(state.get("reg", 0))
        decls = {"init_r0": X, "init_r1": Y}
        if "init_" in term.replace("init_r0", "").replace("init_r1", ""):
            continue
        if "undef_" in term or "init_r0" not in term or "init_r1" not in term:
            continue
        value = z3.parse_smt2_string(f"(assert (= {term} init_r0))", decls=decls)[0].arg(0)
        flags = defaultdict(list)
        for cc, expr in conditions(lib, branches, state, decls):
            flags[stamp(expr)].append((cc, expr))
        yield head, cost(lib, stmt), value, flags


def byte_opcode(lib, head, kind="reg"):
    regs = [(r, d) for r, (bank, d) in lib.regs.items() if bank == kind]
    probes = {f"{head} {d}, {s}": (i, j) for d, i in regs for s, j in regs}
    raw = encode("x64", probes)
    opcode = next(iter(raw.values()))[-2]
    for stmt, (i, j) in probes.items():
        rex = (0x48 if kind == "reg" else 0x40) | (j >> 3) << 2 | (i >> 3)
        assert raw[stmt] == bytes([rex, opcode,
                                   0xc0 | (j & 7) << 3 | (i & 7)]), (stmt, raw[stmt], rex, opcode)
    return opcode


def fingerprint(term):
    # Only a filter. Every edge needs a separate universal equality proof.
    pairs = [(1, 2), (3, 7), (-1, 1), (0, -1), (13, 9), (17, -23)]
    return tuple(z3.simplify(z3.substitute(term, (X, z3.BitVecVal(x, 64)),
                                           (Y, z3.BitVecVal(y, 64)))).as_long()
                 for x, y in pairs)


def machine(z, targets, comparisons, flags, value):
    # State zero always denotes the first live output. Extra states let
    # the predicate path leave and re-enter the space of known expressions.
    states = [z, ZERO, X, Y]
    ops = [term for term, _ in targets.values()]
    for op in ops:
        for arg in (X, Y):
            states.append(z3.substitute(op, (X, z), (Y, arg)))
    buckets = defaultdict(list)
    for i, term in enumerate(states):
        buckets[fingerprint(term)].append(i)

    edges, tests = [], []
    for i, term in enumerate(states):
        for j, op in enumerate(ops):
            for k, arg in enumerate((X, Y)):
                step = z3.substitute(op, (X, term), (Y, arg))
                for dest in buckets[fingerprint(step)]:
                    if prove(step != states[dest]):
                        edges.append((i, j, k, dest))
                        break
        for bound, rhs in enumerate((ZERO, X, Y, z)):
            for name, cmp in sorted(comparisons.items()):
                goal = z3.substitute(cmp, (X, term), (Y, rhs))
                stamp = signature(goal)
                if stamp in (0, (1 << 64) - 1):
                    continue
                for cc, expr in flags.get(stamp, ()):
                    if prove(z3.Or(value != z, expr != goal), limit=1000000):
                        tests.append((i, bound, name, cc))
                        break
    return edges, tests


def branch_codes(lib):
    jumps = sorted({r.head + " 512" for r in lib.rules if r.meaning and len(r.pat) == 2
                    and r.pat[1][0] == "cap" and r.pat[1][2] is None
                    and "'pc'" in str(r.meaning.body)})
    return {s: raw[1] & 15 for s, raw in encode("x64", jumps).items()
                if len(raw) == 6 and raw[0] == 15 and raw[1] >> 4 == 8}


def generate():
    lib = means.Lib("lib/x64.fi")
    branches = branch_codes(lib)
    targets, comparisons = binary_domains(lib)
    targets = dict(sorted(targets.items()))
    compare = cost(lib, "cmp rax, rcx")
    copy = cost(lib, "mov rax, rcx")
    print("// Generated by tools/llvm_regions.py. Zero entries mean no match.")
    print("static constexpr int regionOp(unsigned op) {\n  switch (op) {")
    for j, op in enumerate(targets):
        print(f"  case Instruction::{op.capitalize()}: return {j};")
    print("  default: return -1;\n  }\n}")
    print("static constexpr auto regionTables = [] {\n  RegionTables t{};")
    assert len(targets) == 6 and len(comparisons) == 10
    for head, price, value, flags in producers(lib, branches):
        for first, (name, (z, p)) in enumerate(targets.items()):
            if not prove(value != z):
                continue
            edges, tests = machine(z, targets, comparisons, flags, value)
            if not tests:
                continue
            opcode = byte_opcode(lib, head)
            swap = prove(z3.substitute(value, (X, Y), (Y, X)) != z)
            # Swapping must preserve every selected predicate too.
            if swap:
                used = {cc for _, _, _, cc in tests}
                swap = all(prove(z3.substitute(e, (X, Y), (Y, X)) != e)
                           for group in flags.values() for cc, e in group if cc in used)
            budget = tuple(map(sum, zip(p, compare)))
            if price >= budget:
                continue
            allow_copy = tuple(map(sum, zip(price, copy))) < budget
            print(f"  t.forms[{first}] = {{0x{opcode:02x}, {int(swap)}, {int(allow_copy)}}}; // {name}")
            for i, j, k, dest in edges:
                print(f"  t.next[{first}][{i}][{j}][{k}] = {dest + 1};")
            for i, bound, pred, cc in tests:
                print(f"  t.cc[{first}][{i}][{bound}][CmpInst::ICMP_{pred.upper()} - CmpInst::ICMP_EQ] = {cc + 1};")
    print("  return t;\n}();")


if __name__ == "__main__":
    generate()
