#!/usr/bin/env python3
"""Compare clang -O2 wasm32 exports in Node, the x64 JIT and linked AOT.

Build build/libfiatwasm.so first. Requires clang with wasm-ld, Node and cc.
"""
import argparse
import ctypes as c
from itertools import product
import json
from pathlib import Path
import random
import subprocess
import tempfile

from wasm_integer import compile_export, image, library, replay_aot


SOURCE = r"""
typedef unsigned u32;
typedef unsigned long long u64;

u64 mul_add64(u64 x, u64 y) { return x * y + 1; }
u32 gcd(u32 x, u32 y) {
    while (y) {
        u32 r = x % y;
        x = y;
        y = r;
    }
    return x;
}
u32 sum(u32 n) {
    u32 a = 0;
    for (u32 i = 0; i < n; i++) a += i;
    return a;
}
u32 popcnt(u32 x) { return __builtin_popcount(x); }
int quotient(int x, int y) {
    if (!y || (x == (-__INT_MAX__ - 1) && y == -1)) return 0;
    return x / y;
}
long long minimum64(long long x, long long y) { return x < y ? x : y; }
"""

# Each export has parameters and a result of the same Wasm integer width.
EXPORTS = {
    'mul_add64': (64, 2),
    'gcd': (32, 2),
    'sum': (32, 1),
    'popcnt': (32, 1),
    'quotient': (32, 2),
    'minimum64': (64, 2),
}

# Pass decimal strings over JSON to preserve all 64 bits.
NODE = r"""
const fs = require('fs');
const moduleBytes = fs.readFileSync(process.argv[1]);
const exportsWasm = new WebAssembly.Instance(new WebAssembly.Module(moduleBytes)).exports;
const {name, bits, rows} = JSON.parse(fs.readFileSync(0, 'utf8'));
const results = rows.map(row => {
    const value = exportsWasm[name](...row.map(bits === 64 ? BigInt : Number));
    return bits === 64 ? BigInt.asUintN(64, value).toString() : value >>> 0;
});
process.stdout.write(JSON.stringify(results));
"""


def vectors(bits, arity):
    sign = 1 << (bits - 1)
    edges = [0, 1, 2, 31, 32, 63, 64, sign - 1, sign, sign + 1, 2 * sign - 2, 2 * sign - 1]
    yield from product(edges, repeat=arity)
    rng = random.Random(106)
    for _ in range(10_000):
        yield tuple(rng.getrandbits(bits) for _ in range(arity))


def check(lib, module, wasm, name, bits, arity, cross):
    rows = list(vectors(bits, arity))
    inputs = dict(name=name, bits=bits, rows=[list(map(str, row)) for row in rows])
    expected = json.loads(subprocess.check_output(
        ['node', '-e', NODE, module], input=json.dumps(inputs), text=True, timeout=30))
    if len(expected) != len(rows):
        raise AssertionError(f'{name}: missing Node results')

    aot = compile_export(lib.fw_aot, wasm, name)
    try:
        artifact = image(lib, aot)
    finally:
        lib.fw_free(aot)
    jit = compile_export(lib.fw_compile, wasm, name)
    calls = []
    try:
        if image(lib, jit) != artifact:
            raise AssertionError(f'{name}: AOT and JIT bytes or frame sizes differ')
        for args, value in zip(rows, expected):
            values = (c.c_uint64 * arity)(*args)
            result = c.c_uint64()
            status = lib.fw_call(jit, values, arity, c.byref(result))
            if status or result.value != int(value):
                raise AssertionError(f'{name}{args}: JIT status {status}, got {result.value}, Node {value}')
            calls.append((0, args, (0, int(value)), f'{name}{args}'))
    finally:
        lib.fw_free(jit)
    replay_aot([artifact], calls)
    if cross:
        from wasm_cross import cross_image, replay_cross
        for arch in ('a64', 'rv64'):
            replay_cross(arch, [cross_image(lib, arch, wasm, name)], calls)
            print(f'{arch} {name}: {len(rows)} linked AOT calls matched Node')
    print(f'{name}: {len(rows)} Node results matched JIT and linked AOT, {len(artifact[0])} bytes')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cross', action='store_true', help='also check AArch64 and RV64 via QEMU')
    args = parser.parse_args()
    lib = library()
    with tempfile.TemporaryDirectory() as tmp:
        module = Path(tmp) / 'leaf.wasm'
        exports = [f'-Wl,--export={name}' for name in EXPORTS]
        subprocess.run(['clang', '--target=wasm32', '-O2', '-nostdlib', '-Wl,--no-entry',
                        *exports, '-x', 'c', '-', '-o', module], input=SOURCE, text=True, check=True)
        wasm = module.read_bytes()
        for name, (bits, arity) in EXPORTS.items():
            check(lib, module, wasm, name, bits, arity, args.cross)


if __name__ == '__main__':
    main()
