"""Learn fixed-base memory operands and post-increments from Fiat meanings."""

import subprocess
import means
from function_folds import encode, run, equivalent

X = "rax rcx rdx rbx rsp rbp rsi rdi r8 r9 r10 r11 r12 r13 r14 r15".split()


def discover(arch, base):
    lib = means.Lib(f"lib/{arch}.fi")
    b = f"init_r{base}"

    def reg(r, kind="reg"):
        return X[r] if arch == "x64" else ("w" if kind == "wreg" else "x") + str(r)

    forms = {}
    for rule in lib.rules:
        if not rule.meaning or len(rule.pat) != 8:
            continue
        types = [v[2] for v in rule.pat if v[0] == "cap"]
        if len(types) != 3 or types.count(None) != 1:
            continue
        first = rule.pat[1][0] == "cap"
        kind = types[0 if first else 2]
        if kind not in ("reg", "wreg"):
            continue
        for off in (0, 1, 4, 8, 16, 24):
            addr = f"[{reg(base)} + {off}]"
            template = rule.head + " " + ("{}, " + addr if first else addr + ", {}")
            s = template.format(reg(1, kind))
            if lib.find(s):
                forms[s] = (template, kind, off)
    tests = []
    for s, raw in encode(arch, forms).items():
        template, kind, off = forms[s]
        ir = lib.bind(*lib.find(s))
        if any(x[0] not in ("wreg", "store", "wtmp") for x in ir):
            continue
        paths = run(lib, s, size=len(raw))
        if len(paths) != 1:
            continue
        p, st, pc, t = paths[0]
        if (
            p
            or t
            or pc != len(raw)
            or st.scalars
            or st.undef_when
            or set(st.regs) - {("reg", 1), ("reg", base)}
        ):
            continue
        data = st.term(st.get("reg", 1))
        ptr = st.term(st.get("reg", base))
        store = st.mem != "init_mem"
        w = st.mem.count("(store ") if store else data.count("(select ")
        if w not in (1, 4, 8):
            continue
        for post in (False, True):
            if (post and off != w) or (not post and off % 8):
                continue
            ref = means.Smt(lib)
            addr = b if post else f"(bvadd {b} {means.bv(off)})"
            want = f"(bvadd {b} {means.bv(w)})" if post else b
            if store:
                ref.store(w, addr, "init_r1")
                result = "init_r1"
            else:
                result = ref.call("load", [w, addr])
            query = f"(or (distinct {ptr} {want}) (distinct {data} {result}) (distinct {st.mem} {ref.mem}))"
            tests.append(((int(store), w, 4 if post else off // 8), s, query))
    text = ["(set-logic QF_ABV)", "(declare-const init_mem (Array (_ BitVec 64) (_ BitVec 8)))"]
    text += [f"(declare-const init_r{i} (_ BitVec 64))" for i in (base, 1)]
    text += [f"(push) (assert {q}) (check-sat) (pop)" for _, _, q in tests]
    answers = subprocess.check_output(["z3", "-in"], input="\n".join(text), text=True).splitlines()
    chosen = {}
    for (key, s, _), answer in zip(tests, answers, strict=True):
        if answer == "unsat":
            chosen.setdefault(key, s)
    # Probe every allowed data register against the compact field layout.
    regs = [i for i in range(16 if arch != "rv64" else 32) if i != base and (arch != "rv64" or i)]

    def inst(s, r):
        form, kind, _ = forms[s]
        return form.format(reg(r, kind))

    enc = encode(arch, [inst(s, r) for s in chosen.values() for r in regs])
    print("  { /* " + arch + " */")
    for store in (0, 1):
        for w in (1, 4, 8):
            print("    {")
            for slot in range(5):
                s = chosen.get((store, w, slot))
                if not s:
                    if slot != 4:
                        raise ValueError((arch, store, w, slot, chosen))
                    print("      {0,0,0,0},")
                    continue
                sample = enc[inst(s, 1)]
                shift = (
                    (len(sample) - 2) * 8 + 3
                    if arch == "x64"
                    else (0 if arch == "a64" else 20 if store else 7)
                )
                zero = int.from_bytes(sample, "little") ^ (1 << shift)
                for r in regs:
                    v = (
                        zero | ((r & 7) << shift) | ((r >> 3) << 2)
                        if arch == "x64"
                        else zero | (r << shift)
                    )
                    if enc[inst(s, r)] != v.to_bytes(len(sample), "little"):
                        raise ValueError((inst(s, r), sample, enc[inst(s, r)]))
                print(
                    f"      {{0x{zero:x}ULL,{len(sample)},{shift},{int(arch=='x64')}}}, /* {s} */"
                )
            print("    },")
    print("  },")


def verify_cursor():
    # Discharging these local obligations does not prove CFG matching or allocation.
    checks = []
    for step in (8, 16):
        p, n = "init_r0", "init_r1"
        for off in range(0, 32, step):
            checks.append((f"(bvadd init_r0 {means.bv(off)})", p))
            checks.append(
                (f"(=> (bvuge init_r1 {means.bv(32)}) (bvuge {n} {means.bv(step)}))", "true")
            )
            n = f"(bvsub {n} {means.bv(step)})"
            p = f"(bvadd {p} {means.bv(step)})"
        checks.extend(
            [(p, f"(bvadd init_r0 {means.bv(32)})"), (n, f"(bvsub init_r1 {means.bv(32)})")]
        )
    checks.append(("(not (bvult init_r0 init_r1))", "(bvuge init_r0 init_r1)"))
    checks.append((f"(distinct init_r0 {means.bv(0)})", f"(bvuge init_r0 {means.bv(1)})"))
    if not all(equivalent(checks)):
        raise ValueError("cursor rewrite failed")


if __name__ == "__main__":
    verify_cursor()
    print("/* Generated by tools/function_memory.py. */")
    print("static const Memory memory_forms[3][6][5] = {")
    for a, b in [("x64", 7), ("a64", 0), ("rv64", 10)]:
        discover(a, b)
    print("};")
