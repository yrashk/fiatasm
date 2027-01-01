"""Replay linked AOT programs or JIT-compile workloads on Linux targets."""
import argparse
from contextlib import ExitStack
import ctypes as c
import os
from pathlib import Path
import shlex
import struct
import subprocess
import tempfile

from wasm_state import Module, image, own, state_api

TARGETS = {'x64': ('cc', []), 'a64': ('aarch64-linux-gnu-gcc', ['qemu-aarch64']),
           'rv64': ('riscv64-linux-gnu-gcc', ['qemu-riscv64'])}
EXPORTS = {'host': ['run'], 'calls': ['outer', 'recur', 'pair'],
           'state': ['read', 'update', 'grow']}


def check(lib, arch, workloads=None, jit=False):
    default, runner = TARGETS[arch]
    cc = shlex.split(os.getenv('WASM_CC_' + arch.upper(), default))
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        root = Path(tmp)
        asm = ['.section .note.GNU-stack,"",@progbits']
        sources = EXPORTS
        driver = 'tests/wasm_linked.c'
        if workloads:
            binary, cases = workloads
            (root / 'workloads.wasm').write_bytes(binary)
            sources = {'workloads': list(cases)}
            driver = 'tests/wasm_compare.c'
            declarations, entries = [], []
            with (root / 'rows').open('wb') as rows:
                for i, (field, vectors) in enumerate(cases.items()):
                    if not field.isidentifier() or len(vectors) < 10000:
                        raise ValueError(field)
                    symbol = 'NULL' if jit else f'case{i}'
                    if not jit:
                        declarations.append(f'extern int case{i}(uint64_t *, uint64_t *);')
                    entries.append(f'{{"{field}", {symbol}, {len(vectors)}}},')
                    for arg, expected in vectors:
                        rows.write(struct.pack('<II', arg, expected))
            header = declarations + ['static const struct test tests[] = {', *entries, '};']
            (root / 'workloads.h').write_text('\n'.join(header) + '\n')
            asm += ['.section .rodata', '.balign 8', '.globl rows', 'rows:', f'.incbin "{root}/rows"']
        for name, fields in sources.items():
            wasm = root / (name + '.wasm')
            if not workloads:
                subprocess.run(['build/fiat0', f'tests/wasm_{name}.fi', wasm], check=True)
            asm += ['.section .rodata', f'.globl {name}, {name}_end', f'{name}:',
                    f'.incbin "{wasm}"', f'{name}_end:', '.text']
            if jit:
                continue
            module = Module(lib, stack, wasm.read_bytes())
            for i, field in enumerate(fields):
                program = own(stack, lib.fw_free, lib.fw_export_aot_for,
                              module.handle, arch.encode(), field.encode(), len(field))
                code = root / (field + '.bin')
                code.write_bytes(image(lib, program)[0])
                symbol = {'read': 'read_byte', 'grow': 'grow_memory'}.get(field, field)
                if workloads:
                    symbol = f'case{i}'
                asm += ['.balign 16', f'.globl {symbol}', f'{symbol}:', f'.incbin "{code}"']
        source = root / 'images.s'
        source.write_text('\n'.join(asm) + '\n')
        exe = root / 'run'
        options = ['-DFW_RUNTIME_ONLY']
        if jit:
            options = ['-DFW_TEST_JIT', '-Ibuild', f'-DFIAT_BLOB_HEADER="libfiat_blob_{arch}.h"',
                       'src/libfiat.c']
        subprocess.run([*cc, '-std=c99', '-O2', '-Wall', '-Wextra', '-static',
                        *options, '-I', root, driver, 'tools/fm/wasm.c',
                        'tools/fm/wasm_jit.c', source, '-o', exe], check=True)
        subprocess.run([*runner, exe], check=True, timeout=None if jit else 60, cwd=root)
        if workloads:
            mode = 'JIT' if jit else 'linked'
            print(f'{arch}: {sum(map(len, cases.values()))} {mode} workload results match Node')
        else:
            print(f'{arch}: linked runtime passed callbacks, traps, recursion, results and memory')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cross', action='store_true')
    parser.add_argument('--workloads', action='store_true')
    parser.add_argument('--jit', action='store_true', help='compile workloads on each target')
    args = parser.parse_args()
    targets = TARGETS if args.cross else ['x64']
    if args.jit:
        args.workloads = True
        subprocess.run(['make', 'build/wasm_rules.h', *[f'build/libfiat_blob_{a}.h'
                        for a in targets]], check=True)
    workloads = None
    if args.workloads:
        from wasm_workloads import compile_workloads, vectors
        with tempfile.TemporaryDirectory() as tmp:
            binary = compile_workloads(Path(tmp))
            workloads = binary, vectors(binary)
    lib = None
    if not args.jit:
        lib = state_api()
        lib.fw_export_aot_for.argtypes = [c.c_void_p, c.c_char_p, *lib.fw_export.argtypes[1:]]
        lib.fw_export_aot_for.restype = c.c_char_p
    for target in targets:
        check(lib, target, workloads, args.jit)
