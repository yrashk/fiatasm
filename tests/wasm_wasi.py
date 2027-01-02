#!/usr/bin/env python3
"""Check the bounded WASI example with freestanding clang wasm32 commands.

Requires build/libfiatwasm.so, cc, clang and wasm-ld.
"""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]

GUEST = r"""
typedef unsigned u32;
typedef struct { u32 ptr, len; } Vec;
#define WASI(name) __attribute__((import_module("wasi_snapshot_preview1"), import_name(#name)))
WASI(args_sizes_get) int sizes(u32, u32);
WASI(args_get) int args(u32, u32);
WASI(fd_write) int writev(u32, u32, u32, u32);
WASI(proc_exit) void done(u32);
#define CHECK(test) do { if (!(test)) done(__LINE__); } while (0)

void _start(void) {
    u32 end = __builtin_wasm_memory_size(0) * 65536;
    u32 count = 99, bytes, table[4], written = 99;
    char buf[14];
    CHECK(sizes((u32)&count, end - 3) == 21 && count == 99);
    CHECK(!sizes((u32)&count, (u32)&bytes) && count == 4 && bytes == sizeof buf);
    CHECK(args(end - 15, (u32)buf) == 21);
    CHECK(args((u32)table, end - 13) == 21);
    CHECK(args((u32)table, (u32)table) == 28);
    CHECK(!args((u32)table, (u32)buf));
    CHECK(table[0] == (u32)buf && table[1] == (u32)buf + 6);
    CHECK(table[2] == (u32)buf + 10 && table[3] == (u32)buf + 11);
    CHECK(!buf[5] && !buf[9] && !buf[10] && !buf[13]);

    Vec v[3] = {{table[0], 5}, {table[1], 3}, {end - 1, 2}};
    u32 p = (u32)v, out = (u32)&written;
    CHECK(writev(3, p, 1, out) == 8);
    CHECK(writev(1, p, 17, out) == 28);
    CHECK(writev(1, p, ~0u, out) == 28);
    CHECK(writev(1, end - 7, 1, out) == 21);
    CHECK(writev(1, p, 1, end - 3) == 21);
    CHECK(writev(1, p, 3, out) == 21 && written == 99);
    v[2].ptr = ~0u;
    CHECK(writev(1, p, 3, out) == 21);
    CHECK(!writev(1, end, 0, out) && written == 0);
    v[2].ptr = table[3];
    CHECK(!writev(1, p, 3, out) && written == 10);
    CHECK(!writev(2, p, 1, out) && written == 5);
    v[0].ptr = 0;
    v[0].len = 65536;
    CHECK(writev(2, p, 1, out) == 22 && written == 5);
    v[0].len = 65520;
    CHECK(writev(1, p, 2, out) == 22 && written == 5);
    done(73);
    __builtin_trap();
}
"""


def main():
    with tempfile.TemporaryDirectory() as tmp:
        host = Path(tmp) / 'wasi'
        module = Path(tmp) / 'command.wasm'
        subprocess.run(['cc', '-std=c99', '-Wall', '-Wextra', '-Werror', '-O2', '-Itools/fm',
                        'examples/wasm/wasi.c', '-Lbuild', '-lfiatwasm', f'-Wl,-rpath,{ROOT}/build',
                        '-o', host], cwd=ROOT, check=True)

        def check(source, code, stdout=b'', stderr=b''):
            subprocess.run(['clang', '--target=wasm32', '-O2', '-nostdlib', '-Wl,--no-entry',
                            '-Wl,--export=_start', '-x', 'c', '-', '-o', module],
                           input=source, text=True, check=True)
            proc = subprocess.run([host, 'guest', 'a b', '', 'λ'], input=module.read_bytes(),
                                  capture_output=True, timeout=30)
            if (proc.returncode, proc.stdout, proc.stderr) != (code, stdout, stderr):
                raise AssertionError(f'exit {proc.returncode}, stdout {proc.stdout[:80]!r}, '
                                     f'stderr {proc.stderr[:160]!r}')

        check(GUEST, 73, 'guesta bλ'.encode(), b'guest')
        check('void _start(void) {}', 0)
        check('void _start(void) { __builtin_trap(); }', 125, stderr=b'guest status 11\n')
        check(GUEST.replace('WASI(fd_write)', 'WASI(fd_read)'), 125, stderr=b'unknown import\n')
        print('WASI Preview 1 subset: argv, fd_write, proc_exit, bounds and denied import passed')


if __name__ == '__main__':
    main()
