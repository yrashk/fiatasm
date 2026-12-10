#!/usr/bin/env python3
"""Verify lib/spirv.fi (Track B1 gate):
1. Byte identity between self-hosted Fiat and fiat0 across all SPIR-V kernels.
2. Header & word-stream structure (magic 0x07230203, version 1.3, bound).
3. Khronos spirv-val (--target-env vulkan1.1) and spirv-dis oracle verification
   when SPIRV-Tools is installed.
4. Negative operand / CFG / type / access rejection tests on both assemblers.
"""
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
FIAT0 = ROOT / "build/fiat0"
HOST = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "build/fiat-x64"
if not HOST.is_absolute():
    HOST = ROOT / HOST
SPIRV_VAL = shutil.which("spirv-val")
SPIRV_DIS = shutil.which("spirv-dis")


def run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"failed ({p.returncode}): {cmd}\nstdout:\n{p.stdout}\nstderr:\n{p.stderr}")
    return p.stdout


def assemble_and_check(src, out):
    run([str(HOST), str(src), str(out)])
    b_self = out.read_bytes()
    if FIAT0.exists():
        seed = out.with_suffix(".seed.spv")
        run([str(FIAT0), str(src), str(seed)])
        assert b_self == seed.read_bytes(), f"byte mismatch {HOST} vs fiat0 for {src}"
    assert len(b_self) >= 20 and len(b_self) % 4 == 0
    magic, version, gen, bound, schema = struct.unpack_from("<5I", b_self, 0)
    assert (magic, version, gen, schema) == (0x07230203, 0x00010300, 0, 0), (magic, version, gen, schema)
    assert bound >= 20
    if SPIRV_VAL:
        run([SPIRV_VAL, "--target-env", "vulkan1.1", str(out)])
    return b_self


def check_all_ops(tmp):
    src = tmp / "all_ops.fi"
    src.write_text(f'''include "{ROOT}/lib/spirv.fi"
spv.kernel "all_ops"
    spv.buffer ub, spv.u32, spv.read_write
    spv.buffer fb, spv.f32, spv.read_write
spv.constants
    spv.const.u32 c1, 1
    spv.const.u32 c2, 2
    spv.const.f32 f1, 0x3f800000
    spv.const.f32 f2, 0x40000000
spv.body
    spv.load u0, ub, spv.tid
    spv.iadd u1, u0, c1
    spv.isub u2, u1, c1
    spv.imul u3, u2, c2
    spv.udiv u4, u3, c2
    spv.umod u5, u4, c2
    spv.ieq  b0, u5, c1
    spv.ine  b1, u5, c1
    spv.ugt  b2, u5, c1
    spv.uge  b3, u5, c1
    spv.ult  b4, u5, c1
    spv.ule  b5, u5, c1
    spv.select u6, b0, u1, u2
    spv.select u7, b1, u6, u3
    spv.select u8, b2, u7, u4
    spv.select u9, b3, u8, u5
    spv.select u10, b4, u9, c1
    spv.select u11, b5, u10, c2
    spv.store ub, spv.tid, u11

    spv.load f0, fb, spv.tid
    spv.fadd fa, f0, f1
    spv.fsub fb1, fa, f1
    spv.fmul fc, fb1, f2
    spv.fdiv fd, fc, f2
    spv.select fe, b0, fd, f1
    spv.store fb, spv.tid, fe
    spv.ret
spv.finish
''')
    out = tmp / "all_ops.spv"
    assemble_and_check(src, out)
    if SPIRV_DIS:
        dis = run([SPIRV_DIS, str(out)])
        for op in (
            "OpIAdd", "OpISub", "OpIMul", "OpUDiv", "OpUMod",
            "OpFAdd", "OpFSub", "OpFMul", "OpFDiv",
            "OpIEqual", "OpINotEqual", "OpUGreaterThan", "OpUGreaterThanEqual",
            "OpULessThan", "OpULessThanEqual", "OpSelect",
        ):
            assert op in dis, f"missing {op} in spirv-dis output"


def check_rejections(tmp):
    base = f'''include "{ROOT}/lib/spirv.fi"
spv.kernel "bad"
    spv.buffer r, spv.u32, spv.read
    spv.buffer w, spv.u32, spv.write
    spv.buffer f, spv.f32, spv.read
spv.constants
    spv.const.u32 c0, 0
    spv.const.u32 c1, 1
    spv.const.f32 f0, 0
spv.body
    spv.load v, r, spv.tid
    spv.br hdr
spv.label hdr
    spv.phi k, spv.u32, c0, spv.entry, k_next, hdr
    spv.iadd k_next, k, c1
    spv.ult cond, k_next, c1
    spv.cbr cond, hdr, done
spv.label done
    spv.store w, spv.tid, k_next
    spv.ret
spv.finish
'''
    cases = [
        ("spv.load v, r, spv.tid", "spv.load v, w, spv.tid"),                # load write-only
        ("spv.store w, spv.tid, k_next", "spv.store r, spv.tid, k_next"),    # store read-only
        ("spv.iadd k_next, k, c1", "spv.fadd k_next, k, c1"),                # type mismatch
        ("spv.br hdr", ""),                                                   # label without terminator
        ("spv.br hdr", "spv.phi bad, spv.u32, c0, spv.entry, c1, hdr\n    spv.br hdr"),  # phi in entry
        ("spv.iadd k_next, k, c1", "spv.iadd k_next, k, c1\n    spv.phi late, spv.u32, c0, spv.entry, k_next, hdr"),  # late phi
        ("spv.phi k, spv.u32, c0, spv.entry, k_next, hdr", "spv.phi k, spv.u32, f0, spv.entry, k_next, hdr"),  # phi type mismatch
        ("spv.phi k, spv.u32, c0, spv.entry, k_next, hdr", "spv.phi k, spv.u32, c0, spv.entry, k_next, spv.entry"),  # dup phi block
        ("spv.cbr cond, hdr, done", "spv.cbr k_next, hdr, done"),            # non-bool cbr
        ("spv.br hdr", "spv.br 999"),                                        # invalid label
        ("spv.ret", ""),                                                      # missing terminator
        ("spv.ret", "spv.ret\n    spv.ret"),                                 # op after terminator
    ]
    for i, (old, new) in enumerate(cases):
        s = tmp / f"bad_{i}.fi"
        s.write_text(base.replace(old, new, 1))
        for asm in (HOST, FIAT0):
            if not asm.exists():
                continue
            p = subprocess.run([str(asm), str(s), str(tmp / "bad.spv")], capture_output=True)
            assert p.returncode != 0 and b"assert" in p.stderr, (i, asm, p.stderr)


def main():
    with tempfile.TemporaryDirectory(prefix="fiat-spirv-") as d:
        tmp = Path(d)
        for k in ("axpy", "matmul_4x4", "matmul"):
            assemble_and_check(ROOT / f"examples/tensor/{k}-spirv.fi", tmp / f"{k}.spv")
        check_all_ops(tmp)
        check_rejections(tmp)
    oracle = "spirv-val vulkan1.1 + spirv-dis" if (SPIRV_VAL and SPIRV_DIS) else "structural"
    print(f"SPIR-V: checked 4 modules (incl. structured CFG/phi matmul), 12 rejections, byte identity ({oracle})")


if __name__ == "__main__":
    main()
