"""Instantiate Core start modules and compare JIT and linked AOT effects."""
from contextlib import ExitStack
import ctypes as c
import json

from wasm_selfhost import Binding, Host
from wasm_state import Module, image, own


class StartModule(Module):
    def instance(self):
        native = hasattr(self, 'guest')
        code = (own(self.stack, self.lib.fw_free, self.lib.fw_attach_start, self.handle)
                if native else self.jit_start)
        entry = self.guest.init_guest if native else None
        status, instance = c.c_int(), c.c_void_p()
        error = self.lib.fw_instance_start(self.handle, self.bindings, len(self.bindings),
                                           code, entry, c.byref(status), c.byref(instance))
        if self.trap:
            if not error or status.value != self.trap or instance.value:
                raise AssertionError(f'expected start trap {self.trap}, got {error} {status.value}')
        else:
            if error or status.value or not instance.value:
                raise AssertionError(f'failed to instantiate: {error} {status.value}')
            self.stack.callback(self.lib.fw_instance_free, instance)
        return instance


def starts(lib, path):
    ptr = c.c_void_p
    lib.fw_attach_start.argtypes = [ptr, c.POINTER(ptr)]
    lib.fw_attach_start.restype = c.c_char_p
    lib.fw_start.argtypes = [ptr, c.c_int, c.POINTER(ptr)]
    lib.fw_start.restype = c.c_char_p
    lib.fw_instance_start.argtypes = [ptr, c.POINTER(Binding), c.c_size_t, ptr, ptr,
                                      c.POINTER(c.c_int), c.POINTER(ptr)]
    lib.fw_instance_start.restype = c.c_char_p
    calls = []

    @Host
    def record(ctx, slots, memory, size):
        calls.append(slots[0] if ctx else None)
        return 0

    tags = (c.c_uint8 * 1)(0x7f)
    bindings = (Binding * 2)(Binding(b'spectest', b'print_i32', tags, None, 1, 0, record, 1),
                             Binding(b'spectest', b'print', None, None, 0, 0, record, None))
    count = 0
    with ExitStack() as stack:
        commands = json.loads(path.read_bytes())['commands']
        for cmd in commands:
            kind = cmd['type']
            if kind in ('assert_invalid', 'assert_malformed'):
                continue
            if kind in ('module', 'assert_uninstantiable'):
                stack.close()
                module = StartModule(lib, stack, (path.parent / cmd['filename']).read_bytes())
                module.bindings = bindings
                module.trap = {'unreachable': 11}[cmd['text']] if 'text' in cmd else 0
                module.jit_start, module.aot_start = [
                    own(stack, lib.fw_free, lib.fw_start, module.handle, mode) for mode in (1, 0)]
                if image(lib, module.jit_start) != image(lib, module.aot_start):
                    raise AssertionError('start images differ')
                instance = module.instance()
                module.link(('get', 'inc') if cmd['filename'] in ('start.3.wasm', 'start.4.wasm')
                            else (), start=module.aot_start)
                count += kind == 'assert_uninstantiable'
            elif kind in ('action', 'assert_return'):
                expected = int(cmd['expected'][0]['value']) if cmd['expected'] else None
                module.check(instance, cmd['action']['field'], [], expected)
                count += kind == 'assert_return'
            else:
                raise ValueError(kind)
    if calls != [1, 1, 2, 2, None, None]:
        raise AssertionError(f'start import effects: {calls}')
    print(f'start: {count} assertions and all import effects passed in JIT and linked AOT')
    return count


def smoke():
    from pathlib import Path
    import subprocess
    import tempfile
    from wasm_selfhost import host_api

    lib = host_api()
    tags = (c.c_uint8 * 1)(0x7f)
    seen = []

    @Host
    def host(ctx, slots, memory, size):
        seen.append((slots[0], size))
        if slots[0] == 0:
            return 100
        old = lib.fw_instance_grow(c.cast(ctx, c.POINTER(c.c_void_p))[0], 1)
        slots[0] = 10 if old == 1 else 20
        return 0

    class Guest(Module):
        def instance(self):
            # The callback receives a stable pointer to the instance handle.
            handle = c.c_void_p()
            binding = Binding(b'test', b'grow', tags, tags, 1, 1, host, c.addressof(handle))
            error = lib.fw_instance_link(self.handle, c.byref(binding), 1, c.byref(handle))
            if error:
                raise ValueError(error.decode())
            self.stack.callback(lib.fw_instance_free, handle)
            return handle

    with ExitStack() as stack, tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'host.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_host.fi', path], check=True)
        module = Guest(lib, stack, path.read_bytes())
        missing = c.c_void_p()
        if lib.fw_instance_new(module.handle, c.byref(missing)) != b'unknown import' or missing:
            raise AssertionError('unbound import accepted')
        wrong = Binding(b'test', b'grow', tags, None, 1, 0, host, None)
        error = lib.fw_instance_link(module.handle, c.byref(wrong), 1, c.byref(missing))
        if error != b'incompatible import type' or missing:
            raise AssertionError('wrong signature accepted')
        instance = module.instance()
        module.link(['run', 'callback'])
        module.check(instance, 'run', [0], None, 100)
        module.check(instance, 'run', [1], 12)
        module.check(instance, 'callback', [2], 20)
        if seen != [(0, 65536)] * 2 + [(1, 65536)] * 2 + [(2, 131072)] * 2:
            raise AssertionError(f'host saw {seen}')
    print('imports: signature checks, re-export, host exit and growth passed')


if __name__ == '__main__':
    smoke()
