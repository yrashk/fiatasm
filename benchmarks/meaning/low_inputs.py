"""Find word operations that accept two unnormalized register inputs."""

import z3
from function_costs import cost
from function_folds import encode
from llvm_mixed import BIN, X, Y, dag, defined, project
from llvm_strength import prove


def candidates(lib, kind, pair):
    rows = sorted(
        {
            m.head + " " + pair
            for m in lib.meanings()
            if [p[2] for p in m.pat if p[0] == "cap"] == [kind, kind]
        }
    )
    for stmt, data in encode("x64", rows).items():
        found = lib.find(stmt)
        if not found:
            continue
        try:
            expr = dag.term(dag.project(lib, stmt, found[0], len(data), 0), (0, 1))
            price = cost(lib, stmt)
        except (ValueError, KeyError):
            continue
        yield price, len(data), stmt, expr


def main():
    llvm = dag.means.Lib("lib/llvm.fi")
    machine = dag.means.Lib("lib/x64.fi")
    native = list(candidates(machine, "reg32", "eax, ecx"))
    wide = list(candidates(machine, "reg", "rax, rcx"))
    x, y = project(X, 32), project(Y, 32)
    for name in BIN:
        valid, expr = defined(llvm, name)
        if not z3.is_true(z3.simplify(valid)):
            continue
        want = project(dag.apply(expr, x, y), 32)
        if not prove(project(expr, 32) != want, limit=300000):
            continue
        print(name, end="")
        for forms, full in ((native, True), (wide, False)):
            matches = []
            for price, size, stmt, val in forms:
                observed = val if full else project(val, 32)
                if prove(observed != want, limit=300000):
                    matches.append((price, size, stmt))
            print(" |", min(matches, default=None), end="")
        print()


if __name__ == "__main__":
    main()
