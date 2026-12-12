"""Isolated units (SPEC 10.2): `use "path" as NAME`. fiat0: load_unit.

Layer: port L2. A unit is built while its user loads: in a world of its own
(sharing only the Ctx), loaded, parsed and settled to its image. The user sees
the image as bytes(NAME) and every settled top-level number as `let NAME.X = V`.
Invariants: the lets come in bytewise name order (docs/MODEL.md), never symbol
or hash order; a unit with diagnostics fails its user with them.
"""
from __future__ import annotations

from typing import TYPE_CHECKING

from .tokens import INT, NUM, ID, OP, FiatErrors, Sym, Tok

if TYPE_CHECKING:
    from .world import World


def load_unit(world: World, path: str, prefix: Sym, depth: int) -> list[list[Tok]]:
    """Build the unit at path for world; record its image on prefix. The let lines it exports."""
    from .loader import Loader   # loader imports this module
    from .parser import Parser
    from .world import World
    unit = World(world.ctx)
    loader = Loader(unit)
    loader.load(path, depth)
    first, outer = len(world.ctx.src_overs), world.ctx.loading_overlay
    world.ctx.loading_overlay = 0   # a unit is a world of its own, wherever its `use` stands
    top = []
    Parser(unit, loader.lines, loader.meant, loader.notes).parse(top, 0, False)
    # the unit's own source `with` overlays apply inside the unit only (SPEC 10.2)
    from .engine import link_program, parse_file
    ctx, over = world.ctx, []
    ctx.loading_overlay = 1
    for p in ctx.src_overs[first:]: parse_file(unit, p, over)
    ctx.loading_overlay = outer
    del ctx.src_overs[first:]
    unit.settle(top, link_program(unit, over))
    if unit.errs: raise FiatErrors(unit.errs)
    prefix.unit_bytes = bytes(unit.out).decode('latin-1'); prefix.has_unit = 1
    intern = world.intern
    lets = []
    for name in sorted(unit.symbols):
        s = unit.symbols[name]
        if s.round != unit.round or s.val[0] != INT or '.' in name or '~' in name: continue
        ts = [Tok(ID, intern('let')), Tok(ID, intern(f'{prefix.name}.{name}'))]
        if s.val[4] is not None: ts += [Tok(OP, ':'), Tok(ID, intern(s.val[4].name))]
        ts += [Tok(OP, '='), Tok(NUM, value=s.val[2])]
        lets.append(ts)
    return lets
