#!/usr/bin/env python3
"""Instruction meanings (SPEC 15) for the Python checkers: a client of `build/fiatm serve` (tools/fm/serve.c).

Reading libraries, finding and binding meanings, concrete execution and decoding all run in C (tools/fm, issue
#122); this module keeps only what the checkers need in Python, the SMT-LIB2 backend.

  Lib(path, ...)          rules, register classes, state declarations and meanings of a library (includes followed)
  Lib.find(text)          the meaning of a statement as written, with its captures: (Meaning, caps) or None
  Lib.bind(m, caps, ...)  the meaning with captures resolved: a small closed IR (see below)
  Concrete                concrete operations and execution of a bound meaning over a Python machine state
  Machine, Memory         a concrete machine; memory stays in Python (tests fill it and watch its reads and writes)
  Smt                     execute a bound meaning symbolically, giving SMT-LIB2 terms (prover)
  Dis(lib)                decode one statement from bytes (rules run backwards, tools/fm/dis.c); Dis.run decodes,
                          finds and binds a whole run in one request

Bound IR. Expressions: ('k', n) constant, ('reg', file, index, lo, bits, mode) register or slice, ('st', name) scalar
state, ('tmp', name), ('pc',), ('pcn',), ('bin', op, a, b), ('un', op, a), ('call', f, [args]), ('undef',).
Statements: ('wreg', file, index, lo, bits, mode, e), ('wst', name, e), ('wtmp', name, e), ('wpc', e),
('store', n, a, v), ('if', c, then, else), ('trap', why). Unbound meaning bodies (Meaning.body) also have ('v', name),
('file', name, e), ('set', name, e) and ('setf', file, e, v).

Semantics (SPEC 15.3): values are 64-bit and wrap. Comparisons and `>>` are signed. A shift by 64 or more gives 0
(`>>`: the sign). `/` and `%` truncate; a zero divisor gives `undefined`. Statements run in order and a read sees
earlier writes. `pc` reads as the address of the statement; writing it branches, otherwise execution continues after
the bytes the statement emitted, `pc.next`.

The server is built by `make build/fiatm` and started once per library set; it is found beside the repository's
build/ (FIATM in the environment overrides).
usage: means.py LIB.fi [STATEMENT]   list meanings, or show the bound meaning of one statement"""
import ast, os, re, subprocess, sys

M = (1 << 64) - 1
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIATM = os.environ.get('FIATM') or os.path.join(ROOT, 'build', 'fiatm')


_NUMBER = re.compile(r'(?<![\w.])-?\d+')
_BUILDERS = {}


def _literal(text):
    """ast.literal_eval of a bound IR as fiatm prints it, faster: IRs that differ only in their numbers share one
    compiled builder, which makes fresh tuples and lists from the numbers (an IR is far more often new than its
    shape). The first IR of each shape also goes through literal_eval, and the builder must give the same, or the
    shape keeps going through literal_eval: a digit run taken from inside a quoted name (`'int 3'`) shows there, as
    the builder keeps quoted text as it is."""
    shape = _NUMBER.sub('\x01', text)
    build = _BUILDERS.get(shape)
    if build is None:
        want = ast.literal_eval(text)       # only literals pass
        if shape not in _BUILDERS:
            parts = shape.split('\x01')
            code = parts[0] + ''.join(f'n[{i}]{part}' for i, part in enumerate(parts[1:]))
            try:
                build = eval(compile(f'lambda n: {code}', '<bound IR>', 'eval'), {'__builtins__': {}})
                _BUILDERS[shape] = build if build([int(n) for n in _NUMBER.findall(text)]) == want else None
            except (SyntaxError, IndexError, ValueError):
                _BUILDERS[shape] = None
        return want
    return build([int(n) for n in _NUMBER.findall(text)])


class BindError(KeyError, ValueError):
    """A statement whose meaning cannot be bound (unknown name, bad width, ...)."""

    def __str__(s):
        return str(s.args[0]) if s.args else ''

# ---------------------------------------------------------------- the server


class _Server:
    """One `fiatm serve` process: a line in, a line out (tools/fm/serve.c)."""

    def __init__(s, paths, dis=None):
        if not os.path.exists(FIATM):
            subprocess.run(['make', '-s', '-C', ROOT, 'build/fiatm'], check=True)
        cmd = [FIATM, 'serve'] + (['--dis', dis] if dis else []) + [','.join(paths)]
        s.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1, cwd=ROOT)
        s.desc = []
        for line in s.p.stdout:
            line = line.rstrip('\n')
            if line == 'READY':
                return
            if line.startswith('ERR\t'):
                raise SyntaxError(line[4:])
            s.desc.append(line.split('\t'))
        raise RuntimeError(f'fiatm serve {",".join(paths)} ended early')

    def send(s, line):
        s.p.stdin.write(line + '\n')

    def recv(s):
        r = s.p.stdout.readline()
        if not r:
            raise RuntimeError('fiatm serve ended')
        return r.rstrip('\n').split('\t')

    def ask(s, line):
        s.p.stdin.write(line + '\n')
        s.p.stdin.flush()
        return s.recv()


_SERVERS = {}


def _server(paths, dis=None):
    key = (tuple(os.path.abspath(p) for p in paths), dis and os.path.abspath(dis))
    if key not in _SERVERS:
        _SERVERS[key] = _Server([os.path.abspath(p) for p in paths], key[1])
    return _SERVERS[key]


def _ops():
    """A server for operations that need no library."""
    return _server([os.path.join(ROOT, 'lib', 'lira-means.fi')])

# ---------------------------------------------------------------- tokens (SPEC 2), for messages


def text(toks):
    return ' '.join(str(v) if k == 'n' else f'"{v}"' if k == 's' else v for k, v in toks)

# ---------------------------------------------------------------- libraries


class Meaning:
    def __init__(s, pat, body, where, rule=None):
        s.pat, s.body, s.where, s.rule = pat, body, where, rule
        s.ref = None

    @property
    def head(s):
        return s.pat[0][1][1]


class Rule:
    def __init__(s, toks, where, file, head, helper, pat):
        s.toks, s.where, s.file, s.head, s._helper, s.pat = toks, where, file, head, helper, pat
        s.meaning = None

    @property
    def helper(s):
        """Helper rules (`rv.r`, `x.imm`) are encoders, not instructions: they have no meaning (SPEC 15.1)."""
        return s._helper


class Caps:
    """What find matched: bind resolves it again in C."""

    def __init__(s, stmt, portable):
        s.stmt, s.portable = stmt, portable


_NAME = re.compile(r'[A-Za-z_.][A-Za-z0-9_.]*')


class Lib:
    """Everything tools need from a library: register classes, rules, state, attached and standalone meanings."""

    def __init__(s, *paths, names_from=()):
        if names_from:
            raise NotImplementedError('names_from')
        s.paths = paths
        s.srv = _server(paths)
        s.regs, s.lets, s.rules, s.standalone = {}, {}, [], []
        s.files, s.scalars, s.slices = {}, {}, {}
        lit = ast.literal_eval
        for f in s.srv.desc:
            k = f[0]
            if k == 'FILE':
                s.files[f[1]] = (int(f[2]), None if int(f[3]) < 0 else int(f[3]))
            elif k == 'SCALAR':
                s.scalars[f[1]] = int(f[2])
            elif k == 'SLICE':
                s.slices[f[1]] = (f[2], int(f[3]), int(f[4]), f[5])
            elif k == 'REG':
                s.regs[f[1]] = (f[2], int(f[3]))
            elif k == 'LET':
                s.lets[f[1]] = int(f[2])
            elif k == 'RULE':
                r = Rule(lit(f[7]), f[2], f[3], f[4], f[5] == '1', lit(f[8]))
                if f[6] != '-':
                    r.meaning = Meaning(r.pat, lit(f[9]), f[6], r)
                    r.meaning.ref = ('R', int(f[1]))
                s.rules.append(r)
            elif k == 'STAND':
                m = Meaning(lit(f[3]), lit(f[4]), f[2])
                m.ref = ('S', int(f[1]))
                s.standalone.append(m)
        s.memo = {}

    def meanings(s):
        return [r.meaning for r in s.rules if r.meaning] + s.standalone

    def find(s, stmt, portable=False):
        """Meaning of a statement as written, and its captures. Later rules outrank earlier (SPEC 5).
        portable: the statement is a Lira one; its portable meaning (standalone) comes first, and only
        meanings attached in `lira-*` files count, so a native rule it passes through to is not its own spec."""
        if not isinstance(stmt, str):
            stmt = text(stmt)
        stmt = stmt.replace('\t', ' ').replace('\n', ' ')
        key = ('F', portable, stmt)
        if key not in s.memo:
            r = s.srv.ask(f'F\t{int(portable)}\t{stmt}')
            if r[0] != 'OK':
                s.memo[key] = None
            else:
                m = s.rules[int(r[2])].meaning if r[1] == 'R' else s.standalone[int(r[2])]
                s.memo[key] = (m, Caps(stmt, portable))
        return s.memo[key]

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
        labels: names of the program ('$': the statement's address)."""
        labels = labels or {}
        lab = []
        if '$' in labels:
            lab.append(('$', labels['$'] & M))
        for n in sorted(set(_NAME.findall(caps.stmt))):
            if n in labels and n not in s.regs:
                lab.append((n, labels[n] & M))
        key = ('B', caps.portable, caps.stmt, tuple(lab))
        if key not in s.memo:
            r = s.srv.ask(f'B\t{int(caps.portable)}\t{caps.stmt}\t' + ' '.join(f'{n}={v}' for n, v in lab))
            if r[0] == 'OK':
                s.memo[key] = _literal(r[2])
            else:
                s.memo[key] = BindError(r[1] if len(r) > 1 else f'no meaning: {caps.stmt}')
        v = s.memo[key]
        if isinstance(v, Exception):
            raise v
        return v

# ---------------------------------------------------------------- concrete backend


def sg(v):
    return v - (1 << 64) if v >> 63 else v


class Concrete:
    """Concrete operations, and running a bound meaning, in C (tools/fm/vm.c)."""
    _memo = {}
    _codes = {}

    @staticmethod
    def _op(req):
        memo = Concrete._memo
        if req not in memo:
            r = _ops().ask(req)
            if r[0] == 'OK':
                memo[req] = int(r[1])
            elif r[0] == 'UNDEF':
                memo[req] = None
            else:
                raise ValueError(r[1] if len(r) > 1 else req)
        return memo[req]

    @staticmethod
    def unop(o, a):
        return Concrete._op(f'C\tun:{o}\t{a & M}')

    @staticmethod
    def binop(o, a, b):
        return Concrete._op(f'C\tbin:{o}\t{a & M}\t{b & M}')

    @staticmethod
    def call(f, a):
        return Concrete._op('\t'.join(['C', f] + [str(x & M) for x in a]))

    @staticmethod
    def build(ir, here, size, bits=None, lib=None):
        """A function (R, S, mem, undef) -> (next pc, trap or None) that runs the meaning over a machine state:
        R {file: [values]}, S {name: value}, mem a Memory, undef() the value `undefined` reads as."""
        srv = (lib or Machine.last_lib or _NoLib).srv
        src = repr(list(ir))
        key = (id(srv), src, here & M, size)
        if key not in Concrete._codes:
            n = len(Concrete._codes) + 1
            r = srv.ask(f'MK\t{n}\t{here & M}\t{size}\t{src}')
            if r[0] != 'OK':
                raise ValueError(f'cannot run {src}: {r[1] if len(r) > 1 else r[0]}')
            regs, sts = set(), set()
            _uses(ir, regs, sts)
            Concrete._codes[key] = (n, sorted(regs), sorted(sts))
        n, regs, sts = Concrete._codes[key]

        def run(R, S, mem, undef):
            try:
                u = str(undef() & M)
            except Exception:
                u = 'stop'
            rs = ','.join(f'{f}:{i}={R[f][i] & M}' for f, i in regs if f in R)
            ss = ','.join(f'{x}={S.get(x, 0) & M}' for x in sts)
            srv.send(f'MX\t{n}\t{u}\t{rs}\t{ss}')
            srv.p.stdin.flush()
            while True:
                r = srv.recv()
                if r[0] == 'L':
                    srv.send(str(mem.load(int(r[1]), int(r[2])) & M))
                    srv.p.stdin.flush()
                elif r[0] == 'S':
                    mem.store(int(r[1]), int(r[2]), int(r[3]))
                else:
                    break
            if r[0] == 'FAULT':
                if u == 'stop' and 'undefined' in r[1]:
                    undef()
                raise RuntimeError(r[1])
            if r[0] != 'OK':
                raise RuntimeError(' '.join(r))
            for x in filter(None, r[3].split(',')):
                fi, v = x.rsplit('=', 1)
                f, i = fi.rsplit(':', 1)
                R[f][int(i)] = int(v)
            for x in filter(None, r[4].split(',')):
                k, v = x.rsplit('=', 1)
                S[k] = int(v)
            return int(r[1]), None if r[2] == '-' else r[2]
        return run


class _NoLib:
    srv = None


def _uses(body, regs, sts):
    def ex(x):
        if x[0] == 'reg':
            regs.add((x[1], x[2]))
        elif x[0] == 'st':
            sts.add(x[1])
        elif x[0] == 'un':
            ex(x[2])
        elif x[0] == 'bin':
            ex(x[2]); ex(x[3])
        elif x[0] == 'call':
            for a in x[2]:
                ex(a)
    for st in body:
        k = st[0]
        if k == 'if':
            ex(st[1]); _uses(st[2], regs, sts); _uses(st[3], regs, sts)
        elif k == 'wreg':
            regs.add((st[1], st[2])); ex(st[6])
        elif k == 'wst':
            sts.add(st[1]); ex(st[2])
        elif k in ('wtmp',):
            ex(st[2])
        elif k == 'wpc':
            ex(st[1])
        elif k == 'store':
            ex(st[1]); ex(st[2]); ex(st[3])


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
    last_lib = None

    def __init__(s, lib, fill=None):
        s.lib = lib
        Machine.last_lib = lib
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
        f = Concrete.build(ir, here, size, s.bits, s.lib)
        return f(s.R, s.S, s.mem, undef)

# ---------------------------------------------------------------- decoding


class Dis:
    """Decode statements from bytes: the library's rules run backwards (tools/fm/dis.c)."""

    def __init__(s, lib):
        s.srv = _server([lib], lib)
        s.memo = {}

    def one(s, data, pos, plain=True):
        """(text, size, preferred) for the statement at the start of data, or None. preferred: Fiat would emit
        these bytes for the text (None when plain is false: callers that only need the statement)."""
        data = bytes(data[:64])
        key = (data, pos & M, plain)
        if key not in s.memo:
            r = s.srv.ask(f'D\t{pos & M}\t{data.hex()}\t{int(plain)}')
            s.memo[key] = (r[1], int(r[2]), (r[3] == '1') if plain else None) if r[0] == 'OK' else None
        return s.memo[key]

    def run(s, data, pos):
        """Decode, find and bind each statement of a run in one request (X in tools/fm/serve.c): a list of
        (address, text, size, IR or a BindError, or None for no meaning), as one(data, pos, plain=False),
        Lib.find and Lib.bind with {'$': address} would give for this library. Stops before bytes nothing decodes."""
        r = s.srv.ask(f'X\t{pos & M}\t{bytes(data).hex()}')
        if r[0] != 'OK':
            raise RuntimeError(r[1] if len(r) > 1 else 'X failed')
        out, pc = [], pos
        for k in range(1, len(r), 4):
            text, size, kind, payload = r[k:k + 4]
            size = int(size)
            ir = _literal(payload) if kind == 'B' else BindError(payload) if kind == 'E' else None
            out.append((pc, text, size, ir))
            pc += size
        return out

    def prefetch(s, items):
        """Check the decoder's candidates for many (data, pos) runs in few probe builds; one() on them is then
        fast. Only a speed-up: answers are the same with or without it."""
        items = [(bytes(d), p & M) for d, p in items if d]
        if items:
            s.srv.ask('P\t' + ','.join(f'{p}:{d.hex()}' for d, p in items))

    def all(s, data, pos):
        """Rows (address, bytes, text, preferred) for every statement; preferred None: a byte nothing decodes."""
        o = 0
        while o < len(data):
            h = s.one(data[o:o + 64], pos + o)
            if h:
                yield pos + o, data[o:o + h[1]], h[0], h[2]
                o += h[1]
            else:
                yield pos + o, data[o:o + 1], f'emit 1, {data[o]}', None
                o += 1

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
        s.mem0, s.log = mem, []   # stores since mem0: (base, offset, byte, memory after it), oldest first

    def copy(s):
        c = Smt(s.lib, s.regs, s.scalars, s.mem, s.prefix)
        c.size = getattr(s, 'size', 0)
        c.undef_when = list(s.undef_when)
        c.mem0, c.log = s.mem0, list(s.log)
        return c

    @staticmethod
    def _split(a):
        """An address as (base term, constant offset): two with one base and different offsets never alias."""
        if isinstance(a, int):
            return '', a & M
        m = re.fullmatch(r'\(bvadd (.+) #x([0-9a-f]{16})\)', a)
        return (m.group(1), int(m.group(2), 16)) if m else (a, 0)

    def _byte(s, a, k):
        """Byte k of the address a: the byte a store there wrote, or a select from the memory after the last store
        that may alias it. Only a speed-up: the term is equal to a select from s.mem."""
        base, off = s._split(a)
        off = (off + k) & M
        for b, o, byte, after in reversed(s.log):
            if b == base:
                if o == off:
                    return byte
                continue
            return f'(select {after} (bvadd {s.term(a)} {bv(k)}))'
        return f'(select {s.mem0} (bvadd {s.term(a)} {bv(k)}))'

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
            parts = [s._byte(a[1], k) for k in range(n - 1, -1, -1)]
            whole = re.fullmatch(r'\(\(_ extract 63 56\) (.+)\)', parts[0]) if n == 8 else None
            if whole and parts == [f'((_ extract {8 * k + 7} {8 * k}) {whole.group(1)})' for k in range(7, -1, -1)]:
                return whole.group(1)        # the eight bytes of one stored value, in order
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
        base, off = s._split(a)
        for k in range(n):
            byte = f'((_ extract {8 * k + 7} {8 * k}) {V})'
            s.mem = f'(store {s.mem} (bvadd {A} {bv(k)}) {byte})'
            s.log.append((base, (off + k) & M, byte, s.mem))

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
    os.execv(FIATM, [FIATM, 'means'] + sys.argv[1:])
