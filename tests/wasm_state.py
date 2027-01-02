"""Test instance isolation, shared state across calls and Wasm memory scripts."""

import argparse
from contextlib import ExitStack
import ctypes as c
import json
import platform
from pathlib import Path
import subprocess
import tempfile

from wasm_integer import image, library
from wasm_suite import inventory

STATE = ('memory_size', 'float_memory', 'address', 'store', 'align',
         'memory_init', 'memory_fill', 'memory_copy', 'memory_redundancy',
         'memory_trap', 'endianness', 'stack', 'skip-stack-guard-page',
         'fac', 'const', 'unwind', 'labels', 'ref_null', 'ref_is_null',
         'table_get', 'table_set', 'table_size', 'table_fill', 'bulk', 'br_table',
         'return', 'unreachable', 'select', 'load', 'nop', 'f32_cmp', 'f64_cmp',
         'f32_bitwise', 'f64_bitwise', 'f32', 'f64', 'conversions', 'float_misc',
         'float_literals', 'memory', 'local_get', 'local_set', 'local_tee', 'func',
         'traps', 'br', 'br_if', 'block', 'loop', 'if', 'call', 'float_exprs',
         'forward', 'switch', 'comments', 'unreached-valid', 'call_indirect', 'func_ptrs', 'names', 'exports',
         'left-to-right')


def state_api(path=None):
    lib = library(path)
    ptr = c.c_void_p
    size = c.c_size_t
    out = c.POINTER(ptr)
    for func, params in [(lib.fw_module_new, [ptr, size, out]),
                         (lib.fw_instance_new, [ptr, out]),
                         (lib.fw_export, [ptr, ptr, size, out])]:
        func.argtypes = params
        func.restype = c.c_char_p
    for release in (lib.fw_module_free, lib.fw_instance_free):
        release.argtypes = [ptr]
        release.restype = None
    lib.fw_instance_memory.argtypes = [ptr, c.POINTER(size)]
    lib.fw_instance_memory.restype = ptr
    lib.fw_global_get.argtypes = [ptr, ptr, size, c.POINTER(c.c_uint64)]
    lib.fw_global_get.restype = c.c_char_p
    lib.fw_global_read.argtypes = [*lib.fw_global_get.argtypes, size]
    lib.fw_global_read.restype = c.c_char_p
    lib.fw_invoke.argtypes = [ptr, *lib.fw_call.argtypes]
    lib.fw_invoke.restype = c.c_int
    lib.fw_function.argtypes = [ptr, c.c_uint32, c.c_int, out]
    lib.fw_function.restype = c.c_char_p
    lib.fw_register.argtypes = [ptr, ptr, ptr, ptr]
    lib.fw_register.restype = c.c_char_p
    lib.fw_export_aot.argtypes = lib.fw_export.argtypes
    lib.fw_export_aot.restype = c.c_char_p
    lib.fw_linked.argtypes = [ptr, ptr, ptr, *lib.fw_call.argtypes[1:]]
    lib.fw_linked.restype = c.c_int
    lib.fw_invoke_many.argtypes = [*lib.fw_linked.argtypes, size]
    lib.fw_invoke_many.restype = c.c_int
    return lib


def own(stack, release, create, *args):
    value = c.c_void_p()
    error = create(*args, c.byref(value))
    if error:
        raise ValueError(error.decode())
    stack.callback(release, value)
    return value


class Module:
    def __init__(self, lib, stack, data):
        self.lib, self.stack = lib, stack
        self.handle = own(stack, lib.fw_module_free, lib.fw_module_new, data, len(data))
        self.programs = {}
        self.linked = {}

    def link(self, names, start=None):
        # Keep the instance layout private. Link just the machine-code bytes.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            assembly = ['.text']
            if start:
                (root / 'init.bin').write_bytes(image(self.lib, start)[0])
                assembly += ['.globl init_guest', 'init_guest:', '.incbin "init.bin"']
            for i, name in enumerate(names):
                if isinstance(name, int):
                    program = own(self.stack, self.lib.fw_free, self.lib.fw_function,
                                  self.handle, name, 0)
                else:
                    field = name.encode()
                    program = own(self.stack, self.lib.fw_free, self.lib.fw_export_aot,
                                  self.handle, field, len(field))
                self.linked[name] = program, f'entry{i}'
                code, _ = image(self.lib, program)
                (root / f'{i}.bin').write_bytes(code)
                assembly += [f'.globl entry{i}', f'entry{i}:', f'.incbin "{i}.bin"']
            assembly.append('.section .note.GNU-stack,"",@progbits')
            (root / 'guest.s').write_text('\n'.join(assembly) + '\n')
            subprocess.run(['cc', '-nostdlib', '-shared', 'guest.s', '-o', 'guest.so'],
                           cwd=root, check=True)
            self.guest = c.CDLL(str(root / 'guest.so'))
        self.aot = self.instance()

    def instance(self):
        return own(self.stack, self.lib.fw_instance_free, self.lib.fw_instance_new, self.handle)

    def check(self, instance, name, args, expected, trap=0):
        if name not in self.programs:
            field = name.encode()
            self.programs[name] = own(self.stack, self.lib.fw_free, self.lib.fw_export,
                                      self.handle, field, len(field))
        if not isinstance(expected, tuple):
            expected = (123 if expected is None else expected,)
        inputs = (c.c_uint64 * len(args))(*args)

        def invoke(state, program, entry):
            result = (c.c_uint64 * len(expected))(*([123] * len(expected)))
            status = self.lib.fw_invoke_many(state, program, entry, inputs, len(args),
                                             result, len(result))
            return status, tuple(result)

        actual = invoke(instance, self.programs[name], None)
        if self.linked:
            program, symbol = self.linked[name]
            if image(self.lib, program) != image(self.lib, self.programs[name]):
                raise AssertionError(f'{name}: AOT and JIT images differ')
            if invoke(self.aot, program, getattr(self.guest, symbol)) != actual:
                raise AssertionError(f'{name}{args}: AOT and JIT results differ')
        if actual[0] != trap or not all(matches(a, e) for a, e in zip(actual[1], expected)):
            raise AssertionError(f'{name}{args}: got {actual}, expected {(trap, expected)}')


def smoke(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'state.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_state.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        # Move the active segment to offset -1, still a one-byte signed LEB.
        bad = bytearray(path.read_bytes())
        assert bad[-5:] == bytes([0x41, 0, 0x0b, 1, 42])
        bad[-4] = 0x7f
        invalid = Module(lib, stack, bytes(bad))
        try:
            invalid.instance()
        except ValueError as error:
            assert str(error) == 'out of bounds memory access'
        else:
            raise AssertionError('out-of-bounds initializer accepted')
        a, b = module.instance(), module.instance()
        module.check(a, 'read', [0], 49)
        module.check(a, 'update', [0], 8)
        module.check(a, 'read', [0], 28)
        module.check(b, 'read', [0], 49)
        module.check(a, 'update', [65536], None, 14)
        module.check(a, 'read', [0], 29)  # global update survives the store trap
        module.check(a, 'grow', [1], 1)
        module.check(a, 'read', [65536], 9)
        module.check(a, 'grow', [1], 0xffffffff)
        module.check(b, 'read', [65536], None, 14)
        other = Module(lib, stack, path.read_bytes()).instance()
        module.check(other, 'read', [0], None, -1)
        print('state: instance isolation, data, globals, growth and trap recovery passed')


def registers(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'registers.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_registers.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link(['mix', 'write', 'wide', 'spill'])
        guest = module.instance()
        mask = (1 << 32) - 1
        for value in [*range(256), 1 << 31, mask - 1, mask]:
            x, total = value, 0
            for i in range(5, 0, -1):
                x = (((x ^ i) * -3) | int(x != i)) & mask
                total = (total + x) & mask
            module.check(guest, 'mix', [value], total)
            module.check(guest, 'spill', [value], (value + 1) & mask)
        for address in [0, 65531, 65532, mask, 3]:
            valid = address <= 65531
            module.check(guest, 'write', [address], mask if valid else None, 0 if valid else 14)
            module.check(guest, 'wide', [address], None, 14)
        print('registers: comparisons, wrapping, unaligned memory, traps and fallback passed')


def cached_operands(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'cache.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_cache.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link(['deep', 'table', 'zero', 'remainder', 'fold', 'signed_byte'])
        guest = module.instance()
        mask = (1 << 32) - 1
        targets = [42, 13, 42, 13, 13, 42]
        for x in [*range(130), 65520, 65521, 65522, 1 << 31, mask-3, mask-2, mask-1, mask]:
            signed = ((x & 255) ^ 128) - 128
            module.check(guest, 'signed_byte', [x], (3 * signed + 3) & mask)
            folded = ((x - 256) ^ -129) if x <= 127 else ((x & 127) | (1 << 31))
            module.check(guest, 'fold', [x], folded & mask)
            module.check(guest, 'deep', [x], ((2*x + 62) << 3) & mask)
            module.check(guest, 'table', [x], targets[x] if x < len(targets) else 99)
            module.check(guest, 'zero', [x], None, 12)
            rem = ((x % 26 + x % 65521) ^ (x % (mask-2))) + x % 32768
            module.check(guest, 'remainder', [x], rem & mask)
        # The old linear chain has six comparisons and no indirect jump.
        code, _ = image(lib, module.programs['table'])
        if platform.machine() == "x86_64":
            assert b'\xff\xe0' in code, "expected indexed dispatch through rax"
        print('register cache: spills, local snapshots, table bounds and remainders passed')


def pinned_local(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'pinned.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_pin.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link(['pinned', 'nested', 'fallback', 'edge', 'past', 'pinned_edge',
                     'store_edge', 'store_past', 'store_add', 'store_shift'])
        guest = module.instance()
        for x in [0, 65519, 65520, 0xffffffff, 0xfffffff0, 5]:
            index = (x + 16) & 0xffffffff
            if index >= 65536:
                module.check(guest, 'pinned', [x], None, 14)
            else:
                module.check(guest, 'pinned', [x], 2 * index)
            module.check(guest, 'fallback', [x], 17)
        module.check(guest, 'nested', [20], 210)
        module.check(guest, 'nested', [10000], None, 15)
        module.check(guest, 'nested', [10], 55)
        module.check(guest, 'edge', [1], 42)
        module.check(guest, 'past', [1], None, 14)
        module.check(guest, 'edge', [65536], None, 14)
        module.check(guest, 'pinned_edge', [0xfffffff1], 42)
        module.check(guest, 'pinned_edge', [65520], None, 14)
        module.check(guest, 'store_edge', [1], 43)
        module.check(guest, 'store_edge', [65536], None, 14)
        for name in ('store_past', 'store_add', 'store_shift'):
            module.check(guest, name, [1], None, 14)
            module.check(guest, 'edge', [1], 43)
        if platform.machine() == 'x86_64':
            # The two pushes save r15 with padding. Each remaining exclusive
            # end check compares r14 (memory length) against rcx (end).
            def code(name):
                return image(lib, module.programs[name])[0]
            assert bytes.fromhex('41574157') in code('pinned')
            # Save the host r15 and the recursive caller's r15.
            assert code('nested').count(bytes.fromhex('41574157')) == 2
            assert bytes.fromhex('41574157') not in code('fallback')
            for name, checks in [('edge', 1), ('pinned_edge', 1), ('past', 2),
                                 ('store_edge', 2), ('store_past', 2),
                                 ('store_add', 2), ('store_shift', 2)]:
                assert (code(name).count(bytes.fromhex('4939ce')) +
                        code(name).count(bytes.fromhex('4c39f7'))) == checks, name
        print('pinned local: calls, wraparound, trap recovery and stack fallback passed')


def multilocal(lib):
    mask = 0xffffffff

    def mix(x, y, z, rounds):
        for _ in range(rounds):
            new_x = ((x + y) & mask) ^ z
            x, y, z = new_x, (new_x + z) & mask, (x - y + z) & mask
        return x, y, z

    def nested(x, y, z):
        x, y, z = mix(x, y, z, 4)
        a, b, c = mix(y, z, x, 4)
        inner = ((a - b) & mask) ^ c
        return (((inner + x) ^ y) - z) & mask

    def reference(x, y, z, count):
        for remaining in reversed(range(count)):
            x, y, z = mix(x, y, z, 9)
            if remaining & 1:
                if y < z:
                    x ^= z
                else:
                    z = (z - y) & mask
            else:
                y = (y + nested(z, x, y)) & mask
        return x, y, z

    def leaf(x, y, z, count):
        for remaining in range((count & 255) + 1, 0, -1):
            old_x = x
            x = ((x + y) & mask) ^ remaining
            y = (old_x * x + z) & mask
            z = ((z - y) & mask) ^ x
            y ^= z & remaining
        return x, y, z

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'multilocal.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_multilocal.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link(['mix', 'leaf'])
        guest = module.instance()
        for seed in [(0, 0, 0), (1, 2, 3), (mask, 1, mask - 1),
                     (1 << 31, 0x12345678, 0xdeadbeef), (mask, mask, mask)]:
            for count in [0, 1, 2, 3, 8, 31, 255, 256]:
                args = [*seed, count]
                module.check(guest, 'mix', args, reference(*args))
                module.check(guest, 'leaf', args, leaf(*args))
        print('multiple locals: loop edges, snapshots and nested calls passed')


def transfer(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'transfer.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_transfer.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link(['flags'])
        guest = module.instance()
        values = (0, 1, 6, 7, 255, 65536, 0x7fffffff, 0x80000000, 0xfffffffe, 0xffffffff)
        for x in values:
            for y in values:
                a, b = c.c_int32(x).value, c.c_int32(y).value
                flags = (a < b, a <= b, a > b, a >= b, x < y, x <= y, x > y, x >= y,
                         x == y, x != y)
                result = sum(1 << i for i, taken in enumerate(flags) if not taken)
                module.check(guest, 'flags', [x, y],
                             (result, (x - 7) & 0xffffffff, (x + 0x7fffffff) & 0xffffffff))
        if platform.machine() == 'x86_64':
            code = image(lib, module.programs['flags'])[0]
            assert code.count(bytes.fromhex('4039f7')) == 4  # cmp edi, esi
            assert code.count(bytes.fromhex('4c39cf')) == 6  # cmp rdi, r9
            assert bytes.fromhex('408d77f9') in code         # lea esi, [rdi-7]
        print('transfer: signed and unsigned branches and wrapping offsets passed')


def copy_words(lib):
    lib.fw_instance_grow.argtypes = [c.c_void_p, c.c_uint32]
    lib.fw_instance_grow.restype = c.c_int
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'copy.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_copy.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link(['copy', 'bulk'])
        guest = module.instance()
        module.check(guest, 'copy', [0, 0, 0], (123, 123), 14)
        if platform.machine() == 'x86_64':
            code = image(lib, module.programs['copy'])[0]
            assert bytes.fromhex('498d4ee0') in code, 'expected four-word range guard'
            assert bytes.fromhex('498d4ef8') in code, 'expected single-word fallback'

        def bulk(dst, src, count, length):
            original = bytes(range(128))
            trap = 14 if max(src, dst) + count > length else 0
            expected = bytearray(original)
            if count and not trap:
                expected[dst:dst+count] = original[src:src+count]
            addresses = []
            if length:
                for state in (guest, module.aot):
                    size = c.c_size_t()
                    p = lib.fw_instance_memory(state, c.byref(size))
                    c.memmove(p, original, len(original))
                    addresses.append(p)
            module.check(guest, 'bulk', [dst, src, count], None if trap else count, trap)
            for addr in addresses:
                assert c.string_at(addr, len(original)) == expected, (dst, src, count)

        bulk(0, 0, 0, 0)
        bulk(0, 0, 1, 0)
        if platform.machine() == 'x86_64':
            assert bytes.fromhex('f3a4') in image(lib, module.programs['bulk'])[0]

        def trial(dst, src, limit, length):
            # Sparse model. Only touch the first and last 128 bytes.
            data = dict(zip([*range(128), *range(length - 128, length)], range(256)))
            addresses = []
            for state in (guest, module.aot):
                size = c.c_size_t()
                p = lib.fw_instance_memory(state, c.byref(size))
                assert size.value == length
                c.memmove(p, bytes(range(128)), 128)
                c.memmove(p + length - 128, bytes(range(128, 256)), 128)
                addresses.append(p)
            a, b = dst, src
            while True:
                if max(a, b) + 8 > length:
                    expected, trap = (123, 123), 14
                    break
                word = bytes(data[b+i] for i in range(8))
                data.update(zip(range(a, a+8), word))
                a, b = (a + 8) & 0xffffffff, (b + 8) & 0xffffffff
                if a >= limit:
                    expected, trap = (a, b), 0
                    break
            module.check(guest, 'copy', [dst, src, limit], expected, trap)
            for p in addresses:
                actual = c.string_at(p, 128) + c.string_at(p + length - 128, 128)
                assert actual == bytes(data.values()), (dst, src, limit)

        for state in (guest, module.aot):
            assert lib.fw_instance_grow(state, 1) == 0
        for count in [0, 1, 7, 8, 9, 17, 48]:
            for dst, src in [(3, 0), (0, 3), (0, 0), (64, 0), (0, 64)]:
                bulk(dst, src, count, 65536)
        for args in [(65536, 65536, 0), (65537, 0, 0), (0, 65529, 8),
                     (65529, 0, 8), (0, 0, 0xffffffff)]:
            bulk(*args, 65536)
        for args in [(24, 0, 0), (0, 0, 23), (3, 0, 33), (0, 3, 33),
                     (65528, 0, 65536), (65519, 0, 65536), (0, 65519, 32),
                     (3, 0, 28), (3, 0, 27), (0, 3, 80), (8, 0, 96),
                     (65504, 0, 65536), (65505, 0, 65536), (0, 65505, 32),
                     (0xffffffff, 0, 8), (0, 0xffffffff, 8), (8, 0, 40)]:
            trial(*args, 65536)
        # The runtime reserves address space lazily. No large host copy.
        for state in (guest, module.aot):
            assert lib.fw_instance_grow(state, 65535) == 1
        for args in [(0xfffffff8, 32, 0), (0xfffffff8, 32, 16),
                     (32, 0xfffffff8, 48), (0xfffffff9, 0, 0),
                     (0, 0xffffffe0, 48), (0, 0xffffffe1, 32)]:
            trial(*args, 1 << 32)
        print('copy: overlap, cursor wrap and partial writes before traps passed')


def many(lib):
    """Keep eight hot i32 slots live across loops, nested calls and host calls."""
    from wasm_selfhost import Binding, Host
    import struct

    mask = 0xffffffff
    observed = []
    failure = 0

    @Host
    def adjust(context, slots, memory, size):
        observed.append(slots[0])
        slots[0] = (slots[0] * 19 + 7) & mask
        return failure

    tag = (c.c_uint8 * 1)(0x7f)
    binding = Binding(b'test', b'adjust', tag, tag, 1, 1, adjust, None)
    lib.fw_instance_link.argtypes = [c.c_void_p, c.POINTER(Binding), c.c_size_t,
                                     c.POINTER(c.c_void_p)]
    lib.fw_instance_link.restype = c.c_char_p

    class Many(Module):
        def instance(self):
            return own(self.stack, lib.fw_instance_free, lib.fw_instance_link,
                       self.handle, c.byref(binding), 1)

    def update(words):
        for i in range(8):
            total = words[i] + words[(i + 1) % 8]
            words[i] = (total ^ words[(i + 5) % 8]) & mask

    def reference(name, seed, depth, trace):
        words = [seed ^ (i * 0x1010101) for i in range(1, 9)]
        for _ in range((depth & 7) + 1):
            update(words)
            update(words)
            update(words)
            if name == 'indirect':
                trace.append(words[2])
                words[7] = (words[7] + 19 * words[2] + 7) & mask
            if name == 'nested':
                result, _ = reference('recur', words[2], 3, trace)
                words[7] = (words[7] + result) & mask
        if name == 'recur':
            if depth:
                result, _ = reference(name, words[4], depth - 1, trace)
            else:
                trace.append(words[5])
                result = (19 * words[5] + 7) & mask
            words[1] ^= result
        update(words)
        if name == 'leaf':
            bit = int(bool(words[0] & words[1] & 255))
            words[7] = (words[7] + (bit << (seed & 31))) & mask
        checksum = 0
        for word in words:
            checksum = (checksum * 31 + word) & mask
        return checksum, words

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'many.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_many.fi', path], check=True)
        module = Many(lib, stack, path.read_bytes())
        module.link(['leaf', 'nested', 'recur', 'indirect'])
        if platform.machine() == 'x86_64':
            # MOVD directly from [rbp+disp8] initializes and restores each XMM pin.
            for name, minimum in [('leaf', 1), ('nested', 2), ('recur', 3), ('indirect', 2)]:
                code = image(lib, module.linked[name][0])[0]
                for reg in range(9, 13):
                    opcode = bytes([0x66, 0x44, 0x0f, 0x6e, 0x45 + 8 * (reg - 8)])
                    assert code.count(opcode) >= minimum, (name, reg)
        guest = module.instance()
        memory = []
        for instance in (guest, module.aot):
            size = c.c_size_t()
            address = lib.fw_instance_memory(instance, c.byref(size))
            assert address and size.value >= 32
            memory.append(address)

        def check(name, seed, depth, trap=0):
            trace = []
            if trap == 15:
                result = None
            else:
                result, words = reference(name, seed, depth, trace)
            # The first host callback fails before any frame stores its words.
            expected = bytes([0xa5]) * 32 if trap else struct.pack('<8I', *words)
            for address in memory:
                c.memset(address, 0xa5, 32)
            observed.clear()
            module.check(guest, name, [seed, depth], None if trap else result, trap)
            assert observed == (trace[:1] if trap else trace) * 2, (name, seed, depth)
            for address in memory:
                assert c.string_at(address, 32) == expected, (name, seed, depth)

        for seed in (0, 1, 31, 32, 33, 1 << 31, 0x12345678, 0xdeadbeef, mask):
            for depth in (0, 1, 2, 3, 7, 8, 17):
                for name in module.linked:
                    check(name, seed, depth)
        check('recur', mask, 10000, 15)
        check('recur', mask, 7)
        failure = 101
        check('nested', 123, 3, failure)
        check('indirect', 123, 3, failure)
        failure = 0
        check('nested', 123, 3)
        print('eight locals: loops, direct calls, recursion, callbacks and recovery passed')


def window(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'window.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_window.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link(['pair', 'prefix', 'reuse', 'fold', 'advance'])
        guest = module.instance()
        for addr, data in [(0, [65, 66, 65, 255]), (65532, [252, 253, 65, 4]),
                           (65533, None), (65534, None), (65535, None),
                           (65536, None), (0xffffffff, None), (1, [66, 65, 255, 0])]:
            if data is None:
                module.check(guest, 'prefix', [addr, 0], (123,) * 8, 14)
                continue
            for seed in (0, 0xffffff00):
                sums = tuple((seed + sum(data[:i])) & 0xffffffff for i in (4, 3, 2, 1))
                module.check(guest, 'prefix', [addr, seed], sums * 2)
                folded = (sums[0] + sums[1] + sums[3]) & 0xffffffff
                module.check(guest, 'reuse', [addr, seed], folded)
        for addr in range(5):
            for initial in (0, 128, 0xffffffff):
                h = 0xdeadbeef
                for ch in [initial] + [65, 66, 65, 255][addr:]:
                    signed = ((ch + 128) & 255) - 128
                    h = (h * -19 + signed) & 0xffffffff
                module.check(guest, 'fold', [addr, 0xdeadbeef, initial], (5, h, 0))
        module.check(guest, 'fold', [65534, 0, 1], (123,) * 3, 14)
        # The match result and saved first byte survive both paths.
        for addr, last, expected in [(0, 0, (1, 65)), (2, 0, (0, 65)),
                                     (3, 0, (0, 255)), (4, 0, (99, 0)),
                                     (65534, 66, (1, 65)), (65534, 65, (0, 65)),
                                     (65535, 65, None), (65535, 66, (0, 66)),
                                     (65535, 0, (99, 0)), (65536, 0, None),
                                     (0xffffffff, 0, None), (0, 4, (1, 65))]:
            module.check(guest, 'pair', [addr, last], expected or (123, 123),
                         14 if expected is None else 0)
        # The last pair call stored 4. Replace it with a terminator
        # so the fold can finish at the last byte without looking past it.
        module.check(guest, 'pair', [0, 0], (1, 65))
        module.check(guest, 'fold', [65535, 0, 255], (65536, 0xffffffff, 0))
        for seed in (0, 1, 0x7fffffff, 0x80000000, 0xffffffff):
            x = (seed * -7 - 13) & 0xffffffff
            y = (x * -7 - 13) & 0xffffffff
            for addr in (65534, 65535):
                trap = 14 if addr == 65535 else 0
                module.check(guest, 'advance', [addr, seed], None if trap else y, trap)
                for instance in (guest, module.aot):
                    length = c.c_size_t()
                    base = lib.fw_instance_memory(instance, c.byref(length))
                    assert base and length.value == 65536
                    expected = bytes([(x >> 11) & 255, (y >> 11) & 255])
                    assert c.string_at(base + addr, 65536 - addr) == expected[:65536 - addr]
        if platform.machine() == 'x86_64':
            pair, _ = image(lib, module.programs['pair'])
            prefix, _ = image(lib, module.programs['prefix'])
            # cmp esi, 0x4241 checks both bytes at once. The prefix fast path
            # reads byte 3 from [r13 + r11 + 3] after one four-byte check.
            assert bytes.fromhex('81fe41420000') in pair, 'expected combined AB comparison'
            assert bytes.fromhex('470fb65c1d03') in prefix, 'expected four-byte window'
        print('window: short-circuit byte pairs, partial sums and boundary traps passed')


def scan(lib):
    lib.fw_instance_grow.argtypes = [c.c_void_p, c.c_uint32]
    lib.fw_instance_grow.restype = c.c_int
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'scan.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_scan.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        widths = {'byte': 1, 'half': 2, 'word': 4}
        module.link(widths)
        guest = module.instance()
        mask = (1 << 32) - 1

        def check(name, start, key, count, size):
            # Only the two ends of the memory are touched, even at 4 GiB.
            width = widths[name]
            initial = bytes((i * 37 + 1) & 255 for i in range(256))
            offsets = (0, size - len(initial))
            memory = {base+i: v for base in offsets for i, v in enumerate(initial)}
            bases = []
            for instance in (guest, module.aot):
                length = c.c_size_t()
                base = lib.fw_instance_memory(instance, c.byref(length))
                assert base and length.value == size
                bases.append(base)
                for offset in offsets:
                    c.memmove(base + offset, initial, len(initial))

            ptr, n = start, count
            expected, trap = (123,) * 3, 14
            while ptr + width <= size:
                chunk = bytes(memory[ptr+i] for i in range(width))
                value = int.from_bytes(chunk, 'little')
                if value <= key:
                    expected, trap = (ptr, n, value), 0
                    break
                dest = (ptr + width) & mask
                if dest + width > size:
                    break
                for i, v in enumerate(chunk):
                    memory[dest+i] = v
                ptr, n = (ptr - width) & mask, (n - 1) & mask
                if not n:
                    expected, trap = (ptr, n, value), 0
                    break
            module.check(guest, name, [start, key, count], expected, trap)
            for offset in offsets:
                wanted = bytes(memory[offset+i] for i in range(len(initial)))
                for base in bases:
                    assert c.string_at(base + offset, len(initial)) == wanted

        for name, width in widths.items():
            # An inaccessible store after a successful comparison must not
            # trap. Underflow after shifting a prefix must retain its writes.
            for start in (0, 1, 8, 128, 129, 65536-width, 65535, 65536, mask):
                for key in (0, 128, 65535, 65536, 1 << 31, mask):
                    for count in (0, 1, 7, 8, 9, 16, 31, mask):
                        check(name, start, key, count, 65536)
        for instance in (guest, module.aot):
            assert lib.fw_instance_grow(instance, 65535) == 1
        for name, width in widths.items():
            # A right shift of the last element writes at address zero.
            for start in (0, (1 << 32) - width, mask):
                for count in (1, 2, 17):
                    check(name, start, 0, count, 1 << 32)
        print('scan: unsigned comparisons, partial writes, traps and wrapping passed')


def insert(lib):
    """Check the entire insertion sweep, including its scalar fallback."""
    import random
    import struct

    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'insert.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_insert.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link(['sweep', 'permuted'])
        guest = module.instance()
        bases = []
        for instance in (guest, module.aot):
            size = c.c_size_t()
            address = lib.fw_instance_memory(instance, c.byref(size))
            assert address and size.value == 65536
            bases.append(address)

        mask = (1 << 32) - 1
        rng = random.Random(278)
        guards = rng.randbytes(65536)

        def reference(memory, base, index, limit, prev):
            # struct rejects a partial or out-of-range two-byte access.
            # Wrap each i32 addition before attempting that access.
            def load(ptr):
                return struct.unpack_from('<H', memory, ptr)[0]

            while True:
                outer = index
                key = load((base + 2*outer) & mask)
                ptr, count = prev, outer
                while True:
                    word = load(ptr)
                    if word <= key:
                        break
                    struct.pack_into('<H', memory, (ptr + 2) & mask, word)
                    ptr, count = (ptr - 2) & mask, (count - 1) & mask
                    if not count:
                        break
                struct.pack_into('<H', memory, (base + 2*count) & mask, key)
                prev, index = (prev + 2) & mask, (outer + 1) & mask
                if outer == limit:
                    return base, index, limit, prev, outer, key, key, count, word

        def check(values, base, start=1, limit=None, prev=None):
            initial = bytearray(guards)
            if values:
                struct.pack_into(f'<{len(values)}H', initial, base, *values)
            if limit is None:
                limit = len(values) - 1
            if prev is None:
                prev = (base + 2*start - 2) & mask
            args = [base, start, limit, prev]
            expected_memory = initial.copy()
            try:
                expected = reference(expected_memory, *args)
                trap = 0
            except struct.error:
                expected, trap = (123,) * 9, 14
            for name in module.linked:
                for address in bases:
                    c.memmove(address, bytes(initial), len(initial))
                module.check(guest, name, args, expected, trap)
                for address in bases:
                    assert c.string_at(address, len(initial)) == expected_memory, (name, args)

        for n in [*range(2, 36), 63, 64, 65, 97, 129]:
            values = [rng.randrange(65536) for _ in range(n)]
            check(values, 17)
            check(sorted(values), 0)
            check(sorted(values, reverse=True), 65536 - 2*n)
            check([rng.choice([0, 1, 32767, 32768, 65535]) for _ in values], 1)
            check([65535] * n, 9)
            # Arbitrary initial prefixes need not have been sorted.
            check(values, 3, start=n//2)
        # A mismatched predecessor, zero start, or wrapped index forces
        # ordinary execution. Traps retain every earlier successful write.
        check([65535, 2, 1, 0], 64, prev=66)
        check([0, 1, 2], 64, start=0, prev=64)
        check([65535, 0], 0, prev=65535)
        check([65535, 0], 65532, limit=2)
        check([65535, 0], 65531, limit=2)
        check([65535, 1, 0], 65530, start=2, limit=1)
        check([], mask - 1, limit=1, prev=0)
        check([], 0, start=1 << 31, limit=1 << 31, prev=0)
        if platform.machine() == 'x86_64':
            for program, _ in module.linked.values():
                code, _ = image(lib, program)
                # Signed packed maxima and minima on biased unsigned words.
                assert bytes.fromhex('660fee') in code and bytes.fromhex('660fea') in code
        print('insert: SIMD prefix, scalar tail, live locals, guards and traps passed')


def dispatch(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'dispatch.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_dispatch.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link(['run', 'count', 'pair', 'choose', 'immediate', 'last', 'past', 'switch'])
        guest = module.instance()
        for pc, end, count in [(0, 1, 2), (1, 1, 1), (2, 2, 1), (3, 5, 2)]:
            module.check(guest, 'run', [pc], end)
            module.check(guest, 'count', [pc], count)
        for pc in (65535, 65536, 0xffffffff):
            module.check(guest, 'run', [pc], None, 14)
        module.check(guest, 'run', [0], 1)
        module.check(guest, 'pair', [0], 42)
        module.check(guest, 'pair', [65535], None, 14)
        module.check(guest, 'choose', [65535], 65536)
        module.check(guest, 'choose', [65534], None, 14)
        module.check(guest, 'choose', [0], 0x01ff1000)
        module.check(guest, 'last', [2], 42)
        module.check(guest, 'past', [2], None, 14)
        module.check(guest, 'last', [2], 59)
        module.check(guest, 'immediate', [65528], None, 14)
        module.check(guest, 'pair', [0], 42)
        module.check(guest, 'immediate', [0], 0x0001ff10)
        mask = 0xffffffff
        for x, y in [(37, 0), (mask, 31), (0x80000001, 32), (0x12345678, mask)]:
            cases = [x >> (y & 31), x ^ y, x << (y & 31), x * (y | -31),
                     x + y, x ^ y, x // y if y else None]
            for index, result in enumerate(cases):
                module.check(guest, 'switch', [x, y, index],
                             None if result is None else result & mask, 12 if result is None else 0)
            for index in (7, mask):
                module.check(guest, 'switch', [x, y, index], x)
        if platform.machine() == 'x86_64':
            for name, jumps in [('run', 17), ('count', 1)]:
                code, _ = image(lib, module.programs[name])
                assert code.count(bytes.fromhex('ffe0')) == jumps, name
            code, _ = image(lib, module.programs['switch'])
            assert bytes.fromhex('480fa3ca') in code  # BT checks the eligible arm mask.
            assert code.count(bytes.fromhex('480f44f7')) == 4  # Five candidates, four CMOVEs.
        print('dispatch: back edges, header effects, default, operand fetches and traps passed')


def calls(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'calls.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_calls.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        instance = module.instance()
        module.link(['outer', 'recur', 'pair', 'fresh'])
        module.check(instance, 'fresh', [19], 0)
        module.check(instance, 'fresh', [9], 0)
        module.check(instance, 'fresh', [0], None, 11)
        module.check(instance, 'fresh', [8], 0)
        module.check(instance, 'outer', [3], 48)
        module.check(instance, 'outer', [0], None, 12)
        module.check(instance, 'recur', [20], 20)
        module.check(instance, 'recur', [10000], None, 15)
        module.check(instance, 'outer', [2], 51)
        jit = own(stack, lib.fw_free, lib.fw_export, module.handle, b'pair', 4)
        aot, symbol = module.linked['pair']
        if image(lib, jit) != image(lib, aot):
            raise AssertionError('pair image mismatch')
        for state, code, entry in [(instance, jit, None),
                                   (module.aot, aot, getattr(module.guest, symbol))]:
            for arg, expected in [(1, (2**64 - 2, 33)), (0, (10, 2**32 - 1))]:
                inputs = (c.c_uint64 * 1)(arg)
                outputs = (c.c_uint64 * 2)(42, 43)
                call = (state, code, entry, inputs, 1, outputs)
                if lib.fw_invoke_many(*call, 1) != -1 or tuple(outputs) != (42, 43):
                    raise AssertionError('short result buffer accepted or modified')
                if lib.fw_invoke_many(*call, 2) or tuple(outputs) != expected:
                    raise AssertionError(f'pair({arg}) returned {tuple(outputs)}')
        print('calls: nested traps, recursion, exhaustion, recovery and multi-value passed')


def vectors(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'vector.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_vector.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        instance = module.instance()
        module.link(['rotate'])
        pair = (0x123456789abcdef0, 0x8000000000000001)
        shifted = tuple((word << 8) & ((1 << 64) - 1) for word in pair)
        module.check(instance, 'rotate', [0, 0, 0], pair)
        module.check(instance, 'rotate', [*pair, 1], shifted)
        module.check(instance, 'rotate', [0, 0, 0], shifted)
        for state in (instance, module.aot):
            out = (c.c_uint64 * 2)(17, 19)
            if not lib.fw_global_read(state, b'vector', 6, out, 1) or tuple(out) != (17, 19):
                raise AssertionError('short global buffer accepted or modified')
            if lib.fw_global_read(state, b'vector', 6, out, 2) or tuple(out) != shifted:
                raise AssertionError('wrong vector global')
        print('vectors: two-word locals, branches, nested calls and globals passed')


def matches(bits, expected):
    if not isinstance(expected, tuple):
        return bits == expected
    ty, kind = expected
    if ty == 'lanes':
        width, lanes = kind
        mask = (1 << width) - 1
        return all(matches((bits >> (i * width)) & mask, lane) for i, lane in enumerate(lanes))
    if ty not in ('f32', 'f64') or kind not in ('nan:canonical', 'nan:arithmetic'):
        raise ValueError(expected)
    quiet = 0x7fc00000 if ty == 'f32' else 0x7ff8000000000000
    magnitude = 0x7fffffff if ty == 'f32' else 0x7fffffffffffffff
    return (bits & (magnitude if kind == 'nan:canonical' else quiet)) == quiet


def scalar(arg):
    value = arg['value']
    if value.startswith('nan:'):
        return arg['type'], value
    if arg['type'] in ('externref', 'funcref'):
        return 0 if value == 'null' else int(value) + 1
    return int(value)


def words(values):
    """Flatten a vector into little-endian low and high words, retaining NaN predicates."""
    for value in values:
        if value['type'] != 'v128':
            yield scalar(value)
            continue
        ty = value['lane_type']
        width = int(ty[1:])
        lanes = [scalar({'type': ty, 'value': v}) for v in value['value']]
        if width * len(lanes) != 128:
            raise ValueError(value)
        for begin in (0, 64 // width):
            chunk = lanes[begin:begin + 64 // width]
            if any(isinstance(v, tuple) for v in chunk):
                yield 'lanes', (width, chunk)
            else:
                yield sum(v << (width * i) for i, v in enumerate(chunk))


class Spectest(Module):
    def instance(self):
        from wasm_selfhost import Binding, Host
        lib = self.lib
        lib.fw_instance_link.argtypes = [c.c_void_p, c.POINTER(Binding), c.c_size_t,
                                         c.POINTER(c.c_void_p)]
        lib.fw_instance_link.restype = c.c_char_p
        tag = (c.c_uint8 * 1)(0x7f)
        if not hasattr(self, 'callback'):
            self.callback = Host(lambda ctx, slots, memory, size: 0)
        binding = Binding(b'spectest', b'print_i32', tag, None, 1, 0, self.callback, None)
        return own(self.stack, lib.fw_instance_free, lib.fw_instance_link,
                   self.handle, c.byref(binding), 1)


def script(lib, path):
    count = 0
    named = {}
    with ExitStack() as stack, ExitStack() as keep:
        commands = json.loads(path.read_text())['commands']
        for pos, cmd in enumerate(commands):
            kind = cmd['type']
            if kind == 'module':
                stack.close()
                cls = Spectest if path.stem in ('names', 'func_ptrs') else Module
                key = cmd.get('name')
                current = cls(lib, keep if key else stack, (path.parent / cmd['filename']).read_bytes())
                active = current.instance()
                if key:
                    named[key] = current, active
                names = {}
                local = True
                for item in commands[pos+1:]:
                    if item['type'] == 'module':
                        if not key:
                            break
                        local = False
                    if 'action' not in item:
                        continue
                    action = item['action']
                    if action.get('module', key if local else None) == key and action['type'] == 'invoke':
                        names[action['field']] = None
                if names:
                    current.link(names)
                else:
                    current.aot = current.instance()
            elif kind in ('assert_invalid', 'assert_malformed'):
                continue
            elif kind in ('assert_return', 'assert_trap', 'assert_exhaustion', 'action'):
                action = cmd['action']
                module, instance = (named[action['module']] if 'module' in action
                                    else (current, active))
                if action['type'] == 'get' and kind == 'assert_return':
                    field = action['field'].encode()
                    expected = scalar(cmd['expected'][0])
                    for state in (instance, module.aot):
                        value = c.c_uint64()
                        error = lib.fw_global_get(state, field, len(field), c.byref(value))
                        if error or not matches(value.value, expected):
                            raise AssertionError(f'{field}: got {error or value.value}, expected {expected}')
                    count += 1
                    continue
                if action['type'] != 'invoke':
                    raise ValueError(action)
                args = list(words(action['args']))
                if kind in ('assert_trap', 'assert_exhaustion'):
                    reason = cmd['text']
                    if reason.startswith('uninitialized element '):
                        reason = 'uninitialized element'
                    trap = {'unreachable': 11, 'integer divide by zero': 12,
                            'integer overflow': 13, 'out of bounds memory access': 14,
                            'call stack exhausted': 15, 'out of bounds table access': 16,
                            'undefined element': 17, 'uninitialized element': 18,
                            'indirect call type mismatch': 19,
                            'invalid conversion to integer': 20}[reason]
                    expected = (123,) * 2 if path.stem.startswith('simd_') else None
                else:
                    trap = 0
                    expected = tuple(words(cmd['expected'])) or None
                module.check(instance, action['field'], args, expected, trap)
                count += kind != 'action'
            else:
                raise ValueError(kind)
    print(f'{path.stem}: {count} assertions passed in JIT and linked AOT')
    return count


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', type=Path, nargs='?')
    args = parser.parse_args()
    lib = state_api()
    smoke(lib)
    registers(lib)
    cached_operands(lib)
    pinned_local(lib)
    multilocal(lib)
    transfer(lib)
    copy_words(lib)
    many(lib)
    window(lib)
    scan(lib)
    insert(lib)
    dispatch(lib)
    calls(lib)
    vectors(lib)
    if args.suite:
        inventory(args.suite)
        for name in STATE:
            script(lib, args.suite / (name + '.json'))
