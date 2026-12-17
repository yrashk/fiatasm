"""Generate a destructive two-register selector for a supplied leaf ABI."""

import argparse
import itertools

import z3

from function_costs import cost
from function_folds import encode, run
from llvm_covers import dag, defined
from llvm_strength import prove


def effect(lib, stmt, dst, src, size):
    paths = run(lib, stmt, size=size)
    if len(paths) != 1:
        raise ValueError(stmt)
    guard, st, pc, trap = paths[0]
    if (guard or trap or pc != size or st.mem != "init_mem" or st.undef_when
            or st.scalars or any(k != ("reg", dst) and (k != ("reg", src) or v != f"init_r{src}")
                                 for k, v in st.regs.items())):
        raise ValueError(stmt)
    return dag.term(st.term(st.get("reg", dst)), (dst, src) if dst != src else (dst,))


# Every literal and branch distance is encoded offline. The online emitter
# never extrapolates operand bits or assumes where an ISA puts its PC.
LOW, HIGH, REACH = -16, 31, 16


def reg(n):
    return ("reg", n, 0, 64, "zext")


def memory(dst, src, load):
    addr = ("bin", "+", ("reg", *reg(src if load else dst)), ("k", 0))
    if load:
        return [("wreg", *reg(dst), ("call", "load", [("k", 8), addr]))]
    return [("store", ("k", 8), addr, ("reg", *reg(src)))]


def generate(arch, regs, ret, arg, zero):
    lib = dag.means.Lib(f"lib/{arch}.fi")
    source = dag.means.Lib("lib/llvm.fi")
    targets = {"copy": (z3.BoolVal(True), dag.Y)}
    predicates = {}
    for rule in source.rules:
        if (rule.meaning and rule.head.startswith("llvm.") and
                [p[2] for p in rule.pat if p[0] == "cap"] == ["reg"] * 3):
            name = rule.head[5:]
            if name.isalpha():
                targets[name] = defined(source, name)
            elif name.startswith("icmp."):
                valid, val = defined(source, name)
                if prove(z3.Not(valid)):
                    predicates[name[5:]] = val != 0
    numbers = [lib.regs[r][1] for r in regs]
    assert len(set(numbers)) == len(regs) and 3 <= len(regs) <= 16
    pairs = list(itertools.product(regs, repeat=2))
    end = encode(arch, [ret])[ret]
    size = len(end)
    selected = {}

    def offer(name, rank, pattern, swap=False):
        if name not in selected or rank < selected[name][0]:
            selected[name] = rank, pattern, swap

    def bound(stmt):
        return lib.bind(*lib.find(stmt))

    def candidates():
        for rule in lib.rules:
            if not rule.meaning:
                continue
            shape = [p[2] for p in rule.pat if p[0] == "cap"]
            if shape == ["reg", "reg"]:
                args = ["{d}, {s}"]
            elif shape == ["reg"] * 3:
                args = ["{d}, {d}, {s}"]
            elif shape == ["reg", None]:
                args = ["{d}, {k}"]
            elif shape == ["reg", None, "reg"]:
                args = ["[{d} + 0], {s}"]
            elif shape == ["reg", "reg", None]:
                args = ["{d}, {s}, 0", "{d}, {s}, {k}", "{d}, [{s} + 0]"]
                if zero:
                    args.append("{d}, " + zero + ", {k}")
            else:
                continue
            for operands in args:
                pattern = rule.head + " " + operands
                stmt = pattern.format(d=regs[0], s=regs[1], k=size*2)
                match = lib.find(stmt)
                if not match or match[0] != rule.meaning:
                    continue
                try:
                    rank = cost(lib, stmt), pattern
                except ValueError:
                    continue
                yield pattern, stmt, rank, lib.bind(*match)

    pool = list(candidates())
    for pattern, stmt, rank, body in pool:
        if len(body) != 1:
            continue
        op = body[0]
        if "[" in pattern:
            for key in ("load", "store"):
                if body == memory(*numbers[:2], key == "load"):
                    offer(key, rank, pattern)
        elif "{k}" in pattern:
            if "{s}" not in pattern:
                if body == [("wreg", *reg(numbers[0]), ("k", size*2))]:
                    offer("literal", rank, pattern)
            elif (op[0] == "if" and op[2:] == ([("wpc", ("k", size*2))], [])):
                paths = run(lib, stmt, size=size)
                if len(paths) != 2 or [p[2] for p in paths] != [size*2, size]:
                    continue
                decls = dict(zip((f"init_r{i}" for i in numbers), (dag.X, dag.Y)))
                cond = z3.parse_smt2_string(f"(assert {paths[0][0]})", decls=decls)[0]
                for pred, want in predicates.items():
                    for flip in (False, True):
                        term = z3.substitute(cond, (dag.X, dag.Y), (dag.Y, dag.X)) if flip else cond
                        if prove(term != want):
                            offer("icmp." + pred, (rank, flip), pattern, flip)
        elif op[:6] == ("wreg", *reg(numbers[0])):
            try:
                term = effect(lib, stmt, *numbers[:2], size)
            except (ValueError, KeyError):
                continue
            for name, (valid, want) in targets.items():
                if prove(z3.And(valid, term != want)):
                    swap = z3.substitute(want, (dag.X, dag.Y), (dag.Y, dag.X))
                    offer(name, rank, pattern, prove(z3.And(valid, swap != want)))

    def emit(lines):
        raw = encode(arch, lines)
        for line in lines:
            if line not in raw or len(raw[line]) != size:
                raise ValueError(line)
            print("    {" + ",".join(map(str, raw[line])) + "},")

    print("// Generated by tools/llvm_leaf.py from", arch)
    print(f"constexpr unsigned homes = {len(regs)}, argBase = {arg};")
    print(f"using Word = std::array<uint8_t, {size}>;")
    print("constexpr Word finish = {" + ",".join(map(str, end)) + "};")
    print(f"constexpr int low = {LOW}, high = {HIGH}, reach = {REACH};")
    print("constexpr Word literals[] = {")
    lines = []
    for k in range(LOW, HIGH+1):
        for d in regs:
            line = selected["literal"][1].format(d=d, k=k)
            if bound(line) != [("wreg", *reg(lib.regs[d][1]), ("k", k % (1 << 64)))]:
                raise ValueError(line)
            lines.append(line)
    emit(lines)
    print("};")
    print("constexpr struct Form { const char *name; bool swap; Word code[homes*homes]; } forms[] = {")
    assert {"copy", "load", "store"} <= selected.keys(), selected.keys()
    for name, (_, pattern, swap) in sorted(selected.items()):
        if name == "literal" or name.startswith("icmp."):
            continue
        lines = []
        for d, s in pairs:
            line = pattern.format(d=d, s=s)
            dst, src = lib.regs[d][1], lib.regs[s][1]
            if name in ("load", "store"):
                if bound(line) != memory(dst, src, name == "load"):
                    raise ValueError(line)
            else:
                valid, want = targets[name]
                actual = effect(lib, line, dst, src, size)
                bad = z3.And(valid, actual != want)
                if dst == src:
                    bad = z3.substitute(bad, (dag.Y, dag.X))
                if not prove(bad):
                    raise ValueError(line)
            lines.append(line)
        print(f'  {{"{name}", {str(swap).lower()}, {{ // {pattern}')
        emit(lines)
        print("  }},")
    print("};")
    # Lift the literal leaf to a fresh register, prove the whole binary
    # expression, then check every concrete substitution against that tree.
    print("constexpr struct Direct { const char *name; Word code[homes*(high-low+1)]; } direct[] = {")
    direct = {}
    for pattern, _, rank, _ in pool:
        if "{k}" not in pattern:
            continue
        pattern = pattern.replace("{s}", "{d}")
        d, s = numbers[:2]
        tree = bound(pattern.format(d=regs[0], k=size*2))
        if len(tree) != 1 or tree[0][:6] != ("wreg", *reg(d)):
            continue
        expr = tree[0][-1]
        if expr[0] != "bin" or expr[2:] != (("reg", *reg(d)), ("k", size*2)):
            continue
        lifted = [("wreg", *reg(d), (*expr[:3], ("reg", *reg(s))))]
        paths = dag.means.Smt(lib).run(lifted, 0, size)
        if len(paths) != 1:
            continue
        guard, st, pc, trap = paths[0]
        if guard or trap or st.undef_when or pc != size:
            continue
        term = dag.term(st.term(st.get("reg", d)), (d, s))
        for name, (valid, want) in targets.items():
            if name not in selected or not prove(z3.Not(valid)) or not prove(term != want):
                continue
            base = selected[name][0][0]
            literal = selected["literal"][0][0]
            if rank[0] >= tuple(x+y for x, y in zip(base, literal)):
                continue
            if name not in direct or rank < direct[name][0]:
                direct[name] = rank, pattern, expr[1]
    for name, (_, pattern, op) in sorted(direct.items()):
        print(f'  {{"{name}", {{ // {pattern}')
        lines = []
        for k in range(LOW, HIGH+1):
            for d in regs:
                line = pattern.format(d=d, k=k)
                r = reg(lib.regs[d][1])
                expr = ("bin", op, ("reg", *r), ("k", k % (1 << 64)))
                if bound(line) != [("wreg", *r, expr)]:
                    raise ValueError(line)
                lines.append(line)
        emit(lines)
        print("  }},")
    print("};")
    print("constexpr struct Jump { const char *name; Word code[homes*homes*(reach-1)]; } jumps[] = {")
    for name, (_, pattern, flip) in sorted(selected.items()):
        if not name.startswith("icmp."):
            continue
        print(f'  {{"{name[5:]}", {{ // {pattern}')
        lines = []
        for d, s in pairs:
            left, right = (s, d) if flip else (d, s)
            for distance in range(2, REACH+1):
                k = distance * size
                line = pattern.format(d=left, s=right, k=k)
                body = bound(line)
                if distance == 2:
                    predicate = body[0][1]
                    guard = run(lib, line, size=size)[0][0]
                    x, y = lib.regs[d][1], lib.regs[s][1]
                    decl = {f"init_r{x}": dag.X, f"init_r{y}": dag.Y if x != y else dag.X}
                    got = z3.parse_smt2_string(f"(assert {guard})", decls=decl)[0]
                    want = predicates[name[5:]]
                    if x == y:
                        want = z3.substitute(want, (dag.Y, dag.X))
                    if not prove(got != want):
                        raise ValueError(line)
                if body != [("if", predicate, [("wpc", ("k", k))], [])]:
                    raise ValueError(line)
                lines.append(line)
        emit(lines)
        print("  }},")
    print("};")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arch")
    parser.add_argument("ret")
    parser.add_argument("registers", nargs="+", help="volatile registers, result first")
    parser.add_argument("--arg", type=int, choices=(0, 1), default=1)
    parser.add_argument("--zero")
    args = parser.parse_args()
    generate(args.arch, args.registers, args.ret, args.arg, args.zero)
