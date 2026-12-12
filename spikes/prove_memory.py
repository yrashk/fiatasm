#!/usr/bin/env python3
"""Check symbolic register and displacement fields in Lira loads and stores.

The final access must use the requested width, data register and address.
Long paths must first form the address in a private register. These checks
compose with the constant materialization proofs in the Wave 7 gate.
"""
from pathlib import Path

from prove_branches import PC, TARGET, check_answers, queries, relative_domain
from prove_immediates import Encoder, Materialized, VALUE, bits, lines, register_domain, sign_extend
from prove_rv_literals import bitfields
from prove import ARCH_INFO, ROOT, bv64, solve

BASE, DATA = 'init_r1', 'init_r2'
RV64_LOADS = {'lb': 0, 'lh': 1, 'lw': 2, 'ld': 3, 'lbu': 4, 'lhu': 5, 'lwu': 6}
RV64_STORES = {'sb': 0, 'sh': 1, 'sw': 2, 'sd': 3}
RV64_LIRA = dict(ld='ld', ld4='lwu', ld1='lbu', st='sd', st4='sw', st1='sb')
A64_LIRA = {
    'ld': ('ldr', 0xf9400000, 3), 'ld4': ('ldr4', 0xb9400000, 2), 'ld1': ('ldrb', 0x39400000, 0),
    'st': ('str', 0xf9000000, 3), 'st4': ('str4', 0xb9000000, 2), 'st1': ('strb', 0x39000000, 0),
}
X64_LIRA = {
    'ld': ('mov', 0x48, (0x8b,)), 'ld4': ('mov4', 0x40, (0x8b,)), 'ld1': ('movzx1', 0x48, (0x0f, 0xb6)),
    'st': ('mov', 0x48, (0x89,)), 'st4': ('mov4', 0x40, (0x89,)), 'st1': ('mov1', 0x40, (0x88,)),
}


def signature(op, store):
    return f'{op} [b:reg + o], s:reg' if store else f'{op} d:reg, [b:reg + o]'


def memory_args(store, base=BASE, data=DATA):
    return (base, VALUE, data) if store else (data, base, VALUE)


def reg_field(word, low, reg):
    return f'(= {bits(low + 4, low, word)} {bits(4, 0, reg)})'


def rv_access(path, op, store, base, offset, data=DATA):
    (width, word), = path
    if width != 4:
        raise ValueError(f'invalid RV64 {op} instruction width')
    if store:
        opcode = (RV64_STORES[op] << 12) | 0x23
        displacement = f'(concat {bits(31, 25, "word")} {bits(11, 7, "word")})'
        data_at = 20
    else:
        opcode = (RV64_LOADS[op] << 12) | 0x03
        displacement = bits(31, 20, 'word')
        data_at = 7
    return (f'(let ((word {word})) (and (= (bvand word {bv64(0x707f)}) {bv64(opcode)}) '
            f'{reg_field("word", 15, base)} {reg_field("word", data_at, data)} '
            f'(= ((_ sign_extend 52) {displacement}) {offset})))')


def rv_address(path, scratch, base=BASE, offset=VALUE):
    loaded, (width, word) = path
    if not isinstance(loaded, Materialized) or width != 4:
        raise ValueError('expected RV64 li followed by ADD in wide memory access')
    # ADD writes only the private register. The base and any stored value
    # still have their incoming values, including when those operands alias.
    return (f'(let ((word {word})) (and (= {loaded.dest} {scratch}) (= {loaded.value} {offset}) '
            f'(= (bvand word {bv64(0xfe00707f)}) {bv64(0x33)}) '
            f'{reg_field("word", 7, scratch)} {reg_field("word", 15, base)} '
            f'{reg_field("word", 20, scratch)}))')


def prove_rv_memory(liracode, nativecode):
    lira, native = lines(liracode), lines(nativecode)
    if 'let t1 : reg = x6' not in lira or 'let x6 : reg = 6' not in native or 6 in ARCH_INFO['rv64'][0].values():
        raise ValueError('RV64 memory proof requires the private x6 scratch register')
    scratch = bv64(6)
    encoder = Encoder(registers={'t1': scratch}, materializers=('li',),
                      layouts=bitfields(native, ('RvI', 'RvS', 'RvR')))
    for rule in ('rv.i f3, op, d, s1, imm', 'rv.s f3, rs2, rs1, imm', 'rv.r f7, f3, op, d, s1, s2'):
        encoder.load(native, rule)
    encoder.load(native, 'add d:reg, a:reg, b:reg', prefix='next ')
    short_range = relative_domain(12, VALUE)
    portable = register_domain('rv64', BASE, DATA)
    native_regs = f'(and (bvule {BASE} {bv64(31)}) (bvule {DATA} {bv64(31)}))'

    labels, formulas = [], []
    for native_op in (*RV64_LOADS, *RV64_STORES):
        store = native_op in RV64_STORES
        head = 'next ld' if native_op == 'ld' else native_op
        encoder.load(native, signature(native_op, store), prefix='next ' if native_op == 'ld' else '')
        path, = encoder.expand(head, memory_args(store))
        correct = rv_access(path.words, native_op, store, BASE, VALUE)
        formulas += queries(path, short_range, correct, native_regs)
        labels.append(f'native {native_op}')

    for op, native_op in RV64_LIRA.items():
        store = native_op in RV64_STORES
        encoder.load(lira, signature(op, store))
        short, wide = encoder.expand(op, memory_args(store))
        direct = rv_access(short.words, native_op, store, BASE, VALUE)
        address = rv_address(wide.words[:-1], scratch)
        access = rv_access(wide.words[-1:], native_op, store, scratch, bv64(0))
        formulas += queries(short, short_range, direct, portable, short_range)
        formulas += queries(wide, 'true', f'(and {address} {access})', portable)
        labels += [f'{op} arm 1', f'{op} arm 2']

    check_answers('rv64', labels, formulas, kind='memory')
    for label in labels:
        print(f'memory: rv64 {label}: symbolic registers and offset proved')


def a64_access(path, opcode, base, shift, offset, unscaled=False, data=DATA):
    (width, word), = path
    if width != 4:
        raise ValueError('invalid AArch64 load/store instruction width')
    if unscaled:
        imm_mask = 0x1ff << 12
        decoded = f'((_ sign_extend 55) {bits(20, 12, "word")})'
        opcode ^= 0x01000000
    else:
        imm_mask = 0xfff << 10
        decoded = f'(bvshl ((_ zero_extend 52) {bits(21, 10, "word")}) {bv64(shift)})'
    return (f'(let ((word {word})) (and (= (bvand word {bv64(~(imm_mask | 0x3ff))}) {bv64(opcode)}) '
            f'{reg_field("word", 5, base)} {reg_field("word", 0, data)} (= {decoded} {offset})))')


def a64_address(path, scratch, base=BASE, offset=VALUE):
    loaded, (width, word) = path
    if not isinstance(loaded, Materialized) or width != 4:
        raise ValueError('expected AArch64 MOV followed by ADD in wide memory access')
    return (f'(let ((word {word})) (and (= {loaded.dest} {scratch}) (= {loaded.value} {offset}) '
            f'(= (bvand word {bv64(0xffe0fc00)}) {bv64(0x8b000000)}) '
            f'{reg_field("word", 0, scratch)} {reg_field("word", 5, scratch)} '
            f'{reg_field("word", 16, base)}))')


def prove_a64_memory(liracode, nativecode):
    lira, native = lines(liracode), lines(nativecode)
    if 'let x16 : reg = 16' not in native or 16 in ARCH_INFO['a64'][0].values():
        raise ValueError('AArch64 memory proof requires the private x16 scratch register')
    scratch = bv64(16)
    encoder = Encoder(registers={'x16': scratch}, materializers=('mov',))
    for rule in ('a.mem op, uop, sh, r, b, o', 'add d:reg, n:reg, m:reg', 'a.rrr op, d, n, m'):
        encoder.load(native, rule)
    portable = register_domain('a64', BASE, DATA)

    labels, formulas = [], []
    for op, (native_op, opcode, shift) in A64_LIRA.items():
        store = op.startswith('st')
        encoder.load(lira, signature(op, store))
        reg = 's' if store else 'd'
        encoder.load(native, f'{native_op} {reg}:reg, [b:reg + o]')
        scaled, unscaled, wide = encoder.expand(op, memory_args(store))
        scale = 1 << shift
        scaled_range = (f'(and (bvule {VALUE} {bv64(4095 * scale)}) '
                        f'(= (bvand {VALUE} {bv64(scale - 1)}) {bv64(0)}))')
        unscaled_range = f'(= {VALUE} {sign_extend(9, VALUE)})'
        direct = a64_access(scaled.words, opcode, BASE, shift, VALUE)
        small = a64_access(unscaled.words, opcode, BASE, shift, VALUE, unscaled=True)
        address = a64_address(wide.words[:-1], scratch)
        access = a64_access(wide.words[-1:], opcode, scratch, shift, bv64(0))
        formulas += queries(scaled, scaled_range, direct, portable, scaled_range)
        formulas += queries(unscaled, unscaled_range, small, portable, unscaled_range)
        formulas += queries(wide, 'true', f'(and {address} {access})', portable)
        labels += [f'{op} arm {i}' for i in range(1, 4)]

    check_answers('a64', labels, formulas, kind='memory')
    for label in labels:
        print(f'memory: a64 {label}: symbolic registers and offset proved')


def x64_access(words, rex, opcodes, reg, base, offset, index=None, nodisp=False):
    """Check the complete ModRM, SIB and displacement of one instruction. nodisp: the mod=00 form
    (`x.mem` arm 2), which has no displacement and needs a zero offset and a base other than rbp/r13."""
    fields = [value for _, value in words]
    disp_width = 0 if nodisp else words[-1][0]
    if disp_width not in (0, 1, 4) or any(width != 1 for width, _ in words[:len(words) - (disp_width > 0)]):
        raise ValueError('invalid x86-64 memory instruction length')
    if nodisp:
        rex_byte, *body = fields
        disp = None
    else:
        rex_byte, *body, disp = fields
    opcode_bytes = body[:len(opcodes)]
    modrm, *sib = body[len(opcodes):]
    if len(sib) > 1 or (index is not None and not sib):
        raise ValueError('invalid x86-64 opcode or SIB length')
    index_high = bits(3, 3, index) if index is not None else '#b0'
    mod = '#b00' if nodisp else '#b01' if disp_width == 1 else '#b10'
    checks = [f'(= {rex_byte} ((_ zero_extend 56) (concat #b{rex >> 3:05b} '
              f'{bits(3, 3, reg)} {index_high} {bits(3, 3, base)})))',
              f'(= {bits(7, 6, modrm)} {mod})',
              f'(= {bits(5, 3, modrm)} {bits(2, 0, reg)})',
              f'(= {offset} {bv64(0)})' if nodisp else f'(= {sign_extend(disp_width * 8, disp)} {offset})']
    if nodisp:
        checks.append(f'(distinct {bits(2, 0, base)} #b101)')
    checks.extend(f'(= {byte} {bv64(opcode)})' for byte, opcode in zip(opcode_bytes, opcodes, strict=True))
    base_low = bits(2, 0, base)
    if sib:
        sib_index = bits(2, 0, index) if index is not None else '#b100'
        checks += [f'(= {bits(2, 0, modrm)} #b100)',
                   f'(= {sib[0]} ((_ zero_extend 56) (concat #b00 {sib_index} {base_low})))']
        if index is None:
            checks.append(f'(= {base_low} #b100)')
    else:
        checks += [f'(distinct {base_low} #b100)', f'(= {bits(2, 0, modrm)} {base_low})']
    return f'(and {" ".join(checks)})'


def prove_x64_memory(liracode, nativecode):
    lira, native = lines(liracode), lines(nativecode)
    if any(f'let t{i} : reg = r{reg}' not in lira or f'let r{reg} : reg = {reg}' not in native
           or reg in ARCH_INFO['x64'][0].values() for i, reg in enumerate((10, 11))):
        raise ValueError('x86-64 memory proof requires private r10 and r11 scratch registers')
    scratch = bv64(11)
    portable = register_domain('x64', BASE, DATA)
    for op, (native_op, rex, opcodes) in X64_LIRA.items():
        store = op.startswith('st')
        encoder = Encoder(registers={'t0': bv64(10), 't1': scratch}, materializers=('mov',),
                          mnemonics=(native_op,))
        for helper in ('l.addr tmp:reg, b:reg, o',
                       'l.store op, b:reg, o, s:reg' if store else 'l.load op, d:reg, b:reg, o'):
            encoder.load(lira, helper)
        for helper in ('x.rm w, op, r, b, o', 'x.mem r, b, o', 'x.sib b',
                       'x.sib_rm w, op, r, b, i, s, o', 'x.sib_mod r, b, i, s, o',
                       'lea d:reg, [b:reg + i:reg * s + o]'):
            encoder.load(native, helper)
        encoder.load(lira, signature(op, store))
        encoder.load(native, signature(native_op, store))

        paths = encoder.expand(op, memory_args(store))
        guards = [f'(and true {" ".join(path.guards)})' for path in paths]
        reach = solve('x64', [f'(and {portable} {guard})' for guard in guards])
        if 'unknown' in reach:
            raise ValueError(f'x86-64 {op}: reachability undecided')
        checks, labels, covered = [], [], set()
        for path, guard, status in zip(paths, guards, reach, strict=True):
            if status == 'unsat':
                continue
            words = path.words
            wide = isinstance(words[0], Materialized)
            address_check = 'true'
            if wide:
                loaded, *words = words
                # LEA takes a read of both inputs before changing r11. Its zero offset may also take the SIB
                # form without a displacement (`x.sib_mod` arm 2), one byte shorter.
                lea_nodisp = ('x.sib_mod', 2) in path.chosen
                n = 4 if lea_nodisp else 5
                lea = x64_access(words[:n], 0x48, (0x8d,), scratch, BASE, bv64(0), index=scratch,
                                 nodisp=lea_nodisp)
                address_check = f'(and (= {loaded.dest} {scratch}) (= {loaded.value} {VALUE}) {lea})'
                words = words[n:]
            base, offset = (scratch, bv64(0)) if wide else (BASE, VALUE)
            access = x64_access(words, rex, opcodes, DATA, base, offset, nodisp=('x.mem', 2) in path.chosen)
            # The helper uses the full-width sequence precisely beyond disp32.
            short_range = relative_domain(32, VALUE)
            selection = f'(not {short_range})' if wide else short_range
            correct = f'(and {selection} {address_check} {access} {" ".join(path.checks)})'
            checks.append(f'(and {portable} {guard} (not {correct}))')
            labels.append(path.chosen)
            covered.add((wide, words[-1][0]))
        checks.append(f'(and {portable} (not (or {" ".join(guards)})))')
        labels.append('selector coverage')
        for label, result in zip(labels, solve('x64', checks), strict=True):
            if result != 'unsat':
                raise ValueError(f'x86-64 symbolic memory {op} {label}: {result}')
        if covered != {(False, 1), (False, 4), (True, 1), (True, 4)}:
            raise ValueError(f'x86-64 symbolic memory {op}: missing direct or wide path: {covered}')
        print(f'memory: x64 {op}: direct and full-width addresses, disp8 and disp32 arms proved')


def prove_rv_lea(lira, native):
    for i, reg in enumerate((5, 6)):
        if f'let t{i} : reg = x{reg}' not in lira or f'let x{reg} : reg = {reg}' not in native:
            raise ValueError('RV64 lea scratch register mapping changed')
    encoder = Encoder(registers={'t0': bv64(5), 't1': bv64(6)}, materializers=('li',),
                      layouts=bitfields(native, ('RvU', 'RvI', 'RvR')), pc=PC, materializer_size='init_r6')
    encoder.load(lira, 'lea d:reg, t')
    for rule in ('auipc d:reg, imm', 'addi d:reg, s:reg, v', 'rv.u op, d, imm',
                 'rv.i f3, op, d, s1, imm', 'rv.r f7, f3, op, d, s1, s2'):
        encoder.load(native, rule)
    encoder.load(native, 'add d:reg, a:reg, b:reg', prefix='next ')
    near, far_t1, far_t0 = encoder.expand('lea', (DATA, TARGET))
    # The sum of a signed high field (max 0x7ffff000) and signed low
    # field (max 0x7ff) has an asymmetric inclusive displacement range.
    short_range = f'(and (bvsge {VALUE} {bv64(-0x80000800)}) (bvsle {VALUE} {bv64(0x7ffff7ff)}))'
    registers = f'(and (bvule {DATA} {bv64(31)}) (distinct {DATA} {bv64(0)}))'
    if [width for width, _ in near.words] != [4, 4]:
        raise ValueError('RV64 lea short arm requires AUIPC and ADDI')
    (_, upper), (_, lower) = near.words
    high = sign_extend(32, f'(bvand {upper} {bv64(-4096)})')
    low = f'((_ sign_extend 52) {bits(31, 20, lower)})'
    near_check = (f'(and (= {bits(6, 0, upper)} #b0010111) {reg_field(upper, 7, DATA)} '
                  f'(= (bvand {lower} {bv64(0x707f)}) {bv64(0x13)}) '
                  f'{reg_field(lower, 7, DATA)} {reg_field(lower, 15, DATA)} '
                  f'(= (bvadd {high} {low}) {VALUE}))')
    formulas = queries(near, short_range, near_check, registers, short_range)
    for path, scratch_no in ((far_t1, 6), (far_t0, 5)):
        (first_width, auipc), loaded, (last_width, add) = path.words
        if first_width != 4 or last_width != 4 or not isinstance(loaded, Materialized):
            raise ValueError('RV64 lea wide arm requires AUIPC, li, and ADD')
        scratch = bv64(scratch_no)
        wide_check = (f'(and (= (bvand {auipc} {bv64(~0xf80)}) {bv64(0x17)}) {reg_field(auipc, 7, DATA)} '
                      f'(= {loaded.dest} {scratch}) (= {loaded.value} {VALUE}) (distinct {DATA} {scratch}) '
                      f'(= (bvand {add} {bv64(0xfe00707f)}) {bv64(0x33)}) '
                      f'{reg_field(add, 7, DATA)} {reg_field(add, 15, DATA)} {reg_field(add, 20, scratch)})')
        selection = f'({"distinct" if scratch_no == 6 else "="} {DATA} {bv64(6)})'
        formulas += queries(path, 'true', wide_check, registers, selection)
    check_answers('rv64', ['lea short', 'lea wide via t1', 'lea wide via t0'], formulas, kind='address')
    print('address: rv64 lea short and full-width arms proved at a symbolic PC')


def prove_lea(arch, liracode, nativecode):
    lira, native = lines(liracode), lines(nativecode)
    if arch == 'rv64':
        prove_rv_lea(lira, native)
        return
    encoder = Encoder(pc=PC)
    encoder.load(native, 'lea d:reg, t' if arch == 'x64' else 'adr d:reg, t')
    if arch == 'a64':
        encoder.load(lira, 'lea d:reg, t')
    path, = encoder.expand('lea', (DATA, TARGET))
    if arch == 'x64':
        if [width for width, _ in path.words] != [1, 1, 1, 4]:
            raise ValueError('invalid RIP-relative LEA length')
        (_, rex), (_, opcode), (_, modrm), (_, offset) = path.words
        delta = f'(bvsub {VALUE} {bv64(7)})'
        correct = (f'(and (= {rex} ((_ zero_extend 56) (concat #b01001 {bits(3, 3, DATA)} #b00))) '
                   f'(= {opcode} {bv64(0x8d)}) '
                   f'(= {modrm} ((_ zero_extend 56) (concat #b00 {bits(2, 0, DATA)} #b101))) '
                   f'(= {sign_extend(32, offset)} {delta}))')
        domain = relative_domain(32, delta)
    else:
        (width, word), = path.words
        if width != 4:
            raise ValueError('invalid ADR length')
        offset = f'((_ sign_extend 43) (concat {bits(23, 5, "word")} {bits(30, 29, "word")}))'
        correct = (f'(let ((word {word})) (and (= (bvand word {bv64(0x9f000000)}) {bv64(0x10000000)}) '
                   f'{reg_field("word", 0, DATA)} (= {offset} {VALUE})))')
        domain = relative_domain(21, VALUE)
    check_answers(arch, ['lea'], queries(path, domain, correct, register_domain(arch, DATA)), kind='address')
    print(f'address: {arch} lea fields and out-of-range rejection proved at a symbolic PC')


if __name__ == '__main__':
    lib = Path(ROOT, 'lib')
    for arch, proof in (('rv64', prove_rv_memory), ('a64', prove_a64_memory), ('x64', prove_x64_memory)):
        lira, native = (lib / f'lira-{arch}.fi').read_text(), (lib / f'{arch}.fi').read_text()
        proof(lira, native)
        prove_lea(arch, lira, native)
