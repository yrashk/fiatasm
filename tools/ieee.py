"""IEEE 754 binary32 and binary64 in exact arithmetic, for meanings (SPEC 15).

Values are bit patterns (ints). Every operation returns (result bits, exception flags). Flags use
the RISC-V order: NV 16, DZ 8, OF 4, UF 2, NX 1. Rounding modes use the RISC-V numbers: 0 RNE,
1 RTZ, 2 RDN, 3 RUP, 4 RMM. A NaN result is the canonical quiet NaN; meanings that propagate NaN
payloads (AArch64) say so with `fprop`. Tininess is detected after rounding.

Results are exact: sums, products and quotients are rationals, square roots are compared exactly,
and each result is rounded once."""
from fractions import Fraction
from math import isqrt

NV, DZ, OF, UF, NX = 16, 8, 4, 2, 1
FMT = {32: (8, 24), 64: (11, 53)}           # exponent bits, precision (with the hidden bit)


def canon(f):
    return 0x7FC00000 if f == 32 else 0x7FF8000000000000


def fields(f, x):
    e, p = FMT[f]
    x &= (1 << f) - 1
    return x >> (f - 1), (x >> (p - 1)) & ((1 << e) - 1), x & ((1 << (p - 1)) - 1)


def isnan(f, x):
    e, p = FMT[f]
    _, ex, fr = fields(f, x)
    return ex == (1 << e) - 1 and fr != 0


def issnan(f, x):
    e, p = FMT[f]
    _, ex, fr = fields(f, x)
    return ex == (1 << e) - 1 and fr != 0 and not fr >> (p - 2) & 1


def unpack(f, x):
    """('nan', signalling) | ('inf', sign) | ('num', sign, magnitude as Fraction)."""
    e, p = FMT[f]
    s, ex, fr = fields(f, x)
    bias = (1 << (e - 1)) - 1
    if ex == (1 << e) - 1:
        return ('nan', not fr >> (p - 2) & 1) if fr else ('inf', s)
    if ex == 0:
        return ('num', s, Fraction(fr) * Fraction(2) ** (1 - bias - (p - 1)))
    return ('num', s, Fraction(fr | 1 << (p - 1)) * Fraction(2) ** (ex - bias - (p - 1)))


def pack(f, s, ex, fr):
    e, p = FMT[f]
    return (s << (f - 1)) | (ex << (p - 1)) | fr


def inf(f, s):
    e, p = FMT[f]
    return pack(f, s, (1 << e) - 1, 0)


def zero(f, s):
    return pack(f, s, 0, 0)


def pow2(k):
    return Fraction(2) ** k


# An exact positive magnitude: ('q', rational) or ('s', rational r) meaning sqrt(r).
def log2floor(x):
    kind, v = x
    e = v.numerator.bit_length() - v.denominator.bit_length()
    if pow2(e) > v:
        e -= 1
    elif pow2(e + 1) <= v:
        e += 1
    return e // 2 if kind == 's' else e


def scaled(x, k):
    """x / 2^k as (floor, sign of (fraction - 1/2), exact)."""
    kind, v = x
    if kind == 'q':
        n = v / pow2(k)
        fl = n.numerator // n.denominator
        d = n - fl
        h = Fraction(1, 2)
        return fl, (d > h) - (d < h), d == 0
    t2 = v / pow2(2 * k)
    fl = isqrt(t2.numerator // t2.denominator)
    h = Fraction(2 * fl + 1, 2) ** 2
    return fl, (t2 > h) - (t2 < h), t2 == fl * fl


def rnd(fl, h, exact, s, rm):
    if exact:
        return fl
    if rm == 0:
        return fl + (h > 0 or (h == 0 and fl & 1))
    if rm == 1:
        return fl
    if rm == 2:
        return fl + s
    if rm == 3:
        return fl + (1 - s)
    if rm == 4:
        return fl + (h >= 0)
    raise ValueError(f'rounding mode {rm}')


def round_to(f, s, x, rm):
    """Round sign s and exact positive magnitude x to format f."""
    e, p = FMT[f]
    bias = (1 << (e - 1)) - 1
    emin, emax = 1 - bias, bias
    lg = log2floor(x)
    # tininess after rounding: round with an unbounded exponent
    m = rnd(*scaled(x, lg - (p - 1)), s, rm)
    tiny = lg + (m >> p) < emin
    k = max(lg, emin) - (p - 1)
    fl, h, exact = scaled(x, k)
    m = rnd(fl, h, exact, s, rm)
    flags = 0 if exact else NX
    if tiny and not exact:
        flags |= UF
    if m >> p:
        m >>= 1
        k += 1
    if m == 0:
        return zero(f, s), flags
    if m >> (p - 1):
        ue = k + p - 1
        if ue > emax:
            big = rm == 0 or rm == 4 or (rm == 2 and s) or (rm == 3 and not s)
            return (inf(f, s) if big else pack(f, s, (1 << e) - 2, (1 << (p - 1)) - 1)), OF | NX
        return pack(f, s, ue + bias, m - (1 << (p - 1))), flags
    return pack(f, s, 0, m), flags


def from_rational(f, v, rm, zero_sign):
    if v == 0:
        return zero(f, zero_sign), 0
    return round_to(f, int(v < 0), ('q', abs(v)), rm)


def signed(u):
    return -u[2] if u[1] else u[2]


def add(f, a, b, rm):
    A, B = unpack(f, a), unpack(f, b)
    if A[0] == 'nan' or B[0] == 'nan':
        return canon(f), NV if (A[0] == 'nan' and A[1]) or (B[0] == 'nan' and B[1]) else 0
    if A[0] == 'inf' and B[0] == 'inf':
        return (inf(f, A[1]), 0) if A[1] == B[1] else (canon(f), NV)
    if A[0] == 'inf' or B[0] == 'inf':
        return inf(f, (A if A[0] == 'inf' else B)[1]), 0
    v = signed(A) + signed(B)
    zs = A[1] if A[1] == B[1] and A[2] == 0 and B[2] == 0 else int(rm == 2)
    return from_rational(f, v, rm, zs)


def neg(f, x):
    return x ^ (1 << (f - 1))


def sub(f, a, b, rm):
    return add(f, a, neg(f, b), rm)


def mul(f, a, b, rm):
    A, B = unpack(f, a), unpack(f, b)
    if A[0] == 'nan' or B[0] == 'nan':
        return canon(f), NV if (A[0] == 'nan' and A[1]) or (B[0] == 'nan' and B[1]) else 0
    s = A[1] ^ B[1]
    if A[0] == 'inf' or B[0] == 'inf':
        if (A[0] == 'num' and A[2] == 0) or (B[0] == 'num' and B[2] == 0):
            return canon(f), NV
        return inf(f, s), 0
    return from_rational(f, signed(A) * signed(B), rm, s)


def div(f, a, b, rm):
    A, B = unpack(f, a), unpack(f, b)
    if A[0] == 'nan' or B[0] == 'nan':
        return canon(f), NV if (A[0] == 'nan' and A[1]) or (B[0] == 'nan' and B[1]) else 0
    s = A[1] ^ B[1]
    if A[0] == 'inf':
        return (canon(f), NV) if B[0] == 'inf' else (inf(f, s), 0)
    if B[0] == 'inf':
        return zero(f, s), 0
    if B[2] == 0:
        return (canon(f), NV) if A[2] == 0 else (inf(f, s), DZ)
    return from_rational(f, signed(A) / signed(B), rm, s)


def sqrt(f, a, rm):
    A = unpack(f, a)
    if A[0] == 'nan':
        return canon(f), NV if A[1] else 0
    if A[0] == 'inf':
        return (canon(f), NV) if A[1] else (a, 0)
    if A[2] == 0:
        return a, 0
    if A[1]:
        return canon(f), NV
    return round_to(f, 0, ('s', A[2]), rm)


def fma(f, a, b, c, rm):
    """a * b + c, rounded once."""
    A, B, C = unpack(f, a), unpack(f, b), unpack(f, c)
    zero_inf = (A[0] == 'inf' and B[0] == 'num' and B[2] == 0) or (B[0] == 'inf' and A[0] == 'num' and A[2] == 0)
    if A[0] == 'nan' or B[0] == 'nan' or C[0] == 'nan':
        sig = any(X[0] == 'nan' and X[1] for X in (A, B, C))
        return canon(f), NV if sig or zero_inf else 0
    if zero_inf:
        return canon(f), NV
    ps = A[1] ^ B[1]
    if A[0] == 'inf' or B[0] == 'inf':
        if C[0] == 'inf' and C[1] != ps:
            return canon(f), NV
        return inf(f, ps), 0
    if C[0] == 'inf':
        return inf(f, C[1]), 0
    prod = signed(A) * signed(B)
    v = prod + signed(C)
    zs = ps if ps == C[1] and prod == 0 and C[2] == 0 else int(rm == 2)
    return from_rational(f, v, rm, zs)


def to_int(f, a, bits, sgn, rm):
    """Float to a bits-wide integer (two's complement, masked). NaN and overflow saturate (RISC-V)."""
    lo, hi = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1) if sgn else (0, (1 << bits) - 1)
    mask = (1 << bits) - 1
    A = unpack(f, a)
    if A[0] == 'nan':
        return hi & mask, NV
    if A[0] == 'inf':
        return (lo if A[1] else hi) & mask, NV
    fl, h, exact = scaled(('q', A[2]), 0) if A[2] else (0, -1, True)
    m = rnd(fl, h, exact, A[1], rm)
    v = -m if A[1] else m
    if v < lo or v > hi:
        return (lo if v < lo else hi) & mask, NV
    return v & mask, 0 if exact else NX


def round_int(f, a, rm):
    """Round to an integral value in the same format (Arm FRINT*): a NaN gives its quiet form, zero keeps its sign."""
    A = unpack(f, a)
    if A[0] == 'nan':
        e, p = FMT[f]
        return a | 1 << (p - 2), NV if A[1] else 0
    if A[0] == 'inf' or A[2] == 0:
        return a, 0
    fl, h, exact = scaled(('q', A[2]), 0)
    m = rnd(fl, h, exact, A[1], rm)
    if m == 0:
        return zero(f, A[1]), 0 if exact else NX
    v, _ = from_rational(f, Fraction(-m if A[1] else m), 0, 0)
    return v, 0 if exact else NX


def js_convert(a):
    """Arm FJCVTZS: binary64 to int32 by truncation, modulo 2^32; NaN and infinity give 0. Bit 32 of the result is
    1 when the conversion was exact and in range (the Z flag)."""
    A = unpack(64, a)
    if A[0] != 'num':
        return 0, NV
    fl, h, exact = scaled(('q', A[2]), 0)
    v = -fl if A[1] else fl
    ok = exact and -(1 << 31) <= v < (1 << 31) and not (v == 0 and A[1] and A[2] != 0) and not (A[1] and A[2] == 0)
    return (v & 0xFFFFFFFF) | (int(ok) << 32), 0 if ok else NX


def from_int(f, v, bits, sgn, rm):
    v &= (1 << bits) - 1
    if sgn and v >> (bits - 1):
        v -= 1 << bits
    return from_rational(f, Fraction(v), rm, 0)


def convert(to, frm, a, rm):
    A = unpack(frm, a)
    if A[0] == 'nan':
        return canon(to), NV if A[1] else 0
    if A[0] == 'inf':
        return inf(to, A[1]), 0
    if A[2] == 0:
        return zero(to, A[1]), 0
    return round_to(to, A[1], ('q', A[2]), rm)


def compare(f, a, b):
    """-1, 0, 1, or None when unordered."""
    A, B = unpack(f, a), unpack(f, b)
    if A[0] == 'nan' or B[0] == 'nan':
        return None

    def val(X):
        return (Fraction(-1) if X[1] else Fraction(1)) * 10 ** 400 if X[0] == 'inf' else signed(X)
    x, y = val(A), val(B)
    return (x > y) - (x < y)


def eq(f, a, b):
    c = compare(f, a, b)
    return int(c == 0), NV if issnan(f, a) or issnan(f, b) else 0


def lt(f, a, b):
    c = compare(f, a, b)
    return int(c == -1), NV if c is None else 0


def le(f, a, b):
    c = compare(f, a, b)
    return int(c is not None and c <= 0), NV if c is None else 0


def minmax(f, a, b, want_max):
    """RISC-V fmin/fmax: a NaN operand yields the other; -0 is less than +0."""
    flags = NV if issnan(f, a) or issnan(f, b) else 0
    na, nb = isnan(f, a), isnan(f, b)
    if na and nb:
        return canon(f), flags
    if na or nb:
        return (b if na else a), flags
    c = compare(f, a, b)
    if c == 0:
        sa = a >> (f - 1) & 1
        sb = b >> (f - 1) & 1
        pick_a = (sa <= sb) if want_max else (sa >= sb)
        return (a if pick_a else b), flags
    return (a if (c > 0) == want_max else b), flags


def classify(f, a):
    """RISC-V fclass: one bit of ten."""
    A = unpack(f, a)
    s, ex, fr = fields(f, a)
    if A[0] == 'nan':
        return (1 << 8 if A[1] else 1 << 9), 0
    if A[0] == 'inf':
        return (1 << 0 if s else 1 << 7), 0
    if A[2] == 0:
        return (1 << 3 if s else 1 << 4), 0
    if ex == 0:
        return (1 << 2 if s else 1 << 5), 0
    return (1 << 1 if s else 1 << 6), 0


def prop(f, a, b):
    """AArch64 NaN propagation (FPCR.DN = 0): the first signalling NaN, quieted, else the first NaN."""
    e, p = FMT[f]
    quiet = 1 << (p - 2)
    for x in (a, b):
        if issnan(f, x):
            return (x | quiet) & ((1 << f) - 1), NV
    for x in (a, b):
        if isnan(f, x):
            return x & ((1 << f) - 1), 0
    return canon(f), 0


def box(f, x):
    return (x & 0xFFFFFFFF) | 0xFFFFFFFF00000000 if f == 32 else x


def unbox(f, x):
    if f == 64:
        return x
    return x & 0xFFFFFFFF if x >> 32 == 0xFFFFFFFF else 0x7FC00000


# name -> (function over (args...), arity). Each returns (value, flags).
OPS = {
    'fadd': (lambda f, a, b, rm: add(f, a, b, rm), 4),
    'fsub': (lambda f, a, b, rm: sub(f, a, b, rm), 4),
    'fmul': (lambda f, a, b, rm: mul(f, a, b, rm), 4),
    'fdiv': (lambda f, a, b, rm: div(f, a, b, rm), 4),
    'fsqrt': (lambda f, a, rm: sqrt(f, a, rm), 3),
    'fma': (lambda f, a, b, c, rm: fma(f, a, b, c, rm), 5),
    'f2i': (lambda f, a, bits, sgn, rm: to_int(f, a, bits, sgn, rm), 5),
    'i2f': (lambda f, v, bits, sgn, rm: from_int(f, v, bits, sgn, rm), 5),
    'f2f': (lambda to, frm, a, rm: convert(to, frm, a, rm), 4),
    'feq': (lambda f, a, b: eq(f, a, b), 3),
    'flt': (lambda f, a, b: lt(f, a, b), 3),
    'fle': (lambda f, a, b: le(f, a, b), 3),
    'fmin': (lambda f, a, b: minmax(f, a, b, False), 3),
    'fmax': (lambda f, a, b: minmax(f, a, b, True), 3),
    'fclass': (lambda f, a: classify(f, a), 2),
    'fprop': (lambda f, a, b: prop(f, a, b), 3),
    'fisnan': (lambda f, a: (int(isnan(f, a)), 0), 2),
    'fissnan': (lambda f, a: (int(issnan(f, a)), 0), 2),
    'frint': (lambda f, a, rm: round_int(f, a, rm), 3),
    'fjcvt': (lambda f, a: js_convert(a), 2),
    'fbox': (lambda f, a: (box(f, a), 0), 2),
    'funbox': (lambda f, a: (unbox(f, a), 0), 2),
}


def call(name, args):
    """`fadd(...)` gives the value, `fexc.fadd(...)` its flags."""
    exc = name.startswith('fexc.')
    fn, n = OPS[name[5:] if exc else name]
    if len(args) != n:
        raise ValueError(f'{name} takes {n} arguments')
    if args[0] not in FMT and name not in ('fexc.f2f', 'f2f'):
        raise ValueError(f'{name}: format {args[0]}')
    v, fl = fn(*args)
    return fl if exc else v
