"""Check a redundant two-input phi against relations from the LLVM library."""

from itertools import product
import z3
from llvm_covers import dag, defined, EXPRESSIONS

lib = dag.means.Lib("lib/llvm.fi")
inputs = {f"init_r{i}": z3.BitVec(f"r{i}", 64) for i in range(5)}
incoming = z3.BitVec("edge", 64)
inputs["init_incoming"] = incoming
x, y, base, stride, off = [inputs[f"init_r{i}"] for i in range(5)]


def check(expr):
    solver = z3.SolverFor("QF_BV")
    solver.set(rlimit=300000)
    solver.add(z3.Not(expr))
    if solver.check() != z3.unsat:
        raise ValueError(expr)


def paths(stmt, params=None):
    meaning, caps = lib.find(stmt)
    body = lib.bind(meaning, caps)
    if params:
        # Vary resolved layout parameters independently of the ABI.
        bound = set()

        def bind(t):
            if t[0] == "k" and t[1] in params:
                bound.add(t[1])
                return ("reg", "reg", params[t[1]], 0, 64, "zext")
            return tuple(bind(v) if isinstance(v, tuple) else v for v in t)

        if len(body) != 1 or body[0][0] != "wreg":
            raise ValueError(stmt)
        body = [body[0][:-1] + (bind(body[0][-1]),)]
        if bound != set(params):
            raise ValueError("unbound layout parameters")
    for guard, s, pc, trap in dag.means.Smt(lib).run(body, 0, 1):
        if (
            any(k != ("reg", 2) and v != f"init_r{k[1]}" for k, v in s.regs.items())
            or s.undef_when
            or s.mem != "init_mem"
            or s.scalars not in ({}, {"incoming": "init_incoming"})
            or (not trap and pc != 1)
        ):
            raise ValueError(stmt)
        cond = z3.parse_smt2_string(f"(assert {guard or 'true'})", decls=inputs)[0]
        expr = s.term(s.get("reg", 2))
        value = z3.parse_smt2_string(f"(assert (= init_r2 {expr}))", decls=inputs)[0].arg(1)
        yield z3.simplify(cond), value, trap


def pure(stmt, params=None):
    (row,) = paths(stmt, params)
    if not z3.is_true(row[0]) or row[2]:
        raise ValueError(stmt)
    return row[1]


def main():
    phi = "llvm.phi v2, 17, v0, 19, v1"
    edges = list(paths(phi))
    check(z3.Or(*(c for c, _, _ in edges)))
    for a, b in product(range(len(edges)), repeat=2):
        if a < b:
            check(z3.Not(z3.And(edges[a][0], edges[b][0])))
    traps = z3.Or(*(c for c, _, trap in edges if trap))
    check(traps == z3.And(incoming != 17, incoming != 19))
    for guard, value, trap in edges:
        if not trap:
            check(z3.Implies(guard, value == z3.If(incoming == 17, x, y)))
    # Derive the total, single-result binary operations and both operand orders.
    templates = {}
    for op in sorted(EXPRESSIONS):
        domain, expr = defined(lib, op)
        if not z3.is_true(z3.simplify(domain)):
            continue
        for side in (0, 1):
            templates[op + str(side)] = z3.substitute(
                expr, (dag.X, x if side else base), (dag.Y, base if side else x)
            )
    stmt = "llvm.getelementptr v2, v0, v1, 617, 881"
    gep = pure(stmt, {617: 3, 881: 4})
    templates["address"] = z3.substitute(gep, (x, base), (y, x))
    casts = {"id": x}
    for tag in ["trunc", "zext", "sext"]:
        casts[tag] = pure(f"llvm.{tag} v2, v0")
    total = 0
    for (op, expr), (cast, arg) in product(templates.items(), casts.items()):
        # The symbolic component and the invariant base persist on both edges.
        f = z3.substitute(expr, (x, arg))
        for guard, value, trap in edges:
            if trap:
                continue
            old = z3.substitute(value, (x, f), (y, z3.substitute(f, (x, y))))
            new = z3.substitute(f, (x, value))
            check(z3.Implies(guard, old == new))
        total += 1
    print(len(templates), "outer forms", len(casts), "projections", total, "relations")
    print("Both incoming edges and missing predecessor checked")


if __name__ == "__main__":
    main()
