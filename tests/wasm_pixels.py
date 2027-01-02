"""Verify full memory effects, including writes before an out-of-bounds trap."""

from contextlib import ExitStack
import ctypes as c
from pathlib import Path
import platform
import struct
import subprocess
import tempfile

from wasm_state import Module, image, state_api


def reference(name, base, skip, step, selector):
    ram = bytearray(65536)
    offset = 0
    rgba = [17, 34, 51, 68]
    run = c.c_int32(selector).value
    while True:
        if name == 'runs':
            if run > 0:
                run -= 1
            else:
                run += 1
                rgba = [(v + run) & 255 for v in rgba]
                ram[17:21] = bytes(rgba)
        else:
            rgba[0] += selector == 0
            rgba[1] += selector == 1
            if step >= 3:
                ram[17:21] = bytes(rgba)
        ptr = (base + offset) & 0xffffffff
        for delta in (0, 2, 1, 3):
            if delta == 3 and skip:
                break
            address = (ptr + delta) & 0xffffffff
            if address >= len(ram):
                return ram, None, 14
            ram[address] = rgba[delta]
        offset += step
        if offset >= 12:
            if name == 'runs':
                ptr = (ptr + run + offset) & 0xffffffff
            return ram, ptr, 0


def read_tags(ram, base, pos, optional, red_offset):
    alpha, blue, green, red = 999, 0, 0, 0
    try:
        for _ in range(2):
            tag = ram[(base + pos) & 0xffffffff]
            if tag not in (41, 42):
                red = 1234
                continue
            if tag == 42:
                alpha = ram[(optional + pos) & 0xffffffff]
            blue = ram[(base + 3 + pos) & 0xffffffff]
            green = ram[(base + 2 + pos) & 0xffffffff]
            red = ram[(base + red_offset) & 0xffffffff]
            pos = (pos + (7 if tag == 41 else 8)) & 0xffffffff
            tag = 0
    except IndexError:
        return None, 14
    struct.pack_into('<5I', ram, 64, alpha, blue, green, red, tag)
    return pos, 0


def check_tags(module, guest, memory):
    count = 0
    # The shorter record must succeed with an inaccessible optional byte.
    # A default tag reads no fields, even if every field would trap.
    layouts = (
        (320, 2, 333, 3),
        (320, 2, 65534, 3),       # optional byte beyond memory
        (320, 2, 65533, 3),       # optional byte at the last address
        (320, 2, 333, 65536),     # red beyond memory
        (65531, 2, 333, 3),       # blue beyond memory
        (65533, 2, 65534, 3),     # tag at the last address
        (65534, 2, 333, 3),       # tag beyond memory
        (401, 0xffffffff, 409, 0xffffffff),  # cursor wraps on advance
        (0xffffffff, 2, 0xffffffff, 2),      # field addresses wrap
    )
    for args in layouts:
        base, pos, _, _ = args
        for first in range(256):
            for second in ((41, 42, 255) if first in (41, 42) else (255,)):
                ram = bytearray(range(256)) * 256
                start = (base + pos) & 0xffffffff
                if start < len(ram):
                    ram[start] = first
                following = start + (7 if first == 41 else 8)
                if following < len(ram):
                    ram[following] = second
                for address in memory:
                    c.memmove(address, bytes(ram), len(ram))
                result, trap = read_tags(ram, *args)
                module.check(guest, 'tags', list(args), result, trap)
                for address in memory:
                    assert c.string_at(address, len(ram)) == ram, (args, first, second)
                count += 1
    return count


def main():
    lib = state_api()
    lib.fw_instance_memory.argtypes = [c.c_void_p, c.POINTER(c.c_size_t)]
    lib.fw_instance_memory.restype = c.c_void_p
    with ExitStack() as stack, tempfile.TemporaryDirectory() as tmp:
        wasm = Path(tmp) / 'channels.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_pixels.fi', wasm], check=True)
        module = Module(lib, stack, wasm.read_bytes())
        module.link(['paint', 'runs', 'tags'])
        guest = module.instance()
        size = c.c_size_t()
        memory = [lib.fw_instance_memory(i, c.byref(size)) for i in (guest, module.aot)]
        assert size.value == 65536 and all(memory)
        count = 0
        for name in ('paint', 'runs'):
            for base in (0, 16, 17, 18, 65524, 65525, 65532, 65533, 65534, 65535, 0xffffffff):
                for skip in (0, 1):
                    for step in (2, 3, 4, 12):
                        for selector in (0, 1, 2, 7, 0xffffffff, 0x80000000):
                            args = [base, skip, step, selector]
                            expected, result, trap = reference(name, *args)
                            for address in memory:
                                c.memset(address, 0, size.value)
                            module.check(guest, name, args, result, trap)
                            for address in memory:
                                assert c.string_at(address, size.value) == expected, args
                            count += 1
        tags = check_tags(module, guest, memory)
        if platform.machine() == 'x86_64':
            code = image(lib, module.programs['paint'])[0]
            assert code.count(bytes.fromhex('488d4f04')) == 1  # Shared check on descending stores.
            assert bytes.fromhex('4889f983f900') in code  # The short switch uses rcx.
            code = image(lib, module.programs['runs'])[0]
            assert bytes.fromhex('4183ef01') in code  # Decrement the pinned run counter.
            code = image(lib, module.programs['tags'])[0]
            # Select both the safe load address and the preserved alpha value.
            assert code.count(bytes.fromhex('480f44cf')) == 2
        print(f'{count} channel stores and {tags} tag cases passed in JIT and linked AOT')


if __name__ == '__main__':
    main()
