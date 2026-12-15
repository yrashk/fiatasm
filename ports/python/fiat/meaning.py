"""Construct and inspect standalone meaning programs. See docs/MEANING_API.md."""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Union

from .function import MASK, OPS, evaluate, name, parse, require

Atom = Union[str, int]


def _atom(v):
    if isinstance(v, str):
        return name(v)
    require(type(v) is int and 0 <= v <= MASK)
    return str(v)


@dataclass(frozen=True)
class Expr:
    left: Atom
    op: str
    right: Atom


def _expr(e):
    if not isinstance(e, Expr):
        return _atom(e)
    require(e.op in OPS)
    return f"{_atom(e.left)} {e.op} {_atom(e.right)}"


@dataclass
class Statement:
    kind: str
    target: str = ""
    value: Union[Expr, Atom] = 0
    body: Block | None = None
    otherwise: Block | None = None
    source: str = ""
    args: tuple[str, ...] = ()
    width: int = 0
    offset: int = 0
    op: str = ""
    disjoint: bool = False


@dataclass
class Block:
    statements: list[Statement] = field(default_factory=list)

    def append(self, statement):
        self.statements.append(statement)
        return self

    def assign(self, dst, value):
        return self.append(Statement("assign", dst, value))

    def ret(self, value):
        return self.append(Statement("return", value=value))

    def if_(self, condition, body, otherwise=None):
        return self.append(Statement("if", value=condition, body=body, otherwise=otherwise))

    def while_(self, condition, body):
        return self.append(Statement("while", value=condition, body=body))

    def call(self, dst, callee, *args):
        label = callee.name if isinstance(callee, Function) else callee
        return self.append(Statement("call", dst, source=label, args=args))

    def load(self, dst, width, pointer, offset):
        return self.append(Statement("load", dst, source=pointer, width=width, offset=offset))

    def store(self, width, pointer, offset, value):
        return self.append(Statement("store", pointer, value, width=width, offset=offset))

    def advance(self, pointer, amount):
        return self.append(Statement("advance", pointer, offset=amount))

    def map(self, dst, src, op="", disjoint=False):
        return self.append(Statement("map", dst, source=src, op=op, disjoint=disjoint))

    def _lines(self, depth=0):
        require(depth <= 32)
        for s in self.statements:
            k = s.kind
            if k == "assign":
                yield f"{name(s.target)} = {_expr(s.value)}"
            elif k == "return":
                yield "return " + _expr(s.value)
            elif k in ("if", "while"):
                yield k + " " + _expr(s.value)
                yield from s.body._lines(depth + 1)
                if s.otherwise is not None:
                    require(k == "if")
                    yield "else"
                    yield from s.otherwise._lines(depth + 1)
                yield "end"
            elif k == "call":
                yield f"{name(s.target)} = call {name(s.source)}({', '.join(map(name,s.args))})"
            elif k in ("load", "store", "advance"):
                require(type(s.offset) is int)
                off = _atom(s.offset)
                if k != "advance":
                    require(type(s.width) is int and s.width in (8, 32, 64))
                if k == "load":
                    yield f"{name(s.target)} = load{s.width} {name(s.source)} {off}"
                elif k == "store":
                    yield f"store{s.width} {name(s.target)} {off} {_atom(s.value)}"
                else:
                    yield f"advance {name(s.target)} {off}"
            elif k == "map":
                require(s.op in ("", "^", "&", "|"))
                dst = name(s.target)
                yield f"map {dst} = " + (f"{dst} {s.op} " if s.op else "") + name(s.source) + (
                    " disjoint" if s.disjoint else ""
                )
            else:
                raise ValueError("unknown statement")


@dataclass
class Function:
    name: str
    params: list[Union[str, tuple[str, str]]]
    body: Block
    result: str = "u64"

    def _lines(self):
        require(self.result in ("u64", "bytes"))
        parts = []
        for p in self.params:
            label, kind = (p, "u64") if isinstance(p, str) else p
            require(kind in ("u64", "bytes"))
            parts.append(name(label) + ": " + kind)
        yield f"meaning {name(self.name)}({', '.join(parts)}) -> {self.result}"
        yield from self.body._lines()
        yield "end"


@dataclass
class Program:
    functions: list[Function] = field(default_factory=list)

    def add(self, function):
        self.functions.append(function)
        return self

    def source(self):
        require(1 <= len(self.functions) <= 16)
        module = len(self.functions) > 1
        units = {} if module else None
        texts = []
        for f in self.functions:
            text = "\n".join(f._lines()) + "\n"
            parse(text, units)
            texts.append(text)
        src = ("module\n" if module else "") + "---\n".join(texts)
        require(len(src) <= 65536)
        return src

    def evaluate(self, *args):
        return evaluate(self.source(), [str(a) for a in args])
