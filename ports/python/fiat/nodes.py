"""The parsed model: nodes, rules, arms, patterns, shapes, meanings, declarations.

Layer: port L1 (docs/MODEL.md). Plain __slots__ classes, built by fiat.parser or
fiat.built and read by the executor, fiat.model and fiat.codegen.
Invariants: a model is never changed by running it, except the `older` links,
which settle rebuilds every round (rules and shapes chain newest first).
"""
from __future__ import annotations

from typing import Optional

from .tokens import Sym, Tok, Where

# Node kinds.
STMT, IF, RULE, SHAPE = range(4)


class Pat:
    """One pattern element: a literal token (lit = 1), or a capture named cap,
    optionally of class cls (SPEC 7). tok is the token as written."""
    __slots__ = ('lit', 'tok', 'cap', 'cls')

    def __init__(self, lit: int, tok: Tok, cap: Optional[Sym] = None, cls: Optional[Sym] = None) -> None:
        self.lit, self.tok, self.cap, self.cls = lit, tok, cap, cls


class Arm:
    """A rule arm: its guard tokens (empty: always) and body nodes."""
    __slots__ = ('guard', 'body', 'notes')

    def __init__(self) -> None:
        self.guard: list[Tok] = []
        self.body: list[Node] = []
        self.notes: list[list[Tok]] = []   # annotations on the arm's `|` line, inert (SPEC 13)


class Rule:
    """A rule (SPEC 6): pattern, arms in order, the next older rule of its head,
    over = 1 for an overlay rule (SPEC 12), means its attached Meaning (never runs)."""
    __slots__ = ('pat', 'arms', 'older', 'over', 'where', 'means', 'notes')

    def __init__(self, where: Where) -> None:
        self.pat: list[Pat] = []
        self.arms: list[Arm] = []
        self.older: Optional[Rule] = None
        self.over = 0
        self.where = where
        self.means: Optional[Meaning] = None
        self.notes: list[list[Tok]] = []   # annotations on the rule's header line, inert (SPEC 13)

    @property
    def head(self) -> str:
        return self.pat[0].tok.data.name


class Meaning:
    """A meaning (SPEC 15): what a statement does, for tools; the engine never runs it.
    pat: the pattern of a standalone meaning, None when attached to its rule.
    lines: the token lines of its body, nested if/else/end included."""
    __slots__ = ('pat', 'lines', 'where')

    def __init__(self, where: Where) -> None:
        self.pat: Optional[list[Pat]] = None
        self.lines: list[list[Tok]] = []
        self.where = where


class Decl:
    """A `state` or `slice` declaration (SPEC 15): kind, the tokens after it, where."""
    __slots__ = ('kind', 'toks', 'where')

    def __init__(self, kind: str, toks: list[Tok], where: Where) -> None:
        self.kind, self.toks, self.where = kind, toks, where


class Exclusion:
    """`! P` or `! has NAME` under a gap: no item of the gap may match P, or
    mention the capture NAME."""
    __slots__ = ('has', 'pat')

    def __init__(self) -> None:
        self.has: Optional[Sym] = None
        self.pat: list[Pat] = []


class ShapeLine:
    """One line of a shape (SPEC 9): a statement pattern (many None), or a gap
    NAME... with lo..hi items (hi < 0: an open block up to the next line)."""
    __slots__ = ('many', 'lo', 'hi', 'nots', 'pat')

    def __init__(self) -> None:
        self.many: Optional[Sym] = None
        self.lo = self.hi = 0
        self.nots: list[Exclusion] = []   # model order: the reverse of source order
        self.pat: list[Pat] = []


class Shape:
    """A shape: its lines, guard tokens, body nodes and the next older shape."""
    __slots__ = ('lines', 'guard', 'body', 'older', 'where', 'notes')

    def __init__(self, where: Where) -> None:
        self.lines: list[ShapeLine] = []
        self.guard: list[Tok] = []
        self.body: list[Node] = []
        self.older: Optional[Shape] = None
        self.where = where
        self.notes: list[list[Tok]] = []   # annotations on the shape's `rule` line, inert (SPEC 13)


class Node:
    """A program node. STMT: toks. IF: toks is the condition, then/orelse the
    branches. RULE: rule. SHAPE: shape."""
    __slots__ = ('kind', 'toks', 'then', 'orelse', 'rule', 'shape', 'where')

    def __init__(self, kind: int = STMT, toks: Optional[list[Tok]] = None, where: Optional[Where] = None) -> None:
        self.kind, self.toks, self.where = kind, toks if toks is not None else [], where
        self.then: list[Node] = []
        self.orelse: list[Node] = []
        self.rule: Optional[Rule] = None
        self.shape: Optional[Shape] = None
