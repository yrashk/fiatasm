#!/usr/bin/env python3
"""Compare all x64 Wasm SIMD integer operations without immediates against Node."""

from pathlib import Path
import random
import re
import shutil
import struct
import subprocess
import tempfile

from wasm_bits_check import assemble
from wasm_compile import ROOT


def inventory():
    table = (Path(ROOT) / 'tools/fm/wasm_ops.h').read_text()
    pattern = r'\{"((?:v128|i\d+x\d+)\.[^"]+)", W_NONE, "(v[vi]*)", "([vi])"'
    for name, args, result in re.findall(pattern, table):
        if '.trunc_sat_f' not in name:
            yield name, args, result


OPS = list(inventory())
STRIDE = sum(16 if result == 'v' else 8 for _, _, result in OPS)


def vectors():
    rng = random.Random(106)
    zero = bytes(16)
    ones = bytes([255]) * 16
    order = bytes(range(16))
    for pattern in [zero, ones, order, bytes(reversed(order)), bytes([128])*16,
                    bytes([127])*16, bytes([0, 128])*8, bytes([255, 127])*8]:
        yield pattern + pattern + ones
        yield pattern + zero + order
        yield ones + pattern + zero
    # Cover all byte indices for swizzle and all word shift counts.
    for i in range(0, 256, 16):
        yield order + bytes(range(i, i+16)) + rng.randbytes(16)
    for i in range(64):
        yield rng.randbytes(16) + struct.pack('<I', i) + rng.randbytes(28)
    for _ in range(128):
        yield rng.randbytes(48)


def wasm():
    lines = [f'include "{ROOT}/lib/wasm-mod.fi"', 'wasm.module',
             'wasm.types', 'wasm.sig00', 'wasm.types_end', 'wasm.funcs',
             'wasm.func 0', 'wasm.funcs_end', 'wasm.memories', 'wasm.memory 1',
             'wasm.memories_end', 'wasm.exports', 'wasm.export_mem "mem", 0',
             'wasm.export_func "run", 0', 'wasm.exports_end', 'wasm.codes', 'wasm.body0']
    offset = 48
    for op, args, result in OPS:
        lines.append('i32.const 0')
        for index, ty in enumerate(args):
            load = 'v128.load' if ty == 'v' else 'i32.load'
            lines += ['i32.const 0', f'{load} 0, {16*index}']
        store = 'v128.store' if result == 'v' else 'i32.store'
        lines += [op, f'{store} 0, {offset}']
        offset += 16 if result == 'v' else 8
    return '\n'.join(lines + ['wasm.body_end', 'wasm.codes_end', 'wasm.endmodule', ''])


NODE = """
const fs = require('fs');
const mod = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const e = new WebAssembly.Instance(mod).exports;
const data = fs.readFileSync(0);
const stride = Number(process.argv[2]);
const mem = Buffer.from(e.mem.buffer);
for (let i = 0; i < data.length; i += 48) {
    data.copy(mem, 0, i, i+48);
    e.run();
    process.stdout.write(Buffer.from(mem.subarray(48, 48+stride)));
}
"""


def native(rows):
    # s0 advances over the results. The next operation reuses scratch slots.
    lines = [f'include "{ROOT}/lib/{lib}.fi"' for lib in
             ('lira-x64', 'std', 'wasm-on-lira', 'wasm-fp-x64', 'wasm-simd-int', 'elf')]
    lines += ['start:', 'lea s1, inputs', 'again:', 'lea s0, results']
    for op, args, result in OPS:
        lines.append('wl.init')
        for index, ty in enumerate(args):
            for j in range(2 if ty == 'v' else 1):
                offset = 16*index + j*8
                load, arg = ('ld', 'i64') if ty == 'v' else ('ld4', 'i32')
                lines += [f'{load} r0, [s1 + {offset}]', 'st [s0 + 0], r0',
                          'add s0, 8', f'wl.push_ty {arg}']
        lines.append(op)
        lines += ['wl.pop_ty i64'] * 2 if result == 'v' else ['wl.pop_ty i32']
        lines.append(f'assert w_sp[0] == 0, "wrong stack effect for {op}"')
    lines += ['set r0, 1', 'lea r1, results', f'set r2, {STRIDE}', 'call write',
              'add s1, 48', 'lea r0, end_inputs', 'jne s1, r0, again',
              'set r0, 0', 'sys.exit', 'write:', 'sys.write', 'align 8', 'inputs:']
    for row in rows:
        lines.append('emit 8, ' + ', '.join(hex(v) for v in struct.unpack('<6Q', row)))
    return '\n'.join(lines + ['end_inputs:', 'image_end:', 'results:',
                              f'fill {STRIDE+48}', 'bss_end:', ''])


def check(directory):
    rows = list(vectors())
    module, elf = directory / 'integer.wasm', directory / 'integer-x64'
    assemble(module, wasm())
    expected = subprocess.check_output(['node', '-e', NODE, module, str(STRIDE)],
                                       input=b''.join(rows))
    assemble(elf, native(rows))
    elf.chmod(0o755)
    runner = []
    if 'sse4_2' not in Path('/proc/cpuinfo').read_text():
        if not shutil.which('qemu-x86_64'):
            print('x64 assembled only (SSE4.2 and qemu-x86_64 missing)')
            return
        runner = ['qemu-x86_64', '-cpu', 'max']
    actual = subprocess.check_output([*runner, elf], timeout=15)
    if len(actual) != len(expected) or len(actual) != len(rows)*STRIDE:
        raise AssertionError('incorrect result count')
    offset = 0
    for op, _, result in OPS:
        size = 16 if result == 'v' else 8
        for case, inputs in enumerate(rows):
            pos = case*STRIDE + offset
            got, want = actual[pos:pos+size], expected[pos:pos+size]
            if got != want:
                raise AssertionError(f'{op} case {case}, input {inputs.hex()}: '
                                     f'got {got.hex()}, expected {want.hex()}')
        offset += size
    print(f'x64: {len(OPS)} integer SIMD operations × {len(rows)} cases match Node')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
