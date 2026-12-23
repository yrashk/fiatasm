"""Check width and zero flag projections separately from machine scheduling."""

import z3
from function_costs import cost
from function_folds import run
from llvm_regions import means

lib = means.Lib("lib/x64.fi")
x, y = z3.BitVecs("x y", 64)
decls = {"init_r0": x, "init_r1": y}


def term(text):
    expr = f"(assert (= init_r0 {text}))"
    return z3.parse_smt2_string(expr, decls=decls)[0].arg(1)


def prove(prop):
    solver = z3.SolverFor("QF_BV")
    solver.set(rlimit=500000)
    solver.add(z3.Not(prop))
    return solver.check() == z3.unsat


def scans():
    stmt = "bsf rax, rcx"
    valid = []
    fits = {bits: [] for bits in (1, 8, 16, 32)}
    for guard, state, pc, trap in run(lib, stmt):
        if trap or pc != 4:
            raise ValueError(stmt)
        cond = z3.parse_smt2_string(f"(assert {guard})", decls=decls)[0]
        if prove(z3.Implies(cond, y == 0)):
            continue
        valid.append(cond)
        result = term(state.term(state.get("reg", 0)))
        for bits, checks in fits.items():
            checks.append(z3.Implies(cond, result == (result & ((1 << bits) - 1))))
    if not valid or not prove(z3.Or(*valid) == (y != 0)):
        raise ValueError("unexpected defined scan domain")
    for bits, checks in fits.items():
        if prove(z3.And(*checks)):
            print(stmt, "nonzero input, fits", bits, "cost", cost(lib, stmt))


def outputs():
    for args in ("eax, ecx", "rax, rcx"):
        for op in ("and", "or", "xor"):
            stmt = f"{op} {args}"
            ((guard, state, pc, trap),) = run(lib, stmt)
            if guard or trap or pc != 4:
                raise ValueError(stmt)
            result = term(state.term(state.get("reg", 0)))
            zf = term(state.term(state.scalars["zf"]))
            if not prove(zf == z3.If(result == 0, z3.BitVecVal(1, 64), z3.BitVecVal(0, 64))):
                raise ValueError(stmt)
            print(stmt, "zero flag", cost(lib, stmt))
    for stmt in ("mov eax, [rcx + 8]", "mov rax, [rcx + rax * 4 + 8]", "lea rax, [rcx + 8]"):
        ((guard, state, pc, trap),) = run(lib, stmt)
        if guard or trap or pc != 4 or state.scalars:
            raise ValueError(stmt)
        print(stmt, "flag preserving", cost(lib, stmt))


if __name__ == "__main__":
    scans()
    outputs()
