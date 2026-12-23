#!/usr/bin/env python3
"""Prove translated stack swaps and compose the emitted direct-call blocks."""
from itertools import product
from pathlib import Path

from prove_branches import PC, TARGET, a64_word, check_answers, queries, relative_domain
from prove_immediates import Encoder, VALUE, lines, read_library, rule_body
from prove_sequences import TRANSLATED_REGS, difference
from prove import ARCH_INFO, DEFAULT_FIAT, LINK, ROOT, assemble_programs, bv64, call_boundary, solve, store_le

LIBRARIES = {'x64': 'x64.fi', 'a64': 'x64-on-a64.fi'}
NESTED_BLOCKS = {
    'entry': 'call {outer}',
    'continuation': 'jmp {done}',
    'outer': 'push rax\ncall {leaf}',
    'outer_resume': 'pop rax\nadd rax, rbx\nret',
    'leaf': 'mov rbx, 4\nret',
    'done': '',
}
NESTED_LAYOUTS = (
    ('entry', 'continuation', 'outer', 'outer_resume', 'leaf', 'done'),
    ('leaf', 'outer', 'outer_resume', 'entry', 'continuation', 'done'),
)


def register_map(arch):
    return {name: x64 if arch == 'x64' else a64 for name, x64, a64 in TRANSLATED_REGS}


def initial_stack(arch, slots=0):
    _, _, _, sp, slot_size = ARCH_INFO[arch]
    start = f'init_r{sp}'
    return f'(bvsub {start} {bv64(slots * slot_size)})' if slots else start


def stack_writes(arch, values):
    memory = 'init_mem'
    for depth, value in enumerate(values, 1):
        memory = store_le(memory, initial_stack(arch, depth), value, 8)
    return memory


def check_stack_swaps(arch, library):
    regmap = register_map(arch)
    _, decode, nregs, _, _ = ARCH_INFO[arch]
    pairs = list(product(regmap, repeat=2))
    programs = [f'push {a}\npush {b}\npop {a}\npop {b}' for a, b in pairs]
    initial = {reg: f'init_r{reg}' for reg in range(nregs)}
    formulas = []
    for (a, b), (code, origin, _) in zip(pairs, assemble_programs(library, programs, DEFAULT_FIAT), strict=True):
        end = origin + len(code)
        state = decode(code, end, origin)
        ra, rb = regmap[a], regmap[b]
        first, second = initial[ra], initial[rb]
        expected = initial | {ra: second, rb: first}
        checks = [(state.r(reg), value) for reg, value in expected.items()]
        checks += [(state.mem, stack_writes(arch, (first, second))), (state.cond_pc, bv64(end))]
        formulas.append(difference(checks))
    for pair, result in zip(pairs, solve(arch, formulas), strict=True):
        if result != 'unsat':
            raise AssertionError(f'{arch} balanced push/pop {pair}: {result}')
    print(f'stack: {arch}: {len(pairs)} balanced register pairs proved with exact private-slot writes', flush=True)


def check_stack_flags(arch, library):
    regs = register_map(arch)
    _, decode, nregs, _, _ = ARCH_INFO[arch]
    a, b = f'init_r{regs["rax"]}', f'init_r{regs["rbx"]}'
    result = f'(bvadd {a} {b})'
    cases = (
        ('cmp rax, rbx', 'jl', a, f'(bvslt {a} {b})'),
        ('add rax, rbx', 'je', result, f'(= {result} {bv64(0)})'),
    )
    programs = [f'{op}\npush rax\npop rcx\n{branch} proof{i} + 128'
                for i, (op, branch, _, _) in enumerate(cases)]
    formulas = []
    emitted = assemble_programs(library, programs, DEFAULT_FIAT)
    for (_, _, value, predicate), (code, origin, _) in zip(cases, emitted, strict=True):
        end = origin + len(code)
        state = decode(code, end, origin)
        pc = f'(ite {predicate} {bv64(origin + 128)} {bv64(end)})'
        expected = {reg: f'init_r{reg}' for reg in range(nregs)} | {regs['rax']: value, regs['rcx']: value}
        checks = [(state.r(reg), contents) for reg, contents in expected.items()]
        checks += [(state.cond_pc, pc), (state.mem, stack_writes(arch, (value,)))]
        formulas.append(difference(checks))
    for program, result in zip(programs, solve(arch, formulas), strict=True):
        if result != 'unsat':
            raise AssertionError(f'{arch} stack flag preservation ({result}): {program}')
    print(f'stack: {arch}: {len(cases)} branch proofs with live flags through balanced stack operations', flush=True)


def prove_call_wrapper(translator, native):
    native = lines(read_library(native))
    if 'let x30 : reg = 30' not in native:
        raise ValueError('translated call proof requires the architectural x30 link register')
    body = rule_body(lines(translator.read_text()), 'call t')
    if body[-1] != 'x.clobber_flags':
        raise ValueError('translated call must finish by forgetting flag claims')
    # Discard the compile-time flag effect here. Assembly refusal cases
    # independently check that a caller cannot reuse those claims.
    encoder = Encoder(pc=PC, registers={'x30': bv64(30)})
    encoder.load(['rule call t', *body[:-1], 'end'], 'call t')
    encoder.load(native, 'push r:reg', prefix='next ')
    encoder.load(native, 'pop r:reg', prefix='next ')
    encoder.load(native, 'bl t')
    path, = encoder.expand('call', (TARGET,))
    if [width for width, _ in path.words] != [4, 4, 4]:
        raise ValueError('translated call must contain three instruction words')
    (_, saved), (_, branch), (_, restored) = path.words
    delta = f'(bvsub {VALUE} {bv64(4)})'
    target = a64_word(branch, 0x94000000, delta, 25, 0)
    correct = f'(and (= {saved} {bv64(0xf81f0ffe)}) {target} (= {restored} {bv64(0xf84107fe)}))'
    check_answers('a64', ['call wrapper'], queries(path, relative_domain(28, delta, 4), correct, 'true'), kind='stack')
    print('stack: a64: translated call saves and restores LR for every encodable target', flush=True)


def assemble_nested(arch, layout, fiat, base):
    library = Path(ROOT, 'lib', LIBRARIES[arch])
    labels = {name: f'proof{i}' for i, name in enumerate(layout)}
    programs = [NESTED_BLOCKS[name].format_map(labels) for name in layout]
    compiled = assemble_programs(library, programs, fiat)
    return {name: (base + origin, code) for name, (code, origin, _) in zip(layout, compiled, strict=True)}


def nested_checks(arch, blocks):
    """Follow each emitted edge and carry the decoded machine state to its successor."""
    _, decode, nregs, sp, _ = ARCH_INFO[arch]
    link = LINK.get(arch)
    stride = 1 if arch == 'x64' else 4
    caller_start, caller_code = blocks['entry']
    outer_start, outer_code = blocks['outer']
    caller_size, first_state = call_boundary(decode, caller_code, caller_start, stride)
    outer_size, _ = call_boundary(decode, outer_code, outer_start, stride)
    caller_return, inner_return = caller_start + caller_size, outer_start + outer_size

    checks = [('outer entry', difference(((first_state.cond_pc, bv64(outer_start)),
                                          (first_state.r(sp), initial_stack(arch, 1)))))]
    state = first_state

    def follow(label, start, code, target, depth):
        nonlocal state
        state = decode(code, start + len(code), start, state=state)
        checks.append((label, difference(((state.cond_pc, bv64(target)),
                                          (state.r(sp), initial_stack(arch, depth))))))

    continuation, jump = blocks['continuation']
    resume, outer_return = blocks['outer_resume']
    leaf, leaf_return = blocks['leaf']
    done, _ = blocks['done']
    follow('leaf entry', outer_start, outer_code[:outer_size], leaf, 3)
    follow('leaf return', leaf, leaf_return, inner_return, 2 if link is None else 3)
    follow('outer link restore', inner_return, outer_code[outer_size:], resume, 2)
    follow('outer return', resume, outer_return, caller_return, 0 if link is None else 1)
    follow('caller link restore', caller_return, caller_code[caller_size:], continuation, 0)
    follow('caller continuation', continuation, jump, done, 0)

    regs = register_map(arch)
    initial_rax = f'init_r{regs["rax"]}'
    expected = {reg: f'init_r{reg}' for reg in range(nregs)}
    expected[regs['rax']] = f'(bvadd {initial_rax} {bv64(4)})'
    expected[regs['rbx']] = bv64(4)
    # x86 CALL saves the new return PC on its stack. The AArch64 wrapper
    # spills the incoming LR and BL writes the new return PC into LR.
    saved_links = (bv64(caller_return), bv64(inner_return)) if link is None else (f'init_r{link}', bv64(caller_return))
    memory = stack_writes(arch, (saved_links[0], initial_rax, saved_links[1]))
    effects = [(state.r(reg), value) for reg, value in expected.items()] + [(state.mem, memory)]
    checks.append(('registers and stack writes at exit', difference(effects)))
    return checks, state


def prove_nested(arch, base=0x400000):
    for layout in NESTED_LAYOUTS:
        blocks = assemble_nested(arch, layout, DEFAULT_FIAT, base)
        checks, _ = nested_checks(arch, blocks)
        answers = solve(arch, [formula for _, formula in checks])
        for (label, _), result in zip(checks, answers, strict=True):
            if result != 'unsat':
                raise AssertionError(f'{arch} nested layout beginning at {layout[0]}, {label}: {result}')
    print(f'stack: {arch}: {len(NESTED_LAYOUTS)} nested call layouts proved over symbolic inputs', flush=True)


def check_stack_flag_refusals(library):
    programs = (
        'add rax, rbx\npush rbx\npop rax\nje 128',
        'cmp rax, rbx\ncall leaf\nje 128\nleaf:\nret',
    )
    for program in programs:
        try:
            assemble_programs(library, [program], DEFAULT_FIAT)
        except ValueError as error:
            assert 'assert failed' in str(error), error
        else:
            raise AssertionError(f'translated branch accepted a stale flag claim: {program}')
    print(f'stack: a64: {len(programs)} flag refusals checked after pop and call', flush=True)


if __name__ == '__main__':
    for arch, name in LIBRARIES.items():
        library = Path(ROOT, 'lib', name)
        check_stack_swaps(arch, library)
        check_stack_flags(arch, library)
        prove_nested(arch)
    translator = Path(ROOT, 'lib', LIBRARIES['a64'])
    prove_call_wrapper(translator, translator.with_name('a64.fi'))
    check_stack_flag_refusals(translator)
