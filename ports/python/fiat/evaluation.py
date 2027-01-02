"""Expressions (SPEC 4, 5, 8): names, ghosts, builtins, operators.

Layer: port L2, a mixin of fiat.world.World. fiat0: eval, expr, atom, binary.
Hot path. Values are Val tuples (fiat.tokens); 64-bit wrapping is explicit.
Speed deviation from fiat0 (docs/PORTS.md): expressions are compiled once per
token shape into postfix programs (PROGS) and run by _run_program. A shape that
would report a parse error or call a builtin is never compiled, so it goes
through the recursive parser and every diagnostic comes out the same, in order.
Invariants: _run_program computes exactly what _expr would on the same tokens.
"""
from __future__ import annotations

from typing import Union

from .tokens import (UNK, INT, BYTES, UNKV, NUM, STR, ID, OP, POS, GRP, PREC, Sym, Tok, Val, w64)

# A compiled instruction: (op, token index, operator, precedence). Ops:
#   0 a name   1 a number   2 a binary operator   3 a position ($N)
#   4 ghost memory NAME[...] (index on the stack)   5 a unary operator
#   6 a string   7 a group (evaluated recursively)
Instr = tuple[int, Union[int, None], Union[str, None], int]
PROGS: dict[tuple, Union[list[Instr], bool]] = {}   # expression shape -> program, or False: parse it


class _NotCompilable(Exception):
    pass


def compile_expr(key: tuple) -> Union[list[Instr], bool]:
    """The postfix program for an expression of this shape, or False.

    key holds, per token, its operator text, 'i' (a plain name), 'G' (a ghost),
    'S' (a builtin) or its kind. Mirrors World._expr and World._atom exactly;
    False where they would report an error or call a builtin."""
    out, n = [], len(key)

    def atom(i: int) -> int:
        if i >= n: raise _NotCompilable
        k = key[i]
        if k == NUM: out.append((1, i, None, 0)); return i + 1
        if k == POS: out.append((3, i, None, 0)); return i + 1
        if k == STR: out.append((6, i, None, 0)); return i + 1
        if k == GRP: out.append((7, i, None, 0)); return i + 1
        if k == 'i': out.append((0, i, None, 0)); return i + 1
        if k == 'G':
            if i + 1 < n and key[i + 1] == '[':
                j = expr(i + 2, 1) + 1   # the parser skips one token after the index, whatever it is
                if j > n: raise _NotCompilable
                out.append((4, i, None, 0)); return j
            out.append((0, i, None, 0)); return i + 1
        if k == '(':
            j = expr(i + 1, 1)
            if j >= n or key[j] != ')': raise _NotCompilable
            return j + 1
        if k in ('-', '~', '!'):
            j = atom(i + 1); out.append((5, i, k, 0)); return j
        raise _NotCompilable   # an unexpected operator, or a builtin

    def expr(i: int, lv: int) -> int:
        i = atom(i)
        while i < n:
            o = key[i]
            p = PREC.get(o, 0) if isinstance(o, str) and o not in ('i', 'G', 'S') else 0
            if not p or p < lv: break
            i = expr(i + 1, p + 1)
            out.append((2, None, o, p))
        return i

    try:
        if expr(0, 1) != n: return False
    except _NotCompilable:
        return False
    return out


def split_item(t: list[Tok], i: int) -> tuple[list[Tok], int]:
    """One comma-separated item of t from index i: (its tokens, the index past the comma)."""
    a, d, n = i, 0, len(t)
    while i < n:
        x = t[i]
        if x.kind == OP:
            s = x.data
            if s == '(' or s == '[': d += 1
            elif s == ')' or s == ']': d -= 1
            elif s == ',' and not d: break
        i += 1
    return t[a:i], i + 1


def _peek(x: list, op: str) -> bool:
    """The cursor x = [tokens, index] is at operator op."""
    t = x[0]
    return x[1] < len(t) and t[x[1]].kind == OP and t[x[1]].data == op


class Evaluator:
    """Reads names and ghosts and evaluates expressions, for World."""

    # ---- names and ghosts
    def ghost_cell(self, s: Sym, i: int):
        """The memory cell s[i] of ghost s, made on first use."""
        g = self.ghost_cells.get((s, i))
        if g is None: g = self.ghost_cells[(s, i)] = GhostCell()
        return g

    def ghost_reg(self, s: Sym) -> Val:
        """Ghost s as a register: set this round, on this control flow."""
        return s.ghost_val if s.ghost_round == self.round and s.ghost_flow == self.flow else UNKV

    def ghost_mem(self, s: Sym, i: int) -> Val:
        """Ghost memory s[i], as set this round."""
        g = self.ghost_cell(s, i)
        return g.value if g.round == self.round else UNKV

    def read_name(self, s: Sym) -> Val:
        """The value of name s: this round's or last round's decree (SPEC 5)."""
        if s.ghost: return self.ghost_reg(s)
        return s.val if s.round and s.round >= self.round - 1 else UNKV

    # ---- expressions
    def evaluate(self, t: list[Tok]) -> Val:
        """The value of the expression t. Errors are recorded, the value is then UNKV."""
        if len(t) == 1:   # most expressions are one token: skip the parser
            q = t[0]; k = q.kind
            if k == NUM: return (INT, 0, q.value, None, None)
            if k == POS: return (INT, 1, q.value, None, None)
            if k == ID:
                a = self.read_name(q.data)
                return a if a[4] is None else a[:4] + (None,)
        # Expressions repeat in shape with different operands: run a compiled
        # postfix program for the shape (see compile_expr), else parse.
        key = []
        for q in t:
            k = q.kind
            if k == OP: key.append(q.data)
            elif k == ID: key.append('S' if q.data.special else 'G' if q.data.ghost else 'i')
            else: key.append(k)
        key = tuple(key)
        prog = PROGS.get(key)
        if prog is None: prog = PROGS[key] = compile_expr(key)
        if prog: return self._run_program(prog, t)
        x = [t, 0]
        v = self._expr(x, 1)
        if x[1] != len(t): self.err('trailing tokens')
        return v

    def _close(self, x: list, op: str) -> None:
        if not _peek(x, op): self.err(f'missing {op}')
        x[1] += 1

    def _atom(self, x: list) -> Val:
        """One operand at cursor x = [tokens, index], advancing it."""
        toks = x[0]
        if x[1] >= len(toks):
            self.err('expression ends early'); return UNKV
        t = toks[x[1]]; x[1] += 1
        k = t.kind
        if k == NUM: return (INT, 0, t.value, None, None)
        if k == STR: return (BYTES, 0, t.n, t.data, None)
        if k == POS: return (INT, 1, t.value, None, None)
        if k == GRP: return self.evaluate(t.data)
        if k == OP:
            if t.data == '(':
                a = self._expr(x, 1); self._close(x, ')'); return a
            if t.data in ('-', '~', '!'):
                a = self._atom(x)
                if a[0] != INT: return UNKV
                v = a[2]
                return (INT, 0, w64(-v) if t.data == '-' else ~v if t.data == '~' else int(not v), None, None)
            self.err(f'unexpected {t.data}'); return UNKV
        s = t.data; nm = s.name
        if nm in ('known', 'last') and _peek(x, '('):
            x[1] += 1
            q = toks[x[1]] if x[1] < len(toks) else t
            x[1] += 1
            known = nm == 'known'
            if q.kind != ID or not q.data.ghost:
                while x[1] < len(toks) and not _peek(x, ')'): x[1] += 1
                x[1] += 1
                return (INT, 0, 0, None, None) if known else UNKV
            if _peek(x, '['):
                x[1] += 1; i = self._expr(x, 1); x[1] += 2
                if i[0] != INT: return (INT, 0, 0, None, None) if known else UNKV
                a = self.ghost_mem(q.data, i[2]) if known else self.ghost_cell(q.data, i[2]).last
            else:
                x[1] += 1
                a = self.ghost_reg(q.data) if known else q.data.ghost_last
            if known: return (INT, 0, int(a[0] != UNK), None, None)
            return a[:4] + (None,)
        if nm == 'bytes' and _peek(x, '('):
            x[1] += 1
            q = toks[x[1]] if x[1] < len(toks) else t
            x[1] += 1; self._close(x, ')')
            if q.kind != ID or not q.data.has_unit: return UNKV
            return (BYTES, 0, len(q.data.unit_bytes), q.data.unit_bytes, None)
        if nm in ('fits', 'len', 'file', 'arg', 'byteat') and _peek(x, '('):
            x[1] += 1; a = self._expr(x, 1); b = UNKV
            if _peek(x, ','):
                x[1] += 1; b = self._expr(x, 1)
            self._close(x, ')')
            if nm == 'fits':
                if a[0] != INT or b[0] != INT: return UNKV
                n, v = a[2], b[2]
                return (INT, 0, int(n >= 64 or (n > 0 and -(1 << (n - 1)) <= v < (1 << (n - 1)))), None, None)
            if nm == 'byteat':
                if a[0] != BYTES or b[0] != INT or not 0 <= b[2] < a[2]: return UNKV
                return (INT, 0, ord(a[3][b[2]]), None, None)
            if nm == 'len': return (INT, 0, a[2], None, None) if a[0] == BYTES else UNKV
            if nm == 'arg':
                if a[0] != INT: return UNKV
                args = self.ctx.args
                r = args[a[2]] if 0 <= a[2] < len(args) else ''
                return (BYTES, 0, len(r), r, None)
            if a[0] != BYTES: return UNKV
            fn = a[3]
            self.intern(fn)
            if fn not in self.files: self.files[fn] = self.ctx.read(fn)
            f = self.files[fn]
            if f is None:
                self.err(f'cannot read {fn}'); return UNKV
            return (BYTES, 0, len(f), f, None)
        if s.ghost and _peek(x, '['):
            x[1] += 1; i = self._expr(x, 1); x[1] += 1
            a = self.ghost_mem(s, i[2]) if i[0] == INT else UNKV
        else:
            a = self.read_name(s)
        return a if a[4] is None else a[:4] + (None,)

    def _run_program(self, prog: list[Instr], t: list[Tok]) -> Val:
        """Run a compiled expression program on the tokens t (see compile_expr)."""
        st = []; push = st.append; pop = st.pop
        for op, i, o, pr in prog:
            if op == 0:
                a = self.read_name(t[i].data)
                push(a if a[4] is None else a[:4] + (None,))
            elif op == 1: push((INT, 0, t[i].value, None, None))
            elif op == 2:
                b = pop(); push(self._binary(o, pr, pop(), b))
            elif op == 3: push((INT, 1, t[i].value, None, None))
            elif op == 4:
                x = pop(); a = self.ghost_mem(t[i].data, x[2]) if x[0] == INT else UNKV
                push(a if a[4] is None else a[:4] + (None,))
            elif op == 5:
                a = pop()
                if a[0] != INT: push(UNKV)
                else:
                    v = a[2]
                    push((INT, 0, w64(-v) if o == '-' else ~v if o == '~' else int(not v), None, None))
            elif op == 6: q = t[i]; push((BYTES, 0, q.n, q.data, None))
            else: push(self.evaluate(t[i].data))
        return st[0]

    def _binary(self, op: str, pr: int, a: Val, b: Val) -> Val:
        """a op b, where pr is op's precedence. Addresses add and subtract (SPEC 4)."""
        if a[0] != INT or b[0] != INT: return UNKV
        x, y = a[2], b[2]; c = op[0]
        if c == '+' and a[1] + b[1] <= 1: return (INT, a[1] + b[1], w64(x + y), None, None)
        if c == '-' and a[1] >= b[1]: return (INT, a[1] - b[1], w64(x - y), None, None)
        if pr == 1:
            two = len(op) > 1
            r = (x == y if c == '=' else x != y if c == '!'
                 else (x <= y if two else x < y) if c == '<' else (x >= y if two else x > y))
            return (INT, 0, int(r), None, None)
        if pr == 2: return (INT, 0, x | y, None, None)
        if pr == 3: return (INT, 0, x ^ y, None, None)
        if pr == 4: return (INT, 0, x & y, None, None)
        if pr == 5:
            if y < 0 or y > 63:
                self.err('shift out of range'); return UNKV
            return (INT, 0, w64(x << y) if c == '<' else x >> y, None, None)
        if pr == 6: return (INT, 0, w64(x + y if c == '+' else x - y), None, None)
        if c == '*': return (INT, 0, w64(x * y), None, None)
        if not y:
            self.err('division by zero'); return UNKV
        if y == -1: return (INT, 0, w64(-x) if c == '/' else 0, None, None)
        q = abs(x) // abs(y)
        if (x < 0) != (y < 0): q = -q
        return (INT, 0, q if c == '/' else x - q * y, None, None)

    def _expr(self, x: list, lv: int) -> Val:
        """A binary expression of precedence at least lv at cursor x (precedence climbing)."""
        toks = x[0]; i = x[1]; n = len(toks)
        # simple atoms inline; anything else goes through _atom, in the same order
        q = toks[i] if i < n else None
        if q is None: a = self._atom(x)
        elif q.kind == NUM: a = (INT, 0, q.value, None, None); x[1] = i = i + 1
        elif q.kind == POS: a = (INT, 1, q.value, None, None); x[1] = i = i + 1
        elif q.kind == ID and not q.data.special and not q.data.ghost:
            a = self.read_name(q.data); x[1] = i = i + 1
            if a[4] is not None: a = a[:4] + (None,)
        else: a = self._atom(x)
        while x[1] < n:
            t = toks[x[1]]
            if t.kind != OP: break
            p = PREC.get(t.data, 0)
            if not p or p < lv: break
            x[1] += 1
            b = self._expr(x, p + 1)
            a = self._binary(t.data, p, a, b)
        return a


class GhostCell:
    """One cell of ghost memory: its value this round, and last round's."""
    __slots__ = ('value', 'last', 'round')

    def __init__(self) -> None:
        self.value = self.last = UNKV
        self.round = 0
