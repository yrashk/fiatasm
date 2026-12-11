#!/usr/bin/env python3
"""Wave 7 gate: formal Z3 SMT rule verification and proof-gated overlay search (#18).

Checks proof coverage over the enumerated operands and traced arms, verifies
that register- and immediate-specific encoding errors produce counterexamples,
and checks the operand proofs used by overlay search.
"""
import os, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIAT = os.path.join(ROOT, 'build', 'fiat')
PROVE = os.path.join(ROOT, 'tools', 'prove.py')
SEARCH = os.path.join(ROOT, 'tools', 'search.py')

def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)

def main():
    r = run([sys.executable, PROVE, '--arch', 'all', '--fiat', FIAT])
    if r.returncode != 0:
        sys.stderr.write(r.stdout + r.stderr)
        sys.exit(1)
    print(r.stdout.strip())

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
