"""Builders for generated models (fiat.codegen): a program as Python code, no parser.

Layer: port L4. A module written by `fiat-py --emit-code IN OUT` calls these to
build the same World, nodes, overlays and meanings that loading IN would. Its
`program(read)` returns (world, top, over); `run(read)` assembles it.

Tokens are tuples: (ID, sym, local), (OP, text), (NUM, value), (POS, value),
(STR, text), (GRP, [tokens]). Patterns are (lit, token, capture, class), with
symbols as indexes into the module's SYMS table.
"""
from .engine import (NUM, STR, ID, OP, POS, GRP, STMT, IF, RULE, SHAPE, Tok, Pat, Arm, Rule, Shape,
                     SLine, Not, Node, Meaning, Decl, World, Ctx, link_program, run_program)


class Builder:
    def __init__(self, read, syms, ghosts=(), units=()):
        self.w = World(Ctx(read))
        self.y = [self.w.sy(n) for n in syms]            # the symbol table, in the original order
        for i in ghosts: self.y[i].ghost = 1
        for i, b in units: self.y[i].ubytes, self.y[i].has_unit = b, 1

    def toks(self, spec):
        o = []
        for x in spec:
            k = x[0]
            if k == ID: o.append(Tok(ID, self.y[x[1]], n=x[2]))
            elif k == OP: o.append(Tok(OP, x[1]))
            elif k == STR: o.append(Tok(STR, x[1], n=len(x[1])))
            elif k == GRP: g = self.toks(x[1]); o.append(Tok(GRP, g, n=len(g)))
            else: o.append(Tok(k, v=x[1]))
        return o

    def sym(self, i):
        return None if i is None else self.y[i]

    def pat(self, spec):
        return [Pat(lit, self.toks([t])[0], self.sym(cap), self.sym(cls)) for lit, t, cap, cls in spec]

    def stmt(self, t, w):
        return Node(STMT, self.toks(t), w)

    def if_(self, t, a, b, w):
        n = Node(IF, self.toks(t), w); n.a, n.b = a, b
        return n

    def meaning(self, w, pat, lines):
        m = Meaning(w)
        m.pat = self.pat(pat) if pat is not None else None
        m.lines = [self.toks(t) for t in lines]
        return m

    def rule(self, w, pat, arms, means=None):
        n = Node(RULE, w=w); r = n.r = Rule(w)
        r.pat = self.pat(pat)
        for guard, body in arms:
            m = Arm(); m.guard = self.toks(guard); m.body = body; r.arms.append(m)
        r.means = means
        return n

    def shape(self, w, lines, guard, body):
        n = Node(SHAPE, w=w); s = n.sh = Shape(w)
        for many, lo, hi, nots, pat in lines:
            l = SLine(); l.many, l.lo, l.hi = self.sym(many), lo, hi
            for has, p in nots:
                q = Not(); q.has = self.sym(has); q.pat = self.pat(p) if p is not None else []
                l.nots.append(q)
            l.pat = self.pat(pat)
            s.l.append(l)
        s.guard = self.toks(guard); s.body = body
        return n

    def decl(self, kind, t, w):
        return Decl(kind, self.toks(t), w)

    def done(self, top, over, extras):
        self.w.extras = extras
        return self.w, top, over


def run(program, args=(), read=None):
    """Assemble a generated program with ARGs (as fiat0's ARG...): the image, or FiatErrors."""
    w, top, over = program(read)
    w.ctx.args = list(args)
    return run_program(w, top, link_program(w, over))
