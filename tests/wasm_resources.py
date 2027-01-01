"""Core data, elem, global, memory_grow and table_grow with named resource imports."""

from contextlib import ExitStack
import ctypes as c
import json
from pathlib import Path
import subprocess
import tempfile

from wasm_state import Module, own, scalar


TRAPS = {'out of bounds memory access': 14, 'out of bounds table access': 16,
         'undefined element': 17, 'uninitialized element': 18}


class Provider(c.Structure):
    _fields_ = [('name', c.c_char_p), ('instance', c.c_void_p)]


class Consumer(Module):
    def instance(self, linked=False, failure=None):
        # Module.link loads its entry points before asking for the AOT instance.
        jit_providers, aot_providers = self.providers
        registry = aot_providers if linked or hasattr(self, 'guest') else jit_providers
        entries = (Provider * len(registry))(
            *(Provider(name.encode(), state) for name, state in registry.items()))
        instance = c.c_void_p()
        error = self.lib.fw_instance_import(self.handle, entries, len(entries), c.byref(instance))
        if instance:
            self.stack.callback(self.lib.fw_instance_free, instance)
        if failure is not None:
            if error != failure.encode() or instance:
                raise AssertionError(f'expected instantiation failure {failure!r}, got {error!r}')
        elif error or not instance:
            raise ValueError(f'cannot instantiate module: {error!r}')
        return instance


def spectest(lib, stack):
    with tempfile.TemporaryDirectory() as tmp:
        wasm = Path(tmp) / 'spectest.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_spectest.fi', wasm], check=True)
        provider = Module(lib, stack, wasm.read_bytes())
    return {'spectest': provider.instance()}, {'spectest': provider.instance()}


def register_targets(caller, provider, indices):
    consumer, jit = caller
    module, owner = provider
    lib = module.lib
    for index in indices:
        program = own(module.stack, lib.fw_free, lib.fw_function, module.handle, index, 1)
        _, symbol = module.linked[index]
        lib.fw_attach_function.argtypes = [c.c_void_p, c.c_uint32, c.POINTER(c.c_void_p)]
        lib.fw_attach_function.restype = c.c_char_p
        aot = own(module.stack, lib.fw_free, lib.fw_attach_function, module.handle, index)
        for args in ((jit, owner, program, None),
                     (consumer.aot, module.aot, aot, getattr(module.guest, symbol))):
            error = lib.fw_register(*args)
            if error:
                raise ValueError(error.decode())


def resources(lib, path):
    lib.fw_instance_import.argtypes = [c.c_void_p, c.POINTER(Provider), c.c_size_t,
                                       c.POINTER(c.c_void_p)]
    lib.fw_instance_import.restype = c.c_char_p
    commands = json.loads(path.read_bytes())['commands']
    count = 0
    named = {}
    # Keep providers alive through re-export. An anonymous element initializer
    # can also leave its own function references in a shared table.
    with ExitStack() as keep, ExitStack() as scratch:
        providers = spectest(lib, keep)
        for pos, cmd in enumerate(commands):
            kind = cmd['type']
            if kind in ('assert_invalid', 'assert_malformed'):
                continue  # binary gate
            if kind in ('module', 'assert_uninstantiable'):
                key = cmd.get('name')
                if kind == 'module':
                    scratch.close()
                data = (path.parent / cmd['filename']).read_bytes()
                lifetime = keep if key or path.stem in ('elem', 'simd_linking') else scratch
                module = Consumer(lib, lifetime, data)
                module.providers = providers
                if kind == 'assert_uninstantiable':
                    for linked in (False, True):
                        module.instance(linked=linked, failure=cmd['text'])
                    count += 1
                    continue
                current = module, module.instance()
                if key:
                    named[key] = current
                fields = {}
                local = True
                for item in commands[pos+1:]:
                    if item['type'] == 'module':
                        if key is None:
                            break
                        local = False
                    action = item.get('action')
                    if action and action.get('module', key if local else None) == key:
                        fields[action['field']] = None
                # elem installs private functions into another module's table
                # and exports one through a global. Link both representations.
                targets = {'$module2': (0, 1), '$module3': (0, 1), '$module4': (0,)}
                if path.stem == 'elem':
                    fields.update(dict.fromkeys(targets.get(key, ())))
                if fields:
                    module.link(fields)
                else:
                    module.aot = module.instance(linked=True)
                if path.stem == 'elem' and key in ('$module2', '$module3'):
                    register_targets(named['$module1'], current, targets[key])
                if 'call_imported_elem' in fields:
                    register_targets(current, named['$module4'], targets['$module4'])
            elif kind == 'register':
                module, jit = named[cmd['name']] if 'name' in cmd else current
                providers[0][cmd['as']] = jit
                providers[1][cmd['as']] = module.aot
            elif kind in ('assert_return', 'assert_trap', 'action'):
                action = cmd['action']
                if action['type'] != 'invoke':
                    raise ValueError(action)
                module, jit = named[action['module']] if 'module' in action else current
                args = [scalar(arg) for arg in action['args']]
                trap = TRAPS[cmd['text']] if kind == 'assert_trap' else 0
                expected = None if trap else tuple(scalar(arg) for arg in cmd['expected']) or None
                try:
                    module.check(jit, action['field'], args, expected, trap)
                except AssertionError as error:
                    raise AssertionError(f"line {cmd['line']}: {error}") from error
                count += kind != 'action'
            else:
                raise ValueError(kind)
    print(f'{path.stem}: {count} assertions passed with independent JIT and AOT instances')
    return count
