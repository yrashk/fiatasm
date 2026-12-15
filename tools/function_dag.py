"""Mine register projections and short instruction covers from bound Fiat meanings."""

import argparse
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


def flag_pairs(arch):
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
        if m.head.startswith(("set", "cset.")) and caps in (["reg8"], ["reg"]):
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


def term(expr, inputs):
    decls = {f"init_r{r}": v for r, v in zip(inputs, [X, Y])}
    if set(re.findall(r"init_\w+", expr)) - decls.keys():
        raise ValueError("implicit input")
    return z3.simplify(
        z3.parse_smt2_string(f"(assert (= x {expr}))", decls=dict(decls, x=X))[0].arg(1)
    )


def prove(a, b):
    if a.eq(b):
        return True
    s = z3.SolverFor("QF_BV")
    s.set(rlimit=250000)
    s.add(a != b)
    return s.check() == z3.unsat


def library(arch, inventory):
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

        for imm in VALUES if None in caps else [None]:
            try:
                line = render(ids, imm)
                expr = project(lib, line, m, 4, ids[0])
                used = [r for r in ids if re.search(rf"init_r{r}\b", expr)]
                if arch == "x64" and re.search(r"init_r1\b", expr):
                    used.append(1)
                if not 1 <= len(used) <= 2 or expr == f"init_r{ids[0]}":
                    row[2] = "arity or no result"
                    continue
                op = term(expr, used)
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
            op,
            stmt,
            raw,
            m.head in BASE[arch].split() and (arch == "x64" or len(raw) == 4),
            line,
            inputs,
            len(codes[line]),
        )


def source_regs(arch):
    # Keep implicit RAX and CL separate from explicit x64 arguments.
    return (8, 9, 10, 11) if arch == "x64" else REGS[arch]


def discover():
    inv = []
    ops = sorted((o for a in ARCH for o in library(a, inv)), key=lambda o: o.key)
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


def search(ops, target):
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
        (o for o in ops if o.arch == target and o.native), key=lambda o: (len(o.raw), o.key)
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
    return found


def header(ops, covers):
    print("/* Generated by tools/function_dag.py. Indexed by source key, then target. */")
    for o in ops:
        print('  {"%s", %d, {' % (o.key, o.arity))
        for table in covers:
            if o.key not in table:
                print("    {0,0,0,{0}},")
                continue
            parts, flip = table[o.key]
            data = b"".join(p.raw for p in parts)
            assert 0 < len(data) <= 24
            print(
                "    {%d,%d,%d,{%s}}, /* %s */"
                % (
                    len(data),
                    flip,
                    sum(1 + p.asm.count(" / ") for p in parts),
                    ",".join(map(str, data)),
                    " / ".join(p.asm for p in parts),
                )
            )
        print("  }},")


def report(ops, inv, covers, path):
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
                                else ""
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv")
    args = parser.parse_args()
    ops, inv = discover()
    covers = [search(ops, a) for a in ARCH]
    if args.csv:
        report(ops, inv, covers, args.csv)
    header(ops, covers)
