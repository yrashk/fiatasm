"""Encoder generator (docs/ENCODERS.md): a rule database in, a plain Python module out.

Layer: port L4 generator, over the rule database text (docs/RULEDB.md) only: no
engine, no library. The module it writes needs nothing but Python, and encodes
each learned rule as the engine does, for the operands its linear forms cover.

Generated module:
  CLASSES        {class: {register name: value}}, in the database's order
  <rule fn>(...) one function per rule with a linear form: operands in pattern
                 order, registers by name or value, numbers as ints. Returns the
                 bytes, or None when no form covers the operands (the caller
                 assembles with the engine then)
  BY_ID          {rule id: function}, for tools that find rules by identity

Names: a function is the rule's head followed by one word per operand (its class,
or `n` for a number), with every character outside [A-Za-z0-9_] as `_`; a name
seen before gets `_2`, `_3`, ... in rule order. Forms are tried in database order.
Invariants: the output depends only on the database text; generating twice gives
the same bytes.
"""
from __future__ import annotations

import keyword
import re

M64 = (1 << 64) - 1


def parse_num(s: str) -> int:
    """A database number (0xHEX or -0xHEX) as a signed 64-bit value."""
    v = (-int(s[1:], 16) if s.startswith('-') else int(s, 16)) & M64
    return v - (1 << 64) if v >> 63 else v


def hx(s: str) -> bytes:
    return b'' if s == '-' else bytes.fromhex(s)


class Op:
    __slots__ = ('name', 'cls', 'base', 'cols', 'regs', 'neg', 'sign')

    def __init__(self, name: str, cls, base: str) -> None:
        self.name, self.cls, self.base = name, cls, base
        self.cols: dict[int, bytes] = {}
        self.regs: list[str] = []
        self.neg = None
        self.sign = b''


class Form:
    __slots__ = ('id', 'k', 'bytes', 'pc', 'ops', 'linear')

    def __init__(self, rid: str, k: int) -> None:
        self.id, self.k, self.bytes, self.pc, self.ops, self.linear = rid, k, b'', False, [], False


class Db:
    """A parsed rule database: rules (id, head, pattern, where) in model order, classes and forms."""

    def __init__(self, text: str) -> None:
        lines = text.split('\n')
        if lines[0] != 'fiat-ruledb 1': raise ValueError('not a fiat-ruledb 1 file')
        self.rules: list[tuple[str, str, list[str], str]] = []
        self.classes: dict[str, list[tuple[str, int]]] = {}
        self.forms: list[Form] = []
        i, cls = 1, None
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
            i += 1
        i += 1
        f = None
        while lines[i] != 'end':
            w = lines[i].split()
            k = w[0]
            if k == 'form': f = Form(w[1], int(w[2])); self.forms.append(f)
            elif k == 'bytes': f.bytes = hx(w[1])
            elif k == 'pc': f.pc = True
            elif k == 'op': f.ops.append(Op(w[1], None if w[2] == 'num' else w[2], w[4]))
            elif k == 'regs': f.ops[-1].regs = w[1:]
            elif k == 'col': f.ops[-1].cols[int(w[1])] = hx(w[2])
            elif k == 'neg': f.ops[-1].neg, f.ops[-1].sign = parse_num(w[1]), hx(w[3])
            elif k == 'linear': f.linear = w[1] == '1'
            i += 1


def ident(s: str) -> str:
    s = re.sub(r'[^A-Za-z0-9_]', '_', s)
    if not s or s[0].isdigit(): s = '_' + s
    return s + '_' if keyword.iskeyword(s) else s


def names(db: Db) -> dict[str, str]:
    """Function name per rule id, for the rules with a linear form."""
    usable = {f.id for f in db.forms if f.linear and not f.pc}
    forms = {f.id: f for f in db.forms}
    seen: dict[str, int] = {}
    out: dict[str, str] = {}
    for rid, head, pat, _ in db.rules:
        if rid not in usable or rid in out: continue
        n = ident(head) + ''.join('_' + (ident(o.cls) if o.cls is not None else 'n') for o in forms[rid].ops)
        seen[n] = seen.get(n, 0) + 1
        out[rid] = n if seen[n] == 1 else f'{n}_{seen[n]}'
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
          '']
    done: set[str] = set()
    for rid, head, pat, where in db.rules:
        if rid not in fn or rid in done: continue
        done.add(rid)
        forms = by[rid]
        args = [ident(op.name) for op in forms[0].ops]
        o.append(f'def {fn[rid]}({", ".join(args)}):')
        o.append(f'    """{" ".join(pat)}  ({rid}, {where}). The bytes, or None."""')
        for f in forms:
            n = len(f.bytes)
            conds, body = [], [f'        _fiat_acc = {as_int(f.bytes)}']
            for a, op in zip(args, f.ops):
                if op.cls is not None:
                    base = dict(db.classes[op.cls])[op.base]
                    allowed = sorted({dict(db.classes[op.cls])[r] for r in op.regs})
                    body.insert(0, f'        _fiat_r_{a} = _reg({op.cls!r}, {a})')
                    conds.append(f'_fiat_r_{a} in {tuple(allowed)!r}')
                    body.append(f'        _fiat_d = _fiat_r_{a} ^ {base}')
                    body.append(f'        _fiat_acc ^= {spread("_fiat_d", op.cols)}')
                else:
                    base = parse_num(op.base)
                    mask = 0
                    for i in op.cols: mask |= 1 << i
                    within = f'(({a} ^ {base}) & {~mask & M64:#x}) == 0'
                    body.append(f'        _fiat_d = ({a} ^ {base}) & {mask:#x}')
                    body.append(f'        _fiat_acc ^= {spread("_fiat_d", op.cols)}')
                    if op.neg is not None:
                        conds.append(f'isinstance({a}, int) and ({within} or {op.neg} <= {a} < 0)')
                        body.append(f'        if not {within}: _fiat_acc ^= {as_int(op.sign)}')
                    else:
                        conds.append(f'isinstance({a}, int) and {within}')
            regs = [b for b in body if b.startswith('        _fiat_r_')]
            rest = [b for b in body if not b.startswith('        _fiat_r_')]
            o.append(f'    # form {f.k}')
            for r in regs: o.append(r[4:])
            o.append(f'    if {" and ".join(conds) if conds else "True"}:')
            o.extend(rest)
            o.append(f"        return _fiat_acc.to_bytes({n}, 'little')")
        o.append('    return None')
        o += ['', '']
    o.append('BY_ID = {')
    for rid in fn: o.append(f'    {rid!r}: {fn[rid]},')
    o.append('}')
    return ''.join(l + '\n' for l in o)
