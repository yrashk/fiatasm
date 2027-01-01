#!/usr/bin/env python3
"""External WABT parser gate for Core 2.0's quoted malformed WAT.

Run after wasm_suite.py. The pinned fixtures contain the bytes inside
each quote. Feed only those bytes to wat2wasm, with validation disabled.
This tests the external text frontend. Fiat accepts binary input.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess

from wasm_suite import inventory


VERSION = '1.0.36'
CASES = 1091
HEADER = b'\0asm\1\0\0\0'


def parse(tool, text, validate=False):
    options = [] if validate else ['--no-check']
    proc = subprocess.run([tool, *options, '--output=-', '-'], input=text,
                          capture_output=True, timeout=10)
    if proc.returncode == 0 and proc.stdout.startswith(HEADER) and not proc.stderr:
        return 'parsed'
    # An option error, signal or failure writing the binary cannot pass a case.
    if (proc.returncode == 1 and not proc.stdout and
            re.match(rb'^-:\d+:\d+: error: ', proc.stderr)):
        return 'rejected'
    # WABT 1.0.36 ParseWatModule returns Error with an empty diagnostic
    # list for these four integer literals. Require the same input with
    # just the NaN token replaced by zero to compile successfully.
    if proc.returncode == 1 and not proc.stderr and not proc.stdout:
        match = re.fullmatch(rb'\(func \(result (i32|i64)\) \(\1\.const (nan:arithmetic|nan:canonical)\)\)', text)
        if match and parse(tool, text.replace(match[2], b'0')) == 'parsed':
            return 'silent'
    raise ValueError(f'unexpected wat2wasm exit {proc.returncode}: {proc.stderr[:200]!r}')


def controls(tool):
    version = subprocess.check_output([tool, '--version'], text=True, timeout=10).strip()
    if version != VERSION:
        raise ValueError(f'expected WABT {VERSION}, found {version}')
    if parse(tool, b'(module (func (result i32) i32.const 1))') != 'parsed':
        raise ValueError('rejected the valid control')
    invalid = b'(module (func (result i32) f32.const 1))'
    if parse(tool, invalid) != 'parsed' or parse(tool, invalid, validate=True) != 'rejected':
        raise ValueError('static validation control failed')
    if parse(tool, b'(module (func') != 'rejected':
        raise ValueError('accepted the malformed control')


def suite(directory, tool):
    controls(tool)
    counts = Counter()
    for path in inventory(directory):
        for cmd in json.loads(path.read_bytes())['commands']:
            if cmd.get('module_type') != 'text':
                continue
            if cmd['type'] != 'assert_malformed':
                raise ValueError(f"unexpected text command {cmd['type']}")
            name = cmd['filename']
            text = (directory / name).read_bytes()
            try:
                outcome = parse(tool, text)
                if outcome != 'parsed':
                    counts[outcome] += 1
                    continue
                reason = 'accepted' if parse(tool, text, validate=True) == 'parsed' else 'validation only'
            except (ValueError, subprocess.TimeoutExpired) as error:
                print(f'{name}: {error}')
                reason = 'tool failure'
            counts[reason] += 1
            print(f"{path.stem}:{cmd['line']} {name}: {reason}, expected malformed ({cmd['text']})")
    total = sum(counts.values())
    passed = counts['rejected'] + counts['silent']
    print(f"WABT {VERSION} external text parser: {passed}/{total} malformed inputs "
          f"rejected ({counts['silent']} without a diagnostic), "
          f"{counts['validation only']} rejected only by validation, "
          f"{counts['accepted']} accepted, {counts['tool failure']} tool failures")
    if total != CASES or passed != total:
        raise SystemExit(1)
    return total


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', type=Path)
    parser.add_argument('--wat2wasm', default='wat2wasm')
    args = parser.parse_args()
    try:
        suite(args.suite, args.wat2wasm)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.error(str(error))
