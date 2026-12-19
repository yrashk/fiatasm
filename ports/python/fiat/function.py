"""Executable semantics of standalone meaning functions (docs/FUNCTIONS.md)."""

import operator
import re
import sys
from pathlib import Path

MASK = (1 << 64) - 1
OPS = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "&": operator.and_,
    "|": operator.or_,
    "^": operator.xor,
    "/": lambda a, b: a // b if b else MASK,
    "%": lambda a, b: a % b if b else a,
    "<<": lambda a, b: a << b if b < 64 else 0,
    ">>": lambda a, b: a >> b if b < 64 else 0,
    "==": operator.eq,
    "!=": operator.ne,
    "<": operator.lt,
    ">": operator.gt,
    "<=": operator.le,
    ">=": operator.ge,
}


def require(ok):
    if not ok:
        raise ValueError


def name(t):
    require(
        re.fullmatch(r"[a-zA-Z_]\w*", t, re.ASCII)
        and t not in "meaning u64 if else while return end".split()
    )
    return t


def number(t):
    require(len(t) <= 63 and re.fullmatch(r"0x[0-9A-Fa-f]+|[0-9]+", t))
    n = int(t, 16 if t.startswith("0x") else 10)
    require(n <= MASK)
    return n


def parse(source, units=None):
    slots = 0
    calls = False
    require(len(source) <= 65536 and "\0" not in source and source.isascii())
    code = []
    blocks = []
    names = []
    argc = None
    buffer = False
    available = 0
    returned = done = False
    for line in source.split("\n"):
        require(len(line) <= 1024)
        t = re.findall(r"[a-zA-Z0-9_]+|->|[!<>=]=|<<|>>|[^ \t\r]", line.split(";")[0])
        if not t:
            continue
        require(not done and len(t) <= 32 and max(map(len, t)) <= 63)
        h = t[0]
        if argc is None:
            require(
                len(t) >= 6
                and h == "meaning"
                and name(t[1])
                and t[2] == "("
                and t[-3:-1] == [")", "->"]
                and t[-1] in ("u64", "bytes")
            )
            label = t[1]
            params = t[3:-3]
            require(not params or len(params) % 4 == 3)
            mapped = t[-1] == "bytes"
            require(not mapped or len(params) == 11)
            buffer = len(params) >= 3 and params[2] == "bytes"
            for j in range(0, len(params), 4):
                require(
                    name(params[j]) not in names
                    and params[j + 1 : j + 3]
                    == [":", "bytes" if (buffer and not j) or (mapped and j < 8) else "u64"]
                    and (not j or params[j - 1] == ",")
                )
                names.append(params[j])
            argc = len(names)
            require(argc <= 6 and (not buffer or argc >= 2))
            continue
        if t == ["end"] and not blocks:
            require(returned)
            done = True
            continue
        require(not returned)
        if mapped:
            if len(t) in (5, 7) and t[-1] == "disjoint":
                t.pop()
            d, s, _ = names
            require(
                t == ["map", d, "=", s]
                or (
                    len(t) == 6
                    and t[:4] == ["map", d, "=", d]
                    and t[4] in ("^", "&", "|")
                    and t[5] == s
                )
            )
            code.append(["map", t[4] if len(t) == 6 else "="])
            returned = True
            continue
        if t in (["end"], ["else"]):
            available = 0
            require(blocks)
            kind, start, patch, count = blocks.pop()
            del names[count:]
            if h == "else":
                require(kind == "if")
                blocks.append((h, start, len(code), count))
                code.append(["jump", 0])
            elif kind == "while":
                code.append(["jump", start])
            code[patch][1] = len(code)
            continue
        control = h in ("if", "while", "return")
        if buffer:
            if len(t) == 3 and t[:2] == ["advance", names[0]]:
                k = number(t[2])
                require(1 <= k <= min(32, available))
                available -= k
                code.append(["advance", k])
                continue
            load = len(t) == 5 and t[1] == "="
            u = t[2:] if load else t
            if (load or len(t) == 4) and u[1] == names[0]:
                width = dict(
                    zip(
                        (
                            ["load8", "load32", "load64"]
                            if load
                            else ["store8", "store32", "store64"]
                        ),
                        [1, 4, 8],
                    )
                ).get(u[0])
                off = number(u[2])
                require(width and off in (0, 8, 16, 24) and off + width <= available)
                if load:
                    require(name(h) not in names[:2])
                    if h not in names:
                        names.append(h)
                    require(len(names) <= 32)
                    code.append(["load", names.index(h), off, width])
                else:
                    require(u[3] != names[0])
                    code.append(
                        ["store", names.index(u[3]) if u[3] in names else ~number(u[3]), off, width]
                    )
                continue
            require(names[0] not in t and h != names[1])
            if control:
                available = (
                    number(t[3])
                    if len(t) == 4 and t[1:3] == [names[1], ">="] and t[3] not in names
                    else 0
                )
        expr = t[1 if control else 2 :]
        if not control and len(expr) >= 4 and expr[0] == "call":
            require(units is not None and expr[1] in units and name(h) and t[1] == "=")
            n, _ = units[expr[1]]
            require(expr[2] == "(" and expr[-1] == ")" and len(expr) == 4 + max(0, 2 * n - 1))
            require(all(x == "," for x in expr[4:-1:2]))
            ids = [names.index(x) for x in expr[3:-1:2]]
            if h not in names:
                names.append(h)
            slots = max(slots, len(names))
            calls = True
            code.append(["call", names.index(h), expr[1], ids])
            continue
        require(len(expr) in (1, 3))

        def value(x):
            return names.index(x) if x in names else ~number(x)

        a = value(expr[0])
        if len(expr) == 3:
            op, b = expr[1], value(expr[2])
            require(op in OPS and (op not in ("<<", ">>") or b < 0))
        else:
            op, b = "copy", -1
        start = len(code)
        if control:
            if len(expr) == 3:
                code.append([op, 32, a, b])
                a = 32
            if h == "return":
                returned = not blocks
                code.append(["return", 0, a, -1])
            else:
                require(len(blocks) < 32)
                blocks.append((h, start, len(code), len(names)))
                code.append(["test", 0, a, -1])
        else:
            require(name(h) and t[1] == "=")
            if h not in names:
                names.append(h)
            require(len(names) <= 32)
            slots = max(slots, len(names))
            code.append([op, names.index(h), a, b])
    require(done and len(code) <= 256)
    if units is not None:
        require(not buffer and label not in units and (not calls or slots <= 12))
        units[label] = (argc, code)
    return argc, code, buffer


def evaluate(source, args, output=None):
    units = {}
    frames = []
    if source.startswith("module\n"):
        require(len(source) <= 65536)
        for text in source[7:].split("\n---\n"):
            require(len(units) < 16)
            argc, code, buffer = parse(text, units)
    else:
        argc, code, buffer = parse(source)
    require(argc == len(args))
    if code[0][0] == "map":
        n = number(args[2])
        for h in args[:2]:
            require(n <= 32768 and len(h) == 2 + 2 * n and re.fullmatch("0x[0-9a-fA-F]*", h))
        d, s = (bytes.fromhex(h[2:]) for h in args[:2])
        op = code[0][1]
        data = s if op == "=" else bytes(OPS[op](a, b) for a, b in zip(d, s))
        if output is not None:
            output[:] = data
        return "0x" + data.hex()
    data = bytearray()
    pos = 0
    if buffer:
        require(
            re.fullmatch(r"0x(?:[0-9a-fA-F]{2}){0,32768}", args[0])
            and len(args[0]) == 2 + number(args[1]) * 2
        )
        data = bytearray.fromhex(args[0][2:])
        args = ["0", *args[1:]]
    r = list(map(number, args)) + [0] * (33 - argc)
    pc = 0

    def get(i):
        return r[i] if i >= 0 else ~i

    for _ in range(100000):
        op, d, *values = code[pc]
        pc += 1
        if op == "call":
            frames.append((r, code, pc, d))
            label, ids = values
            code = units[label][1]
            r = [r[j] for j in ids] + [0] * (33 - len(ids))
            pc = 0
            continue
        if op == "jump":
            pc = d
            continue
        if op == "advance":
            pos += d
            r[1] -= d
            continue
        if op in ("load", "store"):
            off, w = values
            require(off + w <= r[1])
            for j in range(w):
                if op == "store":
                    data[pos + off + j] = (get(d) >> (8 * j)) & 255
            if op == "load":
                r[d] = int.from_bytes(data[pos + off : pos + off + w], "little")
            continue
        a, b = map(get, values)
        if op == "return":
            if frames:
                r, code, pc, d = frames.pop()
                r[d] = a
                continue
            if output is not None:
                output[:] = data
            return a
        if op == "test":
            if not a:
                pc = d
            continue
        r[d] = a if op == "copy" else OPS[op](a, b) & MASK
    raise ValueError


def main(args):
    try:
        with Path(args[0]).open("rb") as f:
            print(evaluate(f.read(65537).decode("ascii"), args[1:]))
        return 0
    except (ValueError, IndexError, OSError):
        print("invalid meaning program, arguments or execution limit", file=sys.stderr)
        return 1
