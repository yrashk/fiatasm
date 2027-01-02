#!/usr/bin/env python3
"""Compare table operations, including traps and post-trap state, with Node."""

import json
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from wasm_bits_check import assemble
from wasm_compile import ROOT

# Same operations in Wasm and Lira. Each export takes three arguments.
# Column 2 lists the locals consumed. The other arguments are padding.
OPS = {
    'size': ('', 'table.size 0', 'table.size 0'),
    'get': ('0', 'table.get 0', 'table.get 0, funcref'),
    'set': ('01', 'table.set 0', 'table.set 0, funcref'),
    'fill': ('012', 'table.fill 0', 'table.fill 0, funcref'),
    'grow': ('12', 'table.grow 0', 'table.grow 0, funcref'),
    'copy': ('012', 'table.copy 0, 0', 'table.copy 0, 0'),
    'grow2': ('12', 'table.grow 1', 'table.grow 3, funcref'),
    'copy2': ('012', 'table.copy 1, 0', 'table.copy 3, 0'),
    'init': ('012', 'table.init 0, 0', 'table.init 6, 0'),
    'drop': ('', 'elem.drop 0', 'elem.drop 6'),
}
REF_INPUT = {'set', 'fill', 'grow', 'grow2'}
RETURNS = {'get', 'size', 'grow', 'grow2'}
# Opaque native function references must survive round-trips through 64-bit slots.
REFS = [0] + [2**36 + i for i in range(1, 5)]
CASES = [
    ('size', 0, 0, 0), ('get', 0, 0, 0), ('get', 4, 0, 0), ('set', 4, 1, 0),
    ('init', 0, 0, 4), ('get', 3, 0, 0), ('init', 2, 1, 3), ('init', 0, 2, 3),
    ('init', 4, 4, 0), ('init', 0, 5, 0), ('init', 5, 0, 0),
    ('copy', 1, 0, 3), ('copy', 0, 1, 3), ('copy', 2, 2, 3),
    ('copy', 0, 3, 2), ('copy', 3, 0, 2), ('copy', 4, 4, 0), ('copy', 5, 4, 0),
    ('copy2', 0, 0, 0), ('copy2', 0, 0, 1), ('grow2', 0, 1, 4), ('copy2', 0, 0, 4),
    ('fill', 4, 1, 0), ('fill', 5, 1, 0), ('fill', 2, 4, 3), ('fill', 2, 4, 2),
    ('fill', 0, 1, 0xffffffff), ('fill', 0xffffffff, 1, 1),
    ('set', 0, 4, 0), ('set', 3, 0, 0), ('get', 0, 0, 0), ('get', 3, 0, 0),
    ('grow', 0, 0, 0xffffffff), ('grow', 0, 2, 4), ('grow', 0, 4, 1),
    ('grow', 0, 0, 0), ('size', 0, 0, 0), ('copy2', 0, 4, 4),
    ('drop', 0, 0, 0), ('drop', 0, 0, 0), ('init', 0, 0, 1),
    ('init', 8, 0, 0), ('init', 8, 1, 0), ('get', 0xffffffff, 0, 0),
]


def oracle():
    lines = [f'include "{ROOT}/lib/wasm-mod.fi"', 'wasm.module', 'wasm.types',
             'wasm.sig31 i32, i32, i32, i32', 'wasm.sig31 i32, funcref, i32, i32',
             'wasm.sig31 i32, i32, i32, funcref', 'wasm.types_end', 'wasm.funcs']
    for name in OPS:
        lines.append(f'wasm.func {2 if name == "get" else int(name in REF_INPUT)}')
    # Core 2.0 §5.3.6 bounded funcref tables, §5.5.12 passive element segment.
    lines += ['wasm.funcs_end', 'wasm.tables', 'emit 1, funcref, 1, 4, 8',
              'emit 1, funcref, 1, 0, 4', 'ghost wasm_cnt[WASM_SEC_TABLE] = 2',
              'wasm.tables_end', 'wasm.exports', 'wasm.export_table "a", 0',
              'wasm.export_table "b", 1']
    lines += [f'wasm.export_func "{name}", {idx}' for idx, name in enumerate(OPS)]
    lines += ['wasm.exports_end', 'wasm.sec_begin WASM_SEC_ELEM',
              'emit 1, 1, 0, 4, 0, 1, 2, 3', 'ghost wasm_cnt[WASM_SEC_ELEM] = 1',
              'wasm.sec_end', 'wasm.codes']
    for name, (args, op, _) in OPS.items():
        lines += ['wasm.body0', *(f'local.get {i}' for i in args), op]
        if name not in RETURNS:
            lines.append('i32.const 0')
        lines.append('wasm.body_end')
    return '\n'.join(lines + ['wasm.codes_end', 'wasm.endmodule', ''])


NODE = """
const fs = require('fs');
const mod = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const e = new WebAssembly.Instance(mod).exports;
const {cases, refs, inputs} = JSON.parse(fs.readFileSync(0, 'utf8'));
const values = [null, e.size, e.get, e.set, e.fill];
function tag(value) { return refs[values.indexOf(value)]; }
function table(t, cap) {
    return Array.from({length:cap}, (_, i) => i < t.length ? tag(t.get(i)) : 0);
}
for (const [name, a, b, n] of cases) {
    let trap = 0, result = 0;
    try {
        const v = e[name](a, inputs.includes(name) ? values[b] : b, n);
        result = name === 'get' ? tag(v) : v >>> 0;
    } catch (err) {
        if (!(err instanceof WebAssembly.RuntimeError && /out of bounds/.test(err.message)))
            throw err;
        trap = 1;
    }
    console.log(JSON.stringify([trap, result, e.a.length, e.b.length,
                                ...table(e.a, 8), ...table(e.b, 4)]));
}
"""


def native(arch):
    lines = [f'include "{ROOT}/lib/{lib}.fi"' for lib in
             (f'lira-{arch}', 'std', 'wasm-on-lira', 'wasm-tables', 'elf')]
    lines += ['start:', 'lea s1, inputs', 'lea s2, state', 'again:', 'lea s0, stack',
              'ld r0, [s1 + 0]', 'add s1, 8']
    lines += [f'jeq r0, {i}, run{i}' for i in range(len(OPS))]
    for i, (name, (args, _, op)) in enumerate(OPS.items()):
        ty = 'funcref' if name in REF_INPUT else 'i32'
        lines += [f'run{i}:', 'wl.init', 'wl.local 0, i32', f'wl.local 1, {ty}',
                  'wl.local 2, i32', *(f'local.get {j}' for j in args), op]
        if name in RETURNS:
            lines += ['wl.pop_ty funcref' if name == 'get' else 'wl.pop_ty i32',
                      'ld r1, [s0 + -8]']
        else:
            lines.append('set r1, 0')
        lines += ['assert w_sp[0] == 0, "wrong table stack effect"', 'set r0, 0', 'jmp save']
    lines += ['wasm.trap_table:', 'set r0, 1', 'set r1, 0', 'save:', 'lea r2, record',
              'st [r2 + 0], r0', 'st [r2 + 8], r1', 'ld r0, [s2 + 8]', 'ld r0, [r0 + 0]', 'st [r2 + 16], r0',
              'ld r0, [s2 + 32]', 'ld r0, [r0 + 0]', 'st [r2 + 24], r0', 'mov r1, r2', 'set r2, 128',
              'set r0, 1', 'call write', 'add s1, 24', 'lea r0, inputs_end',
              'jne s1, r0, again', 'set r0, 0', 'sys.exit', 'write:', 'sys.write',
              'align 8', 'inputs:']
    for name, a, b, count in CASES:
        value = REFS[b] if name in REF_INPUT else b
        lines.append(f'emit 8, {list(OPS).index(name)}, {a}, {value}, {count}')
    lines += ['inputs_end:', 'state:', 'emit 8, tab_a, na, 8, tab_b, nb, 4, elems, ne',
              'na:', 'emit 8, 4', 'nb:', 'emit 8, 0', 'ne:', 'emit 8, 4',
              'elems:', 'emit 8, ' + ', '.join(map(str, REFS[1:])), 'image_end:',
              'record:', 'fill 32', 'tab_a:', 'fill 64', 'tab_b:', 'fill 32',
              'stack:', 'fill 24', 'bss_end:']
    return '\n'.join(lines + [''])


def check(directory):
    wasm = directory / 'tables.wasm'
    assemble(wasm, oracle())
    request = json.dumps(dict(cases=CASES, refs=REFS, inputs=sorted(REF_INPUT)))
    records = subprocess.check_output(['node', '-e', NODE, wasm], input=request.encode())
    expected = [tuple(json.loads(row)) for row in records.splitlines()]
    for arch, runner in [('x64', ''), ('a64', 'qemu-aarch64'), ('rv64', 'qemu-riscv64')]:
        elf = directory / f'tables-{arch}'
        assemble(elf, native(arch))
        elf.chmod(0o755)
        if runner and not shutil.which(runner):
            print(f'{arch} assembled only ({runner} missing)')
            continue
        raw = subprocess.check_output(([runner] if runner else []) + [elf], timeout=10)
        actual = list(struct.iter_unpack('<16Q', raw))
        for case, got, want in zip(CASES, actual, expected, strict=True):
            if got != want:
                raise AssertionError(f'{arch} {case}: got {got}, expected {want}')
        print(f'{arch}: {len(actual)} table results, traps and both tables match Node')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        check(Path(tmp))
