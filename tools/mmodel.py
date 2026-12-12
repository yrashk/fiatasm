#!/usr/bin/env python3
"""A symbolic CPU model built from rules and meanings alone (issue #108, step 3).

Emitted bytes are decoded by running the encoding rules backwards (`means.Dis`, tools/fm/dis.c), and each
decoded statement is executed by its meaning (`tools/means.py`, SPEC 15) over SMT-LIB2 terms.
The decoder and semantics come from the native library. `tools/mcheck.py` validates that library
against emulators in the assembly direction, including encoding errors an inverse decoder can undo.

Execution forks at symbolic branches and follows each path while its pc moves forward inside the
code. A path ends when its pc leaves the code, jumps backward or to itself, or is symbolic. Paths are merged with `ite` into one
state with `r(i)`, `regs`, `mem`, `cond_pc` and `trap_when`.

usage: mmodel.py LIB.fi HEX [ORIGIN]   prints the merged state of the bytes"""
import importlib.util
import os
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, os.path.join(TOOLS, file))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


mn = sys.modules.get('fiat_means') or _load('fiat_means', 'means.py')


class State:
    """The merged effect of a piece of code: registers, memory and the next pc, as SMT terms."""

    def __init__(s, nregs, sp_reg, zero_reg):
        s.regs = {i: mn.bv(0) if i == zero_reg else f'init_r{i}' for i in range(nregs)}
        s.sp_reg, s.zero_reg = sp_reg, zero_reg
        s.mem = 'init_mem'
        s.pc = mn.bv(0)
        s.cond_pc = None
        s.flags = {}
        s.paths = 0

    def r(s, i):
        return mn.bv(0) if i == s.zero_reg else s.regs[i]

    def set_r(s, i, expr):
        if i != s.zero_reg:
            s.regs[i] = expr


# Bytes a decoded statement is cached by, with its address: more than the longest statement (AArch64 `sub x1, x1,
# 4294967296` is 20 bytes and starts with the 16 of `mov x17, 4294967296`, which `orr x21, x21, x17` follows).
KEY = 64


class Model:
    """decode(code, end_pc, origin) from the rules and meanings of one native library."""

    def __init__(s, lib_path, nregs, sp_reg, zero_reg=None, step_limit=4096, sp_scalar=None):
        """sp_scalar: the state scalar holding the stack pointer when it is not a register (AArch64's `sp`);
        the merged state shows it as register sp_reg, named init_r{sp_reg} initially."""
        s.lib_path = lib_path
        s.nregs, s.sp_reg, s.zero_reg, s.sp_scalar = nregs, sp_reg, zero_reg, sp_scalar
        s.step_limit = step_limit
        s._dis = s._lib = None
        s.cache = {}

    def _setup(s):
        if s._lib is None:
            dis = mn.Dis(s.lib_path)
            s._lib, s._dis = mn.Lib(s.lib_path), dis

    def prefetch(s, runs):
        """Warm the decoder for many (code, origin) runs at once: a speed-up only (means.Dis.prefetch)."""
        s._setup()
        s._dis.prefetch(runs)

    def sweep(s, code, origin):
        """Fill the statement cache for the straight run of statements from origin in one server request
        (means.Dis.run): a speed-up only. Statements a path reaches another way, and bytes nothing decodes, still go
        through statement()'s own requests, so answers and errors are the same with or without it."""
        s._setup()
        if (bytes(code[:KEY]), origin) in s.cache:
            return
        for pc, text, size, ir in s._dis.run(code, origin):
            key = (bytes(code[pc - origin:pc - origin + KEY]), pc)
            if ir is not None and not isinstance(ir, Exception) and key not in s.cache:
                s.cache[key] = (text, size, ir)

    def statement(s, code, origin, pc):
        """The statement at pc and its bound meaning (cached by bytes and address)."""
        key = (bytes(code[pc - origin:pc - origin + KEY]), pc)
        if key not in s.cache:
            s._setup()
            hit = s._dis.one(code[pc - origin:], pc, plain=False)
            if not hit:
                raise ValueError(f'cannot decode {code[pc - origin:pc - origin + 4].hex()} at {pc:#x}')
            text, size, _ = hit
            if size > KEY:
                raise ValueError(f'{text!r} at {pc:#x} is longer than the {KEY} bytes it is cached by')
            found = s._lib.find(text)
            if not found:
                raise ValueError(f'no meaning for {text!r}')
            s.cache[key] = (text, size, s._lib.bind(found[0], found[1], {'$': pc}))
        return s.cache[key]

    def start(s, state):
        """The Smt state a run begins in: fresh, or continuing a merged State from an earlier block."""
        if state is None:
            return smt_state(s._lib, s.sp_scalar, s.sp_reg)
        regs = {('reg', i): v for i, v in state.regs.items()
                if i != s.zero_reg and not (s.sp_scalar and i == s.sp_reg)}
        scalars = dict(getattr(state, 'scalars', {}))
        if s.sp_scalar:
            scalars[s.sp_scalar] = state.regs[s.sp_reg]
        return mn.Smt(s._lib, regs=regs, scalars=scalars, mem=state.mem)

    def paths(s, code, origin=0, state=None, stores=()):
        """Every path through the code: (condition or None, Smt state, exit pc). Paths that trap are left out;
        s.traps lists them as (condition or None, statement, kind), for the caller to show unreachable.
        stores: (address term, bytes, value term) written before the code runs, so its loads see them."""
        s._setup()
        s.sweep(code, origin)
        end = origin + len(code)
        first = s.start(state)
        for addr, n, value in stores:
            first.store(n, addr, value)
        work, final, steps = [(None, first, origin)], [], 0
        s.traps = []
        while work:
            cond, st, pc = work.pop()
            if not isinstance(pc, int) or not origin <= pc < end:
                final.append((cond, st, pc))
                continue
            steps += 1
            if steps > s.step_limit:
                raise ValueError('step limit: a loop in the code?')
            text, size, ir = s.statement(code, origin, pc)
            for c, ns, npc, trap in st.run(ir, pc, size):
                both = c if cond is None else cond if c is None else f'(and {cond} {c})'
                if trap:
                    s.traps.append((both, text, trap))
                    continue
                if isinstance(npc, int) and npc <= pc:
                    final.append((both, ns, npc))     # a jump back (or to itself) leaves the code's straight run
                else:
                    work.append((both, ns, npc))
        return final

    def __call__(s, code, end_pc, origin=0, *, state=None, stores=()):
        """state: a State from an earlier block, to continue from (prove_stack follows calls this way).
        stores: memory written before the code runs (see paths)."""
        final = s.paths(code, origin, state, stores)
        if not final:
            raise ValueError(f'every path traps: {", ".join(f"{t} ({k})" for _, t, k in s.traps)}')
        out = State(s.nregs, s.sp_reg, s.zero_reg)
        out.paths = len(final)
        # when the code may trap: the condition, which a proof must show the spec's assumptions exclude
        out.trap_when = None if not s.traps else 'true' if any(c is None for c, _, _ in s.traps) \
            else f'(or false {" ".join(c for c, _, _ in s.traps)})'

        term = mn.Smt.term

        def merge(values):
            """ite over path conditions; the last path is the default (conditions partition)."""
            v = term(values[-1])
            for (c, _, _), x in zip(reversed(final[:-1]), reversed(values[:-1])):
                x = term(x)
                if x != v:
                    v = f'(ite {c} {x} {v})'
            return v

        for i in range(s.nregs):
            if i == s.zero_reg:
                continue
            if i == s.sp_reg and s.sp_scalar:
                out.regs[i] = merge([st.st(s.sp_scalar) for _, st, _ in final])
            else:
                out.regs[i] = merge([st.get('reg', i) for _, st, _ in final])
        out.mem = merge([st.mem for _, st, _ in final])
        out.cond_pc = merge([pc for _, _, pc in final])
        out.scalars = {n: merge([st.st(n) for _, st, _ in final])
                       for n in sorted({n for _, st, _ in final for n in st.scalars})}
        return out


class Spec:
    """What a portable statement must do, from its meaning: `expect(stmt, origin, end)` gives
    (register writes {index: term}, memory term, next pc term, assumptions), as `prove.expected`."""

    def __init__(s, *lib_paths, sp_scalar=None, sp_reg=None, portable=False):
        """portable: Lira statements that pass straight through to native rules take their portable meaning
        (lira-means.fi, or one attached in lira-*.fi), never the native rule's own."""
        s.lib_paths = lib_paths
        s.sp_scalar, s.sp_reg, s.portable = sp_scalar, sp_reg, portable
        s._lib = None

    def expect(s, stmt, origin, end):
        if s._lib is None:
            s._lib = mn.Lib(*s.lib_paths)
        ir = []
        for one in stmt.split('\n'):        # several statements (a lifted window, #161) run in order
            found = s._lib.find(one, portable=s.portable)
            if not found:
                raise ValueError(f'no meaning for {one!r}')
            ir += s._lib.bind(found[0], found[1], {'$': origin})
        final = smt_state(s._lib, s.sp_scalar, s.sp_reg).run(ir, origin, end - origin)
        term = mn.Smt.term
        assumes = []
        for c, st, _, trap in final:
            if trap:
                raise ValueError(f'{stmt} traps ({trap})')
            for u in st.undef_when:          # undefined behaviour: the proof covers defined inputs only
                assumes.append(f'(not {u})' if c is None else f'(=> {c} (not {u}))')

        def merge(values):
            v = term(values[-1])
            for (c, _, _, _), x in zip(reversed(final[:-1]), reversed(values[:-1])):
                x = term(x)
                if x != v:
                    v = f'(ite {c} {x} {v})'
            return v

        written = sorted({i for _, st, _, _ in final for (f, i) in st.regs if f == 'reg'})
        writes = {}
        for i in written:
            v = merge([st.get('reg', i) for _, st, _, _ in final])
            if v != f'init_r{i}':
                writes[i] = v
        for k in sorted({i for _, st, _, _ in final for (f, i) in st.regs if f == 'vreg'}):
            v = merge([st.get('vreg', k) for _, st, _, _ in final])
            if v != f'init_vreg{k}':
                writes['vreg', k] = v       # a virtual register a target keeps in memory (lib/lira-v.fi)
        if s.sp_scalar and any(s.sp_scalar in st.scalars for _, st, _, _ in final):
            v = merge([st.st(s.sp_scalar) for _, st, _, _ in final])
            if v != f'init_r{s.sp_reg}':
                writes[s.sp_reg] = v
        return writes, merge([st.mem for _, st, _, _ in final]), merge([npc for _, _, npc, _ in final]), assumes


def smt_state(lib, sp_scalar=None, sp_reg=None):
    """A fresh symbolic state; a stack pointer scalar starts as init_r{sp_reg}, as prove.py names it."""
    return mn.Smt(lib, scalars={sp_scalar: f'init_r{sp_reg}'} if sp_scalar else None)


def undef_decls(*formulas):
    """Declarations for the fresh `undef_N` values meanings introduce (e.g. a zero divisor)."""
    import re
    names = sorted({n for f in formulas for n in re.findall(r'\bundef_\d+\b', f)}, key=lambda n: int(n[6:]))
    return [f'(declare-const {n} (_ BitVec 64))' for n in names]


if __name__ == '__main__':
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    m = Model(sys.argv[1], 32, 2, 0)
    code = bytes.fromhex(sys.argv[2])
    org = int(sys.argv[3], 0) if len(sys.argv) > 3 else 0
    st = m(code, org + len(code), org)
    for i, v in st.regs.items():
        if v != f'init_r{i}' and i != st.zero_reg:
            print(f'x{i} = {v}')
    if st.mem != 'init_mem':
        print(f'mem = {st.mem}')
    print(f'pc = {st.cond_pc}  ({st.paths} paths)')
