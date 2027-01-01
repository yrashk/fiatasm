#!/usr/bin/env python3
"""Compare portable integer SIMD lowering with Node on AArch64 and RV64."""

from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

from wasm_bits_check import assemble
from wasm_compile import ROOT
from wasm_simd_int_check import NODE, OPS, STRIDE, native, vectors, wasm


def portable(rows, arch):
    # Retain the same input layout, stack assertions and output layout as x64.
    # The portable fallback deliberately has no floating-point dependencies.
    _, body = native(rows).split('start:\n', 1)
    includes = [f'include "{ROOT}/lib/{lib}.fi"' for lib in
                (f'lira-{arch}', 'std', 'wasm-on-lira', 'wasm-simd-int-lira', 'elf')]
    return '\n'.join(includes + ['start:', body])


def check(directory):
    rows = list(vectors())
    module = directory / 'integer.wasm'
    assemble(module, wasm())
    expected = subprocess.check_output(['node', '-e', NODE, module, str(STRIDE)],
                                       input=b''.join(rows))
    for arch, machine in [('a64', 'aarch64'), ('rv64', 'riscv64')]:
        elf = directory / f'integer-{arch}'
        assemble(elf, portable(rows, arch))
        elf.chmod(0o755)
        qemu = shutil.which(f'qemu-{machine}') or shutil.which(f'qemu-{machine}-static')
        runner = [] if platform.machine() == machine else [qemu]
        if runner and not qemu:
            print(f'{arch} assembled only (qemu-{machine} missing)')
            continue
        actual = subprocess.check_output([*runner, elf], timeout=30)
        if len(actual) != len(expected) or len(actual) != len(rows)*STRIDE:
            raise AssertionError(f'{arch}: incorrect result count')
        offset = 0
        for op, _, result in OPS:
            size = 16 if result == 'v' else 8
            for case, inputs in enumerate(rows):
                pos = case*STRIDE + offset
                got, want = actual[pos:pos+size], expected[pos:pos+size]
                if got != want:
                    raise AssertionError(f'{arch} {op} case {case}, input {inputs.hex()}: '
                                         f'got {got.hex()}, expected {want.hex()}')
            offset += size
        print(f'{arch}: {len(OPS)} integer SIMD operations × {len(rows)} cases match Node')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
