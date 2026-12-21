"""Check a scan with a distinct, precleared destination and dead flags."""

import z3

from live_outputs import cost, decls, lib, prove, run, term, x, y


def check():
    scan = "bsf rax, rcx"
    defined = []
    for guard, state, pc, trap in run(lib, scan):
        if trap or pc != 4:
            raise ValueError(scan)
        path = z3.parse_smt2_string(f"(assert {guard})", decls=decls)[0]
        if not prove(z3.Implies(path, y == 0)):
            defined.append((path, term(state.term(state.get("reg", 0)))))
    if not defined or not prove(z3.Or(*[p for p, _ in defined]) == (y != 0)):
        raise ValueError("unexpected scan domain")

    for clear in ("xor rax, rax", "sub rax, rax"):
        ((guard, state, pc, trap),) = run(lib, clear)
        if guard or trap or pc != 4:
            raise ValueError(clear)
        before = term(state.term(state.get("reg", 0)))
        source = term(state.term(state.get("reg", 1)))
        if not prove(z3.And(before == 0, source == y)):
            raise ValueError("unexpected clear semantics")
        for path, result in defined:
            same_path = z3.substitute(path, (x, before))
            after = z3.substitute(result, (x, before))
            if not prove(z3.And(path == same_path, z3.Implies(path, result == after))):
                raise ValueError("scan result depends on previous destination")
        print(clear, cost(lib, clear), scan, cost(lib, scan), "nonzero input")


if __name__ == "__main__":
    check()
