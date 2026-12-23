"""Find updates to projected operations after changing one input by an offset."""
import z3
import means
from llvm_predicates import X, Y, binary_domains
from llvm_strength import prove


def discover():
    ops, _ = binary_domains(means.Lib("lib/x64.fi"))
    a, b, d = z3.BitVecs("a b d", 64)

    def apply(name, x, y):
        return z3.substitute(ops[name][0], (X, x), (Y, y))

    def project(term):
        return z3.Extract(31, 0, term)

    def narrow(term):
        return z3.ZeroExt(32, project(term))

    # Check the defining expression and displacement separately. Inputs
    # represent the integer addresses after pointer-to-integer conversion.
    for op in sorted(ops):
        original = apply(op, a, b)
        adjusted = apply(op, a + d, b)
        for reverse in (False, True):
            start, target = (adjusted, original) if reverse else (original, adjusted)
            projected = apply(op, narrow(a + d if reverse else a), narrow(b))
            for step in sorted(ops):
                wide = apply(step, start, d)
                low = apply(step, narrow(projected), narrow(d))
                bad = z3.Or(project(wide) != project(target),
                            project(projected) != project(start),
                            project(low) != project(target))
                if prove(bad, "QF_BV", 1_000_000):
                    yield op, "reverse" if reverse else "forward", step, ops[step][1]


if __name__ == "__main__":
    for row in discover():
        print(*row)
