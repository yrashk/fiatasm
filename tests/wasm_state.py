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
                assert code(name).count(bytes.fromhex('4939ce')) == checks, name
        print('pinned local: calls, wraparound, trap recovery and stack fallback passed')


def dispatch(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'dispatch.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_dispatch.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        module.link(['run', 'count', 'pair', 'choose', 'immediate', 'last', 'past'])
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
        if platform.machine() == 'x86_64':
            for name, jumps in [('run', 17), ('count', 1)]:
                code, _ = image(lib, module.programs[name])
                assert code.count(bytes.fromhex('ffe0')) == jumps, name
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
    dispatch(lib)
    calls(lib)
    vectors(lib)
    if args.suite:
        inventory(args.suite)
        for name in STATE:
            script(lib, args.suite / (name + '.json'))
