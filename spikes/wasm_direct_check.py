"""Try #269 selection on pure i64 leaves. Linux x64, Python 3.10+, Node and cc.
Build with make build/fiatm build/fiat0 build/libfiatwasm.so.

Only the generated test fixtures run. Both paths use int entry(uint64_t *slots).
Instruction meanings must match the exact private stack effects below. No calls,
locals beyond two immutable parameters, control, memory, traps or shared state.
"""

import argparse
import ast
import ctypes as c
from functools import lru_cache
import json
from pathlib import Path
import platform
import random
import statistics
import time
import subprocess
import sys
import tempfile

from wasm_compile import (ROOT, FIAT0, decode_wasm_module, load_wasm_opcode_table,
                          read_uleb)

sys.path.insert(0, str(Path(ROOT) / 'tests'))
from wasm_integer import library, compile_export, image, replay_aot


FIATM = ROOT + '/build/fiatm'
ALLOWED = {'local.get', 'i64.const', 'i64.add', 'i64.sub', 'i64.mul',
           'i64.and', 'i64.or', 'i64.xor', 'finish'}


def instructions(lib, wasm):
    if len(wasm) > 1024:
        raise ValueError('oversize fixture')
    lib.fw_validate.argtypes = [c.c_void_p, c.c_size_t, c.POINTER(c.c_size_t)]
    lib.fw_validate.restype = c.c_char_p
    error = lib.fw_validate(wasm, len(wasm), None)
    if error:
        raise ValueError(error.decode())
    # Precheck the section inventory and reject local runs before the spike
    # decoder could expand a compact declaration into a large Python list.
    pos = 8
    for section in (1, 3, 7, 10):
        if wasm[pos:pos + 1] != bytes([section]):
            raise ValueError('expected just type, function, export and code')
        size, start = read_uleb(wasm, pos + 1)
        count, cursor = read_uleb(wasm, start)
        if count != 1:
            raise ValueError('one entry per section required')
        if section == 10:
            _, cursor = read_uleb(wasm, cursor)
            groups, _ = read_uleb(wasm, cursor)
            if groups:
                raise ValueError('local declarations unsupported')
        pos = start + size
    if pos != len(wasm):
        raise ValueError('trailing sections unsupported')
    table = {op: spec for op, spec in load_wasm_opcode_table().items()
             if spec[0] in ALLOWED}
    mod = decode_wasm_module(wasm, table)
    if mod['types'] != [([0x7e, 0x7e], [0x7e])] or mod['exports'] != {'leaf': 0}:
        raise ValueError('expected leaf(i64, i64) -> i64')
    body = mod['codes'][0][1]
    if len(body) > 31:
        raise ValueError('at most 31 instructions')
    return body


@lru_cache(maxsize=64)
def effects(statement):
    result = subprocess.check_output([FIATM, 'means', 'lib/wasm.fi', statement],
                                     text=True, cwd=ROOT)
    return ast.literal_eval(result.splitlines()[1])


def translate(lib, wasm):
    # Symbolically forward every load from the two parameters or a live slot.
    # Bind the actual arithmetic operator from the meaning, not the mnemonic.
    stack = []
    lines = ['meaning leaf(a: u64, b: u64) -> u64']
    for i, statement in enumerate(instructions(lib, wasm)):
        match effects(statement):
            case [('store', ('k', 8), ('st', 'sp'), ('k', n)),
                  ('wst', 'sp', ('bin', '+', ('st', 'sp'), ('k', 8)))]:
                stack.append(str(n))
            case [('wtmp', 'v', ('call', 'load', [('k', 8),
                     ('bin', '+', ('st', 'locbase'), ('k', offset))])),
                  ('store', ('k', 8), ('st', 'sp'), ('tmp', 'v')),
                  ('wst', 'sp', ('bin', '+', ('st', 'sp'), ('k', 8)))] if offset in (0, 8):
                stack.append('ab'[offset // 8])
            case [('wtmp', 'b', ('call', 'load', [('k', 8),
                     ('bin', '-', ('st', 'sp'), ('k', 8))])),
                  ('wtmp', 'a', ('call', 'load', [('k', 8),
                     ('bin', '-', ('st', 'sp'), ('k', 16))])),
                  ('wst', 'sp', ('bin', '-', ('st', 'sp'), ('k', 8))),
                  ('store', ('k', 8), ('bin', '-', ('st', 'sp'), ('k', 8)),
                     ('bin', op, ('tmp', 'a'), ('tmp', 'b')))] if op in ('+', '-', '*', '&', '|', '^'):
                right = stack.pop()
                lines.append(f'    t{i} = {stack.pop()} {op} {right}')
                stack.append(f't{i}')
            case _:
                raise ValueError(f'unsupported effect in {statement}')
    if len(stack) != 1:
        raise ValueError('expected exactly one result')
    return '\n'.join(lines + [f'    return {stack[0]}', 'end', ''])


ADAPTER = f"""; SysV x64 slots -> two u64 arguments. Save slots across the call.
; Return status zero in r6 after writing slot 0. Preserve all s registers.
include "{ROOT}/lib/std.fi"
include "{ROOT}/lib/lira-x64.fi"
push r0
ld r1, [r0 + 8]
ld r0, [r0 + 0]
call selected
pop r0
st [r0 + 0], r6
set r6, 0
return
selected:
"""


def assemble(base, source):
    src = base / 'input.fi'
    src.write_text(source)
    subprocess.run([FIAT0, src, base / 'out'], check=True)
    return (base / 'out').read_bytes()


def fixture(base, body):
    return assemble(base, f"""; Standalone private i64 test leaf.
include "{ROOT}/lib/wasm-mod.fi"
wasm.module
wasm.types
    wasm.sig21 i64, i64, i64
wasm.types_end
wasm.funcs
    wasm.func 0
wasm.funcs_end
wasm.exports
    wasm.export_func "leaf", 0
wasm.exports_end
wasm.codes
    wasm.body0
        {body}
    wasm.body_end
wasm.codes_end
wasm.endmodule
""")


NODE = """
const fs = require('fs');
const wasm = new WebAssembly.Module(fs.readFileSync(process.argv[1]));
const fn = new WebAssembly.Instance(wasm).exports.leaf;
const pairs = JSON.parse(fs.readFileSync(0, 'utf8'));
console.log(pairs.map(([a,b]) => BigInt.asUintN(64, fn(BigInt(a), BigInt(b)))).join(' '));
"""


DRIVER = """
#include <stdint.h>
typedef uint64_t word;
typedef int (*entry)(word *);
extern int via_lira(word *);
extern int via_meaning(word *);

word batch(int direct, const word *pairs, unsigned count, unsigned repeats) {
    entry f = direct ? via_meaning : via_lira;
    word frame[FRAME_SIZE], sum = 0;
    for (unsigned j = 0; j < repeats; j++)
        for (unsigned i = 0; i < count; i++) {
            frame[0] = pairs[2*i];
            frame[1] = pairs[2*i+1];
            if (f(frame)) return UINT64_MAX;
            sum += frame[0];
        }
    return sum;
}
"""


def benchmark(base, name, pairs, expected, lira, direct, slots):
    # Both paths have only two parameters and no additional locals. No
    # uninitialized operand is read. C owns the entire timed invocation loop.
    (base / 'driver.c').write_text(DRIVER)
    assembly = ['.text']
    for label, code in [('via_lira', lira), ('via_meaning', direct)]:
        (base / label).write_bytes(code)
        assembly += ['.balign 64', f'.globl {label}', f'{label}:', f'.incbin "{label}"']
    assembly.append('.section .note.GNU-stack,"",@progbits')
    (base / 'entries.s').write_text('\n'.join(assembly) + '\n')
    library_path = base / f'{name}.so'
    subprocess.run(['cc', '-O2', '-fPIC', '-shared', f'-DFRAME_SIZE={slots}',
                    'driver.c', 'entries.s', '-o', library_path], cwd=base, check=True)
    batch = c.CDLL(str(library_path)).batch
    batch.restype = c.c_uint64
    batch.argtypes = [c.c_int, c.POINTER(c.c_uint64), c.c_uint, c.c_uint]
    data = (c.c_uint64 * (2 * len(pairs)))(*(v for pair in pairs for v in pair))
    repeats = 256
    checksum = sum(expected) * repeats % (1 << 64)
    samples = [[], []]
    for turn in range(17):
        for route in (turn % 2, 1 - turn % 2):
            start = time.thread_time_ns()
            got = batch(route, data, len(pairs), repeats)
            elapsed = time.thread_time_ns() - start
            if got != checksum:
                raise AssertionError(f'{name}: benchmark checksum mismatch')
            if turn >= 2:
                samples[route].append(elapsed)
    count = repeats * len(pairs)
    for route, times in zip(('Lira', 'direct'), samples):
        print(f'{name} {route}: {statistics.median(times)/count:.3f} thread CPU ns/call, '
              f'{count} calls/sample, raw ns {times}')


BOTH = 'local.get 0\nlocal.get 1\n'
EXAMPLES = {
    'mul_add64': BOTH + 'i64.mul\ni64.const 1\ni64.add',
    'mix': BOTH + 'i64.sub\ni64.const -17\ni64.and\nlocal.get 0\ni64.xor\nlocal.get 1\ni64.or',
}


def compile_direct(base, lib, wasm):
    """Return the exact source and two byte ranges used by both checks."""
    src = base / 'leaf.meaning'
    src.write_text(translate(lib, wasm))
    code = base / 'selected'
    subprocess.run([FIATM, 'synth', '--target', 'x64', src, '--rank', 'speed',
                    '-o', code], check=True)
    return src.read_text(), assemble(base, ADAPTER), code.read_bytes()


def check(base, lib, name, wasm, pairs, bench):
    source, adapter, selected = compile_direct(base, lib, wasm)
    direct = adapter + selected
    aot = compile_export(lib.fw_aot, wasm, 'leaf')
    try:
        lira, slots = image(lib, aot)
    finally:
        lib.fw_free(aot)
    binary = base / 'leaf.wasm'
    binary.write_bytes(wasm)
    inputs = json.dumps([[str(a), str(b)] for a, b in pairs])
    out = subprocess.check_output(['node', '-e', NODE, binary], input=inputs, text=True)
    expected = list(map(int, out.split()))
    if len(expected) != len(pairs):
        raise AssertionError('missing Node results')
    calls = [(i, pair, (0, result), f'{name} {i} {pair}')
             for i in (0, 1) for pair, result in zip(pairs, expected)]
    replay_aot([(lira, slots), (direct, 2)], calls)
    if bench:
        benchmark(base, name, pairs, expected, lira, direct, slots)
    print(source.rstrip())
    print(f'{name}: {len(pairs)} pairs match Node on both paths. Lira {len(lira)} bytes, '
          f'direct {len(direct)} bytes including {len(adapter)} adapter bytes.')


def main():
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        raise SystemExit('requires Linux x86_64')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--bench', action='store_true')
    args = parser.parse_args()
    lib = library()
    edges = [0, 1, 2, (1 << 32) - 1, 1 << 32, (1 << 63) - 1,
             1 << 63, (1 << 64) - 2, (1 << 64) - 1]
    rng = random.Random(278)
    pairs = [(a, b) for a in edges for b in edges]
    pairs += [(rng.getrandbits(64), rng.getrandbits(64)) for _ in range(10000)]
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        mul_add = fixture(base, EXAMPLES['mul_add64'])
        for rejected in (mul_add[:-1], mul_add + b'\x00\x01\x00',
                         fixture(base, BOTH + 'i64.div_u'),
                         fixture(base, BOTH + 'i64.add\ni64.const 0')):
            try:
                translate(lib, rejected)
            except ValueError:
                continue
            raise AssertionError('accepted unsupported leaf')
        for name, body in EXAMPLES.items():
            check(base, lib, name, fixture(base, body), pairs, args.bench)


if __name__ == '__main__':
    main()
