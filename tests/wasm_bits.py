"""Differential checks for MSB-first bit readers and circular window copies.

Run python3 tests/wasm_bits.py after building build/fiat0 and build/libfiatwasm.so.
"""

from contextlib import ExitStack
import ctypes as c
from pathlib import Path
import platform
import random
import struct
import subprocess
import tempfile

from wasm_state import Module, image, state_api

MASK = (1 << 32) - 1
READERS = {'octet': (2, 11, 12, 13), 'padded': (7, 22, 30, 32)}
WINDOWS = {'ring': (255, 8), 'small': (15, 3)}


def read_bits(mem, layout, base, mask, available):
    pos, octet, bit, data = layout
    tested = result = current = after = 0
    left = 8
    while left:
        if mask & 255:
            current = mem[base + octet]
            tested = mask
        else:
            mask = available & 65535
            if not mask:
                break
            tested = struct.unpack_from('<H', mem, base + pos)[0]
            after = tested + 1
            struct.pack_into('<H', mem, base + pos, after & 65535)
            current = mem[(base + tested + data) & MASK]
            mem[base + octet] = current
            tested = 128
            if (after & 65535) == mask:
                available = 0
                struct.pack_into('<I', mem, base, 0)
        mask = (tested >> 1) & 127
        mem[base + bit] = mask
        result = (result << 1) | bool(tested & current & 255)
        left -= 1
    return mask, available, tested, result, left, current, after


def copy_window(mem, layout, ring, head, distance, length, dest, base, count):
    limit, offset = layout
    while True:
        byte = mem[(ring + ((head - distance) & limit)) & MASK]
        index = struct.unpack_from('<I', mem, length)[0]
        struct.pack_into('<I', mem, length, (index + 1) & MASK)
        mem[(dest + index) & MASK] = byte
        previous = struct.unpack_from('<H', mem, base + offset)[0]
        head = previous + 1
        struct.pack_into('<H', mem, base + offset, head & 65535)
        mem[(ring + (previous & limit)) & MASK] = byte
        count = (count - 1) & MASK
        if not count:
            return head, count, byte, previous


def bits(lib):
    rng = random.Random(278)
    guards = rng.randbytes(65536)
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'bits.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_bits.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link([*READERS, *WINDOWS])
        guest = module.instance()
        pointers = []
        for state in (guest, module.aot):
            size = c.c_size_t()
            ptr = lib.fw_instance_memory(state, c.byref(size))
            assert ptr and size.value == len(guards)
            pointers.append(ptr)

        def check(name, args, initial):
            # Check all memory even on failure. A checked load may trap
            # after an earlier counter or mask store has become visible.
            mem = bytearray(initial)
            trap = 0
            try:
                if name in READERS:
                    result = read_bits(mem, READERS[name], *args)
                else:
                    result = copy_window(mem, WINDOWS[name], *args)
            except (IndexError, struct.error):
                result = (123,) * (7 if name in READERS else 4)
                trap = 14
            for ptr in pointers:
                c.memmove(ptr, bytes(initial), len(initial))
            module.check(guest, name, args, result, trap)
            for ptr in pointers:
                assert c.string_at(ptr, len(mem)) == mem, (name, args)

        for name, (pos, octet, bit, data) in READERS.items():
            for base in (0, 31, 65536-data-1, 65536-data, 65535-octet, 65535, MASK):
                for mask in (0, 1, 2, 4, 8, 16, 32, 64, 128, 255, 0xffffff80, 0xffffff01):
                    for left in (0, 1, 2, 65536, 65537):
                        mem = bytearray(guards)
                        if base + pos + 2 <= len(mem):
                            struct.pack_into('<H', mem, base + pos, 0)
                        check(name, [base, mask, left], mem)
            for mask in range(256):
                mem = bytearray(guards)
                index = rng.randrange(128)
                struct.pack_into('<H', mem, pos, index)
                mem[octet] = rng.randrange(256)
                mem[data + index] = rng.randrange(256)
                check(name, [0, mask, index + 1], mem)

        for name, (limit, offset) in WINDOWS.items():
            def window(head, distance, count, ring=128, length=4, dest=512,
                       base=32, index=3, cursor=None):
                mem = bytearray(guards)
                if length + 4 <= len(mem):
                    struct.pack_into('<I', mem, length, index)
                if base + offset + 2 <= len(mem):
                    struct.pack_into('<H', mem, base + offset, head if cursor is None else cursor)
                check(name, [ring, head, distance, length, dest, base, count], mem)

            for head in (0, 1, limit, limit+1, 65534, 65535):
                for distance in (0, 1, 7, limit, MASK):
                    for count in (1, 2, 16, limit+3):
                        window(head, distance, count)
            # Aliased ranges, noncanonical head, wrapping output, invalid
            # indices, and stores at the end of the final page.
            window(7, 2, 9, dest=128)
            window(0, 1, 5, ring=32+offset)
            window(3, 2, 6, length=32+offset)
            window(8, 1, 8, cursor=3)
            window(4, 2, 9, dest=MASK-1)
            window(4, 1, 9, index=MASK)
            window(7, 1, 4, ring=MASK-5)
            window(0, 0, 1, length=65534)
            window(4, 3, 1, base=65535)
            for count in (0, 1, 2, 3, MASK):
                window(7, 1, count, dest=65531)

        # The u16 position store wraps, but its i32 local reaches 65536.
        lib.fw_instance_grow.argtypes = [c.c_void_p, c.c_uint32]
        lib.fw_instance_grow.restype = c.c_int
        for i, state in enumerate((guest, module.aot)):
            assert lib.fw_instance_grow(state, 1) == 1
            size = c.c_size_t()
            pointers[i] = lib.fw_instance_memory(state, c.byref(size))
            assert pointers[i] and size.value == 131072
        for name, (pos, _, _, _) in READERS.items():
            mem = bytearray(guards * 2)
            struct.pack_into('<H', mem, pos, 65535)
            check(name, [0, 32, 1], mem)

        if platform.machine() == 'x86_64':
            for name, (program, _) in module.linked.items():
                native, _ = image(lib, program)
                # BSR rcx,rcx for bit length or MOVZX eax,[rdi+rsi] in the window.
                pattern = '480fbdc9' if name in READERS else '0fb60437'
                assert bytes.fromhex(pattern) in native, name
        print('MSB-first reads and circular copies passed in JIT and linked AOT')


if __name__ == '__main__':
    bits(state_api())
