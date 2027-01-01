"""Account for every assertion after wasm-binary-check has passed.

Run via make wasm-integer-check WASM_SUITE=... to include binary validation.
The optional --strict gate fails on any remaining unsupported assertion.
"""

import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess

from wasm_integer import INTEGER, run
from wasm_state import STATE, script, state_api
from wasm_suite import inventory
from wasm_start import starts
from wasm_registered import registered
from wasm_resources import resources
from wasm_imports import imports
from wasm_linking import linking


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', type=Path)
    parser.add_argument('--strict', action='store_true')
    args = parser.parse_args()
    lib = state_api()
    counts = Counter()
    runners = dict.fromkeys(INTEGER, run)
    runners.update(dict.fromkeys(STATE, script))
    runners['start'] = starts
    runners['imports'] = imports
    runners['linking'] = linking
    runners.update(dict.fromkeys(('table_copy', 'table_init', 'ref_func'), registered))
    runners.update(dict.fromkeys(('global', 'data', 'memory_grow', 'table_grow', 'elem'), resources))
    for path in inventory(args.suite):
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
        try:
            passed = runners.pop(path.stem)(lib, path)
            if passed != pending:
                raise AssertionError(f'ran {passed} of {pending} assertions')
        except (AssertionError, ValueError, KeyError, subprocess.CalledProcessError) as error:
            print(f'{path.stem}: {error}')
            counts['failed scripts'] += 1
            counts['unverified'] += pending
        else:
            counts['passed'] += passed
    if runners:
        raise AssertionError(f'missing scripts: {sorted(runners)}')
    unsupported = counts['unsupported'] + counts['text']
    print(f"Core 2.0: {counts['binary']} binary assertions handled separately, "
          f"{counts['passed']} passed in both JIT and linked AOT, "
          f"{counts['failed scripts']} failed scripts ({counts['unverified']} unverified assertions), "
          f"{unsupported} unsupported ({counts['text']} text, {counts['unsupported']} runtime)")
    if counts['failed scripts'] or (unsupported and args.strict):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
