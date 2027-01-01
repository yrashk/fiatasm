"""Run Core linking.wast across independent stores, including failed instances."""
from contextlib import ExitStack
import ctypes as c
import json

from wasm_imports import Consumer, Registry, bind_api
from wasm_resources import TRAPS, register_targets, spectest
from wasm_state import image, own, scalar


# Signatures of the registered functions imported by later commands.
FUNCTIONS = {
    'Mf': {'call': ('', 'i')},
    'reexport_f': {'print': ('i', '')},
    'Mg': {'get': ('', 'i'), 'get_mut': ('', 'i'), 'set_mut': ('i', '')},
    'Mt': {'call': ('i', 'i'), 'h': ('', 'i')},
    'Mm': {'load': ('i', 'i')},
}

# The two modules share one table. Its entries can refer to Mt.g (0)
# and Ot's imported h (0) and private i (1).
TARGETS = {'$Mt': (0,), '$Ot': (0, 1)}
# The first element segment in each of these modules initializes a shared
# table before a later segment or the start function traps.
SURVIVORS = {'linking.23.wasm': '$Mt', 'linking.24.wasm': '$Mt', 'linking.39.wasm': '$Ms'}


class Partial(Consumer):
    def instance(self, linked=False):
        linked = linked or hasattr(self, 'guest')
        start = self.aot_start if linked else self.jit_start
        entry = self.guest.init_guest if linked and start else None
        state, error, trap = self.bind(linked, self.lib.fw_instance_bind_keep, start, entry)
        if not state or (error, trap) != self.failure:
            raise AssertionError(f'expected retained state and {self.failure}, got {error!r}, {trap}')
        return state

    def run(self, cmd, named):
        self.jit_start = self.aot_start = None
        if cmd['text'] == 'unreachable':
            self.failure = (b'start function failed', 11)
            self.jit_start, self.aot_start = [
                own(self.stack, self.lib.fw_free, self.lib.fw_start, self.handle, mode)
                for mode in (1, 0)]
            if image(self.lib, self.jit_start) != image(self.lib, self.aot_start):
                raise AssertionError('start images differ')
        else:
            self.failure = (cmd['text'].encode(), TRAPS[cmd['text']])
        jit = self.instance()
        caller = SURVIVORS.get(cmd['filename'])
        if caller:
            self.link([0], start=self.aot_start)
            register_targets(named[caller], (self, jit), [0])
        else:
            self.aot = self.instance(linked=True)


def check_action(cmd, named):
    action = cmd['action']
    module, jit = named[action['module']]
    name = action['field']
    if action['type'] == 'get':
        expected = scalar(cmd['expected'][0])
        field = name.encode()
        for state in (jit, module.aot):
            value = c.c_uint64()
            error = module.lib.fw_global_get(state, field, len(field), c.byref(value))
            if error or value.value != expected:
                raise AssertionError(f'{name}: got {error or value.value}, expected {expected}')
    elif action['type'] == 'invoke':
        args = list(map(scalar, action['args']))
        trap = 0
        if cmd['type'] == 'assert_trap':
            trap = 19 if cmd['text'] == 'indirect call type mismatch' else TRAPS[cmd['text']]
        expected = None if trap else tuple(map(scalar, cmd['expected'])) or None
        module.check(jit, name, args, expected, trap)
    else:
        raise ValueError(action)


def linking(lib, path):
    bind_api(lib)
    lib.fw_instance_bind_keep.argtypes = lib.fw_instance_bind.argtypes
    lib.fw_instance_bind_keep.restype = c.c_char_p
    lib.fw_start.argtypes = [c.c_void_p, c.c_int, c.POINTER(c.c_void_p)]
    lib.fw_start.restype = c.c_char_p
    commands = json.loads(path.read_bytes())['commands']
    fields = {}
    for cmd in commands:
        if 'action' in cmd and cmd['action']['type'] == 'invoke':
            action = cmd['action']
            fields.setdefault(action['module'], {})[action['field']] = None
    named = {}
    count = 0
    with ExitStack() as stack:
        jit, aot = map(Registry, spectest(lib, stack))
        for pos, cmd in enumerate(commands):
            kind = cmd['type']
            try:
                if 'filename' in cmd:
                    cls = Partial if kind == 'assert_uninstantiable' else Consumer
                    module = cls(lib, stack, (path.parent / cmd['filename']).read_bytes())
                    module.jit_registry, module.aot_registry = jit, aot
                if kind == 'module':
                    key = cmd.get('name')
                    instance = module.instance()
                    names = fields.get(key, {}).copy()
                    if pos + 1 < len(commands) and commands[pos+1]['type'] == 'register':
                        names.update(FUNCTIONS.get(commands[pos+1]['as'], {}))
                    names.update(dict.fromkeys(TARGETS.get(key, ())))
                    if names:
                        module.link(names)
                    else:
                        module.aot = module.instance(linked=True)
                    current = module, instance
                    if key:
                        named[key] = current
                    if key == '$Ot':
                        register_targets(current, named['$Mt'], TARGETS['$Mt'])
                        register_targets(named['$Mt'], current, TARGETS['$Ot'])
                elif kind == 'register':
                    provider, state = named[cmd['name']] if 'name' in cmd else current
                    provider.register(cmd['as'], state, FUNCTIONS.get(cmd['as'], {}))
                elif kind == 'assert_unlinkable':
                    for linked in (False, True):
                        module.instance(linked, cmd['text'])
                elif kind == 'assert_uninstantiable':
                    module.run(cmd, named)
                elif kind in ('assert_return', 'assert_trap'):
                    check_action(cmd, named)
                else:
                    raise ValueError(kind)
                count += kind.startswith('assert_')
            except (AssertionError, ValueError) as error:
                raise AssertionError(f"linking line {cmd['line']}: {error}") from error
        if not jit.calls or jit.calls != aot.calls:
            raise AssertionError('provider call traces differ or are empty')
    print(f'linking: {count} assertions and {len(jit.calls)} calls passed in both JIT and linked AOT')
    return count
