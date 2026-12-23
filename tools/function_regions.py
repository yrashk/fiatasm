"""Discover register selects, arithmetic covers and shift pairs from Fiat meanings."""

import itertools
import re

import means
from function_folds import encode, equivalent, run

ops = ["bvadd", "bvsub", "bvmul", "bvand", "bvor", "bvxor"]
predicates = ["=", "distinct", "bvult", "bvule", "bvugt", "bvuge"]


def forms(arch, lib, count):
    # Probe the register fields of the two layouts understood by the emitter.
    x86 = arch == "x64"

    def stmt(head, regs):
        return (
            head
            + " "
            + ", ".join(
                (
                    "rax rcx rdx rbx rsp rbp rsi rdi r8 r9 r10 r11 r12 r13 r14 r15".split()[r]
                    if x86
                    else f"x{r}"
                )
                for r in regs
            )
        )

    for rule in lib.rules:
        if (
            not rule.meaning
            or len(rule.pat) != 2 * count
            or [v[2] for v in rule.pat if v[0] == "cap"] != ["reg"] * count
        ):
            continue
        regs = list(range(2, 2 + count))
        s = stmt(rule.head, regs)
        if not lib.find(s):
            continue
        ir = lib.bind(*lib.find(s))
        if len(ir) != 1:
            continue

        def write(block):
            return len(block) == 1 and block[0][:6] == ("wreg", "reg", 2, 0, 64, "zext")

        if count == 4:
            if not write(ir) or ir[0][-1][0] != "bin":
                continue
        elif ir[0][0] != "if" or not write(ir[0][2]) or (ir[0][3] and not write(ir[0][3])):
            continue
        probes = [regs, [0] * count] + [
            [r if i == j else 0 for i in range(count)] for j in range(count) for r in range(16)
        ]
        raw = encode(arch, [stmt(rule.head, p) for p in probes])
        if not raw:
            continue
        base = int.from_bytes(raw[stmt(rule.head, [0] * count)], "little")
        for p in probes:
            if x86:
                d, a = p
                v = base | ((d >> 3) << 2) | (a >> 3) | (((d & 7) << 3 | (a & 7)) << 24)
            else:
                v = base | sum(r << k for r, k in zip(p, [0, 5, 16, 10]))
            if raw.get(stmt(rule.head, p)) != v.to_bytes(4, "little"):
                raise ValueError(s)
        yield s, base


def discover(arch):
    lib = means.Lib(f"lib/{arch}.fi")
    x86 = arch == "x64"
    a, b = (0, 6 if x86 else 1)
    [(cond, prefix, pc, trap)] = run(
        lib, "cmp rax, rsi" if x86 else "cmp x0, x1", size=3 if x86 else 4
    )
    if not (
        not cond
        and not trap
        and not prefix.undef_when
        and pc == (3 if x86 else 4)
        and prefix.mem == "init_mem"
        and all(f == "reg" and v == f"init_r{i}" for (f, i), v in prefix.regs.items())
    ):
        raise ValueError("unexpected comparison effect")
    tests = []
    for s, base in forms(arch, lib, 2 if x86 else 3):
        paths = run(lib, s, prefix.copy())
        if len(paths) != 2 or any(
            t or pc != 4 or st.undef_when or st.mem != "init_mem" for _, st, pc, t in paths
        ):
            continue
        (p, y, _, _), (_, n, _, _) = paths
        term = f'(ite {p} {y.term(y.get("reg",2))} {n.term(n.get("reg",2))})'
        if re.search(r"init_(?!r\d)|undef_", term):
            continue
        for swap, (u, v) in enumerate([(a, b), (b, a)]):
            for i, op in enumerate(predicates):
                ref = f"(ite ({op} init_r{u} init_r{v}) init_r3 init_r{2 if x86 else 4})"
                tests.append((i, (swap, base, s), term, ref))
    table = {}
    for (i, row, _, _), ok in zip(tests, equivalent([t[2:] for t in tests]), strict=True):
        if ok:
            table[i] = min(row, table.get(i, row))
    print("  {")
    for i in range(6):
        swap, base, s = table[i]
        print(f"    {{0x{base:08x}u, {swap}}}, /* {s} */")
    print("  },")
    return lib


def fused(lib):
    tests = []
    for s, base in forms("a64", lib, 4):
        [(p, st, pc, t)] = run(lib, s)
        if p or t or pc != 4 or st.undef_when or st.mem != "init_mem":
            continue
        term = st.term(st.get("reg", 2))
        for i, j in itertools.product(range(6), repeat=2):
            if sorted(re.findall(r"bv[a-z]+", term)) != sorted([ops[i], ops[j]]):
                continue
            inner = f"({ops[i]} init_r3 init_r4)"
            for side, args in enumerate([inner + " init_r5", "init_r5 " + inner]):
                tests.append((base, i, j, side, s, term, f"({ops[j]} {args})"))
    for (base, i, j, side, s, _, _), ok in zip(
        tests, equivalent([t[-2:] for t in tests]), strict=True
    ):
        if ok:
            print(f"  {{0x{base:08x}u, {i}, {j}, {side}}}, /* {s} */")


def paired_shifts(lib):
    # Index one-register forms by the two counts found in their meaning.
    # The source requires no relationship between the counts.
    terms = {}
    for rule in lib.rules:
        if (
            not rule.meaning
            or len(rule.pat) != 4
            or [v[2] for v in rule.pat if v[0] == "cap"] != ["reg", None]
        ):
            continue
        seed = f"{rule.head} rax, 17"
        if not lib.find(seed):
            continue
        ir = str(lib.bind(*lib.find(seed)))
        if "lshr" not in ir or "<<" not in ir:
            continue
        for k in range(1, 64):
            s = f"{rule.head} rax, {k}"
            paths = run(lib, s)
            if len(paths) != 1:
                continue
            p, st, pc, t = paths[0]
            if p or t or pc != 4 or st.mem != "init_mem" or set(st.regs) != {("reg", 0)}:
                continue
            term = st.term(st.get("reg", 0))
            if re.search(r"init_(?!r0\b)|undef_", term):
                continue
            counts = re.findall(r"bv(?:shl|lshr) init_r0 (#x[0-9a-f]+)", term)
            if len(counts) != 2:
                continue
            for a, b in [counts, counts[::-1]]:
                ref = f"(bvor (bvshl init_r0 {a}) (bvlshr init_r0 {b}))"
                terms[s, a, b] = (term, ref)
    rows = {}
    for (s, a, b), ok in zip(terms, equivalent(list(terms.values())), strict=True):
        if ok:
            rows.setdefault(int(a[2:], 16), (s, int(b[2:], 16)))
    names = "rax rcx rdx rbx rsp rbp rsi rdi r8 r9 r10 r11 r12 r13 r14 r15".split()
    raw = encode("x64", [s.replace("rax", r) for s, _ in rows.values() for r in names])
    print("static const ShiftPair pairs[64] = {")
    for a, (s, b) in sorted(rows.items()):
        base = int.from_bytes(raw[s], "little")
        for i, r in enumerate(names):
            v = base | (i >> 3) | ((i & 7) << 16)
            if v.to_bytes(4, "little") != raw[s.replace("rax", r)]:
                raise ValueError(s)
        print(f"  [{a}] = {{0x{base:08x}u, {b}}}, /* {s} */")
    print("};")


if __name__ == "__main__":
    print("/* Generated by tools/function_regions.py. */")
    print("static const Select selects[2][6] = {")
    x86 = discover("x64")
    arm = discover("a64")
    print("};\nstatic const Fusion fusions[] = {")
    fused(arm)
    print("};")
    paired_shifts(x86)
