"""Shapes (SPEC 9): fitting a window of statements and applying the shape body.
fiat0: window, fit, apply_shape (and allowed, mentions, agree).

Layer: port L2, a mixin of fiat.world.World. Hot path.
An item is (node, captures, has_pos, pos, path): a node to run, with what inst
needs to instantiate it. Speed deviations from fiat0 (docs/PORTS.md), none of
which changes a result:
- lines are cached per window (line_cache): nothing runs while a window fits,
  so an item's instance cannot change during it;
- first-word skip: a shape whose first line starts with another literal word
  is not tried; the candidates are indexed per round by first token;
- window leaves the first item's instance in first_line for execute to reuse.
"""
from __future__ import annotations

from typing import Optional

from .nodes import STMT, Shape, ShapeLine
from .patterns import FAIL, Cap, lookup
from .tokens import GRP, ID, INT, Tok, die, same_token, same_tokens, token_key

Item = tuple   # (Node, Optional[Cap], has_pos, pos, path)


def _agree(caps: Optional[Cap], m: Optional[Cap], exclude: Optional[str]) -> bool:
    """Every capture in m that caps also has holds the same tokens there (never at exclude)."""
    while m is not None:
        h = lookup(caps, m.name)
        if h is not None and (h.items is not None or not same_tokens(h.toks, m.toks, exclude)): return False
        m = m.next
    return True


class ShapeFitter:
    """Fits and applies shapes, for World."""

    def _line(self, it: Item) -> Optional[list[Tok]]:
        """The instantiated statement of item it (None for a block node), cached per window."""
        n = it[0]
        if n.kind != STMT: return None
        lc = self.line_cache
        if lc is None: return self.inst(n.toks, it[1], it[2], it[3], it[4])
        r = lc.get(id(it))
        if r is None:
            r = lc[id(it)] = self.inst(n.toks, it[1], it[2], it[3], it[4])
        return r

    def _hit(self, l: ShapeLine, t: Optional[list[Tok]], c: Optional[Cap]):
        return self.match(l.pat, 0, t, 0, c) if t else FAIL

    def _mentions(self, t: list[Tok], w: list[Tok]) -> bool:
        """t contains the tokens w, or (w one name) a name of the same class and value."""
        nw = len(w)
        for i, x in enumerate(t):
            if x.kind == GRP and self._mentions(x.data, w): return True
            if i + nw <= len(t) and same_tokens(t[i:i + nw], w): return True
            if nw == 1 and x.kind == ID and w[0].kind == ID:
                a, b = self.read_name(x.data), self.read_name(w[0].data)
                if a[0] == INT and b[0] == INT and a[4] is not None and a[4] is b[4] and a[2] == b[2]: return True
        return False

    def _allowed(self, s: Shape, caps: Optional[Cap]) -> bool:
        """The gaps' exclusions and the guard admit this fit of s."""
        for l in s.lines:
            r = lookup(caps, l.many) if l.nots else None
            if r is None: continue
            for it in r.items:
                t = self._line(it)
                for q in l.nots:
                    if q.has is not None:
                        c = lookup(caps, q.has)
                        if c is not None and c.items is None and t and self._mentions(t, c.toks): return False
                    elif t:
                        m = self.match(q.pat, 0, t, 0, None)
                        if m is not FAIL and _agree(caps, m, None): return False
        if not s.guard: return True
        v = self.evaluate(self.inst(s.guard, caps, 1, self.pos, ''))
        return v[0] == INT and v[2] != 0

    def fit(self, s: Shape, k: int, it: list[Item], i: int, caps: Optional[Cap]):
        """Match shape s from line k against items it[i:]: (captures, index past the items used), or None."""
        n = len(it)
        if k == len(s.lines): return (caps, i) if self._allowed(s, caps) else None
        l = s.lines[k]
        if l.many is None:
            if i >= n: return None
            m = self._hit(l, self._line(it[i]), None)
            if m is FAIL or not _agree(caps, m, '$'): return None
            while m is not None:
                if lookup(caps, m.name) is None: caps = Cap(m.name, m.toks, caps)
                m = m.next
            return self.fit(s, k + 1, it, i + 1, caps)
        if l.hi >= 0:   # a bounded gap: lo..hi statements, shortest first
            j = i
            while j < n and j <= i + l.hi:
                if j > i and it[j - 1][0].kind != STMT: return None
                if j - i >= l.lo:
                    r = self.fit(s, k + 1, it, j, Cap(l.many, [], caps, it[i:j]))
                    if r: return r
                j += 1
            return None
        # an open block: up to the next line's match, nesting on the first line's
        d = 0
        for j in range(i, n):
            t = self._line(it[j])
            if self._hit(s.lines[k + 1], t, None) is not FAIL:
                if d: d -= 1
                else:
                    r = self.fit(s, k + 1, it, j, Cap(l.many, [], caps, it[i:j]))
                    if r: return r
            elif self._hit(s.lines[0], t, None) is not FAIL: d += 1
        return None

    def _candidates(self, x0: Tok) -> list[Shape]:
        """The shapes that can fit a statement starting with token x0, newest first.

        A shape whose first line starts with a literal word cannot fit a statement
        that does not start with it. Shapes are declared only at top level, so the
        chain is fixed by its heads within a round; the index is per round."""
        heads = (self.over_shapes, self.shapes)
        ix = self.shape_index.get(heads)
        if ix is None: ix = self.shape_index[heads] = {}
        k = token_key(x0)
        r = ix.get(k) if k is not None else None
        if r is None:
            r, s = [], self.over_shapes or self.shapes
            while s is not None:
                l0 = s.lines[0]
                if not (l0.many is None and l0.pat and l0.pat[0].lit and not same_token(x0, l0.pat[0].tok)): r.append(s)
                s = s.older
            if k is not None: ix[k] = r
        return r

    def window(self, it: list[Item], b: int):
        """The shape fitting items it[b:]: (shape, captures, items used), or None.

        Leaves self.first_line, the instantiated it[b], for execute to reuse when no shape fits."""
        self.first_line = None
        if b >= len(it) or (self.over_shapes is None and self.shapes is None): return None
        x = it[b]; n = x[0]
        if n.kind != STMT: return None
        t0 = self.first_line = self.inst(n.toks, x[1], x[2], x[3], x[4])
        if not t0: return None
        cs = self._candidates(t0[0])
        if not cs: return None
        was, self.line_cache = self.line_cache, {id(x): t0}
        try:
            for s in cs:
                r = self.fit(s, 0, it, b, None)
                if r: return s, r[0], r[1] - b
            return None
        finally:
            self.line_cache = was

    def apply_shape(self, w: tuple, depth: int) -> None:
        """Run the body of the shape window w found, as a new apply site."""
        if depth > 256: die(self.at, 'rules nest too deep')
        was, me = self.site, self._sub(self.site, self.count)
        self.count += 1; save = self.count
        self.count, self.site = 0, me
        self._seq(w[0].body, w[1], self.pos, me, depth + 1)
        self.count, self.site = save, was
