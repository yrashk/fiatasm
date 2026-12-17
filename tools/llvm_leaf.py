"""Generate checked operand and encoding families for a supplied leaf ABI."""

import argparse
import itertools
import sys

import z3

from function_costs import cost
from function_folds import encode, run
from llvm_covers import dag, defined
from llvm_strength import prove


def effect(lib, stmt, dst, src, size, left):
    paths = run(lib, stmt, size=size)
    if len(paths) != 1:
        raise ValueError(stmt)
    guard, st, pc, trap = paths[0]
    if (guard or trap or pc != size or st.mem != "init_mem" or st.undef_when
            or st.scalars or any(k != ("reg", dst) and (k[0] != "reg" or k[1] not in (left, src) or v != f"init_r{k[1]}")
                                 for k, v in st.regs.items())):
        raise ValueError(stmt)
    return dag.term(st.term(st.get("reg", dst)), (left, src) if left != src else (left,))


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


def placements(tied, swap, immediate, price, move):
    """Enumerate legal homes for each input liveness mask.

    A fresh register can hold a pre-copy. A live input may never be
    overwritten, and a pre-copy cannot destroy the other source.
    """
    plans = []
    for live in range(4):
        candidates = []
        for flip in range(1 + int(swap and not immediate)):
            for dst in range(3):  # first input, second input, fresh
                if live & (1 << dst) or (immediate and dst == 1):
                    continue
                copy = tied and dst != flip
                if copy and dst != 2:
                    continue
                cost_pair = tuple(v + copy*m for v, m in zip(price, move))
                candidates.append((cost_pair, dst == 2, flip, dst, copy))
        _, _, flip, dst, copy = min(candidates)
        plans.append(str(dst | (flip << 2) | (copy << 3)))
    return "{" + ", ".join(plans) + "}"


def fields(rows):
    """Infer disjoint shifted fields, allowing a next-PC displacement.

    Each row contains (destination, left, right, parameter) and the
    little-endian word. Accept only a full product of the supplied axes.
    """
    axes = [sorted(set(column)) for column in zip(*(key for key, _ in rows))]
    if set(itertools.product(*axes)) != {key for key, _ in rows}:
        raise ValueError("incomplete operand grid")
    words = dict(rows)
    origin = tuple(axis[0] for axis in axes)
    fixed = words[origin]
    occupied = 0
    parts = []
    for j, axis in enumerate(axes):
        samples = [words[origin[:j] + (v,) + origin[j+1:]] for v in axis]
        mask = 0
        for w in samples:
            mask |= w ^ fixed
        if not mask:
            continue
        if mask & occupied:
            raise ValueError("overlapping operand fields")
        occupied |= mask
        # An operand may occupy discontiguous slices. Group bits that
        # agree on a shift, using a single bias across the whole field.
        for bias in (0, -1):
            pending = mask
            slices = []
            while pending:
                matches = []
                for shift in range(64):
                    same = pending
                    for v, w in zip(axis, samples):
                        same &= ~(((v + bias) << shift) ^ w)
                    matches.append(same)
                shift = max(range(64), key=lambda i: matches[i].bit_count())
                if not matches[shift]:
                    break
                slices.append((j, bias, shift, matches[shift]))
                pending &= ~matches[shift]
            if not pending:
                parts.extend(slices)
                break
        else:
            raise ValueError("unsupported operand field")
    fixed &= ~occupied
    for key, want in rows:
        got = fixed
        for j, bias, shift, mask in parts:
            got |= ((key[j] + bias) << shift) & mask
        if got != want:
            raise ValueError("nonseparable encoding")
    return fixed, parts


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
    independent = set()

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
                args = ["{d}, {a}, {s}"]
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
                stmt = pattern.format(d=regs[0], s=regs[1], a=regs[2], k=size*2)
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
            # Attempt to explain the result using an independent left
            # input. A read of the old destination is then an undeclared
            # dependency. Retry with the left input tied to that register.
            for left in (numbers[2], numbers[0]):
                try:
                    term = effect(lib, stmt, *numbers[:2], size, left)
                except (ValueError, KeyError):
                    continue
                for name, (valid, want) in targets.items():
                    if prove(z3.And(valid, term != want)):
                        swap = z3.substitute(want, (dag.X, dag.Y), (dag.Y, dag.X))
                        offer(name, rank, pattern, prove(z3.And(valid, swap != want)))
                        if left != numbers[0] and name != "copy":
                            independent.add(pattern)
                break

    def emit(lines, keys):
        nonlocal checked
        raw = encode(arch, lines)
        rows = []
        for key, line in zip(keys, lines, strict=True):
            if line not in raw or len(raw[line]) != size:
                raise ValueError(line)
            rows.append((key, int.from_bytes(raw[line], "little")))
        fixed, parts = fields(rows)
        checked += len(rows)
        print("    [](unsigned d, unsigned a, unsigned b, uint64_t k) -> Word {")
        print(f"      uint64_t w = {fixed:#x}ULL;")
        for j, bias, shift, mask in parts:
            value = ("phys[d]", "phys[a]", "phys[b]", "k")[j]
            if bias:
                value = f"({value} - 1)"
            print(f"      w |= ({value} << {shift}) & {mask:#x}ULL;")
        print("      return word(w);")
        print("    }", end="")

    checked = 0
    print("// Generated by tools/llvm_leaf.py from", arch)
    print(f"constexpr unsigned homes = {len(regs)}, argBase = {arg};")
    print(f"using Word = std::array<uint8_t, {size}>;")
    print("constexpr Word finish = {" + ",".join(map(str, end)) + "};")
    print(f"constexpr int low = {LOW}, high = {HIGH}, reach = {REACH};")
    print("constexpr uint64_t phys[] = {" + ",".join(map(str, numbers)) + "};")
    print("using Encode = Word (*)(unsigned, unsigned, unsigned, uint64_t);")
    print("constexpr Word word(uint64_t w) { Word bytes{}; for (auto &b : bytes) { b = w; w >>= 8; } return bytes; }")
    print("constexpr Encode literal =")
    lines, keys = [], []
    for k in range(LOW, HIGH+1):
        for d in regs:
            line = selected["literal"][1].format(d=d, k=k)
            if bound(line) != [("wreg", *reg(lib.regs[d][1]), ("k", k % (1 << 64)))]:
                raise ValueError(line)
            lines.append(line)
            keys.append((lib.regs[d][1], 0, 0, k))
    emit(lines, keys)
    print(";")
    print("constexpr struct Form { const char *name; bool swap; uint8_t plan[4]; Encode code; } forms[] = {")
    if not {"copy", "load", "store"} <= selected.keys():
        raise ValueError("incomplete memory or transfer support")
    move = selected["copy"][0][0]
    for name, (_, pattern, swap) in sorted(selected.items()):
        if name == "literal" or name.startswith("icmp."):
            continue
        # An independent input must explain the entire result without
        # reading the old destination. Check aliases against that same law.
        free = pattern in independent
        tied = not free and name not in ("copy", "load", "store")
        lines, keys = [], []
        for d, s in pairs:
            for a in regs if free else [d]:
                line = pattern.format(d=d, s=s, a=a)
                dst, left, src = (lib.regs[v][1] for v in (d, a, s))
                if name in ("load", "store"):
                    if bound(line) != memory(dst, src, name == "load"):
                        raise ValueError(line)
                else:
                    valid, want = targets[name]
                    actual = effect(lib, line, dst, src, size, left)
                    bad = z3.And(valid, actual != want)
                    if left == src:
                        bad = z3.substitute(bad, (dag.Y, dag.X))
                    if not prove(bad):
                        raise ValueError(line)
                lines.append(line)
                keys.append((dst, left if free else 0, src, 0))
        plan = placements(tied, swap, False, selected[name][0][0], move)
        print(f'  {{"{name}", {str(swap).lower()}, {plan}, // {pattern}')
        emit(lines, keys)
        print("},")
    print("};")
    # Lift the literal leaf to a fresh register, prove the whole binary
    # expression, then check every concrete substitution against that tree.
    print("constexpr struct Direct { const char *name; uint8_t plan[4]; Encode code; } direct[] = {")
    direct = {}
    for pattern, _, rank, _ in pool:
        if "{k}" not in pattern or "[" in pattern:
            continue
        d, s = numbers[:2]
        tree = bound(pattern.format(d=regs[0], s=regs[2], k=size*2))
        if len(tree) != 1 or tree[0][:6] != ("wreg", *reg(d)):
            continue
        expr = tree[0][-1]
        if expr[0] != "bin" or expr[3] != ("k", size*2):
            continue
        left = next((n for n in (numbers[2], d) if expr[2] == ("reg", *reg(n))), None)
        if left is None:
            continue
        lifted = [("wreg", *reg(d), (*expr[:3], ("reg", *reg(s))))]
        paths = dag.means.Smt(lib).run(lifted, 0, size)
        if len(paths) != 1:
            continue
        guard, st, pc, trap = paths[0]
        if guard or trap or st.undef_when or pc != size:
            continue
        term = dag.term(st.term(st.get("reg", d)), (left, s))
        for name, (valid, want) in targets.items():
            if name not in selected or not prove(z3.Not(valid)) or not prove(term != want):
                continue
            base = selected[name][0][0]
            literal = selected["literal"][0][0]
            if rank[0] >= tuple(x+y for x, y in zip(base, literal)):
                continue
            if name not in direct or rank < direct[name][0]:
                direct[name] = rank, pattern, expr[1], left == d
    for name, (_, pattern, op, tied) in sorted(direct.items()):
        plan = placements(tied, False, True, direct[name][0][0], move)
        print(f'  {{"{name}", {plan}, // {pattern}')
        lines, keys = [], []
        for k in range(LOW, HIGH+1):
            for d in regs:
                for a in [d] if tied else regs:
                    line = pattern.format(d=d, s=a, k=k)
                    dst, left = lib.regs[d][1], lib.regs[a][1]
                    expr = ("bin", op, ("reg", *reg(left)), ("k", k % (1 << 64)))
                    if bound(line) != [("wreg", *reg(dst), expr)]:
                        raise ValueError(line)
                    lines.append(line)
                    keys.append((dst, 0 if tied else left, 0, k))
        emit(lines, keys)
        print("},")
    print("};")
    print("constexpr struct Jump { const char *name; Encode code; } jumps[] = {")
    for name, (_, pattern, flip) in sorted(selected.items()):
        if not name.startswith("icmp."):
            continue
        print(f'  {{"{name[5:]}", // {pattern}')
        lines, keys = [], []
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
                keys.append((x, 0, y, distance))
        emit(lines, keys)
        print("},")
    print("};")
    print(arch, checked, "bindings verified", file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arch")
    parser.add_argument("ret")
    parser.add_argument("registers", nargs="+", help="volatile registers, result first")
    parser.add_argument("--arg", type=int, choices=(0, 1), default=1)
    parser.add_argument("--zero")
    args = parser.parse_args()
    generate(args.arch, args.registers, args.ret, args.arg, args.zero)
