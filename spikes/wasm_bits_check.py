#!/usr/bin/env python3
"""Compare Wasm integer bit operations with Node on Linux and optionally QEMU."""

import json
from pathlib import Path
import random
import shutil
import struct
import subprocess
import tempfile

from wasm_compile import FIAT0, ROOT, decode_wasm_module, load_wasm_opcode_table


OPS = ('clz', 'ctz', 'popcnt', 'rotl', 'rotr')


def vectors(width):
    mask = (1 << width) - 1
    rng = random.Random(width)
    for x in (0, 1, mask, mask - 1, 1 << (width - 1), 0x123456789abcdef & mask):
        for n in (0, 1, width - 1, width, width + 1, mask):
            yield x, n
    for i in range(width):
        yield 1 << i, i
        yield mask ^ (1 << i), i
    for _ in range(128):
        yield rng.getrandbits(width), rng.getrandbits(width)


def assemble(path, source):
    src = path.with_suffix('.fi')
    src.write_text(source)
    subprocess.run([FIAT0, src, path], check=True)


def module(width):
    ty = f'i{width}'
    lines = [f'include "{ROOT}/lib/wasm-mod.fi"', 'wasm.module',
             'wasm.types', f'wasm.sig21 {ty}, {ty}, {ty}', 'wasm.types_end',
             'wasm.funcs', *['wasm.func 0'] * len(OPS), 'wasm.funcs_end',
             'wasm.exports']
    lines.extend(f'wasm.export_func "{op}", {i}' for i, op in enumerate(OPS))
    lines.extend(['wasm.exports_end', 'wasm.codes'])
    for op in OPS:
        lines.extend(['wasm.body0', 'local.get 0'])
        if op in ('rotl', 'rotr'):
            lines.append('local.get 1')
        lines.extend([f'{ty}.{op}', 'wasm.body_end'])
    return '\n'.join(lines + ['wasm.codes_end', 'wasm.endmodule', ''])


NODE = """
const fs = require("fs");
const wasm = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const exportsByName = new WebAssembly.Instance(wasm).exports;
const width = Number(process.argv[2]);
for (const pair of JSON.parse(fs.readFileSync(0, "utf8"))) {
    const args = pair.map(width === 64 ? BigInt : Number);
    for (const name of process.argv.slice(3)) {
        const result = exportsByName[name](...args);
        console.log(BigInt.asUintN(width, BigInt(result)).toString());
    }
}
"""


def native(arch, width, mod, cases):
    # Each iteration uses one pair as the locals frame and a separate operand
    # stack. s2 points to the next result. Bit operations use no global state.
    lines = [f'; Bit tests for i{width}. Entry from Linux. No return.',
             *(f'include "{ROOT}/lib/{lib}.fi"' for lib in
               ('std', f'lira-{arch}', 'elf', 'wasm-on-lira')),
             'wl.init', f'wl.local 0, i{width}', f'wl.local 1, i{width}',
             'start:', 'lea s0, slots', 'lea s1, pairs', 'lea s2, results',
             'again:']
    for op in OPS:
        _, body = mod['codes'][mod['exports'][op]]
        lines.extend(body)
        lines.extend([f'wl.pop_ty i{width}', 'sub s0, 8', 'ld r0, [s0 + 0]',
                      'st [s2 + 0], r0', 'add s2, 8'])
    size = len(cases) * len(OPS) * 8
    lines.extend(['add s1, 16', 'lea r0, pairs_end', 'jne s1, r0, again',
                  'set r0, 1', 'lea r1, results', f'set r2, {size}',
                  'call write_results', 'set r0, 0', 'sys.exit',
                  'write_results:', 'sys.write', 'align 8', 'pairs:'])
    lines.extend(f'emit 8, {x}, {n}' for x, n in cases)
    lines.extend(['pairs_end:', 'image_end:', 'slots:', 'fill 16',
                  'results:', f'fill {size}', 'bss_end:', ''])
    return '\n'.join(lines)


def check(directory, width):
    cases = list(vectors(width))
    wasm = directory / 'bits.wasm'
    assemble(wasm, module(width))
    mod = decode_wasm_module(wasm.read_bytes(), load_wasm_opcode_table())
    inputs = json.dumps([[str(x), str(n)] for x, n in cases])
    out = subprocess.check_output(['node', '-e', NODE, wasm, str(width), *OPS],
                                  input=inputs, text=True)
    expected = tuple(map(int, out.splitlines()))
    assert len(expected) == len(cases) * len(OPS)
    for arch, runner in [('x64', ''), ('a64', 'qemu-aarch64'), ('rv64', 'qemu-riscv64')]:
        elf = directory / f'bits-{arch}'
        assemble(elf, native(arch, width, mod, cases))
        elf.chmod(0o755)
        if runner and not shutil.which(runner):
            print(f'{arch} assembled only ({runner} missing)')
            continue
        data = subprocess.check_output(([runner] if runner else []) + [elf], timeout=10)
        actual = struct.unpack(f'<{len(expected)}Q', data)
        for i, (want, got) in enumerate(zip(expected, actual)):
            pair, op = divmod(i, len(OPS))
            assert got == want, f'{arch} i{width}.{OPS[op]}{cases[pair]}: {got} != {want}'
        print(f'{arch} i{width}: {len(expected)} results match Node')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        for width in (32, 64):
            check(Path(tmp), width)
