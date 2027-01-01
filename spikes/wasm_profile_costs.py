#!/usr/bin/env python3
"""Group sampled x64 PCs by instruction and Wasm register convention.

python3 spikes/wasm_profile_costs.py build/images build/profile-*.json
Use images saved by wasm_profile.py --dump-dir. Counts describe the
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


def category(instruction):
    # objdump sometimes prints a redundant REX prefix as its own word.
    text = re.sub(r'^rex\S* ', '', instruction)
    op = text.split(' ', 1)[0]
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


def costs(directory, row):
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
        counts[category(disassemble(path, pc))] += count
    if sum(counts.values()) != row['in_image']:
        raise ValueError('inconsistent sample count')
    return dict(counts.most_common())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('images', type=Path)
    parser.add_argument('profiles', type=Path, nargs='+')
    args = parser.parse_args()
    result = {}
    for path in args.profiles:
        report = json.loads(path.read_text())
        for name, row in report['results'].items():
            if name in result:
                raise ValueError(f'duplicate export {name}, compare builds separately')
            result[name] = dict(profile=path.name, image_sha256=row['image_sha256'],
                                in_image=row['in_image'], samples=costs(args.images, row))
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
