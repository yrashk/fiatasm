#!/usr/bin/env python3
"""Formal SMT bit-vector equivalence prover for Fiat Lira lowering rules (Wave 7, #18).

Checks actual machine code emitted by Fiat for enumerated portable register
operands, shift counts, and sampled constants, offsets and branch targets.
Z3 checks equivalence with Lira over symbolic register values and memory for
each assembled case. The model assumes valid instruction and memory accesses.

Usage:
  python3 tools/prove.py [--arch x64|a64|rv64|all] [--with OVERLAY.fi] [--rule HEAD]

Z3 runs in PROVE_JOBS processes at once (default: one per CPU).
"""
import argparse
from collections import Counter, defaultdict, deque
from itertools import islice, product
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
from typing import NamedTuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_FIAT = os.path.join(ROOT, 'build', 'fiat')

# ---- Portable Lira register mappings ----

X64_LIRA = {
    'r0': 7, 'r1': 6, 'r2': 2, 'r3': 1, 'r4': 8, 'r5': 9, 'r6': 0,
    's0': 3, 's1': 5, 's2': 12, 's3': 13, 's4': 14, 'ctx': 15,
}
A64_LIRA = {
    'r0': 0, 'r1': 1, 'r2': 2, 'r3': 3, 'r4': 4, 'r5': 5, 'r6': 6,
    's0': 19, 's1': 20, 's2': 21, 's3': 22, 's4': 23, 'ctx': 28,
}
RV64_LIRA = {
    'r0': 10, 'r1': 11, 'r2': 12, 'r3': 13, 'r4': 14, 'r5': 15, 'r6': 16,
    's0': 18, 's1': 19, 's2': 20, 's3': 21, 's4': 22, 'ctx': 23,
}

# Virtual registers (SPEC 7, lib/lira-v.fi): a native register where the target has a free one, else slot k of the
# frame in the ctx block. A slot v_k is the Lira register `init_vreg{k}` and the native word at ctx + VFRAME + 8k.
V_NATIVE = {'x64': {}, 'a64': {f'v{k}': 7 + k for k in range(9)},
            'rv64': dict(zip(('v0', 'v1', 'v2', 'v3', 'v4', 'v5'), (7, 17, 28, 29, 30, 31)))}
V_SLOTS = {arch: {f'v{k}': k for k in range(16) if f'v{k}' not in V_NATIVE[arch]} for arch in V_NATIVE}
VSAVE, VFRAME, VEND = 0x758, 0x780, 0x800
CTX_AT = 0x100000                       # where proofs of slot lowerings put ctx (state_mismatch)


# ---- SMT-LIB2 bit-vector helpers ----

def bv64(v):
    return f'#x{v & 0xFFFFFFFFFFFFFFFF:016x}'

def load_le(mem, addr, nbytes):
    parts = [f'(select {mem} (bvadd {addr} {bv64(i)}))' for i in range(nbytes - 1, -1, -1)]
    val = parts[0] if len(parts) == 1 else f'(concat {" ".join(parts)})'
    if nbytes < 8:
        return f'((_ zero_extend {(8 - nbytes) * 8}) {val})'
    return val

def store_le(mem, addr, val, nbytes):
    m = mem
    for i in range(nbytes):
        byte = f'((_ extract {i * 8 + 7} {i * 8}) {val})'
        m = f'(store {m} (bvadd {addr} {bv64(i)}) {byte})'
    return m

# No target has a hand-written model: its rules run backwards decode the bytes and their meanings
# (SPEC 15, checked against emulators by tools/mcheck.py) execute them.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mmodel  # noqa: E402
decode_rv64 = mmodel.Model(os.path.join(ROOT, 'lib', 'rv64.fi'), 32, sp_reg=2, zero_reg=0)
# AArch64's register 31 is XZR or SP by encoding; the meanings keep SP as the scalar `sp`, shown here as register 31
decode_a64 = mmodel.Model(os.path.join(ROOT, 'lib', 'a64.fi'), 32, sp_reg=31, sp_scalar='sp')
decode_x64 = mmodel.Model(os.path.join(ROOT, 'lib', 'x64.fi'), 16, sp_reg=4)

ARCH_INFO = {
    'x64':  (X64_LIRA,  decode_x64,  16, 4,  8),
    'a64':  (A64_LIRA,  decode_a64,  32, 31, 16),
    'rv64': (RV64_LIRA, decode_rv64, 32, 2,  16),
}


def call_boundary(decode, code, start, stride=1):
    """Decode through an out-of-line transfer in a call with an inline continuation."""
    for size in range(stride, len(code) + 1, stride):
        try:
            state = decode(code[:size], start + size, start)
        except (ValueError, NotImplementedError, IndexError, KeyError, struct.error):
            continue
        if state.cond_pc != bv64(start + size):
            return size, state
    raise ValueError('call lowering has no out-of-line control transfer')


# ---- Independent Lira specification and proof inputs ----

ALU = dict(zip(('add', 'sub', 'and', 'or', 'xor', 'mul'),
               ('bvadd', 'bvsub', 'bvand', 'bvor', 'bvxor', 'bvmul')))
COMPARE = dict(zip(('jeq', 'jne', 'jlt', 'jge', 'jle', 'jgt', 'jb', 'jae'),
                   ('=', 'distinct', 'bvslt', 'bvsge', 'bvsle', 'bvsgt', 'bvult', 'bvuge')))
SHIFTS = dict(zip(('shl', 'shr', 'sar'), ('bvshl', 'bvlshr', 'bvashr')))
CSET = ('cset.eq', 'cset.ne', 'cset.lt', 'cset.ge', 'cset.le', 'cset.gt', 'cset.b', 'cset.ae')
SHIFTV = ('shlv', 'shrv', 'sarv')
CSET_LITERALS = (-(1 << 63), -129, -1, 0, 4095, 4096, 0x123456789ABCDEF0)
LOAD = {'ld': 8, 'ld4': 4, 'ld1': 1}
STORE = {'st': 8, 'st4': 4, 'st1': 1}
LINK = {'a64': 30, 'rv64': 1}
IMMEDIATES = (
    -(1 << 63), -(1 << 32), -(1 << 31) - 1, -(1 << 31), -65537, -65536,
    -4096, -2049, -2048, -129, -128, -1, 0, 1, 127, 128, 2047, 2048,
    4095, 4096, 65535, 65536, (1 << 31) - 2049, (1 << 31) - 2048,
    (1 << 31) - 1, 1 << 31, (1 << 32) - 1, 1 << 32, 0x123456789ABCDEF0,
    (1 << 63) - 1,
)
OFFSETS = (-40000, -2049, -2048, -257, -256, -129, -128, -1, 0, 1, 8,
           127, 128, 255, 256, 2047, 2048, 4095, 4096, 16380, 16384, 32760, 32768, 40000)
SHORT_TARGETS = (-128, 32, 128)
FAR_TARGET = {'x64': 512, 'a64': 1 << 21, 'rv64': 8192}

# Host services need a contract for code outside the assembled instruction.
SYSCALLS = ('sys.read', 'sys.write', 'sys.close', 'sys.exit', 'sys.open', 'sys.mmap')


def inputs(arch):
    regs = ARCH_INFO[arch][0]
    for op in (*ALU, 'div', 'rem', 'mov'):
        for dst, src in product(regs, repeat=2):
            yield op, (dst, src)
    for op in ('set', *ALU):
        for dst, imm in product(regs, IMMEDIATES):
            yield op, (dst, imm)
    for op in (*LOAD, *STORE):
        offsets = OFFSETS + (-(1 << 40), 1 << 40)
        pair_offsets = (0, -1, 40000)
        if arch == 'x64':
            offsets += (-(1 << 31) - 1, -(1 << 31), (1 << 31) - 1, 1 << 31)
            pair_offsets += (1 << 40,)
        # All register pairs in each addressing form, plus boundary offsets.
        for dst, base in product(regs, repeat=2):
            for off in pair_offsets:
                yield op, (dst, base, off)
        for off in offsets:
            if off not in pair_offsets:
                yield op, ('r0', 'r1', off)
    for op in SHIFTS:
        for dst, count in product(regs, range(1, 64)):
            yield op, (dst, count)
    for op in COMPARE:
        for lhs, rhs in product(regs, regs):
            for delta in (32, -FAR_TARGET[arch], FAR_TARGET[arch]):
                yield op, (lhs, rhs, delta)
        for rhs in IMMEDIATES:
            for lhs in regs:
                yield op, (lhs, rhs, 32)
            yield op, ('r0', rhs, FAR_TARGET[arch])
    for op in CSET:
        yield from ((op, args) for args in cset_operands(arch))
    for op in SHIFTV:
        for dst, count in product(regs, repeat=2):
            yield op, (dst, count)
    for op in ('push', 'pop', 'getsp', 'callr'):
        for reg in regs:
            yield op, (reg,)
    for op in ('lea', 'jmp', 'call'):
        deltas = SHORT_TARGETS + (-FAR_TARGET[arch], FAR_TARGET[arch])
        if op == 'lea':
            if arch == 'a64':
                deltas = SHORT_TARGETS + (-(1 << 20), (1 << 20) - 1, -1, 1)
            elif arch == 'rv64':
                deltas += (-0x80000801, -0x80000800, -0x800007ff, 0x7ffff7ff, 0x7ffff800, 0x80000000,
                           -(1 << 40), 1 << 40)
            for reg, delta in product(regs, deltas):
                yield op, (reg, delta)
        else:
            for delta in deltas:
                yield op, (delta,)
    for op in ('begin', 'return', 'c.enter', 'c.leave', 'c.ret0'):
        yield op, ()
    yield from v_inputs(arch)


def v_inputs(arch):
    """Each statement with v registers in each operand position: slots alone, two slots, one slot twice, a slot
    beside the s-registers it would borrow (every borrow choice of lib/lira-v.fi), and a native v."""
    slot, slot2 = 'v15', 'v14'
    native = next(iter(V_NATIVE[arch]), None)
    pairs = [(slot, 'r1'), ('r1', slot), (slot, slot2), (slot, slot), (slot, 's4'), ('s4', slot), ('s3', slot)]
    if native:
        pairs += [(native, 'r1'), ('r1', native), (native, slot)]
    for op in (*ALU, 'div', 'rem', 'mov', *SHIFTV):
        yield from ((op, args) for args in pairs)
    for op in ('set', *ALU):
        for imm in (0, -1, 4096, 0x123456789ABCDEF0):
            yield op, (slot, imm)
            if native:
                yield op, (native, imm)
    for op in SHIFTS:
        for count in (1, 63):
            yield op, (slot, count)
    for op in (*LOAD, *STORE):
        for (a, b), off in product(pairs, (8, -2048, 1 << 40)):
            yield op, (a, b, off)
    for op in COMPARE:
        for lhs, rhs in pairs:
            yield op, (lhs, rhs, 32)
        for imm in (0, 4096, 0x123456789ABCDEF0):
            yield op, (slot, imm, 32)
    for op in CSET:
        for args in ((slot, 'r1', 'r2'), ('r1', slot, 'r2'), ('r1', 'r2', slot), (slot, slot, slot2),
                     (slot, 's4', 's3'), ('s4', slot, 's3'), ('s4', 's3', slot), (slot, 'r1', 4096),
                     ('r1', slot, 0x123456789ABCDEF0), (slot, slot2, -1)):
            yield op, args
        if native:
            yield op, (native, slot, 'r1')
    for op in ('push', 'pop', 'getsp', 'callr'):
        yield op, (slot,)
        if native:
            yield op, (native,)
    if native:
        yield 'lea', (native, 32)
    yield 'lea', (slot, 32)


def cset_operands(arch):
    """Every register pair (a, x) with d equal to a, to x and to neither, then constants with d equal
    to a and not: every equality pattern of d, a and x."""
    regs = list(ARCH_INFO[arch][0])
    for lhs, rhs in product(regs, repeat=2):
        other = next(r for r in regs[regs.index(lhs) + 1:] + regs if r not in (lhs, rhs))
        for dst in dict.fromkeys((lhs, rhs, other)):
            yield dst, lhs, rhs
    for lhs, rhs in product(regs, CSET_LITERALS):
        yield lhs, lhs, rhs
        yield regs[(regs.index(lhs) + 1) % len(regs)], lhs, rhs


def statement(op, args, label):
    if op in LOAD:
        dst, base, off = args
        return f'{op} {dst}, [{base} + {off}]'
    if op in STORE:
        src, base, off = args
        return f'{op} [{base} + {off}], {src}'
    if op in COMPARE or op in ('lea', 'jmp', 'call'):
        args = (*args[:-1], f'{label} + {args[-1]}')
    return ' '.join((op, ', '.join(map(str, args)))).rstrip()


# Lira statements are specified by meanings: lib/lira-means.fi and the ABI meanings in lib/lira-{arch}.fi.
# x86-64 Lira shares heads with native rules (push, pop, call), so it takes only the portable meanings.
SPEC_FROM_MEANINGS = {
    'x64': mmodel.Spec(os.path.join(ROOT, 'lib', 'lira-x64.fi'), os.path.join(ROOT, 'lib', 'lira-means.fi'),
                       portable=True),
    'rv64': mmodel.Spec(os.path.join(ROOT, 'lib', 'lira-rv64.fi'), os.path.join(ROOT, 'lib', 'lira-means.fi')),
    'a64': mmodel.Spec(os.path.join(ROOT, 'lib', 'lira-a64.fi'), os.path.join(ROOT, 'lib', 'lira-means.fi'),
                       sp_scalar='sp', sp_reg=31),
}
# The proof assumes Lira code pointers are instruction-aligned; JALR clears bit 0 of its target.
ALIGNED_TARGETS = {'rv64': ('callr', 'return', 'c.leave', 'c.ret0')}   # AArch64 BR/BLR/RET keep every bit


def expected(arch, op, args, origin, end):
    if arch in SPEC_FROM_MEANINGS:
        writes, mem, next_pc, assumes = SPEC_FROM_MEANINGS[arch].expect(statement(op, args, str(origin)), origin, end)
        if op in ALIGNED_TARGETS.get(arch, ()):
            assumes.append(f'(= (bvand {next_pc} {bv64(3)}) {bv64(0)})')
        return writes, mem, next_pc, assumes
    raise ValueError(f'no meanings for {arch}')


# ---- Assemble batches, pair actual bytes with SMT queries, and trace coverage ----

def assemble_programs(library, programs, fiat, overlay=None, trace=False):
    lines = [f'include "{library}"']
    source_lines = []
    for index, program in enumerate(programs):
        label = f'proof{index}'
        lines.append(f'{label}:')
        source_lines.append(len(lines) + 1)
        lines.extend(program.splitlines())
    lines.append('proof_end:')
    with tempfile.TemporaryDirectory() as td:
        source, binary, names, events = (Path(td, name) for name in ('proof.fi', 'out', 'names', 'trace'))
        source.write_text('\n'.join(lines) + '\n')
        cmd = [fiat, '--names', names]
        if trace:
            cmd += ['--trace', events]
        if overlay:
            cmd += ['--with', overlay]
        result = subprocess.run([*cmd, source, binary], capture_output=True, text=True)
        if result.returncode:
            raise ValueError(result.stderr.strip() or result.stdout.strip())
        offsets = {}
        with names.open() as file:
            for line in file:
                name, value, *_ = line.split()
                if name.startswith('proof'):
                    offsets[name] = int(value)
        raw = binary.read_bytes()
        # Count only the final settling round. Earlier rounds may speculate on arms.
        coverage = defaultdict(set)
        if trace:
            index_by_line = {line: i for i, line in enumerate(source_lines)}
            parents = {}
            round_number = 0
            with events.open() as file:
                for line in file:
                    ev = json.loads(line)
                    if ev['round'] != round_number:
                        round_number = ev['round']
                        parents.clear()
                        coverage.clear()
                    if ev['kind'] == 'cell':
                        if ev['file'] == str(source) and ev['line'] in index_by_line:
                            parents[ev['id']] = index_by_line[ev['line']]
                    elif ev['parent'] in parents:
                        index = parents[ev['parent']]
                        parents[ev['id']] = index
                        coverage[index].add((ev['file'], ev['line'], ev['arm']))
    starts = [offsets[f'proof{i}'] for i in range(len(programs))] + [offsets['proof_end']]
    return [(raw[start:end], start, coverage[i])
            for i, (start, end) in enumerate(zip(starts, starts[1:]))]


def assemble(arch, statements, fiat, overlay=None, trace=False):
    programs = [statement(op, args, f'proof{i}') for i, (op, args) in enumerate(statements)]
    return assemble_programs(Path(ROOT, 'lib', f'lira-{arch}.fi'), programs, fiat, overlay, trace)


def mismatch(arch, op, args, code, origin):
    _, decode, _, _, _ = ARCH_INFO[arch]
    end = origin + len(code)
    frame = None
    if any(a in V_SLOTS[arch] for a in args if isinstance(a, str)):
        frame = ([V_SLOTS[arch][a] for a in dict.fromkeys(args) if isinstance(a, str) and a in V_SLOTS[arch]], [])
        if op in LOAD or op in STORE:
            regs = ARCH_INFO[arch][0]
            base = args[1]
            index = {**regs, **V_NATIVE[arch]}
            frame[1].append((f'init_vreg{V_SLOTS[arch][base]}' if base in V_SLOTS[arch] else f'init_r{index[base]}',
                          args[2], {**LOAD, **STORE}[op]))
    # Each slot a statement names starts as its word in the frame: stored before the code, so the code's loads of it
    # give the register's own term back.
    ctx = f'init_r{ARCH_INFO[arch][0]["ctx"]}'
    st = decode(code, end, origin, stores=[(f'(bvadd {ctx} {bv64(VFRAME + 8 * k)})', 8, f'init_vreg{k}')
                                           for k in (frame[0] if frame else ())])
    return state_mismatch(arch, st, expected(arch, op, args, origin, end),
                          watch_link=True, allow_spills=arch == 'x64' and op in ('div', 'rem'), frame=frame)


def outside(addr, lo, size, n):
    """[addr, addr + n) misses [lo, lo + size), without wrapping."""
    return f'(and (bvuge (bvsub {addr} {lo}) {bv64(size)}) (bvuge (bvsub {lo} {addr}) {bv64(n)}))'


def state_mismatch(arch, st, want_state, watch_link=False, allow_spills=False, frame=None):
    """frame: None, or (the slots a statement names, its program accesses [(base term, offset, bytes)]). Then each
    named slot is its word in the ctx block, before (st starts with it stored, see mismatch) and after; memory agrees elsewhere but in the save slots, so the
    other slots are unchanged; and the program and the stack (64 bytes either side of sp) do not touch the frame or
    its save slots, which are not program memory (lib/lira-v.fi). ctx is one page-aligned value: the lowering
    never writes ctx and reaches the frame only as ctx plus a constant, and every other register and memory stays
    free, so each place of the frame relative to the program's addresses is still covered. A symbolic ctx makes
    Z3 time out on the adders."""
    regs, _, _, sp, _ = ARCH_INFO[arch]
    writes, mem, next_pc, assumes = want_state
    vwrites = {k: v for k, v in writes.items() if isinstance(k, tuple)}
    writes = {k: v for k, v in writes.items() if not isinstance(k, tuple)}
    watched = set(regs.values()) | set(V_NATIVE[arch].values()) | {sp} | writes.keys()
    if watch_link and arch in LINK:
        watched.add(LINK[arch])
    checks = [(st.r(reg), writes.get(reg, f'init_r{reg}')) for reg in sorted(watched)]
    probes = []
    if frame is not None:
        ctx = f'init_r{regs["ctx"]}'
        lo = f'(bvadd {ctx} {bv64(VSAVE)})'
        slots, accesses = frame
        assumes = [*assumes, f'(= {ctx} {bv64(CTX_AT)})', outside(f'(bvsub init_r{sp} {bv64(64)})', lo, VEND - VSAVE, 128),
                   *(outside(f'(bvadd {base} {bv64(off)})', lo, VEND - VSAVE, n) for base, off, n in accesses)]
        probes.append(outside('probe_addr', lo, VFRAME - VSAVE, 1))
        for k in slots:
            at = f'(bvadd {ctx} {bv64(VFRAME + 8 * k)})'
            checks.append((load_le(st.mem, at, 8), vwrites.get(('vreg', k), f'init_vreg{k}')))
            probes.append(outside('probe_addr', at, 8, 1))
    if allow_spills:
        # Allow exactly the two spill slots immediately below the incoming SP.
        probes.append(f'(bvuge (bvsub probe_addr (bvsub init_r{sp} {bv64(16)})) {bv64(16)})')
    if probes:
        assumes = [*assumes, *probes]
        checks.append((f'(select {st.mem} probe_addr)', f'(select {mem} probe_addr)'))
    else:
        checks.append((st.mem, mem))
    checks.append((st.cond_pc, next_pc))
    diffs = [f'(distinct {actual} {want})' for actual, want in checks if actual != want]
    if getattr(st, 'trap_when', None):
        diffs.append(st.trap_when)          # a trap the statement's assumptions do not rule out is a mismatch
    if not diffs:
        return 'false'
    return f'(and true {" ".join(assumes)} (or false {" ".join(diffs)}))'


def prove_case(arch, asm_str, spec_fn, fiat=DEFAULT_FIAT, overlay=None, preamble=''):
    """Check one optimizer case, including bootstrap assembly and a source preamble."""
    regs, decode, _, sp, _ = ARCH_INFO[arch]
    library = Path(ROOT, 'lib', f'lira-{arch}.fi')
    with tempfile.TemporaryDirectory() as td:
        source, binary = Path(td, 'case.fi'), Path(td, 'out')
        source.write_text(f'include "{library}"\n{preamble}{asm_str}\nemit 4, 0\ntarget:\n')
        cmd = [fiat, '--with', overlay] if overlay else [fiat]
        result = subprocess.run([*cmd, source, binary], capture_output=True, text=True)
        if result.returncode:
            return False, f'assemble error: {result.stderr.strip() or result.stdout.strip()}'
        code = binary.read_bytes()[:-4]
    try:
        st = decode(code, len(code))
        formula = state_mismatch(arch, st, spec_fn(arch, regs, sp, len(code)),
                                 allow_spills=arch == 'x64' and asm_str.startswith(('div ', 'rem ')))
        verdict, = solve(arch, [formula])
    except (ValueError, NotImplementedError, KeyError, IndexError, struct.error, subprocess.SubprocessError) as err:
        return False, f'proof error ({code.hex()}): {err}'
    return verdict == 'unsat', f'{verdict} ({code.hex()})'


# Z3 runs on chunks of a batch's formulas at once, one process each: the answers are per formula, so they do not
# depend on the chunking, and the slow cases (x86-64 div and rem, about 0.6 s each) spread over the CPUs.
SOLVE_CHUNK = 8
SOLVE_JOBS = int(os.environ.get('PROVE_JOBS') or 0) or (
    len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else os.cpu_count() or 1)
_SOLVERS = []


def solve(arch, formulas):
    return solve_later(arch, formulas)()


def solve_later(arch, formulas):
    """Start solving; the result is a function that waits for the answers (in order)."""
    _, _, nregs, _, _ = ARCH_INFO[arch]
    preamble = ['(set-logic QF_ABV)']
    preamble.extend(f'(declare-const init_r{i} (_ BitVec 64))' for i in range(nregs))
    preamble.extend(f'(declare-const init_vreg{k} (_ BitVec 64))' for k in range(16))
    preamble.extend(['(declare-const init_mem (Array (_ BitVec 64) (_ BitVec 8)))',
                     '(declare-const probe_addr (_ BitVec 64))'])

    timeout = 5000          # ms per formula

    def run(chunk):
        smt = list(preamble)
        for formula in chunk:
            # a statement with slot v registers (lib/lira-v.fi) runs three or more times the instructions
            limit = 6 * timeout if 'init_vreg' in formula else timeout
            smt.extend(['(push)', f'(set-option :timeout {limit})', *mmodel.undef_decls(formula),
                        f'(assert {formula})', '(check-sat)', '(pop)'])
        result = subprocess.run(['z3', '-smt2', '-in'], input='\n'.join(smt) + '\n',
                                capture_output=True, text=True, check=True)
        answers = result.stdout.splitlines()
        if len(answers) != len(chunk) or any(a not in ('sat', 'unsat', 'unknown') for a in answers):
            raise ValueError(f'unexpected Z3 output: {result.stdout}{result.stderr}')
        return answers

    chunks = [formulas[i:i + SOLVE_CHUNK] for i in range(0, len(formulas), SOLVE_CHUNK)]
    if len(chunks) <= 1 or SOLVE_JOBS <= 1:
        answers = run(formulas)
        return lambda: answers
    if not _SOLVERS:
        from concurrent.futures import ThreadPoolExecutor
        _SOLVERS.append(ThreadPoolExecutor(SOLVE_JOBS))
    futures = [_SOLVERS[0].submit(run, chunk) for chunk in chunks]
    return lambda: [answer for future in futures for answer in future.result()]


class RequiredArm(NamedTuple):
    pattern: str
    operands: frozenset[tuple[str, tuple]] = frozenset()


def inherited_native_operands(arch):
    """The portable operand domains, independent of the generated test cases."""
    regs = ARCH_INFO[arch][0]
    alu = ('add', 'sub', 'and', 'or', 'xor', 'mul')
    x64_binary = ('mov', 'add', 'sub', 'and', 'or', 'xor')
    shifts = ('shl', 'shr', 'sar')
    register_pairs = tuple(product(regs, repeat=2))
    shift_operands = tuple(product(regs, range(1, 64)))
    single_registers = tuple((reg,) for reg in regs)
    operands = {
        **dict.fromkeys(('mov', *alu, 'div', 'rem'), register_pairs),
        **dict.fromkeys(shifts, shift_operands),
        **dict.fromkeys(('push', 'pop', 'getsp', 'callr'), single_registers),
    }
    # Empty entries require trace evidence. The direct call encoders have
    # separate symbolic displacement proofs in spikes/prove_branches.py.
    uses = {
        'x64': {
            **{f'rule {op} d:reg, s:reg': (op,) for op in x64_binary},
            'rule imul d:reg, s:reg': ('mul',),
            **{f'rule {op} d:reg, n': (op,) for op in shifts},
            'rule push r:reg': ('push',),
            'rule pop r:reg': ('pop',),
            'rule call t': (),
            'rule x.rr op, r, b': x64_binary,
        },
        'a64': {
            'rule mov d:reg, s:reg': ('mov',),
            **{f'rule {native} d:reg, n:reg, m:reg': (op,)
               for op, native in zip(alu, ('add', 'sub', 'and', 'orr', 'eor', 'mul'), strict=True)},
            'rule udiv d:reg, n:reg, m:reg': ('div', 'rem'),
            'rule msub d:reg, n:reg, m:reg, a:reg': ('rem',),
            'rule a.rrr op, d, n, m': ('mov', *alu, 'div', 'rem'),
            'rule lsl d:reg, s:reg, n': ('shl',),
            'rule lsr d:reg, s:reg, n': ('shr',),
            'rule asr d:reg, s:reg, n': ('sar',),
            'rule push r:reg': ('push',),
            'rule pop r:reg': ('pop',),
            'rule blr n:reg': ('callr',),
            'rule bl t': (),
        },
        'rv64': {
            **{f'rule {op} d:reg, a:reg, b:reg': (op,) for op in alu},
            'rule divu d:reg, a:reg, b:reg': ('div',),
            'rule remu d:reg, a:reg, b:reg': ('rem',),
            'rule rv.r f7, f3, op, d, s1, s2': (*alu, 'div', 'rem'),
            'rule addi d:reg, s:reg, v': ('mov', 'push', 'pop', 'getsp'),
            'rule rv.i f3, op, d, s1, imm': ('mov', 'push', 'pop', 'getsp', 'callr'),
            'rule slli d:reg, s:reg, n': ('shl',),
            'rule srli d:reg, s:reg, n': ('shr',),
            'rule srai d:reg, s:reg, n': ('sar',),
            'rule rv.s f3, rs2, rs1, imm': ('push',),
            'rule sd [b:reg + o], s:reg': ('push',),
            'rule ld d:reg, [b:reg + o]': ('pop',),
            'rule jalr d:reg, s:reg, o': ('callr',),
            'rule rv.jal d, off': (),
            'rule jal d:reg, t': (),
        },
    }[arch]
    return {signature: frozenset((op, args) for op in operations for args in operands[op])
            for signature, operations in uses.items()}


def native_memory_operands(arch):
    """Require register pairs at offsets that exercise the native address paths."""
    loads = ('ld', 'ld4', 'ld1')
    stores = ('st', 'st4', 'st1')
    memory = (*loads, *stores)
    regs = ARCH_INFO[arch][0]
    offsets = (0, -1, 40000, 1 << 40) if arch == 'x64' else (0, -1, 40000)
    mnemonics = {
        'x64': ('mov', 'mov4', 'movzx1', 'mov', 'mov4', 'mov1'),
        'a64': ('ldr', 'ldr4', 'ldrb', 'str', 'str4', 'strb'),
        'rv64': ('ld', 'lwu', 'lbu', 'sd', 'sw', 'sb'),
    }[arch]

    def cases(operations, displacements=offsets):
        return frozenset((op, args) for op in operations for args in product(regs, regs, displacements))

    required = {}
    for op, mnemonic in zip(memory, mnemonics, strict=True):
        if op in loads:
            operands = 'd:reg, [b:reg + o]'
        elif arch == 'a64':
            operands = 's:reg, [b:reg + o]'
        else:
            operands = '[b:reg + o], s:reg'
        required[f'rule {mnemonic} {operands}', 0] = cases((op,))

    if arch == 'x64':
        wide = cases(memory, (1 << 40,))
        required.update({
            ('rule x.rm w, op, r, b, o', 0): cases(('ld', 'ld4', *stores)),
            ('rule x.sib b', 0): cases(memory),
            ('rule x.sib_rm w, op, r, b, i, s, o', 0): wide,
            ('rule lea d:reg, [b:reg + i:reg * s + o]', 0): wide,
        })
    elif arch == 'a64':
        # Scaled unsigned offset, unscaled signed offset, then materialized address.
        for arm, offset in enumerate((0, -1, 40000)):
            required['rule a.mem op, uop, sh, r, b, o', arm] = cases(memory, (offset,))
        required['rule a.rrr op, d, n, m', 0] = cases(memory, (40000,))
    else:
        wide = cases(memory, (40000,))
        required.update({
            ('rule rv.i f3, op, d, s1, imm', 0): cases(loads),
            ('rule rv.s f3, rs2, rs1, imm', 0): cases(stores),
            ('rule rv.r f7, f3, op, d, s1, s2', 0): wide,
            ('rule rv.u op, d, imm', 0): wide,
        })
    return required


def native_compare_operands(arch):
    """Require each comparison relation through its short and far native branch paths."""
    relations = ('jeq', 'jne', 'jlt', 'jge', 'jle', 'jgt', 'jb', 'jae')
    regs = ARCH_INFO[arch][0]
    far = FAR_TARGET[arch]
    literals = (-129, 0, 4095, 4096, 0x123456789ABCDEF0)
    register_cases = {op: frozenset((op, args) for args in product(regs, regs, (32, -far, far)))
                      for op in relations}
    immediate_args = (*product(regs, literals, (32,)), *product(('r0',), literals, (far,)))
    immediate_cases = {op: frozenset((op, args) for args in immediate_args) for op in relations}
    by_relation = {op: register_cases[op] | immediate_cases[op] for op in relations}
    register = frozenset().union(*register_cases.values())
    immediate = frozenset().union(*immediate_cases.values())
    cases = register | immediate
    short = frozenset(case for case in cases if case[1][2] == 32)
    long = cases - short

    if arch == 'x64':
        mnemonics = ('je', 'jne', 'jl', 'jge', 'jle', 'jg', 'jb', 'jae')
        return {
            **{(f'rule {mnemonic} t', 0): by_relation[op]
               for op, mnemonic in zip(relations, mnemonics, strict=True)},
            ('rule cmp d:reg, s:reg', 0): register,
            ('rule cmp d:reg, v', 0): immediate,
            ('rule x.rr op, r, b', 0): register,
            ('rule x.jcc cc, t', 0): short,
            ('rule x.jcc cc, t', 1): long,
        }
    if arch == 'a64':
        conditions = ('eq', 'ne', 'lt', 'ge', 'le', 'gt', 'lo', 'hs')
        return {
            **{(f'rule b.{condition} t', 0): by_relation[op]
               for op, condition in zip(relations, conditions, strict=True)},
            ('rule cmp n:reg, m:reg', 0): register,
            ('rule cmp n:reg, v', 0): immediate,
            ('rule a.rrr op, d, n, m', 0): register,
            ('rule a.bcc cc, t', 0): short,
            ('rule a.bcc cc, t', 1): long,
            ('rule b t', 0): long,
        }
    return {
        ('rule beq a:reg, b:reg, t', 0): by_relation['jeq'],
        ('rule bne a:reg, b:reg, t', 0): by_relation['jne'],
        ('rule blt a:reg, b:reg, t', 0): by_relation['jlt'] | by_relation['jgt'],
        ('rule bge a:reg, b:reg, t', 0): by_relation['jge'] | by_relation['jle'],
        ('rule bltu a:reg, b:reg, t', 0): by_relation['jb'],
        ('rule bgeu a:reg, b:reg, t', 0): by_relation['jae'],
        ('rule rv.bcc f3, s1, s2, t', 0): short,
        ('rule rv.bcc f3, s1, s2, t', 1): long,
        ('rule rv.b f3, s1, s2, off', 0): cases,
        ('rule rv.jal d, off', 0): long,
    }


def native_address_alu_control_operands(arch):
    """Require native address, immediate arithmetic, division and control-flow forms."""
    regs = ARCH_INFO[arch][0]
    literals = (-129, 0, 127, 128, 4096, 0x123456789ABCDEF0)
    returns = frozenset((op, ()) for op in ('return', 'c.leave', 'c.ret0'))

    def register_literals(op, values):
        return frozenset((op, args) for args in product(regs, values))

    if arch == 'x64':
        # Target offsets are relative to the first byte. The short JMP
        # displacement is relative to the end of the two-byte instruction.
        return {
            ('rule lea d:reg, t', 0): register_literals('lea', (-128, 32, 128, -512, 512)),
            **{(f'rule {op} d:reg, v', 0): register_literals(op, literals)
               for op in ('add', 'sub', 'and', 'or', 'xor')},
            ('rule div s:reg', 0): frozenset((op, args) for op in ('div', 'rem') for args in product(regs, regs)),
            ('rule jmp.short t', 0): frozenset(('jmp', (delta,)) for delta in (32, 128)),
            ('rule jmp.near t', 0): frozenset(('jmp', (delta,)) for delta in (-128, -512, 512)),
            ('rule ret', 0): returns,
        }
    if arch == 'a64':
        return {
            ('rule adr d:reg, t', 0): register_literals('lea', (32, -(1 << 20), (1 << 20) - 1)),
            **{(f'rule {op} d:reg, n:reg, v', 0): register_literals(op, literals) for op in ('add', 'sub')},
            ('rule ret', 0): returns,
        }
    return {
        ('rule auipc d:reg, imm', 0): register_literals('lea', (32, -0x80000801, 0x7ffff800, 1 << 40)),
        **{(f'rule {op}i d:reg, s:reg, v', 0): register_literals(op, (-2048, -129, 0, 127, 2047))
           for op in ('and', 'or', 'xor')},
    }


def native_cset_shift_operands(arch):
    """Require each compare-to-value relation and register shift through its native rules, with every
    aliasing pattern of d, a and x and every register pair of a shift, independent of `inputs`."""
    regs = ARCH_INFO[arch][0]
    regs_list = list(regs)
    register = []
    for lhs, rhs in product(regs_list, repeat=2):
        other = next(r for r in regs_list[regs_list.index(lhs) + 1:] + regs_list if r not in (lhs, rhs))
        register += [(lhs, lhs, rhs), (rhs, lhs, rhs), (other, lhs, rhs)]
    immediate = [(dst, lhs, rhs) for lhs, rhs in product(regs_list, (-(1 << 63), 0, 4096, 0x123456789ABCDEF0))
                 for dst in (lhs, regs_list[(regs_list.index(lhs) + 1) % len(regs_list)])]
    by_relation = {op: frozenset((op, args) for args in (*register, *immediate)) for op in CSET}
    every = frozenset().union(*by_relation.values())
    shifts = {op: frozenset((op, args) for args in product(regs, repeat=2)) for op in SHIFTV}

    def union(*ops):
        return frozenset().union(*(by_relation[op] for op in ops))

    if arch == 'x64':
        return {
            ('rule x.setcc cc, d', 0): every,
            ('rule x.0frr op2, r, b', 0): every,
            ('rule shl d:reg, "cl"', 0): shifts['shlv'],
            ('rule shr d:reg, "cl"', 0): shifts['shrv'],
            ('rule sar d:reg, "cl"', 0): shifts['sarv'],
        }
    if arch == 'a64':
        conditions = ('eq', 'ne', 'lt', 'ge', 'le', 'gt', 'lo', 'hs')
        return {
            **{(f'rule cset.{condition} d:reg', 0): by_relation[op]
               for op, condition in zip(CSET, conditions, strict=True)},
            ('rule a.cset cc, d', 0): every,
            ('rule lslv d:reg, n:reg, m:reg', 0): shifts['shlv'],
            ('rule lsrv d:reg, n:reg, m:reg', 0): shifts['shrv'],
            ('rule asrv d:reg, n:reg, m:reg', 0): shifts['sarv'],
        }
    return {
        ('rule slt d:reg, a:reg, b:reg', 0): union('cset.lt', 'cset.ge', 'cset.le', 'cset.gt'),
        ('rule sltu d:reg, a:reg, b:reg', 0): union('cset.ne', 'cset.b', 'cset.ae'),
        ('rule sltiu d:reg, s:reg, v', 0): by_relation['cset.eq'],
        ('rule xori d:reg, s:reg, v', 0): union('cset.ge', 'cset.le', 'cset.ae'),
        ('rule xor d:reg, a:reg, b:reg', 0): union('cset.eq', 'cset.ne'),
        ('rule sll d:reg, a:reg, b:reg', 0): shifts['shlv'],
        ('rule srl d:reg, a:reg, b:reg', 0): shifts['shrv'],
        ('rule sra d:reg, a:reg, b:reg', 0): shifts['sarv'],
    }


DECODE_ONLY = {
    'x64': ('rule x.mem r, b, o | (o == 0) & ((b&7) != 5)',
            'rule mov d:reg32, v | 1', 'rule mov d:reg32, v | d < 8'),
}
# Register classes portable Lira never lowers to (r0-r6 are full registers): an arm of a rule over one is a
# native form outside the lowering, checked by tools/mcheck.py (meanings) and spikes/isa_diff.py (encodings).
NATIVE_ONLY_CLASSES = {'a64': (':wreg',)}


def source_arms(arch):
    """Trace keys for each direct lowering arm and selected native encoder arms."""
    paths = [Path(ROOT, 'lib', f'lira-{arch}.fi'), Path(ROOT, 'lib', f'{arch}.fi'), Path(ROOT, 'lib', 'lira-v.fi')]
    native = {'x64': {'mov', 'x.mem', 'x.imm', 'jmp', 'x.jcc'},
              'a64': {'mov', 'a.imm', 'a.mem', 'a.bcc'},
              'rv64': {'li', 'rv.li32', 'rv.bcc'}}[arch]
    native_operands = {(signature, 0): operands for signature, operands in inherited_native_operands(arch).items()}
    for requirements in (native_memory_operands(arch), native_compare_operands(arch),
                         native_address_alu_control_operands(arch), native_cset_shift_operands(arch)):
        for arm, operands in requirements.items():
            native_operands[arm] = native_operands.get(arm, frozenset()) | operands
    entries = {}
    for path in paths:
        rule = None
        depth = 0
        for number, line in enumerate(path.read_text().splitlines(), 1):
            line = ' '.join(line.split(';', 1)[0].split())
            if line == 'rule' or line.startswith('rule '):
                signature = line.split('=>')[0].strip()
                if line.partition('=>')[2].strip().startswith('assert 0,'):
                    # A rejection, not a lowering (spikes/prove_check.py checks that it refuses).
                    rule = None
                    continue
                rule = (number, signature)
                entries[str(path), number, 0] = (signature, signature)
                arm = 0
                depth = int('=>' not in line)
            elif rule is not None and depth == 1 and line.startswith('|'):
                signature = rule[1]
                entries[str(path), rule[0], arm] = (signature, signature + ' ' + line.split('=>')[0].strip())
                arm += 1
            elif rule is not None and line.startswith('if '):
                depth += 1
            elif rule is not None and line == 'end':
                depth -= 1
                if depth == 0:
                    rule = None

    required = {}
    unmatched = set(native_operands)
    for key, (signature, pattern) in entries.items():
        path = Path(key[0])
        head = pattern.split()[1] if pattern != 'rule' else '<shape>'
        if path == paths[1]:
            arm = (signature, key[2])
            if arm in native_operands:
                if arm not in unmatched:
                    raise ValueError(f'{path.name}: duplicate required native arm {pattern} (arm {key[2] + 1})')
                unmatched.remove(arm)
                required[key] = RequiredArm(pattern, native_operands[arm])
                continue
            # Native libraries also contain forms outside the portable lowering.
            if head not in native or ' |' not in pattern:
                continue
        if head in (*SYSCALLS, 'l.sys', 'dev', 'l.dev.call'):
            # The syscall and device lowerings have separate ABI proofs.
            continue
        if any(c in signature for c in NATIVE_ONLY_CLASSES.get(arch, ())):
            continue
        if pattern in DECODE_ONLY.get(arch, ()):
            # Alternatives the assembler never picks (SPEC 6), there so that optimizer output decodes;
            # `make optcheck` proves the rewrites that emit them.
            continue
        if arch == 'rv64' and pattern == 'rule jeq a:reg, v':
            # An assert-only rejection, checked by spikes/prove_sequences.py.
            continue
        required[key] = RequiredArm(pattern)
    if unmatched:
        missing = ', '.join(f'{signature} (arm {arm + 1})' for signature, arm in sorted(unmatched))
        raise ValueError(f'{paths[1].name}: missing required native arms: {missing}')
    return required


def prove_all(archs, overlay=None, rule_filter=None, fiat=DEFAULT_FIAT, verbose=False):
    success = True
    for arch in archs:
        cases = (case for case in inputs(arch) if rule_filter in (None, case[0]))
        proved = Counter()
        failures = 0
        total = 0
        required = source_arms(arch) if not overlay and not rule_filter else {}
        domain_arms = {key for key, arm in required.items() if arm.operands}
        checked = Counter()
        checked_operands = defaultdict(set)
        # Z3 works on the batches before this one while the next is decoded; a batch's results and messages are
        # reported in order, as when each batch waited for its answers.
        pending = deque()
        while True:
            if batch := list(islice(cases, 128)):
                emitted = assemble(arch, batch, fiat, overlay, trace=not overlay and not rule_filter)
                ARCH_INFO[arch][1].prefetch([(code, origin) for code, origin, _ in emitted])
                formulas, messages = [], []
                for (op, args), (code, origin, arms) in zip(batch, emitted):
                    try:
                        formulas.append(mismatch(arch, op, args, code, origin))
                    except (ValueError, NotImplementedError, KeyError, IndexError, struct.error) as err:
                        messages.append(f'  FAIL {arch} {statement(op, args, str(origin))}: {code.hex()} ({err})')
                        formulas.append('true')
                pending.append((batch, emitted, messages, solve_later(arch, formulas)))
                if len(pending) < 3:
                    continue
            if not pending:
                break
            batch, emitted, messages, answers = pending.popleft()
            total += len(batch)
            for message in messages:
                print(message, file=sys.stderr)
            for ((op, args), (code, origin, arms), result) in zip(batch, emitted, answers()):
                if result == 'unsat':
                    proved[op] += 1
                    checked.update(arms)
                    for key in arms & domain_arms:
                        checked_operands[key].add((op, args))
                else:
                    failures += 1
                    print(f'  FAIL {arch} {statement(op, args, str(origin))}: {result} ({code.hex()})', file=sys.stderr)
                    if overlay:
                        break
            if failures and overlay:
                break

        if not overlay and not rule_filter:
            covered = 0
            for key, (pattern, operands) in required.items():
                path, line, arm = key
                count = checked[key]
                location = f'{Path(path).name}:{line} arm {arm + 1}'
                if not count:
                    failures += 1
                    print(f'  FAIL {location}: no proved case for {pattern}', file=sys.stderr)
                    continue
                missing = operands - checked_operands.get(key, set())
                if missing:
                    failures += 1
                    op, args = min(missing, key=repr)   # operands mix registers and constants
                    first = statement(op, args, 'origin')
                    suffix = '' if len(missing) == 1 else 's'
                    print(f'  FAIL {location}: {pattern} missing {len(missing)} required operand case{suffix}'
                          f' (first: {first})', file=sys.stderr)
                    continue
                covered += 1
                if verbose:
                    evidence = (f'all {len(operands)} required portable operand cases proved' if operands
                                else f'{count} proved cases')
                    print(f'  {location}: {pattern} ({evidence})')
            print(f'  {covered}/{len(required)} required traced arms covered')
        if verbose:
            for op, count in sorted(proved.items()):
                print(f'  {op}: {count} proved cases')
        if arch == 'a64' and rule_filter in (None, 'rem'):
            print('  AArch64 rem: SMT checks a - (a /u b) * b; Euclidean division gives the remainder for b != 0.')
        if arch == 'x64' and rule_filter in (None, 'div', 'rem'):
            print('  x86-64 div/rem: memory equality excludes the 16-byte spill area below incoming SP.')
        print(f'prove: {arch}: {sum(proved.values())}/{total} operand cases proved (Z3 QF_ABV unsat)')
        success = success and total > 0 and failures == 0
    return success


def main():
    ap = argparse.ArgumentParser(description='Check emitted Lira operand cases with Z3')
    ap.add_argument('--arch', default='all', choices=['x64', 'a64', 'rv64', 'all'])
    ap.add_argument('--with', dest='overlay', help='Overlay .fi to check')
    ap.add_argument('--rule', dest='rule_filter', help='Check only this Lira instruction')
    ap.add_argument('--fiat', default=DEFAULT_FIAT, help='Path to the Fiat CLI with --names and --trace')
    ap.add_argument('-v', '--verbose', action='store_true', help='Show counts per instruction and arm')
    args = ap.parse_args()
    archs = ARCH_INFO if args.arch == 'all' else [args.arch]
    try:
        ok = prove_all(archs, overlay=args.overlay, rule_filter=args.rule_filter, fiat=args.fiat, verbose=args.verbose)
    except (OSError, ValueError, subprocess.SubprocessError) as err:
        print(f'prove: {err}', file=sys.stderr)
        ok = False
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
