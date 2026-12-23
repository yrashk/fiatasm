"""Discover short integer programs for bounded reductions. No recurrence identities as inputs."""

import argparse
import operator
from pathlib import Path
import re
import subprocess
import tempfile

import means
from function_folds import equivalent, encode, run

MASK = (1 << 64) - 1
OPS = (
    operator.add,
    operator.sub,
    operator.mul,
    operator.and_,
    operator.or_,
    operator.xor,
    operator.lshift,
    operator.rshift,
)
SMT = ("bvadd", "bvsub", "bvmul", "bvand", "bvor", "bvxor", "bvshl", "bvlshr")
# Samples only guide enumeration. Both operands and the counter vary.
SAMPLES = [
    (k, x, y)
    for k in (0, 1, 2, 3, 6, 11, 32, 63)
    for x, y in [(37, 13), (MASK - 15, 0xFEEDBABE12345678)]
]
X, N, Y, ONE = range(4)
V = [tuple(row) for row in zip(*[(x, n, y, 1) for n, x, y in SAMPLES])]


def execute(op, a, b):
    return OPS[op](a, b) & MASK


def observed(op, a, b):
    return tuple(execute(op, x, y) for x, y in zip(a, b))


def reduction(op, source):
    result = []
    for n, x, y in SAMPLES:
        for j in range(n, 0, -1):
            x = execute(op, x, j if source == N else y)
        result.append(x)
    return tuple(result)


def term(op, a, b):
    return f"({SMT[op]} {a} {b})"


def proof(op, source, steps, last):
    # Prove zero trips and the one-step recurrence with symbolic x and y.
    # The finite bound makes the induction independent of a loop solver.
    def candidate(n, x, y):
        values = (x, means.bv(n), y, means.bv(1))
        acc = values[N]
        for code, rhs in steps:
            acc = term(code, acc, values[rhs])
        return term(last, x, acc)

    checks = []
    x, y = "init_r0", "init_r1"
    for n in range(64):
        rhs = x if n == 0 else candidate(n - 1, term(op, x, means.bv(n) if source == N else y), y)
        checks.append((candidate(n, x, y), rhs))
    return all(equivalent(checks))


def discover(source):
    goals = {reduction(op, source): op for op in range(6)}
    seen = {V[N]}
    layer = {V[N]: ()}
    rhs = (ONE, N) if source == N else (ONE, N, Y)
    for depth in range(4):
        following = {}
        for t, steps in layer.items():
            for last in range(6):
                key = observed(last, V[X], t)
                if key in goals and proof(goals[key], source, steps, last):
                    yield goals.pop(key), steps, last
            if depth == 3:
                continue
            for code in range(8):
                for arg in rhs:
                    if code >= 6 and arg != ONE:
                        continue
                    result = observed(code, t, V[arg])
                    if result in seen:
                        continue
                    seen.add(result)
                    following[result] = steps + ((code, arg),)
        layer = following


def check_emission(arch, programs, bodies):
    # The fixed probe has a four-byte mask and four-byte ABI return on all
    # three targets. Compare the intervening bytes to the proved composition.
    target = "rv64im" if arch == "rv64" else arch
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "probe.meaning"
        for (source, op, _, _), body in zip(programs, bodies, strict=True):
            rhs = "n" if source == N else "y"
            path.write_text(f"""meaning probe(x:u64,n:u64,y:u64)->u64
n=n&63
while n
x=x{"+-*&|^"[op]}{rhs}
n=n-1
end
return x
end
""")
            raw = subprocess.check_output(
                ["build/fiatm", "synth", "--target", target, path], text=True
            )
            if bytes.fromhex(raw)[4:-4] != body:
                raise ValueError((arch, path.read_text(), raw, body.hex()))


def verify_native(arch, programs, second=False, homes=None):
    """Compose the actual ISA meanings on representative, distinct ABI homes."""

    rows = re.findall(r"}, /\* (.*?) \*/", Path("tools/fm/function_patterns.h").read_text())
    index = ("x64", "a64", "rv64").index(arch)
    alu = rows[6 * index : 6 * index + 6]
    lib = means.Lib(f"lib/{arch}.fi")
    x86 = arch == "x64"
    arm = arch == "a64"
    ids = ((7, 6, 2, 0), (0, 1, 2, 8), (10, 11, 12, 5))[index]
    if second:
        ids = ((1, 6, 8, 0), (3, 1, 4, 8), (13, 11, 14, 5))[index]
    regs = ("rcx", "rsi", "r8", "rax") if second else ("rdi", "rsi", "rdx", "rax")
    if homes is not None:
        bank = ((7, 6, 2, 1), (0, 1, 2, 3), (10, 11, 12, 13))[index]
        ids = (bank[homes[0]], bank[1], bank[homes[1]], ids[3])
        regs = tuple("rax rcx rdx rbx rsp rbp rsi rdi".split()[i] for i in ids) if x86 else ()
    x, n, y, t = regs if x86 else tuple(f"x{i}" for i in ids)

    def reg(op, d, a, b):
        name = alu[op].split()[0]
        if x86:
            if d != a:
                raise ValueError("destructive destination")
            return f"{name} {d}, {b}"
        return f"{name} {d}, {a}, {b}" + (", xzr" if name == "madd" else "")

    seqs = []
    for source, _, steps, last in programs:
        seq = [f"mov {t}, {n}"] if x86 else []
        a = t if x86 else n
        for code, rhs in steps:
            if rhs == ONE:
                # Restrict proof to the immediate families used by the emitter.
                if code == 1:
                    seq.append((f"add {t}, -1", f"sub {t}, {a}, 1", f"addi {t}, {a}, -1")[index])
                elif arm and code == 3:
                    seq.append(f"ubfm w{ids[3]}, w{a[1:]}, 0, 0")
                else:
                    name = {
                        0: ("add", "add", "addi"),
                        3: ("and", None, "andi"),
                        7: ("shr", "lsr", "srli"),
                    }[code][index]
                    seq.append(f"{name} {t}, 1" if x86 else f"{name} {t}, {a}, 1")
            else:
                seq.append(reg(code, t, a, n if rhs == N else y))
            a = t
        seq.append(reg(last, x, x, a))
        seqs.append(seq)
    enc = encode(arch, sorted({stmt for seq in seqs for stmt in seq}))
    checks = []
    for (_, _, steps, last), seq in zip(programs, seqs):
        st = means.Smt(lib)
        for stmt in seq:
            size = len(enc[stmt])
            [(cond, st, pc, trap)] = run(lib, stmt, st, size)
            if cond or pc != size or trap or st.undef_when or st.mem != "init_mem":
                raise ValueError(stmt)
        flags = {"cf", "zf", "pf", "sf", "af", "of"} if x86 else set()
        if set(st.scalars) - flags or any(
            key not in (("reg", ids[0]), ("reg", ids[3])) and val != f"init_r{key[1]}"
            for key, val in st.regs.items()
        ):
            raise ValueError(seq)
        values = [f"init_r{i}" for i in ids[:3]] + [means.bv(1)]
        acc = values[N]
        for code, rhs in steps:
            acc = term(code, acc, values[rhs])
        checks.append((st.term(st.get("reg", ids[0])), term(last, values[X], acc)))
    if not all(equivalent(checks)):
        raise ValueError(arch)
    return [b"".join(enc[s] for s in seq) for seq in seqs]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check-emission",
        action="store_true",
        help="compare the built selector with the proved instruction bodies",
    )
    args = parser.parse_args()
    programs = [(source, *row) for source in (N, Y) for row in sorted(discover(source))]
    for arch in ("x64", "a64", "rv64"):
        bodies = verify_native(arch, programs)
        if args.check_emission:
            check_emission(arch, programs, bodies)
    print("/* Generated by tools/function_recurrences.py. */")
    for source in (N, Y):
        print("  {")
        for which, op, steps, last in programs:
            if which != source:
                continue
            row = ", ".join(f"{{{code}, {arg}}}" for code, arg in steps) or "{0, 0}"
            print(f"    [{op}] = {{{len(steps)+1}, {last}, {{{row}}}}},")
        print("  },")
