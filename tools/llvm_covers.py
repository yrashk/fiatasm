"""Offline: match LLVM value meanings to portable DAG keys on defined inputs."""

import json
import re
import subprocess

import z3

import function_dag as dag
from llvm_spec import EXPRESSIONS


def defined(lib, name):
    ir = lib.bind(*lib.find(f"llvm.{name} v2, v0, v1"))
    decls = {"init_r0": dag.X, "init_r1": dag.Y}
    paths = []
    for guard, state, pc, trap in dag.means.Smt(lib).run(ir, 0, 1):
        assert pc == 1 and not trap
        expr = state.term(state.get("reg", 2))
        if re.fullmatch(r"undef_\d+", expr):
            continue
        cond = z3.parse_smt2_string(f"(assert {guard or 'true'})", decls=decls)[0]
        for bad in state.undef_when:
            solver = z3.SolverFor("QF_BV")
            solver.add(cond, z3.parse_smt2_string(f"(assert {bad})", decls=decls)[0])
            assert solver.check() == z3.unsat
        paths.append(
            (z3.simplify(cond), dag.term(re.sub(r"undef_\d+", dag.means.bv(0), expr), (0, 1)))
        )
    # Generated binary meanings have exactly one defined path.
    assert len(paths) == 1
    return paths[0]


def mine():
    lib = dag.means.Lib("lib/llvm.fi")
    rows = subprocess.check_output(["build/fiatm", "synth", "--dag", "--list"], text=True)
    portable = {
        key for key, n, *cost in map(str.split, rows.splitlines()) if n == "2" and "0" not in cost
    }
    # Use one three-address vocabulary for all targets. The actual machine
    # sequences behind these keys are supplied by function_dag.py.
    ops = sorted(
        (o for o in dag.library("rv64", [], values=()) if o.key in portable), key=lambda o: o.key
    )
    result = {}
    for name in sorted(EXPRESSIONS):
        cond, value = defined(lib, name)
        probes = [
            (dag.val(x), dag.val(y))
            for x, y in dag.SAMPLES
            if z3.is_true(z3.simplify(dag.apply(cond, dag.val(x), dag.val(y))))
        ]
        assert probes
        for op in ops:
            if any(dag.eval_at(op.term, x, y) != dag.eval_at(value, x, y) for x, y in probes):
                continue
            solver = z3.SolverFor("QF_BV")
            solver.set(rlimit=250000)
            solver.add(cond, op.term != value)
            if solver.check() == z3.unsat:
                result[name] = op.key
                break
    return result


if __name__ == "__main__":
    print(json.dumps(mine(), indent=2, sort_keys=True))
