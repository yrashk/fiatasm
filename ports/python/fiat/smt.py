"""SMT-LIB2 export of a statement's meaning (docs/SIMULATE.md section 5).

Layer: port L5. The bound IR runs symbolically: inputs are declared constants, every compound term gets a name
(`(define-fun t.N () SORT TERM)`, the same text always the same name, numbered in the order terms are built), so
the script grows linearly with the meaning. Terms whose operands are all constants fold with the interpreter's
operations (fiat.meanings), which the export must agree with. `if` runs both arms and merges the state with `ite`.

Names: in.r.FILE.N and in.s.NAME (registers and scalars read), in.mem (bytes, if the meaning touches memory),
undef.N (one per `undefined` read: free), out.pc, out.trap (0, or K for the K-th trap reason listed in the header),
out.r.FILE.N and out.s.NAME (each register and scalar the meaning may write), out.mem (if it may store).
Floating point uses the FloatingPoint theory and Z3's fp.to_ieee_bv: the logic is QF_ABVFP, else QF_ABV.
"""
from __future__ import annotations

from . import ieee754
from .meanings import MeansError, binop as mbinop, call as mcall, unop as munop, sg

M = (1 << 64) - 1
BV = '(_ BitVec 64)'
B8 = '(_ BitVec 8)'
MEM = '(Array (_ BitVec 64) (_ BitVec 8))'
RMS = ('RNE', 'RTZ', 'RTN', 'RTP', 'RNA')
_FPF = {32: (8, 24), 64: (11, 53)}


def bv(v: int, w: int = 64) -> str:
    return f'#x{v & ((1 << w) - 1):0{w // 4}x}' if w % 4 == 0 else f'#b{v & ((1 << w) - 1):0{w}b}'


class _Fault(Exception):
    """An operation the interpreter faults on: it exports as a fresh undef.N."""


class Out:
    """The script: declarations and named definitions in order."""

    def __init__(s):
        s.lines: list = []
        s.names: dict = {}
        s.n = 0
        s.undefs = 0
        s.fp = False

    def name(s, sort, term):
        key = (sort, term)
        if key not in s.names:
            s.n += 1
            nm = f't.{s.n}'
            s.lines.append(f'(define-fun {nm} () {sort} {term})')
            s.names[key] = nm
        return s.names[key]

    def declare(s, nm, sort):
        s.lines.append(f'(declare-const {nm} {sort})')
        return nm

    def undef(s):
        s.undefs += 1
        return s.declare(f'undef.{s.undefs}', BV)


class State:
    """Registers {(file, i): value}, scalars {name: value}, temporaries, mem, npc, trap code: a value is an int or
    the name of a (_ BitVec 64) term."""

    def __init__(s):
        s.R: dict = {}
        s.S: dict = {}
        s.T: dict = {}
        s.mem = None
        s.npc = None
        s.trap = 0

    def copy(s):
        c = State()
        c.R, c.S, c.T = dict(s.R), dict(s.S), dict(s.T)
        c.mem, c.npc, c.trap = s.mem, s.npc, s.trap
        return c


class Exporter:
    def __init__(s, lib, here, size):
        s.lib, s.here, s.size = lib, here & M, size
        s.o = Out()
        s.inputs: dict = {}          # (kind, name) -> symbol, kind 'r' | 's' | 'mem'
        s.traps: list = []
        s.wrote_r: set = set()
        s.wrote_s: set = set()
        s.stored = False
        s.file_order = {f: k for k, f in enumerate(lib.files)}
        s.scalar_order = {n: k for k, n in enumerate(lib.scalars)}

    # ---- terms

    def t(self, v):
        return bv(v) if isinstance(v, int) else v

    def mk(s, term):
        return s.o.name(BV, term)

    def mkb(s, term):
        """A Bool term, named."""
        return s.o.name('Bool', term)

    def b2v(s, c):
        if c == 'true':
            return 1
        if c == 'false':
            return 0
        return s.mk(f'(ite {c} {bv(1)} {bv(0)})')

    def ite(s, c, a, b):
        """c a Bool term; a, b values."""
        if a == b:
            return a
        if c == 'true':
            return a
        if c == 'false':
            return b
        return s.mk(f'(ite {c} {s.t(a)} {s.t(b)})')

    def nz(s, v):
        """The Bool `v != 0`."""
        if isinstance(v, int):
            return 'true' if v else 'false'
        return s.mkb(f'(distinct {v} {bv(0)})')

    def eqb(s, a, b):
        if isinstance(a, int) and isinstance(b, int):
            return 'true' if a == b else 'false'
        return s.mkb(f'(= {s.t(a)} {s.t(b)})')

    def notb(s, c):
        return {'true': 'false', 'false': 'true'}.get(c) or s.mkb(f'(not {c})')

    def andb(s, *cs):
        cs = [c for c in cs if c != 'true']
        if 'false' in cs:
            return 'false'
        if not cs:
            return 'true'
        return cs[0] if len(cs) == 1 else s.mkb(f'(and {" ".join(cs)})')

    def orb(s, *cs):
        cs = [c for c in cs if c != 'false']
        if 'true' in cs:
            return 'true'
        if not cs:
            return 'false'
        return cs[0] if len(cs) == 1 else s.mkb(f'(or {" ".join(cs)})')

    def input(s, kind, name, sort=BV):
        key = (kind, name)
        if key not in s.inputs:
            nm = {'r': lambda: f'in.r.{name[0]}.{name[1]}', 's': lambda: f'in.s.{name}', 'mem': lambda: 'in.mem'}[kind]()
            s.inputs[key] = s.o.declare(nm, sort)
        return s.inputs[key]

    def reg(s, st, f, i):
        if (f, i) not in st.R:
            if f not in s.lib.files or i >= s.lib.files[f][0]:
                raise MeansError('cannot compile ? (unknown register or state)')
            st.R[f, i] = s.input('r', (f, i))
        return st.R[f, i]

    def scalar(s, st, n):
        if n not in st.S:
            if n not in s.lib.scalars:
                raise MeansError('cannot compile ? (unknown register or state)')
            st.S[n] = s.input('s', n)
        return st.S[n]

    def memory(s, st):
        if st.mem is None:
            st.mem = s.input('mem', 'mem', MEM)
        return st.mem

    # ---- integer operations

    def binop(s, o, a, b):
        if isinstance(a, int) and isinstance(b, int):
            v = mbinop(o, a, b)
            return s.o.undef() if v is None else v
        A, B = s.t(a), s.t(b)
        ops = {'+': 'bvadd', '-': 'bvsub', '*': 'bvmul', '&': 'bvand', '|': 'bvor', '^': 'bvxor',
               '<<': 'bvshl', '>>': 'bvashr'}
        if o in ops:
            return s.mk(f'({ops[o]} {A} {B})')
        cmp = {'==': '=', '!=': 'distinct', '<': 'bvslt', '<=': 'bvsle', '>': 'bvsgt', '>=': 'bvsge'}
        if o in cmp:
            return s.b2v(s.mkb(f'({cmp[o]} {A} {B})'))
        if o in ('/', '%'):
            q = s.mk(f'({"bvsdiv" if o == "/" else "bvsrem"} {A} {B})')
            return s.ite(s.eqb(b, 0), s.o.undef(), q)
        raise MeansError(f'bad operator {o}')

    def unop(s, o, a):
        if isinstance(a, int):
            return munop(o, a)
        if o == '-':
            return s.mk(f'(bvneg {a})')
        if o == '~':
            return s.mk(f'(bvnot {a})')
        return s.b2v(s.mkb(f'(= {a} {bv(0)})'))

    def const(s, v, what):
        if not isinstance(v, int):
            raise MeansError(f'SMT: {what} must be a constant')
        return v

    def ext(s, f, n, x):
        """sext/zext of the low n bits, n a constant 1..64 (0 for zext)."""
        if n == 64:
            return x
        if n == 0:
            return 0
        return s.mk(f'((_ {"sign" if f == "sext" else "zero"}_extend {64 - n}) ((_ extract {n - 1} 0) {s.t(x)}))')

    def call(s, st, f, a):
        if f != 'load' and all(isinstance(x, int) for x in a):
            try:
                v = mcall(f, a)
            except MeansError:
                return s.o.undef()          # the interpreter faults: the export says nothing about the run
            return s.o.undef() if v is None else v & M
        T = [s.t(x) for x in a]
        if f in ('sext', 'zext'):
            n = a[0]
            if isinstance(n, int):
                if (f == 'sext' and not 1 <= n <= 64) or n > 64:
                    return s.o.undef()
                return s.ext(f, n, a[1])
            if f == 'zext':
                return s.ite(s.mkb(f'(bvuge {T[0]} {bv(64)})'), a[1],
                             s.binop('&', a[1], s.binop('-', s.binop('<<', 1, n), 1)))
            sh = s.binop('-', 64, n)
            return s.binop('>>', s.binop('<<', a[1], sh), sh)
        if f in ('ult', 'ule'):
            return s.b2v(s.mkb(f'(bv{f} {T[0]} {T[1]})'))
        if f == 'lshr':
            return s.mk(f'(bvlshr {T[0]} {T[1]})')
        if f in ('udiv', 'urem'):
            q = s.mk(f'(bv{f} {T[0]} {T[1]})')
            return s.ite(s.eqb(a[1], 0), s.o.undef(), q)
        if f in ('mulh', 'mulhu', 'mulhsu'):
            x = 'sign' if f in ('mulh', 'mulhsu') else 'zero'
            y = 'sign' if f == 'mulh' else 'zero'
            return s.mk(f'((_ extract 127 64) (bvmul ((_ {x}_extend 64) {T[0]}) ((_ {y}_extend 64) {T[1]})))')
        if f in ('udiv128', 'urem128', 'sdiv128', 'srem128'):
            op = {'udiv128': 'bvudiv', 'urem128': 'bvurem', 'sdiv128': 'bvsdiv', 'srem128': 'bvsrem'}[f]
            x = 'sign' if f[0] == 's' else 'zero'
            q = s.mk(f'((_ extract 63 0) ({op} (concat {T[0]} {T[1]}) ((_ {x}_extend 64) {T[2]})))')
            return s.ite(s.eqb(a[2], 0), s.o.undef(), q)
        if f == 'load':
            n = s.const(a[0], 'the width of load')
            mem = s.memory(st)
            parts = [s.o.name(B8, f'(select {mem} {s.t(s.binop("+", a[1], k))})') for k in range(min(n, 8))]
            if not parts:
                return 0
            v = parts[-1] if len(parts) == 1 else s.o.name(f'(_ BitVec {8 * len(parts)})', f'(concat {" ".join(reversed(parts))})')
            return v if len(parts) == 8 else s.mk(f'((_ zero_extend {64 - 8 * len(parts)}) {v})')
        if f in ('clz', 'ctz'):
            order = range(63, -1, -1) if f == 'clz' else range(64)
            v = 64
            for k, i in reversed(list(enumerate(order))):
                v = s.ite(s.mkb(f'(= ((_ extract {i} {i}) {T[0]}) #b1)'), k, v)
            return v
        if f == 'cpop':
            return s.mk('(bvadd ' + ' '.join(f'((_ zero_extend 63) ((_ extract {i} {i}) {T[0]}))' for i in range(64)) + ')')
        if f in ('clmul', 'clmulh', 'clmulr'):
            w = s.o.name('(_ BitVec 128)', f'((_ zero_extend 64) {T[0]})')
            acc = '(_ bv0 128)'
            for i in range(64):
                acc = s.o.name('(_ BitVec 128)', f'(bvxor {acc} (ite (= ((_ extract {i} {i}) {T[1]}) #b1) '
                               f'(bvshl {w} (_ bv{i} 128)) (_ bv0 128)))')
            hi, lo = {'clmul': (63, 0), 'clmulh': (127, 64), 'clmulr': (126, 63)}[f]
            return s.mk(f'((_ extract {hi} {lo}) {acc})')
        if f == 'crc32':
            nb = s.const(a[3], 'the byte count of crc32')
            if nb > 1 << 20:
                return s.o.undef()
            acc = s.binop('&', a[1], 0xFFFFFFFF)
            for k in range(8 * nb):
                if k < 64:
                    acc = s.binop('^', acc, s.binop('&', s.call(st, 'lshr', [a[2], k]), 1))
                acc = s.binop('^', s.call(st, 'lshr', [acc, 1]), s.ite(s.nz(s.binop('&', acc, 1)), a[0], 0))
            return acc
        if f == 'fits':
            n = s.const(a[0], 'the width of fits')
            if n == 0:
                return s.o.undef()
            if n >= 64:
                return 1
            return s.b2v(s.eqb(s.ext('sext', n, a[1]), a[1]))
        if f == 'decodebitmasks':
            return s.bitmasks(a)
        if f.startswith('fexc.') or ieee754.arity(f) >= 0:
            exc = f.startswith('fexc.')
            try:
                return FP(s, f[5:] if exc else f, a).compute()[1 if exc else 0]
            except _Fault:
                return s.o.undef()
        raise MeansError(f)

    def bitmasks(s, a):
        """decodebitmasks(N, immr, imms), not all constant: a case per element size. Reserved encodings and N
        above 1 (a fault in the interpreter) give a fresh undef."""
        N, immr, imms = a
        bad = s.o.undef()
        cases = []
        for L in range(1, 7):
            levels, esize = (1 << L) - 1, 1 << L
            S = s.binop('&', imms, levels)
            R = s.binop('&', immr, levels)
            welem = s.binop('-', s.binop('<<', 1, s.binop('+', S, 1)), 1)
            emask = M if esize == 64 else (1 << esize) - 1
            rot = s.binop('&', s.binop('|', s.call(None, 'lshr', [welem, R]), s.binop('<<', welem, s.binop('-', esize, R))), emask)
            rep = sum(1 << k for k in range(0, 64, esize)) & M
            cases.append(s.ite(s.eqb(S, levels), bad, s.binop('*', rot, rep)))
        v = bad                       # N = 0: the highest clear bit of imms (5..1) picks the size
        for L in range(1, 6):
            v = s.ite(s.nz(s.binop('&', s.unop('~', imms), 1 << L)), cases[L - 1], v)
        return s.ite(s.eqb(N, 1), cases[5], s.ite(s.eqb(N, 0), v, bad))

    # ---- expressions and statements

    def ex(s, st, x):
        k = x[0]
        if k == 'k':
            return x[1]
        if k == 'pc':
            return s.here
        if k == 'pcn':
            return (s.here + s.size) & M
        if k == 'tmp':
            return st.T.get(x[1], 0)
        if k == 'st':
            return s.scalar(st, x[1])
        if k == 'reg':
            v = s.reg(st, x[1], x[2])
            lo, bits = x[3], x[4]
            if lo == 0 and bits == 64:
                return v
            return s.binop('&', s.call(st, 'lshr', [v, lo]), (1 << bits) - 1)
        if k == 'undef':
            return s.o.undef()
        if k == 'un':
            return s.unop(x[1], s.ex(st, x[2]))
        if k == 'bin':
            a = s.ex(st, x[2])
            return s.binop(x[1], a, s.ex(st, x[3]))
        if k == 'call':
            return s.call(st, x[1], [s.ex(st, a) for a in x[2]])
        raise MeansError('cannot compile ? (unknown register or state)')

    def store(s, st, n, a, v):
        n = s.const(n, 'the width of store')
        mem = s.memory(st)
        for k in range(n):
            byte = s.o.name(B8, f'((_ extract {8 * k + 7} {8 * k}) {s.t(v)})') if k < 8 else bv(0, 8)
            mem = s.o.name(MEM, f'(store {mem} {s.t(s.binop("+", a, k))} {byte})')
        st.mem = mem
        s.stored = True

    def body(s, st, b):
        for x in b:
            k = x[0]
            if k == 'trap':
                if x[1] not in s.traps:
                    s.traps.append(x[1])
                st.trap = s.traps.index(x[1]) + 1
            elif k == 'store':
                n = s.ex(st, x[1]); a = s.ex(st, x[2]); v = s.ex(st, x[3])
                s.store(st, n, a, v)
            elif k == 'if':
                c = s.nz(s.ex(st, x[1]))
                if c == 'true':
                    s.body(st, x[2])
                elif c == 'false':
                    s.body(st, x[3])
                else:
                    th, el = st.copy(), st.copy()
                    s.body(th, x[2])
                    s.body(el, x[3])
                    s.merge(st, c, th, el)
            elif k == 'wpc':
                st.npc = s.ex(st, x[1])
            elif k == 'wtmp':
                st.T[x[1]] = s.ex(st, x[2])
            elif k == 'wst':
                v = s.ex(st, x[2])
                if x[1] not in s.lib.scalars:
                    raise MeansError('cannot compile ? (unknown register or state)')
                st.S[x[1]] = s.binop('&', v, (1 << s.lib.scalars[x[1]]) - 1)
                s.wrote_s.add(x[1])
            elif k == 'wreg':
                _, f, i, lo, bits, mode, e = x
                v = s.ex(st, e)
                if f not in s.lib.files or i >= s.lib.files[f][0]:
                    raise MeansError('cannot compile ? (unknown register or state)')
                mask = (1 << bits) - 1
                if lo == 0 and bits == 64:
                    nv = v
                elif mode == 'zext':
                    nv = s.binop('<<', s.binop('&', v, mask), lo)
                elif mode == 'sext':
                    nv = s.ext('sext', bits, v)
                else:
                    mk = (mask << lo) & M
                    nv = s.binop('|', s.binop('&', s.reg(st, f, i), M ^ mk), s.binop('&', s.binop('<<', v, lo), mk))
                st.R[f, i] = nv
                s.wrote_r.add((f, i))

    def merge(s, st, c, th, el):
        """st = ite(c, th, el), field by field in a fixed order: pc, trap, registers (file, index), scalars
        (declaration order), temporaries (by name), memory."""
        pcn = (s.here + s.size) & M
        a = th.npc if th.npc is not None else pcn
        b = el.npc if el.npc is not None else pcn
        st.npc = None if th.npc is None and el.npc is None else s.ite(c, a, b)
        st.trap = s.ite(c, th.trap, el.trap)
        for key in sorted(set(th.R) | set(el.R), key=lambda k: (s.file_order[k[0]], k[1])):
            st.R[key] = s.ite(c, s.reg(th, *key), s.reg(el, *key))
        for n in sorted(set(th.S) | set(el.S), key=lambda n: s.scalar_order[n]):
            st.S[n] = s.ite(c, s.scalar(th, n), s.scalar(el, n))
        for n in sorted(set(th.T) | set(el.T)):
            st.T[n] = s.ite(c, th.T.get(n, 0), el.T.get(n, 0))
        if th.mem != el.mem:
            st.mem = s.o.name(MEM, f'(ite {c} {s.memory(th)} {s.memory(el)})')
        else:
            st.mem = th.mem  # both arms may store the same term: the store still happened

    def run(s, ir):
        st = State()
        s.body(st, ir)
        o = s.o
        out = [f'(define-fun out.pc () {BV} {s.t(st.npc if st.npc is not None else (s.here + s.size) & M)})',
               f'(define-fun out.trap () {BV} {s.t(st.trap)})']
        for f, i in sorted(s.wrote_r, key=lambda k: (s.file_order[k[0]], k[1])):
            out.append(f'(define-fun out.r.{f}.{i} () {BV} {s.t(s.reg(st, f, i))})')
        for n in sorted(s.wrote_s, key=lambda n: s.scalar_order[n]):
            out.append(f'(define-fun out.s.{n} () {BV} {s.t(s.scalar(st, n))})')
        if s.stored:
            out.append(f'(define-fun out.mem () {MEM} {s.memory(st)})')
        return o.lines + out


class FP:
    """One IEEE 754 builtin over the FloatingPoint theory (docs/SIMULATE.md 5.3). a: its arguments (ints or BV
    terms); the format and the integer widths must be constants."""

    def __init__(s, X: Exporter, f, a):
        s.X, s.f, s.a = X, f, a
        X.o.fp = True
        n = ieee754.arity(f)
        if len(a) != n:
            raise MeansError(f'ieee: {f} takes {n} arguments')
        if f != 'f2f':
            s.W = X.const(a[0], f'the format of {f}')
            if s.W not in _FPF:
                raise _Fault

    # ---- helpers
    def sort(s, W, ew=None):
        """Format W, or its precision with ew exponent bits."""
        e, p = _FPF[W]
        return f'(_ FloatingPoint {ew or e} {p})'

    def name(s, sort, term):
        return s.X.o.name(sort, term)

    def low(s, W, x):
        """The low W bits of a value, a (_ BitVec W) term."""
        if W == 64:
            return s.X.t(x)
        if isinstance(x, int):
            return bv(x, 32)
        return s.name('(_ BitVec 32)', f'((_ extract 31 0) {x})')

    def fp(s, W, x):
        e, p = _FPF[W]
        return s.name(s.sort(W), f'((_ to_fp {e} {p}) {s.low(W, x)})')

    def widen(s, W, X_):
        e, p = _FPF[W]
        return s.name(s.sort(W, e + 2), f'((_ to_fp {e + 2} {p}) RNE {X_})')

    def rm(s, r):
        if isinstance(r, int):
            return RMS[r] if r < 5 else 'RNA'
        c = s.X
        t = 'RNA'
        for k in (3, 2, 1, 0):
            t = s.name('RoundingMode', f'(ite {c.eqb(r, k)} {RMS[k]} {t})')
        return t

    def bits(s, W, F):
        """A non-NaN float as a zero-extended value."""
        b = s.name(f'(_ BitVec {W})', f'(fp.to_ieee_bv {F})')
        return b if W == 64 else s.X.mk(f'((_ zero_extend 32) {b})')

    def pred(s, p, F):
        return s.X.mkb(f'({p} {F})')

    def isnan_bv(s, W, x):
        e, p = _FPF[W]
        L = s.low(W, x)
        ex = s.name(f'(_ BitVec {e})', f'((_ extract {W - 2} {p - 1}) {L})')
        fr = s.name(f'(_ BitVec {p - 1})', f'((_ extract {p - 2} 0) {L})')
        return s.X.andb(s.X.mkb(f'(= {ex} {bv((1 << e) - 1, e)})'), s.X.mkb(f'(distinct {fr} {bv(0, p - 1)})'))

    def issnan_bv(s, W, x):
        e, p = _FPF[W]
        L = s.low(W, x)
        q = s.name('(_ BitVec 1)', f'((_ extract {p - 2} {p - 2}) {L})')
        return s.X.andb(s.isnan_bv(W, x), s.X.mkb(f'(= {q} #b0)'))

    def sign_bv(s, W, x):
        """Bit W-1 of the 64-bit value (unmasked, as fmin/fmax read it)."""
        return s.X.mkb(f'(= ((_ extract {W - 1} {W - 1}) {s.X.t(x)}) #b1)')

    def canon(s, W):
        return ieee754.canon(W)

    def fl(s, nv='false', dz='false', of='false', uf='false', nx='false'):
        X = s.X
        v = 0
        for c, bit in ((nv, 16), (dz, 8), (of, 4), (uf, 2), (nx, 1)):
            v = X.binop('|', v, X.ite(c, bit, 0)) if c != 'false' else v
        return v

    def rounding_flags(s, W, R_rtn, R_rtp, RW, ew):
        """OF, UF, NX of a rounded result: RW the result at format W's precision with ew exponent bits, wide
        enough that the exact result is in its normal range (rounding with an unbounded exponent)."""
        X = s.X
        e, p = _FPF[W]
        S = s.sort(W, ew)
        maxw = s.name(S, f'((_ to_fp {ew} {p}) RNE ((_ to_fp {e} {p}) {bv(ieee754._inf(ieee754._FMT[W], 0) - 1, W)}))')
        minw = s.name(S, f'((_ to_fp {ew} {p}) RNE ((_ to_fp {e} {p}) {bv(1 << (p - 1), W)}))')
        absw = s.name(S, f'(fp.abs {RW})')
        fin = X.notb(X.orb(s.pred('fp.isNaN', RW), s.pred('fp.isInfinite', RW), s.pred('fp.isZero', RW)))
        of = X.andb(fin, X.mkb(f'(fp.gt {absw} {maxw})'))
        nx = X.andb(X.notb(s.pred('fp.isNaN', R_rtn)), X.notb(X.mkb(f'(fp.eq {R_rtn} {R_rtp})')))
        tiny = X.andb(fin, X.mkb(f'(fp.lt {absw} {minw})'))
        uf = X.andb(tiny, nx, X.notb(of))
        return of, uf, nx

    # ---- operations
    def compute(s):
        """(value, flags) terms."""
        X, f, a = s.X, s.f, s.a
        if f in ('fadd', 'fsub', 'fmul', 'fdiv', 'fsqrt', 'fma'):
            return s.arith()
        if f == 'f2i':
            return s.f2i()
        if f == 'i2f':
            return s.i2f()
        if f == 'f2f':
            return s.f2f()
        W = s.W
        if f in ('feq', 'flt', 'fle'):
            A, B = s.fp(W, a[1]), s.fp(W, a[2])
            op = {'feq': 'fp.eq', 'flt': 'fp.lt', 'fle': 'fp.leq'}[f]
            v = X.b2v(X.mkb(f'({op} {A} {B})'))
            if f == 'feq':
                nv = X.orb(s.issnan_bv(W, a[1]), s.issnan_bv(W, a[2]))
            else:
                nv = X.orb(s.isnan_bv(W, a[1]), s.isnan_bv(W, a[2]))
            return v, s.fl(nv=nv)
        if f in ('fmin', 'fmax'):
            A, B = s.fp(W, a[1]), s.fp(W, a[2])
            na, nb = s.isnan_bv(W, a[1]), s.isnan_bv(W, a[2])
            nv = X.orb(s.issnan_bv(W, a[1]), s.issnan_bv(W, a[2]))
            sa, sb = s.sign_bv(W, a[1]), s.sign_bv(W, a[2])
            if f == 'fmax':
                eqpick = X.orb(X.notb(sa), sb)            # sa <= sb
                gt = X.mkb(f'(fp.gt {A} {B})')
            else:
                eqpick = X.orb(sa, X.notb(sb))            # sa >= sb
                gt = X.mkb(f'(fp.lt {A} {B})')
            ordered = X.ite(X.mkb(f'(fp.eq {A} {B})'), X.ite(eqpick, a[1], a[2]), X.ite(gt, a[1], a[2]))
            v = X.ite(X.andb(na, nb), s.canon(W), X.ite(na, a[2], X.ite(nb, a[1], ordered)))
            return v, s.fl(nv=nv)
        if f == 'fclass':
            e, p = _FPF[W]
            L = s.low(W, a[1])
            sgn = X.mkb(f'(= ((_ extract {W - 1} {W - 1}) {L}) #b1)')
            ex = s.name(f'(_ BitVec {e})', f'((_ extract {W - 2} {p - 1}) {L})')
            fr = s.name(f'(_ BitVec {p - 1})', f'((_ extract {p - 2} 0) {L})')
            ex1 = X.mkb(f'(= {ex} {bv((1 << e) - 1, e)})')
            ex0 = X.mkb(f'(= {ex} {bv(0, e)})')
            fr0 = X.mkb(f'(= {fr} {bv(0, p - 1)})')
            v = X.ite(sgn, 1 << 1, 1 << 6)
            v = X.ite(ex0, X.ite(sgn, 1 << 2, 1 << 5), v)
            v = X.ite(X.andb(ex0, fr0), X.ite(sgn, 1 << 3, 1 << 4), v)
            v = X.ite(X.andb(ex1, fr0), X.ite(sgn, 1 << 0, 1 << 7), v)
            v = X.ite(s.isnan_bv(W, a[1]), X.ite(s.issnan_bv(W, a[1]), 1 << 8, 1 << 9), v)
            return v, 0
        if f == 'fprop':
            m = (1 << W) - 1
            q = 1 << (_FPF[W][1] - 2)
            qa = X.binop('&', X.binop('|', a[1], q), m)
            qb = X.binop('&', X.binop('|', a[2], q), m)
            v = X.ite(s.isnan_bv(W, a[2]), X.binop('&', a[2], m), s.canon(W))
            v = X.ite(s.isnan_bv(W, a[1]), X.binop('&', a[1], m), v)
            v = X.ite(s.issnan_bv(W, a[2]), qb, v)
            v = X.ite(s.issnan_bv(W, a[1]), qa, v)
            return v, s.fl(nv=X.orb(s.issnan_bv(W, a[1]), s.issnan_bv(W, a[2])))
        if f == 'fisnan':
            return X.b2v(s.isnan_bv(W, a[1])), 0
        if f == 'fissnan':
            return X.b2v(s.issnan_bv(W, a[1])), 0
        if f == 'frint':
            A = s.fp(W, a[1])
            rm = s.rm(a[2])
            I = s.name(s.sort(W), f'(fp.roundToIntegral {rm} {A})')
            nan = s.isnan_bv(W, a[1])
            keep = X.orb(s.pred('fp.isInfinite', A), s.pred('fp.isZero', A))
            v = X.ite(nan, X.binop('|', a[1], 1 << (_FPF[W][1] - 2)), X.ite(keep, a[1], s.bits(W, I)))
            nx = X.andb(X.notb(nan), X.notb(keep), X.notb(X.mkb(f'(fp.eq {I} {A})')))
            return v, s.fl(nv=s.issnan_bv(W, a[1]), nx=nx)
        if f == 'fjcvt':
            return s.jcvt()
        if f == 'fbox':
            return (X.binop('|', X.binop('&', a[1], 0xFFFFFFFF), 0xFFFFFFFF00000000) if W == 32 else a[1]), 0
        if f == 'funbox':
            if W == 64:
                return a[1], 0
            boxed = X.eqb(X.call(None, 'lshr', [a[1], 32]), 0xFFFFFFFF)
            return X.ite(boxed, X.binop('&', a[1], 0xFFFFFFFF), 0x7FC00000), 0
        raise MeansError(f'ieee: unknown operation {f}')

    def arith(s):
        X, f, a, W = s.X, s.f, s.a, s.W
        e, p = _FPF[W]
        S, SW = s.sort(W), s.sort(W, e + 2)
        args = list(a[1:-1])
        if f == 'fsub':
            args[1] = X.binop('^', args[1], 1 << (W - 1))
        rmv = a[-1]
        F = [s.fp(W, x) for x in args]
        Wd = [s.widen(W, x) for x in F]
        op = {'fadd': 'fp.add', 'fsub': 'fp.add', 'fmul': 'fp.mul', 'fdiv': 'fp.div', 'fsqrt': 'fp.sqrt',
              'fma': 'fp.fma'}[f]

        def at(r, xs, sort):
            return s.name(sort, f'({op} {r} {" ".join(xs)})')
        R = at(s.rm(rmv), F, S)
        R_rtn, R_rtp = at('RTN', F, S), at('RTP', F, S)
        RW = at(s.rm(rmv), Wd, SW)
        nan_in = X.orb(*[s.isnan_bv(W, x) for x in args])
        snan = X.orb(*[s.issnan_bv(W, x) for x in args])
        rnan = s.pred('fp.isNaN', R)
        nv = X.orb(snan, X.andb(rnan, X.notb(nan_in)))
        if f == 'fma':
            zi = X.orb(X.andb(s.pred('fp.isInfinite', F[0]), s.pred('fp.isZero', F[1])),
                       X.andb(s.pred('fp.isInfinite', F[1]), s.pred('fp.isZero', F[0])))
            nv = X.orb(nv, zi)
        dz = 'false'
        if f == 'fdiv':
            dz = X.andb(s.pred('fp.isZero', F[1]),
                        X.notb(X.orb(s.pred('fp.isNaN', F[0]), s.pred('fp.isInfinite', F[0]), s.pred('fp.isZero', F[0]))))
        of, uf, nx = s.rounding_flags(W, R_rtn, R_rtp, RW, e + 2)
        v = X.ite(rnan, s.canon(W), s.bits(W, R))
        if f == 'fsqrt':           # +inf and zeros: the operand as given, unmasked
            keep = X.orb(X.andb(s.pred('fp.isInfinite', F[0]), s.pred('fp.isPositive', F[0])), s.pred('fp.isZero', F[0]))
            v = X.ite(keep, args[0], v)
        return v, s.fl(nv=nv, dz=dz, of=of, uf=uf, nx=nx)

    def f2i(s):
        X, a, W = s.X, s.a, s.W
        N = X.const(a[2], 'the width of f2i')
        sgn = X.const(a[3], 'the signedness of f2i')
        if not 1 <= N <= 64:
            raise _Fault
        mask = (1 << N) - 1
        lo = (-(1 << (N - 1))) & M if sgn else 0
        hi = ((1 << (N - 1)) - 1) if sgn else mask
        A = s.fp(W, a[1])
        I = s.name(s.sort(W), f'(fp.roundToIntegral {s.rm(a[4])} {A})')
        e, p = _FPF[W]

        def lit(v):           # an integral value as a float of format W (exact: a power of two)
            r = f'(- {-v}.0)' if v < 0 else f'{v}.0'
            return f'((_ to_fp {e} {p}) RNE {r})'
        if sgn:
            inr = X.andb(X.mkb(f'(fp.lt {I} {lit(1 << (N - 1))})'), X.mkb(f'(fp.geq {I} {lit(-(1 << (N - 1)))})'))
            conv = s.name(f'(_ BitVec {N})', f'((_ fp.to_sbv {N}) RTZ {I})')
        else:
            inr = X.andb(X.mkb(f'(fp.lt {I} {lit(1 << N)})'), X.mkb(f'(fp.geq {I} {lit(0)})'))
            conv = s.name(f'(_ BitVec {N})', f'((_ fp.to_ubv {N}) RTZ {I})')
        val = conv if N == 64 else X.mk(f'((_ zero_extend {64 - N}) {conv})')
        nan = s.pred('fp.isNaN', A)
        neg = s.pred('fp.isNegative', A)
        fin = X.andb(X.notb(nan), X.notb(s.pred('fp.isInfinite', A)))
        ok = X.andb(fin, inr)
        sat = X.ite(X.andb(neg, X.notb(nan)), lo & mask, hi & mask)
        v = X.ite(ok, val, sat)
        nx = X.andb(ok, X.notb(X.mkb(f'(fp.eq {I} {A})')))
        return v, s.fl(nv=X.notb(ok), nx=nx)

    def i2f(s):
        X, a, W = s.X, s.a, s.W
        N = X.const(a[2], 'the width of i2f')
        sgn = X.const(a[3], 'the signedness of i2f')
        if sgn and N == 0:
            raise _Fault
        if not 0 <= N <= 64:
            raise _Fault
        if N == 0:
            return ieee754._zero(ieee754._FMT[W], 0), 0
        e, p = _FPF[W]
        x = X.t(a[1]) if N == 64 else s.name(f'(_ BitVec {N})', f'((_ extract {N - 1} 0) {X.t(a[1])})')
        conv = 'to_fp' if sgn else 'to_fp_unsigned'

        def at(r):
            return s.name(s.sort(W), f'((_ {conv} {e} {p}) {r} {x})')
        R = at(s.rm(a[4]))
        nx = X.notb(X.mkb(f'(fp.eq {at("RTN")} {at("RTP")})'))
        return s.bits(W, R), s.fl(nx=nx)

    def f2f(s):
        X, a = s.X, s.a
        to = X.const(a[0], 'the format of f2f')
        frm = X.const(a[1], 'the format of f2f')
        if frm not in _FPF:
            raise _Fault
        A = s.fp(frm, a[2])
        nan = s.pred('fp.isNaN', A)
        snan = s.issnan_bv(frm, a[2])
        if to not in _FPF:
            raise _Fault
        e, p = _FPF[to]
        ew = max(e, _FPF[frm][0]) + 2

        def at(r, wide=False):
            return s.name(s.sort(to, ew if wide else e), f'((_ to_fp {ew if wide else e} {p}) {r} {A})')
        R = at(s.rm(a[3]))
        of, uf, nx = s.rounding_flags(to, at('RTN'), at('RTP'), at(s.rm(a[3]), True), ew)
        v = X.ite(nan, ieee754.canon(to), s.bits(to, R))
        return v, s.fl(nv=snan, of=of, uf=uf, nx=nx)

    def jcvt(s):
        X, a = s.X, s.a
        x = X.t(a[1])
        ex = X.mk(f'((_ zero_extend 53) ((_ extract 62 52) {x}))')
        fr = X.mk(f'((_ zero_extend 12) ((_ extract 51 0) {x}))')
        neg = X.mkb(f'(= ((_ extract 63 63) {x}) #b1)')
        special = X.eqb(ex, 0x7FF)
        sub = X.eqb(ex, 0)
        Mn = X.ite(sub, fr, X.binop('|', fr, 1 << 52))
        E = X.binop('-', X.ite(sub, 1, ex), 1075)
        pos = X.mkb(f'(bvsge {X.t(E)} {bv(0)})')
        t = X.unop('-', E)
        m = X.call(None, 'lshr', [Mn, t])
        exact = X.eqb(X.binop('<<', m, t), Mn)
        m = X.ite(pos, X.binop('<<', Mn, E), m)
        small = X.ite(neg, X.b2v(X.mkb(f'(bvule {X.t(m)} {bv(1 << 31)})')), X.b2v(X.mkb(f'(bvult {X.t(m)} {bv(1 << 31)})')))
        ok = X.andb(X.notb(pos), exact, X.nz(small),
                    X.notb(X.andb(X.eqb(m, 0), neg, X.notb(X.eqb(Mn, 0)))), X.notb(X.andb(neg, X.eqb(Mn, 0))))
        low = X.binop('&', X.ite(neg, X.unop('-', m), m), 0xFFFFFFFF)
        v = X.ite(special, 0, X.binop('|', low, X.ite(ok, 1 << 32, 0)))
        return v, X.ite(special, 16, X.ite(ok, 0, 1))



def export(lib, ir, here: int, size: int, stmt: str = '', where: str = '') -> str:
    """The SMT-LIB2 script of a bound meaning at address here, size bytes long."""
    X = Exporter(lib, here, size)
    body = X.run(ir)
    head = [f'; fiat meaning: {stmt}', f'; where {where}', f'; pc {here & M:#x} size {size}']
    head += [f'; trap {k} {why}' for k, why in enumerate(X.traps, 1)]
    head.append(f'(set-logic {"QF_ABVFP" if X.o.fp else "QF_ABV"})')
    return '\n'.join(head + body)
