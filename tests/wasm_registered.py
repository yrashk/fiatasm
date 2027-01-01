"""Run Core 2.0 table_copy and table_init with their registered Wasm provider."""

from contextlib import ExitStack
import ctypes as c
import json

from wasm_selfhost import Binding, Host
from wasm_state import Module, image, own, scalar


FIELDS = tuple(f'ef{i}' for i in range(5))
TRAPS = {'out of bounds table access': 16, 'uninitialized element': 18}


def bindings(provider, instance, linked, calls):
    """Bind a.ef0 through a.ef4, each () -> i32, to one provider instance."""
    result = (c.c_uint8 * 1)(0x7f)

    def bind(name):
        if linked:
            program, symbol = provider.linked[name]
            entry = getattr(provider.guest, symbol)
        else:
            program, entry = provider.programs[name], None

        @Host
        def invoke(context, slots, memory, size):
            try:
                calls.append(name)
                # The provider has its own stack and state. Its one result
                # goes directly into the consumer's import result slot.
                return provider.lib.fw_invoke_many(instance, program, entry, None, 0, slots, 1)
            except BaseException:
                # Never let ctypes discard a Python exception as a success.
                return 101

        return Binding(b'a', name.encode(), None, result, 0, 1, invoke, None)

    return (Binding * len(FIELDS))(*(bind(name) for name in FIELDS))


class Consumer(Module):
    def instance(self):
        # Module.link creates its instance after loading the linked symbols.
        imports = self.aot_imports if hasattr(self, 'guest') else self.jit_imports
        return own(self.stack, self.lib.fw_instance_free, self.lib.fw_instance_link,
                   self.handle, imports, len(imports))


def registered(lib, path):
    ptr = c.c_void_p
    lib.fw_instance_link.argtypes = [ptr, c.POINTER(Binding), c.c_size_t, c.POINTER(ptr)]
    lib.fw_instance_link.restype = c.c_char_p
    source, registration, *commands = json.loads(path.read_bytes())['commands']
    if source['type'] != 'module' or registration['type'] != 'register' or registration['as'] != 'a':
        raise ValueError('expected the Core table script provider registered as a')

    count = 0
    jit_calls, aot_calls = [], []
    # Keep both providers and their callbacks alive across consumer changes.
    with ExitStack() as providers, ExitStack() as consumers:
        provider = Module(lib, providers, (path.parent / source['filename']).read_bytes())
        jit = provider.instance()
        provider.link(FIELDS)
        for name in FIELDS:
            field = name.encode()
            program = own(providers, lib.fw_free, lib.fw_export, provider.handle, field, len(field))
            if image(lib, program) != image(lib, provider.linked[name][0]):
                raise AssertionError(f'provider {name}: AOT and JIT images differ')
            provider.programs[name] = program
        jit_imports = bindings(provider, jit, False, jit_calls)
        aot_imports = bindings(provider, provider.aot, True, aot_calls)

        for pos, cmd in enumerate(commands):
            kind = cmd['type']
            if kind == 'module':
                consumers.close()
                module = Consumer(lib, consumers, (path.parent / cmd['filename']).read_bytes())
                module.jit_imports, module.aot_imports = jit_imports, aot_imports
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
                continue  # covered by wasm-binary-check
            elif kind in ('action', 'assert_return', 'assert_trap'):
                action = cmd['action']
                if action['type'] != 'invoke' or 'module' in action:
                    raise ValueError(action)
                args = [scalar(arg) for arg in action['args']]
                trap = TRAPS[cmd['text']] if kind == 'assert_trap' else 0
                expected = None if trap else tuple(scalar(arg) for arg in cmd['expected']) or None
                try:
                    module.check(instance, action['field'], args, expected, trap)
                except AssertionError as error:
                    raise AssertionError(f"line {cmd['line']}: {error}") from error
                count += kind != 'action'
            else:
                raise ValueError(kind)
    if not jit_calls or jit_calls != aot_calls:
        raise AssertionError('expected matching, nonempty provider call traces')
    print(f'{path.stem}: {count} assertions and {len(jit_calls)} provider calls '
          'passed in JIT and linked AOT')
    return count
