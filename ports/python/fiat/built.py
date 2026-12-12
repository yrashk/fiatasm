"""Builders for generated models (fiat.codegen): a program as Python code, no parser.

Layer: port L4. A module written by `fiat-py --emit-code IN OUT` calls these to
build the same World, nodes, overlays and meanings that loading IN would. Its
`program(read)` returns (world, top, over); `run(args, read)` assembles it.

Tokens are tuples: (ID, sym, local), (OP, text), (NUM, value), (POS, value),
(STR, text), (GRP, [tokens]). Patterns are (lit, token, capture, class), with
symbols as indexes into the module's SYMS table.
Invariants: symbols are interned in SYMS order, so the world matches the
parsed one symbol for symbol; this API is what generated code calls.
"""
from __future__ import annotations

from typing import Callable, Iterable, Optional

from .engine import link_program, run_program
from .nodes import IF, RULE, SHAPE, STMT, Arm, Decl, Exclusion, Meaning, Node, Pat, Rule, Shape, ShapeLine
from .tokens import GRP, ID, OP, STR, Sym, Tok, Where
from .world import Ctx, World


class Builder:
    """Builds one generated program's world and nodes."""

    def __init__(self, read, syms: Iterable[str], ghosts: Iterable[int] = (),
                 units: Iterable[tuple[int, str]] = ()) -> None:
        self.w = World(Ctx(read))
        self.y = [self.w.intern(n) for n in syms]        # the symbol table, in the original order
        for i in ghosts: self.y[i].ghost = 1
        for i, b in units: self.y[i].unit_bytes, self.y[i].has_unit = b, 1

    def toks(self, spec: list[tuple]) -> list[Tok]:
        o = []
        for x in spec:
            k = x[0]
            if k == ID: o.append(Tok(ID, self.y[x[1]], n=x[2]))
            elif k == OP: o.append(Tok(OP, x[1]))
            elif k == STR: o.append(Tok(STR, x[1], n=len(x[1])))
            elif k == GRP: g = self.toks(x[1]); o.append(Tok(GRP, g, n=len(g)))
            else: o.append(Tok(k, value=x[1]))
        return o

    def sym(self, i: Optional[int]) -> Optional[Sym]:
        return None if i is None else self.y[i]

    def pat(self, spec: list[tuple]) -> list[Pat]:
        return [Pat(lit, self.toks([t])[0], self.sym(cap), self.sym(cls)) for lit, t, cap, cls in spec]

    def stmt(self, t: list[tuple], w: Where) -> Node:
        return Node(STMT, self.toks(t), w)

    def if_(self, t: list[tuple], a: list[Node], b: list[Node], w: Where) -> Node:
        n = Node(IF, self.toks(t), w); n.then, n.orelse = a, b
        return n

    def meaning(self, w: Where, pat: Optional[list[tuple]], lines: list[list[tuple]]) -> Meaning:
        m = Meaning(w)
        m.pat = self.pat(pat) if pat is not None else None
        m.lines = [self.toks(t) for t in lines]
        return m

    def rule(self, w: Where, pat: list[tuple], arms: list[tuple], means: Optional[Meaning] = None,
             notes: list = ()) -> Node:
        """arms: (guard, body) or (guard, body, notes); notes: annotations, each token list from `@`."""
        n = Node(RULE, where=w); r = n.rule = Rule(w)
        r.pat = self.pat(pat)
        for a in arms:
            m = Arm(); m.guard = self.toks(a[0]); m.body = a[1]; r.arms.append(m)
            if len(a) > 2: m.notes = [self.toks(t) for t in a[2]]
        r.means = means
        r.notes = [self.toks(t) for t in notes]
        return n

    def shape(self, w: Where, lines: list[tuple], guard: list[tuple], body: list[Node], notes: list = ()) -> Node:
        n = Node(SHAPE, where=w); s = n.shape = Shape(w)
        for many, lo, hi, nots, pat in lines:
            l = ShapeLine(); l.many, l.lo, l.hi = self.sym(many), lo, hi
            for has, p in nots:
                q = Exclusion(); q.has = self.sym(has); q.pat = self.pat(p) if p is not None else []
                l.nots.append(q)
            l.pat = self.pat(pat)
            s.lines.append(l)
        s.guard = self.toks(guard); s.body = body
        s.notes = [self.toks(t) for t in notes]
        return n

    def decl(self, kind: str, t: list[tuple], w: Where) -> Decl:
        return Decl(kind, self.toks(t), w)

    def done(self, top: list[Node], over: list[Node], extras: list) -> tuple[World, list[Node], list[Node]]:
        self.w.extras = extras
        return self.w, top, over


def run(program: Callable, args: Iterable[str] = (), read=None) -> bytes:
    """Assemble a generated program with ARGs (as fiat0's ARG...): the image, or FiatErrors."""
    w, top, over = program(read)
    w.ctx.args = list(args)
    return run_program(w, top, link_program(w, over))
