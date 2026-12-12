"""The loader: source files to statement lines (SPEC 2, 10, 15). fiat0: load.

Layer: port L0/L1. Reads every file through world.ctx.read (the one file
device), lexes it line by line, follows `include` and builds `use` units
(fiat.units) as it goes. Annotations are dropped. Meanings and `state`/`slice`
declarations never run but are kept for tools: declarations and standalone
meanings go to world.extras, a meaning that follows a rule header is attached
through `meant` when the parser builds that rule.
Invariants: lines keep source order, with includes and unit lets spliced in
where they appear; a line is a (tokens, where) tuple and the parser keys
attached meanings by its identity.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from .lexer import lex
from .nodes import Decl, Meaning, Node
from .parser import Parser, pattern, resolve
from .tokens import ID, STR, Tok, Where, die, is_op, is_word
from .units import load_unit

if TYPE_CHECKING:
    from .world import World

Line = tuple[list[Tok], Where]


class Loader:
    """Loads files into lines for one world."""

    def __init__(self, world: World) -> None:
        self.world = world
        self.lines: list[Line] = []
        self.meant: dict[int, tuple[Line, Meaning]] = {}   # id(rule header line) -> (line, its meaning)
        self.notes: dict[int, list[list[Tok]]] = {}          # id(line) -> the annotations stacked above it

    def load(self, path: str, depth: int) -> None:
        """Append the lines of the file at path (an include at depth)."""
        world = self.world
        text = world.ctx.read(path)
        if text is None: die(None, f'cannot read {path}')
        if depth > 64: die((path, 1), 'include cycle')
        intern = world.intern
        intern(path)
        lines, meant, extras = self.lines, self.meant, world.extras
        meaning_depth = line_no = 0
        # last: the rule header line an attached meaning would follow;
        # rule_depth: the depth of that rule's block, while inside it.
        last: Optional[Line] = None
        rule_depth, m = 0, None
        pending: list[list[Tok]] = []   # annotations waiting for the line they describe
        for raw in text.split('\n'):
            line_no += 1
            w = (path, line_no)
            t = lex(raw, w, intern)
            if not t: continue
            h = t[0].data.name if t[0].kind == ID else ''
            if meaning_depth:   # inside a meaning's body: record, never run
                meaning_depth += is_word(t[0], 'if') - is_word(t[0], 'end')
                if meaning_depth: m.lines.append(t)
                continue
            if h in ('means', 'state', 'slice') and not (len(t) == 2 and is_op(t[1], ':')):
                pending = []   # the model keeps annotations on rules, arms and shapes only
                meaning_depth = int(h == 'means' and (len(t) == 1 or is_op(t[-1], '=>')))
                if h != 'means':
                    extras.append(Decl(h, t[1:], w)); continue
                m = Meaning(w)
                a = next((i for i, x in enumerate(t) if is_op(x, '=>')), -1)
                if a >= 0:
                    # fiat0 skips meanings unread, so a malformed pattern is no error: drop it
                    if a > 1 and t[1].kind == ID:
                        m.pat = pattern(t[1:a], w, intern)
                        extras.append(m)
                    if a + 1 < len(t): m.lines.append(t[a + 1:])
                else:
                    if len(t) > 1: m.lines.append(t[1:])
                    if last is not None and id(last) not in meant: meant[id(last)] = (last, m)
                    else: extras.append(m)   # follows no rule, or a rule that has one
                last = None
                continue
            if is_op(t[0], '@'):
                if len(t) < 2 or t[1].kind != ID: die(w, 'an annotation is @word ...')
                pending.append(t); continue
            if rule_depth:
                if h == 'if' or (h == 'rule' and not any(is_op(x, '=>') for x in t)): rule_depth += 1
                elif h == 'end': rule_depth -= 1
            elif h == 'rule' and len(t) > 1:
                last = (t, w); rule_depth = int(not any(is_op(x, '=>') for x in t))
            else:
                last = None
            if h in ('include', 'use'): pending = []
            if h == 'include':
                if len(t) != 2 or t[1].kind != STR: die(w, 'include "path"')
                self.load(resolve(path, t[1].data), depth + 1); continue
            if h == 'use' and len(t) >= 2 and t[1].kind == STR:
                if len(t) != 4 or not is_word(t[2], 'as') or t[3].kind != ID: die(w, 'use "path" as NAME')
                for toks in load_unit(world, resolve(path, t[1].data), t[3].data, depth + 1):
                    lines.append((toks, w))
                continue
            entry = last if last is not None and last[0] is t else (t, w)
            if pending: self.notes[id(entry)] = pending; pending = []
            lines.append(entry)
        if meaning_depth: die((path, line_no), 'means without end')


def parse_file(world: World, path: str, out: list[Node]) -> None:
    """Load the file at path into world and parse its nodes onto out."""
    loader = Loader(world)
    loader.load(path, 0)
    Parser(world, loader.lines, loader.meant, loader.notes).parse(out, 0, False)
