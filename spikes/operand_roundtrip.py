#!/usr/bin/env python3
"""Exercise native register aliases and field edges in both directions."""
import itertools
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
from means import Dis


def instructions(isa):
    if isa == 'x64':
        regs = ['rax', 'rdi', 'r8', 'r11', 'r15']
        for op in ('mov', 'add', 'sub', 'and', 'or', 'xor', 'cmp', 'imul'):
            for d, s in itertools.product(regs, repeat=2):
                yield f'{op} {d}, {s}', 4 if op == 'imul' else 3
        for base, offset in itertools.product(('rax', 'rbp', 'rsp', 'r12', 'r13', 'r15'),
                                               (-2147483648, -129, -128, 0, 127, 128, 2147483647)):
            size = 3 + int(base in ('rsp', 'r12')) + (1 if -128 <= offset < 128 else 4)
            yield f'mov r9, [{base} + {offset}]', size
            yield f'mov [{base} + {offset}], r9', size
        return
    regs = ['x0', 'x1', 'x15', 'x16', 'x30']
    if isa == 'a64':
        ops = ('add', 'sub', 'and', 'orr', 'eor', 'mul')
        for d, b in itertools.permutations(regs, 2):
            for op, off in [('ldr.pre', -256), ('str.post', 255)]:
                yield f'{op} {d}, [{b} + {off}]', 4
            yield f'ldp {d}, {b}, [x3 + -512]', 4
    else:
        ops = ('add', 'sub', 'and', 'or', 'xor', 'mul')
        regs.append('x31')
        for op, d, n in itertools.product(('addi', 'slti', 'xori', 'andi'), regs, (-2048, -1, 0, 2047)):
            yield f'{op} {d}, {d}, {n}', 4
    for op in ops:
        for d, a, b in itertools.product(regs, repeat=3):
            yield f'{op} {d}, {a}, {b}', 4


def assemble(lib, statements, directory):
    source = directory / 'operand.fi'
    output = directory / 'operand.bin'
    source.write_text(f'include "{lib}"\n' + '\n'.join(statements) + '\n')
    subprocess.run([ROOT / 'build/fiat0', source, output], check=True)
    return output.read_bytes()


def check(isa, directory):
    lib = ROOT / f'lib/{isa}.fi'
    decoder = Dis(str(lib))
    rows = list(instructions(isa))
    data = assemble(lib, [s for s, _ in rows], directory)
    decoded = []
    pos = 0
    for source, width in rows:
        # An undecodable tail must never consume bytes of the next instruction.
        cell = data[pos:pos+width]
        result = decoder.one(cell, pos)
        if not result or result[1] != width:
            raise ValueError(f'{isa} {source}: {cell.hex()} decoded as {result}')
        decoded.append(result[0])
        pos += width
    if pos != len(data):
        raise ValueError(f'{isa} expected {pos} bytes, got {len(data)}')
    rebuilt = assemble(lib, decoded, directory)
    if rebuilt != data:
        pos = 0
        for (source, width), text in zip(rows, decoded):
            if rebuilt[pos:pos+width] != data[pos:pos+width]:
                raise ValueError(f'{isa} {source} became {text} at {pos}')
            pos += width
        raise ValueError(f'{isa} extra bytes after reassembly')
    print(f'{isa}: {len(rows)} operand round trips, {pos} bytes', flush=True)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory() as tmp:
        for arch in ('x64', 'a64', 'rv64'):
            check(arch, Path(tmp))
