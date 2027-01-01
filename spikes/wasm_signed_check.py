#!/usr/bin/env python3
"""Check signed division, remainder and narrow sign extension against Node."""

import json
from pathlib import Path
import random
import shutil
import struct
import subprocess
import tempfile

from wasm_bits_check import assemble
from wasm_compile import ROOT, decode_wasm_module, load_wasm_opcode_table


def vectors(width):
    sign = 1 << (width - 1)
    edges = (-sign, 1 - sign, -17, -2, -1, 0, 1, 2, 17, sign - 1)
    for a in edges:
        for b in edges:
            yield a, b
    for bits in (8, 16, 32):
        for boundary in (1 << (bits - 1), 1 << bits):
            for n in range(boundary - 1, boundary + 2):
                yield n, -7
                yield -n, 7
    rng = random.Random(width)
    for _ in range(128):
        yield rng.randrange(-sign, sign), rng.randrange(-sign, sign)


def module(ty, ops):
    lines = [f'include "{ROOT}/lib/wasm-mod.fi"', 'wasm.module',
             'wasm.types', f'wasm.sig21 {ty}, {ty}, {ty}', 'wasm.types_end',
             'wasm.funcs', *['wasm.func 0'] * len(ops), 'wasm.funcs_end',
             'wasm.exports']
    lines.extend(f'wasm.export_func "{op}", {i}' for i, op in enumerate(ops))
    lines.extend(['wasm.exports_end', 'wasm.codes'])
    for op in ops:
        lines.extend(['wasm.body0', 'local.get 0'])
        if op in ('div_s', 'rem_s'):
            lines.append('local.get 1')
        lines.extend([f'{ty}.{op}', 'wasm.body_end'])
    return '\n'.join(lines + ['wasm.codes_end', 'wasm.endmodule', ''])


NODE = """
const fs = require("fs");
const wasm = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const functions = new WebAssembly.Instance(wasm).exports;
const width = Number(process.argv[2]);
for (const pair of JSON.parse(fs.readFileSync(0, "utf8"))) {
    const args = pair.map(width === 64 ? BigInt : Number);
    for (const name of process.argv.slice(3)) {
        try {
            const n = functions[name](...args);
            console.log("0 " + BigInt.asUintN(width, BigInt(n)));
        } catch (e) {
            if (!(e instanceof WebAssembly.RuntimeError)) throw e;
            if (/by zero/.test(e.message)) console.log("12 0");
            else if (/overflow|unrepresentable/.test(e.message)) console.log("13 0");
            else throw e;
        }
    }
}
"""


def native(arch, ty, body, cases):
    # Run one operation per ELF. Trap handlers produce distinct status words,
    # reset the private operand stack and continue with the next input.
    lines = [f'; Signed {ty} tests. Linux entry, no return. s1 reads pairs, s2 writes results.',
             *(f'include "{ROOT}/lib/{lib}.fi"' for lib in
               ('std', f'lira-{arch}', 'elf', 'wasm-on-lira')),
             'wl.init', f'wl.local 0, {ty}', f'wl.local 1, {ty}',
             'start:', 'lea s1, pairs', 'lea s2, results', 'again:',
             'lea s0, slots', *body, f'wl.pop_ty {ty}', 'ld r0, [s0 + -8]',
             'set r1, 0', 'jmp record',
             'wasm.trap_div0:', 'set r1, 12', 'jmp trapped',
             'wasm.trap_overflow:', 'set r1, 13', 'trapped:', 'set r0, 0',
             'record:', 'st [s2 + 0], r1', 'st [s2 + 8], r0',
             'add s2, 16', 'add s1, 16', 'lea r0, pairs_end', 'jne s1, r0, again',
             'set r0, 1', 'lea r1, results', f'set r2, {16 * len(cases)}',
             'call write_results', 'set r0, 0', 'sys.exit',
             'write_results:', 'sys.write', 'align 8', 'pairs:']
    lines.extend(f'emit 8, {a}, {b}' for a, b in cases)
    lines.extend(['pairs_end:', 'image_end:', 'slots:', 'fill 16',
                  'results:', f'fill {16 * len(cases)}', 'bss_end:', ''])
    return '\n'.join(lines)


def check(directory, width):
    ty = f'i{width}'
    ops = ['div_s', 'rem_s', 'extend8_s', 'extend16_s']
    if width == 64:
        ops.append('extend32_s')
    mask = (1 << width) - 1
    cases = [(a & mask, b & mask) for a, b in vectors(width)]
    wasm = directory / 'signed.wasm'
    assemble(wasm, module(ty, ops))
    mod = decode_wasm_module(wasm.read_bytes(), load_wasm_opcode_table())
    inputs = json.dumps([[str(x), str(n)] for x, n in cases])
    out = subprocess.check_output(['node', '-e', NODE, wasm, str(width), *ops],
                                  input=inputs, text=True)
    expected = [tuple(map(int, line.split())) for line in out.splitlines()]
    assert len(expected) == len(cases) * len(ops)
    for arch, runner in [('x64', ''), ('a64', 'qemu-aarch64'), ('rv64', 'qemu-riscv64')]:
        if runner and not shutil.which(runner):
            print(f'{arch} skipped ({runner} missing)')
            continue
        for i, op in enumerate(ops):
            _, body = mod['codes'][mod['exports'][op]]
            elf = directory / f'signed-{arch}'
            assemble(elf, native(arch, ty, body, cases))
            elf.chmod(0o755)
            data = subprocess.check_output(([runner] if runner else []) + [elf], timeout=10)
            assert len(data) == 16 * len(cases)
            actual = struct.iter_unpack('<QQ', data)
            for args, want, got in zip(cases, expected[i::len(ops)], actual):
                assert got == want, f'{arch} {ty}.{op}{args}: {got} != {want}'
        print(f'{arch} {ty}: {len(expected)} results and trap codes match Node')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        for width in (32, 64):
            check(Path(tmp), width)
