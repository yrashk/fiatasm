#!/usr/bin/env python3
"""Compare x64 scalar Wasm floating-point rules with Node through integer bits."""

from pathlib import Path
import random
import shutil
import struct
import subprocess
import tempfile

from wasm_bits_check import assemble
from wasm_compile import ROOT


BINARY = ('add', 'sub', 'mul', 'div', 'eq', 'ne', 'lt', 'gt', 'le', 'ge')
UNARY = ('sqrt', 'ceil', 'floor', 'trunc', 'nearest')
OPS = [(width, op) for width in (32, 64) for op in BINARY + UNARY]
OPS += [(32, 'demote_f64'), (64, 'promote_f32')]


def cases():
    # Include both NaN signs, signalling payloads, subnormals, overflow and
    # half-way cases for integer rounding and narrowing to binary32.
    edges = [0, 1, 0x007fffff, 0x00800000, 0x7f7fffff, 0x7f800000, 0x7fc00000,
             0x7fa00001, 0x7fc01234, 0x000fffffffffffff, 0x0010000000000000,
             0x7fefffffffffffff, 0x7ff0000000000000, 0x7ff8000000000000,
             0x7ff0000000000001, 0x7ff8123456789abc]
    edges += [x | (1 << (31 if x < 2**32 else 63)) for x in edges] + [1 << 63]
    for x in (0.5, 1.0, 1.5, 2.5, 3.0, 4.0, 2**23, 2**52, 2**-150, 1 + 2**-24):
        for value in (x, -x):
            edges.append(int.from_bytes(struct.pack('<f', value), 'little'))
            edges.append(int.from_bytes(struct.pack('<d', value), 'little'))
    for x in edges:
        yield x, x
        yield x, 0
        yield 0, x
        yield x, 0x3ff000003f800000
        yield 0x3ff000003f800000, x
    rng = random.Random(106)
    for _ in range(256):
        yield rng.getrandbits(64), rng.getrandbits(64)


def wasm():
    lines = [f'include "{ROOT}/lib/wasm-mod.fi"', 'wasm.module', 'wasm.types',
             'wasm.sig21 i64, i64, i64', 'wasm.types_end', 'wasm.funcs',
             *['wasm.func 0'] * len(OPS), 'wasm.funcs_end', 'wasm.exports']
    lines += [f'wasm.export_func "op{i}", {i}' for i in range(len(OPS))]
    lines += ['wasm.exports_end', 'wasm.codes']
    for w, op in OPS:
        src = 96 - w if op in ('demote_f64', 'promote_f32') else w
        lines.append('wasm.body0')
        for arg in range(2 if op in BINARY else 1):
            lines.append(f'local.get {arg}')
            if src == 32:
                lines.append('i32.wrap_i64')
            lines.append(f'f{src}.reinterpret_i{src}')
        lines.append(f'f{w}.{op}')
        if op in ('eq', 'ne', 'lt', 'gt', 'le', 'ge'):
            lines.append('i64.extend_i32_u')
        else:
            lines.append(f'i{w}.reinterpret_f{w}')
            if w == 32:
                lines.append('i64.extend_i32_u')
        lines.append('wasm.body_end')
    return '\n'.join(lines + ['wasm.codes_end', 'wasm.endmodule', ''])


NODE = """
const fs = require('fs');
const mod = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const e = new WebAssembly.Instance(mod).exports;
const input = fs.readFileSync(0);
const n = Object.keys(e).length;
const out = Buffer.alloc(input.length / 16 * n * 8);
let p = 0;
for (let i = 0; i < input.length; i += 16) {
    const a = input.readBigUInt64LE(i), b = input.readBigUInt64LE(i + 8);
    for (let j = 0; j < n; ++j) {
        out.writeBigInt64LE(e['op'+j](a, b), p);
        p += 8;
    }
}
process.stdout.write(out);
"""


def native(pairs, arch='x64'):
    lines = [f'include "{ROOT}/lib/{lib}.fi"' for lib in
             (f'lira-{arch}', 'std', f'wasm-fp-{arch}', 'elf')]
    lines += ['start:', 'lea s0, inputs', 'again:', 'lea s1, outputs']
    for i, (width, op) in enumerate(OPS):
        lines += ['ld r0, [s0 + 0]', 'ld r1, [s0 + 8]',
                  f'wl.f{width}_{op}', f'st [s1 + {8*i}], r0']
    lines += ['set r0, 1', 'mov r1, s1', f'set r2, {8*len(OPS)}', 'call write',
              'add s0, 16', 'lea r0, end_inputs', 'jne s0, r0, again',
              'set r0, 0', 'sys.exit', 'write:', 'sys.write', 'align 8', 'inputs:']
    lines += [f'emit 8, 0x{a:x}, 0x{b:x}' for a, b in pairs]
    lines += ['end_inputs:', 'image_end:', 'outputs:', f'fill {len(OPS)*8}', 'bss_end:']
    return '\n'.join(lines + [''])


def check(directory):
    pairs = list(cases())
    module, elf = directory / 'float.wasm', directory / 'float-x64'
    assemble(module, wasm())
    inputs = b''.join(struct.pack('<QQ', *pair) for pair in pairs)
    expected = subprocess.check_output(['node', '-e', NODE, module], input=inputs)
    assemble(elf, native(pairs))
    elf.chmod(0o755)
    runner = []
    if 'sse4_1' not in Path('/proc/cpuinfo').read_text():
        if not shutil.which('qemu-x86_64'):
            print('x64 assembled only (SSE4.1 and qemu-x86_64 missing)')
            return
        runner = ['qemu-x86_64', '-cpu', 'max']
    actual = subprocess.check_output([*runner, elf], timeout=15)
    if len(actual) != len(expected) or len(actual) != len(pairs)*len(OPS)*8:
        raise AssertionError('incorrect result count')
    for i, ((got,), (want,)) in enumerate(zip(struct.iter_unpack('<Q', actual),
                                             struct.iter_unpack('<Q', expected))):
        if got != want:
            case, op = divmod(i, len(OPS))
            raise AssertionError(f'{OPS[op]} {pairs[case]}: got {got:#x}, expected {want:#x}')
    print(f'x64: {len(OPS)} scalar FP rules × {len(pairs)} input pairs match Node')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
