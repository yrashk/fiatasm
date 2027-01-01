"""Test instance isolation, shared state across calls and Wasm memory scripts."""

import argparse
from contextlib import ExitStack
import ctypes as c
import json
from pathlib import Path
import subprocess
import tempfile

from wasm_integer import image, library
from wasm_suite import inventory

STATE = ('memory_size', 'float_memory', 'address', 'store', 'align',
         'memory_init', 'memory_fill', 'memory_copy', 'memory_redundancy',
         'memory_trap', 'endianness', 'stack', 'skip-stack-guard-page',
         'fac', 'const', 'unwind', 'labels')


def state_api():
    lib = library()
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
    lib.fw_invoke.argtypes = [ptr, *lib.fw_call.argtypes]
    lib.fw_invoke.restype = c.c_int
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
        result = c.c_uint64(123)
        inputs = (c.c_uint64 * len(args))(*args)
        status = self.lib.fw_invoke(instance, self.programs[name], inputs, len(args), c.byref(result))
        if self.linked:
            program, symbol = self.linked[name]
            if image(self.lib, program) != image(self.lib, self.programs[name]):
                raise AssertionError(f'{name}: AOT and JIT images differ')
            out = c.c_uint64(123)
            actual = self.lib.fw_linked(self.aot, program, getattr(self.guest, symbol),
                                        inputs, len(args), c.byref(out))
            if (actual, out.value) != (status, result.value):
                raise AssertionError(f'{name}{args}: AOT and JIT results differ')
        want = (trap, 123 if expected is None else expected)
        if (status, result.value) != want:
            raise AssertionError(f'{name}{args}: got {(status, result.value)}, expected {want}')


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


def calls(lib):
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        path = Path(tmp) / 'calls.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_calls.fi', path], check=True)
        module = Module(lib, stack, path.read_bytes())
        instance = module.instance()
        module.link(['outer', 'recur', 'pair'])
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


def script(lib, path):
    count = 0
    with ExitStack() as stack:
        commands = json.loads(path.read_text())['commands']
        for pos, cmd in enumerate(commands):
            kind = cmd['type']
            if kind == 'module':
                stack.close()
                module = Module(lib, stack, (path.parent / cmd['filename']).read_bytes())
                instance = module.instance()
                names = {}
                for item in commands[pos+1:]:
                    if item['type'] == 'module':
                        break
                    if 'action' in item:
                        names[item['action']['field']] = None
                if names:
                    module.link(names)
            elif kind in ('assert_invalid', 'assert_malformed'):
                continue
            elif kind in ('assert_return', 'assert_trap', 'assert_exhaustion', 'action'):
                action = cmd['action']
                args = [int(arg['value']) for arg in action['args']]
                if kind in ('assert_trap', 'assert_exhaustion'):
                    trap = {'unreachable': 11, 'integer divide by zero': 12,
                            'integer overflow': 13, 'out of bounds memory access': 14,
                            'call stack exhausted': 15}[cmd['text']]
                    expected = None
                else:
                    trap = 0
                    if len(cmd['expected']) > 1:
                        raise ValueError('script needs multiple results')
                    expected = int(cmd['expected'][0]['value']) if cmd['expected'] else None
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
    calls(lib)
    if args.suite:
        inventory(args.suite)
        for name in STATE:
            script(lib, args.suite / (name + '.json'))
