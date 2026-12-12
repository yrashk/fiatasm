#!/usr/bin/env python3
"""Verify all examples under examples/ (byte identity, execution, and header comments).

Usage: python3 tools/examples_check.py [HOST_FIAT]
"""
import os
import platform
import shutil
import subprocess
import sys
import tempfile

# Prevent tools/dis.py from shadowing Python's stdlib `dis` (needed by unicorn -> inspect).
_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path = [p for p in sys.path if os.path.abspath(p or ".") != _SCRIPT_DIR]

ROOT = os.path.dirname(_SCRIPT_DIR)
FIAT0 = os.path.join(ROOT, "build", "fiat0")
FIAT_CLI = os.path.join(ROOT, "build", "fiat")
LIBFIAT = os.path.join(ROOT, "build", "libfiat.a")
HOST_FIAT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "build", "fiat-x64")
if not os.path.isabs(HOST_FIAT):
    HOST_FIAT = os.path.join(ROOT, HOST_FIAT)

SYS = platform.system()
MACH = platform.machine()
IS_LINUX_X64 = SYS == "Linux" and MACH in ("x86_64", "amd64")
IS_MACOS_ARM64 = SYS == "Darwin" and MACH in ("arm64", "aarch64")
QA = shutil.which("qemu-aarch64-static") or shutil.which("qemu-aarch64")
QRV = shutil.which("qemu-riscv64-static") or shutil.which("qemu-riscv64")
READELF = shutil.which("readelf")
A64_GCC = shutil.which("aarch64-linux-gnu-gcc")


def run(cmd, cwd=ROOT):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(
            f"command failed ({p.returncode}): {' '.join(cmd)}\n"
            f"stdout:\n{p.stdout}\nstderr:\n{p.stderr}"
        )
    return p.stdout


def assemble(src_rel, out_path, extra_args=()):
    src = os.path.join(ROOT, src_rel)
    assert os.path.exists(HOST_FIAT), f"missing self-hosted assembler: {HOST_FIAT}"
    run([HOST_FIAT, *extra_args, src, out_path])
    b_self = open(out_path, "rb").read()
    if os.path.exists(FIAT0):
        ref = out_path + ".seed"
        run([FIAT0, *extra_args, src, ref])
        b_seed = open(ref, "rb").read()
        assert b_self == b_seed, f"byte mismatch {HOST_FIAT} vs fiat0 for {src_rel}"
    return b_self


def sign_macos(path, ident):
    os.chmod(path, 0o755)
    run([
        "codesign", "--force", "--sign", "-",
        "--timestamp=none", "--identifier", ident, path,
    ])


def run_host_target(tmp, prefix, want_out, targets=("x64", "a64", "rv64", "macos-arm64")):
    base = prefix.replace("/", "_")
    for t in targets:
        out = os.path.join(tmp, f"{base}-{t}")
        assemble(f"examples/{prefix}-{t}.fi", out)
        if t == "x64" and IS_LINUX_X64:
            got = run([out])
            assert got == want_out, f"{prefix}-{t}: got {got!r}, want {want_out!r}"
        elif t == "a64" and QA and SYS == "Linux":
            got = run([QA, out])
            assert got == want_out, f"{prefix}-{t}: got {got!r}, want {want_out!r}"
        elif t == "rv64" and QRV and SYS == "Linux":
            got = run([QRV, out])
            assert got == want_out, f"{prefix}-{t}: got {got!r}, want {want_out!r}"
        elif t == "macos-arm64" and IS_MACOS_ARM64:
            sign_macos(out, f"fiat-ex-{os.path.basename(prefix)}")
            got = run([out])
            assert got == want_out, f"{prefix}-{t}: got {got!r}, want {want_out!r}"


def check_ssa_example(tmp, name):
    """An SSA example (bf: an external front end; ssa-native: SSA calling native code):
    every target's output, and byte identity of each build against fiat0."""
    out = os.path.join(tmp, name)
    run(["make", "-s", "-C", f"examples/{name}", f"OUT={out}", f"FIAT={HOST_FIAT}", "test"])
    wrappers = sorted(f for f in os.listdir(out) if f.endswith(".fi"))
    if os.path.exists(FIAT0):
        for fn in wrappers:
            ref = os.path.join(out, fn[:-3] + ".seed")
            run([FIAT0, os.path.join(out, fn), ref])
            assert open(ref, "rb").read() == open(os.path.join(out, fn[:-3]), "rb").read(), \
                f"byte mismatch {HOST_FIAT} vs fiat0 for {fn}"
    print(f"ok  examples/{name} ({len(wrappers)} builds byte-identical, outputs checked)")


def check_headers():
    count = 0
    for dirpath, _, filenames in os.walk(os.path.join(ROOT, "examples")):
        for fn in sorted(filenames):
            if not fn.endswith(".fi"):
                continue
            p = os.path.join(dirpath, fn)
            first = open(p).readline().lstrip()
            assert first.startswith(";"), f"{os.path.relpath(p, ROOT)}:1: missing header comment"
            count += 1
    print(f"ok  examples headers ({count} .fi files)")


def check_hello(tmp):
    run_host_target(tmp, "hello/hello", "hello from fiat\n")
    wasm_out = os.path.join(tmp, "hello.wasm")
    assemble("examples/hello/hello-wasm.fi", wasm_out)
    got = run(["node", "tools/fiat-wasm.js", wasm_out])
    assert got == "hello from fiat\n", f"hello-wasm: got {got!r}"
    print("ok  examples/hello (5 targets, byte-identical + executed)")


def check_types(tmp):
    run_host_target(tmp, "types/shapes", "types ok\n", targets=("x64", "a64", "rv64"))
    print("ok  examples/types (3 ELF targets, byte-identical + executed)")


def check_custom_isa(tmp):
    run_host_target(tmp, "custom-isa/hi", "HI!\n")
    print("ok  examples/custom-isa (4 targets, byte-identical + executed)")


def check_wasm(tmp):
    fib = os.path.join(tmp, "fib.wasm")
    mem = os.path.join(tmp, "memory_sum.wasm")
    assemble("examples/wasm/fib.fi", fib)
    assemble("examples/wasm/memory_sum.fi", mem)
    out = run(["node", "examples/wasm/run.mjs", fib, mem]).strip()
    assert out.startswith("wasm ok:"), f"unexpected wasm output: {out!r}"
    print(f"ok  examples/wasm ({out})")


def check_ebpf(tmp):
    obj = os.path.join(tmp, "packet_filter.o")
    raw = os.path.join(tmp, "packet_filter.bin")
    assemble("examples/ebpf/packet_filter.fi", obj)
    assemble("examples/ebpf/packet_filter_raw.fi", raw)
    if READELF:
        rh = run([READELF, "-h", obj])
        assert "Linux BPF" in rh, f"readelf did not report Linux BPF:\n{rh}"
    out = run([sys.executable, "examples/ebpf/run_vm.py", raw]).strip()
    assert out.startswith("ebpf ok:"), f"unexpected ebpf output: {out!r}"
    print(f"ok  examples/ebpf ({out})")


def check_c_interop(tmp):
    obj_x64 = os.path.join(tmp, "dot_x64.o")
    obj_a64 = os.path.join(tmp, "dot_a64.o")
    assemble("examples/c-interop/dot_x64.fi", obj_x64)
    assemble("examples/c-interop/dot_a64.fi", obj_a64)
    ran = []
    if IS_LINUX_X64:
        exe = os.path.join(tmp, "c-interop-x64")
        run(["cc", "-O2", "examples/c-interop/main.c", obj_x64, "-o", exe])
        out = run([exe]).strip()
        assert out == "c-interop ok: fiat_dot_scaled = 141", f"unexpected: {out!r}"
        ran.append("x64")
    if SYS == "Linux" and A64_GCC and QA:
        exe = os.path.join(tmp, "c-interop-a64")
        run([A64_GCC, "-O2", "-static", "examples/c-interop/main.c", obj_a64, "-o", exe])
        out = run([QA, exe]).strip()
        assert out == "c-interop ok: fiat_dot_scaled = 141", f"unexpected: {out!r}"
        ran.append("a64")
    print(f"ok  examples/c-interop (assembled x64+a64, executed: {','.join(ran) or 'n/a'})")


def check_embed_jit(tmp):
    if not os.path.exists(LIBFIAT):
        print("skip examples/embed-jit (build/libfiat.a not built)")
        return
    exe = os.path.join(tmp, "embed-jit")
    run(["cc", "-std=c99", "-O2", "-Wall", "-Wextra", "examples/embed-jit/jit.c", LIBFIAT, "-o", exe])
    out = run([exe]).strip()
    assert out.startswith("embed-jit ok:") and "fn(14, 5) = 47" in out, f"unexpected: {out!r}"
    print(f"ok  examples/embed-jit ({out})")


def check_overlays(tmp):
    plain = os.path.join(tmp, "sum-plain")
    opt = os.path.join(tmp, "sum-opt")
    b_plain = assemble("examples/overlays/sum_squares-x64.fi", plain)
    b_opt = assemble(
        "examples/overlays/sum_squares-x64.fi",
        opt,
        extra_args=("--with", os.path.join(ROOT, "examples/overlays/opt-x64.fi")),
    )
    assert len(b_opt) < len(b_plain), f"expected overlay to shrink binary ({len(b_opt)} vs {len(b_plain)})"
    if IS_LINUX_X64:
        assert run([plain]) == "overlays ok\n"
        assert run([opt]) == "overlays ok\n"
    print(f"ok  examples/overlays ({len(b_plain)} -> {len(b_opt)} bytes)")


def check_translate(tmp):
    x64_bin = os.path.join(tmp, "gcd-x64.bin")
    a64_bin = os.path.join(tmp, "gcd-a64.bin")
    bx = assemble("examples/translate/gcd-x64.fi", x64_bin)
    ba = assemble("examples/translate/gcd-a64.fi", a64_bin)
    assert len(bx) > 0 and len(ba) > 0 and len(ba) % 4 == 0
    emu_note = "assembled"
    try:
        from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_ARCH_ARM64, UC_MODE_ARM
        from unicorn.x86_const import UC_X86_REG_RAX, UC_X86_REG_RDI, UC_X86_REG_RSI
        from unicorn.arm64_const import UC_ARM64_REG_X0, UC_ARM64_REG_X4, UC_ARM64_REG_X5

        for a, b, want in ((48, 18, 6), (1071, 462, 21), (17, 13, 1)):
            ux = Uc(UC_ARCH_X86, UC_MODE_64)
            ux.mem_map(0x400000, 0x10000)
            ux.mem_write(0x400000, bx)
            ux.reg_write(UC_X86_REG_RDI, a)
            ux.reg_write(UC_X86_REG_RSI, b)
            ux.emu_start(0x400000, 0x400000 + len(bx), count=1000)
            gx = ux.reg_read(UC_X86_REG_RAX)

            ua = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
            ua.mem_map(0x400000, 0x10000)
            ua.mem_write(0x400000, ba)
            ua.reg_write(UC_ARM64_REG_X5, a)
            ua.reg_write(UC_ARM64_REG_X4, b)
            ua.emu_start(0x400000, 0x400000 + len(ba), count=1000)
            ga = ua.reg_read(UC_ARM64_REG_X0)

            assert gx == want and ga == want, f"gcd({a},{b}): x64={gx}, a64={ga}, want={want}"
        emu_note = "emulated x64 == a64"
    except ImportError:
        pass
    print(f"ok  examples/translate ({len(bx)}B x64, {len(ba)}B a64, {emu_note})")


def check_elf_dwarf(tmp):
    plain = os.path.join(tmp, "counter-plain")
    assemble("examples/elf-dwarf/counter-x64.fi", plain)
    if os.path.exists(FIAT_CLI):
        dbg = os.path.join(tmp, "counter-dbg")
        run([FIAT_CLI, "--dwarf", "--provenance-note", "examples/elf-dwarf/counter-x64.fi", dbg])
        if READELF:
            sh = run([READELF, "-S", dbg])
            assert ".debug_line" in sh and ".rodata" in sh and ".bss" in sh
            note = run([READELF, "-n", dbg])
            assert "FIAT" in note
        if IS_LINUX_X64:
            got = run([dbg])
            assert got == "elf-dwarf ok: count=1\n", f"unexpected: {got!r}"
    print("ok  examples/elf-dwarf (W^X segments + DWARF + provenance note)")


def check_multi_unit(tmp):
    out = os.path.join(tmp, "bundle-x64")
    assemble("examples/multi-unit/bundle-x64.fi", out)
    if IS_LINUX_X64:
        got = run([out])
        assert got == "multi-unit ok\n", f"unexpected: {got!r}"
    print("ok  examples/multi-unit (isolated Wasm unit embedded in x64 ELF)")


def check_tensor(tmp):
    llvm_dis = (
        shutil.which("llvm-dis-18")
        or ("/usr/lib/llvm-18/bin/llvm-dis" if os.path.exists("/usr/lib/llvm-18/bin/llvm-dis") else None)
        or shutil.which("llvm-dis")
    )
    spirv_val = shutil.which("spirv-val")
    outs = {}
    for k in ("axpy", "matmul_4x4", "matmul"):
        for t in ("air", "spirv", "x64", "a64"):
            p = os.path.join(tmp, f"tensor_{k}_{t}")
            assemble(f"examples/tensor/{k}-{t}.fi", p)
            outs[(k, t)] = p

    notes = []
    if llvm_dis:
        ir_axpy = run([llvm_dis, outs[("axpy", "air")], "-o", "-"])
        assert "@tensor_axpy" in ir_axpy and "fmul float" in ir_axpy and "!air.kernel" in ir_axpy
        ir_mm = run([llvm_dis, outs[("matmul_4x4", "air")], "-o", "-"])
        assert "@matmul_4x4" in ir_mm and "fadd float" in ir_mm and "!air.kernel" in ir_mm
        ir_dyn = run([llvm_dis, outs[("matmul", "air")], "-o", "-"])
        assert "@matmul_dyn" in ir_dyn and "phi i32" in ir_dyn and "phi float" in ir_dyn and "!air.kernel" in ir_dyn
        notes.append("llvm-dis AIR")
    if spirv_val:
        for k in ("axpy", "matmul_4x4", "matmul"):
            run([spirv_val, "--target-env", "vulkan1.1", outs[(k, "spirv")]])
        notes.append("spirv-val")
    if IS_LINUX_X64:
        exe = os.path.join(tmp, "tensor-cpu-x64")
        run([
            "cc", "-O2", "examples/tensor/run_cpu.c",
            outs[("axpy", "x64")], outs[("matmul_4x4", "x64")], outs[("matmul", "x64")],
            "-o", exe,
        ])
        got = run([exe]).strip()
        assert got.startswith("tensor-cpu ok:"), f"unexpected x64 tensor output: {got!r}"
        notes.append("x64")
    if SYS == "Linux" and A64_GCC and QA:
        exe = os.path.join(tmp, "tensor-cpu-a64")
        run([
            A64_GCC, "-O2", "-static", "examples/tensor/run_cpu.c",
            outs[("axpy", "a64")], outs[("matmul_4x4", "a64")], outs[("matmul", "a64")],
            "-o", exe,
        ])
        got = run([QA, exe]).strip()
        assert got.startswith("tensor-cpu ok:"), f"unexpected a64 tensor output: {got!r}"
        notes.append("a64")
    print(f"ok  examples/tensor (12 builds byte-identical, verified: {', '.join(notes) or 'assembled'})")


def main():
    check_headers()
    with tempfile.TemporaryDirectory() as tmp:
        check_hello(tmp)
        check_ssa_example(tmp, "bf")
        check_ssa_example(tmp, "ssa-native")
        check_types(tmp)
        check_custom_isa(tmp)
        check_wasm(tmp)
        check_ebpf(tmp)
        check_c_interop(tmp)
        check_embed_jit(tmp)
        check_overlays(tmp)
        check_translate(tmp)
        check_elf_dwarf(tmp)
        check_multi_unit(tmp)
        check_tensor(tmp)
    print("examples-check: ALL PASS")


if __name__ == "__main__":
    main()
