"""Search for x64 implementations of projected LLVM operations with arbitrary high input bits."""
import z3
from function_costs import cost
from llvm_compact import matches
from llvm_predicates import X, Y, dag, binary_domains
from llvm_strength import prove


def candidates(lib):
    ops, _ = binary_domains(lib)
    heads = {r.head for r in lib.rules if r.meaning and
             [p[2] for p in r.pat if p[0] == "cap"] == ["reg32", "reg32"]}
    x, y = z3.BitVecs("init_r0 init_r1", 64)
    for name, (term, baseline) in sorted(ops.items()):
        target = z3.substitute(term, (X, x), (Y, y)) & 0xffffffff
        masked = z3.substitute(target, (x, x & 0xffffffff), (y, y & 0xffffffff))
        if not prove(masked != target):
            continue
        for head in sorted(heads):
            stmt = head + " eax, ecx"
            if not lib.find(stmt):
                continue
            try:
                if matches(lib, stmt, target) and cost(lib, stmt) <= baseline:
                    yield name, head, cost(lib, stmt)
            except (KeyError, z3.Z3Exception):
                continue


if __name__ == "__main__":
    for entry in candidates(dag.means.Lib("lib/x64.fi")):
        print(*entry)
