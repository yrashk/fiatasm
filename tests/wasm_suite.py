#!/usr/bin/env python3
"""Convert WebAssembly/spec's wg-2.0 test/core scripts, including SIMD.

Use WABT 1.0.36. Conversion checks the inputs to the runner, not conformance.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

REVISION = 'fffc6e12fa454e475455a7b58d3b5dc343980c10'
SCRIPTS = 148
# Pin the commands and all referenced .wasm and .wat bytes. WABT includes the
# checkout path in source_filename, which varies independently of the tests.
SUITE_SHA256 = '39222a0a3cf59af5db0d7eed8d5e40bce522563ce6a8db08f8f8b57313662104'


def inventory(directory):
    """Return every script in stable order or fail on a partial or changed suite."""
    directory = Path(directory)
    paths = sorted(directory.glob('*.json'))
    if len(paths) != SCRIPTS:
        raise ValueError(f'{directory}: expected {SCRIPTS} scripts, found {len(paths)}')
    digest = hashlib.sha256()
    for path in paths:
        commands = json.loads(path.read_bytes())['commands']
        digest.update(path.name.encode())
        digest.update(json.dumps(commands, sort_keys=True, separators=(',', ':')).encode())
        for command in commands:
            if 'filename' in command:
                name = command['filename']
                if Path(name).name != name:
                    raise ValueError(f'{path}: invalid fixture name {name!r}')
                digest.update(hashlib.sha256((directory / name).read_bytes()).digest())
    if digest.hexdigest() != SUITE_SHA256:
        raise ValueError(f'{directory}: suite differs from wg-2.0 with WABT 1.0.36')
    return paths


def binary_fixture(path):
    """Return the original and, if needed, a structurally valid encoding.

    WABT 1.0.36 drops the mandatory zero data count in two assert_invalid
    text modules with a data index but no segments. Its own wasm-validate
    rejects the binaries before it can check the invalid indices. Keep both
    versions so the format and static validation phases can be tested.
    """
    data = path.read_bytes()
    # WABT emits identical bytes for select and select (result). Restore
    # the explicit empty vector in the latter and update both lengths.
    if path.name == 'select.2.wasm':
        if data[18:] != bytes.fromhex('0a09010700010141011b0b'):
            raise ValueError(f'{path}: unexpected select body')
        return data, data[:18] + bytes.fromhex('0a0a010800010141011c000b')
    if path.name not in ('memory_init.4.wasm', 'memory_init.9.wasm'):
        return data, data
    # Both digest-pinned modules have type, function, export, then code.
    if data[28:29] != b'\x0a':
        raise ValueError(f'{path}: expected code section at byte 28')
    return data, data[:28] + b'\x0c\x01\x00' + data[28:]


def convert(spec, output, wast2json):
    revision = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=spec, text=True).strip()
    if revision != REVISION:
        raise ValueError(f'{spec}: expected WebAssembly/spec wg-2.0 ({REVISION}), got {revision}')
    sources = sorted((spec / 'test/core').rglob('*.wast'))
    if len(sources) != SCRIPTS or len({p.stem for p in sources}) != SCRIPTS:
        raise ValueError(f'{spec}: expected {SCRIPTS} distinct test/core scripts')
    if output.exists() and any(output.iterdir()):
        raise ValueError(f'{output}: choose an empty output directory')
    output.parent.mkdir(parents=True, exist_ok=True)
    # A failed conversion must not leave a partial suite for a later run.
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)
        for source in sources:
            subprocess.run([wast2json, source, '-o', stage / (source.stem + '.json')], check=True)
        inventory(stage)
        stage.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('spec_checkout', type=Path)
    parser.add_argument('out_dir', type=Path)
    parser.add_argument('--wast2json', default='wast2json')
    args = parser.parse_args()
    try:
        convert(args.spec_checkout, args.out_dir, args.wast2json)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(f'Converted {SCRIPTS} Core 2.0 scripts to {args.out_dir}')


if __name__ == '__main__':
    main()
