"""IEEE 754 binary32 and binary64 for meanings (SPEC 15): exact, never the host FPU.

Layer: port L5. A mirror of tools/fm/ieee.c, operation for operation: the same value and flags for every 64-bit
argument, garbage above the format width included, and the same errors (docs/SIMULATE.md section 4).

A positive magnitude is exact: ('q', N, E) is N * 2^E, ('d', A, B, E) is A / B * 2^E, ('s', A, E) is
sqrt(A * 2^E). round_to rounds it once, in RISC-V mode RM (0 RNE, 1 RTZ, 2 RDN, 3 RUP, 4 RMM), detecting
tininess after rounding. Flags are RISC-V's: NV 16, DZ 8, OF 4, UF 2, NX 1.
"""
from __future__ import annotations

from math import isqrt

M = (1 << 64) - 1
NV, DZ, OF, UF, NX = 16, 8, 4, 2, 1


class IeeeError(Exception):
    pass


def _err(msg):
    from .meanings import MeansError
    return MeansError(msg)


# (width, exponent bits, precision, bias)
_FMT = {32: (32, 8, 24, 127), 64: (64, 11, 53, 1023)}


def pw(n: int) -> int:
    """2^n mod 2^64."""
    return 1 << n if n < 64 else 0


def canon(f: int) -> int:
    return 0x7FC00000 if f == 32 else 0x7FF8000000000000


def _pack(F, s, ex, fr):
    return (s << (F[0] - 1) | ex << (F[2] - 1) | fr) & M


def _inf(F, s):
    return _pack(F, s, pw(F[1]) - 1, 0)


def _zero(F, s):
    return _pack(F, s, 0, 0)


def _fields(F, x):
    x &= M if F[0] == 64 else 0xFFFFFFFF
    return x >> (F[0] - 1), x >> (F[2] - 1) & (pw(F[1]) - 1), x & (pw(F[2] - 1) - 1)


def isnan(F, x) -> bool:
    _, ex, fr = _fields(F, x)
    return ex == pw(F[1]) - 1 and fr != 0


def issnan(F, x) -> bool:
    _, ex, fr = _fields(F, x)
    return ex == pw(F[1]) - 1 and fr != 0 and not (fr >> (F[2] - 2) & 1)


def unpack(F, x):
    """('nan', signalling) | ('inf', sign) | ('num', sign, M, E): (-1)^sign M 2^E."""
    s, ex, fr = _fields(F, x)
    if ex == pw(F[1]) - 1:
        return ('nan', int(not (fr >> (F[2] - 2) & 1))) if fr else ('inf', s)
    if ex == 0:
        return ('num', s, fr, 1 - F[3] - (F[2] - 1))
    return ('num', s, fr | pw(F[2] - 1), ex - F[3] - (F[2] - 1))


# ---------------------------------------------------------------- exact magnitudes

def _log2floor(x) -> int:
    if x[0] == 'q':
        return x[1].bit_length() - 1 + x[2]
    if x[0] == 's':
        return (x[1].bit_length() - 1 + x[2]) // 2
    _, A, B, E = x
    t = A.bit_length() - B.bit_length()
    if (A < B << t) if t >= 0 else (A << -t < B):
        t -= 1
    return t + E


def _cmp(a, b):
    return (a > b) - (a < b)


def _scaled(x, k):
    """x / 2^k as (floor mod 2^64, sign of (fraction - 1/2), exact)."""
    if x[0] == 'q':
        N, s = x[1], x[2] - k
        if s >= 0:
            return (N << s) & M, -1, True
        half = N >> (-s - 1) & 1
        st = int(N & ((1 << (-s - 1)) - 1) != 0)
        return (N >> -s) & M, (st if half else -1), not half and not st
    if x[0] == 'd':
        _, A, B, E = x
        s = E - k
        if s >= 0:
            num, den = A << s, B
        elif -s >= 64:
            return 0, -1, False
        else:
            num, den = A, B << -s
        q, r = divmod(num, den)
        return q & M, _cmp(r << 1, den), r == 0
    _, A, E = x
    s = E - 2 * k
    t = -s
    if s >= 0:
        T, frac = A << s, 0
    else:
        T = A >> t if t < 64 else 0
        frac = A & (pw(t) - 1) if t < 64 else A
    r = isqrt(T)
    exact = not frac and T == r * r
    rhs = (2 * r + 1) * (2 * r + 1)
    if s >= 0:
        h = _cmp(T << 2, rhs)
    elif t >= 60:
        h = -1
    else:
        h = _cmp(A << 2, rhs << t)
    return r & M, h, exact


def _rnd(fl, h, exact, s, rm) -> int:
    if exact:
        return 0
    if rm == 0:
        return int(h > 0 or (h == 0 and fl & 1))
    if rm == 1:
        return 0
    if rm == 2:
        return s
    if rm == 3:
        return 1 - s
    if rm == 4:
        return int(h >= 0)
    raise _err(f'ieee: rounding mode {rm}')


def _round_to(F, s, x, rm):
    """Round sign s and exact positive magnitude x to format F: (value, flags)."""
    p, emin, emax = F[2], 1 - F[3], F[3]
    lg = _log2floor(x)
    fl, h, exact = _scaled(x, lg - (p - 1))
    m = fl + _rnd(fl, h, exact, s, rm)
    tiny = lg + (m >> p) < emin
    k = max(lg, emin) - (p - 1)
    fl, h, exact = _scaled(x, k)
    m = fl + _rnd(fl, h, exact, s, rm)
    flags = 0 if exact else NX
    if tiny and not exact:
        flags |= UF
    if m >> p:
        m >>= 1; k += 1
    if m == 0:
        return _zero(F, s), flags
    if m >> (p - 1):
        ue = k + p - 1
        if ue > emax:
            big = rm == 0 or rm == 4 or (rm == 2 and s) or (rm == 3 and not s)
            return (_inf(F, s) if big else _pack(F, s, pw(F[1]) - 2, pw(p - 1) - 1)), OF | NX
        return _pack(F, s, ue + F[3], m - pw(p - 1)), flags
    return _pack(F, s, 0, m), flags


def _dsum(sx, X, ex, sy, Y, ey):
    """(-1)^sx X 2^ex + (-1)^sy Y 2^ey: (sign, ('q', N, E)), N == 0 when the sum is zero."""
    e0 = min(ex, ey)
    a, b = X << (ex - e0), Y << (ey - e0)
    if sx == sy:
        return sx, ('q', a + b, e0)
    if a >= b:
        return sx, ('q', a - b, e0)
    return sy, ('q', b - a, e0)


def _scaled0(Mn, E):
    """A float magnitude M 2^E at 2^0: (floor, half sign, exact)."""
    if E >= 0:
        return Mn << E, -1, True
    r = -E
    fl = Mn >> r if r < 64 else 0
    half = (Mn >> (r - 1)) & 1 if r - 1 < 64 else 0
    st = Mn != 0 if r - 1 >= 64 else (Mn & (pw(r - 1) - 1)) != 0
    return fl, (int(st) if half else -1), not half and not st


# ---------------------------------------------------------------- operations: (value, flags)

def _add(F, a, b, rm):
    A, B = unpack(F, a), unpack(F, b)
    if A[0] == 'nan' or B[0] == 'nan':
        return canon(F[0]), NV if (A[0] == 'nan' and A[1]) or (B[0] == 'nan' and B[1]) else 0
    if A[0] == 'inf' and B[0] == 'inf':
        return (_inf(F, A[1]), 0) if A[1] == B[1] else (canon(F[0]), NV)
    if A[0] == 'inf' or B[0] == 'inf':
        return _inf(F, A[1] if A[0] == 'inf' else B[1]), 0
    sg, m = _dsum(A[1], A[2], A[3], B[1], B[2], B[3])
    if m[1] == 0:
        return _zero(F, A[1] if A[1] == B[1] and A[2] == 0 and B[2] == 0 else int(rm == 2)), 0
    return _round_to(F, sg, m, rm)


def _mul(F, a, b, rm):
    A, B = unpack(F, a), unpack(F, b)
    if A[0] == 'nan' or B[0] == 'nan':
        return canon(F[0]), NV if (A[0] == 'nan' and A[1]) or (B[0] == 'nan' and B[1]) else 0
    s = A[1] ^ B[1]
    if A[0] == 'inf' or B[0] == 'inf':
        if (A[0] == 'num' and A[2] == 0) or (B[0] == 'num' and B[2] == 0):
            return canon(F[0]), NV
        return _inf(F, s), 0
    if A[2] == 0 or B[2] == 0:
        return _zero(F, s), 0
    return _round_to(F, s, ('q', A[2] * B[2], A[3] + B[3]), rm)


def _div(F, a, b, rm):
    A, B = unpack(F, a), unpack(F, b)
    if A[0] == 'nan' or B[0] == 'nan':
        return canon(F[0]), NV if (A[0] == 'nan' and A[1]) or (B[0] == 'nan' and B[1]) else 0
    s = A[1] ^ B[1]
    if A[0] == 'inf':
        return (canon(F[0]), NV) if B[0] == 'inf' else (_inf(F, s), 0)
    if B[0] == 'inf':
        return _zero(F, s), 0
    if B[2] == 0:
        return (canon(F[0]), NV) if A[2] == 0 else (_inf(F, s), DZ)
    if A[2] == 0:
        return _zero(F, s), 0
    return _round_to(F, s, ('d', A[2], B[2], A[3] - B[3]), rm)


def _sqrt(F, a, rm):
    A = unpack(F, a)
    if A[0] == 'nan':
        return canon(F[0]), NV if A[1] else 0
    if A[0] == 'inf':
        return (canon(F[0]), NV) if A[1] else (a, 0)      # the operand as given, unmasked
    if A[2] == 0:
        return a, 0
    if A[1]:
        return canon(F[0]), NV
    return _round_to(F, 0, ('s', A[2], A[3]), rm)


def _fma(F, a, b, c, rm):
    A, B, C = unpack(F, a), unpack(F, b), unpack(F, c)
    zi = (A[0] == 'inf' and B[0] == 'num' and B[2] == 0) or (B[0] == 'inf' and A[0] == 'num' and A[2] == 0)
    if 'nan' in (A[0], B[0], C[0]):
        sig = any(X[0] == 'nan' and X[1] for X in (A, B, C))
        return canon(F[0]), NV if sig or zi else 0
    if zi:
        return canon(F[0]), NV
    ps = A[1] ^ B[1]
    if A[0] == 'inf' or B[0] == 'inf':
        if C[0] == 'inf' and C[1] != ps:
            return canon(F[0]), NV
        return _inf(F, ps), 0
    if C[0] == 'inf':
        return _inf(F, C[1]), 0
    prod = A[2] * B[2]
    sg, m = _dsum(ps, prod, A[3] + B[3], C[1], C[2], C[3])
    if m[1] == 0:
        return _zero(F, ps if ps == C[1] and prod == 0 and C[2] == 0 else int(rm == 2)), 0
    return _round_to(F, sg, m, rm)


def _to_int(F, a, bits, sgn, rm):
    if sgn and bits == 0:
        raise _err('ieee: negative shift count')
    mask = (pw(bits) - 1) & M
    lo = (-pw(bits - 1)) & M if sgn else 0
    hi = (pw(bits - 1) - 1) & M if sgn else mask
    A = unpack(F, a)
    if A[0] == 'nan':
        return hi & mask, NV
    if A[0] == 'inf':
        return (lo if A[1] else hi) & mask, NV
    m, h, exact = _scaled0(A[2], A[3])
    m += _rnd(m & M, h, exact, A[1], rm)
    if A[1] and m:
        bl = m.bit_length()
        if not sgn or bl > bits or (bl == bits and m & ((1 << (bits - 1)) - 1)):
            return lo & mask, NV
    elif m.bit_length() > (bits - 1 if sgn else bits):
        return hi & mask, NV
    low = m & M
    return ((-low if A[1] else low) & M) & mask, 0 if exact else NX


def _round_int(F, a, rm):
    A = unpack(F, a)
    if A[0] == 'nan':
        return a | pw(F[2] - 2), NV if A[1] else 0          # not masked
    if A[0] == 'inf' or A[2] == 0:
        return a, 0
    m, h, exact = _scaled0(A[2], A[3])
    m += _rnd(m & M, h, exact, A[1], rm)
    fl = 0 if exact else NX
    if m == 0:
        return _zero(F, A[1]), fl
    return _round_to(F, A[1], ('q', m, 0), 0)[0], fl


def _jcvt(a):
    F = _FMT[64]
    A = unpack(F, a)
    if A[0] != 'num':
        return 0, NV
    s, Mn = A[1], A[2]
    m, _, exact = _scaled0(Mn, A[3])
    bl, low = m.bit_length(), m & M
    ok = (exact and (bl <= 31 or (bl == 32 and low == 1 << 31) if s else bl <= 31)
          and not (m == 0 and s and Mn != 0) and not (s and Mn == 0))
    return (((-low if s else low) & 0xFFFFFFFF) | int(ok) << 32), 0 if ok else NX


def _from_int(F, v, bits, sgn, rm):
    v &= (pw(bits) - 1) & M
    neg = 0
    if sgn:
        if bits == 0:
            raise _err('ieee: negative shift count')
        if bits <= 64 and v >> (bits - 1):
            neg, v = 1, (pw(bits) - v) & M
    if v == 0:
        return _zero(F, 0), 0
    return _round_to(F, neg, ('q', v, 0), rm)


def _getfmt(f):
    if f not in _FMT:
        raise _err(f'ieee: format {f}')
    return _FMT[f]


def _convert(to, frm, a, rm):
    R = _getfmt(frm)
    A = unpack(R, a)
    if A[0] == 'nan':
        return canon(to), NV if A[1] else 0
    T = _getfmt(to)
    if A[0] == 'inf':
        return _inf(T, A[1]), 0
    if A[2] == 0:
        return _zero(T, A[1]), 0
    return _round_to(T, A[1], ('q', A[2], A[3]), rm)


def compare(F, a, b) -> int:
    """-1, 0, 1, or 2 when unordered."""
    if isnan(F, a) or isnan(F, b):
        return 2
    sa, ea, fa = _fields(F, a)
    sb, eb, fb = _fields(F, b)
    x, y = ea << (F[2] - 1) | fa, eb << (F[2] - 1) | fb
    if sa:
        x = -x
    if sb:
        y = -y
    return _cmp(x, y)


def _minmax(F, a, b, want_max):
    na, nb = isnan(F, a), isnan(F, b)
    fl = NV if issnan(F, a) or issnan(F, b) else 0
    if na and nb:
        return canon(F[0]), fl
    if na or nb:
        return (b if na else a), fl
    c = compare(F, a, b)
    if c == 0:
        sa, sb = a >> (F[0] - 1) & 1, b >> (F[0] - 1) & 1
        return (a if (sa <= sb if want_max else sa >= sb) else b), fl
    return (a if (c > 0) == want_max else b), fl


def _classify(F, a) -> int:
    A = unpack(F, a)
    s, ex, _ = _fields(F, a)
    if A[0] == 'nan':
        return 1 << 8 if A[1] else 1 << 9
    if A[0] == 'inf':
        return 1 << 0 if s else 1 << 7
    if A[2] == 0:
        return 1 << 3 if s else 1 << 4
    if ex == 0:
        return 1 << 2 if s else 1 << 5
    return 1 << 1 if s else 1 << 6


def _prop(F, a, b):
    m = (pw(F[0]) - 1) & M
    q = pw(F[2] - 2)
    if issnan(F, a):
        return (a | q) & m, NV
    if issnan(F, b):
        return (b | q) & m, NV
    if isnan(F, a):
        return a & m, 0
    if isnan(F, b):
        return b & m, 0
    return canon(F[0]), 0


OPS = {'fadd': 4, 'fsub': 4, 'fmul': 4, 'fdiv': 4, 'fsqrt': 3, 'fma': 5, 'f2i': 5, 'i2f': 5, 'f2f': 4,
       'feq': 3, 'flt': 3, 'fle': 3, 'fmin': 3, 'fmax': 3, 'fclass': 2, 'fprop': 3, 'fisnan': 2, 'fissnan': 2,
       'frint': 3, 'fjcvt': 2, 'fbox': 2, 'funbox': 2}


def arity(name: str) -> int:
    return OPS.get(name, -1)


def call(name: str, exc: bool, x: list) -> int:
    """fm_ieee_call: the value, or the flags when exc; MeansError as fiatm."""
    pre = 'fexc.' if exc else ''
    if name not in OPS:
        raise _err(f'ieee: unknown operation {pre}{name}')
    if len(x) != OPS[name]:
        raise _err(f'ieee: {pre}{name} takes {OPS[name]} arguments')
    if name != 'f2f' and x[0] not in (32, 64):
        raise _err(f'ieee: {pre}{name}: format {x[0]}')
    F = _FMT.get(x[0])
    if name == 'fadd':
        v, fl = _add(F, x[1], x[2], x[3])
    elif name == 'fsub':
        v, fl = _add(F, x[1], x[2] ^ pw(F[0] - 1), x[3])
    elif name == 'fmul':
        v, fl = _mul(F, x[1], x[2], x[3])
    elif name == 'fdiv':
        v, fl = _div(F, x[1], x[2], x[3])
    elif name == 'fsqrt':
        v, fl = _sqrt(F, x[1], x[2])
    elif name == 'fma':
        v, fl = _fma(F, x[1], x[2], x[3], x[4])
    elif name == 'f2i':
        v, fl = _to_int(F, x[1], x[2], x[3], x[4])
    elif name == 'i2f':
        v, fl = _from_int(F, x[1], x[2], x[3], x[4])
    elif name == 'f2f':
        v, fl = _convert(x[0], x[1], x[2], x[3])
    elif name in ('feq', 'flt', 'fle'):
        c = compare(F, x[1], x[2])
        if name == 'feq':
            v, fl = int(c == 0), NV if issnan(F, x[1]) or issnan(F, x[2]) else 0
        elif name == 'flt':
            v, fl = int(c == -1), NV if c == 2 else 0
        else:
            v, fl = int(c != 2 and c <= 0), NV if c == 2 else 0
    elif name in ('fmin', 'fmax'):
        v, fl = _minmax(F, x[1], x[2], name == 'fmax')
    elif name == 'fclass':
        v, fl = _classify(F, x[1]), 0
    elif name == 'fprop':
        v, fl = _prop(F, x[1], x[2])
    elif name == 'fisnan':
        v, fl = int(isnan(F, x[1])), 0
    elif name == 'fissnan':
        v, fl = int(issnan(F, x[1])), 0
    elif name == 'frint':
        v, fl = _round_int(F, x[1], x[2])
    elif name == 'fjcvt':
        v, fl = _jcvt(x[1])
    elif name == 'fbox':
        v, fl = ((x[1] & 0xFFFFFFFF) | 0xFFFFFFFF00000000 if F[0] == 32 else x[1]), 0
    else:
        v, fl = (x[1] if F[0] == 64 else x[1] & 0xFFFFFFFF if x[1] >> 32 == 0xFFFFFFFF else 0x7FC00000), 0
    return (fl if exc else v) & M
