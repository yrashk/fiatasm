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

Recording is free when no query runs: a Trace replaces execute and apply_shape
on one world only, and apply checks `world.trace is not None` once per rule.
Trees describe the final round, the one whose bytes are the image.
"""
from __future__ import annotations

from typing import Iterable, Optional

from .engine import run_program, parse_program
from .model import node as model_node, rule_id, shape_text, digest, toks, where as where_text
from .nodes import IF, RULE, SHAPE, STMT, Node, Rule, Shape
from .tokens import M64, die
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


def walk(nodes: list[Node]):
    """Every rule and shape node, nested ones included, in model order."""
    for n in nodes:
        if n.kind in (RULE, SHAPE): yield n
        elif n.kind == IF:
            yield from walk(n.then); yield from walk(n.orelse)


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
    else:
        die(None, 'query: encode TEXT, line FILE:LINE, rules HEAD, class NAME or show ID')
    return ''.join(l + '\n' for l in out)
