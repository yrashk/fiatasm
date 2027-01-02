#!/usr/bin/env python3
"""Warm execution of complete public inputs on x86-64 Linux.

  python3 spikes/wasm_real_bench.py --baseline /tmp/base.so --cpu 1 \
      --samples 15 --cache /tmp/real-inputs --output /tmp/real.json

Requires Clang with wasm-ld, Node and wasmtime==36.0.0. Preparing QOI also
uses a native C compiler and ImageMagick convert. Use --prepare-only to
populate the cache, then --offline to reuse the hash-checked sources.
Profiling ABI for either NAME is to grow memory by 32 pages, copy NAME.bin
to the old end, then call batch_NAME(old_end). Expect 1 and compare NAME.out
in full at old_end + 1048576.

Each warmup and sample calls a checked host entry once, parsing one entire
JSON document into tokens or decoding one complete photo into RGBA. Guest
setup and all output writes are timed. Input and source retrieval, image
encoding, compilation, instantiation, buffer preparation and verification
are untimed. The three engines rotate order after each trial. Each output
must match Node's separate kernel entry byte-for-byte. Each paired ratio
divides times within the same trial, with smaller values favoring the numerator.
"""
import argparse
from contextlib import ExitStack
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import struct
import subprocess
import tempfile
from urllib.request import urlopen

import wasm_projects_bench as projects
import wasm_clang_bench as bench

HERE = Path(__file__).with_name('wasm_real')
OUTPUT = 1 << 20
PAGES = 32
TOKENS = 27259
WIDTHS = {'jsmn': TOKENS * 16, 'qoi': 512 * 512 * 4}

# simdjson's Twitter sample and scikit-image's public-domain NASA portrait
# of Eileen Collins. Cache the upstream inputs locally, outside the source tree.
INPUTS = {
    'jsmn': ('simdjson/simdjson/v3.9.4/jsonexamples/twitter.json',
             '30721e496a8d73cfc50658923c34eb2c0fbe15ee6835005e43ee624d8dedf200'),
    'qoi': ('scikit-image/scikit-image/v0.22.0/skimage/data/astronaut.png',
            '88431cd9653ccd539741b555fb0a46b61558b301d4110412b5bc28b5e3ea6cb5'),
}


def prepare(name, cache, offline):
    upstream, headers = projects.SOURCES[name]
    path, digest = INPUTS[name]
    sources = {f'{upstream}/{filename}': value for filename, value in headers.items()}
    sources[path] = digest
    src = cache / 'src'
    src.mkdir(parents=True, exist_ok=True)
    urls = {}
    hashes = {}
    with tempfile.TemporaryDirectory() as tmp:
        include = Path(tmp)
        for location, expected in sources.items():
            filename = Path(location).name
            local = src / filename
            urls[filename] = f'https://raw.githubusercontent.com/{location}'
            if offline or local.exists():
                blob = local.read_bytes()
            else:
                with urlopen(urls[filename], timeout=60) as response:
                    blob = response.read()
            hashes[filename] = sha256(blob).hexdigest()
            if hashes[filename] != expected:
                raise ValueError(f'{local}: SHA256 mismatch')
            if not local.exists():
                local.write_bytes(blob)
            (include / filename).write_bytes(blob)
        source = include / Path(path).name
        if name == 'qoi':
            rgb = subprocess.check_output(['convert', source, '-depth', '8', 'rgb:-'])
            if sha256(rgb).hexdigest() != 'a8c429c18afa7b0fd5673e598d73a21225d94c864a71bbb3885126fdecb41071':
                raise ValueError('unexpected RGB data from ImageMagick')
            encoder = include / 'encode'
            subprocess.run(['cc', '-O2', '-I', include, HERE/'encode.c', '-o', encoder], check=True)
            data = subprocess.check_output([encoder], input=rgb)
        else:
            data = source.read_bytes()
        raw, packed, output, flags = compile_workload(name, cache, include, data)
    if name == 'qoi':
        for channel in range(3):
            if output[channel::4] != rgb[channel::3]:
                raise ValueError('Node QOI output differs from the original photo')
        if output[3::4] != bytes([255]) * (512 * 512):
            raise ValueError('unexpected alpha in decoded RGB image')
    meta = dict(urls=urls, source_sha256=hashes, flags=flags, wasm_bytes=len(raw),
                wasm_sha256=sha256(raw).hexdigest(), input_bytes=len(data),
                input_sha256=sha256(packed).hexdigest(), result_bytes=len(output),
                result_sha256=sha256(output).hexdigest())
    return raw, packed, output, meta


def compile_workload(name, cache, include, data):
    records, wasm = cache / f'{name}.bin', cache / f'{name}.wasm'
    payload = struct.pack('<I', len(data)) + data
    width = WIDTHS[name]
    if len(payload) > OUTPUT or OUTPUT + width > PAGES * 65536:
        raise ValueError(f'{name}: guest memory layout too small')
    records.write_bytes(payload)
    kernel = HERE / 'tokens.c' if name == 'jsmn' else projects.FIXTURES / 'kernel.c'
    flags = [*projects.FLAGS, f'-DPROJECT_{name}', f'-DKERNEL=kernel_{name}',
             f'-DBATCH=batch_{name}', '-DROWS=1', f'-DSTRIDE={len(payload)}',
             f'-DOUT={OUTPUT}', f'-DWIDTH={width}', f'-DTOKENS={TOKENS}',
             f'-Wl,--export=kernel_{name}', f'-Wl,--export=batch_{name}']
    subprocess.run([*flags, '-I', projects.FIXTURES, '-I', include, kernel,
                    projects.FIXTURES / 'batch.c', '-o', wasm], check=True)
    result = subprocess.check_output(['node', HERE/'check.js', wasm, records,
                                      f'kernel_{name}', str(PAGES), str(OUTPUT), str(width)])
    if len(result) != width:
        raise ValueError(f'{name}: truncated Node output')
    (cache / f'{name}.out').write_bytes(result)
    return wasm.read_bytes(), payload, result, flags


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--current', type=Path, default=bench.ROOT/'build/libfiatwasm.so')
    parser.add_argument('--cache', type=Path, default=bench.ROOT/'build/wasm-real')
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--cpu', type=int, default=1)
    parser.add_argument('--samples', type=int, default=15)
    parser.add_argument('--projects', choices=INPUTS, nargs='+', default=list(INPUTS))
    args = parser.parse_args()
    if not args.prepare_only and (not args.baseline or not args.output):
        parser.error('--baseline and --output are required for measurement')
    if args.samples < 1 or version('wasmtime') != '36.0.0':
        parser.error('requires positive samples and wasmtime==36.0.0')
    os.sched_setaffinity(0, {args.cpu})
    bench.COUNT, bench.OUT = 1, OUTPUT
    fixtures = {name: prepare(name, args.cache, args.offline) for name in args.projects}
    tools = ['clang', 'node']
    if 'qoi' in fixtures:
        tools.extend(['cc', 'convert'])
    files = [*HERE.iterdir(), projects.FIXTURES/'kernel.c', projects.FIXTURES/'batch.c',
             projects.FIXTURES/'stdlib.h', projects.FIXTURES/'string.h']
    report = dict(methodology=__doc__, platform=platform.platform(), cpu=args.cpu,
                  cpuinfo=Path('/proc/cpuinfo').read_text().strip().split('\n\n')[args.cpu],
                  versions={tool: subprocess.check_output([tool, '--version'], text=True).splitlines()[0]
                            for tool in tools},
                  python=platform.python_version(), wasmtime=version('wasmtime'), compiler='Cranelift speed',
                  rows=1, memory_growth_pages=PAGES, output_offset=OUTPUT,
                  fixture_sha256={p.name: sha256(p.read_bytes()).hexdigest()
                                  for p in sorted(files) if p.is_file()},
                  modules={name: fixture[3] for name, fixture in fixtures.items()})
    if not args.prepare_only:
        paths = dict(baseline=args.baseline.resolve(), current=args.current.resolve())
        libraries = {k: bench.state_api(path) for k, path in paths.items()}
        report.update(samples=args.samples, warmups=3, results={},
                      libraries={k: dict(path=str(p), sha256=sha256(p.read_bytes()).hexdigest())
                                 for k, p in paths.items()})
        config = bench.wt.Config()
        config.strategy = 'cranelift'
        config.cranelift_opt_level = 'speed'
        with bench.wt.Engine(config) as engine:
            for i, (name, (raw, packed, expected, _)) in enumerate(fixtures.items()):
                with ExitStack() as stack:
                    runners = {k: bench.fiat(stack, lib, raw, pages=PAGES) for k, lib in libraries.items()}
                    runners['wasmtime'] = bench.wasmtime(stack, engine, raw, pages=PAGES)
                    report['results'][name] = bench.measure(runners, name, packed, expected,
                                                            1, args.samples, i)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
