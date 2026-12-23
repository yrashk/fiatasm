"""Extract single-use cuts from numbered Clang IR and query Fiat for productions."""
import collections
import concurrent.futures
from pathlib import Path
import re
import subprocess
import sys

OPS = "add sub mul and or xor shl lshr ashr".split()
SYMS = dict(zip(OPS, "+ - * & | ^ << lshr >>".split()))
REGS = {"rv64": "x10 x11 x12 x13", "a64": "x0 x1 x2 x3", "x64": "rax rdi rsi rdx"}
NODE = re.compile(r"  (%\d+) = (" + "|".join(OPS) +
                  r") (?:(?:nsw|nuw|exact|disjoint) )*i64 (%\d+|-?\d+), (%\d+|-?\d+)$")


def forests(lines):
    start = None
    for i, line in enumerate(lines):
        if line.startswith("define "):
            start = i + 1
        elif start is not None and line == "}":
            counts = collections.Counter(re.findall(r"%\d+\b", "\n".join(lines[start:i])))
            nodes = {}
            for j in range(start, i):
                if re.match(r"^\d+:", lines[j]):
                    yield nodes
                    nodes = {}
                m = NODE.fullmatch(lines[j])
                if m:
                    dst, op, x, y = m.groups()
                    if op in OPS[6:] and (not y.isdecimal() or int(y) >= 64):
                        continue
                    nodes[dst] = (op, x, y, j, counts[dst] == 2)
            yield nodes
            start = None


def cuts(nodes, v, budget, root=False):
    if not v.startswith("%"):
        yield (v,), 0
        return
    if not root:
        yield ("r",), 0
    if budget and v in nodes and (root or nodes[v][-1]):
        op, x, y, *_ = nodes[v]
        for a, n in cuts(nodes, x, budget - 1):
            for b, m in cuts(nodes, y, budget - n - 1):
                yield (op, *a, *b), n + m + 1


def patterns(files):
    freq = collections.Counter()
    for f in files:
        for nodes in forests(Path(f).read_text().splitlines()):
            for v in nodes:
                for key, n in cuts(nodes, v, 3, True):
                    if 1 <= key.count("r") <= 3:
                        freq[key] += 1
    # Allocate an independent query budget to each source size.
    for n, limit in [(1, 32), (2, 64), (3, 48)]:
        keys = [k for k in freq if len(k) == 2*n+1]
        yield from sorted(keys, key=lambda k: (-freq[k], k))[:limit]


def spec(key, regs):
    tokens, args = iter(key), iter(regs)
    def visit():
        t = next(tokens)
        if t == "r":
            return next(args)
        if t not in OPS:
            return t
        x, y = visit(), visit()
        if t == "lshr":
            return f"lshr({x}, {y})"
        return f"({x} {SYMS[t]} {y})"
    return visit()


def learn(arch, files, keys=None):
    d, *src = REGS[arch].split()
    lib = f"lib/{arch}.fi"

    def solve(key):
        n = key.count("r")
        for tie in ([-1, *range(n)] if arch == "x64" else [-1]):
            args = src[:n]
            if tie >= 0:
                args[tie] = d
            goal = d + " = " + spec(key, args)
            p = subprocess.run(["build/fiatm", "synth", lib, goal, "--max", "1",
                                "--clobber", "flags" if arch == "x64" else "none"],
                               capture_output=True, text=True)
            if p.returncode and "no sequence found" in p.stderr:
                continue
            p.check_returncode()
            stmt, = p.stdout.splitlines()
            return key, tie, stmt

    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        found = [v for v in pool.map(solve, list(patterns(files) if keys is None else keys)) if v]
    data = "".join(f"0 \t{s}\n" for _, _, s in found)
    replies = subprocess.check_output(["build/fiat", "--probe", lib], input=data, text=True)
    for (key, tie, stmt), line in zip(found, replies.split("READY\n")[1].splitlines(), strict=True):
        if not line.startswith("OK "):
            raise ValueError(stmt)
        print(arch, ",".join(key), tie, line.split()[1], stmt)


if __name__ == "__main__":
    learn(sys.argv[1], sys.argv[2:])
