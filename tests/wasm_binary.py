"""Exercise the C binary reader. Only binary malformed assertions test this phase.

Run with no directory for smoke tests or pass the output of wasm_suite.py.
All other binary modules must decode, including semantically invalid ones.
"""

import argparse
from collections import Counter
import ctypes as c
import json
from pathlib import Path


def load_decoder(path):
    decode = c.CDLL(str(path.resolve())).fw_decode
    decode.argtypes = [c.c_char_p, c.c_size_t, c.POINTER(c.c_size_t)]
    decode.restype = c.c_char_p
    return decode


def check(decode, data, malformed, label):
    offset = c.c_size_t()
    reason = decode(data, len(data), c.byref(offset))
    if bool(reason) == malformed:
        return True
    why = reason.decode() if reason else 'accepted malformed input'
    print(f'{label} at byte {offset.value}: {why}')
    return False


def smoke(decode):
    header = b'\0asm\1\0\0\0'
    # A function returning i32.const -2147483648. Each enclosing length
    # excludes its own encoding. The last 0x0b closes the function.
    valid = '0105016000017f030201000a0a0108004180808080780b'
    for body in ('', valid, '00810000', '000504f48fbfbf', '0c01000a01000b0100'):
        if not check(decode, header + bytes.fromhex(body), False, body):
            raise SystemExit(1)
    for body in ('000504f4908080', '000302c080', '000403eda080', '000302e282',
                 '0000', '018080808010', '010100010100', '01020000',
                 '0a01000c0100', '03020100', valid[:-2], valid[:-2] + '01',
                 valid.replace('80780b', '80080b'), valid.replace('010800', '010700')):
        if not check(decode, header + bytes.fromhex(body), True, body):
            raise SystemExit(1)
    for n in range(len(header)):
        if not check(decode, header[:n], True, f'header[:{n}]'):
            raise SystemExit(1)


def suite(decode, directory):
    from wasm_suite import binary_fixture, inventory
    counts = Counter()
    for script in inventory(directory):
        for cmd in json.loads(script.read_text())['commands']:
            kind = cmd['type']
            filename = cmd.get('filename', '')
            if not filename.endswith('.wasm'):
                if kind.startswith('assert_'):
                    counts['pending'] += 1
                continue
            malformed = kind == 'assert_malformed'
            original, data = binary_fixture(script.parent / filename)
            if data != original:
                counts['reencoded'] += 1
                if decode(original, len(original), None) != b'data count section required':
                    print(f'{filename}: expected missing data count in original fixture')
                    counts['fail'] += 1
            ok = check(decode, data, malformed, f"{script.stem}:{cmd['line']} {filename}")
            if not ok:
                counts['fail'] += 1
            if malformed:
                counts['pass'] += ok
            else:
                counts['decoded'] += ok
                if kind.startswith('assert_'):
                    counts['pending'] += 1
    print(f"binary format: {counts['pass']} malformed assertions passed, "
          f"{counts['decoded']} other binaries decoded "
          f"({counts['reencoded']} re-encoded), {counts['fail']} failures")
    print(f"outside binary decoding: {counts['pending']} assertions pending")
    if counts['fail']:
        raise SystemExit(1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', type=Path, nargs='?')
    parser.add_argument('--library', type=Path, default=Path('build/libfiatwasm.so'))
    args = parser.parse_args()
    decoder = load_decoder(args.library)
    smoke(decoder)
    if args.suite:
        suite(decoder, args.suite)
