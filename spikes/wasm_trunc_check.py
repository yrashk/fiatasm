#!/usr/bin/env python3
"""Check scalar Wasm integer/float conversions against Node on Linux and optional QEMU."""
import json
from pathlib import Path
import random
import shutil
import struct
import subprocess
import tempfile

from wasm_bits_check import assemble
from wasm_compile import ROOT


def vectors(width):
    sign = 1 << (width - 1)
    fraction = 23 if width == 32 else 52
    exponent = 8 if width == 32 else 11
    infinity = ((1 << exponent) - 1) << fraction
    fmt = '<f' if width == 32 else '<d'
    # Include signed zero, subnormals, both NaN classes and neighbours of
    # the powers of two where the signed and unsigned ranges end.
    edges = {0, 1, (1 << fraction) - 1, 1 << fraction, infinity - 1,
             infinity, infinity + 1, infinity | (1 << (fraction - 1)), sign - 1}
    for e in (0, 1, 23, 31, 32, 52, 63, 64):
        for delta in (-1, -0.5, 0, 0.5, 1):
            bits = int.from_bytes(struct.pack(fmt, 2**e + delta), 'little')
            edges.update(x for x in (bits - 1, bits, bits + 1) if x >= 0)
    # Midpoints and immediate neighbours for integer-to-float rounding.
    for power in range(23, width):
        for precision in (24, 53):
            if power >= precision:
                halfway = 1 << (power - precision)
                edges.update((1 << power) + halfway + d for d in (-1, 0, 1))
    for x in sorted(edges):
        yield x
        yield x | sign
    rng = random.Random(width)
    for _ in range(512):
        yield rng.getrandbits(width)


def module(width, ops):
    # Pass inputs as integers to keep signalling NaNs intact across JS.
    lines = [f'include "{ROOT}/lib/wasm-mod.fi"', 'wasm.module', 'wasm.types',
             f'wasm.sig11 i{width}, i32', f'wasm.sig11 i{width}, i64',
             'wasm.types_end', 'wasm.funcs']
    lines.extend(f'wasm.func {int(op[1:3] == "64")}' for op in ops)
    lines.extend(['wasm.funcs_end', 'wasm.exports'])
    lines.extend(f'wasm.export_func "{op}", {i}' for i, op in enumerate(ops))
    lines.extend(['wasm.exports_end', 'wasm.codes'])
    for op in ops:
        lines.extend(['wasm.body0', 'local.get 0'])
        if op.startswith('f'):
            lines.extend([op, f'i{op[1:3]}.reinterpret_{op[:3]}'])
        else:
            lines.extend([f'f{width}.reinterpret_i{width}', op])
        lines.append('wasm.body_end')
    return '\n'.join(lines + ['wasm.codes_end', 'wasm.endmodule', ''])


NODE = """
const fs = require("fs");
const wasm = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const funcs = new WebAssembly.Instance(wasm).exports;
const wide = process.argv[2] === "64";
const bits = wide ? new BigUint64Array(1) : new Uint32Array(1);
const floats = wide ? new Float64Array(bits.buffer) : new Float32Array(bits.buffer);
for (const raw of JSON.parse(fs.readFileSync(0, "utf8"))) {
    bits[0] = wide ? BigInt(raw) : Number(raw);
    for (const name of Object.keys(funcs)) {
        try {
            const value = funcs[name](bits[0]);
            const width = name.slice(1, 3) === "64" ? 64 : 32;
            console.log("0 " + BigInt.asUintN(width, BigInt(value)));
        } catch (e) {
            if (!(e instanceof WebAssembly.RuntimeError)) throw e;
            // V8 uses the same exception for NaN and overflow.
            console.log(Number.isNaN(floats[0]) ? "20 0" : "13 0");
        }
    }
}
"""


def native(arch, width, op, inputs, size):
    src = 'i' if op.startswith('f') else 'f'
    lines = ['; Linux entry. s1 reads bits, s2 writes status and result. No return.',
             *(f'include "{ROOT}/lib/{lib}.fi"' for lib in
               ('std', f'lira-{arch}', 'elf', 'wasm-on-lira', 'wasm-trunc', 'wasm-float')),
             'wl.init', f'wl.local 0, {src}{width}',
             'start:', 'lea s1, inputs', 'lea s2, results', 'again:', 'lea s0, slot',
             'local.get 0', op, f'wl.pop_ty {op[:3]}', 'ld r0, [s0 + -8]',
             'set r1, 0', 'jmp record',
             'wasm.trap_invalid:', 'set r1, 20', 'jmp trapped',
             'wasm.trap_overflow:', 'set r1, 13', 'trapped:', 'set r0, 0',
             'record:', 'st [s2 + 0], r1', 'st [s2 + 8], r0',
             'add s2, 16', 'add s1, 8', 'lea r0, inputs_end', 'jne s1, r0, again',
             'set r0, 1', 'lea r1, results', f'set r2, {size}',
             'call write_results', 'set r0, 0', 'sys.exit',
             'write_results:', 'sys.write', 'align 8',
             'inputs:', f'emit 1, file("{inputs}")', 'inputs_end:',
             'image_end:', 'slot:', 'fill 8', 'results:', f'fill {size}', 'bss_end:', '']
    return '\n'.join(lines)


def check(directory, width):
    ops = [f'i{dst}.{kind}_f{width}_{sign}' for dst in (32, 64)
           for kind in ('trunc', 'trunc_sat') for sign in ('s', 'u')]
    ops += [f'f{dst}.convert_i{width}_{sign}' for dst in (32, 64) for sign in ('s', 'u')]
    cases = list(vectors(width))
    wasm = directory / 'trunc.wasm'
    assemble(wasm, module(width, ops))
    out = subprocess.check_output(['node', '-e', NODE, wasm, str(width)],
                                  input=json.dumps(list(map(str, cases))), text=True)
    expected = [tuple(map(int, line.split())) for line in out.splitlines()]
    if len(expected) != len(cases) * len(ops):
        raise AssertionError('incomplete Node output')
    inputs = directory / 'inputs.bin'
    inputs.write_bytes(struct.pack(f'<{len(cases)}Q', *cases))
    for arch, runner in [('x64', ''), ('a64', 'qemu-aarch64'), ('rv64', 'qemu-riscv64')]:
        if runner and not shutil.which(runner):
            print(f'{arch} skipped ({runner} missing)')
            continue
        for i, op in enumerate(ops):
            elf = directory / f'trunc-{arch}'
            size = 16 * len(cases)
            assemble(elf, native(arch, width, op, inputs, size))
            elf.chmod(0o755)
            data = subprocess.check_output(([runner] if runner else []) + [elf], timeout=10)
            if len(data) != size:
                raise AssertionError(f'{arch} {op}: incomplete result data')
            results = struct.iter_unpack('<QQ', data)
            for bits, want, got in zip(cases, expected[i::len(ops)], results):
                if got != want:
                    raise AssertionError(f'{arch} {op}({bits:#x}): {got} != {want}')
        print(f'{arch} f{width}: {len(expected)} conversion results and traps matched')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        for width in (32, 64):
            check(Path(tmp), width)
