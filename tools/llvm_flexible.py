"""Mine x64 register programs from the native and LLVM meanings offline."""

import operator

import z3

from function_costs import cost
from llvm_compact import matches
from llvm_covers import dag, defined
from llvm_strength import prove

MASK = (1 << 64) - 1
SHIFTS = ("shl", "shr", "sar")
BINARY = ("add", "sub", "imul", "and", "or", "xor")
OPS = (operator.add, operator.sub, operator.mul, operator.and_, operator.or_, operator.xor)


def shift(x, mode, n):
    if mode == 0:
        return (x << n) & MASK
    if mode == 1:
        return x >> n
    return ((x if x < 1 << 63 else x - (1 << 64)) >> n) & MASK


def native_forms(lib):
    # Check the interpreter used for filtering against each physical form.
    # Only the destination and dead arithmetic flags may change.
    a, b = z3.BitVecs("init_r0 init_r1", 64)
    costs = {}
    for mode, name in enumerate(SHIFTS):
        for n in range(1, 64):
            stmt = f"{name} rax, {n}"
            if not matches(lib, stmt, (a << n, z3.LShR(a, n), a >> n)[mode]):
                raise ValueError(stmt)
        costs[mode] = cost(lib, stmt)
    for i, name in enumerate(BINARY):
        stmt = f"{name} rax, rcx"
        if not matches(lib, stmt, OPS[i](a, b)):
            raise ValueError(stmt)
        costs[name] = cost(lib, stmt)
    return costs


def sign_forms(costs):
    # Reuse the portable DAG's unsigned magnitude division. Search for
    # destructive register forms of its two surrounding sign operations.
    x, y = dag.X, dag.Y
    sign = z3.If(x < 0, dag.val(-1), dag.val(0))
    mask = next((m, n) for m in (1, 2) for n in range(1, 64)
                if prove((z3.LShR(x, n) if m == 1 else x >> n) != sign))
    valid = z3.Or(y == 0, y == dag.val(-1))
    signed = z3.If(y == 0, x, -x)
    plans = []
    for a, first in enumerate(OPS):
        for b, second in enumerate(OPS):
            if prove(z3.And(valid, second(first(x, y), y) != signed), limit=3000000):
                rank = tuple(map(sum, zip(costs[BINARY[a]], costs[BINARY[b]])))
                plans.append((rank, a, b))
    _, a, b = min(plans)
    combine = min((costs[BINARY[i]], i) for i, op in enumerate(OPS)
                  if prove(op(x, y) != (x ^ y)))[1]
    print(f"static constexpr unsigned signMode = {mask[0]}, signShift = {mask[1]};")
    print(f"static constexpr unsigned signFirst = {a}, signLast = {b}, signJoin = {combine};")


def signed_programs(lib):
    costs = native_forms(lib)
    sign_forms(costs)
    llvm = dag.means.Lib("lib/llvm.fi")
    targets = [defined(llvm, op) for op in ("sdiv", "srem")]
    x = dag.X
    probes = (MASK, 1 << 63, MASK - 12, (1 << 63) - 1, 1234567, 1, 0, 0xaaaaaaaaaaaaaaaa, 0xaaaa5555ffff8888)

    def sample(expr):
        return tuple(z3.simplify(z3.substitute(expr, (x, dag.val(p)))).as_long()
                     for p in probes)

    def symbolic(v, mode, n):
        return (v << n, z3.LShR(v, n), v >> n)[mode]

    def rank(steps):
        lat, work = zip(*(costs[k] for k in steps))
        return sum(lat), sum(work), len(steps)

    # The target set fixes divisors, not shift counts or an arithmetic
    # identity. Match all 62 specifications in the same enumeration.
    wants = {}
    for k in range(1, 63):
        d = dag.val(1 << k)
        q, r = (dag.apply(expr, x, d) for _, expr in targets)
        if not all(prove(z3.Not(dag.apply(g, x, d))) for g, _ in targets):
            raise ValueError(k)
        wants[sample(q)] = k, q, r

    # One or two right shifts of a copy, combine with the source, then
    # shift again. Deduplication may lose candidates, never authorize one.
    prefixes = {}
    shifts = [(mode, n) for mode in (1, 2) for n in range(1, 64)]
    for m, n in shifts:
        first = tuple(shift(p, m, n) for p in probes)
        for j, h in [(m, 0), *shifts]:
            key = tuple(shift(p, j, h) for p in first)
            item = rank([m, j] if h else [m]), m, n, j, h
            if key not in prefixes or item < prefixes[key]:
                prefixes[key] = item
    possible = {(key[2], key[-1]) for key in wants}
    best = {}
    for values, (_, m, n, j, h) in prefixes.items():
        for op, combine in enumerate(OPS):
            raw = tuple(combine(a, b) & MASK for a, b in zip(values, probes))
            for mode, last in shifts:
                if (shift(raw[2], mode, last), shift(raw[-1], mode, last)) not in possible:
                    continue
                match = wants.get(tuple(shift(p, mode, last) for p in raw))
                if not match:
                    continue
                k, quotient, remainder = match
                score = rank(([m, j] if h else [m]) + [BINARY[op], mode])
                if k in best and best[k][0] <= score:
                    continue
                v = symbolic(symbolic(x, m, n), j, h)
                q = symbolic(combine(v, x), mode, last)
                if not prove(q != quotient, limit=1000000):
                    continue
                # Extend a proven quotient with a shift and binary join.
                residual = []
                qs, rs = sample(quotient), sample(remainder)
                for count in range(1, 64):
                    for join, fn in enumerate(OPS):
                        if any((fn(a, b << count) & MASK) != r for a, b, r in zip(probes, qs, rs)):
                            continue
                        if prove(fn(x, q << count) != remainder, limit=1000000):
                            residual.append((rank([0, BINARY[join]]), count, join))
                if residual:
                    _, count, join = min(residual)
                    best[k] = score, (m, n, j, h, op, mode, last, count, join)
    print("struct SignedPlan { unsigned char first, n, second, h, op, last, tail, scale, join; };")
    print("static constexpr SignedPlan signedPlans[] = {")
    print("  {},")
    for k in range(1, 63):
        print("  {" + ", ".join(map(str, best[k][1])) + "},")
    print("};")


def transfers(lib):
    """Discover two-register permutations without assuming an opcode."""
    from function_folds import encode, run

    moves, swaps = [], []
    for rule in lib.rules:
        if not rule.meaning or [p[2] for p in rule.pat if p[0] == "cap"] != ["reg", "reg"]:
            continue
        stmt = rule.head + " rbx, rcx"
        match = lib.find(stmt)
        if not match or match[0] != rule.meaning:
            continue
        try:
            paths = run(lib, stmt)
        except KeyError:  # This primitive has no symbolic interpreter.
            continue
        if len(paths) != 1:
            continue
        guard, state, pc, trap = paths[0]
        if (guard or trap or pc != 4 or state.undef_when or state.scalars
                or state.mem != "init_mem" or set(state.regs) - {("reg", 3), ("reg", 1)}):
            continue
        if state.term(state.get("reg", 3)) != "init_r1":
            continue
        rhs = state.term(state.get("reg", 1))
        if rhs in ("init_r1", "init_r3"):
            (moves if rhs == "init_r1" else swaps).append((cost(lib, stmt), rule.head))
    # RAX is the reserved result register and has a distinct short encoding.
    regs = [(r, n) for r, (kind, n) in lib.regs.items() if kind == "reg" and n != 0]
    move, _ = min(moves)
    options = []
    for (lat, work), name in swaps:
        fields = {f"{name} {d}, {s}": (a, b) for d, a in regs for s, b in regs if a != b}
        raw = encode("x64", fields)
        sample = raw[f"{name} rbx, rcx"]
        if len(sample) != 3:
            continue
        opcode = sample[1]
        if all(raw[k] == bytes([0x48 | (b >> 3) << 2 | (a >> 3), opcode,
                                0xc0 | ((b & 7) << 3) | (a & 7)])
               for k, (a, b) in fields.items()):
            options.append((lat, work, opcode))
    # Prefer a single exchange only if its total work fits the existing
    # three-copy cycle breaker and its latency fits the byte savings.
    lat, work, opcode = min(options)
    print(f"static constexpr unsigned edgeMoveWork = {move[1]};")
    enabled = work <= 3 * move[1] and lat + 3 < 3 * (move[0] + 3)
    print(f"static constexpr unsigned edgeExchange = {hex(opcode) if enabled else 0};")



if __name__ == "__main__":
    native = dag.means.Lib("lib/x64.fi")
    print("// Generated by tools/llvm_flexible.py. Arithmetic flags must be dead.")
    transfers(native)
    signed_programs(native)
