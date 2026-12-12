"""Fiat engine in pure Python: a port of seed/fiat0.c (SPEC.md sections 1-6, 10.2 and 12).

Layer: port L0 (tokens), L1 (model) and L2 (execution), see docs/PORTS.md.
Invariants: output is byte-identical to build/fiat0 for every input; every value is a
wrapped signed 64-bit integer; no dict or set iteration order reaches output.
The structure mirrors fiat0.c function by function so the two can be read side by side.
File access goes through Ctx.read, so embedders can serve virtual files.
"""
import os

NUM, STR, ID, OP, POS, GRP = range(6)
UNK, INT, BYTES = range(3)
UNKV = (UNK, 0, 0, None, None)          # Val: (st, k, v, bytes, cls)
M64 = (1 << 64) - 1


def w64(x):
    x &= M64
    return x - (1 << 64) if x >> 63 else x


class FiatDie(Exception):
    """A fatal error: fiat0 prints 'fiat: MESSAGE' and exits 1."""


class FiatErrors(Exception):
    """The build finished with diagnostics ('path:line: message' lines)."""
    def __init__(self, lines):
        super().__init__('\n'.join(lines))
        self.lines = lines


def die(w, m):
    raise FiatDie(f'{w[0]}:{w[1]}: {m}' if w and w[0] is not None else m)


class Tok:
    """A token. ID: s is the Sym, n = 1 when a local name was rewritten. OP: s is the operator.
    STR: s is the string (latin-1). GRP: s is a list of tokens. NUM, POS: v."""
    __slots__ = ('k', 'n', 'v', 's')

    def __init__(self, k, s=None, v=0, n=0):
        self.k, self.s, self.v, self.n = k, s, v, n

    def __repr__(self):
        if self.k == ID: return self.s.name
        if self.k == OP: return self.s
        if self.k == STR: return '"%s"' % self.s
        if self.k == GRP: return '(%s)' % ' '.join(map(repr, self.s))
        return ('$%d' if self.k == POS else '%d') % self.v


class Sym:
    __slots__ = ('name', 'val', 'old', 'round', 'rules', 'over', 'rround', 'ghost', 'capd', 'gval', 'glast',
                 'ground', 'gflow', 'floor', 'ubytes', 'has_unit', 'many', 'local', 'special')

    def __init__(self, name):
        self.name = name
        self.many = len(name) > 3 and name.endswith('...')
        self.local = name[0:1] == '.'
        self.special = name in ('known', 'last', 'bytes', 'fits', 'len', 'file', 'arg')   # atom calls these
        self.val = self.old = self.gval = self.glast = UNKV
        self.round = self.rround = self.ghost = self.capd = self.ground = self.gflow = self.floor = self.has_unit = 0
        self.rules = self.over = self.ubytes = None

    def __repr__(self):
        return 'Sym(%s)' % self.name


def many(s):
    return s.many


def is_(t, k, s):
    """t is token kind k spelled s (a word or an operator)."""
    return t.k == k and (t.s == s if k == OP else t.s.name == s)


def sameT(a, b, exclude=None):
    if len(a) != len(b): return False
    for x, y in zip(a, b):
        if x.k != y.k: return False
        k = x.k
        if k == NUM or k == POS:
            if x.v != y.v: return False
        elif k == ID:
            if x.s is not y.s: return False
        elif k == OP:
            if x.s != y.s or x.s == exclude: return False
        elif k == STR:
            if x.s != y.s: return False
        elif not sameT(x.s, y.s, exclude): return False
    return True


def same1(x, y):
    """sameT for one token each, without the slices."""
    k = x.k
    if k != y.k: return False
    if k == ID: return x.s is y.s
    if k == OP or k == STR: return x.s == y.s
    if k == NUM or k == POS: return x.v == y.v
    return sameT(x.s, y.s)


def tokkey(x):
    """A hashable key equal for tokens same1 calls equal, or None for groups."""
    k = x.k
    if k == ID: return x.s
    if k == OP: return ('o', x.s)
    if k == STR: return ('s', x.s)
    if k == NUM or k == POS: return (k, x.v)
    return None


# ------------------------------------------------------------------ model (L1)
class Pat:
    __slots__ = ('lit', 't', 'cap', 'cls')

    def __init__(self, lit, t, cap=None, cls=None):
        self.lit, self.t, self.cap, self.cls = lit, t, cap, cls


class Arm:
    __slots__ = ('guard', 'body')

    def __init__(self):
        self.guard, self.body = [], []


class Rule:
    __slots__ = ('pat', 'arms', 'older', 'over', 'where', 'means')

    def __init__(self, where):
        self.pat, self.arms, self.older, self.over, self.where = [], [], None, 0, where
        self.means = None   # its attached Meaning, for tools; never runs

    @property
    def head(self):
        return self.pat[0].t.s.name


class Meaning:
    """A meaning (SPEC 15): what a statement does, for tools; the engine never runs it.
    pat: the pattern of a standalone meaning, None when attached to its rule.
    lines: the token lines of its body, nested if/else/end included."""
    __slots__ = ('pat', 'lines', 'where')

    def __init__(self, where):
        self.pat, self.lines, self.where = None, [], where


class Decl:
    """A `state` or `slice` declaration (SPEC 15): kind, the tokens after it, where."""
    __slots__ = ('kind', 't', 'where')

    def __init__(self, kind, t, where):
        self.kind, self.t, self.where = kind, t, where


class Not:
    __slots__ = ('has', 'pat')

    def __init__(self):
        self.has, self.pat = None, []


class SLine:
    __slots__ = ('many', 'lo', 'hi', 'nots', 'pat')

    def __init__(self):
        self.many, self.lo, self.hi, self.nots, self.pat = None, 0, 0, [], []


class Shape:
    __slots__ = ('l', 'guard', 'body', 'older', 'where')

    def __init__(self, where):
        self.l, self.guard, self.body, self.older, self.where = [], [], [], None, where


STMT, IF, RULE, SHAPE = range(4)


class Node:
    __slots__ = ('k', 't', 'a', 'b', 'r', 'sh', 'w')

    def __init__(self, k=STMT, t=None, w=None):
        self.k, self.t, self.w = k, t if t is not None else [], w
        self.a, self.b, self.r, self.sh = [], [], None, None


class Cap:
    __slots__ = ('name', 't', 'items', 'next')

    def __init__(self, name, t, nxt, items=None):
        self.name, self.t, self.next, self.items = name, t, nxt, items


def lookup(c, s):
    while c is not None:
        if c.name is s: return c
        c = c.next
    return None


class G:
    __slots__ = ('v', 'last', 'round')

    def __init__(self):
        self.v = self.last = UNKV
        self.round = 0


FAIL = object()


PROGS = {}   # expression shape -> postfix program, or False where the parser must run


def compile_expr(key):
    """The postfix program for an expression of this shape (see World.eval), or False.

    Mirrors World.expr and World.atom exactly. False where they would report an
    error or call a builtin (known, last, bytes, fits, len, file, arg), so that
    every diagnostic still comes from the parser, in the same order.
    Instructions are (op, token index, operator, precedence)."""
    out, n = [], len(key)

    class Bad(Exception): pass

    def atom(i):
        if i >= n: raise Bad
        k = key[i]
        if k == NUM: out.append((1, i, None, 0)); return i + 1
        if k == POS: out.append((3, i, None, 0)); return i + 1
        if k == STR: out.append((6, i, None, 0)); return i + 1
        if k == GRP: out.append((7, i, None, 0)); return i + 1
        if k == 'i': out.append((0, i, None, 0)); return i + 1
        if k == 'G':
            if i + 1 < n and key[i + 1] == '[':
                j = expr(i + 2, 1) + 1   # the parser skips one token after the index, whatever it is
                if j > n: raise Bad
                out.append((4, i, None, 0)); return j
            out.append((0, i, None, 0)); return i + 1
        if k == '(':
            j = expr(i + 1, 1)
            if j >= n or key[j] != ')': raise Bad
            return j + 1
        if k in ('-', '~', '!'):
            j = atom(i + 1); out.append((5, i, k, 0)); return j
        raise Bad   # an unexpected operator, or a builtin

    def expr(i, lv):
        i = atom(i)
        while i < n:
            o = key[i]
            p = PREC.get(o, 0) if isinstance(o, str) and o not in ('i', 'G', 'S') else 0
            if not p or p < lv: break
            i = expr(i + 1, p + 1)
            out.append((2, None, o, p))
        return i

    try:
        if expr(0, 1) != n: return False
    except Bad:
        return False
    return out


def _prec(s):
    """Binary precedence of operator s, 0 if it is not one."""
    c = s[0]; two = len(s) > 1
    if c == '=': return 1 if two and s[1] == '=' else 0
    if c == '!': return 1 if two else 0
    if c in '<>': return 5 if two and s[1] != '=' else 1
    return {'|': 2, '^': 3, '&': 4, '+': 6, '-': 6, '*': 7, '/': 7, '%': 7}.get(c, 0)


TWO = ('=>', '<<', '>>', '==', '!=', '<=', '>=')
ONE = set('-+*/%&|^~!<>=()[],:$@#{}?\x00')
IDC = set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.')
HEX = {c: int(c, 16) for c in '0123456789abcdefABCDEF'}
PREC = {o: _prec(o) for o in (*TWO, *ONE)}


class Ctx:
    """What a world shares with the units it loads: arguments, source overlays and the file device."""
    def __init__(self, read=None):
        self.args = []
        self.src_overs = []
        self.loading_overlay = 0
        self.read = read or read_file


def read_file(path):
    try:
        with open(path, 'rb') as f:
            return f.read().decode('latin-1')
    except OSError:
        return None


class World:
    def __init__(self, ctx):
        self.ctx = ctx
        self.tab = {}
        self.L = []
        self.files = {}
        self.out = bytearray()
        self.errs = []
        self.at = (None, 0)
        self.round = self.changed = self.moved = self.ndecreed = self.flow = self.last_ndecreed = 0
        self.pos = self.org = self.has_org = 0
        self.shapes = self.overshapes = None
        self.lc = None
        self.plans = {}    # id(token list) -> (list, positions inst may change)
        self.extras = []   # state, slice and standalone or unattached meanings, in load order
        self.meant = {}    # id(rule header line) -> (line, attached Meaning)
        self.wix = {}   # shape candidates by chain heads and first token, per round
        self.scope = self.sy('')
        self.cell = self.count = 0
        self.dyn = ''
        self.under = None
        self.gtab = {}

    def sy(self, name):
        s = self.tab.get(name)
        if s is None:
            s = self.tab[name] = Sym(name)
        return s

    def err(self, m):
        self.errs.append(f'{self.at[0]}:{self.at[1]}: {m}')

    # ------------------------------------------------------------------ source (L0)
    def lex(self, s, w):
        o, i, e = [], 0, len(s)
        while i < e:
            c = s[i]
            if c in ' \t\r': i += 1; continue
            if c == ';': break
            if '0' <= c <= '9':
                base, d = 10, i
                if c == '0' and i + 2 < e and s[i + 1] in 'xX' and (s[i + 2] in HEX or s[i + 2] == '_'): base, d = 16, i + 2
                elif c == '0' and i + 2 < e and s[i + 1] in 'bB' and s[i + 2] in '01_': base, d = 2, i + 2
                v = 0
                while d < e and (s[d] == '_' or HEX.get(s[d], 99) < base):
                    if s[d] != '_': v = (v * base + HEX[s[d]]) & M64
                    d += 1
                o.append(Tok(NUM, v=w64(v))); i = d
            elif c in IDC:
                b = i
                while i < e and s[i] in IDC: i += 1
                o.append(Tok(ID, self.sy(s[b:i])))
            elif c == '"':
                j = s.find('"', i + 1)
                if j < 0: die(w, "bad character '\"'")
                o.append(Tok(STR, s[i + 1:j], n=j - i - 1)); i = j + 1
            elif c == "'" and i + 2 < e and s[i + 1] != "'" and s[i + 2] == "'":
                o.append(Tok(NUM, v=ord(s[i + 1]))); i += 3
            else:
                ln = 2 if i + 1 < e and s[i:i + 2] in TWO else 1 if c in ONE else 0
                if not ln: die(w, 'bad character')
                o.append(Tok(OP, s[i:i + ln])); i += ln
        return o

    def resolve(self, base, rel):
        sl = base.rfind('/') if base else -1
        return rel if rel.startswith('/') or sl < 0 else base[:sl + 1] + rel

    def load(self, path, depth):
        d = self.ctx.read(path)
        if d is None: die(None, f'cannot read {path}')
        if depth > 64: die((path, 1), 'include cycle')
        self.sy(path)
        md = line = 0
        # Meanings (SPEC 15) never run, but are kept for tools: last is the rule
        # header line an attached meaning would follow, rd the depth of its block.
        last, rd, m = None, 0, None
        for raw in d.split('\n'):
            line += 1
            w = (path, line)
            t = self.lex(raw, w)
            if not t: continue
            h = t[0].s.name if t[0].k == ID else ''
            if md:
                md += is_(t[0], ID, 'if') - is_(t[0], ID, 'end')
                if md: m.lines.append(t)
                continue
            if h in ('means', 'state', 'slice') and not (len(t) == 2 and is_(t[1], OP, ':')):
                md = int(h == 'means' and (len(t) == 1 or is_(t[-1], OP, '=>')))
                if h != 'means':
                    self.extras.append(Decl(h, t[1:], w)); continue
                m = Meaning(w)
                a = next((i for i, x in enumerate(t) if is_(x, OP, '=>')), -1)
                if a >= 0:
                    # fiat0 skips meanings unread, so a malformed pattern is no error: drop it
                    if a > 1 and t[1].k == ID:
                        m.pat = self.pattern(t[1:a], w)
                        self.extras.append(m)
                    if a + 1 < len(t): m.lines.append(t[a + 1:])
                else:
                    if len(t) > 1: m.lines.append(t[1:])
                    if last is not None and id(last) not in self.meant: self.meant[id(last)] = (last, m)
                    else: self.extras.append(m)   # follows no rule, or a rule that has one
                last = None
                continue
            if is_(t[0], OP, '@'):
                if len(t) < 2 or t[1].k != ID: die(w, 'an annotation is @word ...')
                continue
            if rd:
                if h == 'if' or (h == 'rule' and not any(is_(x, OP, '=>') for x in t)): rd += 1
                elif h == 'end': rd -= 1
            elif h == 'rule' and len(t) > 1:
                last = (t, w); rd = int(not any(is_(x, OP, '=>') for x in t))
            else: last = None
            if h == 'include':
                if len(t) != 2 or t[1].k != STR: die(w, 'include "path"')
                self.load(self.resolve(path, t[1].s), depth + 1); continue
            if h == 'use' and len(t) >= 2 and t[1].k == STR:
                if len(t) != 4 or not is_(t[2], ID, 'as') or t[3].k != ID: die(w, 'use "path" as NAME')
                self.load_unit(self.resolve(path, t[1].s), t[3].s, depth + 1, w); continue
            self.L.append(last if last is not None and last[0] is t else (t, w))
        if md: die((path, line), 'means without end')

    # ------------------------------------------------------------------ blocks (L1)
    def add(self, v, n):
        t = n.t
        if n.k == STMT and len(t) > 1 and is_(t[0], ID, 'ghost') and t[1].k == ID and not t[1].s.capd: t[1].s.ghost = 1
        v.append(n)
        return n

    def pattern(self, t, w):
        if not t or t[0].k != ID: die(w, 'a rule begins with a word')
        p, i = [Pat(1, t[0])], 1
        while i < len(t):
            x = t[i]
            if x.k == ID:
                q = Pat(0, x, x.s)
                if i + 2 < len(t) and is_(t[i + 1], OP, ':') and t[i + 2].k == ID: q.cls = t[i + 2].s; i += 2
                p.append(q)
            elif x.k == STR: p.append(Pat(1, Tok(ID, self.sy(x.s))))
            else: p.append(Pat(1, x))
            i += 1
        return p

    @staticmethod
    def capmark(p, mny, on):
        for q in p:
            if not q.lit: q.cap.capd = on
        if mny: mny.capd = on

    def at_end(self, p):
        return p < len(self.L) and len(self.L[p][0]) == 1 and is_(self.L[p][0][0], ID, 'end')

    def begins(self, p, k, s):
        return p < len(self.L) and is_(self.L[p][0][0], k, s)

    def parse(self, out, p, inner):
        L = self.L
        while p < len(L):
            t, w = L[p]
            h = t[0]
            if inner and (is_(h, ID, 'end') or is_(h, ID, 'else') or is_(h, OP, '|')): return p
            if not inner and not self.ctx.loading_overlay and is_(h, ID, 'with'):
                if len(t) != 2 or t[1].k != STR: die(w, 'with "path"')
                self.ctx.src_overs.append(self.resolve(w[0], t[1].s)); p += 1; continue
            if is_(h, ID, 'if'):
                n = Node(IF, t[1:], w)
                p = self.parse(n.a, p + 1, 1)
                if self.begins(p, ID, 'else'): p = self.parse(n.b, p + 1, 1)
                if not self.at_end(p): die(w, 'block has no end')
                p += 1; self.add(out, n)
            elif is_(h, ID, 'rule'):
                a = next((i for i, x in enumerate(t) if is_(x, OP, '=>')), -1)
                if len(t) == 1:
                    p = self.parse_shape(out, p, w); continue
                n = Node(RULE, w=w); r = n.r = Rule(w)
                mt = self.meant.get(id(L[p]))
                if mt is not None and mt[0] is L[p]: r.means = mt[1]
                if a >= 0:
                    r.pat = self.pattern(t[1:a], w); m = Arm(); r.arms.append(m); self.capmark(r.pat, None, 1)
                    self.add(m.body, Node(STMT, t[a + 1:], w)); p += 1
                else:
                    r.pat = self.pattern(t[1:], w); p += 1; self.capmark(r.pat, None, 1)
                    if not self.begins(p, OP, '|'):
                        m = Arm(); r.arms.append(m); p = self.parse(m.body, p, 1)
                    else:
                        while self.begins(p, OP, '|'):
                            m = Arm(); r.arms.append(m); x, xw = L[p]
                            b = next((i for i, y in enumerate(x) if is_(y, OP, '=>')), -1)
                            if b >= 0:
                                m.guard = x[1:b]; self.add(m.body, Node(STMT, x[b + 1:], xw)); p += 1
                            else:
                                m.guard = x[1:]; p = self.parse(m.body, p + 1, 1)
                    if not self.at_end(p): die(w, 'block has no end')
                    p += 1
                self.capmark(r.pat, None, 0); self.add(out, n)
            elif is_(h, ID, 'end') or is_(h, ID, 'else'):
                die(w, 'stray end' if h.s.name == 'end' else 'stray else')
            else:
                self.add(out, Node(STMT, t, w)); p += 1
        return p

    def parse_shape(self, out, p, w):
        L = self.L
        q = p + 1
        while q < len(L) and not self.begins(q, OP, '=>'): q += 1
        if q == len(L): die(w, 'shape has no =>')
        s = Shape(w)
        for i in range(p + 1, q):
            x, xw = L[i]
            pv = s.l[-1] if s.l else None
            l = SLine()
            if x[0].k == ID and many(x[0].s):
                l.many, l.hi = x[0].s, -1
                if len(x) == 4 and x[1].k == NUM and is_(x[2], OP, ',') and x[3].k == NUM and 0 <= x[1].v <= x[3].v:
                    l.lo, l.hi = x[1].v, min(x[3].v, 1 << 24)
                elif len(x) != 1: die(xw, 'a gap is NAME... MIN, MAX')
            elif is_(x[0], OP, '!'):
                if not pv or not pv.many or pv.hi < 0: die(xw, '! follows a gap')
                nq = Not(); pv.nots.insert(0, nq)
                if len(x) == 3 and is_(x[1], ID, 'has') and x[2].k == ID: nq.has = x[2].s
                elif len(x) == 3 and x[1].k == ID and is_(x[2], OP, ':'): nq.pat = [Pat(0, x[1], x[1].s), Pat(1, x[2])]
                else: nq.pat = self.pattern(x[1:], xw)
                continue
            elif len(x) == 2 and x[0].k == ID and is_(x[1], OP, ':'): l.pat = [Pat(0, x[0], x[0].s), Pat(1, x[1])]
            else: l.pat = self.pattern(x, xw)
            if pv and l.many and pv.many: die(xw, 'two open runs in a row')
            s.l.append(l)
        if not s.l or s.l[0].many or s.l[-1].many: die(w, 'a shape begins and ends with a statement')
        g = L[q][0]
        if len(g) > 1:
            if not is_(g[1], ID, 'if'): die(w, 'expected => or => if E')
            s.guard = g[2:]
        for l in s.l: self.capmark(l.pat, l.many, 1)
        p = self.parse(s.body, q + 1, 1)
        if not self.at_end(p): die(w, 'block has no end')
        for l in s.l: self.capmark(l.pat, l.many, 0)
        n = Node(SHAPE, w=w); n.sh = s; self.add(out, n)
        return p + 1

    # ------------------------------------------------------------------ the world
    def sub(self, p, n):
        r = f'{p}.{n}'
        if len(r) >= 4096: die(self.at, 'rules nest too deep')
        return r

    def decree(self, s, v, k, cls):
        n = (INT, k, v, None, cls)
        if s.round == self.round:
            self.err(f'{s.name} decreed twice'); s.val = n; return
        s.old = s.val if s.round == self.round - 1 else UNKV
        s.val, s.round = n, self.round
        self.ndecreed += 1

    def cellof(self, s, i):
        g = self.gtab.get((s, i))
        if g is None: g = self.gtab[(s, i)] = G()
        return g

    def greg(self, s):
        return s.gval if s.ground == self.round and s.gflow == self.flow else UNKV

    def gmem(self, s, i):
        g = self.cellof(s, i)
        return g.v if g.round == self.round else UNKV

    def name(self, s):
        if s.ghost: return self.greg(s)
        return s.val if s.round and s.round >= self.round - 1 else UNKV

    # ------------------------------------------------------------------ expressions
    def eval(self, t):
        if len(t) == 1:   # most expressions are one token: skip the parser
            q = t[0]; k = q.k
            if k == NUM: return (INT, 0, q.v, None, None)
            if k == POS: return (INT, 1, q.v, None, None)
            if k == ID:
                a = self.name(q.s)
                return a if a[4] is None else a[:4] + (None,)
        # Expressions repeat in shape with different operands: run a compiled
        # postfix program for the shape (see compile_expr), else parse.
        key = []
        for q in t:
            k = q.k
            if k == OP: key.append(q.s)
            elif k == ID: key.append('S' if q.s.special else 'G' if q.s.ghost else 'i')
            else: key.append(k)
        key = tuple(key)
        prog = PROGS.get(key)
        if prog is None: prog = PROGS[key] = compile_expr(key)
        if prog: return self.run_prog(prog, t)
        x = [t, 0]
        v = self.expr(x, 1)
        if x[1] != len(t): self.err('trailing tokens')
        return v

    @staticmethod
    def prec(t):
        return PREC.get(t.s, 0) if t.k == OP else 0

    @staticmethod
    def peek(x, op):
        t = x[0]
        return x[1] < len(t) and t[x[1]].k == OP and t[x[1]].s == op

    def close(self, x, op):
        if not self.peek(x, op): self.err(f'missing {op}')
        x[1] += 1

    def atom(self, x):
        toks = x[0]
        if x[1] >= len(toks):
            self.err('expression ends early'); return UNKV
        t = toks[x[1]]; x[1] += 1
        k = t.k
        if k == NUM: return (INT, 0, t.v, None, None)
        if k == STR: return (BYTES, 0, t.n, t.s, None)
        if k == POS: return (INT, 1, t.v, None, None)
        if k == GRP: return self.eval(t.s)
        if k == OP:
            if t.s == '(':
                a = self.expr(x, 1); self.close(x, ')'); return a
            if t.s in ('-', '~', '!'):
                a = self.atom(x)
                if a[0] != INT: return UNKV
                v = a[2]
                return (INT, 0, w64(-v) if t.s == '-' else ~v if t.s == '~' else int(not v), None, None)
            self.err(f'unexpected {t.s}'); return UNKV
        s = t.s; nm = s.name
        if nm in ('known', 'last') and self.peek(x, '('):
            x[1] += 1
            q = toks[x[1]] if x[1] < len(toks) else t
            x[1] += 1
            known = nm == 'known'
            if q.k != ID or not q.s.ghost:
                while x[1] < len(toks) and not self.peek(x, ')'): x[1] += 1
                x[1] += 1
                return (INT, 0, 0, None, None) if known else UNKV
            if self.peek(x, '['):
                x[1] += 1; i = self.expr(x, 1); x[1] += 2
                if i[0] != INT: return (INT, 0, 0, None, None) if known else UNKV
                a = self.gmem(q.s, i[2]) if known else self.cellof(q.s, i[2]).last
            else:
                x[1] += 1
                a = self.greg(q.s) if known else q.s.glast
            if known: return (INT, 0, int(a[0] != UNK), None, None)
            return a[:4] + (None,)
        if nm == 'bytes' and self.peek(x, '('):
            x[1] += 1
            q = toks[x[1]] if x[1] < len(toks) else t
            x[1] += 1; self.close(x, ')')
            if q.k != ID or not q.s.has_unit: return UNKV
            return (BYTES, 0, len(q.s.ubytes), q.s.ubytes, None)
        if nm in ('fits', 'len', 'file', 'arg') and self.peek(x, '('):
            x[1] += 1; a = self.expr(x, 1); b = UNKV
            if self.peek(x, ','):
                x[1] += 1; b = self.expr(x, 1)
            self.close(x, ')')
            if nm == 'fits':
                if a[0] != INT or b[0] != INT: return UNKV
                n, v = a[2], b[2]
                return (INT, 0, int(n >= 64 or (n > 0 and -(1 << (n - 1)) <= v < (1 << (n - 1)))), None, None)
            if nm == 'len': return (INT, 0, a[2], None, None) if a[0] == BYTES else UNKV
            if nm == 'arg':
                if a[0] != INT: return UNKV
                args = self.ctx.args
                r = args[a[2]] if 0 <= a[2] < len(args) else ''
                return (BYTES, 0, len(r), r, None)
            if a[0] != BYTES: return UNKV
            fn = a[3]
            self.sy(fn)
            if fn not in self.files: self.files[fn] = self.ctx.read(fn)
            f = self.files[fn]
            if f is None:
                self.err(f'cannot read {fn}'); return UNKV
            return (BYTES, 0, len(f), f, None)
        if s.ghost and self.peek(x, '['):
            x[1] += 1; i = self.expr(x, 1); x[1] += 1
            a = self.gmem(s, i[2]) if i[0] == INT else UNKV
        else:
            a = self.name(s)
        return a if a[4] is None else a[:4] + (None,)

    def run_prog(self, prog, t):
        st = []; push = st.append; pop = st.pop
        for op, i, o, pr in prog:
            if op == 0:   # a leaf name
                a = self.name(t[i].s)
                push(a if a[4] is None else a[:4] + (None,))
            elif op == 1: push((INT, 0, t[i].v, None, None))
            elif op == 2:
                b = pop(); push(self.binary(o, pr, pop(), b))
            elif op == 3: push((INT, 1, t[i].v, None, None))
            elif op == 4:   # ghost memory, index on the stack
                x = pop(); a = self.gmem(t[i].s, x[2]) if x[0] == INT else UNKV
                push(a if a[4] is None else a[:4] + (None,))
            elif op == 5:
                a = pop()
                if a[0] != INT: push(UNKV)
                else:
                    v = a[2]
                    push((INT, 0, w64(-v) if o == '-' else ~v if o == '~' else int(not v), None, None))
            elif op == 6: q = t[i]; push((BYTES, 0, q.n, q.s, None))
            else: push(self.eval(t[i].s))
        return st[0]

    def binary(self, op, pr, a, b):
        if a[0] != INT or b[0] != INT: return UNKV
        x, y = a[2], b[2]; c = op[0]
        if c == '+' and a[1] + b[1] <= 1: return (INT, a[1] + b[1], w64(x + y), None, None)
        if c == '-' and a[1] >= b[1]: return (INT, a[1] - b[1], w64(x - y), None, None)
        if pr == 1:
            two = len(op) > 1
            r = x == y if c == '=' else x != y if c == '!' else (x <= y if two else x < y) if c == '<' else (x >= y if two else x > y)
            return (INT, 0, int(r), None, None)
        if pr == 2: return (INT, 0, x | y, None, None)
        if pr == 3: return (INT, 0, x ^ y, None, None)
        if pr == 4: return (INT, 0, x & y, None, None)
        if pr == 5:
            if y < 0 or y > 63:
                self.err('shift out of range'); return UNKV
            return (INT, 0, w64(x << y) if c == '<' else x >> y, None, None)
        if pr == 6: return (INT, 0, w64(x + y if c == '+' else x - y), None, None)
        if c == '*': return (INT, 0, w64(x * y), None, None)
        if not y:
            self.err('division by zero'); return UNKV
        if y == -1: return (INT, 0, w64(-x) if c == '/' else 0, None, None)
        q = abs(x) // abs(y)
        if (x < 0) != (y < 0): q = -q
        return (INT, 0, q if c == '/' else x - q * y, None, None)

    def expr(self, x, lv):
        toks = x[0]; i = x[1]; n = len(toks)
        # simple atoms inline; anything else goes through atom, in the same order
        q = toks[i] if i < n else None
        if q is None: a = self.atom(x)
        elif q.k == NUM: a = (INT, 0, q.v, None, None); x[1] = i = i + 1
        elif q.k == POS: a = (INT, 1, q.v, None, None); x[1] = i = i + 1
        elif q.k == ID and not q.s.special and not q.s.ghost:
            a = self.name(q.s); x[1] = i = i + 1
            if a[4] is not None: a = a[:4] + (None,)
        else: a = self.atom(x)
        while x[1] < n:
            t = toks[x[1]]
            if t.k != OP: break
            p = PREC.get(t.s, 0)
            if not p or p < lv: break
            x[1] += 1
            b = self.expr(x, p + 1)
            a = self.binary(t.s, p, a, b)
        return a

    @staticmethod
    def item(t, i):
        """One comma-separated item from index i: (tokens, index past the comma)."""
        a, d, n = i, 0, len(t)
        while i < n:
            x = t[i]
            if x.k == OP:
                if x.s == '(' or x.s == '[': d += 1
                elif x.s == ')' or x.s == ']': d -= 1
                elif x.s == ',' and not d: break
            i += 1
        return t[a:i], i + 1

    # ------------------------------------------------------------------ patterns
    def match(self, p, pi, t, ti, caps):
        """Match pattern p[pi:] against tokens t[ti:]; the captures, or FAIL."""
        np, nt = len(p) - pi, len(t) - ti
        if not np: return caps if not nt else FAIL
        if not nt: return FAIL
        q = p[pi]
        if q.lit:
            if not same1(t[ti], q.t): return FAIL
            return self.match(p, pi + 1, t, ti + 1, caps)
        if q.cls is not None:
            x = t[ti]
            if x.k != ID: return FAIL
            v = self.name(x.s)
            if v[0] == UNK or v[4] is not q.cls: return FAIL
            return self.match(p, pi + 1, t, ti + 1, Cap(q.cap, t[ti:ti + 1], caps))
        d = 0
        for e in range(ti, len(t)):
            x = t[e]
            if x.k == OP:
                s = x.s
                if s == '(' or s == '[': d += 1
                elif s == ')' or s == ']':
                    if not d: return FAIL
                    d -= 1
                elif s == ',' and not d: return FAIL
            if not d:
                r = self.match(p, pi + 1, t, e + 1, Cap(q.cap, t[ti:e + 1], caps))
                if r is not FAIL: return r
        return FAIL

    def inst(self, t, caps, hasd, d, path):
        """A statement with its captures, $ and .locals put in."""
        e = self.plans.get(id(t))
        if e is None or e[0] is not t:   # the entry holds t, so its id is not reused
            e = self.plans[id(t)] = (t, [i for i, x in enumerate(t) if x.k == ID or (x.k == OP and x.s == '$')])
        o, extra = t[:], False   # only names and $ can change: copy the rest at once
        for i in e[1]:
            x = t[i]
            if x.k == ID:
                s = x.s
                c = caps
                while c is not None and c.name is not s: c = c.next
                if c is not None and c.items is None and not s.many:
                    if len(c.t) == 1: o[i] = c.t[0]
                    else: o[i] = Tok(GRP, c.t, n=len(c.t)); extra = True
                elif s.local:
                    nm = f'~{self.cell}{path}{s.name}' if path else self.scope.name + s.name
                    o[i] = Tok(ID, self.sy(nm), n=1)
            elif hasd:
                o[i] = Tok(POS, v=d)
        if not extra: return o
        r, n = [], len(o)
        for i, x in enumerate(o):
            if x.k == GRP and (i < 2 or edge(o[i - 1])) and (i + 1 == n or edge(o[i + 1])): r.extend(x.s)
            else: r.append(x)
        return r

    # ------------------------------------------------------------------ execution
    def seq(self, v, caps, d, path, depth):
        self.run([(n, caps, 1, d, path) for n in v], depth)

    def line(self, it):
        n = it[0]
        if n.k != STMT: return None
        lc = self.lc
        if lc is None: return self.inst(n.t, it[1], it[2], it[3], it[4])
        r = lc.get(id(it))
        if r is None:
            r = lc[id(it)] = self.inst(n.t, it[1], it[2], it[3], it[4])
        return r

    def hit(self, l, t, c):
        return self.match(l.pat, 0, t, 0, c) if t else FAIL

    def agree(self, caps, m, exclude):
        while m is not None:
            h = lookup(caps, m.name)
            if h is not None and (h.items is not None or not sameT(h.t, m.t, exclude)): return False
            m = m.next
        return True

    def mentions(self, t, w):
        nw = len(w)
        for i, x in enumerate(t):
            if x.k == GRP and self.mentions(x.s, w): return True
            if i + nw <= len(t) and sameT(t[i:i + nw], w): return True
            if nw == 1 and x.k == ID and w[0].k == ID:
                a, b = self.name(x.s), self.name(w[0].s)
                if a[0] == INT and b[0] == INT and a[4] is not None and a[4] is b[4] and a[2] == b[2]: return True
        return False

    def allowed(self, s, caps):
        for l in s.l:
            r = lookup(caps, l.many) if l.nots else None
            if r is None: continue
            for it in r.items:
                t = self.line(it)
                for q in l.nots:
                    if q.has is not None:
                        c = lookup(caps, q.has)
                        if c is not None and c.items is None and t and self.mentions(t, c.t): return False
                    elif t:
                        m = self.match(q.pat, 0, t, 0, None)
                        if m is not FAIL and self.agree(caps, m, None): return False
        if not s.guard: return True
        v = self.eval(self.inst(s.guard, caps, 1, self.pos, ''))
        return v[0] == INT and v[2] != 0

    def fit(self, s, k, it, i, caps):
        """Match shape s from line k against items it[i:]: (captures, index past the items used), or None."""
        n = len(it)
        if k == len(s.l): return (caps, i) if self.allowed(s, caps) else None
        l = s.l[k]
        if l.many is None:
            if i >= n: return None
            m = self.hit(l, self.line(it[i]), None)
            if m is FAIL or not self.agree(caps, m, '$'): return None
            while m is not None:
                if lookup(caps, m.name) is None: caps = Cap(m.name, m.t, caps)
                m = m.next
            return self.fit(s, k + 1, it, i + 1, caps)
        if l.hi >= 0:
            j = i
            while j < n and j <= i + l.hi:
                if j > i and it[j - 1][0].k != STMT: return None
                if j - i >= l.lo:
                    r = self.fit(s, k + 1, it, j, Cap(l.many, [], caps, it[i:j]))
                    if r: return r
                j += 1
            return None
        d = 0
        for j in range(i, n):
            t = self.line(it[j])
            if self.hit(s.l[k + 1], t, None) is not FAIL:
                if d: d -= 1
                else:
                    r = self.fit(s, k + 1, it, j, Cap(l.many, [], caps, it[i:j]))
                    if r: return r
            elif self.hit(s.l[0], t, None) is not FAIL: d += 1
        return None

    def candidates(self, x0):
        """The shapes that can fit a statement starting with token x0, oldest last.

        A shape whose first line starts with a literal word cannot fit a statement
        that does not start with it. Shapes are declared only at top level, so the
        chain is fixed by its heads within a round; the index is per round."""
        heads = (self.overshapes, self.shapes)
        ix = self.wix.get(heads)
        if ix is None: ix = self.wix[heads] = {}
        k = tokkey(x0)
        r = ix.get(k) if k is not None else None
        if r is None:
            r, s = [], self.overshapes or self.shapes
            while s is not None:
                l0 = s.l[0]
                if not (l0.many is None and l0.pat and l0.pat[0].lit and not same1(x0, l0.pat[0].t)): r.append(s)
                s = s.older
            if k is not None: ix[k] = r
        return r

    def window(self, it, b):
        """The shape fitting items it[b:]: (shape, captures, items used), or None.

        Leaves self.t0, the instantiated it[b], for exec to reuse when no shape fits."""
        self.t0 = None
        if b >= len(it) or (self.overshapes is None and self.shapes is None): return None
        x = it[b]; n = x[0]
        if n.k != STMT: return None
        t0 = self.t0 = self.inst(n.t, x[1], x[2], x[3], x[4])
        if not t0: return None
        cs = self.candidates(t0[0])
        if not cs: return None
        was, self.lc = self.lc, {id(x): t0}   # instantiated lines, by item, while nothing runs
        try:
            for s in cs:
                r = self.fit(s, 0, it, b, None)
                if r: return s, r[0], r[1] - b
            return None
        finally:
            self.lc = was

    def apply_shape(self, w, depth):
        if depth > 256: die(self.at, 'rules nest too deep')
        was, me = self.dyn, self.sub(self.dyn, self.count)
        self.count += 1; save = self.count
        self.count, self.dyn = 0, me
        self.seq(w[0].body, w[1], self.pos, me, depth + 1)
        self.count, self.dyn = save, was

    def run(self, it, depth):
        i = 0
        while i < len(it):
            x, caps = it[i][0], it[i][1]
            if x.k == STMT and len(x.t) == 1 and x.t[0].k == ID and many(x.t[0].s):
                c = lookup(caps, x.t[0].s)
                if c is not None:
                    it = it[:i] + list(c.items or []) + it[i + 1:]; continue
            w = self.window(it, i)
            if w:
                self.apply_shape(w, depth); i += w[2]
            else:
                # with $ given, exec instantiates exactly the line window just did
                self.exec(x, caps, it[i][3] if it[i][2] else self.pos, it[i][4], depth, self.t0 if it[i][2] else None)
                i += 1

    def first(self, h):
        return h.over if h.over else h.rules if h.rround == self.round else None

    def below(self, r, h):
        return r.older if r.older else h.rules if r.over and h.rround == self.round else None

    def apply(self, t, depth, skip):
        h = t[0].s; r = self.first(h)
        if skip is not None:
            while r is not None and r is not skip: r = self.below(r, h)
            r = self.below(r, h) if r is not None else self.first(h)
        me = self.sub(self.dyn, self.count)
        fl = self.sy(f'^{self.cell}{me}')
        f, idx, hits, here = fl.floor, -1, 0, self.pos
        while r is not None:
            caps = self.match(r.pat, 0, t, 0, None)
            if caps is FAIL:
                r = self.below(r, h); continue
            if not hits: self.count += 1
            hits += 1
            for m in r.arms:
                idx += 1
                if idx < f: continue
                if m.guard:
                    v = self.eval(self.inst(m.guard, caps, 1, here, me))
                    if v[0] == INT:
                        if not v[2]: continue
                    else: self.err('guard: unknown value')
                if idx != fl.floor and idx:
                    fl.floor = idx; self.changed = self.moved = 1
                was, save, held = self.dyn, self.count, self.under
                self.count, self.dyn, self.under = 0, self.sub(me, idx), r
                self.seq(m.body, caps, here, self.dyn, depth + 1)
                self.count, self.dyn, self.under = save, was, held
                return
            r = self.below(r, h)
        self.err(f"{'no arm applies' if hits else 'no rule'}: {h.name}")

    def emit(self, v, w):
        self.out += (v & M64).to_bytes(8, 'little')[:w]; self.pos += w

    def set_ghost(self, t):
        i, mem, ix = 2, 0, 0
        n = len(t)
        if n > 2 and is_(t[2], OP, '['):
            j = n
            for q in range(n):
                x = t[q]
                if x.k == OP and x.s == '=': j = q; break
            mem = 1
            v = self.eval(t[3:j - 1] if j - 1 > 3 else [])
            if v[0] != INT:
                self.err('ghost: unknown index'); return
            ix, i = v[2], j
        if i >= n or t[1].k != ID or not is_(t[i], OP, '='):
            self.err('ghost NAME = E, or ghost NAME[E] = E'); return
        s = t[1].s
        if not s.ghost:
            self.err(f'ghost: {s.name} is not a ghost'); return
        e = t[i + 1:]; v = UNKV
        if not (len(e) == 1 and is_(e[0], OP, '?')):
            v = self.eval(e)
            if v[0] == UNK: self.err('ghost: unknown value')
            if v[0] == INT and len(e) == 1 and e[0].k == ID: v = v[:4] + (self.name(e[0].s)[4],)
        if mem:
            g = self.cellof(s, ix); g.v = v; g.round = self.round
        else:
            s.gval, s.ground, s.gflow = v, self.round, self.flow

    def exec(self, n, caps, d, path, depth, pre=None):
        """Run node n. pre: n's statement already instantiated with these captures, d and path."""
        if depth > 256: die(self.at, 'rules nest too deep')
        if n.k == IF:
            v = self.eval(self.inst(n.t, caps, 1, d, path))
            if v[0] != INT:
                self.err('if: condition is unknown'); v = UNKV
            self.seq(n.a if v[2] else n.b, caps, d, path, depth); return
        if n.k != STMT: die(n.w, 'rule inside a block')
        t = pre if pre is not None else self.inst(n.t, caps, 1, d, path)
        if not t or t[0].k != ID:
            self.err('statement begins with a word'); return
        h = t[0].s; hn = h.name; r = t[1:]
        if len(t) == 2 and is_(t[1], OP, ':'):
            self.decree(h, self.pos, 1, None); self.flow += 1
            if not path and not t[0].n: self.scope = h
        elif hn == 'let':
            cls, i = None, 2
            if len(t) > 3 and is_(t[2], OP, ':'):
                cls = t[3].s if t[3].k == ID else None; i = 4
            if i >= len(t) or not is_(t[i], OP, '=') or t[1].k != ID:
                self.err('let NAME [: CLASS] = EXPR'); return
            a = self.eval(t[i + 1:])
            if a[0] == BYTES: self.err('a name holds a number')
            elif a[0] == UNK: self.err('let: unknown value')
            else: self.decree(t[1].s, a[2], a[1], cls)
        elif hn == 'emit':
            e, i = self.item(r, 0)
            x = self.eval(e)
            if x[0] != INT or x[2] not in (1, 2, 4, 8):
                self.err('emit: width is 1, 2, 4 or 8'); return
            x = x[2]
            while i <= len(r):
                e, i = self.item(r, i)
                a = self.eval(e)
                if a[0] == BYTES:
                    for ch in a[3]: self.emit(ord(ch), x)
                else:
                    v = a[2]
                    if a[0] == UNK:
                        self.err('emit: unknown value'); v = 0
                    elif x < 8 and (v < -(1 << (8 * x - 1)) or v >= 1 << (8 * x)):
                        self.err(f'emit: {v} does not fit {x} bytes')
                    self.emit(v, x)
        elif hn == 'fill':
            e, i = self.item(r, 0)
            v = self.eval(e)
            if v[0] != INT or v[2] < 0 or v[2] > 1 << 26:
                self.err('fill: bad count'); v = 0
            else: v = v[2]
            x = 0
            if i <= len(r):
                e, i = self.item(r, i)
                b = self.eval(e)
                if b[0] != INT: self.err('fill: unknown byte')
                else: x = b[2]
            self.pos += v; self.out += bytes([x & 255]) * v
        elif hn == 'org':
            v = self.eval(r)
            if v[0] == INT: self.org, self.has_org = v[2], 1
            else: self.err('org: unknown')
        elif hn == 'assert':
            e, i = self.item(r, 0)
            v = self.eval(e)
            if v[0] != INT: self.err('assert: unknown')
            elif not v[2]: self.err('assert failed')
        elif hn == 'ghost': self.set_ghost(t)
        elif hn == 'next' and len(t) > 1 and self.under is not None and t[1].k == ID: self.apply(r, depth, self.under)
        else: self.apply(t, depth, None)

    # ------------------------------------------------------------------ settling & isolated units
    def settle(self, top, lastover):
        it = [(n, None, 0, 0, '') for n in top]
        quiet = 0
        while True:
            self.round += 1; self.changed = int(self.round == 1); self.moved = self.ndecreed = 0; self.flow += 1
            self.pos = 0; self.out = bytearray(); self.errs = []; self.scope = self.sy(''); self.shapes = None
            self.wix = {}
            if lastover is not None: lastover.older = None
            i = 0
            while i < len(top):
                n = top[i]
                if n.k == RULE:
                    h = n.r.pat[0].t.s
                    n.r.older = h.rules if h.rround == self.round else None
                    h.rules, h.rround = n.r, self.round; i += 1; continue
                if n.k == SHAPE:
                    n.sh.older = self.shapes; self.shapes = n.sh
                    if lastover is not None: lastover.older = self.shapes
                    i += 1; continue
                self.cell, self.count, self.dyn, self.under, self.has_org, self.at = i, 0, '', None, 0, n.w
                w = self.window(it, i)
                if w:
                    self.apply_shape(w, 0); i += w[2]
                else:
                    self.exec(n, None, self.pos, '', 0); i += 1
                if self.has_org: self.pos = self.org
            if self.ndecreed != self.last_ndecreed: self.changed = 1
            self.last_ndecreed = self.ndecreed
            for g in self.gtab.values():
                v = g.v if g.round == self.round else UNKV
                if v != g.last: self.changed = 1
                g.last = v
            for s in self.tab.values():
                if s.round == self.round and s.val != s.old: self.changed = 1
                elif s.ghost:
                    v = self.greg(s)
                    if v != s.glast: self.changed = 1
                    s.glast = v
            if not self.changed: break
            quiet = 0 if self.moved else quiet + 1
            if quiet > 64: die(None, 'counterfeit: these decrees never settle')

    def load_unit(self, path, prefix, depth, w):
        u = World(self.ctx)
        u.load(path, depth)
        top = []
        u.parse(top, 0, 0)
        u.settle(top, None)
        if u.errs: raise FiatErrors(u.errs)
        prefix.ubytes = bytes(u.out).decode('latin-1'); prefix.has_unit = 1
        for name in sorted(u.tab):  # bytewise name order (docs/MODEL.md)
            s = u.tab[name]
            if s.round != u.round or s.val[0] != INT or '.' in name or '~' in name: continue
            ts = [Tok(ID, self.sy('let')), Tok(ID, self.sy(f'{prefix.name}.{name}'))]
            if s.val[4] is not None: ts += [Tok(OP, ':'), Tok(ID, self.sy(s.val[4].name))]
            ts += [Tok(OP, '='), Tok(NUM, v=s.val[2])]
            self.L.append((ts, w))


def edge(t):
    return t.k == OP and t.s in (',', '[', ']')


def assemble(path, args=(), overlays=(), read=None, backend=None):
    """Assemble the file at path. Returns the image as bytes; raises FiatErrors or FiatDie.

    backend: None for this Python engine, or the path of a fiat0-compatible
    executable (build/fiat0, build/fiat) to run instead, much faster; see fiat.backend."""
    if backend is not None:
        if read is not None: raise ValueError('a backend reads files itself: read is not supported')
        from .backend import assemble_with
        return assemble_with(backend, path, args, overlays)
    w, top, over, lastover = parse_program(path, args, overlays, read)
    return run_program(w, top, lastover)


def run_program(w, top, lastover):
    """Settle a loaded program (from parse_program or link_program). The image, or FiatErrors."""
    w.settle(top, lastover)
    if w.errs: raise FiatErrors(w.errs)
    return bytes(w.out)


def parse_program(path, args=(), overlays=(), read=None):
    """Load and parse a program and its overlays without running it.

    Returns (world, top-level nodes, overlay nodes, last overlay shape). Units
    named by `use` are built while loading, as SPEC 10.2 says."""
    ctx = Ctx(read)
    w = World(ctx)
    w.load(path, 0)
    top = []
    w.parse(top, 0, 0)
    ctx.args = list(args)
    ctx.loading_overlay = 1
    over = []
    for p in list(ctx.src_overs) + list(overlays):
        w.L = []; w.load(p, 0); w.parse(over, 0, 0)
    ctx.loading_overlay = 0
    return w, top, over, link_program(w, over)


def link_program(w, over):
    """Put overlay rules and shapes above the program's (SPEC 12). The last overlay shape."""
    for n in over:
        if n.k == RULE:
            h = n.r.pat[0].t.s; n.r.over = 1; n.r.older = h.over; h.over = n.r
        elif n.k == SHAPE:
            n.sh.older = w.overshapes; w.overshapes = n.sh
        else: die(n.w, 'an overlay holds only rules')
    lastover = w.overshapes
    while lastover is not None and lastover.older is not None: lastover = lastover.older
    return lastover
