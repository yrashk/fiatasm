#!/usr/bin/env python3
"""Compose Lira comparisons with the short and far conditional encoders.

Register selectors can alias. Immediate operands and targets are independent
64-bit values. The address after a proved constant materializer uses a
symbolic byte count, so each branch proof applies to all materializer paths.
"""
from pathlib import Path

from prove_branches import A, B, PC, a64_word, branch_encoder, branch_word, check_answers
from prove_branches import jump_word, queries, relative_domain, x64_relative
from prove_immediates import Encoder, Materialized, VALUE, bits, lines, operand_checks, read_library, register_domain
from prove import ARCH_INFO, ROOT, bv64

DELTA, MATERIALIZER_BYTES = 'init_r6', 'init_r7'
TARGET = f'(bvadd {PC} {DELTA})'
CONDITIONS = {
    # Lira relation: x86-64 condition, AArch64 condition, RV64 funct3 and operand order.
    'jeq': (4, 0, 0, False), 'jne': (5, 1, 1, False),
    'jlt': (12, 11, 4, False), 'jge': (13, 10, 5, False),
    'jle': (14, 13, 5, True), 'jgt': (15, 12, 4, True),
    'jb': (2, 3, 6, False), 'jae': (3, 2, 7, False),
}


def prove_rv_compare(liracode, nativecode):
    lira, native = lines(liracode), lines(nativecode)
    if 'let t0 : reg = x5' not in lira or 'let x5 : reg = 5' not in native or 5 in ARCH_INFO['rv64'][0].values():
        raise ValueError('RV64 compare proof requires private x5 scratch register')
    scratch = bv64(5)
    encoder = branch_encoder(lira, native, materializers=('li',), materializer_size=MATERIALIZER_BYTES)
    encoder.registers['t0'] = scratch
    for op in ('beq', 'bne', 'blt', 'bge', 'bltu', 'bgeu'):
        encoder.load(native, f'{op} a:reg, b:reg, t')

    labels, formulas = [], []
    for op, (_, _, f3, swap) in CONDITIONS.items():
        for immediate in (False, True):
            encoder.load(lira, f'{op} a:reg, {"v" if immediate else "b:reg"}, t')
            rhs = VALUE if immediate else B
            portable = register_domain('rv64', A) if immediate else register_domain('rv64', A, B)
            compare_rhs = scratch if immediate else B
            lhs, rhs_reg = (compare_rhs, A) if swap else (A, compare_rhs)
            delta = f'(bvsub {DELTA} {MATERIALIZER_BYTES})' if immediate else DELTA
            short_range = relative_domain(13, delta, 2)
            jump_delta = f'(bvsub {delta} {bv64(4)})'
            far_range = relative_domain(21, jump_delta, 2)
            short, far = encoder.expand(op, (A, rhs, TARGET))
            for arm, path, domain in ((1, short, short_range), (2, far, far_range)):
                words = path.words
                materialized = 'true'
                if immediate:
                    moved, *words = words
                    if not isinstance(moved, Materialized):
                        raise ValueError(f'expected RV64 {op} to materialize its constant operand')
                    materialized = f'(and (= {moved.dest} {scratch}) (= {moved.value} {VALUE}))'
                if [width for width, _ in words] != [4] * arm:
                    raise ValueError(f'invalid RV64 {op} arm {arm} instruction widths')
                if arm == 1:
                    edge = branch_word(words[0][1], f3, delta, lhs, rhs_reg)
                else:
                    skip = branch_word(words[0][1], f3 ^ 1, bv64(8), lhs, rhs_reg)
                    jump = jump_word(words[1][1], '#b00000', jump_delta)
                    edge = f'(and {skip} {jump})'
                correct = f'(and {materialized} {edge})'
                formulas += queries(path, domain, correct, portable, short_range if arm == 1 else 'true')
                labels.append(f'{op} {"immediate" if immediate else "register"} arm {arm}')
    check_answers('rv64', labels, formulas, kind='compare-and-branch')
    for label in labels:
        print(f'compare: rv64 {label}: operands and edges proved')


def cmp_register(arch, words):
    if arch == 'a64':
        (width, word), = words
        if width != 4:
            raise ValueError('invalid AArch64 CMP register width')
        return (f'(and (= (bvand {word} {bv64(0xffe0fc1f)}) {bv64(0xeb00001f)}) '
                f'(= {bits(20, 16, word)} {bits(4, 0, B)}) (= {bits(9, 5, word)} {bits(4, 0, A)}))')
    if [width for width, _ in words] != [1, 1, 1]:
        raise ValueError('invalid x86-64 CMP register widths')
    (_, rex), (_, opcode), (_, modrm) = words
    return (f'(and (= {opcode} {bv64(0x39)}) '
            f'(= {rex} ((_ zero_extend 56) (concat #b01001 {bits(3, 3, B)} #b0 {bits(3, 3, A)}))) '
            f'(= {modrm} ((_ zero_extend 56) (concat #b11 {bits(2, 0, B)} {bits(2, 0, A)}))))')


def conditional(arch, words, cc, arm, delta):
    if arch == 'x64':
        return (x64_relative(words, (0x70 | cc,), 8, delta) if arm == 1 else
                x64_relative(words, (0x0f, 0x80 | cc), 32, delta))
    if [width for width, _ in words] != [4] * arm:
        raise ValueError('invalid AArch64 conditional branch widths')
    if arm == 1:
        return a64_word(words[0][1], 0x54000000 | cc, delta, 23, 5), relative_domain(21, delta, 4)
    skip = a64_word(words[0][1], 0x54000000 | (cc ^ 1), bv64(8), 23, 5)
    jump_delta = f'(bvsub {delta} {bv64(4)})'
    jump = a64_word(words[1][1], 0x14000000, jump_delta, 25, 0)
    return f'(and {skip} {jump})', relative_domain(28, jump_delta, 4)


def flag_encoder(arch, native):
    scratch_name, scratch = ('r11', 11) if arch == 'x64' else ('x17', 17)
    if f'let {scratch_name} : reg = {scratch}' not in native or scratch in ARCH_INFO[arch][0].values():
        raise ValueError(f'{arch} CMP requires a private scratch register')
    encoder = Encoder(registers={scratch_name: bv64(scratch)}, materializers=('mov',),
                      pc=PC, materializer_size=MATERIALIZER_BYTES)
    if arch == 'x64':
        branches = ('je', 'jne', 'jl', 'jge', 'jle', 'jg', 'jb', 'jae')
        helpers = ('x.rr op, r, b', 'x.imm n, op, d, v', 'x.jcc cc, t')
    else:
        branches = ('b.eq', 'b.ne', 'b.lt', 'b.ge', 'b.le', 'b.gt', 'b.lo', 'b.hs')
        helpers = ('a.rrr op, d, n, m', 'a.imm iop, rop, d, n, v', 'a.bcc cc, t', 'b t')
    for signature in (*helpers, *(f'{op} t' for op in branches)):
        encoder.load(native, signature)
    return encoder, scratch


def prove_flag_compare(arch, liracode, nativecode):
    lira, native = lines(liracode), lines(nativecode)
    encoder, scratch = flag_encoder(arch, native)
    formulas, labels = [], []
    report = {}
    for immediate in (False, True):
        if arch == 'x64':
            encoder.load(native, 'cmp d:reg, v' if immediate else 'cmp d:reg, s:reg')
        else:
            encoder.load(native, 'cmp n:reg, v' if immediate else 'cmp n:reg, m:reg')
        operands = [(bv64(reg), VALUE, reg) for reg in ARCH_INFO[arch][0].values()] if immediate else [(A, B, None)]
        portable = 'true' if immediate else register_domain(arch, A, B)
        for op, (x64_cc, a64_cc, _, _) in CONDITIONS.items():
            encoder.load(lira, f'{op} a:reg, b, t')
            cc = x64_cc if arch == 'x64' else a64_cc
            for lhs, rhs, reg in operands:
                cmp_paths = encoder.expand('cmp', (lhs, rhs))
                paths = encoder.expand(op, (lhs, rhs, TARGET))
                for cmp_path, short, far in zip(cmp_paths, paths[::2], paths[1::2], strict=True):
                    cmp_guard = f'(and true {" ".join(cmp_path.guards)})'
                    for arm, path in enumerate((short, far), 1):
                        split = len(cmp_path.words)
                        cmp_words, branch_words = path.words[:split], path.words[split:]
                        compare = ('(and ' + ' '.join(operand_checks(arch, 'cmp', reg, scratch, cmp_words)) + ')'
                                   if immediate else cmp_register(arch, cmp_words))
                        delta = f'(bvsub {DELTA} {encoder.byte_offset(cmp_path.words)})'
                        edge, domain = conditional(arch, branch_words, cc, arm, delta)
                        selected = (relative_domain(21, delta) if arch == 'a64' else domain) if arm == 1 else 'true'
                        correct = f'(and {compare} {edge})'
                        formulas += queries(path, domain, correct, portable, f'(and {cmp_guard} {selected})')
                        labels.append(f'{op} {"immediate" if immediate else "register"} {cmp_path.chosen} arm {arm}')
                if immediate:
                    report[op] = len(cmp_paths)
    check_answers(arch, labels, formulas, kind='compare-and-branch')
    for op, count in report.items():
        print(f'compare: {arch} {op}: CMP register and {count} CMP immediate paths, each with short and far branches')


def prove_compare_zero(nativecode, translator):
    native = lines(nativecode)
    encoder = Encoder(pc=PC, mnemonics=('cbz', 'cbnz'))
    for signature in ('cbz n:reg, t', 'cbnz n:reg, t', 'b t'):
        encoder.load(native, signature)
    encoder.load(lines(translator), 'x.cb short, inverse, n, t')
    registers = f'(bvule {A} {bv64(31)})'
    short_domain = relative_domain(21, DELTA, 4)
    far_delta = f'(bvsub {DELTA} {bv64(4)})'
    far_domain = relative_domain(28, far_delta, 4)

    def check_zero(width, word, opcode, delta):
        if width != 4:
            raise ValueError('invalid compare-with-zero instruction width')
        edge = a64_word(f'(bvand word {bv64(-32)})', opcode, delta, 23, 5)
        return f'(let ((word {word})) (and {edge} (= {bits(4, 0, "word")} {bits(4, 0, A)})))'

    formulas, labels = [], []
    for op, inverse, opcode in (('cbz', 'cbnz', 0xb4000000), ('cbnz', 'cbz', 0xb5000000)):
        native_path, = encoder.expand(op, (A, TARGET))
        short, far = encoder.expand('x.cb', (op, inverse, A, TARGET))
        native_word, = native_path.words
        short_word, = short.words
        formulas += queries(native_path, short_domain, check_zero(*native_word, opcode, DELTA), registers)
        formulas += queries(short, short_domain, check_zero(*short_word, opcode, DELTA),
                            registers, relative_domain(21, DELTA))
        skip_word, (width, jump_word_expr) = far.words
        if width != 4:
            raise ValueError('invalid compare-with-zero jump width')
        skip = check_zero(*skip_word, opcode ^ 0x01000000, bv64(8))
        jump = a64_word(jump_word_expr, 0x14000000, far_delta, 25, 0)
        formulas += queries(far, far_domain, f'(and {skip} {jump})', registers)
        labels += [f'native {op}', f'translated {op} arm 1', f'translated {op} arm 2']
    check_answers('a64', labels, formulas, kind='compare-with-zero')
    print('compare: a64 CBZ/CBNZ fields, translator far edges, and rejected targets proved')


if __name__ == '__main__':
    lib = Path(ROOT, 'lib')
    for arch in ('rv64', 'a64', 'x64'):
        lira, native = (lib / f'lira-{arch}.fi').read_text(), read_library(lib / f'{arch}.fi')
        if arch == 'rv64':
            prove_rv_compare(lira, native)
        else:
            prove_flag_compare(arch, lira, native)
    prove_compare_zero(read_library(lib / 'a64.fi'), (lib / 'x64-on-a64.fi').read_text())
