"""Run Core 2.0 integer scripts through the in-process x64 compiler."""

import argparse
import ctypes as c
import json
import subprocess
import tempfile
from pathlib import Path

from wasm_suite import inventory

INTEGER = ('i32', 'i64', 'int_literals', 'int_exprs')


def library(path=None):
    lib = c.CDLL(str(path or Path(__file__).resolve().parents[1] / 'build/libfiatwasm.so'))
    ptr = c.c_void_p
    size = c.c_size_t
    word = c.c_uint64
    lib.fw_compile.argtypes = [ptr, size, ptr, size, c.POINTER(ptr)]
    lib.fw_compile.restype = c.c_char_p
    lib.fw_aot.argtypes = lib.fw_compile.argtypes
    lib.fw_aot.restype = c.c_char_p
    lib.fw_image.argtypes = [ptr, c.POINTER(size), c.POINTER(size)]
    lib.fw_image.restype = ptr
    lib.fw_call.argtypes = [ptr, c.POINTER(word), size, c.POINTER(word)]
    lib.fw_call.restype = c.c_int
    lib.fw_free.argtypes = [ptr]
    lib.fw_free.restype = None
    return lib


def compile_export(compiler, wasm, name):
    program = c.c_void_p()
    field = name.encode()
    error = compiler(wasm, len(wasm), field, len(field), c.byref(program))
    if error:
        raise ValueError(f"{name}: {error.decode()}")
    return program


def image(lib, program):
    size, slots = c.c_size_t(), c.c_size_t()
    data = lib.fw_image(program, c.byref(size), c.byref(slots))
    return c.string_at(data, size.value), slots.value


def replay_aot(images, calls):
    # Link raw entry bytes into a new library without libfiat or the JIT.
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        assembly = ['.text']
        for i, (code, _) in enumerate(images):
            (root / f'{i}.bin').write_bytes(code)
            assembly += [f'.globl entry{i}', f'entry{i}:', f'.incbin "{i}.bin"']
        assembly.append('.section .note.GNU-stack,"",@progbits')
        (root / 'guest.s').write_text('\n'.join(assembly) + '\n')
        subprocess.run(['cc', '-nostdlib', '-shared', 'guest.s', '-o', 'guest.so'],
                       cwd=root, check=True)
        guest = c.CDLL(str(root / 'guest.so'))
        for i, args, (status, result), line in calls:
            entry = getattr(guest, f'entry{i}')
            entry.argtypes = [c.POINTER(c.c_uint64)]
            entry.restype = c.c_int
            slots = (c.c_uint64 * images[i][1])(*args)
            actual = entry(slots)
            if actual != status or (not status and slots[0] != result):
                raise AssertionError(f'AOT mismatch on line {line}')


def flow(lib):
    with tempfile.TemporaryDirectory() as tmp:
        module = Path(tmp) / 'flow.wasm'
        subprocess.run(['build/fiat0', 'tests/wasm_flow.fi', module], check=True)
        wasm = module.read_bytes()
    images, calls = [], []
    for field, expected in [('keep', [112, 12, 12]), ('choose', [5, 4, 4]),
                            ('sum', [0, 1, 5050]), ('early', [9, 42, 42])]:
        program = compile_export(lib.fw_compile, wasm, field)
        try:
            images.append(image(lib, program))
            for n, want in zip([0, 1, 100], expected):
                result = c.c_uint64()
                arg = c.c_uint64(n)
                status = lib.fw_call(program, c.byref(arg), 1, c.byref(result))
                if status or result.value != want:
                    raise AssertionError(f'{field}({n}): status {status}, got {result.value}, want {want}')
                calls.append((len(images) - 1, [n], (0, want), field))
        finally:
            lib.fw_free(program)
    replay_aot(images, calls)
    print('flow: 12 calls passed in both JIT and linked AOT')


def run(lib, path):
    total = 0
    traps = {'integer divide by zero': 12, 'integer overflow': 13, 'unreachable': 11}
    exports = {}
    images, calls = [], []
    try:
        for cmd in json.loads(path.read_text())['commands']:
            kind = cmd['type']
            if kind == 'module':
                for program, _ in exports.values():
                    lib.fw_free(program)
                exports.clear()
                wasm = (path.parent / cmd['filename']).read_bytes()
                continue
            if kind in ('assert_invalid', 'assert_malformed'):
                continue
            if kind not in ('assert_trap', 'assert_return'):
                raise ValueError(kind)
            action = cmd['action']
            field = action['field']
            if field not in exports:
                jit = compile_export(lib.fw_compile, wasm, field)
                exports[field] = jit, len(images)
                aot = compile_export(lib.fw_aot, wasm, field)
                try:
                    images.append(image(lib, aot))
                    if image(lib, jit) != images[-1]:
                        raise AssertionError(f'{field}: AOT and JIT bytes differ')
                finally:
                    lib.fw_free(aot)
            program, index = exports[field]
            args = [int(x['value']) for x in action['args']]
            values = (c.c_uint64 * len(args))(*args)
            result = c.c_uint64(123)
            status = lib.fw_call(program, values, len(args), c.byref(result))
            expected = ((traps[cmd['text']], 123) if kind == 'assert_trap'
                        else (0, int(cmd['expected'][0]['value'])))
            if (status, result.value) != expected:
                raise AssertionError(f"{path.stem}:{cmd['line']} {field}{args}: "
                                     f"got {(status, result.value)}, expected {expected}")
            calls.append((index, args, expected, cmd['line']))
            total += 1
    finally:
        for program, _ in exports.values():
            lib.fw_free(program)
    replay_aot(images, calls)
    print(f'{path.stem}: {total} calls passed in both JIT and linked AOT')
    return total


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', type=Path, nargs='?')
    args = parser.parse_args()
    lib = library()
    flow(lib)
    if not args.suite:
        raise SystemExit(0)
    inventory(args.suite)
    for script in INTEGER:
        run(lib, args.suite / (script + '.json'))
