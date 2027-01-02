#!/usr/bin/env python3
"""Paired warm guest execution on Linux x86-64. Requires clang + wasm-ld,
Node and wasmtime==36.0.0. Build each Fiat library from its own source tree.

python3 spikes/wasm_clang_bench.py --baseline /tmp/perf278/base.so \
    --cpu 2 --samples 15 --output /tmp/perf278/paired.json

The guest wrapper loops over seeded inputs and calls the original Clang
function directly. Timings include one checked host API call, guest loop,
argument loads and result stores. Preparation and result checks are untimed.
Each batch uses 10,000 rows, repeated 16 times for short scalar functions.
The JSON records total batch ns, median absolute deviations and paired
time ratios. baseline_over_current > 1 indicates a faster current library.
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
import random
from statistics import median
import struct
import subprocess
import sys
import tempfile
from time import perf_counter_ns, thread_time_ns

import wasmtime as wt
from wasmtime import _ffi as ffi

from wasm_compile import read_uleb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
import wasm_clang
import wasm_workloads
from wasm_state import Module, own, state_api
from wasm_integer import image

COUNT = 10000
SEED = 106
OUT = COUNT * 16
FLAGS = ['clang', '--target=wasm32', '-O2', '-nostdlib', '-Wl,--no-entry']
ENGINES = ('baseline', 'current', 'wasmtime')


def bodies(data):
    pos = 8
    while pos < len(data):
        section = data[pos]
        size, pos = read_uleb(data, pos + 1)
        if section == 10:
            count, pos = read_uleb(data, pos)
            for _ in range(count):
                length, pos = read_uleb(data, pos)
                yield data[pos:pos+length]
                pos += length
            return
        pos += size


def wrapper(name, bits, arity, repeat):
    # Match the signed C declarations even though the Wasm ABI has no signedness.
    ty = ('int' if name == 'quotient' else 'long long' if name == 'minimum64'
          else 'unsigned' if bits == 32 else 'unsigned long long')
    args = ', '.join(f'input[{arity} * i + {j}]' for j in range(arity))
    return f"""
extern {ty} {name}({', '.join([ty] * arity)});
unsigned batch_{name}(unsigned char *base) {{
    {ty} *input = ({ty} *)base, *output = ({ty} *)(base + {OUT});
    for (unsigned r = 0; r < {repeat}; ++r)
        for (unsigned i = 0; i < {COUNT}; ++i)
            output[i] = {name}({args});
    return {COUNT * repeat};
}}
"""


def fixtures(tmp, group, exports, repeat):
    original = tmp / f'{group}.wasm'
    flags = FLAGS + [f'-Wl,--export={name}' for name in exports]
    if group == 'scalar':
        src = tmp / 'scalar.c'
        src.write_text(wasm_clang.SOURCE)
        subprocess.run([*flags, src, '-o', original], check=True)
    else:
        src = ROOT / 'tests/wasm_workloads.c'
        wasm_workloads.compile_workloads(tmp)
    driver = tmp / f'{group}-batch.c'
    driver.write_text(''.join(wrapper(name, *sig, repeat) for name, sig in exports.items()))
    batch = tmp / f'{group}-batch.wasm'
    subprocess.run([*flags, *(f'-Wl,--export=batch_{name}' for name in exports),
                    src, driver, '-o', batch], check=True)
    data = batch.read_bytes()
    before, after = list(bodies(original.read_bytes())), list(bodies(data))
    if not before or before != after[:len(before)] or len(after) != len(before) + len(exports):
        raise AssertionError(f'{group} compiler changed the original Wasm code bodies')
    return original, data


def vectors(original, exports):
    # Reference calls are made to the original module without wrappers.
    for name, (bits, arity) in exports.items():
        rng = random.Random(SEED)
        rows = [[rng.getrandbits(bits) for _ in range(arity)] for _ in range(COUNT)]
        payload = dict(name=name, bits=bits, rows=[list(map(str, row)) for row in rows])
        results = json.loads(subprocess.check_output(
            ['node', '-e', wasm_clang.NODE, original], input=json.dumps(payload), text=True))
        fmt = 'I' if bits == 32 else 'Q'
        inputs = struct.pack(f'<{COUNT * arity}{fmt}', *(x for row in rows for x in row))
        expected = struct.pack(f'<{COUNT}{fmt}', *map(int, results))
        yield name, inputs, expected


def fiat(stack, lib, data, pages=4):
    module = Module(lib, stack, data)
    state = module.instance()
    lib.fw_instance_grow.argtypes = [c.c_void_p, c.c_uint32]
    lib.fw_instance_grow.restype = c.c_int
    lib.fw_instance_memory.argtypes = [c.c_void_p, c.POINTER(c.c_size_t)]
    lib.fw_instance_memory.restype = c.c_void_p
    offset = lib.fw_instance_grow(state, pages) * 65536
    size = c.c_size_t()
    address = lib.fw_instance_memory(state, c.byref(size))
    if not address or offset < 0 or size.value < offset + OUT + COUNT * 8:
        raise RuntimeError('could not reserve guest memory')

    def prepare(name):
        field = name.encode()
        program = own(stack, lib.fw_free, lib.fw_export, module.handle, field, len(field))
        arg, out = c.c_uint64(offset), c.c_uint64()

        def call():
            status = lib.fw_invoke(state, program, c.byref(arg), 1, c.byref(out))
            if status:
                raise RuntimeError(f'{name} trapped with status {status}')
            return out.value

        return address + offset, call, len(image(lib, program)[0])
    return prepare


def wasmtime(stack, engine, data, pages=4):
    module = stack.enter_context(wt.Module(engine, data))
    store = stack.enter_context(wt.Store(engine))
    instance = wt.Instance(store, module, [])
    exports = instance.exports(store)
    memory = exports['memory']
    offset = memory.grow(store, pages) * 65536
    address = c.addressof(memory.data_ptr(store).contents) + offset
    context = store._context()

    def prepare(name):
        func = exports[name]
        arg, out = ffi.wasmtime_val_t(), ffi.wasmtime_val_t()
        arg.kind, arg.of.i32 = ffi.WASMTIME_I32, offset
        trap = c.POINTER(ffi.wasm_trap_t)()

        def call():
            error = ffi.wasmtime_func_call(context, c.byref(func._func), c.byref(arg), 1,
                                           c.byref(out), 1, c.byref(trap))
            if error:
                raise wt.WasmtimeError._from_ptr(error)
            if trap:
                raise wt.Trap._from_ptr(trap)
            return out.of.i32

        return address, call, None
    return prepare


def summarize(values):
    mid = median(values)
    return dict(median=mid, mad=median(abs(x-mid) for x in values), min=min(values), max=max(values))


def measure(runners, name, inputs, expected, repeat, samples, rotation):
    calls = {key: prepare('batch_' + name) for key, prepare in runners.items()}
    count = COUNT * repeat
    raw = []
    for i in range(-3, samples):
        start = (rotation + i) % 3
        order = ENGINES[start:] + ENGINES[:start]
        pair = dict(order=order, wall_ns={}, cpu_ns={})
        for key in order:
            address, call, _ = calls[key]
            c.memmove(address, inputs, len(inputs))
            c.memset(address + OUT, 0xa5, len(expected))
            cpu = thread_time_ns()
            wall = perf_counter_ns()
            result = call()
            wall = perf_counter_ns() - wall
            cpu = thread_time_ns() - cpu
            actual = c.string_at(address + OUT, len(expected))
            if result != count or actual != expected:
                width = len(expected) // COUNT
                bad = next((k//width for k, (x, y) in enumerate(zip(actual, expected)) if x != y), None)
                raise AssertionError(f'{key} {name}: returned {result}, first differing row {bad}')
            pair['wall_ns'][key] = wall
            pair['cpu_ns'][key] = cpu
        if i >= 0:
            raw.append(pair)
    summary = {}
    for clock in ('wall_ns', 'cpu_ns'):
        summary[clock] = {
            'per_call': {k: summarize([p[clock][k]/count for p in raw]) for k in ENGINES},
            'paired_ratios': {f'{a}_over_{b}': summarize([p[clock][a]/p[clock][b] for p in raw])
                              for a, b in [('baseline', 'current'), ('current', 'wasmtime'),
                                           ('baseline', 'wasmtime')]}}
    medians = summary['cpu_ns']['per_call']
    print(name, *(f'{k}={medians[k]["median"]:.2f}' for k in ENGINES), 'median CPU ns/call', flush=True)
    return dict(calls_per_sample=count, node_rows=COUNT, raw=raw, summary=summary,
                fiat_entry_bytes={k: entry[2] for k, entry in calls.items() if entry[2]},
                input_sha256=sha256(inputs).hexdigest(), result_sha256=sha256(expected).hexdigest())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--current', type=Path, default=ROOT/'build/libfiatwasm.so')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--cpu', type=int, default=2)
    parser.add_argument('--samples', type=int, default=15)
    args = parser.parse_args()
    if args.samples < 1 or version('wasmtime') != '36.0.0':
        parser.error('requires positive samples and wasmtime==36.0.0')
    os.sched_setaffinity(0, {args.cpu})
    paths = dict(baseline=args.baseline.resolve(), current=args.current.resolve())
    report = dict(
        platform=platform.platform(), cpu=args.cpu,
        cpuinfo=Path('/proc/cpuinfo').read_text().strip().split('\n\n')[args.cpu],
        cpu_max=Path('/sys/fs/cgroup/cpu.max').read_text().strip() if Path('/sys/fs/cgroup/cpu.max').exists() else None,
        versions={tool: subprocess.check_output([tool, '--version'], text=True).splitlines()[0]
                  for tool in ['clang', 'node']},
        libraries={k: {'path': str(p), 'sha256': sha256(p.read_bytes()).hexdigest()} for k, p in paths.items()},
        wasmtime=version('wasmtime'), compiler='Cranelift speed', flags=FLAGS,
        methodology=__doc__, seed=SEED, samples=args.samples, warmups=3, modules={}, results={})
    if report['libraries']['baseline']['sha256'] == report['libraries']['current']['sha256']:
        print('Warning: baseline and current Fiat binaries are identical', file=sys.stderr)
    config = wt.Config()
    config.strategy = 'cranelift'
    config.cranelift_opt_level = 'speed'
    libraries = {k: state_api(p) for k, p in paths.items()}
    groups = [('workloads', dict.fromkeys(wasm_workloads.EXPORTS, (32, 1)), 1),
              ('scalar', wasm_clang.EXPORTS, 16)]
    with tempfile.TemporaryDirectory() as tmp, wt.Engine(config) as engine:
        for group, exports, repeat in groups:
            original, data = fixtures(Path(tmp), group, exports, repeat)
            report['modules'][group] = dict(original_sha256=sha256(original.read_bytes()).hexdigest(),
                                             batch_sha256=sha256(data).hexdigest(), repeat=repeat)
            with ExitStack() as stack:
                runners = {k: fiat(stack, lib, data) for k, lib in libraries.items()}
                runners['wasmtime'] = wasmtime(stack, engine, data)
                for i, (name, inputs, expected) in enumerate(vectors(original, exports)):
                    report['results'][name] = measure(runners, name, inputs, expected, repeat, args.samples, i)
    args.output.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
