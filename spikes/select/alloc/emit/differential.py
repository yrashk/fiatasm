"""Test unseen values, all 3 register roles and guard boundaries against Fiat."""

from collections import Counter
from pathlib import Path
import random, subprocess, sys
from late import infer
from mine import REGS
from check import MASK


def compare(rows, replies):
    counts = Counter()
    for (reg, k, expected), line in zip(rows, replies, strict=True):
        stock, actual = line.split()
        if actual != expected:
            raise ValueError((reg, k, expected, actual))
        counts["stock" if stock == "1" else "compiled"] += 1
    return counts


def test(arch, root, seed):
    rng = random.Random(91313)
    values = {rng.getrandbits(64) for _ in range(512)}
    for shift in range(64):
        for sign in (-1, 1):
            for d in (-1, 0, 1):
                values.add((sign * (1 << shift) + d) & MASK)
    regs = REGS[arch].split()[:3]
    jobs = [(i, k if k < 1 << 63 else k - (1 << 64)) for i in range(3) for k in sorted(values)]
    form = infer(seed)
    data = "".join("0 \t" + form.replace(regs[0], regs[i]).format(k) + "\n" for i, k in jobs)
    replies = subprocess.check_output(
        ["build/fiat", "--probe", "lib/" + arch + ".fi"], input=data, text=True
    )
    rows = []
    for (i, k), line in zip(jobs, replies.split("READY\n")[1].splitlines(), strict=True):
        if not line.startswith("OK "):
            raise ValueError((i, k, line))
        rows.append((i, k, line.split()[1]))
    result = subprocess.check_output(
        [Path(root) / "gen", "values"], input="".join(f"{i} {k}\n" for i, k in jobs), text=True
    ).splitlines()
    print(arch, len(rows), compare(rows, result))
    try:
        compare(rows, ["0 ff", *result[1:]])
    except ValueError:
        print("bad byte rejected")
    else:
        raise AssertionError("accepted mutation")


if __name__ == "__main__":
    test(*sys.argv[1:])
