"""Search SSE2 fork/join expressions and allocate their tied operands offline."""
from collections import Counter
from itertools import product
from pathlib import Path
import subprocess
import tempfile

import z3

from llvm_simd import forms, lane_reference

a, b = z3.BitVecs("a b", 128)


def prove(lhs, rhs):
    solver = z3.SolverFor("QF_BV")
    solver.set(rlimit=5000000)
    solver.add(lhs != rhs)
    return solver.check() == z3.unsat


def sub(x, y):
    return z3.If(z3.UGT(x, y), x - y, 0)


def search(width, library):
    sign = 1 << (width - 1)
    mask = 2 * sign - 1
    # Classify by effect. The concrete interpreter only filters candidates.
    functions = dict(add=lambda x, y: (x + y) & mask, sub=lambda x, y: (x - y) & mask,
                     eor=int.__xor__, orr=int.__or__, and_=int.__and__,
                     cmgt=lambda x, y: mask if (x ^ sign) > (y ^ sign) else 0,
                     cmeq=lambda x, y: mask if x == y else 0)
    probe = ((a, z3.BitVecVal(0x80000000abcd0123, 128)),
             (b, z3.BitVecVal(0x1234ffffabcd4321, 128)))

    def signature(expr):
        return z3.simplify(z3.substitute(expr, *probe)).as_long()

    index = {}
    for stmt, cost, expr in library:
        index.setdefault(signature(expr), []).append((cost, stmt.split()[0], expr))
    ops = {}
    for name in functions:
        ref = lane_reference(name.rstrip("_"), width, a, b)
        ops[name] = min((cost, head) for cost, head, expr in index[signature(ref)]
                        if prove(expr, ref))
    values = [0, 1, 3, sign-1, sign, sign+2, mask]
    xs, ys = zip(*product(values, repeat=2))
    target = tuple(max(x-y, 0) for x, y in zip(xs, ys))
    # Admit any direct implementation by its effect, regardless of mnemonic.
    direct = lane_reference("uqsub", width, a, b)
    winners = {(0, (head, "x", "y"))
               for _, head, expr in index.get(signature(direct), []) if prove(expr, direct)}
    for bias in (0, 1, sign-1, sign, mask):
        lanes = {"x": xs, "y": ys, "k": (bias,)*len(xs)}

        def apply(op, l, r):
            node = (ops[op][1], l, r)
            lanes[node] = tuple(map(functions[op], lanes[l], lanes[r]))
            return node

        for transform in [None, *ops]:
            l, r = (apply(transform, i, "k") for i in "xy") if transform else ("x", "y")
            forks = [l, r, "x", "y"]
            for op in ops:
                forks.extend((apply(op, l, r), apply(op, r, l)))
            for p, q, op in product(set(forks), set(forks), ops):
                if all(functions[op](u, v) == t for u, v, t in zip(lanes[p], lanes[q], target)):
                    winners.add((bias, (ops[op][1], p, q)))
    return sorted(winners, key=str)


def allocate(tree, count, costs):
    # CSE across outputs. Both loads precede stores. Pin outputs until the end.
    nodes = []

    def visit(node):
        if isinstance(node, tuple) and node not in nodes:
            visit(node[1])
            visit(node[2])
            nodes.append(node)
        return node

    def rename(node):
        if isinstance(node, str):
            return "z" if node == "x" else node
        return node[0], rename(node[1]), rename(node[2])

    roots = [visit(tree)]
    if count == 2:
        roots.append(visit(rename(tree)))
    uses = Counter(roots + [v for _, l, r in nodes for v in (l, r)])
    regs = {k: i+1 for i, k in enumerate("xykz"[:2+count]) if uses[k]}
    ready = dict.fromkeys(regs, 0)
    mask = sum(1 << i for i in regs.values())
    setup = "k" in regs
    code = []
    uops = 0
    for node in nodes:
        op, l, r = node
        d, s = regs[l], regs[r]
        uses[l] -= 1
        uses[r] -= 1
        delay = 0
        if uses[l]:
            free = next(i for i in range(1, 8) if i not in regs.values())
            code.append(("movdqa", free, d))
            d = free
            delay = 1  # MOVDQA rr, LLVM 23.1.8 Skylake model, one cycle and one uop
        mask |= 1 << d
        for v in {l, r}:
            if not uses[v]:
                del regs[v]
        regs[node] = d
        code.append((op, d, s))
        latency, work = costs[op]
        ready[node] = max(ready[l]+delay, ready[r])+latency
        uops += work+delay
    return (uops, max(ready.values()), mask.bit_count()), code, mask, [regs[r] for r in roots], setup


def verify(width, bias, count, plan, effects):
    _, code, mask, outputs, setup = plan
    k = z3.RepeatBitVec(128//width, z3.BitVecVal(bias, width))
    z = z3.BitVec("z", 128)
    regs = {1: a, 2: b}
    if setup:
        regs[3] = k
    if count == 2:
        regs[4] = z
    for op, d, s in code:
        regs[d] = regs[s] if op == "movdqa" else z3.substitute(effects[op], (a, regs[d]), (b, regs[s]))
    if mask != sum(1 << i for i in regs):
        raise ValueError("incorrect scratch mask")
    for src, out in zip([a, z][:count], outputs, strict=True):
        want = z3.Concat(*[sub(z3.Extract(i+width-1, i, src), z3.Extract(i+width-1, i, b))
                           for i in reversed(range(0, 128, width))])
        if not prove(regs[out], want):
            raise ValueError(code)


def encode(stmts):
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "forms.fi"
        path.write_text(Path("lib/x64.fi").read_text() + "\n" + Path("lib/gen/x64-sse.fi").read_text())
        data = "".join(f"0\t{s}\n" for s in stmts)
        result = subprocess.check_output(["build/fiat", "--probe", path], input=data, text=True)
    lines = result.split("READY\n")[1].splitlines()
    if len(lines) != len(stmts) or any(not line.startswith("OK ") for line in lines):
        raise ValueError(lines)
    return b"".join(bytes.fromhex(line.split()[1]) for line in lines)


def main():
    library = list(forms("sse"))
    costs = {s.split()[0]: c for s, c, _ in library}
    effects = {s.split()[0]: e for s, _, e in library}
    # Check the wide-input adapter independently, including high scalar bits.
    x, y = z3.BitVec("x", 16), z3.BitVec("y", 32)
    for clamp in (False, True):
        scalar = z3.If(z3.UGT(y, 65535), 65535, y) if clamp else y
        if prove(z3.Extract(15, 0, sub(z3.ZeroExt(16, x), y)), sub(x, z3.Extract(15, 0, scalar))):
            break
    else:
        raise ValueError("no projection")
    print("// Generated by tools/llvm_simd_regions.py. Index by lane width and store count.")
    print(f"static constexpr bool clampSub = {str(clamp).lower()};")
    print("struct SubRegion { bool setup; unsigned bias, mask, first, second, size; unsigned char data[64]; };")
    print("static constexpr SubRegion subRegions[2][2] = {")
    for width in (16, 32):
        candidates = search(width, library)
        print("  {")
        for count in (1, 2):
            plan, bias = min((allocate(tree, count, costs), k) for k, tree in candidates)
            verify(width, bias, count, plan, effects)
            score, code, mask, out, setup = plan
            stmts = [f"{op} xmm{d}, xmm{s}" for op, d, s in code]
            raw = encode(stmts)
            print(f"    // i{width} x {count}, {len(candidates)} candidates, work/depth/registers {score}")
            print("    // " + ", ".join(stmts))
            print(f"    {{{str(setup).lower()}, {bias}u, {mask}, {out[0]}, {out[-1]}, {len(raw)}, "
                  + "{" + ", ".join(map(str, raw)) + "}},")
        print("  },")
    print("};")


if __name__ == "__main__":
    main()
