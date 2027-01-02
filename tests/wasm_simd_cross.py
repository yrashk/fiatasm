"""Link and replay official SIMD assertions on Linux with the C runtime."""
import argparse
from contextlib import ExitStack
import ctypes as c
import json
import os
from pathlib import Path
import shlex
import struct
import subprocess
import tempfile

from wasm_cross import expected_bits
from wasm_linked import TARGETS
from wasm_state import Module, image, own, state_api, words
from wasm_suite import inventory


def masked(value):
    if isinstance(value, int):
        return value, (1 << 64) - 1
    kind, contents = value
    if kind != 'lanes':
        return expected_bits(dict(type=kind, value=contents))
    width, lanes = contents
    expected = mask = 0
    for i, lane in enumerate(lanes):
        bits, keep = masked(lane)
        expected |= bits << (i * width)
        mask |= (keep & ((1 << width) - 1)) << (i * width)
    return expected, mask


def batches(path):
    current = None
    commands = []
    for cmd in json.loads(path.read_bytes())['commands']:
        kind = cmd['type']
        if kind == 'module':
            if commands:
                yield current, commands
            current, commands = path.parent / cmd['filename'], []
        elif kind in ('assert_return', 'assert_trap'):
            commands.append(cmd)
        elif kind not in ('assert_invalid', 'assert_malformed', 'register'):
            raise ValueError(cmd)
    if commands:
        yield current, commands


def record(cmd, fields):
    action = cmd['action']
    index = fields.setdefault(action['field'], len(fields))
    args = list(words(action['args']))
    trap = 0
    if cmd['type'] == 'assert_trap':
        trap = {'out of bounds memory access': 14}[cmd['text']]
        expected = []
    else:
        expected = list(words(cmd['expected']))
    expected += [123] * (2 - len(expected))
    bits, masks = zip(*(masked(v) for v in expected))
    return struct.pack('<16Q', cmd['line'], index, len(args), trap, *args,
                       *([0] * (8 - len(args))), *bits, *masks)


def run(lib, arch, paths, root):
    default, runner = TARGETS[arch]
    cc = shlex.split(os.getenv('WASM_CC_' + arch.upper(), default))
    asm = ['.section .note.GNU-stack,"",@progbits', '.section .rodata',
           '.balign 8', '.globl rows', 'rows:', f'.incbin "{root}/rows"']
    decls, funcs, fixtures = [], [], []
    count = 0
    with (root / 'rows').open('wb') as rows:
        for path in paths:
            for wasm, commands in batches(path):
                fields = {}
                for cmd in commands:
                    rows.write(record(cmd, fields))
                count += len(commands)
                name = f'mod{len(fixtures)}'
                decls.append(f'extern const uint8_t {name}[], {name}_end[];')
                asm += ['.section .rodata', f'.globl {name}, {name}_end',
                        f'{name}:', f'.incbin "{wasm.resolve()}"', f'{name}_end:', '.text']
                fixtures.append(f'{{{name}, {name}_end, "{path.stem}", {len(funcs)}, '
                                f'{len(fields)}, {len(commands)}}},')
                with ExitStack() as stack:
                    m = Module(lib, stack, wasm.read_bytes())
                    for field in fields:
                        raw = field.encode()
                        program = own(stack, lib.fw_free, lib.fw_export_aot_for, m.handle,
                                      arch.encode(), raw, len(raw))
                        symbol = f'fn{len(funcs)}'
                        blob = root / (symbol + '.bin')
                        blob.write_bytes(image(lib, program)[0])
                        asm += ['.balign 16', f'.globl {symbol}', f'{symbol}:', f'.incbin "{blob}"']
                        decls.append(f'extern int {symbol}(uint64_t *, uint64_t *);')
                        name_bytes = ','.join(map(str, raw))
                        funcs.append(f'{{(const uint8_t[]){{{name_bytes}}}, {len(raw)}, {symbol}}},')
            print(f'{arch} {path.stem}: compiled {count} cumulative assertions', flush=True)
    if not count:
        raise ValueError('no matching invocations')
    (root / 'images.s').write_text('\n'.join(asm) + '\n')
    (root / 'fixtures.h').write_text('\n'.join(decls + ['static const struct function functions[] = {',
        *funcs, '};', 'static const struct fixture fixtures[] = {', *fixtures, '};', '']))
    exe = root / 'run'
    subprocess.run([*cc, '-std=c99', '-static', '-O2', '-DFW_RUNTIME_ONLY', '-I', root,
                    'tests/wasm_simd_cross.c', 'tools/fm/wasm.c', 'tools/fm/wasm_jit.c',
                    root / 'images.s', '-o', exe], check=True)
    subprocess.run([*runner, exe], check=True, timeout=300, cwd=root)
    print(f'{arch}: {count} linked SIMD assertions passed', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', type=Path)
    parser.add_argument('--arch', choices=TARGETS, required=True)
    parser.add_argument('--script', action='append')
    args = parser.parse_args()
    lib = state_api()
    lib.fw_export_aot_for.argtypes = [c.c_void_p, c.c_char_p, *lib.fw_export.argtypes[1:]]
    lib.fw_export_aot_for.restype = c.c_char_p
    paths = [p for p in inventory(args.suite)
             if p.stem.startswith('simd_') and (not args.script or p.stem in args.script)]
    with tempfile.TemporaryDirectory() as tmp:
        run(lib, args.arch, paths, Path(tmp))
