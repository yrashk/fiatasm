#!/usr/bin/env python3
"""Sample JIT PCs on Linux x86-64, outside the timing benchmark.

Run from repo root with the dependencies of wasm_clang_bench.py, plus GNU
objdump and cc. The timer and signal handler live only in a disposable child.

python3 spikes/wasm_profile.py clang --library build/libfiatwasm.so --cpu 3 --output /tmp/clang.json
python3 spikes/wasm_profile.py projects --cache build/wasm-projects --cpu 1 --output /tmp/projects.json
python3 spikes/wasm_profile.py assembler --library build/libfiatwasm.so --cpu 3 --output /tmp/assembler.json
"""

import argparse
from collections import Counter
from contextlib import ExitStack
import ctypes as c
from hashlib import sha256
import json
from multiprocessing import get_context
import os
from pathlib import Path
import platform
import re
import subprocess
import tempfile
from time import thread_time_ns

import wasm_selfhost_bench as host
from wasm_state import Module, own


def checked(result):
    if result:
        raise OSError(result, os.strerror(result))


def profiler(tmp):
    path = tmp / 'profile.so'
    subprocess.run(['cc', '-std=c11', '-O2', '-shared', '-fPIC', '-Wall', '-Wextra',
                    Path(__file__).with_suffix('.c'), '-o', path, '-lrt'], check=True)
    api = c.CDLL(str(path))
    api.profile_image.argtypes = [c.c_void_p, c.c_size_t]
    api.profile_period.argtypes = [c.c_uint]
    api.profile_counts.argtypes = [c.POINTER(c.c_uint)]
    api.profile_counts.restype = None
    checked(api.profiler_init())
    return api


def disassemble(path, pc):
    # Decode from an observed instruction boundary. Linear sweeps can drift
    # across inline data. Never infer the function or source operation here.
    text = subprocess.check_output(['objdump', '-D', '-b', 'binary', '-m', 'i386:x86-64',
                                    '-Mintel', '--no-show-raw-insn', f'--start-address={pc}',
                                    f'--stop-address={pc+15}', path], text=True)
    match = re.search(rf'^\s*{pc:x}:\s+(.+)$', text, flags=re.MULTILINE)
    return ' '.join(match[1].split()) if match else 'unknown'


def record(tmp, api, lib, program, invoke, verify, args):
    size, slots = c.c_size_t(), c.c_size_t()
    address = lib.fw_image(program, c.byref(size), c.byref(slots))
    checked(api.profile_image(address, size.value))
    code = c.string_at(address, size.value)
    path = tmp / 'code.bin'
    path.write_bytes(code)
    if args.dump_dir:
        args.dump_dir.mkdir(parents=True, exist_ok=True)
        (args.dump_dir / (sha256(code).hexdigest() + '.bin')).write_bytes(code)
    # Keep a continuous timer across Clang batches. Restarting it for
    # each short call would undersample the tail of every batch.
    calls = 0
    start = thread_time_ns()
    checked(api.profile_period(args.period_ns))
    try:
        while True:
            result = invoke()
            calls += 1
            elapsed = thread_time_ns() - start
            if args.kind == 'assembler' or elapsed >= args.seconds * 1e9:
                break
            verify(result)
    finally:
        checked(api.profile_period(0))
    verify(result)
    counts = (c.c_uint * (size.value + 2))()
    api.profile_counts(counts)
    hist = Counter({i: n for i, n in enumerate(counts[:-2]) if n})
    if not hist:
        raise RuntimeError('no samples in the selected JIT mapping')
    regions = Counter()
    for pc, n in hist.items():
        regions[pc & ~127] += n
    hot = [{'offset': pc, 'count': n, 'instruction': disassemble(path, pc)}
           for pc, n in hist.most_common(16)]
    print(f'{sum(hist.values())} in image, {counts[-2]} outside, {counts[-1]} overruns',
          regions.most_common(4), hot[:3], flush=True)
    return dict(image_sha256=sha256(code).hexdigest(), image_bytes=len(code),
                invocations=calls, profiled_thread_ns=elapsed, in_image=sum(hist.values()),
                outside_image=counts[-2], timer_overruns=counts[-1], offset_counts=dict(hist),
                regions_128_bytes=dict(sorted(regions.items())), hot=hot)


def batch(tmp, api, lib, args, wasm, name, inputs, expected, rows, output, pages=4, repeat=1):
    lib.fw_instance_memory.argtypes = [c.c_void_p, c.POINTER(c.c_size_t)]
    lib.fw_instance_memory.restype = c.c_void_p
    with ExitStack() as stack:
        module = Module(lib, stack, wasm)
        field = ('batch_' + name).encode()
        program = own(stack, lib.fw_free, lib.fw_export, module.handle, field, len(field))
        instance = module.instance()
        offset = lib.fw_instance_grow(instance, pages) * 65536
        size = c.c_size_t()
        base = lib.fw_instance_memory(instance, c.byref(size))
        if len(inputs) > output or not base or offset < 0 or offset + output + len(expected) > size.value:
            raise RuntimeError('invalid guest memory range')
        data = base + offset
        arg, out = c.c_uint64(offset), c.c_uint64()

        def invoke():
            return lib.fw_invoke(instance, program, c.byref(arg), 1, c.byref(out))

        def reset():
            c.memmove(data, inputs, len(inputs))
            c.memset(data + output, 0xa5, len(expected))

        def verify(status):
            if (status or out.value != rows * repeat or
                    c.string_at(data + output, len(expected)) != expected):
                raise AssertionError(f'{name} failed Node comparison, status {status}')
            reset()

        reset()
        verify(invoke())
        print(name, flush=True)
        row = record(tmp, api, lib, program, invoke, verify, args)
        row.update(node_rows=rows, repeat=repeat, expected_sha256=sha256(expected).hexdigest())
        row['input_sha256'] = sha256(inputs).hexdigest()
        return row


def clang(tmp, api, lib, args):
    import wasm_clang_bench as bench
    if args.kind == 'scalar':
        exports, group, repeat = bench.wasm_clang.EXPORTS, 'scalar', 16
    else:
        exports = dict.fromkeys(bench.wasm_workloads.EXPORTS, (32, 1))
        group, repeat = 'workloads', 1
    source, wasm = bench.fixtures(tmp, group, exports, repeat)
    results = {}
    for name, inputs, expected in bench.vectors(source, exports):
        results[name] = batch(tmp, api, lib, args, wasm, name, inputs, expected, bench.COUNT, bench.OUT,
                              repeat=repeat)
    return wasm, results


def projects(tmp, api, lib, args):
    if args.kind == 'real':
        import wasm_real_bench as suite
        choices, rows, output, pages = suite.INPUTS, 1, suite.OUTPUT, suite.PAGES
    else:
        import wasm_projects_bench as suite
        choices, rows, output, pages = suite.SOURCES, suite.ROWS, suite.bench.OUT, 4
    names = args.projects or list(choices)
    if len(set(names)) != len(names) or not set(names).issubset(choices):
        raise ValueError(f'choose distinct projects from {list(choices)}')
    modules, results = {}, {}
    for name in names:
        wasm, inputs, expected, modules[name] = suite.prepare(name, args.cache, args.offline)
        results[name] = batch(tmp, api, lib, args, wasm, name, inputs, expected,
                              rows, output, pages=pages)
    return modules, results


def assembler(tmp, api, lib, args):
    wasm = args.wasm.read_bytes()
    expected = (host.ROOT / 'build/fiat-x64').read_bytes()
    with ExitStack() as stack:
        module = host.Fiat(lib, stack, wasm)
        program = own(stack, lib.fw_free, lib.fw_export, module.handle, b'_start', 6)
        instance = module.instance()
        row = record(tmp, api, lib, program,
                     lambda: lib.fw_invoke(instance, program, None, 0, None),
                     lambda status: host.verify('profile', instance, status, expected), args)
        row.update(source=host.SOURCE, expected_sha256=sha256(expected).hexdigest())
    return wasm, {'_start': row}


def child(args):
    os.sched_setaffinity(0, {args.cpu})
    lib = host.fiat_api(args.library)
    report = dict(kind=args.kind, library_sha256=sha256(args.library.read_bytes()).hexdigest(),
                  cpu=args.cpu, platform=platform.platform(), period_ns=args.period_ns,
                  timer='CLOCK_THREAD_CPUTIME_ID, SIGEV_THREAD_ID, ucontext REG_RIP',
                  offsets='decimal byte offsets relative to fw_image, regions aligned to 128 bytes',
                  limitations='Statistical samples, subject to timer resolution, instruction skid, '
                              'aliasing and preemption. Outside counts include callbacks and runtime. '
                              'Profiled CPU time includes timer overhead and is not a benchmark.')
    if args.kind in ('clang', 'scalar', 'projects', 'real'):
        report['seconds_per_export'] = args.seconds
        report['limitations'] += ' Timer continues during result checks and buffer resets.'
    with tempfile.TemporaryDirectory() as directory:
        tmp = Path(directory)
        api = profiler(tmp)
        if args.kind in ('projects', 'real'):
            report['modules'], report['results'] = projects(tmp, api, lib, args)
        else:
            run = clang if args.kind in ('clang', 'scalar') else assembler
            wasm, report['results'] = run(tmp, api, lib, args)
            report['wasm_sha256'] = sha256(wasm).hexdigest()
    args.output.write_text(json.dumps(report, indent=2) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('kind', choices=('clang', 'scalar', 'projects', 'real', 'assembler'))
    parser.add_argument('--cache', type=Path, default=host.ROOT / 'build/wasm-projects')
    parser.add_argument('--projects', nargs='+', help='subset of the upstream C libraries')
    parser.add_argument('--offline', action='store_true', help='use cached upstream sources')
    parser.add_argument('--library', type=Path, default=host.ROOT / 'build/libfiatwasm.so')
    parser.add_argument('--wasm', type=Path, default=host.ROOT / 'build/fiat.wasm')
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--dump-dir', type=Path, help='save JIT images by SHA-256 for offline inspection')
    parser.add_argument('--cpu', type=int, default=3)
    parser.add_argument('--period-ns', type=int, default=4500000)
    parser.add_argument('--seconds', type=float, default=6., help='minimum CPU seconds per batch export')
    args = parser.parse_args()
    if not (0 < args.seconds <= 3600 and 100000 <= args.period_ns < 1000000000):
        parser.error('invalid duration or period')
    process = get_context('spawn').Process(target=child, args=(args,))
    process.start()
    process.join()
    if process.exitcode:
        raise SystemExit(f'profiling child exited with status {process.exitcode}')


if __name__ == '__main__':
    main()
