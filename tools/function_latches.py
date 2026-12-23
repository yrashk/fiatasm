"""Discover short countdown latches and check the native emitter against them."""

from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
import means
from function_folds import encode, equivalent, run

ONE = "#x0000000000000001"
ZERO = "#x0000000000000000"


def candidates(arch, r):
    if arch == "x64":
        return [f"inc {r}", f"dec {r}", f"sub {r}, 1", f"add {r}, -1"], ["je", "jne"]
    if arch == "a64":
        return [f"{op} {r},{r},1" for op in ("add", "sub")], [
            f"{op} {r}," for op in ("cbz", "cbnz")
        ]
    return [f"addi {r},{r},{k}" for k in (1, -1)], [f"{op} {r},x0," for op in ("beq", "bne")]


def discover(arch, lib, r, num):
    steps, edges = candidates(arch, r)
    enc = encode(arch, steps + [f"{edge} 16" for edge in edges])
    tests = []
    pairs = []
    for step in steps:
        if step not in enc:
            continue
        size = len(enc[step])
        [(cond, s, pc, trap)] = run(lib, step, size=size)
        if cond or trap or pc != size:
            continue
        for edge in edges:
            stmt = f"{edge} 16"
            if stmt not in enc:
                continue
            width = len(enc[stmt])
            paths = run(lib, stmt, s.copy(), width)
            if sorted(p for _, _, p, _ in paths) != [width, 16]:
                continue
            if any(
                trap
                or st.mem != "init_mem"
                or st.undef_when
                or set(st.regs) != {("reg", num)}
                or set(st.scalars)
                - ({"of", "af", "cf", "sf", "zf", "pf"} if arch == "x64" else set())
                for _, st, _, trap in paths
            ):
                continue
            pairs.append((size + width, enc[step], edge))
            for cond, st, pc, _ in paths:
                tests.append((st.term(st.get("reg", num)), f"(bvsub init_r{num} {ONE})"))
                op = "distinct" if pc == 16 else "="
                tests.append((cond, f"({op} init_r{num} {ONE})"))
    valid = equivalent(tests)
    return min(pair for i, pair in enumerate(pairs) if all(valid[4 * i : 4 * i + 4]))


def setup(arch, lib, r, num):
    """Check the actual pair prologue using both ABI counter positions."""
    if arch == "x64":
        tmp = 2
        lines = [f"mov rdx, {r}", "and rdx, 1", f"shr {r}, 1", f"add {r}, rdx"]
    elif arch == "a64":
        tmp = 2
        lines = [f"and.imm x2,{r},1,0,0", f"lsr {r},{r},1", f"add {r},{r},x2"]
    else:
        tmp = 12
        lines = [f"andi x12,{r},1", f"srli {r},{r},1", f"add {r},{r},x12"]
    enc = encode(arch, lines)
    s = None
    for stmt in lines:
        size = len(enc[stmt])
        [(cond, s, pc, trap)] = run(lib, stmt, s, size)
        if cond or pc != size or trap or s.mem != "init_mem" or s.undef_when:
            raise ValueError(stmt)
        if set(s.regs) - {("reg", num), ("reg", tmp)} or (s.scalars and arch != "x64"):
            raise ValueError(stmt)
    odd = f"(bvand init_r{num} {ONE})"
    trips = f"(bvadd (bvlshr init_r{num} {ONE}) {odd})"
    if not all(equivalent([(s.term(s.get("reg", num)), trips), (s.term(s.get("reg", tmp)), odd)])):
        raise ValueError(lines)
    return b"".join(enc[line] for line in lines)


def check(arch, idx, step, edge, prelude):
    args = ["v:u64"] * 2
    args[idx] = "n:u64"
    source = f"""module
meaning adjust(x:u64) -> u64
    if x
        return x + 7
    end
    return x ^ 42
end
---
meaning apply({', '.join(args)}) -> u64
    while n
        v = call adjust(v)
        n = n - 1
    end
    return v
end
"""
    with TemporaryDirectory() as tmp:
        path = Path(tmp) / "test.meaning"
        path.write_text(source)
        target = "rv64im" if arch == "rv64" else arch
        cmd = ["build/fiatm", "synth", "--target", target, path]
        code = bytes.fromhex(subprocess.check_output(cmd, text=True))
        path.write_text(source.replace("while n", "n = n & 63\n    while n"))
        paired = bytes.fromhex(subprocess.check_output(cmd, text=True))
        if paired.count(prelude) != 1:
            raise ValueError((arch, idx, paired.hex(), prelude.hex()))
    # No prologue. Skip the zero-trip guard, then locate the backedge
    # just before the ABI result move (omitted when already in place).
    body = 9 if arch == "x64" else 4
    pos = len(code) - (4 if arch == "x64" or idx == 1 else 8) - (2 if arch == "x64" else 4)
    stmt = f"{edge} {body-pos}"
    expected = step + encode(arch, [stmt])[stmt]
    if code[pos - len(step) : pos - len(step) + len(expected)] != expected:
        raise ValueError((arch, idx, code.hex(), expected.hex()))


if __name__ == "__main__":
    for arch, regs in [
        ("x64", [("rdi", 7), ("rsi", 6)]),
        ("a64", [("x0", 0), ("x1", 1)]),
        ("rv64", [("x10", 10), ("x11", 11)]),
    ]:
        lib = means.Lib(f"lib/{arch}.fi")
        for idx, (r, num) in enumerate(regs):
            _, step, edge = discover(arch, lib, r, num)
            check(arch, idx, step, edge, setup(arch, lib, r, num))
