#!/usr/bin/env python3
"""Check symbolic values in the x64 and A64 move-wide encoder arms.

The accepted Fiat fragment is the straight-line guard/emit body of each arm.
The checker reads those expressions from the native rule and checks each arm
when its guard holds, including a ratchet that stays on a later arm.
"""
import ast
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from prove import ARCH_INFO, ROOT, bv64, solve

VALUE = 'init_r0'
OPS = {ast.BitOr: 'bvor', ast.BitXor: 'bvxor', ast.BitAnd: 'bvand',
       ast.LShift: 'bvshl', ast.RShift: 'bvashr',
       ast.Add: 'bvadd', ast.Sub: 'bvsub'}


def bits(high, low, value):
    return f'((_ extract {high} {low}) {value})'


def sign_extend(width, value):
    return f'((_ sign_extend {64 - width}) {bits(width - 1, 0, value)})'


def arithmetic(expr, dst):
    def term(node):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return bv64(node.value)
        if isinstance(node, ast.Name):
            return {'d': bv64(dst), 'v': VALUE}[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in OPS:
            if isinstance(node.op, (ast.LShift, ast.RShift)) and not (
                isinstance(node.right, ast.Constant)
                and type(node.right.value) is int
                and 0 <= node.right.value < 64
            ):
                raise ValueError(f'unsupported Fiat shift count in {expr!r}')
            return f'({OPS[type(node.op)]} {term(node.left)} {term(node.right)})'
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.Invert, ast.USub)):
            op = 'bvnot' if isinstance(node.op, ast.Invert) else 'bvneg'
            return f'({op} {term(node.operand)})'
        raise ValueError(f'unsupported Fiat encoder expression {expr!r}')
    return term(ast.parse(expr, mode='eval').body)


def condition(expr, dst):
    if not expr:
        return 'true'
    if match := re.fullmatch(r'fits\((\d+),\s*(.*)\)', expr):
        width, operand = int(match[1]), arithmetic(match[2], dst)
        if not 1 <= width < 64:
            raise ValueError(f'unsupported signed width {width}')
        return f'(= {operand} {sign_extend(width, operand)})'
    if expr.count('==') == 1:
        lhs, rhs = expr.split('==')
        return f'(= {arithmetic(lhs.strip(), dst)} {arithmetic(rhs.strip(), dst)})'
    raise ValueError(f'unsupported Fiat encoder guard {expr!r}')


def move_arms(source):
    body = re.search(r'^rule mov d:reg, v\n(.*?)^end\s*$', source, re.MULTILINE | re.DOTALL)
    if not body:
        raise ValueError('missing mov d:reg, v encoder')
    arms = []
    for line in body[1].splitlines():
        line = line.split(';', 1)[0].strip()
        if line.startswith('|'):
            head, _, line = line[1:].partition('=>')
            arms.append((head.strip(), []))
            line = line.strip()
        if line:
            emit = re.fullmatch(r'emit (1|4|8),\s*(.*)', line)
            if not emit or not arms:
                raise ValueError(f'unsupported symbolic arm statement {line!r}')
            arms[-1][1].extend((int(emit[1]), expr.strip()) for expr in emit[2].split(','))
    if not arms or arms[-1][0] or any(not body for _, body in arms):
        raise ValueError('symbolic move encoder requires a nonempty fallback arm')
    return arms


def invariant(arch, dst, atoms):
    if arch == 'x64':
        widths = [width for width, _ in atoms]
        if widths == [1, 1, 1, 4]:
            code = (0x48 | (dst >> 3), 0xC7, 0xC0 | (dst & 7))
            value = sign_extend(32, atoms[-1][1])
        elif widths == [1, 1, 8]:
            code = (0x48 | (dst >> 3), 0xB8 | (dst & 7))
            value = atoms[-1][1]
        else:
            raise ValueError('unsupported symbolic x64 move encoding')
        checks = [f'(= {atom} {bv64(byte)})' for (_, atom), byte in zip(atoms, code)]
    else:
        if not all(width == 4 for width, _ in atoms):
            raise ValueError('AArch64 move-wide must emit 32-bit words')
        value = 'init_r1'
        checks = []
        for _, atom in atoms:
            opcode = f'(bvand {atom} {bv64(0xFF80001F)})'
            movz = f'(= {opcode} {bv64(0xD2800000 | dst)})'
            movn = f'(= {opcode} {bv64(0x92800000 | dst)})'
            movk = f'(= {opcode} {bv64(0xF2800000 | dst)})'
            checks.append(f'(or {movz} {movn} {movk})')
            shift = f'(bvshl ((_ zero_extend 62) {bits(22, 21, atom)}) {bv64(4)})'
            imm = f'(bvshl ((_ zero_extend 48) {bits(20, 5, atom)}) {shift})'
            keep = f'(bvand {value} (bvnot (bvshl {bv64(65535)} {shift})))'
            value = f'(ite {movz} {imm} (ite {movn} (bvnot {imm}) (bvor {keep} {imm})))'
    checks.append(f'(= {value} {VALUE})')
    for width, operand in atoms:
        if width < 8:
            checks.append(f'(and (bvsge {operand} {bv64(-(1 << (width * 8 - 1)))}) '
                          f'(bvslt {operand} {bv64(1 << (width * 8))}))')
    return f'(and {" ".join(checks)})'


def prove_literals(arch, source):
    regs = ARCH_INFO[arch][0]
    for i, (guard, body) in enumerate(move_arms(source), 1):
        assertions = []
        for dst in regs.values():
            when = condition(guard, dst)
            atoms = [(width, arithmetic(expr, dst)) for width, expr in body]
            assertions.extend((when, f'(and {when} (not {invariant(arch, dst, atoms)}))'))
        answer = solve(arch, assertions)
        for name, reachable, disagree in zip(regs, answer[::2], answer[1::2]):
            if (reachable, disagree) != ('sat', 'unsat'):
                raise ValueError(f'{arch} mov immediate arm {i}, {name}: {reachable}/{disagree}')
        print(f'immediates: {arch} mov arm {i}: all 64-bit values satisfying its guard, {len(regs)} destinations')


if __name__ == '__main__':
    for cpu in ('x64', 'a64'):
        path = Path(ROOT, 'lib', f'{cpu}.fi')
        prove_literals(cpu, path.read_text())
