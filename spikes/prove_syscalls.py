#!/usr/bin/env python3
"""Prove register setup and return paths for the named Linux device shims.

The kernel transition is an ABI boundary. The setup proof stops at entry.
The return proof starts with the kernel result already in the ABI result
register, with the caller's stack and preserved registers intact.
"""
from pathlib import Path
import sys

from prove_immediates import Encoder, Materialized, VALUE, lines, prove_literals, read_library

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from prove import ARCH_INFO, DEFAULT_FIAT, LINK, ROOT, SYSCALLS
from prove import assemble_programs, bv64, load_le, solve, state_mismatch

# Linux v6.12 arch/x86/entry/syscalls/syscall_64.tbl and
# include/uapi/asm-generic/unistd.h. Trap and register ABI: syscall(2).
NUMBERS = {
    'x64':  (0, 1, 3, 60, 257, 9),
    'a64':  (63, 64, 57, 93, 56, 222),
    'rv64': (63, 64, 57, 93, 56, 222),
}
ABI = {
    'x64':  (bytes.fromhex('0f05'), 0, (7, 6, 2, 10, 8, 9)),
    'a64':  (bytes.fromhex('010000d4'), 8, (0, 1, 2, 3, 4, 5)),
    'rv64': (bytes.fromhex('73000000'), 17, (10, 11, 12, 13, 14, 15)),
}


def initial(reg):
    return f'init_r{reg}'


def trap_state(arch, name, syscall, pc):
    _, number_reg, args = ABI[arch]
    writes = {number_reg: bv64(syscall)}
    if name == 'sys.open':
        writes.update(zip(args, (bv64(-100), initial(args[0]), initial(args[1]), bv64(0o755))))
    elif name == 'sys.mmap':
        writes.update(zip(args, (bv64(0), initial(args[0]), bv64(3), bv64(0x22), bv64(-1), bv64(0))))
    return writes, 'init_mem', bv64(pc), []


def return_state(arch, sp):
    writes = {}
    assumes = []
    if arch == 'x64':
        target = load_le('init_mem', initial(sp), 8)
        writes[sp] = f'(bvadd {initial(sp)} {bv64(8)})'
    else:
        target = initial(LINK[arch])
        if arch == 'rv64':
            assumes.append(f'(= (bvand {target} {bv64(3)}) {bv64(0)})')
    return writes, 'init_mem', target, assumes


def checks(arch, name, syscall, code, start):
    _, decode, _, sp, _ = ARCH_INFO[arch]
    trap, _, _ = ABI[arch]
    stride = 1 if arch == 'x64' else 4
    entries = [i for i in range(0, len(code), stride) if code.startswith(trap, i)]
    if len(entries) != 1:
        raise ValueError(f'{arch} {name}: expected exactly one syscall instruction')
    entry, = entries
    trap_pc = start + entry
    before = decode(code[:entry], trap_pc, start)
    yield state_mismatch(arch, before, trap_state(arch, name, syscall, trap_pc), watch_link=True)
    if name != 'sys.exit':
        leave = entry + len(trap)
        after = decode(code[leave:], start + len(code), start + leave)
        yield state_mismatch(arch, after, return_state(arch, sp), watch_link=True)


def prove_wrapper(arch, lira, native):
    """Compose the proved mov effect with fixed trap and return instructions."""
    register, nr, trap_rule, expected_atoms = (
        ('rax', 0, 'syscall', ((1, 0x0F), (1, 0x05), (1, 0xC3))) if arch == 'x64' else
        ('x8', 8, 'svc n', ((4, 0xD4000001), (4, 0xD65F03C0)))
    )
    native = lines(native)
    if f'let {register} : reg = {nr}' not in native:
        raise ValueError(f'{arch} syscall number register differs from the move proof')
    encoder = Encoder(registers={register: bv64(nr)}, materializers=('mov',))
    encoder.load(lines(lira), 'l.sys n')
    encoder.load(native, trap_rule)
    encoder.load(native, 'ret')
    path, = encoder.expand('l.sys', (VALUE,))
    moved, *atoms = path.words
    if not isinstance(moved, Materialized):
        raise ValueError(f'{arch} l.sys must set the syscall number')
    want = [f'(= {moved.dest} {bv64(nr)})', f'(= {moved.value} {VALUE})', *path.checks]
    for (width, expr), (expected_width, constant) in zip(atoms, expected_atoms, strict=True):
        if width != expected_width:
            raise ValueError(f'{arch} l.sys has an unexpected trap or return width')
        want.append(f'(= {expr} {bv64(constant)})')
    guard = f'(and true {" ".join(path.guards)})'
    answers = solve(arch, [f'(not {guard})', f'(not (and {" ".join(want)}))'])
    if answers != ['unsat', 'unsat']:
        raise ValueError(f'{arch} l.sys symbolic syscall number: {answers}')
    print(f'syscalls: {arch}: l.sys proved over symbolic syscall numbers')


def main():
    for arch, numbers in NUMBERS.items():
        library = Path(ROOT, 'lib', f'lira-{arch}.fi')
        encodings = assemble_programs(library, list(SYSCALLS), DEFAULT_FIAT)
        formulas = []
        for name, number, (code, start, _) in zip(SYSCALLS, numbers, encodings, strict=True):
            formulas.extend(checks(arch, name, number, code, start))
        answers = solve(arch, formulas)
        if any(answer != 'unsat' for answer in answers):
            raise AssertionError(f'{arch} syscall ABI mismatch: {answers}')
        print(f'syscalls: {arch}: {len(SYSCALLS)} entry contracts and {len(SYSCALLS)-1} return paths proved')
        if arch != 'rv64':
            source = read_library(library.with_name(f'{arch}.fi'))
            prove_literals(arch, source, verbose=False)
            prove_wrapper(arch, library.read_text(), source)


if __name__ == '__main__':
    main()
