#!/usr/bin/env python3
"""Compare memory-dependent Clang -O2 workloads in Node, x64 JIT and linked AOT.

Requires build/libfiatwasm.so, clang with wasm-ld, cc and Node.
"""

from contextlib import ExitStack
from pathlib import Path
import random
import struct
import subprocess
import tempfile

from wasm_state import Module, state_api


EXPORTS = ('string_search', 'sort', 'djb2', 'adler32', 'interpreter')

NODE = """
const data = require('fs').readFileSync(0);
const length = data.readUInt32LE(0);
const moduleBytes = data.subarray(4, 4 + length);
const seeds = data.subarray(4 + length);
const guest = new WebAssembly.Instance(new WebAssembly.Module(moduleBytes)).exports;
for (const name of process.argv.slice(1)) {
    const result = Buffer.alloc(seeds.length);
    for (let i = 0; i < seeds.length; i += 4)
        result.writeUInt32LE(guest[name](seeds.readUInt32LE(i)) >>> 0, i);
    process.stdout.write(result);
}
"""


def compile_workloads(root):
    module = Path(root) / 'workloads.wasm'
    exports = [f'-Wl,--export={name}' for name in EXPORTS]
    subprocess.run(['clang', '--target=wasm32', '-O2', '-nostdlib', '-Wl,--no-entry',
                    *exports, Path(__file__).with_suffix('.c'), '-o', module], check=True)
    return module.read_bytes()


def vectors(wasm):
    rng = random.Random(106)
    seeds = [rng.getrandbits(32) for _ in range(10_000)]
    row = struct.Struct(f'<{len(seeds)}I')
    data = struct.pack('<I', len(wasm)) + wasm + row.pack(*seeds)
    results = subprocess.check_output(['node', '-e', NODE, *EXPORTS], input=data, timeout=30)
    if len(results) != len(EXPORTS) * row.size:
        raise AssertionError('incomplete workload results from Node')
    return {name: list(zip(seeds, row.unpack_from(results, i * row.size)))
            for i, name in enumerate(EXPORTS)}


def main():
    lib = state_api()
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        wasm = compile_workloads(tmp)
        tests = vectors(wasm)
        module = Module(lib, stack, wasm)
        instance = module.instance()
        module.link(tests)
        for name, pairs in tests.items():
            for seed, expected in pairs:
                module.check(instance, name, [seed], expected)
            print(f'{name}: {len(pairs)} Node results matched x64 JIT and linked AOT')


if __name__ == '__main__':
    main()
