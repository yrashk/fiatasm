#!/usr/bin/env python3
"""Wave 7 gate: virtual registers v0-v15 (SPEC 7, lib/lira-v.fi, #161) lower correctly on every target.

Every statement form with a v register, native or slot, and each s-register a slot borrows, is proved with Z3
against the portable meaning (tools/prove.py: v_inputs, the slot relation with ctx pinned). Every arm of
lib/lira-v.fi must be reached, and a v register where SPEC 7 takes a constant or a label must be refused.
"""
import os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIAT = os.path.join(ROOT, 'build', 'fiat')
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import prove

V = os.path.join(ROOT, 'lib', 'lira-v.fi')


def check_proofs(arch):
    cases = list(prove.v_inputs(arch))
    reached, fails = set(), []
    for i in range(0, len(cases), 128):
        batch = cases[i:i + 128]
        emitted = prove.assemble(arch, batch, FIAT, trace=True)
        prove.ARCH_INFO[arch][1].prefetch([(code, origin) for code, origin, _ in emitted])
        formulas = [prove.mismatch(arch, op, args, code, origin) for (op, args), (code, origin, _) in zip(batch, emitted)]
        for (op, args), (code, origin, arms), result in zip(batch, emitted, prove.solve(arch, formulas)):
            if result != 'unsat':
                fails.append(f'{prove.statement(op, args, "L")}: {result} ({code.hex()})')
            reached |= arms
    assert not fails, f'{arch}: {len(fails)} v forms not proved:\n' + '\n'.join(fails[:20])
    required = {key: arm for key, arm in prove.source_arms(arch).items() if key[0] == V}
    missing = sorted(arm[1] for key, arm in required.items() if key not in reached)
    assert not missing, f'{arch}: arms of lib/lira-v.fi no case reaches: {missing}'
    print(f'ok  wave7 v registers: {arch} {len(cases)} forms proved, {len(required)} lira-v.fi arms reached')


REFUSED = ('set v{0}, r1', 'set r1, v{0}', 'set v{0}, v{0}', 'lea v{0}, r1', 'lea r1, v{0}', 'ld r1, [r2 + v{0}]',
           'ld1 v{0}, [r2 + r3]', 'st [r2 + v{0}], r1', 'st4 [v{0} + r2], r1', 'shl v{0}, r1', 'shr r1, v{0}',
           'sar v{0}, v{0}', 'jmp v{0}', 'call v{0}')


def check_refusals(arch, k):
    """v_k where SPEC 7 takes a constant or a label: a slot (class vreg) or a native register (class reg)."""
    for form in REFUSED:
        stmt = form.format(k)
        with tempfile.TemporaryDirectory() as td:
            src = os.path.join(td, 'p.fi')
            with open(src, 'w') as f:
                f.write(f'include "{os.path.join(ROOT, "lib", f"lira-{arch}.fi")}"\n{stmt}\n')
            r = subprocess.run([FIAT, src, os.path.join(td, 'p.bin')], capture_output=True, text=True)
        assert r.returncode, f'{arch}: `{stmt}` assembled; SPEC 7 takes a constant or a label there'
        # and its meaning traps: lifted as a copy (`set r6, v1`), it agreed with the native code and was proved
        try:
            prove.SPEC_FROM_MEANINGS[arch].expect(stmt, 0x1000, 0x1004)
        except ValueError as e:
            assert 'traps' in str(e), f'{arch} {stmt!r}: {e}'
        else:
            raise AssertionError(f'{arch}: the meaning of {stmt!r} does not trap')
    print(f'ok  wave7 v registers: {arch} v{k} refuses {len(REFUSED)} forms where SPEC 7 takes a constant or a label, '
          'and their meanings trap')


if __name__ == '__main__':
    for arch, slot, native in (('x64', 3, None), ('a64', 12, 2), ('rv64', 9, 2)):
        check_proofs(arch)
        check_refusals(arch, slot)
        if native is not None:
            check_refusals(arch, native)
