"""Learn immediate actions and false edges from Fiat rules, offline.

Use the symbolic state from means.py and the Z3 executable. No Python solver
bindings or external target assembler are needed. All byte probes use Fiat.
"""

import operator
import re
import subprocess
import means


def encode(arch, lines):
    lines = list(lines)
    if len(lines) > 96:
        return {
            k: v
            for i in range(0, len(lines), 96)
            for k, v in encode(arch, lines[i : i + 96]).items()
        }
    data = "".join("0\t" + s + "\n" for s in lines)
    answers = (
        subprocess.check_output(["build/fiat", "--probe", f"lib/{arch}.fi"], input=data, text=True)
        .split("READY\n")[1]
        .splitlines()
    )
    return {
        s: bytes.fromhex(r.split()[1])
        for s, r in zip(lines, answers, strict=True)
        if r.startswith("OK ")
    }


def equivalent(tests):
    # Each check asks whether the proposed rewrite has a counterexample.
    text = ["(set-logic QF_BV)"] + [f"(declare-const init_r{i} (_ BitVec 64))" for i in range(32)]
    for a, b in tests:
        text.extend(["(push)", f"(assert (distinct {a} {b}))", "(check-sat)", "(pop)"])
    out = subprocess.check_output(
        ["z3", "-in"], input="\n".join(text) + "\n", text=True
    ).splitlines()
    if len(out) != len(tests) or not set(out) <= {"sat", "unsat"}:
        raise ValueError(out[:4])
    return [x == "unsat" for x in out]


def run(lib, stmt, state=None, size=4):
    return (state or means.Smt(lib)).run(lib.bind(*lib.find(stmt)), 0, size)


def immediate(arch, lib, d, a):
    x86 = arch == "x64"
    dst, src = ("rax", "rax") if x86 else (f"x{d}", f"x{a}")
    candidates = {}
    # Index meanings by samples. Only symbolic verification authorizes a fold.
    observations = {}
    functions = dict(
        bvadd=operator.add,
        bvsub=operator.sub,
        bvmul=operator.mul,
        bvand=operator.and_,
        bvor=operator.or_,
        bvxor=operator.xor,
    )
    samples = (0, 2)
    for k in range(1, 64):
        for fun, operation in functions.items():
            obs = tuple(operation(x, k) % (1 << 64) for x in samples)
            observations.setdefault(obs, []).append((fun, k))
    for op in "+-*&|^":
        # Use a seed to choose legal instruction families. Vary the encoded
        # operand independently of the requested value (e.g. a field width).
        spec = f"{dst} = {src} {op} 7"
        result = subprocess.run(
            ["build/fiatm", "synth", f"lib/{arch}.fi", spec, "--max", "1"],
            text=True,
            capture_output=True,
        )
        if result.returncode:
            if "no sequence found" in result.stderr:
                continue
            raise ValueError(result.stderr)
        asm = result.stdout.strip()
        if not re.search(r"-?\d+$", asm):
            continue
        for n in (*range(-63, 0), *range(1, 64), 0):
            if n == 0 and x86:
                continue
            s = re.sub(r"-?\d+$", str(n), asm)
            candidates[s] = None
    encoded = encode(arch, candidates)
    matches = []
    flags = {"cf", "of", "af", "sf", "zf", "pf"} if x86 else set()
    for stmt, raw in encoded.items():
        if len(raw) != 4 or not lib.find(stmt):
            continue
        ir = lib.bind(*lib.find(stmt))
        paths = means.Smt(lib).run(ir, 0, 4)
        if len(paths) != 1:
            continue
        cond, st, pc, trap = paths[0]
        if (
            cond
            or pc != 4
            or trap
            or st.undef_when
            or st.mem != "init_mem"
            or set(st.scalars) - flags
        ):
            continue
        if any(
            key != ("reg", d) and (key != ("reg", a) or val != f"init_r{a}")
            for key, val in st.regs.items()
        ):
            continue
        # Infer the source constant by observing the instruction on two inputs.
        obs = []
        for x in samples:
            vm = means.Machine(lib)
            vm.R["reg"][a] = x
            vm.run(ir, 0, 4)
            obs.append(vm.R["reg"][d])
        for fun, k in observations.get(tuple(obs), []):
            matches.append(
                (fun, k, stmt, st.term(st.get("reg", d)), f"({fun} init_r{a} {means.bv(k)})")
            )
    actions = {}
    checks = equivalent([(m[-2], m[-1]) for m in matches])
    for (fun, k, stmt, _, _), ok in zip(matches, checks, strict=True):
        if ok:
            actions.setdefault((fun, k), stmt)
    # The R11 register fields must still fit. Probe each independent
    # bit and a tied pair, then strip the source and destination fields.
    result = {}
    ties = {}
    if x86:
        # Derive the bits repeated for a destructive operand, including
        # forms where one operand is encoded twice (e.g. imul).
        names = {1: "rcx", 2: "rdx", 7: "rdi", 8: "r8", 11: "r11"}
        variants = {(s, i): s.replace("rax", r) for s in actions.values() for i, r in names.items()}
        raw = encode(arch, variants.values())
        for (fun, k), s in actions.items():
            base = int.from_bytes(encoded[s], "little")

            def delta(i):
                return int.from_bytes(raw[variants[s, i]], "little") ^ base

            lo, hi = ties.setdefault(fun, (delta(1), delta(8)))
            for i in names:
                if delta(i) != ((i & 7) * lo | (i >> 3) * hi):
                    raise ValueError(s)
    else:
        ds, ss = (0, 5) if arch == "a64" else (7, 15)
        probes = {}
        for stmt in actions.values():
            base = int.from_bytes(encoded[stmt], "little") ^ ((d << ds) | (a << ss))
            for i, j in [(1, 1), (2, 16), (4, 8), (8, 4), (16, 2), (30, 30)]:
                # AArch64 synthesis may choose a zero-extending W write.
                # Keep its width when changing the physical register.
                line = re.sub(
                    r"\b([xw])(\d+)\b", lambda m: f"{m[1]}{i if int(m[2])==d else j}", stmt
                )
                probes[line] = (base | (i << ds) | (j << ss)).to_bytes(4, "little")
        if encode(arch, probes) != probes:
            raise ValueError("register layout changed")
    for key, stmt in actions.items():
        bits = int.from_bytes(encoded[stmt], "little")
        if not x86:
            bits ^= (d << ds) | (a << ss)
        result[key] = bits
    print("  {")
    for fun in ("bvadd", "bvsub", "bvmul", "bvand", "bvor", "bvxor"):
        pairs = [(k, result[fun, k]) for k in range(1, 64) if (fun, k) in result]
        # Compress dense runs into base + step * source constant.
        if not pairs:
            print("    {0},")
            continue
        lo, hi = ties.get(fun, (0, 0))
        start = pairs[0][1]
        step = (pairs[1][1] - start) & 0xFFFFFFFF if len(pairs) > 1 else 0
        mask = sum(1 << k for k, _ in pairs)
        if all(v == (start + step * (k - 1)) & 0xFFFFFFFF for k, v in pairs):
            print(
                f"    {{0x{mask:016x}ULL, 0x{start:08x}u, 0x{step:08x}u, NULL, 0x{lo:x}u, 0x{hi:x}u}}, /* {actions[fun,pairs[0][0]]} */"
            )
        else:
            sparse = ", ".join(f"[{k}]=0x{v:08x}u" for k, v in pairs)
            print(
                f"    {{0x{mask:016x}ULL, 0, 0, (const uint32_t[64]){{{sparse}}}, 0x{lo:x}u, 0x{hi:x}u}},"
            )
    print("  },")


def branches(arch, lib):
    # Search for a PC update implementing each *false* edge. x64 and
    # AArch64 expose the comparison through flags. RV64 can exchange inputs.
    rv = arch == "rv64"
    x86 = arch == "x64"
    a, b = (10, 11) if rv else (0, 6 if x86 else 1)
    prefix = means.Smt(lib)
    if not rv:
        [(c, prefix, pc, trap)] = run(lib, "cmp rax, rsi" if x86 else "cmp x0, x1")
        if (
            c
            or trap
            or pc != 4
            or prefix.mem != "init_mem"
            or prefix.undef_when
            or any(f != "reg" or value != f"init_r{reg}" for (f, reg), value in prefix.regs.items())
        ):
            raise ValueError("unexpected comparison effect")
    forms = {}
    for rule in lib.rules:
        if not rule.meaning:
            continue
        if [v[2] for v in rule.pat if v[0] == "cap"] != (["reg", "reg", None] if rv else [None]):
            continue
        for swap in range(2 if rv else 1):
            args = ("x11, x10, " if swap else "x10, x11, ") if rv else ""
            stmt = f"{rule.head} {args}512"
            if not lib.find(stmt):
                continue
            ir = lib.bind(*lib.find(stmt))
            if (
                len(ir) != 1
                or ir[0][0] != "if"
                or len(ir[0][2]) != 1
                or ir[0][2][0][0] != "wpc"
                or ir[0][3]
            ):
                continue
            forms[stmt] = swap
    encoded = encode(arch, forms)
    probes = []
    for stmt, raw in encoded.items():
        paths = run(lib, stmt, prefix.copy(), len(raw))
        if len(paths) != 2 or [p[2] for p in paths] != [512, len(raw)] or any(p[3] for p in paths):
            continue
        pred = paths[0][0]
        if re.search(r"init_(?!r\d)|undef_", pred):
            continue
        for i, op in enumerate(["=", "distinct", "bvult", "bvule", "bvugt", "bvuge"]):
            probes.append((i, stmt, pred, f"(not ({op} init_r{a} init_r{b}))"))
    chosen = {}
    for (i, s, _, _), ok in zip(probes, equivalent([p[2:] for p in probes]), strict=True):
        if ok:
            chosen.setdefault(i, s)
    print("  {")
    for i in range(6):
        stmt = chosen[i]
        raw = encoded[stmt]
        v = int.from_bytes(raw, "little")
        if x86:
            if len(raw) != 6 or raw[0] != 15 or raw[1] >> 4 != 8:
                raise ValueError(stmt)
            code = raw[1] & 15
        elif rv:
            if v & 127 != 0x63:
                raise ValueError(stmt)
            code = (v >> 12) & 7
        else:
            if v & 0xFF000010 != 0x54000000:
                raise ValueError(stmt)
            code = v & 15
        print(f"    {{{code}, {forms[stmt]}}}, /* {stmt} */")
    print("  },")


if __name__ == "__main__":
    libs = {t: means.Lib("lib/" + t + ".fi") for t in ["x64", "a64", "rv64"]}
    print("/* Generated by tools/function_folds.py. See docs/FUNCTIONS.md. */")
    print("static const Immediate immediate[3][6] = {")
    for t, lib in libs.items():
        immediate(t, lib, 10 if t == "rv64" else 0, 11 if t == "rv64" else 0 if t == "x64" else 1)
    print("};\nstatic const Edge false_edge[3][6] = {")
    for t, lib in libs.items():
        branches(t, lib)
    print("};")
