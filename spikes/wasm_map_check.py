#!/usr/bin/env python3
"""Check scalar map selection, results and writes in JIT and linked AOT.

Run with the toolchain used by wasm_clang_bench.py. Vary the row count,
output offset and callee bodies independently of the timing fixtures.
"""
import argparse
from contextlib import ExitStack
import ctypes as c
import math
from pathlib import Path
import random
import struct
import tempfile
from unittest.mock import patch

import wasm_clang_bench as bench
from wasm_state import Module, image, state_api

MARKERS = dict(mul_add64='480fafc2', minimum64='480f4dc2', gcd='0fbcc8d3e8',
               quotient='660f5ec1', popcnt='660f72d101', sum='480fafc248c1e801')


def reference(name, x, y=0):
    if name == 'mul_add64':
        return x*y + 37
    if name == 'minimum64':
        return min(c.c_int64(x).value, c.c_int64(y).value)
    if name == 'popcnt':
        return x.bit_count()
    if name == 'sum':
        return x*(x-1)//2
    if name == 'gcd':
        return math.gcd(x, y)
    if name == 'different':
        return x ^ y
    assert name == 'quotient'
    x, y = c.c_int32(x).value, c.c_int32(y).value
    if not y or (x == -2147483648 and y == -1):
        return 0
    return (abs(x)//abs(y)) * (-1 if (x < 0) != (y < 0) else 1)


def check(lib, rows, offset):
    exports = dict(bench.wasm_clang.EXPORTS, different=(32, 2))
    source = bench.wasm_clang.SOURCE.replace('x * y + 1', 'x * y + 37')
    source += '\nu32 different(u32 x, u32 y) { return x ^ y; }\n'
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        with patch.multiple(bench, COUNT=rows, OUT=offset), patch.object(bench.wasm_clang, 'SOURCE', source):
            _, raw = bench.fixtures(Path(tmp), 'scalar', exports, 2)
        module = Module(lib, stack, raw)
        module.link(['batch_' + name for name in exports])
        guest = module.instance()
        size = c.c_size_t()
        bases = [lib.fw_instance_memory(g, c.byref(size)) for g in (guest, module.aot)]
        for name, (bits, arity) in exports.items():
            field = 'batch_' + name
            width = bits//8
            mask = (1 << bits)-1
            word = struct.Struct('<I' if width == 4 else '<Q')
            args = struct.Struct('<' + word.format[1:]*arity)
            edges = (0, 1, mask, mask-1, mask//2, mask//2+1, mask//2+2, 2, 3, 65536)
            rng = random.Random(123)
            # Check ordinary inputs, signed division replay, partial writes
            # and recovery in the same pair of instances.
            for base, special in [(7, False), (31, True),
                                  (size.value-offset-2*width, True), (1, False)]:
                mem = bytearray(b'\xa5' * size.value)
                for i in range(rows):
                    at = base + i*args.size
                    if at + args.size > len(mem):
                        break
                    values = [rng.getrandbits(bits) for _ in range(arity)]
                    if special and i < len(edges)**2:
                        values = [edges[i//len(edges)], edges[i%len(edges)]][:arity]
                    args.pack_into(mem, at, *values)
                for ptr in bases:
                    c.memmove(ptr, bytes(mem), len(mem))
                trap = 0
                try:
                    for _ in range(2):
                        for i in range(rows):
                            values = args.unpack_from(mem, base+i*args.size)
                            word.pack_into(mem, base+offset+i*width, reference(name, *values) & mask)
                except struct.error:
                    trap = 14
                module.check(guest, field, [base], None if trap else rows*2, trap)
                for ptr in bases:
                    assert c.string_at(ptr, len(mem)) == mem, (name, rows, offset, base)
            if rows == 256:
                code = image(lib, module.programs[field])[0]
                if name in MARKERS:
                    assert bytes.fromhex(MARKERS[name]) in code, name
                else:
                    assert bytes.fromhex(MARKERS['quotient']) not in code
    print(f'{rows} rows, output +{offset}: all seven maps passed JIT and linked AOT')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library', type=Path, default=Path('build/libfiatwasm.so'))
    lib = state_api(parser.parse_args().library.resolve())
    for rows, offset in [(256, 8192), (257, 8192), (256, 16)]:
        check(lib, rows, offset)
