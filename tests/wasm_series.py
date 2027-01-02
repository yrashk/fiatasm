"""Exercise x64 affine stores and polynomial folds in JIT and linked AOT."""

from contextlib import ExitStack
import ctypes as c
from pathlib import Path
import platform
import random
import struct
import subprocess
import tempfile

from wasm_state import Module, image, state_api

MASK = 0xffffffff
GROUP = {'bytes': 4, 'half': 4, 'poly': 4, 'lookup': 2, 'edge': 2, 'reduce': 2, 'wide': 2}


def stream(memory, name, base, state, index, limit):
    group = GROUP[name]
    while True:
        address = base if name in ('half', 'poly') else (base + index) & MASK
        for j in range(group):
            if name == 'poly':
                value = struct.unpack_from('<H', memory, (address + 2*j) & MASK)[0]
                state = (state * -19 + value) & MASK
                continue
            state = (state * -19 - 77) & MASK
            if name == 'half':
                struct.pack_into('<H', memory, (address + 2*j) & MASK, (state >> 2) & 65535)
                continue
            if name == 'bytes':
                value = state >> 9
            elif name in ('lookup', 'edge'):
                value = memory[(33 if name == 'lookup' else 65529) + (state >> 28)]
            else:
                value = (state >> (8 if name == 'reduce' else 1)) % 71 - 23
            memory[(address + j) & MASK] = value & 255
        if name in ('half', 'poly'):
            base = address = (base + 8) & MASK
        index = (index + group) & MASK
        if index == limit:
            return address, state, index


def signed(memory, address, state, ch, unused):
    while True:
        state = (32767 * state + ((ch + 128) & 255) - 128) & MASK
        ch = memory[address]
        address = (address + 1) & MASK
        if not ch:
            return address, state, ch


def series(lib):
    rng = random.Random(278)
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'series.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_series.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link([*GROUP, 'signed'])
        guest = module.instance()
        pointers = []
        for state in (guest, module.aot):
            size = c.c_size_t()
            ptr = lib.fw_instance_memory(state, c.byref(size))
            assert ptr and size.value == 65536
            pointers.append(ptr)

        def check(name, args, initial):
            expected = bytearray(initial)
            try:
                result = (signed(expected, *args) if name == 'signed'
                          else stream(expected, name, *args))
                trap = 0
            except (struct.error, IndexError):
                result, trap = (123,) * 3, 14
            for ptr in pointers:
                c.memmove(ptr, initial, len(initial))
            module.check(guest, name, args, result, trap)
            for ptr in pointers:
                assert c.string_at(ptr, len(initial)) == expected, (name, args)

        guards = rng.randbytes(65536)
        for name, group in GROUP.items():
            for seed in [0, 1, MASK, 1 << 31, *[rng.getrandbits(32) for _ in range(13)]]:
                # Include overlapping lookup tables and partial writes at the edge.
                for base in (0, 1, 33, 35, 65528, 65533, 65535, MASK):
                    for index in (0, MASK-3):
                        check(name, [base, seed, index, (index + group*7) & MASK], guards)
            # An unreachable or equal limit still executes complete groups until a trap.
            for limit in (0, 1):
                check(name, [65524, MASK, 0, limit], guards)
        for length in range(41):
            data = bytes(rng.randrange(1, 256) for _ in range(length))
            for base in (13, 65535-length, 65536-length):
                initial = (guards[:base] + data + b'\0' + guards[base+length+1:])[:65536]
                for ch in (0, 128, MASK):
                    check('signed', [base, MASK, ch, 0], initial)

        if platform.machine() == 'x86_64':
            for name, (program, _) in module.linked.items():
                code, _ = image(lib, program)
                # PMADDWD, a fourth power coefficient or a two-element stride test.
                pattern = ('660ff5c4' if name == 'signed' else
                           '11fd0100' if GROUP[name] == 4 else '48f7c201000000')
                assert bytes.fromhex(pattern) in code, name
        print('grouped affine streams and signed and unsigned polynomial folds passed')


if __name__ == '__main__':
    series(state_api())
