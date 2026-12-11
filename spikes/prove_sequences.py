#!/usr/bin/env python3
"""Equivalence checks for store forwarding and translated flag branches."""
from itertools import islice, product
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from prove import ARCH_INFO, DEFAULT_FIAT, ROOT, assemble_programs, bv64, load_le, solve, store_le
from prove_immediates import condition, lines

FORWARD_OVERLAY = Path(ROOT, 'spikes', 'forward.fi')
FORWARD_OFFSETS = (0, -1, 40000, 1 << 40)


def difference(pairs):
    return f'(or false {" ".join(f"(distinct {a} {b})" for a, b in pairs if a != b)})'


def prove_forward_offset():
    """Compose the adjacent Lira shape with symbolic load/store operands."""
    source = [line for line in lines(FORWARD_OVERLAY.read_text()) if not line.startswith('@')]
    shape = source[:source.index('end') + 1]
    if shape[:4] != ['rule', 'st [b:reg + o], s:reg', 'ld d:reg, [b + o]', '=>']:
        raise ValueError('store-forwarding shape must match adjacent accesses with the same base and offset')
    store, move, end = shape[4:]
    write = re.fullmatch(r'st \[([bsd]) \+ o\], ([bsd])', store)
    copy = re.fullmatch(r'mov d, ([bsd])', move)
    if not write or not copy or end != 'end':
        raise ValueError('unsupported store-forwarding rewrite')

    # All inputs are read before the final write to d. Independent values
    # cover all alias patterns, which also have assembled cases below.
    initial = dict(b='init_r1', s='init_r2', d='init_r3')
    address = '(bvadd init_r1 init_r0)'
    expected_mem = store_le('init_mem', address, initial['s'], 8)
    expected_value = load_le(expected_mem, address, 8)
    rewrite_address = f'(bvadd {initial[write[1]]} init_r0)'
    rewrite_mem = store_le('init_mem', rewrite_address, initial[write[2]], 8)
    counterexample = difference(((expected_mem, rewrite_mem), (expected_value, initial[copy[1]])))
    result, = solve('x64', [counterexample])
    if result != 'unsat':
        raise AssertionError(f'store forwarding with symbolic offset: {result}')
    print('sequences: adjacent store forwarding proved over all 64-bit offsets', flush=True)


def check_forward(arch):
    regs, decode, _, sp, _ = ARCH_INFO[arch]
    library = Path(ROOT, 'lib', f'lira-{arch}.fi')
    adjacent = (f'st [{base} + {off}], {src}\nld {dst}, [{base} + {off}]'
                for base, src, dst, off in product(regs, regs, regs, FORWARD_OFFSETS))
    changed = count = 0
    while programs := list(islice(adjacent, 128)):
        cold = assemble_programs(library, programs, DEFAULT_FIAT)
        optimized = assemble_programs(library, programs, DEFAULT_FIAT, overlay=FORWARD_OVERLAY)
        formulas = []
        for (raw, _, _), (rewrite, _, _) in zip(cold, optimized):
            changed += raw != rewrite
            lhs = decode(raw, len(raw))
            rhs = decode(rewrite, len(rewrite))
            comparisons = [(lhs.r(reg), rhs.r(reg)) for reg in (*regs.values(), sp)]
            formulas.append(difference([*comparisons, (lhs.mem, rhs.mem)]))
        for program, result in zip(programs, solve(arch, formulas)):
            assert result == 'unsat', f'{arch} store forwarding {result}: {program}'
            count += 1
    assert changed == count, f'{arch}: store forwarding failed to apply to {count - changed} pairs'

    # A push can alias the stored address. A label can independently reach
    # the load. A mismatch in the base, offset or width also blocks folding.
    slot = ARCH_INFO[arch][4]
    barriers = [f'getsp r0\nst [r0 + {-slot}], r1\npush r2\nld r3, [r0 + {-slot}]',
                'st [r0 + 0], r1\nentry:\nld r3, [r0 + 0]',
                'st [r0 + 0], r1\nld r3, [r2 + 0]',
                'st [r0 + 0], r1\nld r3, [r0 + 1]',
                'st [r0 + 0], r1\nld4 r3, [r0 + 0]',
                'st1 [r0 + 0], r1\nld r3, [r0 + 0]',
                'st [r0 + $], r1\nld r3, [r0 + $]']
    cold = assemble_programs(library, barriers, DEFAULT_FIAT)
    optimized = assemble_programs(library, barriers, DEFAULT_FIAT, overlay=FORWARD_OVERLAY)
    assert [raw for raw, _, _ in cold] == [raw for raw, _, _ in optimized], (
        f'{arch}: store forwarding crossed a barrier or ignored an address or width mismatch')
    print(f'sequences: {arch}: {count} adjacent store/load pairs proved, {len(barriers)} refusal cases checked', flush=True)


def forwarding_aliases():
    """Enumerate the equality partitions of b, s, q, p, d."""
    partitions = [(0,)]
    for _ in range(4):
        partitions = [(*ids, reg) for ids in partitions for reg in range(max(ids) + 2)]
    return partitions


def prove_forward_move_offset():
    """Check the actual guard and rewrite for all aliases and 64-bit offsets."""
    source = [line for line in lines(FORWARD_OVERLAY.read_text()) if not line.startswith('@')]
    shape = source[source.index('end') + 1:]
    if shape[:4] != ['rule', 'st [b:reg + o], s:reg', 'mov q:reg, p:reg', 'ld d:reg, [b + o]']:
        raise ValueError('expected same-address forwarding across one explicit register move')
    guard, store, move, replacement, end = shape[4:]
    copy = re.fullmatch(r'mov d, ([bsqpd])', replacement)
    if (guard != '=>' and not guard.startswith('=> if ')) or (store, move, end) != (
            'st [b + o], s', 'mov q, p', 'end') or not copy:
        raise ValueError('unsupported store/move/load rewrite')

    guard = guard.removeprefix('=> if ') if guard != '=>' else ''
    aliases = forwarding_aliases()
    formulas = []
    for ids in aliases:
        registers = dict(zip('bsqpd', ids, strict=True))
        initial = {name: f'init_r{reg}' for name, reg in registers.items()}
        before = f'(bvadd {initial["b"]} init_r5)'
        memory = store_le('init_mem', before, initial['s'], 8)
        after = {name: initial['p'] if reg == registers['q'] else initial[name]
                 for name, reg in registers.items()}
        load = load_le(memory, f'(bvadd {after["b"]} init_r5)', 8)
        guard_formula = condition(guard, {name: bv64(reg) for name, reg in registers.items()})
        formulas.append(f'(and {guard_formula} (distinct {load} {after[copy[1]]}))')
    for ids, result in zip(aliases, solve('x64', formulas), strict=True):
        if result != 'unsat':
            raise AssertionError(f'store forwarding across mov for b,s,q,p,d={ids}: {result}')
    print(f'sequences: store forwarding across mov proved over all 64-bit offsets and {len(aliases)} alias patterns',
          flush=True)


def check_forward_move(arch):
    regs, decode, _, sp, _ = ARCH_INFO[arch]
    library = Path(ROOT, 'lib', f'lira-{arch}.fi')
    representatives = ('r6', 'r0', 'r1', 'r2', 'r3')
    folded, refusals = [], []
    for ids, off in product(forwarding_aliases(), FORWARD_OFFSETS):
        base, src, written, read, dst = (representatives[reg] for reg in ids)
        prefix = f'st [{base} + {off}], {src}\nmov {written}, {read}\n'
        program = prefix + f'ld {dst}, [{base} + {off}]'
        if written in (base, src):
            refusals.append(program)
        else:
            folded.append((program, prefix + f'mov {dst}, {src}'))

    programs, replacements = zip(*folded)
    cold = assemble_programs(library, programs, DEFAULT_FIAT)
    optimized = assemble_programs(library, programs, DEFAULT_FIAT, overlay=FORWARD_OVERLAY)
    expected = assemble_programs(library, replacements, DEFAULT_FIAT)
    formulas = []
    for program, (raw, _, _), (rewrite, _, _), (want, _, _) in zip(programs, cold, optimized, expected, strict=True):
        assert raw != rewrite and rewrite == want, f'{arch}: unexpected forwarding output: {program}'
        lhs, rhs = decode(raw, len(raw)), decode(rewrite, len(rewrite))
        comparisons = [(lhs.r(reg), rhs.r(reg)) for reg in (*regs.values(), sp)]
        formulas.append(difference([*comparisons, (lhs.mem, rhs.mem)]))
    for program, result in zip(programs, solve(arch, formulas), strict=True):
        assert result == 'unsat', f'{arch} store forwarding across mov {result}: {program}'

    prefix = 'st [r0 + 0], r1\nmov r2, r3\n'
    refusals += [prefix + load for load in ('ld r3, [r0 + 1]', 'ld r3, [r2 + 0]', 'ld4 r3, [r0 + 0]',
                                             'load_entry:\nld r3, [r0 + 0]')]
    refusals += [
        'st1 [r0 + 0], r1\nmov r2, r3\nld r3, [r0 + 0]',
        'st [r0 + 0], r1\nmove_entry:\nmov r2, r3\nld r3, [r0 + 0]',
        'st [r0 + 0], r1\nadd r2, r3\nld r3, [r0 + 0]',
        'st [r0 + ($ + 0)], r1\nmov r2, r3\nld r3, [r0 + ($ + 0)]',
        'let forward.base : reg = r0\nst [r0 + 0], r1\nmov forward.base, r3\nld r3, [r0 + 0]',
        'let forward.src : reg = r1\nst [r0 + 0], r1\nmov forward.src, r3\nld r3, [r0 + 0]',
    ]
    cold = assemble_programs(library, refusals, DEFAULT_FIAT)
    optimized = assemble_programs(library, refusals, DEFAULT_FIAT, overlay=FORWARD_OVERLAY)
    for program, (raw, _, _), (rewrite, _, _) in zip(refusals, cold, optimized, strict=True):
        assert raw == rewrite, f'{arch}: unsafe forwarding across mov: {program}'
    print(f'sequences: {arch}: {len(folded)} store/move/load folds proved, {len(refusals)} refusal cases checked',
          flush=True)


# Native x86 encoding numbers paired with the translator's AArch64 contract.
TRANSLATED_REGS = (
    ('rax', 0, 0), ('rcx', 1, 1), ('rdx', 2, 2), ('rbx', 3, 3),
    ('rsi', 6, 4), ('rdi', 7, 5), ('rbp', 5, 6),
    *((f'r{i}', i, i) for i in range(8, 16)),
)
BRANCHES = 'je jne jl jge jle jg jb jae jbe ja'.split()
NARROW_REGS = (
    'al cl dl bl sil dil'.split(),
    'ax cx dx bx si di'.split(),
    'eax ecx edx ebx esi edi ebp'.split() + [f'r{i}d' for i in range(8, 16)],
)


def check_wide_immediate_operands(native, translated):
    forms = 0
    for library, op, imm in product((native, translated), ('add', 'sub', 'cmp'), (-(1 << 31) - 1, 1 << 31)):
        for prefix, dest in (('', 'r11'), ('let alias : reg = r11\n', 'alias')):
            program = f'{prefix}{op} {dest}, {imm}'
            try:
                assemble_programs(library, [program], DEFAULT_FIAT)
            except ValueError as error:
                assert 'assert failed' in str(error), error
            else:
                raise AssertionError(f'{library.name} accepted a wide immediate with reserved scratch: {program}')
            forms += 1

    # The value is initially unknown. With the imm8 layout the value is out of
    # range, but the imm32 layout moves the forward label back into range.
    settled, _, _ = assemble_programs(native, [
        'let value = 2147483653 - bound\nadd r11, value\nbound:',
    ], DEFAULT_FIAT)[0]
    assert settled == bytes.fromhex('49 81 c3 fe ff ff 7f'), settled.hex()
    print(f'sequences: x64 immediate scratch: {forms} refusals checked and the forward signed-32 boundary assembles',
          flush=True)


def check_translation():
    native = Path(ROOT, 'lib', 'x64.fi')
    translated = Path(ROOT, 'lib', 'x64-on-a64.fi')
    check_wide_immediate_operands(native, translated)
    decode_native = ARCH_INFO['x64'][1]
    decode_translated = ARCH_INFO['a64'][1]
    portable = [name for name, _, _ in TRANSLATED_REGS]
    names = {a64: x64 for _, x64, a64 in TRANSLATED_REGS}
    native_sp, translated_sp = ARCH_INFO['x64'][3], ARCH_INFO['a64'][3]
    names[translated_sp] = native_sp

    def rename(expr):
        return re.sub(r'\binit_r(\d+)\b', lambda m: f'init_r{names[int(m[1])]}', expr)

    families = [('cmp', lhs, rhs, branch, '') for lhs, rhs, branch in product(portable, portable, BRANCHES)]
    families += [('test', lhs, rhs, branch, '\nmov r14, [r15 + 40000]')
                 for lhs, rhs, branch in product(portable, portable, ('je', 'jne'))]
    families += [('cmp', lhs, '0', 'je', '') for lhs in portable]
    count = 0

    def check_batch(programs, target=None, immediates=None):
        x64 = assemble_programs(native, programs, DEFAULT_FIAT)
        a64 = assemble_programs(translated, programs, DEFAULT_FIAT)
        if immediates is None:
            immediates = [None] * len(programs)
        formulas = []
        for (x, _, _), (a, _, _), imm in zip(x64, a64, immediates, strict=True):
            before = decode_native(x, len(x))
            after = decode_translated(a, len(a))
            wide = imm is not None and not -(1 << 31) <= imm < (1 << 31)
            pairs = [(before.r(xreg), rename(after.r(areg))) for areg, xreg in names.items()
                     if xreg != 11 or not wide]
            if wide:
                # x.imm leaves its materialized value in r11. The translation
                # uses AArch64 scratch and preserves the mapped x86 register.
                pairs += [(before.r(11), bv64(imm)), (rename(after.r(11)), 'init_r11')]
            pairs.append((before.mem, rename(after.mem)))
            # Each architecture has its own fallthrough address.
            if target is not None:
                pairs.append((f'(= {before.cond_pc} {bv64(target)})', rename(f'(= {after.cond_pc} {bv64(target)})')))
            pairs.append((f'(= {before.cond_pc} {bv64(len(x))})', rename(f'(= {after.cond_pc} {bv64(len(a))})')))
            formulas.append(difference(pairs))
        for program, result in zip(programs, solve('x64', formulas)):
            assert result == 'unsat', f'translation {result}: {program}'

    def check_branches(statements, target):
        cases = iter(statements)
        total = 0
        while batch := list(islice(cases, 128)):
            programs = [f'{body} proof{i} + ({target})' for i, body in enumerate(batch)]
            check_batch(programs, target=target)
            total += len(programs)
        return total

    cases = iter(families)
    while batch := list(islice(cases, 128)):
        programs = [f'{op} {lhs}, {rhs}{gap}\n{branch} proof{i} + 128'
                    for i, (op, lhs, rhs, branch, gap) in enumerate(batch)]
        check_batch(programs, target=128)
        count += len(programs)

    zero_branches = [f'{op} {lhs}, {rhs}{gap}\n{branch}' for op, lhs, rhs, branch, gap in (
        ('cmp', 'rax', '0', 'je', ''), ('cmp', 'r14', '0', 'jne', ''),
        ('add', 'r15', 'rax', 'je', '\nmov rax, 1'), ('sub', 'rdi', 'rsi', 'jne', ''),
        ('and', 'r8', 'rbp', 'je', ''), ('or', 'r14', 'r14', 'jne', ''), ('xor', 'rbx', 'rbx', 'je', ''),
    )]
    for target in (-2097152, 128, 2097152):
        count += check_branches(zero_branches, target)

    for invalid in ('test rax, rbx\njl 128', 'cmp rax, rbx\nmerge:\nje 128',
                    'add rax, rbx\nmov rax, 7\nje 128'):
        try:
            assemble_programs(translated, [invalid], DEFAULT_FIAT)
        except ValueError as err:
            assert 'assert failed' in str(err), err
        else:
            raise AssertionError(f'translator accepted missing flag evidence: {invalid}')
    print(f'sequences: x64-on-a64: {count} comparison and result branch cases proved, three ghost refusals checked', flush=True)

    immediates = (-(1 << 40), -(1 << 31) - 1, -(1 << 31), -129, -128, -1, 0, 1,
                  127, 128, 4095, 4096, (1 << 31) - 1, 1 << 31, 1 << 40)
    for op, branches in (('add', ('je', 'jne')), ('sub', ('je', 'jne')), ('cmp', BRANCHES)):
        cases = ((reg, imm, branch) for reg, imm, branch in product(portable, immediates, branches)
                 if reg != 'r11' or -(1 << 31) <= imm < (1 << 31))
        count = 0
        while batch := list(islice(cases, 128)):
            programs = [f'{op} {reg}, {imm}\n{branch} proof{i} + 128'
                        for i, (reg, imm, branch) in enumerate(batch)]
            check_batch(programs, 128, [imm for _, imm, _ in batch])
            count += len(batch)
        print(f'sequences: x64-on-a64: {count} immediate {op.upper()} branch cases proved', flush=True)

    rejected_moves = ('mov eax, rbx', 'mov rax, ebx', 'mov ax, rax', 'mov al, rax', 'mov sil, edi',
                      'mov eax, -2147483649', 'mov eax, 0x100000000')
    for program, library in product(rejected_moves, (native, translated)):
        try:
            assemble_programs(library, [program], DEFAULT_FIAT)
        except ValueError as error:
            assert 'assert failed' in str(error) or 'does not fit 4 bytes' in str(error), error
        else:
            raise AssertionError(f'{library.name} accepted invalid MOV: {program}')

    gpr32 = NARROW_REGS[-1]
    register_moves = [f'mov {dst}, {src}' for dst, src in product(gpr32, repeat=2)]
    immediate_moves = [f'mov {dst}, {value}' for dst, value in product(
        gpr32, (-(1 << 31), -1, 0, 0xffff, 0x10000, 0xffffffff),
    )]
    moves = iter(register_moves + immediate_moves)
    while batch := list(islice(moves, 128)):
        check_batch(batch)
    print(f'sequences: x64-on-a64: {len(register_moves) + len(immediate_moves)} 32-bit MOV cases proved, '
          f'{len(rejected_moves)} operand refusals checked', flush=True)

    eq_ne = ('je', 'jne')
    arith32 = [f'{op} {dst}, {src}{gap}\n{jump}'
               for op, dst, src, jump in product(('add', 'sub'), gpr32, gpr32, eq_ne)
               for gap in ('', '\nmov r15, 7' if dst != 'r15d' else '\nmov r14, 7')]
    far32 = [f'{op} {dst}, {src}\n{jump}'
             for op, (dst, src), jump in product(('add', 'sub'),
                                                 (('eax', 'ebx'), ('r14d', 'r15d'), ('edx', 'edx')), eq_ne)]
    count = check_branches(arith32, 128)
    for target in (-2097152, 2097152):
        count += check_branches(far32, target)
    neg = [f'neg {reg}\n{jump}' for reg, jump in product(portable, eq_ne)]
    neg_count = check_branches(neg, 128)
    print(f'sequences: x64-on-a64: {count} 32-bit ADD/SUB and {neg_count} NEG branch cases proved', flush=True)

    shift_ops = ('shl', 'shr', 'sar')
    shifts = (f'cmp r14, r15\n{op} rax, {n}\n{jump}'
              for op, n, jump in product(shift_ops, range(-128, 256), eq_ne))
    shift_count = check_branches(shifts, 128)
    counts = (0, 1, 31, 32, 63, 64, 65, 255)
    register_shifts = (f'cmp r14, r15\n{op} {reg}, {n}\n{jump}'
                       for op, reg, n, jump in product(shift_ops, portable[1:], counts, eq_ne))
    shift_count += check_branches(register_shifts, 128)
    zero_counts = range(-128, 256, 64)
    preserved = [f'{op} rax, rbx\n{shift} rax, {n}\n{jump}'
                 for op, branches in (('cmp', ('jl', 'jae')), ('add', eq_ne))
                 for shift, n, jump in product(shift_ops, zero_counts, branches)]
    shift_count += check_branches(preserved, 128)
    print(f'sequences: x64-on-a64: {shift_count} immediate-shift branch cases proved', flush=True)

    unsafe_branches = (
        'add eax, ebx\nmov rax, 7\nje 128',
        'sub eax, ebx\nmov ax, [rdi + 0]\njne 128',
        'add r8d, r9d\nmov r8d, 7\nje 128',
        'add eax, ebx\njg 128',
        'sub eax, ebx\njae 128',
        'shl rax, 1\nmov eax, 0\nje 128',
        'sar rax, 32\njl 128',
        'shl rax, cl', 'shr rax, -129', 'sar rax, 256',
    )
    for program in unsafe_branches:
        try:
            assemble_programs(translated, [program], DEFAULT_FIAT)
        except ValueError as error:
            assert 'assert failed' in str(error), error
        else:
            raise AssertionError(f'translator accepted unsupported flags or count: {program}')
    print(f'sequences: x64-on-a64: {len(unsafe_branches)} arithmetic and shift refusals checked', flush=True)

    # Enumerate aliasing pairs at representative offsets and sample both
    # sides of the scaled, unscaled and sign-extended displacement bounds.
    address_pairs = [pair for regs in NARROW_REGS for pair in product(regs, portable, (0, -1, 40000))]
    bounds = (-(1 << 31), -40000, -257, -256, 1, 127, 128, 255, 256,
              4095, 4096, 8190, 8192, 16380, 16384, (1 << 31) - 1)
    address_pairs += list(product(('al', 'sil', 'ax', 'eax', 'r15d'), portable, bounds))
    narrow = [f'mov {operands}' for reg, base, offset in address_pairs
              for operands in (f'{reg}, [{base} + {offset}]', f'[{base} + {offset}], {reg}')]
    cases = iter(dict.fromkeys(narrow))
    count = 0
    while batch := list(islice(cases, 128)):
        check_batch(batch)
        count += len(batch)
    print(f'sequences: x64-on-a64: {count} narrow memory cases proved', flush=True)


def check_branch_rejections(arch, programs, library=None):
    library = Path(ROOT, 'lib', library or f'lira-{arch}.fi')
    for program in programs:
        try:
            assemble_programs(library, [program], DEFAULT_FIAT)
        except ValueError as err:
            assert 'assert failed' in str(err), err
        else:
            raise AssertionError(f'{arch} accepted invalid branch: {program}')
    print(f'sequences: {arch}: invalid branch operands rejected', flush=True)


if __name__ == '__main__':
    prove_forward_offset()
    prove_forward_move_offset()
    for arch in ARCH_INFO:
        check_forward(arch)
        check_forward_move(arch)
    check_translation()
    check_branch_rejections('rv64', ('jeq r0, 0', 'jmp 1048576', 'jmp 3', 'jeq r0, r1, 3'))
    check_branch_rejections('a64', ('jmp 1', 'call 2', 'jeq r0, r1, 3', 'jeq r0, r1, 2097153'))
    check_branch_rejections('a64', ('cbz x0, 2', 'cbnz x0, 1048576'), library='a64.fi')
