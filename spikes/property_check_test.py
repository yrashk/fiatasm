#!/usr/bin/env python3
"""Plant independent faults in private library copies and replay the failures."""
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
LIB = ROOT / 'lib'
CHECK = [sys.executable, 'tools/property_check.py']


def reject(command, *evidence):
    proc = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, timeout=60)
    result = proc.stdout + proc.stderr
    assert proc.returncode > 0 and all(s in result for s in evidence), result
    return result


def plant(directory, key, old, new, *evidence, replay=True):
    name = key.split('.')[0] + '.fi'
    if name.endswith(('-ext.fi', '-simd.fi', '-vec.fi')):
        name = 'gen/' + name
    source = (LIB / name).read_text()
    assert old in source, old
    path = directory / name
    path.write_text(source.replace(old, new, 1))
    try:
        result = reject([*CHECK, '--lib', path, '--property', key, '--cases', '8'], *evidence)
        if replay:
            command = shlex.split(result.splitlines()[-1])
            assert command[:2] == ['python3', 'tools/property_check.py'] and '--replay' in command
            reject([sys.executable, *command[1:]], *evidence)
            tape = next(shlex.split(line) for line in result.splitlines() if ' --stream ' in line)
            reject([sys.executable, *tape[1:]], *evidence)
        print(f'ok  {key}: caught {evidence[0]}')
    finally:
        path.write_text(source)


def check_streams():
    sys.path.insert(0, str(ROOT / 'tools'))
    from property_check import Choices, shard
    for n in (3, 4, 873, 874):
        keys = list(range(n))
        parts = [shard(keys, f'{i}/3') for i in (1, 2, 3)]
        assert sorted(sum(parts, [])) == keys
        assert max(map(len, parts)) - min(map(len, parts)) <= 1
    for bad in ('0/3', '4/3', '1/0', '1/4', '1', '1/-3'):
        try:
            shard([0, 1, 2], bad)
        except ValueError:
            continue
        raise AssertionError('invalid shard accepted')
    a, b = (Choices(77, [8, 16, 32, 64]) for _ in range(2))
    for row in range(256):
        values = a.draw(row)
        assert values == b.draw(row)
        assert a.decode(a.streams[values])[0] == values
        assert a.decode(a.encode(values))[0] == values
    # Two one-byte choices, followed by two zero tags. Deleting the first
    # draw moves the second into a different operand slot.
    values, tape = a.decode(bytes.fromhex('290d00'))
    assert values == (10, 3, 0, 0)
    assert (3, 0, 0, 0) in list(a.smaller(values))
    for bad in (tape[:-1], tape + bytes(1), bytes.fromhex('290d80')):
        try:
            a.decode(bad)
        except ValueError:
            continue
        raise AssertionError('invalid tape accepted')
    print('ok  256 mixed-width streams, deletion and strict replay')


def check_domains():
    import ast
    from property_check import Check, Choices, declarations, domains
    p = next(p for p in declarations(LIB / 'x64.fi') if p.name == 'add_sum')
    def expr(text):
        return ast.parse(text, mode='eval').body

    # Check inference exhaustively at byte width, including a mask wider
    # than the input, and a comparison with its literal on the left.
    for bits in range(10):
        mask = (1 << bits) - 1
        assumptions = [expr(f'(x & {mask}) == 0'), expr('201 >= x')]
        bounds = domains(['x'], [8], assumptions)
        choices = Choices(31, [8], bounds=bounds)
        values = {choices.bounded((i,), b'')[0][0] for i in range(256)}
        assert values == {i for i in range(202) if i & mask == 0}
    top = 2**64 - 1
    limits = domains(['x', 'y'], [64, 64], [expr(f'x >= {top}'), expr(f'(y & {top}) == 0')])
    assert Choices(1, [64, 64], bounds=limits).draw(2) == (top, 0)
    assert domains(['x'], [64], [expr('(x & 5) == 0')]) == {}

    # Only three valid addresses in 2**64 words. The sum is aligned only
    # under both assumptions. Removing either must give Z3 a witness.
    p.assume = [expr(s) for s in ('0x10001 <= rdi', 'rdi < 0x14000',
                                  '(rdi & 4095) == 0', 'rsi == 4096')]
    p.ensure = [expr('(rdi & 4095) == 0')]
    check = Check(p, 3)
    check.run(32, None)
    rows = {check.choices.draw(i) for i in range(128)}
    assert rows == {(i << 12, 4096) for i in range(17, 20)}
    for row in rows:
        assert check.choices.decode(check.choices.streams[row])[0] == row
        smaller = set(check.choices.smaller(row))
        assert smaller <= rows and all(x < row for x in smaller)
        if row != min(rows):
            assert min(rows) in smaller
    for replay in ((0x11001, 4096), check.choices.encode((0x11001, 4096))):
        try:
            check.run(1, replay)
        except ValueError as e:
            assert 'invalid replay' in str(e)
        else:
            raise AssertionError('out-of-domain replay accepted')
    for i in (2, 3):
        saved = p.assume.pop(i)
        witness = Check(p, 3).meanings.counterexample()
        assert witness is not None and check.allowed(witness) and sum(witness) & 4095
        p.assume.insert(i, saved)
    print('ok  aligned range, shrink, strict replay and scoped proof')


def check_audit():
    """A weak independent oracle must survive even when the two engines agree."""
    import ast
    from property_check import Audit, Check, declarations
    p = next(p for p in declarations(LIB / 'x64.fi') if p.name == 'add_sum')
    p.assume = [ast.parse(s, mode='eval').body for s in ('rdi < 16', 'rdi < 32')]
    p.ensure = [ast.parse('rsi == old(rsi)', mode='eval').body]
    audit = Audit()
    Check(p, 1, audit).run(8, None)
    assert (audit.rejected, audit.implied) == (1, 1)
    assert (p.key, 'omit rdi write') in audit.tried - audit.killed
    assert (p.key, 'rsi bit 63') in audit.killed

    # Now require a correct sum. The omitted write should be detected.
    p.ensure.append(ast.parse('rdi == old(rdi) + old(rsi)', mode='eval').body)
    audit = Audit()
    Check(p, 1, audit).run(8, None)
    assert audit.tried == audit.killed
    print('ok  implied bound, invalid replay and missing result assertion')


def check_operand_rows():
    from property_check import Property

    prop = Property(LIB / 'rv64.fi', 'linked', 'rv64', inputs=['d', 's'], when=['addi d, s, k'])
    prop.add_operands('d, s in (x10, x10), (x11, x12)')
    prop.add_operands('k in -1, 0')
    variants = list(prop.variants())
    assert [v.when[0] for v in variants] == ['addi x10, x10, -1', 'addi x10, x10, 0',
                                             'addi x11, x12, -1', 'addi x11, x12, 0']
    assert variants[0].inputs == ['x10']
    for malformed in ('d in 1', 'a, a in (1, 2)', 'a, b in (1, 2), (3)', 'a, b in 1, 2'):
        try:
            prop.add_operands(malformed)
        except ValueError:
            continue
        raise AssertionError(f'accepted malformed operands: {malformed}')


def check_operand_mutations(directory):
    from property_invalid import Accepted, cases, check

    tests = list(cases(LIB, 144))
    assert {t.isa for t in tests} == {'x64', 'a64', 'rv64', 'ebpf', 'wasm', 'air', 'spirv', 'tileir'}
    for filename, prefix, old, new in [
        ('gen/x64-ext.fi', 'shl ', 'rule shl d:reg, n\n    x.require_imm n', 'rule shl d:reg, n'),
        ('gen/wasm-ext.fi', 'v128.load8_lane 0, 0, ', '    assert lane < 16', '    assert lane <= 16'),
    ]:
        test = next(t for t in tests if t.good.startswith(prefix) and '-1' not in t.bad)
        path = directory / filename
        original = path.read_text()
        check(test, directory, directory, ROOT / 'build/fiat')
        path.write_text(original.replace(old, new, 1))
        try:
            check(test, directory, directory, ROOT / 'build/fiat')
        except Accepted as exc:
            assert 'mutation' in str(exc) and 'emitted' in str(exc), exc
        else:
            raise AssertionError(f'accepted mutation escaped: {test.bad}')
        finally:
            path.write_text(original)


def check_rvv_coverage():
    """Every generated RVV definition needs an execution check at both VLENs."""
    from property_check import declarations
    path = LIB / 'gen/rv64-vec.fi'
    rules = {n for n,line in enumerate(path.read_text().splitlines(),1) if line.startswith('rule ')}
    for bits in (128,256):
        covered = {p.line for p in declarations(path) if p.target in ('rvv','rvx','rvi','rvpack')
                   and p.name.endswith('_'+str(bits))}
        assert covered == rules, (bits, sorted(rules - covered))


def main():
    check_streams()
    check_rvv_coverage()
    check_operand_rows()
    check_domains()
    check_audit()
    from property_fp import evaluate
    # Halfway between 1 and its successor, nearest-even vs upward.
    assert evaluate('add', 32, 0, 0x3f800000, 0x33800000) == 0x3f800000
    assert evaluate('add', 32, 3, 0x3f800000, 0x33800000) == 0x3f800001
    # (1 + 2^-23)(1 - 2^-23) - 1 would round to zero if split.
    assert evaluate('fma', 32, 0, 0x3f800001, 0x3f7ffffe, 0xbf800000) == 0xa8800000
    assert evaluate('to_rv', 32, 0, 32, 0, 0x7fc00000) == (1 << 64) - 1
    assert evaluate('to_arm', 32, 0, 32, 0, 0x7fc00000) == 0
    with tempfile.TemporaryDirectory() as td:
        directory = Path(td)
        for name in ('x64.fi', 'lira-x64.fi', 'lira-means.fi', 'opt-ghost.fi'):
            shutil.copy(LIB / name, directory)
        shutil.copytree(LIB / 'gen', directory / 'gen')
        for name in ('rv64.fi', 'lira-rv64.fi', 'types.fi', 'a64.fi', 'lira-a64.fi', 'wasm.fi', 'ebpf.fi'):
            shutil.copy(LIB / name, directory)
        check_operand_mutations(directory)
        # Change only Q. The low lanes still match, but the high word can now be nonzero.
        short_shift = 'rule ushl o0:v8b, o1:v8b, o2:v8b => emit 4, 0x2E204400'
        plant(directory, 'a64-simd.run_ushl_v8b_reg_128', short_shift,
              short_shift.replace('2E20', '6E20'), 'plain: lanes')
        half_add = 'rule fadd o0:v8h, o1:v8h, o2:v8h => emit 4, 0x4E401400'
        plant(directory, 'a64-simd.run_fadd_v8h_neon_128', half_add,
              half_add.replace('4E40','4EC0'), 'plain: lanes')
        pred_zip = 'rule zip1 o0:ps, o1:ps, o2:ps => emit 4, 0x05A04000'
        plant(directory, 'a64-simd.run_zip1_ps_ps_256', pred_zip,
              pred_zip.replace('4000','4400'), 'plain: lanes')
        rv_compare = 'rule vmslt.vv d:vreg, s2:vreg, s1:vreg => emit 4, 0x6E000057'
        plant(directory, 'rv64-vec.run_vmslt_vv_128', rv_compare,
              rv_compare.replace('6E00','6A00'), 'plain: lanes')
        rv_madd = ('rule vmadd.vv d:vreg, s1:vreg, s2:vreg => emit 4, 0xA6002057'
                   ' | (s2 << 20) | (s1 << 15)')
        plant(directory, 'rv64-vec.run_vmadd_vv_256', rv_madd,
              rv_madd.replace('s2 << 20', 's1 << 20').replace('s1 << 15', 's2 << 15'), 'plain: lanes')
        rv_store = 'rule vs8r.v s3:vreg, [s1:reg] => emit 4, 0xE2800027'
        plant(directory, 'rv64-vec.run_vs8r_v_256', rv_store,
              rv_store.replace('E280', '6280'), 'plain: lanes')
        vector_add = 'rule add o0:v16b, o1:v16b, o2:v16b => emit 4, 0x4E208400'
        plant(directory, 'a64-simd.llvm_add_v16b_v16b_v16b', vector_add,
              vector_add.replace('4E20', '6E20'), 'bytes: little == reference')
        iadd = 'rule OpIAdd ty, id, o2, o3 => emit 4, (5 << 16) | 128'
        plant(directory, 'spirv-ext.run_OpIAdd', iadd,
              iadd.replace('128', '130'), 'plain: result')
        plant(directory, 'a64.unmapped_memory_ldr_64_load', '@when ldr x0, [x1 + 0]',
              '@when ldr x0, [s4 + 0]', 'plain: expected segv trap')
        extend = 'rule i16x8.extend_high_i8x16_s => emit 1, 0xFD, 0x88, 0x01'
        plant(directory, 'wasm-ext.run_i16x8_extend_high_i8x16_s', extend,
              extend.replace('0x88','0x87'), 'plain: result')
        wide = '@property run_vpaddb_256 avx\n@prove words add'
        plant(directory, 'x64-ext.run_vpaddb_256', wide, wide.replace('words add','words sub'),
              'Z3 counterexample', 'means differs from plain')
        for key, op, wrong in [('xtn2_v16b_d2', 'full_xtn2', 'short_xtn'),
                               ('saddl_v8h_d1', 'full_saddl', 'full_uaddl')]:
            name = f'run_{key}_128'
            spec = f'@property {name} neon\n@prove words {op}'
            plant(directory, 'a64-simd.' + name, spec, spec.replace(op, wrong),
                  'Z3 counterexample', 'means differs from plain')
        xtn = 'rule xtn2 o0:v16b, o1:v8h => emit 4, 0x4E212800'
        plant(directory, 'a64-simd.run_xtn2_v16b_d2_128', xtn,
              xtn.replace('4E21', '0E21'), 'plain: lanes')
        fp_add = 'rule fadd o0:v4s, o1:v4s, o2:v4s => emit 4, 0x4E20D400'
        plant(directory, 'a64-simd.run_fadd_v4s_neon_128', fp_add,
              fp_add.replace('4E20', '4EA0'), 'plain: lanes')
        # Corrupt just the high word of the meaning while leaving the bytes alone.
        plant(directory, 'a64-simd.run_add_v16b_neon_128',
              'fregh[idx(o0)] = hi', 'fregh[idx(o0)] = lo',
              'Z3 counterexample', 'means differs from plain')
        # Lose the upper eight lanes, then exchange two different SUB sources.
        plant(directory, 'a64-simd.run_add_v16b_neon_128', vector_add,
              vector_add.replace('4E20', '0E20'), 'plain: lanes')
        vector_sub = vector_add.replace('rule add', 'rule sub').replace('4E20', '6E20')
        fields = ' | (o0 & 0x1F) | ((o1 & 0x1F) << 5) | ((o2 & 0x1F) << 16)'
        plant(directory, 'a64-simd.run_sub_v16b_neon_128', vector_sub + fields,
              vector_sub + fields.replace('o1', 'tmp').replace('o2', 'o1').replace('tmp', 'o2'),
              'plain: lanes')
        # A scalar add lets 0xff + 1 corrupt the next byte.
        packed = ('partial = (o1 & 0x7f7f7f7f7f7f7f7f) + (o2 & 0x7f7f7f7f7f7f7f7f)\n'
                  '    o0 = partial ^ ((o1 ^ o2) & 0x8080808080808080)')
        plant(directory, 'a64-simd.lanes_add_8b_19', packed, 'o0 = o1 + o2',
              'means differs from plain', 'means: x2 >>')
        # Writing a different destination leaves the seeded high half intact.
        plant(directory, 'a64-simd.upper_add_8b',
              '@when add v19.8b, v17.8b, v18.8b\n@when emit',
              '@when add v20.8b, v17.8b, v18.8b\n@when emit', 'plain: x0 == 0')
        plant(directory, 'x64-ext.control_mfence', 'rule mfence => emit 1, 0x0F, 0xAE, 0xF0',
              'rule mfence => emit 1, 0x0F, 0xAE, 0xE8', 'encoding mismatch')
        plant(directory, 'x64-ext.control_ud2', 'rule ud2 => emit 1, 0x0F, 0x0B',
              'rule ud2 => emit 1, 0xCC', 'encoding mismatch')
        plant(directory, 'x64-ext.control_push', '@when push rax',
              '@when push rax\n@when pop rax', 'Z3 counterexample', 'plain: rsp ==')
        plant(directory, 'rv64-ext.control_jal', 'd = pc + 4\n    pc = t',
              'd = pc + 2\n    pc = t', 'Z3 counterexample', 'means: x10 ==')
        # Machine and meaning agree on addition. A wrong oracle must still fail.
        plant(directory, 'x64-ext.extra_addsd',
              '@when addsd xmm1, xmm2\n@when movq rax, xmm1\n@ensure fp_canon(64, rax) == fp_add(64, 0, old(rax), old(rcx))',
              '@when addsd xmm1, xmm2\n@when movq rax, xmm1\n@ensure fp_canon(64, rax) == fp_sub(64, 0, old(rax), old(rcx))',
              'plain: fp_canon', 'means: fp_canon')
        # Change only the tested displacement. Report stores use this helper too.
        plant(directory, 'x64.memory_mov_64_store', '@when mov [rcx + 8], rax',
              '@when mov [rcx + 16], rax', 'Z3 counterexample', 'plain: mem2 ==')
        branch = 'x.jcc 4, t'
        plant(directory, 'x64-ext.branch_je', branch, branch.replace('4, t', '5, t'),
              'plain: taken ==', 'means differs from plain')
        plant(directory, 'x64-ext.carry_adc_64_1', 'rule stc => emit 1, 0xF9',
              'rule stc => emit 1, 0xF8', 'plain: rax ==', 'means differs from plain')
        divide = 'rule div s:reg => x.leg 0, 1, 0, 0xF7, 6, s'
        plant(directory, 'x64-ext.zero_trap', divide, 'rule div s:reg => emit 1, 0x90',
              'plain: expected divide trap')
        shift_add = 'rule sh1add d:reg, s1:reg, s2:reg => emit 4, 0x20002033'
        plant(directory, 'rv64-ext.sh1add_64', shift_add, shift_add.replace('2033', '4033'),
              'plain: x10 ==', 'means differs from plain')
        scalar = 'rule movss d:xmm, s:xmm => x.sse 0xF3, 0x10, d, s'
        plant(directory, 'x64-ext.movss_bits', scalar, scalar.replace('0xF3', '0xF2'),
              'plain: r8 ==', 'means differs from plain')
        shift = 'emit 1, 0x48|(d>>3), 0xC1, 0xF8|(d&7), n'
        plant(directory, 'x64-ext.sar_fixed', shift, shift.replace('0xF8', '0xE8'),
              'plain: rdi ==', '9223372036854775808')
        add = 'rule add d:reg, s:reg => x.rr 0x01, s, d'
        plant(directory, 'x64.operand_add__r8_r9', add, add.replace('0x01', '0x29'),
              'plain: r8 ==', 'means differs from plain')
        plant(directory, 'x64.add_sum', add, add.replace('0x01', '0x29'),
              'plain: rdi ==', '4829f7', "'rdi': 0, 'rsi': 1")
        plant(directory, 'x64.add_sum', add + '\nmeans\n    a = d\n    b = s\n    r = (a + b)',
              add + '\nmeans\n    a = d\n    b = s\n    r = (a - b)', 'means: rdi ==', '4801f7')
        # No sampled case is needed for this rare answer. Z3 supplies the witness.
        plant(directory, 'x64.add_sum', '@when add rdi, rsi\n@ensure rdi == old(rdi) + old(rsi)',
              '@when add rdi, rsi\n@ensure rdi != 0x12345678', 'Z3 counterexample', 'plain: rdi !=', 'means: rdi !=')
        plant(directory, 'opt-x64.quotient', '    opt.gk.kill rax\n    opt.gk.kill rdx\n',
              '', 'optimized: r0 ==', 'optimized differs from plain')
        plant(directory, 'opt-x64.quotient', '    next div s\n',
              '    next div s\n    set r1, 99\n', 'optimized: r1 == old(r1)')
        # Logical shift in place of signed shift and reversed eBPF subtraction.
        plant(directory, 'wasm-ext.run_i32_shr_s', 'rule i32.shr_s => emit 1, 0x75',
              'rule i32.shr_s => emit 1, 0x76', 'plain: result')
        plant(directory, 'ebpf-ext.run_sub_reg', 'rule sub d:reg, s:reg => bpf.insn 0x1F, d, s',
              'rule sub d:reg, s:reg => bpf.insn 0x1F, s, d', 'plain: result')
        plant(directory, 'wasm.unsigned_leb', '| (n >> 7) == 0  => emit 1, n',
              '| (n >> 7) == 0  => emit 1, 0', 'bytes: uleb ==')
        plant(directory, 'x64.add_sum', '@when add rdi, rsi', '@when sub rdi, rsi',
              'missed in', replay=False)
        plant(directory, 'opt-x64.quotient', '@assume r1 != 0', '@assume r1 != r1',
              'unsatisfiable assumptions', replay=False)
        plant(directory, 'opt-x64.quotient', '@assume r1 != 0', '',
              'undefined operation', replay=False)
        reject([*CHECK, '--property', 'missing'], 'no matching property')


if __name__ == '__main__':
    main()
