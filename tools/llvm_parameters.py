"""Infer costed parameter transport and factoring rules from Fiat meanings."""

from collections import defaultdict

import z3

from llvm_predicates import X, Y, binary_domains, dag, prove


def discover(targets):
    ops = [targets[name] for name in sorted(targets)]
    k, l = z3.BitVecs("k l", 64)
    values = (X, Y, k, l)
    probes = [(1, 2, 4, 8), (5, 7, 11, 13), (-1, 3, -2, 17),
              (0, -1, 0, 1), (0x123456789abcdef, 0x55555555, -7, 0x8000000000000000)]
    points = [tuple(zip(values, [z3.BitVecVal(a, 64) for a in row])) for row in probes]

    def stamp(term):
        return tuple(z3.simplify(z3.substitute(term, *p)).as_long() for p in points)

    # Operation zero is the identity projection. All others come from
    # matched register effects. The last field computes a literal offline
    # with respect to the emitted program, so has no target cost.
    ids = range(1, len(ops) + 1)

    def apply(i, a, b):
        return z3.substitute(ops[i - 1][0], (X, a), (Y, b)) if i else a

    def price(*indices):
        return tuple(sum(ops[i - 1][1][j] for i in indices if i) for j in (0, 1))

    def candidates(bases, params):
        table = defaultdict(list)
        for base, term in bases:
            for combine, parameter in params:
                for outer in ids:
                    result = apply(outer, term, parameter)
                    table[stamp(result)].append((price(base, outer), (base, outer, combine), result))
                # When two occurrences of a shared value cancel, drop it.
            table[stamp(term)].append((price(base), (base, 0, 0), term))
        return table

    def lookup(table, expr, budget, strict):
        for score, recipe, result in sorted(table[stamp(expr)], key=lambda row: row[:2]):
            if score > budget or (strict and score == budget):
                continue
            if prove(result != expr, limit=300000):
                return recipe

    base = [(i, apply(i, X, Y)) for i in ids]
    params = [(i, apply(i, k, l)) for i in ids]
    pair = candidates(base, params)
    single = candidates(base, [(0, k)])
    chain = candidates([(0, X)], params)
    for f in ids:
        left = apply(f, X, k)
        for op in ids:
            row = lookup(chain, apply(op, left, l), price(f, op), True)
            if row:
                yield "chain", (op, f), row
            for side, expr in enumerate((apply(op, left, Y), apply(op, X, apply(f, Y, k)))):
                row = lookup(single, expr, price(f, op), False)
                if row:
                    yield "carry", (op, f, side), row
            for g in ids:
                expr = apply(op, left, apply(g, Y, l))
                budget = price(f, op, g)
                row = lookup(pair, expr, budget, True)
                if row:
                    yield "pair", (op, f, g), row
                row = lookup(single, z3.substitute(expr, (l, k)), budget, True)
                if row:
                    yield "shared", (op, f, g), row


def primitives(targets):
    """Match unsigned C++ primitive spellings by their effects."""
    import operator
    available = {"+": operator.add, "-": operator.sub, "*": operator.mul,
                 "&": operator.and_, "|": operator.or_, "^": operator.xor}
    for name in sorted(targets):
        term, _ = targets[name]
        for symbol, fn in available.items():
            if prove(term != fn(X, Y)):
                yield symbol, fn
                break
        else:
            raise ValueError(f"unmodeled literal operation {name}")


def conditional(targets, unconditional):
    """Infer a sufficient one-operation guard for otherwise unmatched chains."""
    ops = [targets[name] for name in sorted(targets)]
    ids = range(1, len(ops) + 1)
    mask = (1 << 64) - 1
    k, l = z3.BitVecs("k l", 64)
    functions = {i: fn for i, (_, fn) in enumerate(primitives(targets), 1)}

    def concrete(i, x, y):
        return functions[i](x, y) & mask

    def symbolic(i, x, y):
        return z3.substitute(ops[i - 1][0], (X, x), (Y, y))

    grid = (1, 2, 3, 5, 6, 7, 8, 12, 15, 16, 31, 127, 128, 255,
            1 << 63, mask - 1, mask - 2, mask - 3, mask - 7, mask - 15)
    guards = {}
    for test in ids:
        for match in range(4):
            samples = tuple((a, b) for a in grid for b in grid if a != b and
                            concrete(test, a, b) == (0, a, b, mask)[match])
            if len(samples) >= 6:
                guards.setdefault(samples, (test, match))
    probes = (0, 1, mask, 0x123456789abcdef, 0xaaaaaaaaaaaaaaaa)
    for f in ids:
        for op in ids:
            if (op, f) in unconditional:
                continue
            expr = symbolic(op, symbolic(f, X, k), l)
            budget = tuple(map(sum, zip(ops[op - 1][1], ops[f - 1][1])))
            for samples in sorted(guards, key=len, reverse=True):
                test, match = guards[samples]
                guard = symbolic(test, k, l) == (0, k, l, mask)[match]
                # The candidate can keep either literal or return it directly.
                found = False
                for outer in range(len(ops) + 1):
                    if outer and ops[outer - 1][1] >= budget:
                        continue
                    for side, arg in enumerate((k, l)):
                        if not all(concrete(op, concrete(f, x, a), b) ==
                                   (concrete(outer, x, (a, b)[side]) if outer else (a, b)[side])
                                   for a, b in samples for x in probes):
                            continue
                        result = symbolic(outer, X, arg) if outer else arg
                        if prove(z3.And(guard, result != expr), limit=300000):
                            yield (op, f), (test, match, outer, side)
                            found = True
                            break
                    if found:
                        break
                if found:
                    break


def generate():
    targets, _ = binary_domains(dag.means.Lib("lib/x64.fi"))
    n = len(targets) + 1
    print("// Generated by tools/llvm_parameters.py. IDs index grammarOps plus one.")
    for i, name in enumerate(sorted(targets)):
        print(f"static_assert(grammarOps[{i}].opcode == Instruction::{name.capitalize()});")
    print("static uint64_t parameterBits(unsigned op, uint64_t a, uint64_t b) {")
    print("  switch (op) {")
    for i, (symbol, _) in enumerate(primitives(targets), 1):
        print(f"  case {i}: return a {symbol} b;")
    print('  default: llvm_unreachable("unknown literal operation");\n  }\n}')
    print("struct ParameterRule { unsigned char base, outer, combine; };")
    print("struct ParameterGuard { unsigned char test, match, outer, side; };")
    print("struct ParameterRules {")
    print(f"  ParameterGuard guard[{n}][{n}];")
    print(f"  ParameterRule chain[{n}][{n}], carry[{n}][{n}][2],")
    print(f"                pair[{n}][{n}][{n}], shared[{n}][{n}][{n}];")
    print("};\nstatic constexpr auto parameters = [] {\n  ParameterRules t{};")
    rules = list(discover(targets))
    for family, key, recipe in rules:
        assert any(recipe)
        index = "".join(f"[{i}]" for i in key)
        print(f"  t.{family}{index} = {{{', '.join(map(str, recipe))}}};")
    chains = {key for family, key, _ in rules if family == "chain"}
    for (op, f), rule in conditional(targets, chains):
        print(f"  t.guard[{op}][{f}] = {{{', '.join(map(str, rule))}}};")
    print("  return t;\n}();")


if __name__ == "__main__":
    generate()
