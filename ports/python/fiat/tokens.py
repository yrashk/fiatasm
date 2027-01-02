"""Tokens, symbols, values and errors: the vocabulary every other module shares.

Layer: port L0 (SPEC 2). Pure data and small helpers, no engine state.
Invariants:
- every number is a wrapped signed 64-bit integer (w64);
- a value (Val) is a plain tuple (state, k, v, bytes, cls), not a class: values are
  built and taken apart in the hottest loops, and tuple literals are the cheapest;
- token kinds and value states are ints, not Enums, for the same reason.
"""
from __future__ import annotations

from typing import Optional, Tuple, Union

# Token kinds.
NUM, STR, ID, OP, POS, GRP = range(6)

# Value states. A Val is (state, k, v, bytes, cls):
#   state UNK | INT | BYTES; k the position count (0 a number, 1 an address, SPEC 4);
#   v the integer, or the byte count; bytes the latin-1 string of a BYTES value;
#   cls the class Sym of a classed name (SPEC 7), else None.
UNK, INT, BYTES = range(3)
Val = Tuple[int, int, int, Optional[str], Optional['Sym']]
UNKV: Val = (UNK, 0, 0, None, None)

M64 = (1 << 64) - 1

Where = Tuple[Optional[str], int]   # (path, line); path None for a whole-program error


def w64(x: int) -> int:
    """x wrapped to a signed 64-bit integer."""
    x &= M64
    return x - (1 << 64) if x >> 63 else x


class FiatDie(Exception):
    """A fatal error: fiat0 prints 'fiat: MESSAGE' and exits 1."""


class FiatErrors(Exception):
    """The build finished with diagnostics ('path:line: message' lines)."""

    def __init__(self, lines: list[str]) -> None:
        super().__init__('\n'.join(lines))
        self.lines = lines


def die(where: Optional[Where], message: str) -> None:
    """Raise FiatDie, prefixed with 'path:line: ' when where names a file."""
    raise FiatDie(f'{where[0]}:{where[1]}: {message}' if where and where[0] is not None else message)


class Sym:
    """An interned name and everything the engine records about it (one per World).

    val/old/round: the decree of this round and the one before (SPEC 5);
    rules/rules_round: the newest program rule for this head and its round;
    over: the newest overlay rule (SPEC 12);
    ghost: declared a ghost; ghost_val/ghost_round/ghost_flow: its register value,
    valid within one round and one control flow; ghost_last: last round's value;
    captured: currently a capture name in a pattern being parsed (so `ghost X` inside
    a rule body does not declare X);
    floor: the ratchet floor of the apply site this Sym names (SPEC 6);
    unit_bytes/has_unit: the image of a `use` unit with this prefix (SPEC 10.2);
    many, local, special: name ends in '...', begins with '.', is a builtin.
    """
    __slots__ = ('name', 'val', 'old', 'round', 'rules', 'over', 'rules_round', 'ghost', 'captured',
                 'ghost_val', 'ghost_last', 'ghost_round', 'ghost_flow', 'floor', 'unit_bytes', 'has_unit',
                 'many', 'local', 'special')

    def __init__(self, name: str) -> None:
        self.name = name
        self.many = len(name) > 3 and name.endswith('...')
        self.local = name[0:1] == '.'
        self.special = name in ('known', 'last', 'bytes', 'fits', 'len', 'file', 'arg', 'byteat')
        self.val = self.old = self.ghost_val = self.ghost_last = UNKV
        self.round = self.rules_round = self.ghost = self.captured = 0
        self.ghost_round = self.ghost_flow = self.floor = self.has_unit = 0
        self.rules = self.over = self.unit_bytes = None

    def __repr__(self) -> str:
        return f'Sym({self.name})'


class Tok:
    """A token.

    kind ID: data is the Sym, n = 1 when inst rewrote a local name.
    kind OP: data is the operator text.  kind STR: data is the string (latin-1), n its length.
    kind GRP: data is a list of tokens (a capture put in as one), n its length.
    kind NUM, POS: value.
    """
    __slots__ = ('kind', 'n', 'value', 'data')

    def __init__(self, kind: int, data: Union[Sym, str, list, None] = None, value: int = 0, n: int = 0) -> None:
        self.kind, self.data, self.value, self.n = kind, data, value, n

    def __repr__(self) -> str:
        k = self.kind
        if k == ID: return self.data.name
        if k == OP: return self.data
        if k == STR: return f'"{self.data}"'
        if k == GRP: return '(%s)' % ' '.join(map(repr, self.data))
        return ('$%d' if k == POS else '%d') % self.value


def is_word(t: Tok, name: str) -> bool:
    """t is the word name."""
    return t.kind == ID and t.data.name == name


def is_op(t: Tok, op: str) -> bool:
    """t is the operator op."""
    return t.kind == OP and t.data == op


def is_edge(t: Tok) -> bool:
    """t ends a comma-separated item, so a group next to it can be spliced in."""
    return t.kind == OP and t.data in (',', '[', ']')


def same_tokens(a: list[Tok], b: list[Tok], exclude: Optional[str] = None) -> bool:
    """a and b are the same tokens; never equal at an operator spelled exclude."""
    if len(a) != len(b): return False
    for x, y in zip(a, b):
        k = x.kind
        if k != y.kind: return False
        if k == NUM or k == POS:
            if x.value != y.value: return False
        elif k == ID:
            if x.data is not y.data: return False
        elif k == OP:
            if x.data != y.data or x.data == exclude: return False
        elif k == STR:
            if x.data != y.data: return False
        elif not same_tokens(x.data, y.data, exclude): return False
    return True


def same_token(x: Tok, y: Tok) -> bool:
    """same_tokens for one token each, without building lists."""
    k = x.kind
    if k != y.kind: return False
    if k == ID: return x.data is y.data
    if k == OP or k == STR: return x.data == y.data
    if k == NUM or k == POS: return x.value == y.value
    return same_tokens(x.data, y.data)


def token_key(x: Tok) -> object:
    """A hashable key equal for tokens same_token calls equal, or None for groups."""
    k = x.kind
    if k == ID: return x.data
    if k == OP: return ('o', x.data)
    if k == STR: return ('s', x.data)
    if k == NUM or k == POS: return (k, x.value)
    return None


def _binary_precedence(op: str) -> int:
    """Binary precedence of operator op (SPEC 4), 0 if it is not one."""
    c = op[0]; two = len(op) > 1
    if c == '=': return 1 if two and op[1] == '=' else 0
    if c == '!': return 1 if two else 0
    if c in '<>': return 5 if two and op[1] != '=' else 1
    return {'|': 2, '^': 3, '&': 4, '+': 6, '-': 6, '*': 7, '/': 7, '%': 7}.get(c, 0)


TWO_CHAR_OPS = ('=>', '<<', '>>', '==', '!=', '<=', '>=')
ONE_CHAR_OPS = frozenset('-+*/%&|^~!<>=()[],:$@#{}?\x00')
NAME_CHARS = frozenset('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.')
HEX_DIGITS = {c: int(c, 16) for c in '0123456789abcdefABCDEF'}
PREC = {o: _binary_precedence(o) for o in (*TWO_CHAR_OPS, *ONE_CHAR_OPS)}
