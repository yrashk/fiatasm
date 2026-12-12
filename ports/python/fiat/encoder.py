"""Encoder generator (docs/ENCODERS.md): a rule database in, a plain Python module out.

Layer: port L4 generator, over the rule database text (docs/RULEDB.md) only: no
engine, no library. The module it writes needs nothing but Python, and encodes
each learned rule as the engine does, for the operands its linear forms cover.

Generated module:
  CLASSES        {class: {register name: value}}, in the database's order
  <rule fn>(...) one function per rule with a linear form: operands in pattern
                 order, registers by name or value, numbers as ints, after the
                 statement's address `at` when a form has a relative operand.
                 Returns the bytes, or None when no form covers the operands (the
                 caller assembles with the engine then)
  BY_ID          {rule id: function}, for tools that find rules by identity
  TAKES_AT       the rule ids whose function takes `at` first
  why(id, *args) why the rule's encoder refuses the operands, or None when it
                 gives bytes (docs/ENCODERS.md, "Reasons")

Names: a function is the rule's head followed by one word per operand (its class,
or `n` for a number), with every character outside [A-Za-z0-9_] as `_`; a name
taken before (or reserved: CLASSES, BY_ID, why) gets the first free `_2`, `_3`,
... in rule order. Forms are tried in database order; each checks its learned
bits, then the conditions carried from the model (guards, asserts), compiled
with Fiat's 64-bit semantics.
Invariants: the output depends only on the database text; generating twice gives
the same bytes.
"""
from __future__ import annotations

import keyword
import re

TOK = re.compile(r'"(?:\\.|[^"\\])*"|\S+')
NUM = re.compile(r'-?\d+')
RESERVED = {'CLASSES', 'BY_ID', 'TAKES_AT', 'why'}

M64 = (1 << 64) - 1


def parse_num(s: str) -> int:
    """A database number (0xHEX or -0xHEX) as a signed 64-bit value."""
    v = (-int(s[1:], 16) if s.startswith('-') else int(s, 16)) & M64
    return v - (1 << 64) if v >> 63 else v


def hx(s: str) -> bytes:
    return b'' if s == '-' else bytes.fromhex(s)


class Op:
    __slots__ = ('name', 'cls', 'base', 'cols', 'regs', 'neg', 'sign', 'rel')

    def __init__(self, name: str, cls, base: str, rel=None) -> None:
        self.name, self.cls, self.base, self.rel = name, cls, base, rel
        self.cols: dict[int, bytes] = {}
        self.regs: list[str] = []
        self.neg = None
        self.sign = b''


class Form:
    __slots__ = ('id', 'k', 'arm', 'bytes', 'pc', 'ops', 'linear')

    def __init__(self, rid: str, k: int) -> None:
        self.id, self.k, self.bytes, self.pc, self.ops, self.linear = rid, k, b'', False, [], False
        self.arm = 0


class Db:
    """A parsed rule database: rules (id, head, pattern, where) in model order, classes and forms."""

    def __init__(self, text: str) -> None:
        lines = text.split('\n')
        if lines[0] != 'fiat-ruledb 2': raise ValueError('not a fiat-ruledb 2 file')
        self.rules: list[tuple[str, str, list[str], str]] = []
        self.classes: dict[str, list[tuple[str, int]]] = {}
        self.forms: list[Form] = []
        # rule id -> arms: (guard tokens, top-level body nodes as token lists; `if` lines as ['if', ...])
        self.arms: dict[str, list[tuple[list[str], list[list[str]]]]] = {}
        i, cls, arms = 1, None, None
        while lines[i] != 'forms':
            l = lines[i]
            s = l.strip()
            if l.startswith('class '): cls = l[6:]; self.classes[cls] = []
            elif l.startswith('  reg ') and cls is not None:
                _, v, n = s.split(' ')
                self.classes[cls].append((n, parse_num(v)))
            elif s.startswith('rule ') and lines[i + 1].strip().startswith('pat '):
                w = s.split(' ')
                pat = lines[i + 1].strip()[4:].split(' ')
                self.rules.append((w[1], pat[0], pat, w[2] if len(w) > 2 else ''))
                arms = self.arms.setdefault(w[1], []) if not l.startswith(' ') else None
            elif arms is not None and l.startswith('  arm') and l[5:6] in ('', ' '):
                arms.append((TOK.findall(l[5:]), []))
            elif arms is not None and arms and l.startswith('    ') and l[4] != ' ':
                arms[-1][1].append(TOK.findall(l[9:]) if l.startswith('    stmt ') else ['if'])
            elif not l.startswith(' '): arms = None
            i += 1
        i += 1
        f = None
        safe = False
        while lines[i] != 'end':
            w = lines[i].split()
            k = w[0]
            if k == 'form': f = Form(w[1], int(w[2])); self.forms.append(f)
            elif k == 'path':
                f.arm = int(w[2])
                # The path has no argument bindings for callees. Decline their unchecked conditions.
                safe = True
                for j in range(4, len(w), 3):
                    arms = self.arms.get(w[j], [])
                    if (len(arms) != 1 or arms[0][0] or
                            any(st and st[0] in ('assert', 'if') for st in arms[0][1])):
                        safe = False
            elif k == 'bytes': f.bytes = hx(w[1])
            elif k == 'pc': f.pc = True
            elif k == 'op':
                rel = int(w[4]) if w[2] == 'num' and w[3] == 'rel' else None
                f.ops.append(Op(w[1], None if w[2] == 'num' else w[2], w[-1], rel))
            elif k == 'regs': f.ops[-1].regs = w[1:]
            elif k == 'col': f.ops[-1].cols[int(w[1])] = hx(w[2])
            elif k == 'neg': f.ops[-1].neg, f.ops[-1].sign = parse_num(w[1]), hx(w[3])
            elif k == 'linear': f.linear = safe and w[1] == '1'
            i += 1


def ident(s: str) -> str:
    s = re.sub(r'[^A-Za-z0-9_]', '_', s)
    if not s or s[0].isdigit(): s = '_' + s
    return s + '_' if keyword.iskeyword(s) else s


def takes_at(db: Db) -> set[str]:
    """The rules whose function takes the statement's address: a usable form has a relative operand."""
    return {f.id for f in db.forms if f.linear and not f.pc and any(o.rel is not None for o in f.ops)}


def args_of(ops: list[Op], at: bool) -> list[str]:
    """Parameter names: `at` first when the rule takes the address (an operand named `at` is then `at_`)."""
    args = ['at'] if at else []
    for op in ops:
        base = ident(op.name)
        if at and base == 'at': base = 'at_'
        name, k = base, 2
        while name in args:
            name = f'{base}_{k}'
            k += 1
        args.append(name)
    return args


def gaps(cols: dict[int, bytes]) -> int:
    """The bits below the highest learned bit that are not learned: a negative value keeps the base's."""
    m = 0
    for i in cols: m |= 1 << i
    return ((1 << max(cols)) - 1) & ~m if cols else 0


def names(db: Db) -> dict[str, str]:
    """Function name per rule id, for the rules with a linear form."""
    usable = {f.id for f in db.forms if f.linear and not f.pc}
    forms = {f.id: f for f in db.forms}
    taken = set(RESERVED)
    out: dict[str, str] = {}
    for rid, head, pat, _ in db.rules:
        if rid not in usable or rid in out: continue
        n = ident(head) + ''.join('_' + (ident(o.cls) if o.cls is not None else 'n') for o in forms[rid].ops)
        if n in taken:
            k = 2
            while f'{n}_{k}' in taken: k += 1
            n = f'{n}_{k}'
        taken.add(n)
        out[rid] = n
    return out


# Carried conditions (docs/ENCODERS.md): guards and asserts of the model, compiled to Python with Fiat's
# 64-bit semantics (SPEC 4). A compiled expression is None when it uses anything but the form's operands,
# numbers, the operators of SPEC 4, parentheses and fits.
LEVEL = {'==': 1, '!=': 1, '<': 1, '<=': 1, '>': 1, '>=': 1, '|': 2, '^': 3, '&': 4, '<<': 5, '>>': 5,
         '+': 6, '-': 6, '*': 7, '/': 7, '%': 7}
BIN = {'+': '_fiat_w({} + {})', '-': '_fiat_w({} - {})', '*': '_fiat_w({} * {})', '/': '_fiat_div({}, {})',
       '%': '_fiat_mod({}, {})', '<<': '_fiat_shl({}, {})', '>>': '_fiat_sar({}, {})', '&': '({} & {})',
       '|': '({} | {})', '^': '({} ^ {})', '==': 'int({} == {})', '!=': 'int({} != {})', '<': 'int({} < {})',
       '<=': 'int({} <= {})', '>': 'int({} > {})', '>=': 'int({} >= {})'}
UN = {'-': '_fiat_w(-{})', '~': '(~{})', '!': 'int(not {})'}


class Expr:
    """Precedence climbing over model tokens, as fiat0 parses (binary left-associative, unary on an atom)."""

    def __init__(self, toks: list[str], var: dict[str, str]) -> None:
        self.t, self.p, self.var = toks, 0, var

    def peek(self):
        return self.t[self.p] if self.p < len(self.t) else None

    def take(self, want=None):
        t = self.peek()
        if t is None or (want is not None and t != want): raise ValueError(t)
        self.p += 1
        return t

    def atom(self) -> str:
        t = self.take()
        if NUM.fullmatch(t):
            if not -(1 << 63) <= int(t) < 1 << 63: raise ValueError(t)   # the model writes only 64-bit numbers
            return str(int(t))
        if t in self.var: return self.var[t]
        if t == '(':
            e = self.expr(1); self.take(')'); return e
        if t in UN: return UN[t].format(self.atom())
        if t == 'fits':
            self.take('('); n = self.expr(1); self.take(','); v = self.expr(1); self.take(')')
            return f'_fiat_fits({n}, {v})'
        raise ValueError(t)

    def expr(self, lv: int) -> str:
        a = self.atom()
        while (t := self.peek()) in LEVEL and LEVEL[t] >= lv:
            self.p += 1
            a = BIN[t].format(a, self.expr(LEVEL[t] + 1))
        return a


def compile_expr(toks: list[str], var: dict[str, str]):
    """Python for a model expression, or None when it is not carried."""
    x = Expr(toks, var)
    try:
        e = x.expr(1)
    except (ValueError, KeyError):
        return None
    return e if x.p == len(toks) else None


def unquote(t: str) -> str:
    """A model string token's text (bytes as latin-1)."""
    return re.sub(r'\\(x[0-9a-fA-F]{2}|.)', lambda m: chr(int(m[1][1:], 16)) if len(m[1]) == 3 else m[1], t[1:-1])


def carried(db: Db, f: Form, var: dict[str, str]) -> list[tuple[str, str]]:
    """(Python condition, reason when it fails) carried into form f, in checking order."""
    rid, k = f.id, f.arm
    arms = db.arms.get(rid, [])
    out = []
    for g, _ in arms[:k]:
        if g and (e := compile_expr(g, var)) is not None:
            out.append((f'not {e}', 'condition fails: ! ( ' + ' '.join(g) + ' )'))
    if k < len(arms):
        g, body = arms[k]
        if g and (e := compile_expr(g, var)) is not None:
            out.append((e, 'condition fails: ' + ' '.join(g)))
        for st in body:
            if st[:1] == ['if'] or st[:1] == ['let']: break
            if st[:1] != ['assert']: continue
            x, why = st[1:], None
            if len(x) > 2 and x[-2] == ',' and x[-1].startswith('"'): x, why = x[:-2], unquote(x[-1])
            if (e := compile_expr(x, var)) is not None:
                out.append((e, why if why is not None else 'condition fails: ' + ' '.join(x)))
    return out


def runs(cols: dict[int, bytes]) -> tuple[list[tuple[int, int, int]], list[int]]:
    """Columns as fields: runs (first operand bit, length, first output bit) of single-bit columns whose
    operand bits and output bits both count up by one, and the operand bits of the other columns."""
    out: list[tuple[int, int, int]] = []
    rest: list[int] = []
    for i in sorted(cols):
        c = int.from_bytes(cols[i], 'little')
        if c and c & (c - 1) == 0:
            p = c.bit_length() - 1
            if out and out[-1][0] + out[-1][1] == i and out[-1][2] + out[-1][1] == p:
                out[-1] = (out[-1][0], out[-1][1] + 1, out[-1][2]); continue
            out.append((i, 1, p))
        else: rest.append(i)
    return out, rest


def spread(d: str, cols: dict[int, bytes]) -> str:
    """An expression for the XOR of the columns of the set bits of d (d has no bits outside cols)."""
    fields, rest = runs(cols)
    terms = []
    for i, n, p in fields:
        x = d if i == 0 else f'({d} >> {i})'
        x = f'({x} & {(1 << n) - 1:#x})' if (i, n) != (0, 64) else x
        terms.append(x if p == 0 else f'({x} << {p})')
    for i in rest:
        terms.append(f'({as_int(cols[i])} if {d} >> {i} & 1 else 0)')
    return ' ^ '.join(terms) if terms else '0'


def as_int(b: bytes) -> str:
    return '0x' + (b[::-1].hex() if b else '0')


def emit(text: str, source: str = '') -> str:
    """The Python encoder module for a rule database's text."""
    db = Db(text)
    fn = names(db)
    by: dict[str, list[Form]] = {}
    for f in db.forms:
        if f.linear and not f.pc: by.setdefault(f.id, []).append(f)
    o = ['"""Encoders generated by fiat-py --emit-encoder from a rule database (docs/ENCODERS.md).',
         f'Source: {source or "(text)"}. Do not edit: generate again.', '"""', '',
         'CLASSES = {']
    for c, regs in db.classes.items():
        o.append(f'    {c!r}: {{' + ', '.join(f'{n!r}: {v}' for n, v in regs) + '},')
    o += ['}', '',
          '_M64 = (1 << 64) - 1', '', '',
          'def _reg(cls, v):',
          '    """A register operand: its value, from a name or a value of class cls."""',
          '    if isinstance(v, str):',
          '        return CLASSES[cls].get(v)',
          '    return v if isinstance(v, int) and v in CLASSES[cls].values() else None',
          '', '',
          'class _FiatError(Exception):',
          '    """A carried condition whose evaluation errs, as the engine would."""',
          '', '',
          'def _fiat_w(x):',
          '    x &= _M64',
          '    return x - (1 << 64) if x >> 63 else x',
          '', '',
          'def _fiat_shl(a, b):',
          '    if not 0 <= b <= 63: raise _FiatError("shift out of range")',
          '    return _fiat_w(a << b)',
          '', '',
          'def _fiat_sar(a, b):',
          '    if not 0 <= b <= 63: raise _FiatError("shift out of range")',
          '    return a >> b',
          '', '',
          'def _fiat_div(a, b):',
          '    if b == 0: raise _FiatError("division by zero")',
          '    q = abs(a) // abs(b)',
          '    return _fiat_w(q if (a < 0) == (b < 0) else -q)',
          '', '',
          'def _fiat_mod(a, b):',
          '    if b == 0: raise _FiatError("division by zero")',
          '    r = abs(a) % abs(b)',
          '    return -r if a < 0 else r',
          '', '',
          'def _fiat_fits(n, v):',
          '    return int(n >= 64 or (n > 0 and -(1 << (n - 1)) <= v < 1 << (n - 1)))',
          '', '',
          '_FIAT_NONE = "no form takes the operands"',
          '', '',
          '']
    done: set[str] = set()
    rel = takes_at(db)
    for rid, head, pat, where in db.rules:
        if rid not in fn or rid in done: continue
        done.add(rid)
        forms = by[rid]
        params = args_of(forms[0].ops, rid in rel)
        args = params[1:] if rid in rel else params
        a = ', '.join(params)
        o.append(f'def _fiat_{fn[rid]}({a}):')
        o.append(f'    """{" ".join(pat)}  ({rid}, {where}). The bytes, or why not."""')
        o.append('    _fiat_no = None')
        for f in forms:
            n = len(f.bytes)
            conds, body = [], [f'        _fiat_acc = {as_int(f.bytes)}']
            var = {'$': 'at'} if rid in rel else {}
            for x, op in zip(args, f.ops):
                if op.cls is not None:
                    base = dict(db.classes[op.cls])[op.base]
                    allowed = sorted({dict(db.classes[op.cls])[r] for r in op.regs})
                    body.insert(0, f'        _fiat_r_{x} = _reg({op.cls!r}, {x})')
                    conds.append(f'_fiat_r_{x} in {tuple(allowed)!r}')
                    body.append(f'        _fiat_d = _fiat_r_{x} ^ {base}')
                    body.append(f'        _fiat_acc ^= {spread("_fiat_d", op.cols)}')
                    var[op.name] = f'_fiat_r_{x}'
                else:
                    base = parse_num(op.base)
                    mask = 0
                    for i in op.cols: mask |= 1 << i
                    v = x if op.rel is None else f'_fiat_w({x} - at - {op.rel})'   # a relative operand: its offset
                    within = f'(({v} ^ {base}) & {~mask & M64:#x}) == 0'
                    body.append(f'        _fiat_d = ({v} ^ {base}) & {mask:#x}')
                    body.append(f'        _fiat_acc ^= {spread("_fiat_d", op.cols)}')
                    if op.neg is not None:
                        g = gaps(op.cols)
                        other = f'{op.neg} <= {v} < 0' + (f' and (({v} ^ {base}) & {g:#x}) == 0' if g else '')
                        conds.append(f'isinstance({x}, int) and ({within} or {other})')
                        body.append(f'        if not {within}: _fiat_acc ^= {as_int(op.sign)}')
                    else:
                        conds.append(f'isinstance({x}, int) and {within}')
                    var[op.name] = x
            regs = [b for b in body if b.startswith('        _fiat_r_')]
            rest = [b for b in body if not b.startswith('        _fiat_r_')]
            carry = carried(db, f, var)
            o.append(f'    # form {f.k}')
            for r in regs: o.append(r[4:])
            o.append(f'    if {" and ".join(conds) if conds else "True"}:')
            if carry:
                o.append('        try:')
                o.append('            _fiat_why = ' + ' else '.join(f'{ascii(why)} if not {c}' for c, why in carry) + ' else None')
                o.append('        except _FiatError as _fiat_e:')
                o.append('            _fiat_why = _fiat_e.args[0]')
                o.append('        if _fiat_why is not None:')
                o.append('            _fiat_no = _fiat_no or _fiat_why')
                o.append('        else:')
                o.extend('    ' + r for r in rest)
                o.append(f"            return _fiat_acc.to_bytes({n}, 'little')")
            else:
                o.extend(rest)
                o.append(f"        return _fiat_acc.to_bytes({n}, 'little')")
        o.append('    return _fiat_no or _FIAT_NONE')
        o += ['', '']
        o.append(f'def {fn[rid]}({a}):')
        o.append(f'    """{" ".join(pat)}  ({rid}, {where}). The bytes, or None."""')
        o.append(f'    _fiat_r = _fiat_{fn[rid]}({a})')
        o.append('    return _fiat_r if isinstance(_fiat_r, bytes) else None')
        o += ['', '']
    o.append('BY_ID = {')
    for rid in fn: o.append(f'    {rid!r}: {fn[rid]},')
    o.append('}')
    o += ['', 'TAKES_AT = {' + ', '.join(repr(r) for r in fn if r in rel) + '}' if rel else 'TAKES_AT = set()']
    o += ['', '_FIAT_WHY = {']
    for rid in fn: o.append(f'    {rid!r}: _fiat_{fn[rid]},')
    o += ['}', '', '',
          'def why(rule_id, *args):',
          '    """Why the rule\'s encoder refuses the operands, or None when it gives bytes."""',
          '    _fiat_r = _FIAT_WHY[rule_id](*args)',
          '    return None if isinstance(_fiat_r, bytes) else _fiat_r']
    return ''.join(l + '\n' for l in o)
