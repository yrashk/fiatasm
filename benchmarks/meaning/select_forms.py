"""Check x86-64 register select orientations for arbitrary 64-bit payloads.

PYTHONPATH=tools python3 benchmarks/meaning/select_forms.py
"""

import z3

from function_costs import cost
from function_folds import encode, run
from llvm_memory import means
from llvm_predicates import X, Y, binary_domains
from llvm_strength import prove


def candidates(lib):
    # Enumerate register alternative meanings with the emitter's instruction
    # shape. Match predicates by effect rather than by mnemonic.
    rows = sorted(
        {
            m.head + " rdx, rbx"
            for m in lib.meanings()
            if [p[2] for p in m.pat if p[0] == "cap"] == ["reg", "reg"]
            and lib.find(m.head + " rdx, rbx")
        }
    )
    for stmt, code in encode("x64", rows).items():
        if len(code) == 4 and code[:2] == b"\x48\x0f" and code[2] >> 4 == 4 and code[3] == 0xD3:
            yield code[2] & 15, stmt


def check(lib, cmp, stmt, target):
    # RAX and RCX supply the compare. RDX initially holds the false
    # arm, RBX the true arm. All four values are independent.
    decls = {
        "init_r0": X,
        "init_r1": Y,
        "init_r2": z3.BitVec("otherwise", 64),
        "init_r3": z3.BitVec("taken", 64),
    }
    wanted = z3.If(target, decls["init_r3"], decls["init_r2"])
    paths, bad = [], []
    for guard, state, pc, trap in run(lib, stmt, cmp.copy()):
        if (
            not guard
            or trap
            or pc != 4
            or state.undef_when
            or state.mem != "init_mem"
            or state.scalars != cmp.scalars
        ):
            raise ValueError(stmt)
        for (kind, idx), value in state.regs.items():
            if (kind, idx) != ("reg", 2) and state.term(value) != f"init_r{idx}":
                raise ValueError(stmt)
        result = state.term(state.get("reg", 2))
        condition, equality = z3.parse_smt2_string(
            f"(assert {guard})(assert (= {result} init_r2))", decls=decls
        )
        paths.append(condition)
        bad.append(z3.And(condition, equality.arg(0) != wanted))
    return bool(paths) and prove(z3.Or(z3.Not(z3.Or(paths)), *bad), limit=4000000)


def main():
    lib = means.Lib("lib/x64.fi")
    _, predicates = binary_domains(lib)
    writer = "cmp rax, rcx"
    [(guard, cmp, pc, trap)] = run(lib, writer)
    if guard or trap or pc != 4 or cmp.undef_when or cmp.mem != "init_mem":
        raise ValueError(writer)
    if any(
        kind != "reg" or cmp.term(value) != f"init_r{idx}"
        for (kind, idx), value in cmp.regs.items()
    ):
        raise ValueError("comparison changed a register")
    forms = {}
    for cc, stmt in candidates(lib):
        forms.setdefault(cc, stmt)
    for name, target in sorted(predicates.items()):
        choices = []
        for cc, stmt in sorted(forms.items()):
            if cc ^ 1 not in forms or not check(lib, cmp, stmt, target):
                continue
            other = forms[cc ^ 1]
            if not check(lib, cmp, other, z3.Not(target)):
                continue
            worst = tuple(map(max, zip(cost(lib, stmt), cost(lib, other))))
            latency, work = map(sum, zip(cost(lib, writer), worst))
            choices.append((latency, work, cc))
        if not choices:
            raise ValueError(name)
        latency, work, cc = min(choices)
        print(name, forms[cc].split()[0], forms[cc ^ 1].split()[0], latency, work)
    if not predicates:
        raise ValueError("no comparison meanings")


if __name__ == "__main__":
    main()
