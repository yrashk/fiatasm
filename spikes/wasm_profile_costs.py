#!/usr/bin/env python3
"""Group sampled x64 PCs by instruction and Wasm register convention.

python3 spikes/wasm_profile_costs.py build/images build/profile-*.json
For projects, use the same --dump-dir with wasm_profile.py projects.
The grouped report carries per-module Wasm and fixture hashes so builds
can be compared on the same inputs. Use images saved by wasm_profile.py
--dump-dir. Counts describe the
instruction at the sampled PC. A dependent instruction may have stalled
on an earlier load, and this is not a breakdown of latency or cycles.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

from wasm_profile import disassemble


def category(instruction, detailed=False):
    # objdump sometimes prints a redundant REX prefix as its own word.
    text = re.sub(r'^rex\S* ', '', instruction)
    op = text.split(' ', 1)[0]
    if detailed:
        if op == 'cmp' and re.fullmatch(r'cmp r[a-z0-9]+,r14', text):
            return 'memory limit comparison'
        if op != 'lea' and '[r13' in text:
            return 'indexed guest memory'
        if op in ('and', 'or', 'xor', 'shl', 'shr', 'sar', 'rol', 'ror', 'bt'):
            return 'bit operation'
        if op in ('add', 'sub', 'imul', 'inc', 'dec') and '[' not in text and 'r13' not in text:
            return 'integer arithmetic'
    if op == 'lea':
        return 'address calculation'
    if op == 'jmp':
        return 'direct jump' if text.startswith('jmp 0x') else 'indirect jump'
    if op.startswith('j'):
        return 'conditional jump'
    if op == 'cmp' and text.startswith('cmp r14,rcx'):
        return 'memory end comparison'
    if op in ('cmp', 'test'):
        return 'other comparison'
    if '[' in text:
        if '[rbp' in text:
            return 'local frame'
        if '[rbx' in text:
            return 'operand stack'
        return 'other memory operand'
    if text in ('add rcx,r13', 'add r13,rcx'):
        return 'memory base addition'
    if op.startswith('mov'):
        return 'register or immediate move'
    return 'other'


def costs(directory, row, detailed=False):
    digest = row['image_sha256']
    if not re.fullmatch('[a-f0-9]{64}', digest):
        raise ValueError('invalid image digest')
    path = directory / (digest + '.bin')
    image = path.read_bytes()
    if len(image) != row['image_bytes'] or sha256(image).hexdigest() != digest:
        raise ValueError(f'image mismatch for {path}')
    counts = Counter()
    for offset, count in row['offset_counts'].items():
        pc = int(offset)
        if not 0 <= pc < len(image) or count <= 0:
            raise ValueError(f'invalid sample at {offset}')
        # Starting at the PC avoids decoding inline tables as instructions.
        counts[category(disassemble(path, pc), detailed)] += count
    if sum(counts.values()) != row['in_image']:
        raise ValueError('inconsistent sample count')
    return dict(counts.most_common())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('images', type=Path)
    parser.add_argument('profiles', type=Path, nargs='+')
    parser.add_argument('--detailed', action='store_true',
                        help='split out guest accesses, limit checks, bit operations and arithmetic')
    args = parser.parse_args()
    result = {}
    for path in args.profiles:
        report = json.loads(path.read_text())
        for name, row in report['results'].items():
            if name in result:
                raise ValueError(f'duplicate export {name}, compare builds separately')
            result[name] = dict(profile=path.name, image_sha256=row['image_sha256'],
                                in_image=row['in_image'], samples=costs(args.images, row, args.detailed))
            if report.get('kind') in ('projects', 'real'):
                module = report['modules'][name]
                if (module['input_sha256'] != row['input_sha256'] or
                        module['result_sha256'] != row['expected_sha256']):
                    raise ValueError(f'inconsistent project fixtures for {name}')
                for key in ('wasm_sha256', 'input_sha256', 'result_sha256'):
                    result[name][key] = module[key]
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
