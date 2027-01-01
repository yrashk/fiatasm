#!/usr/bin/env python3
"""Compare all 52 SIMD floating-point rules with Node and optional Core 2.0 vectors.

Run on Linux with Node, x86-64 SSE4.1 and QEMU user-mode for foreign targets.

    make build/fiat0
    python3 spikes/wasm_simd_fp_check.py --arch x64
    python3 spikes/wasm_simd_fp_check.py --arch a64
    python3 spikes/wasm_simd_fp_check.py --arch rv64

For all three and the pinned direct-operation assertions, prepare the converted
suite per docs/WASM.md, then run

    python3 spikes/wasm_simd_fp_check.py --suite build/wasm-suite

The direct assertions cover exports named after single instructions. Run
make wasm-core-check for full scripts, including compositions and traps.
"""

import argparse
import json
from pathlib import Path
import platform
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile

from wasm_bits_check import assemble
from wasm_compile import ROOT

sys.path.insert(0, str(Path(ROOT) / 'tests'))
from wasm_state import matches, words
from wasm_suite import inventory


MACHINES = {'x64': 'x86_64', 'a64': 'aarch64', 'rv64': 'riscv64'}
TABLE = (Path(ROOT) / 'tools/fm/wasm_ops.h').read_text()
PATTERN = r'\{"((?:f32x4\.|f64x2\.|i32x4\.trunc_sat_f)[^"]+)", W_NONE, "(vv?)", "v"'
OPS = {name: len(args) for name, args in re.findall(PATTERN, TABLE)}
STRIDE = 16 * len(OPS)


def samples():
    rng = random.Random(278)
    for _ in range(2000):
        yield rng.randbytes(32)
    # Probe both neighbors of rounding and saturation thresholds.
    for width, fmt in [(32, 'f'), (64, 'd')]:
        for value in (0., -0., 1., -1., 2**31-1, 2**31, 2**31+0.9, 2**32-1,
                      2**32, float('inf'), float('-inf'), float('nan')):
            for sign in (-1, 1):
                base = int.from_bytes(struct.pack('<' + fmt, sign*value), 'little')
                for delta in (-1, 0, 1):
                    bits = (base + delta) % (1 << width)
                    yield bits.to_bytes(width//8, 'little') * (128//width) + rng.randbytes(16)


def wasm():
    lines = [f'include "{ROOT}/lib/wasm-mod.fi"', 'wasm.module', 'wasm.types',
             'wasm.sig00', 'wasm.types_end', 'wasm.funcs', 'wasm.func 0',
             'wasm.funcs_end', 'wasm.memories', 'wasm.memory 1', 'wasm.memories_end',
             'wasm.exports', 'wasm.export_mem "mem", 0', 'wasm.export_func "run", 0',
             'wasm.exports_end', 'wasm.codes', 'wasm.body0']
    for i, (op, arity) in enumerate(OPS.items()):
        lines.append('i32.const 0')
        for j in range(arity):
            lines += ['i32.const 0', f'v128.load 0, {16*j}']
        lines += [op, f'v128.store 0, {32 + 16*i}']
    return '\n'.join(lines + ['wasm.body_end', 'wasm.codes_end', 'wasm.endmodule', ''])


NODE = """
const fs = require('fs');
const wasm = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const guest = new WebAssembly.Instance(wasm).exports;
const mem = Buffer.from(guest.mem.buffer);
const input = fs.readFileSync(0), stride = Number(process.argv[2]);
const output = Buffer.alloc(input.length / 32 * stride);
for (let i = 0; i < input.length; i += 32) {
    input.copy(mem, 0, i, i+32);
    guest.run();
    mem.copy(output, i / 32 * stride, 32, 32+stride);
}
process.stdout.write(output);
"""


def native(arch):
    backend = 'wasm-simd-fp' if arch == 'x64' else 'wasm-simd-fp-lira'
    lines = [f'include "{ROOT}/lib/{lib}.fi"' for lib in
             (f'lira-{arch}', 'wasm-entry', f'wasm-fp-{arch}', 'wasm-fp', backend, 'elf')]
    # Linux returns the read count in rax on x64 and x0/a0 elsewhere.
    count = 'r6' if arch == 'x64' else 'r0'
    lines += ['start:', 'lea s1, input', 'lea s2, outputs', 'lea s3, operand',
              'lea s4, expected_end', 'again:', 'set r0, 0', 'mov r1, s1', 'set r2, 32',
              'call get', f'jeq {count}, 0, exit', f'jne {count}, 32, fail']
    for i, (op, arity) in enumerate(OPS.items()):
        lines += ['wl.init', 'mov s0, s3']
        for j in range(arity*2):
            lines += ['wl.push_ty i64', f'ld r0, [s1 + {8*j}]', f'st [s0 + {8*j}], r0']
        # Guard the word just beyond the two scratch slots. At return s0
        # must point past the result, regardless of the number of inputs.
        lines += [f'add s0, {16*arity}', 'set r2, 12345', 'st [s0 + 16], r2', op,
                  'wl.pop_ty i64', 'wl.pop_ty i64', f'assert w_sp[0] == 0, "{op}"',
                  'jne s0, s4, fail', f'ld r0, [s0 + {16*arity}]', 'jne r0, 12345, fail',
                  'ld r1, [s0 + -16]', 'ld r2, [s0 + -8]', f'st [s2 + {16*i}], r1',
                  f'st [s2 + {16*i+8}], r2']
    # Separate data from code to avoid invalidating QEMU's code cache on writes.
    lines += ['set r0, 1', 'mov r1, s2', f'set r2, {STRIDE}', 'call put', 'jmp again',
              'fail:', 'set r0, 2', 'sys.exit', 'exit:', 'set r0, 0', 'sys.exit',
              'get:', 'sys.read', 'put:', 'sys.write', 'align 4096', 'image_end:',
              'input:', 'fill 32', 'operand:', 'fill 16', 'expected_end:', 'fill 48',
              'outputs:', f'fill {STRIDE}', 'bss_end:', '']
    return '\n'.join(lines)


def runner(arch):
    machine = MACHINES[arch]
    if platform.machine() == machine:
        if arch != 'x64' or 'sse4_1' in Path('/proc/cpuinfo').read_text():
            return []
    qemu = shutil.which(f'qemu-{machine}') or shutil.which(f'qemu-{machine}-static')
    if not qemu:
        raise RuntimeError(f'install qemu-{machine} to run {arch}')
    return [qemu, '-cpu', 'max'] if arch == 'x64' else [qemu]


def equivalent(op, got, want):
    if got == want:
        return True
    # Permit different quiet NaN payloads for arithmetic only. Preserve exact
    # signs, signaling bits and payloads for abs, neg and pseudo-min/max.
    shape, kind = op.split('.')
    if kind not in ('add', 'sub', 'mul', 'div', 'sqrt', 'ceil', 'floor', 'trunc',
                    'nearest', 'max', 'min', 'promote_low_f32x4', 'demote_f64x2_zero'):
        return False
    ty, fmt = ('f32', '<4I') if shape == 'f32x4' else ('f64', '<2Q')
    nan = ty, 'nan:arithmetic'
    return all(a == b or (matches(a, nan) and matches(b, nan))
               for a, b in zip(struct.unpack(fmt, got), struct.unpack(fmt, want)))


def direct(suite):
    for path in inventory(suite):
        if not path.stem.startswith(('simd_f', 'simd_i32x4_trunc', 'simd_conversions')):
            continue
        for row in json.loads(path.read_bytes())['commands']:
            if row['type'] != 'assert_return':
                continue
            op = row['action']['field']
            if path.stem == 'simd_f32x4_cmp':
                op = 'f32x4.' + op
            args = row['action']['args']
            if op not in OPS or len(args) != OPS[op]:
                continue
            data = struct.pack(f'<{2*len(args)}Q', *words(args)).ljust(32, b'\0')
            yield op, data, tuple(words(row['expected'])), f"{path.name} line {row['line']}"


def check(directory, arch, rows, expected, assertions):
    elf = directory / arch
    assemble(elf, native(arch))
    elf.chmod(0o755)
    # A single native run evaluates all operations. Reuse rows common to
    # several scripts without omitting any assertions.
    indices = {data: i for i, data in enumerate(dict.fromkeys(rows))}
    for _, data, _, _ in assertions:
        indices.setdefault(data, len(indices))
    inputs = directory / 'inputs'
    inputs.write_bytes(b''.join(indices))
    with inputs.open('rb') as stream:
        actual = subprocess.check_output([*runner(arch), elf], stdin=stream)
    if len(actual) != len(indices)*STRIDE:
        raise AssertionError(f'{arch} returned an incorrect byte count')
    offsets = {op: i*16 for i, op in enumerate(OPS)}
    for i, data in enumerate(rows):
        for op, offset in offsets.items():
            pos = indices[data]*STRIDE + offset
            ref = i*STRIDE + offset
            got, want = actual[pos:pos+16], expected[ref:ref+16]
            if not equivalent(op, got, want):
                raise AssertionError(f'{arch} {op} input {data.hex()} got {got.hex()}, Node {want.hex()}')
    print(f'{arch} matched Node for {len(OPS)} operations × {len(rows)} inputs', flush=True)
    for op, data, want, location in assertions:
        pos = indices[data]*STRIDE + offsets[op]
        got = struct.unpack_from('<QQ', actual, pos)
        if len(want) != 2 or not all(matches(a, b) for a, b in zip(got, want)):
            raise AssertionError(f'{arch} {op} {location} got {got}, expected {want}')
    if assertions:
        print(f'{arch} passed {len(assertions)} direct Core 2.0 assertions', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--arch', choices=MACHINES, help='default runs all three architectures')
    parser.add_argument('--suite', type=Path, help='converted Core 2.0 suite')
    args = parser.parse_args()
    if len(OPS) != 52:
        raise AssertionError(f'expected 52 SIMD FP rules, found {len(OPS)}')
    assertions = list(direct(args.suite)) if args.suite else []
    if args.suite and len(assertions) != 18697:
        raise AssertionError(f'expected 18697 direct assertions, found {len(assertions)}')
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        module = directory / 'reference.wasm'
        assemble(module, wasm())
        rows = list(samples())
        expected = subprocess.check_output(['node', '-e', NODE, module, str(STRIDE)],
                                           input=b''.join(rows))
        if len(expected) != len(rows)*STRIDE:
            raise AssertionError('Node returned an incorrect byte count')
        for arch in ([args.arch] if args.arch else MACHINES):
            check(directory, arch, rows, expected, assertions)


if __name__ == '__main__':
    main()
