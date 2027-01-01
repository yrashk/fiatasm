"""Warm sum-loop experiment on Linux x86-64. Requires wasmtime==36.0.0
and make build/fiat0 build/fiatm. Only the fixed fixture below is executable.
The standalone meaning is a hand-written control for #269 instruction selection.
"""

import ctypes
from pathlib import Path
import platform
import statistics
import subprocess
import tempfile
import time

import wasmtime

from wasm_compile import ROOT, FIAT0, decode_wasm_module, load_wasm_opcode_table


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


def lira_source(wasm):
    mod = decode_wasm_module(wasm, load_wasm_opcode_table())
    locals_, body = mod['codes'][0]
    assert locals_ == [0x7f]
    # SysV r0 is n, r1 points to private slots, r6 returns the result.
    return f"""; Fixed sum leaf adapter. Preserve s0 and s1. No imports or memory.
include "{ROOT}/lib/std.fi"
include "{ROOT}/lib/lira-x64.fi"
include "{ROOT}/lib/wasm-on-lira.fi"
wl.init
wl.fn_sig 0, 1, i32
push s0
mov s0, r1
st [s0 + 0], r0
add s0, 8
wl.push_ty i32
w.call 0
ld r6, [s0 + -8]
pop s0
return
wl.fn_begin 0, 1, 1, i32
wl.local 0, i32
wl.local 1, i32
{chr(10).join(body)}
wl.fn_end
"""


def main():
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        raise SystemExit('requires Linux x86_64')
    wasm = wasmtime.wat2wasm(WAT)
    engine = wasmtime.Engine()
    store = wasmtime.Store(engine)
    instance = wasmtime.Instance(store, wasmtime.Module(engine, wasm), [])
    guest = instance.exports(store)['sum']
    slots = (ctypes.c_uint64 * 4)()
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        src = base / 'sum.fi'
        src.write_text(lira_source(wasm))
        meaning = base / 'sum.meaning'
        meaning.write_text(MEANING)
        subprocess.run([FIAT0, src, base / 'lira'], check=True)
        src.write_text(REGISTERS)
        subprocess.run([FIAT0, src, base / 'registers'], check=True)
        subprocess.run([ROOT + '/build/fiatm', 'synth', '--target', 'x64',
                        meaning, '--rank', 'speed', '-o', base / 'direct'], check=True)
        run(base, guest, store, slots)


def run(base, guest, store, slots):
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

        lira = native('lira', ctypes.c_void_p)
        direct = native('direct')
        calls = [('lira', lambda n: lira(n, slots)), ('registers', native('registers')),
                 ('direct', direct),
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
