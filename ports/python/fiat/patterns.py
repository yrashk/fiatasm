"""Pattern matching and instantiation (SPEC 6, 7). fiat0: match, inst.

Layer: port L2, a mixin of fiat.world.World. Hot path.
Captures are a linked list of Cap, newest first, so a nested match shares its
tail with the caller; FAIL (not None) marks no match, since None is the empty list.
Invariants: inst never changes its input; tokens other than names and `$` are
shared between the statement and its instance.
"""
from __future__ import annotations

from typing import Optional

from .nodes import Pat
from .tokens import GRP, ID, OP, POS, UNK, Sym, Tok, is_edge, same_token

FAIL = object()


class Cap:
    """A capture: name, its tokens, the next older capture; items: the items a gap captured."""
    __slots__ = ('name', 'toks', 'items', 'next')

    def __init__(self, name: Sym, toks: list[Tok], nxt: Optional[Cap], items: Optional[list] = None) -> None:
        self.name, self.toks, self.next, self.items = name, toks, nxt, items


def lookup(c: Optional[Cap], s: Sym) -> Optional[Cap]:
    """The newest capture named s in the list c, or None."""
    while c is not None:
        if c.name is s: return c
        c = c.next
    return None


class Matcher:
    """Matches patterns and instantiates statements, for World."""

    def match(self, p: list[Pat], pi: int, t: list[Tok], ti: int, caps: Optional[Cap]):
        """Match pattern p[pi:] against tokens t[ti:]: the captures (prepended to caps), or FAIL."""
        np, nt = len(p) - pi, len(t) - ti
        if not np: return caps if not nt else FAIL
        if not nt: return FAIL
        q = p[pi]
        if q.lit:
            if not same_token(t[ti], q.tok): return FAIL
            return self.match(p, pi + 1, t, ti + 1, caps)
        if q.cls is not None:
            x = t[ti]
            if x.kind != ID: return FAIL
            v = self.read_name(x.data)
            if v[0] == UNK or v[4] is not q.cls: return FAIL
            return self.match(p, pi + 1, t, ti + 1, Cap(q.cap, t[ti:ti + 1], caps))
        d = 0
        for e in range(ti, len(t)):
            x = t[e]
            if x.kind == OP:
                s = x.data
                if s == '(' or s == '[': d += 1
                elif s == ')' or s == ']':
                    if not d: return FAIL
                    d -= 1
                elif s == ',' and not d: return FAIL
            if not d:
                r = self.match(p, pi + 1, t, e + 1, Cap(q.cap, t[ti:e + 1], caps))
                if r is not FAIL: return r
        return FAIL

    def inst(self, t: list[Tok], caps: Optional[Cap], has_pos: int, pos: int, path: str) -> list[Tok]:
        """Statement t with its captures put in, `$` as pos (when has_pos), and .locals
        renamed for the apply site path (or the current label scope at top level)."""
        e = self.plans.get(id(t))
        if e is None or e[0] is not t:   # the entry holds t, so its id is not reused
            e = self.plans[id(t)] = (t, [i for i, x in enumerate(t) if x.kind == ID or (x.kind == OP and x.data == '$')])
        o, spliced = t[:], False   # only names and $ can change: copy the rest at once
        for i in e[1]:
            x = t[i]
            if x.kind == ID:
                s = x.data
                c = caps
                while c is not None and c.name is not s: c = c.next
                if c is not None and c.items is None and not s.many:
                    if len(c.toks) == 1: o[i] = c.toks[0]
                    else: o[i] = Tok(GRP, c.toks, n=len(c.toks)); spliced = True
                elif s.local:
                    nm = f'~{self.cell}{path}{s.name}' if path else self.scope.name + s.name
                    o[i] = Tok(ID, self.intern(nm), n=1)
            elif has_pos:
                o[i] = Tok(POS, value=pos)
        if not spliced: return o
        # a multi-token capture standing alone as an item is spliced in, not grouped
        r, n = [], len(o)
        for i, x in enumerate(o):
            if x.kind == GRP and (i < 2 or is_edge(o[i - 1])) and (i + 1 == n or is_edge(o[i + 1])): r.extend(x.data)
            else: r.append(x)
        return r
