#!/usr/bin/env python3
"""Linux x86-64 JIT benchmark. Requires build/libfiatwasm.so, wasmtime==36.0.0 and readelf.

python3 spikes/wasm_runtime_bench.py --output /tmp/wasm-runtime.json

Each sample compiles fresh binary input, instantiates it, then checks both
the first and warmed call. One checked C API call runs the entire guest loop.
Engine creation, WAT conversion, reference answers and teardown are untimed.
"""
import argparse
from contextlib import ExitStack
import ctypes as c
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
from statistics import mean, median, stdev, variance
import subprocess
import sys
import tempfile
from time import perf_counter_ns, thread_time_ns

import wasmtime as wt
from wasmtime import _ffi as ffi

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
from wasm_sum_bench import WAT as SUM
from wasm_integer import image
from wasm_state import own, state_api


# Sum 1..n through a ring of 16384 words. Every call reseeds the chain,
# so a warm invocation must produce the same result after a full wrap.
MEMORY = """(module
  (memory 1 1)
  (func (export "sum") (param $n i32) (result i32) (local $p i32) (local $i i32)
    i32.const 0 i32.const 0 i32.store
    block loop
      local.get $i local.get $n i32.eq br_if 1
      local.get $p i32.const 4 i32.add i32.const 65532 i32.and
      local.tee $p
      local.get $p i32.const 4 i32.sub i32.const 65532 i32.and i32.load
      local.get $i i32.const 1 i32.add local.tee $i
      i32.add i32.store
      br 0
    end end
    local.get $p i32.load))"""
WORKLOADS = {'sum': SUM, 'memory': MEMORY}


def wasmtime_size(module):
    # .text includes page padding. Keep function and trampoline sizes separate.
    data = module.serialize()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'module.elf'
        path.write_bytes(data)
        symbols = subprocess.check_output(['readelf', '-sW', path], text=True)
    rows = [line.split() for line in symbols.splitlines() if ' FUNC ' in line]
    bodies = [int(row[2]) for row in rows if '::function[' in row[7]]
    if len(bodies) != 1:
        raise ValueError('expected one Wasmtime function symbol')
    return {'function_bytes': bodies[0],
            'trampoline_bytes': sum(int(row[2]) for row in rows if 'trampoline' in row[7]),
            'serialized_module_bytes': len(data)}


def clock():
    return perf_counter_ns(), thread_time_ns()


def elapsed(start, end):
    return tuple(last - first for first, last in zip(start, end))


def fiat(stack, lib, wasm, n):
    arg, out = c.c_uint64(n), c.c_uint64()
    start = clock()
    module = own(stack, lib.fw_module_free, lib.fw_module_new, wasm, len(wasm))
    program = own(stack, lib.fw_free, lib.fw_export, module, b'sum', 3)
    compiled = clock()
    instance = own(stack, lib.fw_instance_free, lib.fw_instance_new, module)
    ready = clock()

    def call():
        status = lib.fw_invoke(instance, program, c.byref(arg), 1, c.byref(out))
        if status:
            raise RuntimeError(f'fw_invoke status {status}')
        return out.value

    return elapsed(start, compiled), elapsed(compiled, ready), call, lambda: {'entry_bytes': len(image(lib, program)[0])}


def wasmtime(stack, engine, wasm, n):
    # Use the pinned binding's checked C API, avoiding per-call Python type queries.
    arg, out = ffi.wasmtime_val_t(), ffi.wasmtime_val_t()
    arg.kind, arg.of.i32 = ffi.WASMTIME_I32, n
    trap = c.POINTER(ffi.wasm_trap_t)()
    start = clock()
    module = stack.enter_context(wt.Module(engine, wasm))
    compiled = clock()
    store = stack.enter_context(wt.Store(engine))
    instance = wt.Instance(store, module, [])
    func = instance.exports(store)['sum']
    context = store._context()
    ready = clock()

    def call():
        error = ffi.wasmtime_func_call(context, c.byref(func._func), c.byref(arg), 1,
                                       c.byref(out), 1, c.byref(trap))
        if error:
            raise wt.WasmtimeError._from_ptr(error)
        if trap:
            raise wt.Trap._from_ptr(trap)
        return out.of.i32 & 0xffffffff

    return elapsed(start, compiled), elapsed(compiled, ready), call, lambda: wasmtime_size(module)


def sample(runtime, api, wasm, n, measure_size):
    expected = n * (n + 1) // 2 & 0xffffffff
    with ExitStack() as stack:
        compile_ns, instantiate_ns, call, size = runtime(stack, api, wasm, n)

        def checked():
            start = clock()
            result = call()
            duration = elapsed(start, clock())
            if result != expected:
                raise AssertionError(f'{runtime.__name__}({n}) returned {result}, expected {expected}')
            return duration

        first = checked()
        checked()  # extra warmup
        warm = checked()
        times = {}
        for index, prefix in enumerate(('', 'cpu_')):
            compile_time = compile_ns[index]
            instantiate = instantiate_ns[index]
            times.update({prefix + 'compile_ns': compile_time,
                          prefix + 'instantiate_ns': instantiate,
                          prefix + 'first_call_ns': first[index],
                          prefix + 'cold_total_ns': compile_time + instantiate + first[index],
                          prefix + 'warm_call_ns': warm[index],
                          prefix + 'warm_ns_per_iteration': warm[index] / n})
        times['warm_iterations_per_second'] = n * 1e9 / warm[0]
        return times, size() if measure_size else None


def summarize(rows):
    result = {}
    for metric in rows[0]:
        values = [row[metric] for row in rows]
        result[metric] = dict(median=median(values), mean=mean(values),
                              sample_stdev=stdev(values), sample_variance=variance(values))
    return result


def benchmark(wat, lib, engine, args, baseline):
    wasm = bytes(wt.wat2wasm(wat))
    wt.Module.validate(engine, wasm)
    error = lib.fw_validate(wasm, len(wasm), None)
    if error:
        raise ValueError(error.decode())
    runtimes = [('fiat', fiat, lib), ('wasmtime', wasmtime, engine)]
    if baseline is not None:
        runtimes.append(('baseline', fiat, baseline))
    results = {name: {'samples': []} for name, _, _ in runtimes}
    for i in range(args.samples):
        for name, fn, api in runtimes:
            row, size = sample(fn, api, wasm, args.iterations, i == args.samples - 1)
            result = results[name]
            result['samples'].append(row)
            if size:
                result['size'] = size
        runtimes.append(runtimes.pop(0))
    for result in results.values():
        result['summary'] = summarize(result['samples'])
    return dict(wasm_bytes=len(wasm), wasm_sha256=sha256(wasm).hexdigest(), runtimes=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--samples', type=int, default=16)
    parser.add_argument('--iterations', type=int, default=1_000_000)
    parser.add_argument('--workload', choices=['all', *WORKLOADS], default='all')
    parser.add_argument('--output', type=Path, help='write JSON here instead of stdout')
    parser.add_argument('--baseline', type=Path, help='also measure another libfiatwasm.so')
    args = parser.parse_args()
    if args.samples < 2 or not 1 <= args.iterations < 2**31:
        parser.error('need at least two samples and 1..2147483647 iterations')
    if platform.system() != 'Linux' or platform.machine() != 'x86_64':
        parser.error('requires Linux x86-64')
    if version('wasmtime') != '36.0.0':
        parser.error('install wasmtime==36.0.0')
    lib = state_api()
    lib.fw_validate.argtypes = [c.c_void_p, c.c_size_t, c.POINTER(c.c_size_t)]
    lib.fw_validate.restype = c.c_char_p
    config = wt.Config()
    config.strategy = 'cranelift'
    config.cranelift_opt_level = 'speed'
    config.parallel_compilation = False
    cpu = next(line.split(':', 1)[1].strip() for line in Path('/proc/cpuinfo').read_text().splitlines()
               if line.startswith('model name'))
    revision = subprocess.check_output(['git', 'describe', '--always', '--dirty', '--abbrev=40'],
                                       cwd=ROOT, text=True).strip()
    report = dict(wasmtime=version('wasmtime'), wasmtime_compiler='Cranelift speed, serial, default cache off',
                  python=platform.python_version(), host=platform.platform(), cpu=cpu,
                  affinity=sorted(os.sched_getaffinity(0)),
                  fiat_revision=revision,
                  fiat_library_sha256=sha256(Path(lib._name).read_bytes()).hexdigest(),
                  iterations=args.iterations, samples=args.samples, workloads={},
                  method=['Wall time plus calling thread CPU time (cpu_ prefix).',
                          'Rotate the first runtime to the end after each sample, starting with Fiat.',
                          'Compile includes validation and code generation for the sole export.',
                          'Instantiation includes Wasmtime Store creation and export lookup.',
                          'Cold total sums compilation, instantiation and first call on a fresh module.',
                          'Engine and libraries reused. One extra call before each warm sample.',
                          'Each checked call includes ctypes and runs the loop in native guest code.'])
    baseline = None
    if args.baseline:
        baseline = state_api(args.baseline.resolve())
        report['baseline_library_sha256'] = sha256(args.baseline.read_bytes()).hexdigest()
    with wt.Engine(config) as engine:
        for name, wat in WORKLOADS.items():
            if args.workload in ('all', name):
                report['workloads'][name] = benchmark(wat, lib, engine, args, baseline)
    data = json.dumps(report, indent=2, allow_nan=False) + '\n'
    if args.output:
        args.output.write_text(data)
    else:
        sys.stdout.write(data)


if __name__ == '__main__':
    main()
