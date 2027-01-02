"""Cross-compile build/fiat.wasm, then assemble src/fiat-x64.fi on the target.

Run from the repository root. Uses the cross compilers and environment
overrides from wasm_linked.py. Only .fi files in src and lib reach the guest.
"""
import argparse
from contextlib import ExitStack
import ctypes as c
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

from wasm_linked import TARGETS
from wasm_selfhost import ROOT, SOURCE, OUTPUT
from wasm_state import Module, image, own, state_api


def sources(root):
    # Pack a read-only virtual tree. The callback never opens a host path.
    inputs = {}
    for tree in ('src', 'lib'):
        base = ROOT / tree
        for path in base.rglob('*.fi'):
            if path.resolve().is_relative_to(base) and path.is_file():
                inputs[path.relative_to(ROOT).as_posix()] = path.read_bytes()
    dirs = {}
    for name in inputs:
        path = Path(name)
        while path.parent != Path('.'):
            dirs.setdefault(path.parent.as_posix(), set()).add(path.name)
            path = path.parent
    for name, entries in dirs.items():
        inputs[name] = b''.join(entry.encode() + b'\0' for entry in sorted(entries))
    with (root / 'files').open('wb') as data, (root / 'files.h').open('w') as catalog:
        for name, content in sorted(inputs.items()):
            # Emit bytes of the UTF-8 path as octal escapes inside a C string.
            path = ''.join(f'\\{byte:03o}' for byte in name.encode())
            print(f'{{"{path}", {data.tell()}, {len(content)}, {int(name in dirs)}}},', file=catalog)
            data.write(content)


def check(lib, arch):
    default, runner = TARGETS[arch]
    cc = shlex.split(os.getenv('WASM_CC_' + arch.upper(), default))
    wasm = (ROOT / 'build/fiat.wasm').read_bytes()
    expected = (ROOT / 'build/fiat-x64').read_bytes()
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        root = Path(tmp)
        module = Module(lib, stack, wasm)
        print(f'{arch}: compiling _start', flush=True)
        program = own(stack, lib.fw_free, lib.fw_export_aot_for, module.handle,
                      arch.encode(), b'_start', 6)
        code, _ = image(lib, program)
        (root / 'entry.bin').write_bytes(code)
        (root / 'fiat.wasm').write_bytes(wasm)
        sources(root)
        asm = root / 'images.s'
        asm.write_text(f""".section .note.GNU-stack,"",@progbits
.section .rodata
.globl wasm, wasm_end, files
wasm:
.incbin "{root}/fiat.wasm"
wasm_end:
files:
.incbin "{root}/files"
.text
.balign 16
.globl guest_entry
guest_entry:
.incbin "{root}/entry.bin"
""")
        exe = root / 'selfhost'
        subprocess.run([*cc, '-std=c99', '-O2', '-Wall', '-Wextra', '-static',
                        '-DFW_RUNTIME_ONLY', '-I', root, 'tests/wasm_selfhost_cross.c',
                        'tools/fm/wasm.c', 'tools/fm/wasm_jit.c', asm, '-o', exe], check=True)
        print(f'{arch}: running {len(code)} linked bytes', flush=True)
        actual = subprocess.check_output([*runner, exe, SOURCE, OUTPUT], cwd=root)
        if actual != expected:
            offset = next((i for i, (a, b) in enumerate(zip(actual, expected)) if a != b),
                          min(len(actual), len(expected)))
            raise AssertionError(f'{arch}: mismatch at byte {offset}, '
                                 f'got {len(actual)} bytes, expected {len(expected)}')
        print(f'{arch}: {SOURCE} matches build/fiat-x64 ({len(actual)} bytes)', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--arch', choices=TARGETS, action='append')
    args = parser.parse_args()
    lib = state_api()
    lib.fw_export_aot_for.argtypes = [c.c_void_p, c.c_char_p, *lib.fw_export.argtypes[1:]]
    lib.fw_export_aot_for.restype = c.c_char_p
    for target in args.arch or ('a64', 'rv64'):
        check(lib, target)
