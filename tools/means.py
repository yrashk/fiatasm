#!/usr/bin/env python3
"""Instruction meanings (SPEC 15): one reader, two backends.

The cores skip `means`, `state` and `slice` lines. This module reads them from `.fi` libraries and gives:

  Lib(path, ...)          rules, register classes, state declarations and meanings of a library (includes followed)
  Lib.find(text)          the meaning of a statement as written, with its captures: (Meaning, caps) or None
  Lib.bind(m, caps, ...)  the meaning with captures resolved: a small closed IR (see below)
  Concrete                compile a bound meaning to a Python function over a machine state (simulator, checks)
  Smt                     execute a bound meaning symbolically, giving SMT-LIB2 terms (prover)

Bound IR. Expressions: ('k', n) constant, ('reg', file, index, lo, bits, mode) register or slice, ('st', name) scalar
state, ('tmp', name), ('pc',), ('bin', op, a, b), ('un', op, a), ('call', f, [args]), ('undef',). Statements:
('wreg', file, index, lo, bits, mode, e), ('wst', name, e), ('wtmp', name, e), ('wpc', e), ('store', n, a, v),
('if', c, then, else), ('trap', why).

Semantics (SPEC 15.3): values are 64-bit and wrap. Comparisons and `>>` are signed. A shift by 64 or more gives 0
(`>>`: the sign). `/` and `%` truncate; a zero divisor gives `undefined`. Statements run in order and a read sees
earlier writes. `pc` reads as the address of the statement; writing it branches, otherwise execution continues after
the bytes the statement emitted, `pc.next`.
usage: means.py LIB.fi [STATEMENT]   list meanings, or show the bound meaning of one statement"""
import importlib.util, os, re, sys

M = (1 << 64) - 1
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _sibling(name, file):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, os.path.join(os.path.dirname(os.path.abspath(__file__)), file))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


ieee = _sibling('fiat_ieee', 'ieee.py')     # floating point (SPEC 15): fadd, fexc(fadd(...)), ...

# ---------------------------------------------------------------- SPEC 2 tokens

_TOK = re.compile(r'\s+|(?P<n>0[xX][0-9A-Fa-f_]+|0[bB][01_]+|[0-9][0-9_]*)|(?P<c>\'.\')|(?P<w>[A-Za-z_.][A-Za-z0-9_.]*)'
                  r'|(?P<s>"[^"\n]*")|(?P<o>=>|<<|>>|==|!=|<=|>=|[-+*/%&|^~!<>=()\[\],:$@#{}?])')


def lex(line, where='?'):
    """Tokens of one line, comment removed: ('n', int) ('w', str) ('s', str) ('o', str)."""
    out, i = [], 0
    while i < len(line):
        if line[i] == ';':
            break
        m = _TOK.match(line, i)
        if not m:
            raise SyntaxError(f'{where}: bad character {line[i]!r}')
        i = m.end()
        if m.group('n'):
            t = m.group('n').replace('_', '')
            out.append(('n', int(t, 16 if t[1:2] in 'xX' and len(t) > 1 else 2 if t[1:2] in 'bB' and len(t) > 1 else 10)))
        elif m.group('c'):
            out.append(('n', ord(m.group('c')[1])))
        elif m.group('w'):
            out.append(('w', m.group('w')))
        elif m.group('s'):
            out.append(('s', m.group('s')[1:-1]))
        elif m.group('o'):
            out.append(('o', m.group('o')))
    return out


def text(toks):
    return ' '.join(str(v) if k == 'n' else f'"{v}"' if k == 's' else v for k, v in toks)

# ---------------------------------------------------------------- expressions and statements

PREC = {'==': 1, '!=': 1, '<': 1, '<=': 1, '>': 1, '>=': 1, '|': 2, '^': 3, '&': 4, '<<': 5, '>>': 5,
        '+': 6, '-': 6, '*': 7, '/': 7, '%': 7}
FUNCS = {'sext': 2, 'zext': 2, 'ult': 2, 'ule': 2, 'lshr': 2, 'udiv': 2, 'urem': 2, 'mulh': 2, 'mulhu': 2,
         'mulhsu': 2, 'load': 2, 'clz': 1, 'ctz': 1, 'cpop': 1, 'clmul': 2, 'clmulh': 2, 'clmulr': 2,
         'undefined': 0, 'fexc': 1, 'idx': 1, 'fits': 2, 'decodebitmasks': 3, 'crc32': 4,
         'udiv128': 3, 'urem128': 3, 'sdiv128': 3, 'srem128': 3}
FUNCS.update({k: n for k, (_, n) in ieee.OPS.items()})


def parse_expr(t, where):
    """Parse a whole token list as one expression. Raises SyntaxError."""
    p = 0

    def atom():
        nonlocal p
        if p >= len(t):
            raise SyntaxError(f'{where}: expression ends early: {text(t)}')
        k, v = t[p]
        p += 1
        if k == 'n':
            return ('k', v & M)
        if (k, v) == ('o', '('):
            e = ex(1)
            expect(')')
            return e
        if k == 'o' and v in '-~!':
            return ('un', v, atom())
        if (k, v) == ('o', '$'):
            return ('v', '$')
        if k == 'w':
            if p < len(t) and t[p] == ('o', '('):
                p += 1
                args = []
                if t[p] != ('o', ')'):
                    while True:
                        args.append(ex(1))
                        if t[p] == ('o', ','):
                            p += 1
                            continue
                        break
                expect(')')
                if v not in FUNCS or FUNCS[v] != len(args):
                    raise SyntaxError(f'{where}: unknown function {v}/{len(args)}')
                return ('call', v, args)
            if v == 'undefined':
                return ('call', 'undefined', [])
            if p < len(t) and t[p] == ('o', '['):        # FILE[E]: a register of a state file by number
                p += 1
                e = ex(1)
                expect(']')
                return ('file', v, e)
            return ('v', v)
        raise SyntaxError(f'{where}: unexpected {v!r} in {text(t)}')

    def expect(o):
        nonlocal p
        if p >= len(t) or t[p] != ('o', o):
            raise SyntaxError(f'{where}: expected {o!r} in {text(t)}')
        p += 1

    def ex(level):
        nonlocal p
        a = atom()
        while p < len(t) and t[p][0] == 'o' and PREC.get(t[p][1], 0) >= level:
            o = t[p][1]
            p += 1
            a = ('bin', o, a, ex(PREC[o] + 1))
        return a

    e = ex(1)
    if p != len(t):
        raise SyntaxError(f'{where}: trailing tokens in {text(t)}')
    return e


def split_args(t):
    parts, d, cur = [], 0, []
    for x in t:
        if x[0] == 'o' and x[1] in '([':
            d += 1
        if x[0] == 'o' and x[1] in ')]':
            d -= 1
        if x == ('o', ',') and d == 0:
            parts.append(cur)
            cur = []
        else:
            cur.append(x)
    return parts + [cur]


def parse_stmt(t, where):
    if t[0] == ('w', 'trap'):
        if len(t) != 2 or t[1][0] != 's':
            raise SyntaxError(f'{where}: trap "why"')
        return ('trap', t[1][1])
    if t[0] == ('w', 'store') and len(t) > 2 and t[1] == ('o', '(') and t[-1] == ('o', ')'):
        a = split_args(t[2:-1])
        if len(a) != 3:
            raise SyntaxError(f'{where}: store(n, address, value)')
        return ('store', *(parse_expr(x, where) for x in a))
    if len(t) >= 3 and t[0][0] == 'w' and t[1] == ('o', '='):
        return ('set', t[0][1], parse_expr(t[2:], where))
    if len(t) >= 5 and t[0][0] == 'w' and t[1] == ('o', '[') and ('o', '=') in t:
        j = t.index(('o', '='))
        if t[j - 1] == ('o', ']'):
            return ('setf', t[0][1], parse_expr(t[2:j - 1], where), parse_expr(t[j + 1:], where))
    raise SyntaxError(f'{where}: not a meaning statement: {text(t)}')


def parse_block(lines, i, where_end):
    """lines: list of (tokens, where). Parse statements from i up to else/end. Returns (body, i at else/end)."""
    body = []
    while True:
        if i >= len(lines):
            raise SyntaxError(f'{where_end}: means without end')
        t, w = lines[i]
        if t in ([('w', 'end')], [('w', 'else')]):
            return body, i
        if t[0] == ('w', 'if'):
            c = parse_expr(t[1:], w)
            a, i = parse_block(lines, i + 1, where_end)
            b = []
            if lines[i][0] == [('w', 'else')]:
                b, i = parse_block(lines, i + 1, where_end)
            body.append(('if', c, a, b))
            i += 1
        else:
            body.append(parse_stmt(t, w))
            i += 1

# ---------------------------------------------------------------- SPEC 5 patterns


def pattern(toks):
    """Rule pattern tokens -> items ('lit', tok) | ('cap', name, cls or None) | ('word', w)."""
    p, i = [('lit', toks[0])], 1
    while i < len(toks):
        k, v = toks[i]
        if k == 'w':
            if i + 2 < len(toks) and toks[i + 1] == ('o', ':') and toks[i + 2][0] == 'w':
                p.append(('cap', v, toks[i + 2][1]))
                i += 3
                continue
            p.append(('cap', v, None))
        elif k == 's':
            p.append(('lit', ('w', v)))
        else:
            p.append(('lit', (k, v)))
        i += 1
    return p


def match(pat, t, regs):
    """SPEC 5 matching: shortest captures first, with backtracking. Returns {name: tokens} or None."""
    def go(pi, ti, c):
        if pi == len(pat):
            return c if ti == len(t) else None
        k = pat[pi]
        if k[0] == 'lit':
            return go(pi + 1, ti + 1, c) if ti < len(t) and t[ti] == k[1] else None
        if k[2]:
            if ti < len(t) and t[ti][0] == 'w' and regs.get(t[ti][1], (None,))[0] == k[2]:
                return go(pi + 1, ti + 1, {**c, k[1]: t[ti:ti + 1]})
            return None
        d = 0
        for e in range(ti, len(t)):
            x = t[e]
            if x[0] == 'o' and x[1] in '([':
                d += 1
            if x[0] == 'o' and x[1] in ')]':
                d -= 1
            if d < 0 or (x == ('o', ',') and d == 0):
                return None
            if d == 0:
                r = go(pi + 1, e + 1, {**c, k[1]: t[ti:e + 1]})
                if r is not None:
                    return r
        return None
    return go(0, 0, {})

# ---------------------------------------------------------------- libraries


class Meaning:
    def __init__(s, pat, body, where, rule=None):
        s.pat, s.body, s.where, s.rule = pat, body, where, rule

    @property
    def head(s):
        return s.pat[0][1][1]


class Rule:
    def __init__(s, toks, where, file):
        s.toks, s.where, s.file = toks, where, file
        s.pat = pattern(toks)
        s.head = toks[0][1]
        s.meaning = None

    @property
    def helper(s):
        """Helper rules (`rv.r`, `x.imm`) are encoders, not instructions: they have no meaning (SPEC 15.1)."""
        return '.' in s.head and s.head.split('.')[0] in HELPER_PREFIXES


HELPER_PREFIXES = {'rv', 'x', 'a', 'l', 'kw'}


class Lib:
    """Everything tools need from a library: register classes, rules, state, attached and standalone meanings."""

    def __init__(s, *paths, names_from=()):
        """names_from: libraries read only for register names, constants and state (not rules or meanings)."""
        s.regs = {}      # name -> (class, value)
        s.lets = {}      # numeric constants
        s.rules = []
        s.standalone = []
        s.files = {}     # register file (class) -> (count, zero index or None)
        s.scalars = {}   # scalar state -> bits
        s.slices = {}    # class -> (file, lo, bits, mode)
        s.seen = set()
        s.names_only = False
        for p in names_from:
            s.names_only = True
            s.load(p)
        s.names_only = False
        for p in paths:
            s.load(p)
        s.by_head = {}
        for r in s.rules:
            s.by_head.setdefault(r.head, []).append(r)
        s.stand_head = {}
        for m in s.standalone:
            s.stand_head.setdefault(m.head, []).append(m)

    # -- reading
    def load(s, path):
        path = os.path.normpath(path)
        if path in s.seen:
            return
        s.seen.add(path)
        raw = open(path).read().split('\n')
        lines = [(lex(l, f'{path}:{n}'), f'{path}:{n}') for n, l in enumerate(raw, 1)]
        lines = [(t, w) for t, w in lines if t]
        i, last = 0, None
        while i < len(lines):
            t, w = lines[i]
            h = t[0]
            if h == ('o', '@'):
                i += 1
                continue
            label = len(t) == 2 and t[1] == ('o', ':')
            if h == ('w', 'include') and len(t) == 2 and t[1][0] == 's':
                s.load(os.path.join(os.path.dirname(path), t[1][1]))
                last = None
            elif h == ('w', 'let') and len(t) >= 4:
                s.let(t, w)
                last = None
            elif h[0] == 'w' and h[1] in ('state', 'slice') and not label:
                s.state(t, w)
            elif h == ('w', 'means') and not label:
                if s.names_only:
                    i = s.means(lines, i, None, keep=False)
                else:
                    i = s.means(lines, i, last)
                last = None
            elif h == ('w', 'rule') and s.names_only:
                if len(t) == 1 or ('o', '=>') not in t:
                    i = skip(lines, i)
                last = None
            elif h == ('w', 'rule'):
                if len(t) == 1:        # a shape: no meaning of its own
                    i = skip(lines, i)
                    last = None
                else:
                    arrow = t.index(('o', '=>')) if ('o', '=>') in t else len(t)
                    last = Rule(t[1:arrow], w, path)
                    s.rules.append(last)
                    if arrow == len(t):
                        i = skip(lines, i)
            else:
                last = None
            i += 1

    def let(s, t, w):
        try:
            if t[2] == ('o', ':') and t[3][0] == 'w' and t[4] == ('o', '='):
                s.regs[t[1][1]] = (t[3][1], s.const(t[5:], w))
            elif t[2] == ('o', '='):
                s.lets[t[1][1]] = s.const(t[3:], w)
        except (KeyError, SyntaxError, IndexError):
            pass

    def const(s, toks, w):
        e = parse_expr(toks, w)

        def ev(e):
            if e[0] == 'k':
                return e[1]
            if e[0] == 'v':
                if e[1] in s.regs:
                    return s.regs[e[1]][1]
                return s.lets[e[1]]
            if e[0] == 'un':
                return Concrete.unop(e[1], ev(e[2]))
            if e[0] == 'bin':
                return Concrete.binop(e[1], ev(e[2]), ev(e[3]))
            raise KeyError(e)
        return ev(e)

    def state(s, t, w):
        """state FILE[N] [zero K] | state NAME, ... : BITS | slice CLASS = FILE[LO:HI] write zext|merge|sext"""
        words = text(t[1:])
        if t[0][1] == 'slice':
            m = re.fullmatch(r'(\S+) = (\S+) \[ (\d+) : (\d+) \] write (zext|merge|sext)', words)
            if not m:
                raise SyntaxError(f'{w}: slice CLASS = FILE[LO:HI] write zext|merge|sext')
            lo, hi = int(m.group(3)), int(m.group(4))
            s.slices[m.group(1)] = (m.group(2), lo, hi - lo, m.group(5))
            return
        m = re.fullmatch(r'(\S+) \[ (\d+) \]( zero (\d+))?', words)
        if m:
            s.files[m.group(1)] = (int(m.group(2)), int(m.group(4)) if m.group(4) else None)
            return
        m = re.fullmatch(r'([\w.]+(?: , [\w.]+)*) : (\d+)', words)
        if not m:
            raise SyntaxError(f'{w}: state FILE[N] [zero K]  or  state NAME, ... : BITS')
        for n in m.group(1).split(' , '):
            s.scalars[n] = int(m.group(2))

    def means(s, lines, i, last, keep=True):
        t, w = lines[i]
        if not keep:           # skip it: balance if/end as the cores do
            if len(t) == 1 or t[-1] == ('o', '=>'):
                return skip(lines, i)
            return i
        if ('o', '=>') in t:
            k = t.index(('o', '=>'))
            pat = pattern(t[1:k])
            if k == len(t) - 1:
                body, i = parse_block(lines, i + 1, w)
            else:
                body = [parse_stmt(t[k + 1:], w)]
            s.standalone.append(Meaning(pat, body, w))
            return i
        if last is None:
            raise SyntaxError(f'{w}: an attached meaning must follow its rule (or write means PATTERN => ...)')
        if len(t) == 1:
            body, i = parse_block(lines, i + 1, w)
        else:
            body = [parse_stmt(t[1:], w)]
        if last.meaning:
            raise SyntaxError(f'{w}: rule {last.where} already has a meaning')
        last.meaning = Meaning(last.pat, body, w, last)
        return i

    # -- queries
    def meanings(s):
        return [r.meaning for r in s.rules if r.meaning] + s.standalone

    def find(s, stmt, portable=False):
        """Meaning of a statement as written, and its captures. Later rules outrank earlier (SPEC 5).
        portable: the statement is a Lira one; its portable meaning (standalone) comes first, and only
        meanings attached in `lira-*` files count, so a native rule it passes through to is not its own spec."""
        t = lex(stmt) if isinstance(stmt, str) else stmt
        if not t or t[0][0] != 'w':
            return None
        if portable:
            for m in reversed(s.stand_head.get(t[0][1], ())):
                c = match(m.pat, t, s.regs)
                if c is not None:
                    return m, c
            for r in reversed(s.by_head.get(t[0][1], ())):
                c = match(r.pat, t, s.regs)
                if c is not None and r.meaning and os.path.basename(r.file).startswith('lira-'):
                    return r.meaning, c
            return None
        for r in reversed(s.by_head.get(t[0][1], ())):
            c = match(r.pat, t, s.regs)
            if c is not None:
                if r.meaning:
                    return r.meaning, c
                break             # the rule that applies has no meaning of its own: try standalone meanings
        for m in reversed(s.stand_head.get(t[0][1], ())):
            c = match(m.pat, t, s.regs)
            if c is not None:
                return m, c
        return None

    def reg(s, name):
        """A register name -> ('reg', file, index, lo, bits, mode)."""
        cls, v = s.regs[name]
        if cls in s.slices:
            f, lo, bits, mode = s.slices[cls]
            return ('reg', f, v, lo, bits, mode)
        if cls not in s.files:
            raise KeyError(f'no state for register class {cls} (write `state {cls}[N]`)')
        return ('reg', cls, v, 0, 64, 'zext')

    def bind(s, m, caps, labels=None):
        """Resolve captures and names; fold constants and the zero register. Returns a list of IR statements.
        A write to the zero register is still evaluated: a load in it touches memory."""
        labels = labels or {}
        temps = set()
        capx = {}

        def capture(n):
            if n not in capx:
                toks = caps[n]
                if len(toks) == 1 and toks[0][0] == 'w' and toks[0][1] in s.regs:
                    capx[n] = s.reg(toks[0][1])
                else:
                    capx[n] = name_free(parse_expr(toks, m.where))
            return capx[n]

        def name_free(e):
            """Names inside an operand: registers, labels and constants of the program."""
            if e[0] == 'v':
                n = e[1]
                if n in s.regs:
                    return s.reg(n)
                if n in labels:
                    return ('k', labels[n] & M)
                if n in s.lets:
                    return ('k', s.lets[n] & M)
                raise KeyError(f'{m.where}: unknown name {n} in operand')
            if e[0] == 'un':
                return ('un', e[1], name_free(e[2]))
            if e[0] == 'bin':
                return ('bin', e[1], name_free(e[2]), name_free(e[3]))
            if e[0] == 'call':
                return ('call', e[1], [name_free(a) for a in e[2]])
            return e

        def expr(e):
            k = e[0]
            if k == 'k':
                return e
            if k == 'v':
                n = e[1]
                if n in temps:
                    return ('tmp', n)
                if n in caps:
                    return capture(n)
                if n == 'pc':
                    return ('pc',)
                if n == 'pc.next':
                    return ('pcn',)
                if n in s.scalars:
                    return ('st', n)
                if n in s.regs:
                    return s.reg(n)
                if n in labels:
                    return ('k', labels[n] & M)
                if n in s.lets:
                    return ('k', s.lets[n] & M)
                raise KeyError(f'{m.where}: unknown name {n}')
            if k == 'file':
                return fold(filereg(e[1], e[2]))
            if k == 'un':
                return fold(('un', e[1], expr(e[2])))
            if k == 'bin':
                return fold(('bin', e[1], expr(e[2]), expr(e[3])))
            if k == 'call':
                if e[1] == 'undefined':
                    return ('undef',)
                if e[1] == 'idx':        # idx(r): the number of a register operand, a constant
                    if len(e[2]) != 1 or e[2][0][0] != 'v' or e[2][0][1] not in caps:
                        raise SyntaxError(f'{m.where}: idx takes a register operand')
                    r = capture(e[2][0][1])
                    if r[0] != 'reg':
                        raise SyntaxError(f'{m.where}: idx({e[2][0][1]}): not a register')
                    return ('k', r[2])
                if e[1] == 'fexc':       # fexc(OP(...)): the exception flags of OP, as the call fexc.OP(...)
                    if len(e[2]) != 1 or e[2][0][0] != 'call' or e[2][0][1] not in ieee.OPS:
                        raise SyntaxError(f'{m.where}: fexc takes one floating-point operation')
                    inner = e[2][0]
                    return fold(('call', 'fexc.' + inner[1], [expr(a) for a in inner[2]]))
                return fold(('call', e[1], [expr(a) for a in e[2]]))
            raise ValueError(e)

        def filereg(f, ie):
            """FILE[E]: E must be a constant once captures are bound (e.g. idx(d))."""
            if f not in s.files:
                raise KeyError(f'{m.where}: {f}[...]: no state file {f}')
            i = fix(expr(ie))
            if i[0] != 'k' or not 0 <= i[1] < s.files[f][0]:
                raise SyntaxError(f'{m.where}: {f}[...]: the index must be a constant register number')
            return ('reg', f, i[1], 0, 64, 'zext')

        def zero(r):
            n = s.files.get(r[1], (0, None))[1]
            return r[2] == n

        def fold(e):
            e = tuple(e) if e[0] != 'call' else e
            if e[0] == 'reg' and zero(e):
                return ('k', 0)
            if e[0] == 'un' and e[2][0] == 'k':
                return ('k', Concrete.unop(e[1], e[2][1]))
            if e[0] == 'bin' and e[2][0] == 'k' and e[3][0] == 'k':
                if e[1] in '/%' and e[3][1] == 0:
                    return ('undef',)
                return ('k', Concrete.binop(e[1], e[2][1], e[3][1]))
            if e[0] == 'call' and e[1] != 'load' and all(a[0] == 'k' for a in e[2]):
                v = Concrete.call(e[1], [a[1] for a in e[2]])
                return ('undef',) if v is None else ('k', v)
            return e

        def fix(e):
            if e[0] == 'reg':
                return fold(e)
            if e[0] in ('un', 'bin'):
                return fold((e[0], e[1], *[fix(x) for x in e[2:]]))
            if e[0] == 'call':
                return fold(('call', e[1], [fix(a) for a in e[2]]))
            return e

        def stmts(body):
            out = []
            for st in body:
                if st[0] == 'trap':
                    out.append(st)
                elif st[0] == 'store':
                    out.append(('store', fix(expr(st[1])), fix(expr(st[2])), fix(expr(st[3]))))
                elif st[0] == 'setf':
                    r = filereg(st[1], st[2])
                    v = fix(expr(st[3]))
                    out.append(('wreg', *r[1:], v) if not zero(r) else ('wtmp', '.discard', v))
                elif st[0] == 'if':
                    c = fix(expr(st[1]))
                    if c[0] == 'k':              # the arm not taken is never bound: its constants may be invalid
                        out.extend(stmts(st[2] if c[1] else st[3]))
                    else:
                        out.append(('if', c, stmts(st[2]), stmts(st[3])))
                else:
                    _, n, e = st
                    v = fix(expr(e))
                    if n == 'pc':
                        out.append(('wpc', v))
                    elif n in caps:
                        r = capture(n)
                        if r[0] != 'reg':
                            raise SyntaxError(f'{m.where}: cannot write operand {n}: it is not a register')
                        out.append(('wreg', *r[1:], v) if not zero(r) else ('wtmp', '.discard', v))
                    elif n in s.scalars:
                        out.append(('wst', n, v))
                    elif n in s.regs:
                        r = s.reg(n)
                        out.append(('wreg', *r[1:], v) if not zero(r) else ('wtmp', '.discard', v))
                    else:
                        temps.add(n)
                        out.append(('wtmp', n, v))
            return out
        return ends_at_trap(stmts(m.body))


def _traps(body):
    return any(x[0] == 'trap' or x[0] == 'if' and (_traps(x[2]) or _traps(x[3])) for x in body)


def ends_at_trap(body):
    """A trap ends the meaning (SPEC 15): drop what follows it, and move what follows an `if` that may trap into
    each arm, so every backend can run statements in order."""
    out = []
    for j, x in enumerate(body):
        if x[0] == 'trap':
            return out + [x]
        if x[0] == 'if' and _traps([x]) and j + 1 < len(body):
            rest = list(body[j + 1:])
            return out + [('if', x[1], ends_at_trap(list(x[2]) + rest), ends_at_trap(list(x[3]) + rest))]
        out.append(x)
    return out


def skip(lines, i):
    """From a block opener at i, return the index of its matching `end` (if/rule nesting, SPEC 5)."""
    d = 1
    while d:
        i += 1
        t = lines[i][0]
        if t[0] == ('w', 'if') or (t[0] == ('w', 'rule') and ('o', '=>') not in t):
            d += 1
        elif t == [('w', 'end')]:
            d -= 1
    return i

# ---------------------------------------------------------------- concrete backend


def sg(v):
    return v - (1 << 64) if v >> 63 else v


def decode_bit_masks(N, immr, imms):
    """Arm ARM, J1 shared pseudocode DecodeBitMasks (immediate): the 64-bit wmask, or None if reserved."""
    combined = (N << 6) | (~imms & 0x3F)
    if combined == 0:
        return None
    length = combined.bit_length() - 1
    if length < 1:
        return None
    levels = (1 << length) - 1
    S, R = imms & levels, immr & levels
    if S == levels:
        return None
    esize = 1 << length
    welem = (1 << (S + 1)) - 1
    welem = ((welem >> R) | (welem << (esize - R))) & ((1 << esize) - 1) if R else welem
    out = 0
    for k in range(0, 64, esize):
        out |= welem << k
    return out


class Concrete:
    """Values are Python ints in 0..2^64-1."""

    @staticmethod
    def unop(o, a):
        if o == '-':
            return (-a) & M
        if o == '~':
            return (~a) & M
        return int(a == 0)

    @staticmethod
    def binop(o, a, b):
        if o == '+':
            return (a + b) & M
        if o == '-':
            return (a - b) & M
        if o == '*':
            return (a * b) & M
        if o == '&':
            return a & b
        if o == '|':
            return a | b
        if o == '^':
            return a ^ b
        if o == '<<':
            return (a << b) & M if b < 64 else 0
        if o == '>>':
            return (sg(a) >> min(b, 63)) & M
        if o in '/%':
            if b == 0:
                return None
            x, y = sg(a), sg(b)
            q = abs(x) // abs(y) * (1 if (x < 0) == (y < 0) else -1)
            return (q if o == '/' else x - q * y) & M
        x, y = sg(a), sg(b)
        return int({'==': x == y, '!=': x != y, '<': x < y, '<=': x <= y, '>': x > y, '>=': x >= y}[o])

    @staticmethod
    def call(f, a):
        if f == 'sext':
            n, x = a
            if not 1 <= n <= 64:
                raise ValueError(f'sext width {n}')
            x &= (1 << n) - 1
            return (x - (1 << n) if x >> (n - 1) else x) & M
        if f == 'zext':
            n, x = a
            if not 0 <= n <= 64:
                raise ValueError(f'zext width {n}')
            return x & ((1 << n) - 1)
        if f == 'ult':
            return int(a[0] < a[1])
        if f == 'ule':
            return int(a[0] <= a[1])
        if f == 'lshr':
            return a[0] >> a[1] if a[1] < 64 else 0
        if f in ('udiv', 'urem'):
            if a[1] == 0:
                return None
            return a[0] // a[1] if f == 'udiv' else a[0] % a[1]
        if f == 'mulh':
            return ((sg(a[0]) * sg(a[1])) >> 64) & M
        if f == 'mulhu':
            return (a[0] * a[1]) >> 64
        if f in ('udiv128', 'urem128', 'sdiv128', 'srem128'):   # (hi, lo, d): the 128-bit hi:lo by d, low 64 bits
            hi, lo, d = a
            if f[0] == 's':
                n, d = hi << 64 | lo, sg(d)
                n = n - (1 << 128) if n >> 127 else n
                if d == 0:
                    return None
                q = abs(n) // abs(d) * (1 if (n < 0) == (d < 0) else -1)
                return (q if f == 'sdiv128' else n - q * d) & M
            if d == 0:
                return None
            n = hi << 64 | lo
            return (n // d if f == 'udiv128' else n % d) & M
        if f == 'mulhsu':
            return ((sg(a[0]) * a[1]) >> 64) & M
        if f == 'clz':
            return 64 - a[0].bit_length()
        if f == 'ctz':
            return (a[0] & -a[0]).bit_length() - 1 if a[0] else 64
        if f == 'cpop':
            return bin(a[0]).count('1')
        if f in ieee.OPS or f.startswith('fexc.'):
            return ieee.call(f, list(a))
        if f == 'crc32':                 # reflected polynomial, accumulator, value, bytes (Arm CRC32*: no inversion)
            poly, acc, v, n = a
            acc &= 0xFFFFFFFF
            for k in range(8 * n):
                acc ^= v >> k & 1
                acc = acc >> 1 ^ (poly if acc & 1 else 0)
            return acc
        if f == 'fits':                  # SPEC 4: v fits n signed bits
            n, v = a
            return int(-(1 << (n - 1)) <= sg(v) < (1 << (n - 1)))
        if f == 'decodebitmasks':        # Arm pseudocode DecodeBitMasks(N, imms, immr), 64-bit wmask
            return decode_bit_masks(*a)
        if f in ('clmul', 'clmulh', 'clmulr'):
            x = 0
            for i in range(64):
                if a[1] >> i & 1:
                    x ^= a[0] << i
            return x & M if f == 'clmul' else (x >> 64) & M if f == 'clmulh' else (x >> 63) & M
        raise KeyError(f)

    # ---- compilation of one bound meaning to a Python function

    @staticmethod
    def compile(ir, here, size, name='step'):
        """def step(R, S, mem, U) -> (next_pc, trap): R[file] lists, S scalars dict, mem with load/store,
        U() gives a value for `undefined`. `pc` is constant `here`; falling through gives here + size."""
        lines = [f'def {name}(R, S, mem, U):', '    npc = None; trap = None']
        lines += Concrete.body(ir, here, size, 4)
        lines.append(f'    return ({(here + size) & M} if npc is None else npc), trap')
        return '\n'.join(lines)

    @staticmethod
    def body(ir, here, size, indent, reg='R[{f!r}][{i}]', load='mem.load({n}, {a})', store='mem.store({n}, {a}, {v})',
             tag='', scalar='S[{n!r}]', widths=None):
        """Python lines executing a bound meaning: they set `npc` (None: fall through) and `trap`.
        The spellings of registers, loads and stores are templates, so a caller can inline them."""
        lines = []
        n = [0]

        def fresh():
            n[0] += 1
            return f'v{tag}_{n[0]}'

        def e(x):
            k = x[0]
            if k == 'k':
                return str(x[1])
            if k == 'pc':
                return str(here & M)
            if k == 'pcn':
                return str((here + size) & M)
            if k == 'tmp':
                return f't{tag}_{x[1].replace(".", "_")}'
            if k == 'st':
                return scalar.format(n=x[1])
            if k == 'undef':
                return 'U()'
            if k == 'reg':
                _, f, i, lo, bits, mode = x
                r = reg.format(f=f, i=i)
                if lo == 0 and bits == 64:
                    return r
                return f'(({r} >> {lo}) & {(1 << bits) - 1})'
            if k == 'un':
                a = e(x[2])
                return {'-': f'((-{a}) & {M})', '~': f'((~{a}) & {M})', '!': f'int({a} == 0)'}[x[1]]
            if k == 'bin':
                o, a, b = x[1], e(x[2]), e(x[3])
                if o in '+-*':
                    return f'(({a} {o} {b}) & {M})'
                if o in '&|^':
                    return f'({a} {o} {b})'
                if o in ('==', '!='):            # equal as unsigned exactly when equal as signed
                    return f'int({a} {o} {b})'
                if o == '<<' and x[3][0] == 'k' and 0 <= x[3][1] < 64:
                    return f'(({a} << {b}) & {M})'
                return f'_bin({o!r}, {a}, {b}, U)'
            if k == 'call':
                f, args = x[1], [e(a) for a in x[2]]
                if f == 'load':
                    return load.format(n=args[0], a=args[1])
                if f in ('ult', 'ule'):
                    return f'int({args[0]} {"<" if f == "ult" else "<="} {args[1]})'
                if f == 'lshr' and x[2][1][0] == 'k' and 0 <= x[2][1][1] < 64:
                    return f'({args[0]} >> {args[1]})'
                if f == 'cpop':
                    return f'({args[0]}).bit_count()'
                if f == 'zext' and x[2][0][0] == 'k' and 0 <= x[2][0][1] <= 64:
                    return f'({args[1]} & {(1 << x[2][0][1]) - 1})'
                return f'_call({f!r}, ({", ".join(args)},), U)'
            raise ValueError(x)

        def st(body, ind):
            p = ' ' * ind
            if not body:
                lines.append(p + 'pass')
            for x in body:
                k = x[0]
                if k == 'trap':
                    lines.append(p + f'trap = {x[1]!r}')
                elif k == 'store':
                    lines.append(p + store.format(n=e(x[1]), a=e(x[2]), v=e(x[3])))
                elif k == 'if':
                    lines.append(p + f'if {e(x[1])}:')
                    st(x[2], ind + 4)
                    if x[3]:
                        lines.append(p + 'else:')
                        st(x[3], ind + 4)
                elif k == 'wpc':
                    lines.append(p + f'npc = {e(x[1])}')
                elif k == 'wtmp':
                    lines.append(p + f't{tag}_{x[1].replace(".", "_")} = {e(x[2])}')
                elif k == 'wst':
                    mask = f'{(1 << widths[x[1]]) - 1}' if widths else f'((1 << _BITS[{x[1]!r}]) - 1)'
                    lines.append(p + f'{scalar.format(n=x[1])} = {e(x[2])} & {mask}')
                elif k == 'wreg':
                    _, f, i, lo, bits, mode, v = x
                    r = reg.format(f=f, i=i)
                    mask = (1 << bits) - 1
                    if lo == 0 and bits == 64:
                        lines.append(p + f'{r} = {e(v)}')
                    elif mode == 'zext':
                        lines.append(p + f'{r} = ({e(v)} & {mask}) << {lo}')
                    elif mode == 'sext':
                        t = fresh()
                        lines.append(p + f'{t} = {e(v)} & {mask}')
                        lines.append(p + f'{r} = (({t} - {1 << bits}) if {t} >> {bits - 1} else {t}) & {M}')
                    else:
                        lines.append(p + f'{r} = ({r} & {M ^ (mask << lo)}) | (({e(v)} & {mask}) << {lo})')
                else:
                    raise ValueError(x)
        st(ir, indent)
        return lines

    @staticmethod
    def build(ir, here, size, bits=None):
        src = Concrete.compile(ir, here, size)
        ns = {'_bin': _bin, '_call': _call, '_BITS': bits or {}}
        exec(src, ns)
        return ns['step']


def _bin(o, a, b, U):
    v = Concrete.binop(o, a, b)
    return U() if v is None else v


def _call(f, a, U):
    v = Concrete.call(f, list(a))
    return U() if v is None else v


class Memory:
    """Sparse little-endian byte memory. `fill(addr)` gives the byte of a location never written."""

    def __init__(s, fill=None):
        s.b = {}
        s.fill = fill or (lambda a: 0)
        s.reads, s.writes = set(), set()

    def load(s, n, a):
        v = 0
        for k in range(n):
            x = (a + k) & M
            s.reads.add(x)
            v |= (s.b[x] if x in s.b else s.fill(x)) << (8 * k)
        return v

    def store(s, n, a, v):
        for k in range(n):
            x = (a + k) & M
            s.writes.add(x)
            s.b[x] = (v >> (8 * k)) & 255


class Machine:
    """A concrete machine for one library's state declarations."""

    def __init__(s, lib, fill=None):
        s.lib = lib
        s.R = {f: [0] * n for f, (n, _) in lib.files.items()}
        s.S = {n: 0 for n in lib.scalars}
        s.mem = Memory(fill)
        s.bits = dict(lib.scalars)

    def copy(s):
        c = Machine.__new__(Machine)
        c.lib, c.bits = s.lib, s.bits
        c.R = {f: list(v) for f, v in s.R.items()}
        c.S = dict(s.S)
        c.mem = Memory(s.mem.fill)
        c.mem.b = dict(s.mem.b)
        return c

    def run(s, ir, here, size, undef=lambda: 0):
        f = Concrete.build(ir, here, size, s.bits)
        return f(s.R, s.S, s.mem, undef)

# ---------------------------------------------------------------- SMT-LIB2 backend


def bv(v):
    return f'#x{v & M:016x}'


def _b2v(c):
    return f'(ite {c} {bv(1)} {bv(0)})'


SMT_BIN = {'+': 'bvadd', '-': 'bvsub', '*': 'bvmul', '&': 'bvand', '|': 'bvor', '^': 'bvxor',
           '<<': 'bvshl', '>>': 'bvashr'}
SMT_CMP = {'==': '=', '!=': 'distinct', '<': 'bvslt', '<=': 'bvsle', '>': 'bvsgt', '>=': 'bvsge'}


class Smt:
    """Symbolic execution of bound meanings. A value is an int (known) or an SMT-LIB2 term of sort (_ BitVec 64).
    State: regs {(file, index): value}, scalars {name: value}, mem (array term). Fresh `undefined` values are
    named undef_N; callers declare every such name they find in a formula."""
    counter = [0]

    def __init__(s, lib, regs=None, scalars=None, mem='init_mem', prefix='init_'):
        s.lib = lib
        s.regs = dict(regs or {})
        s.scalars = dict(scalars or {})
        s.mem = mem
        s.prefix = prefix
        s.undef_when = []    # conditions under which a value on this path is undefined (a zero divisor)

    def copy(s):
        c = Smt(s.lib, s.regs, s.scalars, s.mem, s.prefix)
        c.size = getattr(s, 'size', 0)
        c.undef_when = list(s.undef_when)
        return c

    def get(s, f, i):
        if (f, i) not in s.regs:
            n, z = s.lib.files[f]
            s.regs[f, i] = 0 if i == z else f'{s.prefix}r{i}' if f == 'reg' else f'{s.prefix}{f}{i}'
        return s.regs[f, i]

    def st(s, n):
        if n not in s.scalars:
            s.scalars[n] = f'{s.prefix}{n}'
        return s.scalars[n]

    @staticmethod
    def term(v):
        return bv(v) if isinstance(v, int) else v

    @classmethod
    def fresh(cls):
        cls.counter[0] += 1
        return f'undef_{cls.counter[0]}'

    def binop(s, o, a, b):
        if isinstance(a, int) and isinstance(b, int):
            v = Concrete.binop(o, a, b)
            if v is None:
                s.undef_when.append('true')
            return s.fresh() if v is None else v
        A, B = s.term(a), s.term(b)
        if o in SMT_BIN:
            if o in '+|^' and b == 0 or o == '&' and b == M or o in ('<<', '>>') and b == 0:
                return a
            if o in '+|^' and a == 0 or o == '&' and a == M:
                return b
            if A == B and o in '^-':             # `xor r, r` zeroes: let the zero fold onward
                return 0
            if A == B and o in '&|':
                return a
            return f'({SMT_BIN[o]} {A} {B})'
        if o in SMT_CMP:
            return _b2v(f'({SMT_CMP[o]} {A} {B})')
        f = 'bvsdiv' if o == '/' else 'bvsrem'
        s.undef_when.append(f'(= {B} {bv(0)})')
        return f'(ite (= {B} {bv(0)}) {s.fresh()} ({f} {A} {B}))'

    def call(s, f, a):
        if f != 'load' and all(isinstance(x, int) for x in a):
            v = Concrete.call(f, a)
            if v is None:
                s.undef_when.append('true')
            return s.fresh() if v is None else v
        T = [s.term(x) for x in a]
        if f in ('sext', 'zext'):
            n = a[0]
            if not isinstance(n, int):
                raise ValueError(f'{f} width must be known')
            if n == 64:
                return a[1]
            if n == 0:
                return 0
            return f'((_ {"sign" if f == "sext" else "zero"}_extend {64 - n}) ((_ extract {n - 1} 0) {T[1]}))'
        if f == 'ult':
            return _b2v(f'(bvult {T[0]} {T[1]})')
        if f == 'ule':
            return _b2v(f'(bvule {T[0]} {T[1]})')
        if f == 'lshr':
            return a[0] if a[1] == 0 else f'(bvlshr {T[0]} {T[1]})'
        if f in ('udiv', 'urem'):
            s.undef_when.append(f'(= {T[1]} {bv(0)})')
            # a - (a / b) * b is bvurem for every b in SMT-LIB, and lets Z3 cancel a quotient a target also computes
            q = f'(bvudiv {T[0]} {T[1]})'
            v = q if f == 'udiv' else f'(bvsub {T[0]} (bvmul {q} {T[1]}))'
            return f'(ite (= {T[1]} {bv(0)}) {s.fresh()} {v})'
        if f in ('udiv128', 'urem128') and a[0] == 0:   # a zero high half (`xor rdx, rdx`): the 64-bit forms
            q = f'(bvudiv {T[1]} {T[2]})'
            return q if f == 'udiv128' else f'(bvsub {T[1]} (bvmul {q} {T[2]}))'
        if f in ('udiv128', 'urem128', 'sdiv128', 'srem128'):
            op = {'udiv128': 'bvudiv', 'urem128': 'bvurem', 'sdiv128': 'bvsdiv', 'srem128': 'bvsrem'}[f]
            x = 'sign' if f[0] == 's' else 'zero'
            return f'((_ extract 63 0) ({op} (concat {T[0]} {T[1]}) ((_ {x}_extend 64) {T[2]})))'
        if f in ('mulh', 'mulhu', 'mulhsu'):
            x = 'sign' if f in ('mulh', 'mulhsu') else 'zero'
            y = 'sign' if f == 'mulh' else 'zero'
            return f'((_ extract 127 64) (bvmul ((_ {x}_extend 64) {T[0]}) ((_ {y}_extend 64) {T[1]})))'
        if f == 'load':
            n = a[0]
            parts = [f'(select {s.mem} (bvadd {T[1]} {bv(k)}))' for k in range(n - 1, -1, -1)]
            v = parts[0] if n == 1 else f'(concat {" ".join(parts)})'
            return v if n == 8 else f'((_ zero_extend {64 - 8 * n}) {v})'
        if f in ('clz', 'ctz'):
            order = range(63, -1, -1) if f == 'clz' else range(64)
            v = bv(64)
            for k, i in reversed(list(enumerate(order))):
                v = f'(ite (= ((_ extract {i} {i}) {T[0]}) #b1) {bv(k)} {v})'
            return v
        if f == 'cpop':
            return '(bvadd ' + ' '.join(f'((_ zero_extend 63) ((_ extract {i} {i}) {T[0]}))' for i in range(64)) + ')'
        if f in ('clmul', 'clmulh', 'clmulr'):
            w = f'((_ zero_extend 64) {T[0]})'
            acc = '(_ bv0 128)'
            for i in range(64):
                acc = f'(bvxor {acc} (ite (= ((_ extract {i} {i}) {T[1]}) #b1) (bvshl {w} (_ bv{i} 128)) (_ bv0 128)))'
            hi, lo = {'clmul': (63, 0), 'clmulh': (127, 64), 'clmulr': (126, 63)}[f]
            return f'((_ extract {hi} {lo}) {acc})'
        raise KeyError(f)

    def eval(s, x, here, tmp):
        k = x[0]
        if k == 'k':
            return x[1]
        if k == 'pc':
            return here & M
        if k == 'pcn':
            return (here + s.size) & M
        if k == 'tmp':
            return tmp[x[1]]
        if k == 'st':
            return s.st(x[1])
        if k == 'undef':
            return s.fresh()
        if k == 'reg':
            _, f, i, lo, bits, mode = x
            v = s.get(f, i)
            if lo == 0 and bits == 64:
                return v
            return s.binop('&', s.call('lshr', [v, lo]), (1 << bits) - 1)
        if k == 'un':
            a = s.eval(x[2], here, tmp)
            if isinstance(a, int):
                return Concrete.unop(x[1], a)
            return {'-': f'(bvneg {a})', '~': f'(bvnot {a})', '!': _b2v(f'(= {a} {bv(0)})')}[x[1]]
        if k == 'bin':
            return s.binop(x[1], s.eval(x[2], here, tmp), s.eval(x[3], here, tmp))
        if k == 'call':
            return s.call(x[1], [s.eval(a, here, tmp) for a in x[2]])
        raise ValueError(x)

    def store(s, n, a, v):
        A, V = s.term(a), s.term(v)
        for k in range(n):
            s.mem = f'(store {s.mem} (bvadd {A} {bv(k)}) ((_ extract {8 * k + 7} {8 * k}) {V}))'

    def run(s, ir, here, size):
        """Execute; return a list of (path condition or None, Smt state, next pc value, trap)."""
        out = []
        s.size = size

        def go(body, st, cond, tmp, npc, trap):
            for j, x in enumerate(body):
                k = x[0]
                if k == 'if':
                    c = st.eval(x[1], here, tmp)
                    after = list(body[j + 1:])
                    if isinstance(c, int):
                        return go(list(x[2] if c else x[3]) + after, st, cond, tmp, npc, trap)
                    t = f'(distinct {c} {bv(0)})'
                    yes = t if cond is None else f'(and {cond} {t})'
                    no = f'(not {t})' if cond is None else f'(and {cond} (not {t}))'
                    go(list(x[2]) + after, st.copy(), yes, dict(tmp), npc, trap)
                    go(list(x[3]) + after, st.copy(), no, dict(tmp), npc, trap)
                    return
                if k == 'trap':
                    trap = x[1]
                elif k == 'store':
                    n = st.eval(x[1], here, tmp)
                    if not isinstance(n, int):
                        raise ValueError('store width must be known')
                    st.store(n, st.eval(x[2], here, tmp), st.eval(x[3], here, tmp))
                elif k == 'wpc':
                    npc = st.eval(x[1], here, tmp)
                elif k == 'wtmp':
                    tmp[x[1]] = st.eval(x[2], here, tmp)
                elif k == 'wst':
                    v = st.eval(x[2], here, tmp)
                    st.scalars[x[1]] = st.binop('&', v, (1 << st.lib.scalars[x[1]]) - 1)
                elif k == 'wreg':
                    _, f, i, lo, bits, mode, v = x
                    v = st.eval(v, here, tmp)
                    mask = (1 << bits) - 1
                    if lo == 0 and bits == 64:
                        st.regs[f, i] = v
                    elif mode == 'zext':
                        st.regs[f, i] = st.binop('<<', st.binop('&', v, mask), lo)
                    elif mode == 'sext':
                        st.regs[f, i] = st.call('sext', [bits, v])
                    else:
                        old = st.binop('&', st.get(f, i), M ^ (mask << lo))
                        st.regs[f, i] = st.binop('|', old, st.binop('<<', st.binop('&', v, mask), lo))
            out.append((cond, st, (here + size) & M if npc is None else npc, trap))
        go(list(ir), s, None, {}, None, None)
        return out


def ite(c, a, b):
    if a == b:
        return a
    return f'(ite {c} {Smt.term(a)} {Smt.term(b)})'


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    lib = Lib(*sys.argv[1].split(','))
    if len(sys.argv) > 2:
        f = lib.find(sys.argv[2])
        if not f:
            sys.exit('no meaning')
        m, c = f
        print(m.where)
        for x in lib.bind(m, c):
            print(' ', x)
    else:
        rs = [r for r in lib.rules if not r.helper]
        have = [r for r in rs if r.meaning]
        print(f'{len(have)}/{len(rs)} rules have meanings; {len(lib.standalone)} standalone meanings')
        for r in rs:
            if not r.meaning:
                print('  no meaning:', r.where, text(r.toks))
