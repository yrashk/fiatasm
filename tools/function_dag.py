"""Mine register projections and short instruction covers from bound Fiat meanings."""

import argparse
import contextlib
import io
import subprocess
import tempfile
from pathlib import Path
import csv
import itertools
from collections import Counter, defaultdict
from dataclasses import dataclass

import re
import sys
import z3
import means
from function_folds import encode

ARCH = ("x64", "a64", "rv64")
# Scratch ABI. The x64 implicit CL register is the second operand.
REGS = {"x64": (0, 1, 10, 11), "a64": (9, 10, 11, 12), "rv64": (5, 6, 7, 28)}
# Deployment policy only. Other extensions can still supply source expressions.
BASE = {
    "x64": "mov movsx movzx movsxd add or and sub xor imul neg not shl shr sar rol ror bts btr btc inc dec bswap shrd shld",
    "a64": "mov add sub and orr eor neg mvn mul lsl lsr asr lslv lsrv asrv rorv clz rbit rev adds ands bic bics cls eon orn rev16 rev32 smulh umulh subs sdiv udiv",
    "rv64": "add sub xor and or sll srl sra slt sltu mul addi xori ori andi slti sltiu slli srli srai addw subw sllw srlw sraw mulh mulhsu mulhu mulw addiw slliw srliw sraiw div divu rem remu divw divuw remw remuw",
}
FLAGS = set("cf pf af zf sf of nf vf".split())
X, Y = z3.BitVecs("x y", 64)
VALUES = [-1, 0, 1, 7, 31, 32, 63]
MASK = (1 << 64) - 1


@dataclass
class Op:
    key: str
    index: int
    arch: str
    arity: int
    term: object
    asm: str
    raw: bytes
    native: bool
    source: str
    inputs: tuple
    size: int
    domain: int = 0
    tree: object = None


def flag_pairs(arch, selects=False):
    """Join flag-only writers with flag readers, without a condition-code map."""
    if arch == "rv64":
        return
    lib = means.Lib("lib/" + arch + ".fi")
    regs = {(c, i): n for n, (c, i) in lib.regs.items()}
    dst, src = REGS[arch][:2]
    writers, readers = [], []
    for m in lib.meanings():
        caps = [p[2] for p in m.pat if p[0] == "cap"]
        if m.head in ("cmp", "test", "tst") and caps in (["reg", "reg"], ["reg32", "reg32"]):
            writers.append(f"{m.head} {regs[caps[0],dst]}, {regs[caps[1],src]}")
        if selects:
            left, right = regs["reg", dst], regs["reg", src]
            if m.head.startswith("cmov") and caps == ["reg"] * 2:
                readers.append(f"{m.head} {left}, {right}")
            if m.head.startswith("csel.") and caps == ["reg"] * 3:
                readers.append(f"{m.head} {left}, {left}, {right}")
        elif m.head.startswith(("set", "cset.")) and caps in (["reg8"], ["reg"]):
            readers.append(f"{m.head} {regs[caps[0],dst]}")
    data = encode(arch, writers + readers)
    for a, b in itertools.product(writers, readers):
        if a not in data or b not in data:
            continue
        paths = means.Smt(lib).run(lib.bind(*lib.find(a)), 0, len(data[a]))
        if len(paths) != 1:
            continue
        cond, st, pc, trap = paths[0]
        if (
            cond
            or pc != len(data[a])
            or trap
            or st.undef_when
            or st.mem != "init_mem"
            or set(st.scalars) - FLAGS
        ):
            continue
        if any(v != f"init_r{k[1]}" for k, v in st.regs.items()):
            continue
        try:
            expr = project(lib, b, lib.find(b)[0], len(data[b]), dst, st)
            out = term(expr, [dst, src])
        except ValueError:
            continue
        yield Op("", -1, arch, 2, out, a + " / " + b, data[a] + data[b], True, "", (), 0)


def safe_path(cond, undefined):
    # Prove every potential undefined division unreachable along this path.
    if not cond:
        return False
    expr = f"(and {cond} (or {' '.join(undefined)}))"
    if "undef_" in expr or set(re.findall(r"init_\w+", expr)) - {f"init_r{i}" for i in range(32)}:
        return False
    decls = {r: z3.BitVec(r, 64) for r in sorted(set(re.findall(r"init_\w+", expr)))}
    s = z3.SolverFor("QF_BV")
    s.set(rlimit=250000)
    s.add(z3.parse_smt2_string(f"(assert {expr})", decls=decls))
    return s.check() == z3.unsat


def project(lib, line, m, size, d, state=None):
    found = lib.find(line)
    if not found or found[0] is not m:
        raise ValueError("shadowed")
    ir = lib.bind(*found)
    if re.search(r"'(wpc|pc|pcn|store|load|trap)'", repr(ir)):
        raise ValueError("memory/control/trap")
    paths = (state or means.Smt(lib)).run(ir, 0, size)
    result = None
    for cond, s, pc, trap in paths:
        if trap or pc != size or s.mem != "init_mem" or set(s.scalars) - FLAGS:
            raise ValueError("effect")
        if any(k != ("reg", d) and v != f"init_r{k[1]}" for k, v in s.regs.items()):
            raise ValueError("extra register")
        v = s.term(s.get("reg", d))
        if s.undef_when:
            if not safe_path(cond, s.undef_when):
                raise ValueError("undefined division")
            # Only substitute for fresh variables in the guarded divisor-zero
            # branch. A separate undefined input must never be concretized.
            if "'undef'" in repr(ir) or "'undefined'" in repr(ir):
                raise ValueError("undefined")
            v = re.sub(r"undef_\d+", means.bv(0), v)
        result = v if result is None else means.ite(cond, v, result)
    if not result or "undef_" in result:
        raise ValueError("undefined")
    return result


def term(expr, inputs, simplify=True):
    decls = {f"init_r{r}": v for r, v in zip(inputs, [X, Y])}
    if set(re.findall(r"init_\w+", expr)) - decls.keys():
        raise ValueError("implicit input")
    t = z3.parse_smt2_string(f"(assert (= x {expr}))", decls=dict(decls, x=X))[0].arg(1)
    return z3.simplify(t) if simplify else t


def prove(a, b, limit=250000):
    if a.eq(b):
        return True
    s = z3.SolverFor("QF_BV")
    s.set(rlimit=limit)
    s.add(a != b)
    return s.check() == z3.unsat


def library(arch, inventory, values=VALUES):
    lib = means.Lib("lib/" + arch + ".fi")
    regs = {(c, i): n for n, (c, i) in lib.regs.items()}
    classes = {"reg"} | {k for k, v in lib.slices.items() if v[0] == "reg"}
    ids = source_regs(arch)
    todo = []
    for m in lib.meanings():
        i = len(inventory)
        caps = [t[2] for t in m.pat if t[0] == "cap"]
        pattern = " ".join(str(t[1][1]) if t[0] == "lit" else t[2] or "imm" for t in m.pat)
        row = [arch, pattern, "unsupported"]
        inventory.append(row)
        if any(c and c not in classes for c in caps):
            row[2] = "other class" if classes.intersection(caps) else "non-GPR class"
            continue
        if (
            not caps
            or caps[0] not in classes
            or caps.count(None) > 1
            or len(caps) > 4
            or any(t[0] == "lit" and t[1][1] not in [",", "cl"] for t in m.pat[1:])
        ):
            row[2] = "operand shape"
            continue

        def render(inputs, imm):
            fields = iter(inputs)
            return " ".join(
                str(t[1][1]) if t[0] == "lit" else regs[t[2], next(fields)] if t[2] else str(imm)
                for t in m.pat
            )

        for imm in values if None in caps else [None]:
            try:
                line = render(ids, imm)
                expr = project(lib, line, m, 4, ids[0])
                used = [r for r in ids if re.search(rf"init_r{r}\b", expr)]
                if arch == "x64" and re.search(r"init_r1\b", expr):
                    used.append(1)
                if not 1 <= len(used) <= 2 or expr == f"init_r{ids[0]}":
                    row[2] = "arity or no result"
                    continue
                op = term(expr, used, False)
                tied = [REGS[arch][used.index(r)] if r in used else REGS[arch][0] for r in ids]
                tied[0] = REGS[arch][0]
                stmt = render(tied, imm)
                key = (
                    arch
                    + "."
                    + pattern.replace(" , ", ".").replace(" ", ".").replace("imm", str(imm))
                )
                todo.append((m, i, key, len(used), op, tuple(used), stmt, line))
            except (ValueError, KeyError, NotImplementedError) as e:
                row[2] = str(e)[:45]
    codes = encode(arch, sorted({s for *_, a, b in todo for s in (a, b)}))
    for m, i, key, n, op, inputs, stmt, line in todo:
        if line not in codes or stmt not in codes:
            inventory[i][2] = "encoding"
            continue
        try:
            tied = term(project(lib, stmt, m, len(codes[stmt]), REGS[arch][0]), REGS[arch][:n])
            if not prove(op, tied):
                inventory[i][2] = "tie"
                continue
        except (KeyError, ValueError):
            inventory[i][2] = "binding"
            continue
        raw = codes[stmt]
        yield Op(
            key,
            i,
            arch,
            n,
            z3.simplify(op),
            stmt,
            raw,
            m.head in BASE[arch].split() and (arch == "x64" or len(raw) == 4),
            line,
            inputs,
            len(codes[line]),
            tree=op,
        )


def source_regs(arch):
    # Keep implicit RAX and CL separate from explicit x64 arguments.
    return (8, 9, 10, 11) if arch == "x64" else REGS[arch]


def field_widths(ops):
    # Recognize contiguous power-of-two ranges around zero. Keep the
    # source shape restriction separate from the inferred field size.
    result = {}
    for arch in ARCH:
        anchors = [o for o in ops if o.arch == arch and o.key.endswith(".reg.reg.7")]
        probes = [-1, 0] + [k for w in range(1, 34) for k in (2**w - 1, 2**w, -(2**w), -(2**w) - 1)]
        lines = {o.key: o.source.rsplit(" ", 1)[0] + " {}" for o in anchors}
        legal = encode(arch, sorted({s.format(k) for s in lines.values() for k in probes}))
        fields = {}
        for key, fmt in lines.items():
            allowed = {k for k in probes if fmt.format(k) in legal}
            for w in range(1, 33):
                for width, lo, hi in ((w, 0, 2**w), (-w, -(2 ** (w - 1)), 2 ** (w - 1))):
                    if allowed == {k for k in probes if lo <= k < hi}:
                        fields[key.rsplit(".reg.reg.", 1)[0].split(".", 1)[1]] = width
        result[arch] = fields
    return result


def families(ops):
    """Keep the immediate symbolic before the usual binder folds constants."""
    anchors = {o.key: o for o in ops}
    for arch, domains in field_widths(ops).items():
        lib = means.Lib("lib/" + arch + ".fi")
        for m in lib.meanings():
            caps = [t for t in m.pat if t[0] == "cap"]
            if m.head not in domains or [t[2] for t in caps] != ["reg", "reg", None]:
                continue
            if m.head not in BASE[arch].split():
                continue
            if any(stmt[0] != "set" for stmt in m.body):
                continue
            prefix = f"{arch}.{m.head}.reg.reg."
            base = anchors[prefix + "7"]
            assert lib.find(base.source)[0] is m
            dst, src, imm = [t[1] for t in caps]
            # Straight-line assignments only. The two symbolic inputs take
            # the places of the source register and the untyped capture.
            env = {src: ("k", "x"), imm: ("k", "y")}
            state = means.Smt(lib)

            def bind(e):
                if isinstance(e, list):
                    return list(map(bind, e))
                if not isinstance(e, tuple):
                    return e
                if e[0] == "v":
                    return env[e[1]]
                return tuple(map(bind, e))

            for stmt in m.body:
                assert stmt[0] == "set"
                _, name, rhs = stmt
                if name in FLAGS:
                    continue
                assert name == dst or name not in lib.regs
                env[name] = ("k", state.eval(bind(rhs), 0, {}))
            assert not state.undef_when
            expr = state.term(env[dst][1])
            term = z3.parse_smt2_string(f"(assert (= x {expr}))", decls={"x": X, "y": Y})[0].arg(1)
            width = domains[m.head]
            if width > 0:
                term = apply(term, X, Y & val((1 << width) - 1))
            for k in VALUES:
                sample = anchors.get(prefix + str(k))
                if sample:
                    assert prove(apply(term, X, val(k)), sample.term)
            yield Op(
                prefix + "imm",
                base.index,
                arch,
                2,
                z3.simplify(term),
                "",
                b"",
                False,
                base.source.rsplit(" ", 1)[0] + " {}",
                base.inputs,
                base.size,
                width,
            )


def discover():
    inv = []
    ops = sorted((o for a in ARCH for o in library(a, inv)), key=lambda o: o.key)
    ops = sorted(ops + list(families(ops)), key=lambda o: o.key)
    assert len({o.key for o in ops}) == len(ops)
    for o in ops:
        inv[o.index][2] = "projected"
    return ops, inv


# A vector lookup only proposes a cover. The counterexample check admits it.
SAMPLES = [
    (0xF398A695FEDCBA91, 0x813A9BB45C238B07),
    (0, 0),
    (17, 65),
    (MASK, 32),
    (1 << 63, 1),
    (1, 63),
    (9, MASK),
    (0x44221, 0x1000),
]


def apply(expr, a, b):
    return z3.substitute(expr, (X, a), (Y, b))


def val(x):
    return z3.BitVecVal(x, 64)


def eval_at(expr, a, b):
    return z3.simplify(apply(expr, a, b)).as_long()


def signature(term):
    return tuple(eval_at(term, val(x), val(y)) for x, y in SAMPLES)


def search(ops, target, extra):
    want = defaultdict(list)
    for op in ops:
        want[signature(op.term)].append(op)
    found = {}

    def admit(expr, parts, flip):
        hits = want.get(signature(expr), [])
        for src in hits:
            if src.key in found or (src.arity == 1 and (flip or any(o.arity == 2 for o in parts))):
                continue
            if prove(expr, src.term):
                found[src.key] = (parts, flip)

    # Only accumulator forms are components. Y survives both instructions.
    candidates = sorted(
        (o for o in ops + extra if o.arch == target and o.native), key=lambda o: (len(o.raw), o.key)
    )
    for o in candidates:
        admit(o.term, [o], 0)
        if o.arity == 2:
            admit(apply(o.term, Y, X), [o], 1)
    missing = {k[0] for k, v in want.items() if any(o.key not in found for o in v)}
    a, b = map(val, SAMPLES[0])
    for f in candidates:
        for flip, (u, v) in enumerate([(a, b), (b, a)]):
            inner = val(eval_at(f.term, u, v))
            for g in candidates:
                if eval_at(g.term, inner, v) not in missing:
                    continue
                expr = apply(g.term, f.term, Y)
                if flip:
                    expr = apply(expr, Y, X)
                admit(expr, [f, g], flip)
    for f in flag_pairs(target):
        admit(f.term, [f], 0)
        for g in candidates:
            if g.arity == 1 and len(f.raw) + len(g.raw) <= 24:
                expr = apply(g.term, f.term, Y)
                if eval_at(expr, a, b) in missing:
                    admit(expr, [f, g], 0)
    # Grow a small grammar of unary compositions sharing a field.
    # Try them on either side of a register operation. Filter by the
    # first sample before building the symbolic term.
    groups = defaultdict(list)
    for op in candidates:
        k = op.key.rsplit(".", 1)[-1]
        if op.arity == 1 and k.isdigit() and int(k) >= 8:
            groups[k].append(op)
    binary = [o for o in candidates if o.arity == 2]
    missing = {k[0] for k, v in want.items() if any(o.key not in found for o in v)}
    seen = set()
    for group in groups.values():
        for g, h in itertools.product(group, repeat=2):
            suffix = z3.simplify(apply(h.term, g.term, Y))
            if suffix.eq(X) or suffix in seen:
                continue
            seen.add(suffix)
            for f in binary:
                for parts, expr in [
                    ([f, g, h], apply(suffix, f.term, Y)),
                    ([g, h, f], apply(f.term, suffix, Y)),
                ]:
                    if eval_at(expr, a, b) in missing:
                        admit(expr, parts, 0)
    # For unresolved fields, reuse discovered unary projections around
    # a binary instruction. Restrict BOTH terms to the legal input domain.
    pending = [o for o in ops if o.domain > 0 and o.key not in found]
    if pending:
        projections = {signature(X): (X, [])}
        for op in ops:
            if op.arity != 1 or op.key not in found:
                continue
            parts, flip = found[op.key]
            if flip or len(parts) > 2:
                continue
            sig = signature(op.term)
            if sig not in projections and prove(apply(op.term, op.term, Y), op.term):
                projections[sig] = (op.term, parts)
        for src in pending:
            field = Y & val((1 << src.domain) - 1)
            goal = signature(src.term)
            choices = []
            for before, left in projections.values():
                for f in binary:
                    mid = apply(f.term, before, field)
                    sample = val(eval_at(mid, a, b))
                    for after, right in projections.values():
                        if eval_at(after, sample, b) != goal[0]:
                            continue
                        parts = left + [f] + right
                        size = sum(len(p.raw) for p in parts)
                        if size <= 24:
                            choices.append((size, parts, apply(after, mid, Y)))
            for _, parts, expr in sorted(choices, key=lambda c: c[0]):
                if signature(expr) == goal and prove(expr, src.term):
                    found[src.key] = (parts, 0)
                    break
    return found


def direct_fields(ops, covers):
    """Instantiate the successful fixed cover at every small legal field."""
    result = {}
    for t, arch in enumerate(ARCH):
        lib = means.Lib("lib/" + arch + ".fi")
        jobs = {}
        for op in ops:
            if not op.domain:
                continue
            anchor = covers[t].get(op.key[:-3] + "7")
            if not anchor or anchor[1]:
                continue
            asm = " / ".join(p.asm for p in anchor[0])
            if not asm.endswith(" , 7") or "/" in asm:
                continue
            width = min(abs(op.domain), 6)
            start = -(1 << (width - 1)) if op.domain < 0 else 0
            for k in range(start, start + (1 << width)):
                jobs[op.key, k] = (op, asm[:-1] + str(k))
        codes = encode(arch, sorted({line for op, line in jobs.values()}))
        for (key, k), (op, line) in jobs.items():
            if line not in codes or len(codes[line]) > 8:
                continue
            try:
                m = lib.find(line)
                if not m or m[0].head not in BASE[arch].split():
                    continue
                expr = project(lib, line, m[0], len(codes[line]), REGS[arch][0])
                if prove(term(expr, REGS[arch][:1]), apply(op.term, X, val(k))):
                    result.setdefault((key, t), {})[k] = codes[line]
            except (ValueError, KeyError):
                pass
    return result


def reduction(e):
    """Recognize a fold of uniform one-bit lanes, then pair adjacent
    lanes in parallel. The final proof checks carries and grouping."""
    if e.decl().kind() not in (z3.Z3_OP_BADD, z3.Z3_OP_BAND, z3.Z3_OP_BOR, z3.Z3_OP_BXOR):
        return
    f = e.decl()
    todo = [e]
    leaves = []
    while todo:
        node = todo.pop()
        if node.decl() == f:
            todo.extend(node.children())
        elif node.decl().kind() == z3.Z3_OP_ZERO_EXT and node.arg(0).size() == 1:
            leaves.append(node.arg(0))
        else:
            return
    if len(leaves) != 64:
        return
    if any(x.decl().kind() != z3.Z3_OP_EXTRACT for x in leaves):
        return
    if sorted(x.params()[0] for x in leaves) != list(range(64)):
        return
    v = leaves[0].arg(0)
    if any(not x.arg(0).eq(v) for x in leaves):
        return
    width = 1
    while width < 64:
        mask = val(sum(((1 << width) - 1) << i for i in range(0, 64, 2 * width)))
        v = f(v & mask, z3.LShR(v, width) & mask)
        width *= 2
    return v


def priority(e):
    """Try a balanced decision tree for a chain of single-bit tests.
    The order and result labels come from the source, never the mnemonic."""
    bits = []
    while z3.is_app_of(e, z3.Z3_OP_ITE):
        pred, yes, e = e.children()
        if not z3.is_eq(pred) or not yes.eq(val(len(bits))):
            return
        x, one = pred.children()
        if x.decl().kind() != z3.Z3_OP_EXTRACT or x.size() != 1 or not one.eq(z3.BitVecVal(1, 1)):
            return
        if bits and not x.arg(0).eq(v):
            return
        v = x.arg(0)
        bits.append(x.params()[0])
    if len(bits) != 64 or not e.eq(val(64)):
        return
    reverse = bits[0] == 63
    if bits != sorted(range(64), reverse=reverse):
        return
    # Skip the first half only when it has no true bit. Carry a single
    # selected subproblem into the next level, sharing the decision.
    offset = val(0)
    for w in (32, 16, 8, 4, 2, 1):
        lo = v & val((1 << w) - 1)
        hi = z3.LShR(v, w)
        first = hi if reverse else lo
        empty = z3.If(z3.ULT(first, val(1)), val(1), val(0))
        delta = empty << val(w.bit_length() - 1)
        offset = offset + delta
        v = z3.LShR(v, val(w) - delta if reverse else delta) & val((1 << w) - 1)
    return offset + (v ^ val(1))


def choose_selector(match):
    """Enumerate the 256 Boolean functions of a mask and two data bits."""
    leaves = {0xF0: X, 0xCC: Y, 0xAA: z3.BitVec("other", 64)}
    expressions = dict(leaves)
    costs = dict.fromkeys(leaves, 0)
    ops = [
        (kind, fn)
        for kind, fn in (
            (lambda x, y: x & y, int.__and__),
            (lambda x, y: x | y, int.__or__),
            (lambda x, y: x ^ y, int.__xor__),
        )
        if match(kind(X, Y), 2)
    ]
    goal = sum(1 << i for i in range(8) if (i >> 1 if i & 4 else i) & 1)
    for cost in range(1, 5):
        for a, b in itertools.product(list(expressions), repeat=2):
            if costs[a] + costs[b] + 1 != cost:
                continue
            for op, evaluate in ops:
                k = evaluate(a, b)
                if k in expressions:
                    continue
                expressions[k] = op(expressions[a], expressions[b])
                costs[k] = cost
                if k == goal:
                    return lambda m, t, f: z3.substitute(
                        expressions[k], (X, m), (Y, t), (leaves[0xAA], f)
                    )
    raise ValueError("no portable selector")


def compact_selects(ops, arch, table):
    # Compare the tied-destination candidates against uncovered results.
    if arch == "rv64":
        return
    want = defaultdict(list)
    for op in ops:
        if op.arity == 2 and not op.domain and op.key not in table:
            want[signature(op.term)].append(op)
    for item in flag_pairs(arch, selects=True):
        for src in want[signature(item.term)]:
            if src.key not in table and prove(src.term, item.term, limit=2000000):
                table[src.key] = ([item], 0)


def guarded(ops, arch, table):
    """Try short nonzero arms with a bypass or a constant on the zero arm.
    Fiat probes assemble each instruction at PC zero, so branch operands
    are distances from the branch itself. Check both paths after layout.
    """
    lib = means.Lib("lib/" + arch + ".fi")
    dst, src = REGS[arch][:2]
    wanted = defaultdict(list)
    for op in ops:
        if not op.domain and op.key not in table:
            wanted[op.arity, signature(op.term)].append(op)

    def candidates():
        if arch == "x64":
            for scan in ("bsf", "bsr"):
                for tail in ([], ["xor rax, 63"], ["not rax"]):
                    yield 1, [f"{scan} rax, rax", *tail]
            for tail in ([], ["mov rax, rdx"]):
                yield 2, ["push rdx", "xor rdx, rdx", "div rcx", *tail, "pop rdx"]
        elif arch == "a64":
            yield 2, ["udiv x9, x9, x10"]
            yield 2, ["udiv x15, x9, x10", "msub x9, x15, x10, x9"]
        else:
            yield 2, ["divu x5, x5, x6"]

    arms = list(candidates())
    const, branch, jump = {
        "x64": ("mov rax, {}", "jne {}", "jmp {}"),
        "a64": ("mov x9, {}", "cbnz x10, {}", "b {}"),
        "rv64": ("addi x5, x0, {}", "bne x6, x0, {}", "jal x0, {}"),
    }[arch]
    defaults = [[], *[[const.format(k)] for k in (0, -1, 64)]]
    lines = {s for _, arm in arms for s in arm} | {s for arm in defaults for s in arm}
    if arch == "x64":
        lines.update(["test rax, rax", "test rcx, rcx"])
    size = 2 if arch == "x64" else 4
    lines.update(fmt.format(k) for fmt in (branch, jump) for k in range(size, 25, size))
    # x64 instructions can also end on odd addresses.
    if arch == "x64":
        lines.update(fmt.format(k) for fmt in (branch, jump) for k in range(3, 25, 2))
    codes = encode(arch, sorted(lines))

    def length(seq):
        return sum(len(codes[s]) for s in seq)

    def run(seq, state, guard=None):
        paths = [(guard, state)]
        for line in seq:
            new = []
            for pred, st in paths:
                for cond, after, pc, trap in st.run(lib.bind(*lib.find(line)), 0, len(codes[line])):
                    path = cond or pred
                    if cond and pred:
                        path = f"(and {pred} {cond})"
                    if path and safe_path(path, ["true"]):
                        continue
                    if trap or after.undef_when and not safe_path(path, after.undef_when):
                        raise ValueError
                    new.append((path, after, pc))
            if len(new) != 1:
                raise ValueError
            pred, state, pc = new[0]
            if pc != len(codes[line]):
                raise ValueError
            paths = [(pred, state)]
        return paths[0][1]

    for arity, normal in arms:
        prefix = []
        if arch == "x64":
            reg = "rax" if arity == 1 else "rcx"
            prefix = [f"test {reg}, {reg}"]
        # Push/pop preserve the ABI's third argument around the implicit
        # register pair. Like the graph spill helpers this is trusted glue.
        save = normal[0] == "push rdx"
        body = normal[1:-1] if save else normal
        for default in defaults:
            skip = [jump.format(size + length(normal))]
            distance = size + length(default + skip)
            test = branch.format(distance)
            seq = prefix + [test] + default + skip + normal
            if length(seq) > 24 or len(codes[test]) != size or (skip and length(skip) != size):
                continue
            st = run(prefix, means.Smt(lib))
            branches = st.run(lib.bind(*lib.find(test)), 0, size)
            if len(branches) != 2:
                continue
            jump_paths = means.Smt(lib).run(lib.bind(*lib.find(skip[0])), 0, size)
            if (
                len(jump_paths) != 1
                or jump_paths[0][2] != size + length(normal)
                or jump_paths[0][3]
            ):
                raise ValueError(skip)
            expr = None
            for guard, state, pc, trap in branches:
                if trap or not guard or pc not in (size, distance):
                    raise ValueError(test)
                active = pc == distance
                result = run(body if active else default, state, guard)
                allowed = {dst, src}
                if save:
                    allowed.add(2)
                if arch == "a64":
                    allowed.add(15)
                if result.mem != "init_mem" or set(result.scalars) - FLAGS:
                    raise ValueError(seq)
                for (file, r), value in result.regs.items():
                    if (file != "reg" or r not in allowed) and value != f"init_r{r}":
                        raise ValueError(seq)
                value = result.term(result.get("reg", dst))
                if result.undef_when:
                    value = re.sub(r"undef_\d+", means.bv(0), value)
                expr = value if expr is None else means.ite(guard, value, expr)
            out = term(expr, [dst, src][:arity])
            for op in wanted[arity, signature(out)]:
                raw = b"".join(codes[s] for s in seq)

                # Simplify the two exhaustive divisor cases before bit blasting.
                def split(v, zero):
                    return z3.simplify(
                        z3.substitute(v, (z3.simplify(Y == val(0)), z3.BoolVal(zero)))
                    )

                if op.key not in table and all(
                    prove(split(out, z), split(op.term, z)) for z in (False, True)
                ):
                    item = Op("", -1, arch, arity, out, " / ".join(seq), raw, True, "", (), 0)
                    table[op.key] = ([item], 0)


def compose(ops, covers, fields):
    """Tile the unfolded source term with shared, already proved results."""
    shared = [o for o in ops if not o.domain and all(o.key in c for c in covers)]
    shared.sort(key=lambda o: sum(len(p.raw) for c in covers for p in c[o.key][0]))
    index = defaultdict(list)
    for o in shared:
        index[o.arity, signature(o.term)].append(o)
    memo = {}

    def match(expr, arity):
        if (expr, arity) not in memo:
            hits = index[arity, signature(expr)]
            memo[expr, arity] = next((o for o in hits if prove(o.term, expr)), None)
        return memo[expr, arity]

    # Index immediate covers only when all targets have checked direct bytes.
    immediate = defaultdict(list)
    for op in ops:
        if not op.domain:
            continue
        for k in sorted(set.intersection(*(set(fields.get((op.key, t), {})) for t in range(3)))):
            v = apply(op.term, X, val(k))
            immediate[signature(v)].append((op, k, v))
    select = choose_selector(match)
    results = {}
    for src in ops:
        if src.domain or all(src.key in c for c in covers):
            continue
        nodes = []
        values = [X, Y]
        known = {X: 0, Y: 1}

        def add(op, a=0, b=0, literal=0):
            if len(nodes) >= 96:
                raise ValueError
            expr = (
                apply(op.term, values[a], val(literal) if op.domain else values[b])
                if op
                else val(literal)
            )
            nodes.append((op, a, b, literal))
            values.append(expr)
            return len(values) - 1

        def lower(e):
            if e in known:
                return known[e]
            if not z3.is_bv(e) or e.size() != 64:
                raise ValueError
            if z3.is_bv_value(e):
                out = add(None, literal=e.as_long())
            elif z3.is_app_of(e, z3.Z3_OP_ITE):
                tree = priority(e)
                if tree is not None:
                    out = lower(tree)
                else:
                    test, yes, no = e.children()
                    if (
                        test.decl().kind() in (z3.Z3_OP_SLT, z3.Z3_OP_ULT)
                        and yes.eq(val(1))
                        and no.eq(val(0))
                    ):
                        op = match(z3.If(test.decl()(X, Y), val(1), val(0)), 2)
                        if not op:
                            raise ValueError
                        out = add(op, lower(test.arg(0)), lower(test.arg(1)))
                    else:
                        if z3.is_not(test):
                            test = test.arg(0)
                            yes, no = no, yes
                        if z3.is_distinct(test) and test.arg(1).eq(val(0)):
                            bit = z3.If(z3.ULT(val(0), test.arg(0)), val(1), val(0))
                        elif z3.is_eq(test) and test.arg(1).eq(val(0)):
                            bit = z3.If(z3.ULT(test.arg(0), val(1)), val(1), val(0))
                        else:
                            raise ValueError
                        out = lower(select(-bit, yes, no))
            elif (fold := reduction(e)) is not None:
                out = lower(fold)
            elif e.num_args() == 1:
                child = e.arg(0)
                if child.decl().kind() == z3.Z3_OP_EXTRACT:
                    child = child.arg(0)
                if child.size() != 64:
                    raise ValueError
                op = match(z3.substitute(e, (child, X)), 1)
                if not op:
                    raise ValueError
                out = add(op, lower(child))
            elif e.num_args() > 2 and all(z3.is_bv(c) and c.size() == 64 for c in e.children()):
                op = match(e.decl()(X, Y), 2)
                if not op:
                    raise ValueError
                out = lower(e.arg(0))
                for child in e.children()[1:]:
                    out = add(op, out, lower(child))
            elif e.num_args() == 2 and all(z3.is_bv(c) and c.size() == 64 for c in e.children()):
                f = e.decl()
                left, right = e.children()
                if z3.is_bv_value(right):
                    goal = f(X, right)
                    for family, k, v in immediate.get(signature(goal), []):
                        if prove(v, goal):
                            out = add(family, lower(left), literal=k & MASK)
                            known[e] = out
                            return out
                    op = match(goal, 1)
                    if op:
                        out = add(op, lower(left))
                        known[e] = out
                        return out
                op = match(f(X, Y), 2)
                if (
                    guard_shifts
                    and not op
                    and e.decl().kind() in (z3.Z3_OP_BSHL, z3.Z3_OP_BLSHR)
                    and not z3.is_bv_value(right)
                ):
                    # Check whether the count can reach the IR's zero case.
                    if not prove(z3.ULT(right, val(64)), z3.BoolVal(True)):
                        valid = z3.If(z3.ULT(right, val(64)), val(1), val(0))
                        out = lower(select(-valid, f(left, right & val(63)), val(0)))
                        known[e] = out
                        return out
                if not op:
                    # Targets may ignore high count bits. Accept the guess
                    # only after checking the whole expression below.
                    op = match(f(X, Y & val(63)), 2)
                if not op:
                    raise ValueError
                out = add(op, lower(left), lower(right))
            else:
                raise ValueError
            known[e] = out
            return out

        # Masked shifts can be correct in context even when a subterm
        # differs. Ask for the larger guarded version only on failure.
        for guard_shifts in (False, True):
            nodes.clear()
            values[:] = [X, Y]
            known = {X: 0, Y: 1}
            try:
                last = lower(src.tree)
                if nodes and last == len(values) - 1 and prove(values[last], src.term):
                    results[src.key] = nodes
                    break
            except ValueError:
                break
    return results


def name_index(keys):
    """Generate a sparse linear-probing index. IDs remain in source order."""
    size = 1 << (3 * len(keys)).bit_length()
    slots = [0] * size
    for i, key in enumerate(keys, 1):
        h = 0
        for byte in key.encode("ascii"):
            h = (h * 33 + byte) % size
        while slots[h]:
            h = (h + 1) % size
        slots[h] = i
    print("static const unsigned short dag_names[] = {")
    for start in range(0, size, 16):
        print("  " + ",".join(map(str, slots[start : start + 16])) + ",")
    print("};")


def header(ops, covers, recipes, fields):
    print("/* Generated by tools/function_dag.py. Indexed by source key, then target. */")
    ids = {o.key: i for i, o in enumerate(ops, 1)}
    offsets = {}
    offset = 0
    print("static const fp_dag_node dag_parts[] = {")
    for key, nodes in recipes.items():
        offsets[key] = offset
        for op, a, b, k in nodes:
            print("  {%d,%d,%d,UINT64_C(%d)}," % (ids[op.key] if op else 0, a, b, k))
        offset += len(nodes)
    print("};")
    print("static const DagSmall dag_small[][64] = {")
    layouts = {}
    field_ids = {}
    for key, field in fields.items():
        row = tuple(field.get(i, field.get(i - 64, b"")) for i in range(64))
        if row not in layouts:
            layouts[row] = len(layouts) + 1
            print("  {")
            for i, data in enumerate(row):
                if data:
                    print("    [%d]={%d,{%s}}," % (i, len(data), ",".join(map(str, data))))
            print("  },")
        field_ids[key] = layouts[row]
    print("};")
    print("static const DagOp dag_ops[] = {")
    for o in ops:
        print('  {"%s", %d, %d, {' % (o.key, 1 if o.domain else o.arity, o.domain))
        for t, table in enumerate(covers):
            if o.key not in table and o.key in recipes:
                nodes = recipes[o.key]
                count = sum(
                    sum(1 + p.asm.count(" / ") for p in table[node.key][0])
                    for node, *_ in nodes
                    if node
                )
                assert 0 < count < 256 and offsets[o.key] < 65536
                print("    {0,0,%d,{0},0,%d,%d}," % (count, offsets[o.key], len(nodes)))
                continue
            if o.key not in table:
                print("    {0},")
                continue
            parts, flip = table[o.key]
            data = b"".join(p.raw for p in parts)
            assert 0 < len(data) <= 24
            print(
                "    {%d,%d,%d,{%s},%d,0,0}, /* %s */"
                % (
                    len(data),
                    flip,
                    sum(1 + p.asm.count(" / ") for p in parts),
                    ",".join(map(str, data)),
                    field_ids.get((o.key, t), 0),
                    " / ".join(p.asm for p in parts),
                )
            )
        print("  }},")
    print("};")
    name_index([o.key for o in ops])


def report(ops, inv, covers, recipes, path):
    with open(path, "w", newline="") as file:
        w = csv.writer(file, lineterminator="\n")
        w.writerow(
            ["source", "pattern", "status", "operation", "arity", "binding", "inputs", *ARCH]
        )
        by = defaultdict(list)
        for o in ops:
            by[o.index].append(o)
        for i, row in enumerate(inv):
            if i not in by:
                w.writerow([*row, "", "", "", "", "", "", ""])
            for o in by[i]:
                w.writerow(
                    [
                        *row,
                        o.key,
                        o.arity,
                        o.source,
                        " ".join(map(str, o.inputs)),
                        *[
                            (
                                ("swap: " if table[o.key][1] else "")
                                + " / ".join(p.asm for p in table[o.key][0])
                                if o.key in table
                                else (
                                    "graph: "
                                    + " / ".join(
                                        (
                                            f"{node.key}({a},{k if node.domain else b})"
                                            if node
                                            else f"const({k})"
                                        )
                                        for node, a, b, k in recipes[o.key]
                                    )
                                    if o.key in recipes
                                    else ""
                                )
                            )
                            for table in covers
                        ],
                    ]
                )
    for arch in ARCH:
        indices = {i for i, row in enumerate(inv) if row[0] == arch}
        good = [o for o in ops if o.arch == arch]
        print(
            arch,
            len(indices),
            "forms",
            len(set(o.index for o in good)),
            "projected",
            len(good),
            "instances",
            file=sys.stderr,
        )
        for a, table in zip(ARCH, covers):
            hit = [o for o in good if o.key in table]
            print(
                " ->",
                a,
                len(set(o.index for o in hit)),
                len(hit),
                Counter(sum(1 + p.asm.count(" / ") for p in table[o.key][0]) for o in hit),
                file=sys.stderr,
            )


def with_fragments(source):
    """Run the same C allocator offline for long, closed recipes."""
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "input.h"
        path.write_text(source)
        exe = Path(tmp) / "fragments"
        subprocess.run(
            [
                "cc",
                "-std=c99",
                f'-DDAG_INPUT="{path}"',
                "tools/fm/dag_fragments.c",
                "tools/fm/compile.c",
                "tools/fm/records.c",
                "-o",
                exe,
            ],
            check=True,
        )
        return source + subprocess.check_output([exe], text=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv")
    args = parser.parse_args()
    ops, inv = discover()
    covers = []
    for a in ARCH:
        extra = [
            o
            for o in library(a, [], [2, 3, 8, 16, 48, 56])
            if o.native and o.arity == 1 and o.key.rsplit(".", 1)[-1].isdigit()
        ]
        covers.append(search(ops, a, extra))
    fields = direct_fields(ops, covers)
    for a, table in zip(ARCH, covers):
        guarded(ops, a, table)
    recipes = compose(ops, covers, fields)
    for a, table in zip(ARCH, covers):
        compact_selects(ops, a, table)
    if args.csv:
        report(ops, inv, covers, recipes, args.csv)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        header(ops, covers, recipes, fields)
    sys.stdout.write(with_fragments(buf.getvalue()))
