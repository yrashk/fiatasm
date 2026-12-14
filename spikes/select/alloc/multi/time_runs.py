"""Interleave variants. Compare CPU time and require equal results on every run."""
import csv
import itertools
from pathlib import Path
import resource
import subprocess
import sys
import tempfile


def elapsed():
    r = resource.getrusage(resource.RUSAGE_CHILDREN)
    return r.ru_stime+r.ru_utime


def measure(root, out, orders=None):
    writer = csv.writer(out)
    writer.writerow(["arch","workload","pair","variant","ns","digest"])
    orders = orders or list(itertools.permutations(["orig", "neutral", "priced"]))
    for arch, runner, scale in [("x64", [], 8), ("rv64", ["qemu-riscv64"], 1),
                                ("a64", ["qemu-aarch64"], 1)]:
        expected = {}
        for pair in range(-1, 2*len(orders)):
            for mode in orders[pair % len(orders)]:
                data = subprocess.check_output(runner + [root/arch/mode/"run", str(scale)], text=True)
                for line in data.splitlines():
                    name, ns, digest = line.split()
                    if expected.setdefault(name,digest) != digest:
                        raise ValueError((arch, mode, name))
                    if pair >= 0:
                        writer.writerow([arch,name,pair,mode,ns,digest])
            out.flush()
    # The C bootstrap is transformed. Its output, the actual self-host, is
    # identical and serves as a single control for each round.
    reference = Path("build/fiat-x64").read_bytes()
    with tempfile.TemporaryDirectory() as td:
        exe = Path(td)/"fiat"
        for pair, order in enumerate(orders):
            for mode in (*order,"self"):
                before = elapsed()
                binary = root/"x64"/mode/"fiat0" if mode!="self" else Path("build/fiat-x64")
                subprocess.run([binary,"src/fiat-x64.fi",exe],check=True)
                ns = round((elapsed()-before)*1e9)
                if exe.read_bytes() != reference:
                    raise ValueError(mode)
                writer.writerow(["x64","bootstrap",pair,mode,ns,len(reference)])
            out.flush()


if __name__=="__main__":
    measure(Path(sys.argv[1]), sys.stdout)
