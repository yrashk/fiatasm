#!/usr/bin/env python3
"""Check the indirect C-ABI call for every device slot in SPEC §8."""
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from prove import ARCH_INFO, DEFAULT_FIAT, LINK, ROOT, assemble_programs
from prove import bv64, load_le, solve, state_mismatch, store_le

DEVICE_SLOTS = range(9)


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


def main():
    for arch in ARCH_INFO:
        library = Path(ROOT, 'lib', f'lira-{arch}.fi')
        programs = [f'dev {slot}' for slot in DEVICE_SLOTS]
        cases = assemble_programs(library, programs, DEFAULT_FIAT)
        formulas = [formula for slot, (code, origin, _) in zip(DEVICE_SLOTS, cases, strict=True)
                    for formula in device_checks(arch, slot, code, origin)]
        results = solve(arch, formulas)
        if any(answer != 'unsat' for answer in results):
            raise AssertionError(f'{arch} device ABI mismatch: {results}')
        print(f'devices: {arch}: all {len(DEVICE_SLOTS)} SPEC §8 slots proved at the call boundary')


if __name__ == '__main__':
    main()
