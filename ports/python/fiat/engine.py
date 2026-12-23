"""The engine API: parse, link and run a program (docs/PORTS.md, "Load, link and run").

Layer: port L1/L2 facade. Re-exports the model and token vocabulary so that
`fiat.engine` stays the one import for tools and generated code (docs/CODEGEN.md).
Invariants: output is byte-identical to build/fiat0 for every input; all file
access goes through the Ctx's read function.

The map from fiat0's functions to this package is in fiat/__init__.py.
"""
from __future__ import annotations

from typing import Callable, Iterable, Optional

from .loader import Loader, parse_file
from .nodes import (IF, RULE, SHAPE, STMT, Arm, Decl, Exclusion, Meaning, Node, Pat, Rule, Shape,
                    ShapeLine)
from .parser import Parser
from .tokens import (BYTES, GRP, ID, INT, NUM, OP, POS, STR, UNK, UNKV, FiatDie, FiatErrors, Sym, Tok,
                     die)
from .world import Ctx, World, read_file

__all__ = [
    'assemble', 'parse_program', 'append_source', 'link_program', 'run_program',
    'World', 'Ctx', 'read_file', 'FiatDie', 'FiatErrors', 'Loader', 'Parser',
    'Tok', 'Sym', 'Pat', 'Arm', 'Rule', 'Meaning', 'Decl', 'Exclusion', 'ShapeLine', 'Shape', 'Node',
    'NUM', 'STR', 'ID', 'OP', 'POS', 'GRP', 'UNK', 'INT', 'BYTES', 'UNKV', 'STMT', 'IF', 'RULE', 'SHAPE',
]

Read = Optional[Callable[[str], Optional[str]]]


def assemble(path: str, args: Iterable[str] = (), overlays: Iterable[str] = (), read: Read = None,
             backend: Optional[str] = None) -> bytes:
    """Assemble the file at path. Returns the image as bytes; raises FiatErrors or FiatDie.

    backend: None for this Python engine, or the path of a fiat0-compatible
    executable (build/fiat0, build/fiat) to run instead, much faster; see fiat.backend."""
    if backend is not None:
        if read is not None: raise ValueError('a backend reads files itself: read is not supported')
        from .backend import assemble_with
        return assemble_with(backend, path, args, overlays)
    world, top, _over, last_over = parse_program(path, args, overlays, read)
    return run_program(world, top, last_over)


def parse_program(path: str, args: Iterable[str] = (), overlays: Iterable[str] = (), read: Read = None):
    """Load and parse a program and its overlays without running it.

    Returns (world, top-level nodes, overlay nodes, oldest overlay shape), linked.
    Units named by `use` are built while loading, as SPEC 10.2 says."""
    ctx = Ctx(read)
    world = World(ctx)
    top: list[Node] = []
    parse_file(world, path, top)
    ctx.args = list(args)
    ctx.loading_overlay = 1
    over: list[Node] = []
    for p in list(ctx.src_overs) + list(overlays):
        parse_file(world, p, over)
    ctx.loading_overlay = 0
    return world, top, over, link_program(world, over)


def append_source(world: World, top: list[Node], name: str, src: str) -> None:
    """Parse Fiat source text under virtual filename name and append its nodes to top."""
    prev = world.ctx.read
    world.ctx.read = lambda p: src if p == name else prev(p)
    try:
        parse_file(world, name, top)
    finally:
        world.ctx.read = prev


def link_program(world: World, over: list[Node]) -> Optional[Shape]:
    """Put overlay rules and shapes above the program's (SPEC 12). The oldest overlay shape."""
    for n in over:
        if n.kind == RULE:
            h = n.rule.pat[0].tok.data; n.rule.over = 1; n.rule.older = h.over; h.over = n.rule
        elif n.kind == SHAPE:
            n.shape.older = world.over_shapes; world.over_shapes = n.shape
        else: die(n.where, 'an overlay holds only rules')
    last = world.over_shapes
    while last is not None and last.older is not None: last = last.older
    return last


def run_program(world: World, top: list[Node], last_over: Optional[Shape]) -> bytes:
    """Settle a loaded program (from parse_program or link_program). The image, or FiatErrors."""
    world.settle(top, last_over)
    if world.errs: raise FiatErrors(world.errs)
    return bytes(world.out)
