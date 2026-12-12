#!/usr/bin/env python3
"""Prove a lift (#128): every Lira statement `fiatm lift` printed equals the native window it came from.

`build/fiatm lift` picks each Lira statement because it agrees with the native code on sampled states; sampling
does not prove. This check does, with Z3, for every window: the native bytes run symbolically from their rules'
meanings (`tools/mmodel.py`), the Lira statement from its portable meaning (`prove.SPEC_FROM_MEANINGS`), and the
two must agree on every register, memory and the next pc, for all inputs the Lira statement defines. Flags are
not Lira state (the lifter checks they are dead after each window), and neither is the stack-pointer scalar.

Usage:
  python3 tools/lift_check.py x64|a64|rv64 IMAGE [BASE_HEX]     lifts with build/fiatm, then proves each window
"""
import os
import re
import subprocess
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(TOOLS)
sys.path.insert(0, TOOLS)
import means as mn  # noqa: E402
import mmodel  # noqa: E402
import prove  # noqa: E402

FIATM = os.path.join(ROOT, 'build', 'fiatm')
FLAGS = {'x64': {'cf', 'pf', 'af', 'zf', 'sf', 'of'}, 'a64': {'nf', 'zf', 'cf', 'vf'}, 'rv64': set()}


def lift(arch, code, base=0x400000):
    """Lira text from `fiatm lift`; raises ValueError with its reason when it refuses."""
    import tempfile
    with tempfile.NamedTemporaryFile(suffix='.bin') as f:
        f.write(code)
        f.flush()
        r = subprocess.run([FIATM, 'lift', arch, f.name, f'{base:x}'], capture_output=True, text=True)
    if r.returncode:
        raise ValueError(r.stderr.strip())
    return r.stdout


def windows(lira, end):
    """(origin, end, statement) per Lira statement: its labels name the native statements it lifts."""
    out, labels = [], []
    for line in lira.splitlines():
        m = re.fullmatch(r'L_([0-9a-f]+):', line.strip())
        if m:
            labels.append(int(m.group(1), 16))
        elif line.strip():
            out.append([labels[0], None, re.sub(r'\bL_([0-9a-f]+)\b', lambda x: str(int(x.group(1), 16)), line.strip())])
            labels = []
    for k, w in enumerate(out):
        w[1] = out[k + 1][0] if k + 1 < len(out) else end
    return [tuple(w) for w in out]


def solve(formula):
    names = sorted(set(re.findall(r'\binit_\w+', formula)) - {'init_mem'})
    smt = ['(set-logic QF_ABV)', '(declare-const init_mem (Array (_ BitVec 64) (_ BitVec 8)))',
           *(f'(declare-const {n} (_ BitVec 64))' for n in names), *mmodel.undef_decls(formula),
           f'(assert {formula})', '(check-sat)']
    out = subprocess.run(['z3', '-t:5000', '-smt2', '-in'], input='\n'.join(smt) + '\n', capture_output=True,
                         text=True, check=True).stdout.strip()
    if out not in ('sat', 'unsat', 'unknown'):
        raise ValueError(f'unexpected Z3 output: {out}')
    return out


def proves(arch, piece, stmt, origin, end):
    """None when Z3 proves the statement equal to the native bytes piece at origin, else the reason."""
    model = prove.ARCH_INFO[arch][1]
    st = model(piece, end, origin)
    writes, mem, next_pc, assumes = prove.SPEC_FROM_MEANINGS[arch].expect(stmt, origin, end)
    diffs = []
    for i in range(prove.ARCH_INFO[arch][2]):
        if i == model.zero_reg:
            continue
        want, got = writes.get(i, f'init_r{i}'), st.r(i)
        if got != want:
            diffs.append(f'(distinct {got} {want})')
    if st.mem != mem:
        diffs.append(f'(distinct {st.mem} {mem})')
    if st.cond_pc != next_pc:
        diffs.append(f'(distinct {st.cond_pc} {mn.Smt.term(next_pc) if isinstance(next_pc, int) else next_pc})')
    for n, v in st.scalars.items():
        if n not in FLAGS[arch] and n != model.sp_scalar and v != f'init_{n}':
            diffs.append(f'(distinct {v} init_{n})')
    if st.trap_when:
        diffs.append(st.trap_when)
    if not diffs:
        return None
    r = solve(f'(and true {" ".join(assumes)} (or false {" ".join(diffs)}))')
    return None if r == 'unsat' else f'Z3: {r}'


def check(arch, code, base, lira):
    """Failures (statement, reason) of the lift lira of code at base; empty when every window is proved."""
    bad = []
    for origin, end, stmt in windows(lira, base + len(code)):
        why = proves(arch, code[origin - base:end - base], stmt, origin, end)
        if why:
            bad.append((f'{stmt} at {origin:#x}', why))
    return bad


if __name__ == '__main__':
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    arch, code = sys.argv[1], open(sys.argv[2], 'rb').read()
    base = int(sys.argv[3], 16) if len(sys.argv) > 3 else 0x400000
    try:
        lira = lift(arch, code, base)
    except ValueError as e:
        sys.exit(str(e))
    bad = check(arch, code, base, lira)
    for stmt, why in bad:
        print(f'FAIL {stmt}: {why}', file=sys.stderr)
    n = len(windows(lira, base + len(code)))
    print(f'lift {arch}: {n - len(bad)}/{n} statements proved')
    sys.exit(1 if bad else 0)
