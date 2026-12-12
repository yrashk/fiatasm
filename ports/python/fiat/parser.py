"""The parser: statement lines to nodes, rules and shapes (SPEC 3, 6, 9, 12). fiat0: parse.

Layer: port L1. Consumes the loader's lines; builds fiat.nodes objects.
Invariants:
- `ghost NAME` at any depth declares NAME a ghost as it is parsed, unless NAME is a
  capture of an enclosing rule or shape (Sym.captured, set while its body parses);
- a top-level `with "path"` outside an overlay queues a source overlay on the Ctx;
- shape exclusions are stored newest first (model order, docs/MODEL.md).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Optional

from .nodes import IF, RULE, SHAPE, STMT, Arm, Exclusion, Node, Pat, Rule, Shape, ShapeLine
from .tokens import ID, NUM, STR, Sym, Tok, Where, die, is_op, is_word

if TYPE_CHECKING:
    from .world import World


def resolve(base: Optional[str], rel: str) -> str:
    """rel, relative to the directory of the file base (as fiat0 joins paths)."""
    sl = base.rfind('/') if base else -1
    return rel if rel.startswith('/') or sl < 0 else base[:sl + 1] + rel


def pattern(t: list[Tok], where: Where, intern: Callable[[str], Sym]) -> list[Pat]:
    """A rule pattern: the head word, then captures (NAME or NAME:CLASS) and literals.
    A quoted word after the head is a literal word."""
    if not t or t[0].kind != ID: die(where, 'a rule begins with a word')
    p, i = [Pat(1, t[0])], 1
    while i < len(t):
        x = t[i]
        if x.kind == ID:
            q = Pat(0, x, x.data)
            if i + 2 < len(t) and is_op(t[i + 1], ':') and t[i + 2].kind == ID:
                q.cls = t[i + 2].data; i += 2
            p.append(q)
        elif x.kind == STR: p.append(Pat(1, Tok(ID, intern(x.data))))
        else: p.append(Pat(1, x))
        i += 1
    return p


def _mark_captures(p: list[Pat], many: Optional[Sym], on: int) -> None:
    """Mark (on = 1) or unmark the capture names of pattern p and gap name many."""
    for q in p:
        if not q.lit: q.cap.captured = on
    if many: many.captured = on


def _arrow(t: list[Tok]) -> int:
    """The index of the first '=>' in t, or -1."""
    return next((i for i, x in enumerate(t) if is_op(x, '=>')), -1)


class Parser:
    """Parses one file's lines (from fiat.loader.Loader) into nodes."""

    def __init__(self, world: World, lines: list, meant: dict, notes: Optional[dict] = None) -> None:
        self.world = world
        self.lines = lines
        self.meant = meant
        self.notes = notes if notes is not None else {}   # id(line) -> its annotations

    def _add(self, out: list[Node], n: Node) -> Node:
        t = n.toks
        if n.kind == STMT and len(t) > 1 and is_word(t[0], 'ghost') and t[1].kind == ID and not t[1].data.captured:
            t[1].data.ghost = 1
        out.append(n)
        return n

    def _at_end(self, p: int) -> bool:
        L = self.lines
        return p < len(L) and len(L[p][0]) == 1 and is_word(L[p][0][0], 'end')

    def _begins_word(self, p: int, name: str) -> bool:
        return p < len(self.lines) and is_word(self.lines[p][0][0], name)

    def _begins_op(self, p: int, op: str) -> bool:
        return p < len(self.lines) and is_op(self.lines[p][0][0], op)

    def parse(self, out: list[Node], p: int, inner: bool) -> int:
        """Parse lines from p onto out; inner: stop at end, else or '|'. The next line."""
        L, ctx, intern = self.lines, self.world.ctx, self.world.intern
        while p < len(L):
            t, w = L[p]
            h = t[0]
            if inner and (is_word(h, 'end') or is_word(h, 'else') or is_op(h, '|')): return p
            if not inner and not ctx.loading_overlay and is_word(h, 'with'):
                if len(t) != 2 or t[1].kind != STR: die(w, 'with "path"')
                ctx.src_overs.append(resolve(w[0], t[1].data)); p += 1; continue
            if is_word(h, 'if'):
                n = Node(IF, t[1:], w)
                p = self.parse(n.then, p + 1, True)
                if self._begins_word(p, 'else'): p = self.parse(n.orelse, p + 1, True)
                if not self._at_end(p): die(w, 'block has no end')
                p += 1; self._add(out, n)
            elif is_word(h, 'rule'):
                if len(t) == 1:
                    p = self._parse_shape(out, p, w); continue
                p = self._parse_rule(out, p, t, w)
            elif is_word(h, 'end') or is_word(h, 'else'):
                die(w, 'stray end' if h.data.name == 'end' else 'stray else')
            else:
                self._add(out, Node(STMT, t, w)); p += 1
        return p

    def _parse_rule(self, out: list[Node], p: int, t: list[Tok], w: Where) -> int:
        """A rule from its header line p: one line `rule P => S`, or a block with arms."""
        L, intern = self.lines, self.world.intern
        a = _arrow(t)
        n = Node(RULE, where=w); r = n.rule = Rule(w)
        mt = self.meant.get(id(L[p]))
        if mt is not None and mt[0] is L[p]: r.means = mt[1]
        r.notes = self.notes.get(id(L[p]), [])
        if a >= 0:
            r.pat = pattern(t[1:a], w, intern); m = Arm(); r.arms.append(m); _mark_captures(r.pat, None, 1)
            self._add(m.body, Node(STMT, t[a + 1:], w)); p += 1
        else:
            r.pat = pattern(t[1:], w, intern); p += 1; _mark_captures(r.pat, None, 1)
            if not self._begins_op(p, '|'):
                m = Arm(); r.arms.append(m); p = self.parse(m.body, p, True)
            else:
                while self._begins_op(p, '|'):
                    m = Arm(); r.arms.append(m); x, xw = L[p]
                    m.notes = self.notes.get(id(L[p]), [])
                    b = _arrow(x)
                    if b >= 0:
                        m.guard = x[1:b]; self._add(m.body, Node(STMT, x[b + 1:], xw)); p += 1
                    else:
                        m.guard = x[1:]; p = self.parse(m.body, p + 1, True)
            if not self._at_end(p): die(w, 'block has no end')
            p += 1
        _mark_captures(r.pat, None, 0); self._add(out, n)
        return p

    def _parse_shape(self, out: list[Node], p: int, w: Where) -> int:
        """A shape from its `rule` line p: lines up to `=> [if E]`, then the body."""
        L, intern = self.lines, self.world.intern
        q = p + 1
        while q < len(L) and not self._begins_op(q, '=>'): q += 1
        if q == len(L): die(w, 'shape has no =>')
        s = Shape(w)
        s.notes = self.notes.get(id(L[p]), [])
        for i in range(p + 1, q):
            x, xw = L[i]
            pv = s.lines[-1] if s.lines else None
            l = ShapeLine()
            if x[0].kind == ID and x[0].data.many:
                l.many, l.hi = x[0].data, -1
                if (len(x) == 4 and x[1].kind == NUM and is_op(x[2], ',') and x[3].kind == NUM
                        and 0 <= x[1].value <= x[3].value):
                    l.lo, l.hi = x[1].value, min(x[3].value, 1 << 24)
                elif len(x) != 1: die(xw, 'a gap is NAME... MIN, MAX')
            elif is_op(x[0], '!'):
                if not pv or not pv.many or pv.hi < 0: die(xw, '! follows a gap')
                nq = Exclusion(); pv.nots.insert(0, nq)
                if len(x) == 3 and is_word(x[1], 'has') and x[2].kind == ID: nq.has = x[2].data
                elif len(x) == 3 and x[1].kind == ID and is_op(x[2], ':'): nq.pat = [Pat(0, x[1], x[1].data), Pat(1, x[2])]
                else: nq.pat = pattern(x[1:], xw, intern)
                continue
            elif len(x) == 2 and x[0].kind == ID and is_op(x[1], ':'): l.pat = [Pat(0, x[0], x[0].data), Pat(1, x[1])]
            else: l.pat = pattern(x, xw, intern)
            if pv and l.many and pv.many: die(xw, 'two open runs in a row')
            s.lines.append(l)
        if not s.lines or s.lines[0].many or s.lines[-1].many: die(w, 'a shape begins and ends with a statement')
        g = L[q][0]
        if len(g) > 1:
            if not is_word(g[1], 'if'): die(w, 'expected => or => if E')
            s.guard = g[2:]
        for l in s.lines: _mark_captures(l.pat, l.many, 1)
        p = self.parse(s.body, q + 1, True)
        if not self._at_end(p): die(w, 'block has no end')
        for l in s.lines: _mark_captures(l.pat, l.many, 0)
        n = Node(SHAPE, where=w); n.shape = s; self._add(out, n)
        return p + 1
