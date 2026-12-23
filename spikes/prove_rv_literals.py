#!/usr/bin/env python3
"""Prove the emitted RV64 set and ALU sequences for every numeric immediate.

Models the straight-line Fiat fragment used by li and its helpers. Branches
partition the inputs at if statements. Each ratchet arm is checked under its
own guard, so the proof also covers a floor that has already advanced.
"""
from collections import Counter
from pathlib import Path
import re

from prove_immediates import Encoder, Materialized, VALUE, bits, lines, read_library, sign_extend
from prove import ARCH_INFO, ROOT, bv64, solve

DEST = 'init_r1'
PRIOR = 'init_r2'
NATIVE_RULES = (
    'li d:reg, v', 'rv.li32 d, v', 'rv.i f3, op, d, s1, imm', 'rv.u op, d, imm',
)
ALU = ('add', 'sub', 'and', 'or', 'xor', 'mul')
IMMEDIATE_OPCODE = {'add': 0x13, 'sub': 0x13, 'and': 0x7013, 'or': 0x6013, 'xor': 0x4013}
REGISTER_OPCODE = {'add': 0x33, 'sub': 0x40000033, 'and': 0x7033,
                   'or': 0x6033, 'xor': 0x4033, 'mul': 0x02000033}


def bitfields(source, kinds):
    layouts = {}
    for kind in kinds:
        start = source.index(f'bitfield {kind} :: t.u32')
        end = source.index('bitfield.end', start)
        layout = {}
        offset = 0
        for line in source[start + 1:end]:
            match = re.fullmatch(rf'bits ({kind}\.\w+)\s*::\s*(\d+)', line)
            if match is None or match[1] in layout:
                raise ValueError(f'invalid packed field {line}')
            width = int(match[2])
            if width < 1 or offset + width > 32:
                raise ValueError(f'invalid bit width in {line}')
            layout[match[1]] = (offset, width)
            offset += width
        layouts[kind] = layout
    return layouts


def rv_encoder(liracode, nativecode, alu=False):
    lira, native = lines(liracode), lines(nativecode)
    scratch = None
    if alu:
        scratch_decl = [line for line in lira if line.startswith('let t0 : reg = ')]
        if len(scratch_decl) != 1 or not re.fullmatch(r'let t0 : reg = x\d+', scratch_decl[0]):
            raise ValueError('expected a native register declaration for RV64 t0')
        scratch_name = scratch_decl[0].split()[-1]
        scratch_defs = [line for line in native if line.startswith(f'let {scratch_name} : reg = ')]
        if len(scratch_defs) != 1:
            raise ValueError('missing RV64 scratch register encoding')
        scratch = int(scratch_defs[0].split()[-1])
        if not 1 <= scratch <= 31 or scratch in ARCH_INFO['rv64'][0].values():
            raise ValueError('RV64 t0 must be distinct from the portable registers')
    encoder = Encoder(registers={'t0': bv64(scratch)} if alu else {},
                      materializers=('li',) if alu else (),
                      layouts=bitfields(native, ('RvI', 'RvU', 'RvR') if alu else ('RvI', 'RvU')))
    for signature in NATIVE_RULES:
        encoder.load(native, signature)
    encoder.load(lira, 'set d:reg, v')
    if alu:
        encoder.load(native, 'rv.r f7, f3, op, d, s1, s2')
        for op in ALU:
            encoder.load(lira, f'{op} d:reg, v')
            encoder.load(native, f'{op} d:reg, a:reg, b:reg', prefix='next ')
        for op in ('addi', 'andi', 'ori', 'xori'):
            encoder.load(native, f'{op} d:reg, s:reg, v')
    return encoder, scratch


def equivalent(words):
    """Decode the emitted bit fields and check the destination and its value."""
    checks = []
    bindings = []
    value = PRIOR
    for i, (width, expr) in enumerate(words):
        if width != 4:
            raise ValueError('RV64 proofs require instruction words')
        word = f'word{i}'
        result = f'reg{i}'
        bindings.append((word, expr))
        op = bits(6, 0, word)
        fmt = f'(bvand {word} {bv64(0x707F)})'
        src = bits(19, 15, word)
        lui = f'(= {op} #b0110111)'
        addi = f'(= {fmt} {bv64(0x13)})'
        slli = f'(= (bvand {word} {bv64(0xFC00707F)}) {bv64(0x1013)})'
        operand = f'(ite (= {src} #b00000) {bv64(0)} {value})'
        checks += [
            f'(= {bits(11, 7, word)} {bits(4, 0, DEST)})',
            f'(or {lui} (and (or {addi} {slli}) (or (= {src} #b00000) (= {src} {bits(4, 0, DEST)}))))',
        ]
        upper = sign_extend(32, f'(bvand {word} {bv64(-4096)})')
        immediate = f'((_ sign_extend 52) {bits(31, 20, word)})'
        shift = f'((_ zero_extend 58) {bits(25, 20, word)})'
        bindings.append((result, f'(ite {lui} {upper} (ite {addi} (bvadd {operand} {immediate}) '
                                 f'(bvshl {operand} {shift})))'))
        value = result
    checks.append(f'(= {value} {VALUE})')
    formula = f'(and true {" ".join(checks)})'
    for var, expr in reversed(bindings):
        formula = f'(let (({var} {expr})) {formula})'
    return formula


def prove_rv_set(lira, native):
    encoder, _ = rv_encoder(lira, native)
    paths = encoder.expand('set', (DEST, VALUE))
    formulas = []
    for path in paths:
        guard = f'(and (bvuge {DEST} {bv64(1)}) (bvule {DEST} {bv64(31)}) {" ".join(path.guards)})'
        checks = f'(and {equivalent(path.words)} {" ".join(path.checks)})'
        formulas.extend((guard, f'(and {guard} (not {checks}))'))

    results = solve('rv64', formulas)
    covered = Counter()
    for path, reachable, mismatch in zip(paths, results[::2], results[1::2], strict=True):
        if reachable not in ('sat', 'unsat') or mismatch != 'unsat':
            raise ValueError(f'RV64 set path {path.chosen}: {reachable}/{mismatch}')
        if reachable == 'sat':
            covered.update(set(path.chosen))
    for (name, _), (_, choices) in encoder.rules.items():
        for arm in range(1, len(choices) + 1):
            count = covered[name, arm]
            if not count:
                raise ValueError(f'no reachable proof for RV64 {name} arm {arm}')
            print(f'immediates: rv64 {name} arm {arm}: {count} proved paths over symbolic operands')


def alu_fields(op, words, scratch):
    """Check the ALU opcode and operands after applying the proved li contract."""
    if len(words) == 1 and isinstance(words[0], tuple) and words[0][0] == 4 and op in IMMEDIATE_OPCODE:
        (_, word), = words
        imm = f'(bvneg {VALUE})' if op == 'sub' else VALUE
        operand = f'(= ((_ sign_extend 52) {bits(31, 20, "word")}) {imm})'
        opcode, mask = IMMEDIATE_OPCODE[op], 0x707F
    elif len(words) == 2 and isinstance(words[0], Materialized) and isinstance(words[1], tuple) and words[1][0] == 4:
        loaded, (_, word) = words
        operand = (f'(and (= {loaded.dest} {bv64(scratch)}) (= {loaded.value} {VALUE}) '
                   f'(= {bits(24, 20, "word")} #b{scratch:05b}))')
        opcode, mask = REGISTER_OPCODE[op], 0xFE00707F
    else:
        raise ValueError(f'unsupported RV64 {op} sequence')
    dest = bits(4, 0, DEST)
    return (f'(let ((word {word})) (and (= (bvand word {bv64(mask)}) {bv64(opcode)}) '
            f'(= {bits(11, 7, "word")} {dest}) (= {bits(19, 15, "word")} {dest}) {operand}))')


def prove_rv_alu(lira, native):
    encoder, scratch = rv_encoder(lira, native, alu=True)
    for op in ALU:
        paths = encoder.expand(op, (DEST, VALUE))
        formulas = []
        for path in paths:
            guard = (f'(and (bvuge {DEST} {bv64(1)}) (bvule {DEST} {bv64(31)}) '
                     f'(distinct {DEST} {bv64(scratch)}) {" ".join(path.guards)})')
            checks = f'(and {alu_fields(op, path.words, scratch)} {" ".join(path.checks)})'
            formulas.extend((guard, f'(and {guard} (not {checks}))'))
        answers = solve('rv64', formulas)
        for path, reachable, mismatch in zip(paths, answers[::2], answers[1::2], strict=True):
            arm = path.chosen[0][1]
            if (reachable, mismatch) != ('sat', 'unsat'):
                raise ValueError(f'RV64 {op} immediate arm {arm}: {reachable}/{mismatch}')
            print(f'immediates: rv64 {op} arm {arm}: symbolic immediate and destination proved')


if __name__ == '__main__':
    lib = Path(ROOT, 'lib')
    lira, native = (lib / 'lira-rv64.fi').read_text(), read_library(lib / 'rv64.fi')
    prove_rv_set(lira, native)
    prove_rv_alu(lira, native)
