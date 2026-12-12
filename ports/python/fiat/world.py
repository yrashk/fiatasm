"""The World: one program's symbol table and execution state; and its Ctx.

Layer: port L1/L2. World combines the execution mixins (fiat.evaluation,
fiat.patterns, fiat.shapes, fiat.settle) into one object, so hot code reads
its state as plain instance attributes with no extra call layer. A `use` unit
gets a World of its own that shares the Ctx (fiat.units).
Invariants: the symbol table is a dict in insertion order; nothing iterates it
into output (see fiat.settle, fiat.units).
"""
from __future__ import annotations

from typing import Callable, Optional, Union

from .evaluation import Evaluator, GhostCell
from .nodes import Decl, Meaning, Rule, Shape
from .patterns import Matcher
from .settle import Executor
from .shapes import ShapeFitter
from .tokens import Sym, Tok, Where


def read_file(path: str) -> Optional[str]:
    """The default file device: the file's bytes as a latin-1 string, or None."""
    try:
        with open(path, 'rb') as f:
            return f.read().decode('latin-1')
    except OSError:
        return None


class Ctx:
    """What a world shares with the units it loads: arguments, source overlays and the file device."""

    def __init__(self, read: Optional[Callable[[str], Optional[str]]] = None) -> None:
        self.args: list[str] = []
        self.src_overs: list[str] = []   # `with "path"` overlays named by the program, in order
        self.loading_overlay = 0
        self.read = read or read_file


class World(Evaluator, Matcher, ShapeFitter, Executor):
    """A program's symbols and the state of the round being run."""

    def __init__(self, ctx: Ctx) -> None:
        self.ctx = ctx
        self.symbols: dict[str, Sym] = {}
        self.files: dict[str, Optional[str]] = {}        # file() contents, read once
        self.extras: list[Union[Decl, Meaning]] = []      # state, slice and unattached meanings, in load order
        # the round
        self.out = bytearray()
        self.errs: list[str] = []
        self.at: Where = (None, 0)                        # the top-level statement running, for diagnostics
        self.round = self.changed = self.moved = self.flow = 0
        self.n_decreed = self.last_n_decreed = 0
        self.pos = self.org = self.has_org = 0
        self.shapes: Optional[Shape] = None               # the newest program shape this round
        self.over_shapes: Optional[Shape] = None          # the newest overlay shape
        self.scope = self.intern('')                      # the last top-level label, for .locals
        # the apply site
        self.cell = self.count = 0                        # top-level index; sites opened under site
        self.site = ''                                    # the path of the current apply site
        self.current_rule: Optional[Rule] = None          # the rule whose arm runs, for `next`
        self.ghost_cells: dict[tuple[Sym, int], GhostCell] = {}
        # caches, none of which changes a result
        self.line_cache: Optional[dict] = None            # id(item) -> instance, while a window fits
        self.first_line: Optional[list[Tok]] = None       # the instance window made of its first item
        self.plans: dict[int, tuple] = {}                 # id(statement) -> (it, indexes inst may change)
        self.shape_index: dict = {}                       # shape candidates by chain heads and first token
        self.trace = None                                 # a fiat.query.Trace while answering a query, else None

    def intern(self, name: str) -> Sym:
        """The Sym called name, made on first use."""
        s = self.symbols.get(name)
        if s is None:
            s = self.symbols[name] = Sym(name)
        return s

    def err(self, message: str) -> None:
        """Record a diagnostic at the running top-level statement."""
        self.errs.append(f'{self.at[0]}:{self.at[1]}: {message}')
