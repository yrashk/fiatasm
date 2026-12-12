"""Execution and settling (SPEC 3, 5, 6, 8, 12). fiat0: exec, apply, settle.

Layer: port L2, a mixin of fiat.world.World. Hot path.
A round runs the whole program from position 0; settle repeats rounds until no
decree, ghost or ratchet floor changes. Rules chain newest first per head:
overlay rules (Sym.over) above program rules (Sym.rules, valid for the round
they were declared in). Every apply site has a path (site), from which .locals
and ratchet floors are named, so they are the same in every round.
Invariants: a round's output depends only on the previous round's decrees and
floors; the dict and set walks here only compute a changed flag, so their
order never reaches output.
"""
from __future__ import annotations

from typing import Optional

from .evaluation import split_item
from .nodes import IF, RULE, SHAPE, STMT, Node, Rule
from .patterns import FAIL, Cap, lookup
from .shapes import Item
from .tokens import BYTES, ID, INT, M64, OP, STR, UNK, UNKV, Sym, Tok, die, is_op


class Executor:
    """Runs statements and settles rounds, for World."""

    def _sub(self, p: str, n: int) -> str:
        """The path of the n-th apply site under path p."""
        r = f'{p}.{n}'
        if len(r) >= 4096: die(self.at, 'rules nest too deep')
        return r

    def decree(self, s: Sym, v: int, k: int, cls: Optional[Sym]) -> None:
        """Set name s for this round (SPEC 5): once per round, last round kept in old."""
        n = (INT, k, v, None, cls)
        if s.round == self.round:
            self.err(f'{s.name} decreed twice'); s.val = n; return
        s.old = s.val if s.round == self.round - 1 else UNKV
        s.val, s.round = n, self.round
        self.n_decreed += 1

    def _seq(self, v: list[Node], caps: Optional[Cap], d: int, path: str, depth: int) -> None:
        self._run_items([(n, caps, 1, d, path) for n in v], depth)

    def _run_items(self, it: list[Item], depth: int) -> None:
        """Run items in order, letting shapes take windows of them; a gap name
        standing alone is replaced by the items it captured."""
        i = 0
        while i < len(it):
            x, caps = it[i][0], it[i][1]
            if x.kind == STMT and len(x.toks) == 1 and x.toks[0].kind == ID and x.toks[0].data.many:
                c = lookup(caps, x.toks[0].data)
                if c is not None:
                    it = it[:i] + list(c.items or []) + it[i + 1:]; continue
            w = self.window(it, i)
            if w:
                self.apply_shape(w, depth); i += w[2]
            else:
                # with $ given, execute instantiates exactly the line window just did
                self.execute(x, caps, it[i][3] if it[i][2] else self.pos, it[i][4], depth,
                             self.first_line if it[i][2] else None)
                i += 1

    def _first(self, h: Sym) -> Optional[Rule]:
        """The newest rule for head h."""
        return h.over if h.over else h.rules if h.rules_round == self.round else None

    def _below(self, r: Rule, h: Sym) -> Optional[Rule]:
        """The rule after r for head h: overlay rules lead into program rules."""
        return r.older if r.older else h.rules if r.over and h.rules_round == self.round else None

    def apply(self, t: list[Tok], depth: int, skip: Optional[Rule]) -> None:
        """Apply the newest rule matching t (below skip, for `next`), from its ratchet floor (SPEC 6)."""
        h = t[0].data; r = self._first(h)
        if skip is not None:
            while r is not None and r is not skip: r = self._below(r, h)
            r = self._below(r, h) if r is not None else self._first(h)
        me = self._sub(self.site, self.count)
        fl = self.intern(f'^{self.cell}{me}')
        f, idx, hits, here = fl.floor, -1, 0, self.pos
        while r is not None:
            caps = self.match(r.pat, 0, t, 0, None)
            if caps is FAIL:
                r = self._below(r, h); continue
            if not hits: self.count += 1
            hits += 1
            for m in r.arms:
                idx += 1
                if idx < f: continue
                if m.guard:
                    v = self.evaluate(self.inst(m.guard, caps, 1, here, me))
                    if v[0] == INT:
                        if not v[2]: continue
                    else: self.err('guard: unknown value')
                if idx != fl.floor and idx:
                    fl.floor = idx; self.changed = self.moved = 1
                if self.trace is not None: self.trace.rule(r, m)   # L3 query (fiat.query)
                was, save, held = self.site, self.count, self.current_rule
                self.count, self.site, self.current_rule = 0, self._sub(me, idx), r
                self._seq(m.body, caps, here, self.site, depth + 1)
                self.count, self.site, self.current_rule = save, was, held
                return
            r = self._below(r, h)
        self.err(f"{'no arm applies' if hits else 'no rule'}: {h.name}")

    def _emit(self, v: int, width: int) -> None:
        self.out += (v & M64).to_bytes(8, 'little')[:width]; self.pos += width

    def _set_ghost(self, t: list[Tok]) -> None:
        """`ghost NAME = E` or `ghost NAME[E] = E` (SPEC 8); E may be `?`."""
        i, mem, ix = 2, 0, 0
        n = len(t)
        if n > 2 and is_op(t[2], '['):
            j = n
            for q in range(n):
                x = t[q]
                if x.kind == OP and x.data == '=': j = q; break
            mem = 1
            v = self.evaluate(t[3:j - 1] if j - 1 > 3 else [])
            if v[0] != INT:
                self.err('ghost: unknown index'); return
            ix, i = v[2], j
        if i >= n or t[1].kind != ID or not is_op(t[i], '='):
            self.err('ghost NAME = E, or ghost NAME[E] = E'); return
        s = t[1].data
        if not s.ghost:
            self.err(f'ghost: {s.name} is not a ghost'); return
        e = t[i + 1:]; v = UNKV
        if not (len(e) == 1 and is_op(e[0], '?')):
            v = self.evaluate(e)
            if v[0] == UNK: self.err('ghost: unknown value')
            if v[0] == INT and len(e) == 1 and e[0].kind == ID: v = v[:4] + (self.read_name(e[0].data)[4],)
        if mem:
            g = self.ghost_cell(s, ix); g.value = v; g.round = self.round
        else:
            s.ghost_val, s.ghost_round, s.ghost_flow = v, self.round, self.flow

    def execute(self, n: Node, caps: Optional[Cap], d: int, path: str, depth: int,
                pre: Optional[list[Tok]] = None) -> None:
        """Run node n with captures caps, `$` = d, at apply site path.
        pre: n's statement already instantiated with these captures, d and path."""
        if depth > 256: die(self.at, 'rules nest too deep')
        if n.kind == IF:
            v = self.evaluate(self.inst(n.toks, caps, 1, d, path))
            if v[0] != INT:
                self.err('if: condition is unknown'); v = UNKV
            self._seq(n.then if v[2] else n.orelse, caps, d, path, depth); return
        if n.kind != STMT: die(n.where, 'rule inside a block')
        t = pre if pre is not None else self.inst(n.toks, caps, 1, d, path)
        if not t or t[0].kind != ID:
            self.err('statement begins with a word'); return
        h = t[0].data; hn = h.name; r = t[1:]
        if len(t) == 2 and is_op(t[1], ':'):   # a label
            self.decree(h, self.pos, 1, None); self.flow += 1
            if not path and not t[0].n: self.scope = h
        elif hn == 'let':
            cls, i = None, 2
            if len(t) > 3 and is_op(t[2], ':'):
                cls = t[3].data if t[3].kind == ID else None; i = 4
            if i >= len(t) or not is_op(t[i], '=') or t[1].kind != ID:
                self.err('let NAME [: CLASS] = EXPR'); return
            a = self.evaluate(t[i + 1:])
            if a[0] == BYTES: self.err('a name holds a number')
            elif a[0] == UNK: self.err('let: unknown value')
            else: self.decree(t[1].data, a[2], a[1], cls)
        elif hn == 'emit':
            e, i = split_item(r, 0)
            x = self.evaluate(e)
            if x[0] != INT or x[2] not in (1, 2, 4, 8):
                self.err('emit: width is 1, 2, 4 or 8'); return
            x = x[2]
            while i <= len(r):
                e, i = split_item(r, i)
                a = self.evaluate(e)
                if a[0] == BYTES:
                    for ch in a[3]: self._emit(ord(ch), x)
                else:
                    v = a[2]
                    if a[0] == UNK:
                        self.err('emit: unknown value'); v = 0
                    elif x < 8 and (v < -(1 << (8 * x - 1)) or v >= 1 << (8 * x)):
                        self.err(f'emit: {v} does not fit {x} bytes')
                    self._emit(v, x)
        elif hn == 'fill':
            e, i = split_item(r, 0)
            v = self.evaluate(e)
            if v[0] != INT or v[2] < 0 or v[2] > 1 << 26:
                self.err('fill: bad count'); v = 0
            else: v = v[2]
            x = 0
            if i <= len(r):
                e, i = split_item(r, i)
                b = self.evaluate(e)
                if b[0] != INT: self.err('fill: unknown byte')
                else: x = b[2]
            self.pos += v; self.out += bytes([x & 255]) * v
        elif hn == 'org':
            v = self.evaluate(r)
            if v[0] == INT: self.org, self.has_org = v[2], 1
            else: self.err('org: unknown')
        elif hn == 'assert':
            e, i = split_item(r, 0)
            v = self.evaluate(e)
            if v[0] != INT: self.err('assert: unknown')
            elif not v[2]:   # a why that is one string token after the comma joins the message
                self.err('assert failed: ' + r[i].data if i == len(r) - 1 and r[i].kind == STR else 'assert failed')
        elif hn == 'ghost': self._set_ghost(t)
        elif hn == 'next' and len(t) > 1 and self.current_rule is not None and t[1].kind == ID:
            self.apply(r, depth, self.current_rule)
        else: self.apply(t, depth, None)

    def settle(self, top: list[Node], last_over: Optional[object]) -> None:
        """Run rounds until nothing changes (SPEC 5). last_over: the oldest overlay
        shape, relinked each round above the program's newest shape."""
        it = [(n, None, 0, 0, '') for n in top]
        quiet = 0
        while True:
            self.round += 1; self.changed = int(self.round == 1); self.moved = self.n_decreed = 0; self.flow += 1
            self.pos = 0; self.out = bytearray(); self.errs = []; self.scope = self.intern(''); self.shapes = None
            self.shape_index = {}
            if last_over is not None: last_over.older = None
            i = 0
            while i < len(top):
                n = top[i]
                if n.kind == RULE:
                    h = n.rule.pat[0].tok.data
                    n.rule.older = h.rules if h.rules_round == self.round else None
                    h.rules, h.rules_round = n.rule, self.round; i += 1; continue
                if n.kind == SHAPE:
                    n.shape.older = self.shapes; self.shapes = n.shape
                    if last_over is not None: last_over.older = self.shapes
                    i += 1; continue
                self.cell, self.count, self.site, self.current_rule, self.has_org, self.at = i, 0, '', None, 0, n.where
                w = self.window(it, i)
                if w:
                    self.apply_shape(w, 0); i += w[2]
                else:
                    self.execute(n, None, self.pos, '', 0); i += 1
                if self.has_org: self.pos = self.org
            if self.n_decreed != self.last_n_decreed: self.changed = 1
            self.last_n_decreed = self.n_decreed
            for g in self.ghost_cells.values():
                v = g.value if g.round == self.round else UNKV
                if v != g.last: self.changed = 1
                g.last = v
            for s in self.symbols.values():
                if s.round == self.round and s.val != s.old: self.changed = 1
                elif s.ghost:
                    v = self.ghost_reg(s)
                    if v != s.ghost_last: self.changed = 1
                    s.ghost_last = v
            if not self.changed: break
            quiet = 0 if self.moved else quiet + 1
            if quiet > 64: die(None, 'counterfeit: these decrees never settle')
