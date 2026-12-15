"""Resolved-operation tests for LLVM's standalone SPEC 15 meanings."""

import math
import random
import struct

import means


def bits(x):
    return int.from_bytes(struct.pack("<d", x), "little")


def double(x):
    return struct.unpack("<d", x.to_bytes(8, "little"))[0]


def check(lib):
    seen = set()
    count = 0

    def run(stmt, *values, state=None, memory=None, pc=101, trap=None):
        nonlocal count
        m = means.Machine(lib, fill=0)
        m.R["reg"][: len(values)] = values
        for k, v in (state or {}).items():
            assert k in m.S
            m.S[k] = v
        for addr, x in (memory or {}).items():
            m.mem.store(8, addr, x)
        found = lib.find("llvm." + stmt)
        assert found and found[0].ref[0] == "S", stmt
        seen.add(found[0].head)
        result = m.run(lib.bind(*found), 100, 1)
        assert result == (pc, trap), (stmt, result, pc, trap)
        count += 1
        return m

    def value(stmt, *args, **kwargs):
        return run(stmt, *args, **kwargs).R["reg"][2]

    for name in ("ptrtoint", "ptrtoaddr", "inttoptr", "bitcast", "addrspacecast"):
        assert value(name + " v2, v0", 0xFF123456789AB001) == 0xFF123456789AB001
    for op, x, want in [
        ("fneg", 0, 1 << 63),
        ("fneg", 0x7FF0000000000001, 0xFFF0000000000001),
        ("fptosi", bits(-3.75), 2**64 - 3),
        ("fptoui", bits(2.9), 2),
        ("sitofp", 2**64 - 9, bits(-9)),
        ("uitofp", 2**63, bits(2**63)),
        ("fpext", 0x3F800000, bits(1)),
        ("fptrunc", bits(-2), 0xC0000000),
    ]:
        assert value(op + " v2, v0", x) == want, op
    for op, want in [("fadd", 10), ("fsub", 6), ("fmul", 16), ("fdiv", 4)]:
        assert value(op + " v2, v0, v1", bits(8), bits(2)) == bits(want)
    for pred in "false oeq ogt oge olt ole one ord uno ueq ugt uge ult ule une true".split():
        for a, b in [(0.0, -0.0), (3.0, -2.0), (-3.0, 2.0), (math.nan, 0.0), (1.0, math.nan)]:
            unordered = math.isnan(a) or math.isnan(b)
            if pred in ("true", "false", "ord", "uno"):
                expected = dict(true=True, false=False, ord=not unordered, uno=unordered)[pred]
            elif unordered:
                expected = pred.startswith("u")
            else:
                expected = dict(eq=a == b, lt=a < b, le=a <= b, gt=a > b, ge=a >= b, ne=a != b)[
                    pred[1:]
                ]
            assert value("fcmp." + pred + " v2, v0, v1", bits(a), bits(b)) == expected, pred
    rng = random.Random(67)
    edges = [0.0, -0.0, 1.0, -2.0, 1.5, math.inf, math.nan, 5e-324, 1e-310, 1e308]
    pairs = [(a, b) for a in edges for b in edges]
    pairs.extend((double(rng.getrandbits(64)), double(rng.getrandbits(64))) for _ in range(256))
    for a, b in pairs:
        got = value("frem v2, v0, v1", bits(a), bits(b))
        if b == 0 or not math.isfinite(a) or math.isnan(b):
            assert math.isnan(double(got))
        else:
            assert got == bits(math.fmod(a, b)), (a, b, hex(got), math.fmod(a, b))

    pair = 0xABCD1234_67890123
    assert value("extractelement v2, v0, v1", pair, 1) == pair >> 32
    assert value("extractvalue v2, v0, 0", pair) == pair & 0xFFFFFFFF
    assert value("insertelement v2, v0, v1, v3", pair, 5, 0, 1) == 0x5_67890123
    assert value("insertvalue v2, v0, v1, 0", pair, 6) == 0xABCD1234_00000006
    assert value("shufflevector v2, v0, v1, 3, 0", pair, 0x123_00000001) == 0x67890123_00000123
    assert value("getelementptr v2, v0, v1, 8, 4", 128, 2**64 - 1) == 124
    m = run("alloca v2, v0, 8, 16", 3, state={"stackptr": 128})
    assert m.S["stackptr"] == m.R["reg"][2] == 96
    assert value("load v2, v0", 16, memory={16: pair}) == pair
    assert run("store v0, v1", 16, pair).mem.load(8, 16) == pair
    for n in (1, 2, 4):
        low = pair & ((1 << (8 * n)) - 1)
        assert value(f"load.i{n*8} v2, v0", 16, memory={16: pair}) == low
        assert run(f"store.i{n*8} v0, v1", 16, pair).mem.load(n, 16) == low
    m = run("vaarg v2, v0", 8, memory={8: 24, 24: pair})
    assert m.mem.load(8, 8) == 32 and m.R["reg"][2] == pair
    m = run("fence 6", state={"serial": 7})
    assert m.S["ordering"] == 6 and m.S["serial"] == 8
    for expected in (17, 18):
        m = run("cmpxchg v2, v3, v0, v1, v4, 6, 3", 8, expected, 0, 0, 99, memory={8: 17})
        assert m.R["reg"][2:4] == [17, int(expected == 17)]
        assert m.mem.load(8, 8) == (99 if expected == 17 else 17)
        assert m.S["ordering"] == (6 if expected == 17 else 3) and m.S["serial"] == 1
    for op, want in dict(
        xchg=3,
        min=3,
        max=7,
        umin=3,
        umax=7,
        uinc_wrap=0,
        udec_wrap=3,
        usub_cond=4,
        usub_sat=4,
        fmin=bits(3),
        fmax=bits(7),
        fminimum=bits(3),
        fmaximum=bits(7),
        fminimumnum=bits(3),
        fmaximumnum=bits(7),
        add=10,
        sub=4,
        and_=3,
        nand=2**64 - 4,
        or_=7,
        xor=4,
        fadd=bits(10),
        fsub=bits(4),
    ).items():
        a, b = (bits(7), bits(3)) if op.startswith("f") else (7, 3)
        m = run("atomicrmw." + op.rstrip("_") + " v2, v0, v1, 6", 16, b, memory={16: a})
        assert m.R["reg"][2] == a and m.mem.load(8, 16) == want
        assert m.S["serial"] == 1 and m.S["ordering"] == 6

    for op in ("fminimum", "fmaximum", "fminimumnum", "fmaximumnum"):
        m = run("atomicrmw." + op + " v2, v0, v1, 6", 16, bits(math.nan), memory={16: bits(3)})
        got = double(m.mem.load(8, 16))
        assert got == 3 if op.endswith("num") else math.isnan(got)
        m = run("atomicrmw." + op + " v2, v0, v1, 6", 16, bits(-0.0), memory={16: bits(0.0)})
        assert m.mem.load(8, 16) == bits(-0.0 if "min" in op else 0.0)
    for stmt, x, dest in [
        ("uncondbr 7", 0, 7),
        ("condbr v0, 7, 9", 1, 7),
        ("condbr v0, 7, 9", 0, 9),
        ("switch v0, 42, 7, 9", 42, 7),
        ("switch v0, 42, 7, 9", 0, 9),
        ("indirectbr v0, 7, 9", 9, 9),
        ("callbr v0, 7, 9", 0, 7),
        ("callbr v0, 7, 9", 1, 9),
    ]:
        m = run(stmt, x, state={"blockid": 5}, pc=dest)
        assert m.S["incoming"] == 5 and m.S["blockid"] == dest
    for pred in (7, 9):
        assert value("phi v2, 7, v0, 9, v1", 123, 456, state={"incoming": pred}) == (
            123 if pred == 7 else 456
        )
    for op in ("call", "invoke"):
        m = run(op + " v0, v1" + (", 7, 9" if op == "invoke" else ""), 88, 42, pc=88)
        assert m.S["argument"] == 42 and m.S["continuation"] == (7 if op == "invoke" else 101)
        if op == "invoke":
            assert m.S["unwindto"] == 9
    m = run("resume v0, v1", 55, 42, state={"unwindto": 9}, pc=9)
    assert m.S["throwing"] == 1
    m = run("landingpad v2, v3", state=m.S)
    assert m.R["reg"][2:4] == [55, 42] and not m.S["throwing"]
    for caught in (0, 1):
        m = run("catchswitch v2, 99, 7, 9", state={"caught": caught}, pc=7 if caught else 9)
        if caught:
            assert m.R["reg"][2] == 99
    for kind in ("catch", "cleanup"):
        m = run(kind + "pad v2, 99, 22")
        assert m.S["pad"] == m.R["reg"][2] == 99
        m = run(kind + "ret v0, 7", 99, state=m.S, pc=7)
        assert m.S["pad"] == 22 and m.S["throwing"] == (kind == "cleanup")
    run("unreachable", pc=101, trap="LLVM unreachable")
    assert seen == {m.head for m in lib.standalone}
    print(f"LLVM: {len(seen)} standalone patterns, {count} resolved checks")
