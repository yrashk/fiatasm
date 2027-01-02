#!/usr/bin/env python3
"""Replay the actual timed x64 Wasm batches in JIT and linked AOT.

Use the same toolchain and caches as wasm_clang_bench.py,
wasm_projects_bench.py and wasm_real_bench.py. All reference vectors are
regenerated with Node. This script does not collect timings.
"""
import argparse
from contextlib import ExitStack
import ctypes as c
from pathlib import Path
import tempfile

import wasm_clang_bench as bench
import wasm_projects_bench as projects
import wasm_real_bench as real
from wasm_state import Module, state_api


def check(lib, raw, name, inputs, expected, count, pages, output):
    with ExitStack() as stack:
        module = Module(lib, stack, raw)
        field = 'batch_' + name
        module.link([field])
        guest = module.instance()
        buffers = []
        for state in (guest, module.aot):
            start = lib.fw_instance_grow(state, pages) * 65536
            size = c.c_size_t()
            ptr = lib.fw_instance_memory(state, c.byref(size))
            if not ptr or start < 0 or len(inputs) > output or start+output+len(expected) > size.value:
                raise ValueError('invalid guest memory range')
            c.memmove(ptr + start, inputs, len(inputs))
            c.memset(ptr + start + output, 0xa5, len(expected))
            buffers.append((ptr + start + output, start))
        if buffers[0][1] != buffers[1][1]:
            raise AssertionError('inconsistent initial memory size')
        module.check(guest, field, [start], count)
        for address, _ in buffers:
            if c.string_at(address, len(expected)) != expected:
                raise AssertionError(f'{field} differs from Node')
        print(f'{field} matched {len(expected)} bytes in JIT and linked AOT')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library', type=Path, default=bench.ROOT/'build/libfiatwasm.so')
    parser.add_argument('--projects', type=Path, default=bench.ROOT/'build/wasm-projects')
    parser.add_argument('--real', type=Path, default=bench.ROOT/'build/wasm-real')
    parser.add_argument('--offline', action='store_true')
    args = parser.parse_args()
    lib = state_api(args.library.resolve())
    lib.fw_instance_grow.argtypes = [c.c_void_p, c.c_uint32]
    lib.fw_instance_grow.restype = c.c_int
    with tempfile.TemporaryDirectory() as tmp:
        for group, exports, repeat in [
                ('workloads', dict.fromkeys(bench.wasm_workloads.EXPORTS, (32, 1)), 1),
                ('scalar', bench.wasm_clang.EXPORTS, 16)]:
            source, raw = bench.fixtures(Path(tmp), group, exports, repeat)
            for name, inputs, expected in bench.vectors(source, exports):
                check(lib, raw, name, inputs, expected, bench.COUNT*repeat, 4, bench.OUT)
    for name in projects.SOURCES:
        raw, inputs, expected, _ = projects.prepare(name, args.projects, args.offline)
        check(lib, raw, name, inputs, expected, projects.ROWS, 4, bench.OUT)
    for name in real.INPUTS:
        raw, inputs, expected, _ = real.prepare(name, args.real, args.offline)
        check(lib, raw, name, inputs, expected, 1, real.PAGES, real.OUTPUT)


if __name__ == '__main__':
    main()
