"""Discover one-instruction generators and obtain their bytes from Fiat."""
import argparse
import concurrent.futures
import subprocess
from pathlib import Path

REG = dict(rv64="x10", a64="x0", x64="rax")
OPS = ("shl", "lshr", "ashr", "and", "or", "xor")


def meaning(reg, op, k):
    if op == "lshr":
        return f"{reg} = lshr({reg}, {k})"
    token = dict(shl="<<", ashr=">>", **{"and": "&", "or": "|", "xor": "^"})
    return f"{reg} = {reg} {token[op]} {k}"


def generate(arch, jobs, pairs=None):
    lib = f"lib/{arch}.fi"
    args = [(op, k) for op in OPS for k in
            (range(1, 64) if op in OPS[:3] else range(-3, 4))]

    if pairs is not None:
        args = sorted(pairs - set(args))

    def synth(pair):
        op, k = pair
        spec = meaning(REG[arch], op, k)
        p = subprocess.run(["build/fiatm", "synth", lib, spec, "--max", "1",
                            "--clobber", "flags" if arch == "x64" else "none"],
                           text=True, capture_output=True)
        if p.returncode and "no sequence found" in p.stderr:
            return None
        p.check_returncode()
        stmt, = p.stdout.splitlines()
        return stmt

    with concurrent.futures.ThreadPoolExecutor(jobs) as pool:
        rows = [(op, k, s) for (op, k), s in zip(args, pool.map(synth, args)) if s]
    data = "".join(f"0 \t{s}\n" for _, _, s in rows)
    out = subprocess.check_output(["build/fiat", "--probe", lib], input=data, text=True)
    replies = out.split("READY\n", 1)[1].splitlines()
    for (op, k, stmt), reply in zip(rows, replies, strict=True):
        if not reply.startswith("OK "):
            raise ValueError((stmt, reply))
        print(("direct." if pairs is not None else "") + op, k, bytes.fromhex(reply.split()[1]).hex(), arch, stmt)


def read_basis(path, arch):
    rows = []
    for line in Path(path).read_text().splitlines():
        op, k, code, target, stmt = line.split(maxsplit=4)
        if target != arch:
            raise ValueError(f"expected {arch} basis, got {target}")
        rows.append((op, k, code, stmt))
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("arch", choices=REG)
    parser.add_argument("-j", type=int, default=2)
    args = parser.parse_args()
    generate(args.arch, args.j)
