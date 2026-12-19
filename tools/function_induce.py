"""Induce small instruction covers and conditional recurrence rules offline."""

import operator
from collections import defaultdict
import means
from function_costs import cost
from function_folds import encode, equivalent, run

MASK = (1 << 64) - 1
OPS = {
    "ADD": ("add", operator.add, "+"),
    "SUB": ("sub", operator.sub, "-"),
    "MUL": ("mul", operator.mul, "*"),
    "AND": ("and", operator.and_, "&"),
    "OR": ("or", operator.or_, "|"),
    "XOR": ("xor", operator.xor, "^"),
    "SHL": ("shl", operator.lshift, "<<"),
    "SHR": ("lshr", operator.rshift, ">>"),
}
BASIC = list(OPS)[:6]
X, K, J = "init_r20", "init_r21", "init_r22"
SAMPLES = [(3, 5, 7), (0, 19, 11), (MASK, 21, 3), (0x934627019, 9, 17), (17, 0, 1), (12, 6, 12)]
# Component syntax and register pools. Source operators and operand
# substitutions are deliberately absent from this inventory.
FORMS = {
    "x64": ["lea D,[S + I]"]
    + [f"lea D,[S + S * {s} + I]" for s in (1, 2, 4, 8)]
    + [f"mov D,S;{op} D,I" for op in ("and", "or", "xor")],
    "a64": ["add D,S,I", "sub D,S,I"],
    "rv64": [f"{op} D,S,I" for op in ("addi", "andi", "ori", "xori")],
}
NAMES = ["rax", "rcx", "rdx", "rbx", "rsp", "rbp", "rsi", "rdi", "r8", "r9", "r10", "r11"]


def op(name, a, b):
    tag, fn, _ = OPS[name]
    if isinstance(a, str):
        return f"(bv{tag} {a} {b})"
    return fn(a, b) & MASK


def spelling(arch, form, s, d, v):
    def reg(n):
        return NAMES[n] if arch == "x64" else f"x{n}"

    return form.replace("D", reg(d)).replace("S", reg(s)).replace("I", f"({v})").split(";")


def shape(lib, lines, enc, s, d):
    state = means.Smt(lib)
    for line in lines:
        size = len(enc[line])
        [(cond, state, pc, trap)] = run(lib, line, state, size)
        if (
            cond
            or pc != size
            or trap
            or state.undef_when
            or state.mem != "init_mem"
            or set(state.scalars) - {"cf", "pf", "af", "zf", "sf", "of"}
            or any(
                key != ("reg", d) and val != f"init_r{key[1]}" for key, val in state.regs.items()
            )
        ):
            raise ValueError(line)
    return state.term(state.get("reg", d)).replace(f"init_r{s}", X)


def learn(arch, lib, form):
    # Find a contiguous immediate field by changing the operand. Admit
    # only widths whose boundary encodings stay in the same short form.
    pools = {
        "x64": ([7, 6], [2, 1, 8, 9, 11]),
        "a64": ([0, 1], range(2, 7)),
        "rv64": ([10, 11], range(12, 17)),
    }
    src, dst = pools[arch]
    probes = sorted(
        {0, 1, 37, 53, 341, 347, -1}
        | {
            sign * (1 << k) + delta
            for k in (7, 11, 12, 31)
            for sign in (-1, 1)
            for delta in (-1, 0, 1)
        }
        | {sign * (1 << k) for k in range(31) for sign in (-1, 1)}
    )

    def lines(s, d, v):
        return spelling(arch, form, s, d, v)

    s, d = src[0], dst[0]
    enc = encode(arch, dict.fromkeys(line for v in probes for line in lines(s, d, v)))

    def raw(v):
        seq = lines(s, d, v)
        return b"".join(enc.get(l, b"") for l in seq) if all(l in enc for l in seq) else b""

    length = len(raw(1))
    inside = [v for v in probes if len(raw(v)) == length]
    lo, hi = min(inside), max(inside)
    if len(raw(341)) == length + 3 and all(
        len(raw(i)) == length + 3 for i in (-129, -(1 << 31), (1 << 31) - 1)
    ):
        lo, hi = -(1 << 31), (1 << 31) - 1
    if (lo, hi) not in [(-2048, 2047), (0, 4095), (-(1 << 31), (1 << 31) - 1)]:
        raise ValueError((form, lo, hi))
    width = (hi - lo).bit_length()
    # x64 has a second displacement length. Trim the probe domain to
    # the actual single-operation range, excluding macro expansion.
    dual = width == 32
    seq = lines(s, d, 37)
    weight = tuple(map(sum, zip(*(cost(lib, l) for l in seq))))
    samples = [v for v in probes if lo <= v <= hi]
    all_lines = {(a, b, v): lines(a, b, v) for a in src for b in dst for v in samples}
    codes = encode(arch, dict.fromkeys(line for seq in all_lines.values() for line in seq))
    mask = (1 << width) - 1

    def bits(a, b, v):
        blob = b"".join(codes[l] for l in all_lines[a, b, v])
        return int.from_bytes(blob, "little"), len(blob)

    delta = bits(s, d, 1)[0] ^ bits(s, d, 0)[0]
    if delta.bit_count() != 1:
        raise ValueError(form)
    shift = delta.bit_length() - 1
    if dual and shift != 8 * (length - 1):
        raise ValueError(form)
    bases = []
    meaning = None
    for a in src:
        for b in dst:
            pair = []
            for seed, other in [(37, 53), (341, 347)]:
                blob, n = bits(a, b, seed)
                base = blob ^ (seed << shift)
                pair.append(base)
                ast = shape(lib, all_lines[a, b, seed], codes, a, b).replace(means.bv(seed), K)
                if meaning is None:
                    meaning = ast
                if ast != meaning or shape(
                    lib, all_lines[a, b, other], codes, a, b
                ) != meaning.replace(K, means.bv(other)):
                    raise ValueError(form)
            for v in samples:
                wide = dual and not -128 <= v < 128
                field = (v & (mask if wide or not dual else 255)) << shift
                if bits(a, b, v) != (pair[int(wide)] | field, length + 3 * wide):
                    raise ValueError((form, v))
            bases.append(pair)
    return meaning, weight, (lo, hi, width, length, shift, bases)


def compute(expr, x, k):
    # The bound, side-effect-checked meaning supplies the sample evaluator.
    words = iter(expr.replace("(", " ( ").replace(")", " ) ").split())
    tags = {"bv" + v[0]: key for key, v in OPS.items()}

    def visit():
        word = next(words)
        if word == X:
            return x
        if word == K:
            return k
        if word.startswith("#x"):
            return int(word[2:], 16)
        if word != "(":
            raise ValueError(word)
        name = tags[next(words)]
        value = op(name, visit(), visit())
        if next(words) != ")":
            raise ValueError(expr)
        return value

    return visit()


def bindings():
    yield "k", lambda k, j: k
    yield "0-k", lambda k, j: op("SUB", means.bv(0) if isinstance(k, str) else 0, k)
    for name in BASIC:
        for a, b in [(0, 1), (1, 0)]:
            yield "kj"[a] + OPS[name][2] + "kj"[b], lambda k, j, n=name, a=a, b=b: op(
                n, (k, j)[a], (k, j)[b]
            )


def covers(arch, lib):
    learned = [learn(arch, lib, f) for f in FORMS[arch]]
    # Index target semantics by observations, with immediate bindings
    # evaluated modulo 2^64. Reject every collision lacking an SMT proof.
    index = defaultdict(list)
    for idx, (expr, price, layout) in enumerate(learned):
        for c, bind in bindings():
            sig = tuple(compute(expr, x, bind(k, j)) for x, k, j in SAMPLES)
            index[sig].append((price, idx, c, expr.replace(K, bind(K, J))))
    records = []

    def try_source(first, second, fixed, fn):
        sig = tuple(fn(*row) for row in SAMPLES)
        for price, idx, c, goal in sorted(index[sig]):
            if ("j" in c) != bool(second and fixed is None):
                continue
            records.append(((first, second, fixed), idx, c, (fn(X, K, J), goal)))

    for first in OPS:
        try_source(first, None, None, lambda x, k, j: op(first, x, k))
        for second in OPS:
            try_source(first, second, None, lambda x, k, j: op(second, op(first, x, k), j))
            for fixed in range(1, 10):
                # Specialize one operand, leaving the other late-bound.
                try_source(
                    first,
                    second,
                    fixed,
                    lambda x, k, j: op(
                        second, op(first, x, means.bv(fixed) if isinstance(x, str) else fixed), k
                    ),
                )
    answers = equivalent([row[-1] for row in records])
    seen = set()
    for (pattern, idx, c, _), ok in zip(records, answers):
        if not ok or (pattern, idx) in seen:
            continue
        seen.add((pattern, idx))
        yield pattern, idx, c, learned[idx]


def emit_covers():
    print("/* Generated by tools/function_induce.py. */")
    groups = defaultdict(list)
    print("static const Induced encodings[] = {")
    count = 0
    for arch, t in zip(FORMS, ("MX", "MA", "MR")):
        lib = means.Lib("lib/" + arch + ".fi")
        indexes = {}
        for (a, b, fixed), idx, c, (expr, price, layout) in covers(arch, lib):
            lo, hi, width, length, shift, bases = layout
            if idx not in indexes:
                indexes[idx] = count
                count += 1
                print(f"  /* {arch} {FORMS[arch][idx]} */")
                print(f"  {{{width},{length},{shift},{{")
                for small, large in bases:
                    print(f"    {{0x{small:x}ULL,0x{large:x}ULL}},")
                print("  }},")
            groups[t, a, b].append((price, length, indexes[idx], fixed, c, lo, hi))
    print("};")
    print("static inline int induced_match(int t,int a,int b,uint64_t k,uint64_t j,uint64_t *imm){")
    print("  switch ((t<<10)|(a<<5)|b) {")
    for (t, a, b), rules in groups.items():
        print(f"  case ({t}<<10)|(M_{a}<<5)|" + ("M_" + b if b else "M_COPY") + ":")
        for _, _, idx, fixed, c, lo, hi in sorted(rules):
            guard = ""
            if fixed is not None:
                guard = f"k=={fixed} && "
                c = c.replace("k", "j")
            print(f"    if ({guard}({c})+{abs(lo)}ULL<={hi-lo}ULL) {{ *imm={c}; return {idx}; }}")
        print("    break;")
    print("  }\n  return -1;\n}")


def recurrence():
    # Enumerate predicate/update pairs on a tied input. Find shorter
    # representatives of two applications under arbitrary literals.
    predicates = {
        "EQ": "=",
        "NE": "distinct",
        "LT": "bvult",
        "LE": "bvule",
        "GT": "bvugt",
        "GE": "bvuge",
    }
    cases = []
    tests = []
    for p, rel in predicates.items():
        for u in (key for key in OPS if key != "MUL"):
            for flip in range(2):

                def step(x):
                    cond = f"({rel} {x} {K})"
                    if flip:
                        cond = f"(not {cond})"
                    return f"(ite {cond} {op(u,x,J)} {x})"

                once = step(X)
                twice = step(once)
                cases.append((p, u, flip))

                # Concrete refutations keep nonlinear false candidates
                # out of the universal check. Both result classes still
                # require an UNSAT answer before entering the table.
                def concrete(x, k, j):
                    truth = {
                        "EQ": x == k,
                        "NE": x != k,
                        "LT": x < k,
                        "LE": x <= k,
                        "GT": x > k,
                        "GE": x >= k,
                    }
                    return op(u, x, j) if truth[p] != flip else x

                for bound, target in enumerate((X, once)):

                    def refutes(x, k, j):
                        t = concrete(x, k, j)
                        return concrete(t, k, j) != (t if bound else x)

                    tests.append(
                        None
                        if any(
                            refutes(x, k, j)
                            for k in (0, 1, 3, 37, 127, 1024)
                            for x in (0, 1, 3, 9, 64, 127, 901, MASK, k)
                            for j in (1, 2, 5, 13, 31, 63)
                        )
                        else (twice, target)
                    )
    proofs = iter(equivalent([test for test in tests if test]))
    answers = iter([next(proofs) if test else False for test in tests])
    print("static const Byte iteration[6][M_SHR+1][2] = {")
    for p, u, flip in cases:
        same, stable = next(answers), next(answers)
        if same or stable:
            print(f"  [M_{p}-M_EQ][M_{u}][{flip}] = {1 if same else 2},")
    print("};")


if __name__ == "__main__":
    emit_covers()
    recurrence()
