"""Exercise Core 2.0 binary decoding and static validation through the C API.

Run with no directory for smoke tests or pass the output of wasm_suite.py.
All other binary modules must decode, including semantically invalid ones.
"""

import argparse
from collections import Counter
import ctypes as c
import json
from pathlib import Path


def load_decoder(path, symbol='fw_decode'):
    decode = getattr(c.CDLL(str(path.resolve())), symbol)
    decode.argtypes = [c.c_char_p, c.c_size_t, c.POINTER(c.c_size_t)]
    decode.restype = c.c_char_p
    return decode


def check(decode, data, reject, label, expected=None):
    offset = c.c_size_t()
    reason = decode(data, len(data), c.byref(offset))
    if offset.value > len(data):
        raise AssertionError(f'{label}: error offset past input')
    why = reason.decode() if reason else 'unexpected acceptance'
    if bool(reason) == reject:
        if not expected or expected == why:
            return True
        if why.startswith('unknown ') and expected.removeprefix(why + ' ').isdigit():
            return True
        # The reader checks the enclosing byte limit before a nested field.
        # The spec interpreter sometimes reads into the following section.
        if why == 'unexpected end of section or function' and expected in {
            'unexpected end', 'END opcode expected', 'illegal opcode',
            'section size mismatch', 'integer representation too long',
            'length out of bounds',
        }:
            return True
        why += f' (expected {expected})'
    print(f'{label} at byte {offset.value}: {why}')
    return False


def smoke(decode, validate):
    header = b'\0asm\1\0\0\0'
    # A function returning i32.const -2147483648. Each enclosing length
    # excludes its own encoding. The last 0x0b closes the function.
    valid = '0105016000017f030201000a0a0108004180808080780b'
    for body in ('', valid, '00810000', '000504f48fbfbf', '0c01000a01000b0100'):
        if not check(decode, header + bytes.fromhex(body), False, body):
            raise SystemExit(1)
    for body, error in [
        (valid, None),
        (valid.replace('017f03', '017e03'), 'type mismatch'),
        ('0105016000017f030201000a0601040020000b', 'unknown local'),
        ('0105016000017f030201000a05010300000b', None),
        ('050401010201', 'size minimum must not be greater than maximum'),
        ('05050100818004', 'memory size must be at most 65536 pages (4GiB)'),
        ('05050200000000', 'multiple memories'),
    ]:
        data = header + bytes.fromhex(body)
        if not check(decode, data, False, body) or not check(validate, data, bool(error), body, error):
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


def suite(decode, validate, directory):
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
                if filename == 'select.2.wasm':
                    if validate(original, len(original), None) != b'type mismatch':
                        print(f'{filename}: unexpected untyped select result')
                        counts['fail'] += 1
                elif decode(original, len(original), None) != b'data count section required':
                    print(f'{filename}: expected missing data count in original fixture')
                    counts['fail'] += 1
            ok = check(decode, data, malformed, f"{script.stem}:{cmd['line']} {filename}",
                       cmd['text'] if malformed else None)
            if not ok:
                counts['fail'] += 1
            if malformed:
                counts['pass'] += ok
            else:
                counts['decoded'] += ok
                invalid = kind == 'assert_invalid'
                if not check(validate, data, invalid, filename, cmd['text'] if invalid else None):
                    counts['fail'] += 1
                elif invalid:
                    counts['invalid'] += 1
                else:
                    counts['valid'] += 1
                if kind.startswith('assert_') and not invalid:
                    counts['pending'] += 1
    print(f"binary format: {counts['pass']} malformed assertions passed, "
          f"{counts['decoded']} other binaries decoded "
          f"({counts['reencoded']} re-encoded), {counts['fail']} failures")
    print(f"static validation: {counts['invalid']} invalid assertions passed, "
          f"{counts['valid']} valid modules accepted")
    print(f"outside validation: {counts['pending']} assertions pending")
    if counts['fail']:
        raise SystemExit(1)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('suite', type=Path, nargs='?')
    parser.add_argument('--library', type=Path, default=Path('build/libfiatwasm.so'))
    args = parser.parse_args()
    decoder = load_decoder(args.library)
    validator = load_decoder(args.library, 'fw_validate')
    smoke(decoder, validator)
    if args.suite:
        suite(decoder, validator, args.suite)
