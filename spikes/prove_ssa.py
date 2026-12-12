#!/usr/bin/env python3
"""Prove lib/ssa.fi's lowering against the meanings of the SSA operations (#111).

Each case is a small SSA function. The script assembles every case with the lira-wasm
rules, which encode Lira as compact bytecode (lib/lira-wasm.fi), then executes the bytecode
symbolically with Z3: arguments, the s-registers, ctx and memory are symbolic, the stack
pointer is concrete, and a branch on a symbolic condition explores both sides. On every
path Z3 must show that the result equals the case's meaning, built from tools/ssa_means.py,
the same meanings tools/ssa_interp.py runs. It must also show that s0-s4 and ctx come back
unchanged, that memory changes only where the case stores and in the frame below the
caller's stack pointer, and that no `div` or `rem` ever sees a zero divisor (Lira leaves
that undefined).

Model assumptions: code is read from the assembled bytes, not memory; a case pointer
argument stays below STACK_LO, so its stores cannot reach the stack; `div` and `rem`
are unsigned, as SPEC.md says.

Calls are cut at the boundary. A call, `callr` or `dev` checks its target and its argument
registers against the case's expectation. It then returns a fresh symbol and clobbers
r0-r6, t0, t1 and all memory below its stack pointer, as SPEC.md allows.

Together with tools/prove.py, which proves each Lira statement's native encoding on
x86-64, AArch64 and RISC-V 64, and the byte-identical WebAssembly host, this covers SSA
to machine code.

Coverage: every rule (and every guarded arm) in lib/ssa.fi must fire, in the final
settling round, while assembling some proved case.

Usage: python3 spikes/prove_ssa.py [FIAT] [-v] [-k SUBSTRING]
Cases are proved in PROVE_JOBS processes at once (default: one per CPU).
"""
import z3                                   # before tools/ is on the path: see docs/LESSONS.md
import inspect
import json
import os
import re
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'tools'))
import ssa_means as m                        # noqa: E402

BV = lambda x: z3.BitVecVal(x & m.M, 64)
TYPES = {8: 'i8', 16: 'i16', 32: 'i32', 64: 'i64'}
ORIGIN = 0x10000                            # org of the assembled cases (WASM_BASE)
SP0 = 0x200000                              # stack pointer at entry
RETADDR = 0xFFF0                            # where the case returns to
CTX, T0, T1 = 12, 14, 15
STACK_LO = 0x100000                         # case pointers stay below this: not the stack

OP = {0: 'set', 1: 'mov', 2: 'ld', 3: 'ld4', 4: 'ld1', 5: 'st', 6: 'st4', 7: 'st1',
      8: 'add', 9: 'sub', 10: 'and', 11: 'or', 12: 'xor', 13: 'mul', 14: 'div', 15: 'rem',
      16: 'shl', 17: 'shr', 18: 'sar', 19: 'jmp', 20: 'jeq', 21: 'jne', 22: 'jlt', 23: 'jge',
      24: 'jle', 25: 'jgt', 26: 'jb', 27: 'jae', 28: 'push', 29: 'pop', 30: 'call',
      31: 'callr', 32: 'ret', 33: 'dev', 34: 'getsp', 35: 'cset.eq', 36: 'cset.ne', 37: 'cset.lt',
      38: 'cset.ge', 39: 'cset.le', 40: 'cset.gt', 41: 'cset.b', 42: 'cset.ae', 43: 'shlv', 44: 'shrv',
      45: 'sarv'}
JCC = {'jeq': lambda a, b: a == b, 'jne': lambda a, b: a != b, 'jlt': lambda a, b: a < b,
       'jge': lambda a, b: a >= b, 'jle': lambda a, b: a <= b, 'jgt': lambda a, b: a > b,
       'jb': z3.ULT, 'jae': z3.UGE}
CSET = {'cset.' + k[1:]: f for k, f in JCC.items()}
SHIFTV = {'shlv': lambda a, k: a << k, 'shrv': z3.LShR, 'sarv': lambda a, k: a >> k}
ALU = {'add': lambda a, b: a + b, 'sub': lambda a, b: a - b, 'and': lambda a, b: a & b,
       'or': lambda a, b: a | b, 'xor': lambda a, b: a ^ b, 'mul': lambda a, b: a * b,
       'div': z3.UDiv, 'rem': z3.URem}


# ---- Symbolic execution of Lira bytecode ----

def load(mem, a, n):
    return z3.simplify(z3.Concat(*[mem[a + i] for i in reversed(range(n))])) if n > 1 else mem[a]


def store(mem, a, v, n):
    for i in range(n):
        mem = z3.Store(mem, a + i, z3.Extract(8 * i + 7, 8 * i, v))
    return mem


class Path:
    """One path's state. `shadow` maps a concrete address to the value last stored there whole,
    so a reload gives back that value rather than a concatenation of its bytes: the same
    word, in a form Z3 can match under multiplication."""
    def __init__(self, regs, mem, sp, pc, cond, calls, shadow):
        self.regs, self.mem, self.sp, self.pc, self.cond, self.calls = regs, mem, sp, pc, cond, calls
        self.shadow = shadow

    def fork(self, pc, extra):
        return Path(list(self.regs), self.mem, self.sp, pc, self.cond + [extra], list(self.calls),
                    dict(self.shadow))

    def store(self, a, v, n, below=False):
        """Store; `below` says a symbolic address is assumed below STACK_LO, so the stack's
        shadow survives it."""
        self.mem = store(self.mem, a, v, n)
        if z3.is_bv_value(a):
            k = a.as_long()
            for b in [b for b, (_, w) in self.shadow.items() if b < k + n and k < b + w]:
                del self.shadow[b]
            self.shadow[k] = (v, n)
        elif below:
            self.shadow = {k: x for k, x in self.shadow.items() if k >= STACK_LO}
        else:
            self.shadow.clear()

    def load(self, a, n):
        if z3.is_bv_value(a) and self.shadow.get(a.as_long(), (None, 0))[1] == n:
            v = self.shadow[a.as_long()][0]
            return z3.Extract(8 * n - 1, 0, v) if n < 8 else v
        return load(self.mem, a, n)


def execute(code, entry, init, mem0, labels_at, below=False, limit=20000):
    """All paths from entry to the return. Yields (path, how): how is 'ret' or 'exit'."""
    solver = z3.Solver()
    todo = [Path(list(init), mem0, SP0 - 8, entry, [], [], {})]
    todo[0].store(BV(SP0 - 8), BV(RETADDR), 8)
    obligations = []                        # (condition, claim, what)
    nfresh = [0]

    def fresh(name):
        nfresh[0] += 1
        return z3.BitVec(f'{name}{nfresh[0]}', 64)

    def feasible(cond):
        solver.push()
        solver.add(*cond)
        r = solver.check()
        solver.pop()
        return r != z3.unsat

    def clobber(p, kind, target, nargs):
        k = len(p.calls)
        p.calls.append((kind, target, [p.regs[i] for i in range(nargs)]))
        r = z3.BitVec(f'ret{k}', 64)
        for i in list(range(7)) + [T0, T1]:
            p.regs[i] = fresh('clob')
        p.regs[0] = r
        junk = z3.Array(f'heap{nfresh[0]}', z3.BitVecSort(64), z3.BitVecSort(8))
        nfresh[0] += 1
        a = z3.BitVec('a', 64)
        p.mem = z3.Lambda([a], z3.If(z3.UGE(a, BV(p.sp)), p.mem[a], junk[a]))
        p.shadow = {k: v for k, v in p.shadow.items() if k >= p.sp}

    steps = 0
    while todo:
        p = todo.pop()
        while True:
            steps += 1
            if steps > limit:
                raise RuntimeError('too many steps: a loop without a concrete bound?')
            i = p.pc - ORIGIN
            if not 0 <= i < len(code):
                raise RuntimeError(f'pc {p.pc:#x} outside the code')
            op = OP[code[i]]
            b = code[i + 1:i + 11]
            r = p.regs
            i32 = lambda k: int.from_bytes(b[k:k + 4], 'little', signed=True)
            if op == 'set':
                r[b[0]] = BV(int.from_bytes(b[1:9], 'little')); p.pc += 10
            elif op == 'mov':
                r[b[0]] = r[b[1]]; p.pc += 3
            elif op in ('ld', 'ld4', 'ld1'):
                n = {'ld': 8, 'ld4': 4, 'ld1': 1}[op]
                v = p.load(z3.simplify(r[b[1]] + i32(2)), n)
                r[b[0]] = z3.ZeroExt(64 - 8 * n, v) if n < 8 else v; p.pc += 7
            elif op in ('st', 'st4', 'st1'):
                n = {'st': 8, 'st4': 4, 'st1': 1}[op]
                p.store(z3.simplify(r[b[1]] + i32(2)), r[b[0]], n, below); p.pc += 7
            elif op in ALU:
                if op in ('div', 'rem'):
                    obligations.append((list(p.cond), r[b[1]] != 0, f'{op} by zero at {p.pc:#x}'))
                r[b[0]] = z3.simplify(ALU[op](r[b[0]], r[b[1]])); p.pc += 3
            elif op in ('shl', 'shr', 'sar'):
                assert b[1] < 64, 'shift count past 63'
                k = BV(b[1])
                r[b[0]] = z3.simplify({'shl': r[b[0]] << k, 'shr': z3.LShR(r[b[0]], k),
                                       'sar': r[b[0]] >> k}[op]); p.pc += 3
            elif op in CSET:
                r[b[0]] = z3.simplify(z3.If(CSET[op](r[b[1]], r[b[2]]), BV(1), BV(0))); p.pc += 4
            elif op in SHIFTV:
                r[b[0]] = z3.simplify(SHIFTV[op](r[b[0]], r[b[1]] & 63)); p.pc += 3
            elif op == 'jmp':
                p.pc = i32(0) & 0xFFFFFFFF
            elif op in JCC:
                c = z3.simplify(JCC[op](r[b[0]], r[b[1]]))
                t, f = i32(2) & 0xFFFFFFFF, p.pc + 7
                if z3.is_true(c):
                    p.pc = t
                elif z3.is_false(c):
                    p.pc = f
                else:
                    yes, no = feasible(p.cond + [c]), feasible(p.cond + [z3.Not(c)])
                    if yes and no:
                        todo.append(p.fork(f, z3.Not(c)))
                        p.cond.append(c); p.pc = t
                    else:
                        p.pc = t if yes else f
            elif op == 'push':
                p.sp -= 8; p.store(BV(p.sp), r[b[0]], 8); p.pc += 2
            elif op == 'pop':
                r[b[0]] = p.load(BV(p.sp), 8); p.sp += 8; p.pc += 2
            elif op == 'getsp':
                r[b[0]] = BV(p.sp); p.pc += 2
            elif op == 'call':
                t = i32(0) & 0xFFFFFFFF
                if t in labels_at:          # an external function: cut here
                    clobber(p, 'call', labels_at[t], 6); p.pc += 5
                else:
                    p.sp -= 8; p.store(BV(p.sp), BV(p.pc + 5), 8); p.pc = t
            elif op == 'callr':
                clobber(p, 'callr', r[b[0]], 6); p.pc += 2
            elif op == 'dev':
                slot = b[0]
                if slot == 4:               # DEV_EXIT: the path ends
                    yield p, 'exit', obligations
                    break
                clobber(p, 'dev', slot, 4); p.pc += 2
            elif op == 'ret':
                ra = z3.simplify(p.load(BV(p.sp), 8)); p.sp += 8
                if not z3.is_bv_value(ra):
                    raise RuntimeError('return address is not concrete')
                if ra.as_long() == RETADDR:
                    yield p, 'ret', obligations
                    break
                p.pc = ra.as_long()
            else:
                raise RuntimeError(f'unknown op {op}')


# ---- Division, abstracted ----

UDIV = z3.Function('udiv', z3.BitVecSort(64), z3.BitVecSort(64), z3.BitVecSort(64))
UREM = z3.Function('urem', z3.BitVecSort(64), z3.BitVecSort(64), z3.BitVecSort(64))
K = z3.Z3_OP_BUDIV, z3.Z3_OP_BUDIV_I, z3.Z3_OP_BUREM, z3.Z3_OP_BUREM_I, z3.Z3_OP_BSDIV, \
    z3.Z3_OP_BSDIV_I, z3.Z3_OP_BSREM, z3.Z3_OP_BSREM_I


def check_abstraction():
    """The signed definitions in abstract() equal bvsdiv and bvsrem: exhaustively at 8 bits
    (they are the same at every width)."""
    a, b = z3.BitVecs('a b', 8)
    sa, sb = a >> 7, b >> 7
    mag = lambda x, sx: (x ^ sx) - sx
    s = z3.Solver()
    s.add(b != 0, z3.Or(mag(z3.UDiv(mag(a, sa), mag(b, sb)), sa ^ sb) != a / b,
                        mag(z3.URem(mag(a, sa), mag(b, sb)), sa) != z3.SRem(a, b)))
    assert s.check() == z3.unsat, 'abstract() misdefines signed division'


def has_div(e, seen=None):
    seen = set() if seen is None else seen
    if not z3.is_app(e) or e.get_id() in seen:
        return False
    seen.add(e.get_id())
    return e.decl().kind() in K or any(has_div(c, seen) for c in e.children())


def abstract(e, memo):
    """e with unsigned division and remainder as uninterpreted functions, and signed ones by
    their SMT-LIB definitions over those. Equal under every interpretation implies equal."""
    if not z3.is_app(e):
        return e
    if e.get_id() in memo:
        return memo[e.get_id()]
    kids = [abstract(c, memo) for c in e.children()]
    k = e.decl().kind()
    if k in K and kids[0].sort() == z3.BitVecSort(64):
        a, b = kids
        sa, sb = a >> 63, b >> 63                       # 0 or all ones
        mag = lambda x, sx: (x ^ sx) - sx               # |x|
        if k in (z3.Z3_OP_BUDIV, z3.Z3_OP_BUDIV_I):
            r = UDIV(a, b)
        elif k in (z3.Z3_OP_BUREM, z3.Z3_OP_BUREM_I):
            r = UREM(a, b)
        elif k in (z3.Z3_OP_BSDIV, z3.Z3_OP_BSDIV_I):
            r = mag(UDIV(mag(a, sa), mag(b, sb)), sa ^ sb)     # sign of the quotient: sa ^ sb
        else:
            r = mag(UREM(mag(a, sa), mag(b, sb)), sa)          # sign of the remainder: sa
    elif kids:
        r = e.decl()(*kids)
    else:
        r = e
    memo[e.get_id()] = r
    return r


# ---- Cases ----

class Case:
    """An SSA function `test` with its meaning.

    want(A, ret, mem0) gives the expected r0 (None for no check), where A are the raw
    argument registers, ret(k) the k-th call's result, mem0 the initial memory.
    calls(A, ret) lists the expected calls as (kind, target, [args]).
    stores(A, ret) lists (address, value, bytes) the case must write.
    """
    def __init__(self, name, text, want, calls=None, stores=None, assume=None, exits=False, width=64):
        self.name, self.text, self.want, self.width = name, text, want, width
        self.calls = calls or (lambda A, ret: [])
        self.stores = stores or (lambda A, ret: [])
        self.assume = assume or (lambda A: [])
        self.exits = exits


def param(A, i, n):
    return m.norm(A[i], n)


def sig(types, rt='i64'):
    ps = ', '.join(f'.{"abcdef"[i]} : {TYPES[n]}' for i, n in enumerate(types))
    return f'func ({ps}) : {rt}'


def body(*lines):
    return '\n'.join('    ' + l if not l.startswith(('block', 'func', 'endf')) else l for l in lines)


def keep(names, last):
    """Lines that use each of names after the case's result `last` without changing it:
    r = last + sum(v - v). Returns (lines, result name)."""
    out, cur = [f'def .kx = sext {last}'], '.kx'
    for k, v in enumerate(names):
        out += [f'def .z{k} = sub {v}, {v}', f'def .y{k} = sext .z{k}', f'def .w{k} = add {cur}, .y{k}']
        cur = f'.w{k}'
    return out, cur


def ret64(x):
    return [f'def .r = sext {x}', 'ret .r']


def binary_cases():
    for c in binary_cases_all():
        op, ty = c.name.split()[:2]
        if op not in m.COMPARE:
            c.width = int(ty[1:])
        yield c


def binary_cases_all():
    consts = {'shl': [0, 1, 7, 63, 70], 'shr': [0, 1, 7, 63, 70], 'sar': [0, 1, 7, 63, 70]}
    for op in m.OPS:
        for n in (8, 16, 32, 64):
            mean = lambda A, op=op, n=n: m.binary(op, param(A, 0, n), param(A, 1, n), n)
            T = TYPES[n]
            yield Case(f'{op} {T}', body(sig([n, n]), f'def .x = {op} .a, .b', *ret64('.x'), 'endf'), mean)
            yield Case(f'{op} {T} same', body(sig([n]), f'def .x = {op} .a, .a', *ret64('.x'), 'endf'),
                       lambda A, op=op, n=n: m.binary(op, param(A, 0, n), param(A, 0, n), n))
            ks, last = keep(['.a', '.b'], '.x')
            yield Case(f'{op} {T} live', body(sig([n, n]), f'def .x = {op} .a, .b', *ks, *ret64(last), 'endf'), mean)
            extra = [f'def .e{k} = add .{"ab"[k % 2]}, {k + 1}' for k in range(11)]
            ks, last = keep(['.a', '.b'] + [f'.e{k}' for k in range(11)], '.x')
            yield Case(f'{op} {T} pressure', body(sig([n, n]), *extra, f'def .x = {op} .a, .b', *ks,
                                                  *ret64(last), 'endf'), mean)
            yield Case(f'{op} {T} spilled', body(sig([n, n]), *extra, f'def .x = {op} .e9, .e10', *ks,
                                                 *ret64(last), 'endf'),
                       lambda A, op=op, n=n: m.binary(op, m.norm(param(A, 1, n) + BV(10), n),
                                                      m.norm(param(A, 0, n) + BV(11), n), n))
            for c in consts.get(op, [0, -1, 3, 1000003]):
                cm = lambda A, op=op, n=n, c=c: m.binary(op, param(A, 0, n), m.norm(BV(c), n), n)
                yield Case(f'{op} {T} const {c}', body(sig([n]), f'def .x = {op} .a, {c}', *ret64('.x'), 'endf'), cm)
                ks, last = keep(['.a'] + [f'.e{k}' for k in range(0, 11, 2)], '.x')
                ex = [f'def .e{k} = add .a, {k + 1}' for k in range(0, 11, 2)]
                yield Case(f'{op} {T} const {c} pressure', body(sig([n]), *ex, f'def .x = {op} .a, {c}', *ks,
                                                                 *ret64(last), 'endf'), cm)
            if op in m.COMPARE:             # a stated narrow result type
                yield Case(f'{op} {T} as i8', body(sig([n, n]), f'def .x : i8 = {op} .a, .b', *ret64('.x'), 'endf'),
                           mean)


def unary_cases():
    for op in m.UNARY_OPS:
        f = lambda A, op=op: m.unary(op, A[0])
        yield Case(op, body(sig([64]), f'def .x = {op} .a', 'ret .x', 'endf'), f)
        ks, last = keep(['.a', '.e0', '.e1', '.e2', '.e3', '.e4', '.e5', '.e6', '.e7', '.e8', '.e9'], '.x')
        ex = [f'def .e{k} = add .a, {k}' for k in range(10)]
        yield Case(op + ' pressure', body(sig([64]), *ex, f'def .x = {op} .a', *ks, 'ret ' + last, 'endf'), f)
    for n in (8, 16, 32, 64):
        for t in (8, 16, 32, 64):
            T, U = TYPES[n], TYPES[t]
            yield Case(f'zext {T} to {U}', body(sig([n]), f'def .x : {U} = zext .a', *ret64('.x'), 'endf'),
                       lambda A, n=n, t=t: m.convert('zext', param(A, 0, n), n, t))
            yield Case(f'sext {T} to {U}', body(sig([n]), f'def .x : {U} = sext .a', *ret64('.x'), 'endf'),
                       lambda A, n=n, t=t: m.convert('sext', param(A, 0, n), n, t))
            yield Case(f'trunc {T} to {U}', body(sig([n]), f'def .x : {U} = trunc .a', *ret64('.x'), 'endf'),
                       lambda A, n=n, t=t: m.convert('trunc', param(A, 0, n), n, t))
        yield Case(f'zext {T}', body(sig([n]), 'def .x = zext .a', 'ret .x', 'endf'),
                   lambda A, n=n: m.convert('zext', param(A, 0, n), n, 64))
        yield Case(f'sext {T}', body(sig([n]), 'def .x = sext .a', 'ret .x', 'endf'),
                   lambda A, n=n: m.convert('sext', param(A, 0, n), n, 64))
        yield Case(f'trunc {T}', body(sig([n], TYPES[n]), 'def .x = trunc .a', 'ret .x', 'endf'),
                   lambda A, n=n: m.convert('trunc', param(A, 0, n), n, n))


def value_cases():
    for n in (8, 16, 32, 64):
        T = TYPES[n]
        for c in (0, 1, -1, 127, 128, -129, 0x12345678, -(1 << 63), (1 << 64) - 2):
            yield Case(f'const {T} {c}', body(sig([]), f'def .x : {T} = const {c}', *ret64('.x'), 'endf'),
                       lambda A, c=c, n=n: m.norm(BV(c), n))
            yield Case(f'ret {T} {c}', body(sig([], T), f'ret {c}', 'endf'), lambda A, c=c, n=n: m.norm(BV(c), n))
        yield Case(f'copy {T}', body(sig([n], T), 'def .x = copy .a', 'ret .x', 'endf'), lambda A, n=n: param(A, 0, n))
        yield Case(f'param {T} ret', body(sig([n], T), 'ret .a', 'endf'), lambda A, n=n: param(A, 0, n))
        yield Case(f'select {T}', body(sig([64, n, n]), 'def .x = select .a, .b, .c', *ret64('.x'), 'endf'),
                   lambda A, n=n: m.select(A[0], param(A, 1, n), param(A, 2, n)))
        yield Case(f'select {T} same', body(sig([n, n]), 'def .x = select .a, .a, .b', *ret64('.x'), 'endf'),
                   lambda A, n=n: m.select(param(A, 0, n), param(A, 0, n), param(A, 1, n)))
        ks, last = keep(['.a', '.b', '.c'] + [f'.e{k}' for k in range(9)], '.x')
        ex = [f'def .e{k} = add .{"bc"[k % 2]}, {k}' for k in range(9)]
        yield Case(f'select {T} pressure', body(sig([64, n, n]), *ex, 'def .x = select .a, .b, .c', *ks,
                                               *ret64(last), 'endf'),
                   lambda A, n=n: m.select(A[0], param(A, 1, n), param(A, 2, n)))
    tys = [64, 8, 32, 16, 64, 8]
    yield Case('six params', body(sig(tys), 'def .x = sext .a', *[f'def .x{k} = sext .{"bcdef"[k]}' for k in range(5)],
                                  'def .s0 = mul .x, 3', 'def .s1 = add .s0, .x0', 'def .s2 = mul .s1, 5',
                                  'def .s3 = add .s2, .x1', 'def .s4 = mul .s3, 7', 'def .s5 = add .s4, .x2',
                                  'def .s6 = mul .s5, 11', 'def .s7 = add .s6, .x3', 'def .s8 = mul .s7, 13',
                                  'def .s9 = add .s8, .x4', 'ret .s9', 'endf'),
               lambda A: ((((param(A, 0, 64) * 3 + param(A, 1, 8)) * 5 + param(A, 2, 32)) * 7 + param(A, 3, 16)) * 11
                          + param(A, 4, 64)) * 13 + param(A, 5, 8))
    yield Case('ret void', body(sig([64], 'void'), 'ret void', 'endf'), lambda A: None)
    yield Case('unreachable', body(sig([64]), 'unreachable', 'endf'), lambda A: BV(134), exits=True)


def raw(mem, a, n):
    """The n bytes at a, zero-extended to 64 bits."""
    v = load(mem, a, n)
    return z3.ZeroExt(64 - 8 * n, v) if n < 8 else v


def lo(A):
    return [z3.ULT(A[0], BV(STACK_LO - 64)), z3.UGT(A[0], BV(64))]


def memory_cases():
    for op, n, sx in (('load8', 1, 0), ('sload8', 1, 1), ('load16', 2, 0), ('sload16', 2, 1),
                      ('load32', 4, 0), ('sload32', 4, 1), ('load64', 8, 0)):
        for o in (0, 12, -8):
            arg = '' if o == 0 else f', {o}'
            for t in (64, 8, 32):
                f = lambda A, mem0, n=n, sx=sx, o=o, t=t: m.loaded(raw(mem0, A[0] + o, n), n, sx, t)
                yield Case(f'{op} {o} as {TYPES[t]}', body(sig([64]), f'def .x : {TYPES[t]} = {op} .a{arg}',
                                                           *ret64('.x'), 'endf'), f, assume=lo)
            ex = [f'def .e{k} = add .a, {k}' for k in range(11)]
            ks, last = keep(['.a'] + [f'.e{k}' for k in range(11)], '.x')
            yield Case(f'{op} {o} pressure', body(sig([64]), *ex, f'def .x = {op} .e10{arg}', *ks, *ret64(last), 'endf'),
                       lambda A, mem0, n=n, sx=sx, o=o: m.loaded(raw(mem0, A[0] + 10 + o, n), n, sx, 64),
                       assume=lo)
    for op, n in (('store8', 1), ('store16', 2), ('store32', 4), ('store64', 8)):
        for o in (0, 12, -8):
            arg = '' if o == 0 else f'{o}, '
            yield Case(f'{op} {o}', body(sig([64, 64]), f'{op} .a, {arg}.b', 'ret 0', 'endf'), lambda A: BV(0),
                       stores=lambda A, ret, o=o, n=n: [(A[0] + o, A[1], n)], assume=lo)
            ex = [f'def .e{k} = add .b, {k}' for k in range(11)]
            ks, last = keep(['.a', '.b'] + [f'.e{k}' for k in range(11)], '.k')
            yield Case(f'{op} {o} pressure', body(sig([64, 64]), *ex, f'{op} .a, {arg}.e10', 'def .k = const 0',
                                                  *ks, 'ret ' + last, 'endf'), lambda A: BV(0),
                       stores=lambda A, ret, o=o, n=n: [(A[0] + o, A[1] + 10, n)], assume=lo)
    yield Case('addr', body(sig([]), 'def .x = addr .data', 'ret .x', '.data:', '    fill 8', 'endf'),
               lambda A: None)


def flow_cases():
    weights = [3, 5, 7, 11, 13, 17, 19, 23, 29, 31]

    def target(names, prefix):
        """A block whose result weighs each parameter differently."""
        ls = [f'def .{prefix}m{k} = mul {v}, {weights[k]}' for k, v in enumerate(names)]
        cur = f'.{prefix}m0'
        for k in range(1, len(names)):
            ls.append(f'def .{prefix}s{k} = add {cur}, .{prefix}m{k}')
            cur = f'.{prefix}s{k}'
        return ls + [f'ret {cur}']

    def weigh(vals):
        return sum((v * w for v, w in zip(vals, weights)), BV(0))

    perms = {'swap': [1, 0], 'rot3': [1, 2, 0], 'dup': [0, 0, 1], 'id4': [0, 1, 2, 3],
             'rev6': [5, 4, 3, 2, 1, 0], 'mix': [2, 0, 1, 4, 3, 5], 'rot7': [6, 0, 1, 2, 3, 4, 5],
             'rev8': [7, 6, 5, 4, 3, 2, 1, 0], 'cyc9': [8, 0, 1, 2, 3, 4, 5, 6, 7],
             'cyc10': [1, 2, 3, 4, 5, 6, 7, 8, 9, 0]}
    for name, perm in perms.items():
        k = max(perm) + 1
        src = [f'.v{i}' for i in range(k)]
        defs = [f'def .v{i} = add .{"abcdef"[i % 6]}, {i}' for i in range(k)]
        ps = ', '.join(f'.p{i} : i64' for i in range(len(perm)))
        qs = ', '.join(f'.q{i} : i64' for i in range(len(perm)))
        args = ', '.join(src[j] for j in perm)
        n = min(k, 6)
        vals = lambda A, perm=perm: [A[j % 6] + j for j in perm]
        text = body(sig([64] * n), *defs, f'brif .a, .bt({args}), .bf({args})', f'block .bt({ps})',
                    *target([f'.p{i}' for i in range(len(perm))], 't'), f'block .bf({qs})',
                    *target([f'.q{i}' for i in range(len(perm))], 'f'), 'endf')
        yield Case(f'brif moves {name}', text, lambda A, vals=vals: weigh(vals(A)))
    yield Case('br constants', body(sig([8]), 'br .t(.a, 300, -1)', 'block .t(.p : i8, .q : i8, .r : i16)',
                                    'def .x = sext .p', 'def .y = sext .q', 'def .z = sext .r',
                                    *target(['.x', '.y', '.z'], 'u'), 'endf'),
               lambda A: weigh([param(A, 0, 8), BV(300 - 256), BV(-1)]))
    yield Case('loop sum', body(sig([64]), 'br .l(.a, 0, 5)', 'block .l(.x : i64, .s : i64, .n : i64)',
                                'brif .n, .b(.x, .s, .n), .o(.s)', 'block .b(.x1 : i64, .s1 : i64, .n1 : i64)',
                                'def .s2 = add .s1, .x1', 'def .x2 = add .x1, .n1', 'def .n2 = sub .n1, 1',
                                'br .l(.x2, .s2, .n2)', 'block .o(.r : i64)', 'ret .r', 'endf'),
               lambda A: A[0] * 5 + BV(5 + 9 + 12 + 14))
    for n in (8, 64):
        T = TYPES[n]
        yield Case(f'switch {T}', body(sig([n, 64]), 'switch .a', 'case 0, .t(.b, 10)', 'case -1, .t(.b, 20)',
                                       'case 200, .t(.b, 30)', 'default .t(.a, 40)',
                                       'block .t(.p : i64, .q : i64)', *target(['.p', '.q'], 's'), 'endf')
                   if n == 64 else
                   body(sig([n, 64]), 'def .w = sext .a', 'switch .a', 'case 0, .t(.b, 10)', 'case -1, .t(.b, 20)',
                        'case 200, .t(.b, 30)', 'default .t(.w, 40)',
                        'block .t(.p : i64, .q : i64)', *target(['.p', '.q'], 's'), 'endf'),
                   lambda A, n=n: (lambda a: z3.If(a == 0, weigh([A[1], BV(10)]),
                                                   z3.If(a == BV(-1), weigh([A[1], BV(20)]),
                                                         z3.If(a == m.norm(BV(200), n), weigh([A[1], BV(30)]),
                                                               weigh([a, BV(40)])))))(param(A, 0, n)))


def call_cases():
    for k in range(7):
        names = [f'.{"abcdef"[i]}' for i in range(min(k, 6))]
        if k == 6:
            names[3] = '-5'
        args = ', '.join(names)
        exp = lambda A, k=k: [A[i] if not (k == 6 and i == 3) else BV(-5) for i in range(k)]
        yield Case(f'call {k} args', body(sig([64] * min(k, 6)), f'def .x = call ext({args})', 'ret .x', 'endf'),
                   lambda A, ret: ret(0), calls=lambda A, ret, exp=exp: [('call', 'ext', exp(A))])
    # values live across calls go to s-registers or slots, and come back
    ex = [f'def .e{k} = add .a, {k}' for k in range(12)]
    ks, last = keep([f'.e{k}' for k in range(12)], '.y')
    yield Case('call keeps values', body(sig([64, 64]), *ex, 'def .x = call ext(.b, .e3, .a)',
                                         'def .y = call ext(.x, .e11)', *ks, 'ret ' + last, 'endf'),
               lambda A, ret: ret(1),
               calls=lambda A, ret: [('call', 'ext', [A[1], A[0] + 3, A[0]]), ('call', 'ext', [ret(0), A[0] + 11])])
    yield Case('call narrow result', body(sig([64]), 'def .x : i8 = call ext(.a)', 'def .y = sext .x', 'ret .y',
                                          'endf'),
               lambda A, ret: m.norm(ret(0), 8), calls=lambda A, ret: [('call', 'ext', [A[0]])])
    yield Case('do call', body(sig([64, 64]), 'do ext(.b, .a)', 'do ext(.a)', 'ret .b', 'endf'), lambda A, ret: A[1],
               calls=lambda A, ret: [('call', 'ext', [A[1], A[0]]), ('call', 'ext', [A[0]])])
    for k in (0, 1, 3, 6):
        names = [f'.{"bcdefa"[i]}' for i in range(k)]
        yield Case(f'callr {k} args', body(sig([64] * 6), f'def .x = callr .a({", ".join(names)})', 'ret .x', 'endf'),
                   lambda A, ret: ret(0),
                   calls=lambda A, ret, k=k: [('callr', A[0], [A[(i + 1) % 6] for i in range(k)])])
    yield Case('callr pressure', body(sig([64, 64]), *ex, 'def .x = callr .e5(.e7, .b)', *ks[:0],
                                      *keep([f'.e{k}' for k in range(12)], '.x')[0],
                                      'ret ' + keep([f'.e{k}' for k in range(12)], '.x')[1], 'endf'),
               lambda A, ret: ret(0), calls=lambda A, ret: [('callr', A[0] + 5, [A[0] + 7, A[1]])])
    yield Case('do callr', body(sig([64, 64]), 'do callr .a(.b)', 'ret .b', 'endf'), lambda A, ret: A[1],
               calls=lambda A, ret: [('callr', A[0], [A[1]])])
    for k in range(5):
        names = ['.a', '.b', '7', '.c'][:k]
        yield Case(f'dev {k} args', body(sig([64, 64, 64]), f'def .x = dev 9({", ".join(names)})', 'ret .x', 'endf'),
                   lambda A, ret: ret(0),
                   calls=lambda A, ret, k=k: [('dev', 9, [A[0], A[1], BV(7), A[2]][:k])])
    yield Case('do dev', body(sig([64, 64]), 'do dev DEV_WRITE(1, .a, .b)', 'ret .a', 'endf'), lambda A, ret: A[0],
               calls=lambda A, ret: [('dev', 1, [BV(1), A[0], A[1]])])
    yield Case('dev narrow', body(sig([64]), 'def .x : i16 = dev 9(.a)', 'def .y = sext .x', 'ret .y', 'endf'),
               lambda A, ret: m.norm(ret(0), 16), calls=lambda A, ret: [('dev', 9, [A[0]])])


def typed_cases():
    """`def .x : T = ...` in each form, and T as parameter, block parameter and result."""
    for T, n in (('i8', 8), ('i16', 16), ('i32', 32), ('i64', 64), ('ptr', 64)):
        f = lambda body_, rt=T: '\n'.join([f'func (.a : {T}, .b : {T}, .c : i64) : {rt}', *body_, 'endf'])
        yield Case(f'typed {T} const', body(f(['def .x : ' + T + ' = const 300', 'ret .x'])),
                   lambda A, n=n: m.norm(BV(300), n))
        yield Case(f'typed {T} add', body(f([f'def .x : {T} = add .a, .b', 'ret .x'])),
                   lambda A, n=n: m.binary('add', param(A, 0, n), param(A, 1, n), n))
        yield Case(f'typed {T} select', body(f([f'def .x : {T} = select .c, .a, .b', 'ret .x'])),
                   lambda A, n=n: m.select(A[2], param(A, 0, n), param(A, 1, n)))
        yield Case(f'typed {T} call', body(f([f'def .x : {T} = call ext(.a)', 'ret .x'])),
                   lambda A, ret, n=n: m.norm(ret(0), n), calls=lambda A, ret, n=n: [('call', 'ext', [param(A, 0, n)])])
        yield Case(f'typed {T} callr', body(f([f'def .x : {T} = callr .c(.b)', 'ret .x'])),
                   lambda A, ret, n=n: m.norm(ret(0), n), calls=lambda A, ret, n=n: [('callr', A[2], [param(A, 1, n)])])
        yield Case(f'typed {T} dev', body(f([f'def .x : {T} = dev 9(.b, .a)', 'ret .x'])),
                   lambda A, ret, n=n: m.norm(ret(0), n),
                   calls=lambda A, ret, n=n: [('dev', 9, [param(A, 1, n), param(A, 0, n)])])
        yield Case(f'typed {T} block', body(f(['br .t(.b, 7)', f'block .t(.p : {T}, .q : {T})', 'def .x = add .p, .q',
                                               'ret .x'])),
                   lambda A, n=n: m.norm(param(A, 1, n) + BV(7), n))
    yield Case('func without a type', body('func (.a : i64)', 'store64 .a, .a', 'ret void', 'endf'), lambda A: None,
               stores=lambda A, ret: [(A[0], A[0], 8)], assume=lo)


def lira_cases():
    """The compare-to-value and register-shift statements on their own (SPEC 7), as Lira: every
    equality pattern of d, a and x, constants, and shift counts taken mod 64."""
    rel = {'eq': lambda a, b: a == b, 'ne': lambda a, b: a != b, 'lt': lambda a, b: a < b,
           'ge': lambda a, b: a >= b, 'le': lambda a, b: a <= b, 'gt': lambda a, b: a > b,
           'b': z3.ULT, 'ae': z3.UGE}
    val = lambda A, x: A[int(x[1])] if isinstance(x, str) else BV(x)
    for k, f in rel.items():
        for d, a, x in (('r0', 'r0', 'r1'), ('r0', 'r1', 'r0'), ('r0', 'r1', 'r2'), ('r0', 'r1', 'r1'),
                        ('r0', 'r0', 'r0'), ('r0', 'r1', -1), ('r0', 'r1', 0), ('r0', 'r0', 5),
                        ('r0', 'r1', -(1 << 63)), ('r0', 'r1', 0x123456789ABCDEF0)):
            yield Case(f'lira cset.{k} {d}, {a}, {x}', body(f'cset.{k} {d}, {a}, {x}', 'return'),
                       lambda A, f=f, a=a, x=x: z3.If(f(val(A, a), val(A, x)), BV(1), BV(0)))
    for op, f in (('shlv', lambda v, k: v << k), ('shrv', z3.LShR), ('sarv', lambda v, k: v >> k)):
        yield Case(f'lira {op} r0, r1', body(f'{op} r0, r1', 'return'), lambda A, f=f: f(A[0], A[1] & 63))
        yield Case(f'lira {op} r0, r0', body(f'{op} r0, r0', 'return'), lambda A, f=f: f(A[0], A[0] & 63))
        yield Case(f'lira {op} r1, r0', body(f'{op} r1, r0', 'mov r0, r1', 'return'),
                   lambda A, f=f: f(A[1], A[0] & 63))


FAMILIES = [lira_cases, binary_cases, unary_cases, value_cases, memory_cases, flow_cases, call_cases, typed_cases]


# ---- Assembly, coverage and proof ----

def assemble(fiat, cases, coverage=True):
    # Each function has its own local names. Only ext is shared. Bound the
    # name table and trace size while keeping every entry at its original PC.
    code, labels, fired = bytearray(), {}, {}
    for start in range(0, len(cases), 64):
        origin = ORIGIN + len(code)
        raw, names, hits = assemble_batch(fiat, cases[start:start + 64], start, origin, coverage)
        assert names['proof_begin'] == names['ext'] == ORIGIN
        if start:
            prefix = labels['case0'] - ORIGIN
            assert raw[:prefix] == code[:prefix] and names[f'case{start}'] == origin
            raw = raw[prefix:]
        code.extend(raw)
        labels.update(names)
        assert ORIGIN + len(code) == labels['proof_end'], 'unexpected layout'
        for key, pcs in hits.items():
            fired.setdefault(key, set()).update(pcs)
    return bytes(code), labels, fired


def assemble_batch(fiat, cases, start, origin, coverage):
    lines = [f'include "{ROOT}/lib/lira-wasm.fi"', f'include "{ROOT}/lib/ssa.fi"',
             f'org {ORIGIN}', 'proof_begin:', 'ext:', '    return']
    if start:
        lines.append(f'org {origin}')
    starts = {}
    for i, c in enumerate(cases):
        lines.append(f'case{start + i}:')
        starts[i] = len(lines) + 1
        lines.extend(c.text.split('\n'))
    lines.append('proof_end:')
    with tempfile.TemporaryDirectory() as td:
        src, out, names, trace = (os.path.join(td, n) for n in ('p.fi', 'p.bin', 'names', 'trace'))
        open(src, 'w').write('\n'.join(lines) + '\n')
        opts = ['--trace', trace] if coverage else []
        r = subprocess.run([fiat, '--names', names, *opts, src, out], capture_output=True, text=True)
        if r.returncode:
            text, seen = open(src).read().splitlines(), set()
            for err in r.stderr.splitlines():
                g = re.match(r'.*p\.fi:(\d+): (.*)', err)
                if g:
                    n = int(g.group(1))
                    i = max(k for k, v in starts.items() if v <= n)
                    if (i, g.group(2)) in seen:
                        continue
                    seen.add((i, g.group(2)))
                    print(f'{cases[i].name}: {text[n - 1].strip()}: {g.group(2)}')
            raise SystemExit('prove_ssa: assembly failed')
        labels = {}
        for line in open(names):
            name, value, *_ = line.split()
            if name in ('proof_begin', 'ext', 'proof_end') or re.fullmatch(r'case[0-9]+', name):
                labels[name] = int(value)
        code = open(out, 'rb').read()
        fired, rnd = {}, 0
        if not coverage:
            return code, labels, fired
        # Most events come from the bytecode library. Decode only possible
        # SSA hits and the last event, which determines the settling round.
        last = None
        with open(trace) as f:
            for line in f:
                last = line
                if 'ssa.fi' not in line:
                    continue
                ev = json.loads(line)
                if ev['round'] != rnd:
                    rnd, fired = ev['round'], {}
                if ev['kind'] == 'rule' and ev['file'].endswith('lib/ssa.fi'):
                    fired.setdefault((ev['line'], ev.get('arm', 0)), set()).add(ev['at'])
        if last and json.loads(last)['round'] != rnd:
            fired.clear()
    return code, labels, fired


def rule_arms():
    """(line, arm) -> pattern for every rule and guarded arm in lib/ssa.fi."""
    arms, rule, depth = {}, None, 0
    for number, line in enumerate(open(os.path.join(ROOT, 'lib', 'ssa.fi')), 1):
        line = line.split(';', 1)[0].strip()
        if line.startswith('rule '):
            rule, arm = number, 0
            arms[number, 0] = line.split('=>')[0].strip()
            depth = int('=>' not in line)
            if depth == 0:
                rule = None
        elif rule and depth == 1 and line.startswith('|'):
            arms[rule, arm] = arms[rule, 0] + ' ' + line
            arm += 1
        elif rule and (line.startswith('if ') or line == 'if'):
            depth += 1
        elif rule and line == 'end':
            depth -= 1
            if depth == 0:
                rule = None
    return arms


def prove(case, code, labels, entry):
    A = [z3.BitVec(f'A{i}', 64) for i in range(6)]
    S = [z3.BitVec(f'S{i}', 64) for i in range(5)]
    ctx = z3.BitVec('CTX', 64)
    init = A + [z3.BitVec('R6', 64)] + S + [ctx, z3.BitVec('R13', 64), z3.BitVec('T0', 64), z3.BitVec('T1', 64)]
    mem0 = z3.Array('MEM', z3.BitVecSort(64), z3.BitVecSort(8))
    ret = lambda k: z3.BitVec(f'ret{k}', 64)
    at = {labels['ext']: 'ext'}
    problems, npaths = [], 0
    solver = z3.Solver()
    solver.set('timeout', 60000)
    base = case.assume(A)
    obligations = []

    def check(claim, cond, what):
        # Polynomial normal form settles most products, which bit-blasting cannot.
        if z3.is_true(z3.simplify(claim, som=True, arith_lhs=True)):
            return
        if has_div(claim) or any(has_div(c) for c in cond):
            memo = {}
            solver.push()
            solver.add(*[abstract(x, memo) for x in [*base, *cond]], z3.Not(abstract(claim, memo)))
            r = solver.check()
            solver.pop()
            if r == z3.unsat:
                return
        solver.push()
        solver.add(*base, *cond, z3.Not(claim))
        r = solver.check()
        model = solver.model() if r == z3.sat else ''
        solver.pop()
        if r != z3.unsat:
            problems.append(f'{what}: {r} {model}')

    for p, how, obligations in execute(code, entry, init, mem0, at, below=bool(base)):
        npaths += 1
        claims = []
        if case.exits != (how == 'exit'):
            problems.append(f'path ends by {how}')
            continue
        names = [q.name for q in inspect.signature(case.want).parameters.values() if q.default is q.empty]
        w = case.want(*[{'A': A, 'ret': ret, 'mem0': mem0}[n] for n in names])
        if w is not None and case.width < 64:
            # An iN result: its low N bits, and its sign-extended form. Split, a narrow product
            # simplifies to an identity that Z3 cannot find by bit-blasting 64-bit multiplies.
            n, r0 = case.width, p.regs[0]
            claims.append((z3.Extract(n - 1, 0, r0) == z3.Extract(n - 1, 0, w), 'result bits'))
            claims.append((r0 == z3.SignExt(64 - n, z3.Extract(n - 1, 0, r0)), 'result form'))
            claims.append((w == z3.SignExt(64 - n, z3.Extract(n - 1, 0, w)), 'meaning form'))
        elif w is not None:
            claims.append((p.regs[0] == w, 'result'))
        if how == 'ret':
            claims += [(p.regs[7 + i] == S[i], f's{i}') for i in range(5)]
            claims.append((p.regs[CTX] == ctx, 'ctx'))
            want_calls = case.calls(A, ret)
            if len(want_calls) != len(p.calls):
                problems.append(f'{len(p.calls)} calls, want {len(want_calls)}')
                continue
            for k, ((kind, tgt, args), (wk, wt, wa)) in enumerate(zip(p.calls, want_calls)):
                if kind != wk:
                    problems.append(f'call {k} is {kind}, want {wk}')
                    continue
                if kind == 'callr':
                    claims.append((tgt == wt, f'call {k} target'))
                elif tgt != (wt if kind == 'dev' else 'ext'):
                    problems.append(f'call {k} goes to {tgt}')
                claims += [(args[i] == wa[i], f'call {k} arg {i}') for i in range(len(wa))]
            # memory: the stores, and nothing else at or above the entry stack pointer
            q = z3.BitVec('probe', 64)
            stored = case.stores(A, ret)
            for a, v, n in stored:
                claims.append((load(p.mem, a, n) == z3.Extract(8 * n - 1, 0, v), 'stored value'))
            outside = z3.And(*[z3.Or(z3.ULT(q, a), z3.UGE(q, a + n)) for a, v, n in stored], z3.UGE(q, BV(SP0)))
            outside = z3.Or(outside, z3.And(*[z3.Or(z3.ULT(q, a), z3.UGE(q, a + n)) for a, v, n in stored],
                                            z3.ULT(q, BV(STACK_LO))))
            if not p.calls:
                claims.append((z3.Implies(outside, p.mem[q] == mem0[q]), 'memory elsewhere'))
        for claim, what in claims:
            check(claim, p.cond, what)
    for cond, claim, what in obligations:
        check(claim, cond, what)
    return npaths, problems


_WORK = {}


def _start(pick, code, labels):
    """A worker's cases, built again from FAMILIES (they hold functions, so they are not sent)."""
    _WORK.update(cases=[c for fam in FAMILIES for c in fam() if pick is None or pick in c.name],
                 code=code, labels=labels)


def _prove(i):
    """Prove case i: (paths, problems, seconds). Cases are independent: each has its own solver and symbols."""
    c, labels, t1 = _WORK['cases'][i], _WORK['labels'], time.time()
    try:
        n, problems = prove(c, _WORK['code'], labels, labels[f'case{i}'])
    except (RuntimeError, AssertionError, z3.Z3Exception) as e:
        n, problems = 0, [str(e)]
    return n, problems, time.time() - t1


def main():
    args = sys.argv[1:]
    verbose = '-v' in args
    pick = args[args.index('-k') + 1] if '-k' in args else None
    fiat = next((a for a in args if a not in ('-v', '-k', pick)), os.path.join(ROOT, 'build', 'fiat'))
    cases = [c for fam in FAMILIES for c in fam() if pick is None or pick in c.name]
    if not cases:
        sys.exit(f'prove_ssa: no cases match {pick!r}')
    t0 = time.time()
    check_abstraction()
    before = time.monotonic()
    code, labels, fired = assemble(fiat, cases, coverage=pick is None)
    assembled = time.monotonic() - before
    bad, paths = 0, 0
    # One process per CPU (PROVE_JOBS overrides); results are reported in case order, as one process would.
    jobs = int(os.environ.get('PROVE_JOBS') or 0) or (
        len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else os.cpu_count() or 1)
    if jobs > 1 and len(cases) > 1:
        import multiprocessing
        pool = multiprocessing.Pool(min(jobs, len(cases)), _start, (pick, code, labels))
        results = pool.imap(_prove, range(len(cases)))
    else:
        pool = None
        _start(pick, code, labels)
        results = map(_prove, range(len(cases)))
    for c, (n, problems, seconds) in zip(cases, results):
        paths += n
        if problems:
            bad += 1
            print(f'FAIL {c.name}: {"; ".join(problems)[:600]}', flush=True)
        elif verbose:
            print(f'ok   {c.name} ({n} paths, {seconds:.1f}s)', flush=True)
    if pool:
        pool.close()
        pool.join()
    missing = 0
    if pick is None:
        for key, pattern in sorted(rule_arms().items()):
            if key not in fired:
                missing += 1
                print(f'FAIL lib/ssa.fi:{key[0]} arm {key[1] + 1}: no proved case fires {pattern}')
        total = len(rule_arms())
        coverage = f'{total - missing}/{total} rule arms fired'
    else:
        coverage = 'filtered, coverage unchecked'
    print(f'prove_ssa: {len(cases) - bad}/{len(cases)} cases proved over {paths} paths; '
          f'{coverage} ({time.time() - t0:.1f}s including {assembled:.1f}s assembly)')
    sys.exit(1 if bad or missing else 0)


if __name__ == '__main__':
    main()
