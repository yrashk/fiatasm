"""Warm sum-loop experiment on Linux x86-64. Requires wasmtime==36.0.0
and make build/libfiatwasm.so build/fiatm. Only the fixed fixture below is executable.
The standalone meaning is a hand-written control for #269 instruction selection.
"""

import ctypes
from pathlib import Path
import platform
import statistics
import subprocess
import sys
import tempfile
import time

import wasmtime

from wasm_compile import ROOT, FIAT0

sys.path.insert(0, str(Path(ROOT) / 'tests'))
from wasm_integer import library, compile_export, image


WAT = """(module
  (func (export "sum") (param i32) (result i32) (local i32)
    block loop
      local.get 0 i32.eqz br_if 1
      local.get 1 local.get 0 i32.add local.set 1
      local.get 0 i32.const 1 i32.sub local.set 0
      br 0
    end end
    local.get 1))"""

# n is zero-extended at entry. The guard excludes underflow.
MEANING = """meaning sum(n: u64) -> u64
    acc = 0
    while n != 0
        acc = acc + n
        acc = acc & 4294967295
        n = n - 1
    end
    return acc
end
"""


REGISTERS = f"""; Register control for sum. SysV zero-extended n in r0, result r6.
; Clobbers r0, r1, r6. All s registers preserved.
include "{ROOT}/lib/std.fi"
include "{ROOT}/lib/lira-x64.fi"
set r6, 0
set r1, 4294967295
again:
jeq r0, 0, done
add r6, r0
and r6, r1
sub r0, 1
jmp again
done:
return
"""


def main():
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        raise SystemExit('requires Linux x86_64')
    wasm = bytes(wasmtime.wat2wasm(WAT))
    engine = wasmtime.Engine()
    store = wasmtime.Store(engine)
    instance = wasmtime.Instance(store, wasmtime.Module(engine, wasm), [])
    guest = instance.exports(store)['sum']
    lib = library()
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        src = base / 'sum.fi'
        meaning = base / 'sum.meaning'
        meaning.write_text(MEANING)
        src.write_text(REGISTERS)
        subprocess.run([FIAT0, src, base / 'registers'], check=True)
        subprocess.run([ROOT + '/build/fiatm', 'synth', '--target', 'x64',
                        meaning, '--rank', 'speed', '-o', base / 'direct'], check=True)
        program = compile_export(lib.fw_compile, wasm, 'sum')
        try:
            code, slots = image(lib, program)
            print('Lira JIT', len(code), 'bytes,', slots, 'slots')
            run(base, guest, store, lib, program)
        finally:
            lib.fw_free(program)


def run(base, guest, store, lib, program):
    import mmap
    from contextlib import ExitStack

    libc = ctypes.CDLL(None, use_errno=True)
    libc.mprotect.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
    with ExitStack() as stack:
        def native(name, *args):
            code = (base / name).read_bytes()
            buf = stack.enter_context(mmap.mmap(-1, len(code), flags=mmap.MAP_PRIVATE))
            buf.write(code)
            addr = ctypes.addressof(ctypes.c_char.from_buffer(buf))
            if libc.mprotect(addr, len(code), mmap.PROT_READ | mmap.PROT_EXEC):
                raise OSError(ctypes.get_errno(), 'mprotect')
            print(name, len(code), 'bytes')
            return ctypes.CFUNCTYPE(ctypes.c_uint64, ctypes.c_uint64, *args)(addr)

        def lira(n):
            arg = ctypes.c_uint64(n)
            result = ctypes.c_uint64()
            status = lib.fw_call(program, ctypes.byref(arg), 1, ctypes.byref(result))
            if status:
                raise RuntimeError(f'fw_call trapped with status {status}')
            return result.value

        direct = native('direct')
        calls = [('lira', lira), ('registers', native('registers')),
                 ('manual meaning', direct),
                 ('wasmtime', lambda n: guest(store, n) & 0xffffffff)]
        samples = {name: [] for name, _ in calls}
        for n in [0, 1, 10, 65536, 1000000] + [1000000] * 15:
            for name, call in calls:
                start = time.perf_counter_ns()
                result = call(n)
                elapsed = time.perf_counter_ns() - start
                expected = (n * (n + 1) // 2) & 0xffffffff
                if result != expected:
                    raise ValueError(f'{name}({n}) returned {result}, expected {expected}')
                if n == 1000000:
                    samples[name].append(elapsed)
            calls = calls[1:] + calls[:1]
        for name, times in samples.items():
            times = times[1:]  # discard the first full-size warmup
            print(name, 'median ns/iteration', statistics.median(times) / 1000000,
                  'raw ns/call', times)


if __name__ == '__main__':
    main()
