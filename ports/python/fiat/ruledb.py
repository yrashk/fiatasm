"""Rule database (docs/RULEDB.md): a library's model plus the encoding forms learned from its rules.

Layer: port L3, over the engine (L2), the model (L1) and the query trace. Every
port writes the same text for the same library; tests/ruledb_check.py compares
them and checks the forms against the engine.

A form is one way a rule encodes: the rules and arms that ran (its path), the
bytes of a base statement, and per operand the bits it moves when one bit of
the operand flips (columns). Encoding a statement that takes the same path is
then base bytes XOR the columns of the operand bits that differ from the base.
Nothing is trusted: every register a form claims, every negative range and one
statement with every operand set are assembled and compared.

Learning runs in batches: one build of the library with many probe statements,
each after `org AT`. A probe that fails is dropped and the batch built again,
until it builds. The batches, their order and the probes in them are fixed by
this module, so the answers are the same in every port.

Invariants: no hash order or addresses reach the output; registers are sorted
by value, then name; operands are learned in pattern order, bits from 0 up.
"""
from __future__ import annotations

import multiprocessing
import os
import sys
import threading
from typing import Iterable, Optional

from .engine import parse_program, run_program
from .model import render, rule_id, toks as model_toks
from .nodes import RULE, Rule
from .query import Trace, shape_id, walk
from .tokens import ID, INT, M64, FiatDie, FiatErrors, die
from .world import read_file

VERSION = 'fiat-ruledb 1'
AT, AT2 = 0x10000, 0x11000    # where probes sit; the second tells pc-relative forms
SEEDS = (0, 1, 2, 4, 8)       # number operands at base: the first the library accepts
MAX_FORMS = 32                # forms learned per rule


def num(v: int) -> str:
    """A 64-bit value as a Fiat number: hex, negative with a minus."""
    v &= M64
    if v >> 63 and v != 1 << 63: return '-0x%x' % ((1 << 64) - v)
    return '0x%x' % v


def hexb(b: bytes) -> str:
    return b.hex() if b else '-'


class Lib:
    """The library, its register classes and a probe runner."""

    def __init__(self, path: str, read) -> None:
        self.path, self.base = path, read or read_file
        text = self.base(path)
        if text is None: die(None, f'cannot read {path}')
        if text and not text.endswith('\n'): text += '\n'
        self.text, self.first = text, text.count('\n') + 1
        w, top, over, last = parse_program(path, (), (), self.base)
        run_program(w, top, last)
        self.world, self.top, self.over = w, top, over
        self.ids: dict[int, str] = {}
        self.classes: dict[str, list[tuple[int, str]]] = {}
        for s in w.symbols.values():
            v = s.val
            if v[0] == INT and v[4] is not None and v[1] == 0:
                self.classes.setdefault(v[4].name, []).append((v[2], s.name))
        for c in self.classes.values(): c.sort(key=lambda x: (x[0], x[1].encode('latin-1')))
        live = set()
        for s in w.symbols.values():
            r = w._first(s) if (s.rules or s.over) else None
            while r is not None:
                live.add(id(r)); r = w._below(r, s)
        self.rules = [n.rule for n in walk(top + over) if n.kind == RULE and id(n.rule) in live]
        self.at = {r.where: r for r in self.rules}   # each batch parses afresh: rules are matched by place

    def rid(self, r) -> str:
        if isinstance(r, str): return r
        k = id(r)
        if k not in self.ids: self.ids[k] = rule_id(r)
        return self.ids[k]

    def run(self, probes: list[tuple[str, int]]) -> list[Optional[tuple[bytes, list]]]:
        """Assemble each (text, at) alone after the library: (bytes, path) per probe, None where it fails.
        Each probe is its own build, so no probe sees another's ghosts or errors. Probes are spread over
        FIAT_JOBS processes (default: the CPU count); the answers do not depend on how."""
        jobs = int(os.environ.get('FIAT_JOBS') or os.cpu_count() or 1)
        if jobs <= 1 or len(probes) < 64: return [self.one(p) for p in probes]
        global _LIB
        _LIB = self
        n = (len(probes) + jobs - 1) // jobs
        parts = [probes[i:i + n] for i in range(0, len(probes), n)]
        with multiprocessing.get_context('fork').Pool(len(parts)) as pool:
            done = pool.map(_part, parts)
        out: list[Optional[tuple[bytes, list]]] = []
        for d in done:
            out.extend(None if x is None else (x[0], [(self.rules[i] if i >= 0 else 'shape' if i == -1 else s, s if i == -1 else a) for i, s, a in x[1]])
                       for x in d)
        return out

    def one(self, probe: tuple[str, int]) -> Optional[tuple[bytes, list]]:
        text = self.text + f'org {num(probe[1])}\n{probe[0]}\n'
        w, top, over, last = parse_program(self.path, (), (), lambda p: text if p == self.path else self.base(p))
        tr = Trace(w)
        try:
            image = run_program(w, top, last)
        except (FiatErrors, FiatDie):
            return None
        for f in tr.roots:
            if f.where == (self.path, self.first + 1): return image[f.out0:f.out1], self.path_of(f)
        return None

    def path_of(self, f) -> list:
        """The frames of one probe in preorder: (rule, arm) or ('shape', id)."""
        out: list = []

        def go(f) -> None:
            if f.shape is not None: out.append(('shape', shape_id(f.shape)))
            elif f.rule is not None: out.append((self.at.get(f.rule.where, f.rule), f.arm))
            for k in f.kids: go(k)
        go(f)
        return out

    def sig(self, path: list) -> str:
        return ' / '.join(f'shape {p[1]}' if p[0] == 'shape' else f'{self.rid(p[0])} {p[1]}' for p in path)


class Op:
    """One operand of a rule's pattern: a register of class cls, or a number."""
    __slots__ = ('name', 'pos', 'cls')

    def __init__(self, name: str, pos: int, cls: Optional[str]) -> None:
        self.name, self.pos, self.cls = name, pos, cls


class Form:
    __slots__ = ('rule', 'k', 'sig', 'base', 'bytes', 'pc', 'cols', 'regs', 'neg', 'sign', 'linear')

    def __init__(self, rule: Rule, k: int, sig: str, base: list[int], b: bytes) -> None:
        self.rule, self.k, self.sig, self.base, self.bytes = rule, k, sig, base, b
        self.pc = False
        self.cols: list[dict[int, bytes]] = []
        self.regs: list[list[str]] = []
        self.neg: list[Optional[int]] = []
        self.sign: list[Optional[bytes]] = []
        self.linear = True


def xor(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


class Learner:
    def __init__(self, lib: Lib) -> None:
        self.lib = lib
        self.forms: list[Form] = []

    def ops(self, r: Rule) -> Optional[list[Op]]:
        """The operands of r, or None when r cannot be learned (a gap, or a class without registers)."""
        o = []
        for i, p in enumerate(r.pat):
            if p.lit: continue
            if p.cap.many: return None
            c = p.cls.name if p.cls is not None else None
            if c is not None and c not in self.lib.classes: return None
            o.append(Op(p.cap.name, i, c))
        return o

    def text(self, r: Rule, ops: list[Op], vals: list[int]) -> str:
        """The statement r matches with operand values vals: registers by name, numbers as numbers."""
        by = {o.pos: (o, v) for o, v in zip(ops, vals)}
        out = []
        for i, p in enumerate(r.pat):
            if i in by:
                o, v = by[i]
                out.append(self.reg(o.cls, v) if o.cls is not None else num(v))
            else: out.append(p.tok.data.name if p.tok.kind == ID else model_toks([p.tok]))
        return ' '.join(out)

    def reg(self, cls: str, v: int) -> str:
        for x, n in self.lib.classes[cls]:
            if x == v: return n
        raise KeyError(v)

    def learn(self) -> list[Form]:
        lib = self.lib
        todo: list[tuple[Rule, list[Op], list[list[int]]]] = []
        for r in lib.rules:
            ops = self.ops(r)
            if ops is None: continue
            seeds = []
            for s in SEEDS:
                seeds.append([lib.classes[o.cls][0][0] if o.cls is not None else s for o in ops])
            todo.append((r, ops, seeds))
        probes = [(self.text(r, ops, v), AT) for r, ops, seeds in todo for v in seeds]
        res = lib.run(probes)
        known: dict[int, dict[str, Form]] = {}
        new: list[tuple[Form, list[Op]]] = []
        i = 0
        for r, ops, seeds in todo:
            for v in seeds:
                got = res[i]; i += 1
                if got is None or not got[1] or got[1][0][0] is not r: continue
                self.add(r, ops, v, got, known, new)
                break
        while new:
            new = self.round(new, known)
        self.forms.sort(key=lambda f: (lib.rules.index(f.rule), f.k))
        return self.forms

    def add(self, r: Rule, ops: list[Op], v: list[int], got, known, new) -> None:
        sig = self.lib.sig(got[1])
        forms = known.setdefault(id(r), {})
        if sig in forms or len(forms) >= MAX_FORMS: return
        f = Form(r, len(forms), sig, list(v), got[0])
        forms[sig] = f
        self.forms.append(f)
        new.append((f, ops))

    def round(self, new: list[tuple[Form, list[Op]]], known) -> list[tuple[Form, list[Op]]]:
        """Probe every form found in the last round; return the forms found in this one."""
        lib = self.lib
        plan: list[tuple[Form, str, int, int, list[int]]] = []   # (form, what, operand, value, vals)
        for f, ops in new:
            r = f.rule
            plan.append((f, 'pc', -1, 0, f.base))
            for j, o in enumerate(ops):
                if o.cls is not None:
                    for v, _ in lib.classes[o.cls]:
                        if v != f.base[j]: plan.append((f, 'reg', j, v, self.put(f.base, j, v)))
                else:
                    for b in range(64):
                        plan.append((f, 'bit', j, b, self.put(f.base, j, f.base[j] ^ (1 << b))))
                    for b in range(64):
                        plan.append((f, 'neg', j, b, self.put(f.base, j, -(1 << b))))
        ops_of = {id(f): ops for f, ops in new}
        res = lib.run([(self.text(p[0].rule, ops_of[id(p[0])], p[4]), AT2 if p[1] == 'pc' else AT) for p in plan])
        found: list[tuple[Form, list[Op]]] = []
        got_of: dict[int, list] = {}
        for p, got in zip(plan, res):
            f = p[0]
            if p[1] == 'pc':
                f.pc = got is None or got[0] != f.bytes or lib.sig(got[1]) != f.sig
                continue
            if got is None or not got[1] or got[1][0][0] is not f.rule: continue
            if lib.sig(got[1]) != f.sig or len(got[0]) != len(f.bytes):
                self.add(f.rule, ops_of[id(f)], p[4], got, known, found)
                continue
            got_of.setdefault(id(f), []).append((p, got[0]))
        checks: list[tuple[Form, list[int], bytes]] = []
        for f, ops in new:
            if f.pc: continue
            self.fit(f, ops, got_of.get(id(f), []))
            if f.linear: checks.append((f, *self.full(f, ops)))
        res = lib.run([(self.text(f.rule, ops_of[id(f)], v), AT) for f, v, _ in checks])
        for (f, v, want), got in zip(checks, res):
            if got is None or got[0] != want or lib.sig(got[1]) != f.sig: f.linear = False
        return found

    @staticmethod
    def put(base: list[int], j: int, v: int) -> list[int]:
        x = list(base); x[j] = v; return x

    def fit(self, f: Form, ops: list[Op], hits: list) -> None:
        """Columns, registers and negative ranges of a form from the probes that kept its path."""
        lib = self.lib
        for j, o in enumerate(ops):
            mine = [(p, b) for p, b in hits if p[2] == j]
            cols: dict[int, bytes] = {}
            if o.cls is not None:
                for p, b in mine:
                    d = p[3] ^ f.base[j]
                    if d & (d - 1) == 0:
                        i = d.bit_length() - 1
                        if i not in cols: cols[i] = xor(b, f.bytes)
                ok = [self.reg(o.cls, f.base[j])]
                for p, b in mine:
                    if self.pred(f, cols, p[3] ^ f.base[j]) == b: ok.append(self.reg(o.cls, p[3]))
                f.cols.append(cols); f.regs.append(sorted(set(ok), key=lambda n: self.order(o.cls, n)))
                f.neg.append(None); f.sign.append(None)
                continue
            for p, b in mine:
                if p[1] == 'bit': cols[p[3]] = xor(b, f.bytes)
            f.cols.append(cols); f.regs.append([])
            negs = {p[3]: b for p, b in mine if p[1] == 'neg'}
            sign, low = None, None
            if 0 in negs:
                sign = self.pred(f, cols, (-1 ^ f.base[j]) & self.mask(cols))
                sign = xor(sign, negs[0])
                for b in range(64):
                    if b not in negs: break
                    v = -(1 << b)
                    if xor(self.pred(f, cols, (v ^ f.base[j]) & self.mask(cols)), sign) != negs[b]: break
                    low = v
            f.neg.append(low); f.sign.append(sign if low is not None else None)

    def order(self, cls: str, n: str) -> int:
        return [x[1] for x in self.lib.classes[cls]].index(n)

    @staticmethod
    def mask(cols: dict[int, bytes]) -> int:
        m = 0
        for i in cols: m |= 1 << i
        return m

    def pred(self, f: Form, cols: dict[int, bytes], d: int) -> Optional[bytes]:
        """Base bytes with the columns of the set bits of d; None when a bit has no column."""
        out = f.bytes
        d &= M64
        i = 0
        while d:
            if d & 1:
                if i not in cols: return None
                out = xor(out, cols[i])
            d >>= 1; i += 1
        return out

    def full(self, f: Form, ops: list[Op]) -> tuple[list[int], bytes]:
        """Every operand set as far as the form allows, and the bytes the form predicts for it."""
        v, want = list(f.base), f.bytes
        for j, o in enumerate(ops):
            if o.cls is not None:
                names = f.regs[j]
                x = max(names, key=lambda n: (bin(self.lib.classes[o.cls][self.order(o.cls, n)][0] ^ f.base[j]).count('1'), -self.order(o.cls, n)))
                x = self.lib.classes[o.cls][self.order(o.cls, x)][0]
                d = x ^ f.base[j]
            else:
                d = self.mask(f.cols[j])
                x = f.base[j] ^ d
            p = self.pred(f, f.cols[j], d)
            if p is None: f.linear = False; return v, want
            want = xor(want, xor(p, f.bytes))
            v[j] = x
        return v, want


def build(path: str, read=None) -> str:
    """The rule database of the library at path, as text."""
    lib = Lib(path, read)
    forms = Learner(lib).learn()
    out = [VERSION]
    model = render(lib.world, lib.top, lib.over)
    out.extend(model.splitlines())
    out.append('forms')
    for f in forms:
        ops = Learner(lib).ops(f.rule)
        out.append(f'form {lib.rid(f.rule)} {f.k}')
        out.append(f'  path {f.sig}')
        out.append(f'  bytes {hexb(f.bytes)}')
        if f.pc:
            out.append('  pc')
            continue
        for j, o in enumerate(ops):
            if o.cls is not None:
                out.append(f'  op {o.name} {o.cls} base {lib.classes[o.cls][[x[0] for x in lib.classes[o.cls]].index(f.base[j])][1]}')
                out.append('    regs ' + ' '.join(f.regs[j]))
            else:
                out.append(f'  op {o.name} num base {num(f.base[j])}')
            for i in sorted(f.cols[j]):
                out.append(f'    col {i} {hexb(f.cols[j][i])}')
            if o.cls is None and f.neg[j] is not None:
                out.append(f'    neg {num(f.neg[j])} sign {hexb(f.sign[j])}')
        out.append(f'  linear {int(f.linear)}')
    out.append('end')
    return ''.join(l + '\n' for l in out)


_LIB: Optional[Lib] = None


def _part(probes: list[tuple[str, int]]) -> list:
    """Run probes in a worker process, on a big-stack thread (rules nest 256 deep). Paths travel as rule
    indexes, since Rule objects do not cross processes."""
    lib = _LIB
    assert lib is not None
    index = {id(r): i for i, r in enumerate(lib.rules)}
    out: list = []

    def go() -> None:
        for p in probes:
            x = lib.one(p)
            if x is None: out.append(None); continue
            path = []
            for q, a in x[1]:
                if q == 'shape': path.append((-1, a, 0))
                elif id(q) in index: path.append((index[id(q)], '', a))
                else: path.append((-2, lib.rid(q), a))
            out.append((x[0], path))
    sys.setrecursionlimit(1 << 20)
    threading.stack_size(1 << 29)
    t = threading.Thread(target=go)
    t.start(); t.join()
    return out
