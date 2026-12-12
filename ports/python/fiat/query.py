"""L3 queries (docs/QUERY.md): what a program's rules do, as canonical text.

Layer: port L3, over the engine (L2) and the model (L1). Every port answers the
same query with the same text; tests/query_check.py compares them on shared
goldens. Queries:

  encode TEXT     TEXT appended as a new last line of the program: its bytes and the
                  expansion tree (each statement, the rule and arm that took it).
  line FILE:LINE  the expansion trees of the top-level statements at FILE:LINE.
  rules HEAD      the rules for HEAD in the order the engine tries them.
  class NAME      the rules with a capture of class NAME, in model order.
  show ID         the model of the rules and shapes whose identity is ID.
  means ID        the meanings of the rules and standalone meanings with identity ID,
                  as fully bracketed expression trees.
  notes @WORD     the rules and shapes annotated @WORD, with those annotations.

Recording is free when no query runs: a Trace replaces execute and apply_shape
on one world only, and apply checks `world.trace is not None` once per rule.
Trees describe the final round, the one whose bytes are the image.
"""
from __future__ import annotations

from typing import Iterable, Optional

from .engine import run_program, parse_program
from .model import (node as model_node, rule_id, shape_text, digest, toks, where as where_text,
                    pattern, quote, note_lines)
from .nodes import IF, RULE, SHAPE, STMT, Meaning, Node, Rule, Shape
from .tokens import ID, M64, NUM, OP, PREC, STR, Tok, die
from .world import read_file

VERSION = 'fiat-query 1'


class Frame:
    """One statement or shape application in the expansion tree."""
    __slots__ = ('shape', 'covers', 'toks', 'at', 'out0', 'out1', 'rule', 'arm', 'kids', 'where')

    def __init__(self, at: int, out0: int) -> None:
        self.shape: Optional[Shape] = None
        self.covers = 0
        self.toks = None
        self.at, self.out0, self.out1 = at, out0, out0
        self.rule: Optional[Rule] = None
        self.arm = -1
        self.kids: list[Frame] = []
        self.where = None


class Trace:
    """Records the expansion tree of the round that runs, keeping the last round's."""

    def __init__(self, w) -> None:
        self.w, self.stack, self.roots, self.round = w, [], [], -1
        w.trace = self
        execute, apply_shape = w.execute, w.apply_shape

        def traced_execute(n, caps, d, path, depth, pre=None):
            if n.kind != STMT: return execute(n, caps, d, path, depth, pre)
            t = pre if pre is not None else w.inst(n.toks, caps, 1, d, path)
            f = self.push()
            f.toks = t
            try: execute(n, caps, d, path, depth, t)
            finally: self.pop()

        def traced_apply_shape(win, depth):
            f = self.push()
            f.shape, f.covers = win[0], win[2]
            try: apply_shape(win, depth)
            finally: self.pop()

        w.execute, w.apply_shape = traced_execute, traced_apply_shape

    def push(self) -> Frame:
        w = self.w
        f = Frame(w.pos, len(w.out))
        if self.stack: self.stack[-1].kids.append(f)
        else:
            if w.round != self.round: self.round, self.roots = w.round, []
            f.where = w.at
            self.roots.append(f)
        self.stack.append(f)
        return f

    def pop(self) -> None:
        self.stack.pop().out1 = len(self.w.out)

    def rule(self, r: Rule, arm) -> None:
        f = self.stack[-1]
        f.rule, f.arm = r, r.arms.index(arm)


def shape_id(s: Shape) -> str:
    return f'{s.lines[0].pat[0].tok.data.name}@{digest(shape_text(s))}'


def frame_lines(f: Frame, ind: int, out: list[str]) -> None:
    sp = '  ' * ind
    at = '0x%x +%d' % (f.at & M64, f.out1 - f.out0)
    if f.shape is not None:
        out.append(f'{sp}shape {shape_id(f.shape)} {at} covers {f.covers}')
        for k in f.kids: frame_lines(k, ind + 1, out)
        return
    out.append(f'{sp}stmt {at} {toks(f.toks)}'.rstrip(' '))
    if f.rule is not None:
        out.append(f'{sp}  rule {rule_id(f.rule)} arm {f.arm}')
        for k in f.kids: frame_lines(k, ind + 2, out)
    else:
        for k in f.kids: frame_lines(k, ind + 1, out)


def trees(roots: list[Frame], image: bytes, out: list[str]) -> None:
    b = b''.join(image[f.out0:f.out1] for f in roots)
    out.append(('bytes ' + ' '.join('%02x' % x for x in b)).rstrip(' '))
    for f in roots: frame_lines(f, 0, out)


def means_id(m: Meaning) -> str:
    """A standalone meaning's identity: its head and the digest of its pattern line."""
    return f'{m.pat[0].tok.data.name}@{digest(["  pat " + pattern(m.pat)])}'


UNARY = {'-': 'neg', '~': 'not', '!': 'lnot'}


class Tree:
    """Meaning statements (SPEC 15) to fully bracketed trees; expressions by SPEC 4 precedence."""

    def __init__(self, t: list[Tok], where) -> None:
        self.t, self.i, self.where = t, 0, where

    def bad(self) -> None:
        die(self.where, 'not a meaning statement: ' + toks(self.t))

    def op(self, o: str) -> bool:
        """The next token is operator o; take it if so."""
        if self.i < len(self.t) and self.t[self.i].kind == OP and self.t[self.i].data == o:
            self.i += 1; return True
        return False

    def need(self, o: str) -> None:
        if not self.op(o): self.bad()

    def args(self) -> list[str]:
        """Comma-separated expressions after a '(' up to its ')'."""
        a = []
        if self.op(')'): return a
        while True:
            a.append(self.expr(1))
            if self.op(')'): return a
            self.need(',')

    def atom(self) -> str:
        if self.i >= len(self.t): self.bad()
        x = self.t[self.i]; self.i += 1
        if x.kind == NUM: return str(x.value)
        if x.kind == STR: return quote(x.data)
        if x.kind == OP:
            if x.data == '(':
                e = self.expr(1); self.need(')'); return e
            if x.data in UNARY: return f'({UNARY[x.data]} {self.atom()})'
            if x.data == '$': return '$'
            self.bad()
        if x.kind != ID: self.bad()
        n = x.data.name
        if self.op('('): return '(' + ' '.join([n] + self.args()) + ')'
        if self.op('['):
            e = self.expr(1); self.need(']'); return f'(index {n} {e})'
        return n

    def expr(self, lv: int) -> str:
        a = self.atom()
        while self.i < len(self.t):
            x = self.t[self.i]
            p = PREC.get(x.data, 0) if x.kind == OP else 0
            if not p or p < lv: break
            self.i += 1
            a = f'({x.data} {a} {self.expr(p + 1)})'
        return a

    def end(self, s: str) -> str:
        if self.i != len(self.t): self.bad()
        return s

    def stmt(self) -> str:
        """One statement, without its `if`/`else`/`end` structure."""
        t = self.t
        if not t or t[0].kind != ID: self.bad()
        h = t[0].data.name
        self.i = 1
        if h == 'if': return self.end('if ' + self.expr(1))
        if h in ('else', 'end'): return self.end(h)
        if h == 'trap':
            if len(t) != 2 or t[1].kind != STR: self.bad()
            return 'trap ' + quote(t[1].data)
        if h == 'store' and self.op('('):
            a = self.args()
            if len(a) != 3: self.bad()
            return self.end('store ' + ' '.join(a))
        dest = h
        if self.op('['):
            e = self.expr(1); self.need(']'); dest = f'(index {h} {e})'
        self.need('=')
        e = self.expr(1)
        return self.end(f'pc {e}' if dest == 'pc' else f'set {dest} {e}')


def means_lines(m: Meaning, out: list[str]) -> None:
    """A meaning's statements as trees, two spaces per level under its header."""
    d = 1
    for t in m.lines:
        s = Tree(t, m.where).stmt()
        if s in ('else', 'end'): d -= 1
        if d < 1: die(m.where, 'not a meaning statement: ' + toks(t))
        out.append('  ' * d + s)
        if s.startswith('if ') or s == 'else': d += 1
    if d != 1: die(m.where, 'means without end')


def walk(nodes: list[Node]):
    """Every rule and shape node, nested ones included, in model order."""
    for n in nodes:
        if n.kind in (RULE, SHAPE): yield n
        elif n.kind == IF:
            yield from walk(n.then); yield from walk(n.orelse)


class _Arm:
    """An arm's annotations, filtered, as note_lines reads them."""
    __slots__ = ('notes',)

    def __init__(self, notes) -> None: self.notes = notes


def traced(path, args, overlays, read):
    w, top, over, last = parse_program(path, args, overlays, read)
    tr = Trace(w)
    return tr, run_program(w, top, last)


def query(path: str, q: str, args: Iterable[str] = (), overlays: Iterable[str] = (), read=None) -> str:
    """Answer query q about the program at path. The canonical text, or FiatErrors / FiatDie."""
    verb, _, arg = q.strip(' ').partition(' ')
    arg = arg.strip(' ')
    out = [VERSION, f'{verb} {arg}'.rstrip(' ')]
    base = read or read_file
    if verb == 'encode':
        text = base(path)
        if text is None: die(None, f'cannot read {path}')
        if text and not text.endswith('\n'): text += '\n'
        text += arg + '\n'
        line = text.count('\n')
        tr, image = traced(path, args, overlays, lambda p: text if p == path else base(p))
        trees([f for f in tr.roots if f.where == (path, line)], image, out)
    elif verb == 'line':
        file, _, n = arg.rpartition(':')
        if not file or not n.isdigit(): die(None, 'query: line FILE:LINE')
        tr, image = traced(path, args, overlays, read)
        trees([f for f in tr.roots if f.where == (file, int(n))], image, out)
    elif verb == 'rules':
        w, top, over, last = parse_program(path, args, overlays, read)
        run_program(w, top, last)
        h = w.symbols.get(arg)
        r = w._first(h) if h is not None else None
        while r is not None:
            out.append(f'rule {rule_id(r)} {where_text(r.where)}' + (' overlay' if r.over else ''))
            r = w._below(r, h)
    elif verb == 'class':
        w, top, over, _ = parse_program(path, args, overlays, read)
        for n in walk(top + over):
            if n.kind == RULE and any(p.cls is not None and p.cls.name == arg for p in n.rule.pat):
                out.append(f'rule {rule_id(n.rule)} {where_text(n.where)}')
    elif verb == 'show':
        w, top, over, _ = parse_program(path, args, overlays, read)
        hits = [n for n in walk(top + over)
                if (rule_id(n.rule) if n.kind == RULE else shape_id(n.shape)) == arg]
        if not hits: die(None, f'query: no rule or shape {arg}')
        for n in hits: model_node(n, 0, out)
    elif verb == 'means':
        w, top, over, _ = parse_program(path, args, overlays, read)
        hits = 0
        for n in walk(top + over):
            if n.kind == RULE and rule_id(n.rule) == arg:
                hits += 1
                m = n.rule.means
                out.append(f'means {arg} ' + (where_text(m.where) if m is not None else 'none'))
                if m is not None: means_lines(m, out)
        for e in w.extras:
            if isinstance(e, Meaning) and e.pat is not None and means_id(e) == arg:
                hits += 1
                out.append(f'means {arg} {where_text(e.where)}')
                means_lines(e, out)
        if not hits: die(None, f'query: no rule or meaning {arg}')
    elif verb == 'notes':
        if not arg.startswith('@') or len(arg) < 2: die(None, 'query: notes @WORD')
        word = arg[1:]
        w, top, over, _ = parse_program(path, args, overlays, read)
        for n in walk(top + over):
            x = n.rule if n.kind == RULE else n.shape
            has = lambda ns: [t for t in ns if t[1].data.name == word]
            arms = [_Arm(has(m.notes)) for m in x.arms] if n.kind == RULE else ()
            notes = has(x.notes)
            if not notes and not any(a.notes for a in arms): continue
            head = f'rule {rule_id(x)}' if n.kind == RULE else f'shape {shape_id(x)}'
            out.append(f'{head} {where_text(n.where)}')
            note_lines(notes, arms, 1, out)
    else:
        die(None, 'query: encode TEXT, line FILE:LINE, rules HEAD, class NAME, show ID, means ID or notes @WORD')
    return ''.join(l + '\n' for l in out)
