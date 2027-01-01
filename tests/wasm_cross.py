"""Cross-compile integer exports and run them with a freestanding C caller.

Requires clang, ld.lld and QEMU user-mode. Guest code and test vectors enter
the executable byte-for-byte via .incbin. No target sysroot is required.
"""

import argparse
import ctypes as c
from functools import partial
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

from wasm_integer import compile_export, image, library
from wasm_suite import inventory

# Linux write (64) and exit (93) on both targets. Return the first failing
# row to the Python runner, preserving a useful diagnostic for large sets.
START = {
    'a64': """
    bl verify
    str x0, [sp, #-16]!
    mov x1, sp
    mov x0, #1
    mov x2, #8
    mov x8, #64
    svc #0
    mov x0, #0
    mov x8, #93
    svc #0
""",
    'rv64': """
    call verify
    addi sp, sp, -16
    sd a0, 0(sp)
    mv a1, sp
    li a0, 1
    li a2, 8
    li a7, 64
    ecall
    li a0, 0
    li a7, 93
    ecall
""",
}

CHECK = """
typedef unsigned long long word;
typedef int (*entry)(word *);
extern const word vectors[][5];
word verify(void) {
    word slots[CAPACITY];
    for (word i = 0; i < COUNT; i++) {
        const word *row = vectors[i];
        for (word j = 0; j < CAPACITY; j++) slots[j] = 0;
        slots[0] = row[1];
        slots[1] = row[2];
        int status = entries[row[0]](slots);
        if ((word)status != row[3] || (!status && slots[0] != row[4]))
            return i + 1;
    }
    return 0;
}
"""


def cross_image(lib, arch, wasm, field):
    lib.fw_aot_for.argtypes = [c.c_char_p, *lib.fw_aot.argtypes]
    lib.fw_aot_for.restype = c.c_char_p
    program = compile_export(partial(lib.fw_aot_for, arch.encode()), wasm, field)
    try:
        return image(lib, program)
    finally:
        lib.fw_free(program)


def replay_cross(arch, images, calls):
    triple = 'aarch64-linux-gnu' if arch == 'a64' else 'riscv64-linux-gnu'
    runner = 'qemu-' + triple.split('-')[0]
    linker = shutil.which('ld.lld') or shutil.which('ld.lld-18')
    if not linker:
        raise SystemExit('ld.lld is required')
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        asm = ['.text', '.globl _start', '_start:', START[arch]]
        decls, names = [], []
        for i, (code, _) in enumerate(images):
            (root / f'{i}.bin').write_bytes(code)
            asm += ['.balign 16', f'.globl fn{i}', f'fn{i}:', f'.incbin "{i}.bin"']
            decls.append(f'extern int fn{i}(unsigned long long *);')
            names.append(f'fn{i}')
        asm += ['.section .rodata', '.balign 8', '.globl vectors', 'vectors:', '.incbin "rows"']
        (root / 'entry.s').write_text('\n'.join(asm) + '\n')
        with (root / 'rows').open('wb') as out:
            for index, args, (status, result), _ in calls:
                if len(args) > 2:
                    raise ValueError('cross fixture takes at most two inputs')
                out.write(struct.pack('<5Q', index, *args, *([0] * (2-len(args))), status, result))
        capacity = max(2, max(size for _, size in images))
        decls.append('static int (*const entries[])(unsigned long long *) = {' + ','.join(names) + '};')
        (root / 'check.c').write_text('\n'.join(decls) + CHECK)
        subprocess.run(['clang', '--target=' + triple, '-ffreestanding', '-O2', '-fno-stack-protector',
                        f'-DCAPACITY={capacity}', f'-DCOUNT={len(calls)}',
                        '-c', 'check.c', 'entry.s'], cwd=root, check=True)
        subprocess.run([linker, '-static', '-o', 'run', 'entry.o', 'check.o'], cwd=root, check=True)
        out = subprocess.check_output([runner, './run'], cwd=root, timeout=30)
        failure, = struct.unpack('<Q', out)
        if failure:
            raise AssertionError(f'{arch}: failed row {failure}: {calls[failure-1]}')


def run(lib, arch, path):
    import json
    images, calls = [], []
    traps = {'integer divide by zero': 12, 'integer overflow': 13, 'unreachable': 11}
    for cmd in json.loads(path.read_text())['commands']:
        if cmd['type'] == 'module':
            wasm = (path.parent / cmd['filename']).read_bytes()
            exports = {}
        elif cmd['type'] in ('assert_return', 'assert_trap'):
            field = cmd['action']['field']
            if field not in exports:
                exports[field] = len(images)
                images.append(cross_image(lib, arch, wasm, field))
            args = [int(arg['value']) for arg in cmd['action']['args']]
            expected = ((traps[cmd['text']], 0) if cmd['type'] == 'assert_trap'
                        else (0, int(cmd['expected'][0]['value'])))
            calls.append((exports[field], args, expected, cmd['line']))
        elif cmd['type'] not in ('assert_invalid', 'assert_malformed'):
            raise ValueError(cmd['type'])
    replay_cross(arch, images, calls)
    print(f'{arch} {path.stem}: {len(calls)} linked AOT calls passed', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', type=Path)
    args = parser.parse_args()
    inventory(args.suite)
    lib = library()
    for target in START:
        for script in ('i32', 'i64', 'int_literals', 'int_exprs'):
            run(lib, target, args.suite / (script + '.json'))
