"""Meanings (SPEC 15): read a library's state, rules and meanings, find the meaning of a statement as written,
and bind it to a closed IR (docs/SIMULATE.md section 2).

Layer: port L5. A mirror of tools/fm/means.c (fiatm), function for function, so the two can be compared on every
input: the same IR text (ir_repr) and the same error messages. The reader is its own line reader, not the L1
parser: it reads only `include`, `let`, `state`, `slice`, `rule` heads and `means` blocks, flat, as fiatm does.

  Lib(paths)                 read libraries (includes followed); raises MeansError
  Lib.find(stmt, portable)   the meaning that applies and the captures: (Meaning, Found) or None
  Lib.bind(m, found, labels) the bound IR, a list of statements; raises MeansError
  ir_repr(body)              the IR in Python literal notation, as fiatm prints it
  unop, binop, call          concrete 64-bit operations (None: undefined; MeansError: an error)

Bound IR. Expressions: ('k', n), ('reg', file, index, lo, bits, mode), ('st', name), ('tmp', name), ('pc',),
('pcn',), ('undef',), ('un', op, a), ('bin', op, a, b), ('call', f, [args]). Statements: ('wreg', file, index, lo,
bits, mode, e), ('wst', name, e), ('wtmp', name, e), ('wpc', e), ('store', n, a, v), ('if', c, [then], [else]),
('trap', why). Unbound bodies also hold ('v', name), ('file', name, e), ('set', name, e), ('setf', file, i, e).
Values are Python ints in [0, 2^64).
"""
from __future__ import annotations

import os

from . import ieee754

M = (1 << 64) - 1


class MeansError(Exception):
    """An error with fiatm's message (fm_error())."""

    def __str__(s) -> str:
        return s.args[0] if s.args else ''


# ------------------------------------------------------------------ SPEC 2 tokens (means.c lex)

_TWO = ('=>', '<<', '>>', '==', '!=', '<=', '>=')
_ONE = '-+*/%&|^~!<>=()[],:$@#{}?'
_HEX = '0123456789abcdefABCDEF'


def _alpha(c: str) -> bool:
    return ('A' <= c <= 'Z') or ('a' <= c <= 'z') or c == '_'


def _digit(c: str) -> bool:
    return '0' <= c <= '9'


def lex(line: str, where: str) -> list:
    """Tokens of one line, the comment removed: ('n', int) | ('w', str) | ('s', str) | ('o', str)."""
    out, i, n = [], 0, len(line)
    while i < n:
        c = line[i]
        if c == ';':
            break
        if c in ' \t\r\n\f\v':
            while i < n and line[i] in ' \t\r\n\f\v':
                i += 1
            continue
        if c == '0' and i + 2 < n and line[i + 1] in 'xX' and (line[i + 2] in _HEX or line[i + 2] == '_'):
            j, v = i + 2, 0
            while j < n and (line[j] in _HEX or line[j] == '_'):
                if line[j] != '_':
                    v = (v * 16 + int(line[j], 16)) & M
                j += 1
            out.append(('n', v)); i = j
        elif c == '0' and i + 2 < n and line[i + 1] in 'bB' and line[i + 2] in '01_':
            j, v = i + 2, 0
            while j < n and line[j] in '01_':
                if line[j] != '_':
                    v = (v * 2 + int(line[j])) & M
                j += 1
            out.append(('n', v)); i = j
        elif _digit(c):
            j, v = i, 0
            while j < n and (_digit(line[j]) or line[j] == '_'):
                if line[j] != '_':
                    v = (v * 10 + int(line[j])) & M
                j += 1
            out.append(('n', v)); i = j
        elif c == "'" and i + 2 < n and line[i + 1] != '\n' and line[i + 2] == "'":
            out.append(('n', ord(line[i + 1]) & 0xFF)); i += 3
        elif _alpha(c) or c == '.':
            j = i
            while j < n and (_alpha(line[j]) or _digit(line[j]) or line[j] == '.'):
                j += 1
            out.append(('w', line[i:j])); i = j
        elif c == '"' and '"' in line[i + 1:]:
            e = line.index('"', i + 1)
            out.append(('s', line[i + 1:e])); i = e + 1
        else:
            two = line[i:i + 2]
            if len(two) == 2 and two in _TWO:
                out.append(('o', two)); i += 2
            elif c in _ONE:
                out.append(('o', c)); i += 1
            else:
                raise MeansError(f"{where}: bad character '{c}'")
    return out


def text(toks) -> str:
    """Tokens joined by spaces (fm_toks_text)."""
    return ' '.join(str(v) if k == 'n' else f'"{v}"' if k == 's' else v for k, v in toks)


def _op(t, o: str) -> bool:
    return t[0] == 'o' and t[1] == o


def _word(t, w: str) -> bool:
    return t[0] == 'w' and t[1] == w


# ------------------------------------------------------------------ expressions and statements

_PREC = {'==': 1, '!=': 1, '<': 1, '<=': 1, '>': 1, '>=': 1, '|': 2, '^': 3, '&': 4, '<<': 5, '>>': 5,
         '+': 6, '-': 6, '*': 7, '/': 7, '%': 7}
FUNCS = {'sext': 2, 'zext': 2, 'ult': 2, 'ule': 2, 'lshr': 2, 'udiv': 2, 'urem': 2, 'mulh': 2, 'mulhu': 2,
         'mulhsu': 2, 'load': 2, 'clz': 1, 'ctz': 1, 'cpop': 1, 'clmul': 2, 'clmulh': 2, 'clmulr': 2,
         'undefined': 0, 'fexc': 1, 'idx': 1, 'fits': 2, 'decodebitmasks': 3, 'crc32': 4,
         'udiv128': 3, 'urem128': 3, 'sdiv128': 3, 'srem128': 3}


def func_arity(f: str) -> int:
    return FUNCS[f] if f in FUNCS else ieee754.arity(f)


def _prec(t) -> int:
    return _PREC.get(t[1], 0) if t[0] == 'o' else 0


class _Px:
    """The expression parser of means.c: the first error wins, as fiatm reports it."""

    def __init__(s, t, where):
        s.t, s.n, s.p, s.where, s.msg = t, len(t), 0, where, None

    def fail(s, what):
        if s.msg is None:
            s.msg = f'{s.where}: {what} in {text(s.t)}'
        raise _Bad

    def expect(s, o):
        if s.p >= s.n or not _op(s.t[s.p], o):
            s.fail(f"expected '{o}'")
        s.p += 1

    def atom(s):
        if s.p >= s.n:
            s.fail('expression ends early:')
        t = s.t[s.p]; s.p += 1
        if t[0] == 'n':
            return ('k', t[1])
        if _op(t, '('):
            e = s.ex(1); s.expect(')'); return e
        if t[0] == 'o' and t[1] in ('-', '~', '!'):
            return ('un', t[1], s.atom())
        if _op(t, '$'):
            return ('v', '$')
        if t[0] == 'w':
            if s.p < s.n and _op(s.t[s.p], '('):
                s.p += 1
                args = []
                if s.p < s.n and not _op(s.t[s.p], ')'):
                    while True:
                        args.append(s.ex(1))
                        if s.p < s.n and _op(s.t[s.p], ','):
                            s.p += 1; continue
                        break
                elif s.p >= s.n:
                    s.fail('expression ends early:')
                s.expect(')')
                if func_arity(t[1]) != len(args):
                    if s.msg is None:
                        s.msg = f'{s.where}: unknown function {t[1]}/{len(args)}'
                    raise _Bad
                return ('call', t[1], args)
            if t[1] == 'undefined':
                return ('call', 'undefined', [])
            if s.p < s.n and _op(s.t[s.p], '['):
                s.p += 1
                e = s.ex(1); s.expect(']')
                return ('file', t[1], e)
            return ('v', t[1])
        s.fail(f"unexpected '{t[1]}'")

    def ex(s, level):
        a = s.atom()
        while s.p < s.n and s.t[s.p][0] == 'o' and _prec(s.t[s.p]) >= level:
            o = s.t[s.p][1]; pl = _prec(s.t[s.p]); s.p += 1
            a = ('bin', o, a, s.ex(pl + 1))
        return a


class _Bad(Exception):
    pass


def parse_expr(t, where: str):
    P = _Px(t, where)
    try:
        e = P.ex(1)
        if P.p != P.n:
            P.fail('trailing tokens')
    except _Bad:
        raise MeansError(P.msg) from None
    return e


def _split_args(t):
    """Top-level comma split: a list of token lists."""
    parts, d, start = [], 0, 0
    for i, x in enumerate(t):
        if x[0] == 'o' and x[1] in ('(', '['):
            d += 1
        if x[0] == 'o' and x[1] in (')', ']'):
            d -= 1
        if _op(x, ',') and d == 0:
            parts.append(t[start:i]); start = i + 1
    parts.append(t[start:])
    return parts


def parse_stmt(t, where: str):
    n = len(t)
    if n and _word(t[0], 'trap'):
        if n != 2 or t[1][0] != 's':
            raise MeansError(f'{where}: trap "why"')
        return ('trap', t[1][1])
    if n > 2 and _word(t[0], 'store') and _op(t[1], '(') and _op(t[n - 1], ')'):
        a = _split_args(t[2:n - 1])
        if len(a) != 3:
            raise MeansError(f'{where}: store(n, address, value)')
        return ('store', parse_expr(a[0], where), parse_expr(a[1], where), parse_expr(a[2], where))
    if n >= 3 and t[0][0] == 'w' and _op(t[1], '='):
        return ('set', t[0][1], parse_expr(t[2:], where))
    if n >= 5 and t[0][0] == 'w' and _op(t[1], '['):
        j = next((i for i, x in enumerate(t) if _op(x, '=')), -1)
        if j >= 0 and _op(t[j - 1], ']'):
            return ('setf', t[0][1], parse_expr(t[2:j - 1], where), parse_expr(t[j + 1:], where))
    raise MeansError(f'{where}: not a meaning statement: {text(t)}')


def _line_is(l, w):
    return len(l[0]) == 1 and _word(l[0][0], w)


def _parse_block(lines, i, where_end, body):
    """Statements from line i up to `else` or `end` into body; returns that line's index."""
    while True:
        if i >= len(lines):
            raise MeansError(f'{where_end}: means without end')
        t, where = lines[i]
        if _line_is(lines[i], 'end') or _line_is(lines[i], 'else'):
            return i
        if _word(t[0], 'if'):
            c = parse_expr(t[1:], where)
            th, el = [], []
            i = _parse_block(lines, i + 1, where_end, th)
            if _line_is(lines[i], 'else'):
                i = _parse_block(lines, i + 1, where_end, el)
            body.append(('if', c, th, el))
            i += 1
        else:
            body.append(parse_stmt(t, where))
            i += 1


# ------------------------------------------------------------------ SPEC 5 patterns

def pattern(t):
    """('lit', tok) or ('cap', name, class or None) items; the first token is always a literal."""
    p = [('lit', t[0])]
    i = 1
    while i < len(t):
        x = t[i]
        if x[0] == 'w':
            if i + 2 < len(t) and _op(t[i + 1], ':') and t[i + 2][0] == 'w':
                p.append(('cap', x[1], t[i + 2][1])); i += 3; continue
            p.append(('cap', x[1], None))
        elif x[0] == 's':
            p.append(('lit', ('w', x[1])))
        else:
            p.append(('lit', x))
        i += 1
    return p


def _head_key(tok) -> str:
    return str(tok[1]) if tok[0] == 'n' else tok[1]


# ------------------------------------------------------------------ libraries

class Meaning:
    __slots__ = ('pat', 'body', 'where', 'rule')

    def __init__(s, pat, body, where, rule=None):
        s.pat, s.body, s.where, s.rule = pat, body, where, rule


class Rule:
    __slots__ = ('toks', 'where', 'file', 'head', 'pat', 'meaning')

    def __init__(s, toks, where, file, head):
        s.toks, s.where, s.file, s.head = toks, where, file, head
        s.pat = pattern(toks)
        s.meaning = None

    @property
    def helper(s) -> bool:
        """Encoder helpers (`rv.r`, `x.imm`, ...) are not instructions (fm_rule_helper)."""
        d = s.head.find('.')
        return d > 0 and s.head[:d] in ('rv', 'x', 'a', 'l', 'kw')


class Found:
    """What a pattern matched: the statement's tokens and the captures (name, lo, hi) in pattern order."""
    __slots__ = ('t', 'caps')

    def __init__(s, t, caps):
        s.t, s.caps = t, caps


def _skip(lines, i):
    """From a block opener at i, the index of its matching `end` (if/rule nesting)."""
    d = 1
    while d:
        i += 1
        if i >= len(lines):
            return len(lines) - 1
        t = lines[i][0]
        arrow = any(_op(x, '=>') for x in t)
        if _word(t[0], 'if') or (_word(t[0], 'rule') and not arrow):
            d += 1
        elif _line_is(lines[i], 'end'):
            d -= 1
    return i


def normpath(p: str) -> str:
    """os.path.normpath, as means.c spells it."""
    parts = []
    ab = p.startswith('/')
    for x in p.split('/'):
        if x in ('', '.'):
            continue
        if x == '..':
            if parts and parts[-1] != '..':
                parts.pop()
            elif not ab:
                parts.append(x)
        else:
            parts.append(x)
    s = ('/' if ab else '') + '/'.join(parts)
    return s or '.'


class Lib:
    """Register names, constants, state declarations, rules and meanings of a set of libraries."""

    def __init__(s, paths, read=None):
        s.read = read or (lambda p: open(p, encoding='latin-1').read())
        s.regs: dict = {}            # name -> (class, value), definition order
        s.lets: dict = {}
        s.rules: list = []
        s.standalone: list = []
        s.files: dict = {}           # name -> (count, zero or None)
        s.scalars: dict = {}         # name -> bits
        s.slices: dict = {}          # class -> (file, lo, bits, mode)
        s.seen: set = set()
        for p in paths:
            s._load(p)
        s.by_head: dict = {}
        for i, r in enumerate(s.rules):
            s.by_head.setdefault(r.head, []).append(i)
        s.stand_head: dict = {}
        for i, m in enumerate(s.standalone):
            s.stand_head.setdefault(_head_key(m.pat[0][1]), []).append(i)

    # ---- reading

    def _const(s, e):
        k = e[0]
        if k == 'k':
            return e[1]
        if k == 'v':
            if e[1] in s.regs:
                return s.regs[e[1]][1]
            return s.lets.get(e[1])
        if k == 'un':
            a = s._const(e[2])
            return None if a is None else unop(e[1], a)
        if k == 'bin':
            a, b = s._const(e[2]), s._const(e[3])
            if a is None or b is None:
                return None
            return binop(e[1], a, b)
        return None

    def _let(s, t, where):
        n = len(t)
        try:
            if n >= 6 and _op(t[2], ':') and t[3][0] == 'w' and _op(t[4], '='):
                v = s._const(parse_expr(t[5:], where))
                if v is not None:
                    s.regs[t[1][1]] = (t[3][1], v)
            elif n >= 4 and _op(t[2], '='):
                v = s._const(parse_expr(t[3:], where))
                if v is not None:
                    s.lets[t[1][1]] = v
        except MeansError:
            pass

    def _state(s, t0, where):
        t = t0[1:]
        n = len(t)
        if _word(t0[0], 'slice'):
            if (n == 10 and _op(t[1], '=') and _op(t[3], '[') and t[4][0] == 'n' and _op(t[5], ':') and
                    t[6][0] == 'n' and _op(t[7], ']') and _word(t[8], 'write') and t[9][0] == 'w' and
                    t[9][1] in ('zext', 'merge', 'sext') and t[0][0] == 'w' and t[2][0] == 'w'):
                s.slices[t[0][1]] = (t[2][1], t[4][1], t[6][1] - t[4][1], t[9][1])
                return
            raise MeansError(f'{where}: slice CLASS = FILE[LO:HI] write zext|merge|sext')
        if (n in (4, 6) and t[0][0] == 'w' and _op(t[1], '[') and t[2][0] == 'n' and _op(t[3], ']') and
                (n == 4 or (_word(t[4], 'zero') and t[5][0] == 'n'))):
            s.files[t[0][1]] = (t[2][1], t[5][1] if n == 6 else None)
            return
        ok = n >= 3 and t[n - 1][0] == 'n' and _op(t[n - 2], ':')
        for i in range(n - 2):
            if not ok:
                break
            ok = t[i][0] == 'w' if i % 2 == 0 else _op(t[i], ',')
        if ok and (n - 2) % 2 == 1:
            for i in range(0, n - 2, 2):
                s.scalars[t[i][1]] = t[n - 1][1]
            return
        raise MeansError(f'{where}: state FILE[N] [zero K]  or  state NAME, ... : BITS')

    def _means(s, lines, i, last):
        t, where = lines[i]
        k = next((j for j, x in enumerate(t) if _op(x, '=>')), -1)
        if k >= 0:
            pat = pattern(t[1:k] if k > 1 else t[k:k + 1])
            body = []
            if k == len(t) - 1:
                i = _parse_block(lines, i + 1, where, body)
            else:
                body.append(parse_stmt(t[k + 1:], where))
            s.standalone.append(Meaning(pat, body, where))
            return i
        if last is None:
            raise MeansError(f'{where}: an attached meaning must follow its rule (or write means PATTERN => ...)')
        body = []
        if len(t) == 1:
            i = _parse_block(lines, i + 1, where, body)
        else:
            body.append(parse_stmt(t[1:], where))
        if last.meaning is not None:
            raise MeansError(f'{where}: rule {last.where} already has a meaning')
        last.meaning = Meaning(last.pat, body, where, last)
        return i

    def _load(s, path0):
        ip = normpath(path0)
        if ip in s.seen:
            return
        s.seen.add(ip)
        try:
            src = s.read(ip)
        except OSError:
            raise MeansError(f'{ip}: cannot open') from None
        lines = []
        for no, line in enumerate(src.split('\n'), 1):
            where = f'{ip}:{no}'
            t = lex(line, where)
            if t:
                lines.append((t, where))
        i, last = 0, None
        while i < len(lines):
            t, where = lines[i]
            h = t[0]
            if _op(h, '@'):
                i += 1; continue
            label = len(t) == 2 and _op(t[1], ':')
            arrow = next((j for j, x in enumerate(t) if _op(x, '=>')), -1)
            if _word(h, 'include') and len(t) == 2 and t[1][0] == 's':
                inc = t[1][1]
                if not inc.startswith('/'):
                    d = ip.rfind('/')
                    inc = ip[:d] + '/' + inc if d > 0 else inc
                s._load(inc)
                last = None
            elif _word(h, 'let') and len(t) >= 4:
                s._let(t, where); last = None
            elif h[0] == 'w' and h[1] in ('state', 'slice') and not label:
                s._state(t, where)
            elif _word(h, 'means') and not label:
                i = s._means(lines, i, last); last = None
            elif _word(h, 'rule'):
                if len(t) == 1:
                    i = _skip(lines, i); last = None
                else:
                    a = arrow if arrow >= 0 else len(t)
                    if a > 1:
                        r = Rule(t[1:a], where, ip, _head_key(t[1]))
                        s.rules.append(r)
                        last = r
                    else:           # `rule =>` has no head: no rule, nothing to attach a meaning to
                        last = None
                    if arrow < 0:
                        i = _skip(lines, i)
            else:
                last = None
            i += 1

    # ---- finding

    def _match(s, pat, t):
        if len(pat) > 32:
            return None
        caps = []
        nt = len(t)

        def go(pi, ti):
            if pi == len(pat):
                return ti == nt
            k = pat[pi]
            if k[0] == 'lit':
                return ti < nt and t[ti] == k[1] and go(pi + 1, ti + 1)
            if k[2] is not None:
                if ti < nt and t[ti][0] == 'w':
                    r = s.regs.get(t[ti][1])
                    if r and r[0] == k[2]:
                        caps.append((k[1], ti, ti + 1))
                        if go(pi + 1, ti + 1):
                            return True
                        caps.pop()
                return False
            d = 0
            for e in range(ti, nt):
                x = t[e]
                if x[0] == 'o' and x[1] in ('(', '['):
                    d += 1
                if x[0] == 'o' and x[1] in (')', ']'):
                    d -= 1
                if d < 0 or (_op(x, ',') and d == 0):
                    return False
                if d == 0:
                    caps.append((k[1], ti, e + 1))
                    if go(pi + 1, e + 1):
                        return True
                    caps.pop()
            return False
        return Found(t, caps) if go(0, 0) else None

    def find(s, stmt: str, portable: bool = False):
        """The meaning of a statement as written and what it matched, or None (fm_find)."""
        try:
            t = lex(stmt, '?')
        except MeansError:
            return None
        if not t or t[0][0] != 'w':
            return None
        h = t[0][1]
        bs, br = s.stand_head.get(h, ()), s.by_head.get(h, ())
        if portable:
            for j in reversed(bs):
                f = s._match(s.standalone[j].pat, t)
                if f:
                    return s.standalone[j], f
            for j in reversed(br):
                r = s.rules[j]
                f = s._match(r.pat, t)
                if f and r.meaning and os.path.basename(r.file).startswith('lira-'):
                    return r.meaning, f
            return None
        for j in reversed(br):
            r = s.rules[j]
            f = s._match(r.pat, t)
            if f:
                if r.meaning:
                    return r.meaning, f
                break
        for j in reversed(bs):
            f = s._match(s.standalone[j].pat, t)
            if f:
                return s.standalone[j], f
        return None

    # ---- binding

    def bind(s, m: Meaning, f: Found, labels=None):
        """The meaning with captures and names resolved and constants folded (fm_bind). labels: [(name, value)]
        in order, the first of a name counting; '$' is the statement's address."""
        return _Binder(s, m, f, labels or []).run()


def _ones(bits):
    return M if bits >= 64 else (1 << bits) - 1


class _Binder:
    def __init__(s, L, m, f, labels):
        s.L, s.m, s.f, s.labels = L, m, f, labels
        s.temps: list = []
        s.capx: dict = {}

    def label(s, n):
        for k, v in s.labels:
            if k == n:
                return v & M
        return None

    def cap_index(s, n):
        for i in range(len(s.f.caps) - 1, -1, -1):
            if s.f.caps[i][0] == n:
                return i
        return -1

    def reg_of(s, name):
        cls, v = s.L.regs[name]
        if cls in s.L.slices:
            f, lo, bits, mode = s.L.slices[cls]
            return ('reg', f, v, lo, bits, mode)
        if cls not in s.L.files:
            raise MeansError(f'no state for register class {cls} (write `state {cls}[N]`)')
        return ('reg', cls, v, 0, 64, 'zext')

    def name_free(s, e):
        k = e[0]
        if k == 'v':
            if e[1] in s.L.regs:
                return s.reg_of(e[1])
            v = s.label(e[1])
            if v is not None:
                return ('k', v)
            if e[1] in s.L.lets:
                return ('k', s.L.lets[e[1]])
            raise MeansError(f'{s.m.where}: unknown name {e[1]} in operand')
        if k == 'un':
            return ('un', e[1], s.name_free(e[2]))
        if k == 'bin':
            return ('bin', e[1], s.name_free(e[2]), s.name_free(e[3]))
        if k == 'call':
            return ('call', e[1], [s.name_free(a) for a in e[2]])
        return e

    def capture(s, ci):
        if ci in s.capx:
            return s.capx[ci]
        _, lo, hi = s.f.caps[ci]
        t = s.f.t
        if hi - lo == 1 and t[lo][0] == 'w' and t[lo][1] in s.L.regs:
            x = s.reg_of(t[lo][1])
        else:
            x = s.name_free(parse_expr(t[lo:hi], s.m.where))
        s.capx[ci] = x
        return x

    def zero_reg(s, r):
        f = s.L.files.get(r[1])
        return f is not None and f[1] is not None and r[2] == f[1]

    def fold(s, e):
        k = e[0]
        if k == 'reg' and s.zero_reg(e):
            return ('k', 0)
        if k == 'un' and e[2][0] == 'k':
            return ('k', unop(e[1], e[2][1]))
        if k == 'bin' and e[2][0] == 'k' and e[3][0] == 'k':
            if e[1] in ('/', '%') and e[3][1] == 0:
                return ('undef',)
            return ('k', binop(e[1], e[2][1], e[3][1]))
        if k == 'call' and e[1] != 'load' and all(a[0] == 'k' for a in e[2]):
            v = call(e[1], [a[1] for a in e[2]])
            return ('undef',) if v is None else ('k', v)
        return e

    def fix(s, e):
        k = e[0]
        if k == 'reg':
            return s.fold(e)
        if k == 'un':
            return s.fold(('un', e[1], s.fix(e[2])))
        if k == 'bin':
            a = s.fix(e[2])
            return s.fold(('bin', e[1], a, s.fix(e[3])))
        if k == 'call':
            return s.fold(('call', e[1], [s.fix(a) for a in e[2]]))
        return e

    def expr(s, e):
        k = e[0]
        if k == 'k':
            return e
        if k == 'v':
            n = e[1]
            if n in s.temps:
                return ('tmp', n)
            ci = s.cap_index(n)
            if ci >= 0:
                return s.capture(ci)
            if n == 'pc':
                return ('pc',)
            if n == 'pc.next':
                return ('pcn',)
            if n in s.L.scalars:
                return ('st', n)
            if n in s.L.regs:
                return s.reg_of(n)
            v = s.label(n)
            if v is not None:
                return ('k', v)
            if n in s.L.lets:
                return ('k', s.L.lets[n])
            raise MeansError(f'{s.m.where}: unknown name {n}')
        if k == 'file':
            return s.fold(s.filereg(e[1], e[2]))
        if k == 'un':
            return s.fold(('un', e[1], s.expr(e[2])))
        if k == 'bin':
            a = s.expr(e[2])
            return s.fold(('bin', e[1], a, s.expr(e[3])))
        if k == 'call':
            f = e[1]
            if f == 'undefined':
                return ('undef',)
            if f == 'idx':
                a = e[2]
                ci = s.cap_index(a[0][1]) if len(a) == 1 and a[0][0] == 'v' else -1
                if ci < 0:
                    raise MeansError(f'{s.m.where}: idx takes a register operand')
                r = s.capture(ci)
                if r[0] != 'reg':
                    raise MeansError(f'{s.m.where}: idx({a[0][1]}): not a register')
                return ('k', r[2])
            if f == 'fexc':
                a = e[2]
                if len(a) != 1 or a[0][0] != 'call' or ieee754.arity(a[0][1]) < 0:
                    raise MeansError(f'{s.m.where}: fexc takes one floating-point operation')
                return s.fold(('call', 'fexc.' + a[0][1], [s.expr(x) for x in a[0][2]]))
            return s.fold(('call', f, [s.expr(x) for x in e[2]]))
        raise MeansError('bad expression')

    def filereg(s, f, ie):
        if f not in s.L.files:
            raise MeansError(f'{s.m.where}: {f}[...]: no state file {f}')
        i = s.fix(s.expr(ie))
        if i[0] != 'k' or i[1] >= s.L.files[f][0]:
            raise MeansError(f'{s.m.where}: {f}[...]: the index must be a constant register number')
        return ('reg', f, i[1], 0, 64, 'zext')

    def wreg(s, r, v):
        if s.zero_reg(r):
            return ('wtmp', '.discard', v)
        return ('wreg', r[1], r[2], r[3], r[4], r[5], v)

    def stmts(s, body, out):
        for st in body:
            k = st[0]
            if k == 'trap':
                out.append(st)
            elif k == 'store':
                out.append(('store', s.fix(s.expr(st[1])), s.fix(s.expr(st[2])), s.fix(s.expr(st[3]))))
            elif k == 'setf':
                r = s.filereg(st[1], st[2])
                out.append(s.wreg(r, s.fix(s.expr(st[3]))))
            elif k == 'if':
                c = s.fix(s.expr(st[1]))
                if c[0] == 'k':
                    s.stmts(st[2] if c[1] else st[3], out)
                else:
                    th, el = [], []
                    s.stmts(st[2], th)
                    s.stmts(st[3], el)
                    out.append(('if', c, th, el))
            else:
                n = st[1]
                v = s.fix(s.expr(st[2]))
                ci = s.cap_index(n)
                if n == 'pc':
                    out.append(('wpc', v))
                elif ci >= 0:
                    r = s.capture(ci)
                    if r[0] != 'reg':
                        raise MeansError(f'{s.m.where}: cannot write operand {n}: it is not a register')
                    out.append(s.wreg(r, v))
                elif n in s.L.scalars:
                    out.append(('wst', n, v))
                elif n in s.L.regs:
                    out.append(s.wreg(s.reg_of(n), v))
                else:
                    if n not in s.temps:
                        if len(s.temps) == 256:
                            raise MeansError('too many temporaries')
                        s.temps.append(n)
                    out.append(('wtmp', n, v))

    def run(s):
        out = []
        s.stmts(s.m.body, out)
        return _ends_at_trap(out)


def _traps(body) -> bool:
    return any(x[0] == 'trap' or (x[0] == 'if' and (_traps(x[2]) or _traps(x[3]))) for x in body)


def _ends_at_trap(b):
    """Nothing runs after a trap: statements after an `if` that traps move into both arms."""
    out = []
    for j, x in enumerate(b):
        if x[0] == 'trap':
            out.append(x)
            return out
        if x[0] == 'if' and j + 1 < len(b) and _traps([x]):
            rest = b[j + 1:]
            out.append(('if', x[1], _ends_at_trap(list(x[2]) + rest), _ends_at_trap(list(x[3]) + rest)))
            return out
        out.append(x)
    return out


# ------------------------------------------------------------------ Python notation (fm_ir_repr)

def _rstr(v: str) -> str:
    q = '"' if "'" in v and '"' not in v else "'"
    return q + ''.join('\\\\' if c == '\\' else '\\' + c if c == q else c for c in v) + q


def _rx(x) -> str:
    k = x[0]
    if k == 'k':
        return f"('k', {x[1]})"
    if k == 'reg':
        return f"('reg', {_rstr(x[1])}, {x[2]}, {x[3]}, {x[4]}, {_rstr(x[5])})"
    if k in ('st', 'tmp', 'v'):
        return f"('{k}', {_rstr(x[1])})"
    if k in ('pc', 'pcn', 'undef'):
        return f"('{k}',)"
    if k == 'file':
        return f"('file', {_rstr(x[1])}, {_rx(x[2])})"
    if k == 'un':
        return f"('un', {_rstr(x[1])}, {_rx(x[2])})"
    if k == 'bin':
        return f"('bin', {_rstr(x[1])}, {_rx(x[2])}, {_rx(x[3])})"
    if k == 'call':
        return f"('call', {_rstr(x[1])}, [{', '.join(_rx(a) for a in x[2])}])"
    return '?'


def _rs(s) -> str:
    k = s[0]
    if k == 'trap':
        return f"('trap', {_rstr(s[1])})"
    if k == 'store':
        return f"('store', {_rx(s[1])}, {_rx(s[2])}, {_rx(s[3])})"
    if k == 'wreg':
        return f"('wreg', {_rstr(s[1])}, {s[2]}, {s[3]}, {s[4]}, {_rstr(s[5])}, {_rx(s[6])})"
    if k in ('wst', 'wtmp', 'set'):
        return f"('{k}', {_rstr(s[1])}, {_rx(s[2])})"
    if k == 'wpc':
        return f"('wpc', {_rx(s[1])})"
    if k == 'setf':
        return f"('setf', {_rstr(s[1])}, {_rx(s[2])}, {_rx(s[3])})"
    if k == 'if':
        return f"('if', {_rx(s[1])}, {ir_repr(s[2])}, {ir_repr(s[3])})"
    return '?'


def ir_repr(body) -> str:
    return '[' + ', '.join(_rs(s) for s in body) + ']'


# ------------------------------------------------------------------ concrete operations (means.c)

def sg(v: int) -> int:
    return v - (1 << 64) if v >> 63 else v


def unop(o: str, a: int) -> int:
    if o == '-':
        return -a & M
    if o == '~':
        return ~a & M
    return int(a == 0)


def binop(o: str, a: int, b: int):
    """None: undefined (a zero divisor)."""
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
    if o in ('/', '%'):
        if not b:
            return None
        x, y = sg(a), sg(b)
        q = abs(x) // abs(y)
        if (x < 0) != (y < 0):
            q = -q
        return q & M if o == '/' else (a - q * b) & M
    if o == '<<':
        return (a << b) & M if b < 64 else 0
    if o == '>>':
        return (sg(a) >> min(b, 63)) & M
    if o == '<':
        return int(sg(a) < sg(b))
    if o == '<=':
        return int(sg(a) <= sg(b))
    if o == '>':
        return int(sg(a) > sg(b))
    if o == '>=':
        return int(sg(a) >= sg(b))
    if o == '==':
        return int(a == b)
    if o == '!=':
        return int(a != b)
    raise MeansError(f'bad operator {o}')


def _decode_bit_masks(N, immr, imms):
    combined = (N << 6) | (~imms & 0x3F)
    if combined == 0:
        return None
    length = combined.bit_length() - 1
    if length < 1:
        return None
    if length > 6:
        raise MeansError(f'decodebitmasks: N {N}')
    levels = (1 << length) - 1
    S, R = imms & levels, immr & levels
    if S == levels:
        return None
    esize = 1 << length
    emask = _ones(esize)
    welem = M if S + 1 >= 64 else (1 << (S + 1)) - 1
    if R:
        welem = ((welem >> R) | (welem << (esize - R))) & emask
    o = 0
    for k in range(0, 64, esize):
        o |= welem << k
    return o & M


def call(f: str, a: list):
    """A builtin on constants (fm_call): the value, None for undefined; MeansError on a bad width or name."""
    if f == 'sext':
        w, x = a
        if w < 1 or w > 64:
            raise MeansError(f'sext width {w}')
        if w < 64:
            x &= (1 << w) - 1
            if x >> (w - 1):
                x = (x - (1 << w)) & M
        return x
    if f == 'zext':
        w = a[0]
        if w > 64:
            raise MeansError(f'zext width {w}')
        return a[1] if w == 64 else a[1] & ((1 << w) - 1)
    if f == 'ult':
        return int(a[0] < a[1])
    if f == 'ule':
        return int(a[0] <= a[1])
    if f == 'lshr':
        return a[0] >> a[1] if a[1] < 64 else 0
    if f in ('udiv', 'urem'):
        if not a[1]:
            return None
        return a[0] // a[1] if f == 'udiv' else a[0] % a[1]
    if f == 'mulhu':
        return (a[0] * a[1]) >> 64
    if f == 'mulh':
        return ((sg(a[0]) * sg(a[1])) >> 64) & M
    if f == 'mulhsu':
        return ((sg(a[0]) * a[1]) >> 64) & M
    if f in ('udiv128', 'urem128', 'sdiv128', 'srem128'):
        num, d = (a[0] << 64) | a[1], a[2]
        if not d:
            return None
        if f[0] == 's':
            n = num - (1 << 128) if a[0] >> 63 else num
            sd = sg(d)
            q = abs(n) // abs(sd)
            r = abs(n) % abs(sd)
            if (n < 0) != (sd < 0):
                q = -q
            if n < 0:
                r = -r
            return (q if f[1] == 'd' else r) & M
        return (num // d if f[1] == 'd' else num % d) & M
    if f == 'clz':
        return 64 - a[0].bit_length()
    if f == 'ctz':
        x = a[0]
        return 64 if not x else (x & -x).bit_length() - 1
    if f == 'cpop':
        return bin(a[0]).count('1')
    if f == 'crc32':
        poly, acc, v, nb = a[0], a[1] & 0xFFFFFFFF, a[2], a[3]
        if nb > 1 << 20:
            raise MeansError(f'crc32: {nb} bytes')
        for k in range(8 * nb):
            acc ^= (v >> k) & 1 if k < 64 else 0
            acc = (acc >> 1) ^ (poly if acc & 1 else 0)
        return acc
    if f == 'fits':
        w, v = a[0], sg(a[1])
        if w == 0:
            raise MeansError('fits width 0')
        if w >= 64:
            return 1
        lim = 1 << (w - 1)
        return int(-lim <= v < lim)
    if f == 'decodebitmasks':
        return _decode_bit_masks(*a)
    if f in ('clmul', 'clmulh', 'clmulr'):
        x = 0
        for i in range(64):
            if (a[1] >> i) & 1:
                x ^= a[0] << i
        return (x if f == 'clmul' else x >> 64 if f == 'clmulh' else x >> 63) & M
    if f.startswith('fexc.'):
        return ieee754.call(f[5:], True, a)
    if ieee754.arity(f) >= 0:
        return ieee754.call(f, False, a)
    raise MeansError(f)
