"""Find short target programs by evaluating instruction compositions against IR cuts."""
import hashlib
import itertools
import json
from pathlib import Path
import random
import sys
import z3
from mine import OPS, cuts, forests
from check import evaluate

# Intermediates have negative numbers, external arguments have nonnegative numbers.
# -1 is the first instruction result, -2 the next, and so on.
def run(program, atoms, args, evaluate):
    values = dict(enumerate(args))
    for j, (atom, refs) in enumerate(program, 1):
        values[-j] = evaluate(atoms[atom], [values[k] for k in refs])
    return values[-len(program)]


def symbolic(key, inputs):
    tokens, args = iter(key), iter(inputs)
    def visit():
        t = next(tokens)
        if t == "r":
            return next(args)
        if t not in OPS:
            return z3.BitVecVal(int(t), 64)
        x, y = visit(), visit()
        return {
            "add": lambda: x+y, "sub": lambda: x-y, "mul": lambda: x*y,
            "and": lambda: x&y, "or": lambda: x|y, "xor": lambda: x^y,
            "shl": lambda: x << y, "lshr": lambda: z3.LShR(x, y),
            "ashr": lambda: x >> y}[t]()
    return visit()


def training(files):
    keys = set()
    for file in files:
        for nodes in forests(Path(file).read_text().splitlines()):
            for root in nodes:
                for key, size in cuts(nodes, root, 5, True):
                    if size >= 2 and 1 <= key.count("r") <= 3:
                        keys.add(key)
    return keys


def extensions(atoms, prefix, used):
    # Canonical order of first use avoids permutations during enumeration.
    for i, key in enumerate(atoms):
        n = key.count("r")
        for refs in itertools.product(range(-len(prefix), 3), repeat=n):
            if prefix and -len(prefix) not in refs:
                continue
            total = used
            for r in refs:
                if r > total:
                    break
                if r == total:
                    total += 1
            else:
                yield prefix + ((i, refs),), total


def discover(db, files):
    lines = Path(db).read_text().splitlines()
    atoms = [s.split()[1].split(",") for s in lines]
    ties = [int(s.split()[2]) for s in lines]
    keys = training(files)
    # Change one literal at a time, using only constants seen in the basis.
    pool = sorted({v for a in atoms for v in a if v not in OPS and v != "r"})
    for key in sorted(keys):
        if len(key) > 7:
            continue
        for j, v in enumerate(key):
            if v not in OPS and v != "r":
                for k in pool:
                    candidate = key[:j]+(k,)+key[j+1:]
                    # The left subtree of a shift can have arbitrary size.
                    if valid(candidate):
                        keys.add(candidate)
    keys -= {tuple(a) for a in atoms}
    rng = random.Random(17)
    tests = [tuple(rng.getrandbits(64) for _ in range(3)) for _ in range(7)]
    inputs = [z3.BitVec("r"+str(i), 64) for i in range(3)]
    buckets = {}
    for key in sorted(keys):
        for perm in itertools.permutations(range(key.count("r"))):
            val = evaluate(key, [tests[0][i] for i in perm])
            buckets.setdefault((len(perm), val), []).append((key, perm))
    found = {}
    def consider(program, n):
        v = run(program, atoms, tests[0], evaluate)
        matched = False
        for key, perm in buckets.get((n, v), []):
            if len(program) > len(key)//2:
                continue
            refs = [perm.index(i) for i in range(n)]
            mapped = tuple((a, tuple(refs[i] if i>=0 else i for i in ids)) for a, ids in program)
            tie = sum(ties[a]>=0 and ids[ties[a]]>=0 for a,ids in mapped)
            score = (len(program), tie, mapped)
            if key in found and found[key] <= score:
                continue
            if any(evaluate(key, x) != run(mapped, atoms, x, evaluate) for x in tests[1:]):
                continue
            s = z3.SolverFor("QF_BV")
            s.set(rlimit=150000)
            s.add(symbolic(key, inputs) != run(mapped, atoms, inputs, symbolic))
            if s.check() == z3.unsat:
                found[key] = score
                matched = True
        return matched
    frontier = []
    for first, n in extensions(atoms, (), 0):
        for pair, m in extensions(atoms, first, n):
            if consider(pair, m):
                frontier.append((pair,m))
    for pair, n in frontier:
        for triple, m in extensions(atoms, pair, n):
            consider(triple, m)
    return {"sha256": hashlib.sha256(Path(db).read_bytes()).hexdigest(),
            "sources": len(keys), "rules": [(k, found[k][-1]) for k in sorted(found)]}


def valid(key):
    tokens = iter(key)
    def walk():
        op = next(tokens)
        if op not in OPS:
            return op
        walk()
        y = walk()
        if op in OPS[6:] and not (y is not None and y.isdecimal() and int(y)<64):
            raise ValueError
    try:
        walk()
        return True
    except ValueError:
        return False


if __name__ == "__main__":
    print(json.dumps(discover(sys.argv[1], sys.argv[2:])))
