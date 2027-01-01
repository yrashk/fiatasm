#!/usr/bin/env python3
"""Exercise the AArch64 scalar FP rules under QEMU against Node's WebAssembly."""

from pathlib import Path
import platform
import shutil
import struct
import subprocess
import tempfile

from wasm_bits_check import assemble
from wasm_fp_x64_check import BINARY, NODE, OPS, cases, native, wasm


def matches(got, want, width, op, args):
    if got == want:
        return True
    # Canonical inputs require a canonical NaN (either sign). Otherwise
    # AArch64 and Node may propagate different quiet NaN payloads.
    quiet = 0x7fc00000 if width == 32 else 0x7ff8000000000000
    if got >> width or got & quiet != quiet or want & quiet != quiet:
        return False
    src = 96 - width if op in ('demote_f64', 'promote_f32') else width
    inf = 0x7f800000 if src == 32 else 0x7ff0000000000000
    canonical = 0x7fc00000 if src == 32 else 0x7ff8000000000000
    for arg in args[:2 if op in BINARY else 1]:
        magnitude = arg & ((1 << (src - 1)) - 1)
        if magnitude > inf and magnitude != canonical:
            return True
    return got & ((1 << (width - 1)) - 1) == quiet


def check(directory):
    pairs = list(cases())
    for nans in ((0x7fc00000, 0x7fc00001, 0xff800002),
                 (0x7ff8000000000000, 0x7ff8000000000001, 0xfff0000000000002)):
        pairs.extend((x, y) for x in nans for y in nans if x != y)
    module, elf = directory / 'float.wasm', directory / 'float-a64'
    assemble(elf, native(pairs, "a64"))
    elf.chmod(0o755)
    qemu = shutil.which('qemu-aarch64') or shutil.which('qemu-aarch64-static')
    runner = [] if platform.machine() == 'aarch64' else [qemu]
    if runner and not qemu:
        print('a64 assembled only (qemu-aarch64 missing)')
        return
    assemble(module, wasm())
    inputs = b''.join(struct.pack('<QQ', *pair) for pair in pairs)
    expected = subprocess.check_output(['node', '-e', NODE, module], input=inputs)
    actual = subprocess.check_output([*runner, elf], timeout=15)
    if len(actual) != len(expected) or len(actual) != len(pairs)*len(OPS)*8:
        raise AssertionError('incorrect result count')
    for i, ((got,), (want,)) in enumerate(zip(struct.iter_unpack('<Q', actual),
                                             struct.iter_unpack('<Q', expected))):
        case, op = divmod(i, len(OPS))
        if not matches(got, want, *OPS[op], pairs[case]):
            raise AssertionError(f'{OPS[op]} {pairs[case]}: got {got:#x}, expected {want:#x}')
    print(f'a64: {len(OPS)} scalar FP rules × {len(pairs)} input pairs match Node')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
