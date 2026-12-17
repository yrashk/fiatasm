"""Run generated eBPF leaves in the existing RFC 9669 model against native Clang."""

import ctypes
from pathlib import Path
import random
import subprocess as sp
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from property_vm import bpf_step, MASK


def execute(code, a, b):
    regs = [None, a, b, None, None, None]
    assert code[-8:] == bytes.fromhex("9500000000000000") and len(code) % 8 == 0
    for i in range(0, len(code)-8, 8):
        ins = code[i:i+8]
        d, s = ins[1] & 15, ins[1] >> 4
        assert ins[0] & 15 == 15 and regs[s] is not None
        assert regs[d] is not None or ins[0] == 0xbf
        # The single-step reference uses r0 and r1 as the input pair.
        regs[d] = bpf_step(ins[:1] + b"\x10" + ins[2:], regs[d] or 0, regs[s], 0)["d0"]
    return regs[0]


def compile_leaf(root, ir, valid=True):
    bc = root / "leaf.bc"
    sp.run(["llvm-as", "-o", bc], input=ir, text=True, check=True)
    result = sp.run(["build/llvm-leaf", bc], capture_output=True)
    if not valid:
        assert result.returncode and not result.stdout
        return
    result.check_returncode()
    assert result.stdout == sp.check_output(["build/llvm-leaf", bc])
    return result.stdout


def main(root):
    rng = random.Random(100)
    ops = "add sub mul and or xor shl lshr ashr".split()
    codes, source = [], []
    for j, op in enumerate(ops):
        # Keep both operands live, constrain shifts to the LLVM defined domain,
        # and use the same register twice in the final multiply.
        ir = f"""define i64 @f{j}(i64 %a, i64 %b) {{
          %k = and i64 %a, %b
          %x = {op} i64 %b, %a
          %y = sub i64 %x, %a
          %z = xor i64 %k, %y
          %r = mul i64 %z, %z
          ret i64 %r
        }}"""
        codes.append(compile_leaf(root, ir))
        source.append(ir)
    so = root / "ref.so"
    sp.run(["clang", "-O2", "-shared", "-fPIC", "-xir", "-", "-o", so],
           input="\n".join(source), text=True, check=True)
    ref = ctypes.CDLL(str(so))
    for j, code in enumerate(codes):
        f = getattr(ref, f"f{j}")
        f.restype = ctypes.c_uint64
        f.argtypes = [ctypes.c_uint64, ctypes.c_uint64]
        for i in range(1024):
            a = i % 64 if j >= 6 else rng.getrandbits(64)
            b = [0, MASK, 1 << 63][i] if i < 3 else rng.getrandbits(64)
            assert execute(code, a, b) == f(a, b)
    for body in ("add i64 %a, 7", "udiv i64 %a, %b"):
        compile_leaf(root, f"define i64 @bad(i64 %a,i64 %b) {{ %r = {body} ret i64 %r }}", False)
    # Two still-live inputs need a copy when all six homes are occupied.
    compile_leaf(root, """define i64 @pressure(i64 %a, i64 %b, i64 %c, i64 %d, i64 %e) {
      %t = add i64 %a, %b
      %u = sub i64 %a, %b
      %v = xor i64 %a, %c
      %w = xor i64 %b, %d
      %r = xor i64 %t, %e
      ret i64 %r
    }""", False)
    bc = root / "source.bc"
    source = """unsigned long long mix(unsigned long long x, unsigned long long y) {
        return (x ^ y) * (x - y);
    }"""
    sp.run(["clang", "-O2", "-emit-llvm", "-xc", "-c", "-", "-o", bc],
           input=source, text=True, check=True)
    code = sp.check_output(["build/llvm-leaf", bc])
    for _ in range(1024):
        a, b = rng.getrandbits(64), rng.getrandbits(64)
        assert execute(code, a, b) == ((a ^ b) * (a - b)) & MASK
    print("C mix:", len(code), "bytes, 1024 results")
    print(len(codes) * 1024, "eBPF results matched Clang")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp))
