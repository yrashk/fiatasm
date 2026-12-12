"""Canonical model dump and rule identity (docs/MODEL.md).

Layer: port L1. The dump is a text rendering of what the engine parsed, the
same in every port: `make portcheck` compares them. Rule identity is
`head@hash`, the first 8 hex digits of SHA-256 over the canonical text of the
rule's pattern, guards and bodies, without locations or annotations (SPEC 11).
Meanings and state declarations (SPEC 15) are dumped too, outside identity.
"""
from __future__ import annotations

import hashlib
from typing import Iterable, Union

from .engine import parse_program
from .nodes import IF, RULE, STMT, Decl, Meaning, Node, Pat, Rule, Shape
from .tokens import ID, NUM, OP, POS, STR, Tok, Where

VERSION = 'fiat-model 2'


def tok(x: Tok) -> str:
    """One token, canonically."""
    k = x.kind
    if k == NUM: return str(x.value)
    if k == ID: return x.data.name
    if k == OP: return x.data if x.data != '\x00' else '\\x00'
    if k == STR: return quote(x.data)
    if k == POS: return '$' + str(x.value)
    return '( ' + toks(x.data) + ' )' if x.data else '( )'


def quote(s: str) -> str:
    """s as a string token: printable ASCII as is, `\\` and `"` escaped, other bytes as \\xHH."""
    o = ['"']
    for c in s:
        b = ord(c)
        if c == '"' or c == '\\': o.append('\\' + c)
        elif 0x20 <= b < 0x7f: o.append(c)
        else: o.append('\\x%02x' % b)
    o.append('"')
    return ''.join(o)


def toks(t: list[Tok]) -> str:
    return ' '.join(tok(x) for x in t)


def pattern(p: list[Pat]) -> str:
    """A pattern: the head bare, captures as NAME or NAME:CLASS, literal words quoted."""
    o = []
    for i, q in enumerate(p):
        if not q.lit: o.append(q.cap.name + (':' + q.cls.name if q.cls is not None else ''))
        elif q.tok.kind == ID and i: o.append(quote(q.tok.data.name))
        else: o.append(tok(q.tok))
    return ' '.join(o)


def where(w: Where) -> str:
    return f'{w[0]}:{w[1]}'


def body(nodes: list[Node], ind: int, out: list[str]) -> None:
    for n in nodes: node(n, ind, out)


def node(n: Node, ind: int, out: list[str]) -> None:
    sp = '  ' * ind
    if n.kind == STMT: out.append(f'{sp}stmt {toks(n.toks)}'.rstrip(' '))
    elif n.kind == IF:
        out.append(f'{sp}if {toks(n.toks)}'.rstrip(' '))
        body(n.then, ind + 1, out)
        if n.orelse:
            out.append(f'{sp}else')
            body(n.orelse, ind + 1, out)
        out.append(f'{sp}end')
    elif n.kind == RULE:
        r = n.rule
        text = rule_text(r)
        out.append(f'{sp}rule {r.head}@{digest(text)} {where(n.where)}')
        out.extend(sp + l for l in text)
        note_lines(r.notes, r.arms, ind + 1, out)
        if r.means is not None:   # outside identity: the meaning is not the rule
            out.append(f'{sp}  means {where(r.means.where)}')
            meaning_lines(r.means, ind + 2, out)
        out.append(f'{sp}end')
    else:
        text = shape_text(n.shape)
        out.append(f'{sp}shape {n.shape.lines[0].pat[0].tok.data.name}@{digest(text)} {where(n.where)}')
        out.extend(sp + l for l in text)
        note_lines(n.shape.notes, (), ind + 1, out)
        out.append(f'{sp}end')


def note_lines(notes: list, arms, ind: int, out: list[str]) -> None:
    """Annotations (SPEC 13), outside identity: the header's, then each arm's, in source order."""
    sp = '  ' * ind
    for t in notes: out.append(f'{sp}note @{toks(t[1:])}'.rstrip(' '))
    for k, m in enumerate(arms):
        for t in m.notes: out.append(f'{sp}note arm {k} @{toks(t[1:])}'.rstrip(' '))


def meaning_lines(m: Meaning, ind: int, out: list[str]) -> None:
    """A meaning's body, one line per statement, nested by if/else/end."""
    d = ind
    for t in m.lines:
        h = t[0].data.name if t[0].kind == ID else ''
        if h == 'end': d -= 1
        out.append('  ' * (d - (h == 'else')) + toks(t))
        if h == 'if': d += 1


def extra(e: Union[Decl, Meaning], out: list[str]) -> None:
    """A state or slice declaration, or a meaning not attached to a rule."""
    if isinstance(e, Decl):
        out.append(f'{e.kind} {where(e.where)} {toks(e.toks)}'.rstrip(' ')); return
    head = f'means {where(e.where)}'
    out.append(head + (' ' + pattern(e.pat) if e.pat is not None else ''))
    meaning_lines(e, 1, out)
    out.append('end')


def rule_text(r: Rule) -> list[str]:
    """The lines identity hashes: pattern, then each arm's guard and body."""
    out = ['  pat ' + pattern(r.pat)]
    for m in r.arms:
        out.append(f'  arm {toks(m.guard)}'.rstrip(' '))
        body(m.body, 2, out)
    return out


def shape_text(s: Shape) -> list[str]:
    """The lines a shape's identity hashes: lines, gaps with exclusions, guard, body."""
    out = []
    for l in s.lines:
        if l.many is None: out.append('  line ' + pattern(l.pat))
        elif l.hi < 0: out.append(f'  block {l.many.name}')
        else: out.append(f'  gap {l.many.name} {l.lo} {l.hi}')
        for q in l.nots:
            out.append(f'    not has {q.has.name}' if q.has is not None else '    not ' + pattern(q.pat))
    if s.guard: out.append('  guard ' + toks(s.guard))
    out.append('  body')
    body(s.body, 2, out)
    return out


def digest(lines: list[str]) -> str:
    return hashlib.sha256(''.join(l + '\n' for l in lines).encode('latin-1')).hexdigest()[:8]


def rule_id(r: Rule) -> str:
    """head@hash for a parsed Rule (SPEC 11)."""
    return f'{r.head}@{digest(rule_text(r))}'


def dump(path: str, overlays: Iterable[str] = (), read=None) -> str:
    """The canonical model of the program at path and its overlays, as text."""
    w, top, over, _ = parse_program(path, (), overlays, read)
    return render(w, top, over)


def render(w, top: list[Node], over: list[Node]) -> str:
    """The canonical model of a loaded program: its world, top-level and overlay nodes."""
    out = [VERSION]
    body(top, 0, out)
    if over:
        out.append('overlays')
        body(over, 1, out)
        out.append('end')
    for e in w.extras: extra(e, out)
    return ''.join(l + '\n' for l in out)
