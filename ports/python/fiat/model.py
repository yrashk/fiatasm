"""Canonical model dump and rule identity (docs/MODEL.md).

Layer: port L1. The dump is a text rendering of what the engine parsed, the
same in every port: `make portcheck` compares them. Rule identity is
`head@hash`, the first 8 hex digits of SHA-256 over the canonical text of the
rule's pattern, guards and bodies, without locations or annotations (SPEC 11).
Meanings and state declarations (SPEC 15) are dumped too, outside identity.
"""
import hashlib
from .engine import NUM, STR, ID, OP, POS, GRP, STMT, IF, RULE, SHAPE, parse_program

VERSION = 'fiat-model 1'


def tok(x):
    """One token, canonically."""
    k = x.k
    if k == NUM: return str(x.v)
    if k == ID: return x.s.name
    if k == OP: return x.s if x.s != '\x00' else '\\x00'
    if k == STR: return quote(x.s)
    if k == POS: return '$' + str(x.v)
    return '( ' + toks(x.s) + ' )' if x.s else '( )'


def quote(s):
    o = ['"']
    for c in s:
        b = ord(c)
        if c == '"' or c == '\\': o.append('\\' + c)
        elif 0x20 <= b < 0x7f: o.append(c)
        else: o.append('\\x%02x' % b)
    o.append('"')
    return ''.join(o)


def toks(t):
    return ' '.join(tok(x) for x in t)


def pattern(p):
    """A pattern: the head bare, captures as NAME or NAME:CLASS, literal words quoted."""
    o = []
    for i, q in enumerate(p):
        if not q.lit: o.append(q.cap.name + (':' + q.cls.name if q.cls is not None else ''))
        elif q.t.k == ID and i: o.append(quote(q.t.s.name))
        else: o.append(tok(q.t))
    return ' '.join(o)


def where(w):
    return f'{w[0]}:{w[1]}'


def body(nodes, ind, out):
    for n in nodes: node(n, ind, out)


def node(n, ind, out):
    sp = '  ' * ind
    if n.k == STMT: out.append(f'{sp}stmt {toks(n.t)}'.rstrip(' '))
    elif n.k == IF:
        out.append(f'{sp}if {toks(n.t)}'.rstrip(' '))
        body(n.a, ind + 1, out)
        if n.b:
            out.append(f'{sp}else')
            body(n.b, ind + 1, out)
        out.append(f'{sp}end')
    elif n.k == RULE:
        text = rule_text(n.r)
        out.append(f'{sp}rule {n.r.pat[0].t.s.name}@{digest(text)} {where(n.w)}')
        out.extend(sp + l for l in text)
        if n.r.means is not None:   # outside identity: the meaning is not the rule
            out.append(f'{sp}  means {where(n.r.means.where)}')
            meaning_lines(n.r.means, ind + 2, out)
        out.append(f'{sp}end')
    else:
        text = shape_text(n.sh)
        out.append(f'{sp}shape {n.sh.l[0].pat[0].t.s.name}@{digest(text)} {where(n.w)}')
        out.extend(sp + l for l in text)
        out.append(f'{sp}end')


def meaning_lines(m, ind, out):
    """A meaning's body, one line per statement, nested by if/else/end."""
    d = ind
    for t in m.lines:
        h = t[0].s.name if t[0].k == ID else ''
        if h == 'end': d -= 1
        out.append('  ' * (d - (h == 'else')) + toks(t))
        if h == 'if': d += 1


def extra(e, out):
    """A state or slice declaration, or a meaning not attached to a rule."""
    if not hasattr(e, 'lines'):
        out.append(f'{e.kind} {where(e.where)} {toks(e.t)}'.rstrip(' ')); return
    head = f'means {where(e.where)}'
    out.append(head + (' ' + pattern(e.pat) if e.pat is not None else ''))
    meaning_lines(e, 1, out)
    out.append('end')


def rule_text(r):
    """The lines identity hashes: pattern, then each arm's guard and body."""
    out = ['  pat ' + pattern(r.pat)]
    for m in r.arms:
        out.append(f'  arm {toks(m.guard)}'.rstrip(' '))
        body(m.body, 2, out)
    return out


def shape_text(s):
    out = []
    for l in s.l:
        if l.many is None: out.append('  line ' + pattern(l.pat))
        elif l.hi < 0: out.append(f'  block {l.many.name}')
        else: out.append(f'  gap {l.many.name} {l.lo} {l.hi}')
        for q in l.nots:
            out.append(f'    not has {q.has.name}' if q.has is not None else '    not ' + pattern(q.pat))
    if s.guard: out.append('  guard ' + toks(s.guard))
    out.append('  body')
    body(s.body, 2, out)
    return out


def digest(lines):
    return hashlib.sha256(''.join(l + '\n' for l in lines).encode('latin-1')).hexdigest()[:8]


def rule_id(r):
    """head@hash for a parsed Rule (SPEC 11)."""
    return f'{r.pat[0].t.s.name}@{digest(rule_text(r))}'


def dump(path, overlays=(), read=None):
    """The canonical model of the program at path and its overlays, as text."""
    w, top, over, _ = parse_program(path, (), overlays, read)
    return render(w, top, over)


def render(w, top, over):
    """The canonical model of a loaded program: its world, top-level and overlay nodes."""
    out = [VERSION]
    body(top, 0, out)
    if over:
        out.append('overlays')
        body(over, 1, out)
        out.append('end')
    for e in w.extras: extra(e, out)
    return ''.join(l + '\n' for l in out)
