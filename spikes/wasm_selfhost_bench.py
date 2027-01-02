#!/usr/bin/env python3
"""Time a complete Fiat assembly in Wasmtime 36.0.0 or a Fiat JIT library.

Run from the project root. Use --library to measure another compiler build.
Pass both --baseline and --library to rotate three engines on identical input.
Run with taskset to pin all timing samples to one CPU.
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
import statistics
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests'))
from wasm_selfhost import Binding, Device, EXIT, Fiat, ROOT, SOURCE, verify
from wasm_state import image, own, state_api


class GuestExit(Exception):
    pass


def fiat_sample(stack, lib, wasm):
    module = Fiat(lib, stack, wasm)
    program = own(stack, lib.fw_free, lib.fw_export, module.handle, b'_start', 6)
    compiled = clocks()
    instance = module.instance()
    ready = clocks()
    status = lib.fw_invoke(instance, program, None, 0, None)
    finished = clocks()
    return compiled, ready, finished, instance, status, len(image(lib, program)[0])


def wasmtime_sample(stack, engine, wasm):
    import wasmtime as wt

    module = stack.enter_context(wt.Module(engine, wasm))
    compiled = clocks()
    store = stack.enter_context(wt.Store(engine))
    device = Device()

    def callback(caller, op, a, b, n):
        memory = caller.get('memory')
        slots = (c.c_uint64 * 4)(op, a, b, n)
        device.grow = lambda pages: memory.grow(caller, pages)
        status = device.call(None, slots, memory.data_ptr(caller), memory.data_len(caller))
        if status:
            raise GuestExit(status)
        return c.c_int64(slots[0]).value

    host = wt.Func(store, module.imports[0].type, callback, access_caller=True)
    instance = wt.Instance(store, module, [host])
    instance.device = device
    start = instance.exports(store)['_start']
    ready = clocks()
    try:
        start(store)
    except GuestExit as exc:
        status = exc.args[0]
    else:
        raise AssertionError('guest returned without DEV_EXIT')
    finished = clocks()
    return compiled, ready, finished, instance, status, None


def clocks():
    return time.perf_counter_ns(), time.thread_time_ns()


def measure(runtime, api, wasm, expected):
    with ExitStack() as stack:
        start = clocks()
        compiled, ready, finished, instance, status, size = runtime(stack, api, wasm)
        verify(runtime.__name__, instance, status, expected)
        times = {}
        for i, unit in enumerate(('wall_ns', 'thread_ns')):
            times['compile_' + unit] = compiled[i] - start[i]
            times['instantiate_' + unit] = ready[i] - compiled[i]
            times['execute_' + unit] = finished[i] - ready[i]
            times['total_' + unit] = finished[i] - start[i]
        return times, size


def fiat_api(path):
    api = state_api(path.resolve())
    ptr = c.c_void_p
    api.fw_instance_link.argtypes = [ptr, c.POINTER(Binding), c.c_size_t, c.POINTER(ptr)]
    api.fw_instance_link.restype = c.c_char_p
    api.fw_instance_grow.argtypes = [ptr, c.c_uint32]
    api.fw_instance_grow.restype = c.c_int
    return api


def summarize(rows):
    result = {}
    for metric in rows[0]:
        values = [row[metric] for row in rows]
        result[metric] = dict(median=statistics.median(values),
                              sample_stdev=statistics.stdev(values))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--library', type=Path, help='Fiat JIT shared object, otherwise Wasmtime')
    parser.add_argument('--baseline', type=Path, help='also compare this Fiat build and Wasmtime')
    parser.add_argument('--wasm', type=Path, default=ROOT / 'build/fiat.wasm')
    parser.add_argument('--revision', help='source revision used for the supplied library')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--samples', type=int, default=3)
    args = parser.parse_args()
    if args.samples < 2:
        parser.error('need at least two samples')
    wasm = args.wasm.read_bytes()
    expected = (ROOT / 'build/fiat-x64').read_bytes()
    if args.baseline and not args.library:
        parser.error('--baseline requires --library')
    report = dict(source=SOURCE, wasm_sha256=sha256(wasm).hexdigest(),
                  output_bytes=len(expected), output_sha256=sha256(expected).hexdigest(),
                  checkout=subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                  affinity=sorted(os.sched_getaffinity(0)), host=platform.platform(),
                  cpu=next(line.split(':', 1)[1].strip() for line in Path('/proc/cpuinfo').read_text().splitlines()
                           if line.startswith('model name')),
                  python=platform.python_version(),
                  method=['Fresh module and instance per sample. Engine and library loading excluded.',
                          'Compile includes validation. Instantiate includes binding env.dev.',
                          'Execution includes device calls, source reads and guest exit.',
                          'Every sample matched build/fiat-x64 in full. Verification and teardown excluded.'])
    results = {}
    runners = []
    with ExitStack() as stack:
        for name, path in [('baseline', args.baseline), ('current', args.library)]:
            if path:
                runners.append((name, fiat_sample, fiat_api(path)))
                results[name] = dict(runtime='Fiat JIT', samples=[],
                                     library_sha256=sha256(path.read_bytes()).hexdigest())
        if args.library:
            results['current']['revision'] = args.revision
        if not args.library or args.baseline:
            import wasmtime as wt
            if version('wasmtime') != '36.0.0':
                parser.error('install wasmtime==36.0.0')
            config = wt.Config()
            config.strategy = 'cranelift'
            config.cranelift_opt_level = 'speed'
            config.parallel_compilation = False
            runners.append(('wasmtime', wasmtime_sample, stack.enter_context(wt.Engine(config))))
            results['wasmtime'] = dict(runtime='Wasmtime 36.0.0, Cranelift speed, serial', samples=[])
        order = []
        for i in range(args.samples):
            order.append([name for name, _, _ in runners])
            for name, runtime, api in runners:
                times, size = measure(runtime, api, wasm, expected)
                if size is not None:
                    results[name]['entry_bytes'] = size
                results[name]['samples'].append(times)
                print(f"{name} sample {i+1}: {times['execute_thread_ns']/1e9:.3f} CPU seconds", flush=True)
            runners.append(runners.pop(0))
    for entry in results.values():
        entry['summary'] = summarize(entry['samples'])
    if args.baseline:
        report.update(order=order, results=results)
    else:
        report.update(next(iter(results.values())))
    args.output.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
