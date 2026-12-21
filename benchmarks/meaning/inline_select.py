"""Check the effects and register fields of a supported x86 inline template."""

from itertools import product
import z3
import function_dag as dag
from function_costs import cost
from function_folds import encode, run


def check():
    lib = dag.means.Lib("lib/x64.fi")
    names = {(c, i): s for s, (c, i) in lib.regs.items()}
    allowed = [i for i in range(16) if i != 4]
    forms = {}
    for i, j in product(allowed, repeat=2):
        cmp = f"cmp {names['reg32',j]}, {names['reg32',i]}"
        cmov = f"cmova {names['reg',i]}, {names['reg',j]}"
        prefix = 64 | (i >> 3) << 2 | (j >> 3)
        mod = 192 | (i & 7) << 3 | (j & 7)
        forms[cmp] = bytes(([prefix] if prefix != 64 else []) + [57, mod])
        forms[cmov] = bytes([prefix | 8, 15, 71, mod])
    probes = encode("x64", forms)
    matches = 0
    for stmt, data in forms.items():
        # Fiat emits a redundant bare REX for low 32-bit operands.
        if stmt.startswith("cmp ") and probes.get(stmt) == b"\x40" + data:
            matches += 1
            continue
        if probes.get(stmt) != data:
            raise ValueError(stmt, data, probes.get(stmt))
        matches += 1
    print(matches, "register encodings")
    # d is the tied output, s the conditional replacement. Keep the old
    # d distinct from the three independent reads. Other inputs may alias.
    partitions = set()
    count = 0
    for regs in product(allowed, repeat=4):
        if regs[3] in regs[:3]:
            continue
        order = list(dict.fromkeys(regs))
        partitions.add(tuple(order.index(i) for i in regs))
        count += 1
    decls = {f"init_r{k}": z3.BitVec(f"r{k}", 64) for k in range(4)}
    for a, b, s, d in sorted(partitions):
        cmp = f"cmp {names['reg32',b]}, {names['reg32',a]}"
        mov = f"cmova {names['reg',d]}, {names['reg',s]}"
        (path,) = run(lib, cmp, size=len(forms[cmp]))
        cond, state, pc, trap = path
        if (
            cond
            or trap
            or pc != len(forms[cmp])
            or state.undef_when
            or state.mem != "init_mem"
            or set(state.scalars) - dag.FLAGS
            or any(v != f"init_r{k[1]}" for k, v in state.regs.items())
        ):
            raise ValueError(cmp)
        expr = dag.project(lib, mov, lib.find(mov)[0], len(forms[mov]), d, state)
        x, y, yes, no = [decls[f"init_r{k}"] for k in (a, b, s, d)]
        want = z3.If(z3.ULT(z3.Extract(31, 0, x), z3.Extract(31, 0, y)), yes, no)
        got = z3.parse_smt2_string(f"(assert (= init_r0 {expr}))", decls=decls)[0].arg(1)
        if not dag.prove(got, want):
            raise ValueError(cmp, mov)
    print(len(partitions), "alias classes covering", count, "assignments")
    print("cost", cost(lib, cmp), cost(lib, mov))


if __name__ == "__main__":
    check()
