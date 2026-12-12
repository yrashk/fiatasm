"""Simulate one statement on its meaning, and the `--meanings` request loop (docs/SIMULATE.md).

Layer: port L5. Runs a bound IR (fiat.meanings) over a machine state with exact 64-bit semantics, in the order
tools/fm/vm.c runs it: expressions depth first, left to right, every argument before its operation; `if` runs one
arm; `trap` records its reason and execution goes on (binding already moved what follows a trap into the arms);
a statement that does not write pc falls through to pc + size.

`undefined` reads as a fixed value, stops the run (`stop`), or is tracked bit by bit (`track`): every value is a
pair (v, u), u the mask of undefined bits and v & u == 0. The propagation rules are in docs/SIMULATE.md section 3.

  Machine(lib)                       registers {file: [(v, u)]}, scalars {name: (v, u)}, Memory
  run(lib, ir, mach, here, size, undef)   -> Result (npc, trap, stores, loads); raises Fault
  serve(lib, inp, out)               the request loop; main(argv) the command line
"""
from __future__ import annotations

import sys

from . import ieee754
from .meanings import Lib, MeansError, call as mcall, binop as mbinop, unop as munop, ir_repr

M = (1 << 64) - 1


class Fault(Exception):
    def __str__(s) -> str:
        return s.args[0] if s.args else ''


def fill_byte(seed: int, a: int) -> int:
    """The seeded content of memory never written (splitmix64 of the address)."""
    z = (a + seed * 0x9E3779B97F4A7C15) & M
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & M
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & M
    return (z ^ (z >> 31)) & 0xFF


class Memory:
    """Byte memory: explicit bytes, else the fill function (None: zero). Bytes written carry an undefined mask."""

    def __init__(s, seed=None, explicit=None):
        s.seed = seed
        s.b: dict = dict(explicit or {})      # address -> (byte, undefined mask)

    def byte(s, a):
        if a in s.b:
            return s.b[a]
        return (0 if s.seed is None else fill_byte(s.seed, a)), 0

    def load(s, n, a):
        v = u = 0
        for k in range(n):
            x, y = s.byte((a + k) & M)
            if k < 8:
                v |= x << (8 * k); u |= y << (8 * k)
        return v, u

    def store(s, n, a, v, u):
        for k in range(n):
            s.b[(a + k) & M] = ((v >> (8 * k)) & 255 if k < 8 else 0, (u >> (8 * k)) & 255 if k < 8 else 0)


class Machine:
    def __init__(s, lib: Lib, mem: Memory | None = None):
        s.lib = lib
        s.R = {f: [(0, 0)] * n for f, (n, _) in lib.files.items()}
        s.S = {n: (0, 0) for n in lib.scalars}
        s.mem = mem or Memory()


class Result:
    __slots__ = ('npc', 'trap', 'stores', 'loads')

    def __init__(s, npc, trap, stores, loads):
        s.npc, s.trap, s.stores, s.loads = npc, trap, stores, loads


BOOL = frozenset(('==', '!=', '<', '<=', '>', '>=', '!', 'ult', 'ule', 'fits', 'feq', 'flt', 'fle', 'fisnan',
                  'fissnan'))
_BINS = frozenset(('+', '-', '*', '&', '|', '^', '<<', '>>', '==', '!=', '<', '<=', '>', '>=', '/', '%'))


def check_ir(lib, body):
    """An IR fiatm cannot compile (a register, scalar or node the library lacks) raises MeansError before it runs,
    as `MK` does."""
    def bad():
        raise MeansError('cannot compile ? (unknown register or state)')

    def reg(f, i):
        if f not in lib.files or i >= lib.files[f][0]:
            bad()

    def ex(x):
        k = x[0]
        if k == 'reg':
            reg(x[1], x[2])
        elif k == 'st':
            if x[1] not in lib.scalars:
                bad()
        elif k == 'un':
            ex(x[2])
        elif k == 'bin':
            ex(x[2]); ex(x[3])
            if x[1] not in _BINS:
                bad()
        elif k == 'call':
            if len(x[2]) > 8:
                bad()
            for a in x[2]:
                ex(a)
        elif k not in ('k', 'pc', 'pcn', 'tmp', 'undef'):
            bad()

    for st in body:
        k = st[0]
        if k == 'store':
            ex(st[1]); ex(st[2]); ex(st[3])
        elif k == 'if':
            ex(st[1]); check_ir(lib, st[2]); check_ir(lib, st[3])
        elif k in ('wpc',):
            ex(st[1])
        elif k == 'wtmp':
            ex(st[2])
        elif k == 'wst':
            ex(st[2])
            if st[1] not in lib.scalars:
                bad()
        elif k == 'wreg':
            ex(st[6]); reg(st[1], st[2])
        elif k != 'trap':
            bad()


def _ones(bits):
    return M if bits >= 64 else (1 << bits) - 1


def _ctz(x):
    return (x & -x).bit_length() - 1


def _sar(x, n):
    return ((x - (1 << 64) if x >> 63 else x) >> n) & M


def _sext(n, x):
    x &= (1 << n) - 1
    return (x - (1 << n)) & M if x >> (n - 1) else x


def _wrap_up(u):
    """Bits a carry from the lowest undefined bit can reach."""
    return (M << _ctz(u)) & M if u else 0


class _Run:
    def __init__(s, lib, mach, here, size, undef):
        s.lib, s.m, s.here, s.size = lib, mach, here & M, size
        s.undef = undef               # 'track', 'stop' or an int
        s.tmp: dict = {}
        s.npc = None
        s.trap = None
        s.stores: list = []
        s.loads: list = []

    def undefined(s):
        if s.undef == 'track':
            return 0, M
        if s.undef == 'stop':
            raise Fault('an undefined value was used')
        return s.undef & M, 0

    # ---- expressions: (v, u)

    def ex(s, x):
        k = x[0]
        if k == 'k':
            return x[1] & M, 0
        if k == 'pc':
            return s.here, 0
        if k == 'pcn':
            return (s.here + s.size) & M, 0
        if k == 'tmp':
            return s.tmp.get(x[1], (0, 0))
        if k == 'st':
            if x[1] not in s.m.S:
                raise MeansError('cannot compile ? (unknown register or state)')
            return s.m.S[x[1]]
        if k == 'reg':
            v, u = s.reg(x[1], x[2])
            lo, bits = x[3], x[4]
            if lo == 0 and bits == 64:
                return v, u
            mk = _ones(bits)
            return (v >> lo) & mk, (u >> lo) & mk
        if k == 'undef':
            return s.undefined()
        if k == 'un':
            return s.un(x[1], s.ex(x[2]))
        if k == 'bin':
            a = s.ex(x[2])
            return s.bin(x[1], a, s.ex(x[3]))
        if k == 'call':
            args = [s.ex(a) for a in x[2]]
            return s.call(x[1], args)
        raise MeansError('cannot compile ? (unknown register or state)')

    def reg(s, f, i):
        if f not in s.m.R or i >= len(s.m.R[f]):
            raise MeansError('cannot compile ? (unknown register or state)')
        return s.m.R[f][i]

    def un(s, o, a):
        v, u = a
        if not u:
            return munop(o, v), 0
        if o == '~':
            return ~v & ~u & M, u
        if o == '-':
            U = _wrap_up(u)
            return -v & ~U & M, U
        return (0, 0) if v else (0, 1)

    def bin(s, o, a, b):
        (va, ua), (vb, ub) = a, b
        if not ua and not ub:
            r = mbinop(o, va, vb)
            return s.undefined() if r is None else (r, 0)
        if o == '&':
            u = (ua | ub) & ~(~va & ~ua & M) & ~(~vb & ~ub & M) & M
            return va & vb & ~u & M, u
        if o == '|':
            u = (ua | ub) & ~(va & ~ua) & ~(vb & ~ub) & M
            return (va | vb) & ~u & M, u
        if o == '^':
            u = ua | ub
            return (va ^ vb) & ~u & M, u
        if o in ('+', '-', '*'):
            U = _wrap_up(ua | ub)
            return mbinop(o, va, vb) & ~U & M, U
        if o in ('<<', '>>'):
            if ub:
                return 0, M
            if o == '<<':
                u = (ua << vb) & M if vb < 64 else 0
                return (va << vb) & M & ~u if vb < 64 else 0, u
            u = _sar(ua, min(vb, 63))
            return _sar(va, min(vb, 63)) & ~u & M, u
        if o in BOOL:
            return 0, 1
        return 0, M

    def call(s, f, args):
        if f == 'load':
            (n, un), (a, ua) = args
            if un or ua:
                raise Fault('an undefined address was used')
            v, u = s.m.mem.load(n, a)
            s.loads.append((n, a))
            return v, u
        if not any(u for _, u in args):
            try:
                r = mcall(f, [v for v, _ in args])
            except MeansError as e:
                raise Fault(f'{f}: {e}') from None
            return s.undefined() if r is None else (r & M, 0)
        if f in ('sext', 'zext') and not args[0][1]:
            w, (v, u) = args[0][0], args[1]
            try:
                return mcall(f, [w, v]), mcall(f, [w, u])
            except MeansError as e:
                raise Fault(f'{f}: {e}') from None
        if f == 'lshr' and not args[1][1]:
            (v, u), n = args[0], args[1][0]
            return (v >> n if n < 64 else 0), (u >> n if n < 64 else 0)
        if f in BOOL:
            return 0, 1
        return 0, M

    # ---- statements

    def body(s, b):
        for st in b:
            k = st[0]
            if k == 'trap':
                s.trap = st[1]
            elif k == 'store':
                n, un = s.ex(st[1])
                a, ua = s.ex(st[2])
                v, uv = s.ex(st[3])
                if un or ua:
                    raise Fault('an undefined address was used')
                mk = M if n >= 8 else (1 << (8 * n)) - 1
                s.stores.append((n, a, v & mk, uv & mk))
                s.m.mem.store(n, a, v, uv)
            elif k == 'if':
                v, u = s.ex(st[1])
                if v:
                    s.body(st[2])
                elif not u:
                    s.body(st[3])
                else:
                    raise Fault('an undefined condition was used')
            elif k == 'wpc':
                s.npc = s.ex(st[1])
            elif k == 'wtmp':
                s.tmp[st[1]] = s.ex(st[2])
            elif k == 'wst':
                v, u = s.ex(st[2])
                if st[1] not in s.m.S:
                    raise MeansError('cannot compile ? (unknown register or state)')
                mk = _ones(s.lib.scalars[st[1]])
                s.m.S[st[1]] = (v & mk, u & mk)
            elif k == 'wreg':
                _, f, i, lo, bits, mode, e = st
                v, u = s.ex(e)
                ov, ou = s.reg(f, i)
                if lo == 0 and bits == 64:
                    nv, nu = v, u
                elif mode == 'zext':
                    mk = _ones(bits)
                    nv, nu = ((v & mk) << lo) & M, ((u & mk) << lo) & M
                elif mode == 'sext':
                    nv, nu = _sext(bits, v), _sext(bits, u)
                else:
                    mk = (_ones(bits) << lo) & M
                    nv, nu = (ov & ~mk) | ((v << lo) & mk), (ou & ~mk) | ((u << lo) & mk)
                s.m.R[f][i] = (nv & ~nu & M, nu)


def run(lib: Lib, ir, mach: Machine, here: int, size: int, undef='track') -> Result:
    """Run a bound meaning over mach (changed in place). Raises Fault, or MeansError for an IR naming state the
    library does not declare."""
    check_ir(lib, ir)
    r = _Run(lib, mach, here, size, undef)
    r.body(ir)
    npc = r.npc if r.npc is not None else ((here + size) & M, 0)
    return Result(npc, r.trap, r.stores, r.loads)


# ---------------------------------------------------------------- the request loop

def num(t: str) -> int:
    t = t.strip()
    if t.startswith('-'):
        return -num(t[1:]) & M
    return (int(t, 16) if t[:2] in ('0x', '0X') else int(t, 10)) & M


def hx(v: int, u: int = 0) -> str:
    return f'{v:#x}/{u:#x}' if u else f'{v:#x}'


def _items(field):
    return [] if field in ('', '-') else field.split(',')


def parse_state(lib, regs, scalars, mem):
    mach = Machine(lib)
    for it in _items(regs):
        fi, v = it.split('=', 1)
        f, i = fi.rsplit(':', 1)
        i = num(i)
        if f not in mach.R or i >= len(mach.R[f]):
            raise ValueError(f'no register {f}:{i}')
        mach.R[f][i] = (num(v), 0)
    for it in _items(scalars):
        n, v = it.split('=', 1)
        if n not in mach.S:
            raise ValueError(f'no scalar {n}')
        mach.S[n] = (num(v) & _ones(lib.scalars[n]), 0)
    for it in _items(mem):
        if it == 'zero':
            mach.mem.seed = None
        elif it.startswith('fill:'):
            mach.mem.seed = num(it[5:])
        else:
            a, b = it.split(':', 1)
            a = num(a)
            for k in range(len(b) // 2):
                mach.mem.b[(a + k) & M] = (int(b[2 * k:2 * k + 2], 16), 0)
    return mach


def answer_run(lib, mach, res: Result) -> str:
    """OK npc trap regs scalars stores loads, each changed item once (docs/SIMULATE.md 2.3)."""
    regs = []
    for f, (n, _) in lib.files.items():
        for i, (v, u) in enumerate(mach.R[f]):
            if (v, u) != mach.R0[f][i]:
                regs.append(f'{f}:{i}={hx(v, u)}')
    sts = [f'{n}={hx(*mach.S[n])}' for n in lib.scalars if mach.S[n] != mach.S0[n]]
    stores = [f'{n}@{a:#x}={hx(v, u)}' for n, a, v, u in res.stores]
    loads = [f'{n}@{a:#x}' for n, a in res.loads]
    return '\t'.join(['OK', hx(*res.npc), res.trap if res.trap is not None else '-',
                      ','.join(regs) or '-', ','.join(sts) or '-', ','.join(stores) or '-', ','.join(loads) or '-'])


def _bound(lib, kind, pc, stmt):
    found = lib.find(stmt, kind == 'p')
    if not found:
        return None, None
    m, f = found
    return m, lib.bind(m, f, [('$', pc)])


def request(lib, line: str) -> list[str]:
    """One request line -> the answer lines."""
    f = line.split('\t')
    try:
        if f[0] == 'IR' and len(f) == 4:
            m, ir = _bound(lib, f[1], num(f[2]), f[3])
            return ['NONE'] if m is None else [f'OK\t{m.where}\t{ir_repr(ir)}']
        if f[0] == 'RUN' and len(f) == 9:
            _, kind, pc, size, undef, regs, scalars, mem, stmt = f
            pc, size = num(pc), num(size)
            undef = undef if undef in ('track', 'stop') else num(undef)
            mach = parse_state(lib, regs, scalars, mem)
            m, ir = _bound(lib, kind, pc, stmt)
            if m is None:
                return ['NONE']
            mach.R0 = {k: list(v) for k, v in mach.R.items()}
            mach.S0 = dict(mach.S)
            try:
                res = run(lib, ir, mach, pc, size, undef)
            except Fault as e:
                return [f'FAULT\t{e}']
            return [answer_run(lib, mach, res)]
        if f[0] == 'SMT' and len(f) == 5:
            from .smt import export
            _, kind, pc, size, stmt = f
            pc = num(pc)
            m, ir = _bound(lib, kind, pc, stmt)
            if m is None:
                return ['NONE']
            text = export(lib, ir, pc, num(size), stmt, m.where)
            lines = text.split('\n')
            return [f'OK\t{len(lines)}'] + lines
    except MeansError as e:
        return [f'ERR\t{e}']
    except ValueError as e:
        return [f'BAD\t{e}']
    return ['BAD\tunknown request']


def serve(lib, inp, out):
    for line in inp:
        line = line.rstrip('\n')
        if not line:
            continue
        out.write('\n'.join(request(lib, line)) + '\n')
        out.flush()


USAGE = ('usage: fiat --meanings LIB[,LIB...]                       requests on stdin (docs/SIMULATE.md)\n'
         '       fiat --meanings LIB[,LIB...] --smt STATEMENT [PC [SIZE]] [--portable]   SMT-LIB2 on stdout\n')


def main(argv: list[str]) -> int:
    """argv: the arguments after --meanings."""
    if not argv:
        sys.stderr.write(USAGE); return 2
    try:
        lib = Lib(argv[0].split(','))
    except MeansError as e:
        sys.stdout.write(f'ERR\t{e}\n'); return 1
    rest = argv[1:]
    if not rest:
        sys.stdout.write('READY\n'); sys.stdout.flush()
        serve(lib, sys.stdin, sys.stdout)
        return 0
    if rest[0] == '--smt' and len(rest) >= 2:
        kind = 'p' if '--portable' in rest else 'n'
        pos = [a for a in rest[2:] if a != '--portable']
        pc = pos[0] if pos else '0'
        size = pos[1] if len(pos) > 1 else '4'
        ans = request(lib, '\t'.join(['SMT', kind, pc, size, rest[1]]))
        if ans[0].startswith('OK'):
            sys.stdout.write('\n'.join(ans[1:]) + '\n'); return 0
        sys.stderr.write(f'fiat: {ans[0]}\n'); return 1
    sys.stderr.write(USAGE); return 2
