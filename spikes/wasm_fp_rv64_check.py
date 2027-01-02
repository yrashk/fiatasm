#!/usr/bin/env python3
"""Replay the x64 scalar FP vectors on RV64GC under QEMU, with frm set to RDN."""

from pathlib import Path
import platform
import shutil
import struct
import subprocess
import tempfile

from wasm_bits_check import assemble
from wasm_fp_x64_check import NODE, OPS, cases, native, wasm


def round_down(pairs):
    # Set frm to RDN before the shared harness and check it after each row.
    # Any instruction using dynamic rounding in place of RNE is observable.
    lines = native(pairs, 'rv64').splitlines()
    lines.insert(lines.index('start:') + 1, 'csrrwi x0, 2, 2')
    after = lines.index('call write') + 1
    lines[after:after] = ['csrrs r0, 2, x0', 'jne r0, 2, bad_frm']
    fail = lines.index('write:')
    lines[fail:fail] = ['bad_frm:', 'set r0, 1', 'sys.exit']
    return '\n'.join(lines + [''])


def canonical(width, bits):
    # RISC-V arithmetic returns canonical positive NaNs. The Node host can
    # preserve a sign or payload. Compare all other bits, including -0.
    quiet = 0x7fc00000 if width == 32 else 0x7ff8000000000000
    return quiet if bits & quiet == quiet else bits


def check(directory):
    pairs = list(cases())
    module, elf = directory / 'float.wasm', directory / 'float-rv64'
    assemble(module, wasm())
    data = b''.join(struct.pack('<QQ', *pair) for pair in pairs)
    expected = subprocess.check_output(['node', '-e', NODE, module], input=data)
    assemble(elf, round_down(pairs))
    elf.chmod(0o755)
    qemu = shutil.which('qemu-riscv64') or shutil.which('qemu-riscv64-static')
    runner = [] if platform.machine() == 'riscv64' else [qemu]
    if runner and not qemu:
        print('rv64 assembled only (qemu-riscv64 missing)')
        return
    actual = subprocess.check_output([*runner, elf], timeout=20)
    if len(actual) != len(expected) or len(actual) != len(pairs)*len(OPS)*8:
        raise AssertionError('incorrect result count')
    for i, ((got,), (want,)) in enumerate(zip(struct.iter_unpack('<Q', actual),
                                             struct.iter_unpack('<Q', expected))):
        case, index = divmod(i, len(OPS))
        width, op = OPS[index]
        want = canonical(width, want)
        if got != want:
            raise AssertionError(f'f{width}.{op} {pairs[case]}: got {got:#x}, expected {want:#x}')
    print(f'rv64: {len(OPS)} scalar FP rules × {len(pairs)} pairs match Node with canonical NaNs')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
