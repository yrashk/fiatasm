"""Discover independent count operands and split low fields on x64."""
from pathlib import Path
import re
import subprocess
import tempfile
import z3
import means
from function_folds import run
from property_check import parse_term

FILE = Path("lib/gen/x64-ext.fi")
X, N = z3.BitVecs("init_r6 init_r2", 64)
REG = "rax rcx rdx rbx rsp rbp rsi rdi r8 r9 r10 r11 r12 r13 r14 r15".split()


def regs(w):
    return REG if w == 64 else ["e"+r[1:] if i < 8 else r+"d" for i, r in enumerate(REG)]


def prove(expr):
    solver = z3.SolverFor("QF_BV")
    solver.set(rlimit=3000000)
    solver.add(z3.Not(expr))
    return solver.check() == z3.unsat


def candidates(w):
    lib = means.Lib("lib/x64.fi", str(FILE))
    text = FILE.read_text().splitlines()
    bank = "reg" if w == 64 else "reg32"
    for rule in lib.rules:
        if not rule.meaning or [p[2] for p in rule.pat if p[0] == "cap"] != [bank]*3:
            continue
        path, line = rule.where.rsplit(":", 1)
        if Path(path) != FILE.resolve():
            continue
        i = int(line)-1
        header = []
        for row in reversed(text[:i]):
            header.append(row)
            if row.startswith("@from"):
                break
        price = re.fullmatch(r"@cost (\d+)(?: uops=(\d+))?", header[0])
        if not price or "XED BMI2)" not in header[-1]:
            continue
        stmt = rule.head + " " + ", ".join(regs(w)[j] for j in (7, 6, 2))
        paths = run(lib, stmt)
        if len(paths) != 1:
            continue
        guard, state, _, trap = paths[0]
        if guard or trap or state.mem != "init_mem":
            continue
        if any((f, j) != ("reg", 7) and (f != "reg" or state.term(v) != f"init_r{j}")
               for (f, j), v in state.regs.items()):
            continue
        expr = parse_term(state.term(state.get("reg", 7)), {str(v): v for v in (X, N)})
        yield (int(price[1]), int(price[2] or 1), rule.head), expr


def select(w):
    x = z3.Extract(w-1, 0, X)
    n = z3.Extract(w-1, 0, N) & (w-1)
    goals = [x << n, z3.LShR(x, n), x >> n, x & ((1 << n)-1)]
    pool = sorted(candidates(w), key=lambda pair: pair[0])
    winners = []
    for i, goal in enumerate(goals):
        domain = z3.ULT(N, w) if i == 3 else z3.BoolVal(True)
        for cost, expr in pool:
            if prove(z3.Implies(domain, expr == z3.ZeroExt(64-w, goal))):
                # A word result may flow directly to an i64 user. Prove
                # the high half clear even outside the low-field domain.
                if w == 32 and not prove(z3.Extract(63, 32, expr) == 0):
                    continue
                winners.append((cost, expr))
                break
        else:
            raise ValueError((w, i))
    # Low field and unconsumed suffix must partition the input for every
    # defined count, including zero. Neither operation writes the inputs.
    low, tail = winners[3][1], winners[1][1]
    if not prove(z3.Implies(z3.ULT(N, w), (low | (tail << N)) == z3.ZeroExt(64-w, x))):
        raise ValueError("split")
    if not prove(z3.Implies(z3.ULT(N, w),
                            low == z3.ZeroExt(64-w, ((1 << n)-1) & x))):
        raise ValueError("commuted field")
    # LLVM's explicit BMI2 intrinsic truncates its index to a byte.
    # At and beyond the operand width all source bits survive.
    index = z3.Extract(w-1, 0, N) & 255
    intrinsic = z3.If(z3.ULT(index, w), x & ((1 << index)-1), x)
    if not prove(low == z3.ZeroExt(64-w, intrinsic)):
        raise ValueError("explicit low field")
    # Find how many low count bits suffice, including for counts that
    # would be out of range in the original IR. This lets the producer
    # choose any equivalent high bits when only this count survives.
    plans = []
    for price, expr in winners:
        for bits in range(1, 65):
            clipped = z3.substitute(expr, (N, N & ((1 << bits) - 1)))
            if prove(expr == clipped):
                plans.append((*price, bits))
                break
        else:
            raise ValueError("missing count projection")
    return plans


def encoding(path, w, op):
    # Infer the changing VEX and ModR/M bits from Fiat. Check every register
    # in each slot, all-equal operands and rotating high-register aliases.
    samples = [(0,0,0)] + [tuple(v if j == k else 0 for j in range(3))
                            for k in range(3) for v in range(16)]
    samples += [(i,i,i) for i in range(16)] + [(i,15-i,i^8) for i in range(16)]
    data = "".join("0\t" + op + " " + ", ".join(regs(w)[j] for j in s) + "\n" for s in samples)
    result = subprocess.check_output(["build/fiat", "--probe", path], input=data, text=True)
    lines = result.split("READY\n")[1].splitlines()
    enc = {}
    for s, row in zip(samples, lines, strict=True):
        if not row.startswith("OK "):
            raise ValueError(row)
        raw = bytes.fromhex(row.split()[1])
        if len(raw) != 5 or raw[0] != 0xc4:
            raise ValueError(raw)
        enc[s] = int.from_bytes(raw[1:], "little")
    base = enc[0,0,0]
    for (d, x, n), bits in enc.items():
        delta = ((d & 8) << 4) | ((x & 8) << 2) | (n << 11) | (((d & 7)*8 + (x & 7)) << 24)
        if base ^ delta != bits:
            raise ValueError((op,d,x,n))
    return base


def main():
    print("// Generated by tools/llvm_bitstream.py. SHL, LSHR, ASHR, low field.")
    print("struct BitForm { unsigned bits, latency, uops, countBits; };")
    print("static constexpr BitForm bitForms[2][4] = {")
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)/"all.fi"
        path.write_text(Path("lib/x64.fi").read_text()+"\n"+FILE.read_text())
        for w in (32,64):
            print("  {")
            for latency, uops, op, bits in select(w):
                base = encoding(path, w, op)
                print(f"    {{0x{base:08x}u, {latency}, {uops}, {bits}}}, // {op} {w}")
            print("  },")
    print("};")


if __name__ == "__main__":
    main()
