#!/usr/bin/env python3
"""Check the device ABI and prove table address encodings for symbolic indices."""
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from prove import ARCH_INFO, DEFAULT_FIAT, LINK, ROOT, assemble_programs
from prove import bv64, load_le, solve, state_mismatch, store_le
from prove_immediates import Encoder, Materialized, VALUE, lines, rule_body, sign_extend
from prove_memory import a64_access, a64_address, rv_access, rv_address, x64_access
from prove_rv_literals import bitfields

DEVICE_SLOTS = range(9)
MAX_SLOT = (1 << 61) - 1
BOUNDARY_SLOTS = (15, 16, 31, 32, 255, 256, 4095, 4096, 0xfffffff, 0x10000000, 1 << 40, 1 << 60, MAX_SLOT)
OFFSET = f'(bvshl {VALUE} {bv64(3)})'
DOMAIN = f'(bvule {VALUE} {bv64(MAX_SLOT)})'
DEVICE_REGS = {
    'x64': {'ctx': ('r15', 15), 't1': ('r11', 11)},
    'a64': {'ctx': ('x28', 28), 't0': ('x16', 16)},
    'rv64': {'ctx': ('x23', 23), 't0': ('x5', 5), 't1': ('x6', 6)},
}


def call_boundary(decode, code, start):
    # Other architectures return through the link register. x86-64 has a
    # continuation in the same lowering, so decode only up to the call first.
    for size in range(1, len(code) + 1):
        try:
            state = decode(code[:size], start + size, start)
        except (ValueError, NotImplementedError, IndexError, KeyError, struct.error):
            continue
        if state.cond_pc != bv64(start + size):
            return size, state
    raise ValueError('x86-64 device lowering has no control transfer')


def device_checks(arch, slot, code, start):
    regs, decode, _, sp, _ = ARCH_INFO[arch]
    mem = 'init_mem'
    stack = f'init_r{sp}'
    table = f'init_r{regs["ctx"]}'
    address = f'(bvadd {table} {bv64(slot * 8)})'
    method = load_le(mem, address, 8)

    if arch != 'x64':
        end = start + len(code)
        state = decode(code, end, start)
        aligned_method = f'(= (bvand {method} {bv64(3)}) {bv64(0)})'
        want = ({LINK[arch]: bv64(end)}, mem, method, [aligned_method])
        yield state_mismatch(arch, state, want, watch_link=True)
        return

    # SysV requires a 16-byte aligned stack immediately before the call.
    # The device table is separate from the two private spill slots.
    size, entry = call_boundary(decode, code, start)
    aligned = f'(bvand {stack} {bv64(-16)})'
    spill = f'(bvsub {aligned} {bv64(16)})'
    callee_sp = f'(bvsub {aligned} {bv64(24)})'
    mem = store_le(mem, f'(bvsub {aligned} {bv64(8)})', stack, 8)
    mem = store_le(mem, spill, stack, 8)
    # With a separate device table, the two stores leave this lookup intact.
    method = load_le(mem, address, 8)
    mem = store_le(mem, callee_sp, bv64(start + size), 8)
    yield state_mismatch(arch, entry, ({sp: callee_sp}, mem, method, []))

    # After the device returns, RAX is the result and the stack points to
    # the saved Lira SP. Model the rest of the C call as arbitrary state.
    end = start + len(code)
    continuation = decode(code[size:], end, start + size)
    saved_sp = load_le('init_mem', stack, 8)
    want = ({sp: saved_sp, regs['r0']: 'init_r0'}, 'init_mem', bv64(end), [])
    yield state_mismatch(arch, continuation, want)


def x64_paths(lira, native, regs):
    encoder = Encoder(registers=regs, materializers=('mov',))
    for rule in ('l.dev.call o', 'l.addr tmp:reg, b:reg, o'):
        encoder.load(lira, rule)
    for rule in ('call [b:reg + o]', 'x.mem r, b, o', 'x.sib b', 'x.sib_rm w, op, r, b, i, s, o',
                 'lea d:reg, [b:reg + i:reg * s + o]'):
        encoder.load(native, rule)

    # The byte-level ABI checks cover this fixed frame and continuation.
    # Symbolically expand the index validation and everything in between.
    body = rule_body(lira, 'dev n')
    frame = ['mov t0, rsp', 'and rsp, -16', 'push t0', 'push t0']
    continuation = ['mov rsp, [rsp + 0]', 'mov r0, rax']
    if body[1:5] != frame or body[-2:] != continuation:
        raise ValueError('x86-64 device ABI wrapper shape changed')
    return encoder.execute(body[:1] + body[5:-2], regs | {'n': VALUE}, ())


def risc_paths(arch, lira, native, regs):
    if arch == 'a64':
        encoder = Encoder(registers=regs | {'x16': regs['t0']}, materializers=('mov',))
        signatures = ('ldr d:reg, [b:reg + o]', 'blr n:reg', 'a.mem op, uop, sh, r, b, o',
                      'add d:reg, n:reg, m:reg', 'a.rrr op, d, n, m')
    else:
        if 'let x1 : reg = 1' not in native:
            raise ValueError('RV64 device link register mapping changed')
        encoder = Encoder(registers=regs | {'x1': bv64(1)}, materializers=('li',),
                          layouts=bitfields(native, ('RvI', 'RvR')))
        signatures = ('jalr d:reg, s:reg, o', 'rv.i f3, op, d, s1, imm', 'rv.r f7, f3, op, d, s1, s2')
        encoder.load(lira, 'ld d:reg, [b:reg + o]')
        encoder.load(native, 'ld d:reg, [b:reg + o]', prefix='next ')
        encoder.load(native, 'add d:reg, a:reg, b:reg', prefix='next ')
    for rule in signatures:
        encoder.load(native, rule)
    encoder.load(lira, 'dev n')
    return encoder.expand('dev', (VALUE,))


def address_and_call(arch, path, regs):
    ctx = regs['ctx']
    if arch == 'x64':
        scratch = regs['t1']
        words = path.words
        if isinstance(words[0], Materialized):
            materialized, *words = words
            lea = x64_access(words[:5], 0x48, (0x8d,), scratch, ctx, bv64(0), index=scratch)
            call = x64_access(words[5:], 0x40, (0xff,), bv64(2), scratch, bv64(0))
            return (f'(and (= {materialized.dest} {scratch}) (= {materialized.value} {OFFSET}) '
                    f'(distinct {OFFSET} {sign_extend(32, OFFSET)}) {lea} {call})')
        return x64_access(words, 0x40, (0xff,), bv64(2), ctx, OFFSET)

    *load, (width, call) = path.words
    if width != 4:
        raise ValueError(f'{arch} device call has invalid width')
    target = regs['t0']
    wide = isinstance(load[0], Materialized)
    addr = 'true'
    if arch == 'a64':
        base, offset = (target, bv64(0)) if wide else (ctx, OFFSET)
        unscaled = ('a.mem', 2) in path.chosen
        access = a64_access(load[-1:], 0xf9400000, base, 3, offset, unscaled=unscaled, data=target)
        if wide:
            addr = a64_address(load[:-1], target, ctx, OFFSET)
        branch = f'(= {call} (bvor {bv64(0xd63f0000)} (bvshl {target} {bv64(5)})))'
    else:
        scratch = regs['t1']
        base, offset = (scratch, bv64(0)) if wide else (ctx, OFFSET)
        access = rv_access(load[-1:], 'ld', False, base, offset, data=target)
        if wide:
            addr = rv_address(load[:-1], scratch, ctx, OFFSET)
        branch = f'(= {call} (bvor {bv64(0xe7)} (bvshl {target} {bv64(15)})))'
    if not wide and len(load) != 1:
        raise ValueError(f'{arch} device narrowing emitted an extra instruction')
    return f'(and {addr} {access} {branch})'


def prove_indices(arch, liracode, nativecode):
    lira, native = lines(liracode), lines(nativecode)
    regs = {}
    for name, (reg, number) in DEVICE_REGS[arch].items():
        if f'let {name} : reg = {reg}' not in lira or f'let {reg} : reg = {number}' not in native:
            raise ValueError(f'{arch} device register mapping changed for {name}')
        regs[name] = bv64(number)
    paths = x64_paths(lira, native, regs) if arch == 'x64' else risc_paths(arch, lira, native, regs)
    guards = [f'(and true {" ".join(path.guards)})' for path in paths]
    reach = solve(arch, [f'(and {DOMAIN} {guard})' for guard in guards])
    allowed, formulas, labels = [], [], []
    for path, guard, reachable in zip(paths, guards, reach, strict=True):
        asserts = f'(and true {" ".join(path.checks)})'
        allowed.append(f'(and {guard} {asserts})')
        if reachable == 'sat':
            correct = address_and_call(arch, path, regs)
            formulas.append(f'(and {DOMAIN} {guard} (not (and {asserts} {correct})))')
            labels.append(path.chosen)
        elif reachable != 'unsat':
            raise ValueError(f'{arch} symbolic device path reachability undecided: {path.chosen}')
    accepted = f'(or {" ".join(allowed)})'
    formulas.append(f'(distinct {DOMAIN} {accepted})')
    labels.append('accepted index domain')
    for label, answer in zip(labels, solve(arch, formulas), strict=True):
        if answer != 'unsat':
            raise AssertionError(f'{arch} symbolic device {label}: {answer}')
    count = reach.count('sat')
    if count != {'x64': 4, 'a64': 3, 'rv64': 2}[arch]:
        raise ValueError(f'{arch} symbolic device coverage changed: {count} reachable paths')
    print(f'devices: {arch}: {count} paths proved for every valid index, invalid indices rejected')


def main():
    for arch in ARCH_INFO:
        library = Path(ROOT, 'lib', f'lira-{arch}.fi')
        slots = (*DEVICE_SLOTS, *BOUNDARY_SLOTS)
        programs = [f'dev {slot}' for slot in slots]
        cases = assemble_programs(library, programs, DEFAULT_FIAT)
        formulas, labels = [], []
        for slot, (code, origin, _) in zip(slots, cases, strict=True):
            for formula in device_checks(arch, slot, code, origin):
                formulas.append(formula)
                labels.append(slot)
        results = solve(arch, formulas)
        for slot, answer in zip(labels, results, strict=True):
            if answer != 'unsat':
                raise AssertionError(f'{arch} dev {slot:#x} ABI mismatch: {answer}')
        literal, forward = assemble_programs(
            library, ['dev 0x10000000', 'dev slot\nlet slot = 0x10000000'], DEFAULT_FIAT,
        )
        if literal[0] != forward[0]:
            raise AssertionError(f'{arch} a forward device index changed the emitted call')
        print(f'devices: {arch}: all {len(DEVICE_SLOTS)} SPEC §8 slots and {len(BOUNDARY_SLOTS)} boundary slots proved')
        for invalid in (-1, 1 << 61, (1 << 61) + 1, -(1 << 63)):
            try:
                assemble_programs(library, [f'dev {invalid}'], DEFAULT_FIAT)
            except ValueError as error:
                if 'assert failed' not in str(error):
                    raise
            else:
                raise AssertionError(f'{arch} accepted invalid device index {invalid}')
        prove_indices(arch, library.read_text(), library.with_name(f'{arch}.fi').read_text())


if __name__ == '__main__':
    main()
