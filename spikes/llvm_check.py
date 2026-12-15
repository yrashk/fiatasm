"""Regenerate LLVM forms, verify real BC and compare meanings with compiled code."""

import ctypes
import json
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import llvm_bc
import llvm_spec as spec
import llvm_covers
import llvm_lower
import means
import llvm_semantics_check

LIB = ROOT / "lib/llvm.fi"
U = ctypes.c_uint64
MASK = (1 << 64) - 1


def assemble(d, src, bad=False):
    f = d / "test.fi"
    f.write_text(f'include "{LIB}"\n' + src)
    bc = f.with_suffix(".bc")
    proc = sp.run(["build/fiat", f, bc], capture_output=True)
    if bad:
        assert proc.returncode != 0 and not bc.exists(), proc
        return
    assert not proc.returncode, proc.stderr
    sp.check_call(["opt", "-passes=verify", "-disable-output", bc])
    return bc


def roundtrip(d, bc):
    data = bc.read_bytes()
    listing = llvm_bc.Reader(data).disassemble(LIB)
    assert "FUNC_CODE_INST_RET" in listing
    f = d / "dis.fi"
    f.write_text(listing)
    for exe in ("build/fiat0", "build/fiat"):
        sp.check_call([exe, f, d / "rt.bc"])
        assert (d / "rt.bc").read_bytes() == data
    for bad in (data[:-4], b"BC\xc0\xde" + b"\xff" * 8, b"bad!"):
        try:
            llvm_bc.Reader(bad).disassemble(LIB)
        except ValueError:
            continue
        raise AssertionError("accepted malformed stream")


def check(d):
    defs, codes, types, langref = [
        (spec.SPEC / name).read_text()
        for name in ("Instruction.def", "LLVMBitCodes.h", "InstrTypes.h", "LangRef.md")
    ]
    text, n, _, names = spec.generate(defs, codes, types, langref)
    assert text == (ROOT / "lib/gen/llvm-ext.fi").read_text()
    assert spec.manifest() == json.loads((ROOT / "docs/isa/llvm.json").read_text())
    assert n == 67 and len(names) == 29
    assert llvm_covers.mine() == llvm_lower.COVERS
    assert len(llvm_lower.COVERS) == 11
    lib = means.Lib(str(LIB))
    llvm_semantics_check.check(lib)
    assert {m.head.split(".")[1] for m in lib.meanings()} == {
        name for _, name in spec.instructions(defs)
    }
    paths = []
    cases = []
    for i, name in enumerate(names):
        symbol = f"case{i}"
        if name == "ret":
            body = ["llvm.ret v1"]
        elif name == "freeze":
            body = ["llvm.freeze v2, v0", "llvm.ret v2"]
        elif name in ("trunc", "zext", "sext"):
            extend = "zext" if name == "trunc" else name
            body = ["llvm.trunc v2, v0", f"llvm.{extend} v3, v2", "llvm.ret v3"]
        elif name.startswith("icmp.") or name == "select":
            cmp = name if name != "select" else "icmp.ne"
            body = [f"llvm.{cmp} v2, v0, v1", "llvm.select v3, v2, v0, v1", "llvm.ret v3"]
        else:
            body = [f"llvm.{name} v2, v0, v1", "llvm.ret v2"]
        bc = assemble(d, f'llvm.function "{symbol}"\n' + "\n".join(body) + "\nllvm.end\n")
        path = d / f"{symbol}.bc"
        bc.rename(path)
        paths.append(path)
        cases.append((symbol, name, [lib.bind(*lib.find(s)) for s in body]))
    so = d / "check.so"
    sp.check_call(["clang", "-Wno-override-module", "-O2", "-shared", "-fPIC", *paths, "-o", so])
    module = ctypes.CDLL(str(so))
    total = 0
    for symbol, name, ops in cases:
        fn = getattr(module, symbol)
        fn.argtypes = [U, U]
        fn.restype = U
        for a in (0, 1, 15, 1 << 63, MASK, MASK - 9):
            for b in (0, 1, 2, 31, 63, 64, MASK, 1 << 63):
                if name.endswith(("div", "rem")) and (
                    b == 0 or (name.startswith("s") and a == 1 << 63 and b == MASK)
                ):
                    continue
                if name in ("ashr", "lshr", "shl") and b >= 64:
                    continue
                m = means.Machine(lib)
                m.R["reg"][:2] = [a, b]
                for op in ops:
                    m.run(op, 0, 1)
                assert fn(a, b) == m.S["result"], (name, a, b, fn(a, b), m.S)
                total += 1
    roundtrip(d, paths[0])
    for bad in (
        "llvm.ret v2",
        "llvm.add v3, v0, v1\nllvm.ret v3",
        "llvm.icmp.eq v2, v0, v1\nllvm.ret v2",
        "llvm.select v2, v0, v0, v1\nllvm.ret v2",
        "llvm.add v2, v0, v1",
    ):
        assemble(d, 'llvm.function "bad"\n' + bad + "\nllvm.end\n", True)
    print(f"LLVM: {n} wire forms, {len(names)} typed rules, {total} defined value checks")
    # Test all generated record heads as unabbreviated function records.
    raw = ["llvm.module", "air.bc.block 12"]
    for name, head, body, ref in spec.records(defs, codes):
        raw.append("llvm.inst." + name + " " + ", ".join(["0"] * len(head.split(", "))))
    f = d / "raw.fi"
    f.write_text(f'include "{LIB}"\n' + "\n".join(raw) + "\nair.bc.end\nllvm.endmodule\n")
    sp.check_call(["build/fiat", f, d / "raw.bc"])
    listing = llvm_bc.Reader((d / "raw.bc").read_bytes()).disassemble(LIB)
    assert listing.count("FUNC_CODE_INST_") == n


def native(d):
    c = d / "mix.c"
    c.write_text("unsigned long mix(unsigned long x,unsigned long y){return ((x+y)^y)*x;}\n")
    bc = d / "mix.bc"
    sp.check_call(["clang", "-O2", "-emit-llvm", "-c", c, "-o", bc])
    roundtrip(d, bc)
    text = sp.check_output(["llvm-dis", bc, "-o", "-"], text=True)
    for bad in (text.replace("add i64", "add nsw i64"), text.replace("xor i64", "sdiv i64")):
        try:
            llvm_lower.lower(bad)
        except ValueError:
            continue
        raise AssertionError("accepted unsupported IR")
    runner = d / "main.c"
    runner.write_text("""typedef unsigned long U;
#include "linux.h"
extern U gen(U,U);
int main(void){
  for(int i=0;i<4096;i++){
    U x=random64(), y=random64();
    if(gen(x,y)!=((x+y)^y)*x) return 1;
  }
  return 0;
}
""")
    for target, cpu in (("x64", "x86_64"), ("a64", "aarch64"), ("rv64im", "riscv64")):
        data = llvm_lower.compile_bc(bc, target)
        asm = d / "gen.s"
        asm.write_text(".text\n.global gen\ngen:\n.byte " + ",".join(map(str, data)) + "\n")
        cc = ["clang", "--target=" + cpu + "-linux-gnu", "-c"]
        if cpu == "riscv64":
            cc += ["-march=rv64im", "-mabi=lp64", "-mno-relax"]
        sp.check_call([*cc, asm, "-o", d / "gen.o"])
        sp.check_call(
            [
                *cc,
                "-O2",
                "-ffreestanding",
                "-fno-pic",
                "-fno-stack-protector",
                "-Ibenchmarks/meaning",
                runner,
                "-o",
                d / "run.o",
            ]
        )
        sp.check_call(
            ["ld.lld", "-static", "--no-relax", d / "gen.o", d / "run.o", "-o", d / "run"]
        )
        prefix = (
            [] if cpu == "x86_64" else [shutil.which("qemu-" + cpu) or "qemu-" + cpu + "-static"]
        )
        sp.check_call([*prefix, d / "run"])
        print(f"{target}: {len(data)} bytes, 4096 results")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
        native(Path(tmp))
