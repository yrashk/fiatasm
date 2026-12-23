"""Find x86 register overwrites and measure dependencies on their old value."""

import argparse
import random
import statistics
import subprocess
import tempfile
from pathlib import Path

import z3
from function_costs import cost
from function_folds import encode, run
from llvm_regions import means

dst, src, other = z3.BitVecs("d s other", 64)
decl = {"init_r0": dst, "init_r1": src}


def prove(prop):
    solver = z3.SolverFor("QF_BV")
    solver.set(rlimit=500000)
    solver.add(z3.Not(prop))
    return solver.check() == z3.unsat


def independent(lib, stmt):
    """Allow dead arithmetic flags. Restrict the input domain to nonzero low word."""
    try:
        paths = run(lib, stmt)
    except KeyError:
        return False
    guards = []
    for guard, st, pc, trap in paths:
        if (trap or pc != 4 or st.mem != "init_mem" or st.undef_when
                or set(st.regs) != {("reg", 0), ("reg", 1)}
                or st.regs["reg", 1] != "init_r1"
                or set(st.scalars) - {"cf", "pf", "af", "zf", "sf", "of"}):
            return False
        try:
            path = z3.parse_smt2_string(f"(assert {guard or 'true'})", decls=decl)[0]
            active = z3.And(path, z3.Extract(31, 0, src) != 0)
            if prove(z3.Not(active)):
                continue
            text = st.term(st.get("reg", 0))
            value = z3.parse_smt2_string(f"(assert (= init_r0 {text}))", decls=decl)[0].arg(1)
        except z3.Z3Exception:
            return False
        guards.append(active)
        test = z3.And(z3.substitute(path, (dst, other)),
                      value == z3.substitute(value, (dst, other)))
        if not prove(z3.Implies(active, test)):
            return False
    return bool(guards) and prove(z3.Or(*guards) == (z3.Extract(31, 0, src) != 0))


def discover(lib):
    for bank, operands in (("reg", "rax, rcx"), ("reg32", "eax, ecx")):
        heads = {r.head for r in lib.rules if r.meaning and
                 [p[2] for p in r.pat if p[0] == "cap"] == [bank, bank]}
        for head in sorted(heads):
            stmt = f"{head} {operands}"
            if lib.find(stmt) and independent(lib, stmt):
                yield stmt


def measure(lib, candidates, root, trials):
    # The harness uses SysV x86-64 and runs only on machines with these extensions.
    flags = set(next(row for row in Path("/proc/cpuinfo").read_text().splitlines()
                     if row.startswith("flags")).split())
    if not {"bmi1", "popcnt", "abm", "lm"} <= flags:
        raise RuntimeError("need x86-64 with BMI1, POPCNT and LZCNT")
    enc = encode("x64", candidates + ["xor eax, eax", "mov eax, ecx"])
    if set(enc) != set(candidates + ["xor eax, eax", "mov eax, ecx"]):
        raise ValueError("missing encoding")
    # A fixed safety boundary for the native harness, independent of the SMT filter.
    allowed = {"bsf", "bsr", "popcnt", "lzcnt", "tzcnt", "blsi", "blsmsk", "blsr", "mov"}
    if any(stmt.split()[0] not in allowed for stmt in candidates):
        raise ValueError("review new native instruction first")
    prefixes = [bytes.fromhex("0f1f00"), enc["xor eax, eax"].rjust(3, b"\x90"), enc["mov eax, ecx"]]
    if {len(p) for p in prefixes} != {3}:
        raise ValueError("expected equal lengths")
    asm = [".text"]
    funcs = []
    for stmt in candidates:
        for prefix in prefixes:
            name = f"test{len(funcs)}"
            funcs.append(name)
            chain = ".byte " + ", ".join(map(str, prefix + enc[stmt]))
            asm.extend([".p2align 6", f".globl {name}", f"{name}:", "mov %rsi,%rcx",
                        "mov %rsi,%rax", ".p2align 6", "1:", ".rept 16",
                        "imul $3,%rax,%rax", "imul $5,%rax,%rax", "imul $7,%rax,%rax",
                        chain, ".endr", "dec %edi", "jne 1b", "ret"])
    asm.append('.section .note.GNU-stack,"",@progbits')
    (root / "chain.s").write_text("\n".join(asm) + "\n")
    c = """
#include <stdio.h>
#include <stdint.h>
#include <time.h>
typedef uint64_t fn(unsigned, uint64_t);
static uint64_t now(void) {
    struct timespec ts;
    clock_gettime(CLOCK_THREAD_CPUTIME_ID, &ts);
    return ts.tv_sec * 1000000000ULL + ts.tv_nsec;
}
"""
    c += "".join(f"extern fn {f};\n" for f in funcs)
    c += "fn *tests[] = {" + ",".join(funcs) + "};\n"
    c += """
int main(void) {
    unsigned i, n;
    unsigned long long x;
    while (scanf("%u%u%llu", &i, &n, &x) == 3) {
        if (i >= sizeof tests / sizeof *tests || !n || !(unsigned)x) return 2;
        uint64_t t = now();
        uint64_t y = tests[i](n,x);
        uint64_t dt = now() - t;
        printf("%llu %llu\\n", (unsigned long long)y, (unsigned long long)dt);
    }
}
"""
    (root / "chain.c").write_text(c)
    exe = root / "check"
    subprocess.run(["cc", "-O2", root / "chain.c", root / "chain.s", "-o", exe], check=True)
    rng = random.Random(224)
    jobs = []
    for t in range(-2, trials):
        if t % 2 == 0:
            order = list(range(len(candidates)))
            rng.shuffle(order)
            orders = [(k, rng.sample(range(3), 3)) for k in order]
            x = rng.getrandbits(64) or 1
            if not (x & 0xffffffff):
                x += 1
        else:
            orders = [(k, seq[::-1]) for k, seq in reversed(orders)]
        jobs.extend((t, k, j, x) for k, seq in orders for j in seq)
    n = 25000
    data = "".join(f"{3*k+j} {n} {x}\n" for t, k, j, x in jobs)
    results = subprocess.check_output([exe], input=data, text=True).splitlines()
    rows = {}
    for (t, k, j, x), line in zip(jobs, results, strict=True):
        y, ns = map(int, line.split())
        rows[t, k, j] = y, ns / (16*n)
    for k, stmt in enumerate(candidates):
        samples = []
        for t in range(-2, trials):
            answers, times = zip(*(rows[t, k, j] for j in range(3)))
            if len(set(answers)) != 1:
                raise ValueError((stmt, t, answers))
            if t >= 0:
                samples.append(times)
        a, b, c = map(statistics.median, zip(*samples))
        ratios = [min(u / v, u / w) for u, v, w in samples]
        print(stmt, cost(lib, stmt), *(f"{x:.3f}" for x in (a,b,c)),
              f"{statistics.median(ratios):.3f}", sum(r > 1.5 for r in ratios))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--trials", type=int, default=80)
    p.add_argument("--list", action="store_true")
    args = p.parse_args()
    if args.trials < 2 or args.trials % 2:
        p.error("expected complete reversed pairs")
    lib = means.Lib("lib/x64.fi")
    candidates = list(discover(lib))
    if args.list:
        print(*candidates, sep="\n")
    else:
        with tempfile.TemporaryDirectory() as tmp:
            measure(lib, candidates, Path(tmp), args.trials)
