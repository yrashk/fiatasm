"""Mine parameterized address forms and unsigned quotient programs offline."""

import argparse
from functools import cache
import operator
import re
import subprocess
from pathlib import Path

import z3

from llvm_covers import dag, defined

WIDTHS = (8, 16, 32, 64)
MANIFEST = Path("tools/llvm_divisors.txt")
# Register form numbers in ports/common/meaning.h.
ALU = {"add": 0, "sub": 1, "mul": 2}
OPS = {
    "add": operator.add,
    "sub": operator.sub,
    "mul": operator.mul,
    "shl": operator.lshift,
    "lshr": z3.LShR,
    "udiv": z3.UDiv,
}


def prove(bad, logic="QF_BV", limit=100000):
    s = z3.SolverFor(logic)
    s.set(rlimit=limit)
    s.add(bad)
    return s.check() == z3.unsat


def meanings():
    lib = dag.means.Lib("lib/llvm.fi")
    x, y = dag.X, dag.Y
    result = {}
    for name, op in OPS.items():
        guard, expr = defined(lib, name)
        valid = y != 0 if name == "udiv" else z3.ULT(y, 64) if name in ("lshr", "shl") else True
        if not prove(z3.Or(guard != valid, z3.And(guard, expr != op(x, y)))):
            raise ValueError(name)
        result[name] = expr
    return result


def address(expr):
    # Enumerate fields of a base + scaled index + displacement operand.
    x, c = dag.X, dag.Y
    for name, op in expr.items():
        if name == "udiv":
            continue
        for scale, s in (("One", 1), ("Literal", c), ("Power", dag.val(1) << c)):
            for offset, t in (("Zero", 0), ("Literal", c), ("Negative", -c)):
                cond = z3.ULT(c, 64) if name in ("shl", "lshr") else True
                # Filter cheaply before attempting a symbolic equality.
                if any(
                    not z3.is_true(z3.simplify(dag.apply(op == s * x + t, dag.val(u), dag.val(v))))
                    for u, v in ((1, 3), (17, 5))
                ):
                    continue
                if prove(z3.And(cond, op != x * s + t)):
                    yield name, scale, offset


def first(lo, hi, predicate):
    """First satisfying parameter of a nondecreasing function, or hi."""
    while lo < hi:
        mid = (lo + hi) // 2
        if predicate(mid):
            hi = mid
        else:
            lo = mid + 1
    return lo


def search(width, divisor, meaning):
    # Lift the checked unsigned operations to nonnegative integers. With
    # w-bit inputs and parameters a double-width intermediate cannot wrap.
    limit = 1 << width

    @cache
    def target(x):
        return z3.simplify(dag.apply(meaning, dag.val(x), dag.val(divisor))).as_long()

    probes = [limit - 1, limit // 2, 1]
    for val in (1, target(limit - 1)):
        p = first(0, limit, lambda x: target(x) >= val)
        probes.extend([p - 1, p])
    # Enumerate monotone binary primitives with a parameter hole, followed
    # by a bit slice. Infer parameters solely by evaluating candidate outputs.
    for shift in range(2 * width):
        for name, op in (("add", operator.add), ("mul", operator.mul)):

            if shift >= 64 and name != "mul":
                continue  # Only multiplication has a high-half lowering.

            def run(v, k):
                return op(v, k) >> shift

            # Any match must satisfy every lower bound. Learn the smallest
            # possible parameter, then check the corresponding upper bounds.
            k = 0
            for v in probes:
                if run(v, k) < target(v):
                    k = first(k, limit, lambda n: run(v, n) >= target(v))
                if k == limit or run(v, k) != target(v):
                    break
            else:
                if not all(run(v, k) == target(v) for v in probes):
                    continue
                if shift < 64 and op(limit - 1, k) >= 1 << 64:
                    continue
                x = z3.Int("input")
                if prove(
                    z3.And(x >= 0, x < limit, x / divisor != op(x, k) / (1 << shift)), "QF_LIA"
                ):
                    return name, k, shift
    return None


def residual():
    # Search two binary operations on the original inputs and the quotient.
    x, d = dag.X, dag.Y
    lib = dag.means.Lib("lib/llvm.fi")
    guard, rem = defined(lib, "urem")
    q = defined(lib, "udiv")[1]
    for one in ("add", "sub", "mul"):
        for two in ("add", "sub", "mul"):
            trial = OPS[two](x, OPS[one](d, q))
            if prove(z3.And(guard, trial != rem)):
                return one, two
    raise ValueError("no residual")


def stream_forms(expr):
    # Find a two-register representation preserved by one translation.
    # The memory operand itself must decode the second pointer.
    x, y = dag.X, dag.Y
    step = z3.BitVec("advance", 64)
    for encode in ALU:
        delta = dag.apply(expr[encode], y, x)
        for decode in ALU:
            address = dag.apply(expr[decode], delta, x)
            moved = dag.apply(expr[decode], delta, x + step)
            if prove(z3.Or(address != y, moved != y + step, address != x + delta)):
                print(f"static constexpr unsigned streamEncode = {ALU[encode]};")
                print(f"static constexpr unsigned streamDecode = {ALU[decode]};")
                return
    raise ValueError("no synchronized address representation")


def recurrence(expr):
    # Find a state update that commutes with the byte-address map.
    # Reduce polynomial candidates in the bitvector ring before bit-blasting.
    x, step = dag.X, dag.Y
    base, stride = z3.BitVecs("base stride", 64)

    def address(i):
        return dag.apply(expr["add"], base, dag.apply(expr["mul"], stride, i))

    for name in ALU:
        goal = address(expr[name])
        for combine in ALU:
            delta = dag.apply(expr[combine], step, stride)
            for update in ALU:
                trial = dag.apply(expr[update], address(x), delta)
                diff = z3.simplify(goal - trial, som=True)
                if prove(diff != 0):
                    yield name, combine, update


def invariant(expr):
    # Look for an index operand that can become a displacement in a
    # precomputed base. Prove the result for every base and element size.
    x, y = dag.X, dag.Y
    b, s = z3.BitVecs("base stride", 64)

    def gep(base, idx):
        return dag.apply(expr["add"], base, dag.apply(expr["mul"], idx, s))

    for name in ALU:
        for side, stable in enumerate((x, y)):
            other = (y, x)[side]
            for op in ALU:
                term = dag.apply(expr[op], dag.val(0), stable)
                diff = gep(b, expr[name]) - gep(gep(b, term), other)
                if prove(z3.simplify(diff, som=True) != 0):
                    yield name, side, op


def shared_memory():
    # Byte-array laws underlying exact forwarding and disjoint bypass.
    m = z3.Array("mem", z3.BitVecSort(64), z3.BitVecSort(8))
    x, y = dag.X, dag.Y
    value = z3.BitVec("byte", 8)
    changed = z3.Store(m, x, value)
    for guard in (x == y, x != y):
        for name, source in (("Old", m[y]), ("Stored", value)):
            if prove(z3.And(guard, changed[y] != source), "QF_ABV"):
                yield name
                break
        else:
            raise ValueError("no reusable byte source")


def memory_forms(expr):
    # Compare a typed byte-array read followed by an LLVM operation to
    # each register/memory primitive, in both operand orders.
    lib = dag.means.Lib("lib/llvm.fi")
    mem = z3.Array("bytes", z3.BitVecSort(64), z3.BitVecSort(8))
    base, idx = z3.BitVecs("base idx", 64)
    read = z3.Concat(*[mem[base + j] for j in reversed(range(8))])
    primitives = [
        operator.add,
        operator.sub,
        operator.mul,
        operator.and_,
        operator.or_,
        operator.xor,
    ]
    print("static constexpr MemoryRule memoryRules[] = {")
    for name in ("add", "sub", "mul", "and", "or", "xor"):
        valid, meaning = defined(lib, name)
        if not prove(z3.Not(valid)):
            raise ValueError(name)
        for side, args in enumerate(((read, dag.X), (dag.X, read))):
            expected = dag.apply(meaning, *args)
            for k, op in enumerate(primitives):
                trial = op(dag.X, read)
                if all(
                    prove(z3.Extract(w - 1, 0, expected) != z3.Extract(w - 1, 0, trial), "QF_ABV")
                    for w in (32, 64)
                ):
                    print(f'  {{"{name}", {side}, {k}}},')
                    break
    print("};")
    # Enumerate index shifts for byte strides. A target separately checks
    # that the shift is legal for the access width.
    print("static constexpr int byteShifts[] = {")
    for stride in range(9):
        addr = dag.apply(expr["add"], base, dag.apply(expr["mul"], idx, dag.val(stride)))
        matches = [s for s in range(4) if prove(addr != base + (idx << s))]
        print(f"  {matches[0] if matches else -1},")
    print("};")
    # Which source can supply every written byte of a narrowing store?
    mask = 0
    for w in (8, 16, 32):
        narrow = z3.ZeroExt(64 - w, z3.Extract(w - 1, 0, dag.X))
        if all(
            prove(z3.Extract(j + 7, j, narrow) != z3.Extract(j + 7, j, dag.X))
            for j in range(0, w, 8)
        ):
            mask |= 1 << w
    print(f"static constexpr uint64_t directStores = {mask}ULL;")


def loop_forms(expr):
    lib = dag.means.Lib("lib/llvm.fi")
    x, y = dag.X, dag.Y
    z = z3.BitVec("z", 64)
    decls = dict(init_r0=x, init_r1=y, init_r2=z)
    select = lib.bind(*lib.find("llvm.select v3, v0, v1, v2"))
    paths = []
    for guard, state, pc, trap in dag.means.Smt(lib).run(select, 0, 1):
        assert pc == 1 and not trap and not state.undef_when
        term = state.term(state.get("reg", 3))
        paths.append(
            z3.parse_smt2_string(
                f"(assert (and {guard} (distinct {term} #x0000000000000000)))", decls=decls
            )[0]
        )
    # A terminal test jumps to an outcome or continues with a second
    # predicate. Keep the select guard first to mask unchosen poison.
    print("static constexpr BranchPlan branchPlans[] = {")
    for side in (0, 1):
        for bit in (0, 1):
            a, b = (dag.val(bit), y) if side == 0 else (y, dag.val(bit))
            expected = z3.substitute(z3.Or(*paths), (y, a), (z, b))
            found = []
            for early in (0, 1):
                for result in (0, 1):
                    for flip in (0, 1):
                        trial = z3.If((x != 0) == bool(early), bool(result), (y != 0) != bool(flip))
                        if prove(trial != expected):
                            found.append((early, result, flip))
            assert len(found) == 1 and found[0][0] == 1 - side
            print("  {%d, %d, %d}," % found[0])
    print("};")

    # Search for a comparison of the updated counter that frees the old
    # register before the latch branch. Discover a sufficient inductive
    # range, including the final update when the branch exits.
    step = z
    print("static constexpr LatchPlan latchPlans[] = {")
    for pred in ("ult", "ule", "ugt", "uge", "eq", "ne"):
        valid, cmp = defined(lib, "icmp." + pred)
        if not prove(z3.Not(valid)):
            raise ValueError(pred)
        for name in ("add", "sub"):
            nxt = dag.apply(expr[name], x, step)
            for adjust in ALU:
                bound = dag.apply(expr[adjust], y, step)
                test = dag.apply(cmp, nxt, bound)
                if any(
                    z3.is_true(
                        z3.simplify(
                            z3.substitute(
                                cmp != test, (x, dag.val(i)), (y, dag.val(j)), (z, dag.val(k))
                            )
                        )
                    )
                    for i in range(3)
                    for j in range(3)
                    for k in (1, 2)
                ):
                    continue
                for bits in (64, 63, 62):

                    def fits(v, n):
                        return z3.BoolVal(True) if n == 64 else z3.ULT(v, dag.val(1 << n))

                    # Base case: the seed fits bits. Step case: a taken
                    # backedge must preserve the chosen invariant.
                    ok = False
                    for inv in range(bits, 65):
                        bad = z3.And(
                            fits(y, bits),
                            fits(step, bits),
                            fits(x, inv),
                            z3.Or(cmp != test, z3.And(cmp != 0, z3.Not(fits(nxt, inv)))),
                        )
                        if prove(bad, limit=2000000):
                            print(
                                f"  {{CmpInst::ICMP_{pred.upper()}, Instruction::{name.title()}, {ALU[adjust]}, {bits}}},"
                            )
                            ok = True
                            break
                    if ok:
                        break
    print("};")


def scan_forms():
    # Search for a single word test whose success skips a prefix of
    # byte tests. A false negative only repeats the scalar path.
    lib = dag.means.Lib("lib/llvm.fi")

    def get(name):
        valid, value = defined(lib, name)
        if not prove(z3.Not(valid)):
            raise ValueError(name)
        return value

    eq = get("icmp.eq")
    mem = z3.Array("bytes", z3.BitVecSort(64), z3.BitVecSort(8))
    x, y = dag.X, dag.Y
    # Which existing mismatch computations can also supply the equal test?
    print("static constexpr unsigned residues[] = {")
    for name in ("add", "sub", "and", "or", "xor", "mul"):
        diff = get(name)
        if all(
            prove((dag.apply(eq, x & m, y & m) != 0) != ((diff & m) == 0))
            for m in ((1 << 32) - 1, (1 << 64) - 1)
        ):
            print(f"  Instruction::{name.title()},")
    print("};")

    def read(p, n):
        word = mem[p]
        for j in range(1, n):
            word = z3.Concat(mem[p + j], word)
        return z3.ZeroExt(64 - 8 * n, word)

    def same(a, b):
        return dag.apply(eq, a, b) != 0

    print("static constexpr ScanRule scanRules[] = {")
    for lanes in range(8, 1, -1):
        goal = z3.And(*[same(read(x + j, 1), read(y + j, 1)) for j in range(lanes)])
        for width in (2, 4, 8):
            wide = same(read(x, width), read(y, width))
            if not prove(z3.And(wide, z3.Not(goal)), "QF_ABV"):
                continue
            # Find a cheap sufficient guard for both accesses to stay
            # inside their respective 4 KiB granules.
            for name in ("xor", "and", "or"):
                combined = dag.apply(get(name), x, y)
                mask = dag.val(4095)
                guard = z3.ULE(combined & mask, 4096 - width)
                safe = z3.And(*[(p >> 12) == ((p + width - 1) >> 12) for p in (x, y)])
                exact = z3.And(*[z3.ULE(p & mask, 4096 - width) for p in (x, y)])
                if prove(z3.And(guard, z3.Not(safe))) and prove(exact != safe):
                    print(f"  {{{lanes}, {width}, Instruction::{name.title()}}},")
                    break
            else:
                raise ValueError("missing page guard")
            break
    print("};")

    # On nonzero words BSF returns the least set bit. Search for a
    # binary operation and shift recovering the first unequal byte.
    first = dag.val(8)
    for i in reversed(range(8)):
        first = z3.If(
            z3.Extract(8 * i + 7, 8 * i, x) == z3.Extract(8 * i + 7, 8 * i, y), first, dag.val(i)
        )
    for name in ("sub", "xor", "or", "and", "add"):
        diff = get(name)
        bit = dag.val(64)
        for i in reversed(range(64)):
            bit = z3.If(z3.Extract(i, i, diff) == 1, dag.val(i), bit)
        for shift in range(7):
            bad = z3.And(x != y, z3.Or(diff == 0, z3.LShR(bit, shift) != first))
            if prove(z3.Or(z3.And(x == y, diff != 0), bad), limit=1000000):
                print(
                    f"static constexpr unsigned mismatchShift = {shift}, mismatchOp = Instruction::{name.title()};"
                )
                return
    raise ValueError("no first mismatch plan")


def loop_grammar():
    """Learn local split laws. No loop body or example graph is an input."""
    lib = dag.means.Lib("lib/llvm.fi")
    forms = {}
    for name in ("add", "sub", "mul", "xor", "and", "or"):
        guard, expr = defined(lib, name)
        if prove(z3.Not(guard)):
            forms[name] = expr
    x, y, z, k = z3.BitVecs("x y z k", 64)
    zero, one = dag.val(0), dag.val(1)
    product = forms["mul"]
    guard, shift = defined(lib, "shl")
    # Check the counted representation and all strength reductions it uses.
    scaled = dag.apply(product, x, k)
    if not prove(scaled != x * k):
        raise ValueError("product")
    for n in range(7):
        if not prove(z3.Or(z3.Not(z3.substitute(guard, (dag.Y, dag.val(n)))),
                           dag.apply(shift, x, dag.val(n)) != x * (1 << n))):
            raise ValueError("shift")

    print("enum class Repeat { Once, Parity, Count };")
    print("struct SplitLaw { unsigned join, inverse; uint64_t unit; Repeat repeat; };")
    print("static constexpr SplitLaw splitLaws[] = {")
    for name, expr in forms.items():
        def join(a, b):
            return dag.apply(expr, a, b)

        if not prove(z3.Or(join(x, y) != join(y, x), join(join(x, y), z) != join(x, join(y, z)))):
            continue
        unit = next((v for v in (zero, one, dag.val(-1)) if prove(join(x, v) != x)), None)
        if unit is None:
            continue
        if prove(join(x, x) != x):
            repeat = "Once"
        elif prove(join(x, x) != unit):
            repeat = "Parity"
        elif prove(z3.Or(unit != zero, join(scaled, x) != x * (k + 1))):
            repeat = "Count"
        else:
            continue

        # A second production can subtract contributions if the operation
        # acts as the inverse on the right, for arbitrary operands.
        inverse = "0"
        for other, op in forms.items():
            if name == other:
                continue
            neg = dag.apply(op, unit, y)
            if prove(z3.Or(join(y, neg) != unit, dag.apply(op, x, y) != join(x, neg))):
                inverse = "Instruction::" + other.title()
                break
        print(f"  {{Instruction::{name.title()}, {inverse}, {unit.as_long()}ULL, Repeat::{repeat}}},")
    print("};")


def feedback_forms():
    # The first and second operand can both carry the previous iteration.
    # A one-use chain may be regrouped only if both orientations agree.
    from function_costs import cost

    lib = dag.means.Lib("lib/llvm.fi")
    native = dag.means.Lib("lib/x64.fi")
    # Cost representatives for the local x86 integer scheduler.
    print("struct IssueCost { unsigned latency, uops; };")
    print("static constexpr IssueCost issueCost(unsigned opcode) {")
    print("  switch (opcode) {")
    for name in ("Add", "Sub", "Mul", "And", "Or", "Xor", "Shl", "LShr", "AShr"):
        mnemonic = {"Mul": "imul", "LShr": "shr", "AShr": "sar"}.get(name, name.lower())
        arg = "3" if mnemonic in ("shl", "shr", "sar") else "rax"
        latency, work = cost(native, f"{mnemonic} rbx, {arg}")
        print(f"  case Instruction::{name}: return {{{latency}, {work}}};")
    print("  default: return {};")
    print("  }")
    print("}")
    print("static constexpr unsigned feedbackCost(unsigned opcode, unsigned bits) {")
    print("  switch (opcode) {")
    for name in ("add", "sub", "mul", "and", "or", "xor"):
        guard, expr = defined(lib, name)
        if not prove(z3.Not(guard)):
            continue
        valid = []
        for bits in (32, 64):
            def op(a, b):
                result = dag.apply(expr, z3.ZeroExt(64 - bits, a), z3.ZeroExt(64 - bits, b))
                return z3.Extract(bits - 1, 0, result)

            x, y, z = z3.BitVecs("prev left right", bits)
            if prove(z3.Or(op(x, y) != op(y, x), op(op(x, y), z) != op(x, op(y, z)))):
                valid.append(f"bits == {bits}")
        if valid:
            mnemonic = "imul" if name == "mul" else name
            latency = cost(native, f"{mnemonic} rbx, rax")[0]
            print(f"  case Instruction::{name.title()}: return ({' || '.join(valid)}) ? {latency} : 0;")
    print("  default: return 0;")
    print("  }")
    print("}")


def local_forms():
    # Try tying the result to each input. Preserve every other GPR.
    # Use a distinct source and destination, then abstract their names.
    from function_folds import run

    native = dag.means.Lib("lib/x64.fi")
    llvm = dag.means.Lib("lib/llvm.fi")
    regs = {f"init_r{i}": z3.BitVec(f"gpr{i}", 64) for i in range(16)}
    x, y = regs["init_r3"], regs["init_r0"]

    def result(stmt):
        paths = run(native, stmt)
        if len(paths) != 1:
            return None
        ((guard, state, _, trap),) = paths
        if guard or trap or state.undef_when:
            return None
        for i in range(16):
            value = state.term(state.get("reg", i))
            if i != 3 and value != f"init_r{i}":
                return None
        dst = state.term(state.get("reg", 3))
        return z3.parse_smt2_string(f"(assert (= {dst} init_r3))", decls=regs)[0].arg(0)

    forms = [result(f"{op} rbx, rax") for op in ("add", "sub", "imul", "and", "or", "xor")]
    print("static constexpr unsigned localTies(unsigned opcode) {")
    print("  switch (opcode) {")
    for name, value in zip(("add", "sub", "mul", "and", "or", "xor"), forms, strict=True):
        valid, meaning = defined(llvm, name)
        mask = 0
        for side, inputs in enumerate(((x, y), (y, x))):
            if value is not None and prove(
                z3.Or(z3.Not(valid), value != dag.apply(meaning, *inputs))
            ):
                mask |= 1 << side
        print(f"  case Instruction::{name.title()}: return {mask};")
    print("  default: return 0;")
    print("  }")
    print("}")
    # Discover literal operations encodable by using one input for
    # both address fields. Check the complete native result before
    # projecting to the low word for a 32-bit destination.
    print("static constexpr int selfIndex(unsigned opcode, uint64_t n) {")
    for scale in range(4):
        value = result(f"lea rbx, [rax + rax * {1 << scale} + 0]")
        if value is None:
            continue
        for name in ("shl", "mul"):
            valid, meaning = defined(llvm, name)
            for n in range(64):
                expected = dag.apply(meaning, y, dag.val(n))
                if prove(z3.Or(z3.Not(dag.apply(valid, y, dag.val(n))), value != expected)):
                    print(f"  if (opcode == Instruction::{name.title()} && n == {n}) return {scale};")
    print("  return -1;")
    print("}")
    # Exclude any count whose native form disagrees with the defined
    # LLVM result. i32 inputs arrive zero extended in their GPR homes.
    for name, op in (("lshr", "shr"), ("shl", "shl")):
        valid, meaning = defined(llvm, name)
        mask = 0
        for n in range(64):
            value = result(f"{op} rbx, {n}")
            if value is None:
                continue
            expected = dag.apply(meaning, x, dag.val(n))
            if prove(z3.Or(z3.Not(z3.substitute(valid, (dag.Y, dag.val(n)))), value != expected)):
                mask |= 1 << n
        print(f"static constexpr uint64_t {name}Ties = 0x{mask:x}ULL;")

    # The implicit count is absent from the explicit register operands.
    # Try every independent GPR against every defined LLVM input. The
    # flags are dead, but the count must survive all paths, including zero.
    common = set(range(16)) - {3}
    for name, op in (("shl", "shl"), ("lshr", "shr"), ("ashr", "sar")):
        valid, meaning = defined(llvm, name)
        paths = []
        for guard, state, pc, trap in run(native, f"{op} rbx, cl", size=3):
            if trap or pc != 3 or state.undef_when or state.mem != "init_mem":
                raise ValueError(f"unexpected shift effect: {op}")
            for i in range(16):
                if i != 3 and state.term(state.get("reg", i)) != f"init_r{i}":
                    raise ValueError(f"{op} modifies r{i}")
            cond = z3.parse_smt2_string(f"(assert {guard or 'true'})", decls=regs)[0]
            dst = state.term(state.get("reg", 3))
            value = z3.parse_smt2_string(f"(assert (= {dst} init_r3))", decls=regs)[0].arg(0)
            paths.append((cond, value))
        if not prove(z3.Not(z3.Or(*[cond for cond, _ in paths]))):
            raise ValueError(f"incomplete shift paths: {op}")
        matches = set()
        for i in range(16):
            if i == 3:
                continue
            count = regs[f"init_r{i}"]
            expected = dag.apply(meaning, x, count)
            bad = z3.Or(*[z3.And(cond, value != expected) for cond, value in paths])
            if prove(z3.And(dag.apply(valid, x, count), bad)):
                matches.add(i)
        common &= matches
    if len(common) != 1:
        raise ValueError("no unique preserved shift register")
    print(f"static constexpr int shiftCountReg = {common.pop()};")


def resident_forms():
    # Can one reload serve arbitrarily many iterations? Match a consumer
    # for arbitrary live data and prove it preserves the cached operand.
    from function_folds import run

    native = dag.means.Lib("lib/x64.fi")
    llvm = dag.means.Lib("lib/llvm.fi")
    mem = z3.Array("stack", z3.BitVecSort(64), z3.BitVecSort(8))
    sp, data = dag.Y, dag.X
    decls = dict(init_mem=mem, init_r4=sp, init_r3=data)
    read = z3.Concat(*[mem[sp + 8 + j] for j in reversed(range(8))])
    candidates = []
    for k, mnemonic in enumerate(("add", "sub", "imul", "and", "or", "xor")):
        state = None
        for stmt in ("mov rax, [rsp + 8]", f"{mnemonic} rbx, rax"):
            ((guard, state, _, trap),) = run(native, stmt, state)
            if guard or trap or state.undef_when:
                raise ValueError(stmt)

        def reg(n):
            value = state.term(state.get("reg", n))
            return z3.parse_smt2_string(f"(assert (= {value} init_r3))", decls=decls)[0].arg(0)

        if prove(reg(0) != read, "QF_ABV"):
            candidates.append((k, reg(3)))
    print("static constexpr MemoryRule residentRules[] = {")
    for name in ("add", "sub", "mul", "and", "or", "xor"):
        guard, meaning = defined(llvm, name)
        if not prove(z3.Not(guard)):
            raise ValueError(name)
        for side, args in enumerate(((read, data), (data, read))):
            expected = dag.apply(meaning, *args)
            for k, result in candidates:
                if prove(result != expected, "QF_ABV"):
                    print(f'  {{"{name}", {side}, {k}}},')
                    break
    print("};")


def home_costs(expr):
    from function_costs import cost
    from function_folds import run

    lib = dag.means.Lib("lib/x64.fi")
    decls = {
        "init_r0": dag.X,
        "init_r4": dag.Y,
        "init_mem": z3.Array("stack", z3.BitVecSort(64), z3.BitVecSort(8)),
    }

    def latency(stmt):
        return cost(lib, stmt)[0]

    # Admit transfer pairs only if the second operation recovers every
    # source bit. Allocation owns the scratch register or stack slot.
    def pair(write, read):
        state = None
        for stmt in (write, read):
            ((guard, state, _, trap),) = run(lib, stmt, state)
            if guard or trap or state.undef_when:
                raise ValueError(stmt)
        result = state.term(state.get("reg", 3))
        wrong = z3.parse_smt2_string(f"(assert (distinct {result} init_r0))", decls=decls)
        if not prove(wrong[0], "QF_ABV"):
            raise ValueError((write, read))
        return latency(write), latency(read)

    store, load = pair("mov [rsp + 8], rax", "mov rbx, [rsp + 8]")
    put, take = pair("movq xmm1, rax", "movq rbx, xmm1")

    # Lift the varying displacement to a symbolic operand. Reject
    # different bindings or changes outside that operand.
    def lift(a, b):
        if a == b:
            return a
        if a == ("k", 8) and b == ("k", 16):
            return lib.reg("rcx")
        if isinstance(a, (tuple, list)) and type(a) is type(b):
            return type(a)(lift(x, y) for x, y in zip(a, b, strict=True))
        raise ValueError((a, b))

    # Lift the two encodings to symbolic operands, then match the
    # destination against LLVM arithmetic with either sign of the literal.
    # Flags are dead here. The emitter projects the result to i32 or i64.
    decls["init_r1"] = dag.Y

    def match(pattern, negate=False):
        a = lib.bind(*lib.find(pattern.format(8)))
        b = lib.bind(*lib.find(pattern.format(16)))
        ((guard, state, _, trap),) = dag.means.Smt(lib).run(lift(a, b), 0, 4)
        if guard or trap or state.undef_when:
            raise ValueError(pattern)
        value = state.term(state.get("reg", 3))
        term = z3.parse_smt2_string(f"(assert (= {value} init_r0))", decls=decls)[0].arg(0)
        if negate:
            term = z3.substitute(term, (dag.Y, -dag.Y))
        for name, index in ALU.items():
            if prove(term != expr[name]):
                return index
        raise ValueError(pattern)

    lea = "lea rbx, [rax + {}]"
    simple = latency(lea.format(8))
    direct = match(lea)
    inverse = match(lea, True)
    product = match("imul rbx, rax, {}")
    print(f"static constexpr unsigned leaOp = {direct}, negLeaOp = {inverse}, imulOp = {product};")
    print(f"static constexpr unsigned simpleAddressCost = {simple};")
    address = latency("lea rax, [rbx + rcx * 8 + 8]")
    alu = latency("add rax, rbx")
    print(f"static constexpr unsigned loadCost = {load}, addressCost = {address}, aluCost = {alu};")
    print(f"static constexpr unsigned stackCost = {store+load}, transferCost = {put+take};")


def unary_intrinsics():
    # LLVM total results are also valid refinements for the poison-on-zero
    # count modes and poison-on-minimum abs. Compare only the result lane.
    rows = subprocess.check_output(["build/fiatm", "synth", "--dag", "--list"], text=True)
    portable = {key for key, arity, *sizes in map(str.split, rows.splitlines())
                if arity == "1" and "0" not in sizes}
    ops = sorted((op for arch in dag.ARCH for op in dag.library(arch, [], values=())
                  if op.key in portable), key=lambda op: op.key)
    print("static constexpr const char *unaryCover(unsigned id, unsigned bits) {")
    for bits in (32, 64):
        x = z3.Extract(bits - 1, 0, dag.X)
        arg = z3.ZeroExt(64 - bits, x)
        candidates = {}
        for op in ops:
            value = z3.Extract(bits - 1, 0, dag.apply(op.term, arg, dag.Y))
            candidates.setdefault(dag.signature(value), []).append((op.key, value))
        def count(indices):
            n = z3.BitVecVal(bits, bits)
            for k, i in reversed(list(enumerate(indices))):
                n = z3.If(z3.Extract(i, i, x) == 1, k, n)
            return n
        targets = {
            "cttz": count(range(bits)),
            "ctlz": count(reversed(range(bits))),
            "ctpop": sum(z3.ZeroExt(bits - 1, z3.Extract(i, i, x)) for i in range(bits)),
            "abs": z3.If(x < 0, -x, x),
            "bswap": z3.Concat(*[z3.Extract(i + 7, i, x) for i in range(0, bits, 8)]),
        }
        for name, target in targets.items():
            for key, value in candidates.get(dag.signature(target), []):
                if prove(value != target):
                    print(f'  if (id == Intrinsic::{name} && bits == {bits}) return "{key}";')
                    break
            else:
                raise ValueError((name, bits))
    print("  return nullptr;")
    print("}")


def generate():
    expr = meanings()
    forms = list(address(expr))
    same, apart = shared_memory()
    first_op, last_op = residual()
    print("// Generated by tools/llvm_strength.py. Do not edit.")
    print(
        "static constexpr unsigned residualFirst = %d, residualLast = %d;"
        % (ALU[first_op], ALU[last_op])
    )
    home_costs(expr)
    scan_forms()
    loop_forms(expr)
    stream_forms(expr)
    memory_forms(expr)
    resident_forms()
    local_forms()
    feedback_forms()
    unary_intrinsics()
    loop_grammar()
    print("static constexpr IndexRule indexRules[] = {")
    for name, scale, disp in forms:
        print(f'  {{"{name}", Field::{scale}, Field::{disp}}},')
    print("};")
    print("static constexpr Recurrence recurrences[] = {")
    for name, combine, update in recurrence(expr):
        print(f'  {{"{name}", {ALU[combine]}, {ALU[update]}}},')
    print("};")
    print(f"static constexpr Source sameByte = Source::{same}, separateByte = Source::{apart};")
    print("static constexpr Split splits[] = {")
    for name, side, op in invariant(expr):
        print(f'  {{"{name}", {side}, {ALU[op]}}},')
    print("};")
    print("static constexpr Reduction reductions[] = {")
    divisors = sorted(set(range(1, 33)) | set(map(int, MANIFEST.read_text().split())))
    for width in WIDTHS:
        for d in divisors:
            if not 0 < d < 1 << width:
                continue
            answer = search(width, d, expr["udiv"])
            if answer:
                name, k, n = answer
                print(f"  {{{width}, {d}ULL, {ALU[name]}, {k}ULL, {n}}},")
    print("};")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--scan", type=Path, nargs="+", help="list positive literal divisors from bitcode"
    )
    opts = parser.parse_args()
    if opts.scan:
        found = set()
        for path in opts.scan:
            ir = subprocess.check_output(["llvm-dis", path, "-o", "-"], text=True)
            found.update(
                map(
                    int,
                    re.findall(r"\b(?:udiv|urem) (?:exact )?i(?:8|16|32|64) [^,\n]+, (\d+)", ir),
                )
            )
        print(*sorted(found), sep="\n")
    else:
        generate()
