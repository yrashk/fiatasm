"""Find x64 memory destinations for low-byte projections of total LLVM operations.

Run with PYTHONPATH=tools from the repository root. Check a representative
base plus displacement, arbitrary memory and register contents and every
signed and unsigned byte literal. The caller must have dead flags, ordinary writable
memory, no intervening accesses and no requirement for atomicity.
"""

import z3

from function_costs import cost
from function_folds import run
from llvm_memory import BASE, MEM, load, means
from llvm_predicates import X, Y, binary_domains
from llvm_strength import prove

FLAGS = {"cf", "pf", "af", "zf", "sf", "of"}


def reads(node):
    if isinstance(node, (list, tuple)):
        if node[:2] == ("call", "load"):
            yield node[2]
        for child in node:
            yield from reads(child)


def effect(lib, stmt):
    body = lib.bind(*lib.find(stmt))
    if not body or body[-1][:2] != ("store", ("k", 1)):
        return
    if any(op[0] not in ("wtmp", "wst") for op in body[:-1]):
        return
    accesses = list(reads(body))
    if accesses and accesses != [[("k", 1), body[-1][2]]]:
        return
    ((guard, state, pc, trap),) = run(lib, stmt)
    if guard is not None or trap is not None or pc != 4 or state.undef_when or not state.scalars.keys() <= FLAGS:
        return
    decls = {"init_mem": MEM, "init_r3": BASE, "init_r0": Y}
    expr = f"(assert (= {state.mem} init_mem))"
    after = z3.parse_smt2_string(expr, decls=decls)[0].arg(0)
    if not prove(after.arg(1) != BASE + 8, "QF_ABV"):
        return
    return after, bool(accesses)


def discover(lib):
    ops, _ = binary_domains(lib)
    # The byte on entry is the low part of an otherwise arbitrary word.
    old = z3.Concat(z3.BitVec("high", 56), load(1))
    for rule in lib.rules:
        p = rule.pat
        if not rule.meaning or len(p) != 8 or p[1] != ("lit", ("o", "[")):
            continue
        captures = [arg[2] for arg in p if arg[0] == "cap"]
        if captures not in (["reg", None, None], ["reg", None, "reg8"]):
            continue
        literals = captures[-1] is None
        matches = set(ops) | {"copy"}
        for value in range(-128, 256) if literals else ["al"]:
            stmt = f"{rule.head} [rbx + 8], {value}"
            result = effect(lib, stmt)
            if result is None:
                matches.clear()
                break
            actual, update = result
            source = z3.BitVecVal(value, 64) if literals else Y
            for name in sorted(matches):
                if update != (name != "copy"):
                    matches.remove(name)
                    continue
                term = (source if not update else
                        z3.substitute(ops[name][0], (X, old), (Y, source)))
                target = z3.Store(MEM, BASE + 8, z3.Extract(7, 0, term))
                if not prove(target != actual, "QF_ABV"):
                    matches.remove(name)
            if not matches:
                break
        for name in sorted(matches):
            yield name, "imm8" if literals else "reg8", rule.head, cost(lib, stmt)


def check_add_flags(lib, head, source):
    """Independent ISA check. The projection search above allows clobbered flags."""
    def bit(word, i):
        return z3.Extract(i, i, word) == 1

    for value in range(-128, 256) if source == "imm8" else ["al"]:
        stmt = f"{head} [rbx + 8], {value}"
        ((_, state, _, _),) = run(lib, stmt)
        a = load(1)
        b = z3.BitVecVal(value, 8) if source == "imm8" else z3.Extract(7, 0, Y)
        out = a + b
        odd = bit(out, 0)
        for i in range(1, 8):
            odd = z3.Xor(odd, bit(out, i))
        flags = {
            "cf": bit(z3.ZeroExt(1, a) + z3.ZeroExt(1, b), 8),
            "of": z3.And(bit(a, 7) == bit(b, 7), bit(a, 7) != bit(out, 7)),
            "af": z3.UGT((a & 15) + (b & 15), 15),
            "sf": bit(out, 7),
            "zf": out == 0,
            "pf": z3.Not(odd),
        }
        if state.scalars.keys() != flags.keys():
            raise ValueError(stmt)
        decls = {"init_mem": MEM, "init_r3": BASE, "init_r0": Y}
        bad = []
        for key, term in state.scalars.items():
            expr = f"(assert (= {state.term(term)} #x0000000000000001))"
            observed = z3.parse_smt2_string(expr, decls=decls)[0]
            bad.append(observed != flags[key])
        if not prove(z3.Or(*bad), "QF_ABV", 2_000_000):
            raise ValueError(("unverified byte add flags", stmt))


if __name__ == "__main__":
    lib = means.Lib("lib/x64.fi")
    for op, source, head, price in sorted(discover(lib)):
        if op == "add":
            check_add_flags(lib, head, source)
        print(op, source, head, price)
