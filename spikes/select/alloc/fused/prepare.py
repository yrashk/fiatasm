"""Instantiate checked register templates offline, independently of test values."""

from pathlib import Path
import argparse, itertools, re, subprocess
import z3
from apply import load, TRIPLE
from discover import symbolic
from render import encode
from slices import fixture

# Four caller-saved GPRs per target. The pointer stays in the first ABI argument.
BANK = {
    "x64": ["rax", "rcx", "rdx", "rsi"],
    "rv64": ["x11", "x12", "x13", "x14"],
    "a64": ["x1", "x2", "x3", "x4"],
}
ACCESS = {
    "x64": ("movq {0}(%rdi),%{1}", "movq %{1},{0}(%rdi)"),
    "rv64": ("ld {1},{0}(a0)", "sd {1},{0}(a0)"),
    "a64": ("ldr {1},[x0,#{0}]", "str {1},[x0,#{0}]"),
}


def instantiate(arch, asm, ids):
    def sub(m):
        if m[0] == "$$":
            return "$"
        r = ids[int(m[1] or m[2])]
        name = BANK[arch][r]
        if arch == "x64":
            if m[3] == "b":
                name = ["al", "cl", "dl", "sil"][r]
            if m[3] == "k":
                name = "e" + name[1:]
            return "%" + name
        return "w" + name[1:] if m[3] == "w" else name

    return re.sub(r"\$\$|\$(\d)|\$\{(\d):([wkb])\}", sub, asm)


def assemble(arch, asm):
    cmd = ["llvm-mc", "-triple=" + TRIPLE[arch], "--show-encoding"]
    if arch == "rv64":
        cmd.append("--mattr=+m,+zba,+zbb,+zbs,-c")
    result = subprocess.check_output(cmd, input="\n".join(asm) + "\n", text=True)
    rows = re.findall(r"encoding: \[([^\]]+)\]", result)
    if len(rows) != len(asm):
        raise ValueError((len(rows), len(asm)))
    return [bytes(int(b, 16) for b in row.split(",")).hex() for row in rows]


def commute(k):
    if k.count("r") != 2:
        return False
    x, y = z3.BitVecs("x y", 64)
    s = z3.Solver()
    s.set(rlimit=20000)
    s.add(symbolic(k, [x, y]) != symbolic(k, [y, x]))
    return s.check() == z3.unsat


def tables(arch, root, policy):
    model = (root / "isa.db").read_text()
    ids = [int(re.search(r"^  reg (\S+) " + r + "$", model, re.M)[1], 0) for r in BANK[arch]]
    asm = ["ret"] + [
        fmt.format(8 * i, r) for i in range(256) for r in BANK[arch] for fmt in ACCESS[arch]
    ]
    print(*ids)
    print(*assemble(arch, asm))
    seen_body = {}
    rows = []
    choices = {"hybrid": ("hybrid.db", "live.db"), "cost": ("priced.db",), "size": ("size.db",)}
    for filename in choices[policy]:
        for k, tie, body in load(arch, root / filename, True):
            if len(k) != 3:
                continue
            key = encode(k)
            alt = key in seen_body
            if alt and seen_body[key] == (tie, body):
                continue
            if not alt:
                seen_body[key] = (tie, body)
            n = k.count("r")
            forms = [instantiate(arch, body, r) for r in itertools.product(range(4), repeat=n + 1)]
            rows.append(([*key, tie, int(commute(k)), int(alt), len(forms)], forms))
    codes = iter(assemble(arch, [s for _, forms in rows for s in forms]))
    print(len(rows))
    for header, forms in rows:
        print(*header, *(next(codes) for _ in forms))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("arch", choices=BANK)
    cli.add_argument("root", type=Path)
    cli.add_argument("files", nargs="*")
    cli.add_argument("--policy", choices=["size", "cost", "hybrid"], default="hybrid")
    args = cli.parse_args()
    tables(args.arch, args.root, args.policy)
    if args.files:
        blocks, _ = fixture(args.arch, args.files)
        print(len(blocks))
        print(*blocks, sep="\n")
