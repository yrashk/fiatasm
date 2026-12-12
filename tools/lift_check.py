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
    """(origin, end, statement, dead, stack, by_bytes) per window: its labels name the native statements it lifts,
    statement is its Lira, one statement per line; dead is the set of scratch registers the lifter found the window writes and nothing reads after it (`;
    dead t1 = reg[11]`), stack the bytes below the final stack pointer it leaves changed (`stack 16`), and by_bytes
    marks a statement with no meaning (`dev N`, `sys.*`) lifted because it assembles to the window's bytes."""
    out, labels = [], []
    for line in lira.splitlines():
        code, _, note = line.partition(';')
        m = re.fullmatch(r'L_([0-9a-f]+):', code.strip())
        if m:
            labels.append(int(m.group(1), 16))
        elif code.strip():
            stmt = re.sub(r'\bL_([0-9a-f]+)\b', lambda x: str(int(x.group(1), 16)), code.strip())
            if not labels and out:
                # a window lifted to several statements (#161): they follow its labels, one per line, the note last
                out[-1][2] += '\n' + stmt
                out[-1][3] |= {int(n) for n in re.findall(r'reg\[(\d+)\]', note)}
                stack = re.search(r'stack (\d+)', note)
                if stack:
                    out[-1][4] = int(stack.group(1))
                continue
            stack = re.search(r'stack (\d+)', note)
            out.append([labels[0], None, stmt, {int(n) for n in re.findall(r'reg\[(\d+)\]', note)},
                        int(stack.group(1)) if stack else 0, 'by bytes' in note])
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


def below_sp(mem, sp, n):
    """mem with the n bytes below sp put back as they were: below the stack pointer is not Lira state."""
    for k in range(1, n + 1):
        a = f'(bvsub {sp} {mn.Smt.term(k)})'
        mem = f'(store {mem} {a} (select init_mem {a}))'
    return mem


def vslots(lira):
    """{k: native register} for each slot v register v_k the lift names (`; v0 is reg[10]`, SPEC 7)."""
    return {int(k): int(j) for k, j in re.findall(r'^; v(\d+) is reg\[(\d+)\]$', lira, re.M)}


def proves(arch, piece, stmt, origin, end, dead=frozenset(), stack=0, slots=None, temps=None):
    """None when Z3 proves the statement equal to the native bytes piece at origin, else the reason. Registers in
    dead and the stack bytes below the final stack pointer may differ: the lifter found nothing reads them after
    the window. slots {k: j}: the Lira slot register v_k is native register j, before and after; temps: slot
    registers that stand for no native register, written before they are read."""
    model = prove.ARCH_INFO[arch][1]
    st = model(piece, end, origin)
    writes, mem, next_pc, assumes = prove.SPEC_FROM_MEANINGS[arch].expect(stmt, origin, end)
    for k, j in (slots or {}).items():
        def same(t, k=k, j=j):
            return re.sub(rf'\binit_vreg{k}\b', f'init_r{j}', t) if isinstance(t, str) else t
        v = writes.pop(('vreg', k), None)
        writes = {i: same(t) for i, t in writes.items()}
        if v is not None:
            writes[j] = same(v)
        mem, next_pc, assumes = same(mem), same(next_pc), [same(a) for a in assumes]
    for k in temps or ():                   # a temporary (`; v2 is a temporary`) carries nothing the code reads
        writes.pop(('vreg', k), None)
    if any(isinstance(i, tuple) for i in writes):
        return f'writes a v register the lift does not name: {sorted(i for i in writes if isinstance(i, tuple))}'
    if stack:
        sp = st.r(model.sp_reg)
        st.mem, mem = below_sp(st.mem, sp, stack), below_sp(mem, sp, stack)
    diffs = []
    for i in range(prove.ARCH_INFO[arch][2]):
        if i == model.zero_reg or i in dead:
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


def same_bytes(arch, piece, stmt, origin):
    """None when stmt assembles at origin with lib/lira-{arch}.fi to exactly piece, else the reason."""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        src, out = os.path.join(td, 'p.fi'), os.path.join(td, 'p.bin')
        with open(src, 'w') as f:
            f.write(f'include "{os.path.join(ROOT, "lib", f"lira-{arch}.fi")}"\norg {origin}\n{stmt}\n')
        r = subprocess.run([os.path.join(ROOT, 'build', 'fiat'), src, out], capture_output=True, text=True)
        if r.returncode:
            return f'does not assemble: {r.stderr.strip()}'
        got = open(out, 'rb').read()
    return None if got == piece else f'assembles to {got.hex()}, not {piece.hex()}'


def check(arch, code, base, lira):
    """Failures (statement, reason) of the lift lira of code at base; empty when every window is proved."""
    bad = []
    slots = vslots(lira)
    temps = {int(k) for k in re.findall(r'^; v(\d+) is a temporary$', lira, re.M)}
    for origin, end, stmt, dead, stack, by_bytes in windows(lira, base + len(code)):
        piece = code[origin - base:end - base]
        why = (same_bytes(arch, piece, stmt, origin) if by_bytes
               else proves(arch, piece, stmt, origin, end, dead, stack, slots, temps))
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
