"""Check candidate x86-64 memory updates independently of application traces.

Run with PYTHONPATH=tools from the repository root. Arithmetic, load and
store meanings come from Fiat. The bridge to a memory destination assumes
XED twins perform the same operation on the addressed word. Dead flags,
ordinary writable memory, no atomicity and no device accesses are required.
"""
import argparse
import ctypes
from pathlib import Path
import platform
import random
import re
import subprocess
import tempfile

import z3

from function_costs import cost
from function_folds import run
from llvm_memory import BASE, MEM, means
from llvm_predicates import X, Y, binary_domains
from llvm_strength import prove
from llvm_unary import encoding, solve, unary


def twins(spec):
    """Accept only matched BASE operand alternatives with no LOCK."""
    found = set()
    for record in re.findall(r"(?ms)^\{\s*$(.*?)^\}", spec):
        pairs = re.findall(r"(?m)^([A-Z_]+)[ \t]*:[ \t]*([^\n]*?)[ \t]*$", record)
        rows = dict(pairs)
        if len(rows) != len(pairs):
            continue
        if rows.get("EXTENSION") != "BASE":
            continue
        sig = rows.get("PATTERN", "")
        match = re.fullmatch(r"0x([0-9A-F]{2}) (.+) REG\[0b([01]{3})\] RM\[nnn\](.*)", sig)
        if not match:
            continue
        key = rows["ICLASS"].lower(), int(match[1], 16), int(match[3], 2)
        found.add((key, match[2], match[4], rows.get("OPERANDS")))
    for key, mod, suffix, operands in sorted(found):
        if ((mod, suffix, operands) == ("MOD[0b11] MOD=3", "", "REG0=GPRv_B():rw")
                and (key, "MOD[mm] MOD!=3", " MODRM() nolock_prefix", "MEM0:rw:v") in found):
            yield key


def access(lib, width):
    reg = "eax" if width == 32 else "rax"
    load, store = f"mov {reg}, [rbx + 8]", f"mov [rbx + 8], {reg}"

    def effect(stmt):
        (path,) = run(lib, stmt)
        guard, state, _, trap = path
        if guard or trap or state.undef_when or state.scalars:
            raise ValueError(stmt)
        return state

    reader, writer = map(effect, (load, store))
    if reader.mem != "init_mem":
        raise ValueError(load)

    def decode(state, value, result):
        expr = f"(assert (= {state.term(value)} {result}))"
        decls = {"init_mem": MEM, "init_r3": BASE, "init_r0": X}
        return z3.parse_smt2_string(expr, decls=decls)[0].arg(0)

    word = decode(reader, reader.get("reg", 0), "init_r0")
    after = decode(writer, writer.mem, "init_mem")
    return word, after, cost(lib, load)[0] + cost(lib, store)[0]


def verify(width, word, after, term, side, literal, op):
    # Compose the actual ISA accesses on one side. Construct the generic
    # memory-operand effect independently on the other, including untouched bytes.
    mask = (1 << width) - 1
    k = z3.BitVecVal(literal & mask, 64)
    a, b = (word, k) if side else (k, word)
    value = z3.substitute(term, (X, a), (Y, b))
    goal = z3.substitute(after, (X, value))
    addr = BASE + 8
    raw = z3.Concat(*[MEM[addr+i] for i in reversed(range(width//8))])
    operand = z3.ZeroExt(64-width, raw) if width < 64 else raw
    result = z3.substitute(op, (X, operand))
    candidate = MEM
    for i in range(width//8):
        candidate = z3.Store(candidate, addr+i, z3.Extract(8*i+7, 8*i, result))
    if not prove(goal != candidate, "QF_ABV", 500000):
        raise ValueError("unproved memory effect")


def native(forms):
    """Compare the derived bytes to a register update on buffered data."""
    if platform.system() != "Linux" or platform.machine() != "x86_64":
        raise SystemExit("--native requires x86-64 Linux")
    asm = [".text"]
    for i, (code, ext, width) in enumerate(sorted(forms)):
        # SysV: rdi = base, rsi = index. Test base + index * 4 + 5.
        # The independent reference uses mov, register operation, mov.
        reg = "%eax" if width == 32 else "%rax"
        addr = "5(%rdi,%rsi,4)"
        prefix = [0x48] if width == 64 else []
        for name, body in (
            ("mem", [".byte " + ",".join(map(str, prefix + [code, 0x44 + ext * 8, 0xb7, 5]))]),
            ("reg", [f"mov {addr},{reg}", ".byte " + ",".join(map(str, prefix + [code, 0xc0 + ext * 8])),
                     f"mov {reg},{addr}"]),
        ):
            asm.extend([f".globl {name}{i}", f"{name}{i}:", *body, "ret"])
    asm.append('.section .note.GNU-stack,"",@progbits')
    rng = random.Random(151)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "updates.so"
        subprocess.run(["clang", "-x", "assembler", "-shared", "-o", path, "-"],
                       input="\n".join(asm) + "\n", text=True, check=True)
        lib = ctypes.CDLL(str(path))
        for i, form in enumerate(sorted(forms)):
            functions = [getattr(lib, f"{name}{i}") for name in ("mem", "reg")]
            for fn in functions:
                fn.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
                fn.restype = None
            for j in range(4096):
                data = rng.randbytes(64)
                index = j % 12
                if j < 64:
                    data = (b"\x00", b"\xff", b"\x7f", b"\x80")[j % 4] * 64
                if 5 + index * 4 + form[2] // 8 > len(data):
                    raise ValueError("address outside test buffer")
                buffers = [ctypes.create_string_buffer(data) for _ in functions]
                for fn, buf in zip(functions, buffers):
                    fn(buf, index)
                if buffers[0].raw != buffers[1].raw:
                    raise ValueError((form, j))
    print(len(forms) * 4096, "native updates matched register sequences")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true")
    args = parser.parse_args()
    forms = set()
    lib = means.Lib("lib/x64.fi")
    spec = Path("third_party/isa-specs/x64/datafiles/xed-isa.txt").read_text()
    legal = set(twins(spec))
    accesses = {w: access(lib, w) for w in (32, 64)}
    ops, _ = binary_domains(lib)
    total = 0
    for head, expr, price in unary(lib):
        if not any(t[0] == head for t in legal):
            continue
        code, ext = encoding(head)
        if (head, code, ext) not in legal:
            continue
        for name, (term, baseline) in sorted(ops.items()):
            if price > baseline:
                continue
            for side in (0, 1):
                k = solve(term, expr, side)
                if k is None:
                    continue
                for w, (word, after, memory) in accesses.items():
                    verify(w, word, after, term, side, k, expr)
                    print(head, f"{code:02x}/{ext}", w, name, side, k, "separate cost", baseline[0]+memory)
                    forms.add((code, ext, w))
                    total += 1
    if not total:
        raise ValueError("no memory operations found")
    print(total, "memory effects checked")
    if args.native:
        native(forms)


if __name__ == "__main__":
    main()
