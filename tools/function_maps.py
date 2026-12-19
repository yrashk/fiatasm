"""Offline synthesis of two-range map bodies and legal traversal orders."""

import argparse
from pathlib import Path
import re
import subprocess
import tempfile

import means
from function_folds import encode, run

OPS = ("copy", "bvand", "bvor", "bvxor")
ARCH = ("x64", "a64", "rv64")
REGS = (
    ("rdi", "rsi", "rdx", "rcx", "r8", "r9", "rax"),
    ("x3", "x1", "x2", "x4", "x5", "x6", "x0"),
    ("x13", "x11", "x12", "x14", "x15", "x16", "x10"),
)


def solve(preamble, queries):
    script = [preamble]
    for q in queries:
        script.extend(["(push)", f"(assert {q})", "(check-sat)", "(pop)"])
    answers = subprocess.check_output(
        ["z3", "-in"], text=True, input="\n".join(script) + "\n"
    ).splitlines()
    if len(answers) != len(queries) or not set(answers) <= {"sat", "unsat"}:
        raise ValueError(answers)
    return [a == "unsat" for a in answers]


def schedule():
    # Can a write at i overwrite a future source byte j? A block reads
    # before writing, so proving this for distinct bytes suffices.
    pre = """(set-logic QF_BV)
(declare-const d (_ BitVec 64)) (declare-const s (_ BitVec 64))
(declare-const i (_ BitVec 64)) (declare-const j (_ BitVec 64))
(declare-const n (_ BitVec 64))
(assert (and (bvuge (bvadd d n) d) (bvuge (bvadd s n) s)
             (bvult i n) (bvult j n) (= (bvadd d i) (bvadd s j))))"""
    guards = ["(bvule d s)", "(bvugt d s)", "(or (bvule (bvadd d n) s) (bvule (bvadd s n) d))"]
    valid = solve(pre, [f"(and {g} ({op} i j))" for g in guards for op in ("bvult", "bvugt")])
    return [next(k for k in (0, 1) if valid[2 * j + k]) for j in range(3)]


def bodies(idx):
    arch = ARCH[idx]
    d, s, n, t, u, _, _ = REGS[idx]
    lib = means.Lib(f"lib/{arch}.fi")
    # Take the learned families, then instantiate and recheck the new
    # pointer and scratch assignments. Try each candidate for every goal.
    mem = re.findall(r"/\* (\w+) .*?\+ 0\].*? \*/", Path("tools/fm/function_memory.h").read_text())
    mem = mem[idx * 6 : idx * 6 + 6]
    alu = re.findall(r"}, /\* (\w+) .*? \*/", Path("tools/fm/function_patterns.h").read_text())[
        idx * 6 + 3 : idx * 6 + 6
    ]
    candidates = []
    for slot, width in enumerate((1, 4, 8)):
        for off in ([0] if width != 8 else [0, 8, 16, 24]):
            for op in [None, *alu]:
                seq = [f"{mem[slot]} {t}, [{s} + {off}]"]
                if op:
                    seq.extend(
                        [
                            f"{mem[slot]} {u}, [{d} + {off}]",
                            f"{op} {t}, {u}" if idx == 0 else f"{op} {t}, {t}, {u}",
                        ]
                    )
                seq.append(
                    f"{mem[3+slot]} {t}, [{d} + {off}]"
                    if idx == 1
                    else f"{mem[3+slot]} [{d} + {off}], {t}"
                )
                candidates.append((width, off, seq))
    enc = encode(arch, sorted({x for _, _, seq in candidates for x in seq}))
    pre = "(set-logic QF_ABV)\n(declare-const init_mem (Array (_ BitVec 64) (_ BitVec 8)))\n"
    pre += "\n".join(f"(declare-const init_r{i} (_ BitVec 64))" for i in range(32))
    tests = []
    base, src, tmp, tmp2 = [(7, 6, 1, 8), (3, 1, 4, 5), (13, 11, 14, 15)][idx]
    for w, off, seq in candidates:
        st = means.Smt(lib)
        for stmt in seq:
            size = len(enc[stmt])
            [(cond, st, pc, trap)] = run(lib, stmt, st, size)
            if cond or pc != size or trap or st.undef_when:
                raise ValueError(stmt)
        flags = {"cf", "pf", "af", "zf", "sf", "of"} if idx == 0 else set()
        if set(st.scalars) - flags or any(
            k not in (("reg", tmp), ("reg", tmp2)) and v != f"init_r{k[1]}"
            for k, v in st.regs.items()
        ):
            raise ValueError(seq)
        for goal in OPS:
            initial = means.Smt(lib)
            ref = means.Smt(lib)
            for j in range(off, off + w):
                a = f"(bvadd init_r{base} {means.bv(j)})"
                b = f"(bvadd init_r{src} {means.bv(j)})"
                value = initial.call("load", [1, b])
                if goal != "copy":
                    old = initial.call("load", [1, a])
                    value = f"({goal} {old} {value})"
                ref.store(1, a, value)
            tests.append(((goal, w, off), seq, f"(distinct {st.mem} {ref.mem})"))
    answers = solve(pre, [x[2] for x in tests])
    found = {}
    for (key, seq, _), ok in zip(tests, answers, strict=True):
        if ok:
            found.setdefault(key, seq)
    return found, enc


def layout(idx, goal, disjoint, small, orders, found, enc):
    d, s, n, t, u, k, ret = REGS[idx]
    x86 = idx == 0
    arm = idx == 1
    lines = [f"mov {ret}, {d}" if x86 else f"mov {d}, {ret}" if arm else f"addi {d}, {ret}, 0"]
    fragments = []

    def step(r, delta):
        op = "add" if delta > 0 else "sub"
        return (
            f"{op} {r}, {abs(delta)}"
            if x86
            else f"{op} {r}, {r}, {abs(delta)}" if arm else f"addi {r}, {r}, {delta}"
        )

    def below(w, label):
        if idx == 2:
            return [f"addi {k}, x0, {w}", f"bltu {n}, {k}, {label}"]
        return [f"cmp {n}, {w}", ("jb " if x86 else "b.lo ") + label]

    directions = orders[2:] if disjoint else orders[:2]
    if not disjoint:
        lines += (
            [f"bgeu {s}, {d}, low"]
            if idx == 2
            else [f"cmp {d}, {s}", ("jbe " if x86 else "b.ls ") + "low"]
        )
    for index in reversed(range(len(directions))):
        rev = directions[index]
        label = "low" if index == 0 else "high"
        lines.append(label + ":")
        if rev:
            for r in (d, s):
                lines.append(f"add {r}, {n}" if x86 else f"add {r}, {r}, {n}")
        widths = [w for w in (8, 4, 1) if (goal, w, 0) in found and (not small or w == 1)]
        if not widths or widths[-1] != 1:
            raise ValueError(goal)
        w = widths[0]
        # Infer the largest contiguous tiling covered by the displacement table.
        offsets = []
        while (goal, w, len(offsets) * w) in found:
            offsets.append(len(offsets) * w)
        groups = [(w, offsets)] if len(offsets) > 1 else []
        groups.extend((width, [0]) for width in sorted({1, w}, reverse=True))
        for width, chunk in groups:
            size = width * len(chunk)
            top = label + str(size)
            done = top + "done"
            lines.extend(below(size, done))
            lines.append(top + ":")
            update = [step(r, -size if rev else size) for r in (d, s)]
            if rev:
                lines.extend(update)
            for offset in (reversed(chunk) if rev else chunk):
                body = found[goal, width, offset]
                lines.extend(body)
                fragments.append(b"".join(enc[stmt] for stmt in body))
            if not rev:
                lines.extend(update)
            lines.append(step(n, -size))
            if idx == 2:
                lines.append(f"bgeu {n}, {k}, {top}")
            else:
                lines.extend([f"cmp {n}, {size}", ("jae " if x86 else "b.hs ") + top])
            lines.append(done + ":")
        lines.append("jalr x0, x1, 0" if idx == 2 else "ret")
    return lines, fragments


def generate(check):
    orders = schedule()
    print("/* Generated by tools/function_maps.py. Target, operation, disjoint, size. */")
    with tempfile.TemporaryDirectory(dir="build") as tmp:
        src = Path(tmp) / "program.fi"
        out = Path(tmp) / "code"
        for i, arch in enumerate(ARCH):
            found, enc = bodies(i)
            for j, goal in enumerate(OPS):
                for disjoint in (0, 1):
                    for small in (0, 1):
                        lines, parts = layout(i, goal, disjoint, small, orders, found, enc)
                        src.write_text(f'include "../../lib/{arch}.fi"\n' + "\n".join(lines) + "\n")
                        subprocess.run(["build/fiat", src, out], check=True)
                        data = out.read_bytes()
                        pos = 0
                        for part in parts:
                            pos = data.index(part, pos) + len(part)
                        if check:
                            expr = "s" if not j else "d " + "&|^"[j - 1] + " s"
                            src.write_text(
                                "meaning probe(d:bytes,s:bytes,n:u64)->bytes\nmap d = "
                                + expr
                                + (" disjoint" if disjoint else "")
                                + "\nend\n"
                            )
                            raw = subprocess.check_output(
                                [
                                    "build/fiatm",
                                    "synth",
                                    "--target",
                                    arch if i < 2 else "rv64im",
                                    src,
                                    "--rank",
                                    "size" if small else "speed",
                                ],
                                text=True,
                            )
                            if bytes.fromhex(raw) != data:
                                raise ValueError(lines)
                        print(f"[{i}][{j}][{disjoint}][{small}] = {{{len(data)},")
                        for start in range(0, len(data), 24):
                            print(
                                '  "'
                                + "".join(f"\\x{x:02x}" for x in data[start : start + 24])
                                + '"'
                            )
                        print("},")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check-emission", action="store_true")
    generate(parser.parse_args().check_emission)
