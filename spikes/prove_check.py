#!/usr/bin/env python3
"""Wave 7 gate: formal Z3 SMT rule verification and proof-gated overlay search (#18).

Checks proof coverage over the enumerated operands and traced arms, verifies
that register- and immediate-specific encoding errors produce counterexamples,
and checks the operand proofs used by overlay search.
"""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os, subprocess, sys, tempfile
from unittest.mock import patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIAT = os.path.join(ROOT, 'build', 'fiat')
PROVE = os.path.join(ROOT, 'tools', 'prove.py')
SEARCH = os.path.join(ROOT, 'tools', 'search.py')
sys.path.insert(0, os.path.dirname(PROVE))
import prove

def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)

def missing_coverage(arch, cases):
    output, errors = StringIO(), StringIO()
    with patch.object(prove, 'inputs', return_value=iter(cases)), redirect_stdout(output), redirect_stderr(errors):
        success = prove.prove_all((arch,), fiat=FIAT)
    diagnostics = errors.getvalue()
    assert not success, output.getvalue() + diagnostics
    assert f'{len(cases)}/{len(cases)} operand cases proved' in output.getvalue(), output.getvalue()
    return diagnostics

def check_shift_coverage():
    for arch, shifts, operands in (
        ('x64', ('shl', 'shr', 'sar'), 'd:reg, n'),
        ('a64', ('lsl', 'lsr', 'asr'), 'd:reg, s:reg, n'),
        ('rv64', ('slli', 'srli', 'srai'), 'd:reg, s:reg, n'),
    ):
        left, right, arithmetic = shifts
        cases = [case for case in prove.inputs(arch) if case[0] == 'shr' and case[1] != ('r6', 63)]
        diagnostics = missing_coverage(arch, cases)
        for op in (left, arithmetic):
            assert f'no proved case for rule {op} {operands}' in diagnostics, diagnostics
        assert f'rule {right} {operands} missing 1 required operand case (first: shr r6, 63)' in diagnostics, diagnostics
        print(f'ok  {arch} coverage rejects missing shift families and a single missing shift operand')

def check_memory_coverage():
    omitted = ('ld1', ('r6', 'r0', -1))
    for arch, load, helper, extra_callers in (
        ('x64', 'movzx1', 'x.sib b', ()),
        ('a64', 'ldrb', 'a.mem op, uop, sh, r, b, o | fits(9, o)', ()),
        ('rv64', 'lbu', 'rv.i f3, op, d, s1, imm', ('mov', 'push', 'pop', 'getsp', 'callr')),
    ):
        operations = {*prove.LOAD, *prove.STORE, *extra_callers}
        cases = [case for case in prove.inputs(arch) if case[0] in operations and case != omitted]
        diagnostics = missing_coverage(arch, cases)
        missing = f'missing 1 required operand case (first: {prove.statement(*omitted, "")})'
        for pattern in (f'{load} d:reg, [b:reg + o]', helper):
            assert f'rule {pattern} {missing}' in diagnostics, diagnostics
        print(f'ok  {arch} coverage rejects a missing byte-load case in the native rule and address helper')

def check_compare_coverage():
    for arch, rules in (
        ('x64', ('cmp d:reg, s:reg', 'jl t', 'x.jcc cc, t |')),
        ('a64', ('cmp n:reg, m:reg', 'b.lt t', 'a.bcc cc, t |', 'b t')),
        ('rv64', ('blt a:reg, b:reg, t', 'rv.bcc f3, s1, s2, t |', 'rv.b f3, s1, s2, off', 'rv.jal d, off')),
    ):
        delta = -prove.FAR_TARGET[arch]
        omitted = ('jlt', ('r6', 'r0', delta))
        cases = [case for case in prove.inputs(arch) if case[0] in prove.COMPARE and case != omitted]
        diagnostics = missing_coverage(arch, cases)
        detail = f'missing 1 required operand case (first: jlt r6, r0, origin + {delta})'
        for rule in rules:
            assert f'rule {rule} {detail}' in diagnostics, diagnostics
        print(f'ok  {arch} coverage rejects a missing far backward comparison case')

def check_address_coverage():
    omitted = ('lea', ('r6', 32))
    for arch, rule in (
        ('x64', 'lea d:reg, t'),
        ('a64', 'adr d:reg, t'),
        ('rv64', 'auipc d:reg, imm'),
    ):
        cases = [case for case in prove.inputs(arch) if case[0] == 'lea' and case != omitted]
        diagnostics = missing_coverage(arch, cases)
        detail = 'missing 1 required operand case (first: lea r6, origin + 32)'
        assert f'rule {rule} {detail}' in diagnostics, diagnostics
        print(f'ok  {arch} coverage rejects a missing PC-relative address case')

def check_cset_shift_coverage():
    # The omitted cases alias d with x, and d with the x86-64 count register r3.
    for arch, relation, rules, shift, shift_rules in (
        ('x64', prove.CSET, ('x.setcc cc, d', 'x.0frr op2, r, b'), ('shlv', ('r3', 'r1')), ('shl d:reg, "cl"',)),
        ('a64', ('cset.ge',), ('cset.ge d:reg',), ('shlv', ('r3', 'r1')), ('lslv d:reg, n:reg, m:reg',)),
        ('rv64', ('cset.eq',), ('sltiu d:reg, s:reg, v',), ('shlv', ('r3', 'r1')), ('sll d:reg, a:reg, b:reg',)),
    ):
        omitted = {(relation[-1] if arch != 'x64' else 'cset.ge', ('r6', 'r0', 'r6')), shift}
        cases = [case for case in prove.inputs(arch)
                 if (case[0] in relation or case[0] == shift[0]) and case not in omitted]
        diagnostics = missing_coverage(arch, cases)
        for (op, args), patterns in zip(sorted(omitted, key=lambda case: case[0] == shift[0]), (rules, shift_rules)):
            detail = f'missing 1 required operand case (first: {prove.statement(op, args, "")})'
            for rule in patterns:
                assert f'rule {rule} {detail}' in diagnostics, diagnostics
        print(f'ok  {arch} coverage rejects a missing aliased compare-to-value case and register shift case')


# Lira operands that SPEC 7 makes constants. A register there used to be read as its number by each target in its
# own way (rv64 `set r6, r0` was `li a6, 10`), while the portable meaning read it as the register's value (#128).
CONSTANT_OPERANDS = ('set r6, r0', 'shl r6, r1', 'shr r6, r1', 'sar r6, r1', 'ld r6, [r0 + r1]',
                     'ld4 r6, [r0 + r1]', 'ld1 r6, [r0 + r1]', 'st [r0 + r1], r2', 'st4 [r0 + r1], r2',
                     'st1 [r0 + r1], r2')

def check_constant_operands():
    """A register where Lira takes a constant: every target refuses to assemble it and its meaning traps."""
    with tempfile.TemporaryDirectory() as td:
        src, out = os.path.join(td, 'p.fi'), os.path.join(td, 'p.bin')
        for arch in ('x64', 'a64', 'rv64', 'wasm'):
            for stmt in CONSTANT_OPERANDS:
                with open(src, 'w') as f:
                    f.write(f'include "{os.path.join(ROOT, "lib", f"lira-{arch}.fi")}"\n{stmt}\n')
                r = run([FIAT, src, out])
                assert r.returncode != 0 and 'assert failed' in r.stderr, f'{arch} accepted {stmt!r}'
    for arch, spec in prove.SPEC_FROM_MEANINGS.items():
        for stmt in CONSTANT_OPERANDS:
            try:
                spec.expect(stmt, 0x1000, 0x1004)
            except ValueError as e:
                assert 'traps' in str(e), f'{arch} {stmt!r}: {e}'
            else:
                raise AssertionError(f'{arch}: the meaning of {stmt!r} does not trap')
    print(f'ok  {len(CONSTANT_OPERANDS)} register-for-constant Lira forms refused on 4 targets and trapped by their meanings')


def check_indirect_call_coverage():
    for arch, rule in (('x64', 'call r:reg'), ('a64', 'blr n:reg'), ('rv64', 'jalr d:reg, s:reg, o')):
        cases = [case for case in prove.inputs(arch) if case[0] == 'callr' and case[1] != ('r6',)]
        diagnostics = missing_coverage(arch, cases)
        assert f'rule {rule} missing 1 required operand case (first: callr r6)' in diagnostics, diagnostics
        print(f'ok  {arch} coverage rejects a missing indirect-call register')

def check_encoding_mutations():
    address = ('lea', ('r6', 32))
    short_jump = ('jmp', (32,))
    short_branch = ('jlt', ('r6', 'r0', 32))
    add = ('add', ('r0', 'r2'))
    sub = ('sub', ('r0', 'r2'))
    bit_and = ('and', ('r0', 'r2'))
    bit_or = ('or', ('r0', 'r2'))
    bit_xor = ('xor', ('r0', 'r2'))
    mov_dst = ('mov', ('r0', 'r2'))
    mov_src = ('mov', ('r2', 'r0'))
    push = ('push', ('r0',))
    pop = ('pop', ('r0',))
    # Prove the exact statement encoded by each altered instruction.
    replacements = {
        add: (sub, 'ADD encoded as SUB'),
        sub: (add, 'SUB encoded as ADD'),
        bit_and: (bit_or, 'AND encoded as OR'),
        bit_or: (bit_xor, 'OR encoded as XOR'),
        bit_xor: (bit_and, 'XOR encoded as AND'),
        # On all three CPUs the low register bit swaps r0 and r1.
        mov_dst: (('mov', ('r1', 'r2')), 'a wrong move destination'),
        mov_src: (('mov', ('r2', 'r1')), 'a wrong move source'),
        push: (('push', ('r1',)), 'a wrong stack data register'),
        pop: (('pop', ('r1',)), 'a wrong stack data register'),
    }
    indirect = ('callr', ('r6',))
    call_offset = 32
    call = ('call', (call_offset,))
    # mcheck plants the source-level errors and checks against an emulator.
    # This check feeds wrong bytes to the decoder trained on the original rules.
    for arch, case, pattern, arm, offset, mask in (
        ('x64', add, 'rule add d:reg, s:reg', 0, 1, 0x28),
        ('x64', sub, 'rule sub d:reg, s:reg', 0, 1, 0x28),
        ('a64', add, 'rule add d:reg, n:reg, m:reg', 0, 3, 0x40),
        ('a64', sub, 'rule sub d:reg, n:reg, m:reg', 0, 3, 0x40),
        ('rv64', add, 'rule add d:reg, a:reg, b:reg', 0, 3, 0x40),
        ('rv64', sub, 'rule sub d:reg, a:reg, b:reg', 0, 3, 0x40),
        ('x64', bit_and, 'rule and d:reg, s:reg', 0, 1, 0x28),
        ('x64', bit_or, 'rule or d:reg, s:reg', 0, 1, 0x38),
        ('x64', bit_xor, 'rule xor d:reg, s:reg', 0, 1, 0x10),
        ('a64', bit_and, 'rule and d:reg, n:reg, m:reg', 0, 3, 0x20),
        ('a64', bit_or, 'rule orr d:reg, n:reg, m:reg', 0, 3, 0x60),
        ('a64', bit_xor, 'rule eor d:reg, n:reg, m:reg', 0, 3, 0x40),
        ('rv64', bit_and, 'rule and d:reg, a:reg, b:reg', 0, 1, 0x10),
        ('rv64', bit_or, 'rule or d:reg, a:reg, b:reg', 0, 1, 0x20),
        ('rv64', bit_xor, 'rule xor d:reg, a:reg, b:reg', 0, 1, 0x30),
        ('x64', mov_dst, 'rule mov d:reg, s:reg', 0, 2, 0x01),
        ('x64', mov_src, 'rule mov d:reg, s:reg', 0, 2, 0x08),
        ('a64', mov_dst, 'rule mov d:reg, s:reg', 0, 0, 0x01),
        ('a64', mov_src, 'rule mov d:reg, s:reg', 0, 2, 0x01),
        ('rv64', mov_dst, 'rule addi d:reg, s:reg, v', 0, 0, 0x80),
        ('rv64', mov_src, 'rule addi d:reg, s:reg, v', 0, 1, 0x80),
        ('x64', push, 'rule push r:reg', 0, 1, 0x01),
        ('x64', pop, 'rule pop r:reg', 0, 1, 0x01),
        ('a64', push, 'rule push r:reg', 0, 0, 0x01),
        ('a64', pop, 'rule pop r:reg', 0, 0, 0x01),
        ('rv64', push, 'rule sd [b:reg + o], s:reg', 0, 6, 0x10),
        ('rv64', pop, 'rule ld d:reg, [b:reg + o]', 0, 0, 0x80),
        ('x64', indirect, 'rule call r:reg', 0, 2, 0x01),
        ('a64', indirect, 'rule blr n:reg', 0, 0, 0x20),
        ('rv64', indirect, 'rule jalr d:reg, s:reg, o', 0, 1, 0x80),
        ('x64', call, 'rule call t', 0, 0, 0x01),
        ('a64', call, 'rule bl t', 0, 3, 0x80),
        ('rv64', call, 'rule jal d:reg, t', 0, 0, 0x80),
        ('x64', address, 'rule lea d:reg, t', 0, 3, 0x01),
        ('a64', address, 'rule adr d:reg, t', 0, 3, 0x20),
        ('rv64', address, 'rule auipc d:reg, imm', 0, 1, 0x10),
        ('x64', short_jump, 'rule jmp.short t', 0, 1, 0x01),
        ('x64', ('jmp', (512,)), 'rule jmp.near t', 0, 1, 0x01),
        ('a64', short_jump, 'rule b t', 0, 0, 0x01),
        ('rv64', short_jump, 'rule rv.jal d, off', 0, 2, 0x40),
        ('x64', short_branch, 'rule x.jcc cc, t', 0, 4, 0x01),
        ('x64', ('jlt', ('r6', 'r0', 512)), 'rule x.jcc cc, t', 1, 5, 0x01),
        ('a64', short_branch, 'rule a.bcc cc, t', 0, 4, 0x20),
        ('a64', ('jlt', ('r6', 'r0', 1 << 21)), 'rule a.bcc cc, t', 1, 4, 0x20),
        ('rv64', short_branch, 'rule rv.bcc f3, s1, s2, t', 0, 1, 0x02),
        ('rv64', ('jlt', ('r6', 'r0', 8192)), 'rule rv.bcc f3, s1, s2, t', 1, 1, 0x02),
    ):
        (code, origin, arms), = prove.assemble(arch, [case], FIAT, trace=True)
        witness = f'{arch} {prove.statement(*case, "origin")}'
        required = prove.source_arms(arch)
        native = {os.path.join(ROOT, 'lib', f'{arch}.fi'), os.path.join(ROOT, 'lib', 'gen', f'{arch}-ext.fi')}
        assert any(key[0] in native and key[2] == arm and required[key].pattern.partition(' |')[0] == pattern
                   for key in arms & required.keys()), (
            f'{witness}: expected a final-round trace for {pattern} arm {arm + 1}'
        )
        changed = bytearray(code)
        changed[offset] ^= mask
        effect = 'a displacement bit flip'
        if case == call:
            # A wrong target alone would also give Z3 a counterexample.
            decode = prove.ARCH_INFO[arch][1]
            target = prove.bv64(origin + call_offset)
            for data in (code, bytes(changed)):
                assert decode(data, origin + len(data), origin).cond_pc == target, (
                    f'{witness}: {data.hex()} did not reach {target}'
                )
            effect = 'a missing return address'
        queries = [prove.mismatch(arch, *case, data, origin) for data in (code, bytes(changed))]
        expected = ['unsat', 'sat']
        if case in replacements:
            replacement, effect = replacements[case]
            queries.append(prove.mismatch(arch, *replacement, bytes(changed), origin))
            expected.append('unsat')
        elif case == indirect:
            # Ignore only the next PC. The mutant must still save the right return address.
            end = origin + len(changed)
            state = prove.ARCH_INFO[arch][1](bytes(changed), end, origin)
            writes, mem, _, assumes = prove.expected(arch, *case, origin, end)
            queries.append(prove.state_mismatch(arch, state, (writes, mem, state.cond_pc, assumes),
                                                watch_link=True))
            expected.append('unsat')
            effect = 'a wrong target register'
        results = prove.solve(arch, queries)
        assert results == expected, f'{witness}: {code.hex()} -> {changed.hex()}: {results}'
        print(f'ok  {witness}: Z3 found a counterexample for {effect} in {pattern} arm {arm + 1}')

def check_solver_groups():
    # The first and third differ only by a permutation. The middle one aliases
    # its registers, so it has the opposite answer. Keep every case in order.
    queries = ['(distinct init_r7 init_r0)', '(distinct init_r7 init_r7)',
               '(distinct init_r0 init_r7)', '(distinct init_r3 init_r3)']
    with patch.object(prove, 'solve_later', wraps=prove.solve_later) as solve:
        assert prove.solve_cases('x64', queries)() == ['sat', 'unsat', 'sat', 'unsat']
        assert solve.call_args.args[1] == queries[:2]
    fresh = ['(distinct undef_8 init_r3)', '(distinct undef_32 init_r0)', '(distinct undef_8 undef_8)']
    with patch.object(prove, 'solve_later', wraps=prove.solve_later) as solve:
        assert prove.solve_cases('x64', fresh)() == ['sat', 'sat', 'unsat']
        assert solve.call_args.args[1] == [fresh[0], fresh[2]]
    assert prove.solve_cases('x64', ['false', 'true', 'false'])() == ['unsat', 'sat', 'unsat']


def main():
    check_solver_groups()
    check_constant_operands()
    r = run([sys.executable, PROVE, '--arch', 'all', '--fiat', FIAT])
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        sys.exit(1)
    print(r.stdout.strip())
    check_shift_coverage()
    check_memory_coverage()
    check_compare_coverage()
    check_address_coverage()
    check_cset_shift_coverage()
    check_indirect_call_coverage()
    check_encoding_mutations()

    with tempfile.TemporaryDirectory() as td:
        # The earlier r0/r1 cases and narrow immediates missed both errors.
        bad_ov = os.path.join(td, 'bad.fi')
        for changed in (
            'rule add "r6", s:reg => sub r6, s\n',
            'rule x.imm n, op, d, v\n'
            '| fits(32, v) => next x.imm n, op, d, v\n'
            '| => next x.imm n, op, d, v ^ (1 << 40)\n'
            'end\n',
        ):
            with open(bad_ov, 'w') as f:
                f.write(changed)
            bad = run([sys.executable, PROVE, '--arch', 'x64', '--with', bad_ov, '--rule', 'add', '--fiat', FIAT])
            assert bad.returncode != 0 and ': sat (' in bad.stderr, bad.stdout + bad.stderr
        print('ok  Z3 rejected an r6-only mutation and a bit flip in the wide immediate arm')

        # 3. Proof-gated search: mix broken shorter candidate + sound shorter candidate
        prog = os.path.join(td, 'prog.fi')
        with open(prog, 'w') as f:
            f.write(f'include "{os.path.join(ROOT, "lib", "lira-x64.fi")}"\n')
            f.write('set r0, 0\nset r1, 0\nset r2, 0\nset r3, 42\n')

        base_before = os.path.join(td, 'base_before.bin')
        assert run([FIAT, prog, base_before]).returncode == 0
        base_bytes = open(base_before, 'rb').read()

        cands = os.path.join(td, 'cands.fi')
        with open(cands, 'w') as f:
            # Candidate 1 (UNSOUND): zeros register for ALL v, even v=42 -> Z3 MUST reject!
            f.write('rule set d:reg, v => xor d, d\n\n')
            # Candidate 2 (SOUND): 3-byte `xor d, d` only when v == 0, else falls through -> Z3 MUST prove!
            f.write('rule set d:reg, v\n| v == 0 => xor d, d\n| => next set d, v\nend\n')

        out_ov = os.path.join(td, 'proven.fi')
        r_s = run([sys.executable, SEARCH, prog, '--candidates', cands, '--out', out_ov,
                   '--prove', '--arch', 'x64', '--fiat', FIAT])
        assert r_s.returncode == 0, f'search --prove failed: {r_s.stdout}\n{r_s.stderr}'
        assert os.path.exists(out_ov), 'expected proven overlay to be emitted'
        ov_text = open(out_ov).read()
        assert '@proven "z3 QF_ABV: x64 set operand cases (unsat)"' in ov_text, f'missing @proven:\n{ov_text}'
        assert '| v == 0 => xor d, d' in ov_text, f'wrong candidate accepted:\n{ov_text}'
        assert 'rule set d:reg, v => xor d, d' not in ov_text, f'unsound candidate accepted:\n{ov_text}'

        # Verify overlay shrinks binary while default build (without --with) is untouched
        opt_bin = os.path.join(td, 'opt.bin')
        base_after = os.path.join(td, 'base_after.bin')
        assert run([FIAT, '--with', out_ov, prog, opt_bin]).returncode == 0
        assert run([FIAT, prog, base_after]).returncode == 0
        opt_bytes = open(opt_bin, 'rb').read()
        assert len(opt_bytes) < len(base_bytes), f'expected shrink: {len(opt_bytes)} vs {len(base_bytes)}'
        assert open(base_after, 'rb').read() == base_bytes, 'default build changed without --with!'
        print(f'ok  proof-gated search: rejected unsound candidate, proved & emitted @proven overlay ({len(base_bytes)}B -> {len(opt_bytes)}B), default build untouched')

    print('wave7: all SMT proofs and proof-gated search checks passed')

if __name__ == '__main__':
    main()
