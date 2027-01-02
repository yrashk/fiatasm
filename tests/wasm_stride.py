"""Differential checks for signed-count scans through JIT and linked AOT."""
from contextlib import ExitStack
import ctypes as c
from pathlib import Path
import platform
import struct
import subprocess
import tempfile

from wasm_state import Module, image, state_api


def strides(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'stride.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_stride.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        names = ['pair', 'tag', 'forward', 'wide', 'escape']
        module.link(names)
        guest = module.instance()
        size = c.c_size_t()
        pointers = [lib.fw_instance_memory(s, c.byref(size)) for s in (guest, module.aot)]
        assert size.value == 65536
        mask = 0xffffffff

        def run(name, start, n, words):
            mem = bytearray(65536)
            for at, value in words:
                struct.pack_into('<I', mem, at, value)
            for p in pointers:
                c.memmove(p, bytes(mem), len(mem))

            mark = {'forward': 42, 'wide': 255}.get(name, mask)
            ptr, count = start, n
            trap = 0

            def field(offset):
                return struct.unpack_from('<I', mem, (ptr+offset) & mask)[0]

            try:
                while True:
                    off = 4 if name == 'tag' else 0
                    if not off or field(0) in (1, 2):
                        if field(off) != mark and (field(off+4) == mark or name == 'escape'):
                            break
                    ptr = (ptr + (8 if name == 'forward' else -16)) & mask
                    count = (count - 1) & mask
                    if not 0 < count < 0x80000000:
                        break
                result = (7*ptr + count) & mask
            except struct.error:
                result, trap = None, 14
            module.check(guest, name, [start, n], result, trap)
            for p in pointers:
                assert c.string_at(p, len(mem)) == mem

        for name in names:
            for n in [0, 1, 2, 3, 4, 5, 0x80000000, mask]:
                run(name, 49, n, [(53, mask), (33, 1), (37, mask), (41, mask),
                                  (17, 2), (21, 255), (25, mask), (69, 42)])
                run(name, 48, n, [])
            for ptr in [0, 15, 65525, 65528, 65532, 65533, mask-3]:
                run(name, ptr, 2, [])
        # First miss then only the first field of the next record is readable.
        run('forward', 65524, 2, [(65532, 42)])
        run('forward', 65524, 2, [])
        run('pair', 65532, 2, [(65532, mask), (65520, mask)])
        run('tag', 65532, 2, [(65532, 1)])
        if platform.machine() == 'x86_64':
            for name in names:
                code = image(lib, module.programs[name])[0]
                # Decrement and test the 32-bit countdown in esi.
                assert (bytes.fromhex('83c6ff4085f6') in code) == (name in names[:3]), name
        print('record scans: JIT and AOT stride, tag, signed countdown and boundaries passed')


if __name__ == '__main__':
    strides(state_api())
