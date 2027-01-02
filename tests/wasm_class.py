"""Exercise byte-class scans and field stores through JIT and linked AOT."""
from contextlib import ExitStack
import ctypes as c
from pathlib import Path
import platform
import struct
import subprocess
import tempfile

from wasm_state import Module, image, state_api


def classes(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'class.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_class.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link(['scan', 'other', 'alias', 'fields', 'adjacent'])
        guest = module.instance()
        size = c.c_size_t()
        addresses = [lib.fw_instance_memory(s, c.byref(size)) for s in (guest, module.aot)]
        assert size.value == 65536
        mask = 0xffffffff

        def run(name, args, data):
            mem = bytearray(65536)
            for at, text in data:
                mem[at:at+len(text)] = text
            original = bytes(mem)
            for p in addresses:
                c.memmove(p, original, len(mem))

            def store(at, value):
                struct.pack_into('<I', mem, at, value & mask)

            trap = 0
            try:
                if name == 'adjacent':
                    def field(offset):
                        return struct.unpack_from('<I', mem, (args[0]+offset) & mask)[0]
                    result = int(field(0) != mask and field(4) == mask)
                elif name == 'fields':
                    dst, start, end, offset = args
                    for delta, value in [(12, 0), (8, end), (4, start), (0, 3)]:
                        store(dst + delta, value)
                    result = (dst + offset) & mask
                    store(result + 12, struct.unpack_from('<I', mem, result + 12)[0] + 1)
                else:
                    base, pos, dst, limit = args
                    while True:
                        byte = mem[(pos + base) & mask]
                        if byte == 36 and name == 'other':
                            result = mask - 2
                            break
                        if byte in (0, 32, 40, 44, 58, 125):
                            result = ((pos << 8) | byte) & mask
                            break
                        if byte < 32 or byte >= 127:
                            store(dst, byte if name == 'alias' else 99)
                            result = mask - 1
                            break
                        pos = (pos + 1) & mask
                        store(dst, pos)
                        if pos == limit:
                            result = ((pos << 8) | byte) & mask
                            break
            except (IndexError, struct.error):
                result, trap = None, 14
            module.check(guest, name, args, result, trap)
            for p in addresses:
                assert c.string_at(p, len(mem)) == mem, (name, args, data)

        for name in ('scan', 'other', 'alias'):
            for i in range(256):
                run(name, [128, 0, 64, 4], [(128, bytes([i]) + b'abc')])
        for args, data in [
            ([0, 0, 1, 9], [(0, b'abcdefghi')]),
            ([0, 0, 65533, 1], [(0, b'}')]),
            ([0, 0, 65533, 1], [(0, b'x')]),
            ([65535, 0, 64, 3], [(65535, b'X')]),
            ([1, mask, 64, 1], [(0, b'AB')]),
            ([mask, 1, 64, 4], [(0, b'abc')]),
            ([0, 0, 64, 9], [(0, b'ab,cd')]),
        ]:
            run('scan', args, data)
        for dst, offset in [(0, 0), (0, 4), (3, mask - 2), (65520, 0),
                            (65521, 0), (0, 65521), (mask, 0)]:
            run('fields', [dst, 17, 41, offset], [(16, b'\xff'*4)])

        for dst in [1, 65528, 65529, 65532, 65533, mask-3]:
            for first in [1, mask]:
                for second in [1, mask]:
                    data = struct.pack('<II', first, second)[:max(0, 65536-dst)]
                    run('adjacent', [dst, 0, 0, 0], [(dst, data)])

        if platform.machine() == 'x86_64':
            def code(name):
                return image(lib, module.programs[name])[0]
            assert bytes.fromhex('41837c3d04ff') in code('adjacent')
            # The byte classifier replaces the indirect jump. An unrelated
            # table edge or an aliased saved cursor requires the fallback.
            assert bytes.fromhex('40807c080001') in code('scan')
            assert b'\xff\xe0' in code('other') and b'\xff\xe0' in code('alias')
            assert bytes.fromhex('4183443d0c01') in code('fields')
            assert code('fields').count(bytes.fromhex('4939ce')) == 2
        print('byte classes: JIT and AOT scans, fallback, aliasing and field stores passed')


if __name__ == '__main__':
    classes(state_api())
