#!/usr/bin/env python3
"""Compare integer memory operations with Node, including bytes around writes."""

import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from wasm_bits_check import assemble
from wasm_compile import ROOT, decode_wasm_module, load_wasm_opcode_table


def operations():
    for ty, size in [('i32', 4), ('i64', 8)]:
        yield ty, 'load', size
        yield ty, 'store', size
        for n in (1, 2, 4):
            if n < size:
                yield ty, f'load{8*n}_s', n
                yield ty, f'load{8*n}_u', n
                yield ty, f'store{8*n}', n


OPS = list(operations())


def module(offset):
    lines = [f'include "{ROOT}/lib/wasm-mod.fi"', 'wasm.module', 'wasm.types',
             'wasm.sig11 i32, i32', 'wasm.sig20 i32, i32',
             'wasm.sig11 i32, i64', 'wasm.sig20 i32, i64',
             'wasm.types_end', 'wasm.funcs']
    for ty, op, _ in OPS:
        lines.append(f'wasm.func {2 * (ty == "i64") + op.startswith("store")}')
    lines += ['wasm.funcs_end', 'wasm.memories', 'wasm.memory 1', 'wasm.memories_end',
              'wasm.exports', 'wasm.export_mem "mem", 0']
    lines.extend(f'wasm.export_func "op{i}", {i}' for i in range(len(OPS)))
    lines += ['wasm.exports_end', 'wasm.codes']
    for ty, op, n in OPS:
        lines += ['wasm.body0', 'local.get 0']
        if op.startswith('store'):
            lines.append('local.get 1')
        align = 0 if offset else n.bit_length() - 1
        lines += [f'{ty}.{op} {align}, {offset}', 'wasm.body_end']
    return '\n'.join(lines + ['wasm.codes_end', 'wasm.endmodule', ''])


def vectors(offset):
    for i, (ty, _, n) in enumerate(OPS):
        bits = int(ty[1:])
        value = 0x123456789abcdef0 & ((1 << bits) - 1)
        # Natural and unaligned addresses, end of page, partially OOB,
        # and cases whose effective address would wrap to a valid u32.
        for addr in (0, 1, 2, 7, 65536 - n - min(offset, 1),
                     65537 - n - min(offset, 1), 65536, 0xffffffff):
            for pattern in (0x00807f00ff0180fe, 0xff7f80ff00fe7f01):
                yield i, bits, addr, str(value), str(pattern)


NODE = """
const fs = require("fs");
const wasm = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const exp = new WebAssembly.Instance(wasm).exports;
const words = new DataView(exp.mem.buffer);
const positions = [0, 8, 65520, 65528];
for (const [i, bits, addr, value, pattern] of JSON.parse(fs.readFileSync(0, "utf8"))) {
    for (const p of positions) words.setBigUint64(p, BigInt(pattern), true);
    let code = 0, result = 0n;
    try {
        const val = exp["op"+i](addr, bits === 64 ? BigInt(value) : Number(value));
        if (val !== undefined) result = BigInt.asUintN(bits, BigInt(val));
    } catch (e) {
        if (!(e instanceof WebAssembly.RuntimeError && /out of bounds/.test(e.message))) throw e;
        code = 14;
    }
    const bytes = positions.map(p => words.getBigUint64(p, true));
    console.log([code, result, ...bytes, pattern].join(" "));
}
"""


def native(arch, mod, cases):
    # Locals point into a row of input data. Save the first and last 16
    # bytes of the page plus an 8-byte guard beyond the logical memory.
    lines = [f'; Memory tests. Linux entry, no return. s1 reads rows and s2 writes results.',
             *(f'include "{ROOT}/lib/{lib}.fi"' for lib in
               ('std', f'lira-{arch}', 'elf', 'wasm-on-lira')),
             'start:', 'lea s1, cases', 'lea s2, output', 'lea s3, page',
             'set s4, 65536', 'again:', 'lea s0, slots', 'ld r0, [s1 + 24]',
             'st [s3 + 0], r0', 'st [s3 + 8], r0', 'lea r1, tail',
             'st [r1 + 0], r0', 'st [r1 + 8], r0', 'st [r1 + 16], r0',
             'ld r4, [s1 + 16]', 'callr r4',
             'st [s2 + 0], r0', 'st [s2 + 8], r1', 'lea r2, tail']
    for i, (reg, off) in enumerate([('s3', 0), ('s3', 8), ('r2', 0), ('r2', 8), ('r2', 16)]):
        lines += [f'ld r0, [{reg} + {off}]', f'st [s2 + {16 + i*8}], r0']
    size = 56 * len(cases)
    lines += ['add s2, 56', 'add s1, 32', 'lea r0, cases_end', 'jne s1, r0, again',
              'set r0, 1', 'lea r1, output', f'set r2, {size}', 'call write_results',
              'set r0, 0', 'sys.exit', 'write_results:', 'sys.write',
              'wasm.trap_oob:', 'set r0, 14', 'set r1, 0', 'return']
    for i, (ty, op, _) in enumerate(OPS):
        _, body = mod['codes'][mod['exports'][f'op{i}']]
        lines += [f'op{i}:', 'begin', 'wl.init', 'wl.local 0, i32',
                  f'wl.local 1, {ty}', *body]
        if op.startswith('load'):
            lines += [f'wl.pop_ty {ty}', 'ld r1, [s0 + -8]']
        else:
            lines.append('set r1, 0')
        lines += ['assert w_sp[0] == 0, "bad stack effect"', 'set r0, 0', 'return']
    lines += ['align 8', 'cases:']
    lines.extend(f'emit 8, {addr}, {value}, op{i}, {pattern}'
                 for i, _, addr, value, pattern in cases)
    lines += ['cases_end:', 'image_end:', 'slots:', 'fill 16', 'page:', 'fill 65520',
              'tail:', 'fill 24', 'output:', f'fill {size}', 'bss_end:', '']
    return '\n'.join(lines)


def check(directory, offset):
    wasm = directory / 'memory.wasm'
    assemble(wasm, module(offset))
    mod = decode_wasm_module(wasm.read_bytes(), load_wasm_opcode_table())
    cases = list(vectors(offset))
    out = subprocess.check_output(['node', '-e', NODE, wasm],
                                  input=json.dumps(cases), text=True)
    expected = [tuple(map(int, line.split())) for line in out.splitlines()]
    assert len(expected) == len(cases)
    for arch, runner in [('x64', ''), ('a64', 'qemu-aarch64'), ('rv64', 'qemu-riscv64')]:
        elf = directory / f'memory-{arch}'
        assemble(elf, native(arch, mod, cases))
        elf.chmod(0o755)
        if runner and not shutil.which(runner):
            print(f'{arch} assembled only ({runner} missing)')
            continue
        data = subprocess.check_output(([runner] if runner else []) + [elf], timeout=10)
        assert len(data) == 56 * len(cases)
        for case, want, got in zip(cases, expected, struct.iter_unpack('<7Q', data)):
            assert got == want, f'{arch} {OPS[case[0]]} {offset=} {case}: {got} != {want}'
        print(f'{arch} {offset=}: {len(cases)} values, trap codes and memory snapshots match Node')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        for offset in (0, 1, 0xffffffff):
            check(Path(tmp), offset)
