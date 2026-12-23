"""Find x64 word instructions for low-word projections of LLVM binaries.

Run with PYTHONPATH=tools. Flags are dead, inputs are arbitrary register
contents, and the entire destination must equal the zero-extended result.
Check a distinct register source and the destructive alias separately.
"""

import z3

import means
from function_costs import cost
from llvm_compact import matches
from llvm_predicates import X, Y, binary_domains


def equivalent(lib, stmt, target):
    if not lib.find(stmt):
        return False
    try:
        return matches(lib, stmt, target)
    except KeyError:  # An unsupported symbolic primitive, such as crc32.
        return False


def discover(lib):
    source, _ = binary_domains(lib)
    a, b = z3.BitVecs("init_r0 init_r1", 64)
    heads = sorted({r.head for r in lib.rules if r.meaning and
                    [p[2] for p in r.pat if p[0] == "cap"] == ["reg32", "reg32"]})
    for op, (term, _) in sorted(source.items()):
        target = z3.ZeroExt(32, z3.Extract(31, 0, z3.substitute(term, (X, a), (Y, b))))
        for head in heads:
            stmt = head + " eax, ecx"
            if not equivalent(lib, stmt, target):
                continue
            alias = head + " eax, eax"
            if equivalent(lib, alias, z3.substitute(target, (b, a))):
                yield op, head, cost(lib, stmt), cost(lib, alias)


if __name__ == "__main__":
    for row in discover(means.Lib("lib/x64.fi")):
        print(*row)
