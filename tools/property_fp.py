"""Concrete floating-point oracles for properties, independent of Fiat's IEEE engine.

Z3 evaluates ground IEEE expressions here. This is a numerical reference, not
a universal proof. NaN payloads are compared separately by the runner.
"""
from functools import lru_cache
import math
import struct


MASK = (1 << 64) - 1


def number(w, bits):
    return struct.unpack({16:'<e',32:'<f',64:'<d'}[w], (bits & ((1 << w)-1)).to_bytes(w//8, 'little'))[0]


def canonical(w, bits):
    if not math.isnan(number(w, bits)):
        return bits
    return ((bits >> w) << w) | ({16:0x7e00,32:0x7fc00000,64:0x7ff8000000000000}[w])


def as_bits(w, term):
    import z3
    if z3.is_true(z3.simplify(z3.fpIsNaN(term))):
        return canonical(w, MASK) & ((1 << w)-1)
    return z3.simplify(z3.fpToIEEEBV(term)).as_long()


@lru_cache(maxsize=4096)
def evaluate(op, w, *args):
    import z3
    if w not in (16, 32, 64):
        raise ValueError('expected binary16, binary32 or binary64')
    if op == 'canon':
        return canonical(w, args[0])
    if op == 'class':
        bits = args[0] & ((1 << w)-1)
        x = number(w, bits)
        sign = bits >> (w-1)
        if math.isnan(x):
            return 512 if bits & (1 << ({16:9,32:22,64:51}[w])) else 256
        if math.isinf(x):
            return 1 if sign else 128
        if not x:
            return 8 if sign else 16
        if abs(x) < 2.0 ** ({16:-14,32:-126,64:-1022}[w]):
            return 4 if sign else 32
        return 2 if sign else 64

    mode, *values = args
    rm = (z3.RNE, z3.RTZ, z3.RTN, z3.RTP, z3.RNA)[mode]()
    sort = {16:z3.Float16,32:z3.Float32,64:z3.Float64}[w]()
    if op == 'from_int':
        bits, signed, v = values
        convert = z3.fpSignedToFP if signed else z3.fpUnsignedToFP
        return as_bits(w, convert(rm, z3.BitVecVal(v, bits), sort))
    if op == 'convert':
        src, v = values
        src_sort = {16:z3.Float16,32:z3.Float32,64:z3.Float64}[src]()
        return as_bits(w, z3.fpToFP(rm, z3.fpBVToFP(z3.BitVecVal(v, src), src_sort), sort))

    if op.startswith('to_'):
        bits, signed, v = values
        values = [v, bits, signed]
    a = z3.fpBVToFP(z3.BitVecVal(values[0], w), sort)
    if op.startswith('to_') or op == 'round':
        rounded = as_bits(w, z3.fpRoundToIntegral(rm, a))
        x = number(w, rounded)
        if op == 'round':
            limit = values[1]
            if limit and not -(1 << (limit-1)) <= x < (1 << (limit-1)):
                return as_bits(w, z3.FPVal(-(1 << (limit-1)), sort))
            return rounded
        bits, signed = values[1:]
        lo = -(1 << (bits-1)) if signed else 0
        hi = (1 << (bits-signed))-1
        if op == 'to_x64' and not lo <= x <= hi:
            return lo & MASK
        if op == 'to_js':
            return (int(x) if math.isfinite(x) else 0) & 0xffffffff
        if math.isnan(x):
            v = hi if op == 'to_rv' else 0
        else:
            v = int(max(lo, min(hi, x)))
        if op == 'to_rv' and bits == 32:
            return ((v & 0xffffffff) ^ 0x80000000) - 0x80000000 & MASK
        return v & ((1 << bits)-1)

    if op == 'sqrt':
        return as_bits(w, z3.fpSqrt(rm, a))
    x, y = (number(w, v) for v in values[:2])
    if op in ('eq', 'lt', 'le', 'unordered'):
        return int({'eq': x == y, 'lt': x < y, 'le': x <= y,
                    'unordered': math.isnan(x) or math.isnan(y)}[op])
    if 'min' in op or 'max' in op:
        lhs, rhs = values[:2]
        mask = (1 << w)-1
        if op.startswith('x86'):
            return (lhs if (x < y if 'min' in op else x > y) else rhs) & mask
        if math.isnan(x) or math.isnan(y):
            if op.startswith('arm'):
                if any(evaluate('class', w, v) == 256 for v in (lhs, rhs)):
                    return canonical(w, MASK) & mask
                return canonical(w, rhs if math.isnan(x) else lhs) & mask
            if op.startswith('num'):
                return canonical(w, rhs if math.isnan(x) else lhs) & mask
            return canonical(w, MASK) & mask
        if x == y == 0:
            return (lhs | rhs if 'min' in op else lhs & rhs) & mask
        return (lhs if (x < y if 'min' in op else x > y) else rhs) & mask
    b = z3.fpBVToFP(z3.BitVecVal(values[1], w), sort)
    if op == 'fma':
        c = z3.fpBVToFP(z3.BitVecVal(values[2], w), sort)
        return as_bits(w, z3.fpFMA(rm, a, b, c))
    fn = {'add': z3.fpAdd, 'sub': z3.fpSub, 'mul': z3.fpMul, 'div': z3.fpDiv}[op]
    return as_bits(w, fn(rm, a, b))


def packed(op, w, x, y):
    """One IEEE lane at the architectural default rounding mode or a fixed override."""
    sign = 1 << (w-1)
    if op == 'abs':
        return x & ~sign
    if op == 'neg':
        return x ^ sign
    if op == 'copysign':
        return (x & ~sign) | (y & sign)
    if op in ('eq','ne','lt','gt','le','ge'):
        a,b = number(w,x),number(w,y)
        return int(dict(eq=a==b,ne=a!=b,lt=a<b,gt=a>b,le=a<=b,ge=a>=b)[op])
    if op.startswith('round'):
        return evaluate('round',w,int(op[-1]),x,0)
    if op.startswith('from_'):
        return evaluate('from_int',w,0,w,int(op[-1]=='s'),x)
    if op.startswith('to_'):
        return evaluate('to_arm',w,int(op[-1]),w,int(op[-2]=='s'),x) & ((1<<w)-1)
    if op in ('subr','divr'):
        op,x,y = op[:-1],y,x
    return evaluate(op,w,0,x,y)


def matches(op, w, expected, actual):
    # Preserve signs of zero and exact payloads for bitwise instructions. IEEE
    # arithmetic may choose a different quiet NaN payload on different engines.
    if op.startswith('to_') or op in ('abs','neg','copysign','x86min','x86max'):
        return actual == expected
    if math.isnan(number(w,expected)):
        quiet = 1 << ({16:9,32:22,64:51}[w])
        return math.isnan(number(w,actual)) and bool(actual & quiet)
    return actual == expected
