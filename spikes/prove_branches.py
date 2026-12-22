#!/usr/bin/env python3
"""Prove target fields and displacement guards in native branch encoders."""
from pathlib import Path

from prove_immediates import Encoder, VALUE, bits, lines, read_library, sign_extend
from prove import ROOT, bv64, solve

PC = 'init_r3'
TARGET = f'(bvadd {PC} {VALUE})'
A = 'init_r4'
B = 'init_r5'


def relative_domain(width, delta, alignment=1):
    signed = f'(= {delta} {sign_extend(width, delta)})'
    return f'(and {signed} (= (bvand {delta} {bv64(alignment - 1)}) {bv64(0)}))'


def after(size):
    return f'(bvsub {VALUE} {bv64(size)})'


def branch_word(word, f3, delta, a=A, b=B):
    offset = (f'((_ sign_extend 51) (concat {bits(31, 31, word)} {bits(7, 7, word)} '
              f'{bits(30, 25, word)} {bits(11, 8, word)} #b0))')
    return (f'(and (= {bits(6, 0, word)} #b1100011) (= {bits(14, 12, word)} #b{f3:03b}) '
            f'(= {bits(19, 15, word)} {bits(4, 0, a)}) (= {bits(24, 20, word)} {bits(4, 0, b)}) '
            f'(= {offset} {delta}))')


def jump_word(word, link, delta):
    offset = (f'((_ sign_extend 43) (concat {bits(31, 31, word)} {bits(19, 12, word)} '
              f'{bits(20, 20, word)} {bits(30, 21, word)} #b0))')
    return (f'(and (= {bits(6, 0, word)} #b1101111) (= {bits(11, 7, word)} {link}) '
            f'(= {offset} {delta}))')


def branch_encoder(lira, native, **kwargs):
    if any(f'let x{reg} : reg = {reg}' not in native for reg in (0, 1)):
        raise ValueError('RV64 branch proofs require the architectural x0 and x1')
    encoder = Encoder(registers={'x0': bv64(0), 'x1': bv64(1)}, pc=PC, **kwargs)
    for rule in ('rv.bcc f3, s1, s2, t', 'rv.b f3, s1, s2, off', 'rv.jal d, off', 'jal d:reg, t'):
        encoder.load(native, rule)
    for rule in ('jmp t', 'call t'):
        encoder.load(lira, rule)
    return encoder


def queries(path, domain, correct, registers, selection='true'):
    """Check reachability, legal encodings, rejection, and fresh-arm selection."""
    guard = f'(and true {" ".join(path.guards)})'
    pre = f'(and {registers} {guard})'
    asserts = f'(and true {" ".join(path.checks)})'
    return [
        f'(and {pre} {domain})',
        f'(and {pre} {domain} (not (and {asserts} {correct})))',
        f'(and {pre} (not {domain}) {asserts})',
        f'(and {registers} (distinct {guard} {selection}))',
    ]


def prove_rv(lira, native):
    encoder = branch_encoder(lines(lira), lines(native))
    formulas = []
    labels = []
    shifted = after(4)
    short_domain = relative_domain(13, VALUE, 2)
    long_domain = relative_domain(21, shifted, 2)
    register_domain = f'(and (bvule {A} {bv64(31)}) (bvule {B} {bv64(31)}))'
    for cond in (0, 1, 4, 5, 6, 7):
        paths = encoder.expand('rv.bcc', (bv64(cond), A, B, TARGET))
        if len(paths) != 2:
            raise ValueError('expected short and far RV64 conditional encodings')
        short, far = paths
        if [width for width, _ in short.words] != [4] or [width for width, _ in far.words] != [4, 4]:
            raise ValueError('invalid RV64 conditional branch sequence length')
        short_check = branch_word(short.words[0][1], cond, VALUE)
        far_check = (f'(and {branch_word(far.words[0][1], cond ^ 1, bv64(8))} '
                     f'{jump_word(far.words[1][1], "#b00000", shifted)})')
        # A fresh short arm must cover exactly the B-type range. A previously
        # raised floor can stay on the far arm for any representable JAL target.
        formulas += queries(short, short_domain, short_check, register_domain, short_domain)
        formulas += queries(far, long_domain, far_check, register_domain)
        labels += [f'rv.bcc condition {cond} arm 1', f'rv.bcc condition {cond} arm 2']

    for op, rd in (('jmp', 0), ('call', 1)):
        path, = encoder.expand(op, (TARGET,))
        (width, word), = path.words
        if width != 4:
            raise ValueError(f'invalid RV64 {op} width')
        check = jump_word(word, f'#b{rd:05b}', VALUE)
        formulas += queries(path, relative_domain(21, VALUE, 2), check, 'true')
        labels.append(op)

    check_answers('rv64', labels, formulas)
    print('branches: rv64 short and far arms proved for all six branch conditions and symbolic targets')
    print('branches: rv64 jmp and call fields and displacement rejections proved')


def check_answers(arch, labels, formulas, kind='branch'):
    answers = solve(arch, formulas)
    for i, label in enumerate(labels):
        outcomes = answers[4 * i:4 * i + 4]
        if outcomes != ['sat', 'unsat', 'unsat', 'unsat']:
            raise ValueError(f'{arch} symbolic {kind} {label}: {outcomes}')


def x64_relative(words, opcodes, width, target_delta=VALUE):
    if [w for w, _ in words] != [1] * len(opcodes) + [width // 8]:
        raise ValueError('unexpected x86-64 branch length')
    size = len(opcodes) + width // 8
    delta = f'(bvsub {target_delta} {bv64(size)})'
    checks = [f'(= {word} {bv64(opcode)})' for (_, word), opcode in zip(words, opcodes)]
    checks.append(f'(= {sign_extend(width, words[-1][1])} {delta})')
    return f'(and {" ".join(checks)})', relative_domain(width, delta)


def prove_x64(native):
    encoder = Encoder(pc=PC)
    source = lines(native)
    for rule in ('jmp t', 'jmp.short t', 'jmp.near t', 'call t', 'x.jcc cc, t'):
        encoder.load(source, rule)
    formulas = []
    labels = []
    cases = [('jmp', (TARGET,), ((0xEB,), (0xE9,)))]
    cases += [('x.jcc', (bv64(cc), TARGET), ((0x70 | cc,), (0x0F, 0x80 | cc))) for cc in range(16)]
    for head, args, opcodes in cases:
        short, near = encoder.expand(head, args)
        decoded, domain = x64_relative(short.words, opcodes[0], 8)
        formulas += queries(short, domain, decoded, 'true', domain)
        decoded, domain = x64_relative(near.words, opcodes[1], 32)
        formulas += queries(near, domain, decoded, 'true')
        labels += [f'{head} {args} arm 1', f'{head} {args} arm 2']

    path, = encoder.expand('call', (TARGET,))
    decoded, domain = x64_relative(path.words, (0xE8,), 32)
    formulas += queries(path, domain, decoded, 'true')
    labels.append('call')
    check_answers('x64', labels, formulas)
    print('branches: x64 jmp, call and all 16 Jcc opcode fields proved over symbolic targets')


def a64_word(word, opcode, delta, high, low):
    width = high - low + 1
    mask = ((1 << width) - 1) << low
    offset = f'((_ sign_extend {62 - width}) (concat {bits(high, low, word)} #b00))'
    return f'(and (= (bvand {word} {bv64(~mask)}) {bv64(opcode)}) (= {offset} {delta}))'


def prove_a64(lira, native):
    encoder = Encoder(pc=PC)
    for rule in ('b t', 'bl t', 'a.bcc cc, t'):
        encoder.load(lines(native), rule)
    for rule in ('jmp t', 'call t'):
        encoder.load(lines(lira), rule)
    formulas = []
    labels = []
    for cc in range(14):
        short, far = encoder.expand('a.bcc', (bv64(cc), TARGET))
        if [w for w, _ in short.words] != [4] or [w for w, _ in far.words] != [4, 4]:
            raise ValueError('unexpected AArch64 conditional branch length')
        decoded = a64_word(short.words[0][1], 0x54000000 | cc, VALUE, 23, 5)
        formulas += queries(short, relative_domain(21, VALUE, 4), decoded, 'true', relative_domain(21, VALUE))
        skipped = a64_word(far.words[0][1], 0x54000000 | (cc ^ 1), bv64(8), 23, 5)
        target = a64_word(far.words[1][1], 0x14000000, after(4), 25, 0)
        formulas += queries(far, relative_domain(28, after(4), 4), f'(and {skipped} {target})', 'true')
        labels += [f'a.bcc condition {cc} arm 1', f'a.bcc condition {cc} arm 2']

    for op, opcode in (('jmp', 0x14000000), ('call', 0x94000000)):
        path, = encoder.expand(op, (TARGET,))
        (width, word), = path.words
        if width != 4:
            raise ValueError(f'unexpected AArch64 {op} instruction length')
        decoded = a64_word(word, opcode, VALUE, 25, 0)
        formulas += queries(path, relative_domain(28, VALUE, 4), decoded, 'true')
        labels.append(op)
    check_answers('a64', labels, formulas)
    print('branches: a64 jmp, call and all 14 B.cond opcode fields proved over symbolic targets')


if __name__ == '__main__':
    lib = Path(ROOT, 'lib')
    prove_x64(read_library(lib / 'x64.fi'))
    prove_a64((lib / 'lira-a64.fi').read_text(), read_library(lib / 'a64.fi'))
    prove_rv((lib / 'lira-rv64.fi').read_text(), read_library(lib / 'rv64.fi'))
