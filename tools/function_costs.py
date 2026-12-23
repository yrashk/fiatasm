"""Find short unary covers by observation, then discharge their value obligations in Z3."""

import re
from pathlib import Path

import means
from function_folds import encode, equivalent, run


def cost(lib, stmt):
    rule = lib.find(stmt)[0].rule
    line = int(rule.where.rsplit(":", 1)[1])
    note = Path(rule.file).read_text().splitlines()[line - 2]
    m = re.fullmatch(r"@cost (\d+)(?: uops=(\d+))?", note)
    if not m:
        raise ValueError((stmt, note))
    return int(m[1]), int(m[2] or 1)


def preferences(arch, costs, best, indexed):
    """Pack two bits per objective, once for each allocation and path class."""
    print(f"    0x{sum(1<<n for n in best):x}ULL,")
    print("    {")
    for n, ((lat, work, op, *rest), _) in sorted(best.items()):
        row = []
        for tied in [False, True]:
            x86 = arch == "x64"
            copies = int(x86 and not tied)
            ml, mu = costs[7]
            base = (
                costs[2][0] + copies * ml,
                costs[2][1] + (1 if not x86 else copies * mu),
                4 + 3 * copies if x86 else 8,
            )
            if x86 and tied and op >= 0:
                copies = 2
            chain = (
                lat + copies * ml,
                work + copies * mu,
                4 + 3 * copies + ((3 if x86 else 4) if op >= 0 else 0),
            )
            candidates = [base, chain]
            if n in indexed and not tied:
                candidates.append((*indexed[n], 5))

            def rank(idx):
                latency, uops, size = candidates[idx]
                # Critical, size, balanced critical, latency, throughput,
                # independent (path hidden), balanced independent.
                values = [
                    4 * latency,
                    size,
                    8 * latency + size,
                    latency,
                    uops,
                    uops,
                    2 * uops + size,
                ]
                return [(v, size, uops, latency, idx) for v in values]

            choices = [min(opts)[-1] for opts in zip(*map(rank, range(len(candidates))))]
            row.append(sum(choice << (2 * k) for k, choice in enumerate(choices)))
        print(f"      [{n}] = {{0x{row[0]:x},0x{row[1]:x}}},")
    print("    },")


def generate(arch):
    lib = means.Lib(f"lib/{arch}.fi")
    x86 = arch == "x64"
    arm = arch == "a64"
    d, a = ("rax", "rdx") if x86 else ("x10", "x11")
    src = 2 if x86 else 11
    dst = 0 if x86 else 10
    # Use the already discovered ALU layouts. The second step can read
    # either the intermediate or the original input.
    rows = re.findall(r"}, /\* (.*?) \*/", Path("tools/fm/function_patterns.h").read_text())
    if len(rows) != 18:
        raise ValueError("expected six learned ALU statements per target")
    start = ["x64", "a64", "rv64"].index(arch) * 6
    alu = rows[start : start + 6]
    mov = "mov rax, rdx" if x86 else "mov x10, x11" if arm else "addi x10, x11, 0"
    sh = "shl rax, " if x86 else ("lsl" if arm else "slli") + " x10, x11, "
    costs = [cost(lib, s) for s in alu + [sh + "1", mov]]
    if x86:
        if cost(lib, "imul rax, rax, 7") != costs[2]:
            raise ValueError("immediate multiply needs a separate weight")
    print("  {")
    print("    {" + ", ".join("{%d,%d}" % p for p in costs) + "},")
    print("    {")
    seeds = [(0, k, sh + str(k)) for k in range(1, 7)]
    if arm:
        seeds += [(1, k, f"add x10, x11, x11, lsl {k}") for k in range(7)]
    # No formula for a multiplier is supplied. Bucket by evaluation of
    # candidate programs and target operations on the same inputs.
    samples = [1, 13, 0xFEDCBA9876543210]
    index = {tuple((x * k) & means.M for x in samples): k for k in range(2, 64)}
    trials = []
    for kind, k, seed in seeds:
        for op in [-1, 0, 1, 3, 4, 5]:
            seq = ([mov] if x86 else []) + [seed]
            if op >= 0:
                seq.append(alu[op].split()[0] + " " + (f"{d}, {a}" if x86 else f"{d}, {d}, {a}"))
            trials.append((kind, k, op, seq))
    enc = encode(arch, sorted({s for *_, seq in trials for s in seq}))
    # Gate the emitter's existing shift and shifted-register layouts on
    # independent operand bits, ties and high registers.
    probes = {}
    if x86:
        regs = "rax rcx rdx rbx rsp rbp rsi rdi r8 r9 r10 r11 r12 r13 r14 r15".split()
        for _, k, _ in seeds:
            for r, name in enumerate(regs):
                probes[f"shl {name}, {k}"] = bytes([0x48 | r >> 3, 0xC1, 0xE0 | (r & 7), k])
    else:
        for kind, k, stmt in seeds:
            for rd in (1, 2, 4, 8, 16, 30):
                for rs in (1, 2, 4, 8, 16, 30):
                    text = stmt.replace("x10", f"x{rd}").replace("x11", f"x{rs}")
                    if kind:
                        base = int.from_bytes(enc[stmt], "little") & ~0x1F03FF
                        bits = base | rd | rs << 5 | rs << 16
                    elif arm:
                        bits = 0xD3400000 | (64 - k) << 16 | (63 - k) << 10 | rs << 5 | rd
                    else:
                        bits = 0x1013 | k << 20 | rs << 15 | rd << 7
                    probes[text] = bits.to_bytes(4, "little")
    if encode(arch, probes) != probes:
        raise ValueError(f"{arch} operand layout changed")
    matches = []
    for kind, k, op, seq in trials:
        ir = [lib.bind(*lib.find(s)) for s in seq]
        obs = []
        for x in samples:
            vm = means.Machine(lib)
            vm.R["reg"][src] = x
            for stmt, body in zip(seq, ir):
                vm.run(body, 0, len(enc[stmt]))
            obs.append(vm.R["reg"][dst])
        n = index.get(tuple(obs))
        if n is None:
            continue
        st = means.Smt(lib)
        for s in seq:
            size = len(enc[s])
            [(cond, st, pc, trap)] = run(lib, s, st, size)
            flags = {"cf", "pf", "af", "zf", "sf", "of"} if x86 else set()
            if (
                cond
                or st.undef_when
                or trap
                or pc != size
                or st.mem != "init_mem"
                or set(st.scalars) - flags
                or any(
                    key != ("reg", dst) and val != f"init_r{key[1]}" for key, val in st.regs.items()
                )
            ):
                raise ValueError(s)
        term = st.term(st.get("reg", dst))
        goal = f"(bvmul init_r{src} {means.bv(n)})"
        lat, uops = cost(lib, seq[int(x86)])
        if op >= 0:
            lat += costs[op][0]
            uops += costs[op][1]
        # Base bits for a register-parameterized three-address seed.
        bits = 0
        if kind:
            bits = int.from_bytes(enc[seq[0]], "little")
            if bits & 0x1F03FF != dst | src << 5 | src << 16:
                raise ValueError(seq)
            bits &= ~0x1F03FF
        matches.append(((term, goal), n, (lat, uops, op, kind, k, bits), seq))
    best = {}
    for ok, (_, n, entry, seq) in zip(equivalent([m[0] for m in matches]), matches):
        if ok and (n not in best or entry < best[n][0]):
            best[n] = entry, seq
    for n, ((lat, uops, op, kind, k, bits), seq) in sorted(best.items()):
        print(f"      [{n}] = {{{lat},{uops},{k},{op+1},0x{bits:x}u}}, /* {'; '.join(seq)} */")
    print("    },")
    indexed = {}
    if x86:
        # Search the legal SIB family with both indices bound to the input.
        # Verify all usable register encodings, including r12 as index.
        def lea(d, a, k, displacement=0):
            return f"lea {regs[d]}, [{regs[a]} + {regs[a]} * {k} + {displacement}]"

        fields = [(d, a, k) for d in range(16) for a in range(16) if a != 4 for k in (1, 2, 4, 8)]
        raw = encode(arch, [lea(*f) for f in fields])
        print("    {")
        for k in (1, 2, 4, 8):
            stmt = lea(dst, src, k)
            base = int.from_bytes(raw[lea(0, 0, k)], "little")
            for d, a, scale in fields:
                if scale == k:
                    v = (
                        base
                        | ((d >> 3) << 2)
                        | ((a >> 3) * 3)
                        | ((d & 7) << 19)
                        | ((a & 7) * 9 << 24)
                    )
                    if v.to_bytes(5, "little") != raw[lea(d, a, k)]:
                        raise ValueError(lea(d, a, k))
            vm = means.Machine(lib)
            vm.R["reg"][src] = 1
            vm.run(lib.bind(*lib.find(stmt)), 0, 5)
            n = vm.R["reg"][dst]
            # A multiply cover may absorb a following add. Check each
            # nonnegative disp8 field and value against the real meaning.
            forms = [lea(dst, src, k, bias) for bias in range(128)]
            encodings = encode(arch, forms)
            checks = []
            for bias, form in enumerate(forms):
                if encodings.get(form) != raw[stmt][:4] + bytes([bias]):
                    raise ValueError(form)
                [(cond, st, pc, trap)] = run(lib, form, size=5)
                if cond or pc != 5 or trap or st.mem != "init_mem" or st.scalars or st.undef_when:
                    raise ValueError(form)
                if any(
                    key != ("reg", dst) and val != f"init_r{key[1]}" for key, val in st.regs.items()
                ):
                    raise ValueError(form)
                term = st.term(st.get("reg", dst))
                goal = f"(bvadd (bvmul init_r{src} {means.bv(n)}) {means.bv(bias)})"
                checks.append((term, goal))
            if not all(equivalent(checks)):
                raise ValueError(f"unverified displacement family for {stmt}")
            if n in best:
                lat, uops = indexed[n] = cost(lib, stmt)
                print(f"      [{n}] = {{{lat},{uops},0,0,0x{base:x}u}}, /* {stmt} */")
        print("    },")
    else:
        print("    {{0}},")
    preferences(arch, costs, best, indexed)
    print("  },")


if __name__ == "__main__":
    print("/* Generated by tools/function_costs.py. */")
    for arch in ("x64", "a64", "rv64"):
        generate(arch)
