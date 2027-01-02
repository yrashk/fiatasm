#!/usr/bin/env python3
"""Warm guest execution of four upstream C libraries on Linux x86-64.

Requires clang with wasm-ld, Node and wasmtime==36.0.0. Example invocation
  python3 spikes/wasm_projects_bench.py --baseline /tmp/perf278/base.so \
      --cache /tmp/projects278 --output /tmp/projects278/results.json

Use --prepare-only to populate the cache and --offline to require local
sources. For profiling, grow memory by four pages and put NAME.bin at the
old end. Call batch_NAME(old_end) and compare the returned row count and
NAME.out at old_end + 160000. All inputs are synthetic and deterministic.

Each sample times one checked guest call including the guest loop, per-record
decoder/parser initialization and output writes. Source retrieval, compilation,
instantiation, input copies and checks are untimed. Node calls each kernel
individually. Every warmup and sample checks the entire output against Node.
Three warmups precede rotated trials. Ratios above one mean the numerator
engine took longer. Use a baseline and a current library built separately.
"""
import argparse
from contextlib import ExitStack
from hashlib import sha256
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
import random
import struct
import subprocess
import tempfile
from urllib.request import urlopen

import wasm_clang_bench as bench

FIXTURES = Path(__file__).with_name('wasm_projects')
ROWS, STRIDE, WIDTH = 512, 304, 192
FLAGS = [*bench.FLAGS, '-mbulk-memory']
# Raw upstream releases or immutable revisions. The source bytes are checked
# on every build, including offline cache hits. No upstream files are patched.
SOURCES = {
    'jsmn': ('zserge/jsmn/v1.1.0', {
        'jsmn.h': '1ed6154dedf009212a08a397e9c4ed50a0ce31d5a8301bb294e137ae3188c13b'}),
    'lz4': ('lz4/lz4/v1.10.0/lib', {
        'lz4.c': '9396f7de527bc8435de9c7569fb7998e56545a84b4f3c2d808c0235c01774539',
        'lz4.h': '26b82efc53d1570f3b54eef02e9c4764c1ad374ff03cac04e2ced5ea4d4c552f'}),
    'qoi': ('phoboslab/qoi/ffb2d2cb74a1de60819b21b939f7209aa53e91c1', {
        'qoi.h': '7de6fca1a285b1c20d38f2723dec8b774eb9f144edb9710800a95feeea09375a'}),
    'heatshrink': ('atomicobject/heatshrink/v0.4.1', {
        'heatshrink_common.h': 'bedf2a51b6e0d7febd537b96dbb3ef372c3d911440d2740397e9fdf8b796181f',
        'heatshrink_config.h': '7e91307108451351dfe5631410c7344466ff153f3d2a2454dcf8d003325512ff',
        'heatshrink_decoder.c': '5ced6bb057741a5772edaf46f7c8466b5da1751d7e704ffdb79eedd5aadf7821',
        'heatshrink_decoder.h': '2678f67add847b08b5debd234e2435135f3b83c8e5cee565789cf9f8c4887096'}),
}


def jsmn(rng):
    doc = dict(id=rng.getrandbits(32), name=rng.choice(['A "quote"', 'line\nbreak', 'café']),
               tags=[rng.randrange(-500, 500) for _ in range(3)], ok=bool(rng.getrandbits(1)))
    return json.dumps(doc).encode()


def lz4(rng):
    # One literal prefix, a repeated match and eight trailing literals.
    prefix = rng.randint(8, 160)
    length = WIDTH - prefix - 8
    token = (min(prefix, 15) << 4) | 15
    extra = bytes([prefix - 15]) if prefix >= 15 else b''
    return (bytes([token]) + extra + rng.randbytes(prefix) +
            struct.pack('<HB', rng.randint(1, prefix), length - 19) +
            bytes([8 << 4]) + rng.randbytes(8))


def qoi(rng):
    # 8 x 6 RGBA. Vary the mix of absolute pixels, deltas and short runs.
    data = bytearray(struct.pack('>4sIIBB', b'qoif', 8, 6, 4, 0))
    left = 48
    while left:
        op = rng.randrange(5)
        if op == 0:
            run = rng.randint(1, min(6, left))
            data.append(0xc0 | (run - 1))
            left -= run
            continue
        if op == 1:
            data.append(0x40 | rng.randrange(64))
        elif op == 2:
            data.extend([0x80 | rng.randrange(64), rng.randrange(256)])
        else:
            data.append(0xfe + (op - 3))
            data.extend(rng.randbytes(op))
        left -= 1
    return bytes(data) + bytes(7) + b'\x01'


def heatshrink(rng):
    # The static upstream configuration uses an 8-bit window index and
    # a 4-bit match length. Literal and match records are MSB-first.
    bits = ''
    written = 0
    while written < WIDTH:
        if written < 8 or WIDTH - written < 4 or rng.randrange(4):
            bits += f'1{rng.randrange(256):08b}'
            written += 1
        else:
            size = rng.randint(4, min(16, WIDTH - written))
            bits += f'0{rng.randrange(written):08b}{size - 1:04b}'
            written += size
    bits += '0' * (-len(bits) % 8)
    return int(bits, 2).to_bytes(len(bits) // 8, 'big')


GENERATORS = dict(jsmn=jsmn, lz4=lz4, qoi=qoi, heatshrink=heatshrink)


def inputs(name):
    rng = random.Random(bench.SEED)
    records = bytearray()
    for _ in range(ROWS):
        data = GENERATORS[name](rng)
        records.extend(struct.pack('<I', len(data)) + data + bytes(STRIDE - 4 - len(data)))
    return bytes(records)


def prepare(name, cache, offline):
    upstream, hashes = SOURCES[name]
    src = cache / 'src'
    src.mkdir(parents=True, exist_ok=True)
    wasm = cache / f'{name}.wasm'
    records = cache / f'{name}.bin'
    urls = {}
    # Copy only verified upstream files into an isolated include directory.
    with tempfile.TemporaryDirectory() as tmp:
        for filename, expected in hashes.items():
            path = src / filename
            urls[filename] = f'https://raw.githubusercontent.com/{upstream}/{filename}'
            if path.exists() or offline:
                data = path.read_bytes()
            else:
                with urlopen(urls[filename], timeout=60) as response:
                    data = response.read()
            if sha256(data).hexdigest() != expected:
                raise ValueError(f'{path}: source SHA256 mismatch')
            if not path.exists():
                path.write_bytes(data)
            (Path(tmp) / filename).write_bytes(data)
        flags = [*FLAGS, f'-DPROJECT_{name}', f'-DKERNEL=kernel_{name}', f'-DBATCH=batch_{name}',
                 f'-DROWS={ROWS}', f'-DSTRIDE={STRIDE}', f'-DOUT={bench.OUT}', f'-DWIDTH={WIDTH}',
                 f'-Wl,--export=kernel_{name}', f'-Wl,--export=batch_{name}']
        subprocess.run([*flags, '-I', FIXTURES, '-I', tmp, FIXTURES/'kernel.c',
                        FIXTURES/'batch.c', '-o', wasm], check=True)
    raw = wasm.read_bytes()
    packed = inputs(name)
    records.write_bytes(packed)
    expected = subprocess.check_output(['node', FIXTURES/'oracle.js', wasm, records,
                                        f'kernel_{name}', str(ROWS), str(STRIDE),
                                        str(WIDTH), str(bench.OUT)])
    if len(expected) != WIDTH * ROWS:
        raise ValueError(f'{name}: truncated Node result')
    (cache / f'{name}.out').write_bytes(expected)
    manifest = dict(urls=urls, source_sha256=hashes, flags=flags,
                    wasm_sha256=sha256(raw).hexdigest(), wasm_bytes=len(raw),
                    input_sha256=sha256(packed).hexdigest(), result_sha256=sha256(expected).hexdigest())
    return raw, packed, expected, manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path)
    parser.add_argument('--current', type=Path, default=bench.ROOT/'build/libfiatwasm.so')
    parser.add_argument('--cache', type=Path, default=bench.ROOT/'build/wasm-projects')
    parser.add_argument('--offline', action='store_true')
    parser.add_argument('--prepare-only', action='store_true')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--cpu', type=int, default=1)
    parser.add_argument('--samples', type=int, default=15)
    parser.add_argument('--projects', choices=SOURCES, nargs='+', default=list(SOURCES))
    args = parser.parse_args()
    if not args.prepare_only and (not args.baseline or not args.output):
        parser.error('--baseline and --output are required for measurement')
    if args.samples < 1 or version('wasmtime') != '36.0.0':
        parser.error('requires positive samples and wasmtime==36.0.0')
    os.sched_setaffinity(0, {args.cpu})
    # The shared runner reserves four pages. Use fewer, larger records
    # than the scalar benchmark, retaining its output base and clock code.
    if ROWS * STRIDE > bench.OUT or bench.OUT + ROWS * WIDTH > 4 * 65536:
        raise ValueError('batch exceeds guest buffers')
    bench.COUNT = ROWS
    fixtures = {name: prepare(name, args.cache, args.offline) for name in args.projects}
    report = dict(methodology=__doc__, platform=platform.platform(), cpu=args.cpu,
                  cpuinfo=Path('/proc/cpuinfo').read_text().strip().split('\n\n')[args.cpu],
                  versions={tool: subprocess.check_output([tool, '--version'], text=True).splitlines()[0]
                            for tool in ['clang', 'node']},
                  python=platform.python_version(), wasmtime=version('wasmtime'), compiler='Cranelift speed',
                  seed=bench.SEED, rows=ROWS, input_stride=STRIDE, output_width=WIDTH, output_offset=bench.OUT,
                  fixture_sha256={p.name: sha256(p.read_bytes()).hexdigest()
                                  for p in sorted(FIXTURES.iterdir()) if p.is_file()},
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
                    runners = {k: bench.fiat(stack, lib, raw) for k, lib in libraries.items()}
                    runners['wasmtime'] = bench.wasmtime(stack, engine, raw)
                    report['results'][name] = bench.measure(runners, name, packed, expected,
                                                            1, args.samples, i)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
