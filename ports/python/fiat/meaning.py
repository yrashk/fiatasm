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

    def compile(self, target, backend):
        """Compile with a reusable Compiler instance, returning machine bytes."""
        return backend(self, target)


class Compiler:
    def __init__(self, path):
        import ctypes as c
        import threading

        self._lock = threading.Lock()

        self._emit = c.CDLL(str(path)).fp_compile_records
        self._emit.argtypes = [c.c_char_p, c.c_size_t, c.c_int, c.c_void_p, c.c_size_t]
        self._emit.restype = c.c_size_t
        self._out = c.create_string_buffer(16 * (128 * 256 + 32))

    def __call__(self, program, target):
        data = _records(program)
        arch = ("x64", "a64", "rv64im").index(target)
        with self._lock:
            n = self._emit(data, len(data), arch, self._out, len(self._out))
            require(n)
            return self._out[:n]


def _records(program):
    require(1 <= len(program.functions) <= 16)
    out = bytearray([1, len(program.functions)])

    def string(s):
        require(isinstance(s, str) and "\0" not in s and len(s) <= 63)
        out.extend(s.encode("ascii"))
        out.append(0)

    def number(n):
        require(type(n) is int and 0 <= n <= MASK)
        out.extend(n.to_bytes(8, "little"))

    def atom(a):
        out.append(isinstance(a, str))
        if isinstance(a, str):
            string(name(a))
        else:
            number(a)

    def block(b, depth):
        require(depth <= 32 and len(b.statements) <= 256)
        out.extend(len(b.statements).to_bytes(2, "little"))
        for s in b.statements:
            k = s.kind
            out.append(
                (
                    "assign",
                    "return",
                    "if",
                    "while",
                    "call",
                    "load",
                    "store",
                    "advance",
                    "map",
                ).index(k)
            )
            if k not in ("return", "if", "while"):
                string(name(s.target))
            if k in ("assign", "return", "if", "while"):
                e = s.value
                binary = isinstance(e, Expr)
                atom(e.left if binary else e)
                out.append(binary)
                if binary:
                    require(e.op in OPS)
                    string(e.op)
                    atom(e.right)
                if k in ("if", "while"):
                    block(s.body, depth + 1)
                    if k == "if":
                        block(s.otherwise or Block(), depth + 1)
                    else:
                        require(s.otherwise is None)
            elif k == "call":
                string(name(s.source))
                out.append(len(s.args))
                for arg in s.args:
                    string(name(arg))
            elif k == "map":
                string(name(s.source))
                string(s.op)
                out.append(bool(s.disjoint))
            else:
                if k == "load":
                    string(name(s.source))
                if k != "advance":
                    out.append(s.width)
                number(s.offset)
                if k == "store":
                    atom(s.value)
            require(len(out) <= 1048576)

    for f in program.functions:
        string(name(f.name))
        out.append(len(f.params))
        for p in f.params:
            label, kind = (p, "u64") if isinstance(p, str) else p
            string(name(label))
            out.append(("u64", "bytes").index(kind))
        out.append(("u64", "bytes").index(f.result))
        block(f.body, 0)
    return bytes(out)
