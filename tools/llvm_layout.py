"""Discover neutral fillers and competing shift decompositions for x64."""

from pathlib import Path
import subprocess
import tempfile

import z3

from function_costs import cost
from function_folds import encode, run
from llvm_compact import matches, result
from llvm_covers import defined
from llvm_predicates import X, Y, dag, prove


def padding():
    paths = ["lib/x64.fi", "tools/fm/x64_padding.fi"]
    lib = dag.means.Lib(*paths)
    neutral = {}
    for r in lib.rules:
        if not r.meaning or len(r.pat) != 1 or not lib.find(r.head):
            continue
        # Require an explicit fallthrough and no other effects. A read
        # discarded by a later write might still fault or impose a dependency.
        body = lib.bind(*lib.find(r.head))
        if body != [("wpc", ("pcn",))]:
            continue
        neutral[r.head] = sum(cost(lib, r.head))
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "forms.fi"
        src.write_text("".join(f'include "{Path(p).resolve()}"\n' for p in paths))
        lines = subprocess.check_output(["build/fiat", "--probe", src], text=True,
                                        input="".join(f"0\t{s}\n" for s in neutral))
    forms = []
    for s, line in zip(neutral, lines.split("READY\n")[1].splitlines(), strict=True):
        raw = bytes.fromhex(line.split()[1])
        [(guard, st, pc, trap)] = run(lib, s, size=len(raw))
        assert raw and pc == len(raw) and not (guard or trap or st.regs or st.scalars)
        forms.append((neutral[s], raw))
    # Minimize modeled work, then instruction count and byte order.
    best = [(0, 0, b"")]
    for size in range(1, 16):
        best.append(min((price + old, count + 1, raw + tail)
                        for price, raw in forms if len(raw) <= size
                        for old, count, tail in [best[size - len(raw)]]))
    print("static constexpr struct { unsigned char cost, count, bytes[15]; } layoutPad[] = {")
    for price, count, raw in best:
        print("  {%d,%d,{%s}}," % (price, count, ",".join(map(str, raw))))
    print("};")


def alternatives():
    lib = dag.means.Lib("lib/x64.fi")
    source = dag.means.Lib("lib/llvm.fi")
    src = z3.BitVec("init_r1", 64)
    dst = z3.BitVec("init_r0", 64)
    names = {i: name for name, (kind, i) in lib.regs.items() if kind == "reg"}
    # The existing shift emitter copies only for distinct homes. Verify its
    # source dependency and cost the resulting serial chain.
    assert matches(lib, "mov rax, rcx", src)
    assert encode("x64", ["mov rax, rcx"])["mov rax, rcx"] == bytes([72, 137, 200])
    move = cost(lib, "mov rax, rcx")
    pool = {}
    for rule in lib.rules:
        if not rule.meaning or len(rule.pat) != 6 or [
                p[2] for p in rule.pat if p[0] == "cap"] != ["reg", "reg", None]:
            continue
        fmt = rule.head + " {}, {}, {}"
        test = lib.find(fmt.format("rax", "rcx", 7))
        if not test or test[0] != rule.meaning:
            continue
        inputs = {fmt.format("rax", "rcx", k): k for k in range(-128, 128)}
        for stmt, raw in encode("x64", inputs).items():
            k = inputs[stmt]
            if len(raw) != 4 or raw[0] != 72 or raw[2:] != bytes([193, k & 255]):
                continue
            body = lib.bind(*lib.find(stmt))
            if "load" in str(body) or "store" in str(body):
                continue
            pool[stmt] = (fmt, raw[1], k)
    signatures = {}
    for stmt in pool:
        text = result(lib, stmt)
        if not text or "undef_" in text or "init_" in text.replace("init_r1", ""):
            continue
        expr = z3.parse_smt2_string(f"(assert (= {text} init_r1))", decls={"init_r1": src})[0].arg(0)
        signatures[stmt] = tuple(z3.simplify(z3.substitute(expr, (src, z3.BitVecVal(x, 64))))
                                 .as_long() for x in (1, -1))
    print("struct LayoutChoice { unsigned char opcode, imm, delay, work, altDelay, altWork; };")
    print("static constexpr LayoutChoice layoutChoice(unsigned op, unsigned n) {")
    print("  switch (op * 64 + n) {")
    for name, field, head in (("shl", 4, "shl"), ("lshr", 5, "shr"), ("ashr", 7, "sar")):
        valid, term = defined(source, name)
        for n in range(1, 64):
            count = z3.BitVecVal(n, 64)
            assert prove(z3.Not(z3.substitute(valid, (Y, count))))
            want = z3.substitute(term, (X, src), (Y, count))
            # Index by two concrete results before issuing universal proofs.
            signature = tuple(z3.simplify(z3.substitute(want, (src, z3.BitVecVal(x, 64))))
                              .as_long() for x in (1, -1))
            choices = []
            for stmt, (fmt, opcode, k) in pool.items():
                if signatures.get(stmt) != signature or not matches(lib, stmt, want):
                    continue
                cases = {fmt.format(d, s, k): bytes([72 | ((i >> 3) << 2) | (j >> 3),
                         opcode, 192 | ((i & 7) << 3) | (j & 7), k & 255])
                         for i, d in names.items() for j, s in names.items()}
                if encode("x64", cases) == cases:
                    choices.append((*cost(lib, stmt), opcode, k & 255))
            if not choices:
                continue
            delay, work, opcode, imm = min(choices)
            step = f"{head} rax, {n}"
            assert encode("x64", [step])[step] == bytes([72, 193, 192 | field << 3, n])
            assert matches(lib, step, z3.substitute(want, (src, dst)))
            lat, uops = cost(lib, step)
            print(f"  case Instruction::{name.capitalize()} * 64 + {n}: return "
                  f"{{{opcode},{imm},{lat + move[0]},{uops + move[1]},{delay},{work}}};")
    print("  }\n  return {};\n}")


if __name__ == "__main__":
    print("// Generated by tools/llvm_layout.py.")
    padding()
    alternatives()
