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

Each probe is a build of its own: the library with `org AT` and one statement
appended. Probes that shared a build leaked ghost state and errors into each
other, so none do; a probe that fails to parse, run or settle simply fails. The
forms found and their numbers depend only on what each probe builds, not on the
order probes run in, so ports may run them in parallel (FIAT_JOBS).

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

VERSION = 'fiat-ruledb 2'
AT, AT2 = 0x10000, 0x11000    # where probes sit; the second tells pc-relative forms
AT3 = 0x12344                 # where relative forms are checked again: not page aligned, so `$ & -4096` shows
SEEDS = (0, 1, 2, 4, 8)       # number operands at base: the first the library accepts
MAX_FORMS = 32                # forms learned per rule
BITS = 8                      # bits of a number operand probed per step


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
        """The identity of a rule. Cached for the library's own rules only: a probe's rules are freed when
        the probe ends, and their ids reused."""
        if isinstance(r, str): return r
        if self.at.get(r.where) is not r: return rule_id(r)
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
        try:
            w, top, over, last = parse_program(self.path, (), (), lambda p: text if p == self.path else self.base(p))
            tr = Trace(w)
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
    __slots__ = ('rule', 'k', 'sig', 'base', 'bytes', 'pc', 'cols', 'regs', 'neg', 'sign', 'linear', 'ops', 'rel', 'bias', 'off')

    def __init__(self, rule: Rule, k: int, sig: str, base: list[int], b: bytes) -> None:
        self.rule, self.k, self.sig, self.base, self.bytes = rule, k, sig, base, b
        self.pc = False
        self.cols: list[dict[int, bytes]] = []
        self.regs: list[list[str]] = []
        self.neg: list[Optional[int]] = []
        self.sign: list[Optional[bytes]] = []
        self.linear = True
        self.ops: list[Op] = []
        self.rel = -1                  # the relative operand of a pc form, or -1
        self.bias = 0                  # K: its offset counts from the statement's address + K
        self.off = 0                   # its base offset: its base value - (AT + K)

    def b0(self, j: int) -> int:
        """Operand j's base in the space it is learned in: the offset for the relative operand."""
        return self.off if j == self.rel else self.base[j]

    def at(self, j: int, x: int, at: int = AT) -> int:
        """The value operand j takes for x in its learned space, in a statement at at."""
        return s64(at + self.bias + x) if j == self.rel else x


def biases(nb: int) -> list[int]:
    """The biases K a relative operand of a form of nb bytes is tried with, in order: 0, nb (counting from
    the statement's end), then 1 .. nb-1 by their lowest set bit, highest first (4 2 6 1 3 5 7 for 8 bytes:
    a jump after a 4-byte skip counts from $ + 4)."""
    out = [0] + ([nb] if nb else [])
    low = 1
    while low * 2 < nb: low *= 2
    while low:
        out += range(low, nb, 2 * low); low >>= 1
    return out


def s64(v: int) -> int:
    """v wrapped to a signed 64-bit value."""
    v &= M64
    return v - (1 << 64) if v >> 63 else v


def xor(a: bytes, b: bytes) -> bytes:
    return bytes(x ^ y for x, y in zip(a, b))


class Learner:
    """Learns the forms of every rule of a library, generation by generation.

    Generation 0 holds each rule's first form: its pattern with registers of the lowest value and numbers at
    the first of SEEDS the library accepts. Each form then runs its probes (steps, below). A probe that is
    taken by the same rule but runs another path seeds a form of the next generation; the forms of a
    generation are added in the order of (parent form, probe), the first seed of each path winning. So the
    forms and their numbers do not depend on how probes are scheduled, only on what each one builds."""

    def __init__(self, lib: Lib) -> None:
        self.lib = lib
        self.forms: list[Form] = []
        self.known: dict[int, dict[str, Form]] = {}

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

    def order(self, cls: str, n: str) -> int:
        return [x[1] for x in self.lib.classes[cls]].index(n)

    def learn(self) -> list[Form]:
        lib = self.lib
        todo: list[tuple[Rule, list[Op], list[list[int]]]] = []
        for r in lib.rules:
            ops = self.ops(r)
            if ops is None: continue
            todo.append((r, ops, [[lib.classes[o.cls][0][0] if o.cls is not None else s for o in ops] for s in SEEDS]))
        res = lib.run([(self.text(r, ops, v), AT) for r, ops, seeds in todo for v in seeds])
        gen: list[Form] = []
        i = 0
        for r, ops, seeds in todo:
            for k, v in enumerate(seeds):
                got = res[i + k]
                if got is not None and got[1] and got[1][0][0] is r:
                    self.add(r, ops, v, got, gen); break
            i += len(seeds)
        while gen:
            seeds_of: list = []
            steps = [self.steps(f, n, seeds_of) for n, f in enumerate(gen)]
            asks = [next(g) for g in steps]
            while steps:
                res = self.texts(steps, asks)
                k, nsteps, nasks = 0, [], []
                for g, a in zip(steps, asks):
                    part = res[k:k + len(a)]; k += len(a)
                    try:
                        nasks.append(g.send(part)); nsteps.append(g)
                    except StopIteration:
                        pass
                steps, asks = nsteps, nasks
            seeds_of.sort(key=lambda x: x[0])
            gen = []
            for _, r, ops, v, got in seeds_of: self.add(r, ops, v, got, gen)
        self.forms.sort(key=lambda f: (lib.rules.index(f.rule), f.k))
        return self.forms

    def texts(self, steps, asks) -> list:
        """The probes of every form's current step, in order, as (text, at)."""
        out = []
        for g, a in zip(steps, asks):
            for p in a: out.append(p)
        return self.lib.run(out)

    def add(self, r: Rule, ops: list[Op], v: list[int], got, gen: list[Form]) -> None:
        sig = self.lib.sig(got[1])
        forms = self.known.setdefault(id(r), {})
        if sig in forms or len(forms) >= MAX_FORMS: return
        f = Form(r, len(forms), sig, list(v), got[0])
        f.ops = ops
        forms[sig] = f
        self.forms.append(f)
        gen.append(f)

    @staticmethod
    def put(base: list[int], j: int, v: int) -> list[int]:
        x = list(base); x[j] = v; return x

    def steps(self, f: Form, n: int, seeds_of: list):
        """A form's probes, step by step: a generator that yields (text, at) lists and is sent the answers.

        Step 1: the base at AT2 (does the form depend on where it sits?), per number operand the base with
        that operand moved by AT2 - AT at AT2 (is it the offset that matters?), every other register of each
        register operand, and the first windows. Each step then flips the next window of BITS bits of each
        number operand, and sets it to -(1 << b) for the next window of b: bits go on while a window keeps
        the path (or none has yet), negative values while every probe of a window from the lowest kept bit
        up does. Last, one statement with every operand set.

        A pc form ends after step 1 unless a moved base gave the base's bytes and path. Then the first such
        operand is relative: learning starts again, with that operand over its offset v - (address + K),
        K = 0, from the base offset 0 if it keeps the path, and the last statement is also built at AT3. While
        that is not linear, learning starts once more with the next K of biases(); the last learning stays."""
        lib, ops = self.lib, f.ops
        seq = [0]
        nums = [j for j, o in enumerate(ops) if o.cls is None]
        orig = (list(f.base), f.bytes)
        first = [('pc', -1, 0, f.base, AT2)]
        first += [('shift', j, 0, self.put(f.base, j, s64(f.base[j] + AT2 - AT)), AT2) for j in nums]
        moved: list[int] = []
        for k in [None] + biases(len(f.bytes)):
            if k is not None:
                f.base, f.bytes = list(orig[0]), orig[1]
                f.rel, f.bias = moved[0], k
                res = yield [(self.text(f.rule, ops, self.put(f.base, f.rel, s64(AT + k))), AT)]
                got = res[0]
                if got is not None and len(got[0]) == len(f.bytes) and lib.sig(got[1]) == f.sig:
                    f.base[f.rel], f.bytes = s64(AT + k), got[0]
                f.off = s64(f.base[f.rel] - AT - k)
                f.cols, f.regs, f.neg, f.sign = [], [], [], []
            hits: list[tuple[str, int, int, bytes]] = []
            bit_lo = {j: 0 for j in nums}
            neg_lo = dict(bit_lo)
            seen = {j: False for j in nums}
            plan = first if k is None else []
            for j, o in enumerate(ops):
                if o.cls is not None:
                    for v, _ in lib.classes[o.cls]:
                        if v != f.base[j]: plan.append(('reg', j, v, self.put(f.base, j, v), AT))
            while True:
                for j in sorted(bit_lo):
                    lo = bit_lo[j]
                    for b in range(lo, min(lo + BITS, 64)): plan.append(('bit', j, b, self.put(f.base, j, f.at(j, f.b0(j) ^ (1 << b))), AT))
                for j in sorted(neg_lo):
                    lo = neg_lo[j]
                    for b in range(lo, min(lo + BITS, 64)): plan.append(('neg', j, b, self.put(f.base, j, f.at(j, -(1 << b))), AT))
                res = yield [(self.text(f.rule, ops, p[3]), p[4]) for p in plan]
                win: dict[tuple[str, int], list[tuple[int, bool]]] = {}
                for p, got in zip(plan, res):
                    key = (n, seq[0]); seq[0] += 1
                    if p[0] == 'pc':
                        f.pc = got is None or got[0] != f.bytes or lib.sig(got[1]) != f.sig
                        continue
                    if p[0] == 'shift':
                        if got is not None and got[0] == f.bytes and lib.sig(got[1]) == f.sig: moved.append(p[1])
                        continue
                    ok = got is not None and got[1] and got[1][0][0] is f.rule
                    same = ok and len(got[0]) == len(f.bytes) and lib.sig(got[1]) == f.sig
                    if same: hits.append((p[0], p[1], p[2], got[0]))
                    elif ok: seeds_of.append((key, f.rule, ops, p[3], got))
                    win.setdefault((p[0], p[1]), []).append((p[2], bool(same)))
                plan = []
                if k is None and f.pc: break
                for j in list(bit_lo):
                    w = [x for _, x in win.get(('bit', j), [])]
                    if any(w): seen[j] = True
                    if (seen[j] and not any(w)) or bit_lo[j] + BITS >= 64: del bit_lo[j]
                    else: bit_lo[j] += BITS
                for j in list(neg_lo):
                    low = min((h[2] for h in hits if h[0] == 'bit' and h[1] == j), default=0)
                    w = [x for b, x in win.get(('neg', j), []) if b >= low]
                    if not all(w) or neg_lo[j] + BITS >= 64: del neg_lo[j]
                    else: neg_lo[j] += BITS
                if not bit_lo and not neg_lo: break
            if k is None and f.pc:
                if not moved: return
                continue
            self.fit(f, hits)
            v, want = self.full(f)
            asks = [(self.text(f.rule, ops, v), AT)]
            if f.rel >= 0: asks.append((self.text(f.rule, ops, self.put(v, f.rel, f.at(f.rel, f.b0(f.rel) ^ self.mask(f.cols[f.rel]), AT3))), AT3))
            else: asks.append((asks[0][0], ~AT))
            res = yield asks
            f.linear = all(got is not None and got[0] == want and lib.sig(got[1]) == f.sig for got in res)
            # Shared output bits can hide OR or a carry behind the all-bits XOR check.
            seen_bits = 0
            for cols in f.cols:
                for column in cols.values():
                    bits = int.from_bytes(column, 'little')
                    if seen_bits & bits: f.linear = False
                    seen_bits |= bits
            if f.linear or f.rel < 0: return

    def fit(self, f: Form, hits: list) -> None:
        """Columns, registers and negative ranges of a form from the probes that kept its path."""
        lib = self.lib
        for j, o in enumerate(f.ops):
            mine = [h for h in hits if h[1] == j]
            cols: dict[int, bytes] = {}
            if o.cls is not None:
                for h in mine:
                    d = h[2] ^ f.base[j]
                    if d & (d - 1) == 0:
                        i = d.bit_length() - 1
                        if i not in cols: cols[i] = xor(h[3], f.bytes)
                ok = [self.reg(o.cls, f.base[j])]
                for h in mine:
                    if self.pred(f, cols, h[2] ^ f.base[j]) == h[3]: ok.append(self.reg(o.cls, h[2]))
                f.cols.append(cols); f.regs.append(sorted(set(ok), key=lambda x: self.order(o.cls, x)))
                f.neg.append(None); f.sign.append(None)
                continue
            for h in mine:
                if h[0] == 'bit': cols[h[2]] = xor(h[3], f.bytes)
            f.cols.append(cols); f.regs.append([])
            negs = {h[2]: h[3] for h in mine if h[0] == 'neg'}
            sign, low = None, None
            m, g, lo = self.mask(cols), self.gaps(cols), min(cols, default=0)
            p = self.pred(f, cols, (-(1 << lo) ^ f.b0(j)) & m)
            if lo in negs and p is not None:
                sign = xor(p, negs[lo])
                for b in range(lo, 64):
                    if b not in negs or (-(1 << b) ^ f.b0(j)) & g: break
                    q = self.pred(f, cols, (-(1 << b) ^ f.b0(j)) & m)
                    if q is None or xor(q, sign) != negs[b]: break
                    low = -(1 << b)
            f.neg.append(low); f.sign.append(sign if low is not None else None)

    @staticmethod
    def gaps(cols: dict[int, bytes]) -> int:
        """The bits below the highest learned bit that are not learned: a negative value must keep the base's."""
        return ((1 << max(cols)) - 1) & ~Learner.mask(cols) if cols else 0

    @staticmethod
    def mask(cols: dict[int, bytes]) -> int:
        m = 0
        for i in cols: m |= 1 << i
        return m

    @staticmethod
    def pred(f: Form, cols: dict[int, bytes], d: int) -> Optional[bytes]:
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

    def full(self, f: Form) -> tuple[list[int], bytes]:
        """Every operand set as far as the form allows, and the bytes the form predicts for it: registers
        the one with the most bits differing from the base (the lowest such), numbers every learned bit."""
        v, want = list(f.base), f.bytes
        for j, o in enumerate(f.ops):
            if o.cls is not None:
                vals = [self.lib.classes[o.cls][self.order(o.cls, x)][0] for x in f.regs[j]]
                x = max(vals, key=lambda y: (bin(y ^ f.base[j]).count('1'), -y))
            else:
                x = f.b0(j) ^ self.mask(f.cols[j])
            p = self.pred(f, f.cols[j], x ^ f.b0(j))
            assert p is not None
            want = xor(want, xor(p, f.bytes))
            v[j] = f.at(j, x)
        return v, want


def build(path: str, read=None) -> str:
    """The rule database of the library at path, as text."""
    lib = Lib(path, read)
    forms = Learner(lib).learn()
    out = [VERSION]
    out.extend(render(lib.world, lib.top, lib.over).splitlines())
    for c in sorted(lib.classes, key=lambda c: c.encode('latin-1')):
        out.append(f'class {c}')
        out.extend(f'  reg {num(v)} {n}' for v, n in lib.classes[c])
    out.append('forms')
    for f in forms:
        out.append(f'form {lib.rid(f.rule)} {f.k}')
        out.append(f'  path {f.sig}')
        out.append(f'  bytes {hexb(f.bytes)}')
        if f.pc and f.rel < 0:
            out.append('  pc')
            continue
        for j, o in enumerate(f.ops):
            if o.cls is not None:
                out.append(f'  op {o.name} {o.cls} base {lib.classes[o.cls][[x[0] for x in lib.classes[o.cls]].index(f.base[j])][1]}')
                out.append('    regs ' + ' '.join(f.regs[j]))
            elif j == f.rel:
                out.append(f'  op {o.name} num rel {f.bias} base {num(f.off)}')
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
