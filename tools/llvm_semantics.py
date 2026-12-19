"""Resolved LLVM operations for SPEC 15. See docs/LLVM.md for the execution profile."""

import re
from textwrap import dedent

STATE = """; State at the boundary of a basic block, activation, or ordered memory event.
state incoming, blockid, stackptr, ordering, serial : 64
state argument, continuation, unwindto, exception, selector, pad, parentpad : 64
state throwing, caught : 1
"""


def remainder():
    # |a| >= |b|. In units of the divisor's least significant bit compute
    # (significand(a) * 2**(ea-eb)) % significand(b). Eleven squarings
    # cover the entire binary64 exponent range, including subnormals.
    lines = """
    ax = a & 0x7fffffffffffffff
    bx = b & 0x7fffffffffffffff
    if (ax >= 0x7ff0000000000000) | (bx > 0x7ff0000000000000) | (bx == 0)
        d = 0x7ff8000000000000
    else
        if ax < bx
            d = a
        else
            ea = ax >> 52
            eb = bx >> 52
            ma = (ax & 0xfffffffffffff) | ((ea != 0) << 52)
            mb = (bx & 0xfffffffffffff) | ((eb != 0) << 52)
            ea = ea + (ea == 0)
            eb = eb + (eb == 0)
            delta = ea - eb
            rem = urem(ma, mb)
            power = urem(2, mb)
    """
    for bit in range(11):
        lines += f"""
            if delta & {1<<bit}
                rem = urem128(mulhu(rem, power), rem * power, mb)
            end
            power = urem128(mulhu(power, power), power * power, mb)
        """
    return lines + """
            signbit = a & 0x8000000000000000
            if rem == 0
                d = signbit
            else
                shift = clz(rem) - 11
                if shift >= eb
                    d = signbit | (rem << (eb - 1))
                else
                    d = signbit | (((eb - shift - 1) << 52) + (rem << shift))
                end
            end
        end
    end
    """


def profiles(types, codes):
    """Map semantic patterns to bodies. Values are bit patterns in reg[]."""
    rules = {}

    def add(pattern, body):
        assert pattern not in rules
        rules[pattern] = dedent(body).strip()

    unary = " d:reg, a:reg"
    binary = unary + ", b:reg"
    for name in ("ptrtoint", "ptrtoaddr", "inttoptr", "bitcast", "addrspacecast"):
        add(name + unary, "d = a")
    add("fneg" + unary, "d = a ^ 0x8000000000000000")
    for op in ("fadd", "fsub", "fmul", "fdiv"):
        add(op + binary, f"d = {op}(64, a, b, 0)")
    add("frem" + binary, remainder())
    add("fptrunc" + unary, "d = f2f(32, 64, a, 0)")
    add("fpext" + unary, "d = f2f(64, 32, a, 0)")
    for signed, p in enumerate("us"):
        add(p + "itofp" + unary, f"d = i2f(64, a, 64, {signed}, 0)")
        expr = f"f2i(64, a, 64, {signed}, 1)"
        add(
            "fpto" + p + "i" + unary,
            f"""
        if fexc({expr}) & 16
            d = undefined
        else
            d = {expr}
        end""",
        )
    # The lower three predicate bits encode equal, greater, less. The
    # fourth selects unordered. Read their masks from the upstream enum.
    for pred, mask in re.findall(r"\bFCMP_(\w+)\s*=\s*(\d+)", types):
        terms = ["feq(64, a, b)", "flt(64, b, a)", "flt(64, a, b)", "fisnan(64, a) | fisnan(64, b)"]
        expr = " | ".join(t for i, t in enumerate(terms) if int(mask) & (1 << i))
        add("fcmp." + pred.lower() + binary, "d = " + (expr or "0"))

    # A pair of i32 lanes or two i32 aggregate fields packed into one word.
    for name, index in (("element", "lane:reg"), ("value", "lane")):
        add(
            "extract" + name + unary + ", " + index,
            """
        if ult(lane, 2)
            d = zext(32, lshr(a, lane << 5))
        else
            d = undefined
        end""",
        )
        add(
            "insert" + name + binary + ", " + index,
            """
        if ult(lane, 2)
            shift = lane << 5
            d = (a & ~(0xffffffff << shift)) | (zext(32, b) << shift)
        else
            d = undefined
        end""",
        )
    add(
        "shufflevector" + binary + ", lo, hi",
        """
    if ult(lo, 4) & ult(hi, 4)
        x = a
        y = a
        if lo >= 2
            x = b
        end
        if hi >= 2
            y = b
        end
        d = zext(32, lshr(x, (lo & 1) << 5)) | (lshr(y, (hi & 1) << 5) << 32)
    else
        d = undefined
    end""",
    )

    add(
        "alloca d:reg, count:reg, stride, alignment",
        """
    stackptr = (stackptr - count * stride) & -alignment
    d = stackptr""",
    )
    add(
        "getelementptr d:reg, base:reg, index:reg, stride, offset",
        "d = base + index * stride + offset",
    )
    add("load d:reg, addr:reg", "d = load(8, addr)")
    add("store addr:reg, a:reg", "store(8, addr, a)")
    for n in (1, 2, 4):
        add(f"load.i{8*n} d:reg, addr:reg", f"d = load({n}, addr)")
        add(f"store.i{8*n} addr:reg, a:reg", f"store({n}, addr, a)")
    add(
        "vaarg d:reg, listptr:reg",
        """
    cursor = load(8, listptr)
    store(8, listptr, cursor + 8)
    d = load(8, cursor)""",
    )
    event = "ordering = order\nserial = serial + 1"
    add("fence order", event)
    add(
        "cmpxchg d:reg, ok:reg, addr:reg, expected:reg, desired:reg, success, failure",
        """
    oldval = load(8, addr)
    matched = oldval == expected
    if matched
        store(8, addr, desired)
        ordering = success
    else
        ordering = failure
    end
    serial = serial + 1
    d = oldval
    ok = matched""",
    )
    rmw = dict(
        xchg="a",
        add="oldval + a",
        sub="oldval - a",
        and_="oldval & a",
        nand="~(oldval & a)",
        or_="oldval | a",
        xor="oldval ^ a",
        fadd="fadd(64, oldval, a, 0)",
        fsub="fsub(64, oldval, a, 0)",
    )
    # Memory operations execute as a single step. Publish one ordering event.
    updates = {name.rstrip("_"): "newval = " + expr for name, expr in rmw.items()}
    for name, (cond, yes, no) in {
        "min": ("oldval < a", "oldval", "a"),
        "max": ("oldval > a", "oldval", "a"),
        "umin": ("ult(oldval, a)", "oldval", "a"),
        "umax": ("ult(a, oldval)", "oldval", "a"),
        "uinc_wrap": ("ult(oldval, a)", "oldval + 1", "0"),
        "udec_wrap": ("(oldval == 0) | ult(a, oldval)", "a", "oldval - 1"),
        "usub_cond": ("ult(oldval, a)", "oldval", "oldval - a"),
        "usub_sat": ("ult(oldval, a)", "0", "oldval - a"),
    }.items():
        updates[name] = f"if {cond}\n    newval = {yes}\nelse\n    newval = {no}\nend"
    for op in ("fmin", "fmax"):
        expr = f"newval = {op}(64, oldval, a)"
        updates[op] = updates[op + "imumnum"] = expr
        updates[op + "imum"] = (
            f"if fisnan(64, oldval) | fisnan(64, a)\n    newval = 0x7ff8000000000000\nelse\n    {expr}\nend"
        )
    enum = codes.split("enum RMWOperations {")[1].split("}")[0]
    operations = re.findall(r"\bRMW_(\w+)\s*=\s*\d+", enum)
    assert {op.lower() for op in operations} == updates.keys()
    for op in operations:
        name = op.lower()
        add(
            "atomicrmw." + name + " d:reg, addr:reg, a:reg, order",
            f"oldval = load(8, addr)\n{updates[name]}\nstore(8, addr, newval)\n{event}\nd = oldval",
        )

    def branch(pattern, body):
        add(pattern, "incoming = blockid\n" + dedent(body).strip() + "\npc = blockid")

    branch("uncondbr dest", "blockid = dest")
    branch(
        "condbr c:reg, yes, no",
        """
    if c
        blockid = yes
    else
        blockid = no
    end""",
    )
    branch(
        "switch a:reg, key, match, fallback",
        """
    if a == key
        blockid = match
    else
        blockid = fallback
    end""",
    )
    branch(
        "indirectbr target:reg, first, second",
        """
    if (target != first) & (target != second)
        trap "invalid indirect branch"
    end
    blockid = target""",
    )
    add(
        "phi d:reg, first, a:reg, second, b:reg",
        """
    if incoming == first
        d = a
    else
        if incoming != second
            trap "missing phi predecessor"
        end
        d = b
    end""",
    )
    add("unreachable", 'trap "LLVM unreachable"')
    # Calls expose the transfer to the callee. The driver owns activation
    # records, dispatches indirect exits and supplies personality decisions.
    add(
        "call target:reg, a:reg",
        """
    argument = a
    continuation = pc.next
    pc = target""",
    )
    add(
        "invoke target:reg, a:reg, normal, exceptional",
        """
    argument = a
    continuation = normal
    unwindto = exceptional
    incoming = blockid
    pc = target""",
    )
    branch(
        "callbr exitid:reg, normal, alternate",
        """
    if exitid == 0
        blockid = normal
    else
        if exitid != 1
            trap "invalid callbr exit"
        end
        blockid = alternate
    end""",
    )
    add(
        "landingpad d:reg, kind:reg",
        """
    d = exception
    kind = selector
    throwing = 0""",
    )
    add(
        "resume obj:reg, kind:reg",
        """
    exception = obj
    selector = kind
    throwing = 1
    pc = unwindto""",
    )
    branch(
        "catchswitch d:reg, token, handler, fallback",
        """
    if caught
        d = token
        blockid = handler
    else
        blockid = fallback
    end""",
    )
    for kind in ("catch", "cleanup"):
        add(
            kind + "pad d:reg, token, parent",
            f"""
        parentpad = parent
        pad = token
        d = token
        throwing = {int(kind=="cleanup")}""",
        )
        branch(
            kind + "ret token:reg, dest",
            f"""
        if token != pad
            trap "invalid funclet token"
        end
        pad = parentpad
        throwing = {int(kind=="cleanup")}
        blockid = dest""",
        )
    return rules


def standalone(types, codes, refs, required):
    lines = [STATE]
    profiles_by_id = set()
    for pattern, body in profiles(types, codes).items():
        name = pattern.split()[0].split(".")[0]
        profiles_by_id.add(name)
        ref = refs["br" if name in ("condbr", "uncondbr") else name]
        lines.extend(
            [
                f'@from "LLVM LangRef.md#L{ref}, resolved profile in docs/LLVM.md"',
                "@cost 1",
                f"means llvm.{pattern} =>",
            ]
        )
        lines.extend("    " + s.rstrip() for s in body.splitlines() if s.strip())
        lines += ["end", ""]
    if profiles_by_id != required:
        raise ValueError(f"unmatched LLVM meanings: {profiles_by_id ^ required}")
    return lines
