"""Core imports.wast with distinct JIT and linked AOT provider instances."""

from contextlib import ExitStack
import ctypes as c
import json
import struct

from wasm_resources import Provider, TRAPS, spectest
from wasm_selfhost import Binding, Host
from wasm_state import Module, image, own, scalar


# The script registers its first module as "test". Only function imports
# need host callbacks. Other exports resolve through fw_provider.
TEST = {
    'func': ('', ''), 'func-i32': ('i', ''), 'func-f32': ('f', ''),
    'func->i32': ('', 'i'), 'func->f32': ('', 'f'),
    'func-i32->i32': ('i', 'i'), 'func-i64->i64': ('I', 'I'),
}
PRINT = {'print': '', 'print_i32': 'i', 'print_i64': 'I', 'print_f32': 'f', 'print_f64': 'd',
         'print_i32_f32': 'if', 'print_f64_f64': 'dd'}


def tags(types):
    codes = {'i': 0x7f, 'I': 0x7e, 'f': 0x7d, 'd': 0x7c}
    return (c.c_uint8 * len(types))(*(codes[t] for t in types))


class Registry:
    def __init__(self, providers):
        self.providers = providers
        self.calls = []
        self.bindings = []
        for name, args in PRINT.items():
            self.bind('spectest', name, args, '')

    def bind(self, namespace, name, args, results, target=None):
        @Host
        def call(context, slots, memory, size):
            try:
                self.calls.append((name, tuple(slots[:len(args)])))
                if target is None:
                    return 0
                lib, instance, program, entry = target
                return lib.fw_invoke_many(instance, program, entry, slots, len(args),
                                          slots, len(results))
            except BaseException:
                # ctypes cannot propagate a Python exception through a C callback.
                return 101

        self.bindings.append(Binding(namespace.encode(), name.encode(), tags(args), tags(results),
                                     len(args), len(results), call, None))


class Consumer(Module):
    def bind(self, linked, bind, start=None, entry=None):
        registry = self.aot_registry if linked else self.jit_registry
        providers = (Provider * len(registry.providers))(
            *(Provider(name.encode(), instance) for name, instance in registry.providers.items()))
        callbacks = (Binding * len(registry.bindings))(*registry.bindings)
        state, trap = c.c_void_p(), c.c_int()
        error = bind(self.handle, callbacks, len(callbacks), providers, len(providers),
                     start, entry, c.byref(trap), c.byref(state))
        if state:
            self.stack.callback(self.lib.fw_instance_free, state)
        return state, error, trap.value

    def instance(self, linked=False, failure=None):
        state, error, trap = self.bind(linked or hasattr(self, 'guest'), self.lib.fw_instance_bind)
        if failure is not None:
            if error != failure.encode() or state or trap:
                raise AssertionError(f'expected link error {failure!r}, got {error!r}, trap {trap}')
        elif error or not state or trap:
            raise AssertionError(f'link failed: {error!r}, trap {trap}')
        return state

    def register(self, name, jit, functions):
        self.jit_registry.providers[name] = jit
        self.aot_registry.providers[name] = self.aot
        for field, (args, results) in functions.items():
            raw = field.encode()
            code = own(self.stack, self.lib.fw_free, self.lib.fw_export, self.handle, raw, len(raw))
            self.programs[field] = code
            linked, symbol = self.linked[field]
            if image(self.lib, code) != image(self.lib, linked):
                raise AssertionError(f'provider {field}: AOT and JIT images differ')
            self.jit_registry.bind(name, field, args, results, (self.lib, jit, code, None))
            self.aot_registry.bind(name, field, args, results,
                                   (self.lib, self.aot, linked, getattr(self.guest, symbol)))


def expected_calls():
    def bits(fmt, n):
        return int.from_bytes(struct.pack('<' + fmt, n), 'little')

    i32 = ('print_i32', (13,))
    i64 = ('print_i64', (24,))
    f64 = ('print_f64', (bits('d', 24),))
    return [i32, ('print_i32_f32', (14, bits('f', 42))), i32, i32,
            ('print_f32', (bits('f', 13),)), i32, ('func-i64->i64', (24,)),
            i64, ('print_f64_f64', (bits('d', 25), bits('d', 53))), i64,
            f64, f64, f64, i32]


def bind_api(lib):
    ptr = c.c_void_p
    lib.fw_instance_bind.argtypes = [ptr, c.POINTER(Binding), c.c_size_t,
                                     c.POINTER(Provider), c.c_size_t, ptr, ptr,
                                     c.POINTER(c.c_int), c.POINTER(ptr)]
    lib.fw_instance_bind.restype = c.c_char_p


def imports(lib, path):
    bind_api(lib)
    commands = json.loads(path.read_bytes())['commands']
    count = 0
    with ExitStack() as stack:
        jit, aot = map(Registry, spectest(lib, stack))
        for pos, cmd in enumerate(commands):
            kind = cmd['type']
            if kind in ('assert_invalid', 'assert_malformed'):
                continue  # Accounted separately by wasm_execution.
            try:
                if kind in ('module', 'assert_unlinkable'):
                    module = Consumer(lib, stack, (path.parent / cmd['filename']).read_bytes())
                    module.jit_registry, module.aot_registry = jit, aot
                    if kind == 'assert_unlinkable':
                        for linked in (False, True):
                            module.instance(linked, cmd['text'])
                        count += 1
                        continue
                    instance = module.instance()
                    fields = {}
                    for item in commands[pos+1:]:
                        if item['type'] == 'module':
                            break
                        if item['type'] == 'register' and item['as'] == 'test':
                            fields.update(TEST)
                        if 'action' in item:
                            fields[item['action']['field']] = None
                    if fields:
                        module.link(fields)
                    else:
                        module.aot = module.instance(linked=True)
                elif kind == 'register':
                    functions = {'test': TEST, 'not wasm': {}}[cmd['as']]
                    module.register(cmd['as'], instance, functions)
                elif kind in ('assert_return', 'assert_trap'):
                    action = cmd['action']
                    if action['type'] != 'invoke' or 'module' in action:
                        raise ValueError(action)
                    args = [scalar(arg) for arg in action['args']]
                    trap = TRAPS[cmd['text']] if kind == 'assert_trap' else 0
                    expected = None if trap else tuple(map(scalar, cmd['expected'])) or None
                    module.check(instance, action['field'], args, expected, trap)
                    count += 1
                else:
                    raise ValueError(kind)
            except (AssertionError, ValueError) as error:
                raise AssertionError(f"imports line {cmd['line']}: {error}") from error
        if jit.calls != expected_calls() or aot.calls != expected_calls():
            raise AssertionError(f'unexpected import traces: JIT {jit.calls}, AOT {aot.calls}')
    print(f'imports: {count} assertions and {len(jit.calls)} calls passed in both JIT and linked AOT')
    return count
