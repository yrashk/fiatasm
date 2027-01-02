"""Account for every assertion after wasm-binary-check has passed.

Run via make wasm-integer-check WASM_SUITE=... to include binary validation.
The --strict gate runs binary validation and the external WABT text parser
itself, then fails on any remaining unsupported assertion.
"""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import json
from pathlib import Path
import subprocess

from wasm_binary import load_decoder, suite as binary_suite
from wasm_text import suite as text_suite
from wasm_integer import INTEGER, run
from wasm_state import STATE, script, state_api
from wasm_suite import inventory
from wasm_start import starts
from wasm_registered import registered
from wasm_resources import resources
from wasm_imports import imports
from wasm_linking import linking


def execute(task):
    path, runner, pending = task
    try:
        passed = runner(state_api(), path)
        if passed != pending:
            raise AssertionError(f'ran {passed} of {pending} assertions')
    except (AssertionError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        return path.stem, pending, str(error)
    return path.stem, pending, None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', type=Path)
    parser.add_argument('--strict', action='store_true')
    parser.add_argument('--jobs', type=int, default=1)
    parser.add_argument('--wat2wasm', default='wat2wasm')
    args = parser.parse_args()
    if args.jobs < 1:
        parser.error('jobs must be positive')
    tasks = []
    parsed = 0
    if args.strict:
        library = Path('build/libfiatwasm.so')
        binary_suite(load_decoder(library), load_decoder(library, 'fw_validate'), args.suite)
        parsed = text_suite(args.suite, args.wat2wasm)
    counts = Counter()
    runners = dict.fromkeys(INTEGER, run)
    runners.update(dict.fromkeys(STATE, script))
    runners['start'] = starts
    runners['imports'] = imports
    runners['linking'] = linking
    runners.update(dict.fromkeys(('table_copy', 'table_init', 'ref_func'), registered))
    runners.update(dict.fromkeys(('global', 'data', 'memory_grow', 'table_grow', 'elem'), resources))
    for path in inventory(args.suite):
        if path.stem.startswith('simd_'):
            runners[path.stem] = resources if path.stem == 'simd_linking' else script
        pending = 0
        for cmd in json.loads(path.read_bytes())['commands']:
            kind = cmd['type']
            if not kind.startswith('assert_'):
                continue
            if kind in ('assert_invalid', 'assert_malformed'):
                if cmd['filename'].endswith('.wasm'):
                    counts['binary'] += 1
                else:
                    counts['text'] += 1
            else:
                pending += 1
        if path.stem not in runners:
            counts['unsupported'] += pending
            continue
        tasks.append((path, runners.pop(path.stem), pending))
    # Each worker owns the full script, including all registered instances.
    with ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for name, pending, error in pool.map(execute, tasks):
            if error is not None:
                print(f'{name}: {error}')
                counts['failed scripts'] += 1
                counts['unverified'] += pending
            else:
                counts['passed'] += pending
    if runners:
        raise AssertionError(f'missing scripts: {sorted(runners)}')
    if args.strict and parsed != counts['text']:
        raise AssertionError('inconsistent text accounting')
    unsupported = counts['unsupported'] + counts['text'] - parsed
    total = counts['binary'] + counts['text'] + counts['unsupported'] + counts['passed'] + counts['unverified']
    print(f"Core 2.0: {total} assertions, {counts['binary']} binary assertions "
          f"{'checked' if args.strict else 'handled separately'}, {parsed} external text checks, "
          f"{counts['passed']} passed in both JIT and linked AOT, "
          f"{counts['failed scripts']} failed scripts ({counts['unverified']} unverified assertions), "
          f"{unsupported} unsupported")
    if counts['failed scripts'] or (unsupported and args.strict):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
