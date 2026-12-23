"""Offline scalar region discovery for the checked leaf emitter."""

import operator
import re
import sys
from pathlib import Path

import z3

from llvm_strength import prove


def regions(names, selected, targets, direct, x, y):
    # Use total binary operations as both source nodes and the grammar
    # for combining two parameters. Emit unsigned arithmetic only.
    ops = [n for n in names if n != "copy" and n in targets and prove(z3.Not(targets[n][0]))]
    operators = {operator.add: "+", operator.sub: "-", operator.mul: "*",
                 operator.and_: "&", operator.or_: "|", operator.xor: "^"}

    def apply(n, a, b):
        return z3.substitute(targets[n][1], (x, a), (y, b))

    # A read-once tree keeps each leaf essential if each ancestor can
    # transmit both bits by holding its other subtree at a fixed bit.
    bits = [z3.BitVecVal(i, 64) for i in range(2)]
    def transmits(n, side):
        for fixed in bits:
            pair = [apply(n, fixed, bit) if side else apply(n, bit, fixed) for bit in bits]
            if {z3.simplify(t).as_long() for t in pair} == {0, 1}:
                return True
        return False
    essential = [n for n in ops if all(transmits(n, side) for side in (0, 1))]
    print("four-input trees needing at least three binary ops:", 5*len(essential)**3,
          "of", 5*len(ops)**3, file=sys.stderr)

    k, j = z3.BitVecs("leaf_k leaf_j", 64)
    outputs = sorted(direct)
    transforms = [(k, "a"), (j, "b")]
    for name in ops:
        expr = targets[name][1]
        # Normalization can hide the root operator. Certify the
        # unsigned host expression against the source meaning instead.
        symbol = next((s for fn, s in operators.items() if prove(fn(x, y) != expr)), None)
        if not symbol:
            continue
        for l, r, a, b in [(k,j,"a","b"), (j,k,"b","a"), (bits[0],k,"0ULL","a")]:
            transforms.append((apply(name,l,r), a+symbol+b))
    # Three probes reject candidates cheaply. Equality still requires UNSAT.
    probes = [tuple((v, z3.BitVecVal(t, 64)) for v,t in zip((x,k,j), row))
              for row in [(17,3,19), (-7,31,45), (103,-9,6)]]
    def signature(expr):
        return tuple(z3.simplify(z3.substitute(expr, *e)).as_long() for e in probes)
    pool = {}
    for out in outputs:
        for val, cpp in transforms:
            rhs = apply(out, x, val)
            pool.setdefault(signature(rhs), []).append((direct[out][0], out, cpp, rhs))
    rules = {}
    for first in ops:
        for last in [None]+ops:
            lhs = apply(first, x, k)
            cost = selected[first][0][0]
            if last:
                lhs = apply(last, lhs, j)
                cost = tuple(a+b for a,b in zip(cost, selected[last][0][0]))
            for rank, out, cpp, rhs in sorted(pool.get(signature(lhs), []), key=lambda t:t[0]):
                if not last and ("b" in cpp or first in direct):
                    continue
                if rank[0] > cost or (last and rank[0] == cost):
                    continue
                if prove(lhs != rhs):
                    rules[first,last] = (outputs.index(out), cpp)
                    break
    print("immediate productions:", rules, file=sys.stderr)
    print("constexpr int8_t directIndex[] = {" + ",".join(str(outputs.index(n) if n in outputs else -1)
                                                         for n in names) + "};")
    print("struct Fold { unsigned target; uint64_t (*combine)(uint64_t,uint64_t); };")
    print("constexpr Fold folds[] = {{0,nullptr},")
    for idx, cpp in rules.values():
        print(f"  {{{idx}, [](uint64_t a,uint64_t b) -> uint64_t {{ return {cpp}; }}}},")
    print("};")
    ids = {key:i+1 for i,key in enumerate(rules)}
    print("constexpr uint16_t foldIndex[][graphOps+1] = {")
    for n in ops:
        print("  {" + ",".join(str(ids.get((n,m),0)) for m in [None]+ops) + "},")
    print("};")


def displacement(rule):
    """Accept a signed displacement used only by fixed emit or pack slices."""
    path = Path(rule.file)
    lines = [" ".join(s.split()) for s in path.read_text().splitlines()]
    helper_lines = list(lines)
    if path.parent.name == "gen" and path.stem.endswith("-ext"):
        parent = path.parent.parent / f"{path.stem.removesuffix('-ext')}.fi"
        if parent.exists():
            helper_lines.extend(" ".join(s.split()) for s in parent.read_text().splitlines())
    start = int(rule.where.rsplit(":",1)[1])
    k, = [p[1] for p in rule.pat if p[0] == "cap" and p[2] is None]
    check, call, end = lines[start:start+3]
    name, arg = check.split()
    if arg != k or end != "end" or not any(s.startswith("rule "+name+" ") and
            len(s.split()) == 3 and ":" not in s and helper_lines[i+1] == "end" for i,s in enumerate(helper_lines)):
        raise ValueError(check)
    helper, args = call.split(" ",1)
    args = args.split(", ")
    i, = [i for i,s in enumerate(helper_lines) if s.startswith("rule "+helper+" ")]
    param = helper_lines[i].split(" ",2)[2].split(", ")[args.index(k)]
    if sum(len(re.findall(r'\b'+k+r'\b', a)) for a in args) != 1:
        raise ValueError(call)
    body = helper_lines[i+1:helper_lines.index("end",i+1)]
    guards = body[0].removeprefix("assert ").split(" & ")
    width, = [int(m[1]) for g in guards if (m := re.fullmatch(r"fits\((\d+), "+param+r"\)",g))]
    if not body[0].startswith("assert ") or body[0].count(param) != 1 or not 2 <= width <= 32:
        raise ValueError(call)
    for line in body[1:]:
        if not line.startswith(("emit ", "pack.start ", "pack.set ", "pack.emit")):
            raise ValueError(line)
        if re.search(r'\b'+param+r'\b', line.split(", ")[-1]):
            if not re.fullmatch(r"emit \d+, "+param+r"|pack.set [\w.]+, ("+param+
                                r"|\("+param+r" >> \d+\)) & 0x[0-9A-Fa-f]+", line):
                raise ValueError(line)
    return width
