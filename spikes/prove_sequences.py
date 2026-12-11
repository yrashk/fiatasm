#!/usr/bin/env python3
"""Equivalence checks for store forwarding and translated flag branches."""
from itertools import islice, product
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from prove import ARCH_INFO, DEFAULT_FIAT, ROOT, assemble_programs, bv64, solve


def difference(pairs):
    return f'(or false {" ".join(f"(distinct {a} {b})" for a, b in pairs if a != b)})'


def check_forward(arch):
    regs, decode, _, sp, _ = ARCH_INFO[arch]
    library = Path(ROOT, 'lib', f'lira-{arch}.fi')
    overlay = Path(ROOT, 'spikes', 'forward.fi')
    adjacent = (f'st [{base} + {off}], {src}\nld {dst}, [{base} + {off}]'
                for base, src, dst, off in product(regs, regs, regs, (0, -1, 40000, 1 << 40)))
    changed = count = 0
    while programs := list(islice(adjacent, 128)):
        cold = assemble_programs(library, programs, DEFAULT_FIAT)
        optimized = assemble_programs(library, programs, DEFAULT_FIAT, overlay=overlay)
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

    # A push inside the old gap could alias the stored address. A label can
    # independently reach the load. Both must preserve the original bytes.
    slot = ARCH_INFO[arch][4]
    barriers = [f'getsp r0\nst [r0 + {-slot}], r1\npush r2\nld r3, [r0 + {-slot}]',
                'st [r0 + 0], r1\nentry:\nld r3, [r0 + 0]']
    cold = assemble_programs(library, barriers, DEFAULT_FIAT)
    optimized = assemble_programs(library, barriers, DEFAULT_FIAT, overlay=overlay)
    assert [raw for raw, _, _ in cold] == [raw for raw, _, _ in optimized], (
        f'{arch}: store forwarding crossed a stack write or label')
    print(f'sequences: {arch}: {count} adjacent store/load pairs proved, stack and label barriers checked', flush=True)


# Native x86 encoding numbers paired with the translator's AArch64 contract.
TRANSLATED_REGS = (
    ('rax', 0, 0), ('rcx', 1, 1), ('rdx', 2, 2), ('rbx', 3, 3),
    ('rsi', 6, 4), ('rdi', 7, 5), ('rbp', 5, 6),
    *((f'r{i}', i, i) for i in range(8, 16)),
)
BRANCHES = 'je jne jl jge jle jg jb jae jbe ja'.split()


def check_translation():
    native = Path(ROOT, 'lib', 'x64.fi')
    translated = Path(ROOT, 'lib', 'x64-on-a64.fi')
    decode_native = ARCH_INFO['x64'][1]
    decode_translated = ARCH_INFO['a64'][1]
    portable = [name for name, _, _ in TRANSLATED_REGS]
    names = {a64: x64 for _, x64, a64 in TRANSLATED_REGS}

    def rename(expr):
        return re.sub(r'\binit_r(\d+)\b', lambda m: f'init_r{names[int(m[1])]}', expr)

    families = [('cmp', lhs, rhs, branch, '') for lhs, rhs, branch in product(portable, portable, BRANCHES)]
    families += [('test', lhs, rhs, branch, '\nmov r14, [r15 + 40000]')
                 for lhs, rhs, branch in product(portable, portable, ('je', 'jne'))]
    families += [('cmp', lhs, '0', 'je', '') for lhs in portable]
    count = 0

    def check_batch(programs, target=None):
        x64 = assemble_programs(native, programs, DEFAULT_FIAT)
        a64 = assemble_programs(translated, programs, DEFAULT_FIAT)
        formulas = []
        for (x, _, _), (a, _, _) in zip(x64, a64):
            before = decode_native(x, len(x))
            after = decode_translated(a, len(a))
            pairs = [(before.r(xreg), rename(after.r(areg))) for _, xreg, areg in TRANSLATED_REGS]
            pairs.append((before.mem, rename(after.mem)))
            # Each architecture has its own fallthrough address.
            if target is not None:
                pairs.append((f'(= {before.cond_pc} {bv64(target)})', rename(f'(= {after.cond_pc} {bv64(target)})')))
            pairs.append((f'(= {before.cond_pc} {bv64(len(x))})', rename(f'(= {after.cond_pc} {bv64(len(a))})')))
            formulas.append(difference(pairs))
        for program, result in zip(programs, solve('x64', formulas)):
            assert result == 'unsat', f'translation {result}: {program}'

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
        programs = [f'{body} proof{i} + ({target})' for i, body in enumerate(zero_branches)]
        check_batch(programs, target=target)
        count += len(programs)

    for invalid in ('test rax, rbx\njl 128', 'cmp rax, rbx\nmerge:\nje 128',
                    'add rax, rbx\nmov rax, 7\nje 128'):
        try:
            assemble_programs(translated, [invalid], DEFAULT_FIAT)
        except ValueError as err:
            assert 'assert failed' in str(err), err
        else:
            raise AssertionError(f'translator accepted missing flag evidence: {invalid}')
    print(f'sequences: x64-on-a64: {count} comparison and result branch cases proved, three ghost refusals checked', flush=True)

    # Old guards accepted these offsets while selecting a scaled field too
    # small for the address. Some stores even became loads.
    narrow = [f'mov {form.format(base=base, offset=offset)}'
              for base, offset, form in product(
                  portable, (-40000, -257, -256, -1, 0, 1, 128, 4096, 8192, 16384),
                  ('eax, [{base} + {offset}]', '[{base} + {offset}], r15d',
                   '[{base} + {offset}], ax', '[{base} + {offset}], sil'))]
    cases = iter(narrow)
    while batch := list(islice(cases, 128)):
        check_batch(batch)
    print(f'sequences: x64-on-a64: {len(narrow)} narrow memory cases proved', flush=True)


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
    for arch in ARCH_INFO:
        check_forward(arch)
    check_translation()
    check_branch_rejections('rv64', ('jeq r0, 0', 'jmp 1048576', 'jmp 3', 'jeq r0, r1, 3'))
    check_branch_rejections('a64', ('jmp 1', 'call 2', 'jeq r0, r1, 3', 'jeq r0, r1, 2097153'))
    check_branch_rejections('a64', ('cbz x0, 2', 'cbnz x0, 1048576'), library='a64.fi')
