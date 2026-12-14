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


def parse(source):
    require(len(source) <= 65536 and "\0" not in source and source.isascii())
    code = []
    blocks = []
    names = []
    argc = None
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
                and t[-3:] == [")", "->", "u64"]
            )
            params = t[3:-3]
            require(not params or len(params) % 4 == 3)
            for j in range(0, len(params), 4):
                require(
                    name(params[j]) not in names
                    and params[j + 1 : j + 3] == [":", "u64"]
                    and (not j or params[j - 1] == ",")
                )
                names.append(params[j])
            argc = len(names)
            require(argc <= 6)
            continue
        if t == ["end"] and not blocks:
            require(returned)
            done = True
            continue
        require(not returned)
        if t in (["end"], ["else"]):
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
        expr = t[1 if control else 2 :]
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
            code.append([op, names.index(h), a, b])
    require(done and len(code) <= 256)
    return argc, code


def evaluate(source, args):
    argc, code = parse(source)
    require(argc == len(args))
    r = list(map(number, args)) + [0] * (33 - argc)
    pc = 0

    def get(i):
        return r[i] if i >= 0 else ~i

    for _ in range(100000):
        op, d, *values = code[pc]
        pc += 1
        if op == "jump":
            pc = d
            continue
        a, b = map(get, values)
        if op == "return":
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
