"""Refresh the offline SSE and NEON latency / uop snapshot with LLVM 23."""

from pathlib import Path
import subprocess
import tempfile

from annotate_costs import CONFIG, disasm_all, format_cost, mca_batch

SNAPSHOT = Path(__file__).with_suffix(".tsv")


def annotate(text, arch):
    costs = {}
    for row in SNAPSHOT.read_text().splitlines():
        if row.startswith("#"):
            continue
        target, key, latency, uops = row.split("\t")
        if target == arch:
            costs[key] = format_cost(int(latency), int(uops))
    lines = []
    for line in text.splitlines(keepends=True):
        key = line.split(" =>")[0].strip()
        if key in costs:
            lines.append(costs[key] + "\n")
        lines.append(line)
    return "".join(lines)


def measure(arch, name):
    text = Path(f"lib/gen/{name}.fi").read_text()
    samples = {}
    active = False
    for line in text.splitlines():
        if line == "@prove lanes":
            active = True
        if active and line.startswith("@when "):
            sample = line[6:]
        if line.startswith("rule "):
            if active:
                key = line.split(" =>")[0]
                if key in samples or sample.split()[0] != key.split()[1]:
                    raise ValueError(key)
                samples[key] = sample
            active = False
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "simd.fi"
        path.write_text(Path(f"lib/{arch}.fi").read_text() + "\n" + text)
        data = "".join(f"0\t{s}\n" for s in samples.values())
        result = subprocess.check_output(["build/fiat", "--probe", path], input=data, text=True)
    rows = result.split("READY\n")[1].splitlines()
    if not all(s.startswith("OK ") for s in rows):
        raise ValueError(next(s for s in rows if not s.startswith("OK ")))
    cfg = CONFIG[arch]
    asm = disasm_all("llvm-mc", cfg["mc_flags"], [s.split()[1] for s in rows])
    costs = mca_batch("llvm-mca", cfg["mca_flags"], asm)
    for key, pair in zip(samples, costs, strict=True):
        if pair and pair[0] > 0:
            print(arch, key, *pair, sep="\t")


if __name__ == "__main__":
    print("#", subprocess.check_output(["llvm-mca", "--version"], text=True).splitlines()[0],
          "skylake / neoverse-n1. Target, rule, latency, uops.")
    measure("x64", "x64-sse")
    measure("a64", "a64-simd")
