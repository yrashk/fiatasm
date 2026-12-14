#!/usr/bin/env python3
"""Multi-ISA verification suite for `build/fiatm synth` (Tier 1 + Tier 2, issue #150).

Checks:
  1. Tier 1 single-instruction synthesis across rv64, a64, and x64 (incl. 32-bit slices and immediates).
  2. Tier 2 multi-instruction synthesis (length 2 and 3) across rv64, a64, and x64.
  3. Frame conditions (e.g. x64 `--clobber none` selects flag-preserving `lea` and refuses `xor`).
  4. Independent assembly of every synthesized sequence with `build/fiat`.
  5. `--emit-rule` output assembles cleanly when invoked.
  6. Determinism: repeated runs produce byte-identical output.
"""
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIATM = os.path.join(ROOT, 'build', 'fiatm')
FIAT = os.path.join(ROOT, 'build', 'fiat')


def run_synth(lib, spec, extra=()):
    cmd = [FIATM, 'synth', os.path.join(ROOT, lib), spec, *extra]
    return subprocess.run(cmd, capture_output=True, text=True)


def assemble_seq(lib, seq_text):
    with tempfile.TemporaryDirectory() as td:
        src = os.path.join(td, 'p.fi')
        out = os.path.join(td, 'p.bin')
        with open(src, 'w') as f:
            f.write(f'include "{os.path.join(ROOT, lib)}"\norg 0x400000\n{seq_text}\n')
        r = subprocess.run([FIAT, src, out], capture_output=True, text=True)
        if r.returncode != 0:
            return None, r.stderr.strip()
        return open(out, 'rb').read(), None


POSITIVE_CASES = [
    # ---- Tier 1: RV64
    ('rv64 add',        'lib/rv64.fi', 'x10 = x11 + x12',         ('--max', '1'), 1),
    ('rv64 neg',        'lib/rv64.fi', 'x10 = 0 - x11',           ('--max', '1'), 1),
    ('rv64 andn',       'lib/rv64.fi', 'x10 = x11 & ~x12',        ('--max', '1'), 1),
    ('rv64 sh3add',     'lib/rv64.fi', 'x10 = (x11 << 3) + x11',  ('--max', '1'), 1),
    ('rv64 addi',       'lib/rv64.fi', 'x10 = x11 + 42',          ('--max', '1'), 1),
    ('rv64 srli',       'lib/rv64.fi', 'x10 = lshr(x11, 5)',      ('--max', '1'), 1),
    # ---- Tier 1: AArch64
    ('a64 add',         'lib/a64.fi',  'x0 = x1 + x2',            ('--max', '1'), 1),
    ('a64 bic',         'lib/a64.fi',  'x0 = x1 & ~x2',           ('--max', '1'), 1),
    ('a64 not',         'lib/a64.fi',  'x0 = ~x1',                ('--max', '1'), 1),
    ('a64 add32',       'lib/a64.fi',  'w0 = w1 + w2',            ('--max', '1'), 1),
    ('a64 addi',        'lib/a64.fi',  'x0 = x1 + 42',            ('--max', '1'), 1),
    # ---- Tier 1: x86-64
    ('x64 mov',         'lib/x64.fi',  'rax = rdi',               ('--max', '1'), 1),
    ('x64 add',         'lib/x64.fi',  'rax = rax + rdi',         ('--max', '1'), 1),
    ('x64 lea3 size',   'lib/x64.fi',  'rax = rdi + rsi',         ('--max', '1', '--rank', 'size'), 1),
    ('x64 not',         'lib/x64.fi',  'rax = ~rax',              ('--max', '1'), 1),
    ('x64 neg',         'lib/x64.fi',  'rax = 0 - rax',           ('--max', '1'), 1),
    ('x64 add32',       'lib/x64.fi',  'eax = eax + edi',         ('--max', '1'), 1),
    # ---- Tier 2: RV64 (2 insns)
    ('rv64 add+xor',    'lib/rv64.fi', 'x10 = (x11 + x12) ^ x13', ('--max', '2'), 2),
    ('rv64 addi+and',   'lib/rv64.fi', 'x10 = (x11 + 7) & x12',   ('--max', '2'), 2),
    # ---- Tier 2: AArch64 (2 insns)
    ('a64 add-sub',     'lib/a64.fi',  'x0 = (x1 + x2) - x3',     ('--max', '2'), 2),
    ('a64 xor+bic',     'lib/a64.fi',  'x0 = (x1 ^ x2) & ~x3',    ('--max', '2'), 2),
    # ---- Tier 2: x86-64 (2 and 3 insns)
    ('x64 xor3',        'lib/x64.fi',  'rax = rdi ^ rsi',         ('--max', '2'), 2),
    ('x64 xor3+add',    'lib/x64.fi',  'rax = (rdi ^ rsi) + rdx', ('--max', '3'), 3),
]


def main():
    fails = []
    for name, lib, spec, extra, max_lines in POSITIVE_CASES:
        r = run_synth(lib, spec, extra)
        if r.returncode != 0:
            fails.append((name, f'rc={r.returncode}: {r.stderr.strip()}'))
            continue
        lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip() and not ln.strip().startswith(';')]
        if not lines or len(lines) > max_lines:
            fails.append((name, f'expected 1..{max_lines} insns, got {len(lines)}: {lines}'))
            continue
        raw, err = assemble_seq(lib, '\n'.join(lines))
        if err or not raw:
            fails.append((name, f'failed to assemble {lines}: {err}'))
            continue

    # Frame condition 1: x64 `rax = rax + rdi` with `--clobber none` must use flag-preserving `lea`, not `add`
    r = run_synth('lib/x64.fi', 'rax = rax + rdi', ('--clobber', 'none', '--max', '1'))
    if r.returncode != 0 or not r.stdout.strip().startswith('lea '):
        fails.append(('x64 clobber-none lea', f'rc={r.returncode} out={r.stdout!r} err={r.stderr!r}'))

    # Frame condition 2: x64 `rax = rax ^ rdi` with `--clobber none --max 1` must refuse (xor clobbers flags)
    r = run_synth('lib/x64.fi', 'rax = rax ^ rdi', ('--clobber', 'none', '--max', '1'))
    if r.returncode == 0:
        fails.append(('x64 clobber-none xor must refuse', f'unexpectedly succeeded: {r.stdout!r}'))

    # Latency vs throughput vs size ranking on x64 `rax = rdi + rsi`:
    #   mov+add has lat=1 (mov=0 + add=1), uops=2, 6B
    #   SIB lea has lat=3, uops=1, 4B
    rlat = run_synth('lib/x64.fi', 'rax = rdi + rsi', ('--max', '2', '--rank', 'latency'))
    rtp = run_synth('lib/x64.fi', 'rax = rdi + rsi', ('--max', '2', '--rank', 'throughput'))
    rsize = run_synth('lib/x64.fi', 'rax = rdi + rsi', ('--max', '2', '--rank', 'size'))
    if rlat.returncode != 0 or len(rlat.stdout.strip().splitlines()) != 2:
        fails.append(('x64 rank=latency beats slow-lea', f'rc={rlat.returncode} out={rlat.stdout!r}'))
    if rtp.returncode != 0 or not rtp.stdout.strip().startswith('lea '):
        fails.append(('x64 rank=throughput picks 1-uop lea', f'rc={rtp.returncode} out={rtp.stdout!r}'))
    if rsize.returncode != 0 or not rsize.stdout.strip().startswith('lea '):
        fails.append(('x64 rank=size picks 4B lea', f'rc={rsize.returncode} out={rsize.stdout!r}'))

    # Known @cost strictly beats undetermined (even if undetermined is fewer bytes): synthetic fixture
    with tempfile.TemporaryDirectory() as td:
        fix = os.path.join(td, 'cost_fix.fi')
        with open(fix, 'w') as f:
            f.write(
                'state reg[4]\n'
                'let r0 : reg = 0\n'
                'let r1 : reg = 1\n'
                'rule fast_uncosted d:reg, s:reg => emit 1, 0x01\n'
                'means d = s\n'
                '@cost 2\n'
                'rule costed_op d:reg, s:reg => emit 2, 0x0202\n'
                'means d = s\n'
            )
        rc = subprocess.run([FIATM, 'synth', fix, 'r0 = r1', '--max', '1', '--limit', '2', '--rank', 'cost'],
                            capture_output=True, text=True)
        rs = subprocess.run([FIATM, 'synth', fix, 'r0 = r1', '--max', '1', '--limit', '2', '--rank', 'size'],
                            capture_output=True, text=True)
        if rc.returncode != 0 or 'cost=2' not in rc.stdout or 'cost=undetermined' not in rc.stdout:
            fails.append(('cost vs undetermined', f'rc={rc.returncode} out={rc.stdout!r} err={rc.stderr!r}'))
        elif rc.stdout.index('cost=2') > rc.stdout.index('cost=undetermined'):
            fails.append(('cost vs undetermined order', f'undetermined beat cost=2: {rc.stdout!r}'))
        if rs.returncode != 0 or rs.stdout.index('fast_uncosted') > rs.stdout.index('costed_op'):
            fails.append(('size ignores undetermined', f'rc={rs.returncode} out={rs.stdout!r}'))

    # `--emit-rule` produces a valid Fiat rule with @cost <lat> uops=<U> and @proven that assembles when invoked
    r = run_synth('lib/x64.fi', 'rax = rdi ^ rsi', ('--max', '2', '--emit-rule', 'synth_xor3'))
    if r.returncode != 0 or '@cost 1 uops=2' not in r.stdout or '@proven' not in r.stdout or 'rule synth_xor3' not in r.stdout:
        fails.append(('emit-rule format', f'rc={r.returncode} out={r.stdout!r}'))
    else:
        raw, err = assemble_seq('lib/x64.fi', r.stdout + '\nsynth_xor3\n')
        if err or not raw:
            fails.append(('emit-rule assemble', f'failed: {err}'))

    # Determinism: two runs produce byte-identical output
    r1 = run_synth('lib/rv64.fi', 'x10 = (x11 + x12) ^ x13', ('--max', '2'))
    r2 = run_synth('lib/rv64.fi', 'x10 = (x11 + x12) ^ x13', ('--max', '2'))
    if r1.returncode != 0 or r1.stdout != r2.stdout:
        fails.append(('determinism', f'{r1.stdout!r} != {r2.stdout!r}'))

    total = len(POSITIVE_CASES) + 8
    if fails:
        for name, why in fails:
            print(f'FAIL {name}: {why}', file=sys.stderr)
        print(f'synthcheck: {total - len(fails)}/{total} passed', file=sys.stderr)
        sys.exit(1)
    print(f'synthcheck: {total}/{total} passed (rv64, a64, x64 Tier 1 + Tier 2, latency/throughput/size, frame conditions, emit-rule, determinism)')


if __name__ == '__main__':
    main()
