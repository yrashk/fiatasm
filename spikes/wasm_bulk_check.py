#!/usr/bin/env python3
"""Compare memory.copy and memory.fill with Node after every call and trap."""

import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from wasm_bits_check import assemble
from wasm_compile import ROOT


def cases(op, size):
    yield 0, 0, 0
    yield size, size, 0
    yield size + 1, 0, 0
    yield 0, size + 1, 0
    yield 0, 0, 0xffffffff
    yield 0xffffffff, 0, 1
    yield 0, 0xffffffff, 1
    if not size:
        return
    if op == 'copy':
        yield 1, 0, 31                # overlapping, backward
        yield 0, 3, 27                # overlapping, forward
        yield 4, 4, 12
        yield 0, 0, size
        yield size - 16, 0, 16
        yield 48, size - 16, 16
        yield 32, size - 3, 4         # source partially out of bounds
        yield size - 3, 16, 4         # destination partially out of bounds
        yield size - 1, size - 1, 2   # identity still requires bounds checks
        yield 0, 1, size - 1
        yield 1, 0, size - 1
    else:
        yield 3, 0x12345678, 33       # only the low byte is stored
        yield size - 7, 0x1ff, 7
        yield size - 7, 0x34, 8       # no partial write
        yield 0, 0x55, size


NODE = """
const fs = require('fs');
const mod = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const exp = new WebAssembly.Instance(mod).exports;
const mem = new Uint8Array(exp.mem.buffer);
for (let i = 0; i < Math.min(mem.length, 64); ++i) mem[i] = i;
for (const args of JSON.parse(fs.readFileSync(0, 'utf8'))) {
    let status = 0;
    try {
        exp.run(...args);
    } catch (e) {
        if (!(e instanceof WebAssembly.RuntimeError && /out of bounds/.test(e.message))) throw e;
        status = 14;
    }
    process.stdout.write(Buffer.from([status, ...Array(7).fill(0)]));
    process.stdout.write(Buffer.from(mem));
}
"""


def wasm_source(pages, body):
    return f"""; One bulk operation per export. The test driver seeds memory.
include "{ROOT}/lib/wasm-mod.fi"
wasm.module
wasm.types
    wasm.sig31 i32, i32, i32, i32
wasm.types_end
wasm.funcs
    wasm.func 0
wasm.funcs_end
wasm.memories
    wasm.memory {pages}
wasm.memories_end
wasm.exports
    wasm.export_mem "mem", 0
    wasm.export_func "run", 0
wasm.exports_end
wasm.codes
    wasm.body0
        {body}
    wasm.body_end
wasm.codes_end
wasm.endmodule
"""


def native(arch, size, body, rows):
    # Each case has three parameter slots followed by three operand slots.
    inputs = '\n'.join(f'emit 8, {a}, {b}, {n}, 0, 0, 0' for a, b, n in rows)
    seed = 'emit 1, ' + ', '.join(map(str, range(64))) if size else ''
    return f"""; Linux entry. s1 traverses cases, run preserves s0..s4.
include "{ROOT}/lib/lira-{arch}.fi"
include "{ROOT}/lib/wasm-entry.fi"
include "{ROOT}/lib/elf.fi"
start:
    lea s1, inputs
again:
    mov r0, s1
    lea r1, state
    call run
    lea r1, status
    st [r1 + 0], r0
    set r0, 1
    set r2, {size + 8}
    call write
    add s1, 48
    lea r0, end_inputs
    jne s1, r0, again
    set r0, 0
    sys.exit
write:
    sys.write
run:
    wl.entry 3, i32, 1
    wl.local 0, i32
    wl.local 1, i32
    wl.local 2, i32
    {body}
    assert w_sp[0] == 1, "incorrect bulk memory stack effect"
    wl.exit
align 8
inputs:
    {inputs}
end_inputs:
state:
    emit 8, page, length, {size}, 0, 0
length:
    emit 8, {size}
status:
    emit 8, 0
page:
    {seed}
image_end:
    fill {max(0, size - 64)}
bss_end:
"""


def check(directory, op, pages):
    size = 65536 * pages
    rows = list(cases(op, size))
    instruction = 'memory.copy 0, 0' if op == 'copy' else 'memory.fill 0'
    body = f'local.get 0\nlocal.get 1\nlocal.get 2\n{instruction}\ni32.const 0'
    wasm = directory / 'bulk.wasm'
    assemble(wasm, wasm_source(pages, body))
    expected = subprocess.check_output(['node', '-e', NODE, wasm],
                                       input=json.dumps(rows).encode())
    stride = size + 8
    assert len(expected) == stride * len(rows)
    for arch, runner in [('x64', ''), ('a64', 'qemu-aarch64'), ('rv64', 'qemu-riscv64')]:
        elf = directory / f'bulk-{arch}'
        assemble(elf, native(arch, size, body, rows))
        elf.chmod(0o755)
        if runner and not shutil.which(runner):
            print(f'{arch} assembled only ({runner} missing)')
            continue
        actual = subprocess.check_output(([runner] if runner else []) + [elf], timeout=10)
        assert len(actual) == len(expected)
        if actual != expected:
            pos = next(i for i, (a, b) in enumerate(zip(actual, expected)) if a != b)
            case, off = divmod(pos, stride)
            raise AssertionError(f'{arch} {pages=} {op}{rows[case]} at record byte {off}: '
                                 f'got {actual[pos]}, expected {expected[pos]}')
        print(f'{arch} {pages=} {op}: {len(rows)} statuses and full memories match Node')


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        for op in ('copy', 'fill'):
            for pages in (0, 1):
                check(Path(tmp), op, pages)
