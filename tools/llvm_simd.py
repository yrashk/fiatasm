"""Mine packed integer operations for two scratch inputs and a tied result."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile

import z3

import means
from function_folds import run
from property_check import lane_reference, parse_term
from property_words import transfer

OPS = "add sub mul and orr eor cmeq cmgt cmhi smin smax umin umax zip1 zip2 uzp1 uzp2 trn1 trn2 uqadd uqsub sqadd sqsub".split()
WIDTHS = (8, 16, 32, 64)


def forms(arch):
    # For AVX2 the generated files supply @prove words models, not
    # executable two-half means. Bind the exact operand fixture of the model.
    if arch == "avx":
        for block in Path("lib/gen/x64-ext.fi").read_text().split('@from ')[1:]:
            match = re.search(r'@prove words (\w+)\n@given .*\n@when (\w+ ymm1, ymm1, ymm2)\n'
                              r'@ensure lanes\("\w+", (\d+)\)\n@cost (\d+)\nrule (\w+) ', block)
            if not match:
                continue
            op, stmt, w, cost, head = match.groups()
            if stmt.split()[0] != head or op not in OPS:
                continue
            a, b = z3.BitVecs("a b", 256)
            yield stmt, (int(cost), 1), transfer(op, "avx", 256, int(w), a, b, 0)
        return
    x = arch == "sse"
    file = "lib/gen/x64-sse.fi" if x else "lib/gen/a64-simd.fi"
    text = Path(file).read_text().splitlines()
    lib = means.Lib("lib/x64.fi" if x else "lib/a64.fi", file)
    bank = "xmm" if x else "freg"
    a, b = z3.BitVecs("a b", 128)
    decls = {f"init_{base}{i}": z3.Extract(lo + 63, lo, v)
             for lo, base in [(0, bank), (64, bank + "h")] for i, v in [(1, a), (2, b)]}
    # SMT-LIB declarations must be symbols. Substitute the input halves later.
    symbols = {name: z3.BitVec(name, 64) for name in decls}
    for rule in lib.rules:
        if not rule.meaning:
            continue
        path, line = rule.where.rsplit(":", 1)
        if Path(path).name != Path(file).name:
            continue
        i = int(line) - 1
        meta = []
        for j in range(i - 1, -1, -1):
            meta.append(text[j])
            if text[j].startswith('@from'):
                break
        if '@prove lanes' not in meta or (x and 'XED SSE2)' not in meta[-1]):
            continue
        shape = [p[2] for p in rule.pat if p[0] == "cap"]
        if x and shape == ["xmm"] * 2:
            stmt = rule.head + " xmm1, xmm2"
        elif not x and shape and shape[0] in ("v16b", "v8h", "v4s", "v2d") and shape == [shape[0]] * 3:
            stmt = rule.head + " " + ", ".join(f"v{k}.{shape[0][1:]}" for k in (1, 1, 2))
        else:
            continue
        if lib.find(stmt)[0] != rule.meaning:
            continue
        paths = run(lib, stmt)
        if len(paths) != 1:
            continue
        guard, state, _, trap = paths[0]
        if guard or trap or state.scalars or state.undef_when or state.mem != "init_mem":
            continue
        if any((f, k) not in ((bank, 1), (bank + "h", 1)) and
               state.term(v) != f"init_{f}{k}" for (f, k), v in state.regs.items()):
            continue
        halves = [parse_term(state.term(state.get(f, 1)), symbols) for f in (bank + "h", bank)]
        expr = z3.substitute(z3.Concat(*halves), *((symbols[k], v) for k, v in decls.items()))
        note = next((s for s in meta if s.startswith("@cost ")), None)
        if note:
            yield stmt, (int(note.split()[1]), int(note.split("uops=")[1]) if "uops=" in note else 1), expr


def discover(arch):
    bits = 256 if arch == "avx" else 128
    a, b = z3.BitVecs("a b", bits)

    def signature(expr):
        return tuple(z3.simplify(z3.substitute(expr, (a, z3.BitVecVal(x, bits)),
                                                (b, z3.BitVecVal(y, bits)))).as_long()
                     for x, y in [(0, 0), (-1, 1), (0x81feabcd12345678, 0x6280ffff11223344)])

    index = {}
    for op in OPS:
        for width in WIDTHS:
            expr = lane_reference(op, width, a, b)
            index.setdefault(signature(expr), []).append(((op, width), expr))
    winners = {}
    for stmt, cost, actual in forms(arch):
        for key, want in index.get(signature(actual), []):
            if key in winners and winners[key] <= (cost, stmt):
                continue
            solver = z3.SolverFor("QF_BV")
            solver.set(rlimit=5000000)
            solver.add(actual != want)
            if solver.check() == z3.unsat:
                winners[key] = cost, stmt
    if not winners:
        raise ValueError(arch)
    files = {"sse": ("x64", "x64-sse"), "avx": ("x64", "x64-ext"), "neon": ("a64", "a64-simd")}
    base, ext = files[arch]
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "forms.fi"
        path.write_text(Path(f"lib/{base}.fi").read_text() + "\n" + Path(f"lib/gen/{ext}.fi").read_text())
        data = "".join(f"0\t{stmt}\n" for _, stmt in winners.values())
        result = subprocess.check_output(["build/fiat", "--probe", path], input=data, text=True)
    codes = {}
    for key, line in zip(winners, result.split("READY\n")[1].splitlines(), strict=True):
        if not line.startswith("OK "):
            raise ValueError(line)
        raw = bytes.fromhex(line.split()[1])
        if not 1 <= len(raw) <= 6:
            raise ValueError(raw)
        codes[key] = raw
    print(arch, len(codes), "verified", sorted({k for k, _ in codes}), file=sys.stderr)
    return codes


if __name__ == "__main__":
    tables = [discover(arch) for arch in ("sse", "avx", "neon")]
    print("// Generated by tools/llvm_simd.py. Inputs 1 and 2, result 1.")
    print("enum PackedOp { " + ", ".join("Vec" + op for op in OPS) + " };")
    print("struct PackedCode { unsigned char size, data[6]; };")
    print("static constexpr PackedCode packedForms[][4][3] = {")
    for op in OPS:
        print("  { // " + op)
        for w in WIDTHS:
            row = []
            for table in tables:
                raw = table.get((op, w), b"")
                row.append("{" + str(len(raw)) + ", {" + ", ".join(map(str, raw)) + "}}")
            print("    {" + ", ".join(row) + "},")
        print("  },")
    print("};")
