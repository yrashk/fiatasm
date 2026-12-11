#!/usr/bin/env python3
"""Meanings of the SSA operations (docs/SSA.md §6), written once.

Each meaning is an expression over 64-bit words in Z3's style. The same code runs on
Python integers (wrapped in `W`) for tools/ssa_interp.py and on Z3 bit-vectors for
spikes/prove_ssa.py, so the interpreter and the prover cannot disagree about what an
operation means.

A value of type iN (N = 8, 16, 32, 64) is held as the 64-bit sign extension of its N bits.
"""
M = (1 << 64) - 1
MIN = 1 << 63

import sys

# Z3 only if the caller loaded it: importing it from tools/ would pick up tools/dis.py in
# place of the standard `dis` (docs/LESSONS.md), and the interpreter does not need it.
z3 = sys.modules.get('z3')


def s64(x):
    x &= M
    return x - (1 << 64) if x & MIN else x


class W:
    """A 64-bit two's-complement word with Z3's operator meanings."""
    __slots__ = ('v',)

    def __init__(self, v):
        self.v = v & M

    def __add__(self, o): return W(self.v + o.v)
    def __sub__(self, o): return W(self.v - o.v)
    def __mul__(self, o): return W(self.v * o.v)
    def __and__(self, o): return W(self.v & o.v)
    def __or__(self, o): return W(self.v | o.v)
    def __xor__(self, o): return W(self.v ^ o.v)
    def __lshift__(self, o): return W(self.v << o.v if o.v < 64 else 0)
    def __rshift__(self, o): return W(s64(self.v) >> min(o.v, 63))          # arithmetic
    def __eq__(self, o): return self.v == o.v
    def __ne__(self, o): return self.v != o.v
    def __lt__(self, o): return s64(self.v) < s64(o.v)                     # signed
    def __le__(self, o): return s64(self.v) <= s64(o.v)
    def __gt__(self, o): return s64(self.v) > s64(o.v)
    def __ge__(self, o): return s64(self.v) >= s64(o.v)


def _z(x):
    return z3 is not None and isinstance(x, (z3.ExprRef,))


def word(x, like):
    """The constant x as a word of the same kind as `like`."""
    return z3.BitVecVal(x & M, 64) if _z(like) else W(x)


def If(c, a, b):
    return z3.If(c, a, b) if _z(a) or _z(b) or _z(c) else (a if c else b)


def LShR(a, b): return z3.LShR(a, b) if _z(a) else W(a.v >> b.v if b.v < 64 else 0)
def ULT(a, b): return z3.ULT(a, b) if _z(a) else a.v < b.v
def ULE(a, b): return z3.ULE(a, b) if _z(a) else a.v <= b.v
def UGT(a, b): return z3.UGT(a, b) if _z(a) else a.v > b.v
def UGE(a, b): return z3.UGE(a, b) if _z(a) else a.v >= b.v
# Division by zero never reaches these: every meaning guards it with If. The W versions
# still return something for it, because If on Python values evaluates both branches.
def UDiv(a, b): return z3.UDiv(a, b) if _z(a) else W(a.v // b.v if b.v else 0)
def URem(a, b): return z3.URem(a, b) if _z(a) else W(a.v % b.v if b.v else 0)


def SDiv(a, b):
    """Signed division truncating toward zero; MIN / -1 wraps to MIN."""
    if _z(a):
        return a / b
    x, y = s64(a.v), s64(b.v)
    if y == 0:
        return W(0)
    q = abs(x) // abs(y)
    return W(-q if (x < 0) != (y < 0) else q)


def SRem(a, b):
    """Signed remainder with the sign of the dividend."""
    if _z(a):
        return z3.SRem(a, b)
    x, y = s64(a.v), s64(b.v)
    if y == 0:
        return W(x)
    r = abs(x) % abs(y)
    return W(-r if x < 0 else r)


def norm(a, n):
    """The low n bits of a, sign-extended: the representation of an iN value."""
    if isinstance(a, int):
        return norm(W(a), n).v
    if n == 64:
        return a
    k = word(64 - n, a)
    return (a << k) >> k


def zx(a, n):
    """The low n bits of a, zero-extended."""
    return a if n == 64 else a & word((1 << n) - 1, a)


def one_if(c, like):
    return If(c, word(1, like), word(0, like))


def binary(op, a, b, n):
    """Meaning of `def x = op a, b` where a and b have type iN."""
    w = lambda x: word(x, a)
    count = b & w(n - 1)
    za, zb = zx(a, n), zx(b, n)
    return {
        'add': lambda: norm(a + b, n),
        'sub': lambda: norm(a - b, n),
        'mul': lambda: norm(a * b, n),
        'and': lambda: a & b,
        'or': lambda: a | b,
        'xor': lambda: a ^ b,
        'shl': lambda: norm(a << count, n),
        'shr': lambda: norm(LShR(za, count), n),
        'sar': lambda: a >> count,
        'udiv': lambda: If(zb == w(0), norm(w(-1), n), norm(UDiv(za, zb), n)),
        'urem': lambda: If(zb == w(0), a, norm(URem(za, zb), n)),
        'sdiv': lambda: If(b == w(0), norm(w(-1), n), norm(SDiv(a, b), n)),
        'srem': lambda: If(b == w(0), a, SRem(a, b)),
        'eq': lambda: one_if(a == b, a),
        'ne': lambda: one_if(a != b, a),
        'slt': lambda: one_if(a < b, a),
        'sle': lambda: one_if(a <= b, a),
        'sgt': lambda: one_if(a > b, a),
        'sge': lambda: one_if(a >= b, a),
        'ult': lambda: one_if(ULT(a, b), a),
        'ule': lambda: one_if(ULE(a, b), a),
        'ugt': lambda: one_if(UGT(a, b), a),
        'uge': lambda: one_if(UGE(a, b), a),
    }[op]()


COMPARE = {'eq', 'ne', 'slt', 'sle', 'sgt', 'sge', 'ult', 'ule', 'ugt', 'uge'}
OPS = ['add', 'sub', 'mul', 'and', 'or', 'xor', 'shl', 'shr', 'sar', 'udiv', 'urem',
       'sdiv', 'srem'] + sorted(COMPARE)


def unary(op, a):
    """Meaning of the i64 bit operations zext8/16/32 and sext8/16/32."""
    n = int(op[4:])
    return zx(a, n) if op.startswith('z') else norm(a, n)


UNARY_OPS = ['zext8', 'zext16', 'zext32', 'sext8', 'sext16', 'sext32']


def convert(op, a, n, t):
    """Meaning of `def x : iT = op a` for op in zext, sext, trunc, where a has type iN."""
    return norm(zx(a, n), t) if op == 'zext' else norm(a, t)


def loaded(v, nbytes, signed, t):
    """Meaning of `def x : iT = [s]loadK p, o` given v, the nbytes at p + o zero-extended."""
    return norm(norm(v, 8 * nbytes) if signed else v, t)


def select(c, a, b):
    """Meaning of `def x = select c, a, b`."""
    return If(c != word(0, c), a, b)

# Integer forms for the interpreter.
BINARY = {op: (lambda op: lambda a, b, n: binary(op, W(a), W(b), n).v)(op) for op in OPS}
UNARY = {op: (lambda op: lambda a: unary(op, W(a)).v)(op) for op in UNARY_OPS}
